import { http } from "./http";
import type {
  Box0832Detail,
  Box0832GenResult,
  Box0832ImportCheck,
  Box0832ImportResult,
  Box0832Overview,
  Box0832Pi,
  PageResult,
  PltDetail,
  PltGenResult,
  PltOverview,
  PltPi,
  RnBack,
  RnEditInfo,
  RnEditPreview,
  RnImportCheck,
  RnItem,
  RnOptions,
  RnPage,
  RnPart,
  UnpushedBill,
} from "@/types/api";

type Q = Record<string, unknown>;

const rnUpload = <T>(file: Blob, params: Q) =>
  http.post<any, T>("/report/report-name/import", file, {
    params,
    headers: { "Content-Type": "application/octet-stream" },
    timeout: 0,
  });

const boxUpload = <T>(file: Blob, params: Q) =>
  http.post<any, T>("/report/box0832/import", file, {
    params,
    headers: { "Content-Type": "application/octet-stream" },
    timeout: 0,
  });

/** 去掉空串 / null / undefined，避免后端把空串当作筛选条件。 */
export function clean(params?: Q): Q | undefined {
  if (!params) return params;
  const out: Q = {};
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") out[k] = v;
  });
  return out;
}

const get = <T = any>(url: string, params?: Q) => http.get<T, T>(url, { params: clean(params) });
const post = <T = any>(url: string, data?: unknown, silent = false) => http.post<T, T>(url, data, { silent });
const put = <T = any>(url: string, data?: unknown) => http.put<T, T>(url, data);
const del = <T = any>(url: string, params?: Q) => http.delete<T, T>(url, { params: clean(params) });
const enc = encodeURIComponent;

