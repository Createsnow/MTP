"""登记表（报表管理）：各工厂手工登记的电子档订单。

- 所有页面账户（系统管理员、管理员、普通操作员、审计员）都可查看、新增、修改、删除、导入、导出，不按授权组织过滤。
- 每行记创建人 / 时间（新增、导入时）与最后修改人 / 时间（修改时）；时间按 UTC 存，页面按账户时区显示。
- 修改带读到的版本 ver：别人先改了就拒绝（REPORT_REGISTER_CHANGED），刷新后再改，不会互相覆盖。
- 新增、修改、删除、导入各留一条操作痕迹（删除的痕迹里记被删行的内容）。
- 导入：xlsx 第一张表，按列名认列（与原手工登记表、本页导出的列相同，顺序不限，其他列不读）；
  「订单」为空的行跳过；日期单元格写成 yyyy-MM-dd。导入的行一律追加，创建人为导入人。
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from openpyxl import load_workbook

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db
from app.platform import audit, files

#: 文字列：字段 → (中文列名, 最大长度)。顺序即页面、导出的列顺序
FIELDS: dict[str, tuple[str, int]] = {
    "order_text": ("订单", 500),
    "label_text": ("打标贴日期", 500),
    "line_text": ("线别/楼层", 255),
    "description": ("描述", 500),
    "due_text": ("交期", 64),
    "qc_sent_text": ("发品质", 64),
    "qc_ok_text": ("品质OK", 64),
    "follow_text": ("跟单", 64),
    "remark": ("备注", 500),
}
#: 日期列：导入时日期单元格（含 Excel 日期序号）写成 yyyy-MM-dd
DATE_FIELDS = ("due_text", "qc_sent_text", "qc_ok_text", "follow_text")
ROW_FIELDS = (
    "id",
    *FIELDS,
    "ver",
    "created_by",
    "created_name",
    "created_at",
    "updated_by",
    "updated_name",
    "updated_at",
)

#: 导入时认的列名（去掉空白、* 后比较）：别名 → 字段。原手工表最后一列的表头是一段注释「（注：品质……」，按备注读
_HEADER_ALIASES: dict[str, str] = {
    "订单": "order_text",
    "打标贴日期": "label_text",
    "线别/楼层": "line_text",
    "线别": "line_text",
    "楼层": "line_text",
    "描述": "description",
    "交期": "due_text",
    "发品质": "qc_sent_text",
    "品质OK": "qc_ok_text",
    "品质ok": "qc_ok_text",
    "跟单": "follow_text",
    "备注": "remark",
    "负责人": "remark",
}
_NOTE_HEADER = re.compile(r"^[（(]注")

MAX_MB = 10
MAX_BYTES = MAX_MB * 1024 * 1024
MAX_INFLATED_BYTES = 256 * 1024 * 1024
MAX_ROWS = 20_000
#: 在前几行里找表头（原手工表第一行是标题「已做电子档订单…」，第二行才是表头）
HEADER_SCAN_ROWS = 10
EXPORT_MAX = 200_000
#: Excel 日期序号的合理范围（1982-02-11 ～ 2119-03-05）：其外的整数按文字原样存
_SERIAL_MIN, _SERIAL_MAX = 30_000, 80_000
_EXCEL_EPOCH = date(1899, 12, 30)


# ================================================================== 查询


@dataclass(frozen=True)
class Filter:
    keyword: str | None = None
    line: str | None = None
    operator: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    #: 日期筛选按账户的显示时区（分钟），换算成 UTC 区间
    tz_offset_min: int = util.DEFAULT_TZ_OFFSET_MIN


def tz_offset(cu: CurrentUser) -> int:
    """账户的显示时区（与组织模块 factories.tz_offset 同一口径：只绑一个生产组织时用它的时区，否则东八区）。"""
    if len(cu.factories) != 1:
        return util.DEFAULT_TZ_OFFSET_MIN
    v = db.scalar("SELECT tz_offset_min FROM sn_factory WHERE factory_code = %s", cu.factories[0])
    return util.DEFAULT_TZ_OFFSET_MIN if v is None else int(v)


def _where(f: Filter) -> tuple[str, list]:
    sql, args = " WHERE 1=1", []
    kw = util.trim(f.keyword)
    if kw:
        like = util.like_any(kw)
        sql += " AND (order_text LIKE %s OR label_text LIKE %s OR description LIKE %s OR remark LIKE %s)"
        args += [like] * 4
    line = util.trim(f.line)
    if line:
        sql += " AND line_text LIKE %s"
        args.append(util.like_any(line))
    op = util.trim(f.operator)
    if op:
        like = util.like_any(op)
        sql += " AND (created_by LIKE %s OR created_name LIKE %s OR updated_by LIKE %s OR updated_name LIKE %s)"
        args += [like] * 4
    if f.date_from or f.date_to:
        # 创建或最后修改落在所选日期（账户时区的自然日）内
        off = timedelta(minutes=f.tz_offset_min)
        frm = datetime.combine(f.date_from or date(2000, 1, 1), time()) - off
        to = datetime.combine((f.date_to or date(2999, 12, 30)) + timedelta(days=1), time()) - off
        if frm >= to:
            raise biz(ErrorCode.VALIDATION, detail="from > to")
        sql += " AND ((created_at >= %s AND created_at < %s) OR (updated_at >= %s AND updated_at < %s))"
        args += [frm, to, frm, to]
    return sql, args


def _json(r: dict) -> dict:
    return util.jrow(r, ROW_FIELDS)


def list_rows(f: Filter, page: util.Page) -> dict:
    """新登记的在前（id 倒序）。"""
    sql, args = _where(f)
    total = int(db.scalar(f"SELECT COUNT(*) FROM rpt_register{sql}", *args) or 0)
    rows = db.all(f"SELECT * FROM rpt_register{sql} ORDER BY id DESC LIMIT %s, %s", *args, page.offset, page.size)
    return util.page_result([_json(r) for r in rows], total, page)


def export_check(f: Filter) -> dict:
    sql, args = _where(f)
    n = int(db.scalar(f"SELECT COUNT(*) FROM rpt_register{sql}", *args) or 0)
    return {"limit": EXPORT_MAX, "truncated": n > EXPORT_MAX, "rows": min(n, EXPORT_MAX)}


EXPORT_HEADERS = ["序号", *(v[0] for v in FIELDS.values()), "创建人", "创建时间", "修改人", "修改时间"]


def _when(v: datetime | None, off: int) -> str | None:
    return None if v is None else (v + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def _who(no: str | None, name: str | None) -> str:
    return " ".join(x for x in (no, name) if x)


def _export_rows(f: Filter) -> Iterator[list]:
    sql, args = _where(f)
    last, left = 2**63 - 1, EXPORT_MAX
    while left > 0:
        page = db.all(f"SELECT * FROM rpt_register{sql} AND id < %s ORDER BY id DESC LIMIT 2000", *args, last)
        if not page:
            return
        for r in page:
            if left <= 0:
                return
            left -= 1
            last = r["id"]
            yield [
                r["id"],
                *(r[k] for k in FIELDS),
                _who(r["created_by"], r["created_name"]),
                _when(r["created_at"], f.tz_offset_min),
                _who(r["updated_by"], r["updated_name"]),
                _when(r["updated_at"], f.tz_offset_min),
            ]


def export(f: Filter) -> Iterator[bytes]:
    """导出（列与导入认的列名相同，导出的文件可再导入；时间按账户时区）。最多 20 万行。"""
    return files.xlsx_bytes("登记表", EXPORT_HEADERS, _export_rows(f))


# ================================================================== 增、改、删


def _values(body: dict) -> dict[str, str]:
    """各文字列去首尾空白；订单必填；超长拒绝。"""
    out: dict[str, str] = {}
    for k, (label, n) in FIELDS.items():
        v = util.trim(body.get(k) if isinstance(body.get(k), str) else None)
        if len(v) > n:
            raise biz(ErrorCode.REPORT_REGISTER_TOO_LONG, field=label, max=n)
        out[k] = v
    if not out["order_text"]:
        raise biz(ErrorCode.REPORT_REGISTER_ORDER_REQUIRED)
    return out


def _must(row_id: int, lock: bool = False) -> dict:
    r = db.one("SELECT * FROM rpt_register WHERE id = %s" + (" FOR UPDATE" if lock else ""), row_id)
    if r is None:
        raise biz(ErrorCode.REPORT_REGISTER_NOT_FOUND)
    return r


def _brief(v: dict) -> str:
    """痕迹里记的行内容（不超过 2000 字，由 audit.info 截断）。"""
    return "；".join(f"{label}={v.get(k) or ''}" for k, (label, _n) in FIELDS.items() if v.get(k))


def create(cu: CurrentUser, body: dict) -> dict:
    v = _values(body)
    now = util.now()
    with db.tx():
        new_id = db.insert(
            "INSERT INTO rpt_register(order_text, label_text, line_text, description, due_text, qc_sent_text, "
            "qc_ok_text, follow_text, remark, ver, created_by, created_name, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s,%s)",
            *(v[k] for k in FIELDS),
            cu.emp_no,
            util.cut(cu.name or "", 64),
            now,
        )
        audit.record(cu, audit.entry(audit.REPORT_REGISTER_CREATE).request(str(new_id)).info(_brief(v)))
    return _json(_must(new_id))


def update(cu: CurrentUser, row_id: int, body: dict) -> dict:
    v = _values(body)
    ver = body.get("ver")
    with db.tx():
        old = _must(row_id, lock=True)
        if ver is None or int(ver) != int(old["ver"]):
            raise biz(ErrorCode.REPORT_REGISTER_CHANGED)
        changed = [FIELDS[k][0] for k in FIELDS if (old[k] or "") != v[k]]
        if changed:
            db.exec(
                "UPDATE rpt_register SET order_text = %s, label_text = %s, line_text = %s, description = %s, "
                "due_text = %s, qc_sent_text = %s, qc_ok_text = %s, follow_text = %s, remark = %s, ver = ver + 1, "
                "updated_by = %s, updated_name = %s, updated_at = %s WHERE id = %s",
                *(v[k] for k in FIELDS),
                cu.emp_no,
                util.cut(cu.name or "", 64),
                util.now(),
                row_id,
            )
            audit.record(
                cu,
                audit.entry(audit.REPORT_REGISTER_UPDATE)
                .request(str(row_id))
                .info(
                    "改了："
                    + "、".join(changed)
                    + "。"
                    + "；".join(f"{FIELDS[k][0]}：{old[k] or ''} → {v[k]}" for k in FIELDS if (old[k] or "") != v[k])
                ),
            )
    return _json(_must(row_id))


def delete(cu: CurrentUser, row_id: int) -> dict:
    with db.tx():
        old = _must(row_id, lock=True)
        db.exec("DELETE FROM rpt_register WHERE id = %s", row_id)
        audit.record(
            cu,
            audit.entry(audit.REPORT_REGISTER_DELETE)
            .request(str(row_id))
            .info(_brief(old) + f"；创建 {_who(old['created_by'], old['created_name'])} {util.jv(old['created_at'])}"),
        )
    return {"id": row_id, "deleted": True}


# ================================================================== 导入


def _check_inflated(content: bytes) -> None:
    """按 zip 目录登记的解压后大小挡住异常文件（与 SN 导入同一做法）；不是 zip 的交给 load_workbook 报格式不对。"""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            total = sum(i.file_size for i in z.infolist())
    except (zipfile.BadZipFile, ValueError, OSError):
        return
    if total > MAX_INFLATED_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_INVALID)


def _header_key(v: object) -> str:
    return re.sub(r"[\s*＊]", "", str(v)) if v is not None else ""


def _header(cells: list) -> dict[str, int] | None:
    """表头行：认出的列（字段 → 列下标）；没有「订单」列返回 None（不是表头行）。"""
    at: dict[str, int] = {}
    for i, v in enumerate(cells):
        key = _header_key(v)
        if not key:
            continue
        field = _HEADER_ALIASES.get(key) or _HEADER_ALIASES.get(key.upper())
        if field is None and _NOTE_HEADER.match(key):
            field = "remark"
        if field is not None and field not in at:
            at[field] = i
    return at if "order_text" in at else None


def cell_text(v: object, as_date: bool) -> str:
    """单元格 → 文字：日期写 yyyy-MM-dd（日期列里 Excel 日期序号也换算）；整数不带 .0；其他原样去首尾空白。"""
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time() else v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        if as_date and float(v).is_integer() and _SERIAL_MIN <= v <= _SERIAL_MAX:
            return (_EXCEL_EPOCH + timedelta(days=int(v))).isoformat()
        return str(int(v)) if float(v).is_integer() else str(v)
    return str(v).strip()


def read_rows(content: bytes) -> list[dict[str, str]]:
    """读第一张表：前 HEADER_SCAN_ROWS 行里找带「订单」的表头行，其后逐行读；订单为空的行跳过。"""
    if not content:
        raise biz(ErrorCode.IMPORT_EMPTY)
    if len(content) > MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=MAX_MB)
    _check_inflated(content)
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, TypeError):
        raise biz(ErrorCode.IMPORT_FILE_INVALID) from None
    try:
        ws = wb.worksheets[0] if wb.worksheets else None
        if ws is None:
            raise biz(ErrorCode.IMPORT_EMPTY)
        ws.reset_dimensions()
        at: dict[str, int] | None = None
        out: list[dict[str, str]] = []
        for no, values in enumerate(ws.iter_rows(values_only=True), start=1):
            cells = list(values or ())
            if at is None:
                at = _header(cells)
                if at is None and no >= HEADER_SCAN_ROWS:
                    raise biz(ErrorCode.REPORT_REGISTER_HEADER)
                continue
            row = {k: cell_text(cells[i] if i < len(cells) else None, k in DATE_FIELDS) for k, i in at.items()}
            if not row.get("order_text"):
                continue
            for k, (label, n) in FIELDS.items():
                if len(row.get(k, "")) > n:
                    raise biz(ErrorCode.REPORT_REGISTER_IMPORT_TOO_LONG, row=no, field=label, max=n)
            out.append(row)
            if len(out) > MAX_ROWS:
                raise biz(ErrorCode.IMPORT_TOO_MANY, max=MAX_ROWS, rows=f"{MAX_ROWS}+")
        if at is None:
            raise biz(ErrorCode.REPORT_REGISTER_HEADER)
        if not out:
            raise biz(ErrorCode.IMPORT_EMPTY)
        return out
    finally:
        wb.close()


def import_rows(cu: CurrentUser, content: bytes, file_name: str | None) -> dict:
    """整个文件一个事务：全部导入或一行也不导入。按文件里的顺序追加（先读到的 id 小）。"""
    rows = read_rows(content)
    now = util.now()
    name = util.cut(cu.name or "", 64)
    with db.tx():
        db.exec_many(
            "INSERT INTO rpt_register(order_text, label_text, line_text, description, due_text, qc_sent_text, "
            "qc_ok_text, follow_text, remark, ver, created_by, created_name, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,1,%s,%s,%s)",
            [(*(r.get(k, "") for k in FIELDS), cu.emp_no, name, now) for r in rows],
        )
        audit.record(
            cu,
            audit.entry(audit.REPORT_REGISTER_IMPORT)
            .count(len(rows))
            .info(f"文件 {util.cut(util.trim(file_name), 200) or '-'}，导入 {len(rows)} 行"),
        )
    return {"imported": len(rows)}
