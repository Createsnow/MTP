/** 后端业务错误体：{code, message, params}。前端按 errors.<code> 渲染当前语言。 */
export interface ApiErrorBody {
  code?: string;
  message?: string;
  params?: Record<string, unknown>;
}

export interface PageResult<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_capped?: boolean;
}

export interface UserView {
  id: number;
  emp_no: string;
  name: string;
  /** admin 系统管理员 / manager 管理员 / operator 普通操作员 / auditor 审计员 / mes */
  role: string;
  factory_code: string | null;
  factory_name: string | null;
  /** 授权的生产组织：普通操作员、审计员 = 授权的组织，MES 接口账户 = 本组织；系统管理员为空 = 全部 */
  factory_codes: string[];
  factory_names: string[];
  status: string;
  /** 系统管理员账户（唯一能管理账户） */
  super_admin: boolean;
  /** MES 接口账户的来源地址白名单 */
  ip_whitelist: string | null;
  locked_until: string | null;
  /** 显示时区（分钟，东八区 = 480） */
  tz_offset_min: number;
  lang: string | null;
  last_login_at: string | null;
  created_at: string;
  created_by: string | null;
  disabled_at: string | null;
  disabled_by: string | null;
  /** 新建 / 重置密钥时返回一次 */
  secret?: string;
}

/** 生产组织；MES 配置字段只有总部能看到。 */
export interface Factory {
  factory_code: string;
  factory_name: string;
  enabled: boolean;
  mes_enabled: boolean;
  tz_offset_min: number;
  mes_url?: string;
  /** NONE = 无认证（推送不带认证头、不需凭证） */
  mes_auth_type?: "TOKEN" | "HMAC" | "NONE";
  /** 推送请求体 gzip 压缩（默认关，发原始 JSON） */
  mes_gzip?: boolean;
  batch_size?: number;
  push_timeout_sec?: number;
  push_concurrency?: number;
  /** UNCONFIGURED / OK / FAILED / CHANGED */
  cfg_status?: string;
  cfg_message?: string;
  cfg_checked_at?: string | null;
  credential_set?: boolean;
  tested?: boolean;
  bound_users?: number;
  updated_at?: string;
}

/** 物料行实际使用的规则（含来源与本 PI 的使用方式）。 */
export interface LineRule {
  /** LINE 物料行选定 / PI 绑定 */
  source: "LINE" | "PI";
  mode: "LIBRARY" | "CUSTOM";
  /** USE 已归属本 PI / CLAIM 首次归属 / NEW 新建版本 / SHARE 共用别的 PI 的前缀 / PREFIX 须换前缀 */
  plan: "USE" | "CLAIM" | "NEW" | "SHARE" | "PREFIX";
  rule_id: number | null;
  rule_code: string | null;
  rule_name: string | null;
  version_id: number | null;
  version: number;
  other_pi: string | null;
  custom: CustomRule | null;
  /** 起始号（十进制流水），没填为 null：自定义规则（还没生成过）的，或沿用本 PI 已用前缀时另记的（下次生成后清掉） */
  seq_start?: number | null;
  /** 流水上限自动突破（自定义规则的开关，记在物料行上）：开启时流水用完位数后自动加位 */
  seq_grow?: boolean;
  format: string;
  first_sn: string | null;
  max_seq: number;
  prefix: string;
  base: number;
  seq_len: number;
  with_length: boolean;
  length_pad?: number;
  sep_before?: string;
  sep_after?: string;
  with_unit?: boolean;
  suffix: string;
  /** 带附件项次、附件项次之后流水之前的连接符 */
  with_attach?: boolean;
  attach_head?: string;
  attach_tail?: string;
}

