"""登记管理 · 报告命名排号（2026-12-18，按需求表「数据报告命名排号」）：给电子档测试报告排名称。

- 名称 = 工厂位置-产品文件类型-模式类型-周-年-周流水号，如 AD-ENT-SM-51-26-1：
  工厂位置（AD / 81 / 82 …）、产品文件类型（默认 ENT）、模式类型（SM / MM …）可下拉选、也可直接输入
  （2026-12-18：输入的新值自动加进下拉；停用的不能用；产品文件类型原固定 ENT，改为同样可选可填；
  2026-12-21：可填任意字符，原样保留、区分大小写，1～CODE_MAX 个字符、不能有换行等控制字符，名称不超过 NAME_MAX）；
  周、年默认取「组织」时区的当天（ISO 周，年取 ISO 周所属年的后 2 位），
  可手动改（2026-12-18：年 YEAR_MIN～YEAR_MAX，周 1～该年的 ISO 周数 52 / 53），改了的在操作痕迹里注明；
  周流水号按「工厂位置 + 年 + 周」各自从 1 起、系统自增，每周从 1 开始（与模式类型、组织无关）。
- 名称的组成（2026-12-23）：工厂位置、产品文件类型、模式类型、年、月、周、日各段可不写进名称，另可加最多 EXTRA_MAX 段
  自定义文字；各段（含流水号）的顺序由页面排（请求的 parts）。不传 parts 时为上面的固定格式。
  没有的段存空串 / 0；流水号按名称里有的「位置、年、月、周、日」计数（有日则每天从 1 起，都没有则一直累计），
  所以同一格式下不会重名。年：名称里只有周、没有月日时取 ISO 周所属的年，否则取日历年。
- 名称不可重复：流水号在计数器行锁内自增（rpt_rn_seq 行锁，同一计数串行、不同计数互不阻塞）；不同格式拼出的名称
  可能相同（如「26 周」与「26 年」），撞上已有名称时整批往后顺延；唯一键 (report_name)、
  (location, year_no, month_no, week_no, day_no, serial_no) 是最后一道闸。
- 流水号可手动填（2026-12-23）：serial 段带 v 时从这个号起连续排，同一计数里已有的（含 2026-12-28 之前删除、
  留在库里的）不能再用、不自动顺延；计数器取「原来的」与「填的最后一个」中大的：填大了之后接着往下排，
  补漏号不影响后面的自动号。
- 批量生成（2026-12-18）：一次 1～QTY_MAX 个，同一位置同一周连续排号（计数器一次加 n，一个事务）。
- 幂等：页面每次提交带 idem_key，重复提交（连点、网络重试）返回原来那一批，不会多排号。
  一批里第 1 条的幂等键就是 idem_key，第 i 条（i ≥ 2）为 idem_key#i（库里每行的幂等键唯一）。
- 删除（可批量，2026-12-18 由「作废」改为「删除」）：页面、查询、导出都不再显示。2026-12-28 起删多少退回多少：
  记录从库里清除（操作痕迹留名称、删除人、时间），这一组（同一计数，即名称里的位置、年、月、周、日都相同）的
  计数器退回到组里剩下的最大流水号，下次接着从退回的号排；删中间的，后面的号还在用，计数器不变，空出的号可手动填；
  删光归零，下次从 1 开始。之前删除、留在库里的记录（status = 0，删除人 / 时间在 voided_*）在所在组再有删除时
  一并清除。修改把记录改出原来的位置时，原来那一组同样退回。见 _settle。
- 修改（2026-12-28）：排错了直接改这一条，按各段重新组成名称，周流水号默认保留原来的；规则同生成。
  见下面「修改」一节。
- 组织：登录账户的授权组织（系统管理员为全部已启用组织）；只绑一个组织时页面自动带出。
  创建人 / 创建时间取登录态与服务器时间（需求表的「填写人-厂区」列不要，2026-12-18 确认）。
- 下拉选项（rpt_rn_option，kind = location / file / mode）：所有页面账户都可新增、停用 / 启用（只增不删）；
  产品文件类型的默认 ENT 不在 V1 的默认数据里，首次用到时自动补上（不改 V1）；
  停用的不能再新增，已登记的照常显示、筛选。
- 所有页面账户都可查看全部记录（不按授权组织过滤，可按组织筛选）。每次写都留操作痕迹（sn_audit，与写入同一事务）。
  与号池、MES 接口无关：不读写 SN 的表。
"""

from __future__ import annotations

import json
import random
import re
import time
import unicodedata
from calendar import monthrange
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate, retry_deadlock
from app.platform import audit, files

#: 产品文件类型的默认值（需求表原为固定 ENT）
FILE_TYPE = "ENT"
LOCATION, FILE, MODE = "location", "file", "mode"
KINDS = {LOCATION: "工厂位置", FILE: "产品文件类型", MODE: "模式类型"}
#: 选项值（2026-12-21：可填任意字符，原样保留、不转大写）：1～16 个字符（V1 里这几列宽 16），
#: 不能有换行、制表符等控制字符（批量生成时按每行一个复制）；首尾空格去掉
CODE_MAX = 16
#: 报告名称最长（V1 里 report_name 列宽 64）
NAME_MAX = 64
#: 页面传来的幂等键最长 56 位（批次里后面几条要加「#i」，库里列宽 64）
IDEM_MAX = 56
#: 一次最多生成几个名称；一次最多删除几条
QTY_MAX = 50
DELETE_MAX = 500
#: 手动改的年（4 位；名称里取后 2 位，只能在同一个百年里）
YEAR_MIN, YEAR_MAX = 2000, 2099
#: 自定义段：最多几段、每段最多几个字符（字符规则同选项值）
EXTRA_MAX, EXTRA_LEN = 5, 32
#: 名称的各段（请求 parts 里的 k）；extra 可有多段，其余最多一段，serial 必有一段
YEAR, MONTH, WEEK, DAY = "year", "month", "week", "day"
EXTRA, SERIAL = "extra", "serial"
#: 下拉选项的段 → 选项的 kind
PICKS = {"location": LOCATION, "file_type": FILE, "mode_type": MODE}
DATES = {YEAR: "年", MONTH: "月", WEEK: "周", DAY: "日"}
#: 不传 parts 时的固定格式
DEFAULT_PARTS = ("location", "file_type", "mode_type", WEEK, YEAR, SERIAL)
#: 撞上别人刚生成的同名时重排几次
CREATE_ATTEMPTS = 10
#: 手动填的流水号最大值
SERIAL_MAX = 999999
#: status：1 有效 / 0 已删除（列名沿用 V1 的 voided_*；2026-12-28 起删除即从库里清除，0 只剩之前删除的）
VALID, DELETED = 1, 0

#: 导出列：与页面列表同一顺序（2026-12-21 确认；页面不显示组织列，导出也不含）
EXPORT_HEADERS = [
    "序号",
    "工厂位置",
    "产品文件类型",
    "模式类型",
    "自定义",
    "年",
    "月",
    "周",
    "日",
    "周流水号",
    "电子档测试报告名称",
    "创建人",
    "创建时间",
]


@dataclass(frozen=True)
class Part:
    """名称的一段：k 见 PICKS、DATES、EXTRA、SERIAL；v 为写进名称的内容（年为 4 位）。
    年月周日的 v 为 None 时取组织时区的当天；流水号的 v 为手动填的起始号，None 为自动。"""

    k: str
    v: str | int | None = None


