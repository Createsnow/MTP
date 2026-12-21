<template>
  <div class="page page--fill rn-page">
    <PageHead :title="t('rn.title')" :desc="t('rn.desc')">
      <el-button @click="openOptions"><el-icon><Setting /></el-icon><span>{{ t("rn.options") }}</span></el-button>
      <el-button :loading="exporting" :disabled="!state.total" @click="exportXlsx"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
    </PageHead>

    <!-- 第一行：生成（选组织、工厂位置、模式类型、数量，其余自动），右侧预览将生成的名称 -->
    <div class="surface entry">
      <template v-if="opts.factories.length">
        <label class="fld">
          <span>{{ t("rn.org") }}</span>
          <el-select v-if="opts.factories.length > 1" v-model="form.factory_code" class="w-org" filterable>
            <el-option v-for="f in opts.factories" :key="f.code" :value="f.code" :label="f.name || f.code" />
          </el-select>
          <b v-else class="fixed-val">{{ curFactory?.name || curFactory?.code }}</b>
        </label>
        <!-- 工厂位置、产品文件类型、模式类型：下拉选，或直接输入（新值生成时自动加进下拉） -->
        <label v-for="p in PICKS" :key="p.field" class="fld pick">
          <el-tooltip :content="t('rn.pickTip')" placement="top"><span>{{ t(p.label) }}</span></el-tooltip>
          <el-select :model-value="form[p.field]" class="w-opt" :style="{ width: `${selWidth(form[p.field])}px` }" :placeholder="t(p.label)" filterable allow-create default-first-option
            :reserve-keyword="false" @update:model-value="(v: string) => setPick(p.field, v)">
            <el-option v-for="o in p.list()" :key="o.code" :value="o.code" :label="o.code" />
          </el-select>
        </label>
        <label class="fld pick">
          <el-tooltip :content="t('rn.qtyTip', { max: QTY_MAX })" placement="top"><span>{{ t("rn.qty") }}</span></el-tooltip>
          <el-input-number v-model="form.qty" :min="1" :max="QTY_MAX" :step="1" step-strictly controls-position="right" class="w-qty" />
        </label>
        <div v-if="curFactory" class="fld yw" :class="{ manual: manualYW }">
          <el-tooltip :content="t('rn.ywTip')" placement="top"><span>{{ t("rn.week") }}</span></el-tooltip>
          <el-input-number :model-value="pickWeek" :min="1" :max="weeksIn(pickYear)" :step="1" step-strictly controls-position="right"
            class="w-wk" @update:model-value="(v?: number) => setYW(pickYear, v)" />
          <span>{{ t("rn.year") }}</span>
          <el-input-number :model-value="pickYear % 100" :min="YEAR_MIN % 100" :max="YEAR_MAX % 100" :step="1" step-strictly
            controls-position="right" class="w-yr" @update:model-value="(v?: number) => setYW(v == null ? pickYear : 2000 + v, pickWeek)" />
          <el-tooltip v-if="manualYW" :content="t('rn.thisWeek')" placement="top">
            <el-button link type="warning" class="back-wk" :aria-label="t('rn.thisWeek')" @click="manualYW = false"><el-icon :size="16"><RefreshLeft /></el-icon></el-button>
          </el-tooltip>
        </div>
        <!-- 预览与「生成」按钮放一起：一行放不下时一起换到下一行 -->
        <div class="gen-group" :style="{ minWidth: `${previewWidth + 140}px` }">
          <div class="preview" :class="{ empty: !previewName }" :title="previewName">
          <template v-if="previewName">
            <el-tooltip :content="t('rn.nextTip')" placement="top"><span class="muted">{{ t("rn.next") }}</span></el-tooltip>
            <b class="mono">{{ previewName }}</b>
            <template v-if="qty > 1">
              <el-tooltip :content="previewLast" placement="top"><b class="mono">～ {{ nextSerial + qty - 1 }}</b></el-tooltip>
            </template>
          </template>
          <span v-else>{{ t("rn.pickAll") }}</span>
        </div>
        <el-button type="primary" class="gen-btn" :loading="busy === 'gen'" :disabled="!previewName" @click="generate">
          <el-icon><Plus /></el-icon><span>{{ qty > 1 ? t("rn.addMany", { n: qty }) : t("rn.add") }}</span>
        </el-button>
        </div>
      </template>
      <span v-else class="muted">{{ t("rn.noFactory") }}</span>
    </div>

    <!-- 刚生成的名称：一个时大字显示；多个时逐个列出，可单个复制或「复制全部」（每行一个） -->
    <div v-if="lastItems.length" class="surface last">
      <el-icon class="ok"><CircleCheckFilled /></el-icon>
      <span class="muted">{{ t("rn.last") }}<template v-if="lastItems.length > 1"> · {{ t("rn.count", { n: lastItems.length }) }}</template></span>
      <b v-if="lastItems.length === 1" class="mono big">{{ lastItems[0].report_name }}</b>
      <div v-else class="last-list">
        <span v-for="x in lastItems" :key="x.id" class="chip mono click" :title="t('rn.copy')" @click="copyName(x.report_name)">{{ x.report_name }}</span>
      </div>
      <el-button v-if="lastItems.length === 1" size="small" @click="copyName(lastItems[0].report_name)"><el-icon><DocumentCopy /></el-icon><span>{{ t("rn.copy") }}</span></el-button>
      <el-button v-else size="small" type="success" plain @click="copyAll"><el-icon><DocumentCopy /></el-icon><span>{{ t("rn.copyAll") }}</span></el-button>
      <span v-if="lastItems.length === 1" class="grow" />
      <el-button link @click="lastItems = []"><el-icon><Close /></el-icon></el-button>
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
          <el-option v-for="o in opts.file_types" :key="o.code" :value="o.code" :label="o.code + (o.enabled ? '' : t('rn.optionOffHint'))" />
        </el-select>
        <el-select v-model="f.mode_type" :placeholder="t('rn.modeAll')" clearable class="w-f" @change="load(1)">
          <el-option v-for="o in opts.modes" :key="o.code" :value="o.code" :label="o.code + (o.enabled ? '' : t('rn.optionOffHint'))" />
        </el-select>
        <el-select v-model="f.year" :placeholder="t('rn.yearAll')" clearable class="w-f" @change="load(1)">
          <el-option v-for="y in yearOptions" :key="y" :value="y" :label="yy(y)" />
        </el-select>
        <el-input-number v-model="f.week" :min="1" :max="53" :placeholder="t('rn.weekPh')" controls-position="right" class="w-week" @change="load(1)" />
        <el-input v-model="f.keyword" :placeholder="t('rn.keyword')" clearable prefix-icon="Search" class="w-kw" @keyup.enter="load(1)" @clear="load(1)" />
        <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
        <el-button @click="reset">{{ t("common.reset") }}</el-button>
        <span class="grow" />
        <el-button type="danger" plain :disabled="!selected.length" :loading="busy === 'del'" @click="removeRows(selected)">
          <el-icon><Delete /></el-icon><span>{{ t("rn.batchDelete", { n: selected.length }) }}</span>
        </el-button>
      </div>
      <div v-loading="loading" class="fill-body">
        <el-table ref="tableRef" :data="state.items" size="small" height="100%" border row-key="id"
          :empty-text="filtered ? t('rn.emptyFilter') : t('rn.empty')" @selection-change="(rows: RnItem[]) => (selected = rows)">
          <el-table-column type="selection" width="40" align="center" />
          <!-- 列顺序（2026-12-21 确认）：序号、工厂位置、产品文件类型、模式类型、周、年、周流水号、名称、创建人、创建时间、操作 -->
          <el-table-column :label="t('rn.seq')" width="56" align="center">
            <template #default="{ $index }"><span class="num muted">{{ (state.page - 1) * state.pageSize + $index + 1 }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.location')" min-width="90" align="center" prop="location" show-overflow-tooltip />
          <el-table-column :label="t('rn.fileType')" min-width="100" align="center" prop="file_type" show-overflow-tooltip />
          <el-table-column :label="t('rn.mode')" min-width="90" align="center" prop="mode_type" show-overflow-tooltip />
          <el-table-column :label="t('rn.week')" width="56" align="center" prop="week" />
          <el-table-column :label="t('rn.year')" width="56" align="center">
            <template #default="{ row }">{{ yy(row.year_full) }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.serial')" width="76" align="center">
            <template #default="{ row }"><span class="num">{{ row.serial_no }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.name')" min-width="240">
            <template #default="{ row }">
              <span class="chip mono">{{ row.report_name }}</span>
              <el-button link size="small" class="copy-btn" @click="copyName(row.report_name)"><el-icon><DocumentCopy /></el-icon></el-button>
            </template>
          </el-table-column>
          <el-table-column :label="t('rn.creator')" min-width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ who(row.created_name, row.created_by) }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.createdAt')" width="168" class-name="nowrap">
            <template #default="{ row }"><span class="num">{{ fmt(row.created_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('common.actions')" width="64" align="center" fixed="right">
            <template #default="{ row }">
              <el-button link type="danger" size="small" :disabled="!!busy" @click="removeRows([row])">{{ t("rn.delete") }}</el-button>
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
    <el-dialog v-model="optDlg" :title="t('rn.optionsTitle')" width="720px" append-to-body>
      <p class="muted help">{{ t("rn.optionsHelp") }}</p>
      <div class="opt-cols">
        <div v-for="k in KINDS" :key="k.kind" class="opt-col">
          <h4>{{ t(k.label) }}</h4>
          <div v-for="o in k.list()" :key="o.code" class="opt-row">
            <span class="mono" :class="{ off: !o.enabled }">{{ o.code }}</span>
            <el-switch :model-value="o.enabled" size="small" :loading="busy === `opt${k.kind}${o.code}`" @change="(v: string | number | boolean) => toggleOption(k.kind, o.code, !!v)" />
          </div>
          <div class="opt-add">
            <el-input v-model="newOpt[k.kind]" size="small" :placeholder="t('rn.optionPh', { x: k.sample })" maxlength="16" @keyup.enter="addOption(k.kind)" />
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
 * - 生成行：组织（只绑一个时自动带出）；工厂位置、产品文件类型（默认 ENT）、模式类型下拉选或直接输入
 *   （新值生成时自动加进下拉）；数量 1～50（一次连续排多个）；
 *   周、年按组织时区的当天自动取；周流水号由后端在行锁内自增（按工厂位置 + 周，每周从 1 起），页面只预览；
 *   生成后自动复制到剪贴板（多个时每行一个）；
 * - 每次「生成名称」带幂等键：网络重试、连点不会多排号（成功后才换新键）；
 * - 列表按组织、工厂位置、产品文件类型、模式类型、年、周筛选（需求表黄色列），可导出；
 *   可勾选批量删除（或单行删除）：删除后列表、查询、导出都不再显示，名称与流水号不回收；
 * - 下拉选项（工厂位置、产品文件类型、模式类型）所有账户都可在「选项设置」里维护（只增不删，可停用）。
 * 所有页面账户都可用，与号池、MES 接口无关。
 */
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type TableInstance } from "element-plus";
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
  file_types: [],
  file_type: "ENT",
  seq: [],
  years: [],
});
const loading = ref(false);
const exporting = ref(false);
const busy = ref("");

