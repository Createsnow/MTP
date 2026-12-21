"""登记管理 · 报告命名排号（2026-12-18，按需求表「数据报告命名排号」）：给电子档测试报告排名称。

- 名称 = 工厂位置-产品文件类型-模式类型-周-年-周流水号，如 AD-ENT-SM-51-26-1：
  工厂位置（AD / 81 / 82 …）、产品文件类型（默认 ENT）、模式类型（SM / MM …）可下拉选、也可直接输入
  （2026-12-18：输入的新值自动加进下拉；停用的不能用；产品文件类型原固定 ENT，改为同样可选可填；
  2026-12-21：可填任意字符，原样保留、区分大小写，1～CODE_MAX 个字符、不能有换行等控制字符，名称不超过 NAME_MAX）；
  周、年默认取「组织」时区的当天（ISO 周，年取 ISO 周所属年的后 2 位），
  可手动改（2026-12-18：年 YEAR_MIN～YEAR_MAX，周 1～该年的 ISO 周数 52 / 53），改了的在操作痕迹里注明；
  周流水号按「工厂位置 + 年 + 周」各自从 1 起、系统自增，每周从 1 开始（与模式类型、组织无关）。
- 名称不可重复：流水号在计数器行锁内自增（rpt_rn_seq 行锁，同一位置同一周串行、不同位置 / 不同周互不阻塞），
  唯一键 (report_name)、(location, year_no, week_no, serial_no) 是最后一道闸。
- 批量生成（2026-12-18）：一次 1～QTY_MAX 个，同一位置同一周连续排号（计数器一次加 n，一个事务）。
- 幂等：页面每次提交带 idem_key，重复提交（连点、网络重试）返回原来那一批，不会多排号。
  一批里第 1 条的幂等键就是 idem_key，第 i 条（i ≥ 2）为 idem_key#i（库里每行的幂等键唯一）。
- 删除（可批量，2026-12-18 由「作废」改为「删除」）：页面、查询、导出都不再显示；库里留行、打删除标记（status = 0，
  删除人 / 时间记在 voided_by / voided_name / voided_at），名称和流水号不回收、不再使用（名称永不重复）。
- 组织：登录账户的授权组织（系统管理员为全部已启用组织）；只绑一个组织时页面自动带出。
  创建人 / 创建时间取登录态与服务器时间（需求表的「填写人-厂区」列不要，2026-12-18 确认）。
- 下拉选项（rpt_rn_option，kind = location / file / mode）：所有页面账户都可新增、停用 / 启用（只增不删）；
  产品文件类型的默认 ENT 不在 V1 的默认数据里，首次用到时自动补上（不改 V1）；
  停用的不能再新增，已登记的照常显示、筛选。
- 所有页面账户都可查看全部记录（不按授权组织过滤，可按组织筛选）。每次写都留操作痕迹（sn_audit，与写入同一事务）。
  与号池、MES 接口无关：不读写 SN 的表。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate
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
#: status：1 有效 / 0 已删除（列名沿用 V1 的 voided_*）
VALID, DELETED = 1, 0

#: 导出列：与页面列表同一顺序（2026-12-21 确认；页面不显示组织列，导出也不含）
EXPORT_HEADERS = [
    "序号",
    "工厂位置",
    "产品文件类型",
    "模式类型",
    "周",
    "年",
    "周流水号",
    "电子档测试报告名称",
    "创建人",
    "创建时间",
]


def build_name(location: str, file_type: str, mode: str, week: int, year: int, serial: int) -> str:
    """报告名称：位置-文件类型-模式-周-年（后 2 位）-流水号（周、流水号不补零，与需求表的公式一致）。"""
    return f"{location}-{file_type}-{mode}-{week}-{year % 100:02d}-{serial}"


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


def _code(raw: str | None) -> str:
    """选项值：去掉首尾空格后原样保留（可填任意字符、区分大小写）；1～CODE_MAX 个字符，不能有换行、制表符等控制字符。"""
    code = util.trim(raw)
    if not code or len(code) > CODE_MAX or any(unicodedata.category(c).startswith("C") for c in code):
        raise biz(ErrorCode.REPORT_RN_OPTION_CODE, max=CODE_MAX)
    return code


def seq(location: str | None, year: int | None, week: int | None) -> dict:
    """某位置某年某周已排到的流水号（页面改了年 / 周时预览下一个名称用，不占号）。"""
    loc = util.trim(location)
    y = (year or 0) + 2000 if 0 <= (year or 0) < 100 else int(year or 0)
    last = db.scalar(
        "SELECT last_no FROM rpt_rn_seq WHERE location = %s AND year_no = %s AND week_no = %s", loc, y, week or 0
    )
    return {"location": loc, "year": y, "week": week or 0, "last_no": int(last or 0)}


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
    """页面下拉与预览：可登记的组织（各带当前周、年）、工厂位置、模式类型、产品文件类型、
    当前周各位置已排到的流水号（预览下一个名称用，不占号）、已有记录的年份（筛选用）。"""
    _ensure_defaults()
    facs = []
    weeks: set[tuple[int, int]] = set()
    for f in _factories(cu):
        y, w = week_of(int(f["tz_offset_min"]))
        weeks.add((y, w))
        facs.append({"code": f["factory_code"], "name": f["factory_name"], "year": y, "week": w})
    seq = []
    for y, w in sorted(weeks):
        for r in db.all("SELECT location, last_no FROM rpt_rn_seq WHERE year_no = %s AND week_no = %s", y, w):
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
        "years": [int(y) for y in db.column("SELECT DISTINCT year_no FROM rpt_rn_report ORDER BY year_no DESC")],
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


def _row_json(r: dict) -> dict:
    return {
        "id": r["id"],
        "report_name": r["report_name"],
        "serial_no": r["serial_no"],
        "factory_code": r["factory_code"],
        "factory_name": r["factory_name"],
        "location": r["location"],
        "file_type": r["file_type"],
        "mode_type": r["mode_type"],
        "week": r["week_no"],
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


def _use_option(cu: CurrentUser, kind: str, raw: str | None, default: str | None = None) -> str:
    """生成时用到的选项：下拉选的或直接输入的（原样保留）。已有且启用 → 用；已停用 → 报错；
    还没有 → 校验后自动加进下拉（留痕迹），再用。"""
    code = _code(util.trim(raw) or default)
    r = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s", kind, code)
    if r is None:
        try:
            add_option(cu, kind, code, via="生成时输入")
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
    """重复提交：同一幂等键已生成的那一批（按流水号；已删除的也算，不再生成）。"""
    like = key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "#%"
    return db.all(
        "SELECT * FROM rpt_rn_report WHERE idem_key = %s OR idem_key LIKE %s ORDER BY serial_no, id", key, like
    )


def create(cu: CurrentUser, body: dict) -> dict:
    """生成报告名称（可批量）：校验组织、位置、模式、数量 → 「位置 + 年 + 周」的计数器一次加 n（行锁）→ 写 n 条记录
    （一个事务）。返回 {items, duplicate}：items 按流水号排列；duplicate 为重复提交（返回原来那一批，不再排号）。"""
    code = util.trim(body.get("factory_code"))
    fac = next((f for f in _factories(cu) if f["factory_code"] == code), None)
    if fac is None:
        raise biz(ErrorCode.REPORT_RN_FACTORY, factory=util.cut(code, 40) or "—")
    qty = _qty(body.get("qty"))
    yw = _year_week(body)
    key = _idem(body.get("idem_key"))
    _ensure_defaults()
    location = _use_option(cu, LOCATION, body.get("location"))
    file_type = _use_option(cu, FILE, body.get("file_type"), FILE_TYPE)
    mode = _use_option(cu, MODE, body.get("mode_type"))
    try:
        return _create(cu, fac, location, file_type, mode, qty, key, yw)
    except Exception as e:
        # 两个相同的请求同时到：后一个在幂等键上撞了，返回先到的那一批
        if is_duplicate(e):
            again = _same_batch(key)
            if again:
                return {"items": [_row_json(r) for r in again], "duplicate": True}
        raise


def _create(
    cu: CurrentUser,
    fac: dict,
    location: str,
    file_type: str,
    mode: str,
    qty: int,
    key: str,
    yw: tuple[int, int] | None,
) -> dict:
    with db.tx():
        same = _same_batch(key)
        if same:
            return {"items": [_row_json(r) for r in same], "duplicate": True}
        now = util.now()
        cur_year, cur_week = week_of(int(fac["tz_offset_min"]), now)
        year, week = yw or (cur_year, cur_week)
        manual = (year, week) != (cur_year, cur_week)
        # 计数器加 n：一条语句建行或加 n，直接拿到这一行的排他锁（到事务结束）。
        # 不用「INSERT IGNORE + SELECT FOR UPDATE」：并发时先拿共享锁再升级排他锁会互相死锁
        db.exec(
            "INSERT INTO rpt_rn_seq(location, year_no, week_no, last_no, updated_at) VALUES (%s,%s,%s,%s,%s) "
            "ON DUPLICATE KEY UPDATE last_no = last_no + %s, updated_at = %s",
            location,
            year,
            week,
            qty,
            now,
            qty,
            now,
        )
        last = int(
            db.scalar(
                "SELECT last_no FROM rpt_rn_seq WHERE location = %s AND year_no = %s AND week_no = %s",
                location,
                year,
                week,
            )
        )
        serials = list(range(last - qty + 1, last + 1))
        names = [build_name(location, file_type, mode, week, year, n) for n in serials]
        if len(names[-1]) > NAME_MAX:
            # 事务回滚，计数器不动
            raise biz(ErrorCode.REPORT_RN_NAME_LONG, name=names[-1], max=NAME_MAX)
        marks = ",".join(["%s"] * qty)
        hit = db.scalar(f"SELECT report_name FROM rpt_rn_report WHERE report_name IN ({marks}) LIMIT 1", *names)
        if hit is not None:
            raise biz(ErrorCode.REPORT_RN_NAME_DUP, name=hit)
        keys = _idem_keys(key, qty)
        fac_name = util.cut(fac["factory_name"] or "", 128)
        op_name = util.cut(cu.name or "", 64)
        rows = [
            (name, fac["factory_code"], fac_name, location, file_type, mode, year, week, n, VALID, k)
            + (cu.emp_no, op_name, now)
            for name, n, k in zip(names, serials, keys, strict=True)
        ]
        try:
            db.exec_many(
                "INSERT INTO rpt_rn_report(report_name, factory_code, factory_name, location, file_type, mode_type, "
                "year_no, week_no, serial_no, status, idem_key, created_by, created_name, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                rows,
            )
        except Exception as e:
            if is_duplicate(e) and "uk_rpt_rn_idem" not in str(e):
                raise biz(ErrorCode.REPORT_RN_NAME_DUP, name=names[0]) from None
            raise
        span = names[0] if qty == 1 else f"{names[0]} ～ {names[-1]}"
        audit.record(
            cu,
            audit.entry(audit.REPORT_RN_CREATE)
            .factory(fac["factory_code"])
            .range(names[0], names[-1])
            .count(qty)
            .batch(str(serials[0]) if qty == 1 else f"{serials[0]}-{serials[-1]}")
            .request(key)
            .info(
                f"生成报告名称 {span}（共 {qty} 个；{location} 第 {week} 周 / {year} 年"
                + (f"，手动指定年周，当周为第 {cur_week} 周 / {cur_year} 年" if manual else "")
                + f"，{fac['factory_name'] or fac['factory_code']}）"
            ),
        )
        out = db.all(f"SELECT * FROM rpt_rn_report WHERE idem_key IN ({marks}) ORDER BY serial_no", *keys)
    return {"items": [_row_json(r) for r in out], "duplicate": False}


def delete(cu: CurrentUser, ids: list[int] | None) -> dict:
    """删除（可批量）：打删除标记，页面、查询、导出不再显示；名称与流水号不回收（下一个照常接着排，名称永不重复）。
    已被别人删掉的跳过（不报错）；一条都没删成时报 REPORT_RN_NOT_FOUND。每删一条记一条操作痕迹（与删除同一事务）。"""
    want = sorted({int(i) for i in ids or []})
    if not want or len(want) > DELETE_MAX:
        raise biz(ErrorCode.REPORT_RN_DELETE_COUNT, max=DELETE_MAX)
    with db.tx():
        rows = db.all(
            f"SELECT * FROM rpt_rn_report WHERE id IN ({','.join(['%s'] * len(want))}) AND status = %s "
            "ORDER BY id FOR UPDATE",
            *want,
            VALID,
        )
        if not rows:
            raise biz(ErrorCode.REPORT_RN_NOT_FOUND)
        got = [r["id"] for r in rows]
        db.exec(
            "UPDATE rpt_rn_report SET status = %s, voided_by = %s, voided_name = %s, voided_at = %s "
            f"WHERE id IN ({','.join(['%s'] * len(got))})",
            DELETED,
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
            *got,
        )
        for r in rows:
            audit.record(
                cu,
                audit.entry(audit.REPORT_RN_DELETE)
                .factory(r["factory_code"])
                .range(r["report_name"], r["report_name"])
                .count(1)
                .info(f"删除报告名称 {r['report_name']}（名称与流水号不回收）"),
            )
    return {"deleted": len(rows), "skipped": len(want) - len(rows), "names": [r["report_name"] for r in rows]}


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
            r["week_no"],
            f"{r['year_no'] % 100:02d}",
            r["serial_no"],
            r["report_name"],
            f"{r['created_name']}（{r['created_by']}）" if r["created_name"] else r["created_by"],
            _local(r["created_at"], tz_offset_min),
        ]


def export(f: Filter, tz_offset_min: int) -> Iterator[bytes]:
    """导出 xlsx：按当前筛选，按创建先后排列（序号从 1 起）；创建时间按账户时区。"""
    return files.xlsx_bytes("报告命名排号", EXPORT_HEADERS, _export_rows(f, tz_offset_min))
