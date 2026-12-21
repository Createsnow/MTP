"""登记管理 · 报告命名排号（模块 report，2026-12-18，按需求表「数据报告命名排号」）。

- 名称 = 工厂位置-产品文件类型（固定 ENT）-模式类型-周-年（2 位）-周流水号，如 AD-ENT-SM-51-26-1；
- 周流水号按「工厂位置 + 年 + 周」各自从 1 起自增，每周从 1 开始（与模式类型、组织无关）；名称不可重复；
- 周、年取组织时区的当天（ISO 周）；创建人取登录账户（需求表的「填写人-厂区」列不要）；
- 组织限登录账户的授权组织；工厂位置、模式类型须是启用的下拉选项（所有页面账户都可维护，只增不删）；
- 批量生成（1～50 个，连续流水号）；幂等键：重复提交返回原来那一批；
- 删除（可批量）：页面、查询、导出不再显示，名称与流水号不回收；并发排号不撞号、不跳号；每步留操作痕迹。
"""

from __future__ import annotations

import threading
from datetime import datetime

import pytest
from conftest import m, ok, q, raw_conn, uid, xlsx_rows

from app.core.security import CurrentUser
from app.modules.report.services import report_name as rn

BASE = "/api/report/report-name"


@pytest.fixture(autouse=True)
def _clean_rn(app_client):
    """报告命名排号的表不在每个用例前清空的 SN 表里：本文件的用例各自从空表、默认下拉选项开始。"""
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_rn_report")
        cur.execute("DELETE FROM rpt_rn_seq")
        cur.execute("DELETE FROM rpt_rn_option WHERE code NOT IN ('AD', '81', '82', 'SM', 'MM', 'ENT')")
        cur.execute("UPDATE rpt_rn_option SET enabled = 1")
    yield
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM sn_audit WHERE action LIKE 'REPORT\\_RN\\_%%'")


def _emp() -> str:
    return "R" + uid("").replace("-", "")[:10]


def _add(api, tok, org, loc, mode="SM", key=None, qty=None):
    body = m(factory_code=org, location=loc, mode_type=mode, idem_key=key or uid("k"))
    if qty is not None:
        body["qty"] = qty
    return api.post(BASE, body, tok)


def _one(res) -> dict:
    items = ok(res)["items"]
    assert len(items) == 1
    return items[0]


def test_week_of_iso_and_name():
    """周、年按 ISO 周；跨年那几天归到所属的年；名称里年取 2 位，周、流水号不补零。"""
    assert rn.week_of(0, datetime(2026, 12, 18, 3)) == (2026, 51)
    # 组织时区：UTC 12-20 17:00 在东八区已是 12-21（周一，第 52 周）
    assert rn.week_of(0, datetime(2026, 12, 20, 17)) == (2026, 51)
    assert rn.week_of(480, datetime(2026, 12, 20, 17)) == (2026, 52)
    # 2027-01-01 属 2026 年第 53 周；2027-01-04 是 2027 年第 1 周
    assert rn.week_of(480, datetime(2027, 1, 1)) == (2026, 53)
    assert rn.week_of(480, datetime(2027, 1, 4)) == (2027, 1)
    assert rn.build_name("AD", "ENT", "SM", 51, 2026, 1) == "AD-ENT-SM-51-26-1"
    assert rn.build_name("81", "ENT", "MM", 1, 2105, 149) == "81-ENT-MM-1-05-149"


