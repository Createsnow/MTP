"""登记管理 · 托号登记（模块 report，2026-12-17）：按装托单登记托号、托上的箱号段、托盘尺寸 / 材质 / 重量。

计算（pallet_calc，按《生产线装箱资料汇总》核对）：箱数由号段算、按每托箱数拆托（最后一托装余数）、
数量按每箱数量 / 总数量、托盘总重 = Σ（单箱毛重 × 箱数）+ 自重、体积、托号显示（序号 / 序号/总托数）、箱号重叠。
接口：托号在装托单内连续（接在最后 / 插在中间顺延 / 删后前移 / 挪位置 / 重排）、改起始托号整体重编、
预览不写库、幂等键、结单只读、版本冲突、批量改列、复制续装、导出；每步留操作痕迹；并发加托不撞号。
"""

from __future__ import annotations

import threading
from decimal import Decimal

import pytest
from conftest import m, ok, q, raw_conn, uid, xlsx_rows

from app.core.security import CurrentUser
from app.modules.report.services import pallet_calc as calc

BASE = "/api/report/pallet"


# ================================================================== 计算（不连库）


def test_calc_box_count_and_ranges():
    assert calc.box_count("01", "20") == 20
    assert calc.box_count("A14", "A32") == 19
    assert calc.box_count("001", "017") == 17
    assert calc.box_count("01", "") == 1 and calc.box_count("C1", None) == 1
    # 前缀不同、倒序、写不成号段的：算不出（手填箱数）
    assert calc.box_count("A1", "B3") is None
    assert calc.box_count("20", "01") is None
    assert calc.box_count("1 OF 2", None) is None
    assert calc.split_range_text("01-20") == ("01", "20")
    assert calc.split_range_text("A14-32") == ("A14", "A32")
    assert calc.split_range_text(" 1489 ~ 1512 ") == ("1489", "1512")
    assert calc.split_range_text("1 OF 2") == ("1 OF 2", "")
    assert calc.range_text("01", "01") == "01" and calc.range_text("01", "20") == "01-20"
    assert calc.shift_box("037", 8) == "045" and calc.shift_box("A14", 19) == "A33"


def test_calc_split_matches_packing_sheet():
    # 0527-1772：箱 01-979 每托 54 箱 → 19 托，最后一托 973-979 共 7 箱
    r = calc.split("01", "979", None, 54, 1)
    assert len(r) == 19 and r[0] == calc.Chunk("01", "54", 54, 54) and r[-1] == calc.Chunk("973", "979", 7, 7)
    # 0832-2402：箱 029-136 每托 8 箱 → 14 托，补零位数保持 3 位
    r = calc.split("029", "136", None, 8, 1)
    assert len(r) == 14 and (r[0].box_from, r[0].box_to) == ("029", "036") and r[-1] == calc.Chunk("133", "136", 4, 4)
    # 0527-1772 第二段：980-1228 每托 36 箱、每箱 6 个、总数 1490 → 最后一托 194（尾箱不满）
    r = calc.split("980", "1228", None, 36, 6, 1490)
    assert [c.qty for c in r] == [216] * 6 + [194] and r[-1].boxes == 33
    # 只给箱数；单箱一托不写结束箱号
    r = calc.split("A14", None, 3, 1)
    assert [(c.box_from, c.box_to, c.boxes) for c in r] == [("A14", "", 1), ("A15", "", 1), ("A16", "", 1)]
    for args, code in (
        (("X-1", None, 3, 1), "box_from"),
        (("01", "B9", None, 1), "box_to"),
        (("01", None, None, 1), "boxes"),
        (("01", "20", 19, 5), "boxes_mismatch"),
        (("01", "20", None, 0), "per_pallet"),
        (("1", "2000", None, 1), "too_many"),
        (("01", "20", None, 5, None, 100), "qty_per_box"),
        (("01", "20", None, 5, 10, 150), "qty_total"),
    ):
        with pytest.raises(calc.SplitError) as e:
            calc.split(*args)
        assert e.value.code == code, args


