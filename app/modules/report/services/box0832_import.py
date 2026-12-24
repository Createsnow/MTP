"""登记管理 · 0832箱号登记的导入（2026-12-24）：按导入模板（xlsx）一次登记多批箱号，起止箱号按文件登记。

- 只检查列名：与模板列名（订单PI、生产部门、填写时间、箱数、起始箱号、结束箱号、操作人）相同的列导入，顺序不限；
  列名不同的列不导入，检查时列出来，用户确认后才导入。操作人一列可以没有，其他列必须有。
- 每一行登记为一批：箱数、起止箱号按文件登记，不由系统计算；批次序号接着本 PI 的有效批次往后排（按文件里的顺序）。
- 须改文件的问题（有就整个文件不导入，一次列出全部问题和行号）：必填没填、订单 PI 格式不对或已结单、
  生产部门系统里没有、填写时间认不出、箱数或起止箱号不是整数、起始大于结束、同一张 PI 有两批从同一个箱号起
  （唯一键 (pi_no, live_start) 不允许）、操作人太长。
- 与编号规则不一致的（页面「生成箱号」的规则：起始 = 编号范围内当前最大箱号 + 1，结束 = 起始 + 箱数 - 1，
  按文件里的顺序逐行往下推）：起始箱号没有接着排、与已有批次或文件里前面的行重复、箱数与起止箱号对不上。
  检查时列出来，用户可改文件，或确认后按文件原样导入。确认带检查结果的摘要（confirm）：导入时在锁内重新核对，
  结果有变化（如这张 PI 刚登记了新的一批）就不导入，请用户按新的结果再确认。
- 订单 PI 系统里还没有的自动新建（格式须为 0832-XXXX）。生产部门、填写时间、箱数的要求同页面登记
  （生产部门名称里的全角、半角括号视为相同）。
- 操作人按文件登记：「姓名（工号）」拆成姓名、工号，其他写法原样登记；没填的为导入的账户。实际导入的账户记在操作痕迹里。
- 整个文件一个事务（先锁住涉及的 PI，与页面生成、作废、结单互相等待），一次最多 MAX_ROWS 行；带幂等键，
  重复提交（超时重试）返回原来的结果，不重复登记。每批记一条操作痕迹（0832箱号导入），另记一条汇总。
"""

from __future__ import annotations

import bisect
import functools
import hashlib
import io
import itertools
import json
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime

from openpyxl import load_workbook

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate, retry_deadlock
from app.modules.report.services import box0832, box_rule, register
from app.modules.report.services.box_rule import BoxRule
from app.platform import audit, files

#: 一次最多导入的行数
MAX_ROWS = 5000
#: 检查时问题、不一致各最多列出几条
SHOW_MAX = 50
#: 每一批的幂等键 = 本次导入的幂等键 + 「-」+ 行的序号，须放得进批次表的 idem_key（64）
KEY_MAX = box0832.IDEM_MAX - 1 - len(str(MAX_ROWS))
#: 操作人的工号、姓名最长（批次表 created_by、created_name）
EMP_MAX, NAME_MAX = 32, 64
#: 起止箱号最大（批次表 start_no、end_no 为 INT）
NO_MAX = 999_999_999


@dataclass(frozen=True)
class Column:
    key: str
    name: str
    required: bool


#: 导入模板的列（列名同导出的表头）
COLUMNS = (
    Column("pi", "订单PI", True),
    Column("site", "生产部门", True),
    Column("fill", "填写时间", True),
    Column("qty", "箱数", True),
    Column("start", "起始箱号", True),
    Column("end", "结束箱号", True),
    Column("who", "操作人", False),
)
_NAME = {c.key: c.name for c in COLUMNS}
#: 「姓名（工号）」：导出的写法
_WHO = re.compile(r"(.*?)\s*[（(]([A-Za-z0-9_.-]{1,32})[）)]")
#: 填写时间的文字写法：2026-12-01、2026/12/1、2026.12.1、2026年12月1日，可带时间
_DATE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?(?:[\sT].*)?")
#: 起止箱号：数字；箱号显示带 PI 前缀时导出为「PI 末四位-序号」（如 2534-0031），也认
_NO = re.compile(r"(?:(\d{4})\s*-\s*)?(\d{1,9})")


