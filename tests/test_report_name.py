"""登记管理 · 报告命名排号（模块 report，2026-12-18，按需求表「数据报告命名排号」）。

- 名称 = 工厂位置-产品文件类型（固定 ENT）-模式类型-周-年（2 位）-周流水号，如 AD-ENT-SM-51-26-1；
- 周流水号按「工厂位置 + 年 + 周」各自从 1 起自增，每周从 1 开始（与模式类型、组织无关）；名称不可重复；
- 周、年取组织时区的当天（ISO 周）；创建人取登录账户（需求表的「填写人-厂区」列不要）；
- 组织限登录账户的授权组织；工厂位置、模式类型须是启用的下拉选项（所有页面账户都可维护，只增不删）；
- 批量生成（1～50 个，连续流水号）；幂等键：重复提交返回原来那一批；
- 名称各段可开关、可换顺序，另可加月、日、自定义（parts，2026-12-23）；流水号按名称里有的位置、年、月、周、日计数，
  与已有名称相同时整批顺延；流水号可手动填；
- 导入（2026-12-24）：按列名认列、先检查后导入，已有的跳过，没有流水号和名称的行由系统排号；
- 删除（可批量）：页面、查询、导出不再显示；并发排号不撞号、不跳号；每步留操作痕迹；
  2026-12-28 起删多少退回多少：记录从库里清除，计数器退回到这一组剩下的最大流水号（删中间的不变，空出的号可手动填；
  删光从 1 开始），之前删除、留在库里的一并清除；修改改出原来的位置同样退回；
- 修改（2026-12-28）：排错了直接改一条，周流水号默认保留原来的，规则同生成。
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
from functools import partial
from pathlib import Path

import pytest
from conftest import DB, PASSWORD, USER, _host_port, m, ok, q, raw_conn, uid, xlsx_rows
from openpyxl import Workbook
from pymysql.err import IntegrityError

from app.core.security import CurrentUser
from app.db.migrate import HISTORY, HISTORY_DDL, migrations
from app.modules.report.services import report_name as rn
from app.platform import audit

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


def test_rn_batch_delete_and_export(w, api, sql):
    """删除（可批量）：页面、查询、导出都不再显示，记录从库里清除；删的不是最后的号时计数器不变；已删的跳过。"""
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    items = ok(_add(api, op, org, "82", qty=4))["items"]
    ids = [x["id"] for x in items]
    got = ok(api.post(f"{BASE}/batch-delete", m(ids=ids[:2]), op))
    assert got["deleted"] == 2 and got["skipped"] == 0 and got["back"] == []
    # 再删：已删的跳过，只删还在的
    got = ok(api.post(f"{BASE}/batch-delete", m(ids=ids[1:3]), op))
    assert got["deleted"] == 1 and got["skipped"] == 1 and got["names"] == [items[2]["report_name"]]
    assert got["back"] == []
    assert api.post(f"{BASE}/batch-delete", m(ids=ids[:3]), op).code == "REPORT_RN_NOT_FOUND"
    assert api.post(f"{BASE}/batch-delete", m(ids=[]), op).code == "REPORT_RN_DELETE_COUNT"
    assert api.post(f"{BASE}/batch-delete", m(ids=list(range(1, 502))), op).code == "REPORT_RN_DELETE_COUNT"

    page = ok(api.get(BASE, op))
    assert page["total"] == 1 and page["items"][0]["id"] == ids[3]
    # 从库里清除（2026-12-28 删多少退回多少；删除人、时间在操作痕迹里）
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report WHERE id IN (%s,%s,%s)", *ids[:3]) == 0
    # 删的是 1～3 号，4 号还在：计数器不变，下一个接着排 5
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
    # 删掉两组各自最后的 6、7 号：各自退回（周那一组到 3、年那一组到 5）；
    # 周那一组再排时跳过年那一组的 4、5，用上退回的 6
    ids = [x["id"] for x in ok(api.get(BASE, op))["items"] if x["report_name"] in ("AD-26-6", "AD-26-7")]
    assert ok(api.post(f"{BASE}/batch-delete", m(ids=ids), op))["back"] == [{"from": 6, "to": 3}, {"from": 7, "to": 5}]
    assert _one(_add_parts(api, op, org, wk))["report_name"] == "AD-26-6"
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
    """手动填流水号：从填的号起连续；填大了之后自动接着排，补漏号不影响；用过的（别的模式也算）报错、不顺延；
    删掉的号空出来可再填。"""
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
    # 删掉的号从库里清除、空出来可再填；50 号在中间（后面还有 100～103），计数器不变（2026-12-28）
    assert ok(api.post(f"{BASE}/batch-delete", {"ids": [used["id"]]}, tok))["back"] == []
    assert nos(_add_parts(api, tok, org, ps(50))) == [50] and last() == 103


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

    # 导出再导入：库里有的跳过；删掉的已从库里清除（2026-12-28），按文件重新登记，名称、流水号同原来
    out = api.call("GET", BASE + "/export", None, op).raw
    gone = ok(api.get(BASE, op))["items"][:2]  # 最后生成的 6 号与导入的 5 号：AD 52 周退回到 4
    assert [x["report_name"] for x in gone] == ["AD-ENT-SM-52-26-6", "AD-ENT-MM-52-26-5"]
    assert ok(api.post(f"{BASE}/batch-delete", m(ids=[x["id"] for x in gone]), op))["back"] == [{"from": 6, "to": 4}]
    chk = _import(api, op, org, out, check=True)[1]
    assert (chk["skipped"], chk["new"]) == (4, 2)
    assert sorted(x["name"] for x in chk["rows"]) == ["AD-ENT-MM-52-26-5", "AD-ENT-SM-52-26-6"]
    assert _import(api, op, org, out)[1] == {"imported": 2, "skipped": 4, "duplicate": False}
    again = sql.all(
        "SELECT serial_no FROM rpt_rn_report WHERE report_name IN (%s, %s)", *(x["report_name"] for x in gone)
    )
    assert sorted(r["serial_no"] for r in again) == [5, 6]
    assert sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = 'AD' AND week_no = 52") == 6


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


# ------------------------------------------------ 修改（2026-12-28）


def _edit_info(api, tok, rid):
    return api.get(f"{BASE}/{rid}", tok)


def _edit_preview(api, tok, rid, parts):
    return api.get(f"{BASE}/{rid}/preview" + q(parts=json.dumps(parts)), tok)


def _edit(api, tok, rid, parts, expect=None):
    return api.post(f"{BASE}/{rid}", m(expect=expect, parts=parts), tok)


def _with(parts, **kv):
    """parts 里换掉几段的内容（serial=None 为不填，即自动）。"""
    return [{"k": p["k"], "v": kv[p["k"]]} if p["k"] in kv else dict(p) for p in parts]


def _edits(sql) -> list[str]:
    """修改成功的操作痕迹（按先后）。"""
    rows = sql.all("SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_UPDATE' AND result = 'OK' ORDER BY id")
    return [r["detail"] for r in rows]


def test_rn_edit_keeps_serial(w, api, sql, day, admin):
    """排错了直接改：改模式类型，周流水号保留原来的，名称按各段重新组成；计数器不动，下一个照常接着排；
    组织、创建人、创建时间、幂等键不变；所有页面账户都能改（同删除）；留操作痕迹，按原名称、新名称都查得到。"""
    day(2026, 12, 16)  # 第 51 周
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    rid = ok(_add(api, op, org, "AD", qty=3))["items"][1]["id"]
    info = ok(_edit_info(api, op, rid))
    assert (info["report_name"], info["factory_code"], info["composed"]) == ("AD-ENT-SM-51-26-2", org, True)
    assert info["parts"] == [
        {"k": "location", "v": "AD"},
        {"k": "file_type", "v": "ENT"},
        {"k": "mode_type", "v": "SM"},
        {"k": "week", "v": 51},
        {"k": "year", "v": 2026},
        {"k": "serial", "v": 2},
    ]
    parts = _with(info["parts"], mode_type="MM")
    want = {"name": "AD-ENT-MM-51-26-2", "serial_no": 2, "last_no": 3, "changed": True}
    assert ok(_edit_preview(api, op, rid, parts)).body == want
    before = sql.one("SELECT * FROM rpt_rn_report WHERE id = %s", rid)
    aud = w.user(_emp(), "auditor", w.org(uid("O")[:10]))  # 别的组织的审计员也能改（同删除）
    got = ok(_edit(api, aud, rid, parts, expect="AD-ENT-SM-51-26-2"))
    assert got["changed"] is True
    item = got["item"]
    assert (item["report_name"], item["serial_no"], item["mode_type"], item["id"]) == (
        "AD-ENT-MM-51-26-2",
        2,
        "MM",
        rid,
    )
    after = sql.one("SELECT * FROM rpt_rn_report WHERE id = %s", rid)
    assert (after["report_name"], after["mode_type"]) == ("AD-ENT-MM-51-26-2", "MM")
    assert {k: v for k, v in after.items() if k not in ("report_name", "mode_type")} == {
        k: v for k, v in before.items() if k not in ("report_name", "mode_type")
    }
    # 计数器不动：下一个照常接着排 4
    assert sql.count("SELECT last_no FROM rpt_rn_seq") == 3
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-51-26-4"
    names = [x["report_name"] for x in ok(api.get(BASE, op))["items"]]
    assert names == ["AD-ENT-SM-51-26-4", "AD-ENT-SM-51-26-3", "AD-ENT-MM-51-26-2", "AD-ENT-SM-51-26-1"]
    # 痕迹：新名称记在起止号上，原名称与改了什么记在说明里
    a = sql.one("SELECT * FROM sn_audit WHERE action = 'REPORT_RN_UPDATE'")
    assert (a["result"], a["factory_code"], a["start_sn"], a["end_sn"], a["qty"]) == (
        "OK",
        org,
        "AD-ENT-MM-51-26-2",
        "AD-ENT-MM-51-26-2",
        1,
    )
    assert a["detail"] == "修改报告名称 AD-ENT-SM-51-26-2 → AD-ENT-MM-51-26-2（模式类型 SM → MM；周流水号 2 不变）"
    # 操作痕迹页：按原名称、新名称都查得到（痕迹按真实时间记，日期范围放宽）
    span = {"from": "2000-01-01", "to": "2099-12-31"}
    for kw in ("AD-ENT-SM-51-26-2", "AD-ENT-MM-51-26-2"):
        assert ok(api.get("/api/audits" + q(action="REPORT_RN_UPDATE", keyword=kw, **span), admin))["total"] == 1
    # 改回来也行：原来的名称、流水号是这条自己的，不算被别人用过
    back = ok(_edit(api, op, rid, info["parts"], expect="AD-ENT-MM-51-26-2"))["item"]
    assert (back["report_name"], back["serial_no"]) == ("AD-ENT-SM-51-26-2", 2)
    assert ok(_edit_info(api, op, rid))["parts"] == info["parts"]


def test_rn_edit_move_to_other_group(w, api, sql, day):
    """换了工厂位置（另一组）：保留的流水号须在新的一组没被用过，不填则接着新的一组排；新的一组计数取大的；
    原来的号同删除一样退回（是原来那一组最后的号时计数器退回），原名称不再占用（空出的号手动填可以再生成）。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    ad = ok(_add(api, op, org, "AD", qty=3))["items"]  # AD-ENT-SM-51-26-1～3
    _one(_add(api, op, org, "81"))  # 81-ENT-SM-51-26-1

    def seq(loc):
        return sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = %s", loc)

    def parts_of(item, **kv):
        return _with(ok(_edit_info(api, op, item["id"]))["parts"], **kv)

    # AD 的 3 号改到 81：81 这一组还没有 3 号，保留；81 的计数取大的
    p3 = parts_of(ad[2], location="81")
    want = {"name": "81-ENT-SM-51-26-3", "serial_no": 3, "last_no": 1, "changed": True}
    assert ok(_edit_preview(api, op, ad[2]["id"], p3)).body == want
    assert ok(_edit(api, op, ad[2]["id"], p3))["item"]["report_name"] == "81-ENT-SM-51-26-3"
    assert (seq("AD"), seq("81")) == (2, 3)  # 3 号是 AD 最后的号：AD 退回到 2
    assert _one(_add(api, op, org, "81"))["serial_no"] == 4
    # AD 的 1 号改到 81：81 的 1 号已有，预览、保存都报用过
    p1 = parts_of(ad[0], location="81")
    for res in (_edit_preview(api, op, ad[0]["id"], p1), _edit(api, op, ad[0]["id"], p1)):
        assert (res.status, res.code, res["params"]) == (
            409,
            "REPORT_RN_SERIAL_USED",
            {"no": 1, "name": "81-ENT-SM-51-26-1"},
        )
    # 不填流水号：接着 81 这一组排
    auto = _with(p1, serial=None)
    assert ok(_edit_preview(api, op, ad[0]["id"], auto)).body == {
        "name": "81-ENT-SM-51-26-5",
        "serial_no": 5,
        "last_no": 4,
        "changed": True,
    }
    got = ok(_edit(api, op, ad[0]["id"], auto))["item"]
    assert (got["report_name"], got["serial_no"]) == ("81-ENT-SM-51-26-5", 5)
    assert (seq("AD"), seq("81")) == (2, 5)  # 1 号不是 AD 最后的号：AD 不变
    # AD 退回的 3 号：下一个接着排 3（名称同原来）；空出来的 1 号手动填可以再用（原名称不再占用）
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-51-26-3"
    manual = [{"k": k, "v": v} for k, v in (("location", "AD"), ("file_type", "ENT"), ("mode_type", "SM"))]
    manual += [{"k": "week"}, {"k": "year"}, {"k": "serial", "v": 1}]
    assert _one(_add_parts(api, op, org, manual))["report_name"] == "AD-ENT-SM-51-26-1"
    assert (seq("AD"), seq("81")) == (3, 5)
    assert _edits(sql) == [
        "修改报告名称 AD-ENT-SM-51-26-3 → 81-ENT-SM-51-26-3（工厂位置 AD → 81；周流水号 3 不变）；"
        "原来那一组（AD 第 51 周 / 2026 年）：流水号 3 → 2 退回，下次从 3 开始排",
        "修改报告名称 AD-ENT-SM-51-26-1 → 81-ENT-SM-51-26-5（工厂位置 AD → 81；周流水号 1 → 5）",
    ]