def test_calc_weight_size_label_overlap():
    D = Decimal
    # 装箱资料里的公式 =12.8*8+13
    w = calc.weigh([(8, D("12.8"))], D("13"), None)
    assert (w.boxes_kg, w.calc_kg, w.complete, w.final_kg, w.diff_kg) == (
        D("102.4"),
        D("115.4"),
        True,
        D("115.4"),
        None,
    )
    # 实称优先，给出与计算的差
    w = calc.weigh([(20, D("9.6"))], D("13"), D("205"))
    assert (w.calc_kg, w.final_kg, w.diff_kg) == (D("205.0"), D("205"), D("0"))
    # 缺单箱毛重或自重：算不全，没有实称时没有托盘总重
    w = calc.weigh([(8, None)], D("13"), None)
    assert w.complete is False and w.final_kg is None
    assert calc.weigh([(8, D("1"))], None, None).final_kg is None
    assert calc.kg("12.8") == D("12.800") and calc.kg(" ") is None and calc.kg_text(D("105.350")) == "105.35"
    for bad in ("abc", "-1", "100000", "NaN"):
        with pytest.raises(ValueError):
            calc.kg(bad)
    assert calc.norm_size("90 x 90 X 115CM") == "90*90*115" and calc.norm_size("内：38*38*28") == "内：38*38*28"
    assert calc.volume_m3("102*102*140") == D("1.457") and calc.volume_m3("?") is None
    assert calc.label("plain", 15, 0) == "15" and calc.label("total", 3, 104) == "3/104"
    assert calc.total_of(17, None) == 17 and calc.total_of(17, 23) == 23
    got = calc.overlaps(
        [
            (1, "ADT1", "P1", "01", "20"),
            (2, "ADT1", "P1", "15", "28"),
            (3, "ADT1", "P1", "29", "30"),
            (4, "ADT2", "P1", "01", "05"),
        ]
    )
    assert got == [{"order_no": "ADT1", "pi_no": "P1", "box": "15", "pallets": [1, 2]}]


# ================================================================== 接口


@pytest.fixture(autouse=True)
def _clean_pallet(app_client):
    """托号登记的表不在每个用例前清空的 SN 表里：本文件的用例各自从空表开始。"""
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_plt_line")
        cur.execute("DELETE FROM rpt_plt_pallet")
        cur.execute("DELETE FROM rpt_plt_group")
    yield


def _emp() -> str:
    return "P" + uid("").replace("-", "")[:10]


def _op(w):
    return w.user(_emp(), "operator", w.org(uid("O")[:10]))


def _group(api, tok, no="0832-2402 第1柜", **kw):
    return ok(api.post(BASE, m(group_no=no, **kw), tok))


def _nos(api, tok, gid):
    return [
        (p["pallet_no"], p["label"], [x["range"] for x in p["lines"]])
        for p in ok(api.get(f"{BASE}/{gid}", tok))["pallets"]
    ]


def _split(api, tok, gid, **kw):
    body = {"order_no": "ADT2026100701", "pi_no": "0832-2402-HKTM", "idem_key": uid("k"), **kw}
    return api.post(f"{BASE}/{gid}/pallets/split", body, tok)


