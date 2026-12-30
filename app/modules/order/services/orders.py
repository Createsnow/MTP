"""金蝶生产订单快照（F-05、F-07）：已审核单据的每条物料行一行，物料行 = 单据编号 + 序号（金蝶明细行号）。

同步方式：
1. 比对同步（日常，默认每 10 分钟）：只拉已审核单据的编号与修改时间，与快照比对：新出现、修改时间不同的单据
   整单替换，快照有、金蝶没有的移出；每张变动的单据随即做订单变更比对（changes）；同一周期对反审核中的
   已出号单据按单号复查。任一页拉取失败（重试后）本周期不改快照。
   之后另拉各物料行的业务状态、领料状态（不改修改日期，见 k3.fetch_line_status），只更新快照里这两列；
   这一步失败只记日志，不影响本次比对同步的结果。
2. 按单据编号同步：不带单据状态条件查询，只看单据状态。
3. 进页同步：进入订单页时在后台触发一次比对同步；正有同步在运行时跳过。
4. 全量重建：完整拉取后写入新表、原子换表（RENAME），失败旧快照完整保留；完成后对全部已出号单据比对。
各种同步共用一把同步锁：按单据同步、全量重建最多排队 30 秒，比对同步和进页同步直接跳过。

同步起始日期（sn_sync_state.start_date，生产订单页「同步设置」；空 = 不限，查询条件与原来相同）：设置后快照只收
「金蝶审核日期在这天及之后的已审核单据」+「已出号单据（sn_bill_ledger，不论日期）」。建库时默认为建库当天往前 3 个月，
所以首次启动的自动同步只拉最近 3 个月审核的单据，不会把全部历史拉进来。
- 比对同步、全量重建、业务状态刷新按这个范围拉取；已出号单据按单据编号另查，变更比对、反审核、删除检测照旧。
- 起始日期之前、没出过号的单据视同不在金蝶：下一次比对同步移出快照（不再能生成、导入、作转移目标）；
  把日期改早或清空后，下一次比对同步重新拉回（数量多时建议改用全量重建）。
- 按单据同步：起始日期之前审核、没出过号的单据不进快照（OUT_OF_RANGE）。
- 页面保存时校验：须为 YYYY-MM-DD 且不晚于今天（SYNC_START_DATE_INVALID）；保存后下一次同步生效，不用重启。
- 只改本系统从金蝶取哪些单据；不改 MES 接口，不改已有的号。

同步设置（生产订单页「同步设置」，只有系统管理员；存 sn_sync_state）：定时比对同步的间隔（分钟，没在页面设置过时
用 .env 的 SN_SYNC_INTERVAL_MINUTES）与暂停自动同步。暂停只停定时比对同步和进页同步；立即比对同步、按单据同步、
全量重建照常。后台每分钟看一次是否到期（距上次比对同步满一个间隔），改了间隔、暂停或恢复下一分钟内生效，不用重启。
"""

from __future__ import annotations

import calendar
import threading
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import structlog

from app.core import encoding as codec
from app.core import utils as util
from app.core.config import settings
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db, marks
from app.modules.order.services import changes, line_void
from app.modules.org.services import factories
from app.platform import audit, k3, locks

log = structlog.get_logger()

PRD_MO_COLS = (
    "bill_no, seq, customer_code, pi, po, org_code, org_name, attach_no, material_code, material_name, "
    "length_raw, unit, qty, customer_pn, customer_desc, spec_desc, material_spec, dept_code, dept_name, "
    "biz_status, pick_status, modify_time, synced_at"
)
_INSERT = f"INSERT INTO {{table}}({PRD_MO_COLS}) VALUES ({marks(23)})"


# ================================================================== 写快照


def _args(rows: list[k3.Row], ts) -> list[tuple]:
    out = []
    seen: set[tuple[str, int]] = set()
    for r in rows:
        key = (r.bill_no, r.seq)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            (
                r.bill_no,
                r.seq,
                util.cut(r.customer_code, 64),
                util.cut(r.pi, 64),
                util.cut(r.po, 128),
                util.cut(r.org_code, 64),
                util.cut(r.org_name, 128),
                util.cut(r.attach_no, 64),
                util.cut(r.material_code, 64),
                util.cut(r.material_name, 255),
                util.cut(r.length_raw, 64),
                util.cut(r.unit, 64),
                r.qty,
                util.cut(r.customer_pn, 128),
                util.cut(r.customer_desc, 500),
                util.cut(r.spec_desc, 500),
                util.cut(r.material_spec, 500),
                util.cut(r.dept_code, 64),
                util.cut(r.dept_name, 128),
                util.cut(r.biz_status, 8),
                util.cut(r.pick_status, 8),
                r.modify_time,
                ts,
            )
        )
    return out


def _insert(table: str, args: list[tuple]) -> None:
    sql = _INSERT.format(table=table)
    for i in range(0, len(args), 1000):
        db.exec_many(sql, args[i : i + 1000])


def _replace_bills(bills: dict[str, list[k3.Row]], ts) -> None:
    """同一事务内先删该单全部行再插入（金蝶删掉的物料行随之消失）。"""
    for no, rows in bills.items():
        db.exec("DELETE FROM sn_prd_mo WHERE bill_no = %s", no)
        _insert("sn_prd_mo", _args(rows, ts))


def _remove_bills(nos: list[str]) -> None:
    for i in range(0, len(nos), 500):
        part = nos[i : i + 500]
        db.exec(f"DELETE FROM sn_prd_mo WHERE bill_no IN ({marks(len(part))})", *part)


def _local_heads() -> dict[str, object]:
    return {r["bill_no"]: r["t"] for r in db.all("SELECT bill_no, MAX(modify_time) t FROM sn_prd_mo GROUP BY bill_no")}


def _group(rows: list[k3.Row]) -> dict[str, list[k3.Row]]:
    out: dict[str, list[k3.Row]] = {}
    for r in rows:
        out.setdefault(r.bill_no, []).append(r)
    return out


# ================================================================== 同步进度（生产订单页统计栏显示）


class _Progress:
    """同步进度：只记在本进程内存里（同一时间只有一个同步，同步锁保证），结束清掉；只用于页面显示。

    不写库：进程中途退出时进度随进程消失、同步锁由 MySQL 释放，不会留下「一直在同步」。
    多实例部署时，别的实例上运行的同步本进程看不到明细，只能从同步锁看出「正在同步」（见 sync_progress）。
    """

    def __init__(self, cu: CurrentUser, mode: str, trigger: str = "MANUAL", bill_no: str = "") -> None:
        now = util.now()
        self.state = {
            "mode": mode,
            "trigger": trigger,
            "operator": cu.emp_no or "",
            "stage": "",
            "done": 0,
            "total": 0,
            "bill_no": bill_no,
            "started_at": now,
        }
        global _running
        with _progress_lock:
            _running = self

    def stage(self, stage: str, total: int = 0) -> None:
        with _progress_lock:
            self.state.update(stage=stage, done=0, total=max(0, total))

    def done(self, n: int) -> None:
        with _progress_lock:
            self.state["done"] = n

    def close(self) -> None:
        global _running
        with _progress_lock:
            if _running is self:
                _running = None


_progress_lock = threading.Lock()
#: 本进程正在运行的同步（没有为 None）
_running: _Progress | None = None


def sync_progress() -> dict:
    """当前同步进度。本进程在同步：返回方式、阶段、数量；别的实例在同步（只看得到同步锁被占用）：
    running = True、mode 为空；都没有：running = False。"""
    with _progress_lock:
        st = dict(_running.state) if _running is not None else None
    if st is None:
        return {"running": True, "mode": ""} if locks.sync_running() else {"running": False}
    started = st.pop("started_at")
    return {
        "running": True,
        **st,
        "started_at": util.fmt(started),
        "elapsed_sec": max(0, int((util.now() - started).total_seconds())),
    }


