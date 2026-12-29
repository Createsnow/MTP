"""集成测试基础设施：真实 MySQL（默认 127.0.0.1:3306/sndb_test_py，可用 SN_TEST_DB_* 覆盖）+ 假金蝶 HTTP 服务。

连不上 MySQL 时集成测试整体跳过（SN_TEST_REQUIRE_DB=1 时改为失败，CI 用）。
测试库在会话开始时整体重建；各用例用唯一的 PI / 单号互不干扰。
与 Java 的 ITBase 一一对应。
"""

from __future__ import annotations

import io
import itertools
import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlencode

import pymysql
import pytest
from pymysql.cursors import DictCursor

from devtools.mes_mock import MockMes

HOST = os.environ.get("SN_TEST_DB_HOST", "127.0.0.1:3306")
DB = os.environ.get("SN_TEST_DB_NAME", "sndb_test_py")
USER = os.environ.get("SN_TEST_DB_USER", "appuser")
PASSWORD = os.environ.get("SN_TEST_DB_PASSWORD", "Kp7#mQ2vL9nR4wX!")
ADMIN_PASSWORD = "Admin@456"


def _host_port() -> tuple[str, int]:
    h, _, p = HOST.partition(":")
    return h, int(p or 3306)


def mysql_available() -> bool:
    h, p = _host_port()
    try:
        pymysql.connect(host=h, port=p, user=USER, password=PASSWORD, connect_timeout=3).close()
        return True
    except pymysql.err.Error:
        return False


def raw_conn(database: str | None = DB) -> pymysql.connections.Connection:
    h, p = _host_port()
    return pymysql.connect(
        host=h,
        port=p,
        user=USER,
        password=PASSWORD,
        database=database,
        autocommit=True,
        cursorclass=DictCursor,
        charset="utf8mb4",
    )


# ---------------------------------------------------------------------- 假金蝶


@dataclass
class Call:
    path: str
    body: dict
    cookie: str | None


class FakeK3:
    """按请求路径 / 请求体返回预置 JSON。"""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.handler: Callable[[Call], Any] = lambda call: {}
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                call = Call(self.path, body, self.headers.get("Cookie"))
                fake.calls.append(call)
                out = json.dumps(fake.handler(call), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args):  # noqa: D401
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/k3cloud/"

    def handle(self, h: Callable[[Call], Any]) -> None:
        self.calls.clear()
        self.handler = h

    def logged_in(self, then: Callable[[Call], Any]) -> None:
        """登录成功，其余请求交给 then。"""
        self.handle(
            lambda call: (
                {"LoginResultType": 1, "KDSVCSessionId": "sid"} if "LoginByAppSecret" in call.path else then(call)
            )
        )

    @staticmethod
    def param(call: Call, index: int) -> dict:
        return json.loads(call.body["parameters"][index])


K3 = FakeK3()
#: 假金蝶里的单据：单据编号 → View 返回的单据（含 DocumentStatus）
BILLS: dict[str, dict] = {}
#: 置为 True 时 ExecuteBillQuery 返回失败（模拟金蝶故障）；status：只有业务状态、领料状态的查询失败
K3_FAIL = {"query": False, "view": False, "display": False, "status": False}


def _zh(v: Any) -> str:
    if isinstance(v, list):
        for e in v:
            if e.get("Key") == 2052:
                return e["Value"]
        return ""
    return "" if v is None else str(v)


def _display_cols(line: dict) -> list:
    """与 k3.DISPLAY_KEYS 的列顺序一致。"""
    shop = line.get("WorkShopID") or {}
    return [
        line.get("FPN", " "),
        line.get("FCD", " "),
        line.get("FAdtek", " "),
        _zh(line["MaterialId"].get("Specification")),
        shop.get("Number", ""),
        _zh(shop.get("Name")),
        line.get("Status", " "),
        line.get("PickMtrlStatus", " "),
    ]


