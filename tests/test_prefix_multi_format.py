"""同一前缀允许不同流水格式（2026-12-16）：
- 同一前缀共用一个流水计数器（sn_prefix_counter），各 PI、各单据的号按自己规则的格式（进制、流水位数、字符表）写；
- 流水格式按单据锁定：单据有号后只能继续用同一种（RULE_BILL_FORMAT_LOCKED），号全部删掉后可以换；
  附件项次段 2026-12-16 变更（六）起同样按单据锁定（见 test_prefix_attach_free.py）；
- 可能编出相同的号时（同位数换进制等）选规则提示重号风险（kind = FORMAT，不拦），生成时逐号查重、确认后跳过；
  号长固定且不同、前缀之后第一个字符拼不到一起、同字符表同后缀不带米数等编不出相同号时不提示、不查；
- 登记记住格式（custom_json 的 fmt）：同一 PI 两张单据用同一前缀的两种格式时各按各的；
- 前缀最大号已到本格式上限时提示（capacity，不拦）；任一种格式被突破过时不能关闭上限自动突破；
- 只给流水号、或完整 SN 按同一前缀的几种格式解出的流水不同时，流水范围查询报 QUERY_RANGE_AMBIGUOUS。"""

from __future__ import annotations

from conftest import m, ok, uid

from app.core import encoding as codec
from app.modules.sn.services import rules


def P() -> str:
    return "F" + uid("").replace("-", "")


def mk(w, *lines, org=None, pi=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi, bill = pi or uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False, seq_grow=False) | kv


def sns(sql, pi: str, bill: str | None = None) -> list[str]:
    if bill is None:
        rows = sql.all("SELECT sn FROM sn_item WHERE seq_pi_no = %s ORDER BY seq_dec", pi)
    else:
        rows = sql.all("SELECT sn FROM sn_item WHERE gen_bill_no = %s ORDER BY seq_dec", bill)
    return [r["sn"] for r in rows]


def run(w, p: dict, skip: bool | None = None):
    body = m(token=p["token"]) | ({} if skip is None else m(skip_dups=skip))
    return w.api.post("/api/generate/run", body, w.admin)


def gen_skip(w, pi: str, dups: int, **kw) -> None:
    p = ok(w.preview(pi, **kw))
    assert (p["dup"] or {}).get("qty", 0) == dups, p["dup"]
    if dups:
        assert run(w, p).code == "GEN_DUP_CONFIRM_REQUIRED"
    assert ok(run(w, p, True if dups else None))["status"] == "SUCCESS"


# ---------------------------------------------------------------- 纯函数


def test_format_pair_safe():
    d4 = codec.Spec("X", "", 10, 4, "0123456789", with_length=False)
    d6 = codec.Spec("X", "", 10, 6, "0123456789", with_length=False)
    h4 = codec.Spec("X", "", 16, 4, "0123456789ABCDEF", with_length=False)
    h6 = codec.Spec("X", "", 16, 6, "0123456789ABCDEF", with_length=False)
    letters = codec.Spec("X", "", 10, 4, "ABCDEFGHJK", with_length=False)
    assert rules.format_pair_safe(d4, d4, True), "同格式：共用计数器，流水不同号就不同"
    assert rules.format_pair_safe(d4, h6, False), "号长固定且不同"
    assert not rules.format_pair_safe(d4, h4, False), "同位数换进制：0010 按十进制为 10、按十六进制为 16"
    assert not rules.format_pair_safe(d4, h6, True), "自动突破：号长不固定"
    assert rules.format_pair_safe(d4, letters, True), "字符表没有相同的字符：第一位就不同"
    assert rules.format_pair_safe(d4, d6, True), "同字符表、同后缀、不带米数：号相同则流水相同"
    assert not rules.format_pair_safe(d4, codec.Spec("X", "Z", 10, 6, "0123456789", with_length=False), True)
    assert not rules.format_pair_safe(d4, codec.Spec("X", "", 10, 6, "0123456789", with_length=True), False), (
        "带米数：号长不固定"
    )


# ---------------------------------------------------------------- 跨 PI