def _key(v: object) -> str:
    return register._header_key(v).upper()


_BY_HEADER = {_key(c.name): c for c in COLUMNS}


@dataclass
class Row:
    no: int
    pi: str
    site: str
    fill: date
    qty: int
    start: int
    end: int
    #: 操作人（工号, 姓名）；None 为导入的账户
    by: tuple[str, str] | None
    #: 箱号与编号规则不一致（确认后按文件原样导入）
    odd: bool = False


@dataclass
class Plan:
    rows: list[Row]
    #: 须改文件的问题：有就整个文件不导入
    problems: list[BizError]
    #: 箱号与编号规则不一致：确认后可按文件原样导入
    warnings: list[BizError]
    #: 要新建的订单 PI
    new: list[str]
    #: 不一致的摘要（文件 + 不一致的内容）；没有不一致时为空
    confirm: str


# ================================================================== 读文件


def _header(cells: list) -> dict[str, int]:
    """认出的列：键 → 列下标；同一列出现两次时报错。"""
    at: dict[str, int] = {}
    for i, v in enumerate(cells):
        c = _BY_HEADER.get(_key(v))
        if c is None:
            continue
        if c.key in at:
            raise biz(ErrorCode.IMPORT_HEADER_DUPLICATE, column=c.name)
        at[c.key] = i
    return at


def _known(cells: list) -> int:
    return sum(_key(v) in _BY_HEADER for v in cells)


def read_sheet(content: bytes) -> tuple[list[str], list[tuple[int, dict[str, object]]]]:
    """第一张表：前几行里认出列名最多的一行是表头，其后逐行读认出的列，这几列全空的行跳过。
    返回（与模板列名不同、不导入的列名，各行（行号, 列 → 单元格））。"""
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
        names = "、".join(_NAME.values())
        if not at:
            raise biz(ErrorCode.REPORT_BOX_IMPORT_HEADER, columns=names)
        missing = [c.name for c in COLUMNS if c.required and c.key not in at]
        if missing:
            raise biz(ErrorCode.REPORT_BOX_IMPORT_MISSING, missing="、".join(missing), columns=names)
        used = set(at.values())
        others = [re.sub(r"\s+", " ", str(v)).strip() for i, v in enumerate(titles) if v is not None and i not in used]
        width = max(at.values()) + 1
        out: list[tuple[int, dict[str, object]]] = []
        for no, cells in itertools.chain((x for x in head if x[0] > top), it):
            cells += [None] * (width - len(cells))
            val = {k: cells[i] for k, i in at.items()}
            if not any(register.cell_text(v, False) for v in val.values()):
                continue
            out.append((no, val))
            if len(out) > MAX_ROWS:
                raise biz(ErrorCode.IMPORT_TOO_MANY, max=MAX_ROWS, rows=f"{MAX_ROWS}+")
        if not out:
            raise biz(ErrorCode.IMPORT_EMPTY)
        return [util.cut(x, 40) for x in others if x], out
    finally:
        wb.close()


# ================================================================== 逐行核对


def _brackets(s: str) -> str:
    return s.replace("（", "(").replace("）", ")")


def _dept_finder() -> Callable[[str], str | None]:
    """生产部门：「组织管理 → 生产部门」里的部门名称，与页面登记认的相同。先按原样认，认不出再把全角、半角括号
    视为相同（登记为系统里的名称，同 SN号登记的导入）；对应几个部门时不认。"""
    names = set(db.column("SELECT DISTINCT dept_name FROM sn_prd_mo WHERE dept_code <> '' AND dept_name <> ''"))
    loose: dict[str, list[str]] = {}
    for n in sorted(names):
        loose.setdefault(_brackets(n), []).append(n)

    def find(text: str) -> str | None:
        if text in names:
            return text
        hit = loose.get(_brackets(text), [])
        return hit[0] if len(hit) == 1 else None

    return find


