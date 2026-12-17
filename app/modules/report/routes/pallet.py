"""0832托号登记（登记管理，2026-12-17 复制自 0832箱号登记，替换原托号登记的装托单接口）：
客户 0832 的多订单 PI 托号台账。
所有页面账户都可查看、登记（不按授权组织过滤）；每张 PI 的托号各自从 1 起、只在本 PI 内连续；
只能作废最新一批；已结单的 PI 只读。每步留操作痕迹。
只在 /api/report/pallet 下（路径沿用原托号登记），与号池、MES 接口无关。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import UserDep, download
from app.modules.report.schemas import PltBatchIn, PltPiIn
from app.modules.report.services import pallet, register

router = APIRouter(prefix="/report/pallet", tags=["report"])


@router.get(
    "",
    summary="总览：全部订单 PI（批次数、累计托数、当前最大托号、最后填写时间、状态）、合计、生产部门下拉、"
    "建议的下一张 PI 编号",
)
def plt_overview(cu: UserDep) -> dict:
    return pallet.overview()


@router.post("", summary="新建订单 PI：编号 0832-XXXX（4 位数字），不能与已有 PI 重复；新 PI 的托号从 1 开始")
def plt_pi_create(body: PltPiIn, cu: UserDep) -> dict:
    return pallet.create_pi(cu, body.pi_no)


@router.get(
    "/export",
    summary="导出 xlsx：pi_no 为一张 PI，不传为全部 PI；site_code 为一个生产部门，不传为全部生产部门；"
    "只含有效批次，按 PI、批次序号排列",
)
def plt_export(cu: UserDep, pi_no: str | None = None, site_code: str | None = None):
    name = f"0832托号登记_{pi_no.strip()}" if pi_no and pi_no.strip() else "0832托号登记_全部订单"
    if site_code and site_code.strip():
        name += f"_{site_code.strip()}"
    return download(name, pallet.export(pi_no, register.tz_offset(cu), site_code))


@router.get(
    "/{pi_no}",
    summary="一张 PI 的台账：有效批次（批次序号、生产部门、填写时间、托数、托号范围、操作人）、已作废的批次、"
    "生产部门分布",
)
def plt_pi_detail(pi_no: str, cu: UserDep) -> dict:
    return pallet.detail(pi_no)


@router.post(
    "/{pi_no}/batches",
    summary="生成下一批托号：锁本 PI → 起始 = 当前最大托号 + 1 → 记批次；带幂等键，重复提交返回原批次；"
    "已结单的 PI 拒绝",
)
def plt_generate(pi_no: str, body: PltBatchIn, cu: UserDep) -> dict:
    return pallet.generate(cu, pi_no, body.model_dump())


@router.post(
    "/{pi_no}/batches/{batch_id}/void", summary="作废最新一批：号段回收，下一批从它的起始托号重新起号；只能作废最新一批"
)
def plt_void(pi_no: str, batch_id: int, cu: UserDep) -> dict:
    return pallet.void(cu, pi_no, batch_id)


@router.post("/{pi_no}/close", summary="标记结单：台账只读，不能再追加、作废")
def plt_close(pi_no: str, cu: UserDep) -> dict:
    return pallet.set_status(cu, pi_no, close=True)


@router.post("/{pi_no}/reopen", summary="恢复进行中：可以再追加批次")
def plt_reopen(pi_no: str, cu: UserDep) -> dict:
    return pallet.set_status(cu, pi_no, close=False)


@router.post("/{pi_no}/delete", summary="删除订单 PI：只能删没有有效批次的 PI（有效批次先逐批作废）")
def plt_pi_delete(pi_no: str, cu: UserDep) -> dict:
    return pallet.delete_pi(cu, pi_no)
