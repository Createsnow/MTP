"""首页管理看板（2026-12-10）：排行榜的同比、客户排行，生成趋势，各组织状况，排行导出。

- 同比：与去年同期比（本月比去年同月同期）；客户排行按生成时订单的客户。
- 月度目标与达成率（2026-12-11 移除）：接口 /api/report/gen-target 不再存在，排行榜不再返回目标字段。
- 生成趋势：按时段分格，各组织合计与排行同口径；上期同期按格对齐。
- 各组织状况：订单生成覆盖（应生成 / 已生成 / 未生成单据）、交付进度（现有号 → 已分配 → 已交付）、异常数。
- 全部只读，全局可看，不碰号、交付与 MES 接口。
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta

from conftest import emp, ok, q, uid

from app.modules.dashboard.services.rank import year_ago_range
from app.modules.sn.services import bill_stats


def _row(rows: list[dict], key: str, val: str) -> dict | None:
    return next((r for r in rows if r[key] == val), None)


def _ym(got: dict) -> tuple[int, int]:
    """排行榜时段起点（UTC）换成页面时区的年、月。"""
    start = datetime.strptime(got["start"], "%Y-%m-%dT%H:%M:%SZ") + timedelta(minutes=got["tz_offset_min"])
    return start.year, start.month


def test_year_ago_range():
    now = datetime(2026, 12, 10, 2, 0)  # UTC；UTC+8 为 12-10 10:00
    assert year_ago_range("today", 480, now) == (datetime(2025, 12, 9, 16, 0), datetime(2025, 12, 10, 2, 0))
    assert year_ago_range("week", 480, now) == (datetime(2025, 12, 7, 16, 0), datetime(2025, 12, 11, 2, 0))
    assert year_ago_range("month", 480, now) == (datetime(2025, 11, 30, 16, 0), datetime(2025, 12, 10, 2, 0))
    assert year_ago_range("year", 480, now) == (datetime(2024, 12, 31, 16, 0), datetime(2025, 12, 10, 2, 0))
    # 2 月 29 日：去年没有这一天，落到 2 月 28 日
    leap = datetime(2028, 2, 29, 2, 0)
    assert year_ago_range("today", 480, leap) == (datetime(2027, 2, 27, 16, 0), datetime(2027, 2, 28, 2, 0))


def test_year_over_year_and_no_customer_rank(w, api, sql):
    a = w.org(uid("O")[:10])
    ca, cb = uid("CU"), uid("CU")
    p1, p2, p3 = uid("PI"), uid("PI"), uid("PI")
    w.order(uid("MO"), a, ca, p1, ("M1", 30))
    w.order(uid("MO"), a, cb, p2, ("M1", 12))
    w.order(uid("MO"), a, ca, p3, ("M1", 10))
    for pi in (p1, p2, p3):
        ok(w.bind_pi(pi, w.rule("RY" + uid("")[:6].upper(), pi=pi)))
        w.generate(pi)
    got = ok(api.get("/api/dashboard/rank" + q(period="month"), w.admin))
    # p3 挪到去年同期：本月 a 为 42，去年同期 10
    sql.exec("UPDATE sn_gen_job SET created_at = %s WHERE pi_no = %s", got["ly_start"].replace("T", " ")[:19], p3)

    got = ok(api.get("/api/dashboard/rank" + q(period="month"), w.admin))
    oa = _row(got["orgs"], "factory_code", a)
    assert oa["qty"] == 42 and oa["ly_qty"] == 10 and oa["yoy"] == 320.0
    sm = got["summary"]
    assert sm["ly_qty"] >= 10 and sm["qty_yoy"] == round((sm["qty"] - sm["ly_qty"]) * 100 / sm["ly_qty"], 1)

    # 客户排行已移除（2026-12-10）：接口不再返回
    assert "customers" not in got.body and "customer_total" not in got.body and "customers" not in sm

    # 本年：去年同期即上期，同比与环比相同
    year = ok(api.get("/api/dashboard/rank" + q(period="year"), w.admin))
    assert year["summary"]["qty_yoy"] == year["summary"]["qty_change"]


def test_gen_target_removed(w, api, sql):
    """月度生成目标 2026-12-11 移除：接口不再存在（404），排行榜不再返回目标、达成率、时间进度；表保留、不再读写。"""
    a = w.org(uid("O")[:10])
    pi = uid("PI")
    w.order(uid("MO"), a, "C1", pi, ("M1", 25))
    ok(w.bind_pi(pi, w.rule("RT" + uid("")[:6].upper(), pi=pi)))
    w.generate(pi)
    y, mo = _ym(ok(api.get("/api/dashboard/rank" + q(period="month"), w.admin)))
    body = {"year": y, "items": [{"factory_code": a, "month": mo, "target_qty": 100}]}
    assert api.put("/api/report/gen-target", body, w.admin).status == 404
    assert api.get("/api/report/gen-target" + q(year=y), w.admin).status == 404
    # 表里已有的目标（移除前存的）也不再影响排行榜
    sql.exec(
        "INSERT INTO rpt_gen_target(factory_code, ym, target_qty, updated_by, updated_name, updated_at) "
        "VALUES (%s, %s, 100, 'admin', 'admin', NOW())",
        a,
        f"{y}-{mo:02d}",
    )
    try:
        for p in ("today", "week", "month", "year"):
            got = ok(api.get("/api/dashboard/rank" + q(period=p), w.admin))
            for k in ("target", "achieve", "elapsed"):
                assert k not in got["summary"]
            org = _row(got["orgs"], "factory_code", a)
            assert "target" not in org and "achieve" not in org
    finally:
        sql.exec("DELETE FROM rpt_gen_target WHERE factory_code = %s", a)


def test_trend_buckets_match_rank(w, api):
    a = w.org(uid("O")[:10])
    pi = uid("PI")
    w.order(uid("MO"), a, "C1", pi, ("M1", 17))
    ok(w.bind_pi(pi, w.rule("RG" + uid("")[:6].upper(), pi=pi)))
    w.generate(pi)
    for period in ("today", "week", "month", "year"):
        tr = ok(api.get("/api/dashboard/trend" + q(period=period), w.admin))
        n = len(tr["labels"])
        assert n == len(tr["keys"]) == len(tr["totals"]) == len(tr["prev"]) and n >= 1, period
        s = _row(tr["series"], "factory_code", a)
        assert s["total"] == 17 and sum(s["values"]) == 17 and s["values"][-1] == 17, period
        # 各格合计 = 各组织之和；与排行同口径
        assert tr["totals"] == [sum(x["values"][i] for x in tr["series"]) for i in range(n)]
        assert a in tr["codes"] and tr["codes"] == sorted(tr["codes"]), "页面按全部组织编码固定配色"
        rank = ok(api.get("/api/dashboard/rank" + q(period=period), w.admin))
        assert sum(tr["totals"]) == rank["summary"]["qty"], period
    assert len(ok(api.get("/api/dashboard/trend" + q(period="today"), w.admin))["labels"]) <= 24
    assert len(ok(api.get("/api/dashboard/trend" + q(period="year"), w.admin))["labels"]) <= 12
    # 选组织：只有该组织
    only = ok(api.get("/api/dashboard/trend" + q(period="month", factory_code=a), w.admin))
    assert [x["factory_code"] for x in only["series"]] == [a]
    assert api.get("/api/dashboard/trend" + q(period="all"), w.admin).code == "VALIDATION"


def test_org_status_funnel_without_bill_coverage(w, api):
    a, b = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    p1, p2 = uid("PI"), uid("PI")
    w.order(uid("MO"), a, "C1", p1, ("M1", 20), ("M2", 5))
    w.order(uid("MO"), a, "C1", p2, ("M1", 8))  # 不生成
    ok(w.bind_pi(p1, w.rule("RC" + uid("")[:6].upper(), pi=p1)))
    w.generate(p1)
    # 交付进度取单据汇总（后台按标记重算）：这里直接重算一次
    bill_stats.refresh(budget_seconds=None, wait=10)

    op_b = w.user(emp("K"), "operator", b)
    got = ok(api.get("/api/dashboard/org-status", op_b))
    oa = _row(got["orgs"], "factory_code", a)
    assert oa is not None, "全局可看：只授权组织 b 的操作员也看得到组织 a"
    # 按单据维度的订单生成覆盖已移除（2026-12-10）
    assert "coverage" not in oa and "coverage" not in got["total"]
    fun = oa["funnel"]
    assert (fun["qty"], fun["allocated"], fun["delivered"]) == (25, 0, 0) and fun["pending"] == 25
    assert oa["alerts"]["total"] == 0
    # 合计 = 各组织之和
    tot = got["total"]
    assert tot["funnel"]["qty"] == sum(r["funnel"]["qty"] for r in got["orgs"])
    assert ok(api.get("/api/dashboard/org-status", w.admin))["orgs"] == got["orgs"]


def test_rank_export_org_rank_and_status(w, api):
    import openpyxl

    a = w.org(uid("O")[:10])
    pi = uid("PI")
    w.order(uid("MO"), a, "CX", pi, ("M1", 9))
    ok(w.bind_pi(pi, w.rule("RE" + uid("")[:6].upper(), pi=pi)))
    w.generate(pi)
    op = w.user(emp("K"), "auditor", a)
    r = api.get("/api/dashboard/rank/export" + q(period="month"), op)
    assert r.status == 200, str(r)
    wb = openpyxl.load_workbook(io.BytesIO(r.raw), read_only=True)
    # PI、客户排行与订单生成覆盖已移除（2026-12-10）
    assert [ws.title for ws in wb.worksheets] == ["组织排行（本月）", "各组织状况（当前）"]
    orgs = [list(x) for x in wb.worksheets[0].iter_rows(values_only=True)]
    assert orgs[0] == ["名次", "生产组织编码", "生产组织", "生成数", "PI 数"]
    assert any(x[1] == a and x[3] == 9 and x[4] == 1 for x in orgs[1:])
    status = [list(x) for x in wb.worksheets[1].iter_rows(values_only=True)]
    assert status[0][:5] == ["生产组织编码", "生产组织", "现有号", "已分配", "已交付"]
    assert not any("单据" in str(h) or "覆盖" in str(h) for h in status[0])
    assert api.get("/api/dashboard/rank/export" + q(period="x"), op).code == "VALIDATION"
