"""前缀一个是另一个的开头时可以共存的情况（2026-12-10）：短前缀之后紧跟的第一个字符（流水第一位；带附件项次时为前
连接符第一个字符或项次第一位）拼不出长前缀多出部分的第一个字符时，两个前缀编不出相同的号，可以共存，
如 20190916（十进制流水）与 20190916-SOP-，选规则时不提示重号风险。其余互为开头的 2026-12-15 起也不拦，提示重号
风险（risks），生成时逐号查重（见 test_dup_skip）；2026-12-16 起识别码前缀层同样（见 test_inc_plain_coexist）。"""

from __future__ import annotations

from conftest import m, ok, uid

from app.core import encoding as codec


def P() -> str:
    return "W" + uid("").replace("-", "")


def mk(w, *lines, org=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False) | kv


def inc(head: str, **kv) -> dict:
    return custom(head, inc_start=0, inc_end=3, inc_tail="") | kv


def sns(sql, pi: str) -> list[str]:
    return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE seq_pi_no = %s ORDER BY seq_dec", pi)]


def test_lead_chars():
    assert codec.lead_chars(codec.Spec("A", "", 10, 4, "0123456789")) == frozenset("0123456789")
    assert "Z" in codec.lead_chars(codec.Spec("A", "", 36, 4, codec.DEFAULT_CHARSETS[36]))
    att = codec.Spec("A", "", 10, 4, "0123456789", with_attach=True, attach_head="-", attach_tail="-")
    assert codec.lead_chars(att) == frozenset("-")
    att0 = codec.Spec("A", "", 10, 4, "0123456789", with_attach=True, attach_head="", attach_tail="-")
    assert codec.lead_chars(att0) == frozenset("0123456789")


def test_longer_prefix_after_shorter(w, api, sql):
    """PI-1 用 20190916 这类前缀生成后，PI-2 选「前缀-SOP-」可以生成；PI-1 之后照常接着生成。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, p1, b1 = mk(w, ("M1", 2), org=org)
    _, p2, b2 = mk(w, ("M1", 2), org=org)
    _, p3, b3 = mk(w, ("M1", 1), org=org)
    ok(w.select(p1, [(b1, 1)], custom=custom(pre)))
    w.generate(p1)
    ok(w.select(p2, [(b2, 1)], custom=custom(pre + "-SOP-")))
    w.generate(p2)
    assert sns(sql, p2) == [f"{pre}-SOP-0001", f"{pre}-SOP-0002"], "两个前缀各自一套流水"
    ok(w.select(p3, [(b3, 1)], custom=custom(pre)))
    w.generate(p3)
    assert sns(sql, p3) == [f"{pre}0003"], "短前缀照常接着出号"
    assert sns(sql, p1) == [f"{pre}0001", f"{pre}0002"]


def test_shorter_prefix_after_longer(w, api, sql):
    """先有「前缀-SOP-」，再选短前缀（十进制流水）也可以。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, p1, b1 = mk(w, ("M1", 1), org=org)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(w.select(p1, [(b1, 1)], custom=custom(pre + "-SOP-")))
    w.generate(p1)
    ok(w.select(p2, [(b2, 1)], custom=custom(pre)))
    w.generate(p2)
    assert sns(sql, p2) == [f"{pre}0001"]


def risk_of(r) -> list[str]:
    return [x["other"] for x in ok(r)["risks"]]


def test_overlap_that_can_collide_warns(w, api, sql):
    """短前缀之后可能拼出长前缀多出的部分时提示重号风险（两个方向都查，不拦）：十进制流水 + 多出部分以数字开头；
    36 进制流水 + 多出部分以字母开头；带附件项次、前连接符与多出部分开头相同。拼不出的不提示。"""
    org = w.org(uid("O")[:10])
    pre, pre36, pre_att, pre_rev = P(), P(), P(), P()
    _, p1, b1 = mk(w, ("M1", 1), org=org)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    _, p3, b3 = mk(w, ("M1", 1, "", "1"), org=org)
    _, p4, b4 = mk(w, ("M1", 1), org=org)
    _, px, bx = mk(w, ("M1", 1), org=org)
    ok(w.select(p1, [(b1, 1)], custom=custom(pre)))
    w.generate(p1)
    ok(w.select(p2, [(b2, 1)], custom=custom(pre36, base=36)))
    w.generate(p2)
    ok(w.select(p3, [(b3, 1)], custom=custom(pre_att, with_attach=True, attach_head="-", attach_tail="-")))
    w.generate(p3)
    ok(w.select(p4, [(b4, 1)], custom=custom(pre_rev + "SOP")))
    w.generate(p4)
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre + "5"))) == [pre]
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre36 + "SOP"))) == [pre36]
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre36 + "-SOP-"))) == []
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre_att + "-SOP-"))) == [pre_att]
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre_att + "_SOP"))) == []
    # 反方向：已有长前缀 pre_rev + SOP，短前缀按本次的格式判断（36 进制可能拼出 S…，十进制不会）
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre_rev, base=36))) == [pre_rev + "SOP"]
    assert risk_of(w.select(px, [(bx, 1)], custom=custom(pre_rev))) == []


def test_rule_library_save(w, api):
    """规则库新建规则同样按这条判断（不拦，返回重号风险）。"""
    stem = P()
    w.rule(stem)

    def new(prefix, base=10):
        return api.post(
            "/api/rules",
            m(rule_code=uid("R"), rule_name="x", category_value=uid("PI"), prefix=prefix, base=base, seq_len=5),
            w.admin,
        )

    assert risk_of(new(stem + "1")) == [stem]
    assert risk_of(new(stem + "-SOP-")) == []
    stem2 = P()
    assert risk_of(new(stem2 + "-SOP-")) == []
    assert risk_of(new(stem2, base=36)) == [], "多出的部分以 - 开头，36 进制流水也拼不出"


def test_inc_head_coexists(w, api, sql):
    """识别码前缀层（2026-12-16 起）：号段之后紧跟流水，同普通前缀按第一个字符判断能否共存。"""
    org = w.org(uid("O")[:10])
    head = P()
    _, p1, b1 = mk(w, ("M1", 1), org=org)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(w.select(p1, [(b1, 1)], custom=inc(head)))
    w.generate(p1)
    assert ok(w.select(p2, [(b2, 1)], custom=custom(head + "-SOP-")))["risks"] == []
    assert ok(w.select(p2, [(b2, 1)], custom=custom(head + "0-SOP-")))["risks"] == [], "号段 0 之后是十进制流水"
    assert [x["other"] for x in ok(w.select(p2, [(b2, 1)], custom=custom(head + "01")))["risks"]] == [head + "0"]
