"""转单（F-15）、转组织（F-16）、记录页（F-17）与转移后的 MES 处理（5.2.8）。"""

from __future__ import annotations

import gzip
import json

from conftest import BILLS, MES, emp, m, mark_bill_stat, ok, uid, xlsx_rows


def P() -> str:
    return "P" + uid("").replace("-", "")


def setup(w, qty=10, mes=True, org=None, length="100"):
    org = org or w.org(uid("O")[:10])
    if mes:
        w.enable_mes(org, batch_size=1000)
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, "C1", pi, ("M1", qty, length))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    return org, pi, bill


def org_body(factory, pi, bill, to_factory, to_pi=None, to_bill=None, scope="BILL", to_material="M1", **kw):
    """转组织：来源 生产组织 + PI + 单据（+ 物料 / 号段）；目标 PI、单据、生产组织、物料都必填（默认同 PI、同单据）。"""
    return m(
        factory_code=factory,
        pi_no=pi,
        bill_no=bill,
        scope=scope,
        to_factory=to_factory,
        to_pi=to_pi or pi,
        to_bill=to_bill or bill,
        to_material=to_material,
        reason="调拨",
        **kw,
    )


def org_direct(w, factory, pi, bill, to_factory, **kw):
    return w.api.post("/api/transfers/org/direct", org_body(factory, pi, bill, to_factory, **kw), w.admin)


def bill_body(pi, bill, to_bill, to_factory, scope="BILL", to_pi=None, to_material="M1", reason="转单", **kw):
    """转单：来源 PI + 单据（+ 物料 / 号段）；目标 PI、单据、生产组织（= 目标单据的）、物料都必填。"""
    return m(
        pi_no=pi,
        bill_no=bill,
        scope=scope,
        to_pi=to_pi or pi,
        to_bill=to_bill,
        to_factory=to_factory,
        to_material=to_material,
        reason=reason,
        **kw,
    )


def gzip_json(body: bytes) -> dict:
    return json.loads(gzip.decompress(body))


# ---------------------------------------------------------------- 转组织


def test_org_transfer_pushes_reassign_to_target_and_transfer_out_to_source(w, sql):
    a, pi, bill = setup(w, qty=5)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder = %s", pi, a) == 5
    t = ok(org_direct(w, a, pi, bill, b))
    assert len(t["out_batches"]) == 1
    items = sql.all("SELECT * FROM sn_item WHERE pi_no = %s", pi)
    assert {(x["factory_code"], x["status"], x["push_type"], x["rev"]) for x in items} == {
        (b, "TO_PUSH", "REASSIGN", 2)
    }
    w.push()
    # MES-B 收下改挂（没有该 SN 时按新增入库）；MES-A 收到转出，置「已转出」
    sn = items[0]["sn"]
    assert MES.store[b][sn]["rev"] == 2 and not MES.store[b][sn]["transferredOut"]
    assert MES.store[a][sn]["transferredOut"] and MES.store[a][sn]["toOrgCode"] == b
    # 转出报文与交付报文明细同一结构：带转出前的挂靠，转入组织在批次头；都不带推送类型与转移追溯字段
    out = next(x["batch"] for x in MES.received if x["batch"]["batchType"] == "TRANSFER_OUT")
    first = next(x["batch"] for x in MES.received if x["org"] == a and x["batch"]["batchType"] == "NEW")
    held = next(x for x in first["items"] if x["sn"] == out["items"][0]["sn"])
    assert out["items"][0] == {**held, "rev": 2}
    assert out["toOrgCode"] == b and first["toOrgCode"] is None, "转入组织在批次头，交付批次为 null"
    assert out["itemsDigest"]
    assert out["pi"] == pi, "转移批次头带转出前的 PI"
    got = next(x["batch"] for x in MES.received if x["org"] == b and x["batch"]["batchType"] != "PING")
    assert not {"pushType", "fromOrgCode", "transferKind", "transferDocNo", "bizType"} & set(got["items"][0])
    assert got["batchType"] == "TRANSFER_IN" and got["pi"] == pi
    assert (
        sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder = %s AND status = 'PUSHED'", pi, b) == 5
    )
    # 转出后来源 MES 按批次号、按 PI 只读查询都查不到
    ta, _ = w.mes_account(a)
    first = sql.scalar("SELECT from_delivery_batch FROM sn_transfer_item WHERE kind = 'ORG' LIMIT 1")
    assert ok(w.mes_items(ta, first))["items"] == []
    assert ok(w.mes_delivered(ta, pi=pi))["items"] == []
    xo = t["out_batches"][0]["batch_no"]
    assert ok(w.mes_items(ta, xo))["items"] == []
    # 转回 A：MES-A 收到更大的 rev，清除「已转出」
    ok(org_direct(w, b, pi, bill, a))
    w.push()
    assert MES.store[a][sn]["rev"] == 3 and not MES.store[a][sn]["transferredOut"]
    assert MES.store[b][sn]["transferredOut"]


def test_transfer_out_pending_blocks_retransfer(w, sql):
    a, pi, bill = setup(w, qty=3)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    MES.behavior[a] = lambda batch, h: (503, {"code": "X"})
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    xo = sql.one("SELECT * FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT'")
    assert (xo["result"], xo["push_state"]) == ("UNCONFIRMED", "EXHAUSTED")
    r = org_direct(w, b, pi, bill, a)
    assert r.code == "TR_FROZEN" and "转出" in r["message"]
    # 来源 MES 按转出前的 PI 取批能取到转出批次（号已全部转走也不拒绝）
    ta, _ = w.mes_account(a)
    got = ok(w.mes_next(ta, pi=pi))
    assert got["batch"]["batchNo"] == xo["batch_no"] and got["batch"]["batchType"] == "TRANSFER_OUT"
    ok(w.mes_receipt(ta, MES.process(a, got["batch"])))
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder = %s", pi, a) == 0
    ok(org_direct(w, b, pi, bill, a))


def test_holder_correct_when_target_confirms_first(w, sql):
    a, pi, bill = setup(w, qty=2)
    b, c = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    w.enable_mes(b)
    w.enable_mes(c)
    w.allocate(pi)
    w.push()
    MES.behavior[a] = lambda batch, h: (503, {"code": "X"})
    ok(org_direct(w, a, pi, bill, b))
    w.push()  # B 的交付批次先确认，A 的转出未确认
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder = %s", pi, b) == 2
    MES.behavior.pop(a)
    xo = sql.scalar("SELECT batch_no FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT'")
    ok(w.api.post("/api/delivery/resume", m(factory_code=a, key="#XO"), w.admin))
    w.push()
    assert sql.scalar("SELECT result FROM sn_delivery_batch WHERE batch_no = %s", xo) == "SUCCESS"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder = %s", pi, b) == 2, (
        "A 的转出后确认不清 B"
    )
    ok(org_direct(w, b, pi, bill, c))
    xo2 = sql.one("SELECT * FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT' AND factory_code = %s", b)
    assert xo2 is not None and xo2["qty"] == 2, "再从 B 转到 C，转出推给 B"


def test_same_org_reassign_then_other_org_still_sends_transfer_out(w, sql):
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    w.allocate(pi)
    w.push()
    pi2, bill2 = uid("PI"), uid("MO")
    w.order(bill2, a, "C1", pi2, ("M1", 2, "100"))
    t = ok(org_direct(w, a, pi, bill, a, to_pi=pi2, to_bill=bill2))
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE status = 'TO_PUSH' AND push_type = 'REASSIGN'") == 2
    # MES 已持有的号当场进转移交付批次；批次未确认前不能再转
    assert sql.count("SELECT COUNT(*) FROM sn_delivery_batch WHERE transfer_doc_no = %s", t["transfer_no"]) == 1
    assert org_direct(w, a, pi2, bill2, b).code == "TR_FROZEN"
    w.push()
    ok(org_direct(w, a, pi2, bill2, b))
    assert (
        sql.count("SELECT COUNT(*) FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT' AND factory_code = %s", a)
        == 1
    )
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE status = 'ALLOCATED' AND factory_code = %s", b) == 2


def test_transfer_out_after_source_disabled_mes(w, sql):
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    w.allocate(pi)
    w.push()
    ok(w.api.post(f"/api/factories/{a}/mes-toggle", m(enabled=False), w.admin))
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    xo = sql.one("SELECT * FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT'")
    assert xo["result"] == "SUCCESS", "关闭对接后转出照常推送到原接口地址"


