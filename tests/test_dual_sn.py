"""双 SN（2026-11-20）：PI 级开关；开启的 PI 每件同时生成第一 SN 与第二 SN（sn_item_sub），第二 SN 的规则另登记
（sn_pi_rule2，配置方式与第一 SN 相同），前缀用途分开（sn_prefix_role）；第二 SN 随号分配、交付（MES 明细 sn2）、
转移、删除；有号时开关锁定。"""

from __future__ import annotations

from conftest import m, ok, uid


def P() -> str:
    return "D" + uid("").replace("-", "")


def mk(w, *lines, org=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False) | kv


def set_dual(w, pi: str, on: bool = True):
    return w.api.post("/api/generate/dual", m(pi_no=pi, dual=on), w.admin)


def select2(w, pi: str, lines, rule_id=None, custom=None):
    return w.api.post(
        "/api/rules/line-select",
        m(pi_no=pi, lines=[m(bill_no=b, seq=s) for b, s in lines], rule_id=rule_id, custom=custom, slot=2),
        w.admin,
    )


def pairs(sql, pi: str) -> list[tuple[str, str | None]]:
    return [
        (r["sn"], r["sn2"])
        for r in sql.all(
            "SELECT i.sn, s.sn2 FROM sn_item i LEFT JOIN sn_item_sub s ON s.item_id = i.id "
            "WHERE i.pi_no = %s ORDER BY i.bill_seq, i.seq_dec",
            pi,
        )
    ]


def dual_pi(w, *lines, first=None, second=None, org=None):
    """建一张双 SN 的 PI：开关、两个自定义规则。"""
    org, pi, bill = mk(w, *lines, org=org)
    ok(set_dual(w, pi))
    a, b = first or P(), second or P()
    ok(w.select(pi, [(bill, 1)], custom=custom(a)))
    ok(select2(w, pi, [(bill, 1)], custom=custom(b)))
    return org, pi, bill, a, b


def test_generate_pairs_first_and_second(w, api, sql):
    """数量 N 件生成 N 个第一 SN + N 个第二 SN，同一物料行内第 i 个对第 i 个；第二前缀登记为第二 SN 用。"""
    org, pi, bill, a, b = dual_pi(w, ("M1", 2, "100", "1"), ("M2", 3, "100", "2"))
    p = ok(w.preview(pi))
    assert p["generatable"], p
    assert p["qty"] == 5 and p["dual"] is True
    assert [x["sub"]["start_sn"] for x in p["items"]] == [f"{b}0001", f"{b}0003"]
    w.generate(pi)
    assert pairs(sql, pi) == [
        (f"{a}0001", f"{b}0001"),
        (f"{a}0002", f"{b}0002"),
        (f"{a}0003", f"{b}0003"),
        (f"{a}0004", f"{b}0004"),
        (f"{a}0005", f"{b}0005"),
    ]
    assert sql.scalar("SELECT role FROM sn_prefix_role WHERE prefix = %s", b) == 2
    assert sql.scalar("SELECT prefix FROM sn_prefix_role WHERE prefix = %s", a) is None
    assert sql.scalar("SELECT last_seq_dec FROM sn_prefix_counter WHERE prefix = %s", b) == 5
    # 计数按件
    assert sql.scalar("SELECT own_generated FROM sn_line_count WHERE bill_no = %s AND seq = 2", bill) == 3
    # 第二 SN 的规则生成后存入规则库，登记改记为规则
    rid2 = sql.scalar("SELECT rule_id FROM sn_pi_rule2 WHERE pi_no = %s", pi)
    assert rid2 and sql.scalar("SELECT prefix FROM sn_rule WHERE id = %s", rid2) == b


def test_single_pi_unchanged(w, api, sql):
    """没开双 SN 的 PI 与原来相同：不写第二 SN，计划里 sub 为 None。"""
    org, pi, bill = mk(w, ("M1", 2))
    ok(w.select(pi, [(bill, 1)], custom=custom(P())))
    p = ok(w.preview(pi))
    assert "dual" not in p.body and p["items"][0]["sub"] is None
    w.generate(pi)
    assert sql.count("SELECT COUNT(*) FROM sn_item_sub") == 0


