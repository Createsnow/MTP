<template>
  <!-- 生成趋势：各组织按时段分格堆叠（今日按时、本周/本月按日、本年按月），虚线为上期同期合计。口径同排行榜 -->
  <div class="trend" :class="{ big }">
    <div class="trend-head">
      <span class="trend-title">{{ t("dashboard.trend.title", { unit: t(`dashboard.trend.unit.${period}`) }) }}</span>
      <div class="legend">
        <span v-for="s in legend" :key="s.code" class="lg"><i class="sw" :style="{ background: s.color }" />{{ s.name }}</span>
        <span class="lg"><i class="sw line" />{{ t("dashboard.trend.prev", { prev: prevLabel }) }}</span>
      </div>
    </div>
    <div ref="box" class="plot" @mouseleave="hover = -1">
      <svg v-if="w > 0" :width="w" :height="H" role="img" :aria-label="t('dashboard.trend.aria')">
        <!-- 网格与纵轴刻度 -->
        <g v-for="g in grid" :key="g.v">
          <line :x1="ML" :x2="w - MR" :y1="g.y" :y2="g.y" class="grid" :class="{ base: g.v === 0 }" />
          <text :x="ML - 6" :y="g.y + 4" text-anchor="end" class="axis">{{ short(g.v) }}</text>
        </g>
        <!-- 悬停列底色 -->
        <rect v-if="hover >= 0" :x="x(hover) - step / 2" :y="MT" :width="step" :height="ph" class="hov" />
        <!-- 堆叠柱：段间留 2px 白缝，顶端圆角 -->
        <g v-for="(b, i) in bars" :key="i">
          <path v-for="seg in b" :key="seg.code" :d="seg.d" :fill="seg.color" />
        </g>
        <!-- 上期同期合计 -->
        <polyline v-if="prevPts" :points="prevPts" class="prev" />
        <template v-for="(p, i) in prevDots" :key="'p' + i"><circle v-if="p.v > 0" :cx="p.x" :cy="p.y" r="3" class="prev-dot" /></template>
        <!-- 横轴标签（格子密时隔几个显示一个） -->
        <text v-for="(lb, i) in data?.labels || []" v-show="i % every === 0 || i === n - 1" :key="'x' + i" :x="x(i)" :y="H - 6"
          text-anchor="middle" class="axis">{{ lb }}</text>
        <!-- 悬停命中区（整列） -->
        <rect v-for="i in n" :key="'h' + i" :x="x(i - 1) - step / 2" :y="MT" :width="step" :height="ph" fill="transparent"
          @mouseenter="hover = i - 1" />
      </svg>
      <div v-if="tip" class="tip" :style="tip.style">
        <div class="tip-t">{{ tip.label }}</div>
        <div v-for="r in tip.rows" :key="r.code" class="tip-r"><i class="sw" :style="{ background: r.color }" />{{ r.name }}<b>{{ num(r.v) }}</b></div>
        <div class="tip-r sum">{{ t("dashboard.trend.total") }}<b>{{ num(tip.total) }}</b></div>
        <div class="tip-r muted">{{ t("dashboard.trend.prev", { prev: prevLabel }) }}<b>{{ num(tip.prev) }}</b></div>
      </div>
      <div v-if="data && !hasAny" class="empty muted">{{ t("dashboard.rank.empty") }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "@/api";

const props = defineProps<{ period: string; factoryCode: string | null; codes: string[]; big?: boolean }>();
const { t } = useI18n();

/** 分类色按固定顺序给到组织（按全部组织编码排序后的位置），不随名次、时段变；第 9 个起为灰色 */
const PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const OTHER = "#94a3b8";
const ML = 48;
const MR = 12;
const MT = 10;
const MB = 24;

const data = ref<any>(null);
const box = ref<HTMLElement | null>(null);
const w = ref(0);
const hover = ref(-1);
const H = computed(() => (props.big ? 300 : 220));
const ph = computed(() => H.value - MT - MB);

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
const short = (v: number) => (v >= 10000 ? `${+(v / 10000).toFixed(1)}${t("dashboard.trend.wan")}` : v.toLocaleString());
const prevLabel = computed(() => t(`dashboard.rank.prev.${props.period}`));

const colorOf = computed(() => {
  // 按全部生产组织的编码顺序配色（后端给 codes），不随时段里有哪些组织、名次变化
  const all = [...new Set([...(data.value?.codes || []), ...props.codes, ...((data.value?.series || []) as any[]).map((s) => s.factory_code)])]
    .filter(Boolean)
    .sort();
  const m: Record<string, string> = { "": OTHER }; // 取不到组织的（极少见）为灰色
  all.forEach((c, i) => (m[c] = PALETTE[i] || OTHER));
  return m;
});
const series = computed<any[]>(() => data.value?.series || []);
const legend = computed(() => series.value.map((s) => ({ code: s.factory_code, name: s.factory_name, color: colorOf.value[s.factory_code] })));
const n = computed(() => (data.value?.labels || []).length);
const hasAny = computed(() => (data.value?.totals || []).some((v: number) => v > 0) || (data.value?.prev || []).some((v: number) => v > 0));
const step = computed(() => (n.value ? (w.value - ML - MR) / n.value : 0));
const every = computed(() => Math.max(1, Math.ceil(40 / Math.max(1, step.value))));
const x = (i: number) => ML + step.value * (i + 0.5);

/** 纵轴上限取「好看」的整数：1、2、2.5、5 × 10^k */
const yMax = computed(() => {
  const m = Math.max(1, ...(data.value?.totals || [0]), ...(data.value?.prev || [0]));
  const p = 10 ** Math.floor(Math.log10(m));
  for (const f of [1, 2, 2.5, 5, 10]) if (f * p >= m) return f * p;
  return 10 * p;
});
const y = (v: number) => MT + ph.value - (v / yMax.value) * ph.value;
const grid = computed(() => [0, 0.25, 0.5, 0.75, 1].map((f) => ({ v: Math.round(yMax.value * f), y: y(yMax.value * f) })));

/** 顶端 4px 圆角的矩形路径（只圆上边，底边贴基线） */
function topRounded(x0: number, y0: number, bw: number, bh: number, r: number) {
  const rr = Math.min(r, bw / 2, bh);
  return `M${x0},${y0 + bh}V${y0 + rr}Q${x0},${y0} ${x0 + rr},${y0}H${x0 + bw - rr}Q${x0 + bw},${y0} ${x0 + bw},${y0 + rr}V${y0 + bh}Z`;
}
const bars = computed(() => {
  const bw = Math.max(3, Math.min(props.big ? 40 : 28, step.value * 0.62));
  return Array.from({ length: n.value }, (_, i) => {
    const segs = series.value.filter((s) => s.values[i] > 0);
    let acc = 0;
    return segs.map((s, k) => {
      const v = s.values[i];
      const top = y(acc + v);
      const bottom = y(acc);
      acc += v;
      const gap = k > 0 ? 2 : 0; // 与下面一段之间留 2px
      const h = Math.max(1, bottom - top - gap);
      const d = k === segs.length - 1 ? topRounded(x(i) - bw / 2, top, bw, h, 4) : `M${x(i) - bw / 2},${top}h${bw}v${h}h${-bw}Z`;
      return { code: s.factory_code, color: colorOf.value[s.factory_code], d };
    });
  });
});
const prevDots = computed(() => (data.value?.prev || []).map((v: number, i: number) => ({ x: x(i), y: y(v), v })));
const prevPts = computed(() => ((data.value?.prev || []).some((v: number) => v > 0) ? prevDots.value.map((p: any) => `${p.x},${p.y}`).join(" ") : ""));

const tip = computed(() => {
  const i = hover.value;
  if (i < 0 || !data.value) return null;
  const rows = series.value
    .filter((s) => s.values[i] > 0)
    .map((s) => ({ code: s.factory_code, name: s.factory_name, color: colorOf.value[s.factory_code], v: s.values[i] }));
  const left = x(i) > w.value * 0.6;
  return {
    label: data.value.labels[i],
    rows,
    total: data.value.totals[i],
    prev: data.value.prev[i],
    style: left ? { right: `${w.value - x(i) + step.value / 2 + 6}px` } : { left: `${x(i) + step.value / 2 + 6}px` },
  };
});

let ro: ResizeObserver | null = null;
onMounted(() => {
  ro = new ResizeObserver(() => (w.value = box.value?.clientWidth || 0));
  if (box.value) ro.observe(box.value);
});
onBeforeUnmount(() => ro?.disconnect());

async function load() {
  data.value = await api.dashboardTrend({ period: props.period, factory_code: props.factoryCode });
}
watch(() => [props.period, props.factoryCode], load, { immediate: true });
defineExpose({ load });
</script>

<style scoped>
.trend { margin-top: 18px; }
.trend-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 6px 16px; margin-bottom: 6px; }
.trend-title { font-weight: 600; font-size: 13px; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; color: var(--app-text, #334155); }
.lg { display: inline-flex; align-items: center; gap: 5px; }
.sw { display: inline-block; width: 10px; height: 10px; border-radius: 2px; flex: none; }
.sw.line { height: 0; border-top: 2px dashed #475569; border-radius: 0; width: 16px; }
.plot { position: relative; }
.grid { stroke: #e2e8f0; stroke-width: 1; }
.grid.base { stroke: #94a3b8; }
.axis { font-size: 11px; fill: #64748b; font-variant-numeric: tabular-nums; }
.hov { fill: #f1f5f9; }
.prev { fill: none; stroke: #475569; stroke-width: 2; stroke-dasharray: 5 4; }
.prev-dot { fill: #475569; stroke: #fff; stroke-width: 2; pointer-events: none; }
.tip { position: absolute; top: 4px; min-width: 150px; padding: 8px 10px; background: #fff; border: 1px solid var(--app-line); border-radius: 8px;
  box-shadow: 0 6px 20px rgba(15, 23, 42, 0.12); font-size: 12px; pointer-events: none; z-index: 2; }
.tip-t { font-weight: 700; margin-bottom: 4px; }
.tip-r { display: flex; align-items: center; gap: 6px; line-height: 20px; white-space: nowrap; }
.tip-r b { margin-left: auto; padding-left: 12px; font-variant-numeric: tabular-nums; }
.tip-r.sum { border-top: 1px solid var(--app-line); margin-top: 2px; padding-top: 2px; font-weight: 600; }
.empty { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; }
.big .trend-title { font-size: 16px; }
.big .legend { font-size: 14px; }
.big .axis { font-size: 13px; }
</style>
