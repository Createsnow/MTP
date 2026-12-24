from pydantic import Field

from app.schemas.common import In


class SyncIn(In):
    bill_no: str | None = None


class AttachIn(In):
    bill_no: str | None = None
    seq: int | None = None
    value: str | None = None


class AlertHandleIn(In):
    """CONFIRM 确认变更 / MAP 确认对应（target_seq）/ UNRELATED 确认无关 / VOID 确认已作废（note 必填）/ ACK 知道了。"""

    action: str | None = None
    note: str | None = None
    target_seq: int | None = None


class MesConfigIn(In):
    """MES 对接配置；凭证留空 = 沿用已存的（不回显）。"""

    mes_url: str | None = None
    mes_auth_type: str | None = None
    mes_credential: str | None = None
    #: 推送请求体 gzip 压缩；None = 沿用已存的（默认关，发原始 JSON）
    mes_gzip: bool | None = None
    batch_size: int | None = None
    push_timeout_sec: int | None = None
    push_concurrency: int | None = None
    tz_offset_min: int | None = None


class K3ConfigIn(In):
    """金蝶连接参数；未提交的项沿用当前的，应用密钥留空 = 沿用当前的（不回显）。"""

    server_url: str | None = None
    acct_id: str | None = None
    app_id: str | None = None
    app_secret: str | None = None
    username: str | None = None
    lcid: int | None = None
    login_timeout: int | None = None
    query_timeout: int | None = None
    view_timeout: int | None = None
    page_retries: int | None = None
    page_retry_seconds: int | None = None


class SyncConfigIn(In):
    """同步设置：定时比对同步间隔（分钟）、暂停自动同步、同步起始日期；不传的项不变。
    start_date：YYYY-MM-DD（不晚于今天）；空串 = 不限。"""

    interval_minutes: int | None = None
    paused: bool | None = None
    start_date: str | None = None


class MesToggleIn(In):
    enabled: bool = False


class BatchManualIn(In):
    reason: str | None = None
    basis: str | None = None


class BillTodoIn(In):
    """所选单据与页面上看到的待确认枚数。"""

    bill_no: str
    qty: int = Field(ge=1)


class BillConfirmIn(In):
    factory_code: str | None = None
    pi: str | None = None
    bills: list[BillTodoIn] = Field(min_length=1)
    reason: str | None = None
    basis: str | None = None


class ResumeIn(In):
    factory_code: str | None = None
    #: PI；转出批次为 #XO
    key: str | None = None
    #: 单据编号：只重推含这张单据的批次；不填为整个 PI
    bill_no: str | None = None


class DeliveryAlertIn(In):
    """note 为核查结论（必填）。"""

    note: str | None = None
