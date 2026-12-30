"""SN 生成与删号（F-09、F-10）：系统管理员、普通操作员（只含授权组织的单据）。分配见 allocation。"""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import OperatorDep, download, page_of
from app.modules.order.services import line_void, orders
from app.modules.sn.services import deletion, dual, generate, workbench
from app.schemas.common import OptInt
from app.schemas.gen import DeleteIn, DualIn, PreviewIn, RevokeConfigIn, RunIn, Sn2OffIn, VoidRuleIn

router = APIRouter(prefix="/generate", tags=["generate"])


@router.get(
    "/pis",
    summary="生成页 PI 列表：状态、行上按钮依据、上方汇总；tab = TO_GENERATE（含生成中）/ GENERATED；"
    "与订单页同一排序（单据修改日期新的在前）。传 page 时服务端分页（另给 total、page、page_size），"
    "factory_code = 只列含该生产组织单据的 PI；不传 page 时一次返回最多 500 张（与原来相同）",
)
def gen_pis(
    cu: OperatorDep,
    q: str | None = None,
    tab: str | None = None,
    factory_code: str | None = None,
    page: OptInt = None,
    page_size: OptInt = None,
) -> dict:
    return workbench.pis(
        cu, q, tab, by_modify=True, factory=factory_code, page=None if page is None else page_of(page, page_size)
    )


@router.get("/context", summary="生成详情（只给单据时取其 PI）：单据与物料行、规则、生成任务、空号段")
def gen_context(cu: OperatorDep, pi: str | None = None, bill_no: str | None = None) -> dict:
    return workbench.context(cu, pi, bill_no)


@router.post(
    "/dual",
    summary="PI 双 SN 开关（作用于整张 PI）：开启后每件同时生成第一 SN 与第二 SN；"
    "本 PI 下有号时不能改，须全部删号后才能修改",
)
def gen_dual(body: DualIn, cu: OperatorDep) -> dict:
    return dual.set_dual(cu, body.pi_no, bool(body.dual))


@router.post(
    "/sn2-off",
    summary="物料行 SN2 生成 / 不生成（双 SN 的 PI）：off = true 不生成 SN2（只生成 SN1），false 生成（默认）；"
    "物料行有号时不能改",
)
def gen_sn2_off(body: Sn2OffIn, cu: OperatorDep) -> dict:
    lines = [x.model_dump() for x in body.lines or []]
    return dual.set_sn2_off(cu, body.pi_no, lines, bool(body.off))


@router.post(
    "/preview",
    summary="预演：范围内物料行整行生成 → 起止号、各物料行数量与号段；不能生成时逐行列出原因。"
    "流水来源 seq_mode = MAX（从最大号 + 1 起）/ RANGE（seq_start～seq_end 内的空号段与未使用的号，"
    "不够时从最大号之后接着编）；双 SN 第二 SN 的流水 seq2_mode = FOLLOW（跟随第一 SN，默认）/ MAX、RANGE（独立编号）",
)
def gen_preview(body: PreviewIn, cu: OperatorDep) -> dict:
    lines = [x.model_dump() for x in body.lines or []]
    return generate.preview(
        cu,
        body.pi_no,
        body.scope,
        body.bills,
        lines,
        body.seq_mode,
        body.seq_start,
        body.seq_end,
        body.seq_gaps,
        body.seq2_mode,
        body.seq2_start,
        body.seq2_end,
        body.seq2_gaps,
    )


@router.get(
    "/gaps",
    summary="空号段：前缀流水 1～最大号之间没有号的连续段（删号腾出），最大号与下一个号；"
    "bills 给出时按这些单据用的前缀（须同一个前缀），否则按 PI 默认规则的前缀；slot = 2 为第二 SN 的",
)
def gen_gaps(
    cu: OperatorDep, pi: str | None = None, bills: Annotated[list[str] | None, Query()] = None, slot: OptInt = None
) -> dict:
    return generate.gaps(pi, cu, bills, slot)


@router.get(
    "/segments",
    summary="单据号段：已用号段（单据现有的号按物料行分开、行内按流水连续合并，转入的号单独成段）、"
    "空闲号段（本单据删号腾出、没有号占用的流水）",
)
def gen_segments(cu: OperatorDep, pi: str | None = None, bill_no: str | None = None) -> dict:
    return generate.bill_segments(cu, pi, bill_no)


