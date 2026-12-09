from fastapi import APIRouter

from app.api.deps import UserDep
from app.modules.dashboard.services import dashboard, rank

router = APIRouter(tags=["audit"])


@router.get("/dashboard")
def dashboard_load(cu: UserDep) -> dict:
    return dashboard.load(cu)


@router.get("/dashboard/rank")
def dashboard_rank(cu: UserDep, period: str = "month", factory_code: str | None = None) -> dict:
    """SN 生成排行榜（只读，全局可看）：生产组织按 SN 生成数排名，PI 生成数 Top 10。

    period = today / week / month / year。"""
    return rank.load(cu, period, factory_code)
