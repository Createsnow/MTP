"""规则库与规则选取（F-08）、SN 生成（F-09）、生成页与分配页（F-10）。"""

from __future__ import annotations

import re

from conftest import BILLS, m, mark_bill_stat, ok, q, uid, xlsx_rows


def mk(w, *lines, pi=None, org=None, bill=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi = pi or uid("PI")
    bill = bill or uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


TIME_CODE = re.compile(r"[0-9A-F]{8}")


def _pi_rule_id(sql, pi: str) -> int:
    """本 PI 的自定义规则存入规则库后的规则（存入时分类为本 PI）。"""
    return sql.scalar("SELECT id FROM sn_rule WHERE category_scope = 'PI' AND category_value = %s", pi)


def _pi_rule_count(sql, pi: str) -> int:
    return sql.count("SELECT COUNT(*) FROM sn_rule WHERE category_scope = 'PI' AND category_value = %s", pi)


def P() -> str:
    return "P" + uid("").replace("-", "")


# ---------------------------------------------------------------- 规则库


def test_prefix_any_characters_end_to_end(w, api, sql):
    """规则不限制字符：中文、小写、符号的前缀与后缀在生成、推送 MES、按 SN 查询、导出都原样。"""
    from conftest import MES

    base = m(rule_code=uid("R"), rule_name="x", category_value=uid("PI"), base=10, seq_len=4, with_length=False)
    prefix = "光缆s." + uid("").replace("-", "")[-6:] + "/#"
    org, pi, bill = mk(w, ("M1", 3))
    w.enable_mes(org)
    rid = ok(api.post("/api/rules", {**base, "prefix": prefix, "suffix": "尾-x"}, w.admin))["rule"]["id"]
    ok(w.bind_pi(pi, rid))
    w.generate(pi)
    w.allocate(pi)
    w.push()
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{prefix}0001尾-x", f"{prefix}0002尾-x", f"{prefix}0003尾-x"]
    assert set(MES.store[org]) >= set(sns), "MES 收到的 SN 原样"
    assert [x["sn"] for x in ok(api.get("/api/sn" + q(sn=sns[0]), w.admin))["items"]] == [sns[0]]
    r = api.client.get(f"/api/export/file?pi={pi}&bill_no={bill}", headers={"Authorization": f"Bearer {w.admin}"})
    rows = xlsx_rows(r.content)
    assert rows[1][rows[0].index("完整 SN")] == sns[0]


def test_sn_layout_serial_separators_padded_length_unit(w, api, sql):
    """SN = 前缀 + 流水（补 0）+ 米数前分隔符 + 米数（补 0）+ 米数后分隔符 + 单位 + 后缀；单位取物料行的产品单位
    （金蝶单位是中文时取页面填写的不含中文的单位）。"""
    org, pi, bill = mk(w, ("M1", 2, "51.5", "1", "条"), ("M2", 1, "1200", "2", "PCS"))
    p = P()
    rid = w.rule(p, seq_len=5, suffix="Z", length_pad=5, sep_before="-", sep_after="M", with_unit=True)
    r = ok(api.get(f"/api/rules?q={p}", w.admin)).body[0]["current"]
    assert r["format"] == f"{p} + 5 位 10 进制流水 + - + 米数（补足 5 位） + M + 单位 + Z"
    assert (r["length_pad"], r["length_sep_before"], r["length_sep_after"], r["with_unit"]) == (5, "-", "M", True)
    sample = ok(
        api.post(
            "/api/rules/preview",
            m(
                prefix=p,
                base=10,
                seq_len=5,
                length_pad=5,
                sep_before="-",
                sep_after="M",
                with_unit=True,
                suffix="Z",
                length="7",
                unit="KG",
            ),
            w.admin,
        )
    )
    assert sample["samples"][0]["sn"] == f"{p}00001-00007MKGZ"
    ok(w.bind_pi(pi, rid))
    ok(api.put("/api/orders/unit", m(bill_no=bill, seq=1, value="m"), w.admin))
    pv = ok(w.preview(pi))
    assert [
        (x["material_code"], x["prefix"], x["base"], x["seq_len"], x["start_seq_text"], x["end_seq_text"], x["unit"])
        for x in pv["items"]
    ] == [("M1", p, 10, 5, "00001", "00002", "m"), ("M2", p, 10, 5, "00003", "00003", "PCS")], "确认生成弹窗的列"
    w.generate(pi)
    sns = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{p}00001-051.5MmZ", f"{p}00002-051.5MmZ", f"{p}00003-01200MPCSZ"]
    # 已分配明细与下载：产品单位按规则从 SN 截出，带流水位数
    w.allocate(pi)
    got = ok(api.get(f"/api/export/items?pi={pi}&bill_no={bill}", w.admin))["items"]
    assert [(x["unit"], x["seq_len"], x["seq_text"], x["length"]) for x in got] == [
        ("m", 5, "00001", "51.5"),
        ("m", 5, "00002", "51.5"),
        ("PCS", 5, "00003", "1200"),
    ]
    assert [
        r["length_text"] for r in sql.all("SELECT length_text FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)
    ] == [
        "51.5",
        "51.5",
        "1200",
    ], "号上记米数原值（未补 0）"
    got = ok(api.get("/api/sn" + q(pi=pi, seq_from=sns[0], seq_to=sns[-1]), w.admin))
    assert got["total"] == 3, "完整 SN 可反解出流水"


def test_unit_uses_k3_value_and_must_be_filled_only_when_empty(w, api, sql):
    """规则带单位：产品单位用金蝶原值（含中文（条、个等）也照用）；金蝶为空时须在页面填写才能生成；
    金蝶有值时也可选改（填的值不能含中文），留空或填回金蝶值即改回金蝶值；规则不带单位时为空也不挡。"""
    org, pi, bill = mk(w, ("M1", 2, "100", "1", " "), ("M2", 1, "100", "2", "条"), ("M3", 1, "100", "3", "PCS"))
    p = P()
    ok(w.bind_pi(pi, w.rule(p, with_unit=True)))
    pv = ok(w.preview(pi))
    assert not pv["generatable"]
    assert {x["seq"]: x["issues"] for x in pv["issues"]} == {1: ["UNIT_EMPTY"]}, "只有金蝶为空的须填写"
    line = next(x for x in ok(api.get(f"/api/orders/{bill}/lines", w.admin))["lines"] if x["seq"] == 2)
    assert (line["unit"], line["unit_source"], line["unit_raw"], line["unit_manual"]) == ("条", "K3", "条", None)
    assert api.put("/api/orders/unit", m(bill_no=bill, seq=1, value="米"), w.admin).code == "UNIT_FILL_CHINESE"
    assert api.put("/api/orders/unit", m(bill_no=bill, seq=1, value="x" * 65), w.admin).code == "UNIT_FILL_INVALID"
    r = ok(api.put("/api/orders/unit", m(bill_no=bill, seq=1, value=" M "), w.admin))
    assert (r["unit"], r["unit_source"], r["unit_manual"]) == ("M", "MANUAL", "M")
    r = ok(api.put("/api/orders/unit", m(bill_no=bill, seq=1, value=""), w.admin))
    assert (r["unit"], r["unit_source"]) == ("", "EMPTY"), "留空清除填写，又须填写"
    ok(api.put("/api/orders/unit", m(bill_no=bill, seq=1, value="M"), w.admin))
    r = ok(api.put("/api/orders/unit", m(bill_no=bill, seq=3, value="L"), w.admin))
    assert (r["unit"], r["unit_source"], r["unit_manual"]) == ("L", "MANUAL", "L"), "金蝶有值也可改"
    r = ok(api.put("/api/orders/unit", m(bill_no=bill, seq=3, value="PCS"), w.admin))
    assert (r["unit"], r["unit_source"], r["unit_manual"]) == ("PCS", "K3", None), "填回金蝶值即改回金蝶值"
    ok(api.put("/api/orders/unit", m(bill_no=bill, seq=3, value="L"), w.admin))
    audited = "SELECT COUNT(*) FROM sn_audit WHERE action = 'ORDER_UNIT_FILL' AND result = 'OK' AND bill_no = %s"
    assert sql.count(audited, bill) == 6
    w.generate(pi)
    sns = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert [s[len(p) :] for s in sns] == ["000001100M", "000002100M", "000003100条", "000004100L"]
    listed = ok(api.get(f"/api/sn?pi={pi}&bill_no={bill}", w.admin))["items"]
    assert sorted(x["unit"] for x in listed) == sorted(["M", "M", "条", "L"]), "SN 查询按规则从 SN 截出产品单位"
    assert api.put("/api/orders/unit", m(bill_no=bill, seq=3, value="K"), w.admin).code == "LINE_EDIT_GENERATED"

    _, pi2, _ = mk(w, ("M1", 1, "100", "1", " "))
    ok(w.bind_pi(pi2, w.rule(P())))
    assert ok(w.preview(pi2))["generatable"] is True, "规则不带单位时，单位为空不挡生成"


def test_length_uses_k3_value_and_must_be_filled_only_when_empty(w, api, sql):
    """米数用金蝶原值（含中文也照用）；金蝶为空时规则带米数须在页面填写才能生成；金蝶有值时也可选改
    （填的值不能含中文），留空或填回金蝶值即改回金蝶值；规则不带米数时为空也不挡。"""
    org, pi, bill = mk(w, ("M1", 2, "五十米"), ("M2", 1, " "), ("M3", 1, "60"))
    ok(w.bind_pi(pi, w.rule(P())))
    p = ok(w.preview(pi))
    assert not p["generatable"]
    assert {x["seq"]: x["issues"] for x in p["issues"]} == {2: ["LENGTH_EMPTY"]}, "只有金蝶为空的须填写"
    line = {x["seq"]: x for x in ok(api.get(f"/api/orders/{bill}/lines", w.admin))["lines"]}
    assert (line[1]["length"], line[1]["length_source"]) == ("五十米", "K3")
    assert (line[2]["length"], line[2]["length_source"]) == ("", "EMPTY")
    assert api.put("/api/orders/length", m(bill_no=bill, seq=2, value="五十"), w.admin).code == "LENGTH_FILL_CHINESE"
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=3, value="61"), w.admin))
    assert (r["length"], r["length_source"]) == ("61", "MANUAL"), "金蝶有值也可改"
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=3, value=" 60 "), w.admin))
    assert (r["length"], r["length_source"], r["length_manual"]) == ("60", "K3", None), "填回金蝶值即改回金蝶值"
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=2, value="50"), w.admin))
    assert (r["length"], r["length_source"]) == ("50", "MANUAL")
    w.generate(pi)
    assert [
        r["length_text"] for r in sql.all("SELECT length_text FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)
    ] == ["五十米", "五十米", "50", "60"], "金蝶米数原样写入"

    _, pi2, _ = mk(w, ("M1", 1, " "))
    ok(w.bind_pi(pi2, w.rule(P(), with_length=False)))
    assert ok(w.preview(pi2))["generatable"], "规则不带米数时米数为空不影响生成"


def test_prefix_conflicts_identical_or_one_starts_another(w, api):
    """规则库新建规则：前缀不能与已有规则相同（一个前缀一条规则）；一个是另一个的开头（如 SD 与 SD5 可能拼出相同的号）
    时不拦（2026-12-15），返回重号风险，生成时逐号查重（见 test_dup_skip）；区分大小写。"""
    stem = "AX" + uid("").replace("-", "")
    w.rule(stem)

    def new(prefix):
        return api.post(
            "/api/rules",
            m(rule_code=uid("R"), rule_name="x", category_value=uid("PI"), prefix=prefix, base=10, seq_len=5),
            w.admin,
        )

    assert new(stem).code == "RULE_PREFIX_CONFLICT"
    for p in (stem + "7", stem[:-1]):
        assert stem in [x["other"] for x in ok(new(p))["risks"]], f"{p}：一个是另一个的开头，提示重号风险"
    assert new(stem.lower()).status == 200, "前缀区分大小写"
    assert new("BX" + stem[2:]).status == 200


def test_rule_pi_optional(w, api):
    """新建规则 PI 选填（一条规则可给多张 PI 用）：不填为未分类，填了记为 PI 分类（只用于推荐）、不能按客户分类；
    修改时不传分类与 PI 则不变，传了也只能是 PI。"""
    prefix = P()
    body = m(rule_code=uid("R"), rule_name="x", prefix=prefix, base=10, seq_len=5)
    assert api.post("/api/rules", body | m(category_scope="CUSTOMER", category_value="C1"), w.admin).code == (
        "RULE_CATEGORY_INVALID"
    ), "不能按客户分类"
    assert api.post("/api/rules", body | m(category_scope="NONE"), w.admin).code == "RULE_CATEGORY_INVALID"
    r0 = ok(api.post("/api/rules", body | m(category_value="  "), w.admin))["rule"]
    assert (r0["category_scope"], r0["category_value"]) == ("NONE", ""), "PI 不填"
    pi, prefix2 = uid("PI"), P()
    r = ok(api.post("/api/rules", body | m(rule_code=uid("R"), prefix=prefix2, category_value=pi), w.admin))["rule"]
    assert (r["category_scope"], r["category_value"]) == ("PI", pi), "分类不填按 PI"
    spec = m(rule_name="x", prefix=prefix2, base=10, seq_len=5)
    ok(api.put(f"/api/rules/{r['id']}", spec, w.admin))
    rows = [x["rule"] for x in ok(api.get(f"/api/rules?q={pi}", w.admin)).body]
    assert [(x["id"], x["category_value"]) for x in rows] == [(r["id"], pi)], "不传分类与 PI 则不变"
    assert api.put(f"/api/rules/{r['id']}", spec | m(category_value=""), w.admin).code == "RULE_CATEGORY_REQUIRED"
    pi2 = uid("PI")
    assert ok(api.put(f"/api/rules/{r['id']}", spec | m(category_value=pi2), w.admin))["action"] == "RECATEGORIZED"


def test_rule_list_and_options_show_versions_pis_and_bindings(w, api):
    """规则库列表与生成页选项：各版本（新的在前）、用过的 PI、PI 绑定；本 PI 用哪一版。"""
    _, pi1, _ = mk(w, ("M1", 2))
    _, pi2, _ = mk(w, ("M1", 2))
    pi3 = uid("PI")
    rid = w.rule(P())
    ok(w.bind_pi(pi1, rid))
    w.generate(pi1)
    # 版本已归属 pi1：共用前缀（生成时才为 pi2 另出版本）
    assert ok(w.bind_pi(pi2, rid))["rule"]["plan"] == "SHARE"
    w.generate(pi2)
    listed = [x for x in ok(api.get("/api/rules", w.admin)).body if x["rule"]["id"] == rid]
    assert len(listed) == 1
    v = listed[0]
    code = v["rule"]["rule_code"]
    assert [x["version"] for x in v["versions"]] == [2, 1] and v["current"]["version"] == 1
    assert v["used"] and v["pis"] == sorted([pi1, pi2])
    assert v["bindings"] == {"pi": sorted([pi1, pi2])}
    assert [x["rule"]["id"] for x in ok(api.get(f"/api/rules?q={pi2}", w.admin)).body] == [rid], "可按归属 PI 搜索"

    def option(pi: str) -> dict:
        return next(x for x in ok(api.get(f"/api/rules/options?pi={pi}", w.admin)).body if x["rule_code"] == code)

    assert (option(pi1)["plan"], option(pi1)["used_pis"]) == ("USE", 2)
    assert option(pi2)["plan"] == "USE", "已为本 PI 另出的版本（共用前缀）"
    assert option(pi2)["version"] == 1, "页面版本号只按后缀区分"
    assert (option(pi3)["plan"], option(pi3)["other_pi"]) == ("SHARE", pi1), "别的 PI 已用：可共用前缀"


def test_used_version_format_change_keeps_prefix_unless_serial_changes(w, api, sql):
    """生成过号的规则：改前缀、进制、流水位数、字符表报 RULE_USED_FORMAT_LOCKED（一个前缀一条规则，须新建规则）；
    只改米数、单位、后缀另出一版作为当前版本，尚未归属，只影响之后新选它的 PI（已用的 PI 沿用自己的版本，流水接续）。"""
    org, pi, bill = mk(w, ("M1", 4, "100"))
    _, _, bill2 = mk(w, ("M1", 2, "200"), pi=pi, org=org)
    rid = w.rule(P(), seq_len=5)
    ok(w.bind_pi(pi, rid))
    w.generate(pi, bills=[bill])
    cur = sql.one("SELECT * FROM sn_rule_version WHERE rule_id = %s", rid)
    base = m(rule_name="x", prefix=cur["prefix"], base=10, seq_len=5)
    assert api.put(f"/api/rules/{rid}", base | m(base=16), w.admin).code == "RULE_USED_FORMAT_LOCKED"
    assert api.put(f"/api/rules/{rid}", base | m(seq_len=6), w.admin).code == "RULE_USED_FORMAT_LOCKED"
    assert api.put(f"/api/rules/{rid}", base | m(prefix=P()), w.admin).code == "RULE_USED_FORMAT_LOCKED"
    r = ok(api.put(f"/api/rules/{rid}", base | m(with_length=True, sep_before="-", suffix="Z"), w.admin))
    assert r["action"] == "NEW_VERSION" and r["rule"]["rule"]["current_version"] == 2
    v2 = r["rule"]["current"]
    assert v2["prefix"] == cur["prefix"] and v2["claimed_pi"] is None and v2["display_version"] == 2
    w.generate(pi, bills=[bill2])
    sns = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    p = cur["prefix"]
    assert sns == [f"{p}{i:05d}100" for i in range(1, 5)] + [f"{p}{i:05d}200" for i in (5, 6)], "已用的 PI 不变"
    # 当前版本还没人用：再改就地修改，不另出版本
    r = ok(api.put(f"/api/rules/{rid}", base | m(with_length=True, sep_before="-", suffix="Y"), w.admin))
    assert r["action"] == "UPDATED" and r["rule"]["rule"]["current_version"] == 2
    _, p2, b3 = mk(w, ("M1", 1, "300"), org=org)
    ok(w.bind_pi(p2, rid))
    w.generate(p2)
    assert sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s", p2) == f"{p}00007-300Y", "新选它的 PI 用新的当前版本"
    assert (
        ok(
            api.put(
                f"/api/rules/{rid}",
                {**base, "with_length": True, "sep_before": "-", "suffix": "Y", "rule_name": "y"},
                w.admin,
            )
        )["action"]
        == "RENAMED"
    )
    assert api.delete(f"/api/rules/{rid}", w.admin).code == "RULE_IN_USE"


def test_other_pi_may_change_prefix(w, sql):
    """别的 PI 用同一条规则：默认共用前缀；要换前缀即在「自定义」里改前缀
    （一个前缀一条规则，新前缀生成后存为新规则）。"""
    org, p1, b1 = mk(w, ("M1", 10))
    _, p2, b2 = mk(w, ("M1", 10), org=org)
    rid = w.rule("HX" + uid("").replace("-", "")[-4:], seq_len=6)
    ok(w.bind_pi(p1, rid))
    w.generate(p1)
    r = w.bind_pi(p2, rid)
    assert ok(r)["rule"]["plan"] == "SHARE"
    newp = "HY" + uid("").replace("-", "")[-4:]
    ok(w.select(p2, [(b2, 1)], custom=m(prefix=newp, base=10, seq_len=6, with_length=True)))
    w.generate(p2)
    assert sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s", p2).startswith(newp)
    v = sql.one("SELECT * FROM sn_rule_version WHERE prefix = %s", newp)
    assert v["claimed_pi"] == p2 and v["rule_id"] != rid
    assert TIME_CODE.fullmatch(sql.scalar("SELECT rule_code FROM sn_rule WHERE prefix = %s", newp)), "默认 8 位时间哈希"


def test_lines_with_different_rules_share_one_serial(w, sql):
    org, pi, bill = mk(w, ("M1", 100), ("M2", 50))
    ra, rb = w.rule(P()), w.rule(P())
    ok(w.select(pi, [(bill, 1)], rule_id=ra))
    ok(w.select(pi, [(bill, 2)], rule_id=rb))
    w.generate(pi)
    rows = sql.all(
        "SELECT bill_seq, MIN(seq_dec) a, MAX(seq_dec) b, COUNT(DISTINCT rule_version_id) v FROM sn_item "
        "WHERE pi_no = %s GROUP BY bill_seq ORDER BY bill_seq",
        pi,
    )
    assert [(r["a"], r["b"]) for r in rows] == [(1, 100), (101, 150)]
    assert all(r["v"] == 1 for r in rows)


def test_custom_rule_saved_only_after_success(w, sql):
    org, pi, bill = mk(w, ("9148363", 3, "10.50"))
    p = P()
    ok(w.select(pi, [(bill, 1)], custom=m(prefix=p, base=10, seq_len=6, with_length=True)))
    assert sql.count("SELECT COUNT(*) FROM sn_rule") == 0, "生成前不留规则"
    w.generate(pi)
    r = sql.one("SELECT * FROM sn_rule")
    assert TIME_CODE.fullmatch(r["rule_code"]) and r["rule_name"] == r["rule_code"], "编码默认 8 位时间哈希，名称同编码"
    assert sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec LIMIT 1", pi) == f"{p}00000110.50"
    assert sql.scalar("SELECT rule_id FROM sn_pi_rule WHERE pi_no = %s", pi) == r["id"], "PI 登记改记为存入的规则"


def test_custom_rule_one_rule_per_prefix(w, sql):
    """自定义规则存入规则库：编码默认 8 位时间哈希，名称同编码。一个前缀一条规则：同前缀、改了后缀的自定义规则
    归到这条规则下另出版本（作用于整张 PI，之后生成的号用它），不另建规则。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 3))
    pre = P()
    ok(w.select(pi, [(bill, 1)], custom=m(prefix=pre, base=10, seq_len=6, with_length=True)))
    w.generate(pi, lines=[(bill, 1)])
    ok(w.select(pi, [(bill, 2)], custom=m(prefix=pre, base=10, seq_len=6, with_length=True, suffix="B")))
    w.generate(pi, lines=[(bill, 2)])
    rows = sql.all("SELECT id, rule_code, rule_name FROM sn_rule ORDER BY rule_code")
    assert len(rows) == 1 and TIME_CODE.fullmatch(rows[0]["rule_code"]) and rows[0]["rule_name"] == rows[0]["rule_code"]
    vs = sql.all("SELECT suffix, claimed_pi FROM sn_rule_version WHERE rule_id = %s ORDER BY id", rows[0]["id"])
    assert [(v["suffix"], v["claimed_pi"]) for v in vs] == [("", pi), ("B", pi)]
    assert sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec DESC LIMIT 1", pi).endswith("B")


def test_custom_rule_code_given_or_time_hash(w, api, sql):
    """生成页填的规则编码：选规则时登记在 PI 上（生成页带出），生成成功后按它存入规则库（名称同编码）；
    与已有编码相同时不拦截，自动加 -v1、-v2；格式不符报 RULE_CODE_INVALID。"""
    code = "RC_" + uid("").replace("-", "")[-8:]
    _, pa, ba = mk(w, ("M1", 2))
    ok(w.select(pa, [(ba, 1)], custom=m(prefix=P(), base=10, seq_len=4, with_length=False, rule_code=code)))
    ctx = ok(api.get(f"/api/generate/context?pi={pa}", w.admin))
    assert ctx["rule_prefix"]["rule_code"] == code, "生成前登记在 PI 上，打开弹窗时带出"
    w.generate(pa)
    r = sql.one("SELECT rule_code, rule_name FROM sn_rule WHERE id = %s", _pi_rule_id(sql, pa))
    assert (r["rule_code"], r["rule_name"]) == (code, code)
    assert ok(api.get(f"/api/generate/context?pi={pa}", w.admin))["rule_prefix"]["rule_code"] is None
    # 别的 PI 新前缀填了同一个编码：不拦截，存入时依次自动加 -v1、-v2
    for n in (1, 2):
        _, pb, bb = mk(w, ("M1", 1))
        ok(w.select(pb, [(bb, 1)], custom=m(prefix=P(), base=10, seq_len=4, with_length=False, rule_code=code)))
        w.generate(pb)
        assert sql.scalar("SELECT rule_code FROM sn_rule WHERE id = %s", _pi_rule_id(sql, pb)) == f"{code}-v{n}"
    # 格式不符
    _, pc, bc = mk(w, ("M1", 1))
    bad = m(prefix=P(), base=10, seq_len=4, with_length=False, rule_code="规则 1")
    assert w.select(pc, [(bc, 1)], custom=bad).code == "RULE_CODE_INVALID"


def test_rule_options_start_and_max_sn(w, api):
    """生成页规则库每条列开始 SN、当前最大 SN：还没生成过号时开始 SN 为从流水 1 起的示例、最大 SN 为空；
    生成后为号池里这个前缀下流水最小、最大的号。"""
    _, pi, _ = mk(w, ("M1", 3))
    p = P()
    rid = w.rule(p, seq_len=4, with_length=False, suffix="X")

    def opt():
        return next(x for x in ok(api.get(f"/api/rules/options?pi={pi}", w.admin)).body if x["rule_id"] == rid)

    o = opt()
    assert (o["start_sn"], o["start_sample"], o["max_sn"]) == (f"{p}0001X", True, None)
    assert (o["prefix"], o["custom"]["base"], o["custom"]["suffix"]) == (p, 10, "X")
    ok(w.bind_pi(pi, rid))
    w.generate(pi)
    o = opt()
    assert (o["start_sn"], o["start_sample"], o["max_sn"]) == (f"{p}0001X", False, f"{p}0003X")


def test_prefix_usage_rule_start_and_max_sn(w, api):
    """规则库页面前缀详情：各规则的开始 SN、当前最大 SN（还没生成过号时开始 SN 为示例、最大 SN 为空）。"""
    _, pi, _ = mk(w, ("M1", 4))
    p = P()
    rid = w.rule(p, base=16, seq_len=4, with_length=False, suffix="-Q")

    def rs():
        u = ok(api.get(f"/api/rules/prefixes/usage?prefix={p}", w.admin))
        return next(x for x in u["rule_sns"] if x["rule_id"] == rid)

    assert (rs()["start_sn"], rs()["start_sample"], rs()["max_sn"]) == (f"{p}0001-Q", True, None)
    ok(w.bind_pi(pi, rid))
    w.generate(pi)
    assert (rs()["start_sn"], rs()["start_sample"], rs()["max_sn"]) == (f"{p}0001-Q", False, f"{p}0004-Q")


def test_rule_library_code_only(w, api, sql):
    """规则库页面只用编码：新建不填名称时名称同编码；修改不传名称时名称不变。"""
    code = uid("R")
    r = ok(api.post("/api/rules", m(rule_code=code, prefix=P(), base=10, seq_len=4, with_length=False), w.admin))
    rid = r["rule"]["id"]
    assert sql.scalar("SELECT rule_name FROM sn_rule WHERE id = %s", rid) == code
    cur = sql.one("SELECT prefix FROM sn_rule_version WHERE rule_id = %s", rid)
    body = m(prefix=cur["prefix"], base=10, seq_len=4, with_length=False, suffix="Z")
    assert ok(api.put(f"/api/rules/{rid}", body, w.admin))["action"] == "UPDATED"
    assert sql.scalar("SELECT rule_name FROM sn_rule WHERE id = %s", rid) == code


def test_custom_rule_shared_by_lines_generated_separately(w, sql):
    """同一 PI 选了自定义规则、分两次生成：第一次生成后 PI 登记改记为存入的规则，第二次接着用这一版。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 2))
    p = P()
    ok(w.select(pi, [(bill, 1), (bill, 2)], custom=m(prefix=p, base=10, seq_len=6, with_length=False)))
    w.generate(pi, lines=[(bill, 1)])
    rid = _pi_rule_id(sql, pi)
    row = sql.one("SELECT rule_id, custom_json FROM sn_pi_rule WHERE pi_no = %s", pi)
    assert (row["rule_id"], row["custom_json"]) == (rid, '{"fmt": [10, 6, "0123456789", false, "", ""]}'), (
        "登记记住流水格式"
    )
    w.generate(pi, lines=[(bill, 2)])
    assert _pi_rule_count(sql, pi) == 1
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{p}{i:06d}" for i in range(1, 6)]