def build_name(parts: list[Part], serial: int) -> str:
    """报告名称：各段按顺序用「-」连接（年取后 2 位；月、周、日、流水号不补零，与需求表的公式一致）。"""

    def text(p: Part) -> str:
        if p.k == SERIAL:
            return str(serial)
        return f"{int(p.v or 0) % 100:02d}" if p.k == YEAR else str(p.v)

    return "-".join(text(p) for p in parts)


def week_of(tz_offset_min: int, t: datetime | None = None) -> tuple[int, int]:
    """组织时区的当天所在的 ISO 周：(年, 周)。跨年那几天按 ISO 规则归到所属的年（如 2027-01-01 属 2026 年第 53 周）。"""
    d = ((t or util.now()) + timedelta(minutes=tz_offset_min)).date()
    y, w, _ = d.isocalendar()
    return y, w


def weeks_in(year: int) -> int:
    """这一年有几个 ISO 周（52 或 53）：12-28 一定在最后一周。"""
    return date(year, 12, 28).isocalendar()[1]


def _year_week(body: dict) -> tuple[int, int] | None:
    """页面手动指定的年、周（年 2 位或 4 位）；都没传时返回 None（取组织时区的当周）。"""
    yr, wk = body.get("year"), body.get("week")
    if yr in (None, "") and wk in (None, ""):
        return None
    try:
        y, w = int(str(yr).strip()), int(str(wk).strip())
    except (TypeError, ValueError):
        raise biz(ErrorCode.REPORT_RN_YEAR, min=YEAR_MIN % 100, max=YEAR_MAX % 100) from None
    y = y + 2000 if 0 <= y < 100 else y
    if not YEAR_MIN <= y <= YEAR_MAX:
        raise biz(ErrorCode.REPORT_RN_YEAR, min=YEAR_MIN % 100, max=YEAR_MAX % 100)
    if not 1 <= w <= weeks_in(y):
        raise biz(ErrorCode.REPORT_RN_WEEK, year=y, max=weeks_in(y))
    return y, w


def _text(raw: object, limit: int) -> str | None:
    """去掉首尾空格后原样保留（可填任意字符、区分大小写）；1～limit 个字符，不能有换行、制表符等控制字符。
    不合格返回 None。"""
    s = util.trim(None if raw is None else str(raw))
    if not s or len(s) > limit or any(unicodedata.category(c).startswith("C") for c in s):
        return None
    return s


def _code(raw: object) -> str:
    """选项值：1～CODE_MAX 个字符，规则见 _text。"""
    code = _text(raw, CODE_MAX)
    if code is None:
        raise biz(ErrorCode.REPORT_RN_OPTION_CODE, max=CODE_MAX)
    return code


def _parts(body: dict) -> list[Part]:
    """请求里的名称各段（按顺序）。不传 parts 时按固定格式取 location、file_type、mode_type、year、week。"""
    raw = body.get("parts")
    if raw is None:
        y, w = _year_week(body) or (None, None)
        given = {**body, YEAR: y, WEEK: w, "file_type": util.trim(body.get("file_type")) or FILE_TYPE}
        return [Part(k, None if k == SERIAL else given.get(k)) for k in DEFAULT_PARTS]
    ks = [p.get("k") for p in raw]
    if any(k not in (*PICKS, *DATES, EXTRA, SERIAL) for k in ks) or ks.count(SERIAL) != 1:
        raise biz(ErrorCode.VALIDATION, detail="parts")
    if any(ks.count(k) > 1 for k in (*PICKS, *DATES)):
        raise biz(ErrorCode.VALIDATION, detail="parts")
    if len(ks) == 1:
        raise biz(ErrorCode.REPORT_RN_PARTS)
    if ks.count(EXTRA) > EXTRA_MAX:
        raise biz(ErrorCode.REPORT_RN_EXTRA, count=EXTRA_MAX, max=EXTRA_LEN)
    out = []
    for p in raw:
        k, v = p["k"], p.get("v")
        if k == EXTRA:
            v = _text(v, EXTRA_LEN)
            if v is None:
                raise biz(ErrorCode.REPORT_RN_EXTRA, count=EXTRA_MAX, max=EXTRA_LEN)
        elif k == SERIAL:
            v = _serial(v)
        out.append(Part(k, v))
    return out


def _serial(raw: object) -> int | None:
    """手动填的流水号（一批的第一个）；没填返回 None（自动）。"""
    s = util.trim(None if raw is None else str(raw))
    if not s:
        return None
    if not re.fullmatch(r"[0-9]{1,6}", s) or not 1 <= int(s) <= SERIAL_MAX:
        raise biz(ErrorCode.REPORT_RN_SERIAL, max=SERIAL_MAX)
    return int(s)


def _manual_serial(parts: list[Part]) -> int | None:
    return next((int(p.v) for p in parts if p.k == SERIAL and p.v is not None), None)


def _today(ks: set[str], tz_offset_min: int, now: datetime | None = None) -> dict[str, int]:
    """组织时区当天的年、月、周、日。年：名称里有周、没有月日时取 ISO 周所属的年（跨年那几天与周对得上），
    否则取日历年。"""
    d = ((now or util.now()) + timedelta(minutes=tz_offset_min)).date()
    iso_year, week, _ = d.isocalendar()
    iso = WEEK in ks and not ks & {MONTH, DAY}
    return {YEAR: iso_year if iso else d.year, MONTH: d.month, WEEK: week, DAY: d.day}


def _int(v: object) -> int:
    t = str(v).strip()
    return int(t) if re.fullmatch(r"\d{1,4}", t) else -1


def _dates(parts: list[Part], tz_offset_min: int, now: datetime | None = None) -> tuple[list[Part], dict[str, int]]:
    """填上年月周日（没指定的取组织时区的当天）并校验。返回（各段，当天的年月周日）。"""
    today = _today({p.k for p in parts}, tz_offset_min, now)
    val = {p.k: today[p.k] if p.v in (None, "") else _int(p.v) for p in parts if p.k in DATES}
    if YEAR in val:
        y = val[YEAR] = val[YEAR] + 2000 if 0 <= val[YEAR] < 100 else val[YEAR]
        if not YEAR_MIN <= y <= YEAR_MAX:
            raise biz(ErrorCode.REPORT_RN_YEAR, min=YEAR_MIN % 100, max=YEAR_MAX % 100)
    if MONTH in val and not 1 <= val[MONTH] <= 12:
        raise biz(ErrorCode.REPORT_RN_MONTH)
    if WEEK in val:
        # 名称里没有年：周数按最多的 53 周（2026 年有 53 周）
        y = val.get(YEAR, 2026)
        # 名称里还有月、日时年是日历年：1 月的头几天可能还在上一年的第 53 周（如 2027-01-01）
        if (MONTH in val or DAY in val) and val.get(MONTH, today[MONTH]) == 1 and weeks_in(y - 1) > weeks_in(y):
            y -= 1
        if not 1 <= val[WEEK] <= weeks_in(y):
            raise biz(ErrorCode.REPORT_RN_WEEK, year=y, max=weeks_in(y))
    if DAY in val:
        # 名称里没有年：2 月按 29 天；没有月：按 31 天
        most = monthrange(val.get(YEAR, 2024), val[MONTH])[1] if MONTH in val else 31
        if not 1 <= val[DAY] <= most:
            raise biz(ErrorCode.REPORT_RN_DAY, max=most)
    return [replace(p, v=val[p.k]) if p.k in val else p for p in parts], today


