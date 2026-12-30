"""SN 导入：系统定的固定模板（2026-12-29 起 9 列：生产订单号、附件项次、物料编码、完整 SN、流水位数、进制位数、
SN1十进制流水号、SN2、SN2十进制流水号；物料行按 生产订单号 + 物料编码 + 附件项次 找，PI、生产组织按单据带出）；
旧模板的列（PI、ERP行号、流水号、米数、产品单位、生产组织编号、生产组织，即分配页「已分配」下载的 15 列）文件里有时
照旧读、照旧检查（本文件多数用例按旧模板的 15 列造文件，守住旧文件的导入结果不变）；客户编码不在模板里，取单据的；
按列名认列、顺序不限、其他列不读；
逐行按订单快照检查（PI、单据、ERP行号、物料编码、附件项次、生产组织须与单据一致；单据已有生成或已分配的号不能导入），
先检查后确定导入，有一行不能导入整个文件不导入；
导入的号进号池（待分配，号池结构不变：单据序号 0，行号、流水号等在导入记录），之后生成撞上导入的号整次回滚；
推送 / 拉取 / 转出给 MES 的明细字段都有值；分配后可与生成的号一样转移（所在物料行记在导入记录，不计已生成数）；
普通操作员只能导入、查看授权组织的单据。"""

from __future__ import annotations

import io

from conftest import MES, emp, m, ok, uid, xlsx_rows
from openpyxl import Workbook

from app.core.encoding import DEFAULT_CHARSETS
from app.modules.sn.services import sn_export
from app.modules.sn.services.sn_import import HEADERS as FULL

#: 旧模板（2026-12-29 精简前）的 15 列 = 分配页「已分配」下载的列；xlsx 默认按它造文件
LEGACY = list(sn_export.FILE_HEADERS)

#: rec 的字段 → 列名（旧模板）
COL = {
    "pi": "PI",
    "bill": "单据编号",
    "seq": "ERP行号",
    "material": "物料编码",
    "sn": "完整 SN",
    "seq_len": "流水位数",
    "base": "进制位数",
    "serial": "流水号",
    "dec": "十进制流水号",
    "attach": "附件项次",
    "length": "米数",
    "unit": "产品单位",
    "org": "生产组织编号",
    "org_name": "生产组织",
    "sn2": "第二SN",
}
#: rec 的字段 → 列名（2026-12-29 起的模板里改了名或新增的列；其余列名同旧模板）
NEW_COL = {"bill": "生产订单号", "dec": "SN1十进制流水号", "sn2": "SN2", "dec2": "SN2十进制流水号"}
#: 别名列 → 字段
ALIAS = {
    "SN": "sn",
    "sn": "sn",
    "物料编号": "material",
    " pi ": "pi",
    "单据 编号": "bill",
    "行号": "seq",
    "单据行号": "seq",
    "十进制流水": "dec",
}
ALIAS |= {f"* {v}": k for k, v in (COL | NEW_COL).items()} | {f"＊{v}": k for k, v in (COL | NEW_COL).items()}


def dec_of(serial: str, base: str) -> str:
    """流水号按进制默认字符表换算的十进制（换算不了时给 "1"，留给被测的流水号检查报错）。"""
    chars = DEFAULT_CHARSETS.get(int(base) if str(base).isdigit() else 0)
    if not serial or not chars or any(ch not in chars for ch in serial):
        return "1"
    return str(sum(chars.index(ch) * int(base) ** i for i, ch in enumerate(reversed(serial))))


def rec(pi, bill, sn, org, **kw) -> dict:
    """一行（默认对上 mk 建的单据第 1 行：物料 M1、附件项次 1、米数 100、生产组织名称「组织{org}」），
    kw 按字段名改；没给十进制流水号时按流水号换算（与流水号一致）。"""
    r = dict(
        pi=pi,
        bill=bill,
        seq="1",
        material="M1",
        sn=sn,
        seq_len="6",
        base="10",
        serial="000001",
        attach="1",
        length="100",
        unit="",
        org=org,
        org_name=f"组织{org}",
    )
    r.update(kw)
    if "dec" not in kw:
        r["dec"] = dec_of(str(r["serial"] or ""), str(r["base"] or ""))
    return r


def xlsx(*rows, headers=LEGACY) -> bytes:
    """rows 为 rec 的 dict（按 headers 的列名取值；不是模板列名的按原样作键）；headers = None 不写表头。
    默认按旧模板的 15 列（守住旧文件的导入结果）；按现在的模板造文件传 headers=FULL。"""
    by_name = {v: k for k, v in COL.items()} | {v: k for k, v in NEW_COL.items()} | ALIAS
    wb = Workbook()
    ws = wb.active
    if headers is not None:
        ws.append(list(headers))
    for r in rows:
        ws.append([r.get(by_name.get(h, h)) for h in headers or LEGACY])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def upload(api, path: str, content: bytes, token: str):
    from conftest import Res

    r = api.client.request(
        "POST",
        path,
        content=content,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"},
    )
    data = r.json() if "json" in r.headers.get("content-type", "") and r.content else None
    return Res(r.status_code, data, r.content)


def check(api, content: bytes, token: str):
    return upload(api, "/api/sn-import/check", content, token)


def run(api, content: bytes, token: str, name: str = "t.xlsx"):
    return upload(api, f"/api/sn-import?file_name={name}", content, token)


def codes(res) -> dict[int, list[str]]:
    return {x["row"]: [i["code"] for i in x["issues"]] for x in res["issues"]}


def issue(res, row: int, n: int = 0) -> dict:
    return next(x for x in res["issues"] if x["row"] == row)["issues"][n]


def mk(w, *lines, org=None, customer="C1"):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, customer, pi, *lines)
    return org, pi, bill