def test_operator_direct_org_transfer_to_unauthorized_target(w, api, sql):
    """普通操作员直接转组织（没有申请、审批）：原因必填；来源须授权，转入组织不限，立即生效。"""
    a, pi, bill = setup(w, qty=3, mes=False)
    b = w.org(uid("O")[:10])
    w.allocate(pi)
    op = w.user(emp("F"), "operator", a)
    body = org_body(None, pi, bill, b)
    for reason in ("", "   ", "x" * 501):
        assert api.post("/api/transfers/org/direct", body | m(reason=reason), op).code == "REASON_REQUIRED"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND factory_code = %s", pi, a) == 3
    assert api.post("/api/transfers/org", body, op).code == "METHOD_NOT_ALLOWED", "申请接口已删除"
    t3 = ok(api.post("/api/transfers/org/direct", body, op))
    assert (t3["mode"], t3["status"], t3["reason"]) == ("DIRECT", "APPROVED", "调拨") and t3["applied_by"]
    lst = ok(api.get("/api/transfers/org", op))
    assert lst["items"][0]["direction"] == "OUT" and "pending" not in lst.body
    assert (
        sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND factory_code = %s AND status = 'ALLOCATED'", pi, b)
        == 3
    )
    assert sql.count("SELECT COUNT(*) FROM sn_line_count WHERE bill_no = %s AND gen_count = 3", bill) == 1, (
        "转组织计数不变"
    )
    items = ok(api.get(f"/api/transfers/org/{t3['id']}/items", op))["items"]
    assert {x["current_status"] for x in items} == {"TRANSFERRED_OUT"}
    r = w.api.client.get(f"/api/transfers/org/{t3['id']}/out-list", headers={"Authorization": f"Bearer {op}"})
    assert r.status_code == 200 and len(xlsx_rows(r.content)) == 4
    rows = xlsx_rows(r.content)
    got = dict(zip(rows[0], rows[1], strict=True))
    assert (got["组织编号"], got["生产组织名称"], got["转入生产组织"], got["转入生产组织名称"]) == (
        a,
        f"组织{a}",
        b,
        f"组织{b}",
    )
    assert (got["转出前物料"], got["附件项次"], got["米数"]) == ("M1", "1", "100")


def test_org_transfer_rejects_disabled_target_and_same_target(w, api):
    a, pi, bill = setup(w, qty=1, mes=False)
    w.allocate(pi)
    d = w.org(uid("O")[:10])
    w.org(d, enabled=False)
    assert org_direct(w, a, pi, bill, d).code == "FACTORY_DISABLED"
    assert org_direct(w, a, pi, bill, a).code == "TR_SAME_TARGET"


def test_org_range_transfer_takes_inclusive_serials_still_in_source(w, sql):
    a, pi, bill = setup(w, qty=10)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    sns = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    # 先单枚转走号段中间的一枚（只填起始 = 单枚）：之后号段只取仍在来源组织该单据、物料下的号
    ok(org_direct(w, a, pi, bill, b, scope="RANGE", material_code="M1", start_sn=sns[4]))
    w.push()
    rng = {"scope": "RANGE", "material_code": "M1", "start_sn": sns[6], "end_sn": sns[2]}
    c = ok(w.api.post("/api/transfers/org/candidates", org_body(a, pi, bill, b, **rng), w.admin))
    assert c["total"] == 4 and c["transferable"] == 4 and c["xo_qty"] == 4
    t = ok(org_direct(w, a, pi, bill, b, **rng))
    assert (t["scope"], t["from_sn"], t["from_end_sn"], t["qty"]) == ("RANGE", sns[6], sns[2], 4)
    moved = {
        x["sn"] for x in sql.all("SELECT sn FROM sn_transfer_item WHERE kind = 'ORG' AND transfer_id = %s", t["id"])
    }
    assert moved == {sns[2], sns[3], sns[5], sns[6]}, "起止号可倒序；含两端；已转走的不在其中"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND factory_code = %s", pi, a) == 5
    w.push()
    assert all(MES.store[a][s]["transferredOut"] for s in moved)
    assert all(MES.store[b][s]["rev"] == 2 for s in moved)


def test_org_range_transfer_validation(w, api, sql):
    a, pi, bill = setup(w, qty=3, mes=False)
    b = w.org(uid("O")[:10])
    w.allocate(pi)
    sns = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    rng = {"scope": "RANGE", "material_code": "M1"}
    assert org_direct(w, a, pi, bill, b, **rng).code == "TR_SN_REQUIRED"
    assert org_direct(w, a, pi, bill, b, start_sn=sns[0], end_sn="NOPE", **rng).code == "TR_RANGE_INVALID"
    # 起止号须在来源组织该 PI、单据、物料下
    _, pi2, _ = setup(w, qty=1, mes=False, org=a)
    w.allocate(pi2)
    other = sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s", pi2)
    assert org_direct(w, a, pi, bill, b, start_sn=sns[0], end_sn=other, **rng).code == "TR_RANGE_INVALID"
    # 起止号相同 = 一枚；生产组织操作员也可按号段直接转
    op = w.user(emp("F"), "operator", a)
    body = org_body(None, pi, bill, b, start_sn=sns[1], end_sn=sns[1], **rng)
    t = ok(api.post("/api/transfers/org/direct", body, op))
    assert t["qty"] == 1 and t["status"] == "APPROVED"
    assert sql.scalar("SELECT factory_code FROM sn_item WHERE sn = %s", sns[1]) == b


def test_org_transfer_material_length_check(w, api):
    """只有同物料编码、同附件项次才能转移；同物料编码同项次的目标行米数不同也不能转。"""
    a, pi, bill = setup(w, qty=1, mes=False)
    w.allocate(pi)
    other, diff_mat, diff_attach = uid("MO"), uid("MO"), uid("MO")
    w.order(other, a, "C1", pi, ("M1", 1, "200"))
    w.order(diff_mat, a, "C1", pi, ("M2", 1, "100"))
    w.order(diff_attach, a, "C1", pi, ("M1", 1, "100", "2"))
    assert org_direct(w, a, pi, bill, a, to_bill=other).code == "TR_LENGTH_MISMATCH"
    assert org_direct(w, a, pi, bill, a, to_bill=diff_mat, to_material=None).code == "TR_TARGET_LINE_NOT_MATCH"
    assert org_direct(w, a, pi, bill, a, to_bill=diff_mat, to_material="M2").code == "TR_TARGET_LINE_NOT_MATCH"
    assert org_direct(w, a, pi, bill, a, to_bill=diff_attach).code == "TR_TARGET_LINE_NOT_MATCH", "附件项次不同"
    assert org_direct(w, a, pi, bill, a, to_bill=diff_attach, to_seq=1).code == "TR_TARGET_LINE_NOT_MATCH"


def test_transfer_to_empty_length_line_rejected(w, api, sql):
    """目标物料行米数为空：带米数的号（即使米数为 000）不能转入，米数须与号上一致；
    同物料编码同项次有多行时自动选米数相符的那一行。"""
    a, pi, bill = setup(w, qty=1, mes=False, length="000")
    w.allocate(pi)
    other = uid("MO")
    w.order(other, a, "C1", pi, ("M1", 1, " "), ("M1", 1, "000"))
    assert org_direct(w, a, pi, bill, a, to_bill=other, to_seq=1).code == "TR_LENGTH_MISMATCH"
    ok(org_direct(w, a, pi, bill, a, to_bill=other))
    assert sql.scalar("SELECT bill_seq FROM sn_item WHERE pi_no = %s", pi) == 2


# ---------------------------------------------------------------- 转单


def test_split_moves_counts_not_quota(w, api, sql):
    org = w.org(uid("O")[:10])
    pi, src = uid("PI"), uid("MO")
    w.order(src, org, "C1", pi, ("M1", 100))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    w.allocate(pi)
    a, b = uid("MO"), uid("MO")
    w.order(a, org, "C1", pi, ("M1", 60))
    w.order(b, org, "C1", pi, ("M1", 40))
    first = sql.all("SELECT sn FROM sn_item WHERE bill_no = %s ORDER BY seq_dec", src)
    seg = bill_body(
        pi,
        src,
        a,
        org,
        scope="RANGE",
        material_code="M1",
        start_sn=first[0]["sn"],
        end_sn=first[59]["sn"],
        reason="拆单",
    )
    pre = ok(api.post("/api/transfers/bill/preview", seg, w.admin))
    assert pre["transferable"] == 60
    assert {x["bill_no"]: (x["before"], x["after"]) for x in pre["generated_changes"]} == {a: (0, 60), src: (100, 40)}
    ok(api.post("/api/transfers/bill", seg, w.admin))
    # 按物料编码转移该物料下剩余全部号
    ok(api.post("/api/transfers/bill", bill_body(pi, src, b, org, scope="MATERIAL", material_code="M1"), w.admin))
    gc = {r["bill_no"]: r for r in sql.all("SELECT * FROM sn_line_count")}
    assert (gc[src]["gen_count"], gc[a]["gen_count"], gc[b]["gen_count"]) == (0, 60, 40)
    assert (gc[src]["alloc_count"], gc[a]["alloc_count"], gc[b]["alloc_count"]) == (0, 60, 40), "已分配数随号移动"
    assert gc[src]["own_generated"] == 100 and gc[a]["own_generated"] == 0
    lines = {x["bill_no"]: x for x in ok(api.get("/api/orders?page_size=100", w.admin))["items"]}
    assert lines[a]["quota"] == 60, "未生成额度不变（新单仍可按订单数量生成）"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND status = 'ALLOCATED' AND rev = 2", a) == 60