def test_second_rule_required_and_dual_required(w, api, sql):
    """开了双 SN 没选第二规则：物料行 NO_RULE2、不能生成；没开双 SN 不能选第二 SN 规则。"""
    org, pi, bill = mk(w, ("M1", 2))
    ok(w.select(pi, [(bill, 1)], custom=custom(P())))
    assert select2(w, pi, [(bill, 1)], custom=custom(P())).code == "DUAL_NOT_ENABLED"
    ok(set_dual(w, pi))
    p = ok(w.preview(pi))
    assert not p["generatable"] and "NO_RULE2" in p["issues"][0]["issues"]
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    assert ctx["dual"]["dual"] is True and ctx["rule2"]["rule_prefix"]["prefix"] == "", "第二 SN 没有默认前缀"


def test_switch_locked_when_pi_has_numbers(w, api, sql):
    """有号时开、关都不行；全部删号后可以关闭，关闭时清除第二 SN 规则登记，重新生成为单 SN。
    号全部删掉时第一、第二 SN 的规则登记自动解除（2026-12-28），重新生成前须重新选规则。"""
    org, pi, bill, a, b = dual_pi(w, ("M1", 2))
    w.generate(pi)
    assert set_dual(w, pi, False).code == "DUAL_LOCKED"
    ok(w.delete(pi, bills=[bill]))
    assert sql.count("SELECT COUNT(*) FROM sn_item_sub WHERE seq_prefix = %s", b) == 0
    assert sql.count("SELECT COUNT(*) FROM sn_item_sub_deleted WHERE seq_prefix = %s", b) == 2
    assert sql.count("SELECT COUNT(*) FROM sn_pi_rule WHERE pi_no = %s", pi) == 0
    assert sql.count("SELECT COUNT(*) FROM sn_pi_rule2 WHERE pi_no = %s", pi) == 0
    v = ok(set_dual(w, pi, False))
    assert v["dual"] is False and sql.count("SELECT COUNT(*) FROM sn_pi_rule2 WHERE pi_no = %s", pi) == 0
    ok(w.select(pi, [(bill, 1)], custom=custom(a)))
    w.generate(pi)
    assert [x[1] for x in pairs(sql, pi)] == [None, None]
    # 单 SN 有号时也不能开启
    assert set_dual(w, pi, True).code == "DUAL_LOCKED"


def test_prefix_roles_are_separate(w, api, sql):
    """第二 SN 用过的前缀不能当第一 SN；第一 SN 用过的前缀不能当第二 SN；第二前缀不能与本 PI 第一前缀互为开头
    （2026-12-29 起按号：第一前缀只选了还没生成时选第二 SN 规则不拦，一起生成时拦）。"""
    org, pi, bill, a, b = dual_pi(w, ("M1", 1))
    w.generate(pi)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    assert w.select(p2, [(b2, 1)], custom=custom(b)).code == "RULE_PREFIX_ROLE_SECOND"
    ok(set_dual(w, p2))
    assert select2(w, p2, [(b2, 1)], custom=custom(a)).code == "RULE_PREFIX_ROLE_FIRST"
    c = P()
    ok(w.select(p2, [(b2, 1)], custom=custom(c)))
    ok(select2(w, p2, [(b2, 1)], custom=custom(c + "X")))
    assert w.preview(p2).code == "RULE2_SAME_PREFIX"
    # 第二前缀可以给多张 PI 共用：第二 SN 独立编号时接着共同的最大号编（默认跟随第一 SN 见 test_follow_*）
    ok(select2(w, p2, [(b2, 1)], custom=custom(b)))
    w.generate(p2, seq2=m(seq2_mode="MAX"))
    assert pairs(sql, p2) == [(f"{c}0001", f"{b}0002")]
    opts = ok(api.get(f"/api/rules/options?pi={p2}&slot=2", w.admin)).body
    assert (
        {x["prefix"] for x in opts} >= {b}
        and a not in {x["prefix"] for x in opts}
        and c not in {x["prefix"] for x in opts}
    )
    opts1 = ok(api.get(f"/api/rules/options?pi={p2}", w.admin)).body
    assert b not in {x["prefix"] for x in opts1}


