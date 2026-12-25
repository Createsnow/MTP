<template>
  <div class="page" :class="{ 'theme-dark': dark }">
    <!-- 页头「刷新」按钮由 usePageRefresh 提供；页面在前台时每 60 秒自动刷新。
         背景颜色可选浅色 / 深色（深色同大屏配色），记在本机 -->
    <PageHead :title="t('dashboard.title', { name: store.profile?.name || '' })" :desc="scopeDesc">
      <el-radio-group v-model="theme" :aria-label="t('dashboard.theme.label')" @change="onTheme">
        <el-radio-button value="light"><el-icon class="theme-ic"><Sunny /></el-icon>{{ t("dashboard.theme.light") }}</el-radio-button>
        <el-radio-button value="dark"><el-icon class="theme-ic"><Moon /></el-icon>{{ t("dashboard.theme.dark") }}</el-radio-button>
      </el-radio-group>
    </PageHead>

    <!-- 有异常时页头下方一行提醒（全部正常时不显示）：各项可点跳到对应页面，「查看」滚到页面底部的异常与待处理 -->
    <div v-if="alarmOn.length" class="alarm-bar">
      <el-icon class="alarm-bar__icon"><WarningFilled /></el-icon>
      <span class="alarm-bar__title">{{ t("dashboard.ov.alarmBar", { n: alarmOn.length }) }}</span>
      <span v-for="k in alarmOn" :key="k.key" class="alarm-bar__item" :class="{ link: !!k.to }" @click="go(k.to)">
        {{ k.label }} <b class="num">{{ num(k.value) }}</b>
      </span>
      <el-button link type="danger" class="alarm-bar__more" @click="toAlarm">{{ t("dashboard.ov.toAlarm") }}</el-button>
    </div>

    <!-- 概览（2026-12-25）：只看业务层面，已分配 = 已交付业务方（不分 MES 是否收到）。
         上排左「SN 总量」（当前，各带今日变化），右「今日作业」（较昨日同一时段）；下面近 7 天每日生成与分配；
         可点的数字跳到对应页面 -->
    <div class="ov-card">
      <div class="ov-top">
        <div class="ov-g">
          <div class="ov-h">
            <span class="ov-t">{{ t("dashboard.ov.totals") }}</span><span class="muted ov-sub">{{ t("dashboard.ov.now") }}</span><HelpTip :content="t('dashboard.ov.help')" />
          </div>
          <div class="ov-row">
            <div v-for="k in totalKpis" :key="k.key" class="ov-n" :class="{ link: !!k.to }" @click="go(k.to)">
              <div class="l">{{ k.label }}</div>
              <div class="v num">{{ num(k.value) }}</div>
              <div class="s num">{{ t("dashboard.ov.pisBills", { pis: num(k.pis), bills: num(k.bills) }) }}</div>
              <div class="chg">
                <span v-for="c in k.chg" :key="c.kind" class="chip num"><i :class="c.kind" />{{ c.text }}</span>
              </div>
            </div>
          </div>
        </div>
        <div class="ov-g sep">
          <div class="ov-h">
            <span class="ov-t">{{ t("dashboard.today") }}</span><span class="muted ov-sub">{{ t("dashboard.todaySince", { time: fmt(data?.today_start, false), tz: tzLabel(data?.tz_offset_min) }) }}</span>
          </div>
          <div class="ov-row">
            <div v-for="r in todayMain" :key="r.key" class="ov-n">
              <div class="l"><i :class="r.kind" />{{ r.label }}</div>
              <div class="v num">{{ num(r.qty) }}</div>
              <div class="s num">{{ t("dashboard.ov.pisBills", { pis: num(r.pis), bills: num(r.bills) }) }}</div>
              <div class="dl">
                <template v-if="r.delta"><span class="delta num">{{ r.delta }}</span><span class="muted">{{ t("dashboard.ov.vsPrev") }}</span></template>
                <span v-else class="muted">{{ t("dashboard.ov.noPrev") }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <DailyFlow :dark="dark" :days="data?.daily7?.days || []" :gen="data?.daily7?.SN_GENERATE || []" :alloc="data?.daily7?.SN_ALLOCATE || []" />
      <div class="ov-foot muted">
        <span>{{ t("dashboard.ov.xferToday") }} <b class="num">{{ num(xfer.qty) }}</b>{{ t("dashboard.ov.prevParen", { n: num(xfer.prev) }) }}</span>
        <span v-for="k in footKpis" :key="k.key" :class="{ link: !!k.to }" @click="go(k.to)">{{ k.label }} <b class="num">{{ num(k.value) }}</b></span>
      </div>
    </div>

    <!-- 管理看板：排行榜 + 各组织状况；「大屏」时整块全屏、深色、字号放大、时段自动轮换（可暂停） -->
    <div ref="boardRef" class="board" :class="{ big }">
      <div v-if="big" class="board-head">
        <span class="board-name">{{ t("dashboard.big.title") }}</span>
        <span class="num board-clock">{{ clock }}</span>
      </div>
      <GenRank ref="rankRef" :big="big" :dark="dark || big" @big="setBig" />
      <OrgStatus ref="statusRef" :big="big" :dark="dark || big" />
    </div>

    <!-- 最近生成任务：没有时不显示 -->
    <div v-if="store.canAct && data?.recent_jobs?.length" class="surface">
      <div class="surface__title">{{ t("dashboard.recentJobs") }}</div>
      <el-table :data="data.recent_jobs" size="small">
        <el-table-column prop="gen_batch" :label="t('dashboard.genBatch')" min-width="200" show-overflow-tooltip />
        <el-table-column label="PI" min-width="130">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push({ path: '/generate', query: { pi: row.pi_no } })">{{ row.pi_no }}</el-button>
          </template>
        </el-table-column>
        <el-table-column :label="t('dashboard.progress')" width="220">
          <template #default="{ row }">
            <el-progress :percentage="row.qty ? Math.round((row.done_qty * 100) / row.qty) : 0"
              :status="row.status === 'SUCCESS' ? 'success' : row.status === 'FAILED' ? 'exception' : row.status === 'RUNNING' ? undefined : 'warning'" />
          </template>
        </el-table-column>
        <el-table-column :label="t('common.status')" width="100">
          <template #default="{ row }">{{ t(`dashboard.jobStatus.${row.status}`) }}</template>
        </el-table-column>
        <el-table-column :label="t('common.qty')" align="right" width="80">
          <template #default="{ row }"><span class="num">{{ num(row.qty) }}</span></template>
        </el-table-column>
        <el-table-column prop="created_by" :label="t('common.operator')" width="100" />
        <el-table-column :label="t('common.time')" width="150">
          <template #default="{ row }">{{ fmt(row.created_at) }}</template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 异常与待处理（放在页面最下方）：各项异常数（为 0 的灰显），推送失败与超时未回执、交付告警的明细按页签切换 -->
    <div ref="alarmRef" class="surface alarm" :class="{ bad: alarmOn.length }">
      <div class="surface__title">
        <span class="alarm-title">
          {{ t("dashboard.ov.alarmTitle") }}
          <span v-if="alarmOn.length" class="ov-badge num">{{ alarmOn.length }}</span>
        </span>
        <el-button v-if="store.canAct && (failures.length || dAlerts.length)" link type="primary"
          @click="router.push({ path: '/query', query: { tab: pendTab === 'alerts' ? 'alerts' : 'delivery' } })">
          {{ t("dashboard.toBatches") }}
        </el-button>
      </div>
      <div class="alarm-kpis">
        <span v-if="!alarmOn.length" class="ov-ok"><el-icon><CircleCheckFilled /></el-icon>{{ t("dashboard.ov.allOk") }}</span>
        <span v-for="k in alarmKpis" :key="k.key" class="ov-chip" :class="{ on: (k.value || 0) > 0, link: !!k.to }" @click="go(k.to)">
          {{ k.label }}<b class="num">{{ num(k.value) }}</b>
        </span>
      </div>
      <template v-if="store.canAct && (failures.length || dAlerts.length)">
        <el-tabs v-model="pendTab" class="pend-tabs">
          <el-tab-pane name="failures">
            <template #label>{{ t("dashboard.recentFailures") }}<span class="cnt num">{{ failures.length }}</span></template>
            <el-table :data="failures" size="small" :empty-text="t('common.empty')">
              <el-table-column :label="t('common.batchNo')" min-width="200">
                <template #default="{ row }">
                  <el-button link type="primary" class="sn-mono" @click="openBatch(row.batch_no)">{{ row.batch_no }}</el-button>
                </template>
              </el-table-column>
              <el-table-column :label="t('dashboard.batchKind')" width="120">
                <template #default="{ row }">{{ batchSourceLabel(row.source) }} · {{ batchTypeLabel(row.batch_type) }}</template>
              </el-table-column>
              <el-table-column prop="factory_code" :label="t('common.factory')" min-width="110" show-overflow-tooltip />
              <el-table-column prop="pi_no" label="PI" min-width="120" show-overflow-tooltip />
              <el-table-column :label="t('common.qty')" align="right" width="70">
                <template #default="{ row }"><span class="num">{{ row.qty }}</span></template>
              </el-table-column>
              <el-table-column :label="t('common.status')" width="110">
                <template #default="{ row }">
                  <el-tag size="small" :type="BATCH_RESULT_TYPE[row.result] || 'warning'">{{ batchResultLabel(row.result) }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column :label="t('dashboard.failReason')" min-width="200" show-overflow-tooltip>
                <template #default="{ row }">{{ row.fail_reason || (row.source === 'PULL' ? t("dashboard.pullNoReceipt") : "—") }}</template>
              </el-table-column>
              <el-table-column :label="t('common.time')" width="150">
                <template #default="{ row }">{{ fmt(row.last_push_at || row.pulled_at || row.created_at) }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
          <el-tab-pane name="alerts">
            <template #label>{{ t("dashboard.deliveryAlerts") }}<span class="cnt num">{{ dAlerts.length }}</span></template>
            <el-table :data="dAlerts" size="small" :empty-text="t('common.empty')">
              <el-table-column :label="t('dashboard.alertType')" width="130">
                <template #default="{ row }"><el-tag size="small" type="danger">{{ t(`dashboard.dalert.${row.alert_type}`) }}</el-tag></template>
              </el-table-column>
              <el-table-column prop="factory_code" :label="t('common.factory')" min-width="110" show-overflow-tooltip />
              <el-table-column :label="t('common.batchNo')" min-width="190">
                <template #default="{ row }">
                  <el-button v-if="row.batch_no" link type="primary" class="sn-mono" @click="openBatch(row.batch_no)">{{ row.batch_no }}</el-button>
                </template>
              </el-table-column>
              <el-table-column :label="t('common.sn')" min-width="170">
                <template #default="{ row }"><span class="sn-mono">{{ row.sn || "—" }}</span></template>
              </el-table-column>
              <el-table-column prop="detail" :label="t('dashboard.alertDetail')" min-width="220" show-overflow-tooltip />
              <el-table-column :label="t('common.time')" width="150">
                <template #default="{ row }">{{ fmt(row.created_at) }}</template>
              </el-table-column>
            </el-table>
          </el-tab-pane>
        </el-tabs>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { api } from "@/api";
import { useAuthStore } from "@/stores/auth";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { BATCH_RESULT_TYPE, batchResultLabel, batchSourceLabel, batchTypeLabel } from "@/constants";
import { tzLabel } from "@/utils/time";
import { CircleCheckFilled, Moon, Sunny, WarningFilled } from "@element-plus/icons-vue";
import HelpTip from "@/components/HelpTip.vue";
import PageHead from "@/components/PageHead.vue";
import GenRank from "@/views/dashboard/GenRank.vue";
import OrgStatus from "@/views/dashboard/OrgStatus.vue";
import DailyFlow from "@/views/dashboard/DailyFlow.vue";

const { t } = useI18n();
const router = useRouter();
const store = useAuthStore();
const { fmt } = useTime();
/** 背景颜色：浅色（默认）/ 深色（同大屏配色），记在本机 */
const KEY_THEME = "sn.dashboard.theme";
const theme = ref<string>(localStorage.getItem(KEY_THEME) === "dark" ? "dark" : "light");
const dark = computed(() => theme.value === "dark");
function onTheme() {
  localStorage.setItem(KEY_THEME, theme.value);
}
const data = ref<any>(null);
const rankRef = ref<InstanceType<typeof GenRank> | null>(null);
const statusRef = ref<InstanceType<typeof OrgStatus> | null>(null);
const boardRef = ref<HTMLElement | null>(null);
const alarmRef = ref<HTMLElement | null>(null);
const big = ref(false);
const clock = ref("");

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
// 统计范围与「数字可能有延迟」一起收进标题旁的问号
const scopeDesc = computed(() => `${store.bound ? t("dashboard.scopeFactory", { f: store.scopeNames }) : t("dashboard.scopeAll")}\n${t("dashboard.delayNote")}`);

type Chg = { kind: "in" | "out"; text: string };
type Kpi = { key: string; label: string; value: number | undefined; to?: string; alarm?: boolean; pis?: number; bills?: number; chg?: Chg[] };
const kpis = computed<Kpi[]>(() => {
  const d = data.value || {};
  const alerts = Object.values(d.delivery_alerts || {}).reduce((a: number, b) => a + Number(b || 0), 0);
  const rows: Kpi[] = [];
  const al = d.alloc || {};
  // SN 总量：只看业务层面（待分配、已分配 = 已交付业务方、累计生成），各给 SN 数、PI 数、单据数与今日变化；
  // 推送、回执等交付过程不在这里
  const gen = num(d.today?.SN_GENERATE);
  const alloc = num(d.today?.SN_ALLOCATE);
  if (al.pending) {
    rows.push({
      key: "pending", label: t("dashboard.ov.pending"), value: al.pending.qty, pis: al.pending.pis, bills: al.pending.bills, to: "/allocate",
      chg: [{ kind: "in", text: t("dashboard.ov.chgGen", { n: gen }) }, { kind: "out", text: t("dashboard.ov.chgAllocOut", { n: alloc }) }],
    });
  }
  rows.push(
    {
      key: "allocated", label: t("dashboard.ov.allocated"), value: al.allocated?.qty, pis: al.allocated?.pis, bills: al.allocated?.bills, to: "/allocate?tab=ALLOCATED",
      chg: [{ kind: "out", text: t("dashboard.ov.chgAllocIn", { n: alloc }) }],
    },
    { key: "suspended", label: t("dashboard.suspended"), value: d.suspended, alarm: true },
    { key: "interrupted", label: t("dashboard.pushInterrupted"), value: d.push_interrupted, alarm: true, to: "/query?tab=delivery" },
    { key: "pull", label: t("dashboard.pullUnconfirmed"), value: d.pull_unconfirmed, alarm: true, to: "/query?tab=delivery" },
    { key: "dalerts", label: t("dashboard.deliveryAlertKpi"), value: alerts, alarm: true, to: "/query?tab=alerts" },
  );
  if (store.canAct) rows.push({ key: "oalerts", label: t("dashboard.orderAlertKpi"), value: d.order_alerts, alarm: true, to: "/orders?tab=alerts" });
  if (store.canAct) rows.push({ key: "running", label: t("dashboard.runningJobs"), value: d.running_jobs, to: "/generate" });
  if (d.total_generated !== null && d.total_generated !== undefined) {
    rows.push({
      key: "total", label: t("dashboard.totalGenerated"), value: d.total_generated, pis: d.total_pb?.pis, bills: d.total_pb?.bills,
      chg: [{ kind: "in", text: t("dashboard.ov.chgGen", { n: gen }) }],
    });
  }
  // 审计员只有 SN 查询（明细页签，可导出）：已分配跳 SN 查询，其他跳转不给
  return store.canAct ? rows : rows.map((r) => (r.to?.startsWith("/query") || r.key === "allocated" ? { ...r, to: "/query" } : { ...r, to: undefined }));
});

/** 分组：SN 总量（待分配、已分配、累计生成）、概览底部（生成中任务）、异常（页面底部；不为 0 的另在页头下方提醒） */
const TOTALS = ["pending", "allocated", "total"];
const FOOT = ["running"];
const totalKpis = computed(() => kpis.value.filter((k) => TOTALS.includes(k.key)));
const footKpis = computed(() => kpis.value.filter((k) => FOOT.includes(k.key)));
const alarmKpis = computed(() => kpis.value.filter((k) => k.alarm));
const alarmOn = computed(() => alarmKpis.value.filter((k) => (k.value || 0) > 0));
function go(to?: string) {
  if (to) router.push(to);
}
function toAlarm() {
  alarmRef.value?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/** 今日作业：生成（含 SN 导入）、分配，各给 SN 数、PI 数、单据数与较昨日同一时段的变化；转单放在底部 */
function deltaText(now: number, prev: number) {
  if (!prev) return ""; // 昨日同一时段为 0：没有可比的百分比，另写「昨日同时段无」
  const p = ((now - prev) * 100) / prev;
  if (Math.abs(p) < 0.05) return t("dashboard.ov.flat");
  return `${p > 0 ? "↑" : "↓"} ${Math.abs(p).toFixed(1)}%`;
}
function todayItem(key: string) {
  const d = data.value || {};
  const qty: number = d.today?.[key] ?? 0;
  const prev: number = d.today_prev?.[key] ?? 0;
  return { key, qty, prev, pis: d.today_pb?.[key]?.pis ?? 0, bills: d.today_pb?.[key]?.bills ?? 0, delta: deltaText(qty, prev) };
}
const todayMain = computed(() => [
  { ...todayItem("SN_GENERATE"), label: t("dashboard.todayItem.SN_GENERATE"), kind: "in" },
  { ...todayItem("SN_ALLOCATE"), label: t("dashboard.todayItem.SN_ALLOCATE"), kind: "out" },
]);
const xfer = computed(() => todayItem("TRANSFER_BILL"));

/** 大屏：看板整块进浏览器全屏（不支持全屏时铺满窗口）；按 Esc 或「退出大屏」回来 */
async function setBig(on: boolean) {
  big.value = on;
  try {
    if (on && boardRef.value?.requestFullscreen && !document.fullscreenElement) await boardRef.value.requestFullscreen();
    if (!on && document.fullscreenElement) await document.exitFullscreen();
  } catch {
    /* 浏览器拒绝全屏：仍按铺满窗口显示 */
  }
}
function onFullscreen() {
  if (!document.fullscreenElement && big.value) big.value = false;
}
let clockTimer: ReturnType<typeof setInterval> | null = null;
const tick = () => (clock.value = fmt(new Date().toISOString()) || "");
onMounted(() => {
  document.addEventListener("fullscreenchange", onFullscreen);
  tick();
  clockTimer = setInterval(tick, 1000);
});
onBeforeUnmount(() => {
  document.removeEventListener("fullscreenchange", onFullscreen);
  if (clockTimer) clearInterval(clockTimer);
});

/** 待处理卡片：两个页签；默认停在有内容的那一个（推送失败优先），用户切过的保持不动 */
const failures = computed<any[]>(() => data.value?.recent_failures || []);
const dAlerts = computed<any[]>(() => data.value?.open_delivery_alerts || []);
const pendTab = ref<"failures" | "alerts">("failures");
watch(
  () => [failures.value.length, dAlerts.value.length],
  ([f, a]) => {
    if (pendTab.value === "failures" && !f && a) pendTab.value = "alerts";
    else if (pendTab.value === "alerts" && !a && f) pendTab.value = "failures";
  },
);

function openBatch(batchNo: string) {
  router.push({ path: "/query", query: { tab: "delivery", batch_no: batchNo } });
}

async function load() {
  data.value = await api.dashboard();
}

onMounted(load);
// 刷新（页头按钮、切回页签、每 60 秒）时排行榜一起静默刷新；排行榜首次加载由它自己发起
async function refresh() {
  await Promise.all([load(), rankRef.value?.load(), statusRef.value?.load()]);
}
// 首页不缓存（每次切回都重新加载）；在前台时每 60 秒静默刷新统计
usePageRefresh(refresh, { interval: 60_000 });
</script>

<style scoped>
.ov-card { display: flex; flex-direction: column; gap: 12px; padding: 16px 18px; background: var(--app-surface); border: 1px solid var(--app-line); border-radius: 10px; }
.ov-top { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); }
.ov-g { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.ov-g.sep { border-left: 1px solid var(--app-line); padding-left: 22px; margin-left: 4px; }
@media (max-width: 1100px) {
  .ov-top { grid-template-columns: 1fr; gap: 14px; }
  .ov-g.sep { border-left: none; padding-left: 0; margin-left: 0; padding-top: 12px; border-top: 1px dashed var(--app-line); }
}
.ov-h { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 8px; font-weight: 600; font-size: 14px; }
.ov-t { white-space: nowrap; }
.ov-sub { font-weight: 400; font-size: 12px; }
.ov-row { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 14px; }
.ov-n { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.ov-n .l { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--app-muted); }
.ov-n .v { font-size: 26px; font-weight: 700; line-height: 1.2; color: var(--el-text-color-primary); white-space: nowrap; }
.ov-n .s { font-size: 12px; color: var(--el-text-color-regular); white-space: nowrap; }
.ov-n.link:hover .v { color: var(--el-color-primary); }
.ov-n .chg { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; margin-top: 4px; }
.ov-n .dl { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 8px; margin-top: 4px; font-size: 12px; }
.ov-n .dl > span { white-space: nowrap; }
.chip { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--el-text-color-primary); white-space: nowrap; }
.ov-n i { display: inline-block; flex: none; width: 8px; height: 8px; border-radius: 2px; }
.ov-n i.in { background: #257de0; }
.ov-n i.out { background: #f47230; }
.delta { padding: 0 6px; border-radius: 4px; line-height: 18px; color: #334155; background: #f1f5f9; }
@media (max-width: 640px) { .ov-row { grid-auto-flow: row; grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.ov-foot { display: flex; flex-wrap: wrap; gap: 4px 20px; font-size: 12px; margin-top: auto; padding-top: 10px; border-top: 1px dashed var(--app-line); }
.ov-foot b { color: var(--el-text-color-primary); margin-left: 2px; }
.ov-ok { display: inline-flex; align-items: center; gap: 6px; margin-right: 8px; font-size: 14px; font-weight: 700; color: #16a34a; }
.ov-ok .el-icon { font-size: 18px; }
.ov-badge { min-width: 20px; padding: 0 6px; line-height: 20px; border-radius: 10px; text-align: center; font-size: 12px; color: #fff; background: var(--el-color-danger); }
.alarm-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px; padding: 10px 16px; border: 1px solid #fecaca; border-radius: 10px; background: #fff5f5; color: #b91c1c; font-size: 13px; }
.alarm-bar__icon { font-size: 18px; }
.alarm-bar__title { font-weight: 700; }
.alarm-bar__item b { font-size: 15px; margin-left: 2px; }
.alarm-bar__more { margin-left: auto; }
.alarm.bad { border-color: #fecaca; }
.alarm-title { display: inline-flex; align-items: center; gap: 8px; }
.alarm-kpis { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 8px; }
.ov-chip { display: inline-flex; align-items: baseline; gap: 6px; padding: 4px 10px; border-radius: 6px; font-size: 13px; color: var(--app-muted); background: var(--el-fill-color-light); }
.ov-chip.on { color: #b91c1c; background: #fee2e2; }
.ov-chip b { font-size: 16px; }
.link { cursor: pointer; }
.ov-foot .link:hover, .ov-chip.link:hover, .alarm-bar__item.link:hover { text-decoration: underline; }
.board { display: flex; flex-direction: column; gap: 16px; }
/* 深色配色（2026-12-25）：首页背景选「深色」时整页用，大屏总是用。在这一层换掉配色变量，卡片、表格、按钮等 Element Plus 组件随之变深色；
   写死的浅色在下面（概览、异常）和各组件的 .dark 样式里改（条形、奖牌、图表网格、异常标签等） */
.theme-dark,
.board.big {
  color: var(--app-text);
  --app-surface: #111a2e;
  --app-line: #1e293b;
  --app-text: #e2e8f0;
  --app-muted: #94a3b8;
  --el-bg-color: #111a2e;
  --el-fill-color: #1e293b;
  --el-fill-color-light: #16223b;
  --el-fill-color-lighter: #16223b;
  --el-fill-color-blank: #16223b;
  --el-border-color: #334155;
  --el-border-color-light: #1e293b;
  --el-border-color-lighter: #1e293b;
  --el-text-color-primary: #e2e8f0;
  --el-text-color-regular: #cbd5e1;
  --el-text-color-secondary: #94a3b8;
  --el-color-primary: #3b82f6;
  --el-color-primary-light-3: #2e63ba;
  --el-color-primary-light-5: #264e92;
  --el-color-primary-light-7: #1e396a;
  --el-color-primary-light-8: #192f56;
  --el-color-primary-light-9: #152442;
  --el-color-primary-dark-2: #629bf8;
  --el-mask-color: rgba(11, 18, 32, 0.6);
}
/* 首页深色：页面底色铺满主区域（四周留白用阴影铺，不依赖新浏览器特性） */
.theme-dark {
  color-scheme: dark;
  background: #0b1220;
  box-shadow: 0 0 0 100vmax #0b1220;
  /* 状态色（标签、进度条、文字按钮）：浅色变体按深色底重新调和 */
  --el-color-danger: #ef4444;
  --el-color-danger-light-3: #ac373d;
  --el-color-danger-light-5: #802f39;
  --el-color-danger-light-7: #542735;
  --el-color-danger-light-8: #3d2232;
  --el-color-danger-light-9: #271e30;
  --el-color-danger-dark-2: #f26969;
  --el-color-warning: #f59e0b;
  --el-color-warning-light-3: #b17616;
  --el-color-warning-light-5: #835c1c;
  --el-color-warning-light-7: #554224;
  --el-color-warning-light-8: #3f3427;
  --el-color-warning-light-9: #28272a;
  --el-color-warning-dark-2: #f7b13c;
  --el-color-success: #22c55e;
  --el-color-success-light-3: #1d9250;
  --el-color-success-light-5: #1a7046;
  --el-color-success-light-7: #164d3c;
  --el-color-success-light-8: #143c38;
  --el-color-success-light-9: #132b33;
  --el-color-success-dark-2: #4ed17e;
  --el-color-info: #94a3b8;
  --el-color-info-light-3: #6d7a8f;
  --el-color-info-light-5: #525e73;
  --el-color-info-light-7: #384357;
  --el-color-info-light-8: #2b354a;
  --el-color-info-light-9: #1e283c;
  --el-color-info-dark-2: #a9b5c6;
}
.theme-dark .delta { color: #cbd5e1; background: #1e293b; }
.theme-dark .ov-ok { color: #4ade80; }
.theme-dark .alarm-bar { border-color: rgba(248, 113, 113, 0.35); background: rgba(220, 38, 38, 0.12); color: #fca5a5; }
.theme-dark .alarm.bad { border-color: rgba(248, 113, 113, 0.35); }
.theme-dark .ov-chip.on, .theme-dark .cnt { color: #fecaca; background: rgba(220, 38, 38, 0.22); }
.theme-ic { margin-right: 4px; vertical-align: -2px; }
/* 大屏：铺满窗口的深色看板 */
.board.big { position: fixed; inset: 0; z-index: 2000; overflow: auto; padding: 18px 24px; background: #0b1220; }
.board-head { display: flex; justify-content: space-between; align-items: baseline; }
.board-name { font-size: 24px; font-weight: 700; color: #e2e8f0; letter-spacing: 0.04em; }
.board-clock { font-size: 18px; color: #94a3b8; }
.pend-tabs :deep(.el-tabs__header) { margin-bottom: 8px; }
.cnt { margin-left: 6px; padding: 0 6px; line-height: 18px; border-radius: 9px; font-size: 12px; color: #b91c1c; background: #fee2e2; }
</style>

<style>
/* 首页背景选「深色」时，主区域的滚动条也用深色（旧浏览器不支持 :has() 时滚动条保持浅色，不影响使用） */
.main:has(> .page.theme-dark) { color-scheme: dark; }
</style>