/** 自定义规则：前缀 + 流水 + 米数前分隔符 + 米数（补 0）+ 米数后分隔符 + 单位 + 后缀 */
export interface CustomRule {
  prefix: string;
  base: number;
  seq_len: number;
  /** 字符表：不是该进制默认字符表时才有（2026-12-01 起生成页流水组件可改） */
  charset?: string;
  with_length: boolean;
  length_pad: number;
  sep_before: string;
  sep_after: string;
  with_unit: boolean;
  suffix: string;
  /** 起始号（十进制流水，选填）：首次用这条自定义规则从最大号之后编号时，第一个号不小于它 */
  seq_start?: number | null;
  /** 流水上限自动突破（选填，不传按关闭）：开启时流水用完位数后自动加位（4 位 9999 之后接 5 位 10000） */
  seq_grow?: boolean;
  /** 识别码（中间件，紧跟前缀、在流水之前；不带时没有这几项）：范围、它与流水之间的固定字符；
   *  inc_value 为本 PI 将取 / 已有的值（只回显，见 rules.pi_prefix） */
  inc_start?: number;
  inc_end?: number;
  inc_tail?: string;
  /** 带附件项次（前缀与流水之间，原样写入物料行的附件项次）；不带时没有或为 false */
  with_attach?: boolean;
  /** 附件项次之后、流水之前的连接符（默认 -） */
  /** 附件项次的前连接符（前缀与附件项次之间，可为空） */
  attach_head?: string;
  attach_tail?: string;
  inc_value?: number | null;
  /** 规则编码（选填）：前缀是新的、生成成功存入规则库时用它；不填按 8 位时间哈希，与已有编码相同时自动加 -v1、-v2… */
  rule_code?: string;
}

export interface BillState {
  suspend: "REVERSAL" | "CHANGE" | null;
  leave_state: string | null;
  pi_frozen: boolean;
  open_alerts: number;
  issued: boolean;
}

export interface OrderLine {
  bill_no: string;
  seq: number;
  customer_code: string;
  pi: string;
  po: string;
  org_code: string;
  org_name: string;
  attach_no: string;
  /** K3 金蝶值 / MANUAL 页面填写 / EMPTY 待填写（必填） */
  attach_source: "K3" | "MANUAL" | "EMPTY";
  attach_k3: string;
  attach_manual: string | null;
  attach_k3_conflict: boolean;
  material_code: string;
  material_name: string;
  length_raw: string;
  /** 生效米数（字符串，原样写入 SN） */
  length: string;
  /** MANUAL 页面填写（可选改，优先）/ K3 金蝶值（原样使用）/ EMPTY 金蝶为空且未填写（规则带米数时须填写才能生成） */
  length_source: "K3" | "MANUAL" | "EMPTY";
  length_manual: string | null;
  /** 金蝶产品单位原值（FProductUnit） */
  unit_raw: string;
  /** 生效产品单位（规则带单位时写入 SN） */
  unit: string;
  /** MANUAL 页面填写（可选改，优先）/ K3 金蝶值（原样使用，含中文（条、个等）也照用）/
   *  EMPTY 金蝶为空且未填写（规则带单位时须填写才能生成） */
  unit_source: "K3" | "MANUAL" | "EMPTY";
  unit_manual: string | null;
  qty: number;
  /** 只显示的金蝶字段：客户 P/N、客户产品描述、规格描述、物料规格型号、生产部门（生产车间） */
  customer_pn: string;
  customer_desc: string;
  spec_desc: string;
  material_spec: string;
  dept_code: string;
  dept_name: string;
  generated_qty: number;
  own_generated_qty: number;
  /** 其中 SN 导入的号的枚数（已计入已生成、已分配；导入的号不能在生成页删号） */
  imported_qty?: number;
  allocated_qty: number;
  /** 附件项次、米数、产品单位能否修改：null 可改 / GENERATED 已生成未分配（撤销生成后可改）/ ALLOCATED 已分配 */
  edit_lock: "GENERATED" | "ALLOCATED" | null;
  quota: number;
  rule: LineRule | null;
  /** 生成页才有：双 SN 的 PI 的第二 SN 规则（单 SN 为 null） */
  rule2?: LineRule | null;
  /** 金蝶修改日期 */
  modify_time: string | null;
  synced_at: string;
  /** 生成页才有：不能生成的原因代码 */
  issues?: string[];
  /** 生成页才有：物料行失效（业务状态、领料状态在失效条件内）：不参与排号与计数，额度为 0，不能勾选 */
  void?: boolean;
  /** 生成页才有：金蝶业务状态（1 计划 … 7 结算）、领料状态（1 未领料 … 4 超额领料）状态码，空 = 未取到 */
  biz_status?: string;
  pick_status?: string;
  /** 生成页才有：物料行现有号中最小、最大的完整 SN（开始 / 结束 SN 号），还没有号为 null */
  start_sn?: string | null;
  end_sn?: string | null;
  /** 双 SN：第二 SN 的开始 / 结束号（2026-12-28；单 SN 为 null） */
  start_sn2?: string | null;
  end_sn2?: string | null;
  /** 生成页才有：双 SN 的 PI 里这一行设为不生成 SN2（2026-12-30；单 SN 为 false） */
  sn2_off?: boolean;
}

