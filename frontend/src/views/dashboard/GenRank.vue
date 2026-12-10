<template>
  <!-- 首页「排行榜」（原名 SN 生成排行榜；给管理层看，只读）：只排生产组织，页签切换按 PI 数 / SN 号分配数（分配后才算）排名。口径见后端 dashboard/services/rank.py。
       2026-12-10：客户排行、PI 排行、按生成口径、占比 / 环比 / 同比 / 目标达成都已移除 -->
  <div class="surface rank" :class="{ big }">
    <div class="surface__title">
      <span class="rank-title">
        <el-icon class="trophy"><Trophy /></el-icon>{{ t("dashboard.rank.title") }}
        <HelpTip :content="t('dashboard.rank.orgHelp')" />
      </span>
      <span class="rank-tools">
        <el-radio-group v-model="period" size="small" @change="onPeriod">
          <el-radio-button v-for="p in PERIODS" :key="p" :value="p">{{ t(`dashboard.rank.period.${p}`) }}</el-radio-button>
        </el-radio-group>
        <template v-if="!big">
          <el-button size="small" :icon="Download" :loading="exporting" @click="doExport">{{ t("common.export") }}</el-button>
          <el-button size="small" type="primary" plain :icon="FullScreen" @click="emit('big', true)">{{ t("dashboard.big.enter") }}</el-button>
        </template>
        <el-button v-else size="small" :icon="Close" @click="emit('big', false)">{{ t("dashboard.big.exit") }}</el-button>
      </span>
    </div>

    <div class="rank-sum">
      <div v-for="s in sums" :key="s.key" class="rank-sum__item">
        <div class="v num">{{ num(s.value) }}</div>
        <div class="l">{{ s.label }}</div>
      </div>
      <div v-if="data?.start" class="rank-sum__since muted">
        {{ t("dashboard.rank.since", { time: fmt(data.start, false), tz: tzLabel(data.tz_offset_min) }) }}
      </div>
    </div>

    <div v-loading="loading">
      <div class="rank-sub">
        <span class="rank-sub__l">
          {{ t("dashboard.rank.byOrg") }}
          <!-- 页签：按 PI 数 / 按 SN 号分配数排名 -->
          <el-tabs v-model="metric" class="metric-tabs" @tab-change="onMetric">
            <el-tab-pane v-for="m in METRICS" :key="m" :name="m" :label="t(`dashboard.rank.metric.${m}`)" />
          </el-tabs>
        </span>
        <span class="muted">{{ picked ? pickedName : t("dashboard.rank.orgTrendHint") }}
          <el-button v-if="picked" link type="primary" @click="pick(picked)">{{ t("dashboard.rank.showAll") }}</el-button>
        </span>
      </div>
      <el-empty v-if="!orgs.length" :image-size="60" :description="t('dashboard.rank.alloc.empty')" />
      <template v-else>
        <div class="org-row head muted">
          <span class="c-no">{{ t("dashboard.rank.no") }}</span>
          <span class="c-org">{{ t("common.factory") }}</span>
          <span class="c-num">{{ t(`dashboard.rank.metric.${metric}`) }}</span>
        </div>
        <div v-for="o in ranked" :key="o.factory_code" class="org-row" :class="{ on: picked === o.factory_code, top: o.no <= 3 }"
          role="button" tabindex="0" @click="pick(o.factory_code)" @keydown.enter="pick(o.factory_code)">
          <span class="c-no"><span class="medal" :class="`m${o.no}`">{{ o.no }}</span></span>
          <span class="c-org">
            <span class="org-name" :title="o.factory_code">{{ o.factory_name }}</span>
            <span class="bar"><i :style="{ width: barWidth(o[metric]) }" /></span>
          </span>
          <span class="c-num org-qty num">{{ num(o[metric]) }}</span>
        </div>
      </template>
    </div>

    <GenTrend ref="trendRef" :period="period" basis="alloc" :factory-code="picked" :codes="orgs.map((o) => o.factory_code)" :big="big" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Close, Download, FullScreen, Trophy } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { api, urls } from "@/api";
