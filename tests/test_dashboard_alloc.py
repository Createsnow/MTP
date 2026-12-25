"""首页排行榜「分配后才算」口径与每日累计趋势（2026-12-10）。

- basis=alloc：取成功的分配痕迹（SN_ALLOCATE、OK），按分配时间、分配到的组织；生成了没分配的不算；
  一次分配操作涉及多张单据算一次分配；归档表与在线表各有一份时不重复计；接口默认仍为生成口径（gen）。
- 今日的分配合计 = 首页「今日 · 分配」。
- 趋势 cum=1：每日累计，最后一格 = 排行上的数；本年按日分格；不传 cum 时与原来相同。
- 只读，不碰号、交付与 MES 接口。
"""

from __future__ import annotations

import io

from conftest import emp, ok, q, uid


def _row(rows: list[dict], key: str, val: str) -> dict | None:
    return next((r for r in rows if r[key] == val), None)


def _rank(api, token, **kw) -> dict:
    return ok(api.get("/api/dashboard/rank" + q(**kw), token))


def test_rank_alloc_basis_counts_only_allocated(w, api, sql):
    a, b = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    pa, pb, pc = uid("PI"), uid("PI"), uid("PI")
    ba1, ba2, bb, bc = uid("MO"), uid("MO"), uid("MO"), uid("MO")
    ca = uid("CU")
    w.order(ba1, a, ca, pa, ("M1", 20))
    w.order(ba2, a, ca, pa, ("M1", 10))
    w.order(bb, b, "C2", pb, ("M1", 15))
    w.order(bc, a, ca, pc, ("M1", 7))  # 只生成、不分配
    for pi in (pa, pb, pc):
        ok(w.bind_pi(pi, w.rule("RA" + uid("")[:6].upper(), pi=pi)))
        w.generate(pi)
    w.allocate(pa)  # 两张单据一次分配
    w.allocate(pb)

    gen = _rank(api, w.admin, period="month")
    assert gen["basis"] == "gen", "接口默认仍为生成口径"
    assert _row(gen["orgs"], "factory_code", a)["qty"] == 37

    op_b = w.user(emp("K"), "operator", b)
    got = _rank(api, op_b, period="month", basis="alloc")
    assert got["basis"] == "alloc"
    oa, ob = _row(got["orgs"], "factory_code", a), _row(got["orgs"], "factory_code", b)
    assert oa is not None, "全局可看：只授权组织 b 的操作员也看得到组织 a"
    assert (oa["qty"], oa["pis"], oa["jobs"]) == (30, 1, 1), "没分配的 pc 不算；一次分配两张单据算一次"
    assert (ob["qty"], ob["pis"], ob["jobs"]) == (15, 1, 1)
    assert oa["last_at"] is not None
    assert _row(got["pis"], "pi_no", pc) is None
    assert _row(got["pis"], "pi_no", pa)["qty"] == 30

    # 今日：分配合计与首页「今日 · 分配」同一口径
    today = _rank(api, w.admin, period="today", basis="alloc")
    home = ok(api.get("/api/dashboard", w.admin))
    assert today["summary"]["qty"] == home["today"].get("SN_ALLOCATE", 0)

    # 归档过程中在线表、归档表各有一份：不重复计
    sql.exec(
        "INSERT INTO sn_audit_archive SELECT a.*, UTC_TIMESTAMP() FROM sn_audit a "
        "WHERE a.action = 'SN_ALLOCATE' AND a.pi_no = %s",
        pa,
    )
    assert _row(_rank(api, w.admin, period="month", basis="alloc")["orgs"], "factory_code", a)["qty"] == 30
    # 只在归档表里（已从在线表移走）的照样算
    sql.exec("DELETE FROM sn_audit WHERE action = 'SN_ALLOCATE' AND pi_no = %s", pa)
    assert _row(_rank(api, w.admin, period="month", basis="alloc")["orgs"], "factory_code", a)["qty"] == 30

    # 分配挪到上期同期：本期没有、上期有的组织排在最后，环比按分配数算
    prev_at = got["prev_start"].replace("T", " ")[:19]
    sql.exec("UPDATE sn_audit SET created_at = %s WHERE action = 'SN_ALLOCATE' AND pi_no = %s", prev_at, pb)
    again = _rank(api, w.admin, period="month", basis="alloc")
    ob2 = _row(again["orgs"], "factory_code", b)
    assert (ob2["qty"], ob2["prev_qty"], ob2["change"]) == (0, 15, -100.0)
    assert again["orgs"][-1]["qty"] == 0

    # 失败的分配请求（result = FAIL）不算
    sql.exec(
        "INSERT INTO sn_audit(created_at, operator, source, action, result, factory_code, pi_no, qty) "
        "VALUES (UTC_TIMESTAMP(3), 'x', 'PAGE', 'SN_ALLOCATE', 'FAIL', %s, %s, 99)",
        a,
        pc,
    )
    assert _row(_rank(api, w.admin, period="month", basis="alloc")["orgs"], "factory_code", a)["qty"] == 30

    assert api.get("/api/dashboard/rank" + q(period="month", basis="x"), w.admin).code == "VALIDATION"
    assert api.get("/api/dashboard/trend" + q(period="month", basis="x"), w.admin).code == "VALIDATION"
    assert api.get("/api/dashboard/rank/export" + q(period="month", basis="x"), w.admin).code == "VALIDATION"