def test_rn_edit_layout(w, api, sql, day):
    """改各段的勾选、顺序、自定义：名称随之重新组成，库里记下新的顺序，名称里没有的段存空；
    加减年、月、周、日即换到另一组，计数规则同生成。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    rid = _one(_add(api, op, org, "AD"))["id"]  # AD-ENT-SM-51-26-1

    def edit(*items):
        old = ok(_edit_info(api, op, rid))["report_name"]
        return ok(_edit(api, op, rid, _p(*items), expect=old))["item"]

    # 不写产品文件类型，加一段自定义放最前
    got = edit("extra=V2", "location=AD", "mode_type=SM", "week=51", "year=26", "serial=1")
    assert (got["report_name"], got["file_type"], got["extra"], got["serial_no"]) == ("V2-AD-SM-51-26-1", "", "V2", 1)
    row = sql.one("SELECT * FROM rpt_rn_report WHERE id = %s", rid)
    assert json.loads(row["parts"]) == [
        {"k": "extra", "v": "V2"},
        {"k": "location"},
        {"k": "mode_type"},
        {"k": "week"},
        {"k": "year"},
        {"k": "serial"},
    ]
    # 只换顺序（流水号放中间）
    got = edit("location=AD", "serial=1", "extra=V2", "mode_type=SM", "year=26", "week=51")
    assert got["report_name"] == "AD-1-V2-SM-26-51"
    assert ok(_edit_info(api, op, rid))["parts"] == [
        {"k": "location", "v": "AD"},
        {"k": "serial", "v": 1},
        {"k": "extra", "v": "V2"},
        {"k": "mode_type", "v": "SM"},
        {"k": "year", "v": 2026},
        {"k": "week", "v": 51},
    ]
    # 加月、日，不写年、周：换到「AD + 12 月 + 16 日」这一组；原来那一组一条不剩，计数器退回到 0
    got = edit("location=AD", "month=12", "day=16", "serial=1")
    assert got["report_name"] == "AD-12-16-1"
    assert (got["year_full"], got["month"], got["week"], got["day"], got["mode_type"], got["extra"]) == (
        0,
        12,
        0,
        16,
        "",
        "",
    )
    assert sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = 'AD' AND month_no = 12 AND day_no = 16") == 1
    assert sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = 'AD' AND week_no = 51") == 0
    # 生成同一格式：接着这一组排
    assert _one(_add_parts(api, op, org, _p("location=AD", "month=12", "day=16", "serial")))["serial_no"] == 2
    assert _edits(sql) == [
        "修改报告名称 AD-ENT-SM-51-26-1 → V2-AD-SM-51-26-1（产品文件类型 ENT → 无；自定义 无 → V2；周流水号 1 不变）",
        "修改报告名称 V2-AD-SM-51-26-1 → AD-1-V2-SM-26-51（换了各段顺序；周流水号 1 不变）",
        "修改报告名称 AD-1-V2-SM-26-51 → AD-12-16-1（模式类型 SM → 无；年 26 → 无；月 无 → 12；周 51 → 无；"
        "日 无 → 16；自定义 V2 → 无；周流水号 1 不变）；原来那一组（AD 第 51 周 / 2026 年）：流水号 1 → 0 退回，"
        "下次从 1 开始排",
    ]


def test_rn_edit_rejected(w, api, sql, day):
    """拒绝：流水号被别的记录用过、期间别人改过、已删除、各段不合格（同生成）、名称超长；被拒绝的不写库、
    不动计数器，记失败痕迹。没有改动时不写库、不记痕迹。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    a, b, c = ok(_add(api, op, org, "AD", qty=3))["items"]
    ok(api.post(f"{BASE}/batch-delete", m(ids=[b["id"]]), op))
    parts = ok(_edit_info(api, op, a["id"]))["parts"]

    def snap():
        return sql.all("SELECT * FROM rpt_rn_report ORDER BY id"), sql.all("SELECT * FROM rpt_rn_seq")

    before = snap()
    posts = 0

    def rejected(res, status, code):
        assert (res.status, res.code) == (status, code), str(res)

    # 别的记录用着的 3 号
    rejected(_edit_preview(api, op, a["id"], _with(parts, serial=c["serial_no"])), 409, "REPORT_RN_SERIAL_USED")
    rejected(_edit(api, op, a["id"], _with(parts, serial=c["serial_no"])), 409, "REPORT_RN_SERIAL_USED")
    posts += 1
    # 已删除的、不存在的：读、预览、保存都提示不存在
    for rid in (b["id"], 999999999):
        rejected(_edit_info(api, op, rid), 404, "REPORT_RN_NOT_FOUND")
        rejected(_edit_preview(api, op, rid, parts), 404, "REPORT_RN_NOT_FOUND")
        rejected(_edit(api, op, rid, parts), 404, "REPORT_RN_NOT_FOUND")
        posts += 1
    # 期间别人改过：页面上看到的名称对不上
    res = _edit(api, op, a["id"], _with(parts, mode_type="MM"), expect="AD-ENT-SM-51-26-9")
    assert (res.status, res.code, res["params"]) == (409, "REPORT_RN_CHANGED", {"name": "AD-ENT-SM-51-26-1"})
    posts += 1
    # 各段不合格：同生成
    long = [*parts[:-1], {"k": "extra", "v": "长" * 32}, {"k": "extra", "v": "长" * 32}, parts[-1]]
    for bad, status, code in (
        ([], 422, "VALIDATION"),
        ([{"k": "serial"}], 400, "REPORT_RN_PARTS"),
        ([*parts, {"k": "serial"}], 422, "VALIDATION"),
        ([{"k": "bad"}, *parts], 422, "VALIDATION"),
        ([*parts, {"k": "week", "v": 50}], 422, "VALIDATION"),
        (_with(parts, serial=0), 400, "REPORT_RN_SERIAL"),
        (_with(parts, serial="abc"), 400, "REPORT_RN_SERIAL"),
        (_with(parts, week=60), 400, "REPORT_RN_WEEK"),
        (_with(parts, year=1999), 400, "REPORT_RN_YEAR"),
        (_with(parts, mode_type="A\nB"), 400, "REPORT_RN_OPTION_CODE"),
        (_with(parts, mode_type=""), 400, "REPORT_RN_OPTION_CODE"),
        (long, 400, "REPORT_RN_NAME_LONG"),
    ):
        rejected(_edit_preview(api, op, a["id"], bad), status, code)
        rejected(_edit(api, op, a["id"], bad), status, code)
        posts += 1
    rejected(_edit(api, op, a["id"], None), 422, "VALIDATION")
    rejected(api.post(f"{BASE}/{a['id']}", {}, op), 422, "VALIDATION")
    posts += 2
    rejected(api.get(f"{BASE}/{a['id']}/preview", op), 422, "VALIDATION")
    rejected(_edit_preview(api, op, a["id"], {"k": "serial"}), 422, "VALIDATION")
    # 没有改动：不写库、不记痕迹
    assert ok(_edit_preview(api, op, a["id"], parts))["changed"] is False
    same = ok(_edit(api, op, a["id"], parts, expect=a["report_name"]))
    assert same["changed"] is False and same["item"]["report_name"] == a["report_name"]
    assert snap() == before
    assert _edits(sql) == []
    fails = sql.all("SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_UPDATE' AND result = 'FAIL'")
    assert len(fails) == posts and all(r["detail"].startswith(f"POST {BASE}/") for r in fails)
    assert audit.action_for("POST", f"{BASE}/{a['id']}") == "REPORT_RN_UPDATE"
    assert audit.action_for("POST", f"{BASE}/batch-delete") == "REPORT_RN_DELETE"
    assert audit.action_for("POST", BASE) == "REPORT_RN_CREATE"


