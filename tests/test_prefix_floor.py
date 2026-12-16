"""前缀历史水位（V2 sn_prefix_floor，2026-12-14）：正式库从空库上线，只从测试库带规则、不带号（运维手册 4.4）。
带过来的前缀记下测试库的前缀最大流水（水位）：水位及以下的号在测试库、正式库里没有，但不能再编出来——
生成接在水位之后、不算空号段（手动起止号也取不到）、删号退回最大号不低于水位、前缀算「有号」（格式锁定、
规则不能删、与它互为开头的前缀照常拦下）。没有水位的前缀与原来完全相同。

「带过来」的模拟：PI-1 在本库用前缀生成 n 枚后删光（规则、版本归属、PI 登记都在，号池没有号），删号存档也清掉
（4.4 不带号与删号存档），再按 4.4 写前缀最大号与水位。"""

from __future__ import annotations

import re
from pathlib import Path

from conftest import DB, m, ok, uid

from app.modules.sn.services import rules


def P() -> str:
    return "F" + uid("").replace("-", "")


def mk(w, *lines, org=None):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, "C1", pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False) | kv


def sns(sql, prefix: str) -> list[str]:
    return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE seq_prefix = %s ORDER BY seq_dec", prefix)]


def gaps(w, pi: str) -> list[tuple[int, int]]:
    g = ok(w.api.get(f"/api/generate/gaps?pi={pi}", w.admin))
    return [(x["start_seq"], x["end_seq"]) for x in g["segments"]]


def counter(sql, prefix: str) -> int:
    return int(sql.scalar("SELECT last_seq_dec FROM sn_prefix_counter WHERE prefix = %s", prefix))


def carried(w, sql, n: int = 9, floor: bool = True):
    """模拟从测试库带过来的前缀：返回 (org, pi, bill, prefix)。前缀最大号 = n；floor 时另写水位 n。"""
    org, pi, bill = mk(w, ("M1", n))
    pre = P()
    ok(w.select(pi, [(bill, 1)], custom=custom(pre)))
    w.generate(pi)
    ok(w.delete(pi, bills=[bill]))
    sql.exec("DELETE FROM sn_item_deleted WHERE seq_prefix = %s", pre)
    # 4.4：前缀最大号与水位都按测试库的前缀最大号写
    sql.exec("UPDATE sn_prefix_counter SET last_seq_dec = %s WHERE prefix = %s", n, pre)
    if floor:
        sql.exec(
            "INSERT INTO sn_prefix_floor(prefix, floor_seq_dec, src_db, created_by, created_at) "
            "VALUES (%s, %s, 'sn_test', 'test', UTC_TIMESTAMP())",
            pre,
            n,
        )
    return org, pi, bill, pre


def test_generate_continues_after_floor(w, api, sql):
    """带过来的前缀接着测试库的最大号编；同前缀别的 PI 也接在后面；前缀最大号的行丢了也不会从 1 编。"""
    org, pi, bill, pre = carried(w, sql)
    j = w.generate(pi)
    assert (j["start_seq_dec"], j["end_seq_dec"]) == (10, 18)
    assert sns(sql, pre)[0] == f"{pre}0010" and counter(sql, pre) == 18
    rid = sql.scalar("SELECT id FROM sn_rule WHERE prefix = %s", pre)
    _, p2, b2 = mk(w, ("M1", 2), org=org)
    ok(w.select(p2, [(b2, 1)], rule_id=rid))
    w.generate(p2)
    assert sns(sql, pre)[-2:] == [f"{pre}0019", f"{pre}0020"]
    # 前缀最大号（sn_prefix_counter）的行没带过来、只有水位时：仍接在水位之后
    _, p3, _, pre3 = carried(w, sql, n=5)
    sql.exec("DELETE FROM sn_prefix_counter WHERE prefix = %s", pre3)
    assert rules.prefix_last(pre3) == 5
    j = w.generate(p3)
    assert (j["start_seq_dec"], j["end_seq_dec"]) == (6, 10)


