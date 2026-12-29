"""SN 规则库与规则选取（F-08）。

以规则前缀为排号基准：同一前缀下各 PI 共用一套十进制流水（sn_prefix_counter 记前缀最大号，号上记 seq_prefix，
(seq_prefix, seq_dec) 唯一），排号、项次拦截见 generate。
- 一个 PI 一个规则前缀：选规则（select_for_lines / bind_pi）即登记在 PI 上（sn_pi_rule：前缀、规则库规则或自定义规则
  参数、起始号），本 PI 全部物料行、之后同步进来的单据都用它。本 PI 有号（生成过、没全删）时前缀锁定
  （RULE_PI_PREFIX_LOCKED），没号时可以改选；改选须对本 PI 全部单据的生产组织都有授权。
  前缀已腾空（这个前缀下没有任何号、没有别的 PI 用过或登记过，见 prefix_released）时，本 PI 同前缀可以改流水格式
  （规则的当前版本随之换成新格式），也可以改用与它一个是另一个开头的前缀。
- 一个前缀一条规则（sn_rule.prefix 唯一；带识别码的为前缀层文本）：规则是前缀的档案，各 PI 在这个前缀下用的版本
  都挂在这条规则上。规则库新建规则即新建前缀；生成过号的规则不能改前缀、进制、流水位数、字符表（须新建规则）。
- 规则版本首次用于生成时归属该 PI。别的 PI 选同一条规则时共用前缀，生成时为它另出同前缀、同格式的版本
  （share_version，derived_from 记由哪一版而来）。自定义规则的前缀已有规则时归到那条规则下：本 PI 的米数、单位、
  后缀与规则不同时为本 PI 另出版本（不改规则的当前版本）。页面显示的版本号只按后缀区分（display_no）。
- 同一前缀下进制、流水位数、字符表锁定（流水紧跟前缀、定长，前缀 + 流水才能唯一区分号）；米数（补 0、前后分隔符）、
  单位、后缀可各不相同。规则库保存时前缀不能与已有前缀相同。
- 两个不同的普通前缀一个是另一个的开头（如 SD 与 SDD）时流水不同也可能拼出相同的号：2026-12-15 起不拦截，选规则、
  规则库保存时只提示重号风险（overlap_risks），生成时逐号查重（generate：本批里与已有的号相同、本批内部相同的号列出，
  用户确认后跳过、往后补足，先生成的先用）。短前缀之后紧跟的第一个字符拼不出长前缀多出部分的第一个字符时编不出相同
  的号（_overlap_safe，如 20190916 + 十进制流水与 20190916-SOP-），号长对不上时也编不出，都不提示。
  2026-12-16 起普通前缀与识别码前缀层（及其号段）、识别码前缀层之间互为开头也按此处理（同名的普通规则与识别码
  规则挂在同一条规则下，见下面「识别码」）；号段的完整前缀与别的前缀完全相同时按同一前缀处理：格式相同共用一套流水，
  格式不同拦下（RULE_PREFIX_FORMAT_LOCKED）。双 SN 本 PI 第一与第二前缀之间仍按原规则拦下（RULE2_SAME_PREFIX；
  2026-12-29 起按号：与另一个 SN 现在有号的前缀比，本次一起生成的两个前缀生成时比，见 check_pair）。
  万一拼出的完整 SN 相同，仍由号池唯一约束与全公司 SN 登记拦下、整次生成回滚。

自定义规则（前缀、进制、位数、米数及其补 0 位数与前后分隔符、是否带单位、后缀、起始号）：只登记在 PI 上，
生成成功后才落库，PI 登记改记为规则：前缀已有规则时归到那条规则下（见 _attach），前缀是新的才新建规则
（编码为生成页填的规则编码，不填为 8 位时间哈希；名称与编码相同）；生成失败或取消不留规则。
起始号只管下一次生成（生成后清掉）。

流水上限自动突破按前缀统一设置（sn_prefix_counter.seq_grow，默认开启）：第一张 PI 选这个前缀时按这次的选择定下，
之后在规则库改（set_prefix_grow），已突破过规则位数后不能关闭。开启时流水用完规则位数后自动加位（最多 12 位），
每个位数各是一个版本（突破版本：derived_from 为原版本且前缀相同，归属本 PI，不改规则的当前版本）。

识别码（中间件，见 Inc）：SN = 前缀 + 识别码（+ 固定字符）+ 流水 + 米数 / 单位等 + 后缀。前缀防重只看前缀层
（inc_head，如 ABC）；前缀 + 自增值（如 ABC2）是一张 PI 独占的号段：版本的 prefix 存完整的 ABC2，排号、号池、删号、
自动突破、推送都按它走原逻辑，流水从 1 开始。同一前缀锁定第一次生成的 PI 的客户与自增位数；同一客户的 PI 依次取
已用最大值 + 1（选规则时只预显示，生成成功才占用；本 PI 已有的值删光号、改选后仍归它），超出范围须改前缀。
一个前缀一条规则：第一张 PI 生成时存入规则库（当前版本即它的配置），之后各 PI 的版本另出在这条规则下（不改当前版本）。
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from app.core import encoding as codec
from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.exceptions import BizError
from app.core.security import CurrentUser
from app.db.session import db, marks
from app.modules.order.services import line_void
from app.modules.org.services import factories
from app.platform import audit, locks

#: 分类：新建、修改只能是 PI；NONE 未分类 / CUSTOMER 客户只出现在早先的规则上
NONE = "NONE"
CUSTOMER = "CUSTOMER"
PI = "PI"
_CODE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
#: 自定义规则的流水位数默认（规则库的默认值由页面给出）
CUSTOM_SEQ_LEN = 4

#: 规则来源（生效顺序）
SRC_LINE = "LINE"
SRC_PI = "PI"
#: 选法
MODE_LIBRARY = "LIBRARY"
MODE_CUSTOM = "CUSTOM"
#: 本 PI 用哪一版：USE 已归属本 PI / CLAIM 尚无 PI（首次生成时归属本 PI）/ NEW 自定义（生成时落库：前缀已有规则时
#: 归到那条规则下，见 _attach，否则新建规则）/ SHARE 已归属别的 PI，共用前缀（生成时为本 PI 另出同前缀、同格式的版本，
#: 见 share_version）
PLAN_USE = "USE"
PLAN_CLAIM = "CLAIM"
PLAN_NEW = "NEW"
PLAN_SHARE = "SHARE"
#: 带识别码的规则库规则，本 PI 还没有自己的值：生成时在这条规则下为本 PI 另出「前缀 + 自增值」的版本（见 Inc）
PLAN_INC = "INC"

RULE_FIELDS = (
    "id",
    "rule_code",
    "rule_name",
    "prefix",
    "inc_customers",
    "category_scope",
    "category_value",
    "factory_code",
    "current_version",
    "created_by",
    "created_at",
    "updated_by",
    "updated_at",
)
VERSION_FIELDS = (
    "id",
    "rule_id",
    "version",
    "prefix",
    "suffix",
    "base",
    "seq_len",
    "charset",
    "with_length",
    "length_pad",
    "length_sep_before",
    "length_sep_after",
    "with_unit",
    "with_attach",
    "attach_head",
    "attach_tail",
    "used",
    "claimed_pi",
    "derived_from",
    "inc_head",
    "inc_tail",
    "inc_start",
    "inc_end",
    "inc_value",
    "inc_customer",
    "inc_released",
    "created_by",
    "created_at",
    "updated_at",
)

#: 识别码结束值上限（最多 3 位）
INC_MAX = 999


# ================================================================== 第一 SN / 第二 SN（双 SN）
#
# 双 SN 的 PI（dual 开关，sn_pi_dual）每件另有一个第二 SN：第二 SN 的规则与第一 SN 同一套规则库、同一套能力
# （自定义、规则库、起始号、上限自动突破、识别码、项次拦截），登记在 sn_pi_rule2，号在 sn_item_sub。
# 本模块的 PI 级函数（登记、前缀锁定、选规则、生成落库）按当前上下文 slot() 作用于第一或第二 SN：
# 默认第一 SN；`with rules.second():` 内为第二 SN。规则库、版本、前缀计数（sn_rule / sn_rule_version /
# sn_prefix_counter）两者共用。前缀用途按号（2026-12-28，check_role）：前缀下现在有第一 SN 的号时不能用作第二 SN，
# 有第二 SN 的号时不能用作第一 SN，都没有号时两边都能选（选了还没生成的不算，谁先生成谁先用）；sn_prefix_role
# 记最近一次生成的用途，只用于显示与默认值。本 PI 第一、第二 SN 的前缀不能相同或互为开头（check_pair，按号）；
# 两种 SN 万一编出相同的号，由逐号查重与全公司 SN 登记拦下。

SLOT1 = 1
SLOT2 = 2
_SLOT: contextvars.ContextVar[int] = contextvars.ContextVar("sn_rule_slot", default=SLOT1)
#: 登记表的公共列（PI 默认规则 sn_pi_rule(2) 与单据规则 sn_bill_rule(2) 相同的列）
REG_COLS = "pi_no, prefix, rule_id, custom_json, seq_start, bound_by, bound_at"
#: 全部登记（第一、第二 SN 的 PI 默认规则与单据规则合在一起）：按前缀、规则看全部登记时用
REG_ALL = (
    f"(SELECT {REG_COLS} FROM sn_pi_rule UNION ALL SELECT {REG_COLS} FROM sn_pi_rule2 "
    f"UNION ALL SELECT {REG_COLS} FROM sn_bill_rule UNION ALL SELECT {REG_COLS} FROM sn_bill_rule2)"
)


def slot() -> int:
    return _SLOT.get()


@contextmanager
def use_slot(s: int) -> Iterator[None]:
    tok = _SLOT.set(SLOT2 if s == SLOT2 else SLOT1)
    try:
        yield
    finally:
        _SLOT.reset(tok)


def second():
    """第二 SN 上下文。"""
    return use_slot(SLOT2)


def reg_table(s: int | None = None) -> str:
    """PI 默认规则表：第一 SN sn_pi_rule / 第二 SN sn_pi_rule2。"""
    return "sn_pi_rule2" if (s or slot()) == SLOT2 else "sn_pi_rule"


def bill_table(s: int | None = None) -> str:
    """单据规则表：第一 SN sn_bill_rule / 第二 SN sn_bill_rule2。"""
    return "sn_bill_rule2" if (s or slot()) == SLOT2 else "sn_bill_rule"


def reg_any(s: int | None = None) -> str:
    """当前用途（第一 / 第二 SN）的全部登记：PI 默认规则 + 单据规则（列为 REG_COLS）。"""
    return f"(SELECT {REG_COLS} FROM {reg_table(s)} UNION ALL SELECT {REG_COLS} FROM {bill_table(s)})"


def slot_text(s: int | None = None) -> str:
    """留痕里区分第二 SN 的前缀（第一 SN 不加，与原来相同）。"""
    return "第二SN " if (s or slot()) == SLOT2 else ""


def second_prefixes() -> set[str]:
    """最近一次按第二 SN 生成的前缀（前缀用途登记 sn_prefix_role；规则前缀，带识别码的为前缀层文本）。
    2026-12-28 起只用于显示与默认值（规则库「第一 SN / 第二 SN」、选项排序、新 PI 带出的识别码前缀），不再拦截。"""
    return set(db.column("SELECT prefix FROM sn_prefix_role WHERE role = %s", SLOT2))


def second_prefixes_of(sns) -> set[str]:
    """第二 SN 用的完整前缀（前缀计数里登记的，带识别码的为号段前缀）中，是 sns 里某个号开头的（SN 导入与第二 SN
    的生成按这些前缀排队）。第二 SN 用的：最近一次按第二 SN 生成的，以及现在登记为第二 SN 规则的（含还没生成的）。"""
    heads = second_prefixes() | set(db.column(f"SELECT DISTINCT prefix FROM {reg_any(SLOT2)} b"))
    if not heads:
        return set()
    full = [p for p in db.column("SELECT prefix FROM sn_prefix_counter") if any(p.startswith(h) for h in heads)]
    xs = list(sns)
    return {p for p in full if any(x.startswith(p) for x in xs)}


def _role_heads(key: str) -> list[str]:
    """规则前缀 key 下的各完整前缀：key 本身、规则前缀为 key 的规则各版本的前缀、前缀层为 key 的识别码号段。"""
    return sorted(
        {key}
        | set(
            db.column(
                "SELECT DISTINCT v.prefix FROM sn_rule r JOIN sn_rule_version v ON v.rule_id = r.id "
                "WHERE r.prefix = %s UNION SELECT DISTINCT prefix FROM sn_rule_version WHERE inc_head = %s",
                key,
                key,
            )
        )
    )


def _live_pis_now(key: str, s: int, limit: int) -> list[str]:
    out: list[str] = []
    for p in _role_heads(key):
        for order in ("", " DESC"):
            if s == SLOT2:
                pi = db.scalar(
                    "SELECT i.pi_no FROM sn_item_sub x JOIN sn_item i ON i.id = x.item_id "
                    f"WHERE x.seq_prefix = %s ORDER BY x.seq_dec{order} LIMIT 1",
                    p,
                )
            else:
                pi = db.scalar(f"SELECT pi_no FROM sn_item WHERE seq_prefix = %s ORDER BY seq_dec{order} LIMIT 1", p)
            if pi is None:
                break
            if pi not in out:
                out.append(pi)
            if len(out) >= limit:
                return out
    return out


def live_pis(key: str | None, s: int, limit: int = 3) -> list[str]:
    """规则前缀 key（带识别码的为前缀层文本）下现在有号的 PI（号现在挂的 PI，最多 limit 张）：s 为 SLOT1 看号池的
    第一 SN，SLOT2 看第二 SN；不论状态，号转到别的 PI 也算。没有号时为空，即前缀现在没有被这一用途使用。
    只取各完整前缀上流水最小、最大的号所在的 PI（走前缀流水索引，不扫前缀下的全部号）。在事务里时另开短事务读
    最新已提交的号（本事务的一致性快照可能早于另一用途先生成的那一笔的提交）。"""
    if not key:
        return []
    if db.in_tx():
        with db.new_tx():
            return _live_pis_now(key, s, limit)
    return _live_pis_now(key, s, limit)


def _live_prefixes(s: int) -> set[str]:
    """现在有号的完整前缀（前缀计数里登记的）：s 为 SLOT1 看号池的第一 SN，SLOT2 看第二 SN。"""
    t = "sn_item_sub" if s == SLOT2 else "sn_item"
    return set(
        db.column(
            f"SELECT c.prefix FROM sn_prefix_counter c WHERE EXISTS (SELECT 1 FROM {t} x WHERE x.seq_prefix = c.prefix)"
        )
    )


def check_role(key: str | None) -> None:
    """当前上下文（第一 / 第二 SN）能否用这个前缀（2026-12-28 起只看现在有没有号）：前缀下有第二 SN 的号不能用作
    第一 SN（RULE_PREFIX_ROLE_SECOND），有第一 SN 的号不能用作第二 SN（RULE_PREFIX_ROLE_FIRST），报错带有号的 PI。
    选了还没生成的、选过又改掉的、生成过但号已删光的都不算：两边都能选，谁先生成谁先用。"""
    if not key:
        return
    other = SLOT1 if slot() == SLOT2 else SLOT2
    pis = live_pis(key, other)
    if pis:
        code = ErrorCode.RULE_PREFIX_ROLE_FIRST if other == SLOT1 else ErrorCode.RULE_PREFIX_ROLE_SECOND
        raise biz(code, prefix=key, pis="、".join(pis))


def role_taken(res: Resolved | None, s: int, memo: dict | None = None) -> bool:
    """生成条件（生成页物料行、预演）：用途 s（第一 / 第二 SN）的规则 res 的前缀正被另一用途使用（同 check_role），
    须重新选规则。memo：同一次判断里共用。"""
    if res is None or not res.ready:
        return False
    key = role_key(res)
    if not key:
        return False
    other = SLOT1 if s == SLOT2 else SLOT2
    k = ("role", key, other)
    if memo is not None and k in memo:
        return bool(memo[k])
    hit = bool(live_pis(key, other, 1))
    if memo is not None:
        memo[k] = hit
    return hit


def is_dual(pi: str | None) -> bool:
    """PI 开启了双 SN（sn_pi_dual）。"""
    return bool(pi) and db.exists("SELECT EXISTS(SELECT 1 FROM sn_pi_dual WHERE pi_no = %s)", pi)


def dual_pis(pis) -> set[str]:
    xs = sorted({p for p in pis if p})
    if not xs:
        return set()
    return set(db.column(f"SELECT pi_no FROM sn_pi_dual WHERE pi_no IN ({marks(len(xs))})", *xs))


def role_key(res: Resolved) -> str:
    """规则的前缀（前缀用途按它登记）：规则库规则为规则前缀，自定义规则带识别码时为前缀层文本，否则为前缀。"""
    if res.rule is not None:
        return res.rule["prefix"]
    if res.inc is not None:
        return res.inc.head
    return res.version["prefix"] if res.version is not None else ""


def check_slot_use(pi: str, res: Resolved) -> None:
    """选规则 / 生成落库时：第二 SN 须 PI 已开启双 SN；本 PI 第一、第二 SN 的前缀不相同、不互为开头（按号，
    RULE2_SAME_PREFIX：与本 PI 另一个 SN 现在有号的前缀比，见 check_pair）；前缀没有正被另一用途使用
    （按号，check_role）。"""
    if slot() == SLOT2 and not is_dual(pi):
        raise biz(ErrorCode.DUAL_NOT_ENABLED, pi=pi)
    key = role_key(res)
    if res.version is not None:
        check_pair(pi, key, res.version["prefix"])
    check_role(key)


def mark_role(cu: CurrentUser, key: str) -> None:
    """生成落库时记下前缀最近一次生成的用途（2026-12-28 起；选规则时不再登记）：按第二 SN 生成登记为第二 SN，
    按第一 SN 生成去掉登记。只用于显示与默认值，不拦截（见 check_role）。"""
    if not key:
        return
    if slot() == SLOT2:
        db.exec(
            "INSERT IGNORE INTO sn_prefix_role(prefix, role, created_by, created_at) VALUES (%s,%s,%s,%s)",
            key,
            SLOT2,
            cu.emp_no,
            util.now(),
        )
    elif db.exists("SELECT EXISTS(SELECT 1 FROM sn_prefix_role WHERE prefix = %s)", key):
        # 先不加锁地看有没有：删不存在的行会在主键上加间隙锁，挡住别的前缀生成时登记第二 SN 用途
        db.exec("DELETE FROM sn_prefix_role WHERE prefix = %s", key)


def _overlap(a: str, b: str) -> bool:
    return bool(a) and bool(b) and (a.startswith(b) or b.startswith(a))


def bills_live_prefixes(bills) -> set[str]:
    """单据自己生成、还没删的号（含已转出的；转入的、导入的不算）上的全部前缀（当前用途：第一 SN 为号池，
    第二 SN 上下文为第二 SN）。"""
    xs = sorted({b for b in bills if b})
    if not xs:
        return set()
    if slot() == SLOT2:
        sql = (
            "SELECT DISTINCT s.seq_prefix FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id "
            f"WHERE i.gen_bill_no IN ({marks(len(xs))}) AND i.origin = 'GEN'"
        )
    else:
        sql = f"SELECT DISTINCT seq_prefix FROM sn_item WHERE gen_bill_no IN ({marks(len(xs))}) AND origin = 'GEN'"
    return {p for p in db.column(sql, *xs) if p}


def pair_heads(pi: str, s: int) -> list[tuple[str, str]]:
    """双 SN 的 PI 里 SN s（第一 / 第二）现在有号的前缀（2026-12-29 起按号，不看登记）：[(号上的前缀, 比较用的前缀)]。
    号为本 PI 的单据（pi_bills）自己生成、还没删的（含已转出的）；比较用的前缀为号上的前缀与它所属规则的规则前缀
    （带识别码的为前缀层文本）。选了还没生成的不算；单 SN 的 PI 为空。"""
    if not is_dual(pi):
        return []
    with use_slot(s):
        live = sorted(bills_live_prefixes(pi_bills(pi)))
    if not live:
        return []
    out = [(p, p) for p in live]
    for r in db.all(
        "SELECT DISTINCT v.prefix vp, r.prefix rp FROM sn_rule_version v JOIN sn_rule r ON r.id = v.rule_id "
        f"WHERE v.prefix IN ({marks(len(live))}) ORDER BY v.prefix, r.prefix",
        *live,
    ):
        if r["rp"] and r["rp"] != r["vp"]:
            out.append((r["vp"], r["rp"]))
    return out


def _pair_heads(pi: str) -> list[tuple[str, str]]:
    """本 PI 另一个 SN（当前上下文之外的那个）现在有号的前缀（见 pair_heads）。"""
    return pair_heads(pi, SLOT1 if slot() == SLOT2 else SLOT2)


def check_pair(pi: str, key: str, prefix: str, heads: list[tuple[str, str]] | None = None) -> None:
    """双 SN 的 PI：本 PI 第一、第二 SN 的前缀（规则前缀 key、完整前缀 prefix）不能相同或一个是另一个的开头
    （RULE2_SAME_PREFIX）。2026-12-29 起按号：只与本 PI 另一个 SN 现在有号的前缀比（pair_heads），选了还没生成的
    不算；本次一起生成的第一、第二前缀在生成时另比（generate._check_pair）。
    heads：另一个 SN 的 pair_heads（已取出时）。"""
    other = SLOT1 if slot() == SLOT2 else SLOT2
    for live, h in _pair_heads(pi) if heads is None else heads:
        if _overlap(h, key) or _overlap(h, prefix):
            if other == SLOT1:
                raise biz(ErrorCode.RULE2_SAME_PREFIX, prefix=key, first=live)
            raise biz(ErrorCode.RULE2_SAME_PREFIX, prefix=live, first=key)


@dataclass(frozen=True)
class Inc:
    """识别码（中间件）：head 为前缀层文本（防重前缀），tail 为识别码之后、流水之前的固定字符；
    范围 start~end，位数为 end 的位数，不足左补 0（0~99 为 00~99）。"""

    head: str
    tail: str
    start: int
    end: int

    @property
    def width(self) -> int:
        return len(str(self.end))

    def text(self, value: int) -> str:
        return str(value).zfill(self.width)

    def prefix(self, value: int) -> str:
        """本 PI 号段的完整前缀（版本 prefix、排号、号池都按它）。"""
        return self.head + self.text(value) + self.tail

    def fields(self) -> dict:
        return {"inc_start": self.start, "inc_end": self.end, "inc_tail": self.tail}


def inc_of(v: dict | None) -> Inc | None:
    """版本行的识别码；不带为 None。"""
    if v is None or v.get("inc_head") is None:
        return None
    return Inc(v["inc_head"], v.get("inc_tail") or "", int(v["inc_start"]), int(v["inc_end"]))


def _inc_of_custom(c: dict, head: str) -> Inc | None:
    """自定义规则参数里的识别码（inc_end 不为空即带）：只能是数字，0 <= 起始值 <= 结束值 <= 999。"""
    if c.get("inc_end") is None:
        return None
    try:
        start = 0 if c.get("inc_start") is None else int(c["inc_start"])
        end = int(c["inc_end"])
    except (TypeError, ValueError):
        raise biz(ErrorCode.RULE_INC_RANGE_INVALID) from None
    if not 0 <= start <= end <= INC_MAX:
        raise biz(ErrorCode.RULE_INC_RANGE_INVALID)
    return Inc(head, util.trim(c.get("inc_tail")), start, end)


def rule_json(r: dict | None) -> dict | None:
    return util.jrow(r, RULE_FIELDS)


def version_json(v: dict | None, vs: list[dict] | None = None) -> dict | None:
    """vs：该规则的全部版本，给出时另带 display_version（页面显示的版本号，见 display_no）。"""
    if v is None:
        return None
    out = util.jrow(v, VERSION_FIELDS, ("used", "with_length", "with_unit"))
    out["format"] = format_text(spec_of(v))
    if vs is not None:
        out["display_version"] = display_no(v, vs)
    return out


def display_no(v: dict, vs: list[dict]) -> int:
    """页面显示的版本号：一条规则下只按后缀区分（进制、流水位数、字符表同一前缀锁定；米数、单位格式与各 PI 另出的
    版本、上限自动突破的版本不另计），按后缀第一次出现的先后编号。v 可以是还没落库的（id 为空）：后缀没出现过时
    为下一个号。"""
    seen: dict[str, int] = {}
    for x in sorted((x for x in vs if x.get("id") is not None), key=lambda x: x["id"]):
        seen.setdefault(x["suffix"] or "", len(seen) + 1)
    return seen.get(v["suffix"] or "", len(seen) + 1)


def version_no(res: Resolved, memo: dict[int, list[dict]] | None = None) -> int | None:
    """本 PI 用的版本在页面上显示的版本号（规则库规则；自定义规则为 None）。
    memo：规则 id → 全部版本，一次请求里逐物料行取时由调用方给出，同一规则只查一次库（不跨请求保留）。"""
    if res.rule is None or res.version is None:
        return None
    rule_id = res.rule["id"]
    if memo is None:
        return display_no(res.version, _versions_of(rule_id))
    if rule_id not in memo:
        memo[rule_id] = _versions_of(rule_id)
    return display_no(res.version, memo[rule_id])


def spec_of(v: dict) -> codec.Spec:
    return codec.Spec(
        v["prefix"],
        v["suffix"],
        v["base"],
        v["seq_len"],
        v["charset"],
        bool(v["with_length"]),
        int(v.get("length_pad") or 0),
        v.get("length_sep_before") or "",
        v.get("length_sep_after") or "",
        bool(v.get("with_unit")),
        bool(v.get("with_attach")),
        v.get("attach_tail") or "",
        v.get("attach_head") or "",
    )


def format_text(s: codec.Spec, inc: Inc | None = None) -> str:
    """格式说明：HX + 6 位 10 进制流水 + - + 米数（补足 5 位）+ M + 单位 + A。
    带识别码（inc）时前缀写成 HX + 识别码（0~9）（+ 固定字符）。"""
    head = [s.prefix] if inc is None else [inc.head, f"识别码（{inc.text(inc.start)}~{inc.text(inc.end)}）"]
    if inc is not None and inc.tail:
        head.append(inc.tail)
    if s.with_attach:
        # 附件项次：前缀（及识别码）之后、流水之前，取物料行的附件项次（原样），前后各有连接符（可为空）
        head += [x for x in (s.attach_head, "附件项次", s.attach_tail) if x]
    parts = [*head, f"{s.seq_len} 位 {s.base} 进制流水"]
    if s.with_length:
        if s.sep_before:
            parts.append(s.sep_before)
        parts.append(f"米数（补足 {s.length_pad} 位）" if s.length_pad else "米数")
        if s.sep_after:
            parts.append(s.sep_after)
    if s.with_unit:
        parts.append("单位")
    if s.suffix:
        parts.append(s.suffix)
    return " + ".join(parts)


@dataclass(frozen=True)
class SpecIn:
    prefix: str | None
    suffix: str | None
    base: int | None
    seq_len: int | None
    charset: str | None
    with_length: bool | None = True
    length_pad: int | None = 0
    sep_before: str | None = ""
    sep_after: str | None = ""
    with_unit: bool | None = False
    #: 带附件项次（前缀与流水之间，原样写入物料行的附件项次）、附件项次之后流水之前的连接符
    with_attach: bool | None = False
    attach_tail: str | None = ""
    attach_head: str | None = ""


def normalize(s: SpecIn) -> codec.Spec:
    """规范化并校验编码参数；字符表留空用该进制默认字符表。前缀、后缀、分隔符不限制字符，只去首尾空格。"""
    if s.base is None or s.base not in codec.DEFAULT_CHARSETS:
        raise biz(ErrorCode.RULE_BASE_INVALID)
    if s.seq_len is None:
        raise biz(ErrorCode.RULE_SEQ_LEN_INVALID)
    cs = util.trim(s.charset) or codec.DEFAULT_CHARSETS[s.base]
    with_length = True if s.with_length is None else s.with_length
    spec = codec.Spec(
        util.trim(s.prefix),
        util.trim(s.suffix),
        s.base,
        s.seq_len,
        cs,
        with_length,
        # 不带米数时补 0 位数、分隔符都不起作用，统一存空，免得同一格式存成两样
        (s.length_pad or 0) if with_length else 0,
        util.trim(s.sep_before) if with_length else "",
        util.trim(s.sep_after) if with_length else "",
        bool(s.with_unit),
        bool(s.with_attach),
        util.trim(s.attach_tail),
        util.trim(s.attach_head),
    )
    err = codec.validate(spec)
    if err is not None:
        raise biz(err)
    return spec


def prefix_taken(prefix: str, memo: dict[str, bool] | None = None) -> bool:
    """前缀是否已被某条规则的某个版本占用；memo：同一次判断里同一前缀只查一次。"""
    if memo is not None and prefix in memo:
        return memo[prefix]
    hit = db.exists("SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE prefix = %s)", prefix)
    if memo is not None:
        memo[prefix] = hit
    return hit


def same_seq_format(a: codec.Spec, b: codec.Spec) -> bool:
    """流水部分相同：进制、流水位数、字符表，及流水之前的附件项次位数与固定字符（同一前缀下锁定：前缀之后到流水的
    长度固定，同前缀下各版本的号才由流水唯一确定，不会因附件项次段长短不同拼出相同的号）。"""
    return (a.base, a.seq_len, a.charset, a.with_attach, a.attach_head, a.attach_tail) == (
        b.base,
        b.seq_len,
        b.charset,
        b.with_attach,
        b.attach_head,
        b.attach_tail,
    )


def serial_key(s: codec.Spec) -> tuple[int, int, str]:
    """流水格式：进制、流水位数、字符表（2026-12-16 起同一前缀下可以不同，见文首「流水格式」）。"""
    return (s.base, s.seq_len, s.charset)


def same_attach(a: codec.Spec, b: codec.Spec) -> bool:
    """附件项次段相同：带不带附件项次、前后连接符。"""
    return attach_key(a) == attach_key(b)


def attach_key(s: codec.Spec) -> tuple[bool, str, str]:
    """附件项次段：带不带附件项次、前连接符、后连接符（2026-12-16 变更（六）起同一前缀下可以不同，按单据锁定）。"""
    return (bool(s.with_attach), s.attach_head, s.attach_tail)


def lock_key(s: codec.Spec) -> tuple:
    """单据有号后锁定的部分：流水格式（进制、流水位数、字符表）+ 附件项次段（见 check_bills_locked）。"""
    return serial_key(s) + attach_key(s)


def version_serial(v: dict) -> tuple[int, int, str]:
    """版本的流水格式（上限自动突破另出的版本按原版本的位数）。"""
    return serial_key(spec_of(base_of(v)))


def version_lock(v: dict) -> tuple:
    """版本按单据锁定的部分（lock_key；上限自动突破另出的版本按原版本的位数）。"""
    return lock_key(spec_of(base_of(v)))


def lock_text(key: tuple, other: tuple | None = None) -> str:
    """按单据锁定的部分的说明（提示用）：流水格式；附件项次段与 other 不同（或 other 不给、带附件项次）时带上它。"""
    out = serial_text(tuple(key[:3]))
    att = tuple(key[3:6])
    if att and (other is None and att[0] or other is not None and att != tuple(other[3:6])):
        w, head, tail = att
        out += "，" + (f"前连接符「{head}」+ 附件项次 + 后连接符「{tail}」" if w else "不带附件项次")
    return out


def serial_text(key: tuple[int, int, str]) -> str:
    """流水格式的说明文字（提示用）：十进制 4 位，自定义字符表时带上字符表。"""
    base, n, cs = key
    out = f"{base}进制{n}位"
    return out if cs == codec.DEFAULT_CHARSETS.get(base) else f"{out}（字符表 {cs}）"


#: 登记行（规则库规则）记住的流水格式（2026-12-16，见 reg_pin）：custom_json 里的键
PIN_KEY = "fmt"


def pin_json(spec: codec.Spec | tuple | None) -> str | None:
    """规则库规则登记时记下的格式（存在登记行的 custom_json 里，rule_id 不为空时才有这个含义）：lock_key，即流水格式
    + 附件项次段（2026-12-16 变更（六）起同一前缀下附件项次段也可以不同）。"""
    if spec is None:
        return None
    key = spec if isinstance(spec, tuple) else lock_key(spec)
    return json.dumps({PIN_KEY: list(key)}, ensure_ascii=False, sort_keys=True)


def reg_pin(row: dict | None) -> tuple | None:
    """登记行记住的流水格式：同一前缀下各单据可以用不同的流水格式（2026-12-16），登记为规则库规则后
    （rule_id 不为空）须记住是哪一种，否则本 PI 在这条规则下有几种格式的版本时会按最近用的那一版解析，单据串了格式。
    早先的登记没有记（那时同一前缀只有一种格式）时为 None，按原来的解析；变更（六）之前记的只有流水格式三项
    （进制、位数、字符表），按这三项比较（见 _resolve_in）。"""
    if row is None or row.get("rule_id") is None or not row.get("custom_json"):
        return None
    try:
        v = json.loads(row["custom_json"]).get(PIN_KEY)
    except (ValueError, AttributeError):
        return None
    if not v or len(v) < 3:
        return None
    key = (int(v[0]), int(v[1]), str(v[2]))
    return key + (bool(v[3]), str(v[4]), str(v[5])) if len(v) >= 6 else key


def check_prefix(
    prefix: str,
    exclude_version: int | None = None,
    spec: codec.Spec | None = None,
    pi: str | None = None,
    gen: bool = False,
) -> None:
    """前缀能否给一个（归属 pi 的；pi = None 为尚未归属）版本用；区分大小写。
    - 已有同前缀的版本（不含 exclude_version）：规则库保存（pi 为空）时 RULE_PREFIX_CONFLICT（一个前缀一条规则）。
      别的 PI 已用的前缀可共用：同一前缀下各 PI 共用一套流水（sn_prefix_counter、号上的 seq_prefix 唯一）；流水格式、
      附件项次段可以不同（2026-12-16 变更（五）、（六），只提示重号风险、生成时逐号查重、单据有号时按单据锁定）。
    - 规则库保存（pi 为空）时前缀已是别的规则的前缀（含带识别码的规则的前缀层）：RULE_PREFIX_CONFLICT。
    - 与别的普通前缀（2026-12-15）、识别码前缀层及其号段（2026-12-16）互为开头不拦：只提示重号风险，见
      overlap_risks；生成时逐号查重，见 generate。
    在事务内调用：先拿这个前缀的前缀锁（锁到事务结束），并发占用同一前缀时后到的等前一个提交。
    规则库保存等短事务另对同前缀的版本加锁（FOR UPDATE，没有时锁住索引间隙）。
    gen（生成事务内）：不加 FOR UPDATE，按本事务所见与最新已提交的数据各判断一次。生成事务长（写几千到几十万个号），
    对还不存在的前缀 FOR UPDATE 锁住的索引间隙要到写完号才放；几张 PI 同时首次生成、各自新建前缀时，
    新前缀落在同一个间隙里，各自持有间隙锁又都要往里插入，成为死锁（报告第一轮 8 户 6 户失败即此）。"""
    locks.hold_prefix(prefix)
    if not gen:
        _prefix_rules(prefix, spec, pi, exclude_version, lock=True)
    else:
        # 本事务里自己写过的（未提交）
        _prefix_rules(prefix, spec, pi, exclude_version, lock=False)
    # 最新已提交的：在前缀入场队列里、独立短事务读（本事务的一致性快照可能早于别的生成提交；同前缀的提交已由前缀锁
    # 排在前面，互为开头的前缀由入场队列排在前面，见 _enter）。判断规则与上面相同
    _enter(CLAIM_PLAIN, prefix, pi, lambda: _prefix_rules(prefix, spec, pi, exclude_version, lock=False), gen)


# ------------------------------------------------------------------ 前缀入场（见 locks 的「前缀入场」）

#: 在途登记的种类：P 普通前缀 / I 识别码前缀层（inc_head）
CLAIM_PLAIN = "P"
CLAIM_INC = "I"


def _claim_lock_key(kind: str, prefix: str) -> str:
    """在途登记占着的前缀锁键：普通前缀为前缀本身，识别码为识别码前缀锁（见 _inc_lock_key）。"""
    return prefix if kind == CLAIM_PLAIN else _inc_lock_key(prefix)


def _claims_conflict(kind: str, prefix: str, other_kind: str, other: str) -> bool:
    """两个前缀同时在途时要不要排队（后到的等先到的结束，之后按最新已提交的数据判断、逐号查重，先生成的先用）：
    不同的前缀一个是另一个的开头时排队；完全相同时，普通前缀之间是共用（由前缀锁排队）、识别码前缀层之间各取各的值
    （不排队），普通前缀与识别码前缀层相同时排队（2026-12-16 起两者可以共存，见 _inc_guard）。"""
    if not _overlap(prefix, other):
        return False
    return prefix != other or kind != other_kind


def _blocking_claim(kind: str, prefix: str, pi: str | None, mine: set[str]) -> dict | None:
    """别的 PI 正在生成（在途登记、前缀锁仍被持有）、与 prefix 冲突的前缀；没有为 None。
    已失效的在途登记（前缀锁已无人持有：事务已结束或进程已退出）顺手删掉。在独立短事务里调用（读最新已提交的）。
    mine：调用方事务已持有的前缀锁键（独立短事务里看不到调用方事务的状态，须事先取好）。"""
    heads = _heads(prefix) + [prefix]
    rows = db.all(
        "SELECT prefix, kind, pi_no FROM sn_prefix_claim WHERE pi_no <> %s AND "
        f"(prefix LIKE %s OR prefix IN ({marks(len(heads))}))",
        pi or "",
        util.like_prefix(prefix),
        *heads,
    )
    for r in rows:
        if not _claims_conflict(kind, prefix, r["kind"], r["prefix"]):
            continue
        key = _claim_lock_key(r["kind"], r["prefix"])
        if key in mine:
            # 本事务自己持有这把前缀锁（同一事务里的另一个前缀，由双 SN 前缀配对等规则另行判断）
            continue
        if locks.prefix_key_used(key):
            return r
        db.exec(
            "DELETE FROM sn_prefix_claim WHERE prefix = %s AND kind = %s AND pi_no = %s",
            r["prefix"],
            r["kind"],
            r["pi_no"],
        )
    return None


def _enter(kind: str, prefix: str, pi: str | None, verify, gen: bool) -> None:
    """前缀入场：在入场锁内、按最新已提交的数据再判断一次（verify，规则不变）。与自己冲突的前缀正在别的 PI 的生成里
    （在途）时，先放开入场锁等它结束（提交或回滚）再重新判断——结果与对方先结束、再判断时相同。
    - gen（生成事务）：判断通过后把本前缀登记为在途（独立短事务提交），本事务结束时删掉；入场锁随即放开。
    - 短事务（选规则、规则库保存）：入场锁持有到事务结束（其间别的前缀进不了场，本事务写的版本提交后才放开）。
    不在事务里时只判断（与原来相同：不加锁、不写）。等待合计最多 PREFIX_WAIT_SECONDS 秒，等不到报稍后重试。"""
    if db.tx_local() is None:
        return
    deadline = time.monotonic() + locks.PREFIX_WAIT_SECONDS
    mine = locks.held_prefix_keys()
    while True:
        held = None
        if not locks.entry_held():
            held = locks.entry_lock(max(0.0, deadline - time.monotonic()))
            if held is None:
                raise biz(ErrorCode.CONFLICT_RETRY)
        try:
            with db.new_tx():
                blocking = _blocking_claim(kind, prefix, pi, mine)
            if blocking is None:
                with db.new_tx():
                    verify()
                if gen:
                    with db.new_tx():
                        db.exec(
                            "INSERT INTO sn_prefix_claim(prefix, kind, pi_no, created_at) VALUES (%s,%s,%s,%s) "
                            "ON DUPLICATE KEY UPDATE pi_no = VALUES(pi_no), created_at = VALUES(created_at)",
                            prefix,
                            kind,
                            pi or "",
                            util.now(),
                        )
                    db.after_tx(lambda: _release_claim(kind, prefix, pi or ""))
                elif held is not None:
                    # 短事务：入场锁持有到事务结束
                    local = db.tx_local()
                    if local is not None:
                        local["entry_lock"] = True
                    db.after_tx(held.release)
                    held = None
                return
        finally:
            if held is not None:
                held.release()
        left = deadline - time.monotonic()
        if left <= 0 or not locks.wait_prefix_key(_claim_lock_key(blocking["kind"], blocking["prefix"]), left):
            raise biz(ErrorCode.CONFLICT_RETRY)


def _release_claim(kind: str, prefix: str, pi: str) -> None:
    """生成事务结束（提交或回滚）后删掉本事务的在途登记（只删自己的）。"""
    with db.new_tx():
        db.exec("DELETE FROM sn_prefix_claim WHERE prefix = %s AND kind = %s AND pi_no = %s", prefix, kind, pi)


def _prefix_rules(
    prefix: str, spec: codec.Spec | None, pi: str | None, exclude_version: int | None, lock: bool
) -> None:
    # 与识别码前缀层（ABC）及其号段（ABC0、ABC1…）一个是另一个的开头不再拦（2026-12-16）：只提示重号风险
    # （overlap_risks），生成时逐号查重。与号段完整前缀完全相同的在下面按同前缀处理（格式相同共用一套流水）
    if pi is None:
        # 规则库保存：前缀已是一条规则的前缀（含带识别码的规则，前缀为前缀层文本）即已被用（一个前缀一条规则）
        r = rule_of_prefix(prefix)
        if r is not None and (
            exclude_version is None
            or db.scalar("SELECT rule_id FROM sn_rule_version WHERE id = %s", exclude_version) != r["id"]
        ):
            raise biz(ErrorCode.RULE_PREFIX_CONFLICT, prefix=prefix)
    every = db.all("SELECT * FROM sn_rule_version WHERE prefix = %s" + (" FOR UPDATE" if lock else ""), prefix)
    for v in every:
        if v["id"] == exclude_version:
            continue
        # 规则库保存（pi 为空）不能与已有前缀相同（一个前缀一条规则）。PI 用已有前缀时归到这个前缀的规则下
        # （尚未归属的版本即规则的当前版本，见 _attach），同前缀各 PI 共用一套流水（见 generate）
        if pi is None:
            raise biz(ErrorCode.RULE_PREFIX_CONFLICT, prefix=prefix)
    # 流水格式（进制、流水位数、字符表，2026-12-16 变更（五））与附件项次段（带不带、前后连接符，2026-12-16 变更（六））
    # 都不按前缀锁定：不同时只提示重号风险（overlap_risks），生成时逐号查重；单据有号时按单据锁定（check_bills_locked）


#: 重号风险最多列出几个前缀
RISK_MAX = 20
#: 重号风险的种类：与别的前缀互为开头（2026-12-15）/ 同一前缀、别的流水格式（2026-12-16）
RISK_PREFIX = "PREFIX"
RISK_FORMAT = "FORMAT"
#: 同一流水格式、附件项次段，只是流水之后的部分（米数、单位、后缀）不同的重号风险说明
TAIL_RISK_TEXT = "，流水之后的部分不同（上限自动突破加位前后可能重号）"


def overlap_exists(prefix: str | None) -> bool:
    """有别的前缀与 prefix 一个是另一个的开头（任何版本的前缀，含识别码号段；或正在别的生成里首次使用、还没提交的
    前缀，见前缀入场的在途登记）：生成时要逐号查重（见 generate）。只看前缀，不细分能否编出相同的号，宁可多查。"""
    if not prefix:
        return False
    heads = _heads(prefix)
    hs = f" OR prefix IN ({marks(len(heads))})" if heads else ""
    args = [prefix, util.like_prefix(prefix), *heads]
    return db.exists(
        f"SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE prefix <> %s AND (prefix LIKE %s{hs}))", *args
    ) or db.exists(f"SELECT EXISTS(SELECT 1 FROM sn_prefix_claim WHERE prefix <> %s AND (prefix LIKE %s{hs}))", *args)


def enter_overlap(prefix: str, pi: str) -> None:
    """生成事务内（已持有 prefix 的前缀锁）、要逐号查重时：按前缀入场排队——与 prefix 互为开头的前缀正在别的生成里
    时等它结束（提交或回滚），并把本前缀登记为在途，本事务结束时删掉。之后再按最新已提交的数据查重，先生成的先用
    （2026-12-15）。首次使用前缀的生成在 check_prefix 里已入场，这里再入场一次不影响（只认别的 PI 的在途登记）。"""
    _enter(CLAIM_PLAIN, prefix, pi, lambda: None, True)


def _fixed_len(s: codec.Spec, grow: bool) -> int | None:
    """号长固定时的号长（不带米数、单位、附件项次，也不自动突破）；不固定为 None。"""
    if grow or s.with_length or s.with_unit or s.with_attach:
        return None
    return len(s.prefix) + s.seq_len + len(s.suffix)


def _pair_range(a: codec.Spec, a_grow: bool, b: codec.Spec, b_grow: bool) -> dict | bool | None:
    """两个互为开头的前缀的格式 a、b 能否编出相同的号（长度预判）：False 编不出（号长固定且对不上）；
    dict 可能重号的短前缀流水范围 {prefix, start, end}（号长固定、后缀相同、短前缀的流水正好装下长前缀多出的部分与
    它的流水时）；None 可能重号、给不出范围（号长不固定等）。只用于提示，是否重号以生成时逐号查重为准。"""
    la, lb = _fixed_len(a, a_grow), _fixed_len(b, b_grow)
    if la is None or lb is None:
        return None
    if la != lb:
        return False
    short, long_ = (a, b) if len(a.prefix) < len(b.prefix) else (b, a)
    extra = long_.prefix[len(short.prefix) :]
    if short.suffix != long_.suffix or short.seq_len != len(extra) + long_.seq_len:
        return None
    if any(c not in short.charset for c in extra):
        return False
    lo = codec.decode_seq(extra + short.charset[0] * long_.seq_len, short)
    hi = codec.decode_seq(extra + short.charset[-1] * long_.seq_len, short)
    if lo is None or hi is None:
        return None
    return {"prefix": short.prefix, "start": lo, "end": hi}


def _tail_lead(s: codec.Spec) -> frozenset[str] | None:
    """流水之后紧跟的第一个字符可能是哪些：带米数时为米数前分隔符的第一个字符（不填时为米数本身，什么都可能：None）；
    不带米数、带单位时为单位（什么都可能：None）；都不带时为后缀的第一个字符，后缀也没有时流水在最后（空集）。"""
    if s.with_length:
        return frozenset(s.sep_before[0]) if s.sep_before else None
    if s.with_unit:
        return None
    return frozenset(s.suffix[0]) if s.suffix else frozenset()


def _same_tail(a: codec.Spec, b: codec.Spec) -> bool:
    """流水之后的部分（米数、分隔符、单位、后缀）相同。"""
    return (a.with_length, a.length_pad, a.sep_before, a.sep_after, a.with_unit, a.suffix) == (
        b.with_length,
        b.length_pad,
        b.sep_before,
        b.sep_after,
        b.with_unit,
        b.suffix,
    )


def format_pair_safe(a: codec.Spec, b: codec.Spec, grow: bool) -> bool:
    """同一前缀下两个版本 a、b 共用前缀计数器（流水各不相同）时能否编出相同的号（2026-12-16 变更（五）、（六））：
    - 流水格式、附件项次段都相同：流水在号里的位置、位数相同，不同流水写出来就不同，不会；只有开着上限自动突破、
      流水之后的部分（米数、单位、后缀）不同、且紧跟流水的字符可能出现在流水里时，加位前后可能拼出相同的号
      （如 1 位流水 1 + 后缀 1 与突破后的 2 位流水 11 都是 …11），按可能重号；
    - 号长都固定（不带米数、单位、附件项次，也不自动突破，grow 为这个前缀的开关）且不同：不会；
    - 前缀之后的第一个字符（codec.lead_chars：流水第一位，带附件项次时为前连接符第一个字符或项次第一位）
      拼不到一起（如字符表没有相同的字符、一个不带附件项次一个前连接符为 -）：不会；
    - 都带附件项次、前连接符相同、项次与流水分得开（attach_safe）、流水格式相同而后连接符第一个字符不同：
      项次是前连接符之后连续的数字，紧跟的后连接符第一个字符就不同，不会；
    - 字符表相同（进制相同）、后缀相同、都不带米数、单位、附件项次：号 = 前缀 + 流水 + 后缀，号相同时流水写出来相同、
      流水也就相同（各位数的写法都是同一套进位），而同一前缀下流水不会相同，不会（自动突破也一样）。
    其余按可能重号（宁可多查）：选规则时提示重号风险，生成时逐号查重。"""
    if serial_key(a) == serial_key(b) and same_attach(a, b):
        if not grow or _same_tail(a, b):
            return True
        cs = set(a.charset)
        la, lb = _tail_lead(a), _tail_lead(b)
        return la is not None and lb is not None and not (la & cs) and not (lb & cs)
    la, lb = _fixed_len(a, grow), _fixed_len(b, grow)
    if la is not None and lb is not None and la != lb:
        return True
    if not (codec.lead_chars(a) & codec.lead_chars(b)):
        return True
    if (
        a.with_attach
        and b.with_attach
        and a.attach_head == b.attach_head
        and a.attach_safe
        and b.attach_safe
        and serial_key(a) == serial_key(b)
        and a.attach_tail[0] != b.attach_tail[0]
    ):
        return True
    plain = not any(x.with_length or x.with_unit or x.with_attach for x in (a, b))
    return plain and a.charset == b.charset and a.suffix == b.suffix


def _prefix_formats(prefix: str, exclude_version: int | None = None) -> dict[tuple[int, int, str], dict]:
    """前缀下在用的流水格式（2026-12-16 同一前缀下可以有几种）：{格式: {spec, specs, pis, used}}。见 formats_of。"""
    return formats_of([prefix], exclude_version).get(prefix, {})


def formats_of(prefixes, exclude_version: int | None = None) -> dict[str, dict[tuple[int, int, str], dict]]:
    """各前缀下在用的流水格式：前缀 → {格式: {spec, specs, pis, used}}（一次查完，规则库前缀列表用）。
    在用的版本：已归属 PI 的，或规则的当前版本（规则库里还没生成过的规则）；规则库改版留下的、没用过的旧版本不算。
    上限自动突破的版本按原版本的格式。spec 取这种格式最早的一版，specs 为这种格式各版本的格式（后缀等可以不同），
    pis 为归属的 PI，used 为这种格式生成过号（版本标记已使用）。"""
    xs = sorted({p for p in prefixes if p})
    if not xs:
        return {}
    vs = db.all(
        "SELECT v.* FROM sn_rule_version v JOIN sn_rule r ON r.id = v.rule_id "
        f"WHERE v.prefix IN ({marks(len(xs))}) AND v.id <> %s "
        "AND (v.claimed_pi IS NOT NULL OR v.version = r.current_version) ORDER BY v.id",
        *xs,
        exclude_version or 0,
    )
    by_id = {v["id"]: v for v in vs}
    out: dict[str, dict[tuple[int, int, str], dict]] = {}
    for v in vs:
        p = by_id.get(v["derived_from"]) if v["derived_from"] is not None else None
        if v["derived_from"] is not None and p is None:
            p = db.one("SELECT * FROM sn_rule_version WHERE id = %s", v["derived_from"])
        b = p if is_grow_version(v, p) else v
        key = serial_key(spec_of(b))
        e = out.setdefault(v["prefix"], {}).setdefault(
            key, {"spec": spec_of(b), "specs": [], "pis": set(), "used": False}
        )
        # 上限自动突破另出的版本按原版本（format_pair_safe 按前缀的开关另算加位）
        if spec_of(b) not in e["specs"]:
            e["specs"].append(spec_of(b))
        if v["claimed_pi"]:
            e["pis"].add(v["claimed_pi"])
        e["used"] = e["used"] or bool(v["used"])
    return out


def formats_risky(fm: dict[tuple[int, int, str], dict], grow: bool) -> bool:
    """前缀下在用的几种流水格式之间可能编出相同的号（format_pair_safe 判不了安全）。"""
    specs = list(dict.fromkeys(x for e in fm.values() for x in e["specs"]))
    return any(not format_pair_safe(a, b, grow) for i, a in enumerate(specs) for b in specs[i + 1 :])


def format_risks(
    prefix: str,
    spec: codec.Spec,
    pi: str | None = None,
    exclude_version: int | None = None,
    grow: bool | None = None,
) -> list[dict]:
    """同一前缀、别的流水格式的重号风险（2026-12-16）：前缀下在用的别的格式（_prefix_formats）与本次的格式 spec
    可能编出相同的号（format_pair_safe 判不了安全）时列出，不拦截；生成时逐号查重。前缀已腾空只归 pi、已废弃时不算。
    返回与 overlap_risks 相同的项，kind = FORMAT、other 为同一前缀、format 为那种格式的说明。
    grow：本次的上限自动突破（None 按前缀的设置；同一前缀共用一个开关）。"""
    if _plain_skip(prefix, pi):
        return []
    grow = prefix_grow(prefix) if grow is None else bool(grow)
    mine = lock_key(spec)
    out = []
    for key, e in _prefix_formats(prefix, exclude_version).items():
        # 同一流水格式下附件项次段、流水之后的部分可以不同（2026-12-16 变更（六）），逐个版本判断
        bad = next((x for x in e["specs"] if not format_pair_safe(spec, x, grow)), None)
        if bad is None:
            continue
        pis = sorted(e["pis"])
        other = lock_key(bad)
        # tail：流水格式、附件项次段都相同，只是流水之后的部分不同（开着上限自动突破时加位前后可能重号）
        tail = other == mine
        out.append(
            {
                "prefix": prefix,
                "other": prefix,
                "kind": RISK_FORMAT,
                "format": lock_text(other, mine) + (TAIL_RISK_TEXT if tail else ""),
                "fmt": {
                    "base": key[0],
                    "seq_len": key[1],
                    "charset": key[2],
                    "with_attach": bad.with_attach,
                    "attach_head": bad.attach_head,
                    "attach_tail": bad.attach_tail,
                    "attach_diff": not same_attach(bad, spec),
                    "tail": tail,
                },
                "pis": pis[:5],
                "pi_count": len(pis),
                "generated": e["used"] and _live(prefix),
                "range": None,
            }
        )
    return out


def format_risk_exists(spec: codec.Spec) -> bool:
    """生成时要不要逐号查重（同一前缀、别的流水格式，见 format_risks；不按 PI 排除，宁可多查）。
    在事务里时按最新已提交的数据另开短事务读（已持有前缀锁：同前缀先生成的已提交）。"""
    if db.tx_local() is not None:
        with db.new_tx():
            return bool(format_risks(spec.prefix, spec))
    return bool(format_risks(spec.prefix, spec))


def specs_format_risk(specs) -> bool:
    """同一次生成里同一前缀用了几种格式（不同单据：流水格式、附件项次段、流水之后的部分不同）、可能编出相同的号
    （format_pair_safe）：要逐号查重。"""
    by_prefix: dict[str, list[codec.Spec]] = {}
    for sp in specs:
        by_prefix.setdefault(sp.prefix, []).append(sp)
    for prefix, group in by_prefix.items():
        if len(set(group)) < 2:
            continue
        grow = prefix_grow(prefix)
        if any(not format_pair_safe(a, b, grow) for i, a in enumerate(group) for b in group[i + 1 :]):
            return True
    return False


def overlap_risks(
    prefix: str | None,
    spec: codec.Spec | None,
    pi: str | None = None,
    exclude_version: int | None = None,
    grow: bool | None = None,
    head: str | None = None,
) -> list[dict]:
    """重号风险（2026-12-15）：与 prefix 一个是另一个开头、可能编出相同号的别的前缀（含规则库里还没生成过的
    规则的前缀；2026-12-16 起含识别码号段：prefix 为识别码号段的完整前缀时 head 为它的前缀层，同一前缀层下的
    别的号段不算——识别码位数锁定，值不同的号在这一位上一定不同）。不拦截，选规则、规则库保存时提示，
    规则库前缀卡片上标出；是否真的重号以生成时逐号查重为准。
    不算：编不出相同号的（_overlap_safe：短前缀之后的第一个字符拼不出长前缀多出的部分）、号长对不上的（_pair_range）、
    已废弃的、pi 给出时已腾空只归 pi 的（_plain_skip；识别码号段按前缀层，_inc_head_skip）。
    spec：本次要用的格式（None 时按可能重号）；grow：本次的上限自动突破（None 按前缀的设置）。
    2026-12-16 起还列出同一前缀下别的流水格式（format_risks，kind = FORMAT、format 为那种格式；前缀互为开头的
    kind = PREFIX），排在前面。
    返回 [{prefix, other, kind, pis, pi_count, generated, range}]：pis 用 other 的 PI
    （生成过的与已选未生成的，最多 5 个，pi_count 为合计），generated 为 other 上现在有号，range 为可能重号的流水
    范围（{prefix 短前缀, start, end}，给不出为 None）。exclude_version：不算的版本（就地改前缀时本规则的旧版本）。
    在事务里时按最新已提交的数据另开短事务读（与入场判断相同：等过在途的生成后要看到对方刚提交的版本）。"""
    if not prefix:
        return []
    if db.tx_local() is not None:
        with db.new_tx():
            return _overlap_risks(prefix, spec, pi, exclude_version, grow, head)
    return _overlap_risks(prefix, spec, pi, exclude_version, grow, head)


def _overlap_risks(
    prefix: str,
    spec: codec.Spec | None,
    pi: str | None,
    exclude_version: int | None,
    grow: bool | None,
    head: str | None = None,
) -> list[dict]:
    heads = _heads(prefix)
    rows = db.all(
        "SELECT prefix, MAX(inc_head) inc_head FROM sn_rule_version WHERE prefix <> %s AND id <> %s "
        "AND (prefix LIKE %s"
        + (f" OR prefix IN ({marks(len(heads))})" if heads else "")
        + ") GROUP BY prefix ORDER BY prefix",
        prefix,
        exclude_version or 0,
        util.like_prefix(prefix),
        *heads,
    )
    mine_grow = prefix_grow(prefix) if grow is None else bool(grow)
    out: list[dict] = [] if spec is None else format_risks(prefix, spec, pi, exclude_version, mine_grow)
    skip_heads: dict[str, bool] = {}
    for row in rows:
        other, other_head = row["prefix"], row["inc_head"]
        if other_head is not None:
            # 识别码号段：同一前缀层下的别的值编不出相同的号；前缀层已腾空只归 pi / 已废弃的不算
            if other_head == head:
                continue
            if other_head not in skip_heads:
                skip_heads[other_head] = _inc_head_skip(other_head, pi)
            if skip_heads[other_head]:
                continue
        elif _plain_skip(other, pi):
            continue
        if _overlap_safe(prefix, other, spec, exclude_version):
            continue
        rng: dict | None = None
        if spec is not None:
            og = prefix_grow(other)
            verdicts = [
                _pair_range(spec, mine_grow, spec_of(v), og)
                for v in db.all(
                    "SELECT * FROM sn_rule_version WHERE prefix = %s AND id <> %s", other, exclude_version or 0
                )
            ]
            if verdicts and all(x is False for x in verdicts):
                continue
            ranges = [x for x in verdicts if isinstance(x, dict)]
            if ranges and len(ranges) == len([x for x in verdicts if x is not False]):
                rng = {
                    "prefix": ranges[0]["prefix"],
                    "start": min(x["start"] for x in ranges),
                    "end": max(x["end"] for x in ranges),
                }
        pis = sorted(
            set(
                db.column(
                    "SELECT DISTINCT claimed_pi FROM sn_rule_version WHERE prefix = %s AND claimed_pi IS NOT NULL",
                    other,
                )
            )
            | set(db.column(f"SELECT DISTINCT pi_no FROM {REG_ALL} b WHERE prefix = %s", other))
            - ({pi} if pi else set())
        )
        out.append(
            {
                "prefix": prefix,
                "other": other,
                "pis": pis[:5],
                "pi_count": len(pis),
                "kind": RISK_PREFIX,
                "generated": _live(other),
                "range": rng,
            }
        )
        if len(out) >= RISK_MAX:
            break
    return out


def _overlap_safe(prefix: str, other: str, spec: codec.Spec | None, exclude_version: int | None = None) -> bool:
    """两个不同的前缀（prefix 为本次要用的、other 为已有的；普通前缀或识别码号段的完整前缀）一个是另一个的开头时
    能否共存：SN = 前缀 + …，长前缀下的号都以长前缀开头；
    短前缀下的号紧跟短前缀的第一个字符（codec.lead_chars：流水第一位，带附件项次时为前
    连接符第一个字符或项次第一位）都不是长前缀多出部分的第一个字符时，短前缀下的号不会以长前缀开头，两个前缀编不出
    相同的号。如 20190916（十进制流水，之后只会是数字）与 20190916-SOP-（多出的部分以 - 开头）可以共存；
    P1（十进制流水）与 P103 不能（P1 + 03… 可能等于 P103 + …）。
    按短前缀的全部版本判断（除 exclude_version，同前缀下的格式本来就锁定，只有已腾空时可改），短前缀是本次要用的
    prefix 时再加上本次的格式 spec（spec 不知道时按不能共存）；没有任何格式可依据时按不能共存。识别码号段（完整前缀）
    之后紧跟的也是流水（固定字符已在完整前缀里），与普通前缀同样判断。
    万一拼出相同的完整 SN，仍由号池唯一键与全公司 SN 登记（sn_registry）拦下、整次回滚。"""
    if len(other) < len(prefix):
        short, extra = other, prefix[len(other) :]
    else:
        short, extra = prefix, other[len(prefix) :]
    if not extra:
        return False
    vs = [v for v in db.all("SELECT * FROM sn_rule_version WHERE prefix = %s", short) if v["id"] != exclude_version]
    specs = [spec_of(v) for v in vs]
    if short == prefix:
        if spec is None:
            return False
        specs.append(spec)
    if not specs:
        return False
    return all(extra[0] not in codec.lead_chars(s) for s in specs)


def prefix_abandoned(prefix: str) -> bool:
    """前缀已废弃：前缀下没有任何号（sn_item、sn_item_sub 都没有），版本都已归属 PI（没有尚未归属的规则库版本）且
    不带识别码，也没有任何 PI 登记它（sn_pi_rule / sn_pi_rule2）。典型的是 PI 前缀腾空后改用了与它互为开头的新前缀
    （见 prefix_released），旧前缀只留作已删号的记录。废弃的前缀不再锁定格式、不再算重号风险，否则
    别的 PI 共用那个新前缀时会被它挡住。要重新用废弃的前缀须重新选规则：选规则时连本 PI 已有的版本也查前缀
    （_resolve_for_select、select_for_lines），这时与它互为开头、还在用的前缀照常挡住。"""
    vs = db.all("SELECT claimed_pi, inc_head FROM sn_rule_version WHERE prefix = %s", prefix)
    if not vs or any(v["claimed_pi"] is None or v["inc_head"] is not None for v in vs):
        return False
    if db.exists(f"SELECT EXISTS(SELECT 1 FROM {REG_ALL} b WHERE prefix = %s)", prefix):
        return False
    return not _live(prefix)


def prefix_released(prefix: str, pi: str) -> bool:
    """前缀已腾空、只归 pi：这个前缀下已经没有任何号（sn_item、sn_item_sub 都没有），前缀下的版本都归属 pi
    （没有别的 PI 用过、没有尚未归属的规则库版本），也没有别的 PI 登记过它（sn_pi_rule / sn_pi_rule2）。
    这时本 PI 改选不受这个前缀牵制：可以改进制、流水位数、字符表、附件项次段（_prefix_rules，改后规则的当前版本
    跟着换，见 _attach），也可以改用与它一个是另一个开头的前缀。带识别码的号段不在此列（有自己的
    释放规则，见 _released）。"""
    vs = db.all("SELECT claimed_pi, inc_head FROM sn_rule_version WHERE prefix = %s", prefix)
    if not vs or any(v["claimed_pi"] != pi or v["inc_head"] is not None for v in vs):
        return False
    if db.exists(f"SELECT EXISTS(SELECT 1 FROM {REG_ALL} b WHERE prefix = %s AND pi_no <> %s)", prefix, pi):
        return False
    return not _live(prefix)


def _heads(text: str) -> list[str]:
    """text 的各个真前缀（开头部分）。"""
    return [text[:k] for k in range(1, len(text))]


def _inc_head_regs(head: str, pi: str | None) -> bool:
    """有别的 PI（pi 为空时任何 PI）登记了识别码前缀层 head（含只预显示、还没生成的值）：登记的是前缀层为 head 的
    识别码自定义规则，或当前带识别码、前缀为 head 的规则库规则，或登记的前缀正是 head 下的号段（同名的普通规则与识别码
    规则挂在同一条规则下、当前版本是普通版本时，见 _realize_inc）。登记的普通前缀（含前缀层腾空后改回普通规则的同一条
    规则）不算，由普通前缀另行判断。"""
    r = rule_of_prefix(head)
    segs: set[str] | None = None
    rows = db.all(
        f"SELECT rule_id, custom_json, prefix FROM {REG_ALL} b WHERE pi_no <> %s AND (prefix LIKE %s"
        + ("" if r is None else " OR rule_id = %s")
        + ")",
        pi or "",
        util.like_prefix(head),
        *([] if r is None else [r["id"]]),
    )
    inc_rule: dict[int, bool] = {}
    for x in rows:
        if x["rule_id"] is not None:
            rid = int(x["rule_id"])
            if rid not in inc_rule:
                rr = db.one("SELECT * FROM sn_rule WHERE id = %s", rid)
                inc_rule[rid] = rr is not None and rr["prefix"] == head and inc_of(current_version(rr)) is not None
            if inc_rule[rid]:
                return True
            if segs is None:
                segs = set(db.column("SELECT DISTINCT prefix FROM sn_rule_version WHERE inc_head = %s", head))
            if x["prefix"] in segs:
                return True
            continue
        c = json.loads(x["custom_json"] or "{}")
        if c.get("inc_end") is not None and util.trim(c.get("prefix")) == head:
            return True
    return False


def inc_head_released(head: str, pi: str) -> bool:
    """识别码前缀层已腾空、只归 pi（同 prefix_released 的识别码版）：head 下的号段版本都归属 pi（没有别的 PI 取过值），
    各号段上都没有号，也没有别的 PI 登记过它的规则或号段。这时本 PI 改选不受这个前缀层牵制：可以改流水格式、附件项次、
    识别码位数（_inc_guard、inc_pick），也可以改用同前缀的普通规则，规则的当前版本跟着换成本 PI 这次用的
    （_realize_inc、_attach）。"""
    vs = db.all("SELECT DISTINCT prefix, claimed_pi FROM sn_rule_version WHERE inc_head = %s", head)
    if not vs or any(v["claimed_pi"] != pi for v in vs):
        return False
    if _inc_head_regs(head, pi):
        return False
    memo: dict[str, bool] = {}
    return not any(_live(v["prefix"], memo) for v in vs)


def inc_head_abandoned(head: str) -> bool:
    """识别码前缀层已废弃（同 prefix_abandoned 的识别码版）：各号段上都没有号、号段版本都已归属 PI，也没有任何 PI
    登记它（_inc_head_regs）。典型的是 PI 删光号后改用了与它互为开头的前缀或同前缀的普通规则；废弃的前缀层不再挡住
    别的前缀（同 prefix_abandoned），旧号段只留作已删号的记录。"""
    vs = db.all("SELECT DISTINCT prefix, claimed_pi FROM sn_rule_version WHERE inc_head = %s", head)
    if not vs or any(v["claimed_pi"] is None for v in vs):
        return False
    if _inc_head_regs(head, None):
        return False
    memo: dict[str, bool] = {}
    return not any(_live(v["prefix"], memo) for v in vs)


def _inc_head_skip(head: str, pi: str | None) -> bool:
    """不算这个识别码前缀层（不锁格式、不算重号风险）：已腾空、只归 pi，或已废弃（同 _plain_skip）。"""
    return (pi is not None and inc_head_released(head, pi)) or inc_head_abandoned(head)


def _plain_skip(prefix: str, pi: str | None) -> bool:
    """防重时不算这个普通前缀：已腾空、只归 pi，或已废弃。"""
    return (pi is not None and prefix_released(prefix, pi)) or prefix_abandoned(prefix)


def _customer(pi: str) -> str | None:
    """PI 的客户编码（单据编号最小的那张单据的；一张 PI 只有一个客户编码）。"""
    from app.modules.order.services import orders

    return orders.customer_of_pi(pi)


#: 识别码适用客户最多几个
INC_CUSTOMERS_MAX = 30


def cust_list(text: str | None) -> list[str]:
    """sn_rule.inc_customers（,客户1,客户2,）→ 客户编码。"""
    return [c for c in (text or "").split(",") if c]


def cust_text(codes) -> str | None:
    """客户编码 → sn_rule.inc_customers 的存法（首尾带逗号，去重、按编码排序）；空为 None。"""
    xs = sorted({util.trim(c) for c in codes if util.trim(c)})
    return "," + ",".join(xs) + "," if xs else None


def _codes(xs) -> list[str]:
    return sorted({util.trim(c) for c in (xs or []) if util.trim(c)})


@dataclass(frozen=True)
class IncScope:
    """本 PI 判断能否用识别码前缀时的适用客户。
    - current：前缀已生效的适用客户（sn_rule.inc_customers；前缀还没有规则时为 None）；
    - allowed：判断本 PI 用的清单：已生效的叠加本 PI 待生效的增删（add / remove，本 PI 生成成功时才叠加到
      最新的清单上）；
      前缀还没有规则时为本 PI 定的清单（第一次生成时写进规则）；
    - pick：本 PI 改选的已释放号段的识别码值（None = 取下一个值）。"""

    allowed: tuple[str, ...]
    current: tuple[str, ...] | None = None
    add: tuple[str, ...] = ()
    remove: tuple[str, ...] = ()
    pick: int | None = None


def inc_customers_of(head: str) -> tuple[str, ...] | None:
    """识别码前缀已生效的适用客户；前缀还没有规则时 None。
    前缀的规则还是普通规则（当前版本不带识别码：本 PI 删光号后同前缀改用识别码，旧前缀已腾空，见 _inc_guard）时
    也为 None：按还没有识别码规则处理（适用客户为本 PI 定的清单，生成时写进规则，见 _realize_inc）。"""
    r = rule_of_prefix(head)
    if r is None:
        return None
    if r["inc_customers"] is None and inc_of(current_version(r)) is None:
        return None
    return tuple(cust_list(r["inc_customers"]))


def inc_scope(head: str, customer: str | None, c: dict | None = None) -> IncScope:
    """本 PI 的适用客户判断范围。c：自定义规则参数（inc_customers 为页面上的清单，inc_base 为选规则时已生效的清单，
    inc_pick 为改选的已释放号段）；不传（规则库规则）按已生效的清单。"""
    current = inc_customers_of(head)
    want = None if c is None or c.get("inc_customers") is None else tuple(_codes(c["inc_customers"]))
    pick = None if c is None or c.get("inc_pick") is None else int(c["inc_pick"])
    if current is None:
        allowed = want if want is not None else ((customer,) if customer else ())
        return IncScope(tuple(_codes(allowed)), None, pick=pick)
    if want is None:
        return IncScope(current, current, pick=pick)
    base = set(current if c.get("inc_base") is None else _codes(c["inc_base"]))
    add = tuple(sorted(set(want) - base))
    remove = tuple(sorted(base - set(want)))
    return IncScope(tuple(sorted((set(current) | set(add)) - set(remove))), current, add, remove, pick)


def _scope_now(scope: IncScope, head: str) -> IncScope:
    """按最新已生效的清单重算（期间别的 PI 生成、规则库改了清单）：本 PI 待生效的增删叠加到最新的清单上；
    选规则时前缀还没有规则、之后别的 PI 先生成建了规则的，以先生成的那张的清单为准（不合并）。"""
    latest = inc_customers_of(head)
    if latest is None:
        return scope
    if scope.current is None:
        return IncScope(latest, latest, pick=scope.pick)
    return replace(scope, current=latest, allowed=tuple(sorted((set(latest) | set(scope.add)) - set(scope.remove))))


def _inc_rows(head: str) -> list[dict]:
    """识别码前缀下各 PI 的号段版本（含上限自动突破的、已释放的），按 id。"""
    return db.all("SELECT * FROM sn_rule_version WHERE inc_head = %s AND inc_value IS NOT NULL ORDER BY id", head)


def _live(prefix: str, memo: dict[str, bool] | None = None) -> bool:
    """这个完整前缀（号段）上现在还有号（不论号已转到哪张 PI）。"""
    if memo is not None and prefix in memo:
        return memo[prefix]
    hit = db.exists("SELECT EXISTS(SELECT 1 FROM sn_item WHERE seq_prefix = %s)", prefix) or db.exists(
        "SELECT EXISTS(SELECT 1 FROM sn_item_sub WHERE seq_prefix = %s)", prefix
    )
    if memo is not None:
        memo[prefix] = hit
    return hit


def _released(r: dict, current: tuple[str, ...] | None, memo: dict[str, bool]) -> bool:
    """号段是否已释放：已标记（inc_released）；或原属 PI 的客户已不在适用客户里、号段上已没有号（实时判断，
    之后在别的 PI 选用它或这个客户被加回来时写入标记）。已释放的值仍计入已用最大值。"""
    if r["inc_released"]:
        return True
    if current is None or (r["inc_customer"] or "") in current:
        return False
    return not _live(r["prefix"], memo)


def inc_free(inc: Inc, current: tuple[str, ...] | None) -> list[dict]:
    """已释放、可以改选的识别码号段：这个值的号段都已释放（原 PI 的客户已移出适用客户、号已全删掉）。"""
    memo: dict[str, bool] = {}
    by_value: dict[int, list[dict]] = {}
    for r in _inc_rows(inc.head):
        by_value.setdefault(int(r["inc_value"]), []).append(r)
    out = []
    for v, rs in sorted(by_value.items()):
        if all(_released(r, current, memo) for r in rs):
            out.append({"value": v, "text": inc.text(v), "prefix": inc.prefix(v), "pi_no": rs[-1]["claimed_pi"]})
    return out


def _names(xs) -> str:
    return "、".join(xs) or "-"


def inc_pick(pi: str, inc: Inc, customer: str | None, scope: IncScope | None = None) -> int:
    """本 PI 在识别码前缀 inc.head 下用的识别码值（scope 不传按已生效的清单）：
    - 本 PI 已有自己的值（未释放）：本 PI 的客户在已生效的适用客户里（号全删掉、改选过也还是它的），或本 PI 的
      号段上现在还有号时用它；客户已移出、号已全删掉的不能再用（客户在本 PI 待加入的清单里时取新的值）。
    - 没有时客户须在适用客户里（含本 PI 待加入的）：scope.pick 给出时为改选的已释放号段（须确实已释放），
      否则为已用最大值 + 1（已释放的值也计入，不小于起始值）。
    客户不在适用客户里（RULE_INC_CUSTOMER）、前缀已按别的位数用了（RULE_INC_WIDTH）、已按别的固定字符用了
    （RULE_INC_TAIL，2026-12-16）、超出范围（RULE_INC_EXHAUSTED，
    须改前缀）、改选的号段不是已释放的（RULE_INC_PICK_INVALID）时报错。"""
    if scope is None:
        scope = inc_scope(inc.head, customer)
    rows = _inc_rows(inc.head)
    memo: dict[str, bool] = {}
    allowed = set(scope.allowed)
    own = next((r for r in reversed(rows) if r["claimed_pi"] == pi and not r["inc_released"]), None)
    if own is not None and (
        (customer and (scope.current is None or customer in scope.current)) or _live(own["prefix"], memo)
    ):
        value = int(own["inc_value"])
        width = len(str(own["inc_end"]))
        if (own["inc_tail"] or "") != inc.tail and not inc_head_released(inc.head, pi):
            # 识别码固定字符锁定（同位数锁定）：本 PI 已有号段时固定字符须与它相同——同一 PI 的识别码值相同，
            # 固定字符不同时 H+0+「」+5 位流水与 H+0+「0」+4 位流水会编出相同的号（前缀层已腾空、只归本 PI 时不锁）
            raise _tail_locked(inc, [own])
        if width == inc.width and inc.start <= value <= inc.end:
            return value
        if not inc_head_released(inc.head, pi):
            # 前缀层还有别的 PI 取过值或号段上还有号：识别码位数锁定（位数不同时 1 与 10~19 可能编出相同的号）
            if width != inc.width:
                raise biz(ErrorCode.RULE_INC_WIDTH, prefix=inc.head, width=width)
            return value
        # 前缀层已腾空、只归本 PI（删光号后自定义）：按新的位数、范围；值不在新范围里时取起始值
        return value if inc.start <= value <= inc.end else inc.start
    if not customer:
        raise biz(ErrorCode.RULE_INC_NO_CUSTOMER, pi=pi)
    if customer not in allowed:
        raise biz(ErrorCode.RULE_INC_CUSTOMER, prefix=inc.head, customers=_names(sorted(allowed)))
    # 各 PI 只看最新的号段（同一 PI 前缀层腾空时改过位数，旧号段没有号、只留作记录）
    latest = {r["claimed_pi"]: r for r in rows}
    width = next((len(str(r["inc_end"])) for r in latest.values() if len(str(r["inc_end"])) != inc.width), None)
    if width is not None:
        raise biz(ErrorCode.RULE_INC_WIDTH, prefix=inc.head, width=width)
    # 识别码固定字符锁定（同位数锁定）：须是这个前缀层已用过的固定字符（早先已有几种的，用其中之一即可）
    if latest and inc.tail not in {(r["inc_tail"] or "") for r in latest.values()}:
        raise _tail_locked(inc, list(latest.values()))
    if scope.pick is not None:
        holders = [r for r in rows if int(r["inc_value"]) == scope.pick]
        if not holders or not all(_released(r, scope.current, memo) for r in holders):
            raise biz(ErrorCode.RULE_INC_PICK_INVALID, prefix=inc.head, value=inc.text(scope.pick))
        return scope.pick
    value = max([inc.start] + [int(r["inc_value"]) + 1 for r in rows])
    if value > inc.end:
        raise biz(ErrorCode.RULE_INC_EXHAUSTED, prefix=inc.head, start=inc.text(inc.start), end=inc.text(inc.end))
    return value


def _tail_locked(inc: Inc, rows: list[dict]) -> BizError:
    """识别码固定字符已按别的值用了（RULE_INC_TAIL）：列出已用的固定字符（加引号，空的为 ""）。"""
    used = sorted({r["inc_tail"] or "" for r in rows})
    return biz(ErrorCode.RULE_INC_TAIL, prefix=inc.head, tail="、".join(f'"{t}"' for t in used))


def _inc_guard(inc: Inc, value: int, spec: codec.Spec, pi: str, current: tuple[str, ...] | None) -> None:
    """识别码前缀的防重：这个值已归别的 PI（没释放）：RULE_INC_TAKEN（选规则后被别的 PI 先生成占走）。
    这个号段（完整前缀）与已有的版本（本前缀层的号段、完全相同的普通前缀、别的前缀层拼出的相同号段）共用这个前缀
    （同一前缀一套流水）；流水格式（2026-12-16 变更（五））、附件项次段（2026-12-16 变更（六））不同都不拦，只提示
    重号风险、生成时逐号查重（单据有号时按单据锁定，见 check_bills_locked）。
    普通前缀、别的识别码前缀层与 head 相同或一个是另一个的开头不再拦（2026-12-16）：只提示重号风险（overlap_risks），
    生成时逐号查重，由用户确认跳过重号或取消改规则。
    同一 head 下各值之间不互相校验：识别码位数锁定、紧跟前缀，值不同的号在这一位上一定不同。"""
    head = inc.head
    memo: dict[str, bool] = {}
    for r in db.all(
        "SELECT * FROM sn_rule_version WHERE inc_head = %s AND inc_value = %s AND claimed_pi <> %s", head, value, pi
    ):
        if not _released(r, current, memo):
            raise biz(ErrorCode.RULE_INC_TAKEN, prefix=head, value=inc.text(value), pi=r["claimed_pi"])


def _inc_verify(inc: Inc, value: int, spec: codec.Spec, pi: str, customer: str | None, scope: IncScope) -> None:
    """本 PI 能否用识别码值 value（完整前缀 spec.prefix）：防重、客户、位数、范围都过，且仍是本 PI 该取的值
    （scope 按最新已生效的清单重算）。"""
    scope = _scope_now(scope, inc.head)
    _inc_guard(inc, value, spec, pi, scope.current)
    got = inc_pick(pi, inc, customer, scope)
    if got != value:
        raise biz(ErrorCode.RULE_INC_TAKEN, prefix=inc.head, value=inc.text(value), pi="-")


def _inc_lock_key(head: str) -> str:
    """识别码前缀锁（与前缀锁同一组命名锁，键另加标记，不与真实前缀相同）：同一识别码前缀的取值、生成、
    改适用客户串行。"""
    return "\x01INC\x01" + head


def check_inc(
    inc: Inc,
    value: int,
    spec: codec.Spec,
    pi: str,
    customer: str | None,
    scope: IncScope | None = None,
    gen: bool = False,
) -> None:
    """在事务内校验并占住识别码前缀（拿识别码前缀锁，锁到事务结束）。
    gen（生成事务内）：按本事务所见与最新已提交的数据各判断一次（本事务的快照可能早于别的 PI 的生成提交）。"""
    if scope is None:
        scope = inc_scope(inc.head, customer)
    locks.hold_prefixes([_inc_lock_key(inc.head)])
    _inc_verify(inc, value, spec, pi, customer, scope)
    # 最新已提交的：在前缀入场队列里再判断一次（见 _enter；判断规则与上面相同）
    _enter(CLAIM_INC, inc.head, pi, lambda: _inc_verify(inc, value, spec, pi, customer, scope), gen)


def inc_usable(res: Resolved, pi: str) -> bool:
    """check_inc 的判断版（不加锁、不抛错）：带识别码的规则本 PI 现在能否用（生成页逐行判断）。"""
    if res.inc is None or res.version is None:
        return False
    customer = res.version.get("inc_customer")
    try:
        _inc_verify(
            res.inc,
            int(res.version["inc_value"]),
            res.spec(),
            pi,
            customer,
            res.inc_scope or inc_scope(res.inc.head, customer),
        )
    except BizError:
        return False
    return True


def check_line_prefix(res: Resolved | None, prefix: str | None, pi: str, registered: str | None = None) -> None:
    """确认生成时前缀不能用的具体原因（页面弹窗提示）：带识别码的规则按自增前缀判断（取不到值时为当时的原因；
    选规则时预显示的值（登记的前缀 registered）已被别的 PI 先生成占走时报 RULE_INC_TAKEN），其余按 check_prefix。"""
    if res is not None and res.fail is not None:
        raise res.fail
    if res is not None and res.inc is not None and res.version is not None:
        inc = res.inc
        if registered and registered != res.version["prefix"] and registered.startswith(inc.head):
            who = db.scalar(
                "SELECT claimed_pi FROM sn_rule_version WHERE prefix = %s AND claimed_pi <> %s LIMIT 1", registered, pi
            )
            raise biz(
                ErrorCode.RULE_INC_TAKEN,
                prefix=inc.head,
                value=registered[len(inc.head) : len(inc.head) + inc.width],
                pi=who or "-",
            )
        check_inc(inc, int(res.version["inc_value"]), res.spec(), pi, res.version.get("inc_customer"), res.inc_scope)
        return
    if prefix:
        check_prefix(prefix, spec=res.spec() if res is not None and res.ready else None, pi=pi)


def prefix_usable(prefix: str, spec: codec.Spec, pi: str, exclude_version: int | None = None) -> bool:
    """check_prefix 的判断版（不加锁、不抛错）：前缀能否给归属 pi、格式为 spec 的版本用。"""
    try:
        _prefix_rules(prefix, spec, pi, exclude_version, lock=False)
    except BizError:
        return False
    return True


def own_version(pi: str, spec: codec.Spec) -> Resolved | None:
    """自定义规则与本 PI 已有的版本完全同格式（如先生成的单据存入规则库的自定义规则）：同一 PI 的各张单据
    共用这一版，不再另建规则。没有完全同格式、且规则在本 PI 下正用这一版的版本时 None
    （前缀能否共用见 check_prefix）。"""
    for v in db.all("SELECT * FROM sn_rule_version WHERE prefix = %s AND claimed_pi = %s", spec.prefix, pi):
        if spec_of(v) != spec:
            continue
        r = db.one("SELECT * FROM sn_rule WHERE id = %s", v["rule_id"])
        if r is None:
            continue
        res = resolve(r, pi, SRC_LINE, fmt=serial_key(spec))
        # 规则在本 PI 下用的须正是这一版（规则另出过新版时不沿用，免得之后按新版生成）
        if res.version is not None and res.version["id"] == v["id"]:
            return res
    return None


def seq_label(seq: int, spec: codec.Spec, grow: bool = False) -> str:
    """流水号文本（留痕用）；上限自动突破时按突破后的位数。"""
    return codec.encode_seq(seq, codec.widen(spec, codec.seq_width(seq, spec)) if grow else spec)


def is_grow_version(v: dict, parent: dict | None) -> bool:
    """v 是否为 parent 上限自动突破另出的版本（derived_from 为 parent、前缀相同、流水位数不同）。
    换前缀另出的版本前缀不同；共用前缀另出的版本（别的 PI 用同一条规则，见 share_version）前缀、位数都相同。"""
    return (
        parent is not None
        and v.get("derived_from") == parent["id"]
        and v["prefix"] == parent["prefix"]
        and v["seq_len"] != parent["seq_len"]
    )


def base_of(v: dict) -> dict:
    """突破版本的原版本；不是突破版本时为它自己。"""
    if v.get("derived_from") is None:
        return v
    p = db.one("SELECT * FROM sn_rule_version WHERE id = %s", v["derived_from"])
    return p if is_grow_version(v, p) else v


def grow_version(cu: CurrentUser, pi: str, base: dict, width: int) -> dict:
    """生成事务内：版本 base 的流水上限自动突破到 width 位时用的版本。同规则、同前缀、同格式，只有流水位数为 width，
    归属本 PI、derived_from = base；已有则沿用，没有则另出一版（版本号接着排，不改规则的当前版本）。
    前缀已归属本 PI（base 已落库归属），不另查前缀、不另拿前缀锁（命名锁各占一条连接，同一事务再拿会等自己；
    同一 PI 的生成由 PI 操作锁串行）；先锁规则行，与规则库改版排队（版本号不撞）。"""
    if width == base["seq_len"]:
        return base
    db.one("SELECT id FROM sn_rule WHERE id = %s FOR UPDATE", base["rule_id"])
    v = db.one(
        "SELECT * FROM sn_rule_version WHERE rule_id = %s AND derived_from = %s AND prefix = %s AND seq_len = %s "
        "AND claimed_pi = %s",
        base["rule_id"],
        base["id"],
        base["prefix"],
        width,
        pi,
    )
    if v is not None:
        return v
    spec = codec.widen(spec_of(base), width)
    err = codec.validate(spec)
    if err is not None:
        raise biz(err)
    n = _next_version(base["rule_id"])
    vid = _insert_version(
        cu,
        base["rule_id"],
        n,
        spec,
        util.now(),
        used=True,
        claimed_pi=pi,
        derived_from=base["id"],
        inc=inc_of(base),
        inc_value=base.get("inc_value"),
        inc_customer=base.get("inc_customer"),
    )
    code = db.scalar("SELECT rule_code FROM sn_rule WHERE id = %s", base["rule_id"])
    audit.record(
        cu,
        audit.entry(audit.RULE_VERSION)
        .pi(pi)
        .info(
            f"{code} v{n} {describe(spec)} (v{base['version']} 流水用完 {base['seq_len']} 位，自动突破到 {width} 位)"
        ),
    )
    return db.one("SELECT * FROM sn_rule_version WHERE id = %s", vid)


def _pi_used_version(pi: str) -> dict | None:
    """本 PI 已生成、还在的号（流水归属本 PI，含已转到别的单据 / PI 的）里流水最小的那枚所在的版本；没有为 None。
    第二 SN 上下文按第二 SN（sn_item_sub）。"""
    if slot() == SLOT2:
        return db.one(
            "SELECT v.* FROM sn_item_sub i JOIN sn_rule_version v ON v.id = i.rule_version_id "
            "WHERE i.seq_pi_no = %s ORDER BY i.seq_dec LIMIT 1",
            pi,
        )
    return db.one(
        "SELECT v.* FROM sn_item i JOIN sn_rule_version v ON v.id = i.rule_version_id "
        "WHERE i.seq_pi_no = %s AND i.origin = 'GEN' ORDER BY i.seq_dec LIMIT 1",
        pi,
    )


def pi_used_prefix(pi: str) -> str | None:
    """一个 PI 只用一个规则前缀：本 PI 已生成的号还在时为它们的前缀（之后选规则、生成都只能用这个前缀）；
    还没有号，或号已全部删掉时 None（可以改选）。"""
    v = _pi_used_version(pi)
    return None if v is None else v["prefix"]


def pi_prefix(pi: str, row: dict | None | bool = False) -> dict:
    """生成页「选规则」的默认前缀：prefix、custom（格式；没有为 None）、seq_grow（前缀的自动突破开关）、
    registered（已登记规则）。row 为登记行（单据规则或 PI 默认规则；False = 本 PI 的默认规则）。
    - 已登记规则：为登记的前缀与格式（没有单据规则的单据都沿用 PI 默认规则）；
    - 还没登记：custom 为 None，页面按默认规则取点选的第一个单据编码后 7 位；
      prefix 为 PI 第一张单据（单据编号最小）编码后 7 位，只在取不到点选的单据时兜底。"""
    row = pi_rule(pi) if row is False else row
    res = _registered(pi, row)
    if res is not None and res.inc is not None:
        # 已登记带识别码的规则：前缀为前缀层文本，custom 另带自增范围与本 PI 的值（取不到时 inc_error 为原因）
        assert row is not None
        v = None if res.version is None else (res.version if res.plan in (PLAN_NEW, PLAN_INC) else base_of(res.version))
        if v is not None:
            custom = _custom_dict(spec_of(v), res.inc)
        elif res.custom is not None:
            custom = dict(res.custom)
        else:
            # 规则库规则取不到值（已用完等）：按规则当前版本（第一张 PI 的配置）带出
            t = current_version(res.rule) if res.rule is not None else None
            custom = {} if t is None else _custom_dict(spec_of(t), res.inc)
        return _inc_prefix_info(res.inc, custom, v, res.fail, prefix_grow(row["prefix"]), True)
    if row is None or res is None or res.version is None:
        # 还没登记：本 PI 的客户用过带识别码的规则时，默认带出最近一次生成用的那条（下一个自增值）
        d = _customer_inc_default(pi)
        if d is not None:
            return d
        if slot() == SLOT2:
            # 第二 SN 没有默认前缀（默认取「第一前缀 + 字符」时第一前缀正是它的开头），须手动填写
            return {"prefix": "", "custom": None, "seq_grow": True, "registered": False}
        first = db.scalar("SELECT MIN(bill_no) FROM sn_prd_mo WHERE pi = %s", pi) or ""
        p = first[-7:]
        return {"prefix": p, "custom": None, "seq_grow": prefix_grow(p) if p else True, "registered": False}
    v = res.version if res.plan == PLAN_NEW else base_of(res.version)
    return {
        "prefix": row["prefix"],
        "custom": _custom_dict(spec_of(v)),
        "seq_grow": prefix_grow(row["prefix"]),
        "registered": True,
        # 登记的自定义规则（还没存入规则库）填的规则编码；没填或已是规则库规则时为空
        "rule_code": (res.custom or {}).get("rule_code") if res.plan == PLAN_NEW else None,
    }


def _inc_prefix_info(
    inc: Inc, custom: dict, v: dict | None, fail: BizError | None, grow: bool, registered: bool
) -> dict:
    """pi_prefix 的带识别码版：prefix 为前缀层文本（页面组件拆回为「前缀 + 识别码 + 固定字符」），
    inc_value 为本 PI 的值（只预显示），取不到时 inc_error 为原因（已用完须改前缀等）；custom 另带 inc_customers
    （适用客户：登记的自定义规则里的，否则为已生效的清单）。"""
    value = None if v is None else v.get("inc_value")
    if "inc_customers" not in custom:
        current = inc_customers_of(inc.head)
        custom = {**custom, "inc_customers": list(current) if current is not None else []}
    return {
        "prefix": inc.head,
        "custom": {**custom, "inc_value": value},
        "seq_grow": grow,
        "registered": registered,
        "inc": _inc_json(inc, value),
        "inc_error": _err_json(fail),
    }


def _customer_inc_default(pi: str) -> dict | None:
    """适用客户里有本 PI 客户的识别码前缀中，这组客户最近一次生成用的那个：新 PI 默认带出它的配置（取下一个值）；
    没有为 None。客户已移出的前缀不再带出。"""
    customer = _customer(pi)
    if not customer:
        return None
    # 只带出同一用途（第一 / 第二 SN）的识别码前缀
    role = "EXISTS" if slot() == SLOT2 else "NOT EXISTS"
    last = db.one(
        "SELECT v.* FROM sn_rule_version v JOIN sn_rule r ON r.id = v.rule_id WHERE r.inc_customers LIKE %s "
        f"AND v.inc_head IS NOT NULL AND {role} (SELECT 1 FROM sn_prefix_role pr WHERE pr.prefix = r.prefix) "
        "ORDER BY v.id DESC LIMIT 1",
        util.like_any("," + customer + ","),
    )
    if last is None:
        return None
    v = base_of(last)
    inc = inc_of(v)
    assert inc is not None
    spec = spec_of(v)
    fail = None
    try:
        value = inc_pick(pi, inc, customer, inc_scope(inc.head, customer))
    except BizError as e:
        value, fail = None, e
    draft = None if value is None else {**v, "inc_value": value}
    return _inc_prefix_info(inc, _custom_dict(spec, inc), draft, fail, True, False)


def pi_prefix_locked(pi: str) -> dict[str, dict]:
    """本 PI 已占用的前缀 → 用过的格式（同 pi_prefix 的 custom：本 PI 这个前缀最新的版本，不算上限自动突破另出的版本）。
    生成页「选规则」前缀是其中之一时默认按这个格式、附件项次的连接符也按它给默认值。2026-12-16 起进制、流水位数、
    字符表（变更（五））与附件项次段（变更（六））都不再按前缀锁定（按单据锁定，见 pi_bill_formats），这里只作默认值。
    前缀已腾空、只归本 PI（prefix_released）时不列出。"""
    out: dict[str, dict] = {}
    memo: dict[str, bool] = {}
    free: dict[str, bool] = {}
    for v in db.all(
        "SELECT v.* FROM sn_rule_version v LEFT JOIN sn_rule_version p ON p.id = v.derived_from "
        "AND p.prefix = v.prefix AND p.seq_len <> v.seq_len JOIN sn_rule r ON r.id = v.rule_id "
        "WHERE v.claimed_pi = %s AND p.id IS NULL "
        # 只列当前用途（第一 / 第二 SN）的前缀
        f"AND {'EXISTS' if slot() == SLOT2 else 'NOT EXISTS'} "
        "(SELECT 1 FROM sn_prefix_role pr WHERE pr.prefix = r.prefix) ORDER BY v.id",
        pi,
    ):
        inc = inc_of(v)
        if inc is not None and _released(v, inc_customers_of(inc.head), memo):
            # 已释放的识别码号段（客户已移出适用客户、号已全删掉）不再归本 PI，不显示、不锁定
            continue
        if inc is not None:
            if inc.head not in free:
                free[inc.head] = inc_head_released(inc.head, pi)
            if free[inc.head]:
                # 识别码前缀层已腾空、只归本 PI：格式不锁定，可以改（含改用普通规则）
                continue
        if inc is None:
            if v["prefix"] not in free:
                free[v["prefix"]] = prefix_released(v["prefix"], pi)
            if free[v["prefix"]]:
                # 前缀已腾空、只归本 PI（号全删掉、没有别的 PI 用过或登记过）：格式不锁定，可以改
                continue
        out[v["prefix"]] = _custom_dict(spec_of(v))
        if inc is not None:
            # 带识别码：页面组成里的前缀是前缀层文本，按它也能找到本 PI 号段锁定的格式
            out[inc.head] = _custom_dict(spec_of(v), inc)
    return out


def _adopt(cu: CurrentUser, rule: dict, pi: str, orgs: set[str]) -> None:
    """物料行沿用本 PI 已有的规则版本（own_version）：生成时自动存入的本 PI 自定义规则被别的生产组织的物料行共用时
    改为全局规则（F-08 规则所属组织）；其他规则须能选用。"""
    if rule["factory_code"] is None or orgs <= {rule["factory_code"]}:
        return
    if rule["category_scope"] == PI and rule["category_value"] == pi:
        db.exec("UPDATE sn_rule SET factory_code = NULL WHERE id = %s", rule["id"])
    else:
        check_visible(cu, rule)


#: 示例号用的米数、单位、附件项次（页面不填时）
SAMPLE_LENGTH = "100"
SAMPLE_UNIT = "M"
SAMPLE_ATTACH = "1"


def preview(
    s: SpecIn,
    length: str | None = None,
    unit: str | None = None,
    seq_start: int | None = None,
    grow: bool = False,
    inc_in: dict | None = None,
    pi_in: str | None = None,
    attach: str | None = None,
) -> dict:
    """编辑时的示例号：前 5 个和最大号（米数、单位、附件项次用示例值；
    附件项次为空或不是数字时按示例值 1）、最大流水（规则位数的）。seq_start：从这个流水起
    （自定义规则的起始号），不填从 1 起。grow（上限自动突破）：起始号可超过规则位数（按突破后的位数），
    最大号之后另带突破后的第一个号（最大流水 + 1）。
    inc_in（识别码：inc_start、inc_end、inc_tail，inc_customers 适用客户、inc_pick 改选的已释放号段；s.prefix 为
    前缀层文本）：示例按 pi_in 将取的值（只预显示，不占用）；取不到值（已用完须改前缀、客户不在适用客户里等）时
    inc_error 为原因，示例按起始值。inc 另带 customers（判断用的适用客户）、current（已生效的，前缀还没有规则时为空）、
    free（已释放、可以改选的号段）。"""
    spec = normalize(s)
    inc = None if inc_in is None else _inc_of_custom(inc_in, spec.prefix)
    inc_out = None
    if inc is not None:
        pi = util.trim(pi_in)
        fail = None
        value = inc.start
        customer = _customer(pi) if pi else None
        scope = inc_scope(inc.head, customer, inc_in)
        try:
            if not pi:
                raise biz(ErrorCode.PI_REQUIRED)
            value = inc_pick(pi, inc, customer, scope)
        except BizError as e:
            fail = e
        spec = replace(spec, prefix=inc.prefix(value))
        err = codec.validate(spec)
        if err is not None:
            raise biz(err)
        inc_out = {
            **(_inc_json(inc, None if fail else value) or {}),
            "error": _err_json(fail),
            "customer": customer,
            "customers": list(scope.allowed),
            "current": None if scope.current is None else list(scope.current),
            "free": inc_free(inc, scope.current),
        }
    sample_len = codec.clean_length(length) or SAMPLE_LENGTH
    sample_unit = util.trim(unit) or SAMPLE_UNIT
    sample_attach = util.trim(attach)
    if not sample_attach or not codec.attach_fits(sample_attach, spec):
        sample_attach = SAMPLE_ATTACH
    mx = codec.max_seq(spec)
    first = check_seq_start(seq_start, spec, grow) or 1
    seqs = list(range(first, min(first + 4, mx) + 1)) + ([mx] if mx > first + 4 else [])
    if grow:
        seqs = list(range(first, first + 5)) if first > mx else seqs + [mx + 1]
    seqs = [i for i in seqs if i <= (codec.max_seq_grow(spec) if grow else mx)]

    def text(i: int) -> codec.Spec:
        return codec.widen(spec, codec.seq_width(i, spec)) if grow else spec

    samples = [
        {
            "seq_dec": i,
            "seq_text": codec.encode_seq(i, text(i)),
            "sn": codec.format_sn(i, text(i), sample_len, sample_unit, sample_attach),
        }
        for i in seqs
    ]
    return {
        "max_seq": mx,
        "format": format_text(spec, inc),
        "sample_length": sample_len,
        "sample_unit": sample_unit,
        "sample_attach": sample_attach if spec.with_attach else None,
        "samples": samples,
        "inc": inc_out,
        # 重号风险：与别的前缀互为开头时编辑中即时提示（不拦；2026-12-15 普通前缀之间，2026-12-16 起含识别码号段，
        # 识别码按本 PI 将取的号段的完整前缀算）
        "risks": overlap_risks(
            spec.prefix, spec, util.trim(pi_in) or None, grow=grow, head=None if inc is None else inc.head
        ),
        # 前缀最大号已到这种格式的上限（2026-12-16 同一前缀下各格式共用计数器）：不拦，提示
        "capacity": capacity(spec, grow),
    }


def describe(s: codec.Spec) -> str:
    return (
        f"prefix={s.prefix} suffix={s.suffix} base={s.base} len={s.seq_len} with_length={int(s.with_length)} "
        f"length_pad={s.length_pad} sep_before={s.sep_before} sep_after={s.sep_after} "
        f"with_unit={int(s.with_unit)} charset={s.charset}"
        + (f" with_attach=1 attach_head={s.attach_head} attach_tail={s.attach_tail}" if s.with_attach else "")
    )


# ================================================================== 规则库


def _versions_of(rule_id: int) -> list[dict]:
    return db.all("SELECT * FROM sn_rule_version WHERE rule_id = %s ORDER BY version DESC", rule_id)


def _versions_by_rule(rule_ids: list[int] | None = None) -> dict[int, list[dict]]:
    """各规则的全部版本（新版本在前）；rule_ids = None 为全部规则。"""
    sql, args = "SELECT * FROM sn_rule_version", []
    if rule_ids is not None:
        if not rule_ids:
            return {}
        sql += f" WHERE rule_id IN ({marks(len(rule_ids))})"
        args = rule_ids
    out: dict[int, list[dict]] = {}
    for v in db.all(sql + " ORDER BY rule_id, version DESC", *args):
        out.setdefault(v["rule_id"], []).append(v)
    return out


def _current_of(r: dict, vs: list[dict]) -> dict | None:
    return next((v for v in vs if v["version"] == r["current_version"]), None)


def current_version(r: dict) -> dict | None:
    return db.one("SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = %s", r["id"], r["current_version"])


def _column_by_rule(sql: str, ids: list[int]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    if ids:
        for row in db.all(sql.format(marks(len(ids))), *ids):
            out.setdefault(row["rule_id"], []).append(row["v"])
    return out


def _views(rs: list[dict]) -> list[dict]:
    """规则库列表与详情：每条规则的版本、用过的 PI、PI 绑定（一次取齐，不逐条查）。"""
    ids = [r["id"] for r in rs]
    versions = _versions_by_rule(ids)
    pi_bind = _column_by_rule(
        "SELECT rule_id, pi_no v FROM " + REG_ALL + " b WHERE rule_id IN ({}) ORDER BY pi_no", ids
    )
    seconds = second_prefixes()
    out = []
    for r in rs:
        vs = versions.get(r["id"], [])
        out.append(
            {
                "rule": rule_json(r),
                "current": version_json(_current_of(r, vs), vs),
                "versions": [version_json(v, vs) for v in vs],
                "used": any(v["used"] for v in vs),
                "pis": sorted({v["claimed_pi"] for v in vs if v["claimed_pi"]}),
                "bindings": {"pi": pi_bind.get(r["id"], [])},
                # 前缀用途：2 = 第二 SN 用，1 = 第一 SN（含还没用过的）
                "role": SLOT2 if r["prefix"] in seconds else SLOT1,
            }
        )
    return out


def view(r: dict) -> dict:
    return _views([r])[0]


def _visible_sql(facs: tuple[str, ...] | None) -> tuple[str, list]:
    """授权范围内能看到、能选用的规则：全局规则 + 范围内组织的规则（None = 全部）。"""
    if facs is None:
        return "", []
    fsql, fargs = factories.scope_sql(facs)
    return f" AND (factory_code IS NULL OR (1=1{fsql}))", fargs


def check_visible(cu: CurrentUser, r: dict) -> None:
    """选用规则：全局规则或授权组织的规则。"""
    if r["factory_code"] is not None and not cu.can_read(r["factory_code"]):
        raise biz(ErrorCode.FACTORY_FORBIDDEN, factory=cu.scope_text())


def check_editable(cu: CurrentUser, r: dict) -> None:
    """修改、删除规则：系统管理员不限；普通操作员只能改授权组织的规则，全局规则只能选用。"""
    if cu.is_admin:
        return
    if r["factory_code"] is None:
        raise biz(ErrorCode.RULE_GLOBAL_READONLY, rule_code=r["rule_code"])
    cu.check_write(r["factory_code"])


def _owner(cu: CurrentUser, factory_code: str | None) -> str | None:
    """新建规则的所属组织：系统管理员可不填（全局规则）；普通操作员须是授权组织，只授权一个时可不填。"""
    f = util.trim_or_none(factory_code)
    if f is not None:
        cu.check_write(f)
        return factories.must_get(f)["factory_code"]
    if cu.is_admin:
        return None
    if len(cu.factories) == 1:
        return cu.factories[0]
    raise biz(ErrorCode.RULE_FACTORY_REQUIRED)


def list_rules(
    q: str | None,
    category: str | None = None,
    category_value: str | None = None,
    facs: tuple[str, ...] | None = None,
) -> list[dict]:
    """规则库；facs = 授权范围（None = 全部）：只列全局规则和范围内组织的规则。"""
    sql = "SELECT * FROM sn_rule WHERE 1=1"
    vsql, args = _visible_sql(facs)
    sql += vsql
    if not util.blank(category):
        sql += " AND category_scope = %s"
        args.append(util.trim(category))
    if not util.blank(category_value):
        sql += " AND category_value = %s"
        args.append(util.trim(category_value))
    text = util.trim(q)
    if text:
        like = util.like_any(text)
        sql += (
            " AND (rule_code LIKE %s OR rule_name LIKE %s OR category_value LIKE %s OR id IN "
            "(SELECT rule_id FROM sn_rule_version WHERE claimed_pi LIKE %s))"
        )
        args += [like] * 4
    sql += " ORDER BY category_scope = %s DESC, category_value ASC, rule_code ASC"
    args.append(PI)
    return _views(db.all(sql, *args))


# ================================================================== 规则库按前缀归档


def _seq_text_of(seq: int, spec: codec.Spec) -> str:
    """流水号文本（超出规则位数时按上限自动突破后的位数）；0 为空串。"""
    if seq <= 0:
        return ""
    try:
        return codec.encode_seq(seq, codec.widen(spec, codec.seq_width(seq, spec)))
    except (codec.SeqOverflow, ValueError):
        return str(seq)


def _base_versions(vs: list[dict]) -> list[dict]:
    """一条规则的版本里去掉上限自动突破另出的（同前缀、只有流水位数不同；号挂在它们上，格式按原版本）。"""
    by_id = {v["id"]: v for v in vs}
    return [v for v in vs if not is_grow_version(v, by_id.get(v["derived_from"]))]


def prefix_archive(q: str | None = None, pi: str | None = None, facs: tuple[str, ...] | None = None) -> list[dict]:
    """规则库按前缀归档（只读）：一个前缀一组，组内是用这个前缀的规则，每条规则列出使用它的 PI。
    - 同一前缀下进制、流水位数、字符表锁定（check_prefix），放在组上；米数、单位、后缀在规则上（取该规则在这个前缀上
      最新的版本，不算上限自动突破另出的版本）。一条规则换过前缀时出现在每个用过的前缀下。
    - pis：版本已归属的 PI（生成过号，含共用前缀另出的版本）；selected_pis：已登记这条规则、还没生成的 PI
      （按 resolve 本 PI 将用这个前缀的）。
    - top_seq：前缀最大号（sn_prefix_counter；生成时只增，删前缀最后一段时按现存号退回）；用这个前缀的 PI 接在它之后。
      seq_grow：前缀的自动突破开关。
    facs = 授权范围（None = 全部）：只列全局规则和范围内组织的规则。q 匹配前缀、规则编码、名称、PI；pi 精确筛选。"""
    vsql, args = _visible_sql(facs)
    rs = db.all("SELECT * FROM sn_rule WHERE 1=1" + vsql + " ORDER BY rule_code", *args)
    ids = [r["id"] for r in rs]
    versions = _versions_by_rule(ids)
    picked: dict[int, set[tuple[str, str]]] = {}
    if ids:
        m = marks(len(ids))
        for row in db.all(f"SELECT rule_id, pi_no, prefix FROM {REG_ALL} b WHERE rule_id IN ({m})", *ids):
            picked.setdefault(row["rule_id"], set()).add((row["pi_no"], row["prefix"]))
    groups: dict[str, dict] = {}
    live_memo: dict[str, bool] = {}
    for r in rs:
        vs = versions.get(r["id"], [])
        cur = _current_of(r, vs)
        base = _base_versions(vs)
        # 规则下现在还有号（能否删除，与 delete 同一判断；各前缀走号池前缀索引，同一前缀只查一次）
        rule_live = any(_live(p, live_memo) for p in sorted(_rule_prefixes(r, vs)))
        # 已选未生成的 PI 将用哪个前缀（resolve：已归属本 PI 的版本、首次归属或共用前缀时为当前版本的前缀）
        will: dict[str, set[str]] = {}
        for p, reg_prefix in sorted(picked.get(r["id"], ())):
            try:
                res = _resolve_in(r, vs, p, SRC_LINE, reg_kind(r, reg_prefix))
            except BizError:
                continue
            if res.version is not None and res.version["claimed_pi"] != p:
                will.setdefault(_group_key(res.version), set()).add(p)
        for prefix in dict.fromkeys(_group_key(v) for v in base):
            on = [v for v in base if _group_key(v) == prefix]
            # 同名的普通规则与识别码规则挂在同一条规则下（2026-12-16）：组上的格式按先建的那一种（规则的当前版本），
            # 识别码部分（适用客户、各 PI 的号段）按识别码版本
            plain_on = [v for v in on if v.get("inc_head") is None]
            inc_on = [v for v in on if v.get("inc_head") is not None]
            cur_inc = cur is not None and cur.get("inc_head") is not None
            shown = max((inc_on if cur_inc or not plain_on else plain_on) or on, key=lambda v: v["id"])
            claimed = {v["claimed_pi"] for v in vs if _group_key(v) == prefix and v["claimed_pi"]}
            g = groups.setdefault(
                prefix,
                {
                    "prefix": prefix,
                    "base": shown["base"],
                    "seq_len": shown["seq_len"],
                    "charset": shown["charset"],
                    "rules": [],
                    "pis": set(),
                    "selected_pis": set(),
                    "used": False,
                    "factories": set(),
                    "spec": spec_of(shown),
                    "last_at": shown["created_at"],
                    "inc": None,
                    "mixed": False,
                },
            )
            g["mixed"] = g["mixed"] or bool(plain_on and inc_on)
            inc = inc_of(max(inc_on, key=lambda v: v["id"])) if inc_on else None
            if inc is not None:
                # 识别码前缀：组上为前缀层文本、范围、适用客户与各 PI 的值（每张 PI 一个号段）及号段状态：
                # USED 使用中 / REMOVED 客户已移出、号段上还有号 / RELEASED 已释放（可给别的 PI 改选）
                current = tuple(cust_list(r["inc_customers"]))
                memo: dict[str, bool] = {}
                g["inc"] = {
                    **(_inc_json(inc, None) or {}),
                    "rule_id": r["id"],
                    "customers": list(current),
                    "values": sorted(
                        {
                            (
                                int(v["inc_value"]),
                                v["claimed_pi"],
                                v["prefix"],
                                v["inc_customer"] or "",
                                "RELEASED"
                                if _released(v, current, memo)
                                else ("USED" if (v["inc_customer"] or "") in current else "REMOVED"),
                            )
                            for v in inc_on
                            if v["claimed_pi"] and v["inc_value"] is not None
                        }
                    ),
                }
            g["rules"].append(
                {
                    "rule": rule_json(r),
                    "version": version_json(shown, vs),
                    "current": version_json(cur, vs),
                    # 规则的当前版本已换到别的前缀时为 False（编辑按当前版本）
                    "is_current_prefix": cur is not None and _group_key(cur) == prefix,
                    "used": any(v["used"] for v in vs if _group_key(v) == prefix),
                    "rule_used": any(v["used"] for v in vs),
                    # 规则下现在还有号（含已转到别的 PI 的号）：有号不能删，号全删掉后可删（登记一并解除）
                    "rule_live": rule_live,
                    "pis": sorted(claimed),
                    "selected_pis": sorted(will.get(prefix, set()) - claimed),
                    "bindings": {"pi": sorted({p for p, _ in picked.get(r["id"], set())})},
                    # 规则在这个前缀上的版本（内部用：算模板序号后去掉，见下面 tpl）
                    "_shown": shown,
                }
            )
            g["pis"] |= claimed
            g["selected_pis"] |= will.get(prefix, set())
            g["used"] = g["used"] or g["rules"][-1]["used"]
            g["factories"].add(r["factory_code"])
            g["last_at"] = max(g["last_at"], max(v["updated_at"] for v in on))
    text = util.trim(q)
    want = util.trim(pi)
    out = []
    for g in groups.values():
        g["selected_pis"] -= g["pis"]
        names = [g["prefix"], *g["pis"], *g["selected_pis"]]
        for x in g["rules"]:
            names += [x["rule"]["rule_code"], x["rule"]["rule_name"]]
        if text and not any(text.lower() in (n or "").lower() for n in names):
            continue
        if want and want not in g["pis"] and want not in g["selected_pis"]:
            continue
        out.append(g)
    counters: dict[str, dict] = {}
    names_ = sorted(g["prefix"] for g in out)
    if names_:
        counters = {
            row["prefix"]: row
            for row in db.all(
                f"SELECT prefix, last_seq_dec, seq_grow FROM sn_prefix_counter WHERE prefix IN ({marks(len(names_))})",
                *names_,
            )
        }
    res = []
    seconds = second_prefixes()
    risky = _archive_risks(
        [g["prefix"] for g in groups.values()],
        {g["prefix"] for g in groups.values() if g["inc"] is not None},
        {g["prefix"] for g in groups.values() if g["mixed"]},
    )
    # 同一前缀下在用的流水格式（2026-12-16 可以有几种，共用流水计数器）
    fmts = formats_of([g["prefix"] for g in out if g["inc"] is None])
    for g in sorted(out, key=lambda x: (x["last_at"], x["prefix"]), reverse=True):
        c = counters.get(g["prefix"])
        top = 0 if c is None else int(c["last_seq_dec"] or 0)
        spec = g["spec"]
        fm = fmts.get(g["prefix"], {}) if g["inc"] is None else {}
        grow_on = True if c is None else bool(c["seq_grow"])
        # 模板（2026-12-17）：同一前缀下有几种流水格式时，各规则属于第几种（与 formats 的先后相同，从 1 起；
        # 按最早的版本排，见 formats_of）；只有一种格式时为 None
        keys = list(fm)
        for x in g["rules"]:
            sv = x.pop("_shown", None)
            x["tpl"] = _tpl_of(keys, version_serial(sv)) if len(keys) > 1 and sv is not None else None
        res.append(
            {
                "prefix": g["prefix"],
                "base": g["base"],
                "seq_len": g["seq_len"],
                "charset": g["charset"],
                "rules": g["rules"],
                "pis": sorted(g["pis"]),
                "selected_pis": sorted(g["selected_pis"]),
                "used": g["used"],
                # None = 全局规则
                "factories": sorted(g["factories"], key=lambda f: (f is not None, f or "")),
                "top_seq": top,
                "top_text": _seq_text_of(top, spec),
                # 流水上限自动突破（按前缀；前缀还没登记时默认开启）
                "seq_grow": True if c is None else bool(c["seq_grow"]),
                # 前缀用途：2 = 第二 SN 用，1 = 第一 SN（含还没用过的）
                "role": SLOT2 if g["prefix"] in seconds else SLOT1,
                # 重号风险（2026-12-15）：与这些前缀互为开头、可能编出相同的号（不拦，生成时逐号查重）；2026-12-16 起
                # 含识别码前缀层，同名的普通与识别码挂在同一条规则下、可能重号时含它自己
                # 2026-12-16 起同一前缀下几种流水格式可能编出相同的号时也含它自己
                "dup_risk": sorted(
                    set(risky.get(g["prefix"], ())) | ({g["prefix"]} if formats_risky(fm, grow_on) else set())
                ),
                # 同一前缀下在用的流水格式（2026-12-16，共用流水计数器）：[{base, seq_len, charset, pis, used}]，
                # 只有一种时与 base、seq_len、charset 相同
                "formats": [
                    {
                        "base": k[0],
                        "seq_len": k[1],
                        "charset": k[2],
                        "pis": sorted(e["pis"]),
                        "used": e["used"],
                    }
                    for k, e in fm.items()
                ],
                # 同名的普通规则与识别码规则挂在同一条规则下（2026-12-16）
                "mixed": g["mixed"],
                # 识别码前缀：{head, start, end, width, rule_id, customers,
                #   values: [{value, text, pi_no, prefix, customer, status}]}；
                # 各 PI 的号段各自排号（最大号、自动突破按各号段），组上不给 top_seq
                "inc": None
                if g["inc"] is None
                else {
                    **g["inc"],
                    "values": [
                        {
                            "value": v,
                            "text": str(v).zfill(g["inc"]["width"]),
                            "pi_no": p,
                            "prefix": x,
                            "customer": c,
                            "status": st,
                        }
                        for v, p, x, c, st in g["inc"]["values"]
                    ],
                },
            }
        )
    return res


def _archive_risks(
    prefixes: list[str], inc_heads: set[str] | None = None, mixed: set[str] | None = None
) -> dict[str, set[str]]:
    """规则库前缀卡片的重号风险：各组前缀（普通前缀，或识别码前缀层 inc_heads）与哪些别的组前缀互为开头、可能编出
    相同的号（按 _archive_safe，不算已废弃的；号长是否对得上不在卡片上细分，选规则时按本次格式另行提示）。
    mixed：同名的普通规则与识别码规则挂在同一条规则下的组，两部分可能编出相同的号时也标上（含它自己）。
    先在内存里找互为开头的前缀对，只对找到的对查库。"""
    names = set(prefixes)
    incs = inc_heads or set()
    mixed = mixed or set()
    out: dict[str, set[str]] = {}
    memo: dict[str, bool] = {}

    def gone(p: str) -> bool:
        if p not in memo:
            plain_gone = p in incs and p not in mixed or prefix_abandoned(p)
            memo[p] = plain_gone and (p not in incs or inc_head_abandoned(p))
        return memo[p]

    for p in sorted(names):
        for h in _heads(p):
            if h not in names or _archive_safe(p, h, h in incs, h in mixed) or gone(p) or gone(h):
                continue
            out.setdefault(p, set()).add(h)
            out.setdefault(h, set()).add(p)
    for p in sorted(mixed & names):
        # 识别码值是数字：普通前缀下紧跟的第一个字符可能是数字时，两部分可能编出相同的号
        specs = [spec_of(v) for v in db.all("SELECT * FROM sn_rule_version WHERE prefix = %s", p)]
        if not gone(p) and any(set(codec.lead_chars(x)) & set(_DIGITS) for x in specs):
            out.setdefault(p, set()).add(p)
    return out


_DIGITS = "0123456789"


def _archive_safe(long_: str, short: str, short_inc: bool, short_mixed: bool) -> bool:
    """规则库卡片：组前缀 long_ 以 short 开头时两组能否共存（编不出相同的号）。short 是识别码前缀层时，它之后紧跟的是
    识别码（数字）：long_ 多出部分以数字开头即可能重号；是同名混挂的组时普通部分另按 _overlap_safe 判断。"""
    extra = long_[len(short) :]
    if short_inc and extra[:1] in tuple(_DIGITS):
        return False
    if short_inc and not short_mixed:
        return True
    return _overlap_safe(long_, short, None, None)


def _group_key(v: dict) -> str:
    """规则库按前缀归档的组：带识别码的版本按前缀层文本（ABC0、ABC1… 都在 ABC 下），其余按前缀。"""
    return v["inc_head"] if v.get("inc_head") is not None else v["prefix"]


def prefix_usage(prefix_in: str | None, facs: tuple[str, ...] | None = None) -> dict:
    """前缀详情：用这个前缀的各 PI 占的流水（号池里流水归属该 PI、挂在这个前缀的版本上的号：最小、最大流水与枚数，
    含已转出的）、PI 自己生成的最大号与前缀最大号。前缀须有授权范围内能看到的规则。"""
    prefix = util.trim(prefix_in)
    vsql, args = _visible_sql(facs)
    # 自增前缀（前缀层文本）：组内是各 PI 的号段（ABC0、ABC1…），按 inc_head 取；同名的普通前缀与识别码前缀层挂在
    # 同一条规则下时（2026-12-16）两部分都列出（同 prefix_archive 的组）
    is_inc = bool(prefix) and db.exists("SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE inc_head = %s)", prefix)
    mixed = is_inc and db.exists(
        "SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE prefix = %s AND inc_head IS NULL)", prefix
    )
    cond = "v.inc_head = %s" if is_inc else "v.prefix = %s"
    cargs = [prefix]
    if mixed:
        cond = f"({cond} OR (v.prefix = %s AND v.inc_head IS NULL))"
        cargs.append(prefix)
    vs = db.all(
        f"SELECT v.* FROM sn_rule_version v JOIN sn_rule r ON r.id = v.rule_id WHERE {cond}" + vsql,
        *cargs,
        *args,
    )
    if not prefix or not vs:
        raise biz(ErrorCode.RULE_NOT_FOUND)
    every = db.all(f"SELECT * FROM sn_rule_version v WHERE {cond} ORDER BY id", *cargs)
    base = next((v for v in _base_versions(every)), every[0])
    spec = spec_of(base)
    codes = {
        row["id"]: row["rule_code"]
        for row in db.all(
            f"SELECT id, rule_code FROM sn_rule WHERE id IN ({marks(len({v['rule_id'] for v in every}))})",
            *sorted({v["rule_id"] for v in every}),
        )
    }
    pis = sorted({v["claimed_pi"] for v in every if v["claimed_pi"]})
    role = SLOT2 if prefix in second_prefixes() else SLOT1
    items = "sn_item_sub" if role == SLOT2 else "sn_item"
    out = []
    if pis:
        vids = [v["id"] for v in every]
        m = marks(len(pis))
        used = {
            row["seq_pi_no"]: row
            for row in db.all(
                "SELECT seq_pi_no, MIN(seq_dec) lo, MAX(seq_dec) hi, COUNT(*) n, MIN(created_at) first_at "
                f"FROM {items} WHERE seq_pi_no IN ({m}) AND rule_version_id IN ({marks(len(vids))}) GROUP BY seq_pi_no",
                *pis,
                *vids,
            )
        }
        for p in pis:
            u = used.get(p)
            lo, hi, n = (int(u["lo"]), int(u["hi"]), int(u["n"])) if u else (0, 0, 0)
            # PI 在这个前缀（第二 SN 前缀按第二 SN）下自己生成到的最大号 = 上面的最大流水。
            # 不取 sn_pi_counter / pi_top_seq：那是整张 PI 的，按单据选规则后一张 PI 可用几个前缀，第一、第二 SN
            # 也各有前缀，混在一起会把别的前缀的大流水显示到这里
            top = hi
            mine = next((v for v in every if v["claimed_pi"] == p), None)
            # 同名混挂时普通与识别码的流水格式可能不同：按本 PI 自己的版本显示
            sp = spec_of(mine) if mixed and mine is not None else spec
            out.append(
                {
                    "pi_no": p,
                    # 自增前缀：本 PI 的号段（完整前缀）与自增值
                    "seq_prefix": None if mine is None else mine["prefix"],
                    "inc_value": None if mine is None else mine.get("inc_value"),
                    "rules": sorted({codes.get(v["rule_id"], "") for v in every if v["claimed_pi"] == p}),
                    "min_seq": lo,
                    "max_seq": hi,
                    "qty": n,
                    "min_text": _seq_text_of(lo, sp),
                    "max_text": _seq_text_of(hi, sp),
                    # 最小到最大流水之间有没有号的流水（删号、跳号、别的 PI 占用）
                    "has_gap": n > 0 and hi - lo + 1 > n,
                    "top_seq": top,
                    # 使用日期（2026-12-17）：本 PI 在这个前缀下首次生成号的时间（号池里最早的号；还没生成过号的为空）
                    "first_at": util.fmt(u["first_at"]) if u else None,
                }
            )
        out.sort(key=lambda x: (x["min_seq"] == 0, x["min_seq"], x["pi_no"]))
    return {
        # 各规则在这个前缀下的开始 SN、当前最大 SN（见 _rule_sn_range）
        "rule_sns": _rule_sn_range(every, items, "sn2" if role == SLOT2 else "sn"),
        "prefix": prefix,
        "base": spec.base,
        "seq_len": spec.seq_len,
        "charset": spec.charset,
        "pis": out,
        # 前缀最大号（删前缀最后一段时按现存号退回）与自动突破开关
        "top_seq": prefix_last(prefix),
        "top_text": _seq_text_of(prefix_last(prefix), spec),
        "seq_grow": prefix_grow(prefix),
        "inc": _inc_json(inc_of(next(v for v in every if v.get("inc_head") is not None)), None) if is_inc else None,
        # 同名的普通前缀与识别码前缀层挂在同一条规则下（2026-12-16）
        "mixed": mixed,
        "role": role,
        # 重号记录（2026-12-17）：这个前缀生成时遇到并跳过的重号号段（见 _dup_records），新的在前
        **_dup_records({v["prefix"] for v in every}, pis, [] if is_inc else list(formats_of([prefix]).get(prefix, {}))),
    }


#: 前缀详情最多列出几段重号记录
DUP_RECORD_MAX = 200
#: 生成任务计划（plan_json）里重号汇总的开头（json.dumps 用紧凑分隔符，见 generate.generate）：先在库里按它粗筛，
#: 跳过没有重号（qty 为 0）的任务，余下的再逐个解析
_DUP_MARK = '"dup":{"qty":'


def _tpl_of(keys: list, key: tuple) -> int | None:
    """模板序号：流水格式在前缀各格式（formats_of 的先后）里排第几，从 1 起；不在其中为 None。"""
    return keys.index(key) + 1 if key in keys else None


def _dup_records(prefixes: set[str], pis: list[str], tpl_keys: list | None = None) -> dict:
    """前缀详情的重号记录（2026-12-17）：用这个前缀的 PI 生成成功的任务里，计划带的重号汇总（预演逐号查重、用户确认
    跳过的号段，见 generate._dup_summary）中落在这个前缀上的号段（第一 SN 段按计划的 prefix，第二 SN 段按 sub.prefix；
    识别码前缀层按组内各号段前缀）。只读已有的生成任务，不另建表、不改生成；每次生成的号段本来最多记 100 段
    （generate.DUP_LIST_MAX），超出的那次生成标 truncated。返回 dup_records（最多 DUP_RECORD_MAX 段，新的在前）、
    dup_record_total（合计段数，含没列出的）与 dup_record_qty（合计跳过的件数）。
    各段另带 hit_prefix：对方那个号的前缀（见 _hit_prefixes）。
    tpl_keys：前缀有几种流水格式时各格式（formats_of 的先后），各段另带 own_tpl（本方的号是第几个模板，按计划里该物料行
    的规则版本）；只有一种格式时为 None。"""
    out: list[dict] = []
    total = qty = 0
    if prefixes and pis:
        rows = db.all(
            "SELECT id, gen_batch, pi_no, created_by, created_at, finished_at, plan_json FROM sn_gen_job "
            f"WHERE pi_no IN ({marks(len(pis))}) AND status = 'SUCCESS' AND LOCATE(%s, plan_json) > 0 "
            "AND LOCATE(%s, plan_json) = 0 ORDER BY id DESC",
            *pis,
            _DUP_MARK,
            _DUP_MARK + "0,",
        )
        for j in rows:
            plan = json.loads(j["plan_json"])
            segs, truncated = dup_segments_of(plan, prefixes)
            # 本方的号挂的规则版本：计划里该物料行（第二 SN 按 sub）的 version_id
            vid_of = {
                (x["bill_no"], x["seq"]): (x.get("version_id"), (x.get("sub") or {}).get("version_id"))
                for x in plan.get("items") or []
            }
            total += len(segs)
            qty += sum(int(g["qty"]) for g in segs)
            for g in segs:
                if len(out) < DUP_RECORD_MAX:
                    vids = vid_of.get((g.get("bill_no"), g.get("line_seq"))) or (None, None)
                    out.append(
                        {
                            **g,
                            "_own_vid": vids[1] if int(g.get("slot") or 1) == 2 else vids[0],
                            "job_id": j["id"],
                            "gen_batch": j["gen_batch"],
                            "pi_no": j["pi_no"],
                            "created_by": j["created_by"],
                            "at": util.fmt(j["finished_at"] or j["created_at"]),
                            "truncated": truncated,
                        }
                    )
    prefix_of = _hit_prefixes(out)
    for g in out:
        g["hit_prefix"] = prefix_of.get((int(g.get("hit_slot") or 1), g["start_sn"]))
    keys = tpl_keys or []
    serial: dict[int, tuple] = {}
    if len(keys) > 1:
        ids = sorted({g["_own_vid"] for g in out if g["_own_vid"]})
        if ids:
            for v in db.all(f"SELECT * FROM sn_rule_version WHERE id IN ({marks(len(ids))})", *ids):
                serial[v["id"]] = version_serial(v)
    for g in out:
        own = g.pop("_own_vid")
        g["own_tpl"] = _tpl_of(keys, serial[own]) if own in serial else None
    return {"dup_records": out, "dup_record_total": total, "dup_record_qty": qty}


def _hit_prefixes(segs: list[dict]) -> dict[tuple[int, str], str]:
    """重号号段对方那个号的前缀：重号即对方有同一个号，按号段的第一个号（start_sn）到号池里对方那个 SN 位
    （hit_slot：1 = sn_item.sn，2 = sn_item_sub.sn2，都有唯一索引）取。
    生成的号：规则前缀（seq_prefix，带识别码的为完整号段前缀）。
    导入的号（第一 SN）：号池 seq_dec 为导入记录 id，取导入记录的流水号（serial_text），SN 里流水号之前的部分即前缀。
    导入的第二 SN 没有流水号、对方的号后来删了的，取不到（不在返回里）。"""
    want: dict[int, set[str]] = {1: set(), 2: set()}
    imp: set[str] = set()
    for g in segs:
        slot2 = int(g.get("hit_slot") or 1) == 2
        if g.get("hit_origin") != util.ORIGIN_IMPORT:
            want[2 if slot2 else 1].add(g["start_sn"])
        elif not slot2:
            imp.add(g["start_sn"])
    out: dict[tuple[int, str], str] = {}
    for slot, table, col in ((1, "sn_item", "sn"), (2, "sn_item_sub", "sn2")):
        sns = sorted(want[slot])
        if not sns:
            continue
        for row in db.all(
            f"SELECT {col} sn, seq_prefix FROM {table} WHERE {col} IN ({marks(len(sns))}) AND seq_prefix IS NOT NULL",
            *sns,
        ):
            if row["seq_prefix"]:
                out[(slot, row["sn"])] = row["seq_prefix"]
    if imp:
        sns = sorted(imp)
        for row in db.all(
            "SELECT i.sn, m.serial_text FROM sn_item i JOIN sn_import_item m ON m.id = i.seq_dec "
            f"WHERE i.sn IN ({marks(len(sns))}) AND i.origin = 'IMPORT'",
            *sns,
        ):
            p = import_prefix(row["sn"], row["serial_text"])
            if p:
                out[(1, row["sn"])] = p
    return out


def import_prefix(sn: str, serial: str) -> str | None:
    """导入的号的前缀：SN 里最后一次出现流水号之前的部分（之后为后缀）；SN 里没有流水号或流水号在最前时为 None。"""
    k = sn.rfind(serial) if serial else -1
    return sn[:k] if k > 0 else None


def dup_segments_of(plan: dict, prefixes: set[str]) -> tuple[list[dict], bool]:
    """一次生成的计划里落在 prefixes 上的重号号段（slot 1 按计划的 prefix，slot 2 按 sub.prefix）与这次是否只记了前
    100 段（truncated）。没有重号时为空。"""
    dup = plan.get("dup") or {}
    if not dup.get("qty"):
        return [], False
    own = {1: plan.get("prefix"), 2: (plan.get("sub") or {}).get("prefix")}
    segs = [g for g in dup.get("segments") or [] if own.get(int(g.get("slot") or 1)) in prefixes]
    return segs, bool(dup.get("truncated")) and bool(segs)


def _rule_sn_range(every: list[dict], items: str, col: str) -> list[dict]:
    """前缀详情里各规则的开始 SN、当前最大 SN：号池里挂在这条规则（这个前缀上的各版本）上的号，流水最小、最大的
    那两枚。还没有号时 max_sn 为空，start_sn 为按规则在这个前缀上最新的版本从流水 1 起的示例号（米数、单位用示例值），
    start_sample 为 True。只查当前这一个前缀（按前缀 + 流水的索引）。"""
    by_rule: dict[int, list[dict]] = {}
    for v in every:
        by_rule.setdefault(v["rule_id"], []).append(v)
    got: dict[int, list] = {}
    prefixes = sorted({v["prefix"] for v in every})
    if prefixes:
        vids = [v["id"] for v in every]
        rows = db.all(
            f"SELECT rule_version_id vid, seq_prefix, MIN(seq_dec) lo, MAX(seq_dec) hi FROM {items} "
            f"WHERE seq_prefix IN ({marks(len(prefixes))}) AND rule_version_id IN ({marks(len(every))}) "
            "GROUP BY rule_version_id, seq_prefix",
            *prefixes,
            *vids,
        )
        rid_of = {v["id"]: v["rule_id"] for v in every}
        for r in rows:
            cur = got.setdefault(rid_of[r["vid"]], [None, None])
            if cur[0] is None or r["lo"] < cur[0][1]:
                cur[0] = (r["seq_prefix"], int(r["lo"]))
            if cur[1] is None or r["hi"] > cur[1][1]:
                cur[1] = (r["seq_prefix"], int(r["hi"]))
    keys = sorted({k for lo_hi in got.values() for k in lo_hi})
    sns: dict[tuple[str, int], str] = {}
    if keys:
        cond = " OR ".join(["(seq_prefix = %s AND seq_dec = %s)"] * len(keys))
        for r in db.all(
            f"SELECT seq_prefix, seq_dec, {col} AS sn FROM {items} WHERE {cond}", *[x for k in keys for x in k]
        ):
            sns[(r["seq_prefix"], int(r["seq_dec"]))] = r["sn"]
    out = []
    for rid, vs in by_rule.items():
        lo, hi = got.get(rid, (None, None))
        start = sns.get(lo) if lo else None
        sample = start is None
        if sample:
            v = max(_base_versions(vs) or vs, key=lambda x: x["id"])
            try:
                start = codec.format_sn(1, spec_of(v), SAMPLE_LENGTH, SAMPLE_UNIT, SAMPLE_ATTACH)
            except (codec.SeqOverflow, ValueError):
                start = None
        out.append({"rule_id": rid, "start_sn": start, "start_sample": sample, "max_sn": sns.get(hi) if hi else None})
    return out


def get_rule(rule_id: int | None, lock: bool = False) -> dict:
    r = (
        None
        if rule_id is None
        else db.one("SELECT * FROM sn_rule WHERE id = %s" + (" FOR UPDATE" if lock else ""), rule_id)
    )
    if r is None:
        raise biz(ErrorCode.RULE_NOT_FOUND)
    return r


def _check_category(category: str | None, value: str | None) -> tuple[str, str]:
    """规则只绑定 PI：分类不填按 PI，填了只能是 PI；PI 必填，不超过 64 位。"""
    cs = util.trim(category) or PI
    if cs != PI:
        raise biz(ErrorCode.RULE_CATEGORY_INVALID)
    cv = util.trim(value)
    if not cv or len(cv) > 64:
        raise biz(ErrorCode.RULE_CATEGORY_REQUIRED)
    return cs, cv


def _insert_version(
    cu: CurrentUser,
    rule_id: int,
    version: int,
    spec: codec.Spec,
    now,
    *,
    used=False,
    claimed_pi=None,
    derived_from=None,
    inc: Inc | None = None,
    inc_value: int | None = None,
    inc_customer: str | None = None,
) -> int:
    """inc：带识别码的版本（spec.prefix 为完整的「前缀 + 自增值 + 固定字符」，inc_value 为取到的值）。"""
    return db.insert(
        "INSERT INTO sn_rule_version(rule_id, version, prefix, suffix, base, seq_len, charset, with_length, "
        "length_pad, length_sep_before, length_sep_after, with_unit, with_attach, attach_head, attach_tail, used, "
        "claimed_pi, derived_from, inc_head, inc_tail, inc_start, inc_end, inc_value, inc_customer, created_by, "
        "created_at, updated_at) VALUES (" + ",".join(["%s"] * 27) + ")",
        rule_id,
        version,
        spec.prefix,
        spec.suffix,
        spec.base,
        spec.seq_len,
        spec.charset,
        1 if spec.with_length else 0,
        spec.length_pad,
        spec.sep_before,
        spec.sep_after,
        1 if spec.with_unit else 0,
        1 if spec.with_attach else 0,
        spec.attach_head,
        spec.attach_tail,
        1 if used else 0,
        claimed_pi,
        derived_from,
        None if inc is None else inc.head,
        "" if inc is None else inc.tail,
        None if inc is None else inc.start,
        None if inc is None else inc.end,
        None if inc is None else inc_value,
        None if inc is None else inc_customer,
        cu.emp_no,
        now,
        now,
    )


def _insert_rule(
    cu: CurrentUser,
    code: str,
    name: str,
    spec: codec.Spec,
    cat: tuple[str, str],
    note: str = "",
    claimed_pi: str | None = None,
    factory: str | None = None,
    inc: Inc | None = None,
    inc_value: int | None = None,
    inc_customer: str | None = None,
) -> int:
    now = util.now()
    rid = db.insert(
        "INSERT INTO sn_rule(rule_code, rule_name, prefix, category_scope, category_value, factory_code, "
        "current_version, created_by, created_at, updated_by, updated_at) VALUES (%s,%s,%s,%s,%s,%s,1,%s,%s,%s,%s)",
        code,
        name,
        spec.prefix if inc is None else inc.head,
        cat[0],
        cat[1],
        factory,
        cu.emp_no,
        now,
        cu.emp_no,
        now,
    )
    _insert_version(
        cu,
        rid,
        1,
        spec,
        now,
        used=claimed_pi is not None,
        claimed_pi=claimed_pi,
        inc=inc,
        inc_value=inc_value,
        inc_customer=inc_customer,
    )
    audit.record(
        cu,
        audit.entry(audit.RULE_CREATE)
        .pi(cat[1] if cat[0] == PI else claimed_pi)
        .customer(cat[1] if cat[0] == CUSTOMER else None)
        .factory(factory)
        .info(f"{code} v1 {describe(spec)}{note}"),
    )
    return rid


def create(
    cu: CurrentUser,
    code: str | None,
    name: str | None,
    s: SpecIn,
    category=None,
    category_value=None,
    factory_code: str | None = None,
) -> dict:
    """新建规则：PI（category_value）选填；factory_code = 所属生产组织（系统管理员可不填 = 全局规则，
    普通操作员须是授权组织）。"""
    with db.tx():
        owner = _owner(cu, factory_code)
        c = util.trim(code)
        if not _CODE.match(c):
            raise biz(ErrorCode.RULE_CODE_INVALID)
        # 页面只用规则编码：名称不填时与编码相同
        n = util.trim(name) or c
        if len(n) > 128:
            raise biz(ErrorCode.RULE_NAME_REQUIRED)
        # PI 选填（一条规则可给多张 PI 用，用在哪些 PI 由生成页选规则决定）：不填为未分类；
        # 填了仍记为 PI 分类（只用于推荐）
        cat = (
            (NONE, "")
            if util.blank(category) and util.blank(category_value)
            else _check_category(category, category_value)
        )
        spec = normalize(s)
        check_prefix(spec.prefix, spec=spec)
        if db.exists("SELECT EXISTS(SELECT 1 FROM sn_rule WHERE rule_code = %s)", c):
            raise biz(ErrorCode.RULE_CODE_EXISTS, rule_code=c)
        rid = _insert_rule(cu, c, n, spec, cat, factory=owner)
        out = view(get_rule(rid))
        # 重号风险（2026-12-15）：与别的普通前缀互为开头时不拦，页面提示
        out["risks"] = overlap_risks(spec.prefix, spec)
        return out


def _next_version(rule_id: int) -> int:
    """规则的下一个版本号（调用方已锁住规则行，各处另出版本都先锁规则行，按先后排队）：取本事务所见与最新已提交的
    较大者（长事务的快照可能早于别的 PI 另出版本的提交）。"""
    sql = "SELECT COALESCE(MAX(version), 0) FROM sn_rule_version WHERE rule_id = %s"
    mine = int(db.scalar(sql, rule_id))
    if db.tx_local() is None:
        return mine + 1
    with db.new_tx():
        latest = int(db.scalar(sql, rule_id))
    return max(mine, latest) + 1


def update(cu: CurrentUser, rule_id: int, name: str | None, s: SpecIn, category=None, category_value=None) -> dict:
    """结果：UPDATED 就地修改（规则从没生成过号）/ NEW_VERSION 另出一版作为当前版本（生成过号后改米数、单位、后缀；
    只影响之后新选它的 PI，已有自己版本的 PI 不变）/ RENAMED / RECATEGORIZED（改 PI）/ UNCHANGED。
    一个前缀一条规则：生成过号的规则不能改前缀、进制、流水位数、字符表（RULE_USED_FORMAT_LOCKED，须新建规则）。
    分类与 PI 都不传则不变（早先未分类 / 客户分类的规则原样保留）。"""
    with db.tx():
        r = get_rule(rule_id, lock=True)
        check_editable(cu, r)
        # 页面只用规则编码：名称不传时不变
        n = util.trim(name) or r["rule_name"]
        if len(n) > 128:
            raise biz(ErrorCode.RULE_NAME_REQUIRED)
        cur = db.one(
            "SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = %s FOR UPDATE",
            r["id"],
            r["current_version"],
        )
        spec = normalize(s)
        cs, cv = (
            (r["category_scope"], r["category_value"])
            if category is None and category_value is None
            else _check_category(category, category_value)
        )
        before = spec_of(cur)
        action = "UNCHANGED"
        version = r["current_version"]
        now = util.now()
        if spec != before and db.exists(
            "SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE rule_id = %s AND inc_head IS NOT NULL)", r["id"]
        ):
            # 带识别码的规则：规则库只展示，编码格式在生成页「选规则」里改（改前缀即另一条规则）
            raise biz(ErrorCode.RULE_INC_READONLY, rule_code=r["rule_code"])
        used = db.exists("SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE rule_id = %s AND used = 1)", r["id"])
        if spec != before:
            # 生成过号：前缀、流水格式锁定（一个前缀一条规则，要换须新建规则）
            if used and (spec.prefix != before.prefix or not same_seq_format(spec, before)):
                raise biz(ErrorCode.RULE_USED_FORMAT_LOCKED, rule_code=r["rule_code"])
            if cur["used"] or cur["claimed_pi"] is not None:
                # 当前版本已用于生成（或已归属 PI）：改米数、单位、后缀另出一版作为当前版本，尚未归属
                # （之后新选它的 PI 首次生成时归属；已有自己版本的 PI 不变）
                locks.hold_prefix(spec.prefix)
                version = _next_version(r["id"])
                _insert_version(cu, r["id"], version, spec, now, derived_from=cur["id"])
                action = "NEW_VERSION"
                audit.record(
                    cu,
                    audit.entry(audit.RULE_VERSION).info(
                        f"{r['rule_code']} v{version} {describe(spec)} (was {describe(before)})"
                    ),
                )
            else:
                if spec.prefix != before.prefix or not same_seq_format(spec, before):
                    check_prefix(spec.prefix, cur["id"], spec, cur["claimed_pi"])
                if spec.prefix != before.prefix:
                    db.exec("UPDATE sn_rule SET prefix = %s WHERE id = %s", spec.prefix, r["id"])
                db.exec(
                    "UPDATE sn_rule_version SET prefix = %s, suffix = %s, base = %s, seq_len = %s, charset = %s, "
                    "with_length = %s, length_pad = %s, length_sep_before = %s, length_sep_after = %s, "
                    "with_unit = %s, with_attach = %s, attach_head = %s, attach_tail = %s, updated_at = %s "
                    "WHERE id = %s",
                    spec.prefix,
                    spec.suffix,
                    spec.base,
                    spec.seq_len,
                    spec.charset,
                    1 if spec.with_length else 0,
                    spec.length_pad,
                    spec.sep_before,
                    spec.sep_after,
                    1 if spec.with_unit else 0,
                    1 if spec.with_attach else 0,
                    spec.attach_head,
                    spec.attach_tail,
                    now,
                    cur["id"],
                )
                _forget(cur["id"])
                action = "UPDATED"
                audit.record(
                    cu,
                    audit.entry(audit.RULE_UPDATE).info(
                        f"{r['rule_code']} v{cur['version']} {describe(spec)} (was {describe(before)})"
                    ),
                )
        if (cs, cv) != (r["category_scope"], r["category_value"]):
            audit.record(
                cu,
                audit.entry(audit.RULE_CATEGORY)
                .pi(cv if cs == PI else None)
                .customer(cv if cs == CUSTOMER else None)
                .info(f"{r['rule_code']} {r['category_scope']}:{r['category_value']} -> {cs}:{cv}"),
            )
            action = "RECATEGORIZED" if action == "UNCHANGED" else action
        if n != r["rule_name"]:
            audit.record(cu, audit.entry(audit.RULE_RENAME).info(f"{r['rule_code']} {r['rule_name']} -> {n}"))
            action = "RENAMED" if action == "UNCHANGED" else action
        db.exec(
            "UPDATE sn_rule SET rule_name = %s, category_scope = %s, category_value = %s, current_version = %s, "
            "updated_by = %s, updated_at = %s WHERE id = %s",
            n,
            cs,
            cv,
            version,
            cu.emp_no,
            now,
            r["id"],
        )
        # 重号风险（2026-12-15）：前缀或格式改了时按新的提示（与别的普通前缀互为开头不拦）
        risks = (
            []
            if spec.prefix == before.prefix and same_seq_format(spec, before)
            else overlap_risks(spec.prefix, spec, exclude_version=cur["id"])
        )
        return {"action": action, "rule": view(get_rule(r["id"])), "risks": risks}


#: 登记了规则的四张登记表（第一 / 第二 SN 的 PI 默认规则与单据规则）及留痕用的名称
_REG_TABLES = (
    ("sn_pi_rule", "PI 默认规则"),
    ("sn_bill_rule", "单据规则"),
    ("sn_pi_rule2", "第二 SN PI 默认规则"),
    ("sn_bill_rule2", "第二 SN 单据规则"),
)


def _rule_prefixes(r: dict, vs: list[dict]) -> set[str]:
    """规则用过的全部前缀：规则前缀（带识别码的为前缀层文本）与各版本的完整前缀（含识别码号段、上限自动突破的版本）。"""
    return {r["prefix"]} | {v["prefix"] for v in vs}


def _live_prefix(prefixes: set[str]) -> str | None:
    """这些前缀里现在还有号（号池第一 SN 或第二 SN，不论号已转到哪张 PI）的第一个；都没有号为 None。"""
    memo: dict[str, bool] = {}
    return next((p for p in sorted(prefixes) if _live(p, memo)), None)


def _rule_pis(rule_id: int, vs: list[dict]) -> set[str]:
    """跟这条规则有关的 PI：登记了它的（PI 默认规则、单据规则，第一 / 第二 SN）与版本归属的。"""
    pis = set(db.column(f"SELECT DISTINCT pi_no FROM {REG_ALL} b WHERE rule_id = %s", rule_id))
    return pis | {v["claimed_pi"] for v in vs if v["claimed_pi"]}


def delete(cu: CurrentUser, rule_id: int) -> dict:
    """删除规则（连同全部版本）：规则下现在没有号就能删——规则用过的各前缀（_rule_prefixes）上号池第一 SN、第二 SN
    都没有号（不论号已转到哪张 PI），否则 RULE_IN_USE。生成过号、号又全删掉的规则也能删（版本的 used 只管改格式时
    要不要另出一版，不管删除）；规则下已删号的存档（sn_item_deleted / sn_item_sub_deleted）不动。
    登记了这条规则的 PI 默认规则、单据规则（第一 / 第二 SN）一并解除（同 unbind_pi：这些 PI / 单据回到没选规则，
    须重新选规则；登记了别的规则或自定义规则的不动）。普通操作员只能删授权组织的规则，且须对受影响 PI 的全部单据的
    生产组织都有授权（同 unbind_pi）。前缀最大号、前缀用途登记（sn_prefix_counter / sn_prefix_role）不动。
    锁：先按事务外看到的登记与版本归属拿这些 PI 的 PI 操作锁（同 unbind_pi，与生成、选规则、删号串行；PI 正忙时报
    PI_BUSY），事务内先拿规则各前缀的前缀锁、再锁规则行（与生成同序；同前缀别的 PI 用自定义规则生成成功时会归到
    这条规则下），锁住后按最新已提交的数据再判断一次；其间有新的 PI 登记了这条规则时报稍后重试。"""
    r = get_rule(rule_id)
    check_editable(cu, r)
    vs = _versions_of(r["id"])
    # 先在锁外判断一次：规则下还有号时直接报，不必去拿各 PI 的操作锁
    live = _live_prefix(_rule_prefixes(r, vs))
    if live is not None:
        raise biz(ErrorCode.RULE_IN_USE, rule_code=r["rule_code"], prefix=live)
    pis = _rule_pis(r["id"], vs)
    for p in sorted(pis):
        _check_pi_scope(cu, p)
    with locks.with_pi_lock(*pis), db.tx():
        locks.hold_prefixes(_rule_prefixes(r, vs))
        r = get_rule(rule_id, lock=True)
        check_editable(cu, r)
        vs = db.all("SELECT * FROM sn_rule_version WHERE rule_id = %s FOR UPDATE", r["id"])
        prefixes = _rule_prefixes(r, vs)
        locks.hold_prefixes(prefixes)
        # 最新已提交的（本事务的一致性快照可能早于刚提交的生成、选规则）
        with db.new_tx():
            live = _live_prefix(prefixes)
            now_pis = _rule_pis(r["id"], vs)
        if live is not None:
            raise biz(ErrorCode.RULE_IN_USE, rule_code=r["rule_code"], prefix=live)
        if not now_pis <= pis:
            raise biz(ErrorCode.CONFLICT_RETRY)
        # 解除登记：按 PI 归拢留痕（PI 的审计记录里看得到这次解除）
        gone: dict[str, list[str]] = {}
        for table, label in _REG_TABLES:
            rows = db.all(f"SELECT * FROM {table} WHERE rule_id = %s FOR UPDATE", r["id"])
            if not rows:
                continue
            db.exec(f"DELETE FROM {table} WHERE rule_id = %s", r["id"])
            for b in rows:
                what = label if "bill_no" not in b else f"{label} 单据 {b['bill_no']}"
                gone.setdefault(b["pi_no"], []).append(f"{what} {b['prefix']}")
        db.exec("DELETE FROM sn_rule_version WHERE rule_id = %s", r["id"])
        db.exec("DELETE FROM sn_rule WHERE id = %s", r["id"])
        for v in vs:
            _forget(v["id"])
        cur = next((v for v in vs if v["version"] == r["current_version"]), None)
        claimed = sorted({v["claimed_pi"] for v in vs if v["claimed_pi"]})
        audit.record(
            cu,
            audit.entry(audit.RULE_DELETE).info(
                f"{r['rule_code']} {r['rule_name']} "
                f"v{r['current_version']}{' ' + describe(spec_of(cur)) if cur else ''}"
                + (f"；版本归属 PI {util.cut(','.join(claimed), 300)}（号已全删）" if claimed else "")
                + (f"；解除登记 PI {util.cut(','.join(sorted(gone)), 300)}" if gone else "")
            ),
        )
        for p, xs in sorted(gone.items()):
            audit.record(
                cu,
                audit.entry(audit.RULE_PI_UNBIND)
                .pi(p)
                .info(util.cut(f"删除规则 {r['rule_code']} 时解除登记：{'；'.join(xs)}", 1000)),
            )
        return {"id": r["id"], "rule_code": r["rule_code"], "unbound_pis": sorted(gone)}


# ================================================================== 本 PI 用哪一版


@dataclass(frozen=True)
class Resolved:
    """某物料行（或 PI 默认）将用的规则。version 为 None 表示须为本 PI 换前缀（plan = PREFIX）；
    plan = SHARE 时 version 为别的 PI 的版本（格式模板），生成时为本 PI 另出同前缀的版本。"""

    source: str
    mode: str
    plan: str
    rule: dict | None
    version: dict | None
    #: 自定义规则的参数（plan = NEW）
    custom: dict | None = None
    #: plan = SHARE / PREFIX：当前版本已归属的 PI
    other_pi: str | None = None
    #: 起始号（十进制流水）：从前缀最大号之后编号时第一个号不小于它；不参与 key。登记在 PI 上（sn_pi_rule.seq_start），
    #: 生成后清掉
    seq_start: int | None = None
    #: 流水上限自动突破（按前缀，见 sn_prefix_counter.seq_grow）；不参与 key（同格式共用同一版）
    seq_grow: bool = False
    #: 带识别码：version 的 prefix 为本 PI 的完整前缀，inc_value / inc_customer 为取到的值、PI 的客户
    inc: Inc | None = None
    #: 带识别码但本 PI 取不到值（已用完、客户不在适用客户里、位数不同）：version 为 None，fail 为原因
    fail: BizError | None = field(default=None, compare=False)
    #: 带识别码：本 PI 的适用客户判断范围（含本 PI 待生效的增删、改选的已释放号段，见 IncScope）
    inc_scope: IncScope | None = field(default=None, compare=False)

    @property
    def ready(self) -> bool:
        return self.version is not None

    def spec(self) -> codec.Spec:
        assert self.version is not None
        return spec_of(self.version)

    def key(self) -> str:
        """同一次生成里规则相同的物料行共用同一版：自定义规则按参数、规则库按版本。"""
        if self.plan == PLAN_NEW:
            return "C:" + json.dumps(self.custom, sort_keys=True)
        return f"V:{self.version['id'] if self.version else None}"


#: 同名的普通规则与识别码规则挂在同一条规则下时（2026-12-16），本 PI 登记的 / 预演时用的是哪一种
KIND_PLAIN = "P"
KIND_INC = "I"


def resolve(rule: dict, pi: str, source: str, kind: str | None = None, fmt: tuple | None = None) -> Resolved:
    """规则 rule 在 PI 下用哪一版：本 PI 在这条规则下已有自己的版本 → 用它（最近用的那一版；规则库之后改了当前版本
    也不变）；没有时当前版本尚无 PI → 首次归属本 PI（CLAIM），已归属别的 PI → 共用前缀（SHARE：生成时为本 PI 另出
    同前缀的版本）。
    kind：本 PI 用这条规则的普通版本（KIND_PLAIN）还是识别码版本（KIND_INC），按登记（reg_kind）或预演时的版本给出；
    不给（规则库点选等）按规则的当前版本。同名的普通规则与识别码规则挂在同一条规则下时，当前版本是先建的那一种，
    后来的一种按 kind 解析（见 _resolve_in）。
    fmt：用哪种流水格式（2026-12-16 同一前缀下可以有几种，见 reg_pin、library_fmt）；不给按原来的
    （本 PI 最近用的版本）。"""
    return _resolve_in(rule, _versions_of(rule["id"]), pi, source, kind, fmt)


def library_fmt(rule: dict, vs: list[dict] | None = None) -> tuple | None:
    """规则库点选这条规则时用的流水格式：规则当前版本的（2026-12-16：本 PI 已有同格式的版本时沿用它，没有时共用
    当前版本；同一前缀下别的流水格式的版本只给登记了那种格式的单据用）。当前版本带识别码时为 None（按原来的）。"""
    t = _current_of(rule, _versions_of(rule["id"]) if vs is None else vs)
    if t is None or t.get("inc_head") is not None:
        return None
    return lock_key(spec_of(t))


def _fmt_of(v: dict, by_id: dict[int, dict]) -> tuple:
    """版本的流水格式 + 附件项次段（同 version_lock，版本已取出时不另查库）。"""
    p = by_id.get(v["derived_from"]) if v.get("derived_from") is not None else None
    return lock_key(spec_of(p if is_grow_version(v, p) else v))


def _resolve_in(
    rule: dict,
    vs: list[dict],
    pi: str,
    source: str,
    kind: str | None = None,
    fmt: tuple | None = None,
) -> Resolved:
    """同 resolve，版本已取出（vs 为该规则全部版本，新版本在前）。
    kind 与当前版本不是同一种（同名的普通规则与识别码规则挂在同一条规则下，2026-12-16）：
    - 要识别码、当前版本是普通版本：按这条规则下最早的识别码版本的配置（_inc_template）取值，同 _resolve_inc；
    - 要普通、当前版本是识别码版本：本 PI 已有的普通版本，没有时共用这条规则最新的普通版本的前缀。
    这条规则下没有另一种版本时按当前版本（与原来相同）。
    fmt（普通版本）：只用这种流水格式的版本——本 PI 这种格式的版本，没有时共用这条规则下这种格式的版本（当前版本是
    这种格式时用当前版本）；规则下没有这种格式的版本时按原来的（不给 fmt 相同）。同一前缀下各单据可以用不同的流水
    格式（2026-12-16），登记记住了格式（reg_pin），单据不会因为本 PI 别的单据用了别的格式而串格式。"""
    t = _current_of(rule, vs)
    if t is None:
        raise biz(ErrorCode.RULE_VERSION_NOT_FOUND)
    t_inc = t.get("inc_head") is not None
    if kind == KIND_INC and not t_inc:
        tpl = _inc_template(vs)
        if tpl is not None:
            return _resolve_inc(rule, vs, tpl, pi, source)
    by_id = {v["id"]: v for v in vs}
    plain = [v for v in vs if v.get("inc_head") is None]
    if fmt is not None and (kind == KIND_PLAIN or not t_inc):
        # 早先的登记只记了流水格式三项：按这三项比较
        same = [v for v in plain if _fmt_of(v, by_id)[: len(fmt)] == tuple(fmt)]
        if same:
            own = _own_version_in(same, pi)
            if own is not None:
                return Resolved(source, MODE_LIBRARY, PLAN_USE, rule, own)
            if not t_inc and t in same:
                tpl = t
            else:
                tpl = max(
                    (v for v in same if not is_grow_version(v, by_id.get(v["derived_from"]))), key=lambda v: v["id"]
                )
            if tpl["claimed_pi"] is None:
                return Resolved(source, MODE_LIBRARY, PLAN_CLAIM, rule, tpl)
            return Resolved(source, MODE_LIBRARY, PLAN_SHARE, rule, tpl, other_pi=tpl["claimed_pi"])
    if kind == KIND_PLAIN and t_inc and plain:
        own = _own_version_in(plain, pi)
        if own is not None:
            return Resolved(source, MODE_LIBRARY, PLAN_USE, rule, own)
        tpl = max((v for v in plain if not is_grow_version(v, by_id.get(v["derived_from"]))), key=lambda v: v["id"])
        if tpl["claimed_pi"] is None:
            return Resolved(source, MODE_LIBRARY, PLAN_CLAIM, rule, tpl)
        return Resolved(source, MODE_LIBRARY, PLAN_SHARE, rule, tpl, other_pi=tpl["claimed_pi"])
    if t_inc:
        return _resolve_inc(rule, vs, t, pi, source)
    # 只看普通版本：同名的识别码版本挂在这条规则下时，本 PI 的识别码版本不当作普通版本用
    own = _own_version_in(plain, pi)
    if own is not None:
        return Resolved(source, MODE_LIBRARY, PLAN_USE, rule, own)
    if t["claimed_pi"] is None:
        return Resolved(source, MODE_LIBRARY, PLAN_CLAIM, rule, t)
    return Resolved(source, MODE_LIBRARY, PLAN_SHARE, rule, t, other_pi=t["claimed_pi"])


def _inc_template(vs: list[dict]) -> dict | None:
    """规则下最早的识别码版本（不算上限自动突破另出的）：同名的普通规则在先、识别码版本后挂上来时，识别码部分的
    配置以它为准（同带识别码的规则以当前版本为准）。没有为 None。"""
    by_id = {v["id"]: v for v in vs}
    xs = [v for v in vs if v.get("inc_head") is not None and not is_grow_version(v, by_id.get(v["derived_from"]))]
    return min(xs, key=lambda v: v["id"]) if xs else None


def reg_kind(rule: dict, prefix: str | None) -> str | None:
    """登记行用的是这条规则的普通版本还是识别码版本（按登记的前缀：识别码登记的是号段的完整前缀）；只有一种、
    分不出时 None（按当前版本）。"""
    if not prefix:
        return None
    rows = db.all("SELECT inc_head FROM sn_rule_version WHERE rule_id = %s AND prefix = %s", rule["id"], prefix)
    if any(r["inc_head"] is not None for r in rows):
        return KIND_INC
    if rows or prefix == rule["prefix"]:
        return KIND_PLAIN
    if prefix.startswith(rule["prefix"]) and db.exists(
        "SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE rule_id = %s AND inc_head = %s)", rule["id"], rule["prefix"]
    ):
        return KIND_INC
    return None


def version_kind(version_id: int | None, plan: str | None) -> str | None:
    """预演时用的版本是哪一种（生成时按同一种重新解析，见 generate._resolved_of）。"""
    if plan == PLAN_INC:
        return KIND_INC
    if version_id is None:
        return None
    head = db.scalar("SELECT inc_head FROM sn_rule_version WHERE id = %s", version_id)
    return KIND_PLAIN if head is None else KIND_INC


def _own_version_in(vs: list[dict], pi: str) -> dict | None:
    """本 PI 在这条规则下自己的版本（不算上限自动突破另出的）：有几版时取最近用的（updated_at，见 _attach 沿用旧版时
    更新它），同时按 id。"""
    by_id = {v["id"]: v for v in vs}
    mine = [v for v in vs if v["claimed_pi"] == pi and not is_grow_version(v, by_id.get(v["derived_from"]))]
    return max(mine, key=lambda v: (v["updated_at"], v["id"])) if mine else None


def _own_inc(vs: list[dict], pi: str) -> dict | None:
    """本 PI 在带识别码的规则下自己的版本（最新的，不算上限自动突破另出的）；号全删掉、改选过也还是它的。"""
    by_id = {v["id"]: v for v in vs}
    return next(
        (
            v
            for v in vs
            if v["claimed_pi"] == pi
            and v.get("inc_head") is not None
            and not v.get("inc_released")
            and not is_grow_version(v, by_id.get(v["derived_from"]))
        ),
        None,
    )


def _resolve_inc(rule: dict, vs: list[dict], t: dict, pi: str, source: str) -> Resolved:
    """带识别码的规则（当前版本 t 为第一张 PI 的配置）：本 PI 已有自己的值、还能用时（inc_pick）用自己的版本；
    否则按 t 的配置取下一个值（PLAN_INC，只预显示，生成时才另出版本、占用）。取不到值时 version 为 None、
    fail 为原因（客户不在适用客户里、已用完须改前缀等）。"""
    inc = inc_of(t)
    assert inc is not None
    customer = _customer(pi)
    scope = inc_scope(inc.head, customer)
    try:
        value = inc_pick(pi, inc, customer, scope)
    except BizError as e:
        return Resolved(source, MODE_LIBRARY, PLAN_INC, rule, None, inc=inc, fail=e, inc_scope=scope)
    own = _own_inc(vs, pi)
    if own is not None and int(own["inc_value"]) == value:
        return Resolved(source, MODE_LIBRARY, PLAN_USE, rule, own, inc=inc_of(own), inc_scope=scope)
    draft = {
        **t,
        "id": None,
        "prefix": inc.prefix(value),
        "used": 0,
        "claimed_pi": None,
        "derived_from": t["id"],
        "inc_value": value,
        "inc_customer": customer,
        "inc_released": 0,
    }
    return Resolved(source, MODE_LIBRARY, PLAN_INC, rule, draft, inc=inc, inc_scope=scope)


def _custom_spec(c: dict) -> codec.Spec:
    return normalize(
        SpecIn(
            c.get("prefix"),
            c.get("suffix"),
            c.get("base") or 10,
            c.get("seq_len") or CUSTOM_SEQ_LEN,
            # 字符表（2026-12-01 起生成页流水组件可改）：不传或空 = 该进制默认字符表
            c.get("charset"),
            c.get("with_length", False),
            c.get("length_pad") or 0,
            c.get("sep_before") or "",
            c.get("sep_after") or "",
            c.get("with_unit", False),
            bool(c.get("with_attach")),
            c.get("attach_tail") or "",
            c.get("attach_head") or "",
        )
    )


def check_seq_start(seq_start: int | None, spec: codec.Spec, grow: bool = False) -> int | None:
    """自定义规则的起始号：不填为 None；须为 1..规则最大流水（上限自动突破时为加到 12 位的最大流水）。"""
    if seq_start is None:
        return None
    mx = codec.max_seq_grow(spec) if grow else codec.max_seq(spec)
    if not 1 <= seq_start <= mx:
        raise biz(ErrorCode.RULE_SEQ_START_INVALID, max=mx)
    return int(seq_start)


def _custom_resolved(source: str, c: dict, pi: str | None = None) -> Resolved:
    """自定义规则参数 → 本 PI 将用的规则。带识别码（c 里 inc_end 不为空，prefix 为前缀层文本）时按 pi 取值：
    version 的 prefix 为完整的「前缀 + 自增值 + 固定字符」；取不到值时 version 为 None、fail 为原因。"""
    spec = _custom_spec(c)
    grow = bool(c.get("seq_grow"))
    start = check_seq_start(c.get("seq_start"), spec, grow)
    inc = _inc_of_custom(c, spec.prefix)
    custom = _custom_dict(spec, inc)
    code = custom_code(c)
    if code:
        # 规则编码（选填）：只在前缀是新的、生成成功存入规则库时用（见 _custom_names）
        custom["rule_code"] = code
    extra: dict = {}
    scope = None
    if inc is not None:
        # 适用客户（页面上的清单、选规则时已生效的清单）与改选的已释放号段随参数一起登记
        custom.update({k: c[k] for k in ("inc_customers", "inc_base", "inc_pick") if c.get(k) is not None})
        customer = _customer(pi) if pi else None
        scope = inc_scope(inc.head, customer, c)
        try:
            if not pi:
                raise biz(ErrorCode.PI_REQUIRED)
            value = inc_pick(pi, inc, customer, scope)
        except BizError as e:
            return Resolved(
                source,
                MODE_CUSTOM,
                PLAN_NEW,
                None,
                None,
                custom=custom,
                seq_start=start,
                seq_grow=grow,
                inc=inc,
                fail=e,
                inc_scope=scope,
            )
        spec = replace(spec, prefix=inc.prefix(value))
        err = codec.validate(spec)
        if err is not None:
            raise biz(err)
        extra = {
            "inc_head": inc.head,
            "inc_tail": inc.tail,
            "inc_start": inc.start,
            "inc_end": inc.end,
            "inc_value": value,
            "inc_customer": customer,
            "inc_released": 0,
        }
    draft = {
        "id": None,
        "rule_id": None,
        "version": 1,
        "prefix": spec.prefix,
        "suffix": spec.suffix,
        "base": spec.base,
        "seq_len": spec.seq_len,
        "charset": spec.charset,
        "with_length": 1 if spec.with_length else 0,
        "length_pad": spec.length_pad,
        "length_sep_before": spec.sep_before,
        "length_sep_after": spec.sep_after,
        "with_unit": 1 if spec.with_unit else 0,
        "with_attach": 1 if spec.with_attach else 0,
        "attach_head": spec.attach_head,
        "attach_tail": spec.attach_tail,
        "used": 0,
        "claimed_pi": None,
        "derived_from": None,
        **extra,
    }
    return Resolved(
        source,
        MODE_CUSTOM,
        PLAN_NEW,
        None,
        draft,
        custom=custom,
        seq_start=start,
        seq_grow=grow,
        inc=inc,
        inc_scope=scope,
    )


def _custom_dict(spec: codec.Spec, inc: Inc | None = None, customers=None) -> dict:
    """自定义规则参数（生成页「选规则」组件按它拆回）。带识别码时 prefix 为前缀层文本，另带 inc_start、inc_end、
    inc_tail，customers 给出时另带 inc_customers（适用客户；不带识别码时与原来相同，没有这几项）；
    字符表不是该进制默认字符表时另带 charset。"""
    out = {
        "prefix": spec.prefix if inc is None else inc.head,
        "base": spec.base,
        "seq_len": spec.seq_len,
        "with_length": spec.with_length,
        "length_pad": spec.length_pad,
        "sep_before": spec.sep_before,
        "sep_after": spec.sep_after,
        "with_unit": spec.with_unit,
        "suffix": spec.suffix,
    }
    if spec.charset != codec.DEFAULT_CHARSETS.get(spec.base):
        # 自定义字符表：与默认字符表相同时没有这一项（与原来相同）
        out["charset"] = spec.charset
    if spec.with_attach:
        # 附件项次（前缀与流水之间）：不带时没有这两项（与原来相同）
        out.update({"with_attach": True, "attach_head": spec.attach_head, "attach_tail": spec.attach_tail})
    if inc is not None:
        out.update(inc.fields())
        if customers is not None:
            out["inc_customers"] = list(customers)
    return out


# ================================================================== PI 规则登记、规则前缀


def pi_rule(pi: str) -> dict | None:
    """PI 规则登记（sn_pi_rule）：前缀、规则库规则或自定义规则参数、起始号；没选过为 None。"""
    return db.one(f"SELECT * FROM {reg_table()} WHERE pi_no = %s", pi)


def pi_rules(pis: list[str]) -> dict[str, dict]:
    if not pis:
        return {}
    return {r["pi_no"]: r for r in db.all(f"SELECT * FROM {reg_table()} WHERE pi_no IN ({marks(len(pis))})", *pis)}


# ---------------------------------------------------------------- 单据规则（2026-11-27 按单据选规则）
# 一张单据用的规则 = 单据规则（sn_bill_rule(2)），没有时为本 PI 的默认规则（sn_pi_rule(2)）；物料行一律用所在单据的。
# 第一 SN、第二 SN 逻辑相同（按 slot() 用各自的表）。


def bill_rules(bills) -> dict[str, dict]:
    """单据规则（当前用途）：单据编号 → 登记行；没有单据规则的单据不在结果里。"""
    xs = sorted({b for b in bills if b})
    if not xs:
        return {}
    return {r["bill_no"]: r for r in db.all(f"SELECT * FROM {bill_table()} WHERE bill_no IN ({marks(len(xs))})", *xs)}


def valid_bill_rules(pi: str, bills) -> dict[str, dict]:
    """本 PI 下有效的单据规则：登记时就属于本 PI 的；单据在金蝶改了 PI 时，单据有号的保留（前缀锁定），没号的不算
    （沿用新 PI 的默认规则，之后在新 PI 选规则时覆盖）。"""
    own = bill_rules(bills)
    stale = [b for b, r in own.items() if r["pi_no"] != pi]
    if stale:
        used = bills_used_prefixes(stale)
        for b in stale:
            if b not in used:
                del own[b]
    return own


def effective_regs(pi: str, bills, default: dict | None | bool = False) -> dict[str, dict | None]:
    """各单据用的登记行：单据规则，没有时为本 PI 的默认规则（都没有为 None）。default 已取出时传入（False = 现取）。"""
    xs = sorted({b for b in bills if b})
    d = pi_rule(pi) if default is False else default
    own = valid_bill_rules(pi, xs)
    return {b: own.get(b, d) for b in xs}


def bill_reg(pi: str, bill_no: str) -> dict | None:
    """单据用的登记行（见 effective_regs）。"""
    return effective_regs(pi, [bill_no]).get(bill_no)


def bills_used_prefixes(bills) -> dict[str, str]:
    """单据自己生成、还没删的号（含已转出的）的前缀：单据编号 → 前缀；没有号的单据不在结果里。
    单据有号时前缀锁定（只能选这个前缀的规则），号全部删掉后可以改选。第二 SN 上下文按第二 SN 的前缀。"""
    xs = sorted({b for b in bills if b})
    if not xs:
        return {}
    if slot() == SLOT2:
        rows = db.all(
            "SELECT i.gen_bill_no b, MIN(s.seq_prefix) p FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id "
            f"WHERE i.gen_bill_no IN ({marks(len(xs))}) AND i.origin = 'GEN' GROUP BY i.gen_bill_no",
            *xs,
        )
    else:
        rows = db.all(
            f"SELECT gen_bill_no b, MIN(seq_prefix) p FROM sn_item WHERE gen_bill_no IN ({marks(len(xs))}) "
            "AND origin = 'GEN' GROUP BY gen_bill_no",
            *xs,
        )
    return {r["b"]: r["p"] for r in rows if r["p"]}


def bills_used_formats(bills) -> dict[str, tuple[str, tuple]]:
    """单据自己生成、还没删的号（含已转出的）的前缀与锁定的格式：单据编号 → (前缀, lock_key：流水格式 + 附件项次段)；
    没有号的单据不在结果里。单据有号时流水格式（2026-12-16 变更（五））与附件项次段（变更（六））按单据锁定
    （见 check_bills_locked），一张单据的号只有一种：每张单据（每个前缀）
    取一枚号的版本即可（MIN(id) 走生成单据索引，不扫这张单据的全部号）。第二 SN 上下文按第二 SN。"""
    xs = sorted({b for b in bills if b})
    if not xs:
        return {}
    if slot() == SLOT2:
        rows = db.all(
            "SELECT i.gen_bill_no b, s.seq_prefix p, s.rule_version_id v FROM sn_item i "
            "JOIN sn_item_sub s ON s.item_id = i.id WHERE i.id IN ("
            "SELECT MIN(x.id) FROM sn_item x JOIN sn_item_sub y ON y.item_id = x.id "
            f"WHERE x.gen_bill_no IN ({marks(len(xs))}) AND x.origin = 'GEN' GROUP BY x.gen_bill_no)",
            *xs,
        )
    else:
        rows = db.all(
            "SELECT gen_bill_no b, seq_prefix p, rule_version_id v FROM sn_item WHERE id IN ("
            f"SELECT MIN(id) FROM sn_item WHERE gen_bill_no IN ({marks(len(xs))}) AND origin = 'GEN' "
            "GROUP BY gen_bill_no)",
            *xs,
        )
    out: dict[str, tuple[str, tuple]] = {}
    memo: dict[int, tuple | None] = {}
    for r in rows:
        vid = int(r["v"] or 0)
        if vid not in memo:
            v = db.one("SELECT * FROM sn_rule_version WHERE id = %s", vid) if vid else None
            memo[vid] = None if v is None else version_lock(v)
        if r["p"] and memo[vid] is not None:
            out[r["b"]] = (r["p"], memo[vid])
    return out


def pi_bill_formats(pi: str) -> dict[str, dict]:
    """生成页「选规则」：本 PI 有号的单据 → 号上的前缀与锁定的格式（{prefix, base, seq_len, charset, with_attach,
    attach_head, attach_tail}；流水格式（2026-12-16 变更（五））与附件项次段（变更（六））按单据锁定，所选单据有号时
    页面才置灰进制、流水位数、字符表与附件项次的前后连接符）。第二 SN 上下文按第二 SN。"""
    bills = sorted({r["bill_no"] for r in _pi_lines(pi)})
    return {
        b: {
            "prefix": p,
            "base": k[0],
            "seq_len": k[1],
            "charset": k[2],
            "with_attach": k[3],
            "attach_head": k[4],
            "attach_tail": k[5],
        }
        for b, (p, k) in bills_used_formats(bills).items()
    }


def check_bills_locked(bills, target: str | None, spec: codec.Spec | None = None) -> None:
    """单据有号（自己生成、还没删的）时前缀锁定：所选规则的前缀须与号上的前缀相同（RULE_BILL_PREFIX_LOCKED）；
    spec 给出时流水格式与附件项次段也按单据锁定（2026-12-16 变更（五）、（六）：同一前缀下各 PI、各单据可以用不同的
    流水格式、附件项次段，一张单据有号后只能继续用同一种，RULE_BILL_FORMAT_LOCKED；号全部删掉后可以换）。
    spec 为本次要用的格式（上限自动突破的按原位数）。米数、单位、后缀不锁定。"""
    used = bills_used_prefixes(bills)
    for b in sorted(used):
        if used[b] != target:
            raise biz(ErrorCode.RULE_BILL_PREFIX_LOCKED, bill_no=b, prefix=used[b], new=target or "-")
    if spec is None or not used:
        return
    want = lock_key(spec)
    fmts = bills_used_formats(sorted(used))
    for b in sorted(fmts):
        p, key = fmts[b]
        if p == target and key != want:
            raise biz(
                ErrorCode.RULE_BILL_FORMAT_LOCKED,
                bill_no=b,
                prefix=p,
                format=lock_text(key, want),
                new=lock_text(want, key),
            )


def pi_bills(pi: str) -> list[str]:
    """本 PI 的单据：快照里的，加上已离开快照、台账记在本 PI 下的（之后可能回到快照）。"""
    return sorted(
        set(db.column("SELECT DISTINCT bill_no FROM sn_prd_mo WHERE pi = %s", pi))
        | set(
            db.column(
                "SELECT l.bill_no FROM sn_bill_ledger l WHERE l.pi = %s "
                "AND NOT EXISTS (SELECT 1 FROM sn_prd_mo m WHERE m.bill_no = l.bill_no)",
                pi,
            )
        )
    )


def eligible_bills(pi: str) -> set[str]:
    """「本 PI 全部单据」：快照里有未失效物料行的单据（全部物料行都失效的单据勾选不了，不算）。不看账户授权：
    只授权了部分组织的操作员勾不全，改不了 PI 默认规则。"""
    vrule = line_void.current()
    return {r["bill_no"] for r in db.all("SELECT * FROM sn_prd_mo WHERE pi = %s", pi) if not vrule.is_void(r)}


def _pin_followers(cu: CurrentUser, pi: str, prev: dict, exclude: set[str]) -> list[str]:
    """改 PI 默认规则前：沿用旧默认规则（没有单据规则）、这次没勾选的单据固化为单据规则（仍是旧规则，起始号不带），
    默认规则的变化只影响之后同步进来的单据。返回固化的单据。"""
    followers = [b for b in pi_bills(pi) if b not in exclude]
    have = set(valid_bill_rules(pi, followers))
    pinned = [b for b in followers if b not in have]
    now = util.now()
    for b in pinned:
        db.exec(
            f"INSERT INTO {bill_table()}(bill_no, pi_no, prefix, rule_id, custom_json, seq_start, bound_by, bound_at) "
            "VALUES (%s,%s,%s,%s,%s,NULL,%s,%s) ON DUPLICATE KEY UPDATE pi_no = VALUES(pi_no), "
            "prefix = VALUES(prefix), rule_id = VALUES(rule_id), custom_json = VALUES(custom_json), seq_start = NULL, "
            "bound_by = VALUES(bound_by), bound_at = VALUES(bound_at)",
            b,
            pi,
            prev["prefix"],
            prev["rule_id"],
            prev["custom_json"],
            cu.emp_no,
            now,
        )
    return pinned


def prefix_row(prefix: str) -> dict | None:
    return db.one("SELECT * FROM sn_prefix_counter WHERE prefix = %s", prefix)


def prefix_grow(prefix: str) -> bool:
    """前缀的流水上限自动突破开关；前缀还没登记时按默认开启。"""
    v = db.scalar("SELECT seq_grow FROM sn_prefix_counter WHERE prefix = %s", prefix)
    return True if v is None else bool(v)


def prefix_last(prefix: str | None) -> int:
    """前缀最大流水（生成时只增；删号删到前缀最后一段时退回到现存号的最大流水，见 deletion）；没有为 0。"""
    if not prefix:
        return 0
    return int(db.scalar("SELECT last_seq_dec FROM sn_prefix_counter WHERE prefix = %s", prefix) or 0)


def capacity(spec: codec.Spec, grow: bool | None = None) -> dict | None:
    """容量提示（2026-12-16 同一前缀下各流水格式共用一个计数器）：前缀最大号已到这种格式的最大流水时（别的格式先编到
    了这里，或本格式本来就用到了头）提示——开着上限自动突破时下一个号从更多位起编（width 为下一个号的位数），
    关着时本格式的流水已用完（生成会报流水用完）。不拦，选规则、编辑时提示。没到上限时 None。
    grow：None 按前缀的开关。"""
    last = prefix_last(spec.prefix)
    mx = codec.max_seq(spec)
    if last < mx:
        return None
    on = prefix_grow(spec.prefix) if grow is None else bool(grow)
    nxt = last + 1
    width = codec.seq_width(nxt, spec) if on and nxt <= codec.max_seq_grow(spec) else None
    return {
        "prefix": spec.prefix,
        "format": serial_text(serial_key(spec)),
        "base": spec.base,
        "seq_len": spec.seq_len,
        "charset": spec.charset,
        "max_seq": mx,
        "last": last,
        "grow": on,
        "width": width,
    }


def ensure_prefix(cu: CurrentUser, prefix: str, grow: bool | None) -> None:
    """登记规则前缀（第一张 PI 选这个前缀时）：自动突破开关按这次的选择（不填默认开启）；已登记的不改。"""
    if db.exists("SELECT EXISTS(SELECT 1 FROM sn_prefix_counter WHERE prefix = %s)", prefix):
        return
    now = util.now()
    db.exec(
        "INSERT IGNORE INTO sn_prefix_counter(prefix, last_seq_dec, seq_grow, created_by, created_at, updated_at) "
        "VALUES (%s, 0, %s, %s, %s, %s)",
        prefix,
        0 if grow is False else 1,
        cu.emp_no,
        now,
        now,
    )


def set_prefix_grow(cu: CurrentUser, prefix_in: str | None, grow: bool) -> dict:
    """按前缀改流水上限自动突破开关（作用于这个前缀下的全部 PI）；已突破过规则位数（最大号超过原位数的最大流水）
    后不能关闭（2026-12-16 起同一前缀下可以有几种流水格式：任一种格式被突破过都不能关闭）。
    前缀须已登记（有 PI 选过）或规则库里有用这个前缀的规则；有规则时须能修改其中一条。"""
    prefix = util.trim(prefix_in)
    with db.tx():
        locks.hold_prefix(prefix)
        vs = db.all("SELECT * FROM sn_rule_version WHERE prefix = %s ORDER BY id", prefix) if prefix else []
        regs = db.all(f"SELECT * FROM {REG_ALL} b WHERE prefix = %s", prefix) if prefix else []
        if not vs and not regs:
            raise biz(ErrorCode.RULE_NOT_FOUND)
        if vs:
            rids = sorted({v["rule_id"] for v in vs})
            denied: BizError | None = None
            for r in db.all(f"SELECT * FROM sn_rule WHERE id IN ({marks(len(rids))})", *rids):
                try:
                    check_editable(cu, r)
                    break
                except BizError as e:
                    denied = e
            else:
                raise denied
            specs = [spec_of(v) for v in _base_versions(vs)] or [spec_of(vs[0])]
        else:
            for r in regs:
                _check_pi_scope(cu, r["pi_no"])
            specs = []
        # 登记着的自定义规则（还没生成、没落成版本）的格式也算
        specs += [_custom_spec(json.loads(r["custom_json"] or "{}")) for r in regs if r["rule_id"] is None]
        ensure_prefix(cu, prefix, True)
        if not grow and specs and prefix_last(prefix) > min(codec.max_seq(x) for x in specs):
            raise biz(ErrorCode.RULE_PREFIX_GROW_LOCKED, prefix=prefix)
        db.exec(
            "UPDATE sn_prefix_counter SET seq_grow = %s, updated_at = %s WHERE prefix = %s",
            1 if grow else 0,
            util.now(),
            prefix,
        )
        audit.record(cu, audit.entry(audit.RULE_UPDATE).info(f"prefix={prefix} seq_grow={int(grow)}"))
    return {"prefix": prefix, "seq_grow": grow}


def _registered(pi: str, row: dict | None) -> Resolved | None:
    """登记行 → 本 PI 将用的规则（起始号取登记的，自动突破取前缀的）；规则已删时 None。"""
    if row is None:
        return None
    if row["rule_id"] is None:
        res = _custom_resolved(SRC_PI, json.loads(row["custom_json"] or "{}"), pi)
    else:
        r = db.one("SELECT * FROM sn_rule WHERE id = %s", row["rule_id"])
        if r is None:
            return None
        res = resolve(r, pi, SRC_PI, reg_kind(r, row["prefix"]), reg_pin(row))
    start = None if row["seq_start"] is None else int(row["seq_start"])
    return replace(res, seq_start=start, seq_grow=prefix_grow(row["prefix"]))


def _inc_json(inc: Inc | None, value: int | None) -> dict | None:
    if inc is None:
        return None
    return {
        "head": inc.head,
        "tail": inc.tail,
        "start": inc.start,
        "end": inc.end,
        "width": inc.width,
        "value": value,
        "text": None if value is None else inc.text(int(value)),
        "prefix": None if value is None else inc.prefix(int(value)),
    }


def _err_json(e: BizError | None) -> dict | None:
    """页面按 code + params 渲染（同接口错误体）。"""
    return None if e is None else {"code": e.code, "message": e.message, "params": e.params}


def pi_default(pi: str) -> Resolved | None:
    """本 PI 的默认规则（没有单据规则的单据都用它）；没选过时 None。"""
    return _registered(pi, pi_rule(pi))


def bill_views(pi: str, bills) -> dict[str, dict]:
    """生成页单据头的规则：rule（单据用的规则，同 info）、layer（BILL 单据规则 / PI 沿用默认规则 / None 未选规则）、
    prefix（登记的前缀）、rule_prefix（「选规则」默认值，同 pi_prefix；沿用默认规则的同 PI 的）、
    locked_prefix（单据有号时锁定的前缀，没号为 None）。"""
    xs = sorted({b for b in bills if b})
    d = pi_rule(pi)
    own = valid_bill_rules(pi, xs)
    used = bills_used_prefixes(xs)
    d_info = info(_registered(pi, d)) if d is not None else None
    out: dict[str, dict] = {}
    memo: dict[str, tuple] = {}
    for b in xs:
        row = own.get(b)
        if row is None:
            out[b] = {
                "layer": None if d is None else "PI",
                "prefix": None if d is None else d["prefix"],
                "rule": d_info,
                "rule_prefix": None,
                "locked_prefix": used.get(b),
            }
            continue
        k = json.dumps([row["rule_id"], row["custom_json"], row["seq_start"], row["prefix"]], sort_keys=True)
        if k not in memo:
            memo[k] = (info(_registered(pi, row)), pi_prefix(pi, row))
        r_info, r_prefix = memo[k]
        out[b] = {
            "layer": "BILL",
            "prefix": row["prefix"],
            "rule": r_info,
            "rule_prefix": r_prefix,
            "locked_prefix": used.get(b),
        }
    return out


def info(
    res: Resolved | None,
    length: str | None = None,
    start_seq: int = 1,
    unit: str | None = None,
    attach: str | None = None,
    memo: dict[int, list[dict]] | None = None,
) -> dict | None:
    """规则说明：来源、选法、规则、本 PI 用的版本、格式、第一个号（按本行米数、单位、附件项次）。
    memo 见 version_no（逐物料行取时给出）。"""
    if res is None:
        return None
    out = {
        "source": res.source,
        "mode": res.mode,
        "plan": res.plan,
        "rule_id": None if res.rule is None else res.rule["id"],
        "rule_code": None if res.rule is None else res.rule["rule_code"],
        "rule_name": None if res.rule is None else res.rule["rule_name"],
        "version_id": None if res.version is None else res.version["id"],
        # 页面显示的版本号（只按后缀区分，见 display_no）
        "version": version_no(res, memo),
        "other_pi": res.other_pi,
        "custom": res.custom,
        "seq_start": res.seq_start,
        "seq_grow": res.seq_grow,
        "format": None,
        "first_sn": None,
        "max_seq": None,
        # 识别码：前缀层文本、范围、本 PI 的值（只预显示的也给出）；取不到值时 inc_error 为原因
        "inc": _inc_json(res.inc, None if res.version is None else res.version.get("inc_value")),
        "inc_error": _err_json(res.fail),
    }
    if res.version is not None:
        s = res.spec()
        out["format"] = format_text(s)
        out["prefix"] = s.prefix
        out["base"] = s.base
        out["seq_len"] = s.seq_len
        out["with_length"] = s.with_length
        out["length_pad"] = s.length_pad
        out["sep_before"] = s.sep_before
        out["sep_after"] = s.sep_after
        out["with_unit"] = s.with_unit
        out["suffix"] = s.suffix
        out["with_attach"] = s.with_attach
        out["attach_head"] = s.attach_head
        out["attach_tail"] = s.attach_tail
        # 上限自动突破时为加到 12 位的最大流水
        out["max_seq"] = codec.max_seq_grow(s) if res.seq_grow else codec.max_seq(s)
        if res.seq_start is not None:
            # 自定义规则的起始号：从最大号之后编号时第一个号不小于它
            start_seq = max(start_seq, res.seq_start)
        if (
            (length is not None or not s.with_length)
            and codec.attach_fits(attach, s)
            and 0 < start_seq <= out["max_seq"]
        ):
            w = codec.widen(s, codec.seq_width(start_seq, s)) if res.seq_grow else s
            out["first_sn"] = codec.format_sn(start_seq, w, length, unit, attach)
    elif res.rule is not None:
        t = current_version(res.rule)
        if t is not None:
            out["format"] = format_text(spec_of(t))
            out["template_prefix"] = t["prefix"]
    return out


def line_rules_brief(pi: str, keys: list[tuple[str, int]]) -> dict[tuple[str, int], dict]:
    """订单页右表的「SN 规则」列：按单据（单据规则，没有时为 PI 默认规则），同一单据的物料行相同。"""
    if not keys or not pi:
        return {}
    d = pi_rule(pi)
    regs = effective_regs(pi, {no for no, _ in keys}, d)
    memo: dict[str, dict | None] = {}
    out: dict[tuple[str, int], dict] = {}
    for k in keys:
        row = regs.get(k[0])
        mk = "" if row is None else json.dumps([row["rule_id"], row["custom_json"], row["seq_start"]], sort_keys=True)
        if mk not in memo:
            memo[mk] = info(_registered(pi, row))
        out[k] = memo[mk]
    return out


# ================================================================== 选取 / 绑定


def _resolve_for_select(rule: dict, pi: str, source: str) -> Resolved:
    """选用规则库规则：已归属别的 PI 时共用前缀（生成时另出同前缀的版本）；要换前缀即换到另一个前缀的规则。
    带识别码的规则：本 PI 没有自己的值时取下一个值（只预显示，生成时才另出版本），前缀防重按前缀层文本；
    取不到值时报原因（已用完、前缀已锁定别的客户等，须在「自定义」里改前缀）。
    流水格式按规则当前版本的（library_fmt，2026-12-16）。"""
    res = resolve(rule, pi, source, fmt=library_fmt(rule))
    if res.inc is not None:
        if res.fail is not None:
            raise res.fail
        if res.plan == PLAN_INC:
            v = res.version
            check_inc(res.inc, int(v["inc_value"]), res.spec(), pi, v["inc_customer"], res.inc_scope)
        return res
    if res.plan == PLAN_SHARE:
        check_prefix(res.version["prefix"], spec=res.spec(), pi=pi)
    elif res.plan == PLAN_USE:
        # 本 PI 已有的版本也查前缀：前缀可能已废弃（prefix_abandoned），期间别的前缀与它互为开头、还在用
        check_prefix(res.version["prefix"], res.version["id"], spec_of(res.version), pi)
    return res


def _line_keys(pi: str, lines: list[dict] | None) -> list[tuple[str, int, dict]]:
    keys = []
    for x in lines or []:
        no = util.trim(x.get("bill_no"))
        seq = x.get("seq")
        line = db.one("SELECT * FROM sn_prd_mo WHERE bill_no = %s AND seq = %s", no, seq)
        if line is None:
            raise biz(ErrorCode.ORDER_LINE_NOT_FOUND, bill_no=no, seq=seq)
        if line["pi"] != pi:
            raise biz(ErrorCode.GEN_SCOPE_INVALID)
        keys.append((no, int(seq), line))
    if not keys:
        raise biz(ErrorCode.RULE_LINE_REQUIRED)
    # 失效的物料行（line_void）不能选规则
    vrule = line_void.current()
    bad = next(((no, seq) for no, seq, line in keys if vrule.is_void(line)), None)
    if bad is not None:
        raise biz(ErrorCode.LINE_VOID, bill_no=bad[0], seq=bad[1])
    return keys


def _row_ident(row: dict | None) -> tuple | None:
    """PI 登记的规则标识（判断是否改选）：规则库规则按规则 id，自定义规则按格式参数；没登记为 None。"""
    if row is None:
        return None
    if row["rule_id"] is not None:
        # 同一条规则的不同流水格式（2026-12-16，见 reg_pin）也算改选
        return ("R", int(row["rule_id"]), pin_json(reg_pin(row)))
    return ("C", json.dumps(json.loads(row["custom_json"] or "{}"), sort_keys=True))


def _pi_lines(pi: str) -> list[dict]:
    """本 PI 的全部有效物料行（失效的不选规则，见 line_void）。"""
    vrule = line_void.current()
    return [
        r for r in db.all("SELECT * FROM sn_prd_mo WHERE pi = %s ORDER BY bill_no, seq", pi) if not vrule.is_void(r)
    ]


def rule_of_prefix(prefix: str | None) -> dict | None:
    """前缀的规则（一个前缀一条规则；带识别码的按前缀层文本）；没有为 None。"""
    return db.one("SELECT * FROM sn_rule WHERE prefix = %s", prefix) if prefix else None


def same_format_rule(cu: CurrentUser | None, pi: str, spec: codec.Spec) -> Resolved | None:
    """前缀的规则在本 PI 下将用的版本正是 spec（格式完全相同）时为它：自定义规则登记为这条规则。
    cu 给出时须能选用（全局或授权组织的）。格式不同时为 None：按自定义登记，生成时归到这条规则下另出版本（_attach）。"""
    r = rule_of_prefix(spec.prefix)
    if r is None or (cu is not None and r["factory_code"] is not None and not cu.can_read(r["factory_code"])):
        return None
    try:
        res = resolve(r, pi, SRC_LINE, fmt=serial_key(spec))
    except BizError:
        return None
    if res.inc is None and res.version is not None and spec_of(res.version) == spec:
        return res
    return None


def _register(
    cu: CurrentUser,
    pi: str,
    bills: set[str],
    res: Resolved,
    rule_id: int | None,
    custom: dict | None,
    seq_start: int | None,
    grow: bool | None,
    label: str,
) -> str:
    """登记所选单据的规则（按单据），前缀第一次被选时登记前缀与自动突破开关。返回登记到哪一层：
    - PI：本 PI 还没有默认规则，或勾选了本 PI 全部单据（eligible_bills）——写 PI 默认规则（之后同步进来的单据、
      没有单据规则的单据都用它），所选单据的单据规则清掉（沿用默认）；改默认规则前，沿用旧默认规则、这次没勾选的单据
      先固化为单据规则（仍是旧规则）。
    - BILL：其余情况——所选单据各写单据规则（起始号记在单据规则上）。"""
    prefix = res.version["prefix"]
    # 前缀用途只看号（选了还没生成的不算，谁先生成谁先用），选规则时不登记前缀用途（生成时记，见 mark_role）
    check_slot_use(pi, res)
    table, btable = reg_table(), bill_table()
    prev = db.one(f"SELECT * FROM {table} WHERE pi_no = %s FOR UPDATE", pi)
    ensure_prefix(cu, prefix, grow)
    now = util.now()
    if rule_id is not None:
        # 规则库规则：登记记住流水格式（同一前缀下各单据可以用不同的格式，2026-12-16，见 reg_pin）；识别码规则不记
        cj = pin_json(res.spec()) if res.inc is None and res.ready else None
        ident = ("R", int(rule_id), cj)
    else:
        cj = None if custom is None else json.dumps(custom, ensure_ascii=False, sort_keys=True)
        ident = ("C", json.dumps(custom, sort_keys=True))
    xs = sorted(bills)
    pinned: list[str] = []
    if prev is None or set(xs) >= eligible_bills(pi):
        if prev is not None and _row_ident(prev) != ident:
            pinned = _pin_followers(cu, pi, prev, set(xs))
        db.exec(
            f"INSERT INTO {table}(pi_no, prefix, rule_id, custom_json, seq_start, bound_by, bound_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE prefix = VALUES(prefix), "
            "rule_id = VALUES(rule_id), custom_json = VALUES(custom_json), seq_start = VALUES(seq_start), "
            "bound_by = VALUES(bound_by), bound_at = VALUES(bound_at)",
            pi,
            prefix,
            rule_id,
            cj,
            seq_start,
            cu.emp_no,
            now,
        )
        if xs:
            db.exec(f"DELETE FROM {btable} WHERE bill_no IN ({marks(len(xs))})", *xs)
        layer = "PI"
    else:
        for no in xs:
            db.exec(
                f"INSERT INTO {btable}(bill_no, pi_no, prefix, rule_id, custom_json, seq_start, bound_by, bound_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE pi_no = VALUES(pi_no), "
                "prefix = VALUES(prefix), rule_id = VALUES(rule_id), custom_json = VALUES(custom_json), "
                "seq_start = VALUES(seq_start), bound_by = VALUES(bound_by), bound_at = VALUES(bound_at)",
                no,
                pi,
                prefix,
                rule_id,
                cj,
                seq_start,
                cu.emp_no,
                now,
            )
        layer = "BILL"
    audit.record(
        cu,
        audit.entry(audit.RULE_PI_BIND)
        .pi(pi)
        .info(
            slot_text()
            + label
            + (" (PI 默认规则" if layer == "PI" else " (单据规则")
            + (f" 单据 {util.cut(','.join(xs), 300)}" if xs else "")
            + ("" if prev is None or layer != "PI" else f"；原默认 {prev['prefix']} rule_id={prev['rule_id'] or '-'}")
            + (f"；沿用原默认规则的单据固化为单据规则 {util.cut(','.join(pinned), 300)}" if pinned else "")
            + ")"
        ),
    )
    return layer


def _bills_of(keys: list[tuple[str, int, dict]]) -> set[str]:
    return {no for no, _, _ in keys}


def _use_default(cu: CurrentUser, pi: str, bills: set[str]) -> dict:
    """所选单据改用本 PI 的默认规则：清掉单据规则（单据有号时默认规则的前缀须与号上的相同）。"""
    prev = db.one(f"SELECT * FROM {reg_table()} WHERE pi_no = %s", pi)
    if prev is None:
        raise biz(ErrorCode.RULE_PI_DEFAULT_NONE, pi=pi)
    res = _registered(pi, prev)
    check_bills_locked(bills, prev["prefix"], res.spec() if res is not None and res.ready else None)
    xs = sorted(bills)
    gone = sorted(bill_rules(xs))
    if gone:
        db.exec(f"DELETE FROM {bill_table()} WHERE bill_no IN ({marks(len(gone))})", *gone)
        audit.record(
            cu,
            audit.entry(audit.RULE_PI_BIND)
            .pi(pi)
            .info(f"{slot_text()}单据 {util.cut(','.join(gone), 300)} 改用 PI 默认规则 {prev['prefix']}"),
        )
    if res is not None:
        res = replace(res, seq_grow=prefix_grow(prev["prefix"]))
    return {"pi_no": pi, "rule": info(res), "lines": _lines_of_bills(pi, xs), "layer": "DEFAULT"}


def _lines_of_bills(pi: str, bills: list[str]) -> int:
    """所选单据的有效物料行数（失效的不算）。"""
    if not bills:
        return 0
    vrule = line_void.current()
    return sum(
        1
        for r in db.all(
            f"SELECT * FROM sn_prd_mo WHERE pi = %s AND bill_no IN ({marks(len(bills))})", pi, *sorted(bills)
        )
        if not vrule.is_void(r)
    )


def select_for_lines(
    cu: CurrentUser,
    pi_in: str | None,
    lines: list[dict] | None,
    rule_id: int | None,
    custom: dict | None,
    use_default: bool = False,
) -> dict:
    """选定 / 改选所选单据的规则（按单据，勾选的物料行作用于所在的整张单据；物料行不能单独选规则）。
    规则库（rule_id；版本已归属别的 PI 时共用前缀）或自定义（custom；与本 PI 已有的、或前缀的规则在本 PI 下将用的
    版本格式完全相同时登记为那条规则；不同的生成成功后才落库：前缀已有规则时归到它下面，否则新建规则），
    或 use_default：所选单据改用本 PI 的默认规则。登记到哪一层见 _register。
    - lines：点选 / 勾选的物料行（须属本 PI、有写权限）。
    - 起始号（custom.seq_start）记在登记上，只管下一次生成。
    - 流水上限自动突破（custom.seq_grow）按前缀：前缀第一次被选时按这次的选择（不填默认开启），之后在规则库改。
    - 所选单据有号时前缀锁定（RULE_BILL_PREFIX_LOCKED），号全部删掉（或还没生成）可以改选。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    # 与生成、删号、分配、转移共用 PI 操作锁：生成进行中改选时，「单据有号」的判断（check_bills_locked）
    # 看不到还没提交的号，会把登记改成别的前缀，生成提交后号在旧前缀、登记却是新前缀。拿不到锁报 PI_BUSY
    with locks.with_pi_lock(pi), db.tx():
        keys = _line_keys(pi, lines)
        cu.check_write(*{line["org_code"] for _, _, line in keys})
        bills = _bills_of(keys)
        if use_default:
            return _use_default(cu, pi, bills)
        grow = None
        if custom is not None:
            if custom.get("inc_end") is not None:
                custom = _check_inc_custom(cu, pi, custom)
            res = _custom_resolved(SRC_LINE, custom, pi)
            grow = custom.get("seq_grow")
            grow = None if grow is None else bool(grow)
            if res.fail is not None:
                raise res.fail
            check_bills_locked(bills, res.version["prefix"], res.spec())
            start = res.seq_start
            if res.inc is not None:
                # 带识别码：只预显示本 PI 的值（生成时才占用，见 realize）；前缀防重按前缀层文本
                v = res.version
                check_inc(res.inc, int(v["inc_value"]), res.spec(), pi, v["inc_customer"], res.inc_scope)
                own = None
            else:
                own = own_version(pi, res.spec()) or same_format_rule(cu, pi, res.spec())
            if res.inc is not None:
                rid, cj = None, dict(res.custom)
                got = res.inc.text(int(res.version["inc_value"]))
                label = f"custom {format_text(res.spec())} inc={res.inc.head}[{got}]"
            elif own is not None:
                # 前缀、格式与本 PI 已有的版本或规则库里的规则完全相同：登记为那条规则
                _adopt(cu, own.rule, pi, {line["org_code"] for line in _pi_lines(pi)})
                if own.plan == PLAN_SHARE:
                    check_prefix(own.version["prefix"], spec=own.spec(), pi=pi)
                elif own.plan in (PLAN_CLAIM, PLAN_USE):
                    # PLAN_USE：本 PI 已有的版本也查前缀（前缀可能已废弃，见 prefix_abandoned）
                    check_prefix(own.version["prefix"], own.version["id"], own.spec(), pi)
                res = replace(own, seq_start=start)
                rid, cj = own.rule["id"], None
                label = f"{own.rule['rule_code']} v{own.version['version']}"
            else:
                check_prefix(res.version["prefix"], spec=res.spec(), pi=pi)
                rid, cj = None, dict(res.custom)
                label = f"custom {format_text(res.spec())}"
            label += "" if start is None else f" start={seq_label(start, res.spec(), True)}"
        else:
            rule = get_rule(rule_id)
            check_visible(cu, rule)
            pre = resolve(rule, pi, SRC_LINE, fmt=library_fmt(rule))
            if pre.fail is not None:
                raise pre.fail
            check_bills_locked(
                bills,
                pre.version["prefix"] if pre.version is not None else None,
                pre.spec() if pre.version is not None else None,
            )
            res = _resolve_for_select(rule, pi, SRC_LINE)
            rid, cj, start = rule["id"], None, None
            label = f"{rule['rule_code']} v{res.version['version']}"
        layer = _register(cu, pi, bills, res, rid, cj, start, grow, label)
        if res.inc_scope is not None and res.inc_scope.pick is not None:
            _resume_released(res.version["prefix"])
        res = replace(res, seq_grow=prefix_grow(res.version["prefix"]))
        n = len(_pi_lines(pi)) if layer == "PI" else _lines_of_bills(pi, sorted(bills))
        # 重号风险：与别的前缀互为开头时不拦，页面提示（2026-12-15 普通前缀之间，2026-12-16 起含识别码号段）
        risks = overlap_risks(
            res.version["prefix"],
            res.spec(),
            pi,
            grow=res.seq_grow,
            head=None if res.inc is None else res.inc.head,
        )
        return {
            "pi_no": pi,
            "rule": info(res),
            "lines": n,
            "layer": layer,
            "risks": risks,
            "capacity": capacity(res.spec(), res.seq_grow),
        }


