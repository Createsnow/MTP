"""规则删除（2026-12-01）：规则下现在没有号即可删除（从没生成过，或生成过、号已全删），登记了它的 PI / 单据一并解除；
规则下还有号（含别的 PI 共用前缀的号）时不能删（RULE_IN_USE）。"""

from __future__ import annotations

from conftest import m, ok, uid


def P() -> str:
    return "W" + uid("").replace("-", "")


def mk(w, *lines, org=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def lib_rule(api, w, prefix: str):
    """规则库新建规则（不绑定 PI），返回响应。"""
    return api.post(
        "/api/rules",
        m(rule_code=uid("R"), prefix=prefix, base=10, seq_len=4, with_length=False),
        w.admin,
    )


def sns(sql, pi: str) -> list[str]:
    return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]


def regs(sql, rid: int) -> int:
    return sql.scalar(
        "SELECT (SELECT COUNT(*) FROM sn_pi_rule WHERE rule_id = %s) + (SELECT COUNT(*) FROM sn_bill_rule WHERE "
        "rule_id = %s) + (SELECT COUNT(*) FROM sn_pi_rule2 WHERE rule_id = %s) + (SELECT COUNT(*) FROM sn_bill_rule2 "
        "WHERE rule_id = %s)",
        rid,
        rid,
        rid,
        rid,
    )


def test_wrong_rule_deleted_after_all_sns_deleted_then_shorter_prefix(w, api, sql):
    """PI 用规则 X3 生成后发现规则写错：号还在时不能删；号全删掉后能删（PI 登记删号时已自动解除，2026-12-28）；
    之后规则库可新建与它互为开头的 X 并给 PI 用（旧规则还在时 2026-12-15 起也能建，提示重号风险）。"""
    pre = P()
    _, pi, bill = mk(w, ("M1", 2))
    rid = ok(lib_rule(api, w, pre + "3"))["rule"]["id"]
    ok(w.select(pi, [(bill, 1)], rule_id=rid))
    w.generate(pi)
    assert sns(sql, pi) == [f"{pre}30001", f"{pre}30002"]
    # 旧规则还在：互为开头 2026-12-15 起不拦，编辑时提示重号风险（号长相同：X 的 5 位流水 30000～39999 一段）
    pv = ok(api.post("/api/rules/preview", m(prefix=pre, base=10, seq_len=5, with_length=False), w.admin))
    assert [x["other"] for x in pv["risks"]] == [pre + "3"]
    r = api.delete(f"/api/rules/{rid}", w.admin)
    assert r.code == "RULE_IN_USE" and pre + "3" in r.body["message"], "有号不能删"
    # 规则库页面：有号不能删
    row = next(
        x for g in ok(api.get("/api/rules/prefixes", w.admin)).body for x in g["rules"] if x["rule"]["id"] == rid
    )
    assert row["rule_live"] is True and row["rule_used"] is True

    ok(w.delete(pi, bills=[bill]))
    assert sns(sql, pi) == []
    row = next(
        x for g in ok(api.get("/api/rules/prefixes", w.admin)).body for x in g["rules"] if x["rule"]["id"] == rid
    )
    assert row["rule_live"] is False and row["rule_used"] is True and row["bindings"]["pi"] == []
    r = ok(api.delete(f"/api/rules/{rid}", w.admin))
    assert r["id"] == rid and r["unbound_pis"] == []
    assert sql.scalar("SELECT COUNT(*) FROM sn_rule WHERE id = %s", rid) == 0
    assert sql.scalar("SELECT COUNT(*) FROM sn_rule_version WHERE rule_id = %s", rid) == 0
    assert regs(sql, rid) == 0 and sql.scalar("SELECT COUNT(*) FROM sn_pi_rule WHERE pi_no = %s", pi) == 0
    assert sql.scalar("SELECT COUNT(*) FROM sn_item_deleted WHERE pi_no = %s", pi) == 2, "删号存档不动"
    a = sql.one("SELECT * FROM sn_audit WHERE action = 'RULE_PI_UNBIND' AND result = 'OK' AND pi_no = %s", pi)
    assert a is not None and pre + "3" in a["detail"]

    # 新规则 X：规则库能建，PI 选用后从 1 开始
    rid2 = ok(lib_rule(api, w, pre))["rule"]["id"]
    ok(w.select(pi, [(bill, 1)], rule_id=rid2))
    w.generate(pi)
    assert sns(sql, pi) == [f"{pre}0001", f"{pre}0002"]
    assert api.delete(f"/api/rules/{rid2}", w.admin).code == "RULE_IN_USE"


