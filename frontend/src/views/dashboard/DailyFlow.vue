<template>
  <!-- 首页概览：近 7 天每日生成（含 SN 导入）与分配的枚数，与上方「今日作业」同一口径，最后一天是今天到现在。
       每天两根柱（生成、分配），同一纵轴；悬停看当天两项的数 -->
  <div class="df" :class="{ dark }">
    <div class="df-head">
      <span class="df-title">{{ t("dashboard.ov.daily7") }}</span>
      <div class="legend">
        <span class="lg"><i class="sw in" />{{ t("dashboard.todayItem.SN_GENERATE") }}</span>
        <span class="lg"><i class="sw out" />{{ t("dashboard.todayItem.SN_ALLOCATE") }}</span>
        <span class="muted">{{ t("dashboard.ov.todaySoFar") }}</span>
      </div>
    </div>
    <div ref="box" class="plot" @mouseleave="hover = -1">
      <svg v-if="w > 0 && hasAny" :width="w" :height="H" role="img" :aria-label="t('dashboard.ov.daily7Aria')">
        <!-- 今天那一格的底色；悬停格的底色 -->
        <rect v-if="n" :x="cx(n - 1) - step / 2 + 4" :y="2" :width="step - 8" :height="H - 4" rx="6" class="today" />
        <rect v-if="hover >= 0" :x="cx(hover) - step / 2 + 4" :y="2" :width="step - 8" :height="H - 4" rx="6" class="hov" />
        <!-- 网格与纵轴刻度 -->
        <g v-for="g in grid" :key="g.v">
          <line :x1="ML" :x2="w - MR" :y1="y(g.v)" :y2="y(g.v)" class="grid" :class="{ base: g.v === 0 }" />
          <text :x="ML - 6" :y="y(g.v) + 4" text-anchor="end" class="axis">{{ short(g.v) }}</text>
        </g>
        <!-- 每天两根柱：顶端 4px 圆角、底边贴基线，两柱间留 2px -->
        <g v-for="b in bars" :key="b.i">
          <path :d="b.gen" class="in" />
          <path :d="b.alloc" class="out" />
        </g>
        <!-- 横轴标签：格子窄时日期、星期分两行 -->
        <text v-for="(lb, i) in labels" :key="'x' + i" :x="cx(i)" :y="H - mb + 16" text-anchor="middle" class="axis" :class="{ strong: i === n - 1, tight }">
          <tspan v-for="(ln, j) in lb" :key="j" :x="cx(i)" :dy="j ? 13 : 0">{{ ln }}</tspan>
        </text>
        <!-- 悬停命中区（整格） -->
        <rect v-for="i in n" :key="'h' + i" :x="cx(i - 1) - step / 2" :y="0" :width="step" :height="H" fill="transparent" @mouseenter="hover = i - 1" />
      </svg>
      <div v-else-if="w > 0" class="empty muted" :style="{ height: `${H}px` }">{{ t("dashboard.ov.daily7Empty") }}</div>
      <div v-if="tip" class="tip" :style="tip.style">
        <div class="tip-t">{{ tip.label }}</div>
        <div class="tip-r"><i class="sw in" />{{ t("dashboard.todayItem.SN_GENERATE") }}<b class="num">{{ num(tip.gen) }}</b></div>
        <div class="tip-r"><i class="sw out" />{{ t("dashboard.todayItem.SN_ALLOCATE") }}<b class="num">{{ num(tip.alloc) }}</b></div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";

/** days：各天日期（YYYY-MM-DD，按账户显示时区，最后一天是今天）；gen / alloc：对应每天的生成、分配枚数 */
const props = defineProps<{ days: string[]; gen: number[]; alloc: number[]; dark?: boolean }>();
const { t, locale } = useI18n();

const H = 172;
const ML = 48;
const MR = 12;
const MT = 12;

const box = ref<HTMLElement | null>(null);
const w = ref(0);
const hover = ref(-1);

const num = (v: number | null | undefined) => (v ?? 0).toLocaleString();
/** 纵轴刻度：满一万按「万」显示（与分配趋势图相同） */
const short = (v: number) => (v >= 10000 ? `${+(v / 10000).toFixed(1)}${t("dashboard.trend.wan")}` : v.toLocaleString());

const n = computed(() => props.days.length);
const hasAny = computed(() => [...props.gen, ...props.alloc].some((v) => v > 0));
const step = computed(() => (n.value ? (w.value - ML - MR) / n.value : 0));
const cx = (i: number) => ML + step.value * (i + 0.5);

/** 横轴：月-日 + 星期（看得出周末），最后一天写「今日」；格子窄时分两行，再窄只写日（今天也写日期，靠底色、粗体认出）；
    悬停提示里写全 */
const parts = computed(() => {
  const wd = new Intl.DateTimeFormat(locale.value, { weekday: "short", timeZone: "UTC" });
  return props.days.map((d) => ({ md: d.slice(5), dd: String(Number(d.slice(8))), wd: wd.format(new Date(`${d}T00:00:00Z`)) }));
});
const dayText = computed(() => parts.value.map((p) => `${p.md} ${p.wd}`));
const twoLine = computed(() => step.value < 80);
const tight = computed(() => step.value < 44);
const mb = computed(() => (twoLine.value ? 38 : 26));
const labels = computed(() =>
  parts.value.map((p, i) => {
    if (i === n.value - 1 && !tight.value) return [t("dashboard.ov.todayCol")];
    if (!twoLine.value) return [`${p.md} ${p.wd}`];
    return [tight.value ? p.dd : p.md, p.wd];
  }),
);

