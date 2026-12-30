"""SN 导入：本系统之外已有的 SN 按导入模板导入号池，进入 SN 分配页（待分配）；
导入功能自成一套，记录只用 sn_import_item。

- 模板（template，2026-12-29 起 11 列，见 COLUMNS 里 template 的列）：生产订单号（也认「单据编号」）、附件项次、
  物料编码（也认「物料编号」）、完整 SN（也认「SN」）、流水位数、进制位数、SN1十进制流水号（也认「十进制流水号」
  「十进制流水」）、SN2（也认「第二SN」）、SN2十进制流水号、米数、产品单位；SN2 起的 4 列选填，其余必填。
  米数、产品单位逐行取：填了用填的；没填（或没有这一列）按物料行带出——生成页这一行显示的值（这一行导入的号的值
  只有一种时用它，否则页面填写值，再否则金蝶值，见 generate.shown_values），物料行也没有则为空；带出的值与填的
  同样存进导入记录与号池（推送 MES 的 length、转移的米数核对、生成页都按它）。按确定导入时的值带出。
  旧模板的另 5 列（PI、ERP行号（也认「行号」「单据行号」）、流水号、生产组织编号、生产组织）模板不列，
  都是选填：文件里有这一列时照旧读、照旧检查（旧模板的文件、分配页「已分配」下载的文件照常导入），
  没有这一列或格子为空时：PI、生产组织按单据带出，ERP行号按物料编码、附件项次找，流水号按十进制流水号换算。
  分配页「已分配」下载的列不随模板变（sn_export.FILE_HEADERS，仍为旧模板的 15 列）。
  SN2（2026-11-30 放开双 SN 的 PI 导入）：整列可以不要；单 SN 的 PI 须为空，双 SN 的 PI 每行必填；与完整 SN 一样
  不含空白、全局唯一（与文件里的完整 SN / SN2、号池的第一 SN / 第二 SN 都不能相同），不能与本行完整 SN 相同。
  SN2十进制流水号（2026-12-29 新增，入口）：整列可以不要；填了须有 SN2、为非负整数、不超过 DEC2_TOP；
  只记录（sn_import_item_sub），不参与编号、不推送 MES。
  客户编码不在模板里，取单据的客户编码（单据没有客户编码的也能导入）；旧模板里的「客户编码」列不读。
- 文件：xlsx，首个非空行为表头，按列名认列（去空白、不分大小写比较；顺序不限）：必填的列表头必须有，
  缺了列出缺哪几列；其他列名的列不读；同一列出现两次（含别名）不能导入。之后每行一枚号；认得的列都为空的行跳过。
- 每行的条件（逐行列出不能导入的原因）：必填的都要填，各列不超长；SN 不含空白，文件内不重复，也不能与号池
  （已生成、已导入的号）重复；单据须在订单快照中、有 PI，PI、生产组织（名称、编号）填了须与单据相同；
  普通操作员只能导入授权生产组织的单据；物料行：ERP行号填了须是该单据的金蝶明细行号，物料编码与该行相同，附件项次
  与该行生效的附件项次相同（金蝶与生成页都没有时不能导入，先在生成页补填）；没填时按 物料编码 + 附件项次 找没失效的行，
  只有一行时用它，有几行时不能导入（列出行号，须加 ERP行号 列指定，见 _match_line）；米数不与该行比（导入的米数、
  产品单位覆盖金蝶值，见 generate.import_values）；该单据在本系统已有生成的号（不论状态、哪个物料行）或已分配的号
  （含已分配的导入号）时不能导入（只有待分配的导入号时可以继续导入）；双 SN 的 PI 须填 SN2、单 SN 的 PI 不能填；
  进制位数为 10 / 16 / 32 / 36，流水位数 1～12；十进制流水号为非负整数、不超出该进制该位数能表示的最大值；
  流水号没填时按十进制流水号换算（补前导 0），填了须长度等于流水位数、
  只用该进制默认字符表里的字符，且换算出的十进制与十进制流水号相同。
- 先检查（不落库），再「确定导入」：有一行不能导入整个文件都不导入；确定导入时在 PI 操作锁（文件里填的 PI 与单据的
  PI）与一个事务里重新检查一遍，全部写入，一次导入一个导入单号；拿锁后单据的 PI 刚变了报 IMPORT_PI_CHANGED。
- 写入：导入记录 sn_import_item（全部列；之后只有 cur_bill_seq 随转移改，物料确认对应时 bill_seq 也并入新行）
  + SN2十进制流水号 sn_import_item_sub（填了的才写）
  + 号池 sn_item（结构不变：origin = IMPORT，
  待分配，挂在单据序号 0 上，seq_pi_no 为空串、seq_dec 为导入记录 id、rule_version_id 为 0；物料编码、附件项次、
  米数、客户编码（取单据的）、生产组织照常存在号池，供分配、转移、推送用）。与生成一样建立已出号单据台账、带上暂停标记。
  第二SN 写入第二 SN 表 sn_item_sub（结构不变：挂在这枚号上，seq_prefix 为空串、seq_dec 为导入记录 id、
  rule_version_id 为 0、gen_batch 为导入单号），与生成的第二 SN 一样随号分配、推送（MES 明细 sn2）、转移。
- 推送 / 拉取 / 转出给 MES 的明细与生成的号同一结构、字段都有值：billSeq 为当前行号、serial 为流水号、
  serialDec 为十进制流水、serialPi 为导入的 PI（见 import_details），sn2 为导入的第二SN（单 SN 为 null），
  其余取号池。导入的号与生成的号不进同一批次。
- 分配页与生成的号一样按物料行（ERP行号 = 导入记录的当前行号）逐行列出、逐行分配（见 allocation._scope）。
- 导入的号可分配，分配后可转移（与生成的号同一套规则，见 transfers）；不进生成页的号段；
  生成页与生成的号一样计数（PRD 文首 2026-11-30 变更，见 generate.import_own）：
  占导入时物料行的额度（转移不退额度）、计入已生成与已分配；在导入时的物料行删除后退回，转到别的单据或别的行后
  删除的不退（导入记录 deleted_away，见 deletion）。
- 删除（2026-11-30 起）：生成页删号与生成的号一样能删导入的号（状态不限；按单据、物料行或单枚 SN，见 deletion）；
  删后导入记录标为已删除。
- 完整 SN 全局唯一由号池的唯一键保证：导入撞上别人刚生成或导入的号整次不导入，（别的单据）生成撞上导入的号整次回滚。
- 导入页只列没删除、还在原单上的号（号池现在的单据 = 导入时的单据；转到别的单据的号归目标单据管，不再列出），
  原单上一枚都没有的导入单不列出（含以前整单删除过的，只留审计痕迹）。
- 整单删除（导入页）：导入单里还在原单上的号（状态不限）按删号一样删除——号从号池移除并存入删号存档（生成页
  「删号记录」可见，之后可重新导入，rev 接着加）、第二SN 一起删、未确认或失败的交付批次作废、导入记录标为已删除；
  转到别的单据的号不删、不检查（见 deletion.delete_import）。普通操作员须有导入时的生产组织与要删的号现在的生产组织
  的权限，有一个没有就整单不删。
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pymysql
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core import encoding as codec
from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db, is_duplicate, marks
from app.modules.order.services import changes, line_void, orders
from app.modules.sn.services import bill_stats, deletion, dual, generate, registry, rules
from app.platform import audit, locks

#: 单个文件上限
MAX_MB = 20
MAX_BYTES = MAX_MB * 1024 * 1024
#: xlsx（zip）解压后的总大小上限：5 万行 × 15 列的正常文件解压后不到 100 MB；防止很小的压缩包解压出几个 GB
#: 的表格 XML（逐行读的 CPU 时间、整段占着工作线程）
MAX_INFLATED_BYTES = 256 * 1024 * 1024
#: 单次最多导入的数据行
MAX_ROWS = 50_000
#: 检查结果里最多列出的问题行（合计照常给全）
ISSUE_LIST_MAX = 500
CHUNK = 1000
SN_MAX = 64
CODE_MAX = 64
#: 生产组织名称最长 128
ORG_MAX = 128
#: 十进制流水号最长 19 位（36 进制 12 位流水最大 4738381338321616895，在 BIGINT 内）
DEC_MAX = 19
#: 进制位数
BASES = tuple(sorted(codec.DEFAULT_CHARSETS))


@dataclass(frozen=True)
class Column:
    #: Row 的字段名
    field: str
    #: 列名（模板里写这个）
    name: str
    #: 必填：表头必须有这一列，每行都要填
    required: bool
    #: 也认的列名
    aliases: tuple[str, ...] = ()
    #: 最长字符数
    max: int = CODE_MAX
    #: 模板「填写说明」页的说明与示例
    hint: str = ""
    example: str = ""
    #: 模板里列出（2026-12-29 起模板只列 11 列；其余为旧模板的列，模板不列，文件里有时照旧读、照旧检查）
    template: bool = True

    @property
    def title(self) -> str:
        """模板表头：必填列前加 *（导入时 * 不参与比较，填不填都认）。"""
        return f"{REQUIRED_MARK}{self.name}" if self.required else self.name


#: 模板表头里必填列的标记
REQUIRED_MARK = "*"
#: SN2十进制流水号的上限：规则能编出的最大流水（36 进制 12 位，自动突破也到 12 位为止），在 BIGINT 内
DEC2_TOP = max(BASES) ** codec.MAX_SEQ_LEN - 1


#: 固定列：先是模板的 11 列（按这个顺序出），后是旧模板的列（模板不列，文件里有时照旧读、照旧检查）；
#: 导入时按列名认、顺序不限，其他列不读
COLUMNS = (
    Column(
        "bill",
        "生产订单号",
        True,
        ("单据编号",),
        hint="金蝶生产订单编号，须在生产订单中；PI、生产组织按它带出（列名也可写作「单据编号」）",
        example="VT2026090001",
    ),
    Column(
        "attach",
        "附件项次",
        True,
        hint="须与该物料行的附件项次相同（该行没有附件项次时不能导入，可先在 SN 生成页补填）",
        example="A01",
    ),
    Column(
        "material",
        "物料编码",
        True,
        ("物料编号",),
        hint="须是该单据的物料；按 生产订单号 + 物料编码 + 附件项次 找物料行（列名也可写作「物料编号」）",
        example="9148363",
    ),
    Column(
        "sn",
        "完整 SN",
        True,
        ("SN",),
        SN_MAX,
        hint=f"不含空格及不可见字符，最长 {SN_MAX} 位；不能与系统里已有的号、文件里其他行重复（列名也可写作「SN」）",
        example="HX100000001A",
    ),
    Column("seq_len_in", "流水位数", True, hint=f"1～{codec.MAX_SEQ_LEN}，等于流水号的位数", example="6"),
    Column("base_in", "进制位数", True, hint="10 / 16 / 32 / 36", example="10"),
    Column(
        "dec_in",
        "SN1十进制流水号",
        True,
        ("十进制流水号", "十进制流水"),
        DEC_MAX,
        hint="非负整数（十进制）；须在进制位数、流水位数能表示的范围内，流水号按它换算（列名也可写作「十进制流水号」）",
        example="1",
    ),
    Column(
        "sn2",
        "SN2",
        False,
        ("第二SN",),
        SN_MAX,
        hint="选填（整列可以不要）；PI 开启了双 SN 时必填（物料行设为不生成 SN2 的不填），单 SN 的 PI 不填。"
        "要求同完整 SN，且不能与完整 SN、文件里其他行的 SN、系统里已有的号相同（列名也可写作「第二SN」）",
        example="",
    ),
    Column(
        "dec2_in",
        "SN2十进制流水号",
        False,
        (),
        DEC_MAX,
        hint=f"选填（整列可以不要）；填了须同时填 SN2，非负整数（十进制），最大 {DEC2_TOP}；"
        "只记录，不参与编号、不推送 MES",
        example="",
    ),
    Column(
        "length",
        "米数",
        False,
        hint="选填；填了原样保存，作为该行的米数（覆盖金蝶值、页面填写值），推送 MES 的 length；"
        "没填按物料行带出（生成页这一行显示的米数），物料行也没有则为空",
        example="0100",
    ),
    Column(
        "unit",
        "产品单位",
        False,
        hint="选填；填了原样保存（不推送 MES）；没填按物料行带出（生成页这一行显示的产品单位），物料行也没有则为空",
        example="M",
    ),
    # ---- 旧模板的列：模板不列；文件里有这一列时照旧读、照旧检查，没有这一列或格子为空时按下面的说明处理
    Column("pi", "PI", False, hint="不填按单据带出；填了须与单据一致", example="000001", template=False),
    Column(
        "seq_in",
        "ERP行号",
        False,
        ("行号", "单据行号"),
        hint="不填按物料编码、附件项次找物料行，找到多行时用它指定；填了须是该单据的金蝶明细行号，正整数，"
        "物料编码、附件项次须与该行相同（列名也可写作「行号」「单据行号」）",
        example="1",
        template=False,
    ),
    Column(
        "serial",
        "流水号",
        False,
        (),
        codec.MAX_SEQ_LEN,
        hint="不填按十进制流水号、进制位数、流水位数换算（补前导 0）。填了须按进制位数书写，位数等于流水位数，"
        "保留前导 0，字母大写（32 进制为 0–9、A–V），且与十进制流水号换算的相同",
        example="000001",
        template=False,
    ),
    Column("factory_in", "生产组织编号", False, hint="填了须与单据的生产组织编码相同", example="110", template=False),
    Column(
        "org_name",
        "生产组织",
        False,
        (),
        ORG_MAX,
        hint="填了须与单据的生产组织名称相同",
        example="越南工厂",
        template=False,
    ),
)
#: 模板的列（2026-12-29 起 11 列；「已分配」下载的列另见 sn_export.FILE_HEADERS，不随模板变）
HEADERS = [c.name for c in COLUMNS if c.template]
REQUIRED = [c.name for c in COLUMNS if c.required]
OPTIONAL = [c.name for c in COLUMNS if not c.required]
#: 数字列（模板里列宽窄一些；行号、位数、进制另查是不是数）
_NUMERIC = {"seq_in", "seq_len_in", "base_in", "dec_in", "dec2_in"}

# 行的问题（页面按代码翻译，params 为占位参数；column 为 Row 字段名，页面换成列名）
EMPTY = "EMPTY"
TOO_LONG = "TOO_LONG"
SN_SPACE = "SN_SPACE"
FILE_DUP = "FILE_DUP"
IN_POOL = "IN_POOL"
IMPORTED = "IMPORTED"
BILL_NOT_FOUND = "BILL_NOT_FOUND"
PI_MISMATCH = "PI_MISMATCH"
ORG_MISMATCH = "ORG_MISMATCH"
ORG_NAME_MISMATCH = "ORG_NAME_MISMATCH"
FACTORY_FORBIDDEN = "FACTORY_FORBIDDEN"
SEQ_INVALID = "SEQ_INVALID"
LINE_NOT_FOUND = "LINE_NOT_FOUND"
MATERIAL_MISMATCH = "MATERIAL_MISMATCH"
ATTACH_MISMATCH = "ATTACH_MISMATCH"
#: 米数不符：2026-11-30 起导入的米数覆盖金蝶值、不再检查（问题码保留，页面词条不动）
LENGTH_MISMATCH = "LENGTH_MISMATCH"
BASE_INVALID = "BASE_INVALID"
SEQ_LEN_INVALID = "SEQ_LEN_INVALID"
SERIAL_LEN_MISMATCH = "SERIAL_LEN_MISMATCH"
SERIAL_CHAR_INVALID = "SERIAL_CHAR_INVALID"
DEC_INVALID = "DEC_INVALID"
DEC_OVERFLOW = "DEC_OVERFLOW"
SERIAL_DEC_MISMATCH = "SERIAL_DEC_MISMATCH"
LINE_NO_ATTACH = "LINE_NO_ATTACH"
LINE_VOID = "LINE_VOID"
BILL_HAS_SN = "BILL_HAS_SN"
#: 第二SN（2026-11-30 放开双 SN 的 PI 导入）：双 SN 的 PI 必填 / 单 SN 的 PI 不能填 / 含空白 / 与本行完整 SN 相同 /
#: 与文件里别的行重复 / 号池已有 / 已导入过；2026-12-30 起双 SN 的 PI 按物料行：
#: 设为不生成 SN2 的行不能填（SN2_LINE_OFF）
SN2_REQUIRED = "SN2_REQUIRED"
SN2_NOT_DUAL = "SN2_NOT_DUAL"
SN2_LINE_OFF = "SN2_LINE_OFF"
SN2_SPACE = "SN2_SPACE"
SN2_SAME = "SN2_SAME"
SN2_FILE_DUP = "SN2_FILE_DUP"
SN2_IN_POOL = "SN2_IN_POOL"
SN2_IMPORTED = "SN2_IMPORTED"
#: 不填 ERP行号时按 物料编码 + 附件项次 找物料行（2026-12-29）：找到多行（须加 ERP行号 列指定）/ 单据没有这个物料 /
#: 该物料没有这个附件项次；单据没有 PI（PI 按单据带出）
LINE_AMBIGUOUS = "LINE_AMBIGUOUS"
MATERIAL_NOT_FOUND = "MATERIAL_NOT_FOUND"
ATTACH_NOT_FOUND = "ATTACH_NOT_FOUND"
BILL_NO_PI = "BILL_NO_PI"
#: SN2十进制流水号（2026-12-29 新增，只记录）：不是非负整数 / 超出上限 / 没填 SN2
DEC2_INVALID = "DEC2_INVALID"
DEC2_OVERFLOW = "DEC2_OVERFLOW"
DEC2_NO_SN2 = "DEC2_NO_SN2"


@dataclass
class Row:
    """文件里的一行（各列为去首尾空白的字符串，空串 = 没填）及检查时算出的值。"""

    row_no: int
    pi: str = ""
    bill: str = ""
    seq_in: str = ""
    material: str = ""
    sn: str = ""
    seq_len_in: str = ""
    base_in: str = ""
    serial: str = ""
    dec_in: str = ""
    attach: str = ""
    #: 米数、产品单位：没填的检查时按物料行带出后写回（见 _fill_line_values）
    length: str = ""
    unit: str = ""
    factory_in: str = ""
    org_name: str = ""
    #: 第二SN（选填；双 SN 的 PI 必填）
    sn2: str = ""
    #: SN2十进制流水号（选填；只记录）
    dec2_in: str = ""
    #: 单据在订单快照中的客户编码（模板没有客户编码列，导入记录与号池按它写；可为空）
    customer: str = ""
    #: 行号、流水位数、进制位数、十进制流水（检查通过才有值；流水号没填时按十进制流水换算后写回 serial；
    #: 行号没填时按物料编码、附件项次找到的物料行写回 seq）
    seq: int | None = None
    seq_len: int | None = None
    base: int | None = None
    seq_dec: int | None = None
    #: SN2十进制流水号（检查通过才有值；没填为 None）
    seq2_dec: int | None = None
    #: 单据在订单快照中的生产组织编码（文件里的生产组织编号选填，填了须与它相同；登记、授权范围按它）
    factory: str = ""
    issues: list[tuple[str, dict]] = field(default_factory=list)


# ================================================================== 模板与解析


def _width(c: Column) -> int:
    """模板列宽：完整 SN 宽一些、数字列窄一些，都放得下列名（中文按 2 个字符宽）。"""
    shown = sum(2 if ord(ch) > 0x2E80 else 1 for ch in c.title) + 2
    return max(34 if c.field == "sn" else 12 if c.field in _NUMERIC else 16, shown)


def template() -> Iterator[bytes]:
    """导入模板：第一张表「SN导入」只有一行表头（模板的列，见 HEADERS；必填列前加 * 并标红，每个列名带批注说明），
    各列设为文本格式（长串数字的 SN、带前导 0 的号不会被 Excel 改写）；
    第二张表「填写说明」逐列列出是否必填、填写要求与示例，再列出可另加的旧模板的列（导入只读第一张表）。"""
    shown = [c for c in COLUMNS if c.template]
    wb = Workbook()
    ws = wb.active
    ws.title = "SN导入"
    ws.append([c.title for c in shown])
    for i, c in enumerate(shown):
        col = get_column_letter(i + 1)
        ws.column_dimensions[col].width = _width(c)
        ws.column_dimensions[col].number_format = "@"
        cell = ws.cell(row=1, column=i + 1)
        cell.font = Font(bold=True, color=_RED if c.required else _GREY)
        cell.fill = PatternFill("solid", fgColor=_REQUIRED_FILL if c.required else _OPTIONAL_FILL)
        cell.comment = Comment(f"{'必填' if c.required else '选填'}：{c.hint}\n示例：{c.example}", "溯码中台")
    ws.freeze_panes = "A2"
    guide = wb.create_sheet("填写说明")
    guide.append(["列名", "是否必填", "填写要求", "示例"])
    for c in shown:
        guide.append([c.name, "必填" if c.required else "选填", c.hint, c.example])
        if c.required:
            guide.cell(row=guide.max_row, column=2).font = Font(bold=True, color=_RED)
    guide.append([])
    guide.append([_EXTRA_TITLE])
    guide.cell(row=guide.max_row, column=1).font = Font(bold=True)
    guide.merge_cells(start_row=guide.max_row, start_column=1, end_row=guide.max_row, end_column=4)
    for c in COLUMNS:
        if not c.template:
            guide.append([c.name, "选填", c.hint, c.example])
    guide.append([])
    for line in _GUIDE_NOTES:
        guide.append([line])
        guide.merge_cells(start_row=guide.max_row, start_column=1, end_row=guide.max_row, end_column=4)
    for cell in guide[1]:
        cell.font = Font(bold=True)
    for col, width in zip("ABCD", (16, 10, 70, 18), strict=True):
        guide.column_dimensions[col].width = width
    out = io.BytesIO()
    wb.save(out)
    yield out.getvalue()


_RED = "C00000"
_GREY = "595959"
_REQUIRED_FILL = "FDE9E7"
_OPTIONAL_FILL = "F2F2F2"
#: 「填写说明」页里可另加的列（旧模板的列）的标题
_EXTRA_TITLE = "可另加的列（模板里没有；文件里有这一列时照旧读、照旧检查）"
#: 「填写说明」页末尾的通用说明
_GUIDE_NOTES = (
    "说明：",
    "1. 在「SN导入」表填写，一行一枚号；表头列名不要改（列名前的 * 表示必填，保留或去掉都可以），列的顺序可以调整，"
    "多出的其他列不读。",
    "2. 标 * 的列必须有，且每行都要填；选填的列可以整列不要。",
    "3. 各列已设为文本格式，请不要改成数字格式：前导 0 会原样保留；纯数字的长 SN、较长的十进制流水号存成数字时，"
    "Excel 超过 15 位会丢精度（导入的就是错号）。从别的文件粘贴时请用「选择性粘贴 → 值」；另加的列或用自己的表格"
    "导入时，也请先把这些列设为文本再填写。",
    "4. 物料行按 生产订单号 + 物料编码 + 附件项次 找；同一单据对应多行时不能导入，请加「ERP行号」列指定。"
    "PI、生产组织按生产订单号带出。",
    "5. 米数、产品单位逐行处理：填了用填的；没填按物料行带出（生成页这一行显示的值），物料行也没有则为空。",
    "6. 该单据在系统中已有生成或已分配的 SN 时不能导入（只有导入的、还待分配的号时可以继续导入）。",
    "7. 导入时先检查，逐行列出不能导入的原因；有一行不能导入，整个文件都不导入。",
    "8. SN2：PI 开启了双 SN 的，每行都要填 SN2；单 SN 的 PI 不填（没有双 SN 的 PI 时这一列可以整列不要）。"
    "SN2十进制流水号 只记录，不参与编号、不推送 MES。",
    "9. 旧模板的文件、分配页「已分配」下载的文件照常能导入。",
)


def _text(v: Any) -> str:
    """单元格 → 去首尾空白的字符串；整数值的浮点（Excel 把数字 SN 存成数值）去掉 .0。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _key(v: Any) -> str:
    """表头比较用：去掉空白与必填标记 *（含全角＊），不分大小写。"""
    return "".join(_text(v).split()).lower().lstrip(REQUIRED_MARK + "＊").rstrip(REQUIRED_MARK + "＊")