def test_rn_edit_options(w, api, sql, day):
    """选项：这条原来的值停用了也可保留；换成停用的报错；换成没有的自动加进下拉（痕迹注明修改时输入）。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    rid = _one(_add(api, op, org, "AD"))["id"]
    parts = ok(_edit_info(api, op, rid))["parts"]
    for kind, code in (("location", "AD"), ("mode", "SM"), ("mode", "MM")):
        ok(api.post(f"{BASE}/options/state", m(kind=kind, code=code, enabled=False), op))
    # 原来的 AD、SM 停用了：照用，只改周
    keep = _with(parts, week=50)
    assert ok(_edit_preview(api, op, rid, keep))["name"] == "AD-ENT-SM-50-26-1"
    assert ok(_edit(api, op, rid, keep))["item"]["report_name"] == "AD-ENT-SM-50-26-1"
    # 换成停用的 MM：报错
    off = _with(keep, mode_type="MM")
    for res in (_edit_preview(api, op, rid, off), _edit(api, op, rid, off)):
        assert (res.status, res.code) == (400, "REPORT_RN_OPTION")
    # 换成没有的：自动加进下拉
    assert ok(_edit_preview(api, op, rid, _with(keep, mode_type="QC")))["name"] == "AD-ENT-QC-50-26-1"
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_option WHERE code = 'QC'") == 0  # 预览不加
    assert ok(_edit(api, op, rid, _with(keep, mode_type="QC")))["item"]["report_name"] == "AD-ENT-QC-50-26-1"
    assert sql.count("SELECT enabled FROM rpt_rn_option WHERE kind = 'mode' AND code = 'QC'") == 1
    note = sql.one("SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_OPTION' AND detail LIKE '%%QC%%'")
    assert note["detail"] == "报告命名排号：新增模式类型 QC（修改时输入）"
    # 改掉之后，停用的 SM 就不能再换回来
    for res in (_edit_preview(api, op, rid, keep), _edit(api, op, rid, keep)):
        assert (res.status, res.code) == (400, "REPORT_RN_OPTION")


def test_rn_edit_old_and_imported(w, api, sql, day):
    """没记各段顺序的记录（2026-12-23 之前生成的、导入的）按默认顺序取有内容的段，自定义在流水号前；
    导入时原样登记、与各段对不上的，修改后按各段重新组成；导入时流水号与别的名称相同（占位）的，须换一个号或不填。"""
    day(2026, 12, 23)  # 第 52 周
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    old = _one(_add(api, op, org, "AD"))  # AD-ENT-SM-52-26-1
    sql.exec("UPDATE rpt_rn_report SET parts = NULL WHERE id = %s", old["id"])
    info = ok(_edit_info(api, op, old["id"]))
    assert info["composed"] is True and [p["k"] for p in info["parts"]] == list(rn.DEFAULT_PARTS)
    # 没有改动：不写库（parts 仍为空）
    assert ok(_edit(api, op, old["id"], info["parts"]))["changed"] is False
    assert sql.one("SELECT parts FROM rpt_rn_report WHERE id = %s", old["id"])["parts"] is None

    book = _xlsx(
        _line("AD", "SM", 52, 8, "AD-ENT-SM-52-26-08"),
        _line("AD", "MM", 52, 1, "AD-ENT-MM-52-26-1", no=2),
        _line("AD", "SM", 52, 9, "RoHS-AD-9", extra="RoHS", no=3),
    )
    assert _import(api, op, org, book)[1]["imported"] == 3
    rows = {r["report_name"]: r for r in sql.all("SELECT * FROM rpt_rn_report")}
    padded, dup, extra = (rows[n]["id"] for n in ("AD-ENT-SM-52-26-08", "AD-ENT-MM-52-26-1", "RoHS-AD-9"))
    assert rows["AD-ENT-MM-52-26-1"]["serial_no"] < 0
    # 与各段对不上的：按各段重新组成
    info = ok(_edit_info(api, op, padded))
    assert (info["composed"], info["parts"][-1]) == (False, {"k": "serial", "v": 8})
    pv = ok(_edit_preview(api, op, padded, info["parts"]))
    assert (pv["name"], pv["changed"]) == ("AD-ENT-SM-52-26-8", True)
    assert ok(_edit(api, op, padded, info["parts"]))["item"]["report_name"] == "AD-ENT-SM-52-26-8"
    info = ok(_edit_info(api, op, extra))
    assert info["composed"] is False
    assert [p["k"] for p in info["parts"]] == ["location", "file_type", "mode_type", "week", "year", "extra", "serial"]
    # 占位的：文件里的 1 号在这一组已有，须换一个或不填
    info = ok(_edit_info(api, op, dup))
    assert (info["composed"], info["parts"][-1]) == (True, {"k": "serial", "v": 1})
    res = _edit_preview(api, op, dup, info["parts"])
    assert (res.code, res["params"]) == ("REPORT_RN_SERIAL_USED", {"no": 1, "name": "AD-ENT-SM-52-26-1"})
    got = ok(_edit(api, op, dup, _with(info["parts"], serial=None)))["item"]
    assert (got["report_name"], got["serial_no"]) == ("AD-ENT-MM-52-26-10", 10)
    row = sql.one("SELECT serial_no, parts FROM rpt_rn_report WHERE id = %s", dup)
    assert row["serial_no"] == 10 and ok(_edit_info(api, op, dup))["composed"] is True
    assert sql.count("SELECT last_no FROM rpt_rn_seq") == 10


def test_rn_edit_concurrent(app_client, w, api, sql, day):
    """修改与生成同时进行：换到正在生成的一组（不填流水号）不撞号、不跳号；同一条同时改两次，只有一次成功，
    另一次提示已被改过。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    a, b = ok(_add(api, op, org, "81", qty=2))["items"]
    move = _with(ok(_edit_info(api, op, a["id"]))["parts"], location="AD", serial=None)
    pb = ok(_edit_info(api, op, b["id"]))["parts"]
    out, gate = [], threading.Barrier(8)

    def run(kind):
        gate.wait()
        if kind == "gen":
            res = _add(api, op, org, "AD")
        elif kind == "move":
            res = _edit(api, op, a["id"], move, expect=a["report_name"])
        else:
            res = _edit(api, op, b["id"], _with(pb, **{kind: "MM" if kind == "mode_type" else 50}), b["report_name"])
        out.append((kind, res.status, res.code))

    ts = [threading.Thread(target=run, args=(k,)) for k in ["gen"] * 5 + ["move", "mode_type", "week"]]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert [x[1] for x in out if x[0] in ("gen", "move")] == [200] * 6
    assert sorted((x[1], x[2]) for x in out if x[0] in ("mode_type", "week")) == [
        (200, None),
        (409, "REPORT_RN_CHANGED"),
    ]
    nos = sorted(r["serial_no"] for r in sql.all("SELECT serial_no FROM rpt_rn_report WHERE location = 'AD'"))
    assert nos == [1, 2, 3, 4, 5, 6]
    assert sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = 'AD'") == 6
    assert len(_edits(sql)) == 2


