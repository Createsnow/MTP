"""SN 报表（报表管理，只读）：所有页面账户都可看全部生产组织（不按授权组织过滤），可按生产组织筛选。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import UserDep, download, page_of
from app.modules.report.services import register, stats
from app.schemas.common import OptDate, OptInt

router = APIRouter(prefix="/report", tags=["report"])


def _f(cu, factory_code, pi, bill_no, material, date_from, date_to) -> stats.Filter:
    return stats.Filter(factory_code, pi, bill_no, material, date_from, date_to, register.tz_offset(cu))


@router.get(
    "/sn",
    summary="SN 报表：一个物料行一行（组织、PI、生产订单、料号、项次、SN 数量 = 生成 + 导入、单据的生成批次数与最近"
    "生成时间）；按 PI 的最近生成时间从近到远排；按生产组织、PI、单据、料号、最近生成日期（账户时区）筛选；另返回合计",
)
def sn_report(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    return stats.report(_f(cu, factory_code, pi, bill_no, material, date_from, date_to), page_of(page, page_size))


@router.get("/sn/export-check", summary="SN 报表导出前：行数（最多 20 万行）")
def sn_report_export_check(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
) -> dict:
    return stats.export_check(_f(cu, factory_code, pi, bill_no, material, date_from, date_to))


@router.get("/sn/export", summary="SN 报表导出 xlsx（顺序同页面）")
def sn_report_export(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
):
    f = _f(cu, factory_code, pi, bill_no, material, date_from, date_to)
    return download("SN报表", stats.report_export(f))