def test_custom_prefix_taken_after_select_flagged_in_preview(w, sql):
    """两张 PI 选了同一前缀、不同位数的自定义规则（2026-12-16 起同一前缀允许不同流水格式）：一张先生成后，
    另一张照样可生成，共用前缀计数器接着编号、按自己的位数写号。"""
    _, pa, ba = mk(w, ("M1", 2))
    _, pb, bb = mk(w, ("M1", 2))
    p0 = P()
    c = m(prefix=p0, base=10, seq_len=6, with_length=False)
    ok(w.select(pa, [(ba, 1)], custom=c))
    ok(w.select(pb, [(bb, 1)], custom={**c, "seq_len": 5}))
    w.generate(pa)
    p = ok(w.preview(pb))
    assert p["generatable"] is True
    w.generate(pb)
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE seq_prefix = %s ORDER BY seq_dec", p0)]
    assert sns == [f"{p0}000001", f"{p0}000002", f"{p0}00003", f"{p0}00004"]


def test_pi_bills_share_first_bill_prefix(w, api, sql):
    """「选规则」前缀默认取 PI 第一张单据编码后 7 位：第一张单据用它生成后，第二张单据用同一前缀、同一格式沿用那一版，
    流水接续；同一 PI 换进制或位数报格式锁定，只换米数、单位、后缀可共用前缀；别的 PI 同格式可共用这个前缀，
    换进制或位数报格式锁定。"""
    stem = uid("").replace("-", "")
    org, pi, first = mk(w, ("M1", 2), bill="MOA" + stem)
    _, _, second = mk(w, ("M2", 3), pi=pi, org=org, bill="MOB" + stem)
    prefix = first[-7:]
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    assert (ctx["rule_prefix"]["prefix"], ctx["rule_prefix"]["custom"]) == (prefix, None)
    c = m(prefix=prefix, base=10, seq_len=4, with_length=False)
    ok(w.select(pi, [(first, 1)], custom=c))
    w.generate(pi, lines=[(first, 1)])
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    assert ctx["rule_prefix"]["prefix"] == prefix and ctx["rule_prefix"]["custom"]["seq_len"] == 4
    # 已出号的单据换流水位数：按单据锁定格式（2026-12-16）；没出号的单据可以换
    assert w.select(pi, [(first, 1)], custom={**c, "seq_len": 5}).code == "RULE_BILL_FORMAT_LOCKED"
    ok(w.select(pi, [(second, 1)], custom={**c, "seq_len": 5}))
    ok(w.select(pi, [(second, 1)], custom=ctx["rule_prefix"]["custom"]))
    rid = _pi_rule_id(sql, pi)
    assert sql.scalar("SELECT rule_id FROM sn_pi_rule WHERE pi_no = %s", pi) == rid
    w.generate(pi, lines=[(second, 1)])
    assert _pi_rule_count(sql, pi) == 1
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{prefix}{i:04d}" for i in range(1, 6)]
    # 别的 PI 用这个前缀：同格式、换位数都可以共用（共用计数器）
    _, other, ob = mk(w, ("M1", 1))
    ok(w.select(other, [(ob, 1)], custom={**c, "seq_len": 5}))
    ok(w.select(other, [(ob, 1)], custom=c))


