"""SN 报表（报表管理，只读，执行订单批次数排行榜）：所有页面账户都可看全部生产组织，可按生产组织筛选。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import UserDep, download, page_of
from app.modules.report.services import register, stats
from app.schemas.common import OptDate, OptInt

router = APIRouter(prefix="/report", tags=["report"])


def _f(cu, factory_code, pi, bill_no, date_from, date_to) -> stats.Filter:
    return stats.Filter(factory_code, pi, bill_no, date_from, date_to, register.tz_offset(cu))


@router.get(
    "/sn",
    summary="SN 报表（执行订单批次数排行榜）：一张生产订单一行（排名、组织、PI、生成批次数、生成枚数、第一次 / 最近一次"
    "生成时间）；批次数多的在前，同数按 PI 最近生成时间从近到远；批次 = 成功的生成任务；按生产组织、PI、单据、"
    "生成日期（账户时区，只统计该时段的批次）筛选；另返回合计",
)
def sn_report(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    return stats.report(_f(cu, factory_code, pi, bill_no, date_from, date_to), page_of(page, page_size))


@router.get("/sn/export-check", summary="SN 报表导出前：行数（最多 20 万行）")
def sn_report_export_check(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
) -> dict:
    return stats.export_check(_f(cu, factory_code, pi, bill_no, date_from, date_to))


@router.get("/sn/export", summary="SN 报表导出 xlsx（顺序同页面）")
def sn_report_export(
    cu: UserDep,
    factory_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
):
    f = _f(cu, factory_code, pi, bill_no, date_from, date_to)
    return download("SN报表", stats.report_export(f))
