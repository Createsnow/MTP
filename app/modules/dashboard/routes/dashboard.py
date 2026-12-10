from fastapi import APIRouter

from app.api.deps import UserDep, download
from app.modules.dashboard.services import board, dashboard, rank
from app.modules.org.services import factories

router = APIRouter(tags=["audit"])


@router.get("/dashboard")
def dashboard_load(cu: UserDep) -> dict:
    return dashboard.load(cu)


@router.get("/dashboard/rank")
def dashboard_rank(cu: UserDep, period: str = "month", factory_code: str | None = None) -> dict:
    """SN 生成排行榜（只读，全局可看）：生产组织按 SN 生成数排名，PI、客户生成数 Top 10，环比、同比、目标达成率。

    period = today / week / month / year。"""
    return rank.load(cu, period, factory_code)


@router.get("/dashboard/trend")
def dashboard_trend(cu: UserDep, period: str = "month", factory_code: str | None = None) -> dict:
    """生成趋势（只读，全局可看）：今日按小时、本周 / 本月按天、本年按月，按生产组织分开，另给上期同一格作对照。"""
    tz = factories.tz_offset(cu.factories)
    rank.period_range(period, tz)  # 校验 period
    return board.trend(period, tz, factory_code)


@router.get("/dashboard/org-status")
def dashboard_org_status(cu: UserDep) -> dict:
    """各组织状况（只读，全局可看，当前数据不分时段）：订单生成覆盖、交付漏斗、异常。"""
    return board.org_status()


@router.get("/dashboard/rank/export")
def dashboard_rank_export(cu: UserDep, period: str = "month", factory_code: str | None = None):
    """排行榜导出 xlsx：组织排行、PI 排行、客户排行（本时段全部）与各组织状况。"""
    tz = factories.tz_offset(cu.factories)
    rank.period_range(period, tz)
    name, body = board.export(period, tz, factory_code)
    return download(name, body)
