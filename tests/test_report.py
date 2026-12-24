"""登记管理（模块 report；2026-12-08 建，原名报表管理）：SN号登记（原登记表）。

- SN号登记（原登记表）：所有页面账户（含别的组织的普通操作员、审计员）都可查看、新增、修改、删除；每行记创建人 / 时间与
  最后修改人 / 时间；修改带版本，别人先改了拒绝；增删改、导入留操作痕迹；按原手工登记表的列导入，导出可再导入。
- SN 报表（执行订单批次数排行榜）：2026-12-09 移除，接口不再存在。
"""

from __future__ import annotations

import io
import json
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
    # 至少填一列（不要求订单）；超长
    assert api.post("/api/report/register", m(order_text=" "), op_a).code == "REPORT_REGISTER_EMPTY"
    no_order = ok(api.post("/api/report/register", m(order_text="", line_text="只有线别"), op_a))
    assert no_order["order_text"] == "" and no_order["line_text"] == "只有线别"
    ok(api.post(f"/api/report/register/{no_order['id']}/delete", {}, op_a))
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
    ws.append([3, None, f"{order}-订单为空也导入", None, None, None, None, None, None, None])
    ws.append([4, None, None, None, None, None, None, None, None, None])  # 认出的列全空（只有序号）：跳过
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
    assert r.json() == {"imported": 3}
    rows = ok(api.get("/api/report/register" + q(keyword=order), aud))["items"]
    blank = [x for x in rows if x["label_text"] == f"{order}-订单为空也导入"]
    assert len(blank) == 1 and blank[0]["order_text"] == ""
    ok(api.post(f"/api/report/register/{blank[0]['id']}/delete", {}, aud))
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
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_REGISTER_IMPORT' AND qty = 3") >= 1

    # 导出：列与导入认的列名相同，可再导入
    p = q(keyword=order)
    assert ok(api.get("/api/report/register/export-check" + p, aud))["rows"] == 2
    content = api.client.get("/api/report/register/export" + p, headers={"Authorization": f"Bearer {aud}"}).content
    sheet = xlsx_rows(content)
    # 2026-12-10：年度、生产组织排在跟单之后
    assert sheet[0][:12] == [
        "序号",
        "订单",
        "打标贴日期",
        "线别/楼层",
        "描述",
        "交期",
        "发品质",
        "品质OK",
        "跟单",
        "年度",
        "生产组织",
        "备注",
    ]
    assert sheet[0][12:] == ["创建人", "创建时间", "修改人", "修改时间"]
    assert {x[1] for x in sheet[1:]} == {f"{order}-1", f"{order}-2"}
    again = _upload(api, content, aud)
    assert again.json() == {"imported": 2}
    assert ok(api.get("/api/report/register" + q(keyword=order), aud))["total"] == 4


def test_register_import_rejects_bad_files(w, api):
    tok = w.user(_emp(), "operator", _org(w))
    assert _upload(api, b"not a zip", tok).json()["code"] == "IMPORT_FILE_INVALID"
    wb = Workbook()
    wb.active.append(["不认识的列", "x"])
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


def test_register_import_any_known_columns(w, api, sql):
    """没有订单列也能导入：认出哪些列就导入哪些列；表头取前 10 行里认出列名最多的一行；认出的列全空的行跳过。"""
    tok = w.user(_emp(), "operator", _org(w))
    tag = "NOORD-" + uid("")
    wb = Workbook()
    ws = wb.active
    ws.append(["登记表（标题行）"])
    ws.append(["备注"])  # 只认出 1 列，不如下一行多
    ws.append(["线别", "不认识", "交期", "年度"])
    ws.append([f"{tag}-L1", "x", "2026-03-01", 2025])
    ws.append([None, "只有不认识的列有值", None, None])  # 认出的列全空：跳过
    ws.append([None, None, "2026-03-02", "2024年"])
    buf = io.BytesIO()
    wb.save(buf)
    assert _upload(api, buf.getvalue(), tok).json() == {"imported": 2}
    rows = sql.all("SELECT * FROM rpt_register ORDER BY id DESC LIMIT 2")[::-1]
    assert [(r["order_text"], r["line_text"], r["due_text"], r["year_no"]) for r in rows] == [
        ("", f"{tag}-L1", "2026-03-01", 2025),
        ("", "", "2026-03-02", 2024),
    ]
    assert rows[0]["remark"] == ""
    # 导入的行没有订单也能再改
    rid = rows[0]["id"]
    upd = ok(api.put(f"/api/report/register/{rid}", m(order_text="", line_text=f"{tag}-L2", ver=rows[0]["ver"]), tok))
    assert upd["line_text"] == f"{tag}-L2"


