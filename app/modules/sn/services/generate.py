"""SN 生成（F-09）。删号见 deletion，分配见 allocation。

以规则前缀为排号基准：一个 PI 一个规则前缀（rules.pi_rule 登记）；同一前缀下各 PI、各单据共用一套十进制流水，
每次生成都接在前缀最大号（sn_prefix_counter；生成时只增，删前缀最后一段时按现存号退回，见 deletion）之后。
号上记 seq_prefix，(seq_prefix, seq_dec) 唯一。

生成：在一张 PI 下整单（勾选单据）或按物料行（点选）生成，须先勾选；最小单位是物料行——范围内每个还有额度的物料行
一次生成它的全部额度，不拆成两次。排号顺序（_gen_order）：先按附件项次从小到大（按数字比）；同项次时，
点选物料行按点击先后，勾整张单据按单据勾选先后、同一单据内按行号。

项次先后只管本次选中的范围（2026-11-23 放开）：一次生成内按上面的排号顺序；没选中的单据、物料行（本 PI 或同前缀
别的 PI）不拦本次生成，之后再选时接在前缀最大号之后。项次为空或不是数字的行自己不能生成。同前缀没选中的行里还有更小项次
没生成时，预演只给提示（lower_pending，见 _lower_pending），不拦。

流水来源（预演时选）：
- MAX 从前缀最大号 + 1 起往后编（默认）；起始号（PI 登记的）大于下一个号时从起始号起，跳过的流水成为空号段；
- RANGE 手动填起止流水号（十进制），在前缀的空号段（删号腾出、起始号跳过的流水，同前缀各 PI 都能用）或最大号之后
  取：范围内空闲的流水从小到大使用，再用所选空号段，不够时其余从 max(最大号, 止号) + 1 起接着编。

必须先预演（只给出起止号、各物料行数量和号段，不落库），预演只对发起人有效、默认 30 分钟、只能生成一次。
确认生成时在前缀锁内按最新数据重算：物料行、数量、规则不变而只是同前缀别的 PI 先生成了（最大号变大）时，
自动顺延到新的最大号之后（任务计划 shifted）；手动起止号内的号被占用、项次拦截、规则或额度变了时预演失效。
重号（2026-12-15）：本次前缀与别的普通前缀互为开头（选规则时只提示风险，见 rules.overlap_risks）、或规则带附件项次且
后连接符拼不开（Spec.attach_safe 为假）时，预演逐号查重：本批的号（双 SN 含第二 SN）与全公司 SN 登记（sn_registry：
第一 SN、第二 SN、导入的号）相同、或本批内部相同的，这一件的号（双 SN 第一、第二 SN 一起）跳过、往后补足，预演列出
重号（dup，按号段合并）；确认生成须带 skip_dups（用户在确认框选「跳过这些号继续生成」）。确认生成时在前缀入场排队
（互为开头的前缀串行，先生成的先用）之后按最新已提交的数据再查一遍：出现预演之后才有的重号报预演已失效（重新预演即
列出）；预演时确认过的号即使现在不重了也照样跳过。跳过的流水不登记，成为本前缀的空号段（对方删号后可手动选用，
选用时照样查重）；跳过了哪些号记在生成任务的计划与操作痕迹里。
一次生成在一个事务里完成（共用一个生成批次），撞号整次回滚（含与 SN 导入登记的号相同，见 sn_import）；
不超过 SN_GEN_SYNC_THRESHOLD 当场完成，更多转后台任务（进度、可取消）；服务重启时没跑完的任务视为失败。
生成（含取消）、删号与分配共用 PI 操作锁；同一前缀的生成另由前缀锁串行。

并发：一个实例同时写号池的生成不超过 SN_GEN_CONCURRENCY（默认 4，当场与后台合计），其余在任务里排队
（任务照常是生成中，PI 操作锁照常占着）；多张 PI 同时写号池时撞上死锁（MySQL 1213，整笔事务已回滚）自动整笔重做，
最多 DEADLOCK_ATTEMPTS 次，仍死锁才记为失败。
"""

from __future__ import annotations

import bisect
import json
import re
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

import pymysql
import structlog

from app.core import encoding as codec
from app.core import utils as util
from app.core.config import settings
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import ER_LOCK_NOWAIT, db, error_no, is_deadlock, is_duplicate, marks, retry_deadlock
from app.modules.order.services import changes, line_void, orders
from app.modules.org.services import factories
from app.modules.sn.services import bill_stats, registry, rules, seg
from app.modules.sn.services.dual import sn2_off_keys
from app.platform import audit, files, locks

log = structlog.get_logger()

CHUNK = 2000
RUNNING = "RUNNING"
SUCCESS = "SUCCESS"
FAILED = "FAILED"
#: 早先按「从流水末尾撤销」撤完的任务（只出现在历史任务上）
REVOKED = "REVOKED"
CANCELED = "CANCELED"
SCOPE_BILLS = "BILLS"
SCOPE_LINES = "LINES"
#: 流水来源：MAX 从最大号 + 1 起 / RANGE 手动起止号（空号段或未使用的号，不够时从最大号之后接着编）
SEQ_MAX = "MAX"
SEQ_RANGE = "RANGE"
#: 双 SN 第二 SN 的流水（2026-12-28）：FOLLOW 跟随第一 SN（默认，十进制流水与第一 SN 相同，第二前缀下该流水已有号时
#: 第一、第二 SN 一起跳过）；独立编号时为 MAX / RANGE（与第一 SN 的流水来源相同，在第二前缀下排）
SEQ_FOLLOW = "FOLLOW"
#: 生成详情、预演里最多列出的空号段数（合计枚数照常给全）
GAP_LIST_MAX = 500
#: 预演、生成详情里最多列出的重号段数（合计枚数照常给全）
DUP_LIST_MAX = 100
#: 预演里存下的重号明细（导出用）最多几条
DUP_DETAIL_MAX = 100_000
#: 跳过重号、往后补足最多几轮（每轮补上的号再查一遍；成段重号通常两轮）
DUP_ROUNDS = 50
#: 重号来源：本批内部相同
DUP_BATCH = "BATCH"
#: 跳过原因（2026-12-28）：第二 SN 跟随第一 SN 时第二前缀下该流水已有号（第一、第二 SN 一起跳过）
DUP_TAKEN2 = "TAKEN2"

JOB_FIELDS = (
    "id",
    "gen_batch",
    "pi_no",
    "scope",
    "qty",
    "start_seq_dec",
    "end_seq_dec",
    "start_sn",
    "end_sn",
    "status",
    "done_qty",
    "current_sn",
    "error_code",
    "error_msg",
    "created_by",
    "cancel_by",
    "cancel_at",
    "revoke_reason",
    "created_at",
    "started_at",
    "finished_at",
)

_INSERT_ITEM = (
    "INSERT INTO sn_item(sn, pi_no, customer_code, bill_no, bill_seq, material_code, gen_org_code, gen_bill_no, "
    "gen_bill_seq, seq_pi_no, seq_dec, length_text, attach_no, rule_version_id, seq_prefix, gen_batch, status, "
    "created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING_ALLOC',%s,%s)"
)

#: 大批量生成走后台线程
executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sn-gen")

#: 当场生成排队等名额的上限（秒）：须明显短于页面请求超时（120 秒）；后台任务一直等
SLOT_WAIT_SECONDS = 60

_slots_lock = threading.Lock()
_slots: tuple[int, threading.BoundedSemaphore] | None = None


def _gen_slots() -> threading.BoundedSemaphore:
    """本实例同时写号池的生成名额（SN_GEN_CONCURRENCY）。每个生成占一条事务连接、一条 PI 锁连接，另有进度、
    取消检查的短连接；不设上限时同步接口线程（40）全在生成，连接数翻倍超过 MySQL max_connections，
    号池上的锁冲突、死锁也随并发数上升。配置改了按新值重建（只影响之后取名额的）。"""
    global _slots
    n = settings.gen_concurrency
    with _slots_lock:
        if _slots is None or _slots[0] != n:
            _slots = (n, threading.BoundedSemaphore(n))
        return _slots[1]


_LINE_FIELDS = (
    "bill_no",
    "seq",
    "material_code",
    "attach",
    "length",
    "unit",
    "qty",
    "start_sn",
    "end_sn",
    "rule_label",
)


def item_segs(x: dict) -> list[list[int]]:
    """计划中一个物料行的号段（十进制流水起止，按使用先后：手动起止号时先范围、再所选空号段，不一定升序）；
    早先的计划只有一段。"""
    return x.get("segs") or [[x["start_seq"], x["end_seq"]]]


def job_json(j: dict | None) -> dict | None:
    out = util.jrow(j, JOB_FIELDS)
    if out is not None and j is not None:
        plan = json.loads(j["plan_json"])
        # 早先的计划里没有附件项次、单位
        out["lines"] = [
            {k: x.get(k) for k in _LINE_FIELDS}
            | {"revoked": bool(x.get("revoked")), "seg_list": x.get("seg_list") or _one_seg(x)}
            for x in plan["items"]
        ]
        out["bills"] = sorted({x["bill_no"] for x in plan["items"]})
        out["revoked_qty"] = sum(x["qty"] for x in plan["items"] if x.get("revoked"))
        # 确认生成时同前缀别的 PI 先生成了：号段自动顺延到新的最大号之后（与预演时不同）
        out["shifted"] = bool(plan.get("shifted"))
        # 重号（2026-12-15）：用户确认跳过的号（汇总，见 _dup_summary）；没有为 None
        out["dup"] = plan.get("dup") if (plan.get("dup") or {}).get("qty") else None
    return out


def _one_seg(x: dict) -> list[dict]:
    return [
        {
            "start_seq": x["start_seq"],
            "end_seq": x["end_seq"],
            "qty": x["qty"],
            "start_sn": x["start_sn"],
            "end_sn": x["end_sn"],
        }
    ]


def limits() -> dict:
    return {
        "default": settings.gen_default_limit,
        "max": settings.gen_max_per_run,
        "sync_threshold": settings.gen_sync_threshold,
    }


def last_seq(pi: str) -> int:
    """本 PI 自己生成的号中最大的流水（统计用；排号按前缀，见 prefix_of / rules.prefix_last）。"""
    return int(db.scalar("SELECT COALESCE(MAX(last_seq_dec), 0) FROM sn_pi_counter WHERE pi_no = %s", pi) or 0)


def prefix_of(pi: str) -> str | None:
    """本 PI 默认规则的前缀（见 rules.pi_rule；单据用的前缀见 bill_prefixes）；没选规则为 None。
    第二 SN 上下文为第二 SN 的前缀。"""
    return db.scalar(f"SELECT prefix FROM {rules.reg_table()} WHERE pi_no = %s", pi)


def bill_prefixes(pi: str, bills) -> dict[str, str | None]:
    """各单据用的前缀（单据规则，没有时为本 PI 默认规则的；都没有为 None）。第二 SN 上下文为第二 SN 的。"""
    return {b: (None if r is None else r["prefix"]) for b, r in rules.effective_regs(pi, bills).items()}


# ================================================================== 空号段（按前缀）


def _seq_table() -> str:
    """前缀流水所在的表：第一 SN 为号池 sn_item，第二 SN 上下文（rules.second）为 sn_item_sub。两表的
    (seq_prefix, seq_dec) 都唯一；同一前缀只用作一种 SN（前缀用途，见 rules.check_role）。"""
    return "sn_item_sub" if rules.slot() == rules.SLOT2 else "sn_item"


def gap_segments(prefix: str | None, last: int | None = None) -> list[tuple[int, int]]:
    """前缀流水 1..最大号之间没有号占用的连续段（升序）：删号腾出、起始号跳过的流水，同前缀各 PI 都能用。
    第二 SN 上下文按第二 SN 的号（sn_item_sub）。"""
    if not prefix:
        return []
    top = rules.prefix_last(prefix) if last is None else last
    low = 0
    if top <= low:
        return []
    table = _seq_table()
    out = [
        (int(r["s"]), int(r["e"]))
        for r in db.all(
            "SELECT prev + 1 s, seq_dec - 1 e FROM (SELECT seq_dec, LAG(seq_dec, 1, %s) OVER (ORDER BY seq_dec) prev "
            f"FROM {table} WHERE seq_prefix = %s AND seq_dec > %s AND seq_dec <= %s) t "
            "WHERE seq_dec - prev > 1 ORDER BY seq_dec",
            low,
            prefix,
            low,
            top,
        )
    ]
    used_top = max(
        low,
        int(
            db.scalar(
                f"SELECT COALESCE(MAX(seq_dec), 0) FROM {table} WHERE seq_prefix = %s AND seq_dec <= %s", prefix, top
            )
        ),
    )
    if used_top < top:
        out.append((used_top + 1, top))
    return out