def test_pi_prefix_stays_after_first_bill_changes(w, api, sql):
    """默认前缀不随 PI 的单据增减漂移：第一张单据用它出号后，这张单据离开快照（金蝶删除）、
    或有单据编号更小的单据加入本 PI，「选规则」仍默认本 PI 已用的这个前缀并带出其格式。"""
    stem = uid("").replace("-", "")
    org, pi, first = mk(w, ("M1", 2), bill="MO" + stem + "2")
    _, _, second = mk(w, ("M2", 3), pi=pi, org=org, bill="MO" + stem + "3")
    prefix = first[-7:]
    c = m(prefix=prefix, base=10, seq_len=4, with_length=False)
    ok(w.select(pi, [(first, 1)], custom=c))
    w.generate(pi, lines=[(first, 1)])
    # 单据编号更小的单据加入本 PI：MIN(bill_no) 变了，默认前缀不变
    mk(w, ("M3", 1), pi=pi, org=org, bill="MO" + stem + "1")
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    assert ctx["rule_prefix"]["prefix"] == prefix and ctx["rule_prefix"]["custom"]["seq_len"] == 4
    # 第一张单据离开快照：号仍挂在本 PI 下，默认前缀不变
    del BILLS[first]
    w.compare()
    assert not sql.count("SELECT COUNT(*) FROM sn_prd_mo WHERE bill_no = %s", first)
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    assert ctx["rule_prefix"]["prefix"] == prefix and ctx["rule_prefix"]["custom"]["seq_len"] == 4
    ok(w.select(pi, [(second, 1)], custom=ctx["rule_prefix"]["custom"]))
    w.generate(pi, lines=[(second, 1)])
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{prefix}{i:04d}" for i in range(1, 6)], "同一前缀、流水接续"


def test_pi_prefix_follows_first_bill_before_any_sn(w, api):
    """本 PI 还没有生成的号：custom 为 None（页面取点选的第一个单据编码后 7 位）；prefix 为当前第一张单据
    （单据编号最小）编码后 7 位，只在取不到点选的单据时兜底。"""
    stem = uid("").replace("-", "")
    org, pi, b = mk(w, ("M1", 2), bill="MO" + stem + "2")
    rp = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["rule_prefix"]
    assert (rp["prefix"], rp["custom"], rp["registered"]) == (b[-7:], None, False)
    _, _, a = mk(w, ("M1", 1), pi=pi, org=org, bill="MO" + stem + "1")
    rp = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["rule_prefix"]
    assert (rp["prefix"], rp["custom"]) == (a[-7:], None)


