"""前缀用途只看号（2026-12-28）：前缀下现在有第一 SN 的号时不能用作第二 SN，有第二 SN 的号时不能用作第一 SN；
选了还没生成的、选过又改掉的、生成过但号已删光的都不算，谁先生成谁先用（后生成的报错，须重新选规则）。
删号后号删光自动解除登记：单据规则（单据自己生成的号全部删掉）、PI 默认规则（删到沿用它的单据，且沿用它的单据的号
都删光），第一、第二 SN 各按自己的号，按「解除 PI 绑定」留痕。"""

from __future__ import annotations

from conftest import m, ok, uid


def P() -> str:
    return "U" + uid("").replace("-", "")


def mk(w, *lines, org=None, pi=None):
    org = org or w.org(uid("O")[:10])
    pi, bill = pi or uid("PI"), uid("MO")
    w.order(bill, org, "C1", pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False) | kv


def set_dual(w, pi: str, on: bool = True):
    return w.api.post("/api/generate/dual", m(pi_no=pi, dual=on), w.admin)


def select2(w, pi: str, lines, custom=None):
    return w.api.post(
        "/api/rules/line-select",
        m(pi_no=pi, lines=[m(bill_no=b, seq=s) for b, s in lines], custom=custom, slot=2),
        w.admin,
    )


def options(api, w, pi: str, slot: int = 1) -> list[dict]:
    return ok(api.get(f"/api/rules/options?pi={pi}" + ("&slot=2" if slot == 2 else ""), w.admin)).body


def unbind_audits(sql, pi: str, del_no: str) -> list[dict]:
    return sql.all(
        "SELECT bill_no, detail FROM sn_audit WHERE action = 'RULE_PI_UNBIND' AND pi_no = %s AND batch_no = %s "
        "ORDER BY id",
        pi,
        del_no,
    )


def test_selected_not_generated_does_not_block(w, api, sql):
    """选了还没生成的不算在用：别的 PI 可以把同一前缀选作另一用途，两个方向一样；选规则时不登记前缀用途。"""
    x, y = P(), P()
    org, p1, b1 = mk(w, ("M1", 1))
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p2))
    ok(w.select(p1, [(b1, 1)], custom=custom(x)))
    ok(select2(w, p2, [(b2, 1)], custom=custom(x)))
    _, p3, b3 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p3))
    ok(select2(w, p3, [(b3, 1)], custom=custom(y)))
    _, p4, b4 = mk(w, ("M1", 1), org=org)
    ok(w.select(p4, [(b4, 1)], custom=custom(y)))
    assert sql.count("SELECT COUNT(*) FROM sn_prefix_role WHERE prefix IN (%s, %s)", x, y) == 0
    # 本 PI 第一、第二前缀相同或互为开头（2026-12-29 起按号）：第一前缀只选了还没生成时选第二 SN 规则不拦，
    # 一起生成时拦（另一个 SN 有号后选规则就拦，见 test_dual_sn.test_pair_prefix_by_numbers）
    assert select2(w, p4, [(b4, 1)], custom=custom(y + "Z")).code == "DUAL_NOT_ENABLED"
    ok(set_dual(w, p4))
    ok(select2(w, p4, [(b4, 1)], custom=custom(y + "Z")))
    assert w.preview(p4).code == "RULE2_SAME_PREFIX"


def test_first_to_generate_wins(w, api, sql):
    """谁先生成谁先用：p1 把 x 选作第一 SN、p2 把 x 选作第二 SN，都还没生成；p1 先生成后，p2 用预演时的确认
    生成报 RULE_PREFIX_ROLE_FIRST（带有号的 PI），重新预演时物料行提示 RULE2_ROLE，重新选第二 SN 规则后可以生成。"""
    x, z = P(), P()
    org, p1, b1 = mk(w, ("M1", 1))
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p2))
    ok(w.select(p1, [(b1, 1)], custom=custom(x)))
    ok(w.select(p2, [(b2, 1)], custom=custom(P())))
    ok(select2(w, p2, [(b2, 1)], custom=custom(x)))
    early = ok(w.preview(p2))
    assert early["generatable"], str(early)
    w.generate(p1)
    r = api.post("/api/generate/run", m(token=early["token"]), w.admin)
    assert r.code == "RULE_PREFIX_ROLE_FIRST" and p1 in r.body["message"], str(r)
    p = ok(w.preview(p2))
    assert not p["generatable"] and p["issues"][0]["issues"] == ["RULE2_ROLE"], str(p)
    r = select2(w, p2, [(b2, 1)], custom=custom(x))
    assert r.code == "RULE_PREFIX_ROLE_FIRST" and r.body["params"]["pis"] == p1, str(r)
    assert x not in {o["prefix"] for o in options(api, w, p2, 2)}
    ok(select2(w, p2, [(b2, 1)], custom=custom(z)))
    w.generate(p2)
    assert sql.scalar("SELECT role FROM sn_prefix_role WHERE prefix = %s", z) == 2


