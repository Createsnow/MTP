<template>
  <!-- 分配趋势（口径同排行榜：按分配，分配后才算）。两种看法：
       新增 = 各组织按时段分格堆叠（今日按时、本周/本月按日、本年按月），虚线为上期同期合计；
       每日累计 = 各组织一条折线，从时段起点逐格累加（本年也按日），最后一点即排行榜上的数；只看一个组织时虚线为上期同期累计。
       2026-12-25：排行榜左右分栏时由排行榜给图高、不列组织图例（排行里的色点即图例），鼠标停在排行某组织上时突出该组织；首页背景选深色或大屏时为深色 -->
  <div class="trend" :class="{ big, dark }">
    <div class="trend-head">
      <span class="trend-title">
        {{ title }}
        <el-radio-group v-model="mode" size="small" class="mode" @change="onMode">
          <el-radio-button value="cum">{{ t("dashboard.trend.mode.cum") }}</el-radio-button>
          <el-radio-button value="bar">{{ t("dashboard.trend.mode.bar") }}</el-radio-button>
        </el-radio-group>
        <span v-if="cum" class="muted note">{{ t("dashboard.trend.cumNote") }}</span>
      </span>
      <div class="legend">
        <template v-if="!hideLegend">
          <span v-for="s in legend" :key="s.code" class="lg"><i class="sw" :class="{ ln: cum }" :style="{ background: s.color }" />{{ s.name }}</span>
        </template>
        <span v-if="prevPts" class="lg"><i class="sw line" />{{ prevName }}</span>
      </div>
    </div>
    <div ref="box" class="plot" @mouseleave="hover = -1">
      <svg v-if="w > 0" :width="w" :height="H" role="img" :aria-label="cum ? t('dashboard.trend.cumAria') : t('dashboard.trend.aria')">
        <!-- 网格与纵轴刻度 -->
        <g v-for="g in grid" :key="g.v">
          <line :x1="ML" :x2="w - MR" :y1="g.y" :y2="g.y" class="grid" :class="{ base: g.v === 0 }" />
          <text :x="ML - 6" :y="g.y + 4" text-anchor="end" class="axis ya">{{ short(g.v) }}</text>
        </g>
        <!-- 悬停列底色（新增）/ 十字竖线（每日累计） -->
        <rect v-if="hover >= 0 && !cum" :x="x(hover) - step / 2" :y="MT" :width="step" :height="ph" class="hov" />
        <line v-if="hover >= 0 && cum" :x1="x(hover)" :x2="x(hover)" :y1="MT" :y2="MT + ph" class="cross" />
        <template v-if="!cum">
          <!-- 堆叠柱：段间留 2px 白缝，顶端圆角 -->
          <g v-for="(b, i) in bars" :key="i">
            <path v-for="seg in b" :key="seg.code" :d="seg.d" :fill="seg.color" :opacity="dim(seg.code)" />
          </g>
        </template>
        <!-- 上期同期（新增：合计；每日累计：只看一个组织时该组织的累计） -->
        <polyline v-if="prevPts" :points="prevPts" class="prev" />
        <template v-if="!cum">
          <template v-for="(p, i) in prevDots" :key="'p' + i"><circle v-if="p.v > 0" :cx="p.x" :cy="p.y" r="3" class="prev-dot" /></template>
        </template>
        <template v-else>
          <!-- 各组织累计折线：2px，颜色按组织固定；只有一格时画点 -->
          <polyline v-for="l in lines" :key="l.code" :points="l.pts" class="cum-line" :class="{ hl: highlight === l.code }" :stroke="l.color"
            :opacity="dim(l.code)" />
          <template v-if="n === 1">
            <circle v-for="l in lines" :key="'o' + l.code" :cx="x(0)" :cy="y(l.cum[0])" r="4" :fill="l.color" :opacity="dim(l.code)" class="dot" />
          </template>
          <template v-if="hover >= 0">
            <circle v-for="l in lines" :key="'h' + l.code" :cx="x(hover)" :cy="y(l.cum[hover])" r="4.5" :fill="l.color" :opacity="dim(l.code)" class="dot" />
          </template>
        </template>
        <!-- 横轴标签（格子密时隔几个显示一个） -->
        <text v-for="(lb, i) in ready ? data.labels : []" v-show="showTick(i)" :key="'x' + i" :x="x(i)" :y="H - 6"
          :text-anchor="i === n - 1 && step < 30 ? 'end' : 'middle'" class="axis">{{ lb }}</text>
        <!-- 悬停命中区（整列） -->
        <rect v-for="i in n" :key="'h' + i" :x="x(i - 1) - step / 2" :y="MT" :width="step" :height="ph" fill="transparent"
          @mouseenter="hover = i - 1" />
      </svg>
      <div v-if="tip" class="tip" :style="tip.style">
        <div class="tip-t">{{ tip.label }}</div>
        <div v-for="r in tip.rows" :key="r.code" class="tip-r">
          <i class="sw" :style="{ background: r.color }" />{{ r.name }}
          <b>{{ num(r.v) }}<small v-if="cum" class="inc">{{ t("dashboard.trend.inc", { n: num(r.inc) }) }}</small></b>
        </div>
        <div class="tip-r sum">{{ t("dashboard.trend.total") }}<b>{{ num(tip.total) }}</b></div>
        <div v-if="tip.prev !== null" class="tip-r muted">{{ prevName }}<b>{{ num(tip.prev) }}</b></div>
      </div>
      <div v-if="data && !hasAny" class="empty muted">{{ t("dashboard.rank.empty") }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "@/api";

const props = defineProps<{
  period: string;
  factoryCode: string | null;
  codes: string[];
  big?: boolean;
  /** 深色（首页背景选深色或大屏） */
  dark?: boolean;
  /** 图高（px，含横轴）；不给时普通 220、大屏 300 */
  height?: number;
  /** 不列组织图例（上期虚线的说明照常显示） */
  hideLegend?: boolean;
  /** 突出的组织：其余组织的线、柱变淡 */
  highlight?: string | null;
}>();
/** 组织配色（编码 → 颜色）有变化时通知，排行榜据此给组织标色点 */
const emit = defineEmits<{ colors: [map: Record<string, string>] }>();
/** 口径固定按分配（与排行榜相同）；接口另支持 gen，首页不用 */
const BASIS = "alloc";
const { t } = useI18n();
/** 看法：cum 每日累计（默认）/ bar 新增；选过的记在本机 */
const KEY_MODE = "sn.dashboard.trendMode";
const mode = ref<"cum" | "bar">(localStorage.getItem(KEY_MODE) === "bar" ? "bar" : "cum");
const cum = computed(() => mode.value === "cum");
function onMode() {
  localStorage.setItem(KEY_MODE, mode.value);
}

/** 分类色按固定顺序给到组织（按全部组织编码排序后的位置），不随名次、时段变；第 9 个起为灰色 */
const PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const OTHER = "#94a3b8";
/** 左边距放得下纵轴刻度标签：按标签实际渲染的宽度量（英文、越南文的「×10k」比「万」宽），至少 48（中文时不变） */
const yLabelW = ref(0);
const ML = computed(() => Math.max(48, Math.ceil(yLabelW.value) + 10));
const MR = 12;
const MT = 10;
const MB = 24;

const data = ref<any>(null);
const box = ref<HTMLElement | null>(null);
const w = ref(0);
const hover = ref(-1);
const H = computed(() => props.height ?? (props.big ? 300 : 220));
const ph = computed(() => H.value - MT - MB);

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
const short = (v: number) => (v >= 10000 ? `${+(v / 10000).toFixed(1)}${t("dashboard.trend.wan")}` : v.toLocaleString());
const prevLabel = computed(() => t(`dashboard.rank.prev.${props.period}`));
/** 数据是否与当前看法一致（切换看法时旧数据先不画，避免按月的格配上按日的标题） */
const ready = computed(() => !!data.value && !!data.value.cum === cum.value);
const title = computed(() => {
  // 每日累计时本年也按日（unit.month 即「日」）
  const unit = t(`dashboard.trend.unit.${cum.value && props.period === "year" ? "month" : props.period}`);
  return t(cum.value ? "dashboard.trend.alloc.cumTitle" : "dashboard.trend.alloc.title", { unit });
});
/** 上期对照：新增时为上期同期合计；每日累计只在只看一个组织时显示（全部组织时合计与单个组织量级不同，不放在一起） */
const showPrev = computed(() => !cum.value || series.value.length === 1);
const prevName = computed(() => (cum.value ? t("dashboard.trend.prevCum", { prev: prevLabel.value }) : t("dashboard.trend.prev", { prev: prevLabel.value })));
const prevArr = computed<number[]>(() => (!ready.value || !showPrev.value ? [] : (cum.value ? data.value.prev_cum : data.value.prev) || []));

const colorOf = computed(() => {
  // 按全部生产组织的编码顺序配色（后端给 codes），不随时段里有哪些组织、名次变化
  const all = [...new Set([...(data.value?.codes || []), ...props.codes, ...((data.value?.series || []) as any[]).map((s) => s.factory_code)])]
    .filter(Boolean)
    .sort();
  const m: Record<string, string> = { "": OTHER }; // 取不到组织的（极少见）为灰色
  all.forEach((c, i) => (m[c] = PALETTE[i] || OTHER));
  return m;
});
// 按内容比较：配色对象每次重算都是新的，内容不变时不通知
watch(() => JSON.stringify(colorOf.value), () => emit("colors", colorOf.value), { immediate: true });
/** 有突出的组织时，其余组织的线、柱、点变淡 */
const dim = (code: string) => (props.highlight && props.highlight !== code ? 0.16 : 1);
const series = computed<any[]>(() => (ready.value ? data.value?.series || [] : []));
const legend = computed(() => series.value.map((s) => ({ code: s.factory_code, name: s.factory_name, color: colorOf.value[s.factory_code] })));
const n = computed(() => (ready.value ? data.value?.labels || [] : []).length);
const hasAny = computed(() => (data.value?.totals || []).some((v: number) => v > 0) || prevArr.value.some((v: number) => v > 0));
const step = computed(() => (n.value ? (w.value - ML.value - MR) / n.value : 0));
const every = computed(() => Math.max(1, Math.ceil(40 / Math.max(1, step.value))));
const x = (i: number) => ML.value + step.value * (i + 0.5);
/** 横轴标签：每隔 every 个显示一个，最后一格总显示；离最后一格太近的那个让位，免得重叠（本年按日累计时格子很密）。
 *  格子窄（< 30px）时最后一格的标签靠右对齐、向左占满一个标签宽，前一个标签要让得更远 */
const showTick = (i: number) => i === n.value - 1 || (i % every.value === 0 && n.value - 1 - i >= every.value * (step.value < 30 ? 1.6 : 0.8));

/** 纵轴上限取「好看」的整数：1、2、2.5、5 × 10^k */
const yMax = computed(() => {
  // 新增：堆叠后的合计；每日累计：各组织累计的最大值（折线不堆叠）
  const tops = cum.value ? series.value.map((s) => s.cum[s.cum.length - 1] || 0) : ready.value ? data.value.totals : [];
  const m = Math.max(1, ...tops, ...prevArr.value);
  const p = 10 ** Math.floor(Math.log10(m));
  for (const f of [1, 2, 2.5, 5, 10]) if (f * p >= m) return f * p;
  return 10 * p;
});
const y = (v: number) => MT + ph.value - (v / yMax.value) * ph.value;
const grid = computed(() => [0, 0.25, 0.5, 0.75, 1].map((f) => ({ v: Math.round(yMax.value * f), y: y(yMax.value * f) })));
/** 纵轴刻度标签的文字、语言或大屏字号变了，等页面更新后重量一次标签宽度 */
watch(
  () => [grid.value.map((g) => short(g.v)).join("|"), props.big, w.value > 0],
  () => {
    const els = box.value?.querySelectorAll<SVGTextElement>("text.ya") || [];
    yLabelW.value = Math.max(0, ...Array.from(els, (el) => el.getComputedTextLength()));
  },
  { flush: "post" },
);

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
const prevDots = computed(() => prevArr.value.map((v: number, i: number) => ({ x: x(i), y: y(v), v })));
const prevPts = computed(() => (prevArr.value.some((v: number) => v > 0) ? prevDots.value.map((p: any) => `${p.x},${p.y}`).join(" ") : ""));
/** 每日累计的折线 */
const lines = computed(() =>
  series.value.map((s) => ({
    code: s.factory_code,
    color: colorOf.value[s.factory_code],
    cum: s.cum as number[],
    pts: (s.cum as number[]).map((v, i) => `${x(i)},${y(v)}`).join(" "),
  })),
);

const tip = computed(() => {
  const i = hover.value;
  if (i < 0 || !ready.value) return null;
  // 新增：当格有数的组织；每日累计：到当格已有累计的组织，累计多的在前，附当格新增
  const rows = series.value
    .filter((s) => (cum.value ? s.cum[i] : s.values[i]) > 0)
    .map((s) => ({ code: s.factory_code, name: s.factory_name, color: colorOf.value[s.factory_code], v: cum.value ? s.cum[i] : s.values[i], inc: s.values[i] }))
    .sort((a, b) => (cum.value ? b.v - a.v : 0));
  const left = x(i) > w.value * 0.6;
  return {
    label: data.value.labels[i],
    rows,
    total: cum.value ? data.value.totals_cum[i] : data.value.totals[i],
    prev: showPrev.value ? prevArr.value[i] ?? 0 : null,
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
  data.value = await api.dashboardTrend({ period: props.period, factory_code: props.factoryCode, basis: BASIS, cum: cum.value ? 1 : undefined });
}
watch(() => [props.period, props.factoryCode, mode.value], load, { immediate: true });
defineExpose({ load });
</script>

<style scoped>
.trend { margin-top: 18px; }
.trend-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 6px 16px; margin-bottom: 6px; }
.trend-title { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; font-weight: 600; font-size: 13px; }
.trend-title .note { font-weight: 400; font-size: 12px; }
.sw.ln { height: 2px; width: 14px; border-radius: 1px; }
.cross { stroke: #94a3b8; stroke-width: 1; }
.cum-line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.cum-line.hl { stroke-width: 3; }
.dot { stroke: #fff; stroke-width: 2; pointer-events: none; }
.inc { margin-left: 6px; font-weight: 400; color: #64748b; }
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
/* 深色（首页背景选深色或大屏；底色、文字与 Element Plus 组件的配色由首页一层统一换，见 Dashboard.vue）：这里只改图里写死的浅色 */
.dark .grid { stroke: #1e293b; }
.dark .grid.base { stroke: #475569; }
.dark .axis { fill: #94a3b8; }
.dark .hov { fill: #1e293b; }
.dark .prev { stroke: #94a3b8; }
.dark .prev-dot { fill: #94a3b8; stroke: #111a2e; }
.dark .sw.line { border-top-color: #94a3b8; }
.dark .dot { stroke: #111a2e; }
.dark .inc { color: #94a3b8; }
.dark .tip { background: #0f172a; border-color: #334155; box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45); }
</style>
