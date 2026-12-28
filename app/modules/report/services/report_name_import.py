"""登记管理 · 报告命名排号的导入（2026-12-24）：把已有的报告名称（xlsx）登记进来。

- 只检查列名：与系统列名相同的列导入数据，顺序不限；列名不同的列不导入，检查时列出来提示。一列都不相同才拒绝。
  序号以本系统为准，文件里的不读、也不提示。
- 工厂位置、产品文件类型、模式类型须是系统里已有的选项：有没有的值时整个文件不导入，列出来由用户先在「选项设置」里
  增加（或改文件）再重新导入。
- 其他内容不拦：名称、流水号按文件原样登记，不核对名称与各列是否一致。没有名称的按填了的列拼；也没有流水号的不自动排：
  检查时列出来，用户确认后（auto=true）才由系统按原有规则接着排（report_name.Counter）。认不出的年月周日、创建时间不登记这一格，检查时按行提示。
- 名称不可重复：库里已有的（含 2026-12-28 之前删除、留在库里的；之后删除的已从库里清除，可再导入）、
  文件里重复的跳过。库里放不下（名称超长）或没有内容可拼名称的行跳过，其余照常导入。
- 流水号与同一计数里别的名称相同（或不是 1～SERIAL_MAX 的整数）时照样登记：唯一键不允许重复，serial_no 存负数占位、
  文件里的流水号存在 parts 里供显示（report_name._serial_of）；占位的不影响计数器与自动排号。
- 创建人、创建时间按文件登记，没填的取导入人、导入时间；实际导入人记在操作痕迹里。组织取导入时选的。
- 整个文件一个事务。导入的流水号记进计数器：之后自动排号接着往下排。
"""

from __future__ import annotations

import io
import itertools
import json
import re
import unicodedata
import zipfile
from collections import Counter as Bag
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from openpyxl import load_workbook

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate, retry_deadlock
from app.modules.report.services import register
from app.modules.report.services import report_name as rn
from app.platform import audit, files

MAX_ROWS = 5000
#: 检查时最多列出几行数据、几条提示
SHOW_MAX = 200
#: 以本系统为准、不读也不提示的列
_OWN = "序号"
CHUNK = 500


@dataclass(frozen=True)
class Column:
    key: str
    name: str
    #: 文件里没有这一列时提示
    main: bool
    aliases: tuple[str, ...] = ()