def _resume_released(prefix: str) -> None:
    """改选已释放的识别码号段：这个号段的前缀最大号补到原 PI 删掉的号的最大流水（删光号时前缀最大号会退回），
    默认接着原最大号编，原 PI 删掉的流水作为空号段可在「流水」里手动选用（与别的 PI 共用前缀时的空号段相同）。"""
    mx = db.scalar(
        "SELECT GREATEST(COALESCE((SELECT MAX(seq_dec) FROM sn_item_deleted WHERE seq_prefix = %s), 0), "
        "COALESCE((SELECT MAX(seq_dec) FROM sn_item_sub_deleted WHERE seq_prefix = %s), 0))",
        prefix,
        prefix,
    )
    if mx:
        db.exec(
            "UPDATE sn_prefix_counter SET last_seq_dec = GREATEST(last_seq_dec, %s), updated_at = %s WHERE prefix = %s",
            int(mx),
            util.now(),
            prefix,
        )


def _check_inc_custom(cu: CurrentUser, pi: str, custom: dict) -> dict:
    """生成页识别码组件的适用客户（custom.inc_customers；不传按已生效的清单，前缀还没有规则时为本 PI 的客户）：
    校验清单（见 _check_customers；须含本 PI 的客户），前缀已有规则时记下选规则时已生效的清单（inc_base，生成时按
    「加了哪些、删了哪些」叠加到最新的清单上）；改选的已释放号段（inc_pick）须是数字。返回登记用的参数。"""
    c = dict(custom)
    head = util.trim(c.get("prefix"))
    customer = _customer(pi)
    current = inc_customers_of(head)
    if c.get("inc_customers") is None:
        # 没传清单：按已生效的（不在里面时取值报 RULE_INC_CUSTOMER），前缀还没有规则时为本 PI 的客户
        c["inc_customers"] = list(current) if current is not None else ([customer] if customer else [])
    else:
        want = _codes(c["inc_customers"])
        if customer and customer not in want:
            raise biz(ErrorCode.RULE_INC_CUSTOMER_SELF, customer=customer)
        _check_customers(cu, want, list(current) if current is not None else [])
        c["inc_customers"] = want
    c["inc_base"] = None if current is None else list(current)
    if c.get("inc_pick") is not None:
        try:
            c["inc_pick"] = int(c["inc_pick"])
        except (TypeError, ValueError):
            raise biz(ErrorCode.RULE_INC_RANGE_INVALID) from None
    return c


