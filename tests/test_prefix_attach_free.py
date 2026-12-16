"""同一前缀下附件项次段不再按前缀锁定（2026-12-16 变更（六））：
- 带不带附件项次、前后连接符：同一前缀下各 PI、各单据可以不同，共用一个流水计数器；
- 按单据锁定：单据有号后只能继续用同一种（RULE_BILL_FORMAT_LOCKED，与流水格式一起），号全部删掉后可以换；
- 可能编出相同号的（如一个不带附件项次、一个前连接符为空）选规则提示重号风险（FORMAT，attach_diff），生成时逐号查重；
  编不出的（紧跟前缀的字符不同、前连接符相同而后连接符第一个字符不同）不提示、不查；
- 登记记住附件项次段（custom_json 的 fmt 六项），同一 PI 两张单据同一前缀、不同附件项次段各按各的；
  变更（六）之前只记了三项的登记照常按流水格式解析；
- 有历史水位的前缀：可能重号的附件项次段仍锁定（RULE_PREFIX_ATTACH_LOCKED），编不出相同号的可以；
- 开着上限自动突破、同一流水格式与附件项次段只是后缀 / 米数 / 单位不同：加位前后可能拼出相同的号，原来不提示、
  生成撞号整次回滚（GEN_DUPLICATE_SN），现在提示重号风险（tail）、生成时逐号查重、确认后跳过。"""

from __future__ import annotations

from conftest import m, ok, uid

from app.core import encoding as codec
from app.modules.sn.services import rules


def P() -> str:
    return "G" + uid("").replace("-", "")


def mk(w, *lines, org=None, pi=None):
    org = org or w.org(uid("O")[:10])
    pi, bill = pi or uid("PI"), uid("MO")
    w.order(bill, org, "C1", pi, *lines)
    return org, pi, bill


def plain(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False, seq_grow=False) | kv


def att(prefix: str, head: str = "-", tail: str = "-", **kv) -> dict:
    return plain(prefix, with_attach=True, attach_head=head, attach_tail=tail) | kv


def sns(sql, pi: str, bill: str | None = None) -> list[str]:
    if bill is None:
        rows = sql.all("SELECT sn FROM sn_item WHERE seq_pi_no = %s ORDER BY seq_dec", pi)
    else:
        rows = sql.all("SELECT sn FROM sn_item WHERE gen_bill_no = %s ORDER BY seq_dec", bill)
    return [r["sn"] for r in rows]


def run(w, p: dict, skip: bool | None = None):
    body = m(token=p["token"]) | ({} if skip is None else m(skip_dups=skip))
    return w.api.post("/api/generate/run", body, w.admin)


# ---------------------------------------------------------------- 纯函数


def test_format_pair_safe_attach_and_tail():
    d = "0123456789"
    none = codec.Spec("X", "", 10, 4, d, with_length=False)
    dash = codec.Spec("X", "", 10, 4, d, with_length=False, with_attach=True, attach_head="-", attach_tail="-")
    under = codec.Spec("X", "", 10, 4, d, with_length=False, with_attach=True, attach_head="-", attach_tail="_")
    bare = codec.Spec("X", "", 10, 4, d, with_length=False, with_attach=True, attach_head="", attach_tail="-")
    assert rules.format_pair_safe(none, dash, True), "紧跟前缀的：数字流水与 - 拼不到一起"
    assert rules.format_pair_safe(dash, under, True), "前连接符相同、后连接符第一个字符不同"
    assert not rules.format_pair_safe(none, bare, False), "都以数字开头：X1-0001 与 X + 流水 … 可能拼到一起"
    s1 = codec.Spec("X", "1", 10, 1, d, with_length=False)
    s0 = codec.Spec("X", "", 10, 1, d, with_length=False)
    assert rules.format_pair_safe(s1, s0, False), "不自动突破：流水位置、位数都相同"
    assert not rules.format_pair_safe(s1, s0, True), "自动突破：1 位流水 1 + 后缀 1 与 2 位流水 11 相同"
    sx = codec.Spec("X", "-A", 10, 1, d, with_length=False)
    assert rules.format_pair_safe(sx, s0, True), "后缀以 - 开头、流水里没有 -：加位前后拼不到一起"
    assert rules.format_pair_safe(s1, s1, True), "完全相同的版本"