def test_material_scope_and_single_sn(w, api, sql):
    """来源 PI → 单据 → 物料：只转该物料编码下的号（同物料的多行一起）；号段只填起始 = 单枚。"""
    org = w.org(uid("O")[:10])
    pi, src, tgt = uid("PI"), uid("MO"), uid("MO")
    w.order(src, org, "C1", pi, ("M1", 3), ("M2", 2), ("M1", 4))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    w.allocate(pi)
    w.order(tgt, org, "C1", pi, ("M1", 10), ("M2", 10))
    pre = ok(
        api.post(
            "/api/transfers/bill/preview", bill_body(pi, src, tgt, org, scope="MATERIAL", material_code="M1"), w.admin
        )
    )
    assert pre["total"] == 7 and pre["to_seq"] == 1
    one = sql.scalar("SELECT sn FROM sn_item WHERE bill_no = %s AND material_code = 'M2' ORDER BY seq_dec LIMIT 1", src)
    t = ok(
        api.post(
            "/api/transfers/bill",
            bill_body(pi, src, tgt, org, scope="RANGE", material_code="M2", start_sn=one, to_material="M2"),
            w.admin,
        )
    )
    assert t["qty"] == 1 and t["scope"] == "RANGE" and t["to_seq"] == 2
    assert sql.scalar("SELECT bill_no FROM sn_item WHERE sn = %s", one) == tgt
    # 号段不在所选物料下
    m1 = sql.scalar("SELECT sn FROM sn_item WHERE bill_no = %s AND material_code = 'M1' LIMIT 1", src)
    r = api.post(
        "/api/transfers/bill/preview",
        bill_body(pi, src, tgt, org, scope="RANGE", material_code="M2", start_sn=m1, to_material="M2"),
        w.admin,
    )
    assert r.code == "TR_RANGE_INVALID"
    # 整张单据：填了目标物料编码时只能是来源物料编码；不填时各物料编码分别转到同物料编码、同附件项次的行
    whole = bill_body(pi, src, tgt, org, scope="BILL", to_material="M1")
    assert api.post("/api/transfers/bill", whole, w.admin).code == "TR_TARGET_LINE_NOT_MATCH"
    t = ok(api.post("/api/transfers/bill", {**whole, "to_material": None}, w.admin))
    assert t["to_seq"] is None and t["to_material"] == "M1、M2"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s", src) == 0
    rows = sql.all("SELECT material_code, bill_seq, COUNT(*) n FROM sn_item WHERE bill_no = %s GROUP BY 1, 2", tgt)
    assert {(r["material_code"], r["bill_seq"], r["n"]) for r in rows} == {("M1", 1, 7), ("M2", 2, 2)}


def test_target_fields_required_and_checked(w, api):
    org, pi, src = setup(w, qty=2, mes=False)
    other = w.org(uid("O")[:10])
    tgt, dup = uid("MO"), uid("MO")
    w.order(tgt, org, "C1", pi, ("M1", 2, "100"))
    w.order(dup, org, "C1", pi, ("M1", 1, "100"), ("M1", 1, "100"))

    def post(**kw):
        return api.post("/api/transfers/bill/preview", {**bill_body(pi, src, tgt, org), **kw}, w.admin)

    assert post(to_bill=None).code == "TR_TO_BILL_REQUIRED"
    assert post(to_factory=None).code == "TR_TO_FACTORY_REQUIRED"
    assert post(to_material="MX").code == "TR_TARGET_LINE_NOT_MATCH", "只有同物料编码才能转移"
    assert post(to_pi=uid("PI")).code == "TR_TARGET_PI_MISMATCH"
    assert post(to_factory=other).code == "TR_TARGET_ORG_MISMATCH", "转单的生产组织 = 目标单据的生产组织"
    assert post(to_bill=src).code == "TR_TARGET_BILL_INVALID", "转单的目标不能是来源单据"
    assert post(bill_no=None).code == "ORDER_BILL_REQUIRED"
    assert post(scope="PI").code == "TR_SCOPE_INVALID"
    assert post(scope="MATERIAL").code == "TR_MATERIAL_REQUIRED"
    assert post(scope="RANGE", material_code="M1").code == "TR_SN_REQUIRED"
    assert post(scope="MATERIAL", lines=[]).code == "TR_MATERIAL_REQUIRED"
    assert post(scope="MATERIAL", lines=[{"material_code": "M1", "mode": "X"}]).code == "TR_LINE_MODE_INVALID"
    assert post(scope="MATERIAL", lines=[{"material_code": "M1", "mode": "QTY", "qty": 0}]).code == "TR_QTY_INVALID"
    assert post(scope="MATERIAL", lines=[{"material_code": "M1", "mode": "QTY"}]).code == "TR_QTY_INVALID"
    assert post(scope="MATERIAL", lines=[{"material_code": "M1", "mode": "RANGE"}]).code == "TR_SN_REQUIRED"
    twice = [{"material_code": "M1", "attach_no": "1"}, {"material_code": "M1"}]
    assert post(scope="MATERIAL", lines=twice).code == "TR_LINE_DUPLICATE"
    assert post(scope="MATERIAL", lines=[{"material_code": "M9"}]).code == "TR_LINE_EMPTY"
    assert post(scope="MATERIAL", lines=[{"material_code": "M1", "attach_no": "9"}]).code == "TR_LINE_EMPTY"
    assert post(scope="MATERIAL", material_code="M1", qty=1).code == "TR_QTY_EXCEEDS", "待分配的号不算可转"
    assert post(to_bill=dup).code == "TR_TARGET_LINE_REQUIRED"
    ok(post(to_bill=dup, to_seq=2))
    one = [{"material_code": "M1", "attach_no": "1", "to_seq": 2}]
    assert ok(post(to_bill=dup, to_material=None, lines=one))["to_seq"] == 2, "整单转移可给各物料编码指定目标序号"


