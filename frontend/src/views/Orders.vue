<template>
  <div class="page page--fill">
    <PageHead :title="t('orders.title')" :desc="t('orders.desc')">
      <template v-if="store.canAct">
        <el-input v-model="syncBillNo" :placeholder="t('common.billNo')" clearable class="w200" @keyup.enter="syncOne()" />
        <el-button :loading="syncing === 'one'" :disabled="!syncBillNo.trim()" @click="syncOne()">{{ t("orders.syncOne") }}</el-button>
        <el-button type="primary" :loading="syncing === 'compare'" @click="compareNow">
          <el-icon><Refresh /></el-icon><span>{{ t("orders.compareNow") }}</span>
        </el-button>
        <el-button v-if="store.isAdmin" :loading="syncing === 'rebuild'" @click="rebuild">{{ t("orders.rebuild") }}</el-button>
        <!-- 金蝶同步设置（连接参数 + 自动同步两个页签）：金蝶连接最近测试未通过、密钥解不开或自动同步已暂停时按钮右上角红点 -->
        <el-badge v-if="store.isAdmin" is-dot :hidden="!k3Warn && !meta?.compare?.paused" class="k3-badge">
          <el-button @click="openSettings('conn')"><el-icon><Setting /></el-icon><span>{{ t("k3.button") }}</span></el-button>
        </el-badge>
      </template>
    </PageHead>

    <el-alert v-if="meta?.compare?.last_ok === false" type="error" show-icon :closable="false"
      :title="t('orders.syncFailed', { time: fmt(meta.compare.last_run_at), msg: meta.compare.last_message })">
      <el-button v-if="store.isAdmin" link type="primary" @click="openSettings('conn')">{{ t("k3.check") }}</el-button>
    </el-alert>

    <div class="surface meta">
      <span>{{ t("orders.syncedAt") }}：<b>{{ fmt(meta?.synced_at) }}</b></span>
      <span>{{ t("orders.bills") }}：<b class="num">{{ meta?.bills ?? 0 }}</b></span>
      <span>{{ t("orders.rows") }}：<b class="num">{{ meta?.rows ?? 0 }}</b></span>
      <span v-if="meta?.empty_customer_bills" class="muted">{{ t("orders.emptyCustomer", { n: meta.empty_customer_bills }) }}</span>
      <span>{{ t("orders.attachPending") }}：<b class="num" :class="{ warn: meta?.attach_pending }">{{ meta?.attach_pending ?? 0 }}</b></span>
      <span>
        {{ t("orders.compare") }}：
        <template v-if="meta?.compare?.last_run_at">
          <span>{{ fmt(meta.compare.last_run_at) }}</span>
          <el-tag size="small" class="ml" :type="meta.compare.last_ok ? 'success' : 'danger'">
            {{ meta.compare.last_ok ? t("orders.compareOk") : t("orders.compareFail") }}
          </el-tag>
        </template>
        <span v-else class="muted">—</span>
        <!-- 自动同步：暂停时醒目提示（系统管理员点击直接打开「自动同步」页签）；否则显示间隔 -->
        <el-tag v-if="meta?.compare?.paused" size="small" type="warning" class="ml" :class="{ link: store.isAdmin }"
          @click="store.isAdmin && openSettings('sync')">{{ t("orders.syncCfg.pausedTag") }}</el-tag>
        <span v-else-if="meta?.compare?.interval_minutes" class="muted ml">{{ t("orders.syncCfg.every", { n: meta.compare.interval_minutes }) }}</span>
      </span>
      <!-- 未处理变更提醒数显示在下方「订单变更提醒」页签的角标上，统计栏不再重复 -->
      <!-- 同步进行中（任一触发方式、任一操作人）：统计栏多出一行进度，结束后消失 -->
      <span v-if="prog?.running" class="run">
        <el-icon class="is-loading"><Loading /></el-icon>
        <span>{{ progText }}</span>
        <el-progress v-if="progPct !== null" :percentage="progPct" :stroke-width="6" :show-text="false" class="run-bar" />
        <span v-if="prog.mode" class="muted num">{{ elapsed }}</span>
      </span>
    </div>

    <el-tabs v-model="tab" class="tabs">
      <el-tab-pane :label="t('orders.tabBills')" name="bills" />
      <el-tab-pane name="alerts">
        <template #label>
          <span>{{ t("orders.tabAlerts") }}</span>
          <el-badge v-if="meta?.open_alerts" :value="meta.open_alerts" class="badge" />
        </template>
      </el-tab-pane>
    </el-tabs>

    <!-- 上：生产订单（每张单据一行）；下：所选单据的物料明细（字段按 PI、生产订单、项次、物料、米数、单位、数量、PO、客户 P/N、
         客户产品描述、产品名称、规格、生产部门、生产组织） -->
    <div v-show="tab === 'bills'" class="stack">
      <div class="surface fill bills-pane">
        <div class="toolbar">
          <el-input v-model="f.q" :placeholder="t('orders.search')" clearable prefix-icon="Search" class="w-search" @keyup.enter="load(1)" @clear="load(1)" />
          <el-input v-model="f.customer" :placeholder="t('common.customer')" clearable @keyup.enter="load(1)" @clear="load(1)" />
          <FactorySelect v-if="store.multiScope" v-model="f.factory_code" scoped clearable @update:model-value="load(1)" />
          <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
        </div>
        <div class="fill-body">
          <el-table v-loading="state.loading" :data="items" highlight-current-row size="small" height="100%"
            :empty-text="t('common.empty')" @current-change="select">
            <el-table-column prop="bill_no" :label="t('common.billNo')" min-width="130" show-overflow-tooltip />
            <el-table-column prop="pi" label="PI" min-width="130" show-overflow-tooltip />
            <el-table-column :label="t('orders.state')" min-width="140">
              <template #default="{ row }"><BillTags :s="row" :doc-status="row.doc_status" /></template>
            </el-table-column>
            <el-table-column :label="t('orders.totalQty')" align="right" width="80">
              <template #default="{ row }"><span class="num">{{ row.total_qty }}</span></template>
            </el-table-column>
            <el-table-column :label="t('common.factory')" min-width="120" show-overflow-tooltip>
              <template #default="{ row }">{{ row.org_name }}<span class="muted">（{{ row.org_code }}）</span></template>
            </el-table-column>
            <el-table-column :label="t('orders.dept')" min-width="110" show-overflow-tooltip>
              <template #default="{ row }">{{ row.dept_name || "—" }}</template>
            </el-table-column>
            <el-table-column prop="po" label="PO" min-width="110" show-overflow-tooltip />
            <el-table-column prop="customer_code" :label="t('common.customer')" width="90" show-overflow-tooltip />
            <!-- 金蝶修改日期（金蝶时间原样显示，放最后一列）；列表按它从新到旧排 -->
            <el-table-column :label="t('orders.modifyDate')" width="160">
              <template #default="{ row }"><span class="num">{{ row.modify_time || "—" }}</span></template>
            </el-table-column>
          </el-table>
        </div>
        <el-pagination class="pager" layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
          :current-page="state.page" :page-sizes="[20, 50, 100]" @current-change="load" @size-change="onSize" />
      </div>
      <div class="surface fill lines-pane">
        <div class="surface__title">
          <span>{{ detail ? t("orders.linesOf", { bill: detail.bill_no }) : t("orders.lines") }}</span>
          <el-button v-if="detail && store.canAct" type="primary" size="small"
            @click="router.push({ path: '/generate', query: { bill_no: detail.bill_no } })">
            {{ t("orders.toGenerate") }}
          </el-button>
        </div>
        <template v-if="detail">
          <el-descriptions :column="4" size="small" border class="mb">
            <el-descriptions-item label="PI">{{ detail.pi }}</el-descriptions-item>
            <el-descriptions-item label="PO">{{ detail.po || "—" }}</el-descriptions-item>
            <el-descriptions-item :label="t('common.customer')">{{ detail.customer_code || "—" }}</el-descriptions-item>
            <el-descriptions-item :label="t('orders.modifyDate')">{{ detail.modify_time || "—" }}</el-descriptions-item>
            <el-descriptions-item :label="t('common.factory')">{{ detail.org_name }}（{{ detail.org_code }}）</el-descriptions-item>
            <el-descriptions-item :label="t('orders.dept')">{{ detail.dept_name || "—" }}</el-descriptions-item>
            <el-descriptions-item :label="t('orders.state')" :span="2"><BillTags :s="detail.state" :doc-status="detail.doc_status" /></el-descriptions-item>
          </el-descriptions>
          <div class="fill-body">
            <el-table v-loading="linesLoading" :data="detail.lines" size="small" height="100%" :empty-text="t('common.empty')">
              <el-table-column :label="t('common.attachNo')" min-width="120">
                <template #default="{ row }">
                  <div class="attach">
                    <span v-if="row.attach_source === 'EMPTY'" class="err">{{ t("orders.attachEmpty") }}</span>
                    <span v-else>{{ row.attach_no }}</span>
                  </div>
                  <div v-if="row.attach_k3_conflict" class="muted warn">
                    {{ t("orders.attachConflict", { k3: row.attach_k3, manual: row.attach_manual }) }}
                  </div>
                </template>
              </el-table-column>
              <el-table-column prop="material_code" :label="t('common.material')" min-width="110" show-overflow-tooltip />
              <el-table-column prop="seq" :label="t('common.lineNo')" width="72" />
              <el-table-column prop="material_name" :label="t('orders.productName')" min-width="150" show-overflow-tooltip />
              <el-table-column :label="t('orders.materialSpec')" min-width="160" show-overflow-tooltip>
                <template #default="{ row }">{{ row.material_spec || "—" }}</template>
              </el-table-column>
              <el-table-column :label="t('orders.specDesc')" min-width="140" show-overflow-tooltip>
                <template #default="{ row }">{{ row.spec_desc || "—" }}</template>
              </el-table-column>
              <el-table-column :label="t('common.length')" width="90" show-overflow-tooltip>
                <template #default="{ row }">
                  <!-- 金蝶米数为空且未填写：标红「缺失」（规则带米数时须在生成页填写）；其他照金蝶值 / 页面填写的值显示 -->
                  <span v-if="row.length_source === 'EMPTY'" class="err">{{ t("orders.lengthEmpty") }}</span>
                  <span v-else>{{ row.length }}</span>
                </template>
              </el-table-column>
              <el-table-column :label="t('common.unit')" width="70" show-overflow-tooltip>
                <template #default="{ row }">
                  <!-- 金蝶产品单位为空且未填写：标红「缺失」（规则带单位时须在生成页填写）；其他照金蝶值（含中文也照用）/ 页面填写的值显示 -->
                  <span v-if="row.unit_source === 'EMPTY'" class="err">{{ t("orders.unitEmpty") }}</span>
                  <span v-else>{{ row.unit }}</span>
                </template>
              </el-table-column>
              <el-table-column :label="t('common.qty')" align="right" width="70">
                <template #default="{ row }"><span class="num">{{ row.qty }}</span></template>
              </el-table-column>
              <el-table-column :label="t('orders.customerPn')" min-width="120" show-overflow-tooltip>
                <template #default="{ row }">{{ row.customer_pn || "—" }}</template>
              </el-table-column>
              <el-table-column :label="t('orders.customerDesc')" min-width="160" show-overflow-tooltip>
                <template #default="{ row }">{{ row.customer_desc || "—" }}</template>
              </el-table-column>
              <el-table-column :label="t('orders.dept')" min-width="110" show-overflow-tooltip>
                <template #default="{ row }">{{ row.dept_name || "—" }}</template>
              </el-table-column>
            </el-table>
          </div>
        </template>
        <el-empty v-else :description="t('orders.pick')" :image-size="64" />
      </div>
    </div>

    <div v-show="tab === 'alerts'" class="surface fill">
      <div class="toolbar">
        <el-radio-group v-model="af.status" @change="loadAlerts(1)">
          <el-radio-button value="OPEN">{{ t("orders.alertOpen") }}</el-radio-button>
          <el-radio-button value="CLOSED">{{ t("orders.alertClosed") }}</el-radio-button>
          <el-radio-button value="ALL">{{ t("common.all") }}</el-radio-button>
        </el-radio-group>
        <el-select v-model="af.alert_type" clearable :placeholder="t('orders.alertType')" @change="loadAlerts(1)">
          <el-option v-for="x in ALERT_TYPES" :key="x" :value="x" :label="t(`orders.alertTypes.${x}`)" />
        </el-select>
        <el-input v-model="af.bill_no" :placeholder="t('common.billNo')" clearable @keyup.enter="loadAlerts(1)" @clear="loadAlerts(1)" />
        <el-button type="primary" @click="loadAlerts(1)">{{ t("common.search") }}</el-button>
      </div>
      <div class="fill-body">
        <el-table v-loading="alerts.state.loading" :data="alerts.items.value" size="small" height="100%" :empty-text="t('common.empty')">
          <el-table-column :label="t('common.time')" width="150">
            <template #default="{ row }">{{ fmt(row.created_at) }}</template>
          </el-table-column>
          <el-table-column prop="bill_no" :label="t('common.billNo')" min-width="120" show-overflow-tooltip />
          <el-table-column :label="t('orders.alertType')" min-width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="ALERT_TAG[row.alert_type] || 'info'">{{ t(`orders.alertTypes.${row.alert_type}`) }}</el-tag>
              <span v-if="row.seq" class="muted ml">#{{ row.seq }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('orders.change')" min-width="180" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ row.before_value || "—" }}</span><span class="arrow">→</span><span>{{ row.after_value || "—" }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="pi" label="PI" min-width="120" show-overflow-tooltip />
          <el-table-column :label="t('common.factory')" min-width="110" show-overflow-tooltip>
            <template #default="{ row }">{{ row.org_name || row.org_code || "—" }}</template>
          </el-table-column>
          <el-table-column :label="t('orders.state')" min-width="110">
            <template #default="{ row }"><BillTags :s="row" /></template>
          </el-table-column>
          <el-table-column :label="t('orders.counts')" min-width="150">
            <template #default="{ row }">
              <div class="muted">{{ t("orders.countSuspended", { n: row.suspended_qty }) }}</div>
              <div class="muted">{{ t("orders.countDelivered", { n: row.delivered_qty }) }}</div>
              <div class="muted">{{ t("orders.countInOrg", { n: row.in_org_qty }) }}</div>
            </template>
          </el-table-column>
          <el-table-column :label="t('common.status')" min-width="130">
            <template #default="{ row }">
              <el-tag v-if="row.status === 'OPEN'" size="small" type="warning">{{ t("orders.alertOpen") }}</el-tag>
              <template v-else>
                <el-tag size="small" type="success">{{ t("orders.alertClosed") }}</el-tag>
                <div class="muted">{{ row.close_action ? t(`orders.alertActions.${row.close_action}`) : "" }} {{ row.closed_by || "" }}</div>
                <div v-if="row.note" class="muted">{{ row.note }}</div>
              </template>
            </template>
          </el-table-column>
          <el-table-column v-if="store.canAct" :label="t('common.actions')" min-width="170" fixed="right">
            <template #default="{ row }">
              <el-button v-for="a in row.actions" :key="a" link type="primary" @click="handle(row, a)">{{ t(`orders.alertActions.${a}`) }}</el-button>
              <el-button v-if="row.status === 'OPEN' && row.alert_type === 'REVERSAL'" link @click="syncOne(row.bill_no)">
                {{ t("orders.syncNow") }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <el-pagination class="pager" layout="total, sizes, prev, pager, next" :total="alerts.state.total" :page-size="alerts.state.pageSize"
        :current-page="alerts.state.page" :page-sizes="[20, 50, 100]" @current-change="loadAlerts" @size-change="alerts.onSize" />
    </div>

    <el-dialog v-model="mapDlg.open" :title="t('orders.mapTitle')" width="520px">
      <p class="muted">{{ t("orders.mapHint", { bill: mapDlg.alert?.bill_no, seq: mapDlg.alert?.seq, material: mapDlg.alert?.before_value }) }}</p>
      <el-form label-width="110px">
        <el-form-item :label="t('orders.mapTarget')" required>
          <el-select v-model="mapDlg.target" class="w-full">
            <el-option v-for="l in mapDlg.lines" :key="l.seq" :value="l.seq"
              :label="`#${l.seq} ${l.material_code} ${l.material_name}（${t('common.qty')} ${l.qty}）`" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('common.note')">
          <el-input v-model="mapDlg.note" type="textarea" :rows="2" maxlength="500" show-word-limit />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="mapDlg.open = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :disabled="!mapDlg.target" :loading="mapDlg.saving" @click="submitMap">{{ t("common.confirm") }}</el-button>
      </template>
    </el-dialog>

    <K3ConfigDrawer v-if="store.isAdmin" v-model="k3Open" :tab="k3Tab" :paused="!!meta?.compare?.paused"
      @saved="(c: any) => (k3 = c)" @sync-saved="refresh()" @update:model-value="(v: boolean) => !v && loadK3()" />
  </div>
</template>

<script setup lang="ts">
import { computed, defineComponent, h, onActivated, onDeactivated, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, ElTag } from "element-plus";
import { api } from "@/api";
import { useAuthStore } from "@/stores/auth";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import PageHead from "@/components/PageHead.vue";
import { usePageRefresh } from "@/composables/usePageRefresh";
import FactorySelect from "@/components/FactorySelect.vue";
import K3ConfigDrawer from "./orders/K3ConfigDrawer.vue";
import { firstSyncThisLogin } from "@/utils/syncOnce";
import { leaveStateLabel, suspendLabel } from "@/constants";
import type { BillState, OrderBill, OrderLine } from "@/types/api";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const store = useAuthStore();
const { fmt } = useTime();

const ALERT_TYPES = ["PI", "ORG", "CUSTOMER", "QTY", "MATERIAL", "ATTACH", "REVERSAL", "DELETED"];
const ALERT_TAG: Record<string, "" | "info" | "warning" | "danger" | "success" | "primary"> = {
  PI: "danger", ORG: "danger", CUSTOMER: "danger", MATERIAL: "danger", REVERSAL: "danger", QTY: "warning", ATTACH: "warning", DELETED: "info",
};

/** 单据状态标签：金蝶单据状态（快照只含已审核，订单页每张单据都显示「已审核」）、暂停交付、离开快照、PI 冻结、未处理提醒。 */
const BillTags = defineComponent({
  props: { s: { type: Object as () => Partial<BillState> | null, default: null }, docStatus: { type: String, default: "" } },
  setup(props) {
    return () => {
      const s = props.s || {};
      const tags = [];
      if (props.docStatus) tags.push(h(ElTag, { size: "small", type: "success", effect: "plain" }, () => t(`orders.docStatus.${props.docStatus}`)));
      if (s.suspend) tags.push(h(ElTag, { size: "small", type: "danger" }, () => suspendLabel(s.suspend)));
      if (s.leave_state) tags.push(h(ElTag, { size: "small", type: "warning" }, () => leaveStateLabel(s.leave_state)));
      if (s.pi_frozen) tags.push(h(ElTag, { size: "small", type: "danger" }, () => t("orders.piFrozen")));
      if (s.open_alerts) tags.push(h(ElTag, { size: "small", type: "warning", effect: "plain" }, () => t("orders.alertsN", { n: s.open_alerts })));
      return h("div", { class: "tags" }, tags);
    };
  },
});

const tab = ref<"bills" | "alerts">("bills");
const f = reactive({ q: "", customer: "", factory_code: "" });
const meta = ref<any>(null);
const current = ref<OrderBill | null>(null);
const detail = ref<(OrderBill & { lines: OrderLine[]; state: BillState }) | null>(null);
const linesLoading = ref(false);
const syncBillNo = ref("");
const syncing = ref<"" | "one" | "compare" | "rebuild">("");
/** 金蝶同步设置（只有系统管理员）：一个按钮打开抽屉，内含「连接参数」「自动同步」两个页签；
 *  金蝶连接最近测试未通过、密钥解不开或自动同步已暂停时按钮上显示红点 */
const k3 = ref<any>(null);
const k3Warn = computed(() => !!k3.value && (k3.value.secret_unreadable || k3.value.last_test?.ok === false));
const k3Open = ref(false);
const k3Tab = ref<"conn" | "sync">("conn");
const openSettings = (pane: "conn" | "sync") => {
  k3Tab.value = pane;
  k3Open.value = true;
};
const loadK3 = async () => {
  if (store.isAdmin) k3.value = await api.k3Config().catch(() => k3.value);
};

const { items, state, load, onSize } = usePaged<OrderBill>((q) => api.orders({ ...f, ...q }));

const af = reactive({ status: "OPEN", alert_type: "", bill_no: "" });
const alerts = usePaged<any>((q) => api.orderAlerts({ ...af, ...q }));
const loadAlerts = (p?: number) => alerts.load(p);

async function select(row: OrderBill | null) {
  current.value = row;
  if (!row) return;
  await loadLines(row.bill_no);
}

async function loadLines(billNo: string) {
  linesLoading.value = true;
  try {
    detail.value = await api.orderLines(billNo);
  } catch {
    detail.value = null;
  } finally {
    linesLoading.value = false;
  }
}

async function refresh() {
  // 顶部统计与左表互不依赖，同时请求（不再先等统计再取列表）
  const [m] = await Promise.all([api.orderMeta(), load()]);
  meta.value = m;
  if (current.value) await loadLines(current.value.bill_no);
  if (tab.value === "alerts") await loadAlerts();
}

// ---------------- 同步进度：同步时每秒刷新，平时每 15 秒看一次；同步结束后刷新列表

const prog = ref<any>(null);
let progTimer: number | undefined;
let progAlive = true;

async function pollProgress() {
  window.clearTimeout(progTimer);
  const was = !!prog.value?.running;
  prog.value = await api.orderSyncProgress().catch(() => prog.value);
  if (was && !prog.value?.running) refresh().catch(() => undefined);
  if (progAlive) progTimer = window.setTimeout(pollProgress, prog.value?.running ? 1000 : 15000);
}
/** 点了同步按钮：请求发出后马上看一次进度 */
const watchSoon = () => window.setTimeout(() => pollProgress().catch(() => undefined), 400);

const num = (n: number) => (n ?? 0).toLocaleString();
const progPct = computed<number | null>(() => {
  const p = prog.value;
  if (!p?.running || p.stage !== "DETAILS" || !p.total) return null;
  const pct = Math.round((p.done / p.total) * 100);
  return p.mode === "REBUILD" ? Math.min(pct, 99) : Math.min(pct, 100);
});
const progText = computed(() => {
  const p = prog.value;
  if (!p?.running) return "";
  if (!p.mode) return t("orders.progress.other");
  let step: string;
  if (p.mode === "BILL") step = p.bill_no;
  else if (!p.stage) step = t("orders.progress.login");
  else if (p.stage === "HEADS") step = t("orders.progress.heads");
  else if (p.stage === "WRITE") step = t("orders.progress.write");
  else if (p.mode === "REBUILD") step = p.done ? t("orders.progress.rows", { done: num(p.done) }) : t("orders.progress.all");
  else step = p.total ? t("orders.progress.bills", { done: num(p.done), total: num(p.total) }) : t("orders.progress.noChange");
  return t("orders.progress.text", { mode: t(`orders.progress.mode.${p.mode}`), step });
});
const elapsed = computed(() => {
  const s = prog.value?.elapsed_sec ?? 0;
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
});

onActivated(() => {
  progAlive = true;
  pollProgress().catch(() => undefined);
});
onDeactivated(() => {
  progAlive = false;
  window.clearTimeout(progTimer);
});
onUnmounted(() => {
  progAlive = false;
  window.clearTimeout(progTimer);
});

async function syncOne(bill?: string) {
  const no = (bill ?? syncBillNo.value).trim();
  if (!no) return;
  syncing.value = "one";
  try {
    const req = api.syncOrder(no);
    watchSoon();
    const r: any = await req;
    const msg = t(`orders.outcome.${r.outcome}`, { bill: no, rows: r.rows, status: r.doc_status || "—", since: r.since || "—" });
    if (r.outcome === "REPLACED") ElMessage.success(msg);
    else ElMessage.warning({ message: msg, duration: 6000, showClose: true });
    await refresh();
  } finally {
    syncing.value = "";
  }
}

async function compareNow() {
  syncing.value = "compare";
  try {
    const req = api.compareOrders();
    watchSoon();
    const r: any = await req;
    if (r.skipped) ElMessage.info(t("orders.compareSkipped"));
    else ElMessage.success(t("orders.compareDone", { replaced: r.replaced, removed: r.removed, rows: r.rows }));
    await refresh();
  } finally {
    syncing.value = "";
  }
}

async function rebuild() {
  try {
    await ElMessageBox.confirm(t("orders.rebuildConfirm"), t("orders.rebuild"), { type: "warning" });
  } catch {
    return;
  }
  syncing.value = "rebuild";
  try {
    const req = api.rebuildOrders();
    watchSoon();
    const r: any = await req;
    ElMessage.success(t("orders.rebuildDone", { bills: r.bills, rows: r.rows }));
    await refresh();
  } finally {
    syncing.value = "";
  }
}

const mapDlg = reactive<{ open: boolean; alert: any; lines: OrderLine[]; target: number | undefined; note: string; saving: boolean }>({
  open: false, alert: null, lines: [], target: undefined, note: "", saving: false,
});

async function handle(row: any, action: string) {
  if (action === "MAP") {
    const r: any = await api.orderLines(row.bill_no);
    Object.assign(mapDlg, { open: true, alert: row, lines: (r.lines || []).filter((l: OrderLine) => l.seq !== row.seq), target: undefined, note: "" });
    return;
  }
  let note = "";
  try {
    if (action === "VOID") {
      const r = await ElMessageBox.prompt(t("orders.voidHint"), t("orders.alertActions.VOID"), {
        inputType: "textarea",
        inputPlaceholder: t("common.reasonPlaceholder"),
        inputValidator: (v: string) => (!!v && !!v.trim() && v.trim().length <= 500) || t("orders.reasonRequired"),
      });
      note = (r as { value: string }).value.trim();
    } else {
      await ElMessageBox.confirm(t(`orders.actionHint.${action}`, { bill: row.bill_no }), t(`orders.alertActions.${action}`), { type: "warning" });
    }
  } catch {
    return;
  }
  await api.handleOrderAlert(row.id, { action, note: note || undefined });
  ElMessage.success(t("common.done"));
  await refresh();
  await loadAlerts();
}

async function submitMap() {
  if (!mapDlg.alert || !mapDlg.target) return;
  mapDlg.saving = true;
  try {
    await api.handleOrderAlert(mapDlg.alert.id, { action: "MAP", target_seq: mapDlg.target, note: mapDlg.note.trim() || undefined });
    ElMessage.success(t("common.done"));
    mapDlg.open = false;
    await refresh();
    await loadAlerts();
  } finally {
    mapDlg.saving = false;
  }
}

watch(tab, (v) => {
  if (v === "alerts") loadAlerts(1);
});

/**
 * 进入页面先显示现有快照，同时触发一次进页同步（后台比对同步，立即返回）；
 * 本页面、本次登录只触发一次，稍后刷新一次列表以显示同步结果。
 */
// 切回、页头刷新、再点菜单：只重新读本系统的快照、统计与告警（refresh），不触发金蝶比对 / 同步
usePageRefresh(refresh);

onMounted(async () => {
  if (route.query.tab === "alerts") tab.value = "alerts";
  loadK3();
  pollProgress().catch(() => undefined);
  await refresh();
  if (firstSyncThisLogin("orders", store.token)) {
    const r: any = await api.pageSyncOrders().catch(() => null);
    if (r?.started) setTimeout(() => refresh().catch(() => undefined), 4000);
  }
});
</script>

<style scoped>
.meta { display: flex; gap: 20px; flex-wrap: wrap; align-items: center; font-size: 13px; padding: 12px 20px; }
.w200 { width: 200px; }
.w-full { width: 100%; }
.toolbar .w-search { width: 280px; }
.tabs { margin-bottom: -16px; }
.badge { margin-left: 6px; vertical-align: top; }
.run { flex-basis: 100%; display: flex; align-items: center; gap: 8px; color: var(--el-color-primary); }
.run-bar { width: 200px; }
.k3-badge :deep(.el-badge__content.is-dot) { top: 4px; right: 6px; }
.ml { margin-left: 6px; }
.link { cursor: pointer; }
.mb { margin-bottom: 12px; }
.warn { color: var(--el-color-warning); }
.err { color: var(--el-color-danger); }
.arrow { margin: 0 6px; color: var(--app-muted); }
.attach { display: flex; align-items: center; gap: 6px; }
:deep(.tags) { display: flex; flex-wrap: wrap; gap: 4px; }
.stack { display: flex; flex-direction: column; gap: 16px; }
/* 宽屏上下两栏平分剩余高度，各自在卡片内滚动；屏幕矮时每栏不低于 420px，整页滚动 */
@media (min-width: 1200px) {
  .stack { flex: 1; min-height: 0; }
  .stack > .surface { flex: 1 1 0; min-height: 420px; }
}
</style>