def get_bytes(api, path: str, token: str) -> bytes:
    r = api.client.get(path, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200, r.text[:300]
    return r.content


def test_template_marks_required_columns(w, api, sql):
    """模板（2026-12-29 起 11 列，米数、产品单位放在最后）：必填列名前带 *、标红并带批注；第二张表「填写说明」
    逐列写明是否必填、要求与示例，再列出可另加的旧模板的另 5 列（都选填）；下载的模板直接填好就能导入（表头里的 *
    不参与比较）：PI、ERP行号、生产组织按单据带出，流水号按十进制流水号换算，产品单位没填按物料行带出（这一行没有，
    为空）。分配页「已分配」下载的列不随模板变。"""
    import openpyxl

    content = get_bytes(api, "/api/sn-import/template", w.admin)
    wb = openpyxl.load_workbook(io.BytesIO(content))
    assert wb.sheetnames == ["SN导入", "填写说明"]
    ws = wb["SN导入"]
    head = [c.value for c in ws[1]]
    assert head == [
        "*生产订单号",
        "*附件项次",
        "*物料编码",
        "*完整 SN",
        "*流水位数",
        "*进制位数",
        "*SN1十进制流水号",
        "SN2",
        "SN2十进制流水号",
        "米数",
        "产品单位",
    ]
    assert ws.max_row == 1, "只有表头，没有示例数据行"
    reds = {c.value for c in ws[1] if c.font.color is not None and c.font.color.rgb.endswith("C00000")}
    assert reds == {h for h in head if h.startswith("*")}
    assert all(c.comment is not None and c.comment.text.startswith(("必填", "选填")) for c in ws[1])
    guide = [r for r in wb["填写说明"].iter_rows(values_only=True)]
    assert guide[0] == ("列名", "是否必填", "填写要求", "示例")
    req = {r[0]: r[1] for r in guide[1 : len(FULL) + 1]}
    assert req == {h.lstrip("*"): "必填" if h.startswith("*") else "选填" for h in head}
    # 可另加的列：旧模板的另 5 列，都选填
    at = next(i for i, r in enumerate(guide) if str(r[0] or "").startswith("可另加的列"))
    extra = {r[0]: r[1] for r in guide[at + 1 : at + 6]}
    assert extra == dict.fromkeys(["PI", "ERP行号", "流水号", "生产组织编号", "生产组织"], "选填")
    assert guide[at + 6] == (None, None, None, None), "旧模板的列之后空一行再写说明"
    assert any(str(r[0] or "").startswith("5. 米数、产品单位逐行处理") for r in guide[at + 7 :]), "说明里写了带出"
    # 用模板的表头（带 *）直接导入
    org, pi, bill = mk(w, ("M1", 1))
    a = uid("SA")
    by_name = {v: k for k, v in (COL | NEW_COL).items()}
    wb["SN导入"].append([rec(pi, bill, a, org).get(by_name[h.lstrip("*")]) for h in head])
    out = io.BytesIO()
    wb.save(out)
    r = ok(check(api, out.getvalue(), w.admin))
    assert (r["total"], r["ok"], r["pis"], r["bills"]) == (1, 1, 1, 1), str(r)
    ok(run(api, out.getvalue(), w.admin))
    x = sql.one("SELECT * FROM sn_import_item WHERE sn = %s", a)
    got = (x["pi_no"], x["bill_seq"], x["factory_code"], x["serial_text"], x["seq_dec"], x["length_text"], x["unit"])
    assert got == (pi, 1, org, "000001", 1, "100", ""), got
    assert [h.lstrip("*") for h in head] == FULL
    assert LEGACY == [
        "PI",
        "单据编号",
        "附件项次",
        "物料编码",
        "ERP行号",
        "完整 SN",
        "流水位数",
        "进制位数",
        "流水号",
        "十进制流水号",
        "米数",
        "产品单位",
        "生产组织编号",
        "生产组织",
        "SN2",
    ], "分配页「已分配」下载的列不随模板变（仍为精简前的 15 列，2026-12-29；最后一列 2026-12-30 改名 SN2）"


def test_check_lists_every_bad_row_and_import_is_all_or_nothing(w, api, sql):
    org, pi, bill = mk(w, ("M1", 2), ("M2", 2, "200", "22"))
    org2, pi2, bill2 = mk(w, ("M1", 1))
    _, pi3, bill3 = mk(w, ("M3", 1, "", ""), org=org)
    # 另一张已生成的单据：号在号池里，单据本身也不能再导入
    _, pig, billg = mk(w, ("M1", 1), ("M2", 1, "200", "22"), org=org)
    p = "I" + uid("").replace("-", "")
    ok(w.bind_pi(pig, w.rule(p, with_length=False, pi=pig)))
    w.generate(pig, lines=[(billg, 1)])
    pooled = sql.scalar("SELECT sn FROM sn_item WHERE pi_no = %s ORDER BY seq_dec LIMIT 1", pig)
    a = uid("SA")
    rows = [
        rec(pi, bill, a, org),  # 2 可导入
        rec(pi, bill, a, org),  # 3 文件内重复
        rec(pi, bill, pooled, org),  # 4 号池已有
        rec(pi, "NO-SUCH-BILL", uid("S"), org),  # 5 单据不在快照
        rec(pi2, bill, uid("S"), org),  # 6 PI 与单据不符
        rec(pi, bill, None, org),  # 7 SN 为空
        rec(pi, bill, "A B", org),  # 8 SN 含空白
        {},  # 空行跳过
        rec(pi2, bill2, 123456789012, org2),  # 10 数字 SN 按文本；生产组织编号、名称相符
        rec(pi2, bill2, uid("S"), org),  # 11 生产组织编号与单据不符
        rec(pi2, bill2, uid("S"), org2, org_name="别的组织"),  # 12 编号相符、生产组织名称不符
        rec(pi, bill, uid("S"), org),  # 13 可导入（模板没有客户编码列，客户取单据的）
        rec(pi, bill, uid("S"), org, seq="9"),  # 14 行号不在单据里
        rec(pi, bill, uid("S"), org, seq="x"),  # 15 行号不是正整数
        rec(pi, bill, uid("S"), org, material="M2"),  # 16 第 1 行不是 M2
        rec(pi, bill, uid("S"), org, seq="2", material="M2", attach="29", length="200"),  # 17 附件项次不符
        rec(pi, bill, uid("S"), org, length="150"),  # 18 米数与金蝶不同：导入的米数覆盖金蝶值，不报
        rec(pi3, bill3, uid("S"), org, material="M3", attach="Z1", length=""),  # 19 该行没有附件项次：不能导入
        rec(pi, bill, uid("S"), org, base="8"),  # 20 进制不对
        rec(pi, bill, uid("S"), org, seq_len="13", serial="0" * 13),  # 21 流水位数超过 12（流水号也超长）
        rec(pi, bill, uid("S"), org, serial="00001"),  # 22 流水号位数不对
        rec(pi, bill, uid("S"), org, base="32", serial="00000W"),  # 23 32 进制只到 V
        rec(pi, bill, uid("S"), org, base="16", serial="00000a"),  # 24 字母要大写
        rec(pi, bill, uid("S"), org, material="", serial="", dec=""),  # 25 必填为空（流水号选填）
        rec(pig, billg, uid("S"), org, seq="2", material="M2", attach="22", length="200"),  # 26 单据已有生成的号
        rec(pi, bill, uid("S"), org, serial="000002", dec="1"),  # 27 流水号与十进制流水号不符
        rec(pi, bill, uid("S"), org, serial="", dec="1000000"),  # 28 十进制流水号超出 10 进制 6 位
        rec(pi, bill, uid("S"), org, serial="", dec="-1"),  # 29 十进制流水号不是非负整数
        rec(pi, bill, uid("S"), org, serial="", dec="42"),  # 30 流水号不填：按十进制流水号换算
        rec(pi, bill, uid("S"), "", org_name=f"组织{org}"),  # 31 生产组织编号不填：按生产组织名称对照
        rec(pi, bill, uid("S"), "", org_name="别的组织"),  # 32 没填编号、生产组织名称与单据不符
        rec(pi, bill, uid("S"), org, org_name=""),  # 33 生产组织为空：2026-12-29 起选填，按单据带出，可导入
    ]
    r = ok(check(api, xlsx(*rows), w.admin))
    assert (r["total"], r["ok"], r["bad"], r["importable"]) == (31, 7, 24, False), str(r)
    assert codes(r) == {
        3: ["FILE_DUP"],
        4: ["IN_POOL"],
        5: ["BILL_NOT_FOUND"],
        6: ["PI_MISMATCH"],
        7: ["EMPTY"],
        8: ["SN_SPACE"],
        11: ["ORG_MISMATCH"],
        12: ["ORG_NAME_MISMATCH"],
        14: ["LINE_NOT_FOUND"],
        15: ["SEQ_INVALID"],
        16: ["MATERIAL_MISMATCH"],
        17: ["ATTACH_MISMATCH"],
        19: ["LINE_NO_ATTACH"],
        20: ["BASE_INVALID"],
        21: ["TOO_LONG", "SEQ_LEN_INVALID"],
        22: ["SERIAL_LEN_MISMATCH"],
        23: ["SERIAL_CHAR_INVALID"],
        24: ["SERIAL_CHAR_INVALID"],
        25: ["EMPTY", "EMPTY"],
        26: ["BILL_HAS_SN"],
        27: ["SERIAL_DEC_MISMATCH"],
        28: ["DEC_OVERFLOW"],
        29: ["DEC_INVALID"],
        32: ["ORG_MISMATCH"],
    }, codes(r)
    assert issue(r, 3)["params"] == {"row": 2}
    assert issue(r, 7)["params"] == {"column": "sn"}
    assert issue(r, 11)["params"] == {"bill_no": bill2, "factory": f"{org2} 组织{org2}"}
    assert issue(r, 12)["params"] == {"factory": org2, "name": f"组织{org2}"}
    assert issue(r, 14)["params"] == {"bill_no": bill, "seq": 9}
    assert issue(r, 16)["params"] == {"bill_no": bill, "seq": 1, "material": "M1"}
    assert issue(r, 17)["params"] == {"bill_no": bill, "seq": 2, "attach": "22"}
    assert issue(r, 19)["params"] == {"bill_no": bill3, "seq": 1}
    assert issue(r, 22)["params"] == {"len": 6}
    assert issue(r, 23)["params"]["base"] == 32
    assert [i["params"]["column"] for i in next(x for x in r["issues"] if x["row"] == 25)["issues"]] == [
        "material",
        "dec_in",
    ]
    assert issue(r, 26)["params"] == {"bill_no": billg, "count": 1}
    assert issue(r, 27)["params"] == {"serial": "000002", "dec": 2}
    assert issue(r, 28)["params"] == {"base": 10, "len": 6, "max": 999999}
    assert issue(r, 32)["params"] == {"bill_no": bill, "factory": f"{org} 组织{org}"}
    rej = run(api, xlsx(*rows), w.admin)
    assert (rej.status, rej.code) == (400, "IMPORT_HAS_ISSUES"), str(rej)
    assert sql.count("SELECT COUNT(*) FROM sn_import_item WHERE sn IN (%s, %s)", a, "123456789012") == 0
    assert sql.count(
        "SELECT COUNT(*) FROM sn_audit WHERE action = 'SN_IMPORT' AND result = 'FAIL' AND operator = 'admin' "
        "AND error_msg LIKE %s",
        "%24 行不能导入%",
    )


def test_bill_with_generated_or_allocated_sns_cannot_import(w, api, sql):
    """单据在本系统已有生成的号（不论哪个物料行、是否已分配）或已分配的导入号时不能导入；
    只有待分配的导入号时可以继续导入；号删掉后又可以导入。"""
    org, pi, bill = mk(w, ("M1", 2), ("M2", 2, "200", "22"))
    line2 = dict(seq="2", material="M2", attach="22", length="200")
    # 只有待分配的导入号：同一单据可分几次导入
    ok(run(api, xlsx(rec(pi, bill, uid("SA"), org)), w.admin))
    ok(run(api, xlsx(rec(pi, bill, uid("SB"), org, serial="000002")), w.admin))
    # 导入的号已分配：整张单据不能再导入（别的物料行也不行）
    w.allocate(pi, lines=[(bill, 0)])
    r = ok(check(api, xlsx(rec(pi, bill, uid("SC"), org, **line2)), w.admin))
    assert codes(r) == {2: ["BILL_HAS_SN"]} and issue(r, 2)["params"] == {"bill_no": bill, "count": 2}, str(r)
    # 生成的号（还待分配）挂在第 1 行：导入到第 2 行也不能
    _, pi2, bill2 = mk(w, ("M1", 2), ("M2", 2, "200", "22"), org=org)
    p = "B" + uid("").replace("-", "")
    ok(w.bind_pi(pi2, w.rule(p, with_length=False, pi=pi2)))
    w.generate(pi2, lines=[(bill2, 1)])
    rej = run(api, xlsx(rec(pi2, bill2, uid("SD"), org, **line2)), w.admin)
    assert (rej.status, rej.code) == (400, "IMPORT_HAS_ISSUES"), str(rej)
    r = ok(check(api, xlsx(rec(pi2, bill2, uid("SD"), org, **line2)), w.admin))
    assert codes(r) == {2: ["BILL_HAS_SN"]} and issue(r, 2)["params"] == {"bill_no": bill2, "count": 2}, str(r)
    # 号删掉后单据没有号了：可以导入
    ok(w.delete(pi2, bills=[bill2]))
    ok(run(api, xlsx(rec(pi2, bill2, uid("SD"), org, **line2)), w.admin))


def test_import_registers_every_column_and_blocks_reimport(w, api, sql):
    org, pi, bill = mk(w, ("M1", 2), ("M2", 1, "0200", "22"))
    a, b, c = uid("SA"), uid("SB"), uid("SC")
    content = xlsx(
        rec(pi, bill, a, org, serial="00A1Z", seq_len="5", base="36", unit="M"),
        rec(pi, bill, b, org, seq="2", material="M2", attach="22", length="0200", serial="000002"),
        # 流水号、生产组织编号不填：流水号按十进制流水号换算（补前导 0），生产组织取单据的
        rec(pi, bill, c, "", serial="", dec="1295", seq_len="3", base="36", org_name=f"组织{org}"),
    )
    r = ok(check(api, content, w.admin))
    assert (r["total"], r["ok"], r["importable"], r["pis"], r["bills"]) == (3, 3, True, 1, 1), str(r)
    done = ok(run(api, content, w.admin, "旧号.xlsx"))
    assert (done["qty"], done["pis"], done["bills"]) == (3, 1, 1)
    rows = sql.all("SELECT * FROM sn_import_item WHERE import_no = %s ORDER BY row_no", done["import_no"])
    cols = (
        "sn",
        "pi_no",
        "bill_no",
        "bill_seq",
        "cur_bill_seq",
        "material_code",
        "attach_no",
        "length_text",
        "serial_text",
        "seq_base",
        "seq_len",
        "seq_dec",
        "unit",
        "customer_code",
        "factory_code",
        "row_no",
    )
    assert [tuple(x[k] for k in cols) for x in rows] == [
        (a, pi, bill, 1, 1, "M1", "1", "100", "00A1Z", 36, 5, 10 * 36**2 + 1 * 36 + 35, "M", "C1", org, 2),
        (b, pi, bill, 2, 2, "M2", "22", "0200", "000002", 10, 6, 2, "", "C1", org, 3),
        (c, pi, bill, 1, 1, "M1", "1", "100", "0ZZ", 36, 3, 1295, "", "C1", org, 4),
    ]
    assert rows[0]["file_name"] == "旧号.xlsx"
    # 号池结构不变：单据序号 0、流水归属空串、十进制流水为导入记录 id；物料、附件项次、米数、客户照常存
    items = sql.all("SELECT * FROM sn_item WHERE sn IN (%s, %s) ORDER BY sn", a, b)
    assert sql.scalar("SELECT gen_org_code FROM sn_item WHERE sn = %s", c) == org
    assert {
        x["sn"]: (x["origin"], x["status"], x["bill_seq"], x["seq_pi_no"], x["seq_dec"], x["rule_version_id"])
        for x in items
    } == {
        a: ("IMPORT", "PENDING_ALLOC", 0, "", rows[0]["id"], 0),
        b: ("IMPORT", "PENDING_ALLOC", 0, "", rows[1]["id"], 0),
    }
    assert {
        x["sn"]: (x["material_code"], x["attach_no"], x["length_text"], x["customer_code"], x["gen_org_code"])
        for x in items
    } == {a: ("M1", "1", "100", "C1", org), b: ("M2", "22", "0200", "C1", org)}
    au = sql.one(
        "SELECT * FROM sn_audit WHERE action = 'SN_IMPORT' AND result = 'OK' AND batch_no = %s", done["import_no"]
    )
    assert (au["pi_no"], au["bill_no"], au["factory_code"], au["qty"]) == (pi, bill, org, 3)
    # 列表：按 PI、SN 前缀、导入单号筛选；带导入时的列与当前挂靠
    lst = ok(api.get(f"/api/sn-import/items?pi={pi}", w.admin))
    assert [x["sn"] for x in lst["items"]] == [c, b, a] and lst["total"] == 3
    x = lst["items"][2]
    assert (x["bill_seq"], x["cur_bill_seq"], x["serial_text"], x["seq_base"], x["seq_len"], x["unit"]) == (
        1,
        1,
        "00A1Z",
        36,
        5,
        "M",
    )
    assert (x["material_code"], x["attach_no"], x["length"], x["customer_code"]) == ("M1", "1", "100", "C1")
    assert (x["status"], x["cur_pi"], x["cur_bill"]) == ("PENDING_ALLOC", pi, bill)
    assert ok(api.get(f"/api/sn-import/items?sn={a}", w.admin))["total"] == 1
    assert ok(api.get(f"/api/sn-import/items?import_no={done['import_no']}", w.admin))["total"] == 3
    # 再导入同一枚号：已导入（号也在号池里，只报「已导入」）
    again = ok(check(api, xlsx(rec(pi, bill, a, org)), w.admin))
    assert codes(again) == {2: ["IMPORTED"]}
    assert again["issues"][0]["issues"][0]["params"] == {"import_no": done["import_no"]}


def test_customer_code_comes_from_bill(w, api, sql):
    """模板没有客户编码列：导入记录与号池的客户编码取单据的；单据没有客户编码也能导入；
    旧模板里的「客户编码」列（带 * 或不带、填什么）不读，不影响检查与导入。"""
    org, pi, bill = mk(w, ("M1", 2), customer="")
    a, b = uid("SA"), uid("SB")
    ok(run(api, xlsx(rec(pi, bill, a, org)), w.admin))
    old = [*FULL, "*客户编码"]
    content = xlsx({**rec(pi, bill, b, org, serial="000002"), "*客户编码": "C9"}, headers=old)
    r = ok(check(api, content, w.admin))
    assert (r["total"], r["ok"], r["importable"]) == (1, 1, True), str(r)
    ok(run(api, content, w.admin))
    got = {
        x["sn"]: x["customer_code"]
        for x in sql.all("SELECT sn, customer_code FROM sn_import_item WHERE sn IN (%s, %s)", a, b)
    }
    assert got == {a: "", b: ""}, "取单据的客户编码（为空）"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE sn IN (%s, %s) AND customer_code = ''", a, b) == 2
    org2, pi2, bill2 = mk(w, ("M1", 1), customer="C7")
    c = uid("SC")
    ok(run(api, xlsx({**rec(pi2, bill2, c, org2), "客户编码": "C9"}, headers=[*FULL, "客户编码"]), w.admin))
    assert sql.scalar("SELECT customer_code FROM sn_import_item WHERE sn = %s", c) == "C7"
    assert sql.scalar("SELECT customer_code FROM sn_item WHERE sn = %s", c) == "C7"


def test_generation_refuses_imported_sn(w, api, sql):
    """导入了将来规则会生成的号（导入到同一 PI 的另一张单据）：生成整次回滚、不跳号；号池、最大号不变。"""
    org, pi, bill = mk(w, ("M1", 3))
    other = uid("MO")
    w.order(other, org, "C1", pi, ("M1", 1))
    p = "J" + uid("").replace("-", "")
    ok(w.bind_pi(pi, w.rule(p, with_length=False, pi=pi)))
    taken = f"{p}000002"
    ok(run(api, xlsx(rec(pi, other, taken, org, serial="000002")), w.admin))
    pv = ok(w.preview(pi, bills=[bill]))
    assert pv["generatable"], str(pv)
    r = api.post("/api/generate/run", {"token": pv["token"]}, w.admin)
    assert (r.status, r.code) == (409, "GEN_IMPORTED_SN"), str(r)
    assert r["params"] == {"sn": taken, "pi": pi}
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND origin = 'GEN'", pi) == 0


def test_imported_sns_count_like_generated(w, api, sql):
    """生成页不锁定导入的单据：导入到物料行的号与生成的号一样计数——该行已生成、本单生成数、可生成（数量 − 导入的枚数）、
    开始 / 结束 SN、单据与 PI 的已生成、待分配、可生成都算上（生成页列表与详情、分配页「还可生成」同一口径）；
    该行挂着号，附件项次、米数、产品单位不能改；导入的号与生成的号一样在生成页删号的范围里；其余照原来：剩下的额度照常选规则生成，
    生成后这张单据不能再导入；整单删除导入后计数退回。"""
    org, pi, bill = mk(w, ("M1", 3))
    other = uid("MO")
    w.order(other, org, "C1", pi, ("M1", 2))
    a = uid("IMP")
    no = ok(run(api, xlsx(rec(pi, bill, a, org)), w.admin))["import_no"]
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    gb = {x["bill_no"]: x for x in ctx["bills"]}
    line = gb[bill]["lines"][0]
    got = tuple(
        line[k]
        for k in (
            "generated_qty",
            "own_generated_qty",
            "allocated_qty",
            "quota",
            "imported_qty",
            "start_sn",
            "edit_lock",
        )
    )
    assert got == (1, 1, 0, 2, 1, a, "GENERATED")
    b = gb[bill]
    assert (b["generated_qty"], b["quota"], b["pending_alloc"], b["alloc_state"]) == (1, 2, 1, "PENDING")
    s = ctx["summary"]
    assert (s["total_qty"], s["generated_qty"], s["quota"], s["pending_alloc"]) == (5, 1, 4, 1)
    row = ok(api.get(f"/api/generate/pis?q={pi}", w.admin))["items"][0]
    assert (row["total_qty"], row["generated_qty"], row["quota"], row["pending_alloc"]) == (5, 1, 4, 1)
    assert ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))["summary"]["quota"] == 4
    # 导入的号在生成页删号的范围里（这里只看确认框，不删）
    pv = ok(api.post("/api/generate/delete/preview", {"pi_no": pi, "bills": [bill]}, w.admin))
    assert (pv["qty"], pv["imported"], pv["by_status"]) == (1, 1, {"PENDING_ALLOC": 1})
    # 剩下的额度照常生成（同一行接着出 2 枚）
    p = "J" + uid("").replace("-", "")
    ok(w.bind_pi(pi, w.rule(p, with_length=False, pi=pi)))
    assert ok(w.preview(pi, bills=[bill]))["quota"] == 2
    w.generate(pi, bills=[bill])
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND origin = 'GEN'", bill) == 2

    def line_of() -> dict:
        bills = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["bills"]
        return next(x for x in bills if x["bill_no"] == bill)["lines"][0]

    x = line_of()
    assert (x["generated_qty"], x["quota"], x["imported_qty"]) == (3, 0, 1)
    # 单据有生成的号后不能再导入（规则不变）
    r = check(api, xlsx(rec(pi, bill, uid("IMP"), org)), w.admin)
    assert "BILL_HAS_SN" in codes(r)[2]
    # 整单删除导入后计数退回（生成的 2 枚还在）
    ok(api.post(f"/api/sn-import/imports/{no}/delete", {}, w.admin))
    x = line_of()
    assert (x["generated_qty"], x["quota"], x["imported_qty"]) == (2, 1, 0)