#: 列名同导出的表头；「流水号」是 2026-12-24 之前导出的列名
COLUMNS = (
    Column("location", "工厂位置", True),
    Column("file_type", "产品文件类型", True),
    Column("mode_type", "模式类型", True),
    Column("extra", "自定义", False),
    Column("year", "年", True),
    Column("month", "月", False),
    Column("week", "周", True),
    Column("day", "日", False),
    Column("serial", "周流水号", True, ("流水号",)),
    Column("name", "电子档测试报告名称", True, ("报告名称",)),
    Column("creator", "创建人", False, ("填写人",)),
    Column("created_at", "创建时间", False, ("填写时间",)),
)
_NAME = {c.key: c.name for c in COLUMNS}
_BY_HEADER = {n: c for c in COLUMNS for n in (c.name, *c.aliases)}
_WHO = re.compile(r"(.*?)\s*[（(]([A-Za-z0-9_.-]{1,32})[）)]")
_TIMES = tuple(d + t for d in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日") for t in ("", " %H:%M", " %H:%M:%S"))
#: 年月周日：范围内的才登记（年另认 2000～2099）
_DATES = {"year": (0, 99), "month": (1, 12), "week": (1, 53), "day": (1, 31)}


@dataclass
class Row:
    no: int
    val: dict[str, str]
    when: object = None
    year: int = 0
    month: int = 0
    week: int = 0
    day: int = 0
    #: 库里的流水号；负数为占位，显示取 shown
    serial: int = 0
    shown: str = ""
    name: str = ""
    created_by: str = ""
    created_name: str = ""
    created_at: datetime | None = None
    #: new 按文件登记 / auto 系统排号 / exists 已有、跳过 / bad 放不下、跳过
    status: str = "new"
    #: 跳过的原因，或没登记的格子
    notes: list[BizError] = field(default_factory=list)

    @property
    def group(self) -> rn.Counter:
        return rn.Counter(self.val["location"], self.year, self.month, self.week, self.day)

    def skip(self, status: str, *notes: BizError) -> None:
        self.status, self.notes = status, list(notes)


# ================================================================== 读文件


def _header(cells: list) -> dict[str, int]:
    """认出的列：键 → 列下标；同一列出现两次时报错。"""
    at: dict[str, int] = {}
    for i, v in enumerate(cells):
        c = _BY_HEADER.get(register._header_key(v))
        if c is None:
            continue
        if c.key in at:
            raise biz(ErrorCode.IMPORT_HEADER_DUPLICATE, column=c.name)
        at[c.key] = i
    return at


def _clean(s: str) -> str:
    """单元格里的换行、制表符换成空格，其他看不见的控制字符去掉（名称要按每行一个复制）。"""
    s = re.sub(r"[\r\n\t]+", " ", s)
    return "".join(c for c in s if not unicodedata.category(c).startswith("C")).strip()


def _known(cells: list) -> int:
    return sum(register._header_key(v) in _BY_HEADER for v in cells)


def read_rows(content: bytes) -> tuple[list[Row], set[str], list[str]]:
    """第一张表：前几行里认出列名最多的一行是表头，其后逐行读，认出的列全空的行跳过。
    返回（各行，认出的列的键，与系统列名不同的列）。"""
    if not content:
        raise biz(ErrorCode.IMPORT_EMPTY)
    if len(content) > register.MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=register.MAX_MB)
    register._check_inflated(content)
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, TypeError):
        raise biz(ErrorCode.IMPORT_FILE_INVALID) from None
    try:
        if not wb.worksheets:
            raise biz(ErrorCode.IMPORT_EMPTY)
        ws = wb.worksheets[0]
        ws.reset_dimensions()
        it = ((n, list(v or ())) for n, v in enumerate(ws.iter_rows(values_only=True), 1))
        head = list(itertools.islice(it, register.HEADER_SCAN_ROWS))
        if not head:
            raise biz(ErrorCode.IMPORT_EMPTY)
        top, titles = max(head, key=lambda x: (_known(x[1]), -x[0]))
        at = _header(titles)
        if not at:
            raise biz(ErrorCode.REPORT_RN_IMPORT_HEADER, columns="、".join(_NAME.values()))
        others = [_clean(str(v)) for i, v in enumerate(titles) if v is not None and i not in at.values()]
        others = [x for x in others if x and x != _OWN]
        out: list[Row] = []
        for no, cells in itertools.chain((x for x in head if x[0] > top), it):
            cells += [None] * (max(at.values()) + 1 - len(cells))
            val = {k: _clean(register.cell_text(cells[at[k]], False)) if k in at else "" for k in _NAME}
            if not any(val.values()):
                continue
            out.append(Row(no, val, cells[at["created_at"]] if "created_at" in at else None))
            if len(out) > MAX_ROWS:
                raise biz(ErrorCode.IMPORT_TOO_MANY, max=MAX_ROWS, rows=f"{MAX_ROWS}+")
        if not out:
            raise biz(ErrorCode.IMPORT_EMPTY)
        return out, set(at), others
    finally:
        wb.close()


# ================================================================== 逐行定名称、流水号


def _tokens(*texts: object) -> Bag:
    """按「-」拆开的各小段；数字去掉前面的 0（05 与 5 视为相同）。"""
    toks = (t.strip() for x in texts if x not in ("", 0) for t in str(x).split("-"))
    return Bag(str(int(t)) if re.fullmatch(r"[0-9]+", t) else t for t in toks)


def _serial_in_name(r: Row) -> str:
    """流水号没填时从名称里认：去掉各列的内容后只剩一个数字就是它；认不出为空。"""
    v = r.val
    year = [f"{r.year % 100:02d}"] if r.year else []
    rest = _tokens(r.name) - _tokens(
        v["location"], v["file_type"], v["mode_type"], v["extra"], *year, r.month, r.week, r.day
    )
    left = list(rest.elements())
    return left[0] if len(left) == 1 and re.fullmatch(r"[0-9]+", left[0]) else ""


def _built_name(r: Row, serial: str | int) -> str:
    """名称没填时按填了的列拼：位置-文件类型-模式-月-日-周-年-自定义-流水号（与页面的默认顺序一致）。"""
    v = r.val
    year = f"{r.year % 100:02d}" if r.year else ""
    cols = [v["location"], v["file_type"], v["mode_type"], r.month, r.day, r.week, year, v["extra"]]
    cols = [str(x) for x in cols if x not in ("", 0)]
    if not cols:
        raise biz(ErrorCode.REPORT_RN_PARTS)
    return "-".join([*cols, str(serial)])


