"""登记表（报表管理）：所有页面账户都可查看、新增、修改、删除、导入、导出（不按授权组织过滤）；
新增列（列设置）只有系统管理员、管理员可以新增、修改、删除，所有页面账户都可读列。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import UserDep, download, page_of, require_role, run_sync
from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.modules.report.schemas import RegisterColIn, RegisterIn
from app.modules.report.services import register
from app.schemas.common import OptDate, OptInt

router = APIRouter(prefix="/report/register", tags=["report"])

#: 列设置（新增、修改、删除列）：系统管理员 + 管理员
ColManagerDep = Annotated[CurrentUser, Depends(require_role(util.ADMIN, util.MANAGER))]

_SORT_DOC = (
    "；sort 排序列（id、order_text、year_no、line_text、due_text、qc_sent_text、qc_ok_text、follow_text、"
    "created_at、updated_at 或新增列 c<id>），dir 为 asc / desc；空值排最后"
)


def _f(cu, keyword, line, operator, date_from, date_to, sort=None, direction=None) -> register.Filter:
    return register.Filter(keyword, line, operator, date_from, date_to, register.tz_offset(cu), sort, direction)


@router.get(
    "",
    summary="登记表：默认新登记的在前；按关键字（订单 / 打标贴日期 / 描述 / 备注）、线别 / 楼层、创建或修改人、"
    "创建或修改日期（账户时区）筛选" + _SORT_DOC,
)
def register_list(
    cu: UserDep,
    keyword: str | None = None,
    line: str | None = None,
    operator: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    sort: str | None = None,
    direction: str | None = Query(None, alias="dir"),
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    return register.list_rows(
        _f(cu, keyword, line, operator, date_from, date_to, sort, direction), page_of(page, page_size)
    )


@router.get("/export-check", summary="导出前：符合条件的行数（最多导出 20 万行）")
def register_export_check(
    cu: UserDep,
    keyword: str | None = None,
    line: str | None = None,
    operator: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    sort: str | None = None,
    direction: str | None = Query(None, alias="dir"),
) -> dict:
    return register.export_check(_f(cu, keyword, line, operator, date_from, date_to, sort, direction))


@router.get(
    "/export",
    summary="导出 xlsx：列与导入认的列名相同（可再导入，含年度与新增列），列顺序、行顺序与页面相同，"
    "另带创建人 / 时间、修改人 / 时间",
)
def register_export(
    cu: UserDep,
    keyword: str | None = None,
    line: str | None = None,
    operator: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    sort: str | None = None,
    direction: str | None = Query(None, alias="dir"),
):
    return download("登记表", register.export(_f(cu, keyword, line, operator, date_from, date_to, sort, direction)))


@router.get("/columns", summary="数据列（内置列与新增列按页面顺序）；所有页面账户可读")
def register_columns(cu: UserDep) -> dict:
    return register.columns()


@router.post("/columns", summary="新增一列（系统管理员、管理员）：列名、插在哪一列之后")
def register_col_create(body: RegisterColIn, cu: ColManagerDep) -> dict:
    return register.create_col(cu, body.model_dump())


@router.put("/columns/{col_id}", summary="修改一列（改名 / 移动；系统管理员、管理员）：带读到的 ver")
def register_col_update(col_id: int, body: RegisterColIn, cu: ColManagerDep) -> dict:
    return register.update_col(cu, col_id, body.model_dump())


@router.post("/columns/{col_id}/delete", summary="删除一列（系统管理员、管理员）：所有行在该列的值一并清除，留操作痕迹")
def register_col_delete(col_id: int, cu: ColManagerDep) -> dict:
    return register.delete_col(cu, col_id)


@router.post("", summary="新增一行：订单必填；记创建人、创建时间")
def register_create(body: RegisterIn, cu: UserDep) -> dict:
    return register.create(cu, body.model_dump())


@router.post(
    "/import",
    summary="导入：请求体为 xlsx（application/octet-stream），file_name 为文件名；按列名认列（订单、打标贴日期、"
    "线别/楼层、描述、交期、发品质、品质OK、跟单、备注、年度及新增列），订单为空的行跳过，全部追加，整个文件一个事务",
)
async def register_import(request: Request, cu: UserDep, file_name: str | None = None) -> dict:
    n = request.headers.get("content-length")
    if n is not None and n.isdigit() and int(n) > register.MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=register.MAX_MB)
    body = await request.body()
    return await run_sync(register.import_rows, cu, body, file_name)


@router.put("/{row_id}", summary="修改一行：带读到的 ver，别人已改过时拒绝；记修改人、修改时间")
def register_update(row_id: int, body: RegisterIn, cu: UserDep) -> dict:
    return register.update(cu, row_id, body.model_dump())


@router.post("/{row_id}/delete", summary="删除一行（留操作痕迹，痕迹里记被删行的内容）")
def register_delete(row_id: int, cu: UserDep) -> dict:
    return register.delete(cu, row_id)
