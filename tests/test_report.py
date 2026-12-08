"""报表管理（模块 report，2026-12-08）：登记表、SN 报表。

- 登记表：所有页面账户（含别的组织的普通操作员、审计员）都可查看、新增、修改、删除；每行记创建人 / 时间与
  最后修改人 / 时间；修改带版本，别人先改了拒绝；增删改、导入留操作痕迹；按原手工登记表的列导入，导出可再导入。
- SN 报表：一个物料行一行（SN 数量 + 单据的生成批次数、最近生成时间），按 PI 的最近生成时间从近到远排；
  不按授权组织过滤，可按生产组织筛选；只读，不改号与交付。
"""

from __future__ import annotations

import io
from datetime import datetime

from conftest import Api, m, ok, q, uid, xlsx_rows
from openpyxl import Workbook

from app.modules.report.services.register import cell_text

# ---------------------------------------------------------------------- 登记表


def _org(w) -> str:
    return w.org(uid("O")[:10])


def _emp() -> str:
    return "R" + uid("").replace("-", "")[:10]


def test_register_any_account_any_org_with_trace(w, api, sql):
    a, b = _org(w), _org(w)
    op_a = w.user(_emp(), "operator", a)
    aud_b = w.user(_emp(), "auditor", b)
    order = "AD-ENT-SM-" + uid("")
    row = ok(
        api.post("/api/report/register", m(order_text=f"  {order}  ", line_text="A/B", due_text="2026-12-09"), op_a)
    )
    assert row["order_text"] == order and row["line_text"] == "A/B" and row["due_text"] == "2026-12-09"
    assert row["created_by"] and row["created_at"] and row["updated_by"] is None and row["ver"] == 1

    # 别的组织的审计员看得到、改得了（所有工厂都可访问、所有人都可改）
    got = ok(api.get("/api/report/register" + q(keyword=order), aud_b))
    assert got["total"] == 1 and got["items"][0]["id"] == row["id"]
    upd = ok(api.put(f"/api/report/register/{row['id']}", m(order_text=order, line_text="B1", ver=1), aud_b))
    assert upd["line_text"] == "B1" and upd["ver"] == 2
    assert upd["created_by"] == row["created_by"] and upd["updated_by"] and upd["updated_by"] != row["created_by"]
    assert upd["updated_at"]

    # 拿旧版本再改：拒绝，不覆盖
    stale = api.put(f"/api/report/register/{row['id']}", m(order_text=order, line_text="X", ver=1), op_a)
    assert stale.status == 409 and stale.code == "REPORT_REGISTER_CHANGED"
    assert sql.scalar("SELECT line_text FROM rpt_register WHERE id = %s", row["id"]) == "B1"
    # 没改内容：不算修改
    same = ok(api.put(f"/api/report/register/{row['id']}", m(order_text=order, line_text="B1", ver=2), op_a))
    assert same["ver"] == 2
    # 订单必填、超长
    assert api.post("/api/report/register", m(order_text=" "), op_a).code == "REPORT_REGISTER_ORDER_REQUIRED"
    assert api.post("/api/report/register", m(order_text="x", due_text="9" * 65), op_a).code == (
        "REPORT_REGISTER_TOO_LONG"
    )
    # 按线别、操作人筛选
    assert ok(api.get("/api/report/register" + q(keyword=order, line="b1"), op_a))["total"] == 1
    assert ok(api.get("/api/report/register" + q(keyword=order, line="zz"), op_a))["total"] == 0

    # 删除：留痕（记被删行内容）；再删 404
    ok(api.post(f"/api/report/register/{row['id']}/delete", {}, op_a))
    assert sql.count("SELECT COUNT(*) FROM rpt_register WHERE id = %s", row["id"]) == 0
    assert api.post(f"/api/report/register/{row['id']}/delete", {}, op_a).code == "REPORT_REGISTER_NOT_FOUND"
    acts = sql.all("SELECT action, result, detail FROM sn_audit WHERE request_no = %s ORDER BY id", str(row["id"]))
    assert [(x["action"], x["result"]) for x in acts if x["result"] == "OK"] == [
        ("REPORT_REGISTER_CREATE", "OK"),
        ("REPORT_REGISTER_UPDATE", "OK"),
        ("REPORT_REGISTER_DELETE", "OK"),
    ]
    assert order in next(x["detail"] for x in acts if x["action"] == "REPORT_REGISTER_DELETE")
    # 被拒绝的修改也留失败痕迹
    assert (
        sql.count(
            "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_REGISTER_UPDATE' AND result = 'FAIL' AND detail = %s",
            f"PUT /api/report/register/{row['id']}",
        )
        >= 1
    )


