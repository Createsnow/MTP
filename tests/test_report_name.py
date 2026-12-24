"""登记管理 · 报告命名排号（模块 report，2026-12-18，按需求表「数据报告命名排号」）。

- 名称 = 工厂位置-产品文件类型（固定 ENT）-模式类型-周-年（2 位）-周流水号，如 AD-ENT-SM-51-26-1；
- 周流水号按「工厂位置 + 年 + 周」各自从 1 起自增，每周从 1 开始（与模式类型、组织无关）；名称不可重复；
- 周、年取组织时区的当天（ISO 周）；创建人取登录账户（需求表的「填写人-厂区」列不要）；
- 组织限登录账户的授权组织；工厂位置、模式类型须是启用的下拉选项（所有页面账户都可维护，只增不删）；
- 批量生成（1～50 个，连续流水号）；幂等键：重复提交返回原来那一批；
- 名称各段可开关、可换顺序，另可加月、日、自定义（parts，2026-12-23）；流水号按名称里有的位置、年、月、周、日计数，
  与已有名称相同时整批顺延；流水号可手动填；
- 导入（2026-12-24）：按列名认列、先检查后导入，已有的跳过，没有流水号和名称的行由系统排号；
- 删除（可批量）：页面、查询、导出不再显示，名称与流水号不回收；并发排号不撞号、不跳号；每步留操作痕迹。
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

import pytest
from conftest import DB, PASSWORD, USER, _host_port, m, ok, q, raw_conn, uid, xlsx_rows
from openpyxl import Workbook
from pymysql.err import IntegrityError

from app.core.security import CurrentUser
from app.db.migrate import HISTORY, HISTORY_DDL, migrations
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

    def name(loc, mode, week, year, serial):
        vals = {"location": loc, "file_type": "ENT", "mode_type": mode, "week": week, "year": year}
        return rn.build_name([rn.Part(k, vals.get(k)) for k in rn.DEFAULT_PARTS], serial)

    assert name("AD", "SM", 51, 2026, 1) == "AD-ENT-SM-51-26-1"
    assert name("81", "MM", 1, 2105, 149) == "81-ENT-MM-1-05-149"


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
    head = ["序号", "工厂位置", "产品文件类型", "模式类型", "自定义", "年", "月", "周", "日", "周流水号"]
    assert rows[0] == [*head, "电子档测试报告名称", "创建人", "创建时间"]
    assert [r[10] for r in rows[1:]] == [items[3]["report_name"], nxt["report_name"]]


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
    名称超过 64 个字符的不生成、不占号；「-」拼出的名称撞了已有的，流水号顺延。"""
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
    # 「-」拼出同一个名称：A-B + C 与 A + B-C 都是 A-B-C-…-1，后一个顺延到 2（2026-12-23 起，原来报名称已存在）
    assert _one(add("A-B", "C", "SM"))["serial_no"] == 1
    assert _one(add("A", "B-C", "SM"))["serial_no"] == 2
    assert _one(add("A", "B-C", "SM"))["serial_no"] == 3
    assert sql.count("SELECT COUNT(DISTINCT report_name) FROM rpt_rn_report WHERE report_name LIKE 'A-B-C-%%'") == 3


# ------------------------------------------------ 名称各段可开关、换顺序，加月、日、自定义（2026-12-23）


def _p(*items) -> list[dict]:
    """_p("location=AD", "extra=RoHS", "month", "serial") → parts。"""
    out = []
    for x in items:
        k, _, v = x.partition("=")
        out.append({"k": k, "v": v} if v else {"k": k})
    return out


def _add_parts(api, tok, org, parts, qty=1, key=None):
    return api.post(BASE, m(factory_code=org, parts=parts, qty=qty, idem_key=key or uid("k")), tok)


def _preview(api, tok, org, parts, qty=1):
    return api.get(f"{BASE}/preview" + q(factory_code=org, qty=qty, parts=json.dumps(parts)), tok)


@pytest.fixture
def day(monkeypatch):
    """设定「现在」（UTC）；组织时区为东八区。"""
    return lambda *d: monkeypatch.setattr(rn.util, "now", lambda: datetime(*d, 2))


def test_rn_parts_switch_order_extra_month_day(w, api, sql, day):
    """各段可不写、可换顺序；月、日、多段自定义；流水号位置也可换。没有的段存空；默认格式与原来一样、接同一个计数。"""
    day(2026, 12, 23)  # 第 52 周
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    base = _p("location=AD", "file_type=ENT", "mode_type=SM", "week", "year", "serial")
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-52-26-1"
    assert _one(_add_parts(api, op, org, base))["report_name"] == "AD-ENT-SM-52-26-2"
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-52-26-3"

    def name(*items, qty=1):
        return [x["report_name"] for x in ok(_add_parts(api, op, org, _p(*items), qty))["items"]]

    # 去掉文件类型：还是按「AD + 26 年 + 52 周」接着排
    assert name("location=AD", "mode_type=SM", "week", "year", "serial") == ["AD-SM-52-26-4"]
    # 去掉周：按年计数，从 1 起；两段自定义
    parts = ("location=AD", "mode_type=SM", "extra=RoHS", "extra=V2", "year", "serial")
    assert name(*parts, qty=2) == ["AD-SM-RoHS-V2-26-1", "AD-SM-RoHS-V2-26-2"]
    # 月、日，自定义放最前，流水号放中间
    got = _one(_add_parts(api, op, org, _p("extra=甲 a", "location=AD", "serial", "year", "month", "day")))
    assert got["report_name"] == "甲 a-AD-1-26-12-23"
    assert (got["extra"], got["month"], got["day"], got["week"], got["year_full"]) == ("甲 a", 12, 23, 0, 2026)
    assert (got["file_type"], got["mode_type"]) == ("", "")
    # 只有自定义
    assert name("extra=X", "serial") == ["X-1"]

    page = ok(api.get(BASE + q(keyword="RoHS"), op))
    assert page["total"] == 2 and {x["extra"] for x in page["items"]} == {"RoHS-V2"}
    # 没有年的记录不出现在年份筛选里
    assert ok(api.get(f"{BASE}/options", op))["years"] == [2026]
    # 导出：没有的段留空
    rows = xlsx_rows(api.call("GET", BASE + "/export", None, op).raw)
    by = {r[10]: [str(c or "") for c in r[1:10]] for r in rows[1:]}
    assert by["X-1"] == ["", "", "", "X", "", "", "", "", "1"]
    assert by["甲 a-AD-1-26-12-23"] == ["AD", "", "", "甲 a", "26", "12", "", "23", "1"]
    assert by["AD-ENT-SM-52-26-1"] == ["AD", "ENT", "SM", "", "26", "", "52", "", "1"]
    # 没刷新的旧页面：预览用的流水号不受别的格式影响
    assert ok(api.get(f"{BASE}/seq" + q(location="AD", year=26, week=52), op))["last_no"] == 4


