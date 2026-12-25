<template>
  <!-- 首页「排行榜」（原名 SN 生成排行榜；给管理层看，只读）：只排生产组织，按 PI 数 / SN 号分配数（分配后才算）排名。口径见后端 dashboard/services/rank.py。
       2026-12-10：客户排行、PI 排行、按生成口径、占比 / 环比 / 同比 / 目标达成都已移除。
       2026-12-25：左右分栏：左为汇总、排名依据与组织排行（色点 = 趋势图里该组织的颜色），右为趋势图（与左栏等高，不另列图例）；窗口窄时上下排。
       大屏为深色看板，另有轮换进度、下一个时段提示与暂停 -->
  <div class="surface rank" :class="{ big, dark }">
    <div class="surface__title">
      <span class="rank-title">
        <el-icon class="trophy"><Trophy /></el-icon>{{ t("dashboard.rank.title") }}
        <HelpTip :content="t('dashboard.rank.orgHelp')" />
        <span v-if="since" class="muted since">{{ since }}</span>
      </span>
      <span class="rank-tools">
        <span v-if="big" class="rot">
          <span class="rot-bar" aria-hidden="true"><i :key="lap" :class="{ paused }" :style="{ animationDuration: `${ROTATE_MS}ms` }" /></span>
          <span class="rot-next">{{ t("dashboard.big.next", { next: nextLabel }) }}</span>
          <el-button size="small" text @click="togglePause">{{ paused ? t("dashboard.big.resume") : t("dashboard.big.pause") }}</el-button>
        </span>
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

    <div class="split">
      <section ref="leftRef" v-loading="loading" class="left">
        <div class="kpis">
          <div v-for="s in sums" :key="s.key" class="kpi-i">
            <div class="l">{{ s.label }}</div>
            <div class="v num">{{ num(s.value) }}</div>
          </div>
        </div>
        <div class="by">
          <span class="by-l">
            <span class="muted">{{ t("dashboard.rank.basis") }}</span>
            <el-radio-group :model-value="metric" size="small" @change="onMetric">
              <el-radio-button v-for="m in METRICS" :key="m" :value="m">{{ t(`dashboard.rank.metric.${m}`) }}</el-radio-button>
            </el-radio-group>
          </span>
          <span v-if="picked" class="pick-chip">
            <i :style="{ background: colorOf(picked) }" />
            <span class="pick-name">{{ t("dashboard.rank.only", { name: pickedName }) }}</span>
            <button type="button" :aria-label="t('dashboard.rank.showAll')" :title="t('dashboard.rank.showAll')" @click="pick(picked)">
              <el-icon><Close /></el-icon>
            </button>
          </span>
          <span v-else class="muted">{{ t("dashboard.rank.orgTrendHint") }}</span>
        </div>
        <el-empty v-if="!orgs.length" :image-size="60" :description="t('dashboard.rank.alloc.empty')" />
        <div v-else class="list">
          <div v-for="o in ranked" :key="o.factory_code" class="row" :class="{ on: picked === o.factory_code, top: o.no <= 3 }"
            role="button" tabindex="0" :aria-pressed="picked === o.factory_code"
            @click="pick(o.factory_code)" @keydown.enter="pick(o.factory_code)" @keydown.space.prevent="pick(o.factory_code)"
            @mouseenter="hovered = o.factory_code" @mouseleave="hovered = null" @focus="hovered = o.factory_code" @blur="hovered = null">
            <span class="medal" :class="`m${o.no}`">{{ o.no }}</span>
            <span class="org">
              <span class="name" :title="o.factory_code"><i class="dot" :style="{ background: colorOf(o.factory_code) }" /><span class="nm">{{ o.factory_name }}</span></span>
              <span class="bar"><i :style="{ width: barWidth(o[metric]) }" /></span>
            </span>
            <span class="val num">{{ num(o[metric]) }}</span>
          </div>
        </div>
      </section>
      <section ref="rightRef" class="right">
        <GenTrend ref="trendRef" :period="period" :factory-code="picked" :codes="codes" :big="big" :dark="dark"
          :height="trendH" hide-legend :highlight="picked ? null : hovered" @colors="colors = $event" />
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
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
/** 口径固定为按分配（SN 分配到生产组织后才算）；趋势图同一口径 */
const BASIS = "alloc";
/** 排名依据：按 PI 数 / 按 SN 号分配数；选过的记在本机，默认 PI 数 */
const METRICS = ["pis", "qty"] as const;
type Metric = (typeof METRICS)[number];
const KEY_METRIC = "sn.dashboard.rankMetric";
/** 选过的时段记在本机，下次打开首页沿用；默认本月 */
const KEY = "sn.dashboard.rankPeriod";
/** 大屏模式下时段自动轮换的间隔 */
const ROTATE_MS = 30_000;
/** 窗口窄于此时左右两栏改为上下排（与样式里的断点相同） */
const STACK_MQ = "(max-width: 1199px)";

