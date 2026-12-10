"""报表管理的请求体。"""

from __future__ import annotations

from app.schemas.common import In


class RegisterIn(In):
    """登记表一行。修改时带上读到的 ver（防止两人同时修改互相覆盖）。"""

    order_text: str | None = None
    #: 年度：整数或空（收成文字，由业务层校验，非法时报 REPORT_REGISTER_YEAR）
    year_no: str | None = None
    #: 生产组织编码（空 = 不填；须是已有的生产组织）
    factory_code: str | None = None
    label_text: str | None = None
    line_text: str | None = None
    description: str | None = None
    due_text: str | None = None
    qc_sent_text: str | None = None
    qc_ok_text: str | None = None
    follow_text: str | None = None
    remark: str | None = None
    #: 新增列的值：c<列 id> → 文字（已删除的列忽略）
    ext: dict[str, str | None] | None = None
    ver: int | None = None


class ExpectIn(In):
    """后退 / 前进：页面上显示要撤销 / 重做的那条提交 id（期间别人又改了就拒绝）。"""

    expect_id: int | None = None


class CommitRefIn(In):
    """回滚到哪条提交之后（0 = 开始记录之前）；单行恢复到哪条提交之后的版本。"""

    commit_id: int = 0


class ReleaseIn(In):
    """发布版本：名称（必填）、说明。"""

    name: str | None = None
    note: str | None = None


class RegisterColIn(In):
    """登记表新增列：列名、插在哪一列之后（内置列字段名或 c<id>）；修改时带读到的 ver。"""

    label: str | None = None
    after_key: str | None = None
    ver: int | None = None


class GenTargetItemIn(In):
    factory_code: str | None = None
    month: int | None = None
    #: 目标枚数；0 或空 = 清除
    target_qty: int | None = None


class GenTargetIn(In):
    """月度生成目标：一年内若干（组织，月份）的目标。"""

    year: int | None = None
    items: list[GenTargetItemIn] | None = None