def _check_customers(cu: CurrentUser, want: list[str], before: list[str]) -> None:
    """识别码适用客户：不能为空、最多 INC_CUSTOMERS_MAX 个；新加的须在已同步的订单里出现过；增删的须在操作员授权
    生产组织的订单里（系统管理员不限；授权范围外的客户可见、不能增删）。"""
    if not want:
        raise biz(ErrorCode.RULE_INC_CUSTOMERS_EMPTY)
    if len(want) > INC_CUSTOMERS_MAX:
        raise biz(ErrorCode.RULE_INC_CUSTOMERS_TOO_MANY, max=INC_CUSTOMERS_MAX)
    added = sorted(set(want) - set(before))
    for c in added:
        if not db.exists("SELECT EXISTS(SELECT 1 FROM sn_prd_mo WHERE customer_code = %s)", c):
            raise biz(ErrorCode.RULE_INC_CUSTOMER_UNKNOWN, customer=c)
    if cu.is_admin:
        return
    fsql, fargs = factories.scope_sql(cu.read_factories(None), "org_code")
    for c in sorted(added + sorted(set(before) - set(want))):
        if not db.exists("SELECT EXISTS(SELECT 1 FROM sn_prd_mo WHERE customer_code = %s" + fsql + ")", c, *fargs):
            raise biz(ErrorCode.RULE_INC_CUSTOMER_SCOPE, customer=c)


