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
    assert _row(got["customers"], "customer_code", ca)["qty"] == 30, "客户取单据台账"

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
    assert [ws.title for ws in wb.worksheets] == [
        "组织排行（本月·已分配）",
        "PI排行（本月·已分配）",
        "客户排行（本月·已分配）",
        "各组织状况（当前）",
    ]
    orgs = [list(x) for x in wb.worksheets[0].iter_rows(values_only=True)]
    assert orgs[0][:4] == ["名次", "生产组织编码", "生产组织", "分配数"]
    assert any(x[1] == a and x[3] == 6 for x in orgs[1:])