def test_pair_prefix_by_numbers(w, api, sql):
    """2026-12-29：本 PI 第一、第二前缀相同或互为开头按号判断。另一个 SN 只选了还没生成的不拦，一起生成时拦；
    另一个 SN 有号后选规则就拦（谁先生成谁先用），规则库选项也不列；号删光后又能选。"""
    org, pi, bill = mk(w, ("M1", 1))
    bill2 = uid("MO")
    w.order(bill2, org, "C1", pi, ("M1", 1))
    ok(set_dual(w, pi))
    a, c, base = P(), P(), P()
    b = base + "Z"
    ok(w.select(pi, [(bill, 1)], custom=custom(a)))
    ok(w.select(pi, [(bill2, 1)], custom=custom(b)))
    # 单据 2 的第一 SN 只选了 b、还没生成：第二 SN 选 b 不拦（原来按登记拦）
    ok(select2(w, pi, [(bill, 1)], custom=custom(b)))
    # 单据 2 一起生成第一 b、第二 b 时拦
    assert w.preview(pi, bills=[bill2]).code == "RULE2_SAME_PREFIX"
    # 单据 1 先生成（第一 a、第二 b）：b 有了第二 SN 的号，单据 2 的第一 SN 不能再用 b
    w.generate(pi, bills=[bill])
    p = ok(w.preview(pi, bills=[bill2]))
    assert not p["generatable"] and "RULE_ROLE" in p["issues"][0]["issues"]
    # 本 PI 第二 SN 有号的前缀 b：第一 SN 选与它互为开头的前缀就拦
    assert w.select(pi, [(bill2, 1)], custom=custom(b + "X")).code == "RULE2_SAME_PREFIX"
    assert w.select(pi, [(bill2, 1)], custom=custom(base)).code == "RULE2_SAME_PREFIX"
    # 本 PI 第一 SN 有号的前缀 a：第二 SN 选与它互为开头的前缀就拦
    assert select2(w, pi, [(bill2, 1)], custom=custom(a + "X")).code == "RULE2_SAME_PREFIX"
    ok(w.select(pi, [(bill2, 1)], custom=custom(c)))
    w.generate(pi, bills=[bill2], seq2=m(seq2_mode="MAX"))
    assert set(pairs(sql, pi)) == {(f"{a}0001", f"{b}0001"), (f"{c}0001", f"{b}0002")}
    opts = {x["prefix"] for x in ok(api.get(f"/api/rules/options?pi={pi}&slot=2", w.admin)).body}
    assert b in opts and a not in opts and c not in opts
    # 单据 2 的号删光：c 不再算本 PI 第一 SN 在用的前缀，第二 SN 选 c + X 不拦
    ok(w.delete(pi, bills=[bill2]))
    ok(select2(w, pi, [(bill2, 1)], custom=custom(c + "X")))


def test_push_pull_and_query_carry_sn2(w, api, sql):
    """推送、拉取、查询接口的明细带 sn2（customerCode 之后）；单 SN 的号为 null；批次枚数按件。"""
    from conftest import MES

    org = w.org(uid("O")[:10])
    w.enable_mes(org)
    _, pi, bill, a, b = dual_pi(w, ("M1", 3), org=org)
    w.generate(pi)
    w.allocate(pi)
    w.push()
    batch = next(x["batch"] for x in MES.received if x["batch"]["batchType"] == "NEW" and x["batch"]["pi"] == pi)
    assert batch["count"] == 3
    assert [(x["sn"], x["sn2"]) for x in batch["items"]] == pairs(sql, pi)
    assert list(batch["items"][0])[-1] == "sn2"
    assert MES.store[org][f"{a}0001"]["sn2"] == f"{b}0001"
    tok, _ = w.mes_account(org)
    got = ok(w.mes_delivered(tok, pi=pi))["items"]
    assert {x["sn"]: x["sn2"] for x in got} == dict(pairs(sql, pi))
    got = ok(w.mes_items(tok, batch["batchNo"]))["items"]
    assert {x["sn"]: x["sn2"] for x in got} == dict(pairs(sql, pi))
    # SN 查询：按第二 SN 也能查到，明细带第二 SN；导出与已分配下载都有「第二SN」列
    q = ok(api.get(f"/api/sn?sn={b}0002", w.admin))
    assert [(x["sn"], x["sn2"]) for x in q["items"]] == [(f"{a}0002", f"{b}0002")]