def test_trend_daily_cumulative_matches_rank(w, api):
    a = w.org(uid("O")[:10])
    pi, pi2 = uid("PI"), uid("PI")
    w.order(uid("MO"), a, "C1", pi, ("M1", 12))
    w.order(uid("MO"), a, "C1", pi2, ("M1", 5))
    for p in (pi, pi2):
        ok(w.bind_pi(p, w.rule("RT" + uid("")[:6].upper(), pi=p)))
        w.generate(p)
    w.allocate(pi)

    for basis, want in (("alloc", 12), ("gen", 17)):
        for period in ("today", "week", "month", "year"):
            tr = ok(api.get("/api/dashboard/trend" + q(period=period, basis=basis, cum=1), w.admin))
            assert tr["cum"] is True and tr["basis"] == basis
            n = len(tr["keys"])
            assert n == len(tr["labels"]) == len(tr["totals_cum"]) == len(tr["prev_cum"]) >= 1
            s = _row(tr["series"], "factory_code", a)
            assert len(s["cum"]) == n and s["cum"][-1] == want, (basis, period)
            assert all(x <= y for x, y in zip(s["cum"], s["cum"][1:], strict=False)), "累计只增不减"
            rank = _rank(api, w.admin, period=period, basis=basis)
            assert _row(rank["orgs"], "factory_code", a)["qty"] == want
            assert tr["totals_cum"][-1] == rank["summary"]["qty"], (basis, period)
            if period != "today":
                assert all(len(k) == 10 for k in tr["keys"]), "每日累计按日分格（本年也按日）"

    # 不传 cum：本年仍按月（原有行为）
    assert len(ok(api.get("/api/dashboard/trend" + q(period="year"), w.admin))["labels"]) <= 12


def test_rank_export_alloc_basis(w, api):
    import openpyxl

    a = w.org(uid("O")[:10])
    pi = uid("PI")
    w.order(uid("MO"), a, "CX", pi, ("M1", 6))
    ok(w.bind_pi(pi, w.rule("RX" + uid("")[:6].upper(), pi=pi)))
    w.generate(pi)
    w.allocate(pi)
    op = w.user(emp("K"), "auditor", a)
    r = api.get("/api/dashboard/rank/export" + q(period="month", basis="alloc"), op)
    assert r.status == 200, str(r)
    wb = openpyxl.load_workbook(io.BytesIO(r.raw), read_only=True)
    assert [ws.title for ws in wb.worksheets] == ["组织排行（本月·已分配）", "各组织状况（当前）"]
    orgs = [list(x) for x in wb.worksheets[0].iter_rows(values_only=True)]
    assert orgs[0] == ["名次", "生产组织编码", "生产组织", "SN 号分配数", "PI 数"]
    assert any(x[1] == a and x[3] == 6 and x[4] == 1 for x in orgs[1:])