def _detail_rows(doc: dict, display: bool = False) -> list[list]:
    """与 k3.DETAIL_KEYS（display = True 时再接 k3.DISPLAY_KEYS）的列顺序一致。"""
    base = doc.get("F_ora_Base") or {}
    org = doc["PrdOrgId"]
    return [
        [
            doc["BillNo"],
            doc["DocumentStatus"],
            base.get("Number", ""),
            doc["F_HX_PI"],
            doc["F_HX_PO"],
            org["Number"],
            org["Name"],
            line.get("FTERM", " "),
            line["MaterialId"]["Number"],
            line["MaterialId"]["Name"],
            line.get("Flength", " "),
            line["Qty"],
            line["Seq"],
            doc["ModifyDate"],
            line.get("FProductUnit", " "),
        ]
        + (_display_cols(line) if display else [])
        for line in doc["TreeEntity"]
    ]


_IN = re.compile(r"FBillNo IN \((.*)\)")
#: 同步起始日期（k3.approved_filter）：审核日期 >= 该日；没有 ApproveDate 的单据与金蝶一样不满足
_SINCE = re.compile(r"FApproveDate>='(\d{4}-\d{2}-\d{2})'")


def install_k3() -> None:
    def then(call: Call) -> Any:
        fail = {"Result": {"ResponseStatus": {"IsSuccess": False, "Errors": [{"Message": "金蝶故障"}]}}}
        if "View" in call.path:
            if K3_FAIL["view"]:
                return fail
            data = FakeK3.param(call, 1)
            doc = BILLS.get(str(data.get("Number")))
            if doc is None:
                return {
                    "Result": {
                        "ResponseStatus": {"IsSuccess": False, "MsgCode": 10, "Errors": [{"Message": "not found"}]}
                    }
                }
            return {"Result": {"ResponseStatus": {"IsSuccess": True}, "Result": doc}}
        if "ExecuteBillQuery" in call.path:
            data = FakeK3.param(call, 0)
            if data.get("FormId") == "ORG_Organizations":
                return [list(o) for o in ORGS]
            if K3_FAIL["query"]:
                return [[fail]]
            if int(data["StartRow"]) > 0:
                return []
            docs = [d for d in list(BILLS.values()) if d["DocumentStatus"] == "C"]
            flt = data.get("FilterString", "")
            since = _SINCE.search(flt)
            if since:
                docs = [d for d in docs if (d.get("ApproveDate") or "")[:10] >= since.group(1)]
            m = _IN.search(flt)
            if m:
                wanted = {x.strip().strip("'") for x in m.group(1).split(",")}
                docs = [d for d in docs if d["BillNo"] in wanted]
            if data["FieldKeys"] == "FBillNo,FModifyDate":
                return [[d["BillNo"], d["ModifyDate"]] for d in docs]
            if data["FieldKeys"] == "FBillNo,FTreeEntity_FSeq,FStatus,FPickMtrlStatus":
                if K3_FAIL["status"]:
                    return [[fail]]
                return [
                    [d["BillNo"], line["Seq"], line.get("Status", " "), line.get("PickMtrlStatus", " ")]
                    for d in docs
                    for line in d["TreeEntity"]
                ]
            display = "FPN" in data["FieldKeys"].split(",")
            if display and K3_FAIL["display"]:
                # 金蝶不认只显示列
                return [[fail]]
            rows: list = []
            for d in docs:
                rows += _detail_rows(d, display)
            return rows
        return {}

    K3.logged_in(then)


install_k3()

#: 假金蝶的组织机构：(FNumber, FName, FForbidStatus)
ORGS: list[tuple[str, str, str]] = []


# ---------------------------------------------------------------------- 假 MES