#: 列名（含别名）→ 固定列
_BY_KEY = {_key(n): c for c in COLUMNS for n in (c.name, *c.aliases)}


def _header_error(missing: list[str]):
    return biz(
        ErrorCode.IMPORT_HEADER_INVALID,
        missing="、".join(missing),
        required="、".join(REQUIRED),
        optional="、".join(OPTIONAL),
    )


def _check_header(cells: list) -> dict[str, int]:
    """按列名认列：返回 Row 字段 → 列下标。必须有的列缺了报 IMPORT_HEADER_INVALID（列出缺的列）；
    同一列出现两次（含别名，如「物料编码」和「物料编号」）报 IMPORT_HEADER_DUPLICATE；其他列名的列不读。"""
    at: dict[str, int] = {}
    for i, v in enumerate(cells):
        c = _BY_KEY.get(_key(v))
        if c is None:
            continue
        if c.field in at:
            raise biz(ErrorCode.IMPORT_HEADER_DUPLICATE, column=c.name)
        at[c.field] = i
    missing = [c.name for c in COLUMNS if c.required and c.field not in at]
    if missing:
        raise _header_error(missing)
    return at


def _cell(cells: list, i: int) -> str:
    return _text(cells[i]) if i < len(cells) else ""


def _check_inflated(content: bytes) -> None:
    """按 zip 目录里登记的解压后大小合计挡住异常文件（不解压）；不是 zip 的交给 load_workbook 报格式不对。
    登记的大小即使造小了也挡得住：zipfile 解压每个成员最多只输出登记的大小。"""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            total = sum(i.file_size for i in z.infolist())
    except (zipfile.BadZipFile, ValueError, OSError):
        return
    if total > MAX_INFLATED_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_INVALID)


