"""前缀互为开头时改为逐号查重（2026-12-15）：
- 选规则、规则库保存不拦，只提示重号风险（risks / dup_risk；号长对不上时不提示，号长固定时给出可能重号的范围）；
- 预演逐号查重：与全公司 SN 登记相同的号（双 SN 第一、第二 SN 一起）跳过、往后补足，列出重号（按号段合并）；
- 确认生成须带 skip_dups；生成时排队后按最新数据再查，预演之后才出现的重号报预演已失效；
- 预演时确认跳过的号即使现在不重了也照样跳过；跳过的流水成为空号段，对方删号后可以手动选用；
- 规则带附件项次、后连接符为空时同一前缀下的撞号同样查出；识别码前缀层 2026-12-16 起同样不拦、逐号查重；
  双 SN 第一与第二前缀之间仍拦。"""

from __future__ import annotations

from conftest import m, ok, uid, xlsx_rows

from app.core import encoding as codec
from app.modules.sn.services import generate, rules


def P() -> str:
    return "D" + uid("").replace("-", "")


def mk(w, *lines, org=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False) | kv


def sns(sql, pi: str) -> list[str]:
    return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE seq_pi_no = %s ORDER BY seq_dec", pi)]


def run(w, p: dict, skip: bool | None = None):
    body = m(token=p["token"]) | ({} if skip is None else m(skip_dups=skip))
    return w.api.post("/api/generate/run", body, w.admin)


def setup_long(w, sql, org, pre, n=3):
    """PI-A 用长前缀 pre + 1（4 位流水）出 n 个号：pre10001…"""
    _, a, ba = mk(w, ("M1", n), org=org)
    ok(w.select(a, [(ba, 1)], custom=custom(pre + "1", seq_grow=False)))
    w.generate(a)
    assert sns(sql, a) == [f"{pre}1{i:04d}" for i in range(1, n + 1)]
    return a, ba


# ---------------------------------------------------------------- 纯函数


def test_taker_skips_avoided_seqs():
    t = generate._Taker([], 1, [(3, 4), (7, 7)])
    assert t.take(3) == [[1, 2], [5, 5]] and t.jumped == [[3, 4]]
    assert t.take(3) == [[6, 6], [8, 9]] and t.jumped == [[7, 7]]
    # 空闲段里的跳过流水也去掉，且保持空闲段原来的先后
    t = generate._Taker([(10, 12), (1, 2)], 20, [(11, 11), (2, 2)])
    assert t.take(4) == [[10, 10], [12, 12], [1, 1], [20, 20]]
    # jumped：这一次切号越过的跳过流水（按越过的先后；第二 SN 跟随时按行列出跳过的号用）
    assert t.jumped == [[11, 11], [2, 2]]


def test_taker_jumped_by_line():
    """越过的跳过流水记在第一个用到它后面的号的那一次切号上；起始号跳过的流水不算。"""
    t = generate._Taker([(1, 10), (20, 25)], 100, [(3, 4), (9, 21), (101, 102)])
    assert t.take(3) == [[1, 2], [5, 5]] and t.jumped == [[3, 4]]
    assert t.take(4) == [[6, 8], [22, 22]] and t.jumped == [[9, 10], [20, 21]]
    assert t.take(5) == [[23, 25], [100, 100], [103, 103]] and t.jumped == [[101, 102]]
    t = generate._Taker([], 1, [(5, 6)])
    assert t.take(2, floor=10) == [[10, 11]] and t.jumped == []
    t = generate._Taker([], 1, [(10, 12)])
    assert t.take(2, floor=10) == [[13, 14]] and t.jumped == [[10, 12]]