def test_pallet_split_numbers_weights_any_account_with_trace(w, api, sql):
    op, aud = _op(w), w.user(_emp(), "auditor", w.org(uid("O")[:10]))
    g = _group(api, op, customer_code="0832", label_mode="total")
    gid = g["id"]
    assert (g["status"], g["start_no"], g["next_no"], g["pallets"]) == ("open", 1, 1, 0)
    assert api.post(BASE, m(group_no="0832-2402 第1柜"), aud).code == "REPORT_PLT_GROUP_EXISTS"

    # 预览：不写库，算出托号、箱数、数量、重量
    body = dict(box_from="029", box_to="136", per_pallet=8, qty_per_box=1, box_kg="12.8", tare_kg=13)
    pv = ok(_split(api, op, gid, dry_run=True, size_text="97x97x115", material="IPPC熏蒸托盘", **body))
    assert pv["dry_run"] is True and (pv["first"], pv["last"], pv["boxes"], pv["qty"]) == (1, 14, 108, 108)
    assert pv["pallets"][0]["label"] == "1/14" and pv["pallets"][0]["size_text"] == "97*97*115"
    assert (pv["pallets"][0]["final_kg"], pv["pallets"][-1]["final_kg"]) == (115.4, 64.2)
    assert sql.count("SELECT COUNT(*) FROM rpt_plt_pallet WHERE group_id = %s", gid) == 0

    # 生成（别的组织的审计员也能登记）：最后一托另填尺寸
    r = ok(_split(api, aud, gid, size_text="97*97*115", last_size_text="97*97*60", **body))
    assert r["duplicate"] is False and (r["first"], r["last"]) == (1, 14)
    assert r["pallets"][-1]["size_text"] == "97*97*60" and r["pallets"][-1]["lines"][0]["range"] == "133-136"
    # 接着拆下一段：托号接在最后
    r2 = ok(_split(api, op, gid, box_from="1312", boxes=16, per_pallet=8, qty_per_box=1, item_text="6"))
    assert (r2["first"], r2["last"]) == (15, 16)
    d = ok(api.get(f"{BASE}/{gid}", op))
    assert [p["label"] for p in d["pallets"]][:2] == ["1/16", "2/16"] and d["group"]["total"] == 16
    assert d["summary"]["pallets"] == 16 and d["summary"]["boxes"] == 124 and d["summary"]["gaps"] == []
    assert d["summary"]["kg_complete"] is False  # 第二段没填单箱毛重、自重
    assert {(x["pi_no"], x["boxes"]) for x in d["summary"]["by_pi"]} == {("0832-2402-HKTM", 124)}
    assert d["pallets"][0]["created_by"] != "" and d["pallets"][0]["created_name"]

    # 痕迹
    acts = sql.all(
        "SELECT action, bill_no, start_sn, end_sn, qty FROM sn_audit WHERE bill_no = %s AND result = 'OK' ORDER BY id",
        "0832-2402 第1柜",
    )
    assert [(x["action"], x["start_sn"], x["end_sn"], x["qty"]) for x in acts] == [
        ("REPORT_PLT_GROUP_CREATE", None, None, None),
        ("REPORT_PLT_CREATE", "1", "14", 14),
        ("REPORT_PLT_CREATE", "15", "16", 2),
    ]