def test_multi_material_transfer_by_all_range_and_qty(w, api, sql):
    """按物料编码转移可一次选多个物料编码（物料编码 + 附件项次同级），各自全部、号段或指定数量；
    每组只转到目标单据中同物料编码、同附件项次的行；指定数量按流水从小到大取。"""
    org = w.org(uid("O")[:10])
    pi, src, tgt = uid("PI"), uid("MO"), uid("MO")
    w.order(src, org, "C1", pi, ("M1", 5), ("M2", 5), ("M1", 3, "100", "2"), ("M3", 2))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    w.allocate(pi)
    w.order(tgt, org, "C1", pi, ("M1", 9, "100", "2"), ("M2", 9), ("M1", 9))

    def sns(material, attach):
        q = "SELECT sn FROM sn_item WHERE bill_no = %s AND material_code = %s AND attach_no = %s ORDER BY seq_dec"
        return [r["sn"] for r in sql.all(q, src, material, attach)]

    m1, m2, m1b = sns("M1", "1"), sns("M2", "1"), sns("M1", "2")
    lines = [
        {"material_code": "M1", "attach_no": "1", "mode": "QTY", "qty": 2},
        {"material_code": "M2", "attach_no": "1", "mode": "RANGE", "start_sn": m2[1], "end_sn": m2[3]},
        {"material_code": "M1", "attach_no": "2", "mode": "ALL"},
    ]
    body = bill_body(pi, src, tgt, org, scope="MATERIAL", to_material=None, lines=lines)
    pre = ok(api.post("/api/transfers/preview", body, w.admin))
    assert pre["kind"] == "BILL" and pre["transferable"] == 2 + 3 + 3 and pre["to_seq"] is None
    got = {(x["material_code"], x["attach_no"], x["from_seq"], x["to_seq"], x["transferable"]) for x in pre["lines"]}
    assert got == {("M1", "1", 1, 3, 2), ("M2", "1", 2, 2, 3), ("M1", "2", 3, 1, 3)}
    assert api.post("/api/transfers/preview", {**body, "lines": lines[:1] * 2}, w.admin).code == "TR_LINE_DUPLICATE"
    over = [{**lines[0], "qty": 6}]
    assert api.post("/api/transfers/preview", {**body, "lines": over}, w.admin).code == "TR_QTY_EXCEEDS"
    t = ok(api.post("/api/transfers", body, w.admin))["doc"]
    assert t["scope"] == "MATERIAL" and t["qty"] == 8 and t["to_seq"] is None
    moved = {r["sn"]: r["bill_seq"] for r in sql.all("SELECT sn, bill_seq FROM sn_item WHERE bill_no = %s", tgt)}
    assert moved == {**dict.fromkeys(m1[:2], 3), **dict.fromkeys(m2[1:4], 2), **dict.fromkeys(m1b, 1)}
    gc = {(r["bill_no"], r["seq"]): r["gen_count"] for r in sql.all("SELECT * FROM sn_line_count")}
    assert (gc[(src, 1)], gc[(src, 2)], gc[(src, 3)], gc[(tgt, 1)], gc[(tgt, 2)], gc[(tgt, 3)]) == (3, 2, 0, 3, 3, 2)
    # 目标单据没有同物料编码、同附件项次的行：不能转（整单转移时单据下每个物料编码 + 附件项次都要有）
    m3 = bill_body(pi, src, tgt, org, scope="MATERIAL", to_material=None, lines=[{"material_code": "M3"}])
    assert api.post("/api/transfers/preview", m3, w.admin).code == "TR_TARGET_LINE_NOT_MATCH"
    whole = bill_body(pi, src, tgt, org, to_material=None)
    assert api.post("/api/transfers/preview", whole, w.admin).code == "TR_TARGET_LINE_NOT_MATCH"


def test_org_transfer_within_bill_keeps_each_line(w, api, sql):
    """同一单据内转组织：同物料编码、同附件项次的多行各自留在原行。"""
    a = w.org(uid("O")[:10])
    b = w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, a, "C1", pi, ("M1", 3), ("M1", 4))
    ok(w.bind_pi(pi, w.rule(P())))
    w.generate(pi)
    w.allocate(pi)
    t = ok(org_direct(w, a, pi, bill, b, to_material=None))
    assert t["qty"] == 7 and t["to_seq"] is None
    rows = sql.all("SELECT factory_code, bill_seq, COUNT(*) n FROM sn_item WHERE bill_no = %s GROUP BY 1, 2", bill)
    assert {(r["factory_code"], r["bill_seq"], r["n"]) for r in rows} == {(b, 1, 3), (b, 2, 4)}


def test_org_transfer_to_other_bill_moves_counts(w, api, sql):
    a, pi, bill = setup(w, qty=3, mes=False)
    b = w.org(uid("O")[:10])
    w.allocate(pi)
    tgt = uid("MO")
    w.order(tgt, b, "C9", pi, ("M1", 3, "100"))
    ok(org_direct(w, a, pi, bill, b, to_bill=tgt))
    rows = sql.all("SELECT factory_code, bill_no, customer_code, status FROM sn_item WHERE pi_no = %s", pi)
    assert {tuple(r.values()) for r in rows} == {(b, tgt, "C9", "ALLOCATED")}
    gc = {r["bill_no"]: r for r in sql.all("SELECT * FROM sn_line_count WHERE bill_no IN (%s, %s)", bill, tgt)}
    assert (gc[bill]["gen_count"], gc[tgt]["gen_count"], gc[tgt]["alloc_count"]) == (0, 3, 3)


def test_sources_lists_bills_and_materials(w, api):
    a, pi, bill = setup(w, qty=3, mes=False)
    w.allocate(pi)
    r = ok(api.get(f"/api/transfers/sources?kind=ORG&pi={pi}&factory_code={a}", w.admin))
    assert r["bills"] == [
        {
            "bill_no": bill,
            "qty": 3,
            "materials": [{"material_code": "M1", "attach_no": "1", "qty": 3}],
            "rows": [
                {
                    "material_code": "M1",
                    "attach_no": "1",
                    "factory_code": a,
                    "qty": 3,
                    "customers": ["C1"],
                    "attach_nos": r["bills"][0]["rows"][0]["attach_nos"],
                    "lengths": ["100"],
                    "seqs": [1],
                    # 号带不带 SN2（2026-12-30 双 SN 按物料行设 SN2，转移弹窗提前置灰用）：单 SN 的 PI 为空
                    "sn2s": [],
                }
            ],
        }
    ]
    assert ok(api.get(f"/api/transfers/sources?kind=AUTO&pi={pi}", w.admin))["bills"] == r["bills"]
    op = w.user(emp("F"), "operator", w.org(uid("O")[:10]))
    assert ok(api.get(f"/api/transfers/sources?kind=ORG&pi={pi}", op))["bills"] == [], "操作员只看授权组织"
    assert ok(api.get(f"/api/transfers/sources?kind=BILL&pi={pi}", op))["bills"] == [], "转单来源也只看授权组织"
    assert ok(api.get(f"/api/orders/targets?pi={pi}", op))[0]["bill_no"] == bill, "转入目标不限授权组织"
    own = w.user(emp("F"), "operator", a)
    assert ok(api.get(f"/api/transfers/sources?kind=BILL&pi={pi}", own))["bills"][0]["qty"] == 3


def auto_body(factory, pi, bill, to_bill, to_factory, scope="BILL", to_material="M1", reason="转移", **kw):
    """新建转移统一入口：来源（生产组织 + PI + 单据 + 范围）与目标，不带类型。"""
    return m(
        factory_code=factory,
        pi_no=pi,
        bill_no=bill,
        scope=scope,
        to_pi=pi,
        to_bill=to_bill,
        to_factory=to_factory,
        to_material=to_material,
        reason=reason,
        **kw,
    )


def test_auto_kind_decided_by_target(w, api, sql):
    """页面不区分转单、转组织：换单据且组织取目标单据的 → 转单；换了组织或同一单据 → 转组织。"""
    a, pi, src = setup(w, qty=4, mes=False)
    w.allocate(pi)
    b = w.org(uid("O")[:10])
    tgt = uid("MO")
    w.order(tgt, a, "C1", pi, ("M1", 4, "100"))
    kind = lambda body: ok(api.post("/api/transfers/preview", body, w.admin))["kind"]  # noqa: E731
    assert kind(auto_body(a, pi, src, tgt, a)) == "BILL"
    assert kind(auto_body(a, pi, src, tgt, b)) == "ORG", "目标组织与目标单据不同"
    assert kind(auto_body(a, pi, src, src, b)) == "ORG", "同一单据内换组织"
    assert api.post("/api/transfers", auto_body(a, pi, src, src, a), w.admin).code == "TR_SAME_TARGET"
    r = ok(api.post("/api/transfers", auto_body(a, pi, src, tgt, a, reason="拆单"), w.admin))
    assert r["kind"] == "BILL" and r["doc"]["qty"] == 4 and r["doc"]["reason"] == "拆单"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND factory_code = %s", tgt, a) == 4
    r = ok(api.post("/api/transfers", auto_body(a, pi, tgt, tgt, b), w.admin))
    assert r["kind"] == "ORG" and r["doc"]["from_factory"] == a and r["doc"]["to_factory"] == b
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND factory_code = %s", tgt, b) == 4
    kinds = [x["kind"] for x in ok(api.get(f"/api/transfers?pi={pi}", w.admin))["items"]]
    assert sorted(kinds) == ["BILL", "ORG"]


