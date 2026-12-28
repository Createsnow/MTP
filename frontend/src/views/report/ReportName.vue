<template>
  <div class="page page--fill rn-page">
    <PageHead :title="t('rn.title')" :desc="t('rn.desc')">
      <el-button @click="openOptions"><el-icon><Setting /></el-icon><span>{{ t("rn.options") }}</span></el-button>
      <el-button :disabled="!opts.factories.length" @click="importDlg?.open()"><el-icon><Upload /></el-icon><span>{{ t("rnImp.open") }}</span></el-button>
      <el-button :loading="exporting" :disabled="!state.total" @click="exportXlsx"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
    </PageHead>

    <!-- 生成：组织、数量；名称各段（可开关、可换顺序）；预览与「生成」 -->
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
          <el-tooltip :content="t('rn.qtyTip', { max: QTY_MAX })" placement="top"><span>{{ t("rn.qty") }}</span></el-tooltip>
          <el-input-number v-model="form.qty" :min="1" :max="QTY_MAX" :step="1" step-strictly controls-position="right" class="w-qty" />
        </label>
        <span class="grow" />
        <el-button v-if="isManual" link type="warning" @click="clearManual"><el-icon><RefreshLeft /></el-icon><span>{{ t("rn.today") }}</span></el-button>
        <el-button v-if="moved" link type="primary" @click="resetOrder"><el-icon><RefreshLeft /></el-icon><span>{{ t("rn.resetOrder") }}</span></el-button>
        <!-- 名称各段：从左到右就是名称里的顺序；勾选才写进名称，拖动手柄（或在手柄上按 ← →）换位置 -->
        <TransitionGroup tag="div" name="seg" class="segs">
          <div v-for="(x, i) in segs" :key="x.id" class="seg" :class="{ offed: !x.on, dragging: drag === x.id, manual: x.on && (isManualDate(x.id) || (x.id === SERIAL && !!serial)) }"
            :data-seg="x.id" @dragover.prevent="dragOver(x.id, $event)" @drop.prevent>
            <span class="grip" draggable="true" tabindex="0" role="button" :title="t('rn.moveTip')" :aria-label="t('rn.move', { x: segLabel(x) })"
              @dragstart="dragStart(x.id, $event)" @dragend="drag = ''" @keydown.left.prevent="move(i, -1)" @keydown.right.prevent="move(i, 1)"><i v-for="n in 6" :key="n" /></span>
            <el-tooltip v-if="x.id === SERIAL" :content="t('rn.serialTip')" placement="top"><span>{{ segLabel(x) }}</span></el-tooltip>
            <el-checkbox v-else v-model="x.on"><el-tooltip :content="segTip(x.id)" placement="top"><span>{{ segLabel(x) }}</span></el-tooltip></el-checkbox>
            <el-select v-if="pickOf(x.id)" :model-value="form[pickOf(x.id)!.field]" :style="{ width: `${selWidth(form[pickOf(x.id)!.field])}px` }" :placeholder="segLabel(x)"
              filterable allow-create default-first-option :disabled="!x.on" :reserve-keyword="false" @update:model-value="(v: string) => setPick(pickOf(x.id)!.field, v)">
              <el-option v-for="o in pickOf(x.id)!.list()" :key="o.code" :value="o.code" :label="o.code" />
            </el-select>
            <el-input-number v-else-if="isDate(x.id)" :model-value="x.id === 'year' ? dateVal.year % 100 : dateVal[x.id]" :min="x.id === 'year' ? 0 : 1" :max="dateMax[x.id]" :step="1" step-strictly
              controls-position="right" class="w-num" :disabled="!x.on" @update:model-value="(v?: number) => setDate(x.id as DateKey, v)" />
            <el-input v-else-if="x.id === SERIAL" :model-value="serial" :placeholder="t('rn.auto')" :aria-label="segLabel(x)" inputmode="numeric" clearable class="w-serial" @update:model-value="setSerial" />
            <template v-else>
              <el-input v-model="x.v" :disabled="!x.on" :placeholder="t('rn.extraPh')" :maxlength="EXTRA_LEN" :style="{ width: `${Math.max(104, selWidth(x.v || ''))}px` }" />
              <el-button link class="x-del" :title="t('rn.extraRemove')" :aria-label="t('rn.extraRemove')" @click="segs.splice(i, 1)"><el-icon><Close /></el-icon></el-button>
            </template>
          </div>
          <el-button v-if="extraCount < EXTRA_MAX" key="add" class="x-add" @click="addExtra"><el-icon><Plus /></el-icon><span>{{ t("rn.extra") }}</span></el-button>
        </TransitionGroup>
        <!-- 预览与「生成」按钮放一起：一行放不下时一起换到下一行 -->
        <div class="gen-group">
          <div class="preview" :class="{ empty: !previewName }" :title="previewName">
          <template v-if="previewName">
            <el-tooltip :content="t('rn.nextTip')" placement="top"><span class="muted">{{ t("rn.next") }}</span></el-tooltip>
            <b class="mono">{{ previewName }}</b>
            <template v-if="qty > 1">
              <b class="mono">～ {{ previewLast }}</b>
            </template>
          </template>
          <span v-else>{{ hint || previewError }}</span>
        </div>
        <el-button type="primary" class="gen-btn" :loading="busy === 'gen'" :disabled="!canGenerate" @click="generate">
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
          <!-- 列顺序（2026-12-23 确认）：序号、工厂位置、产品文件类型、模式类型、自定义、年、月、周、日、流水号、名称、创建人、创建时间、操作；名称里没有的段留空 -->
          <el-table-column :label="t('rn.seq')" width="56" align="center">
            <template #default="{ $index }"><span class="num muted">{{ (state.page - 1) * state.pageSize + $index + 1 }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.location')" min-width="90" align="center" prop="location" show-overflow-tooltip />
          <el-table-column :label="t('rn.fileType')" min-width="100" align="center" prop="file_type" show-overflow-tooltip />
          <el-table-column :label="t('rn.mode')" min-width="90" align="center" prop="mode_type" show-overflow-tooltip />
          <el-table-column :label="t('rn.extra')" min-width="90" align="center" prop="extra" show-overflow-tooltip />
          <el-table-column :label="t('rn.year')" width="64" align="center">
            <template #default="{ row }">{{ row.year_full ? yy(row.year_full) : "" }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.month')" width="64" align="center">
            <template #default="{ row }">{{ row.month || "" }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.week')" width="64" align="center">
            <template #default="{ row }">{{ row.week || "" }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.day')" width="64" align="center">
            <template #default="{ row }">{{ row.day || "" }}</template>
          </el-table-column>
          <el-table-column :label="t('rn.serial')" width="76" align="center">
            <template #default="{ row }"><span class="num">{{ row.serial_no }}</span></template>
          </el-table-column>
          <el-table-column :label="t('rn.name')" min-width="260">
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
          <el-table-column :label="t('common.actions')" width="104" align="center" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" size="small" :disabled="!!busy" @click="editDlg?.open(row)">{{ t("rn.edit") }}</el-button>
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

    <RnImportDialog ref="importDlg" :factories="opts.factories" :factory="form.factory_code" :new-key="newKey" @done="reload" @options="openOptions" />
    <RnEditDialog ref="editDlg" :opts="opts" @done="onEdited" />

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
 * - 名称默认 = 工厂位置-产品文件类型-模式类型-周-年-流水号（如 AD-ENT-SM-51-26-1）；
 * - 名称各段（2026-12-23）：工厂位置、产品文件类型、模式类型、年、月、周、日各段可去掉勾选（不写进名称），可加最多 5 段自定义，
 *   各段（含流水号）可拖动换位置；勾选、顺序、自定义内容记在本机；
 * - 工厂位置、产品文件类型（默认 ENT）、模式类型下拉选或直接输入（新值生成时自动加进下拉）；数量 1～50（一次连续排多个）；
 *   年月周日默认组织时区的当天，可手动改；流水号由后端在行锁内自增（按名称里有的位置、年、月、周、日计数），
 *   也可手动填没用过的号（生成后回到自动），
 *   页面的预览也由后端算（撞上已有名称时会顺延），不占号；
 *   生成后自动复制到剪贴板（多个时每行一个）；
 * - 每次「生成名称」带幂等键：网络重试、连点不会多排号（成功后才换新键）；
 * - 列表按组织、工厂位置、产品文件类型、模式类型、年、周筛选（需求表黄色列），可导出；
 *   可勾选批量删除（或单行删除）：删除后列表、查询、导出都不再显示，名称与流水号不回收；
 * - 修改（2026-12-28）：排错了点行里的「修改」直接改这一条，周流水号默认保留原来的，见 RnEditDialog.vue；
 * - 导入（2026-12-24）：见 RnImportDialog.vue；
 * - 下拉选项（工厂位置、产品文件类型、模式类型）所有账户都可在「选项设置」里维护（只增不删，可停用）。
 * 所有页面账户都可用，与号池、MES 接口无关。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type TableInstance } from "element-plus";