const props = defineProps<{ big?: boolean; dark?: boolean }>();
const emit = defineEmits<{ big: [on: boolean] }>();

const { t } = useI18n();
const { fmt } = useTime();

const saved = localStorage.getItem(KEY);
const period = ref<string>(PERIODS.includes(saved as any) ? (saved as string) : "month");
const picked = ref<string | null>(null);
/** 鼠标停在（或键盘移到）的组织：趋势图里突出它 */
const hovered = ref<string | null>(null);
const metric = ref<Metric>(localStorage.getItem(KEY_METRIC) === "qty" ? "qty" : "pis");
const data = ref<any>(null);
const loading = ref(false);
const exporting = ref(false);
const trendRef = ref<InstanceType<typeof GenTrend> | null>(null);
/** 组织配色取自趋势图（按全部组织编码固定），列表里的色点与趋势线同色 */
const colors = ref<Record<string, string>>({});
const colorOf = (code: string) => colors.value[code] || "#94a3b8";

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
/** 本期为 0 的组织（上期有、本期没有，后端为环比列出）不显示 */
const orgs = computed<any[]>(() => (data.value?.orgs || []).filter((o: any) => o.qty > 0));
const codes = computed(() => orgs.value.map((o) => o.factory_code as string));
const pickedName = computed(() => orgs.value.find((o) => o.factory_code === picked.value)?.factory_name || picked.value);
/** 按排名依据排名：所选指标多的在前；相同时另一指标多的在前，再按组织编码 */
const ranked = computed(() => {
  const m = metric.value;
  const other: Metric = m === "pis" ? "qty" : "pis";
  return [...orgs.value]
    .sort((a, b) => b[m] - a[m] || b[other] - a[other] || String(a.factory_code).localeCompare(String(b.factory_code)))
    .map((o, i) => ({ ...o, no: i + 1 }));
});
const maxVal = computed(() => Math.max(1, ...orgs.value.map((o) => o[metric.value])));
const barWidth = (q: number) => (q ? `${Math.max(2, (q * 100) / maxVal.value)}%` : "0");
function onMetric(v: unknown) {
  metric.value = v === "qty" ? "qty" : "pis";
  if (!props.big) localStorage.setItem(KEY_METRIC, metric.value);
}
const sums = computed(() => {
  const s = data.value?.summary || {};
  return [
    { key: "qty", label: t("dashboard.rank.alloc.sumQty"), value: s.qty },
    { key: "pis", label: t("dashboard.rank.sumPis"), value: s.pis },
  ];
});
const since = computed(() => (data.value?.start ? t("dashboard.rank.since", { time: fmt(data.value.start, false), tz: tzLabel(data.value.tz_offset_min) }) : ""));