# ------------------------------------------------ 删多少退回多少（2026-12-28）


def _del(api, tok, ids):
    return api.post(f"{BASE}/batch-delete", m(ids=ids), tok)


def _deletes(sql) -> list[str]:
    """删除成功的操作痕迹（按先后）。"""
    rows = sql.all("SELECT detail FROM sn_audit WHERE action = 'REPORT_RN_DELETE' AND result = 'OK' ORDER BY id")
    return [r["detail"] for r in rows]


def _rows(sql, loc) -> list[tuple[str, int]]:
    """库里这一位置的记录（含之前删除、留在库里的）：(名称, 状态)，按流水号。"""
    rows = sql.all("SELECT report_name, status FROM rpt_rn_report WHERE location = %s ORDER BY serial_no", loc)
    return [(r["report_name"], r["status"]) for r in rows]


def _seq(sql, loc) -> int:
    return sql.count("SELECT last_no FROM rpt_rn_seq WHERE location = %s", loc)


def _legacy(sql, *names) -> None:
    """2026-12-28 之前的删除：只打删除标记（status = 0），记录留在库里。"""
    marks = ",".join(["%s"] * len(names))
    sql.exec(
        "UPDATE rpt_rn_report SET status = 0, voided_by = 'u', voided_name = '张三', voided_at = '2026-12-20 08:00:00' "
        f"WHERE report_name IN ({marks})",
        *names,
    )