def test_cross_pi_decimal_and_hex_share_counter_dups_skipped(w, api, sql):
    """PI-A 十进制 4 位出 1–12，PI-B 同前缀十六进制 4 位：选规则提示重号风险（FORMAT），流水接着排（13 起），
    十六进制 0010、0011、0012（16–18）与 A 的十进制号相同，预演列出、确认后跳过，往后补足。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 12), org=org)
    ok(w.select(a, [(ba, 1)], custom=custom(pre)))
    w.generate(a)
    assert sns(sql, a)[-1] == f"{pre}0012"
    _, b, bb = mk(w, ("M1", 4), org=org)
    r = ok(w.select(b, [(bb, 1)], custom=custom(pre, base=16)))
    risk = r["risks"]
    assert [(x["other"], x["kind"], x["generated"], x["pis"]) for x in risk] == [(pre, "FORMAT", True, [a])]
    assert {k: risk[0]["fmt"][k] for k in ("base", "seq_len", "charset", "attach_diff", "tail")} == {
        "base": 10,
        "seq_len": 4,
        "charset": "0123456789",
        "attach_diff": False,
        "tail": False,
    }
    gen_skip(w, b, 3)
    assert sns(sql, b) == [f"{pre}000D", f"{pre}000E", f"{pre}000F", f"{pre}0013"]
    rid = sql.scalar("SELECT id FROM sn_rule WHERE prefix = %s", pre)
    assert sql.count("SELECT COUNT(*) FROM sn_rule WHERE prefix = %s", pre) == 1, "一个前缀一条规则"
    vs = sql.all("SELECT base, claimed_pi, derived_from FROM sn_rule_version WHERE rule_id = %s ORDER BY id", rid)
    assert [(v["base"], v["claimed_pi"], v["derived_from"]) for v in vs] == [(10, a, None), (16, b, None)]
    assert sql.scalar("SELECT current_version FROM sn_rule WHERE id = %s", rid) == 1, "规则的当前版本不变"
    # 规则库前缀卡片：两种格式、标重号风险（含它自己）
    cards = {g["prefix"]: g for g in ok(api.get(f"/api/rules/prefixes?q={pre}", w.admin)).body}
    card = cards[pre]
    assert sorted((f["base"], f["pis"]) for f in card["formats"]) == [(10, [a]), (16, [b])]
    assert pre in card["dup_risk"]


def test_disjoint_charset_or_length_no_risk_no_check(w, sql):
    """号长固定且不同、字符表没有相同字符时不提示风险、不查重，共用计数器照常接着排。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 2), org=org)
    ok(w.select(a, [(ba, 1)], custom=custom(pre)))
    w.generate(a)
    _, b, bb = mk(w, ("M1", 1), org=org)
    assert ok(w.select(b, [(bb, 1)], custom=custom(pre, base=16, seq_len=5)))["risks"] == []
    r = ok(w.select(b, [(bb, 1)], custom=custom(pre, charset="ABCDEFGHJK")))
    assert r["risks"] == []
    p = ok(w.preview(b))
    assert p["dup"] is None or p["dup"]["qty"] == 0
    w.generate(b)
    assert sns(sql, b) == [f"{pre}AAAD"]


# ---------------------------------------------------------------- 同一 PI：按单据锁定


def test_bill_format_locked_other_bill_free(w, api, sql):
    """同一 PI：单据 a 十进制出号后 a 不能改十六进制（RULE_BILL_FORMAT_LOCKED），单据 b 可以（提示风险）；
    a 的号全部删掉后可以换。生成页上下文 bill_formats 列出有号单据的格式（页面按它置灰）。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 2), org=org)
    _, _, b = mk(w, ("M1", 2), org=org, pi=pi)
    ok(w.select(pi, [(a, 1)], custom=custom(pre)))
    w.generate(pi, bills=[a])
    r = w.select(pi, [(a, 1)], custom=custom(pre, base=16))
    assert r.code == "RULE_BILL_FORMAT_LOCKED", r.body
    assert r.body["params"]["bill_no"] == a
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    assert ctx["bill_formats"] == {
        a: {
            "prefix": pre,
            "base": 10,
            "seq_len": 4,
            "charset": "0123456789",
            "with_attach": False,
            "attach_head": "",
            "attach_tail": "",
        }
    }
    risk = ok(w.select(pi, [(b, 1)], custom=custom(pre, base=16)))["risks"]
    assert [(x["kind"], x["pis"]) for x in risk] == [("FORMAT", [pi])]
    w.generate(pi, bills=[b])
    assert sns(sql, pi, b) == [f"{pre}0003", f"{pre}0004"], "十六进制 3、4 与十进制 1、2 不重"
    ok(w.delete(pi, bills=[a]))
    ok(w.select(pi, [(a, 1)], custom=custom(pre, base=16)))


def test_mixed_formats_in_one_generation_checked(w, sql):
    """同一次生成里两张单据用同一前缀的十进制、十六进制：本批内部也逐号查重，确认后跳过，号都不同。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 12), org=org)
    _, _, b = mk(w, ("M1", 4), org=org, pi=pi)
    ok(w.select(pi, [(a, 1)], custom=custom(pre)))
    ok(w.select(pi, [(b, 1)], custom=custom(pre, base=16)))
    p = ok(w.preview(pi))
    assert p["dup"]["qty"] > 0
    assert ok(run(w, p, True))["status"] == "SUCCESS"
    got = sns(sql, pi)
    assert len(got) == 16 and len(set(got)) == 16