/** 选项值（可填任意字符，原样保留）：去首尾空格后 1～16 个字符，不能有换行、制表符等控制字符（与后端一致） */
const CODE_MAX = 16;
/** 按内容估算宽度（中文等宽字约 1 个字号，其余约 0.6 个字号），让长值、长名称不被截断；放不下时整行换行 */
const textWidth = (s: string, font: number) => [...s].reduce((w, c) => w + (c.charCodeAt(0) > 0x2e80 ? font : font * 0.6), 0);
const selWidth = (v: string) => Math.min(220, Math.max(84, Math.ceil(textWidth(v || "", 14) + 52)));
const okCode = (s: string) => [...s].length >= 1 && [...s].length <= CODE_MAX && !/\p{C}/u.test(s);
const yy = (y: number) => String(y % 100).padStart(2, "0");
const who = (name: string | null, no: string | null) => (name && name !== no ? `${name}（${no}）` : no || name || "—");

// ---------------------------------------------------------------- 生成

/** 一次最多生成几个（与后端 QTY_MAX 一致） */
const QTY_MAX = 50;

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
  file_type: saved.file_type || "",
  mode_type: saved.mode_type || "",
  qty: 1 as number | undefined,
  idem_key: newKey(),
});
const qty = computed(() => Math.min(QTY_MAX, Math.max(1, Math.floor(form.qty || 1))));
const enabledLocations = computed(() => opts.value.locations.filter((o) => o.enabled));
const enabledModes = computed(() => opts.value.modes.filter((o) => o.enabled));
const enabledFileTypes = computed(() => opts.value.file_types.filter((o) => o.enabled));
type PickField = "location" | "file_type" | "mode_type";
const PICKS: { field: PickField; label: string; list: () => RnOption[] }[] = [
  { field: "location", label: "rn.location", list: () => enabledLocations.value },
  { field: "file_type", label: "rn.fileType", list: () => enabledFileTypes.value },
  { field: "mode_type", label: "rn.mode", list: () => enabledModes.value },
];
/** 下拉选或直接输入：原样保留（去首尾空格）；不合格的不改并提示 */
function setPick(field: PickField, v: string) {
  const code = (v || "").trim();
  if (!okCode(code)) {
    ElMessage.error(t("rn.optionCode"));
    return;
  }
  form[field] = code;
}
const curFactory = computed(() => opts.value.factories.find((f) => f.code === form.factory_code));