export interface OrderBill extends BillState {
  bill_no: string;
  customer_code: string;
  po: string;
  pi: string;
  org_code: string;
  org_name: string;
  /** 生产部门（单据下各物料行的生产车间，多个用「、」连接） */
  dept_name: string;
  /** 金蝶单据状态：快照只含已审核，固定为 C */
  doc_status: "C";
  /** 金蝶修改日期：列表按它从新到旧 */
  modify_time: string | null;
  total_qty: number;
  line_count: number;
  generated_qty: number;
  quota: number;
}

export interface SnItem {
  id: number;
  sn: string;
  seq_text: string;
  seq_dec: string;
  seq_pi_no: string;
  pi_no: string;
  bill_no: string;
  bill_seq: number;
  material_code: string;
  attach_no: string | null;
  length: string;
  customer_code: string;
  factory_code: string | null;
  status: string;
  suspend: string | null;
  pi_changed: boolean;
  transferred_in: boolean;
  created_at: string;
}

export interface GenJob {
  id: number;
  gen_batch: string;
  pi_no: string;
  scope: string;
  qty: number;
  start_seq_dec: number;
  end_seq_dec: number;
  start_sn: string;
  end_sn: string;
  status: "RUNNING" | "SUCCESS" | "FAILED" | "CANCELED" | "REVOKED";
  done_qty: number;
  current_sn: string | null;
  error_code: string | null;
  error_msg: string | null;
  created_by: string;
  cancel_by: string | null;
  cancel_at: string | null;
  revoke_reason: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  lines: { bill_no: string; seq: number; material_code: string; length: string; qty: number; start_sn: string; end_sn: string; rule_label: string }[];
  bills: string[];
  revocable?: boolean;
  percent?: number;
  speed_per_sec?: number | null;
  eta_seconds?: number | null;
}

export interface DeliveryBatch {
  id: number;
  batch_no: string;
  source: "PUSH" | "PULL";
  batch_type: "NEW" | "SAME_ORG_TRANSFER" | "TRANSFER_IN" | "REMAP" | "TRANSFER_OUT";
  factory_code: string;
  pi_no: string;
  qty: number;
  items_digest: string;
  result: "UNCONFIRMED" | "SUCCESS" | "FAILED" | "VOIDED";
  confirm_method: string | null;
  confirmed_at: string | null;
  fail_code: string | null;
  fail_reason: string | null;
  voidable: boolean;
  accepted_qty: number;
  push_state: string;
  retry_count: number;
  receipt_timeouts: number;
  next_retry_at: string | null;
  received_at: string | null;
  push_count: number;
  repush_count: number;
  last_push_at: string | null;
  pulled_at: string | null;
  transfer_kind: string | null;
  transfer_doc_no: string | null;
  rebuilt_from: string | null;
  rebuilt_to: string | null;
  manual_reason: string | null;
  manual_basis: string | null;
  manual_by: string | null;
  manual_at: string | null;
  created_by: string;
  created_at: string;
}