def parse(content: bytes) -> list[Row]:
    """读 xlsx 第一张表：首个非空行为表头（按列名认列，见 _check_header），之后按认出的列读数据；返回数据行。
    表头没有的选填列按空处理；认不出的列不读；认得的列都为空的行跳过（只在其他列有内容的行也跳过）。"""
    if not content:
        raise biz(ErrorCode.IMPORT_EMPTY)
    if len(content) > MAX_BYTES:
        raise biz(ErrorCode.IMPORT_FILE_TOO_LARGE, max=MAX_MB)
    _check_inflated(content)
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, TypeError):
        raise biz(ErrorCode.IMPORT_FILE_INVALID) from None
    try:
        ws = wb.worksheets[0] if wb.worksheets else None
        if ws is None:
            raise biz(ErrorCode.IMPORT_EMPTY)
        # 只读模式按表里记的范围（<dimension>）读，不少第三方工具生成的 xlsx 范围记小了，
        # 超出的行、列会被悄悄丢掉（检查通过、导入的枚数却少了）；不信它，按实际有的行列读
        ws.reset_dimensions()
        at: dict[str, int] | None = None
        out: list[Row] = []
        for no, values in enumerate(ws.iter_rows(values_only=True), start=1):
            cells = list(values or ())
            if at is None:
                if any(_text(v) for v in cells):
                    at = _check_header(cells)
                continue
            vals = {f: _cell(cells, i) for f, i in at.items()}
            if not any(vals.values()):
                continue
            out.append(Row(no, **vals))
            if len(out) > MAX_ROWS:
                raise biz(ErrorCode.IMPORT_TOO_MANY, max=MAX_ROWS, rows=f"{MAX_ROWS}+")
        if at is None:
            raise _header_error(REQUIRED)
        if not out:
            raise biz(ErrorCode.IMPORT_EMPTY)
        return out
    finally:
        wb.close()