def _manual_sheet(order: str) -> bytes:
    """按原手工登记表的样子：第一行标题，第二行表头（最后一列表头是注释），日期列有日期、Excel 序号与文字。"""
    wb = Workbook()
    ws = wb.active
    ws.append(["已做电子档订单(网址:ftp.example.com)"])
    ws.append(
        [
            "序号",
            "订单",
            "打标贴日期",
            "线别/楼层",
            "描述",
            "交期",
            "发品质",
            "品质OK",
            "跟单",
            "（注：品质（发品质日期））",
        ]
    )
    ws.append(
        [
            1,
            f"{order}-1",
            "51周（SN：251217500001）",
            "A1/A2",
            "双工单模",
            datetime(2026, 1, 9),
            46016,
            datetime(2025, 12, 26),
            46031,
            "刘",
        ]
    )
    ws.append([2, f"{order}-2", 6130204, "待定", None, "取消", None, None, "取消", None])
    ws.append([3, None, "订单为空的行跳过", None, None, None, None, None, None, None])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _upload(api: Api, content: bytes, token: str, name: str = "登记表.xlsx"):
    r = api.client.request(
        "POST",
        "/api/report/register/import" + q(file_name=name),
        content=content,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"},
    )
    return r


def test_register_import_manual_sheet_and_export_roundtrip(w, api, sql):
    aud = w.user(_emp(), "auditor", _org(w))
    order = "IMP-" + uid("")
    r = _upload(api, _manual_sheet(order), aud)
    assert r.status_code == 200, r.text
    assert r.json() == {"imported": 2}
    rows = ok(api.get("/api/report/register" + q(keyword=order), aud))["items"]
    by = {x["order_text"]: x for x in rows}
    first, second = by[f"{order}-1"], by[f"{order}-2"]
    # 日期单元格与 Excel 日期序号都写成 yyyy-MM-dd；文字原样；非日期列的数字不带 .0
    assert (first["due_text"], first["qc_sent_text"], first["qc_ok_text"], first["follow_text"]) == (
        "2026-01-09",
        "2025-12-25",
        "2025-12-26",
        "2026-01-09",
    )
    assert first["label_text"] == "51周（SN：251217500001）" and first["remark"] == "刘"
    assert (second["label_text"], second["line_text"], second["due_text"], second["follow_text"]) == (
        "6130204",
        "待定",
        "取消",
        "取消",
    )
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_REGISTER_IMPORT' AND qty = 2") >= 1

    # 导出：列与导入认的列名相同，可再导入
    p = q(keyword=order)
    assert ok(api.get("/api/report/register/export-check" + p, aud))["rows"] == 2
    content = api.client.get("/api/report/register/export" + p, headers={"Authorization": f"Bearer {aud}"}).content
    sheet = xlsx_rows(content)
    assert sheet[0][:10] == [
        "序号",
        "订单",
        "打标贴日期",
        "线别/楼层",
        "描述",
        "交期",
        "发品质",
        "品质OK",
        "跟单",
        "备注",
    ]
    assert sheet[0][10:] == ["创建人", "创建时间", "修改人", "修改时间"]
    assert {x[1] for x in sheet[1:]} == {f"{order}-1", f"{order}-2"}
    again = _upload(api, content, aud)
    assert again.json() == {"imported": 2}
    assert ok(api.get("/api/report/register" + q(keyword=order), aud))["total"] == 4


