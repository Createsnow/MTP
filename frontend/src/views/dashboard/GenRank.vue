<template>
  <!-- 首页「SN 生成排行榜」：给管理层看各生产组织、各 PI 的 SN 生成数（只读）。口径见后端 dashboard/services/rank.py；
       口径可切换：按分配（分配后才算，默认）/ 按生成 -->
  <div class="surface rank" :class="{ big }">
    <div class="surface__title">
      <span class="rank-title">
        <el-icon class="trophy"><Trophy /></el-icon>{{ t("dashboard.rank.title") }}
        <HelpTip :content="L('help')" />
      </span>
      <span class="rank-tools">
        <el-tooltip :content="t('dashboard.rank.basisTip')" placement="top">
          <el-radio-group v-model="basis" size="small" @change="onBasis">
            <el-radio-button v-for="b in BASES" :key="b" :value="b">{{ t(`dashboard.rank.basis.${b}`) }}</el-radio-button>
          </el-radio-group>
        </el-tooltip>
        <el-radio-group v-model="period" size="small" @change="onPeriod">
          <el-radio-button v-for="p in PERIODS" :key="p" :value="p">{{ t(`dashboard.rank.period.${p}`) }}</el-radio-button>
        </el-radio-group>
        <template v-if="!big">
          <el-button size="small" :icon="Download" :loading="exporting" @click="doExport">{{ t("common.export") }}</el-button>
          <el-button v-if="store.isSuperAdmin" size="small" :icon="Aim" @click="targetRef?.open()">{{ t("dashboard.target.btn") }}</el-button>
          <el-button size="small" type="primary" plain :icon="FullScreen" @click="emit('big', true)">{{ t("dashboard.big.enter") }}</el-button>
        </template>
        <el-button v-else size="small" :icon="Close" @click="emit('big', false)">{{ t("dashboard.big.exit") }}</el-button>
      </span>
    </div>

    <div class="rank-sum">
      <div v-for="s in sums" :key="s.key" class="rank-sum__item">
        <div class="v num">{{ num(s.value) }}</div>
        <div class="l">
          {{ s.label }}
          <span v-if="s.chg" class="chg" :class="s.chg.cls" :title="t('dashboard.rank.chgTip', { prev: prevLabel })">{{ s.chg.text }}</span>
          <span v-if="s.yoy" class="chg" :class="s.yoy.cls" :title="t('dashboard.rank.yoyTip')">{{ s.yoy.text }}</span>
        </div>
      </div>
      <div v-if="data?.summary?.target" class="rank-sum__item goal">
        <div class="goal-line">
          <span class="v num" :class="goalCls(data.summary.achieve, data.summary.elapsed)">{{ data.summary.achieve }}%</span>
          <span class="muted">{{ t("dashboard.rank.goalOf", { n: num(data.summary.target) }) }}</span>
        </div>
        <div class="goal-bar" :title="t('dashboard.rank.elapsed', { p: data.summary.elapsed })">
          <i :class="goalCls(data.summary.achieve, data.summary.elapsed)" :style="{ width: `${Math.min(100, data.summary.achieve)}%` }" />
          <b :style="{ left: `${Math.min(100, data.summary.elapsed || 0)}%` }" />
        </div>
        <div class="l">{{ t("dashboard.rank.achieve") }} · {{ t("dashboard.rank.elapsed", { p: data.summary.elapsed }) }}</div>
      </div>
      <div class="rank-sum__since muted">
        <div v-if="data?.start">{{ t("dashboard.rank.since", { time: fmt(data.start, false), tz: tzLabel(data.tz_offset_min) }) }}</div>
        <div v-if="data?.prev_start && !big">{{ t("dashboard.rank.compare", { prev: prevLabel, from: fmt(data.prev_start), to: fmt(data.prev_end) }) }}</div>
        <div v-if="data?.ly_start && showYoy && !big">{{ t("dashboard.rank.compareYoy", { from: fmt(data.ly_start), to: fmt(data.ly_end) }) }}</div>
      </div>
    </div>

    <el-row :gutter="20" v-loading="loading">
      <el-col :md="12" :xs="24">
        <div class="rank-sub">
          <span>{{ t("dashboard.rank.byOrg") }}</span>
          <span class="muted">{{ t("dashboard.rank.orgHint") }}</span>
        </div>
        <el-empty v-if="!orgs.length" :image-size="60" :description="L('empty')" />
        <div v-for="o in orgs" :key="o.factory_code" class="org-row" :class="{ on: picked === o.factory_code, top: o.rank <= 3 }"
          role="button" tabindex="0" @click="pick(o.factory_code)" @keydown.enter="pick(o.factory_code)">
          <span class="medal" :class="`m${o.rank}`">{{ o.rank }}</span>
          <div class="org-main">
            <div class="org-line">
              <span class="org-name" :title="o.factory_code">{{ o.factory_name }}</span>
              <span class="org-right">
                <span v-if="chg(o.qty, o.prev_qty, o.change)" class="chg" :class="chg(o.qty, o.prev_qty, o.change)!.cls"
                  :title="t('dashboard.rank.prevQty', { prev: prevLabel, n: num(o.prev_qty) })">{{ chg(o.qty, o.prev_qty, o.change)!.text }}</span>
                <span v-if="showYoy && chg(o.qty, o.ly_qty, o.yoy, LY_NONE, YOY)" class="chg" :class="chg(o.qty, o.ly_qty, o.yoy, LY_NONE, YOY)!.cls"
                  :title="t('dashboard.rank.lyQty', { n: num(o.ly_qty) })">{{ chg(o.qty, o.ly_qty, o.yoy, LY_NONE, YOY)!.text }}</span>
                <span class="org-qty num">{{ num(o.qty) }}</span>
              </span>
            </div>
            <div class="bar"><i :style="{ width: barWidth(o.qty) }" /></div>
            <div class="org-meta muted">
              {{ L("orgMeta", { share: o.share, pis: num(o.pis), piShare: o.pi_share, jobs: num(o.jobs) }) }}
              <template v-if="o.last_at"> · {{ t("dashboard.rank.lastAt", { time: fmt(o.last_at) }) }}</template>
            </div>
            <div v-if="o.target" class="org-goal">
              <span class="goal-bar sm"><i :class="goalCls(o.achieve, data?.summary?.elapsed)" :style="{ width: `${Math.min(100, o.achieve)}%` }" />
                <b :style="{ left: `${Math.min(100, data?.summary?.elapsed || 0)}%` }" /></span>
              <span class="muted">{{ t("dashboard.rank.orgGoal", { n: num(o.target) }) }}</span>
              <span class="num strong" :class="goalCls(o.achieve, data?.summary?.elapsed)">{{ o.achieve }}%</span>
            </div>
          </div>
        </div>
      </el-col>
      <el-col :md="12" :xs="24">
        <div class="rank-sub">
          <span>
            <el-radio-group v-model="side" size="small" class="side">
              <el-radio-button value="pi">{{ t("dashboard.rank.byPi", { n: TOP }) }}</el-radio-button>
              <el-radio-button value="customer">{{ t("dashboard.rank.byCustomer", { n: TOP }) }}</el-radio-button>
            </el-radio-group>
            <span class="muted"> · {{ pickedName || t("dashboard.rank.allOrgs") }}</span>
          </span>
          <el-button v-if="picked" link type="primary" @click="pick(picked)">{{ t("dashboard.rank.showAll") }}</el-button>
        </div>
        <el-table v-if="side === 'customer'" :data="data?.customers || []" size="small" :empty-text="L('empty')">
          <el-table-column :label="t('dashboard.rank.no')" width="48" align="center">
            <template #default="{ row }"><span class="medal sm" :class="`m${row.rank}`">{{ row.rank }}</span></template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.customer')" min-width="96" show-overflow-tooltip>
            <template #default="{ row }">{{ row.customer_code || t("dashboard.rank.noCustomer") }}</template>
          </el-table-column>
          <el-table-column :label="t('common.factory')" min-width="90" show-overflow-tooltip>
            <template #default="{ row }">{{ row.orgs.map((x: any) => x.factory_name).join("、") }}</template>
          </el-table-column>
          <el-table-column :label="L('qty')" align="right" width="80">
            <template #default="{ row }"><span class="num strong">{{ num(row.qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.share')" align="right" width="64">
            <template #default="{ row }"><span class="num">{{ picked ? row.org_share : row.share }}%</span></template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.piCount')" align="right" width="56">
            <template #default="{ row }"><span class="num">{{ num(row.pis) }}</span></template>
          </el-table-column>
        </el-table>
        <el-table v-else :data="data?.pis || []" size="small" :empty-text="L('empty')">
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
          <el-table-column :label="L('qty')" align="right" width="80">
            <template #default="{ row }"><span class="num strong">{{ num(row.qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('dashboard.rank.share')" align="right" width="64">
            <template #default="{ row }"><span class="num">{{ row.share }}%</span></template>
          </el-table-column>
          <el-table-column v-if="picked" :label="t('dashboard.rank.orgShare')" align="right" width="76">
            <template #default="{ row }"><span class="num strong">{{ row.org_share }}%</span></template>
          </el-table-column>
          <el-table-column :label="L('last')" width="100">
            <!-- 只显示 月-日 时:分，完整时间放在悬停提示里 -->
            <template #default="{ row }"><span :title="fmt(row.last_at)">{{ shortTime(row.last_at) }}</span></template>
          </el-table-column>
        </el-table>
        <div v-if="side === 'pi' && (data?.pi_total || 0) > TOP" class="muted more">{{ t("dashboard.rank.piMore", { n: num(data?.pi_total) }) }}</div>
        <div v-if="side === 'customer' && (data?.customer_total || 0) > TOP" class="muted more">
          {{ t("dashboard.rank.customerMore", { n: num(data?.customer_total) }) }}
        </div>
      </el-col>
    </el-row>

    <GenTrend ref="trendRef" :period="period" :basis="basis" :factory-code="picked" :codes="orgs.map((o) => o.factory_code)" :big="big" />
    <GenTargetDialog v-if="store.isSuperAdmin" ref="targetRef" @saved="fetchRank(false)" />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { Aim, Close, Download, FullScreen, Trophy } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { api, urls } from "@/api";