/** 按单据人工确认：还有号没推送成功的单据 */
export interface UnpushedBill {
  factory_code: string;
  pi_no: string;
  bill_no: string;
  /** 已推送、待确认、MES 应有（前两者之和） */
  pushed: number;
  todo: number;
  expect: number;
  /** 待分配的（不在待确认内）；待确认里暂停交付的 */
  pending: number;
  suspended: number;
  /** 分配以后删掉、单据现在也没有的号：MES 里可能还是这些旧号，枚数一致时号也不一样 */
  deleted: number;
  /** 挡着这张 PI 的批次：已停下的优先，其次最早的；没有时为 null */
  batch_no: string | null;
  result: string | null;
  push_state: string | null;
  fail_reason: string | null;
}

// ---------------- 登记管理 · 0832箱号登记（2026-12-15）

/** 0832箱号登记的下拉项（2026-12-17 起为生产部门）：code 为存进批次的值（部门名称；旧批次为原厂区编码），
 * region 为生产组织名称；legacy 为批次里已有、但不在「组织管理 → 生产部门」里的值（只供筛选，不能登记） */
export interface Box0832Site {
  code: string;
  name: string;
  short: string;
  region: string;
  legacy: boolean;
}

/** 0832箱号登记的编号规则（.env 配置，默认与需求 demo 一致）：pi 按 PI 独立 / customer 按客户连续；
 * label plain 只显示数字 / pi 带 PI 末四位前缀（如 2534-0030，序号补足 width 位） */
export interface Box0832Rule {
  scope: "pi" | "customer";
  start_no: number;
  qty_max: number;
  label: "plain" | "pi";
  width: number;
}

export interface Box0832Pi {
  pi_no: string;
  customer_code: string;
  /** open 进行中 / closed 已结单（只读） */
  status: "open" | "closed";
  batch_count: number;
  /** 有效批次的箱数合计 */
  total: number;
  max_box_no: number;
  /** 按当前规则显示的最大箱号（还没有批次时为空） */
  max_label: string;
  /** 下一批起始箱号（按编号规则：按 PI 独立时接本 PI 最大箱号，按客户连续时接客户最大箱号） */
  next_box_no: number;
  next_label: string;
  last_fill_date: string | null;
  created_by: string;
  created_name: string;
  created_at: string;
  updated_by: string | null;
  updated_name: string | null;
  updated_at: string | null;
  /** 有效批次的厂区分布（按厂区下拉的顺序；总览才带，2026-12-16） */
  by_site?: Box0832SiteSum[];
}

/** 一张 PI 在一个厂区的有效批次合计 */
export interface Box0832SiteSum {
  site_code: string;
  site_name: string;
  qty: number;
  batches: number;
}

export interface Box0832Batch {
  id: number;
  pi_no: string;
  batch_no: number;
  site_code: string;
  site_name: string;
  fill_date: string;
  qty: number;
  start_no: number;
  end_no: number;
  start_label: string;
  end_label: string;
  range_label: string;
  /** 累计箱号：本 PI 截至这一批的累计箱数（已作废的批次为 null） */
  cum: number | null;
  status: "valid" | "voided";
  created_by: string;
  created_name: string;
  created_at: string;
  voided_by: string | null;
  voided_name: string | null;
  voided_at: string | null;
}

export interface Box0832Overview {
  customer_code: string;
  items: Box0832Pi[];
  stats: { orders: number; open: number; batches: number; boxes: number };
  sites: Box0832Site[];
  next_pi: string;
  qty_max: number;
  rule: Box0832Rule;
}

export interface Box0832Detail {
  pi: Box0832Pi;
  items: Box0832Batch[];
  voided: Box0832Batch[];
  by_site: Box0832SiteSum[];
}

export interface Box0832GenResult {
  batch: Box0832Batch;
  pi: Box0832Pi;
  /** 重复提交：返回的是原批次，没有再生成 */
  duplicate: boolean;
  /** 本批填写时间早于上一批时为上一批的填写时间（按补录处理） */
  earlier_than: string | null;
}

