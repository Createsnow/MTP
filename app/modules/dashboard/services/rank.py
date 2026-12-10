"""首页「SN 生成排行榜」（给管理层看，只读）：按生产组织排 SN 生成数，并列出 PI 生成数 Top N。

- 口径与首页「累计生成」「今日 · 生成」相同：本系统生成的 + SN 导入的（PRD 文首 2026-11-30：导入的号算生成）。
  · 生成：成功的生成任务（sn_gen_job.status = SUCCESS）计划里各物料行的枚数，按生成时间（created_at）落在时段内；
    生产组织取计划物料行的组织（早先的计划没有时取已出号单据台账）。是生成的历史记录，之后删号、转单、转组织不回改。
  · 导入：没整单删除的 SN 导入（sn_import_item.deleted_at IS NULL），按导入时间落在时段内，组织取导入时的生产组织。
- 时段按账户显示时区：今日 / 本周（周一起）/ 本月（默认）/ 本年。
- 占比（2026-12-10）：
  · 组织生成占比 = 本组织生成数 ÷ 全部生成数（各组织合计 100%）；
  · 组织 PI 占比 = 本组织 PI 数 ÷ 全部 PI 数（一张 PI 的单据可能分在多个组织，各组织合计可能超过 100%）；
  · PI 占比 = PI 生成数 ÷ 全部生成数；选了组织时另给占本组织 = PI 在该组织的生成数 ÷ 该组织生成数。
- 环比（2026-12-10，同期比）：与上一个时段的同一段时间比，即上一时段起点起、经过与本时段相同时长
  （今日比昨日同一时刻前；本月到 12-10 10:00 比 11-01 0 点到 11-10 10:00）；上月更短时截到本时段起点。
  环比 = (本期 − 上期) ÷ 上期，上期为 0 时不给百分比。
  汇总的生成数、PI 数与每个组织的生成数都给环比；本期没有、上期有的组织排在最后（生成数 0）。
- 全局可看（2026-12-09 确认）：所有页面账户都看全部生产组织的排行，不按授权组织过滤；只有汇总枚数，不含 SN 明细。
- 只读 sn_gen_job、sn_import_item、sn_bill_ledger、sn_factory，不读号池，不改任何数据，与 MES 接口无关。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db
from app.modules.org.services import factories

PERIODS = ("today", "week", "month", "year")
#: PI 排行列出的条数
PI_TOP = 10

#: 生成计划里的物料行（JSON_TABLE 的字符列按 utf8mb4_bin，与业务表编码列比较不报排序规则冲突）
_ITEMS = (
    "JSON_TABLE(j.plan_json, '$.items[*]' COLUMNS ("
    "bill_no VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.bill_no', "
    "org_code VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin PATH '$.org_code', "
    "qty BIGINT PATH '$.qty')) t"
)


def period_start(period: str, tz_offset_min: int, now: datetime | None = None) -> datetime:
    """时段起点（UTC）。"""
    return period_range(period, tz_offset_min, now)[0]


def period_range(
    period: str, tz_offset_min: int, now: datetime | None = None
) -> tuple[datetime, datetime, datetime, datetime]:
    """（本期起点，本期截止 = 现在，上期同期起点，上期同期截止），均为 UTC。"""
    if period not in PERIODS:
        raise biz(ErrorCode.VALIDATION, detail="period")
    now = now or util.now()
    off = timedelta(minutes=tz_offset_min)
    day = util.local_day_start(tz_offset_min, now) + off  # 当地当天 0 点
    if period == "today":
        cur, prev = day, day - timedelta(days=1)
    elif period == "week":
        cur = day - timedelta(days=day.weekday())
        prev = cur - timedelta(days=7)
    elif period == "month":
        cur = day.replace(day=1)
        prev = (cur - timedelta(days=1)).replace(day=1)
    else:
        cur = day.replace(month=1, day=1)
        prev = cur.replace(year=cur.year - 1)
    start, prev_start = cur - off, prev - off
    prev_end = min(prev_start + (now - start), start)
    return start, now, prev_start, prev_end


def _rows(start: datetime, end: datetime) -> list[dict]:
    """[start, end) 内的生成与导入。生成：（生成任务，PI，生产组织）一行，job_id 为任务 id；
    导入：（生产组织，PI）一行，job_id 为空（导入不算生成次数）。"""
    gw = " WHERE j.status = 'SUCCESS' AND j.created_at >= %s AND j.created_at < %s"
    iw = " WHERE i.deleted_at IS NULL AND i.created_at >= %s AND i.created_at < %s"
    org = "COALESCE(NULLIF(t.org_code, ''), l.org_code, '')"
    gen = (
        f"SELECT j.id job_id, j.pi_no, {org} org_code, SUM(COALESCE(t.qty, 0)) qty, j.created_at at "
        f"FROM sn_gen_job j CROSS JOIN {_ITEMS} LEFT JOIN sn_bill_ledger l ON l.bill_no = t.bill_no"
        f"{gw} GROUP BY j.id, j.pi_no, {org}, j.created_at"
    )
    imp = (
        "SELECT NULL job_id, i.pi_no, i.factory_code org_code, COUNT(*) qty, MAX(i.created_at) at "
        f"FROM sn_import_item i{iw} GROUP BY i.factory_code, i.pi_no"
    )
    return db.all(f"SELECT x.* FROM ({gen} UNION ALL {imp}) x WHERE x.qty > 0", start, end, start, end)


def _pct(part: int, whole: int) -> float:
    return round(part * 100 / whole, 1) if whole else 0


def _change(cur: int, prev: int) -> float | None:
    """环比（%）；上期为 0 时没有百分比（None）。"""
    return round((cur - prev) * 100 / prev, 1) if prev else None


def _ranked(groups: dict[str, dict]) -> list[dict]:
    """枚数多的在前；同数的最近生成时间近的在前，再按编码。"""
    out = sorted(groups.values(), key=lambda g: g["key"])
    out.sort(key=lambda g: g["last_at"] or datetime.min, reverse=True)
    out.sort(key=lambda g: g["qty"], reverse=True)
    return out


def _add(groups: dict[str, dict], key: str, r: dict) -> dict:
    g = groups.setdefault(key, {"key": key, "qty": 0, "jobs": set(), "pis": set(), "orgs": {}, "last_at": None})
    q = int(r["qty"] or 0)
    g["qty"] += q
    if r["job_id"] is not None:
        g["jobs"].add(r["job_id"])
    g["pis"].add(r["pi_no"])
    code = r["org_code"] or ""
    g["orgs"][code] = g["orgs"].get(code, 0) + q
    if r["at"] is not None and (g["last_at"] is None or r["at"] > g["last_at"]):
        g["last_at"] = r["at"]
    return g


def load(cu: CurrentUser, period: str = "month", factory_code: str | None = None) -> dict:
    tz = factories.tz_offset(cu.factories)
    start, end, prev_start, prev_end = period_range(period, tz)
    # 截止取现在后一秒：本秒内刚完成的生成也算进来
    rows = _rows(start, end + timedelta(seconds=1))
    prev_rows = _rows(prev_start, prev_end) if prev_end > prev_start else []
    names = {
        r["factory_code"]: r["factory_name"] or "" for r in db.all("SELECT factory_code, factory_name FROM sn_factory")
    }
    total = sum(int(r["qty"] or 0) for r in rows)
    total_pis = len({r["pi_no"] for r in rows})
    prev_total = sum(int(r["qty"] or 0) for r in prev_rows)
    prev_pis = len({r["pi_no"] for r in prev_rows})

    orgs: dict[str, dict] = {}
    for r in rows:
        _add(orgs, r["org_code"] or "", r)
    prev_orgs: dict[str, int] = {}
    for r in prev_rows:
        code = r["org_code"] or ""
        prev_orgs[code] = prev_orgs.get(code, 0) + int(r["qty"] or 0)
    ranked = _ranked(orgs)
    # 本期没有、上期有的组织：排在最后（生成数 0，环比 -100%）
    gone = sorted((c for c in prev_orgs if c not in orgs), key=lambda c: (-prev_orgs[c], c))
    ranked += [{"key": c, "qty": 0, "jobs": set(), "pis": set(), "orgs": {}, "last_at": None} for c in gone]
    org_out = [
        {
            "rank": i + 1,
            "factory_code": g["key"],
            "factory_name": names.get(g["key"]) or g["key"],
            "qty": g["qty"],
            "pis": len(g["pis"]),
            "jobs": len(g["jobs"]),
            "share": _pct(g["qty"], total),
            "pi_share": _pct(len(g["pis"]), total_pis),
            "prev_qty": prev_orgs.get(g["key"], 0),
            "change": _change(g["qty"], prev_orgs.get(g["key"], 0)),
            "last_at": util.jv(g["last_at"]),
        }
        for i, g in enumerate(ranked)
    ]

    # PI 排行：选了生产组织时只算该组织的；一张 PI 的单据可能分在多个组织，列出全部组织（枚数多的在前）
    fc = util.trim(factory_code)
    org_qty = orgs[fc]["qty"] if fc and fc in orgs else 0
    pis: dict[str, dict] = {}
    for r in rows:
        if not fc or (r["org_code"] or "") == fc:
            _add(pis, r["pi_no"], r)
    pi_list = _ranked(pis)
    pi_out = [
        {
            "rank": i + 1,
            "pi_no": g["key"],
            "qty": g["qty"],
            "jobs": len(g["jobs"]),
            "share": _pct(g["qty"], total),
            "org_share": _pct(g["qty"], org_qty) if fc else None,
            "orgs": [
                {"factory_code": c, "factory_name": names.get(c) or c}
                for c, _ in sorted(g["orgs"].items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            "last_at": util.jv(g["last_at"]),
        }
        for i, g in enumerate(pi_list[:PI_TOP])
    ]
    return {
        "period": period,
        "start": util.fmt(start),
        "prev_start": util.fmt(prev_start),
        "prev_end": util.fmt(prev_end),
        "tz_offset_min": tz,
        "factory_code": fc or None,
        "summary": {
            "qty": total,
            "pis": total_pis,
            "orgs": len(orgs),
            "jobs": len({r["job_id"] for r in rows if r["job_id"] is not None}),
            "prev_qty": prev_total,
            "prev_pis": prev_pis,
            "qty_change": _change(total, prev_total),
            "pis_change": _change(total_pis, prev_pis),
        },
        "orgs": org_out,
        "pis": pi_out,
        "pi_total": len(pi_list),
    }