def gaps(
    pi_in: str | None, cu: CurrentUser | None = None, bills: list[str] | None = None, slot: int | None = None
) -> dict:
    """前缀的空号段：起止流水号与枚数（最多列 GAP_LIST_MAX 段，合计照常给全）、前缀最大号与下一个号。
    bills 给出时按这些单据用的前缀（须是同一个前缀，见 _one_prefix），否则按本 PI 默认规则的前缀。
    slot = 2：第二 SN 的前缀与空号段（第二 SN 独立编号时用，2026-12-28）。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    if cu is not None:
        cu.check_read(
            *(orders.bill_orgs(db.column("SELECT DISTINCT bill_no FROM sn_prd_mo WHERE pi = %s", pi)) or {"-"})
        )
    with rules.use_slot(rules.SLOT2 if slot == rules.SLOT2 else rules.SLOT1):
        xs = [b for b in (util.trim(x) for x in bills or []) if b]
        if not xs:
            return gaps_of(pi)
        ps = {p for p in bill_prefixes(pi, xs).values() if p}
        if len(ps) > 1:
            raise biz(ErrorCode.GEN_MULTI_PREFIX, detail=rules.slot_text() + "、".join(sorted(ps)))
        return gaps_of(pi, next(iter(ps), None))


#: 删掉的号（流水 → 生成单据）：第一 SN 为删号存档 sn_item_deleted；第二 SN 为 sn_item_sub_deleted，生成单据取
#: 同一件的第一 SN 存档（item_id 即原号池 id）。同一流水删过多次取最后一次（号池 id 自增不复用，大的在后）
_DELETED_SEQ = {
    rules.SLOT1: (
        "SELECT d.gen_bill_no bill_no, d.seq_dec, "
        "d.seq_dec - ROW_NUMBER() OVER (PARTITION BY d.gen_bill_no ORDER BY d.seq_dec) g "
        "FROM sn_item_deleted d WHERE d.seq_prefix = %s AND d.seq_dec > %s AND d.seq_dec <= %s "
        "AND d.id = (SELECT MAX(x.id) FROM sn_item_deleted x "
        "WHERE x.seq_prefix = d.seq_prefix AND x.seq_dec = d.seq_dec) "
        "AND NOT EXISTS (SELECT 1 FROM sn_item i WHERE i.seq_prefix = d.seq_prefix AND i.seq_dec = d.seq_dec)"
    ),
    rules.SLOT2: (
        "SELECT d.gen_bill_no bill_no, s.seq_dec, "
        "s.seq_dec - ROW_NUMBER() OVER (PARTITION BY d.gen_bill_no ORDER BY s.seq_dec) g "
        "FROM sn_item_sub_deleted s JOIN sn_item_deleted d ON d.id = s.item_id "
        "WHERE s.seq_prefix = %s AND s.seq_dec > %s AND s.seq_dec <= %s "
        "AND s.item_id = (SELECT MAX(x.item_id) FROM sn_item_sub_deleted x "
        "WHERE x.seq_prefix = s.seq_prefix AND x.seq_dec = s.seq_dec) "
        "AND NOT EXISTS (SELECT 1 FROM sn_item_sub i WHERE i.seq_prefix = s.seq_prefix AND i.seq_dec = s.seq_dec)"
    ),
}


def free_segments(prefix: str | None, last: int | None = None) -> list[dict]:
    """空号段按来源单据拆段（升序）：来源单据 = 流水上最后一次删掉的号的生成单据（gen_bill_no，
    可能是同前缀别的 PI 的）；
    起始号跳过的流水来源单据为空串。第二 SN 上下文按第二 SN 的号与删号存档。"""
    if not prefix:
        return []
    top = rules.prefix_last(prefix) if last is None else last
    raw = gap_segments(prefix, top)
    if not raw:
        return []
    # 只取现在没有号占用的流水；同一流水删过多次取最后一次
    marked = [
        (int(r["s"]), int(r["e"]), r["bill_no"])
        for r in db.all(
            f"SELECT bill_no, MIN(seq_dec) s, MAX(seq_dec) e FROM ({_DELETED_SEQ[rules.slot()]}) t "
            "GROUP BY bill_no, g ORDER BY s",
            prefix,
            0,
            top,
        )
    ]
    marked.sort()
    out: list[tuple[int, int, str]] = []
    i = 0
    for s, e in raw:
        pos = s
        # 删掉的号都没有号占用，连续的一段一定落在同一个空号段里
        while i < len(marked) and marked[i][0] <= e:
            a, b, bill = marked[i]
            if a > pos:
                out.append((pos, a - 1, ""))
            out.append((a, b, bill))
            pos = b + 1
            i += 1
        if pos <= e:
            out.append((pos, e, ""))
    return [{"start_seq": a, "end_seq": b, "qty": b - a + 1, "bill_no": bill} for a, b, bill in out]


def gaps_of(pi: str, prefix: str | None | bool = False) -> dict:
    """前缀的空号段与前缀最大号（同前缀各 PI 看到的相同）；prefix 不给时为本 PI 默认规则的前缀，没选规则时为空。
    reserve_start / reserved*：早先的号段预留已取消，保留字段（空），页面接口不变。"""
    prefix = prefix_of(pi) if prefix is False else prefix
    last = rules.prefix_last(prefix)
    segs = free_segments(prefix, last)
    return {
        "pi_no": pi,
        "prefix": prefix,
        "last_seq": last,
        "next_seq": last + 1,
        "count": len(segs),
        "total": sum(x["qty"] for x in segs),
        "segments": segs[:GAP_LIST_MAX],
        "truncated": len(segs) > GAP_LIST_MAX,
        "reserve_start": None,
        "reserved_count": 0,
        "reserved_total": 0,
        "reserved": [],
    }


# ================================================================== 单据号段（生成页单据维度）

#: 单据号段弹窗最多列出的段数（合计照常给全）
SEG_LIST_MAX = 500
#: SN 明细每页最多条数
SN_PAGE_MAX = 200

#: 号段：单据挂在本 PI 下的号按（流水归属 PI，规则前缀，十进制流水）连续合并；g 相同即连续
#: （一个 PI 可以有多个前缀：不同前缀的号各自成段）。
#: 只含本系统生成的号：导入的号没有流水，不在生成页（只能在分配页分配）
_ISLAND = (
    "SELECT {cols}, seq_dec - ROW_NUMBER() OVER (PARTITION BY {part} ORDER BY seq_dec) g "
    "FROM sn_item WHERE pi_no = %s AND bill_no IN ({bills}) AND origin = 'GEN'{scope}"
)


def bill_segment_counts(pi: str, bill_nos: list[str], facs: tuple[str, ...] | None) -> dict[str, tuple[int, int]]:
    """各单据现有号的号段数与枚数（生成详情的单据头用）：号段按物料行分开算（与单据号段弹窗同口径）。"""
    if not bill_nos:
        return {}
    isql, iargs = factories.item_scope_sql(facs)
    inner = _ISLAND.format(
        cols="bill_no, bill_seq, seq_pi_no, seq_prefix",
        part="bill_no, bill_seq, seq_pi_no, seq_prefix",
        bills=marks(len(bill_nos)),
        scope=isql,
    )
    return {
        r["bill_no"]: (int(r["segs"]), int(r["qty"]))
        for r in db.all(
            "SELECT bill_no, COUNT(*) segs, SUM(n) qty FROM ("
            f"SELECT bill_no, bill_seq, seq_pi_no, seq_prefix, g, COUNT(*) n FROM ({inner}) t "
            "GROUP BY bill_no, bill_seq, seq_pi_no, seq_prefix, g"
            ") u GROUP BY bill_no",
            pi,
            *bill_nos,
            *iargs,
        )
    }


def _bill_key(cu: CurrentUser, pi_in: str | None, bill_in: str | None) -> tuple[str, str, tuple[str, ...] | None]:
    pi, bill = util.trim(pi_in), util.trim(bill_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    if not bill:
        raise biz(ErrorCode.ORDER_BILL_REQUIRED)
    cu.check_read(*orders.bill_orgs([bill]))
    return pi, bill, cu.read_factories(None)


def bill_segments(cu: CurrentUser, pi_in: str | None, bill_in: str | None) -> dict:
    """单据号段：已用号段 = 单据挂在本 PI 下现有的号按物料行（单据序号）分开、行内按流水连续合并成段（转入的号
    按流水归属 PI 单独成段），按附件项次（号上的值）从小到大排（与排号同一比较，空的排最后），项次相同按序号（行号），
    同一物料行内本 PI 的在前、再按流水；每段带序号、物料、附件项次；
    空闲号段 = 本单据生成后删掉、现在没有号占用的流水。另给前缀最大号与下一个号（同一前缀各 PI 共用流水，
    页面在底部「流水」显示，不列在单据号段里）。"""
    pi, bill, facs = _bill_key(cu, pi_in, bill_in)
    isql, iargs = factories.item_scope_sql(facs)
    inner = _ISLAND.format(
        cols="sn, bill_seq, material_code, attach_no, seq_pi_no, seq_prefix, seq_dec, status",
        part="bill_seq, seq_pi_no, seq_prefix",
        bills="%s",
        scope=isql,
    )
    rows = db.all(
        "SELECT bill_seq, MIN(material_code) material_code, MIN(attach_no) attach_no, seq_pi_no, seq_prefix, "
        "MIN(seq_dec) s, MAX(seq_dec) e, COUNT(*) n, SUM(status = 'PENDING_ALLOC') pending, "
        "MIN(fs) start_sn, MIN(ls) end_sn FROM (SELECT bill_seq, material_code, attach_no, seq_pi_no, seq_prefix, "
        "seq_dec, status, g, "
        "FIRST_VALUE(sn) OVER (PARTITION BY bill_seq, seq_pi_no, seq_prefix, g ORDER BY seq_dec) fs, "
        "FIRST_VALUE(sn) OVER (PARTITION BY bill_seq, seq_pi_no, seq_prefix, g ORDER BY seq_dec DESC) ls "
        f"FROM ({inner}) a) b GROUP BY bill_seq, seq_pi_no, seq_prefix, g "
        "ORDER BY bill_seq, seq_pi_no = %s DESC, seq_pi_no, seq_prefix, s",
        pi,
        bill,
        *iargs,
        pi,
    )
    use = [
        {
            "bill_seq": int(r["bill_seq"]),
            "material_code": r["material_code"] or "",
            "attach_no": r["attach_no"] or "",
            "seq_pi_no": r["seq_pi_no"],
            # 号段的规则前缀（一个 PI 可以有多个前缀；点 SN 明细时带上）
            "seq_prefix": r["seq_prefix"],
            "start_seq": int(r["s"]),
            "end_seq": int(r["e"]),
            "start_sn": r["start_sn"],
            "end_sn": r["end_sn"],
            "qty": int(r["n"]),
            "pending": int(r["pending"] or 0),
            "allocated": int(r["n"]) - int(r["pending"] or 0),
            "transferred_in": r["seq_pi_no"] != pi,
        }
        for r in rows
    ]
    # 稳定排序：同一物料行的几段保持 SQL 里的先后（本 PI 的在前、按流水），截断前排好，列出的是排在最前的号段
    use.sort(key=lambda x: (not x["attach_no"].strip(), attach_order(x["attach_no"]), x["bill_seq"]))
    use = use[:SEG_LIST_MAX]
    # 空闲号段按本单据用的前缀（单据规则，没有时为 PI 默认规则的）
    prefix = bill_prefixes(pi, [bill]).get(bill)
    last = rules.prefix_last(prefix)
    free = [x for x in free_segments(prefix, last) if x["bill_no"] == bill]
    out = {
        "pi_no": pi,
        "bill_no": bill,
        "last_seq": last,
        "next_seq": last + 1,
        "use": use,
        "use_count": len(rows),
        "use_qty": sum(int(r["n"]) for r in rows),
        "use_truncated": len(rows) > SEG_LIST_MAX,
        "free": free[:SEG_LIST_MAX],
        "free_count": len(free),
        "free_qty": sum(x["qty"] for x in free),
        "free_truncated": len(free) > SEG_LIST_MAX,
        # 早先的号段预留已取消：保留字段（空），页面接口不变
        "reserved": [],
        "reserved_qty": 0,
    }
    if rules.is_dual(pi):
        # 双 SN（2026-12-28）：已用号段另带第二 SN 的起止号（这一段第一个、最后一个号的第二 SN）；
        # 另给本单据第二 SN 的空闲号段（第二前缀下本单据删号腾出的，第二 SN 独立编号时可「用这段」）
        ends = [(x["seq_prefix"], q) for x in use for q in (x["start_seq"], x["end_seq"])]
        sn2 = _sn2_at(ends)
        for x in use:
            x["start_sn2"] = sn2.get((x["seq_prefix"], x["start_seq"]))
            x["end_sn2"] = sn2.get((x["seq_prefix"], x["end_seq"]))
        with rules.second():
            prefix2 = bill_prefixes(pi, [bill]).get(bill)
            last2 = rules.prefix_last(prefix2)
            free2 = [x for x in free_segments(prefix2, last2) if x["bill_no"] == bill]
        out |= {
            "prefix2": prefix2,
            "last_seq2": last2,
            "next_seq2": last2 + 1,
            "free2": free2[:SEG_LIST_MAX],
            "free2_count": len(free2),
            "free2_qty": sum(x["qty"] for x in free2),
            "free2_truncated": len(free2) > SEG_LIST_MAX,
        }
    return out


def _sn2_at(keys: list[tuple[str, int]]) -> dict[tuple[str, int], str]:
    """号池里（第一 SN 前缀, 十进制流水）的号的第二 SN（没有第二 SN 的不列）。"""
    keys = list(dict.fromkeys(keys))
    out: dict[tuple[str, int], str] = {}
    for i in range(0, len(keys), 500):
        part = keys[i : i + 500]
        for r in db.all(
            "SELECT i.seq_prefix, i.seq_dec, s.sn2 FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id "
            f"WHERE (i.seq_prefix, i.seq_dec) IN ({','.join(['(%s,%s)'] * len(part))})",
            *[v for k in part for v in k],
        ):
            out[(r["seq_prefix"], int(r["seq_dec"]))] = r["sn2"]
    return out


def segment_sns(
    cu: CurrentUser,
    pi_in: str | None,
    bill_in: str | None,
    seq_pi_in: str | None,
    start: int | None,
    end: int | None,
    page: int | None,
    size: int | None,
    bill_seq: int | None = None,
    seq_prefix: str | None = None,
) -> dict:
    """号段 SN 明细：单据挂在本 PI 下、流水归属 seq_pi_no、流水在 start～end 的号，按流水排，分页。
    bill_seq：只看该物料行（单据序号）的号（已用号段按物料行分开列出，点明细时带上）；不给为整张单据。
    seq_prefix：只看这个规则前缀的号（一个 PI 可以有多个前缀，号段带着它）；不给为各前缀。"""
    pi, bill, facs = _bill_key(cu, pi_in, bill_in)
    seq_pi = util.trim(seq_pi_in) or pi
    if start is None or end is None or start < 1 or end < start:
        raise biz(ErrorCode.GEN_SEQ_RANGE_INVALID)
    pg = max(1, page or 1)
    sz = min(max(1, size or 20), SN_PAGE_MAX)
    isql, iargs = factories.item_scope_sql(facs)
    where = (
        "FROM sn_item WHERE pi_no = %s AND bill_no = %s AND seq_pi_no = %s AND seq_dec BETWEEN %s AND %s "
        "AND origin = 'GEN'"
        + ("" if bill_seq is None else " AND bill_seq = %s")
        + ("" if util.blank(seq_prefix) else " AND seq_prefix = %s")
        + isql
    )
    args = [
        pi,
        bill,
        seq_pi,
        start,
        end,
        *([] if bill_seq is None else [bill_seq]),
        *([] if util.blank(seq_prefix) else [util.trim(seq_prefix)]),
        *iargs,
    ]
    total = db.count("SELECT COUNT(*) " + where, *args)
    rows = db.all("SELECT id, sn " + where + " ORDER BY seq_dec, id LIMIT %s OFFSET %s", *args, sz, (pg - 1) * sz)
    from app.modules.sn.services import dual

    subs = dual.sn2_of(r["id"] for r in rows)
    # items 为完整 SN（与原来相同）；sn2 与 items 一一对应：双 SN 的第二 SN（单 SN 为 null）
    return {
        "total": total,
        "page": pg,
        "size": sz,
        "items": [r["sn"] for r in rows],
        "sn2": [subs.get(int(r["id"])) for r in rows],
    }


def seq_choice(
    mode: str | None, start: int | None = None, end: int | None = None, gaps: list[list[int]] | None = None
) -> dict:
    """规范化流水来源：MAX（默认）/ RANGE（起止流水号为正整数，止号不小于起号；只填起号按单个号）。
    gaps：RANGE 时范围不够、剩下的号要用的空号段（[[起, 止], …]，按从小到大使用，每段从最小号用起）；
    不给为剩下的接在最大号之后。"""
    m = util.trim(mode) or SEQ_MAX
    if m == SEQ_MAX:
        return {"mode": SEQ_MAX}
    if m != SEQ_RANGE:
        raise biz(ErrorCode.GEN_SEQ_RANGE_INVALID)
    if end is None:
        end = start
    if start is None or start < 1 or end < start:
        raise biz(ErrorCode.GEN_SEQ_RANGE_INVALID)
    out = {"mode": SEQ_RANGE, "start": int(start), "end": int(end)}
    picked = []
    for g in gaps or []:
        if not isinstance(g, (list, tuple)) or len(g) != 2:
            raise biz(ErrorCode.GEN_SEQ_RANGE_INVALID)
        a, b = g
        if not isinstance(a, int) or not isinstance(b, int) or a < 1 or b < a:
            raise biz(ErrorCode.GEN_SEQ_RANGE_INVALID)
        picked.append([a, b])
    if picked:
        out["gaps"] = [list(g) for g in seg.merge(picked)]
    return out


def seq2_choice(
    mode: str | None, start: int | None = None, end: int | None = None, gaps: list[list[int]] | None = None
) -> dict:
    """双 SN 第二 SN 的流水（2026-12-28）：FOLLOW 跟随第一 SN（默认）；MAX / RANGE 为独立编号，在第二前缀下排，
    口径与第一 SN 的流水来源相同（见 seq_choice）。单 SN 的 PI 不用它。"""
    m = util.trim(mode) or SEQ_FOLLOW
    if m == SEQ_FOLLOW:
        return {"mode": SEQ_FOLLOW}
    return seq_choice(m, start, end, gaps)


class _Taker:
    """按流水来源依次切号：先用 free（升序的空闲段），用完从 overflow 起接着编。
    avoid：要跳过的流水（重号，见 _plan），free 与接着编的号里都不用它们。
    jumped：最近一次 take 越过的要跳过的流水（[[起, 止], …]，按越过的先后）：这一行本来会用到、因跳过而没用的号
    （第二 SN 跟随时按行列出第二前缀下已有号的流水，见 _plan）。只记录，不影响切号。"""

    def __init__(self, free: list[tuple[int, int]], overflow: int, avoid: list[tuple[int, int]] | None = None) -> None:
        self.avoid = seg.merge(avoid or [])
        self._starts = [a for a, _ in self.avoid]
        # 各空闲段之前（同一个原来的空闲段内）被跳过的流水；最后一段之后的记在 _after_free
        self._before: list[list[tuple[int, int]]] = []
        self._after_free: list[tuple[int, int]] = []
        if self.avoid:
            # 逐段去掉（保持 free 原来的先后：起止号内的空闲流水在前，所选空号段在后）
            kept: list[tuple[int, int]] = []
            pending: list[tuple[int, int]] = []
            for f in free:
                pieces = seg.subtract([f], self.avoid)
                cut = seg.intersect([f], self.avoid)
                for g in pieces:
                    pending += [c for c in cut if c[1] < g[0]]
                    cut = [c for c in cut if c[1] >= g[0]]
                    kept.append(g)
                    self._before.append(pending)
                    pending = []
                pending += cut
            self._after_free = pending
            free = kept
        else:
            self._before = [[] for _ in free]
        self.free = free
        self.i = 0
        self.pos = free[0][0] if free else 0
        self.overflow = overflow
        self.in_range = 0
        self.over = 0
        self.jumped: list[list[int]] = []
        self._entered = -1
        self._left_free = False

    def take(self, n: int, floor: int | None = None) -> list[list[int]]:
        """切 n 个号。floor：从 overflow 接着编时第一个号不小于它（自定义规则的起始号），跳过的流水成为空号段。"""
        out: list[list[int]] = []
        self.jumped = []
        while n > 0:
            if self.i < len(self.free):
                if self._entered != self.i:
                    self._entered = self.i
                    self._jump(self._before[self.i])
                s, e = self.free[self.i]
                a = max(s, self.pos)
                b = min(e, a + n - 1)
                self.in_range += b - a + 1
                if b == e:
                    self.i += 1
                    self.pos = self.free[self.i][0] if self.i < len(self.free) else 0
                else:
                    self.pos = b + 1
            else:
                if not self._left_free:
                    self._left_free = True
                    self._jump(self._after_free)
                a0 = max(self.overflow, floor or 0)
                a, lim = self._clear(a0)
                if a > a0:
                    self._jump([(a0, a - 1)])
                b = min(a + n - 1, lim)
                self.over += b - a + 1
                self.overflow = b + 1
            n -= b - a + 1
            if out and out[-1][1] + 1 == a:
                out[-1][1] = b
            else:
                out.append([a, b])
        return out

    def _jump(self, xs: list[tuple[int, int]]) -> None:
        for a, b in xs:
            if self.jumped and self.jumped[-1][1] + 1 == a:
                self.jumped[-1][1] = b
            else:
                self.jumped.append([a, b])

    def _clear(self, a: int) -> tuple[int, int]:
        """从 a 起第一个不跳过的流水，及从它起连续不跳过的最后一个流水（之后是要跳过的；没有为 INF）。"""
        if not self.avoid:
            return a, seg.INF
        i = bisect.bisect_right(self._starts, a) - 1
        if i >= 0 and self.avoid[i][1] >= a:
            # 合并后的跳过段互不相邻：跳过这一段后的流水一定不跳过
            a = self.avoid[i][1] + 1
        i += 1
        return a, (self.avoid[i][0] - 1 if i < len(self.avoid) else seg.INF)


def _assign(
    prefix: str,
    todo: list[Line],
    last: int,
    seq: dict,
    second: bool = False,
    avoid: list[tuple[int, int]] | None = None,
) -> dict:
    """按排号顺序给每个物料行切号（同一前缀下各 PI 共用一套流水，last 为前缀最大号）：
    - MAX：依次接在前缀最大号之后；
    - RANGE：先用起止号内空着的流水，再用所选空号段，仍不够的接在 max(最大号, 止号) 之后。
    起始号（PI 登记的）：接在最大号之后时第一个号不小于它，跳过的流水成为空号段。
    返回各行号段与来源、生成后的最大号与各来源枚数。second：第二 SN 独立编号（按 res2 的起始号，在第二 SN 上下文里
    调用：空号段按第二 SN 的号）。
    avoid：要跳过的流水（重号，见 _plan）；各行另带 jumped（这一行因跳过而没用的流水，见 _Taker）。"""
    # 登记的起始号：一次生成里起作用的（大于前缀最大号的）只有一个（不同时 _plan 已报 GEN_SEQ_START_MULTI）；
    # 已被最大号越过的起始号不起作用，取最大的即可（不取第一个：第一个可能正是不起作用的旧起始号）
    floor = _seq_start_of(todo, second)
    lines: dict[tuple[str, int], dict] = {}
    range_qty = gap_qty = over = 0
    if seq["mode"] == SEQ_RANGE:
        unused = seg.merge(gap_segments(prefix, last) + [(last + 1, seg.INF)])
        lo, hi = seq["start"], seq["end"]
        in_range = seg.intersect(unused, [(lo, hi)])
        picked = seg.merge(seq.get("gaps") or [])
        for a, b in picked:
            if seg.subtract([(a, b)], seg.intersect(unused, [(1, last)])):
                raise biz(ErrorCode.GEN_GAP_INVALID, start=a, end=b)
        extra = seg.subtract(picked, in_range)
        tail_from = max(last, hi) + 1
        taker = _Taker(in_range + extra, tail_from, avoid)
        for x in todo:
            segs = taker.take(x.quota, floor)
            tail = seg.total(seg.intersect([tuple(g) for g in segs], [(tail_from, seg.INF)]))
            gap = seg.total(seg.intersect([tuple(g) for g in segs], extra))
            range_qty += seg.total(seg.intersect([tuple(g) for g in segs], in_range))
            gap_qty += gap
            over += tail
            lines[(x.bill_no, x.seq)] = {
                "segs": segs,
                "src": SEQ_RANGE,
                "tail": tail,
                "gap": gap,
                "jumped": taker.jumped,
            }
    else:
        tail_from = last + 1
        taker = _Taker([], tail_from, avoid)
        for x in todo:
            segs = taker.take(x.quota, floor)
            over += x.quota
            lines[(x.bill_no, x.seq)] = {"segs": segs, "src": "TAIL", "tail": x.quota, "gap": 0, "jumped": taker.jumped}
    top = max([last] + [g[1] for v in lines.values() for g in v["segs"]])
    return {
        "lines": lines,
        "top": top,
        "range_qty": range_qty,
        "gap_qty": gap_qty,
        "overflow_qty": over,
        "tail_from": max(tail_from, floor or 0),
    }


# ================================================================== 重号（2026-12-15）


def _ranges(xs) -> list[list[int]]:
    """流水集合 → 合并后的号段 [[起, 止], …]。"""
    out: list[list[int]] = []
    for q in sorted(xs):
        if out and out[-1][1] + 1 == q:
            out[-1][1] = q
        else:
            out.append([q, q])
    return out


def _seq_set(ranges) -> list[int]:
    return [q for a, b in ranges or [] for q in range(int(a), int(b) + 1)]


def _dup_needed(todo: list[Line], dual: bool) -> bool:
    """要不要逐号查重：本次的前缀（双 SN 含第二前缀）与别的前缀互为开头（rules.overlap_exists），或规则带附件项次且
    后连接符拼不开（项次 1 + 流水 10001 与项次 11 + 流水 0001 相同），或同一前缀下有可能重号的别的流水格式
    （2026-12-16，见 _dup_needed_specs）。都不是时编不出与别人相同的号，不查。"""
    specs = {x.res.spec() for x in todo if x.res is not None and x.res.ready}
    if dual:
        specs |= {x.res2.spec() for x in todo if x.res2 is not None and x.res2.ready}
    return _dup_needed_specs(specs)


def _dup_needed_specs(specs) -> bool:
    """2026-12-16 起同一前缀下可以有几种流水格式：本次的格式与前缀下在用的别的格式（rules.format_risk_exists）、
    或本次里同一前缀的几种格式之间（rules.specs_format_risk）可能编出相同的号时也要查。"""
    specs = list(specs)
    memo: dict[str, bool] = {}
    for sp in specs:
        if sp.with_attach and not sp.attach_safe:
            return True
        if sp.prefix not in memo:
            memo[sp.prefix] = rules.overlap_exists(sp.prefix)
        if memo[sp.prefix]:
            return True
    if rules.specs_format_risk(specs):
        return True
    return any(rules.format_risk_exists(sp) for sp in specs)


def _line_sns(src: tuple):
    """一个物料行的号（流水, 完整 SN），按号段先后。src = (规则, 号段, 自动突破, 米数, 单位, 附件项次)。"""
    spec, segs, grow, length, unit, attach = src
    for a, b in segs:
        parts = codec.split_by_width(a, b, spec) if grow else [(a, b, spec.seq_len)]
        for s0, e0, w in parts:
            ws = codec.widen(spec, w) if w != spec.seq_len else spec
            for q in range(s0, e0 + 1):
                yield q, codec.format_sn(q, ws, length, unit, attach)


def _dup_sources(items: list[dict], lines: dict[tuple[str, int], Line]) -> list[tuple[dict, tuple, tuple | None]]:
    """预演计划的物料行 → 查重用的（行, 第一 SN 来源, 第二 SN 来源）。"""
    out = []
    for it in items:
        x = lines[(it["bill_no"], it["seq"])]
        sub = it.get("sub")
        src1 = (x.res.spec(), it["segs"], it["seq_grow"], it["length"], it.get("unit"), it["attach"])
        src2 = (
            None
            if sub is None
            else (x.res2.spec(), sub["segs"], sub["seq_grow"], sub["length"], sub.get("unit"), it["attach"])
        )
        out.append((it, src1, src2))
    return out


def _lookup(sns: list[str], cache: dict[str, dict | None], latest: bool) -> None:
    """查全公司 SN 登记：cache[sn] = {pi, origin, slot}（已有）/ None（没有）。latest（生成事务内）：在独立短事务里读
    最新已提交的（本事务的一致性快照可能早于先生成的那一笔的提交；不加锁读，免得锁住还不存在的键的间隙）。"""
    todo = [sn for sn in dict.fromkeys(sns) if sn not in cache]
    if not todo:
        return
    if latest and db.tx_local() is not None:
        with db.new_tx():
            _lookup_rows(todo, cache)
    else:
        _lookup_rows(todo, cache)


def _lookup_rows(sns: list[str], cache: dict[str, dict | None]) -> None:
    for i in range(0, len(sns), 1000):
        part = sns[i : i + 1000]
        for sn in part:
            cache[sn] = None
        hits = db.all(f"SELECT sn, kind FROM sn_registry WHERE sn IN ({marks(len(part))})", *part)
        first = [h["sn"] for h in hits if int(h["kind"]) == registry.FIRST]
        second = [h["sn"] for h in hits if int(h["kind"]) == registry.SECOND]
        for sn in first:
            cache[sn] = {"pi": "-", "origin": util.ORIGIN_GEN, "slot": 1}
        for sn in second:
            cache[sn] = {"pi": "-", "origin": util.ORIGIN_GEN, "slot": 2}
        if first:
            for r in db.all(f"SELECT sn, pi_no, origin FROM sn_item WHERE sn IN ({marks(len(first))})", *first):
                cache[r["sn"]] = {"pi": r["pi_no"], "origin": r["origin"], "slot": 1}
        if second:
            for r in db.all(
                "SELECT s.sn2, s.seq_pi_no, i.origin FROM sn_item_sub s LEFT JOIN sn_item i ON i.id = s.item_id "
                f"WHERE s.sn2 IN ({marks(len(second))})",
                *second,
            ):
                cache[r["sn2"]] = {"pi": r["seq_pi_no"], "origin": r["origin"] or util.ORIGIN_GEN, "slot": 2}


def _find_dups(
    pi: str, sources: list[tuple[dict, tuple, tuple | None]], cache: dict[str, dict | None], latest: bool
) -> list[dict]:
    """逐号查重：本批的号（双 SN 第 i 个第一 SN 与第 i 个第二 SN 为一件）与全公司 SN 登记相同，或与本批前面的号相同
    （本批内部），这一件即重号（双 SN 两个号一起跳过）。返回重号（按本批的先后）：slot 重的是第一 / 第二 SN、sn、
    seq（重的那个号的流水）、seq1 / seq2（这一件的第一、第二 SN 流水，跳过用）、物料行与和谁重号（hit_pi、hit_origin：
    GEN 生成 / IMPORT 导入 / BATCH 本批内部，hit_slot 对方是第一 / 第二 SN，本批内部时 hit_line 为前面那个号的
    「单据编号/行号」）。"""
    per = []
    sns: list[str] = []
    for it, s1, s2 in sources:
        l1 = list(_line_sns(s1))
        l2 = list(_line_sns(s2)) if s2 is not None else None
        per.append((it, l1, l2))
        sns += [x for _, x in l1]
        if l2:
            sns += [x for _, x in l2]
    _lookup(sns, cache, latest)
    seen: dict[str, tuple[str, int]] = {}
    out: list[dict] = []
    for it, l1, l2 in per:
        here = f"{it['bill_no']}/{it['seq']}"
        for i, (q1, sn1) in enumerate(l1):
            q2, sn2 = l2[i] if l2 else (None, None)
            pair = [(1, q1, sn1)] + ([] if sn2 is None else [(2, q2, sn2)])
            hit = None
            for slot, q, sn in pair:
                h = cache.get(sn)
                if h is not None:
                    hit = (slot, q, sn, h["pi"], h["origin"], h["slot"], None)
                elif sn in seen:
                    line, other_slot = seen[sn]
                    hit = (slot, q, sn, pi, DUP_BATCH, other_slot, line)
                elif slot == 2 and sn == sn1:
                    hit = (slot, q, sn, pi, DUP_BATCH, 1, here)
                if hit is not None:
                    break
            if hit is None:
                seen[sn1] = (here, 1)
                if sn2 is not None:
                    seen[sn2] = (here, 2)
                continue
            slot, q, sn, hpi, horigin, hslot, hline = hit
            out.append(
                {
                    "slot": slot,
                    "sn": sn,
                    "seq": q,
                    "seq1": q1,
                    "seq2": q2,
                    "bill_no": it["bill_no"],
                    "line_seq": it["seq"],
                    "hit_pi": hpi,
                    "hit_origin": horigin,
                    "hit_slot": hslot,
                    "hit_line": hline,
                }
            )
    return out


def _dup_row(d: dict) -> list:
    """重号明细（存进预演，导出用）：[SN, 流水, 第一/第二 SN, 单据编号, 行号, 和谁重号的 PI, 来源, 对方第一/第二 SN,
    本批内部时前面那个号的单据编号/行号]。"""
    return [
        d["sn"],
        d["seq"],
        d["slot"],
        d["bill_no"],
        d["line_seq"],
        d["hit_pi"],
        d["hit_origin"],
        d["hit_slot"],
        d.get("hit_line"),
    ]


def _dup_summary(found: list[dict], qty: int) -> dict:
    """重号汇总（预演、确认框、生成详情）：qty 跳过的件数；segments 按号段合并（同一物料行、同一个 SN 位、和同一处
    重号、流水连续的合成一段），最多 DUP_LIST_MAX 段，segment_total 为合计段数；percent 为重号占本次排到的号
    （本批数量 qty + 跳过的件数）的百分比（跳过的比生成的多时也不超过 100%），warn 超过 SN_DUP_WARN_PERCENT 时
    提示「建议更换前缀」（不拦）。
    found 里成段的（第二 SN 跟随时第二前缀下已有号，见 _taken_found）带 qty、seq_end、sn_end；taken2_qty 为其中
    这类的件数（2026-12-28）。"""
    segs: list[dict] = []
    for d in found:
        k = (d["bill_no"], d["line_seq"], d["slot"], d["hit_pi"], d["hit_origin"], d["hit_slot"], d.get("hit_line"))
        n_, end, end_sn = int(d.get("qty") or 1), d.get("seq_end", d["seq"]), d.get("sn_end", d["sn"])
        last = segs[-1] if segs else None
        if last is not None and last["_k"] == k and last["end_seq"] + 1 == d["seq"]:
            last["end_seq"] = end
            last["end_sn"] = end_sn
            last["qty"] += n_
            continue
        segs.append(
            {
                "_k": k,
                "slot": d["slot"],
                "bill_no": d["bill_no"],
                "line_seq": d["line_seq"],
                "start_seq": d["seq"],
                "end_seq": end,
                "start_sn": d["sn"],
                "end_sn": end_sn,
                "qty": n_,
                "hit_pi": d["hit_pi"],
                "hit_origin": d["hit_origin"],
                "hit_slot": d["hit_slot"],
                "hit_line": d.get("hit_line"),
            }
        )
    for g in segs:
        g.pop("_k")
    n = sum(g["qty"] for g in segs)
    pct = settings.dup_warn_percent
    seen = qty + n
    return {
        "qty": n,
        "taken2_qty": sum(g["qty"] for g in segs if g["hit_origin"] == DUP_TAKEN2),
        "segments": segs[:DUP_LIST_MAX],
        "segment_total": len(segs),
        "truncated": len(segs) > DUP_LIST_MAX,
        "percent": round(n * 100 / seen, 1) if seen else 0,
        "warn_percent": pct,
        "warn": n > 0 and n * 100 > pct * seen,
    }


# ================================================================== 物料行与生成条件


@dataclass
class Line:
    """一条参与生成的物料行。"""

    bill_no: str
    seq: int
    material_code: str
    customer_code: str
    org_code: str
    pi: str
    qty: int
    own: int
    length: str
    length_source: str
    unit: str
    unit_source: str
    attach: str
    res: rules.Resolved | None
    block: str | None = None
    issues: list[str] = field(default_factory=list)
    #: 物料行失效（line_void）：不参与排号，额度按 0 算
    void: bool = False
    #: 双 SN 的 PI：第二 SN 的规则（单据规则 sn_bill_rule2，没有时为 PI 默认规则 sn_pi_rule2）；单 SN 为 False / None
    dual: bool = False
    res2: rules.Resolved | None = None
    #: 双 SN 的 PI 里这一行设为不生成 SN2（2026-12-30，sn_line_sn2_off）：只出第一 SN，不看第二 SN 的规则
    sn2_off: bool = False
    #: 所在单据用的登记的前缀（单据规则，没有时为 PI 默认规则；没选规则为 None）：一次生成只能有一个前缀
    reg_prefix: str | None = None
    reg_prefix2: str | None = None
    #: 所在单据自己生成、还没删的号的前缀（单据前缀锁定；没号为 None）
    locked: str | None = None
    locked2: str | None = None
    #: 所在单据自己生成、还没删的号的流水格式（单据流水格式锁定，2026-12-16；没号为 None）
    locked_fmt: tuple | None = None
    locked_fmt2: tuple | None = None
    #: 导入到这一行的号的枚数（见 import_own；已计入 own）：导入的号与生成的号一样占本行额度
    imported: int = 0

    @property
    def quota(self) -> int:
        return 0 if self.void else max(0, self.qty - self.own)

    @property
    def sn2(self) -> bool:
        """这一行生成第二 SN：PI 开启双 SN，且这一行没有设为不生成。"""
        return self.dual and not self.sn2_off


def _load_lines(pi: str, keys: list[tuple[str, int]]) -> list[Line]:
    """按给定顺序取物料行（快照 + 计数 + 附件项次 + 规则 + 单据冻结），并判断生成条件。"""
    return load_lines_of({pi: keys})[pi]


def load_lines_of(groups: dict[str, list[tuple[str, int]]]) -> dict[str, list[Line]]:
    """多张 PI 的 _load_lines 一次取（生成页列表逐 PI 判断「需先选规则 / 不能生成」用）：快照、计数、附件项次、
    米数、产品单位、单据冻结、失效条件各一条 SQL，PI 的规则登记按 PI 查；
    每张 PI 的结果与单独调用 _load_lines 相同。生成条件只看物料行自己（没选中的行不拦，见文首）。"""
    out: dict[str, list[Line]] = {pi: [] for pi in groups}
    all_keys = [k for keys in groups.values() for k in keys]
    if not all_keys:
        return out
    bills = sorted({k[0] for k in all_keys})
    snap = {
        (r["bill_no"], r["seq"]): r
        for r in db.all(f"SELECT * FROM sn_prd_mo WHERE bill_no IN ({marks(len(bills))})", *bills)
    }
    counts, fills, lens, units = orders.line_extras(all_keys)
    blocks = changes.generation_blocks(bills)
    imported = import_own(bills)
    imp_units = import_values(bills, "unit")
    imp_lengths = import_values(bills, "length_text")
    vrule = line_void.current()
    regs = rules.pi_rules([pi for pi, keys in groups.items() if keys])
    duals = rules.dual_pis(pi for pi, keys in groups.items() if keys)
    with rules.second():
        regs2 = rules.pi_rules(sorted(duals))
    offs = sn2_off_keys(k for pi, keys in groups.items() if pi in duals for k in keys)
    # 前缀能否用的判断结果、各前缀的项次拦截状态（同一次判断里共用）
    taken: dict = {}
    for pi, keys in groups.items():
        if not keys:
            continue
        # 按单据选规则：各单据用单据规则，没有时为本 PI 的默认规则（同一登记只解析一次）
        pbills = {k[0] for k in keys}
        eff = rules.effective_regs(pi, pbills, regs.get(pi))
        dual = pi in duals
        eff2: dict[str, dict | None] = {}
        used = rules.bills_used_prefixes(pbills)
        used2: dict[str, str] = {}
        # 有号的单据的流水格式与附件项次段（按单据锁定）：只在同一前缀下有几种时才会不同，按单据取一枚号即可
        fmts = rules.bills_used_formats(sorted(used))
        fmts2: dict = {}
        if dual:
            with rules.second():
                eff2 = rules.effective_regs(pi, pbills, regs2.get(pi))
                used2 = rules.bills_used_prefixes(pbills)
                fmts2 = rules.bills_used_formats(sorted(used2))
        memo_res: dict[tuple, rules.Resolved | None] = {}

        def res_of(row: dict | None, second: bool, pi: str = pi, memo_res: dict = memo_res):
            if row is None:
                return None
            mk = (second, row["prefix"], row["rule_id"], row["custom_json"], row["seq_start"])
            if mk not in memo_res:
                if second:
                    with rules.second():
                        memo_res[mk] = rules._registered(pi, row)
                else:
                    memo_res[mk] = rules._registered(pi, row)
            return memo_res[mk]

        for k in keys:
            r = snap.get(k)
            if r is None:
                raise biz(ErrorCode.ORDER_LINE_NOT_FOUND, bill_no=k[0], seq=k[1])
            if r["pi"] != pi:
                raise biz(ErrorCode.GEN_SCOPE_INVALID)
            c = counts.get(k)
            reg = eff.get(k[0])
            res = res_of(reg, False)
            reg2 = eff2.get(k[0]) if dual else None
            res2 = res_of(reg2, True) if dual else None
            attach, _src = orders.effective_attach(r, fills.get(k))
            length, length_src = orders.effective_length(r, lens.get(k))
            if k in imp_lengths:
                # 导入列里有的值都带上：导入时填的米数覆盖金蝶值、页面填写值
                length, length_src = imp_lengths[k], LENGTH_IMPORT
            unit, unit_src = orders.effective_unit(r, units.get(k))
            if k in imp_units:
                # 导入列里有的值都带上：导入时填的产品单位覆盖金蝶值、页面填写值
                unit, unit_src = imp_units[k], UNIT_IMPORT
            line = Line(
                r["bill_no"],
                r["seq"],
                r["material_code"],
                r["customer_code"],
                r["org_code"],
                r["pi"],
                orders.sn_qty(r),
                (0 if c is None else int(c["own_generated"])) + imported.get(k, 0),
                length,
                length_src,
                unit,
                unit_src,
                attach,
                res,
                blocks[r["bill_no"]],
                void=vrule.is_void(r),
                dual=dual,
                res2=res2,
                sn2_off=dual and k in offs,
                reg_prefix=None if reg is None else reg["prefix"],
                reg_prefix2=None if reg2 is None else reg2["prefix"],
                locked=used.get(k[0]),
                locked2=used2.get(k[0]),
                locked_fmt=(fmts.get(k[0]) or (None, None))[1],
                locked_fmt2=(fmts2.get(k[0]) or (None, None))[1],
                imported=imported.get(k, 0),
            )
            _check(line, reg, taken, reg2)
            out[pi].append(line)
    return out


def import_own_sql(alias: str) -> str:
    """SQL 表达式：别名 alias 的订单快照行（sn_prd_mo）导入到这一行的号的枚数（与 import_own 同一口径），
    PI 列表、分配页「还可生成」与本单生成数（own_generated）相加后算可生成；走导入表索引 ix_import_bill。"""
    return (
        f"(SELECT COUNT(*) FROM sn_import_item xs WHERE xs.bill_no = {alias}.bill_no AND xs.bill_seq = {alias}.seq "
        "AND (xs.deleted_at IS NULL OR xs.deleted_away = 1))"
    )


#: 米数、产品单位的来源：取导入时填的（见 import_values，覆盖金蝶值与页面填写值）
LENGTH_IMPORT = UNIT_IMPORT = "IMPORT"


def import_values(bills, col: str) -> dict[tuple[str, int], str]:
    """（单据, ERP行号）→ 导入到这一行的号填的米数（col = length_text）或产品单位（col = unit）：
    这一行导入记录（没整单删除的）里有值的只有一种时才给（为空的不算；不同的值不给，保留原来的值）。
    导入记录里的值是文件里填的，2026-12-29 起没填的按物料行带出后存下（见 shown_values）。
    覆盖金蝶值与页面填写值：生成页显示它、生成剩下的额度也用它；只是读的时候带上，不写成页面填写值
    （整单删除导入后恢复为原来的值）。"""
    assert col in ("length_text", "unit")
    nos = sorted(set(bills))
    if not nos:
        return {}
    return {
        (r["bill_no"], int(r["bill_seq"])): r["v"]
        for r in db.all(
            f"SELECT bill_no, bill_seq, MAX({col}) v, COUNT(DISTINCT {col}) n FROM sn_import_item "
            f"WHERE bill_no IN ({marks(len(nos))}) AND deleted_at IS NULL AND {col} IS NOT NULL AND {col} <> '' "
            "GROUP BY bill_no, bill_seq",
            *nos,
        )
        if int(r["n"]) == 1
    }


def shown_values(ls: list[dict]) -> dict[tuple[str, int], tuple[str, str]]:
    """物料行（订单快照 sn_prd_mo 的行）→ (米数, 产品单位)：生成页这一行显示、生成剩下的额度时用的值，
    取法同 load_lines_of：这一行导入的号的值只有一种时用它（import_values），否则页面填写值，再否则金蝶值；
    都没有为空串。只读，不改生成页。SN 导入没填米数、产品单位的行按它带出（2026-12-29）。"""
    keys = [(r["bill_no"], int(r["seq"])) for r in ls]
    if not keys:
        return {}
    _counts, _fills, lens, units = orders.line_extras(keys)
    bills = sorted({k[0] for k in keys})
    imp_lengths = import_values(bills, "length_text")
    imp_units = import_values(bills, "unit")
    out: dict[tuple[str, int], tuple[str, str]] = {}
    for r, k in zip(ls, keys, strict=True):
        length = imp_lengths[k] if k in imp_lengths else orders.effective_length(r, lens.get(k))[0]
        unit = imp_units[k] if k in imp_units else orders.effective_unit(r, units.get(k))[0]
        out[k] = (length, unit)
    return out


def import_own(bills) -> dict[tuple[str, int], int]:
    """（单据, ERP行号）→ 导入到这一行的号的枚数（按导入时的单据与行号，没删除的；号转走后仍算，
    与本单生成数 own_generated 一样「转移不退额度」；转走后在别处删掉的（deleted_away）也仍算，额度不退回）。
    导入的号与生成的号一样占本行额度：可生成 = 数量 − 本单生成数
    − 这个枚数；生成页详情、PI 列表、预演与确认生成、项次提示共用（SQL 里同一口径见 import_own_sql）。"""
    nos = sorted(set(bills))
    if not nos:
        return {}
    return {
        (r["bill_no"], int(r["bill_seq"])): int(r["n"])
        for r in db.all(
            f"SELECT bill_no, bill_seq, COUNT(*) n FROM sn_import_item WHERE bill_no IN ({marks(len(nos))}) "
            "AND (deleted_at IS NULL OR deleted_away = 1) GROUP BY bill_no, bill_seq",
            *nos,
        )
    }


def _rule_issue(
    line: Line,
    res: rules.Resolved | None,
    reg: dict | None,
    taken: dict,
    locked: str | None = None,
    locked_fmt: tuple | None = None,
    s: int = rules.SLOT1,
) -> str | None:
    """规则这一项的生成条件：NO_RULE 没选规则 / RULE_PREFIX 前缀不能用 / RULE_PI_PREFIX 与登记的前缀不同 /
    RULE_BILL_LOCKED 单据已用别的前缀或别的流水格式出号（如单据在金蝶改了 PI 后沿用的新 PI 默认规则是别的前缀，
    或同一前缀的别的流水格式、附件项次段，2026-12-16 变更（五）、（六）），须选与它相同的规则 /
    RULE_ROLE 前缀正被另一用途使用（选规则后别的 PI 先按另一用途生成了，2026-12-28），须重新选规则。
    s：规则的用途（第一 / 第二 SN）。"""
    if res is None:
        return "NO_RULE"
    if not res.ready:
        return "RULE_PREFIX"
    if rules.role_taken(res, s, taken):
        return "RULE_ROLE"
    if res.plan in (rules.PLAN_NEW, rules.PLAN_CLAIM, rules.PLAN_SHARE, rules.PLAN_INC) and not _prefix_ok(
        line, taken, res
    ):
        # 自定义规则选定后（或规则库版本首次归属本 PI、共用别的 PI 的前缀前）前缀被尚未归属的版本占用、
        # 与别的前缀一个是另一个的开头，或已按别的进制 / 位数用了这个前缀：须改前缀，免得生成时才失败
        return "RULE_PREFIX"
    if reg is not None and res.spec().prefix != reg["prefix"]:
        # 规则在规则库换了前缀（另出版本）后与单据用的登记的前缀不同，须重新选规则
        return "RULE_PI_PREFIX"
    if locked is not None and res.spec().prefix != locked:
        return "RULE_BILL_LOCKED"
    if locked_fmt is not None:
        mk = ("fmt", res.version.get("id"), res.spec())
        if mk not in taken:
            taken[mk] = rules.version_lock(res.version)
        if taken[mk] != tuple(locked_fmt):
            return "RULE_BILL_LOCKED"
    return None


#: 第二 SN 规则的生成条件（与第一 SN 的同名条件对应）
ISSUE2 = {
    "NO_RULE": "NO_RULE2",
    "RULE_PREFIX": "RULE2_PREFIX",
    "RULE_PI_PREFIX": "RULE2_PI_PREFIX",
    "RULE_BILL_LOCKED": "RULE2_BILL_LOCKED",
    "RULE_ROLE": "RULE2_ROLE",
}


def _check(line: Line, reg: dict | None, taken: dict, reg2: dict | None = None) -> None:
    """生成条件（只对还有额度的物料行）。reg：本 PI 的规则登记；taken：前缀能否用的判断结果（同一次判断里共用）。
    双 SN 的 PI 另按第二 SN 的规则登记 reg2 判断（NO_RULE2 / RULE2_PREFIX / RULE2_PI_PREFIX / RULE2_ROLE 等）。"""
    if line.quota <= 0:
        return
    if line.block:
        line.issues.append(line.block)
    code = _rule_issue(line, line.res, reg, taken, line.locked, line.locked_fmt)
    if code is not None:
        line.issues.append(code)
    spec = line.res.spec() if line.res is not None and line.res.ready else None
    specs = [spec]
    # 不生成 SN2 的行不看第二 SN 的规则（2026-12-30）
    if line.sn2:
        code = _rule_issue(line, line.res2, reg2, taken, line.locked2, line.locked_fmt2, rules.SLOT2)
        if code is not None:
            line.issues.append(ISSUE2[code])
        specs.append(line.res2.spec() if line.res2 is not None and line.res2.ready else None)
    # 米数、产品单位用金蝶原值（含中文也照用）；金蝶为空且页面未填写时须先填写（规则不带米数 / 单位时不影响）
    if line.length_source == orders.LENGTH_EMPTY and any(sp is None or sp.with_length for sp in specs):
        line.issues.append("LENGTH_EMPTY")
    if any(sp is not None and sp.with_unit for sp in specs) and line.unit_source == orders.UNIT_EMPTY:
        line.issues.append("UNIT_EMPTY")
    # 附件项次必填，且须为数字（按数字排先后）
    if not line.attach:
        line.issues.append("ATTACH_EMPTY")
    elif attach_key(line.attach) is None:
        # 规则带附件项次时项次原样写入 SN（前缀与流水之间），须为数字才能与连接符分开，也由这一条保证
        line.issues.append("ATTACH_NOT_NUMERIC")


def _prefix_ok(line: Line, memo: dict | None, res: rules.Resolved | None = None) -> bool:
    """前缀能否给本 PI 用（同一次判断里同一前缀、格式只查一次）；规则库版本首次归属时不算它自己。
    带识别码的规则按自增前缀判断（rules.inc_usable：防重只看前缀层、本 PI 的值没被别的 PI 先占）。
    res：要判断的规则（默认第一 SN 的 line.res）。"""
    res = line.res if res is None else res
    if res.inc is not None:
        return rules.inc_usable(res, line.pi)
    spec = res.spec()
    own = res.version["id"] if res.plan == rules.PLAN_CLAIM else None
    k = (
        spec.prefix,
        spec.base,
        spec.seq_len,
        spec.charset,
        spec.with_attach,
        spec.attach_head,
        spec.attach_tail,
        line.pi,
        own,
    )
    if memo is None or k not in memo:
        ok = rules.prefix_usable(spec.prefix, spec, line.pi, own)
        if memo is None:
            return ok
        memo[k] = ok
    return memo[k]


_ATTACH_NUM = re.compile(r"^\d+(\.\d+)?$")


def attach_key(attach: str | None) -> Decimal | None:
    """附件项次的数值（"01" 与 "1" 相同）；为空或不是数字时 None（不能生成，见 _check）。"""
    v = (attach or "").strip()
    return Decimal(v) if _ATTACH_NUM.match(v) else None


def attach_order(attach: str) -> tuple:
    """附件项次的排序次序：按数字比大小（"2" 在 "10" 前，"01" 与 "1" 相同）；不是数字的排在数字之后、按文字比。"""
    k = attach_key(attach)
    if k is not None:
        return (0, k, "")
    return (1, Decimal(0), (attach or "").strip())


# ================================================================== 更小项次未生成的提示（按前缀，不拦）

#: 提示里最多列出的物料行（其余只计行数）
LOWER_LIST_MAX = 3


def _prefix_pending(prefix: str, memo: dict, only_pi: str | None = None) -> list[dict]:
    """用这个前缀的单据（单据规则，没有时为所在 PI 的默认规则；only_pi 给定时只看这张 PI）里还有额度、项次为数字的
    物料行。
    失效的物料行、冻结或暂停交付单据的行、删过号的行（删号后重新生成接在最大号之后）不算。
    第二 SN 上下文看登记了第二前缀的 PI。"""
    mk = ("pending", rules.slot(), prefix, only_pi)
    if mk in memo:
        return memo[mk]
    # 用这个前缀的物料行：所在单据的单据规则是它，或没有单据规则、所在 PI 的默认规则是它（按单据选规则）
    only = "" if only_pi is None else "AND m.pi = %s "
    oargs = [] if only_pi is None else [only_pi]
    bt, pt = rules.bill_table(), rules.reg_table()
    snap = db.all(
        "SELECT * FROM ("
        f"SELECT m.* FROM sn_prd_mo m JOIN {bt} b ON b.bill_no = m.bill_no WHERE b.prefix = %s {only}"
        f"UNION ALL SELECT m.* FROM sn_prd_mo m JOIN {pt} r ON r.pi_no = m.pi WHERE r.prefix = %s {only}"
        f"AND NOT EXISTS (SELECT 1 FROM {bt} b WHERE b.bill_no = m.bill_no)"
        ") t ORDER BY pi, bill_no, seq",
        prefix,
        *oargs,
        prefix,
        *oargs,
    )
    out: list[dict] = []
    if snap:
        keys = [(r["bill_no"], r["seq"]) for r in snap]
        counts, fills, _lens, _units = orders.line_extras(keys)
        bills = sorted({k[0] for k in keys})
        ph = marks(len(bills))
        held = set(
            db.column(
                f"SELECT bill_no FROM sn_bill_ledger WHERE bill_no IN ({ph}) "
                "AND (pi_frozen <> 0 OR suspend IS NOT NULL)",
                *bills,
            )
        )
        deleted = {
            (r["bill_no"], int(r["bill_seq"]))
            for r in db.all(
                f"SELECT DISTINCT bill_no, bill_seq FROM sn_item_deleted WHERE bill_no IN ({ph})",
                *bills,
            )
        }
        vrule = line_void.current()
        # 导入的号与生成的号一样占额度
        imported = import_own(bills)
        for r in snap:
            k = (r["bill_no"], r["seq"])
            c = counts.get(k)
            quota = orders.sn_qty(r) - (0 if c is None else int(c["own_generated"])) - imported.get(k, 0)
            if quota <= 0 or vrule.is_void(r) or r["bill_no"] in held or k in deleted:
                continue
            attach, _src = orders.effective_attach(r, fills.get(k))
            ak = attach_key(attach)
            if ak is None:
                continue
            out.append({"pi_no": r["pi"], "bill_no": r["bill_no"], "seq": r["seq"], "attach": attach, "key": ak})
    memo[mk] = out
    return out


def _lower_pending(pi: str, todo: list[Line]) -> dict:
    """提示（不拦）：同前缀没选中的物料行里还有比本次最大项次更小的项次没生成——它们之后生成时接在最大号之后，
    号排在本次之后。返回 {"total": 行数, "items": 前 LOWER_LIST_MAX 行（按项次、PI、单据、行号）}。
    带识别码的规则只看本 PI；双 SN 另看第二前缀，同一物料行只算一次。"""
    empty = {"total": 0, "items": []}
    top = max((k for k in (attach_key(x.attach) for x in todo) if k is not None), default=None)
    if top is None:
        return empty
    run = {(x.bill_no, x.seq) for x in todo}
    memo: dict = {}
    found: dict[tuple[str, int], dict] = {}

    def scan(res: rules.Resolved | None, prefix: str | None) -> None:
        if prefix is None:
            return
        only = pi if res is not None and res.inc is not None else None
        for b in _prefix_pending(prefix, memo, only):
            k = (b["bill_no"], b["seq"])
            if k not in run and b["key"] < top:
                found.setdefault(k, b)

    # 本次生成的前缀（一次生成只有一个，见 _one_prefix）
    scan(todo[0].res, _one_prefix(todo, False))
    if todo[0].sn2:
        with rules.second():
            scan(todo[0].res2, _one_prefix(todo, True))
    if not found:
        return empty
    ls = sorted(found.values(), key=lambda b: (b["key"], b["pi_no"], b["bill_no"], b["seq"]))
    return {
        "total": len(ls),
        "items": [{n: b[n] for n in ("pi_no", "bill_no", "seq", "attach")} for b in ls[:LOWER_LIST_MAX]],
    }


def _gen_order(ls: list[Line], scope: str) -> list[Line]:
    """排号顺序：先按附件项次从小到大（attach_order）。
    - 点选物料行（LINES）：同项次严格按点击先后（ls 即点击顺序），不按单据分组；
    - 勾整张单据（BILLS）：同项次按单据勾选先后（第一次出现的先后），同一单据内按行号。"""
    if scope == SCOPE_LINES:
        idx = {id(x): i for i, x in enumerate(ls)}
        return sorted(ls, key=lambda x: (attach_order(x.attach), idx[id(x)]))
    rank: dict[str, int] = {}
    for x in ls:
        rank.setdefault(x.bill_no, len(rank))
    return sorted(ls, key=lambda x: (attach_order(x.attach), rank[x.bill_no], x.seq))


def _scope_keys(pi: str, scope: str, bills_in: list[str] | None, lines_in: list[dict] | None) -> list[tuple[str, int]]:
    if scope == SCOPE_BILLS:
        nos = list(dict.fromkeys(util.trim(b) for b in bills_in or [] if util.trim(b)))
        if not nos:
            raise biz(ErrorCode.GEN_SCOPE_INVALID)
        keys = []
        for no in nos:
            b = orders.must_bill(no)
            if b.pi != pi:
                raise biz(ErrorCode.GEN_SCOPE_INVALID)
            keys += [(no, x["seq"]) for x in b.lines]
        return keys
    if scope == SCOPE_LINES:
        keys = list(dict.fromkeys((util.trim(x.get("bill_no")), int(x.get("seq") or 0)) for x in lines_in or []))
        if not keys:
            raise biz(ErrorCode.GEN_SCOPE_INVALID)
        return keys
    raise biz(ErrorCode.GEN_SCOPE_INVALID)


# ================================================================== 预演


#: 前缀不同的提示里最多列出的单据
MULTI_PREFIX_LIST_MAX = 6


def _one_prefix(todo: list[Line], second: bool) -> str | None:
    """本次生成的前缀（各行所在单据用的登记的前缀；没选规则的行不算）：不止一个时报 GEN_MULTI_PREFIX（按单据列出）。"""
    by: dict[str, list[str]] = {}
    for x in todo:
        p = x.reg_prefix2 if second else x.reg_prefix
        if p is not None and x.bill_no not in by.setdefault(p, []):
            by[p].append(x.bill_no)
    if len(by) <= 1:
        return next(iter(by), None)
    parts = []
    for p, bills in sorted(by.items()):
        shown = "、".join(bills[:MULTI_PREFIX_LIST_MAX]) + ("…" if len(bills) > MULTI_PREFIX_LIST_MAX else "")
        parts.append(f"{shown} → {p}")
    raise biz(ErrorCode.GEN_MULTI_PREFIX, detail=("SN2 " if second else "") + "；".join(parts))


def _check_pair(pi: str, todo: list[Line]) -> None:
    """双 SN（2026-12-29 起按号）：第一、第二 SN 的前缀不能相同或一个是另一个的开头（RULE2_SAME_PREFIX）。
    选规则时只与本 PI 另一个 SN 现在有号的前缀比（rules.check_pair），这里另比本次一起生成的两个前缀（两边都还没号，
    同一事务写入）；预演与生成事务里都查。比较用的前缀：登记的前缀、规则的完整前缀与规则前缀（带识别码的为前缀层文本）。"""
    heads: dict[int, dict[str, str]] = {rules.SLOT1: {}, rules.SLOT2: {}}
    for x in todo:
        for s, res, reg in ((rules.SLOT1, x.res, x.reg_prefix), (rules.SLOT2, x.res2, x.reg_prefix2)):
            if res is None or not res.ready:
                continue
            shown = res.spec().prefix
            for h in (reg, shown, rules.role_key(res)):
                if h:
                    heads[s].setdefault(h, shown)
    for h1, p1 in sorted(heads[rules.SLOT1].items()):
        for h2, p2 in sorted(heads[rules.SLOT2].items()):
            if rules._overlap(h1, h2):
                raise biz(ErrorCode.RULE2_SAME_PREFIX, prefix=p2, first=p1)
    # 与本 PI 另一个 SN 现在有号的前缀比（同选规则时；另一个 SN 的号各取一次）
    for s, other in ((rules.SLOT1, rules.SLOT2), (rules.SLOT2, rules.SLOT1)):
        if not heads[s]:
            continue
        live = rules.pair_heads(pi, other)
        if not live:
            continue
        mine = {
            (rules.role_key(r), r.spec().prefix)
            for r in ((x.res if s == rules.SLOT1 else x.res2) for x in todo)
            if r is not None and r.ready
        }
        with rules.use_slot(s):
            for key, prefix in sorted(mine):
                rules.check_pair(pi, key, prefix, live)


def _seq_start_of(todo: list[Line], second: bool) -> int | None:
    """本次生成各行所在单据登记的起始号里最大的（没有为 None）。second：第二 SN 的起始号。"""
    xs = [int(r.seq_start) for r in ((x.res2 if second else x.res) for x in todo) if r is not None and r.seq_start]
    return max(xs, default=None)


def _one_seq_start(todo: list[Line], second: bool, last: int = 0) -> None:
    """一次生成里登记的起始号（各行所在单据用的登记：单据规则，没有时为 PI 默认规则）须只有一个：几张单据登记了
    不同的起始号时报 GEN_SEQ_START_MULTI（按起始号列出单据），请分开生成（2026-12-16）。没登记起始号的单据不算；
    起始号相同的照常（按它接号，见 _assign）。second：第二 SN 的起始号。
    last：前缀最大号。不大于它的起始号已被越过（同前缀别的 PI 先生成到了它之后），本来就不起作用
    （接号从最大号 + 1 起），不算进来，免得几个都已失效的起始号仍报「起始号不同」。"""
    by: dict[int, list[str]] = {}
    for x in todo:
        r = x.res2 if second else x.res
        if (
            r is not None
            and r.seq_start
            and int(r.seq_start) > last
            and x.bill_no not in by.setdefault(int(r.seq_start), [])
        ):
            by[int(r.seq_start)].append(x.bill_no)
    if len(by) <= 1:
        return
    parts = []
    for v, bills in sorted(by.items()):
        shown = "、".join(bills[:MULTI_PREFIX_LIST_MAX]) + ("…" if len(bills) > MULTI_PREFIX_LIST_MAX else "")
        parts.append(f"{shown} → {v}")
    raise biz(ErrorCode.GEN_SEQ_START_MULTI, detail=("SN2 " if second else "") + "；".join(parts))


def _plan(
    pi: str,
    scope: str,
    keys: list[tuple[str, int]],
    seq: dict | None = None,
    skip: dict | None = None,
    search: bool = True,
    seq2: dict | None = None,
    fresh: bool = False,
) -> dict:
    """按排号顺序（见 _gen_order）给每个还有额度的物料行切号（整行额度，不拆行），接在本 PI 规则前缀的最大号之后；
    流水来源见 seq（默认 MAX）。返回计划（不落库）；不能生成时 issues 非空。
    可生成时另带 lower_pending：同前缀没选中的行里还有更小项次没生成（只提示，不拦，不参与确认生成时的比对）。
    重号（2026-12-15）：skip 为已确认跳过的流水（{first, second}：[[起, 止], …]），search 时另逐号查重并跳过、补足；
    计划另带 skip（实际跳过的流水）、dup（重号汇总，见 _dup_summary）与 dup_detail（重号明细，导出用）。
    双 SN 第二 SN 的流水见 seq2（2026-12-28，默认 FOLLOW 跟随第一 SN）：跟随时第二 SN 的十进制流水与第一 SN 相同，
    第二前缀下该流水已有号时第一、第二 SN 一起跳过（search 时查，跳过的流水记在 skip.taken2，与重号一起列出、确认）；
    独立编号时第二 SN 在第二前缀下按 seq2 排（MAX / RANGE，与第一 SN 的流水来源同一口径）。
    双 SN 的 PI 按物料行设 SN2（2026-12-30）：只有不生成 SN2 的行时按单 SN 生成（只出第一 SN，计划里没有 dual、sub）；
    与生成 SN2 的行混在一起时不能生成（GEN_SN2_MIX；fresh = 确认生成时按最新数据重算，报预演已失效）。排号不变。"""
    seq = seq or {"mode": SEQ_MAX}
    ls = _gen_order(_load_lines(pi, keys), scope)
    todo = [x for x in ls if x.quota > 0]
    quota = sum(x.quota for x in todo)
    _one_sn2(pi, todo, fresh)
    # 按单据选规则：一次生成只能有一个前缀（第一 SN、第二 SN 各一个），按还有额度的物料行所在单据用的规则判断
    prefix = _one_prefix(todo, False)
    base = rules.prefix_last(prefix)
    issues = [
        {
            "bill_no": x.bill_no,
            "seq": x.seq,
            "material_code": x.material_code,
            "issues": x.issues,
            # 自定义前缀被占用时给出前缀，确认生成时按前缀冲突提示
            "prefix": x.res.version["prefix"] if "RULE_PREFIX" in x.issues and x.res.ready else None,
            # 带识别码：取不到值 / 预显示的值被别的 PI 先占（确认生成时按自增前缀提示原因）
            "inc": x.res is not None
            and x.res.inc is not None
            and ("RULE_PREFIX" in x.issues or "RULE_PI_PREFIX" in x.issues),
            # 双 SN：第二 SN 的前缀不能用时同上（确认生成时按第二 SN 的前缀提示）
            "prefix2": x.res2.version["prefix"] if "RULE2_PREFIX" in x.issues and x.res2 and x.res2.ready else None,
            "inc2": x.res2 is not None
            and x.res2.inc is not None
            and ("RULE2_PREFIX" in x.issues or "RULE2_PI_PREFIX" in x.issues),
        }
        for x in todo
        if x.issues
    ]
    out = {
        "pi_no": pi,
        "scope": scope,
        "quota": quota,
        "issues": issues,
        "items": [],
        # 前缀最大号（生成时按最新的最大号接号，只是起号变了时自动顺延，见 _generate_in_tx）
        "base_last_seq": base,
        "prefix": prefix,
        "seq": seq,
    }
    if not todo:
        out["issues"] = [{"bill_no": None, "seq": None, "material_code": None, "issues": ["QUOTA_EMPTY"]}]
        return out
    if issues:
        return out
    # 双 SN：第二 SN 默认跟随第一 SN 的流水（seq2 FOLLOW）；独立编号时在第二前缀下按 seq2 排（按第二 SN 的起始号）。
    # 同一物料行内第 i 个对第 i 个
    dual = bool(todo) and todo[0].sn2
    prefix2 = base2 = None
    seq2 = seq2 or {"mode": SEQ_FOLLOW}
    follow = dual and seq2["mode"] == SEQ_FOLLOW
    if dual:
        with rules.second():
            prefix2 = _one_prefix(todo, True)
            base2 = rules.prefix_last(prefix2)
        _check_pair(pi, todo)
        out["dual"] = True
        out["seq2"] = seq2
    # 起始号只能有一个（按单据选规则后，同前缀的几张单据可能各登记了不同的起始号）：不同时不能一起生成；
    # 已被前缀最大号越过的起始号不起作用，不算。第二 SN 跟随第一 SN 时不用第二 SN 的起始号
    _one_seq_start(todo, False, base)
    if dual and not follow:
        _one_seq_start(todo, True, base2 or 0)
    # 预演时登记的起始号（确认生成时与最新的比对：预演后起始号改了、或被同一登记的别的单据生成用掉清掉了，
    # 号会从别处起，报预演已失效，不自动顺延）
    out["seq_starts"] = [_seq_start_of(todo, False), _seq_start_of(todo, True) if dual and not follow else None]
    out["lower_pending"] = _lower_pending(pi, todo)
    qty = quota
    if qty > settings.gen_max_per_run:
        raise biz(ErrorCode.GEN_QTY_OVER_MAX, qty=qty, max=settings.gen_max_per_run)
    # 重号（2026-12-15）：skip 为预演时已确认跳过的流水（确认生成时照样跳过）；search 时逐号查重，重号的这一件
    # （双 SN 第一、第二 SN 一起）跳过、往后补足，补上的号再查，直到没有重号
    skip = skip or {}
    avoid1 = set(_seq_set(skip.get("first")))
    avoid2 = set(_seq_set(skip.get("second")))
    # 第二 SN 跟随时第二前缀下已有号的流水（第一、第二 SN 一起跳过；成段的，按号段存，不逐号展开）
    taken = seg.merge([tuple(g) for g in skip.get("taken2") or []]) if follow else []
    taken_pis: list[tuple[int, int, str]] = []
    check = search and _dup_needed(todo, dual)
    cache: dict[str, dict | None] = {}
    found_all: list[dict] = []
    by_key = {(x.bill_no, x.seq): x for x in todo}
    for _ in range(DUP_ROUNDS):
        avoid = _ranges(avoid1)
        if taken:
            avoid = [list(g) for g in seg.merge([tuple(g) for g in avoid] + taken)]
        got = _assign(prefix, todo, base, seq, avoid=avoid)
        got2 = None
        if follow:
            got2 = _follow(got, base2 or 0)
        elif dual:
            with rules.second():
                got2 = _assign(prefix2, todo, base2, seq2, second=True, avoid=_ranges(avoid2))
        out["items"] = _items_of(todo, got, got2, follow)
        if follow and search:
            new = _taken2(prefix2, [tuple(g) for v in got["lines"].values() for g in v["segs"]])
            if new:
                # 先跳过第二前缀下已有号的流水再查重（跳过后排到的号不同）
                taken_pis += new
                taken = seg.merge(taken + [(a, b) for a, b, _ in new])
                continue
        if not check:
            break
        found = _find_dups(pi, _dup_sources(out["items"], by_key), cache, False)
        if not found:
            break
        found_all += found
        for d in found:
            avoid1.add(d["seq1"])
            if dual:
                avoid2.add(d["seq2"])
    else:
        raise biz(ErrorCode.GEN_DUP_TOO_MANY, n=len(found_all) + _taken_qty(out["items"], got, taken))
    out["skip"] = {"first": _ranges(avoid1), "second": _ranges(avoid2)}
    taken_found: list[dict] = []
    if follow:
        out["skip"]["taken2"] = [list(g) for g in taken]
        taken_found = _taken_found(out["items"], got, by_key, taken_pis)
    out["dup"] = _dup_summary(found_all + taken_found, qty)
    out["dup_detail"] = _dup_detail(found_all + taken_found)
    out["qty"] = qty
    out["start_seq"] = min(x["start_seq"] for x in out["items"])
    out["end_seq"] = max(x["end_seq"] for x in out["items"])
    # 生成后的前缀最大号（生成只增不减）
    out["new_last"] = max(got["top"], out["end_seq"])
    # 用到的空闲流水（手动起止号内）、所选空号段与溢出（从最大号之后接着编）的枚数
    out["range_qty"] = got["range_qty"]
    out["gap_qty"] = got["gap_qty"]
    out["overflow_qty"] = got["overflow_qty"]
    # 接在最大号之后的号从哪个流水起
    out["tail_from"] = got["tail_from"]
    # 早先的共用前缀、号段预留字段已取消（同一前缀各 PI 共用一套流水）：保留字段，页面接口不变
    out["shared_pis"] = []
    out["reserve"] = None
    out["reserve_start"] = None
    out["start_sn"] = out["items"][0]["start_sn"]
    out["end_sn"] = out["items"][-1]["end_sn"]
    if dual:
        subs = [x["sub"] for x in out["items"]]
        out["sub"] = {
            "prefix": prefix2,
            "base_last_seq": base2,
            "start_seq": min(x["start_seq"] for x in subs),
            "end_seq": max(x["end_seq"] for x in subs),
            "new_last": max(got2["top"], max(x["end_seq"] for x in subs)),
            "tail_from": got2["tail_from"],
            "start_sn": subs[0]["start_sn"],
            "end_sn": subs[-1]["end_sn"],
            # 第二 SN 的流水（FOLLOW 跟随第一 SN / MAX / RANGE）；独立编号指定起止号时用了多少空闲流水、空号段、溢出
            "mode": seq2["mode"],
            "range_qty": got2["range_qty"],
            "gap_qty": got2["gap_qty"],
            "overflow_qty": got2["overflow_qty"],
        }
    return out


def _one_sn2(pi: str, todo: list[Line], fresh: bool = False) -> None:
    """一次生成里生成 SN2 与不生成 SN2 的物料行（只看还有额度的）不能混，须分开生成（2026-12-30）。
    fresh：确认生成时按最新数据重算，预演后改了设置报预演已失效。"""
    off = sum(1 for x in todo if x.dual and x.sn2_off)
    on = sum(1 for x in todo if x.sn2)
    if off and on:
        if fresh:
            raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
        raise biz(ErrorCode.GEN_SN2_MIX, pi=pi, on=on, off=off)


def _follow(got: dict, base2: int) -> dict:
    """第二 SN 跟随第一 SN：各物料行第二 SN 的十进制流水与第一 SN 相同（号段照抄，第 i 个对第 i 个）。
    base2：第二前缀的最大号（生成后的最大号只增不减）。"""
    lines = {
        k: {"segs": [list(g) for g in v["segs"]], "src": SEQ_FOLLOW, "tail": 0, "gap": 0}
        for k, v in got["lines"].items()
    }
    return {
        "lines": lines,
        "top": max([base2] + [g[1] for v in lines.values() for g in v["segs"]]),
        "range_qty": 0,
        "gap_qty": 0,
        "overflow_qty": 0,
        "tail_from": None,
    }


def _taken2(prefix2: str | None, zone: list[tuple[int, int]], extend: bool = True) -> list[tuple[int, int, str]]:
    """第二 SN 跟随第一 SN 时：第二前缀下 zone（本次排到的流水）里已有第二 SN 的流水，按流水归属 PI 合并成段
    [(起, 止, PI)]（升序）；没有为 []。extend：有的话另带紧接在 zone 最大流水之后的连续已有号（下一轮整段跳过，
    不必一轮一轮往后挪）。在生成事务里时读本事务的快照：拿了第二前缀的前缀锁之后才第一次读库，往这个前缀写第二 SN
    的生成都拿这把锁（SN 导入的第二 SN 前缀为空串，不在前缀下）。"""
    zone = seg.merge(zone)
    if not prefix2 or not zone:
        return []
    lo, hi = zone[0][0], zone[-1][1]
    top = hi
    if extend and db.exists(
        "SELECT EXISTS(SELECT 1 FROM sn_item_sub WHERE seq_prefix = %s AND seq_dec = %s)", prefix2, hi + 1
    ):
        top = int(
            db.scalar(
                "SELECT x.seq_dec FROM sn_item_sub x WHERE x.seq_prefix = %s AND x.seq_dec > %s AND NOT EXISTS "
                "(SELECT 1 FROM sn_item_sub y WHERE y.seq_prefix = x.seq_prefix AND y.seq_dec = x.seq_dec + 1) "
                "ORDER BY x.seq_dec LIMIT 1",
                prefix2,
                hi,
            )
        )
    rows = [
        (int(r["s"]), int(r["e"]), r["pi"])
        for r in db.all(
            "SELECT seq_pi_no pi, MIN(seq_dec) s, MAX(seq_dec) e FROM (SELECT seq_pi_no, seq_dec, "
            "seq_dec - ROW_NUMBER() OVER (PARTITION BY seq_pi_no ORDER BY seq_dec) g FROM sn_item_sub "
            "WHERE seq_prefix = %s AND seq_dec BETWEEN %s AND %s) t GROUP BY seq_pi_no, g ORDER BY s",
            prefix2,
            lo,
            top,
        )
    ]
    if not any(seg.intersect([(a, b)], zone) for a, b, _ in rows):
        return []
    return [r for r in rows if r[1] > hi or seg.intersect([(r[0], r[1])], zone)]


def _taken_pieces(items: list[dict], got: dict, islands: list[tuple[int, int, str]]):
    """各物料行因第二前缀下已有号而跳过的流水：(行, 起, 止, PI)，按行、流水先后。行越过的流水见 _Taker.jumped。"""
    islands = sorted(islands)
    for it in items:
        for a, b in got["lines"][(it["bill_no"], it["seq"])].get("jumped") or []:
            for s0, e0, pi in islands:
                x, y = max(a, s0), min(b, e0)
                if x <= y:
                    yield it, x, y, pi


def _taken_qty(items: list[dict], got: dict, taken: list[tuple[int, int]]) -> int:
    return sum(y - x + 1 for _, x, y, _ in _taken_pieces(items, got, [(a, b, "") for a, b in taken]))


def _sn_at(src: tuple, q: int) -> str:
    """一个流水的完整 SN（src 同 _line_sns：规则, 号段, 自动突破, 米数, 单位, 附件项次；号段不用）。"""
    spec, _, grow, length, unit, attach = src
    w = codec.seq_width(q, spec) if grow else spec.seq_len
    return codec.format_sn(q, codec.widen(spec, w), length, unit, attach)


def _taken_found(
    items: list[dict], got: dict, by_key: dict[tuple[str, int], Line], islands: list[tuple[int, int, str]]
) -> list[dict]:
    """第二 SN 跟随时因第二前缀下已有号而一起跳过的流水，按段列出（与重号同一格式，qty 为这一段的件数；
    重的是第二 SN，hit_origin 为 TAKEN2，hit_pi 为已有号的流水归属 PI）。_src 为第二 SN 的规则（明细逐号展开用，
    不存进计划）。"""
    out = []
    for it, a, b, pi in _taken_pieces(items, got, islands):
        sub = it["sub"]
        spec2 = by_key[(it["bill_no"], it["seq"])].res2.spec()
        src = (spec2, None, sub["seq_grow"], sub["length"], sub.get("unit"), it["attach"])
        out.append(
            {
                "slot": 2,
                "sn": _sn_at(src, a),
                "seq": a,
                "seq_end": b,
                "sn_end": _sn_at(src, b),
                "qty": b - a + 1,
                "seq1": a,
                "seq2": a,
                "bill_no": it["bill_no"],
                "line_seq": it["seq"],
                "hit_pi": pi,
                "hit_origin": DUP_TAKEN2,
                "hit_slot": 2,
                "hit_line": None,
                "_src": src,
            }
        )
    return out


def _dup_detail(found: list[dict]) -> list[list]:
    """重号明细（导出用，最多 DUP_DETAIL_MAX 条）：成段的（第二前缀下已有号，见 _taken_found）逐号展开。"""
    rows: list[list] = []
    for d in found:
        if "_src" not in d:
            rows.append(_dup_row(d))
        else:
            last = min(d["seq_end"], d["seq"] + DUP_DETAIL_MAX - len(rows) - 1)
            rows += [_dup_row({**d, "seq": q, "sn": _sn_at(d["_src"], q)}) for q in range(d["seq"], last + 1)]
        if len(rows) >= DUP_DETAIL_MAX:
            return rows[:DUP_DETAIL_MAX]
    return rows


def _items_of(todo: list[Line], got: dict, got2: dict | None, follow: bool = False) -> list[dict]:
    """按切好的号段（_assign）组成计划的物料行（双 SN 时 got2 为第二 SN 的号段，同一物料行内第 i 个对第 i 个）。
    follow：第二 SN 跟随第一 SN（got2 见 _follow）；第二 SN 规则装不下第一 SN 的流水时报 GEN_RULE2_FOLLOW_EXHAUSTED。"""
    dual = got2 is not None
    items: list[dict] = []
    # 同一规则的版本只查一次库（见 rules.version_no）
    versions: dict[int, list[dict]] = {}
    for x in todo:
        n = x.quota
        spec = x.res.spec()
        a_ = got["lines"][(x.bill_no, x.seq)]
        res = x.res
        segs, seg_list, length, unit = _seg_parts(spec, a_["segs"], res.seq_grow, x)
        grow = res.seq_grow
        lo, hi = _ends(seg_list)
        sub = None
        if dual:
            spec2 = x.res2.spec()
            raw2 = got2["lines"][(x.bill_no, x.seq)]["segs"]
            if follow:
                mx2 = codec.max_seq_grow(spec2) if x.res2.seq_grow else codec.max_seq(spec2)
                end2 = max(b for _, b in raw2)
                if end2 > mx2:
                    raise biz(ErrorCode.GEN_RULE2_FOLLOW_EXHAUSTED, max=mx2, end=end2)
            segs2, list2, length2, unit2 = _seg_parts(spec2, raw2, x.res2.seq_grow, x)
            lo2, hi2 = _ends(list2)
            sub = {
                "prefix": spec2.prefix,
                "base": spec2.base,
                "seq_len": spec2.seq_len,
                "seq_grow": x.res2.seq_grow,
                "length": length2,
                "unit": unit2,
                "segs": segs2,
                "seg_list": list2,
                "start_seq": lo2["start_seq"],
                "end_seq": hi2["end_seq"],
                "start_sn": lo2["start_sn"],
                "end_sn": hi2["end_sn"],
                "start_seq_text": lo2["start_seq_text"],
                "end_seq_text": hi2["end_seq_text"],
                **_rule_fields(x.res2, spec2, versions),
            }
        items.append(
            {
                "bill_no": x.bill_no,
                "seq": x.seq,
                "material_code": x.material_code,
                "customer_code": x.customer_code,
                "org_code": x.org_code,
                "length": length,
                "unit": unit,
                "attach": x.attach,
                # 确认生成弹窗展示用（不参与预演 / 生成比对）：前缀、进制、流水位数、起止流水号
                "prefix": spec.prefix,
                "base": spec.base,
                "seq_len": spec.seq_len,
                # 流水上限自动突破（开启时号段按位数切开，seg_list 各段另带 seq_len）
                "seq_grow": grow,
                "start_seq_text": lo["start_seq_text"],
                "end_seq_text": hi["end_seq_text"],
                "line_qty": x.qty,
                "own_before": x.own,
                "qty": n,
                # 号的来源：RANGE 手动起止号 / TAIL 接在前缀最大号之后；
                # tail_qty 接在最大号之后的枚数，gap_qty 用所选空号段的枚数（手动起止号）
                "seq_src": a_["src"],
                "tail_qty": a_["tail"],
                "gap_qty": a_.get("gap", 0),
                # 号段：一段或几段不连续的号（用空号段时），按使用先后排（不排序：双 SN 第 i 个对第 i 个）；
                # start_seq / end_seq 为本行最小、最大的流水，start_sn / end_sn 为对应的 SN
                "segs": segs,
                "seg_list": seg_list,
                "start_seq": lo["start_seq"],
                "end_seq": hi["end_seq"],
                "start_sn": lo["start_sn"],
                "end_sn": hi["end_sn"],
                **_rule_fields(res, spec, versions),
                # 双 SN：第二 SN 的号段与规则（单 SN 为 None）
                "sub": sub,
            }
        )
    return items


def _ends(seg_list: list[dict]) -> tuple[dict, dict]:
    """物料行号段里起号最小、止号最大的两段（号段按使用先后排，不一定从小到大，见 _assign 的 RANGE）。"""
    return min(seg_list, key=lambda g: g["start_seq"]), max(seg_list, key=lambda g: g["end_seq"])


def _rule_fields(res: rules.Resolved, spec: codec.Spec, versions: dict[int, list[dict]]) -> dict:
    """计划里的规则（生成时重新解析比对，见 _resolved_of）。versions 见 rules.version_no 的 memo。"""
    name = "自定义" if res.rule is None else f"{res.rule['rule_code']} v{rules.version_no(res, versions)}"
    return {
        "rule_key": res.key(),
        "rule_plan": res.plan,
        # 规则前缀（带识别码的为前缀层文本）：生成时按它另拿前缀锁，同一前缀按第一、第二 SN 的生成排队（前缀用途）
        "role_key": rules.role_key(res),
        "rule_id": None if res.rule is None else res.rule["id"],
        "version_id": res.version["id"],
        "custom": res.custom,
        "rule_label": f"{name}（{rules.format_text(spec)}）",
    }


def _seg_parts(
    spec: codec.Spec, raw: list, grow: bool, x: Line
) -> tuple[list[list[int]], list[dict], str | None, str | None]:
    """物料行切到的号段 → (号段, 各段起止号, 米数, 单位)。上限自动突破：用完规则位数后接着加位（最多 12 位），
    号段按位数切开，每段一个位数（生成时挂对应位数的版本）。"""
    if not codec.attach_fits(x.attach, spec):
        # 兜底（生成条件已拦 ATTACH_NOT_NUMERIC）：附件项次不是数字时不能写进带附件项次的规则
        raise biz(ErrorCode.GEN_NOT_GENERATABLE, detail=f"{x.bill_no}/{x.seq} ATTACH_NOT_NUMERIC")
    segs = [list(g) for g in raw]
    # 号段按使用先后排（手动起止号时先范围、再所选空号段，后一段可能更小），最大号取全部号段的
    end = max(b for _, b in segs)
    mx = codec.max_seq_grow(spec) if grow else codec.max_seq(spec)
    if end > mx:
        raise biz(ErrorCode.GEN_RULE_EXHAUSTED, max=mx, end=end)
    if grow:
        parts = [(a, b, w) for s0, e0 in segs for a, b, w in codec.split_by_width(s0, e0, spec)]
        segs = [[a, b] for a, b, _ in parts]
    else:
        parts = [(a, b, spec.seq_len) for a, b in segs]
    length = x.length if spec.with_length else None
    unit = x.unit if spec.with_unit else None
    seg_list = []
    for a, b, w in parts:
        ws = codec.widen(spec, w)
        g = {
            "start_seq": a,
            "end_seq": b,
            "qty": b - a + 1,
            "start_sn": codec.format_sn(a, ws, length, unit, x.attach),
            "end_sn": codec.format_sn(b, ws, length, unit, x.attach),
            "start_seq_text": codec.encode_seq(a, ws),
            "end_seq_text": codec.encode_seq(b, ws),
        }
        if grow:
            # 这一段的流水位数（确认生成弹窗按段显示）
            g["seq_len"] = w
        # 突破后位数变多，SN 也变长：每段的止号都不能超过 SN 长度上限
        if len(g["end_sn"]) > codec.SN_MAX:
            raise biz(ErrorCode.RULE_SN_TOO_LONG)
        seg_list.append(g)
    return segs, seg_list, length, unit


def preview(
    cu: CurrentUser,
    pi_in: str | None,
    scope: str | None,
    bills: list[str] | None,
    lines: list[dict] | None,
    seq_mode: str | None = None,
    seq_start: int | None = None,
    seq_end: int | None = None,
    seq_gaps: list[list[int]] | None = None,
    seq2_mode: str | None = None,
    seq2_start: int | None = None,
    seq2_end: int | None = None,
    seq2_gaps: list[list[int]] | None = None,
) -> dict:
    """预演：范围内每个还有额度的物料行整行生成。可生成时返回令牌与号段；不能生成时 generatable = false 并逐行列出原因
    （可缩小范围后再预演）。流水来源 seq_mode：MAX 从最大号 + 1 起（默认）/ RANGE 用起止流水号内的空闲流水，
    不够时从最大号之后接着编。返回里另带本 PI 的空号段（gaps）。
    双 SN 第二 SN 的流水 seq2_mode（2026-12-28）：FOLLOW 跟随第一 SN（默认）/ MAX、RANGE 独立编号（见 seq2_choice）。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    sc = util.trim(scope) or SCOPE_BILLS
    seq = seq_choice(seq_mode, seq_start, seq_end, seq_gaps)
    seq2 = seq2_choice(seq2_mode, seq2_start, seq2_end, seq2_gaps)
    keys = _scope_keys(pi, sc, bills, lines)
    cu.check_write(*orders.bill_orgs(k[0] for k in keys))
    plan = _plan(pi, sc, keys, seq, seq2=seq2)
    gap = gaps_of(pi)
    if plan["issues"]:
        plan.pop("dup_detail", None)
        return {**plan, "generatable": False, "limits": limits(), "gaps": gap}
    now = util.now()
    token = util.token_hex()
    expires = now + timedelta(minutes=settings.preview_ttl_minutes)
    stored = {**plan, "keys": [list(k) for k in keys]}
    db.exec(
        "INSERT INTO sn_gen_preview(token, pi_no, qty, base_last_seq, plan_json, created_by, created_at, expires_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        token,
        pi,
        plan["qty"],
        plan["base_last_seq"],
        json.dumps(stored, ensure_ascii=False, separators=(",", ":")),
        cu.emp_no,
        now,
        expires,
    )
    plan.pop("dup_detail", None)
    return {
        **plan,
        "generatable": True,
        "token": token,
        "expires_at": util.fmt(expires),
        "limits": limits(),
        "gaps": gap,
    }


