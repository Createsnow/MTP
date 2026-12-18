<template>
  <div class="page page--fill rn-page">
    <PageHead :title="t('rn.title')" :desc="t('rn.desc')">
      <el-button @click="openOptions"><el-icon><Setting /></el-icon><span>{{ t("rn.options") }}</span></el-button>
      <el-button :loading="exporting" :disabled="!state.total" @click="exportXlsx"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
    </PageHead>

    <!-- 第一行：新增（选组织、工厂位置、模式类型，其余自动），右侧预览将生成的名称 -->
    <div class="surface entry">
      <template v-if="opts.factories.length">
        <label class="fld">
          <span>{{ t("rn.org") }}</span>
          <el-select v-if="opts.factories.length > 1" v-model="form.factory_code" class="w-org" filterable>
            <el-option v-for="f in opts.factories" :key="f.code" :value="f.code" :label="f.name || f.code" />
          </el-select>
          <b v-else class="fixed-val">{{ curFactory?.name || curFactory?.code }}</b>
        </label>
        <label class="fld pick">
          <span>{{ t("rn.location") }}</span>
          <el-select v-model="form.location" class="w-opt" :placeholder="t('rn.location')">
            <el-option v-for="o in enabledLocations" :key="o.code" :value="o.code" :label="o.code" />
          </el-select>
        </label>
        <label class="fld">
          <span>{{ t("rn.fileType") }}</span>
          <el-tooltip :content="t('rn.fixed')" placement="top"><b class="fixed-val mono">{{ opts.file_type }}</b></el-tooltip>
        </label>
        <label class="fld pick">
          <span>{{ t("rn.mode") }}</span>
          <el-select v-model="form.mode_type" class="w-opt" :placeholder="t('rn.mode')">
            <el-option v-for="o in enabledModes" :key="o.code" :value="o.code" :label="o.code" />
          </el-select>
        </label>
        <label v-if="curFactory" class="fld">
          <span>{{ t("rn.week") }} / {{ t("rn.year") }}</span>
          <el-tooltip :content="t('rn.auto')" placement="top">
            <b class="fixed-val num">{{ t("rn.weekText", { week: curFactory.week, year: yy(curFactory.year) }) }}</b>
          </el-tooltip>
        </label>
        <div class="preview" :class="{ empty: !previewName }">
          <template v-if="previewName">
            <el-tooltip :content="t('rn.nextTip')" placement="top"><span class="muted">{{ t("rn.next") }}</span></el-tooltip>
            <b class="mono">{{ previewName }}</b>
          </template>
          <span v-else>{{ t("rn.pickAll") }}</span>
        </div>
        <el-button type="primary" class="gen-btn" :loading="busy === 'gen'" :disabled="!previewName" @click="generate">
          <el-icon><Plus /></el-icon><span>{{ t("rn.add") }}</span>
        </el-button>
      </template>
      <span v-else class="muted">{{ t("rn.noFactory") }}</span>
    </div>

    <!-- 刚生成的名称：大字显示、一键复制 -->
    <div v-if="lastItem" class="surface last">
      <el-icon class="ok"><CircleCheckFilled /></el-icon>
      <span class="muted">{{ t("rn.last") }}</span>
      <b class="mono big">{{ lastItem.report_name }}</b>
      <el-button size="small" @click="copyName(lastItem.report_name)"><el-icon><DocumentCopy /></el-icon><span>{{ t("rn.copy") }}</span></el-button>
      <span class="grow" />
      <el-button link @click="lastItem = null"><el-icon><Close /></el-icon></el-button>
    </div>

    <!-- 主体：查询条件 + 列表 -->
    <div class="surface fill">
      <div class="toolbar">
        <el-select v-model="f.factory_code" :placeholder="t('rn.orgAll')" clearable filterable class="w-f-org" @change="load(1)">
          <el-option v-for="o in filterFactories" :key="o.code" :value="o.code" :label="o.name" />
        </el-select>
        <el-select v-model="f.location" :placeholder="t('rn.locationAll')" clearable class="w-f" @change="load(1)">
          <el-option v-for="o in opts.locations" :key="o.code" :value="o.code" :label="o.code + (o.enabled ? '' : t('rn.optionOffHint'))" />
        </el-select>
        <el-select v-model="f.file_type" :placeholder="t('rn.fileTypeAll')" clearable class="w-f" @change="load(1)">
          <el-option :value="opts.file_type" :label="opts.file_type" />
        </el-select>
        <el-select v-model="f.mode_type" :placeholder="t('rn.modeAll')" clearable class="w-f" @change="load(1)">
          <el-option v-for="o in opts.modes" :key="o.code" :value="o.code" :label="o.code + (o.enabled ? '' : t('rn.optionOffHint'))" />
        </el-select>
        <el-select v-model="f.year" :placeholder="t('rn.yearAll')" clearable class="w-f" @change="load(1)">
          <el-option v-for="y in yearOptions" :key="y" :value="y" :label="yy(y)" />
        </el-select>
        <el-input-number v-model="f.week" :min="1" :max="53" :placeholder="t('rn.weekPh')" controls-position="right" class="w-week" @change="load(1)" />
        <el-input v-model="f.keyword" :placeholder="t('rn.keyword')" clearable prefix-icon="Search" class="w-kw" @keyup.enter="load(1)" @clear="load(1)" />
        <el-checkbox v-model="f.with_voided" @change="load(1)">{{ t("rn.withVoided") }}</el-checkbox>
        <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
        <el-button @click="reset">{{ t("common.reset") }}</el-button>
      </div>
      <div v-loading="loading" class="fill-body">
        <el-table :data="state.items" size="small" height="100%" border :row-class-name="rowClass"
          :empty-text="filtered ? t('rn.emptyFilter') : t('rn.empty')">
          <el-table-column :label="t('rn.seq')" width="56" align="center">
            <template #default="{ $index }"><span class="num muted">{{ (state.page - 1) * state.pageSize + $index + 1 }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.serial')" width="76" align="center">
            <template #default="{ row }"><span class="num">{{ row.serial_no }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.name')" min-width="190">
            <template #default="{ row }">
              <span class="chip mono" :class="{ gone: row.status !== 'valid' }">{{ row.report_name }}</span>
              <el-tooltip v-if="row.status !== 'valid'" :content="t('rn.voidedInfo', { who: who(row.voided_name, row.voided_by), time: fmt(row.voided_at) })" placement="top">
                <el-tag size="small" type="info" class="void-tag">{{ t("rn.voidedTag") }}</el-tag>
              </el-tooltip>
              <el-button v-else link size="small" class="copy-btn" @click="copyName(row.report_name)"><el-icon><DocumentCopy /></el-icon></el-button>
            </template>
          </el-table-column>
          <el-table-column :label="t('rn.creator')" min-width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ who(row.created_name, row.created_by) }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.createdAt')" width="168" class-name="nowrap">
            <template #default="{ row }"><span class="num">{{ fmt(row.created_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.org')" min-width="100" show-overflow-tooltip>
            <template #default="{ row }">{{ row.factory_name || row.factory_code }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.location')" width="80" align="center" prop="location" />
          <el-table-column :label="t('rn.fileType')" width="96" align="center" prop="file_type" />
          <el-table-column :label="t('rn.mode')" width="80" align="center" prop="mode_type" />
          <el-table-column :label="t('rn.week')" width="56" align="center" prop="week" />
          <el-table-column :label="t('rn.year')" width="56" align="center">
            <template #default="{ row }">{{ yy(row.year_full) }}</template>
          </el-table-column>
          <el-table-column :label="t('common.actions')" width="64" align="center" fixed="right">
            <template #default="{ row }">
              <el-button v-if="row.status === 'valid'" link type="danger" size="small" :loading="busy === `void${row.id}`" @click="voidRow(row)">{{ t("rn.void") }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="pager">
        <el-pagination layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
          :current-page="state.page" :page-sizes="[20, 50, 100, 200]" @current-change="load" @size-change="onSize" />
      </div>
    </div>

    <!-- 下拉选项设置（所有账户） -->
    <el-dialog v-model="optDlg" :title="t('rn.optionsTitle')" width="560px" append-to-body>
      <p class="muted help">{{ t("rn.optionsHelp") }}</p>
      <div class="opt-cols">
        <div v-for="k in KINDS" :key="k.kind" class="opt-col">
          <h4>{{ t(k.label) }}</h4>
          <div v-for="o in k.list()" :key="o.code" class="opt-row">
            <span class="mono" :class="{ off: !o.enabled }">{{ o.code }}</span>
            <el-switch :model-value="o.enabled" size="small" :loading="busy === `opt${k.kind}${o.code}`" @change="(v: string | number | boolean) => toggleOption(k.kind, o.code, !!v)" />
          </div>
          <div class="opt-add">
            <el-input v-model="newOpt[k.kind]" size="small" :placeholder="t('rn.optionPh')" maxlength="8" @keyup.enter="addOption(k.kind)" />
            <el-button size="small" :loading="busy === `add${k.kind}`" @click="addOption(k.kind)">{{ t("rn.optionAdd") }}</el-button>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button @click="optDlg = false">{{ t("common.close") }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 登记管理 · 报告命名排号（2026-12-18，按需求表「数据报告命名排号」）：
 * - 名称 = 工厂位置-产品文件类型-模式类型-周-年-周流水号（如 AD-ENT-SM-51-26-1）；
 * - 新增行：组织（只绑一个时自动带出）、工厂位置、模式类型从下拉选；产品文件类型固定；周、年按组织时区的当天自动取；
 *   周流水号由后端在行锁内自增（按工厂位置 + 周，每周从 1 起），页面只预览；生成后自动复制到剪贴板；
 * - 每次「生成名称」带幂等键：网络重试、连点不会多排一个号（成功后才换新键）；
 * - 列表按组织、工厂位置、产品文件类型、模式类型、年、周筛选（需求表黄色列），可导出；作废只标记，名称不回收；
 * - 下拉选项（工厂位置、模式类型）所有账户都可在「选项设置」里维护（只增不删，可停用）。
 * 所有页面账户都可用，与号池、MES 接口无关。
 */
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, urls } from "@/api";
import type { RnItem, RnOption, RnOptions } from "@/types/api";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { copyText } from "@/utils/clipboard";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";

const { t } = useI18n();
const { fmt } = useTime();

const opts = ref<RnOptions>({
  factories: [],
  all_factories: [],
  locations: [],
  modes: [],
  file_type: "ENT",
  seq: [],
  years: [],
});
const loading = ref(false);
const exporting = ref(false);
const busy = ref("");

const yy = (y: number) => String(y % 100).padStart(2, "0");
const who = (name: string | null, no: string | null) => (name && name !== no ? `${name}（${no}）` : no || name || "—");

// ---------------------------------------------------------------- 新增

function newKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c?.randomUUID) return c.randomUUID();
  return `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
}
/** 上次选的位置、模式记在本机（文员常用同一组合） */
const LAST_KEY = "rn.lastPick";
const saved = (() => {
  try {
    return JSON.parse(localStorage.getItem(LAST_KEY) || "{}") as Record<string, string>;
  } catch {
    return {};
  }
})();
const form = reactive({
  factory_code: saved.factory_code || "",
  location: saved.location || "",
  mode_type: saved.mode_type || "",
  idem_key: newKey(),
});
const enabledLocations = computed(() => opts.value.locations.filter((o) => o.enabled));
const enabledModes = computed(() => opts.value.modes.filter((o) => o.enabled));
const curFactory = computed(() => opts.value.factories.find((f) => f.code === form.factory_code));
/** 预览下一个名称（不占号）：本周这个位置已排到的流水号 + 1 */
const previewName = computed(() => {
  const fac = curFactory.value;
  if (!fac || !form.location || !form.mode_type) return "";
  const s = opts.value.seq.find((x) => x.location === form.location && x.year === fac.year && x.week === fac.week);
  return `${form.location}-${opts.value.file_type}-${form.mode_type}-${fac.week}-${yy(fac.year)}-${(s?.last_no || 0) + 1}`;
});
const lastItem = ref<RnItem | null>(null);

/** 选项载入后：所选不在（已停用、还没选）时取第一个 */
function fixPick() {
  const pick = (cur: string, list: { code: string }[]) => (list.some((x) => x.code === cur) ? cur : list[0]?.code || "");
  form.factory_code = pick(form.factory_code, opts.value.factories);
  form.location = pick(form.location, enabledLocations.value);
  form.mode_type = pick(form.mode_type, enabledModes.value);
}
watch(opts, fixPick);

async function generate() {
  if (!previewName.value || busy.value) return;
  busy.value = "gen";
  try {
    const r = await api.rnCreate({
      factory_code: form.factory_code,
      location: form.location,
      mode_type: form.mode_type,
      idem_key: form.idem_key,
    });
    // 成功后才换新的幂等键：请求失败（含超时）时再点一次用的还是同一个键，后端返回原记录，不会多排一个号
    form.idem_key = newKey();
    localStorage.setItem(LAST_KEY, JSON.stringify({ factory_code: form.factory_code, location: form.location, mode_type: form.mode_type }));
    const name = r.item.report_name;
    lastItem.value = r.item;
    if (r.duplicate) ElMessage.info(t("rn.duplicate", { name }));
    else if (await copyText(name)) ElMessage.success(t("rn.generated", { name }));
    else ElMessage.success(t("rn.generatedNoCopy", { name }));
    await reload();
  } finally {
    busy.value = "";
  }
}

async function copyName(name: string) {
  if (await copyText(name)) ElMessage.success(t("rn.copied", { text: name }));
  else ElMessage.error(t("common.copyFailed"));
}

// ---------------------------------------------------------------- 列表

const blankFilter = () => ({
  factory_code: "",
  location: "",
  file_type: "",
  mode_type: "",
  year: undefined as number | undefined,
  week: undefined as number | undefined,
  keyword: "",
  with_voided: false,
});
const f = reactive(blankFilter());
const state = reactive({ items: [] as RnItem[], total: 0, page: 1, pageSize: 20 });
const filtered = computed(() => !!(f.factory_code || f.location || f.file_type || f.mode_type || f.year || f.week || f.keyword.trim()));
/** 筛选的组织：自己可登记的 + 已有记录的（含别的组织） */
const filterFactories = computed(() => {
  const out = new Map<string, string>();
  for (const x of opts.value.factories) out.set(x.code, x.name || x.code);
  for (const x of opts.value.all_factories) if (!out.has(x.code)) out.set(x.code, x.name || x.code);
  return [...out].map(([code, name]) => ({ code, name }));
});
/** 年：已有记录的年 + 当前年 */
const yearOptions = computed(() => {
  const s = new Set(opts.value.years);
  for (const x of opts.value.factories) s.add(x.year);
  return [...s].sort((a, b) => b - a);
});
const rowClass = ({ row }: { row: RnItem }) => (row.status === "valid" ? "" : "voided-row");
const params = () => ({
  factory_code: f.factory_code,
  location: f.location,
  file_type: f.file_type,
  mode_type: f.mode_type,
  year: f.year,
  week: f.week ?? undefined,
  keyword: f.keyword.trim(),
  with_voided: f.with_voided ? "true" : undefined,
});

async function load(page = state.page) {
  loading.value = true;
  try {
    const r = await api.rnList({ ...params(), page, page_size: state.pageSize });
    state.items = r.items;
    state.total = r.total;
    state.page = r.page;
  } finally {
    loading.value = false;
  }
}
function onSize(n: number) {
  state.pageSize = n;
  load(1);
}
function reset() {
  Object.assign(f, blankFilter());
  load(1);
}
async function loadOptions() {
  opts.value = await api.rnOptions();
}
async function reload() {
  await Promise.all([loadOptions(), load()]);
}

async function voidRow(row: RnItem) {
  try {
    await ElMessageBox.confirm(t("rn.voidConfirm", { name: row.report_name }), t("rn.voidTitle"), {
      type: "warning",
      confirmButtonText: t("rn.void"),
      confirmButtonClass: "el-button--danger",
    });
  } catch {
    return;
  }
  busy.value = `void${row.id}`;
  try {
    await api.rnVoid(row.id);
    ElMessage.warning(t("rn.voided", { name: row.report_name }));
    if (lastItem.value?.id === row.id) lastItem.value = null;
    await reload();
  } finally {
    busy.value = "";
  }
}

async function exportXlsx() {
  exporting.value = true;
  try {
    await downloadWithToken(urls.rnExport(params()), "报告命名排号.xlsx");
  } catch (e) {
    ElMessage.error((e as Error).message);
  } finally {
    exporting.value = false;
  }
}

// ---------------------------------------------------------------- 选项设置

const optDlg = ref(false);
const newOpt = reactive<Record<string, string>>({ location: "", mode: "" });
const KINDS: { kind: string; label: string; list: () => RnOption[] }[] = [
  { kind: "location", label: "rn.location", list: () => opts.value.locations },
  { kind: "mode", label: "rn.mode", list: () => opts.value.modes },
];
const CODE_RE = /^[A-Z0-9]{1,8}$/;

function openOptions() {
  newOpt.location = "";
  newOpt.mode = "";
  optDlg.value = true;
}
async function addOption(kind: string) {
  const code = (newOpt[kind] || "").trim().toUpperCase();
  if (!CODE_RE.test(code)) {
    ElMessage.error(t("rn.optionCode"));
    return;
  }
  busy.value = `add${kind}`;
  try {
    await api.rnOptionAdd(kind, code);
    newOpt[kind] = "";
    ElMessage.success(t("rn.optionAdded", { kind: t(kind === "mode" ? "rn.mode" : "rn.location"), code }));
    await loadOptions();
  } finally {
    busy.value = "";
  }
}
async function toggleOption(kind: string, code: string, enabled: boolean) {
  busy.value = `opt${kind}${code}`;
  try {
    await api.rnOptionState(kind, code, enabled);
    await loadOptions();
  } finally {
    busy.value = "";
  }
}

onMounted(reload);
usePageRefresh(reload);
</script>

<style scoped>
.rn-page { gap: 12px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }
.num { font-variant-numeric: tabular-nums; }
.grow { flex: 1; }
.small { font-size: 12px; }

/* 新增行：需求表里蓝色为手动选取（工厂位置、模式类型），其余自动 */
.entry { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 10px 16px; border-color: var(--el-color-primary-light-7); }
.fld { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--el-text-color-regular); white-space: nowrap; }
.fld.pick :deep(.el-select__wrapper) { background: var(--el-color-primary-light-9); }
.fixed-val { color: var(--el-text-color-primary); padding: 4px 10px; border-radius: 6px; background: var(--el-fill-color-light); font-weight: 600; }
.w-org { width: 200px; }
.w-opt { width: 96px; }
.preview {
  flex: 1; min-width: 220px; display: flex; align-items: baseline; gap: 10px; padding: 6px 12px; border-radius: 8px;
  background: var(--el-color-primary-light-9); white-space: nowrap; overflow: hidden;
}
.preview b { font-size: 18px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.gen-btn { min-width: 120px; }

/* 刚生成 */
.last { display: flex; align-items: center; gap: 12px; padding: 10px 16px; border-color: var(--el-color-success-light-5); background: var(--el-color-success-light-9); }
.last .ok { color: var(--el-color-success); font-size: 20px; }
.last .big { font-size: 22px; letter-spacing: 0.5px; }

/* 列表 */
.w-f-org { width: 160px !important; }
.w-f { width: 118px !important; }
.w-week { width: 100px; }
.w-kw { width: 170px !important; }
.chip { display: inline-block; padding: 1px 8px; border-radius: 6px; background: var(--el-fill-color); }
.chip.gone { text-decoration: line-through; color: var(--el-text-color-secondary); }
.void-tag { margin-left: 6px; }
.copy-btn { margin-left: 4px; }
:deep(.voided-row) { color: var(--el-text-color-placeholder); }
:deep(.nowrap .cell) { white-space: nowrap; }

/* 选项设置 */
.help { margin: 0 0 12px; }
.opt-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
.opt-col h4 { margin: 0 0 8px; font-size: 14px; }
.opt-row { display: flex; align-items: center; justify-content: space-between; padding: 4px 8px; border-bottom: 1px solid var(--app-line); }
.opt-row .off { color: var(--el-text-color-placeholder); text-decoration: line-through; }
.opt-add { display: flex; gap: 6px; margin-top: 10px; }
@media (max-width: 1199px) {
  .preview { flex-basis: 100%; order: 9; }
}
</style>