def test_imported_values_override_k3(w, api, sql):
    """导入列里有的值都带到生成页，覆盖金蝶值：这一行导入的米数、产品单位（只有一种值时）作为该行的米数、
    产品单位（来源 IMPORT），生成剩下的额度也用它；导入时米数不再与金蝶比（不报米数不符）。
    这一行导入的值不止一种时不带，保留原来的值。没填的行按物料行带出（2026-12-29 起，逐行）：第 1 行的第二枚
    产品单位没填，带出金蝶的「条」，与第一枚的 M 不同，这一行产品单位不止一种，生成页仍用金蝶值。"""
    org, pi, bill = mk(w, ("M1", 3, "100", "1", "条"), ("M2", 3, "", "2"), ("M3", 3, "", "3", "个"))
    rows = [
        rec(pi, bill, uid("LN"), org, length="150", unit="M"),
        rec(pi, bill, uid("LN"), org, serial="000002", length="150", unit=""),
        rec(pi, bill, uid("LN"), org, seq="2", material="M2", attach="2", serial="000003", length="120", unit="M"),
        rec(pi, bill, uid("LN"), org, seq="3", material="M3", attach="3", serial="000004", length="5", unit="M"),
        rec(pi, bill, uid("LN"), org, seq="3", material="M3", attach="3", serial="000005", length="6", unit="KG"),
    ]
    r = check(api, xlsx(*rows), w.admin)
    assert r["importable"], str(r)
    ok(run(api, xlsx(*rows), w.admin))
    ls = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["bills"][0]["lines"]
    got = {x["seq"]: (x["length"], x["length_source"], x["unit"], x["unit_source"]) for x in ls}
    assert got == {
        1: ("150", "IMPORT", "条", "K3"),
        2: ("120", "IMPORT", "M", "IMPORT"),
        3: ("", "EMPTY", "个", "K3"),
    }


def test_imported_values_override_page_fill(w, api, sql):
    """导入的米数、产品单位也覆盖生成页填写的值（以导入为准）；整单删除导入后恢复为页面填写的值。"""
    org, pi, bill = mk(w, ("M1", 3, ""))
    ok(api.put("/api/orders/unit", m(bill_no=bill, seq=1, value="m"), w.admin))
    ok(api.put("/api/orders/length", m(bill_no=bill, seq=1, value="80"), w.admin))
    no = ok(run(api, xlsx(rec(pi, bill, uid("PF"), org, length="150", unit="M")), w.admin))["import_no"]

    def line() -> tuple:
        x = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["bills"][0]["lines"][0]
        return x["length"], x["length_source"], x["unit"], x["unit_source"]

    assert line() == ("150", "IMPORT", "M", "IMPORT")
    ok(api.post(f"/api/sn-import/imports/{no}/delete", {}, w.admin))
    assert line() == ("80", "MANUAL", "m", "MANUAL")


def test_blank_length_unit_follow_line(w, api, sql):
    """米数、产品单位（2026-12-29 列入模板，放在最后）逐行取：填了用填的；没填（或文件里没有这一列）按物料行带出——
    生成页这一行显示的值：这一行导入的号的值只有一种时用它，否则页面填写值，再否则金蝶值；物料行也没有则为空。
    带出的值与填的同样写入导入记录与号池，推送 MES 的 length 就是它（物料行没有米数的仍为 null）。"""
    org, pi, bill = mk(
        w,
        ("M1", 5, "100", "1", "条"),  # 1 金蝶有米数、产品单位
        ("M2", 5, "100", "2"),  # 2 生成页填写了米数 80、产品单位 m
        ("M3", 5, "", "3"),  # 3 都没有
        ("M4", 5, "100", "4", "条"),  # 4 之前导入过 130 / KG
    )
    w.enable_mes(org)
    ok(api.put("/api/orders/length", m(bill_no=bill, seq=2, value="80"), w.admin))
    ok(api.put("/api/orders/unit", m(bill_no=bill, seq=2, value="m"), w.admin))
    first = rec(pi, bill, uid("P"), org, material="M4", attach="4", serial="000009", length="130", unit="KG")
    ok(run(api, xlsx(first, headers=FULL), w.admin))

    def shown() -> dict:
        ls = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["bills"][0]["lines"]
        return {x["seq"]: (x["length"], x["unit"]) for x in ls}

    before = shown()
    assert before == {1: ("100", "条"), 2: ("80", "m"), 3: ("", ""), 4: ("130", "KG")}, before
    a, b, c, d, e = (uid(f"S{i}") for i in range(5))
    # 你给的 9 列（没有米数、产品单位两列）：都按物料行带出
    nine = [
        rec(pi, bill, a, org),
        rec(pi, bill, b, org, material="M2", attach="2", serial="000002"),
        rec(pi, bill, c, org, material="M3", attach="3", serial="000003"),
        rec(pi, bill, d, org, material="M4", attach="4", serial="000004"),
    ]
    ok(run(api, xlsx(*nine, headers=FULL[:9]), w.admin))
    # 11 列：米数填了用填的（覆盖），产品单位没填按物料行带出
    ok(run(api, xlsx(rec(pi, bill, e, org, serial="000005", length="120", unit=""), headers=FULL), w.admin))
    got = {
        x["sn"]: (x["length_text"], x["unit"])
        for x in sql.all("SELECT sn, length_text, unit FROM sn_import_item WHERE bill_no = %s", bill)
    }
    assert {k: got[k] for k in (a, b, c, d, e)} == {
        a: ("100", "条"),
        b: ("80", "m"),
        c: (None, ""),
        d: ("130", "KG"),
        e: ("120", "条"),
    }, got
    # 与导入前生成页显示的一致；号池的米数同导入记录
    assert all((got[x][0] or "", got[x][1]) == before[i] for i, x in enumerate((a, b, c, d), 1))
    pool = {x["sn"]: x["length_text"] for x in sql.all("SELECT sn, length_text FROM sn_item WHERE bill_no = %s", bill)}
    assert all(pool[x] == got[x][0] for x in got), pool
    # 导入页明细列出米数、产品单位（含带出的）
    listed = {x["sn"]: (x["length"], x["unit"]) for x in ok(api.get(f"/api/sn-import/items?pi={pi}", w.admin))["items"]}
    assert {k: listed[k] for k in (a, c, e)} == {a: ("100", "条"), c: ("", ""), e: ("120", "条")}, listed
    w.allocate(pi, lines=[(bill, 0)])
    w.push()
    sent = {i["sn"]: i for x in MES.received if x["batch"].get("pi") == pi for i in x["batch"].get("items") or []}
    assert [sent[x]["length"] for x in (a, b, c, d, e)] == ["100", "80", None, "130", "120"]


def test_blank_length_follows_line_for_transfer(w, api, sql):
    """导入时米数没填、按物料行带出的号（2026-12-29），转移时与填了米数的号一样核对米数：
    目标行米数不同（含目标行没有米数）不能转，相同的照常转。"""
    org, pi, bill = mk(w, ("M1", 3))
    a = uid("SA")
    ok(run(api, xlsx(rec(pi, bill, a, org), headers=FULL[:9]), w.admin))
    assert sql.one("SELECT length_text FROM sn_item WHERE sn = %s", a)["length_text"] == "100"
    w.allocate(pi)
    org_b = w.org(uid("O")[:10])
    _, to_pi, empty = mk(w, ("M1", 3, ""), org=org_b)
    r = api.post("/api/transfers", bill_body(pi, bill, empty, org_b, to_pi=to_pi), w.admin)
    assert r.code == "TR_LENGTH_MISMATCH", str(r)
    _, to_pi2, same = mk(w, ("M1", 3), org=org_b)
    ok(api.post("/api/transfers", bill_body(pi, bill, same, org_b, to_pi=to_pi2), w.admin))
    assert sql.one("SELECT bill_no FROM sn_item WHERE sn = %s", a)["bill_no"] == same


def test_import_counts_as_generated_today(w, api, sql):
    """首页：SN 导入成功的枚数算今天生成（并入「今日」的生成），也计入累计生成；接口字段不变。"""

    def gen() -> tuple[int, int]:
        d = ok(api.get("/api/dashboard", w.admin))
        return int(d["today"].get("SN_GENERATE", 0)), int(d["total_generated"])

    org, pi, bill = mk(w, ("M1", 3))
    t0, c0 = gen()
    ok(run(api, xlsx(rec(pi, bill, uid("TD"), org), rec(pi, bill, uid("TD"), org, serial="000002")), w.admin))
    assert gen() == (t0 + 2, c0 + 2), "今日生成、累计生成都含导入的枚数"


def test_pi_fully_imported_is_generated(w, api, sql):
    """PI 的数量全部由导入的号占满：可生成为 0，与生成完的一样列在「已生成完」页签，按钮为「查看」。"""
    org, pi, bill = mk(w, ("M1", 2))
    ok(run(api, xlsx(rec(pi, bill, uid("IMP"), org), rec(pi, bill, uid("IMP"), org, serial="000002")), w.admin))

    def tab(t: str) -> list[str]:
        return [x["pi_no"] for x in ok(api.get(f"/api/generate/pis?q={pi}&tab={t}", w.admin))["items"]]

    assert (tab("TO_GENERATE"), tab("GENERATED")) == ([], [pi])
    row = ok(api.get(f"/api/generate/pis?q={pi}", w.admin))["items"][0]
    assert (row["total_qty"], row["generated_qty"], row["quota"], row["pending_alloc"]) == (2, 2, 0, 2)


def test_import_list_groups_by_import_no(w, api, sql):
    """导入页列表一行一个导入单：枚数、待分配 / 已分配；整单删除不限状态（分配后照样能删）。"""
    org, pi, bill = mk(w, ("M1", 3))
    a, b = uid("GA"), uid("GB")
    no = ok(run(api, xlsx(rec(pi, bill, a, org), rec(pi, bill, b, org, serial="000002")), w.admin, name="g.xlsx"))[
        "import_no"
    ]
    one = ok(api.get(f"/api/sn-import/imports?import_no={no}", w.admin))
    assert one["total"] == 1
    x = one["items"][0]
    assert (x["qty"], x["pending"], x["allocated"], x["pis"], x["bills"], x["file_name"], x["deletable"]) == (
        2,
        2,
        0,
        [pi],
        [bill],
        "g.xlsx",
        True,
    )
    # 按 SN 筛：列出整个导入单
    assert ok(api.get(f"/api/sn-import/imports?sn={b}", w.admin))["items"][0]["qty"] == 2
    w.allocate(pi, lines=[(bill, 0)])
    x = ok(api.get(f"/api/sn-import/imports?import_no={no}", w.admin))["items"][0]
    assert (x["pending"], x["allocated"], x["deletable"]) == (0, 2, True)