def test_pair_range_length_check():
    s5 = codec.Spec("X", "", 10, 5, "0123456789", with_length=False)
    s4 = codec.Spec("X1", "", 10, 4, "0123456789", with_length=False)
    s3 = codec.Spec("X1", "", 10, 3, "0123456789", with_length=False)
    assert rules._pair_range(s5, False, s4, False) == {"prefix": "X", "start": 10000, "end": 19999}
    assert rules._pair_range(s5, False, s3, False) is False, "号长对不上：编不出相同的号"
    assert rules._pair_range(s5, True, s4, False) is None, "自动突破：号长不固定"
    assert rules._pair_range(s5.__class__("X", "", 10, 5, "0123456789", with_length=True), False, s4, False) is None


def test_find_dups_inside_batch_and_pairs():
    """本批内部相同的号也是重号（双 SN 第一、第二 SN 一起跳过，按本批先后保留前面的）。"""
    sp = codec.Spec("Q", "", 10, 1, "0123456789", with_length=False)
    it1, it2 = {"bill_no": "B", "seq": 1}, {"bill_no": "B", "seq": 2}
    src = [(it1, (sp, [[1, 3]], False, None, None, None), None), (it2, (sp, [[2, 2]], False, None, None, None), None)]
    cache = {f"Q{i}": None for i in range(1, 4)}
    got = generate._find_dups("PI", src, cache, False)
    assert [(d["sn"], d["hit_origin"], d["hit_line"]) for d in got] == [("Q2", "BATCH", "B/1")]
    cache["Q1"] = {"pi": "OTHER", "origin": "GEN", "slot": 2}
    got = generate._find_dups("PI", src[:1], cache, False)
    assert [(d["sn"], d["hit_pi"], d["hit_slot"]) for d in got] == [("Q1", "OTHER", 2)]


# ---------------------------------------------------------------- 规则层：不拦，提示风险


def test_rule_level_not_blocked_with_risk(w, api, sql):
    org = w.org(uid("O")[:10])
    pre = P()
    a, _ = setup_long(w, sql, org, pre)
    _, b, bb = mk(w, ("M1", 1), org=org)
    r = ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    risk = r["risks"]
    assert [x["other"] for x in risk] == [pre + "1"] and risk[0]["pis"] == [a] and risk[0]["generated"] is True
    assert risk[0]["range"] == {"prefix": pre, "start": 10000, "end": 19999}
    # 号长对不上：不提示
    assert ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=6, seq_grow=False)))["risks"] == []
    # 号长不固定（带米数）：提示，给不出范围
    risk = ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=5, with_length=True)))["risks"]
    assert risk and risk[0]["range"] is None
    # 编辑时的示例号即时提示
    pv = ok(api.post("/api/rules/preview", custom(pre, seq_len=5, seq_grow=False, pi_no=b), w.admin))
    assert [x["other"] for x in pv["risks"]] == [pre + "1"]
    # 规则库新建：不拦，返回风险；前缀卡片标出
    r = ok(
        api.post(
            "/api/rules",
            m(rule_code=uid("R"), rule_name="x", category_value=uid("PI"), prefix=pre + "12", base=10, seq_len=3),
            w.admin,
        )
    )
    assert pre + "1" in [x["other"] for x in r["risks"]]
    cards = {g["prefix"]: g for g in ok(api.get(f"/api/rules/prefixes?q={pre}", w.admin)).body}
    assert pre + "12" in cards[pre + "1"]["dup_risk"]


def test_inc_head_plain_not_blocked_dups_checked(w, api, sql):
    """识别码前缀层与普通前缀互为开头 2026-12-16 起不拦：提示风险，生成时逐号查重、确认后跳过。"""
    org = w.org(uid("O")[:10])
    head = P()
    _, p1, b1 = mk(w, ("M1", 2), org=org)
    _, p2, b2 = mk(w, ("M1", 3), org=org)
    ok(w.select(p1, [(b1, 1)], custom=custom(head, inc_start=0, inc_end=3, inc_tail="")))
    w.generate(p1)
    assert sns(sql, p1) == [f"{head}00001", f"{head}00002"]
    r = ok(w.select(p2, [(b2, 1)], custom=custom(head, seq_len=5, seq_grow=False)))
    assert [x["other"] for x in r["risks"]] == [head + "0"]
    p = ok(w.preview(p2))
    assert p["dup"]["qty"] == 2 and p["dup"]["segments"][0]["hit_pi"] == p1
    assert run(w, p).code == "GEN_DUP_CONFIRM_REQUIRED"
    assert ok(run(w, p, True))["status"] == "SUCCESS"
    assert sns(sql, p2) == [f"{head}0000{i}" for i in (3, 4, 5)]