def test_rn_serial_per_location_and_week_like_requirement(w, api, sql, monkeypatch):
    """需求表的 7 次增加：AD、AD、81、82、81（第 51 周）→ AD、81（第 52 周），流水号 1、2、1、1、2、1、1。"""
    org = w.org(uid("O")[:10], "深汕")
    emp = _emp()
    op = w.user(emp, "operator", org)
    opts = ok(api.get(f"{BASE}/options", op))
    assert [f["code"] for f in opts["factories"]] == [org]
    assert [o["code"] for o in opts["locations"]] == ["AD", "81", "82"]
    assert [o["code"] for o in opts["modes"]] == ["SM", "MM"]
    assert opts["file_type"] == "ENT" and "filler" not in opts.body

    monkeypatch.setattr(rn.util, "now", lambda: datetime(2026, 12, 16, 2))  # 东八区 12-16，第 51 周
    names = [_one(_add(api, op, org, loc))["report_name"] for loc in ("AD", "AD", "81", "82", "81")]
    monkeypatch.setattr(rn.util, "now", lambda: datetime(2026, 12, 23, 2))  # 第 52 周：每周从 1 开始
    names += [_one(_add(api, op, org, loc))["report_name"] for loc in ("AD", "81")]
    assert names == [
        "AD-ENT-SM-51-26-1",
        "AD-ENT-SM-51-26-2",
        "81-ENT-SM-51-26-1",
        "82-ENT-SM-51-26-1",
        "81-ENT-SM-51-26-2",
        "AD-ENT-SM-52-26-1",
        "81-ENT-SM-52-26-1",
    ]
    # 模式类型不分开计数：同一位置同一周接着排
    assert _one(_add(api, op, org, "AD", "MM"))["report_name"] == "AD-ENT-MM-52-26-2"

    row = sql.one("SELECT * FROM rpt_rn_report WHERE report_name = 'AD-ENT-SM-51-26-1'")
    assert "filler" not in row and row["created_by"] == emp and row["factory_code"] == org
    assert (row["location"], row["file_type"], row["mode_type"], row["year_no"], row["week_no"], row["serial_no"]) == (
        "AD",
        "ENT",
        "SM",
        2026,
        51,
        1,
    )
    # 查询条件：组织、工厂位置、产品文件类型、模式类型、年（2 位）、周
    got = ok(api.get(BASE + q(factory_code=org, location="AD", file_type="ENT", year=26, week=51), op))
    assert got["total"] == 2 and [x["report_name"] for x in got["items"]] == ["AD-ENT-SM-51-26-2", "AD-ENT-SM-51-26-1"]
    assert ok(api.get(BASE + q(mode_type="MM"), op))["total"] == 1
    assert ok(api.get(BASE + q(keyword="82-ENT"), op))["total"] == 1
    # 每次新增都留痕迹
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_RN_CREATE' AND result = 'OK'") == 8


def test_rn_batch_generate_idempotent(w, api, sql):
    """批量生成：一次 n 个，同一位置同一周连续排号；重复提交返回原来那一批，不再排号；数量须为 1～50。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    _one(_add(api, op, org, "AD"))
    key = uid("k")
    first = ok(_add(api, op, org, "AD", key=key, qty=5))
    assert first["duplicate"] is False
    assert [x["serial_no"] for x in first["items"]] == [2, 3, 4, 5, 6]
    assert all(x["report_name"].endswith(f"-{x['serial_no']}") for x in first["items"])
    again = ok(_add(api, op, org, "AD", key=key, qty=5))
    assert again["duplicate"] is True and [x["id"] for x in again["items"]] == [x["id"] for x in first["items"]]
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == 6
    # 别的位置不受影响；下一批接着排
    assert [x["serial_no"] for x in ok(_add(api, op, org, "81", qty=2))["items"]] == [1, 2]
    assert _one(_add(api, op, org, "AD"))["serial_no"] == 7
    # 一批只记一条痕迹（名称范围 + 数量）
    a = sql.one("SELECT * FROM sn_audit WHERE action = 'REPORT_RN_CREATE' AND request_no = %s", key)
    assert a["qty"] == 5 and a["start_sn"].endswith("-2") and a["end_sn"].endswith("-6") and a["batch_no"] == "2-6"
    for bad in (0, 51, -1, "x", 2.5):
        assert _add(api, op, org, "AD", qty=bad).code in ("REPORT_RN_QTY", "VALIDATION"), bad
    assert _add(api, op, org, "AD", qty=51).code == "REPORT_RN_QTY"
    assert _add(api, op, org, "AD", key="k" * 57).code == "VALIDATION"
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == 9
    # 最多 50 个
    assert len(ok(_add(api, op, org, "82", qty=50))["items"]) == 50


def test_rn_batch_delete_hidden_not_reused_and_export(w, api, sql):
    """删除（可批量）：页面、查询、导出都不再显示；库里留行打标记；名称与流水号不回收；已删的跳过。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    items = ok(_add(api, op, org, "82", qty=4))["items"]
    ids = [x["id"] for x in items]
    got = ok(api.post(f"{BASE}/batch-delete", m(ids=ids[:2]), op))
    assert got["deleted"] == 2 and got["skipped"] == 0
    # 再删：已删的跳过，只删还在的
    got = ok(api.post(f"{BASE}/batch-delete", m(ids=ids[1:3]), op))
    assert got["deleted"] == 1 and got["skipped"] == 1 and got["names"] == [items[2]["report_name"]]
    assert api.post(f"{BASE}/batch-delete", m(ids=ids[:3]), op).code == "REPORT_RN_NOT_FOUND"
    assert api.post(f"{BASE}/batch-delete", m(ids=[]), op).code == "REPORT_RN_DELETE_COUNT"
    assert api.post(f"{BASE}/batch-delete", m(ids=list(range(1, 502))), op).code == "REPORT_RN_DELETE_COUNT"

    page = ok(api.get(BASE, op))
    assert page["total"] == 1 and page["items"][0]["id"] == ids[3]
    # 库里留行、打删除标记（删除人记下）
    gone = sql.one("SELECT * FROM rpt_rn_report WHERE id = %s", ids[0])
    assert gone["status"] == 0 and gone["voided_by"] and gone["voided_at"] is not None
    # 名称与流水号不回收：下一个接着排 5
    nxt = _one(_add(api, op, org, "82"))
    assert nxt["serial_no"] == 5
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_RN_DELETE' AND result = 'OK'") == 3

    res = api.call("GET", BASE + "/export", None, op)
    assert res.status == 200
    rows = xlsx_rows(res.raw)
    # 与页面列表同一顺序（2026-12-21 确认）
    head = ["序号", "工厂位置", "产品文件类型", "模式类型", "周", "年", "周流水号", "电子档测试报告名称", "创建人"]
    assert rows[0] == [*head, "创建时间"]
    assert [r[7] for r in rows[1:]] == [items[3]["report_name"], nxt["report_name"]]