/** 0832箱号登记导入前的检查（2026-12-24，不写库） */
export interface Box0832ImportCheck {
  /** 将登记的行数（每行一批） */
  total: number;
  /** 合计箱数 */
  boxes: number;
  /** 系统里还没有、导入时自动新建的订单 PI */
  new_pis: string[];
  /** 与模板列名不同、不导入的列名 */
  ignored: string[];
  /** 须改文件的问题（有就整个文件不导入；最多列 50 条） */
  problems: Box0832ImportNote[];
  problem_count: number;
  /** 箱号与编号规则不一致的地方（可改文件，或确认后按文件原样导入；最多列 50 条） */
  warnings: Box0832ImportNote[];
  warning_count: number;
  /** 按文件原样导入时带回的确认摘要；没有不一致时为空 */
  confirm: string;
}

export interface Box0832ImportNote {
  code: string;
  message: string;
  params: Record<string, unknown>;
}

export interface Box0832ImportResult {
  /** 登记的批数、箱数 */
  imported: number;
  boxes: number;
  /** 新建的订单 PI */
  created: string[];
  /** 其中箱号与编号规则不一致、按文件原样导入的批数 */
  as_is: number;
  /** 重复提交：返回的是原来那次的结果，没有再登记 */
  duplicate: boolean;
}

// ---------------- 登记管理 · 0832托号登记（2026-12-17，复制 0832箱号登记）

/** 0832托号登记的下拉项：code 为存进批次的值（部门名称），
 * region 为生产组织名称；legacy 为批次里已有、但不在「组织管理 → 生产部门」里的值（只供筛选，不能登记） */
export interface PltSite {
  code: string;
  name: string;
  short: string;
  region: string;
  legacy: boolean;
}

/** 0832托号登记的编号规则（.env 的 SN_PLT0832_*，与箱号的各自独立）：pi 按 PI 独立 / customer 按客户连续；
 * label plain 只显示数字 / pi 带 PI 末四位前缀（如 2534-0030，序号补足 width 位） */
export interface PltRule {
  scope: "pi" | "customer";
  start_no: number;
  qty_max: number;
  label: "plain" | "pi";
  width: number;
}

export interface PltPi {
  pi_no: string;
  customer_code: string;
  /** open 进行中 / closed 已结单（只读） */
  status: "open" | "closed";
  batch_count: number;
  /** 有效批次的托数合计 */
  total: number;
  max_pallet_no: number;
  /** 按当前规则显示的最大托号（还没有批次时为空） */
  max_label: string;
  /** 下一批起始托号（按编号规则：按 PI 独立时接本 PI 最大托号，按客户连续时接客户最大托号） */
  next_pallet_no: number;
  next_label: string;
  last_fill_date: string | null;
  created_by: string;
  created_name: string;
  created_at: string;
  updated_by: string | null;
  updated_name: string | null;
  updated_at: string | null;
  /** 有效批次的生产部门分布（按下拉的顺序；总览才带） */
  by_site?: PltSiteSum[];
}

/** 一张 PI 在一个生产部门的有效批次合计 */
export interface PltSiteSum {
  site_code: string;
  site_name: string;
  qty: number;
  batches: number;
}

export interface PltBatch {
  id: number;
  pi_no: string;
  batch_no: number;
  site_code: string;
  site_name: string;
  fill_date: string;
  qty: number;
  start_no: number;
  end_no: number;
  start_label: string;
  end_label: string;
  range_label: string;
  /** 累计托号：本 PI 截至这一批的累计托数（已作废的批次为 null） */
  cum: number | null;
  status: "valid" | "voided";
  created_by: string;
  created_name: string;
  created_at: string;
  voided_by: string | null;
  voided_name: string | null;
  voided_at: string | null;
}

