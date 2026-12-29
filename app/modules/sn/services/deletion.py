"""删号（删除重建）：在一张 PI 下按单据、物料行，或单枚 / 一段 SN 删除号，之后可改参数、改数量重新生成。

- 范围：单据（可多张）、物料行（可多行），或 SN 起止号（只填起号 = 单枚；起止号须在同一物料行上，按流水取其间的号）。
  只删现在挂在这张 PI 下的号；号的状态不限（待分配、已分配、待推送、已推送都可删），普通操作员只能删授权组织的号。
- 号从号池移除（完整 SN 与流水腾出，之后可以重新生成同样的号，不考虑旧号），删除前的号与挂靠存入 sn_item_deleted 备查。
- 前缀最大号按删后现存的号退回（以前缀为准，不按 PI）：删的是前缀最后一段时，最大号退回到前缀现存号的最大流水
  （全删光退回 0），尾部不算空号段，下次默认接着生成
  （可能生成与删掉的号同名的 SN）；删中间或前面的号，最大号不变，
  删掉的号在流水里留下空号段，重新生成时可选用（见 generate 的流水来源 RANGE）。先删中间、再删到它后面时，
  相连的空号段一起变成尾部、不再列出。被删号涉及几个前缀（含转入号）逐个前缀算。
  流水归属 PI 自己生成到的最大号（sn_pi_counter.last_seq_dec，统计用）同样按该 PI 现存号的最大流水退回。
- 计数：号现在挂的物料行的已生成数、已分配数减去删掉的枚数。额度只退还在出生行（生成单据、生成序号）上的号：
  这些号的本单生成数（own_generated）减去删掉的枚数，可生成随之增加；转到别的单据或别的行的号（含同单据换行）
  删掉时额度不退，所在行与出生行的可生成都不变（转移不退额度：号转出即用掉出生行的额度，删掉也不还；
  要退额度先转回出生行再删）。同单据同行只换生产组织的仍在出生行，照常退。
  流水归属 PI 的生成枚数（sn_pi_counter.generated_qty）一并减去。
- 交付批次：号在未确认或失败的交付批次中时，删除后该批次作废，批次里其余的号按作废的规则回号池或当场重建批次
  （与人工作废同一逻辑）；已确认的批次不动。
- 与生成、分配、转移共用 PI 操作锁（号现在的 PI 与流水归属 PI 都锁）；PI 正在生成时不能删。
  另拿被删号所在前缀的前缀锁（与生成同序：先 PI 操作锁、再前缀锁），同前缀别的 PI 的生成与之串行，退回最大号时
  不会漏算别的 PI 正在写的号。
- 双 SN：号的第二 SN（sn_item_sub）随号一起删除，存入 sn_item_sub_deleted（同一删除单号）；第二前缀的最大号按同样的
  规则退回（删的是第二前缀最后一段时退回到现存第二 SN 的最大流水），删中间的留下空号段。按 SN 起止号删时也可填
  第二 SN（2026-12-28）：起止号须都是第一 SN 或都是第二 SN；填第二 SN 时按第二 SN 找到号，起止号须在同一物料行、
  同一第二前缀与流水归属 PI，按第二 SN 的流水取其间的号，同一件的第一、第二 SN 一起删。
- SN 导入的号（2026-11-30 起）与生成的号一样能删（状态不限，同一套存档、批次作废、审计）：按单据、物料行删时一起删
  （所在物料行按导入记录的当前行号，与分配页、生成页同一口径），按 SN 只能删单枚——导入的号没有连续流水，
  起止号里有导入的号时拒绝（DELETE_IMPORT_RANGE）。导入的号不占规则流水，不涉及前缀最大号与空号段，也不记在
  sn_line_count（生成页按导入记录计数）：删后导入记录标为已删除、导入页不再显示；额度与生成的号同一规则——
  号还在导入时的物料行（单据与行号都相同）上时退回，已转到别的单据或别的行的另标 deleted_away，额度仍占导入时的
  物料行（见 generate.import_own）。删掉的号照常可以重新导入（重新占额度）。锁另加导入记录的 PI（额度所在）。
- 导入页整单删除（delete_import）共用这里的删除：范围是导入单里还在原单上的号（号池现在的单据 = 导入时的单据，
  同单据换行、转组织的也算；转到别的单据的号不删、不检查，归目标单据管，在其所在 PI 的生成页删）。
- 号删光自动解除登记（2026-12-28，rules.unbind_on_delete）：单据自己生成的号（含已转出的）全部删掉时解除它的单据
  规则；删到沿用 PI 默认规则的单据、且沿用它的单据的号都删光时解除 PI 默认规则（沿用它、还没生成的单据一起失去
  规则）。第一、第二 SN 各按自己的号与登记；只解除登记在本次拿了 PI 操作锁的 PI 下的；规则与版本留在规则库，
  按「解除 PI 绑定」留痕（备注删除单号）。导入的号不挂规则，不参与判断。确认框列出删后将解除的登记（unbind）。
"""