def test_rn_rejects_other_org_and_bad_options(w, api):
    mine, other = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", mine)
    assert _add(api, op, other, "AD").code == "REPORT_RN_FACTORY"
    # 直接输入的值可为任意字符，但须 1～16 个、不能有换行 / 制表符；不合格的不加进下拉
    assert _add(api, op, mine, "AD", "").code == "REPORT_RN_OPTION_CODE"
    assert _add(api, op, mine, "A" * 17).code == "REPORT_RN_OPTION_CODE"
    assert _add(api, op, mine, "A\nB").code == "REPORT_RN_OPTION_CODE"
    assert _add(api, op, mine, "A\tB").code == "REPORT_RN_OPTION_CODE"
    assert api.post(BASE, m(factory_code=mine, location="AD", mode_type="SM", idem_key="bad key!"), op).code == (
        "VALIDATION"
    )


def test_rn_options_managed_by_any_account(w, api, admin):
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    aud = w.user(_emp(), "auditor", org)
    # 所有页面账户都可维护：普通操作员新增、审计员停用 / 启用
    ok(api.post(f"{BASE}/options", m(kind="location", code="83"), op))
    ok(api.post(f"{BASE}/options/state", m(kind="mode", code="MM", enabled=False), aud))
    ok(api.post(f"{BASE}/options/state", m(kind="mode", code="MM", enabled=True), aud))
    assert api.post(f"{BASE}/options", m(kind="location", code="83"), admin).code == "REPORT_RN_OPTION_EXISTS"
    assert api.post(f"{BASE}/options", m(kind="location", code="8\n3"), admin).code == "REPORT_RN_OPTION_CODE"
    assert api.post(f"{BASE}/options", m(kind="other", code="X"), admin).code == "VALIDATION"
    assert _one(_add(api, op, org, "83"))["report_name"].startswith("83-ENT-SM-")
    # 停用后不能再选，已登记的照常查得到；可重新启用
    ok(api.post(f"{BASE}/options/state", m(kind="location", code="83", enabled=False), admin))
    assert _add(api, op, org, "83").code == "REPORT_RN_OPTION"
    assert ok(api.get(BASE + q(location="83"), op))["total"] == 1
    ok(api.post(f"{BASE}/options/state", m(kind="location", code="83", enabled=True), admin))
    assert _one(_add(api, op, org, "83"))["serial_no"] == 2


