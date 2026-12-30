"""SN 导入：系统管理员、普通操作员（只能导入授权组织的单据）。

上传的 xlsx 直接作请求体（Content-Type: application/octet-stream），文件名放在查询参数 file_name；
先 /check 检查（不落库），再「确定导入」POST /sn-import（有一行不能导入整个文件都不导入）。
表头按列名认列（顺序不限，其他列不读；旧模板的列照旧认），见 sn_import.COLUMNS。
"""

from fastapi import APIRouter, Request

from app.api.deps import OperatorDep, download, page_of, run_sync
from app.core.errors import ErrorCode, biz
from app.modules.sn.services import sn_import
from app.schemas.common import OptInt
from app.schemas.gen import ImportDeleteIn

router = APIRouter(prefix="/sn-import", tags=["sn-import"])


async def _content(request: Request) -> bytes:
    """读请求体；超过上限直接拒绝（按 Content-Length 先挡，再按实际长度）。"""
    n = request.headers.get("content-length")
    if n is not None and n.isdigit() and int(n) > sn_import.MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=sn_import.MAX_MB)
    body = await request.body()
    if len(body) > sn_import.MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=sn_import.MAX_MB)
    return body


@router.get(
    "/template",
    summary="导入模板 xlsx：11 列（见 sn_import.HEADERS；SN2、SN2十进制流水号、米数、产品单位 选填，"
    "米数、产品单位没填按物料行带出）；旧模板的另 5 列（PI、ERP行号、流水号、生产组织编号、生产组织）模板不列，"
    "文件里有时照旧检查",
)
def import_template(cu: OperatorDep):
    return download("SN导入模板", sn_import.template())


@router.post(
    "/check",
    summary="检查导入文件（不落库）：请求体为 xlsx；返回总行数、可导入行数、问题行（逐行列出原因）",
)
async def import_check(request: Request, cu: OperatorDep) -> dict:
    return await run_sync(sn_import.check, cu, await _content(request))


@router.post(
    "",
    summary="确定导入：请求体为 xlsx，file_name 为文件名；重新检查，有问题行整个文件不导入，否则全部登记",
)
async def import_run(request: Request, cu: OperatorDep, file_name: str | None = None) -> dict:
    return await run_sync(sn_import.run, cu, await _content(request), file_name)


@router.get(
    "/imports/{import_no}",
    summary="整单删除确认：导入单里还在原单上的号（要删的号，状态不限）的枚数、各状态枚数、待分配 / 已分配枚数、"
    "涉及的 PI、单据与生产组织、要作废的交付批次",
)
def import_summary(import_no: str, cu: OperatorDep) -> dict:
    return sn_import.summary(cu, import_no)


@router.post(
    "/imports/{import_no}/delete",
    summary="整单删除：导入单里还在原单上的号（状态不限）与生成页删号一样删除（存档、作废未确认的批次、导入记录标为"
    "已删除，之后可重新导入）；转到别的单据的号不删。请求体可带原因 reason（选填）",
)
def import_delete(import_no: str, cu: OperatorDep, body: ImportDeleteIn | None = None) -> dict:
    return sn_import.delete(cu, import_no, body.reason if body else None)


@router.get(
    "/items",
    summary="已导入的号（新的在前，只列没删除、还在原单上的号）：按 PI、单据编号、SN（前缀）、导入单号筛选，分页",
)
def import_items(
    cu: OperatorDep,
    pi: str | None = None,
    bill_no: str | None = None,
    sn: str | None = None,
    import_no: str | None = None,
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    f = sn_import.Filter(pi_no=pi, bill_no=bill_no, sn=sn, import_no=import_no)
    return sn_import.items(cu, f, page_of(page, page_size))


@router.get(
    "/imports",
    summary="已导入的号按导入单号汇总（新的在前，只算没删除、还在原单上的号）：PI、单据、枚数、待分配 / 已分配枚数；"
    "筛选同 /items",
)
def import_list(
    cu: OperatorDep,
    pi: str | None = None,
    bill_no: str | None = None,
    sn: str | None = None,
    import_no: str | None = None,
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    f = sn_import.Filter(pi_no=pi, bill_no=bill_no, sn=sn, import_no=import_no)
    return sn_import.imports(cu, f, page_of(page, page_size))
