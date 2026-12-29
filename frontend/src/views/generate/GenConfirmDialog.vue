<template>
  <el-dialog :model-value="modelValue" :title="t('generate.genTitle')" width="min(1380px, 96vw)" @update:model-value="(v: boolean) => emit('update:modelValue', v)">
    <template v-if="preview?.generatable">
      <!-- 重号（2026-12-15）：本批里与已有号（生成 / 导入）或本批前面的号相同的号，列出具体号段；可跳过这些号继续生成
           （后面的号补足数量），或取消回去改规则 / 前缀。重号占比超过 SN_DUP_WARN_PERCENT 时另提示建议更换前缀（不拦） -->
      <!-- 第二 SN 跟随第一 SN 时第二前缀下已有号的流水（dup.taken2_qty，2026-12-28）与重号一起列出、一起跳过 -->
      <el-alert v-if="dup.qty" type="error" :closable="false" show-icon class="usage"
        :title="t(dup.taken2_qty === dup.qty ? 'dupSn.titleTaken2' : 'dupSn.title', { n: num(dup.qty), percent: dup.percent })">
        <!-- 建议（2026-12-29 简洁提示）：全是第二前缀已有号时只给跟随的建议；混有重号时带上第二前缀已有号的枚数 -->
        <div v-if="!dup.taken2_qty">{{ t("dupSn.hint") }}</div>
        <div v-else-if="dup.taken2_qty === dup.qty">{{ t("dupSn.taken2Advice") }}</div>
        <div v-else>{{ t("dupSn.taken2Hint", { n: num(dup.taken2_qty) }) }}</div>
        <div v-if="dup.warn" class="dup-warn">{{ t("dupSn.warn", { percent: dup.percent, limit: dup.warn_percent }) }}</div>
        <div class="dup-list">
          <div v-for="(g, i) in dup.segments" :key="i" class="sn-mono">{{ segText(g, t) }}</div>
        </div>
        <div v-if="dup.truncated" class="muted">{{ t("dupSn.more", { n: num(dup.segment_total), m: num(dup.segments.length) }) }}</div>
        <el-button link type="primary" :loading="exporting" @click="exportDups">{{ t("dupSn.export") }}</el-button>
      </el-alert>
      <!-- 手动起止号：提示用了多少个空闲流水、溢出多少枚从最大号之后接着编 -->
      <el-alert v-if="preview.seq?.mode === 'RANGE'" :type="preview.overflow_qty ? 'warning' : 'info'" :closable="false" show-icon class="usage"
        :title="t('generate.seqUsage', { start: preview.seq.start, end: preview.seq.end, used: num(preview.range_qty), gap: num(preview.gap_qty || 0), over: num(preview.overflow_qty), next: overflowFrom })" />
      <!-- 双 SN 第二 SN 独立编号、指定起止号：同样提示用了多少个空闲流水、溢出多少枚从第二前缀最大号之后接着编 -->
      <el-alert v-if="preview.dual && preview.seq2?.mode === 'RANGE' && preview.sub" :type="preview.sub.overflow_qty ? 'warning' : 'info'" :closable="false" show-icon class="usage"
        :title="t('generate.seq2Usage', { start: preview.seq2.start, end: preview.seq2.end, used: num(preview.sub.range_qty || 0), gap: num(preview.sub.gap_qty || 0), over: num(preview.sub.overflow_qty || 0), next: overflowFrom2 })" />
      <!-- 附件项次相同（不分单据）：提示同一项次内按单据勾选先后、单据内按 ERP行号生成（不拦截） -->
      <el-alert v-if="dups.length" type="warning" :closable="false" show-icon class="usage" :title="t('generate.attachDupHint')">
        <!-- 单据多时提示很长：限高、框内滚动，不把表格和按钮挤下去 -->
        <div class="dup-list">
          <div v-for="g in dups" :key="g.attach">
            {{ t("generate.attachDupItem", { attach: g.attach, lines: g.lines.map((l: any) => t("generate.attachDupLine", { bill: l.bill_no, seq: l.seq })).join("、") }) }}
          </div>
        </div>
      </el-alert>
      <!-- 同前缀没选中的行里还有更小项次没生成：只提示（不拦），列出前几行，之后生成时号排在本次之后 -->
      <el-alert v-if="lower.total" type="info" :closable="false" show-icon class="usage"
        :title="t('generate.lowerPending', { n: num(lower.total) })">
        <div>{{ lower.items.map((b: any) => t("generate.lowerPendingLine", { pi: b.pi_no, bill: b.bill_no, seq: b.seq, attach: b.attach })).join("；") }}{{ lower.total > lower.items.length ? " …" : "" }}</div>
      </el-alert>
      <!-- 行按生成顺序（不分单据按附件项次）；列依次为附件项次、单据编号、物料编码、ERP行号、订单数量（物料行的订单数量）、前缀、进制、流水位数、流水号（起 ~ 止）、
           十进制流水号（起 ~ 止）、米数、产品单位、开始 / 结束 SN；
           米数、产品单位为写进 SN 的值，规则不带时为「—」 -->
      <!-- 物料行多时只渲染滚动到的附近的行（useTallRows） -->
      <div ref="box" :style="hold" @scroll.capture="sync">
      <el-table :data="rows" :row-key="(r: any) => `${r.bill_no}#${r.seq}`" size="small" :max-height="TABLE_H" class="gen-items">
        <el-table-column :label="t('common.attachNo')" prop="attach" min-width="80" show-overflow-tooltip />
        <el-table-column :label="t('common.billNo')" prop="bill_no" min-width="110" show-overflow-tooltip />
        <el-table-column :label="t('common.material')" prop="material_code" min-width="110" show-overflow-tooltip />
        <el-table-column :label="t('common.lineNo')" prop="seq" width="72" />
        <el-table-column :label="t('generate.srcCol')" min-width="96">
          <template #default="{ row }">
            <template v-if="row.seq_src">
              <div>{{ srcLabel(row.seq_src) }}</div>
              <div v-if="row.tail_qty && row.seq_src !== 'TAIL'" class="muted">{{ t("generate.srcTail", { n: num(row.tail_qty) }) }}</div>
              <div v-if="row.gap_qty" class="muted">{{ t("generate.srcGap", { n: num(row.gap_qty) }) }}</div>
            </template>
            <template v-else>—</template>
          </template>
        </el-table-column>
        <el-table-column :label="t('generate.orderQty')" width="76" align="right">
          <template #default="{ row }"><span class="num">{{ row.line_qty == null ? "—" : num(row.line_qty) }}</span></template>
        </el-table-column>
        <el-table-column :label="t('rules.prefix')" min-width="80" show-overflow-tooltip>
          <template #default="{ row }"><span class="sn-mono">{{ row.prefix ?? "—" }}</span></template>
        </el-table-column>
        <el-table-column :label="t('rules.base')" width="56" align="right">
          <template #default="{ row }">{{ row.base ?? "—" }}</template>
        </el-table-column>
        <el-table-column :label="t('rules.seqDigits')" width="76" align="right">
          <!-- 上限自动突破时号段按位数切开，每段带自己的位数 -->
          <template #default="{ row }">
            <div v-for="(g, i) in segsOf(row)" :key="i">{{ g.seq_len ?? row.seq_len ?? "—" }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('rules.seqNo')" min-width="150">
          <template #default="{ row }">
            <div v-for="(g, i) in segsOf(row)" :key="i" class="sn-mono">{{ seqRange(g) }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('generate.seqDec')" min-width="120">
          <template #default="{ row }">
            <div v-for="(g, i) in segsOf(row)" :key="i" class="sn-mono">{{ decRange(g) }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.length')" min-width="64" show-overflow-tooltip>
          <template #default="{ row }">{{ row.length ?? "—" }}</template>
        </el-table-column>
        <el-table-column :label="t('common.unit')" min-width="70" show-overflow-tooltip>
          <template #default="{ row }">{{ row.unit ?? "—" }}</template>
        </el-table-column>
        <el-table-column :label="t('generate.startSn')" min-width="170">
          <template #default="{ row }">
            <div v-for="(g, i) in segsOf(row)" :key="i" class="sn-mono">{{ g.start_sn }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('generate.endSn')" min-width="170">
          <template #default="{ row }">
            <div v-for="(g, i) in segsOf(row)" :key="i" class="sn-mono">{{ g.end_sn }}</div>
          </template>
        </el-table-column>
        <!-- 双 SN：第二 SN 的起止号（同一物料行内第 i 个对第 i 个）；表头注明第二 SN 的流水（跟随第一 SN / 独立编号） -->
        <el-table-column v-if="preview.dual" :label="t('generate.dual.sn2Range')" min-width="240">
          <template #header>
            <div>{{ t("generate.dual.sn2Range") }}</div>
            <div class="muted mode">{{ seq2Label }}</div>
          </template>
          <template #default="{ row }">
            <div v-for="(g, i) in row.sub?.seg_list || []" :key="i" class="sn-mono">{{ g.start_sn }} ~ {{ g.end_sn }}</div>
          </template>
        </el-table-column>
      </el-table>
      </div>
      <el-checkbox v-if="unlockLimit" v-model="unlocked" class="unlock">{{ t("generate.unlock", { limit: num(unlockLimit) }) }}</el-checkbox>
    </template>
    <template #footer>
      <el-button @click="emit('update:modelValue', false)">{{ t("common.cancel") }}</el-button>
      <el-button v-if="dup.qty" type="danger" :loading="loading" :disabled="!!unlockLimit && !unlocked" @click="emit('confirm', true)">
        {{ t("dupSn.skipBtn", { n: num(dup.qty) }) }}
      </el-button>
      <el-button v-else type="primary" :loading="loading" :disabled="!!unlockLimit && !unlocked" @click="emit('confirm', false)">
        {{ preview?.dual ? t("generate.dual.genBtn", { n: num(preview?.qty || 0), m: num((preview?.qty || 0) * 2) }) : t("generate.genBtn", { n: num(preview?.qty || 0) }) }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 确认生成：只列本次各物料行的物料编码、订单数量、前缀、进制、流水位数、流水号、十进制流水号、附件项次、米数、产品单位与开始 / 结束 SN；
 *  用空号段时一个物料行可有几段号，每段一行（流水号、十进制流水号、开始 / 结束 SN 对齐）；手动起止号时顶部提示用了多少个空闲流水、
 *  溢出多少枚从最大号之后接着编；
 *  附件项次相同（不分单据）时顶部提示同一项次内按单据勾选先后、单据内按行号（单据序号）从小到大生成；
 *  「号来源」列：指定起止号 / 接在最后（另注接在最后、用空号段的枚数）；
 *  超过单次默认上限（unlockLimit > 0）时须先勾选解除限制。确认后由父组件凭预演令牌生成。
 *  重号（2026-12-15）：预演带 dup（qty > 0）时顶部列出重号号段、可导出明细，确认按钮改为「跳过这些号继续生成」
 *  （confirm 带 true，后台 skip_dups），取消即回去改规则或前缀。 */
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { num } from "./format";
import { dupAttach } from "@/genScope.js";
import { segText } from "./dupRisk";
import { useTallRows } from "./useTallRows";
import { urls } from "@/api";
import { downloadWithToken } from "@/utils/download";
import { ElMessage } from "element-plus";

const props = defineProps<{ modelValue: boolean; preview: any; unlockLimit: number; loading: boolean }>();
const emit = defineEmits<{ "update:modelValue": [open: boolean]; confirm: [skipDups: boolean] }>();
const { t } = useI18n();
const unlocked = ref(false);
/** 物料行的号段：一段或几段（用空号段时）。 */
const segsOf = (row: any): any[] => row.seg_list || [row];
/** 表格限高；一行按几段号估高度（单段 33px，每多一段 23px），渲染后按实际高度算 */
const TABLE_H = 320;
const linesIn = (row: any) =>
  Math.max(segsOf(row).length, row.sub?.seg_list?.length || 0, 1 + (row.tail_qty && row.seq_src !== "TAIL" ? 1 : 0) + (row.gap_qty ? 1 : 0));
const { box, rows, hold, sync } = useTallRows<any>(
  () => (props.preview?.generatable && props.preview.items) || [],
  (row) => 33 + (linesIn(row) - 1) * 23,
  TABLE_H,
);
/** 一段号的流水号（规则进制、定长）：起 ~ 止，只有一枚时只写一个；旧预演没带时为「—」。 */
function seqRange(g: any): string {
  if (!g.start_seq_text) return "—";
  return g.start_seq_text === g.end_seq_text ? g.start_seq_text : `${g.start_seq_text} ~ ${g.end_seq_text}`;
}
/** 一段号的十进制流水号：起 ~ 止，只有一枚时只写一个。 */
function decRange(g: any): string {
  if (g.start_seq == null) return "—";
  return g.start_seq === g.end_seq ? String(g.start_seq) : `${g.start_seq} ~ ${g.end_seq}`;
}
/** 溢出部分从哪个十进制流水起编：后台给出；早先的预演按 max(原最大号, 止号) + 1。 */
const overflowFrom = computed(() => {
  const p = props.preview;
  if (p?.seq?.mode !== "RANGE") return 0;
  return p.tail_from ?? Math.max(Number(p.base_last_seq) || 0, Number(p.seq.end) || 0) + 1;
});
/** 第二 SN 指定起止号时溢出部分从哪个十进制流水起编（后台 sub.tail_from）。 */
const overflowFrom2 = computed(() => {
  const p = props.preview;
  if (p?.seq2?.mode !== "RANGE" || !p.sub) return 0;
  return p.sub.tail_from ?? Math.max(Number(p.sub.base_last_seq) || 0, Number(p.seq2.end) || 0) + 1;
});
/** 第二 SN 的流水（列头第二行）；旧预演没带 seq2 时按独立编号、从最大号之后。 */
const seq2Label = computed(() => {
  const v = props.preview?.seq2 || { mode: "MAX" };
  if (v.mode === "FOLLOW") return t("generate.seq2ModeFollow");
  if (v.mode !== "RANGE") return t("generate.seq2ModeMax");
  if (v.gaps?.length) return t("generate.seq2ModeRangeGaps", { start: v.start, end: v.end ?? v.start, n: v.gaps.length });
  return t("generate.seq2ModeRange", { start: v.start, end: v.end ?? v.start });
});
/** 号来源的名称 */
function srcLabel(src: string): string {
  const labels: Record<string, string> = {
    RANGE: t("generate.src.RANGE"),
    TAIL: t("generate.src.TAIL"),
  };
  return labels[src] ?? src;
}
/** 同一单据内附件项次相同的物料行（预演各行已按排号顺序排好）。 */
const dups = computed<any[]>(() => (props.preview?.generatable ? dupAttach(props.preview.items || [], (x: any) => x.attach) : []));
/** 同前缀没选中、更小项次未生成的物料行（后台 lower_pending；旧预演没带时为空） */
const lower = computed<{ total: number; items: any[] }>(() => props.preview?.lower_pending || { total: 0, items: [] });
/** 重号汇总（后台 dup；没有重号或旧预演没带时 qty 为 0） */
const dup = computed<any>(() => (props.preview?.generatable && props.preview?.dup) || { qty: 0, segments: [] });
const exporting = ref(false);
async function exportDups() {
  exporting.value = true;
  try {
    await downloadWithToken(urls.genDupExport(props.preview.token), "dup_sns.xlsx");
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : String(e));
  } finally {
    exporting.value = false;
  }
}
// 每次打开都要重新勾选
watch(() => props.modelValue, (open) => { if (open) unlocked.value = false; });
</script>

<style scoped>
.gen-items :deep(.el-table__body-wrapper .el-scrollbar__view) { padding-top: var(--rows-above, 0); padding-bottom: var(--rows-below, 0); }
.unlock { margin-top: 10px; }
.usage { margin-bottom: 10px; }
.unlock :deep(.el-checkbox__label) { color: var(--el-color-warning-dark-2); }
.sn-mono { word-break: break-all; }
.dup-warn { color: var(--el-color-danger); font-weight: 600; margin-top: 4px; }
.dup-list { max-height: 160px; overflow: auto; margin: 6px 0; }
.muted { color: var(--app-muted); }
.mode { font-weight: normal; font-size: 12px; }
</style>