def test_register_import_rejects_bad_files(w, api):
    tok = w.user(_emp(), "operator", _org(w))
    assert _upload(api, b"not a zip", tok).json()["code"] == "IMPORT_FILE_INVALID"
    wb = Workbook()
    wb.active.append(["没有订单列", "x"])
    wb.active.append(["a", "b"])
    buf = io.BytesIO()
    wb.save(buf)
    assert _upload(api, buf.getvalue(), tok).json()["code"] == "REPORT_REGISTER_HEADER"
    wb = Workbook()
    wb.active.append(["订单", "交期"])
    wb.active.append(["X", "9" * 65])
    buf = io.BytesIO()
    wb.save(buf)
    bad = _upload(api, buf.getvalue(), tok).json()
    assert bad["code"] == "REPORT_REGISTER_IMPORT_TOO_LONG" and bad["params"]["row"] == 2


def test_cell_text():
    assert cell_text(datetime(2026, 1, 9), True) == "2026-01-09"
    assert cell_text(46016, True) == "2025-12-25"
    assert cell_text(46016, False) == "46016"
    assert cell_text(12.0, False) == "12" and cell_text(1.5, False) == "1.5"
    assert cell_text(5, True) == "5", "日期列里不像日期序号的数字按文字存"
    assert cell_text("  取消 ", True) == "取消" and cell_text(None, True) == ""


# ---------------------------------------------------------------------- SN 报表


def _setup_gen(w):
    """组织 A：PI1 两张单据（B1 两行、B2 一行），生成两批（先 B1 第 1 行，再其余）；组织 B：PI2 一张单据一批。"""
    a, b = _org(w), _org(w)
    base = uid("PI")
    pi1, pi2 = base + "A", base + "B"
    b1, b2, b3 = uid("MO"), uid("MO"), uid("MO")
    w.order(b1, a, "C1", pi1, ("M1", 3, "100", "1"), ("M2", 2, "100", "2"))
    w.order(b2, a, "C1", pi1, ("M3", 4, "100", "1"))
    w.order(b3, b, "C2", pi2, ("M9", 5, "100", "7"))
    ok(w.bind_pi(pi1, w.rule("G" + uid("").replace("-", ""), seq_len=6, pi=pi1)))
    ok(w.bind_pi(pi2, w.rule("H" + uid("").replace("-", ""), seq_len=6, pi=pi2)))
    w.generate(pi1, lines=[(b1, 1)])
    w.generate(pi1)
    w.generate(pi2)
    return a, b, pi1, pi2, b1, b2, b3


