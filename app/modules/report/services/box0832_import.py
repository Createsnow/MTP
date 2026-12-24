"""登记管理 · 0832箱号登记的导入（2026-12-24）：按导入模板（xlsx）一次登记多批箱号。

- 只检查列名：与模板列名（订单PI、生产部门、填写时间、箱数、操作人）相同的列导入，顺序不限；列名不同的列不导入，
  检查时列出来，用户确认后才导入。订单PI、生产部门、填写时间、箱数四列必须有，操作人一列可以没有。
- 起止箱号不读文件：按文件里的顺序逐行走页面「生成下一批」的同一段逻辑（box0832._generate：同一套编号规则、
  行锁、操作痕迹），接着本 PI（按客户连续编号时为客户）当前最大箱号排。
- 订单 PI 系统里还没有的自动新建（格式须为 0832-XXXX）；已结单的 PI 不能追加。
- 生产部门、填写时间、箱数的要求同页面登记（生产部门名称里的全角、半角括号视为相同）。
- 操作人按文件登记：「姓名（工号）」拆成姓名、工号，其他写法原样登记；没填的为导入的账户。实际导入的账户记在操作痕迹里。
- 内容有问题时整个文件不导入：一次列出全部问题和行号，由用户改好文件后重新导入。
- 整个文件一个事务，一次最多 1000 行；带幂等键，重复提交（超时重试）返回原来的结果，不重复登记。
- 同一个文件换一次提交（新的幂等键）就再登记一遍：每一行都是新的一批。
"""

from __future__ import annotations

import io
import itertools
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

#: 一次最多导入的行数：每行走一次页面生成（锁 PI、读本 PI 的批次），行多了锁 PI 的时间长，页面上同一 PI 的登记要等
MAX_ROWS = 1000
#: 检查时最多列出几条问题
SHOW_MAX = 50
#: 每一批的幂等键 = 本次导入的幂等键 + 「-」+ 行的序号，须放得进批次表的 idem_key（64）
KEY_MAX = box0832.IDEM_MAX - 1 - len(str(MAX_ROWS))
#: 操作人的工号、姓名最长（批次表 created_by、created_name）
EMP_MAX, NAME_MAX = 32, 64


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
    Column("who", "操作人", False),
)
_NAME = {c.key: c.name for c in COLUMNS}
#: 「姓名（工号）」：导出的写法
_WHO = re.compile(r"(.*?)\s*[（(]([A-Za-z0-9_.-]{1,32})[）)]")
#: 填写时间的文字写法：2026-12-01、2026/12/1、2026.12.1、2026年12月1日，可带时间
_DATE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?(?:[\sT].*)?")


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
    #: 操作人（工号, 姓名）；None 为导入的账户
    by: tuple[str, str] | None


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


def _pis(pis: list[str]) -> dict[str, int]:
    """已有的订单 PI → 状态。"""
    if not pis:
        return {}
    marks = ",".join(["%s"] * len(pis))
    sql = f"SELECT pi_no, status FROM rpt_box_pi WHERE pi_no IN ({marks})"
    return {r["pi_no"]: r["status"] for r in db.all(sql, *pis)}


def _lock(rule: BoxRule, raw: list[tuple[int, dict[str, object]]]) -> None:
    """导入前按编号顺序锁住文件里的已有 PI（按客户连续编号时锁客户的全部 PI），与页面生成、作废、结单互相等待。
    须在事务里最先做：之后读到的都是锁住以后的数据（可重复读的快照从第一次普通读开始）。"""
    if rule.scope == box_rule.SCOPE_CUSTOMER:
        db.all("SELECT pi_no FROM rpt_box_pi WHERE customer_code = %s ORDER BY pi_no FOR UPDATE", box0832.CUSTOMER)
        return
    pis = sorted({pi for _, val in raw if box0832.PI_RE.match(pi := _pi_text(val.get("pi")))})
    if pis:
        marks = ",".join(["%s"] * len(pis))
        db.all(f"SELECT pi_no FROM rpt_box_pi WHERE pi_no IN ({marks}) ORDER BY pi_no FOR UPDATE", *pis)


