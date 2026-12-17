"""托号登记（登记管理，2026-12-17）：按装托单登记托号、托上的箱号段、托盘尺寸 / 材质 / 重量。
计算规则（托号连续、拆托、箱数、托盘总重、体积、托号显示）见 pallet_calc；这里只管读写库。

- 装托单是托号的编号范围（一次出货 / 一个托号组），可装多个生产单、多个 PI；托号从起始托号起连续，
  新加的托默认接在最后，也可插在某个托号之后（后面的托号顺延）。删托默认后面的托号前移、保持连续（也可留空号）；
  可把一托挪到别的位置、一键重排为连续托号。改起始托号时全部托按顺序重新编号。
- 一托一段或多段箱号（混装、跨生产单 / PI）；箱数由号段算出；托盘总重 = Σ（单箱毛重 × 箱数）+ 托盘自重，另可填实称总重。
- 灵活录入：按每托箱数自动拆托（预览后生成）、手工加托、从 Excel 粘贴（页面拆好后批量新增，可先预览）、
  复制一托（箱号段顺延，续装）、勾选多托改同一列、批量删除；新增前都可 dry_run 预览，不写库。
- 并发：所有写操作在事务里先锁装托单行（FOR UPDATE），同一装托单串行；唯一键 (group_id, pallet_no) 是最后一道闸。
  调整托号时先把要动的托整体挪到大号段（+ OFFSET）再写回，不撞唯一键。
  装托单设置、每托都带版本号（ver），两人同时改时后提交的被拒绝。批量新增带幂等键：重复提交返回原来的托。
- 已结单的装托单只读；只能删除没有托的装托单。
  所有页面账户都可查看、登记（不按授权组织过滤，同 SN号登记、0832箱号登记）；
  记录人取登录账户。每次写都留操作痕迹（sn_audit，与写入同一事务）。与号池、MES 接口无关：不读写 SN 的表。
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate, marks
from app.modules.report.services import pallet_calc as calc
from app.platform import audit, files

OPEN, CLOSED = 1, 0
#: 调整托号时的临时偏移（大于托号上限，挪过去不会与现有托号相撞）
OFFSET = 1_000_000
#: 托号的上限（留了空号时托号可能大于托数；须远小于 OFFSET）
NO_LIMIT = 100_000
IDEM_MAX = 64
MAX_LINES = 50
QTY_MAX = 9_999_999
BATCH_MAX = 2000
COPY_MAX = 200
#: 总览最多列出多少张装托单（按最后修改从新到旧）
OVERVIEW_MAX = 1000
#: 文字字段的长度上限（与表结构一致）
LEN = {
    "group_no": 64,
    "customer_code": 32,
    "remark": 255,
    "size_text": 32,
    "material": 32,
    "line_text": 64,
    "order_no": 64,
    "pi_no": 64,
    "box": 32,
    "item_text": 32,
}
#: 材质下拉的常用值（可自由填写）
MATERIALS = ("IPPC熏蒸托盘", "实木托盘", "胶合板托盘", "塑料托盘", "纸托盘")
#: 可批量修改的列
BATCH_KEYS = ("size_text", "material", "tare_kg", "gross_kg", "line_text", "fill_date", "remark")

EXPORT_HEADERS = [
    "装托单",
    "客户",
    "托号",
    "托号显示",
    "生产单号",
    "生产PI",
    "箱号",
    "项数",
    "箱数",
    "数量",
    "单箱毛重(kg)",
    "托盘尺寸(cm)",
    "体积(m³)",
    "托盘材质",
    "托盘自重(kg)",
    "计算总重(kg)",
    "实称总重(kg)",
    "托盘总重(kg)",
    "包装线别",
    "记录人",
    "记录日期",
    "备注",
    "状态",
]


# ================================================================== 校验与整理


def _text(v: object, key: str) -> str:
    s = util.trim(None if v is None else str(v))
    if len(s) > LEN[key]:
        raise biz(ErrorCode.REPORT_PLT_TEXT_LONG, value=util.cut(s, 20) + "…", max=LEN[key])
    return s


def _kg(v: object) -> Decimal | None:
    try:
        return calc.kg(v)
    except ValueError:
        raise biz(ErrorCode.REPORT_PLT_KG, value=util.cut(str(v), 20)) from None


def _int(v: object, lo: int, hi: int) -> int | None:
    """整数 lo～hi；空为 None；其他返回 -1（调用方报各自的错误码）。"""
    s = "" if v is None or isinstance(v, bool) else str(v).strip()
    if s == "":
        return None
    if not re.fullmatch(r"[0-9]{1,9}", s) or not lo <= int(s) <= hi:
        return -1
    return int(s)


def _date(v: object) -> date | None:
    s = util.trim(None if v is None else str(v))
    if not s:
        return None
    try:
        d = date.fromisoformat(s)
    except ValueError:
        raise biz(ErrorCode.REPORT_PLT_DATE) from None
    if not 2000 <= d.year <= 2100:
        raise biz(ErrorCode.REPORT_PLT_DATE)
    return d


def _idem(v: object) -> str:
    s = util.trim(None if v is None else str(v))
    if not s or len(s) > IDEM_MAX or not re.fullmatch(r"[A-Za-z0-9_.-]+", s):
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    return s


def _box_text(v: object) -> str:
    s = _text(v, "box")
    return s.upper() if calc.parse_box(s) else s


def norm_line(raw: dict, row: str) -> dict:
    """一段箱号：起始里写了「01-20」时拆成起止；箱数由号段算出（算不出用填的箱数）；数量、单箱毛重可空。"""
    a, b = util.trim(raw.get("box_from")), util.trim(raw.get("box_to"))
    if not b:
        a, b = calc.split_range_text(a)
    a, b = _box_text(a), _box_text(b)
    if b == a:
        b = ""
    n = calc.box_count(a, b)
    if n is None or not a:
        n = _int(raw.get("box_count"), 1, calc.MAX_BOXES)
        if n is None or n < 0:
            raise biz(ErrorCode.REPORT_PLT_LINE_BOXES, row=row, range=calc.range_text(a, b) or "—", max=calc.MAX_BOXES)
    qty = _int(raw.get("qty"), 0, QTY_MAX)
    if qty is not None and qty < 0:
        raise biz(ErrorCode.REPORT_PLT_LINE_QTY, row=row, max=QTY_MAX)
    return {
        "order_no": _text(raw.get("order_no"), "order_no"),
        "pi_no": _text(raw.get("pi_no"), "pi_no").upper(),
        "box_from": a,
        "box_to": b,
        "box_count": n,
        "item_text": _text(raw.get("item_text"), "item_text"),
        "qty": qty,
        "box_kg": _kg(raw.get("box_kg")),
    }


def norm_pallet(raw: dict, idx: int | None = None) -> dict:
    """一托：托盘信息 + 箱号段（最多 MAX_LINES 段，全空的段跳过）。idx 为批量里的第几托（错误提示里写「托-段」）。"""
    lines_in = [x for x in (raw.get("lines") or []) if any(util.trim(str(v)) for v in x.values() if v is not None)]
    if len(lines_in) > MAX_LINES:
        raise biz(ErrorCode.REPORT_PLT_LINE_TOO_MANY, max=MAX_LINES)
    lines = [norm_line(x, f"{idx}-{i}" if idx else str(i)) for i, x in enumerate(lines_in, 1)]
    return {
        "size_text": _text(calc.norm_size(raw.get("size_text")), "size_text"),
        "material": _text(raw.get("material"), "material"),
        "tare_kg": _kg(raw.get("tare_kg")),
        "gross_kg": _kg(raw.get("gross_kg")),
        "line_text": _text(raw.get("line_text"), "line_text"),
        "fill_date": _date(raw.get("fill_date")),
        "remark": _text(raw.get("remark"), "remark"),
        "lines": lines,
    }


def _group_fields(body: dict) -> dict:
    no = _text(body.get("group_no"), "group_no")
    if not no:
        raise biz(ErrorCode.REPORT_PLT_GROUP_NO, max=LEN["group_no"])
    mode = util.trim(body.get("label_mode")) or calc.LABEL_PLAIN
    if mode not in calc.LABELS:
        raise biz(ErrorCode.REPORT_PLT_LABEL_MODE)
    start = _int(body.get("start_no"), 1, calc.MAX_PALLETS)
    if start is not None and start < 0:
        raise biz(ErrorCode.REPORT_PLT_START_NO, max=calc.MAX_PALLETS)
    plan = _int(body.get("plan_total"), 1, calc.MAX_PALLETS)
    if plan is not None and plan < 0:
        raise biz(ErrorCode.REPORT_PLT_PLAN_TOTAL, max=calc.MAX_PALLETS)
    return {
        "group_no": no,
        "customer_code": _text(body.get("customer_code"), "customer_code").upper(),
        "label_mode": mode,
        "start_no": start or 1,
        "plan_total": plan,
        "remark": _text(body.get("remark"), "remark"),
    }


# ================================================================== 读


def _group(gid: int, lock: bool = False) -> dict:
    g = db.one("SELECT * FROM rpt_plt_group WHERE id = %s" + (" FOR UPDATE" if lock else ""), gid)
    if g is None:
        raise biz(ErrorCode.REPORT_PLT_GROUP_NOT_FOUND)
    return g


def _pallets(gid: int) -> list[dict]:
    return db.all("SELECT * FROM rpt_plt_pallet WHERE group_id = %s ORDER BY pallet_no", gid)


def _lines(gid: int) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for r in db.all("SELECT * FROM rpt_plt_line WHERE group_id = %s ORDER BY pallet_id, seq", gid):
        out.setdefault(r["pallet_id"], []).append(r)
    return out


def _line_json(r: dict) -> dict:
    each = r["box_kg"]
    return {
        "seq": r.get("seq"),
        "order_no": r["order_no"],
        "pi_no": r["pi_no"],
        "box_from": r["box_from"],
        "box_to": r["box_to"],
        "range": calc.range_text(r["box_from"], r["box_to"]),
        "box_count": r["box_count"],
        "item_text": r["item_text"],
        "qty": r["qty"],
        "box_kg": calc.kg_num(each),
        "kg": calc.kg_num(each * r["box_count"]) if each is not None else None,
    }


def _pallet_json(p: dict, lines: list[dict], mode: str, total: int) -> dict:
    w = calc.weigh([(x["box_count"], x["box_kg"]) for x in lines], p["tare_kg"], p["gross_kg"])
    vol = calc.volume_m3(p["size_text"])
    return {
        "id": p.get("id"),
        "pallet_no": p["pallet_no"],
        "label": calc.label(mode, p["pallet_no"], total),
        "size_text": p["size_text"],
        "volume_m3": calc.kg_num(vol),
        "material": p["material"],
        "tare_kg": calc.kg_num(p["tare_kg"]),
        "gross_kg": calc.kg_num(p["gross_kg"]),
        "boxes_kg": calc.kg_num(w.boxes_kg),
        "calc_kg": calc.kg_num(w.calc_kg),
        "calc_complete": w.complete,
        "final_kg": calc.kg_num(w.final_kg),
        "diff_kg": calc.kg_num(w.diff_kg),
        "boxes": sum(x["box_count"] for x in lines),
        "qty": sum(x["qty"] or 0 for x in lines),
        "line_text": p["line_text"],
        "fill_date": p["fill_date"].isoformat() if p["fill_date"] else None,
        "remark": p["remark"],
        "ver": p.get("ver", 0),
        "created_by": p.get("created_by"),
        "created_name": p.get("created_name"),
        "created_at": util.fmt(p.get("created_at")),
        "updated_by": p.get("updated_by"),
        "updated_name": p.get("updated_name"),
        "updated_at": util.fmt(p.get("updated_at")),
        "lines": [_line_json(x) for x in lines],
    }


def _group_json(g: dict, stat: dict | None = None) -> dict:
    s = stat or {}
    max_no = int(s.get("max_no") or 0)
    count = int(s.get("pallets") or 0)
    return {
        "id": g["id"],
        "group_no": g["group_no"],
        "customer_code": g["customer_code"],
        "label_mode": g["label_mode"],
        "start_no": g["start_no"],
        "plan_total": g["plan_total"],
        "status": "open" if g["status"] == OPEN else "closed",
        "remark": g["remark"],
        "ver": g["ver"],
        "pallets": count,
        "max_no": max_no,
        "next_no": max(max_no, g["start_no"] - 1) + 1,
        "total": calc.total_of(max_no, g["plan_total"]),
        "boxes": int(s.get("boxes") or 0),
        "qty": int(s.get("qty") or 0),
        "kg": float(s["kg"]) if s.get("kg") is not None else 0.0,
        "kg_complete": count > 0 and not int(s.get("incomplete") or 0),
        "created_by": g["created_by"],
        "created_name": g["created_name"],
        "created_at": util.fmt(g["created_at"]),
        "updated_by": g["updated_by"],
        "updated_name": g["updated_name"],
        "updated_at": util.fmt(g["updated_at"]),
    }


#: 每张装托单的托数、最大托号、箱数、数量、托盘总重合计（实称优先，否则明细毛重 + 自重）、算不全重量的托数
_STATS = """
SELECT p.group_id, COUNT(*) AS pallets, MAX(p.pallet_no) AS max_no,
       SUM(COALESCE(l.boxes, 0)) AS boxes, SUM(COALESCE(l.qty, 0)) AS qty,
       SUM(COALESCE(p.gross_kg, COALESCE(l.kg, 0) + COALESCE(p.tare_kg, 0))) AS kg,
       SUM(CASE WHEN p.gross_kg IS NULL AND (l.n IS NULL OR l.missing > 0 OR p.tare_kg IS NULL) THEN 1 ELSE 0 END)
         AS incomplete
