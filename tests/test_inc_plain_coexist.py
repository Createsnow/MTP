"""普通前缀与识别码前缀（2026-12-16）：普通前缀与识别码前缀层（及其号段）、识别码前缀层之间相同或互为开头不再拦，
选规则时提示重号风险，生成时逐号查重，由用户确认跳过重号或取消改规则。
- 同名（普通 ASDF 与识别码 ASDF）挂在同一条规则下：当前版本是先建的那一种，后来的一种不换当前版本，
  各 PI 按自己登记的那一种继续生成；规则库点选按当前版本。
- 号段的完整前缀与别的前缀完全相同：同一个前缀，格式相同共用一套流水（不会重号），格式不同报格式锁定。"""

from __future__ import annotations

from conftest import m, ok, uid
from test_inc_prefix import C


def P() -> str:
    return "J" + uid("").replace("-", "")


def mk(w, *lines, org=None, customer="C1", pi=None):
    org = org or w.org(uid("O")[:10])
    pi, bill = pi or uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def plain(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False, seq_grow=False) | kv


def inc(head: str, **kv) -> dict:
    return plain(head, inc_start=0, inc_end=3, inc_tail="") | kv


def sns(sql, pi: str) -> list[str]:
    return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE seq_pi_no = %s ORDER BY id", pi)]


def run(w, p: dict, skip: bool | None = None):
    body = m(token=p["token"]) | ({} if skip is None else m(skip_dups=skip))
    return w.api.post("/api/generate/run", body, w.admin)


def gen_skip(w, pi: str, dups: int) -> None:
    """预演有 dups 个重号：不确认不能生成，确认跳过后生成。"""
    p = ok(w.preview(pi))
    assert p["dup"]["qty"] == dups, p["dup"]
    if dups:
        assert run(w, p).code == "GEN_DUP_CONFIRM_REQUIRED"
    assert ok(run(w, p, True if dups else None))["status"] == "SUCCESS"


def others(r) -> list[str]:
    return sorted(x["other"] for x in r["risks"])


def rule_and_current(sql, prefix: str) -> tuple[dict, dict]:
    r = sql.one("SELECT * FROM sn_rule WHERE prefix = %s", prefix)
    v = sql.one("SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = %s", r["id"], r["current_version"])
    return r, v


def test_plain_first_then_inc_same_name(w, api, sql):
    """用户场景：PI-A 用普通 ASDF + 流水先生成，PI-B 再用 ASDF + 识别码 + 流水：选规则不拦、提示风险；生成时逐号查重，
    确认后跳过重号；之后两边各按自己的规则继续生成（再撞号照样查出）。规则库里仍是一条规则，当前版本是普通版本。"""
    org = w.org(uid("O")[:10])
    cust = C()
    pre = P()
    _, a, ba = mk(w, ("M1", 3), org=org)
    ok(w.select(a, [(ba, 1)], custom=plain(pre, seq_len=5)))
    w.generate(a)
    assert sns(sql, a) == [f"{pre}0000{i}" for i in (1, 2, 3)]
    _, b, bb = mk(w, ("M1", 5), org=org, customer=cust)
    r = ok(w.select(b, [(bb, 1)], custom=inc(pre)))
    assert r["rule"]["inc"]["value"] == 0 and others(r) == [pre]
    gen_skip(w, b, 3)
    assert sns(sql, b) == [f"{pre}0{q:04d}" for q in range(4, 9)], "跳过 PI-A 已有的 3 个号、往后补足"
    rule, cur = rule_and_current(sql, pre)
    assert sql.count("SELECT COUNT(*) FROM sn_rule WHERE prefix = %s", pre) == 1, "一个前缀一条规则"
    assert (cur["inc_head"], cur["claimed_pi"]) == (None, a), "当前版本仍是先建的普通版本"
    assert rule["inc_customers"] == f",{cust},"
    iv = sql.one("SELECT * FROM sn_rule_version WHERE rule_id = %s AND claimed_pi = %s", rule["id"], b)
    assert (iv["prefix"], iv["inc_head"], iv["inc_value"]) == (f"{pre}0", pre, 0)
    # 两边各按自己的规则继续生成（新单据用 PI 默认规则）
    mk(w, ("M1", 1), org=org, pi=a)
    gen_skip(w, a, 5)
    assert sns(sql, a)[-1] == f"{pre}00009", "普通前缀接着编，跳过 PI-B 的 00004~00008"
    mk(w, ("M1", 1), org=org, customer=cust, pi=b)
    gen_skip(w, b, 1)
    assert sns(sql, b)[-1] == f"{pre}00010", "识别码号段接着编，跳过 PI-A 的 00009"
    # 规则库点选这条规则：按当前版本（普通），共用前缀
    _, c, bc = mk(w, ("M1", 1), org=org, customer=cust)
    r = ok(w.select(c, [(bc, 1)], rule_id=rule["id"]))
    assert r["rule"]["inc"] is None and r["rule"]["plan"] == "SHARE"
    # 规则库：同一张卡片，标出同名混挂与重号风险；前缀详情两边的 PI 都列出
    card = next(g for g in ok(api.get(f"/api/rules/prefixes?q={pre}", w.admin)).body if g["prefix"] == pre)
    assert card["mixed"] is True and pre in card["dup_risk"]
    assert [x["pi_no"] for x in card["inc"]["values"]] == [b]
    usage = ok(api.get(f"/api/rules/prefixes/usage?prefix={pre}", w.admin)).body
    assert usage["mixed"] is True and {x["pi_no"] for x in usage["pis"]} == {a, b}
    # 适用客户在规则库可以改（记在这条规则上）
    ok(api.put(f"/api/rules/{rule['id']}/inc-customers", {"customers": [cust]}, w.admin))


