"""0832箱号登记的编号规则（2026-12-16 从 box0832 抽出，可配置）：只做计算和格式，不读写库。

默认值与需求 demo「0832 客户 · 多订单 PI 箱号管理」一致：
- 编号范围（SN_BOX0832_SCOPE）：pi = 每张 PI 各自编号、只在本 PI 内连续（demo 的推荐口径）；
  customer = 客户 0832 只有一套序列，跨 PI 顺延（demo 方案说明里的备选口径）。
- 起始箱号（SN_BOX0832_START_NO）：1。新批次起始箱号 = 范围内当前最大箱号 + 1（还没有批次时 = 起始箱号），
  结束箱号 = 起始 + 箱数 - 1。
- 单批箱数上限（SN_BOX0832_QTY_MAX）：9999；箱数须为 1～上限的整数。
- 箱号显示（SN_BOX0832_LABEL）：plain = 只显示数字，如 30；pi = 「PI 末四位 + 序号」，如 2534-0030
  （demo 方案说明：客户要全客户唯一码时打印拼上 PI 前缀）；序号位数 SN_BOX0832_LABEL_WIDTH，默认 4。
  只影响显示、导出、打印、复制和操作痕迹，库里存的起止箱号始终是整数。

改配置只影响之后生成的批次：已生成的号段不重排（显示格式除外，它按当前配置显示全部批次）。
配置写错（取值不在范围内）时启动报错，不按默认值悄悄生成。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.config import settings

SCOPE_PI, SCOPE_CUSTOMER = "pi", "customer"
LABEL_PLAIN, LABEL_PI = "plain", "pi"
SCOPES = (SCOPE_PI, SCOPE_CUSTOMER)
LABELS = (LABEL_PLAIN, LABEL_PI)
#: 配置项的取值范围（单批箱数上限、起始箱号、序号位数）
QTY_MAX_LIMIT = 99999
START_NO_LIMIT = 9_999_999
WIDTH_RANGE = (1, 8)


@dataclass(frozen=True)
class BoxRule:
    scope: str = SCOPE_PI
    start_no: int = 1
    qty_max: int = 9999
    label: str = LABEL_PLAIN
    width: int = 4

    # ------------------------------------------------------------ 计算

    def next_start(self, top: int) -> int:
        """下一批起始箱号：范围内当前最大箱号 + 1；还没有批次（或最大箱号小于起始箱号）时为起始箱号。"""
        return top + 1 if top >= self.start_no else self.start_no

    def range_for(self, top: int, qty: int) -> tuple[int, int]:
        """本批号段 (起始, 结束)：结束 = 起始 + 箱数 - 1。"""
        start = self.next_start(top)
        return start, start + qty - 1

    def qty_ok(self, raw: object) -> int | None:
        """箱数：1～qty_max 的整数（字符串或整数），否则 None。不收小数、负数、0、空。"""
        s = "" if raw is None or isinstance(raw, bool) else str(raw).strip()
        if not re.fullmatch(r"[0-9]{1,9}", s):
            return None
        n = int(s)
        return n if 1 <= n <= self.qty_max else None

    # ------------------------------------------------------------ 显示

    def label_of(self, pi_no: str, n: int) -> str:
        if self.label == LABEL_PI:
            return f"{pi_no.rsplit('-', 1)[-1]}-{n:0{self.width}d}"
        return str(n)

    def range_label(self, pi_no: str, start: int, end: int) -> str:
        """号段文字：plain 为 1-30；pi 为 2534-0001~2534-0030（PI 前缀本身带「-」，号段之间用「~」）。"""
        if self.label == LABEL_PI:
            return f"{self.label_of(pi_no, start)}~{self.label_of(pi_no, end)}"
        return f"{start}-{end}"

    def to_json(self) -> dict:
        return {
            "scope": self.scope,
            "start_no": self.start_no,
            "qty_max": self.qty_max,
            "label": self.label,
            "width": self.width,
        }


def _int(key: str, default: int, lo: int, hi: int, problems: list[str]) -> int:
    raw = settings.get(key, "")
    if raw == "":
        return default
    if not re.fullmatch(r"[0-9]{1,9}", raw) or not lo <= int(raw) <= hi:
        problems.append(f"{key}={raw}（应为 {lo}～{hi} 的整数）")
        return default
    return int(raw)


def _choice(key: str, default: str, allowed: tuple[str, ...], problems: list[str]) -> str:
    raw = settings.get(key, "").lower()
    if raw == "":
        return default
    if raw not in allowed:
        problems.append(f"{key}={raw}（应为 {' / '.join(allowed)}）")
        return default
    return raw


def load() -> tuple[BoxRule, list[str]]:
    """读配置：返回 (规则, 写错的配置项)；写错的项按默认值填，但调用方应拒绝使用（见 rule()）。"""
    problems: list[str] = []
    r = BoxRule(
        scope=_choice("SN_BOX0832_SCOPE", SCOPE_PI, SCOPES, problems),
        start_no=_int("SN_BOX0832_START_NO", 1, 1, START_NO_LIMIT, problems),
        qty_max=_int("SN_BOX0832_QTY_MAX", 9999, 1, QTY_MAX_LIMIT, problems),
        label=_choice("SN_BOX0832_LABEL", LABEL_PLAIN, LABELS, problems),
        width=_int("SN_BOX0832_LABEL_WIDTH", 4, *WIDTH_RANGE, problems),
    )
    return r, problems


def rule() -> BoxRule:
    """当前编号规则；配置写错时报错（启动检查 check() 已先拦下，这里是兜底）。"""
    r, problems = load()
    if problems:
        raise RuntimeError("0832箱号登记的编号规则配置有误：" + "；".join(problems))
    return r


def check() -> None:
    """启动检查：配置写错时拒绝启动，不按默认值悄悄生成号段。"""
    rule()