def plan(rule: BoxRule, raw: list[tuple[int, dict[str, object]]]) -> tuple[list[Row], list[BizError], list[str]]:
    """逐行核对（只读库）。返回（各行，内容的问题（有就整个文件不导入，同一种问题的行合成一条，按最先出现的行排），
    要新建的订单 PI）。"""
    find = _dept_finder()
    found: dict[tuple, list[int]] = {}

    def bad(no: int, code: ErrorCode, **params: object) -> None:
        nos = found.setdefault((code, tuple(params.items())), [])
        if not nos or nos[-1] != no:
            nos.append(no)

    rows: list[Row] = []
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
        try:
            by = _who(text["who"])
        except ValueError:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_WHO, value=util.cut(text["who"], 40), emp=EMP_MAX, name=NAME_MAX)
            continue
        if pi and site is not None and fill is not None and qty is not None:
            rows.append(Row(no, pi, site, fill, qty, by))
    have = _pis(sorted({pi for _, pi in pi_rows}))
    for no, pi in pi_rows:
        if have.get(pi) == box0832.CLOSED:
            bad(no, ErrorCode.REPORT_BOX_IMPORT_CLOSED, pi=pi)
    new = sorted({pi for _, pi in pi_rows if pi not in have})
    problems = [
        biz(code, row=register._rows_text(nos), **dict(params))
        for (code, params), nos in sorted(found.items(), key=lambda x: x[1][0])
    ]
    return rows, problems, new


# ================================================================== 检查、导入


def check(content: bytes) -> dict:
    """只检查、不写库：将登记的批数、箱数，要新建的订单 PI，与模板列名不同、不导入的列，内容的问题（有就不能导入）。"""
    rule = box_rule.rule()
    others, raw = read_sheet(content)
    rows, problems, new = plan(rule, raw)
    return {
        "total": len(raw),
        "boxes": sum(r.qty for r in rows),
        "new_pis": new,
        "ignored": others,
        "problems": [{"code": e.code, "message": e.message, "params": e.params} for e in problems[:SHOW_MAX]],
    }


def import_rows(cu: CurrentUser, content: bytes, file_name: str | None, idem_key: str | None) -> dict:
    """整个文件一个事务：全部登记或一批也不登记。返回 {imported 批数, boxes 箱数, created 新建的 PI, duplicate}；
    同一幂等键重复提交返回原来的批数、箱数（duplicate = True），不重复登记。"""
    key = box0832._idem(idem_key)
    if len(key) > KEY_MAX:
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    rule = box_rule.rule()
    _, raw = read_sheet(content)
    fname = util.cut(util.trim(file_name), 200) or "-"
    for attempt in range(2):
        try:
            return retry_deadlock(lambda: _import(cu, rule, raw, key, fname))
        except BizError as e:
            # 文件里要新建的 PI 刚被别人建了：整个重来一次，按已有的 PI 先锁再排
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
    return {"imported": len(mine), "boxes": sum(mine), "created": [], "duplicate": True}


def _list(xs: list[str], most: int = 20) -> str:
    return "、".join(xs[:most]) + ("…" if len(xs) > most else "")


def _import(cu: CurrentUser, rule: BoxRule, raw: list[tuple[int, dict[str, object]]], key: str, fname: str) -> dict:
    with db.tx():
        # 先锁住涉及的 PI 再核对：检查之后别人刚结单、刚追加的也算在内
        _lock(rule, raw)
        same = _done(key)
        if same is not None:
            return same
        rows, problems, new = plan(rule, raw)
        if problems:
            raise problems[0]
        for pi in new:
            box0832.create_pi(cu, pi)
        for i, r in enumerate(rows, 1):
            who = f"，操作人 {r.by[1]}（{r.by[0]}）" if r.by and r.by[1] else (f"，操作人 {r.by[0]}" if r.by else "")
            note = f"（导入：文件 {fname} 第 {r.no} 行{who}）"
            box0832._generate(cu, rule, r.pi, r.qty, r.site, r.fill, f"{key}-{i}", by=r.by, note=note)
        boxes = sum(r.qty for r in rows)
        pis = sorted({r.pi for r in rows})
        audit.record(
            cu,
            audit.entry(audit.REPORT_BOX_IMPORT)
            .pi(pis[0] if len(pis) == 1 else None)
            .customer(box0832.CUSTOMER)
            .count(boxes)
            .request(key)
            .info(
                f"文件 {fname}，导入 {len(rows)} 批 / {boxes} 箱；订单 PI：{_list(pis)}"
                + (f"；新建 PI：{_list(new)}" if new else "")
            ),
        )
    return {"imported": len(rows), "boxes": boxes, "created": new, "duplicate": False}


def template() -> Iterator[bytes]:
    """空模板：表头为导入的五列（列名同导出）。"""
    return files.xlsx_bytes("0832箱号登记", list(_NAME.values()), [])
