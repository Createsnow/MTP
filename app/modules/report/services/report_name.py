"""登记管理 · 报告命名排号（2026-12-18，按需求表「数据报告命名排号」）：给电子档测试报告排名称。

- 名称 = 工厂位置-产品文件类型-模式类型-周-年-周流水号，如 AD-ENT-SM-51-26-1：
  工厂位置（下拉，可自定义：AD / 81 / 82 …）、模式类型（文员下拉：SM / MM …）由页面选；
  产品文件类型固定 ENT；周、年取「组织」时区的当天（ISO 周，年取 ISO 周所属年的后 2 位）；
  周流水号按「工厂位置 + 年 + 周」各自从 1 起、系统自增，每周从 1 开始（与模式类型、组织无关）。
- 名称不可重复：流水号在计数器行锁内自增（rpt_rn_seq FOR UPDATE，同一位置同一周串行、不同位置 / 不同周互不阻塞），
  唯一键 (report_name)、(location, year_no, week_no, serial_no) 是最后一道闸。
- 幂等：页面每次提交带 idem_key，重复提交（连点、网络重试）返回原记录，不会多排一个号。
- 作废：只标记作废（不删行），名称和流水号不回收、不再使用（保证名称不重复，已发出的名称不会被别的报告占用）。
- 组织：登录账户的授权组织（系统管理员为全部已启用组织）；只绑一个组织时页面自动带出。
  创建人 / 创建时间取登录态与服务器时间（需求表的「填写人-厂区」列不要，2026-12-18 确认）。
- 下拉选项（rpt_rn_option）：所有页面账户都可新增、停用 / 启用（只增不删）；
  停用的不能再新增，已登记的照常显示、筛选。
- 所有页面账户都可查看全部记录（不按授权组织过滤，可按组织筛选）。每次写都留操作痕迹（sn_audit，与写入同一事务）。
  与号池、MES 接口无关：不读写 SN 的表。
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate
from app.platform import audit, files

#: 产品文件类型（需求表：固定）
FILE_TYPE = "ENT"
LOCATION, MODE = "location", "mode"
KINDS = {LOCATION: "工厂位置", MODE: "模式类型"}
#: 选项值：大写字母、数字，1～8 位（写进报告名称，不能带「-」）
CODE_MAX = 8
CODE_RE = re.compile(rf"^[A-Z0-9]{{1,{CODE_MAX}}}$")
IDEM_MAX = 64
VALID, VOIDED = 1, 0

EXPORT_HEADERS = [
    "序号",
    "周流水号",
    "电子档测试报告名称",
    "创建人",
    "创建时间",
    "组织",
    "工厂位置",
    "产品文件类型",
    "模式类型",
    "周",
    "年",
    "状态",
]


def build_name(location: str, file_type: str, mode: str, week: int, year: int, serial: int) -> str:
    """报告名称：位置-文件类型-模式-周-年（后 2 位）-流水号（周、流水号不补零，与需求表的公式一致）。"""
    return f"{location}-{file_type}-{mode}-{week}-{year % 100:02d}-{serial}"


def week_of(tz_offset_min: int, t: datetime | None = None) -> tuple[int, int]:
    """组织时区的当天所在的 ISO 周：(年, 周)。跨年那几天按 ISO 规则归到所属的年（如 2027-01-01 属 2026 年第 53 周）。"""
    d = ((t or util.now()) + timedelta(minutes=tz_offset_min)).date()
    y, w, _ = d.isocalendar()
    return y, w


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
    #: 含已作废（默认只看有效的）
    with_voided: bool = False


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
    if not f.with_voided:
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
        "status": "valid" if r["status"] == VALID else "voided",
        "created_by": r["created_by"],
        "created_name": r["created_name"],
        "created_at": util.fmt(r["created_at"]),
        "voided_by": r["voided_by"],
        "voided_name": r["voided_name"],
        "voided_at": util.fmt(r["voided_at"]),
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


def _enabled_option(kind: str, raw: str | None) -> str:
    code = util.trim(raw).upper()
    r = db.one("SELECT enabled FROM rpt_rn_option WHERE kind = %s AND code = %s", kind, code)
    if r is None or not r["enabled"]:
        raise biz(ErrorCode.REPORT_RN_OPTION, value=util.cut(code, 20) or "—")
    return code


def create(cu: CurrentUser, body: dict) -> dict:
    """新增一个报告名称：校验组织、位置、模式 → 锁「位置 + 年 + 周」的计数器行 → 流水号 + 1 → 写记录（一个事务）。
    返回 {item, duplicate}：duplicate 为重复提交（返回原记录，不再排号）。"""
    code = util.trim(body.get("factory_code"))
    fac = next((f for f in _factories(cu) if f["factory_code"] == code), None)
    if fac is None:
        raise biz(ErrorCode.REPORT_RN_FACTORY, factory=util.cut(code, 40) or "—")
    location = _enabled_option(LOCATION, body.get("location"))
    mode = _enabled_option(MODE, body.get("mode_type"))
    key = _idem(body.get("idem_key"))
    try:
        return _create(cu, fac, location, mode, key)
    except Exception as e:
        # 两个相同的请求同时到：后一个在幂等键上撞了，返回先到的那个
        if is_duplicate(e):
            again = db.one("SELECT * FROM rpt_rn_report WHERE idem_key = %s", key)
            if again is not None:
                return {"item": _row_json(again), "duplicate": True}
        raise


def _create(cu: CurrentUser, fac: dict, location: str, mode: str, key: str) -> dict:
    with db.tx():
        same = db.one("SELECT * FROM rpt_rn_report WHERE idem_key = %s", key)
        if same is not None:
            return {"item": _row_json(same), "duplicate": True}
        now = util.now()
        year, week = week_of(int(fac["tz_offset_min"]), now)
        # 计数器加一：一条语句建行或加一，直接拿到这一行的排他锁（到事务结束）。
        # 不用「INSERT IGNORE + SELECT FOR UPDATE」：并发时先拿共享锁再升级排他锁会互相死锁
        db.exec(
            "INSERT INTO rpt_rn_seq(location, year_no, week_no, last_no, updated_at) VALUES (%s,%s,%s,1,%s) "
            "ON DUPLICATE KEY UPDATE last_no = last_no + 1, updated_at = %s",
            location,
            year,
            week,
            now,
            now,
        )
        serial = int(
            db.scalar(
                "SELECT last_no FROM rpt_rn_seq WHERE location = %s AND year_no = %s AND week_no = %s",
                location,
                year,
                week,
            )
        )
        name = build_name(location, FILE_TYPE, mode, week, year, serial)
        if db.exists("SELECT 1 FROM rpt_rn_report WHERE report_name = %s", name):
            raise biz(ErrorCode.REPORT_RN_NAME_DUP, name=name)
        try:
            new_id = db.insert(
                "INSERT INTO rpt_rn_report(report_name, factory_code, factory_name, location, file_type, mode_type, "
                "year_no, week_no, serial_no, status, idem_key, created_by, created_name, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                name,
                fac["factory_code"],
                util.cut(fac["factory_name"] or "", 128),
                location,
                FILE_TYPE,
                mode,
                year,
                week,
                serial,
                VALID,
                key,
                cu.emp_no,
                util.cut(cu.name or "", 64),
                now,
            )
        except Exception as e:
            if is_duplicate(e) and "uk_rpt_rn_idem" not in str(e):
                raise biz(ErrorCode.REPORT_RN_NAME_DUP, name=name) from None
            raise
        audit.record(
            cu,
            audit.entry(audit.REPORT_RN_CREATE)
            .factory(fac["factory_code"])
            .range(name, name)
            .count(1)
            .batch(str(serial))
            .request(key)
            .info(
                f"新增报告名称 {name}（{location} 第 {week} 周 / {year} 年 第 {serial} 号，"
                f"{fac['factory_name'] or fac['factory_code']}）"
            ),
        )
        row = db.one("SELECT * FROM rpt_rn_report WHERE id = %s", new_id)
    return {"item": _row_json(row), "duplicate": False}


def void(cu: CurrentUser, rid: int) -> dict:
    """作废：只标记，名称与流水号不回收（下一个照常接着排，名称永不重复）。"""
    with db.tx():
        r = db.one("SELECT * FROM rpt_rn_report WHERE id = %s FOR UPDATE", rid)
        if r is None or r["status"] != VALID:
            raise biz(ErrorCode.REPORT_RN_NOT_FOUND)
        db.exec(
            "UPDATE rpt_rn_report SET status = %s, voided_by = %s, voided_name = %s, voided_at = %s WHERE id = %s",
            VOIDED,
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
            rid,
        )
        audit.record(
            cu,
            audit.entry(audit.REPORT_RN_VOID)
            .factory(r["factory_code"])
            .range(r["report_name"], r["report_name"])
            .count(1)
            .status("有效", "已作废")
            .info(f"作废报告名称 {r['report_name']}（名称与流水号不回收）"),
        )
        r = db.one("SELECT * FROM rpt_rn_report WHERE id = %s", rid)
    return _row_json(r)


def _kind(v: str | None) -> str:
    k = util.trim(v)
    if k not in KINDS:
        raise biz(ErrorCode.VALIDATION, detail="kind")
    return k


def add_option(cu: CurrentUser, kind_raw: str | None, code_raw: str | None) -> dict:
    """新增下拉选项（所有页面账户）：排在同类的最后。"""
    kind = _kind(kind_raw)
    code = util.trim(code_raw).upper()
    if not CODE_RE.match(code):
        raise biz(ErrorCode.REPORT_RN_OPTION_CODE, max=CODE_MAX)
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
        audit.record(cu, audit.entry(audit.REPORT_RN_OPTION).info(f"报告命名排号：新增{KINDS[kind]} {code}"))
    return {"kind": kind, "code": code, "enabled": True}


def set_option(cu: CurrentUser, kind_raw: str | None, code_raw: str | None, enabled: bool) -> dict:
    """停用 / 启用下拉选项（所有页面账户）；已是目标状态时不改、不记痕迹。"""
    kind = _kind(kind_raw)
    code = util.trim(code_raw).upper()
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
            r["serial_no"],
            r["report_name"],
            f"{r['created_name']}（{r['created_by']}）" if r["created_name"] else r["created_by"],
            _local(r["created_at"], tz_offset_min),
            r["factory_name"] or r["factory_code"],
            r["location"],
            r["file_type"],
            r["mode_type"],
            r["week_no"],
            f"{r['year_no'] % 100:02d}",
            "有效" if r["status"] == VALID else "已作废",
        ]


def export(f: Filter, tz_offset_min: int) -> Iterator[bytes]:
    """导出 xlsx：按当前筛选，按创建先后排列（序号从 1 起）；创建时间按账户时区。"""
    return files.xlsx_bytes("报告命名排号", EXPORT_HEADERS, _export_rows(f, tz_offset_min))