# ================================================================== 检查


def _chunks(xs: list[str]) -> Iterator[list[str]]:
    for i in range(0, len(xs), CHUNK):
        yield xs[i : i + CHUNK]


def _int(v: str) -> int | None:
    """正整数（Excel 里的数值读出来是 "3"）；不是返回 None。
    用 isdecimal：isdigit 认上标「²」等 int() 转不了的字符，会让检查报 500，而不是逐行列出原因。"""
    return int(v) if v.isdecimal() and int(v) > 0 else None


def _check_values(r: Row, first: dict[str, int]) -> None:
    """不查库的检查：必填、超长、SN 空白 / 不可见字符与文件内重复、行号、进制、流水位数、流水号（通过的算出数值）。"""
    for c in COLUMNS:
        v = getattr(r, c.field)
        if not v:
            if c.required:
                r.issues.append((EMPTY, {"column": c.field}))
        elif len(v) > c.max:
            r.issues.append((TOO_LONG, {"column": c.field, "max": c.max}))
    if r.sn and len(r.sn) <= SN_MAX:
        # 空白，以及零宽空格、BOM 等看不见的字符（复制粘贴常带进来）：带着它的号看着与已有的号一样，
        # 唯一键却认为不同，会绕过防重
        if any(ch.isspace() for ch in r.sn) or not r.sn.isprintable():
            r.issues.append((SN_SPACE, {}))
        if r.sn in first:
            r.issues.append((FILE_DUP, {"row": first[r.sn]}))
        else:
            first[r.sn] = r.row_no
    # 第二SN：同完整 SN 的要求；与文件里的完整 SN、第二SN 合在一起查重（全公司 SN 唯一，不分第一、第二）
    if r.sn2 and len(r.sn2) <= SN_MAX:
        if any(ch.isspace() for ch in r.sn2) or not r.sn2.isprintable():
            r.issues.append((SN2_SPACE, {}))
        if r.sn2 == r.sn:
            r.issues.append((SN2_SAME, {}))
        elif r.sn2 in first:
            r.issues.append((SN2_FILE_DUP, {"row": first[r.sn2]}))
        else:
            first[r.sn2] = r.row_no
    if r.seq_in:
        r.seq = _int(r.seq_in)
        if r.seq is None:
            r.issues.append((SEQ_INVALID, {}))
    if r.base_in:
        r.base = _int(r.base_in)
        if r.base not in BASES:
            r.base = None
            r.issues.append((BASE_INVALID, {"bases": " / ".join(map(str, BASES))}))
    if r.seq_len_in:
        r.seq_len = _int(r.seq_len_in)
        if r.seq_len is None or r.seq_len > codec.MAX_SEQ_LEN:
            r.seq_len = None
            r.issues.append((SEQ_LEN_INVALID, {"max": codec.MAX_SEQ_LEN}))
    # 十进制流水号（必填）：非负整数；流水号（选填）没填按它换算，填了须与它换算的相同
    dec: int | None = None
    if r.dec_in and len(r.dec_in) <= DEC_MAX:
        if r.dec_in.isascii() and r.dec_in.isdigit():
            dec = int(r.dec_in)
        else:
            r.issues.append((DEC_INVALID, {}))
    if r.serial:
        if r.seq_len is not None and len(r.serial) != r.seq_len:
            r.issues.append((SERIAL_LEN_MISMATCH, {"len": r.seq_len}))
        elif r.base is not None and r.seq_len is not None:
            chars = codec.DEFAULT_CHARSETS[r.base]
            if any(ch not in chars for ch in r.serial):
                r.issues.append((SERIAL_CHAR_INVALID, {"base": r.base, "chars": chars}))
            elif dec is not None:
                v = sum(chars.index(ch) * r.base**i for i, ch in enumerate(reversed(r.serial)))
                if v != dec:
                    r.issues.append((SERIAL_DEC_MISMATCH, {"serial": r.serial, "dec": v}))
                else:
                    r.seq_dec = dec
    elif dec is not None and r.base is not None and r.seq_len is not None:
        top = r.base**r.seq_len - 1
        if dec > top:
            r.issues.append((DEC_OVERFLOW, {"base": r.base, "len": r.seq_len, "max": top}))
        else:
            r.seq_dec = dec
            r.serial = _encode(dec, r.base, r.seq_len)
    # SN2十进制流水号（选填，只记录，不参与编号）：非负整数、不超过规则能编出的最大流水；填了须有 SN2
    if r.dec2_in and len(r.dec2_in) <= DEC_MAX:
        if not (r.dec2_in.isascii() and r.dec2_in.isdigit()):
            r.issues.append((DEC2_INVALID, {}))
        elif int(r.dec2_in) > DEC2_TOP:
            # 字符串：超出 JS 整数精度，页面原样显示
            r.issues.append((DEC2_OVERFLOW, {"max": str(DEC2_TOP)}))
        elif not r.sn2:
            r.issues.append((DEC2_NO_SN2, {}))
        else:
            r.seq2_dec = int(r.dec2_in)


def _encode(dec: int, base: int, n: int) -> str:
    """十进制流水 → 按进制默认字符表写成 n 位（左侧补 0）；调用方保证不超出 n 位。"""
    chars = codec.DEFAULT_CHARSETS[base]
    out = []
    for _ in range(n):
        dec, d = divmod(dec, base)
        out.append(chars[d])
    return "".join(reversed(out))