#: 预演与生成时须相同的字段（号段可以顺延，见 _same_plan）
_KEY_FIELDS = (
    "bill_no",
    "seq",
    "qty",
    "rule_key",
    "rule_plan",
    "line_qty",
    "own_before",
)


def _fixed_segs(plan: dict, x: dict, second: bool = False) -> list[tuple[int, int]]:
    """手动起止号（RANGE）时该行落在起止号内、所选空号段里的号（不能顺延）；MAX 时为空。
    second：第二 SN 独立编号时按第二 SN 的流水来源与号段（跟随第一 SN 时与第一 SN 相同，不另比）。"""
    sq = plan.get("seq2" if second else "seq") or {}
    if sq.get("mode") != SEQ_RANGE:
        return []
    zone = [(sq["start"], sq["end"])] + [tuple(g) for g in sq.get("gaps") or []]
    segs = (x.get("sub") or {}).get("segs") if second else x["segs"]
    return seg.intersect([tuple(g) for g in segs or []], zone)


def stored_seq2(plan: dict) -> dict | None:
    """计划里第二 SN 的流水（seq2）。上线前存的双 SN 预演没有这一项：当时第二 SN 只从最大号之后接着编，按 MAX。"""
    if "seq2" in plan:
        return plan["seq2"]
    return {"mode": SEQ_MAX} if plan.get("dual") else None