def _date_text(val: dict[str, int]) -> str:
    """操作痕迹里的时间：第 51 周 / 2026 年；12 月 / 23 日 / 2026 年。"""
    fmt = {WEEK: "第 {} 周", MONTH: "{} 月", DAY: "{} 日", YEAR: "{} 年"}
    return " / ".join(f.format(val[k]) for k, f in fmt.items() if k in val)


@dataclass(frozen=True)
class Counter:
    """流水号的计数范围：名称里有的位置、年、月、周、日；没有的为空串 / 0。"""

    location: str
    year: int
    month: int
    week: int
    day: int

    WHERE = "location = %s AND year_no = %s AND month_no = %s AND week_no = %s AND day_no = %s"

    @classmethod
    def of(cls, parts: list[Part]) -> Counter:
        val = {p.k: p.v for p in parts}
        return cls(str(val.get("location") or ""), *(int(val.get(k) or 0) for k in (YEAR, MONTH, WEEK, DAY)))

    @property
    def args(self) -> tuple[str, int, int, int, int]:
        return self.location, self.year, self.month, self.week, self.day

    def last(self) -> int:
        return int(db.scalar(f"SELECT last_no FROM rpt_rn_seq WHERE {self.WHERE}", *self.args) or 0)


def _free_first(name_of: Callable[[int], str], last: int, qty: int) -> int:
    """last 之后第一段连续 qty 个都没被用过的流水号的第一个（不同格式的名称可能拼成一样，撞上的整批顺延）。"""
    first = n = last + 1
    while True:
        size = max(qty, 100)
        cand = {name_of(i): i for i in range(n, n + size)}
        marks = ",".join(["%s"] * size)
        for hit in sorted(
            cand[x] for x in db.column(f"SELECT report_name FROM rpt_rn_report WHERE report_name IN ({marks})", *cand)
        ):
            if hit - first >= qty:
                return first
            first = hit + 1
        n += size
        if n - first >= qty:
            return first


def _check_unused(parts: list[Part], cnt: Counter, first: int, qty: int) -> None:
    """手动填的流水号：这一批里有同一计数用过的号、或拼出的名称已存在（含之前删除、留在库里的）时报错，指出第一个。"""
    names = {build_name(parts, n): n for n in range(first, first + qty)}
    marks = ",".join(["%s"] * qty)
    hits = db.all(
        f"SELECT serial_no, report_name FROM rpt_rn_report WHERE {Counter.WHERE} AND serial_no BETWEEN %s AND %s "
        f"UNION SELECT serial_no, report_name FROM rpt_rn_report WHERE report_name IN ({marks})",
        *cnt.args,
        first,
        first + qty - 1,
        *names,
    )
    if hits:
        no, name = min((names.get(r["report_name"], r["serial_no"]), r["report_name"]) for r in hits)
        raise biz(ErrorCode.REPORT_RN_SERIAL_USED, no=no, name=name)


def seq(location: str | None, year: int | None, week: int | None) -> dict:
    """固定格式下某位置某年某周已排到的流水号（没刷新的旧页面预览用，不占号；新页面用 preview）。"""
    loc = util.trim(location)
    y = (year or 0) + 2000 if 0 <= (year or 0) < 100 else int(year or 0)
    return {"location": loc, "year": y, "week": week or 0, "last_no": Counter(loc, y, 0, week or 0, 0).last()}


def preview(cu: CurrentUser, factory_code: str | None, qty: object, parts_json: str | None) -> dict:
    """按页面当前的各段预览将生成的第一个、最后一个名称（只读，不占号；校验同生成）。"""
    fac = _factory(cu, factory_code)
    n = _qty(qty)
    try:
        raw = json.loads(parts_json or "")
    except ValueError:
        raw = None
    if not isinstance(raw, list) or not all(isinstance(p, dict) for p in raw):
        raise biz(ErrorCode.VALIDATION, detail="parts")
    parts, _today_val = _dates(_parts({"parts": raw}), int(fac["tz_offset_min"]))
    parts = [replace(p, v=_code(p.v)) if p.k in PICKS else p for p in parts]
    for p in parts:
        if p.k in PICKS:
            r = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s", PICKS[p.k], p.v)
            if r is not None and not r["enabled"]:
                raise biz(ErrorCode.REPORT_RN_OPTION, value=util.cut(str(p.v), 20))
    cnt = Counter.of(parts)
    first = _manual_serial(parts)
    if first is None:
        first = _free_first(lambda i: build_name(parts, i), cnt.last(), n)
    else:
        _check_unused(parts, cnt, first, n)
    return {"first": _checked_name(parts, first), "last": _checked_name(parts, first + n - 1), "serial_no": first}


def _checked_name(parts: list[Part], serial: int) -> str:
    name = build_name(parts, serial)
    if len(name) > NAME_MAX:
        raise biz(ErrorCode.REPORT_RN_NAME_LONG, name=name, max=NAME_MAX)
    return name


# ================================================================== 组织、选项


def _factories(cu: CurrentUser) -> list[dict]:
    """可登记的组织：授权组织（系统管理员为全部已启用组织），带时区。"""
    if cu.is_admin and not cu.factories:
        return db.all(
            "SELECT factory_code, factory_name, tz_offset_min FROM sn_factory WHERE enabled = 1 ORDER BY factory_code"
        )
    if not cu.factories:
        return []
    marks = ",".join(["%s"] * len(cu.factories))
    return db.all(
        f"SELECT factory_code, factory_name, tz_offset_min FROM sn_factory WHERE factory_code IN ({marks}) "
        "ORDER BY factory_code",
        *cu.factories,
    )


def _factory(cu: CurrentUser, raw: str | None) -> dict:
    code = util.trim(raw)
    fac = next((f for f in _factories(cu) if f["factory_code"] == code), None)
    if fac is None:
        raise biz(ErrorCode.REPORT_RN_FACTORY, factory=util.cut(code, 40) or "—")
    return fac


_defaults_ok = False


def _ensure_defaults() -> None:
    """产品文件类型的默认选项 ENT：V1 的默认数据里没有（加了会改 V1 的校验和），首次用到时补上；
    已有（含已停用）不动。"""
    global _defaults_ok
    if _defaults_ok:
        return
    db.exec(
        "INSERT IGNORE INTO rpt_rn_option(kind, code, enabled, sort_no, created_by, created_at) "
        "VALUES (%s, %s, 1, 1, 'system', %s)",
        FILE,
        FILE_TYPE,
        util.now(),
    )
    _defaults_ok = True


def _options(kind: str | None = None) -> list[dict]:
    sql, args = "SELECT kind, code, enabled, sort_no FROM rpt_rn_option", []
    if kind:
        sql += " WHERE kind = %s"
        args.append(kind)
    return db.all(sql + " ORDER BY kind, sort_no, code", *args)


def _opt_json(r: dict) -> dict:
    return {"code": r["code"], "enabled": bool(r["enabled"])}


