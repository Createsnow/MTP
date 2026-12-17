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


# ---------------------------------------------------------------- 托号登记（2026-12-17）


class PltGroupIn(In):
    """装托单：装托单号（必填、不重复）、客户、托号显示（plain / total）、起始托号、计划总托数、备注；
    修改时带读到的 ver。
    改起始托号时全部托按顺序重新编号（新起始、+1…）。"""

    group_no: str | None = None
    customer_code: str | None = None
    label_mode: str | None = None
    start_no: str | None = None
    plan_total: str | None = None
    remark: str | None = None
    ver: int | None = None


class PltLineIn(In):
    """托上的一段箱号：生产单号、PI、起止箱号（单箱只填起始；也可在起始里写 01-20）、箱数（算得出时不用填）、项数、
    数量（PCS）、单箱毛重（kg）。"""

    order_no: str | None = None
    pi_no: str | None = None
    box_from: str | None = None
    box_to: str | None = None
    box_count: str | None = None
    item_text: str | None = None
    qty: str | None = None
    box_kg: str | None = None


class PltPalletIn(In):
    """一托：托盘尺寸（长*宽*高 cm）、材质、自重、实称总重、包装线别、记录日期、备注、箱号段；修改时带读到的 ver。"""

    size_text: str | None = None
    material: str | None = None
    tare_kg: str | None = None
    gross_kg: str | None = None
    line_text: str | None = None
    fill_date: str | None = None
    remark: str | None = None
    lines: list[PltLineIn] = []
    ver: int | None = None


class PltBatchCreateIn(In):
    """批量新增（手工加托、从 Excel 粘贴）：after = 插在哪个托号之后（空 = 放在最后，0 = 放在最前，后面的托号顺延）；
    dry_run 只计算不保存（预览）；idem_key 页面每次提交生成，重复提交返回原来的托。"""

    pallets: list[PltPalletIn] = []
    after: str | None = None
    dry_run: bool = False
    idem_key: str | None = None


class PltSplitIn(In):
    """按每托箱数自动拆托：一段箱号（起始 + 结束或箱数）、每托箱数、每箱数量 / 总数量（可空）、单箱毛重，
    以及每托共用的托盘信息（尺寸、材质、自重、线别、日期、备注）；
    last_size_text 为最后一托的尺寸（尾托通常矮，可空）。"""

    order_no: str | None = None
    pi_no: str | None = None
    item_text: str | None = None
    box_from: str | None = None
    box_to: str | None = None
    boxes: str | None = None
    per_pallet: str | None = None
    qty_per_box: str | None = None
    qty_total: str | None = None
    box_kg: str | None = None
    size_text: str | None = None
    last_size_text: str | None = None
    material: str | None = None
    tare_kg: str | None = None
    line_text: str | None = None
    fill_date: str | None = None
    remark: str | None = None
    after: str | None = None
    dry_run: bool = False
    idem_key: str | None = None


class PltCopyIn(In):
    """复制一托为 times 托，放在它后面（后面的托号顺延）；
    shift_boxes 为真时箱号段依次顺延（续装：037-044 → 045-052）。"""

    times: str | None = None
    shift_boxes: bool = True
    idem_key: str | None = None


class PltMoveIn(In):
    """把一托挪到 to_no 号（中间的托依次让位，托号保持连续）。"""

    to_no: str | None = None


class PltBatchUpdateIn(In):
    """把选中的托的某一列改成同一个值（size_text / material / tare_kg / gross_kg / line_text / fill_date / remark）；
    value 为空 = 清空。"""

    ids: list[int] = []
    key: str | None = None
    value: str | None = None


class PltBatchDeleteIn(In):
    """删除选中的托；renumber 为真（默认）时后面的托号依次前移、保持连续，为假时留空号。"""

    ids: list[int] = []
    renumber: bool = True
