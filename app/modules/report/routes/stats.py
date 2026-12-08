"""SN 生成报表（报表管理，只读）：所有页面账户都可看全部生产组织（不按授权组织过滤），可按生产组织筛选。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import UserDep, download, page_of
from app.modules.report.services import register, stats
from app.schemas.common import OptDate, OptInt

router = APIRouter(prefix="/report", tags=["report"])


def _f(cu, factory_code, pi, bill_no, material, date_from, date_to) -> stats.Filter:
    return stats.Filter(factory_code, pi, bill_no, material, date_from, date_to, register.tz_offset(cu))


@router.get(
    "/gen-rank",
    summary="生成批次排行：dim = bill（按单据，默认）/ pi；sort = batches（批次数多的在前，默认）/ order（生成顺序）；"
    "批次 = 成功的生成任务；按生产组织、PI、单据、生成日期（账户时区）筛选",
)
def gen_rank(
    cu: UserDep,
    dim: str | None = None,
    sort: str | None = None,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    f = _f(cu, factory_code, pi, bill_no, None, date_from, date_to)
    return stats.rank(f, dim, sort, page_of(page, page_size))


@router.get("/gen-rank/export-check", summary="生成批次排行导出前：行数（最多 20 万行）")
def gen_rank_export_check(
    cu: UserDep,
    dim: str | None = None,
    sort: str | None = None,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
) -> dict:
    return stats.export_check("rank", _f(cu, factory_code, pi, bill_no, None, date_from, date_to), dim, sort)


@router.get("/gen-rank/export", summary="生成批次排行导出 xlsx（顺序同页面）")
def gen_rank_export(
    cu: UserDep,
    dim: str | None = None,
    sort: str | None = None,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
):
    f = _f(cu, factory_code, pi, bill_no, None, date_from, date_to)
    return download("生成批次排行", stats.rank_export(f, dim, sort))


@router.get(
    "/gen-detail",
    summary="PI 订单生成明细：一个物料行一行（组织、PI、生产订单、料号、项次、SN 数量 = 生成 + 导入）；"
    "按生产组织、PI、单据、料号筛选；另返回合计",
)
def gen_detail(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material: str | None = None,
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    return stats.detail(_f(cu, factory_code, pi, bill_no, material, None, None), page_of(page, page_size))


@router.get("/gen-detail/export-check", summary="PI 订单生成明细导出前：行数（最多 20 万行）")
def gen_detail_export_check(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material: str | None = None,
) -> dict:
    return stats.export_check("detail", _f(cu, factory_code, pi, bill_no, material, None, None))


@router.get("/gen-detail/export", summary="PI 订单生成明细导出 xlsx")
def gen_detail_export(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material: str | None = None,
):
    return download("PI订单生成明细", stats.detail_export(_f(cu, factory_code, pi, bill_no, material, None, None)))