export interface PltOverview {
  customer_code: string;
  items: PltPi[];
  stats: { orders: number; open: number; batches: number; pallets: number };
  sites: PltSite[];
  next_pi: string;
  qty_max: number;
  rule: PltRule;
}

export interface PltDetail {
  pi: PltPi;
  items: PltBatch[];
  voided: PltBatch[];
  by_site: PltSiteSum[];
}

export interface PltGenResult {
  batch: PltBatch;
  pi: PltPi;
  /** 重复提交：返回的是原批次，没有再生成 */
  duplicate: boolean;
  /** 本批填写时间早于上一批时为上一批的填写时间（按补录处理） */
  earlier_than: string | null;
}

// ---------------------------------------------------------------- 登记管理 · 报告命名排号（2026-12-18）

export interface RnOption {
  code: string;
  enabled: boolean;
}
export interface RnFactory {
  code: string;
  name: string;
  /** 组织时区的当天所在 ISO 周的年（4 位）、周 */
  year: number;
  week: number;
  /** 组织时区当天的日历年（4 位）、月、日 */
  cal_year: number;
  month: number;
  day: number;
}
export interface RnOptions {
  factories: RnFactory[];
  all_factories: { code: string; name: string }[];
  locations: RnOption[];
  modes: RnOption[];
  file_types: RnOption[];
  /** 默认的产品文件类型（ENT） */
  file_type: string;
  years: number[];
}
/** 名称的一段：k 为 location / file_type / mode_type / year / month / week / day / extra（自定义）/ serial（流水号） */
export interface RnPart {
  k: string;
  v?: string | number;
}
export interface RnItem {
  id: number;
  report_name: string;
  serial_no: number | string;
  factory_code: string;
  factory_name: string;
  location: string;
  file_type: string;
  mode_type: string;
  /** 自定义内容（多段用「-」连接） */
  extra: string;
  /** 名称里没有的段：年月周日为 0，文字为空串 */
  month: number;
  week: number;
  day: number;
  /** 2 位年 */
  year: number;
  year_full: number;
  created_by: string;
  created_name: string;
  created_at: string;
}
/** 修改前读到的一条（2026-12-28）：名称各段按顺序带内容（年 4 位；流水号为 null 时留空，即接着这一组排）；
 *  composed 为 false 时名称与各段对不上（导入时按文件原样登记），保存后按各段重新组成 */
export interface RnEditInfo {
  id: number;
  report_name: string;
  factory_code: string;
  factory_name: string;
  parts: { k: string; v: string | number | null }[];
  composed: boolean;
}
/** 修改预览：修改后的名称、流水号，有没有改动，这一组已排到的流水号 */
export interface RnEditPreview {
  name: string;
  serial_no: number;
  last_no: number;
  changed: boolean;
}
/** 删除、修改后计数器退回了的一组（2026-12-28 删多少退回多少）：from 退回前、to 退回后，下次从 to + 1 开始排 */
export interface RnBack {
  from: number;
  to: number;
}
/** 导入检查结果的一行；status：new 登记 / auto 系统排号 / exists 已有、跳过 / bad 放不下、跳过 */
/** 按行的提示：跳过的原因，或没登记的格子 */
export interface RnImportNote {
  row: number;
  skipped: boolean;
  code: string;
  message: string;
  params: Record<string, unknown>;
}
/** 导入前的检查（后端另有逐行结果，页面不用） */
export interface RnImportCheck {
  /** 将登记的行数 */
  new: number;
  /** 没有名称和流水号、要用户确认由系统排号的行数，与各行将排的名称（最多列 200 行） */
  auto: number;
  auto_rows: { row: number; name: string }[];
  /** 文件里没有的主要列名 */
  missing: string[];
  /** 与系统列名不同、不能导入的列名 */
  ignored: string[];
  /** 系统里没有的选项（有就不能导入） */
  problems: { code: string; message: string; params: Record<string, unknown> }[];
  notes: RnImportNote[];
}
export interface RnPage {
  items: RnItem[];
  total: number;
  page: number;
  page_size: number;
}