def test_imported_sns_allocate_by_erp_line(w, api, sql):
    """导入的号与生成的号一样按 ERP行号逐行分配：只勾第 2 行只分第 2 行的号，第 1 行仍待分配；
    单据序号 0 仍表示全部导入的号。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 3, "100", "2"))
    a1, a2, b1 = uid("L1"), uid("L1"), uid("L2")
    rows = [
        rec(pi, bill, a1, org),
        rec(pi, bill, a2, org, serial="000002"),
        rec(pi, bill, b1, org, seq="2", material="M2", attach="2", serial="000003"),
    ]
    ok(run(api, xlsx(*rows), w.admin))
    al = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    got = sorted((x["seq"], x["material_code"], x["attach_no"], x["qty"], x["imported"]) for x in al["lines"])
    assert got == [(1, "M1", "1", 2, True), (2, "M2", "2", 1, True)]
    pv = ok(api.post("/api/allocation/preview", m(pi_no=pi, lines=[m(bill_no=bill, seq=2)]), w.admin))
    assert pv["qty"] == 1
    assert w.allocate(pi, lines=[(bill, 2)])["qty"] == 1
    st = {r["sn"]: r["status"] for r in sql.all("SELECT sn, status FROM sn_item WHERE bill_no = %s", bill)}
    assert (st[b1], st[a1], st[a2]) == ("ALLOCATED", "PENDING_ALLOC", "PENDING_ALLOC")
    assert w.allocate(pi, lines=[(bill, 0)])["qty"] == 2


FIELDS = ("serial", "serialDec", "serialPi", "billSeq", "attachNo", "materialCode", "length", "customerCode")


def test_imported_sns_are_allocated_and_delivered_with_full_items(w, api, sql):
    """导入的号在分配页与生成的号一样按 ERP行号逐行列出、逐行分配，在生成页与生成的号一样计数；
    分配后照常推送，与（同一 PI 别的单据）生成的号分开成批，
    明细字段、顺序与生成的号相同，都有值（模拟 MES 按接口必填项校验后照常接收）；MES 查询拿到的相同。"""
    org, pi, bill = mk(w, ("M1", 2))
    w.enable_mes(org)
    a, b = uid("SA"), uid("SB")
    ok(run(api, xlsx(rec(pi, bill, a, org, serial="000007"), rec(pi, bill, b, org, serial="000008")), w.admin))
    assert sql.count("SELECT COUNT(*) FROM sn_bill_ledger WHERE bill_no = %s", bill) == 1, "与生成一样建立台账"
    # 生成页：不计导入的号，可生成数量不变
    ctx = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))
    gb = next(x for x in ctx["bills"] if x["bill_no"] == bill)
    # 导入的号与生成的号一样计数：2 枚占满本行额度，单据待分配
    assert (gb["alloc_state"], gb["pending_alloc"], gb["quota"], gb["segments"]["use_count"]) == ("PENDING", 2, 0, 0)
    # 删号（确认框，不删）：按单据删含导入的号；按 SN 只能删单枚，起止号是一段时拒绝
    pv = ok(api.post("/api/generate/delete/preview", {"pi_no": pi, "bills": [bill]}, w.admin))
    assert (pv["qty"], pv["imported"]) == (2, 2)
    assert ok(api.post("/api/generate/delete/preview", {"pi_no": pi, "start_sn": a}, w.admin))["qty"] == 1
    r = api.post("/api/generate/delete/preview", {"pi_no": pi, "start_sn": a, "end_sn": b}, w.admin)
    assert (r.status, r.code) == (400, "DELETE_IMPORT_RANGE")
    # 分配页：与生成的物料行一样按 ERP行号一行，分到单据的生产组织；订单数量、十进制流水取得到
    al = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    line = next(x for x in al["lines"] if x["bill_no"] == bill)
    assert (
        line["seq"],
        line["imported"],
        line["pending_alloc"],
        line["org_code"],
        line["material_code"],
        line["attach_no"],
        line["order_qty"],
        line["start_seq"],
        line["end_seq"],
    ) == (1, True, 2, org, "M1", "1", 2, 7, 8)
    r = w.allocate(pi, lines=[(bill, 1)])
    assert (r["qty"], r["orgs"]) == (2, [org])
    # 同一 PI、同一组织另一张单据生成的号：与导入的号分开成批
    other = uid("MO")
    w.order(other, org, "C1", pi, ("M1", 2))
    p = "G" + uid("").replace("-", "")
    ok(w.bind_pi(pi, w.rule(p, with_length=False, pi=pi)))
    w.generate(pi)
    w.allocate(pi, lines=[(other, 1)])
    gen = [x["sn"] for x in sql.all("SELECT sn FROM sn_item WHERE pi_no = %s AND origin = 'GEN'", pi)]
    w.push()
    sent = [x["batch"] for x in MES.received if x["batch"].get("pi") == pi and x["batch"].get("items")]
    assert all({i["sn"] in (a, b) for i in x["items"]} in ({True}, {False}) for x in sent), "导入的号单独成批"
    items = {i["sn"]: i for x in sent for i in x["items"]}
    assert list(items[a]) == list(items[gen[0]]), "明细字段与顺序同生成的号"
    assert {k: items[a][k] for k in FIELDS} == {
        "serial": "000007",
        "serialDec": "7",
        "serialPi": pi,
        "billSeq": 1,
        "attachNo": "1",
        "materialCode": "M1",
        "length": "100",
        "customerCode": "C1",
    }
    assert (items[b]["serial"], items[b]["serialDec"]) == ("000008", "8")
    assert {x["status"] for x in sql.all("SELECT status FROM sn_item WHERE pi_no = %s", pi)} == {"PUSHED"}
    assert MES.store[org][a]["billSeq"] == 1
    # MES 查询已交付的号（接口 ④）：同样的明细
    token, _ = w.mes_account(org)
    got = ok(api.post("/api/mes/v1/sn/delivered", m(schemaVersion="1.0", pi=pi), token))["items"]
    mine = {i["sn"]: i for i in got}
    assert {k: mine[a][k] for k in FIELDS} == {k: items[a][k] for k in FIELDS}
    # 查询：流水号、十进制流水、进制、流水位数、行号取导入记录，不算转入
    q = ok(api.get(f"/api/sn?sn={a}", w.admin))["items"][0]
    assert (q["seq_text"], q["seq_dec"], q["base"], q["seq_len"], q["bill_seq"], q["transferred_in"]) == (
        "000007",
        "7",
        10,
        6,
        1,
        False,
    )
    ex = xlsx_rows(get_bytes(api, f"/api/sn/export?pi={pi}", w.admin))
    row = dict(zip(ex[0], next(x for x in ex[1:] if x[1] == a), strict=True))
    assert (row["进制流水"], row["十进制流水"], row["ERP行号"]) == ("000007", "7", 1)


def test_mes_pull_gets_full_items_for_imported_sns(w, api, sql):
    """MES 主动取批（接口 ②）：导入的号的明细同样字段都有值，模拟 MES 照常接收。"""
    org, pi, bill = mk(w, ("M1", 1))
    w.enable_mes(org)
    a = uid("SA")
    ok(run(api, xlsx(rec(pi, bill, a, org, serial="000003")), w.admin))
    w.allocate(pi)
    token, _ = w.mes_account(org)
    batch = ok(w.mes_next(token, pi=pi))["batch"]
    (it,) = batch["items"]
    assert (it["sn"], it["serial"], it["serialDec"], it["serialPi"], it["billSeq"]) == (a, "000003", "3", pi, 1)
    assert MES.process(org, batch)["code"] == "OK"


def bill_body(pi, bill, to_bill, to_factory, scope="BILL", reason="转单", **kw):
    return m(
        pi_no=pi,
        bill_no=bill,
        scope=scope,
        to_pi=kw.pop("to_pi", pi),
        to_bill=to_bill,
        to_factory=to_factory,
        reason=reason,
        **kw,
    )


def test_imported_sns_transfer_like_generated(w, api, sql):
    """导入的号分配后与生成的号一样转移（同物料编码、同附件项次）：号池里单据序号仍为 0，
    所在物料行记到导入记录的当前行号；不计已生成数；MES 收到的改挂明细 billSeq 为新行号，转出批次为转出前的行号；
    转出号清单、转移明细、导出列出流水号。"""
    org, pi, bill = mk(w, ("M1", 2))
    org_b = w.org(uid("O")[:10])
    w.enable_mes(org)
    w.enable_mes(org_b)
    # 单据上只有导入的号
    a = uid("SA")
    imp = ok(run(api, xlsx(rec(pi, bill, a, org, serial="000009")), w.admin))
    w.allocate(pi)
    w.push()
    assert MES.store[org][a]["billSeq"] == 1
    # 快速定位、来源列表：导入的号与生成的号一起
    loc = ok(api.get(f"/api/transfers/locate?q={a}", w.admin))
    assert (loc["by"], loc["bill_no"], loc["material_code"]) == ("SN", bill, "M1")
    src = ok(api.get(f"/api/transfers/sources?kind=BILL&pi={pi}", w.admin))["bills"]
    assert next(x for x in src if x["bill_no"] == bill)["qty"] == 1
    assert [r["seqs"] for r in next(x for x in src if x["bill_no"] == bill)["rows"]] == [[1]], (
        "导入的号按导入记录的行号"
    )
    # 转单到目标单据：M1 在第 2 行
    _, _, to_bill = mk(w, ("M9", 1), ("M1", 5), org=org)
    to_pi = sql.scalar("SELECT pi FROM sn_prd_mo WHERE bill_no = %s LIMIT 1", to_bill)
    counts = "SELECT bill_no, seq, gen_count FROM sn_line_count WHERE bill_no IN (%s, %s)"
    before = {(x["bill_no"], x["seq"]): x["gen_count"] for x in sql.all(counts, bill, to_bill)}
    body = bill_body(pi, bill, to_bill, org, to_pi=to_pi, to_material="M1")
    pre = ok(api.post("/api/transfers/preview", body, w.admin))
    assert (pre["total"], pre["transferable"], pre["blocked"]) == (1, 1, {}), str(pre)
    assert not [x for x in pre["generated_changes"] if x["after"] != x["before"]], "导入的号不计已生成数"
    t = ok(api.post("/api/transfers", body, w.admin))
    assert t["kind"] == "BILL"
    x = sql.one("SELECT * FROM sn_item WHERE sn = %s", a)
    assert (x["pi_no"], x["bill_no"], x["bill_seq"], x["rev"], x["origin"]) == (to_pi, to_bill, 0, 2, "IMPORT")
    assert sql.one("SELECT bill_seq, cur_bill_seq FROM sn_import_item WHERE import_no = %s", imp["import_no"]) == {
        "bill_seq": 1,
        "cur_bill_seq": 2,
    }
    moved = ok(api.get(f"/api/transfers/sources?kind=BILL&pi={to_pi}", w.admin))["bills"]
    assert [r["seqs"] for r in next(x for x in moved if x["bill_no"] == to_bill)["rows"]] == [[2]], "转移后为当前行号"
    after = {(r["bill_no"], r["seq"]): r["gen_count"] for r in sql.all(counts, bill, to_bill)}
    assert after == before, "导入的号不改物料行计数"
    assert (to_bill, 0) not in after and (bill, 0) not in after, "导入的号不进物料行计数"
    w.push()
    assert (MES.store[org][a]["billNo"], MES.store[org][a]["billSeq"], MES.store[org][a]["rev"]) == (to_bill, 2, 2)
    # 分配页：目标单据第 2 行（导入记录的当前行号），标「导入」
    al = ok(api.get(f"/api/allocation/context?pi={to_pi}", w.admin))
    assert any(y["bill_no"] == to_bill and y["seq"] == 2 and y["imported"] for y in al["lines"])
    # 再按号段转组织到 org_b：来源 MES 收到转出批次（billSeq 为转出前的行号 2），转入方收到新号
    body2 = m(
        factory_code=org,
        pi_no=to_pi,
        bill_no=to_bill,
        scope="MATERIAL",
        lines=[m(material_code="M1", attach_no="1", mode="RANGE", start_sn=a)],
        to_factory=org_b,
        to_pi=to_pi,
        to_bill=to_bill,
        reason="调拨",
    )
    t2 = ok(api.post("/api/transfers", body2, w.admin))
    assert t2["kind"] == "ORG"
    w.push()
    out = [
        i
        for y in MES.received
        if y["org"] == org and y["batch"]["batchType"] == "TRANSFER_OUT"
        for i in y["batch"]["items"]
        if i["sn"] == a
    ]
    assert [(i["billSeq"], i["serial"], i["serialPi"]) for i in out] == [(2, "000009", pi)]
    assert (MES.store[org_b][a]["billSeq"], MES.store[org_b][a]["serialPi"]) == (2, pi)
    tid = t2["doc"]["id"]
    rows = ok(api.get(f"/api/transfers/org/{tid}/items", w.admin))["items"]
    assert [(r["sn"], r["seq_text"], r["seq_dec"], r["seq_pi_no"], r["from_seq"], r["to_seq"]) for r in rows] == [
        (a, "000009", "9", pi, 2, 2)
    ]
    lst = xlsx_rows(get_bytes(api, f"/api/transfers/org/{tid}/out-list", w.admin))
    got = dict(zip(lst[0], lst[1], strict=True))
    assert (got["完整SN"], got["进制流水"], got["十进制流水"], got["流水归属PI"], got["转出前ERP行号"]) == (
        a,
        "000009",
        "9",
        pi,
        2,
    )
    # 已分配页签下载：流水位数、进制位数、流水号取导入记录
    ex = xlsx_rows(get_bytes(api, f"/api/export/file?factory_code={org_b}&pi={to_pi}&bill_no={to_bill}", w.admin))
    row = dict(zip(ex[0], next(y for y in ex[1:] if y[5] == a), strict=True))
    assert row["ERP行号"] == 2, "导入的号的 ERP行号取导入记录的当前行号（号池里为 0）"
    assert (row["单据编号"], row["十进制流水号"]) == (to_bill, "9"), "单据编号取当前挂靠，十进制流水号取导入记录"
    items = ok(api.get(f"/api/export/items?factory_code={org_b}&pi={to_pi}&bill_no={to_bill}", w.admin))["items"]
    assert next(x for x in items if x["sn"] == a)["bill_seq"] == 2, "已分配明细同下载"
    assert (row["流水位数"], row["进制位数"], row["流水号"], row["物料编码"], row["附件项次"]) == (
        6,
        10,
        "000009",
        "M1",
        "1",
    )


def test_import_without_matching_target_line_cannot_transfer(w, api, sql):
    """目标单据没有同物料编码、同附件项次的物料行：导入的号与生成的号一样拒绝，号不动。"""
    org, pi, bill = mk(w, ("M1", 1))
    a = uid("SA")
    ok(run(api, xlsx(rec(pi, bill, a, org)), w.admin))
    w.allocate(pi)
    _, _, to_bill = mk(w, ("M2", 1), org=org)
    to_pi = sql.scalar("SELECT pi FROM sn_prd_mo WHERE bill_no = %s LIMIT 1", to_bill)
    r = api.post("/api/transfers", bill_body(pi, bill, to_bill, org, to_pi=to_pi), w.admin)
    assert r.code == "TR_TARGET_LINE_NOT_MATCH", str(r)
    assert sql.one("SELECT bill_no FROM sn_item WHERE sn = %s", a)["bill_no"] == bill


def test_transfer_target_length_follows_import(w, api, sql):
    """转移的米数：目标物料行导入过号的以导入的米数为准（只有一种值时），对不上不能转；其余行照旧按金蝶值比。"""
    org, pi, bill = mk(w, ("M1", 3))
    org_b = w.org(uid("O")[:10])
    a = uid("SA")
    ok(run(api, xlsx(rec(pi, bill, a, org, length="150")), w.admin))
    w.allocate(pi)
    # 留在原行转组织（金蝶 100、导入 150）：目标米数为 150，相符
    body = m(
        factory_code=org, pi_no=pi, bill_no=bill, scope="BILL", to_factory=org_b, to_pi=pi, to_bill=bill, reason="调拨"
    )
    pre = ok(api.post("/api/transfers/preview", body, w.admin))
    assert [x["length"] for x in pre["lines"]] == ["150"], str(pre)
    assert ok(api.post("/api/transfers", body, w.admin))["kind"] == "ORG"
    # 转单到没导入过的行（金蝶 100）：对不上，拒绝
    _, to_pi, plain = mk(w, ("M1", 3), org=org_b)
    r = api.post("/api/transfers", bill_body(pi, bill, plain, org_b, to_pi=to_pi), w.admin)
    assert r.code == "TR_LENGTH_MISMATCH", str(r)
    # 转单到导入过 150 的行（金蝶 100）：以导入为准，相符
    _, to_pi2, imported = mk(w, ("M1", 3), org=org_b)
    ok(run(api, xlsx(rec(to_pi2, imported, uid("SB"), org_b, length="150")), w.admin))
    ok(api.post("/api/transfers", bill_body(pi, bill, imported, org_b, to_pi=to_pi2), w.admin))
    assert sql.one("SELECT bill_no, length_text FROM sn_item WHERE sn = %s", a) == {
        "bill_no": imported,
        "length_text": "150",
    }
    # 米数 100（同金蝶）的号转入导入过 150 的行：以导入为准，对不上，拒绝
    org_c, pi_c, bill_c = mk(w, ("M1", 3))
    ok(run(api, xlsx(rec(pi_c, bill_c, uid("SC"), org_c)), w.admin))
    w.allocate(pi_c)
    r = api.post("/api/transfers", bill_body(pi_c, bill_c, imported, org_b, to_pi=to_pi2), w.admin)
    assert r.code == "TR_LENGTH_MISMATCH", str(r)


def test_operator_only_imports_and_sees_authorized_orgs(w, api, sql):
    org_a, pi_a, bill_a = mk(w, ("M1", 1))
    org_b, pi_b, bill_b = mk(w, ("M1", 1))
    op = w.user(emp("OP"), "operator", None, [org_a])
    a, b = uid("SA"), uid("SB")
    r = ok(check(api, xlsx(rec(pi_a, bill_a, a, org_a), rec(pi_b, bill_b, b, org_b)), op))
    assert codes(r) == {3: ["FACTORY_FORBIDDEN"]}
    ok(run(api, xlsx(rec(pi_a, bill_a, a, org_a)), op))
    ok(run(api, xlsx(rec(pi_b, bill_b, b, org_b)), w.admin))
    assert ok(api.get(f"/api/sn-import/items?sn={a}", op))["total"] == 1
    assert ok(api.get(f"/api/sn-import/items?sn={b}", op))["total"] == 0
    aud = w.user(emp("AU"), "auditor", None, [org_a])
    assert api.get("/api/sn-import/items", aud).status == 403
    assert check(api, xlsx(rec(pi_a, bill_a, uid("SC"), org_a)), aud).status == 403


def test_bad_files_and_headers(w, api):
    assert check(api, b"not an xlsx", w.admin).code == "IMPORT_FILE_INVALID"
    assert check(api, b"", w.admin).code == "IMPORT_EMPTY"
    assert check(api, xlsx(), w.admin).code == "IMPORT_EMPTY"
    required = "生产订单号、附件项次、物料编码、完整 SN、流水位数、进制位数、SN1十进制流水号"
    optional = "SN2、SN2十进制流水号、米数、产品单位、PI、ERP行号、流水号、生产组织编号、生产组织"
    one = rec("P", "B", "S", "O")
    # 按列名认列：缺了必填的列（含改了列名的）列出缺哪几列；旧模板的文件同样
    for head, missing in (
        ([h for h in FULL if h != "附件项次"], "附件项次"),
        # 程序统一用「物料编码」：「料号」不是别名，按其他列不读
        (["料号" if h == "物料编码" else h for h in FULL], "物料编码"),
        ([h for h in FULL if h not in ("附件项次", "SN1十进制流水号")], "附件项次、SN1十进制流水号"),
        # 2026-12-29 列名定为「SN1十进制流水号」：样表里的「SN1流水号(十进制)」不是别名
        (["SN1流水号(十进制)" if h == "SN1十进制流水号" else h for h in FULL], "SN1十进制流水号"),
        (["单据", *FULL[1:]], "生产订单号"),
        (["备注"], required),
        ([h for h in LEGACY if h != "十进制流水号"], "SN1十进制流水号"),
    ):
        r = check(api, xlsx(one, headers=head), w.admin)
        assert (r.code, r["params"]) == (
            "IMPORT_HEADER_INVALID",
            {"missing": missing, "required": required, "optional": optional},
        ), head
    # 同一列出现两次（含别名、旧列名）
    for head, col in (
        ([*FULL, "单据编号"], "生产订单号"),
        ([*FULL, "SN"], "完整 SN"),
        ([*FULL, "物料编号"], "物料编码"),
        ([*FULL, "十进制流水号"], "SN1十进制流水号"),
        ([*FULL, "第二SN"], "SN2"),
        ([*FULL, "SN2十进制流水号"], "SN2十进制流水号"),
        ([*LEGACY, "PI"], "PI"),
        ([*LEGACY, "十进制流水"], "SN1十进制流水号"),
        ([*LEGACY, "行号"], "ERP行号"),
    ):
        r = check(api, xlsx(one, headers=head), w.admin)
        assert (r.code, r["params"]) == ("IMPORT_HEADER_DUPLICATE", {"column": col}), head
    # 选填列可以没有；换了顺序、夹着其他列、别名、大小写和空白不同都能读；旧模板的列名照样认
    for head in (
        [h for h in FULL if h not in ("SN2", "SN2十进制流水号")],
        list(reversed(FULL)),
        ["备注", *FULL, "说明"],
        [ALIASED.get(h, h) for h in FULL],
        [f"* {h}" if i % 2 else f"＊{h}" for i, h in enumerate(FULL)],
        LEGACY,
        list(reversed(LEGACY)),
        [ALIASED.get(h, h) for h in LEGACY],
        ["单据行号" if h == "ERP行号" else h for h in LEGACY],
    ):
        r = check(api, xlsx(one, headers=head), w.admin)
        assert r.status == 200 and r["total"] == 1, (head, str(r))
        assert codes(r) == {2: ["BILL_NOT_FOUND"]}, (head, str(r))


ALIASED = {
    "完整 SN": "sn",
    "物料编码": "物料编号",
    "PI": " pi ",
    "单据编号": "单据 编号",
    "生产订单号": "单据编号",
    "十进制流水号": "十进制流水",
    "SN1十进制流水号": "十进制流水号",
    "ERP行号": "行号",
    "SN2": "第二SN",
}


def test_columns_found_by_name_in_any_order(w, api, sql):
    """按列名取值（不按位置）；只在其他列有内容的行跳过；导入记录的行号为文件里的行号（旧模板的 15 列倒过来）。"""
    org, pi, bill = mk(w, ("M1", 2))
    a, b = uid("SA"), uid("SB")
    head = ["备注", *reversed(LEGACY)]
    content = xlsx(
        rec(pi, bill, a, org, serial="000001") | {"备注": "说明 1"},
        {"备注": "只有备注"},
        rec(pi, bill, b, org, serial="000002", length=""),
        headers=head,
    )
    r = ok(check(api, content, w.admin))
    assert (r["total"], r["bad"]) == (2, 0), str(r)
    ok(run(api, content, w.admin))
    rows = sql.all(
        "SELECT sn, row_no, serial_text, length_text FROM sn_import_item WHERE sn IN (%s, %s) ORDER BY row_no", a, b
    )
    # 第 4 行米数留空：按物料行带出（金蝶 100，2026-12-29）
    assert [(x["sn"], x["row_no"], x["serial_text"], x["length_text"]) for x in rows] == [
        (a, 2, "000001", "100"),
        (b, 4, "000002", "100"),
    ]
    assert sql.scalar("SELECT length_text FROM sn_item WHERE sn = %s", b) == "100", "号池的米数同导入记录"


def test_delete_whole_import_any_status(w, api, sql):
    """整单删除（2026-11-30 起不限状态）：与生成页删号一样——号从号池移除并存入删号存档（生成页「删号记录」可见）、
    导入记录标为已删除、导入页不再列出（导入单整行消失，只留审计痕迹），之后可重新导入同样的号；
    已分配、已推送的也能删，未确认的交付批次作废，重新导入的号 rev 接着删前的加 1（MES 不会当旧数据跳过）；
    删过的再删报不存在；普通操作员只能删授权组织的导入单。"""
    org, pi, bill = mk(w, ("M1", 1))
    _, pi2, bill2 = mk(w, ("M1", 1), org=org)
    w.enable_mes(org)
    a, b, c = uid("SA"), uid("SB"), uid("SC")
    first = ok(run(api, xlsx(rec(pi, bill, a, org), rec(pi2, bill2, b, org)), w.admin))["import_no"]
    s = ok(api.get(f"/api/sn-import/imports/{first}", w.admin))
    assert (s["qty"], s["pending"], s["allocated"], s["deletable"], s["bills"], s["pis"]) == (
        2,
        2,
        0,
        True,
        sorted([bill, bill2]),
        sorted([pi, pi2]),
    )
    other = w.user(emp("OP"), "operator", None, [w.org(uid("O")[:10])])
    assert api.post(f"/api/sn-import/imports/{first}/delete", {}, other).code == "FACTORY_FORBIDDEN"
    d = ok(api.post(f"/api/sn-import/imports/{first}/delete", {}, w.admin))
    assert (d["qty"], d["bills"]) == (2, 2)
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE sn IN (%s, %s)", a, b) == 0
    assert sql.count("SELECT COUNT(*) FROM sn_import_item WHERE import_no = %s AND deleted_by = 'admin'", first) == 2
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'SN_IMPORT_DELETE' AND batch_no = %s", first) == 2
    # 存入删号存档（同一删除单号，原因为默认原因），两张 PI 的「删号记录」各有一条
    arch = sql.all("SELECT sn, del_no, reason FROM sn_item_deleted WHERE sn IN (%s, %s)", a, b)
    assert {(x["del_no"], x["reason"]) for x in arch} == {(d["del_no"], "导入页整单删除")} and len(arch) == 2
    assert [x["del_no"] for x in ok(api.get(f"/api/generate/deleted?pi={pi2}", w.admin))] == [d["del_no"]]
    # 导入页不再列出（导入单整行消失），再删报不存在
    assert ok(api.get(f"/api/sn-import/imports?import_no={first}", w.admin))["total"] == 0
    assert ok(api.get(f"/api/sn-import/items?import_no={first}", w.admin))["total"] == 0
    assert api.post(f"/api/sn-import/imports/{first}/delete", {}, w.admin).code == "IMPORT_NOT_FOUND"
    assert api.get(f"/api/sn-import/imports/{first}", w.admin).code == "IMPORT_NOT_FOUND"
    # 删后可重新导入同样的号；导入页只列新记录
    again = ok(run(api, xlsx(rec(pi, bill, a, org), rec(pi, bill, c, org)), w.admin))["import_no"]
    rows = ok(api.get(f"/api/sn-import/items?sn={a}", w.admin))["items"]
    assert [(x["import_no"], x["status"], x["deleted_at"]) for x in rows] == [(again, "PENDING_ALLOC", None)]
    # 已推送的也能删（状态不限），原因可填；重新导入后 rev 接着删前的加 1
    w.allocate(pi, lines=[(bill, 0)])
    w.push()
    assert sql.scalar("SELECT status FROM sn_item WHERE sn = %s", a) == "PUSHED"
    rev = sql.scalar("SELECT rev FROM sn_item WHERE sn = %s", a)
    s = ok(api.get(f"/api/sn-import/imports/{again}", w.admin))
    assert (s["qty"], s["pending"], s["allocated"], s["by_status"], s["deletable"]) == (2, 0, 2, {"PUSHED": 2}, True)
    d = ok(api.post(f"/api/sn-import/imports/{again}/delete", {"reason": "导错了"}, w.admin))
    assert d["qty"] == 2
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE sn IN (%s, %s)", a, c) == 0
    assert sql.scalar("SELECT reason FROM sn_item_deleted WHERE del_no = %s LIMIT 1", d["del_no"]) == "导错了"
    ok(run(api, xlsx(rec(pi, bill, a, org)), w.admin))
    assert sql.scalar("SELECT rev FROM sn_item WHERE sn = %s", a) == rev + 1


def test_delete_whole_import_with_unconfirmed_batch(w, api, sql):
    """整单删除时号在未确认的交付批次里：批次作废（与生成页删号同一逻辑），号照样删。"""
    org, pi, bill = mk(w, ("M1", 2))
    w.enable_mes(org)
    a, b = uid("SA"), uid("SB")
    no = ok(run(api, xlsx(rec(pi, bill, a, org), rec(pi, bill, b, org, serial="000002")), w.admin))["import_no"]
    w.allocate(pi, lines=[(bill, 0)])
    w.push(receipts=False)
    batch = sql.scalar("SELECT delivery_batch_no FROM sn_item WHERE sn = %s", a)
    assert sql.scalar("SELECT result FROM sn_delivery_batch WHERE batch_no = %s", batch) == "UNCONFIRMED"
    assert ok(api.get(f"/api/sn-import/imports/{no}", w.admin))["batches"] == [batch]
    d = ok(api.post(f"/api/sn-import/imports/{no}/delete", {}, w.admin))
    assert (d["qty"], d["voided"]) == (2, [batch])
    assert sql.scalar("SELECT result FROM sn_delivery_batch WHERE batch_no = %s", batch) == "VOIDED"


def test_material_map_moves_imported_sns_too(w, api, sql):
    """物料行失去对应、「确认对应」到新行：该行上的导入号（号池单据序号为 0，所在行记在导入记录）
    与生成的号一起改到新行，物料编码改为新行的；否则导入号仍挂在已不存在的行上，下发给 MES 的 ERP行号、物料仍是旧的。
    这一行上生成的号是从同一 PI 别的单据转单转进来的（单据有生成的号后不能再导入：先导入、再转入）。"""
    from conftest import BILLS

    org, pi, bill = mk(w, ("M1", 5), ("M2", 5))
    imp = uid("SI")
    ok(run(api, xlsx(rec(pi, bill, imp, org)), w.admin))
    src = uid("MO")
    w.order(src, org, "C1", pi, ("M1", 5))
    ok(w.bind_pi(pi, w.rule("Q" + uid("").replace("-", ""), with_length=False, pi=pi)))
    w.generate(pi, bills=[src])
    w.allocate(pi, lines=[(src, 1)])
    ok(api.post("/api/transfers", bill_body(pi, src, bill, org, to_material="M1"), w.admin))
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND bill_seq = 1 AND origin = 'GEN'", bill) == 5
    BILLS[bill]["TreeEntity"][0]["MaterialId"] = {"Number": "M9", "Name": "x"}
    BILLS[bill]["TreeEntity"].append(
        {"Seq": 3, "MaterialId": {"Number": "M9", "Name": "x"}, "Qty": 5.0, "Flength": "100", "FTERM": "1"}
    )
    w.touch(bill)
    w.compare()
    al = [
        x for x in ok(api.get(f"/api/orders/alerts?bill_no={bill}", w.admin))["items"] if x["alert_type"] == "MATERIAL"
    ]
    assert al and al[0]["seq"] == 1
    ok(api.post(f"/api/orders/alerts/{al[0]['id']}/handle", m(action="MAP", target_seq=3), w.admin))
    row = sql.one(
        "SELECT i.material_code, i.bill_seq, s.cur_bill_seq FROM sn_item i JOIN sn_import_item s ON s.id = i.seq_dec "
        "WHERE i.sn = %s",
        imp,
    )
    assert (row["material_code"], row["bill_seq"], row["cur_bill_seq"]) == ("M9", 0, 3)
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND bill_seq = 3 AND origin = 'GEN'", bill) == 5


def test_numeric_columns_with_odd_digits_are_row_issues(w, api, sql):
    """ERP行号、进制位数、流水位数里的上标「²」等（isdigit 认、int() 转不了）逐行列为问题，不报 500；
    全角数字照旧按数读。"""
    org, pi, bill = mk(w, ("M1", 2))
    r = check(
        api,
        xlsx(
            rec(pi, bill, uid("S"), org, seq="²"),  # 2
            rec(pi, bill, uid("S"), org, base="¹⁰", dec="1"),  # 3
            rec(pi, bill, uid("S"), org, seq_len="⁶"),  # 4
            rec(pi, bill, uid("S"), org, seq="１"),  # 5 全角数字：照旧可导入
        ),
        w.admin,
    )
    assert r.status == 200, str(r)
    got = codes(r)
    assert "SEQ_INVALID" in got[2] and "BASE_INVALID" in got[3] and "SEQ_LEN_INVALID" in got[4], got
    assert 5 not in got, got


def _with_dimension(content: bytes, ref: str) -> bytes:
    """把第一张表记的范围（<dimension>）改成 ref（模拟范围记错的第三方 xlsx）。"""
    import re
    import zipfile

    src = zipfile.ZipFile(io.BytesIO(content))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for it in src.infolist():
            data = src.read(it.filename)
            if it.filename == "xl/worksheets/sheet1.xml":
                data, n = re.subn(rb"<dimension ref=\"[^\"]*\" ?/>", f'<dimension ref="{ref}"/>'.encode(), data)
                assert n == 1
            dst.writestr(it, data)
    return out.getvalue()


def test_wrong_sheet_dimension_does_not_drop_rows(w, api, sql):
    """表里记的范围比实际小（只到 B2）：照样读全部行、列，不会悄悄少导入。"""
    org, pi, bill = mk(w, ("M1", 5))
    content = _with_dimension(xlsx(*(rec(pi, bill, uid("S"), org) for _ in range(4))), "A1:B2")
    r = check(api, content, w.admin)
    assert r.status == 200 and (r["total"], r["ok"]) == (4, 4), str(r)
    ok(run(api, content, w.admin))
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND origin = 'IMPORT'", bill) == 4


def test_import_reads_ledger_suspend_as_committed(w, api, sql, monkeypatch):
    """导入事务进行中订单变更刚把单据暂停（已提交）：导入按台账当前的暂停原因给号打标记，
    不会按事务开始时的快照把该单已有的号的暂停清掉。"""
    from app.modules.sn.services import generate

    org, pi, bill = mk(w, ("M1", 5))
    ok(run(api, xlsx(rec(pi, bill, uid("S"), org)), w.admin))
    old = [x["id"] for x in sql.all("SELECT id FROM sn_item WHERE bill_no = %s", bill)]
    assert len(old) == 1 and sql.scalar("SELECT suspend FROM sn_bill_ledger WHERE bill_no = %s", bill) is None

    real = generate.continue_deleted_rev

    def suspend_meanwhile(sns):
        # 另一连接（订单变更）：台账改为暂停、已有的号打上暂停，提交（按主键改，不碰本次导入未提交的号）
        sql.exec("UPDATE sn_bill_ledger SET suspend = 'CHANGE' WHERE bill_no = %s", bill)
        sql.exec("UPDATE sn_item SET suspend = 'CHANGE' WHERE id = %s", old[0])
        real(sns)

    monkeypatch.setattr(generate, "continue_deleted_rev", suspend_meanwhile)
    ok(run(api, xlsx(rec(pi, bill, uid("S"), org), rec(pi, bill, uid("S"), org)), w.admin))
    got = sql.all("SELECT id, suspend FROM sn_item WHERE bill_no = %s ORDER BY id", bill)
    assert [x["suspend"] for x in got] == ["CHANGE"] * 3, got


def test_dual_pi_import_carries_sn2_through_delivery_and_delete(w, api, sql):
    """双 SN 的 PI 导入（2026-11-30）：第二SN 写入 sn_item_sub（前缀空串、流水 = 导入记录 id、规则版本 0、
    gen_batch = 导入单号）并登记全公司 SN 唯一；列表带第二SN；分配后推送给 MES 的明细 sn2 有值（字段、顺序不变）；
    已分配下载的列为旧模板的 15 列（最后一列第二SN，不随模板变）；再导入报已导入；整单删除连同第二SN 一起移除，
    之后可重新导入；第二SN 撞号时登记查到的来源为导入（生成撞上它报 GEN_IMPORTED_SN）。"""
    org, pi, bill = mk(w, ("M1", 3))
    w.enable_mes(org)
    ok(api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    a, b, a2, b2 = uid("SA"), uid("SB"), uid("TA"), uid("TB")
    content = xlsx(rec(pi, bill, a, org, sn2=a2), rec(pi, bill, b, org, serial="000002", sn2=b2))
    assert ok(check(api, content, w.admin))["importable"]
    no = ok(run(api, content, w.admin))["import_no"]
    subs = sql.all(
        "SELECT i.sn, s.sn2, s.seq_prefix, s.seq_dec, s.seq_pi_no, s.rule_version_id, s.gen_batch, i.seq_dec item_dec "
        "FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id WHERE i.pi_no = %s ORDER BY i.sn",
        pi,
    )
    assert [
        (x["sn"], x["sn2"], x["seq_prefix"], x["seq_pi_no"], x["rule_version_id"], x["gen_batch"]) for x in subs
    ] == [
        (a, a2, "", pi, 0, no),
        (b, b2, "", pi, 0, no),
    ]
    assert all(x["seq_dec"] == x["item_dec"] for x in subs), "第二SN 的流水 = 导入记录 id（同号池）"
    assert sql.count("SELECT COUNT(*) FROM sn_registry WHERE sn IN (%s, %s) AND kind = 2", a2, b2) == 2
    listed = {x["sn"]: x["sn2"] for x in ok(api.get(f"/api/sn-import/items?import_no={no}", w.admin))["items"]}
    assert listed == {a: a2, b: b2}
    # 再导入：第二SN 也报已导入
    again = ok(check(api, xlsx(rec(pi, bill, uid("SC"), org, sn2=a2)), w.admin))
    assert codes(again)[2] == ["SN2_IMPORTED"], again
    # 全公司 SN 唯一登记：第二SN 的来源取所挂的号（导入），生成撞上时报撞上导入的号
    from app.modules.sn.services import registry

    assert registry.holder([a2])["origin"] == "IMPORT"
    # 整单删除：第二SN 随号移除、登记清掉，之后可重新导入
    ok(api.post(f"/api/sn-import/imports/{no}/delete", {}, w.admin))
    assert sql.count("SELECT COUNT(*) FROM sn_item_sub WHERE sn2 IN (%s, %s)", a2, b2) == 0
    assert sql.count("SELECT COUNT(*) FROM sn_registry WHERE sn IN (%s, %s, %s, %s)", a, b, a2, b2) == 0
    no = ok(run(api, content, w.admin))["import_no"]
    # 分配、推送：MES 明细 sn2 为导入的第二SN，字段与顺序不变
    w.allocate(pi, lines=[(bill, 0)])
    w.push()
    sent = {i["sn"]: i for x in MES.received if x["batch"].get("pi") == pi for i in x["batch"].get("items") or []}
    assert (sent[a]["sn2"], sent[b]["sn2"]) == (a2, b2)
    assert list(sent[a])[-1] == "sn2"
    assert MES.store[org][a]["sn2"] == a2
    # 已分配下载：列不随模板变（旧模板的 15 列，最后一列第二SN）
    got = xlsx_rows(get_bytes(api, f"/api/export/file?factory_code={org}&pi={pi}&bill_no={bill}", w.admin))
    assert got[0] == LEGACY
    assert {r[5]: r[-1] for r in got[1:]} == {a: a2, b: b2}


def _line(api, w, pi: str, bill: str, seq: int) -> dict:
    bills = ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["bills"]
    return next(x for x in next(b for b in bills if b["bill_no"] == bill)["lines"] if x["seq"] == seq)


def test_generate_page_deletes_imported_sns(w, api, sql):
    """生成页删号（2026-11-30 起）含导入的号、状态不限：按单枚 SN、按物料行（导入记录的当前行号）、按单据删；
    导入的号只能单枚删，起止号里有导入的号拒绝；删后存入删号存档（「删号记录」可见）、导入记录标为已删除、
    额度退回导入时的物料行、导入页不再列出；生成的号的前缀最大号照常退回，导入的号不涉及。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 3, "100", "2"))
    a1, a2, b1 = uid("DA"), uid("DA"), uid("DB")
    rows = [
        rec(pi, bill, a1, org),
        rec(pi, bill, a2, org, serial="000002"),
        rec(pi, bill, b1, org, seq="2", material="M2", attach="2", serial="000003"),
    ]
    no = ok(run(api, xlsx(*rows), w.admin))["import_no"]
    p = "K" + uid("").replace("-", "")
    ok(w.bind_pi(pi, w.rule(p, with_length=False, pi=pi)))
    w.generate(pi, lines=[(bill, 1)])
    gen = sql.scalar("SELECT sn FROM sn_item WHERE bill_no = %s AND origin = 'GEN'", bill)
    w.allocate(pi)
    x = _line(api, w, pi, bill, 1)
    assert (x["generated_qty"], x["imported_qty"], x["quota"]) == (3, 2, 0)
    # 物料行上有导入的号：删号按钮看 generated_qty（含导入的）
    assert _line(api, w, pi, bill, 2)["generated_qty"] == 1
    # 起止号里有导入的号：拒绝
    for body in (m(pi_no=pi, start_sn=a1, end_sn=a2), m(pi_no=pi, start_sn=gen, end_sn=a1)):
        r = api.post("/api/generate/delete", body, w.admin)
        assert (r.status, r.code) == (400, "DELETE_IMPORT_RANGE")
    # 单枚删导入的号（已分配也能删）
    d = ok(api.post("/api/generate/delete", m(pi_no=pi, start_sn=a1, end_sn=a1), w.admin))
    assert (d["qty"], d["imported"], d["lines"]) == (1, 1, [{"bill_no": bill, "seq": 1, "qty": 1}])
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE sn = %s", a1) == 0
    assert sql.scalar("SELECT status FROM sn_item_deleted WHERE sn = %s", a1) == "ALLOCATED"
    assert sql.scalar("SELECT deleted_by FROM sn_import_item WHERE sn = %s", a1) == "admin"
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'SN_DELETE' AND batch_no = %s", d["del_no"]) == 1
    x = _line(api, w, pi, bill, 1)
    assert (x["generated_qty"], x["imported_qty"], x["quota"]) == (2, 1, 1), "额度退回导入时的物料行"
    assert d["del_no"] in [y["del_no"] for y in ok(api.get(f"/api/generate/deleted?pi={pi}", w.admin))]
    listed = [y["sn"] for y in ok(api.get(f"/api/sn-import/items?import_no={no}", w.admin))["items"]]
    assert sorted(listed) == sorted([a2, b1])
    assert ok(api.get(f"/api/sn-import/imports?import_no={no}", w.admin))["items"][0]["qty"] == 2
    # 按物料行删：第 2 行只有导入的号（号池单据序号为 0，按导入记录的当前行号认）
    pv = ok(api.post("/api/generate/delete/preview", m(pi_no=pi, lines=[m(bill_no=bill, seq=2)]), w.admin))
    assert (pv["qty"], pv["imported"], pv["lines"][0]["seq"], pv["prefix_rollback"]) == (1, 1, 2, [])
    d = ok(api.post("/api/generate/delete", m(pi_no=pi, lines=[m(bill_no=bill, seq=2)]), w.admin))
    assert (d["qty"], d["lines"]) == (1, [{"bill_no": bill, "seq": 2, "qty": 1}])
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE sn IN (%s, %s, %s)", a2, b1, gen) == 2
    # 按单据删：生成的与导入的一起（同一删除单号），生成的号的前缀最大号退回
    d = ok(api.post("/api/generate/delete", m(pi_no=pi, bills=[bill]), w.admin))
    assert (d["qty"], d["imported"]) == (2, 1)
    assert [x["prefix"] for x in d["prefix_rollback"]] == [p]
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s", bill) == 0
    x = _line(api, w, pi, bill, 1)
    assert (x["generated_qty"], x["imported_qty"], x["quota"]) == (0, 0, 3)
    # 导入单的号都删了：导入页整行消失；删掉的号可重新导入
    assert ok(api.get(f"/api/sn-import/imports?import_no={no}", w.admin))["total"] == 0
    ok(run(api, xlsx(rec(pi, bill, a1, org)), w.admin))