import { downloadWithToken } from "@/utils/download";
import { useAuthStore } from "@/stores/auth";
import { useTime } from "@/composables/useTime";
import { tzLabel } from "@/utils/time";
import HelpTip from "@/components/HelpTip.vue";
import GenTrend from "@/views/dashboard/GenTrend.vue";
import GenTargetDialog from "@/views/dashboard/GenTargetDialog.vue";

const PERIODS = ["today", "week", "month", "year"] as const;
/** 口径：按分配（分配后才算，默认）/ 按生成；选过的记在本机 */
const BASES = ["alloc", "gen"] as const;
const KEY_BASIS = "sn.dashboard.rankBasis";
const TOP = 10;
/** 选过的时段记在本机，下次打开首页沿用；默认本月 */
const KEY = "sn.dashboard.rankPeriod";
/** 大屏模式下时段自动轮换的间隔 */
const ROTATE_MS = 30_000;

const props = defineProps<{ big?: boolean }>();
const emit = defineEmits<{ big: [on: boolean] }>();

const { t, te } = useI18n();
const router = useRouter();
const store = useAuthStore();
const { fmt } = useTime();

const saved = localStorage.getItem(KEY);
const period = ref<string>(PERIODS.includes(saved as any) ? (saved as string) : "month");
const savedBasis = localStorage.getItem(KEY_BASIS);
const basis = ref<string>(BASES.includes(savedBasis as any) ? (savedBasis as string) : "alloc");
/** 随口径变的词条：按分配时取 dashboard.rank.alloc.*（有的话），否则取 dashboard.rank.* */
function L(key: string, args?: Record<string, unknown>) {
  const k = basis.value === "alloc" && te(`dashboard.rank.alloc.${key}`) ? `dashboard.rank.alloc.${key}` : `dashboard.rank.${key}`;
  return args ? t(k, args) : t(k);
}
const picked = ref<string | null>(null);
const data = ref<any>(null);
const loading = ref(false);
const exporting = ref(false);
const side = ref<"pi" | "customer">("pi");
const trendRef = ref<InstanceType<typeof GenTrend> | null>(null);
const targetRef = ref<InstanceType<typeof GenTargetDialog> | null>(null);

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
const LY_NONE = "dashboard.rank.lyNone";
const YOY = "dashboard.rank.yoy";
/** 本年的「上期」就是去年同期，同比与环比相同，只显示一个 */
const showYoy = computed(() => (data.value?.period || period.value) !== "year");
/** 目标达成：不低于时间进度为绿，落后时间进度橙，落后一半以上红 */
function goalCls(achieve: number | null | undefined, elapsed: number | null | undefined) {
  const a = achieve ?? 0;
  const e = elapsed ?? 100;
  return a >= e ? "g-ok" : a >= e / 2 ? "g-warn" : "g-bad";
}
/** 环比标记：上期为 0 时本期有数显示「新增」，都为 0 不显示 */
function chg(cur: number, prev: number, change: number | null | undefined, none = "dashboard.rank.new", tag = "dashboard.rank.mom") {
  if (change === null || change === undefined) return cur > 0 && !prev ? { text: t(none), cls: "up" } : null;
  if (change === 0) return { text: `${t(tag)} 0%`, cls: "flat" };
  return { text: `${t(tag)} ${change > 0 ? "↑" : "↓"} ${Math.abs(change)}%`, cls: change > 0 ? "up" : "down" };
}
const sums = computed(() => {
  const s = data.value?.summary || {};
  return [
    { key: "qty", label: L("sumQty"), value: s.qty, chg: chg(s.qty, s.prev_qty, s.qty_change), yoy: showYoy.value ? chg(s.qty, s.ly_qty, s.qty_yoy, LY_NONE, YOY) : null },
    { key: "pis", label: t("dashboard.rank.sumPis"), value: s.pis, chg: chg(s.pis, s.prev_pis, s.pis_change), yoy: showYoy.value ? chg(s.pis, s.ly_pis, s.pis_yoy, LY_NONE, YOY) : null },
    { key: "customers", label: t("dashboard.rank.sumCustomers"), value: s.customers, chg: null, yoy: null },
    { key: "jobs", label: L("sumJobs"), value: s.jobs, chg: null, yoy: null },
    { key: "orgs", label: t("dashboard.rank.sumOrgs"), value: s.orgs, chg: null, yoy: null },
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
    data.value = await api.dashboardRank({ period: period.value, factory_code: picked.value, basis: basis.value });
    // 选中的组织在本时段没有生成了：回到全部组织
    if (picked.value && !orgs.value.some((o) => o.factory_code === picked.value)) {
      picked.value = null;
      data.value = await api.dashboardRank({ period: period.value, basis: basis.value });
    }
  } finally {
    loading.value = false;
  }
}
function onBasis() {
  localStorage.setItem(KEY_BASIS, basis.value);
  fetchRank(false);
}
function onPeriod() {
  if (!props.big) localStorage.setItem(KEY, period.value);
  fetchRank(false);
}
async function doExport() {
  exporting.value = true;
  try {
    await downloadWithToken(urls.rankExport({ period: period.value, factory_code: picked.value, basis: basis.value }), "rank.xlsx");
  } catch (e: any) {
    ElMessage.error(e?.message || String(e));
  } finally {
    exporting.value = false;
  }
}

/** 大屏模式：时段按 今日 → 本周 → 本月 → 本年 轮换（不改本机记住的时段），退出时回到原时段 */
let timer: ReturnType<typeof setInterval> | null = null;
let before = period.value;
watch(
  () => props.big,
  (on) => {
    if (timer) clearInterval(timer);
    timer = null;
    if (on) {
      before = period.value;
      timer = setInterval(() => {
        period.value = PERIODS[(PERIODS.indexOf(period.value as any) + 1) % PERIODS.length];
        // 每轮完一遍时段，右侧在 PI / 客户之间切换一次
        if (period.value === PERIODS[0]) side.value = side.value === "pi" ? "customer" : "pi";
        fetchRank(true);
      }, ROTATE_MS);
    } else if (period.value !== before) {
      period.value = before;
      fetchRank(false);
    }
  },
);
onBeforeUnmount(() => timer && clearInterval(timer));
function pick(code: string) {
  picked.value = picked.value === code ? null : code;
  fetchRank(false);
}

defineExpose({ load });
fetchRank(false);
</script>

<style scoped>
.rank-title { display: inline-flex; align-items: center; gap: 6px; }
.rank-tools { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.rank-tools .el-button { margin: 0; }
.side { vertical-align: middle; }
.goal { min-width: 220px; }
.goal-line { display: flex; align-items: baseline; gap: 8px; }
.goal-bar { position: relative; display: block; height: 8px; border-radius: 4px; background: #e2e8f0; margin: 4px 0; }
.goal-bar i { display: block; height: 100%; border-radius: 4px; }
.goal-bar b { position: absolute; top: -3px; width: 2px; height: 14px; background: #0f172a; border-radius: 1px; transform: translateX(-1px); }
.goal-bar.sm { flex: 1; height: 6px; margin: 0; max-width: 200px; }
.goal-bar.sm b { top: -3px; height: 12px; }
.goal-bar i.g-ok { background: #16a34a; }
.goal-bar i.g-warn { background: #f59e0b; }
.goal-bar i.g-bad { background: #dc2626; }
.v.g-ok, .strong.g-ok { color: #15803d; }
.v.g-warn, .strong.g-warn { color: #b45309; }
.v.g-bad, .strong.g-bad { color: #b91c1c; }
.org-goal { display: flex; align-items: center; gap: 8px; font-size: 12px; margin-top: 2px; }
.big .rank-sum__item .v { font-size: 30px; }
.big .rank-sum__item .l, .big .org-meta, .big .org-goal { font-size: 14px; }
.big .org-name { font-size: 17px; }
.big .org-qty { font-size: 20px; }
.big .chg { font-size: 14px; line-height: 22px; }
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
