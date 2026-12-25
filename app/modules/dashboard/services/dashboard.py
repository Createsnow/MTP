"""首页看板（F-20）。只读；每日交付自检在 delivery.self_check。

在途：待推送、已分配、申请中、暂停交付各多少枚（待分配不给审计员看）；推送中断的批次（含改挂、转出、整批拒绝）；
拉取后超过告警时长仍未回执的批次；待处理的转组织申请；交付告警（每日自检问题）；订单变更提醒。
首页概览（2026-12-25，只看业务层面：已分配 = 已交付业务方，不分 MES 是否收到）：待分配、已分配各自的
SN 数、PI 数、单据数（alloc，待分配不给审计员看）；累计生成另给 PI 数、单据数（total_pb，同累计生成只给系统管理员）。
今日（按账户显示时区）：生成（含 SN 导入的枚数）、分配、推送与拉取（按确认方式）、MES 取批、转单；
生成、分配、转单另给涉及的 PI 数、单据数（today_pb）与昨日同一时段的枚数（today_prev）；
近 7 天（含今天，到现在）每日生成、分配枚数（daily7）。三者与「今日」同一口径（成功的操作痕迹）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import structlog

from app.core import utils as util
from app.core.config import settings
from app.core.security import CurrentUser
from app.db.session import db
from app.modules.order.services import changes
from app.modules.org.services import factories
from app.modules.sn.services import delivery, generate

log = structlog.get_logger()


def _interrupted_sql(fsql: str) -> str:
    return (
        "FROM sn_delivery_batch WHERE (result = 'FAILED' OR (result = 'UNCONFIRMED' AND push_state = 'EXHAUSTED'))"
        + fsql
    )


#: 首页概览的业务作业（成功的操作痕迹，按单据各一条，带 PI 与单据）；SN 导入并入「生成」，与「今日」同一口径
_FLOW = "IF(action = 'SN_IMPORT', 'SN_GENERATE', action)"
_FLOW_ACTIONS = "('SN_GENERATE','SN_IMPORT','SN_ALLOCATE','TRANSFER_BILL')"


def _today_pis_bills(start: datetime, fsql: str, fargs: list) -> dict[str, dict]:
    """今日生成（含 SN 导入）、分配、转单涉及的 PI 数、单据数；枚数仍按「今日」原有的口径。"""
    return {
        r["a"]: {"pis": int(r["pis"] or 0), "bills": int(r["bills"] or 0)}
        for r in db.all(
            f"SELECT {_FLOW} a, COUNT(DISTINCT pi_no) pis, COUNT(DISTINCT bill_no) bills FROM sn_audit "
            f"WHERE created_at >= %s AND result = 'OK' AND action IN {_FLOW_ACTIONS}" + fsql + " GROUP BY a",
            start,
            *fargs,
        )
    }


def _flow_qty(start: datetime, end: datetime, fsql: str, fargs: list) -> dict[str, int]:
    """[start, end) 内的生成（含 SN 导入）、分配、转单枚数：昨日同一时段对照用，与「今日」同一口径。"""
    return {
        r["a"]: int(r["q"] or 0)
        for r in db.all(
            f"SELECT {_FLOW} a, SUM(qty) q FROM sn_audit WHERE created_at >= %s AND created_at < %s "
            f"AND result = 'OK' AND action IN {_FLOW_ACTIONS}" + fsql + " GROUP BY a",
            start,
            end,
            *fargs,
        )
    }


def _daily7(start: datetime, tz: int, fsql: str, fargs: list) -> dict:
    """近 7 天（按账户显示时区的自然日，含今天、到现在）每日生成（含 SN 导入）、分配枚数，与「今日」同一口径：
    最后一天即「今日」的生成、分配。days 为各天日期（YYYY-MM-DD）。"""
    first = start - timedelta(days=6)
    days = [(first + timedelta(days=i, minutes=tz)).strftime("%Y-%m-%d") for i in range(7)]
    vals = {k: dict.fromkeys(days, 0) for k in ("SN_GENERATE", "SN_ALLOCATE")}
    for r in db.all(
        f"SELECT DATE_FORMAT(created_at + INTERVAL %s MINUTE, %s) d, {_FLOW} a, SUM(qty) q FROM sn_audit "
        "WHERE created_at >= %s AND result = 'OK' AND action IN ('SN_GENERATE','SN_IMPORT','SN_ALLOCATE')"
        + fsql
        + " GROUP BY d, a",
        tz,
        "%Y-%m-%d",
        first,
        *fargs,
    ):
        if r["d"] in vals[r["a"]]:
            vals[r["a"]][r["d"]] = int(r["q"] or 0)
    return {"days": days, **{k: [v[d] for d in days] for k, v in vals.items()}}


def load(cu: CurrentUser) -> dict:
    facs = cu.read_factories(None)
    fsql, fargs = factories.scope_sql(facs)
    # 号按所在组织：待分配的号还没有组织，按所在单据的组织算
    isql, iargs = factories.item_scope_sql(facs)
    counts = dict.fromkeys(("PENDING_ALLOC", "TO_PUSH", "ALLOCATED"), 0)
    for r in db.all(
        "SELECT status, COUNT(*) c FROM sn_item WHERE status IN ('PENDING_ALLOC','TO_PUSH','ALLOCATED')"
        + isql
        + " GROUP BY status",
        *iargs,
    ):
        counts[r["status"]] = int(r["c"])
    # 首页概览「SN 总量」（2026-12-25）：待分配、已分配各自的 SN 数、PI 数、单据数；已分配 = 已交付业务方
    # （号已分到生产组织，不论 MES 是否收到）。待分配 SN 数沿用上面的号池计数；其余读单据汇总（与「各组织状况」
    # 同一来源、同一组织口径：号上的组织，待分配的按单据台账的组织），不扫号池；汇总由后台每几秒重算，
    # 可能比号池晚几秒（运维手册 7.6.1）。部分分配的单据（同一单据既有待分配也有已分配的号）两边都算。
    # 累计生成的 PI 数、单据数：现有号所在的 PI、单据（只给系统管理员，此时不限组织，与累计生成同为全部）。
    ssql, sargs = factories.scope_sql(facs, "COALESCE(s.factory_code, l.org_code)")
    st = (
        db.one(
            "SELECT COALESCE(SUM(s.alloc_qty), 0) alloc, "
            "COUNT(DISTINCT CASE WHEN s.alloc_qty > 0 THEN s.pi_no END) alloc_pis, "
            "COUNT(DISTINCT CASE WHEN s.alloc_qty > 0 THEN s.bill_no END) alloc_bills, "
            "COUNT(DISTINCT CASE WHEN s.pending > 0 THEN s.pi_no END) pending_pis, "
            "COUNT(DISTINCT CASE WHEN s.pending > 0 THEN s.bill_no END) pending_bills, "
            "COUNT(DISTINCT CASE WHEN s.qty > 0 THEN s.pi_no END) all_pis, "
            "COUNT(DISTINCT CASE WHEN s.qty > 0 THEN s.bill_no END) all_bills "
            "FROM sn_bill_stat s LEFT JOIN sn_bill_ledger l ON l.bill_no = s.bill_no WHERE 1=1" + ssql,
            *sargs,
        )
        or {}
    )
    alloc = {
        "pending": {
            "qty": counts["PENDING_ALLOC"],
            "pis": int(st.get("pending_pis") or 0),
            "bills": int(st.get("pending_bills") or 0),
        },
        "allocated": {
            "qty": int(st.get("alloc") or 0),
            "pis": int(st.get("alloc_pis") or 0),
            "bills": int(st.get("alloc_bills") or 0),
        },
    }
    if cu.is_auditor:
        counts.pop("PENDING_ALLOC")
        alloc.pop("pending")
    # 暂停标记只在未交付、未入批的号上（见 changes._set_items_suspend；入批只认领未暂停的号），
    # 按状态先缩到在途的号再数：suspend 没有索引，不加状态条件就是整个号池全表扫描（每年数千万行）
    suspended = db.count(
        "SELECT COUNT(*) FROM sn_item WHERE status IN ('PENDING_ALLOC','TO_PUSH','ALLOCATED') "
        "AND suspend IS NOT NULL" + isql,
        *iargs,
    )
    interrupted = db.count("SELECT COUNT(*) " + _interrupted_sql(fsql), *fargs)
    cutoff = util.now() - timedelta(minutes=settings.batch_unconfirmed_alert_minutes)
    stale_pull = db.count(
        "SELECT COUNT(*) FROM sn_delivery_batch WHERE result = 'UNCONFIRMED' AND source = 'PULL' AND created_at < %s"
        + fsql,
        cutoff,
        *fargs,
    )
    alerts = {
        r["alert_type"]: int(r["n"])
        for r in db.all(
            "SELECT alert_type, COUNT(*) n FROM sn_delivery_alert WHERE status = 'OPEN'"
            + fsql
            + " GROUP BY alert_type",
            *fargs,
        )
    }
    # 今日：按账户显示时区的自然日
    tz = factories.tz_offset(cu.factories)
    start = util.local_day_start(tz)
    today = {
        r["action"]: int(r["q"] or 0)
        for r in db.all(
            "SELECT action, SUM(qty) q FROM sn_audit WHERE created_at >= %s AND result = 'OK' AND action IN "
            "('SN_GENERATE','SN_IMPORT','SN_ALLOCATE','SN_PULL','TRANSFER_BILL')" + fsql + " GROUP BY action",
            start,
            *fargs,
        )
    }
    # SN 导入的号算今天生成（PRD 文首 2026-11-30 变更）：导入成功的枚数并入「生成」，页面与接口字段不变
    imported = today.pop("SN_IMPORT", 0)
    if imported:
        today["SN_GENERATE"] = today.get("SN_GENERATE", 0) + imported
    for r in db.all(
        "SELECT confirm_method, SUM(qty) q FROM sn_delivery_batch WHERE batch_type <> 'TRANSFER_OUT' "
        "AND confirmed_at >= %s" + fsql + " GROUP BY confirm_method",
        start,
        *fargs,
    ):
        today[f"CONFIRM_{r['confirm_method']}"] = int(r["q"] or 0)
    today_pb = _today_pis_bills(start, fsql, fargs)
    day = timedelta(days=1)
    # 昨日同一时段：昨天 0 点到昨天此刻（精确到毫秒，与操作痕迹的时间精度相同）
    today_prev = _flow_qty(start - day, util.now_millis() - day, fsql, fargs)
    daily7 = _daily7(start, tz, fsql, fargs)
    out = {
        "status_counts": counts,
        "alloc": alloc,
        "suspended": suspended,
        "push_interrupted": interrupted,
        "pull_unconfirmed": stale_pull,
        "delivery_alerts": alerts,
        "order_alerts": changes.open_alert_count(cu),
        "today": today,
        "today_pb": today_pb,
        "today_prev": today_prev,
        "daily7": daily7,
        "today_start": util.fmt(start),
        "tz_offset_min": tz,
        # 累计生成：本系统生成的 + SN 导入的（没整单删除的），与「今日」生成同一口径
        "total_generated": db.count("SELECT COALESCE(SUM(generated_qty), 0) FROM sn_pi_counter")
        + db.count("SELECT COUNT(*) FROM sn_import_item WHERE deleted_at IS NULL")
        if not cu.bound
        else None,
        "total_pb": None if cu.bound else {"pis": int(st.get("all_pis") or 0), "bills": int(st.get("all_bills") or 0)},
    }
    if cu.is_admin:
        out["running_jobs"] = db.count("SELECT COUNT(*) FROM sn_gen_job WHERE status = 'RUNNING'")
        out["recent_jobs"] = [
            {k: util.jv(v) for k, v in r.items()}
            for r in db.all(
                "SELECT gen_batch, pi_no, qty, done_qty, status, error_msg, created_by, created_at FROM sn_gen_job "
                "ORDER BY id DESC LIMIT 8"
            )
        ]
    elif cu.is_operator:
        # 只看含授权组织物料行的生成任务
        def mine(j: dict) -> bool:
            return any(generate.in_scope(facs, x) for x in json.loads(j["plan_json"])["items"])

        out["running_jobs"] = sum(
            1 for j in db.all("SELECT plan_json FROM sn_gen_job WHERE status = 'RUNNING'") if mine(j)
        )
        out["recent_jobs"] = [
            {k: util.jv(v) for k, v in r.items() if k != "plan_json"}
            for r in [
                j
                for j in db.all(
                    "SELECT gen_batch, pi_no, qty, done_qty, status, error_msg, created_by, created_at, plan_json "
                    "FROM sn_gen_job ORDER BY id DESC LIMIT 200"
                )
                if mine(j)
            ][:8]
        ]
    if not cu.is_auditor:
        # 最近失败的批次、未处理的交付告警（普通操作员只看授权组织的）
        # 推送中断与拉取后超时未回执用一条查询：MES 拉取建立、续推又重试用尽的批次两者都符合，只列一行
        out["recent_failures"] = [
            delivery.batch_json(b)
            for b in db.all(
                "SELECT * FROM sn_delivery_batch WHERE (result = 'FAILED' OR (result = 'UNCONFIRMED' "
                "AND (push_state = 'EXHAUSTED' OR (source = 'PULL' AND created_at < %s))))"
                + fsql
                + " ORDER BY updated_at DESC, id DESC LIMIT 20",
                cutoff,
                *fargs,
            )
        ]
        out["open_delivery_alerts"] = [
            {k: util.jv(v) for k, v in r.items()}
            for r in db.all(
                "SELECT * FROM sn_delivery_alert WHERE status = 'OPEN'" + fsql + " ORDER BY id DESC LIMIT 20", *fargs
            )
        ]
    return out