#: 各组织一套 MES（路径 /mes/<组织>），与联调用的模拟 MES 同一份实现（devtools/mes_mock.py）：
#: 按 MES 对接说明 4.2 节的 process(batch) 处理推送来的批次，也可在测试里对拉取到的批次调用 process 生成回执；
#: behavior[org] 可覆盖应答（模拟故障）。
MES = MockMes().start()
#: 模拟 MES 提交 ③ 回执用的 MES 接口账户（组织 → 「工号:密钥」）；与本系统对每份回执的应答（每个用例前清空）
RECEIPT_TOKENS: dict[str, str] = {}
RECEIPT_REPLIES: list[tuple[str, dict, Res]] = []


# ---------------------------------------------------------------------- HTTP 客户端


@dataclass
class Res:
    status: int
    body: Any
    raw: bytes

    @property
    def code(self) -> str | None:
        return self.body.get("code") if isinstance(self.body, dict) else None

    def __getitem__(self, key: str) -> Any:
        return self.body[key]

    def text(self, key: str) -> str | None:
        v = self.body.get(key)
        return None if v is None else str(v)

    def __str__(self) -> str:
        return f"{self.status} {self.body if self.body is not None else self.raw[:500]!r}"


class Api:
    def __init__(self, client) -> None:
        self.client = client

    def call(
        self, method: str, path: str, body: Any = None, token: str | None = None, extra: dict | None = None
    ) -> Res:
        headers = {"Content-Type": "application/json", **(extra or {})}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        content = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        r = self.client.request(method, path, content=content, headers=headers)
        data = r.json() if "json" in r.headers.get("content-type", "") and r.content else None
        return Res(r.status_code, data, r.content)

    def get(self, path: str, token: str | None) -> Res:
        return self.call("GET", path, None, token)

    def post(self, path: str, body: Any, token: str | None) -> Res:
        return self.call("POST", path, body, token)

    def page_login(self, emp_no: str, password: str) -> Res:
        """页面登录（前端带 X-SN-Client: web）；不带该头的是 MES 等对接方登录。"""
        return self.call("POST", "/api/auth/login", m(emp_no=emp_no, password=password), None, {"X-SN-Client": "web"})

    def put(self, path: str, body: Any, token: str | None) -> Res:
        return self.call("PUT", path, body, token)

    def delete(self, path: str, token: str | None) -> Res:
        return self.call("DELETE", path, None, token)


def q(**kv: Any) -> str:
    items = [(k, "true" if v is True else "false" if v is False else v) for k, v in kv.items() if v is not None]
    return "?" + urlencode(items) if items else ""


def m(**kv: Any) -> dict:
    return dict(kv)


_seq = itertools.count(1)


def uid(prefix: str) -> str:
    """定长（同一前缀下长度相同）：由它拼出的规则前缀不会一个是另一个的开头。"""
    return f"{prefix}{int(time.time() * 1000) % 100000:05d}-{next(_seq):05d}"


def emp(prefix: str = "U") -> str:
    """合法工号：3–32 位字母、数字和 -。"""
    return f"{prefix}{int(time.time() * 1000) % 100000}{next(_seq)}"


def ok(r: Res) -> Res:
    assert r.status == 200, str(r)
    return r


def xlsx_rows(content: bytes) -> list[list]:
    """下载的 xlsx 第一张表：每行一个列表（含表头）。"""
    import openpyxl

    assert content[:2] == b"PK", content[:200]
    ws = openpyxl.load_workbook(io.BytesIO(content), read_only=True).worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)]


# ---------------------------------------------------------------------- 会话级应用