def test_register_import_check_ignored_columns(w, api, sql):
    """导入前检查列名（不写库）：列名都相同 ignored 为空、可直接导入；不同的、对应同一列的第二列列出来；
    序号、创建 / 修改人与时间由系统记，不列出。"""
    tok = w.user(_emp(), "operator", _org(w))
    tag = "CHK-" + uid("")

    def sheet(*rows):
        wb = Workbook()
        for r in rows:
            wb.active.append(list(r))
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def check(content):
        return api.client.request(
            "POST",
            "/api/report/register/import" + q(check="true"),
            content=content,
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/octet-stream"},
        ).json()

    # 原手工登记表、本页导出的文件：没有要提示的列
    assert check(_manual_sheet(tag)) == {"total": 3, "ignored": [], "problems": []}
    system = ["序号", "* 订单", "创建人", "创建时间", "修改人", "修改时间", None]
    assert check(sheet(system, [1, tag, "a", "b", "c", "d"])) == {"total": 1, "ignored": [], "problems": []}
    # 列名不同的、与左边对应同一列的：按文件里的顺序列出；没有列名的不列
    mixed = sheet(["客户\n名称", "订单", "线别", "楼层", None, "数量"], ["x", f"{tag}-M", "L1", "3F", "y", 5])
    assert check(mixed) == {"total": 1, "ignored": ["客户 名称", "楼层", "数量"], "problems": []}
    assert sql.count("SELECT COUNT(*) FROM rpt_register WHERE order_text LIKE %s", f"{tag}%") == 0
    # 确认后导入：只导入列名相同的列
    assert _upload(api, mixed, tok).json() == {"imported": 1}
    r = sql.all("SELECT * FROM rpt_register WHERE order_text = %s", f"{tag}-M")[0]
    assert r["line_text"] == "L1" and r["remark"] == "" and r["ext"] is None
    # 内容的问题一次全部列出，同一种问题的行合成一条；导入时整个文件不导入
    org, org2 = sorted((_org(w), _org(w)))
    rename = "UPDATE sn_factory SET factory_name = %s WHERE factory_code = %s"
    sql.exec(rename, f"{tag}(宿迁)", org)
    sql.exec(rename, f"{tag}(宿迁)", org2)
    full = f"{tag}（宿迁）"
    many = sheet(
        ["订单", "年度", "生产组织", "交期"],
        [f"{tag}-B", 2026, full, None],
        [f"{tag}-B", 2026, full, None],
        [f"{tag}-B", "26", "不存在的组织", "9" * 65],
        [None, 2026, None, None],
        [None, None, None, None],
        [None, 2026, None, None],
        [None, 2026, None, None],
    )
    got = {x["code"].removeprefix("REPORT_REGISTER_IMPORT_"): x["params"] for x in check(many)["problems"]}
    assert {k: v["row"] for k, v in got.items()} == {
        "FACTORY_NEAR": "2～3",
        "FACTORY": 4,
        "TOO_LONG": 4,
        "YEAR": 4,
        "YEAR_ONLY": "5、7～8",
    }
    assert got["FACTORY_NEAR"]["near"] == f"{tag}(宿迁)（{org}）、{tag}(宿迁)（{org2}）"
    assert _upload(api, many, tok).json()["code"] == "REPORT_REGISTER_IMPORT_FACTORY_NEAR"
    assert sql.count("SELECT COUNT(*) FROM rpt_register WHERE order_text = %s", f"{tag}-B") == 0
    # 括号全角、半角视为相同，自动识别；两个组织只差括号时各认各的，混用的对应两个、不自动选
    sql.exec(rename, f"{tag}其他", org2)
    names = [full, f"{tag}(宿迁)", f"{tag}（宿迁)", f"{full}({org})"]
    same = sheet(["订单", "生产组织"], *([f"{tag}-S", n] for n in names))
    assert check(same) == {"total": 4, "ignored": [], "problems": []}
    assert _upload(api, same, tok).json() == {"imported": 4}
    saved = sql.all("SELECT factory_code FROM rpt_register WHERE order_text = %s", f"{tag}-S")
    assert [r["factory_code"] for r in saved] == [org] * 4
    sql.exec(rename, full, org2)
    exact = sheet(["订单", "生产组织"], [f"{tag}-E", full], [f"{tag}-E", f"{tag}(宿迁)"])
    assert _upload(api, exact, tok).json() == {"imported": 2}
    saved = sql.all("SELECT factory_code FROM rpt_register WHERE order_text = %s ORDER BY id", f"{tag}-E")
    assert [r["factory_code"] for r in saved] == [org2, org]
    mixed = check(sheet(["订单", "生产组织"], [f"{tag}-E", f"{tag}（宿迁)"]))["problems"]
    assert [x["code"] for x in mixed] == ["REPORT_REGISTER_IMPORT_FACTORY_NEAR"]
    # 没有认识的列：直接报错
    assert check(sheet(["客户"], ["x"]))["code"] == "REPORT_REGISTER_HEADER"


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

    # 默认（2026-12-10）：按最后修改时间从新到旧（c 刚改过；a、b 没改过按创建时间，同一秒按序号倒序）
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
    assert [x[9] for x in sheet[1:]] == [2024, 2026, None]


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
    "label_text",
    "line_text",
    "description",
    "due_text",
    "qc_sent_text",
    "qc_ok_text",
    "follow_text",
    "year_no",
    "factory_code",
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

        def add(label, after, tok=mgr):
            items = ok(api.post("/api/report/register/columns", m(label=label, after_key=after), tok))["items"]
            return next(c for c in items if c["label"] == label)

        # 所有页面账户都能改列（普通操作员、审计员也可以），每步记提交与操作日志
        x = add("客户", "order_text", op)
        y = add("颜色", "order_text", aud)  # 插在订单之后：排在「客户」前面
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
            *BUILTIN[1:3],
            x["key"],
            *BUILTIN[3:],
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

        # 删除列：只标删除（值保留在库里，接口不再返回），跟在后面的列接上，留痕
        before = _keys(api, mgr)
        ok(api.post(f"/api/report/register/columns/{z['id']}/delete", {}, mgr))
        after = _keys(api, mgr)
        assert after == [k for k in before if k != z["key"]]
        ok(api.post(f"/api/report/register/columns/{x['id']}/delete", {}, mgr))
        n = sql.count("SELECT COUNT(*) FROM rpt_register WHERE JSON_CONTAINS_PATH(ext, 'one', %s)", f'$."{x["key"]}"')
        assert n == 2, "值保留，后退 / 回滚时可恢复"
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
        # 删除的列名可以再用（只在在用的列之间不重名）
        ok(api.post(f"/api/report/register/columns/{y['id']}/delete", {}, mgr))
        assert sql.scalar("SELECT ext FROM rpt_register WHERE id = %s", row["id"]) is not None
        again = add("颜色", "remark")
        assert again["key"] != y["key"]
        got = ok(api.get("/api/report/register" + q(keyword=row["order_text"], sort="id", dir="asc"), op))["items"][0]
        assert got["ext"] == {}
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