def test_rn_parts_counter_restarts_by_date(w, api, sql, day):
    """流水号按名称里有的时间段计数：有日每天从 1 起、有月每月从 1 起、只有年每年从 1 起、都没有则一直累计。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)

    def add(*dates):
        return _one(_add_parts(api, op, org, _p("location=AD", *dates, "serial")))["report_name"]

    day(2026, 12, 30)
    assert [add("year", "month", "day"), add("year", "month", "day")] == ["AD-26-12-30-1", "AD-26-12-30-2"]
    assert [add("year", "month"), add("year"), add()] == ["AD-26-12-1", "AD-26-1", "AD-1"]
    assert add("week", "year") == "AD-53-26-1"
    day(2026, 12, 31)
    assert [add("year", "month", "day"), add("year", "month"), add("year")] == [
        "AD-26-12-31-1",
        "AD-26-12-2",
        "AD-26-2",
    ]
    day(2027, 1, 1)
    # 只用周时年取 ISO 周所属的年（2026 年第 53 周）；有月日或没有周时取日历年
    assert add("week", "year") == "AD-53-26-2"
    assert [add("year", "month", "day"), add("year", "month"), add("year"), add()] == [
        "AD-27-1-1-1",
        "AD-27-1-1",
        "AD-27-1",
        "AD-2",
    ]


def test_rn_parts_skip_taken_names(w, api, sql, day):
    """不同格式拼出同一个名称时整批顺延、保持连续；预览与实际一致；计数器接在顺延后的号上。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    day(2026, 6, 24)  # 第 26 周、26 年
    wk, yr = _p("location=AD", "week", "serial"), _p("location=AD", "year", "serial")
    assert [x["report_name"] for x in ok(_add_parts(api, op, org, wk, 3))["items"]] == ["AD-26-1", "AD-26-2", "AD-26-3"]
    # 预览不占号
    for _ in range(2):
        assert ok(_preview(api, op, org, yr, 2))["first"] == "AD-26-4"
    assert [x["report_name"] for x in ok(_add_parts(api, op, org, yr, 2))["items"]] == ["AD-26-4", "AD-26-5"]
    assert _one(_add_parts(api, op, org, wk))["report_name"] == "AD-26-6"
    assert _one(_add_parts(api, op, org, yr))["report_name"] == "AD-26-7"
    # 已删除的名称也不再用
    ids = [x["id"] for x in ok(api.get(BASE, op))["items"]]
    ok(api.post(f"{BASE}/batch-delete", m(ids=ids), op))
    assert _one(_add_parts(api, op, org, wk))["report_name"] == "AD-26-8"
    # 连着很多个被占用（超过一次查的 100 个）：中间只空 2 个放不下 3 个，继续往后
    ok(_add_parts(api, op, org, _p("location=B", "week", "serial"), 50))
    ok(_add_parts(api, op, org, _p("location=B", "week", "serial"), 50))
    ok(_add_parts(api, op, org, _p("location=B", "week", "serial"), 50))
    sql.exec("UPDATE rpt_rn_report SET report_name = CONCAT('gone', id) WHERE report_name IN ('B-26-60', 'B-26-61')")
    assert ok(_preview(api, op, org, _p("location=B", "year", "serial"), 3))["last"] == "B-26-153"
    assert ok(_preview(api, op, org, _p("location=B", "year", "serial"), 2))["first"] == "B-26-60"
    skipped = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_RN_CREATE' AND detail LIKE '%%跳过已有名称%%'"
    assert sql.count(skipped) == 4


