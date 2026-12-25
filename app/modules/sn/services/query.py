"""SN 查询与导出（F-18）。只读；按账户可看范围过滤；按条件分页读取，不把全部号装入内存。

SN 明细：PI、单据编号按部分字符查（包含所输字符即可，区分大小写，见 _contains）；生产组织、客户、物料、米数、状态、
完整 SN 精确筛选；另可按流水范围查（须填 PI，此时 PI 按完整 PI 精确匹配；起止可填流水号或完整 SN，两端都含；
只查本 PI 自己生成的流水；附小计）。普通操作员「同一 PI 各组织」只读查看时 PI 也按完整 PI 精确匹配（只放开这一张 PI）。
页面只列号本身的信息（流水、PI、单据、物料、米数、客户、生产组织、状态、生成 / 分配时间），
不列交付方式、交付批次、推送类型等交付业务信息（交付批次在「交付批次」页签看；导出列同 SN 导出，不变）。
生产组织：已分配的号取号上的组织；待分配的号还没有（号上为空），取所在单据的组织（已出号单据台账），
列表、导出、组织筛选与可看范围都按这一口径（同 factories.item_scope_sql）。
列表按 PI、附件项次从小到大排（附件项次按数字比，见 ATTACH_ORDER），同 PI 同项次按单据、序号、流水
（查流水范围时按流水）；导出行顺序不变（按号的先后，键集翻页）。
列表总数超过 10 万时只统计到 10 万并注明；导出默认最多 100 万行，超过只导出前 100 万行并提示。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace

from app.core import encoding as codec
from app.core import utils as util
from app.core.config import settings
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, marks
from app.modules.org.services import factories
from app.modules.sn.services import rules, sn_import, sn_sheet
from app.platform import files

COUNT_CAP = 100_000

#: PI、单据编号部分字符查询：先从单据汇总取出包含所输字符的 PI / 单据编号，不超过这么多个时按索引查号池；
#: 超过时（如只输了一两个字符、命中很多单据）直接对号池按 LIKE 查（与不填条件时一样要扫整个号池）
MATCH_CAP = 1000

_ATTACH = "TRIM(i.attach_no)"
#: 列表按附件项次从小到大（SQL 里排好再分页）：与生成排号同一比较（generate.attach_order）——按数字比
#: （"2" 在 "10" 前，"01" 与 "1" 相同），不是数字的排在数字之后、按文字比；空的排最后（同分配页「已分配」明细）
ATTACH_ORDER = (
    f"{_ATTACH} = '', "
    f"{_ATTACH} NOT REGEXP '^[0-9]+([.][0-9]+)?$', "
    f"CASE WHEN {_ATTACH} REGEXP '^[0-9]+([.][0-9]+)?$' THEN CAST({_ATTACH} AS DECIMAL(65, 30)) ELSE 0 END, "
    f"{_ATTACH}"
)

COLS = (
    "i.id, i.sn, i.rule_version_id, i.seq_dec, i.seq_pi_no, i.pi_no, i.bill_no, i.bill_seq, i.material_code, "
    "i.length_text, i.customer_code, i.factory_code, i.status, i.suspend, i.created_at, i.attach_no, "
    "(SELECT s2.sn2 FROM sn_item_sub s2 WHERE s2.item_id = i.id) sn2"
)


@dataclass(frozen=True)
class Filter:
    factory_code: str | None = None
    customer_code: str | None = None
    pi_no: str | None = None
    bill_no: str | None = None
    material_code: str | None = None
    length: str | None = None
    status: str | None = None
    sn: str | None = None
    pi_all: bool = False
    seq_from: str | None = None
    seq_to: str | None = None

    @property
    def has_range(self) -> bool:
        return not (util.blank(self.seq_from) and util.blank(self.seq_to))


def with_code(f: Filter, code: str | None) -> Filter:
    """SN 查询页「完整 SN / 物料编码」共用一个框（code）：号池里有这个完整 SN（第一 SN 或双 SN 的第二 SN）就按 SN 查，
    否则按物料编码查，都是精确匹配。完整 SN 全局唯一，按 SN 查最多一枚，两项不会同时用；先按两个唯一索引判断，
    按 SN 查与原来一样快。只在 sn、material_code 都没给时生效（原参数照旧可用）；
    这里不按授权范围判断，范围仍由 _where 过滤。"""
    if util.blank(code) or not util.blank(f.sn) or f.material_code is not None:
        return f
    v = code.strip()
    hit = db.scalar(
        "SELECT 1 FROM sn_item WHERE sn = %s UNION ALL SELECT 1 FROM sn_item_sub WHERE sn2 = %s LIMIT 1", v, v
    )
    return replace(f, sn=v) if hit else replace(f, material_code=v)


@dataclass(frozen=True)
class Scope:
    """可读范围：factories = None 为全部；all_factories_of_pi = 只读查看同一 PI 在各组织的号。"""

    factories: tuple[str, ...] | None
    all_factories_of_pi: bool


def read_scope(cu: CurrentUser, factory: str | None, pi: str | None, pi_all: bool) -> Scope:
    """普通操作员切换为只读查看同一 PI 各组织的号：只限授权组织也有号的 PI（Q2）。"""
    if pi_all and cu.is_operator:
        if util.blank(pi):
            raise biz(ErrorCode.QUERY_PI_REQUIRED)
        fsql, fargs = factories.scope_sql(cu.factories)
        if not db.exists("SELECT EXISTS(SELECT 1 FROM sn_item WHERE pi_no = %s" + fsql + ")", pi.strip(), *fargs):
            raise biz(ErrorCode.QUERY_PI_NOT_OWNED, pi=pi.strip())
        return Scope(None, True)
    return Scope(cu.read_factories(factory), False)


def _seq_of(text: str, specs: list[codec.Spec], pi: str = "") -> int | None:
    """流水号（可省略左侧补位）或完整 SN → 十进制流水；按 PI 用过的规则版本逐个试。
    完整 SN 能按本 PI 两个以上不同前缀的规则反解时（前缀互为开头，2026-12-15 起允许）不猜，报
    QUERY_RANGE_AMBIGUOUS（号池里有这个号时按号池精确取，不走这里）。2026-12-16 起同一前缀下可以有几种流水格式：
    只给流水号、或完整 SN 按同一前缀的几种格式解出的流水不同时（如 0010 按十进制为 10、按十六进制为 16）也报它，
    请输入号池里存在的完整 SN。"""
    for s in specs:
        if _serial_fits(text, s):
            n = codec.decode_seq(text, s)
            if n is not None:
                other = [x for x in specs if _serial_fits(text, x) and codec.decode_seq(text, x) not in (None, n)]
                if other:
                    raise biz(ErrorCode.QUERY_RANGE_AMBIGUOUS, value=text, pi=pi, prefixes=_labels([s, *other]))
                return n
        hit = codec.parse(text, s)
        if hit is not None:
            both = sorted({x.prefix for x in specs if x.prefix != s.prefix and codec.parse(text, x) is not None})
            if both:
                raise biz(ErrorCode.QUERY_RANGE_AMBIGUOUS, value=text, pi=pi, prefixes="、".join([s.prefix, *both]))
            other = [x for x in specs if x.prefix == s.prefix and codec.parse(text, x) not in (None, hit)]
            if other:
                raise biz(ErrorCode.QUERY_RANGE_AMBIGUOUS, value=text, pi=pi, prefixes=_labels([s, *other]))
            return hit
    return None


def _serial_fits(text: str, s: codec.Spec) -> bool:
    return len(text) <= s.seq_len and all(c in s.charset for c in text)


def _labels(specs: list[codec.Spec]) -> str:
    """歧义提示里的前缀及流水格式（同一前缀几种格式时按格式区分），去重、按先后。"""
    out: list[str] = []
    for x in specs:
        t = f"{x.prefix}（{rules.serial_text(rules.serial_key(x))}）"
        if t not in out:
            out.append(t)
    return "、".join(out)


def seq_range(f: Filter) -> tuple[str, int | None, int | None, str | None] | None:
    """流水范围：(PI, 起流水, 止流水, 规则前缀)。一个 PI 可以有多个前缀（按单据选规则）：起止给的是号池里的完整 SN 时
    只查这个前缀的号（流水相同的别的前缀的号不算在范围内），两端是不同前缀的号时报 QUERY_RANGE_INVALID；
    只给流水号时前缀为 None（本 PI 各前缀里这段流水的号都算）。"""
    if not f.has_range:
        return None
    if util.blank(f.pi_no):
        raise biz(ErrorCode.QUERY_RANGE_PI_REQUIRED)
    pi = f.pi_no.strip()
    versions = db.column(
        "SELECT DISTINCT rule_version_id FROM sn_item WHERE seq_pi_no = %s ORDER BY rule_version_id DESC", pi
    )
    specs = [s for s in (rules.cached_spec(v) for v in versions) if s is not None]
    bounds: list[int | None] = []
    prefixes: list[str] = []
    for v in (f.seq_from, f.seq_to):
        if util.blank(v):
            bounds.append(None)
            continue
        # 完整 SN 先按号池精确取流水（上限自动突破后位数不同，带米数且没有分隔符时按规则反解可能有歧义）
        hit = db.one(
            "SELECT seq_dec, seq_prefix FROM sn_item WHERE sn = %s AND seq_pi_no = %s AND origin = 'GEN'", v.strip(), pi
        )
        n = None if hit is None else hit["seq_dec"]
        if hit is not None:
            if prefixes and prefixes[0] != hit["seq_prefix"]:
                raise biz(ErrorCode.QUERY_RANGE_INVALID, value=v.strip(), pi=pi)
            prefixes.append(hit["seq_prefix"])
        if n is None:
            n = _seq_of(v.strip(), specs, pi)
        if n is None:
            raise biz(ErrorCode.QUERY_RANGE_INVALID, value=v.strip(), pi=pi)
        bounds.append(n)
    lo, hi = bounds
    if lo is not None and hi is not None and lo > hi:
        raise biz(ErrorCode.QUERY_RANGE_REVERSED, start=f.seq_from.strip(), end=f.seq_to.strip())
    return pi, lo, hi, (prefixes[0] if prefixes else None)


def _contains(col: str, key: str, text: str) -> tuple[str, list]:
    """PI / 单据编号部分字符查询：号池里 col 包含 text（区分大小写，与 SN 分配页左侧单据列表的搜索同一口径）。

    号池按 PI、单据编号有索引，但「包含」用不上索引；先在单据汇总（sn_bill_stat，每个 PI + 单据 + 组织一行，
    比号池小几百倍）及其待重算标记（sn_bill_stat_dirty）里找出包含 text 的值——两张表合起来覆盖号池里全部
    （PI，单据），见 bill_stats 的不变式——再按索引 IN 查号池。命中超过 MATCH_CAP 个时直接对号池 LIKE。
    完整输入时命中的就是原来精确匹配的那些号（另加编号里包含它的其他 PI / 单据）。key 为两张汇总表里的同名列。"""
    like = util.like_any(text)
    vals = db.column(
        f"SELECT {key} FROM sn_bill_stat WHERE {key} LIKE %s "
        f"UNION SELECT {key} FROM sn_bill_stat_dirty WHERE {key} LIKE %s LIMIT %s",
        like,
        like,
        MATCH_CAP + 1,
    )
    if len(vals) > MATCH_CAP:
        return f" AND {col} LIKE %s", [like]
    if not vals:
        return " AND 1=0", []
    return f" AND {col} IN ({marks(len(vals))})", list(vals)


def _where(cu: CurrentUser, f: Filter) -> tuple[str, list, tuple | None]:
    sql = " WHERE 1=1"
    args: list = []
    # 生产组织筛选须在授权范围内（不选 = 全部授权的组织）
    sc = read_scope(cu, f.factory_code, f.pi_no, f.pi_all)
    if sc.all_factories_of_pi:
        sql += " AND i.factory_code IS NOT NULL"
    else:
        # 已分配的按号上的组织，待分配的（号上组织为空）按所在单据的组织
        fsql, fargs = factories.item_scope_sql(sc.factories, "i.")
        sql += fsql
        args += fargs
    for col, v in (
        ("i.customer_code", f.customer_code),
        ("i.length_text", f.length),
    ):
        if not util.blank(v):
            sql += f" AND {col} = %s"
            args.append(v.strip())
    # 流水范围按流水归属 PI 查（含已改 PI 转走的号），不再按当前 PI 过滤
    if not f.has_range and not util.blank(f.pi_no):
        if sc.all_factories_of_pi:
            # 同一 PI 各组织只读查看：read_scope 只核对了这一张 PI，须精确匹配，不能用部分字符带出别的 PI
            sql += " AND i.pi_no = %s"
            args.append(f.pi_no.strip())
        else:
            s_, a_ = _contains("i.pi_no", "pi_no", f.pi_no.strip())
            sql += s_
            args += a_
    if not util.blank(f.bill_no):
        s_, a_ = _contains("i.bill_no", "bill_no", f.bill_no.strip())
        sql += s_
        args += a_
    if not util.blank(f.sn):
        # 完整 SN：第一 SN，或双 SN 的第二 SN
        sql += " AND (i.sn = %s OR i.id = (SELECT s2.item_id FROM sn_item_sub s2 WHERE s2.sn2 = %s))"
        args += [f.sn.strip(), f.sn.strip()]
    if f.material_code is not None:
        sql += " AND i.material_code = %s"
        args.append(f.material_code.strip())
    if not util.blank(f.status):
        st = f.status.strip()
        if st == "SUSPENDED":
            sql += " AND i.suspend IS NOT NULL"
        elif st in util.SN_STATUSES:
            sql += " AND i.status = %s"
            args.append(st)
    rg = seq_range(f)
    if rg is not None:
        sql += " AND i.seq_pi_no = %s"
        args.append(rg[0])
        if rg[3] is not None:
            sql += " AND i.seq_prefix = %s"
            args.append(rg[3])
        for op, n in ((">=", rg[1]), ("<=", rg[2])):
            if n is not None:
                sql += f" AND i.seq_dec {op} %s"
                args.append(n)
    return sql, args, rg


@dataclass(frozen=True)
class BillInfo:
    #: 单据当前的 PI（快照，离开快照的取台账）：与号上 PI 不同的标「已改 PI」
    pi: dict[str, str]
    #: 单据的生产组织（已出号单据台账）：待分配的号（号上组织为空）列这个组织
    org: dict[str, str]


def _bill_info(bills: list[str]) -> BillInfo:
    if not bills:
        return BillInfo({}, {})
    ub = sorted(set(bills))
    pis: dict[str, str] = {}
    orgs: dict[str, str] = {}
    for r in db.all(f"SELECT bill_no, pi, org_code FROM sn_bill_ledger WHERE bill_no IN ({marks(len(ub))})", *ub):
        pis[r["bill_no"]] = r["pi"]
        if r["org_code"]:
            orgs[r["bill_no"]] = r["org_code"]
    for r in db.all(f"SELECT DISTINCT bill_no, pi FROM sn_prd_mo WHERE bill_no IN ({marks(len(ub))})", *ub):
        pis[r["bill_no"]] = r["pi"]
    return BillInfo(pis, orgs)


def view(r: dict, bills: BillInfo) -> dict:
    """列表一行；流水位数、进制、产品单位取号所用规则版本（产品单位从 SN 中截出，规则不带单位时为空）。
    生产组织：已分配的取号上的，待分配的取所在单据的组织。"""
    s = rules.cached_spec(r["rule_version_id"])
    imp = r.get("import")
    if imp is not None:
        # SN 导入的号：流水位数、进制、流水号、十进制流水、产品单位、当前行号取导入记录
        return {**_view(r, bills, s), **_import_view(imp)}
    return _view(r, bills, s)


def _import_view(d: dict) -> dict:
    return {
        "seq_len": int(d["seq_len"]),
        "base": int(d["seq_base"]),
        "unit": d["unit"] or "",
        "seq_text": d["serial_text"],
        "seq_dec": str(d["seq_dec"]),
        "bill_seq": int(d["cur_bill_seq"]),
    }


def _view(r: dict, bills: BillInfo, s) -> dict:
    return {
        "id": r["id"],
        "sn": r["sn"],
        # 双 SN：第二 SN（单 SN 为空）
        "sn2": r.get("sn2") or "",
        "seq_len": None if s is None else s.seq_len,
        "base": None if s is None else s.base,
        "unit": (None if s is None else codec.unit_of(r["sn"], s, r["length_text"], r.get("attach_no"))) or "",
        "seq_text": rules.seq_text(r["rule_version_id"], r["seq_dec"]),
        "seq_dec": util.seq_dec_text(r["seq_pi_no"], r["seq_dec"]),
        "seq_pi_no": r["seq_pi_no"],
        "pi_no": r["pi_no"],
        "bill_no": r["bill_no"],
        "bill_seq": r["bill_seq"],
        "material_code": r["material_code"],
        "attach_no": r["attach_no"],
        "length": r["length_text"],
        "customer_code": r["customer_code"],
        "factory_code": r["factory_code"] or bills.org.get(r["bill_no"]),
        "status": r["status"],
        "suspend": r["suspend"],
        "pi_changed": bills.pi.get(r["bill_no"], r["pi_no"]) != r["pi_no"],
        "transferred_in": util.transferred_in(r["seq_pi_no"], r["pi_no"]),
        "created_at": util.fmt(r["created_at"]),
    }


def _range_summary(sql: str, args: list, rg: tuple) -> dict:
    rows = db.all(f"SELECT i.status, COUNT(*) n FROM sn_item i{sql} GROUP BY i.status", *args)
    by_status = {r["status"]: int(r["n"]) for r in rows}
    found = sum(by_status.values())
    expected = None if rg[1] is None or rg[2] is None else rg[2] - rg[1] + 1
    if expected is not None and rg[3] is None:
        # 只给流水号、范围里有多个前缀的号（按单据选规则）时，应有枚数按前缀各算一段，不再给出「应有 / 缺少」
        n_prefix = db.scalar(f"SELECT COUNT(DISTINCT i.seq_prefix) FROM sn_item i{sql}", *args)
        if int(n_prefix or 0) > 1:
            expected = None
    return {
        "found": found,
        "expected": expected,
        "missing": None if expected is None else expected - found,
        "by_status": by_status,
    }


def _pi_window(f: Filter, sql: str, args: list, page: util.Page) -> tuple[str, list, int] | None:
    """没有 PI、单据、SN、流水范围这些能走索引的条件时（如进页不带条件），列表要对整个号池按 PI + 附件项次表达式
    排序后再取一页（300 万行约 5 秒，随号池线性变慢）。排序第一键是 PI，所以按 ix_item_claim 的 PI 顺序逐张数出
    本页落在哪几张 PI 里，只对这几张 PI 排序：返回（追加的 PI 区间条件，参数，新的 offset），结果与整池排序逐行相同。
    逐张数超过 PI_WINDOW_MAX 张（筛选后很稀疏、或翻得很深）时返回 None，照原样整池排序。"""
    if not (util.blank(f.pi_no) and util.blank(f.bill_no) and util.blank(f.sn) and not f.has_range):
        return None
    need = page.offset + page.size
    seen, skipped, lo, last = 0, 0, None, None
    for _ in range(PI_WINDOW_MAX):
        if last is None:
            pi = db.scalar("SELECT MIN(pi_no) FROM sn_item")
        else:
            pi = db.scalar("SELECT MIN(pi_no) FROM sn_item WHERE pi_no > %s", last)
        if pi is None:
            # 号池里的 PI 数完了：本页是最后一页（或已超出），不设上界
            return (" AND i.pi_no >= %s", [lo], page.offset - skipped) if lo is not None else None
        last = pi
        n = db.count(f"SELECT COUNT(*) FROM sn_item i{sql} AND i.pi_no = %s", *args, pi)
        if seen + n <= page.offset:
            skipped += n
        elif lo is None:
            lo = pi
        seen += n
        if seen >= need:
            return " AND i.pi_no >= %s AND i.pi_no <= %s", [lo, pi], page.offset - skipped
    return None


#: _pi_window 最多逐张数多少张 PI（每张约 1 毫秒），超出照原样整池排序
PI_WINDOW_MAX = 200


def list_items(cu: CurrentUser, f: Filter, page: util.Page) -> dict:
    sql, args, rg = _where(cu, f)
    total = db.count(f"SELECT COUNT(*) FROM (SELECT 1 FROM sn_item i{sql} LIMIT %s) c", *args, COUNT_CAP + 1)
    # 按 PI、附件项次从小到大；同 PI 同项次：查流水范围时按流水，否则按单据、序号、流水
    tail = "i.seq_pi_no, i.seq_dec, i.id" if rg is not None else "i.bill_no, i.bill_seq, i.seq_pi_no, i.seq_dec, i.id"
    order = f" ORDER BY i.pi_no, {ATTACH_ORDER}, {tail}"
    win = _pi_window(f, sql, args, page) if total else None
    if win is None:
        rows = db.all(f"SELECT {COLS} FROM sn_item i{sql}{order} LIMIT %s, %s", *args, page.offset, page.size)
    else:
        wsql, wargs, offset = win
        rows = db.all(f"SELECT {COLS} FROM sn_item i{sql}{wsql}{order} LIMIT %s, %s", *args, *wargs, offset, page.size)
    bi = _bill_info([r["bill_no"] for r in rows])
    out = util.page_capped([view(r, bi) for r in sn_import.with_details(rows)], total, page, COUNT_CAP)
    if rg is not None:
        out["range"] = _range_summary(sql, args, rg)
    return out


def export_check(cu: CurrentUser, f: Filter) -> dict:
    """导出前：行数是否超过上限（超过只导出前 N 行）。"""
    sql, args, _ = _where(cu, f)
    limit = settings.sn_export_limit
    total = db.count(f"SELECT COUNT(*) FROM (SELECT 1 FROM sn_item i{sql} LIMIT %s) c", *args, limit + 1)
    return {"limit": limit, "truncated": total > limit, "rows": min(total, limit)}


#: SN 查询导出的列（见 sn_sheet；SN 分配页「已分配」下载另有列，见 sn_export.FILE_HEADERS）
EXPORT_HEADERS = sn_sheet.HEADERS


def _export_rows(cu: CurrentUser, f: Filter) -> Iterator[list]:
    sql, args, _ = _where(cu, f)
    limit = settings.sn_export_limit
    last_id = 0
    no = 0
    while no < limit:
        page = db.all(
            f"SELECT {sn_sheet.QUERY_COLS} FROM {sn_sheet.QUERY_FROM}{sql} AND i.id > %s ORDER BY i.id LIMIT %s",
            *args,
            last_id,
            min(5000, limit - no),
        )
        if not page:
            return
        for r in sn_import.with_details(page):
            no += 1
            last_id = r["id"]
            yield sn_sheet.row(no, r)


def export(cu: CurrentUser, f: Filter) -> Iterator[bytes]:
    return files.xlsx_bytes("SN", EXPORT_HEADERS, _export_rows(cu, f))
