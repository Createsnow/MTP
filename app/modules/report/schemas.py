"""报表管理的请求体。"""

from __future__ import annotations

from app.schemas.common import In


class RegisterIn(In):
    """登记表一行。修改时带上读到的 ver（防止两人同时修改互相覆盖）。"""

    order_text: str | None = None
    #: 年度：整数或空（收成文字，由业务层校验，非法时报 REPORT_REGISTER_YEAR）
    year_no: str | None = None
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


class RegisterColIn(In):
    """登记表新增列：列名、插在哪一列之后（内置列字段名或 c<id>）；修改时带读到的 ver。"""

    label: str | None = None
    after_key: str | None = None
    ver: int | None = None