@pytest.fixture(scope="session")
def app_client():
    if not mysql_available():
        if os.environ.get("SN_TEST_REQUIRE_DB") == "1":
            # CI 设置：连不上库不能悄悄跳过集成测试（MES 契约测试也在其中）
            pytest.fail(f"MySQL {HOST} 不可用（SN_TEST_REQUIRE_DB=1）")
        pytest.skip(f"MySQL {HOST} 不可用，跳过集成测试")
    with raw_conn(None) as c, c.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {DB}")
        cur.execute(f"CREATE DATABASE {DB} CHARACTER SET utf8mb4")
    env = {
        # 逐项写死并清空 DB_URL：本机 .env 里的任何库配置都不能把测试带到别的库上
        "DB_URL": "",
        "DB_HOST": _host_port()[0],
        "DB_PORT": str(_host_port()[1]),
        "DB_NAME": DB,
        "DB_USER": USER,
        "DB_PASSWORD": PASSWORD,
        "SN_INIT_ADMIN_EMP_NO": "admin",
        "SN_INIT_ADMIN_PASSWORD": ADMIN_PASSWORD,
        "SN_RESET_ADMIN": "false",
        "SN_SECRET": "test-secret-test-secret-test-secret",
        "SN_DEMO_SEED": "false",
        "SN_GEN_SYNC_THRESHOLD": "3000",
        "SN_GEN_MAX_PER_RUN": "20000",
        # 后台推送调度、比对同步定时任务关闭：测试里手动驱动
        "SN_PUSH_ENABLED": "false",
        "SN_SYNC_ENABLED": "false",
        "SN_PUSH_RETRY_INTERVALS_MINUTES": "0,0,0",
        "SN_MES_PULL_RATE_PER_MINUTE": "100000",
        "K3_SERVER_URL": K3.url,
        "K3_ACCT_ID": "acct",
        "K3_APP_ID": "app",
        "K3_APP_SECRET": "secret",
        "K3_USERNAME": "tester",
        "K3_PAGE_RETRY_SECONDS": "0",
    }
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    from fastapi.testclient import TestClient

    from app.main import create_app

    try:
        with TestClient(create_app(), raise_server_exceptions=False) as client:
            yield client
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@pytest.fixture(scope="session")
def admin(app_client) -> str:
    api = Api(app_client)
    r = api.page_login("admin", ADMIN_PASSWORD)
    assert r.status == 200, str(r)
    return r.text("token")


@pytest.fixture
def api(app_client) -> Api:
    return Api(app_client)


@pytest.fixture
def sql():
    """直接查库（断言用）。"""
    conn = raw_conn()

    class Sql:
        def count(self, s: str, *args: Any) -> int:
            with conn.cursor() as c:
                c.execute(s, args or None)
                row = c.fetchone()
                return 0 if row is None else int(next(iter(row.values())) or 0)

        def one(self, s: str, *args: Any) -> dict | None:
            with conn.cursor() as c:
                c.execute(s, args or None)
                return c.fetchone()

        def all(self, s: str, *args: Any) -> list[dict]:
            with conn.cursor() as c:
                c.execute(s, args or None)
                return list(c.fetchall())

        def scalar(self, s: str, *args: Any) -> Any:
            row = self.one(s, *args)
            return None if row is None else next(iter(row.values()))

        def exec(self, s: str, *args: Any) -> int:
            with conn.cursor() as c:
                return c.execute(s, args or None)

    try:
        yield Sql()
    finally:
        conn.close()


# ---------------------------------------------------------------------- 数据构造

_MODIFY = itertools.count(1)


