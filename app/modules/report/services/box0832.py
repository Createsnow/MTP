"""0832箱号登记（登记管理，2026-12-15）：客户 0832 的多订单 PI 箱号台账。

- 号段口径（编号规则见 box_rule，可配置，默认与需求 demo 一致）：默认每张订单 PI 各自从 1 起编箱号，
  只在本 PI 内连续（「PI + 箱号」成对使用）；可配置为客户 0832 跨 PI 连续编号。
  新批次起始箱号 = 编号范围内当前最大箱号 + 1，结束箱号 = 起始 + 箱数 - 1；箱号范围由系统计算，不能手填。
- 并发：生成、作废都在事务里先锁行再读最大箱号：按 PI 编号时只锁这张 PI（rpt_box_pi FOR UPDATE），同一 PI 串行、
  不同 PI 互不阻塞；按客户连续编号时锁客户的全部 PI，整个客户串行。结单、删除锁这张 PI。
  唯一键 (pi_no, live_start)、(pi_no, live_batch) 是 PI 内的最后一道闸（按客户连续时跨 PI 靠行锁保证）。
- 幂等：页面每次提交带 idem_key，重复提交（连点、网络重试）返回原批次，不会多生成一段号。
- 作废：只能作废编号范围内的最新一批（保证号段连续），号段回收，下一批从它的起始箱号重新起号；
  作废的批次留在表里（status = 0）。
- 结单：已结单的 PI 只读，不能追加、作废；可恢复进行中（留操作痕迹）。删除 PI：只能删没有有效批次的 PI。
- 所有页面账户（系统管理员、管理员、普通操作员、审计员）都可查看和登记，不按授权组织过滤（与 SN号登记相同）。
- 操作人取登录账户（批次的 created_by / created_name），页面不填。
- 每次写都留操作痕迹（sn_audit，与写入同一事务）。与号池、MES 接口无关：不读写 SN 的表。
- 厂区筛选（2026-12-16）：总览每张 PI 带厂区分布（by_site，有效批次按厂区合计），页面按厂区筛选（默认全部厂区）；
  导出可带厂区（site_code，不传为全部厂区）。筛选只影响显示、导出，不影响编号（号段仍按 PI 计算）。
- 生产部门（2026-12-17）：厂区改为生产部门，下拉（录入行与筛选共用）取「组织管理 → 生产部门」的部门名称
  （订单快照 sn_prd_mo 里出现过的生产车间，不按授权组织过滤，同名只列一次），按生产组织分组；新批次记部门名称
  （仍写在 site_code 列，接口字段名不变）。批次里已有、但现在不在部门名称里的值（原厂区编码 SZ-A5 等、
  金蝶已改名的部门）列在「历史」分组，只供筛选，不能再登记。site_code 列为 VARCHAR(16)、不改表：
  名称超过 16 个字的部门不能登记（REPORT_BOX_DEPT_LONG）。
- 示例数据（2026-12-16）：load_demo 把需求 demo 的 3 张 PI（19 批 / 774 箱）按 demo 原样写入：逐批走正常的生成逻辑
  （同一套编号规则、行锁、操作痕迹），操作人为点按钮的账户；某张 PI 已存在就整张跳过、不覆盖。
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, datetime, timedelta

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate
from app.modules.report.services import box_rule
from app.modules.report.services.box_rule import BoxRule
from app.platform import audit, files

CUSTOMER = "0832"
#: 订单 PI 编号：客户号 + 「-」+ 4 位数字
PI_RE = re.compile(rf"^{CUSTOMER}-(\d{{4}})$")
#: 新建 PI 时建议的编号：现有最大的 4 位号 + 1（还没有 PI 时从 PI_SEED + 1 起）
PI_SEED = 2533
IDEM_MAX = 64
OPEN, CLOSED = 1, 0
VALID, VOIDED = 1, 0

#: 原厂区（需求 demo，2026-12-17 起下拉改为生产部门）：编码 → (名称, 简称, 地区)。
#: 只用于显示已登记的旧批次（与示例数据）的名称；新批次只能选生产部门
SITES: dict[str, tuple[str, str, str]] = {
    "SZ-A5": ("A栋5楼-深圳", "A栋5楼", "深圳"),
    "SZ-B5": ("B栋5楼-深圳", "B栋5楼", "深圳"),
    "SS": ("深汕", "深汕", "深汕"),
    "X2-VN": ("二厂-越南", "二厂", "越南"),
    "X3-VN": ("三厂-越南", "三厂", "越南"),
}
#: 批次表 site_code 列的长度（VARCHAR(16)，不改表）：名称更长的生产部门不能登记
SITE_MAX = 16

EXPORT_HEADERS = [
    "订单PI",
    "客户",
    "批次",
    "生产部门编码",
    "生产部门",
    "填写时间",
    "箱数",
    "累计箱号",
    "起始箱号",
    "结束箱号",
    "箱号范围",
    "订单状态",
    "操作人",
    "登记时间",
]


#: 需求 demo 的示例数据（box-ledger-0832.html 的 SEED，原样）：PI → [(厂区, 填写时间, 箱数)]，按批次顺序。
#: 按 PI 独立编号时号段与 demo 相同：2534 为 1-30 … 321-357（357 箱）、2535 为 1-40 … 76-120、2536 为 1-177 … 288-297
DEMO: tuple[tuple[str, tuple[tuple[str, str, int], ...]], ...] = (
    (
        "0832-2534",
        (
            ("X2-VN", "2026-12-02", 30),
            ("X3-VN", "2026-12-04", 65),
            ("X3-VN", "2026-12-05", 35),
            ("X3-VN", "2026-12-06", 50),
            ("X2-VN", "2026-12-06", 30),
            ("X2-VN", "2026-12-07", 30),
            ("X3-VN", "2026-12-07", 40),
            ("X3-VN", "2026-12-08", 40),
            ("X3-VN", "2026-12-08", 37),
        ),
    ),
    (
        "0832-2535",
        (
            ("X2-VN", "2026-12-04", 40),
            ("X3-VN", "2026-12-06", 35),
            ("X2-VN", "2026-12-08", 45),
        ),
    ),
    (
        "0832-2536",
        (
            ("SZ-A5", "2026-12-01", 177),
            ("SZ-B5", "2026-12-03", 60),
            ("SS", "2026-12-06", 10),
            ("SS", "2026-12-06", 10),
            ("SS", "2026-12-07", 10),
            ("SS", "2026-12-08", 20),
            ("SS", "2026-12-09", 10),
        ),
    ),
)
#: 示例数据批次的幂等键前缀（demo-0832-2534-01 …）
DEMO_KEY = "demo"


# ================================================================== 读


def site_name(code: str) -> str:
    """批次的生产部门名称：新批次存的就是部门名称；原厂区编码显示原厂区名称。"""
    s = SITES.get(code)
    return s[0] if s else code


def _depts() -> list[dict]:
    """「组织管理 → 生产部门」的部门（订单快照里出现过的生产车间，与 orders.departments 同一来源，
    不按授权组织过滤）：[{org_code, org_name, dept_code, dept_name}]，按生产组织、部门编码排列。"""
    return db.all(
        "SELECT m.org_code, MAX(m.org_name) org_name, m.dept_code, MAX(m.dept_name) dept_name FROM sn_prd_mo m "
        "WHERE m.dept_code <> '' AND m.dept_name <> '' GROUP BY m.org_code, m.dept_code "
        "ORDER BY m.org_code, m.dept_code"
    )


def _dept_codes(depts: list[dict]) -> dict[str, str]:
    """部门名称 → 部门编码（同名部门在几个生产组织 / 几个编码下时用「、」连接；导出用）。"""
    out: dict[str, list[str]] = {}
    for d in depts:
        codes = out.setdefault(d["dept_name"], [])
        if d["dept_code"] not in codes:
            codes.append(d["dept_code"])
    return {k: "、".join(v) for k, v in out.items()}


def sites(depts: list[dict] | None = None) -> list[dict]:
    """下拉（录入行、筛选共用）：生产部门名称按生产组织分组（region = 生产组织名称；同名部门只列一次，
    归在先出现的生产组织下）；再加批次里已有、但不在部门名称里的值（legacy = True，只供筛选）。
    code = 存进批次的值（部门名称；旧批次为原厂区编码），name = 显示名称，short = 分布里的简称。"""
    out: list[dict] = []
    seen: set[str] = set()
    for d in _depts() if depts is None else depts:
        name = d["dept_name"]
        if name in seen:
            continue
        seen.add(name)
        out.append(
            {"code": name, "name": name, "short": name, "region": d["org_name"] or d["org_code"], "legacy": False}
        )
    used = db.column(
        "SELECT DISTINCT b.site_code FROM rpt_box_batch b JOIN rpt_box_pi p ON p.pi_no = b.pi_no "
        "WHERE p.customer_code = %s",
        CUSTOMER,
    )
    order = {k: i for i, k in enumerate(SITES)}
    for code in sorted((c for c in used if c not in seen), key=lambda c: (order.get(c, len(order)), c)):
        s = SITES.get(code)
        out.append(
            {"code": code, "name": s[0] if s else code, "short": s[1] if s else code, "region": "", "legacy": True}
        )
    return out


def _pi_json(r: dict, rule: BoxRule, total: int, customer_top: int, by_site: list[dict] | None = None) -> dict:
    """total：有效批次的箱数合计；customer_top：客户全部 PI 的最大箱号（按客户连续编号时下一箱号接着它）；
    by_site：有效批次的厂区分布（总览才带）。"""
    top = customer_top if rule.scope == box_rule.SCOPE_CUSTOMER else r["max_box_no"]
    nxt = rule.next_start(top)
    return {
        "pi_no": r["pi_no"],
        "customer_code": r["customer_code"],
        "status": "open" if r["status"] == OPEN else "closed",
        "batch_count": r["batch_count"],
        "total": total,
        "max_box_no": r["max_box_no"],
        "max_label": rule.label_of(r["pi_no"], r["max_box_no"]) if r["batch_count"] else "",
        "next_box_no": nxt,
        "next_label": rule.label_of(r["pi_no"], nxt),
        "last_fill_date": r["last_fill_date"].isoformat() if r["last_fill_date"] else None,
        "created_by": r["created_by"],
        "created_name": r["created_name"],
        "created_at": util.fmt(r["created_at"]),
        "updated_by": r["updated_by"],
        "updated_name": r["updated_name"],
        "updated_at": util.fmt(r["updated_at"]),
        **({"by_site": by_site} if by_site is not None else {}),
    }


def _batch_json(r: dict, rule: BoxRule, cum: int | None = None) -> dict:
    """cum：本 PI 截至这一批的累计箱数（有效批次才有）。"""
    return {
        "id": r["id"],
        "pi_no": r["pi_no"],
        "batch_no": r["batch_no"],
        "site_code": r["site_code"],
        "site_name": site_name(r["site_code"]),
        "fill_date": r["fill_date"].isoformat(),
        "qty": r["qty"],
        "start_no": r["start_no"],
        "end_no": r["end_no"],
        "start_label": rule.label_of(r["pi_no"], r["start_no"]),
        "end_label": rule.label_of(r["pi_no"], r["end_no"]),
        "range_label": rule.range_label(r["pi_no"], r["start_no"], r["end_no"]),
        "cum": cum,
        "status": "valid" if r["status"] == VALID else "voided",
        "created_by": r["created_by"],
        "created_name": r["created_name"],
        "created_at": util.fmt(r["created_at"]),
        "voided_by": r["voided_by"],
        "voided_name": r["voided_name"],
        "voided_at": util.fmt(r["voided_at"]),
    }


def _all_pis() -> list[dict]:
    return db.all("SELECT * FROM rpt_box_pi WHERE customer_code = %s ORDER BY pi_no", CUSTOMER)


def _totals() -> dict[str, int]:
    """各 PI 有效批次的箱数合计。"""
    rows = db.all(
        "SELECT b.pi_no, SUM(b.qty) AS n FROM rpt_box_batch b JOIN rpt_box_pi p ON p.pi_no = b.pi_no "
        "WHERE p.customer_code = %s AND b.status = %s GROUP BY b.pi_no",
        CUSTOMER,
        VALID,
    )
    return {r["pi_no"]: int(r["n"]) for r in rows}


def _site_totals(site_list: list[dict]) -> dict[str, list[dict]]:
    """各 PI 有效批次的生产部门分布：[{site_code, site_name, qty, batches}]，按下拉的顺序。"""
    rows = db.all(
        "SELECT b.pi_no, b.site_code, SUM(b.qty) AS qty, COUNT(*) AS n FROM rpt_box_batch b "
        "JOIN rpt_box_pi p ON p.pi_no = b.pi_no WHERE p.customer_code = %s AND b.status = %s "
        "GROUP BY b.pi_no, b.site_code",
        CUSTOMER,
        VALID,
    )
    order = {s["code"]: i for i, s in enumerate(site_list)}
    out: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (r["pi_no"], order.get(r["site_code"], len(order)), r["site_code"])):
        out.setdefault(r["pi_no"], []).append(
            {
                "site_code": r["site_code"],
                "site_name": site_name(r["site_code"]),
                "qty": int(r["qty"]),
                "batches": int(r["n"]),
            }
        )
    return out


def _customer_top() -> int:
    """客户全部 PI 的最大箱号（各 PI 的 max_box_no 取最大；在客户的 PI 行锁内读才准）。"""
    return int(
        db.one("SELECT COALESCE(MAX(max_box_no), 0) AS n FROM rpt_box_pi WHERE customer_code = %s", CUSTOMER)["n"]
    )


def _one_json(p: dict, rule: BoxRule) -> dict:
    total = sum(r["qty"] for r in _batches(p["pi_no"], VALID))
    return _pi_json(p, rule, total, _customer_top())


def next_pi(rows: list[dict] | None = None) -> str:
    """建议的下一张 PI 编号：现有最大的 4 位号 + 1（不保证没人同时用，创建时仍按主键查重）。"""
    top = PI_SEED
    for r in rows if rows is not None else _all_pis():
        m = PI_RE.match(r["pi_no"])
        if m:
            top = max(top, int(m.group(1)))
    return f"{CUSTOMER}-{min(top + 1, 9999):04d}"


def overview() -> dict:
    """总览：全部订单 PI（按编号，各带厂区分布）、合计、厂区下拉、建议的下一张 PI 编号、编号规则。"""
    rule = box_rule.rule()
    rows = _all_pis()
    site_list = sites()
    totals, top, by_site = _totals(), _customer_top(), _site_totals(site_list)
    items = [_pi_json(r, rule, totals.get(r["pi_no"], 0), top, by_site.get(r["pi_no"], [])) for r in rows]
    return {
        "customer_code": CUSTOMER,
        "items": items,
        "stats": {
            "orders": len(items),
            "open": sum(1 for x in items if x["status"] == "open"),
            "batches": sum(x["batch_count"] for x in items),
            "boxes": sum(x["total"] for x in items),
        },
        "sites": site_list,
        "next_pi": next_pi(rows),
        "qty_max": rule.qty_max,
        "rule": rule.to_json(),
    }


def _pi(pi_no: str, lock: bool = False) -> dict:
    r = db.one("SELECT * FROM rpt_box_pi WHERE pi_no = %s" + (" FOR UPDATE" if lock else ""), pi_no)
    if r is None or r["customer_code"] != CUSTOMER:
        raise biz(ErrorCode.REPORT_BOX_PI_NOT_FOUND, pi=util.cut(pi_no, 40))
    return r


def _batches(pi_no: str, status: int) -> list[dict]:
    return db.all("SELECT * FROM rpt_box_batch WHERE pi_no = %s AND status = %s ORDER BY batch_no, id", pi_no, status)


def detail(pi_no: str) -> dict:
    """一张 PI 的台账：有效批次（按批次序号，带本 PI 累计箱数）、已作废的批次（按作废时间，新的在前）、厂区分布。"""
    rule = box_rule.rule()
    p = _pi(pi_no)
    valid = _batches(pi_no, VALID)
    voided = sorted(_batches(pi_no, VOIDED), key=lambda r: (r["voided_at"] or r["created_at"], r["id"]), reverse=True)
    by_site: dict[str, dict] = {}
    for r in valid:
        x = by_site.setdefault(r["site_code"], {"site_code": r["site_code"], "qty": 0, "batches": 0})
        x["qty"] += r["qty"]
        x["batches"] += 1
    items, cum = [], 0
    for r in valid:
        cum += r["qty"]
        items.append(_batch_json(r, rule, cum))
    return {
        "pi": _pi_json(p, rule, cum, _customer_top()),
        "items": items,
        "voided": [_batch_json(r, rule) for r in voided],
        "by_site": [{**x, "site_name": site_name(x["site_code"])} for x in by_site.values()],
    }


# ================================================================== 写


def _summary(rows: list[dict]) -> tuple[int, int, date | None]:
    """有效批次 → (最大箱号, 批次数, 最晚填写时间)。"""
    if not rows:
        return 0, 0, None
    return max(r["end_no"] for r in rows), len(rows), max(r["fill_date"] for r in rows)


def _touch(cu: CurrentUser, pi_no: str, valid: list[dict], status: int | None = None) -> None:
    top, n, last = _summary(valid)
    sets, args = "max_box_no = %s, batch_count = %s, last_fill_date = %s", [top, n, last]
    if status is not None:
        sets += ", status = %s"
        args.append(status)
    db.exec(
        f"UPDATE rpt_box_pi SET {sets}, updated_by = %s, updated_name = %s, updated_at = %s WHERE pi_no = %s",
        *args,
        cu.emp_no,
        util.cut(cu.name or "", 64),
        util.now(),
        pi_no,
    )


def create_pi(cu: CurrentUser, raw: str | None) -> dict:
    """新建订单 PI：格式 0832-XXXX（4 位数字），不能与已有 PI 重复；新 PI 的箱号从 1 开始。"""
    pi_no = util.trim(raw).upper()
    if not PI_RE.match(pi_no):
        raise biz(ErrorCode.REPORT_BOX_PI_FORMAT, customer=CUSTOMER)
    with db.tx():
        if db.exists("SELECT 1 FROM rpt_box_pi WHERE pi_no = %s FOR UPDATE", pi_no):
            raise biz(ErrorCode.REPORT_BOX_PI_EXISTS, pi=pi_no)
        try:
            db.exec(
                "INSERT INTO rpt_box_pi(pi_no, customer_code, status, created_by, created_name, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                pi_no,
                CUSTOMER,
                OPEN,
                cu.emp_no,
                util.cut(cu.name or "", 64),
                util.now(),
            )
        except Exception as e:
            if is_duplicate(e):
                raise biz(ErrorCode.REPORT_BOX_PI_EXISTS, pi=pi_no) from None
            raise
        audit.record(
            cu, audit.entry(audit.REPORT_BOX_PI_CREATE).pi(pi_no).customer(CUSTOMER).info(f"新建订单 PI {pi_no}")
        )
        row = _pi(pi_no)
    return _one_json(row, box_rule.rule())


def _qty(rule: BoxRule, v: object) -> int:
    n = rule.qty_ok(v)
    if n is None:
        raise biz(ErrorCode.REPORT_BOX_QTY, max=rule.qty_max)
    return n


def _fill_date(v: str | None) -> date:
    try:
        d = date.fromisoformat(util.trim(v))
    except ValueError:
        raise biz(ErrorCode.REPORT_BOX_DATE) from None
    if not 2000 <= d.year <= 2100:
        raise biz(ErrorCode.REPORT_BOX_DATE)
    return d


def _idem(v: str | None) -> str:
    s = util.trim(v)
    if not s or len(s) > IDEM_MAX or not re.fullmatch(r"[A-Za-z0-9_.:-]+", s):
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    return s


def _lock(rule: BoxRule, pi_no: str) -> dict:
    """生成、作废前锁行：按 PI 编号时只锁这张 PI；按客户连续编号时按编号顺序锁客户的全部 PI（整个客户串行，
    读到的客户最大箱号在提交前不会变）。返回这张 PI（已锁）。"""
    if rule.scope == box_rule.SCOPE_CUSTOMER:
        db.all("SELECT pi_no FROM rpt_box_pi WHERE customer_code = %s ORDER BY pi_no FOR UPDATE", CUSTOMER)
    return _pi(pi_no, lock=True)


def _same_batch(pi_no: str, idem_key: str) -> dict | None:
    """重复提交：同一幂等键已生成过的批次（作废了也算，返回原批次，不再生成）。"""
    r = db.one("SELECT * FROM rpt_box_batch WHERE idem_key = %s", idem_key)
    if r is not None and r["pi_no"] != pi_no:
        raise biz(ErrorCode.VALIDATION, detail="idem_key")
    return r


def generate(cu: CurrentUser, pi_no: str, body: dict) -> dict:
    """生成下一批箱号：锁 PI 行 → 读当前最大箱号 → 起始 = 最大 + 1 → 写批次、更新 PI（一个事务）。
    返回 {batch, pi, duplicate, earlier_than}：duplicate 为重复提交（返回原批次）；
    earlier_than 为上一批的填写时间（本批填写时间早于它时给出，按补录处理、不拦）。"""
    rule = box_rule.rule()
    qty = _qty(rule, body.get("qty"))
    site = util.trim(body.get("site_code"))
    # 只能登记现在「组织管理 → 生产部门」里的部门名称（历史分组里的原厂区不能再登记）
    if (
        not site
        or db.one("SELECT 1 AS ok FROM sn_prd_mo WHERE dept_name = %s AND dept_code <> '' LIMIT 1", site) is None
    ):
        raise biz(ErrorCode.REPORT_BOX_SITE, site=util.cut(site, 40) or "—")
    if len(site) > SITE_MAX:
        raise biz(ErrorCode.REPORT_BOX_DEPT_LONG, site=util.cut(site, 40), max=SITE_MAX)
    fill = _fill_date(body.get("fill_date"))
    key = _idem(body.get("idem_key"))
    try:
        return _generate(cu, rule, pi_no, qty, site, fill, key)
    except Exception as e:
        # 两个相同的请求同时到：后一个在唯一键上撞了，返回先到的那个生成的批次
        if is_duplicate(e):
            again = _same_batch(pi_no, key)
            if again is not None:
                return {
                    "batch": _batch_json(again, rule),
                    "pi": _one_json(_pi(pi_no), rule),
                    "duplicate": True,
                    "earlier_than": None,
                }
        raise


def _generate(cu: CurrentUser, rule: BoxRule, pi_no: str, qty: int, site: str, fill: date, key: str) -> dict:
    with db.tx():
        p = _lock(rule, pi_no)
        same = _same_batch(pi_no, key)
        if same is not None:
            return {"batch": _batch_json(same, rule), "pi": _one_json(p, rule), "duplicate": True, "earlier_than": None}
        if p["status"] != OPEN:
            raise biz(ErrorCode.REPORT_BOX_PI_CLOSED, pi=pi_no)
        valid = _batches(pi_no, VALID)
        top, n, _ = _summary(valid)
        if rule.scope == box_rule.SCOPE_CUSTOMER:
            top = _customer_top()
        (start, end), no = rule.range_for(top, qty), n + 1
        last = valid[-1]["fill_date"] if valid else None
        new_id = db.insert(
            "INSERT INTO rpt_box_batch(pi_no, batch_no, site_code, fill_date, qty, start_no, end_no, status, "
            "live_batch, live_start, idem_key, created_by, created_name, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            pi_no,
            no,
            site,
            fill,
            qty,
            start,
            end,
            VALID,
            no,
            start,
            key,
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
        )
        row = db.one("SELECT * FROM rpt_box_batch WHERE id = %s", new_id)
        _touch(cu, pi_no, [*valid, row])
        audit.record(
            cu,
            audit.entry(audit.REPORT_BOX_GENERATE)
            .pi(pi_no)
            .customer(CUSTOMER)
            .range(rule.label_of(pi_no, start), rule.label_of(pi_no, end))
            .count(qty)
            .batch(str(no))
            .request(key)
            .info(
                f"{pi_no} 第 {no:02d} 批 {site_name(site)} {fill.isoformat()} {qty} 箱 "
                f"{rule.range_label(pi_no, start, end)}"
            ),
        )
        p = _one_json(_pi(pi_no), rule)
    earlier = last.isoformat() if last is not None and fill < last else None
    return {"batch": _batch_json(row, rule), "pi": p, "duplicate": False, "earlier_than": earlier}


def void(cu: CurrentUser, pi_no: str, batch_id: int) -> dict:
    """作废最新一批：号段回收，下一批从它的起始箱号重新起号；已结单的 PI 不能作废。
    按客户连续编号时还须是客户的最新一批（结束箱号 = 客户最大箱号），否则号段中间会空出一段。"""
    rule = box_rule.rule()
    with db.tx():
        p = _lock(rule, pi_no)
        if p["status"] != OPEN:
            raise biz(ErrorCode.REPORT_BOX_PI_CLOSED, pi=pi_no)
        valid = _batches(pi_no, VALID)
        hit = next((r for r in valid if r["id"] == batch_id), None)
        if hit is None:
            raise biz(ErrorCode.REPORT_BOX_BATCH_NOT_FOUND)
        if hit is not valid[-1]:
            raise biz(ErrorCode.REPORT_BOX_VOID_NOT_LAST, batch=f"{valid[-1]['batch_no']:02d}")
        if rule.scope == box_rule.SCOPE_CUSTOMER and hit["end_no"] < _customer_top():
            latest = db.one(
                "SELECT b.pi_no, b.batch_no FROM rpt_box_batch b JOIN rpt_box_pi p ON p.pi_no = b.pi_no "
                "WHERE p.customer_code = %s AND b.status = %s ORDER BY b.end_no DESC, b.id DESC LIMIT 1",
                CUSTOMER,
                VALID,
            )
            raise biz(
                ErrorCode.REPORT_BOX_VOID_NOT_LAST_CUSTOMER, pi=latest["pi_no"], batch=f"{latest['batch_no']:02d}"
            )
        db.exec(
            "UPDATE rpt_box_batch SET status = %s, live_batch = NULL, live_start = NULL, voided_by = %s, "
            "voided_name = %s, voided_at = %s WHERE id = %s AND status = %s",
            VOIDED,
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
            batch_id,
            VALID,
        )
        _touch(cu, pi_no, valid[:-1])
        audit.record(
            cu,
            audit.entry(audit.REPORT_BOX_VOID)
            .pi(pi_no)
            .customer(CUSTOMER)
            .range(rule.label_of(pi_no, hit["start_no"]), rule.label_of(pi_no, hit["end_no"]))
            .count(hit["qty"])
            .batch(str(hit["batch_no"]))
            .request(hit["idem_key"])
            .info(
                f"{pi_no} 作废第 {hit['batch_no']:02d} 批 {site_name(hit['site_code'])} {hit['fill_date'].isoformat()} "
                f"{hit['qty']} 箱 {rule.range_label(pi_no, hit['start_no'], hit['end_no'])}"
            ),
        )
        out = _one_json(_pi(pi_no), rule)
    return {"pi": out, "next_box_no": out["next_box_no"]}


def set_status(cu: CurrentUser, pi_no: str, close: bool) -> dict:
    """结单（台账只读）/ 恢复进行中；已是目标状态时不改、不记痕迹。"""
    target = CLOSED if close else OPEN
    with db.tx():
        p = _pi(pi_no, lock=True)
        if p["status"] != target:
            _touch(cu, pi_no, _batches(pi_no, VALID), status=target)
            names = {OPEN: "进行中", CLOSED: "已结单"}
            audit.record(
                cu,
                audit.entry(audit.REPORT_BOX_PI_CLOSE if close else audit.REPORT_BOX_PI_REOPEN)
                .pi(pi_no)
                .customer(CUSTOMER)
                .status(names[p["status"]], names[target])
                .count(p["max_box_no"])
                .info(
                    f"{pi_no} {names[p['status']]} → {names[target]}（{p['batch_count']} 批 / {p['max_box_no']} 箱）"
                ),
            )
        p = _pi(pi_no)
    return _one_json(p, box_rule.rule())


def delete_pi(cu: CurrentUser, pi_no: str) -> dict:
    """删除订单 PI：只能删没有有效批次的（有效批次先逐批作废，号段已打印的别删）；
    连同已作废的批次一起删，痕迹里记数量。"""
    with db.tx():
        p = _pi(pi_no, lock=True)
        n = db.count("SELECT COUNT(*) FROM rpt_box_batch WHERE pi_no = %s AND status = %s", pi_no, VALID)
        if n:
            raise biz(ErrorCode.REPORT_BOX_PI_HAS_BATCHES, pi=pi_no, n=n)
        voided = db.exec("DELETE FROM rpt_box_batch WHERE pi_no = %s AND status = %s", pi_no, VOIDED)
        db.exec("DELETE FROM rpt_box_pi WHERE pi_no = %s", pi_no)
        audit.record(
            cu,
            audit.entry(audit.REPORT_BOX_PI_DELETE)
            .pi(pi_no)
            .customer(CUSTOMER)
            .info(
                f"删除订单 PI {pi_no}（{'已结单' if p['status'] == CLOSED else '进行中'}，"
                f"已作废的批次 {voided} 条一并删除）"
            ),
        )
    return {"pi_no": pi_no, "voided_removed": voided}


def load_demo(cu: CurrentUser) -> dict:
    """载入需求 demo 的示例数据（DEMO）：每张 PI 一个事务——新建 PI，再按 demo 的顺序逐批生成（同一套编号规则、
    行锁、操作痕迹，操作人为当前账户，幂等键 demo-<PI>-<批次>）。已存在的 PI 整张跳过，不覆盖、不追加。
    返回 {created: [PI…], skipped: [PI…], batches, boxes}（batches / boxes 为本次写入的批次数、箱数）。
    只有系统管理员、管理员可以载入（其他账户照常登记，但不能一键灌示例 PI）。"""
    if not (cu.is_admin or cu.is_manager):
        raise biz(ErrorCode.FORBIDDEN)
    rule = box_rule.rule()
    created: list[str] = []
    skipped: list[str] = []
    batches = boxes = 0
    for pi_no, rows in DEMO:
        with db.tx():
            if db.exists("SELECT 1 FROM rpt_box_pi WHERE pi_no = %s FOR UPDATE", pi_no):
                skipped.append(pi_no)
                continue
            create_pi(cu, pi_no)
            for i, (site, fill, qty) in enumerate(rows, 1):
                _generate(cu, rule, pi_no, qty, site, date.fromisoformat(fill), f"{DEMO_KEY}-{pi_no}-{i:02d}")
            created.append(pi_no)
            batches += len(rows)
            boxes += sum(q for _, _, q in rows)
    return {"created": created, "skipped": skipped, "batches": batches, "boxes": boxes}


# ================================================================== 导出


def _export_rows(
    rule: BoxRule, pi_no: str | None, site: str | None, tz_offset_min: int, codes: dict[str, str]
) -> Iterator[list]:
    """codes：部门名称 → 金蝶部门编码（生产部门编码列；原厂区批次为原厂区编码）。"""
    pis = {r["pi_no"]: r for r in ([_pi(pi_no)] if pi_no else _all_pis())}
    if not pis:
        return
    sql = "SELECT * FROM rpt_box_batch WHERE status = %s AND pi_no IN (" + ",".join(["%s"] * len(pis)) + ")"
    rows = db.all(sql + " ORDER BY pi_no, batch_no", VALID, *pis)
    # 累计箱号按本 PI 全部有效批次累计（与台账相同），筛生产部门只是不输出别的部门的行
    cum: dict[str, int] = {}
    # 默认（只显示数字）起止箱号导出为数字；带 PI 前缀时导出为文字（如 2534-0030）
    num = rule.label == box_rule.LABEL_PLAIN
    for r in rows:
        p = pis[r["pi_no"]]
        cum[r["pi_no"]] = cum.get(r["pi_no"], 0) + r["qty"]
        if site and r["site_code"] != site:
            continue
        yield [
            r["pi_no"],
            p["customer_code"],
            r["batch_no"],
            codes.get(r["site_code"], r["site_code"]),
            site_name(r["site_code"]),
            r["fill_date"].isoformat(),
            r["qty"],
            cum[r["pi_no"]],
            r["start_no"] if num else rule.label_of(r["pi_no"], r["start_no"]),
            r["end_no"] if num else rule.label_of(r["pi_no"], r["end_no"]),
            rule.range_label(r["pi_no"], r["start_no"], r["end_no"]),
            "已结单" if p["status"] == CLOSED else "进行中",
            f"{r['created_name']}（{r['created_by']}）" if r["created_name"] else r["created_by"],
            _local(r["created_at"], tz_offset_min),
        ]


def _local(t: datetime | None, off: int) -> str:
    return "" if t is None else (t + timedelta(minutes=off)).strftime("%Y-%m-%d %H:%M:%S")


def export(pi_no: str | None, tz_offset_min: int, site_code: str | None = None) -> Iterator[bytes]:
    """导出 xlsx：一张 PI（pi_no）或全部 PI 的有效批次，按 PI、批次序号排列；site_code 只导出这个生产部门的批次
    （不传为全部生产部门；可以是下拉里的任何一项，含历史分组）；登记时间按账户时区。"""
    pi = util.trim(pi_no) or None
    if pi:
        _pi(pi)
    depts = _depts()
    site = util.trim(site_code) or None
    if site and site not in {s["code"] for s in sites(depts)}:
        raise biz(ErrorCode.REPORT_BOX_SITE, site=util.cut(site, 40))
    rows = _export_rows(box_rule.rule(), pi, site, tz_offset_min, _dept_codes(depts))
    return files.xlsx_bytes("0832箱号登记", EXPORT_HEADERS, rows)