def test_auto_bill_kind_only_takes_source_org_and_operator_needs_item_org_only(w, api, sql):
    """转单指定了来源生产组织时只取该组织的号；普通操作员只须号所在组织在授权范围内（不再要求来源单据的组织）。"""
    a, pi, src = setup(w, qty=4, mes=False)
    w.allocate(pi)
    b = w.org(uid("O")[:10])
    ok(org_direct(w, a, pi, src, b, scope="RANGE", material_code="M1", **_first_two(sql, src)))
    tgt = uid("MO")
    w.order(tgt, a, "C1", pi, ("M1", 4, "100"))
    op_b = w.user(emp("F"), "operator", b)
    pre = ok(api.post("/api/transfers/preview", auto_body(b, pi, src, tgt, a), op_b))
    assert (pre["kind"], pre["total"]) == ("BILL", 2), "只取来源组织 B 的 2 枚"
    r = ok(api.post("/api/transfers", auto_body(b, pi, src, tgt, a), op_b))
    assert r["kind"] == "BILL" and r["doc"]["qty"] == 2
    left = sql.all("SELECT factory_code, bill_no FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)
    assert [tuple(x.values()) for x in left] == [(a, tgt), (a, tgt), (a, src), (a, src)]
    assert api.post("/api/transfers", auto_body(a, pi, src, tgt, a), op_b).code == "FACTORY_FORBIDDEN"


def _first_two(sql, bill):
    rows = sql.all("SELECT sn FROM sn_item WHERE bill_no = %s ORDER BY seq_dec LIMIT 2", bill)
    return {"start_sn": rows[0]["sn"], "end_sn": rows[1]["sn"]}


def test_locate_by_sn_bill_and_pi(w, api, sql):
    a, pi, bill = setup(w, qty=2, mes=False)
    sn = sql.all("SELECT sn FROM sn_item WHERE bill_no = %s ORDER BY seq_dec", bill)[0]["sn"]
    assert api.get(f"/api/transfers/locate?q={sn}", w.admin).code == "TR_SN_NOT_TRANSFERABLE", "待分配的号不能转"
    assert api.get(f"/api/transfers/locate?q={bill}", w.admin).code == "TR_LOCATE_NOT_FOUND"
    w.allocate(pi)
    r = ok(api.get(f"/api/transfers/locate?q={sn}", w.admin)).body
    assert r == {
        "by": "SN",
        "pi": pi,
        "bill_no": bill,
        "material_code": "M1",
        "attach_no": "1",
        "factory_code": a,
        "sn": sn,
    }
    assert ok(api.get(f"/api/transfers/locate?q={bill}", w.admin)).body == {"by": "BILL", "pi": pi, "bill_no": bill}
    assert ok(api.get(f"/api/transfers/locate?q={pi}", w.admin)).body == {"by": "PI", "pi": pi}
    assert api.get("/api/transfers/locate?q=NOPE-404", w.admin).code == "TR_LOCATE_NOT_FOUND"
    outsider = w.user(emp("F"), "operator", w.org(uid("O")[:10]))
    assert api.get(f"/api/transfers/locate?q={sn}", outsider).code == "TR_LOCATE_NOT_FOUND", "只查授权组织"


def test_same_org_bill_transfer_reassigns_pushed(w, api, sql):
    org, pi, src = setup(w, qty=3)
    w.allocate(pi)
    w.push()
    tgt, t9 = uid("MO"), uid("MO")
    w.order(t9, org, "C1", pi, ("M1", 3, "100", "T9"))
    w.order(tgt, org, "C1", pi, ("M1", 3, "100", "1"))
    r = api.post("/api/transfers/bill", bill_body(pi, src, t9, org, reason="整单作废"), w.admin)
    assert r.code == "TR_TARGET_LINE_NOT_MATCH", "目标行附件项次不同，不能转"
    ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, org, reason="整单作废"), w.admin))
    rows = sql.all("SELECT status, push_type, rev, bill_no FROM sn_item WHERE pi_no = %s", pi)
    assert {(r["status"], r["push_type"], r["rev"], r["bill_no"]) for r in rows} == {("TO_PUSH", "REASSIGN", 2, tgt)}
    w.push()
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND status = 'PUSHED'", pi) == 3
    sn = rows and sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s LIMIT 1", pi)
    assert MES.store[org][sn]["billNo"] == tgt and MES.store[org][sn]["rev"] == 2
    assert MES.store[org][sn]["batchType"] == "SAME_ORG_TRANSFER"
    # 附件项次跟着号走（只能转到附件项次相同的行）
    assert MES.store[org][sn]["attachNo"] == "1"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND attach_no = '1'", pi) == 3


def test_only_allocated_sns_can_be_transferred(w, api, sql):
    """只有分配成功的号才能转移：待分配的号转单、转组织都列为不可转；分配后照常转（转单到别的组织的单据随目标组织）。"""
    org, pi, src = setup(w, qty=2, mes=False)
    other = w.org(uid("O")[:10])
    t1, t2 = uid("MO"), uid("MO")
    w.order(t1, org, "C1", pi, ("M1", 2, "200"))
    assert api.post("/api/transfers/bill", bill_body(pi, src, t1, org), w.admin).code == "TR_LENGTH_MISMATCH"
    w.order(t2, other, "C1", pi, ("M1", 2, "100"))
    pre = ok(api.post("/api/transfers/bill/preview", bill_body(pi, src, t2, other), w.admin))
    assert (pre["total"], pre["transferable"], pre["blocked"]) == (2, 0, {"PENDING_ALLOC": 2})
    r = api.post("/api/transfers/bill", bill_body(pi, src, t2, other), w.admin)
    assert r.code == "TR_FROZEN" and "只有分配成功的号才能转移" in r.body["message"]
    one = sql.scalar("SELECT sn FROM sn_item WHERE bill_no = %s ORDER BY seq_dec LIMIT 1", src)
    rng = bill_body(pi, src, t2, other, scope="RANGE", material_code="M1", start_sn=one)
    assert api.post("/api/transfers/bill", rng, w.admin).code == "TR_SN_NOT_TRANSFERABLE"
    assert ok(api.get(f"/api/transfers/sources?kind=BILL&pi={pi}", w.admin))["bills"] == [], "来源候选不含待分配的号"
    assert sql.count("SELECT COUNT(*) FROM sn_bill_transfer WHERE from_bill = %s", src) == 0
    w.allocate(pi)
    ok(api.post("/api/transfers/bill", bill_body(pi, src, t2, other), w.admin))
    rows = sql.all("SELECT factory_code, status FROM sn_item WHERE bill_no = %s", t2)
    assert [tuple(x.values()) for x in rows] == [(other, "ALLOCATED")] * 2, "转单到别的组织的单据随目标组织"


def test_split_bill_across_orgs_transfer_out_header_per_source_org(w, api, sql):
    """拆单：原单拆成本组织新单和别的组织新单，分两次转单（每次一个目标单据、一个转入组织）。
    同组织那次不发转出；跨组织那次按 MES 持有组织分别给各来源 MES 发转出，每批批次头 toOrgCode 都是转入组织。"""
    a, pi, src = setup(w, qty=6)
    b, c = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    w.enable_mes(b)
    w.enable_mes(c)
    w.allocate(pi)
    w.push()
    sns = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec", pi)]
    # 原单的号已分在两个组织：后 2 枚先转组织到 c（单据不变），由 MES-C 持有
    ok(org_direct(w, a, pi, src, c, scope="RANGE", material_code="M1", start_sn=sns[4], end_sn=sns[5]))
    w.push()

    def outs() -> list[dict]:
        rows = sql.all(
            "SELECT * FROM sn_delivery_batch WHERE pi_no = %s AND batch_type = 'TRANSFER_OUT' ORDER BY id", pi
        )
        return [{**r, "body": gzip_json(r["body_gz"])} for r in rows]

    assert [(x["factory_code"], x["body"]["toOrgCode"]) for x in outs()] == [(a, c)]
    # 拆单 1：前 2 枚转到本组织新单 V2，不发转出；改挂批次头 toOrgCode 为 null
    v2, v3 = uid("MO"), uid("MO")
    w.order(v2, a, "C1", pi, ("M1", 2, "100"))
    w.order(v3, b, "C1", pi, ("M1", 4, "100"))
    rng = {"scope": "RANGE", "material_code": "M1", "start_sn": sns[0], "end_sn": sns[1]}
    t1 = ok(api.post("/api/transfers/bill", bill_body(pi, src, v2, a, **rng), w.admin))
    assert t1["mode"] == "SPLIT" and t1["qty"] == 2
    w.push()
    assert len(outs()) == 1
    assert MES.store[a][sns[0]]["billNo"] == v2 and MES.store[a][sns[0]]["batchType"] == "SAME_ORG_TRANSFER"
    same = next(x["batch"] for x in MES.received if x["batch"]["batchType"] == "SAME_ORG_TRANSFER")
    assert same["toOrgCode"] is None
    # 拆单 2：原单剩下的号（a 持有 2 枚、c 持有 2 枚）转到组织 b 的新单 V3：给 a、c 各发一批转出
    t2 = ok(api.post("/api/transfers/bill", bill_body(pi, src, v3, b, scope="MATERIAL", material_code="M1"), w.admin))
    assert t2["mode"] == "SPLIT" and t2["qty"] == 4
    w.push()
    new = outs()[1:]
    assert sorted((x["factory_code"], x["body"]["toOrgCode"], x["transfer_doc_no"]) for x in new) == sorted(
        [(a, b, t2["transfer_no"]), (c, b, t2["transfer_no"])]
    )
    assert {x["factory_code"]: {i["sn"] for i in x["body"]["items"]} for x in new} == {
        a: {sns[2], sns[3]},
        c: {sns[4], sns[5]},
    }
    assert all("toOrgCode" not in i for x in new for i in x["body"]["items"]), "转入组织只在批次头"
    assert all(MES.store[a][s]["transferredOut"] and MES.store[a][s]["toOrgCode"] == b for s in sns[2:4])
    assert all(MES.store[c][s]["transferredOut"] and MES.store[c][s]["toOrgCode"] == b for s in sns[4:6])
    assert all(MES.store[b][s]["billNo"] == v3 and not MES.store[b][s]["transferredOut"] for s in sns[2:6])
    got = [x["batch"] for x in MES.received if x["org"] == b and x["batch"]["batchType"] != "PING"]
    assert got and all(x["toOrgCode"] is None for x in got), "转入方的交付批次 toOrgCode 为 null"