def test_pi_prefix_registered_on_select(w, api):
    """选了规则即登记在 PI 上（一个 PI 一个规则前缀）：还没生成也按登记的前缀与格式，下一张单据沿用。"""
    stem = uid("").replace("-", "")
    org, pi, a = mk(w, ("M1", 2), bill="MO" + stem + "1")
    mk(w, ("M1", 1), pi=pi, org=org, bill="MO" + stem + "2")
    ok(w.select(pi, [(a, 1)], custom=m(prefix=a[-7:], base=10, seq_len=4, with_length=False)))
    rp = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["rule_prefix"]
    assert (rp["prefix"], rp["custom"]["seq_len"], rp["registered"]) == (a[-7:], 4, True)


def test_pi_prefix_hand_typed_prefix_is_reused(w, api, sql):
    """本 PI 第一次生成用的是手填前缀（不是单据编码后 7 位）：之后各张单据都默认沿用它，流水接续。"""
    stem = uid("").replace("-", "")
    org, pi, a = mk(w, ("M1", 2), bill="MO" + stem + "1")
    _, _, b = mk(w, ("M1", 3), pi=pi, org=org, bill="MO" + stem + "2")
    hand = P()
    ok(w.select(pi, [(a, 1)], custom=m(prefix=hand, base=10, seq_len=4, with_length=False)))
    w.generate(pi, lines=[(a, 1)])
    rp = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["rule_prefix"]
    assert rp["prefix"] == hand and rp["custom"]["prefix"] == hand and rp["custom"]["seq_len"] == 4
    ok(w.select(pi, [(b, 1)], custom=rp["custom"]))
    w.generate(pi, lines=[(b, 1)])
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{hand}{i:04d}" for i in range(1, 6)]


def test_pi_prefix_kept_until_all_sns_deleted(w, api):
    """已生成的号没有全部删掉：前缀锁定、继续沿用；全部删掉后登记自动解除（2026-12-28），可以改选别的前缀。"""
    stem = uid("").replace("-", "")
    org, pi, a = mk(w, ("M1", 3), bill="MO" + stem + "1")
    hand = P()
    ok(w.select(pi, [(a, 1)], custom=m(prefix=hand, base=10, seq_len=4, with_length=False)))
    w.generate(pi, lines=[(a, 1)])
    ok(w.delete(pi, start_sn=f"{hand}0001", end_sn=f"{hand}0002", reason="t"))
    rp = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["rule_prefix"]
    assert rp["prefix"] == hand and rp["custom"] is not None, "还剩 1 个号：沿用"
    assert w.select(pi, [(a, 1)], custom=m(prefix=P(), base=10, seq_len=4, with_length=False)).code == (
        "RULE_BILL_PREFIX_LOCKED"
    ), "按单据锁定前缀（2026-11-27 按单据选规则）"
    ok(w.delete(pi, lines=[(a, 1)], reason="t"))
    rp = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["rule_prefix"]
    assert (rp["registered"], rp["custom"]) == (False, None), "号全删掉：登记自动解除"
    ok(w.select(pi, [(a, 1)], custom=m(prefix=P(), base=10, seq_len=4, with_length=False)))


def test_custom_prefix_taken_before_run_reports_conflict(w, api):
    """确认生成时再查前缀：预演后前缀被别的 PI 先用，确认时自动顺延到别的 PI 之后（shifted）；
    2026-12-16 起不同位数也共用前缀计数器，按自己的位数写号。"""
    _, pa, ba = mk(w, ("M1", 2))
    _, pb, bb = mk(w, ("M1", 2))
    _, pc, bc = mk(w, ("M1", 2))
    c = m(prefix=P(), base=10, seq_len=6, with_length=False)
    ok(w.select(pa, [(ba, 1)], custom=c))
    ok(w.select(pb, [(bb, 1)], custom={**c, "seq_len": 5}))
    ok(w.select(pc, [(bc, 1)], custom=c))
    token = ok(w.preview(pb))["token"]
    token_c = ok(w.preview(pc))["token"]
    w.generate(pa)
    j = ok(api.post("/api/generate/run", m(token=token), w.admin))
    assert (j["status"], j["shifted"], j["start_seq_dec"], j["end_seq_dec"]) == ("SUCCESS", True, 3, 4)
    j = ok(api.post("/api/generate/run", m(token=token_c), w.admin))
    assert (j["status"], j["shifted"], j["start_seq_dec"], j["end_seq_dec"]) == ("SUCCESS", True, 5, 6)