export const api = {
  // ---------------- 账户与登录
  /** 带 X-SN-Client: web：页面登录，普通操作员、审计员同一账户只在最后登录的页面有效；系统管理员可多页签同时登录。 */
  login: (emp_no: string, password: string) =>
    http.post<any, any>("/auth/login", { emp_no, password }, { headers: { "X-SN-Client": "web" } }),
  me: () => get("/auth/me"),
  /** 启用的业务模块（后端 SN_MODULES）：前端据此显示菜单。 */
  modules: () => http.get<{ modules: string[] }, { modules: string[] }>("/modules", { silent: true }),
  changePassword: (old_password: string, new_password: string) => post("/auth/password", { old_password, new_password }),
  setLang: (lang: string | null) => put("/auth/lang", { lang }),
  users: (params?: Q) => get("/users", params),
  createUser: (data: Q) => post("/users", data),
  updateUser: (id: number, data: Q) => put(`/users/${id}`, data),
  disableUser: (id: number) => post(`/users/${id}/disable`),
  enableUser: (id: number) => post(`/users/${id}/enable`),
  resetPassword: (id: number, password: string) => post(`/users/${id}/reset-password`, { password }),
  resetSecret: (id: number) => post(`/users/${id}/reset-secret`),
  viewSecret: (id: number) => get(`/users/${id}/secret`),

  // ---------------- 生产组织与 MES 对接配置
  factories: () => get("/factories"),
  syncFactories: () => http.post("/factories/sync", null, { timeout: 0 }),
  saveMesConfig: (code: string, data: Q) => put(`/factories/${enc(code)}/mes-config`, data),
  testMes: (code: string, data: Q) => post(`/factories/${enc(code)}/mes-test`, data),
  mesTogglePreview: (code: string) => get(`/factories/${enc(code)}/mes-toggle`),
  toggleMes: (code: string, enabled: boolean) => post(`/factories/${enc(code)}/mes-toggle`, { enabled }),

  // ---------------- 金蝶连接（生产订单页，只有系统管理员）
  k3Config: () => get("/k3-config"),
  testK3Config: (data: Q) => http.post<any, any>("/k3-config/test", data, { timeout: 0 }),
  saveK3Config: (data: Q) => http.put<any, any>("/k3-config", data, { timeout: 0 }),
  resetK3Config: () => http.post<any, any>("/k3-config/reset", {}, { timeout: 0 }),

  // ---------------- 生产订单快照
  orders: (params?: Q) => get("/orders", params),
  orderMeta: () => get("/orders/meta"),
  /** 同步进度（页面轮询）：失败不弹提示 */
  orderSyncProgress: () => http.get<any, any>("/orders/sync-progress", { silent: true }),
  orderDepartments: (params?: Q) => get("/orders/departments", params),
  orderLines: (billNo: string) => get(`/orders/${enc(billNo)}/lines`),
  orderCustomers: (q?: string) => get("/orders/customers", { q }),
  orderTargets: (q?: string, limit?: number, pi?: string) => get("/orders/targets", { q, limit, pi }),
  syncOrder: (bill_no: string) => http.post<any, any>("/orders/sync", { bill_no }, { timeout: 0 }),
  compareOrders: () => http.post<any, any>("/orders/compare", {}, { timeout: 0 }),
  pageSyncOrders: () => post("/orders/page-sync", {}, true),
  syncConfig: () => get("/orders/sync-config"),
  saveSyncConfig: (data: { interval_minutes?: number; paused?: boolean; start_date?: string }) => put("/orders/sync-config", data),
  rebuildOrders: () => http.post<any, any>("/orders/rebuild", {}, { timeout: 0 }),
  fillAttach: (bill_no: string, seq: number, value: string) => put("/orders/attach", { bill_no, seq, value }),
  fillLength: (bill_no: string, seq: number, value: string) => put("/orders/length", { bill_no, seq, value }),
  fillUnit: (bill_no: string, seq: number, value: string) => put("/orders/unit", { bill_no, seq, value }),
  orderAlerts: (params?: Q) => get("/orders/alerts", params),
  handleOrderAlert: (id: number, data: Q) => post(`/orders/alerts/${id}/handle`, data),

  // ---------------- 规则
  rules: (params?: Q) => get("/rules", params),
  rulePrefixes: (params?: Q) => get("/rules/prefixes", params),
  rulePrefixUsage: (prefix: string) => get("/rules/prefixes/usage", { prefix }),
  rulePrefixGrow: (data: Q) => put("/rules/prefixes/grow", data),
  createRule: (data: Q) => post("/rules", data),
  updateRule: (id: number, data: Q) => put(`/rules/${id}`, data),
  deleteRule: (id: number) => del(`/rules/${id}`),
  previewRule: (data: Q) => post("/rules/preview", data, true),
  ruleOptions: (params: Q) => get("/rules/options", params),
  selectLineRule: (data: Q) => post("/rules/line-select", data),
  /** 识别码适用客户：规则库页面保存即生效；impact 为改之前查看受影响的 PI */
  setIncCustomers: (id: number, data: Q) => put(`/rules/${id}/inc-customers`, data),
  incCustomersImpact: (id: number, data: Q) => post(`/rules/${id}/inc-customers/impact`, data),

  // ---------------- SN 生成与删号
  genPis: (params?: Q) => get("/generate/pis", params),
  genContext: (params: { pi?: string; bill_no?: string }) => get("/generate/context", params),
  genPreview: (data: Q, silent = false) => post("/generate/preview", data, silent),
  /** PI 双 SN 开关：本 PI 下有号时不能改（须全部删号后才能修改） */
  genDual: (pi_no: string, dual: boolean) => post("/generate/dual", { pi_no, dual }),
  /** 物料行 SN2 生成 / 不生成（双 SN 的 PI）：off = true 不生成 */
  genSn2Off: (pi_no: string, lines: { bill_no: string; seq: number }[], off: boolean) => post("/generate/sn2-off", { pi_no, lines, off }),
  /** skipDups：预演有重号时确认跳过这些号继续生成（2026-12-15；没有重号时不传） */
  genRun: (token: string, skipDups = false) => post("/generate/run", skipDups ? { token, skip_dups: true } : { token }),
  genJobs: (pi: string, limit?: number) => get("/generate/jobs", { pi, limit }),
  genProgress: (batch: string) => get(`/generate/batches/${enc(batch)}`),
  cancelGen: (batch: string) => post(`/generate/batches/${enc(batch)}/cancel`, {}),
  /** 空号段：PI 流水 1～最大号之间没有号的连续段（删号腾出），最大号与下一个号。 */
  genGaps: (pi: string) => get("/generate/gaps", { pi }),
  genSegments: (pi: string, bill_no: string) => get("/generate/segments", { pi, bill_no }),
  genSegmentSns: (params: {
    pi: string; bill_no: string; bill_seq?: number; seq_pi: string; seq_prefix?: string | null; start: number; end: number;
    page: number; size: number;
  }) =>
    get("/generate/segments/sns", params),
  /** 删号范围：单据 bills / 物料行 lines，或 SN 起止号 start_sn、end_sn（只填起号 = 单枚）。 */
  genDeletePreview: (data: Q) => post("/generate/delete/preview", data),
  /** 删号：状态不限；额度还给号现在挂的物料行，删前缀最后一段时前缀最大号退回，删中间或前面的号留下空号段；原因选填。 */
  genDelete: (data: Q) => post("/generate/delete", data),
  genDeleted: (pi: string) => get("/generate/deleted", { pi }),
  /** 撤销物料行配置（待处理、可生成页签）：还没有号的行，物料行规则、手填的附件项次、米数、产品单位恢复为未配置；有号的行跳过。 */
  revokeConfig: (pi_no: string, lines: { bill_no: string; seq: number }[]) => post("/generate/revoke-config", { pi_no, lines }),
  /** 生成页过滤配置（物料行失效条件，全系统一套）：业务状态、领料状态（都可为空；空的一项不限，两项都空 = 不过滤），enabled = 有没有条件。 */
  saveVoidRule: (data: { enabled: boolean; biz_status: string[]; pick_status: string[] }) => put("/generate/void-rule", data),

  // ---------------- SN 分配
  allocPis: (params?: Q) => get("/allocation/pis", params),
  allocContext: (pi: string) => get("/allocation/context", { pi }),
  allocPreview: (data: Q) => post("/allocation/preview", data),
  allocate: (data: Q) => post("/allocation/allocate", data),

  // ---------------- 交付批次与推送
  deliveryBatches: (params?: Q) => get("/delivery/batches", params),
  deliveryBatch: (batchNo: string) => get(`/delivery/batches/${enc(batchNo)}`),
  deliveryBatchItems: (batchNo: string, params?: Q) => get(`/delivery/batches/${enc(batchNo)}/items`, params),
  confirmBatch: (batchNo: string, reason: string, basis: string, silent = false) => post(`/delivery/batches/${enc(batchNo)}/confirm`, { reason, basis }, silent),
  voidBatch: (batchNo: string, reason: string, basis: string) => post(`/delivery/batches/${enc(batchNo)}/void`, { reason, basis }),
  /** 按单据人工确认：还有号没推送成功的单据；确认一次一个组织的一张 PI，应答的 bills 是没处理完的，照它接着调。 */
  deliveryBills: (params?: Q) => get<PageResult<UnpushedBill>>("/delivery/bills", params),
  confirmBills: (data: Q, silent = false) => post<{ qty: number; bills: { bill_no: string; qty: number }[] }>("/delivery/bills/confirm", data, silent),
  resumePush: (factory_code: string, key: string, bill_no?: string) => post("/delivery/resume", { factory_code, key, bill_no }),
  remainingPush: (factory_code: string, key: string) => get("/delivery/remaining", { factory_code, key }),
  deliveryAlerts: (params?: Q) => get("/delivery/alerts", params),
  handleDeliveryAlert: (id: number, note: string) => post(`/delivery/alerts/${id}/handle`, { note }),

  // ---------------- SN 导出（只读）
  exportBills: (params?: Q) => get("/export/bills", params),
  exportLines: (params: Q) => get("/export/lines", params),
  exportSegments: (params?: Q) => get("/export/segments", params),
  exportItems: (params?: Q) => get("/export/items", params),

  // ---------------- 转单 / 转组织
  transferSources: (params: Q) => get("/transfers/sources", params),
  transferLocate: (q: string) => get("/transfers/locate", { q }),
  transferPreview: (data: Q) => post("/transfers/preview", data),
  transferCreate: (data: Q) => post("/transfers", data),
  billTransferPreview: (data: Q) => post("/transfers/bill/preview", data),
  billTransfer: (data: Q) => post("/transfers/bill", data),
  billTransfers: (params?: Q) => get("/transfers/bill", params),
  billTransferOne: (id: number) => get(`/transfers/bill/${id}`),
  billTransferItems: (id: number, params?: Q) => get(`/transfers/bill/${id}/items`, params),
  orgCandidates: (data: Q) => post("/transfers/org/candidates", data),
  orgDirect: (data: Q) => post("/transfers/org/direct", data),
  transfers: (params?: Q) => get("/transfers", params),
  orgTransfers: (params?: Q) => get("/transfers/org", params),
  orgTransfer: (id: number) => get(`/transfers/org/${id}`),
  orgTransferItems: (id: number, params?: Q) => get(`/transfers/org/${id}/items`, params),

  // ---------------- SN 导入：xlsx 直接作请求体（不经 multipart）；先检查，再确定导入
  snImportCheck: (file: Blob) =>
    http.post<any, any>("/sn-import/check", file, { headers: { "Content-Type": "application/octet-stream" }, timeout: 0 }),
  snImportRun: (file: Blob, file_name: string) =>
    http.post<any, any>("/sn-import", file, {
      params: { file_name },
      headers: { "Content-Type": "application/octet-stream" },
      timeout: 0,
    }),
  snImportItems: (params?: Q) => get("/sn-import/items", params),
  snImportList: (params?: Q) => get("/sn-import/imports", params),
  snImportSummary: (no: string) => get(`/sn-import/imports/${enc(no)}`),
  snImportDelete: (no: string, reason?: string | null) => post(`/sn-import/imports/${enc(no)}/delete`, { reason: reason || null }),

  // ---------------- 查询与留痕
  items: (params?: Q) => get("/sn", params),
  snExportCheck: (params?: Q) => get("/sn/export-check", params),
  audits: (params?: Q) => get("/audits", params),
  auditExportCheck: (params?: Q) => get("/audits/export-check", params),
  auditMeta: () => get("/audits/meta"),
  dashboard: () => get("/dashboard"),
  /** 首页 SN 生成排行榜：period = today / week / month / year / all，factory_code 只影响 PI 排行。 */
  dashboardRank: (params?: Q) => get("/dashboard/rank", params),
  /** 生成趋势（按时、日、月分格，各组织堆叠 + 上期同期对照） */
  dashboardTrend: (params?: Q) => get("/dashboard/trend", params),
  /** 各生产组织当前状况：订单生成覆盖、交付进度、异常数 */
  dashboardOrgStatus: () => get("/dashboard/org-status"),

  // ---------------- 登记管理：SN号登记（原登记表，所有账户可维护）
  registerList: (params?: Q) => get("/report/register", params),
  registerExportCheck: (params?: Q) => get("/report/register/export-check", params),
  registerCreate: (data: Q) => post("/report/register", data),
  registerUpdate: (id: number, data: Q) => put(`/report/register/${id}`, data),
  registerDelete: (id: number) => post(`/report/register/${id}/delete`),
  /** 批量（2026-12-15）：一次操作一条提交，一次「后退」整批撤销 */
  registerBatchCreate: (rows: Q[], source: "paste" | "copy") => post("/report/register/batch-create", { rows, source }),
  registerBatchUpdate: (items: { id: number; ver: number }[], key: string, value: string) =>
    post("/report/register/batch-update", { items, key, value }),
  registerBatchDelete: (items: { id: number }[]) => post("/report/register/batch-delete", { items }),
  /** 数据列（内置列 + 新增列，按页面顺序）；新增、修改、删除列只有系统管理员、管理员 */
  registerColumns: () => get("/report/register/columns"),
  /** 下拉选项：已登记过的年度、全部生产组织 */
  registerOptions: () => get("/report/register/options"),
  registerColCreate: (data: Q) => post("/report/register/columns", data),
  registerColUpdate: (id: number, data: Q) => put(`/report/register/columns/${id}`, data),
  registerColDelete: (id: number) => post(`/report/register/columns/${id}/delete`),
  /** 提交记录：后退、前进、撤销某条、发布、回滚（整表 / 单行） */
  registerHistory: (params?: Q) => get("/report/register/history", params),
  registerHead: () => get("/report/register/history/head"),
  registerCommit: (id: number) => get(`/report/register/history/${id}`),
  registerUndo: (expect_id?: number) => post("/report/register/undo", { expect_id }),
  registerRedo: (expect_id?: number) => post("/report/register/redo", { expect_id }),
  registerRevert: (id: number) => post(`/report/register/history/${id}/revert`),
  registerRollback: (commit_id: number) => post("/report/register/rollback", { commit_id }),
  registerReleases: () => get("/report/register/releases"),
  registerRelease: (data: Q) => post("/report/register/releases", data),
  registerRowHistory: (id: number) => get(`/report/register/${id}/history`),
  registerRowRestore: (id: number, commit_id: number) => post(`/report/register/${id}/restore`, { commit_id }),
  // ---------------- 登记管理 · 0832箱号登记（2026-12-15）：每张 PI 的箱号各自从 1 起；只能作废最新一批；已结单只读
  box0832Overview: () => get<Box0832Overview>("/report/box0832"),
  box0832CreatePi: (pi_no: string) => post<Box0832Pi>("/report/box0832", { pi_no }),
  box0832Detail: (pi: string) => get<Box0832Detail>(`/report/box0832/${enc(pi)}`),
  /** 生成下一批：起止箱号由后端按本 PI 当前最大箱号计算，操作人取登录账户；idem_key 防重复提交（重复时返回原批次） */
  box0832Generate: (pi: string, data: { site_code: string; fill_date: string; qty: number; idem_key: string }) =>
    post<Box0832GenResult>(`/report/box0832/${enc(pi)}/batches`, data),
  box0832Void: (pi: string, batchId: number) => post(`/report/box0832/${enc(pi)}/batches/${batchId}/void`),
  box0832Close: (pi: string) => post<Box0832Pi>(`/report/box0832/${enc(pi)}/close`),
  box0832Reopen: (pi: string) => post<Box0832Pi>(`/report/box0832/${enc(pi)}/reopen`),
  box0832DeletePi: (pi: string) => post(`/report/box0832/${enc(pi)}/delete`),
  /** 导入（2026-12-24）：xlsx 直接作请求体；先检查（不写库），再用同一个文件导入；idem_key 防重复提交（重复时返回原结果） */
  box0832ImportCheck: (file: Blob) => boxUpload<Box0832ImportCheck>(file, { check: true }),
  /** 导入：箱号与编号规则不一致时带检查给的 confirm（按文件原样导入） */
  box0832Import: (file: Blob, params: { file_name: string; idem_key: string; confirm?: string }) =>
    boxUpload<Box0832ImportResult>(file, params),

  // ---------------- 登记管理 · 0832托号登记（2026-12-17，复制 0832箱号登记）：每张 PI 的托号各自从 1 起；只能作废最新一批；已结单只读
  pltOverview: () => get<PltOverview>("/report/pallet"),
  pltCreatePi: (pi_no: string) => post<PltPi>("/report/pallet", { pi_no }),
  pltDetail: (pi: string) => get<PltDetail>(`/report/pallet/${enc(pi)}`),
  /** 生成下一批：起止托号由后端按本 PI 当前最大托号计算，操作人取登录账户；idem_key 防重复提交（重复时返回原批次） */
  pltGenerate: (pi: string, data: { site_code: string; fill_date: string; qty: number; idem_key: string }) =>
    post<PltGenResult>(`/report/pallet/${enc(pi)}/batches`, data),
  pltVoid: (pi: string, batchId: number) => post(`/report/pallet/${enc(pi)}/batches/${batchId}/void`),
  pltClose: (pi: string) => post<PltPi>(`/report/pallet/${enc(pi)}/close`),
  pltReopen: (pi: string) => post<PltPi>(`/report/pallet/${enc(pi)}/reopen`),
  pltDeletePi: (pi: string) => post(`/report/pallet/${enc(pi)}/delete`),

  // ---------------- 登记管理 · 报告命名排号（2026-12-18）：名称各段可开关、换顺序（2026-12-23），默认 位置-文件类型-模式-周-年-流水号
  rnOptions: () => get<RnOptions>("/report/report-name/options"),
  rnList: (params: Q) => get<RnPage>("/report/report-name", params),
  /** 按当前各段（parts 为 JSON）预览将生成的第一个、最后一个名称，不占号；错误由页面显示在预览处 */
  rnPreview: (params: { factory_code: string; qty: number; parts: string }) =>
    http.get<any, { first: string; last: string; serial_no: number }>("/report/report-name/preview", { params, silent: true }),
  /** 生成：流水号由后端计算，创建人取登录账户；idem_key 防重复提交（重复时返回原记录） */
  rnCreate: (data: { factory_code: string; qty: number; parts: RnPart[]; idem_key: string }) =>
    post<{ items: RnItem[]; duplicate: boolean }>("/report/report-name", data),
  /** 导入：xlsx 直接作请求体；先检查（不写库），再用同一个文件导入 */
  rnImportCheck: (file: Blob, factory_code: string) => rnUpload<RnImportCheck>(file, { factory_code, check: true }),
  rnImport: (file: Blob, params: { factory_code: string; file_name: string; idem_key: string; auto: boolean }) =>
    rnUpload<{ imported: number; skipped: number; duplicate: boolean }>(file, params),
  rnDelete: (ids: number[]) =>
    post<{ deleted: number; skipped: number; names: string[]; back: RnBack[] }>("/report/report-name/batch-delete", { ids }),
  /** 修改（2026-12-28）：读一条的各段、按各段预览（不占号，错误由弹窗显示在预览处）、保存（expect 为页面上看到的名称） */
  rnEditInfo: (id: number) => get<RnEditInfo>(`/report/report-name/${id}`),
  rnEditPreview: (id: number, parts: string) =>
    http.get<any, RnEditPreview>(`/report/report-name/${id}/preview`, { params: { parts }, silent: true }),
  rnUpdate: (id: number, data: { expect: string; parts: RnPart[] }) =>
    post<{ item: RnItem; changed: boolean; back: RnBack[] }>(`/report/report-name/${id}`, data),
  rnOptionAdd: (kind: string, code: string) => post("/report/report-name/options", { kind, code }),
  rnOptionState: (kind: string, code: string, enabled: boolean) => post("/report/report-name/options/state", { kind, code, enabled }),
  /** xlsx 直接作请求体（与 SN 导入相同） */
  /** 导入前检查列名（不写库）：将导入的行数、不能导入的列名、内容的问题（有就不能导入） */
  registerImportCheck: (file: Blob) =>
    http.post<any, { total: number; ignored: string[]; problems: { code: string; message: string; params: Record<string, unknown> }[] }>("/report/register/import", file, {
      params: { check: true },
      headers: { "Content-Type": "application/octet-stream" },
      timeout: 0,
    }),
  registerImport: (file: Blob, file_name: string) =>
    http.post<any, any>("/report/register/import", file, {
      params: { file_name },
      headers: { "Content-Type": "application/octet-stream" },
      timeout: 0,
    }),
};