def test_floor_is_not_a_gap_and_range_cannot_take_it(w, api, sql):
    """水位及以下不是空号段（没有水位时整段 1～9 都会被当成空号段）；手动起止号落在水位以下时一个也取不到，
    全部接在最大号之后；选水位以下的「空号段」报 GEN_GAP_INVALID。"""
    _, p0, _, pre0 = carried(w, sql, floor=False)
    assert gaps(w, p0) == [(1, 9)], "对照：只带前缀最大号、不带水位，测试库的号会被当成空号段"
    _, pi, bill, pre = carried(w, sql)
    assert gaps(w, pi) == []
    pv = ok(w.preview(pi, lines=[(bill, 1)], seq=(1, 9)))
    assert pv["items"][0]["segs"] == [[10, 18]] and (pv["range_qty"], pv["overflow_qty"]) == (0, 9)
    assert w.preview(pi, lines=[(bill, 1)], seq=(1, 3), gaps=[[4, 6]]).code == "GEN_GAP_INVALID"
    # 水位之后照常有空号段：生成 10～18 后删中间 12～13
    w.generate(pi)
    ok(w.delete(pi, start_sn=f"{pre}0012", end_sn=f"{pre}0013"))
    assert gaps(w, pi) == [(12, 13)]
    pv = ok(w.preview(pi, lines=[(bill, 1)], seq=(1, 13)))
    assert pv["items"][0]["segs"] == [[12, 13]] and pv["range_qty"] == 2


def test_tail_delete_rolls_back_no_lower_than_floor(w, api, sql):
    """正式库生成 10～18 后删光：前缀最大号退回到水位 9（确认框提示下次从 10 起），不退回 0；再生成仍从 10 起。"""
    _, pi, bill, pre = carried(w, sql)
    w.generate(pi)
    pv = ok(w.delete(pi, bills=[bill], preview=True))
    assert pv["prefix_rollback"] == [{"prefix": pre, "last_seq": 18, "new_last": 9, "next_seq": 10}]
    r = ok(w.delete(pi, bills=[bill]))
    assert r["prefix_rollback"] == pv["prefix_rollback"]
    assert (counter(sql, pre), gaps(w, pi)) == (9, [])
    j = w.generate(pi)
    assert (j["start_seq_dec"], j["end_seq_dec"]) == (10, 18)
    # 删到水位上：前缀最大号已在水位，不列退回
    ok(w.delete(pi, start_sn=f"{pre}0015", end_sn=f"{pre}0018"))
    assert counter(sql, pre) == 14
    ok(w.delete(pi, bills=[bill]))
    assert counter(sql, pre) == 9


def test_floor_prefix_counts_as_live(w, api, sql):
    """有水位的前缀算有号：不算腾空（水位以下的号不在号池、查不了重：可能编出相同号的别的流水格式仍锁定，
    同字符表只改位数可以，2026-12-16；改用与它互为开头的前缀时提示重号风险），规则不能删。
    没有水位时（对照）这个前缀已腾空，上面这些都放行——正式库就会编出与测试库相同的号。"""
    _, p0, _, pre0 = carried(w, sql, floor=False)
    assert rules.prefix_released(pre0, p0) and not rules._live(pre0)
    _, pi, bill, pre = carried(w, sql)
    assert not rules.prefix_released(pre, pi) and rules._live(pre) and not rules.prefix_abandoned(pre)
    assert w.select(pi, [(bill, 1)], custom=custom(pre, base=16)).code == "RULE_PREFIX_FORMAT_LOCKED"
    assert ok(w.select(pi, [(bill, 1)], custom=custom(pre, seq_len=6)))["risks"] == []
    ok(w.select(pi, [(bill, 1)], custom=custom(pre)))
    # 互为开头 2026-12-15 起不拦：有水位的前缀算有号，提示重号风险
    risk = ok(w.select(pi, [(bill, 1)], custom=custom(pre + "9")))["risks"]
    assert [(x["other"], x["generated"]) for x in risk] == [(pre, True)]
    rid = sql.scalar("SELECT id FROM sn_rule WHERE prefix = %s", pre)
    r = api.delete(f"/api/rules/{rid}", w.admin)
    assert r.code == "RULE_IN_USE" and pre in r.body["message"]
    # 规则库前缀清单：算有号（删除按钮按 rule_live 置灰），最大号为水位
    arch = ok(api.get(f"/api/rules/prefixes?q={pre}", w.admin)).body
    group = next(g for g in arch if g["prefix"] == pre)
    assert group["top_seq"] == 9 and [x["rule_live"] for x in group["rules"]] == [True]