def test_rn_delete_rolls_back(w, api, sql, day):
    """删多少退回多少：记录从库里清除，计数器退回到这一组剩下的最大流水号，下次接着从退回的号排（名称同原来）；
    删中间的，后面的号还在用，计数器不变；之后删到它后面时相连的空号一起退回；删光从 1 开始。一次删几组各自退回。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    ad = ok(_add(api, op, org, "AD", qty=5))["items"]  # AD-ENT-SM-51-26-1～5
    _e1, e2 = ok(_add(api, op, org, "81", qty=2))["items"]  # 81-ENT-SM-51-26-1～2

    # 删最后的 4、5 号：从库里清除，退回 2 个，下次接着从 4 排，名称同原来
    got = ok(_del(api, op, [ad[3]["id"], ad[4]["id"]])).body
    assert got == {
        "deleted": 2,
        "skipped": 0,
        "names": ["AD-ENT-SM-51-26-4", "AD-ENT-SM-51-26-5"],
        "back": [{"from": 5, "to": 3}],
    }
    assert [x for x, _ in _rows(sql, "AD")] == ["AD-ENT-SM-51-26-1", "AD-ENT-SM-51-26-2", "AD-ENT-SM-51-26-3"]
    assert _seq(sql, "AD") == 3
    fixed = _p("location=AD", "file_type=ENT", "mode_type=SM", "week", "year", "serial")
    assert ok(_preview(api, op, org, fixed))["first"] == "AD-ENT-SM-51-26-4"
    ad4 = _one(_add(api, op, org, "AD"))
    assert ad4["report_name"] == "AD-ENT-SM-51-26-4"

    # 删中间的 2 号：后面的 3、4 号还在用，计数器不变（空出的号可手动填，见 test_rn_manual_serial）
    assert ok(_del(api, op, [ad[1]["id"]]))["back"] == [] and _seq(sql, "AD") == 4
    # 再删到它后面的 3、4 号（连同 81 的 2 号）：相连的空号一起退回，AD 退回到 1；81 退回到 1
    got = ok(_del(api, op, [ad[2]["id"], ad4["id"], e2["id"]])).body
    assert got["back"] == [{"from": 2, "to": 1}, {"from": 4, "to": 1}]
    assert (_seq(sql, "AD"), _seq(sql, "81")) == (1, 1)
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-51-26-2"

    # 删光：归零，下次从 1 开始
    rest = [x["id"] for x in ok(api.get(BASE, op))["items"] if x["location"] == "AD"]
    assert ok(_del(api, op, rest))["back"] == [{"from": 2, "to": 0}]
    assert (_rows(sql, "AD"), _seq(sql, "AD")) == ([], 0)
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-51-26-1"
    assert _deletes(sql) == [
        "删除报告名称 AD-ENT-SM-51-26-4（从库里清除）",
        "删除报告名称 AD-ENT-SM-51-26-5（从库里清除）",
        "这一组（AD 第 51 周 / 2026 年）：流水号 5 → 3 退回，下次从 4 开始排",
        "删除报告名称 AD-ENT-SM-51-26-2（从库里清除）",
        "删除报告名称 AD-ENT-SM-51-26-3（从库里清除）",
        "删除报告名称 81-ENT-SM-51-26-2（从库里清除）",
        "删除报告名称 AD-ENT-SM-51-26-4（从库里清除）",
        "这一组（81 第 51 周 / 2026 年）：流水号 2 → 1 退回，下次从 2 开始排",
        "这一组（AD 第 51 周 / 2026 年）：流水号 4 → 1 退回，下次从 2 开始排",
        "删除报告名称 AD-ENT-SM-51-26-1（从库里清除）",
        "删除报告名称 AD-ENT-SM-51-26-2（从库里清除）",
        "这一组（AD 第 51 周 / 2026 年）：流水号 2 → 0 退回，下次从 1 开始排",
    ]
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report WHERE status = 0") == 0


def test_rn_delete_rollback_by_parts_and_orgs(w, api, sql, day):
    """按名称里有的位置、年、月、周、日分组退回：名称里有日的按天一组，都没有的一直累计为一组；同一组里别的组织的
    记录也算，退回到整组剩下的最大号（不按组织）。"""
    day(2026, 12, 16)
    org, org2 = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    op, op2 = w.user(_emp(), "operator", org), w.user(_emp(), "operator", org2)
    d16 = ok(_add_parts(api, op, org, _p("location=82", "month", "day", "serial"), 2))["items"]
    d17 = _one(_add_parts(api, op, org, _p("location=82", "month", "day=17", "serial")))
    assert [x["report_name"] for x in [*d16, d17]] == ["82-12-16-1", "82-12-16-2", "82-12-17-1"]
    # 删 16 日的 2 号：只退回 16 日那一组
    assert ok(_del(api, op, [d16[1]["id"]]))["back"] == [{"from": 2, "to": 1}]
    assert _one(_add_parts(api, op, org, _p("location=82", "month", "day", "serial")))["report_name"] == "82-12-16-2"
    assert _one(_add_parts(api, op, org, _p("location=82", "month", "day=17", "serial")))["serial_no"] == 2

    # 名称里没有位置和年月周日：一直累计为一组
    mm = ok(_add_parts(api, op, org, _p("mode_type=MM", "serial"), 3))["items"]
    assert ok(_del(api, op, [mm[2]["id"]]))["back"] == [{"from": 3, "to": 2}]
    assert _one(_add_parts(api, op, org, _p("mode_type=MM", "serial")))["report_name"] == "MM-3"

    # 别的组织的 3 号还在：删本组织的 1、2 号计数器不变；别的组织再删掉 3 号，退回到 0
    mine = ok(_add(api, op, org, "AD", qty=2))["items"]
    other = _one(_add(api, op2, org2, "AD"))
    assert ok(_del(api, op, [x["id"] for x in mine]))["back"] == []
    assert _rows(sql, "AD") == [("AD-ENT-SM-51-26-3", 1)] and _seq(sql, "AD") == 3
    assert ok(_del(api, op2, [other["id"]]))["back"] == [{"from": 3, "to": 0}]
    assert (_rows(sql, "AD"), _seq(sql, "AD")) == ([], 0)
    assert [x for x in _deletes(sql) if x.startswith("这一组")] == [
        "这一组（82 12 月 / 16 日）：流水号 2 → 1 退回，下次从 2 开始排",
        "这一组（一直累计）：流水号 3 → 2 退回，下次从 3 开始排",
        "这一组（AD 第 51 周 / 2026 年）：流水号 3 → 0 退回，下次从 1 开始排",
    ]
    # 别的组织删的，痕迹记在别的组织下；整组的那一条不记名称、数量
    who = sql.one("SELECT factory_code, start_sn, end_sn, qty FROM sn_audit WHERE detail LIKE '这一组（AD%%'")
    assert who == {"factory_code": org2, "start_sn": None, "end_sn": None, "qty": None}


def test_rn_delete_purges_legacy(w, api, sql, day):
    """2026-12-28 之前删除、留在库里的记录（status = 0）：所在组再有删除时一并清除，计数器越过它们退回、空出的号可再填；
    没再删的组不动（仍算用过，接着以前排到的号排）。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    ad = ok(_add(api, op, org, "AD", qty=6))["items"]  # AD-ENT-SM-51-26-1～6
    ok(_add(api, op, org, "81", qty=3))  # 81-ENT-SM-51-26-1～3
    _legacy(sql, "AD-ENT-SM-51-26-2", "AD-ENT-SM-51-26-5", "AD-ENT-SM-51-26-6", "81-ENT-SM-51-26-3")

    def manual(loc, no):
        return _p(f"location={loc}", "file_type=ENT", "mode_type=SM", "week", "year", f"serial={no}")

    # 没再删的组不动：81 的 3 号仍算用过（手动填报错），接着以前排到的 3 往下排 4
    res = _add_parts(api, op, org, manual("81", 3))
    assert (res.status, res.code) == (409, "REPORT_RN_SERIAL_USED")
    assert res["params"] == {"no": 3, "name": "81-ENT-SM-51-26-3"}
    assert _one(_add(api, op, org, "81"))["serial_no"] == 4

    # AD 删最后的有效记录 4 号：之前删除的 2、5、6 号一并清除，计数器越过 5、6 退回到 3
    got = ok(_del(api, op, [ad[3]["id"]])).body
    assert got["back"] == [{"from": 6, "to": 3}]
    assert _rows(sql, "AD") == [("AD-ENT-SM-51-26-1", 1), ("AD-ENT-SM-51-26-3", 1)]
    assert _deletes(sql)[-1] == (
        "这一组（AD 第 51 周 / 2026 年）：流水号 6 → 3 退回，下次从 4 开始排；库里之前删除的 3 条一并清除："
        "AD-ENT-SM-51-26-2、AD-ENT-SM-51-26-5、AD-ENT-SM-51-26-6"
    )
    # 名称、流水号可再用：自动接着排 4，手动填 2
    assert _one(_add(api, op, org, "AD"))["report_name"] == "AD-ENT-SM-51-26-4"
    assert _one(_add_parts(api, op, org, manual("AD", 2)))["report_name"] == "AD-ENT-SM-51-26-2"

    # 81 删中间的 1 号：计数器不退回（4 号还在），之前删除的 3 号一并清除、可再填
    first = next(x for x in ok(api.get(BASE, op))["items"] if x["report_name"] == "81-ENT-SM-51-26-1")
    assert ok(_del(api, op, [first["id"]]))["back"] == [] and _seq(sql, "81") == 4
    assert _deletes(sql)[-1] == "这一组（81 第 51 周 / 2026 年）：库里之前删除的 1 条一并清除：81-ENT-SM-51-26-3"
    assert _one(_add_parts(api, op, org, manual("81", 3)))["report_name"] == "81-ENT-SM-51-26-3"
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report WHERE status = 0") == 0