from __future__ import annotations

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, marks
from app.modules.order.services import changes, orders
from app.modules.org.services import factories
from app.modules.sn.services import bill_stats, delivery, generate, registry, rules
from app.platform import audit, locks

#: 第二 SN 存档的列（sn_item_sub 与 sn_item_sub_deleted 同名）
_SUB_COLS = "item_id, sn2, seq_pi_no, seq_dec, seq_prefix, rule_version_id, gen_batch, created_at"
#: 删号原因选填，不填记这个默认原因
DEFAULT_REASON = "生成页删除 SN"
#: 导入页整单删除的默认原因
IMPORT_REASON = "导入页整单删除"
CHUNK = 2000

_ARCHIVE_COLS = (
    "id, sn, factory_code, pi_no, customer_code, bill_no, bill_seq, material_code, rev, gen_org_code, gen_bill_no, "
    "gen_bill_seq, seq_pi_no, seq_dec, seq_prefix, length_text, attach_no, rule_version_id, gen_batch, status, "
    "delivery_mode, "
    "delivery_batch_no, mes_holder, created_at, allocated_at, delivered_at"
)

#: 范围条件里号池一律用别名 i。SN 导入的号所在物料行 = 导入记录的当前行号（号池单据序号为 0，seq_dec 即导入记录 id）
_IMPORT_ON_LINE = (
    "(i.origin = 'IMPORT' AND i.bill_seq = 0 AND i.seq_pi_no = '' AND EXISTS "
    "(SELECT 1 FROM sn_import_item xm WHERE xm.id = i.seq_dec AND xm.cur_bill_seq = %s))"
)
#: 号池 + 导入记录（导入的号取当前行号、导入时的 PI）
_FROM = "sn_item i LEFT JOIN sn_import_item im ON i.origin = 'IMPORT' AND i.seq_pi_no = '' AND im.id = i.seq_dec"
#: 号所在的物料行（ERP行号）：生成的号为号池单据序号，导入的号为导入记录的当前行号
_SEQ = "COALESCE(im.cur_bill_seq, i.bill_seq)"


def _target(
    pi: str,
    bills: list[str] | None,
    lines: list[dict] | None,
    start_sn: str | None,
    end_sn: str | None,
) -> tuple[str, list, str]:
    """范围 → （号池 sn_item i 的条件，参数，范围说明）。SN 起止号可以是第一 SN，也可以是第二 SN（见 _by_sn）。"""
    a = util.trim(start_sn)
    if a:
        s, slot = _by_sn(pi, a)
        b = util.trim(end_sn) or a
        e, slot_e = (s, slot) if b == a else _by_sn(pi, b)
        if util.ORIGIN_IMPORT in (s["origin"], e["origin"]):
            # 导入的号没有连续流水：只能单枚删（起止号同一枚）
            if e["id"] != s["id"]:
                raise biz(ErrorCode.DELETE_IMPORT_RANGE)
            return "i.pi_no = %s AND i.id = %s", [pi, s["id"]], f"{s['bill_no']} {a}"
        if slot != slot_e:
            # 起号、止号一个是第一 SN、一个是第二 SN：不是同一套流水
            raise biz(ErrorCode.DELETE_RANGE_INVALID)
        if slot == rules.SLOT2:
            # 第二 SN：按第二前缀下的流水取其间的号（同一物料行、同一第二前缀与流水归属 PI），号池按件删
            if (
                e["s2_pi"] != s["s2_pi"]
                or e["s2_prefix"] != s["s2_prefix"]
                or (e["bill_no"], e["bill_seq"]) != (s["bill_no"], s["bill_seq"])
                or e["s2_seq"] < s["s2_seq"]
            ):
                raise biz(ErrorCode.DELETE_RANGE_INVALID)
            return (
                "i.pi_no = %s AND i.origin = 'GEN' AND i.bill_no = %s AND i.bill_seq = %s AND i.id IN "
                "(SELECT x2.item_id FROM sn_item_sub x2 WHERE x2.seq_pi_no = %s AND x2.seq_prefix = %s "
                "AND x2.seq_dec BETWEEN %s AND %s)",
                [pi, s["bill_no"], s["bill_seq"], s["s2_pi"], s["s2_prefix"], s["s2_seq"], e["s2_seq"]],
                f"{s['bill_no']}/{s['bill_seq']} {rules.slot_text(rules.SLOT2)}{a}~{b}",
            )
        if (
            e["seq_pi_no"] != s["seq_pi_no"]
            # 一个 PI 可以有多个前缀（按单据选规则）：起止号须同一前缀，否则流水相同的别的前缀的号也会落进范围
            or e["seq_prefix"] != s["seq_prefix"]
            or (e["bill_no"], e["bill_seq"]) != (s["bill_no"], s["bill_seq"])
            or e["seq_dec"] < s["seq_dec"]
        ):
            raise biz(ErrorCode.DELETE_RANGE_INVALID)
        return (
            "i.pi_no = %s AND i.origin = 'GEN' AND i.bill_no = %s AND i.bill_seq = %s AND i.seq_pi_no = %s "
            "AND i.seq_prefix = %s AND i.seq_dec BETWEEN %s AND %s",
            [pi, s["bill_no"], s["bill_seq"], s["seq_pi_no"], s["seq_prefix"], s["seq_dec"], e["seq_dec"]],
            f"{s['bill_no']}/{s['bill_seq']} {a}~{b}",
        )
    nos = list(dict.fromkeys(util.trim(x) for x in bills or [] if util.trim(x)))
    keys = list(
        dict.fromkeys(
            (util.trim(x.get("bill_no")), int(x.get("seq") or 0)) for x in lines or [] if util.trim(x.get("bill_no"))
        )
    )
    if not nos and not keys:
        raise biz(ErrorCode.DELETE_TARGET_INVALID)
    ors, args = [], [pi]
    if nos:
        ors.append(f"i.bill_no IN ({marks(len(nos))})")
        args += nos
    for no, seq in keys:
        # 物料行：生成的号按号池单据序号，导入的号按导入记录的当前行号
        ors.append(f"(i.bill_no = %s AND (i.bill_seq = %s OR {_IMPORT_ON_LINE}))")
        args += [no, seq, seq]
    desc = " ".join(nos + [f"{k[0]}/{k[1]}" for k in keys])
    return "i.pi_no = %s AND (" + " OR ".join(ors) + ")", args, desc


