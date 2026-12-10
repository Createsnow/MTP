from fastapi import APIRouter

from app.api.deps import UserDep, download
from app.modules.dashboard.services import board, dashboard, rank
from app.modules.org.services import factories

router = APIRouter(tags=["audit"])


@router.get("/dashboard")
def dashboard_load(cu: UserDep) -> dict:
    return dashboard.load(cu)


@router.get("/dashboard/rank")
def dashboard_rank(cu: UserDep, period: str = "month", factory_code: str | None = None, basis: str = "gen") -> dict:
    """SN 生成排行榜（只读，全局可看）：生产组织按 SN 生成数排名，PI、客户生成数 Top 10，环比、同比、目标达成率。

    period = today / week / month / year；basis = gen 生成（默认）/ alloc 分配后才算（按分配时间、分配到的组织）。"""
    return rank.load(cu, period, factory_code, basis)


@router.get("/dashboard/trend")
def dashboard_trend(
    cu: UserDep, period: str = "month", factory_code: str | None = None, basis: str = "gen", cum: bool = False
) -> dict:
    """生成趋势（只读，全局可看）：今日按小时、本周 / 本月按天、本年按月，按生产组织分开，另给上期同一格作对照。

    basis 同排行榜；cum = 每日累计（本年也按天，另给各组织、合计、上期同期的逐格累加）。"""
    tz = factories.tz_offset(cu.factories)
    rank.period_range(period, tz)  # 校验 period
    return board.trend(period, tz, factory_code, basis, cum)


@router.get("/dashboard/org-status")
def dashboard_org_status(cu: UserDep) -> dict:
    """各组织状况（只读，全局可看，当前数据不分时段）：订单生成覆盖、交付漏斗、异常。"""
    return board.org_status()


@router.get("/dashboard/rank/export")
def dashboard_rank_export(cu: UserDep, period: str = "month", factory_code: str | None = None, basis: str = "gen"):
    """排行榜导出 xlsx：组织排行、PI 排行、客户排行（本时段全部）与各组织状况；basis 同排行榜。"""
    tz = factories.tz_offset(cu.factories)
    rank.period_range(period, tz)
    rank.check_basis(basis)
    name, body = board.export(period, tz, factory_code, basis)
    return download(name, body)