def test_rn_edit_rolls_back(w, api, sql, day):
    """修改改出原来的位置（换组或换流水号）：原来的号同删除一样退回——是原来那一组最后的号时计数器退回到剩下的最大号，
    不是最后的不变；之前删除、留在库里的一并清除。只改了别的段（没改出原来的位置）不动。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    a, b, c = ok(_add(api, op, org, "AD", qty=3))["items"]  # AD-ENT-SM-51-26-1～3
    d = _one(_add(api, op, org, "82"))  # 82-ENT-SM-51-26-1

    def edit(row, **kv):
        return ok(_edit(api, op, row["id"], _with(ok(_edit_info(api, op, row["id"]))["parts"], **kv))).body

    # AD 最后的 3 号改到 81（保留 3 号）：AD 退回到 2
    got = edit(c, location="81")
    assert (got["item"]["report_name"], got["back"]) == ("81-ENT-SM-51-26-3", [{"from": 3, "to": 2}]) and got["changed"]
    assert (_seq(sql, "AD"), _seq(sql, "81")) == (2, 3)
    # AD 的 1 号（不是最后的）改到 81、不填流水号：AD 不变，81 接着排 4
    got = edit(a, location="81", serial=None)
    assert (got["item"]["report_name"], got["back"]) == ("81-ENT-SM-51-26-4", []) and _seq(sql, "AD") == 2
    # 同一组里把最后的号改小（81 的 4 号改成 1 号）：81 退回到 3
    got = edit(a, serial=1)
    assert (got["item"]["report_name"], got["back"]) == ("81-ENT-SM-51-26-1", [{"from": 4, "to": 3}])
    # 只改模式类型：不动
    got = edit(b, mode_type="MM")
    assert (got["item"]["report_name"], got["back"]) == ("AD-ENT-MM-51-26-2", [])
    # 82 唯一的 1 号改到 AD、不填流水号：82 退回到 0，下次从 1 开始；AD 接着排 3
    got = edit(d, location="AD", serial=None)
    assert (got["item"]["report_name"], got["back"]) == ("AD-ENT-SM-51-26-3", [{"from": 1, "to": 0}])
    assert _one(_add(api, op, org, "82"))["serial_no"] == 1
    # 之前删除、留在库里的 81 的 4 号：81 的 1 号改到 AD 时一并清除，81 越过它退回到 3
    _legacy(sql, _one(_add(api, op, org, "81"))["report_name"])
    got = edit(a, location="AD", serial=None)
    assert (got["item"]["report_name"], got["back"]) == ("AD-ENT-SM-51-26-4", [{"from": 4, "to": 3}])
    assert _rows(sql, "81") == [("81-ENT-SM-51-26-3", 1)]
    assert _edits(sql) == [
        "修改报告名称 AD-ENT-SM-51-26-3 → 81-ENT-SM-51-26-3（工厂位置 AD → 81；周流水号 3 不变）；"
        "原来那一组（AD 第 51 周 / 2026 年）：流水号 3 → 2 退回，下次从 3 开始排",
        "修改报告名称 AD-ENT-SM-51-26-1 → 81-ENT-SM-51-26-4（工厂位置 AD → 81；周流水号 1 → 4）",
        "修改报告名称 81-ENT-SM-51-26-4 → 81-ENT-SM-51-26-1（周流水号 4 → 1）；"
        "这一组（81 第 51 周 / 2026 年）：流水号 4 → 3 退回，下次从 4 开始排",
        "修改报告名称 AD-ENT-SM-51-26-2 → AD-ENT-MM-51-26-2（模式类型 SM → MM；周流水号 2 不变）",
        "修改报告名称 82-ENT-SM-51-26-1 → AD-ENT-SM-51-26-3（工厂位置 82 → AD；周流水号 1 → 3）；"
        "原来那一组（82 第 51 周 / 2026 年）：流水号 1 → 0 退回，下次从 1 开始排",
        "修改报告名称 81-ENT-SM-51-26-1 → AD-ENT-SM-51-26-4（工厂位置 81 → AD；周流水号 1 → 4）；"
        "原来那一组（81 第 51 周 / 2026 年）：流水号 4 → 3 退回，下次从 4 开始排；"
        "库里之前删除的 1 条一并清除：81-ENT-SM-51-26-4",
    ]


def _race(*fns):
    """几个请求一起起跑（各一个线程），按传入顺序返回结果。"""
    gate = threading.Barrier(len(fns))
    out: list = [None] * len(fns)

    def run(i, fn):
        gate.wait()
        out[i] = fn()

    ts = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(fns)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def test_rn_delete_rollback_concurrent(app_client, w, api, sql, day):
    """删这一组最后的号与往这一组生成、导入、修改改进来同时进行：计数器行锁串行，流水号不重复。删除先拿到锁的，同时
    生成、导入、改进来的接着退回后的号排（退回的号用上、不留空）；后拿到锁的，要删的已不是最后的号，计数器不变。
    每轮结束时计数器正好是这一组最大的流水号（之后接着排不会撞号）。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    ok(_add(api, op, org, "AD", qty=3))
    for rnd in range(8):
        rows = sql.all("SELECT id FROM rpt_rn_report WHERE location = 'AD' ORDER BY serial_no")
        keep, tail = {r["id"] for r in rows[:-2]}, [r["id"] for r in rows[-2:]]
        mover = _one(_add(api, op, org, "81"))
        move = _with(ok(_edit_info(api, op, mover["id"]))["parts"], location="AD", serial=None)
        gen = partial(_add, api, op, org, "AD")
        imp = partial(_import, api, op, org, _xlsx(_line("AD", "SM", 51)), auto=True)  # 系统排号的一行
        got = _race(partial(_del, api, op, tail), partial(_edit, api, op, mover["id"], move), gen, gen, gen, imp)
        assert all(r.status == 200 for r in got[:-1]), [str(r) for r in got]
        assert got[-1] == (200, {"imported": 1, "skipped": 0, "duplicate": False}), got[-1]
        assert (got[0]["deleted"], got[0]["skipped"]) == (2, 0)
        made = {r["items"][0]["id"] for r in got[2:-1]} | {mover["id"]}
        now = sql.all("SELECT id, serial_no, status FROM rpt_rn_report WHERE location = 'AD'")
        ids = {r["id"] for r in now}
        assert keep | made < ids and len(ids - keep - made) == 1 and all(r["status"] == 1 for r in now), rnd
        nos = [r["serial_no"] for r in now]
        assert len(set(nos)) == len(nos) and _seq(sql, "AD") == max(nos), (rnd, sorted(nos))
        for b in got[0]["back"]:
            assert sorted(n for n in nos if n > b["to"]) == list(range(b["to"] + 1, b["to"] + 6)), (rnd, sorted(nos))
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_RN_DELETE' AND result = 'FAIL'") == 0