def _check_pi_scope(cu: CurrentUser, pi: str) -> None:
    """PI 级的规则影响这张 PI 的全部单据：普通操作员须对这张 PI 的全部单据的生产组织都有授权。"""
    if cu.is_admin:
        return
    orgs = set(db.column("SELECT DISTINCT org_code FROM sn_prd_mo WHERE pi = %s", pi))
    cu.check_write(*(orgs or {"-"}))


def bind_pi(cu: CurrentUser, pi_in: str | None, rule_id: int | None) -> dict:
    """给 PI 登记默认规则（规则库规则；同勾选本 PI 全部单据选规则，不带物料行）；版本已归属别的 PI 时共用前缀。"""
    pi = util.trim(pi_in)
    if not pi:
        raise biz(ErrorCode.PI_REQUIRED)
    _check_pi_scope(cu, pi)
    # PI 操作锁：同 select_for_lines
    with locks.with_pi_lock(pi), db.tx():
        rule = get_rule(rule_id)
        check_visible(cu, rule)
        pre = resolve(rule, pi, SRC_PI, fmt=library_fmt(rule))
        if pre.fail is not None:
            raise pre.fail
        bills = eligible_bills(pi)
        check_bills_locked(
            bills,
            pre.version["prefix"] if pre.version is not None else None,
            pre.spec() if pre.version is not None else None,
        )
        res = _resolve_for_select(rule, pi, SRC_PI)
        _register(cu, pi, bills, res, rule["id"], None, None, None, f"{rule['rule_code']} v{res.version['version']}")
        return {"pi_no": pi, "rule": info(replace(res, seq_grow=prefix_grow(res.version["prefix"])))}