def _date(raw: object) -> date | None:
    """填写时间：日期单元格、Excel 日期序号、常见写法的文字；范围同页面登记。认不出为 None。"""
    if isinstance(raw, datetime):
        d = raw.date()
    elif isinstance(raw, date):
        d = raw
    else:
        m = _DATE.fullmatch(register.cell_text(raw, True))
        if not m:
            return None
        try:
            d = date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    try:
        return box0832._fill_date(d.isoformat())
    except BizError:
        return None


def _box_no(text: str, pi: str) -> int | None:
    """起止箱号：1～NO_MAX 的整数；带 PI 前缀的写法（2534-0031）前缀须为本行 PI 的末四位。认不出为 None。"""
    m = _NO.fullmatch(text)
    if not m or (m[1] and m[1] != pi[-4:]):
        return None
    n = int(m[2])
    return n if 1 <= n <= NO_MAX else None


def _who(text: str) -> tuple[str, str] | None:
    """操作人：「姓名（工号）」拆开，其他写法原样记在工号一栏（页面显示原文）；没填为 None。太长时 ValueError。"""
    if not text:
        return None
    m = _WHO.fullmatch(text)
    emp, name = (m[2], m[1].strip()) if m and m[1].strip() else (text, "")
    if len(emp) > EMP_MAX or len(name) > NAME_MAX:
        raise ValueError(text)
    return emp, name


def _pi_text(v: object) -> str:
    return util.trim(register.cell_text(v, False)).upper()


def _marks(xs: list) -> str:
    return ",".join(["%s"] * len(xs))


def _pis(pis: list[str]) -> dict[str, int]:
    """已有的订单 PI → 状态。"""
    if not pis:
        return {}
    return {
        r["pi_no"]: r["status"]
        for r in db.all(f"SELECT pi_no, status FROM rpt_box_pi WHERE pi_no IN ({_marks(pis)})", *pis)
    }


def _lock(rule: BoxRule, raw: list[tuple[int, dict[str, object]]]) -> None:
    """导入前按编号顺序锁住文件里的已有 PI（按客户连续编号时锁客户的全部 PI），与页面生成、作废、结单互相等待。
    须在事务里最先做：之后读到的都是锁住以后的数据（可重复读的快照从第一次普通读开始）。"""
    if rule.scope == box_rule.SCOPE_CUSTOMER:
        db.all("SELECT pi_no FROM rpt_box_pi WHERE customer_code = %s ORDER BY pi_no FOR UPDATE", box0832.CUSTOMER)
        return
    pis = sorted({pi for _, val in raw if box0832.PI_RE.match(pi := _pi_text(val.get("pi")))})
    if pis:
        db.all(f"SELECT pi_no FROM rpt_box_pi WHERE pi_no IN ({_marks(pis)}) ORDER BY pi_no FOR UPDATE", *pis)


@dataclass
class _Num:
    """文件里 PI、起止箱号都认得出的一行：用来核对编号。"""

    no: int
    pi: str
    start: int
    end: int
    qty: int | None


class _Scope:
    """一个编号范围（按 PI 编号时为一张 PI，按客户连续编号时为客户）：已有的有效批次与文件里前面的行。"""

    def __init__(self, have: list[dict]) -> None:
        self.have = sorted(have, key=lambda r: (r["start_no"], r["end_no"]))
        self.starts = [r["start_no"] for r in self.have]
        #: 前 i 个批次里最大的结束箱号：找重叠时用
        self.reach = list(itertools.accumulate((r["end_no"] for r in self.have), max))
        self.top = self.reach[-1] if self.reach else 0
        self.rows: list[_Num] = []

    def hit(self, start: int, end: int) -> dict | None:
        """与 [start, end] 重叠的已有批次（取起始箱号最大的一个）；没有为 None。"""
        i = bisect.bisect_right(self.starts, end) - 1
        while i >= 0 and self.reach[i] >= start:
            if self.have[i]["end_no"] >= start:
                return self.have[i]
            i -= 1
        return None

    def hit_row(self, start: int, end: int) -> _Num | None:
        """与 [start, end] 重叠的文件里前面的行（取最先的一行）；没有为 None。"""
        return next((x for x in self.rows if x.start <= end and x.end >= start), None)