def test_pallet_insert_delete_move_renumber_keep_numbers_continuous(w, api, sql):
    op = _op(w)
    gid = _group(api, op, no="0527HK-1113", start_no=15)["id"]
    ok(_split(api, op, gid, box_from="01", box_to="05", per_pallet=1))
    assert [n for n, _, _ in _nos(api, op, gid)] == [15, 16, 17, 18, 19]
    # 插在托 16 之后 2 托：后面的顺延
    body = m(pallets=[m(lines=[m(box_from="A1")]), m(lines=[m(box_from="A2-A3")])], after=16, idem_key=uid("k"))
    r = ok(api.post(f"{BASE}/{gid}/pallets/batch-create", body, op))
    assert (r["first"], r["last"]) == (17, 18)
    assert _nos(api, op, gid) == [
        (15, "15", ["01"]),
        (16, "16", ["02"]),
        (17, "17", ["A1"]),
        (18, "18", ["A2-A3"]),
        (19, "19", ["03"]),
        (20, "20", ["04"]),
        (21, "21", ["05"]),
    ]
    # 插入位置越界
    bad = m(pallets=[m(lines=[m(box_from="B1")])], after=99, idem_key=uid("k"))
    assert api.post(f"{BASE}/{gid}/pallets/batch-create", bad, op).code == "REPORT_PLT_POSITION"
    ids = {n: p["id"] for n, p in ((p["pallet_no"], p) for p in ok(api.get(f"{BASE}/{gid}", op))["pallets"])}
    # 挪位置：托 21 挪到 15，中间依次让位
    ok(api.post(f"{BASE}/{gid}/pallets/{ids[21]}/move", m(to_no=15), op))
    assert [x[2][0] for x in _nos(api, op, gid)] == ["05", "01", "02", "A1", "A2-A3", "03", "04"]
    # 删除不重排：留空号
    ok(api.post(f"{BASE}/{gid}/pallets/batch-delete", m(ids=[ids[17]], renumber=False), op))
    d = ok(api.get(f"{BASE}/{gid}", op))
    assert [p["pallet_no"] for p in d["pallets"]] == [15, 16, 17, 19, 20, 21] and d["summary"]["gaps"] == [18]
    # 重排：从起始托号起连续
    assert ok(api.post(f"{BASE}/{gid}/renumber", {}, op))["renumbered"] == 3
    assert [n for n, _, _ in _nos(api, op, gid)] == [15, 16, 17, 18, 19, 20]
    # 删除（默认重排）：后面的前移
    first = ok(api.get(f"{BASE}/{gid}", op))["pallets"][0]["id"]
    assert ok(api.post(f"{BASE}/{gid}/pallets/batch-delete", m(ids=[first]), op))["renumbered"] == 5
    assert [x[2][0] for x in _nos(api, op, gid)] == ["01", "02", "A2-A3", "03", "04"]
    # 改起始托号：全部按顺序重新编号
    g = ok(api.get(f"{BASE}/{gid}", op))["group"]
    body = m(group_no=g["group_no"], label_mode="total", start_no=1, plan_total=8, ver=g["ver"])
    g2 = ok(api.post(f"{BASE}/{gid}", body, op))
    assert g2["start_no"] == 1 and g2["total"] == 8 and g2["next_no"] == 6
    assert [lab for _, lab, _ in _nos(api, op, gid)] == ["1/8", "2/8", "3/8", "4/8", "5/8"]
    # 版本冲突：拿旧 ver 再改
    assert api.post(f"{BASE}/{gid}", body, op).code == "REPORT_PLT_GROUP_CHANGED"