import { downloadWithToken } from "@/utils/download";
import { useTime } from "@/composables/useTime";
import { tzLabel } from "@/utils/time";
import HelpTip from "@/components/HelpTip.vue";
import GenTrend from "@/views/dashboard/GenTrend.vue";

const PERIODS = ["today", "week", "month", "year"] as const;
/** 口径固定为按分配（SN 分配到生产组织后才算） */
const BASIS = "alloc";
/** 组织排行的页签：按 PI 数 / 按 SN 号分配数排名；选过的记在本机，默认 PI 数 */
const METRICS = ["pis", "qty"] as const;
type Metric = (typeof METRICS)[number];
const KEY_METRIC = "sn.dashboard.rankMetric";
/** 选过的时段记在本机，下次打开首页沿用；默认本月 */
const KEY = "sn.dashboard.rankPeriod";
/** 大屏模式下时段自动轮换的间隔 */
const ROTATE_MS = 30_000;

const props = defineProps<{ big?: boolean }>();
const emit = defineEmits<{ big: [on: boolean] }>();

const { t } = useI18n();
const { fmt } = useTime();

const saved = localStorage.getItem(KEY);
const period = ref<string>(PERIODS.includes(saved as any) ? (saved as string) : "month");
const picked = ref<string | null>(null);
const metric = ref<Metric>(localStorage.getItem(KEY_METRIC) === "qty" ? "qty" : "pis");
const data = ref<any>(null);
const loading = ref(false);
const exporting = ref(false);
const trendRef = ref<InstanceType<typeof GenTrend> | null>(null);

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
/** 本期为 0 的组织（上期有、本期没有，后端为环比列出）不显示 */
const orgs = computed<any[]>(() => (data.value?.orgs || []).filter((o: any) => o.qty > 0));
const pickedName = computed(() => orgs.value.find((o) => o.factory_code === picked.value)?.factory_name || picked.value);
/** 按当前页签排名：所选指标多的在前；相同时另一指标多的在前，再按组织编码 */
const ranked = computed(() => {
  const m = metric.value;
  const other: Metric = m === "pis" ? "qty" : "pis";
  return [...orgs.value]
    .sort((a, b) => b[m] - a[m] || b[other] - a[other] || String(a.factory_code).localeCompare(String(b.factory_code)))
    .map((o, i) => ({ ...o, no: i + 1 }));
});
const maxVal = computed(() => Math.max(1, ...orgs.value.map((o) => o[metric.value])));
const barWidth = (q: number) => (q ? `${Math.max(2, (q * 100) / maxVal.value)}%` : "0");
function onMetric() {
  if (!props.big) localStorage.setItem(KEY_METRIC, metric.value);
}
const sums = computed(() => {
  const s = data.value?.summary || {};
  return [
    { key: "qty", label: t("dashboard.rank.alloc.sumQty"), value: s.qty },
    { key: "pis", label: t("dashboard.rank.sumPis"), value: s.pis },
    { key: "orgs", label: t("dashboard.rank.sumOrgs"), value: s.orgs },
  ];
});

/** 页面刷新：排行与趋势一起静默刷新（切时段、点组织时趋势随参数自己重新加载） */
async function load(silent = true) {
  trendRef.value?.load();
  await fetchRank(silent);
}
async function fetchRank(silent: boolean) {
  if (!silent) loading.value = true;
  try {
    // 排行始终看全部组织；选组织只筛下方趋势
    data.value = await api.dashboardRank({ period: period.value, basis: BASIS });
    if (picked.value && !orgs.value.some((o) => o.factory_code === picked.value)) picked.value = null;
  } finally {
    loading.value = false;
  }
}
function onPeriod() {
  if (!props.big) localStorage.setItem(KEY, period.value);
  fetchRank(false);
}
async function doExport() {
  exporting.value = true;
  try {
    await downloadWithToken(urls.rankExport({ period: period.value, basis: BASIS }), "rank.xlsx");
  } catch (e: any) {
    ElMessage.error(e?.message || String(e));
  } finally {
    exporting.value = false;
  }
}