def unbind_pi(cu: CurrentUser, pi_in: str | None) -> dict:
    """解除 PI 的默认规则：沿用它（没有单据规则）的单据有号时不能解除（前缀锁定）；单据规则不动。"""
    pi = util.trim(pi_in)
    _check_pi_scope(cu, pi)
    # PI 操作锁：同 select_for_lines（生成进行中解除登记，同样看不到还没提交的号）
    with locks.with_pi_lock(pi), db.tx():
        b = db.one(f"SELECT * FROM {reg_table()} WHERE pi_no = %s FOR UPDATE", pi)
        if b is not None:
            xs = pi_bills(pi)
            own = valid_bill_rules(pi, xs)
            used = bills_used_prefixes([x for x in xs if x not in own])
            if used:
                no = sorted(used)[0]
                raise biz(ErrorCode.RULE_BILL_PREFIX_LOCKED, bill_no=no, prefix=used[no], new="-")
            db.exec(f"DELETE FROM {reg_table()} WHERE pi_no = %s", pi)
            audit.record(
                cu,
                audit.entry(audit.RULE_PI_UNBIND)
                .pi(pi)
                .info(f"{slot_text()}{b['prefix']} rule_id={b['rule_id'] or '-'}"),
            )
    return {"pi_no": pi}


def own_counts(bills, s: int) -> dict[str, int]:
    """单据自己生成、还没删的号（含已转出的）的枚数：单据编号 → 枚数（没有号的不在结果里）。s 为 SLOT2 时数带
    生成的第二 SN 的号（同 bills_used_prefixes 的口径）。"""
    xs = sorted({b for b in bills if b})
    if not xs:
        return {}
    if s == SLOT2:
        rows = db.all(
            "SELECT i.gen_bill_no b, COUNT(*) n FROM sn_item i JOIN sn_item_sub x ON x.item_id = i.id "
            f"WHERE i.gen_bill_no IN ({marks(len(xs))}) AND i.origin = 'GEN' AND x.seq_prefix <> '' "
            "GROUP BY i.gen_bill_no",
            *xs,
        )
    else:
        rows = db.all(
            f"SELECT gen_bill_no b, COUNT(*) n FROM sn_item WHERE gen_bill_no IN ({marks(len(xs))}) "
            "AND origin = 'GEN' GROUP BY gen_bill_no",
            *xs,
        )
    return {r["b"]: int(r["n"]) for r in rows}