// 年、周：默认组织时区的当周（ISO 周），可手动改（补录别的周）；改过的高亮，可「回到本周」；不记在本机
const YEAR_MIN = 2000;
const YEAR_MAX = 2099;
/** 这一年有几个 ISO 周：1 月 1 日是周四，或闰年且 1 月 1 日是周三，为 53 周 */
function weeksIn(year: number): number {
  const d = new Date(Date.UTC(year, 0, 1)).getUTCDay();
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  return d === 4 || (leap && d === 3) ? 53 : 52;
}
const manualYW = ref(false);
const manual = reactive({ year: 0, week: 0 });
const pickYear = computed(() => (manualYW.value ? manual.year : curFactory.value?.year || 0));
const pickWeek = computed(() => (manualYW.value ? manual.week : curFactory.value?.week || 0));
function setYW(year: number, week?: number) {
  const fac = curFactory.value;
  if (!fac) return;
  const y = Math.min(YEAR_MAX, Math.max(YEAR_MIN, year));
  const w = Math.min(weeksIn(y), Math.max(1, week || 1));
  manual.year = y;
  manual.week = w;
  // 改回当周就等于没改
  manualYW.value = !(y === fac.year && w === fac.week);
}
/** 手动改了年 / 周时，那一周这个位置已排到的流水号（向后端查，不占号） */
const otherSeq = ref<{ key: string; last_no: number } | null>(null);
const ywKey = computed(() => `${form.location}|${pickYear.value}|${pickWeek.value}`);
async function loadOtherSeq() {
  if (!manualYW.value || !form.location) return;
  const key = ywKey.value;
  const r = await api.rnSeq({ location: form.location, year: pickYear.value, week: pickWeek.value });
  if (key === ywKey.value) otherSeq.value = { key, last_no: r.last_no };
}
watch([ywKey, manualYW], loadOtherSeq);

