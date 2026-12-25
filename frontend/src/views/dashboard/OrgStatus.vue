<template>
  <!-- 各生产组织当前状况（只读，全局可看）：交付进度、异常数。口径见后端 dashboard/services/board.py。
       2026-12-10：按单据维度的订单生成覆盖已移除；顶部两张合计卡片（异常、待分配 / 待推送与首页上方卡片重复）去掉，合计改为表格首行 -->
  <div class="surface ost" :class="{ big, dark }">
    <div class="surface__title">
      <span class="ost-title">{{ t("dashboard.ost.title") }}<HelpTip :content="t('dashboard.ost.help')" /></span>
      <span class="muted">{{ t("dashboard.ost.now") }}</span>
    </div>

    <el-table :data="rows" size="small" :empty-text="t('common.empty')" :row-class-name="rowClass" v-loading="loading">
      <el-table-column :label="t('common.factory')" min-width="130" show-overflow-tooltip>
        <template #default="{ row }"><span class="strong" :title="row.factory_code || undefined">{{ row.factory_name }}</span></template>
      </el-table-column>
      <el-table-column :label="t('dashboard.ost.funnel')" min-width="330">
        <template #default="{ row }">
          <div class="fun">
            <template v-for="(s, i) in funnelSteps(row.funnel)" :key="s.key">
              <span v-if="i" class="arrow">→</span>
              <span class="fun-step"><span class="muted">{{ s.label }}</span> <b class="num">{{ num(s.v) }}</b><span v-if="s.rate !== undefined" class="muted num">（{{ s.rate }}%）</span></span>
            </template>
          </div>
        </template>
      </el-table-column>
      <el-table-column :label="t('dashboard.ost.alerts')" min-width="220">
        <template #default="{ row }">
          <span v-if="!row.alerts.total" class="ok-tag">{{ t("dashboard.ost.allOk") }}</span>
          <span v-else class="alr">
            <template v-for="a in alertItems(row.alerts)" :key="a.key">
              <span v-if="a.v > 0" class="alr-i on">{{ a.label }} {{ num(a.v) }}</span>
            </template>
          </span>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "@/api";
import HelpTip from "@/components/HelpTip.vue";

defineProps<{ big?: boolean; dark?: boolean }>();
const { t } = useI18n();
const data = ref<any>(null);
const loading = ref(false);

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
/** 表格行：首行为合计（只有一个组织时不加，合计与该行相同），其后每个组织一行（后端已排好：异常多的在前） */
const TOTAL = "__total__";
const rows = computed<any[]>(() => {
  const orgs: any[] = data.value?.orgs || [];
  if (orgs.length < 2 || !data.value?.total) return orgs;
  return [{ factory_code: TOTAL, factory_name: t("dashboard.ost.total"), ...data.value.total }, ...orgs];
});
const rowClass = ({ row }: { row: any }) => (row.factory_code === TOTAL ? "total-row" : "");
function funnelSteps(f: any) {
  return [
    { key: "qty", label: t("dashboard.ost.fQty"), v: f.qty },
    { key: "allocated", label: t("dashboard.ost.fAlloc"), v: f.allocated, rate: f.alloc_rate },
    { key: "delivered", label: t("dashboard.ost.fDelivered"), v: f.delivered, rate: f.deliver_rate },
  ];
}
const ALERT_KEYS = ["push_interrupted", "pull_unconfirmed", "delivery_alerts", "order_alerts", "suspended"];
const alertItems = (a: any) => ALERT_KEYS.map((k) => ({ key: k, label: t(`dashboard.ost.a.${k}`), v: a[k] || 0 }));

async function load(silent = true) {
  if (!silent) loading.value = true;
  try {
    data.value = await api.dashboardOrgStatus();
  } finally {
    loading.value = false;
  }
}
defineExpose({ load });
load(false);
</script>

<style scoped>
.ost-title { display: inline-flex; align-items: center; gap: 6px; }
.fun { display: flex; gap: 6px; flex-wrap: wrap; align-items: baseline; font-size: 12px; white-space: nowrap; }
.fun .arrow { color: #94a3b8; }
.alr { display: inline-flex; flex-wrap: wrap; gap: 4px; }
.alr-i { font-size: 12px; padding: 0 6px; line-height: 20px; border-radius: 4px; color: #64748b; background: #f1f5f9; white-space: nowrap; }
.alr-i.on { color: #b91c1c; background: #fee2e2; font-weight: 600; }
.ok-tag { font-size: 12px; color: #15803d; background: #dcfce7; padding: 0 6px; line-height: 20px; border-radius: 4px; }
.strong { font-weight: 600; }
/* 合计行：浅底加粗，与各组织行区分 */
:deep(.total-row) td.el-table__cell { background: #f8fafc; font-weight: 600; }
.big .fun, .big .alr-i, .big .ok-tag { font-size: 14px; }
/* 深色（2026-12-25，首页背景选深色或大屏；底色、文字与表格配色由首页一层统一换，见 Dashboard.vue）：这里只改写死的浅色 */
.dark .fun .arrow { color: #64748b; }
.dark .alr-i { color: #cbd5e1; background: #1e293b; }
.dark .alr-i.on { color: #fecaca; background: rgba(220, 38, 38, 0.22); }
.dark .ok-tag { color: #86efac; background: rgba(22, 163, 74, 0.18); }
.dark :deep(.total-row) td.el-table__cell { background: #16223b; }
</style>