LEGACY = Path(__file__).resolve().parents[1] / "ops" / "upgrade" / "20261228_report_name_legacy_deleted.sql"


@pytest.mark.skipif(shutil.which("mysql") is None, reason="需要 mysql 命令行客户端")
def test_rn_legacy_deleted_listing(w, api, sql, day):
    """上线前删除、留在库里的记录与计数器比剩下的最大号大的组：只读查询列出清单（现在的计数器、退回后的计数器、
    留在库里的已删除记录），不改任何数据；上线后删除的（已从库里清除、已退回）、没有删除的组不列。"""
    day(2026, 12, 16)
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    ok(_add(api, op, org, "AD", qty=2))
    ok(_add(api, op, org, "81", qty=2))
    ok(_add(api, op, org, "83", qty=3))
    ok(_add(api, op, org, "84", qty=2))
    later = _one(_add(api, op, org, "82"))
    # 上线前的删除只打标记：AD 全删，81 删中间的 1 号，83 删最后的 3 号；MM 这一组没有记录、计数器没归零
    _legacy(sql, "AD-ENT-SM-51-26-1", "AD-ENT-SM-51-26-2", "81-ENT-SM-51-26-1", "83-ENT-SM-51-26-3")
    sql.exec("INSERT INTO rpt_rn_seq VALUES ('MM', 2026, 0, 50, 0, 4, '2026-12-20 08:00:00')")
    ok(_del(api, op, [later["id"]]))

    def snap():
        return sql.all("SELECT * FROM rpt_rn_report ORDER BY id"), sql.all("SELECT * FROM rpt_rn_seq ORDER BY location")

    before = snap()
    h, p = _host_port()
    with LEGACY.open("rb") as f:
        res = subprocess.run(
            ["mysql", "-h", h, "-P", str(p), "-u", USER, DB],
            env={**os.environ, "MYSQL_PWD": PASSWORD},
            stdin=f,
            capture_output=True,
            text=True,
        )
    assert res.returncode == 0, res.stderr
    head, *rows = [line.split("\t") for line in res.stdout.splitlines()]
    assert head == [
        "location",
        "year_no",
        "month_no",
        "week_no",
        "day_no",
        "last_no",
        "valid_max",
        "deleted_count",
        "last_deleted_at",
        "names",
    ]
    assert rows == [
        ["MM", "2026", "0", "50", "0", "4", "0", "0", "NULL", ""],
        ["81", "2026", "0", "51", "0", "2", "2", "1", "2026-12-20 08:00:00", "81-ENT-SM-51-26-1"],
        ["83", "2026", "0", "51", "0", "3", "2", "1", "2026-12-20 08:00:00", "83-ENT-SM-51-26-3"],
        ["AD", "2026", "0", "51", "0", "2", "0", "2", "2026-12-20 08:00:00", "AD-ENT-SM-51-26-1 AD-ENT-SM-51-26-2"],
    ]
    assert snap() == before