def _snapshot(bills: list[str]) -> tuple[dict[str, dict], dict[tuple[str, int], dict]]:
    """单据（PI、生产组织、客户）与其物料行（带生效的附件项次、米数，含生成页补填的），按单据编号、（单据, 行号）。"""
    heads: dict[str, dict] = {}
    lines: dict[tuple[str, int], dict] = {}
    vrule = line_void.current()
    for part in _chunks(bills):
        for b in db.all(
            "SELECT m.bill_no, MIN(m.pi) pi, MIN(m.org_code) org_code, MIN(m.org_name) org_name, "
            "MIN(m.customer_code) customer_code, MIN(f.factory_name) factory_name "
            "FROM sn_prd_mo m LEFT JOIN sn_factory f ON f.factory_code = m.org_code "
            f"WHERE m.bill_no IN ({marks(len(part))}) GROUP BY m.bill_no",
            *part,
        ):
            heads[b["bill_no"]] = b
        ls = db.all(f"SELECT * FROM sn_prd_mo WHERE bill_no IN ({marks(len(part))}) ORDER BY bill_no, seq", *part)
        for x in orders.effective_lines(ls):
            # 失效的物料行（line_void）不能作导入目标
            x["void"] = vrule.is_void(x)
            lines[(x["bill_no"], int(x["seq"]))] = x
    return heads, lines


def _used_bills(bills: list[str]) -> dict[str, int]:
    """单据 → 本系统里挂在该单据上、已生成或已分配的号的枚数（按号的当前挂靠，不分物料行）：
    生成的号（origin = GEN，不论状态）+ 已分配的导入号（待推送、已推送、已分配）。
    只有待分配的导入号不算（同一单据可分几次导入）。"""
    out: dict[str, int] = {}
    for part in _chunks(bills):
        for x in db.all(
            f"SELECT bill_no, COUNT(*) n FROM sn_item WHERE bill_no IN ({marks(len(part))}) "
            "AND (origin = 'GEN' OR status <> 'PENDING_ALLOC') GROUP BY bill_no",
            *part,
        ):
            out[x["bill_no"]] = int(x["n"])
    return out


def _check_order(
    cu: CurrentUser,
    r: Row,
    b: dict,
    line: dict | None,
    used: dict[str, int],
    duals: set[str] | None = None,
    ls: list[dict] | None = None,
    offs: dict[str, set[int]] | None = None,
) -> None:
    """与订单快照对照：PI（没填按单据带出，填了须相同；单据没有 PI 不能导入）、生产组织（名称、编号填了须相符），
    物料行：填了 ERP行号按它找（line），物料编码、附件项次须与该行相同（须与该行生效的附件项次相同，该行没有附件项次
    不能导入）；没填按 物料编码 + 附件项次 在该单据的物料行（ls）里找（见 _match_line）；授权范围；
    该单据在本系统已有生成或已分配的号不能导入。SN2 见 _sn2_issue（offs：单据 → 不生成 SN2 的行号）。"""
    r.factory = b["org_code"] or ""
    r.customer = b["customer_code"] or ""
    if not b["pi"]:
        r.issues.append((BILL_NO_PI, {"bill_no": r.bill}))
    elif not r.pi:
        # 模板不列 PI（2026-12-29）：文件里没有 PI 列或没填，按单据带出
        r.pi = b["pi"]
    elif b["pi"] != r.pi:
        r.issues.append((PI_MISMATCH, {"bill_no": r.bill, "pi": b["pi"]}))
    name = b["factory_name"] or b["org_name"] or ""
    org = {"bill_no": r.bill, "factory": f"{r.factory} {name}".strip()}
    if r.factory_in and r.factory_in != r.factory:
        r.issues.append((ORG_MISMATCH, org))
    elif r.org_name and r.org_name not in {b["org_name"], b["factory_name"]} - {None, ""}:
        # 编号填了且相符：只是名称不对；没填编号：生产组织（按名称）与单据不符
        if r.factory_in:
            r.issues.append((ORG_NAME_MISMATCH, {"factory": r.factory, "name": name or "—"}))
        else:
            r.issues.append((ORG_MISMATCH, org))
    if not cu.is_admin and r.factory not in cu.factories:
        r.issues.append((FACTORY_FORBIDDEN, {"factory": r.factory}))
    n = used.get(r.bill, 0)
    if n:
        r.issues.append((BILL_HAS_SN, {"bill_no": r.bill, "count": n}))
    is_dual = bool(duals) and b["pi"] in duals
    if r.sn2 and not is_dual:
        r.issues.append((SN2_NOT_DUAL, {"pi": b["pi"]}))
    # 双 SN：SN2 按物料行判断，物料行找完再看；问题排在原来的位置（物料行的问题之前）
    pos = len(r.issues)
    _check_line(r, line, ls or [])
    if is_dual:
        issue = _sn2_issue(r, b, ls or [], (offs or {}).get(r.bill, set()))
        if issue is not None:
            r.issues.insert(pos, issue)


def _sn2_issue(r: Row, b: dict, ls: list[dict], offs: set[int]) -> tuple[str, dict] | None:
    """双 SN 的 PI 按物料行判断 SN2（2026-12-30）：设为生成 SN2 的行（默认）须填，设为不生成的行不能填（offs：本单据
    不生成 SN2 的行号）。物料行没定下来（行号不对、对应多行等）时：单据没有不生成的行按 PI 判断（须填），
    有则只报物料行的问题。"""
    if r.seq is not None and any(int(x["seq"]) == r.seq for x in ls):
        off = r.seq in offs
    elif offs:
        return None
    else:
        off = False
    if off and r.sn2:
        return (SN2_LINE_OFF, {"bill_no": r.bill, "seq": r.seq})
    if not off and not r.sn2:
        return (SN2_REQUIRED, {"pi": b["pi"]})
    return None


def _check_line(r: Row, line: dict | None, ls: list[dict]) -> None:
    """物料行：填了 ERP行号按它找（line），没填按 物料编码 + 附件项次 找（见 _match_line）。"""
    if not r.seq_in:
        _match_line(r, ls)
        return
    if r.seq is None:
        return
    if line is None:
        r.issues.append((LINE_NOT_FOUND, {"bill_no": r.bill, "seq": r.seq}))
        return
    at = {"bill_no": r.bill, "seq": r.seq}
    if line.get("void"):
        r.issues.append((LINE_VOID, at))
    if r.material and r.material != (line["material_code"] or ""):
        r.issues.append((MATERIAL_MISMATCH, {**at, "material": line["material_code"] or "—"}))
    eff_attach = line["eff_attach"] or ""
    if r.attach and r.attach != eff_attach:
        if eff_attach:
            r.issues.append((ATTACH_MISMATCH, {**at, "attach": eff_attach}))
        else:
            r.issues.append((LINE_NO_ATTACH, at))
    # 米数不与物料行比：导入的米数覆盖金蝶值（PRD 文首 2026-11-30 变更第 3 条，见 generate.import_values）


def _seqs(xs: list[dict]) -> str:
    return "、".join(str(x["seq"]) for x in xs)


def _match_line(r: Row, ls: list[dict]) -> None:
    """没填 ERP行号（2026-12-29 模板不列）：在该单据的物料行（ls，按行号）里找物料编码、生效的附件项次都相同的行。
    只有一行没失效的就用它（行号写回 r.seq，之后与填了 ERP行号的同样写入）；有几行时不能导入，列出行号，
    须在文件里加「ERP行号」列指定；只有失效的行、单据没有这个物料、该物料的行都没有附件项次、附件项次对不上时
    分别报出（物料编码、附件项次没填时已报为空，不再找）。"""
    if not r.material or not r.attach:
        return
    mats = [x for x in ls if (x["material_code"] or "") == r.material]
    same = [x for x in mats if (x["eff_attach"] or "") == r.attach]
    live = [x for x in same if not x.get("void")]
    if len(live) == 1:
        r.seq = int(live[0]["seq"])
    elif live:
        r.issues.append(
            (LINE_AMBIGUOUS, {"bill_no": r.bill, "material": r.material, "attach": r.attach, "seqs": _seqs(live)})
        )
    elif same:
        r.issues.append((LINE_VOID, {"bill_no": r.bill, "seq": _seqs(same)}))
    elif not mats:
        r.issues.append((MATERIAL_NOT_FOUND, {"bill_no": r.bill, "material": r.material}))
    elif not any(x["eff_attach"] for x in mats):
        r.issues.append((LINE_NO_ATTACH, {"bill_no": r.bill, "seq": _seqs(mats)}))
    else:
        attaches = "、".join(dict.fromkeys(x["eff_attach"] or "—" for x in mats))
        r.issues.append(
            (ATTACH_NOT_FOUND, {"bill_no": r.bill, "material": r.material, "attach": r.attach, "attaches": attaches})
        )