def _by_sn(pi: str, sn: str) -> tuple[dict, int]:
    """按完整 SN 找本 PI 下的号：先按第一 SN（号池），没有时按第二 SN（双 SN，2026-12-28）。返回（号池的这一行，
    SLOT1 / SLOT2）；按第二 SN 找到时另带 s2_pi、s2_prefix、s2_seq（第二 SN 的流水归属 PI、前缀、十进制流水）。"""
    row = db.one("SELECT * FROM sn_item WHERE sn = %s AND pi_no = %s", sn, pi)
    if row is not None:
        return row, rules.SLOT1
    row = db.one(
        "SELECT i.*, s.seq_pi_no s2_pi, s.seq_prefix s2_prefix, s.seq_dec s2_seq FROM sn_item_sub s "
        "JOIN sn_item i ON i.id = s.item_id WHERE s.sn2 = %s AND i.pi_no = %s",
        sn,
        pi,
    )
    if row is None:
        raise biz(ErrorCode.DELETE_SN_NOT_FOUND, pi=pi, sn=sn)
    return row, rules.SLOT2


def import_scope(import_no: str, bills: list[str]) -> tuple[str, list]:
    """导入页整单删除的范围：导入单 import_no 里还在原单上的号（号池现在的单据 = 导入时的单据，同单据换行、转组织的
    也算；转到别的单据的不算）。bills 为导入单涉及的单据（走号池的 gen_bill_no 索引）。"""
    nos = sorted(set(bills)) or [""]
    return (
        f"i.gen_bill_no IN ({marks(len(nos))}) AND i.origin = 'IMPORT' AND i.gen_batch = %s "
        "AND i.bill_no = i.gen_bill_no",
        [*nos, import_no],
    )


def _prefix_after(where: str, args: list, prefixes: list[str]) -> list[dict]:
    """删掉范围内的号之后各前缀的最大号：只列会退回的前缀（删的是前缀最后一段）。
    new_last = 前缀里范围外现存号的最大流水（没有为 0），next_seq 为下次默认生成的起号。"""
    out = []
    for p in sorted(x for x in prefixes if x):
        last = rules.prefix_last(p)
        keep = int(
            db.scalar(
                "SELECT COALESCE(MAX(i.seq_dec), 0) FROM sn_item i "
                f"WHERE i.seq_prefix = %s AND NOT IFNULL(({where}), FALSE)",
                p,
                *args,
            )
            or 0
        )
        if keep < last:
            out.append({"prefix": p, "last_seq": last, "new_last": keep, "next_seq": keep + 1})
    return out


def _prefix2_after(where: str, args: list, prefixes: list[str]) -> list[dict]:
    """双 SN：删掉范围内的号（连同它们的第二 SN）之后各第二前缀的最大号（同 _prefix_after，只列会退回的）。"""
    out = []
    for p in sorted(x for x in prefixes if x):
        last = rules.prefix_last(p)
        keep = int(
            db.scalar(
                "SELECT COALESCE(MAX(s.seq_dec), 0) FROM sn_item_sub s JOIN sn_item i ON i.id = s.item_id "
                f"WHERE s.seq_prefix = %s AND NOT IFNULL(({where}), FALSE)",
                p,
                *args,
            )
            or 0
        )
        if keep < last:
            out.append({"prefix": p, "last_seq": last, "new_last": keep, "next_seq": keep + 1})
    return out