function withQuery(path: string, params: Q) {
  const q = new URLSearchParams();
  Object.entries(clean(params) || {}).forEach(([k, v]) => q.set(k, String(v)));
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

const base = import.meta.env.VITE_API_BASE_URL || "/api";
export const urls = {
  exportFile: (params: Q) => withQuery(`${base}/export/file`, params),
  deliveryExport: (batchNo: string) => `${base}/delivery/batches/${enc(batchNo)}/export`,
  outList: (id: number) => `${base}/transfers/org/${id}/out-list`,
  snExport: (params: Q) => withQuery(`${base}/sn/export`, params),
  auditExport: (params: Q) => withQuery(`${base}/audits/export`, params),
  snImportTemplate: () => `${base}/sn-import/template`,
  registerExport: (params: Q) => withQuery(`${base}/report/register/export`, params),
  /** 0832箱号登记导出：pi_no 为一张 PI，不传为全部 PI（2026-12-15）；site 为一个生产部门，不传为全部生产部门（2026-12-16；2026-12-17 起厂区改为生产部门） */
  box0832Export: (piNo?: string, site?: string) =>
    withQuery(`${base}/report/box0832/export`, { pi_no: piNo, site_code: site || undefined }),
  /** 0832箱号登记导入模板（2026-12-24） */
  box0832ImportTemplate: () => `${base}/report/box0832/import/template`,
  /** 0832托号登记导出（2026-12-17，同 0832箱号登记）：pi_no 为一张 PI，不传为全部 PI；site 为一个生产部门，不传为全部 */
  pltExport: (piNo?: string, site?: string) =>
    withQuery(`${base}/report/pallet/export`, { pi_no: piNo, site_code: site || undefined }),
  /** 报告命名排号导出（2026-12-18）：按当前筛选 */
  rnImportTemplate: () => `${base}/report/report-name/import/template`,
  rnExport: (params: Q) => withQuery(`${base}/report/report-name/export`, params),
  rankExport: (params: Q) => withQuery(`${base}/dashboard/rank/export`, params),
  /** 预演的重号明细（xlsx，只对发起人有效，2026-12-15） */
  genDupExport: (token: string) => withQuery(`${base}/generate/dups-export`, { token }),
};

export default http;
