"""SN号登记（原登记表，登记管理）：各工厂手工登记的电子档订单。

- 所有页面账户（系统管理员、管理员、普通操作员、审计员）都可查看、新增、修改、删除、导入、导出，不按授权组织过滤。
- 每行记创建人 / 时间（新增、导入时）与最后修改人 / 时间（修改时）；时间按 UTC 存，页面按账户时区显示。
- 修改带读到的版本 ver：别人先改了就拒绝（REPORT_REGISTER_CHANGED），刷新后再改，不会互相覆盖。
- 新增、修改、删除、导入各留一条操作痕迹（删除的痕迹里记被删行的内容）。
- 导入：xlsx 第一张表，按列名认列（与原手工登记表、本页导出的列相同，顺序不限）；认出的列全空的行跳过
  （不要求有订单）；日期单元格写成 yyyy-MM-dd。导入的行一律追加，创建人为导入人。
  列名都相同时直接导入；有不能导入的列时，页面先列出来，确认后才导入（2026-12-24，import_check）。
  内容有问题（年度、生产组织不对，超长，只填了年度）时整个文件不导入，检查时一次列出全部问题和行号，由用户改文件。
- 年度（year_no，2026-12-08）：可空的整数列，排在「订单」之后；新增时页面默认填当年，导入认「年度 / 年份」列。
- 新增列（2026-12-08）：页面「列设置」里新增的文字列（表 rpt_register_col），插在指定列之后，值存 rpt_register.ext；
  所有页面账户都可以新增、修改（改名 / 移动）、删除列（留操作痕迹）。删除列只标删除（值保留），
  后退 / 回滚时列和值一起回来。
- 提交记录（2026-12-08）：登记表的每次写（行、导入、列）都在命名锁内进行并记一条提交（rpt_register_commit，
  改动明细 rpt_register_change 存改前 / 改后的完整内容），后退、前进、撤销、发布、回滚见 services/history.py。
  列顺序是一条链（每列记紧跟在哪一列后面），插入、移动、删除在命名锁内把前后接上。导入、导出都带新增列（按列名认列）。
- 排序（2026-12-08）：列表与导出按 sort（序号、订单、年度、线别/楼层、交期、发品质、品质OK、跟单、创建时间、修改时间、
  任一新增列）+ dir（asc / desc）排序，空值一律排在最后，同值按序号倒序；不传为序号倒序（新登记的在前）。
"""

from __future__ import annotations

import io
import itertools
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from openpyxl import load_workbook

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db
from app.platform import audit, files, locks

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
#: 年度：可空整数（2026-12-10 起排在「跟单」之后）
YEAR_KEY = "year_no"
YEAR_LABEL = "年度"
YEAR_MIN, YEAR_MAX = 1900, 2100
#: 生产组织（2026-12-10）：可空，sn_factory 的编码；排在「年度」之后
FACTORY_KEY = "factory_code"
FACTORY_LABEL = "生产组织"
#: 可空的内置列（空为 NULL；其他文字列空为空串）
NULLABLE = (YEAR_KEY, FACTORY_KEY)
#: 内置的数据列（不含序号与创建 / 修改人、时间）：显示、导出的默认顺序；新增列插在它们之间。
#: 2026-12-10：年度从「订单」之后移到「跟单」之后，其后接生产组织，备注在最后
BUILTIN_ORDER = (*(k for k in FIELDS if k != "remark"), YEAR_KEY, FACTORY_KEY, "remark")
BUILTIN_LABELS: dict[str, str] = {
    k: {YEAR_KEY: YEAR_LABEL, FACTORY_KEY: FACTORY_LABEL}.get(k) or FIELDS[k][0] for k in BUILTIN_ORDER
}
#: 一行的数据（提交记录里存的、比对是否改过的内容；也是写库的字段顺序）：内置列 + 新增列的值 ext
ROW_DATA = (*FIELDS, YEAR_KEY, FACTORY_KEY, "ext")
ROW_FIELDS = (
    "id",
    *FIELDS,
    YEAR_KEY,
    FACTORY_KEY,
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
    "年度": YEAR_KEY,
    "年份": YEAR_KEY,
    "生产组织": FACTORY_KEY,
    "组织": FACTORY_KEY,
}
#: 导出里内置的其他列名（新增列不能与它们重名）
_SYSTEM_HEADERS = ("序号", "创建人", "创建时间", "修改人", "修改时间")

#: 新增列：键 c<id>；最多 MAX_COLS 列；列名最长 LABEL_MAX 字；值最长 EXT_MAX 字
COL_KEY = re.compile(r"^c([1-9]\d{0,17})$")
MAX_COLS = 20
LABEL_MAX = 32
EXT_MAX = 500

