<template>
  <!-- 首页「SN 生成排行榜」：给管理层看各生产组织、各 PI 的 SN 生成数（只读）。口径见后端 dashboard/services/rank.py -->
  <div class="surface rank">
    <div class="surface__title">
      <span class="rank-title">
        <el-icon class="trophy"><Trophy /></el-icon>{{ t("dashboard.rank.title") }}
        <HelpTip :content="t('dashboard.rank.help')" />
      </span>
      <el-radio-group v-model="period" size="small" @change="onPeriod">
        <el-radio-button v-for="p in PERIODS" :key="p" :value="p">{{ t(`dashboard.rank.period.${p}`) }}</el-radio-button>
      </el-radio-group>
    </div>

    <div class="rank-sum">
      <div v-for="s in sums" :key="s.key" class="rank-sum__item">
        <div class="v num">{{ num(s.value) }}</div>
        <div class="l">
          {{ s.label }}
          <span v-if="s.chg" class="chg" :class="s.chg.cls">{{ s.chg.text }}</span>
        </div>
      </div>
      <div class="rank-sum__since muted">
        <div v-if="data?.start">{{ t("dashboard.rank.since", { time: fmt(data.start, false), tz: tzLabel(data.tz_offset_min) }) }}</div>
        <div v-if="data?.prev_start">{{ t("dashboard.rank.compare", { prev: prevLabel, from: fmt(data.prev_start), to: fmt(data.prev_end) }) }}</div>
      </div>
    </div>

    <el-row :gutter="20" v-loading="loading">
      <el-col :md="12" :xs="24">
        <div class="rank-sub">
          <span>{{ t("dashboard.rank.byOrg") }}</span>
          <span class="muted">{{ t("dashboard.rank.orgHint") }}</span>
        </div>
        <el-empty v-if="!orgs.length" :image-size="60" :description="t('dashboard.rank.empty')" />
        <div v-for="o in orgs" :key="o.factory_code" class="org-row" :class="{ on: picked === o.factory_code, top: o.rank <= 3 }"
          role="button" tabindex="0" @click="pick(o.factory_code)" @keydown.enter="pick(o.factory_code)">
          <span class="medal" :class="`m${o.rank}`">{{ o.rank }}</span>
          <div class="org-main">
            <div class="org-line">
              <span class="org-name" :title="o.factory_code">{{ o.factory_name }}</span>
              <span class="org-right">
                <span v-if="chg(o.qty, o.prev_qty, o.change)" class="chg" :class="chg(o.qty, o.prev_qty, o.change)!.cls"
                  :title="t('dashboard.rank.prevQty', { prev: prevLabel, n: num(o.prev_qty) })">{{ chg(o.qty, o.prev_qty, o.change)!.text }}</span>
                <span class="org-qty num">{{ num(o.qty) }}</span>
              </span>
            </div>
            <div class="bar"><i :style="{ width: barWidth(o.qty) }" /></div>
            <div class="org-meta muted">
              {{ t("dashboard.rank.orgMeta", { share: o.share, pis: num(o.pis), piShare: o.pi_share, jobs: num(o.jobs) }) }}
              <template v-if="o.last_at"> · {{ t("dashboard.rank.lastAt", { time: fmt(o.last_at) }) }}</template>
            </div>
          </div>
        </div>
      </el-col>
      <el-col :md="12" :xs="24">
        <div class="rank-sub">
          <span>{{ t("dashboard.rank.byPi", { n: TOP }) }}<span class="muted"> · {{ pickedName || t("dashboard.rank.allOrgs") }}</span></span>
          <el-button v-if="picked" link type="primary" @click="pick(picked)">{{ t("dashboard.rank.showAll") }}</el-button>
        </div>
        <el-table :data="data?.pis || []" size="small" :empty-text="t('dashboard.rank.empty')">
          <el-table-column :label="t('dashboard.rank.no')" width="48" align="center">
            <template #default="{ row }"><span class="medal sm" :class="`m${row.rank}`">{{ row.rank }}</span></template>
          </el-table-column>
          <el-table-column label="PI" min-width="96" show-overflow-tooltip>
            <template #default="{ row }">
              <el-button v-if="canOpen(row)" link type="primary" @click="router.push({ path: '/generate', query: { pi: row.pi_no } })">{{ row.pi_no }}</el-button>
              <span v-else>{{ row.pi_no }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('common.factory')" min-width="90" show-overflow-tooltip>
            <template #default="{ row }">{{ row.orgs.map((x: any) => x.factory_name).join("、") }}</template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.qty')" align="right" width="80">
            <template #default="{ row }"><span class="num strong">{{ num(row.qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.share')" align="right" width="64">
            <template #default="{ row }"><span class="num">{{ row.share }}%</span></template>
          </el-table-column>
          <el-table-column v-if="picked" :label="t('dashboard.rank.orgShare')" align="right" width="76">
            <template #default="{ row }"><span class="num strong">{{ row.org_share }}%</span></template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.last')" width="100">
            <!-- 只显示 月-日 时:分，完整时间放在悬停提示里 -->
            <template #default="{ row }"><span :title="fmt(row.last_at)">{{ shortTime(row.last_at) }}</span></template>
          </el-table-column>
        </el-table>
        <div v-if="(data?.pi_total || 0) > TOP" class="muted more">{{ t("dashboard.rank.piMore", { n: num(data?.pi_total) }) }}</div>
      </el-col>
    </el-row>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { Trophy } from "@element-plus/icons-vue";
import { api } from "@/api";
import { useAuthStore } from "@/stores/auth";
import { useTime } from "@/composables/useTime";
import { tzLabel } from "@/utils/time";
import HelpTip from "@/components/HelpTip.vue";

const PERIODS = ["today", "week", "month", "year"] as const;
const TOP = 10;
/** 选过的时段记在本机，下次打开首页沿用；默认本月 */
const KEY = "sn.dashboard.rankPeriod";

const { t } = useI18n();
const router = useRouter();
const store = useAuthStore();
const { fmt } = useTime();

const saved = localStorage.getItem(KEY);
const period = ref<string>(PERIODS.includes(saved as any) ? (saved as string) : "month");
const picked = ref<string | null>(null);
const data = ref<any>(null);
const loading = ref(false);

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
/** 排行全局可看；PI 只在能操作且其组织都在授权范围内时可点进生成页（别的组织的 PI 进去没有权限） */
const canOpen = (row: any) =>
  store.canAct && (!store.bound || row.orgs.every((o: any) => store.scopeFactories.includes(o.factory_code)));
const orgs = computed<any[]>(() => data.value?.orgs || []);
const pickedName = computed(() => orgs.value.find((o) => o.factory_code === picked.value)?.factory_name || picked.value);
const maxQty = computed(() => Math.max(1, ...orgs.value.map((o) => o.qty)));
const shortTime = (v: string | null) => (v ? String(fmt(v)).slice(5, 16) : "—");
const barWidth = (q: number) => (q ? `${Math.max(2, (q * 100) / maxQty.value)}%` : "0");
/** 上期名称：昨日 / 上周 / 上月 / 去年（同期） */
const prevLabel = computed(() => t(`dashboard.rank.prev.${data.value?.period || period.value}`));
/** 环比标记：上期为 0 时本期有数显示「新增」，都为 0 不显示 */
function chg(cur: number, prev: number, change: number | null | undefined) {
  if (change === null || change === undefined) return cur > 0 && !prev ? { text: t("dashboard.rank.new"), cls: "up" } : null;
  if (change === 0) return { text: "0%", cls: "flat" };
  return { text: `${change > 0 ? "↑" : "↓"} ${Math.abs(change)}%`, cls: change > 0 ? "up" : "down" };
}
const sums = computed(() => {
  const s = data.value?.summary || {};
  return [
    { key: "qty", label: t("dashboard.rank.sumQty"), value: s.qty, chg: chg(s.qty, s.prev_qty, s.qty_change) },
    { key: "pis", label: t("dashboard.rank.sumPis"), value: s.pis, chg: chg(s.pis, s.prev_pis, s.pis_change) },
    { key: "jobs", label: t("dashboard.rank.sumJobs"), value: s.jobs },
    { key: "orgs", label: t("dashboard.rank.sumOrgs"), value: s.orgs },
  ];
});

async function load(silent = true) {
  if (!silent) loading.value = true;
  try {
    data.value = await api.dashboardRank({ period: period.value, factory_code: picked.value });
    // 选中的组织在本时段没有生成了：回到全部组织
    if (picked.value && !orgs.value.some((o) => o.factory_code === picked.value)) {
      picked.value = null;
      data.value = await api.dashboardRank({ period: period.value });
    }
  } finally {
    loading.value = false;
  }
}
function onPeriod() {
  localStorage.setItem(KEY, period.value);
  load(false);
}
function pick(code: string) {
  picked.value = picked.value === code ? null : code;
  load(false);
}

defineExpose({ load });
load(false);
</script>

<style scoped>
.rank-title { display: inline-flex; align-items: center; gap: 6px; }
.trophy { color: #d97706; font-size: 18px; }
.rank-sum { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px 28px; padding: 10px 14px; margin-bottom: 14px; border-radius: 8px;
  background: linear-gradient(120deg, #eff6ff, #f8fafc); }
.rank-sum__item .v { font-size: 22px; font-weight: 700; color: var(--el-color-primary); }
.rank-sum__item .l { font-size: 12px; color: var(--app-muted); }
.rank-sum__since { margin-left: auto; }
.rank-sub { display: flex; justify-content: space-between; align-items: baseline; font-weight: 600; font-size: 13px; margin-bottom: 8px; gap: 8px; }
.rank-sub .muted { font-weight: 400; }
.org-row { display: flex; gap: 12px; align-items: center; padding: 8px 10px; border-radius: 8px; cursor: pointer; border: 1px solid transparent; }
.org-row:hover { background: var(--el-fill-color-light); }
.org-row.on { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.org-main { flex: 1; min-width: 0; }
.org-line { display: flex; justify-content: space-between; gap: 8px; }
.org-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.org-qty { font-weight: 700; font-size: 16px; }
.org-right { display: inline-flex; align-items: center; gap: 8px; flex: none; }
.chg { display: inline-block; font-size: 12px; font-weight: 600; padding: 0 6px; border-radius: 4px; line-height: 18px; white-space: nowrap; }
.chg.up { color: #15803d; background: #dcfce7; }
.chg.down { color: #b91c1c; background: #fee2e2; }
.chg.flat { color: #64748b; background: #f1f5f9; }
.rank-sum__since { text-align: right; line-height: 1.7; }
.bar { height: 8px; border-radius: 4px; background: var(--el-fill-color); margin: 6px 0 4px; overflow: hidden; }
.bar i { display: block; height: 100%; border-radius: 4px; background: linear-gradient(90deg, #60a5fa, #1d4ed8); }
.org-row:not(.top) .bar i { background: #93c5fd; }
.medal { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border-radius: 50%;
  font-weight: 700; font-size: 13px; color: #64748b; background: #f1f5f9; }
.medal.sm { width: 22px; height: 22px; font-size: 12px; }
.medal.m1 { color: #fff; background: linear-gradient(135deg, #fbbf24, #d97706); }
.medal.m2 { color: #fff; background: linear-gradient(135deg, #cbd5e1, #64748b); }
.medal.m3 { color: #fff; background: linear-gradient(135deg, #fdba74, #b45309); }
.strong { font-weight: 700; }
.more { margin-top: 6px; text-align: right; }
</style>
