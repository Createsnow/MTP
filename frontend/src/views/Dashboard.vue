<template>
  <div class="page">
    <!-- 页头「刷新」按钮由 usePageRefresh 提供；页面在前台时每 60 秒自动刷新 -->
    <PageHead :title="t('dashboard.title', { name: store.profile?.name || '' })" :desc="scopeDesc" />

    <!-- 有异常时页头下方一行提醒（全部正常时不显示）：各项可点跳到对应页面，「查看」滚到页面底部的异常与待处理 -->
    <div v-if="alarmOn.length" class="alarm-bar">
      <el-icon class="alarm-bar__icon"><WarningFilled /></el-icon>
      <span class="alarm-bar__title">{{ t("dashboard.ov.alarmBar", { n: alarmOn.length }) }}</span>
      <span v-for="k in alarmOn" :key="k.key" class="alarm-bar__item" :class="{ link: !!k.to }" @click="go(k.to)">
        {{ k.label }} <b class="num">{{ num(k.value) }}</b>
      </span>
      <el-button link type="danger" class="alarm-bar__more" @click="toAlarm">{{ t("dashboard.ov.toAlarm") }}</el-button>
    </div>

    <!-- 概览：在途（当前号池里还没交付完的号）、今日作业；可点的数字跳到对应页面 -->
    <div class="ov">
      <div class="ov-card">
        <div class="ov-h"><span>{{ t("dashboard.ov.flow") }}<HelpTip :content="t('dashboard.ov.flowHelp')" /></span></div>
        <div class="ov-nums">
          <div v-for="k in flowKpis" :key="k.key" class="ov-n" :class="{ link: !!k.to }" @click="go(k.to)">
            <div class="v num">{{ num(k.value) }}</div>
            <div class="l">{{ k.label }}</div>
          </div>
        </div>
      </div>

      <div class="ov-card">
        <div class="ov-h">
          <span>{{ t("dashboard.today") }}</span>
          <span class="muted ov-since">{{ t("dashboard.todaySince", { time: fmt(data?.today_start, false), tz: tzLabel(data?.tz_offset_min) }) }}</span>
        </div>
        <div class="ov-nums">
          <div v-for="r in todayRows" :key="r.key" class="ov-n">
            <div class="v num">{{ num(r.qty) }}</div>
            <div class="l">{{ r.label }}</div>
          </div>
        </div>
        <div v-if="footKpis.length" class="ov-foot muted">
          <span v-for="k in footKpis" :key="k.key" :class="{ link: !!k.to }" @click="go(k.to)">{{ k.label }} <b class="num">{{ num(k.value) }}</b></span>
        </div>
      </div>
    </div>

    <!-- 管理看板：排行榜 + 各组织状况；「大屏」时整块全屏、字号放大、时段自动轮换 -->
    <div ref="boardRef" class="board" :class="{ big }">
      <div v-if="big" class="board-head">
        <span class="board-name">{{ t("dashboard.big.title") }}</span>
        <span class="num board-clock">{{ clock }}</span>
      </div>
      <GenRank ref="rankRef" :big="big" @big="setBig" />
      <OrgStatus ref="statusRef" :big="big" />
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
import { BATCH_RESULT_TYPE, batchResultLabel, batchSourceLabel, batchTypeLabel, statusLabel } from "@/constants";
import { tzLabel } from "@/utils/time";
import { CircleCheckFilled, WarningFilled } from "@element-plus/icons-vue";
import HelpTip from "@/components/HelpTip.vue";
import PageHead from "@/components/PageHead.vue";
import GenRank from "@/views/dashboard/GenRank.vue";
import OrgStatus from "@/views/dashboard/OrgStatus.vue";

const { t } = useI18n();
const router = useRouter();
const store = useAuthStore();
const { fmt } = useTime();
const data = ref<any>(null);
const rankRef = ref<InstanceType<typeof GenRank> | null>(null);
const statusRef = ref<InstanceType<typeof OrgStatus> | null>(null);
const boardRef = ref<HTMLElement | null>(null);
const alarmRef = ref<HTMLElement | null>(null);
const big = ref(false);
const clock = ref("");

const num = (n: number | null | undefined) => (n ?? 0).toLocaleString();
// 统计范围与「在途数字可能有延迟」一起收进标题旁的问号
const scopeDesc = computed(() => `${store.bound ? t("dashboard.scopeFactory", { f: store.scopeNames }) : t("dashboard.scopeAll")}\n${t("dashboard.delayNote")}`);