def test_transferred_imported_sns_belong_to_target(w, api, sql):
    """导入的号转到别的单据后归目标单据管：导入页不再列出，整单删除不删、不检查（权限、目标 PI 都不管）；
    额度仍占导入时的物料行（转移不退额度，与生成的号一样），目标行已生成 +1、可生成不变；在目标 PI 的生成页删掉后
    目标行已生成 −1，额度也不退回原单（号转出即用掉原单的额度）。同单据转组织的号仍算原单的：整单删除一起删，
    普通操作员没有那个组织的权限就整单不删。"""
    org, pi, bill = mk(w, ("M1", 3))
    org_b = w.org(uid("O")[:10])
    a, b, c = uid("TA"), uid("TB"), uid("TC")
    rows = [rec(pi, bill, a, org), rec(pi, bill, b, org, serial="000002"), rec(pi, bill, c, org, serial="000003")]
    no = ok(run(api, xlsx(*rows), w.admin))["import_no"]
    w.allocate(pi)
    # b 转单到目标单据（M1 在第 2 行）
    _, _, to_bill = mk(w, ("M9", 1), ("M1", 5), org=org)
    to_pi = sql.scalar("SELECT pi FROM sn_prd_mo WHERE bill_no = %s LIMIT 1", to_bill)
    body = bill_body(
        pi,
        bill,
        to_bill,
        org,
        to_pi=to_pi,
        scope="MATERIAL",
        lines=[m(material_code="M1", attach_no="1", mode="RANGE", start_sn=b)],
    )
    ok(api.post("/api/transfers", body, w.admin))
    # c 在原单内转组织到 org_b
    body2 = m(
        factory_code=org,
        pi_no=pi,
        bill_no=bill,
        scope="MATERIAL",
        lines=[m(material_code="M1", attach_no="1", mode="RANGE", start_sn=c)],
        to_factory=org_b,
        to_pi=pi,
        to_bill=bill,
        reason="调拨",
    )
    ok(api.post("/api/transfers", body2, w.admin))
    assert sql.one("SELECT bill_no, factory_code FROM sn_item WHERE sn = %s", c) == {
        "bill_no": bill,
        "factory_code": org_b,
    }
    # 导入页：b 不再列出；c 仍在原单上，照常列出
    listed = sorted(y["sn"] for y in ok(api.get(f"/api/sn-import/items?import_no={no}", w.admin))["items"])
    assert listed == sorted([a, c])
    assert ok(api.get(f"/api/sn-import/imports?import_no={no}", w.admin))["items"][0]["qty"] == 2
    # 额度：b 仍占原单的额度；目标行已生成 +1、可生成不变
    x = _line(api, w, pi, bill, 1)
    assert (x["generated_qty"], x["quota"]) == (2, 0)
    t = _line(api, w, to_pi, to_bill, 2)
    assert (t["generated_qty"], t["quota"]) == (1, 5)
    # 整单删除：只删原单上的 a、c；普通操作员只有原组织的权限（c 在 org_b）整单不删
    s = ok(api.get(f"/api/sn-import/imports/{no}", w.admin))
    assert (s["qty"], s["bills"], s["orgs"]) == (2, [bill], sorted([org, org_b]))
    op = w.user(emp("OP"), "operator", None, [org])
    assert api.post(f"/api/sn-import/imports/{no}/delete", {}, op).code == "FACTORY_FORBIDDEN"
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE sn IN (%s, %s, %s)", a, b, c) == 3
    d = ok(api.post(f"/api/sn-import/imports/{no}/delete", {}, w.admin))
    assert d["qty"] == 2
    assert [y["sn"] for y in sql.all("SELECT sn FROM sn_item WHERE sn IN (%s, %s, %s)", a, b, c)] == [b]
    # 导入页整行消失；b 照常在目标单据，原单仍为 b 占 1 个额度
    assert ok(api.get(f"/api/sn-import/imports?import_no={no}", w.admin))["total"] == 0
    assert api.post(f"/api/sn-import/imports/{no}/delete", {}, w.admin).code == "IMPORT_NOT_FOUND"
    x = _line(api, w, pi, bill, 1)
    assert (x["generated_qty"], x["quota"]) == (0, 2)
    # 在目标 PI 的生成页删掉 b：目标行已生成 −1、可生成不变；额度不退回原单（b 转出时已用掉原单的额度）
    d = ok(api.post("/api/generate/delete", m(pi_no=to_pi, start_sn=b), w.admin))
    assert (d["qty"], d["imported"]) == (1, 1)
    assert _line(api, w, pi, bill, 1)["quota"] == 2
    assert sql.one("SELECT deleted_at IS NOT NULL d, deleted_away FROM sn_import_item WHERE sn = %s", b) == {
        "d": 1,
        "deleted_away": 1,
    }
    t = _line(api, w, to_pi, to_bill, 2)
    assert (t["generated_qty"], t["quota"]) == (0, 5)