import { api, urls } from "@/api";
import type { RnBack, RnItem, RnOption, RnOptions, RnPart } from "@/types/api";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { copyText } from "@/utils/clipboard";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";
import RnImportDialog from "./RnImportDialog.vue";
import RnEditDialog from "./RnEditDialog.vue";

const { t } = useI18n();
const { fmt } = useTime();

const opts = ref<RnOptions>({
  factories: [],
  all_factories: [],
  locations: [],
  modes: [],
  file_types: [],
  file_type: "ENT",
  years: [],
});
const loading = ref(false);
const exporting = ref(false);
const importDlg = ref<InstanceType<typeof RnImportDialog>>();
const editDlg = ref<InstanceType<typeof RnEditDialog>>();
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
/** 上次选的位置、模式，以及名称各段的勾选、顺序、自定义内容记在本机（文员常用同一组合） */
const LAST_KEY = "rn.lastPick";
const saved = (() => {
  try {
    return JSON.parse(localStorage.getItem(LAST_KEY) || "{}") as Record<string, string> & { segs?: unknown };
  } catch {
    return {} as Record<string, string> & { segs?: unknown };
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

// ---------------------------------------------------------------- 名称各段：开关、顺序、自定义

/** id：location / file_type / mode_type / year / month / week / day / serial，自定义段为 x 开头 */
interface Seg {
  id: string;
  on: boolean;
  /** 自定义段的内容 */
  v?: string;
}
type DateKey = "year" | "month" | "week" | "day";
const DATE_KEYS: DateKey[] = ["year", "month", "week", "day"];
const isDate = (id: string): id is DateKey => (DATE_KEYS as string[]).includes(id);
const SERIAL = "serial";
/** 自定义段：最多几段、每段最多几个字符（与后端 EXTRA_MAX、EXTRA_LEN 一致） */
const EXTRA_MAX = 5;
const EXTRA_LEN = 32;
const SEG_LABEL: Record<string, string> = {
  location: "rn.location", file_type: "rn.fileType", mode_type: "rn.mode",
  year: "rn.year", month: "rn.month", week: "rn.week", day: "rn.day", serial: "rn.serial",
};
/** 默认顺序；月、日默认不勾选，名称为「位置-文件类型-模式-周-年-流水号」 */
const DEFAULT_ORDER = ["location", "file_type", "mode_type", "month", "day", "week", "year", SERIAL];
const isExtra = (id: string) => !DEFAULT_ORDER.includes(id);
let extraNo = 0;
/** 本机记住的各段：固定的段须各有一个，否则（没记过、内容不对）用默认 */
function initSegs(raw: unknown): Seg[] {
  const list = (Array.isArray(raw) ? raw : []).filter((x) => x && typeof x.id === "string");
  const fixed = list.filter((x) => !isExtra(x.id)).map((x) => x.id);
  if (fixed.length !== DEFAULT_ORDER.length || new Set(fixed).size !== fixed.length)
    return DEFAULT_ORDER.map((id) => ({ id, on: id !== "month" && id !== "day" }));
  let n = 0;
  return list
    .filter((x) => !isExtra(x.id) || n++ < EXTRA_MAX)
    .map((x) => (isExtra(x.id) ? { id: `x${++extraNo}`, on: !!x.on, v: String(x.v ?? "").slice(0, EXTRA_LEN) } : { id: x.id, on: x.id === SERIAL || !!x.on }));
}
const segs = ref<Seg[]>(initSegs(saved.segs));
const extraCount = computed(() => segs.value.filter((x) => isExtra(x.id)).length);
const segLabel = (x: Seg) => {
  if (SEG_LABEL[x.id]) return t(SEG_LABEL[x.id]);
  const n = segs.value.filter((y) => isExtra(y.id)).findIndex((y) => y.id === x.id) + 1;
  return extraCount.value > 1 ? t("rn.extraN", { n }) : t("rn.extra");
};
const pickOf = (id: string) => PICKS.find((p) => p.field === id);
const segTip = (id: string) => `${t("rn.segTip")}${pickOf(id) ? t("rn.pickTip") : isDate(id) ? t("rn.dateTip") : ""}`;
const isOn = (id: string) => segs.value.some((x) => x.id === id && x.on);
function addExtra() {
  // 放在流水号前面；流水号不在末尾时放最后
  const n = segs.value.length;
  segs.value.splice(segs.value[n - 1].id === SERIAL ? n - 1 : n, 0, { id: `x${++extraNo}`, on: true, v: "" });
}
const moved = computed(() => segs.value.filter((x) => !isExtra(x.id)).map((x) => x.id).join() !== DEFAULT_ORDER.join());
function resetOrder() {
  const fixed = DEFAULT_ORDER.map((id) => segs.value.find((x) => x.id === id)!);
  segs.value = [...fixed.slice(0, -1), ...segs.value.filter((x) => isExtra(x.id)), fixed[fixed.length - 1]];
}

// 拖动：经过哪一段就排到它的左 / 右边（按指针在它的哪半边）；换位有动画，间隔短于动画时不再换，免得来回跳
const drag = ref("");
let lastMove = 0;
function dragStart(id: string, e: DragEvent) {
  if (!e.dataTransfer) return;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", id);
  e.dataTransfer.setDragImage((e.currentTarget as HTMLElement).parentElement!, 10, 16);
  drag.value = id;
}
function dragOver(id: string, e: DragEvent) {
  if (!drag.value || id === drag.value || Date.now() - lastMove < 160) return;
  const from = segs.value.findIndex((x) => x.id === drag.value);
  const to = segs.value.findIndex((x) => x.id === id);
  const box = (e.currentTarget as HTMLElement).getBoundingClientRect();
  const at = to + (e.clientX > box.left + box.width / 2 ? 1 : 0) - (from < to ? 1 : 0);
  if (from < 0 || at === from) return;
  lastMove = Date.now();
  segs.value.splice(at, 0, ...segs.value.splice(from, 1));
}
function move(i: number, d: number) {
  const j = i + d;
  if (j < 0 || j >= segs.value.length) return;
  const id = segs.value[i].id;
  segs.value.splice(j, 0, ...segs.value.splice(i, 1));
  nextTick(() => document.querySelector<HTMLElement>(`[data-seg="${id}"] .grip`)?.focus());
}

// 年月周日：默认组织时区的当天，可各自手动改；改过的高亮，可「回到今天」；不记在本机
const YEAR_BASE = 2000;
/** 这一年有几个 ISO 周：1 月 1 日是周四，或闰年且 1 月 1 日是周三，为 53 周 */
function weeksIn(year: number): number {
  const d = new Date(Date.UTC(year, 0, 1)).getUTCDay();
  const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  return d === 4 || (leap && d === 3) ? 53 : 52;
}
const manual = reactive<Partial<Record<DateKey, number>>>({});
const isManualDate = (id: string) => isDate(id) && manual[id] != null;
const isManual = computed(() => DATE_KEYS.some((k) => manual[k] != null));
const clearManual = () => DATE_KEYS.forEach((k) => delete manual[k]);
const today = computed<Record<DateKey, number>>(() => {
  const fac = curFactory.value;
  // 名称里只有周、没有月日时，年取 ISO 周所属的年（跨年那几天与周对得上）；否则取日历年（与后端一致）
  const iso = isOn("week") && !isOn("month") && !isOn("day");
  return { year: (iso ? fac?.year : fac?.cal_year) || YEAR_BASE, month: fac?.month || 1, week: fac?.week || 1, day: fac?.day || 1 };
});
/** 上限：周按所选的年，日按所选的年、月；名称里没有年 / 月时取最多的 */
const dateMax = computed<Record<DateKey, number>>(() => {
  const y = manual.year ?? today.value.year;
  const mon = manual.month ?? today.value.month;
  // 名称里还有月、日时年是日历年：1 月的头几天可能还在上一年的第 53 周（与后端一致）
  const weeks = Math.max(weeksIn(y), (isOn("month") || isOn("day")) && (isOn("month") ? mon : today.value.month) === 1 ? weeksIn(y - 1) : 0);
  return {
    year: 99,
    month: 12,
    week: isOn("year") ? weeks : 53,
    day: isOn("month") ? new Date(Date.UTC(isOn("year") ? y : 2024, mon, 0)).getUTCDate() : 31,
  };
});
const dateVal = computed(
  () => Object.fromEntries(DATE_KEYS.map((k) => [k, k === "year" ? manual.year ?? today.value.year : Math.min(manual[k] ?? today.value[k], dateMax.value[k])])) as Record<DateKey, number>,
);
function setDate(k: DateKey, v?: number) {
  const n = v == null ? undefined : k === "year" ? YEAR_BASE + v : v;
  if (n == null || n === today.value[k]) delete manual[k];
  else manual[k] = n;
}

/** 手动填的流水号（多个时为第一个）；空为自动。生成后清空，不记在本机 */
const serial = ref("");
const setSerial = (v: string) => (serial.value = v.replace(/\D/g, "").replace(/^0+/, "").slice(0, 6));

/** 请求里的各段：没手动改的年月周日不传内容，由后端取当天（页面开着跨了天也不会用旧的） */
const parts = computed<RnPart[]>(() =>
  segs.value
    .filter((x) => x.on)
    .map(({ id, v }) => {
      const pick = pickOf(id);
      if (pick) return { k: id, v: form[pick.field] };
      if (isDate(id)) return dateVal.value[id] === today.value[id] ? { k: id } : { k: id, v: dateVal.value[id] };
      if (id === SERIAL) return serial.value ? { k: id, v: Number(serial.value) } : { k: id };
      return { k: "extra", v: (v || "").trim() };
    }),
);
/** 还不能生成的原因 */
const hint = computed(() => {
  for (const x of segs.value) {
    if (!x.on) continue;
    const pick = pickOf(x.id);
    if (pick && !form[pick.field]) return t("rn.needPick", { x: segLabel(x) });
    if (isExtra(x.id) && !(x.v || "").trim()) return t("rn.needExtra", { x: segLabel(x) });
  }
  return parts.value.length > 1 ? "" : t("rn.needPart");
});

/** 预览将生成的名称（后端算，不占号）；内容变了稍等再查，结果对不上当前内容的不显示 */
const previewKey = computed(() => (curFactory.value && !hint.value ? JSON.stringify([form.factory_code, qty.value, parts.value]) : ""));
const preview = ref({ key: "", first: "", last: "", error: "" });
let previewTimer: ReturnType<typeof setTimeout> | undefined;
async function loadPreview() {
  clearTimeout(previewTimer);
  const key = previewKey.value;
  if (!key) return;
  const done = (r: { first?: string; last?: string; error?: string }) => {
    if (key === previewKey.value) preview.value = { key, first: r.first || "", last: r.last || "", error: r.error || "" };
  };
  try {
    done(await api.rnPreview({ factory_code: form.factory_code, qty: qty.value, parts: JSON.stringify(parts.value) }));
  } catch (e) {
    done({ error: (e as Error).message });
  }
}
watch(previewKey, () => {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(loadPreview, 200);
});
onBeforeUnmount(() => clearTimeout(previewTimer));
const previewName = computed(() => (previewKey.value ? preview.value.first : ""));
const previewLast = computed(() => preview.value.last);
const previewError = computed(() => (previewKey.value ? preview.value.error : ""));
/** 预览是当前内容的、没有错误才能生成：点下去的就是看到的这种格式 */
const canGenerate = computed(() => !!previewName.value && preview.value.key === previewKey.value);

function remember() {
  const { factory_code, location, file_type, mode_type } = form;
  localStorage.setItem(LAST_KEY, JSON.stringify({ factory_code, location, file_type, mode_type, segs: segs.value }));
}
watch(segs, remember, { deep: true });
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
  if (!canGenerate.value || busy.value) return;
  busy.value = "gen";
  try {
    const r = await api.rnCreate({
      factory_code: form.factory_code,
      qty: qty.value,
      parts: parts.value,
      idem_key: form.idem_key,
    });
    // 成功后才换新的幂等键：请求失败（含超时）时再点一次用的还是同一个键，后端返回原来那一批，不会多排号
    form.idem_key = newKey();
    serial.value = "";
    remember();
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
  for (const x of opts.value.factories) s.add(x.year).add(x.cal_year);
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
  await Promise.all([loadOptions(), load()]);
  await loadPreview();
}

/** 删除成功提示的后半句：一组退回时说退回几个、下次从几排；几组时说共退回几个；都没退回（删的是中间的号）时说流水号不变 */
function backTail(back: RnBack[]): string {
  const n = back.reduce((s, b) => s + b.from - b.to, 0);
  if (back.length === 1) return t("rn.backOne", { n, next: back[0].to + 1 });
  if (back.length > 1) return t("rn.backMany", { g: back.length, n });
  return t("rn.backNone");
}

/** 删除（单行或勾选的多行）：从库里清除，列表、查询、导出不再显示；删多少退回多少（2026-12-28）：
 *  删的是一组最后的几个时流水号退回，删中间的不变 */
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
    const msg = r.skipped ? t("rn.deletedSkipped", { n: r.deleted, skipped: r.skipped }) : t("rn.deleted", { n: r.deleted });
    ElMessage.success(msg + backTail(r.back));
    const gone = new Set(rows.map((x) => x.id));
    lastItems.value = lastItems.value.filter((x) => !gone.has(x.id));
    tableRef.value?.clearSelection();
    await reload();
  } finally {
    busy.value = "";
  }
}

/** 修改后：「刚生成」里的这一条换成改好的；刷新列表、选项（可能新加了选项值）与预览（计数可能变了）。
 *  没有 item 时这一条已被别人改过或删了，只刷新 */
async function onEdited(item?: RnItem) {
  if (item) lastItems.value = lastItems.value.map((x) => (x.id === item.id ? item : x));
  await reload();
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

/* 生成：第一行组织、数量，第二行名称各段，第三行预览与按钮 */
.entry { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 16px; border-color: var(--el-color-primary-light-7); }
.fld { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--el-text-color-regular); white-space: nowrap; }
.fixed-val { color: var(--el-text-color-primary); padding: 4px 10px; border-radius: 6px; background: var(--el-fill-color-light); font-weight: 600; }
.w-org { width: 200px; }
.w-qty { width: 78px; }
.segs { position: relative; flex-basis: 100%; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.seg { display: flex; align-items: center; gap: 6px; padding: 4px 6px 4px 4px; border: 1px solid var(--el-border-color-light); border-radius: 8px; background: var(--el-color-primary-light-9); font-size: 13px; white-space: nowrap; }
.seg.offed { background: var(--el-fill-color-light); border-style: dashed; }
.seg.dragging { opacity: 0.45; border-color: var(--el-color-primary); }
.seg.manual { background: var(--el-color-warning-light-9); border-color: var(--el-color-warning); }
.seg-move { transition: transform 0.15s ease; }
.grip { display: grid; grid-template-columns: 3px 3px; gap: 3px; padding: 7px 5px; cursor: grab; border-radius: 5px; }
.grip:active { cursor: grabbing; }
.grip:hover, .grip:focus-visible { background: var(--el-color-primary-light-7); outline: none; }
.grip i { width: 3px; height: 3px; border-radius: 50%; background: var(--el-text-color-secondary); }
.seg :deep(.el-checkbox) { height: auto; margin-right: 0; font-weight: 400; color: var(--el-text-color-regular); }
.seg :deep(.el-checkbox__label) { padding-left: 6px; font-size: 13px; }
.seg.offed :deep(.el-checkbox__label) { color: var(--el-text-color-placeholder); }
.w-serial { width: 84px; }
.w-num { width: 78px; }
.x-del { margin-left: 0; padding: 2px; }
.x-add { border-style: dashed; margin-left: 0; }
.preview {
  flex: 1; min-width: 0; display: flex; align-items: baseline; gap: 8px; padding: 6px 12px; border-radius: 8px;
  background: var(--el-color-primary-light-9); white-space: nowrap; overflow: hidden;
}
.preview b { font-size: 16px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.gen-group { flex: 1 1 100%; display: flex; align-items: center; gap: 10px; }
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
</style>
