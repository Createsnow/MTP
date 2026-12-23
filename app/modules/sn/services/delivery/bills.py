"""按单据人工确认（5.2.5 第 7 条）：MES 里早就有整张单据的号、每批都报「SN已存在」时，按单据一次处理，不用逐批确认。

所选单据还没推成功的首次下发（NEW）号改为已推送，不发给 MES：
- 没入批的照常建批，当场记为人工确认（批次号、明细、原因、依据都留着，发送次数为 0）；
- 失败批次里的号都属于所选单据时，整批人工确认；还有没选的单据时拆开：选了的移到新批次当场确认，原批次作废，
  没选的回号池，由推送任务重新组批推送。
待分配、暂停交付、在其他批次里的号，以及转移、改挂后要重推的号都不动。

能按单据确认的前提（_stuck）：该 PI 有失败批次，是第一次推送就被 MES 以「SN 已存在」退回的。推送过不止一次的不行：
MES 里的号可能只是前几次推送收下的（回执没回来），后面的号 MES 并没有，按单据确认就漏了，只能逐批处理。
单据的号是不是都在 MES 里，由操作人先在 MES 按单据编号核对枚数（列表的 expect）；删号重新生成过的单据枚数一样、
号不一样，列表另外标出（deleted）。

失败批次挡着该 PI 的推送与 MES 拉取，所以放在最后处理：前面处理到一半中断，剩下的号也不会发给 MES，再来一次即可。
"""

from __future__ import annotations

import re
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
from app.modules.sn.services.delivery import push
from app.modules.sn.services.delivery.batches import (
    FAILED,
    NEW,
    SRC_PULL,
    TYPE_SQL,
    build_bill,
    must_batch,
    pool_ids,
    split_bills,
)
from app.modules.sn.services.delivery.manual import check_manual, confirm_in_tx, void_in_tx
from app.platform import locks

#: 当场确认的批次每批枚数：不发给 MES，不受组织单批枚数限制
BATCH_SIZE = 5000
#: 一次请求最多处理多少秒：没处理完的由页面接着调（页面请求 120 秒超时；期间持有 PI 操作锁）
BUDGET_SECONDS = 15.0
#: 列表每页最多多少张单据（各数按号现算）
MAX_ROWS = 200

#: 不能按单据确认的原因：失败原因不是 SN 已存在 / 推送过不止一次 / 没有可确认的号
OTHER = "OTHER"
RESENT = "RESENT"
EMPTY = "EMPTY"

#: 失败原因说的是号已存在（MES 的说明文字不固定，只排除「不存在」）
_EXISTS = re.compile(r"(?<!不)存在|已有|重复|(?<!not )(?<!n't )exist|duplicat", re.IGNORECASE)
#: 与号无关的失败：认证、地址、报文过大，应答或回执与批次不符
_NOT_SN = {"AUTH", "ADDRESS", "TOO_LARGE", "RECEIPT_MISMATCH", "RESPONSE_MISMATCH", "CONTENT_MISMATCH"}
#: 判断要用的批次字段
_COLS = "id, batch_no, source, factory_code, pi_no, fail_code, fail_reason, voidable, push_count, repush_count"


def _exists(b: dict) -> bool:
    """这一批失败是因为 MES 里已有其中的号。"""
    return b["fail_code"] not in _NOT_SN and bool(_EXISTS.search(b["fail_reason"] or ""))


def _times(b: dict) -> int:
    """这一批发给 MES 的次数：推送次数，MES 拉取建立的另加一次（拉取过几次没有记）。"""
    return b["push_count"] + (b["source"] == SRC_PULL)


def _stuck(cond: str, args: list) -> dict[tuple[str, str], dict]:
    """有首次下发（NEW）批次失败的（组织，PI）→ block 不能按单据确认的原因（None 为可以）、batch 据以判断的批次、
    nos 可以随单据确认的失败批次号。"""
    rows = db.all(
        f"SELECT {_COLS} FROM sn_delivery_batch WHERE result = 'FAILED' AND batch_type = 'NEW'{cond} "
        "ORDER BY created_at, id",
        *args,
    )
    again = _sent_before([b for b in rows if _exists(b) and _times(b) <= 1])
    out: dict[tuple[str, str], dict] = {}
    for b in rows:
        block = None
        if not _exists(b):
            block = OTHER
        elif _times(b) > 1 or b["id"] in again:
            block = RESENT
        cur = out.setdefault((b["factory_code"], b["pi_no"]), {"block": block, "batch": b, "nos": []})
        if block is None:
            if cur["block"] is not None:
                cur.update(block=None, batch=b)
            cur["nos"].append(b["batch_no"])
    return out