def test_second_sn_prefix_floor(w, api, sql):
    """双 SN 的第二前缀同样按水位：接在水位之后编，删光后最大号退回不低于水位。"""
    org, pi, bill = mk(w, ("M1", 3))
    ok(w.api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    a, b = P(), P()
    ok(w.select(pi, [(bill, 1)], custom=custom(a)))
    ok(
        w.api.post(
            "/api/rules/line-select",
            m(pi_no=pi, lines=[m(bill_no=bill, seq=1)], custom=custom(b), slot=2),
            w.admin,
        )
    )
    for p, n in ((a, 40), (b, 70)):
        sql.exec(
            "INSERT INTO sn_prefix_floor(prefix, floor_seq_dec, src_db, created_by, created_at) "
            "VALUES (%s, %s, 'sn_test', 'test', UTC_TIMESTAMP())",
            p,
            n,
        )
    w.generate(pi)
    got = [
        (r["sn"], r["sn2"])
        for r in sql.all(
            "SELECT i.sn, s.sn2 FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id WHERE i.pi_no = %s "
            "ORDER BY i.seq_dec",
            pi,
        )
    ]
    assert got == [(f"{a}0041", f"{b}0071"), (f"{a}0042", f"{b}0072"), (f"{a}0043", f"{b}0073")]
    pv = ok(w.delete(pi, bills=[bill], preview=True))
    assert [(x["prefix"], x["new_last"]) for x in pv["prefix_rollback"]] == [(a, 40)]
    assert [(x["prefix"], x["new_last"]) for x in pv["prefix_rollback2"]] == [(b, 70)]
    ok(w.delete(pi, bills=[bill]))
    assert (counter(sql, a), counter(sql, b)) == (40, 70)


# ---------------------------------------------------------------------- 前缀历史用量（V2，规则库显示）

RULES_RUN = Path(__file__).resolve().parents[1] / "ops" / "go_live" / "sql" / "rules_run.sql"


def manual_3d(src: str) -> str:
    """上线迁移脚本（运维手册 4.4，ops/go_live/sql/rules_run.sql）第 3d 步的 SQL，源库换成 src、目标库换成本库。"""
    text = RULES_RUN.read_text(encoding="utf-8")
    got = re.search(r"^INSERT INTO __DST__\.sn_prefix_floor_usage\b.*?;$", text, re.S | re.M)
    assert got, "rules_run.sql 缺少第 3d 步"
    return got.group(0).replace("__SRC__", src).replace("__DST__", DB)


def carry_usage(sql, prefixes: list[str], pis: list[str]) -> None:
    """模拟 4.4：把本库这几个前缀的号当成「测试库」，按 4.4 第 3d 步的 SQL 写前缀历史用量，再把号、PI 流水从本库拿掉
    （4.4 不带号、不带 sn_pi_counter），按前缀最大号写水位。"""
    src = f"{DB}_src72"
    sql.exec(f"CREATE DATABASE IF NOT EXISTS {src}")
    pm, im = ",".join(["%s"] * len(prefixes)), ",".join(["%s"] * len(pis))
    for t, cond, args in (
        ("sn_item", f"seq_prefix IN ({pm})", prefixes),
        ("sn_item_sub", f"seq_prefix IN ({pm})", prefixes),
        ("sn_pi_counter", f"pi_no IN ({im})", pis),
    ):
        sql.exec(f"DROP TABLE IF EXISTS {src}.{t}")
        sql.exec(f"CREATE TABLE {src}.{t} LIKE {DB}.{t}")
        sql.exec(f"INSERT INTO {src}.{t} SELECT * FROM {DB}.{t} WHERE {cond}", *args)
    sql.exec(manual_3d(src))
    sql.exec(f"DELETE FROM sn_item_sub WHERE seq_prefix IN ({pm})", *prefixes)
    sql.exec(f"DELETE FROM sn_item WHERE seq_prefix IN ({pm})", *prefixes)
    sql.exec(f"DELETE FROM sn_pi_counter WHERE pi_no IN ({im})", *pis)
    sql.exec(
        "INSERT INTO sn_prefix_floor(prefix, floor_seq_dec, src_db, created_by, created_at) "
        "SELECT prefix, last_seq_dec, 'sn_test', 'test', UTC_TIMESTAMP() FROM sn_prefix_counter "
        f"WHERE prefix IN ({pm})",
        *prefixes,
    )


def usage(w, prefix: str) -> dict:
    return ok(w.api.get(f"/api/rules/prefixes/usage?prefix={prefix}", w.admin)).body


def test_carried_usage_shown_in_rule_library(w, api, sql):
    """4.4 带过来的前缀（号没带）：规则库前缀详情照常显示测试库里各 PI 占的流水、枚数、PI 最大号，规则的开始 SN /
    当前最大 SN 是测试库的号（不是「从 1 起」的示例）；正式库再出的号合并进来，carried_qty 只算测试库的。
    第二 SN 前缀同样。没有历史用量的前缀不受影响（对照：carried_qty 为 0）。"""
    org, pi, bill = mk(w, ("M1", 5))
    ok(w.api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    a, b = P(), P()
    ok(w.select(pi, [(bill, 1)], custom=custom(a)))
    ok(
        w.api.post(
            "/api/rules/line-select", m(pi_no=pi, lines=[m(bill_no=bill, seq=1)], custom=custom(b), slot=2), w.admin
        )
    )
    w.generate(pi)
    before = usage(w, a)
    carry_usage(sql, [a, b], [pi])
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE seq_prefix = %s", a) == 0
    got = usage(w, a)
    # 与带过来之前（测试库）看到的一样，只多了 carried_qty
    assert got["pis"] == [{**x, "carried_qty": 5} for x in before["pis"]]
    assert (got["pis"][0]["min_text"], got["pis"][0]["max_text"], got["pis"][0]["qty"]) == ("0001", "0005", 5)
    assert got["pis"][0]["top_seq"] == 5 and got["rule_sns"] == before["rule_sns"]
    assert got["rule_sns"][0]["start_sn"] == f"{a}0001" and not got["rule_sns"][0]["start_sample"]
    second = usage(w, b)
    assert second["role"] == 2
    assert [(x["pi_no"], x["min_seq"], x["max_seq"], x["qty"], x["carried_qty"]) for x in second["pis"]] == [
        (pi, 1, 5, 5, 5)
    ]
    assert second["rule_sns"][0]["start_sn"] == f"{b}0001" and second["rule_sns"][0]["max_sn"] == f"{b}0005"

    # 正式库同规则另一张 PI 接着出号：接在水位之后；当前最大 SN 是正式库的号，开始 SN 仍是测试库的第一枚
    rid = sql.scalar("SELECT id FROM sn_rule WHERE prefix = %s", a)
    _, p2, b2 = mk(w, ("M1", 2), org=org)
    ok(w.select(p2, [(b2, 1)], rule_id=rid))
    w.generate(p2)
    got = usage(w, a)
    rows = {x["pi_no"]: x for x in got["pis"]}
    assert (rows[pi]["qty"], rows[pi]["carried_qty"]) == (5, 5)
    assert (rows[p2]["min_seq"], rows[p2]["max_seq"], rows[p2]["qty"], rows[p2]["carried_qty"]) == (6, 7, 2, 0)
    assert (got["rule_sns"][0]["start_sn"], got["rule_sns"][0]["max_sn"]) == (f"{a}0001", f"{a}0007")

    # 3d 可重复执行（按测试库重写，不翻倍）
    src = f"{DB}_src72"
    sql.exec(manual_3d(src))
    assert sql.scalar("SELECT SUM(qty) FROM sn_prefix_floor_usage WHERE prefix IN (%s, %s)", a, b) == 10

    # 对照：正式库自己的前缀没有历史用量，与原来相同
    _, p3, b3 = mk(w, ("M1", 2))
    c = P()
    ok(w.select(p3, [(b3, 1)], custom=custom(c)))
    w.generate(p3)
    assert [(x["qty"], x["carried_qty"]) for x in usage(w, c)["pis"]] == [(2, 0)]
