"""托号登记的计算（2026-12-17，从《生产线装箱资料汇总》各工作表的「托盘号 / 托盘尺寸 / 托盘材质 / 托盘总重」整理）：
只做计算和格式，不读写库。页面预览与正式写入都走这里，保证同一套算法。

从装箱资料归纳的规则：
1. **托号在一张装托单（一次出货 / 一个托号组）内连续编号**：从起始托号（默认 1）起，每加一托 + 1。
   一张装托单可以装多个生产单、多个 PI（如 0832-2073 与 0832-2066 共用 1/23～23/23；
   0527-3145 与 0527-3256 接着编 15、16、17），同一个 PI 分两次出货时第二次重新从 1 起
   （如 0527-3346 第一次 1～5、第二次 1～2）。所以编号范围交给用户建「装托单」决定，不按 PI 固定。
2. **托号显示**两种：只写序号（0527 等客户：1、2、3）；序号 / 总托数（0832：1/104 … 104/104）。
   总托数默认取本装托单的最大托号（加托、删托后自动变），也可以填计划总托数（未装完先按计划打印）。
3. **箱号段与箱数**：箱号写成「起始-结束」（01-20、001-017、A14-A32、1489-1512），单箱只写一个号（01、A33）；
   箱数 = 结束 - 起始 + 1（前缀须相同，数字部分按位数补零显示，如 001-017）。写不成号段的（如「1 OF 2」）手填箱数。
4. **按每托箱数自动拆托**：一段箱号（或箱数）按「每托箱数」依次装托，最后一托装余数。
   例：0527-1772 箱 01-979 每托 54 箱 → 托 1～18 各 54 箱、托 19 装 973-979 共 7 箱；
   0832-2402 箱 029-136 每托 8 箱 → 14 托，最后一托 133-136 共 4 箱。
5. **数量（PCS）**：每托数量 = 本托箱数 × 每箱数量；填了总数量时最后一托 = 总数量 - 前面各托（尾箱不满）。
   例：0527-1772 箱 1196-1228 共 33 箱、每箱 6 个但总数 194 → 最后一托 194 而不是 198。
6. **托盘总重** = Σ（单箱毛重 × 箱数）+ 托盘自重。装箱资料里的公式就是这样写的
   （=12.8*8+13：8 箱 × 12.8 kg + 托盘 13 kg），
   按全部有毛重的托核算，自重多为 97*97 / 102*102 托盘 13 kg、125*125 托盘 17 kg、120*80 托盘 10～13 kg。
   计算总重之外还可以填实称总重（过磅），显示、导出以实称为准，两者都保留。
7. **托盘尺寸**写成「长*宽*高」（cm），高度是装好后的整托高度（同一种托盘每托不同，如最后一托 102*102*45）；
   体积 m³ = 长 × 宽 × 高 / 1 000 000，用于汇总出货体积。分隔符认 * x X × ，结尾的 CM 忽略。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

#: 一张装托单最多多少托、一次拆托最多多少托、一段箱号最多多少箱
MAX_PALLETS = 9999
MAX_SPLIT = 999
MAX_BOXES = 99999
#: 重量（kg）最多三位小数，上限 99 999.999
KG_MAX = Decimal("99999.999")
KG_Q = Decimal("0.001")

#: 箱号：字母前缀 + 数字（01、001、A14、C1）
_BOX = re.compile(r"^([A-Za-z]{0,8})(\d{1,7})$")
#: 一格里写的号段：起始-结束（结束可不带前缀：A14-32）
_RANGE = re.compile(r"^\s*([A-Za-z]{0,8}\d{1,7})\s*[-~～—–]\s*([A-Za-z]{0,8}\d{1,7})\s*$")
#: 托盘尺寸：长*宽*高，可带 cm
_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[*xX×]\s*(\d+(?:\.\d+)?)\s*[*xX×]\s*(\d+(?:\.\d+)?)\s*(?:cm|CM|Cm)?\s*$")


# ================================================================== 箱号


@dataclass(frozen=True)
class Box:
    """一个箱号：前缀、数字、数字部分的位数（显示时补零到这个位数）。"""

    prefix: str
    num: int
    width: int

    def text(self, num: int | None = None) -> str:
        n = self.num if num is None else num
        return f"{self.prefix}{n:0{self.width}d}"


def parse_box(text: str | None) -> Box | None:
    s = (text or "").strip()
    m = _BOX.match(s)
    if not m:
        return None
    return Box(m.group(1).upper(), int(m.group(2)), len(m.group(2)))


def split_range_text(text: str | None) -> tuple[str, str]:
    """一格里的号段拆成 (起始, 结束)：「01-20」→ ("01", "20")，「A14-32」→ ("A14", "A32")；
    不是号段的原样放在起始（结束为空）。"""
    s = (text or "").strip()
    m = _RANGE.match(s)
    if not m:
        return s, ""
    a, b = m.group(1), m.group(2)
    ba, bb = parse_box(a), parse_box(b)
    if ba and bb and ba.prefix and not bb.prefix:
        b = ba.prefix + b
    return a, b


def box_count(box_from: str | None, box_to: str | None) -> int | None:
    """箱数：起止都是箱号、前缀相同、结束不小于起始时 = 结束 - 起始 + 1；只有起始（单箱）为 1；算不出为 None。"""
    a = parse_box(box_from)
    if a is None:
        return None
    if not (box_to or "").strip():
        return 1
    b = parse_box(box_to)
    if b is None or b.prefix != a.prefix or b.num < a.num:
        return None
    return b.num - a.num + 1


def range_text(box_from: str | None, box_to: str | None) -> str:
    """号段文字：01-20；单箱或起止相同时只写一个号。"""
    a, b = (box_from or "").strip(), (box_to or "").strip()
    if not b or b == a:
        return a
    return f"{a}-{b}"


def shift_box(text: str, by: int) -> str | None:
    """箱号往后挪 by 个（复制托时顺延号段）：A14 挪 19 → A33；不是箱号时为 None。"""
    b = parse_box(text)
    if b is None or b.num + by < 0:
        return None
    return b.text(b.num + by)


def box_numbers(box_from: str | None, box_to: str | None) -> tuple[str, int, int] | None:
    """号段的 (前缀, 起始数字, 结束数字)，查重叠用；算不出为 None。"""
    n = box_count(box_from, box_to)
    a = parse_box(box_from)
    if n is None or a is None:
        return None
    return a.prefix, a.num, a.num + n - 1


# ================================================================== 拆托


@dataclass(frozen=True)
class Chunk:
    """拆出来的一托：本托起止箱号、箱数、数量（PCS，没填每箱数量和总数量时为 None）。"""

    box_from: str
    box_to: str
    boxes: int
    qty: int | None


class SplitError(ValueError):
    """拆托参数不对：code 是错误原因（页面按它提示），args 带数值。"""

    def __init__(self, code: str, **kw: int | str) -> None:
        super().__init__(code)
        self.code = code
        self.kw = kw


def split(
    box_from: str,
    box_to: str | None,
    boxes: int | None,
    per_pallet: int,
    qty_per_box: int | None = None,
    qty_total: int | None = None,
) -> list[Chunk]:
    """一段箱号按每托箱数依次装托，最后一托装余数。

    - 箱号段：起始必填、为箱号（01、A14）；结束与箱数二选一（都给时须一致）；
    - 每托箱数：1～MAX_BOXES；托数 = ceil(箱数 / 每托箱数)，不超过 MAX_SPLIT；
    - 数量：给了每箱数量时每托 = 本托箱数 × 每箱数量；给了总数量时最后一托 = 总数量 - 前面各托
      （只给总数量、没给每箱数量时只能拆成一托，否则不知道每托多少）。
    """
    start = parse_box(box_from)
    if start is None:
        raise SplitError("box_from")
    if box_to and box_to.strip():
        n = box_count(box_from, box_to)
        if n is None:
            raise SplitError("box_to")
        if boxes is not None and boxes != n:
            raise SplitError("boxes_mismatch", boxes=boxes, n=n)
    elif boxes is not None:
        n = boxes
    else:
        raise SplitError("boxes")
    if not 1 <= n <= MAX_BOXES:
        raise SplitError("boxes_range", max=MAX_BOXES)
    if not 1 <= per_pallet <= MAX_BOXES:
        raise SplitError("per_pallet", max=MAX_BOXES)
    count = -(-n // per_pallet)
    if count > MAX_SPLIT:
        raise SplitError("too_many", n=count, max=MAX_SPLIT)
    if qty_total is not None and qty_per_box is None and count > 1:
        raise SplitError("qty_per_box")
    out: list[Chunk] = []
    used = 0
    for i in range(count):
        k = min(per_pallet, n - i * per_pallet)
        a = start.num + i * per_pallet
        qty = k * qty_per_box if qty_per_box is not None else None
        if qty_total is not None and i == count - 1:
            qty = qty_total - used
            if qty <= 0:
                raise SplitError("qty_total", total=qty_total, used=used)
        if qty is not None:
            used += qty
        out.append(Chunk(start.text(a), start.text(a + k - 1) if k > 1 else "", k, qty))
    return out


# ================================================================== 重量、尺寸


def kg(raw: object) -> Decimal | None:
    """重量（kg）：空为 None；0～99 999.999，最多三位小数（多的四舍五入）；不是数字抛 ValueError。"""
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip().replace(",", "")
    if s == "":
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError(s) from None
    if not d.is_finite() or d < 0 or d > KG_MAX:
        raise ValueError(s)
    return d.quantize(KG_Q, ROUND_HALF_UP)


def kg_text(d: Decimal | None) -> str:
    """重量显示：去掉多余的 0（105.350 → 105.35，13.000 → 13）。"""
    if d is None:
        return ""
    s = format(d.quantize(KG_Q), "f").rstrip("0").rstrip(".")
    return s or "0"


def kg_num(d: Decimal | None) -> float | None:
    return None if d is None else float(d)


@dataclass(frozen=True)
class Weight:
    """一托的重量：boxes_kg 有毛重的明细合计（单箱毛重 × 箱数）；calc_kg 计算总重 = boxes_kg + 自重
    （有明细没填单箱毛重时算不全，complete 为 False，calc_kg 仍按已填的算）；final_kg 实称优先，否则计算。"""

    boxes_kg: Decimal
    calc_kg: Decimal
    complete: bool
    final_kg: Decimal | None
    diff_kg: Decimal | None


def weigh(lines: list[tuple[int | None, Decimal | None]], tare: Decimal | None, gross: Decimal | None) -> Weight:
    """lines：每条明细的 (箱数, 单箱毛重)。"""
    total = Decimal(0)
    complete = bool(lines)
    for boxes, each in lines:
        if boxes is None or each is None:
            complete = False
            continue
        total += each * boxes
    total = total.quantize(KG_Q)
    calc = (total + (tare or 0)).quantize(KG_Q)
    if tare is None:
        complete = False
    final = gross if gross is not None else (calc if complete else None)
    diff = (gross - calc).quantize(KG_Q) if gross is not None and complete else None
    return Weight(total, calc, complete, final, diff)


def parse_size(text: str | None) -> tuple[Decimal, Decimal, Decimal] | None:
    m = _SIZE.match(text or "")
    if not m:
        return None
    return Decimal(m.group(1)), Decimal(m.group(2)), Decimal(m.group(3))


def norm_size(text: str | None) -> str:
    """尺寸统一写成 97*97*135（认 x X ×、去掉 CM 与空格）；认不出的原样（去首尾空白）。"""
    p = parse_size(text)
    if p is None:
        return (text or "").strip()
    return "*".join(format(x.normalize(), "f") for x in p)


def volume_m3(text: str | None) -> Decimal | None:
    """体积 m³（三位小数）：长 × 宽 × 高（cm）/ 1 000 000；尺寸认不出为 None。"""
    p = parse_size(text)
    if p is None:
        return None
    return (p[0] * p[1] * p[2] / Decimal(1_000_000)).quantize(KG_Q, ROUND_HALF_UP)


# ================================================================== 托号显示

LABEL_PLAIN, LABEL_TOTAL = "plain", "total"
LABELS = (LABEL_PLAIN, LABEL_TOTAL)


def total_of(max_no: int, plan_total: int | None) -> int:
    """「序号 / 总托数」的总托数：填了计划总托数用计划，否则用当前最大托号。"""
    return plan_total if plan_total else max_no


def label(mode: str, no: int, total: int) -> str:
    """托号文字：plain 为 15；total 为 1/104。"""
    return f"{no}/{total}" if mode == LABEL_TOTAL else str(no)


# ================================================================== 重叠检查


def overlaps(items: list[tuple[int, str, str, str | None, str | None]]) -> list[dict]:
    """同一装托单里同一个（生产单号 + PI）的箱号段重叠（同一箱装进了两托），只提示不拦。
    items：(托号, 生产单号, PI, 起始箱号, 结束箱号)。返回 [{order_no, pi_no, box, pallets: [托号…]}]，
    box 为重叠开始的箱号。"""
    groups: dict[tuple[str, str, str], list[tuple[int, int, int, str]]] = {}
    for no, order_no, pi_no, a, b in items:
        nums = box_numbers(a, b)
        if nums is None:
            continue
        prefix, lo, hi = nums
        start = parse_box(a)
        width = start.width if start else 1
        groups.setdefault((order_no, pi_no, prefix), []).append((lo, hi, no, f"{prefix}{{:0{width}d}}"))
    out: list[dict] = []
    for (order_no, pi_no, _), segs in groups.items():
        segs.sort()
        for i in range(1, len(segs)):
            prev_hi = max(s[1] for s in segs[:i])
            lo, _, no, pat = segs[i]
            if lo <= prev_hi:
                hits = sorted({s[2] for s in segs[:i] if s[1] >= lo} | {no})
                out.append({"order_no": order_no, "pi_no": pi_no, "box": pat.format(lo), "pallets": hits})
    return out
