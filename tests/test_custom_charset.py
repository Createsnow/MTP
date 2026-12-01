"""字符表（2026-12-01）：32 进制默认字符表改为标准写法 0–9、A–V；生成页自定义规则的流水组件可改字符表。

- 字符表只能是数字和大写字母、长度 = 进制、不重复；小写直接报错（页面输入时自动转大写）。
- 自定义规则不传或传空 charset = 该进制默认字符表，登记的参数里不带 charset（与原来相同）；自定义字符表随参数登记、
  随生成写入规则版本，上限自动突破加位的版本沿用它。
- 同一前缀下字符表锁定，RULE_PREFIX_FORMAT_LOCKED 带上已用的字符表。
- 规则库里自定义字符表的规则在生成页选项（custom）、PI 已用前缀（rule_prefix / prefix_locked）里带出 charset。"""

from __future__ import annotations

import json

import pytest
from conftest import m, ok, uid

from app.core import encoding as codec
from app.core.encoding import DEFAULT_CHARSETS, Spec

#: 倒序的 10 进制字符表：首字符 9 用于补位，1 → 8
REV10 = "9876543210"


def P() -> str:
    """各用例唯一的前缀（不与别的用例的前缀一个是另一个的开头）。"""
    return "K" + uid("").replace("-", "") + "Z"


def mk(w, *lines, org=None):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, "C1", pi, *lines)
    return org, pi, bill


def custom(prefix: str, base: int = 10, seq_len: int = 3, **kv) -> dict:
    return m(prefix=prefix, base=base, seq_len=seq_len, with_length=False, **kv)


def sns(sql, pi: str) -> list[str]:
    return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE seq_pi_no = %s ORDER BY seq_dec", pi)]


# ---------------------------------------------------------------------- 默认字符表与校验（不连库）


def test_default_32_charset_is_standard_and_matches_customer_examples():
    assert DEFAULT_CHARSETS[32] == "0123456789ABCDEFGHIJKLMNOPQRSTUV"
    s = Spec("Q", "", 32, 4, DEFAULT_CHARSETS[32], False)
    assert codec.encode_seq(435, s) == "00DJ"
    assert codec.encode_seq(704, s) == "00M0"
    assert codec.encode_seq(31, s) == "000V"
    assert codec.parse("Q00DJ", s) == 435


@pytest.mark.parametrize(
    ("charset", "code"),
    [
        ("0123456789abcdef", "RULE_CHARSET_INVALID"),  # 小写不自动转换
        ("0123456789ABCDE-", "RULE_CHARSET_INVALID"),
        ("0123456789ABCDE中", "RULE_CHARSET_INVALID"),
        ("0123456789ABCDEF0", "RULE_CHARSET_LENGTH"),
        ("0123456789ABCDEE", "RULE_CHARSET_DUPLICATE"),
    ],
)
def test_charset_only_digits_and_uppercase(charset, code):
    assert codec.validate(Spec("Q", "", 16, 4, charset, False)).name == code


def test_custom_uppercase_charset_is_valid():
    assert codec.validate(Spec("Q", "", 16, 4, "ZYXWVUTSRQPONMLK", False)) is None
    assert codec.validate(Spec("Q", "", 10, 4, "ABCDEFGHIJ", False)) is None


# ---------------------------------------------------------------------- 生成页自定义规则


def test_custom_charset_generates_and_is_registered(w, api, sql):
    """流水按自定义字符表写（首字符补位）；登记的参数、规则版本都记下字符表；示例号也按它。"""
    _, pi, bill = mk(w, ("M1", 2))
    p = P()
    c = custom(p, charset=REV10)
    r = ok(api.post("/api/rules/preview", c, w.admin))
    assert [x["sn"] for x in r["samples"][:2]] == [f"{p}998", f"{p}997"]
    ok(w.select(pi, [(bill, 1)], custom=c))
    reg = sql.one("SELECT custom_json FROM sn_pi_rule WHERE pi_no = %s", pi)
    assert json.loads(reg["custom_json"])["charset"] == REV10
    w.generate(pi)
    assert sns(sql, pi) == [f"{p}998", f"{p}997"]
    v = sql.one("SELECT charset FROM sn_rule_version WHERE prefix = %s AND claimed_pi = %s", p, pi)
    assert v["charset"] == REV10
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin)).body
    assert ctx["rule_prefix"]["custom"]["charset"] == REV10, "再打开选规则时带出已用的字符表"
    assert ctx["prefix_locked"][p]["charset"] == REV10