class World:
    """数据构造助手：生产组织、订单、规则、生成、分配、推送、MES 调用。"""

    def __init__(self, api: Api, admin: str) -> None:
        self.api = api
        self.admin = admin

    # ---------------- 账户
    def user(self, emp: str, role: str, factory: str | None, factory_codes: list[str] | None = None) -> str:
        """建页面账户并页面登录（新建账户直接可用），返回令牌。"""
        ok(
            self.api.post(
                "/api/users",
                m(
                    emp_no=emp,
                    name=emp,
                    role=role,
                    factory_code=factory,
                    factory_codes=factory_codes,
                    password="Pass1234",
                ),
                self.admin,
            )
        )
        return ok(self.api.page_login(emp, "Pass1234")).text("token")

    # ---------------- 生产组织与 MES
    def org(self, code: str, name: str | None = None, enabled: bool = True) -> str:
        global ORGS
        ORGS[:] = [o for o in ORGS if o[0] != code] + [(code, name or f"组织{code}", "A" if enabled else "B")]
        ok(self.api.post("/api/factories/sync", {}, self.admin))
        return code

    def enable_mes(self, code: str, batch_size: int = 5000, auth: str = "TOKEN") -> None:
        token = f"tok-{code}"
        MES.secrets[code] = token
        cfg = m(
            mes_url=MES.url(code), mes_auth_type=auth, mes_credential=token, batch_size=batch_size, push_timeout_sec=10
        )
        t = ok(self.api.post(f"/api/factories/{code}/mes-test", cfg, self.admin))
        assert t["ok"], str(t)
        ok(self.api.put(f"/api/factories/{code}/mes-config", cfg, self.admin))
        ok(self.api.post(f"/api/factories/{code}/mes-toggle", m(enabled=True), self.admin))

    def mes_account(self, code: str) -> tuple[str, str]:
        """建 MES 接口账户，返回（认证串「工号:密钥」，工号）；认证串直接放在 Authorization: Bearer 后。"""
        e = emp("M")
        r = ok(self.api.post("/api/users", m(emp_no=e, name="MES", role="mes", factory_code=code), self.admin))
        return f"{e}:{r['secret']}", e

    # ---------------- 订单
    def order(self, bill_no: str, org: str, customer: str, pi: str, *lines: tuple, status: str = "C") -> Res:
        """在假金蝶登记一张生产订单并按单据编号同步进快照。lines = (物料, 数量[, 米数[, 附件项次[, 产品单位]]])。"""
        BILLS[bill_no] = self.doc(bill_no, org, customer, pi, *lines, status=status)
        return ok(self.api.post("/api/orders/sync", m(bill_no=bill_no), self.admin))

    @staticmethod
    def doc(bill_no: str, org: str, customer: str, pi: str, *lines: tuple, status: str = "C") -> dict:
        entries = []
        for i, line in enumerate(lines, start=1):
            material, qty = line[0], line[1]
            length = line[2] if len(line) > 2 else "100"
            attach = line[3] if len(line) > 3 else "1"
            unit = line[4] if len(line) > 4 else " "
            entries.append(
                {
                    "Seq": i,
                    "MaterialId": {"Number": material, "Name": [{"Key": 2052, "Value": "物料" + material}]},
                    "Qty": float(qty),
                    "Flength": length,
                    "FTERM": attach,
                    "FProductUnit": unit,
                }
            )
        return {
            "BillNo": bill_no,
            "DocumentStatus": status,
            "F_ora_Base": {"Number": customer},
            "F_HX_PO": "PO-" + bill_no,
            "F_HX_PI": pi,
            "PrdOrgId": {"Number": org, "Name": [{"Key": 2052, "Value": f"组织{org}"}]},
            "ModifyDate": f"2026-10-01T00:00:{next(_MODIFY) % 60:02d}",
            # 审核日期：今天（在建库默认的同步起始日期「往前 3 个月」之内）
            "ApproveDate": f"{date.today().isoformat()}T08:00:00",
            "TreeEntity": entries,
        }

    def touch(self, bill_no: str, **changes: Any) -> None:
        """改假金蝶里的单据（表头字段或 DocumentStatus），并刷新修改时间。"""
        d = BILLS[bill_no]
        for k, v in changes.items():
            if k == "org":
                d["PrdOrgId"] = {"Number": v, "Name": [{"Key": 2052, "Value": f"组织{v}"}]}
            elif k == "customer":
                d["F_ora_Base"] = {"Number": v}
            elif k == "pi":
                d["F_HX_PI"] = v
            elif k == "status":
                d["DocumentStatus"] = v
            else:
                d[k] = v
        d["ModifyDate"] = f"2026-10-02T{next(_MODIFY) % 24:02d}:{next(_MODIFY) % 60:02d}:00"

    def compare(self) -> dict:
        return ok(self.api.post("/api/orders/compare", {}, self.admin)).body

    # ---------------- 规则
    def rule(
        self,
        prefix: str,
        base: int = 10,
        seq_len: int = 6,
        with_length: bool = True,
        suffix: str = "",
        pi: str | None = None,
        **more: Any,
    ) -> int:
        """pi：规则绑定的 PI（必填，不给时取一个不存在的 PI）；
        more：米数补 0 位数 length_pad、分隔符 sep_before / sep_after、带单位 with_unit。"""
        r = ok(
            self.api.post(
                "/api/rules",
                m(
                    rule_code=uid("R"),
                    rule_name="rule " + prefix,
                    category_value=pi or uid("PI"),
                    prefix=prefix,
                    suffix=suffix,
                    base=base,
                    seq_len=seq_len,
                    with_length=with_length,
                    **more,
                ),
                self.admin,
            )
        )
        return r["rule"]["id"]

    def bind_pi(self, pi: str, rule_id: int) -> Res:
        return self.api.put("/api/rules/pi-binding", m(pi_no=pi, rule_id=rule_id), self.admin)

    def select(
        self,
        pi: str,
        lines: list[tuple[str, int]],
        rule_id: int | None = None,
        custom: dict | None = None,
    ) -> Res:
        return self.api.post(
            "/api/rules/line-select",
            m(
                pi_no=pi,
                lines=[m(bill_no=b, seq=s) for b, s in lines],
                rule_id=rule_id,
                custom=custom,
            ),
            self.admin,
        )

    # ---------------- 生成 / 分配 / 推送
    def preview(
        self,
        pi: str,
        bills: list[str] | None = None,
        lines: list[tuple[str, int]] | None = None,
        seq: tuple[int, int] | None = None,
        gaps: list[list[int]] | None = None,
        seq2: dict | None = None,
    ) -> Res:
        """预演：范围内每个还有额度的物料行整行生成；不给范围 = 这张 PI 在快照中的全部单据。
        seq = （起, 止）十进制流水：按手动起止号（空号段与未使用的号，不够时用 gaps 所选空号段，
        再不够从最大号之后接着编）；不给按预留号段（没有预留的从最大号之后）。
        seq2：双 SN 第二 SN 的流水（seq2_mode / seq2_start / seq2_end / seq2_gaps）；不给为跟随第一 SN。"""
        scope = "LINES" if lines else "BILLS"
        if not lines and not bills:
            bills = sorted({d["BillNo"] for d in BILLS.values() if d["F_HX_PI"] == pi and d["DocumentStatus"] == "C"})
        body = m(pi_no=pi, scope=scope, bills=bills, lines=[m(bill_no=b, seq=s) for b, s in lines or []])
        if seq is not None:
            body |= m(seq_mode="RANGE", seq_start=seq[0], seq_end=seq[1])
            if gaps:
                body |= m(seq_gaps=gaps)
        if seq2:
            body |= seq2
        return self.api.post("/api/generate/preview", body, self.admin)

    def generate(
        self,
        pi: str,
        bills: list[str] | None = None,
        lines: list[tuple[str, int]] | None = None,
        seq: tuple[int, int] | None = None,
        gaps: list[list[int]] | None = None,
        seq2: dict | None = None,
    ) -> dict:
        p = ok(self.preview(pi, bills, lines, seq, gaps, seq2))
        assert p["generatable"], str(p)
        j = ok(self.api.post("/api/generate/run", m(token=p["token"]), self.admin))
        assert j["status"] == "SUCCESS", str(j)
        return j.body

    def allocate(self, pi: str, bills: list[str] | None = None, lines: list[tuple[str, int]] | None = None) -> dict:
        body = m(pi_no=pi, bills=bills, lines=[m(bill_no=b, seq=s) for b, s in lines] if lines else None)
        return ok(self.api.post("/api/allocation/allocate", body, self.admin)).body

    def delete(
        self,
        pi: str,
        bills: list[str] | None = None,
        lines: list[tuple[str, int]] | None = None,
        start_sn: str | None = None,
        end_sn: str | None = None,
        reason: str | None = None,
        token: str | None = None,
        preview: bool = False,
    ) -> Res:
        """删号（preview = 只看确认框数据）：单据、物料行，或 SN 起止号。"""
        body = m(
            pi_no=pi,
            bills=bills,
            lines=[m(bill_no=b, seq=s) for b, s in lines] if lines else None,
            start_sn=start_sn,
            end_sn=end_sn,
            reason=reason,
        )
        path = "/api/generate/delete/preview" if preview else "/api/generate/delete"
        return self.api.post(path, body, token or self.admin)

    def push(self, receipts: bool = True) -> int:
        """跑推送任务；receipts 时模拟 MES 把处理完的批次逐个用 ③ 提交回执（与 MES 落库后回执一致），
        回执唤醒的任务接着推，直到没有新的回执。返回执行的任务数。"""
        from app.modules.sn.services import delivery

        n = delivery.run_pending()
        while receipts:
            pending = MES.take_outbox()
            if not pending:
                break
            for org, receipt in pending:
                RECEIPT_REPLIES.append((org, receipt, self.mes_receipt(self.receipt_token(org), receipt)))
            n += delivery.run_pending()
        return n

    def receipt_token(self, org: str) -> str:
        """模拟 MES 提交 ③ 回执用的 MES 接口账户（每个组织建一次）。"""
        if org not in RECEIPT_TOKENS:
            RECEIPT_TOKENS[org] = self.mes_account(org)[0]
        return RECEIPT_TOKENS[org]

    # ---------------- MES 调用
    def mes_next(self, token: str, **kw: Any) -> Res:
        return self.api.post("/api/mes/v1/batches/next", m(schemaVersion="1.0", **kw), token)

    def mes_receipt(self, token: str, receipt: dict) -> Res:
        return self.api.post("/api/mes/v1/receipts", receipt, token)

    def mes_delivered(self, token: str, **kw: Any) -> Res:
        return self.api.post("/api/mes/v1/sn/delivered", m(**kw), token)

    def mes_items(self, token: str, batch_no: str, **kw: Any) -> Res:
        return self.api.post("/api/mes/v1/batches/items", m(batchNo=batch_no, **kw), token)