def test_rn_concurrent_same_location_no_duplicate(app_client, w, api, sql):
    """多人同时排同一位置：计数器行锁串行，流水号 1..n 不重复、不跳号；不同位置互不影响。"""
    org = w.org(uid("O")[:10])
    w.user(_emp(), "operator", org)
    cu = CurrentUser(None, "rn-test", "并发", "operator", None, "PAGE", None, (org,))
    errors: list[BaseException] = []

    def run(loc: str, i: int) -> None:
        try:
            # AD 一次 1～3 个（批量），81 一次 1 个
            qty = 1 + i % 3 if loc == "AD" else 1
            rn.create(cu, m(factory_code=org, location=loc, mode_type="SM", qty=qty, idem_key=f"c-{loc}-{i}"))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run, args=(loc, i)) for i in range(10) for loc in ("AD", "81")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    for loc in ("AD", "81"):
        serials = [
            r["serial_no"]
            for r in sql.all("SELECT serial_no FROM rpt_rn_report WHERE location = %s ORDER BY serial_no", loc)
        ]
        want = sum(1 + i % 3 for i in range(10)) if loc == "AD" else 10
        assert serials == list(range(1, want + 1)), (loc, serials)
    assert sql.count("SELECT COUNT(DISTINCT report_name) FROM rpt_rn_report") == 19 + 10


def test_rn_year_week_editable(w, api, sql, monkeypatch):
    """年、周可手动改：默认当周；改了按「位置 + 所选年 + 周」各自排号；周不能超过该年的 ISO 周数；痕迹注明手动指定。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    monkeypatch.setattr(rn.util, "now", lambda: datetime(2026, 12, 16, 2))  # 当周：2026 年第 51 周
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-51-26-1"

    def add_yw(year, week, qty=None):
        body = m(factory_code=org, location="AD", mode_type="SM", idem_key=uid("k"), year=year, week=week)
        if qty is not None:
            body["qty"] = qty
        return api.post(BASE, body, op)

    # 补录上一周（年 2 位）：那一周从 1 起；同一周接着排
    assert [x["report_name"] for x in ok(add_yw(26, 50, 2))["items"]] == ["AD-ENT-SM-50-26-1", "AD-ENT-SM-50-26-2"]
    assert _one(add_yw(2026, 50))["serial_no"] == 3
    # 改成当周与不传一样，接着当周的号
    assert _one(add_yw(26, 51))["report_name"] == "AD-ENT-SM-51-26-2"
    # 2026 年有 53 周，2027 年只有 52 周
    assert _one(add_yw(26, 53))["report_name"] == "AD-ENT-SM-53-26-1"
    assert add_yw(27, 53).code == "REPORT_RN_WEEK"
    assert add_yw(26, 0).code == "REPORT_RN_WEEK"
    assert add_yw(1999, 10).code == "REPORT_RN_YEAR"
    assert add_yw(2100, 10).code == "REPORT_RN_YEAR"
    # 预览用：某位置某周已排到的流水号
    assert ok(api.get(f"{BASE}/seq" + q(location="AD", year=26, week=50), op))["last_no"] == 3
    assert ok(api.get(f"{BASE}/seq" + q(location="ad", year=2026, week=52), op))["last_no"] == 0
    # 痕迹注明手动指定（当周的不注明）
    infos = [
        r["detail"]
        for r in sql.all("SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_CREATE' AND result = 'OK' ORDER BY id")
    ]
    assert ["手动指定年周" in (d or "") for d in infos] == [False, True, True, False, True]


def test_rn_options_typed_or_picked(w, api, sql):
    """工厂位置、产品文件类型、模式类型可下拉选、也可直接输入：新值（原样保留）自动加进下拉并留痕迹；停用的不能用；
    产品文件类型不传为 ENT，默认选项 ENT 首次用到时自动补上。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    opts = ok(api.get(f"{BASE}/options", op))
    assert opts["file_type"] == "ENT" and [o["code"] for o in opts["file_types"]] == ["ENT"]
    # 不传文件类型：ENT
    assert _one(_add(api, op, org, "AD"))["report_name"].startswith("AD-ENT-SM-")
    # 直接输入新值（原样保留、去首尾空格）：位置 A9、文件类型 RPT、模式 QC
    body = m(factory_code=org, location=" A9 ", file_type="RPT", mode_type="QC", idem_key=uid("k"))
    got = _one(api.post(BASE, body, op))
    assert got["report_name"].startswith("A9-RPT-QC-") and got["serial_no"] == 1 and got["file_type"] == "RPT"
    opts = ok(api.get(f"{BASE}/options", op))
    assert "A9" in [o["code"] for o in opts["locations"]]
    assert [o["code"] for o in opts["file_types"]] == ["ENT", "RPT"]
    assert "QC" in [o["code"] for o in opts["modes"]]
    typed = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_RN_OPTION' AND detail LIKE '%%生成时输入%%'"
    assert sql.count(typed) == 3
    # 再输一次同样的值：直接用，不重复加
    body = m(factory_code=org, location="A9", file_type="RPT", mode_type="QC", idem_key=uid("k"))
    assert _one(api.post(BASE, body, op))["serial_no"] == 2
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_option WHERE kind = 'file' AND code = 'RPT'") == 1
    # 停用的不能用（输入或下拉都一样），按文件类型筛选
    ok(api.post(f"{BASE}/options/state", m(kind="file", code="RPT", enabled=False), op))
    body = m(factory_code=org, location="AD", file_type="RPT", mode_type="SM", idem_key=uid("k"))
    assert api.post(BASE, body, op).code == "REPORT_RN_OPTION"
    assert ok(api.get(BASE + q(file_type="RPT"), op))["total"] == 2
    assert ok(api.get(BASE + q(file_type="ENT"), op))["total"] == 1


