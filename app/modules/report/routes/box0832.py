"""0832箱号登记（登记管理，2026-12-15）：客户 0832 的多订单 PI 箱号台账。
所有页面账户都可查看、登记（不按授权组织过滤）；每张 PI 的箱号各自从 1 起、只在本 PI 内连续；
只能作废最新一批；已结单的 PI 只读。每步留操作痕迹。
只在 /api/report/box0832 下，与号池、MES 接口无关。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import UserDep, download
from app.modules.report.schemas import BoxBatchIn, BoxPiIn
from app.modules.report.services import box0832, register

router = APIRouter(prefix="/report/box0832", tags=["report"])


@router.get(
    "",
    summary="总览：全部订单 PI（批次数、累计箱数、当前最大箱号、最后填写时间、状态）、合计、生产部门下拉、"
    "建议的下一张 PI 编号",
)
def box_overview(cu: UserDep) -> dict:
    return box0832.overview()


@router.post("", summary="新建订单 PI：编号 0832-XXXX（4 位数字），不能与已有 PI 重复；新 PI 的箱号从 1 开始")
def box_pi_create(body: BoxPiIn, cu: UserDep) -> dict:
    return box0832.create_pi(cu, body.pi_no)


@router.post(
    "/demo",
    summary="载入示例数据（需求 demo 的 3 张 PI / 19 批 / 774 箱）：逐批走正常生成逻辑；已存在的 PI 跳过不覆盖；"
    "仅系统管理员、管理员",
)
def box_load_demo(cu: UserDep) -> dict:
    return box0832.load_demo(cu)


@router.get(
    "/export",
    summary="导出 xlsx：pi_no 为一张 PI，不传为全部 PI；site_code 为一个生产部门，不传为全部生产部门；"
    "只含有效批次，按 PI、批次序号排列",
)
def box_export(cu: UserDep, pi_no: str | None = None, site_code: str | None = None):
    name = f"0832箱号登记_{pi_no.strip()}" if pi_no and pi_no.strip() else "0832箱号登记_全部订单"
    if site_code and site_code.strip():
        name += f"_{site_code.strip()}"
    return download(name, box0832.export(pi_no, register.tz_offset(cu), site_code))


@router.get(
    "/{pi_no}",
    summary="一张 PI 的台账：有效批次（批次序号、生产部门、填写时间、箱数、箱号范围、操作人）、已作废的批次、"
    "生产部门分布",
)
def box_pi_detail(pi_no: str, cu: UserDep) -> dict:
    return box0832.detail(pi_no)


@router.post(
    "/{pi_no}/batches",
    summary="生成下一批箱号：锁本 PI → 起始 = 当前最大箱号 + 1 → 记批次；带幂等键，重复提交返回原批次；"
    "已结单的 PI 拒绝",
)
def box_generate(pi_no: str, body: BoxBatchIn, cu: UserDep) -> dict:
    return box0832.generate(cu, pi_no, body.model_dump())


@router.post(
    "/{pi_no}/batches/{batch_id}/void", summary="作废最新一批：号段回收，下一批从它的起始箱号重新起号；只能作废最新一批"
)
def box_void(pi_no: str, batch_id: int, cu: UserDep) -> dict:
    return box0832.void(cu, pi_no, batch_id)


@router.post("/{pi_no}/close", summary="标记结单：台账只读，不能再追加、作废")
def box_close(pi_no: str, cu: UserDep) -> dict:
    return box0832.set_status(cu, pi_no, close=True)


@router.post("/{pi_no}/reopen", summary="恢复进行中：可以再追加批次")
def box_reopen(pi_no: str, cu: UserDep) -> dict:
    return box0832.set_status(cu, pi_no, close=False)


@router.post("/{pi_no}/delete", summary="删除订单 PI：只能删没有有效批次的 PI（有效批次先逐批作废）")
def box_pi_delete(pi_no: str, cu: UserDep) -> dict:
    return box0832.delete_pi(cu, pi_no)
