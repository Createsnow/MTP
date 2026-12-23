"""交付批次的建立：批次号、报文（各类批次明细同一结构）、写定请求体与明细；从「待推送、未入批、未暂停」号池认领。

批次类型（报文 batchType）按 MES 已有的数据说明这批号从哪来，一批只有一种：首次下发 NEW、同组织转移
SAME_ORG_TRANSFER、跨组织转入 TRANSFER_IN、订单变更改挂 REMAP（以上为交付类，MES 都逐枚按 rev 新增或覆盖），
以及转出 TRANSFER_OUT。转移、确认物料对应、告警重推时 MES 已持有的号不回号池，在同一事务内当场建批
（转移的批次上记转移单号）；号池认领也按类型分批，兜底暂停期间留在号池的号。

批次号、所含 SN 及其挂靠和 rev 建立后都不再改变（请求体 body_gz 写定，推送与拉取送达的内容相同）。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import socket

import structlog

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, marks, retry_deadlock
from app.modules.org.services import factories
from app.modules.sn.services import bill_stats, rules
from app.platform import audit, mes_client, seq

log = structlog.get_logger()

UNCONFIRMED = "UNCONFIRMED"
SUCCESS = "SUCCESS"
FAILED = "FAILED"
VOIDED = "VOIDED"
SRC_PUSH = "PUSH"
SRC_PULL = "PULL"
#: 批次类型（报文 batchType）
NEW = "NEW"
SAME_ORG_TRANSFER = "SAME_ORG_TRANSFER"
TRANSFER_IN = "TRANSFER_IN"
REMAP = "REMAP"
TRANSFER_OUT = "TRANSFER_OUT"
DELIVERY_TYPES = (NEW, SAME_ORG_TRANSFER, TRANSFER_IN, REMAP)
#: SQL 条件：交付类批次（批次表里除交付类只有转出批次；连接测试批次不入库）
IS_DELIVERY = "batch_type <> 'TRANSFER_OUT'"
#: 确认方式：MES 回执（接口 ③，推送与拉取的批次都由此确认）/ 人工确认
M_RECEIPT = "RECEIPT"
M_MANUAL = "MANUAL"
XO_KEY = "#XO"
#: MES 回执 code：OK 整批已处理 / NG 整批退回
RECEIPT_OK = "OK"
RECEIPT_NG = "NG"
#: 推送任务租约（秒）；执行中每批续租
LEASE_SECONDS = 300
RUNNER = f"{socket.gethostname()}:{os.getpid()}"

BATCH_FIELDS = (
    "id",
    "batch_no",
    "source",
    "batch_type",
    "factory_code",
    "pi_no",
    "qty",
    "items_digest",
    "result",
    "confirm_method",
    "confirmed_at",
    "fail_code",
    "fail_reason",
    "voidable",
    "accepted_qty",
    "push_state",
    "retry_count",
    "receipt_timeouts",
    "next_retry_at",
    "received_at",
    "push_count",
    "repush_count",
    "last_push_at",
    "pulled_at",
    "transfer_kind",
    "transfer_doc_no",
    "rebuilt_from",
    "rebuilt_to",
    "manual_reason",
    "manual_basis",
    "manual_by",
    "manual_at",
    "created_by",
    "created_at",
)


def batch_json(b: dict | None) -> dict | None:
    return util.jrow(b, BATCH_FIELDS, ("voidable",))


def find_batch(batch_no: str | None, lock: bool = False) -> dict | None:
    if util.blank(batch_no):
        return None
    return db.one(
        "SELECT * FROM sn_delivery_batch WHERE batch_no = %s" + (" FOR UPDATE" if lock else ""), util.trim(batch_no)
    )


def must_batch(batch_no: str | None, lock: bool = False) -> dict:
    b = find_batch(batch_no, lock)
    if b is None:
        raise biz(ErrorCode.BATCH_NOT_FOUND, batch_no=util.trim(batch_no))
    return b


def _batch_no(prefix: str, org: str) -> str:
    """PS- / PL- / XO- + 组织 + yyyymmdd（UTC+8）+ 当天序号（≤ 40 位，全局唯一）。"""
    day = util.mes_local().strftime("%Y%m%d")
    name = f"{prefix}-{org}-{day}"

    def bump() -> int:
        # 独立短事务。先不加锁地看序号行在不在，不在才插入，再按主键加 1：「INSERT … ON DUPLICATE KEY UPDATE」
        # 碰上已有的行会连带锁住它前面的间隙，各组织同时建批时相邻的序号行互相卡住
        with db.new_tx():
            return seq.bump(name)

    n = retry_deadlock(bump, independent=True)
    return f"{prefix}-{org[:16]}-{day}-{n:06d}"


def _digest(items: list[dict]) -> str:
    return "sha256:" + hashlib.sha256(mes_client.canonical(items)).hexdigest()


def str_or_none(v: str | None) -> str | None:
    return v if v else None


def item_type(r: dict, org: str) -> str:
    """号该进哪类交付批次，按 MES 已有的数据算：转移时原组织 MES 已持有的（transfer_from_org 只在这时记录）按前后
    组织分同组织转移 / 跨组织转入；未经转移的改挂（确认物料对应、告警重推）为 REMAP；
    其余（含 MES 还没收到就转移的）为首次下发。与 TYPE_SQL 一致。"""
    if r["transfer_from_org"]:
        return SAME_ORG_TRANSFER if r["transfer_from_org"] == org else TRANSFER_IN
    return REMAP if r["push_type"] == util.PUSH_REASSIGN else NEW


#: 号池中号的批次类型（与 item_type 一致；号池按 factory_code 认领，即批次的组织）
TYPE_SQL = (
    "(CASE WHEN transfer_from_org IS NOT NULL THEN IF(transfer_from_org = factory_code, 'SAME_ORG_TRANSFER', "
    "'TRANSFER_IN') WHEN push_type = 'REASSIGN' THEN 'REMAP' ELSE 'NEW' END)"
)


def import_details(rows: list[dict]) -> dict[int, dict]:
    """rows 里 SN 导入的号（seq_pi_no 为空串，seq_dec 即导入记录 id）的导入记录：行号、流水号、进制等。
    没有导入的号时返回空、不查库（本系统生成的号照原样组装）。"""
    ids = [r["seq_dec"] for r in rows if not r["seq_pi_no"]]
    if not ids:
        return {}
    from app.modules.sn.services import sn_import

    return sn_import.details(ids)


def sn2_details(rows: list[dict]) -> dict[int, str]:
    """rows 里的号（号池 id 为 id，转出批次的明细为 item_id）的第二 SN：号池 id → 完整第二 SN（双 SN 的 PI 才有）。"""
    from app.modules.sn.services import dual

    return dual.sn2_of(r.get("item_id", r.get("id")) for r in rows)


def imported_item(r: dict, details: dict[int, dict], subs: dict[int, str] | None = None) -> dict | None:
    """SN 导入的号（没有流水，seq_pi_no 为空串）的明细：结构、字段顺序与生成的号相同，按导入记录填齐：
    serial 为流水号、serialDec 为十进制流水、serialPi 为导入的 PI、billSeq 为行号（r 带非 0 的 bill_seq 时用它——
    转出批次记的是转出前的行号；否则用导入记录的当前行号），其余取号池。找不到导入记录时这几项为 null。
    本系统生成的号返回 None，照原样组装。推送、拉取（接口 ②④）与转出批次共用。
    sn2：双 SN 的 PI 导入的第二SN（2026-11-30 起可导入，subs 为号池 id → 第二 SN）；单 SN 的号为 null。"""
    if r["seq_pi_no"]:
        return None
    d = details.get(int(r["seq_dec"]))
    seq = int(r["bill_seq"]) if r.get("bill_seq") else (None if d is None else int(d["cur_bill_seq"]))
    return {
        "sn": r["sn"],
        "rev": int(r["rev"]),
        "serial": None if d is None else d["serial_text"],
        "serialDec": None if d is None else str(d["seq_dec"]),
        "serialPi": None if d is None else d["pi_no"],
        "pi": r["pi_no"],
        "billNo": r["bill_no"],
        "billSeq": seq,
        "attachNo": str_or_none(r["attach_no"]),
        "materialCode": str_or_none(r["material_code"]),
        "length": str_or_none(r["length_text"]),
        "customerCode": str_or_none(r["customer_code"]),
        # 第二 SN（双 SN 的 PI 导入时填的第二SN）；单 SN 的号为 null
        "sn2": (subs or {}).get(int(r.get("item_id", r.get("id")) or 0)),
    }


def _item_payload(r: dict, details: dict[int, dict], subs: dict[int, str] | None = None) -> dict:
    """批次明细，交付批次与转出批次同一结构。十进制流水、米数按字符串；物料、附件项次为空，规则不带米数时为 null。
    交付批次为号的当前挂靠，MES 逐枚按 rev 新增或覆盖；转出批次为转出前的挂靠，转入组织在批次头 toOrgCode，MES 据此
    标记已转走（本地没有时按 SN、rev 建一条已转走记录）。
    sn2：第二 SN（双 SN 的 PI 每件另有一个，随号走；单 SN 的号为 null），subs 为号池 id → 第二 SN。"""
    imp = imported_item(r, details, subs)
    if imp is not None:
        return imp
    return {
        "sn": r["sn"],
        "rev": int(r["rev"]),
        "serial": rules.seq_text(r["rule_version_id"], r["seq_dec"]),
        "serialDec": str(r["seq_dec"]),
        "serialPi": r["seq_pi_no"],
        "pi": r["pi_no"],
        "billNo": r["bill_no"],
        "billSeq": int(r["bill_seq"]),
        "attachNo": str_or_none(r["attach_no"]),
        "materialCode": str_or_none(r["material_code"]),
        "length": r["length_text"],
        "customerCode": r["customer_code"],
        "sn2": (subs or {}).get(int(r.get("item_id", r.get("id")) or 0)),
    }


def _insert_batch(
    cu: CurrentUser,
    prefix: str,
    source: str,
    batch_type: str,
    org: str,
    pi: str | None,
    payload: list[dict],
    rows: list[tuple],
    transfer: tuple[str | None, str | None] = (None, None),
    rebuilt_from: str | None = None,
    to_org: str | None = None,
) -> dict:
    """写定批次（请求体、摘要）与明细。rows = sn_delivery_item 的 (item_id, sn, rev, push_type, pi, bill, seq, material,
    customer, seq_pi, seq_dec, to_factory)。"""
    batch_no = _batch_no(prefix, org)
    now = util.now()
    digest = _digest(payload)
    # 一批只含一张 PI，批次头带上：交付批次为当前 PI，MES 据此校验本组织有没有这张 PI（对接说明 3.2 步骤 2）；
    # 转出批次为转出前的 PI。转入组织 toOrgCode 只有转出批次有值（一批只转到一个组织），其他为 null；
    # count 为明细条数，MES 据此核对报文完整
    obj: dict = {"schemaVersion": "1.0", "batchNo": batch_no, "batchType": batch_type, "orgCode": org}
    obj |= {"toOrgCode": to_org, "pi": pi, "count": len(payload)}
    obj |= {"createdAt": util.mes_fmt(now), "itemsDigest": digest, "items": payload}
    body = mes_client.gzip_bytes(mes_client.canonical(obj))
    bid = db.insert(
        "INSERT INTO sn_delivery_batch(batch_no, source, batch_type, factory_code, pi_no, qty, items_digest, body_gz, "
        "result, transfer_kind, transfer_doc_no, rebuilt_from, created_by, created_at, updated_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        batch_no,
        source,
        batch_type,
        org,
        pi,
        len(payload),
        digest,
        body,
        UNCONFIRMED,
        transfer[0],
        transfer[1],
        rebuilt_from,
        cu.emp_no,
        now,
        now,
    )
    db.exec_many(
        "INSERT INTO sn_delivery_item(batch_id, line_no, item_id, sn, rev, push_type, pi_no, bill_no, bill_seq, "
        "material_code, customer_code, seq_pi_no, seq_dec, to_factory) VALUES "
        "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        [(bid, i + 1, *r) for i, r in enumerate(rows)],
    )
    return db.one("SELECT * FROM sn_delivery_batch WHERE id = %s", bid)


_CLAIM_COLS = (
    "id, sn, rev, push_type, pi_no, bill_no, bill_seq, material_code, customer_code, seq_pi_no, seq_dec, "
    "length_text, attach_no, rule_version_id, transfer_from_org"
)


#: 号池：待推送、未入批、未暂停（按组织 + PI）
_POOL = "pi_no = %s AND factory_code = %s AND status = 'TO_PUSH' AND suspend IS NULL AND delivery_batch_no IS NULL"


#: SN 导入的号（没有流水）与本系统生成的号不进同一批次：导入的号明细里流水等字段为 null，
#: 单独成批，免得 MES 退回时连带生成的号
_IMPORTED = "seq_pi_no = ''"


def claim(
    org: str, pi: str, limit: int, bill: str | None = None, btype: str | None = None, imported: bool | None = None
) -> list[dict]:
    """从号池按流水顺序认领（当前事务内加锁，已被别处锁住的跳过）；btype 只认领该类型的号；
    imported = True / False 只认领 SN 导入的号 / 本系统生成的号。"""
    sql = f"SELECT {_CLAIM_COLS} FROM sn_item WHERE {_POOL}"
    args: list = [pi, org]
    if bill:
        sql += " AND bill_no = %s"
        args.append(bill)
    if btype:
        sql += f" AND {TYPE_SQL} = %s"
        args.append(btype)
    if imported is not None:
        sql += f" AND {'' if imported else 'NOT '}{_IMPORTED}"
    # 一个 PI 可以有多个前缀（流水归属 PI + 流水可能相同）：再按 id 排，取号顺序稳定（id 在索引末尾，仍走索引排序）
    sql += " ORDER BY seq_pi_no, seq_dec, id LIMIT %s FOR UPDATE SKIP LOCKED"
    return db.all(sql, *args, limit)


def pool_types(org: str, pi: str, bill: str | None = None) -> dict[str, int]:
    """号池中各类型的枚数，按各类型最早的号排序。"""
    sql = f"SELECT {TYPE_SQL} t, COUNT(*) n, MIN(seq_pi_no) p, MIN(seq_dec) d FROM sn_item WHERE {_POOL}"
    args: list = [pi, org]
    if bill:
        sql += " AND bill_no = %s"
        args.append(bill)
    return {r["t"]: int(r["n"]) for r in db.all(sql + " GROUP BY t ORDER BY p, d", *args)}


def pool_groups(org: str, pi: str, bill: str | None = None) -> list[tuple[str, bool, int]]:
    """号池按（类型，是否 SN 导入的号）分组的枚数：生成的号在前，各自成批。"""
    sql = (
        f"SELECT {TYPE_SQL} t, {_IMPORTED} imp, COUNT(*) n, MIN(seq_pi_no) p, MIN(seq_dec) d FROM sn_item WHERE {_POOL}"
    )
    args: list = [pi, org]
    if bill:
        sql += " AND bill_no = %s"
        args.append(bill)
    return [(r["t"], bool(r["imp"]), int(r["n"])) for r in db.all(sql + " GROUP BY t, imp ORDER BY imp, p, d", *args)]


def _deliver(
    cu: CurrentUser,
    org: str,
    pi: str,
    source: str,
    btype: str,
    items: list[dict],
    bill: str | None = None,
    transfer: tuple[str | None, str | None] = (None, None),
    rebuilt_from: str | None = None,
) -> dict:
    """把已加锁的同一类型的号写成一个交付批次，号记上批次号。"""
    details = import_details(items)
    subs = sn2_details(items)
    payload = [_item_payload(r, details, subs) for r in items]
    rows = [
        (
            r["id"],
            r["sn"],
            r["rev"],
            r["push_type"],
            r["pi_no"],
            r["bill_no"],
            r["bill_seq"],
            r["material_code"],
            r["customer_code"],
            r["seq_pi_no"],
            r["seq_dec"],
            None,
        )
        for r in items
    ]
    b = _insert_batch(
        cu, "PS" if source == SRC_PUSH else "PL", source, btype, org, pi, payload, rows, transfer, rebuilt_from
    )
    ids = [r["id"] for r in items]
    for i in range(0, len(ids), 1000):
        part = ids[i : i + 1000]
        n = db.exec(
            f"UPDATE sn_item SET delivery_batch_no = %s, updated_at = %s WHERE id IN ({marks(len(part))}) "
            "AND status = 'TO_PUSH' AND delivery_batch_no IS NULL",
            b["batch_no"],
            util.now(),
            *part,
        )
        if n != len(part):
            raise biz(ErrorCode.CONFLICT_RETRY)
    bill_stats.touch_many((r["pi_no"], r["bill_no"]) for r in items)
    audit.record(
        cu,
        audit.entry(audit.SN_BATCH_CREATE)
        .factory(org)
        .pi(pi)
        .bill(bill)
        .count(len(items))
        .range(items[0]["sn"], items[-1]["sn"])
        .batch(b["batch_no"])
        .transfer(transfer[1])
        .status(util.TO_PUSH, util.TO_PUSH)
        .info(f"source={source} type={btype}" + (f" rebuilt_from={rebuilt_from}" if rebuilt_from else "")),
    )
    return b


def build_delivery(cu: CurrentUser, org: str, pi: str, source: str, bill: str | None = None) -> dict | None:
    """从号池认领并建立一个交付批次（短事务）：取最早的号所属的类型，只认领该类型；没有可认领的号返回 None。"""
    f = factories.must_get(org)
    size = max(1, int(f["batch_size"]))
    with db.tx():
        # 生成的号与 SN 导入的号分开成批（批次类型照旧按号判断）
        for btype, imported, _n in pool_groups(org, pi, bill):
            items = claim(org, pi, size, bill, btype, imported)
            if items:
                return _deliver(cu, org, pi, source, btype, items, bill)
        return None


def build_delivery_now(
    cu: CurrentUser,
    org: str,
    pi: str,
    ids: list[int],
    transfer: tuple[str | None, str | None] = (None, None),
    rebuilt_from: str | None = None,
) -> list[dict]:
    """当场建批（在转移、确认物料对应、告警重推、作废重建的事务内调用）：MES 已持有、改挂后待推送的号不回号池等认领。
    按类型分批，按组织当前单批枚数拆分；暂停交付的号留在号池，解除后照常认领。"""
    items: list[dict] = []
    for i in range(0, len(ids), 1000):
        part = ids[i : i + 1000]
        items += db.all(
            f"SELECT {_CLAIM_COLS} FROM sn_item WHERE id IN ({marks(len(part))}) AND {_POOL} FOR UPDATE",
            *part,
            pi,
            org,
        )
    items.sort(key=lambda r: (r["seq_pi_no"], r["seq_dec"]))
    f = factories.get(org)
    size = max(1, int(f["batch_size"])) if f else 5000
    # 按类型分批；SN 导入的号（seq_pi_no 为空串）与生成的号不进同一批
    by_type: dict[tuple[str, bool], list[dict]] = {}
    for r in items:
        by_type.setdefault((item_type(r, org), not r["seq_pi_no"]), []).append(r)
    out = []
    for (btype, _imported), group in by_type.items():
        for i in range(0, len(group), size):
            out.append(_deliver(cu, org, pi, SRC_PUSH, btype, group[i : i + size], None, transfer, rebuilt_from))
    return out


def pool_ids(org: str, pi: str, bills: list[str]) -> dict[tuple[str, bool], list[int]]:
    """单据在号池里的首次下发（NEW）号：（单据编号，是否 SN 导入的号）→ 号池 id，按流水排（按单据人工确认用）。"""
    out: dict[tuple[str, bool], list[int]] = {}
    for r in db.all(
        f"SELECT id, bill_no, {_IMPORTED} imp FROM sn_item WHERE {_POOL} AND bill_no IN ({marks(len(bills))}) "
        f"AND {TYPE_SQL} = 'NEW' ORDER BY bill_no, imp, seq_pi_no, seq_dec, id",
        pi,
        org,
        *bills,
    ):
        out.setdefault((r["bill_no"], bool(r["imp"])), []).append(r["id"])
    return out


def build_bill(cu: CurrentUser, org: str, pi: str, bill: str, ids: list[int]) -> dict | None:
    """把 ids（pool_ids 里同一组的号）里仍在号池的建成一批（在调用方事务内；按单据人工确认用，不发给 MES）；
    都不在了返回 None。"""
    items = db.all(
        f"SELECT {_CLAIM_COLS} FROM sn_item WHERE id IN ({marks(len(ids))}) AND {_POOL} AND {TYPE_SQL} = 'NEW' "
        "ORDER BY seq_pi_no, seq_dec, id FOR UPDATE",
        *ids,
        pi,
        org,
    )
    return _deliver(cu, org, pi, SRC_PUSH, NEW, items, bill) if items else None


def split_bills(cu: CurrentUser, b: dict, bills: list[str]) -> dict:
    """批次 b（已加锁、未确认或失败）里 bills 的号移到新建的同类型批次，其余的号仍在 b（在调用方事务内；按单据人工确认
    用）。号直接换批次号、不经过号池：入批的号不暂停，单据暂停交付时也照样移过去。"""
    cond = f"delivery_batch_no = %s AND status = 'TO_PUSH' AND bill_no IN ({marks(len(bills))})"
    args = [b["batch_no"], *bills]
    items = db.all(f"SELECT {_CLAIM_COLS} FROM sn_item WHERE {cond} ORDER BY seq_pi_no, seq_dec, id FOR UPDATE", *args)
    db.exec(f"UPDATE sn_item SET delivery_batch_no = NULL WHERE {cond}", *args)
    one = bills[0] if len(bills) == 1 else None
    return _deliver(
        cu, b["factory_code"], b["pi_no"], SRC_PUSH, b["batch_type"], items, one, rebuilt_from=b["batch_no"]
    )


def build_transfer_out(cu: CurrentUser, org: str, entries: list[dict], rebuilt_from: str | None = None) -> list[dict]:
    """转出批次（在转移事务内调用）：按转出前 PI、转入组织分批（一张转移单只有一张来源 PI、一个转入组织，批次头的
    pi、toOrgCode 都只有一个值），再按来源组织当前单批枚数拆分。
    entries 每枚含转出前挂靠（含米数、规则版本）、转入组织、转移类型与单号。"""
    f = factories.get(org)
    size = max(1, int(f["batch_size"])) if f else 5000
    by_key: dict[tuple[str, str], list[dict]] = {}
    for e in entries:
        by_key.setdefault((e["pi_no"], e["to_factory"]), []).append(e)
    parts = [g[i : i + size] for _, g in sorted(by_key.items()) for i in range(0, len(g), size)]
    out = []
    for part in parts:
        pi = part[0]["pi_no"]
        details = import_details(part)
        subs = sn2_details(part)
        payload = [_item_payload(e, details, subs) for e in part]
        rows = [
            (
                e["item_id"],
                e["sn"],
                e["rev"],
                util.PUSH_TRANSFER_OUT,
                e["pi_no"],
                e["bill_no"],
                e["bill_seq"],
                e["material_code"],
                e["customer_code"],
                e["seq_pi_no"],
                e["seq_dec"],
                e["to_factory"],
            )
            for e in part
        ]
        b = _insert_batch(
            cu,
            "XO",
            SRC_PUSH,
            TRANSFER_OUT,
            org,
            pi,
            payload,
            rows,
            (part[0]["transfer_kind"], part[0]["transfer_doc_no"]),
            rebuilt_from,
            part[0]["to_factory"],
        )
        audit.record(
            cu,
            audit.entry(audit.SN_BATCH_CREATE)
            .factory(org)
            .pi(b["pi_no"])
            .count(len(part))
            .range(part[0]["sn"], part[-1]["sn"])
            .batch(b["batch_no"])
            .transfer(part[0]["transfer_doc_no"])
            .info(f"source=PUSH type={TRANSFER_OUT}" + (f" rebuilt_from={rebuilt_from}" if rebuilt_from else "")),
        )
        out.append(b)
    return out


def body_obj(b: dict) -> dict:
    return json.loads(gzip.decompress(b["body_gz"]).decode("utf-8"))