def options(cu: CurrentUser) -> dict:
    """页面下拉与预览：可登记的组织（各带当前 ISO 周与所属年、日历年月日）、工厂位置、模式类型、产品文件类型、
    当前周各位置已排到的流水号（预览下一个名称用，不占号）、已有记录的年份（筛选用）。"""
    _ensure_defaults()
    facs = []
    weeks: set[tuple[int, int]] = set()
    for f in _factories(cu):
        y, w = week_of(int(f["tz_offset_min"]))
        weeks.add((y, w))
        d = _today(set(), int(f["tz_offset_min"]))
        facs.append(
            {"code": f["factory_code"], "name": f["factory_name"], "year": y, "week": w}
            | {"cal_year": d[YEAR], "month": d[MONTH], "day": d[DAY]}
        )
    seq = []
    for y, w in sorted(weeks):
        for r in db.all(
            "SELECT location, last_no FROM rpt_rn_seq "
            "WHERE year_no = %s AND month_no = 0 AND week_no = %s AND day_no = 0 AND location <> ''",
            y,
            w,
        ):
            seq.append({"location": r["location"], "year": y, "week": w, "last_no": r["last_no"]})
    opts = _options()
    used = db.all(
        "SELECT DISTINCT r.factory_code, f.factory_name FROM rpt_rn_report r "
        "LEFT JOIN sn_factory f ON f.factory_code = r.factory_code ORDER BY r.factory_code"
    )
    return {
        "factories": facs,
        # 筛选用：有记录的组织（含不在自己授权组织里的）
        "all_factories": [{"code": r["factory_code"], "name": r["factory_name"] or r["factory_code"]} for r in used],
        "locations": [_opt_json(r) for r in opts if r["kind"] == LOCATION],
        "modes": [_opt_json(r) for r in opts if r["kind"] == MODE],
        "file_types": [_opt_json(r) for r in opts if r["kind"] == FILE],
        # 默认的产品文件类型
        "file_type": FILE_TYPE,
        "seq": seq,
        "years": [
            int(y)
            for y in db.column("SELECT DISTINCT year_no FROM rpt_rn_report WHERE year_no > 0 ORDER BY year_no DESC")
        ],
    }


# ================================================================== 查询


@dataclass
class Filter:
    factory_code: str | None = None
    location: str | None = None
    file_type: str | None = None
    mode_type: str | None = None
    year: int | None = None
    week: int | None = None
    keyword: str | None = None


def _where(f: Filter) -> tuple[str, list]:
    sql, args = " WHERE 1=1", []
    for col, v in (
        ("factory_code", f.factory_code),
        ("location", f.location),
        ("file_type", f.file_type),
        ("mode_type", f.mode_type),
    ):
        v = util.trim(v)
        if v:
            sql += f" AND {col} = %s"
            args.append(v)
    if f.year:
        # 页面上的年是 2 位（26），也接受 4 位
        sql += " AND year_no = %s"
        args.append(f.year + 2000 if f.year < 100 else f.year)
    if f.week:
        sql += " AND week_no = %s"
        args.append(f.week)
    kw = util.trim(f.keyword)
    if kw:
        sql += " AND (report_name LIKE %s OR created_name LIKE %s OR created_by LIKE %s)"
        args += [util.like_any(kw)] * 3
    # 已删除的不显示、不导出
    sql += " AND status = %s"
    args.append(VALID)
    return sql, args


def _extra(r: dict) -> str:
    """一条记录的自定义内容：多段用「-」连接，与名称里一致。"""
    return "-".join(p["v"] for p in json.loads(r["parts"] or "[]") if p["k"] == EXTRA)


def _serial_of(r: dict) -> int | str:
    """显示的流水号：serial_no；导入时与别的名称相同等存成负数占位的，取文件里的（report_name_import.py）。"""
    if r["serial_no"] > 0:
        return r["serial_no"]
    return next((p.get("v") or "" for p in json.loads(r["parts"] or "[]") if p["k"] == SERIAL), "")


def _row_json(r: dict) -> dict:
    return {
        "id": r["id"],
        "report_name": r["report_name"],
        "serial_no": _serial_of(r),
        "factory_code": r["factory_code"],
        "factory_name": r["factory_name"],
        "location": r["location"],
        "file_type": r["file_type"],
        "mode_type": r["mode_type"],
        "extra": _extra(r),
        # 名称里没有的：年、月、周、日为 0，文字为空串
        "month": r["month_no"],
        "week": r["week_no"],
        "day": r["day_no"],
        "year": r["year_no"] % 100,
        "year_full": r["year_no"],
        "created_by": r["created_by"],
        "created_name": r["created_name"],
        "created_at": util.fmt(r["created_at"]),
    }


def search(f: Filter, page: int | None, size: int | None) -> dict:
    """列表：按创建时间倒序（新的在前）。"""
    q = util.Page.of(page, size)
    where, args = _where(f)
    total = db.count("SELECT COUNT(*) FROM rpt_rn_report" + where, *args)
    rows = db.all(
        "SELECT * FROM rpt_rn_report" + where + " ORDER BY id DESC LIMIT %s OFFSET %s", *args, q.size, q.offset
    )
    return util.page_result([_row_json(r) for r in rows], total, q)


# ================================================================== 写


def _idem(v: str | None) -> str:
    s = util.trim(v)
    if not s or len(s) > IDEM_MAX or not re.fullmatch(r"[A-Za-z0-9_.:-]+", s):
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    return s


def _use_option(cu: CurrentUser, kind: str, raw: object, via: str = "生成时输入") -> str:
    """生成（修改）时用到的选项：下拉选的或直接输入的（原样保留）。已有且启用 → 用；已停用 → 报错；
    还没有 → 校验后自动加进下拉（留痕迹，注明 via），再用。"""
    code = _code(raw)
    r = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s", kind, code)
    if r is None:
        try:
            add_option(cu, kind, code, via=via)
            return code
        except BizError as e:
            # 别人同时加了同一个：按已有的再看一次是否启用
            if e.code != ErrorCode.REPORT_RN_OPTION_EXISTS.name:
                raise
            r = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s", kind, code)
    if r is None or not r["enabled"]:
        raise biz(ErrorCode.REPORT_RN_OPTION, value=util.cut(code, 20) or "—")
    return code


def _qty(v: object) -> int:
    t = util.trim(None if v is None else str(v)) or "1"
    if not re.fullmatch(r"\d{1,3}", t) or not 1 <= int(t) <= QTY_MAX:
        raise biz(ErrorCode.REPORT_RN_QTY, max=QTY_MAX)
    return int(t)


def _idem_keys(key: str, n: int) -> list[str]:
    """一批 n 条各自的幂等键：第 1 条为 key，第 i 条为 key#i。"""
    return [key] + [f"{key}#{i}" for i in range(2, n + 1)]


def _same_batch(key: str) -> list[dict]:
    """重复提交：同一幂等键已生成的那一批（按流水号；删除后已从库里清除的不再算）。"""
    like = key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "#%"
    return db.all(
        "SELECT * FROM rpt_rn_report WHERE idem_key = %s OR idem_key LIKE %s ORDER BY serial_no, id", key, like
    )


def create(cu: CurrentUser, body: dict) -> dict:
    """生成报告名称（可批量）：校验组织、名称各段、数量 → 计数器一次加 n（行锁）→ 写 n 条记录（一个事务）。
    返回 {items, duplicate}：items 按流水号排列；duplicate 为重复提交（返回原来那一批，不再排号）。"""
    fac = _factory(cu, body.get("factory_code"))
    qty = _qty(body.get("qty"))
    parts = _parts(body)
    _dates(parts, int(fac["tz_offset_min"]))  # 先校验年月周日，不合格时不加下拉选项
    key = _idem(body.get("idem_key"))
    _ensure_defaults()
    parts = [replace(p, v=_use_option(cu, PICKS[p.k], p.v)) if p.k in PICKS else p for p in parts]
    for left in range(CREATE_ATTEMPTS - 1, -1, -1):
        try:
            return retry_deadlock(lambda: _create(cu, fac, parts, qty, key))
        except Exception as e:
            if not is_duplicate(e):
                raise
            # 两个相同的请求同时到：后一个在幂等键上撞了，返回先到的那一批
            again = _same_batch(key)
            if again:
                return {"items": [_row_json(r) for r in again], "duplicate": True}
            # 别人同时用另一种格式生成了同一个名称：整笔已回滚，重排（会顺延到没用过的流水号）
            if not left:
                hit = re.search(r"Duplicate entry '(.*)' for key", str(e))
                raise biz(ErrorCode.REPORT_RN_NAME_DUP, name=hit.group(1) if hit else "") from None
            # 错开重做时间，免得两种格式一直同步顺延、又撞上
            time.sleep(random.random() * 0.03 * (CREATE_ATTEMPTS - left))
    raise AssertionError("unreachable")