def test_pallet_manual_lines_edit_batch_copy(w, api, sql):
    op = _op(w)
    gid = _group(api, op, no="0527-3285")["id"]
    # 混装：一托两段（跨项数），一段写不成号段（手填箱数）
    p = m(
        size_text="125*125*135",
        material="IPPC熏蒸托盘",
        tare_kg="17",
        fill_date="2026-11-04",
        lines=[
            m(order_no="ADT2026100569", pi_no="0527-3285-hktm", box_from="01-14", item_text="1", qty=14, box_kg="20"),
            m(order_no="ADT2026100569", pi_no="0527-3285-HKTM", box_from="1 OF 2", box_count=2, qty=2, box_kg="10.5"),
            m(),  # 全空的段跳过
        ],
    )
    r = ok(api.post(f"{BASE}/{gid}/pallets/batch-create", m(pallets=[p], idem_key=uid("k")), op))
    one = r["pallets"][0]
    assert [(x["range"], x["box_count"], x["pi_no"]) for x in one["lines"]] == [
        ("01-14", 14, "0527-3285-HKTM"),
        ("1 OF 2", 2, "0527-3285-HKTM"),
    ]
    assert (one["boxes"], one["qty"], one["boxes_kg"], one["calc_kg"], one["final_kg"]) == (16, 16, 301.0, 318.0, 318.0)
    assert one["volume_m3"] == 2.109
    # 算不出箱数又没填：拒绝，整批不保存
    bad = m(pallets=[m(lines=[m(box_from="1 OF 2")])], idem_key=uid("k"))
    assert api.post(f"{BASE}/{gid}/pallets/batch-create", bad, op).code == "REPORT_PLT_LINE_BOXES"
    bad = m(pallets=[m(tare_kg="abc", lines=[m(box_from="01")])], idem_key=uid("k"))
    assert api.post(f"{BASE}/{gid}/pallets/batch-create", bad, op).code == "REPORT_PLT_KG"

    # 改一托：实称总重、改段；旧 ver 被拒
    pid, ver = one["id"], one["ver"]
    upd = {**p, "gross_kg": "320", "lines": [m(box_from="01", box_to="16", qty=16, box_kg="20")], "ver": ver}
    got = ok(api.post(f"{BASE}/{gid}/pallets/{pid}", upd, op))["pallet"]
    assert (got["calc_kg"], got["final_kg"], got["diff_kg"], got["boxes"]) == (337.0, 320.0, -17.0, 16)
    assert api.post(f"{BASE}/{gid}/pallets/{pid}", upd, op).code == "REPORT_PLT_CHANGED"

    # 复制续装 3 托：箱号段依次顺延本托箱数
    ok(api.post(f"{BASE}/{gid}/pallets/{pid}/copy", m(times=3, idem_key=uid("k")), op))
    assert [x[2] for x in _nos(api, op, gid)] == [["01-16"], ["17-32"], ["33-48"], ["49-64"]]
    # 不顺延
    ok(api.post(f"{BASE}/{gid}/pallets/{pid}/copy", m(times=1, shift_boxes=False, idem_key=uid("k")), op))
    assert [x[2] for x in _nos(api, op, gid)][:2] == [["01-16"], ["01-16"]]
    d = ok(api.get(f"{BASE}/{gid}", op))
    assert d["summary"]["overlaps"] == [{"order_no": "", "pi_no": "", "box": "01", "pallets": [1, 2]}]

    # 批量改列：尺寸、日期、清空实称
    ids = [x["id"] for x in d["pallets"]]
    ok(api.post(f"{BASE}/{gid}/pallets/batch-update", m(ids=ids, key="size_text", value="125 x 125 x 80"), op))
    ok(api.post(f"{BASE}/{gid}/pallets/batch-update", m(ids=ids[:2], key="gross_kg", value=""), op))
    d = ok(api.get(f"{BASE}/{gid}", op))
    assert {x["size_text"] for x in d["pallets"]} == {"125*125*80"} and d["pallets"][0]["gross_kg"] is None
    assert api.post(f"{BASE}/{gid}/pallets/batch-update", m(ids=ids, key="pallet_no", value="1"), op).code == (
        "REPORT_PLT_BATCH_KEY"
    )
    assert api.post(f"{BASE}/{gid}/pallets/batch-update", m(ids=ids, key="fill_date", value="x"), op).code == (
        "REPORT_PLT_DATE"
    )
    assert api.post(f"{BASE}/{gid}/pallets/batch-update", m(ids=[999999999], key="remark", value=""), op).code == (
        "REPORT_PLT_NOT_FOUND"
    )