# ---------------------------------------------------------------------- SN 报表（2026-12-09 移除）


def test_sn_report_removed(api, admin):
    """登记管理（2026-12-09）：SN 报表（执行订单批次数排行榜）整个移除，接口不再存在。"""
    for path in ("/api/report/sn", "/api/report/sn/export-check", "/api/report/sn/export"):
        assert api.client.get(path, headers={"Authorization": f"Bearer {admin}"}).status_code == 404, path


# ---------------------------------------------------------------------- 提交记录：后退、前进、撤销、发布、回滚


def _head(api, tok) -> dict:
    return ok(api.get("/api/report/register/history/head", tok)).body


def _row(api, tok, rid):
    got = ok(api.get("/api/report/register" + q(sort="id", dir="desc", page_size=200), tok))["items"]
    return next((x for x in got if x["id"] == rid), None)


def test_register_undo_redo_revert(w, api, sql):
    op = w.user(_emp(), "operator", _org(w))
    aud = w.user(_emp(), "auditor", _org(w))
    tag = "UNDO-" + uid("")
    a = ok(api.post("/api/report/register", m(order_text=f"{tag}-A"), op))
    ok(api.put(f"/api/report/register/{a['id']}", m(order_text=f"{tag}-A", line_text="L1", ver=1), op))
    b = ok(api.post("/api/report/register", m(order_text=f"{tag}-B", year_no=2026), op))
    h = _head(api, aud)
    assert h["undo"]["kind"] == "ROW_CREATE" and h["undo"]["summary"].endswith(f"{tag}-B") and h["redo"] is None
    # 页面显示的不是最新的那条（别人又改了）：拒绝
    assert api.post("/api/report/register/undo", m(expect_id=h["undo"]["id"] - 1), aud).code == (
        "REPORT_REGISTER_HISTORY_CHANGED"
    )
    # 后退两步（别的账户也能后退）：B 删掉，A 的修改撤销
    ok(api.post("/api/report/register/undo", m(expect_id=h["undo"]["id"]), aud))
    assert _row(api, op, b["id"]) is None
    ok(api.post("/api/report/register/undo", {}, aud))
    assert _row(api, op, a["id"])["line_text"] == ""
    # 前进两步：A 的修改回来，B 按原 id、原创建人恢复
    h = _head(api, op)
    assert h["redo"]["kind"] == "ROW_UPDATE"
    ok(api.post("/api/report/register/redo", m(expect_id=h["redo"]["id"]), op))
    assert _row(api, op, a["id"])["line_text"] == "L1"
    ok(api.post("/api/report/register/redo", {}, op))
    rb = _row(api, op, b["id"])
    assert rb["order_text"] == f"{tag}-B" and rb["year_no"] == 2026 and rb["created_by"] == b["created_by"]
    assert api.post("/api/report/register/redo", {}, op).code == "REPORT_REGISTER_NOTHING_TO_REDO"
    # 后退之后有新修改：不能再前进
    ok(api.post("/api/report/register/undo", {}, op))
    ok(
        api.put(
            f"/api/report/register/{a['id']}",
            m(order_text=f"{tag}-A", line_text="L2", ver=_row(api, op, a["id"])["ver"]),
            op,
        )
    )
    assert _head(api, op)["redo"] is None
    # 撤销某一条：A 的创建之后 A 又被改过，不能单独撤销
    create_a = sql.scalar(
        "SELECT id FROM rpt_register_commit WHERE kind = 'ROW_CREATE' AND row_id = %s ORDER BY id LIMIT 1", a["id"]
    )
    bad = api.post(f"/api/report/register/history/{create_a}/revert", {}, op)
    assert bad.code == "REPORT_REGISTER_HISTORY_CONFLICT" and f"#{a['id']}" in bad["message"]
    last = _head(api, op)["undo"]["id"]
    ok(api.post(f"/api/report/register/history/{last}/revert", {}, op))
    assert _row(api, op, a["id"])["line_text"] == "L1"
    assert api.post(f"/api/report/register/history/{last}/revert", {}, op).code == "REPORT_REGISTER_NOT_REVERTIBLE"
    # 后退那次「撤销」：被撤销的修改重新生效
    ok(api.post("/api/report/register/undo", {}, op))
    assert _row(api, op, a["id"])["line_text"] == "L2"
    # 提交记录：新的在前，带撤销标记；每步有操作日志
    hist = ok(api.get("/api/report/register/history" + q(row_id=a["id"]), op))
    kinds = [x["kind"] for x in hist["items"]]
    assert kinds[0] == "UNDO" and "REVERT" in kinds and "REDO" in kinds and kinds[-1] == "ROW_CREATE"
    for act in ("REPORT_REGISTER_UNDO", "REPORT_REGISTER_REDO", "REPORT_REGISTER_REVERT"):
        assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = %s AND result = 'OK'", act) >= 1
    detail = ok(api.get(f"/api/report/register/history/{last}", op))
    assert detail["changes"][0]["entity"] == "row" and detail["changes"][0]["after"]["line_text"] == "L2"
    assert "order_text" in detail["labels"]


