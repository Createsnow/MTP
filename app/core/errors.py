"""业务错误码：默认 HTTP 状态 + 中文模板（{name} 为参数占位）。

前端 locales/errors.*.json 必须有同名词条且占位一致（tests/test_unit.py::test_every_error_code_translated 校验）；
新增错误码时在 frontend/scripts/error_messages.py 补英 / 越译文后运行 gen_locales.py。
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from app.core.exceptions import BizError

_PLACEHOLDER = re.compile(r"\{(\w+)}")


class ErrorCode(Enum):
    # ---------- 通用 / 认证 ----------
    UNAUTHENTICATED = (401, "请先登录")
    TOKEN_INVALID = (401, "登录已失效，请重新登录")
    LOGIN_FAILED = (401, "工号或密码错误")
    ACCOUNT_DISABLED = (401, "账户已停用")
    SESSION_REPLACED = (401, "该账户已在其他页面登录，本页已退出")
    MES_NO_PAGE_LOGIN = (403, "MES 接口账户不能登录页面")
    PASSWORD_CHANGED = (401, "密码已修改或被重置，请用新密码重新登录")
    FORBIDDEN = (403, "当前角色无权执行该操作")
    FACTORY_FORBIDDEN = (403, "只能操作授权生产组织的数据：{factory}")
    USER_NO_FACTORY = (403, "账户未授权任何生产组织，请联系系统管理员")
    VALIDATION = (422, "参数不合法：{detail}")
    REQUEST_TOO_LARGE = (413, "请求体超过 {max} MB")
    CONFLICT_RETRY = (409, "数据正被其他操作占用，请稍后重试")
    PI_BUSY = (409, "PI {pi} 正在进行其他操作（生成、删号、分配或转移），请稍后再试")
    REASON_REQUIRED = (400, "原因必填（不超过 500 字）")
    # ---------- 账户 ----------
    USER_NOT_FOUND = (404, "账户不存在")
    USER_EMP_NO_INVALID = (400, "工号须为 3–32 位字母、数字和 -")
    USER_EMP_NO_EXISTS = (409, "工号已存在：{emp_no}")
    USER_NAME_REQUIRED = (400, "姓名必填，不超过 64 字")
    USER_ROLE_INVALID = (400, "角色无效")
    USER_ROLE_FIXED = (400, "MES 接口账户与页面账户不能互相改角色")
    USER_FACTORY_REQUIRED = (400, "管理员、普通操作员、审计员必须至少授权一个生产组织")
    USER_MES_FACTORY_REQUIRED = (400, "MES 接口账户必须绑定一个生产组织")
    USER_ADMIN_NO_FACTORY = (400, "系统管理员不绑定生产组织")
    USER_ADMIN_UNIQUE = (400, "系统管理员只有一个，不能新建系统管理员或把账户改为系统管理员")
    USER_PASSWORD_WEAK = (400, "密码须为 4–64 位，同时含字母和数字，只能用字母、数字和 ! @ # $ & * -")
    USER_PASSWORD_WRONG = (400, "原密码不正确")
    USER_PASSWORD_SAME = (400, "新密码不能与原密码相同")
    USER_SELF_DISABLE = (400, "不能停用自己的账户")
    USER_LAST_ADMIN = (400, "系统须保留至少一名启用中的管理员")
    USER_MANAGE_FORBIDDEN = (403, "只有系统管理员可以管理账户")
    USER_MANAGE_OUT_OF_SCOPE = (403, "管理员只能管理授权生产组织（{factory}）内的普通操作员、审计员账户")
    USER_SUPER_ADMIN_FIXED = (400, "系统管理员必须保持启用，不能改角色或停用")
    USER_NOT_MES = (400, "该账户不是 MES 接口账户")
    USER_SECRET_UNAVAILABLE = (400, "该账户的密钥无法查看（更换过 SN_SECRET 或早于密钥可查看功能创建），请重置密钥")
    USER_IP_LIST_INVALID = (400, "来源地址白名单格式不正确：{value}")
    # ---------- 生产组织 / MES 配置 / 金蝶 ----------
    FACTORY_NOT_FOUND = (400, "生产组织不存在：{factory}")
    FACTORY_DISABLED = (400, "生产组织 {factory} 在金蝶已禁用")
    MES_CONFIG_INVALID = (400, "MES 对接配置不合法：{detail}")
    MES_TEST_REQUIRED = (400, "接口地址、凭证（无认证时不需要）已填且连接测试通过后才能开启「对接 MES」")
    MES_TEST_FAILED = (502, "连接测试未通过：{message}")
    MES_DISABLE_BLOCKED = (
        409,
        "生产组织 {factory} 还有未完成的推送：{detail}；请先续推、等待 MES 回执，或由总部人工确认 / 作废",
    )
    MES_NOT_ENABLED = (400, "生产组织 {factory} 未开启「对接 MES」")
    K3_CONFIG_MISSING = (503, "金蝶配置缺失：{missing}")
    K3_LOGIN_FAILED = (502, "金蝶登录失败：{message}")
    K3_QUERY_FAILED = (502, "金蝶查询失败：{message}")
    K3_SECRET_UNREADABLE = (503, "金蝶应用密钥无法解密（SN_SECRET 已更换）：请在生产订单页「金蝶连接」重新填写应用密钥")
    K3_CONFIG_INVALID = (400, "金蝶连接参数不合法：{detail}")
    K3_TEST_FAILED = (502, "金蝶连接测试未通过，未保存：{message}")
    K3_RESET_FAILED = (502, "用 .env 的参数连接测试未通过，未恢复默认：{message}")
    ORDER_BILL_REQUIRED = (400, "请输入单据编号")
    ORDER_NOT_FOUND = (404, "生产订单 {bill_no} 不在快照中（不是已审核，或尚未同步）")
    ORDER_LINE_NOT_FOUND = (404, "物料行 {bill_no} / {seq} 不在快照中")
    ORDER_SYNC_BUSY = (409, "订单同步正在进行，请稍后再试")
    SYNC_INTERVAL_INVALID = (400, "同步间隔须为 {min}–{max} 分钟的整数")
    SYNC_START_DATE_INVALID = (400, "同步起始日期「{value}」不对：须为 YYYY-MM-DD 且不晚于今天（留空 = 不限）")
    ATTACH_INVALID = (400, "附件项次不能为空，不超过 64 字")
    ATTACH_FILL_K3 = (409, "金蝶已有附件项次，不能在页面修改")
    LENGTH_FILL_INVALID = (400, "米数不超过 64 字；统一设置时不能为空")
    LENGTH_FILL_CHINESE = (400, "米数 {value} 含中文，请改成不含中文的米数")
    UNIT_FILL_INVALID = (400, "产品单位不超过 64 字")
    UNIT_FILL_CHINESE = (400, "产品单位 {value} 含中文，请填写不含中文的单位（如 M、m、L）")
    LINE_EDIT_GENERATED = (
        409,
        "物料行 {bill_no} / {seq} 有号，附件项次、米数和产品单位不能修改；先删除该行的号再修改",
    )
    LINE_EDIT_ALLOCATED = (
        409,
        "物料行 {bill_no} / {seq} 有已分配的号，附件项次、米数和产品单位不能修改；先删除该行的号再修改",
    )
    LINE_VOID = (
        409,
        "物料行 {bill_no} / {seq} 已失效（业务状态、领料状态命中生成页的过滤配置），不能操作；"
        "在生成页「过滤配置」中调整后再操作",
    )
    LINE_VOID_RULE_INVALID = (400, "过滤配置的业务状态、领料状态只能选金蝶的状态值")
    ALERT_NOT_FOUND = (404, "订单变更提醒不存在或已处理")
    ALERT_ACTION_INVALID = (400, "该提醒不能这样处理")
    ALERT_DUAL_MISMATCH = (409, "原 PI {pi} 与新 PI {new_pi} 的双 SN 设置不同，请核对金蝶订单")
    ALERT_MAP_TARGET_INVALID = (400, "确认对应的目标物料行须是该单据快照中的另一行：{seq}")
    ALERT_MAP_FROZEN = (409, "失去对应的物料行有 {count} 枚号在未确认或失败的批次中，须等批次确认后再确认对应")
    # ---------- 规则 ----------
    RULE_NOT_FOUND = (404, "规则不存在")
    RULE_VERSION_NOT_FOUND = (404, "规则版本不存在")
    RULE_CODE_INVALID = (400, "规则编码须为 1–64 位字母、数字、下划线或横线")
    RULE_CODE_EXISTS = (409, "规则编码已存在：{rule_code}")
    RULE_NAME_REQUIRED = (400, "规则名称必填，不超过 128 字")
    RULE_CATEGORY_INVALID = (400, "规则只能绑定 PI")
    RULE_CATEGORY_REQUIRED = (400, "须填写规则绑定的 PI（不超过 64 位）")
    RULE_IN_USE = (409, "规则 {rule_code} 的前缀 {prefix} 下还有号，不能删除（号全删掉后可删）")
    RULE_PREFIX_REQUIRED = (400, "前缀必填")
    RULE_AFFIX_INVALID = (400, "米数前、后分隔符各不超过 16 个字符")
    RULE_LENGTH_PAD_INVALID = (400, "米数补 0 位数须为 0–32（0 = 不补）")
    RULE_PREFIX_CONFLICT = (409, "前缀{prefix}已被使用，请更换其他。")
    RULE_BASE_INVALID = (400, "进制仅支持 10 / 16 / 32 / 36")
    RULE_SEQ_LEN_INVALID = (400, "流水位数须为 1–12")
    RULE_CHARSET_LENGTH = (400, "字符表的字符数必须等于进制")
    RULE_CHARSET_INVALID = (400, "字符表只能是数字和大写字母")
    RULE_CHARSET_DUPLICATE = (400, "字符表不能有重复字符")
    RULE_SN_TOO_LONG = (400, "前缀 + 附件项次 + 流水 + 分隔符 + 米数 + 单位 + 后缀总长不能超过 64")
    RULE_PREFIX_FORMAT_LOCKED = (
        409,
        "前缀 {prefix} 已按 {base} 进制、{seq_len} 位流水、字符表 {charset} 使用；"
        "同一前缀下进制、流水位数、字符表不能改，须换新前缀",
    )
    RULE_PREFIX_ATTACH_LOCKED = (
        409,
        "前缀 {prefix} 已按「{used}」使用，且带历史水位（水位以下的号查不到）；"
        "附件项次段不能改成可能编出相同号的写法，须换新前缀",
    )
    RULE_ATTACH_SEP_INVALID = (400, "附件项次的前、后连接符各不超过 16 个字符")
    RULE_PREFIX_OVERLAP = (409, "前缀 {prefix} 与 PI {pi} 的前缀 {other} 一个是另一个的开头，可能编出相同的号，请更换")
    RULE_USED_FORMAT_LOCKED = (
        409,
        "规则 {rule_code} 已用于生成，前缀、进制、流水位数、字符表不能改；一个前缀一条规则，请新建规则（新前缀）",
    )
    RULE_PI_PREFIX_LOCKED = (
        409,
        "PI {pi} 已用前缀 {prefix} 生成过号，一个 PI 只能用一个规则前缀，不能改用 {new}；"
        "要改米数、单位、后缀请在「选规则 → 自定义」中修改",
    )
    RULE_BILL_PREFIX_LOCKED = (
        409,
        "单据 {bill_no} 已用前缀 {prefix} 生成过号，不能改用 {new}（号全部删掉后才能改选）；"
        "要改米数、单位、后缀请在「选规则 → 自定义」中修改",
    )
    RULE_BILL_FORMAT_LOCKED = (
        409,
        "单据 {bill_no} 已按前缀 {prefix}、{format} 生成过号，不能改用 {new}（号全部删掉后才能换流水格式或附件项次段）",
    )
    RULE_PI_DEFAULT_NONE = (400, "PI {pi} 还没有默认规则，请选规则")
    RULE_PREFIX_GROW_LOCKED = (409, "前缀 {prefix} 的流水已超出规则位数（已自动突破），不能关闭流水上限自动突破")
    RULE_LINE_REQUIRED = (400, "请选择物料行")
    RULE_GLOBAL_READONLY = (403, "全局规则只有系统管理员能修改、删除：{rule_code}")
    RULE_FACTORY_REQUIRED = (400, "请选择规则所属的生产组织")
    RULE_SEQ_START_INVALID = (400, "起始号须为正整数，且不超过规则的最大流水 {max}")
    # ---------- 双 SN（PI 级开关；第二 SN 规则另登记，见 rules 的第二 SN 上下文） ----------
    DUAL_LOCKED = (409, "PI {pi} 下有 {count} 枚号，双 SN 开关不能修改；须全部删号后才能修改")
    DUAL_PI_NOT_FOUND = (404, "PI {pi} 不在订单快照中")
    DUAL_NOT_ENABLED = (409, "PI {pi} 没有开启双 SN，不能选 SN2 规则")
    # 物料行 SN2 生成 / 不生成（2026-12-30）：只对双 SN 的 PI；物料行有号时不能改
    SN2_LINE_NOT_DUAL = (409, "PI {pi} 未开启双 SN ｜ 建议：先开启双 SN")
    SN2_LINE_LOCKED = (409, "单据 {bill_no} ERP行号 {seq} 已有号 ｜ SN2 设置不能改 ｜ 建议：先删号")
    # 前缀用途只看号（2026-12-28）：前缀下有另一用途的号时不能用；pis 为有号的 PI（最多 3 张）
    RULE_PREFIX_ROLE_SECOND = (409, "前缀 {prefix} 已有 SN2 号 ｜ PI：{pis} ｜ 建议：换规则")
    RULE_PREFIX_ROLE_FIRST = (409, "前缀 {prefix} 已有 SN1 号 ｜ PI：{pis} ｜ 建议：换规则")
    # 本 PI 第一、第二前缀相同或互为开头（2026-12-29 起按号：与另一个 SN 现在有号的前缀比，本次一起生成的两个前缀也比）
    RULE2_SAME_PREFIX = (409, "SN2 前缀 {prefix} 与 SN1 前缀 {first} 冲突（相同或互为开头）｜ 建议：换前缀")
    # ---------- 识别码（前缀 + 自增值为一张 PI 独占的号段，见 rules.Inc） ----------
    RULE_INC_RANGE_INVALID = (400, "识别码只能填数字：起始值、结束值为 0–999，起始值不能大于结束值")
    RULE_INC_EXHAUSTED = (409, "前缀 {prefix} 的识别码（{start}~{end}）已用完，请更改前缀")
    RULE_INC_CUSTOMER = (
        409,
        "前缀 {prefix} 的识别码只允许客户 {customers} 使用，请更改前缀或在识别码组件中添加客户",
    )
    RULE_INC_CUSTOMERS_EMPTY = (400, "识别码适用客户不能为空")
    RULE_INC_CUSTOMERS_TOO_MANY = (400, "识别码适用客户最多 {max} 个")
    RULE_INC_CUSTOMER_UNKNOWN = (400, "客户 {customer} 不在已同步的订单里，不能加入识别码适用客户")
    RULE_INC_CUSTOMER_SELF = (400, "识别码适用客户须包含本 PI 的客户 {customer}")
    RULE_INC_CUSTOMER_SCOPE = (403, "客户 {customer} 不在您授权的生产组织的订单里，不能增删")
    RULE_INC_PICK_INVALID = (409, "前缀 {prefix} 的识别码 {value} 不是已释放的号段，请重新选择")
    RULE_NOT_INC = (400, "规则 {rule_code} 不带识别码，没有适用客户")
    RULE_INC_WIDTH = (409, "前缀 {prefix} 的识别码已按 {width} 位使用，识别码位数不能改，须更改前缀")
    RULE_INC_TAIL = (409, "前缀 {prefix} 的识别码固定字符已按 {tail} 使用，固定字符不能改，须更改前缀")
    RULE_INC_TAKEN = (409, "预演已失效：前缀 {prefix} 的识别码 {value} 已被 PI {pi} 占用，请重新选规则")
    RULE_INC_NO_CUSTOMER = (409, "PI {pi} 没有客户编码，不能使用识别码")
    RULE_INC_READONLY = (
        409,
        "规则 {rule_code} 带识别码，规则库里只能改名称和适用客户，编码格式请在生成页「选规则」中修改",
    )
    # ---------- 生成 ----------
    GEN_SCOPE_INVALID = (400, "生成范围须为同一张 PI 下的单据或物料行")
    GEN_NOT_GENERATABLE = (400, "所选范围不能生成：{detail}")
    GEN_MULTI_PREFIX = (400, "所选单据的前缀不同，请按前缀分开生成：{detail}")
    GEN_SEQ_START_MULTI = (400, "所选单据的起始号不同，请分开生成：{detail}")
    GEN_SN2_MIX = (400, "PI {pi} ｜ SN2：生成 {on} 行、不生成 {off} 行 ｜ 请分开生成")
    GEN_PI_QUOTA_EMPTY = (400, "所选范围没有可生成额度")
    GEN_RULE_EXHAUSTED = (400, "规则位数已用尽：最大流水 {max}，本次需要排到 {end}")
    GEN_RULE2_FOLLOW_EXHAUSTED = (
        400,
        "SN2 流水不够 ｜ 上限 {max}，需 {end} ｜ 建议：加位数 / 开自动突破 / 独立编号",
    )
    GEN_PREVIEW_REQUIRED = (400, "没有完成本次预演，不能生成")
    GEN_PREVIEW_EXPIRED = (400, "预演已过期，请重新预演")
    GEN_PREVIEW_CHANGED = (409, "预演条件已改变，请重新预演")
    GEN_DUP_CONFIRM_REQUIRED = (
        409,
        "重号 {n} 枚未确认 ｜ 建议：确认框点「跳过这些号继续生成」，或改规则 / 前缀",
    )
    GEN_DUP_TOO_MANY = (409, "重号过多（已跳过 {n}）｜ 建议：换前缀")
    GEN_PREVIEW_STALE = (409, "PI {pi} 的最大号已从 {expected} 变为 {actual}，预演失效，请重新预演")
    GEN_PREVIEW_USED = (409, "该预演已用于一次生成，请重新预演")
    GEN_BUSY = (409, "PI {pi} 正在生成，请稍后再试")
    GEN_DUPLICATE_SN = (409, "完整 SN {sn} 与 PI {pi} 已有的号重复，整次生成已回滚（不自动跳号）")
    GEN_JOB_NOT_FOUND = (404, "生成任务不存在")
    GEN_SEQ_RANGE_INVALID = (400, "起止流水号须为正整数，止号不能小于起号")
    GEN_SHIFT_CONFLICT = (
        409,
        "单据 {bill_no} 序号 {seq} 按起始号平移后的流水 {start}～{end} 与已有的号或别的行的预留号段重叠，请改起始号",
    )
    GEN_GAP_INVALID = (400, "所选流水 {start}～{end} 不是空号段（已有号或是别的物料行的预留号段），请重新选择")
    GEN_IMPORTED_SN = (409, "完整 SN {sn} 是 SN 导入的号（PI {pi}），不能再生成，整次生成已回滚（不自动跳号）")
    # ---------- 删号 ----------
    DELETE_TARGET_INVALID = (400, "请选择要删除的单据、物料行，或填写 SN（起止号）")
    DELETE_SN_NOT_FOUND = (404, "PI {pi} 下没有 SN {sn}")
    DELETE_RANGE_INVALID = (400, "起止 SN 须属于同一套流水（流水归属 PI 相同），止号不能在起号之前")
    DELETE_NOTHING = (400, "所选范围没有可删除的号")
    DELETE_IMPORT_RANGE = (400, "导入的号只能单枚删除，或按物料行 / 单据删除（不能按起止号删一段）")
    GEN_QTY_OVER_MAX = (400, "单次最多生成 {max} 枚，所选物料行共 {qty} 枚；请少选几行分次生成，或联系管理员")
    GEN_CANCELED = (409, "生成已取消，已写入的号全部删除")
    GEN_CANCEL_NOT_RUNNING = (409, "这次生成已经结束，不能取消")
    # ---------- 分配 / 推送 / 批次 ----------
    ALLOC_NOTHING = (400, "所选范围没有可分配的号")
    PI_REQUIRED = (400, "PI 必填")
    PUSH_NOTHING = (400, "生产组织 {factory} 的 PI {pi} 没有需要推送的号或批次")
    BATCH_NOT_FOUND = (404, "批次 {batch_no} 不存在")
    BATCH_NOT_PENDING = (409, "批次 {batch_no} 已是 {result}，不能再处理")
    BATCH_NOT_VOIDABLE = (
        409,
        "批次 {batch_no} MES 可能已处理（应答无效或不符、回执或内容不符），不能作废，只能由 MES 补交回执或人工确认",
    )
    BATCH_BASIS_REQUIRED = (400, "须填写依据（如 MES 方书面确认，不超过 500 字）")
    BILL_CONFIRM_CHANGED = (409, "单据 {bill_no} 待确认的号已从 {seen} 枚增加到 {now} 枚，请刷新列表后再确认")
    DALERT_NOT_FOUND = (404, "交付告警不存在或已处理")
    # ---------- SN 导出 ----------
    EXPORT_NOTHING = (404, "PI {pi} 的单据 {bill_no} 没有已分配的号")
    # ---------- SN 导入 ----------
    IMPORT_FILE_INVALID = (400, "导入文件须为 xlsx 格式")
    IMPORT_FILE_TOO_LARGE = (400, "导入文件不能超过 {max} MB")
    IMPORT_HEADER_INVALID = (
        400,
        "导入文件表头缺少：{missing}（须有 {required} 列，{optional} 列选填；按列名认列，顺序不限，其他列不读）",
    )
    IMPORT_HEADER_DUPLICATE = (400, "导入文件表头「{column}」出现了不止一次（含别名），不知道读哪一列")
    IMPORT_EMPTY = (400, "导入文件没有数据行")
    IMPORT_TOO_MANY = (400, "单次最多导入 {max} 行，文件有 {rows} 行")
    IMPORT_HAS_ISSUES = (400, "有 {count} 行不能导入，整个文件都没有导入；请改好后重新导入")
    IMPORT_NOT_FOUND = (404, "导入单 {import_no} 不存在或已删除")
    IMPORT_CONFLICT = (409, "SN {sn} 刚被生成或导入，整个文件都没有导入；请重新检查后导入")
    IMPORT_PI_CHANGED = (409, "单据 {bill_no} 的 PI 刚变为 {pi}，文件未导入 ｜ 建议：重新检查后导入")
    # ---------- 转单 / 转组织 ----------
    TR_SCOPE_INVALID = (400, "转移范围只能是整单转移或按物料编码转移（单个或多个物料编码）")
    TR_MATERIAL_REQUIRED = (400, "按物料编码转移时须至少选择一个物料编码")
    TR_LINE_MODE_INVALID = (400, "按物料编码转移的方式只能是全部、号段或指定数量")
    TR_LINE_DUPLICATE = (400, "物料编码 {material}（附件项次 {attach_no}）重复选择")
    TR_LINE_EMPTY = (400, "来源单据中没有物料编码 {material}（附件项次 {attach_no}）的号")
    TR_SN_REQUIRED = (400, "按号段转移时起始 SN 必填（只填起始 = 单枚）")
    TR_QTY_INVALID = (400, "指定数量须为正整数")
    TR_QTY_EXCEEDS = (400, "物料编码 {material}（附件项次 {attach_no}）可转 {available} 枚，不足指定数量 {qty} 枚")
    TR_TO_PI_REQUIRED = (400, "目标 PI 必填")
    TR_TO_BILL_REQUIRED = (400, "目标单据必填")
    TR_TO_FACTORY_REQUIRED = (400, "目标生产组织必填")
    TR_TARGET_PI_MISMATCH = (400, "目标单据 {bill_no} 的 PI 是 {pi}，与所填目标 PI 不同")
    TR_TARGET_ORG_MISMATCH = (400, "转单的目标生产组织须为目标单据 {bill_no} 的生产组织 {factory}")
    TR_TARGET_LINE_NOT_MATCH = (
        400,
        "目标单据 {bill_no} 中没有物料编码 {material}、附件项次 {attach_no} 都相同的物料行："
        "只有同物料编码、同附件项次才能转移",
    )
    TR_NOTHING = (400, "所选范围内没有可转移的号")
    TR_SN_NOT_TRANSFERABLE = (400, "SN {sn} 当前不能转移：{reason}")
    TR_SAME_TARGET = (400, "转入目标与来源完全相同")
    TR_NOT_FOUND = (404, "转移单不存在")
    TR_LENGTH_MISMATCH = (400, "目标物料米数 {target} 与号上的米数 {current} 不同，不能转移")
    TR_TARGET_BILL_INVALID = (400, "目标单据 {bill_no} 须在快照中且有 PI；转单时不能是来源单据")
    TR_TARGET_LINE_REQUIRED = (
        400,
        "目标单据 {bill_no} 中物料编码 {material}、附件项次 {attach_no} 有多行，须选定目标ERP行号",
    )
    TR_TARGET_LINE_INVALID = (400, "目标ERP行号 {seq} 不在目标单据中")
    TR_TARGET_LINE_VOID = (400, "目标单据 {bill_no} 的ERP行号 {seq} 已失效，不能转入")
    TR_RANGE_INVALID = (
        400,
        "起止号 {start_sn} ~ {end_sn} 不在所选单据、物料编码和附件项次下，或不在同一流水归属 PI 内",
    )
    TR_FROZEN = (409, "有 {count} 枚号不能转移：{detail}")
    TR_DUAL_MISMATCH = (400, "PI {pi} 与目标 PI {to_pi} 的双 SN 设置不同：单 SN 与双 SN 的 PI 之间不能转单")
    # 双 SN 按物料行设 SN2（2026-12-30）：带 SN2 的号只能转到生成 SN2 的行，不带的只能转到不生成的行
    TR_SN2_LINE_OFF = (
        400,
        "目标单据 {bill_no} ERP行号 {seq} 不生成 SN2 ｜ 带 SN2 的号 {count} 枚 ｜ 建议：改选目标行或先改 SN2 设置",
    )
    TR_SN2_LINE_ON = (
        400,
        "目标单据 {bill_no} ERP行号 {seq} 生成 SN2 ｜ 不带 SN2 的号 {count} 枚 ｜ 建议：改选目标行或先改 SN2 设置",
    )
    TR_LOCATE_NOT_FOUND = (404, "没有找到 {q}：请输入完整 SN、单据编号或 PI（只查授权组织内分配成功的号）")
    # ---------- 查询 / 审计 ----------
    QUERY_PI_REQUIRED = (400, "查看同一 PI 各生产组织的号时必须指定 PI")
    QUERY_PI_NOT_OWNED = (403, "本生产组织没有 PI {pi} 的号，不能查看其他生产组织")
    QUERY_RANGE_PI_REQUIRED = (400, "按流水范围查询时必须指定 PI")
    QUERY_RANGE_INVALID = (400, "{value} 不是 PI {pi} 的流水号或完整 SN")
    QUERY_RANGE_AMBIGUOUS = (
        400,
        "{value} 不在号池里，按 PI {pi} 的前缀 {prefixes} 都能解出流水，范围无效，请输入号池里存在的 SN",
    )
    QUERY_RANGE_REVERSED = (400, "起始流水 {start} 大于截止流水 {end}")
    EXPORT_TOO_LARGE = (400, "单次导出最多 {max} 条，请缩小筛选范围")
    # ---------- 登记管理 · SN号登记（原登记表） ----------
    REPORT_REGISTER_NOT_FOUND = (404, "登记记录不存在（可能已被删除），请刷新")
    REPORT_REGISTER_CHANGED = (409, "这条登记记录已被其他人修改，请刷新后再改")
    REPORT_REGISTER_EMPTY = (400, "至少填写一列")
    REPORT_REGISTER_TOO_LONG = (400, "{field}不超过 {max} 字")
    REPORT_REGISTER_HEADER = (
        400,
        "导入文件前 10 行里没有找到认识的列名（订单、年度、生产组织、打标贴日期等SN号登记的列名，或表头上新增的列名）",
    )
    REPORT_REGISTER_IMPORT_TOO_LONG = (400, "第 {row} 行的{field}超过 {max} 字")
    REPORT_REGISTER_YEAR = (400, "年度须为 {min}～{max} 的整数（可不填）")
    REPORT_REGISTER_IMPORT_YEAR = (400, "第 {row} 行的年度「{value}」不是 {min}～{max} 的整数")
    REPORT_REGISTER_SORT = (400, "不能按「{sort}」排序")
    REPORT_REGISTER_FACTORY = (400, "生产组织「{factory}」不存在，请从下拉中选择")
    REPORT_REGISTER_IMPORT_FACTORY = (
        400,
        "第 {row} 行的生产组织「{value}」不认识，请改成系统里的生产组织编码或名称",
    )
    REPORT_REGISTER_IMPORT_FACTORY_NEAR = (
        400,
        "第 {row} 行的生产组织「{value}」不认识，系统里相近的是：{near}，请改填编码（最后一个括号里的）",
    )
    REPORT_REGISTER_IMPORT_YEAR_ONLY = (
        400,
        "第 {row} 行除年度外没有可导入的内容，请补充内容或删除这些行",
    )
    REPORT_REGISTER_COL_NOT_FOUND = (404, "这一列不存在（可能已被删除），请刷新")
    REPORT_REGISTER_COL_CHANGED = (409, "这一列已被其他人修改，请刷新后再改")
    REPORT_REGISTER_COL_LABEL = (400, "列名必填，不超过 {max} 字，不能含 *，不能以「（注」开头")
    REPORT_REGISTER_COL_DUPLICATE = (400, "列名「{label}」与已有的列重名（导入时按列名认列）")
    REPORT_REGISTER_COL_AFTER = (400, "插入位置无效：请选择插在哪一列之后（刷新后重选）")
    REPORT_REGISTER_COL_TOO_MANY = (400, "最多新增 {max} 列")
    REPORT_REGISTER_COL_RESTORE_DUP = (409, "恢复后列名「{label}」与现有的列重名：先把其中一列改名再操作")
    REPORT_REGISTER_COMMIT_NOT_FOUND = (404, "提交记录不存在")
    REPORT_REGISTER_NOTHING_TO_UNDO = (400, "没有可以后退的操作")
    REPORT_REGISTER_NOTHING_TO_REDO = (400, "没有可以前进的操作（后退之后又有新的修改时不能前进）")
    REPORT_REGISTER_NOTHING_TO_ROLLBACK = (400, "已经是这个版本，没有要恢复的内容")
    REPORT_REGISTER_HISTORY_CHANGED = (409, "SN号登记刚被其他人改过，请刷新后再操作")
    REPORT_REGISTER_HISTORY_CONFLICT = (409, "{what}之后又被改过，不能单独撤销；可用「回滚」把整表回到某个版本")
    REPORT_REGISTER_NOT_REVERTIBLE = (400, "这条提交已被撤销，或本身是后退 / 前进，不能撤销")
    REPORT_REGISTER_ROW_VERSION_DELETED = (400, "这个版本是删除后的状态，不能恢复到它")
    REPORT_REGISTER_RELEASE_NAME = (400, "版本名必填，不超过 {max} 字")
    REPORT_REGISTER_BATCH_TOO_MANY = (400, "一次最多处理 {max} 行，请分批操作")
    REPORT_REGISTER_BATCH_ROW = (400, "第 {row} 行：{reason}（整批未保存）")
    # ---------- 登记管理 · 0832箱号登记（2026-12-15） ----------
    REPORT_BOX_PI_FORMAT = (400, "订单 PI 格式应为 {customer}-XXXX（4 位数字）")
    REPORT_BOX_PI_EXISTS = (409, "订单 PI {pi} 已存在")
    REPORT_BOX_PI_NOT_FOUND = (404, "订单 PI {pi} 不存在（可能已被删除），请刷新")
    REPORT_BOX_PI_CLOSED = (409, "订单 PI {pi} 已结单，台账只读：如需追加或作废，请先恢复进行中")
    REPORT_BOX_PI_HAS_BATCHES = (409, "订单 PI {pi} 还有 {n} 批有效箱号，不能删除：请先从最新一批起逐批作废")
    REPORT_BOX_QTY = (400, "箱数须为 1～{max} 的整数")
    REPORT_BOX_SITE = (400, "生产部门「{site}」不存在，请从下拉中选择")
    REPORT_BOX_DEPT_LONG = (400, "生产部门「{site}」的名称超过 {max} 个字，0832箱号登记暂不能登记，请联系管理员")
    REPORT_BOX_DATE = (400, "填写时间须为有效日期（yyyy-MM-dd）")
    REPORT_BOX_BATCH_NOT_FOUND = (404, "这一批不存在或已作废，请刷新")
    REPORT_BOX_VOID_NOT_LAST = (409, "只能作废最新一批（第 {batch} 批），以保证本 PI 的号段连续")
    REPORT_BOX_VOID_NOT_LAST_CUSTOMER = (
        409,
        "按客户连续编号时只能作废客户的最新一批（{pi} 第 {batch} 批），以保证号段连续",
    )
    # 0832箱号登记导入（2026-12-24）：按行的问题，有就整个文件不导入（须改文件）
    REPORT_BOX_IMPORT_HEADER = (400, "文件里没有导入模板的列名，不能导入。模板的列名：{columns}")
    REPORT_BOX_IMPORT_MISSING = (400, "文件缺少「{missing}」列，不能导入。模板的列名：{columns}（操作人一列可以没有）")
    REPORT_BOX_IMPORT_BLANK = (400, "第 {row} 行：{column}没有填")
    REPORT_BOX_IMPORT_PI = (400, "第 {row} 行：订单 PI「{value}」格式不对，应为 {customer}-XXXX（4 位数字）")
    REPORT_BOX_IMPORT_CLOSED = (400, "第 {row} 行：订单 PI {pi} 已结单，不能追加；如需追加请先在页面上恢复进行中")
    REPORT_BOX_IMPORT_SITE = (
        400,
        "第 {row} 行：生产部门「{value}」系统里没有，须为「组织管理 → 生产部门」里的部门名称",
    )
    REPORT_BOX_IMPORT_DEPT_LONG = (
        400,
        "第 {row} 行：生产部门「{value}」的名称超过 {max} 个字，暂不能登记，请联系管理员",
    )
    REPORT_BOX_IMPORT_DATE = (400, "第 {row} 行：填写时间「{value}」认不出，须为 2000～2100 年的日期，如 2026-12-01")
    REPORT_BOX_IMPORT_QTY = (400, "第 {row} 行：箱数「{value}」不对，须为 1～{max} 的整数")
    REPORT_BOX_IMPORT_WHO = (400, "第 {row} 行：操作人「{value}」太长（工号最多 {emp} 个字符，姓名最多 {name} 个字）")
    REPORT_BOX_IMPORT_NO = (400, "第 {row} 行：{column}「{value}」不对，须为 1～{max} 的整数")
    REPORT_BOX_IMPORT_ORDER = (400, "第 {row} 行：起始箱号 {start} 大于结束箱号 {end}")
    # 唯一键 (pi_no, live_start)：同一张 PI 的有效批次不能从同一个箱号起，确认了也不能原样导入
    REPORT_BOX_IMPORT_SAME_START = (
        400,
        "第 {row} 行：起始箱号 {start} 与 {pi} 第 {batch} 批相同，同一张 PI 不能有两批从同一个箱号起",
    )
    REPORT_BOX_IMPORT_SAME_START_ROW = (
        400,
        "第 {row} 行：起始箱号 {start} 与第 {other} 行相同，同一张 PI 不能有两批从同一个箱号起",
    )
    # 箱号与编号规则不一致：列出来，用户可改文件，或确认后按文件原样导入
    REPORT_BOX_IMPORT_GAP = (400, "第 {row} 行：起始箱号 {start} 没有接着排，按编号规则应为 {expected}")
    REPORT_BOX_IMPORT_OVERLAP = (400, "第 {row} 行：箱号 {range} 与 {pi} 第 {batch} 批（{other}）重复")
    REPORT_BOX_IMPORT_OVERLAP_ROW = (400, "第 {row} 行：箱号 {range} 与第 {other} 行（{other_range}）重复")
    REPORT_BOX_IMPORT_COUNT = (400, "第 {row} 行：箱数 {qty} 与箱号 {range} 对不上（按箱号为 {n} 箱）")
    REPORT_BOX_IMPORT_CONFIRM = (400, "文件里有 {n} 处箱号与编号规则不一致，须先确认按文件原样导入")
    REPORT_BOX_IMPORT_CHANGED = (
        409,
        "检查之后箱号的情况有变化（如这张 PI 刚登记了新的一批），请按新的检查结果重新确认",
    )
    # ---------- 登记管理 · 0832托号登记（2026-12-17，复制 0832箱号登记） ----------
    # 文字都带「托号」：ErrorCode 是 Enum，与箱号的错误码文字完全相同会成为它的别名（返回 REPORT_BOX_ 的码）
    REPORT_PLT_PI_FORMAT = (400, "托号台账的订单 PI 格式应为 {customer}-XXXX（4 位数字）")
    REPORT_PLT_PI_EXISTS = (409, "托号台账已有订单 PI {pi}")
    REPORT_PLT_PI_NOT_FOUND = (404, "托号台账里没有订单 PI {pi}（可能已被删除），请刷新")
    REPORT_PLT_PI_CLOSED = (409, "订单 PI {pi} 的托号台账已结单、只读：如需追加或作废，请先恢复进行中")
    REPORT_PLT_PI_HAS_BATCHES = (409, "订单 PI {pi} 还有 {n} 批有效托号，不能删除：请先从最新一批起逐批作废")
    REPORT_PLT_QTY = (400, "托数须为 1～{max} 的整数")
    REPORT_PLT_SITE = (400, "生产部门「{site}」不存在，请从下拉中选择后再登记托号")
    REPORT_PLT_DEPT_LONG = (400, "生产部门「{site}」的名称超过 {max} 个字，0832托号登记暂不能登记，请联系管理员")
    REPORT_PLT_DATE = (400, "托号的填写时间须为有效日期（yyyy-MM-dd）")
    REPORT_PLT_BATCH_NOT_FOUND = (404, "这一批托号不存在或已作废，请刷新")
    REPORT_PLT_VOID_NOT_LAST = (409, "只能作废最新一批托号（第 {batch} 批），以保证本 PI 的托号连续")
    REPORT_PLT_VOID_NOT_LAST_CUSTOMER = (
        409,
        "按客户连续编号时只能作废客户的最新一批托号（{pi} 第 {batch} 批），以保证托号连续",
    )
    # 登记管理 · 报告命名排号（2026-12-18）
    REPORT_RN_FACTORY = (400, "组织「{factory}」不存在或不在您的授权组织内，请从下拉中选择")
    REPORT_RN_OPTION = (400, "选项「{value}」不存在或已停用，请在「选项设置」里启用或换一个")
    REPORT_RN_NAME_DUP = (409, "报告名称 {name} 已存在，请刷新后重试")
    REPORT_RN_NOT_FOUND = (404, "所选的报告名称不存在或已被删除，请刷新")
    REPORT_RN_OPTION_CODE = (400, "工厂位置、产品文件类型、模式类型须为 1～{max} 个字符，不能有换行、制表符")
    REPORT_RN_NAME_LONG = (400, "报告名称 {name} 超过 {max} 个字符，请把其中的内容改短或少写几段")
    REPORT_RN_OPTION_EXISTS = (409, "选项「{value}」已存在（停用的可重新启用）")
    REPORT_RN_QTY = (400, "生成数量须为 1～{max} 的整数")
    REPORT_RN_YEAR = (400, "年须为 {min}～{max}（2 位）")
    REPORT_RN_WEEK = (400, "周须为 1～{max}（{year} 年共 {max} 周）")
    REPORT_RN_MONTH = (400, "月须为 1～12")
    REPORT_RN_DAY = (400, "日须为 1～{max}")
    REPORT_RN_PARTS = (400, "除流水号外，名称里至少要有一段")
    REPORT_RN_EXTRA = (400, "自定义最多 {count} 段，每段须为 1～{max} 个字符，不能有换行、制表符")
    REPORT_RN_SERIAL = (400, "流水号须为 1～{max} 的整数，不填则自动")
    REPORT_RN_SERIAL_USED = (409, "流水号 {no} 已被 {name} 用过，请换一个或留空自动排")
    REPORT_RN_DELETE_COUNT = (400, "请勾选要删除的记录（一次最多 {max} 条）")
    REPORT_RN_IMPORT_HEADER = (400, "文件里没有与系统相同的列名，不能导入。系统的列名：{columns}")
    REPORT_RN_IMPORT_OPTION = (400, "第 {row} 行的{column}「{value}」系统里没有，请先在「选项设置」里增加，再重新导入")
    REPORT_RN_IMPORT_AUTO = (400, "第 {row} 行没有名称和周流水号，请确认由系统排号，或在文件里填好后重新导入")
    REPORT_RN_IMPORT_EXISTS = (400, "名称已有")
    REPORT_RN_IMPORT_DUP = (400, "名称与第 {row} 行重复")
    REPORT_RN_IMPORT_VALUE = (400, "{column}「{value}」认不出，这一格留空")
    REPORT_RN_IMPORT_TIME = (400, "创建时间「{value}」认不出，按导入时间登记")
    REPORT_RN_CHANGED = (409, "这条报告名称已被别人改为 {name}，请刷新后再改")

    @property
    def status(self) -> int:
        return self.value[0]

    @property
    def zh(self) -> str:
        return self.value[1]


def java_str(v: Any) -> str:
    """模板渲染与 Java String.valueOf 一致：None → 空串，布尔 → true / false。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def render(code: ErrorCode, params: dict[str, Any]) -> str:
    return _PLACEHOLDER.sub(lambda m: java_str(params.get(m.group(1))), code.zh)


def biz(code: ErrorCode, **params: Any) -> BizError:
    """按错误码生成业务错误：message 为中文模板渲染结果，code + params 随响应返回供前端本地化。"""
    return BizError(render(code, params), code.status, code.name, params)