# ================================================================== 比对同步


def compare_sync(cu: CurrentUser, trigger: str = "SCHEDULED") -> dict | None:
    """比对同步；拿不到同步锁（已有同步在运行）、自动同步已暂停（定时、进页）或定时未到期时返回 None。
    trigger = SCHEDULED / PAGE / MANUAL；MANUAL（立即比对同步）不看暂停与间隔。"""
    # 先不拿锁地看一眼：后台每分钟检查一次，未到期、已暂停时不必占用同步锁的连接
    if trigger != "MANUAL" and not _auto_due(trigger):
        return None
    held = locks.sync_lock(wait=False)
    if held is None:
        return None
    try:
        # 锁内再确认（多实例：别的实例刚跑完一轮，或刚被暂停）
        if trigger != "MANUAL" and not _auto_due(trigger):
            return None
        progress = _Progress(cu, "COMPARE", trigger)
        try:
            # 本周期调用金蝶（表头、明细、离开快照与反审核复查的按单号查看、状态）共用一次登录
            with k3.session():
                return _compare(cu, trigger, progress)
        finally:
            progress.close()
    finally:
        held.release()


#: 定时比对同步去重的余量（秒）：各实例时钟、触发时刻的细小偏差不至于让本该执行的一次被跳过
SCHEDULE_SLACK_SECONDS = 30


def _auto_due(trigger: str) -> bool:
    """自动同步能否执行：暂停时都不执行；定时触发（SCHEDULED）还须距上次比对同步满一个间隔。

    距上次比对同步（任一触发方式，成功或失败都算）不到一个间隔：定时触发跳过。多实例下每个实例每分钟都检查一次；
    同步锁只防同时执行，靠这一步才不会变成每个间隔同步 N 次（金蝶不可用时也不会 N 倍重试）。
    """
    st = db.one("SELECT last_run_at, interval_minutes, paused FROM sn_sync_state WHERE id = 1") or {}
    if st.get("paused"):
        return False
    if trigger != "SCHEDULED":
        return True
    last = st.get("last_run_at")
    if last is None:
        return True
    gap = max(0, _interval_of(st.get("interval_minutes")) * 60 - SCHEDULE_SLACK_SECONDS)
    return (util.now() - last).total_seconds() >= gap


# ================================================================== 同步设置

#: 页面可设的定时比对同步间隔（分钟）
INTERVAL_MIN, INTERVAL_MAX = 5, 1440
#: 后台检查定时比对同步是否到期的周期（秒）
SCHEDULE_TICK_SECONDS = 60


def _interval_of(stored) -> int:
    """生效的间隔：页面保存过的优先，否则 .env 的 SN_SYNC_INTERVAL_MINUTES。"""
    return int(stored) if stored else settings.sync_interval_minutes


def sync_config() -> dict:
    """同步设置：生效的间隔与来源（PAGE 页面保存 / ENV .env）、.env 的间隔、是否暂停、同步起始日期、最后修改。"""
    st = db.one("SELECT * FROM sn_sync_state WHERE id = 1") or {}
    stored = st.get("interval_minutes")
    since = st.get("start_date")
    return {
        # 同步起始日期：空 = 不限
        "start_date": since.isoformat() if since is not None else None,
        "interval_minutes": _interval_of(stored),
        "source": "PAGE" if stored else "ENV",
        "env_interval_minutes": settings.sync_interval_minutes,
        "paused": bool(st.get("paused")),
        "min_minutes": INTERVAL_MIN,
        "max_minutes": INTERVAL_MAX,
        "updated_by": st.get("config_by"),
        "updated_at": util.fmt(st.get("config_at")),
    }


def _start_date_value(value: str) -> date | None:
    """页面提交的同步起始日期：空串 = 不限（None）；否则须为 YYYY-MM-DD 且不晚于今天
    （晚于今天时新订单一张都进不来）。"""
    v = util.trim(value)
    if not v:
        return None
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise biz(ErrorCode.SYNC_START_DATE_INVALID, value=v) from None
    if len(v) != 10 or d > util.now().date():
        raise biz(ErrorCode.SYNC_START_DATE_INVALID, value=v)
    return d


def save_sync_config(
    cu: CurrentUser, interval_minutes: int | None, paused: bool | None, start_date: str | None = None
) -> dict:
    """改同步设置（只有系统管理员）：不传的项不变（间隔没在页面设置过时仍用 .env）；没有变化不写、不留痕。
    start_date：YYYY-MM-DD 或空串（不限）。下一分钟内生效（起始日期在下一次同步时生效）。"""
    st = db.one("SELECT interval_minutes, paused, start_date FROM sn_sync_state WHERE id = 1") or {}
    old_stored, old_paused, old_start = st.get("interval_minutes"), bool(st.get("paused")), st.get("start_date")
    if interval_minutes is not None and not (INTERVAL_MIN <= interval_minutes <= INTERVAL_MAX):
        raise biz(ErrorCode.SYNC_INTERVAL_INVALID, min=INTERVAL_MIN, max=INTERVAL_MAX)
    new_stored = old_stored if interval_minutes is None else interval_minutes
    new_paused = old_paused if paused is None else paused
    new_start = old_start if start_date is None else _start_date_value(start_date)
    if (new_stored, new_paused, new_start) == (old_stored, old_paused, old_start):
        return sync_config()
    with db.tx():
        db.exec(
            "UPDATE sn_sync_state SET interval_minutes = %s, paused = %s, start_date = %s, config_by = %s, "
            "config_at = %s WHERE id = 1",
            new_stored,
            1 if new_paused else 0,
            new_start,
            cu.emp_no,
            util.now(),
        )
        audit.record(
            cu,
            audit.entry(audit.ORDER_SYNC_CONFIG).info(
                f"interval {_interval_of(old_stored)} -> {_interval_of(new_stored)}"
                f" paused {int(old_paused)} -> {int(new_paused)}"
                f" start {old_start or '-'} -> {new_start or '-'}"
            ),
        )
    return sync_config()


# ================================================================== 同步起始日期


def sync_start_date() -> date | None:
    """同步起始日期（页面「同步设置」保存，建库时默认往前 3 个月）；None = 不限。"""
    return db.scalar("SELECT start_date FROM sn_sync_state WHERE id = 1")


#: .env 的 SN_SYNC_START_MONTHS 没填时：首次启动同步最近 3 个月审核的单据；可填的最大月数
START_MONTHS_DEFAULT, START_MONTHS_MAX = 3, 600


def months_before(d: date, months: int) -> date:
    """d 往前 months 个月的同一天；那个月没有这一天时取月末（如 5 月 31 日往前 3 个月为 2 月 28 / 29 日）。"""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def init_start_date() -> None:
    """启动步骤：建库后第一次同步之前，把同步起始日期写为「今天往前 SN_SYNC_START_MONTHS 个月」（.env，默认 3；
    0 = 不限）。只在从没比对同步、全量重建过，页面也没保存过同步设置时写入；之后的同步按页面「自动同步」设定的日期，
    再改 .env 不生效。值不是 0–600 的整数时拒绝启动，免得用错的范围同步。"""
    raw = settings.sync_start_months_raw
    try:
        months = int(raw) if raw else START_MONTHS_DEFAULT
    except ValueError:
        months = -1
    if not 0 <= months <= START_MONTHS_MAX:
        raise RuntimeError(
            f"SN_SYNC_START_MONTHS「{raw}」不对：须为 0–{START_MONTHS_MAX} 的整数"
            f"（首次启动同步最近几个月审核的单据；0 = 不限；留空 = {START_MONTHS_DEFAULT}）"
        )
    st = db.one("SELECT start_date, last_run_at, last_full_at, config_at FROM sn_sync_state WHERE id = 1")
    if st is None or st["last_run_at"] or st["last_full_at"] or st["config_at"]:
        return
    d = months_before(util.now().date(), months) if months else None
    if st["start_date"] != d:
        db.exec("UPDATE sn_sync_state SET start_date = %s WHERE id = 1", d)
    log.info("sync_start_date_initialized", months=months, start_date=d.isoformat() if d else "-")