def test_pallet_idempotent_closed_delete_and_search(w, api, sql):
    op = _op(w)
    gid = _group(api, op, no="SHIP-01", customer_code="0527")["id"]
    key = uid("k")
    r1 = ok(_split(api, op, gid, box_from="01", box_to="10", per_pallet=5, idem_key=key))
    r2 = ok(_split(api, op, gid, box_from="01", box_to="10", per_pallet=5, idem_key=key))
    assert r2["duplicate"] is True and [p["id"] for p in r2["pallets"]] == [p["id"] for p in r1["pallets"]]
    assert sql.count("SELECT COUNT(*) FROM rpt_plt_pallet WHERE group_id = %s", gid) == 2
    # 搜索：装托单号、客户、托上的 PI
    for kw in ("SHIP", "0527", "2402-HK"):
        assert [x["id"] for x in ok(api.get(BASE + q(kw=kw), op))["items"]] == [gid], kw
    assert ok(api.get(BASE + q(kw="nothing"), op))["items"] == []
    ov = ok(api.get(BASE, op))
    assert ov["stats"] == {"groups": 1, "open": 1, "pallets": 2, "boxes": 10} and "IPPC熏蒸托盘" in ov["materials"]

    # 结单：只读
    ok(api.post(f"{BASE}/{gid}/close", {}, op))
    assert _split(api, op, gid, box_from="11", per_pallet=1, boxes=1).code == "REPORT_PLT_GROUP_CLOSED"
    assert api.post(f"{BASE}/{gid}/renumber", {}, op).code == "REPORT_PLT_GROUP_CLOSED"
    assert ok(api.get(BASE + q(status="closed"), op))["items"][0]["status"] == "closed"
    ok(api.post(f"{BASE}/{gid}/reopen", {}, op))
    # 有托不能删；删光后可删
    assert api.post(f"{BASE}/{gid}/delete", {}, op).code == "REPORT_PLT_GROUP_HAS_PALLETS"
    ids = [p["id"] for p in ok(api.get(f"{BASE}/{gid}", op))["pallets"]]
    ok(api.post(f"{BASE}/{gid}/pallets/batch-delete", m(ids=ids), op))
    ok(api.post(f"{BASE}/{gid}/delete", {}, op))
    assert api.get(f"{BASE}/{gid}", op).code == "REPORT_PLT_GROUP_NOT_FOUND"
    acts = [
        x["action"]
        for x in sql.all("SELECT action FROM sn_audit WHERE bill_no = 'SHIP-01' AND result = 'OK' ORDER BY id")
    ]
    assert acts == [
        "REPORT_PLT_GROUP_CREATE",
        "REPORT_PLT_CREATE",
        "REPORT_PLT_GROUP_CLOSE",
        "REPORT_PLT_GROUP_REOPEN",
        "REPORT_PLT_DELETE",
        "REPORT_PLT_GROUP_DELETE",
    ]
    # 被拒绝的也留痕（FAIL）
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_PLT_CREATE' AND result = 'FAIL'") >= 1


def test_pallet_input_checks(w, api):
    op = _op(w)
    assert api.post(BASE, m(group_no=" "), op).code == "REPORT_PLT_GROUP_NO"
    assert api.post(BASE, m(group_no="x" * 65), op).code == "REPORT_PLT_TEXT_LONG"
    assert api.post(BASE, m(group_no="G1", label_mode="x"), op).code == "REPORT_PLT_LABEL_MODE"
    assert api.post(BASE, m(group_no="G1", start_no=0), op).code == "REPORT_PLT_START_NO"
    assert api.post(BASE, m(group_no="G1", plan_total="a"), op).code == "REPORT_PLT_PLAN_TOTAL"
    gid = _group(api, op, no="G1")["id"]
    for kw, code in (
        (m(box_from="X-1", per_pallet=1, boxes=1), "REPORT_PLT_SPLIT_BOX_FROM"),
        (m(box_from="01", box_to="A9", per_pallet=1), "REPORT_PLT_SPLIT_BOX_TO"),
        (m(box_from="01", per_pallet=1), "REPORT_PLT_SPLIT_BOXES"),
        (m(box_from="01", box_to="10", boxes=9, per_pallet=1), "REPORT_PLT_SPLIT_MISMATCH"),
        (m(box_from="01", box_to="10", per_pallet=0), "REPORT_PLT_SPLIT_PER"),
        (m(box_from="1", box_to="5000", per_pallet=1), "REPORT_PLT_SPLIT_TOO_MANY"),
        (m(box_from="01", box_to="10", per_pallet=5, qty_total=10), "REPORT_PLT_SPLIT_QTY_PER_BOX"),
        (m(box_from="01", box_to="10", per_pallet=5, qty_per_box=5, qty_total=20), "REPORT_PLT_SPLIT_QTY_TOTAL"),
        (m(box_from="01", box_to="10", per_pallet=5, qty_per_box="1.5"), "REPORT_PLT_SPLIT_QTY"),
        (m(box_from="01", box_to="10", per_pallet=5, fill_date="2026-13-01"), "REPORT_PLT_DATE"),
    ):
        assert _split(api, op, gid, **kw).code == code, kw
    assert _split(api, op, gid, box_from="01", per_pallet=1, boxes=1, idem_key="").code == "VALIDATION"
    assert api.get(f"{BASE}/999999999", op).code == "REPORT_PLT_GROUP_NOT_FOUND"
    assert api.post(f"{BASE}/{gid}/pallets/999999999/copy", m(times=1, idem_key=uid("k")), op).code == (
        "REPORT_PLT_NOT_FOUND"
    )