def test_register_import_undo(w, api):
    op = w.user(_emp(), "operator", _org(w))
    order = "IMPUNDO-" + uid("")
    wb = Workbook()
    wb.active.append(["订单", "年度"])
    wb.active.append([f"{order}-1", 2026])
    wb.active.append([f"{order}-2", 2025])
    buf = io.BytesIO()
    wb.save(buf)
    assert _upload(api, buf.getvalue(), op).json() == {"imported": 2}
    h = _head(api, op)
    assert h["undo"]["kind"] == "IMPORT"
    ok(api.post("/api/report/register/undo", m(expect_id=h["undo"]["id"]), op))
    assert ok(api.get("/api/report/register" + q(keyword=order), op))["total"] == 0
    ok(api.post("/api/report/register/redo", {}, op))
    assert ok(api.get("/api/report/register" + q(keyword=order), op))["total"] == 2


def test_register_release_rollback_with_columns(w, api, sql, admin):
    _drop_test_cols(api, admin)
    op = w.user(_emp(), "operator", _org(w))
    tag = "RB-" + uid("")
    try:
        items = ok(api.post("/api/report/register/columns", m(label="批次", after_key="order_text"), op))["items"]
        col = next(c for c in items if c["label"] == "批次")
        r = ok(api.post("/api/report/register", m(order_text=f"{tag}-R", ext={col["key"]: "v1"}), op))
        layout_v1 = _keys(api, op)
        # 发布：版本名必填
        assert api.post("/api/report/register/releases", m(name=" "), op).code == "REPORT_REGISTER_RELEASE_NAME"
        rel = ok(api.post("/api/report/register/releases", m(name=f"{tag} 第一版", note="上线前"), op))
        v1 = rel["commit_id"]
        assert rel["items"][0]["name"] == f"{tag} 第一版" and v1 == _head(api, op)["head"]

        # 之后：改行、删列、加行、删行、再加一列
        ok(api.put(f"/api/report/register/{r['id']}", m(order_text=f"{tag}-R", ext={col["key"]: "v2"}, ver=1), op))
        ok(api.post(f"/api/report/register/columns/{col['id']}/delete", {}, op))
        s = ok(api.post("/api/report/register", m(order_text=f"{tag}-S"), op))
        ok(api.post(f"/api/report/register/{r['id']}/delete", {}, op))
        ok(api.post("/api/report/register/columns", m(label="其他", after_key="remark"), op))
        assert _row(api, op, r["id"]) is None

        # 回滚到发布的版本：R 回来（列和值都回来）、S 删掉、后加的列删掉、列顺序同发布时
        res = ok(api.post("/api/report/register/rollback", m(commit_id=v1), op))
        assert res["changes"] >= 4
        assert _keys(api, op) == layout_v1
        back = _row(api, op, r["id"])
        assert back["ext"] == {col["key"]: "v1"} and back["created_by"] == r["created_by"]
        assert _row(api, op, s["id"]) is None
        rb = sql.one("SELECT kind, summary, target_id FROM rpt_register_commit WHERE id = %s", res["commit_id"])
        assert rb["kind"] == "ROLLBACK" and f"{tag} 第一版" in rb["summary"] and rb["target_id"] == v1
        # 再回滚到同一版本：没有要恢复的
        assert api.post("/api/report/register/rollback", m(commit_id=v1), op).code == (
            "REPORT_REGISTER_NOTHING_TO_ROLLBACK"
        )
        # 回滚可以后退：回到回滚前
        ok(api.post("/api/report/register/undo", m(expect_id=res["commit_id"]), op))
        assert _row(api, op, r["id"]) is None and _row(api, op, s["id"]) is not None
        assert col["key"] not in _keys(api, op)
        # 提交记录上标出发布的版本
        hist = ok(api.get("/api/report/register/history" + q(page_size=200), op))["items"]
        assert next(x for x in hist if x["id"] == v1)["releases"] == [f"{tag} 第一版"]
        assert (
            sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_REGISTER_ROLLBACK' AND result = 'OK'") >= 1
        )
        assert (
            sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_REGISTER_RELEASE' AND result = 'OK'") >= 1
        )

        # 撤销「删除列」时已有同名的在用列：拒绝（先改名）
        ok(api.post("/api/report/register/columns", m(label="批次", after_key="remark"), op))
        del_col = sql.scalar(
            "SELECT id FROM rpt_register_commit WHERE kind = 'COL_DELETE' AND summary LIKE '删除列「批次」%%' "
            "ORDER BY id DESC LIMIT 1"
        )
        assert api.post(f"/api/report/register/history/{del_col}/revert", {}, op).code in (
            "REPORT_REGISTER_COL_RESTORE_DUP",
            "REPORT_REGISTER_HISTORY_CONFLICT",
        )
    finally:
        _drop_test_cols(api, admin)