def _ledger_bills() -> list[str]:
    """已出号单据（含已离开快照的）：设了同步起始日期时不看日期，照常同步、比对。"""
    return db.column("SELECT bill_no FROM sn_bill_ledger ORDER BY bill_no")


def _remote_heads(since: date | None) -> tuple[dict[str, object], list[str]]:
    """金蝶这边应在快照里的单据（编号 → 修改时间）：起始日期起审核的已审核单据 + 已出号单据中已审核的；
    另返回后一部分里起始日期之前的单据（按单据编号另查到的，业务状态刷新也按单据编号另查它们）。"""
    remote = {h.bill_no: h.modify_time for h in k3.fetch_approved_heads(since)}
    if since is None:
        return remote, []
    outside = [no for no in _ledger_bills() if no not in remote]
    found = k3.fetch_heads_of(outside)
    remote.update({h.bill_no: h.modify_time for h in found})
    return remote, sorted(h.bill_no for h in found)


def _compare(cu: CurrentUser, trigger: str, progress: _Progress) -> dict:
    ts = util.now()
    try:
        since = sync_start_date()
        progress.stage("HEADS")
        remote, outside = _remote_heads(since)
        local = _local_heads()
        changed = [no for no, t in remote.items() if no not in local or t is None or local[no] != t]
        removed = [no for no in local if no not in remote]
        progress.stage("DETAILS", len(changed))
        fetched = _group(k3.fetch_bills(changed, progress.done)) if changed else {}
    except BizError as e:
        _finish(ts, False, e.message, None)
        audit.record_isolated(cu, audit.entry(audit.ORDER_SYNC).fail(e.message).info(f"mode=compare trigger={trigger}"))
        raise
    # 有修改时间、却按单号拉不到明细（期间被反审核）：当作移出
    removed += [no for no in changed if no not in fetched and no in local]
    rows = sum(len(v) for v in fetched.values())
    progress.stage("WRITE")
    with db.tx():
        _replace_bills(fetched, ts)
        _remove_bills(removed)
    notes = changes.after_sync(cu, list(fetched), removed)
    # 反审核中的已出号单据按单号复查（发现重新审核或删除）
    changes.recheck_reversed(cu, set(remote))
    # 状态刷新算在「写入」阶段里（订单页同步进度不另设阶段）
    status_rows = refresh_line_status(since, outside)
    n_bills = len(fetched) + len(removed)
    _finish(ts, True, "", n_bills)
    if n_bills:
        audit.record_isolated(
            cu,
            audit.entry(audit.ORDER_SYNC)
            .count(n_bills)
            .info(
                f"mode=compare trigger={trigger} replaced={len(fetched)} removed={len(removed)} rows={rows}"
                f" status={status_rows}" + ("" if since is None else f" since={since.isoformat()}")
            ),
        )
    else:
        changes.count_daily("ORDER_SYNC_NOCHANGE")
    return {
        "mode": "compare",
        "bills": n_bills,
        "replaced": len(fetched),
        "removed": len(removed),
        "rows": rows,
        "synced_at": util.fmt(ts),
        "attach_k3_filled": notes.count("ATTACH"),
    }


def refresh_line_status(since: date | None = None, outside: list[str] | None = None) -> int | None:
    """业务状态、领料状态（物料行失效用）与金蝶对齐：只更新快照里状态不同的物料行。返回更新的行数；
    拉取失败返回 None（只记日志：状态停在上次的值，订单快照照常）。
    since = 同步起始日期（按日期拉）；outside = 起始日期之前的已出号单据（按单据编号另拉）。"""
    try:
        remote = k3.fetch_line_status(since, outside)
    except BizError as e:
        log.warning("k3_line_status_skipped", reason=e.message)
        return None
    changed = [
        (v[0][:8], v[1][:8], r["bill_no"], r["seq"])
        for r in db.all("SELECT bill_no, seq, biz_status, pick_status FROM sn_prd_mo")
        if (v := remote.get((r["bill_no"], r["seq"]))) is not None and (r["biz_status"], r["pick_status"]) != v
    ]
    for i in range(0, len(changed), 1000):
        db.exec_many(
            "UPDATE sn_prd_mo SET biz_status = %s, pick_status = %s WHERE bill_no = %s AND seq = %s",
            changed[i : i + 1000],
        )
    return len(changed)


def _finish(ts, ok: bool, message: str, bills: int | None) -> None:
    if ok:
        db.exec(
            "UPDATE sn_sync_state SET last_run_at = %s, last_ok = 1, last_message = '', last_bills = %s WHERE id = 1",
            ts,
            bills,
        )
    else:
        db.exec(
            "UPDATE sn_sync_state SET last_run_at = %s, last_ok = 0, last_message = %s WHERE id = 1",
            ts,
            util.cut(message, 500),
        )


def run_scheduled() -> None:
    """后台每分钟检查一次：未暂停且距上次比对同步满一个间隔才执行（多实例：同步锁防同时执行，按上次比对同步时间去重）。"""
    try:
        compare_sync(CurrentUser.system(), "SCHEDULED")
    except BizError as e:
        log.warning("compare_sync_failed", err=e.message)


_page_thread_lock = threading.Lock()


def page_entry_sync(cu: CurrentUser) -> bool:
    """进页同步：后台触发一次比对同步，立即返回；正有同步在运行、自动同步已暂停时跳过（返回 False）。"""
    if not _auto_due("PAGE"):
        return False
    if not _page_thread_lock.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            compare_sync(cu, "PAGE")
        except Exception as e:  # noqa: BLE001
            log.warning("page_sync_failed", err=str(e))
        finally:
            _page_thread_lock.release()

    threading.Thread(target=run, name="sn-page-sync", daemon=True).start()
    return True


# ================================================================== 按单据同步