def test_bill_transfer_from_reversed_bill_releases(w, api, sql):
    org, pi, src = setup(w, qty=2, mes=False)
    w.allocate(pi)
    w.touch(src, status="D")
    w.compare()
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND suspend = 'REVERSAL'", src) == 2
    tgt = uid("MO")
    w.order(tgt, org, "C1", pi, ("M1", 2))
    ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, org, reason="作废转单"), w.admin))
    assert (
        sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND suspend IS NULL AND status = 'ALLOCATED'", tgt)
        == 2
    )
    op = w.user(emp("F"), "operator", org)
    rows = ok(api.get(f"/api/export/bills?q={tgt}", op))["items"]
    assert [(r["bill_no"], r["qty"], r["suspended"]) for r in rows] == [(tgt, 2, 0)]


def test_bill_list_and_items(w, api):
    org, pi, src = setup(w, qty=1, mes=False)
    w.allocate(pi)
    tgt = uid("MO")
    w.order(tgt, org, "C1", pi, ("M1", 1))
    t = ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, org), w.admin))
    lst = ok(api.get(f"/api/transfers/bill?bill_no={src}", w.admin))["items"]
    assert lst[0]["transfer_no"] == t["transfer_no"] and lst[0]["mode"] == "VOID"
    items = ok(api.get(f"/api/transfers/bill/{t['id']}/items", w.admin))["items"]
    assert items[0]["from_bill"] == src and items[0]["to_bill"] == tgt and items[0]["to_rev"] == 2
    assert BILLS[tgt]["BillNo"] == tgt


def test_operator_bill_transfer_target_unrestricted_reason_required(w, api, sql):
    """普通操作员转单：来源单据、号所在组织须授权，目标单据的组织不限；原因必填。
    来源或目标组织的操作员都能在列表和详情里看到。"""
    a, pi, src = setup(w, qty=2, mes=False)
    w.allocate(pi)
    b = w.org(uid("O")[:10])
    tgt = uid("MO")
    w.order(tgt, b, "C1", pi, ("M1", 2))
    op = w.user(emp("F"), "operator", a)
    assert api.post("/api/transfers/bill", bill_body(pi, src, tgt, b, reason=" "), op).code == "REASON_REQUIRED"
    t = ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, b), op))
    assert t["qty"] == 2 and t["reason"] == "转单"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND factory_code = %s", tgt, b) == 2
    mine = ok(api.get(f"/api/transfers?kind=BILL&pi={pi}", op))["items"]
    assert [x["transfer_no"] for x in mine] == [t["transfer_no"]]
    op_b = w.user(emp("F"), "operator", b)
    assert ok(api.get(f"/api/transfers/bill/{t['id']}", op_b))["transfer_no"] == t["transfer_no"]
    assert [x["transfer_no"] for x in ok(api.get(f"/api/transfers/bill?pi={pi}", op_b))["items"]] == [t["transfer_no"]]
    outsider = w.user(emp("F"), "operator", w.org(uid("O")[:10]))
    assert api.get(f"/api/transfers/bill/{t['id']}", outsider).code == "FACTORY_FORBIDDEN"
    assert ok(api.get(f"/api/transfers/bill?pi={pi}", outsider))["items"] == []
    # 来源不在授权范围内仍被拒绝
    assert api.post("/api/transfers/bill", bill_body(pi, tgt, src, a), outsider).code == "FACTORY_FORBIDDEN"


def test_bill_transfer_view_respects_read_scope(w, api):
    org, pi, src = setup(w, qty=1, mes=False)
    w.allocate(pi)
    tgt = uid("MO")
    w.order(tgt, org, "C1", pi, ("M1", 1))
    t = ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, org), w.admin))
    own = w.user(emp("F"), "operator", org)
    other = w.user(emp("F"), "operator", w.org(uid("O")[:10]))
    assert ok(api.get(f"/api/transfers/bill/{t['id']}/items", own))["total"] == 1
    assert api.get(f"/api/transfers/bill/{t['id']}", other).code == "FACTORY_FORBIDDEN"
    assert api.get(f"/api/transfers/bill/{t['id']}/items", other).code == "FACTORY_FORBIDDEN"


def test_all_list_merges_bill_and_org(w, api, sql):
    """记录页：转单与转组织合在一张表，新的在前；按类型筛选；都直接生效。"""
    org, pi, src = setup(w, qty=2, mes=False)
    tgt = uid("MO")
    w.order(tgt, org, "C1", pi, ("M1", 2))
    w.allocate(pi)
    bt = ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, org), w.admin))
    # 同一秒建的两张单：建单时间带毫秒，先后照样分得清（两张表的 id 各自递增，不能用来比）。
    # 转单的 id 拨到比转组织单大得多，确认排序不靠 id
    sql.exec("UPDATE sn_bill_transfer SET id = id + 1000000 WHERE id = %s", bt["id"])
    op = w.user(emp("F"), "operator", org)
    ot = ok(api.post("/api/transfers/org/direct", org_body(None, pi, tgt, w.org(uid("O")[:10])), op))

    lst = ok(api.get(f"/api/transfers?pi={pi}", w.admin))
    assert [(x["kind"], x["transfer_no"]) for x in lst["items"]] == [
        ("ORG", ot["transfer_no"]),
        ("BILL", bt["transfer_no"]),
    ]
    assert lst["total"] == 2 and "pending" not in lst.body
    assert {x["status"] for x in lst["items"]} == {"APPROVED"} and lst["items"][1]["to_bill"] == tgt
    assert [x["kind"] for x in ok(api.get(f"/api/transfers?pi={pi}&kind=ORG", w.admin))["items"]] == ["ORG"]
    assert [x["kind"] for x in ok(api.get(f"/api/transfers?pi={pi}&kind=BILL", w.admin))["items"]] == ["BILL"]
    mine = ok(api.get(f"/api/transfers?pi={pi}", op))["items"]
    assert {x["kind"]: x["direction"] for x in mine} == {"ORG": "OUT", "BILL": ""}


def test_void_transfer_out_rebuilds_and_delivers(w, sql):
    """9.2-15：转出批次作废后按原明细重建新的转出批次并送达；作废的转出批次不能再取回。"""
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    MES.behavior[a] = lambda batch, h: (503, {"code": "X"})
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    xo = sql.one("SELECT * FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT'")
    assert xo["result"] == "UNCONFIRMED"
    ok(
        w.api.post(
            f"/api/delivery/batches/{xo['batch_no']}/void", m(reason="MES 停机", basis="书面确认未处理"), w.admin
        )
    )
    MES.behavior.pop(a)
    w.push()
    rows = sql.all("SELECT * FROM sn_delivery_batch WHERE batch_type = 'TRANSFER_OUT' ORDER BY id")
    assert [(r["result"], r["qty"]) for r in rows] == [("VOIDED", 2), ("SUCCESS", 2)]
    assert rows[1]["rebuilt_from"] == xo["batch_no"]
    # 重建的转出批次明细与原批次相同（同一结构，带转出前的挂靠），批次头转入组织不变
    old, new = (gzip_json(r["body_gz"]) for r in rows)
    lengths = {r["sn"]: r["length_text"] for r in sql.all("SELECT sn, length_text FROM sn_item WHERE pi_no = %s", pi)}
    assert new["items"] == old["items"] and all(x["length"] == lengths[x["sn"]] for x in new["items"])
    assert new["toOrgCode"] == old["toOrgCode"] == b
    sns = [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s", pi)]
    assert all(MES.store[a][s]["transferredOut"] and MES.store[a][s]["toOrgCode"] == b for s in sns)
    ta, _ = w.mes_account(a)
    assert w.mes_next(ta, batchNo=xo["batch_no"]).code == "BATCH_VOIDED"


def test_batch_type_new_when_mes_never_held_before_transfer(w, api, sql):
    """号已分配、还在号池排队（MES 没收到）时转移：对 MES 仍是首次下发（batchType = NEW），原组织也不收转出。"""
    a, pi, src = setup(w, qty=2)
    w.allocate(pi)
    # 同组织转单：MES 还没收到
    tgt = uid("MO")
    w.order(tgt, a, "C1", pi, ("M1", 2))
    ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, a), w.admin))
    w.push()
    assert {x["batch"]["batchType"] for x in MES.received if x["org"] == a} - {"PING"} == {"NEW"}
    # 推送后再转组织到 B：A 的 MES 已持有 → 跨组织转入
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    ok(org_direct(w, a, pi, tgt, b))
    w.push()
    assert {x["batch"]["batchType"] for x in MES.received if x["org"] == b} - {"PING"} == {"TRANSFER_IN"}