/** 大屏模式：时段按 今日 → 本周 → 本月 → 本年 轮换，每轮完一遍切换一次页签（不改本机记住的时段、页签），
 *  退出时回到原时段与页签 */
let timer: ReturnType<typeof setInterval> | null = null;
let before = period.value;
let beforeMetric: Metric = metric.value;
watch(
  () => props.big,
  (on) => {
    if (timer) clearInterval(timer);
    timer = null;
    if (on) {
      before = period.value;
      beforeMetric = metric.value;
      timer = setInterval(() => {
        period.value = PERIODS[(PERIODS.indexOf(period.value as any) + 1) % PERIODS.length];
        if (period.value === PERIODS[0]) metric.value = metric.value === "pis" ? "qty" : "pis";
        fetchRank(true);
      }, ROTATE_MS);
    } else {
      metric.value = beforeMetric;
      if (period.value !== before) {
        period.value = before;
        fetchRank(false);
      }
    }
  },
);
onBeforeUnmount(() => timer && clearInterval(timer));
/** 点组织：下方趋势只看该组织，再点一次回到全部 */
function pick(code: string) {
  picked.value = picked.value === code ? null : code;
}

defineExpose({ load });
fetchRank(false);
</script>

<style scoped>
.rank-title { display: inline-flex; align-items: center; gap: 6px; }
.rank-tools { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.rank-tools .el-button { margin: 0; }
.trophy { color: #d97706; font-size: 18px; }
.rank-sum { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px 36px; padding: 10px 14px; margin-bottom: 14px; border-radius: 8px;
  background: linear-gradient(120deg, #eff6ff, #f8fafc); }
.rank-sum__item .v { font-size: 22px; font-weight: 700; color: var(--el-color-primary); }
.rank-sum__item .l { font-size: 12px; color: var(--app-muted); }
.rank-sum__since { margin-left: auto; }
.rank-sub { display: flex; justify-content: space-between; align-items: baseline; font-weight: 600; font-size: 13px; margin-bottom: 6px; gap: 8px; }
.rank-sub .muted { font-weight: 400; }
.rank-sub__l { display: inline-flex; align-items: center; gap: 16px; }
.metric-tabs :deep(.el-tabs__header) { margin: 0; }
.metric-tabs :deep(.el-tabs__item) { height: 32px; font-size: 13px; }
/* 组织排行：名次 | 生产组织（附条形）| 当前页签的指标 */
.org-row { display: grid; grid-template-columns: 48px minmax(0, 1fr) 140px; gap: 12px; align-items: center; padding: 8px 10px;
  border-radius: 8px; cursor: pointer; border: 1px solid transparent; }
.org-row.head { cursor: default; padding-top: 0; padding-bottom: 4px; font-size: 12px; border-bottom: 1px solid var(--app-line); border-radius: 0; }
.org-row:not(.head):hover { background: var(--el-fill-color-light); }
.org-row.on { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.c-no { display: flex; justify-content: center; }
.c-org { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.c-num { text-align: right; }
.org-name { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.org-qty { font-weight: 700; font-size: 16px; }
.bar { display: block; height: 8px; border-radius: 4px; background: var(--el-fill-color); overflow: hidden; }
.bar i { display: block; height: 100%; border-radius: 4px; background: linear-gradient(90deg, #60a5fa, #1d4ed8); }
.org-row:not(.top) .bar i { background: #93c5fd; }
.medal { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; border-radius: 50%;
  font-weight: 700; font-size: 13px; color: #64748b; background: #f1f5f9; }
.medal.m1 { color: #fff; background: linear-gradient(135deg, #fbbf24, #d97706); }
.medal.m2 { color: #fff; background: linear-gradient(135deg, #cbd5e1, #64748b); }
.medal.m3 { color: #fff; background: linear-gradient(135deg, #fdba74, #b45309); }
.big .rank-sum__item .v { font-size: 30px; }
.big .org-name { font-size: 17px; }
.big .org-qty { font-size: 20px; }
</style>