def _numbering(rule: BoxRule, nums: list[_Num], bad: Callable[..., None], odd: Callable[..., None]) -> None:
    """按页面「生成箱号」的规则逐行往下推，核对文件里的起止箱号（只读库）：同一张 PI 的起始箱号与有效批次或前面的行
    相同为须改的问题（bad）；与已有批次或前面的行重复、没有接着排、箱数与起止箱号对不上为不一致（odd）。"""
    customer = rule.scope == box_rule.SCOPE_CUSTOMER
    pis = sorted({x.pi for x in nums})
    cols = "b.pi_no, b.batch_no, b.start_no, b.end_no FROM rpt_box_batch b"
    if customer:
        have = db.all(
            f"SELECT {cols} JOIN rpt_box_pi p ON p.pi_no = b.pi_no WHERE p.customer_code = %s AND b.status = %s",
            box0832.CUSTOMER,
            box0832.VALID,
        )
    elif pis:
        have = db.all(f"SELECT {cols} WHERE b.status = %s AND b.pi_no IN ({_marks(pis)})", box0832.VALID, *pis)
    else:
        have = []

    def scope_of(pi: str) -> str:
        return box0832.CUSTOMER if customer else pi

    grouped: dict[str, list[dict]] = {}
    for r in have:
        grouped.setdefault(scope_of(r["pi_no"]), []).append(r)
    scopes = {k: _Scope(v) for k, v in grouped.items()}
    have_start = {(r["pi_no"], r["start_no"]): r for r in have}
    row_start: dict[tuple[str, int], int] = {}
    for x in nums:
        sc = scopes.setdefault(scope_of(x.pi), _Scope([]))
        label = functools.partial(rule.label_of, x.pi)
        rng = rule.range_label(x.pi, x.start, x.end)
        if (same := have_start.get((x.pi, x.start))) is not None:
            bad(
                x.no,
                ErrorCode.REPORT_BOX_IMPORT_SAME_START,
                start=label(x.start),
                pi=x.pi,
                batch=f"{same['batch_no']:02d}",
            )
        elif (other := row_start.get((x.pi, x.start))) is not None:
            bad(x.no, ErrorCode.REPORT_BOX_IMPORT_SAME_START_ROW, start=label(x.start), other=other)
        elif (hit := sc.hit(x.start, x.end)) is not None:
            odd(
                x.no,
                ErrorCode.REPORT_BOX_IMPORT_OVERLAP,
                range=rng,
                pi=hit["pi_no"],
                batch=f"{hit['batch_no']:02d}",
                other=rule.range_label(hit["pi_no"], hit["start_no"], hit["end_no"]),
            )
        elif (y := sc.hit_row(x.start, x.end)) is not None:
            odd(
                x.no,
                ErrorCode.REPORT_BOX_IMPORT_OVERLAP_ROW,
                range=rng,
                other=y.no,
                other_range=rule.range_label(y.pi, y.start, y.end),
            )
        elif x.start != (expected := rule.next_start(sc.top)):
            odd(x.no, ErrorCode.REPORT_BOX_IMPORT_GAP, start=label(x.start), expected=label(expected))
        if x.qty is not None and x.qty != x.end - x.start + 1:
            odd(x.no, ErrorCode.REPORT_BOX_IMPORT_COUNT, qty=x.qty, range=rng, n=x.end - x.start + 1)
        row_start.setdefault((x.pi, x.start), x.no)
        sc.rows.append(x)
        sc.top = max(sc.top, x.end)