def test_register_row_history_and_restore(w, api, sql):
    op = w.user(_emp(), "operator", _org(w))
    tag = "HIS-" + uid("")
    r = ok(api.post("/api/report/register", m(order_text=tag, line_text="L0"), op))
    ok(api.put(f"/api/report/register/{r['id']}", m(order_text=tag, line_text="L1", ver=1), op))
    ok(api.put(f"/api/report/register/{r['id']}", m(order_text=tag, line_text="L2", ver=2), op))
    h = ok(api.get(f"/api/report/register/{r['id']}/history", op))
    assert h["exists"] and [x["after"]["line_text"] for x in h["items"]] == ["L2", "L1", "L0"]
    first = h["items"][-1]["commit_id"]
    # 恢复到第一个版本
    ok(api.post(f"/api/report/register/{r['id']}/restore", m(commit_id=first), op))
    assert _row(api, op, r["id"])["line_text"] == "L0"
    assert api.post(f"/api/report/register/{r['id']}/restore", m(commit_id=first), op).code == (
        "REPORT_REGISTER_NOTHING_TO_ROLLBACK"
    )
    # 删除后：历史还在，可按原 id 恢复；不能恢复到「已删除」的版本
    ok(api.post(f"/api/report/register/{r['id']}/delete", {}, op))
    h = ok(api.get(f"/api/report/register/{r['id']}/history", op))
    assert not h["exists"] and h["items"][0]["after"] is None
    deleted_at = h["items"][0]["commit_id"]
    assert api.post(f"/api/report/register/{r['id']}/restore", m(commit_id=deleted_at), op).code == (
        "REPORT_REGISTER_ROW_VERSION_DELETED"
    )
    assert [x["after"] and x["after"]["line_text"] for x in h["items"]] == [None, "L0", "L2", "L1", "L0"]
    v_l1 = next(x["commit_id"] for x in h["items"] if x["after"] and x["after"]["line_text"] == "L1")
    ok(api.post(f"/api/report/register/{r['id']}/restore", m(commit_id=v_l1), op))
    back = _row(api, op, r["id"])
    assert back["line_text"] == "L1" and back["created_by"] == r["created_by"]
    assert api.post(f"/api/report/register/{r['id']}/restore", m(commit_id=999999999), op).code == (
        "REPORT_REGISTER_COMMIT_NOT_FOUND"
    )
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_REGISTER_RESTORE' AND result = 'OK'") >= 2