def test_rn_parts_manual_dates(w, api, sql, day):
    """年月周日可各自手动改并校验；改了的留痕迹。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)

    def add(*items):
        return _add_parts(api, op, org, _p("location=AD", *items, "serial"))

    assert _one(add("year", "month=2", "day=28"))["report_name"] == "AD-26-2-28-1"
    assert add("year", "month=2", "day=29").code == "REPORT_RN_DAY"
    assert _one(add("month=2", "day=29"))["report_name"] == "AD-2-29-1"  # 没有年：2 月按 29 天
    assert _one(add("year=28", "month=2", "day=29"))["report_name"] == "AD-28-2-29-1"
    assert _one(add("day=31"))["report_name"] == "AD-31-1"
    assert add("day=32").code == "REPORT_RN_DAY" and add("month=13").code == "REPORT_RN_MONTH"
    assert add("month=0").code == "REPORT_RN_MONTH" and add("month=x").code == "REPORT_RN_MONTH"
    assert add("year=1999").code == "REPORT_RN_YEAR"
    assert add("year=27", "week=53").code == "REPORT_RN_WEEK"
    assert _one(add("week=53"))["report_name"] == "AD-53-1" and add("week=54").code == "REPORT_RN_WEEK"
    d = sql.one("SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_CREATE' AND result = 'OK' ORDER BY id LIMIT 1")
    assert "手动指定年月日，当天为12 月 / 23 日 / 2026 年" in d["detail"]


def test_rn_parts_week53_in_january(w, api, sql, day):
    """2027-01-01 是 2026 年第 53 周：名称里同时有年（日历年）、周和月 / 日时周为 53；计数规则不变。"""
    day(2027, 1, 1)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)

    def add(*items):
        return _add_parts(api, op, org, _p("location=AD", *items, "serial"))

    assert _one(add("week", "year", "month", "day"))["report_name"] == "AD-53-27-1-1-1"
    assert _one(add("week", "year", "month", "day"))["serial_no"] == 2
    assert _one(add("week", "year", "month"))["report_name"] == "AD-53-27-1-1"
    assert _one(add("week=53", "year=27", "day"))["report_name"] == "AD-53-27-1-2"  # 与上一个同名，顺延
    assert _one(add("week", "year"))["report_name"] == "AD-53-26-1"  # 默认的年、周不变
    # 其他情况照旧：没有月日、不是 1 月、上一年只有 52 周的，不能填 53
    for bad in (("week=53", "year=27"), ("week=53", "year=27", "month=2"), ("week=54", "year=27", "month=1")):
        assert add(*bad).status in (400, 422)
    assert add("week=53", "year=28", "month=1").code == "REPORT_RN_WEEK"
    # 导出后能导回
    out = api.call("GET", BASE + "/export", None, op).raw
    sql.exec("DELETE FROM rpt_rn_report")
    assert _import(api, op, org, out)[1]["imported"] == 5


def test_rn_parts_rejected(w, api, sql, day):
    """不合格的组成不生成、不占号、不加下拉；预览的校验与生成相同，且不把新值加进下拉。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    bad = [
        (_p("serial"), "REPORT_RN_PARTS"),
        (_p("location=AD"), "VALIDATION"),
        ([], "VALIDATION"),
        (_p("location=AD", "location=81", "serial"), "VALIDATION"),
        (_p("location=AD", "serial", "serial"), "VALIDATION"),
        (_p("other=1", "serial"), "VALIDATION"),
        (_p("location=AD", "extra", "serial"), "REPORT_RN_EXTRA"),
        (_p("extra=" + "长" * 33, "serial"), "REPORT_RN_EXTRA"),
        ([{"k": "extra", "v": "a\nb"}, {"k": "serial"}], "REPORT_RN_EXTRA"),
        (_p(*["extra=a"] * 6, "serial"), "REPORT_RN_EXTRA"),
        (_p("location", "serial"), "REPORT_RN_OPTION_CODE"),
        (_p("location=NEW", "month=13", "serial"), "REPORT_RN_MONTH"),
        (_p("extra=" + "a" * 32, "extra=" + "b" * 32, "serial"), "REPORT_RN_NAME_LONG"),
    ]
    for parts, code in bad:
        assert _add_parts(api, op, org, parts).code == code, parts
        assert _preview(api, op, org, parts).code == code, parts
    assert api.get(f"{BASE}/preview" + q(factory_code=org, parts="{"), op).code == "VALIDATION"
    assert api.get(f"{BASE}/preview" + q(factory_code=org), op).code == "VALIDATION"
    assert _preview(api, op, "没有的组织", _p("location=AD", "serial")).code == "REPORT_RN_FACTORY"
    assert ok(_preview(api, op, org, _p("location=NEW", "serial")))["first"] == "NEW-1"
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_option WHERE code = 'NEW'") == 0
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == 0 and sql.count("SELECT COUNT(*) FROM rpt_rn_seq") == 0
    # 5 段自定义可以；停用的选项预览与生成都不行；幂等照旧
    assert _one(_add_parts(api, op, org, _p(*["extra=a"] * 5, "serial")))["extra"] == "a-a-a-a-a"
    ok(api.post(f"{BASE}/options/state", m(kind="location", code="82", enabled=False), op))
    off = _p("location=82", "serial")
    assert _preview(api, op, org, off).code == _add_parts(api, op, org, off).code == "REPORT_RN_OPTION"
    key = uid("k")
    one = ok(_add_parts(api, op, org, _p("location=AD", "day", "serial"), 2, key))
    two = ok(_add_parts(api, op, org, _p("location=AD", "day", "serial"), 2, key))
    assert two["duplicate"] and [x["id"] for x in two["items"]] == [x["id"] for x in one["items"]]


def test_rn_parts_concurrent_formats_same_names(app_client, w, api, sql, day):
    """两种格式（26 周、26 年）同时生成会拼出相同的名称：各自顺延，不报错、不重名，每批内连续。"""
    day(2026, 6, 24)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    api.get(f"{BASE}/options", op)
    got, bad = [], []

    def run(kind):
        for _ in range(4):
            res = _add_parts(api, op, org, _p("location=AD", kind, "serial"), 3)
            (got if res.status == 200 else bad).append(res)

    ts = [threading.Thread(target=run, args=(k,)) for k in ("week", "year") * 2]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not bad, [x.body for x in bad]
    names = [x["report_name"] for r in got for x in r["items"]]
    assert len(names) == len(set(names)) == 48
    for r in got:
        s = [x["serial_no"] for x in r["items"]]
        assert s == [s[0], s[0] + 1, s[0] + 2]