FROM rpt_plt_pallet p
LEFT JOIN (SELECT pallet_id, COUNT(*) AS n, SUM(box_count) AS boxes, SUM(qty) AS qty, SUM(box_count * box_kg) AS kg,
                  SUM(CASE WHEN box_kg IS NULL THEN 1 ELSE 0 END) AS missing
           FROM rpt_plt_line {where} GROUP BY pallet_id) l ON l.pallet_id = p.id
{pwhere}
GROUP BY p.group_id"""


def _stats(gids: list[int] | None = None) -> dict[int, dict]:
    if gids is not None and not gids:
        return {}
    if gids is None:
        sql = _STATS.format(where="", pwhere="")
        rows = db.all(sql)
    else:
        m = marks(len(gids))
        sql = _STATS.format(where=f"WHERE group_id IN ({m})", pwhere=f"WHERE p.group_id IN ({m})")
        rows = db.all(sql, *gids, *gids)
    return {r["group_id"]: r for r in rows}


def overview(kw: str | None = None, status: str | None = None) -> dict:
    """总览：装托单（最后修改的在前，最多 OVERVIEW_MAX 张），按装托单号 / 客户 / 托上的 PI、生产单号搜索；
    合计；材质下拉。"""
    sql, args = "SELECT * FROM rpt_plt_group g WHERE 1=1", []
    k = util.trim(kw)
    if k:
        like = util.like_any(k)
        sql += (
            " AND (g.group_no LIKE %s OR g.customer_code LIKE %s OR g.remark LIKE %s OR EXISTS ("
            "SELECT 1 FROM rpt_plt_line l WHERE l.group_id = g.id AND (l.pi_no LIKE %s OR l.order_no LIKE %s)))"
        )
        args += [like] * 5
    st = util.trim(status)
    if st in ("open", "closed"):
        sql += " AND g.status = %s"
        args.append(OPEN if st == "open" else CLOSED)
    rows = db.all(
        sql + " ORDER BY COALESCE(g.updated_at, g.created_at) DESC, g.id DESC LIMIT %s", *args, OVERVIEW_MAX + 1
    )
    truncated = len(rows) > OVERVIEW_MAX
    rows = rows[:OVERVIEW_MAX]
    stats = _stats([r["id"] for r in rows])
    items = [_group_json(r, stats.get(r["id"])) for r in rows]
    return {
        "items": items,
        "truncated": truncated,
        "stats": {
            "groups": len(items),
            "open": sum(1 for x in items if x["status"] == "open"),
            "pallets": sum(x["pallets"] for x in items),
            "boxes": sum(x["boxes"] for x in items),
        },
        "materials": list(MATERIALS),
        "limits": {
            "pallets": calc.MAX_PALLETS,
            "split": calc.MAX_SPLIT,
            "boxes": calc.MAX_BOXES,
            "lines": MAX_LINES,
            "copy": COPY_MAX,
            "batch": BATCH_MAX,
        },
    }


def _summary(g: dict, pallets: list[dict]) -> dict:
    """装托单汇总：托数、箱数、数量、托盘总重、体积；按生产单 + PI 的箱数 / 数量 / 托数；箱号段重叠；空托号。"""
    by: dict[tuple[str, str], dict] = {}
    seg: list[tuple[int, str, str, str | None, str | None]] = []
    for p in pallets:
        for x in p["lines"]:
            k = (x["order_no"], x["pi_no"])
            s = by.setdefault(k, {"order_no": k[0], "pi_no": k[1], "boxes": 0, "qty": 0, "pallets": set()})
            s["boxes"] += x["box_count"]
            s["qty"] += x["qty"] or 0
            s["pallets"].add(p["pallet_no"])
            seg.append((p["pallet_no"], x["order_no"], x["pi_no"], x["box_from"], x["box_to"]))
    nos = [p["pallet_no"] for p in pallets]
    have = set(nos)
    gaps = [n for n in range(g["start_no"], max(nos) + 1) if n not in have] if nos else []
    vols = [p["volume_m3"] for p in pallets if p["volume_m3"] is not None]
    finals = [p["final_kg"] for p in pallets]
    return {
        "pallets": len(pallets),
        "boxes": sum(p["boxes"] for p in pallets),
        "qty": sum(p["qty"] for p in pallets),
        "kg": round(sum(x for x in finals if x is not None), 3),
        "kg_complete": bool(pallets) and all(x is not None for x in finals),
        "volume_m3": round(sum(vols), 3),
        "volume_complete": len(vols) == len(pallets),
        "by_pi": [{**s, "pallets": len(s["pallets"])} for s in by.values()],
        "overlaps": calc.overlaps(seg),
        "gaps": gaps[:50],
        "gap_count": len(gaps),
    }


def detail(gid: int) -> dict:
    """一张装托单：设置与合计、全部托（按托号，带箱号段与计算结果）、汇总（按 PI、重叠、空号）。"""
    g = _group(gid)
    rows = _pallets(gid)
    lines = _lines(gid)
    max_no = rows[-1]["pallet_no"] if rows else 0
    total = calc.total_of(max_no, g["plan_total"])
    pallets = [_pallet_json(p, lines.get(p["id"], []), g["label_mode"], total) for p in rows]
    return {
        "group": _group_json(g, _stats([gid]).get(gid)),
        "pallets": pallets,
        "summary": _summary(g, pallets),
    }


# ================================================================== 写：装托单


def _who(cu: CurrentUser) -> tuple[str, str]:
    return cu.emp_no, util.cut(cu.name or "", 64) or ""


def _touch(cu: CurrentUser, gid: int) -> None:
    emp, name = _who(cu)
    db.exec(
        "UPDATE rpt_plt_group SET updated_by = %s, updated_name = %s, updated_at = %s WHERE id = %s",
        emp,
        name,
        util.now(),
        gid,
    )


def _entry(action: str, g: dict) -> audit.Entry:
    return audit.entry(action).bill(util.cut(g["group_no"], 64)).customer(g["customer_code"] or None)


def _open_group(gid: int) -> dict:
    g = _group(gid, lock=True)
    if g["status"] != OPEN:
        raise biz(ErrorCode.REPORT_PLT_GROUP_CLOSED, no=g["group_no"])
    return g


def create_group(cu: CurrentUser, body: dict) -> dict:
    f = _group_fields(body)
    emp, name = _who(cu)
    with db.tx():
        if db.exists("SELECT 1 FROM rpt_plt_group WHERE group_no = %s FOR UPDATE", f["group_no"]):
            raise biz(ErrorCode.REPORT_PLT_GROUP_EXISTS, no=f["group_no"])
        try:
            gid = db.insert(
                "INSERT INTO rpt_plt_group(group_no, customer_code, label_mode, start_no, plan_total, status, remark, "
                "created_by, created_name, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                f["group_no"],
                f["customer_code"],
                f["label_mode"],
                f["start_no"],
                f["plan_total"],
                OPEN,
                f["remark"],
                emp,
                name,
                util.now(),
            )
        except Exception as e:
            if is_duplicate(e):
                raise biz(ErrorCode.REPORT_PLT_GROUP_EXISTS, no=f["group_no"]) from None
            raise
        g = _group(gid)
        audit.record(
            cu,
            _entry(audit.REPORT_PLT_GROUP_CREATE, g).info(
                f"新建装托单 {g['group_no']}（{_mode_text(g)}，起始托号 {g['start_no']}）"
            ),
        )
    return _group_json(g)


def _mode_text(g: dict) -> str:
    if g["label_mode"] == calc.LABEL_TOTAL:
        return "序号/总托数" + (f"，计划 {g['plan_total']} 托" if g["plan_total"] else "")
    return "序号"


def update_group(cu: CurrentUser, gid: int, body: dict) -> dict:
    """改设置（核对 ver）；改起始托号时全部托按现有顺序重新编号（新起始、+1…）。已结单的只读。"""
    f = _group_fields(body)
    with db.tx():
        g = _open_group(gid)
        if body.get("ver") is not None and int(body["ver"]) != g["ver"]:
            raise biz(ErrorCode.REPORT_PLT_GROUP_CHANGED, no=g["group_no"])
        if f["group_no"] != g["group_no"] and db.exists(
            "SELECT 1 FROM rpt_plt_group WHERE group_no = %s AND id <> %s", f["group_no"], gid
        ):
            raise biz(ErrorCode.REPORT_PLT_GROUP_EXISTS, no=f["group_no"])
        rows = _pallets(gid)
        if rows and f["start_no"] - 1 + len(rows) > calc.MAX_PALLETS:
            raise biz(ErrorCode.REPORT_PLT_START_NO, max=calc.MAX_PALLETS - len(rows) + 1)
        renumbered = f["start_no"] != g["start_no"] and bool(rows)
        try:
            db.exec(
                "UPDATE rpt_plt_group SET group_no = %s, customer_code = %s, label_mode = %s, start_no = %s, "
                "plan_total = %s, remark = %s, ver = ver + 1 WHERE id = %s",
                f["group_no"],
                f["customer_code"],
                f["label_mode"],
                f["start_no"],
                f["plan_total"],
                f["remark"],
                gid,
            )
        except Exception as e:
            if is_duplicate(e):
                raise biz(ErrorCode.REPORT_PLT_GROUP_EXISTS, no=f["group_no"]) from None
            raise
        if renumbered:
            _renumber(gid, [r["id"] for r in rows], f["start_no"])
        _touch(cu, gid)
        new = _group(gid)
        changes = [
            f"{k} {g[k]!s} → {new[k]!s}"
            for k in ("group_no", "customer_code", "label_mode", "start_no", "plan_total", "remark")
            if g[k] != new[k]
        ]
        audit.record(
            cu,
            _entry(audit.REPORT_PLT_GROUP_UPDATE, new).info(
                f"修改装托单 {new['group_no']}："
                + ("；".join(changes) or "无变化")
                + (f"（{len(rows)} 托按新起始托号重新编号）" if renumbered else "")
            ),
        )
        out = _group_json(new, _stats([gid]).get(gid))
    return out


def set_status(cu: CurrentUser, gid: int, close: bool) -> dict:
    target = CLOSED if close else OPEN
    with db.tx():
        g = _group(gid, lock=True)
        if g["status"] != target:
            db.exec("UPDATE rpt_plt_group SET status = %s WHERE id = %s", target, gid)
            _touch(cu, gid)
            names = {OPEN: "进行中", CLOSED: "已结单"}
            n = db.count("SELECT COUNT(*) FROM rpt_plt_pallet WHERE group_id = %s", gid)
            audit.record(
                cu,
                _entry(audit.REPORT_PLT_GROUP_CLOSE if close else audit.REPORT_PLT_GROUP_REOPEN, g)
                .status(names[g["status"]], names[target])
                .count(n)
                .info(f"{g['group_no']} {names[g['status']]} → {names[target]}（{n} 托）"),
            )
        g = _group(gid)
    return _group_json(g, _stats([gid]).get(gid))


def delete_group(cu: CurrentUser, gid: int) -> dict:
    """只能删没有托的装托单（托先删掉；已打印的托号别删）。"""
    with db.tx():
        g = _group(gid, lock=True)
        n = db.count("SELECT COUNT(*) FROM rpt_plt_pallet WHERE group_id = %s", gid)
        if n:
            raise biz(ErrorCode.REPORT_PLT_GROUP_HAS_PALLETS, no=g["group_no"], n=n)
        db.exec("DELETE FROM rpt_plt_group WHERE id = %s", gid)
        audit.record(cu, _entry(audit.REPORT_PLT_GROUP_DELETE, g).info(f"删除装托单 {g['group_no']}"))
    return {"id": gid, "group_no": g["group_no"]}


# ================================================================== 写：托号调整


def _renumber(gid: int, ids: list[int], start: int, numbers: list[int] | None = None) -> None:
    """按 ids 的顺序给托编号：numbers 给定时依次用它（挪位置时保留原有空号），否则从 start 起连续。
    先把要改号的托挪到大号段再写回，不撞唯一键。"""
    nos = numbers if numbers is not None else list(range(start, start + len(ids)))
    cur = {r["id"]: r["pallet_no"] for r in db.all("SELECT id, pallet_no FROM rpt_plt_pallet WHERE group_id = %s", gid)}
    change = [(i, n) for i, n in zip(ids, nos, strict=True) if cur.get(i) != n]
    if not change:
        return
    m = marks(len(change))
    db.exec(f"UPDATE rpt_plt_pallet SET pallet_no = pallet_no + {OFFSET} WHERE id IN ({m})", *[i for i, _ in change])
    case = " ".join("WHEN %s THEN %s" for _ in change)
    args = [x for pair in change for x in pair]
    db.exec(
        f"UPDATE rpt_plt_pallet SET pallet_no = CASE id {case} END WHERE id IN ({m})", *args, *[i for i, _ in change]
    )


def _position(raw: object, g: dict, max_no: int) -> int | None:
    """插入位置：空 = 放在最后（None）；否则为「插在这个托号之后」，起始托号 - 1（放在最前）～ 当前最大托号。"""
    s = util.trim(None if raw is None else str(raw))
    if s == "":
        return None
    lo, hi = g["start_no"] - 1, max(max_no, g["start_no"] - 1)
    if not re.fullmatch(r"[0-9]{1,9}", s) or not lo <= int(s) <= hi:
        raise biz(ErrorCode.REPORT_PLT_POSITION, min=lo, max=hi)
    return int(s)


def _plan(g: dict, rows: list[dict], after: int | None, k: int) -> list[int]:
    """新加 k 托的托号：放在最后时接着最大托号（还没有托时从起始托号）；插在 after 之后时为 after+1…after+k。"""
    if len(rows) + k > calc.MAX_PALLETS:
        raise biz(ErrorCode.REPORT_PLT_TOO_MANY, max=calc.MAX_PALLETS, n=len(rows), add=k)
    max_no = rows[-1]["pallet_no"] if rows else 0
    first = (max(max_no, g["start_no"] - 1) if after is None else after) + 1
    # 托号上限（留了空号时托号可能比托数大）：远小于调整托号用的临时偏移，挪号不会相撞
    if max(first + k - 1, max_no + k) >= NO_LIMIT:
        raise biz(ErrorCode.REPORT_PLT_TOO_MANY, max=calc.MAX_PALLETS, n=len(rows), add=k)
    return list(range(first, first + k))


def _make_room(gid: int, after: int, k: int) -> None:
    """插在 after 之后：后面的托号整体顺延 k（先挪到大号段再写回）。"""
    ids = db.column("SELECT id FROM rpt_plt_pallet WHERE group_id = %s AND pallet_no > %s", gid, after)
    if not ids:
        return
    m = marks(len(ids))
    db.exec(f"UPDATE rpt_plt_pallet SET pallet_no = pallet_no + {OFFSET} WHERE id IN ({m})", *ids)
    db.exec(f"UPDATE rpt_plt_pallet SET pallet_no = pallet_no - {OFFSET} + %s WHERE id IN ({m})", k, *ids)


# ================================================================== 写：托


def _insert_lines(gid: int, pid: int, lines: list[dict]) -> None:
    if not lines:
        return
    db.exec_many(
        "INSERT INTO rpt_plt_line(group_id, pallet_id, seq, order_no, pi_no, box_from, box_to, box_count, item_text, "
        "qty, box_kg) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        [
            (
                gid,
                pid,
                i,
                x["order_no"],
                x["pi_no"],
                x["box_from"],
                x["box_to"],
                x["box_count"],
                x["item_text"],
                x["qty"],
                x["box_kg"],
            )
            for i, x in enumerate(lines, 1)
        ],
    )


def _insert(cu: CurrentUser, gid: int, no: int, p: dict, key: str | None) -> int:
    emp, name = _who(cu)
    pid = db.insert(
        "INSERT INTO rpt_plt_pallet(group_id, pallet_no, size_text, material, tare_kg, gross_kg, line_text, fill_date, "
        "remark, idem_key, created_by, created_name, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        gid,
        no,
        p["size_text"],
        p["material"],
        p["tare_kg"],
        p["gross_kg"],
        p["line_text"],
        p["fill_date"],
        p["remark"],
        key,
        emp,
        name,
        util.now(),
    )
    _insert_lines(gid, pid, p["lines"])
    return pid


def _preview(g: dict, rows: list[dict], nos: list[int], items: list[dict], after: int | None) -> dict:
    """dry_run：按要插入的位置算出托号与重量（不写库）。total 为加完之后的总托数（序号/总托数显示用）。"""
    max_no = rows[-1]["pallet_no"] if rows else 0
    # 加完之后的最大托号：插在中间时原来的最大托号顺延 k，否则是新加的最后一托
    new_max = max(nos[-1], max_no + len(items) if after is not None and after < max_no else max_no)
    total = calc.total_of(new_max, g["plan_total"])
    out = [
        _pallet_json({**p, "pallet_no": n}, p["lines"], g["label_mode"], total) for n, p in zip(nos, items, strict=True)
    ]
    return {
        "dry_run": True,
        "pallets": out,
        "first": nos[0],
        "last": nos[-1],
        "shifted": max(0, max_no - after) if after is not None else 0,
        "boxes": sum(x["boxes"] for x in out),
        "qty": sum(x["qty"] for x in out),
    }


def _same(key: str) -> list[dict]:
    """重复提交：同一幂等键已加过的托。"""
    return db.all("SELECT * FROM rpt_plt_pallet WHERE idem_key LIKE %s ORDER BY pallet_no", util.like_prefix(key + ":"))


def _add(
    cu: CurrentUser, gid: int, items: list[dict], after_raw: object, dry_run: bool, key: str | None, how: str
) -> dict:
    """批量加托的公共部分：items 为整理好的托（norm_pallet 的结果）。"""
    if not items:
        raise biz(ErrorCode.VALIDATION, detail="pallets")
    if len(items) > BATCH_MAX:
        raise biz(ErrorCode.REPORT_PLT_BATCH_TOO_MANY, max=BATCH_MAX)
    if dry_run:
        g = _group(gid)
        rows = _pallets(gid)
        after = _position(after_raw, g, rows[-1]["pallet_no"] if rows else 0)
        return _preview(g, rows, _plan(g, rows, after, len(items)), items, after)
    if key is None:
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    try:
        return _add_tx(cu, gid, items, after_raw, key, how)
    except Exception as e:
        # 两个相同的请求同时到：后一个撞了幂等键，返回先到的那个加的托
        if is_duplicate(e):
            same = _same(key)
            if same and same[0]["group_id"] == gid:
                return _added(gid, same, duplicate=True)
        raise


def _added(gid: int, rows: list[dict], duplicate: bool) -> dict:
    d = detail(gid)
    ids = {r["id"] for r in rows}
    got = [p for p in d["pallets"] if p["id"] in ids]
    return {
        "duplicate": duplicate,
        "pallets": got,
        "first": got[0]["pallet_no"] if got else None,
        "last": got[-1]["pallet_no"] if got else None,
        "group": d["group"],
    }


def _add_tx(cu: CurrentUser, gid: int, items: list[dict], after_raw: object, key: str, how: str) -> dict:
    with db.tx():
        g = _open_group(gid)
        same = _same(key)
        if same:
            if same[0]["group_id"] != gid:
                raise biz(ErrorCode.VALIDATION, detail="idem_key")
            return _added(gid, same, duplicate=True)
        rows = _pallets(gid)
        after = _position(after_raw, g, rows[-1]["pallet_no"] if rows else 0)
        nos = _plan(g, rows, after, len(items))
        shifted = 0
        if after is not None:
            shifted = sum(1 for r in rows if r["pallet_no"] > after)
            _make_room(gid, after, len(items))
        ids = [_insert(cu, gid, n, p, f"{key}:{i}") for i, (n, p) in enumerate(zip(nos, items, strict=True), 1)]
        _touch(cu, gid)
        boxes = sum(x["box_count"] for p in items for x in p["lines"])
        audit.record(
            cu,
            _entry(audit.REPORT_PLT_CREATE, g)
            .range(str(nos[0]), str(nos[-1]))
            .count(len(items))
            .request(key)
            .info(
                f"{g['group_no']} {how}：托 {nos[0]}"
                + (f"～{nos[-1]}" if len(nos) > 1 else "")
                + f"，{len(items)} 托 / {boxes} 箱"
                + (f"；插在托 {after} 之后，后面 {shifted} 托的托号顺延 {len(items)}" if shifted else "")
                + _lines_text(items)
            ),
        )
        new = db.all(f"SELECT * FROM rpt_plt_pallet WHERE id IN ({marks(len(ids))})", *ids)
        return _added(gid, new, duplicate=False)


def _lines_text(items: list[dict], limit: int = 6) -> str:
    """痕迹里的箱号段摘要：生产单 / PI 箱号段 × 箱数（最多 limit 段）。"""
    segs = [x for p in items for x in p["lines"]]
    parts = [
        f"{x['order_no'] or '-'}/{x['pi_no'] or '-'} {calc.range_text(x['box_from'], x['box_to'])}×{x['box_count']}"
        for x in segs[:limit]
    ]
    more = f" 等 {len(segs)} 段" if len(segs) > limit else ""
    return f"（{'；'.join(parts)}{more}）" if parts else ""


def batch_create(cu: CurrentUser, gid: int, body: dict) -> dict:
    """手工加托 / 从 Excel 粘贴：每托一个或多个箱号段。dry_run 只预览。"""
    raw = body.get("pallets") or []
    if len(raw) > BATCH_MAX:
        raise biz(ErrorCode.REPORT_PLT_BATCH_TOO_MANY, max=BATCH_MAX)
    items = [norm_pallet(p, i if len(raw) > 1 else None) for i, p in enumerate(raw, 1)]
    key = None if body.get("dry_run") else _idem(body.get("idem_key"))
    how = "手工加托" if len(items) == 1 else "批量加托"
    return _add(cu, gid, items, body.get("after"), bool(body.get("dry_run")), key, how)


_SPLIT_ERRORS = {
    "box_from": (ErrorCode.REPORT_PLT_SPLIT_BOX_FROM, {}),
    "box_to": (ErrorCode.REPORT_PLT_SPLIT_BOX_TO, {}),
    "boxes": (ErrorCode.REPORT_PLT_SPLIT_BOXES, {"max": calc.MAX_BOXES}),
    "boxes_range": (ErrorCode.REPORT_PLT_SPLIT_BOXES, {"max": calc.MAX_BOXES}),
    "boxes_mismatch": (ErrorCode.REPORT_PLT_SPLIT_MISMATCH, {}),
    "per_pallet": (ErrorCode.REPORT_PLT_SPLIT_PER, {"max": calc.MAX_BOXES}),
    "too_many": (ErrorCode.REPORT_PLT_SPLIT_TOO_MANY, {}),
    "qty_per_box": (ErrorCode.REPORT_PLT_SPLIT_QTY_PER_BOX, {}),
    "qty_total": (ErrorCode.REPORT_PLT_SPLIT_QTY_TOTAL, {}),
}


def split(cu: CurrentUser, gid: int, body: dict) -> dict:
    """按每托箱数自动拆托：拆出的每托一段箱号，托盘信息每托相同（最后一托可另填尺寸）。dry_run 只预览。"""
    a, b = util.trim(body.get("box_from")), util.trim(body.get("box_to"))
    if not b:
        a, b = calc.split_range_text(a)
    boxes = _int(body.get("boxes"), 1, calc.MAX_BOXES)
    if boxes is not None and boxes < 0:
        raise biz(ErrorCode.REPORT_PLT_SPLIT_BOXES, max=calc.MAX_BOXES)
    per = _int(body.get("per_pallet"), 1, calc.MAX_BOXES)
    if per is None or per < 0:
        raise biz(ErrorCode.REPORT_PLT_SPLIT_PER, max=calc.MAX_BOXES)
    qpb = _int(body.get("qty_per_box"), 1, QTY_MAX)
    qtot = _int(body.get("qty_total"), 1, QTY_MAX)
    if (qpb is not None and qpb < 0) or (qtot is not None and qtot < 0):
        raise biz(ErrorCode.REPORT_PLT_SPLIT_QTY, max=QTY_MAX)
    try:
        chunks = calc.split(a, b, boxes, per, qpb, qtot)
    except calc.SplitError as e:
        code, kw = _SPLIT_ERRORS[e.code]
        raise biz(code, **{**kw, **e.kw}) from None
    base = {
        "order_no": body.get("order_no"),
        "pi_no": body.get("pi_no"),
        "item_text": body.get("item_text"),
        "box_kg": body.get("box_kg"),
    }
    last_size = util.trim(body.get("last_size_text"))
    items = []
    for i, c in enumerate(chunks):
        size = last_size if last_size and i == len(chunks) - 1 and len(chunks) > 1 else body.get("size_text")
        items.append(
            norm_pallet(
                {
                    "size_text": size,
                    "material": body.get("material"),
                    "tare_kg": body.get("tare_kg"),
                    "line_text": body.get("line_text"),
                    "fill_date": body.get("fill_date"),
                    "remark": body.get("remark"),
                    "lines": [{**base, "box_from": c.box_from, "box_to": c.box_to, "box_count": c.boxes, "qty": c.qty}],
                }
            )
        )
    key = None if body.get("dry_run") else _idem(body.get("idem_key"))
    rng = calc.range_text(chunks[0].box_from, chunks[-1].box_to or chunks[-1].box_from)
    return _add(cu, gid, items, body.get("after"), bool(body.get("dry_run")), key, f"按每托 {per} 箱拆托（箱 {rng}）")


def _pallet(gid: int, pid: int) -> dict:
    p = db.one("SELECT * FROM rpt_plt_pallet WHERE id = %s AND group_id = %s", pid, gid)
    if p is None:
        raise biz(ErrorCode.REPORT_PLT_NOT_FOUND)
    return p


def _pallet_lines(pid: int) -> list[dict]:
    return db.all("SELECT * FROM rpt_plt_line WHERE pallet_id = %s ORDER BY seq", pid)


def copy(cu: CurrentUser, gid: int, pid: int, body: dict) -> dict:
    """复制一托为 times 托，插在它后面；shift_boxes 时箱号段依次顺延本托的箱数（续装同样的托）。"""
    times = _int(body.get("times"), 1, COPY_MAX)
    if times is None or times < 0:
        raise biz(ErrorCode.REPORT_PLT_COPY_TIMES, max=COPY_MAX)
    key = _idem(body.get("idem_key"))
    src = _pallet(gid, pid)
    lines = _pallet_lines(pid)
    by = sum(x["box_count"] for x in lines if calc.box_count(x["box_from"], x["box_to"]) is not None)
    shift = bool(body.get("shift_boxes", True)) and by > 0
    items = []
    for i in range(1, times + 1):
        new_lines = []
        for x in lines:
            a, b = x["box_from"], x["box_to"]
            if shift and calc.box_count(a, b) is not None:
                a = calc.shift_box(a, by * i) or a
                b = (calc.shift_box(b, by * i) or b) if b else ""
            new_lines.append({**x, "box_from": a, "box_to": b})
        items.append(
            {
                **{
                    k: src[k]
                    for k in ("size_text", "material", "tare_kg", "gross_kg", "line_text", "fill_date", "remark")
                },
                "lines": new_lines,
            }
        )
    return _add(
        cu,
        gid,
        items,
        src["pallet_no"],
        False,
        key,
        f"复制托 {src['pallet_no']} × {times}" + ("（箱号顺延）" if shift else ""),
    )


def update_pallet(cu: CurrentUser, gid: int, pid: int, body: dict) -> dict:
    """改一托（核对 ver）：托盘信息与箱号段整体改写。"""
    p = norm_pallet(body)
    with db.tx():
        g = _open_group(gid)
        old = db.one("SELECT * FROM rpt_plt_pallet WHERE id = %s AND group_id = %s FOR UPDATE", pid, gid)
        if old is None:
            raise biz(ErrorCode.REPORT_PLT_NOT_FOUND)
        if body.get("ver") is not None and int(body["ver"]) != old["ver"]:
            raise biz(ErrorCode.REPORT_PLT_CHANGED, no=old["pallet_no"])
        emp, name = _who(cu)
        db.exec(
            "UPDATE rpt_plt_pallet SET size_text = %s, material = %s, tare_kg = %s, gross_kg = %s, line_text = %s, "
            "fill_date = %s, remark = %s, ver = ver + 1, updated_by = %s, updated_name = %s, updated_at = %s "
            "WHERE id = %s",
            p["size_text"],
            p["material"],
            p["tare_kg"],
            p["gross_kg"],
            p["line_text"],
            p["fill_date"],
            p["remark"],
            emp,
            name,
            util.now(),
            pid,
        )
        db.exec("DELETE FROM rpt_plt_line WHERE pallet_id = %s", pid)
        _insert_lines(gid, pid, p["lines"])
        _touch(cu, gid)
        audit.record(
            cu,
            _entry(audit.REPORT_PLT_UPDATE, g)
            .range(str(old["pallet_no"]), str(old["pallet_no"]))
            .count(1)
            .info(f"{g['group_no']} 修改托 {old['pallet_no']}" + _lines_text([p])),
        )
    return _one(gid, pid)


def _one(gid: int, pid: int) -> dict:
    d = detail(gid)
    return {"pallet": next(x for x in d["pallets"] if x["id"] == pid), "group": d["group"]}


def _batch_value(key: str, value: object) -> object:
    if key in ("tare_kg", "gross_kg"):
        return _kg(value)
    if key == "fill_date":
        return _date(value)
    if key == "size_text":
        return _text(calc.norm_size(None if value is None else str(value)), key)
    return _text(value, key)


def _ids(raw: object) -> list[int]:
    ids = list(dict.fromkeys(int(x) for x in (raw or [])))
    if not ids:
        raise biz(ErrorCode.VALIDATION, detail="ids")
    if len(ids) > BATCH_MAX:
        raise biz(ErrorCode.REPORT_PLT_BATCH_TOO_MANY, max=BATCH_MAX)
    return ids


def _hit(gid: int, ids: list[int]) -> list[dict]:
    rows = db.all(
        f"SELECT * FROM rpt_plt_pallet WHERE group_id = %s AND id IN ({marks(len(ids))}) ORDER BY pallet_no", gid, *ids
    )
    if len(rows) != len(ids):
        raise biz(ErrorCode.REPORT_PLT_NOT_FOUND)
    return rows


def batch_update(cu: CurrentUser, gid: int, body: dict) -> dict:
    """勾选的多托把同一列改成同一个值（尺寸、材质、自重、实称总重、线别、日期、备注）。"""
    key = util.trim(body.get("key"))
    if key not in BATCH_KEYS:
        raise biz(ErrorCode.REPORT_PLT_BATCH_KEY)
    ids = _ids(body.get("ids"))
    value = _batch_value(key, body.get("value"))
    with db.tx():
        g = _open_group(gid)
        rows = _hit(gid, ids)
        emp, name = _who(cu)
        db.exec(
            f"UPDATE rpt_plt_pallet SET {key} = %s, ver = ver + 1, updated_by = %s, updated_name = %s, updated_at = %s "
            f"WHERE group_id = %s AND id IN ({marks(len(ids))})",
            value,
            emp,
            name,
            util.now(),
            gid,
            *ids,
        )
        _touch(cu, gid)
        nos = [r["pallet_no"] for r in rows]
        shown = (
            value.isoformat()
            if isinstance(value, date)
            else calc.kg_text(value)
            if isinstance(value, Decimal)
            else value
        )
        audit.record(
            cu,
            _entry(audit.REPORT_PLT_UPDATE, g)
            .range(str(nos[0]), str(nos[-1]))
            .count(len(rows))
            .info(f"{g['group_no']} 批量修改 {len(rows)} 托（托 {_nos_text(nos)}）：{key} = {shown or '（清空）'}"),
        )
    return {"updated": len(rows), "group": _group_json(_group(gid), _stats([gid]).get(gid))}


def _nos_text(nos: list[int], limit: int = 20) -> str:
    s = "、".join(str(n) for n in nos[:limit])
    return s + (f" 等 {len(nos)} 托" if len(nos) > limit else "")


def batch_delete(cu: CurrentUser, gid: int, body: dict) -> dict:
    """删除勾选的托（连同箱号段）；renumber（默认）时剩下的托从起始托号起重新连续编号，否则留空号。"""
    ids = _ids(body.get("ids"))
    renumber = bool(body.get("renumber", True))
    with db.tx():
        g = _open_group(gid)
        rows = _hit(gid, ids)
        m = marks(len(ids))
        db.exec(f"DELETE FROM rpt_plt_line WHERE group_id = %s AND pallet_id IN ({m})", gid, *ids)
        db.exec(f"DELETE FROM rpt_plt_pallet WHERE group_id = %s AND id IN ({m})", gid, *ids)
        moved = 0
        if renumber:
            rest = _pallets(gid)
            want = range(g["start_no"], g["start_no"] + len(rest))
            moved = sum(1 for r, n in zip(rest, want, strict=True) if r["pallet_no"] != n)
            _renumber(gid, [r["id"] for r in rest], g["start_no"])
        _touch(cu, gid)
        nos = [r["pallet_no"] for r in rows]
        audit.record(
            cu,
            _entry(audit.REPORT_PLT_DELETE, g)
            .range(str(nos[0]), str(nos[-1]))
            .count(len(rows))
            .info(
                f"{g['group_no']} 删除 {len(rows)} 托（托 {_nos_text(nos)}）"
                + (f"；后面 {moved} 托的托号前移、保持连续" if moved else "" if renumber else "；保留空号")
            ),
        )
    return {"deleted": len(rows), "renumbered": moved, "group": _group_json(_group(gid), _stats([gid]).get(gid))}


def move(cu: CurrentUser, gid: int, pid: int, body: dict) -> dict:
    """把一托挪到 to_no：按托号顺序把它抽出、插到 to_no 所在的位置，现有的托号（含空号）原样分配，中间的托依次让位。"""
    with db.tx():
        g = _open_group(gid)
        rows = _pallets(gid)
        src = next((r for r in rows if r["id"] == pid), None)
        if src is None:
            raise biz(ErrorCode.REPORT_PLT_NOT_FOUND)
        nos = [r["pallet_no"] for r in rows]
        to = _int(body.get("to_no"), 1, calc.MAX_PALLETS)
        if to is None or to not in nos:
            raise biz(ErrorCode.REPORT_PLT_POSITION, min=nos[0], max=nos[-1])
        if to != src["pallet_no"]:
            order = [r["id"] for r in rows if r["id"] != pid]
            order.insert(nos.index(to), pid)
            _renumber(gid, order, 0, numbers=nos)
            _touch(cu, gid)
            audit.record(
                cu,
                _entry(audit.REPORT_PLT_UPDATE, g)
                .range(str(src["pallet_no"]), str(to))
                .count(abs(nos.index(to) - nos.index(src["pallet_no"])) + 1)
                .info(f"{g['group_no']} 托 {src['pallet_no']} 挪到 {to} 号，中间的托依次让位"),
            )
    return detail(gid)


def renumber(cu: CurrentUser, gid: int) -> dict:
    """重排托号：按现有顺序从起始托号起连续编号（补上删托留下的空号）。"""
    with db.tx():
        g = _open_group(gid)
        rows = _pallets(gid)
        want = range(g["start_no"], g["start_no"] + len(rows))
        moved = sum(1 for r, n in zip(rows, want, strict=True) if r["pallet_no"] != n)
        if moved:
            _renumber(gid, [r["id"] for r in rows], g["start_no"])
            _touch(cu, gid)
            audit.record(
                cu,
                _entry(audit.REPORT_PLT_UPDATE, g)
                .count(moved)
                .info(f"{g['group_no']} 重排托号：{len(rows)} 托从 {g['start_no']} 起连续，{moved} 托改了托号"),
            )
    out = detail(gid)
    out["renumbered"] = moved
    return out


# ================================================================== 导出


def _local(t: datetime | None, off: int) -> str:
    return "" if t is None else (t + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def _export_rows(gids: list[int]) -> Iterator[list]:
    for gid in gids:
        d = detail(gid)
        g = d["group"]
        status = "已结单" if g["status"] == "closed" else "进行中"
        for p in d["pallets"]:
            lines = p["lines"] or [None]
            for i, x in enumerate(lines):
                first = i == 0
                who = f"{p['created_name']}（{p['created_by']}）" if p["created_name"] else p["created_by"]
                yield [
                    g["group_no"],
                    g["customer_code"],
                    p["pallet_no"],
                    p["label"],
                    x["order_no"] if x else "",
                    x["pi_no"] if x else "",
                    x["range"] if x else "",
                    x["item_text"] if x else "",
                    x["box_count"] if x else None,
                    x["qty"] if x else None,
                    x["box_kg"] if x else None,
                    # 托盘信息只写在每托的第一行（同装箱资料的合并单元格，求和时不重复）
                    p["size_text"] if first else "",
                    p["volume_m3"] if first else None,
                    p["material"] if first else "",
                    p["tare_kg"] if first else None,
                    p["calc_kg"] if first else None,
                    p["gross_kg"] if first else None,
                    p["final_kg"] if first else None,
                    p["line_text"] if first else "",
                    who if first else "",
                    (p["fill_date"] or "") if first else "",
                    p["remark"] if first else "",
                    status if first else "",
                ]


def export(gid: int | None) -> Iterator[bytes]:
    """导出 xlsx：一张装托单或全部（总览里列出的，最多 OVERVIEW_MAX 张）；每段箱号一行，托盘信息只写在每托第一行。"""
    if gid is not None:
        _group(gid)
        gids = [gid]
    else:
        gids = [r["id"] for r in db.all("SELECT id FROM rpt_plt_group ORDER BY group_no LIMIT %s", OVERVIEW_MAX)]
    return files.xlsx_bytes("托号登记", EXPORT_HEADERS, _export_rows(gids))
