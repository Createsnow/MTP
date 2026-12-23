"""按单据人工确认（5.2.5 第 7 条）：所选单据还没推送成功的号一次全部记为已推送，不再发给 MES，单据随之变为已分配。

只要有待推送的号就能确认，不看推送到哪一步、为什么失败、推送过几次；MES 里有没有这些号由操作人核对，列表给出
MES 应有枚数、推送情况、暂停交付、待分配、删过的号供参考。待分配的号还没有生产组织，不在内。

每步一批，各自提交：
- 没入批的号（含暂停交付）建批，当场记为人工确认：批次号、明细、原因、依据都留着，发送次数为 0；
- 已入批的，批里的号都属于所选单据时整批人工确认；还有没选的单据时拆开，选了的移到新批次当场确认。原批次的内容
  写定后不能改，再推就会把选了的号一起发出去，所以作废，没选的号重新组批推送；只有 MES 已收到或已取走、还没给
  结论的留着等结论：换批次号重发会被报「SN已存在」。

先处理没入批的，后处理批次，批次从新到旧：挡着该 PI 推送的是最早的一批，放在最后，中途停下时剩下的号不会接着发出去。
推送、MES 拉取不拿 PI 操作锁，处理期间可能把没入批的号取走建批：最后按现状重数，剩下的由页面接着调。
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from functools import partial

import pymysql

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, is_lock_conflict, marks, retry_deadlock
from app.modules.org.services import factories
from app.modules.sn.services import bill_stats
from app.modules.sn.services.delivery.batches import (
    FAILED,
    IS_DELIVERY,
    TYPE_SQL,
    UNCONFIRMED,
    build_bill,
    must_batch,
    split_bills,
)
from app.modules.sn.services.delivery.manual import after_void, check_manual, confirm_in_tx, void_in_tx
from app.modules.sn.services.delivery.receipts import wake_task
from app.platform import locks

#: 当场确认的批次每批枚数：不发给 MES，不受组织单批枚数限制
BATCH_SIZE = 5000
#: 一次请求最多处理多少秒：没处理完的由页面接着调（页面请求 120 秒超时；期间持有 PI 操作锁）
BUDGET_SECONDS = 15.0
#: 列表每页最多多少张单据
MAX_ROWS = 200

#: 没有结论的交付批次；其中已停下、不会自动再推的
_OPEN = f"result IN ('UNCONFIRMED', 'FAILED') AND {IS_DELIVERY}"
_STOPPED = "(result = 'FAILED' OR push_state = 'EXHAUSTED')"
#: 列表上附的批次字段
_BATCH_COLS = ("batch_no", "result", "push_state", "fail_reason")

#: 处理的一步：返回（确认的枚数，提交后要做的）
_Step = Callable[[], tuple[int, Callable[[], None] | None]]


def list_bills(cu: CurrentUser, factory: str | None, pi: str | None, bill: str | None, page: util.Page) -> dict:
    """有待推送号的单据（每个组织一行），推送已停下的 PI 在前。expect = 已推送 + 待确认，即 MES 应有的枚数；
    batch_no 等为挡着该 PI 的批次，没有时为空。PI、单据编号按部分字符查。"""
    bill_stats.refresh()
    page = util.Page(page.page, min(page.size, MAX_ROWS))
    cond, args = factories.scope_sql(cu.read_factories(factory), "s.factory_code")
    for col, v in (("s.pi_no", pi), ("s.bill_no", bill)):
        if util.trim(v):
            cond += f" AND {col} LIKE %s"
            args.append(util.like_any(util.trim(v)))
    total = db.count(f"SELECT COUNT(*) FROM sn_bill_stat s WHERE s.to_push > 0{cond}", *args)
    # x：推送已停下的 PI。先查齐再关联：排序时逐张单据去查批次，单据多了很慢
    rows = db.all(
        "SELECT s.factory_code, s.pi_no, s.bill_no, s.alloc_qty, s.to_push, s.suspended, p.pending FROM sn_bill_stat s "
        "LEFT JOIN sn_bill_stat p ON p.pi_no = s.pi_no AND p.bill_no = s.bill_no AND p.org_key = '' "
        f"LEFT JOIN (SELECT DISTINCT factory_code, pi_no FROM sn_delivery_batch WHERE {_OPEN} AND {_STOPPED}) x "
        f"ON x.factory_code = s.factory_code AND x.pi_no = s.pi_no WHERE s.to_push > 0{cond} "
        "ORDER BY x.pi_no IS NOT NULL DESC, s.pi_no, s.bill_no, s.org_key LIMIT %s, %s",
        *args,
        page.offset,
        page.size,
    )
    blocking = _blocking({r["pi_no"] for r in rows})
    deleted = _deleted({r["bill_no"] for r in rows})
    items = [
        {
            "factory_code": r["factory_code"],
            "pi_no": r["pi_no"],
            "bill_no": r["bill_no"],
            "pushed": int(r["alloc_qty"] - r["to_push"]),
            "todo": int(r["to_push"]),
            "expect": int(r["alloc_qty"]),
            "suspended": int(r["suspended"]),
            "pending": int(r["pending"] or 0),
            "deleted": deleted.get(r["bill_no"], 0),
            **blocking.get((r["factory_code"], r["pi_no"]), dict.fromkeys(_BATCH_COLS)),
        }
        for r in rows
    ]
    return util.page_result(items, total, page)


def _blocking(pis: set[str]) -> dict[tuple[str, str], dict]:
    """（组织，PI）→ 没有结论的批次：已停下的优先，其次最早的。"""
    out: dict[tuple[str, str], dict] = {}
    if not pis:
        return out
    for b in db.all(
        f"SELECT factory_code, pi_no, {', '.join(_BATCH_COLS)} FROM sn_delivery_batch "
        f"WHERE {_OPEN} AND pi_no IN ({marks(len(pis))}) ORDER BY {_STOPPED} DESC, created_at, id",
        *sorted(pis),
    ):
        out.setdefault((b["factory_code"], b["pi_no"]), {k: b[k] for k in _BATCH_COLS})
    return out


def _deleted(bills: set[str]) -> dict[str, int]:
    """单据 → 分配以后删掉、单据现在也没有的号有多少枚：MES 里可能还是这些旧号，枚数对得上、号对不上。"""
    if not bills:
        return {}
    rows = db.all(
        "SELECT d.bill_no, COUNT(DISTINCT d.sn) n FROM sn_item_deleted d "
        f"WHERE d.bill_no IN ({marks(len(bills))}) AND d.status <> 'PENDING_ALLOC' "
        "AND NOT EXISTS (SELECT 1 FROM sn_item i WHERE i.sn = d.sn AND i.bill_no = d.bill_no) GROUP BY d.bill_no",
        *sorted(bills),
    )
    return {r["bill_no"]: int(r["n"]) for r in rows}


def confirm_bills(
    cu: CurrentUser,
    org_in: str | None,
    pi_in: str | None,
    picked: dict[str, int],
    reason: str | None,
    basis: str | None,
) -> dict:
    """按单据人工确认：一次一个组织的一张 PI。picked = 单据编号 → 页面上看到的待确认枚数，现在比它多时拒绝（多出的是
    其间新分配的号，页面上没有），少了照常处理。应答的 bills 为没处理完的单据和剩余枚数，不为空时照它接着调。"""
    r, bs = check_manual(reason, basis)
    org = factories.must_get(org_in)["factory_code"]
    cu.check_write(org)
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    stop = time.monotonic() + BUDGET_SECONDS
    qty = 0
    # 持锁期间这些单据不会再增加待推送的号：生成、分配、转移、改挂都要拿这把锁
    with locks.with_pi_lock(pi):
        rows = _todo(org, pi, picked)
        now = Counter(x["bill_no"] for x in rows)
        for no, seen in picked.items():
            if now[no] > seen:
                raise biz(ErrorCode.BILL_CONFIRM_CHANGED, bill_no=no, seen=seen, now=now[no])
        try:
            for step in _steps(cu, org, pi, rows, r, bs):
                n, after = retry_deadlock(step)
                qty += n
                if after is not None:
                    retry_deadlock(after)
                if time.monotonic() > stop:
                    break
        except pymysql.err.OperationalError as e:
            # 前面处理的都已提交：碰上锁冲突先返回，剩下的由页面接着调
            if not qty or not is_lock_conflict(e):
                raise
        left = Counter(x["bill_no"] for x in _todo(org, pi, picked))
    if left and not qty:
        # 一枚都没处理成（号正好都被取走建批）：报稍后重试，不让页面一直接着调
        raise biz(ErrorCode.CONFLICT_RETRY)
    return {
        "factory_code": org,
        "pi_no": pi,
        "qty": qty,
        "bills": [{"bill_no": no, "qty": n} for no, n in sorted(left.items())],
    }


def _todo(org: str, pi: str, picked: dict[str, int]) -> list[dict]:
    """所选单据现有的全部待推送号，按单据、流水排：no 所在批次，t 批次类型，imp 是否 SN 导入，paused 是否暂停交付。"""
    return db.all(
        f"SELECT id, bill_no, delivery_batch_no no, {TYPE_SQL} t, seq_pi_no = '' imp, suspend IS NOT NULL paused "
        "FROM sn_item WHERE pi_no = %s AND factory_code = %s AND status = 'TO_PUSH' "
        f"AND bill_no IN ({marks(len(picked))}) ORDER BY bill_no, seq_pi_no, seq_dec, id",
        pi,
        org,
        *picked,
    )


def _steps(cu: CurrentUser, org: str, pi: str, rows: list[dict], r: str, bs: str) -> list[_Step]:
    """处理 rows（见 _todo）的各步，顺序见文首。"""
    held = sorted({x["no"] for x in rows if x["no"]})
    batches: list[str] = []
    if held:
        batches = db.column(
            f"SELECT batch_no FROM sn_delivery_batch WHERE batch_no IN ({marks(len(held))}) "
            "ORDER BY created_at DESC, id DESC",
            *held,
        )
    # 号上记的批次在库里没有（从别的库带来的号）时没有批次可确认，同没入批的一样建批
    known = set(batches)
    pool: dict[tuple, list[int]] = {}
    for x in rows:
        if x["no"] not in known:
            pool.setdefault((x["bill_no"], x["t"], x["imp"], x["paused"], x["no"]), []).append(x["id"])
    steps: list[_Step] = [
        partial(_confirm_pool, cu, org, pi, key, ids[i : i + BATCH_SIZE], r, bs)
        for key, ids in pool.items()
        for i in range(0, len(ids), BATCH_SIZE)
    ]
    bills = {x["bill_no"] for x in rows}
    return steps + [partial(_confirm_batch, cu, no, bills, r, bs) for no in batches]


def _confirm_pool(cu: CurrentUser, org: str, pi: str, key: tuple, ids: list[int], r: str, bs: str) -> tuple[int, None]:
    """没入批的号（key 见 _steps，同一组的 ids）建一批，当场人工确认，不发给 MES。"""
    bill, btype, _imp, paused, no = key
    with db.tx():
        b = build_bill(cu, org, pi, bill, btype, ids, no)
        if b is None:
            return 0, None
        confirm_in_tx(cu, b, r, bs, "SUSPENDED" if paused else "NOT_SENT", bill)
        return b["qty"], None


def _confirm_batch(
    cu: CurrentUser, batch_no: str, bills: set[str], r: str, bs: str
) -> tuple[int, Callable[[], None] | None]:
    """已入批的号：批里的号都属于所选单据时整批人工确认，否则拆开（见文首）。"""
    with db.tx():
        b = must_batch(batch_no, lock=True)
        has = {
            x["bill_no"]: int(x["n"])
            for x in db.all(
                "SELECT bill_no, COUNT(*) n FROM sn_item WHERE delivery_batch_no = %s AND status = 'TO_PUSH' "
                "GROUP BY bill_no",
                batch_no,
            )
        }
        mine = sorted(has.keys() & bills)
        if not mine:
            return 0, None
        n = sum(has[x] for x in mine)
        one = mine[0] if len(mine) == 1 else None
        if len(mine) == len(has) and b["result"] in (UNCONFIRMED, FAILED):
            confirm_in_tx(cu, b, r, bs, b["result"], one)
            return n, partial(wake_task, b, resume=True)
        new = split_bills(cu, b, mine)
        confirm_in_tx(cu, new, r, bs, b["result"], one)
        at_mes = b["received_at"] is not None or b["pulled_at"] is not None
        if b["result"] == FAILED or (b["result"] == UNCONFIRMED and not at_mes):
            rebuilt, rest = void_in_tx(cu, b, r, bs)
            if not rebuilt:
                db.exec("UPDATE sn_delivery_batch SET rebuilt_to = %s WHERE id = %s", new["batch_no"], b["id"])
            return n, partial(after_void, cu, b, rest)
        return n, None