def test_rn_manual_serial(w, api, sql, day):
    """手动填流水号：从填的号起连续；填大了之后自动接着排，补漏号不影响；用过的（含已删除、别的模式）报错、不顺延。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    tok = w.user(_emp(), "operator", org)
    api.get(f"{BASE}/options", tok)

    def ps(serial=None, mode="SM"):
        return [{"k": "location", "v": "AD"}, {"k": "mode_type", "v": mode}, {"k": "week"}, {"k": "year"}] + [
            {"k": "serial", "v": serial} if serial is not None else {"k": "serial"}
        ]

    def nos(res):
        return [x["serial_no"] for x in ok(res)["items"]]

    def last():
        return sql.count("SELECT last_no FROM rpt_rn_seq")

    assert nos(_add_parts(api, tok, org, ps(5), 2)) == [5, 6]  # 第一次用这一组也能填
    assert nos(_add_parts(api, tok, org, ps())) == [7]
    assert nos(_add_parts(api, tok, org, ps("2"), 2)) == [2, 3]
    assert last() == 7
    assert ok(_preview(api, tok, org, ps(100), 3))["serial_no"] == 100
    key = uid("k")
    assert nos(_add_parts(api, tok, org, ps(100), 3, key)) == [100, 101, 102]
    again = ok(_add_parts(api, tok, org, ps(100), 3, key))  # 重复提交返回原来那一批，不报「用过」
    assert again["duplicate"] and [x["serial_no"] for x in again["items"]] == [100, 101, 102]
    assert ok(_preview(api, tok, org, ps("")))["serial_no"] == 103  # 空串等于没填
    assert nos(_add_parts(api, tok, org, ps())) == [103]

    used = ok(_add_parts(api, tok, org, ps(50)))["items"][0]
    ok(api.post(f"{BASE}/batch-delete", {"ids": [used["id"]]}, tok))
    before = sql.count("SELECT COUNT(*) FROM rpt_rn_report")
    for body, qty, no in ((ps(3), 1, 3), (ps(3, "MM"), 1, 3), (ps(50), 1, 50), (ps(98), 5, 100)):
        for res in (_preview(api, tok, org, body, qty), _add_parts(api, tok, org, body, qty)):
            assert res.status == 409, str(res)
            assert res.code == "REPORT_RN_SERIAL_USED"
            assert res["params"]["no"] == no
    # 失败的不占号
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == before
    assert last() == 103
    for bad in (0, -1, 1000000, "1.5", "abc"):
        for res in (_preview(api, tok, org, ps(bad)), _add_parts(api, tok, org, ps(bad))):
            assert (res.status, res.code) == (400, "REPORT_RN_SERIAL")
    rows = sql.all(
        "SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_CREATE' AND factory_code = %s "
        "AND detail LIKE '生成%%' ORDER BY id",
        org,
    )
    details = [r["detail"] for r in rows]
    assert ["手动填流水号" in d for d in details] == [True, False, True, True, False, True]


def test_rn_manual_serial_name_taken_by_other_format(w, api, sql, day):
    """不同计数、不同格式拼出的名称相同：手动填的也报「用过」，不改成别的号。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    tok = w.user(_emp(), "operator", org)
    api.get(f"{BASE}/options", tok)
    ok(_add_parts(api, tok, org, [{"k": "extra", "v": "X"}, {"k": "extra", "v": "9"}, {"k": "serial", "v": 4}]))
    other = [{"k": "extra", "v": "X"}, {"k": "month", "v": 9}, {"k": "serial", "v": 4}]
    res = _add_parts(api, tok, org, other)
    assert (res.status, res["params"]) == (409, {"no": 4, "name": "X-9-4"})
    assert ok(_add_parts(api, tok, org, [*other[:2], {"k": "serial", "v": 5}]))["items"][0]["report_name"] == "X-9-5"