def test_pallet_export(w, api):
    op = _op(w)
    gid = _group(api, op, no="EXP-1", customer_code="0832", label_mode="total")["id"]
    p = m(
        size_text="102*102*140",
        material="IPPC熏蒸托盘",
        tare_kg="13",
        fill_date="2026-11-13",
        line_text="A栋五楼包装",
        lines=[
            m(order_no="ADT2026090625", pi_no="0832-2073-HKTM", box_from="386", box_to="421", qty=1440, box_kg="6.6"),
            m(order_no="ADT2026090607", pi_no="0832-2066-HKTM", box_from="1401", qty=40, box_kg="1"),
        ],
    )
    ok(
        api.post(
            f"{BASE}/{gid}/pallets/batch-create", m(pallets=[p, m(lines=[m(box_from="02")])], idem_key=uid("k")), op
        )
    )
    head = {"Authorization": f"Bearer {op}"}
    rows = xlsx_rows(api.client.get(f"{BASE}/export" + q(group_id=gid), headers=head).content)
    assert rows[0][:7] == ["装托单", "客户", "托号", "托号显示", "生产单号", "生产PI", "箱号"]
    assert rows[1][:10] == ["EXP-1", "0832", 1, "1/2", "ADT2026090625", "0832-2073-HKTM", "386-421", None, 36, 1440]
    # 托盘信息只写在每托第一行
    h = rows[0]
    assert rows[1][h.index("托盘总重(kg)")] == 251.6 and rows[2][h.index("托盘总重(kg)")] is None
    assert rows[2][h.index("箱号")] == "1401" and rows[2][h.index("记录日期")] in ("", None)
    assert rows[3][h.index("托号显示")] == "2/2" and len(rows) == 4
    every = xlsx_rows(api.client.get(f"{BASE}/export", headers=head).content)
    assert len(every) == 4
    assert api.get(f"{BASE}/export" + q(group_id=999999999), op).code == "REPORT_PLT_GROUP_NOT_FOUND"


def test_pallet_concurrent_add_no_duplicate_numbers(app_client, w, api, sql):
    """同一装托单多人同时加托：按装托单行锁串行，托号连续、不重复；有人同时插在中间也不撞号。"""
    from app.modules.report.services import pallet

    op = _op(w)
    gid = _group(api, op, no="CONC-1")["id"]
    cu = CurrentUser(None, "plt-test", "并发", "operator", None, "PAGE", None)
    errors: list[BaseException] = []

    def run(i: int) -> None:
        try:
            body = m(box_from=f"{i * 10 + 1:03d}", boxes=str(i % 3 + 1), per_pallet="1", idem_key=f"c-{gid}-{i}")
            if i % 4 == 0:
                body["after"] = "0"
            pallet.split(cu, gid, body)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    nos = [
        r["pallet_no"]
        for r in sql.all("SELECT pallet_no FROM rpt_plt_pallet WHERE group_id = %s ORDER BY pallet_no", gid)
    ]
    assert nos == list(range(1, sum(i % 3 + 1 for i in range(12)) + 1))
