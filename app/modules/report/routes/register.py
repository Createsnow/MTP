"""SN号登记（原登记表，登记管理）：所有页面账户都可查看、新增、修改、删除、导入、导出（不按授权组织过滤），
可新增、修改、删除列（列设置），可后退、前进、撤销某条提交、发布版本、回滚（整表或单行）；每步留操作痕迹。"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app.api.deps import UserDep, download, page_of, run_sync
from app.core.errors import ErrorCode, biz
from app.modules.report.schemas import CommitRefIn, ExpectIn, RegisterColIn, RegisterIn, ReleaseIn
from app.modules.report.services import history, register
from app.schemas.common import OptDate, OptInt

router = APIRouter(prefix="/report/register", tags=["report"])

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
    return download("SN号登记", register.export(_f(cu, keyword, line, operator, date_from, date_to, sort, direction)))


@router.get("/columns", summary="数据列（内置列与新增列按页面顺序）；所有页面账户可读")
def register_columns(cu: UserDep) -> dict:
    return register.columns()


@router.post("/columns", summary="新增一列：列名、插在哪一列之后（记一条提交）")
def register_col_create(body: RegisterColIn, cu: UserDep) -> dict:
    return register.create_col(cu, body.model_dump())


@router.put("/columns/{col_id}", summary="修改一列（改名 / 移动）：带读到的 ver（记一条提交）")
def register_col_update(col_id: int, body: RegisterColIn, cu: UserDep) -> dict:
    return register.update_col(cu, col_id, body.model_dump())


@router.post("/columns/{col_id}/delete", summary="删除一列：只标删除，各行的值保留，后退 / 回滚时列和值一起回来")
def register_col_delete(col_id: int, cu: UserDep) -> dict:
    return register.delete_col(cu, col_id)


# ---------------------------------------------------------------- 提交记录：后退、前进、撤销、发布、回滚


@router.get("/history", summary="提交记录（新的在前）：每次改动一条；row_id 只看改过这一行的；带现在后退 / 前进的对象")
def register_history(cu: UserDep, row_id: OptInt = None, page: OptInt = None, page_size: OptInt = None) -> dict:
    return history.commits(page_of(page, page_size), row_id)


@router.get("/history/head", summary="最新提交 id，以及现在后退 / 前进各会撤销 / 重做哪一条")
def register_history_head(cu: UserDep) -> dict:
    return history.head()


@router.get("/history/{commit_id}", summary="一条提交的改动明细：改了哪些行 / 列，改前、改后的内容")
def register_commit_detail(commit_id: int, cu: UserDep) -> dict:
    return history.commit_detail(commit_id)


@router.post("/undo", summary="后退：撤销最近一条仍有效的提交；带页面上显示的 expect_id，期间别人又改了就拒绝")
def register_undo(body: ExpectIn, cu: UserDep) -> dict:
    return history.undo(cu, body.expect_id)


@router.post("/redo", summary="前进：重做最近一次后退（后退之后有新提交时不能前进）")
def register_redo(body: ExpectIn, cu: UserDep) -> dict:
    return history.redo(cu, body.expect_id)


@router.post("/history/{commit_id}/revert", summary="撤销某一条提交：它改过的行 / 列之后又被改过时拒绝")
def register_revert(commit_id: int, cu: UserDep) -> dict:
    return history.revert(cu, commit_id)


@router.post("/rollback", summary="整表回滚到某条提交之后（或某个发布版本）的样子；回滚本身也是一条提交，可再后退")
def register_rollback(body: CommitRefIn, cu: UserDep) -> dict:
    return history.rollback(cu, body.commit_id)


@router.get("/releases", summary="发布的版本（新的在前）")
def register_releases(cu: UserDep) -> dict:
    return history.releases()


@router.post("/releases", summary="发布：给当前最新的提交起名（版本），之后可回滚到这个版本")
def register_release(body: ReleaseIn, cu: UserDep) -> dict:
    return history.release(cu, body.model_dump())


# ---------------------------------------------------------------- 行


@router.post("", summary="新增一行：至少填一列（不要求订单）；记创建人、创建时间")
def register_create(body: RegisterIn, cu: UserDep) -> dict:
    return register.create(cu, body.model_dump())


@router.post(
    "/import",
    summary="导入：请求体为 xlsx（application/octet-stream），file_name 为文件名；按列名认列（订单、打标贴日期、"
    "线别/楼层、描述、交期、发品质、品质OK、跟单、备注、年度及新增列），认出哪些列导哪些列（不要求有订单列），"
    "认出的列全空的行跳过，全部追加，整个文件一个事务",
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


@router.get("/{row_id}/history", summary="一行的历史版本（新的在前），含已删除的行")
def register_row_history(row_id: int, cu: UserDep) -> dict:
    return history.row_history(row_id)


@router.post("/{row_id}/restore", summary="单行恢复到某条提交之后这一行的样子（已删除的行按原 id 恢复）")
def register_row_restore(row_id: int, body: CommitRefIn, cu: UserDep) -> dict:
    return history.restore_row(cu, row_id, body.commit_id)
