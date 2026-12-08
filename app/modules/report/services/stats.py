"""SN 生成报表（报表管理，只读）：所有页面账户都可看全部生产组织（不按授权组织过滤），可按生产组织筛选。

一、生成批次排行（rank）：按 PI 或按单据统计执行「生成」的批次数。
  - 一个批次 = 生成页点一次「生成」、成功完成的一个生成任务（sn_gen_job.status = SUCCESS，批次号 gen_batch）；
    失败、取消的不算。一个批次可含同一 PI 的多张单据，按单据统计时每张单据各算一次。
  - 枚数为生成时的枚数（之后删号、转移不回改，是生成的历史记录）；SN 导入的号不是生成，不在这里。
  - 生产组织取生成计划里物料行的组织（早先的计划没有时取已出号单据台账）。
  - 排序：批次数多的在前（排行），或按生成顺序（第一次生成早的在前）。
  - 只读生成任务表（每次生成一行），不读号池。

二、PI 订单生成明细（detail）：组织 + PI + 生产订单 + 料号 + 项次 + SN 数量，一个物料行一行。
  - SN 数量 = 现在挂在这个物料行下的号：本系统生成的（sn_line_count.gen_count，与生产订单页、SN 生成页物料行的
    「已生成」同一口径，删号、转出后减少，转入后增加）+ SN 导入的（还在的导入号，按号现在所在的单据与行号）。
  - PI、生产组织、料号、项次取订单快照（项次以页面填写的为准，同 SN 生成页）；单据已离开快照的取已出号单据台账
    与号上的值。
  - 只读物料行计数与导入记录，不对号池全表汇总。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.db.session import db
from app.platform import files

EXPORT_MAX = 200_000

#: 排序
BY_BATCHES = "batches"
BY_ORDER = "order"
#: 维度
DIM_PI = "pi"
DIM_BILL = "bill"


@dataclass(frozen=True)
class Filter:
    factory_code: str | None = None
    pi: str | None = None
    bill_no: str | None = None
    material: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    tz_offset_min: int = util.DEFAULT_TZ_OFFSET_MIN


def factory_names() -> dict[str, str]:
    return {
        r["factory_code"]: r["factory_name"] or "" for r in db.all("SELECT factory_code, factory_name FROM sn_factory")
    }


def _day_range(f: Filter) -> tuple[datetime, datetime] | None:
    if not (f.date_from or f.date_to):
        return None
    off = timedelta(minutes=f.tz_offset_min)
    frm = datetime.combine(f.date_from or date(2000, 1, 1), time()) - off
    to = datetime.combine((f.date_to or date(2999, 12, 30)) + timedelta(days=1), time()) - off
    if frm >= to:
        raise biz(ErrorCode.VALIDATION, detail="from > to")
    return frm, to


# ================================================================== 生成批次排行

#: 生成计划里的物料行（JSON_TABLE 的字符列按 utf8mb4_bin，与各业务表的编码列比较不报排序规则冲突）
_ITEMS = (
    "JSON_TABLE(j.plan_json, '$.items[*]' COLUMNS ("
    "bill_no VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.bill_no', "
    "org_code VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.org_code', "
    "qty BIGINT PATH '$.qty')) t"
)


def _job_bills(f: Filter) -> tuple[str, list]:
    """每个成功的生成批次 × 单据一行：批次 id、PI、单据、生产组织、枚数、生成时间。"""
    where, args = " WHERE j.status = 'SUCCESS'", []
    rng = _day_range(f)
    if rng:
        where += " AND j.created_at >= %s AND j.created_at < %s"
        args += list(rng)
    pi = util.trim(f.pi)
    if pi:
        where += " AND j.pi_no LIKE %s"
        args.append(util.like_any(pi))
    sql = (
        "SELECT j.id, j.pi_no, t.bill_no, COALESCE(NULLIF(MAX(t.org_code), ''), MAX(l.org_code), '') org_code, "
        "SUM(COALESCE(t.qty, 0)) qty, j.created_at at "
        f"FROM sn_gen_job j CROSS JOIN {_ITEMS} LEFT JOIN sn_bill_ledger l ON l.bill_no = t.bill_no"
        f"{where} GROUP BY j.id, j.pi_no, t.bill_no, j.created_at"
    )
    outer, oargs = " WHERE 1=1", []
    if util.trim(f.factory_code):
        outer += " AND x.org_code = %s"
        oargs.append(util.trim(f.factory_code))
    bill = util.trim(f.bill_no)
    if bill:
        outer += " AND x.bill_no LIKE %s"
        oargs.append(util.like_any(bill))
    return f"({sql}) x{outer}", [*args, *oargs]


def _rank_sql(f: Filter, dim: str, sort: str) -> tuple[str, list, str]:
    src, args = _job_bills(f)
    if dim == DIM_PI:
        select = (
            "SELECT x.pi_no, COUNT(DISTINCT x.id) batches, COUNT(DISTINCT x.bill_no) bills, SUM(x.qty) qty, "
            "GROUP_CONCAT(DISTINCT x.org_code ORDER BY x.org_code) orgs, MIN(x.at) first_at, MAX(x.at) last_at "
            f"FROM {src} GROUP BY x.pi_no"
        )
        tie = "pi_no"
    else:
        select = (
            "SELECT x.pi_no, x.bill_no, COUNT(*) batches, SUM(x.qty) qty, MAX(x.org_code) orgs, "
            f"MIN(x.at) first_at, MAX(x.at) last_at FROM {src} GROUP BY x.pi_no, x.bill_no"
        )
        tie = "pi_no, bill_no"
    order = f"first_at, {tie}" if sort == BY_ORDER else f"batches DESC, qty DESC, first_at, {tie}"
    return select, args, order


def _check(dim: str | None, sort: str | None) -> tuple[str, str]:
    dim = dim or DIM_BILL
    sort = sort or BY_BATCHES
    if dim not in (DIM_PI, DIM_BILL):
        raise biz(ErrorCode.VALIDATION, detail=f"dim={dim}")
    if sort not in (BY_BATCHES, BY_ORDER):
        raise biz(ErrorCode.VALIDATION, detail=f"sort={sort}")
    return dim, sort


def _rank_row(r: dict, no: int, names: dict[str, str]) -> dict:
    orgs = [o for o in (r["orgs"] or "").split(",") if o]
    return {
        "rank": no,
        "pi_no": r["pi_no"],
        "bill_no": r.get("bill_no"),
        "factory_codes": orgs,
        "factory_names": [names.get(o) or o for o in orgs],
        "batches": int(r["batches"] or 0),
        "bills": int(r["bills"]) if r.get("bills") is not None else None,
        "qty": int(r["qty"] or 0),
        "first_at": util.jv(r["first_at"]),
        "last_at": util.jv(r["last_at"]),
    }


def rank(f: Filter, dim: str | None, sort: str | None, page: util.Page) -> dict:
    dim, sort = _check(dim, sort)
    select, args, order = _rank_sql(f, dim, sort)
    total = int(db.scalar(f"SELECT COUNT(*) FROM ({select}) g", *args) or 0)
    rows = db.all(f"SELECT * FROM ({select}) g ORDER BY {order} LIMIT %s, %s", *args, page.offset, page.size)
    names = factory_names()
    out = util.page_result([_rank_row(r, page.offset + i + 1, names) for i, r in enumerate(rows)], total, page)
    src, sargs = _job_bills(f)
    sums = db.one(f"SELECT COUNT(DISTINCT x.id) batches, SUM(x.qty) qty FROM {src}", *sargs)
    out["sum"] = {"batches": int(sums["batches"] or 0), "qty": int(sums["qty"] or 0)}
    return out


def _local(v: datetime | None, off: int) -> str | None:
    return None if v is None else (v + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def rank_export(f: Filter, dim: str | None, sort: str | None) -> Iterator[bytes]:
    dim, sort = _check(dim, sort)
    select, args, order = _rank_sql(f, dim, sort)
    names = factory_names()

    def rows() -> Iterator[list]:
        for i, r in enumerate(db.all(f"SELECT * FROM ({select}) g ORDER BY {order} LIMIT %s", *args, EXPORT_MAX)):
            x = _rank_row(r, i + 1, names)
            org = "、".join(
                f"{n}（{c}）" if n != c else c for c, n in zip(x["factory_codes"], x["factory_names"], strict=True)
            )
            head = [x["rank"], org, x["pi_no"]] + ([x["bills"]] if dim == DIM_PI else [x["bill_no"]])
            yield [
                *head,
                x["batches"],
                x["qty"],
                _local(r["first_at"], f.tz_offset_min),
                _local(r["last_at"], f.tz_offset_min),
            ]

    third = "单据数" if dim == DIM_PI else "生产订单"
    headers = ["排名", "生产组织", "PI", third, "生成批次数", "生成枚数", "第一次生成", "最近一次生成"]
    return files.xlsx_bytes("生成批次排行", headers, rows())


# ================================================================== PI 订单生成明细

#: 物料行（单据 + 行号）上现有的号：本系统生成的（物料行计数）+ 还在的导入号（按号现在所在的单据、导入记录的当前行号）
_LINE_KEYS = (
    "SELECT bill_no, seq, SUM(g) gen_qty, SUM(i) imp_qty FROM ("
    "SELECT bill_no, seq, gen_count g, 0 i FROM sn_line_count WHERE gen_count > 0 "
    "UNION ALL SELECT s.bill_no, im.cur_bill_seq, 0, COUNT(*) FROM sn_import_item im "
    "JOIN sn_item s ON s.seq_pi_no = '' AND s.seq_dec = im.id AND s.origin = 'IMPORT' "
    "WHERE im.deleted_at IS NULL GROUP BY s.bill_no, im.cur_bill_seq"
    ") u GROUP BY bill_no, seq"
)

_DETAIL = (
    "SELECT k.bill_no, k.seq, k.gen_qty, k.imp_qty, "
    "COALESCE(m.pi, l.pi, '') pi_no, COALESCE(m.org_code, l.org_code, '') org_code, "
    "COALESCE(m.org_name, l.org_name, '') org_name, "
    "COALESCE(m.material_code, c.material_code, '') material_code, "
    # 项次：页面填写的（物料没变时）优先，其次金蝶值（与工单模块 orders.effective_attach 同一口径）
    "CASE WHEN fa.manual_value IS NOT NULL AND fa.material_code = COALESCE(m.material_code, c.material_code, '') "
    "THEN fa.manual_value ELSE COALESCE(m.attach_no, '') END attach_no, "
    "m.bill_no IS NULL gone "
    f"FROM ({_LINE_KEYS}) k "
    "LEFT JOIN sn_prd_mo m ON m.bill_no = k.bill_no AND m.seq = k.seq "
    "LEFT JOIN sn_bill_ledger l ON l.bill_no = k.bill_no "
    "LEFT JOIN sn_line_count c ON c.bill_no = k.bill_no AND c.seq = k.seq "
    "LEFT JOIN sn_line_fill fa ON fa.bill_no = k.bill_no AND fa.seq = k.seq AND fa.kind = 'ATTACH'"
)


def _detail_sql(f: Filter) -> tuple[str, list]:
    outer, args = " WHERE 1=1", []
    if util.trim(f.factory_code):
        outer += " AND d.org_code = %s"
        args.append(util.trim(f.factory_code))
    for col, v in (("d.pi_no", f.pi), ("d.bill_no", f.bill_no), ("d.material_code", f.material)):
        v = util.trim(v)
        if v:
            outer += f" AND {col} LIKE %s"
            args.append(util.like_any(v))
    return f"SELECT * FROM ({_DETAIL}) d{outer}", args


_DETAIL_ORDER = "org_code, pi_no, bill_no, seq"


def _gone_attach(rows: list[dict]) -> None:
    """已离开订单快照的物料行：项次取号上的（生成时写定）。"""
    keys = [(r["bill_no"], int(r["seq"])) for r in rows if r["gone"] and not r["attach_no"]]
    if not keys:
        return
    got: dict[tuple[str, int], str] = {}
    for i in range(0, len(keys), 500):
        part = keys[i : i + 500]
        cond = " OR ".join(["(bill_no = %s AND bill_seq = %s)"] * len(part))
        for r in db.all(
            f"SELECT bill_no, bill_seq, MAX(attach_no) a FROM sn_item WHERE {cond} GROUP BY bill_no, bill_seq",
            *[x for k in part for x in k],
        ):
            got[(r["bill_no"], int(r["bill_seq"]))] = r["a"] or ""
    for r in rows:
        if r["gone"] and not r["attach_no"]:
            r["attach_no"] = got.get((r["bill_no"], int(r["seq"])), "")


def _detail_row(r: dict, names: dict[str, str]) -> dict:
    gen, imp = int(r["gen_qty"] or 0), int(r["imp_qty"] or 0)
    return {
        "factory_code": r["org_code"],
        "factory_name": names.get(r["org_code"]) or r["org_name"] or r["org_code"],
        "pi_no": r["pi_no"],
        "bill_no": r["bill_no"],
        "seq": int(r["seq"]),
        "material_code": r["material_code"],
        "attach_no": r["attach_no"],
        "gen_qty": gen,
        "imp_qty": imp,
        "sn_qty": gen + imp,
        "gone": bool(r["gone"]),
    }


def detail(f: Filter, page: util.Page) -> dict:
    sql, args = _detail_sql(f)
    sums = db.one(f"SELECT COUNT(*) n, SUM(gen_qty) g, SUM(imp_qty) i, COUNT(DISTINCT pi_no) p FROM ({sql}) s", *args)
    rows = db.all(f"{sql} ORDER BY {_DETAIL_ORDER} LIMIT %s, %s", *args, page.offset, page.size)
    _gone_attach(rows)
    names = factory_names()
    out = util.page_result([_detail_row(r, names) for r in rows], int(sums["n"] or 0), page)
    g, i = int(sums["g"] or 0), int(sums["i"] or 0)
    out["sum"] = {"lines": int(sums["n"] or 0), "pis": int(sums["p"] or 0), "gen_qty": g, "imp_qty": i, "sn_qty": g + i}
    return out


def detail_export(f: Filter) -> Iterator[bytes]:
    sql, args = _detail_sql(f)
    names = factory_names()

    def rows() -> Iterator[list]:
        data = db.all(f"{sql} ORDER BY {_DETAIL_ORDER} LIMIT %s", *args, EXPORT_MAX)
        _gone_attach(data)
        for r in data:
            x = _detail_row(r, names)
            yield [
                x["factory_name"],
                x["factory_code"],
                x["pi_no"],
                x["bill_no"],
                x["seq"],
                x["material_code"],
                x["attach_no"],
                x["sn_qty"],
                x["gen_qty"],
                x["imp_qty"],
            ]

    headers = [
        "生产组织",
        "生产组织编号",
        "PI",
        "生产订单",
        "ERP行号",
        "料号",
        "项次",
        "SN数量",
        "其中生成",
        "其中导入",
    ]
    return files.xlsx_bytes("PI订单生成明细", headers, rows())


def export_check(kind: str, f: Filter, dim: str | None = None, sort: str | None = None) -> dict:
    if kind == "rank":
        select, args, _o = _rank_sql(f, *_check(dim, sort))
        n = int(db.scalar(f"SELECT COUNT(*) FROM ({select}) g", *args) or 0)
    else:
        sql, args = _detail_sql(f)
        n = int(db.scalar(f"SELECT COUNT(*) FROM ({sql}) s", *args) or 0)
    return {"limit": EXPORT_MAX, "truncated": n > EXPORT_MAX, "rows": min(n, EXPORT_MAX)}