def test_material_map_moves_import_quota(w, api, sql):
    """物料确认对应（MAP）：导入的号占的额度与生成的号的本单生成数一样并入新行（导入记录的导入时行号改为新行）。
    否则额度留在旧行：新行可生成多出导入的枚数（超出订单数量），旧行可生成少了这么多。之后删导入的号，额度退回新行。"""
    from conftest import BILLS

    org, pi, bill = mk(w, ("M1", 5))
    a, b = uid("I"), uid("I")
    ok(run(api, xlsx(rec(pi, bill, a, org), rec(pi, bill, b, org, serial="000002")), w.admin))
    ok(w.bind_pi(pi, w.rule("Q" + uid("").replace("-", ""), with_length=False, pi=pi)))
    w.generate(pi, bills=[bill])
    x = _line(api, w, pi, bill, 1)
    assert (x["generated_qty"], x["own_generated_qty"], x["quota"]) == (5, 5, 0)
    BILLS[bill]["TreeEntity"][0]["MaterialId"] = {"Number": "M9", "Name": "x"}
    BILLS[bill]["TreeEntity"].append(
        {"Seq": 3, "MaterialId": {"Number": "M9", "Name": "x"}, "Qty": 5.0, "Flength": "100", "FTERM": "1"}
    )
    w.touch(bill)
    w.compare()
    al = [
        x for x in ok(api.get(f"/api/orders/alerts?bill_no={bill}", w.admin))["items"] if x["alert_type"] == "MATERIAL"
    ]
    ok(api.post(f"/api/orders/alerts/{al[0]['id']}/handle", m(action="MAP", target_seq=3), w.admin))
    old, new = _line(api, w, pi, bill, 1), _line(api, w, pi, bill, 3)
    assert (old["generated_qty"], old["own_generated_qty"], old["quota"]) == (0, 0, 5)
    assert (new["generated_qty"], new["own_generated_qty"], new["quota"], new["imported_qty"]) == (5, 5, 0, 2)
    assert ok(api.get(f"/api/generate/context?pi={pi}", w.admin))["summary"]["quota"] == 5
    assert {x["bill_seq"] for x in sql.all("SELECT bill_seq FROM sn_import_item WHERE sn IN (%s, %s)", a, b)} == {3}
    ok(api.post("/api/generate/delete", m(pi_no=pi, start_sn=a), w.admin))
    new = _line(api, w, pi, bill, 3)
    assert (new["generated_qty"], new["quota"], new["imported_qty"]) == (4, 1, 1), "删后额度退回新行"


