"""首页「SN 生成排行榜」（给管理层看，只读）：按生产组织排 SN 生成数，并列出 PI 生成数 Top N。

- 口径与首页「累计生成」「今日 · 生成」相同：本系统生成的 + SN 导入的（PRD 文首 2026-11-30：导入的号算生成）。
  · 生成：成功的生成任务（sn_gen_job.status = SUCCESS）计划里各物料行的枚数，按生成时间（created_at）落在时段内；
    生产组织取计划物料行的组织（早先的计划没有时取已出号单据台账）。是生成的历史记录，之后删号、转单、转组织不回改。
  · 导入：没整单删除的 SN 导入（sn_import_item.deleted_at IS NULL），按导入时间落在时段内，组织取导入时的生产组织。
- 时段按账户显示时区：今日 / 本周（周一起）/ 本月（默认）/ 本年。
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
    if period not in PERIODS:
        raise biz(ErrorCode.VALIDATION, detail="period")
    day = util.local_day_start(tz_offset_min, now)
    local = day + timedelta(minutes=tz_offset_min)
    if period == "today":
        return day
    if period == "week":
        local -= timedelta(days=local.weekday())
    elif period == "month":
        local = local.replace(day=1)
    else:
        local = local.replace(month=1, day=1)
    return local - timedelta(minutes=tz_offset_min)


def _rows(start: datetime) -> list[dict]:
    """生成：（生成任务，PI，生产组织）一行，job_id 为任务 id；
    导入：（生产组织，PI）一行，job_id 为空（导入不算生成次数）。"""
    gw = " WHERE j.status = 'SUCCESS' AND j.created_at >= %s"
    iw = " WHERE i.deleted_at IS NULL AND i.created_at >= %s"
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
    return db.all(f"SELECT x.* FROM ({gen} UNION ALL {imp}) x WHERE x.qty > 0", start, start)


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
    start = period_start(period, tz)
    rows = _rows(start)
    names = {
        r["factory_code"]: r["factory_name"] or "" for r in db.all("SELECT factory_code, factory_name FROM sn_factory")
    }
    total = sum(int(r["qty"] or 0) for r in rows)

    orgs: dict[str, dict] = {}
    for r in rows:
        _add(orgs, r["org_code"] or "", r)
    org_out = [
        {
            "rank": i + 1,
            "factory_code": g["key"],
            "factory_name": names.get(g["key"]) or g["key"],
            "qty": g["qty"],
            "pis": len(g["pis"]),
            "jobs": len(g["jobs"]),
            "share": round(g["qty"] * 100 / total, 1) if total else 0,
            "last_at": util.jv(g["last_at"]),
        }
        for i, g in enumerate(_ranked(orgs))
    ]

    # PI 排行：选了生产组织时只算该组织的；一张 PI 的单据可能分在多个组织，列出全部组织（枚数多的在前）
    fc = util.trim(factory_code)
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
        "tz_offset_min": tz,
        "factory_code": fc or None,
        "summary": {
            "qty": total,
            "pis": len({r["pi_no"] for r in rows}),
            "orgs": len(org_out),
            "jobs": len({r["job_id"] for r in rows if r["job_id"] is not None}),
        },
        "orgs": org_out,
        "pis": pi_out,
        "pi_total": len(pi_list),
    }