def _validate(cu: CurrentUser, rows: list[Row]) -> None:
    """逐行检查，问题记到 row.issues。

    查号池用普通读、不加锁：确定导入时事务在拿到 PI 操作锁之后才开始，同 PI 的生成、分配、转移、删号都已提交；
    别的 PI 刚写入的同号由号池唯一键 ux_item_sn 兜底（写入时报 IMPORT_CONFLICT）。
    不用 LOCK IN SHARE MODE：查不存在的号时它在唯一索引上加间隙锁，两张不同 PI 的文件同时确定导入
    （SN 落在同一间隙，如都是新号段）会互相卡住成死锁，失败的一方只能报「稍后重试」。"""
    first: dict[str, int] = {}
    for r in rows:
        _check_values(r, first)
    bills = sorted({r.bill for r in rows if r.bill and len(r.bill) <= CODE_MAX})
    heads, lines = _snapshot(bills)
    # 单据 → 物料行（按行号）：没填 ERP行号的按物料编码、附件项次在里面找
    per_bill: dict[str, list[dict]] = {}
    for (bill, _seq), x in sorted(lines.items()):
        per_bill.setdefault(bill, []).append(x)
    # 确定导入时已持有这些 PI 的操作锁（生成、分配、转移同一把锁），读到的已生成 / 已分配不会在导入中途变
    used = _used_bills(sorted(heads))
    duals = rules.dual_pis(b["pi"] for b in heads.values())
    # 双 SN 的 PI 各单据不生成 SN2 的行号（物料行 SN2 设置，2026-12-30）
    offs = dual.sn2_off_of(no for no, b in heads.items() if b["pi"] in duals)
    for r in rows:
        if not r.bill or len(r.bill) > CODE_MAX:
            continue
        b = heads.get(r.bill)
        if b is None:
            r.issues.append((BILL_NOT_FOUND, {"bill_no": r.bill}))
            continue
        line = None if r.seq is None else lines.get((r.bill, r.seq))
        _check_order(cu, r, b, line, used, duals, per_bill.get(r.bill, []), offs)
    _fill_line_values(rows, lines)
    # 与号池、已导入的号重复（文件里的完整 SN 与第二SN 一起查：与号池的第一 SN、第二 SN 都不能相同）
    sns = sorted(first)
    pool: dict[str, str] = {}
    done: dict[str, str] = {}
    for part in _chunks(sns):
        for x in db.all(f"SELECT sn, pi_no FROM sn_item WHERE sn IN ({marks(len(part))})", *part):
            pool[x["sn"]] = x["pi_no"]
        # 双 SN：第二 SN 同样全局唯一；导入的第二SN 报「已导入」（导入单号即它的 gen_batch）
        for x in db.all(
            "SELECT s.sn2 sn, i.pi_no, IF(i.origin = 'IMPORT', s.gen_batch, NULL) import_no "
            f"FROM sn_item_sub s JOIN sn_item i ON i.id = s.item_id WHERE s.sn2 IN ({marks(len(part))})",
            *part,
        ):
            pool[x["sn"]] = x["pi_no"]
            if x["import_no"]:
                done[x["sn"]] = x["import_no"]
        for x in db.all(
            f"SELECT sn, import_no FROM sn_import_item WHERE sn IN ({marks(len(part))}) AND deleted_at IS NULL",
            *part,
        ):
            done[x["sn"]] = x["import_no"]
    for r in rows:
        # 导入的号也在号池里：导入过的报「已导入」，其余在号池里的报「号池已有」
        if r.sn in done:
            r.issues.append((IMPORTED, {"import_no": done[r.sn]}))
        elif r.sn in pool:
            r.issues.append((IN_POOL, {"pi": pool[r.sn]}))
        if r.sn2 in done:
            r.issues.append((SN2_IMPORTED, {"import_no": done[r.sn2]}))
        elif r.sn2 in pool:
            r.issues.append((SN2_IN_POOL, {"pi": pool[r.sn2]}))


def _fill_line_values(rows: list[Row], lines: dict[tuple[str, int], dict]) -> None:
    """米数、产品单位没填的行（含文件里没有这一列）按物料行带出（2026-12-29）：生成页这一行显示的值
    （见 generate.shown_values），物料行也没有则仍为空；逐行、逐列各自处理，填了的不动。
    确定导入时在 PI 操作锁与事务里重新检查，带出的是那时的值；带出的值与填的同样写入导入记录与号池。"""
    keys = sorted({(r.bill, r.seq) for r in rows if r.seq is not None and not (r.length and r.unit)} & lines.keys())
    if not keys:
        return
    shown = generate.shown_values([lines[k] for k in keys])
    for r in rows:
        v = shown.get((r.bill, r.seq)) if r.seq is not None else None
        if v is None:
            continue
        r.length = r.length or v[0]
        r.unit = r.unit or v[1]


def _issue_rows(rows: list[Row]) -> list[dict]:
    return [
        {
            "row": r.row_no,
            "pi": r.pi,
            "bill_no": r.bill,
            "sn": r.sn,
            "issues": [{"code": c, "params": p} for c, p in r.issues],
        }
        for r in rows
        if r.issues
    ][:ISSUE_LIST_MAX]


def check(cu: CurrentUser, content: bytes) -> dict:
    """检查（不落库）：总行数、可导入行数、问题行数与问题行（最多列出 ISSUE_LIST_MAX 行）、涉及的 PI / 单据数。"""
    rows = parse(content)
    _validate(cu, rows)
    bad = sum(1 for r in rows if r.issues)
    return {
        "total": len(rows),
        "ok": len(rows) - bad,
        "bad": bad,
        "issues": _issue_rows(rows),
        "pis": len({r.pi for r in rows if r.pi}),
        "bills": len({r.bill for r in rows if r.bill}),
        "importable": bad == 0,
    }


# ================================================================== 导入


#: 导入记录：文件里的全部列（当前行号 cur_bill_seq 先同行号，号转移时随号改）
_INSERT = (
    "INSERT INTO sn_import_item(import_no, sn, pi_no, bill_no, bill_seq, cur_bill_seq, material_code, attach_no, "
    "length_text, serial_text, seq_base, seq_len, seq_dec, unit, customer_code, factory_code, file_name, row_no, "
    "created_by, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
)
#: 号池（结构不变）：待分配，挂在单据序号 0；SN、PI、单据、物料编码、附件项次、米数取文件里的（米数没填按物料行
#: 带出，见 _fill_line_values；都没有为 NULL，与规则不带米数时相同），生产组织、客户编码取单据的；
#: 没有规则与流水（seq_pi_no 空串、seq_dec = 导入记录 id、规则版本 0），
#: 行号、流水号等在导入记录里
_INSERT_ITEM = (
    "INSERT INTO sn_item(sn, origin, pi_no, customer_code, bill_no, bill_seq, material_code, gen_org_code, "
    "gen_bill_no, gen_bill_seq, seq_pi_no, seq_dec, length_text, attach_no, rule_version_id, gen_batch, status, "
    "created_at, updated_at) "
    "VALUES (%s,'IMPORT',%s,%s,%s,0,%s,%s,%s,0,'',%s,%s,%s,0,%s,'PENDING_ALLOC',%s,%s)"
)
#: 第二SN（结构不变）：挂在号池这枚号上；没有规则与流水（seq_prefix 空串、seq_dec = 导入记录 id、规则版本 0），
#: 流水归属 PI 为导入的 PI，gen_batch 为导入单号
_INSERT_SUB = (
    "INSERT INTO sn_item_sub(item_id, sn2, seq_pi_no, seq_dec, seq_prefix, rule_version_id, gen_batch, created_at) "
    "VALUES (%s,%s,%s,%s,'',0,%s,%s)"
)
#: SN2十进制流水号（2026-12-29，填了的才写）：按导入记录 id 记下，只记录、不参与编号、不推送 MES
_INSERT_DEC2 = "INSERT INTO sn_import_item_sub(import_item_id, seq2_dec) VALUES (%s,%s)"


def _bill_pis(bills: list[str]) -> set[str]:
    """单据在订单快照中的 PI（文件里可以没有 PI 列，PI 按单据带出；导入前按它拿 PI 操作锁）。"""
    out: set[str] = set()
    for part in _chunks(bills):
        out.update(db.column(f"SELECT DISTINCT pi FROM sn_prd_mo WHERE bill_no IN ({marks(len(part))})", *part))
    return out - {""}