# ---------------------------------------------------------------------- 2026-12-10：生产组织、筛选、默认排序


def test_register_factory_filters_and_default_order(w, api, sql):
    """生产组织列（可空，须是已有组织）；按年度、生产组织（多个）、交期（日期格式的交期）筛选；
    默认按最后修改时间从新到旧；下拉选项含年度与全部组织。"""
    a, b = _org(w), _org(w)
    # 别的组织的普通操作员也能给任何组织登记（不按授权组织过滤）
    op = w.user(_emp(), "operator", _org(w))
    tag = "FAC-" + uid("")
    mk = lambda o, **kv: ok(api.post("/api/report/register", m(order_text=f"{tag}-{o}", **kv), op))  # noqa: E731
    r1 = mk("1", year_no="2026", factory_code=a, due_text="2026-03-01")
    r2 = mk("2", year_no="2026", factory_code=b, due_text="待定")
    r3 = mk("3", year_no="2025", due_text="2026-04-15")
    assert (r1["factory_code"], r2["factory_code"], r3["factory_code"]) == (a, b, None)
    assert api.post("/api/report/register", m(order_text="x", factory_code="NO-SUCH-ORG"), op).code == (
        "REPORT_REGISTER_FACTORY"
    )
    # 只填生产组织也算填了一列
    only = ok(api.post("/api/report/register", m(factory_code=a), op))
    ok(api.post(f"/api/report/register/{only['id']}/delete", {}, op))

    def ids(**kv):
        return [x["id"] for x in ok(api.get("/api/report/register" + q(keyword=tag, **kv), op))["items"]]

    # 默认：最后修改的在前（r1 刚改过排第一；r2、r3 没改过、按创建时间，同一时刻按序号倒序）
    sql.exec(
        "UPDATE rpt_register SET created_at = created_at - INTERVAL 1 HOUR WHERE id IN (%s, %s)", r2["id"], r3["id"]
    )
    ok(
        api.put(
            f"/api/report/register/{r1['id']}",
            m(order_text=r1["order_text"], year_no="2026", factory_code=a, due_text="2026-03-01", remark="改", ver=1),
            op,
        )
    )
    assert ids() == [r1["id"], r3["id"], r2["id"]]
    # 年度
    assert set(ids(year=2026)) == {r1["id"], r2["id"]}
    assert ids(year=2025) == [r3["id"]]
    # 生产组织：一个或多个（逗号分隔）；不传不限（含没填组织的行）
    assert ids(factory=a) == [r1["id"]]
    assert set(ids(factory=f"{a},{b}")) == {r1["id"], r2["id"]}
    assert len(ids()) == 3
    # 交期：只看日期格式的交期（「待定」不算），含两端
    assert set(ids(due_from="2026-03-01", due_to="2026-04-15")) == {r1["id"], r3["id"]}
    assert ids(due_from="2026-04-01") == [r3["id"]]
    assert ids(due_to="2026-03-31") == [r1["id"]]
    assert api.get("/api/report/register" + q(due_from="2026-05-01", due_to="2026-04-01"), op).code == "VALIDATION"
    # 按生产组织排序（空值排最后）
    assert ids(sort="factory_code", dir="asc")[-1] == r3["id"]
    # 导出：生产组织写「名称（编码）」，可再导入（按编码 / 名称认）
    tok = {"Authorization": f"Bearer {op}"}
    sheet = xlsx_rows(api.client.get("/api/report/register/export" + q(keyword=tag, factory=a), headers=tok).content)
    assert sheet[0][10] == "生产组织" and sheet[1][10] == f"组织{a}（{a}）"
    # 下拉选项
    o = ok(api.get("/api/report/register/options", op)).body
    assert {2026, 2025} <= set(o["years"]) and o["years"] == sorted(o["years"], reverse=True)
    assert {"code": a, "name": f"组织{a}", "enabled": True} in o["factories"]
    # 改生产组织留痕；后退恢复原组织
    ok(
        api.put(
            f"/api/report/register/{r2['id']}",
            m(order_text=r2["order_text"], year_no="2026", factory_code=a, due_text="待定", ver=1),
            op,
        )
    )
    detail = sql.scalar(
        "SELECT detail FROM sn_audit WHERE action = 'REPORT_REGISTER_UPDATE' AND request_no = %s", str(r2["id"])
    )
    assert f"生产组织：{b} → {a}" in detail
    head = ok(api.get("/api/report/register/history/head", op)).body
    ok(api.post("/api/report/register/undo", m(expect_id=head["undo"]["id"]), op))
    assert _row(api, op, r2["id"])["factory_code"] == b