def test_rn_manual_serial_concurrent(app_client, w, api, sql, day):
    """同时填同一个号：只有一个成功，其余提示用过；与自动排号同时进行也不撞号。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    tok = w.user(_emp(), "operator", org)
    api.get(f"{BASE}/options", tok)
    base = [{"k": "location", "v": "AD"}, {"k": "week"}]
    out, gate = [], threading.Barrier(8)

    def run(serial):
        gate.wait()
        res = _add_parts(api, tok, org, [*base, {"k": "serial", "v": serial}])
        out.append((serial, res.status, res.code))

    ts = [threading.Thread(target=run, args=(s,)) for s in (20, 20, 20, 20, None, None, None, None)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    manual = [r for r in out if r[0] == 20]
    assert sorted(r[1] for r in manual) == [200, 409, 409, 409]
    assert {r[2] for r in manual if r[1] == 409} == {"REPORT_RN_SERIAL_USED"}
    assert [r[1] for r in out if r[0] is None] == [200] * 4
    nos = [r["serial_no"] for r in sql.all("SELECT serial_no FROM rpt_rn_report")]
    assert len(nos) == len(set(nos)) == 5
    assert sql.count("SELECT last_no FROM rpt_rn_seq") == max(nos)


# ------------------------------------------------ 导入（2026-12-24）

HEAD = ["序号", "工厂位置", "产品文件类型", "模式类型", "自定义", "年", "月", "周", "日", "周流水号"]
HEAD += ["电子档测试报告名称", "创建人", "创建时间"]


def _xlsx(*rows, head=HEAD) -> bytes:
    wb = Workbook()
    for r in ([head] if head else []) + [list(r) for r in rows]:
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _line(loc, mode, week, serial=None, name=None, *, no=1, file="ENT", extra=None, year=26, who=None, at=None):
    return [no, loc, file, mode, extra, year, None, week, None, serial, name, who, at]


def _import(api, tok, org, content, check=False, key=None, auto=False):
    """返回 (状态码, 结果)。"""
    params = {"factory_code": org, "file_name": "历史.xlsx"} | (
        {"check": "true"} if check else {"idem_key": key or uid("k")} | ({"auto": "true"} if auto else {})
    )
    r = api.client.request(
        "POST",
        f"{BASE}/import" + q(**params),
        content=content,
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/octet-stream"},
    )
    return r.status_code, r.json()


def test_rn_import_check_then_import(w, api, sql, day):
    """按列名认列（顺序不限、序号不读）；名称原样登记，没有流水号和名称的确认后才由系统排号；之后自动号接着排；重复导入跳过。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    book = _xlsx(
        _line("AD", "SM", 52, 1, "AD-ENT-SM-52-26-1", no=900, who="张三（A001）", at="2026-12-21 09:30:15"),
        _line(81, "MM", 51, 7, "81-ENT-MM-51-26-7", who="李四", at=datetime(2026, 12, 18, 8, 0)),
        _line("AD", "QC", 52, 3, None),
        _line("AD", "SM", 52),
        [None] * 13,
        _line("AD", "MM", 52),
    )
    # 系统里没有的选项：检查时列出，导入时整个文件不导入、也不自动增加；增加后重新导入
    st, chk = _import(api, op, org, book, check=True)
    assert st == 200, chk
    want = {"row": 4, "column": "模式类型", "value": "QC"}
    assert [(p["code"], p["params"]) for p in chk["problems"]] == [("REPORT_RN_IMPORT_OPTION", want)]
    st, bad = _import(api, op, org, book)
    assert (st, bad["code"], bad["params"]) == (400, "REPORT_RN_IMPORT_OPTION", want)
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == sql.count("SELECT COUNT(*) FROM rpt_rn_seq") == 0
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_option WHERE code = 'QC'") == 0
    ok(api.post(f"{BASE}/options", m(kind="mode", code="QC"), op))
    st, chk = _import(api, op, org, book, check=True)
    assert st == 200 and chk["problems"] == []
    assert (chk["total"], chk["new"], chk["auto"], chk["skipped"], chk["notes"]) == (5, 5, 2, 0, [])
    assert chk["ignored"] == [] and chk["missing"] == []
    want = ["AD-ENT-SM-52-26-1", "81-ENT-MM-51-26-7", "AD-ENT-QC-52-26-3", "AD-ENT-SM-52-26-4", "AD-ENT-MM-52-26-5"]
    assert [x["name"] for x in chk["rows"]] == want
    assert [x["row"] for x in chk["rows"]] == [2, 3, 4, 5, 7]
    # 只检查：什么都没写
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == sql.count("SELECT COUNT(*) FROM rpt_rn_seq") == 0

    # 没有名称和流水号的行：列出将排的名称；没有确认时整个文件不导入
    assert chk["auto_rows"] == [{"row": 5, "name": want[3]}, {"row": 7, "name": want[4]}]
    st, bad = _import(api, op, org, book)
    assert (st, bad["code"], bad["params"]) == (400, "REPORT_RN_IMPORT_AUTO", {"row": "5、7"})
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == sql.count("SELECT COUNT(*) FROM rpt_rn_seq") == 0
    key = uid("k")
    assert _import(api, op, org, book, key=key, auto=True) == (200, {"imported": 5, "skipped": 0, "duplicate": False})
    # 同一次提交重发：不多排号
    assert _import(api, op, org, book, key=key, auto=True)[1]["duplicate"]
    rows = sql.all("SELECT * FROM rpt_rn_report ORDER BY id")
    assert [r["report_name"] for r in rows] == want
    assert [r["serial_no"] for r in rows] == [1, 7, 3, 4, 5]
    assert (rows[0]["created_by"], rows[0]["created_name"]) == ("A001", "张三")
    assert rows[0]["created_at"] == datetime(2026, 12, 21, 1, 30, 15)  # 东八区 → UTC
    assert (rows[1]["created_by"], rows[1]["created_name"]) == ("李四", "")
    assert rows[1]["created_at"] == datetime(2026, 12, 18, 0, 0) and rows[1]["year_no"] == 2026
    assert rows[2]["created_at"] == datetime(2026, 12, 23, 2) and rows[2]["created_name"]
    # 自动号接在导入的最大号之后（按位置、按周）
    assert _one(_add(api, op, org, "AD"))["serial_no"] == 6
    assert ok(api.get(f"{BASE}/seq" + q(location="81", year=26, week=51), op))["last_no"] == 7
    d = sql.one("SELECT detail, qty FROM sn_audit WHERE action = 'REPORT_RN_IMPORT' AND result = 'OK'")
    assert "历史.xlsx" in d["detail"] and "系统排号 2 个" in d["detail"]

    # 导出再导入：都已有，跳过（含已删除的）
    out = api.call("GET", BASE + "/export", None, op).raw
    ids = [x["id"] for x in ok(api.get(BASE, op))["items"]]
    ok(api.post(f"{BASE}/batch-delete", m(ids=ids[:2]), op))
    chk = _import(api, op, org, out, check=True)[1]
    assert (chk["skipped"], chk["new"], chk["rows"]) == (6, 0, [])
    assert _import(api, op, org, out)[1] == {"imported": 0, "skipped": 6, "duplicate": False}


