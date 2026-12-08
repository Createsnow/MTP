"""报表管理的请求体。"""

from __future__ import annotations

from app.schemas.common import In


class RegisterIn(In):
    """登记表一行。修改时带上读到的 ver（防止两人同时修改互相覆盖）。"""

    order_text: str | None = None
    label_text: str | None = None
    line_text: str | None = None
    description: str | None = None
    due_text: str | None = None
    qc_sent_text: str | None = None
    qc_ok_text: str | None = None
    follow_text: str | None = None
    remark: str | None = None
    ver: int | None = None