/** 预览将生成的名称（不占号）：所选周这个位置已排到的流水号 + 1 起，共 qty 个 */
const previewPrefix = computed(() => {
  const fac = curFactory.value;
  if (!fac || !form.location || !form.mode_type) return "";
  if (!form.file_type) return "";
  return `${form.location}-${form.file_type}-${form.mode_type}-${pickWeek.value}-${yy(pickYear.value)}-`;
});
const nextSerial = computed(() => {
  if (manualYW.value) return (otherSeq.value?.key === ywKey.value ? otherSeq.value.last_no : 0) + 1;
  const fac = curFactory.value;
  const s = fac && opts.value.seq.find((x) => x.location === form.location && x.year === fac.year && x.week === fac.week);
  return (s?.last_no || 0) + 1;
});
const previewName = computed(() => (previewPrefix.value ? previewPrefix.value + nextSerial.value : ""));
const previewLast = computed(() => (previewPrefix.value ? previewPrefix.value + (nextSerial.value + qty.value - 1) : ""));
const previewWidth = computed(() => {
  const n = previewName.value;
  const tail = qty.value > 1 ? ` ～ ${nextSerial.value + qty.value - 1}` : "";
  return Math.max(200, Math.ceil(textWidth(n + tail, 16) + 90));
});
const lastItems = ref<RnItem[]>([]);

