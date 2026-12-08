"""SN 报表（报表管理，只读）：执行订单批次数排行榜。所有页面账户都可看全部生产组织（不按授权组织过滤）。

一张表，一张生产订单（单据）一行：排名、生产组织、PI、生产订单、生成批次数、生成枚数、第一次 / 最近一次生成时间。

- 一个批次 = 生成页点一次「生成」、成功完成的一个生成任务（sn_gen_job.status = SUCCESS，批次号 gen_batch），且计划里有
  这张单据；失败、取消的不算。一个批次可含同一 PI 的多张单据，每张单据各算一次。
- 生成枚数为生成时的枚数（之后删号、转移不回改，是生成的历史记录）；SN 导入的号不是生成，不在这里。
- 生产组织取生成计划里物料行的组织（早先的计划没有时取已出号单据台账）。
- 排序（固定）：生成批次数多的在前；批次数相同的，按 PI 的最近生成时间（PI 下各单据最近一次生成中最晚的）从近到远，
  同一 PI 内按单据最近生成时间从近到远。
- 生成日期筛选：只统计该日期范围（账户时区）内的生成批次（即该时段的排行）。
- 只读生成任务表（每次生成一行），不读号池。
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


#: 生成计划里的物料行（JSON_TABLE 的字符列按 utf8mb4_bin，与各业务表的编码列比较不报排序规则冲突）
_ITEMS = (
    "JSON_TABLE(j.plan_json, '$.items[*]' COLUMNS ("
    "bill_no VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.bill_no', "
    "org_code VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.org_code', "
    "qty BIGINT PATH '$.qty')) t"
)


def _job_bills(f: Filter) -> tuple[str, list]:
    """每个成功的生成批次 × 单据一行：批次 id、PI、单据、生产组织、枚数、生成时间（已按筛选条件过滤）。"""
    where, args = " WHERE j.status = 'SUCCESS' AND t.bill_no IS NOT NULL", []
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


def _rank_sql(f: Filter) -> tuple[str, list]:
    """一张单据一行，带 PI 的最近生成时间 pi_last（PI 下各单据最近一次生成中最晚的，批次数相同时排序用）。"""
    src, args = _job_bills(f)
    bills = (
        "SELECT x.pi_no, x.bill_no, COUNT(*) batches, SUM(x.qty) qty, MAX(x.org_code) org_code, "
        f"MIN(x.at) first_at, MAX(x.at) last_at FROM {src} GROUP BY x.pi_no, x.bill_no"
    )
    return f"SELECT b.*, MAX(b.last_at) OVER (PARTITION BY b.pi_no) pi_last FROM ({bills}) b", args


#: 批次数多的在前；同数按 PI 最近生成时间从近到远，同一 PI 内按单据最近生成时间从近到远
_ORDER = "batches DESC, pi_last DESC, pi_no, last_at DESC, bill_no"


def _row(r: dict, no: int, names: dict[str, str]) -> dict:
    org = r["org_code"] or ""
    return {
        "rank": no,
        "factory_code": org,
        "factory_name": names.get(org) or org,
        "pi_no": r["pi_no"],
        "bill_no": r["bill_no"],
        "batches": int(r["batches"] or 0),
        "qty": int(r["qty"] or 0),
        "first_at": util.jv(r["first_at"]),
        "last_at": util.jv(r["last_at"]),
    }


def report(f: Filter, page: util.Page) -> dict:
    sql, args = _rank_sql(f)
    total = int(db.scalar(f"SELECT COUNT(*) FROM ({sql}) g", *args) or 0)
    rows = db.all(f"SELECT * FROM ({sql}) g ORDER BY {_ORDER} LIMIT %s, %s", *args, page.offset, page.size)
    names = factory_names()
    out = util.page_result([_row(r, page.offset + i + 1, names) for i, r in enumerate(rows)], total, page)
    src, sargs = _job_bills(f)
    sums = db.one(
        f"SELECT COUNT(DISTINCT x.id) batches, SUM(x.qty) qty, COUNT(DISTINCT x.pi_no) pis FROM {src}", *sargs
    )
    out["sum"] = {
        "bills": total,
        "pis": int(sums["pis"] or 0),
        "batches": int(sums["batches"] or 0),
        "qty": int(sums["qty"] or 0),
    }
    return out


def _local(v: datetime | None, off: int) -> str | None:
    return None if v is None else (v + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def report_export(f: Filter) -> Iterator[bytes]:
    sql, args = _rank_sql(f)
    names = factory_names()

    def rows() -> Iterator[list]:
        for i, r in enumerate(db.all(f"SELECT * FROM ({sql}) g ORDER BY {_ORDER} LIMIT %s", *args, EXPORT_MAX)):
            x = _row(r, i + 1, names)
            org = (
                f"{x['factory_name']}（{x['factory_code']}）"
                if x["factory_name"] != x["factory_code"]
                else x["factory_code"]
            )
            yield [
                x["rank"],
                org,
                x["pi_no"],
                x["bill_no"],
                x["batches"],
                x["qty"],
                _local(r["first_at"], f.tz_offset_min),
                _local(r["last_at"], f.tz_offset_min),
            ]

    headers = ["排名", "生产组织", "PI", "生产订单", "生成批次数", "生成枚数", "第一次生成", "最近一次生成"]
    return files.xlsx_bytes("SN报表", headers, rows())


def export_check(f: Filter) -> dict:
    sql, args = _rank_sql(f)
    n = int(db.scalar(f"SELECT COUNT(*) FROM ({sql}) g", *args) or 0)
    return {"limit": EXPORT_MAX, "truncated": n > EXPORT_MAX, "rows": min(n, EXPORT_MAX)}