def unbind_on_delete(deleting: dict[int, dict[str, int]], pis) -> list[dict]:
    """删号后号已删光、自动解除的登记（2026-12-28；相当于删号时执行一次「解除 PI 绑定」，规则与版本留在规则库）。
    deleting：用途（SLOT1 / SLOT2）→ 生成单据 → 这次要删的、单据自己生成的号的枚数（第二 SN 随号一起删）；
    pis：这次删号拿了 PI 操作锁的 PI，只解除登记在这些 PI 下的。按删号之前的号与登记算（删号确认框、删号事务里
    删号之前各算一次），第一、第二 SN 各按自己的号与登记：
    - 单据规则：单据自己生成的号（含已转出的）这次全部删掉；
    - PI 默认规则：这次删到沿用它的单据，且沿用它的单据的号都删光（同 unbind_pi 的条件）；沿用它、还没生成的
      单据一起失去规则，须重新选规则。
    返回 [{slot, pi_no, bill_no（PI 默认规则为 None）, prefix, rule_id, bills：须号已删光的单据}]。"""
    held = {p for p in pis if p}
    out: list[dict] = []
    for s in (SLOT1, SLOT2):
        counts = {b: int(n) for b, n in (deleting.get(s) or {}).items() if b and n}
        if not counts:
            continue
        with use_slot(s):
            left = own_counts(counts, s)
            gone = {b for b, n in counts.items() if left.get(b, 0) <= n}
            for b, r in sorted(bill_rules(gone).items()):
                if r["pi_no"] in held:
                    out.append(
                        {
                            "slot": s,
                            "pi_no": r["pi_no"],
                            "bill_no": b,
                            "prefix": r["prefix"],
                            "rule_id": r["rule_id"],
                            "bills": [b],
                        }
                    )
            for p in sorted(held):
                d = db.one(f"SELECT * FROM {reg_table()} WHERE pi_no = %s", p)
                if d is None:
                    continue
                xs = pi_bills(p)
                own = valid_bill_rules(p, xs)
                followers = [x for x in xs if x not in own]
                hit = [x for x in followers if x in counts]
                if not hit or any(x not in gone for x in hit):
                    continue
                if bills_used_prefixes([x for x in followers if x not in counts]):
                    continue
                out.append(
                    {
                        "slot": s,
                        "pi_no": p,
                        "bill_no": None,
                        "prefix": d["prefix"],
                        "rule_id": d["rule_id"],
                        "bills": followers,
                    }
                )
    return out


