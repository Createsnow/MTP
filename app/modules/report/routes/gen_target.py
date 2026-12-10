"""月度生成目标（首页 SN 生成排行榜的达成率）：所有页面账户可看，只有系统管理员可设置。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import UserDep
from app.modules.report.schemas import GenTargetIn
from app.modules.report.services import gen_target

router = APIRouter(prefix="/report/gen-target", tags=["report"])


@router.get("", summary="一年的月度生成目标（组织 × 月）与可设置的生产组织")
def gen_target_get(cu: UserDep, year: int) -> dict:
    return gen_target.year_targets(year)


@router.put("", summary="保存月度生成目标（只有系统管理员；目标为 0 或空 = 清除），留操作痕迹")
def gen_target_save(cu: UserDep, body: GenTargetIn) -> dict:
    return gen_target.save(cu, body.model_dump())
