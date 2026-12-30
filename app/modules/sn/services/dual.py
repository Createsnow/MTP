"""双 SN（PI 级开关）：用户在生成页按整张 PI 判断、手动开启。

- 开启的 PI 每件同时生成第一 SN（号池 sn_item）与第二 SN（sn_item_sub，一件一行，挂在号池记录上）；
  第二 SN 的规则另登记（sn_pi_rule2，配置方式与第一 SN 相同，见 rules 的第二 SN 上下文）。
- 本 PI 下有号（自己生成的、转入的、导入的都算）时开关锁定，开、关都不行（DUAL_LOCKED）；须全部删号、转走后才能改，
  改完重新生成。关闭时同时清除第二 SN 的规则登记（规则库里的规则保留）。
- 分配、推送、拉取、转单、转组织、删号都按件操作，第二 SN 在后台随号走，操作页面只显示第一 SN；
  推送 / 拉取 / 查询接口的明细带 sn2（单 SN 的号为 null）。
- 物料行 SN2 设置（2026-12-30）：开启的 PI 里物料行可设「不生成 SN2」（sn_line_sn2_off 只记不生成的行，默认生成），
  不生成的行只出第一 SN；物料行有号时不能改；PI 开、关双 SN 时清掉本 PI 各单据的设置。
  一次生成里两种行不能混（generate._one_sn2）；导入、转移按物料行核对（sn_import、transfers）。
"""

from __future__ import annotations

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, marks
from app.modules.sn.services import rules
from app.platform import audit, locks

#: 一条 SQL 里 IN 的单据数上限
_CHUNK = 1000


def pi_count(pi: str) -> int:
    """本 PI 下的号（按号现在挂的 PI，含转入、导入的）。"""
    return db.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s", pi)


def view(pi: str) -> dict:
    """生成页 PI 头部的双 SN 开关：dual 是否开启，locked 有号时锁定（count 为本 PI 下的枚数）。"""
    n = pi_count(pi)
    return {"pi_no": pi, "dual": rules.is_dual(pi), "locked": n > 0, "count": n}