def test_rn_import_roundtrip_custom_formats(w, api, sql, day):
    """各种组成的名称（没有周、换顺序、带月日、自定义、值里带「-」）导出后都能原样导回，含跨年那几天。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    for d in ((2026, 12, 23), (2027, 1, 1), (2027, 1, 5)):
        day(*d)
        for parts in (
            _p("location=A-1", "file_type=ENT", "mode_type=SM", "week", "year", "serial"),
            _p("extra=甲", "serial", "location=AD", "year", "month", "day"),
            _p("location=AD", "extra=x", "extra=y-9", "year", "serial"),
            _p("extra=only", "serial"),
            _p("location=AD", "week", "month", "day", "serial"),
        ):
            ok(_add_parts(api, op, org, parts, 2))
    out = api.call("GET", BASE + "/export", None, op).raw
    cols = "report_name, location, file_type, mode_type, year_no, month_no, week_no, day_no, serial_no, created_by"
    before = sql.all(f"SELECT {cols} FROM rpt_rn_report ORDER BY id")
    seq_sql = "SELECT location, year_no, month_no, week_no, day_no, last_no FROM rpt_rn_seq ORDER BY 1, 2, 3, 4, 5"
    seqs = sql.all(seq_sql)
    sql.exec("DELETE FROM rpt_rn_report")
    sql.exec("DELETE FROM rpt_rn_seq")
    st, chk = _import(api, op, org, out, check=True)
    assert st == 200 and chk["skipped"] == 0, chk["notes"]
    assert _import(api, op, org, out)[1]["imported"] == 30
    assert sql.all(f"SELECT {cols} FROM rpt_rn_report ORDER BY id") == before
    assert sql.all(seq_sql) == seqs
    assert {x["extra"] for x in ok(api.get(BASE + q(page_size=100), op))["items"]} == {"", "甲", "x-y-9", "only"}


def test_rn_import_any_row_when_headers_match(w, api, sql, day):
    """列名对得上、选项系统里都有（停用的也算）就能导入：名称与各列不一致、流水号相同、缺值、认不出的日期都照样登记；只跳过重名与放不下的。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    ok(_add(api, op, org, "AD"))  # AD-ENT-SM-52-26-1
    ok(api.post(f"{BASE}/options/state", m(kind="location", code="82", enabled=False), op))
    ok(api.post(f"{BASE}/options", m(kind="mode", code="QC"), op))
    # 几列、几行的值系统里都没有：同一个值合成一条
    rows = [_line("AB", "SM", 52), _line("AB", "ZZ", 52), _line("AD", "SM", 52), _line("AB", "长" * 17, 52)]
    chk = _import(api, op, org, _xlsx(*rows), check=True)[1]
    assert [(p["params"]["row"], p["params"]["column"]) for p in chk["problems"]] == [
        ("2～3、5", "工厂位置"),
        (3, "模式类型"),
        (5, "模式类型"),
    ]
    # （行，名称，显示的流水号，库里的流水号，状态，提示）
    cases = [
        (_line("AD", "SM", 52, 9, "AD-ENT-SM-52-26-8"), "AD-ENT-SM-52-26-8", 9, 9, "new", []),
        (_line("AD", "MM", 52, 1, "AD-ENT-MM-52-26-1"), "AD-ENT-MM-52-26-1", "1", -1, "new", []),
        (_line("AD", "QC", 52, 1, "AD-ENT-QC-52-26-1"), "AD-ENT-QC-52-26-1", "1", -2, "new", []),
        (_line("AD", "SM", None, 2, "随便写的\n名称", year=None), "随便写的 名称", 2, 2, "new", []),
        (_line("AD", "SM", 52, "甲1", "AD-ENT-SM-52-26-甲1"), "AD-ENT-SM-52-26-甲1", "甲1", -3, "new", []),
        (_line("AD", "SM", 52, None, "AD-ENT-SM-52-26-7"), "AD-ENT-SM-52-26-7", 7, 7, "new", []),  # 从名称里认出
        (_line("AD", "SM", 52, 20250101, "AD-X"), "AD-X", "20250101", -4, "new", []),  # 过大的不进计数器
        (_line("AD", "SM", "第52周", 10, None, year="2026年"), "AD-ENT-SM-52-26-10", 10, 10, "new", []),
        (_line("82", "SM", 60, 3, "82-3", at="昨天"), "82-3", 3, 3, "new", ["VALUE", "TIME"]),
        (_line(None, "SM", 52), "ENT-SM-52-26-1", 1, 1, "auto", []),
        (_line("AD", "SM", 52), "AD-ENT-SM-52-26-11", 11, 11, "auto", []),
        (_line("AD", "SM", 52, 1, "AD-ENT-SM-52-26-1"), None, None, None, "exists", ["EXISTS"]),
        (_line("AD", "SM", 52, 1, "AD-X"), None, None, None, "exists", ["DUP"]),
        (_line("AD", "SM", 52, 30, "长" * 65), None, None, None, "bad", ["NAME_LONG"]),
        (_line(None, None, None, 4, None, file=None, year=None), None, None, None, "bad", ["PARTS"]),
    ]
    book = _xlsx(*(c[0] for c in cases))
    st, chk = _import(api, op, org, book, check=True)
    assert st == 200
    by = {x["row"]: x for x in chk["rows"]}
    for i, (_, name, shown, _no, status, notes) in enumerate(cases, 2):
        got = [n for n in chk["notes"] if n["row"] == i]
        assert [n["code"].rsplit("RN_", 1)[1].removeprefix("IMPORT_") for n in got] == notes
        assert all(n["skipped"] == (status in ("exists", "bad")) for n in got)
        assert (by[i]["name"], by[i]["serial"]) == (name, str(shown)) if name else i not in by
    assert (by[10]["week"], by[10]["created_at"], by[9]["week"], by[9]["year"]) == ("", "", "52", "26")  # 认不出的留空
    assert (chk["new"], chk["auto"], chk["skipped"], chk["problems"]) == (11, 2, 4, [])
    assert _import(api, op, org, book, auto=True)[1] == {"imported": 11, "skipped": 4, "duplicate": False}
    good = [c for c in cases if c[1]]
    rows = sql.all("SELECT report_name, serial_no FROM rpt_rn_report ORDER BY id")[1:]
    assert [(r["report_name"], r["serial_no"]) for r in rows] == [(c[1], c[3]) for c in good]
    # 页面、导出显示文件里的流水号
    page = {x["report_name"]: x["serial_no"] for x in ok(api.get(BASE + q(page_size=100), op))["items"]}
    assert all(page[c[1]] == c[2] for c in good)
    out = xlsx_rows(api.call("GET", BASE + "/export", None, op).raw)
    assert {r[10]: str(r[9]) for r in out[1:]} == {k: str(v) for k, v in page.items()}
    # 原有的自动排号照旧：接在 11 之后，占位的不影响
    assert _one(_add(api, op, org, "AD"))["serial_no"] == 12
    # 再导一次：能认出名称的都已有
    assert _import(api, op, org, _xlsx(*(c[0] for c in good[:9])))[1] == {
        "imported": 0,
        "skipped": 9,
        "duplicate": False,
    }