@router.get(
    "/segments/sns",
    summary="号段 SN 明细：单据（给 bill_seq 时只看该物料行）在流水归属 PI 的 start～end 内的号（给 seq_prefix 时只看"
    "这个前缀的），按流水排、分页",
)
def gen_segment_sns(
    cu: OperatorDep,
    pi: str | None = None,
    bill_no: str | None = None,
    seq_pi: str | None = None,
    start: OptInt = None,
    end: OptInt = None,
    page: OptInt = None,
    size: OptInt = None,
    bill_seq: OptInt = None,
    seq_prefix: str | None = None,
) -> dict:
    return generate.segment_sns(cu, pi, bill_no, seq_pi, start, end, page, size, bill_seq, seq_prefix)


@router.post(
    "/run",
    summary="凭预演令牌生成：数量不大时当场完成，否则返回 RUNNING，轮询进度；预演有重号时须带 skip_dups = true"
    "（跳过这些号继续生成）",
)
def gen_run(body: RunIn, cu: OperatorDep) -> dict:
    return generate.generate(cu, body.token, bool(body.skip_dups))


@router.get("/dups-export", summary="导出预演的重号明细（xlsx）：SN、流水、第一/第二 SN、物料行、和谁重号")
def gen_dups_export(cu: OperatorDep, token: str | None = None):
    return download("dup_sns", generate.dup_export(cu, token))


@router.get("/jobs", summary="生成任务（最近 N 条）")
def gen_jobs(cu: OperatorDep, pi: str, limit: OptInt = None) -> list:
    return generate.jobs(pi, 20 if limit is None else limit, cu.read_factories(None))


@router.get("/batches/{batch}", summary="一次生成的进度：百分比、已生成 / 总数、已写到的号、速度、预计剩余时间")
def gen_progress(batch: str, cu: OperatorDep) -> dict:
    return generate.progress(batch, cu)


@router.post("/batches/{batch}/cancel", summary="取消生成：已写入的号全部删除，任务记为已取消")
def gen_cancel(batch: str, cu: OperatorDep) -> dict:
    return generate.cancel(cu, batch)


@router.post(
    "/delete/preview",
    summary="删号确认框：范围（单据 / 物料行 / SN 起止号）内要删的枚数、各状态枚数、生产组织、物料行、要作废重建的批次",
)
def gen_delete_preview(body: DeleteIn, cu: OperatorDep) -> dict:
    lines = [x.model_dump() for x in body.lines or []]
    return deletion.preview(cu, body.pi_no, body.bills, lines, body.start_sn, body.end_sn)


@router.post(
    "/delete",
    summary="删号：删除范围内挂在本 PI 下的号（状态不限），额度还给号现在挂的物料行，"
    "删的是前缀最后一段时前缀最大号退回（不留空号段），删中间或前面的号留下空号段；"
    "号所在的未确认或失败批次作废重建；原因选填（不填记「生成页删除 SN」）",
)
def gen_delete(body: DeleteIn, cu: OperatorDep) -> dict:
    lines = [x.model_dump() for x in body.lines or []]
    return deletion.delete(cu, body.pi_no, body.bills, lines, body.start_sn, body.end_sn, body.reason)


@router.get(
    "/deleted",
    summary="删号记录（新的在前）：删除单号、枚数、起止号、单据、原因、操作人与时间；"
    "管理员、普通操作员只看授权组织的号（待分配的按所在单据的组织）",
)
def gen_deleted(cu: OperatorDep, pi: str | None = None) -> list:
    return deletion.deleted(pi, facs=cu.read_factories(None))


@router.post(
    "/revoke-config",
    summary="恢复默认值（生成页底部「恢复默认值」按钮）：所选物料行中还没有号的，手填的附件项次、米数、产品单位删掉，改回金蝶值；"
    "规则登记在 PI 上，不在这里改；有号的行跳过（有号的行先删号）",
)
def gen_revoke_config(body: RevokeConfigIn, cu: OperatorDep) -> dict:
    return orders.revoke_config(cu, body.pi_no, [x.model_dump() for x in body.lines or []])


@router.get("/void-rule", summary="生成页过滤配置（物料行失效条件，全系统一套）：业务状态、领料状态，最后修改人与时间")
def gen_void_rule(cu: OperatorDep) -> dict:
    return line_void.view()


@router.put(
    "/void-rule",
    summary="改生成页过滤配置（全系统生效）：业务状态、领料状态都可为空（空的一项不限，两项都空 = 不过滤），"
    "命中的物料行整行失效，不参与排号与计数，不能选规则、填写、恢复默认值，不能作转移、导入目标；已有的号照常处理",
)
def gen_void_rule_save(body: VoidRuleIn, cu: OperatorDep) -> dict:
    return line_void.save(cu, body.enabled, body.biz_status, body.pick_status)