/** 选项载入后：组织不在授权内时取第一个；位置、文件类型、模式还没选或已停用时取第一个（直接输入的新值保留） */
function fixPick() {
  const pick = (cur: string, list: { code: string }[]) => (list.some((x) => x.code === cur) ? cur : list[0]?.code || "");
  const keep = (cur: string, all: RnOption[], enabled: RnOption[], dflt?: string) =>
    cur && !all.some((x) => x.code === cur && !x.enabled) ? cur : (dflt && enabled.some((x) => x.code === dflt) ? dflt : enabled[0]?.code || "");
  form.factory_code = pick(form.factory_code, opts.value.factories);
  form.location = keep(form.location, opts.value.locations, enabledLocations.value);
  form.file_type = keep(form.file_type, opts.value.file_types, enabledFileTypes.value, opts.value.file_type);
  form.mode_type = keep(form.mode_type, opts.value.modes, enabledModes.value);
}
watch(opts, fixPick);

async function generate() {
  if (!previewName.value || busy.value) return;
  busy.value = "gen";
  try {
    const r = await api.rnCreate({
      factory_code: form.factory_code,
      location: form.location,
      file_type: form.file_type,
      mode_type: form.mode_type,
      qty: qty.value,
      // 没改年 / 周时不传，由后端取组织时区的当周（页面开着跨了周也不会用旧的周）
      ...(manualYW.value ? { year: pickYear.value, week: pickWeek.value } : {}),
      idem_key: form.idem_key,
    });
    // 成功后才换新的幂等键：请求失败（含超时）时再点一次用的还是同一个键，后端返回原来那一批，不会多排号
    form.idem_key = newKey();
    const last = { factory_code: form.factory_code, location: form.location, file_type: form.file_type, mode_type: form.mode_type };
    localStorage.setItem(LAST_KEY, JSON.stringify(last));
    lastItems.value = r.items;
    const names = r.items.map((x) => x.report_name);
    const name = names.length > 1 ? `${names[0]} ～ ${names[names.length - 1]}` : names[0];
    const copied = await copyText(names.join("\n"));
    if (r.duplicate) ElMessage.info(t("rn.duplicate", { name }));
    else if (names.length > 1) ElMessage.success(t(copied ? "rn.generatedMany" : "rn.generatedManyNoCopy", { n: names.length }));
    else ElMessage.success(t(copied ? "rn.generated" : "rn.generatedNoCopy", { name }));
    await reload();
  } finally {
    busy.value = "";
  }
}