def _merged(found: dict[tuple, list[int]]) -> list[BizError]:
    """同一种问题（错误码、参数都相同）的行合成一条，按最先出现的行排。"""
    return [
        biz(code, row=register._rows_text(nos), **dict(params))
        for (code, params), nos in sorted(found.items(), key=lambda x: x[1][0])
    ]


def _digest(content: bytes, warnings: list[BizError]) -> str:
    h = hashlib.sha256(content)
    for e in warnings:
        h.update(json.dumps([e.code, e.params], ensure_ascii=False, sort_keys=True, default=str).encode())
    return h.hexdigest()[:16]


def plan(rule: BoxRule, raw: list[tuple[int, dict[str, object]]], content: bytes) -> Plan:
    """逐行核对（只读库）：各行、须改的问题、箱号的不一致、要新建的订单 PI。"""
    find = _dept_finder()
    bad_found: dict[tuple, list[int]] = {}
    odd_found: dict[tuple, list[int]] = {}
    odd_rows: set[int] = set()

    def note(found: dict[tuple, list[int]], no: int, code: ErrorCode, **params: object) -> None:
        nos = found.setdefault((code, tuple(params.items())), [])
        if not nos or nos[-1] != no:
            nos.append(no)

    def bad(no: int, code: ErrorCode, **params: object) -> None:
        note(bad_found, no, code, **params)

    def odd(no: int, code: ErrorCode, **params: object) -> None:
        note(odd_found, no, code, **params)
        odd_rows.add(no)

    rows: list[Row] = []
    nums: list[_Num] = []
    pi_rows: list[tuple[int, str]] = []
    for no, val in raw:
        text = {k: util.trim(register.cell_text(val.get(k), k == "fill")) for k in _NAME}
        for c in COLUMNS:
            if c.required and not text[c.key]:
                bad(no, ErrorCode.REPORT_BOX_IMPORT_BLANK, column=c.name)
        pi = _pi_text(val.get("pi"))
        if pi and not box0832.PI_RE.match(pi):
            bad(no, ErrorCode.REPORT_BOX_IMPORT_PI, value=util.cut(text["pi"], 40), customer=box0832.CUSTOMER)
            pi = ""
        if pi:
            pi_rows.append((no, pi))
        site = find(text["site"]) if text["site"] else None
        if text["site"] and site is None:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_SITE, value=util.cut(text["site"], 40))
        elif site is not None and len(site) > box0832.SITE_MAX:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_DEPT_LONG, value=util.cut(site, 40), max=box0832.SITE_MAX)
            site = None
        fill = _date(val.get("fill")) if text["fill"] else None
        if text["fill"] and fill is None:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_DATE, value=util.cut(text["fill"], 30))
        qty = rule.qty_ok(text["qty"]) if text["qty"] else None
        if text["qty"] and qty is None:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_QTY, value=util.cut(text["qty"], 20), max=rule.qty_max)
        ends: dict[str, int | None] = {}
        for k in ("start", "end"):
            ends[k] = _box_no(text[k], pi) if text[k] else None
            if text[k] and ends[k] is None:
                bad(no, ErrorCode.REPORT_BOX_IMPORT_NO, column=_NAME[k], value=util.cut(text[k], 20), max=NO_MAX)
        start, end = ends["start"], ends["end"]
        if start is not None and end is not None and start > end:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_ORDER, start=util.cut(text["start"], 20), end=util.cut(text["end"], 20))
            start = end = None
        try:
            by, who_ok = _who(text["who"]), True
        except ValueError:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_WHO, value=util.cut(text["who"], 40), emp=EMP_MAX, name=NAME_MAX)
            by, who_ok = None, False
        if pi and start is not None and end is not None:
            nums.append(_Num(no, pi, start, end, qty))
            if site is not None and fill is not None and qty is not None and who_ok:
                rows.append(Row(no, pi, site, fill, qty, start, end, by))
    have = _pis(sorted({pi for _, pi in pi_rows}))
    for no, pi in pi_rows:
        if have.get(pi) == box0832.CLOSED:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_CLOSED, pi=pi)
    _numbering(rule, nums, bad, odd)
    for r in rows:
        r.odd = r.no in odd_rows
    warnings = _merged(odd_found)
    return Plan(
        rows=rows,
        problems=_merged(bad_found),
        warnings=warnings,
        new=sorted({pi for _, pi in pi_rows if pi not in have}),
        confirm=_digest(content, warnings) if warnings else "",
    )


