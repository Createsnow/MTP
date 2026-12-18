"""登记管理 · 报告命名排号（模块 report，2026-12-18，按需求表「数据报告命名排号」）。

- 名称 = 工厂位置-产品文件类型（固定 ENT）-模式类型-周-年（2 位）-周流水号，如 AD-ENT-SM-51-26-1；
- 周流水号按「工厂位置 + 年 + 周」各自从 1 起自增，每周从 1 开始（与模式类型、组织无关）；名称不可重复；
- 周、年取组织时区的当天（ISO 周）；创建人取登录账户（需求表的「填写人-厂区」列不要）；
- 组织限登录账户的授权组织；工厂位置、模式类型须是启用的下拉选项（所有页面账户都可维护，只增不删）；
- 幂等键：重复提交返回原记录；作废只标记，名称与流水号不回收；并发排号不撞号、不跳号；每步留操作痕迹。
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
        cur.execute("DELETE FROM rpt_rn_option WHERE code NOT IN ('AD', '81', '82', 'SM', 'MM')")
        cur.execute("UPDATE rpt_rn_option SET enabled = 1")
    yield
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM sn_audit WHERE action LIKE 'REPORT\\_RN\\_%%'")


def _emp() -> str:
    return "R" + uid("").replace("-", "")[:10]


def _add(api, tok, org, loc, mode="SM", key=None):
    return api.post(BASE, m(factory_code=org, location=loc, mode_type=mode, idem_key=key or uid("k")), tok)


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
    names = [ok(_add(api, op, org, loc))["item"]["report_name"] for loc in ("AD", "AD", "81", "82", "81")]
    monkeypatch.setattr(rn.util, "now", lambda: datetime(2026, 12, 23, 2))  # 第 52 周：每周从 1 开始
    names += [ok(_add(api, op, org, loc))["item"]["report_name"] for loc in ("AD", "81")]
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
    assert ok(_add(api, op, org, "AD", "MM"))["item"]["report_name"] == "AD-ENT-MM-52-26-2"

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


def test_rn_idempotent_void_not_reused_and_export(w, api, sql):
    org = w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", org)
    key = uid("k")
    first = ok(_add(api, op, org, "82", key=key))
    again = ok(_add(api, op, org, "82", key=key))
    assert first["duplicate"] is False and again["duplicate"] is True
    assert again["item"]["id"] == first["item"]["id"]
    assert sql.count("SELECT COUNT(*) FROM rpt_rn_report") == 1

    # 作废：只标记，名称与流水号不回收，下一个照常接着排
    voided = ok(api.post(f"{BASE}/{first['item']['id']}/void", {}, op))
    assert voided["status"] == "voided"
    assert api.post(f"{BASE}/{first['item']['id']}/void", {}, op).code == "REPORT_RN_NOT_FOUND"
    nxt = ok(_add(api, op, org, "82"))["item"]
    assert nxt["serial_no"] == 2 and nxt["report_name"].endswith("-2")
    assert ok(api.get(BASE, op))["total"] == 1
    assert ok(api.get(BASE + q(with_voided="true"), op))["total"] == 2
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_RN_VOID' AND result = 'OK'") == 1

    res = api.call("GET", BASE + "/export" + q(with_voided="true"), None, op)
    assert res.status == 200
    rows = xlsx_rows(res.raw)
    assert rows[0][:5] == ["序号", "周流水号", "电子档测试报告名称", "创建人", "创建时间"]
    assert [r[2] for r in rows[1:]] == [first["item"]["report_name"], nxt["report_name"]]
    assert [r[-1] for r in rows[1:]] == ["已作废", "有效"]


def test_rn_rejects_other_org_and_bad_options(w, api):
    mine, other = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    op = w.user(_emp(), "operator", mine)
    assert _add(api, op, other, "AD").code == "REPORT_RN_FACTORY"
    assert _add(api, op, mine, "ZZ").code == "REPORT_RN_OPTION"
    assert _add(api, op, mine, "AD", "XX").code == "REPORT_RN_OPTION"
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
    assert api.post(f"{BASE}/options", m(kind="location", code="8-3"), admin).code == "REPORT_RN_OPTION_CODE"
    assert api.post(f"{BASE}/options", m(kind="other", code="X"), admin).code == "VALIDATION"
    assert ok(_add(api, op, org, "83"))["item"]["report_name"].startswith("83-ENT-SM-")
    # 停用后不能再选，已登记的照常查得到；可重新启用
    ok(api.post(f"{BASE}/options/state", m(kind="location", code="83", enabled=False), admin))
    assert _add(api, op, org, "83").code == "REPORT_RN_OPTION"
    assert ok(api.get(BASE + q(location="83"), op))["total"] == 1
    ok(api.post(f"{BASE}/options/state", m(kind="location", code="83", enabled=True), admin))
    assert ok(_add(api, op, org, "83"))["item"]["serial_no"] == 2


def test_rn_concurrent_same_location_no_duplicate(app_client, w, api, sql):
    """多人同时排同一位置：计数器行锁串行，流水号 1..n 不重复、不跳号；不同位置互不影响。"""
    org = w.org(uid("O")[:10])
    w.user(_emp(), "operator", org)
    cu = CurrentUser(None, "rn-test", "并发", "operator", None, "PAGE", None, (org,))
    errors: list[BaseException] = []

    def run(loc: str, i: int) -> None:
        try:
            rn.create(cu, m(factory_code=org, location=loc, mode_type="SM", idem_key=f"c-{loc}-{i}"))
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
        assert serials == list(range(1, 11)), (loc, serials)
    assert sql.count("SELECT COUNT(DISTINCT report_name) FROM rpt_rn_report") == 20