def _prefixes2(where: str, args: list) -> list[str]:
    """范围内的号的第二 SN 所在的第二前缀（单 SN 的号没有；导入的第二 SN 前缀为空串，不算）。"""
    return db.column(
        "SELECT DISTINCT s.seq_prefix FROM sn_item_sub s JOIN sn_item i ON i.id = s.item_id "
        f"WHERE {where} AND s.seq_prefix <> ''",
        *args,
    )


def _seq_pis(where: str, args: list) -> list[str]:
    """范围内生成的号的流水归属 PI（导入的号没有流水归属 PI）。"""
    return db.column(f"SELECT DISTINCT i.seq_pi_no FROM sn_item i WHERE {where} AND i.origin = 'GEN'", *args)


def _import_pis(where: str, args: list) -> list[str]:
    """范围内导入的号的导入记录 PI（额度所在：删后额度退回导入时的物料行）。"""
    return db.column(
        f"SELECT DISTINCT im.pi_no FROM {_FROM} WHERE {where} AND i.origin = 'IMPORT' AND im.pi_no IS NOT NULL", *args
    )


def _cur_pis(where: str, args: list) -> list[str]:
    """范围内的号现在挂的 PI。"""
    return db.column(f"SELECT DISTINCT i.pi_no FROM sn_item i WHERE {where}", *args)


def _prefixes(where: str, args: list) -> list[str]:
    return db.column(
        f"SELECT DISTINCT i.seq_prefix FROM sn_item i WHERE {where} AND i.seq_prefix IS NOT NULL "
        "AND i.seq_prefix <> ''",
        *args,
    )


def _deleting(where: str, args: list) -> dict[int, dict[str, int]]:
    """范围内生成的号按生成单据的枚数（第一 SN；第二 SN 另数带生成的第二 SN 的号）：删号后号删光自动解除登记用。"""
    one = {
        r["b"]: int(r["n"])
        for r in db.all(
            f"SELECT i.gen_bill_no b, COUNT(*) n FROM sn_item i WHERE {where} AND i.origin = 'GEN' "
            "GROUP BY i.gen_bill_no",
            *args,
        )
    }
    two = {
        r["b"]: int(r["n"])
        for r in db.all(
            "SELECT i.gen_bill_no b, COUNT(*) n FROM sn_item i JOIN sn_item_sub x ON x.item_id = i.id "
            f"WHERE {where} AND i.origin = 'GEN' AND x.seq_prefix <> '' GROUP BY i.gen_bill_no",
            *args,
        )
    }
    return {rules.SLOT1: one, rules.SLOT2: two}


def _summary(where: str, args: list) -> dict:
    """范围内的号：枚数、各状态枚数、导入的枚数、涉及的生产组织、物料行、要作废的批次、转入号（流水属别的 PI）枚数。"""
    by_status = {
        r["status"]: int(r["n"])
        for r in db.all(f"SELECT i.status, COUNT(*) n FROM sn_item i WHERE {where} GROUP BY i.status", *args)
    }
    rows = db.all(
        f"SELECT i.bill_no, {_SEQ} seq, MIN(i.material_code) material_code, COUNT(*) n, "
        f"SUM(i.origin = 'IMPORT') imp, {util.sn_min('i.sn')} a, {util.sn_max('i.sn')} b "
        f"FROM {_FROM} WHERE {where} GROUP BY i.bill_no, {_SEQ} ORDER BY i.bill_no, seq",
        *args,
    )
    lines = [
        {
            "bill_no": r["bill_no"],
            "seq": int(r["seq"]),
            "material_code": r["material_code"],
            "qty": int(r["n"]),
            "start_sn": r["a"],
            "end_sn": r["b"],
        }
        for r in rows
    ]
    batches = db.column(
        "SELECT DISTINCT i.delivery_batch_no FROM sn_item i "
        "JOIN sn_delivery_batch b ON b.batch_no = i.delivery_batch_no "
        f"WHERE {where} AND i.status = 'TO_PUSH' AND b.result IN ('UNCONFIRMED','FAILED') "
        "ORDER BY i.delivery_batch_no",
        *args,
    )
    orgs = sorted(
        {r for r in db.column(f"SELECT DISTINCT i.factory_code FROM sn_item i WHERE {where}", *args) if r}
        | orders.bill_orgs(
            db.column(f"SELECT DISTINCT i.bill_no FROM sn_item i WHERE {where} AND i.factory_code IS NULL", *args)
        )
    )
    prefixes = _prefixes(where, args)
    prefixes2 = _prefixes2(where, args)
    return {
        "qty": sum(by_status.values()),
        "by_status": by_status,
        # 其中 SN 导入的号的枚数
        "imported": sum(int(r["imp"] or 0) for r in rows),
        "orgs": [o for o in orgs if o != "-"],
        "lines": lines,
        "batches": batches,
        "seq_pis": sorted(_seq_pis(where, args)),
        "import_pis": sorted(_import_pis(where, args)),
        "pis": sorted(_cur_pis(where, args)),
        "prefixes": sorted(prefixes),
        # 删后前缀最大号会退回的前缀（删的是前缀最后一段）：确认框提示「最大号从 X 退回到 Y，下次从 Y+1 生成」
        "prefix_rollback": _prefix_after(where, args, prefixes),
        # 双 SN：第二 SN 随号一起删除；第二前缀与删后会退回的第二前缀最大号（单 SN 时为空）
        "prefixes2": sorted(prefixes2),
        "prefix_rollback2": _prefix2_after(where, args, prefixes2),
        "transferred_in": db.count(
            f"SELECT COUNT(*) FROM sn_item i WHERE {where} AND i.origin = 'GEN' AND i.seq_pi_no <> i.pi_no", *args
        ),
    }


