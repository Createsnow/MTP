<template>
  <div class="page page--fill">
    <PageHead :title="t('genReport.title')" :desc="t('genReport.desc')">
      <el-button :loading="exporting" @click="exportFile"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
    </PageHead>
    <div class="surface fill">
      <el-tabs v-model="tab" class="tabs" @tab-change="search">
        <el-tab-pane :label="t('genReport.tabRank')" name="rank" />
        <el-tab-pane :label="t('genReport.tabDetail')" name="detail" />
      </el-tabs>
      <div class="toolbar">
        <template v-if="tab === 'rank'">
          <el-radio-group v-model="dim" @change="search">
            <el-radio-button value="bill">{{ t("genReport.dimBill") }}</el-radio-button>
            <el-radio-button value="pi">{{ t("genReport.dimPi") }}</el-radio-button>
          </el-radio-group>
          <el-radio-group v-model="sort" @change="search">
            <el-radio-button value="batches">{{ t("genReport.sortBatches") }}</el-radio-button>
            <el-radio-button value="order">{{ t("genReport.sortOrder") }}</el-radio-button>
          </el-radio-group>
        </template>
        <!-- 不加 scoped：报表所有生产组织都可查看 -->
        <FactorySelect v-model="f.factory_code" clearable @update:model-value="search" />
        <el-input v-model="f.pi" placeholder="PI" clearable class="w-mid" @keyup.enter="search" />
        <el-input v-model="f.bill_no" :placeholder="t('genReport.bill')" clearable class="w-mid" @keyup.enter="search" />
        <el-input v-if="tab === 'detail'" v-model="f.material" :placeholder="t('genReport.material')" clearable class="w-mid" @keyup.enter="search" />
        <el-tooltip v-if="tab === 'rank'" :content="t('genReport.dateTip', { tz })" placement="top">
          <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="t('common.dateFrom')" :end-placeholder="t('common.dateTo')" />
        </el-tooltip>
        <el-button type="primary" @click="search">{{ t("common.search") }}</el-button>
      </div>

      <div class="fill-body">
        <el-table v-if="tab === 'rank'" v-loading="rank.state.loading" :data="rank.items.value" size="small" height="100%" :empty-text="t('common.empty')">
          <el-table-column :label="sort === 'batches' ? t('genReport.rank') : t('genReport.no')" width="70" align="right">
            <template #default="{ row }"><span class="num" :class="{ top: sort === 'batches' && row.rank <= 3 }">{{ row.rank }}</span></template>
          </el-table-column>
          <el-table-column :label="t('common.factory')" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ orgText(row.factory_codes, row.factory_names) }}</template>
          </el-table-column>
          <el-table-column prop="pi_no" label="PI" min-width="150" show-overflow-tooltip />
          <el-table-column v-if="dim === 'bill'" prop="bill_no" :label="t('genReport.bill')" min-width="150" show-overflow-tooltip />
          <el-table-column v-else :label="t('genReport.bills')" width="90" align="right">
            <template #default="{ row }"><span class="num">{{ row.bills }}</span></template>
          </el-table-column>
          <el-table-column :label="t('genReport.batches')" width="110" align="right">
            <template #default="{ row }"><span class="num strong">{{ row.batches }}</span></template>
          </el-table-column>
          <el-table-column :label="t('genReport.genQty')" width="120" align="right">
            <template #default="{ row }"><span class="num">{{ n(row.qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('genReport.firstAt')" width="170">
            <template #default="{ row }"><span class="num">{{ fmt(row.first_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('genReport.lastAt')" width="170">
            <template #default="{ row }"><span class="num">{{ fmt(row.last_at) }}</span></template>
          </el-table-column>
        </el-table>

        <el-table v-else v-loading="detail.state.loading" :data="detail.items.value" size="small" height="100%" :empty-text="t('common.empty')">
          <el-table-column :label="t('common.factory')" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row.factory_name }}<span v-if="row.factory_code && row.factory_name !== row.factory_code" class="muted">（{{ row.factory_code }}）</span></template>
          </el-table-column>
          <el-table-column prop="pi_no" label="PI" min-width="150" show-overflow-tooltip />
          <el-table-column :label="t('genReport.bill')" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row.bill_no }}<el-tag v-if="row.gone" size="small" type="info" class="gone">{{ t("genReport.gone") }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="seq" :label="t('genReport.seq')" width="90" align="right" />
          <el-table-column prop="material_code" :label="t('genReport.material')" min-width="150" show-overflow-tooltip />
          <el-table-column prop="attach_no" :label="t('genReport.attach')" width="90" />
          <el-table-column :label="t('genReport.snQty')" width="110" align="right">
            <template #default="{ row }"><span class="num strong">{{ n(row.sn_qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('genReport.ofGen')" width="100" align="right">
            <template #default="{ row }"><span class="num">{{ n(row.gen_qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('genReport.ofImp')" width="100" align="right">
            <template #default="{ row }"><span class="num" :class="{ muted: !row.imp_qty }">{{ n(row.imp_qty) }}</span></template>
          </el-table-column>
        </el-table>
      </div>

      <div class="foot">
        <span class="muted">{{ sumText }}</span>
        <el-pagination v-if="tab === 'rank'" layout="total, sizes, prev, pager, next" :total="rank.state.total" :page-size="rank.state.pageSize"
          :current-page="rank.state.page" :page-sizes="[20, 50, 100, 200]" @current-change="rank.load" @size-change="rank.onSize" />
        <el-pagination v-else layout="total, sizes, prev, pager, next" :total="detail.state.total" :page-size="detail.state.pageSize"
          :current-page="detail.state.page" :page-sizes="[20, 50, 100, 200]" @current-change="detail.load" @size-change="detail.onSize" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
/** SN 生成报表（报表管理，只读）：生成批次排行、PI 订单生成明细；所有生产组织都可查看，可按生产组织筛选。 */
import { computed, onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, urls } from "@/api";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";
import FactorySelect from "@/components/FactorySelect.vue";

const { t } = useI18n();
const { fmt, tz } = useTime();
const tab = ref<"rank" | "detail">("rank");
const dim = ref<"bill" | "pi">("bill");
const sort = ref<"batches" | "order">("batches");
const f = reactive({ factory_code: "", pi: "", bill_no: "", material: "" });
const range = ref<[string, string] | null>(null);
const exporting = ref(false);
const rankSum = ref<{ batches: number; qty: number } | null>(null);
const detailSum = ref<{ pis: number; lines: number; sn_qty: number; gen_qty: number; imp_qty: number } | null>(null);

const n = (v: number | null | undefined) => (v ?? 0).toLocaleString();
const orgText = (codes: string[], names: string[]) => codes.map((c, i) => (names[i] && names[i] !== c ? `${names[i]}（${c}）` : c)).join("、");

const rankParams = () => ({
  dim: dim.value, sort: sort.value, factory_code: f.factory_code, pi: f.pi.trim(), bill_no: f.bill_no.trim(),
  from: range.value?.[0], to: range.value?.[1],
});
const detailParams = () => ({ factory_code: f.factory_code, pi: f.pi.trim(), bill_no: f.bill_no.trim(), material: f.material.trim() });

const rank = usePaged<any>(async (q) => {
  const r = await api.genRank({ ...rankParams(), ...q });
  rankSum.value = r.sum;
  return r;
}, 50);
const detail = usePaged<any>(async (q) => {
  const r = await api.genDetail({ ...detailParams(), ...q });
  detailSum.value = r.sum;
  return r;
}, 50);

const sumText = computed(() => {
  if (tab.value === "rank") return rankSum.value ? t("genReport.sumRank", { batches: n(rankSum.value.batches), qty: n(rankSum.value.qty) }) : "";
  const s = detailSum.value;
  return s ? t("genReport.sumDetail", { pis: n(s.pis), lines: n(s.lines), qty: n(s.sn_qty), gen: n(s.gen_qty), imp: n(s.imp_qty) }) : "";
});

function search() {
  return tab.value === "rank" ? rank.load(1) : detail.load(1);
}

/** 最多 20 万行，超过只导出前 20 万行，先提示。 */
async function exportFile() {
  exporting.value = true;
  try {
    const isRank = tab.value === "rank";
    const p = isRank ? rankParams() : detailParams();
    const c = await (isRank ? api.genRankExportCheck(p) : api.genDetailExportCheck(p));
    if (c.truncated) {
      try {
        await ElMessageBox.confirm(t("common.exportTruncated", { limit: c.limit }), t("common.export"), { type: "warning" });
      } catch {
        return;
      }
    }
    if (isRank) await downloadWithToken(urls.genRankExport(p), "生成批次排行.xlsx");
    else await downloadWithToken(urls.genDetailExport(p), "PI订单生成明细.xlsx");
  } catch (e: any) {
    if (e?.message) ElMessage.error(e.message);
  } finally {
    exporting.value = false;
  }
}

onMounted(search);
usePageRefresh(() => (tab.value === "rank" ? rank.load() : detail.load()));
</script>

<style scoped>
.tabs { padding: 0 16px; }
.tabs :deep(.el-tabs__header) { margin: 0; }
.toolbar .w-mid { width: 160px; }
.strong { font-weight: 600; }
.top { color: var(--el-color-danger); font-weight: 700; }
.gone { margin-left: 6px; }
</style>
