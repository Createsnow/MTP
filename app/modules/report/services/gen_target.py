"""月度生成目标（2026-12-10，表 rpt_gen_target）：首页 SN 生成排行榜按它算达成率。

- 每个生产组织每月一个目标枚数（月份按页面时区的自然月 YYYY-MM）；不设目标就没有这一行，达成率不显示。
- 所有页面账户可查看；只有系统管理员可设置（一次保存一年内若干组织、月份，0 或空 = 清除），留操作痕迹。
- 只写自己的 rpt_ 表与操作痕迹；生产组织只读 sn_factory 校验存在。与号、交付、MES 接口无关。
"""

from __future__ import annotations

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db
from app.platform import audit

#: 单个目标的上限（枚）
TARGET_MAX = 10**12


def _year(v: object) -> int:
    try:
        y = int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise biz(ErrorCode.VALIDATION, detail="year") from None
    if not 2000 <= y <= 2100:
        raise biz(ErrorCode.VALIDATION, detail="year")
    return y


def year_targets(year: object) -> dict:
    """一年的目标：组织 → {月: 目标}，另给全部生产组织（编码、名称）供页面逐个填写。"""
    y = _year(year)
    items: dict[str, dict[int, int]] = {}
    for r in db.all(
        "SELECT factory_code, ym, target_qty FROM rpt_gen_target WHERE ym LIKE %s ORDER BY factory_code, ym", f"{y}-%"
    ):
        items.setdefault(r["factory_code"], {})[int(r["ym"][5:])] = int(r["target_qty"])
    facs = db.all("SELECT factory_code, factory_name FROM sn_factory WHERE enabled = 1 ORDER BY factory_code")
    return {
        "year": y,
        "factories": [{"factory_code": f["factory_code"], "factory_name": f["factory_name"] or ""} for f in facs],
        "items": [
            {"factory_code": code, "months": {str(m): q for m, q in sorted(ms.items())}, "total": sum(ms.values())}
            for code, ms in sorted(items.items())
        ],
    }


def save(cu: CurrentUser, body: dict) -> dict:
    """保存一年的若干目标：items = [{factory_code, month, target_qty}]；target_qty 为 0 或空时清除。"""
    if not cu.is_super_admin:
        raise biz(ErrorCode.FORBIDDEN)
    y = _year(body.get("year"))
    rows = body.get("items") or []
    if not isinstance(rows, list) or len(rows) > 5000:
        raise biz(ErrorCode.VALIDATION, detail="items")
    known = {r["factory_code"] for r in db.all("SELECT factory_code FROM sn_factory")}
    plan: dict[tuple[str, str], int] = {}
    for x in rows:
        code = util.trim((x or {}).get("factory_code"))
        if not code or code not in known:
            raise biz(ErrorCode.VALIDATION, detail="factory_code")
        try:
            month = int(x.get("month"))
            qty = int(x.get("target_qty") or 0)
        except (TypeError, ValueError):
            raise biz(ErrorCode.VALIDATION, detail="target_qty") from None
        if not 1 <= month <= 12:
            raise biz(ErrorCode.VALIDATION, detail="month")
        if not 0 <= qty <= TARGET_MAX:
            raise biz(ErrorCode.VALIDATION, detail="target_qty")
        plan[(code, f"{y}-{month:02d}")] = qty
    changed = 0
    now = util.now()
    with db.tx():
        for (code, ym), qty in plan.items():
            old = db.scalar(
                "SELECT target_qty FROM rpt_gen_target WHERE factory_code = %s AND ym = %s FOR UPDATE", code, ym
            )
            if qty == 0:
                if old is not None:
                    db.exec("DELETE FROM rpt_gen_target WHERE factory_code = %s AND ym = %s", code, ym)
                    changed += 1
            elif old is None or int(old) != qty:
                db.exec(
                    "INSERT INTO rpt_gen_target(factory_code, ym, target_qty, updated_by, updated_name, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE target_qty = VALUES(target_qty), "
                    "updated_by = VALUES(updated_by), updated_name = VALUES(updated_name), "
                    "updated_at = VALUES(updated_at)",
                    code,
                    ym,
                    qty,
                    cu.emp_no,
                    util.cut(cu.name or "", 64),
                    now,
                )
                changed += 1
        if changed:
            brief = "；".join(f"{c} {ym}={q or '清除'}" for (c, ym), q in sorted(plan.items()))
            audit.record(cu, audit.entry(audit.REPORT_GEN_TARGET).request(str(y)).count(changed).info(brief))
    out = year_targets(y)
    out["changed"] = changed
    return out
