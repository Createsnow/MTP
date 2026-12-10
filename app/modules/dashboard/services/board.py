"""首页管理看板的其余部分（2026-12-10，给管理层看，只读，全局可看）：生成趋势、各组织状况（订单生成覆盖、交付漏斗、异常）、
排行榜导出。排行本身见 rank.py。

- 趋势：今日按小时、本周 / 本月按天、本年按月，按生产组织分开；
  另给上期同一格（昨天同一小时、上月同一天……）的合计作对照。
  口径与排行榜相同（basis：gen 成功的生成任务 + 没整单删除的导入，按生成 / 导入时间；
  alloc 成功的分配痕迹，按分配时间）。
- 每日累计（cum，2026-12-10 补）：各组织从时段起点起逐格累加（本周 / 本月 / 本年按日，今日按时），
  最后一格即排行榜上该组织的数；上期同期同样逐格累加作对照。不传 cum 时与原来相同（本年按月、只给每格新增）。
- 订单生成覆盖（当前订单快照，不分时段）：按订单的生产组织，不算失效的物料行（line_void），
  每行应生成 = 数量的整数部分，已生成 = 本单生成数 + 导入到这一行的号（与生成页「可生成」同一口径，最多到应生成）；
  单据分为已生成完、部分生成、未生成。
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
from app.modules.order.services import line_void
from app.modules.sn.services import generate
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


def _coverage() -> dict[str, dict]:
    """订单生成覆盖：按订单的生产组织（当前订单快照，不算失效的物料行）。"""
    void = line_void.current().sql("m")
    imp = generate.import_own_sql("m")
    rows = db.all(
        "SELECT m.org_code, m.bill_no, SUM(FLOOR(m.qty)) need, "
        f"SUM(LEAST(FLOOR(m.qty), COALESCE(c.own_generated, 0) + {imp})) done "
        "FROM sn_prd_mo m LEFT JOIN sn_line_count c ON c.bill_no = m.bill_no AND c.seq = m.seq "
        f"WHERE NOT {void} AND m.qty >= 1 GROUP BY m.org_code, m.bill_no"
    )
    out: dict[str, dict] = {}
    for r in rows:
        o = out.setdefault(
            r["org_code"] or "",
            {"bills": 0, "bills_done": 0, "bills_part": 0, "bills_none": 0, "need": 0, "done": 0},
        )
        need, done = int(r["need"] or 0), int(r["done"] or 0)
        o["bills"] += 1
        o["need"] += need
        o["done"] += done
        if done >= need:
            o["bills_done"] += 1
        elif done > 0:
            o["bills_part"] += 1
        else:
            o["bills_none"] += 1
    for o in out.values():
        o["left"] = o["need"] - o["done"]
        o["rate"] = rank._pct(o["done"], o["need"])
    return out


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
            "SELECT COALESCE(l.org_code, m.org_code, '') org, COUNT(*) n FROM sn_order_alert a "
            "LEFT JOIN sn_bill_ledger l ON l.bill_no = a.bill_no "
            "LEFT JOIN (SELECT bill_no, MAX(org_code) org_code FROM sn_prd_mo GROUP BY bill_no) m "
            "ON m.bill_no = a.bill_no "
            "WHERE a.status = 'OPEN' GROUP BY org"
        ),
        "order_alerts",
    )
    return out


def org_status() -> dict:
    """各组织状况：订单生成覆盖、交付漏斗、异常；没有任何数据的组织不列。"""
    cov, fun, alr = _coverage(), _funnel(), _alerts()
    names = _names()
    zero_cov = {
        "bills": 0,
        "bills_done": 0,
        "bills_part": 0,
        "bills_none": 0,
        "need": 0,
        "done": 0,
        "left": 0,
        "rate": 0,
    }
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
    for code in sorted(set(cov) | set(fun) | set(alr)):
        f = fun.get(code, zero_fun)
        a = dict(alr.get(code, zero_alr))
        a["suspended"] = f["suspended"]
        a["total"] = sum(a.values())
        rows.append(
            {
                "factory_code": code,
                "factory_name": names.get(code) or code,
                "coverage": cov.get(code, zero_cov),
                "funnel": f,
                "alerts": a,
            }
        )
    # 未生成多的在前
    rows.sort(key=lambda r: (-r["coverage"]["left"], r["factory_code"]))
    total_cov = {k: sum(r["coverage"][k] for r in rows) for k in zero_cov if k != "rate"}
    total_cov["rate"] = rank._pct(total_cov["done"], total_cov["need"])
    total_fun = {k: sum(r["funnel"][k] for r in rows) for k in zero_fun if not k.endswith("_rate")}
    total_fun["alloc_rate"] = rank._pct(total_fun["allocated"], total_fun["qty"])
    total_fun["deliver_rate"] = rank._pct(total_fun["delivered"], total_fun["qty"])
    total_alr = {k: sum(r["alerts"][k] for r in rows) for k in (*zero_alr, "suspended", "total")}
    return {"orgs": rows, "total": {"coverage": total_cov, "funnel": total_fun, "alerts": total_alr}}


# ---------------------------------------------------------------------------------------------- 导出

PERIOD_NAMES = {"today": "今日", "week": "本周", "month": "本月", "year": "本年"}


def _p(v: float | None) -> str | None:
    return None if v is None else f"{v}%"


BASIS_NAMES = {"alloc": "已分配", "gen": "已生成"}


def export(period: str, tz: int, factory_code: str | None = None, basis: str = "gen") -> tuple[str, Iterator[bytes]]:
    """排行榜导出：组织排行、PI 排行（全部）、客户排行（全部）、各组织状况，四张表；表头、文件名按口径。"""
    d = rank.compute(period, tz, factory_code, top=None, basis=basis)
    alloc = basis == "alloc"
    qty_h, jobs_h, last_h = ("分配数", "分配次数", "最近分配") if alloc else ("生成数", "生成次数", "最近生成")
    qty_share_h = "分配占比" if alloc else "生成占比"
    st = org_status()
    off = timedelta(minutes=tz)

    def local(v: str | None) -> str | None:
        return None if not v else (datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ") + off).strftime("%Y-%m-%d %H:%M:%S")

    org_rows = [
        [
            o["rank"],
            o["factory_code"],
            o["factory_name"],
            o["qty"],
            _p(o["share"]),
            o["pis"],
            _p(o["pi_share"]),
            o["jobs"],
            o["prev_qty"],
            _p(o["change"]),
            o["ly_qty"],
            _p(o["yoy"]),
            o["target"],
            _p(o["achieve"]),
            local(o["last_at"]),
        ]
        for o in d["orgs"]
    ]
    pi_rows = [
        [
            p["rank"],
            p["pi_no"],
            "、".join(x["factory_name"] for x in p["orgs"]),
            p["qty"],
            _p(p["share"]),
            _p(p["org_share"]),
            p["jobs"],
            local(p["last_at"]),
        ]
        for p in d["pis"]
    ]
    cus_rows = [
        [
            c["rank"],
            c["customer_code"] or "（无客户）",
            "、".join(x["factory_name"] for x in c["orgs"]),
            c["qty"],
            _p(c["share"]),
            c["pis"],
            local(c["last_at"]),
        ]
        for c in d["customers"]
    ]
    st_rows = [
        [
            r["factory_code"],
            r["factory_name"],
            r["coverage"]["bills"],
            r["coverage"]["bills_done"],
            r["coverage"]["bills_part"],
            r["coverage"]["bills_none"],
            r["coverage"]["need"],
            r["coverage"]["done"],
            r["coverage"]["left"],
            _p(r["coverage"]["rate"]),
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
    sheets = [
        (
            f"组织排行（{pn}{bn}）",
            [
                "名次",
                "生产组织编码",
                "生产组织",
                qty_h,
                qty_share_h,
                "PI 数",
                "PI 占比",
                jobs_h,
                "上期同期",
                "环比",
                "去年同期",
                "同比",
                "目标",
                "达成率",
                last_h,
            ],
            org_rows,
        ),
        (f"PI排行（{pn}{bn}）", ["名次", "PI", "生产组织", qty_h, "占比", "占本组织", jobs_h, last_h], pi_rows),
        (f"客户排行（{pn}{bn}）", ["名次", "客户编码", "生产组织", qty_h, "占比", "PI 数", last_h], cus_rows),
        (
            "各组织状况（当前）",
            [
                "生产组织编码",
                "生产组织",
                "订单单据数",
                "已生成完",
                "部分生成",
                "未生成",
                "应生成",
                "已生成",
                "未生成枚数",
                "生成覆盖率",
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
    stamp = (util.now() + off).strftime("%Y%m%d")
    return f"SN{'分配' if alloc else '生成'}排行_{pn}_{stamp}", files.xlsx_sheets(sheets)