# ================================================================== 检查、导入


def _json(errs: list[BizError]) -> list[dict]:
    return [{"code": e.code, "message": e.message, "params": e.params} for e in errs[:SHOW_MAX]]


def check(content: bytes) -> dict:
    """只检查、不写库：将登记的批数、箱数，要新建的订单 PI，与模板列名不同、不导入的列，须改的问题（有就不能导入），
    箱号与编号规则不一致的地方（各最多列 SHOW_MAX 条）和确认用的摘要 confirm（没有不一致时为空）。"""
    rule = box_rule.rule()
    others, raw = read_sheet(content)
    p = plan(rule, raw, content)
    return {
        "total": len(raw),
        "boxes": sum(r.qty for r in p.rows),
        "new_pis": p.new,
        "ignored": others,
        "problems": _json(p.problems),
        "problem_count": len(p.problems),
        "warnings": _json(p.warnings),
        "warning_count": len(p.warnings),
        "confirm": p.confirm,
    }


def import_rows(
    cu: CurrentUser, content: bytes, file_name: str | None, idem_key: str | None, confirm: str | None = None
) -> dict:
    """整个文件一个事务：全部登记或一批也不登记。箱号有不一致时须带检查给的 confirm（按文件原样导入）。
    返回 {imported 批数, boxes 箱数, created 新建的 PI, as_is 按原样导入的批数, duplicate}；
    同一幂等键重复提交返回原来的批数、箱数（duplicate = True），不重复登记。"""
    key = box0832._idem(idem_key)
    if len(key) > KEY_MAX:
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    agreed = util.trim(confirm)
    rule = box_rule.rule()
    _, raw = read_sheet(content)
    fname = util.cut(util.trim(file_name), 200) or "-"
    for attempt in range(2):
        try:
            return retry_deadlock(lambda: _import(cu, rule, raw, content, key, fname, agreed))
        except BizError as e:
            # 文件里要新建的 PI 刚被别人建了：整个重来一次，按已有的 PI 先锁再核对
            if e.code != ErrorCode.REPORT_BOX_PI_EXISTS.name or attempt:
                raise
        except Exception as e:
            # 同一个文件同时提交了两次：后一个在唯一键上撞了，返回先到的那次的结果
            if is_duplicate(e) and (same := _done(key)) is not None:
                return same
            raise
    raise AssertionError("unreachable")


def _done(key: str) -> dict | None:
    """这个幂等键已经导入过：原来的批数、箱数（批次的幂等键为「key-序号」，作废了的也算）。"""
    like = key.replace("_", "!_") + "-%"
    rows = db.all("SELECT idem_key, qty FROM rpt_box_batch WHERE idem_key LIKE %s ESCAPE '!'", like)
    mine = [r["qty"] for r in rows if r["idem_key"][len(key) + 1 :].isdigit()]
    if not mine:
        return None
    return {"imported": len(mine), "boxes": sum(mine), "created": [], "as_is": 0, "duplicate": True}


def _list(xs: list[str], most: int = 20) -> str:
    return "、".join(xs[:most]) + ("…" if len(xs) > most else "")


def _batch_nos(pis: list[str]) -> dict[str, int]:
    """各 PI 有效批次的最大批次序号（导入的批次接着往后排）。"""
    if not pis:
        return {}
    sql = f"SELECT pi_no, MAX(batch_no) AS n FROM rpt_box_batch WHERE status = %s AND pi_no IN ({_marks(pis)})"
    got = {r["pi_no"]: int(r["n"]) for r in db.all(sql + " GROUP BY pi_no", box0832.VALID, *pis)}
    return {pi: got.get(pi, 0) for pi in pis}


