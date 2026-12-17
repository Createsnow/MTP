"""托号登记（登记管理，2026-12-17）：按装托单登记托号、托上的箱号段、托盘尺寸 / 材质 / 重量。
所有页面账户都可查看、登记（不按授权组织过滤）；已结单的装托单只读；每步留操作痕迹。
只在 /api/report/pallet 下，与号池、MES 接口无关。计算规则见 services/pallet_calc.py。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import UserDep, download
from app.modules.report.schemas import (
    PltBatchCreateIn,
    PltBatchDeleteIn,
    PltBatchUpdateIn,
    PltCopyIn,
    PltGroupIn,
    PltMoveIn,
    PltPalletIn,
    PltSplitIn,
)
from app.modules.report.services import pallet

router = APIRouter(prefix="/report/pallet", tags=["report"])


@router.get("", summary="总览：装托单（最后修改的在前），可按装托单号 / 客户 / 托上的 PI、生产单号搜索；合计；材质下拉")
def plt_overview(cu: UserDep, kw: str | None = None, status: str | None = None) -> dict:
    return pallet.overview(kw, status)


@router.post("", summary="新建装托单：装托单号（不能重复）、客户、托号显示（序号 / 序号/总托数）、起始托号、计划总托数")
def plt_group_create(body: PltGroupIn, cu: UserDep) -> dict:
    return pallet.create_group(cu, body.model_dump())


@router.get("/export", summary="导出 xlsx：group_id 为一张装托单，不传为全部；每段箱号一行，托盘信息写在每托第一行")
def plt_export(cu: UserDep, group_id: int | None = None):
    name = "托号登记_全部装托单"
    if group_id is not None:
        name = f"托号登记_{pallet.detail(group_id)['group']['group_no']}"
    return download(name, pallet.export(group_id))


@router.get(
    "/{gid}", summary="一张装托单：设置与合计、全部托（箱号段、箱数、数量、重量、体积）、按 PI 汇总、箱号重叠与空托号"
)
def plt_detail(gid: int, cu: UserDep) -> dict:
    return pallet.detail(gid)


@router.post("/{gid}", summary="修改装托单设置（核对 ver）；改起始托号时全部托按顺序重新编号")
def plt_group_update(gid: int, body: PltGroupIn, cu: UserDep) -> dict:
    return pallet.update_group(cu, gid, body.model_dump())


@router.post("/{gid}/close", summary="结单：装托单只读")
def plt_close(gid: int, cu: UserDep) -> dict:
    return pallet.set_status(cu, gid, close=True)


@router.post("/{gid}/reopen", summary="恢复进行中")
def plt_reopen(gid: int, cu: UserDep) -> dict:
    return pallet.set_status(cu, gid, close=False)


@router.post("/{gid}/delete", summary="删除装托单：只能删没有托的")
def plt_group_delete(gid: int, cu: UserDep) -> dict:
    return pallet.delete_group(cu, gid)


@router.post("/{gid}/renumber", summary="重排托号：按现有顺序从起始托号起连续编号（补上空号）")
def plt_renumber(gid: int, cu: UserDep) -> dict:
    return pallet.renumber(cu, gid)


@router.post(
    "/{gid}/pallets/split",
    summary="按每托箱数自动拆托：一段箱号依次装托、最后一托装余数；dry_run 只预览；带幂等键",
)
def plt_split(gid: int, body: PltSplitIn, cu: UserDep) -> dict:
    return pallet.split(cu, gid, body.model_dump())


@router.post(
    "/{gid}/pallets/batch-create",
    summary="批量加托（手工加托、从 Excel 粘贴）：可插在某个托号之后（后面的托号顺延）；dry_run 只预览；带幂等键",
)
def plt_batch_create(gid: int, body: PltBatchCreateIn, cu: UserDep) -> dict:
    return pallet.batch_create(cu, gid, body.model_dump())


@router.post("/{gid}/pallets/batch-update", summary="勾选的多托把同一列改成同一个值")
def plt_batch_update(gid: int, body: PltBatchUpdateIn, cu: UserDep) -> dict:
    return pallet.batch_update(cu, gid, body.model_dump())


@router.post("/{gid}/pallets/batch-delete", summary="删除勾选的托；默认后面的托号前移、保持连续")
def plt_batch_delete(gid: int, body: PltBatchDeleteIn, cu: UserDep) -> dict:
    return pallet.batch_delete(cu, gid, body.model_dump())


@router.post("/{gid}/pallets/{pid}", summary="修改一托（核对 ver）：托盘信息与箱号段整体改写")
def plt_update(gid: int, pid: int, body: PltPalletIn, cu: UserDep) -> dict:
    return pallet.update_pallet(cu, gid, pid, body.model_dump())


@router.post("/{gid}/pallets/{pid}/copy", summary="复制一托为 N 托，插在它后面；可让箱号段依次顺延（续装）")
def plt_copy(gid: int, pid: int, body: PltCopyIn, cu: UserDep) -> dict:
    return pallet.copy(cu, gid, pid, body.model_dump())


@router.post("/{gid}/pallets/{pid}/move", summary="把一托挪到某个托号，中间的托依次让位")
def plt_move(gid: int, pid: int, body: PltMoveIn, cu: UserDep) -> dict:
    return pallet.move(cu, gid, pid, body.model_dump())