def test_batch_type_new_for_cross_org_transfer_before_delivery(w, api, sql):
    a, pi, bill = setup(w, qty=2)
    w.allocate(pi)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    assert not [x for x in MES.received if x["org"] == a and x["batch"]["batchType"] != "PING"], (
        "原组织 MES 没收到过，不发转出"
    )
    assert {x["batch"]["batchType"] for x in MES.received if x["org"] == b} - {"PING"} == {"NEW"}


# ---------------------------------------------------------------- 转移交付批次（转移时当场建批）


def _doc_batches(sql, doc_no, out=False):
    """转移单当场建立的批次：交付类（默认）或转出。"""
    cond = "batch_type = 'TRANSFER_OUT'" if out else "batch_type <> 'TRANSFER_OUT'"
    return sql.all(f"SELECT * FROM sn_delivery_batch WHERE transfer_doc_no = %s AND {cond} ORDER BY id", doc_no)


def test_transfer_builds_dedicated_delivery_batches_split_by_batch_size(w, sql):
    """MES 已持有的号转组织：同一事务内给转入方建转移交付批次（记转移单号、按单批枚数拆分），不回号池。"""
    a, pi, bill = setup(w, qty=5)
    b = w.org(uid("O")[:10])
    w.enable_mes(b, batch_size=2)
    w.allocate(pi)
    w.push()
    t = ok(org_direct(w, a, pi, bill, b))
    rows = _doc_batches(sql, t["transfer_no"])
    assert [(r["factory_code"], r["pi_no"], r["qty"], r["source"], r["transfer_kind"]) for r in rows] == [
        (b, pi, 2, "PUSH", "ORG_TRANSFER"),
        (b, pi, 2, "PUSH", "ORG_TRANSFER"),
        (b, pi, 1, "PUSH", "ORG_TRANSFER"),
    ]
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND delivery_batch_no IS NULL", pi) == 0
    # 转移单详情列出转入方的批次
    dv = t["deliveries"]
    assert [(x["factory_code"], sorted(x["batches"])) for x in dv] == [(b, sorted(r["batch_no"] for r in rows))]
    w.push()
    got = [x["batch"] for x in MES.received if x["org"] == b and x["batch"]["batchType"] != "PING"]
    assert sorted(x["batchNo"] for x in got) == sorted(r["batch_no"] for r in rows)
    assert {x["batchType"] for x in got} == {"TRANSFER_IN"} and {r["batch_type"] for r in rows} == {"TRANSFER_IN"}
    assert (
        sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND status = 'PUSHED' AND mes_holder = %s", pi, b) == 5
    )


def test_transfer_batch_holds_only_mes_held_sns_one_type_each(w, api, sql):
    """一张转单里有 MES 已持有和未持有的号：已持有的当场建 SAME_ORG_TRANSFER 批次，未持有的回号池建 NEW 批次。"""
    a, pi, src = setup(w, qty=4)
    w.allocate(pi)
    held = [r["id"] for r in sql.all("SELECT id FROM sn_item WHERE pi_no = %s ORDER BY seq_dec LIMIT 2", pi)]
    sql.exec(
        f"UPDATE sn_item SET status = 'PUSHED', mes_holder = %s WHERE id IN ({','.join(['%s'] * len(held))})",
        a,
        *held,
    )
    mark_bill_stat(sql)
    tgt = uid("MO")
    w.order(tgt, a, "C1", pi, ("M1", 4))
    t = ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, a), w.admin))
    rows = _doc_batches(sql, t["transfer_no"])
    assert [(r["qty"], r["transfer_kind"]) for r in rows] == [(2, "BILL_TRANSFER")]
    in_batch = sql.all("SELECT id FROM sn_item WHERE delivery_batch_no = %s ORDER BY id", rows[0]["batch_no"])
    assert [r["id"] for r in in_batch] == sorted(held)
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND delivery_batch_no IS NULL", tgt) == 2
    w.push()
    got = {x["batch"]["batchNo"]: x["batch"] for x in MES.received if x["org"] == a}
    assert got[rows[0]["batch_no"]]["batchType"] == "SAME_ORG_TRANSFER"
    pool = [x for no, x in got.items() if no != rows[0]["batch_no"] and x["batchType"] != "PING"]
    assert [(x["batchType"], len(x["items"])) for x in pool] == [("NEW", 2)]


def test_transfer_into_suspended_bill_keeps_held_sns_in_pool(w, api, sql):
    """目标单据暂停交付：先按目标单据重算暂停标记，MES 已持有的号不建转移交付批次，留在号池等解除暂停。"""
    a, pi, src = setup(w, qty=2)
    w.allocate(pi)
    w.push()
    tgt = uid("MO")
    w.order(tgt, a, "C1", pi, ("M1", 2))
    # 目标单据已有台账且订单变更待确认（暂停交付）
    sql.exec(
        "INSERT INTO sn_bill_ledger(bill_no, pi, customer_code, org_code, org_name, suspend, created_at, updated_at) "
        "VALUES (%s, %s, 'C1', %s, %s, 'CHANGE', NOW(), NOW())",
        tgt,
        pi,
        a,
        a,
    )
    t = ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, a), w.admin))
    assert _doc_batches(sql, t["transfer_no"]) == []
    rows = sql.all("SELECT status, suspend, delivery_batch_no FROM sn_item WHERE bill_no = %s", tgt)
    assert {(r["status"], r["suspend"], r["delivery_batch_no"]) for r in rows} == {("TO_PUSH", "CHANGE", None)}


def test_void_transfer_delivery_batch_rebuilds_instead_of_returning_to_pool(w, sql):
    """转移交付批次作废：按原号重建新的转移交付批次（同 rev、同内容指纹），不回号池。"""
    a, pi, bill = setup(w, qty=3)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    MES.set_fault(b, {"mode": "reject", "message": "停线"})
    t = ok(org_direct(w, a, pi, bill, b))
    w.push()
    old = _doc_batches(sql, t["transfer_no"])[0]
    assert (old["result"], old["voidable"]) == ("FAILED", 1)
    MES.clear_fault(b)
    r = ok(w.api.post(f"/api/delivery/batches/{old['batch_no']}/void", m(reason="整批退回", basis="MES 确认"), w.admin))
    rows = _doc_batches(sql, t["transfer_no"])
    assert [x["result"] for x in rows] == ["VOIDED", "UNCONFIRMED"]
    new = rows[1]
    assert r["rebuilt"] == [new["batch_no"]] and new["rebuilt_from"] == old["batch_no"]
    assert rows[0]["rebuilt_to"] == new["batch_no"]
    assert new["items_digest"] == old["items_digest"] and new["qty"] == 3
    assert (
        sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND delivery_batch_no = %s", pi, new["batch_no"]) == 3
    )
    w.push()
    assert sql.one("SELECT result FROM sn_delivery_batch WHERE id = %s", new["id"])["result"] == "SUCCESS"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder = %s AND rev = 2", pi, b) == 3


