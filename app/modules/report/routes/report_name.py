"""登记管理 · 报告命名排号（2026-12-18）：给电子档测试报告排名称（位置-文件类型-模式-周-年-周流水号；
各段可开关、换顺序，可加月、日、自定义）。
所有页面账户都可查看、生成（可批量；组织限授权组织）、修改（2026-12-28，排错了直接改、保留周流水号）、删除（可批量）、
维护下拉选项。每步留操作痕迹。
只在 /api/report/report-name 下，与号池、MES 接口无关。"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.deps import UserDep, download, run_sync
from app.core.errors import ErrorCode, biz
from app.modules.report.schemas import RnCreateIn, RnDeleteIn, RnOptionIn, RnOptionStateIn, RnUpdateIn
from app.modules.report.services import register, report_name, report_name_import
from app.schemas.common import OptInt

router = APIRouter(prefix="/report/report-name", tags=["report"])


def _filter(
    factory_code: str | None = None,
    location: str | None = None,
    file_type: str | None = None,
    mode_type: str | None = None,
    year: OptInt = None,
    week: OptInt = None,
    keyword: str | None = None,
) -> report_name.Filter:
    return report_name.Filter(factory_code, location, file_type, mode_type, year, week, keyword)


FilterDep = Annotated[report_name.Filter, Depends(_filter)]
_FILTER_DOC = (
    "按组织、工厂位置、产品文件类型、模式类型、年（2 位或 4 位）、周筛选；keyword 搜名称、创建人；已删除的不在内"
)


@router.get(
    "/options",
    summary="下拉与预览：可登记的组织（各带当前周、年）、工厂位置、模式类型、产品文件类型、当前周各位置已排到的流水号、"
    "已有记录的年份",
)
def rn_options(cu: UserDep) -> dict:
    return report_name.options(cu)


@router.get("/seq", summary="某工厂位置某年（2 位或 4 位）某周已排到的流水号（改了年 / 周时预览下一个名称用，不占号）")
def rn_seq(cu: UserDep, location: str | None = None, year: OptInt = None, week: OptInt = None) -> dict:
    return report_name.seq(location, year, week)


@router.get(
    "/preview",
    summary="按名称各段预览将生成的第一个、最后一个名称（不占号）：parts 为 JSON 数组 [{k, v}]，含义同生成",
)
def rn_preview(cu: UserDep, factory_code: str | None = None, qty: OptInt = None, parts: str | None = None) -> dict:
    return report_name.preview(cu, factory_code, qty, parts)


@router.post("/options", summary="新增下拉选项（kind = location 工厂位置 / mode 模式类型；所有页面账户）")
def rn_option_add(body: RnOptionIn, cu: UserDep) -> dict:
    return report_name.add_option(cu, body.kind, body.code)


@router.post("/options/state", summary="停用 / 启用下拉选项（只增不删；所有页面账户）")
def rn_option_state(body: RnOptionStateIn, cu: UserDep) -> dict:
    return report_name.set_option(cu, body.kind, body.code, body.enabled)


@router.get("", summary="报告名称列表（新的在前）：" + _FILTER_DOC)
def rn_list(cu: UserDep, f: FilterDep, page: OptInt = None, page_size: OptInt = None) -> dict:
    return report_name.search(f, page, page_size)


@router.get("/export", summary="导出 xlsx（按当前筛选，按创建先后排列）：" + _FILTER_DOC)
def rn_export(cu: UserDep, f: FilterDep):
    return download("报告命名排号", report_name.export(f, register.tz_offset(cu)))


@router.post(
    "",
    summary="生成报告名称（qty 个，1～50，连续流水号）：周、年默认取组织时区的当天，可传 year、week 手动指定，"
    "周流水号按「工厂位置 + 年 + 周」在行锁内自增；传 parts 时按各段的内容与顺序组成名称，"
    "流水号按其中的位置、年、月、周、日计数，也可手动填；带幂等键，重复提交返回原来那一批",
)
def rn_create(body: RnCreateIn, cu: UserDep) -> dict:
    return report_name.create(cu, body.model_dump())


@router.post(
    "/batch-delete",
    summary="删除（可批量，一次最多 500 条）：打删除标记，页面、查询、导出不再显示；名称与流水号不回收",
)
def rn_delete(body: RnDeleteIn, cu: UserDep) -> dict:
    return report_name.delete(cu, body.ids)


@router.get("/import/template", summary="导入模板（只有表头）")
def rn_import_template(cu: UserDep):
    return download("报告命名排号导入模板", report_name_import.template())


@router.post(
    "/import",
    summary="导入已有的报告名称：请求体为 xlsx（application/octet-stream），只检查列名，序号等其他列不读；"
    "check=true 只检查、返回逐行结果；否则整个文件一个事务导入（带幂等键 idem_key），已有的名称跳过；"
    "工厂位置、文件类型、模式有系统里没有的值、有没填名称和流水号的行而没带 auto=true（用户确认由系统排号）时都不导入",
)
async def rn_import(
    request: Request,
    cu: UserDep,
    factory_code: str | None = None,
    check: bool = False,
    file_name: str | None = None,
    idem_key: str | None = None,
    auto: bool = False,
) -> dict:
    n = request.headers.get("content-length")
    if n is not None and n.isdigit() and int(n) > register.MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=register.MAX_MB)
    body = await request.body()
    if check:
        return await run_sync(report_name_import.check, cu, factory_code, body)
    return await run_sync(report_name_import.import_rows, cu, factory_code, body, file_name, idem_key, auto)


# 修改（2026-12-28）：路径带记录 id，放在最后注册，上面的 /options、/export、/import 等照旧先匹配


@router.get(
    "/{rid}",
    summary="修改前读一条：名称各段（按顺序，带内容）、名称是否按这些段组成（导入时按文件原样登记的可能对不上）",
)
def rn_edit_info(rid: int, cu: UserDep) -> dict:
    return report_name.edit_info(rid)


@router.get(
    "/{rid}/preview",
    summary="修改预览（不占号）：parts 为 JSON 数组 [{k, v}]，含义同生成；返回修改后的名称、流水号、有没有改动、"
    "这一组已排到的流水号；这条自己的名称与流水号不算用过",
)
def rn_edit_preview(rid: int, cu: UserDep, parts: str | None = None) -> dict:
    return report_name.edit_preview(rid, parts)


@router.post(
    "/{rid}",
    summary="修改一条（所有页面账户）：按各段重新组成名称，规则同生成；流水号填了的须在这一组没被别的记录用过"
    "（含已删除），不填则接着这一组排；expect 为页面上看到的名称，期间别人改过就拒绝（REPORT_RN_CHANGED）；"
    "组织、创建人、创建时间不变；没有改动时不保存",
)
def rn_update(rid: int, body: RnUpdateIn, cu: UserDep) -> dict:
    return report_name.update(cu, rid, body.model_dump())