def test_rn_options_any_characters(w, api, sql):
    """可填任意字符（2026-12-21）：中文、小写、「-」、空格都原样写进名称；区分大小写（ad 与 AD 各自排号）；
    名称超过 64 个字符的不生成、不占号；「-」拼出的名称撞了已有的，不重复生成。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)

    def add(loc, ft, mode, qty=None):
        body = m(factory_code=org, location=loc, file_type=ft, mode_type=mode, idem_key=uid("k"))
        if qty is not None:
            body["qty"] = qty
        return api.post(BASE, body, op)

    got = _one(add("深汕 A栋", "报告/v2", "qc_1"))
    assert got["report_name"] == f"深汕 A栋-报告/v2-qc_1-{got['week']}-{got['year']:02d}-1"
    assert got["location"] == "深汕 A栋" and got["file_type"] == "报告/v2" and got["mode_type"] == "qc_1"
    opts = ok(api.get(f"{BASE}/options", op))
    assert "深汕 A栋" in [o["code"] for o in opts["locations"]] and "报告/v2" in [o["code"] for o in opts["file_types"]]
    # 区分大小写：ad 与 AD 是两个位置，各自从 1 起
    assert _one(add("ad", "ENT", "SM"))["serial_no"] == 1
    assert _one(add("AD", "ENT", "SM"))["serial_no"] == 1
    assert ok(api.get(BASE + q(location="ad"), op))["total"] == 1
    # 预览用的流水号也区分大小写
    got = ok(api.get(f"{BASE}/seq" + q(location="深汕 A栋", year=got["year_full"], week=got["week"]), op))
    assert got["last_no"] == 1
    # 16 个字符的三项 + 50 个：名称最长 16*3 + 「-」5 个 + 周年 4 + 流水号 2 = 59，不超 64
    long16 = "长" * 16
    assert len(ok(add(long16, long16, long16, 50))["items"]) == 50
    # 名称超过 64 个字符（流水号到 1 亿：50 + 「-周-年-」7 + 9 = 66）：不生成、不占号
    sql.exec("UPDATE rpt_rn_seq SET last_no = 99999999 WHERE location = %s", long16)
    assert add(long16, long16, long16).code == "REPORT_RN_NAME_LONG"
    assert sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = %s", long16) == 99999999
    # 「-」拼出同一个名称：A-B + C 与 A + B-C 都是 A-B-C-…-1，后一个提示已存在，不重复生成
    assert _one(add("A-B", "C", "SM"))["serial_no"] == 1
    assert add("A", "B-C", "SM").code == "REPORT_RN_NAME_DUP"
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report WHERE report_name LIKE 'A-B-C-%%'") == 1