def sync_bill(cu: CurrentUser, bill_no: str | None) -> dict:
    """不带单据状态条件按单号查询：已审核替换该单；不是已审核移出；查无此单移出。
    设了同步起始日期时：起始日期之前审核、没出过号的已审核单据不进快照（已在的移出），返回 OUT_OF_RANGE。"""
    no = util.trim(bill_no)
    if not no:
        raise biz(ErrorCode.ORDER_BILL_REQUIRED)
    since = sync_start_date()
    held = locks.sync_lock(wait=True)
    if held is None:
        raise biz(ErrorCode.ORDER_SYNC_BUSY)
    progress = _Progress(cu, "BILL", bill_no=no)
    try:
        v = k3.view_bill(no)
        ts = util.now()
        had = db.exists("SELECT EXISTS(SELECT 1 FROM sn_prd_mo WHERE bill_no = %s)", no)
        if v.found and v.doc_status == k3.APPROVED and _before_start(since, v) and changes.ledger(no) is None:
            with db.tx():
                _remove_bills([no])
                audit.record(
                    cu,
                    audit.entry(audit.ORDER_SYNC)
                    .bill(no)
                    .count(1 if had else 0)
                    .info(f"mode=bill out_of_range since={since} approved={util.fmt(v.approve_date) or '-'}"),
                )
            outcome = "OUT_OF_RANGE"
        elif v.found and v.doc_status == k3.APPROVED:
            with db.tx():
                _replace_bills({no: v.rows}, ts)
                audit.record(cu, audit.entry(audit.ORDER_SYNC).bill(no).count(1).info(f"mode=bill rows={len(v.rows)}"))
            changes.after_sync(cu, [no], [])
            outcome = "REPLACED"
        else:
            with db.tx():
                _remove_bills([no])
                audit.record(
                    cu,
                    audit.entry(audit.ORDER_SYNC)
                    .bill(no)
                    .count(1 if had else 0)
                    .info(f"mode=bill found={v.found} status={v.doc_status or '-'}"),
                )
            changes.after_removed(cu, no, v)
            outcome = ("NOT_APPROVED" if had else "NOT_APPROVED_NEW") if v.found else "NOT_FOUND"
    finally:
        progress.close()
        held.release()
    return {
        "mode": "bill",
        "bill_no": no,
        "outcome": outcome,
        "since": since.isoformat() if since is not None else None,
        "doc_status": v.doc_status,
        "rows": len(v.rows) if outcome == "REPLACED" else 0,
        "synced_at": util.fmt(ts),
    }


def _before_start(since: date | None, v: k3.BillView) -> bool:
    """按单据同步：单据审核日期在同步起始日期之前（取不到审核日期也算：批量查询按审核日期过滤时同样拉不到它）。"""
    if since is None:
        return False
    return v.approve_date is None or v.approve_date.date() < since


# ================================================================== 全量重建


def rebuild(cu: CurrentUser) -> dict:
    """全量重建：完整拉取 → 写入新表 → 原子换表；失败整体回滚，旧快照完整保留。
    本次调用金蝶（全部明细、生产组织、重建后离开快照单据的按单号查看）共用一次登录。"""
    with k3.session():
        return _rebuild(cu)


def _rebuild(cu: CurrentUser) -> dict:
    held = locks.sync_lock(wait=True)
    if held is None:
        raise biz(ErrorCode.ORDER_SYNC_BUSY)
    progress = _Progress(cu, "REBUILD")
    try:
        # 总行数金蝶不返回：按当前快照的行数估计（页面显示约百分比）
        since = sync_start_date()
        progress.stage("DETAILS", db.count("SELECT COUNT(*) FROM sn_prd_mo"))
        rows = k3.fetch_all(progress.done, since)
        if since is not None:
            # 起始日期之前的已出号单据按单据编号补拉（不是已审核的拉不到，重建后按离开快照处理，与不设日期时相同）
            got = {r.bill_no for r in rows}
            rows += k3.fetch_bills([no for no in _ledger_bills() if no not in got])
        progress.stage("WRITE")
        try:
            factories.sync_from_k3(cu)
        except Exception as e:  # noqa: BLE001
            # 生产组织同步失败不影响订单快照
            log.warning("factory_sync_during_rebuild_failed", err=str(e))
        ts = util.now()
        with db.connection() as conn, conn.cursor() as c:
            c.execute("DROP TABLE IF EXISTS sn_prd_mo_new")
            c.execute("DROP TABLE IF EXISTS sn_prd_mo_old")
            c.execute("CREATE TABLE sn_prd_mo_new LIKE sn_prd_mo")
        try:
            with db.tx():
                _insert("sn_prd_mo_new", _args(rows, ts))
            with db.connection() as conn, conn.cursor() as c:
                c.execute("RENAME TABLE sn_prd_mo TO sn_prd_mo_old, sn_prd_mo_new TO sn_prd_mo")
                c.execute("DROP TABLE sn_prd_mo_old")
        except Exception:
            with db.connection() as conn, conn.cursor() as c:
                c.execute("DROP TABLE IF EXISTS sn_prd_mo_new")
            raise
        bills = len({r.bill_no for r in rows})
        db.exec("UPDATE sn_sync_state SET last_full_at = %s WHERE id = 1", ts)
        audit.record_isolated(
            cu,
            audit.entry(audit.ORDER_SYNC)
            .count(bills)
            .info(f"mode=rebuild rows={len(rows)}" + ("" if since is None else f" since={since.isoformat()}")),
        )
        changes.after_rebuild(cu)
    finally:
        progress.close()
        held.release()
    return {
        "mode": "rebuild",
        "bills": bills,
        "rows": len(rows),
        "since": since.isoformat() if since is not None else None,
        "synced_at": util.fmt(ts),
    }


# ================================================================== 附件项次、米数（金蝶缺失时在生成页填写）


def edit_lock(count: dict | None) -> str | None:
    """附件项次、米数、产品单位能否在页面修改：物料行现在挂着号时不能改（有已分配的号为 ALLOCATED，否则 GENERATED），
    删掉该行的号后可改（号全部转走了也可改）。不影响转单、拆单、转组织。"""
    if count is None or int(count["gen_count"]) <= 0:
        return None
    if int(count["alloc_count"]) > 0:
        return "ALLOCATED"
    return "GENERATED"


def _check_editable(no: str, seq: int) -> None:
    # 失效的物料行（line_void）不能填写附件项次、米数、产品单位
    line_void.check_not_void([(no, seq)])
    lock = edit_lock(db.one("SELECT * FROM sn_line_count WHERE bill_no = %s AND seq = %s", no, seq))
    if lock == "ALLOCATED":
        raise biz(ErrorCode.LINE_EDIT_ALLOCATED, bill_no=no, seq=seq)
    if lock == "GENERATED":
        raise biz(ErrorCode.LINE_EDIT_GENERATED, bill_no=no, seq=seq)


def _must_line(no: str, seq: int | None) -> dict:
    line = db.one("SELECT * FROM sn_prd_mo WHERE bill_no = %s AND seq = %s", no, seq)
    if line is None:
        raise biz(ErrorCode.ORDER_LINE_NOT_FOUND, bill_no=no, seq=seq)
    return line


#: 物料行补填（sn_line_fill.kind）：页面填写的附件项次、米数、产品单位，每种一行
FILL_ATTACH, FILL_LENGTH, FILL_UNIT = "ATTACH", "LENGTH", "UNIT"

_FILL_GET = "SELECT * FROM sn_line_fill WHERE bill_no = %s AND seq = %s AND kind = %s FOR UPDATE"
_FILL_DEL = "DELETE FROM sn_line_fill WHERE bill_no = %s AND seq = %s AND kind = %s"
#: 米数、产品单位的填写（不用 k3_value，保持空串）
_FILL_UPSERT = (
    "INSERT INTO sn_line_fill(bill_no, seq, kind, manual_value, material_code, filled_by, filled_at, updated_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE manual_value = VALUES(manual_value), "
    "material_code = VALUES(material_code), filled_by = VALUES(filled_by), filled_at = VALUES(filled_at), "
    "updated_at = VALUES(updated_at)"
)


def effective_attach(line: dict, fill: dict | None) -> tuple[str, str]:
    """附件项次的生效值与来源：MANUAL 页面填写（金蝶有值时也可改，优先）/ K3 金蝶值 / EMPTY 待填写（必填，不能生成）。
    填写后同序号的物料变了，填写值作废。"""
    if fill is not None and fill["material_code"] == (line.get("material_code") or ""):
        return fill["manual_value"], "MANUAL"
    k3v = util.trim(line.get("attach_no"))
    if k3v:
        return k3v, "K3"
    return "", "EMPTY"