def _create(cu: CurrentUser, fac: dict, parts: list[Part], qty: int, key: str) -> dict:
    with db.tx():
        now = util.now()
        parts, today = _dates(parts, int(fac["tz_offset_min"]), now)
        cnt = Counter.of(parts)
        # 先锁这一组的计数器、再读库（2026-12-28，只调顺序，排号规则不变）：事务里的读取从第一次读起用同一个快照，
        # 先读后锁时，同组刚删除退回的号在快照里还占着，会被跳过；锁到之后再读，退回的号能接着用
        _lock_groups({cnt})
        same = _same_batch(key)
        if same:
            return {"items": [_row_json(r) for r in same], "duplicate": True}
        given = _manual_serial(parts)
        # 计数器加 n（手动填了流水号的取大的）：一条语句建行或加 n，直接拿到这一行的排他锁（到事务结束）。
        # 不用「INSERT IGNORE + SELECT FOR UPDATE」：并发时先拿共享锁再升级排他锁会互相死锁
        db.exec(
            "INSERT INTO rpt_rn_seq(location, year_no, month_no, week_no, day_no, last_no, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
            f"last_no = {'last_no + %s' if given is None else 'GREATEST(last_no, %s)'}, updated_at = %s",
            *cnt.args,
            qty if given is None else given + qty - 1,
            now,
            qty if given is None else given + qty - 1,
            now,
        )
        skipped = False
        if given is None:
            prev = cnt.last() - qty
            first = _free_first(lambda i: build_name(parts, i), prev, qty)
            skipped = first != prev + 1
            if skipped:
                db.exec(f"UPDATE rpt_rn_seq SET last_no = %s WHERE {Counter.WHERE}", first + qty - 1, *cnt.args)
        else:
            # 用过的号报错，事务回滚，计数器不动；同时提交的撞在唯一键上，由 create 重试后再查出来
            first = given
            _check_unused(parts, cnt, first, qty)
        serials = list(range(first, first + qty))
        # 名称超长时事务回滚，计数器不动
        _checked_name(parts, serials[-1])
        names = [build_name(parts, n) for n in serials]
        val = {p.k: p.v for p in parts}
        layout = json.dumps([{"k": p.k, "v": p.v} if p.k == EXTRA else {"k": p.k} for p in parts], ensure_ascii=False)
        keys = _idem_keys(key, qty)
        fac_name = util.cut(fac["factory_name"] or "", 128)
        op_name = util.cut(cu.name or "", 64)
        rows = [
            (name, fac["factory_code"], fac_name, val.get("location", ""), val.get("file_type", ""))
            + (val.get("mode_type", ""), cnt.year, cnt.month, cnt.week, cnt.day, n, layout, VALID, k)
            + (cu.emp_no, op_name, now)
            for name, n, k in zip(names, serials, keys, strict=True)
        ]
        db.exec_many(
            "INSERT INTO rpt_rn_report(report_name, factory_code, factory_name, location, file_type, mode_type, "
            "year_no, month_no, week_no, day_no, serial_no, parts, status, idem_key, created_by, created_name, "
            "created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            rows,
        )
        span = names[0] if qty == 1 else f"{names[0]} ～ {names[-1]}"
        dates = {k: int(v or 0) for k, v in val.items() if k in DATES}
        shown = {k: today[k] for k in dates}
        manual = "".join(label for k, label in DATES.items() if k in dates)
        where = " ".join(x for x in (cnt.location, _date_text(dates)) if x)
        audit.record(
            cu,
            audit.entry(audit.REPORT_RN_CREATE)
            .factory(fac["factory_code"])
            .range(names[0], names[-1])
            .count(qty)
            .batch(str(serials[0]) if qty == 1 else f"{serials[0]}-{serials[-1]}")
            .request(key)
            .info(
                f"生成报告名称 {span}（共 {qty} 个；"
                + (f"{where}，" if where else "")
                + (f"手动指定{manual}，当天为{_date_text(shown)}，" if dates != shown else "")
                + (f"跳过已有名称、流水号从 {first} 起，" if skipped else "")
                + ("手动填流水号，" if given is not None else "")
                + f"{fac['factory_name'] or fac['factory_code']}）"
            ),
        )
        marks = ",".join(["%s"] * qty)
        out = db.all(f"SELECT * FROM rpt_rn_report WHERE idem_key IN ({marks}) ORDER BY serial_no", *keys)
    return {"items": [_row_json(r) for r in out], "duplicate": False}


def delete(cu: CurrentUser, ids: list[int] | None) -> dict:
    """删除（可批量）：记录从库里清除，页面、查询、导出不再显示；删多少退回多少（2026-12-28）：所在组的计数器
    退回到组里剩下的最大流水号（删中间的不变），见 _settle。已被别人删掉的跳过（不报错）；一条都没删成时报
    REPORT_RN_NOT_FOUND。每删一条记一条操作痕迹，计数器退回了（或一并清除了之前删除的记录）的组每组再记一条
    （与删除同一事务）。
    返回 {deleted, skipped, names, back}：back 为计数器退回了的组 [{from, to}]，下次从 to + 1 开始排。"""
    want = sorted({int(i) for i in ids or []})
    if not want or len(want) > DELETE_MAX:
        raise biz(ErrorCode.REPORT_RN_DELETE_COUNT, max=DELETE_MAX)
    return retry_deadlock(lambda: _delete(cu, want))


def _delete(cu: CurrentUser, want: list[int]) -> dict:
    pick = f"SELECT * FROM rpt_rn_report WHERE id IN ({','.join(['%s'] * len(want))}) AND status = %s ORDER BY id"
    with db.tx():
        now = util.now()
        # 先按固定顺序锁住这些记录所在组的计数器（同生成、导入、修改）：退回计数器不能与同组的排号交错
        _lock_groups({_group(r) for r in db.all(pick, *want, VALID)})
        rows = db.all(pick + " FOR UPDATE", *want, VALID)
        if not rows:
            raise biz(ErrorCode.REPORT_RN_NOT_FOUND)
        groups = {_group(r) for r in rows}
        # 先读后锁之间被别人改到别的组的（少见）：补锁那一组（已锁的不再等）
        _lock_groups(groups)
        got = [r["id"] for r in rows]
        db.exec(f"DELETE FROM rpt_rn_report WHERE id IN ({','.join(['%s'] * len(got))})", *got)
        back = _settle(groups, now)
        for r in rows:
            audit.record(
                cu,
                audit.entry(audit.REPORT_RN_DELETE)
                .factory(r["factory_code"])
                .range(r["report_name"], r["report_name"])
                .count(1)
                .info(f"删除报告名称 {r['report_name']}（从库里清除）"),
            )
        for g, b in back.items():
            audit.record(
                cu,
                audit.entry(audit.REPORT_RN_DELETE)
                .factory(next(r["factory_code"] for r in rows if _group(r) == g))
                .info(f"这一组（{_group_text(g)}）：{_back_text(b)}"),
            )
    return {
        "deleted": len(rows),
        "skipped": len(want) - len(rows),
        "names": [r["report_name"] for r in rows],
        "back": _back_json(back),
    }