@pytest.fixture
def w(api, admin) -> World:
    return World(api, admin)


#: 号、规则、批次相关的表：每个用例开始前清空（SN 全局唯一、前缀不能互为开头，跨用例会冲突）；
#: 生产组织、账户、订单快照、留痕不清。
_SN_TABLES = (
    "sn_line_void_rule",
    "sn_transfer_item",
    "sn_transfer",
    "sn_bill_transfer",
    "sn_delivery_alert",
    "sn_delivery_receipt",
    "sn_delivery_item",
    "sn_delivery_batch",
    "sn_push_task",
    "sn_item_sub",
    "sn_item_sub_deleted",
    "sn_item",
    "sn_registry",
    "sn_prefix_claim",
    "sn_bill_stat",
    "sn_bill_stat_dirty",
    "sn_gen_job",
    "sn_gen_preview",
    "sn_line_count",
    "sn_line_fill",
    "sn_pi_counter",
    "sn_pi_rule",
    "sn_pi_rule2",
    "sn_pi_dual",
    "sn_prefix_role",
    "sn_prefix_counter",
    "sn_rule_version",
    "sn_rule",
    "sn_bill_ledger",
    "sn_bill_ledger_line",
    "sn_order_alert",
    "sn_prd_mo",
)


@pytest.fixture(autouse=True)
def _fresh_sn(request):
    if "app_client" in request.fixturenames:
        request.getfixturevalue("app_client")
        with raw_conn() as c, c.cursor() as cur:
            for t in _SN_TABLES:
                cur.execute(f"DELETE FROM {t}")
            # 同步起始日期恢复为建库默认（往前 3 个月）
            cur.execute("UPDATE sn_sync_state SET start_date = DATE_SUB(CURDATE(), INTERVAL 3 MONTH) WHERE id = 1")
        BILLS.clear()
        MES.reset()
        RECEIPT_REPLIES.clear()
        K3_FAIL.update(query=False, view=False, display=False, status=False)
        from app.platform import k3

        k3._display_failed_at = None
    yield
    if "app_client" in request.fixturenames:
        assert_bill_stat_consistent()