def _same_plan(a: dict, b: dict) -> bool:
    """预演 a 与按最新数据算的 b 是否同一计划：物料行（顺序）、数量、规则、登记的起始号相同；手动起止号内、
    所选空号段里的号相同。
    只是接在最大号之后的号变了（同前缀别的 PI 先生成，最大号变大）不算变：生成时自动顺延（_generate_in_tx）。"""
    if len(a["items"]) != len(b["items"]):
        return False
    # 登记的起始号变了（预演后改选了规则、或同一登记的别的单据先生成把它清掉了）：号的起点不同，须重新预演；
    # 别的 PI 先生成只是最大号变大，起始号不变，照常自动顺延（上线前存的预演没有这一项，不比）
    if "seq_starts" in a and a["seq_starts"] != b.get("seq_starts"):
        return False
    for x, y in zip(a["items"], b["items"], strict=True):
        if (
            any(x.get(k) != y.get(k) for k in _KEY_FIELDS)
            or _fixed_segs(a, x) != _fixed_segs(b, y)
            or _role_key_changed(x, y)
        ):
            return False
        # 双 SN：第二 SN 的规则相同；独立编号指定起止号时落在起止号内、所选空号段里的第二 SN 相同（其余号段可以顺延）
        p, q = x.get("sub"), y.get("sub")
        if (p is None) != (q is None) or (
            p is not None
            and (
                any(p.get(k) != q.get(k) for k in ("rule_key", "rule_plan", "prefix"))
                or _role_key_changed(p, q)
                or _fixed_segs(a, x, True) != _fixed_segs(b, y, True)
            )
        ):
            return False
    return True