def _unbind_plan(where: str, args: list, s: dict, pis=()) -> list[dict]:
    """删后号已删光、自动解除的登记（2026-12-28，见 rules.unbind_on_delete）：单据规则、PI 默认规则，第一、第二 SN
    各按自己的号。只解除登记在拿了 PI 操作锁的 PI 下的：调用方的 PI（pis）与号涉及的 PI（s 为 _summary，同 _execute）。
    删号确认框提示「删后将解除」；删号事务里删号之前在锁内再算一次。"""
    held = {p for p in (*pis, *s["seq_pis"], *s["import_pis"], *s["pis"]) if p}
    return rules.unbind_on_delete(_deleting(where, args), held)


def preview(
    cu: CurrentUser,
    pi_in: str | None,
    bills: list[str] | None = None,
    lines: list[dict] | None = None,
    start_sn: str | None = None,
    end_sn: str | None = None,
) -> dict:
    """删号确认框：要删的枚数、各状态枚数、其中导入的枚数（imported）、涉及的生产组织与物料行、要作废重建的交付批次、
    删后前缀最大号会退回的前缀（prefix_rollback）；本 PI 当前的空号段。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    where, args, desc = _target(pi, bills, lines, start_sn, end_sn)
    s = _summary(where, args)
    if s["orgs"]:
        cu.check_write(*s["orgs"])
    unbind = _unbind_view(_unbind_plan(where, args, s, {pi}))
    return {"pi_no": pi, "scope_text": desc, **s, "unbind": unbind, "gaps": generate.gaps_of(pi)}


def _unbind_view(xs: list[dict]) -> list[dict]:
    """确认框里的自动解除（不带判断用的单据清单）。"""
    return [{k: v for k, v in x.items() if k != "bills"} for x in xs]


def delete(
    cu: CurrentUser,
    pi_in: str | None,
    bills: list[str] | None = None,
    lines: list[dict] | None = None,
    start_sn: str | None = None,
    end_sn: str | None = None,
    reason_in: str | None = None,
) -> dict:
    """删号：见模块说明。在一个事务里完成；返回删除单号、枚数、各物料行枚数、作废与重建的批次、前缀最大号的退回
    （prefix_rollback）、删后的空号段。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    reason = _reason(reason_in, DEFAULT_REASON)
    where, args, desc = _target(pi, bills, lines, start_sn, end_sn)
    out = _execute(cu, where, args, {pi}, desc, reason, audit.SN_DELETE)
    return {"pi_no": pi, **out, "gaps": generate.gaps_of(pi)}


def preview_import(cu: CurrentUser, import_no: str, bills: list[str]) -> dict:
    """导入页整单删除确认框：导入单里还在原单上的号（见 import_scope）的枚数、各状态枚数、涉及的 PI、单据与生产组织、
    要作废重建的交付批次。"""
    where, args = import_scope(import_no, bills)
    s = _summary(where, args)
    if s["orgs"]:
        cu.check_write(*s["orgs"])
    return {**s, "unbind": _unbind_view(_unbind_plan(where, args, s))}


def delete_import(cu: CurrentUser, import_no: str, bills: list[str], reason_in: str | None = None) -> dict:
    """导入页整单删除：导入单里还在原单上的号（状态不限）按删号一样删除（存档、作废批次、导入记录标为已删除）；
    转到别的单据的号不删。没有可删的号报 IMPORT_NOT_FOUND（导入页已不显示这个导入单）。"""
    reason = _reason(reason_in, IMPORT_REASON)
    where, args = import_scope(import_no, bills)
    return _execute(
        cu,
        where,
        args,
        set(),
        f"import={import_no}",
        reason,
        audit.SN_IMPORT_DELETE,
        import_no=import_no,
    )


def _reason(reason_in: str | None, default: str) -> str:
    reason = util.trim(reason_in) or default
    if len(reason) > 500:
        raise biz(ErrorCode.REASON_REQUIRED)
    return reason