def fill_attach(cu: CurrentUser, bill_no: str | None, seq: int | None, value: str | None) -> dict:
    """填写附件项次（必填）：金蝶为空时须填写；金蝶有值时也可改（页面值优先，留空即改回金蝶值）。
    物料行有号后不能改。值不写回金蝶。
    生成时附件项次写到号上（之后转单、转组织不变），随 MES 报文下发，也列在 SN 导出文件中。
    k3_value 记下填写时看到的金蝶值：金蝶之后返回不同的值时才提醒（见 changes._attach_k3）。"""
    no = util.trim(bill_no)
    v = util.trim(value)
    if len(v) > 64:
        raise biz(ErrorCode.ATTACH_INVALID)
    line = _must_line(no, seq)
    cu.check_write(line["org_code"])
    with locks.with_pi_lock(line["pi"]), db.tx():
        line = _must_line(no, seq)
        k3v = util.trim(line["attach_no"])
        if not v and not k3v:
            raise biz(ErrorCode.ATTACH_INVALID)
        _check_editable(no, line["seq"])
        prev = db.one(_FILL_GET, no, seq, FILL_ATTACH)
        now = util.now()
        if not v:
            # 留空：撤掉页面填写，改回金蝶值
            db.exec(_FILL_DEL, no, seq, FILL_ATTACH)
        else:
            db.exec(
                "INSERT INTO sn_line_fill(bill_no, seq, kind, manual_value, material_code, k3_value, filled_by, "
                "filled_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE "
                "manual_value = VALUES(manual_value), material_code = VALUES(material_code), "
                "k3_value = VALUES(k3_value), filled_by = VALUES(filled_by), "
                "filled_at = VALUES(filled_at), updated_at = VALUES(updated_at)",
                no,
                seq,
                FILL_ATTACH,
                v,
                line["material_code"],
                k3v,
                cu.emp_no,
                now,
                now,
            )
        audit.record(
            cu,
            audit.entry(audit.ORDER_ATTACH_FILL)
            .bill(no)
            .pi(line["pi"])
            .factory(line["org_code"])
            .material(line["material_code"])
            .info(f"seq={seq} {'' if prev is None else prev['manual_value']} -> {v or f'K3:{k3v}'}"),
        )
    return _line_view_of(line)


#: 米数来源：金蝶为空、页面也没填过——规则带米数时须在页面填写才能生成
LENGTH_EMPTY = "EMPTY"


def effective_length(line: dict, fill: dict | None) -> tuple[str, str]:
    """米数（字符串，原样使用）的生效值与来源：MANUAL 页面填写（任何情况下都可选改，优先）/
    K3 金蝶值（原样使用，含中文也照用）/ EMPTY 金蝶为空且未填写（规则带米数时不能生成，须在页面填写）。"""
    if fill is not None and fill["material_code"] == (line.get("material_code") or ""):
        return fill["manual_value"], "MANUAL"
    k3v = codec.clean_length(line.get("length_raw"))
    if k3v is not None:
        return k3v, "K3"
    return "", LENGTH_EMPTY


def _length_value(value: str | None) -> str | None:
    """填写的米数：字符串原样保存（去首尾空格），不超过 64 字、不能含中文；留空返回 None（清除填写，改回金蝶值）。"""
    v = codec.clean_length(value)
    if v is not None and len(v) > 64:
        raise biz(ErrorCode.LENGTH_FILL_INVALID)
    if v is not None and codec.has_chinese(v):
        raise biz(ErrorCode.LENGTH_FILL_CHINESE, value=v)
    return v


def fill_length(cu: CurrentUser, bill_no: str | None, seq: int | None, value: str | None) -> dict:
    """填写米数（金蝶为空时规则带米数则必填；金蝶有值时可选改，留空或填回金蝶值即改回金蝶值）；
    物料行有号后不能改。值不写回金蝶。"""
    no = util.trim(bill_no)
    v = _length_value(value)
    line = _must_line(no, seq)
    cu.check_write(line["org_code"])
    with locks.with_pi_lock(line["pi"]), db.tx():
        line = _must_line(no, seq)
        _check_editable(no, line["seq"])
        prev = db.one(_FILL_GET, no, seq, FILL_LENGTH)
        now = util.now()
        if v is None or v == codec.clean_length(line["length_raw"]):
            v = None
            db.exec(_FILL_DEL, no, seq, FILL_LENGTH)
        else:
            db.exec(_FILL_UPSERT, no, seq, FILL_LENGTH, v, line["material_code"], cu.emp_no, now, now)
        if (None if prev is None else prev["manual_value"]) != v:
            audit.record(
                cu,
                audit.entry(audit.ORDER_LENGTH_FILL)
                .bill(no)
                .pi(line["pi"])
                .factory(line["org_code"])
                .material(line["material_code"])
                .info(f"seq={seq} {'' if prev is None else prev['manual_value']} -> {v or ''}"),
            )
    return _line_view_of(line)


#: 产品单位来源：金蝶为空、页面也没填过——规则带单位时须在页面填写才能生成
UNIT_EMPTY = "EMPTY"


def effective_unit(line: dict, fill: dict | None) -> tuple[str, str]:
    """产品单位（字符串，原样使用）的生效值与来源：MANUAL 页面填写（任何情况下都可选改，优先）/
    K3 金蝶值（原样使用，含中文（条、个等）也照用）/ EMPTY 金蝶为空且未填写（规则带单位时不能生成，须在页面填写）。"""
    if fill is not None and fill["material_code"] == (line.get("material_code") or ""):
        return fill["manual_value"], "MANUAL"
    k3v = util.trim(line.get("unit"))
    if k3v:
        return k3v, "K3"
    return "", UNIT_EMPTY


def _unit_value(value: str | None) -> str | None:
    """填写的产品单位：字符串原样保存（去首尾空格），不超过 64 字、不能含中文（如 M、m、L、PCS）；
    留空返回 None（清除填写，改回金蝶值）。"""
    v = util.trim(value)
    if not v:
        return None
    if len(v) > 64:
        raise biz(ErrorCode.UNIT_FILL_INVALID)
    if codec.has_chinese(v):
        raise biz(ErrorCode.UNIT_FILL_CHINESE, value=v)
    return v


def fill_unit(cu: CurrentUser, bill_no: str | None, seq: int | None, value: str | None) -> dict:
    """填写产品单位（金蝶为空时规则带单位则必填；金蝶有值时可选改，留空或填回金蝶值即改回金蝶值）；
    填写的值不能含中文（如 M、m、L）；物料行有号后不能改。值不写回金蝶。"""
    no = util.trim(bill_no)
    v = _unit_value(value)
    line = _must_line(no, seq)
    cu.check_write(line["org_code"])
    with locks.with_pi_lock(line["pi"]), db.tx():
        line = _must_line(no, seq)
        _check_editable(no, line["seq"])
        prev = db.one(_FILL_GET, no, seq, FILL_UNIT)
        now = util.now()
        if v is None or v == util.trim(line["unit"]):
            v = None
            db.exec(_FILL_DEL, no, seq, FILL_UNIT)
        else:
            db.exec(_FILL_UPSERT, no, seq, FILL_UNIT, v, line["material_code"], cu.emp_no, now, now)
        if (None if prev is None else prev["manual_value"]) != v:
            audit.record(
                cu,
                audit.entry(audit.ORDER_UNIT_FILL)
                .bill(no)
                .pi(line["pi"])
                .factory(line["org_code"])
                .material(line["material_code"])
                .info(f"seq={seq} {'' if prev is None else prev['manual_value']} -> {v or ''}"),
            )
    return _line_view_of(line)


def _line_view_of(line: dict) -> dict:
    k = (line["bill_no"], line["seq"])
    counts, fills, lens, units = line_extras([k])
    return line_view(line, counts.get(k), fills.get(k), lfill=lens.get(k), ufill=units.get(k))


