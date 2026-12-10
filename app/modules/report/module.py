"""登记管理（原名报表管理）的装配声明：默认启用；不需要时 SN_MODULES 里去掉 report 即可
（菜单随之隐藏，其他模块不受影响）。"""

from __future__ import annotations

from app.modules.report.routes import gen_target, register
from app.platform.module import Module

MODULE = Module(
    name="report",
    title="登记管理",
    order=55,
    depends_on=("org", "order", "sn"),
    routers=(register.router, gen_target.router),
)