def test_register_import_factory(w, api, sql):
    """导入认「生产组织」列：编码、名称、「名称（编码）」都认；不认识的整个文件不导入。"""
    a = _org(w)
    tok = w.user(_emp(), "operator", _org(w))
    tag = "IMPF-" + uid("")

    def sheet(*rows):
        wb = Workbook()
        wb.active.append(["订单", "生产组织", "年度"])
        for r in rows:
            wb.active.append(list(r))
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    got = _upload(
        api,
        sheet(
            (f"{tag}-1", a, 2026),
            (f"{tag}-2", f"组织{a}", 2026),
            (f"{tag}-3", f"组织{a}（{a}）", None),
            (f"{tag}-4", "", 2026),
        ),
        tok,
    )
    assert got.json() == {"imported": 4}
    rows = sql.all("SELECT order_text, factory_code FROM rpt_register WHERE order_text LIKE %s ORDER BY id", f"{tag}%")
    assert [r["factory_code"] for r in rows] == [a, a, a, None]
    bad = _upload(api, sheet((f"{tag}-5", a, 2026), (f"{tag}-6", "不存在的组织", 2026)), tok).json()
    assert bad["code"] == "REPORT_REGISTER_IMPORT_FACTORY" and bad["params"]["row"] == 3
    assert sql.count("SELECT COUNT(*) FROM rpt_register WHERE order_text = %s", f"{tag}-5") == 0


# ------------------------------------------- 2026-12-15：按列条件筛选、批量新增 / 修改 / 删除


def test_register_column_conditions(w, api, admin):
    """按列条件（cond）：包含、等于、为空、不为空，内置列、年度、生产组织、新增列都可以；几条之间为「且」；导出同样生效。"""
    a = _org(w)
    op = w.user(_emp(), "operator", _org(w))
    tag = "COND-" + uid("")
    col = ok(api.post("/api/report/register/columns", m(label="客户" + uid("")[-6:], after_key="remark"), admin))
    ck = next(c["key"] for c in col["items"] if not c["builtin"] and c["label"].startswith("客户"))
    mk = lambda o, **kv: ok(api.post("/api/report/register", m(order_text=f"{tag}-{o}", **kv), op))  # noqa: E731
    r1 = mk("1", qc_ok_text="2026-12-01", follow_text="张丽", factory_code=a, year_no="2026", ext={ck: "华为"})
    r2 = mk("2", follow_text="王强", ext={ck: "中兴"})
    r3 = mk("3", qc_ok_text="待定")

    def ids(*conds):
        r = ok(api.get("/api/report/register" + q(keyword=tag, cond=json.dumps(list(conds))), op))
        return sorted(x["id"] for x in r["items"])

    c = lambda k, o, v=None: {"key": k, "op": o, "value": v}  # noqa: E731
    assert ids(c("qc_ok_text", "empty")) == [r2["id"]]
    assert ids(c("qc_ok_text", "filled")) == [r1["id"], r3["id"]]
    assert ids(c("follow_text", "like", "丽")) == [r1["id"]]
    assert ids(c("follow_text", "eq", "王")) == []
    assert ids(c("year_no", "empty")) == [r2["id"], r3["id"]]
    assert ids(c("year_no", "eq", "2026")) == [r1["id"]]
    assert ids(c("factory_code", "filled")) == [r1["id"]]
    assert ids(c(ck, "like", "兴")) == [r2["id"]]
    assert ids(c(ck, "empty")) == [r3["id"]]
    # 「且」；没填值的「包含 / 等于」不起作用
    assert ids(c("qc_ok_text", "filled"), c(ck, "filled")) == [r1["id"]]
    assert ids(c("follow_text", "like", "")) == [r1["id"], r2["id"], r3["id"]]
    # 不认识的列、条件：参数不合法
    assert api.get("/api/report/register" + q(cond=json.dumps([c("nope", "empty")])), op).code == "VALIDATION"
    assert api.get("/api/report/register" + q(cond=json.dumps([c("remark", "xx")])), op).code == "VALIDATION"
    assert api.get("/api/report/register" + q(cond="not-json"), op).code == "VALIDATION"
    # 导出按同样的条件
    raw = api.get("/api/report/register/export" + q(keyword=tag, cond=json.dumps([c(ck, "filled")])), op)
    assert raw.status == 200 and len(xlsx_rows(raw.raw)) == 1 + 2