def test_dup_summary_percent_never_over_100():
    """重号占比 = 跳过数 / (本批数量 + 跳过数)：跳过的比生成的多时不超过 100%；超过 SN_DUP_WARN_PERCENT（默认 50）
    才提示建议更换前缀，正好 50% 不提示。"""

    def found(n):
        return [
            dict(bill_no="B", line_seq=1, slot=1, seq=i, sn=f"X{i}", hit_pi="P", hit_origin="GEN", hit_slot=1)
            for i in range(1, n + 1)
        ]

    d = generate._dup_summary(found(8), 3)
    assert (d["qty"], d["percent"], d["warn"], d["segment_total"]) == (8, 72.7, True, 1)
    d = generate._dup_summary(found(5), 5)
    assert (d["percent"], d["warn"]) == (50.0, False)
    d = generate._dup_summary([], 5)
    assert (d["qty"], d["percent"], d["warn"]) == (0, 0, False)


# ---------------------------------------------------------------- 生成：跳号、确认、补足


def test_contiguous_dups_skipped_after_confirm(w, api, sql):
    org = w.org(uid("O")[:10])
    pre = P()
    a, _ = setup_long(w, sql, org, pre)
    _, b, bb = mk(w, ("M1", 5), org=org)
    ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    p = ok(w.preview(b, seq=(10000, 10004)))
    d = p["dup"]
    # 占比按本次排到的号算：3 / (5 + 3)
    assert d["qty"] == 3 and d["segment_total"] == 1 and d["percent"] == 37.5 and d["warn"] is False
    g = d["segments"][0]
    assert (g["start_sn"], g["end_sn"], g["qty"], g["hit_pi"], g["hit_origin"]) == (
        f"{pre}10001",
        f"{pre}10003",
        3,
        a,
        "GEN",
    )
    assert p["qty"] == 5 and p["items"][0]["segs"] == [[10000, 10000], [10004, 10007]], "跳过重号、往后补足"
    # 导出重号明细
    x = api.get(f"/api/generate/dups-export?token={p['token']}", w.admin)
    assert x.status == 200
    rows = xlsx_rows(x.raw)
    assert [r[0] for r in rows[1:]] == [f"{pre}1000{i}" for i in (1, 2, 3)] and rows[1][5] == a
    # 不带确认不能生成
    assert run(w, p).code == "GEN_DUP_CONFIRM_REQUIRED"
    job = ok(run(w, p, True))
    assert job["status"] == "SUCCESS"
    assert sns(sql, b) == [f"{pre}{q}" for q in (10000, 10004, 10005, 10006, 10007)]
    # 生成详情、操作痕迹记下跳过的号
    jobs = ok(api.get(f"/api/generate/jobs?pi={b}", w.admin)).body
    assert jobs[0]["dup"]["qty"] == 3
    info = sql.scalar("SELECT detail FROM sn_audit WHERE pi_no = %s AND action = 'SN_GENERATE' ORDER BY id DESC", b)
    assert "dup_skipped=3" in info and f"{pre}10001~{pre}10003" in info
    # 跳过的流水成为空号段：再选用时照样查重并跳过
    _, c, bc = mk(w, ("M1", 2), org=org)
    ok(w.select(c, [(bc, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    p = ok(w.preview(c, seq=(10001, 10003)))
    assert p["dup"]["qty"] == 3 and p["items"][0]["segs"] == [[10008, 10009]]


def test_released_after_other_side_deleted(w, api, sql):
    """对方删号后，原来跳过的流水可以手动选用；但预演时已确认跳过的号照样跳过。"""
    org = w.org(uid("O")[:10])
    pre = P()
    a, ba = setup_long(w, sql, org, pre, n=2)
    _, b, bb = mk(w, ("M1", 2), org=org)
    ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    p = ok(w.preview(b, seq=(10001, 10002)))
    assert p["dup"]["qty"] == 2
    ok(w.delete(a, bills=[ba]))
    # 预演后对方删了号：仍按确认过的清单跳过
    ok(run(w, p, True))
    assert sns(sql, b) == [f"{pre}{q}" for q in (10003, 10004)]
    # 之后再选用：不再重号，正常使用
    _, c, bc = mk(w, ("M1", 2), org=org)
    ok(w.select(c, [(bc, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    p = ok(w.preview(c, seq=(10001, 10002)))
    assert p["dup"]["qty"] == 0
    ok(run(w, p))
    assert sns(sql, c) == [f"{pre}10001", f"{pre}10002"]


def test_new_dup_after_preview_requires_new_preview(w, api, sql):
    """先生成的先用：预演时还没有重号，确认前对方先生成了相同的号 → 预演已失效，重新预演即列出。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, a, ba = mk(w, ("M1", 2), org=org)
    ok(w.select(a, [(ba, 1)], custom=custom(pre + "1")))
    _, b, bb = mk(w, ("M1", 2), org=org)
    ok(w.select(b, [(bb, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    p = ok(w.preview(b, seq=(10001, 10002)))
    assert p["dup"]["qty"] == 0
    w.generate(a)
    assert run(w, p).code == "GEN_PREVIEW_CHANGED"
    p = ok(w.preview(b, seq=(10001, 10002)))
    assert p["dup"]["qty"] == 2
    ok(run(w, p, True))
    assert sns(sql, b) == [f"{pre}10003", f"{pre}10004"]


def test_dual_skips_first_and_second_together(w, api, sql):
    """双 SN：第二 SN 重号时这一件的第一、第二 SN 一起跳过（第二 SN 独立编号）。"""
    org = w.org(uid("O")[:10])
    pre = P()
    setup_long(w, sql, org, pre, n=2)
    _, d, bd = mk(w, ("M1", 3), org=org)
    ok(api.post("/api/generate/dual", m(pi_no=d, dual=True), w.admin))
    first = P()
    ok(w.select(d, [(bd, 1)], custom=custom(first)))
    ok(
        api.post(
            "/api/rules/line-select",
            m(
                pi_no=d,
                lines=[m(bill_no=bd, seq=1)],
                custom=custom(pre, seq_len=5, seq_grow=False, seq_start=10001),
                slot=2,
            ),
            w.admin,
        )
    )
    p = ok(w.preview(d, seq2=m(seq2_mode="MAX")))
    assert p["dup"]["qty"] == 2 and p["dup"]["segments"][0]["slot"] == 2
    ok(run(w, p, True))
    got = [
        (r["sn"], r["sn2"])
        for r in sql.all(
            "SELECT i.sn, s.sn2 FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id WHERE i.pi_no = %s "
            "ORDER BY i.seq_dec",
            d,
        )
    ]
    assert got == [(f"{first}0003", f"{pre}10003"), (f"{first}0004", f"{pre}10004"), (f"{first}0005", f"{pre}10005")]


def test_attach_without_tail_dups_found(w, api, sql):
    """同一前缀带附件项次、后连接符为空：项次 12 + 流水 1 与项次 1 + 流水 21 相同，查出并跳过。"""
    org = w.org(uid("O")[:10])
    pre = P()
    rule = custom(pre, seq_len=1, with_attach=True, attach_head="-", attach_tail="")
    _, a, ba = mk(w, ("M1", 3, "100", "12"), org=org)
    ok(w.select(a, [(ba, 1)], custom=rule))
    w.generate(a)
    assert sns(sql, a) == [f"{pre}-121", f"{pre}-122", f"{pre}-123"]
    _, b, bb = mk(w, ("M1", 25, "100", "1"), org=org)
    ok(w.select(b, [(bb, 1)], custom=rule))
    p = ok(w.preview(b))
    assert p["dup"]["qty"] == 3 and p["dup"]["segments"][0]["start_sn"] == f"{pre}-121"
    ok(run(w, p, True))
    got = sns(sql, b)
    assert len(got) == 25 and not {f"{pre}-121", f"{pre}-122", f"{pre}-123"} & set(got)


def test_no_check_without_overlap(w, api, sql):
    """没有互为开头的前缀、附件项次拼得开：不查重，预演里重号为 0。"""
    org = w.org(uid("O")[:10])
    _, a, ba = mk(w, ("M1", 2), org=org)
    ok(w.select(a, [(ba, 1)], custom=custom(P())))
    p = ok(w.preview(a))
    assert p["dup"]["qty"] == 0 and p["skip"] == {"first": [], "second": []}
    ok(run(w, p))


def test_rule_update_in_place_not_risky_with_itself(w, api, sql):
    """规则库就地改前缀（没生成过号）：旧前缀是本规则自己的，不算重号风险；与别的规则互为开头照常提示。"""
    pre = P()
    rid = w.rule(pre, seq_len=5, with_length=False)
    body = {"rule_name": "x", "prefix": pre + "1", "base": 10, "seq_len": 4, "with_length": False}
    r = ok(api.put(f"/api/rules/{rid}", body, w.admin))
    assert r["action"] == "UPDATED" and r["risks"] == []
    w.rule(pre, seq_len=5, with_length=False)
    body = {"rule_name": "x", "prefix": pre + "12", "base": 10, "seq_len": 3, "with_length": False}
    assert pre in [x["other"] for x in ok(api.put(f"/api/rules/{rid}", body, w.admin))["risks"]]


def test_range_sn_ambiguous_between_overlapping_prefixes(w, api, sql):
    """同一 PI 用了互为开头的两个前缀：起止号不在号池里、按两个前缀都能反解时报 QUERY_RANGE_AMBIGUOUS（范围无效）；
    号池里有的号按号池精确取，照常。"""
    org = w.org(uid("O")[:10])
    pre = P()
    _, pi, a = mk(w, ("M1", 2), org=org)
    b = uid("MO")
    w.order(b, org, "C1", pi, ("M1", 2))
    ok(w.select(pi, [(a, 1)], custom=custom(pre, seq_len=5, seq_grow=False)))
    ok(w.select(pi, [(b, 1)], custom=custom(pre + "1", seq_grow=False)))
    w.generate(pi, bills=[a])
    w.generate(pi, bills=[b])
    r = api.get(f"/api/sn?pi={pi}&seq_from={pre}19998&seq_to={pre}19999", w.admin)
    assert r.code == "QUERY_RANGE_AMBIGUOUS", r.body
    assert r.body["params"]["prefixes"] in (f"{pre}、{pre}1", f"{pre}1、{pre}")
    q = ok(api.get(f"/api/sn?pi={pi}&seq_from={pre}10001&seq_to={pre}10002", w.admin))
    assert sorted(x["sn"] for x in q["items"]) == [f"{pre}10001", f"{pre}10002"]
    # 只给流水号照旧：本 PI 各前缀这段流水的号都算
    q = ok(api.get(f"/api/sn?pi={pi}&seq_from=1&seq_to=1", w.admin))
    assert sorted(x["sn"] for x in q["items"]) == [f"{pre}00001", f"{pre}10001"]