def test_role_follows_live_numbers_both_ways(w, api, sql):
    """前缀下有第二 SN 的号时不能用作第一 SN；号全部删掉后可以，从 1 起编，前缀用途改记为最近一次生成的（第一 SN）。
    再全部删掉后又可以用作第二 SN。另一用途、现在没有号的规则仍列在选项里，标出最近一次生成的用途、排在后面。"""
    org, p1, b1 = mk(w, ("M1", 2))
    ok(set_dual(w, p1))
    a, b = P(), P()
    ok(w.select(p1, [(b1, 1)], custom=custom(a)))
    ok(select2(w, p1, [(b1, 1)], custom=custom(b)))
    w.generate(p1)
    assert sql.scalar("SELECT role FROM sn_prefix_role WHERE prefix = %s", b) == 2
    _, p2, b2 = mk(w, ("M1", 2), org=org)
    r = w.select(p2, [(b2, 1)], custom=custom(b))
    assert r.code == "RULE_PREFIX_ROLE_SECOND" and r.body["params"]["pis"] == p1, str(r)
    assert b not in {o["prefix"] for o in options(api, w, p2)}
    ok(w.delete(p1, bills=[b1]))
    opts = options(api, w, p2)
    i = next(k for k, o in enumerate(opts) if o["prefix"] == b)
    assert opts[i]["role"] == 2 and all(o["role"] == 2 for o in opts[i:]), "另一用途的排在本用途之后"
    ok(w.select(p2, [(b2, 1)], custom=custom(b)))
    w.generate(p2)
    assert sorted(r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s", p2)) == [f"{b}0001", f"{b}0002"]
    assert sql.scalar("SELECT prefix FROM sn_prefix_role WHERE prefix = %s", b) is None
    # 现在 b 下有第一 SN 的号：不能用作第二 SN
    _, p3, b3 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p3))
    ok(w.select(p3, [(b3, 1)], custom=custom(P())))
    assert select2(w, p3, [(b3, 1)], custom=custom(b)).code == "RULE_PREFIX_ROLE_FIRST"
    ok(w.delete(p2, bills=[b2]))
    o = next(o for o in options(api, w, p3, 2) if o["prefix"] == b)
    assert o["role"] == 1
    ok(select2(w, p3, [(b3, 1)], custom=custom(b)))
    w.generate(p3)
    assert sql.scalar("SELECT role FROM sn_prefix_role WHERE prefix = %s", b) == 2


def test_inc_rule_judged_by_head(w, api, sql):
    """带识别码的规则按前缀层判断：前缀层下任一号段有第一 SN 的号，前缀层文本就不能用作第二 SN。"""
    head = P()
    org, p1, b1 = mk(w, ("M1", 1))
    ok(w.select(p1, [(b1, 1)], custom=custom(head, inc_start=0, inc_end=3, inc_tail="")))
    w.generate(p1)
    assert sql.scalar("SELECT seq_prefix FROM sn_item WHERE pi_no = %s", p1) == f"{head}0"
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p2))
    ok(w.select(p2, [(b2, 1)], custom=custom(P())))
    r = select2(w, p2, [(b2, 1)], custom=custom(head))
    assert r.code == "RULE_PREFIX_ROLE_FIRST" and r.body["params"]["pis"] == p1, str(r)


def test_delete_unbinds_bill_rule_then_pi_default(w, api, sql):
    """单据自己生成的号全部删掉时解除单据规则（之后沿用 PI 默认规则）；只删一部分不解除。删到沿用 PI 默认规则的单据、
    且沿用它的单据的号都删光时解除 PI 默认规则，沿用它、还没生成的单据一起失去规则。规则留在规则库。"""
    org, pi, b1 = mk(w, ("M1", 2))
    _, _, b2 = mk(w, ("M1", 2), org=org, pi=pi)
    _, _, b3 = mk(w, ("M1", 1), org=org, pi=pi)
    x, y = P(), P()
    ok(w.select(pi, [(b1, 1), (b2, 1), (b3, 1)], custom=custom(x)))
    ok(w.select(pi, [(b2, 1)], custom=custom(y)))
    assert sql.scalar("SELECT prefix FROM sn_bill_rule WHERE bill_no = %s", b2) == y
    w.generate(pi, bills=[b1])
    w.generate(pi, bills=[b2])
    # 只删一部分：不解除
    v = ok(w.delete(pi, start_sn=f"{y}0001", preview=True))
    assert v["unbind"] == []
    r = ok(w.delete(pi, start_sn=f"{y}0001"))
    assert r["unbound"] == [] and sql.scalar("SELECT prefix FROM sn_bill_rule WHERE bill_no = %s", b2) == y
    # 删光 b2：解除 b2 的单据规则，PI 默认规则不动（b1 还有号）
    ry = sql.scalar("SELECT rule_id FROM sn_bill_rule WHERE bill_no = %s", b2)
    want = [m(slot=1, pi_no=pi, bill_no=b2, prefix=y, rule_id=ry)]
    assert ok(w.delete(pi, bills=[b2], preview=True))["unbind"] == want
    r = ok(w.delete(pi, bills=[b2]))
    assert r["unbound"] == want
    assert sql.one("SELECT * FROM sn_bill_rule WHERE bill_no = %s", b2) is None
    assert sql.scalar("SELECT prefix FROM sn_pi_rule WHERE pi_no = %s", pi) == x
    audits = unbind_audits(sql, pi, r["del_no"])
    assert [a["bill_no"] for a in audits] == [b2] and "自动解除单据规则" in audits[0]["detail"], audits
    assert sql.scalar("SELECT prefix FROM sn_rule WHERE id = %s", ry) == y, "规则留在规则库"
    # b2 沿用 PI 默认规则：接着 x 生成
    p = ok(w.preview(pi, bills=[b2]))
    assert p["generatable"] and p["items"][0]["start_sn"] == f"{x}0003", str(p)
    # 删光 b1：沿用 PI 默认规则的单据（b1、b2、还没生成的 b3）都没有号了，解除 PI 默认规则
    rx = sql.scalar("SELECT rule_id FROM sn_pi_rule WHERE pi_no = %s", pi)
    want = [m(slot=1, pi_no=pi, bill_no=None, prefix=x, rule_id=rx)]
    assert ok(w.delete(pi, bills=[b1], preview=True))["unbind"] == want
    r = ok(w.delete(pi, bills=[b1]))
    assert r["unbound"] == want and sql.one("SELECT * FROM sn_pi_rule WHERE pi_no = %s", pi) is None
    assert "自动解除PI 默认规则" in unbind_audits(sql, pi, r["del_no"])[0]["detail"]
    p = ok(w.preview(pi))
    assert not p["generatable"] and {tuple(i["issues"]) for i in p["issues"]} == {("NO_RULE",)}, str(p)