def _when(raw: object, text: str, off: int) -> datetime:
    """创建时间（账户时区）→ UTC。日期单元格、Excel 日期序号、常见写法的文字都认。"""
    t: datetime | None = None
    if isinstance(raw, datetime):
        t = raw
    elif isinstance(raw, (int, float)) and register._SERIAL_MIN <= raw <= register._SERIAL_MAX:
        t = datetime(1899, 12, 30) + timedelta(seconds=round(raw * 86400))
    else:
        for f in _TIMES:
            try:
                t = datetime.strptime(text, f)
                break
            except ValueError:
                continue
    if t is None or not 2000 <= t.year <= 2099:
        raise biz(ErrorCode.REPORT_RN_IMPORT_TIME, value=util.cut(text, 30))
    return t.replace(microsecond=0) - timedelta(minutes=off)


def _number(key: str, text: str) -> int | None:
    """年月周日：允许带字（26年、第51周、W51）；认不出为 None。年返回 4 位。"""
    m = re.fullmatch(r"\D*(\d{1,4})\D*", text)
    n = int(m[1]) if m else -1
    if key == "year" and rn.YEAR_MIN <= n <= rn.YEAR_MAX:
        return n
    lo, hi = _DATES[key]
    return (n + 2000 if key == "year" else n) if lo <= n <= hi else None


def _parse(r: Row, off: int) -> None:
    """一行各列转成库里的值。"""
    v = r.val
    r.status, r.notes, r.name, r.serial, r.created_at = "new", [], v["name"], 0, None
    for k in _DATES:
        n = _number(k, v[k]) if v[k] else 0
        if n is None:
            r.notes.append(biz(ErrorCode.REPORT_RN_IMPORT_VALUE, column=_NAME[k], value=util.cut(v[k], 30)))
        setattr(r, k, n or 0)
    if v["created_at"]:
        try:
            r.created_at = _when(r.when, v["created_at"], off)
        except BizError as e:
            r.notes.append(e)
    m = _WHO.fullmatch(v["creator"])
    who = (m[2], m[1]) if m and m[1] else (v["creator"], "")
    r.created_by, r.created_name = util.cut(who[0], 32) or "", util.cut(who[1], 64) or ""
    r.shown = v["serial"] or (_serial_in_name(r) if r.name else "")
    if not r.name:
        try:
            r.name = _built_name(r, r.shown)
            r.status = "new" if r.shown else "auto"
        except BizError as e:
            r.skip("bad", e)
    if r.status != "bad" and len(r.name) > rn.NAME_MAX:
        r.skip("bad", biz(ErrorCode.REPORT_RN_NAME_LONG, name=util.cut(r.name, 80), max=rn.NAME_MAX))


def _chunks(xs: list, n: int = CHUNK) -> Iterator[list]:
    return (xs[i : i + n] for i in range(0, len(xs), n))


def _taken(names: list[str]) -> set[str]:
    out: set[str] = set()
    for part in _chunks(sorted(set(names))):
        marks = ",".join(["%s"] * len(part))
        out |= set(db.column(f"SELECT report_name FROM rpt_rn_report WHERE report_name IN ({marks})", *part))
    return out


def _unknown(rows: list[Row]) -> list[BizError]:
    """工厂位置、产品文件类型、模式类型里系统没有的值（停用的算有）：同一个值合成一条，按第一次出现的行排。"""
    have = {(o["kind"], o["code"]) for o in rn._options()}
    found: dict[tuple[str, str], list[int]] = {}
    for r in rows:
        for col, kind in rn.PICKS.items():
            if r.val[col] and (kind, r.val[col]) not in have:
                found.setdefault((col, r.val[col]), []).append(r.no)
    return [
        biz(ErrorCode.REPORT_RN_IMPORT_OPTION, row=register._rows_text(nos), column=_NAME[col], value=util.cut(v, 40))
        for (col, v), nos in found.items()
    ]


