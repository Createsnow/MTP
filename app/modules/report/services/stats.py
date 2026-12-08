"""SN 报表（报表管理，只读）：所有页面账户都可看全部生产组织（不按授权组织过滤），可按生产组织筛选。

一张表，一个物料行一行：生产组织、PI、生产订单、ERP行号、料号、项次、SN 数量（生成 + 导入）、所在单据的生成批次数、
最近生成时间。

- SN 数量 = 现在挂在这个物料行下的号：本系统生成的（sn_line_count.gen_count，与生产订单页、SN 生成页物料行的
  「已生成」同一口径，删号、转出后减少，转入后增加）+ SN 导入的（还在的导入号，按号现在所在的单据与行号）。
- 生成批次数、最近生成时间按单据算（同一单据的各物料行相同）：一个批次 = 生成页成功执行一次「生成」
  （sn_gen_job.status = SUCCESS，失败、取消不算）且计划里有这张单据；只有导入号的单据没有生成时间。
- 排序（默认、唯一）：按 PI 的最近生成时间（PI 下各单据最近生成时间中最晚的）从近到远，同一 PI 内单据按最近生成时间
  从近到远，再按 ERP 行号；没有生成时间的排在后面。
- 生成日期筛选按单据的最近生成时间（账户时区）。
- PI、生产组织、料号、项次取订单快照（项次以页面填写的为准，同 SN 生成页）；单据已离开快照的取已出号单据台账
  与号上的值。
- 只读生成任务、物料行计数与导入记录，不对号池全表汇总。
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


#: 物料行（单据 + 行号）上现有的号：本系统生成的（物料行计数）+ 还在的导入号（按号现在所在的单据、导入记录的当前行号）
_LINE_KEYS = (
    "SELECT bill_no, seq, SUM(g) gen_qty, SUM(i) imp_qty FROM ("
    "SELECT bill_no, seq, gen_count g, 0 i FROM sn_line_count WHERE gen_count > 0 "
    "UNION ALL SELECT s.bill_no, im.cur_bill_seq, 0, COUNT(*) FROM sn_import_item im "
    "JOIN sn_item s ON s.seq_pi_no = '' AND s.seq_dec = im.id AND s.origin = 'IMPORT' "
    "WHERE im.deleted_at IS NULL GROUP BY s.bill_no, im.cur_bill_seq"
    ") u GROUP BY bill_no, seq"
)

#: 单据的生成批次数与最近生成时间：成功的生成任务，计划里有这张单据（JSON_TABLE 的字符列按 utf8mb4_bin，
#: 与各业务表的编码列比较不报排序规则冲突）
_BILL_GEN = (
    "SELECT t.bill_no, COUNT(DISTINCT j.id) batches, MAX(j.created_at) last_at FROM sn_gen_job j CROSS JOIN "
    "JSON_TABLE(j.plan_json, '$.items[*]' COLUMNS ("
    "bill_no VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.bill_no')) t "
    "WHERE j.status = 'SUCCESS' AND t.bill_no IS NOT NULL GROUP BY t.bill_no"
)

_LINES = (
    "SELECT k.bill_no, k.seq, k.gen_qty, k.imp_qty, "
    "COALESCE(m.pi, l.pi, '') pi_no, COALESCE(m.org_code, l.org_code, '') org_code, "
    "COALESCE(m.org_name, l.org_name, '') org_name, "
    "COALESCE(m.material_code, c.material_code, '') material_code, "
    # 项次：页面填写的（物料没变时）优先，其次金蝶值（与工单模块 orders.effective_attach 同一口径）
    "CASE WHEN fa.manual_value IS NOT NULL AND fa.material_code = COALESCE(m.material_code, c.material_code, '') "
    "THEN fa.manual_value ELSE COALESCE(m.attach_no, '') END attach_no, "
    "m.bill_no IS NULL gone, COALESCE(g.batches, 0) batches, g.last_at "
    f"FROM ({_LINE_KEYS}) k "
    "LEFT JOIN sn_prd_mo m ON m.bill_no = k.bill_no AND m.seq = k.seq "
    "LEFT JOIN sn_bill_ledger l ON l.bill_no = k.bill_no "
    "LEFT JOIN sn_line_count c ON c.bill_no = k.bill_no AND c.seq = k.seq "
    "LEFT JOIN sn_line_fill fa ON fa.bill_no = k.bill_no AND fa.seq = k.seq AND fa.kind = 'ATTACH' "
    f"LEFT JOIN ({_BILL_GEN}) g ON g.bill_no = k.bill_no"
)

#: PI 的最近生成时间 = PI 下各单据最近生成时间中最晚的（筛选前算，按单据、料号筛选时 PI 的先后不变）
_ROWS = f"SELECT x.*, MAX(x.last_at) OVER (PARTITION BY x.pi_no) pi_last FROM ({_LINES}) x"

#: 最近生成的 PI 在前；同一 PI 内最近生成的单据在前，再按行号；没有生成时间（只有导入号）的在后
_ORDER = "pi_last IS NULL, pi_last DESC, pi_no, last_at IS NULL, last_at DESC, bill_no, seq"


def _sql(f: Filter) -> tuple[str, list]:
    outer, args = " WHERE 1=1", []
    if util.trim(f.factory_code):
        outer += " AND d.org_code = %s"
        args.append(util.trim(f.factory_code))
    for col, v in (("d.pi_no", f.pi), ("d.bill_no", f.bill_no), ("d.material_code", f.material)):
        v = util.trim(v)
        if v:
            outer += f" AND {col} LIKE %s"
            args.append(util.like_any(v))
    rng = _day_range(f)
    if rng:
        outer += " AND d.last_at >= %s AND d.last_at < %s"
        args += list(rng)
    return f"SELECT * FROM ({_ROWS}) d{outer}", args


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


def _row(r: dict, names: dict[str, str]) -> dict:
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
        "batches": int(r["batches"] or 0),
        "last_at": util.jv(r["last_at"]),
        "gone": bool(r["gone"]),
    }


def report(f: Filter, page: util.Page) -> dict:
    sql, args = _sql(f)
    sums = db.one(f"SELECT COUNT(*) n, SUM(gen_qty) g, SUM(imp_qty) i, COUNT(DISTINCT pi_no) p FROM ({sql}) s", *args)
    rows = db.all(f"{sql} ORDER BY {_ORDER} LIMIT %s, %s", *args, page.offset, page.size)
    _gone_attach(rows)
    names = factory_names()
    out = util.page_result([_row(r, names) for r in rows], int(sums["n"] or 0), page)
    g, i = int(sums["g"] or 0), int(sums["i"] or 0)
    out["sum"] = {"lines": int(sums["n"] or 0), "pis": int(sums["p"] or 0), "gen_qty": g, "imp_qty": i, "sn_qty": g + i}
    return out


def _local(v: datetime | None, off: int) -> str | None:
    return None if v is None else (v + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def report_export(f: Filter) -> Iterator[bytes]:
    sql, args = _sql(f)
    names = factory_names()

    def rows() -> Iterator[list]:
        data = db.all(f"{sql} ORDER BY {_ORDER} LIMIT %s", *args, EXPORT_MAX)
        _gone_attach(data)
        for r in data:
            x = _row(r, names)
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
                x["batches"],
                _local(r["last_at"], f.tz_offset_min),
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
        "生成批次数",
        "最近生成时间",
    ]
    return files.xlsx_bytes("SN报表", headers, rows())


def export_check(f: Filter) -> dict:
    sql, args = _sql(f)
    n = int(db.scalar(f"SELECT COUNT(*) FROM ({sql}) s", *args) or 0)
    return {"limit": EXPORT_MAX, "truncated": n > EXPORT_MAX, "rows": min(n, EXPORT_MAX)}