def run(cu: CurrentUser, content: bytes, file_name_in: str | None) -> dict:
    """确定导入：PI 操作锁 + 事务内重新检查，有问题行整个文件不导入；否则写入导入记录与号池（待分配）。
    返回导入单号与枚数。"""
    if not (cu.is_admin or cu.is_operator):
        raise biz(ErrorCode.FORBIDDEN)
    rows = parse(content)
    file_name = util.cut(util.trim(file_name_in), 255) or ""
    # 第二 SN 的前缀锁：导入的号以第二 SN 用的前缀开头时，与这些前缀的生成排队（第二 SN 与号池的号分在两张表，
    # 唯一键管不到两表之间：生成写第二 SN 时查号池，导入时查第二 SN，前缀锁保证两边看到对方已提交的号）
    seconds = rules.second_prefixes_of(r.sn for r in rows if r.sn)
    # 与生成、删号、分配、转移共用 PI 操作锁（PI 正在生成时拿不到，提示稍后再试）：文件里填的 PI 与单据的 PI
    # （文件里可以没有 PI 列，PI 按单据带出）
    pis = {r.pi for r in rows if r.pi} | _bill_pis(sorted({r.bill for r in rows if r.bill and len(r.bill) <= CODE_MAX}))
    with locks.with_pi_lock(*sorted(pis)), db.tx():
        locks.hold_prefixes(seconds)
        _validate(cu, rows)
        bad = sum(1 for r in rows if r.issues)
        if bad:
            raise biz(ErrorCode.IMPORT_HAS_ISSUES, count=bad)
        # 拿锁之后单据的 PI 刚被订单同步改了：没锁住新 PI，整个文件不导入
        moved = next((r for r in rows if r.pi not in pis), None)
        if moved is not None:
            raise biz(ErrorCode.IMPORT_PI_CHANGED, bill_no=moved.bill, pi=moved.pi)
        now = util.now()
        no = util.next_id("IM")
        for i in range(0, len(rows), CHUNK):
            part = rows[i : i + CHUNK]
            sns = [r.sn for r in part]
            try:
                db.exec_many(
                    _INSERT,
                    [
                        (
                            no,
                            r.sn,
                            r.pi,
                            r.bill,
                            r.seq,
                            r.seq,
                            r.material,
                            r.attach,
                            r.length or None,
                            r.serial,
                            r.base,
                            r.seq_len,
                            r.seq_dec,
                            r.unit,
                            r.customer,
                            r.factory,
                            file_name,
                            r.row_no,
                            cu.emp_no,
                            now,
                        )
                        for r in part
                    ],
                )
                ids = {
                    x["sn"]: x["id"]
                    for x in db.all(
                        f"SELECT id, sn FROM sn_import_item WHERE import_no = %s AND sn IN ({marks(len(sns))})",
                        no,
                        *sns,
                    )
                }
                dec2 = [(ids[r.sn], r.seq2_dec) for r in part if r.seq2_dec is not None]
                if dec2:
                    db.exec_many(_INSERT_DEC2, dec2)
                db.exec_many(
                    _INSERT_ITEM,
                    [
                        (
                            r.sn,
                            r.pi,
                            r.customer,
                            r.bill,
                            r.material,
                            r.factory,
                            r.bill,
                            ids[r.sn],
                            r.length or None,
                            r.attach,
                            no,
                            now,
                            now,
                        )
                        for r in part
                    ],
                )
                # 全公司 SN 唯一登记（兜底：与第二 SN 相同时也由数据库拦下，见 registry）
                registry.add(sns, registry.FIRST)
                duo = [r for r in part if r.sn2]
                if duo:
                    item_of = {
                        x["sn"]: x["id"]
                        for x in db.all(
                            f"SELECT id, sn FROM sn_item WHERE sn IN ({marks(len(duo))})", *[r.sn for r in duo]
                        )
                    }
                    db.exec_many(_INSERT_SUB, [(item_of[r.sn], r.sn2, r.pi, ids[r.sn], no, now) for r in duo])
                    registry.add([r.sn2 for r in duo], registry.SECOND)
                # 导入的号以前在本系统生成、删过（可能已交付 MES）：rev 接着删前的往上加
                generate.continue_deleted_rev(sns)
                bill_stats.touch_many((r.pi, r.bill) for r in part)
            except pymysql.err.IntegrityError as ex:
                if not is_duplicate(ex):
                    raise
                # 检查之后别人刚生成或导入了同样的号。用加锁读读最新提交的：普通读是本事务开始时的快照，
                # 看不到对方刚提交的号（报出的 SN 会不准）；这里之后整笔回滚，锁随即释放
                every = sns + [r.sn2 for r in part if r.sn2]
                hit = db.one(
                    f"SELECT sn FROM sn_item WHERE sn IN ({marks(len(every))}) LIMIT 1 LOCK IN SHARE MODE", *every
                )
                if hit is None:
                    # 与第二 SN 相同（第二 SN 的唯一键或全公司 SN 唯一登记拦下的）
                    hit = registry.holder(every)
                raise biz(ErrorCode.IMPORT_CONFLICT, sn=hit["sn"] if hit else part[0].sn) from None
        bills = sorted({r.bill for r in rows})
        for b in bills:
            changes.ensure_ledger(b)
        # quick：与生成、分配相同，台账的暂停原因按当前值读（共享锁）。普通读是本事务开始时的快照，
        # 导入期间订单变更刚把单据暂停时读到的是「未暂停」，会把该单已有的号的暂停标记清掉、新号也不带暂停
        changes.refresh_items(bills, quick=True)
        by_bill: dict[tuple[str, str], list[Row]] = {}
        for r in rows:
            by_bill.setdefault((r.pi, r.bill), []).append(r)
        for (pi, bill), rs in sorted(by_bill.items()):
            ss = sorted(r.sn for r in rs)
            audit.record(
                cu,
                audit.entry(audit.SN_IMPORT)
                .factory(rs[0].factory or None)
                .pi(pi)
                .bill(bill)
                .range(ss[0], ss[-1])
                .count(len(rs))
                .status(None, util.PENDING_ALLOC)
                .batch(no)
                .info(f"file={file_name} rows={rs[0].row_no}..{rs[-1].row_no} sn2={sum(1 for r in rs if r.sn2)}"),
            )
    return {
        "import_no": no,
        "qty": len(rows),
        "pis": len({r.pi for r in rows}),
        "bills": len(by_bill),
    }


# ================================================================== 列表


@dataclass
class Filter:
    pi_no: str | None = None
    bill_no: str | None = None
    sn: str | None = None
    import_no: str | None = None


_FIELDS = (
    "id",
    "import_no",
    "sn",
    "pi_no",
    "bill_no",
    "bill_seq",
    "cur_bill_seq",
    "material_code",
    "attach_no",
    "serial_text",
    "seq_base",
    "seq_len",
    "unit",
    "customer_code",
    "factory_code",
    "file_name",
    "row_no",
    "created_by",
    "deleted_by",
)
_COLS = ", ".join(f"s.{k}" for k in _FIELDS)
#: 导入记录 → 号池里的这枚号（号池的 seq_dec 即导入记录 id，走流水唯一键）
IMPORT_JOIN = "i.seq_pi_no = '' AND i.seq_dec = s.id AND i.origin = 'IMPORT'"
#: 导入页列出的号：没删除、号还在原单上（号池现在的单据 = 导入时的单据；转到别的单据的归目标单据管）
_SHOWN_JOIN = f"JOIN sn_item i ON {IMPORT_JOIN} AND i.bill_no = s.bill_no"


def _list_where(cu: CurrentUser, f: Filter) -> tuple[str, list[Any], tuple[str, ...] | None]:
    """导入页列表的条件（导入记录 s，与 _SHOWN_JOIN 连用）：没删除；普通操作员只看授权组织的（按导入时的组织）；
    按 PI、单据编号、导入单号、SN 前缀筛选。"""
    where = ["s.deleted_at IS NULL"]
    args: list[Any] = []
    facs = cu.read_factories(None)
    if facs is not None:
        where.append(f"s.factory_code IN ({marks(len(facs))})")
        args += facs
    for col, v in (("pi_no", f.pi_no), ("bill_no", f.bill_no), ("import_no", f.import_no)):
        v = util.trim(v)
        if v:
            where.append(f"s.{col} = %s")
            args.append(v)
    sn = util.trim(f.sn)
    if sn:
        where.append("s.sn LIKE %s")
        args.append(util.like_prefix(sn))
    return " AND ".join(where), args, facs