def apply_unbind_on_delete(cu: CurrentUser, plan: list[dict], del_no: str) -> list[dict]:
    """删号事务内、号删掉之后：执行 unbind_on_delete 算出的解除（再确认一次这些单据的号已删光），按「解除 PI 绑定」
    留痕（备注删除单号）。返回实际解除的登记（不带 bills）。"""
    done: list[dict] = []
    for x in plan:
        with use_slot(x["slot"]):
            if bills_used_prefixes(x["bills"]):
                continue
            if x["bill_no"] is None:
                n = db.exec(f"DELETE FROM {reg_table()} WHERE pi_no = %s", x["pi_no"])
            else:
                n = db.exec(f"DELETE FROM {bill_table()} WHERE bill_no = %s AND pi_no = %s", x["bill_no"], x["pi_no"])
            if not n:
                continue
            what = "PI 默认规则" if x["bill_no"] is None else "单据规则"
            audit.record(
                cu,
                audit.entry(audit.RULE_PI_UNBIND)
                .pi(x["pi_no"])
                .bill(x["bill_no"])
                .batch(del_no)
                .info(
                    f"{slot_text()}{x['prefix']} rule_id={x['rule_id'] or '-'} "
                    f"（删号 {del_no} 后号已删光，自动解除{what}）"
                ),
            )
            done.append({k: v for k, v in x.items() if k != "bills"})
    return done


def options(pi: str | None, customer: str | None, facs: tuple[str, ...] | None = None) -> list[dict]:
    """生成页规则库选项（一个前缀一条规则，点选即选前缀）：本 PI 已用过的规则、分类与本 PI 或本 PI 客户相同的标「推荐」
    排前面（分类只用于推荐，不是绑定）；给出本 PI 用这条规则时的版本与处理（plan：SHARE 为共用别的 PI 的前缀），
    以及 custom：本 PI 用它时的配置（页面点选后按它填进「自定义」，同 pi_prefix 的 custom）。
    facs = 授权范围（None = 全部）：只列全局规则和范围内组织的规则。"""
    out = []
    versions = _versions_by_rule()
    vsql, vargs = _visible_sql(facs)
    # 前缀用途只看号（2026-12-28，同 check_role）：不列前缀正被另一用途使用的规则（规则前缀、各版本前缀、识别码号段
    # 上有另一用途的号）；本 PI 另一个 SN 现在有号的前缀也不列（选了会被 RULE2_SAME_PREFIX 拦下；2026-12-29 起按号，
    # 只选了还没生成的照常列出）。另一用途、现在没有号的照常列出，标出最近一次生成的用途（role），排在本用途的规则之后
    seconds = second_prefixes()
    busy = _live_prefixes(SLOT1 if slot() == SLOT2 else SLOT2)
    pair = [h for _, h in _pair_heads(pi)] if pi else []
    for r in db.all("SELECT * FROM sn_rule WHERE 1=1" + vsql + " ORDER BY rule_code", *vargs):
        vs = versions.get(r["id"], [])
        if ({r["prefix"]} | {v["prefix"] for v in vs}) & busy or any(_overlap(h, r["prefix"]) for h in pair):
            continue
        res = _resolve_in(r, vs, pi, SRC_LINE, fmt=library_fmt(r, vs)) if pi else None
        # 推荐：本 PI 已用过的规则（有版本归属本 PI），以及早先分类为本 PI / 本 PI 客户的规则
        recommended = (
            (pi and any(v["claimed_pi"] == pi for v in vs))
            or (r["category_scope"] == PI and r["category_value"] == pi)
            or (r["category_scope"] == CUSTOMER and customer and r["category_value"] == customer)
        )
        t = _current_of(r, vs)
        # 带识别码的规则：本 PI 的客户在适用客户里时推荐
        customers = cust_list(r["inc_customers"])
        recommended = recommended or bool(customer and customer in customers)
        use = res.version if res is not None and res.version is not None else t
        if use is not None and any(_overlap(h, use["prefix"]) for h in pair):
            continue
        item = {
            "rule_id": r["id"],
            "rule_code": r["rule_code"],
            "rule_name": r["rule_name"],
            # 最近一次生成的用途：2 第二 SN / 1 第一 SN / None 还没生成过。与本用途不同的（另一用途、现在没有号的）
            # 排在后面，页面标出用途
            "role": SLOT2 if r["prefix"] in seconds else (SLOT1 if any(v["claimed_pi"] for v in vs) else None),
            "category_scope": r["category_scope"],
            "category_value": r["category_value"],
            "factory_code": r["factory_code"],
            "recommended": bool(recommended),
            "format": None if t is None else format_text(spec_of(t), inc_of(t)),
            # 本 PI 用这条规则时的版本号（页面显示的，只按后缀区分，见 display_no）
            "version": None if use is None else display_no(use, vs),
            # 规则前缀（带识别码的为前缀层文本）
            "prefix": r["prefix"],
            "current_prefix": None if t is None else t["prefix"],
            # 本 PI 用它时的配置（「自定义」组件按它拆回；带识别码时 prefix 为前缀层文本）
            "custom": None
            if use is None
            else _custom_dict(spec_of(use), inc_of(use), customers if inc_of(use) is not None else None),
            # 带识别码：适用客户
            "inc_customers": customers if t is not None and t.get("inc_head") is not None else None,
            "used_pis": len({v["claimed_pi"] for v in vs if v["claimed_pi"] is not None}),
            "plan": None if res is None else res.plan,
            "other_pi": None if res is None else res.other_pi,
            # 带识别码：本 PI 用它时的值与完整前缀（只预显示）；取不到值时 inc_error 为原因（已用完须改前缀等）
            "inc": _inc_json(
                inc_of(t) if res is None or res.inc is None else res.inc,
                None if res is None or res.version is None else res.version.get("inc_value"),
            ),
            "inc_error": None if res is None else _err_json(res.fail),
            # 开始 SN、当前最大 SN 用（见 _fill_sn_range，填完去掉）
            "_sn_prefix": None if use is None else use["prefix"],
            "_sn_spec": None if use is None else spec_of(use),
        }
        out.append(item)
    _fill_sn_range(out)
    out.sort(key=lambda x: (x["role"] not in (None, slot()), not x["recommended"], x["rule_code"]))
    return out


def _fill_sn_range(items: list[dict]) -> None:
    """规则库选项的开始 SN、当前最大 SN：按本 PI 用它时的前缀（带识别码的为本 PI 的号段前缀），取号池里这个前缀
    下流水最小、最大的号（第二 SN 的选项查 sn_item_sub.sn2）。还没有号时 max_sn 为空，start_sn 为按本 PI 用它时的
    配置从流水 1 起的示例号（米数、单位用示例值），start_sample 为 True。"""
    table, col = ("sn_item_sub", "sn2") if slot() == SLOT2 else ("sn_item", "sn")
    ps = sorted({x["_sn_prefix"] for x in items if x["_sn_prefix"]})
    found: dict[str, tuple[str | None, str | None]] = {}
    if ps:
        rows = db.all(
            f"SELECT i.seq_prefix, i.seq_dec, i.{col} AS sn, g.mn, g.mx FROM {table} i JOIN ("
            f"SELECT seq_prefix, MIN(seq_dec) mn, MAX(seq_dec) mx FROM {table} WHERE seq_prefix IN ({marks(len(ps))}) "
            "GROUP BY seq_prefix) g ON i.seq_prefix = g.seq_prefix AND (i.seq_dec = g.mn OR i.seq_dec = g.mx)",
            *ps,
        )
        for r in rows:
            lo, hi = found.get(r["seq_prefix"], (None, None))
            found[r["seq_prefix"]] = (
                r["sn"] if r["seq_dec"] == r["mn"] else lo,
                r["sn"] if r["seq_dec"] == r["mx"] else hi,
            )
    for x in items:
        p = x.pop("_sn_prefix")
        spec = x.pop("_sn_spec")
        lo, hi = found.get(p, (None, None)) if p else (None, None)
        x["start_sample"] = lo is None
        if lo is None and spec is not None:
            try:
                lo = codec.format_sn(1, spec, SAMPLE_LENGTH, SAMPLE_UNIT, SAMPLE_ATTACH)
            except (codec.SeqOverflow, ValueError):
                lo = None
        x["start_sn"] = lo
        x["max_sn"] = hi


# ================================================================== 生成事务内落库


def time_code() -> str:
    """默认规则编码：8 位时间哈希（当前时间纳秒的 SHA-256 前 8 位，大写十六进制）。"""
    return hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:8].upper()


def custom_code(c: dict | None) -> str:
    """自定义规则参数里的规则编码（选填）：格式不符报 RULE_CODE_INVALID；不填为空串。"""
    code = util.trim((c or {}).get("rule_code"))
    if code and not _CODE.match(code):
        raise biz(ErrorCode.RULE_CODE_INVALID)
    return code


def _custom_names(res: Resolved) -> tuple[str, str]:
    """自定义规则存入规则库时的编码与名称（名称与编码相同，页面只显示编码）：按生成页填的规则编码，不填为
    8 位时间哈希；与已有编码相同时不拦截，自动加 -v1、-v2…（规则编码唯一）。"""
    stem = custom_code(res.custom) or time_code()
    code = stem
    k = 0
    while db.exists("SELECT EXISTS(SELECT 1 FROM sn_rule WHERE rule_code = %s)", code):
        k += 1
        tail = f"-v{k}"
        code = stem[: 64 - len(tail)] + tail
    return code, code


#: realize 期间这次生成的物料行（_bind_rule 按它找登记）
_REALIZE_LINES: contextvars.ContextVar[list[tuple[str, int]] | None] = contextvars.ContextVar(
    "sn_realize_lines", default=None
)