def test_bill_transfer_between_dual_pis_and_blocked_across(w, api, sql):
    """双 SN 的号转单到另一张双 SN 的 PI：第二 SN 随号走、不重新编号；单 SN 与双 SN 的 PI 之间不能转单。"""
    org = w.org(uid("O")[:10])
    _, pi, bill, a, b = dual_pi(w, ("M1", 2), org=org)
    w.generate(pi)
    w.allocate(pi)
    _, p2, b2, a2, c2 = dual_pi(w, ("M1", 2), org=org)
    _, p3, b3 = mk(w, ("M1", 2), org=org)
    body = m(pi_no=pi, bill_no=bill, scope="BILL", to_pi=p3, to_bill=b3, to_factory=org, to_material="M1", reason="x")
    assert api.post("/api/transfers/bill", body, w.admin).code == "TR_DUAL_MISMATCH"
    ok(api.post("/api/transfers/bill", body | m(to_pi=p2, to_bill=b2), w.admin))
    assert pairs(sql, p2) == [(f"{a}0001", f"{b}0001"), (f"{a}0002", f"{b}0002")]


def test_import_dual_pi_needs_sn2_and_sn2_is_unique(w, api, sql):
    """双 SN 的 PI 可以导入（2026-11-30）：双 SN 的 PI 每行须填第二SN，单 SN 的 PI 不能填；第二SN 不含空白、
    不能与本行完整 SN、文件里别的 SN、号池里的第一 SN / 第二 SN 相同；导入的号与已有的第二 SN 相同时报「号池已有」。"""
    org = w.org(uid("O")[:10])
    _, pi, bill, a, b = dual_pi(w, ("M1", 2), org=org)
    w.generate(pi)
    _, pd, bd, _, _ = dual_pi(w, ("M1", 9, "100", "1"), org=org)
    _, ps, bs = mk(w, ("M1", 2, "100", "1"), org=org)
    x = [f"X{i}" + uid("") for i in range(8)]
    rows = [
        {"pi": pd, "bill": bd, "sn": x[0]},  # 双 SN 没填第二SN
        {"pi": ps, "bill": bs, "sn": x[1], "sn2": "Y" + uid("")},  # 单 SN 填了第二SN
        {"pi": ps, "bill": bs, "sn": f"{b}0001"},  # 完整 SN 与已有的第二 SN 相同
        {"pi": pd, "bill": bd, "sn": x[3], "sn2": x[3]},  # 与本行完整 SN 相同
        {"pi": pd, "bill": bd, "sn": x[4], "sn2": f"{a}0001"},  # 与号池的第一 SN 相同
        {"pi": pd, "bill": bd, "sn": x[5], "sn2": x[0]},  # 与文件第 2 行的完整 SN 相同
        {"pi": pd, "bill": bd, "sn": x[6], "sn2": "Y 6"},  # 含空白
        {"pi": pd, "bill": bd, "sn": x[7], "sn2": f"{b}0002"},  # 与号池的第二 SN 相同
    ]
    issues = _import_issues(w, api, org, rows)
    assert issues == [
        {"SN2_REQUIRED"},
        {"SN2_NOT_DUAL"},
        {"IN_POOL"},
        {"SN2_SAME"},
        {"SN2_IN_POOL"},
        {"SN2_FILE_DUP"},
        {"SN2_SPACE"},
        {"SN2_IN_POOL"},
    ], issues
    ok_rows = [{"pi": pd, "bill": bd, "sn": "X" + uid(""), "sn2": "Y" + uid("")}]
    assert _import_issues(w, api, org, ok_rows) == [set()]