# ---------------------------------------------------------------- 跨 PI、按单据锁定


def test_cross_pi_attach_variants_share_counter(w, sql):
    """PI-A 带附件项次（- / -），PI-B 同前缀不带附件项次：不提示风险，共用流水计数器；PI-C 前连接符为空（紧跟前缀的是
    项次数字）与 B 可能重号：提示 FORMAT（attach_diff），生成时逐号查重。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 2, "100", "1"), org=org)
    ok(w.select(a, [(ba, 1)], custom=att(pre)))
    w.generate(a)
    _, b, bb = mk(w, ("M1", 2, "100", "1"), org=org)
    assert ok(w.select(b, [(bb, 1)], custom=plain(pre)))["risks"] == []
    w.generate(b)
    assert sns(sql, a) == [f"{pre}-1-0001", f"{pre}-1-0002"]
    assert sns(sql, b) == [f"{pre}0003", f"{pre}0004"], "流水接在共同的最大号之后"
    _, c, bc = mk(w, ("M1", 1, "100", "1"), org=org)
    risk = ok(w.select(c, [(bc, 1)], custom=att(pre, head="")))["risks"]
    assert [(x["kind"], x["fmt"]["attach_diff"], x["fmt"]["with_attach"]) for x in risk] == [("FORMAT", True, False)]
    assert "不带附件项次" in risk[0]["format"]
    p = ok(w.preview(c))
    assert p["generatable"]
    assert ok(run(w, p, True if (p["dup"] or {}).get("qty") else None))["status"] == "SUCCESS"
    assert sns(sql, c) == [f"{pre}1-0005"]
    rid = sql.scalar("SELECT id FROM sn_rule WHERE prefix = %s", pre)
    assert sql.count("SELECT COUNT(*) FROM sn_rule WHERE prefix = %s", pre) == 1, "一个前缀一条规则"
    assert sql.scalar("SELECT current_version FROM sn_rule WHERE id = %s", rid) == 1, "规则的当前版本不变"


def test_attach_locked_per_bill(w, api, sql):
    """单据 a 带附件项次出号后不能改成不带 / 换连接符（RULE_BILL_FORMAT_LOCKED），同一 PI 的单据 b 可以；
    生成页上下文 bill_formats 带附件项次段；a 的号全部删掉后可以换。改米数、单位、后缀不受影响。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 2, "100", "1"), org=org)
    _, _, b = mk(w, ("M1", 1, "100", "1"), org=org, pi=pi)
    ok(w.select(pi, [(a, 1)], custom=att(pre)))
    w.generate(pi, bills=[a])
    for bad in (plain(pre), att(pre, tail="_")):
        r = w.select(pi, [(a, 1)], custom=bad)
        assert r.code == "RULE_BILL_FORMAT_LOCKED", (bad, r.body)
        assert "附件项次" in r.body["params"]["format"], r.body
    ok(w.select(pi, [(a, 1)], custom=att(pre, suffix="-X")))
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    f = ctx["bill_formats"][a]
    assert (f["with_attach"], f["attach_head"], f["attach_tail"]) == (True, "-", "-")
    ok(w.select(pi, [(b, 1)], custom=plain(pre)))
    w.generate(pi, bills=[b])
    assert sns(sql, pi, b) == [f"{pre}0003"]
    ok(w.delete(pi, bills=[a]))
    ok(w.select(pi, [(a, 1)], custom=plain(pre)))