def test_inc_first_then_plain_same_name(w, api, sql):
    """反方向：PI-A 先用识别码 ASDF，PI-B 再用普通 ASDF：不拦、提示风险，生成时查重跳过；当前版本、适用客户不变，
    同客户的 PI 仍按识别码取下一个值。"""
    org = w.org(uid("O")[:10])
    cust = C()
    pre = P()
    _, a, ba = mk(w, ("M1", 2), org=org, customer=cust)
    ok(w.select(a, [(ba, 1)], custom=inc(pre)))
    w.generate(a)
    assert sns(sql, a) == [f"{pre}00001", f"{pre}00002"]
    _, b, bb = mk(w, ("M1", 3), org=org)
    r = ok(w.select(b, [(bb, 1)], custom=plain(pre, seq_len=5)))
    assert others(r) == [f"{pre}0"]
    gen_skip(w, b, 2)
    assert sns(sql, b) == [f"{pre}0000{i}" for i in (3, 4, 5)]
    rule, cur = rule_and_current(sql, pre)
    assert (cur["inc_head"], cur["claimed_pi"], rule["inc_customers"]) == (pre, a, f",{cust},")
    _, c, bc = mk(w, ("M1", 1), org=org, customer=cust)
    assert ok(w.select(c, [(bc, 1)], rule_id=rule["id"]))["rule"]["inc"]["value"] == 1
    w.generate(c)
    assert sns(sql, c) == [f"{pre}10001"]
    # PI-B 再生成仍按普通规则
    mk(w, ("M1", 1), org=org, pi=b)
    gen_skip(w, b, 0)
    assert sns(sql, b)[-1] == f"{pre}00006"


def test_inc_heads_overlap_not_blocked(w, sql):
    """两个识别码前缀层互为开头（ASDF 与 ASDF0）：不拦，提示风险，生成时查重；拼不出相同号的（ASDF 与 ASDFX）不提示。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 2), org=org, customer=C())
    ok(w.select(a, [(ba, 1)], custom=inc(pre)))
    w.generate(a)
    _, b, bb = mk(w, ("M1", 2), org=org, customer=C())
    assert others(ok(w.select(b, [(bb, 1)], custom=inc(pre + "X")))) == []
    r = ok(w.select(b, [(bb, 1)], custom=inc(pre + "0", seq_len=3)))
    assert others(r) == [f"{pre}0"]
    gen_skip(w, b, 2)
    assert sns(sql, b) == [f"{pre}00003", f"{pre}00004"]


def test_segment_equals_plain_prefix(w, sql):
    """号段的完整前缀正好等于普通前缀：共用这个前缀、流水一起排（不会重号）；2026-12-16 起格式不同（位数不同）
    也可以，按各自位数写号。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 2), org=org)
    ok(w.select(a, [(ba, 1)], custom=plain(pre + "0")))
    w.generate(a)
    _, b, bb = mk(w, ("M1", 2), org=org, customer=C())
    ok(w.select(b, [(bb, 1)], custom=inc(pre)))
    w.generate(b)
    assert sns(sql, b) == [f"{pre}00003", f"{pre}00004"], "与 PI-A 共用前缀，流水接着排"
    pre2 = P()
    _, a2, ba2 = mk(w, ("M1", 1), org=org)
    ok(w.select(a2, [(ba2, 1)], custom=plain(pre2 + "0", seq_len=5)))
    w.generate(a2)
    _, b2, bb2 = mk(w, ("M1", 1), org=org, customer=C())
    ok(w.select(b2, [(bb2, 1)], custom=inc(pre2)))
    w.generate(b2)
    assert sns(sql, b2) == [f"{pre2}00002"], "位数不同也共用计数器"
    # 反方向：号段在先，普通前缀等于它、格式不同
    _, a3, ba3 = mk(w, ("M1", 1), org=org)
    ok(w.select(a3, [(ba3, 1)], custom=plain(pre + "0", seq_len=5)))
    w.generate(a3)
    assert sns(sql, a3) == [f"{pre}000005"]