#: 可排序的内置列 → 排序方式：text 文字（空串排最后）、null 可空（空排最后）、time 创建时间、id 序号
SORTABLE: dict[str, str] = {
    "id": "id",
    "order_text": "text",
    YEAR_KEY: "null",
    FACTORY_KEY: "null",
    "line_text": "text",
    "due_text": "text",
    "qc_sent_text": "text",
    "qc_ok_text": "text",
    "follow_text": "text",
    "created_at": "time",
    "updated_at": "null",
    #: 默认：按最后修改时间（没改过按创建时间）从新到旧
    "modified": "modified",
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
    #: 排序列（SORTABLE 的键或新增列 c<id>），不传为序号；dir 为 asc / desc，不传为 desc
    sort: str | None = None
    dir: str | None = None
    #: 年度（2026-12-10）：只看这一年度的行
    year: int | None = None
    #: 生产组织（2026-12-10）：只看这些组织的行；空 = 不限（含没填组织的行）
    factories: tuple[str, ...] = ()
    #: 交期（2026-12-10）：交期是 yyyy-MM-dd 且落在这段日期内的行（交期是文字的不算）
    due_from: date | None = None
    due_to: date | None = None
    #: 按列条件（2026-12-15）：((列键, 条件, 值), ...)，几条之间为「且」；见 COND_OPS
    conds: tuple[tuple[str, str, str], ...] = ()


#: 按列条件（2026-12-15）：like 包含、eq 等于、empty 为空、filled 不为空；最多 COND_MAX 条
COND_OPS = ("like", "eq", "empty", "filled")
COND_MAX = 10


def parse_conds(raw: str | None) -> tuple[tuple[str, str, str], ...]:
    """列表、导出的 cond 参数（JSON 数组 [{key, op, value}]）→ 条件元组；列键在 _cond_sql 里按当前的列校验。"""
    text = util.trim(raw)
    if not text:
        return ()
    try:
        items = json.loads(text)
    except ValueError:
        raise biz(ErrorCode.VALIDATION, detail="cond") from None
    if not isinstance(items, list) or len(items) > COND_MAX:
        raise biz(ErrorCode.VALIDATION, detail="cond")
    out = []
    for x in items:
        if not isinstance(x, dict):
            raise biz(ErrorCode.VALIDATION, detail="cond")
        key, op, value = (x.get(k) for k in ("key", "op", "value"))
        if not isinstance(key, str) or op not in COND_OPS:
            raise biz(ErrorCode.VALIDATION, detail="cond")
        v = util.trim(value if isinstance(value, str) else None if value is None else str(value))
        if op in ("like", "eq") and not v:
            continue  # 没填值的「包含 / 等于」不起作用
        out.append((key, op, v))
    return tuple(out)


def _cond_sql(key: str, op: str, v: str) -> tuple[str, list]:
    """一条按列条件的 SQL。文字列空为空串；年度、生产组织空为 NULL；新增列的值在 ext（空的不存）。"""
    if key in FIELDS:
        if op == "empty":
            return f"{key} = ''", []
        if op == "filled":
            return f"{key} <> ''", []
        return (f"{key} LIKE %s", [util.like_any(v)]) if op == "like" else (f"{key} = %s", [v])
    if key == YEAR_KEY:
        if op in ("empty", "filled"):
            return f"{key} IS {'' if op == 'empty' else 'NOT '}NULL", []
        if op == "like":
            return f"CAST({key} AS CHAR) LIKE %s", [util.like_any(v)]
        try:
            return f"{key} = %s", [parse_year(v)]
        except ValueError:
            raise biz(ErrorCode.REPORT_REGISTER_YEAR, min=YEAR_MIN, max=YEAR_MAX) from None
    if key == FACTORY_KEY:
        if op in ("empty", "filled"):
            return f"{key} IS {'' if op == 'empty' else 'NOT '}NULL", []
        if op == "like":
            like = util.like_any(v)
            return (
                f"{key} IN (SELECT factory_code FROM sn_factory WHERE factory_code LIKE %s OR factory_name LIKE %s)",
                [like, like],
            )
        return f"{key} = %s", [v]
    if COL_KEY.match(key) and key in _active_keys():
        expr = "JSON_UNQUOTE(JSON_EXTRACT(ext, %s))"
        p = _ext_path(key)
        if op == "empty":
            return f"({expr} IS NULL OR {expr} = '')", [p, p]
        if op == "filled":
            return f"({expr} IS NOT NULL AND {expr} <> '')", [p, p]
        return (f"{expr} LIKE %s", [p, util.like_any(v)]) if op == "like" else (f"{expr} = %s", [p, v])
    raise biz(ErrorCode.VALIDATION, detail=f"cond {util.cut(key, 40)}")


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
    if f.year is not None:
        sql += f" AND {YEAR_KEY} = %s"
        args.append(f.year)
    if f.factories:
        sql += f" AND {FACTORY_KEY} IN ({', '.join(['%s'] * len(f.factories))})"
        args += list(f.factories)
    if f.due_from or f.due_to:
        if f.due_from and f.due_to and f.due_from > f.due_to:
            raise biz(ErrorCode.VALIDATION, detail="due_from > due_to")
        # 交期是文字（日期写成 yyyy-MM-dd）：只比较日期格式的交期，按字典序即日期顺序
        sql += " AND due_text REGEXP '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'"
        if f.due_from:
            sql += " AND due_text >= %s"
            args.append(f.due_from.isoformat())
        if f.due_to:
            sql += " AND due_text <= %s"
            args.append(f.due_to.isoformat())
    for key, op, v in f.conds:
        c, a = _cond_sql(key, op, v)
        sql += f" AND {c}"
        args += a
    return sql, args


def _ext_path(key: str) -> str:
    return f'$."{key}"'


def _order(f: Filter) -> tuple[str, list, bool]:
    """ORDER BY 子句、参数，以及是否按序号倒序（导出可按序号翻页）。空值一律排最后，同值按序号倒序。
    不传 sort：按最后修改时间（没改过按创建时间）从新到旧（2026-12-10）。"""
    key = util.trim(f.sort) or "modified"
    d = (util.trim(f.dir) or "desc").lower()
    if d not in ("asc", "desc"):
        raise biz(ErrorCode.REPORT_REGISTER_SORT, sort=f"{key} {d}")
    d = d.upper()
    kind = SORTABLE.get(key)
    if kind == "id":
        return f" ORDER BY id {d}", [], d == "DESC"
    if kind == "text":
        return f" ORDER BY ({key} = '') ASC, {key} {d}, id DESC", [], False
    if kind == "null":
        return f" ORDER BY ({key} IS NULL) ASC, {key} {d}, id DESC", [], False
    if kind == "time":
        return f" ORDER BY {key} {d}, id {d}", [], False
    if kind == "modified":
        return f" ORDER BY COALESCE(updated_at, created_at) {d}, id {d}", [], False
    if COL_KEY.match(key):
        # 列已删除时全为空，等同按序号倒序；按文字排序规则（与内置文字列相同），不区分大小写
        expr = "JSON_UNQUOTE(JSON_EXTRACT(ext, %s)) COLLATE utf8mb4_0900_ai_ci"
        p = _ext_path(key)
        return f" ORDER BY ({expr} IS NULL) ASC, {expr} {d}, id DESC", [p, p], False
    raise biz(ErrorCode.REPORT_REGISTER_SORT, sort=key)


def _ext(r: dict) -> dict[str, str]:
    v = r.get("ext")
    if not v:
        return {}
    if isinstance(v, (bytes, str)):
        v = json.loads(v)
    return {k: str(x) for k, x in v.items()} if isinstance(v, dict) else {}


def _active_keys() -> set[str]:
    return {f"c{r['id']}" for r in db.all("SELECT id FROM rpt_register_col WHERE deleted_at IS NULL")}


def _json(r: dict, keys: set[str] | None = None) -> dict:
    """接口返回的一行；ext 只含在用的新增列（已删除的列的值保留在库里，不返回）。"""
    out = util.jrow(r, ROW_FIELDS)
    keys = _active_keys() if keys is None else keys
    out["ext"] = {k: v for k, v in _ext(r).items() if k in keys}
    return out


def list_rows(f: Filter, page: util.Page) -> dict:
    """默认最近修改的在前（没改过按创建时间）；可按 sort / dir 排序。"""
    sql, args = _where(f)
    osql, oargs, _ = _order(f)
    total = int(db.scalar(f"SELECT COUNT(*) FROM rpt_register{sql}", *args) or 0)
    rows = db.all(f"SELECT * FROM rpt_register{sql}{osql} LIMIT %s, %s", *args, *oargs, page.offset, page.size)
    keys = _active_keys()
    return util.page_result([_json(r, keys) for r in rows], total, page)


def export_check(f: Filter) -> dict:
    sql, args = _where(f)
    _order(f)
    n = int(db.scalar(f"SELECT COUNT(*) FROM rpt_register{sql}", *args) or 0)
    return {"limit": EXPORT_MAX, "truncated": n > EXPORT_MAX, "rows": min(n, EXPORT_MAX)}


def export_headers(cols: list[dict]) -> list[str]:
    """序号、数据列（内置列与新增列按页面顺序）、创建人 / 时间、修改人 / 时间。"""
    return ["序号", *(c["label"] for c in cols), "创建人", "创建时间", "修改人", "修改时间"]


def _when(v: datetime | None, off: int) -> str | None:
    return None if v is None else (v + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def _who(no: str | None, name: str | None) -> str:
    return " ".join(x for x in (no, name) if x)


def factory_names() -> dict[str, str]:
    """生产组织编码 → 名称（全部组织，含停用的；登记不按授权组织过滤）。"""
    return {r["factory_code"]: r["factory_name"] for r in db.all("SELECT factory_code, factory_name FROM sn_factory")}


def factory_text(code: str | None, names: dict[str, str]) -> str:
    """导出、显示用：「名称（编码）」；库里没有这个组织时只写编码。"""
    if not code:
        return ""
    name = names.get(code)
    return f"{name}（{code}）" if name and name != code else code


def options() -> dict:
    """筛选与编辑用的下拉选项：已登记过的年度（新的在前）、全部生产组织（编码、名称）。"""
    years = [
        int(r["y"]) for r in db.all(f"SELECT DISTINCT {YEAR_KEY} AS y FROM rpt_register WHERE {YEAR_KEY} IS NOT NULL")
    ]
    rows = db.all("SELECT factory_code, factory_name, enabled FROM sn_factory ORDER BY factory_code")
    return {
        "years": sorted(years, reverse=True),
        "factories": [
            {"code": r["factory_code"], "name": r["factory_name"], "enabled": bool(r["enabled"])} for r in rows
        ],
    }


def _cell(r: dict, ext: dict[str, str], key: str, names: dict[str, str]) -> object:
    if key == FACTORY_KEY:
        return factory_text(r[key], names)
    if key in FIELDS or key == YEAR_KEY:
        return r[key]
    return ext.get(key, "")


def _pages(f: Filter) -> Iterator[list[dict]]:
    """按页面的排序分页读：默认顺序按序号翻页，其他排序按偏移翻页（每页 2000 行）。"""
    sql, args = _where(f)
    osql, oargs, by_id = _order(f)
    if by_id:
        last = 2**63 - 1
        while True:
            page = db.all(f"SELECT * FROM rpt_register{sql} AND id < %s ORDER BY id DESC LIMIT 2000", *args, last)
            if not page:
                return
            last = page[-1]["id"]
            yield page
    offset = 0
    while True:
        page = db.all(f"SELECT * FROM rpt_register{sql}{osql} LIMIT %s, 2000", *args, *oargs, offset)
        if not page:
            return
        offset += len(page)
        yield page


def _export_rows(f: Filter, cols: list[dict]) -> Iterator[list]:
    left = EXPORT_MAX
    names = factory_names()
    for page in _pages(f):
        for r in page:
            if left <= 0:
                return
            left -= 1
            ext = _ext(r)
            yield [
                r["id"],
                *(_cell(r, ext, c["key"], names) for c in cols),
                _who(r["created_by"], r["created_name"]),
                _when(r["created_at"], f.tz_offset_min),
                _who(r["updated_by"], r["updated_name"]),
                _when(r["updated_at"], f.tz_offset_min),
            ]


def export(f: Filter) -> Iterator[bytes]:
    """导出（列与导入认的列名相同，导出的文件可再导入；列顺序、行顺序与页面相同；时间按账户时区）。最多 20 万行。"""
    _order(f)
    cols = layout()
    return files.xlsx_bytes("SN号登记", export_headers(cols), _export_rows(f, cols))


# ================================================================== 列（内置列 + 新增列）


def _col_rows() -> list[dict]:
    """在用的新增列（不含已删除的）。"""
    return db.all("SELECT * FROM rpt_register_col WHERE deleted_at IS NULL ORDER BY id")


def all_cols(lock: bool = True) -> dict[int, dict]:
    """全部新增列（含已删除的），在事务里默认加锁读。"""
    sql = "SELECT * FROM rpt_register_col ORDER BY id" + (" FOR UPDATE" if lock else "")
    return {r["id"]: r for r in db.all(sql)}


def _col_json(r: dict) -> dict:
    return {
        "key": f"c{r['id']}",
        "id": r["id"],
        "label": r["label"],
        "builtin": False,
        "sortable": True,
        "after_key": r["after_key"],
        "ver": r["ver"],
    }


def layout(rows: list[dict] | None = None) -> list[dict]:
    """数据列的显示顺序：内置列按 BUILTIN_ORDER，每列后面接上跟在它后面的新增列（链）。
    链断了的新增列（不应出现）排到最后，不丢。"""
    rows = _col_rows() if rows is None else rows
    child: dict[str, dict] = {}
    for r in rows:
        child.setdefault(r["after_key"], r)
    out: list[dict] = []
    seen: set[int] = set()

    def walk(key: str) -> None:
        r = child.get(key)
        while r is not None and r["id"] not in seen:
            seen.add(r["id"])
            out.append(_col_json(r))
            r = child.get(f"c{r['id']}")

    for k in BUILTIN_ORDER:
        out.append({"key": k, "label": BUILTIN_LABELS[k], "builtin": True, "sortable": k in SORTABLE})
        walk(k)
    for r in rows:
        if r["id"] not in seen:
            seen.add(r["id"])
            out.append(_col_json(r))
            walk(f"c{r['id']}")
    return out


def columns() -> dict:
    """数据列（按显示顺序）与新增列的上限；序号、创建 / 修改人与时间固定在两头，不在这里。"""
    return {"items": layout(), "max": MAX_COLS, "label_max": LABEL_MAX}


def _custom(cols: list[dict]) -> list[dict]:
    return [c for c in cols if not c["builtin"]]


@contextmanager
def write_lock() -> Iterator[None]:
    """登记表的所有写（行、导入、列、后退 / 前进 / 撤销 / 回滚）串行：提交记录的 id 顺序就是真实的变化顺序。
    最多等 10 秒，拿不到报 CONFLICT_RETRY。"""
    h = locks.try_acquire("rpt_register", ["write"], 10)
    if h is None:
        raise biz(ErrorCode.CONFLICT_RETRY)
    try:
        yield
    finally:
        h.release()


# ================================================================== 提交记录（快照、记一条提交）

#: 提交的种类：前 7 种是直接修改，UNDO / REDO 是后退 / 前进，REVERT 撤销某一条，ROLLBACK 整表回滚，ROW_RESTORE 单行恢复
KINDS = (
    "ROW_CREATE",
    "ROW_UPDATE",
    "ROW_DELETE",
    "IMPORT",
    "COL_CREATE",
    "COL_UPDATE",
    "COL_DELETE",
    "UNDO",
    "REDO",
    "REVERT",
    "ROLLBACK",
    "ROW_RESTORE",
)


def row_snap(r: dict | None) -> dict | None:
    """一行的快照：数据（ROW_DATA）+ _meta（创建人 / 时间，恢复已删除的行时原样写回，不参与比对）。"""
    if r is None:
        return None
    out: dict = {k: r[k] for k in ROW_DATA if k not in ("ext", FACTORY_KEY)}
    # 生产组织（2026-12-10 新增）只在有值时记：与此前的快照（没有这个键）比对时，没填组织算没变
    if r.get(FACTORY_KEY):
        out[FACTORY_KEY] = r[FACTORY_KEY]
    out["ext"] = _ext(r)
    out["_meta"] = {
        "created_by": r["created_by"],
        "created_name": r["created_name"],
        "created_at": util.jv(r["created_at"]),
    }
    return out


def col_snap(r: dict | None) -> dict | None:
    if r is None:
        return None
    return {
        "label": r["label"],
        "after_key": r["after_key"],
        "deleted": r["deleted_at"] is not None,
        "_meta": {
            "created_by": r["created_by"],
            "created_name": r["created_name"],
            "created_at": util.jv(r["created_at"]),
        },
    }


def data_of(snap: dict | None) -> dict | None:
    return None if snap is None else {k: v for k, v in snap.items() if k != "_meta"}


def _dump(snap: dict | None) -> str | None:
    return None if snap is None else json.dumps(snap, ensure_ascii=False, sort_keys=True, default=str)


def record(
    cu: CurrentUser,
    kind: str,
    summary: str,
    changes: list[tuple[str, int, dict | None, dict | None]],
    row_id: int | None = None,
    target_id: int | None = None,
) -> int:
    """记一条提交（须在 write_lock 与事务内）：changes 为 (row / col, id, 改前快照, 改后快照)，数据没变的不记。"""
    real = [c for c in changes if data_of(c[2]) != data_of(c[3])]
    cid = db.insert(
        "INSERT INTO rpt_register_commit(kind, summary, row_id, target_id, n_changes, created_by, created_name, "
        "created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        kind,
        util.cut(summary, 500),
        row_id,
        target_id,
        len(real),
        cu.emp_no or "system",
        util.cut(cu.name or "", 64),
        util.now(),
    )
    db.exec_many(
        "INSERT INTO rpt_register_change(commit_id, entity, entity_id, before_json, after_json) "
        "VALUES (%s, %s, %s, %s, %s)",
        [(cid, e, i, _dump(b), _dump(a)) for e, i, b, a in real],
    )
    return cid


def _col_commit(cu: CurrentUser, kind: str, summary: str, before: dict[int, dict]) -> int:
    """列操作后：与操作前的全部列比对，改过的（含被接上的前后列）记进提交。"""
    after = all_cols()
    ids = sorted(set(before) | set(after))
    return record(cu, kind, summary, [("col", i, col_snap(before.get(i)), col_snap(after.get(i))) for i in ids])


def _norm(label: str) -> str:
    return _header_key(label).casefold()


def _label(v: object) -> str:
    s = util.trim(v if isinstance(v, str) else None)
    if not s or len(s) > LABEL_MAX or "*" in s or "＊" in s or _NOTE_HEADER.match(_header_key(s)):
        raise biz(ErrorCode.REPORT_REGISTER_COL_LABEL, max=LABEL_MAX)
    return s


def _check_label(label: str, rows: list[dict], self_id: int | None) -> None:
    """不与内置列名（含导入认的别名）、导出的固定列名、其他新增列重名（比较时去掉空白、不分大小写）。"""
    k = _norm(label)
    taken = {_norm(x) for x in (*_HEADER_ALIASES, *_SYSTEM_HEADERS, *BUILTIN_LABELS.values())}
    taken |= {_norm(r["label"]) for r in rows if r["id"] != self_id}
    if not k or k in taken:
        raise biz(ErrorCode.REPORT_REGISTER_COL_DUPLICATE, label=label)


def _check_after(after: str, rows: list[dict], self_id: int | None) -> None:
    ok = after in BUILTIN_ORDER or any(f"c{r['id']}" == after and r["id"] != self_id for r in rows)
    if not ok:
        raise biz(ErrorCode.REPORT_REGISTER_COL_AFTER)


def _col_pos(after: str, rows: list[dict]) -> str:
    """痕迹里写的位置：「在 X 之后」。"""
    if after in BUILTIN_LABELS:
        return BUILTIN_LABELS[after]
    return next((r["label"] for r in rows if f"c{r['id']}" == after), after)


def create_col(cu: CurrentUser, body: dict) -> dict:
    """新增一列，插在 after_key 之后：原来紧跟在 after_key 后面的新增列改为跟在新列后面。"""
    label = _label(body.get("label"))
    after = util.trim(body.get("after_key") if isinstance(body.get("after_key"), str) else None)
    with write_lock(), db.tx():
        before = all_cols()
        rows = [r for r in before.values() if r["deleted_at"] is None]
        if len(rows) >= MAX_COLS:
            raise biz(ErrorCode.REPORT_REGISTER_COL_TOO_MANY, max=MAX_COLS)
        _check_label(label, rows, None)
        _check_after(after, rows, None)
        new_id = db.insert(
            "INSERT INTO rpt_register_col(label, after_key, ver, created_by, created_name, created_at) "
            "VALUES (%s, %s, 1, %s, %s, %s)",
            label,
            after,
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
        )
        db.exec(
            "UPDATE rpt_register_col SET after_key = %s, ver = ver + 1 "
            "WHERE after_key = %s AND id <> %s AND deleted_at IS NULL",
            f"c{new_id}",
            after,
            new_id,
        )
        info = f"新增列「{label}」，插在「{_col_pos(after, rows)}」之后"
        _col_commit(cu, "COL_CREATE", info, before)
        audit.record(cu, audit.entry(audit.REPORT_REGISTER_COL_CREATE).request(f"c{new_id}").info(info))
    return columns()


def update_col(cu: CurrentUser, col_id: int, body: dict) -> dict:
    """改列名、移动位置（插到 after_key 之后）：带读到的 ver。移动时原来跟在本列后面的列接到本列原来的位置上。"""
    label = _label(body.get("label"))
    after = util.trim(body.get("after_key") if isinstance(body.get("after_key"), str) else None)
    ver = body.get("ver")
    key = f"c{col_id}"
    with write_lock(), db.tx():
        before = all_cols()
        rows = [r for r in before.values() if r["deleted_at"] is None]
        old = next((r for r in rows if r["id"] == col_id), None)
        if old is None:
            raise biz(ErrorCode.REPORT_REGISTER_COL_NOT_FOUND)
        if ver is None or str(ver) != str(old["ver"]):
            raise biz(ErrorCode.REPORT_REGISTER_COL_CHANGED)
        _check_label(label, rows, col_id)
        _check_after(after, rows, col_id)
        changed = []
        if label != old["label"]:
            changed.append(f"列名：{old['label']} → {label}")
        if after != old["after_key"]:
            changed.append(f"位置：在「{_col_pos(old['after_key'], rows)}」之后 → 在「{_col_pos(after, rows)}」之后")
            # 先摘下：跟在本列后面的列接到本列原来的前一列；再插入：新位置后面原来的列接到本列后面
            db.exec(
                "UPDATE rpt_register_col SET after_key = %s, ver = ver + 1 WHERE after_key = %s AND deleted_at IS NULL",
                old["after_key"],
                key,
            )
            db.exec(
                "UPDATE rpt_register_col SET after_key = %s, ver = ver + 1 "
                "WHERE after_key = %s AND id <> %s AND deleted_at IS NULL",
                key,
                after,
                col_id,
            )
        if changed:
            db.exec(
                "UPDATE rpt_register_col SET label = %s, after_key = %s, ver = ver + 1, updated_by = %s, "
                "updated_name = %s, updated_at = %s WHERE id = %s",
                label,
                after,
                cu.emp_no,
                util.cut(cu.name or "", 64),
                util.now(),
                col_id,
            )
            info = f"修改列「{old['label']}」：" + "；".join(changed)
            _col_commit(cu, "COL_UPDATE", info, before)
            audit.record(cu, audit.entry(audit.REPORT_REGISTER_COL_UPDATE).request(key).info(info))
    return columns()


def delete_col(cu: CurrentUser, col_id: int) -> dict:
    """删除一列：只标删除（各行在该列的值保留，不显示、不导出），跟在后面的列接上；后退 / 回滚时列和值一起回来。"""
    key = f"c{col_id}"
    with write_lock(), db.tx():
        before = all_cols()
        rows = [r for r in before.values() if r["deleted_at"] is None]
        old = next((r for r in rows if r["id"] == col_id), None)
        if old is None:
            raise biz(ErrorCode.REPORT_REGISTER_COL_NOT_FOUND)
        p = _ext_path(key)
        n = int(
            db.scalar(
                "SELECT COUNT(*) FROM rpt_register WHERE ext IS NOT NULL AND JSON_CONTAINS_PATH(ext, 'one', %s)", p
            )
            or 0
        )
        db.exec(
            "UPDATE rpt_register_col SET after_key = %s, ver = ver + 1 WHERE after_key = %s AND deleted_at IS NULL",
            old["after_key"],
            key,
        )
        db.exec(
            "UPDATE rpt_register_col SET deleted_at = %s, ver = ver + 1, updated_by = %s, updated_name = %s, "
            "updated_at = %s WHERE id = %s",
            util.now(),
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
            col_id,
        )
        info = (
            f"删除列「{old['label']}」（在「{_col_pos(old['after_key'], rows)}」之后），"
            f"{n} 行有值（值保留，可后退 / 回滚恢复）"
        )
        _col_commit(cu, "COL_DELETE", info, before)
        audit.record(cu, audit.entry(audit.REPORT_REGISTER_COL_DELETE).request(key).count(n).info(info))
    return columns()


# ================================================================== 增、改、删


def parse_year(v: object) -> int | None:
    """年度：空为 None；整数（或「2026」「2026年」、日期取其年）须在 YEAR_MIN～YEAR_MAX；其他返回 ValueError。"""
    if v is None or isinstance(v, bool):
        if v is None:
            return None
        raise ValueError(v)
    if isinstance(v, (datetime, date)):
        y = v.year
    elif isinstance(v, (int, float)):
        if not float(v).is_integer():
            raise ValueError(v)
        y = int(v)
    else:
        t = re.sub(r"\s+", "", str(v))
        if not t:
            return None
        t = t.removesuffix("年").removesuffix("年度")
        if not re.fullmatch(r"\d{4}(\.0+)?", t):
            raise ValueError(v)
        y = int(float(t))
    if not YEAR_MIN <= y <= YEAR_MAX:
        raise ValueError(v)
    return y


@dataclass
class Values:
    text: dict[str, str]
    year: int | None
    #: 新增列的非空值：c<id> → 文字（只含现有的列）
    ext: dict[str, str]
    #: 生产组织编码（空为 None）
    factory: str | None = None

    def ext_json(self) -> str | None:
        return json.dumps(self.ext, ensure_ascii=False, sort_keys=True) if self.ext else None


def _titled(order: str, fmt: str = "：{}") -> str:
    """提交说明里带上订单（订单可空，空时不带）。"""
    return fmt.format(order) if order else ""


def _values(body: dict, cols: list[dict]) -> Values:
    """各文字列去首尾空白；超长拒绝；年度可空；新增列只收现有的列（已删除的列忽略）；
    至少有一列有值（不要求订单：导入可以只有部分列，导入的行也要能再改）。"""
    out: dict[str, str] = {}
    for k, (label, n) in FIELDS.items():
        v = util.trim(body.get(k) if isinstance(body.get(k), str) else None)
        if len(v) > n:
            raise biz(ErrorCode.REPORT_REGISTER_TOO_LONG, field=label, max=n)
        out[k] = v
    try:
        year = parse_year(body.get(YEAR_KEY))
    except ValueError:
        raise biz(ErrorCode.REPORT_REGISTER_YEAR, min=YEAR_MIN, max=YEAR_MAX) from None
    factory = util.trim(body.get(FACTORY_KEY) if isinstance(body.get(FACTORY_KEY), str) else None) or None
    if factory is not None and db.scalar("SELECT 1 FROM sn_factory WHERE factory_code = %s", factory) is None:
        raise biz(ErrorCode.REPORT_REGISTER_FACTORY, factory=util.cut(factory, 64))
    raw = body.get("ext") if isinstance(body.get("ext"), dict) else {}
    ext: dict[str, str] = {}
    for c in _custom(cols):
        x = raw.get(c["key"])
        v = util.trim(x if isinstance(x, str) else None)
        if len(v) > EXT_MAX:
            raise biz(ErrorCode.REPORT_REGISTER_TOO_LONG, field=c["label"], max=EXT_MAX)
        if v:
            ext[c["key"]] = v
    if not any(out.values()) and year is None and factory is None and not ext:
        raise biz(ErrorCode.REPORT_REGISTER_EMPTY)
    return Values(out, year, ext, factory)


def _must(row_id: int, lock: bool = False) -> dict:
    r = db.one("SELECT * FROM rpt_register WHERE id = %s" + (" FOR UPDATE" if lock else ""), row_id)
    if r is None:
        raise biz(ErrorCode.REPORT_REGISTER_NOT_FOUND)
    return r


def _pairs(
    text: dict, year: int | None, ext: dict[str, str], cols: list[dict], factory: str | None = None
) -> list[tuple[str, str]]:
    """(列名, 值) 按页面列顺序；生产组织记编码。"""
    out = []
    for c in cols:
        k = c["key"]
        if k == YEAR_KEY:
            v = "" if year is None else str(year)
        elif k == FACTORY_KEY:
            v = factory or ""
        elif k in FIELDS:
            v = text.get(k) or ""
        else:
            v = ext.get(k, "")
        out.append((c["label"], v))
    return out


def _brief(text: dict, year: int | None, ext: dict[str, str], cols: list[dict], factory: str | None = None) -> str:
    """痕迹里记的行内容（不超过 2000 字，由 audit.info 截断）。"""
    return "；".join(f"{label}={v}" for label, v in _pairs(text, year, ext, cols, factory) if v)


INSERT_SQL = (
    f"INSERT INTO rpt_register({', '.join(ROW_DATA)}, ver, created_by, created_name, created_at) "
    f"VALUES ({', '.join(['%s'] * len(ROW_DATA))}, 1, %s, %s, %s)"
)
#: 修改一行（ROW_DATA 的顺序，与 _insert_args 相同）
_UPDATE_SETS = ", ".join(f"{k} = %s" for k in ROW_DATA)


def _insert_args(v: Values) -> tuple:
    return (*(v.text[k] for k in FIELDS), v.year, v.factory, v.ext_json())


def create(cu: CurrentUser, body: dict) -> dict:
    with write_lock(), db.tx():
        cols = layout()
        v = _values(body, cols)
        new_id = db.insert(INSERT_SQL, *_insert_args(v), cu.emp_no, util.cut(cu.name or "", 64), util.now())
        row = _must(new_id)
        record(
            cu,
            "ROW_CREATE",
            f"新增 #{new_id}{_titled(v.text['order_text'])}",
            [("row", new_id, None, row_snap(row))],
            new_id,
        )
        audit.record(
            cu,
            audit.entry(audit.REPORT_REGISTER_CREATE)
            .request(str(new_id))
            .info(_brief(v.text, v.year, v.ext, cols, v.factory)),
        )
    return _json(row)


def _apply_update(cu: CurrentUser, old: dict, v: Values, cols: list[dict]) -> tuple[str, dict, dict] | None:
    """把一行（已加锁读到的 old）改成 v：没变返回 None；变了写库、留操作痕迹，返回 (改动说明, 改前快照, 改后快照)。
    提交记录由调用方记（单行修改一条、批量修改合成一条）。"""
    row_id = old["id"]
    old_ext = _ext(old)
    before = dict(_pairs({k: old[k] for k in FIELDS}, old[YEAR_KEY], old_ext, cols, old[FACTORY_KEY]))
    after = _pairs(v.text, v.year, v.ext, cols, v.factory)
    diff = [(label, before.get(label, ""), x) for label, x in after if before.get(label, "") != x]
    if not diff:
        return None
    # 已删除的列（及其他不在用的键）的值原样保留：后退 / 回滚恢复列时值还在
    active = {c["key"] for c in _custom(cols)}
    v.ext = {**{k: x for k, x in old_ext.items() if k not in active}, **v.ext}
    db.exec(
        f"UPDATE rpt_register SET {_UPDATE_SETS}, ver = ver + 1, updated_by = %s, updated_name = %s, "
        "updated_at = %s WHERE id = %s",
        *_insert_args(v),
        cu.emp_no,
        util.cut(cu.name or "", 64),
        util.now(),
        row_id,
    )
    info = "改了：" + "、".join(d[0] for d in diff) + "。" + "；".join(f"{a}：{b} → {c}" for a, b, c in diff)
    audit.record(cu, audit.entry(audit.REPORT_REGISTER_UPDATE).request(str(row_id)).info(info))
    return info, row_snap(old), row_snap(_must(row_id))


def update(cu: CurrentUser, row_id: int, body: dict) -> dict:
    ver = body.get("ver")
    with write_lock(), db.tx():
        old = _must(row_id, lock=True)
        cols = layout()
        v = _values(body, cols)
        if ver is None or int(ver) != int(old["ver"]):
            raise biz(ErrorCode.REPORT_REGISTER_CHANGED)
        done = _apply_update(cu, old, v, cols)
        if done:
            info, b, a = done
            record(
                cu,
                "ROW_UPDATE",
                f"修改 #{row_id}{_titled(old['order_text'], '（{}）')}：{info}",
                [("row", row_id, b, a)],
                row_id,
            )
    return _json(_must(row_id))


def _delete_one(cu: CurrentUser, old: dict, cols: list[dict]) -> None:
    """删掉一行（已加锁读到的 old）并留操作痕迹（记被删行的内容）；提交记录由调用方记。"""
    db.exec("DELETE FROM rpt_register WHERE id = %s", old["id"])
    audit.record(
        cu,
        audit.entry(audit.REPORT_REGISTER_DELETE)
        .request(str(old["id"]))
        .info(
            _brief({k: old[k] for k in FIELDS}, old[YEAR_KEY], _ext(old), cols, old[FACTORY_KEY])
            + f"；创建 {_who(old['created_by'], old['created_name'])} {util.jv(old['created_at'])}"
        ),
    )


def delete(cu: CurrentUser, row_id: int) -> dict:
    with write_lock(), db.tx():
        old = _must(row_id, lock=True)
        cols = layout()
        _delete_one(cu, old, cols)
        record(
            cu,
            "ROW_DELETE",
            f"删除 #{row_id}{_titled(old['order_text'])}",
            [("row", row_id, row_snap(old), None)],
            row_id,
        )
    return {"id": row_id, "deleted": True}


# ================================================================== 批量（2026-12-15）
# 一次操作合成一条提交，一次「后退」整批撤销；操作痕迹仍逐行记（与逐行新增、修改、删除相同）

#: 一次最多处理的行数
BATCH_MAX = 500


def _ids_text(ids: list[int], n: int = 10) -> str:
    head = "、".join(f"#{i}" for i in ids[:n])
    return head + (f" 等 {len(ids)} 行" if len(ids) > n else "")


def _batch_size(n: int) -> None:
    if n == 0:
        raise biz(ErrorCode.VALIDATION, detail="rows")
    if n > BATCH_MAX:
        raise biz(ErrorCode.REPORT_REGISTER_BATCH_TOO_MANY, max=BATCH_MAX)


def batch_create(cu: CurrentUser, rows: list[dict], source: str | None = None) -> dict:
    """一次新增多行（从 Excel 粘贴、复制选中的行）：每行的校验与单行新增相同，有一行不合法整批不新增。
    按给出的顺序追加（先给的 id 小）。"""
    _batch_size(len(rows))
    what = {"copy": "复制新增", "paste": "粘贴新增"}.get(source or "", "批量新增")
    now = util.now()
    name = util.cut(cu.name or "", 64)
    with write_lock(), db.tx():
        cols = layout()
        vals = []
        for no, body in enumerate(rows, start=1):
            try:
                vals.append(_values(body, cols))
            except BizError as e:
                raise biz(ErrorCode.REPORT_REGISTER_BATCH_ROW, row=no, reason=e.message) from None
        last = int(db.scalar("SELECT COALESCE(MAX(id), 0) FROM rpt_register") or 0)
        db.exec_many(INSERT_SQL, [(*_insert_args(v), cu.emp_no, name, now) for v in vals])
        new = db.all("SELECT * FROM rpt_register WHERE id > %s ORDER BY id", last)
        ids = [r["id"] for r in new]
        record(
            cu,
            "ROW_CREATE",
            f"{what} {len(new)} 行：{_ids_text(ids)}",
            [("row", r["id"], None, row_snap(r)) for r in new],
        )
        for r, v in zip(new, vals, strict=True):
            audit.record(
                cu,
                audit.entry(audit.REPORT_REGISTER_CREATE)
                .request(str(r["id"]))
                .info(f"{what}：" + _brief(v.text, v.year, v.ext, cols, v.factory)),
            )
    keys = _active_keys()
    return {"created": len(new), "items": [_json(r, keys) for r in new]}


def _batch_rows(items: list[dict], check_ver: bool) -> list[dict]:
    """按 id 加锁读出要批量处理的行（按 id 排序、去重）；有一行不存在、或（check_ver）版本对不上，整批拒绝。"""
    want: dict[int, object] = {}
    for x in items:
        try:
            want.setdefault(int(x.get("id")), x.get("ver"))
        except (TypeError, ValueError):
            raise biz(ErrorCode.VALIDATION, detail="id") from None
    _batch_size(len(want))
    ids = sorted(want)
    rows = db.all(
        f"SELECT * FROM rpt_register WHERE id IN ({', '.join(['%s'] * len(ids))}) ORDER BY id FOR UPDATE", *ids
    )
    if len(rows) != len(ids):
        raise biz(ErrorCode.REPORT_REGISTER_NOT_FOUND)
    if check_ver and any(want[r["id"]] is None or str(want[r["id"]]) != str(r["ver"]) for r in rows):
        raise biz(ErrorCode.REPORT_REGISTER_CHANGED)
    return rows


def _body_of(r: dict) -> dict:
    """库里的一行 → 与页面提交的一行相同的内容（新增列只含有值的）。"""
    return {
        **{k: r[k] for k in FIELDS},
        YEAR_KEY: None if r[YEAR_KEY] is None else str(r[YEAR_KEY]),
        FACTORY_KEY: r[FACTORY_KEY],
        "ext": _ext(r),
    }


def batch_update(cu: CurrentUser, items: list[dict], key: str | None, value: str | None) -> dict:
    """把选中的多行的某一列改成同一个值（空 = 清空）：带各行读到的 ver，有一行被别人改过 / 删掉整批拒绝；
    每行的校验与单行修改相同（改完一列都没有值的行拒绝）。值没变的行跳过。"""
    key = util.trim(key)
    with write_lock(), db.tx():
        cols = layout()
        col = next((c for c in cols if c["key"] == key), None)
        if col is None:
            raise biz(ErrorCode.REPORT_REGISTER_COL_NOT_FOUND)
        rows = _batch_rows(items, True)
        changes, ids, infos = [], [], []
        for r in rows:
            body = _body_of(r)
            if col["builtin"]:
                body[key] = value
            else:
                body["ext"] = {**body["ext"], key: value or ""}
            done = _apply_update(cu, r, _values(body, cols), cols)
            if done:
                info, b, a = done
                changes.append(("row", r["id"], b, a))
                ids.append(r["id"])
                infos.append(info)
        if changes:
            shown = util.trim(value) or "（清空）"
            summary = f"批量修改 {len(ids)} 行（{_ids_text(ids)}）：{col['label']} → {shown}"
            record(cu, "ROW_UPDATE", summary, changes, ids[0] if len(ids) == 1 else None)
    keys = _active_keys()
    return {"updated": len(ids), "items": [_json(_must(r["id"]), keys) for r in rows]}


def batch_delete(cu: CurrentUser, items: list[dict]) -> dict:
    """删除选中的多行（与单行删除一样不核对版本）：有一行已不存在整批拒绝；每行的痕迹记被删行的内容。"""
    with write_lock(), db.tx():
        cols = layout()
        rows = _batch_rows(items, False)
        for r in rows:
            _delete_one(cu, r, cols)
        ids = [r["id"] for r in rows]
        record(
            cu,
            "ROW_DELETE",
            f"批量删除 {len(ids)} 行：{_ids_text(ids)}",
            [("row", r["id"], row_snap(r), None) for r in rows],
            ids[0] if len(ids) == 1 else None,
        )
    return {"deleted": len(rows)}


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


def _header(cells: list, custom: dict[str, str] | None = None) -> dict[str, int]:
    """一行里认出的列名（字段 → 列下标，同一字段取最左边的一列）；一列都不认识返回空。
    custom：新增列，规范化的列名（_norm）→ c<id>。"""
    at: dict[str, int] = {}
    custom = custom or {}
    for i, v in enumerate(cells):
        key = _header_key(v)
        if not key:
            continue
        field = _HEADER_ALIASES.get(key) or _HEADER_ALIASES.get(key.upper()) or custom.get(key.casefold())
        if field is None and _NOTE_HEADER.match(key):
            field = "remark"
        if field is not None and field not in at:
            at[field] = i
    return at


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


def _ignored(titles: list, at: dict[str, int]) -> list[str]:
    """表头里不能导入的列名（按文件里的顺序）：与系统列名不同的，以及与左边某列对应同一列的（只取最左边的一列）。
    序号、创建 / 修改人与时间由系统记，不读也不列出（本页导出的文件带这几列）。"""
    own = {_norm(x) for x in _SYSTEM_HEADERS}
    used = set(at.values())
    names = [re.sub(r"\s+", " ", str(v)).strip() for i, v in enumerate(titles) if v is not None and i not in used]
    return [util.cut(x, 40) for x in names if _header_key(x) and _norm(x) not in own]


def _factory_finder() -> Callable[[str], str | None]:
    """导入时认生产组织，返回「文字 → 编码」：编码、名称（名称不重复时）、「名称（编码）」都认，去掉空白、不分大小写。
    先按原样认，认不出再把全角、半角括号视为相同（2026-12-24）；对应几个组织时不认，由用户改填编码。"""

    def brackets(s: str) -> str:
        return _norm(s).replace("（", "(").replace("）", ")")

    names = factory_names()

    def index(key: Callable[[str], str]) -> dict[str, str]:
        by_name: dict[str, list[str]] = {}
        for code, name in names.items():
            by_name.setdefault(key(name), []).append(code)
        out = {k: v[0] for k, v in by_name.items() if len(v) == 1 and k}
        for code, name in names.items():
            for text in (code, f"{name}（{code}）", f"{name}({code})"):
                out[key(text)] = code
        return out

    exact, loose = index(_norm), index(brackets)
    return lambda text: exact.get(_norm(text)) or loose.get(brackets(text))


def _rows_text(rows: list[int], most: int = 10) -> int | str:
    """行号写成「2～78、80」，最多写 most 段；只有一行时就是这个行号。"""
    if len(rows) == 1:
        return rows[0]
    parts: list[list[int]] = []
    for n in rows:
        if parts and n == parts[-1][1] + 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    text = "、".join(str(a) if a == b else f"{a}～{b}" for a, b in parts[:most])
    return text + ("…" if len(parts) > most else "")


def _factory_near(value: str) -> str:
    """不认识的组织名称：系统里同名（括号不分全角、半角）的几个组织，或只差其他全角 / 半角字符的。
    写成「名称（编码）」供用户改。"""

    def key(s: str) -> str:
        return _norm(unicodedata.normalize("NFKC", s))

    names = sorted(factory_names().items())
    return "、".join(factory_text(c, {c: n}) for c, n in names if key(n) == key(value))


def _problems(found: dict[tuple, list[int]]) -> list[BizError]:
    """同一种问题的行合成一条，按最先出现的行排。"""
    out = []
    for (code, items), rows in found.items():
        params = dict(items)
        if code is ErrorCode.REPORT_REGISTER_IMPORT_FACTORY:
            near = _factory_near(params["value"])
            if near:
                code, params["near"] = ErrorCode.REPORT_REGISTER_IMPORT_FACTORY_NEAR, near
            params["value"] = util.cut(params["value"], 40)
        out.append(biz(code, row=_rows_text(rows), **params))
    return out


def read_rows(
    content: bytes, cols: list[dict] | None = None, find_factory: Callable[[str], str | None] | None = None
) -> tuple[list[Values], list[str], list[BizError]]:
    """读第一张表：前 HEADER_SCAN_ROWS 行里认出列名最多的一行是表头（认出一列即可，不要求有「订单」；
    一样多取靠上的），其后逐行读，只读认出的列；认出的列全为空的行跳过。
    返回（各行，不能导入的列名，内容的问题）；有问题时整个文件不能导入。cols：当前的列（layout()），新增列按列名认；
    find_factory：_factory_finder()，生产组织按编码 / 名称认。"""
    custom_cols = _custom(cols or [])
    custom = {_norm(c["label"]): c["key"] for c in custom_cols}
    labels = {c["key"]: c["label"] for c in custom_cols}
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
        it = enumerate(ws.iter_rows(values_only=True), start=1)
        head: list[tuple[int, list]] = []
        for no, values in it:
            head.append((no, list(values or ())))
            if no >= HEADER_SCAN_ROWS:
                break
        best = max(head, key=lambda x: (len(_header(x[1], custom)), -x[0]), default=None)
        at = _header(best[1], custom) if best else {}
        if not at:
            raise biz(ErrorCode.REPORT_REGISTER_HEADER)
        rest = [x for x in head if x[0] > best[0]] if best else []
        width = max(at.values()) + 1
        out: list[Values] = []
        found: dict[tuple, list[int]] = {}

        def bad(no: int, code: ErrorCode, **params: object) -> None:
            nos = found.setdefault((code, tuple(params.items())), [])
            if not nos or nos[-1] != no:
                nos.append(no)

        count = 0
        for no, cells in itertools.chain(rest, ((n, list(v or ())) for n, v in it)):
            cells += [None] * (width - len(cells))
            row = {k: cell_text(cells[i], k in DATE_FIELDS) for k, i in at.items() if k != YEAR_KEY}
            ftext = row.pop(FACTORY_KEY, "")
            if (
                not any(row.values())
                and not ftext
                and (YEAR_KEY not in at or not cell_text(cells[at[YEAR_KEY]], False))
            ):
                continue
            count += 1
            if count > MAX_ROWS:
                raise biz(ErrorCode.IMPORT_TOO_MANY, max=MAX_ROWS, rows=f"{MAX_ROWS}+")
            year_only = not any(row.values()) and not ftext
            factory = None
            if ftext:
                factory = find_factory(ftext) if find_factory else None
                if factory is None:
                    bad(no, ErrorCode.REPORT_REGISTER_IMPORT_FACTORY, value=ftext)
            for k, (label, n) in FIELDS.items():
                if len(row.get(k, "")) > n:
                    bad(no, ErrorCode.REPORT_REGISTER_IMPORT_TOO_LONG, field=label, max=n)
            year = None
            if YEAR_KEY in at:
                raw = cells[at[YEAR_KEY]]
                try:
                    year = parse_year(raw)
                except ValueError:
                    text = util.cut(cell_text(raw, False), 20)
                    bad(no, ErrorCode.REPORT_REGISTER_IMPORT_YEAR, value=text, min=YEAR_MIN, max=YEAR_MAX)
                else:
                    if year_only:
                        bad(no, ErrorCode.REPORT_REGISTER_IMPORT_YEAR_ONLY)
            ext: dict[str, str] = {}
            for k, label in labels.items():
                v = row.pop(k, "")
                if len(v) > EXT_MAX:
                    bad(no, ErrorCode.REPORT_REGISTER_IMPORT_TOO_LONG, field=label, max=EXT_MAX)
                if v:
                    ext[k] = v
            out.append(Values({k: row.get(k, "") for k in FIELDS}, year, ext, factory))
        if not out:
            raise biz(ErrorCode.IMPORT_EMPTY)
        return out, _ignored(best[1], at), _problems(found)
    finally:
        wb.close()


def import_check(content: bytes) -> dict:
    """只检查、不写库：将导入的行数、不能导入的列名（没有就可以直接导入）、内容的问题（有就不能导入，最多列 50 条）。"""
    rows, ignored, problems = read_rows(content, layout(), _factory_finder())
    return {
        "total": len(rows),
        "ignored": ignored,
        "problems": [{"code": e.code, "message": e.message, "params": e.params} for e in problems[:50]],
    }


def import_rows(cu: CurrentUser, content: bytes, file_name: str | None) -> dict:
    """整个文件一个事务：全部导入或一行也不导入。按文件里的顺序追加（先读到的 id 小）。"""
    rows, _, problems = read_rows(content, layout(), _factory_finder())
    if problems:
        raise problems[0]
    now = util.now()
    name = util.cut(cu.name or "", 64)
    fname = util.cut(util.trim(file_name), 200) or "-"
    with write_lock(), db.tx():
        # 写锁内没有别的插入：本次插入的就是 id 大于原最大 id 的行
        last = int(db.scalar("SELECT COALESCE(MAX(id), 0) FROM rpt_register") or 0)
        db.exec_many(INSERT_SQL, [(*_insert_args(r), cu.emp_no, name, now) for r in rows])
        new = db.all("SELECT * FROM rpt_register WHERE id > %s ORDER BY id", last)
        record(cu, "IMPORT", f"导入 {len(new)} 行（文件 {fname}）", [("row", r["id"], None, row_snap(r)) for r in new])
        audit.record(
            cu,
            audit.entry(audit.REPORT_REGISTER_IMPORT).count(len(rows)).info(f"文件 {fname}，导入 {len(rows)} 行"),
        )
    return {"imported": len(rows)}