def test_shared_rule_blocked_while_other_pi_has_sns(w, api, sql):
    """两张 PI 共用一条规则：一张删光号、另一张还有号时不能删；都删光后能删。各 PI 的登记在自己的号删光时自动解除。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, p1, b1 = mk(w, ("M1", 1), org=org)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    rid = ok(lib_rule(api, w, pre))["rule"]["id"]
    ok(w.select(p1, [(b1, 1)], rule_id=rid))
    w.generate(p1)
    ok(w.select(p2, [(b2, 1)], rule_id=rid))
    w.generate(p2)
    ok(w.delete(p1, bills=[b1]))
    assert regs(sql, rid) == 1, "PI-1 号删光：登记自动解除，PI-2 的不动"
    r = api.delete(f"/api/rules/{rid}", w.admin)
    assert r.code == "RULE_IN_USE" and pre in r.body["message"]
    ok(w.delete(p2, bills=[b2]))
    assert regs(sql, rid) == 0
    assert ok(api.delete(f"/api/rules/{rid}", w.admin))["unbound_pis"] == []


def test_bill_rule_and_second_sn_registrations_removed(w, api, sql):
    """单据规则、第二 SN 的登记也一并解除；登记别的规则的不动。号删光时登记已自动解除（2026-12-28），
    这里删号后重新选规则、还没生成时删规则。"""
    org, pi, bill = mk(w, ("M1", 1))
    ok(w.api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    first = ok(lib_rule(api, w, P()))["rule"]["id"]
    second = ok(lib_rule(api, w, P()))["rule"]["id"]
    ok(w.select(pi, [(bill, 1)], rule_id=first))
    ok(
        api.post(
            "/api/rules/line-select",
            m(pi_no=pi, lines=[m(bill_no=bill, seq=1)], rule_id=second, slot=2),
            w.admin,
        )
    )
    w.generate(pi)
    ok(w.delete(pi, bills=[bill]))
    assert regs(sql, first) == regs(sql, second) == 0, "号删光：第一、第二 SN 的登记都自动解除"
    ok(w.select(pi, [(bill, 1)], rule_id=first))
    ok(
        api.post(
            "/api/rules/line-select",
            m(pi_no=pi, lines=[m(bill_no=bill, seq=1)], rule_id=second, slot=2),
            w.admin,
        )
    )
    assert regs(sql, second) == 1
    assert ok(api.delete(f"/api/rules/{second}", w.admin))["unbound_pis"] == [pi]
    assert sql.scalar("SELECT COUNT(*) FROM sn_pi_rule2 WHERE pi_no = %s", pi) == 0
    assert sql.scalar("SELECT rule_id FROM sn_pi_rule WHERE pi_no = %s", pi) == first, "第一 SN 的登记不动"

    # 单据规则：PI 有两张单据，只给一张选了规则 → 单据规则（PI 默认是另一条规则）
    org2 = w.org(uid("O")[:10])
    pi2, ba, bb = uid("PI"), uid("MO"), uid("MO")
    w.order(ba, org2, "C1", pi2, ("M1", 1))
    w.order(bb, org2, "C1", pi2, ("M1", 1))
    dflt = ok(lib_rule(api, w, P()))["rule"]["id"]
    billr = ok(lib_rule(api, w, P()))["rule"]["id"]
    ok(w.bind_pi(pi2, dflt))
    ok(w.select(pi2, [(bb, 1)], rule_id=billr))
    assert sql.scalar("SELECT rule_id FROM sn_bill_rule WHERE bill_no = %s", bb) == billr
    assert ok(api.delete(f"/api/rules/{billr}", w.admin))["unbound_pis"] == [pi2]
    assert sql.scalar("SELECT COUNT(*) FROM sn_bill_rule WHERE bill_no = %s", bb) == 0
    assert sql.scalar("SELECT rule_id FROM sn_pi_rule WHERE pi_no = %s", pi2) == dflt, "PI 默认规则不动"