def test_delete_keeps_pi_default_while_follower_has_numbers(w, api, sql):
    """沿用 PI 默认规则的单据还有别的有号：删光其中一张不解除 PI 默认规则。"""
    org, pi, b1 = mk(w, ("M1", 1))
    _, _, b2 = mk(w, ("M1", 1), org=org, pi=pi)
    ok(w.select(pi, [(b1, 1), (b2, 1)], custom=custom(P())))
    w.generate(pi)
    r = ok(w.delete(pi, bills=[b1]))
    assert r["unbound"] == [] and sql.one("SELECT * FROM sn_pi_rule WHERE pi_no = %s", pi) is not None


def test_transferred_out_then_deleted_in_other_pi_unbinds_origin(w, api, sql):
    """号转到别的 PI 后在那边删光：原单据的号删光，原 PI 的登记一并解除（删号时锁了流水归属 PI）。"""
    org = w.org(uid("O")[:10])
    _, pi, src = mk(w, ("M1", 3), org=org)
    _, pi2, dst = mk(w, ("M1", 3), org=org)
    ok(w.select(pi, [(src, 1)], custom=custom(P())))
    w.generate(pi)
    w.allocate(pi)
    body = m(pi_no=pi, bill_no=src, scope="MATERIAL", material_code="M1", to_pi=pi2, to_bill=dst, to_factory=org)
    ok(api.post("/api/transfers/bill", body | m(to_material="M1", reason="拆单"), w.admin))
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE gen_bill_no = %s AND pi_no = %s", src, pi2) == 3
    assert sql.one("SELECT * FROM sn_pi_rule WHERE pi_no = %s", pi) is not None, "号转出后还在，不解除"
    r = ok(w.delete(pi2, lines=[(dst, 1)]))
    assert [(x["pi_no"], x["bill_no"]) for x in r["unbound"]] == [(pi, None)]
    assert sql.one("SELECT * FROM sn_pi_rule WHERE pi_no = %s", pi) is None


def test_delete_unbinds_second_sn_bill_rule(w, api, sql):
    """第二 SN 的单据规则按第二 SN 的号判断，随第一 SN 一起解除。"""
    org, pi, b1 = mk(w, ("M1", 1))
    _, _, b2 = mk(w, ("M1", 1), org=org, pi=pi)
    ok(set_dual(w, pi))
    a, b, c = P(), P(), P()
    ok(w.select(pi, [(b1, 1), (b2, 1)], custom=custom(a)))
    ok(select2(w, pi, [(b1, 1), (b2, 1)], custom=custom(b)))
    ok(select2(w, pi, [(b2, 1)], custom=custom(c)))
    assert sql.scalar("SELECT prefix FROM sn_bill_rule2 WHERE bill_no = %s", b2) == c
    w.generate(pi, bills=[b1])
    w.generate(pi, bills=[b2])
    r = ok(w.delete(pi, bills=[b2]))
    assert [(x["slot"], x["bill_no"], x["prefix"]) for x in r["unbound"]] == [(2, b2, c)], r["unbound"]
    assert sql.one("SELECT * FROM sn_bill_rule2 WHERE bill_no = %s", b2) is None
    assert sql.scalar("SELECT prefix FROM sn_pi_rule2 WHERE pi_no = %s", pi) == b
    assert sql.scalar("SELECT prefix FROM sn_pi_rule WHERE pi_no = %s", pi) == a
