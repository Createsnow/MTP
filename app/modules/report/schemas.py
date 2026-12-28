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


class RowRefIn(In):
    """批量操作选中的一行：id 与读到的 ver（批量修改核对版本；批量删除与单行删除一样不核对）。"""

    id: int
    ver: int | None = None


class RegisterBatchCreateIn(In):
    """一次新增多行（从 Excel 粘贴 paste、复制选中的行 copy）：每行与单行新增相同。"""

    rows: list[RegisterIn] = []
    source: str | None = None


class RegisterBatchUpdateIn(In):
    """把选中的多行的某一列（内置列字段名或 c<id>）改成同一个值；value 为空 = 清空。"""

    items: list[RowRefIn] = []
    key: str | None = None
    value: str | None = None


class RegisterBatchDeleteIn(In):
    """删除选中的多行。"""

    items: list[RowRefIn] = []


# ---------------------------------------------------------------- 0832箱号登记（2026-12-15）


class BoxPiIn(In):
    """新建订单 PI：编号 0832-XXXX（4 位数字）。"""

    pi_no: str | None = None


class BoxBatchIn(In):
    """生成下一批箱号：生产部门（site_code，2026-12-17 起为部门名称）、填写时间（yyyy-MM-dd）、
    箱数（1～9999 的整数）、幂等键（页面每次提交生成）。
    起止箱号由系统按本 PI 当前最大箱号计算，操作人取登录账户，都不收。"""

    site_code: str | None = None
    fill_date: str | None = None
    qty: str | None = None
    idem_key: str | None = None


# ---------------------------------------------------------------- 0832托号登记（2026-12-17，复制自 0832箱号登记）


class PltPiIn(In):
    """新建订单 PI：编号 0832-XXXX（4 位数字）。"""

    pi_no: str | None = None


class PltBatchIn(In):
    """生成下一批托号：生产部门（site_code，部门名称）、填写时间（yyyy-MM-dd）、托数（1～9999 的整数）、
    幂等键（页面每次提交生成）。起止托号由系统按本 PI 当前最大托号计算，操作人取登录账户，都不收。"""

    site_code: str | None = None
    fill_date: str | None = None
    qty: str | None = None
    idem_key: str | None = None


# ---------------------------------------------------------------- 报告命名排号（2026-12-18）


class RnPartIn(In):
    """报告名称的一段：k = location / file_type / mode_type / year / month / week / day / extra（自定义，可多段）
    / serial（流水号）；v 为内容，年月周日不传取组织时区的当天，流水号不传为自动，
    传了从这个号起（须没用过）。"""

    k: str
    v: str | int | None = None


class RnCreateIn(In):
    """生成报告名称：组织（授权组织之一）、工厂位置、产品文件类型、模式类型（下拉选或直接输入，新值自动加进下拉）、
    数量（1～50，不传为 1）、幂等键（页面每次提交生成，≤ 56 位）。周 / 年默认取组织时区的当天（可手动指定）、
    周流水号由系统在行锁内自增、创建人取登录账户。"""

    factory_code: str | None = None
    location: str | None = None
    #: 产品文件类型：下拉选或直接输入，不传为 ENT
    file_type: str | None = None
    mode_type: str | None = None
    qty: int | None = None
    #: 手动指定年（2 位或 4 位）、周；都不传取组织时区的当周
    year: int | None = None
    week: int | None = None
    #: 名称各段（按顺序，2026-12-23）：传了就按它组成名称，上面的位置、文件类型、模式、年、周不再看；不传为固定格式
    parts: list[RnPartIn] | None = None
    idem_key: str | None = None


class RnDeleteIn(In):
    """删除（可批量）：报告名称记录的 id 列表。"""

    ids: list[int] | None = None


class RnUpdateIn(In):
    """修改一条（2026-12-28）：页面上看到的名称（expect，期间别人改过就拒绝）、名称各段（同生成的 parts，年月周日带上
    内容；流水号不传为自动，即接着这一组排，页面默认带原来的号）。"""

    expect: str | None = None
    parts: list[RnPartIn] | None = None


class RnOptionIn(In):
    """下拉选项：kind = location（工厂位置）/ file（产品文件类型）/ mode（模式类型）；code 为 1～8 位大写字母或数字。"""

    kind: str | None = None
    code: str | None = None


class RnOptionStateIn(In):
    """启用 / 停用一个下拉选项。"""

    kind: str | None = None
    code: str | None = None
    enabled: bool = True