def _raise_role_issue(pi: str, issues: list[dict]) -> None:
    """生成条件里有前缀正被另一用途使用（RULE_ROLE / RULE2_ROLE）的物料行时，按它报具体原因（rules.check_role：
    带有号的 PI），须重新选规则；号已删光（不再拦）时不报，由调用方按预演已失效处理。"""
    for i in issues:
        codes = i.get("issues") or []
        if i.get("bill_no") is None or ("RULE_ROLE" not in codes and "RULE2_ROLE" not in codes):
            continue
        ln = _load_lines(pi, [(i["bill_no"], i["seq"])])
        if not ln:
            continue
        if "RULE_ROLE" in codes and ln[0].res is not None:
            rules.check_role(rules.role_key(ln[0].res))
        if "RULE2_ROLE" in codes and ln[0].res2 is not None:
            with rules.second():
                rules.check_role(rules.role_key(ln[0].res2))


def _role_key_changed(x: dict, y: dict) -> bool:
    """规则前缀（前缀用途按它判断、生成时按它拿锁）变了；上线前存的预演没有这一项，不比。"""
    return x.get("role_key") is not None and x.get("role_key") != y.get("role_key")


def _role_keys(plan: dict) -> set[str]:
    """计划里各规则的规则前缀（带识别码的为前缀层文本），第一、第二 SN 都算。"""
    out = set()
    for x in plan["items"]:
        for r in (x, x.get("sub") or {}):
            if r.get("role_key"):
                out.add(r["role_key"])
    return out