def _import_issues(w, api, org, rows) -> list[set[str]]:
    import io

    from openpyxl import Workbook

    from app.modules.sn.services import sn_import

    wb = Workbook()
    ws = wb.active
    ws.append(sn_import.HEADERS)
    for r in rows:
        v = {
            "PI": r["pi"],
            "单据编号": r["bill"],
            "附件项次": "1",
            "物料编码": "M1",
            "ERP行号": 1,
            "完整 SN": r["sn"],
            "流水位数": 4,
            "进制位数": 10,
            "十进制流水号": "1",
            "米数": "100",
            "生产组织编号": org,
            "生产组织": f"组织{org}",
            "第二SN": r.get("sn2", ""),
        }
        ws.append([v.get(h, "") for h in sn_import.HEADERS])
    buf = io.BytesIO()
    wb.save(buf)
    r = w.api.client.post(
        "/api/sn-import/check",
        files={"file": ("a.xlsx", buf.getvalue())},
        headers={"Authorization": f"Bearer {w.admin}"},
    )
    assert r.status_code == 200, r.text
    by_row = {x["row"]: {i["code"] for i in x["issues"]} for x in r.json()["issues"]}
    return [by_row.get(i + 2, set()) for i in range(len(rows))]


def test_second_prefix_attach_order_and_seq_start(w, api, sql):
    """第二前缀同样不拦没选中的行（更小项次没生成只提示，同一物料行只列一次）；
    第二 SN 可设起始号（独立编号、从最大号之后编时第一个号不小于它）。"""
    org = w.org(uid("O")[:10])
    b = P()
    _, p1, b1, a1, _b = dual_pi(w, ("M1", 1, "100", "1"), ("M2", 1, "100", "2"), second=b, org=org)
    # 只生成项次 2：项次 1 还有额度，不拦，只提示
    p = ok(w.preview(p1, lines=[(b1, 2)]))
    assert p["generatable"] and p["lower_pending"] == {
        "total": 1,
        "items": [{"pi_no": p1, "bill_no": b1, "seq": 1, "attach": "1"}],
    }
    _, p2, b2 = mk(w, ("M1", 1, "100", "1"), org=org)
    ok(set_dual(w, p2))
    ok(w.select(p2, [(b2, 1)], custom=custom(P())))
    ok(select2(w, p2, [(b2, 1)], custom=custom(b, seq_start=50)))
    w.generate(p2, seq2=m(seq2_mode="MAX"))
    assert pairs(sql, p2)[0][1] == f"{b}0050"
    assert sql.scalar("SELECT seq_start FROM sn_pi_rule2 WHERE pi_no = %s", p2) is None, "起始号生成后清掉"


def test_pi_change_across_single_and_dual_cannot_be_confirmed(w, api, sql):
    """防呆：单据从双 SN 的 PI 改到单 SN 的 PI，PI 变更提醒不能确认。"""
    org = w.org(uid("O")[:10])
    _, pi, bill, a, b = dual_pi(w, ("M1", 1), org=org)
    w.generate(pi)
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    w.touch(bill, pi=p2)
    ok(api.post("/api/orders/sync", m(bill_no=bill), w.admin))
    alert = sql.one("SELECT * FROM sn_order_alert WHERE bill_no = %s AND alert_type = 'PI' AND status = 'OPEN'", bill)
    assert alert is not None
    r = api.post(f"/api/orders/alerts/{alert['id']}/handle", m(action="CONFIRM"), w.admin)
    assert r.code == "ALERT_DUAL_MISMATCH"


def test_org_transfer_out_batch_and_out_list_carry_sn2(w, api, sql):
    """转组织：转入方改挂批次、原组织转出批次的明细都带 sn2；转出号清单有「第二SN」列。"""
    from conftest import MES, xlsx_rows

    a = w.org(uid("O")[:10])
    w.enable_mes(a)
    c = w.org(uid("O")[:10])
    w.enable_mes(c)
    _, pi, bill, x, y = dual_pi(w, ("M1", 2), org=a)
    w.generate(pi)
    w.allocate(pi)
    w.push()
    body = m(
        factory_code=a,
        pi_no=pi,
        bill_no=bill,
        scope="BILL",
        to_factory=c,
        to_pi=pi,
        to_bill=bill,
        to_material="M1",
        reason="调拨",
    )
    t = ok(api.post("/api/transfers/org/direct", body, w.admin))
    w.push()
    out = next(r["batch"] for r in MES.received if r["batch"]["batchType"] == "TRANSFER_OUT")
    assert {i["sn"]: i["sn2"] for i in out["items"]} == dict(pairs(sql, pi))
    assert MES.store[c][f"{x}0001"]["sn2"] == f"{y}0001"
    r = api.client.get(f"/api/transfers/org/{t['id']}/out-list", headers={"Authorization": f"Bearer {w.admin}"})
    rows = xlsx_rows(r.content)
    assert rows[0][1:3] == ["完整SN", "第二SN"] and {(z[1], z[2]) for z in rows[1:]} == set(pairs(sql, pi))