def _execute(
    cu: CurrentUser,
    where: str,
    args: list,
    pis: set[str],
    desc: str,
    reason: str,
    action: str,
    import_no: str | None = None,
) -> dict:
    """删除范围内的号（生成页删号与导入页整单删除共用）。pis 为调用方的 PI（生成页的 PI）；另锁号现在挂的 PI、
    生成的号的流水归属 PI、导入的号的导入记录 PI。import_no 给出时为整单删除：审计记导入单号，
    没有号报 IMPORT_NOT_FOUND。"""
    seq_pis = set(_seq_pis(where, args))
    import_pis = set(_import_pis(where, args))
    cur_pis = set(_cur_pis(where, args))
    prefixes = set(_prefixes(where, args))
    prefixes2 = set(_prefixes2(where, args))
    voided: list[tuple[dict, set[str]]] = []
    rebuilt: list[str] = []
    held = {p for p in (*pis, *seq_pis, *import_pis, *cur_pis) if p}
    if import_no and not cur_pis:
        raise biz(ErrorCode.IMPORT_NOT_FOUND, import_no=import_no)
    with locks.with_pi_lock(*sorted(held)), db.tx():
        if db.exists(
            f"SELECT EXISTS(SELECT 1 FROM sn_gen_job WHERE running_pi IN ({marks(len(held))}))", *sorted(held)
        ):
            raise biz(ErrorCode.GEN_BUSY, pi="、".join(sorted(held)))
        # 前缀锁在锁号之前拿（与生成同序）：之后同前缀别的 PI 的生成等本次提交，退回最大号时读到的是全部已提交的号
        locks.hold_prefixes(prefixes | prefixes2)
        s = _summary(where, args)
        if not s["qty"]:
            if import_no:
                raise biz(ErrorCode.IMPORT_NOT_FOUND, import_no=import_no)
            raise biz(ErrorCode.DELETE_NOTHING)
        if (
            not {*s["seq_pis"], *s["import_pis"], *s["pis"]} <= held
            or not set(s["prefixes"]) <= prefixes
            or not set(s["prefixes2"]) <= prefixes2
        ):
            raise biz(ErrorCode.CONFLICT_RETRY)
        if s["orgs"]:
            cu.check_write(*s["orgs"])
        # 号删光后自动解除的登记：删号之前在锁内算好（号删掉之后再确认一次，见 rules.apply_unbind_on_delete）
        unbind = _unbind_plan(where, args, s, held)
        # 先锁批次再锁号（与回执确认的加锁顺序一致）。加锁后再看一次结果：上面读出之后、加锁之前这一批可能刚收到
        # MES 回执确认（号已是已推送、MES 已持有），已确认的批次不作废
        batches = [
            b
            for b in (delivery.must_batch(no, lock=True) for no in s["batches"])
            if b["result"] in ("UNCONFIRMED", "FAILED")
        ]
        ids = db.column(f"SELECT i.id FROM sn_item i WHERE {where} ORDER BY i.seq_pi_no, i.seq_dec FOR UPDATE", *args)
        # 导入的号的导入记录（号池 seq_dec 即导入记录 id）：删后标为已删除、导入页不再显示；
        # 删时已不在导入时的物料行（转到别的单据或别的行）的另标 deleted_away，额度仍占导入时的物料行（不退回）
        import_ids = db.column(f"SELECT i.seq_dec FROM sn_item i WHERE {where} AND i.origin = 'IMPORT'", *args)
        away_ids = set(
            db.column(
                f"SELECT i.seq_dec FROM {_FROM} WHERE {where} AND i.origin = 'IMPORT' "
                "AND (i.bill_no <> im.bill_no OR im.cur_bill_seq <> im.bill_seq)",
                *args,
            )
        )
        now = util.now()
        del_no = util.next_id("D")
        per_line = db.all(
            f"SELECT i.pi_no, i.bill_no, {_SEQ} seq, COUNT(*) n, {util.sn_min('i.sn')} first_sn, "
            f"{util.sn_max('i.sn')} last_sn, MIN(i.factory_code) f, COUNT(DISTINCT COALESCE(i.factory_code, '')) nf, "
            f"GROUP_CONCAT(DISTINCT i.status) st, SUM(i.origin = 'IMPORT') imp FROM {_FROM} WHERE {where} "
            f"GROUP BY i.pi_no, i.bill_no, {_SEQ}",
            *args,
        )
        # 生成的号的计数（sn_line_count，按号现在挂的物料行）；导入的号不记在这里。
        # own = 其中还在出生行（生成单据、生成序号）上的枚数：只有这些退额度；转到别的单据或别的行的号删掉时
        # 只减所在行的已生成、已分配，所在行与出生行的额度都不变（转移不退额度）
        per_gen_line = db.all(
            "SELECT i.bill_no, i.bill_seq, COUNT(*) n, SUM(i.status <> 'PENDING_ALLOC') a, "
            "SUM(i.bill_no = i.gen_bill_no AND i.bill_seq = i.gen_bill_seq) own FROM sn_item i "
            f"WHERE {where} AND i.origin = 'GEN' GROUP BY i.bill_no, i.bill_seq",
            *args,
        )
        per_pi = db.all(
            f"SELECT i.seq_pi_no, COUNT(*) n FROM sn_item i WHERE {where} AND i.origin = 'GEN' GROUP BY i.seq_pi_no",
            *args,
        )
        bill_stats.touch_ids(ids)
        for i in range(0, len(ids), CHUNK):
            part = ids[i : i + CHUNK]
            # 全公司 SN 唯一登记随号（及第二 SN）一起移除（之后可以重新生成 / 导入同样的号）
            registry.remove_items(part)
            db.exec(
                f"INSERT INTO sn_item_deleted({_ARCHIVE_COLS}, del_no, deleted_by, deleted_at, reason) "
                f"SELECT {_ARCHIVE_COLS}, %s, %s, %s, %s FROM sn_item WHERE id IN ({marks(len(part))})",
                del_no,
                cu.emp_no,
                now,
                reason,
                *part,
            )
            # 双 SN：第二 SN 随号一起删除并存档（同一删除单号；生成的与导入的第二 SN 都在 sn_item_sub）
            db.exec(
                f"INSERT INTO sn_item_sub_deleted({_SUB_COLS}, del_no, deleted_by, deleted_at) "
                f"SELECT {_SUB_COLS}, %s, %s, %s FROM sn_item_sub WHERE item_id IN ({marks(len(part))})",
                del_no,
                cu.emp_no,
                now,
                *part,
            )
            db.exec(f"DELETE FROM sn_item_sub WHERE item_id IN ({marks(len(part))})", *part)
            db.exec(f"DELETE FROM sn_item WHERE id IN ({marks(len(part))})", *part)
        for i in range(0, len(import_ids), CHUNK):
            part = import_ids[i : i + CHUNK]
            db.exec(
                "UPDATE sn_import_item SET deleted_by = %s, deleted_at = %s "
                f"WHERE id IN ({marks(len(part))}) AND deleted_at IS NULL",
                cu.emp_no,
                now,
                *part,
            )
        away = sorted(away_ids)
        for i in range(0, len(away), CHUNK):
            part = away[i : i + CHUNK]
            db.exec(f"UPDATE sn_import_item SET deleted_away = 1 WHERE id IN ({marks(len(part))})", *part)
        for r in per_gen_line:
            n, a, own = int(r["n"]), int(r["a"] or 0), int(r["own"] or 0)
            # 已生成、已分配按号现在挂的物料行减；额度只退还在出生行上的号（own，此时现住址即出生行）
            db.exec(
                "UPDATE sn_line_count SET gen_count = GREATEST(gen_count - %s, 0), "
                "alloc_count = GREATEST(alloc_count - %s, 0), own_generated = GREATEST(own_generated - %s, 0), "
                "updated_at = %s WHERE bill_no = %s AND seq = %s",
                n,
                a,
                own,
                now,
                r["bill_no"],
                r["bill_seq"],
            )
        for r in per_pi:
            db.exec(
                "UPDATE sn_pi_counter SET generated_qty = GREATEST(generated_qty - %s, 0), updated_at = %s "
                "WHERE pi_no = %s",
                int(r["n"]),
                now,
                r["seq_pi_no"],
            )
        # 前缀最大号按删后现存的号退回（只降不升）：删的是前缀最后一段时尾部不留空号段，下次接着生成
        for x in s["prefix_rollback"]:
            db.exec(
                "UPDATE sn_prefix_counter SET last_seq_dec = LEAST(last_seq_dec, "
                "(SELECT COALESCE(MAX(seq_dec), 0) FROM sn_item WHERE seq_prefix = %s)), updated_at = %s "
                "WHERE prefix = %s",
                x["prefix"],
                now,
                x["prefix"],
            )
        for x in s["prefix_rollback2"]:
            db.exec(
                "UPDATE sn_prefix_counter SET last_seq_dec = LEAST(last_seq_dec, "
                "(SELECT COALESCE(MAX(seq_dec), 0) FROM sn_item_sub WHERE seq_prefix = %s)), updated_at = %s "
                "WHERE prefix = %s",
                x["prefix"],
                now,
                x["prefix"],
            )
        # 流水归属 PI 自己生成到的最大号（统计用）同样按该 PI 现存号的最大流水退回
        for r in per_pi:
            db.exec(
                "UPDATE sn_pi_counter SET last_seq_dec = LEAST(last_seq_dec, "
                "(SELECT COALESCE(MAX(seq_dec), 0) FROM sn_item WHERE seq_pi_no = %s AND origin = 'GEN')), "
                "updated_at = %s WHERE pi_no = %s",
                r["seq_pi_no"],
                now,
                r["seq_pi_no"],
            )
        rollback = ";".join(
            f"{x['prefix']}:{x['last_seq']}->{x['new_last']}" for x in s["prefix_rollback"] + s["prefix_rollback2"]
        )
        # 号已删光的单据规则、PI 默认规则自动解除（规则与版本留在规则库）
        unbound = rules.apply_unbind_on_delete(cu, unbind, del_no)
        bills_hit = {r["bill_no"] for r in per_line}
        changes.refresh_items(bills_hit)
        why = f"删除 SN（{del_no}）：{reason}"
        for b in batches:
            nb, bill_set = delivery.void_in_tx(cu, b, util.cut(why, 500), del_no)
            voided.append((b, bill_set))
            rebuilt += [x["batch_no"] for x in nb]
        for r in sorted(per_line, key=lambda x: (x["pi_no"], x["bill_no"], int(x["seq"]))):
            st = r["st"] or ""
            imp = int(r["imp"] or 0)
            audit.record(
                cu,
                audit.entry(action)
                .factory(r["f"] if int(r["nf"]) == 1 else None)
                .pi(r["pi_no"])
                .bill(r["bill_no"])
                .range(r["first_sn"], r["last_sn"])
                .count(int(r["n"]))
                .status(st if "," not in st else None, None)
                .batch(import_no or del_no)
                .why(reason)
                .info(
                    f"seq={r['seq']} statuses={st} scope={util.cut(desc, 200)}"
                    + (f" del_no={del_no}" if import_no else "")
                    + (f" imported={imp}" if imp else "")
                    + (f" prefix_last={util.cut(rollback, 200)}" if rollback else "")
                ),
            )
    for b, bill_set in voided:
        delivery.after_void(cu, b, bill_set)
    lines = sorted(per_line, key=lambda x: (x["pi_no"], x["bill_no"], int(x["seq"])))
    return {
        "del_no": del_no,
        "qty": len(ids),
        "imported": len(import_ids),
        "lines": [{"bill_no": r["bill_no"], "seq": int(r["seq"]), "qty": int(r["n"])} for r in lines],
        "bills": len({r["bill_no"] for r in lines}),
        "voided": [b["batch_no"] for b, _ in voided],
        "rebuilt": rebuilt,
        "prefix_rollback": s["prefix_rollback"],
        "prefix_rollback2": s["prefix_rollback2"],
        # 号已删光、自动解除的登记：[{slot, pi_no, bill_no（PI 默认规则为空）, prefix, rule_id}]
        "unbound": unbound,
    }


