<template>
  <div class="page page--fill">
    <PageHead :title="t('snReport.title')" :desc="t('snReport.desc')">
      <el-button :loading="exporting" @click="exportFile"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
    </PageHead>
    <div class="surface fill">
      <div class="toolbar">
        <!-- 不加 scoped：报表所有生产组织都可查看 -->
        <FactorySelect v-model="f.factory_code" clearable @update:model-value="search" />
        <el-input v-model="f.pi" placeholder="PI" clearable class="w-mid" @keyup.enter="search" />
        <el-input v-model="f.bill_no" :placeholder="t('snReport.bill')" clearable class="w-mid" @keyup.enter="search" />
        <el-tooltip :content="t('snReport.dateTip', { tz })" placement="top">
          <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="t('common.dateFrom')" :end-placeholder="t('common.dateTo')" />
        </el-tooltip>
        <el-button type="primary" @click="search">{{ t("common.search") }}</el-button>
      </div>

      <div class="fill-body">
        <el-table v-loading="list.state.loading" :data="list.items.value" size="small" height="100%" :empty-text="t('common.empty')">
          <el-table-column :label="t('snReport.rank')" width="70" align="right">
            <template #default="{ row }"><span class="num" :class="{ top: row.rank <= 3 }">{{ row.rank }}</span></template>
          </el-table-column>
          <el-table-column :label="t('common.factory')" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row.factory_name }}<span v-if="row.factory_code && row.factory_name !== row.factory_code" class="muted">（{{ row.factory_code }}）</span></template>
          </el-table-column>
          <el-table-column prop="pi_no" label="PI" min-width="150" show-overflow-tooltip />
          <el-table-column prop="bill_no" :label="t('snReport.bill')" min-width="160" show-overflow-tooltip />
          <el-table-column :label="t('snReport.batches')" width="110" align="right">
            <template #default="{ row }"><span class="num strong">{{ row.batches }}</span></template>
          </el-table-column>
          <el-table-column :label="t('snReport.genQty')" width="120" align="right">
            <template #default="{ row }"><span class="num">{{ n(row.qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('snReport.firstAt')" width="170">
            <template #default="{ row }"><span class="num">{{ fmt(row.first_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('snReport.lastAt')" width="170">
            <template #default="{ row }"><span class="num">{{ fmt(row.last_at) }}</span></template>
          </el-table-column>
        </el-table>
      </div>

      <div class="foot">
        <span class="muted">{{ sumText }}</span>
        <el-pagination layout="total, sizes, prev, pager, next" :total="list.state.total" :page-size="list.state.pageSize"
          :current-page="list.state.page" :page-sizes="[20, 50, 100, 200]" @current-change="list.load" @size-change="list.onSize" />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
/** SN 报表（报表管理，只读）：执行订单批次数排行榜，一张生产订单一行，批次数多的在前、同数按 PI 最近生成时间；所有生产组织都可查看。 */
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
const f = reactive({ factory_code: "", pi: "", bill_no: "" });
const range = ref<[string, string] | null>(null);
const exporting = ref(false);
const sum = ref<{ bills: number; pis: number; batches: number; qty: number } | null>(null);

const n = (v: number | null | undefined) => (v ?? 0).toLocaleString();

const params = () => ({
  factory_code: f.factory_code, pi: f.pi.trim(), bill_no: f.bill_no.trim(),
  from: range.value?.[0], to: range.value?.[1],
});

const list = usePaged<any>(async (q) => {
  const r = await api.snReport({ ...params(), ...q });
  sum.value = r.sum;
  return r;
}, 50);

const sumText = computed(() => {
  const s = sum.value;
  return s ? t("snReport.sum", { bills: n(s.bills), pis: n(s.pis), batches: n(s.batches), qty: n(s.qty) }) : "";
});

function search() {
  return list.load(1);
}

/** 最多 20 万行，超过只导出前 20 万行，先提示。 */
async function exportFile() {
  exporting.value = true;
  try {
    const p = params();
    const c = await api.snReportExportCheck(p);
    if (c.truncated) {
      try {
        await ElMessageBox.confirm(t("common.exportTruncated", { limit: c.limit }), t("common.export"), { type: "warning" });
      } catch {
        return;
      }
    }
    await downloadWithToken(urls.snReportExport(p), "SN报表.xlsx");
  } catch (e: any) {
    if (e?.message) ElMessage.error(e.message);
  } finally {
    exporting.value = false;
  }
}

onMounted(search);
usePageRefresh(() => list.load());
</script>

<style scoped>
.toolbar .w-mid { width: 160px; }
.strong { font-weight: 600; }
.top { color: var(--el-color-danger); font-weight: 700; }
</style>