def test_registration_remembers_attach(w, sql):
    """同一 PI 两张单据同一前缀：a 带附件项次、b 不带；交替生成后各按各的（登记记住附件项次段，
    不会按本 PI 最近用的那一版）。
    变更（六）之前只记了流水格式三项的登记照常解析。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 1, "100", "1"), ("M2", 1, "100", "2"), org=org)
    _, _, b = mk(w, ("M1", 1, "100", "1"), ("M2", 1, "100", "2"), org=org, pi=pi)
    ok(w.select(pi, [(a, 1), (a, 2)], custom=att(pre)))
    w.generate(pi, lines=[(a, 1)])
    ok(w.select(pi, [(b, 1), (b, 2)], custom=plain(pre)))
    w.generate(pi, lines=[(b, 1)])
    w.generate(pi, lines=[(a, 2)])
    assert sns(sql, pi, a) == [f"{pre}-1-0001", f"{pre}-2-0003"]
    pins = {r["bill_no"]: r["custom_json"] for r in sql.all("SELECT * FROM sn_bill_rule WHERE pi_no = %s", pi)}
    assert pins[b] == '{"fmt": [10, 4, "0123456789", false, "", ""]}'
    # 早先的登记只有三项：按流水格式解析（同格式下取本 PI 最近用的版本，与变更（六）之前相同），照常生成
    sql.exec("UPDATE sn_bill_rule SET custom_json = %s WHERE bill_no = %s", '{"fmt": [10, 4, "0123456789"]}', b)
    w.generate(pi, lines=[(b, 2)])
    assert sns(sql, pi, b) == [f"{pre}0002", f"{pre}0004"]


def test_floor_prefix_keeps_unsafe_attach_locked(w, sql):
    """有历史水位的前缀（水位以下的号在测试库、查不到）：可能重号的附件项次段仍锁定，编不出相同号的可以。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, bill = mk(w, ("M1", 3, "100", "1"), org=org)
    ok(w.select(pi, [(bill, 1)], custom=plain(pre)))
    w.generate(pi)
    ok(w.delete(pi, bills=[bill]))
    sql.exec("DELETE FROM sn_item_deleted WHERE seq_prefix = %s", pre)
    sql.exec(
        "INSERT INTO sn_prefix_floor(prefix, floor_seq_dec, src_db, created_by, created_at) "
        "VALUES (%s, 3, 'sn_test', 'test', UTC_TIMESTAMP())",
        pre,
    )
    _, p2, b2 = mk(w, ("M1", 1, "100", "1"), org=org)
    r = w.select(p2, [(b2, 1)], custom=att(pre, head=""))
    assert r.code == "RULE_PREFIX_ATTACH_LOCKED", r.body
    ok(w.select(p2, [(b2, 1)], custom=att(pre)))


# ---------------------------------------------------------------- 后缀不同 + 上限自动突破


def test_grow_suffix_variant_risk_and_skip(w, sql):
    """同一前缀、同一流水格式（1 位、开上限自动突破）：PI-A 后缀 1 出 1–2（X11、X21），PI-B 不带后缀接着编：
    突破到 2 位后的 11 与 A 的 X11 相同。原来选规则不提示、生成撞号整次回滚；现在提示重号风险（tail）、逐号查重、
    确认跳过。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 2), org=org)
    ok(w.select(a, [(ba, 1)], custom=plain(pre, seq_len=1, seq_grow=True, suffix="1")))
    w.generate(a)
    assert sns(sql, a) == [f"{pre}11", f"{pre}21"]
    _, b, bb = mk(w, ("M1", 10), org=org)
    risk = ok(w.select(b, [(bb, 1)], custom=plain(pre, seq_len=1, seq_grow=True)))["risks"]
    assert [(x["kind"], x["fmt"]["tail"]) for x in risk] == [("FORMAT", True)]
    p = ok(w.preview(b))
    assert p["dup"]["qty"] == 1, p["dup"]
    assert run(w, p).code == "GEN_DUP_CONFIRM_REQUIRED"
    assert ok(run(w, p, True))["status"] == "SUCCESS"
    got = sns(sql, b)
    assert f"{pre}11" not in got and len(got) == 10 and len(set(got) | set(sns(sql, a))) == 12