def set_dual(cu: CurrentUser, pi_in: str | None, on: bool) -> dict:
    """开 / 关本 PI 的双 SN：作用于整张 PI，须对本 PI 全部单据的生产组织都有授权；本 PI 下有号时不能改。
    与生成、删号、分配、转移共用 PI 操作锁（期间不会有号写进来）。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    if not db.exists("SELECT EXISTS(SELECT 1 FROM sn_prd_mo WHERE pi = %s)", pi):
        raise biz(ErrorCode.DUAL_PI_NOT_FOUND, pi=pi)
    rules._check_pi_scope(cu, pi)
    with locks.with_pi_lock(pi), db.tx():
        before = db.exists("SELECT EXISTS(SELECT 1 FROM sn_pi_dual WHERE pi_no = %s FOR UPDATE)", pi)
        if before == on:
            return view(pi)
        n = pi_count(pi)
        if n > 0:
            raise biz(ErrorCode.DUAL_LOCKED, pi=pi, count=n)
        # 物料行 SN2 设置（只记不生成的行）开、关都清：开启后每行默认生成，关闭后整列不生成、不能设
        bills = rules.pi_bills(pi)
        n_off = 0
        if bills:
            n_off = db.exec(f"DELETE FROM sn_line_sn2_off WHERE bill_no IN ({marks(len(bills))})", *bills)
        if on:
            db.exec("INSERT INTO sn_pi_dual(pi_no, set_by, set_at) VALUES (%s,%s,%s)", pi, cu.emp_no, util.now())
            note = "开启双 SN"
        else:
            reg = db.one("SELECT * FROM sn_pi_rule2 WHERE pi_no = %s FOR UPDATE", pi)
            db.exec("DELETE FROM sn_pi_dual WHERE pi_no = %s", pi)
            db.exec("DELETE FROM sn_pi_rule2 WHERE pi_no = %s", pi)
            # 本 PI 各单据的第二 SN 单据规则一起清（按单据选规则，见 rules.bill_table）
            n2 = 0
            if bills:
                n2 = db.exec(f"DELETE FROM sn_bill_rule2 WHERE bill_no IN ({marks(len(bills))})", *bills)
            note = (
                "关闭双 SN"
                + ("" if reg is None else f"（清除 SN2 规则登记 {reg['prefix']}）")
                + ("" if not n2 else f"（清除 {n2} 张单据的 SN2 单据规则）")
            )
        if n_off:
            note += f"（清除 {n_off} 行不生成 SN2 的设置）"
        audit.record(cu, audit.entry(audit.PI_DUAL_SET).pi(pi).info(note))
    return view(pi)


def subs_of(item_ids) -> dict[int, dict]:
    """号池 id → 第二 SN 行（没有的不在结果里）。"""
    ids = sorted({int(i) for i in item_ids if i is not None})
    out: dict[int, dict] = {}
    for k in range(0, len(ids), 2000):
        part = ids[k : k + 2000]
        for r in db.all(f"SELECT * FROM sn_item_sub WHERE item_id IN ({marks(len(part))})", *part):
            out[int(r["item_id"])] = r
    return out


def sn2_of(item_ids) -> dict[int, str]:
    """号池 id → 完整第二 SN。"""
    return {k: v["sn2"] for k, v in subs_of(item_ids).items()}


# ================================================================== 物料行 SN2 设置（2026-12-30）


def sn2_off_of(bills) -> dict[str, set[int]]:
    """单据 → 设为不生成 SN2 的行号（没有的单据不在结果里；不看 PI 是否双 SN，调用方判断）。"""
    nos = sorted({b for b in bills if b})
    out: dict[str, set[int]] = {}
    for k in range(0, len(nos), _CHUNK):
        part = nos[k : k + _CHUNK]
        for r in db.all(f"SELECT bill_no, seq FROM sn_line_sn2_off WHERE bill_no IN ({marks(len(part))})", *part):
            out.setdefault(r["bill_no"], set()).add(int(r["seq"]))
    return out


def sn2_off_keys(keys) -> set[tuple[str, int]]:
    """给定的物料行（单据, 行号）里设为不生成 SN2 的。"""
    ks = {(k[0], int(k[1])) for k in keys}
    offs = sn2_off_of(k[0] for k in ks)
    return {k for k in ks if k[1] in offs.get(k[0], ())}


def line_items(keys) -> dict[tuple[str, int], int]:
    """物料行现在挂着的号的枚数（生成的、转入的、导入的都算，导入的号按导入记录的当前行号；与生成页物料行同一口径）。"""
    ks = {(k[0], int(k[1])) for k in keys}
    nos = sorted({k[0] for k in ks})
    out: dict[tuple[str, int], int] = {}
    for k in range(0, len(nos), _CHUNK):
        part = nos[k : k + _CHUNK]
        for r in db.all(
            "SELECT i.bill_no, COALESCE(im.cur_bill_seq, i.bill_seq) seq, COUNT(*) n FROM sn_item i "
            f"LEFT JOIN sn_import_item im ON i.origin = '{util.ORIGIN_IMPORT}' AND i.seq_pi_no = '' "
            f"AND im.id = i.seq_dec WHERE i.bill_no IN ({marks(len(part))}) "
            "GROUP BY i.bill_no, COALESCE(im.cur_bill_seq, i.bill_seq)",
            *part,
        ):
            key = (r["bill_no"], int(r["seq"]))
            if key in ks:
                out[key] = int(r["n"])
    return out


def with_sn2(item_ids) -> set[int]:
    """号池 id 里带第二 SN 的。"""
    ids = sorted({int(i) for i in item_ids if i is not None})
    out: set[int] = set()
    for k in range(0, len(ids), 2000):
        part = ids[k : k + 2000]
        out.update(
            int(i) for i in db.column(f"SELECT item_id FROM sn_item_sub WHERE item_id IN ({marks(len(part))})", *part)
        )
    return out


def set_sn2_off(cu: CurrentUser, pi_in: str | None, lines: list[dict] | None, off: bool) -> dict:
    """物料行 SN2 生成 / 不生成：只对开启双 SN 的 PI；所选物料行须属本 PI、没失效、现在没有号
    （与附件项次、米数、产品单位同一口径，号删光、转走后可改）；须对所在单据的生产组织有授权。
    与生成、删号、分配、转移共用 PI 操作锁（期间不会有号写进来）。返回改了的行数（已是该设置的不算）。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    with locks.with_pi_lock(pi), db.tx():
        keys = rules._line_keys(pi, lines)
        cu.check_write(*{line["org_code"] for _, _, line in keys})
        if not rules.is_dual(pi):
            raise biz(ErrorCode.SN2_LINE_NOT_DUAL, pi=pi)
        ks = list(dict.fromkeys((no, seq) for no, seq, _ in keys))
        held = line_items(ks)
        bad = next((k for k in ks if held.get(k)), None)
        if bad is not None:
            raise biz(ErrorCode.SN2_LINE_LOCKED, bill_no=bad[0], seq=bad[1])
        cur = sn2_off_keys(ks)
        change = [k for k in ks if (k in cur) != off]
        now = util.now()
        for no, seq in change:
            if off:
                db.exec(
                    "INSERT INTO sn_line_sn2_off(bill_no, seq, set_by, set_at) VALUES (%s,%s,%s,%s)",
                    no,
                    seq,
                    cu.emp_no,
                    now,
                )
            else:
                db.exec("DELETE FROM sn_line_sn2_off WHERE bill_no = %s AND seq = %s", no, seq)
        if change:
            done = set(change)
            orgs = {line["org_code"] for no, seq, line in keys if (no, seq) in done}
            nos = {no for no, _ in change}
            audit.record(
                cu,
                audit.entry(audit.LINE_SN2_SET)
                .pi(pi)
                .bill(next(iter(nos)) if len(nos) == 1 else None)
                .factory(next(iter(orgs)) if len(orgs) == 1 else None)
                .count(len(change))
                .info(("不生成 SN2：" if off else "生成 SN2：") + " ".join(f"{no}/{seq}" for no, seq in change)),
            )
    return {"pi_no": pi, "off": off, "changed": len(change)}


def target_extras(lines: list[tuple[str, str, int]]) -> dict[tuple[str, int], dict]:
    """转移目标候选（orders.targets）每行补 sn2_off：双 SN 的 PI 为这一行是否不生成 SN2，单 SN 的 PI 为 None
    （不按物料行核对，单 SN 与双 SN 的 PI 之间不能转单另有 TR_DUAL_MISMATCH）。转移弹窗据此提前置灰。"""
    if not lines:
        return {}
    duals = rules.dual_pis(pi for pi, _, _ in lines)
    offs = sn2_off_of(no for pi, no, _ in lines if pi in duals)
    return {
        (no, int(seq)): {"sn2_off": (int(seq) in offs.get(no, ())) if pi in duals else None} for pi, no, seq in lines
    }