async function copyName(name: string) {
  if (await copyText(name)) ElMessage.success(t("rn.copied", { text: name }));
  else ElMessage.error(t("common.copyFailed"));
}
async function copyAll() {
  const names = lastItems.value.map((x) => x.report_name);
  if (await copyText(names.join("\n"))) ElMessage.success(t("rn.copiedAll", { n: names.length }));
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
const tableRef = ref<TableInstance>();
const selected = ref<RnItem[]>([]);
const params = () => ({
  factory_code: f.factory_code,
  location: f.location,
  file_type: f.file_type,
  mode_type: f.mode_type,
  year: f.year,
  week: f.week ?? undefined,
  keyword: f.keyword.trim(),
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
  await Promise.all([loadOptions(), load(), loadOtherSeq()]);
}

/** 删除（单行或勾选的多行）：打删除标记，列表、查询、导出不再显示；名称与流水号不回收 */
async function removeRows(rows: RnItem[]) {
  if (!rows.length || busy.value) return;
  const msg = rows.length === 1 ? t("rn.deleteConfirm", { name: rows[0].report_name }) : t("rn.deleteConfirmMany", { n: rows.length });
  try {
    await ElMessageBox.confirm(msg, t("rn.deleteTitle"), {
      type: "warning",
      confirmButtonText: t("rn.delete"),
      confirmButtonClass: "el-button--danger",
    });
  } catch {
    return;
  }
  busy.value = "del";
  try {
    const r = await api.rnDelete(rows.map((x) => x.id));
    ElMessage.success(r.skipped ? t("rn.deletedSkipped", { n: r.deleted, skipped: r.skipped }) : t("rn.deleted", { n: r.deleted }));
    const gone = new Set(rows.map((x) => x.id));
    lastItems.value = lastItems.value.filter((x) => !gone.has(x.id));
    tableRef.value?.clearSelection();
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
const newOpt = reactive<Record<string, string>>({ location: "", file: "", mode: "" });
const KINDS: { kind: string; label: string; sample: string; list: () => RnOption[] }[] = [
  { kind: "location", label: "rn.location", sample: "83", list: () => opts.value.locations },
  { kind: "file", label: "rn.fileType", sample: "RPT", list: () => opts.value.file_types },
  { kind: "mode", label: "rn.mode", sample: "QC", list: () => opts.value.modes },
];

function openOptions() {
  newOpt.location = "";
  newOpt.file = "";
  newOpt.mode = "";
  optDlg.value = true;
}
async function addOption(kind: string) {
  const code = (newOpt[kind] || "").trim();
  if (!okCode(code)) {
    ElMessage.error(t("rn.optionCode"));
    return;
  }
  busy.value = `add${kind}`;
  try {
    await api.rnOptionAdd(kind, code);
    newOpt[kind] = "";
    ElMessage.success(t("rn.optionAdded", { kind: t(KINDS.find((k) => k.kind === kind)?.label || "rn.location"), code }));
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
.entry { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 16px; border-color: var(--el-color-primary-light-7); }
.fld { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--el-text-color-regular); white-space: nowrap; }
.fld.pick :deep(.el-select__wrapper) { background: var(--el-color-primary-light-9); }
.fixed-val { color: var(--el-text-color-primary); padding: 4px 10px; border-radius: 6px; background: var(--el-fill-color-light); font-weight: 600; }
.w-org { width: 200px; }
.w-opt { width: 84px; }
.w-qty { width: 78px; }
.w-wk, .w-yr { width: 82px; }
.yw.manual :deep(.el-input__wrapper) { background: var(--el-color-warning-light-9); box-shadow: 0 0 0 1px var(--el-color-warning) inset; }
.back-wk { margin-left: -6px; }
.preview {
  flex: 1; display: flex; align-items: baseline; gap: 8px; padding: 6px 12px; border-radius: 8px;
  background: var(--el-color-primary-light-9); white-space: nowrap; overflow: hidden;
}
.preview b { font-size: 16px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.gen-group { flex: 1; display: flex; align-items: center; gap: 10px; }
.gen-btn { min-width: 120px; }

/* 刚生成 */
.last { display: flex; align-items: center; gap: 12px; padding: 10px 16px; border-color: var(--el-color-success-light-5); background: var(--el-color-success-light-9); }
.last .ok { color: var(--el-color-success); font-size: 20px; }
.last .big { font-size: 22px; letter-spacing: 0.5px; }
.last-list { flex: 1; display: flex; flex-wrap: wrap; gap: 6px; max-height: 96px; overflow: auto; }
.last-list .chip { background: #fff; border: 1px solid var(--el-color-success-light-5); }
.click { cursor: pointer; }

/* 列表 */
.w-f-org { width: 160px !important; }
.w-f { width: 118px !important; }
.w-week { width: 100px; }
.w-kw { width: 170px !important; }
.chip { display: inline-block; padding: 1px 8px; border-radius: 6px; background: var(--el-fill-color); }
.copy-btn { margin-left: 4px; }
:deep(.nowrap .cell) { white-space: nowrap; }

/* 选项设置 */
.help { margin: 0 0 12px; }
.opt-cols { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 20px; }
.opt-col h4 { margin: 0 0 8px; font-size: 14px; }
.opt-row { display: flex; align-items: center; justify-content: space-between; padding: 4px 8px; border-bottom: 1px solid var(--app-line); }
.opt-row .off { color: var(--el-text-color-placeholder); text-decoration: line-through; }
.opt-add { display: flex; gap: 6px; margin-top: 10px; }
@media (max-width: 1199px) {
  .gen-group { flex-basis: 100%; order: 9; }
}
</style>
