"""首页管理看板（2026-12-10）：排行榜的同比、客户排行、月度目标达成，生成趋势，各组织状况，排行导出。

- 同比：与去年同期比（本月比去年同月同期）；客户排行按生成时订单的客户。
- 月度目标（表 rpt_gen_target，report 模块）：所有页面账户可看，只有系统管理员可设置，0 = 清除，留操作痕迹；
  本月达成率 = 生成数 ÷ 当月目标，本年 = ÷ 全年各月目标合计；今日、本周不显示目标。
- 生成趋势：按时段分格，各组织合计与排行同口径；上期同期按格对齐。
- 各组织状况：订单生成覆盖（应生成 / 已生成 / 未生成单据）、交付进度（现有号 → 已分配 → 已交付）、异常数。
- 全部只读（目标设置除外），全局可看，不碰号、交付与 MES 接口。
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


def test_customers_and_year_over_year(w, api, sql):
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

    # 客户排行：按订单客户合计，带生产组织；选组织时另给占本组织
    xa, xb = _row(got["customers"], "customer_code", ca), _row(got["customers"], "customer_code", cb)
    assert xa["qty"] == 30 and xa["pis"] == 1 and xa["orgs"][0]["factory_code"] == a
    assert xb["qty"] == 12 and xa["rank"] < xb["rank"] and xa["org_share"] is None
    assert got["customer_total"] >= 2 and sm["customers"] == got["customer_total"]
    only = ok(api.get("/api/dashboard/rank" + q(period="month", factory_code=a), w.admin))
    assert [(x["customer_code"], x["qty"], x["org_share"]) for x in only["customers"]] == [
        (ca, 30, round(30 * 100 / 42, 1)),
        (cb, 12, round(12 * 100 / 42, 1)),
    ]

    # 本年：去年同期即上期，同比与环比相同
    year = ok(api.get("/api/dashboard/rank" + q(period="year"), w.admin))
    assert year["summary"]["qty_yoy"] == year["summary"]["qty_change"]


def test_gen_targets_admin_only_and_achievement(w, api, sql):
    a = w.org(uid("O")[:10])
    pi = uid("PI")
    w.order(uid("MO"), a, "C1", pi, ("M1", 25))
    ok(w.bind_pi(pi, w.rule("RT" + uid("")[:6].upper(), pi=pi)))
    w.generate(pi)
    month = ok(api.get("/api/dashboard/rank" + q(period="month"), w.admin))
    y, mo = _ym(month)
    assert _row(month["orgs"], "factory_code", a)["target"] is None, "不设目标就不显示达成率"

    op = w.user(emp("K"), "operator", a)
    body = {"year": y, "items": [{"factory_code": a, "month": mo, "target_qty": 100}]}
    # 普通操作员可看不可设
    assert api.put("/api/report/gen-target", body, op).code == "FORBIDDEN"
    assert sql.count("SELECT COUNT(*) FROM rpt_gen_target WHERE factory_code = %s", a) == 0

    other = 12 if mo != 12 else 1
    body["items"].append({"factory_code": a, "month": other, "target_qty": 300})
    saved = ok(api.put("/api/report/gen-target", body, w.admin))
    assert saved["changed"] == 2
    item = _row(saved["items"], "factory_code", a)
    assert item["months"] == {
        str(min(mo, other)): 100 if mo < other else 300,
        str(max(mo, other)): 300 if mo < other else 100,
    }
    assert item["total"] == 400
    assert any(f["factory_code"] == a for f in saved["factories"])
    assert (
        sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_GEN_TARGET' AND detail LIKE %s", f"%{a}%") == 1
    )
    # 原样再存一次：没有变化，不留痕迹
    assert ok(api.put("/api/report/gen-target", body, w.admin))["changed"] == 0
    assert (
        sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_GEN_TARGET' AND detail LIKE %s", f"%{a}%") == 1
    )
    # 所有页面账户可看
    assert _row(ok(api.get("/api/report/gen-target" + q(year=y), op))["items"], "factory_code", a)["total"] == 400

    # 本月：25 / 100；本年：25 / 400；今日、本周不显示目标
    oa = _row(ok(api.get("/api/dashboard/rank" + q(period="month"), op))["orgs"], "factory_code", a)
    assert oa["target"] == 100 and oa["achieve"] == 25.0
    oy = _row(ok(api.get("/api/dashboard/rank" + q(period="year"), op))["orgs"], "factory_code", a)
    assert oy["target"] == 400 and oy["achieve"] == 6.2
    sm = ok(api.get("/api/dashboard/rank" + q(period="month"), op))["summary"]
    assert sm["target"] >= 100 and sm["elapsed"] is not None and 0 <= sm["elapsed"] <= 100
    for p in ("today", "week"):
        got = ok(api.get("/api/dashboard/rank" + q(period=p), op))
        assert _row(got["orgs"], "factory_code", a)["target"] is None and got["summary"]["target"] is None

    # 0 = 清除
    clear = {"year": y, "items": [{"factory_code": a, "month": m, "target_qty": 0} for m in (mo, other)]}
    assert ok(api.put("/api/report/gen-target", clear, w.admin))["changed"] == 2
    assert sql.count("SELECT COUNT(*) FROM rpt_gen_target WHERE factory_code = %s", a) == 0

    # 校验：未知组织、月份、负数、年份
    for bad, field in (
        ({"factory_code": uid("NOPE"), "month": 1, "target_qty": 1}, "factory_code"),
        ({"factory_code": a, "month": 13, "target_qty": 1}, "month"),
        ({"factory_code": a, "month": 1, "target_qty": -1}, "target_qty"),
    ):
        r = api.put("/api/report/gen-target", {"year": y, "items": [bad]}, w.admin)
        assert r.code == "VALIDATION" and r["params"]["detail"] == field, str(r)
    assert api.get("/api/report/gen-target" + q(year=1999), w.admin).code == "VALIDATION"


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


def test_org_status_coverage_funnel_and_visible_to_all(w, api):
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
    cov = oa["coverage"]
    assert (cov["bills"], cov["bills_done"], cov["bills_part"], cov["bills_none"]) == (2, 1, 0, 1)
    assert (cov["need"], cov["done"], cov["left"]) == (33, 25, 8) and cov["rate"] == round(25 * 100 / 33, 1)
    fun = oa["funnel"]
    assert (fun["qty"], fun["allocated"], fun["delivered"]) == (25, 0, 0) and fun["pending"] == 25
    assert oa["alerts"]["total"] == 0
    # 合计 = 各组织之和
    tot = got["total"]
    assert tot["coverage"]["need"] == sum(r["coverage"]["need"] for r in got["orgs"])
    assert tot["funnel"]["qty"] == sum(r["funnel"]["qty"] for r in got["orgs"])
    assert ok(api.get("/api/dashboard/org-status", w.admin))["orgs"] == got["orgs"]


def test_rank_export_four_sheets(w, api):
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
    assert [ws.title for ws in wb.worksheets] == [
        "组织排行（本月）",
        "PI排行（本月）",
        "客户排行（本月）",
        "各组织状况（当前）",
    ]
    orgs = [list(x) for x in wb.worksheets[0].iter_rows(values_only=True)]
    assert orgs[0][:4] == ["名次", "生产组织编码", "生产组织", "生成数"]
    assert any(x[1] == a and x[3] == 9 for x in orgs[1:])
    pis = [list(x) for x in wb.worksheets[1].iter_rows(values_only=True)]
    assert any(x[1] == pi for x in pis[1:])
    assert api.get("/api/dashboard/rank/export" + q(period="x"), op).code == "VALIDATION"