def _plan(rows: list[Row], off: int) -> None:
    """逐行定下名称、流水号与状态（只读库，不写）。重算时从头来，不受上一次结果影响。"""
    for r in rows:
        _parse(r, off)
    exists = _taken([r.name for r in rows if r.status == "new"])
    seen: dict[str, int] = {}
    for r in rows:
        if r.status != "new":
            continue
        if r.name in exists:
            r.skip("exists", biz(ErrorCode.REPORT_RN_IMPORT_EXISTS))
        elif r.name in seen:
            r.skip("exists", biz(ErrorCode.REPORT_RN_IMPORT_DUP, row=seen[r.name]))
        else:
            seen[r.name] = r.no

    used: dict[rn.Counter, set[int]] = {}
    for g in {r.group for r in rows if r.status in ("new", "auto")}:
        used[g] = set(db.column(f"SELECT serial_no FROM rpt_rn_report WHERE {rn.Counter.WHERE}", *g.args))
    for r in rows:
        if r.status != "new":
            continue
        nos = used[r.group]
        n = int(r.shown) if re.fullmatch(r"[0-9]{1,6}", r.shown) else 0
        # 没有、不是整数、同一计数里已有的：负数占位
        r.serial = n if n >= 1 and n not in nos else min(0, *nos, 0) - 1
        nos.add(r.serial)
    # 系统排号：同一计数里接在库里与文件里最大的号之后；拼出的名称已有的顺延
    top: dict[rn.Counter, int] = {}
    for r in rows:
        if r.status != "auto":
            continue
        n = top.get(r.group)
        if n is None:
            n = max(r.group.last(), *used[r.group], 0)
        while True:
            n += 1
            r.name = _built_name(r, n)
            if r.name not in seen and not db.exists("SELECT 1 FROM rpt_rn_report WHERE report_name = %s", r.name):
                break
        r.shown, r.serial = str(n), n
        top[r.group] = n
        if len(r.name) > rn.NAME_MAX:
            r.skip("bad", biz(ErrorCode.REPORT_RN_NAME_LONG, name=util.cut(r.name, 80), max=rn.NAME_MAX))
        else:
            seen[r.name] = r.no


def _json_row(r: Row, off: int) -> dict:
    """将登记的内容（不是文件里的原文）。"""
    return {
        "row": r.no,
        "name": r.name,
        **{k: r.val[k] for k in ("location", "file_type", "mode_type", "extra", "creator")},
        "year": f"{r.year % 100:02d}" if r.year else "",
        **{k: str(getattr(r, k) or "") for k in ("month", "week", "day")},
        "serial": r.shown,
        "created_at": rn._local(r.created_at, off) if r.created_at else "",
    }


def _count(rows: list[Row], *status: str) -> int:
    return sum(r.status in status for r in rows)


def check(cu: CurrentUser, factory_code: str | None, content: bytes) -> dict:
    """只检查、不写库：能导入与不能导入的列、系统里没有的选项（有就不能导入）、将登记的各行、
    按行的提示（跳过的行与没登记的格子）。"""
    rn._factory(cu, factory_code)
    rn._ensure_defaults()
    off = register.tz_offset(cu)
    rows, columns, others = read_rows(content)
    _plan(rows, off)
    todo = [r for r in rows if r.status in ("new", "auto")]
    notes = [
        {
            "row": r.no,
            "skipped": r.status in ("exists", "bad"),
            "code": e.code,
            "message": e.message,
            "params": e.params,
        }
        for r in rows
        for e in r.notes
    ]
    return {
        "total": len(rows),
        "new": len(todo),
        "auto": _count(rows, "auto"),
        "auto_rows": [{"row": r.no, "name": r.name} for r in rows if r.status == "auto"][:SHOW_MAX],
        "skipped": len(rows) - len(todo),
        "columns": [c.key for c in COLUMNS if c.key in columns],
        "missing": [c.name for c in COLUMNS if c.main and c.key not in columns],
        "ignored": others,
        "problems": [{"code": e.code, "message": e.message, "params": e.params} for e in _unknown(rows)[:SHOW_MAX]],
        "rows": [_json_row(r, off) for r in todo[:SHOW_MAX]],
        "notes": sorted(notes, key=lambda x: not x["skipped"])[:SHOW_MAX],
    }


# ================================================================== 导入


def import_rows(
    cu: CurrentUser,
    factory_code: str | None,
    content: bytes,
    file_name: str | None,
    idem_key: str | None,
    auto: bool = False,
) -> dict:
    """整个文件一个事务；有系统里没有的选项、有要系统排号的行而用户没有确认（auto）时都不导入。同一幂等键重复提交返回原来的行数，不多排号。"""
    fac = rn._factory(cu, factory_code)
    key = rn._idem(idem_key)
    off = register.tz_offset(cu)
    rows, _, _ = read_rows(content)
    fname = util.cut(util.trim(file_name), 200) or "-"
    rn._ensure_defaults()
    for left in range(rn.CREATE_ATTEMPTS - 1, -1, -1):
        try:
            return retry_deadlock(lambda: _import(cu, fac, rows, off, fname, key, auto))
        except Exception as e:
            # 检查之后、写入之前别人刚生成了同一个名称或流水号：整笔已回滚，重新检查一遍
            if not is_duplicate(e) or not left:
                raise
    raise AssertionError("unreachable")


