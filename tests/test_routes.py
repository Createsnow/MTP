"""路由表不变（模块化阶段 1 起）：模块装配后，每个接口的方法、路径、处理函数和注册顺序都与基准逐条一致。

基准 tests/contract/routes_v1.json 由模块装配前的代码生成（不含随环境变化的 /assets 挂载与 /docs 文档页）。
注册顺序决定同一地址先匹配哪条路由，所以连顺序一起比对。
基准之后新增的接口（新模块的路由、平台的 /api/modules）登记在 ADDED，比对时先去掉；
处理函数所在文件搬了位置的（阶段 4a）登记在 MOVED，比对前把基准里的旧路径换成新路径；
删改已有接口须先评审，再用下面的命令重新生成基准：

    SN_UPDATE_ROUTES=1 uv run pytest tests/test_routes.py
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator
from pathlib import Path

from fastapi.routing import _IncludedRouter
from starlette.routing import Mount

GOLDEN = Path(__file__).parent / "contract" / "routes_v1.json"

#: 随运行环境变化、不属于本系统接口的条目，比对时去掉：前端构建产物挂载（有 frontend/dist 才有）、
#: FastAPI 自带的接口文档页（DOCS_ENABLED 控制）
ENV_DEPENDENT = {"/assets", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}

#: 阶段 4a 目录搬迁（处理函数所在文件挪了位置，函数本身不变）：基准里的旧模块路径 → 现在的模块路径
MOVED: dict[str, str] = {
    **{f"app.api.routes.{n}.": f"app.modules.org.routes.{n}." for n in ("auth", "users", "factories")},
    **{f"app.api.routes.{n}.": f"app.modules.order.routes.{n}." for n in ("orders", "k3_config")},
    **{
        f"app.api.routes.{n}.": f"app.modules.sn.routes.{n}."
        for n in ("rules", "generate", "allocation", "delivery", "sn_export", "sn_import", "transfers", "sn", "mes")
    },
    "app.api.routes.audits.": "app.modules.log.routes.audits.",
    "app.api.routes.dashboard.": "app.modules.dashboard.routes.dashboard.",
}


def _moved(r: dict) -> dict:
    ep = r.get("endpoint") or ""
    for old, new in MOVED.items():
        if ep.startswith(old):
            return {**r, "endpoint": new + ep[len(old) :]}
    return r


#: 基准之后新增的接口：(路径, 处理函数)
ADDED: set[tuple[str, str]] = {
    ("/api/modules", "app.platform.module.list_modules"),
    # SN 导入页按导入单号汇总的列表（只读，非 MES 接口）
    ("/api/sn-import/imports", "app.modules.sn.routes.sn_import.import_list"),
    # 按单据人工确认（2026-12-23，交付批次页内部接口，非 MES 接口）
    ("/api/delivery/bills", "app.modules.sn.routes.delivery.bill_list"),
    ("/api/delivery/bills/confirm", "app.modules.sn.routes.delivery.bill_confirm"),
    # 分配页「待分配」按 PI 列出（2026-12-24，只读，非 MES 接口）
    ("/api/allocation/pis", "app.modules.sn.routes.allocation.alloc_pis"),
    # 登记管理（2026-12-08 新模块 report，原名报表管理）：SN号登记（原登记表）；SN 报表 2026-12-09 已移除；
    # 只在 /api/report 下，不碰已有接口与 MES 接口
    *(
        (p, f"app.modules.report.routes.register.{fn}")
        for p, fn in (
            ("/api/report/register", "register_list"),
            ("/api/report/register/export-check", "register_export_check"),
            ("/api/report/register/export", "register_export"),
            ("/api/report/register", "register_create"),
            ("/api/report/register/import", "register_import"),
            ("/api/report/register/{row_id}", "register_update"),
            ("/api/report/register/{row_id}/delete", "register_delete"),
            # 登记表新增列、年度、排序（2026-12-08）：列设置
            ("/api/report/register/columns", "register_columns"),
            # 下拉选项：年度、生产组织（2026-12-10）
            ("/api/report/register/options", "register_options"),
            ("/api/report/register/columns", "register_col_create"),
            ("/api/report/register/columns/{col_id}", "register_col_update"),
            ("/api/report/register/columns/{col_id}/delete", "register_col_delete"),
            # 提交记录：后退、前进、撤销、发布、回滚、单行历史与恢复（2026-12-08）
            ("/api/report/register/history", "register_history"),
            ("/api/report/register/history/head", "register_history_head"),
            ("/api/report/register/history/{commit_id}", "register_commit_detail"),
            ("/api/report/register/undo", "register_undo"),
            ("/api/report/register/redo", "register_redo"),
            ("/api/report/register/history/{commit_id}/revert", "register_revert"),
            ("/api/report/register/rollback", "register_rollback"),
            ("/api/report/register/releases", "register_releases"),
            ("/api/report/register/releases", "register_release"),
            ("/api/report/register/{row_id}/history", "register_row_history"),
            ("/api/report/register/{row_id}/restore", "register_row_restore"),
            # 批量新增（粘贴 / 复制）、批量修改一列、批量删除（2026-12-15）
            ("/api/report/register/batch-create", "register_batch_create"),
            ("/api/report/register/batch-update", "register_batch_update"),
            ("/api/report/register/batch-delete", "register_batch_delete"),
        )
    ),
    # 生成确认框导出预演的重号明细（2026-12-15，页面内部接口，非 MES 接口）
    ("/api/generate/dups-export", "app.modules.sn.routes.generate.gen_dups_export"),
    # 双 SN 的 PI 按物料行设 SN2 生成 / 不生成（2026-12-30，生成页内部接口，非 MES 接口）
    ("/api/generate/sn2-off", "app.modules.sn.routes.generate.gen_sn2_off"),
    # 登记管理 · 0832箱号登记（2026-12-15）：只在 /api/report/box0832 下，不碰已有接口与 MES 接口
    *(
        (p, f"app.modules.report.routes.box0832.{fn}")
        for p, fn in (
            ("/api/report/box0832", "box_overview"),
            ("/api/report/box0832", "box_pi_create"),
            ("/api/report/box0832/export", "box_export"),
            ("/api/report/box0832/import/template", "box_import_template"),
            ("/api/report/box0832/import", "box_import"),
            ("/api/report/box0832/{pi_no}", "box_pi_detail"),
            ("/api/report/box0832/{pi_no}/batches", "box_generate"),
            ("/api/report/box0832/{pi_no}/batches/{batch_id}/void", "box_void"),
            ("/api/report/box0832/{pi_no}/close", "box_close"),
            ("/api/report/box0832/{pi_no}/reopen", "box_reopen"),
            ("/api/report/box0832/{pi_no}/delete", "box_pi_delete"),
        )
    ),
    # 登记管理 · 0832托号登记（2026-12-17，复制 0832箱号登记，不带示例数据）：只在 /api/report/pallet 下，
    # 不碰已有接口与 MES 接口
    *(
        (p, f"app.modules.report.routes.pallet.{fn}")
        for p, fn in (
            ("/api/report/pallet", "plt_overview"),
            ("/api/report/pallet", "plt_pi_create"),
            ("/api/report/pallet/export", "plt_export"),
            ("/api/report/pallet/{pi_no}", "plt_pi_detail"),
            ("/api/report/pallet/{pi_no}/batches", "plt_generate"),
            ("/api/report/pallet/{pi_no}/batches/{batch_id}/void", "plt_void"),
            ("/api/report/pallet/{pi_no}/close", "plt_close"),
            ("/api/report/pallet/{pi_no}/reopen", "plt_reopen"),
            ("/api/report/pallet/{pi_no}/delete", "plt_pi_delete"),
        )
    ),
    # 登记管理 · 报告命名排号（2026-12-18）：只在 /api/report/report-name 下，不碰已有接口与 MES 接口
    *(
        (p, f"app.modules.report.routes.report_name.{fn}")
        for p, fn in (
            ("/api/report/report-name/options", "rn_options"),
            ("/api/report/report-name/seq", "rn_seq"),
            ("/api/report/report-name/preview", "rn_preview"),
            ("/api/report/report-name/options", "rn_option_add"),
            ("/api/report/report-name/options/state", "rn_option_state"),
            ("/api/report/report-name", "rn_list"),
            ("/api/report/report-name/export", "rn_export"),
            ("/api/report/report-name", "rn_create"),
            ("/api/report/report-name/batch-delete", "rn_delete"),
            ("/api/report/report-name/import/template", "rn_import_template"),
            ("/api/report/report-name/import", "rn_import"),
            # 修改（2026-12-28）：路径带记录 id，注册在最后
            ("/api/report/report-name/{rid}", "rn_edit_info"),
            ("/api/report/report-name/{rid}/preview", "rn_edit_preview"),
            ("/api/report/report-name/{rid}", "rn_update"),
        )
    ),
    # 首页 SN 生成排行榜（2026-12-09，只读，非 MES 接口）
    ("/api/dashboard/rank", "app.modules.dashboard.routes.dashboard.dashboard_rank"),
    # 首页管理看板（2026-12-10，只读，非 MES 接口）：生成趋势、各组织状况、排行导出
    ("/api/dashboard/trend", "app.modules.dashboard.routes.dashboard.dashboard_trend"),
    ("/api/dashboard/org-status", "app.modules.dashboard.routes.dashboard.dashboard_org_status"),
    ("/api/dashboard/rank/export", "app.modules.dashboard.routes.dashboard.dashboard_rank_export"),
}


def _name(ep) -> str:
    return f"{ep.__module__}.{ep.__qualname__}"


def _flat(routes: Iterable) -> Iterator[dict]:
    """展开挂载的路由组（FastAPI 0.14x 把 include_router 包成 _IncludedRouter），按匹配顺序列出每条路由。"""
    for r in routes:
        if isinstance(r, _IncludedRouter):
            yield from _flat(r.effective_candidates())
            assert not r.effective_low_priority_routes(), "出现低优先级路由，需补充本测试的展开逻辑"
        elif isinstance(r, Mount):
            yield {"kind": "mount", "path": r.path}
        elif hasattr(r, "original_route"):
            yield {
                "kind": "route",
                "path": r.path,
                "methods": sorted(getattr(r.original_route, "methods", None) or []),
                "endpoint": _name(r.endpoint),
            }
        else:
            yield {"kind": "route", "path": r.path, "methods": sorted(r.methods or []), "endpoint": _name(r.endpoint)}


def routes() -> list[dict]:
    from app.main import create_app

    return [r for r in _flat(create_app().routes) if r["path"] not in ENV_DEPENDENT]


def test_routes_unchanged():
    now = routes()
    if os.environ.get("SN_UPDATE_ROUTES") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(now, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    base = [_moved(r) for r in json.loads(GOLDEN.read_text(encoding="utf-8"))]
    added = [r for r in now if (r["path"], r.get("endpoint")) in ADDED]
    assert len(added) == len(ADDED), f"ADDED 里登记的接口没有注册：{ADDED}"
    kept = [r for r in now if (r["path"], r.get("endpoint")) not in ADDED]
    assert kept == base, "已有接口的方法、路径、处理函数或注册顺序变了（见本文件开头的说明）"
    # 新增接口不能与已有接口同路径（否则改变已有请求的去向）
    assert not {(r["path"], m) for r in added for m in r["methods"]} & {
        (r["path"], m) for r in base if r["kind"] == "route" for m in r["methods"]
    }