type Kpi = { key: string; label: string; value: number | undefined; to?: string; alarm?: boolean };
const kpis = computed<Kpi[]>(() => {
  const d = data.value || {};
  const c = d.status_counts || {};
  const alerts = Object.values(d.delivery_alerts || {}).reduce((a: number, b) => a + Number(b || 0), 0);
  const rows: Kpi[] = [];
  if ("PENDING_ALLOC" in c) rows.push({ key: "PENDING_ALLOC", label: statusLabel("PENDING_ALLOC"), value: c.PENDING_ALLOC, to: "/allocate" });
  rows.push(
    { key: "TO_PUSH", label: statusLabel("TO_PUSH"), value: c.TO_PUSH },
    { key: "ALLOCATED", label: statusLabel("ALLOCATED"), value: c.ALLOCATED, to: "/allocate" },
    { key: "suspended", label: t("dashboard.suspended"), value: d.suspended, alarm: true },
    { key: "interrupted", label: t("dashboard.pushInterrupted"), value: d.push_interrupted, alarm: true, to: "/query?tab=delivery" },
    { key: "pull", label: t("dashboard.pullUnconfirmed"), value: d.pull_unconfirmed, alarm: true, to: "/query?tab=delivery" },
    { key: "dalerts", label: t("dashboard.deliveryAlertKpi"), value: alerts, alarm: true, to: "/query?tab=alerts" },
  );
  if (store.canAct) rows.push({ key: "oalerts", label: t("dashboard.orderAlertKpi"), value: d.order_alerts, alarm: true, to: "/orders?tab=alerts" });
  if (store.canAct) rows.push({ key: "running", label: t("dashboard.runningJobs"), value: d.running_jobs, to: "/generate" });
  if (d.total_generated !== null && d.total_generated !== undefined) rows.push({ key: "total", label: t("dashboard.totalGenerated"), value: d.total_generated });
  // 审计员只有 SN 查询（明细页签，可导出）：已分配跳 SN 查询，其他跳转不给
  return store.canAct ? rows : rows.map((r) => (r.to?.startsWith("/query") || r.key === "ALLOCATED" ? { ...r, to: "/query" } : { ...r, to: undefined }));
});

/** 分组：在途（当前号池里还没交付完的号：待分配、待推送）、今日卡片底部（累计生成、生成中任务）、异常（页面底部；不为 0 的另在页头下方提醒）。
 *  已分配（不对接 MES 的组织，分配后不再变化，只增不减）不算在途，不在首页上方显示；各组织状况的交付进度里有分配数。 */
const FLOW = ["PENDING_ALLOC", "TO_PUSH"];
const FOOT = ["total", "running"];
const flowKpis = computed(() => kpis.value.filter((k) => FLOW.includes(k.key)));
const footKpis = computed(() => kpis.value.filter((k) => FOOT.includes(k.key)));
const alarmKpis = computed(() => kpis.value.filter((k) => k.alarm));
const alarmOn = computed(() => alarmKpis.value.filter((k) => (k.value || 0) > 0));
function go(to?: string) {
  if (to) router.push(to);
}
function toAlarm() {
  alarmRef.value?.scrollIntoView({ behavior: "smooth", block: "start" });
}

/** 今日：生成、分配、推送（按确认方式分列）、MES 拉取、转单。 */
const TODAY_KEYS = ["SN_GENERATE", "SN_ALLOCATE", "CONFIRM_RECEIPT", "CONFIRM_MANUAL", "SN_PULL", "TRANSFER_BILL"];
const todayRows = computed(() => {
  const today: Record<string, number> = data.value?.today || {};
  const keys = [...TODAY_KEYS, ...Object.keys(today).filter((k) => !TODAY_KEYS.includes(k))];
  return keys.map((k) => ({ key: k, label: todayLabel(k), qty: today[k] ?? 0 }));
});
function todayLabel(k: string) {
  const key = `dashboard.todayItem.${k}`;
  const s = t(key);
  return s === key ? k : s;
}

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
.ov { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 2.6fr); gap: 16px; }
@media (max-width: 1100px) { .ov { grid-template-columns: 1fr; } }
.ov-card { display: flex; flex-direction: column; gap: 12px; padding: 16px 18px; background: var(--app-surface); border: 1px solid var(--app-line); border-radius: 10px; }
.ov-h { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-weight: 600; font-size: 14px; }
.ov-since { font-weight: 400; font-size: 12px; }
.ov-nums { display: flex; flex-wrap: wrap; gap: 10px 28px; }
.ov-n .v { font-size: 22px; font-weight: 700; color: var(--el-color-primary); line-height: 1.2; }
.ov-n .l { font-size: 12px; color: var(--app-muted); margin-top: 2px; }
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
.ov-n.link:hover .v, .ov-foot .link:hover, .ov-chip.link:hover, .alarm-bar__item.link:hover { text-decoration: underline; }
.board { display: flex; flex-direction: column; gap: 16px; }
.board.big { position: fixed; inset: 0; z-index: 2000; overflow: auto; padding: 18px 24px; background: #eef2f7; }
.board-head { display: flex; justify-content: space-between; align-items: baseline; }
.board-name { font-size: 24px; font-weight: 700; color: #0f172a; letter-spacing: 0.04em; }
.board-clock { font-size: 18px; color: #475569; }
.pend-tabs :deep(.el-tabs__header) { margin-bottom: 8px; }
.cnt { margin-left: 6px; padding: 0 6px; line-height: 18px; border-radius: 9px; font-size: 12px; color: #b91c1c; background: #fee2e2; }
</style>