def test_sn_report_rows_and_order(w, api, sql):
    a, b, pi1, pi2, b1, b2, b3 = _setup_gen(w)
    # 别的组织的普通操作员也能看全部组织
    other = w.user(_emp(), "operator", _org(w))
    r = ok(api.get("/api/report/sn" + q(pi=pi1), other))
    got = [
        (x["factory_code"], x["pi_no"], x["bill_no"], x["seq"], x["material_code"], x["attach_no"], x["sn_qty"])
        for x in r["items"]
    ]
    # 两张单据都在第二批生成（同一时间）：按单据号、行号
    assert sorted(got) == got
    assert got == sorted([(a, pi1, b1, 1, "M1", "1", 3), (a, pi1, b1, 2, "M2", "2", 2), (a, pi1, b2, 1, "M3", "1", 4)])
    # 生成批次数按单据：B1 两批，B2 一批；同一单据各行相同
    assert {(x["bill_no"], x["seq"]): x["batches"] for x in r["items"]} == {(b1, 1): 2, (b1, 2): 2, (b2, 1): 1}
    assert all(x["last_at"] for x in r["items"])
    assert r["sum"] == {"lines": 3, "pis": 1, "gen_qty": 9, "imp_qty": 0, "sn_qty": 9}
    # 生产组织筛选
    r = ok(api.get("/api/report/sn" + q(factory_code=b), other))
    assert [(x["pi_no"], x["bill_no"], x["attach_no"], x["sn_qty"], x["batches"]) for x in r["items"]] == [
        (pi2, b3, "7", 5, 1)
    ]
    assert r["items"][0]["factory_name"] == f"组织{b}"
    # 默认排序：PI 的最近生成时间从近到远（把 PI1 的生成时间往前挪，PI2 就排在前面；反过来 PI1 在前）
    both = q(pi=pi1[:-1])
    sql.exec("UPDATE sn_gen_job SET created_at = created_at - INTERVAL 1 DAY WHERE pi_no = %s", pi1)
    assert [x["pi_no"] for x in ok(api.get("/api/report/sn" + both, other))["items"]] == [pi2, pi1, pi1, pi1]
    sql.exec("UPDATE sn_gen_job SET created_at = created_at + INTERVAL 2 DAY WHERE pi_no = %s", pi1)
    assert [x["pi_no"] for x in ok(api.get("/api/report/sn" + both, other))["items"]] == [pi1, pi1, pi1, pi2]
    # 同一 PI 内：最近生成的单据在前（B1 第一批挪到更晚，B1 在 B2 前；B2 挪到更晚则 B2 在前）
    sql.exec(
        "UPDATE sn_gen_job SET created_at = created_at + INTERVAL 1 HOUR WHERE pi_no = %s ORDER BY id DESC LIMIT 1", pi1
    )
    sql.exec(
        "UPDATE sn_gen_job SET created_at = created_at + INTERVAL 2 HOUR WHERE pi_no = %s ORDER BY id LIMIT 1", pi1
    )
    r = ok(api.get("/api/report/sn" + q(pi=pi1), other))
    assert [(x["bill_no"], x["seq"]) for x in r["items"]] == [(b1, 1), (b1, 2), (b2, 1)]
    # 日期筛选按单据的最近生成时间：今天之后没有
    assert ok(api.get("/api/report/sn" + q(pi=pi1, **{"from": "2999-01-01"}), other))["total"] == 0
    assert api.get("/api/report/sn" + q(**{"from": "2026-02-01", "to": "2026-01-01"}), other).code == "VALIDATION"
    # 失败的生成不算批次
    sql.exec(
        "INSERT INTO sn_gen_job(gen_batch, pi_no, scope, qty, start_seq_dec, end_seq_dec, start_sn, end_sn, status, "
        "preview_token, plan_json, created_by, created_at) SELECT CONCAT(gen_batch, 'F'), pi_no, scope, qty, "
        "start_seq_dec, end_seq_dec, start_sn, end_sn, 'FAILED', MD5(CONCAT(preview_token, 'F')), plan_json, "
        "created_by, created_at + INTERVAL 9 DAY FROM sn_gen_job WHERE pi_no = %s AND status = 'SUCCESS' LIMIT 1",
        pi2,
    )
    x = ok(api.get("/api/report/sn" + q(pi=pi2), other))["items"][0]
    assert x["batches"] == 1
    # 导出
    tok = f"Bearer {other}"
    sheet = xlsx_rows(api.client.get("/api/report/sn/export" + q(pi=pi1), headers={"Authorization": tok}).content)
    assert sheet[0] == [
        "生产组织",
        "生产组织编号",
        "PI",
        "生产订单",
        "ERP行号",
        "料号",
        "项次",
        "SN数量",
        "其中生成",
        "其中导入",
        "生成批次数",
        "最近生成时间",
    ]
    assert [x[2:8] + [x[10]] for x in sheet[1:]] == [
        [pi1, b1, 1, "M1", "1", 3, 2],
        [pi1, b1, 2, "M2", "2", 2, 2],
        [pi1, b2, 1, "M3", "1", 4, 1],
    ]
    assert ok(api.get("/api/report/sn/export-check" + q(pi=pi1), other))["rows"] == 3


def test_sn_report_follows_current_sns(w, api, sql):
    a, b, pi1, pi2, b1, b2, b3 = _setup_gen(w)
    aud = w.user(_emp(), "auditor", _org(w))
    # 删掉一行的号：SN 数量随现有的号减少，生成批次数（生成历史）不变
    ok(w.delete(pi1, lines=[(b1, 2)], reason="report test"))
    r = ok(api.get("/api/report/sn" + q(pi=pi1), aud))
    assert sorted((x["bill_no"], x["seq"], x["sn_qty"], x["batches"]) for x in r["items"]) == sorted(
        [(b1, 1, 3, 2), (b2, 1, 4, 1)]
    )
    assert r["sum"]["sn_qty"] == 7
    # 只读：号的状态没动
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND status <> 'PENDING_ALLOC'", pi1) == 0