def _bind_rule(pi: str, rule_id: int, spec: codec.Spec | None = None) -> None:
    """自定义规则存入规则库后：这次生成用的登记改记为这条规则（前缀、起始号不变）——所选单据的单据规则，没有单据规则的
    单据用的 PI 默认规则；本 PI 别的单据登记了同一个自定义规则（参数完全相同）的也一起改，免得之后再存一次。
    spec（普通规则）：登记记住流水格式（reg_pin，2026-12-16 同一前缀下各单据可以用不同的格式）。"""
    lines = _REALIZE_LINES.get() or []
    bills = sorted({no for no, _ in lines})
    own = valid_bill_rules(pi, bills)
    customs = {r["custom_json"] for r in own.values() if r["rule_id"] is None and r["custom_json"]}
    if not bills or any(b not in own for b in bills):
        d = pi_rule(pi)
        if d is not None and d["rule_id"] is None and d["custom_json"]:
            customs.add(d["custom_json"])
    if not customs:
        return
    cs = sorted(customs)
    db.exec(
        f"UPDATE {reg_table()} SET rule_id = %s, custom_json = %s WHERE pi_no = %s AND rule_id IS NULL "
        f"AND custom_json IN ({marks(len(cs))})",
        rule_id,
        pin_json(spec),
        pi,
        *cs,
    )
    db.exec(
        f"UPDATE {bill_table()} SET rule_id = %s, custom_json = %s WHERE rule_id IS NULL "
        f"AND custom_json IN ({marks(len(cs))}) AND (pi_no = %s"
        + ("" if not bills else f" OR bill_no IN ({marks(len(bills))})")
        + ")",
        rule_id,
        pin_json(spec),
        *cs,
        pi,
        *bills,
    )


def realize(cu: CurrentUser, pi: str, res: Resolved, lines: list[tuple[str, int]]) -> dict:
    """生成事务内：把本次要用的版本落库（见 _realize）。"""
    tok = _REALIZE_LINES.set(list(lines))
    try:
        return _realize(cu, pi, res, lines)
    finally:
        _REALIZE_LINES.reset(tok)


def _realize(cu: CurrentUser, pi: str, res: Resolved, lines: list[tuple[str, int]]) -> dict:
    """生成事务内：把本次要用的版本落库、标记已使用并归属本 PI，返回版本行。
    自定义规则（PLAN_NEW）这时才落库（生成失败或取消不留）：前缀已有规则时归到那条规则下（_attach），前缀是新的才
    新建规则；PI 登记改记为这条规则。
    与预演时的判断不一致（期间被别的 PI 先用、前缀被占用）时报预演已失效。
    带识别码的规则：这时才占用本 PI 的自增值（见 _realize_inc）。
    前缀用途：前缀正被另一用途使用（另一用途先生成了）时报错，须重新选规则；通过后记下这次生成的用途（mark_role）。
    同一前缀两种用途的生成串行：生成事务开头已拿规则前缀（带识别码的为前缀层文本）的前缀锁，见 generate。"""
    if res.fail is not None:
        raise res.fail
    check_slot_use(pi, res)
    mark_role(cu, role_key(res))
    if res.inc is not None and res.plan in (PLAN_NEW, PLAN_INC):
        return _realize_inc(cu, pi, res, lines)
    if res.plan == PLAN_NEW:
        spec = res.spec()
        err = codec.validate(spec)
        if err is not None:
            raise biz(err)
        from app.modules.order.services import orders

        orgs = {r["org_code"] for r in _pi_lines(pi)} | (orders.bill_orgs(no for no, _ in lines) - {"-"})
        check_prefix(spec.prefix, spec=spec, pi=pi, gen=True)
        # 一个前缀一条规则：前缀已有规则（含选定后别的 PI 先用这个前缀生成、存入规则库的）时归到它下面
        found = _rule_of_prefix_latest(spec.prefix)
        if found is not None:
            return _attach(cu, pi, found["id"], spec, orgs)
        code, name = _custom_names(res)
        # 自定义规则归属本 PI 的生产组织（一个 PI 一个规则，全部物料行都用它；都在同一个组织时归该组织，
        # 否则为全局规则，各组织都能看到）
        owner = next(iter(orgs)) if len(orgs) == 1 else None
        rid = _insert_rule(
            cu, code, name, spec, (PI, pi), " (自定义规则，生成成功后存入规则库)", claimed_pi=pi, factory=owner
        )
        _bind_rule(pi, rid, spec)
        return db.one("SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = 1", rid)
    if res.version is None:
        raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    if res.plan == PLAN_SHARE:
        return share_version(cu, pi, res.rule, res.version)
    if res.version["claimed_pi"] is None:
        # 首次归属本 PI：前缀不能与别的 PI 的前缀相同或一个是另一个的开头
        check_prefix(res.version["prefix"], res.version["id"], spec_of(res.version), pi, gen=True)
    n = db.exec(
        "UPDATE sn_rule_version SET used = 1, claimed_pi = %s WHERE id = %s AND (claimed_pi IS NULL OR claimed_pi = "
        "%s)",
        pi,
        res.version["id"],
        pi,
    )
    if n == 0 and not db.exists(
        "SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE id = %s AND claimed_pi = %s)", res.version["id"], pi
    ):
        raise biz(ErrorCode.GEN_PREVIEW_CHANGED)
    _follow_released(cu, pi, res.version)
    return db.one("SELECT * FROM sn_rule_version WHERE id = %s", res.version["id"])


def _follow_released(cu: CurrentUser, pi: str, v: dict) -> None:
    """生成事务内：本 PI 沿用自己的某个流水格式的版本（2026-12-16 同一前缀下可以有几种），这种格式与规则的当前版本
    不同、且前缀已腾空、只归本 PI（prefix_released）时，规则的当前版本改回这一版（与 _attach 的沿用相同：
    前缀腾空后换格式、再删光改回原格式）。识别码版本、上限自动突破的版本不动。"""
    b = base_of(v)
    if b["id"] != v["id"] or inc_of(v) is not None:
        return
    rule = db.one("SELECT * FROM sn_rule WHERE id = %s FOR UPDATE", v["rule_id"])
    if rule is None or rule["current_version"] == v["version"]:
        return
    t = db.one("SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = %s", rule["id"], rule["current_version"])
    if t is None or inc_of(t) is not None or version_lock(t) == version_lock(v):
        return
    if not prefix_released(v["prefix"], pi):
        return
    db.exec("UPDATE sn_rule SET current_version = %s WHERE id = %s", v["version"], rule["id"])
    audit.record(
        cu,
        audit.entry(audit.RULE_PREFIX_VERSION)
        .pi(pi)
        .info(f"{rule['rule_code']} 沿用 v{v['version']}，前缀 {v['prefix']} 已腾空，当前版本改为 v{v['version']}"),
    )


def _rule_of_prefix_latest(prefix: str) -> dict | None:
    """生成事务内找前缀的规则：先按本事务所见，没有时再按最新已提交的（本事务的快照可能早于别的 PI 用这个前缀
    生成、新建规则的提交；同前缀的提交已由前缀锁排在前面）。不加锁读，免得对还不存在的前缀锁住索引间隙。"""
    r = rule_of_prefix(prefix)
    if r is None:
        with db.new_tx():
            r = rule_of_prefix(prefix)
    return r


def _attach(cu: CurrentUser, pi: str, rule_id: int, spec: codec.Spec, orgs: set[str]) -> dict:
    """生成事务内：自定义规则的前缀已有规则，归到这条规则下，返回本 PI 用的版本（已用、归属本 PI）：
    - 本 PI 在这条规则下已有完全同格式的版本（不算上限自动突破的）：沿用（更新 updated_at，之后按它解析）；
    - 规则的当前版本尚未归属、格式正是 spec：首次归属本 PI；
    - 否则为本 PI 另出一版（同前缀，米数、单位、后缀按本 PI 的；不改规则的当前版本）。
    规则属于别的生产组织、本 PI 有别的组织的单据时改为全局规则（各组织都能看到、选用）。PI 登记改记为这条规则。
    锁住规则行（已存在的行，只锁这一行），与规则库改版、别的 PI 另出版本排队（版本号不撞）。"""
    rule = db.one("SELECT * FROM sn_rule WHERE id = %s FOR UPDATE", rule_id)
    now = util.now()
    mine = db.all("SELECT * FROM sn_rule_version WHERE rule_id = %s AND claimed_pi = %s ORDER BY id DESC", rule_id, pi)
    hit = next((v for v in mine if spec_of(v) == spec and base_of(v)["id"] == v["id"]), None)
    t = db.one(
        "SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = %s FOR UPDATE",
        rule_id,
        rule["current_version"],
    )
    # 流水格式（进制、流水位数、字符表）与当前版本不同：2026-12-16 起同一前缀下可以有几种（不同 PI、不同单据），
    # 为本 PI 另出这种格式的版本，规则的当前版本不变。前缀已腾空、只归本 PI 时与原来相同：规则的当前版本
    # 跟着换成本 PI 这次用的版本，之后别的 PI 选这条规则按新格式共用，旧格式的版本只留作已删号的记录。
    # 附件项次段不同（2026-12-16 变更（六）起同一前缀下可以不同）同样另出版本、不换当前版本
    other_fmt = t is not None and not same_seq_format(spec_of(t), spec)
    reformat = other_fmt and prefix_released(spec.prefix, pi)
    # 规则当前是识别码规则：只有前缀层已腾空、只归本 PI（inc_head_released）或已废弃时才过得了 check_prefix，
    # 本 PI 删光号后同前缀改用普通规则。规则跟着改回普通规则：当前版本换成本 PI 这次用的，清掉适用客户
    from_inc = t is not None and inc_of(t) is not None
    # 同名的识别码规则在先、前缀层还在用（没腾空、没废弃）：普通版本挂在这条规则下，当前版本、适用客户都不变
    # （2026-12-16）。本 PI 已有的普通版本照常沿用；没有时另出一版（不记 derived_from，与识别码版本无关）
    beside = from_inc and not _inc_head_skip(inc_of(t).head, pi)
    if beside:
        reformat = False
        mine_plain = [v for v in mine if v.get("inc_head") is None]
        hit = next((v for v in mine_plain if spec_of(v) == spec and base_of(v)["id"] == v["id"]), None)
    elif from_inc:
        reformat = True
        db.exec("UPDATE sn_rule SET inc_customers = NULL WHERE id = %s", rule_id)
    if hit is not None:
        db.exec("UPDATE sn_rule_version SET used = 1, updated_at = %s WHERE id = %s", now, hit["id"])
        vid = hit["id"]
        note = f"沿用 v{hit['version']}"
        if reformat:
            db.exec("UPDATE sn_rule SET current_version = %s WHERE id = %s", hit["version"], rule_id)
            note += f"，前缀已腾空，当前版本改为 v{hit['version']}"
    else:
        claimed = (
            t is not None
            and t["claimed_pi"] is None
            and spec_of(t) == spec
            and db.exec(
                "UPDATE sn_rule_version SET used = 1, claimed_pi = %s, updated_at = %s "
                "WHERE id = %s AND claimed_pi IS NULL",
                pi,
                now,
                t["id"],
            )
            > 0
        )
        if claimed:
            vid = t["id"]
            note = f"首次归属 v{t['version']}"
        else:
            n = _next_version(rule_id)
            # 换格式另出的版本不记 derived_from（同前缀、位数不同时会被当成上限自动突破的版本，见 is_grow_version）
            vid = _insert_version(
                cu,
                rule_id,
                n,
                spec,
                now,
                used=True,
                claimed_pi=pi,
                derived_from=None if t is None or other_fmt or beside else t["id"],
            )
            note = f"v{n} {describe(spec)}" + ("，与同名的识别码规则共用这条规则，当前版本不变" if beside else "")
            if reformat:
                db.exec("UPDATE sn_rule SET current_version = %s WHERE id = %s", n, rule_id)
                note += f"，前缀已腾空、{'识别码改为普通规则' if from_inc else '换了流水格式'}，当前版本改为 v{n}"
    if rule["factory_code"] is not None and not orgs <= {rule["factory_code"]}:
        db.exec("UPDATE sn_rule SET factory_code = NULL WHERE id = %s", rule_id)
    audit.record(
        cu,
        audit.entry(audit.RULE_PREFIX_VERSION)
        .pi(pi)
        .info(f"{rule['rule_code']} {note} (自定义规则前缀 {spec.prefix} 已有规则，归到它下面，归属 {pi})"),
    )
    _bind_rule(pi, rule_id, spec)
    return db.one("SELECT * FROM sn_rule_version WHERE id = %s", vid)


def _realize_inc(cu: CurrentUser, pi: str, res: Resolved, lines: list[tuple[str, int]]) -> dict:
    """生成事务内：占用本 PI 的识别码值，落库为本 PI 的版本（前缀为完整的「前缀 + 识别码 + 固定字符」）。
    先拿识别码前缀锁，按最新已提交的数据再确认这个值（期间被别的 PI 先生成占走时报 RULE_INC_TAKEN）。
    一个前缀一条规则：这个识别码前缀已有规则时，本 PI 待生效的适用客户增删这时叠加到最新的清单上
    （见 _apply_customers），
    再在它下面为本 PI 另出版本（不改当前版本，当前版本即第一张 PI 的配置）；还没有时（第一张 PI，自定义规则）存入规则库
    （编码见 _custom_names），适用客户为本 PI 定的清单，当前版本即本 PI 的版本。
    改选已释放号段时原 PI 的号段写入释放标记。
    PI 登记改记为这条规则。"""
    from app.modules.order.services import orders

    inc = res.inc
    assert inc is not None and res.version is not None
    spec = res.spec()
    err = codec.validate(spec)
    if err is not None:
        raise biz(err)
    value = int(res.version["inc_value"])
    customer = res.version.get("inc_customer")
    scope = res.inc_scope or inc_scope(inc.head, customer)
    check_inc(inc, value, spec, pi, customer, scope, gen=True)
    orgs = {r["org_code"] for r in _pi_lines(pi)} | (orders.bill_orgs(no for no, _ in lines) - {"-"})
    found = _rule_of_prefix_latest(inc.head)
    if found is None:
        code, name = _custom_names(res)
        owner = next(iter(orgs)) if len(orgs) == 1 else None
        rid = _insert_rule(
            cu,
            code,
            name,
            spec,
            (PI, pi),
            f" (自定义规则，生成成功后存入规则库；前缀 {inc.head} 识别码取 {inc.text(value)}，"
            f"适用客户 {_names(scope.allowed)})",
            claimed_pi=pi,
            factory=owner,
            inc=inc,
            inc_value=value,
            inc_customer=customer,
        )
        db.exec("UPDATE sn_rule SET inc_customers = %s WHERE id = %s", cust_text(scope.allowed), rid)
        _bind_rule(pi, rid)
        return db.one("SELECT * FROM sn_rule_version WHERE rule_id = %s AND version = 1", rid)
    rule = db.one("SELECT * FROM sn_rule WHERE id = %s FOR UPDATE", found["id"])
    # 同名的普通规则在先、还在用（没腾空、没废弃）：识别码版本挂在这条规则下，当前版本不换（2026-12-16，见 _beside）
    beside = inc_of(current_version(rule)) is None and _plain_in_use(rule, pi)
    if inc_of(current_version(rule)) is None and not beside:
        return _inc_onto_plain(cu, pi, rule, inc, value, customer, spec, scope, orgs)
    if beside and rule["inc_customers"] is None:
        # 这条规则下第一张用识别码的 PI：适用客户为本 PI 定的清单（同第一张 PI 新建识别码规则）
        db.exec("UPDATE sn_rule SET inc_customers = %s WHERE id = %s", cust_text(scope.allowed), rule["id"])
    elif scope.add or scope.remove:
        latest = cust_list(rule["inc_customers"])
        after = sorted((set(latest) | set(scope.add)) - set(scope.remove))
        if customer not in after:
            raise biz(ErrorCode.RULE_INC_CUSTOMER, prefix=inc.head, customers=_names(after))
        if not after:
            raise biz(ErrorCode.RULE_INC_CUSTOMERS_EMPTY)
        if len(after) > INC_CUSTOMERS_MAX:
            raise biz(ErrorCode.RULE_INC_CUSTOMERS_TOO_MANY, max=INC_CUSTOMERS_MAX)
        _apply_customers(cu, rule, latest, after, by_pi=pi)
    # 前缀层已腾空、只归本 PI（删光号后自定义：可改流水格式、附件项次、识别码位数）：规则的当前版本跟着换成本 PI
    # 这次用的（之后别的 PI 选这条规则按新配置取值），同 _attach 的换格式
    free = inc_head_released(inc.head, pi)
    # 改选已释放的号段：原 PI 的号段写入释放标记（之后不再算它的，也不因它的客户加回来而归还）
    db.exec(
        "UPDATE sn_rule_version SET inc_released = 1 WHERE inc_head = %s AND inc_value = %s AND claimed_pi <> %s",
        inc.head,
        value,
        pi,
    )
    # 本 PI 在这个前缀下已有完全同格式、同一个值的版本（号全删掉后重选）：沿用，不另出
    # 前缀层已腾空时只沿用本 PI 最新的那一版：本 PI 的值、位数按最新的号段算（inc_pick、_own_inc），改回旧配置时另出
    # 一版，免得最新的号段与实际用的位数不同
    for i, v in enumerate(
        db.all(
            "SELECT * FROM sn_rule_version WHERE rule_id = %s AND claimed_pi = %s AND inc_head = %s "
            "AND inc_released = 0 ORDER BY id DESC",
            rule["id"],
            pi,
            inc.head,
        )
    ):
        if free and i > 0:
            break
        if spec_of(v) == spec and base_of(v)["id"] == v["id"]:
            if free and not beside and v["version"] != rule["current_version"]:
                db.exec("UPDATE sn_rule SET current_version = %s WHERE id = %s", v["version"], rule["id"])
            _bind_rule(pi, rule["id"])
            return v
    # 同名的普通规则在先时识别码部分以这条规则下最早的识别码版本为准（_inc_template）
    t = _inc_template(_versions_of(rule["id"])) if beside else current_version(rule)
    n = _next_version(rule["id"])
    vid = _insert_version(
        cu,
        rule["id"],
        n,
        spec,
        util.now(),
        used=True,
        claimed_pi=pi,
        # 前缀层已腾空时换的配置不记 derived_from（同号段、位数不同时会被当成上限自动突破的版本）
        derived_from=None if t is None or free else t["id"],
        inc=inc,
        inc_value=value,
        inc_customer=customer,
    )
    if free and not beside:
        db.exec("UPDATE sn_rule SET current_version = %s WHERE id = %s", n, rule["id"])
    # 适用客户的各 PI 共用这条规则：别的生产组织的 PI 也用到时改为全局规则（各组织都能看到、选用）
    if rule["factory_code"] is not None and not orgs <= {rule["factory_code"]}:
        db.exec("UPDATE sn_rule SET factory_code = NULL WHERE id = %s", rule["id"])
    audit.record(
        cu,
        audit.entry(audit.RULE_PREFIX_VERSION)
        .pi(pi)
        .customer(customer)
        .info(
            f"{rule['rule_code']} v{n} {describe(spec)} (前缀 {inc.head} 识别码取 {inc.text(value)}，归属 {pi}"
            + ("；与同名的普通规则共用这条规则，当前版本不变" if beside else "")
            + ")"
        ),
    )
    _bind_rule(pi, rule["id"])
    return db.one("SELECT * FROM sn_rule_version WHERE id = %s", vid)


def _plain_in_use(rule: dict, pi: str) -> bool:
    """规则下的普通版本还在用：有普通版本的前缀没腾空（prefix_released，按 pi）、也没废弃（prefix_abandoned）。
    这时同名的识别码版本挂在这条规则下、当前版本不换（_realize_inc）；都已腾空 / 废弃时同原来改用识别码
    （_inc_onto_plain）。"""
    ps = db.column("SELECT DISTINCT prefix FROM sn_rule_version WHERE rule_id = %s AND inc_head IS NULL", rule["id"])
    return any(not _plain_skip(p, pi) for p in ps)


def _inc_onto_plain(
    cu: CurrentUser,
    pi: str,
    rule: dict,
    inc: Inc,
    value: int,
    customer: str | None,
    spec: codec.Spec,
    scope: IncScope,
    orgs: set[str],
) -> dict:
    """生成事务内（_realize_inc，规则行已锁）：识别码前缀层 inc.head 已有规则、但还是普通规则（当前版本不带识别码），
    且规则下的普通版本都已腾空、只归本 PI 或已废弃（_plain_in_use 为假），典型的是本 PI 删光号后同前缀改用识别码。
    普通版本还在用时不走这里：识别码版本挂在规则下、当前版本不换（2026-12-16，见 _realize_inc）。
    一个前缀一条规则：仍用这条规则，为本 PI 另出带识别码的版本，当前版本换成它（之后别的 PI 选这条
    规则按识别码取值），适用客户为本 PI 定的清单（同第一张 PI 新建识别码规则）；旧的普通版本只留作已删号的记录。"""
    n = _next_version(rule["id"])
    vid = _insert_version(
        cu,
        rule["id"],
        n,
        spec,
        util.now(),
        used=True,
        claimed_pi=pi,
        derived_from=None,
        inc=inc,
        inc_value=value,
        inc_customer=customer,
    )
    db.exec(
        "UPDATE sn_rule SET current_version = %s, inc_customers = %s WHERE id = %s",
        n,
        cust_text(scope.allowed),
        rule["id"],
    )
    if rule["factory_code"] is not None and not orgs <= {rule["factory_code"]}:
        db.exec("UPDATE sn_rule SET factory_code = NULL WHERE id = %s", rule["id"])
    audit.record(
        cu,
        audit.entry(audit.RULE_PREFIX_VERSION)
        .pi(pi)
        .customer(customer)
        .info(
            f"{rule['rule_code']} v{n} {describe(spec)} (前缀 {inc.head} 已腾空，改用识别码取 {inc.text(value)}，"
            f"当前版本改为 v{n}，适用客户 {_names(scope.allowed)}，归属 {pi})"
        ),
    )
    _bind_rule(pi, rule["id"])
    return db.one("SELECT * FROM sn_rule_version WHERE id = %s", vid)


# ================================================================== 识别码适用客户


def _inc_regs(rule: dict) -> list[dict]:
    """登记在这个识别码前缀上的登记（规则库规则登记为这条规则，或自定义规则的前缀层是它）：PI 默认规则与单据规则，
    单据规则带 bill_no（PI 默认规则的 bill_no 为空）；slot 为登记的用途。前缀用途只看号（2026-12-28），同一前缀可以
    同时有第一 SN 与第二 SN 的登记（选了还没生成），两边都列。"""
    head = rule["prefix"]
    out = []
    for s in (SLOT1, SLOT2):
        for r in db.all(
            f"SELECT '' bill_no, {REG_COLS} FROM {reg_table(s)} WHERE prefix LIKE %s "
            f"UNION ALL SELECT bill_no, {REG_COLS} FROM {bill_table(s)} WHERE prefix LIKE %s",
            util.like_prefix(head),
            util.like_prefix(head),
        ):
            r["slot"] = s
            if r["rule_id"] is not None:
                # 登记的前缀正是前缀层文本的是同名的普通规则（2026-12-16，同名的普通与识别码挂在同一条规则下），不算
                if int(r["rule_id"]) == int(rule["id"]) and r["prefix"] != head:
                    out.append(r)
                continue
            c = json.loads(r["custom_json"] or "{}")
            if c.get("inc_end") is not None and util.trim(c.get("prefix")) == head:
                out.append(r)
    return out


def _customer_impact(rule: dict, before: list[str], after: list[str], by_pi: str | None = None) -> list[dict]:
    """改适用客户的影响（按 PI）：被删除的客户下——号段上还有号的不动（KEEP）；号已全删掉的号段释放（RELEASE）；
    登记在这个前缀上、本 PI 现在没有号的解除登记（UNBIND）。加回来的客户下号已全删掉的号段释放（取新的值）。
    by_pi：执行修改的 PI（生成页），不算它。"""
    removed, added = set(before) - set(after), set(after) - set(before)
    if not removed and not added:
        return []
    head = rule["prefix"]
    memo: dict[str, bool] = {}
    out: dict[str, dict] = {}
    for r in _inc_rows(head):
        if r["inc_released"] or r["claimed_pi"] == by_pi:
            continue
        cust = r["inc_customer"] or ""
        if cust not in removed and cust not in added:
            continue
        x = out.setdefault(
            r["claimed_pi"],
            {"pi_no": r["claimed_pi"], "customer": cust, "prefix": r["prefix"], "actions": []},
        )
        act = "KEEP" if _live(r["prefix"], memo) else "RELEASE"
        if cust in added and act == "KEEP":
            continue
        if act not in x["actions"]:
            x["actions"].append(act)
    for reg in _inc_regs(rule):
        p = reg["pi_no"]
        if p == by_pi:
            continue
        cust = _customer(p) or ""
        with use_slot(reg["slot"]):
            free = pi_used_prefix(p) is None
        if cust in removed and free:
            x = out.setdefault(p, {"pi_no": p, "customer": cust, "prefix": reg["prefix"], "actions": []})
            if "UNBIND" not in x["actions"]:
                x["actions"].append("UNBIND")
    return [x for x in sorted(out.values(), key=lambda x: x["pi_no"]) if x["actions"]]


def _apply_customers(
    cu: CurrentUser, rule: dict, before: list[str], after: list[str], by_pi: str | None = None
) -> dict:
    """事务内（已拿识别码前缀锁）：适用客户改为 after，并执行影响（_customer_impact）：释放号段、解除登记，留痕。"""
    head = rule["prefix"]
    impact = _customer_impact(rule, before, after, by_pi)
    released, unbound = [], []
    for x in impact:
        if "RELEASE" in x["actions"]:
            db.exec(
                "UPDATE sn_rule_version SET inc_released = 1 WHERE inc_head = %s AND claimed_pi = %s "
                "AND inc_value IS NOT NULL",
                head,
                x["pi_no"],
            )
            released.append(f"{x['pi_no']}({x['prefix']})")
        if "UNBIND" in x["actions"]:
            # 解除本 PI 登记在这个识别码前缀上的 PI 默认规则与单据规则（按登记的用途；登记在别的前缀上的单据不动）
            for reg in _inc_regs(rule):
                if reg["pi_no"] != x["pi_no"]:
                    continue
                if reg["bill_no"]:
                    db.exec(f"DELETE FROM {bill_table(reg['slot'])} WHERE bill_no = %s", reg["bill_no"])
                else:
                    db.exec(f"DELETE FROM {reg_table(reg['slot'])} WHERE pi_no = %s", reg["pi_no"])
            unbound.append(x["pi_no"])
            audit.record(
                cu,
                audit.entry(audit.RULE_PI_UNBIND)
                .pi(x["pi_no"])
                .customer(x["customer"])
                .info(f"{x['prefix']} (识别码前缀 {head} 删除客户 {x['customer']}，解除规则登记)"),
            )
    db.exec(
        "UPDATE sn_rule SET inc_customers = %s, updated_by = %s, updated_at = %s WHERE id = %s",
        cust_text(after),
        cu.emp_no,
        util.now(),
        rule["id"],
    )
    added, removed = sorted(set(after) - set(before)), sorted(set(before) - set(after))
    audit.record(
        cu,
        audit.entry(audit.RULE_UPDATE)
        .pi(by_pi)
        .info(
            f"{rule['rule_code']} 识别码前缀 {head} 适用客户 {_names(before)} -> {_names(after)}"
            + (f"；加 {_names(added)}" if added else "")
            + (f"；删 {_names(removed)}" if removed else "")
            + (f"；释放号段 {_names(released)}" if released else "")
            + (f"；解除 PI {_names(unbound)} 的规则登记" if unbound else "")
        ),
    )
    return {"customers": list(after), "added": added, "removed": removed, "released": released, "unbound": unbound}


def _inc_rule(cu: CurrentUser, rule_id: int, lock: bool = False) -> dict:
    r = get_rule(rule_id, lock=lock)
    check_visible(cu, r)
    # 当前版本带识别码才是识别码规则（前缀层腾空后改回普通规则的不算，见 _attach）；同名的普通规则在先、识别码版本
    # 挂在它下面的（2026-12-16，见 _realize_inc）也算：适用客户记在这条规则上
    if inc_of(current_version(r)) is None and not _beside_inc(r):
        raise biz(ErrorCode.RULE_NOT_INC, rule_code=r["rule_code"])
    return r


def _beside_inc(r: dict) -> bool:
    """当前版本是普通版本、同名的识别码版本挂在这条规则下（已有适用客户）。"""
    return r["inc_customers"] is not None and db.exists(
        "SELECT EXISTS(SELECT 1 FROM sn_rule_version WHERE rule_id = %s AND inc_head = %s)", r["id"], r["prefix"]
    )


def inc_customers_impact(cu: CurrentUser, rule_id: int, customers: list[str] | None, pi: str | None = None) -> dict:
    """改识别码适用客户前查看影响（删除客户前弹窗列出）：受影响的 PI 与处理（KEEP / RELEASE / UNBIND）。
    pi：生成页本 PI（它自己不算）。"""
    r = _inc_rule(cu, rule_id)
    before = cust_list(r["inc_customers"])
    after = _codes(customers)
    return {"customers": before, "impact": _customer_impact(r, before, after, util.trim(pi) or None)}


def set_inc_customers(cu: CurrentUser, rule_id: int, customers: list[str] | None) -> dict:
    """规则库页面改识别码适用客户：保存即生效（本 PI 生成成功才生效的是生成页的修改）。校验同生成页（不能为空、
    最多 30 个、新加的须在已同步的订单里、增删的须在授权组织的订单里），执行影响（释放号段、解除登记）并留痕。"""
    with db.tx():
        r = _inc_rule(cu, rule_id, lock=True)
        locks.hold_prefixes([_inc_lock_key(r["prefix"])])
        before = cust_list(r["inc_customers"])
        after = _codes(customers)
        _check_customers(cu, after, before)
        out = _apply_customers(cu, r, before, after) if after != before else {"customers": before}
    return {"rule": view(get_rule(rule_id)), **out}


def share_version(cu: CurrentUser, pi: str, rule: dict, t: dict) -> dict:
    """生成事务内：规则当前版本 t 已归属别的 PI，本 PI 共用它的前缀：另出同前缀、同格式、归属本 PI 的版本
    （derived_from = t；与上限自动突破另出的版本区分：位数相同）。已有则沿用。
    号不重靠流水：同一前缀下各 PI 共用一套流水，接在前缀最大号之后（generate）。"""
    db.one("SELECT id FROM sn_rule WHERE id = %s FOR UPDATE", rule["id"])
    v = db.one(
        "SELECT * FROM sn_rule_version WHERE rule_id = %s AND derived_from = %s AND prefix = %s AND seq_len = %s "
        "AND claimed_pi = %s",
        rule["id"],
        t["id"],
        t["prefix"],
        t["seq_len"],
        pi,
    )
    if v is not None:
        return v
    spec = spec_of(t)
    check_prefix(spec.prefix, spec=spec, pi=pi, gen=True)
    n = _next_version(rule["id"])
    vid = _insert_version(cu, rule["id"], n, spec, util.now(), used=True, claimed_pi=pi, derived_from=t["id"])
    audit.record(
        cu,
        audit.entry(audit.RULE_PREFIX_VERSION)
        .pi(pi)
        .info(
            f"{rule['rule_code']} v{n} {describe(spec)} "
            f"(共用 v{t['version']} 的前缀，同 PI {t['claimed_pi']}，归属 {pi})"
        ),
    )
    return db.one("SELECT * FROM sn_rule_version WHERE id = %s", vid)


# ================================================================== 进制流水显示


# 已被号引用的版本参数不可变，可放心缓存
_spec_cache: dict[int, codec.Spec | None] = {}
_cache_lock = threading.Lock()


def _forget(version_id: int) -> None:
    with _cache_lock:
        _spec_cache.pop(version_id, None)


def cached_spec(version_id: int | None) -> codec.Spec | None:
    # 0 = SN 导入的号（没有规则）：不查库
    if not version_id:
        return None
    with _cache_lock:
        if version_id in _spec_cache:
            return _spec_cache[version_id]
    v = db.one("SELECT * FROM sn_rule_version WHERE id = %s", version_id)
    s = None if v is None else spec_of(v)
    if s is not None:
        with _cache_lock:
            _spec_cache[version_id] = s
    return s


def seq_text(version_id: int | None, seq_dec: int | None) -> str:
    s = cached_spec(version_id)
    if s is None or seq_dec is None:
        return ""
    try:
        return codec.encode_seq(seq_dec, s)
    except (codec.SeqOverflow, ValueError):
        return ""