def test_custom_rule_seq_start(w, api, sql):
    """自定义规则可手动指定起始号（登记在 PI 上）：下一次生成从前缀最大号之后编号时第一个号不小于它，
    跳过的流水成为空号段；生成后起始号清掉。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 2))
    p = P()
    c = m(prefix=p, base=10, seq_len=4, with_length=False)
    ok(w.select(pi, [(bill, 1)], custom={**c, "seq_start": 101}))
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    rule1 = next(x for b in ctx["bills"] for x in b["lines"] if x["seq"] == 1)["rule"]
    assert rule1["seq_start"] == 101 and rule1["first_sn"] == f"{p}0101"
    w.generate(pi)
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert sns == [f"{p}{i:04d}" for i in range(101, 106)]
    assert _pi_rule_count(sql, pi) == 1
    rid = _pi_rule_id(sql, pi)
    row = sql.one("SELECT rule_id, custom_json, seq_start FROM sn_pi_rule WHERE pi_no = %s", pi)
    assert (row["rule_id"], row["custom_json"], row["seq_start"]) == (
        rid,
        '{"fmt": [10, 4, "0123456789", false, "", ""]}',
        None,
    )
    g = ok(api.get(f"/api/generate/gaps?pi={pi}", w.admin))
    assert (g["next_seq"], g["total"], g["segments"][0]["start_seq"], g["segments"][0]["end_seq"]) == (106, 100, 1, 100)


def test_custom_rule_seq_start_validation_and_sample(w, api):
    """起始号须为 1..规则最大流水；示例号从起始号起。"""
    org, pi, bill = mk(w, ("M1", 1))
    c = m(prefix=P(), base=10, seq_len=2, with_length=False)
    assert w.select(pi, [(bill, 1)], custom={**c, "seq_start": 100}).code == "RULE_SEQ_START_INVALID"
    assert w.select(pi, [(bill, 1)], custom={**c, "seq_start": 0}).code == "RULE_SEQ_START_INVALID"
    r = ok(api.post("/api/rules/preview", {**c, "seq_start": 7}, w.admin))
    assert [x["seq_dec"] for x in r["samples"]] == [7, 8, 9, 10, 11, 99]
    assert api.post("/api/rules/preview", {**c, "seq_start": 100}, w.admin).code == "RULE_SEQ_START_INVALID"
    r = ok(api.post("/api/rules/preview", c, w.admin))
    assert [x["seq_dec"] for x in r["samples"]] == [1, 2, 3, 4, 5, 99], "不填起始号照旧从 1 起"


def test_custom_rule_seq_start_with_range_and_used_prefix(w, api, sql):
    """手动起止号时范围内的空闲流水先用，溢出部分才按起始号；本 PI 已用过这个前缀时，同格式填了起始号沿用那条规则，
    起始号登记在 PI 上、生成一次后清掉；起始号不大于下一个号时不起作用。"""
    org, pi, bill = mk(w, ("M1", 4), ("M2", 2), ("M3", 2), ("M4", 2))
    p = P()
    c = m(prefix=p, base=10, seq_len=4, with_length=False)
    ok(w.select(pi, [(bill, 1)], custom={**c, "seq_start": 50}))
    w.generate(pi, lines=[(bill, 1)], seq=(1, 2))
    seqs = [r["seq_dec"] for r in sql.all("SELECT seq_dec FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert seqs == [1, 2, 50, 51]
    g = ok(api.get(f"/api/generate/gaps?pi={pi}", w.admin))
    assert (g["reserve_start"], g["reserved"], [(x["start_seq"], x["end_seq"]) for x in g["segments"]]) == (
        None,
        [],
        [(3, 49)],
    )
    rid = _pi_rule_id(sql, pi)
    # 已用前缀、起始号大于接续的下一个号（52）：沿用那条规则，起始号登记在 PI 上
    ok(w.select(pi, [(bill, 2)], custom={**c, "seq_start": 500}))
    row = sql.one("SELECT rule_id, seq_start FROM sn_pi_rule WHERE pi_no = %s", pi)
    assert (row["rule_id"], row["seq_start"]) == (rid, 500)
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    rule2 = next(x for b in ctx["bills"] for x in b["lines"] if x["seq"] == 2)["rule"]
    assert (rule2["plan"], rule2["rule_id"], rule2["seq_start"], rule2["first_sn"]) == ("USE", rid, 500, f"{p}0500")
    w.generate(pi, lines=[(bill, 2)])
    seqs = [r["seq_dec"] for r in sql.all("SELECT seq_dec FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert seqs == [1, 2, 50, 51, 500, 501]
    assert _pi_rule_count(sql, pi) == 1, "不另建规则"
    assert sql.scalar("SELECT seq_start FROM sn_pi_rule WHERE pi_no = %s", pi) is None, "起始号只管这一次生成"
    gaps = ok(api.get(f"/api/generate/gaps?pi={pi}", w.admin))
    assert [(g["start_seq"], g["end_seq"]) for g in gaps["segments"]] == [(3, 49), (52, 499)]
    # 起始号 10 不大于下一个号（502）：不起作用，接着最大号编
    ok(w.select(pi, [(bill, 3)], custom={**c, "seq_start": 10}))
    w.generate(pi, lines=[(bill, 3), (bill, 4)])
    seqs = [r["seq_dec"] for r in sql.all("SELECT seq_dec FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert seqs == [1, 2, 50, 51, 500, 501, 502, 503, 504, 505]


def test_used_prefix_seq_start_cleared_by_reselect(w, api, sql):
    """已用前缀登记的起始号：改选（同格式不填起始号）即清掉；起始号超过最大流水不能保存。"""
    org, pi, bill = mk(w, ("M1", 2), ("M2", 2))
    p = P()
    c = m(prefix=p, base=10, seq_len=2, with_length=False)
    ok(w.select(pi, [(bill, 1)], custom=c))
    w.generate(pi, lines=[(bill, 1)])
    assert w.select(pi, [(bill, 2)], custom={**c, "seq_start": 100}).code == "RULE_SEQ_START_INVALID"
    ok(w.select(pi, [(bill, 2)], custom={**c, "seq_start": 40}))
    assert sql.scalar("SELECT seq_start FROM sn_pi_rule WHERE pi_no = %s", pi) == 40
    ok(w.select(pi, [(bill, 2)], custom=c))
    assert sql.scalar("SELECT seq_start FROM sn_pi_rule WHERE pi_no = %s", pi) is None
    w.generate(pi, lines=[(bill, 2)])
    seqs = [r["seq_dec"] for r in sql.all("SELECT seq_dec FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    assert seqs == [1, 2, 3, 4]


def test_rules_bound_by_pi_only(w, api):
    """规则只按 PI 维度绑定：没有按客户绑定；物料行没选、PI 也没绑时须先选规则，同一客户的别的 PI 不受影响。"""
    cust = uid("CU")
    _, p1, _ = mk(w, ("M1", 2), customer=cust)
    _, p2, _ = mk(w, ("M1", 2), customer=cust)
    assert api.post("/api/rules/customer-binding", m(customer_code=cust, rule_id=1), w.admin).status in (404, 405)
    assert api.delete(f"/api/rules/customer-binding?customer={cust}", w.admin).status in (404, 405)
    assert api.post("/api/rules/customer-template", m(pi_no=p1, new_prefix=P()), w.admin).status in (404, 405)
    ok(w.bind_pi(p1, w.rule(P())))
    w.generate(p1)
    p = ok(w.preview(p2))
    assert p["generatable"] is False and p["issues"][0]["issues"] == ["NO_RULE"]
    ctx = ok(api.get(f"/api/generate/context?pi={p2}", w.admin))
    assert "customer_rule" not in ctx.body, "生成页不再提供客户绑定"
    assert ctx["pi_rule"] is None, "p2 还没有 PI 默认规则（2026-11-27 起详情带 pi_rule：本 PI 的默认规则）"
    assert all(x["rule"] is None for b in ctx["bills"] for x in b["lines"]), "p1 的 PI 绑定不影响 p2"


# ---------------------------------------------------------------- 生成


def test_start_after_own_max_ignoring_transferred_in(w, sql):
    org, pi, bill = mk(w, ("M1", 1200), ("M1", 100))
    rid = w.rule(P())
    ok(w.bind_pi(pi, rid))
    w.generate(pi, lines=[(bill, 1)])
    j = w.generate(pi, lines=[(bill, 2)])
    assert (j["start_seq_dec"], j["end_seq_dec"]) == (1201, 1300)


def test_generation_takes_whole_lines(w, api, sql):
    org, pi, bill = mk(w, ("M1", 7), ("M2", 5), ("M3", 3))
    ok(w.bind_pi(pi, w.rule(P())))
    r = api.post(
        "/api/generate/preview",
        m(pi_no=pi, scope="LINES", lines=[m(bill_no=bill, seq=2), m(bill_no=bill, seq=1)], qty=1),
        w.admin,
    )
    p = ok(r)
    assert p["qty"] == 12 and [(x["seq"], x["qty"]) for x in p["items"]] == [(2, 5), (1, 7)], (
        "不填数量，每行整行生成；同项次按点击先后"
    )
    w.generate(pi, lines=[(bill, 2), (bill, 1)])
    c = {r["seq"]: r["own_generated"] for r in sql.all("SELECT * FROM sn_line_count WHERE bill_no = %s", bill)}
    assert c == {1: 7, 2: 5}
    p = ok(w.preview(pi))
    assert p["qty"] == 3 and [(x["seq"], x["qty"]) for x in p["items"]] == [(3, 3)], "已生成满的行不再参与"


def test_preview_lists_reasons(w, api):
    org, pi, bill = mk(w, ("M1", 5, " "), ("M2", 5, "x1"), ("M3", 5, "1", ""))
    rid = w.rule(P())
    ok(w.bind_pi(pi, rid))
    p = ok(w.preview(pi))
    assert p["generatable"] is False
    got = {x["seq"]: x["issues"] for x in p["issues"]}
    assert got == {1: ["LENGTH_EMPTY"], 3: ["ATTACH_EMPTY"]}, "金蝶米数为空须填写（有值的原样用），附件项次必填"
    ok(api.put("/api/orders/attach", m(bill_no=bill, seq=3, value="9"), w.admin))
    p = ok(w.preview(pi, lines=[(bill, 3), (bill, 2)]))
    assert p["generatable"] is True, "没选中的序号 1（项次 1）不拦"
    assert [x["seq"] for x in p["lower_pending"]["items"]] == [1], "只提示更小项次没生成"
    ok(api.put("/api/orders/attach", m(bill_no=bill, seq=3, value="A9"), w.admin))
    p = ok(w.preview(pi, lines=[(bill, 3)]))
    assert p["issues"][0]["issues"] == ["ATTACH_NOT_NUMERIC"], "附件项次须为数字"
    ok(api.put("/api/orders/attach", m(bill_no=bill, seq=3, value="9"), w.admin))
    assert ok(w.preview(pi))["generatable"] is False
    r = ok(api.put("/api/orders/attach", m(bill_no=bill, seq=1, value="9"), w.admin))
    assert (r["attach_no"], r["attach_source"]) == ("9", "MANUAL"), "金蝶有附件项次也可改，页面值优先"
    r = ok(api.put("/api/orders/attach", m(bill_no=bill, seq=1, value=""), w.admin))
    assert (r["attach_no"], r["attach_source"]) == ("1", "K3"), "留空改回金蝶值"
    assert api.put("/api/orders/attach", m(bill_no=bill, seq=3, value=""), w.admin).code == "ATTACH_INVALID", (
        "金蝶为空时必填"
    )
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=2, value="7"), w.admin))
    assert (r["length"], r["length_source"]) == ("7", "MANUAL"), "金蝶有米数也可改"
    assert api.put("/api/orders/length", m(bill_no=bill, seq=1, value="x" * 65), w.admin).code == "LENGTH_FILL_INVALID"
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value=" 020.50 "), w.admin))
    assert (r["length"], r["length_source"]) == ("020.50", "MANUAL"), "米数是字符串，原样保存"
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value=""), w.admin))
    assert (r["length"], r["length_source"]) == ("", "EMPTY"), "留空清除填写，又须填写"
    assert ok(w.preview(pi))["generatable"] is False
    ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value="000"), w.admin))
    assert ok(w.preview(pi))["generatable"] is True


def test_attach_and_length_locked_once_line_has_sns(w, api, sql):
    org, pi, bill = mk(w, ("M1", 4, "", ""), ("M2", 2, "", ""))
    p = P()
    rid = w.rule(p)
    ok(w.bind_pi(pi, rid))
    for seq in (1, 2):
        ok(api.put("/api/orders/attach", m(bill_no=bill, seq=seq, value="1"), w.admin))
        ok(api.put("/api/orders/length", m(bill_no=bill, seq=seq, value="000"), w.admin))
    j = w.generate(pi, lines=[(bill, 1)])
    line = {x["seq"]: x for x in ok(api.get(f"/api/orders/{bill}/lines", w.admin))["lines"]}
    assert (line[1]["edit_lock"], line[2]["edit_lock"]) == ("GENERATED", None)
    assert api.put("/api/orders/attach", m(bill_no=bill, seq=1, value="2"), w.admin).code == "LINE_EDIT_GENERATED"
    assert api.put("/api/orders/length", m(bill_no=bill, seq=1, value="5"), w.admin).code == "LINE_EDIT_GENERATED"
    # 订单数量增加后，同一物料行接着生成新增的额度
    BILLS[bill]["TreeEntity"][0]["Qty"] = 6.0
    w.touch(bill)
    w.compare()
    w.generate(pi, lines=[(bill, 1)])
    assert [
        r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE bill_seq = 1 AND pi_no = %s ORDER BY seq_dec", pi)
    ] == [
        f"{p}000001000",
        f"{p}000002000",
        f"{p}000003000",
        f"{p}000004000",
        f"{p}000005000",
        f"{p}000006000",
    ], "同一物料行接着生成仍用锁定的米数；新增的 2 枚接在前缀最大号之后"
    # 删掉该行的号后可修改，再生成用新值；该行是前缀上仅有的号，删光后前缀最大号退回 0，再生成从 1 起
    assert j["status"] == "SUCCESS"
    ok(w.delete(pi, lines=[(bill, 1)], reason="改米数"))
    r = ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value="5"), w.admin))
    assert (r["length"], r["edit_lock"]) == ("5", None)
    # 该行是本单据仅有的号：删光后 PI 默认规则自动解除（2026-12-28），重新选规则
    ok(w.bind_pi(pi, rid))
    w.generate(pi, lines=[(bill, 1)])
    assert sql.scalar("SELECT sn FROM sn_item WHERE bill_seq = 1 AND pi_no = %s ORDER BY seq_dec LIMIT 1", pi) == (
        f"{p}0000015"
    )
    w.allocate(pi)
    line = {x["seq"]: x for x in ok(api.get(f"/api/orders/{bill}/lines", w.admin))["lines"]}
    assert line[1]["edit_lock"] == "ALLOCATED"
    assert api.put("/api/orders/length", m(bill_no=bill, seq=1, value="6"), w.admin).code == "LINE_EDIT_ALLOCATED"
    # 已分配的号也能删，删后可改
    ok(w.delete(pi, lines=[(bill, 1)]))
    assert ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value="6"), w.admin))["edit_lock"] is None


def test_revoke_config_resets_lines_without_sns(w, api, sql):
    """恢复默认值（原撤销配置）：没有号的物料行，手填的附件项次、米数和产品单位恢复为未配置（规则登记在 PI 上，不撤）；
    有号的行跳过。"""
    org, pi, bill = mk(w, ("M1", 2, "", ""), ("M2", 2, "", "", "条"), ("M3", 2, "", ""))
    ok(w.bind_pi(pi, w.rule(P())))
    ok(w.select(pi, [(bill, 2), (bill, 3)], w.rule(P())))
    for seq in (1, 2, 3):
        ok(api.put("/api/orders/attach", m(bill_no=bill, seq=seq, value="1"), w.admin))
    ok(api.put("/api/orders/length", m(bill_no=bill, seq=2, value="7"), w.admin))
    ok(api.put("/api/orders/unit", m(bill_no=bill, seq=2, value="M"), w.admin))
    ok(api.put("/api/orders/length", m(bill_no=bill, seq=3, value="8"), w.admin))
    w.generate(pi, lines=[(bill, 3)])
    lines = lambda: {x["seq"]: x for x in ok(api.get(f"/api/orders/{bill}/lines", w.admin))["lines"]}  # noqa: E731
    before = lines()
    url = "/api/generate/revoke-config"
    assert api.post(url, m(pi_no=pi, lines=[]), w.admin).code == "RULE_LINE_REQUIRED"
    assert api.post(url, m(pi_no=uid("PI"), lines=[m(bill_no=bill, seq=1)]), w.admin).code == "GEN_SCOPE_INVALID"
    r = ok(api.post(url, m(pi_no=pi, lines=[m(bill_no=bill, seq=s) for s in (1, 2, 3)]), w.admin))
    assert (r["revoked"], r["skipped"]) == (2, 1)
    after = lines()
    assert [(after[s]["attach_source"], after[s]["length_source"]) for s in (1, 2)] == [("EMPTY", "EMPTY")] * 2
    assert (after[2]["unit"], after[2]["unit_source"], after[2]["unit_manual"]) == ("条", "K3", None)
    assert sql.scalar("SELECT rule_id FROM sn_pi_rule WHERE pi_no = %s", pi) is not None, "PI 的规则登记不动"
    assert (after[3]["attach_no"], after[3]["edit_lock"]) == (before[3]["attach_no"], "GENERATED")
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    issues = {x["seq"]: x["issues"] for x in ctx["bills"][0]["lines"]}
    assert issues[1] == issues[2] == ["LENGTH_EMPTY", "ATTACH_EMPTY"], "米数、附件项次待填写"
    a = sql.one("SELECT * FROM sn_audit WHERE action = 'LINE_CONFIG_REVOKE' AND result = 'OK' AND pi_no = %s", pi)
    assert a["qty"] == 2 and a["bill_no"] == bill and f"{bill}/2:attach+length+unit" in a["detail"]
    r = ok(api.post(url, m(pi_no=pi, lines=[m(bill_no=bill, seq=1)]), w.admin))
    assert r["revoked"] == 0, "没有可撤的配置"


def test_empty_length_must_be_filled(w, api, sql):
    """金蝶米数为空：规则带米数时须填写才能生成（不再默认 000）；填 000 也原样写入。"""
    org, pi, bill = mk(w, ("M1", 1, " "))
    p = P()
    ok(w.bind_pi(pi, w.rule(p)))
    assert [x["issues"] for x in ok(w.preview(pi))["issues"]] == [["LENGTH_EMPTY"]]
    ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value="000"), w.admin))
    w.generate(pi)
    assert sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s", pi) == f"{p}000001000"


def test_length_is_written_as_string(w, sql):
    org, pi, bill = mk(w, ("M1", 1, "10.50"), ("M2", 1, "001"), ("M3", 1, "L2"))
    p = P()
    ok(w.bind_pi(pi, w.rule(p)))
    w.generate(pi)
    assert [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)] == [
        f"{p}00000110.50",
        f"{p}000002001",
        f"{p}000003L2",
    ], "米数不按数值规范化，000 / 001 / 其他原样写入"


def test_attach_order_within_bill_and_repeated_material_lines(w, sql):
    """单据内按附件项次从小到大排号（与点选先后无关）。"""
    org, pi, bill = mk(w, ("9148363", 100, "100", "2"), ("9148363", 50, "100", "3"), ("9150001", 30, "100", "1"))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi, lines=[(bill, 1), (bill, 3)])
    rows = {
        r["bill_seq"]: (r["a"], r["b"])
        for r in sql.all(
            "SELECT bill_seq, MIN(seq_dec) a, MAX(seq_dec) b FROM sn_item WHERE pi_no = %s GROUP BY bill_seq", pi
        )
    }
    assert rows == {3: (1, 30), 1: (31, 130)}, "先点序号 1 再点序号 3，序号 3 的附件项次小，先排"
    c = {r["seq"]: r for r in sql.all("SELECT * FROM sn_line_count WHERE bill_no = %s", bill)}
    assert c[1]["own_generated"] == 100 and 2 not in c


def test_whole_bill_order(w, sql):
    org, pi, bill = mk(w, ("9148363", 100), ("9148363", 50), ("9150001", 30))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    rows = {
        r["bill_seq"]: (r["a"], r["b"])
        for r in sql.all(
            "SELECT bill_seq, MIN(seq_dec) a, MAX(seq_dec) b FROM sn_item WHERE pi_no = %s GROUP BY bill_seq", pi
        )
    }
    assert rows == {1: (1, 100), 2: (101, 150), 3: (151, 180)}


def test_gen_order_bills_by_pick_then_attach_as_number_ties_by_line(w, api, sql):
    """排号顺序：不分单据按附件项次（按数字比，2 在 10 前），项次相同时勾整单按单据勾选先后、同一单据内按行号，
    点选物料行按点击先后；页面改过的项次照样参与排序。"""
    org, pi, a = mk(w, ("M1", 2, "100", "10"), ("M2", 2, "100", "2"), ("M3", 2, "100", "02"), ("M4", 2, "100", "20"))
    _, _, b = mk(w, ("M5", 1, "100", "5"), ("M6", 1, "100", "1"), pi=pi, org=org)
    ok(w.bind_pi(pi, w.rule(P())))
    p = ok(w.preview(pi, bills=[b, a]))
    assert [(x["bill_no"], x["seq"]) for x in p["items"]] == [(b, 2), (a, 2), (a, 3), (b, 1), (a, 1), (a, 4)], (
        "不分单据按项次 1、2、02、5、10、20；2 与 02 相同（同一单据）按行号"
    )
    p = ok(w.preview(pi, lines=[(a, 1), (b, 1), (a, 4), (b, 2), (a, 3), (a, 2)]))
    assert [(x["bill_no"], x["seq"]) for x in p["items"]] == [(b, 2), (a, 3), (a, 2), (b, 1), (a, 1), (a, 4)], (
        "点选：不同项次仍按附件项次 1、2、5、10、20，同项次（2 与 02）按点击先后"
    )
    ok(api.put("/api/orders/attach", m(bill_no=a, seq=1, value="1"), w.admin))
    j = w.generate(pi, bills=[a, b])
    assert j["start_seq_dec"] == 1
    rows = {
        r["bill_seq"]: (r["a"], r["b"], r["attach_no"])
        for r in sql.all(
            "SELECT bill_seq, MIN(seq_dec) a, MAX(seq_dec) b, MAX(attach_no) attach_no FROM sn_item "
            "WHERE bill_no = %s GROUP BY bill_seq",
            a,
        )
    }
    assert rows == {1: (1, 2, "1"), 2: (4, 5, "2"), 3: (6, 7, "02"), 4: (9, 10, "20")}, (
        "金蝶值改成 1 后排第一（同项次 a 先勾选排在 b-2 之前），号上写页面值"
    )
    seqs = {r["bill_seq"]: r["seq_dec"] for r in sql.all("SELECT bill_seq, seq_dec FROM sn_item WHERE bill_no = %s", b)}
    assert seqs == {2: 3, 1: 8}


def test_gen_order_attach_first_across_bills_and_orgs(w, sql):
    """同 PI 多单据（不同组织）一次生成：不分单据按附件项次接号，一个项次排完再排下一个；项次相同按单据勾选先后，
    同一单据内按行号。"""
    # 单据 A（组织 1）：行1 项次3、行2 项次1、行3 项次2；单据 B（组织 2）：行1 项次2、行2 项次4、行3 项次1
    _, pi, a = mk(w, ("M1", 10, "100", "3"), ("M2", 10, "100", "1"), ("M3", 10, "100", "2"))
    _, _, b = mk(w, ("M4", 10, "100", "2"), ("M5", 10, "100", "4"), ("M6", 10, "100", "1"), pi=pi)
    ok(w.bind_pi(pi, w.rule(P())))
    p = ok(w.preview(pi, bills=[b, a]))
    assert [(x["bill_no"], x["seq"]) for x in p["items"]] == [(b, 3), (a, 2), (b, 1), (a, 3), (a, 1), (b, 2)]
    w.generate(pi, bills=[b, a])
    rows = {
        (r["bill_no"], r["bill_seq"]): (r["a"], r["b"])
        for r in sql.all(
            "SELECT bill_no, bill_seq, MIN(seq_dec) a, MAX(seq_dec) b FROM sn_item WHERE pi_no = %s "
            "GROUP BY bill_no, bill_seq",
            pi,
        )
    }
    assert rows == {
        (b, 3): (1, 10),
        (a, 2): (11, 20),
        (b, 1): (21, 30),
        (a, 3): (31, 40),
        (a, 1): (41, 50),
        (b, 2): (51, 60),
    }, "先勾 B 再勾 A。项次 1：B-3、A-2；项次 2：B-1、A-3；再项次 3、4"


def test_gen_order_same_attach_bill_by_pick_then_line(w, sql):
    """同一项次有多张单据、每张多行：勾整单时先勾的单据把该项次的行（按行号）排完，再接下一张单据，该项次排完再排
    下一个项次。单据 A：行1 项次2、行2 项次1、行3 项次1；单据 B：行1 项次1、行2 项次2。先勾 A 再勾 B：
    A-2、A-3、B-1、A-1、B-2。"""
    _, pi, a = mk(w, ("M1", 2, "100", "2"), ("M2", 2, "100", "1"), ("M3", 2, "100", "1"))
    _, _, b = mk(w, ("M4", 2, "100", "1"), ("M5", 2, "100", "2"), pi=pi)
    ok(w.bind_pi(pi, w.rule(P())))
    want = [(a, 2), (a, 3), (b, 1), (a, 1), (b, 2)]
    assert [(x["bill_no"], x["seq"]) for x in ok(w.preview(pi, bills=[a, b]))["items"]] == want
    p = ok(w.preview(pi, lines=[(a, 1), (b, 2), (b, 1), (a, 2), (a, 3)]))
    assert [(x["bill_no"], x["seq"]) for x in p["items"]] == [(b, 1), (a, 2), (a, 3), (a, 1), (b, 2)], (
        "点选物料行：同项次严格按点击先后，不按单据分组"
    )
    p = ok(w.preview(pi, bills=[b, a]))
    assert [(x["bill_no"], x["seq"]) for x in p["items"]] == [(b, 1), (a, 2), (a, 3), (b, 2), (a, 1)], "先点 B 再点 A"
    w.generate(pi, bills=[a, b])
    rows = {
        (r["bill_no"], r["bill_seq"]): (r["a"], r["b"])
        for r in sql.all(
            "SELECT bill_no, bill_seq, MIN(seq_dec) a, MAX(seq_dec) b FROM sn_item WHERE pi_no = %s "
            "GROUP BY bill_no, bill_seq",
            pi,
        )
    }
    assert rows == {(a, 2): (1, 2), (a, 3): (3, 4), (b, 1): (5, 6), (a, 1): (7, 8), (b, 2): (9, 10)}


def test_attach_order_within_pi_across_bills(w, sql):
    """同一 PI 分几次生成：只勾 A 时不被 B 没生成的项次 1 挡（只提示），A 内按项次接号；
    之后再勾 B，接在最大号之后。"""
    _, pi, a = mk(w, ("M1", 2, "100", "2"), ("M2", 2, "100", "1"), ("M3", 2, "100", "1"))
    _, _, b = mk(w, ("M4", 2, "100", "1"), ("M5", 2, "100", "2"), pi=pi)
    ok(w.bind_pi(pi, w.rule(P())))
    p = ok(w.preview(pi, bills=[a]))
    assert p["generatable"] and [(x["bill_no"], x["seq"]) for x in p["items"]] == [(a, 2), (a, 3), (a, 1)]
    assert [(x["bill_no"], x["seq"]) for x in p["lower_pending"]["items"]] == [(b, 1)]
    w.generate(pi, bills=[a])
    w.generate(pi, bills=[b])
    rows = {
        (r["bill_no"], r["bill_seq"]): (r["a"], r["b"])
        for r in sql.all(
            "SELECT bill_no, bill_seq, MIN(seq_dec) a, MAX(seq_dec) b FROM sn_item WHERE pi_no = %s "
            "GROUP BY bill_no, bill_seq",
            pi,
        )
    }
    assert rows == {(a, 2): (1, 2), (a, 3): (3, 4), (a, 1): (5, 6), (b, 1): (7, 8), (b, 2): (9, 10)}


def test_gen_order_same_attach_and_line_by_bill_pick(w):
    """项次、行号都相同（不同单据）：按单据勾选 / 点选先后。"""
    _, pi, a = mk(w, ("M1", 1, "100", "5"))
    _, _, b = mk(w, ("M2", 1, "100", "5"), pi=pi)
    ok(w.bind_pi(pi, w.rule(P())))
    assert [x["bill_no"] for x in ok(w.preview(pi, bills=[b, a]))["items"]] == [b, a]
    assert [x["bill_no"] for x in ok(w.preview(pi, lines=[(a, 1), (b, 1)]))["items"]] == [a, b]


def test_preview_invalidated_by_other_generation(w, api):
    org, pi, bill = mk(w, ("M1", 3), ("M2", 2))
    ok(w.bind_pi(pi, w.rule(P())))
    p = ok(w.preview(pi))
    w.generate(pi, lines=[(bill, 2)])
    r = api.post("/api/generate/run", m(token=p["token"]), w.admin)
    assert r.code == "GEN_PREVIEW_CHANGED", "预演里的物料行已生成过，计划变了"


def test_preview_single_use_and_max(w, api, monkeypatch):
    org, pi, bill = mk(w, ("M1", 10), ("M2", 3))
    ok(w.bind_pi(pi, w.rule(P())))
    monkeypatch.setenv("SN_GEN_MAX_PER_RUN", "12")
    assert w.preview(pi).code == "GEN_QTY_OVER_MAX", "整行合计超过单次硬上限：少选几行"
    p = ok(w.preview(pi, lines=[(bill, 1)]))
    ok(api.post("/api/generate/run", m(token=p["token"]), w.admin))
    assert api.post("/api/generate/run", m(token=p["token"]), w.admin).code == "GEN_PREVIEW_USED"


def test_alloc_context_lists_pending_lines(w, api):
    org, pi, b1 = mk(w, ("M1", 2), ("M2", 3))
    _, _, b2 = mk(w, ("M1", 1), pi=pi, org=org)
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    w.touch(b2, status="D")
    w.compare()
    ctx = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    rows = [(x["bill_no"], x["seq"], x["qty"], x["org_code"], x["skip"]) for x in ctx["lines"]]
    assert rows == [(b1, 1, 2, org, None), (b1, 2, 3, org, None), (b2, 1, 1, None, "REVERSAL")]
    assert ctx["lines"][0]["start_sn"] <= ctx["lines"][0]["end_sn"]
    assert ctx["summary"]["pending_alloc"] == 6 and ctx["push"] == []


def test_alloc_context_line_display_fields(w, api, sql):
    """分配页待分配页签物料行：附件项次（号上的值）、订单数量与客户 P/N（金蝶快照，只显示）、十进制流水号起止；
    已不在快照的物料行订单数量为空、客户 P/N 为空串。"""
    org = w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    doc = w.doc(bill, org, "C1", pi, ("M1", 2.5, "100", "10"), ("M2", 3, "100", "2"))
    doc["TreeEntity"][0]["FPN"] = "CPN-1"
    BILLS[bill] = doc
    ok(api.post("/api/orders/sync", m(bill_no=bill), w.admin))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    ctx = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    got = [
        (x["seq"], x["attach_no"], x["order_qty"], x["customer_pn"], x["start_seq"], x["end_seq"], x["qty"])
        for x in ctx["lines"]
    ]
    # 单据内按附件项次排号：项次 2 的第 2 行先排（流水 1 ~ 3），项次 10 的第 1 行后排（4 ~ 5）；订单数量按整数部分
    assert got == [(1, "10", 2, "CPN-1", 4, 5, 2), (2, "2", 3, "", 1, 3, 3)]
    sql.exec("DELETE FROM sn_prd_mo WHERE bill_no = %s AND seq = 1", bill)
    line = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))["lines"][0]
    assert (line["seq"], line["attach_no"], line["order_qty"], line["customer_pn"]) == (1, "10", None, "")


def test_alloc_context_bill_org(w, api, sql):
    """分配页单据头显示单据所属的生产组织（bill_org_code / bill_org_name）：取金蝶快照，已离开快照的取单据台账；
    与「分到的生产组织」（org_code）分开：号转到别的组织后 org_code 变，单据所属组织不变。"""
    org, pi, bill = mk(w, ("M1", 2))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    name = sql.scalar("SELECT MAX(org_name) FROM sn_prd_mo WHERE bill_no = %s", bill)
    assert name
    line = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))["lines"][0]
    assert (line["org_code"], line["bill_org_code"], line["bill_org_name"]) == (org, org, name)
    other = w.org(uid("O")[:10])
    sql.exec("UPDATE sn_item SET status = 'TO_PUSH', factory_code = %s WHERE pi_no = %s", other, pi)
    line = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))["lines"][0]
    assert (line["org_code"], line["bill_org_code"], line["bill_org_name"]) == (other, org, name)
    # 单据离开快照：取单据台账
    sql.exec("UPDATE sn_bill_ledger SET org_name = %s WHERE bill_no = %s", "台账组织", bill)
    sql.exec("DELETE FROM sn_prd_mo WHERE bill_no = %s", bill)
    line = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))["lines"][0]
    assert (line["bill_org_code"], line["bill_org_name"]) == (org, "台账组织")


def test_background_generation_and_cancel(w, api, sql, monkeypatch):
    monkeypatch.setenv("SN_GEN_SYNC_THRESHOLD", "10")
    org, pi, bill = mk(w, ("M1", 5000))
    ok(w.bind_pi(pi, w.rule(P())))
    p = ok(w.preview(pi))
    j = ok(api.post("/api/generate/run", m(token=p["token"]), w.admin))
    batch = j["gen_batch"]
    import time

    for _ in range(100):
        prog = ok(api.get(f"/api/generate/batches/{batch}", w.admin))
        if prog["status"] != "RUNNING":
            break
        time.sleep(0.1)
    assert prog["status"] == "SUCCESS" and prog["percent"] == 100
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s", pi) == 5000
    assert api.post(f"/api/generate/batches/{batch}/cancel", {}, w.admin).code == "GEN_CANCEL_NOT_RUNNING"


def test_workbench_lists_status_and_buttons(w, api):
    org, pi, bill = mk(w, ("M1", 10))
    r = ok(api.get(f"/api/generate/pis?q={pi}", w.admin))
    assert r["items"][0]["status"] == "NEED_RULE"
    ok(w.bind_pi(pi, w.rule(P())))
    assert ok(api.get(f"/api/generate/pis?q={pi}", w.admin))["items"][0]["status"] == "TO_GENERATE"

    def tabs() -> tuple[list[str], ...]:
        pages = (
            ("generate/pis", "TO_GENERATE"),
            ("generate/pis", "GENERATED"),
            ("allocation/bills", "TO_ALLOCATE"),
            ("allocation/bills", "ALLOCATED"),
        )
        return tuple([x["pi_no"] for x in ok(api.get(f"/api/{p}?q={pi}&tab={t}", w.admin))["items"]] for p, t in pages)

    assert tabs() == ([pi], [], [], [])
    w.generate(pi)
    x = ok(api.get(f"/api/generate/pis?q={pi}", w.admin))["items"][0]
    assert (x["status"], x["pending_alloc"], x["generated_qty"]) == ("TO_ALLOCATE", 10, 10)
    ctx = ok(api.get(f"/api/generate/context?bill_no={bill}", w.admin))
    assert ctx["pi_no"] == pi and ctx["bills"][0]["lines"][0]["rule"]["format"].startswith("P")
    actx = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    assert actx["summary"]["pending_alloc"] == 10 and actx["summary"]["quota"] == 0
    assert tabs() == ([], [pi], [pi], [])
    w.allocate(pi)
    assert ok(api.get(f"/api/generate/pis?q={pi}", w.admin))["items"][0]["status"] == "DONE"
    assert tabs() == ([], [pi], [], [pi])


def test_workbench_batched_line_checks_match_single_pi(w, api, sql):
    """生成页列表一次判断多张 PI（generate.load_lines_of）：每张 PI 的状态、原因与单独列出时相同；
    冻结、失去对应按单据判断，不串到同一次判断的别的 PI。"""
    from app.modules.sn.services import generate

    cust = uid("CB")
    _, need, _ = mk(w, ("M1", 3), customer=cust)
    _, ready, _ = mk(w, ("M1", 3), ("M2", 2), customer=cust)
    ok(w.bind_pi(ready, w.rule(P())))
    _, lost, lost_bill = mk(w, ("M1", 3), customer=cust)
    ok(w.bind_pi(lost, w.rule(P())))
    _, frozen, frozen_bill = mk(w, ("M1", 3), customer=cust)
    ok(w.bind_pi(frozen, w.rule(P())))
    sql.exec(
        "INSERT INTO sn_order_alert(bill_no, alert_type, seq, status, created_at, updated_at) "
        "VALUES (%s, 'MATERIAL', 1, 'OPEN', NOW(), NOW())",
        lost_bill,
    )
    sql.exec(
        "INSERT INTO sn_bill_ledger(bill_no, pi, customer_code, org_code, org_name, pi_frozen, created_at, updated_at) "
        "SELECT bill_no, pi, customer_code, org_code, org_name, 1, NOW(), NOW() FROM sn_prd_mo WHERE bill_no = %s "
        "LIMIT 1",
        frozen_bill,
    )
    try:
        pis = (need, ready, lost, frozen)
        together = {x["pi_no"]: x for x in ok(api.get(f"/api/generate/pis?q={cust}", w.admin))["items"]}
        assert set(together) == set(pis)
        for pi in pis:
            alone = ok(api.get(f"/api/generate/pis?q={pi}", w.admin))["items"][0]
            assert (together[pi]["status"], together[pi]["reasons"]) == (alone["status"], alone["reasons"])
        assert together[need]["status"] == "NEED_RULE"
        assert together[ready]["status"] == "TO_GENERATE" and together[ready]["reasons"] == {}
        assert (together[lost]["status"], together[lost]["reasons"]) == ("CANNOT", {"MATERIAL_LOST": 1})
        assert (together[frozen]["status"], together[frozen]["reasons"]) == ("CANNOT", {"PI_FROZEN": 1})

        keys = {
            pi: [(r["bill_no"], r["seq"]) for r in sql.all("SELECT bill_no, seq FROM sn_prd_mo WHERE pi = %s", pi)]
            for pi in pis
        }

        def brief(ls):
            return [(x.bill_no, x.seq, x.quota, x.issues, x.block, None if x.res is None else x.res.plan) for x in ls]

        batched = generate.load_lines_of(keys)
        for pi in pis:
            assert brief(batched[pi]) == brief(generate._load_lines(pi, keys[pi]))
    finally:
        sql.exec("DELETE FROM sn_order_alert WHERE bill_no = %s", lost_bill)
        sql.exec("DELETE FROM sn_bill_ledger WHERE bill_no = %s", frozen_bill)


def test_workbench_server_paging(w, api):
    """生成页 PI 列表服务端分页：逐页拼起来与不分页的顺序、各列相同；total 为页签、组织筛选后的张数；
    factory_code 只列含该组织单据的 PI；汇总与不分页相同（不随页签、组织筛选变）。"""
    cust = uid("CP")
    org1, org2 = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    _, a, _ = mk(w, ("M1", 3), customer=cust, org=org1)
    _, b, _ = mk(w, ("M1", 2), customer=cust, org=org2)
    _, c, _ = mk(w, ("M1", 4), customer=cust, org=org1)
    mk(w, ("M1", 1), customer=cust, org=org2, pi=c)
    _, done, _ = mk(w, ("M1", 2), customer=cust, org=org2)
    ok(w.bind_pi(done, w.rule(P())))
    w.generate(done)

    def paged(**kv) -> list[dict]:
        return [
            ok(api.get(f"/api/generate/pis{q(q=cust, page=p, page_size=2, **kv)}", w.admin)).body for p in (1, 2, 3)
        ]

    full = ok(api.get(f"/api/generate/pis{q(q=cust)}", w.admin))
    assert {x["pi_no"] for x in full["items"]} == {a, b, c, done}
    pages = paged()
    assert [x["total"] for x in pages] == [4, 4, 4] and [x["page"] for x in pages] == [1, 2, 3]
    assert [len(x["items"]) for x in pages] == [2, 2, 0]
    assert [x for pg in pages for x in pg["items"]] == full["items"]
    assert all(pg["summary"] == full["summary"] for pg in pages)

    todo = ok(api.get(f"/api/generate/pis{q(q=cust, tab='TO_GENERATE')}", w.admin))["items"]
    pages = paged(tab="TO_GENERATE")
    assert pages[0]["total"] == 3 and [x for pg in pages for x in pg["items"]] == todo
    assert [x["pi_no"] for pg in paged(tab="GENERATED") for x in pg["items"]] == [done]

    only1 = [x["pi_no"] for x in full["items"] if org1 in x["orgs"]]
    assert set(only1) == {a, c}
    pages = paged(factory_code=org1)
    assert pages[0]["total"] == 2 and [x["pi_no"] for pg in pages for x in pg["items"]] == only1
    # 含两个组织的 PI 按组织筛选后，各列仍按全部单据算
    row_c = next(x for pg in paged(factory_code=org2) for x in pg["items"] if x["pi_no"] == c)
    assert row_c == next(x for x in full["items"] if x["pi_no"] == c) and row_c["total_qty"] == 5
    assert all(pg["summary"] == full["summary"] for pg in pages)


def test_generating_pi_listed_first_under_to_generate(w, api, sql):
    _, running_pi, _ = mk(w, ("M1", 10))
    ok(w.bind_pi(running_pi, w.rule(P())))
    w.generate(running_pi)
    _, other, _ = mk(w, ("M1", 10))
    ok(w.bind_pi(other, w.rule(P())))
    # 模拟生成中：额度已用完，仍归「待生成」页签并排在最前
    sql.exec("UPDATE sn_gen_job SET running_pi = pi_no WHERE pi_no = %s", running_pi)
    try:
        items = ok(api.get("/api/generate/pis?tab=TO_GENERATE", w.admin))["items"]
        names = [x["pi_no"] for x in items]
        assert items[0]["status"] == "GENERATING" and running_pi in names and other in names
        assert names.index(running_pi) < names.index(other)
    finally:
        sql.exec("UPDATE sn_gen_job SET running_pi = NULL WHERE pi_no = %s", running_pi)


def test_allocation_skips_reversed_bill(w, api, sql):
    org, pi, b1 = mk(w, ("M1", 2))
    _, _, b2 = mk(w, ("M1", 2), pi=pi, org=org)
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    w.touch(b2, status="D")
    w.compare()
    r = w.allocate(pi)
    assert r["qty"] == 2 and r["skipped"][0]["bill_no"] == b2 and r["skipped"][0]["reason"] == "REVERSAL"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND status = 'ALLOCATED'", b1) == 2


def test_generate_page_sorts_like_orders_page(w, api):
    """生成页 PI 列表与详情里的单据都按修改日期新的在前（与订单页同一排序）；整张 PI 生成仍按单据编号排号。"""
    org = w.org(uid("O")[:10])
    pi_old, pi_new = uid("PI"), uid("PI")
    a, b = "A" + uid("MO"), "B" + uid("MO")
    for no, pi, when in ((a, pi_new, "2026-09-02T00:00:00"), (b, pi_new, "2026-09-01T00:00:00")):
        BILLS[no] = w.doc(no, org, "C1", pi, ("M1", 1))
        BILLS[no]["ModifyDate"] = when
    c = uid("MO")
    BILLS[c] = w.doc(c, org, "C1", pi_old, ("M1", 1))
    BILLS[c]["ModifyDate"] = "2026-08-01T00:00:00"
    w.compare()
    ctx = ok(api.get(f"/api/generate/context?pi={pi_new}", w.admin))
    assert [x["bill_no"] for x in ctx["bills"]] == [a, b], "单据按修改日期新的在前"
    assert ctx["bills"][0]["modify_time"] == "2026-09-02 00:00:00"
    items = ok(api.get("/api/generate/pis?tab=TO_GENERATE", w.admin))["items"]
    order = [x["pi_no"] for x in items if x["pi_no"] in (pi_old, pi_new)]
    assert order == [pi_new, pi_old], "PI 按其单据的最新修改日期排"
    ok(w.bind_pi(pi_new, w.rule(P(), with_length=False)))
    p = ok(w.preview(pi_new, [a, b]))
    assert [x["bill_no"] for x in p["items"]] == [a, b], "排号按所给单据顺序（页面默认传单据编号从小到大）"


def test_allocation_bill_list_driven_by_sns(w, api, sql):
    """分配页左侧按单据列出（按号取）：单据移出快照仍列出；只按 PI、单据编号筛选；SN 枚数与状态（待分配 / 已分配）。"""
    org = w.org(uid("O")[:10])
    _, pi, b1 = mk(w, ("M1", 3), org=org, bill="A" + uid("MO"))
    _, _, b2 = mk(w, ("M1", 2), pi=pi, org=org, bill="A" + uid("MO"))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    BILLS.pop(b2)
    w.compare()

    def rows(tab: str = "", q: str = pi) -> dict[str, tuple]:
        r = ok(api.get(f"/api/allocation/bills?tab={tab}&q={q}", w.admin))
        return {x["bill_no"]: (x["pi_no"], x["qty"], x["state"]) for x in r["items"]}

    assert rows("TO_ALLOCATE") == {b1: (pi, 3, "PENDING"), b2: (pi, 2, "PENDING")}, "移出快照的单据有号仍列出"
    assert rows("TO_ALLOCATE", b2) == {b2: (pi, 2, "PENDING")}, "可按单据编号筛选"
    # 生成在一分钟前：分配后 b1 的处理时间更近
    sql.exec("UPDATE sn_item SET updated_at = updated_at - INTERVAL 1 MINUTE WHERE pi_no = %s", pi)
    mark_bill_stat(sql)
    w.allocate(pi, lines=[(b1, 1)])
    assert rows("TO_ALLOCATE") == {b2: (pi, 2, "PENDING")}
    assert rows("ALLOCATED") == {b1: (pi, 3, "ALLOCATED")}, "未对接 MES：分配即已分配"
    r = ok(api.get(f"/api/allocation/bills?q={pi}&page_size=1", w.admin))
    assert (r["total"], [x["bill_no"] for x in r["items"]]) == (2, [b1]), "分页；处理时间近的在前"
    ctx = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    got = {(x["bill_no"], x["qty"], x["pending_alloc"], x["bill_state"]) for x in ctx["lines"]}
    assert got == {(b1, 3, 0, "ALLOCATED"), (b2, 2, 2, "PENDING")}, "详情列出本 PI 全部单据的物料行与状态"
    assert ctx["summary"]["allocated_qty"] == 3, "已分配按单据：只数已分配单据的号"


def test_generate_context_bill_alloc_state(w, api):
    """生成详情各单据带分配状态（与分配页左侧同一口径）：还没有号为 None；待分配；
    号都已分配但还在推送 = 待处理；号都已分配且推送完成 = 已分配（页面在「可生成」页签置灰、不可勾选）。"""
    org = w.org(uid("O")[:10])
    _, pi, b1 = mk(w, ("M1", 3), ("M2", 2), org=org)
    _, _, b2 = mk(w, ("M1", 2), pi=pi, org=org)
    _, _, b3 = mk(w, ("M1", 1), pi=pi, org=org)
    mes = w.org(uid("O")[:10])
    w.enable_mes(mes)
    _, _, b4 = mk(w, ("M1", 2), pi=pi, org=mes)
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi, lines=[(b1, 1), (b2, 1), (b4, 1)])

    def states() -> dict[str, tuple]:
        ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
        return {b["bill_no"]: (b["alloc_state"], b["pending_alloc"], b["quota"]) for b in ctx["bills"]}

    assert states() == {
        b1: ("PENDING", 3, 2),
        b2: ("PENDING", 2, 0),
        b3: (None, 0, 1),
        b4: ("PENDING", 2, 0),
    }
    w.allocate(pi, bills=[b1, b4])
    got = states()
    assert got[b1] == ("ALLOCATED", 0, 2), "号都已分配（未对接 MES 分配即完成），还有额度的行仍列在可生成"
    assert got[b4] == ("PROCESSING", 0, 0), "推送未完成的单据为待处理，不算已分配"
    assert got[b2] == ("PENDING", 2, 0) and got[b3] == (None, 0, 1)
    w.push()
    assert states()[b4] == ("ALLOCATED", 0, 0), "推送完成后为已分配"


def test_generate_context_line_start_end_sn(w, api, sql):
    """生成详情各物料行带开始 / 结束 SN 号（该行现有号中最小、最大的完整 SN，与分配页同一口径）；还没有号为 None；
    删号后随现有号变化。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 2), ("M3", 1))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi, lines=[(bill, 1), (bill, 2)])

    def got() -> dict[int, tuple]:
        ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
        (b,) = [x for x in ctx["bills"] if x["bill_no"] == bill]
        return {x["seq"]: (x["start_sn"], x["end_sn"]) for x in b["lines"]}

    def sns(seq: int) -> list[str]:
        return sorted(
            r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE bill_no = %s AND bill_seq = %s", bill, seq)
        )

    s1, s2 = sns(1), sns(2)
    assert len(s1) == 3 and len(s2) == 2
    assert got() == {1: (s1[0], s1[-1]), 2: (s2[0], s2[-1]), 3: (None, None)}
    ok(w.delete(pi, start_sn=s1[-1], end_sn=s1[-1], reason="t"))
    assert got()[1] == (s1[0], s1[-2]), "删掉最大的号后结束 SN 号随之变化"


def test_interrupted_job_recovered_only_after_owner_exits(w, sql):
    """多实例：执行生成的实例退出后（PI 操作锁随连接释放）定期回收把 RUNNING 任务标为中断并释放 PI；
    锁还被持有（仍在执行）时不动它。"""
    from app.modules.sn.services import generate
    from app.platform import locks

    org, pi, bill = mk(w, ("M1", 3))
    ok(w.bind_pi(pi, w.rule(P())))
    batch = w.generate(pi)["gen_batch"]

    def state() -> dict:
        return sql.one("SELECT status, error_code, running_pi FROM sn_gen_job WHERE gen_batch = %s", batch)

    owner = locks.pi_lock(pi)
    try:
        sql.exec(
            "UPDATE sn_gen_job SET status = 'RUNNING', running_pi = pi_no, error_code = NULL WHERE gen_batch = %s",
            batch,
        )
        generate.recover_interrupted()
        assert state() == {"status": "RUNNING", "error_code": None, "running_pi": pi}, "仍在执行：不回收"
    finally:
        owner.release()
    generate.recover_interrupted()
    assert state() == {"status": "FAILED", "error_code": "INTERRUPTED", "running_pi": None}