def items(cu: CurrentUser, f: Filter, q: util.Page) -> dict:
    """已导入的号（新的在前）：只列没删除、还在原单上的号（见 _SHOWN_JOIN）；按 PI、单据编号、SN（前缀）、导入单号
    筛选；普通操作员只看授权组织的（按导入时的组织）。带导入时的各列，及号在号池中的当前挂靠（PI、单据、行号、
    生产组织；同单据换行、转组织后与导入时不同）与状态。deleted_by / deleted_at 保留字段（列出的都没删除，为空）。"""
    w, args, _ = _list_where(cu, f)
    total = db.count(f"SELECT COUNT(*) FROM sn_import_item s {_SHOWN_JOIN} WHERE {w}", *args)
    rows = db.all(
        f"SELECT {_COLS}, s.length_text, s.created_at, s.deleted_at, i.status, i.factory_code cur_factory, "
        "i.pi_no cur_pi, i.bill_no cur_bill, s2.sn2, d2.seq2_dec FROM sn_import_item s "
        f"{_SHOWN_JOIN} LEFT JOIN sn_item_sub s2 ON s2.item_id = i.id "
        "LEFT JOIN sn_import_item_sub d2 ON d2.import_item_id = s.id "
        f"WHERE {w} ORDER BY s.id DESC LIMIT %s OFFSET %s",
        *args,
        q.size,
        q.offset,
    )
    return util.page_result(
        [
            {
                **{k: r[k] for k in _FIELDS},
                "length": r["length_text"] or "",
                "created_at": util.fmt(r["created_at"]),
                "deleted_at": util.fmt(r["deleted_at"]),
                "status": r["status"],
                "allocated_to": r["cur_factory"],
                "cur_pi": r["cur_pi"],
                "cur_bill": r["cur_bill"],
                "sn2": r["sn2"],
                # SN2十进制流水号（只记录；没填为 None）：按字符串给，超出 JS 整数精度
                "seq2_dec": None if r["seq2_dec"] is None else str(r["seq2_dec"]),
            }
            for r in rows
        ],
        total,
        q,
    )


def imports(cu: CurrentUser, f: Filter, q: util.Page) -> dict:
    """已导入的号按导入单号汇总（新的在前），导入页列表一行一个导入单（展开看逐枚的号，见 items）：
    只算没删除、还在原单上的号（见 _SHOWN_JOIN），一枚都没有的导入单不列出；
    文件名、涉及的 PI 与单据、生产组织、枚数、待分配 / 已分配枚数、导入人与时间；
    deletable：列出的导入单都能整单删除（状态不限，删除时后台照常重新检查）；deleted_by / deleted_at 保留字段（为空）。
    筛选与 items 相同（PI、单据编号、SN 前缀、导入单号）：导入单里有一枚号符合即列出整个导入单；
    普通操作员只看授权组织的记录（按导入时的组织）。"""
    w, args, facs = _list_where(cu, f)
    total = db.count(f"SELECT COUNT(DISTINCT s.import_no) FROM sn_import_item s {_SHOWN_JOIN} WHERE {w}", *args)
    nos = db.column(
        f"SELECT s.import_no FROM sn_import_item s {_SHOWN_JOIN} WHERE {w} GROUP BY s.import_no "
        "ORDER BY MAX(s.id) DESC LIMIT %s OFFSET %s",
        *args,
        q.size,
        q.offset,
    )
    out: list[dict] = []
    if nos:
        fsql, fargs = ("", []) if facs is None else (f" AND s.factory_code IN ({marks(len(facs))})", list(facs))
        rows = db.all(
            "SELECT s.import_no, MAX(s.file_name) file_name, COUNT(*) qty, "
            "GROUP_CONCAT(DISTINCT s.pi_no ORDER BY s.pi_no SEPARATOR ',') pis, "
            "GROUP_CONCAT(DISTINCT s.bill_no ORDER BY s.bill_no SEPARATOR ',') bills, "
            "GROUP_CONCAT(DISTINCT s.factory_code ORDER BY s.factory_code SEPARATOR ',') factories, "
            "MIN(s.created_by) created_by, MIN(s.created_at) created_at, SUM(i.status = 'PENDING_ALLOC') pending, "
            "SUM(i.status <> 'PENDING_ALLOC') allocated "
            f"FROM sn_import_item s {_SHOWN_JOIN} "
            f"WHERE s.import_no IN ({marks(len(nos))}) AND s.deleted_at IS NULL" + fsql + " GROUP BY s.import_no",
            *nos,
            *fargs,
        )
        by_no = {r["import_no"]: r for r in rows}
        for no in nos:
            r = by_no.get(no)
            if r is None:
                continue
            allocated = int(r["allocated"] or 0)
            out.append(
                {
                    "import_no": no,
                    "file_name": r["file_name"] or "",
                    "qty": int(r["qty"]),
                    "pis": (r["pis"] or "").split(",") if r["pis"] else [],
                    "bills": (r["bills"] or "").split(",") if r["bills"] else [],
                    "factories": (r["factories"] or "").split(",") if r["factories"] else [],
                    "pending": int(r["pending"] or 0),
                    "allocated": allocated,
                    "created_by": r["created_by"],
                    "created_at": util.fmt(r["created_at"]),
                    "deleted_by": None,
                    "deleted_at": None,
                    "deletable": True,
                }
            )
    return util.page_result(out, total, q)


def with_details(rows: list[dict]) -> list[dict]:
    """rows（号池的行，带 seq_pi_no、seq_dec）里 SN 导入的号带上导入记录 r["import"]（见 details），导出、查询用；
    生成的号不变，没有导入的号时不查库。"""
    imp = [r for r in rows if not r["seq_pi_no"]]
    if imp:
        d = details([r["seq_dec"] for r in imp])
        for r in imp:
            r["import"] = d.get(int(r["seq_dec"]))
    return rows


def details(ids: list[int]) -> dict[int, dict]:
    """导入记录 id（号池里导入的号的 seq_dec）→ 行号、当前行号、流水号、进制、流水位数、十进制流水、产品单位、PI。
    推送 / 拉取 / 转出的明细与导出、查询用；没有导入的号时不查库。"""
    out: dict[int, dict] = {}
    uniq = sorted({int(x) for x in ids})
    for i in range(0, len(uniq), CHUNK):
        part = uniq[i : i + CHUNK]
        for r in db.all(
            "SELECT id, pi_no, bill_seq, cur_bill_seq, serial_text, seq_base, seq_len, seq_dec, unit "
            f"FROM sn_import_item WHERE id IN ({marks(len(part))})",
            *part,
        ):
            out[int(r["id"])] = r
    return out


# ================================================================== 整单删除


def _records(cu: CurrentUser, no_in: str | None) -> tuple[str, list[dict]]:
    """导入单的未删除记录；不存在或已删除报 IMPORT_NOT_FOUND；普通操作员须有导入单涉及的全部生产组织的权限
    （按导入时的组织；要删的号现在的组织在删除时另查）。"""
    no = util.trim(no_in)
    recs = (
        db.all("SELECT * FROM sn_import_item WHERE import_no = %s AND deleted_at IS NULL ORDER BY id", no) if no else []
    )
    if not recs:
        raise biz(ErrorCode.IMPORT_NOT_FOUND, import_no=no)
    cu.check_write(*{r["factory_code"] for r in recs})
    return no, recs


def summary(cu: CurrentUser, no_in: str | None) -> dict:
    """整单删除确认：导入单里还在原单上的号（要删的号，状态不限）的枚数、各状态枚数、待分配 / 已分配枚数、
    涉及的 PI、单据与生产组织、要作废的交付批次；转到别的单据的号不删、不算。一枚都没有报 IMPORT_NOT_FOUND。"""
    no, recs = _records(cu, no_in)
    s = deletion.preview_import(cu, no, [r["bill_no"] for r in recs])
    if not s["qty"]:
        raise biz(ErrorCode.IMPORT_NOT_FOUND, import_no=no)
    pending = int(s["by_status"].get(util.PENDING_ALLOC, 0))
    return {
        "import_no": no,
        "qty": s["qty"],
        "by_status": s["by_status"],
        "pending": pending,
        "allocated": s["qty"] - pending,
        "pis": s["pis"],
        "bills": sorted({x["bill_no"] for x in s["lines"]}),
        "orgs": s["orgs"],
        "batches": s["batches"],
        "deletable": True,
    }


def delete(cu: CurrentUser, no_in: str | None, reason: str | None = None) -> dict:
    """整单删除：导入单里还在原单上的号（状态不限）与生成页删号一样删除（见 deletion.delete_import）；
    返回导入单号、删除单号、枚数、单据数、作废与重建的批次。"""
    no, recs = _records(cu, no_in)
    r = deletion.delete_import(cu, no, [x["bill_no"] for x in recs], reason)
    return {
        "import_no": no,
        "del_no": r["del_no"],
        "qty": r["qty"],
        "bills": r["bills"],
        "voided": r["voided"],
        "rebuilt": r["rebuilt"],
    }
