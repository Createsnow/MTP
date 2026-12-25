<template>
  <!-- 筛选一行（2026-12-25）：生产组织、PI、单据编号、完整 SN / 物料编码（一个框）、状态直接放，客户、米数、流水范围、
       同一 PI 各组织收在「更多筛选」里（有值时按钮高亮并显示条数）。没有「查询」按钮：下拉框选了就查，输入框回车、清空或
       离开时（值变了）查，「更多筛选」收起时（条件变了）查；不边输边查（PI、单据编号按部分字符查，字符太少时要扫整个号池）。 -->
  <div class="toolbar sn-filter">
    <FactorySelect v-if="store.multiScope" v-model="f.factory_code" scoped clearable class="fi fi-factory" />
    <el-input v-model="f.pi" placeholder="PI" clearable class="fi fi-pi" @change="load(1)" />
    <el-input v-model="f.bill_no" :placeholder="t('common.billNo')" clearable class="fi" @change="load(1)" />
    <el-input v-model="f.code" :placeholder="t('query.snOrMaterial')" clearable class="fi fi-code sn-mono" @change="load(1)" />
    <el-select v-model="f.status" clearable :placeholder="t('common.status')" class="fi fi-status">
      <el-option v-for="s in STATUS_CODES" :key="s" :value="s" :label="statusLabel(s)" />
      <el-option value="SUSPENDED" :label="t('query.suspended')" />
    </el-select>
    <el-popover v-model:visible="moreOpen" placement="bottom-start" :width="420" trigger="click">
      <template #reference>
        <el-button :type="moreCount ? 'primary' : 'default'" :plain="!!moreCount" class="no-shrink">
          <el-icon><Filter /></el-icon><span>{{ t("query.moreFilters") }}</span><span v-if="moreCount" class="cnt">{{ moreCount }}</span>
        </el-button>
      </template>
      <el-form label-position="left" label-width="auto" class="more-form" @submit.prevent>
        <el-form-item :label="t('common.customer')">
          <el-input v-model="f.customer_code" clearable @keyup.enter="applyMore" />
        </el-form-item>
        <el-form-item :label="t('common.length')">
          <el-input v-model="f.length" clearable @keyup.enter="applyMore" />
        </el-form-item>
        <el-form-item>
          <template #label><span>{{ t("query.seqRange") }}<HelpTip :content="t('query.seqRangeTip')" /></span></template>
          <div class="seq-range">
            <el-input v-model="f.seq_from" :placeholder="t('query.seqFrom')" clearable class="sn-mono" @keyup.enter="applyMore" />
            <span>–</span>
            <el-input v-model="f.seq_to" :placeholder="t('query.seqTo')" clearable class="sn-mono" @keyup.enter="applyMore" />
          </div>
        </el-form-item>
        <el-form-item v-if="store.isOperator" :label="t('query.piAll')">
          <el-switch v-model="f.pi_all" :disabled="!f.pi.trim()" />
        </el-form-item>
      </el-form>
      <div class="more-foot">
        <el-button size="small" @click="clearMore">{{ t("query.moreClear") }}</el-button>
        <el-button size="small" type="primary" @click="applyMore">{{ t("query.moreApply") }}</el-button>
      </div>
    </el-popover>
    <el-button class="no-shrink" @click="reset">{{ t("common.reset") }}</el-button>
    <span class="push" />
    <el-button :loading="exporting" class="no-shrink" @click="exportSn"><el-icon><Download /></el-icon><span>{{ t("common.downloadXlsx") }}</span></el-button>
  </div>
  <el-alert v-if="f.pi_all" type="info" :closable="false" show-icon :title="t('query.piAllTip')" class="mb" />
  <div v-if="range" class="range-sum mb">
    <span>{{ t("query.rangeFound", { n: range.found }) }}</span>
    <span v-for="(n, s) in range.by_status" :key="s"><StatusTag :status="String(s)" /> <b>{{ n }}</b></span>
    <span v-if="range.expected != null" class="range-sum__note">
      {{ range.missing ? t("query.rangeMissing", { expected: range.expected, n: range.missing }) : t("query.rangeFull") }}
    </span>
  </div>
  <div class="fill-body">
    <!-- 列宽按本页内容自适应（w），单元格单行完整显示、不截断；超出容器时横向滚动（PI 至完整 SN 固定在左侧）；点行弹出该枚 SN 的详情 -->
    <el-table v-loading="state.loading" height="100%" :data="items" size="small" class="sn-list" :empty-text="t('common.empty')"
      @row-click="openInfo">
      <el-table-column label="PI" :min-width="w.pi" fixed>
        <template #default="{ row }">
          <span>{{ row.pi_no }}</span>
          <el-tag v-if="row.pi_changed" size="small" type="warning" class="ml">{{ t("query.piChanged") }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.attachNo')" :min-width="w.attachNo" fixed><template #default="{ row }">{{ row.attach_no || "—" }}</template></el-table-column>
      <el-table-column :label="t('common.material')" :min-width="w.material" fixed><template #default="{ row }">{{ row.material_code || "—" }}</template></el-table-column>
      <el-table-column :label="t('common.lineNo')" :min-width="w.lineNo" fixed><template #default="{ row }">{{ row.bill_seq }}</template></el-table-column>
      <el-table-column :label="t('common.sn')" :min-width="w.sn" fixed>
        <template #default="{ row }"><span class="sn-mono">{{ row.sn }}</span></template>
      </el-table-column>
      <!-- 双 SN：第二 SN（本页有双 SN 的号时才显示这一列） -->
      <el-table-column v-if="hasSn2" :label="t('generate.dual.sn2')" :min-width="w.sn2">
        <template #default="{ row }"><span class="sn-mono">{{ row.sn2 || "—" }}</span></template>
      </el-table-column>
      <el-table-column :label="t('rules.seqDigits')" :min-width="w.seqLen" align="right"><template #default="{ row }">{{ row.seq_len ?? "—" }}</template></el-table-column>
      <el-table-column :label="t('common.seqBase')" :min-width="w.base" align="right"><template #default="{ row }">{{ row.base ?? "—" }}</template></el-table-column>
      <el-table-column :label="t('rules.seqNo')" :min-width="w.seqText"><template #default="{ row }"><span class="sn-mono">{{ row.seq_text }}</span></template></el-table-column>
      <el-table-column :label="t('generate.seqDec')" :min-width="w.seqDec" align="right"><template #default="{ row }"><span class="sn-mono">{{ row.seq_dec || "—" }}</span></template></el-table-column>
      <el-table-column :label="t('common.length')" :min-width="w.length"><template #default="{ row }">{{ row.length ?? "—" }}</template></el-table-column>
      <el-table-column :label="t('common.unit')" :min-width="w.unit"><template #default="{ row }">{{ row.unit || "—" }}</template></el-table-column>
      <el-table-column :label="t('common.status')" :min-width="w.status">
        <template #default="{ row }">
          <StatusTag :status="row.status" />
          <el-tag v-if="row.suspend" size="small" type="danger" class="ml">{{ suspendLabel(row.suspend) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.billNo')" :min-width="w.billNo"><template #default="{ row }">{{ row.bill_no }}</template></el-table-column>
      <el-table-column :label="t('query.seqOwner')" :min-width="w.seqOwner">
        <template #default="{ row }">
          <span>{{ row.seq_pi_no }}</span>
          <el-tag v-if="row.transferred_in" size="small" type="info" class="ml">{{ t("query.transferredIn") }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.factoryCode')" :min-width="w.factoryCode"><template #default="{ row }">{{ row.factory_code || "—" }}</template></el-table-column>
      <el-table-column :label="t('common.factory')" :min-width="w.factory">
        <template #default="{ row }">{{ nameOf(row.factory_code) }}</template>
      </el-table-column>
      <el-table-column :label="t('common.customer')" :min-width="w.customer"><template #default="{ row }">{{ row.customer_code || "—" }}</template></el-table-column>
      <el-table-column :label="t('query.generatedAt')" :min-width="w.createdAt"><template #default="{ row }">{{ fmt(row.created_at) }}</template></el-table-column>
    </el-table>
  </div>
  <div class="foot">
    <span v-if="state.capped" class="muted">{{ t("common.capped", { n: state.total }) }}</span>
    <span v-else />
    <el-pagination layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
      :current-page="state.page" :page-sizes="[20, 50, 100, 500]" @current-change="load" @size-change="onSize" />
  </div>

  <!-- 单枚 SN 详情：各列完整列出（长值自动换行），可复制完整 SN -->
  <el-dialog v-model="infoOpen" :title="t('query.snInfo')" width="min(640px, 96vw)" append-to-body>
    <div v-if="info" ref="infoBox">
      <el-descriptions :column="1" border size="small" class="sn-info">
        <el-descriptions-item label="PI">
          {{ info.pi_no }}
          <el-tag v-if="info.pi_changed" size="small" type="warning" class="ml">{{ t("query.piChanged") }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item :label="t('common.attachNo')">{{ info.attach_no || "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.material')">{{ info.material_code || "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.lineNo')">{{ info.bill_seq }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.sn')">
          <div class="sn-line">
            <span class="sn-mono">{{ info.sn }}</span>
            <el-button size="small" link type="primary" @click="copySn">{{ t("common.copy") }}</el-button>
          </div>
        </el-descriptions-item>
        <el-descriptions-item :label="t('rules.seqDigits')">{{ info.seq_len ?? "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.seqBase')">{{ info.base ?? "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('rules.seqNo')"><span class="sn-mono">{{ info.seq_text }}</span></el-descriptions-item>
        <el-descriptions-item :label="t('generate.seqDec')"><span class="sn-mono">{{ info.seq_dec || "—" }}</span></el-descriptions-item>
        <el-descriptions-item :label="t('common.length')">{{ info.length ?? "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.unit')">{{ info.unit || "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.status')">
          <StatusTag :status="info.status" />
          <el-tag v-if="info.suspend" size="small" type="danger" class="ml">{{ suspendLabel(info.suspend) }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item :label="t('common.billNo')">{{ info.bill_no }}</el-descriptions-item>
        <el-descriptions-item :label="t('query.seqOwner')">
          {{ info.seq_pi_no }}
          <el-tag v-if="info.transferred_in" size="small" type="info" class="ml">{{ t("query.transferredIn") }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item :label="t('common.factoryCode')">{{ info.factory_code || "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.factory')">{{ nameOf(info.factory_code) }}</el-descriptions-item>
        <el-descriptions-item :label="t('common.customer')">{{ info.customer_code || "—" }}</el-descriptions-item>
        <el-descriptions-item :label="t('query.generatedAt')">{{ fmt(info.created_at) }}</el-descriptions-item>
      </el-descriptions>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
/**
 * SN 明细（F-18）：按组织 / PI / 单据 / 完整 SN 或物料编码 / 状态，及「更多筛选」里的客户 / 米数 / 流水范围筛选，导出。
 * 列依次为 PI、附件项次、物料编码、ERP行号、完整 SN、流水位数、进制位数、流水号、十进制流水号、米数、产品单位、状态、单据编号、
 * 流水归属 PI、生产组织编号、生产组织、客户编码、生成时间（PI 至完整 SN 固定在左侧）。
 * 行按 PI、附件项次从小到大（附件项次按数字比，空的排最后；后台在分页前排好）。
 * 各列宽度按本页内容自适应，PI、完整 SN、生产组织等值单行完整显示；点行弹出该枚 SN 的详情（可复制完整 SN）。
 * 只列号本身的信息，不列交付方式、交付批次、推送类型等交付业务信息（交付批次在「交付批次」页签看）。
 */
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, urls } from "@/api";
import { useAuthStore } from "@/stores/auth";
import { usePaged } from "@/composables/usePaged";
import { useFactories } from "@/composables/useFactories";
import { useTime } from "@/composables/useTime";
import { STATUS_CODES, statusLabel, suspendLabel } from "@/constants";
import { downloadWithToken } from "@/utils/download";
import { copyText } from "@/utils/clipboard";
import { colWidth, tagWidth, textWidth } from "@/colWidth.js";
import FactorySelect from "@/components/FactorySelect.vue";
import StatusTag from "@/components/StatusTag.vue";
import HelpTip from "@/components/HelpTip.vue";
import { trimmed } from "./filters";

const props = defineProps<{ init: { factory_code: string; pi: string; bill_no: string } }>();

const { t } = useI18n();
const store = useAuthStore();
const { nameOf } = useFactories();
const { fmt } = useTime();

/** code：完整 SN 或物料编码（一个框，后端按号池里有没有这个 SN 决定按哪项查，见 query.with_code） */
const blank = () => ({
  factory_code: "", pi: "", customer_code: "", bill_no: "", code: "", length: "",
  status: "", seq_from: "", seq_to: "", pi_all: false,
});
const f = reactive({ ...blank(), ...props.init });
const exporting = ref(false);
const params = () => ({ ...trimmed(f), pi_all: f.pi_all || undefined });

type RangeSummary = { found: number; expected: number | null; missing: number | null; by_status: Record<string, number> };
const range = ref<RangeSummary | null>(null);
/** 自动查询时可能连着发几次：只用最后一次的结果，先发的晚回来时不覆盖（一直挂起，加载状态由最后一次收尾）。 */
let reqSeq = 0;
const { items, state, load, onSize } = usePaged<any>(async (q) => {
  const my = ++reqSeq;
  range.value = null;
  const r = await api.items({ ...params(), ...q });
  if (my !== reqSeq) return new Promise<never>(() => {});
  range.value = r.range ?? null;
  return r;
});

/** 行内标签与前面文字的间距（.ml）。 */
const TAG_GAP = 4;
const tagAfter = (text: string | false | null | undefined) => (text ? TAG_GAP + tagWidth(text) : 0);

/** 本页有没有双 SN 的号（有才显示「第二SN」列） */
const hasSn2 = computed(() => (items.value || []).some((r: any) => r.sn2));
/** 各列宽度：按本页各行内容量出（PI、完整 SN、生产组织不设上限，保证完整显示）。 */
const w = computed(() => {
  const rows = items.value;
  const col = (label: string, f: (r: any) => number, min = 0) => colWidth(label, rows.map(f), { min });
  const mono = (v: unknown) => textWidth(v as string, { mono: true });
  return {
    pi: col("PI", (r) => textWidth(r.pi_no) + tagAfter(r.pi_changed && t("query.piChanged")), 100),
    material: col(t("common.material"), (r) => textWidth(r.material_code || "—")),
    sn: col(t("common.sn"), (r) => mono(r.sn), 140),
    sn2: col(t("generate.dual.sn2"), (r) => mono(r.sn2 || "—"), 100),
    seqLen: col(t("rules.seqDigits"), (r) => textWidth(String(r.seq_len ?? "—"))),
    base: col(t("common.seqBase"), (r) => textWidth(String(r.base ?? "—"))),
    seqText: col(t("rules.seqNo"), (r) => mono(r.seq_text)),
    seqDec: col(t("generate.seqDec"), (r) => mono(r.seq_dec || "—")),
    attachNo: col(t("common.attachNo"), (r) => textWidth(r.attach_no || "—")),
    length: col(t("common.length"), (r) => textWidth(r.length ?? "—")),
    unit: col(t("common.unit"), (r) => textWidth(r.unit || "—")),
    status: col(t("common.status"), (r) => tagWidth(statusLabel(r.status)) + tagAfter(r.suspend && suspendLabel(r.suspend))),
    lineNo: col(t("common.lineNo"), (r) => textWidth(String(r.bill_seq))),
    billNo: col(t("common.billNo"), (r) => textWidth(r.bill_no)),
    seqOwner: col(t("query.seqOwner"), (r) => textWidth(r.seq_pi_no) + tagAfter(r.transferred_in && t("query.transferredIn"))),
    factoryCode: col(t("common.factoryCode"), (r) => textWidth(r.factory_code || "—")),
    factory: col(t("common.factory"), (r) => textWidth(nameOf(r.factory_code))),
    customer: col(t("common.customer"), (r) => textWidth(r.customer_code || "—")),
    createdAt: col(t("query.generatedAt"), (r) => textWidth(fmt(r.created_at))),
  };
});

const info = ref<any>(null);
const infoOpen = ref(false);
const infoBox = ref<HTMLElement | null>(null);

function openInfo(row: any) {
  // 选中文字（如拖选复制 SN）时不弹窗
  if (window.getSelection()?.toString()) return;
  info.value = row;
  infoOpen.value = true;
}

async function copySn() {
  if (!info.value) return;
  // 弹窗内调用须把临时文本框放进弹窗（见 copyText 说明）
  if (await copyText(info.value.sn, infoBox.value ?? undefined)) ElMessage.success(t("common.copied"));
  else ElMessage.error(t("common.copyFailed"));
}

/** 「更多筛选」：有值的条数（按钮上显示）；打开时记下条件，收起时（点「确定」、点别处）条件变了就查。 */
const MORE_KEYS = ["customer_code", "length", "seq_from", "seq_to"] as const;
const moreOpen = ref(false);
const moreCount = computed(() => MORE_KEYS.filter((k) => f[k].trim()).length + (f.pi_all ? 1 : 0));
const moreSnap = () => JSON.stringify([...MORE_KEYS.map((k) => f[k].trim()), f.pi_all]);
let moreBefore = "";
watch(moreOpen, (open) => {
  if (open) moreBefore = moreSnap();
  else if (moreSnap() !== moreBefore) load(1);
});
function clearMore() {
  for (const k of MORE_KEYS) f[k] = "";
  f.pi_all = false;
}
function applyMore() {
  moreOpen.value = false;
}

/** 生产组织、状态：选了（或清空）就查；重置时一起清空，只查一次。 */
let resetting = false;
watch([() => f.factory_code, () => f.status], () => {
  if (!resetting) load(1);
}, { flush: "sync" });

watch(() => f.pi, (v) => {
  if (!v.trim()) f.pi_all = false;
});

function reset() {
  resetting = true;
  Object.assign(f, blank());
  resetting = false;
  load(1);
}

/** 超过导出上限只导出前 N 行，先提示。 */
async function exportSn() {
  exporting.value = true;
  try {
    const p = params();
    const c = await api.snExportCheck(p);
    if (c.truncated) {
      try {
        await ElMessageBox.confirm(t("common.exportTruncated", { limit: c.limit }), t("common.export"), { type: "warning" });
      } catch {
        return;
      }
    }
    await downloadWithToken(urls.snExport(p), "sn_export.xlsx");
  } catch (e: any) {
    if (e?.message) ElMessage.error(e.message);
  } finally {
    exporting.value = false;
  }
}

onMounted(() => load(1));
defineExpose({ reload: () => load() });
</script>

<style scoped>
.mb { margin-bottom: 12px; }
.ml { margin-left: 4px; }
.push { margin-left: auto; }
/* 筛选一行：宽屏时各框按 flex-basis，屏幕窄时一起收窄到下限，不换行；1199px 以下（平板）照常换行 */
.sn-filter { flex-wrap: nowrap; }
.sn-filter .fi { flex: 1 1 200px; min-width: 100px; max-width: 200px; width: auto; }
.sn-filter .fi-pi { min-width: 130px; }
.sn-filter .fi-code { flex-basis: 260px; min-width: 180px; max-width: 280px; }
.sn-filter .fi-status { flex-basis: 160px; min-width: 90px; max-width: 160px; }
.sn-filter .no-shrink { flex: none; }
.sn-filter .el-button + .el-button { margin-left: 0; }
@media (max-width: 1199px) { .sn-filter { flex-wrap: wrap; } }
.cnt { margin-left: 6px; min-width: 16px; padding: 0 4px; border: 1px solid currentColor; border-radius: 8px; font-size: 12px; line-height: 14px; }
.more-form .el-form-item { margin-bottom: 12px; }
.seq-range { display: flex; align-items: center; gap: 6px; width: 100%; }
.seq-range .el-input { flex: 1; }
.more-foot { display: flex; justify-content: flex-end; gap: 8px; }
.more-foot .el-button + .el-button { margin-left: 0; }
.range-sum { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; padding: 8px 12px; border-radius: 4px; background: var(--el-fill-color-light); font-size: 13px; }
.range-sum b { font-variant-numeric: tabular-nums; }
.range-sum__note { color: var(--el-text-color-secondary); }
/* 列宽按内容算好（w），单元格单行完整显示 */
.sn-list :deep(.cell) { white-space: nowrap; text-overflow: clip; }
.sn-list :deep(.el-table__row) { cursor: pointer; }
.sn-info :deep(.el-descriptions__label) { width: 120px; white-space: nowrap; }
.sn-info :deep(.el-descriptions__content) { word-break: break-all; }
.sn-line { display: flex; align-items: flex-start; gap: 8px; }
.sn-line .sn-mono { flex: 1; }
.foot { display: flex; justify-content: space-between; align-items: center; margin-top: 12px; }
</style>