#: 单据汇总与号池按单据重新汇总的结果比较（列与 bill_stats._values 同序）
_STAT_FROM_POOL = (
    "SELECT pi_no, bill_no, COALESCE(factory_code, '') org_key, MAX(factory_code) factory_code, COUNT(*) qty, "
    "SUM(status = 'PENDING_ALLOC') pending, SUM(status = 'TO_PUSH') to_push, SUM(suspend IS NOT NULL) suspended, "
    "MAX(updated_at) handled_at, SUM(status <> 'PENDING_ALLOC') alloc_qty, "
    "SUM(status <> 'PENDING_ALLOC' AND suspend IS NOT NULL) alloc_suspended, "
    "MAX(CASE WHEN status <> 'PENDING_ALLOC' THEN customer_code END) alloc_customer "
    "FROM sn_item GROUP BY pi_no, bill_no, org_key"
)
_STAT_COLS = (
    "pi_no, bill_no, org_key, factory_code, qty, pending, to_push, suspended, handled_at, alloc_qty, "
    "alloc_suspended, alloc_customer"
)


def _stat_rows(rows: list[dict]) -> list[tuple]:
    return sorted(
        tuple(int(v) if hasattr(v, "as_integer_ratio") and not isinstance(v, float) else v for v in r.values())
        for r in rows
    )