def test_default_charset_keeps_request_and_registration_unchanged(w, api, sql):
    """不传、传空或传默认字符表：按该进制默认字符表，登记的参数里不带 charset（与原来相同）。"""
    for cs in (None, "", DEFAULT_CHARSETS[32]):
        _, pi, bill = mk(w, ("M1", 1))
        p = P()
        c = custom(p, base=32, seq_len=4, seq_start=435)
        if cs is not None:
            c["charset"] = cs
        ok(w.select(pi, [(bill, 1)], custom=c))
        assert "charset" not in json.loads(
            sql.one("SELECT custom_json FROM sn_pi_rule WHERE pi_no = %s", pi)["custom_json"]
        )
        w.generate(pi)
        assert sns(sql, pi) == [f"{p}00DJ"], "32 进制默认字符表为标准写法，435 → 00DJ"


@pytest.mark.parametrize(
    ("charset", "code"),
    [
        ("987654321a", "RULE_CHARSET_INVALID"),
        ("987654321-", "RULE_CHARSET_INVALID"),
        ("98765", "RULE_CHARSET_LENGTH"),
        ("9876543211", "RULE_CHARSET_DUPLICATE"),
    ],
)
def test_custom_charset_rejected(w, api, sql, charset, code):
    _, pi, bill = mk(w, ("M1", 1))
    assert w.select(pi, [(bill, 1)], custom=custom(P(), charset=charset)).code == code
    assert api.post("/api/rules/preview", custom(P(), charset=charset), w.admin).code == code


def test_charset_locked_under_prefix(w, api, sql):
    """同一前缀下字符表锁定：别的 PI 用这个前缀时字符表不同（含不传 = 默认）报 RULE_PREFIX_FORMAT_LOCKED
    （带已用字符表），相同时共用前缀、流水接在共同的最大号之后。"""
    org = w.org(uid("O")[:10])
    _, pi, bill = mk(w, ("M1", 1), org=org)
    p = P()
    ok(w.select(pi, [(bill, 1)], custom=custom(p, charset=REV10)))
    w.generate(pi)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    for bad in (custom(p), custom(p, charset="0987654321")):
        r = w.select(p2, [(b2, 1)], custom=bad)
        assert r.code == "RULE_PREFIX_FORMAT_LOCKED", str(bad)
        assert r.body["params"]["charset"] == REV10
        assert REV10 in r.body["message"]
    ok(w.select(p2, [(b2, 1)], custom=custom(p, charset=REV10)))
    w.generate(p2)
    assert sns(sql, p2) == [f"{p}997"]


def test_grow_keeps_custom_charset(w, api, sql):
    """上限自动突破：加位另出的版本沿用自定义字符表（1 位用完 9 个号后接 2 位）。"""
    _, pi, bill = mk(w, ("M1", 11))
    p = P()
    ok(w.select(pi, [(bill, 1)], custom=custom(p, seq_len=1, seq_grow=True, charset=REV10)))
    w.generate(pi)
    got = sns(sql, pi)
    assert got[:2] == [f"{p}8", f"{p}7"] and got[8] == f"{p}0"
    assert got[9:] == [f"{p}89", f"{p}88"], "10 → 首位 1（8）+ 末位 0（9）"
    cs = {r["charset"] for r in sql.all("SELECT charset FROM sn_rule_version WHERE prefix = %s", p)}
    assert cs == {REV10}
    assert sql.scalar("SELECT COUNT(*) FROM sn_rule_version WHERE prefix = %s", p) == 2


def test_library_rule_charset_flows_to_generate_page(w, api, sql):
    """规则库里自定义字符表的规则：生成页选项的 custom 带出 charset，按它（自定义页签）选用时不报格式锁定、
    仍是这条规则。"""
    _, pi, bill = mk(w, ("M1", 1))
    p = P()
    rid = w.rule(p, base=10, seq_len=3, with_length=False, pi=pi, charset=REV10)
    opt = next(x for x in ok(api.get(f"/api/rules/options?pi={pi}", w.admin)).body if x["rule_id"] == rid)
    assert opt["custom"]["charset"] == REV10
    c = {k: opt["custom"][k] for k in ("prefix", "base", "seq_len", "charset", "with_length")}
    ok(w.select(pi, [(bill, 1)], custom=c))
    w.generate(pi)
    assert sns(sql, pi) == [f"{p}998"]
    assert sql.scalar("SELECT COUNT(DISTINCT rule_id) FROM sn_rule_version WHERE prefix = %s", p) == 1


def test_rule_library_charset_validation(w, api, sql):
    """规则库页：字符表同样只能是数字和大写字母（小写报错）。"""
    body = m(
        rule_code=uid("R"),
        rule_name="r",
        category_value=uid("PI"),
        prefix=P(),
        base=10,
        seq_len=4,
        with_length=False,
        charset="abcdefghij",
    )
    assert api.post("/api/rules", body, w.admin).code == "RULE_CHARSET_INVALID"
    body["charset"] = "ABCDEFGHIJ"
    ok(api.post("/api/rules", body, w.admin))