def _shifted(a: dict, b: dict) -> bool:
    return any(
        x["segs"] != y["segs"] or (x.get("sub") or {}).get("segs") != (y.get("sub") or {}).get("segs")
        for x, y in zip(a["items"], b["items"], strict=True)
    )


# ================================================================== 生成


def generate(cu: CurrentUser, token: str | None, skip_dups: bool = False) -> dict:
    """凭预演令牌生成。占用 PI 操作锁（后台任务结束时释放）。
    预演有重号（dup.qty > 0）时须带 skip_dups（用户在确认框选「跳过这些号继续生成」），
    否则报 GEN_DUP_CONFIRM_REQUIRED。"""
    p = None if util.blank(token) else db.one("SELECT * FROM sn_gen_preview WHERE token = %s", util.trim(token))
    # 同前缀别的 PI 在预演后先生成（前缀最大号变大）：物料行、数量、规则不变时自动顺延到新的最大号之后，
    # 结果里给出实际号段（shifted）；手动起止号内的号被占用、项次拦截等变了时报预演已失效
    if p is None or p["created_by"] != cu.emp_no:
        raise biz(ErrorCode.GEN_PREVIEW_REQUIRED)
    if db.exists("SELECT EXISTS(SELECT 1 FROM sn_gen_job WHERE preview_token = %s)", p["token"]):
        raise biz(ErrorCode.GEN_PREVIEW_USED)
    if util.now() > p["expires_at"]:
        raise biz(ErrorCode.GEN_PREVIEW_EXPIRED)
    pi = p["pi_no"]
    held = locks.pi_lock(pi)
    try:
        stored = json.loads(p["plan_json"])
        keys = [tuple(k) for k in stored["keys"]]
        cu.check_write(*orders.bill_orgs(k[0] for k in keys))
        n_dup = int((stored.get("dup") or {}).get("qty") or 0)
        if n_dup and not skip_dups:
            raise biz(ErrorCode.GEN_DUP_CONFIRM_REQUIRED, n=n_dup)
        # 预演时确认跳过的流水照样跳过；新出现的重号在生成事务里排队后再查（_generate_in_tx）
        fresh = _plan(
            pi,
            stored["scope"],
            keys,
            stored.get("seq"),
            stored.get("skip"),
            search=False,
            seq2=stored_seq2(stored),
            fresh=True,
        )
        # 确认生成时再查一次前缀能否用：自定义前缀在预演后被别的规则占用（尚未归属的版本，或别的 PI 按别的进制 /
        # 位数用了）时报前缀冲突 / 格式锁定（页面弹窗提示）
        for i in fresh["issues"]:
            if i.get("prefix") or i.get("inc"):
                ln = _load_lines(pi, [(i["bill_no"], i["seq"])])
                rules.check_line_prefix(
                    ln[0].res if ln else None, i.get("prefix"), pi, ln[0].reg_prefix if ln else None
                )
            if i.get("prefix2") or i.get("inc2"):
                ln = _load_lines(pi, [(i["bill_no"], i["seq"])])
                with rules.second():
                    rules.check_line_prefix(
                        ln[0].res2 if ln else None, i.get("prefix2"), pi, ln[0].reg_prefix2 if ln else None
                    )
        # 前缀正被另一用途使用（预演后别的 PI 先按另一用途生成了）：报具体原因（带有号的 PI），须重新选规则
        _raise_role_issue(pi, fresh["issues"])
        if fresh["issues"] or not _same_plan(stored, fresh):
            raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
        batch = util.next_id("G") + util.token_hex()[:4]
        try:
            job_id = db.insert(
                "INSERT INTO sn_gen_job(gen_batch, pi_no, scope, qty, start_seq_dec, end_seq_dec, start_sn, end_sn, "
                "status, done_qty, running_pi, preview_token, plan_json, created_by, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s)",
                batch,
                pi,
                stored["scope"],
                fresh["qty"],
                fresh["start_seq"],
                fresh["end_seq"],
                fresh["start_sn"],
                fresh["end_sn"],
                RUNNING,
                pi,
                p["token"],
                json.dumps(
                    {
                        **fresh,
                        "keys": stored["keys"],
                        "shifted": _shifted(stored, fresh),
                        # 重号汇总沿用预演的（生成详情显示跳过了哪些号；明细只留在预演里，导出用）
                        "dup": stored.get("dup"),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                cu.emp_no,
                util.now(),
            )
        except pymysql.err.IntegrityError as e:
            if not is_duplicate(e):
                raise
            if "ux_job_preview" in str(e):
                raise biz(ErrorCode.GEN_PREVIEW_USED) from None
            raise biz(ErrorCode.GEN_BUSY, pi=pi) from None
    except BaseException:
        held.release()
        raise
    if fresh["qty"] <= settings.gen_sync_threshold:
        try:
            _run(cu, job_id, True)
        finally:
            held.release()
    else:

        def background() -> None:
            try:
                _run(cu, job_id, False)
            finally:
                held.release()

        executor.submit(background)
    return job_json(db.one("SELECT * FROM sn_gen_job WHERE id = %s", job_id))


def _run(cu: CurrentUser, job_id: int, rethrow: bool) -> None:
    j = db.one("SELECT * FROM sn_gen_job WHERE id = %s", job_id)
    plan = json.loads(j["plan_json"])
    slots = _gen_slots()
    got = False
    try:
        # 当场生成最多等 SLOT_WAIT_SECONDS；后台任务排队等到名额为止（期间可取消）
        got = slots.acquire(timeout=SLOT_WAIT_SECONDS if rethrow else None)
        if not got:
            raise biz(ErrorCode.CONFLICT_RETRY)
        db.exec("UPDATE sn_gen_job SET started_at = %s WHERE id = %s", util.now(), job_id)
        attempt = 0

        def once() -> None:
            nonlocal attempt
            attempt += 1
            if attempt > 1:
                log.warning("gen_deadlock_retry", job=job_id, pi=j["pi_no"], attempt=attempt)
            with db.tx():
                _generate_in_tx(cu, j, plan)
                # 实际生成的号段（自动顺延时与预演不同）随状态一起写
                n = db.exec(
                    "UPDATE sn_gen_job SET status = %s, done_qty = qty, start_seq_dec = %s, end_seq_dec = %s, "
                    "start_sn = %s, end_sn = %s, current_sn = %s, plan_json = %s, running_pi = NULL, finished_at = %s "
                    "WHERE id = %s AND status = %s AND cancel_at IS NULL",
                    SUCCESS,
                    plan["start_seq"],
                    plan["end_seq"],
                    plan["start_sn"],
                    plan["end_sn"],
                    plan["end_sn"],
                    json.dumps(plan, ensure_ascii=False, separators=(",", ":")),
                    util.now(),
                    job_id,
                    RUNNING,
                )
                if n != 1:
                    if _cancel_requested(job_id):
                        raise biz(ErrorCode.GEN_CANCELED)
                    raise biz(ErrorCode.CONFLICT_RETRY)

        # 死锁时整笔已回滚（号、计数、规则版本、留痕都没写进去），PI 操作锁仍在手里，按原计划整笔重做
        retry_deadlock(once)
        log.info("gen_done", job=job_id, pi=j["pi_no"], qty=j["qty"], attempts=attempt)
    except Exception as e:  # noqa: BLE001
        code = e.code if isinstance(e, BizError) else "INTERNAL"
        canceled = code == ErrorCode.GEN_CANCELED.name
        msg = util.cut(str(e) or type(e).__name__, 1000)
        try:
            db.exec(
                "UPDATE sn_gen_job SET status = %s, done_qty = 0, error_code = %s, error_msg = %s, running_pi = NULL, "
                "finished_at = %s WHERE id = %s AND status = %s",
                CANCELED if canceled else FAILED,
                code,
                msg,
                util.now(),
                job_id,
                RUNNING,
            )
        except Exception:  # noqa: BLE001
            log.exception("gen_job_status_update_failed", job=job_id)
        # 取消、后台失败：涉及的单据各留一条失败痕迹（同步执行的失败由全局异常处理记）
        if canceled or not rethrow:
            for no, items in _by_bill(plan["items"]).items():
                audit.record_isolated(
                    cu,
                    audit.entry(audit.SN_GENERATE)
                    .fail(msg)
                    .pi(j["pi_no"])
                    .bill(no)
                    .factory(items[0]["org_code"])
                    .count(sum(x["qty"] for x in items))
                    .range(items[0]["start_sn"], items[-1]["end_sn"])
                    .batch(j["gen_batch"])
                    .info(f"job={job_id}"),
                )
        if not isinstance(e, BizError):
            log.error("gen_failed", job=job_id, pi=j["pi_no"], deadlock=is_deadlock(e), exc_info=e)
        if rethrow:
            raise
    finally:
        if got:
            slots.release()


def _by_bill(items: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for x in items:
        out.setdefault(x["bill_no"], []).append(x)
    return out


def _lock_row(table: str, where: str, args: tuple, insert_sql: str, insert_args: tuple) -> dict:
    """计数行加锁（没有先建）。先不加锁地看行在不在，在就按主键加行锁，不在才插入：
    「INSERT … ON DUPLICATE KEY UPDATE」碰上已有的行、或对不存在的行 FOR UPDATE，都会在主键上加间隙锁，
    几张 PI 同时生成时相邻单据 / PI 的计数行互相卡住，成为死锁。这些行只在 PI 操作锁内变动。"""
    if not db.exists(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE {where})", *args):
        db.exec(insert_sql, *insert_args)
    return db.one(f"SELECT * FROM {table} WHERE {where} FOR UPDATE", *args)


def _generate_in_tx(cu: CurrentUser, j: dict, plan: dict) -> None:
    """生成事务。plan 为任务里存的计划，按最新数据重算后就地换成实际生成的计划（自动顺延时号段变了）。"""
    now = util.now()
    pi = j["pi_no"]
    prefix = plan.get("prefix") or plan["items"][0]["prefix"]
    # 双 SN：第二 SN 的前缀（与第一前缀一起拿锁、一起计数）
    prefix2 = (plan.get("sub") or {}).get("prefix")
    # 先拿前缀锁（锁到事务结束）：同一前缀各 PI 的生成串行，后到的等前一笔提交后按最新的前缀最大号重算；
    # 不同前缀互不影响。拿锁之后才第一次读库，本事务看到的是前一笔已提交的数据。
    # 规则前缀（带识别码的为前缀层文本，与号段前缀不同）也拿：同一前缀按第一、第二 SN 两种用途的生成排队，
    # 后到的在规则落库时看到先生成的号，报前缀正被另一用途使用（rules.check_role，谁先生成谁先用）
    locks.hold_prefixes({prefix} | ({prefix2} if prefix2 else set()) | _role_keys(plan))
    for p in [prefix] + ([prefix2] if prefix2 else []):
        _lock_row(
            "sn_prefix_counter",
            "prefix = %s",
            (p,),
            "INSERT IGNORE INTO sn_prefix_counter(prefix, last_seq_dec, seq_grow, created_by, created_at, updated_at) "
            "VALUES (%s, 0, 1, %s, %s, %s)",
            (p, cu.emp_no, now, now),
        )
    fresh = _plan(
        pi,
        plan["scope"],
        [tuple(k) for k in plan["keys"]],
        plan.get("seq"),
        plan.get("skip"),
        search=False,
        seq2=stored_seq2(plan),
        fresh=True,
    )
    _raise_role_issue(pi, fresh["issues"])
    if (
        fresh["issues"]
        or fresh["prefix"] != prefix
        or (fresh.get("sub") or {}).get("prefix") != prefix2
        or not _same_plan(plan, fresh)
    ):
        raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    shifted = bool(plan.get("shifted")) or _shifted(plan, fresh)
    keys = plan["keys"]
    dup = plan.get("dup")
    fresh.pop("dup_detail", None)
    plan.clear()
    plan.update({**fresh, "keys": keys, "shifted": shifted, "dup": dup})
    # 任务行的号段、计划在事务结束时随状态一起写（_run）：事务中途不锁任务行，进度、取消另用短连接写它
    _lock_row(
        "sn_pi_counter",
        "pi_no = %s",
        (pi,),
        "INSERT IGNORE INTO sn_pi_counter(pi_no, last_seq_dec, generated_qty, updated_at) VALUES (%s,0,0,%s)",
        (pi, now),
    )
    if db.scalar("SELECT status FROM sn_gen_job WHERE id = %s", j["id"]) != RUNNING:
        raise biz(ErrorCode.CONFLICT_RETRY)
    if _cancel_requested(j["id"]):
        raise biz(ErrorCode.GEN_CANCELED)
    # 事务内按最新快照和计数表重新校验额度（锁计数行）；预演后物料行失效（改了失效条件或状态刷新）也算计划已变
    vrule = line_void.current()
    for x in plan["items"]:
        lc = _lock_row(
            "sn_line_count",
            "bill_no = %s AND seq = %s",
            (x["bill_no"], x["seq"]),
            "INSERT IGNORE INTO sn_line_count(bill_no, seq, material_code, own_generated, gen_count, alloc_count, "
            "updated_at) VALUES (%s,%s,%s,0,0,0,%s)",
            (x["bill_no"], x["seq"], x["material_code"], now),
        )
        line = db.one(
            "SELECT qty, material_code, biz_status, pick_status FROM sn_prd_mo WHERE bill_no = %s AND seq = %s",
            x["bill_no"],
            x["seq"],
        )
        imp = import_own([x["bill_no"]]).get((x["bill_no"], x["seq"]), 0)
        if line is None or vrule.is_void(line) or orders.sn_qty(line) - int(lc["own_generated"]) - imp < x["qty"]:
            raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    # 规则版本落库并归属本 PI；同一次生成里规则相同的物料行共用同一版
    versions: dict[str, dict] = {}
    for x in plan["items"]:
        if x["rule_key"] in versions:
            continue
        same = [(y["bill_no"], y["seq"]) for y in plan["items"] if y["rule_key"] == x["rule_key"]]
        res = _resolved_of(pi, x)
        versions[x["rule_key"]] = rules.realize(cu, pi, res, same)
    # 双 SN：第二 SN 的规则版本同样落库并归属本 PI（第二 SN 上下文：登记在 sn_pi_rule2，前缀用途为第二 SN）
    versions2: dict[str, dict] = {}
    if prefix2:
        with rules.second():
            for x in plan["items"]:
                sub = x["sub"]
                if sub["rule_key"] in versions2:
                    continue
                same = [(y["bill_no"], y["seq"]) for y in plan["items"] if y["sub"]["rule_key"] == sub["rule_key"]]
                versions2[sub["rule_key"]] = rules.realize(cu, pi, _resolved_of(pi, sub), same)
            # 第二 SN 跟随第一 SN 时没用第二 SN 的起始号（独立编号时才用）：留着
            if (plan.get("seq2") or {}).get("mode") != SEQ_FOLLOW:
                _clear_seq_start(pi, plan["items"])
    # 登记的起始号只管这一次生成：生成后清掉（之后流水接续）——所选单据的单据规则，没有单据规则的单据用的 PI 默认规则
    _clear_seq_start(pi, plan["items"])
    # 重号（2026-12-15）：前缀入场排队之后（互为开头的前缀串行，先生成的先用）按最新已提交的数据再查一遍；
    # 预演之后才出现的重号报预演已失效（重新预演即列出），预演时确认跳过的号照样跳过（已不在计划的号段里）
    _recheck_dups(pi, plan, versions, versions2, prefix, prefix2)
    for no in sorted({x["bill_no"] for x in plan["items"]}):
        changes.ensure_ledger(no)
        # 写号之前先给台账加共享锁：订单变更正在改这张单的暂停时等它提交，之后改暂停的等这次生成提交，
        # 写完号按台账重算暂停标记时读到的就是当前值
        changes.lock_ledger_suspend(no)
    done = 0
    # 上限自动突破：超出规则位数的号挂到对应位数的突破版本上（同一次生成里同一版本、同一位数共用）
    grown: dict[tuple[int, int], dict] = {}

    def version_for(base: dict, seq: int) -> dict:
        w = codec.seq_width(seq, rules.spec_of(base))
        if w == base["seq_len"]:
            return base
        k = (base["id"], w)
        if k not in grown:
            grown[k] = rules.grow_version(cu, pi, base, w)
        return grown[k]

    for x in plan["items"]:
        base_v = versions[x["rule_key"]]
        sub = x.get("sub")
        # 双 SN：本行的第二 SN 流水依次对上第一 SN（第 i 个对第 i 个）
        seq2 = None if sub is None else _seq_iter(sub["segs"])
        for s, e in _chunks(item_segs(x)):
            # 号段已按位数切开（见 _plan），一块内位数相同
            v = version_for(base_v, s)
            spec = rules.spec_of(v)
            sns = [codec.format_sn(q, spec, x["length"], x.get("unit"), x["attach"]) for q in range(s, e + 1)]
            rows = [
                (
                    sn,
                    pi,
                    x["customer_code"],
                    x["bill_no"],
                    x["seq"],
                    x["material_code"],
                    x["org_code"],
                    x["bill_no"],
                    x["seq"],
                    pi,
                    s + i,
                    x["length"],
                    x["attach"],
                    v["id"],
                    spec.prefix,
                    j["gen_batch"],
                    now,
                    now,
                )
                for i, sn in enumerate(sns)
            ]
            try:
                db.exec_many(_INSERT_ITEM, rows)
            except pymysql.err.IntegrityError as ex:
                if not is_duplicate(ex):
                    raise
                # 撞上导入的号时优先报它
                hit = db.one(
                    f"SELECT sn, pi_no, origin FROM sn_item WHERE sn IN ({marks(len(sns))}) "
                    "ORDER BY origin = 'IMPORT' DESC LIMIT 1",
                    *sns,
                )
                if hit is None:
                    raise biz(ErrorCode.CONFLICT_RETRY) from None
                if hit["origin"] == util.ORIGIN_IMPORT:
                    raise biz(ErrorCode.GEN_IMPORTED_SN, sn=hit["sn"], pi=hit["pi_no"]) from None
                raise biz(ErrorCode.GEN_DUPLICATE_SN, sn=hit["sn"], pi=hit["pi_no"]) from None
            # 全公司 SN 唯一登记（兜底：与第二 SN 相同时也由数据库拦下，见 registry）
            _register_sns(sns, registry.FIRST)
            continue_deleted_rev(sns)
            if seq2 is not None:
                _write_sub(
                    pi,
                    j["gen_batch"],
                    now,
                    sub,
                    versions2[sub["rule_key"]],
                    spec.prefix,
                    s,
                    e,
                    seq2,
                    version_for,
                    x["attach"],
                )
            bill_stats.touch(pi, x["bill_no"])
            done += len(sns)
            if _progress(j["id"], done, sns[-1]):
                raise biz(ErrorCode.GEN_CANCELED)
        db.exec(
            "UPDATE sn_line_count SET material_code = %s, own_generated = own_generated + %s, "
            "gen_count = gen_count + %s, updated_at = %s WHERE bill_no = %s AND seq = %s",
            x["material_code"],
            x["qty"],
            x["qty"],
            now,
            x["bill_no"],
            x["seq"],
        )
    # 生成时前缀最大号只增不减（退回只在删号时）：用空号段生成时可能不变；PI 统计记本 PI 自己生成的最大号与枚数
    db.exec(
        "UPDATE sn_prefix_counter SET last_seq_dec = GREATEST(last_seq_dec, %s), updated_at = %s WHERE prefix = %s",
        plan["new_last"],
        now,
        prefix,
    )
    if prefix2:
        db.exec(
            "UPDATE sn_prefix_counter SET last_seq_dec = GREATEST(last_seq_dec, %s), updated_at = %s WHERE prefix = %s",
            plan["sub"]["new_last"],
            now,
            prefix2,
        )
    db.exec(
        "UPDATE sn_pi_counter SET last_seq_dec = GREATEST(last_seq_dec, %s), generated_qty = generated_qty + %s, "
        "updated_at = %s WHERE pi_no = %s",
        plan["end_seq"],
        plan["qty"],
        now,
        pi,
    )
    changes.refresh_items({x["bill_no"] for x in plan["items"]}, quick=True)
    for no, items in _by_bill(plan["items"]).items():
        audit.record(
            cu,
            audit.entry(audit.SN_GENERATE)
            .factory(items[0]["org_code"])
            .pi(pi)
            .customer(items[0]["customer_code"])
            .bill(no)
            .range(items[0]["start_sn"], items[-1]["end_sn"])
            .count(sum(x["qty"] for x in items))
            .status(None, util.PENDING_ALLOC)
            .batch(j["gen_batch"])
            .info(
                f"job={j['id']} lines="
                + ",".join(f"{x['seq']}:{x['qty']}@{_segs_text(x)}[{versions[x['rule_key']]['id']}]" for x in items)
                + (
                    ""
                    if not prefix2
                    else f" sn2({(plan.get('seq2') or {}).get('mode') or SEQ_MAX})="
                    + ",".join(
                        f"{x['seq']}@{_segs_text(x['sub'])}[{versions2[x['sub']['rule_key']]['id']}]" for x in items
                    )
                )
                + _dup_audit_text(plan.get("dup"), no)
            ),
        )


def _dup_audit_text(dup: dict | None, bill_no: str) -> str:
    """操作痕迹里这张单据跳过的重号（用户在确认框确认跳过的）：号段与和谁重号；没有为空串。"""
    segs = [g for g in (dup or {}).get("segments") or [] if g["bill_no"] == bill_no]
    if not segs:
        return ""
    text = ",".join(
        f"{g['start_sn']}~{g['end_sn']}({g['qty']},{'SN2 ' if g['slot'] == 2 else ''}{g['hit_origin']}:{g['hit_pi']})"
        for g in segs[:20]
    )
    more = "" if len(segs) <= 20 and not (dup or {}).get("truncated") else " …"
    return f" dup_skipped={sum(g['qty'] for g in segs)} [{text}{more}]"


#: 重号明细导出的列
DUP_EXPORT_HEADERS = [
    "SN",
    "流水（十进制）",
    "SN1 / SN2",
    "单据编号",
    "行号",
    "和谁重号（PI）",
    "来源",
    "对方是 SN1 / SN2",
    "本批内部：前面的号所在单据/行号",
]
_DUP_ORIGIN_TEXT = {
    util.ORIGIN_GEN: "生成",
    util.ORIGIN_IMPORT: "导入",
    DUP_BATCH: "本批内部",
    DUP_TAKEN2: "SN2 前缀下该流水已有号（SN2 跟随 SN1，一起跳过）",
}


def dup_export(cu: CurrentUser, token: str | None) -> Iterator[bytes]:
    """导出预演的重号明细（xlsx）：只对发起人有效；最多 DUP_DETAIL_MAX 条（超过时只导出前面的）。"""
    p = None if util.blank(token) else db.one("SELECT * FROM sn_gen_preview WHERE token = %s", util.trim(token))
    if p is None or p["created_by"] != cu.emp_no:
        raise biz(ErrorCode.GEN_PREVIEW_REQUIRED)
    plan = json.loads(p["plan_json"])
    slot = {1: "SN1", 2: "SN2"}
    rows = (
        [sn, seq, slot.get(sl, sl), bill, line, hpi, _DUP_ORIGIN_TEXT.get(ho, ho), slot.get(hs, hs), hl or ""]
        for sn, seq, sl, bill, line, hpi, ho, hs, hl in plan.get("dup_detail") or []
    )
    return files.xlsx_bytes("重号明细", DUP_EXPORT_HEADERS, rows)


def _recheck_dups(
    pi: str, plan: dict, versions: dict[str, dict], versions2: dict[str, dict], prefix: str, prefix2: str | None
) -> None:
    """生成事务内、写号之前：要查重时（_dup_needed_specs）先按前缀入场排队，再按最新已提交的数据逐号查重；
    有重号报 GEN_PREVIEW_CHANGED。第二 SN 跟随第一 SN 时另查第二前缀下这些流水有没有号（预演之后才有的，
    同样报预演已失效，重新预演即列出、确认跳过）。"""
    if prefix2 and (plan.get("seq2") or {}).get("mode") == SEQ_FOLLOW:
        zone = [tuple(g) for it in plan["items"] for g in it["sub"]["segs"]]
        hit = _taken2(prefix2, zone, extend=False)
        if hit:
            log.info("gen_new_taken2", pi=pi, prefix=prefix2, first=hit[0][0])
            raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    specs = {rules.spec_of(v) for v in versions.values()} | {rules.spec_of(v) for v in versions2.values()}
    if not _dup_needed_specs(specs):
        return
    rules.enter_overlap(prefix, pi)
    if prefix2:
        with rules.second():
            rules.enter_overlap(prefix2, pi)
    sources = []
    for it in plan["items"]:
        sub = it.get("sub")
        src1 = (
            rules.spec_of(versions[it["rule_key"]]),
            it["segs"],
            it["seq_grow"],
            it["length"],
            it.get("unit"),
            it["attach"],
        )
        src2 = (
            None
            if sub is None
            else (
                rules.spec_of(versions2[sub["rule_key"]]),
                sub["segs"],
                sub["seq_grow"],
                sub["length"],
                sub.get("unit"),
                it["attach"],
            )
        )
        sources.append((it, src1, src2))
    found = _find_dups(pi, sources, {}, latest=True)
    if found:
        log.info("gen_new_dups", pi=pi, n=len(found), first=found[0]["sn"])
        raise biz(ErrorCode.GEN_PREVIEW_CHANGED)


_INSERT_SUB = (
    "INSERT INTO sn_item_sub(item_id, sn2, seq_pi_no, seq_dec, seq_prefix, rule_version_id, gen_batch, created_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"
)


def _clear_seq_start(pi: str, items: list[dict]) -> None:
    """生成后清掉这次用到的登记上的起始号（当前用途：第一 / 第二 SN）。"""
    bills = sorted({x["bill_no"] for x in items})
    if not bills:
        return
    own = rules.valid_bill_rules(pi, bills)
    if own:
        xs = sorted(own)
        db.exec(f"UPDATE {rules.bill_table()} SET seq_start = NULL WHERE bill_no IN ({marks(len(xs))})", *xs)
    if len(own) < len(bills):
        db.exec(f"UPDATE {rules.reg_table()} SET seq_start = NULL WHERE pi_no = %s", pi)


def _seq_iter(segs: list[list[int]]):
    for a, b in segs:
        yield from range(a, b + 1)


def _write_sub(
    pi: str,
    batch: str,
    now,
    sub: dict,
    base2: dict,
    prefix: str,
    s: int,
    e: int,
    seq2,
    version_for,
    attach: str | None = None,
) -> None:
    """生成事务内：刚写入的一块第一 SN（前缀 prefix、流水 s..e）依次配上第二 SN（seq2 为本行第二 SN 的流水）。
    attach：本行的附件项次（第二 SN 规则带附件项次时写入）。
    第二 SN 全局唯一：与第二 SN 撞号由 sn_item_sub 的唯一键拦下；与号池里的号相同（只可能是 SN 导入的号：
    两边前缀用途分开且不能一个是另一个的开头）时整次回滚。导入时另按第二前缀的前缀锁排队（见 sn_import）。"""
    ids = {
        int(r["seq_dec"]): int(r["id"])
        for r in db.all(
            "SELECT id, seq_dec FROM sn_item WHERE seq_prefix = %s AND seq_dec BETWEEN %s AND %s", prefix, s, e
        )
    }
    rows = []
    for q in range(s, e + 1):
        q2 = next(seq2)
        v = version_for(base2, q2)
        spec = rules.spec_of(v)
        sn2 = codec.format_sn(q2, spec, sub["length"], sub.get("unit"), attach)
        rows.append((ids[q], sn2, pi, q2, spec.prefix, v["id"], batch, now))
    sns = [r[1] for r in rows]
    hit = db.one(f"SELECT sn, pi_no, origin FROM sn_item WHERE sn IN ({marks(len(sns))}) LIMIT 1", *sns)
    if hit is not None:
        if hit["origin"] == util.ORIGIN_IMPORT:
            raise biz(ErrorCode.GEN_IMPORTED_SN, sn=hit["sn"], pi=hit["pi_no"])
        raise biz(ErrorCode.GEN_DUPLICATE_SN, sn=hit["sn"], pi=hit["pi_no"])
    try:
        db.exec_many(_INSERT_SUB, rows)
    except pymysql.err.IntegrityError as ex:
        if not is_duplicate(ex):
            raise
        dup = db.one(
            "SELECT s.sn2, s.seq_pi_no, i.origin FROM sn_item_sub s LEFT JOIN sn_item i ON i.id = s.item_id "
            f"WHERE s.sn2 IN ({marks(len(sns))}) LIMIT 1",
            *sns,
        )
        if dup is None:
            raise biz(ErrorCode.CONFLICT_RETRY) from None
        # 撞上 SN 导入的第二 SN（2026-11-30 起双 SN 的 PI 可导入）与撞上导入的第一 SN 同一个报错
        code = ErrorCode.GEN_IMPORTED_SN if dup["origin"] == util.ORIGIN_IMPORT else ErrorCode.GEN_DUPLICATE_SN
        raise biz(code, sn=dup["sn2"], pi=dup["seq_pi_no"]) from None
    # 全公司 SN 唯一登记（兜底：与号池里的号相同时也由数据库拦下，见 registry）
    _register_sns(sns, registry.SECOND)


def _register_sns(sns: list[str], kind: int) -> None:
    """生成事务内：刚写入的一块号登记到全公司 SN 唯一登记；与已有的号相同时整次回滚，报错与原来的撞号相同
    （撞上导入的号 GEN_IMPORTED_SN，其余 GEN_DUPLICATE_SN）。"""
    try:
        registry.add(sns, kind)
    except pymysql.err.IntegrityError as ex:
        if not is_duplicate(ex):
            raise
        hit = registry.holder(sns)
        if hit is None:
            raise biz(ErrorCode.CONFLICT_RETRY) from None
        if hit["origin"] == util.ORIGIN_IMPORT:
            raise biz(ErrorCode.GEN_IMPORTED_SN, sn=hit["sn"], pi=hit["pi_no"]) from None
        raise biz(ErrorCode.GEN_DUPLICATE_SN, sn=hit["sn"], pi=hit["pi_no"]) from None


def continue_deleted_rev(sns: list[str]) -> None:
    """刚写入号池的号（当前事务内）里，以前删过同样 SN 的：rev 接着删号存档里最大的 rev 加 1，不从 1 重来。
    删掉的号可能已交付 MES 且转移过（rev > 1），MES 按 rev 比较、小于本地的跳过（对接说明 3.2），
    rev 回到 1 会被当作迟到的旧数据跳过，回执照样 OK，本系统却以为 MES 已拿到新的挂靠。"""
    if not sns:
        return
    db.exec(
        "UPDATE sn_item i JOIN (SELECT sn, MAX(rev) r FROM sn_item_deleted "
        f"WHERE sn IN ({marks(len(sns))}) GROUP BY sn) d ON d.sn = i.sn SET i.rev = d.r + 1 "
        f"WHERE i.sn IN ({marks(len(sns))})",
        *sns,
        *sns,
    )


def _chunks(segs: list[list[int]]):
    """号段按 CHUNK 切块写入。"""
    for a, b in segs:
        s = a
        while s <= b:
            e = min(b, s + CHUNK - 1)
            yield s, e
            s = e + 1


def _segs_text(x: dict) -> str:
    """留痕：物料行的号段（多段用 ; 分隔）。"""
    return ";".join(f"{g['start_sn']}~{g['end_sn']}" for g in (x.get("seg_list") or _one_seg(x)))


def _resolved_of(pi: str, x: dict) -> rules.Resolved:
    """生成事务内重新解析该行规则，须与预演时一致。"""
    if x["rule_plan"] == rules.PLAN_NEW:
        return rules._custom_resolved(rules.SRC_LINE, x["custom"], pi)
    rule = db.one("SELECT * FROM sn_rule WHERE id = %s FOR UPDATE", x["rule_id"])
    if rule is None:
        raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    # 按预演时用的那一种（同名的普通规则与识别码规则挂在同一条规则下时，见 rules.resolve 的 kind）与那一种流水格式
    # （同一前缀下各单据可以用不同的流水格式，2026-12-16）
    kind = rules.version_kind(x["version_id"], x["rule_plan"])
    fmt = None
    if kind != rules.KIND_INC and x["version_id"] is not None:
        v = db.one("SELECT * FROM sn_rule_version WHERE id = %s", x["version_id"])
        fmt = None if v is None else rules.version_lock(v)
    res = rules.resolve(rule, pi, rules.SRC_LINE, kind, fmt)
    if res.version is None or res.version["id"] != x["version_id"]:
        raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    return res


INTERRUPTED = "INTERRUPTED"


#: 定期回收中断生成任务的间隔（秒）：多实例下某个实例被杀（滚动发布、缩容、宕机）留下的任务不必等到下次重启
RECOVER_INTERVAL_SECONDS = 60


def recover_interrupted() -> int:
    """仍是 RUNNING、但执行它的进程已退出的任务（事务已随连接断开回滚）标为失败并释放 running_pi。

    生成从建任务到写完结果全程持有该 PI 的操作锁（MySQL 命名锁，进程退出、连接断开时服务端自动释放），
    所以拿得到这把锁就说明没有实例在执行它；拿不到（仍在执行，或该 PI 正有别的操作）留到下次。
    启动时与每 RECOVER_INTERVAL_SECONDS 秒各执行一次。
    """
    recovered = 0
    for j in db.all("SELECT id, pi_no FROM sn_gen_job WHERE status = %s", RUNNING):
        held = locks.try_acquire("pi", [j["pi_no"]])
        if held is None:
            continue
        try:
            with db.new_tx():
                row = db.one("SELECT status FROM sn_gen_job WHERE id = %s FOR UPDATE NOWAIT", j["id"])
                if row is None or row["status"] != RUNNING:
                    continue
                db.all("SELECT pi_no FROM sn_pi_counter WHERE pi_no = %s FOR UPDATE NOWAIT", j["pi_no"])
                db.exec(
                    "UPDATE sn_gen_job SET status = %s, done_qty = 0, error_code = %s, error_msg = %s, "
                    "running_pi = NULL, finished_at = %s WHERE id = %s",
                    FAILED,
                    INTERRUPTED,
                    "执行任务的服务已退出（重启、下线或宕机），任务未完成，已整批回滚，请重新预演后生成",
                    util.now(),
                    j["id"],
                )
                recovered += 1
        except pymysql.err.OperationalError as e:
            if error_no(e) != ER_LOCK_NOWAIT:
                raise
            log.info("gen_job_still_running", job=j["id"], pi=j["pi_no"])
        finally:
            held.release()
    if recovered:
        log.warning("gen_jobs_recovered", count=recovered)
    return recovered


def _progress(job_id: int, done: int, current: str) -> bool:
    """独立事务写进度（页面实时可见），并返回是否已请求取消。"""
    try:
        with db.new_tx():
            db.exec("UPDATE sn_gen_job SET done_qty = %s, current_sn = %s WHERE id = %s", done, current, job_id)
            return db.scalar("SELECT cancel_at FROM sn_gen_job WHERE id = %s", job_id) is not None
    except Exception:  # noqa: BLE001
        log.debug("progress_update_failed", job=job_id)
        return False


def _cancel_requested(job_id: int) -> bool:
    with db.new_tx():
        return db.scalar("SELECT cancel_at FROM sn_gen_job WHERE id = %s", job_id) is not None


# ================================================================== 进度 / 取消 / 撤销


def _job_by_batch(batch: str | None, lock: bool = False) -> dict:
    j = (
        None
        if util.blank(batch)
        else db.one("SELECT * FROM sn_gen_job WHERE gen_batch = %s" + (" FOR UPDATE" if lock else ""), util.trim(batch))
    )
    if j is None:
        raise biz(ErrorCode.GEN_JOB_NOT_FOUND)
    return j


def _orgs_of(items: list[dict]) -> set[str]:
    """生成计划中物料行的生产组织（早先的计划没有时按单据取）。"""
    out = {x["org_code"] for x in items if x.get("org_code")}
    out |= orders.bill_orgs(x["bill_no"] for x in items if not x.get("org_code"))
    return out


def in_scope(facs: tuple[str, ...] | None, x: dict) -> bool:
    """计划中的一个物料行号段是否在授权范围内（None = 全部）。"""
    return facs is None or (x.get("org_code") or "-") in facs


def progress(batch: str | None, cu: CurrentUser | None = None) -> dict:
    """进度：百分比、已生成 / 总数、已写到的号、速度、预计剩余时间。"""
    j = _job_by_batch(batch)
    if cu is not None:
        cu.check_read(*_orgs_of(json.loads(j["plan_json"])["items"]))
    out = job_json(j)
    elapsed = None
    if j["started_at"] is not None:
        end = j["finished_at"] or util.now()
        elapsed = max(1, int((end - j["started_at"]).total_seconds()))
    speed = None if not elapsed or not j["done_qty"] else j["done_qty"] / elapsed
    out["percent"] = 0 if not j["qty"] else min(100, int(j["done_qty"] * 100 / j["qty"]))
    out["speed_per_sec"] = None if speed is None else round(speed, 1)
    out["eta_seconds"] = (
        None if speed is None or j["status"] != RUNNING else int(max(0, j["qty"] - j["done_qty"]) / speed)
    )
    return out


def cancel(cu: CurrentUser, batch: str | None) -> dict:
    """取消生成中的任务：生成线程看到请求后整批回滚，任务记为已取消；取消留痕。"""
    with db.tx():
        j = _job_by_batch(batch, lock=True)
        cu.check_write(*_orgs_of(json.loads(j["plan_json"])["items"]))
        if j["status"] != RUNNING:
            raise biz(ErrorCode.GEN_CANCEL_NOT_RUNNING)
        if j["cancel_at"] is None:
            db.exec(
                "UPDATE sn_gen_job SET cancel_at = %s, cancel_by = %s WHERE id = %s", util.now(), cu.emp_no, j["id"]
            )
            audit.record(
                cu,
                audit.entry(audit.SN_GEN_CANCEL)
                .pi(j["pi_no"])
                .range(j["start_sn"], j["end_sn"])
                .count(j["qty"])
                .batch(j["gen_batch"])
                .status(RUNNING, CANCELED)
                .info(f"job={j['id']} done={j['done_qty']}/{j['qty']}"),
            )
    return progress(j["gen_batch"])


def jobs(pi: str | None, limit: int = 20, facs: tuple[str, ...] | None = None) -> list[dict]:
    """最近的生成任务。facs = 授权范围（None = 全部）：只列含范围内物料行的任务，任务里只列范围内的物料行。
    号的删除不改生成任务（任务是生成的历史记录；删号见 deletion）。"""
    pi = util.trim(pi)
    rows = db.all("SELECT * FROM sn_gen_job WHERE pi_no = %s ORDER BY id DESC LIMIT %s", pi, min(max(limit, 1), 200))
    out = []
    for j in rows:
        items = json.loads(j["plan_json"])["items"]
        if not any(in_scope(facs, x) for x in items):
            continue
        v = job_json(j)
        keep = {(x["bill_no"], x["seq"]) for x in items if in_scope(facs, x)}
        v["lines"] = [line for line in v["lines"] if (line["bill_no"], line["seq"]) in keep]
        out.append(v)
    return out