#: 物料行在本系统做的配置：手填的附件项次、手填的米数、手填的产品单位（规则按单据登记，见 sn 的 rules.effective_regs，
#: 在生成页「选规则」改选）
_LINE_CONFIG = (
    (FILL_ATTACH, "attach"),
    (FILL_LENGTH, "length"),
    (FILL_UNIT, "unit"),
)


def revoke_config(cu: CurrentUser, pi_in: str | None, lines_in: list[dict] | None) -> dict:
    """恢复默认值（生成页底部「恢复默认值」按钮，原「撤销配置」，可多行，不分页签）：所选物料行中还没有号的，
    手填的附件项次、手填的米数、手填的产品单位一并删除，恢复为未配置（取金蝶值，金蝶为空时待填写）。
    规则（PI 默认规则、单据规则）不在这里撤销（删号、恢复默认值都不动规则）。
    有号的行不动（有号的行先删号）。一个事务内完成。返回撤销了配置的行数与因有号跳过的行数。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    keys = {(util.trim(x.get("bill_no")), int(x.get("seq") or 0)) for x in lines_in or []}
    if not keys:
        raise biz(ErrorCode.RULE_LINE_REQUIRED)
    with locks.with_pi_lock(pi), db.tx():
        rows = [
            r
            for r in db.all("SELECT * FROM sn_prd_mo WHERE pi = %s ORDER BY bill_no, seq", pi)
            if (r["bill_no"], r["seq"]) in keys
        ]
        if len(rows) != len(keys):
            raise biz(ErrorCode.GEN_SCOPE_INVALID)
        cu.check_write(*{r["org_code"] for r in rows})
        # 失效的物料行（line_void）不能恢复默认值
        vrule = line_void.current()
        bad = sorted((r["bill_no"], r["seq"]) for r in rows if vrule.is_void(r))
        if bad:
            raise biz(ErrorCode.LINE_VOID, bill_no=bad[0][0], seq=bad[0][1])
        counts = line_counts([(r["bill_no"], r["seq"]) for r in rows])
        free = [r for r in rows if edit_lock(counts.get((r["bill_no"], r["seq"]))) is None]
        done: list[tuple[dict, list[str]]] = []
        for r in free:
            gone = [kind for fill_kind, kind in _LINE_CONFIG if db.exec(_FILL_DEL, r["bill_no"], r["seq"], fill_kind)]
            if gone:
                done.append((r, gone))
        if done:
            one = lambda k: done[0][0][k] if len({r[k] for r, _ in done}) == 1 else None  # noqa: E731
            audit.record(
                cu,
                audit.entry(audit.LINE_CONFIG_REVOKE)
                .pi(pi)
                .bill(one("bill_no"))
                .factory(one("org_code"))
                .count(len(done))
                .info(" ".join(f"{r['bill_no']}/{r['seq']}:{'+'.join(g)}" for r, g in done)),
            )
    return {"pi_no": pi, "revoked": len(done), "skipped": len(rows) - len(free)}


# ================================================================== 查询


def _scope(cu: CurrentUser, factory: str | None, col: str = "m.org_code") -> tuple[str, list]:
    facs = cu.read_factories(factory)
    return factories.scope_sql(facs, col)


def _bill_filter(cu: CurrentUser, q: str | None, customer: str | None, pi: str | None, factory: str | None):
    """订单页左表筛选（m = sn_prd_mo）：客户编码为空的单据照常显示；绑定的账户只看本组织。"""
    where = " WHERE 1=1"
    args: list = []
    text = util.trim(q)
    if text:
        where += (
            " AND m.bill_no IN (SELECT x.bill_no FROM sn_prd_mo x WHERE x.bill_no LIKE %s OR x.pi LIKE %s"
            " OR x.po LIKE %s OR x.material_code LIKE %s OR x.customer_code LIKE %s)"
        )
        like = util.like_any(text)
        args += [like] * 5
    if not util.blank(customer):
        where += " AND m.customer_code = %s"
        args.append(util.trim(customer))
    if not util.blank(pi):
        where += " AND m.pi = %s"
        args.append(util.trim(pi))
    fsql, fargs = _scope(cu, factory)
    return where + fsql, args + fargs


def list_bills(
    cu: CurrentUser, q: str | None, customer: str | None, pi: str | None, factory: str | None, page: util.Page
) -> dict:
    """左表：每张单据一行，金蝶修改日期新的在前（同一时间按单据编号大的在前）；订单数量、已生成、可生成（额度）按物料行汇总。"""
    where, args = _bill_filter(cu, q, customer, pi, factory)
    total = db.count("SELECT COUNT(DISTINCT m.bill_no) FROM sn_prd_mo m" + where, *args)
    # 一条 SQL：子查询 p 只按排序字段选出本页的单据编号（不连计数表、不做汇总，可只读索引），外层只对这一页的单据汇总；
    # 同一条语句读同一份数据。顺序、各列的值与一次汇总全表相同（关键字按整张单据筛，外层其余条件照用）
    where2, args2 = _bill_filter(cu, None, customer, pi, factory)
    order = "MAX(m.modify_time) IS NULL, MAX(m.modify_time) DESC, m.bill_no DESC"
    rows = db.all(
        "SELECT m.bill_no, MAX(m.customer_code) customer_code, MAX(m.po) po, MAX(m.pi) pi, MAX(m.org_code) org_code, "
        "MAX(m.org_name) org_name, MAX(m.modify_time) modify_time, SUM(FLOOR(m.qty)) total_qty, COUNT(*) line_count, "
        "GROUP_CONCAT(DISTINCT NULLIF(m.dept_name, '') ORDER BY m.dept_name SEPARATOR '、') dept_name, "
        "SUM(COALESCE(c.gen_count, 0)) gen_sum, "
        "SUM(GREATEST(FLOOR(m.qty) - COALESCE(c.own_generated, 0), 0)) quota "
        "FROM (SELECT m.bill_no FROM sn_prd_mo m"
        + where
        + " GROUP BY m.bill_no ORDER BY "
        + order
        + " LIMIT %s, %s) p JOIN sn_prd_mo m ON m.bill_no = p.bill_no "
        "LEFT JOIN sn_line_count c ON c.bill_no = m.bill_no AND c.seq = m.seq"
        + where2
        + " GROUP BY m.bill_no ORDER BY "
        + order,
        *args,
        page.offset,
        page.size,
        *args2,
    )
    states = changes.bill_states([r["bill_no"] for r in rows])
    items = [
        {
            "bill_no": r["bill_no"],
            "customer_code": r["customer_code"],
            "po": r["po"],
            "pi": r["pi"],
            "org_code": r["org_code"],
            "org_name": r["org_name"],
            "dept_name": r["dept_name"] or "",
            # 快照只含已审核单据：单据状态一律为 C（已审核）
            "doc_status": k3.APPROVED,
            "modify_time": k3_time(r["modify_time"]),
            "total_qty": int(r["total_qty"] or 0),
            "line_count": int(r["line_count"]),
            "generated_qty": int(r["gen_sum"] or 0),
            "quota": int(r["quota"] or 0),
            **states.get(r["bill_no"], changes.EMPTY_STATE),
        }
        for r in rows
    ]
    return util.page_result(items, total, page)


def line_view(
    r: dict,
    count: dict | None = None,
    fill: dict | None = None,
    rule: dict | None = None,
    lfill: dict | None = None,
    ufill: dict | None = None,
) -> dict:
    qty = sn_qty(r)
    own = 0 if count is None else int(count["own_generated"])
    attach, attach_src = effective_attach(r, fill)
    length, length_src = effective_length(r, lfill)
    unit, unit_src = effective_unit(r, ufill)
    return {
        "bill_no": r["bill_no"],
        "seq": r["seq"],
        "customer_code": r["customer_code"],
        "pi": r["pi"],
        "po": r["po"],
        "org_code": r["org_code"],
        "org_name": r["org_name"],
        "attach_no": attach,
        "attach_source": attach_src,
        "attach_k3": r["attach_no"],
        "attach_manual": None if fill is None else fill["manual_value"],
        "attach_k3_conflict": fill is not None and bool(r["attach_no"]) and r["attach_no"] != fill["manual_value"],
        "material_code": r["material_code"],
        "material_name": r["material_name"],
        "length_raw": r["length_raw"],
        "length": length,
        "length_source": length_src,
        "length_manual": None if lfill is None else lfill["manual_value"],
        "unit_raw": r.get("unit") or "",
        "unit": unit,
        "unit_source": unit_src,
        "unit_manual": None if ufill is None else ufill["manual_value"],
        "qty": qty,
        # 只显示的金蝶字段（不参与生成、比对）
        "customer_pn": r.get("customer_pn") or "",
        "customer_desc": r.get("customer_desc") or "",
        "spec_desc": r.get("spec_desc") or "",
        "material_spec": r.get("material_spec") or "",
        "dept_code": r.get("dept_code") or "",
        "dept_name": r.get("dept_name") or "",
        "generated_qty": 0 if count is None else int(count["gen_count"]),
        "own_generated_qty": own,
        "allocated_qty": 0 if count is None else int(count["alloc_count"]),
        "edit_lock": edit_lock(count),
        "quota": max(0, qty - own),
        "rule": rule,
        "modify_time": k3_time(r.get("modify_time")),
        "synced_at": util.fmt(r["synced_at"]),
    }


def k3_time(v) -> str | None:
    """金蝶修改日期按金蝶返回的时间原样显示（不是本系统的 UTC 时间，不做时区换算）。"""
    return None if v is None else v.strftime("%Y-%m-%d %H:%M:%S")


def sn_qty(line: dict) -> int:
    """物料行数量：有小数时按整数部分计。"""
    q = line.get("qty")
    return 0 if q is None else max(0, int(Decimal(q)))


def _by_line(table: str, keys: list[tuple[str, int]]) -> dict:
    """按物料行存的附表（计数）中这些单据的行：(bill, seq) → 行。"""
    if not keys:
        return {}
    bills = sorted({k[0] for k in keys})
    return {
        (r["bill_no"], r["seq"]): r
        for r in db.all(f"SELECT * FROM {table} WHERE bill_no IN ({marks(len(bills))})", *bills)
    }


def line_counts(keys: list[tuple[str, int]]) -> dict:
    return _by_line("sn_line_count", keys)


def _fills(keys: list[tuple[str, int]], *kinds: str) -> list[dict]:
    """页面填写（sn_line_fill）中这些单据的行，一次查出所列的几种：每种一个 (bill, seq) → 行，顺序同 kinds。"""
    out: list[dict] = [{} for _ in kinds]
    if not keys:
        return out
    bills = sorted({k[0] for k in keys})
    at = {k: i for i, k in enumerate(kinds)}
    for r in db.all(
        f"SELECT * FROM sn_line_fill WHERE bill_no IN ({marks(len(bills))}) AND kind IN ({marks(len(kinds))})",
        *bills,
        *kinds,
    ):
        out[at[r["kind"]]][(r["bill_no"], r["seq"])] = r
    return out


def line_extras(keys: list[tuple[str, int]]) -> tuple[dict, dict, dict, dict]:
    """物料行计数、页面填写的附件项次、米数与产品单位：(bill, seq) → 行。"""
    fills, lens, units = _fills(keys, FILL_ATTACH, FILL_LENGTH, FILL_UNIT)
    return line_counts(keys), fills, lens, units


def effective_lines(ls: list[dict]) -> list[dict]:
    """物料行带上生效的附件项次（eff_attach）与米数（eff_length），含页面填写的（转移按同物料编码、同附件项次匹配目标行）。"""
    keys = [(r["bill_no"], r["seq"]) for r in ls]
    fills, lens = _fills(keys, FILL_ATTACH, FILL_LENGTH)
    return [
        {
            **r,
            "eff_attach": effective_attach(r, fills.get((r["bill_no"], r["seq"])))[0],
            "eff_length": effective_length(r, lens.get((r["bill_no"], r["seq"])))[0],
        }
        for r in ls
    ]


def lines(bill_no: str | None) -> list[dict]:
    return db.all("SELECT * FROM sn_prd_mo WHERE bill_no = %s ORDER BY seq ASC", util.trim(bill_no))


def lines_of(cu: CurrentUser, bill_no: str | None) -> dict:
    """右表：该单表头与各物料行（序号、附件项次、物料、米数、产品单位、数量、已生成、可生成、SN 规则）。
    SN 规则列由 SN 模块经扩展点提供（app/modules/order/extensions.py）。"""
    from app.modules.order import extensions

    ls = lines(bill_no)
    if not ls:
        raise biz(ErrorCode.ORDER_NOT_FOUND, bill_no=util.trim(bill_no))
    cu.check_read(ls[0]["org_code"])
    keys = [(r["bill_no"], r["seq"]) for r in ls]
    counts, fills, lens, units = line_extras(keys)
    rmap = extensions.line_rules(ls[0]["pi"], keys)
    h = ls[0]
    return {
        "bill_no": h["bill_no"],
        "pi": h["pi"],
        "po": h["po"],
        "customer_code": h["customer_code"],
        "org_code": h["org_code"],
        "org_name": h["org_name"],
        "dept_name": "、".join(sorted({r["dept_name"] for r in ls if r.get("dept_name")})),
        "doc_status": k3.APPROVED,
        "modify_time": k3_time(h["modify_time"]),
        "state": changes.bill_states([h["bill_no"]]).get(h["bill_no"], changes.EMPTY_STATE),
        "lines": [
            line_view(r, counts.get(k), fills.get(k), rmap.get(k), lens.get(k), units.get(k))
            for r, k in zip(ls, keys, strict=True)
        ],
    }


def departments(cu: CurrentUser, factory: str | None) -> list[dict]:
    """生产部门（组织管理页，只读）：订单快照里出现过的生产车间（金蝶明细 FWorkShopID），
    按生产组织列出单据数、物料行数。"""
    fsql, fargs = _scope(cu, factory)
    rows = db.all(
        "SELECT m.org_code, MAX(m.org_name) org_name, m.dept_code, MAX(m.dept_name) dept_name, "
        "COUNT(DISTINCT m.bill_no) bills, COUNT(*) line_count, MAX(m.modify_time) modify_time "
        "FROM sn_prd_mo m WHERE m.dept_code <> ''" + fsql + " GROUP BY m.org_code, m.dept_code "
        "ORDER BY m.org_code, m.dept_code",
        *fargs,
    )
    return [
        {
            "org_code": r["org_code"],
            "org_name": r["org_name"],
            "dept_code": r["dept_code"],
            "dept_name": r["dept_name"],
            "bills": int(r["bills"]),
            "line_count": int(r["line_count"]),
            "modify_time": k3_time(r["modify_time"]),
        }
        for r in rows
    ]


def meta(cu: CurrentUser) -> dict:
    """顶部：最近同步时间、快照单据数和物料行数、客户为空的单据数（照常显示、照常流转，只作提示）、附件项次待填写行数、
    比对同步状态、未处理提醒数。"""
    fsql, fargs = _scope(cu, None)
    m = db.one(
        "SELECT MAX(m.synced_at) ts, COUNT(DISTINCT m.bill_no) bills, "
        "COUNT(*) row_count, COUNT(DISTINCT CASE WHEN m.customer_code = '' THEN m.bill_no END) empty_customer "
        "FROM sn_prd_mo m WHERE 1=1" + fsql,
        *fargs,
    )
    pending_attach = db.count(
        "SELECT COUNT(*) FROM sn_prd_mo m LEFT JOIN sn_line_fill a ON a.bill_no = m.bill_no AND a.seq = m.seq "
        "AND a.kind = 'ATTACH' "
        "WHERE m.attach_no = '' AND (a.bill_no IS NULL OR a.material_code <> m.material_code)" + fsql,
        *fargs,
    )
    st = db.one("SELECT * FROM sn_sync_state WHERE id = 1") or {}
    return {
        "synced_at": util.fmt(m["ts"]),
        "bills": int(m["bills"] or 0),
        "rows": int(m["row_count"] or 0),
        "empty_customer_bills": int(m["empty_customer"] or 0),
        "attach_pending": pending_attach,
        "compare": {
            "last_run_at": util.fmt(st.get("last_run_at")),
            "last_ok": None if st.get("last_ok") is None else bool(st["last_ok"]),
            "last_message": st.get("last_message") or "",
            "last_bills": st.get("last_bills"),
            "last_full_at": util.fmt(st.get("last_full_at")),
            "interval_minutes": _interval_of(st.get("interval_minutes")),
            "paused": bool(st.get("paused")),
        },
        "open_alerts": changes.open_alert_count(cu),
    }


def customers(cu: CurrentUser, q: str | None) -> list[str]:
    """快照中出现过的客户编码；绑定的账户只看本组织订单的客户。"""
    sql = "SELECT DISTINCT m.customer_code FROM sn_prd_mo m WHERE m.customer_code <> ''"
    args: list = []
    text = util.trim(q)
    if text:
        sql += " AND m.customer_code LIKE %s"
        args.append(util.like_any(text))
    fsql, fargs = _scope(cu, None)
    return db.column(sql + fsql + " ORDER BY m.customer_code LIMIT 200", *args, *fargs)


# ================================================================== 其他服务用的订单视图


@dataclass(frozen=True)
class Bill:
    """快照中的一张订单：表头取自首行，物料行按序号。"""

    bill_no: str
    customer_code: str
    po: str
    pi: str
    org_code: str
    org_name: str
    lines: list[dict]


def bill(bill_no: str | None) -> Bill | None:
    ls = lines(bill_no)
    if not ls:
        return None
    h = ls[0]
    return Bill(h["bill_no"], h["customer_code"], h["po"], h["pi"], h["org_code"], h["org_name"], ls)


def must_bill(bill_no: str | None) -> Bill:
    b = bill(bill_no)
    if b is None:
        raise biz(ErrorCode.ORDER_NOT_FOUND, bill_no=util.trim(bill_no))
    return b


def snapshot_orgs(bill_nos) -> dict[str, str]:
    """多张单据在快照中的生产组织编号（一条 SQL 取齐）；不在快照的不在结果里。"""
    nos = sorted(set(bill_nos))
    if not nos:
        return {}
    found = {
        r["bill_no"].casefold(): r["org"]
        for r in db.all(
            f"SELECT bill_no, MAX(org_code) org FROM sn_prd_mo WHERE bill_no IN ({marks(len(nos))}) GROUP BY bill_no",
            *nos,
        )
    }
    return {no: found[no.casefold()] for no in nos if no.casefold() in found}


def bill_org_names(bill_nos) -> dict[str, tuple[str, str]]:
    """各单据所属的生产组织（编号, 名称）：快照中的；已离开快照的取已出号单据台账（与 bill_orgs 同一口径）。
    都没有的单据不在结果里。"""
    nos = sorted({b for b in bill_nos if b})
    if not nos:
        return {}
    found = {
        r["bill_no"]: (r["org_code"] or "", r["org_name"] or "")
        for r in db.all(
            f"SELECT bill_no, MAX(org_code) org_code, MAX(org_name) org_name FROM sn_prd_mo "
            f"WHERE bill_no IN ({marks(len(nos))}) GROUP BY bill_no",
            *nos,
        )
    }
    gone = [n for n in nos if n not in found]
    if gone:
        found.update(
            (r["bill_no"], (r["org_code"] or "", r["org_name"] or ""))
            for r in db.all(
                f"SELECT bill_no, org_code, org_name FROM sn_bill_ledger WHERE bill_no IN ({marks(len(gone))})", *gone
            )
        )
    return found


def bill_orgs(bill_nos) -> set[str]:
    """单据的生产组织（每张单据只有一个）：快照中的；已离开快照的取已出号单据台账。"""
    nos = sorted({b for b in bill_nos if b})
    if not nos:
        return set()
    ph = marks(len(nos))
    found = {
        r["bill_no"]: r["org_code"]
        for r in db.all(f"SELECT DISTINCT bill_no, org_code FROM sn_prd_mo WHERE bill_no IN ({ph})", *nos)
    }
    gone = [n for n in nos if n not in found]
    if gone:
        found.update(
            (r["bill_no"], r["org_code"])
            for r in db.all(
                f"SELECT bill_no, org_code FROM sn_bill_ledger WHERE bill_no IN ({marks(len(gone))})", *gone
            )
        )
    return {found.get(n) or "-" for n in nos}


def customer_of_pi(pi: str) -> str | None:
    v = db.column(
        "SELECT customer_code FROM sn_prd_mo WHERE pi = %s AND customer_code <> '' ORDER BY bill_no LIMIT 1", pi
    )
    return v[0] if v else None


def targets(q: str | None, limit: int, pi: str | None = None) -> list[dict]:
    """转单、转组织目标候选：快照中的物料行（生产组织 + 客户 + PI + 单据 + 序号 + 物料 + 附件项次 + 生效米数）；
    pi 精确匹配（选定目标 PI 后列出它的单据与物料行）。"""
    text = util.trim(q)
    args: list = []
    where = " WHERE m.pi <> ''"
    if util.trim(pi):
        where += " AND m.pi = %s"
        args.append(util.trim(pi))
    if text:
        where += " AND (m.pi LIKE %s OR m.bill_no LIKE %s OR m.material_code LIKE %s OR m.customer_code LIKE %s)"
        like = util.like_any(text)
        args += [like] * 4
    rows = db.all(
        "SELECT m.* FROM sn_prd_mo m" + where + " ORDER BY m.pi, m.bill_no, m.seq LIMIT %s",
        *args,
        min(max(limit, 1), 200),
    )
    keys = [(r["bill_no"], r["seq"]) for r in rows]
    fills, lens = _fills(keys, FILL_ATTACH, FILL_LENGTH)
    # 别的模块补的字段（SN：双 SN 的 PI 各行是否不生成 SN2，转移弹窗提前置灰；见 app/modules/order/extensions.py）
    from app.modules.order import extensions

    extras = extensions.target_extras([(r["pi"], r["bill_no"], r["seq"]) for r in rows])
    return [
        {
            "org_code": r["org_code"],
            "org_name": r["org_name"],
            "customer_code": r["customer_code"],
            "pi": r["pi"],
            "bill_no": r["bill_no"],
            "seq": r["seq"],
            "material_code": r["material_code"],
            "material_name": r["material_name"],
            "attach_no": effective_attach(r, fills.get((r["bill_no"], r["seq"])))[0],
            "length": effective_length(r, lens.get((r["bill_no"], r["seq"])))[0],
            **extras.get((r["bill_no"], r["seq"]), {}),
        }
        for r in rows
    ]