def test_transfer_to_non_mes_or_never_held_builds_no_delivery_batch(w, api, sql):
    """转入方未对接 MES、或 MES 从未持有：不建转移交付批次。"""
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    w.allocate(pi)
    w.push()
    t = ok(org_direct(w, a, pi, bill, b))
    assert _doc_batches(sql, t["transfer_no"]) == [] and len(_doc_batches(sql, t["transfer_no"], out=True)) == 1
    a2, pi2, bill2 = setup(w, qty=2)
    c = w.org(uid("O")[:10])
    w.enable_mes(c)
    w.allocate(pi2)
    t2 = ok(org_direct(w, a2, pi2, bill2, c))
    assert _doc_batches(sql, t2["transfer_no"]) == []


def test_void_transfer_delivery_batch_keeps_suspended_sns_in_pool(w, sql):
    """转移交付批次未确认期间目标单据暂停交付，作废后不重建：号回号池并暂停，解除后照常交付。"""
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    MES.set_fault(b, {"mode": "reject"})
    t = ok(org_direct(w, a, pi, bill, b))
    w.push()
    old = _doc_batches(sql, t["transfer_no"])[0]
    MES.clear_fault(b)
    assert sql.exec("UPDATE sn_bill_ledger SET suspend = 'CHANGE' WHERE bill_no = %s", bill) == 1
    r = ok(w.api.post(f"/api/delivery/batches/{old['batch_no']}/void", m(reason="整批退回", basis="MES 确认"), w.admin))
    assert r["rebuilt"] == [] and [x["result"] for x in _doc_batches(sql, t["transfer_no"])] == ["VOIDED"]
    rows = sql.all("SELECT suspend, delivery_batch_no FROM sn_item WHERE pi_no = %s", pi)
    assert {(x["suspend"], x["delivery_batch_no"]) for x in rows} == {("CHANGE", None)}


def test_cross_pi_transfer_first_push_rejected_pull_by_target_pi_or_bill(w, api, sql):
    """跨 PI 转单后首次推送即被 MES 整批退回（MES 还没有目标 PI，不登记批次号）：MES 没有批次号，按目标 PI、单据
    或不限范围取批都能取到这一批；MES 再退回后剩余枚数不含它，不会被引着反复拉。"""
    org, pi, src = setup(w, qty=3)
    w.allocate(pi)
    w.push()
    pi2, tgt = uid("PI"), uid("MO")
    w.order(tgt, org, "C1", pi2, ("M1", 3, "100"))
    MES.pis[org] = {pi}
    ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, org, to_pi=pi2), w.admin))
    w.push()
    b = sql.one("SELECT * FROM sn_delivery_batch WHERE pi_no = %s", pi2)
    assert (b["batch_type"], b["result"], b["fail_code"]) == ("SAME_ORG_TRANSFER", "FAILED", "REJECTED")
    assert b["batch_no"] not in MES.batches.get(org, {}), "整批退回不登记批次号"
    tok, _ = w.mes_account(org)
    for kw in ({"pi": pi2}, {"billNo": tgt}, {"pi": pi2, "billNo": tgt}, {}):
        r = ok(w.mes_next(tok, **kw))
        assert r["batch"]["batchNo"] == b["batch_no"] and r["remaining"] == 0, kw
    # MES 仍没有目标 PI，再次退回：仍可取到，剩余 0
    ok(w.mes_receipt(tok, MES.process(org, r["batch"])))
    assert sql.scalar("SELECT result FROM sn_delivery_batch WHERE id = %s", b["id"]) == "FAILED"
    r = ok(w.mes_next(tok, pi=pi2))
    assert r["batch"]["batchNo"] == b["batch_no"] and r["remaining"] == 0
    MES.pis[org].add(pi2)
    rc = ok(w.mes_receipt(tok, MES.process(org, r["batch"])))
    assert (rc["batchResult"], rc["firstConfirmation"]) == ("SUCCESS", True)
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND status = 'PUSHED'", pi2) == 3
    assert ok(w.mes_next(tok, pi=pi2)).code == "NO_BATCH"


def test_batch_type_follows_source_org_holding_on_chained_cross_org_transfer(w, sql):
    """跨组织转移按「转出组织的 MES 是否已持有」定批次类型（对接说明 1.3）：A 已持有 → 转到未对接 MES 的 B
    （A 收转出）→ 再从 B 转走时 B 没有持有，转入方收首次下发 NEW；转回 A 也不是同组织转移（A 已标「已转走」）。"""
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    c = w.org(uid("O")[:10])
    w.enable_mes(c)
    w.allocate(pi)
    w.push()
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    assert (
        sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND status = 'ALLOCATED' AND factory_code = %s", pi, b)
        == 2
    )
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND mes_holder IS NULL", pi) == 2, "A 已确认转出"
    # B（未对接、没有持有）→ A：A 收到的是首次下发，不是同组织转移
    MES.received.clear()
    ok(org_direct(w, b, pi, bill, a))
    w.push()
    got = [x["batch"]["batchType"] for x in MES.received if x["org"] == a and x["batch"]["batchType"] != "PING"]
    assert got == ["NEW"]
    sn = sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s LIMIT 1", pi)
    assert MES.store[a][sn]["rev"] == 3 and not MES.store[a][sn]["transferredOut"]


def test_batch_type_new_when_source_org_never_held_after_paused_transfer_in(w, sql):
    """A 已持有 → 转到 B 的暂停单据（转入批次没建，留在号池）→ A 确认转出后再从 B 转到 C：B 没有持有，C 收 NEW。"""
    a, pi, bill = setup(w, qty=2)
    b, c = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    w.enable_mes(b)
    w.enable_mes(c)
    w.allocate(pi)
    w.push()
    sql.exec("UPDATE sn_bill_ledger SET suspend = 'CHANGE' WHERE bill_no = %s", bill)
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    rows = sql.all("SELECT status, delivery_batch_no, mes_holder FROM sn_item WHERE pi_no = %s", pi)
    assert {(r["status"], r["delivery_batch_no"], r["mes_holder"]) for r in rows} == {("TO_PUSH", None, None)}
    MES.received.clear()
    ok(org_direct(w, b, pi, bill, c))
    sql.exec("UPDATE sn_bill_ledger SET suspend = NULL WHERE bill_no = %s", bill)
    from app.modules.order.services import changes

    changes.refresh_items([bill])
    ok(w.api.post("/api/delivery/resume", m(factory_code=c, key=pi), w.admin))
    w.push()
    got = {x["batch"]["batchType"] for x in MES.received if x["org"] == c} - {"PING"}
    assert got == {"NEW"}
    assert not [x for x in MES.received if x["org"] == b and x["batch"]["batchType"] != "PING"], "B 没有持有，不收转出"


def test_same_org_transfer_keeps_pending_transfer_in_type(w, api, sql):
    """转入方暂停期间还没下发的跨组织转入号，在转入组织内再转单：B 仍没有持有，保留与 A 的转出成对的 TRANSFER_IN。"""
    a, pi, bill = setup(w, qty=2)
    b = w.org(uid("O")[:10])
    w.enable_mes(b)
    w.allocate(pi)
    w.push()
    sql.exec("UPDATE sn_bill_ledger SET suspend = 'CHANGE' WHERE bill_no = %s", bill)
    ok(org_direct(w, a, pi, bill, b))
    w.push()
    tgt = uid("MO")
    w.order(tgt, b, "C1", pi, ("M1", 2))
    MES.received.clear()
    ok(api.post("/api/transfers/bill", bill_body(pi, bill, tgt, b), w.admin))
    w.push()
    got = {x["batch"]["batchType"] for x in MES.received if x["org"] == b} - {"PING"}
    assert got == {"TRANSFER_IN"}


def test_transfer_into_never_issued_bill_tracks_order_changes(w, api, sql):
    """转入的目标单据此前没生成、没导入过号（没有台账）：转移时建台账，之后目标单据在金蝶反审核、
    改 PI 等变更照常提醒并暂停未交付的号（否则号挂在没有台账的单据上，订单变更比对整张跳过）。"""
    a, pi, src = setup(w, qty=3, mes=False)
    w.allocate(pi)
    tgt = uid("MO")
    w.order(tgt, a, "C1", pi, ("M1", 5))
    assert sql.one("SELECT 1 FROM sn_bill_ledger WHERE bill_no = %s", tgt) is None
    ok(api.post("/api/transfers/bill", bill_body(pi, src, tgt, a), w.admin))
    led = sql.one("SELECT pi, org_code, customer_code, suspend FROM sn_bill_ledger WHERE bill_no = %s", tgt)
    assert led is not None and (led["pi"], led["org_code"], led["customer_code"], led["suspend"]) == (
        pi,
        a,
        "C1",
        None,
    )
    w.touch(tgt, status="D")
    w.compare()
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND suspend = 'REVERSAL'", tgt) == 3
