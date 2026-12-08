"""报表管理的装配声明：默认启用；不需要时 SN_MODULES 里去掉 report 即可（菜单随之隐藏，其他模块不受影响）。"""

from __future__ import annotations

from app.modules.report.routes import register, stats
from app.platform.module import Module

MODULE = Module(
    name="report",
    title="报表管理",
    order=55,
    depends_on=("org", "order", "sn"),
    routers=(register.router, stats.router),
)