def _sent_before(rows: list[dict]) -> set[int]:
    """rows 里哪些批次的号，之前在作废的批次里发给过 MES、MES 可能已经收下（如等回执超时后作废，重新组批再推）。
    那些批次第一次就被 MES 整批退回的不算：MES 没有收下。"""
    if not rows:
        return set()
    orgs, pis = sorted({b["factory_code"] for b in rows}), sorted({b["pi_no"] for b in rows})
    old = db.all(
        f"SELECT {_COLS} FROM sn_delivery_batch WHERE result = 'VOIDED' AND batch_type = 'NEW' "
        f"AND factory_code IN ({marks(len(orgs))}) AND pi_no IN ({marks(len(pis))}) "
        "AND (push_count > 0 OR pulled_at IS NOT NULL)",
        *orgs,
        *pis,
    )
    kept = [b["id"] for b in old if _times(b) > 1 or not (b["voidable"] or _exists(b))]
    if not kept:
        return set()
    return set(
        db.column(
            "SELECT DISTINCT n.batch_id FROM sn_delivery_item n JOIN sn_delivery_item o ON o.item_id = n.item_id "
            f"WHERE n.batch_id IN ({marks(len(rows))}) AND o.batch_id IN ({marks(len(kept))})",
            *[b["id"] for b in rows],
            *kept,
        )
    )


def _counts(pis: set[str], bills: set[str], nos: set[str]) -> dict[tuple[str, str, str], Counter]:
    """（组织，PI，单据）→ 各种情形的枚数：pushed 已推送、todo 可确认（含在 nos 这些失败批次里的）、
    suspended 暂停交付、other 在其他批次里或转移、改挂后要重推的。待分配的号没有组织：键的组织为空串，pending。"""
    out: dict[tuple[str, str, str], Counter] = {}
    if not bills:
        return out
    for r in db.all(
        "SELECT COALESCE(factory_code, '') org, pi_no, bill_no, status, suspend IS NOT NULL paused, "
        f"{TYPE_SQL} t, IF(status = 'TO_PUSH', delivery_batch_no, NULL) batch, COUNT(*) n FROM sn_item "
        f"WHERE bill_no IN ({marks(len(bills))}) AND pi_no IN ({marks(len(pis))}) "
        "GROUP BY org, pi_no, bill_no, status, paused, t, batch",
        *sorted(bills),
        *sorted(pis),
    ):
        if r["status"] == util.PUSHED:
            kind = "pushed"
        elif r["status"] == util.PENDING_ALLOC:
            kind = "pending"
        elif r["batch"] is not None:
            kind = "todo" if r["batch"] in nos else "other"
        elif r["paused"]:
            kind = "suspended"
        else:
            kind = "todo" if r["t"] == NEW else "other"
        out.setdefault((r["org"], r["pi_no"], r["bill_no"]), Counter())[kind] += int(r["n"])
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


def list_bills(cu: CurrentUser, factory: str | None, pi: str | None, bill: str | None, page: util.Page) -> dict:
    """PI 被失败批次挡住、还有号没推成功的单据，能按单据确认的在前。
    expect = 已推送 + 待确认，即这张单据在 MES 里应有的枚数：核对一致才能确认。PI、单据编号按部分字符查。"""
    bill_stats.refresh()
    page = util.Page(page.page, min(page.size, MAX_ROWS))
    cond, args = factories.scope_sql(cu.read_factories(factory))
    if util.trim(pi):
        cond += " AND pi_no LIKE %s"
        args.append(util.like_any(util.trim(pi)))
    stuck = _stuck(cond, args)
    if not stuck:
        return util.page_result([], 0, page)
    pis = sorted({p for _org, p in stuck})
    sql, args = f"to_push > 0 AND pi_no IN ({marks(len(pis))})", list(pis)
    if util.trim(bill):
        sql += " AND bill_no LIKE %s"
        args.append(util.like_any(util.trim(bill)))
    keys = [
        (r["factory_code"], r["pi_no"], r["bill_no"])
        for r in db.all(f"SELECT factory_code, pi_no, bill_no FROM sn_bill_stat WHERE {sql}", *args)
        if (r["factory_code"], r["pi_no"]) in stuck
    ]
    keys.sort(key=lambda k: (stuck[k[:2]]["block"] is not None, k[1], k[2], k[0]))
    part = keys[page.offset : page.offset + page.size]
    counts = _counts({k[1] for k in part}, {k[2] for k in part}, {n for s in stuck.values() for n in s["nos"]})
    deleted = _deleted({k[2] for k in part})
    items = []
    for org, p, no in part:
        s, n = stuck[org, p], counts.get((org, p, no), Counter())
        items.append(
            {
                "factory_code": org,
                "pi_no": p,
                "bill_no": no,
                "pushed": n["pushed"],
                "todo": n["todo"],
                "expect": n["pushed"] + n["todo"],
                "pending": counts.get(("", p, no), Counter())["pending"],
                "suspended": n["suspended"],
                "other": n["other"],
                "deleted": deleted.get(no, 0),
                "block": s["block"] or (None if n["todo"] else EMPTY),
                **{k: s["batch"][k] for k in ("batch_no", "fail_reason", "push_count", "repush_count")},
            }
        )
    return util.page_result(items, len(keys), page)