def deleted(pi_in: str | None, limit: int = 200, facs: tuple[str, ...] | None = None) -> list[dict]:
    """删号记录（新的在前）：每次删除一行，删除单号、枚数、起止号、原因、操作人与时间。
    facs = 授权范围（None = 全部，系统管理员）：只算范围内的号（删除时号上的组织；待分配的按所在单据的组织，
    与 SN 查询同一口径），范围内一枚都没有的删除单不列出。
    双 SN 另给第二 SN 的起止号 start_sn2 / end_sn2（同一口径；没有第二 SN 为 None，2026-12-28）。"""
    pi = util.trim(pi_in)
    fsql, fargs = factories.item_scope_sql(facs)
    rows = db.all(
        f"SELECT del_no, {util.sn_min()} start_sn, {util.sn_max()} end_sn, COUNT(*) qty, MIN(deleted_by) deleted_by, "
        "MIN(deleted_at) deleted_at, MIN(reason) reason, GROUP_CONCAT(DISTINCT bill_no ORDER BY bill_no) bills "
        f"FROM sn_item_deleted WHERE pi_no = %s{fsql} "
        "GROUP BY del_no ORDER BY MIN(deleted_at) DESC, del_no DESC LIMIT %s",
        pi,
        *fargs,
        min(max(limit, 1), 500),
    )
    nos = [r["del_no"] for r in rows]
    dsql, dargs = factories.item_scope_sql(facs, "d.")
    subs = (
        {
            r["del_no"]: r
            for r in db.all(
                f"SELECT x.del_no, {util.sn_min('x.sn2')} a2, {util.sn_max('x.sn2')} b2 FROM sn_item_sub_deleted x "
                f"JOIN sn_item_deleted d ON d.id = x.item_id WHERE x.del_no IN ({marks(len(nos))}) AND d.pi_no = %s"
                f"{dsql} GROUP BY x.del_no",
                *nos,
                pi,
                *dargs,
            )
        }
        if nos
        else {}
    )
    return [
        {
            "del_no": r["del_no"],
            "start_sn": r["start_sn"],
            "end_sn": r["end_sn"],
            "start_sn2": (subs.get(r["del_no"]) or {}).get("a2"),
            "end_sn2": (subs.get(r["del_no"]) or {}).get("b2"),
            "qty": int(r["qty"]),
            "bills": (r["bills"] or "").split(","),
            "deleted_by": r["deleted_by"],
            "deleted_at": util.fmt(r["deleted_at"]),
            "reason": r["reason"],
        }
        for r in rows
    ]