def test_rn_import_headers(w, api, day):
    """表头：标题行在上面也行、列序不限、旧列名「流水号」也认；列名不同的列提示、不导入；
    一列都不相同、重复列、不是 xlsx、没有数据都拒绝；组织须授权。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    head = ["流水号", "周", "年", "模式类型", " 产品文件类型 ", "工厂位置*", "电子档测试报告名称", "备注"]
    book = _xlsx(["数据报告命名排号"], head, [2, 52, 2026, "SM", "ENT", "AD", None, "x"], head=None)
    st, chk = _import(api, op, org, book, check=True)
    assert st == 200 and chk["rows"][0]["name"] == "AD-ENT-SM-52-26-2" and chk["ignored"] == ["备注"]

    def code(content, tenant=org):
        return [_import(api, op, tenant, content, check=c)[1] for c in (True, False)]

    # 只有几列相同：相同的导入，不同的（工厂、备注）列出来，缺的也列出来
    part = _xlsx([1, "AD", 26, "X-1", "x"], [2, "AD", 26, "X-2", "y"], head=["序号", "工厂", "年", "报告名称", "备注"])
    st, chk = _import(api, op, org, part, check=True)
    assert (chk["columns"], chk["ignored"]) == (["year", "name"], ["工厂", "备注"])
    assert chk["missing"] == ["工厂位置", "产品文件类型", "模式类型", "周", "周流水号"]
    assert _import(api, op, org, part)[1] == {"imported": 2, "skipped": 0, "duplicate": False}
    got = {x["report_name"]: x for x in ok(api.get(BASE, op))["items"]}
    assert (got["X-1"]["location"], got["X-1"]["year"], got["X-2"]["serial_no"]) == ("", 26, "")
    for content, want in (
        (_xlsx(["AD", 52], head=["工厂", "备注"]), "REPORT_RN_IMPORT_HEADER"),
        (_xlsx([1] * 14, head=[*HEAD, "流水号"]), "IMPORT_HEADER_DUPLICATE"),
        (_xlsx(), "IMPORT_EMPTY"),
        (b"not xlsx", "IMPORT_FILE_INVALID"),
        (b"", "IMPORT_EMPTY"),
    ):
        assert [r["code"] for r in code(content)] == [want] * 2
    assert [r["code"] for r in code(book, "没有的组织")] == ["REPORT_RN_FACTORY"] * 2
    tpl = xlsx_rows(api.call("GET", BASE + "/import/template", None, op).raw)
    assert tpl == [HEAD[1:]]


def test_rn_import_concurrent_with_generate(app_client, w, api, sql, day):
    """导入与同一周的自动生成同时进行：都成功、不撞号、不重名。"""
    day(2026, 12, 23)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    api.get(f"{BASE}/options", op)
    book = _xlsx(*[_line(loc, "SM", 52) for loc in ("AD", "81") for _ in range(20)])
    out, gate = [], threading.Barrier(6)

    def run(kind):
        gate.wait()
        if kind == "imp":
            out.append(_import(api, op, org, book, auto=True)[0])
        else:
            out.extend(_add(api, op, org, kind, qty=5).status for _ in range(4))

    ts = [threading.Thread(target=run, args=(k,)) for k in ("imp", "imp", "AD", "AD", "81", "81")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert set(out) == {200} and len(out) == 18
    for loc in ("AD", "81"):
        nos = [r["serial_no"] for r in sql.all("SELECT serial_no FROM rpt_rn_report WHERE location = %s", loc)]
        assert sorted(nos) == list(range(1, 81))


UPGRADE = Path(__file__).resolve().parents[1] / "ops" / "upgrade" / "20261223_report_name.sql"
OLD_V1 = -2057861353
#: 合并前的 V1 里这两张表（正式库、测试库现有的结构）
OLD_TABLES = (
    """CREATE TABLE rpt_rn_seq (
  location VARCHAR(16) NOT NULL, year_no SMALLINT NOT NULL, week_no TINYINT NOT NULL,
  last_no INT NOT NULL DEFAULT 0, updated_at DATETIME NOT NULL, PRIMARY KEY (location, year_no, week_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin""",
    """CREATE TABLE rpt_rn_report (
  id BIGINT NOT NULL AUTO_INCREMENT, report_name VARCHAR(64) NOT NULL, factory_code VARCHAR(64) NOT NULL,
  factory_name VARCHAR(128) NOT NULL DEFAULT '', location VARCHAR(16) NOT NULL, file_type VARCHAR(16) NOT NULL,
  mode_type VARCHAR(16) NOT NULL, year_no SMALLINT NOT NULL, week_no TINYINT NOT NULL, serial_no INT NOT NULL,
  status TINYINT NOT NULL DEFAULT 1, idem_key VARCHAR(64) NOT NULL, created_by VARCHAR(32) NOT NULL,
  created_name VARCHAR(64) NOT NULL DEFAULT '', created_at DATETIME NOT NULL, voided_by VARCHAR(32) NULL,
  voided_name VARCHAR(64) NULL, voided_at DATETIME NULL, PRIMARY KEY (id),
  UNIQUE KEY uk_rpt_rn_name (report_name), UNIQUE KEY uk_rpt_rn_serial (location, year_no, week_no, serial_no),
  UNIQUE KEY uk_rpt_rn_idem (idem_key), KEY ix_rpt_rn_week (year_no, week_no, location),
  KEY ix_rpt_rn_factory (factory_code, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin""",
)
#: 原 V2、V3（已并进 V1）的改表语句：测试环境可能执行过
OLD_ALTERS = (
    "ALTER TABLE rpt_rn_report ADD COLUMN month_no TINYINT NOT NULL DEFAULT 0 AFTER year_no, "
    "ADD COLUMN day_no TINYINT NOT NULL DEFAULT 0 AFTER week_no, ADD COLUMN parts JSON NULL, "
    "DROP INDEX uk_rpt_rn_serial, "
    "ADD UNIQUE KEY uk_rpt_rn_serial (location, year_no, month_no, week_no, day_no, serial_no)",
    "ALTER TABLE rpt_rn_seq ADD COLUMN month_no TINYINT NOT NULL DEFAULT 0 AFTER year_no, "
    "ADD COLUMN day_no TINYINT NOT NULL DEFAULT 0 AFTER week_no, DROP PRIMARY KEY, "
    "ADD PRIMARY KEY (location, year_no, month_no, week_no, day_no)",
)


def _run_upgrade(name: str) -> subprocess.CompletedProcess:
    h, p = _host_port()
    with UPGRADE.open("rb") as f:
        return subprocess.run(
            ["mysql", "-h", h, "-P", str(p), "-u", USER, name],
            env={**os.environ, "MYSQL_PWD": PASSWORD},
            stdin=f,
            capture_output=True,
            text=True,
        )


@pytest.mark.skipif(shutil.which("mysql") is None, reason="需要 mysql 命令行客户端")
@pytest.mark.parametrize("altered", [0, 1, 2])
def test_rn_upgrade_keeps_old_data(altered):
    """已有的库执行 ops/upgrade 脚本（altered：执行过原 V2、V3 的几个）：两张表与当前 V1 完全相同，名称、流水号原样，
    其他表不动，V1 的校验和改成当前的；可重复执行；旧版代码的写法照常可用。"""
    name = f"{DB}_rn_up"
    v1 = migrations()[0]
    with raw_conn(None) as conn, conn.cursor() as c:

        def rows(s: str) -> list[dict]:
            c.execute(s)
            return list(c.fetchall())

        def shape() -> dict:
            out = {}
            for r in rows("SHOW TABLES"):
                t = next(iter(r.values()))
                ddl = rows(f"SHOW CREATE TABLE {t}")[0]["Create Table"]
                out[t] = re.sub(r" AUTO_INCREMENT=\d+", "", ddl)
            return out

        def rebuild(statements) -> None:
            c.execute(f"DROP DATABASE IF EXISTS {name}")
            c.execute(f"CREATE DATABASE {name} CHARACTER SET utf8mb4")
            c.execute(f"USE {name}")
            for s in statements:
                c.execute(s)

        try:
            rebuild([*v1.statements(), HISTORY_DDL])
            want = shape()
            mine = ("CREATE TABLE rpt_rn_seq ", "CREATE TABLE rpt_rn_report ")
            rebuild([s for s in v1.statements() if not s.startswith(mine)] + [*OLD_TABLES, HISTORY_DDL])
            hist = f"INSERT INTO {HISTORY} VALUES (%s,%s,'x','SQL',%s,%s,'u',NOW(),1,1)"
            c.execute(hist, (1, "1", "V1__init.sql", OLD_V1))
            c.execute("INSERT INTO rpt_rn_option VALUES ('mode','新值',0,9,'u',NOW(),NULL,NULL)")
            options = rows("SELECT * FROM rpt_rn_option ORDER BY kind, code")
            old = (
                "INSERT INTO rpt_rn_report(report_name, factory_code, factory_name, location, file_type, mode_type, "
                "year_no, week_no, serial_no, status, idem_key, created_by, created_name, created_at, voided_by) "
                "VALUES (%s,'O','组织','AD','ENT','SM',2026,52,%s,%s,%s,'u','张三',NOW(),%s)"
            )
            seq = (
                "INSERT INTO rpt_rn_seq(location, year_no, week_no, last_no, updated_at) VALUES ('AD',2026,52,1,NOW()) "
                "ON DUPLICATE KEY UPDATE last_no = last_no + 1, updated_at = NOW()"
            )
            c.execute(seq)
            c.execute(seq)
            c.execute(old, ("AD-ENT-SM-52-26-1", 1, 1, "k1", None))
            c.execute(old, ("AD-ENT-SM-52-26-2", 2, 0, "k2", "u2"))
            c.execute("UPDATE rpt_rn_report SET id = 70 WHERE serial_no = 2")
            scripts = ("V2__report_name_parts.sql", "V3__report_name_seq_month_day.sql")
            for i in range(altered):
                c.execute(OLD_ALTERS[i])
                c.execute(hist, (i + 2, str(i + 2), scripts[i], 1))
            if altered:
                c.execute(
                    'UPDATE rpt_rn_report SET month_no = 12, day_no = 23, parts = \'[{"k": "serial"}]\' WHERE id = 70'
                )
            if altered == 2:
                c.execute("INSERT INTO rpt_rn_seq VALUES ('AD',2026,12,0,23,5,NOW())")
            key = ("month_no", "day_no", "parts")
            new = dict.fromkeys(key[:2], 0) | {"parts": None}
            reports = [new | r for r in rows("SELECT * FROM rpt_rn_report ORDER BY id")]
            seqs = [dict.fromkeys(key[:2], 0) | r for r in rows("SELECT * FROM rpt_rn_seq ORDER BY last_no")]

            for _ in range(2):  # 重复执行结果相同
                res = _run_upgrade(name)
                assert res.returncode == 0, res.stderr
                assert res.stdout.splitlines()[-1].split("\t") == ["完成", "2", str(len(seqs))]
                assert shape() == want
                assert rows("SELECT * FROM rpt_rn_report ORDER BY id") == reports
                assert rows("SELECT * FROM rpt_rn_seq ORDER BY last_no") == seqs
                assert rows("SELECT * FROM rpt_rn_option ORDER BY kind, code") == options
                got = rows(f"SELECT version, checksum FROM {HISTORY}")
                assert got == [{"version": "1", "checksum": v1.checksum()}]

            # 旧版代码（回退后）照常排号，唯一键照常把关
            c.execute(seq)
            c.execute(old, ("AD-ENT-SM-52-26-3", 3, 1, "k3", None))
            with pytest.raises(IntegrityError):
                c.execute(old, ("other", 3, 1, "k4", None))
            # 不是这一版 V1 建的库：报错停下，什么都不改
            c.execute(f"UPDATE {HISTORY} SET checksum = 1")
            before = (shape(), rows("SELECT * FROM rpt_rn_report"), rows(f"SELECT * FROM {HISTORY}"))
            res = _run_upgrade(name)
            assert res.returncode != 0 and "more than 1 row" in res.stderr
            assert (shape(), rows("SELECT * FROM rpt_rn_report"), rows(f"SELECT * FROM {HISTORY}")) == before
        finally:
            c.execute(f"DROP DATABASE IF EXISTS {name}")