/** 页面刷新：排行与趋势一起静默刷新（切时段、点组织时趋势随参数自己重新加载） */
async function load(silent = true) {
  trendRef.value?.load();
  await fetchRank(silent);
}
async function fetchRank(silent: boolean) {
  if (!silent) loading.value = true;
  try {
    // 排行始终看全部组织；选组织只筛趋势图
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

/** 左右分栏时趋势图与左栏等高：左栏高度减去趋势图标题行，不低于原来的图高、不超过上限；上下排时用趋势图原来的高度 */
const leftRef = ref<HTMLElement | null>(null);
const rightRef = ref<HTMLElement | null>(null);
const leftH = ref(0);
const headH = ref(0);
const stacked = ref(false);
const trendH = computed(() => {
  if (stacked.value || !leftH.value) return undefined;
  const [min, max] = props.big ? [300, 560] : [220, 420];
  return Math.round(Math.min(max, Math.max(min, leftH.value - headH.value)));
});
function measure() {
  leftH.value = leftRef.value?.offsetHeight || 0;
  const right = rightRef.value;
  const plot = right?.querySelector<HTMLElement>(".plot");
  headH.value = right && plot ? plot.getBoundingClientRect().top - right.getBoundingClientRect().top : 0;
}
let ro: ResizeObserver | null = null;
let mq: MediaQueryList | null = null;
const onMq = () => (stacked.value = !!mq?.matches);
onMounted(() => {
  mq = window.matchMedia(STACK_MQ);
  onMq();
  mq.addEventListener("change", onMq);
  ro = new ResizeObserver(measure);
  if (leftRef.value) ro.observe(leftRef.value);
  const head = rightRef.value?.querySelector(".trend-head");
  if (head) ro.observe(head);
});
onBeforeUnmount(() => {
  ro?.disconnect();
  mq?.removeEventListener("change", onMq);
});

/** 大屏模式：时段按 今日 → 本周 → 本月 → 本年 每 30 秒轮换，每轮完一遍切换一次排名依据（不改本机记住的时段、排名依据）；
 *  可暂停（进度停住，继续后接着走完剩下的时间）；退出时回到原时段与排名依据 */
let timer: ReturnType<typeof setTimeout> | null = null;
let startedAt = 0;
let remaining = ROTATE_MS;
const paused = ref(false);
/** 第几轮：每轮进度条从头走 */
const lap = ref(0);
let before = period.value;
let beforeMetric: Metric = metric.value;
function schedule() {
  startedAt = Date.now();
  timer = setTimeout(turn, remaining);
}
function stop() {
  if (timer) clearTimeout(timer);
  timer = null;
}
function turn() {
  period.value = PERIODS[(PERIODS.indexOf(period.value as any) + 1) % PERIODS.length];
  if (period.value === PERIODS[0]) metric.value = metric.value === "pis" ? "qty" : "pis";
  fetchRank(true);
  remaining = ROTATE_MS;
  lap.value++;
  schedule();
}
function togglePause() {
  if (paused.value) {
    paused.value = false;
    schedule();
  } else {
    paused.value = true;
    stop();
    remaining = Math.max(0, remaining - (Date.now() - startedAt));
  }
}
/** 下一个：轮到的时段与排名依据（轮到今日时排名依据换一个） */
const nextLabel = computed(() => {
  const i = (PERIODS.indexOf(period.value as any) + 1) % PERIODS.length;
  const m: Metric = i === 0 ? (metric.value === "pis" ? "qty" : "pis") : metric.value;
  return `${t(`dashboard.rank.period.${PERIODS[i]}`)} · ${t(`dashboard.rank.metric.${m}`)}`;
});
watch(
  () => props.big,
  (on) => {
    stop();
    paused.value = false;
    remaining = ROTATE_MS;
    if (on) {
      before = period.value;
      beforeMetric = metric.value;
      lap.value++;
      schedule();
    } else {
      metric.value = beforeMetric;
      if (period.value !== before) {
        period.value = before;
        fetchRank(false);
      }
    }
  },
);
onBeforeUnmount(stop);
/** 点组织：趋势图只看该组织，再点一次回到全部 */
function pick(code: string) {
  picked.value = picked.value === code ? null : code;
}

defineExpose({ load });
fetchRank(false);
</script>

<style scoped>
.rank > .surface__title { flex-wrap: wrap; row-gap: 8px; }
.rank-title { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.since { font-weight: 400; margin-left: 6px; }
.rank-tools { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.rank-tools .el-button { margin: 0; }
.trophy { color: #d97706; font-size: 18px; }
/* 左右分栏：左 5 份（汇总、排名依据、组织排行），右 7 份（趋势图）；窗口窄于 1200px 时上下排 */
.split { display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 7fr); gap: 24px; align-items: start; }
.left { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.right { min-width: 0; padding-left: 24px; border-left: 1px solid var(--app-line); }
.right :deep(.trend) { margin-top: 0; }
@media (max-width: 1199px) {
  .split { grid-template-columns: minmax(0, 1fr); }
  .right { padding-left: 0; border-left: none; }
}
.kpis { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.kpi-i { padding: 10px 14px; border-radius: 8px; background: var(--el-fill-color-lighter); }
.kpi-i .l { font-size: 12px; color: var(--app-muted); }
.kpi-i .v { font-size: 24px; font-weight: 700; line-height: 1.25; color: var(--el-color-primary); }
.by { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.by-l { display: inline-flex; align-items: center; gap: 8px; }
.pick-chip { display: inline-flex; align-items: center; gap: 6px; max-width: 280px; padding: 0 2px 0 10px; line-height: 24px; border-radius: 12px;
  font-size: 12px; color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.pick-chip i { flex: none; width: 8px; height: 8px; border-radius: 50%; }
.pick-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pick-chip button { flex: none; display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; padding: 0;
  border: 0; border-radius: 50%; background: transparent; color: inherit; cursor: pointer; }
.pick-chip button:hover, .pick-chip button:focus-visible { background: var(--el-color-primary-light-8); }
/* 组织排行：名次 | 生产组织（色点 = 趋势图里该组织的颜色，附条形）| 当前排名依据的数 */
.list { display: flex; flex-direction: column; gap: 2px; }
.row { display: grid; grid-template-columns: 32px minmax(0, 1fr) 96px; gap: 10px; align-items: center; padding: 7px 8px; border-radius: 8px;
  cursor: pointer; border: 1px solid transparent; }
.row:hover { background: var(--el-fill-color-light); }
.row.on { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.row:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 1px; }
.org { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.name { display: flex; align-items: center; gap: 6px; min-width: 0; font-weight: 600; font-size: 13px; }
.nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dot { flex: none; width: 8px; height: 8px; border-radius: 50%; }
.val { text-align: right; font-weight: 700; font-size: 16px; }
.bar { display: block; height: 6px; border-radius: 3px; background: var(--el-fill-color); overflow: hidden; }
.bar i { display: block; height: 100%; border-radius: 3px; background: #1d4ed8; }
.row:not(.top) .bar i { background: #93c5fd; }
.medal { display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; border-radius: 50%;
  font-weight: 700; font-size: 12px; color: #64748b; background: #f1f5f9; }
.medal.m1 { color: #fff; background: linear-gradient(135deg, #fbbf24, #d97706); }
.medal.m2 { color: #fff; background: linear-gradient(135deg, #cbd5e1, #64748b); }
.medal.m3 { color: #fff; background: linear-gradient(135deg, #fdba74, #b45309); }
.big .kpi-i .v { font-size: 32px; }
.big .name { font-size: 17px; }
.big .val { font-size: 20px; }
.big .row { padding: 10px 8px; }
/* 大屏轮换：进度条（每轮从头走，暂停时停住）、下一个、暂停 / 继续 */
.rot { display: inline-flex; align-items: center; gap: 10px; margin-right: 8px; }
.rot-bar { width: 120px; height: 4px; border-radius: 2px; background: #1e293b; overflow: hidden; }
.rot-bar i { display: block; width: 0; height: 100%; background: #60a5fa; animation: rot-fill linear forwards; }
.rot-bar i.paused { animation-play-state: paused; }
@keyframes rot-fill { from { width: 0; } to { width: 100%; } }
@media (prefers-reduced-motion: reduce) { .rot-bar { display: none; } }
.rot-next { font-size: 13px; color: var(--app-muted); white-space: nowrap; }
/* 深色（首页背景选深色或大屏；底色、文字与 Element Plus 组件的配色由首页一层统一换，见 Dashboard.vue）：这里只改写死的浅色 */
.dark .kpi-i .v, .dark .pick-chip { color: #93c5fd; }
.dark .bar i { background: #60a5fa; }
.dark .row:not(.top) .bar i { background: #3b5b8f; }
.dark .medal:not(.m1):not(.m2):not(.m3) { color: #cbd5e1; background: #1e293b; }
</style>