def mark_bill_stat(sql) -> None:
    """用例直接改了号池（没走程序、没有标脏）之后调用：号池里的单据全部标为待重算。"""
    sql.exec(
        "INSERT INTO sn_bill_stat_dirty(pi_no, bill_no, ver, marked_at) SELECT DISTINCT pi_no, bill_no, 1, "
        "UTC_TIMESTAMP() FROM sn_item ON DUPLICATE KEY UPDATE ver = ver + 1"
    )


def assert_bill_stat_consistent() -> None:
    """每个用例结束后：单据汇总按标记重算完，与号池按单据重新汇总的结果逐行相同（改号的地方都标了脏）。
    后台推送可能还在改号：同一快照里还有未处理的标记时重算后再比，最多试几次。"""
    from app.modules.sn.services import bill_stats

    for _ in range(20):
        bill_stats.refresh(budget_seconds=None, wait=10)
        with raw_conn() as c, c.cursor() as cur:
            cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
            cur.execute("SELECT COUNT(*) n FROM sn_bill_stat_dirty")
            if cur.fetchone()["n"]:
                cur.execute("COMMIT")
                time.sleep(0.2)
                continue
            cur.execute(f"SELECT {_STAT_COLS} FROM sn_bill_stat")
            have = _stat_rows(list(cur.fetchall()))
            cur.execute(_STAT_FROM_POOL)
            want = _stat_rows(list(cur.fetchall()))
            cur.execute("COMMIT")
        assert have == want, f"单据汇总与号池不一致：\n汇总 {set(have) - set(want)}\n号池 {set(want) - set(have)}"
        return
    raise AssertionError("单据汇总的待重算标记一直处理不完")


_once: dict[str, Any] = {}


@pytest.fixture
def once():
    """每个测试模块只做一次的准备（数据跨用例保留）。"""
    return _once