_INSERT = (
    "INSERT INTO rpt_rn_report(report_name, factory_code, factory_name, location, file_type, mode_type, "
    "year_no, month_no, week_no, day_no, serial_no, parts, status, idem_key, created_by, created_name, "
    "created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
)


def _bump(c: rn.Counter, to: int, now: datetime) -> None:
    """计数器至少到 to（没有这一行时建行），并拿到这一行的排他锁（到事务结束），写法同页面生成。"""
    db.exec(
        "INSERT INTO rpt_rn_seq(location, year_no, month_no, week_no, day_no, last_no, updated_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE last_no = GREATEST(last_no, %s), updated_at = %s",
        *c.args,
        to,
        now,
        to,
        now,
    )


def _import(cu: CurrentUser, fac: dict, rows: list[Row], off: int, fname: str, key: str, allow_auto: bool) -> dict:
    with db.tx():
        now = util.now()
        # 先锁住涉及的计数器（按固定顺序），再读库：与同一计数的自动排号互相等待，不会撞号。选项也在锁之后读
        # （2026-12-28，只调顺序）：事务里的读取从第一次读起用同一个快照，锁到之后再读，同组刚删除退回的号能接着用
        for r in rows:
            _parse(r, off)
        for g in sorted({r.group for r in rows if r.status != "bad"}, key=lambda g: g.args):
            _bump(g, 0, now)
        unknown = _unknown(rows)
        if unknown:
            raise unknown[0]
        same = rn._same_batch(key)
        if same:
            return {"imported": len(same), "skipped": len(rows) - len(same), "duplicate": True}
        _plan(rows, off)
        blank = [r.no for r in rows if r.status == "auto"]
        if blank and not allow_auto:
            raise biz(ErrorCode.REPORT_RN_IMPORT_AUTO, row=register._rows_text(blank))
        todo = [r for r in rows if r.status in ("new", "auto")]
        if not todo:
            return {"imported": 0, "skipped": len(rows), "duplicate": False}
        args = []
        for r, k in zip(todo, rn._idem_keys(key, len(todo)), strict=True):
            # 自定义内容、占位行显示的流水号（见 report_name._serial_of）
            more = [{"k": rn.EXTRA, "v": r.val["extra"]}] if r.val["extra"] else []
            more += [{"k": rn.SERIAL, "v": r.shown}] if r.serial < 0 else []
            args.append(
                (r.name, fac["factory_code"], util.cut(fac["factory_name"] or "", 128), r.val["location"])
                + (r.val["file_type"], r.val["mode_type"], r.year, r.month, r.week, r.day, r.serial)
                + (json.dumps(more, ensure_ascii=False) if more else None, rn.VALID, k)
                + (r.created_by or cu.emp_no, r.created_name or ("" if r.created_by else util.cut(cu.name or "", 64)))
                + (r.created_at or now,)
            )
        db.exec_many(_INSERT, args)
        tops: dict[rn.Counter, int] = {}
        for r in todo:
            tops[r.group] = max(tops.get(r.group, 0), r.serial)
        for g, n in tops.items():
            _bump(g, n, now)
        auto = _count(todo, "auto")
        audit.record(
            cu,
            audit.entry(audit.REPORT_RN_IMPORT)
            .factory(fac["factory_code"])
            .range(todo[0].name, todo[-1].name)
            .count(len(todo))
            .request(key)
            .info(
                f"文件 {fname}，导入报告名称 {len(todo)} 个"
                + (f"（其中系统排号 {auto} 个）" if auto else "")
                + (f"，跳过 {len(rows) - len(todo)} 行" if len(rows) > len(todo) else "")
            ),
        )
    return {"imported": len(todo), "skipped": len(rows) - len(todo), "duplicate": False}


def template() -> Iterator[bytes]:
    """空模板：表头同导出（不含序号）。"""
    return files.xlsx_bytes("报告命名排号", [c.name for c in COLUMNS], [])
