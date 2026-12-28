import { t } from "@/i18n";
import { DEFAULT_CHARSETS } from "@/snParts.js";

type TagType = "" | "info" | "primary" | "success" | "warning" | "danger";

/** 生成、分配详情中单据超过这么多张时，打开 PI 默认全部收起。 */
export const BILL_FOLD_OVER = 5;

/** SN 状态 → Element Plus 标签类型。 */
export const STATUS_TYPE: Record<string, TagType> = {
  PENDING_ALLOC: "info",
  TO_PUSH: "warning",
  PUSHED: "success",
  ALLOCATED: "primary",
};
export const STATUS_CODES = ["PENDING_ALLOC", "TO_PUSH", "PUSHED", "ALLOCATED"];
/** 交付批次结果：UNCONFIRMED 未确认 / SUCCESS 成功 / FAILED 失败 / VOIDED 已作废。 */
export const BATCH_RESULT_TYPE: Record<string, TagType> = {
  UNCONFIRMED: "warning",
  SUCCESS: "success",
  FAILED: "danger",
  VOIDED: "info",
};
export const BATCH_RESULTS = ["UNCONFIRMED", "SUCCESS", "FAILED", "VOIDED"];
/** 批次类型筛选：DELIVERY = 全部交付类（后端按非转出筛选） */
export const BATCH_TYPES = ["DELIVERY", "NEW", "SAME_ORG_TRANSFER", "TRANSFER_IN", "REMAP", "TRANSFER_OUT"];
/** 明细接收情况：ACCEPTED 回执已处理（整批记为接收） */
export const RECEIPT_RESULT_TYPE: Record<string, TagType> = {
  ACCEPTED: "success",
};
/** 规则进制 → 系统默认字符表（与后端 encoding.DEFAULT_CHARSETS 一致；32 进制为标准写法 0–9、A–V，定义在 snParts.js）。 */
export const CHARSETS: Record<number, string> = DEFAULT_CHARSETS;
export const BASES = Object.keys(CHARSETS).map(Number);
/** 可新建的页面账户角色（系统管理员只有一个，不能新建；管理员只有系统管理员能建，见 Users.vue）。 */
export const ROLE_CODES = ["operator", "auditor"];
export const AUDIT_ACTIONS = [
  "SN_GENERATE", "SN_GEN_CANCEL", "SN_REVOKE", "SN_IMPORT", "SN_IMPORT_DELETE", "SN_ALLOCATE", "SN_BATCH_CREATE", "SN_PUSH", "SN_PUSH_RESUME", "SN_PULL",
  "SN_RECEIPT", "SN_BATCH_MANUAL", "SN_BATCH_VOID", "SN_ALERT_HANDLE", "SN_ACQUIRE", "SN_READ",
  "TRANSFER_BILL", "TRANSFER_DIRECT",
  "ORDER_SYNC", "ORDER_SYNC_CONFIG", "ORDER_ATTACH_FILL", "ORDER_LENGTH_FILL", "ORDER_UNIT_FILL", "ORDER_ALERT", "ORDER_ALERT_HANDLE", "ORDER_SUSPEND", "ORDER_RESUME",
  "RULE_CREATE", "RULE_UPDATE", "RULE_VERSION", "RULE_RENAME", "RULE_CATEGORY", "RULE_PI_BIND", "RULE_PI_UNBIND",
  "RULE_LINE_SELECT", "LINE_CONFIG_REVOKE", "LINE_VOID_RULE", "PI_DUAL_SET", "RULE_PREFIX_VERSION", "RULE_DELETE",
  "LOGIN", "PASSWORD_CHANGE", "MES_AUTH", "MES_AUTH_LOCK", "MES_AUTH_UNLOCK",
  "USER_CREATE", "USER_UPDATE", "USER_DISABLE", "USER_ENABLE", "USER_RESET_PWD", "USER_RESET_SECRET", "USER_VIEW_SECRET",
  "FACTORY_SYNC", "FACTORY_MES_CONFIG", "FACTORY_MES_TOGGLE", "FACTORY_MES_TEST", "K3_CONFIG", "K3_CONFIG_TEST",
  "REPORT_REGISTER_CREATE", "REPORT_REGISTER_UPDATE", "REPORT_REGISTER_DELETE", "REPORT_REGISTER_IMPORT",
  "REPORT_REGISTER_COL_CREATE", "REPORT_REGISTER_COL_UPDATE", "REPORT_REGISTER_COL_DELETE",
  "REPORT_REGISTER_UNDO", "REPORT_REGISTER_REDO", "REPORT_REGISTER_REVERT", "REPORT_REGISTER_ROLLBACK",
  "REPORT_REGISTER_RESTORE", "REPORT_REGISTER_RELEASE",
  "REPORT_BOX_PI_CREATE", "REPORT_BOX_PI_DELETE", "REPORT_BOX_PI_CLOSE", "REPORT_BOX_PI_REOPEN", "REPORT_BOX_GENERATE", "REPORT_BOX_VOID", "REPORT_BOX_IMPORT",
  "REPORT_PLT_PI_CREATE", "REPORT_PLT_PI_DELETE", "REPORT_PLT_PI_CLOSE", "REPORT_PLT_PI_REOPEN", "REPORT_PLT_GENERATE", "REPORT_PLT_VOID",
  "REPORT_RN_CREATE", "REPORT_RN_IMPORT", "REPORT_RN_UPDATE", "REPORT_RN_DELETE", "REPORT_RN_OPTION",
  "SELF_CHECK", "AUDIT_ARCHIVE", "AUDIT_ARCHIVE_PURGE", "OTHER",
];

function label(prefix: string, code: string | null | undefined): string {
  if (!code) return "";
  const key = `${prefix}.${code}`;
  const s = t(key);
  return s === key ? code : s;
}

export const statusLabel = (c?: string | null) => label("status", c);
export const roleLabel = (c?: string | null) => label("roles", c);
export const actionLabel = (c?: string | null) => label("actions", c);
export const scopeLabel = (c?: string | null) => label("scope", c);
export const receiptResultLabel = (c?: string | null) => label("receiptResult", c);
export const receiptOutcomeLabel = (c?: string | null) => label("receiptOutcome", c);
export const receiptVerdictLabel = (c?: string | null) => label("receiptVerdict", c);
export const pushTypeLabel = (c?: string | null) => label("pushType", c);
export const suspendLabel = (c?: string | null) => label("suspend", c);
export const batchResultLabel = (c?: string | null) => label("batchResult", c);
export const batchSourceLabel = (c?: string | null) => label("batchSource", c);
export const batchTypeLabel = (c?: string | null) => label("batchType", c);
export const confirmMethodLabel = (c?: string | null) => label("confirmMethod", c);
export const pushStateLabel = (c?: string | null) => label("pushState", c);
/** 批次推送到哪一步：失败、等待自动重试、等待 MES 回执、自动重试用尽……；正在推送、MES 取走还没回执的为「未确认」。 */
export const batchProgressLabel = (b: { result: string | null; push_state: string | null }) =>
  b.result === "UNCONFIRMED" && b.push_state !== "IDLE" ? pushStateLabel(b.push_state) : batchResultLabel(b.result);
export const taskStateLabel = (c?: string | null) => label("taskState", c);
export const cfgStatusLabel = (c?: string | null) => label("cfgStatus", c);
export const leaveStateLabel = (c?: string | null) => label("leaveState", c);
