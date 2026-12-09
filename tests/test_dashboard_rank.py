"""首页 SN 生成排行榜（2026-12-09）：按生产组织排 SN 生成数，PI 生成数 Top 10。

- 口径：成功的生成任务按计划物料行的组织计枚数（按生成时间），加没删除的 SN 导入；失败、取消的任务不算。
- 时段按账户时区：今日 / 本周 / 本月（默认）/ 本年；全局可看：所有页面账户都看全部生产组织，不按授权组织过滤。
- 只读，不改号与交付。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from conftest import emp, ok, q, uid

from app.core import utils as util
from app.modules.dashboard.services.rank import period_start


def test_period_start_in_account_tz():
    now = datetime(2026, 12, 9, 10, 0, 0)  # UTC；UTC+8 为 12-09 18:00（周三）
    assert period_start("today", 480, now) == datetime(2026, 12, 8, 16, 0)
    assert period_start("week", 480, now) == datetime(2026, 12, 6, 16, 0)  # 周一 12-07 0 点
    assert period_start("month", 480, now) == datetime(2026, 11, 30, 16, 0)
    assert period_start("year", 480, now) == datetime(2025, 12, 31, 16, 0)
    # UTC+7：越南组织
    assert period_start("month", 420, now) == datetime(2026, 11, 30, 17, 0)
    assert period_start("today", 420, now) == datetime(2026, 12, 8, 17, 0)


def _row(rows: list[dict], key: str, val: str) -> dict | None:
    return next((r for r in rows if r[key] == val), None)


def test_rank_by_org_and_pi_visible_to_all(w, api, sql):
    a, b = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    pa, pa2, pb = uid("PI"), uid("PI"), uid("PI")
    ba, ba2, bb = uid("MO"), uid("MO"), uid("MO")
    w.order(ba, a, "C1", pa, ("M1", 30), ("M2", 20))
    w.order(ba2, a, "C1", pa2, ("M1", 5))
    w.order(bb, b, "C2", pb, ("M1", 40))
    for pi, px in ((pa, "RA"), (pa2, "RC"), (pb, "RB")):
        ok(w.bind_pi(pi, w.rule(px + uid("")[:6].upper(), pi=pi)))
        w.generate(pi)
    # 把 pa2 的任务挪到去年：本月、本年都不算
    sql.exec("UPDATE sn_gen_job SET created_at = %s WHERE pi_no = %s", util.now() - timedelta(days=800), pa2)

    for period in ("month", "year"):
        got = ok(api.get("/api/dashboard/rank" + q(period=period), w.admin))
        oa, ob = _row(got["orgs"], "factory_code", a), _row(got["orgs"], "factory_code", b)
        assert oa["qty"] == 50 and oa["pis"] == 1 and oa["jobs"] == 1, period
        assert ob["qty"] == 40 and ob["pis"] == 1 and ob["jobs"] == 1, period
        assert _row(got["pis"], "pi_no", pa2) is None
    # 挪回本月：算进来
    sql.exec("UPDATE sn_gen_job SET created_at = %s WHERE pi_no = %s", util.now(), pa2)
    month = ok(api.get("/api/dashboard/rank" + q(period="month"), w.admin))
    oa = _row(month["orgs"], "factory_code", a)
    assert oa["qty"] == 55 and oa["pis"] == 2 and oa["jobs"] == 2
    # 名次：枚数多的在前
    qtys = [o["qty"] for o in month["orgs"]]
    assert qtys == sorted(qtys, reverse=True)
    assert [o["rank"] for o in month["orgs"]] == list(range(1, len(qtys) + 1))

    # 选组织：PI 排行只含该组织的 PI
    only_a = ok(api.get("/api/dashboard/rank" + q(factory_code=a), w.admin))
    assert only_a["period"] == "month", "默认本月"
    assert all(p["orgs"][0]["factory_code"] == a for p in only_a["pis"])
    assert [p["pi_no"] for p in only_a["pis"]][:2] == [pa, pa2]

    # 全局可看：只授权组织 b 的普通操作员、审计员也看得到组织 a 的排行，与系统管理员看到的相同
    op = w.user(emp("K"), "operator", b)
    aud = w.user(emp("K"), "auditor", b)
    for tok in (op, aud):
        mine = ok(api.get("/api/dashboard/rank" + q(period="month"), tok))
        assert _row(mine["orgs"], "factory_code", a)["qty"] == 55
        assert mine["orgs"] == month["orgs"]

    # 失败、取消的任务不算
    sql.exec("UPDATE sn_gen_job SET status = 'FAILED' WHERE pi_no = %s", pb)
    again = ok(api.get("/api/dashboard/rank" + q(period="month"), op))
    assert _row(again["orgs"], "factory_code", b) is None
    sql.exec("UPDATE sn_gen_job SET status = 'SUCCESS' WHERE pi_no = %s", pb)

    # SN 导入算生成（与首页累计生成同口径），整单删除的不算；导入不算生成次数
    for n, deleted in ((1, None), (2, None), (3, util.now())):
        sql.exec(
            "INSERT INTO sn_import_item(import_no, sn, pi_no, bill_no, bill_seq, cur_bill_seq, material_code, "
            "attach_no, serial_text, seq_base, seq_len, seq_dec, customer_code, factory_code, row_no, created_by, "
            "created_at, deleted_at) VALUES (%s,%s,%s,%s,1,1,'M1','1','1',10,1,%s,'C2',%s,%s,'t',%s,%s)",
            uid("IM"),
            uid("SN"),
            pb,
            bb,
            n,
            b,
            n,
            util.now(),
            deleted,
        )
    ob = _row(ok(api.get("/api/dashboard/rank" + q(period="today"), op))["orgs"], "factory_code", b)
    assert ob["qty"] == 42 and ob["jobs"] == 1

    # 只有今日、本周、本月、本年
    for bad in ("all", "x"):
        assert api.get("/api/dashboard/rank" + q(period=bad), w.admin).code == "VALIDATION"