def test_registration_remembers_format(w, sql):
    """登记记住格式（F）：单据 a 十进制 4 位出了一部分号、单据 b 同前缀十六进制 5 位出号后，a 再生成仍按十进制 4 位
    （不会按本 PI 最近用的十六进制那一版）。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 2), ("M2", 2), org=org)
    _, _, b = mk(w, ("M1", 2), org=org, pi=pi)
    ok(w.select(pi, [(a, 1), (a, 2)], custom=custom(pre)))
    w.generate(pi, lines=[(a, 1)])
    ok(w.select(pi, [(b, 1)], custom=custom(pre, base=16, seq_len=5)))
    w.generate(pi, bills=[b])
    w.generate(pi, lines=[(a, 2)])
    assert sns(sql, pi, a) == [f"{pre}0001", f"{pre}0002", f"{pre}0005", f"{pre}0006"]
    assert sns(sql, pi, b) == [f"{pre}00003", f"{pre}00004"]
    pins = {r["bill_no"]: r["custom_json"] for r in sql.all("SELECT * FROM sn_bill_rule WHERE pi_no = %s", pi)}
    # 2026-12-16 变更（六）起另记附件项次段（带不带、前后连接符）
    assert pins[b] == '{"fmt": [16, 5, "0123456789ABCDEF", false, "", ""]}'


# ---------------------------------------------------------------- 容量、自动突破


def test_capacity_notice_and_grow_switch(w, api, sql):
    """前缀最大号已到本格式上限：选规则返回 capacity（开着自动突破时从更多位起编；关着时本格式已用完），不拦；
    任一种在用的格式已被超过时不能关闭自动突破。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 1), org=org)
    ok(w.select(a, [(ba, 1)], custom=custom(pre, seq_grow=True, seq_start=150)))
    w.generate(a)
    _, b, bb = mk(w, ("M1", 1), org=org)
    r = ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=2)))
    cap = r["capacity"]
    assert (cap["last"], cap["max_seq"], cap["grow"], cap["width"]) == (150, 99, True, 3)
    assert ok(w.select(b, [(bb, 1)], custom=custom(pre)))["capacity"] is None
    pv = ok(api.post("/api/rules/preview", custom(pre, seq_len=2, seq_grow=True, pi_no=b), w.admin))
    assert pv["capacity"]["width"] == 3
    # b 登记 2 位：最大号 150 已超过它，不能关闭
    ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=2)))
    assert api.put("/api/rules/prefixes/grow", m(prefix=pre, seq_grow=False), w.admin).code == "RULE_PREFIX_GROW_LOCKED"
    w.generate(b)
    assert sns(sql, b) == [f"{pre}151"], "从 3 位起编"
    assert api.put("/api/rules/prefixes/grow", m(prefix=pre, seq_grow=False), w.admin).code == "RULE_PREFIX_GROW_LOCKED"
    # 别的前缀：只有 4 位格式、没超过时可以关闭；之后选 2 位格式提示本格式已用完
    pre2 = P()
    _, c, bc = mk(w, ("M1", 1), org=org)
    ok(w.select(c, [(bc, 1)], custom=custom(pre2, seq_grow=True, seq_start=150)))
    w.generate(c)
    ok(api.put("/api/rules/prefixes/grow", m(prefix=pre2, seq_grow=False), w.admin))
    _, d, bd = mk(w, ("M1", 1), org=org)
    cap = ok(w.select(d, [(bd, 1)], custom=custom(pre2, seq_len=2)))["capacity"]
    assert (cap["grow"], cap["width"]) == (False, None)


# ---------------------------------------------------------------- 查询


def test_range_ambiguous_between_formats(w, api, sql):
    """同一 PI 同一前缀用了十进制、十六进制：只给流水号或号池里没有的完整 SN、按两种格式解出的流水不同时报
    QUERY_RANGE_AMBIGUOUS；解出相同的照常。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 2), org=org)
    _, _, b = mk(w, ("M1", 2), org=org, pi=pi)
    ok(w.select(pi, [(a, 1)], custom=custom(pre)))
    ok(w.select(pi, [(b, 1)], custom=custom(pre, base=16)))
    w.generate(pi, bills=[a])
    w.generate(pi, bills=[b])
    r = api.get(f"/api/sn?pi={pi}&seq_from=0010&seq_to=0020", w.admin)
    assert r.code == "QUERY_RANGE_AMBIGUOUS", r.body
    r = api.get(f"/api/sn?pi={pi}&seq_from={pre}0010&seq_to={pre}0020", w.admin)
    assert r.code == "QUERY_RANGE_AMBIGUOUS", r.body
    q = ok(api.get(f"/api/sn?pi={pi}&seq_from=1&seq_to=4", w.admin))
    assert sorted(x["sn"] for x in q["items"]) == [f"{pre}000{i}" for i in (1, 2, 3, 4)]
