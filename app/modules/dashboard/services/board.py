"""首页管理看板的其余部分（2026-12-10，给管理层看，只读，全局可看）：生成趋势、各组织状况（交付漏斗、异常）、
排行榜导出。排行本身见 rank.py。

- 趋势：今日按小时、本周 / 本月按天、本年按月，按生产组织分开；
  另给上期同一格（昨天同一小时、上月同一天……）的合计作对照。
  口径与排行榜相同（basis：gen 成功的生成任务 + 没整单删除的导入，按生成 / 导入时间；
  alloc 成功的分配痕迹，按分配时间）。
- 每日累计（cum，2026-12-10 补）：各组织从时段起点起逐格累加（本周 / 本月 / 本年按日，今日按时），
  最后一格即排行榜上该组织的数；上期同期同样逐格累加作对照。不传 cum 时与原来相同（本年按月、只给每格新增）。
- 订单生成覆盖（按单据维度：单据数、已生成完 / 部分生成 / 未生成单据、应生成枚数）2026-12-10 起移除，不再计算。
- 交付漏斗（当前号池，不分时段）：取单据汇总（sn_bill_stat，号变动后数秒内重算），
  按号上的生产组织（待分配的按单据台账的组织）：现有的号 → 已分配（不是待分配）→
  已交付（已分配且不在待推送：MES 已确认接收，或未对接 MES 的组织分配即可下载）。
- 异常（当前未处理）：暂停交付的号、推送中断的批次、拉取后超时未回执的批次、未处理的交付告警、
  未处理的订单变更提醒，按组织。
- 只读，不改任何数据；与 MES 接口无关。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta

from app.core import utils as util
from app.core.config import settings
from app.db.session import db
from app.modules.dashboard.services import rank
from app.platform import files

#: 趋势的格：（MySQL 日期格式，格的长度）
_BUCKET = {"today": "%H", "week": "%Y-%m-%d", "month": "%Y-%m-%d", "year": "%Y-%m"}


def _names() -> dict[str, str]:
    return {
        r["factory_code"]: r["factory_name"] or "" for r in db.all("SELECT factory_code, factory_name FROM sn_factory")
    }


def _bucket_rows(start: datetime, end: datetime, tz: int, fmt: str, basis: str = "gen") -> list[dict]:
    """[start, end) 内按（生产组织，格）汇总的生成数（生成 + 导入），alloc 口径为分配数（分配痕迹）。"""
    if basis == "alloc":
        src, args = rank.alloc_src(start, end)
        return db.all(
            "SELECT COALESCE(a.factory_code, '') org_code, DATE_FORMAT(a.created_at + INTERVAL %s MINUTE, %s) b, "
            f"SUM(a.qty) qty FROM {src} a GROUP BY COALESCE(a.factory_code, ''), b",
            tz,
            fmt,
            *args,
        )
    org = "COALESCE(NULLIF(t.org_code, ''), l.org_code, '')"
    gen = (
        f"SELECT {org} org_code, DATE_FORMAT(j.created_at + INTERVAL %s MINUTE, %s) b, SUM(COALESCE(t.qty, 0)) qty "
        f"FROM sn_gen_job j CROSS JOIN {rank._ITEMS} LEFT JOIN sn_bill_ledger l ON l.bill_no = t.bill_no "
        f"WHERE j.status = 'SUCCESS' AND j.created_at >= %s AND j.created_at < %s GROUP BY {org}, b"
    )
    imp = (
        "SELECT i.factory_code org_code, DATE_FORMAT(i.created_at + INTERVAL %s MINUTE, %s) b, COUNT(*) qty "
        "FROM sn_import_item i WHERE i.deleted_at IS NULL AND i.created_at >= %s AND i.created_at < %s "
        "GROUP BY i.factory_code, b"
    )
    return db.all(
        f"SELECT x.org_code, x.b, SUM(x.qty) qty FROM ({gen} UNION ALL {imp}) x GROUP BY x.org_code, x.b",
        tz,
        fmt,
        start,
        end,
        tz,
        fmt,
        start,
        end,
    )


def _daily(period: str, cum: bool) -> bool:
    """按日分格：本周、本月；每日累计时本年也按日。"""
    return period in ("week", "month") or (cum and period == "year")


def _buckets(period: str, local_start: datetime, local_now: datetime, cum: bool = False) -> list[tuple[str, str]]:
    """本期的格：（格的键 = DATE_FORMAT 的结果，显示用的标签），到当前这一格为止。"""
    out: list[tuple[str, str]] = []
    if period == "today":
        for h in range(local_now.hour + 1):
            out.append((f"{h:02d}", f"{h:02d}"))
    elif _daily(period, cum):
        d = local_start
        while d.date() <= local_now.date():
            out.append((d.strftime("%Y-%m-%d"), d.strftime("%m-%d")))
            d += timedelta(days=1)
    else:
        for m in range(1, local_now.month + 1):
            out.append((f"{local_start.year}-{m:02d}", f"{m}"))
    return out


def _prev_key(period: str, key: str, local_start: datetime, local_prev: datetime, cum: bool = False) -> str:
    """本期一格对应的上期那一格（按格的序号对齐：上月同一天、上周同一星期、昨天同一小时、去年同一月；
    每日累计的本年按日：去年起第同样多天）。"""
    if period == "today":
        return key
    if _daily(period, cum):
        d = local_prev + (datetime.strptime(key, "%Y-%m-%d") - local_start)
        return d.strftime("%Y-%m-%d")
    return f"{local_prev.year}-{key[5:]}"


def _running(vals: list[int]) -> list[int]:
    out, acc = [], 0
    for v in vals:
        acc += v
        out.append(acc)
    return out


def trend(period: str, tz: int, factory_code: str | None = None, basis: str = "gen", cum: bool = False) -> dict:
    rank.check_basis(basis)
    start, end, prev_start, _ = rank.period_range(period, tz)
    off = timedelta(minutes=tz)
    local_start, local_now, local_prev = start + off, end + off, prev_start + off
    fmt = "%Y-%m-%d" if _daily(period, cum) else _BUCKET[period]
    buckets = _buckets(period, local_start, local_now, cum)
    # 上期取到与本期格数相同的整格（如本月到 10 日：上月 1～10 日整天；上月不够 10 天时到月底）
    prev_end = min(start, prev_start + (end - start) + _bucket_len(period, local_now, cum))
    cur = _bucket_rows(start, end + timedelta(seconds=1), tz, fmt, basis)
    prev = _bucket_rows(prev_start, prev_end, tz, fmt, basis)
    fc = util.trim(factory_code)
    if fc:
        cur = [r for r in cur if (r["org_code"] or "") == fc]
        prev = [r for r in prev if (r["org_code"] or "") == fc]
    names = _names()
    by_org: dict[str, dict[str, int]] = {}
    for r in cur:
        by_org.setdefault(r["org_code"] or "", {})[r["b"]] = int(r["qty"] or 0)
    prev_by_b: dict[str, int] = {}
    for r in prev:
        prev_by_b[r["b"]] = prev_by_b.get(r["b"], 0) + int(r["qty"] or 0)
    keys = [k for k, _ in buckets]
    series = [
        {
            "factory_code": c,
            "factory_name": names.get(c) or c,
            "values": [v.get(k, 0) for k in keys],
            "total": sum(v.values()),
        }
        for c, v in by_org.items()
    ]
    series.sort(key=lambda x: (-x["total"], x["factory_code"]))
    for s in series:
        s["cum"] = _running(s["values"])
    totals = [sum(s["values"][i] for s in series) for i in range(len(keys))]
    prev_vals = [prev_by_b.get(_prev_key(period, k, local_start, local_prev, cum), 0) for k in keys]
    return {
        "period": period,
        "basis": basis,
        "cum": cum,
        "factory_code": fc or None,
        "labels": [lb for _, lb in buckets],
        "keys": keys,
        "series": series,
        "totals": totals,
        "prev": prev_vals,
        # 每日累计：合计与上期同期逐格累加（各组织的在 series[].cum）
        "totals_cum": _running(totals),
        "prev_cum": _running(prev_vals),
        # 全部生产组织编码（排序）：页面按它固定给每个组织配色，换时段、选组织颜色不变
        "codes": sorted(names),
        "tz_offset_min": tz,
    }


def _bucket_len(period: str, local_now: datetime, cum: bool = False) -> timedelta:
    """当前这一格还没过完的部分也算进上期对照（上期取整格）。"""
    if period == "today":
        return timedelta(hours=1)
    if _daily(period, cum):
        return timedelta(days=1)
    return timedelta(days=31)


# ---------------------------------------------------------------------------------------------- 各组织状况


def _funnel() -> dict[str, dict]:
    """交付漏斗：单据汇总按号上的生产组织（待分配的按单据台账的组织）。"""
    rows = db.all(
        "SELECT COALESCE(s.factory_code, l.org_code, '') org, SUM(s.qty) qty, SUM(s.pending) pending, "
        "SUM(s.to_push) to_push, SUM(s.alloc_qty) alloc, SUM(s.suspended) suspended "
        "FROM sn_bill_stat s LEFT JOIN sn_bill_ledger l ON l.bill_no = s.bill_no GROUP BY org"
    )
    out: dict[str, dict] = {}
    for r in rows:
        qty, alloc, to_push = int(r["qty"] or 0), int(r["alloc"] or 0), int(r["to_push"] or 0)
        out[r["org"] or ""] = {
            "qty": qty,
            "pending": int(r["pending"] or 0),
            "allocated": alloc,
            "to_push": to_push,
            "delivered": alloc - to_push,
            "alloc_rate": rank._pct(alloc, qty),
            "deliver_rate": rank._pct(alloc - to_push, qty),
            "suspended": int(r["suspended"] or 0),
        }
    return out


def _alerts() -> dict[str, dict]:
    """异常（当前未处理），按组织。"""
    out: dict[str, dict] = {}

    def put(rows: list[dict], key: str) -> None:
        for r in rows:
            o = out.setdefault(
                r["org"] or "",
                {"push_interrupted": 0, "pull_unconfirmed": 0, "delivery_alerts": 0, "order_alerts": 0},
            )
            o[key] = int(r["n"] or 0)

    put(
        db.all(
            "SELECT factory_code org, COUNT(*) n FROM sn_delivery_batch WHERE result = 'FAILED' OR "
            "(result = 'UNCONFIRMED' AND push_state = 'EXHAUSTED') GROUP BY factory_code"
        ),
        "push_interrupted",
    )
    cutoff = util.now() - timedelta(minutes=settings.batch_unconfirmed_alert_minutes)
    put(
        db.all(
            "SELECT factory_code org, COUNT(*) n FROM sn_delivery_batch WHERE result = 'UNCONFIRMED' "
            "AND source = 'PULL' AND created_at < %s GROUP BY factory_code",
            cutoff,
        ),
        "pull_unconfirmed",
    )
    put(
        db.all(
            "SELECT factory_code org, COUNT(*) n FROM sn_delivery_alert WHERE status = 'OPEN' GROUP BY factory_code"
        ),
        "delivery_alerts",
    )
    put(
        db.all(
            # 台账没有的单据按订单快照的组织：只对未处理提醒的单据按索引取，不对整张订单快照 GROUP BY
            # （30 万张单据时每次打开首页约 0.9 秒，改后 1 毫秒以内；结果相同）
            "SELECT COALESCE(l.org_code, (SELECT MAX(m.org_code) FROM sn_prd_mo m WHERE m.bill_no = a.bill_no), '') "
            "org, COUNT(*) n FROM sn_order_alert a "
            "LEFT JOIN sn_bill_ledger l ON l.bill_no = a.bill_no "
            "WHERE a.status = 'OPEN' GROUP BY org"
        ),
        "order_alerts",
    )
    return out


def org_status() -> dict:
    """各组织状况：交付漏斗、异常；没有任何数据的组织不列。"""
    fun, alr = _funnel(), _alerts()
    names = _names()
    zero_fun = {
        "qty": 0,
        "pending": 0,
        "allocated": 0,
        "to_push": 0,
        "delivered": 0,
        "alloc_rate": 0,
        "deliver_rate": 0,
        "suspended": 0,
    }
    zero_alr = {"push_interrupted": 0, "pull_unconfirmed": 0, "delivery_alerts": 0, "order_alerts": 0}
    rows = []
    for code in sorted(set(fun) | set(alr)):
        f = fun.get(code, zero_fun)
        a = dict(alr.get(code, zero_alr))
        a["suspended"] = f["suspended"]
        a["total"] = sum(a.values())
        rows.append(
            {
                "factory_code": code,
                "factory_name": names.get(code) or code,
                "funnel": f,
                "alerts": a,
            }
        )
    # 异常多的在前，再按现有号多的在前
    rows.sort(key=lambda r: (-r["alerts"]["total"], -r["funnel"]["qty"], r["factory_code"]))
    total_fun = {k: sum(r["funnel"][k] for r in rows) for k in zero_fun if not k.endswith("_rate")}
    total_fun["alloc_rate"] = rank._pct(total_fun["allocated"], total_fun["qty"])
    total_fun["deliver_rate"] = rank._pct(total_fun["delivered"], total_fun["qty"])
    total_alr = {k: sum(r["alerts"][k] for r in rows) for k in (*zero_alr, "suspended", "total")}
    return {"orgs": rows, "total": {"funnel": total_fun, "alerts": total_alr}}


# ---------------------------------------------------------------------------------------------- 导出

PERIOD_NAMES = {"today": "今日", "week": "本周", "month": "本月", "year": "本年"}


def _p(v: float | None) -> str | None:
    return None if v is None else f"{v}%"


BASIS_NAMES = {"alloc": "已分配", "gen": "已生成"}


def export(period: str, tz: int, factory_code: str | None = None, basis: str = "gen") -> tuple[str, Iterator[bytes]]:
    """排行榜导出（2026-12-10 起两张表）：组织排行（名次、生产组织、SN 数、PI 数）、各组织状况（交付进度、异常）。
    PI、客户排行与订单生成覆盖（按单据维度）不再导出。"""
    d = rank.compute(period, tz, factory_code, top=0, basis=basis)
    alloc = basis == "alloc"
    st = org_status()
    org_rows = [
        [o["rank"], o["factory_code"], o["factory_name"], o["qty"], o["pis"]] for o in d["orgs"] if o["qty"] > 0
    ]
    st_rows = [
        [
            r["factory_code"],
            r["factory_name"],
            r["funnel"]["qty"],
            r["funnel"]["allocated"],
            r["funnel"]["delivered"],
            _p(r["funnel"]["alloc_rate"]),
            _p(r["funnel"]["deliver_rate"]),
            r["alerts"]["suspended"],
            r["alerts"]["push_interrupted"],
            r["alerts"]["pull_unconfirmed"],
            r["alerts"]["delivery_alerts"],
            r["alerts"]["order_alerts"],
        ]
        for r in st["orgs"]
    ]
    pn = PERIOD_NAMES[period]
    # 生成口径的表名、文件名与原来相同；分配口径在时段后标「·已分配」
    bn = f"·{BASIS_NAMES[basis]}" if alloc else ""
    qty_h = "SN 号分配数" if alloc else "生成数"
    sheets = [
        (f"组织排行（{pn}{bn}）", ["名次", "生产组织编码", "生产组织", qty_h, "PI 数"], org_rows),
        (
            "各组织状况（当前）",
            [
                "生产组织编码",
                "生产组织",
                "现有号",
                "已分配",
                "已交付",
                "分配率",
                "交付率",
                "暂停交付",
                "推送中断批次",
                "拉取超时未回执",
                "交付告警",
                "订单变更提醒",
            ],
            st_rows,
        ),
    ]
    stamp = (util.now() + timedelta(minutes=tz)).strftime("%Y%m%d")
    return f"SN{'分配' if alloc else '生成'}排行_{pn}_{stamp}", files.xlsx_sheets(sheets)