# ---------------------------------------------------------------- 第二 SN 跟随第一 SN 流水（2026-12-28）


def run(w, p, skip: bool | None = None):
    body = m(token=p["token"]) | ({} if skip is None else m(skip_dups=skip))
    return w.api.post("/api/generate/run", body, w.admin)


def test_follow_skips_both_when_second_prefix_taken(w, api, sql):
    """默认跟随第一 SN：十进制流水与第一 SN 相同；第二前缀下该流水已有号（别的 PI 共用第二前缀）时第一、第二 SN
    一起跳过，与重号一样列出、须确认；跳过的第一 SN 流水成为空号段；明细可导出。"""
    from conftest import xlsx_rows

    org = w.org(uid("O")[:10])
    _, p1, b1, a, b = dual_pi(w, ("M1", 3), org=org)
    w.generate(p1)
    assert pairs(sql, p1) == [(f"{a}{i:04d}", f"{b}{i:04d}") for i in (1, 2, 3)]
    _, p2, b2 = mk(w, ("M1", 2), org=org)
    ok(set_dual(w, p2))
    c = P()
    ok(w.select(p2, [(b2, 1)], custom=custom(c)))
    ok(select2(w, p2, [(b2, 1)], custom=custom(b)))
    p = ok(w.preview(p2))
    assert p["seq2"] == {"mode": "FOLLOW"} and p["sub"]["mode"] == "FOLLOW"
    assert p["dup"]["qty"] == 3 and p["dup"]["taken2_qty"] == 3 and p["skip"]["taken2"] == [[1, 3]]
    assert p["dup"]["segments"] == [
        {
            "slot": 2,
            "bill_no": b2,
            "line_seq": 1,
            "start_seq": 1,
            "end_seq": 3,
            "start_sn": f"{b}0001",
            "end_sn": f"{b}0003",
            "qty": 3,
            "hit_pi": p1,
            "hit_origin": "TAKEN2",
            "hit_slot": 2,
            "hit_line": None,
        }
    ]
    assert [x["sub"]["start_sn"] for x in p["items"]] == [f"{b}0004"] and p["items"][0]["start_sn"] == f"{c}0004"
    # 明细导出：逐号列出
    r = api.client.get(f"/api/generate/dups-export?token={p['token']}", headers={"Authorization": f"Bearer {w.admin}"})
    rows = xlsx_rows(r.content)
    assert [x[0] for x in rows[1:]] == [f"{b}{i:04d}" for i in (1, 2, 3)] and "第二前缀" in rows[1][6]
    assert run(w, p).code == "GEN_DUP_CONFIRM_REQUIRED"
    ok(run(w, p, True))
    assert pairs(sql, p2) == [(f"{c}0004", f"{b}0004"), (f"{c}0005", f"{b}0005")]
    # 第一前缀跳过的流水 1～3 成为空号段
    g = ok(api.get(f"/api/generate/gaps?pi={p2}", w.admin))
    assert [(x["start_seq"], x["end_seq"]) for x in g["segments"]] == [(1, 3)]


def test_follow_taken_after_preview_makes_preview_stale(w, api, sql):
    """预演后第二前缀下又有了这些流水的号（共用第二前缀的别的 PI 先生成）：确认生成时报预演已失效。"""
    org = w.org(uid("O")[:10])
    _, p1, b1, a, b = dual_pi(w, ("M1", 1), ("M2", 1), org=org)
    w.generate(p1, lines=[(b1, 1)])
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p2))
    c = P()
    ok(w.select(p2, [(b2, 1)], custom=custom(c)))
    ok(select2(w, p2, [(b2, 1)], custom=custom(b)))
    p = ok(w.preview(p2))
    assert p["dup"]["taken2_qty"] == 1 and p["items"][0]["sub"]["start_sn"] == f"{b}0002"
    w.generate(p1, lines=[(b1, 2)])
    assert pairs(sql, p1) == [(f"{a}0001", f"{b}0001"), (f"{a}0002", f"{b}0002")]
    assert run(w, p, True).code == "GEN_PREVIEW_CHANGED"
    p = ok(w.preview(p2))
    assert p["dup"]["taken2_qty"] == 2 and p["skip"]["taken2"] == [[1, 2]]
    ok(run(w, p, True))
    assert pairs(sql, p2) == [(f"{c}0003", f"{b}0003")]