def test_home_alloc_card(w, api):
    """首页概览（2026-12-25）：待分配、已分配各自的 SN 数、PI 数、单据数（单据汇总），按授权组织；
    审计员不看待分配。今日生成、分配另给 PI 数、单据数；累计生成的 PI 数、单据数只给系统管理员。"""
    from app.modules.sn.services import bill_stats

    a, b = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    pa, pb, pc = uid("PI"), uid("PI"), uid("PI")
    w.order(uid("MO"), a, "C1", pa, ("M1", 20))
    w.order(uid("MO"), a, "C1", pa, ("M1", 5))  # 同一 PI 第二张单据
    w.order(uid("MO"), b, "C2", pb, ("M1", 15))
    w.order(uid("MO"), a, "C1", pc, ("M1", 7))  # 只生成、不分配
    for pi in (pa, pb, pc):
        ok(w.bind_pi(pi, w.rule("RH" + uid("")[:6].upper(), pi=pi)))
        w.generate(pi)
    w.allocate(pa)
    w.allocate(pb)
    bill_stats.refresh(budget_seconds=None)

    op_a = w.user(emp("K"), "operator", a)
    home = ok(api.get("/api/dashboard", op_a))
    assert home["alloc"] == {
        "pending": {"qty": 7, "pis": 1, "bills": 1},
        "allocated": {"qty": 25, "pis": 1, "bills": 2},
    }, "只算授权组织 a"
    assert home["status_counts"]["PENDING_ALLOC"] == 7
    pb_ = home["today_pb"]
    assert pb_["SN_GENERATE"] == {"pis": 2, "bills": 3}, "组织 a 今日生成 pa（2 张单据）、pc（1 张）"
    assert pb_["SN_ALLOCATE"] == {"pis": 1, "bills": 2}
    assert home["today_prev"] == {}, "昨日同一时段没有作业"
    assert home["total_pb"] is None, "累计生成只给系统管理员"

    au = w.user(emp("K"), "auditor", a)
    home = ok(api.get("/api/dashboard", au))
    assert "pending" not in home["alloc"] and home["alloc"]["allocated"]["qty"] == 25, "审计员不看待分配"

    home = ok(api.get("/api/dashboard", w.admin))
    assert home["alloc"]["allocated"]["qty"] >= 40 and home["alloc"]["pending"]["bills"] >= 1
    assert home["total_pb"]["pis"] >= 3 and home["total_pb"]["bills"] >= 4, "现有号所在的 PI、单据（不限组织）"


def test_home_overview_prev_and_daily7(w, api, sql):
    """首页概览（2026-12-25）：昨日同一时段的生成、分配枚数，近 7 天每日生成、分配（今天到现在），
    与「今日」同一口径（成功的操作痕迹，按授权组织）；最后一天即今日的数。"""
    from datetime import datetime, timedelta

    a = w.org(uid("O")[:10])
    p1, p2 = uid("PI"), uid("PI")
    w.order(uid("MO"), a, "C1", p1, ("M1", 10))
    w.order(uid("MO"), a, "C1", p2, ("M1", 6))
    for pi in (p1, p2):
        ok(w.bind_pi(pi, w.rule("RD" + uid("")[:6].upper(), pi=pi)))
        w.generate(pi)
        w.allocate(pi)
    # p2 的生成、分配挪到昨天同一时刻：落在昨日同一时段、近 7 天的倒数第二天
    sql.exec(
        "UPDATE sn_audit SET created_at = created_at - INTERVAL 1 DAY "
        "WHERE pi_no = %s AND action IN ('SN_GENERATE','SN_ALLOCATE')",
        p2,
    )

    home = ok(api.get("/api/dashboard", w.user(emp("K"), "operator", a)))
    assert home["today"]["SN_GENERATE"] == 10 and home["today"]["SN_ALLOCATE"] == 10
    assert home["today_prev"] == {"SN_GENERATE": 6, "SN_ALLOCATE": 6}
    d7 = home["daily7"]
    # today_start 为当天 0 点的 UTC 时间（ISO），加上显示时区即本地日期
    local_today = datetime.fromisoformat(home["today_start"]).replace(tzinfo=None) + timedelta(
        minutes=home["tz_offset_min"]
    )
    assert len(d7["days"]) == 7 and d7["days"][-1] == local_today.strftime("%Y-%m-%d")
    assert d7["days"][-2] == (local_today - timedelta(days=1)).strftime("%Y-%m-%d")
    assert d7["SN_GENERATE"][-2:] == [6, 10] and d7["SN_ALLOCATE"][-2:] == [6, 10]
    assert d7["SN_GENERATE"][-1] == home["today"]["SN_GENERATE"], "最后一天 = 今日"
    assert sum(d7["SN_GENERATE"][:-2]) == 0