def test_imported_sns_transferred_to_other_pi_count_as_transferred_in(w, api, sql):
    """导入的号转单到别的 PI：目标 PI 的「转入」与生成的号一样计入（生成页列表与详情头部、分配页），
    已生成仍按导入的 PI 计（同生成的号按流水归属 PI）；来源 PI 不算转入。"""
    org, pi, bill = mk(w, ("M1", 3))
    ok(run(api, xlsx(rec(pi, bill, uid("TA"), org)), w.admin))
    w.allocate(pi)
    _, _, to_bill = mk(w, ("M1", 5), org=org)
    to_pi = sql.scalar("SELECT pi FROM sn_prd_mo WHERE bill_no = %s LIMIT 1", to_bill)
    ok(api.post("/api/transfers", bill_body(pi, bill, to_bill, org, to_pi=to_pi), w.admin))
    for p, gen, tin in ((pi, 1, 0), (to_pi, 0, 1)):
        s = ok(api.get(f"/api/generate/context?pi={p}", w.admin))["summary"]
        assert (s["generated_qty"], s["transferred_in"]) == (gen, tin), (p, s)
        row = ok(api.get(f"/api/generate/pis?q={p}", w.admin))["items"][0]
        assert (row["generated_qty"], row["transferred_in"]) == (gen, tin), (p, row)
        assert ok(api.get(f"/api/allocation/context?pi={p}", w.admin))["summary"]["transferred_in"] == tin
    # 同 PI 内转单不算转入
    _, _, same = mk(w, ("M1", 5), org=org)
    sql.exec("UPDATE sn_prd_mo SET pi = %s WHERE bill_no = %s", to_pi, same)
    ok(api.post("/api/transfers", bill_body(to_pi, to_bill, same, org, to_pi=to_pi), w.admin))
    assert ok(api.get(f"/api/generate/context?pi={to_pi}", w.admin))["summary"]["transferred_in"] == 1