def _insert(cu: CurrentUser, rule: BoxRule, r: Row, no: int, key: str, fname: str) -> None:
    """登记一批（起止箱号、箱数按文件），记一条操作痕迹。"""
    emp, name = r.by if r.by is not None else (cu.emp_no, util.cut(cu.name or "", NAME_MAX))
    db.exec(
        "INSERT INTO rpt_box_batch(pi_no, batch_no, site_code, fill_date, qty, start_no, end_no, status, "
        "live_batch, live_start, idem_key, created_by, created_name, created_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        r.pi,
        no,
        r.site,
        r.fill,
        r.qty,
        r.start,
        r.end,
        box0832.VALID,
        no,
        r.start,
        key,
        emp,
        name,
        util.now(),
    )
    who = f"，操作人 {r.by[1]}（{r.by[0]}）" if r.by and r.by[1] else (f"，操作人 {r.by[0]}" if r.by else "")
    as_is = "；箱号与编号规则不一致，按文件原样导入" if r.odd else ""
    audit.record(
        cu,
        audit.entry(audit.REPORT_BOX_IMPORT)
        .pi(r.pi)
        .customer(box0832.CUSTOMER)
        .range(rule.label_of(r.pi, r.start), rule.label_of(r.pi, r.end))
        .count(r.qty)
        .batch(str(no))
        .request(key)
        .info(
            f"{r.pi} 第 {no:02d} 批 {box0832.site_name(r.site)} {r.fill.isoformat()} {r.qty} 箱 "
            f"{rule.range_label(r.pi, r.start, r.end)}（导入：文件 {fname} 第 {r.no} 行{who}{as_is}）"
        ),
    )


def _import(
    cu: CurrentUser,
    rule: BoxRule,
    raw: list[tuple[int, dict[str, object]]],
    content: bytes,
    key: str,
    fname: str,
    agreed: str,
) -> dict:
    with db.tx():
        # 先锁住涉及的 PI 再核对：检查之后别人刚结单、刚登记的也算在内
        _lock(rule, raw)
        same = _done(key)
        if same is not None:
            return same
        p = plan(rule, raw, content)
        if p.problems:
            raise p.problems[0]
        if p.warnings and p.confirm != agreed:
            if agreed:
                raise biz(ErrorCode.REPORT_BOX_IMPORT_CHANGED)
            raise biz(ErrorCode.REPORT_BOX_IMPORT_CONFIRM, n=len(p.warnings))
        for pi in p.new:
            box0832.create_pi(cu, pi)
        pis = sorted({r.pi for r in p.rows})
        nos = _batch_nos(pis)
        for i, r in enumerate(p.rows, 1):
            nos[r.pi] += 1
            _insert(cu, rule, r, nos[r.pi], f"{key}-{i}", fname)
        for pi in pis:
            box0832._touch(cu, pi, box0832._batches(pi, box0832.VALID))
        boxes = sum(r.qty for r in p.rows)
        as_is = sum(r.odd for r in p.rows)
        audit.record(
            cu,
            audit.entry(audit.REPORT_BOX_IMPORT)
            .pi(pis[0] if len(pis) == 1 else None)
            .customer(box0832.CUSTOMER)
            .count(boxes)
            .request(key)
            .info(
                f"文件 {fname}，导入 {len(p.rows)} 批 / {boxes} 箱；订单 PI：{_list(pis)}"
                + (f"；新建 PI：{_list(p.new)}" if p.new else "")
                + (f"；其中 {as_is} 批的箱号与编号规则不一致，按文件原样导入" if as_is else "")
            ),
        )
    return {"imported": len(p.rows), "boxes": boxes, "created": p.new, "as_is": as_is, "duplicate": False}


def template() -> Iterator[bytes]:
    """空模板：表头为导入的七列（列名同导出）。"""
    return files.xlsx_bytes("0832箱号登记", list(_NAME.values()), [])