def test_follow_ignores_second_seq_start_and_checks_capacity(w, api, sql):
    """跟随时不用第二 SN 规则的起始号（留着，独立编号时才用）；第二 SN 规则装不下第一 SN 的流水时报专门的错误。"""
    org = w.org(uid("O")[:10])
    _, pi, bill = mk(w, ("M1", 2), org=org)
    ok(set_dual(w, pi))
    a, b = P(), P()
    ok(w.select(pi, [(bill, 1)], custom=custom(a)))
    ok(select2(w, pi, [(bill, 1)], custom=custom(b, seq_start=50)))
    w.generate(pi, lines=[(bill, 1)])
    assert pairs(sql, pi) == [(f"{a}0001", f"{b}0001"), (f"{a}0002", f"{b}0002")]
    assert sql.scalar("SELECT seq_start FROM sn_pi_rule2 WHERE pi_no = %s", pi) == 50, "跟随时第二 SN 的起始号留着"
    # 第二 SN 规则 2 位、不自动突破：第一 SN 从 100 起时装不下
    _, p2, b2 = mk(w, ("M1", 1), org=org)
    ok(set_dual(w, p2))
    ok(w.select(p2, [(b2, 1)], custom=custom(P(), seq_start=100)))
    ok(select2(w, p2, [(b2, 1)], custom=custom(P(), seq_len=2, seq_grow=False)))
    r = w.preview(p2)
    assert r.code == "GEN_RULE2_FOLLOW_EXHAUSTED" and r["params"] == {"max": 99, "end": 100}
    # 改为独立编号即可生成（第二 SN 从自己的最大号之后编）
    p = ok(w.preview(p2, seq2=m(seq2_mode="MAX")))
    assert p["items"][0]["start_sn"].endswith("0100") and p["items"][0]["sub"]["start_sn"].endswith("01")


def test_independent_second_range_gaps_and_segments(w, api, sql):
    """独立编号：第二 SN 也能指定起止号、用空号段（第二前缀下删号腾出的）；生成详情、空号段接口、单据号段弹窗
    给出第二 SN 的空号段与起止号。"""
    org = w.org(uid("O")[:10])
    _, pi, bill, a, b = dual_pi(w, ("M1", 6), org=org)
    w.generate(pi)
    ok(w.delete(pi, start_sn=f"{a}0002", end_sn=f"{a}0004"))
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    gaps2 = ctx["rule2"]["gaps"]
    assert gaps2["prefix"] == b and [(x["start_seq"], x["end_seq"], x["bill_no"]) for x in gaps2["segments"]] == [
        (2, 4, bill)
    ]
    assert ctx["rule2"]["prefix_gaps"][b]["segments"] == gaps2["segments"]
    g = ok(api.get(f"/api/generate/gaps?pi={pi}&slot=2", w.admin))
    assert g["prefix"] == b and [(x["start_seq"], x["end_seq"]) for x in g["segments"]] == [(2, 4)]
    line = ctx["bills"][0]["lines"][0]
    assert (line["start_sn2"], line["end_sn2"]) == (f"{b}0001", f"{b}0006")
    segs = ok(api.get(f"/api/generate/segments?pi={pi}&bill_no={bill}", w.admin))
    assert [(x["start_sn"], x["end_sn"], x["start_sn2"], x["end_sn2"]) for x in segs["use"]] == [
        (f"{a}0001", f"{a}0001", f"{b}0001", f"{b}0001"),
        (f"{a}0005", f"{a}0006", f"{b}0005", f"{b}0006"),
    ]
    assert [(x["start_seq"], x["end_seq"]) for x in segs["free2"]] == [(2, 4)] and segs["prefix2"] == b
    # 第一 SN 接在最大号之后（7、8、9），第二 SN 指定起止号 3～3 + 所选空号段 2～2，剩下的接在第二前缀最大号之后
    p = ok(w.preview(pi, seq2=m(seq2_mode="RANGE", seq2_start=3, seq2_end=3, seq2_gaps=[[2, 2]])))
    assert p["sub"]["mode"] == "RANGE" and (p["sub"]["range_qty"], p["sub"]["gap_qty"]) == (1, 1)
    ok(run(w, p))
    got = [x for x in pairs(sql, pi) if x[0] > f"{a}0006"]
    assert got == [(f"{a}0007", f"{b}0003"), (f"{a}0008", f"{b}0002"), (f"{a}0009", f"{b}0007")]
    # 用掉的第二 SN 空号段不再列出；第一 SN 的空号段（2～4）不受影响
    g = ok(api.get(f"/api/generate/gaps?pi={pi}&slot=2", w.admin))
    assert [(x["start_seq"], x["end_seq"]) for x in g["segments"]] == [(4, 4)]
    g = ok(api.get(f"/api/generate/gaps?pi={pi}", w.admin))
    assert [(x["start_seq"], x["end_seq"]) for x in g["segments"]] == [(2, 4)]