/** 纵轴上限与刻度：步长取 1、2、5 × 10^k（枚数只用整数刻度），最多 4 格 */
const scale = computed(() => {
  const m = Math.max(1, ...props.gen, ...props.alloc);
  const p = Math.max(1, 10 ** Math.floor(Math.log10(m / 4)));
  const stepV = [1, 2, 5, 10].map((f) => f * p).find((s) => s * 4 >= m) || 10 * p;
  return { top: Math.ceil(m / stepV) * stepV, step: stepV };
});
const grid = computed(() => {
  const out = [];
  for (let v = 0; v <= scale.value.top; v += scale.value.step) out.push({ v });
  return out;
});
const y = (v: number) => {
  const ph = H - MT - mb.value;
  return MT + ph - (v / scale.value.top) * ph;
};

/** 顶端 4px 圆角的矩形路径（只圆上边，底边贴基线） */
function topRounded(x0: number, y0: number, bw: number, bh: number, r: number) {
  if (bh <= 0) return "";
  const rr = Math.min(r, bw / 2, bh);
  return `M${x0},${y0 + bh}V${y0 + rr}Q${x0},${y0} ${x0 + rr},${y0}H${x0 + bw - rr}Q${x0 + bw},${y0} ${x0 + bw},${y0 + rr}V${y0 + bh}Z`;
}
const bars = computed(() => {
  const bw = Math.max(4, Math.min(24, step.value * 0.24));
  const base = y(0);
  return props.days.map((_, i) => {
    const hg = props.gen[i] > 0 ? Math.max(2, base - y(props.gen[i])) : 0;
    const ha = props.alloc[i] > 0 ? Math.max(2, base - y(props.alloc[i])) : 0;
    return {
      i,
      gen: topRounded(cx(i) - bw - 1, base - hg, bw, hg, 4),
      alloc: topRounded(cx(i) + 1, base - ha, bw, ha, 4),
    };
  });
});

const tip = computed(() => {
  const i = hover.value;
  if (i < 0 || i >= n.value) return null;
  const left = cx(i) > w.value * 0.6;
  return {
    label: i === n.value - 1 ? `${t("dashboard.ov.todayCol")} ${dayText.value[i]}` : dayText.value[i],
    gen: props.gen[i] || 0,
    alloc: props.alloc[i] || 0,
    style: left ? { right: `${w.value - cx(i) + step.value / 2 + 6}px` } : { left: `${cx(i) + step.value / 2 + 6}px` },
  };
});

let ro: ResizeObserver | null = null;
onMounted(() => {
  ro = new ResizeObserver(() => (w.value = box.value?.clientWidth || 0));
  if (box.value) ro.observe(box.value);
});
onBeforeUnmount(() => ro?.disconnect());
</script>

<style scoped>
.df { border-top: 1px dashed var(--app-line); padding-top: 10px; }
.df-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 4px 16px; margin-bottom: 4px; }
.df-title { font-weight: 600; font-size: 13px; color: var(--el-text-color-regular); }
.legend { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px; font-size: 12px; color: var(--app-text, #334155); }
.lg { display: inline-flex; align-items: center; gap: 5px; }
.sw { display: inline-block; width: 10px; height: 10px; border-radius: 2px; flex: none; }
.sw.in, .in { background: #257de0; fill: #257de0; }
.sw.out, .out { background: #f47230; fill: #f47230; }
.plot { position: relative; }
.today { fill: #f5f8fc; }
.hov { fill: #eef2f7; }
.grid { stroke: #e2e8f0; stroke-width: 1; }
.grid.base { stroke: #94a3b8; }
.axis { font-size: 11px; fill: #64748b; font-variant-numeric: tabular-nums; }
.axis.strong { fill: #0f172a; font-weight: 600; }
.axis.tight { font-size: 10px; }
.empty { display: flex; align-items: center; justify-content: center; font-size: 13px; }
.tip { position: absolute; top: 4px; min-width: 140px; padding: 8px 10px; background: #fff; border: 1px solid var(--app-line); border-radius: 8px;
  box-shadow: 0 6px 20px rgba(15, 23, 42, 0.12); font-size: 12px; pointer-events: none; z-index: 2; }
.tip-t { font-weight: 700; margin-bottom: 4px; }
.tip-r { display: flex; align-items: center; gap: 6px; line-height: 20px; white-space: nowrap; }
.tip-r b { margin-left: auto; padding-left: 12px; }
/* 深色（2026-12-25，首页背景选深色时；底色、文字由首页一层统一换，见 Dashboard.vue）：这里只改图里写死的浅色 */
.dark .today { fill: #16223b; }
.dark .hov { fill: #1e293b; }
.dark .grid { stroke: #1e293b; }
.dark .grid.base { stroke: #475569; }
.dark .axis { fill: #94a3b8; }
.dark .axis.strong { fill: #e2e8f0; }
.dark .tip { background: #0f172a; border-color: #334155; box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45); }
</style>