def test_register_batch_create_update_delete(w, api, sql):
    """批量新增（粘贴 / 复制）、批量修改一列、批量删除：各合成一条提交（一次后退整批撤销），操作痕迹逐行记。"""
    op = w.user(_emp(), "operator", _org(w))
    aud = w.user(_emp(), "auditor", _org(w))
    tag = "BAT-" + uid("")
    rows = [m(order_text=f"{tag}-{i}", line_text="A线", year_no="2026") for i in range(3)]
    got = ok(api.post("/api/report/register/batch-create", m(rows=rows, source="paste"), op))
    assert got["created"] == 3 and [x["order_text"] for x in got["items"]] == [f"{tag}-{i}" for i in range(3)]
    ids = [x["id"] for x in got["items"]]
    assert ids == sorted(ids)
    h = _head(api, aud)
    assert h["undo"]["kind"] == "ROW_CREATE" and h["undo"]["summary"].startswith("粘贴新增 3 行")
    n_audit = "SELECT COUNT(*) FROM sn_audit WHERE action = %s AND result = 'OK' AND request_no IN (%s, %s, %s)"
    assert sql.count(n_audit, "REPORT_REGISTER_CREATE", *map(str, ids)) == 3
    # 有一行不合法：整批不新增，说明带行号
    bad = api.post("/api/report/register/batch-create", m(rows=[m(order_text="ok"), m(order_text=" ")]), op)
    assert bad.code == "REPORT_REGISTER_BATCH_ROW" and bad.body["params"]["row"] == 2
    assert api.post("/api/report/register/batch-create", m(rows=[]), op).code == "VALIDATION"
    many = [m(order_text="x")] * 501
    assert api.post("/api/report/register/batch-create", m(rows=many), op).code == "REPORT_REGISTER_BATCH_TOO_MANY"

    # 批量修改一列：带各行的 ver；值没变的行跳过；一条提交
    refs = [m(id=x["id"], ver=x["ver"]) for x in got["items"]]
    ok(
        api.put(
            f"/api/report/register/{ids[0]}",
            m(order_text=f"{tag}-0", line_text="A线", year_no="2026", qc_ok_text="2026-12-15", ver=1),
            op,
        )
    )
    stale = api.post("/api/report/register/batch-update", m(items=refs, key="qc_ok_text", value="2026-12-15"), op)
    assert stale.code == "REPORT_REGISTER_CHANGED"
    refs[0]["ver"] = 2
    up = ok(api.post("/api/report/register/batch-update", m(items=refs, key="qc_ok_text", value="2026-12-15"), op))
    assert up["updated"] == 2 and all(x["qc_ok_text"] == "2026-12-15" for x in up["items"])
    h = _head(api, aud)
    assert h["undo"]["kind"] == "ROW_UPDATE" and "批量修改 2 行" in h["undo"]["summary"]
    assert sql.count(n_audit, "REPORT_REGISTER_UPDATE", *map(str, ids)) == 3
    # 清空一列；改到一列都没有值的行拒绝；不认识的列
    refs = [m(id=x["id"], ver=x["ver"]) for x in up["items"]]
    up = ok(api.post("/api/report/register/batch-update", m(items=refs, key="line_text", value=""), op))
    assert all(x["line_text"] == "" for x in up["items"])
    assert api.post("/api/report/register/batch-update", m(items=refs, key="nope", value="1"), op).code == (
        "REPORT_REGISTER_COL_NOT_FOUND"
    )
    # 一次后退：整批修改撤销
    ok(api.post("/api/report/register/undo", {}, aud))
    assert {_row(api, op, i)["line_text"] for i in ids} == {"A线"}

    # 批量删除：一条提交、逐行痕迹（记被删行内容）；一次后退整批恢复（原 id）
    ok(api.post("/api/report/register/batch-delete", m(items=[m(id=i) for i in ids]), op))
    assert all(_row(api, op, i) is None for i in ids)
    h = _head(api, aud)
    assert h["undo"]["kind"] == "ROW_DELETE" and h["undo"]["summary"].startswith("批量删除 3 行")
    assert sql.count(n_audit, "REPORT_REGISTER_DELETE", *map(str, ids)) == 3
    ok(api.post("/api/report/register/undo", {}, aud))
    assert [_row(api, op, i)["order_text"] for i in ids] == [f"{tag}-{i}" for i in range(3)]
    # 有一行已不存在：整批不删
    ok(api.post(f"/api/report/register/{ids[2]}/delete", {}, op))
    gone = api.post("/api/report/register/batch-delete", m(items=[m(id=i) for i in ids]), op)
    assert gone.code == "REPORT_REGISTER_NOT_FOUND" and _row(api, op, ids[0]) is not None