def test_delete_and_transfer_by_second_sn(w, api, sql):
    """删号按 SN 起止号、转组织按号段都可以填第二 SN（同一件的第一、第二 SN 一起）；起止号一个第一 SN 一个第二 SN
    不行；删号记录、分配页物料行给出第二 SN 的起止号。"""
    org = w.org(uid("O")[:10])
    _, pi, bill, a, b = dual_pi(w, ("M1", 6), org=org)
    w.generate(pi)
    assert w.delete(pi, start_sn=f"{a}0001", end_sn=f"{b}0002", preview=True).code == "DELETE_RANGE_INVALID"
    pv = ok(w.delete(pi, start_sn=f"{b}0002", end_sn=f"{b}0003", preview=True))
    assert pv["qty"] == 2
    ok(w.delete(pi, start_sn=f"{b}0002", end_sn=f"{b}0003"))
    assert [x[1] for x in pairs(sql, pi)] == [f"{b}{i:04d}" for i in (1, 4, 5, 6)]
    rec = ok(api.get(f"/api/generate/deleted?pi={pi}", w.admin)).body
    rec = rec if isinstance(rec, list) else rec["items"]
    assert (rec[0]["start_sn"], rec[0]["end_sn"], rec[0]["start_sn2"], rec[0]["end_sn2"]) == (
        f"{a}0002",
        f"{a}0003",
        f"{b}0002",
        f"{b}0003",
    )
    # 单枚第二 SN
    ok(w.delete(pi, start_sn=f"{b}0006"))
    assert [x[1] for x in pairs(sql, pi)] == [f"{b}{i:04d}" for i in (1, 4, 5)]
    w.allocate(pi)
    al = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    ln = al["lines"][0]
    assert (ln["start_sn2"], ln["end_sn2"]) == (f"{b}0001", f"{b}0005")
    # 快速定位也可输第二 SN：带出那一件的来源，起号为输入的第二 SN
    loc = ok(api.get(f"/api/transfers/locate?q={b}0004", w.admin))
    assert (loc["by"], loc["pi"], loc["bill_no"], loc["sn"]) == ("SN", pi, bill, f"{b}0004")
    # 转组织按号段：填第二 SN
    c = w.org(uid("O")[:10])
    body = m(
        factory_code=org,
        pi_no=pi,
        bill_no=bill,
        scope="RANGE",
        material_code="M1",
        start_sn=f"{b}0004",
        end_sn=f"{b}0005",
        to_factory=c,
        to_pi=pi,
        to_bill=bill,
        to_material="M1",
        reason="调拨",
    )
    ok(api.post("/api/transfers/org/direct", body, w.admin))
    moved = sql.all(
        "SELECT i.sn, i.factory_code FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id WHERE i.pi_no = %s "
        "ORDER BY i.seq_dec",
        pi,
    )
    assert [(r["sn"], r["factory_code"]) for r in moved] == [(f"{a}0001", org), (f"{a}0004", c), (f"{a}0005", c)]
    bad = m(**{**body, "start_sn": f"{a}0001", "end_sn": f"{b}0001"})
    assert api.post("/api/transfers/org/direct", bad, w.admin).code == "TR_RANGE_INVALID"
