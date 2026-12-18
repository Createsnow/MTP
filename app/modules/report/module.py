"""登记管理（原名报表管理）的装配声明：默认启用；不需要时 SN_MODULES 里去掉 report 即可
（菜单随之隐藏，其他模块不受影响）。"""

from __future__ import annotations

from app.modules.report.routes import box0832, pallet, register, report_name
from app.modules.report.services import box_rule, pallet_rule
from app.platform.module import Module, Step

MODULE = Module(
    name="report",
    title="登记管理",
    order=55,
    depends_on=("org", "order", "sn"),
    routers=(register.router, box0832.router, pallet.router, report_name.router),
    # 0832箱号登记的编号规则配置写错时拒绝启动（不按默认值悄悄生成号段）
    # 0832托号登记的编号规则（SN_PLT0832_*，与箱号的各自独立）同样写错时拒绝启动
    startup=(Step("box0832_rule_check", 15, box_rule.check), Step("pallet0832_rule_check", 16, pallet_rule.check)),
)