def test_import_32_serial_uses_standard_charset(w, api, sql):
    """32 进制按标准字符表 0–9、A–V（2026-12-01，与客户文档一致）：流水号 00DJ = 435、00M0 = 704；
    流水号不填时按它换算。"""
    org, pi, bill = mk(w, ("M1", 3))
    rows = [
        rec(pi, bill, uid("S"), org, base="32", seq_len="4", serial="00DJ", dec="435"),
        rec(pi, bill, uid("S"), org, base="32", seq_len="4", serial="00M0", dec="704"),
        rec(pi, bill, uid("S"), org, base="32", seq_len="4", serial="", dec="435"),
    ]
    r = ok(check(api, xlsx(*rows), w.admin))
    assert (r["total"], r["ok"], r["importable"]) == (3, 3, True), str(r)
    ok(run(api, xlsx(*rows), w.admin))
    got = [x["serial_text"] for x in sql.all("SELECT serial_text FROM sn_import_item WHERE pi_no = %s ORDER BY id", pi)]
    assert got == ["00DJ", "00M0", "00DJ"]


def test_rejects_file_that_inflates_too_large(w, api, monkeypatch):
    """压缩包很小、解压后超过上限的文件（压缩炸弹）不解压，按文件不合法拒绝；正常大小的文件照常检查。"""
    import zipfile

    from app.modules.sn.services import sn_import

    org, pi, bill = mk(w, ("M1", 1))
    normal = xlsx(rec(pi, bill, uid("SZ"), org))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z, zipfile.ZipFile(io.BytesIO(normal)) as src:
        for info in src.infolist():
            z.writestr(info.filename, src.read(info.filename))
        z.writestr("xl/media/pad.bin", b"\0" * (2 * 1024 * 1024))
    bomb = buf.getvalue()
    assert len(bomb) < 64 * 1024, "压缩后很小"
    monkeypatch.setattr(sn_import, "MAX_INFLATED_BYTES", 1024 * 1024)
    assert check(api, bomb, w.admin).code == "IMPORT_FILE_INVALID"
    r = ok(check(api, normal, w.admin))
    assert (r["total"], r["ok"]) == (1, 1), str(r)


# ---------------------------------------------------------------- 2026-12-29 模板精简为 9 列


def test_template_finds_line_by_material_and_attach(w, api, sql):
    """现在的模板（2026-12-29）没有 ERP行号：按 生产订单号 + 物料编码 + 附件项次 找物料行——只有一行时用它；
    有几行时不能导入（列出行号），加「ERP行号」列指定后可导入（ERP行号 留空的行照样自动找）；
    单据没有这个物料、该物料的行都没有附件项次、附件项次对不上时分别报出。PI、生产组织按单据带出。"""
    org, pi, bill = mk(
        w,
        ("M1", 3),  # 1
        ("M2", 3, "100", "A"),  # 2
        ("M2", 3, "100", "A"),  # 3：物料、附件项次与第 2 行相同
        ("M3", 3, "100", ""),  # 4：没有附件项次
        ("M4", 3, "100", "X"),  # 5
        ("M4", 3, "100", ""),  # 6：没有附件项次
    )
    a, b, c = uid("SA"), uid("SB"), uid("SC")
    rows = [
        rec(pi, bill, a, org),  # 2 → 第 1 行
        rec(pi, bill, uid("S"), org, material="M2", attach="A"),  # 3 对应两行
        rec(pi, bill, uid("S"), org, material="M9"),  # 4 单据没有这个物料
        rec(pi, bill, uid("S"), org, material="M3", attach="Z"),  # 5 该物料的行都没有附件项次
        rec(pi, bill, uid("S"), org, material="M4", attach="Y"),  # 6 附件项次对不上
        rec(pi, bill, b, org, material="M4", attach="X"),  # 7 → 第 5 行
    ]
    r = ok(check(api, xlsx(*rows, headers=FULL), w.admin))
    assert codes(r) == {
        3: ["LINE_AMBIGUOUS"],
        4: ["MATERIAL_NOT_FOUND"],
        5: ["LINE_NO_ATTACH"],
        6: ["ATTACH_NOT_FOUND"],
    }, codes(r)
    assert issue(r, 3)["params"] == {"bill_no": bill, "material": "M2", "attach": "A", "seqs": "2、3"}
    assert issue(r, 4)["params"] == {"bill_no": bill, "material": "M9"}
    assert issue(r, 5)["params"] == {"bill_no": bill, "seq": "4"}
    assert issue(r, 6)["params"] == {"bill_no": bill, "material": "M4", "attach": "Y", "attaches": "X、—"}
    assert {x["row"]: x["pi"] for x in r["issues"]} == dict.fromkeys((3, 4, 5, 6), pi), "PI 按单据带出"
    # 加「ERP行号」列指定第 3 行；ERP行号 留空的行照样自动找
    content = xlsx(
        rec(pi, bill, a, org, seq=""),
        rec(pi, bill, c, org, material="M2", attach="A", seq="3"),
        rec(pi, bill, b, org, material="M4", attach="X", seq=""),
        headers=[*FULL, "ERP行号"],
    )
    assert ok(check(api, content, w.admin))["importable"]
    ok(run(api, content, w.admin))
    got = {
        x["sn"]: (x["pi_no"], x["bill_seq"], x["cur_bill_seq"], x["factory_code"], x["material_code"], x["attach_no"])
        for x in sql.all("SELECT * FROM sn_import_item WHERE bill_no = %s", bill)
    }
    assert got == {a: (pi, 1, 1, org, "M1", "1"), c: (pi, 3, 3, org, "M2", "A"), b: (pi, 5, 5, org, "M4", "X")}
    al = ok(api.get(f"/api/allocation/context?pi={pi}", w.admin))
    assert sorted(x["seq"] for x in al["lines"] if x["bill_no"] == bill and x["imported"]) == [1, 3, 5]


def test_old_template_blank_cells_follow_bill(w, api, sql):
    """旧模板的文件（15 列）：PI、ERP行号、生产组织编号、生产组织（2026-12-29 起都选填）留空的格子按没有这一列处理——
    PI、生产组织按单据带出，物料行按物料编码、附件项次找；填了的照旧检查。"""
    org, pi, bill = mk(w, ("M1", 2), ("M2", 2, "100", "2"))
    a, b = uid("SA"), uid("SB")
    rows = [
        rec("", bill, a, "", seq="", org_name=""),
        rec("", bill, b, "", seq="", material="M2", attach="2", serial="000002", org_name=""),
    ]
    r = ok(check(api, xlsx(*rows), w.admin))
    assert (r["total"], r["ok"], r["pis"]) == (2, 2, 1), str(r)
    ok(run(api, xlsx(*rows), w.admin))
    got = {
        x["sn"]: (x["pi_no"], x["bill_seq"], x["factory_code"])
        for x in sql.all("SELECT * FROM sn_import_item WHERE bill_no = %s", bill)
    }
    assert got == {a: (pi, 1, org), b: (pi, 2, org)}
    r = ok(check(api, xlsx(rec(uid("PI"), bill, uid("S"), "", seq="2", org_name="")), w.admin))
    assert codes(r) == {2: ["PI_MISMATCH", "MATERIAL_MISMATCH", "ATTACH_MISMATCH"]}, codes(r)


def test_bill_without_pi_cannot_import(w, api, sql):
    """PI 按单据带出：单据（金蝶）没有 PI 的不能导入；旧模板填了 PI 的同样不能。"""
    org = w.org(uid("O")[:10])
    bill = uid("MO")
    w.order(bill, org, "C1", "", ("M1", 1))
    assert sql.scalar("SELECT pi FROM sn_prd_mo WHERE bill_no = %s", bill) == ""
    r = ok(check(api, xlsx(rec("", bill, uid("S"), org), headers=FULL), w.admin))
    assert codes(r) == {2: ["BILL_NO_PI"]} and issue(r, 2)["params"] == {"bill_no": bill}, str(r)
    r = ok(check(api, xlsx(rec("P1", bill, uid("S"), org)), w.admin))
    assert codes(r) == {2: ["BILL_NO_PI"]}, str(r)


def test_sn2_serial_is_recorded_only(w, api, sql):
    """SN2十进制流水号（2026-12-29 新增入口）：选填，填了须有 SN2、为非负整数、不超过规则能编出的最大流水
    （36 进制 12 位）；导入后按导入记录记在 sn_import_item_sub（没填的不记），导入页明细按字符串列出；
    不参与编号（第二 SN 表的流水仍为导入记录 id）、不推送 MES（明细字段、顺序不变）。"""
    from app.modules.sn.services import sn_import

    top = str(sn_import.DEC2_TOP)
    assert top == str(36**12 - 1)
    org, pi, bill = mk(w, ("M1", 5))
    w.enable_mes(org)
    ok(api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    _, ps, bs = mk(w, ("M1", 1), org=org)
    bad = [
        rec(pi, bill, uid("S"), org, sn2=uid("T"), dec2="x1"),  # 2 不是非负整数
        rec(pi, bill, uid("S"), org, sn2=uid("T"), dec2="-1"),  # 3
        rec(pi, bill, uid("S"), org, sn2=uid("T"), dec2=str(sn_import.DEC2_TOP + 1)),  # 4 超出上限
        rec(ps, bs, uid("S"), org, dec2="5"),  # 5 单 SN 的 PI：没填 SN2
    ]
    r = ok(check(api, xlsx(*bad, headers=FULL), w.admin))
    assert codes(r) == {2: ["DEC2_INVALID"], 3: ["DEC2_INVALID"], 4: ["DEC2_OVERFLOW"], 5: ["DEC2_NO_SN2"]}, codes(r)
    assert issue(r, 4)["params"] == {"max": top}
    a, b, c = uid("SA"), uid("SB"), uid("SC")
    a2, b2, c2 = uid("TA"), uid("TB"), uid("TC")
    rows = [
        rec(pi, bill, a, org, sn2=a2, dec2="7"),
        rec(pi, bill, b, org, serial="000002", sn2=b2, dec2=top),
        rec(pi, bill, c, org, serial="000003", sn2=c2),  # 没填：不记
    ]
    no = ok(run(api, xlsx(*rows, headers=FULL), w.admin))["import_no"]
    got = {
        x["sn"]: x["seq2_dec"]
        for x in sql.all(
            "SELECT s.sn, d.seq2_dec FROM sn_import_item s JOIN sn_import_item_sub d ON d.import_item_id = s.id "
            "WHERE s.import_no = %s",
            no,
        )
    }
    assert got == {a: 7, b: sn_import.DEC2_TOP}
    listed = {x["sn"]: x["seq2_dec"] for x in ok(api.get(f"/api/sn-import/items?import_no={no}", w.admin))["items"]}
    assert listed == {a: "7", b: top, c: None}
    subs = sql.all(
        "SELECT i.seq_dec item_dec, s.seq_dec, s.seq_prefix FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id "
        "WHERE i.pi_no = %s",
        pi,
    )
    assert len(subs) == 3 and all(x["seq_dec"] == x["item_dec"] and x["seq_prefix"] == "" for x in subs), subs
    w.allocate(pi, lines=[(bill, 0)])
    w.push()
    sent = {i["sn"]: i for x in MES.received if x["batch"].get("pi") == pi for i in x["batch"].get("items") or []}
    assert list(sent[a]) == list(sent[b]) == list(sent[c]), "明细字段、顺序与没填 SN2十进制流水号的相同"
    assert (sent[a]["sn2"], sent[a]["serialDec"], sent[b]["serialDec"]) == (a2, "1", "2")


def test_import_locks_bill_pi_without_pi_column(w, api, sql, monkeypatch):
    """文件里没有 PI 列：按单据的 PI 拿 PI 操作锁（PI 正在生成、分配等操作时提示稍后再试）；
    拿锁之后单据的 PI 刚变了（没锁住新 PI）整个文件不导入。"""
    from app.modules.sn.services import sn_import
    from app.platform import locks

    org, pi, bill = mk(w, ("M1", 2))
    content = xlsx(rec(pi, bill, uid("S"), org), headers=FULL)
    h = locks.pi_lock(pi)
    try:
        r = run(api, content, w.admin)
        assert (r.status, r.code) == (409, "PI_BUSY"), str(r)
    finally:
        h.release()
    with monkeypatch.context() as mp:
        mp.setattr(sn_import, "_bill_pis", lambda bills: {"STALE-PI"})
        r = run(api, content, w.admin)
        assert (r.status, r.code, r["params"]) == (409, "IMPORT_PI_CHANGED", {"bill_no": bill, "pi": pi}), str(r)
    assert sql.count("SELECT COUNT(*) FROM sn_import_item WHERE bill_no = %s", bill) == 0
    ok(run(api, content, w.admin))
