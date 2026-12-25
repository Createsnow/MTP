"""SN 查询（F-18，只读，不能在这里转走号）。"""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import UserDep, download, page_of
from app.modules.sn.services import query
from app.schemas.common import Flag, OptInt

router = APIRouter(prefix="/sn", tags=["query"])


def _filter(
    factory_code: str | None = None,
    customer_code: str | None = None,
    pi: str | None = None,
    bill_no: str | None = None,
    material_code: str | None = None,
    length: str | None = None,
    status: str | None = None,
    sn: str | None = None,
    pi_all: Flag = None,
    seq_from: str | None = None,
    seq_to: str | None = None,
    code: str | None = None,
) -> query.Filter:
    """列表、导出前检查、导出共用一套查询条件；物料为空也是一个分组：传 material_code= 时按空物料查。
    code：完整 SN 或物料编码（页面上一个框），号池里有这个 SN 按 SN 查，否则按物料编码查（query.with_code）。"""
    f = query.Filter(
        factory_code=factory_code,
        customer_code=customer_code,
        pi_no=pi,
        bill_no=bill_no,
        material_code=material_code,
        length=length,
        status=status,
        sn=sn,
        pi_all=bool(pi_all),
        seq_from=seq_from,
        seq_to=seq_to,
    )
    return query.with_code(f, code)


FilterDep = Annotated[query.Filter, Depends(_filter)]


@router.get(
    "",
    summary="SN 明细；status 另可为 SUSPENDED（暂停交付）；"
    "seq_from / seq_to 按 PI 自己的流水范围查（须带 pi），附 range 小计",
)
def sn_list(cu: UserDep, f: FilterDep, page: OptInt = None, page_size: OptInt = None) -> dict:
    return query.list_items(cu, f, page_of(page, page_size))


@router.get("/export-check", summary="导出前：是否超过上限（超过只导出前 N 行）")
def sn_export_check(cu: UserDep, f: FilterDep) -> dict:
    return query.export_check(cu, f)


@router.get("/export", summary="导出 SN 明细 xlsx（列与 SN 导出统一，含组织编号与中文生产组织名称）")
def sn_export(cu: UserDep, f: FilterDep):
    return download("sn_export", query.export(cu, f))
