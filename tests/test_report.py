"""报表管理（模块 report，2026-12-08）：登记表、SN 报表。

- 登记表：所有页面账户（含别的组织的普通操作员、审计员）都可查看、新增、修改、删除；每行记创建人 / 时间与
  最后修改人 / 时间；修改带版本，别人先改了拒绝；增删改、导入留操作痕迹；按原手工登记表的列导入，导出可再导入。
- SN 报表（执行订单批次数排行榜）：一张生产订单一行，批次数多的在前，同数按 PI 最近生成时间从近到远；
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
    assert sheet[0][:11] == [
        "序号",
        "订单",
        "年度",
        "打标贴日期",
        "线别/楼层",
        "描述",
        "交期",
        "发品质",
        "品质OK",
        "跟单",
        "备注",
    ]
    assert sheet[0][11:] == ["创建人", "创建时间", "修改人", "修改时间"]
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


def test_register_year_and_sort(w, api, sql):
    op = w.user(_emp(), "operator", _org(w))
    tag = "SORT-" + uid("")
    mk = lambda o, **kv: ok(api.post("/api/report/register", m(order_text=f"{tag}-{o}", **kv), op))  # noqa: E731
    a = mk("b", year_no="2026", due_text="2026-03-01", line_text="L2")
    b = mk("a", year_no=2024, due_text="2026-01-05", line_text="")
    c = mk("c", due_text="", line_text="L1")
    assert (a["year_no"], b["year_no"], c["year_no"]) == (2026, 2024, None)
    # 年度：「2025年」可读；不是年份的拒绝；改年度留痕
    upd = ok(api.put(f"/api/report/register/{c['id']}", m(order_text=c["order_text"], year_no="2025年", ver=1), op))
    assert upd["year_no"] == 2025
    for bad in ("20x6", "1800", "2026.5", "99999"):
        r = api.post("/api/report/register", m(order_text="x", year_no=bad), op)
        assert r.code == "REPORT_REGISTER_YEAR", bad
    detail = sql.scalar(
        "SELECT detail FROM sn_audit WHERE action = 'REPORT_REGISTER_UPDATE' AND request_no = %s", str(c["id"])
    )
    assert "年度： → 2025" in detail
    ok(api.put(f"/api/report/register/{c['id']}", m(order_text=c["order_text"], year_no="", ver=2), op))

    def ids(**kv):
        return [x["id"] for x in ok(api.get("/api/report/register" + q(keyword=tag, **kv), op))["items"]]

    # 默认：序号倒序
    assert ids() == [c["id"], b["id"], a["id"]]
    assert ids(sort="id", dir="asc") == [a["id"], b["id"], c["id"]]
    # 年度：空值排最后（升序、降序都是）
    assert ids(sort="year_no", dir="asc") == [b["id"], a["id"], c["id"]]
    assert ids(sort="year_no", dir="desc") == [a["id"], b["id"], c["id"]]
    # 文字列：空串排最后
    assert ids(sort="due_text", dir="asc") == [b["id"], a["id"], c["id"]]
    assert ids(sort="line_text", dir="desc") == [a["id"], c["id"], b["id"]]
    assert ids(sort="order_text", dir="asc") == [b["id"], a["id"], c["id"]]
    # 修改时间：只有 c 改过，没改过的排后面
    assert ids(sort="updated_at", dir="desc")[0] == c["id"]
    assert ids(sort="created_at", dir="asc") == [a["id"], b["id"], c["id"]]
    # 不认识的排序列、方向
    assert api.get("/api/report/register" + q(sort="remark"), op).code == "REPORT_REGISTER_SORT"
    assert api.get("/api/report/register" + q(sort="id;drop", dir="asc"), op).code == "REPORT_REGISTER_SORT"
    assert api.get("/api/report/register" + q(sort="id", dir="up"), op).code == "REPORT_REGISTER_SORT"
    # 导出顺序与页面相同
    tok = {"Authorization": f"Bearer {op}"}
    sheet = xlsx_rows(
        api.client.get("/api/report/register/export" + q(keyword=tag, sort="year_no", dir="asc"), headers=tok).content
    )
    assert [x[0] for x in sheet[1:]] == [b["id"], a["id"], c["id"]]
    assert [x[2] for x in sheet[1:]] == [2024, 2026, None]


def _cols(api, tok) -> list[dict]:
    return ok(api.get("/api/report/register/columns", tok))["items"]


def _keys(api, tok) -> list[str]:
    return [c["key"] for c in _cols(api, tok)]


def _drop_test_cols(api, admin) -> None:
    for c in _cols(api, admin):
        if not c["builtin"]:
            ok(api.post(f"/api/report/register/columns/{c['id']}/delete", {}, admin))


BUILTIN = [
    "order_text",
    "year_no",
    "label_text",
    "line_text",
    "description",
    "due_text",
    "qc_sent_text",
    "qc_ok_text",
    "follow_text",
    "remark",
]


def test_register_columns_insert_move_delete(w, api, sql, admin):
    _drop_test_cols(api, admin)
    org = _org(w)
    mgr = w.user(_emp(), "manager", org)
    op = w.user(_emp(), "operator", org)
    aud = w.user(_emp(), "auditor", org)
    try:
        assert _keys(api, aud) == BUILTIN
        # 只有系统管理员、管理员能改列；所有人可读
        for tok in (op, aud):
            assert api.post("/api/report/register/columns", m(label="X", after_key="order_text"), tok).code == (
                "FORBIDDEN"
            )

        def add(label, after, tok=mgr):
            items = ok(api.post("/api/report/register/columns", m(label=label, after_key=after), tok))["items"]
            return next(c for c in items if c["label"] == label)

        x = add("客户", "order_text")
        y = add("颜色", "order_text", admin)  # 插在订单之后：排在「客户」前面
        z = add("工厂", x["key"])
        assert _keys(api, op) == ["order_text", y["key"], x["key"], z["key"], *BUILTIN[1:]]
        # 插在最后一列之后
        t = add("尾列", "remark")
        assert _keys(api, op)[-1] == t["key"]
        # 列名：必填、不与内置列名 / 导入别名 / 已有列重名（不分大小写、空白）、不含 *
        for bad, code in (
            ("", "REPORT_REGISTER_COL_LABEL"),
            ("a*b", "REPORT_REGISTER_COL_LABEL"),
            ("x" * 33, "REPORT_REGISTER_COL_LABEL"),
            ("（注：x", "REPORT_REGISTER_COL_LABEL"),
            ("订单", "REPORT_REGISTER_COL_DUPLICATE"),
            ("年 份", "REPORT_REGISTER_COL_DUPLICATE"),
            ("品质ok", "REPORT_REGISTER_COL_DUPLICATE"),
            ("创建人", "REPORT_REGISTER_COL_DUPLICATE"),
            (" 客 户 ", "REPORT_REGISTER_COL_DUPLICATE"),
        ):
            assert api.post("/api/report/register/columns", m(label=bad, after_key="remark"), mgr).code == code, bad
        for bad in ("", "id", "created_at", "c999999", "nope"):
            r = api.post("/api/report/register/columns", m(label="新列", after_key=bad), mgr)
            assert r.code == "REPORT_REGISTER_COL_AFTER", bad

        # 移动：x（客户）移到线别之后，原来跟在 x 后面的 z 接到 y 后面
        cur = {c["key"]: c for c in _cols(api, mgr)}
        ok(
            api.put(
                f"/api/report/register/columns/{x['id']}",
                m(label="客户名", after_key="line_text", ver=cur[x["key"]]["ver"]),
                mgr,
            )
        )
        assert _keys(api, mgr) == [
            "order_text",
            y["key"],
            z["key"],
            *BUILTIN[1:4],
            x["key"],
            *BUILTIN[4:],
            t["key"],
        ]
        # 移到自己后面那一列之后（往下挪一格）
        cur = {c["key"]: c for c in _cols(api, mgr)}
        ok(
            api.put(
                f"/api/report/register/columns/{y['id']}",
                m(label="颜色", after_key=z["key"], ver=cur[y["key"]]["ver"]),
                mgr,
            )
        )
        assert _keys(api, mgr)[:3] == ["order_text", z["key"], y["key"]]
        # 不能插在自己后面；旧版本拒绝
        cur = {c["key"]: c for c in _cols(api, mgr)}
        r = api.put(
            f"/api/report/register/columns/{y['id']}",
            m(label="颜色", after_key=y["key"], ver=cur[y["key"]]["ver"]),
            mgr,
        )
        assert r.code == "REPORT_REGISTER_COL_AFTER"
        r = api.put(f"/api/report/register/columns/{y['id']}", m(label="颜色2", after_key="remark", ver=1), mgr)
        assert r.code == "REPORT_REGISTER_COL_CHANGED"

        # 行的值：存、改、读；已删除 / 不存在的列忽略；超长拒绝
        row = ok(
            api.post(
                "/api/report/register",
                m(order_text="COL-" + uid(""), ext={x["key"]: " ACME ", z["key"]: "", "c999999": "x"}),
                op,
            )
        )
        assert row["ext"] == {x["key"]: "ACME"}
        r = api.post("/api/report/register", m(order_text="x", ext={x["key"]: "x" * 501}), op)
        assert r.code == "REPORT_REGISTER_TOO_LONG" and r["params"]["field"] == "客户名"
        upd = ok(
            api.put(
                f"/api/report/register/{row['id']}",
                m(order_text=row["order_text"], ext={x["key"]: "ACME", y["key"]: "红"}, ver=1),
                op,
            )
        )
        assert upd["ext"] == {x["key"]: "ACME", y["key"]: "红"} and upd["ver"] == 2
        detail = sql.scalar(
            "SELECT detail FROM sn_audit WHERE action = 'REPORT_REGISTER_UPDATE' AND request_no = %s", str(row["id"])
        )
        assert "颜色： → 红" in detail
        # 按新增列排序（空值排最后）
        row2 = ok(api.post("/api/report/register", m(order_text=row["order_text"] + "-2", ext={y["key"]: "蓝"}), op))
        row3 = ok(api.post("/api/report/register", m(order_text=row["order_text"] + "-3"), op))
        got = ok(api.get("/api/report/register" + q(keyword=row["order_text"], sort=y["key"], dir="asc"), op))["items"]
        assert [g["id"] for g in got] == [row["id"], row2["id"], row3["id"]]

        # 导出带新增列（按页面顺序），可再导入
        tok = {"Authorization": f"Bearer {op}"}
        content = api.client.get("/api/report/register/export" + q(keyword=row["order_text"]), headers=tok).content
        sheet = xlsx_rows(content)
        labels = [c["label"] for c in _cols(api, op)]
        assert sheet[0] == ["序号", *labels, "创建人", "创建时间", "修改人", "修改时间"]
        first = next(r for r in sheet[1:] if r[0] == row["id"])
        assert first[1 + labels.index("客户名")] == "ACME" and first[1 + labels.index("颜色")] == "红"
        assert _upload(api, content, op).json() == {"imported": 3}
        again = ok(api.get("/api/report/register" + q(keyword=row["order_text"], sort="id", dir="desc"), op))["items"]
        assert sum(1 for g in again if g["ext"] == {x["key"]: "ACME", y["key"]: "红"}) == 2

        # 删除列：所有行在该列的值清除，跟在后面的列接上，留痕
        before = _keys(api, mgr)
        ok(api.post(f"/api/report/register/columns/{z['id']}/delete", {}, mgr))
        after = _keys(api, mgr)
        assert after == [k for k in before if k != z["key"]]
        ok(api.post(f"/api/report/register/columns/{x['id']}/delete", {}, mgr))
        n = sql.count("SELECT COUNT(*) FROM rpt_register WHERE JSON_CONTAINS_PATH(ext, 'one', %s)", f'$."{x["key"]}"')
        assert n == 0
        first = ok(api.get("/api/report/register" + q(keyword=row["order_text"], sort="id", dir="asc"), op))["items"][0]
        assert first["ext"] == {y["key"]: "红"}
        assert (
            api.post(f"/api/report/register/columns/{x['id']}/delete", {}, mgr).code == "REPORT_REGISTER_COL_NOT_FOUND"
        )
        acts = sql.all(
            "SELECT action, qty FROM sn_audit WHERE action LIKE 'REPORT_REGISTER_COL_%%' AND request_no = %s "
            "AND result = 'OK' ORDER BY id",
            x["key"],
        )
        assert [a["action"] for a in acts] == [
            "REPORT_REGISTER_COL_CREATE",
            "REPORT_REGISTER_COL_UPDATE",
            "REPORT_REGISTER_COL_DELETE",
        ]
        assert acts[-1]["qty"] == 2
        # 只剩空对象的 ext 变为 NULL
        ok(api.post(f"/api/report/register/columns/{y['id']}/delete", {}, mgr))
        assert sql.scalar("SELECT ext FROM rpt_register WHERE id = %s", row["id"]) is None
    finally:
        _drop_test_cols(api, admin)


def test_register_columns_limit_and_import(w, api, admin):
    _drop_test_cols(api, admin)
    op = w.user(_emp(), "operator", _org(w))
    try:
        made = []
        for i in range(20):
            items = ok(api.post("/api/report/register/columns", m(label=f"T列{i}", after_key="remark"), admin))["items"]
            made.append(next(c for c in items if c["label"] == f"T列{i}"))
        assert api.post("/api/report/register/columns", m(label="T列X", after_key="remark"), admin).code == (
            "REPORT_REGISTER_COL_TOO_MANY"
        )
        # 后加的插在备注之后：倒序排在最后
        assert [c["label"] for c in _cols(api, admin)][-20:] == [f"T列{i}" for i in reversed(range(20))]
        # 导入：按列名认新增列（空白、大小写不计），年度列读整数 / 日期 / 「2026年」
        order = "IMPCOL-" + uid("")
        wb = Workbook()
        wb.active.append(["订单", "年度", " t列3 ", "T列7"])
        wb.active.append([f"{order}-1", 2026, "a", 5])
        wb.active.append([f"{order}-2", "2025年", None, datetime(2026, 1, 2)])
        wb.active.append([f"{order}-3", datetime(2024, 5, 6), "", ""])
        buf = io.BytesIO()
        wb.save(buf)
        assert _upload(api, buf.getvalue(), op).json() == {"imported": 3}
        got = ok(api.get("/api/report/register" + q(keyword=order, sort="order_text", dir="asc"), op))["items"]
        k3, k7 = made[3]["key"], made[7]["key"]
        assert [(g["year_no"], g["ext"]) for g in got] == [
            (2026, {k3: "a", k7: "5"}),
            (2025, {k7: "2026-01-02"}),
            (2024, {}),
        ]
        wb = Workbook()
        wb.active.append(["订单", "年度"])
        wb.active.append(["X", "明年"])
        buf = io.BytesIO()
        wb.save(buf)
        bad = _upload(api, buf.getvalue(), op).json()
        assert bad["code"] == "REPORT_REGISTER_IMPORT_YEAR" and bad["params"]["row"] == 2
    finally:
        _drop_test_cols(api, admin)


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


def test_sn_report_rank_by_batches(w, api, sql):
    a, b, pi1, pi2, b1, b2, b3 = _setup_gen(w)
    both = q(pi=pi1[:-1])
    # 别的组织的普通操作员也能看全部组织
    other = w.user(_emp(), "operator", _org(w))
    # 生成在同一秒内完成：把 PI2 的生成挪到 1 小时后，作为最后生成的 PI
    sql.exec("UPDATE sn_gen_job SET created_at = created_at + INTERVAL 1 HOUR WHERE pi_no = %s", pi2)
    r = ok(api.get("/api/report/sn" + both, other))
    rows = [(x["rank"], x["pi_no"], x["bill_no"], x["batches"], x["qty"], x["factory_code"]) for x in r["items"]]
    # B1 两批排第一；B2、B3 都是一批：按 PI 最近生成时间从近到远（PI2 最后生成）
    assert rows == [(1, pi1, b1, 2, 5, a), (2, pi2, b3, 1, 5, b), (3, pi1, b2, 1, 4, a)]
    assert r["sum"] == {"bills": 3, "pis": 2, "batches": 3, "qty": 14}
    assert all(x["first_at"] and x["last_at"] for x in r["items"])
    # 批次数相同：PI1 的生成时间挪到更晚后，PI1 的 B2 排到 PI2 的 B3 前面
    sql.exec("UPDATE sn_gen_job SET created_at = created_at + INTERVAL 1 DAY WHERE pi_no = %s", pi1)
    r = ok(api.get("/api/report/sn" + both, other))
    assert [x["bill_no"] for x in r["items"]] == [b1, b2, b3]
    # 生产组织筛选
    r = ok(api.get("/api/report/sn" + q(factory_code=b), other))
    assert [(x["pi_no"], x["bill_no"], x["batches"], x["qty"]) for x in r["items"]] == [(pi2, b3, 1, 5)]
    assert r["items"][0]["factory_name"] == f"组织{b}"
    # 单据筛选
    assert [x["bill_no"] for x in ok(api.get("/api/report/sn" + q(bill_no=b2), other))["items"]] == [b2]
    # 日期筛选：只统计该时段的批次（今天之后没有）
    assert ok(api.get("/api/report/sn" + q(pi=pi1, **{"from": "2999-01-01"}), other))["total"] == 0
    assert api.get("/api/report/sn" + q(**{"from": "2026-02-01", "to": "2026-01-01"}), other).code == "VALIDATION"
    # 失败的生成不算批次
    sql.exec(
        "INSERT INTO sn_gen_job(gen_batch, pi_no, scope, qty, start_seq_dec, end_seq_dec, start_sn, end_sn, status, "
        "preview_token, plan_json, created_by, created_at) SELECT CONCAT(gen_batch, 'F'), pi_no, scope, qty, "
        "start_seq_dec, end_seq_dec, start_sn, end_sn, 'FAILED', MD5(CONCAT(preview_token, 'F')), plan_json, "
        "created_by, created_at FROM sn_gen_job WHERE pi_no = %s AND status = 'SUCCESS' LIMIT 1",
        pi2,
    )
    assert ok(api.get("/api/report/sn" + q(pi=pi2), other))["items"][0]["batches"] == 1
    # 导出（顺序同页面）
    tok = f"Bearer {other}"
    sheet = xlsx_rows(api.client.get("/api/report/sn/export" + both, headers={"Authorization": tok}).content)
    assert sheet[0] == ["排名", "生产组织", "PI", "生产订单", "生成批次数", "生成枚数", "第一次生成", "最近一次生成"]
    assert [x[:6] for x in sheet[1:]] == [
        [1, f"组织{a}（{a}）", pi1, b1, 2, 5],
        [2, f"组织{a}（{a}）", pi1, b2, 1, 4],
        [3, f"组织{b}（{b}）", pi2, b3, 1, 5],
    ]
    assert ok(api.get("/api/report/sn/export-check" + both, other))["rows"] == 3


def test_sn_report_is_generation_history(w, api, sql):
    a, b, pi1, pi2, b1, b2, b3 = _setup_gen(w)
    aud = w.user(_emp(), "auditor", _org(w))
    # 删掉一行的号：排行（生成历史）不变
    ok(w.delete(pi1, lines=[(b1, 2)], reason="report test"))
    r = ok(api.get("/api/report/sn" + q(pi=pi1), aud))
    assert [(x["bill_no"], x["batches"], x["qty"]) for x in r["items"]] == [(b1, 2, 5), (b2, 1, 4)]
    # 只读：号的状态没动
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND status <> 'PENDING_ALLOC'", pi1) == 0
