<template>
  <!-- 各生产组织当前状况（只读，全局可看）：订单生成覆盖、交付进度、异常数。口径见后端 dashboard/services/board.py -->
  <div class="surface ost" :class="{ big }">
    <div class="surface__title">
      <span class="ost-title">{{ t("dashboard.ost.title") }}<HelpTip :content="t('dashboard.ost.help')" /></span>
      <span class="muted">{{ t("dashboard.ost.now") }}</span>
    </div>

    <div class="ost-sum">
      <div class="ost-card">
        <div class="l">{{ t("dashboard.ost.coverage") }}</div>
        <div class="v num">{{ tot.coverage.rate ?? 0 }}%</div>
        <el-progress :percentage="tot.coverage.rate || 0" :show-text="false" :stroke-width="6" :color="covColor(tot.coverage.rate)" />
        <div class="s muted">{{ t("dashboard.ost.covLine", { done: num(tot.coverage.done), need: num(tot.coverage.need), left: num(tot.coverage.left) }) }}</div>
        <div class="s muted">{{ t("dashboard.ost.billLine", { done: num(tot.coverage.bills_done), part: num(tot.coverage.bills_part), none: num(tot.coverage.bills_none) }) }}</div>
      </div>
      <div class="ost-card">
        <div class="l">{{ t("dashboard.ost.funnel") }}</div>
        <div class="fun">
          <div v-for="s in funnelSteps(tot.funnel)" :key="s.key" class="fun-step">
            <div class="fun-v num">{{ num(s.v) }}</div>
            <div class="fun-l">{{ s.label }}<span v-if="s.rate !== undefined" class="muted"> · {{ s.rate }}%</span></div>
          </div>
        </div>
        <div class="s muted">{{ t("dashboard.ost.funLine", { pending: num(tot.funnel.pending), toPush: num(tot.funnel.to_push) }) }}</div>
      </div>
      <div class="ost-card">
        <div class="l">{{ t("dashboard.ost.alerts") }}</div>
        <div class="v num" :class="{ bad: tot.alerts.total > 0, ok: !tot.alerts.total }">
          {{ tot.alerts.total ? num(tot.alerts.total) : t("dashboard.ost.allOk") }}
        </div>
        <div class="alr">
          <span v-for="a in alertItems(tot.alerts)" :key="a.key" class="alr-i" :class="{ on: a.v > 0 }">{{ a.label }} {{ num(a.v) }}</span>
        </div>
      </div>
    </div>

    <el-table :data="data?.orgs || []" size="small" :empty-text="t('common.empty')" v-loading="loading">
      <el-table-column :label="t('common.factory')" min-width="130" show-overflow-tooltip>
        <template #default="{ row }"><span class="strong" :title="row.factory_code">{{ row.factory_name }}</span></template>
      </el-table-column>
      <el-table-column :label="t('dashboard.ost.coverage')" min-width="200">
        <template #default="{ row }">
          <div class="cov">
            <el-progress :percentage="row.coverage.rate || 0" :stroke-width="8" :color="covColor(row.coverage.rate)" :format="(p: number) => `${p}%`" />
          </div>
          <div class="muted s">{{ t("dashboard.ost.covShort", { left: num(row.coverage.left), none: row.coverage.bills_none, part: row.coverage.bills_part }) }}</div>
        </template>
      </el-table-column>
      <el-table-column :label="t('dashboard.ost.funnel')" min-width="330">
        <template #default="{ row }">
          <div class="fun sm">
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

defineProps<{ big?: boolean }>();
const { t } = useI18n();
const data = ref<any>(null);
const loading = ref(false);

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
const EMPTY = {
  coverage: { rate: 0, done: 0, need: 0, left: 0, bills_done: 0, bills_part: 0, bills_none: 0 },
  funnel: { qty: 0, allocated: 0, delivered: 0, pending: 0, to_push: 0, alloc_rate: 0, deliver_rate: 0 },
  alerts: { total: 0 },
};
const tot = computed<any>(() => data.value?.total || EMPTY);
/** 覆盖率：≥ 95% 绿，≥ 80% 橙，其余红 */
const covColor = (r: number | null | undefined) => ((r ?? 0) >= 95 ? "#16a34a" : (r ?? 0) >= 80 ? "#d97706" : "#dc2626");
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
.ost-sum { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; margin-bottom: 12px; }
.ost-card { padding: 10px 14px; border-radius: 8px; background: #f8fafc; border: 1px solid var(--app-line); }
.ost-card .l { font-size: 12px; color: var(--app-muted); margin-bottom: 2px; }
.ost-card .v { font-size: 22px; font-weight: 700; color: var(--el-color-primary); margin-bottom: 4px; }
.ost-card .v.bad { color: var(--el-color-danger); }
.ost-card .v.ok { color: #16a34a; font-size: 18px; }
.s { font-size: 12px; line-height: 1.7; }
.fun { display: flex; gap: 18px; margin: 2px 0 4px; }
.fun-v { font-size: 20px; font-weight: 700; color: var(--el-color-primary); }
.fun-l { font-size: 12px; color: var(--app-muted); }
.fun.sm { gap: 6px; flex-wrap: wrap; align-items: baseline; font-size: 12px; margin: 0; white-space: nowrap; }
.fun.sm .arrow { color: #94a3b8; }
.alr { display: inline-flex; flex-wrap: wrap; gap: 4px; }
.alr-i { font-size: 12px; padding: 0 6px; line-height: 20px; border-radius: 4px; color: #64748b; background: #f1f5f9; white-space: nowrap; }
.alr-i.on { color: #b91c1c; background: #fee2e2; font-weight: 600; }
.ok-tag { font-size: 12px; color: #15803d; background: #dcfce7; padding: 0 6px; line-height: 20px; border-radius: 4px; }
.strong { font-weight: 600; }
.big .ost-card .v { font-size: 28px; }
.big .fun-v { font-size: 26px; }
</style>
