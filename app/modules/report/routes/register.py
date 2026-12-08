"""登记表（报表管理）：所有页面账户都可查看、新增、修改、删除、导入、导出（不按授权组织过滤）。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app.api.deps import UserDep, download, page_of, run_sync
from app.core.errors import ErrorCode, biz
from app.modules.report.schemas import RegisterIn
from app.modules.report.services import register
from app.schemas.common import OptDate, OptInt

router = APIRouter(prefix="/report/register", tags=["report"])


def _f(cu, keyword, line, operator, date_from, date_to) -> register.Filter:
    return register.Filter(keyword, line, operator, date_from, date_to, register.tz_offset(cu))


@router.get(
    "",
    summary="登记表：新登记的在前；按关键字（订单 / 打标贴日期 / 描述 / 备注）、线别 / 楼层、创建或修改人、"
    "创建或修改日期（账户时区）筛选",
)
def register_list(
    cu: UserDep,
    keyword: str | None = None,
    line: str | None = None,
    operator: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    return register.list_rows(_f(cu, keyword, line, operator, date_from, date_to), page_of(page, page_size))


@router.get("/export-check", summary="导出前：符合条件的行数（最多导出 20 万行）")
def register_export_check(
    cu: UserDep,
    keyword: str | None = None,
    line: str | None = None,
    operator: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
) -> dict:
    return register.export_check(_f(cu, keyword, line, operator, date_from, date_to))


@router.get("/export", summary="导出 xlsx：列与导入认的列名相同（可再导入），另带创建人 / 时间、修改人 / 时间")
def register_export(
    cu: UserDep,
    keyword: str | None = None,
    line: str | None = None,
    operator: str | None = None,
    date_from: OptDate = Query(None, alias="from"),
    date_to: OptDate = Query(None, alias="to"),
):
    return download("登记表", register.export(_f(cu, keyword, line, operator, date_from, date_to)))


@router.post("", summary="新增一行：订单必填；记创建人、创建时间")
def register_create(body: RegisterIn, cu: UserDep) -> dict:
    return register.create(cu, body.model_dump())


@router.post(
    "/import",
    summary="导入：请求体为 xlsx（application/octet-stream），file_name 为文件名；按列名认列（订单、打标贴日期、"
    "线别/楼层、描述、交期、发品质、品质OK、跟单、备注），订单为空的行跳过，全部追加，整个文件一个事务",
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