def _group(r: dict) -> Counter:
    """记录所在的一组（流水号的计数范围）。"""
    return Counter(r["location"], r["year_no"], r["month_no"], r["week_no"], r["day_no"])


def _group_text(g: Counter) -> str:
    """操作痕迹里的一组：AD 第 51 周 / 2026 年；名称里没有位置和年月周日（一直累计）的为「一直累计」。"""
    dates = {k: v for k, v in zip((YEAR, MONTH, WEEK, DAY), g.args[1:], strict=True) if v}
    return " ".join(x for x in (g.location, _date_text(dates)) if x) or "一直累计"


def _lock_groups(groups: set[Counter]) -> None:
    """按固定顺序拿这些组计数器行的排他锁（到事务结束；没有这一行时建行，计数不变）。生成、导入、修改往一组里写之前
    都先锁这一行，锁住期间别人不能往这些组里排号、导入或改进来。"""
    for g in sorted(groups, key=lambda g: g.args):
        db.exec(
            "INSERT INTO rpt_rn_seq(location, year_no, month_no, week_no, day_no, last_no, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,0,%s) ON DUPLICATE KEY UPDATE last_no = last_no",
            *g.args,
            util.now(),
        )


@dataclass(frozen=True)
class Back:
    """一组删除（或改出）之后的计数器：before 退回前、after 退回后（下次从 after + 1 开始排）；
    purged 为一并清除的之前删除的记录（名称，按流水号）。"""

    before: int
    after: int
    purged: tuple[str, ...] = ()


def _settle(groups: set[Counter], now: datetime) -> dict[Counter, Back]:
    """删多少退回多少（2026-12-28）：这些组的计数器退回到组里剩下的有效记录的最大流水号（导入的负数占位不算，没有
    有效记录时为 0），只降不升。删的是最后几个时下次接着从退回的号排；删中间的，后面的号还在用，计数器不变，空出的号
    可手动填（与 SN 删号退回前缀最大号同一口径）。组里之前删除、留在库里的记录（status = 0）一并清除，免得挡住退回的号。
    调用前已锁住这些组的计数器（_lock_groups）；都用加锁读（读最新提交的，不用事务开始时的快照），同组别人刚提交的
    记录不会被漏看。返回计数器退回了、或清除了之前删除的记录的组。"""
    out: dict[Counter, Back] = {}
    for g in sorted(groups, key=lambda g: g.args):
        old = db.all(
            f"SELECT report_name FROM rpt_rn_report WHERE {Counter.WHERE} AND status <> %s "
            "ORDER BY serial_no, id FOR UPDATE",
            *g.args,
            VALID,
        )
        if old:
            db.exec(f"DELETE FROM rpt_rn_report WHERE {Counter.WHERE} AND status <> %s", *g.args, VALID)
        top = db.scalar(
            f"SELECT serial_no FROM rpt_rn_report WHERE {Counter.WHERE} AND status = %s AND serial_no > 0 "
            "ORDER BY serial_no DESC LIMIT 1 FOR UPDATE",
            *g.args,
            VALID,
        )
        after = int(top or 0)
        before = int(db.scalar(f"SELECT last_no FROM rpt_rn_seq WHERE {Counter.WHERE} FOR UPDATE", *g.args) or 0)
        if before > after:
            db.exec(f"UPDATE rpt_rn_seq SET last_no = %s, updated_at = %s WHERE {Counter.WHERE}", after, now, *g.args)
        if old or before > after:
            out[g] = Back(before, min(before, after), tuple(r["report_name"] for r in old))
    return out


def _back_text(b: Back) -> str:
    """操作痕迹：计数器怎么退回、一并清除了哪些之前删除的记录（最多列 20 个名称）。"""
    out = []
    if b.after < b.before:
        out.append(f"流水号 {b.before} → {b.after} 退回，下次从 {b.after + 1} 开始排")
    if b.purged:
        shown = "、".join(b.purged[:20]) + (f" 等 {len(b.purged)} 条" if len(b.purged) > 20 else "")
        out.append(f"库里之前删除的 {len(b.purged)} 条一并清除：{shown}")
    return "；".join(out)


def _back_json(back: dict[Counter, Back]) -> list[dict]:
    """返回给页面的：计数器退回了的组（按组排列），from 退回前、to 退回后。"""
    return [
        {"from": b.before, "to": b.after}
        for g, b in sorted(back.items(), key=lambda x: x[0].args)
        if b.after < b.before
    ]


# ================================================================== 修改（2026-12-28）
# 排错了直接改这一条，周流水号默认保留原来的。生成与导入的规则不变：
# - 各段的内容、勾选、顺序、自定义，规则同生成（_parts、_dates、_use_option）；组织、创建人、创建时间、幂等键不变。
# - 流水号填了的（页面默认带原来的号）：同一组里不能被别的记录用过（含之前删除、留在库里的，这条自己的不算），拼出的
#   名称也不能与别的记录相同；计数器取「原来的」与「填的」中大的（同生成时手动填）。不填为自动：接着这一组排（同生成）。
# - 改出原来的位置（换了组或流水号）：原来的号同删除一样退回（_settle），是原来那一组最后的号时计数器退回到剩下的
#   最大号；改后原名称不再被这条占用。
# - 保存时核对页面上看到的名称（expect），期间别人改过就拒绝；没有改动时不写库、不记痕迹。

#: 没记各段顺序的记录（2026-12-23 之前生成的、导入的）按这个顺序取有内容的段，其后是自定义、流水号：
#: 与页面的默认顺序、导入时拼名称的顺序一致
CANON = ("location", "file_type", "mode_type", MONTH, DAY, WEEK, YEAR)
#: 操作痕迹里各段的叫法
LABELS = {"location": "工厂位置", "file_type": "产品文件类型", "mode_type": "模式类型", **DATES}


def _valid(rid: int, lock: bool = False) -> dict:
    """一条有效的记录；已删除、不存在的报 REPORT_RN_NOT_FOUND。"""
    sql = "SELECT * FROM rpt_rn_report WHERE id = %s AND status = %s" + (" FOR UPDATE" if lock else "")
    r = db.one(sql, rid, VALID)
    if r is None:
        raise biz(ErrorCode.REPORT_RN_NOT_FOUND)
    return r


def _tz(factory_code: str) -> int:
    """记录所属组织的时区：年月周日没带内容时取这个时区的当天（页面都会带上）；组织不在了按 UTC。"""
    return int(db.scalar("SELECT tz_offset_min FROM sn_factory WHERE factory_code = %s", factory_code) or 0)


def _serial_num(r: dict) -> int | None:
    """记录的流水号：serial_no；导入时存成负数占位的取文件里的。不是 1～SERIAL_MAX 的整数时为 None。"""
    s = str(_serial_of(r))
    return int(s) if re.fullmatch(r"[0-9]{1,6}", s) and int(s) >= 1 else None