def confirm_bills(
    cu: CurrentUser,
    org_in: str | None,
    pi_in: str | None,
    picked: dict[str, int],
    reason: str | None,
    basis: str | None,
) -> dict:
    """按单据人工确认：一次一个组织的一张 PI。picked = 单据编号 → 页面上看到的待确认枚数，与现在不同即拒绝（核对过的
    枚数已经变了）。只处理这时数到的号，逐批提交；到时间没处理完的在 bills 里返回剩余枚数，照它接着调。
    全部处理完后该 PI 自动接着推送。"""
    r, bs = check_manual(reason, basis)
    org = factories.must_get(org_in)["factory_code"]
    cu.check_write(org)
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    stop = time.monotonic() + BUDGET_SECONDS
    qty = 0
    with locks.with_pi_lock(pi):
        steps = _steps(cu, org, pi, sorted(picked), _evidence(org, pi), r, bs)
        left = sum((n for n, _run in steps), Counter())
        for no, seen in picked.items():
            if left[no] != seen:
                raise biz(ErrorCode.BILL_CONFIRM_CHANGED, bill_no=no, seen=seen, now=left[no])
        try:
            for n, run in steps:
                qty += retry_deadlock(run)
                left -= n
                if time.monotonic() > stop:
                    break
        except pymysql.err.OperationalError as e:
            # 前面处理的都已提交：碰上锁冲突先返回，剩下的由页面接着调
            if not qty or not is_lock_conflict(e):
                raise
    if not left:
        push.start_task(cu, org, pi)
    return {
        "factory_code": org,
        "pi_no": pi,
        "qty": qty,
        "bills": [{"bill_no": no, "qty": n} for no, n in sorted(left.items())],
    }


def _evidence(org: str, pi: str) -> list[str]:
    """（组织，PI）可以随单据确认的失败批次号；不满足按单据确认的前提时拒绝。"""
    s = _stuck(" AND factory_code = %s AND pi_no = %s", [org, pi]).get((org, pi))
    if s is None or s["block"] == OTHER:
        raise biz(ErrorCode.BILL_CONFIRM_BLOCKED, pi=pi)
    if s["block"] == RESENT:
        raise biz(ErrorCode.BILL_CONFIRM_RESENT, batch_no=s["batch"]["batch_no"])
    return s["nos"]


def _steps(
    cu: CurrentUser, org: str, pi: str, bills: list[str], nos: list[str], r: str, bs: str
) -> list[tuple[Counter, Callable[[], int]]]:
    """要处理的号分成的各步：（各单据的枚数，执行并返回确认枚数的函数），每步一批、各自提交。
    先号池、后失败批次：失败批次挡着推送，见文首。"""
    steps: list[tuple[Counter, Callable[[], int]]] = []
    for (no, _imported), ids in pool_ids(org, pi, bills).items():
        for i in range(0, len(ids), BATCH_SIZE):
            part = ids[i : i + BATCH_SIZE]
            steps.append((Counter({no: len(part)}), partial(_confirm_pool, cu, org, pi, no, part, r, bs)))
    held: dict[str, Counter] = {}
    for x in db.all(
        "SELECT delivery_batch_no, bill_no, COUNT(*) n FROM sn_item "
        f"WHERE delivery_batch_no IN ({marks(len(nos))}) AND bill_no IN ({marks(len(bills))}) "
        "GROUP BY delivery_batch_no, bill_no",
        *nos,
        *bills,
    ):
        held.setdefault(x["delivery_batch_no"], Counter())[x["bill_no"]] = int(x["n"])
    return steps + [(held[no], partial(_confirm_failed, cu, no, set(bills), r, bs)) for no in nos if no in held]


def _confirm_pool(cu: CurrentUser, org: str, pi: str, bill: str, ids: list[int], r: str, bs: str) -> int:
    """单据没入批的号建一批，当场人工确认，不发给 MES。返回枚数。"""
    with db.tx():
        b = build_bill(cu, org, pi, bill, ids)
        if b is None:
            return 0
        confirm_in_tx(cu, b, r, bs, "NOT_SENT", bill)
        return b["qty"]


def _confirm_failed(cu: CurrentUser, batch_no: str, bills: set[str], r: str, bs: str) -> int:
    """失败批次：号都属于所选单据的整批人工确认，否则拆开（见文首）。返回确认的枚数。
    其间已有结论（MES 交了回执、别处处理过）或正在重推的不动。"""
    with db.tx():
        b = must_batch(batch_no, lock=True)
        has = set(db.column("SELECT DISTINCT bill_no FROM sn_item WHERE delivery_batch_no = %s", batch_no))
        mine = sorted(has & bills)
        if b["result"] != FAILED or not mine:
            return 0
        one = mine[0] if len(mine) == 1 else None
        if has <= bills:
            confirm_in_tx(cu, b, r, bs, FAILED, one)
            return b["qty"]
        new = split_bills(cu, b, mine)
        confirm_in_tx(cu, new, r, bs, FAILED, one)
        void_in_tx(cu, b, r, bs)
        db.exec("UPDATE sn_delivery_batch SET rebuilt_to = %s WHERE id = %s", new["batch_no"], b["id"])
        return new["qty"]