def _layout(r: dict) -> tuple[list[Part], bool]:
    """记录的名称各段（按顺序，带内容，年为 4 位）与名称是否就是按这些段组成的。生成时记了顺序的按记的；
    没记的按 CANON 取有内容的段。导入时按文件原样登记的名称可能对不上（如周补了 0），修改后按各段重新组成。"""
    raw = json.loads(r["parts"] or "[]")
    vals = {k: r[k] for k in PICKS} | {YEAR: r["year_no"], MONTH: r["month_no"], WEEK: r["week_no"], DAY: r["day_no"]}
    serial = _serial_num(r)
    # 生成时记下的顺序：流水号一项、不带内容（导入只记自定义内容与占位的流水号）
    if [p.get("k") for p in raw].count(SERIAL) == 1 and all(
        p.get("k") in (*vals, EXTRA) or (p.get("k") == SERIAL and "v" not in p) for p in raw
    ):
        parts = [
            Part(p["k"], p.get("v") if p["k"] == EXTRA else serial if p["k"] == SERIAL else vals[p["k"]]) for p in raw
        ]
    else:
        parts = [Part(k, vals[k]) for k in CANON if vals[k] not in ("", 0)]
        parts += [Part(EXTRA, p["v"]) for p in raw if p.get("k") == EXTRA and p.get("v")]
        parts.append(Part(SERIAL, serial))
    return parts, serial is not None and build_name(parts, serial) == r["report_name"]


def _layout_json(parts: list[Part]) -> str:
    """库里 parts 列的内容：各段顺序与自定义内容（同生成）。"""
    return json.dumps([{"k": p.k, "v": p.v} if p.k == EXTRA else {"k": p.k} for p in parts], ensure_ascii=False)


def _snapshot(parts: list[Part], serial: int) -> tuple:
    """按各段与流水号将写进库里的内容（判断有没有改动用）。"""
    val = {p.k: p.v for p in parts}
    cnt = Counter.of(parts)
    cols = (val.get("location", ""), val.get("file_type", ""), val.get("mode_type", ""), *cnt.args[1:])
    return (build_name(parts, serial), *cols, serial, _layout_json(parts))


def _row_snapshot(r: dict) -> tuple:
    cols = tuple(r[k] for k in ("location", "file_type", "mode_type", "year_no", "month_no", "week_no", "day_no"))
    return (r["report_name"], *cols, r["serial_no"], _layout_json(_layout(r)[0]))


def _edit_parts(raw: object) -> list[Part]:
    """修改请求里的各段（须传，规则同生成）。"""
    if not isinstance(raw, list) or not all(isinstance(p, dict) for p in raw):
        raise biz(ErrorCode.VALIDATION, detail="parts")
    return _parts({"parts": raw})


def _edit_option(cu: CurrentUser, r: dict, p: Part) -> str:
    """修改时的选项：这条原来的值照用（停用了也可保留）；换成别的值同生成（启用的可用，没有的自动加进下拉）。"""
    code = _code(p.v)
    return code if code == r[p.k] else _use_option(cu, PICKS[p.k], code, via="修改时输入")


def _check_free(rid: int, parts: list[Part], cnt: Counter, serial: int) -> None:
    """填了（或保留原来的）流水号：同一组里被别的记录用过（含之前删除、留在库里的）、或拼出的名称与别的记录相同时
    报错；这条自己的不算。"""
    hits = db.all(
        f"SELECT report_name FROM rpt_rn_report WHERE {Counter.WHERE} AND serial_no = %s AND id <> %s "
        "UNION SELECT report_name FROM rpt_rn_report WHERE report_name = %s AND id <> %s",
        *cnt.args,
        serial,
        rid,
        build_name(parts, serial),
        rid,
    )
    if hits:
        raise biz(ErrorCode.REPORT_RN_SERIAL_USED, no=serial, name=hits[0]["report_name"])


def edit_info(rid: int) -> dict:
    """修改前读一条：名称各段（按顺序，带内容；流水号为 None 时页面留空，即接着这一组排）、名称是否按这些段组成。"""
    r = _valid(rid)
    parts, composed = _layout(r)
    return {
        "id": r["id"],
        "report_name": r["report_name"],
        "factory_code": r["factory_code"],
        "factory_name": r["factory_name"],
        "parts": [{"k": p.k, "v": p.v} for p in parts],
        "composed": composed,
    }


def edit_preview(rid: int, parts_json: str | None) -> dict:
    """修改预览（只读，不占号）：修改后的名称、流水号，有没有改动，这一组已排到的流水号。校验同保存。"""
    r = _valid(rid)
    try:
        raw = json.loads(parts_json or "")
    except ValueError:
        raw = None
    parts, _today_val = _dates(_edit_parts(raw), _tz(r["factory_code"]))
    parts = [replace(p, v=_code(p.v)) if p.k in PICKS else p for p in parts]
    for p in parts:
        if p.k in PICKS and p.v != r[p.k]:
            o = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s", PICKS[p.k], p.v)
            if o is not None and not o["enabled"]:
                raise biz(ErrorCode.REPORT_RN_OPTION, value=util.cut(str(p.v), 20))
    cnt = Counter.of(parts)
    last = cnt.last()
    serial = _manual_serial(parts)
    if serial is None:
        serial = _free_first(lambda i: build_name(parts, i), last, 1)
    else:
        _check_free(r["id"], parts, cnt, serial)
    return {
        "name": _checked_name(parts, serial),
        "serial_no": serial,
        "last_no": last,
        "changed": _snapshot(parts, serial) != _row_snapshot(r),
    }


def update(cu: CurrentUser, rid: int, body: dict) -> dict:
    """保存修改：校验同生成 → 锁这一条与这一组的计数器 → 改这一行、记痕迹（一个事务）。
    返回 {item, changed, back}；changed 为 False 时没有改动（不写库、不记痕迹）；back 同删除：改出原来的位置后
    原来那一组的计数器退回了的为 [{from, to}]，否则为空。"""
    r = _valid(rid)
    expect = util.trim(body.get("expect")) or r["report_name"]
    if expect != r["report_name"]:
        raise biz(ErrorCode.REPORT_RN_CHANGED, name=r["report_name"])
    tz = _tz(r["factory_code"])
    parts = _edit_parts(body.get("parts"))
    _dates(parts, tz)  # 先校验年月周日，不合格时不加下拉选项
    _ensure_defaults()
    parts = [replace(p, v=_edit_option(cu, r, p)) if p.k in PICKS else p for p in parts]
    for left in range(CREATE_ATTEMPTS - 1, -1, -1):
        try:
            return retry_deadlock(lambda: _update(cu, rid, expect, parts, tz))
        except Exception as e:
            if not is_duplicate(e):
                raise
            # 别人同时生成了同一个名称或流水号：整笔已回滚，重做（重新核对后提示，或自动的接着往后排）
            if not left:
                hit = re.search(r"Duplicate entry '(.*)' for key", str(e))
                raise biz(ErrorCode.REPORT_RN_NAME_DUP, name=hit.group(1) if hit else "") from None
            time.sleep(random.random() * 0.03 * (CREATE_ATTEMPTS - left))
    raise AssertionError("unreachable")


def _update(cu: CurrentUser, rid: int, expect: str, parts: list[Part], tz: int) -> dict:
    with db.tx():
        r = _valid(rid, lock=True)
        if r["report_name"] != expect:
            raise biz(ErrorCode.REPORT_RN_CHANGED, name=r["report_name"])
        now = util.now()
        parts, _today_val = _dates(parts, tz, now)
        cnt = Counter.of(parts)
        given = _manual_serial(parts)
        if given is not None and _snapshot(parts, given) == _row_snapshot(r):
            return {"item": _row_json(r), "changed": False, "back": []}
        old = _group(r)
        # 换到别的组：两组的计数器按固定顺序一起先锁（原来那一组改完要退回计数器，见 _settle）
        if old != cnt:
            _lock_groups({old, cnt})
        # 计数器：一条语句建行或更新，拿到这一行的排他锁（到事务结束）；填了的取大的，自动的加 1（同生成）
        n = 1 if given is None else given
        db.exec(
            "INSERT INTO rpt_rn_seq(location, year_no, month_no, week_no, day_no, last_no, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
            f"last_no = {'last_no + %s' if given is None else 'GREATEST(last_no, %s)'}, updated_at = %s",
            *cnt.args,
            n,
            now,
            n,
            now,
        )
        if given is None:
            prev = cnt.last() - 1
            serial = _free_first(lambda i: build_name(parts, i), prev, 1)
            if serial != prev + 1:
                db.exec(f"UPDATE rpt_rn_seq SET last_no = %s WHERE {Counter.WHERE}", serial, *cnt.args)
        else:
            # 用过的号报错，事务回滚，计数器不动；同时提交的撞在唯一键上，由 update 重做后再查出来
            serial = given
            _check_free(rid, parts, cnt, serial)
        # 名称超长时事务回滚，计数器不动
        name = _checked_name(parts, serial)
        val = {p.k: p.v for p in parts}
        db.exec(
            "UPDATE rpt_rn_report SET report_name = %s, location = %s, file_type = %s, mode_type = %s, "
            "year_no = %s, month_no = %s, week_no = %s, day_no = %s, serial_no = %s, parts = %s WHERE id = %s",
            name,
            val.get("location", ""),
            val.get("file_type", ""),
            val.get("mode_type", ""),
            *cnt.args[1:],
            serial,
            _layout_json(parts),
            rid,
        )
        # 改出原来的位置（换了组或流水号）：原来的号同删除一样退回
        back = _settle({old}, now) if old != cnt or serial != r["serial_no"] else {}
        audit.record(
            cu,
            audit.entry(audit.REPORT_RN_UPDATE)
            .factory(r["factory_code"])
            .range(name, name)
            .count(1)
            .info(
                f"修改报告名称 {r['report_name']} → {name}（{_changes(r, parts, serial)}）"
                + "".join(
                    f"；{'这一组' if g == cnt else '原来那一组'}（{_group_text(g)}）：{_back_text(b)}"
                    for g, b in back.items()
                )
            ),
        )
        out = db.one("SELECT * FROM rpt_rn_report WHERE id = %s", rid)
    return {"item": _row_json(out), "changed": True, "back": _back_json(back)}


def _changes(r: dict, parts: list[Part], serial: int) -> str:
    """操作痕迹里改了什么：各段内容（名称里没有的记「无」）、自定义、各段顺序、周流水号。"""
    old = _layout(r)[0]

    def text(k: str, v: object) -> str:
        if v in (None, "", 0):
            return "无"
        return f"{int(v) % 100:02d}" if k == YEAR else str(v)

    a = {p.k: text(p.k, p.v) for p in old if p.k in LABELS}
    b = {p.k: text(p.k, p.v) for p in parts if p.k in LABELS}
    out = [f"{label} {a.get(k, '无')} → {b.get(k, '无')}" for k, label in LABELS.items() if a.get(k) != b.get(k)]
    ea, eb = ("-".join(str(p.v) for p in x if p.k == EXTRA) for x in (old, parts))
    if ea != eb:
        out.append(f"自定义 {ea or '无'} → {eb or '无'}")
    ka, kb = [p.k for p in old], [p.k for p in parts]
    if ka != kb and sorted(ka) == sorted(kb):
        out.append("换了各段顺序")
    shown = _serial_of(r)
    out.append(f"周流水号 {serial} 不变" if str(shown) == str(serial) else f"周流水号 {shown} → {serial}")
    return "；".join(out)


def _kind(v: str | None) -> str:
    k = util.trim(v)
    if k not in KINDS:
        raise biz(ErrorCode.VALIDATION, detail="kind")
    return k


def add_option(cu: CurrentUser, kind_raw: str | None, code_raw: str | None, via: str = "") -> dict:
    """新增下拉选项（所有页面账户；在「选项设置」里加，或生成时直接输入新值）：排在同类的最后。"""
    kind = _kind(kind_raw)
    code = _code(code_raw)
    with db.tx():
        if db.exists("SELECT 1 FROM rpt_rn_option WHERE kind = %s AND code = %s FOR UPDATE", kind, code):
            raise biz(ErrorCode.REPORT_RN_OPTION_EXISTS, value=code)
        top = db.scalar("SELECT COALESCE(MAX(sort_no), 0) FROM rpt_rn_option WHERE kind = %s", kind)
        try:
            db.exec(
                "INSERT INTO rpt_rn_option(kind, code, enabled, sort_no, created_by, created_at) "
                "VALUES (%s,%s,1,%s,%s,%s)",
                kind,
                code,
                int(top) + 1,
                cu.emp_no,
                util.now(),
            )
        except Exception as e:
            if is_duplicate(e):
                raise biz(ErrorCode.REPORT_RN_OPTION_EXISTS, value=code) from None
            raise
        note = f"（{via}）" if via else ""
        audit.record(cu, audit.entry(audit.REPORT_RN_OPTION).info(f"报告命名排号：新增{KINDS[kind]} {code}{note}"))
    return {"kind": kind, "code": code, "enabled": True}


def set_option(cu: CurrentUser, kind_raw: str | None, code_raw: str | None, enabled: bool) -> dict:
    """停用 / 启用下拉选项（所有页面账户）；已是目标状态时不改、不记痕迹。"""
    kind = _kind(kind_raw)
    code = util.trim(code_raw)
    with db.tx():
        r = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s FOR UPDATE", kind, code)
        if r is None:
            raise biz(ErrorCode.REPORT_RN_OPTION, value=util.cut(code, 20) or "—")
        if bool(r["enabled"]) != enabled:
            db.exec(
                "UPDATE rpt_rn_option SET enabled = %s, updated_by = %s, updated_at = %s WHERE kind = %s AND code = %s",
                1 if enabled else 0,
                cu.emp_no,
                util.now(),
                kind,
                code,
            )
            audit.record(
                cu,
                audit.entry(audit.REPORT_RN_OPTION)
                .status("停用" if enabled else "启用", "启用" if enabled else "停用")
                .info(f"报告命名排号：{'启用' if enabled else '停用'}{KINDS[kind]} {code}"),
            )
    return {"kind": kind, "code": code, "enabled": enabled}


# ================================================================== 导出


def _local(t: datetime | None, off: int) -> str:
    return "" if t is None else (t + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def _export_rows(f: Filter, tz_offset_min: int) -> Iterator[list]:
    where, args = _where(f)
    rows = db.all("SELECT * FROM rpt_rn_report" + where + " ORDER BY id", *args)
    for i, r in enumerate(rows, 1):
        yield [
            i,
            r["location"],
            r["file_type"],
            r["mode_type"],
            _extra(r),
            # 名称里没有的年、月、周、日留空
            f"{r['year_no'] % 100:02d}" if r["year_no"] else "",
            r["month_no"] or "",
            r["week_no"] or "",
            r["day_no"] or "",
            _serial_of(r),
            r["report_name"],
            f"{r['created_name']}（{r['created_by']}）" if r["created_name"] else r["created_by"],
            _local(r["created_at"], tz_offset_min),
        ]


def export(f: Filter, tz_offset_min: int) -> Iterator[bytes]:
    """导出 xlsx：按当前筛选，按创建先后排列（序号从 1 起）；创建时间按账户时区。"""
    return files.xlsx_bytes("报告命名排号", EXPORT_HEADERS, _export_rows(f, tz_offset_min))
