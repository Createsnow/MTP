<template>
  <div class="page box-page box-print-area">
    <PageHead :title="t('box0832.title')" :desc="t('box0832.desc')">
      <el-button class="no-print" @click="openCreate"><el-icon><Plus /></el-icon><span>{{ t("box0832.newPi") }}</span></el-button>
    </PageHead>

    <!-- 打印时的抬头（屏幕上不显示） -->
    <div class="print-head">
      <h1>{{ active ? t("box0832.printLedger") : t("box0832.printOverview") }}</h1>
      <div v-if="active && cur">
        {{ t("box0832.printLedgerSub", { customer, pi: cur.pi.pi_no, batches: cur.pi.batch_count, boxes: cur.pi.total, time: printStamp }) }}
      </div>
      <div v-else>{{ t("box0832.printOverviewSub", { customer, n: ov.items.length, time: printStamp }) }}</div>
    </div>

    <div class="box-shell">
      <!-- 左侧：订单 PI 清单 -->
      <aside class="surface box-side no-print">
        <el-input v-model="kw" :placeholder="t('box0832.searchPi')" clearable prefix-icon="Search" size="small" />
        <div class="side-list">
          <button type="button" class="nav-item" :class="{ on: !active }" @click="openPi('')">
            <el-icon><Grid /></el-icon><span>{{ t("box0832.overview") }}</span>
          </button>
          <button v-for="p in shownPis" :key="p.pi_no" type="button" class="pi-item" :class="{ on: active === p.pi_no }" @click="openPi(p.pi_no)">
            <div class="pi-top">
              <span class="mono">{{ p.pi_no }}</span>
              <span class="dot" :class="p.status" :title="statusText(p.status)" />
            </div>
            <div class="muted">{{ t("box0832.piMeta", { batches: p.batch_count, boxes: p.total }) }}<template v-if="p.status === 'closed'"> · {{ statusText(p.status) }}</template></div>
          </button>
          <div v-if="!ov.items.length && loaded" class="muted side-empty">{{ t("box0832.noPi") }}</div>
          <div v-else-if="kw && !shownPis.length" class="muted side-empty">{{ t("box0832.noMatch", { kw }) }}</div>
        </div>
      </aside>

      <!-- 右侧：总览 / 一张 PI 的台账 -->
      <main v-loading="loading" class="box-main">
        <!-- ============ 总览 ============ -->
        <template v-if="!active">
          <div class="kpi-grid">
            <div class="kpi"><div class="v">{{ ov.stats.orders }}</div><div class="l">{{ t("box0832.kpiOrders") }}</div></div>
            <div class="kpi"><div class="v">{{ ov.stats.batches }}</div><div class="l">{{ t("box0832.kpiBatches") }}</div></div>
            <div class="kpi hi"><div class="v">{{ ov.stats.boxes }}</div><div class="l">{{ t("box0832.kpiBoxes") }}</div></div>
            <div class="kpi">
              <div class="v">{{ ov.stats.open }}</div>
              <div class="l">{{ t("box0832.kpiOpen", { closed: ov.stats.orders - ov.stats.open }) }}</div>
            </div>
          </div>
          <div class="surface">
            <div class="toolbar sec-head">
              <h3>{{ t("box0832.piList") }}</h3>
              <span class="muted no-print">{{ t("box0832.clickRow") }}</span>
              <span class="grow" />
              <el-button class="no-print" size="small" :loading="exporting" @click="exportXlsx()"><el-icon><Download /></el-icon><span>{{ t("box0832.exportAll") }}</span></el-button>
              <el-button class="no-print" size="small" @click="doPrint"><el-icon><Printer /></el-icon><span>{{ t("box0832.print") }}</span></el-button>
            </div>
            <el-table :data="ov.items" size="small" row-class-name="click-row" :empty-text="t('box0832.noPi')" @row-click="(r: Box0832Pi) => openPi(r.pi_no)">
              <el-table-column :label="t('box0832.pi')" min-width="130"><template #default="{ row }"><b class="mono">{{ row.pi_no }}</b></template></el-table-column>
              <el-table-column :label="t('common.customer')" width="90"><template #default="{ row }"><span class="mono">{{ row.customer_code }}</span></template></el-table-column>
              <el-table-column :label="t('common.status')" width="100">
                <template #default="{ row }"><el-tag :type="row.status === 'open' ? 'success' : 'info'" size="small">{{ statusText(row.status) }}</el-tag></template>
              </el-table-column>
              <el-table-column :label="t('box0832.batches')" align="right" width="90"><template #default="{ row }"><span class="num">{{ row.batch_count }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.totalBoxes')" align="right" width="110"><template #default="{ row }"><span class="num">{{ row.total }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.maxBoxNo')" align="right" width="120"><template #default="{ row }"><span class="num">{{ row.max_box_no }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.lastFill')" width="120"><template #default="{ row }"><span class="num">{{ dot(row.last_fill_date) }}</span></template></el-table-column>
            </el-table>
          </div>
          <div class="note">{{ t("box0832.ruleOverview") }}</div>
        </template>

        <!-- ============ 一张 PI ============ -->
        <template v-else-if="cur">
          <div class="pi-head">
            <h3 class="mono">{{ cur.pi.pi_no }}</h3>
            <el-tag :type="isOpen ? 'success' : 'info'">{{ statusText(cur.pi.status) }}</el-tag>
            <span class="muted">{{ t("box0832.piSub", { customer, batches: cur.pi.batch_count, boxes: cur.pi.total }) }}</span>
            <span class="grow" />
            <div class="no-print pi-acts">
              <el-button size="small" :loading="exporting" @click="exportXlsx(cur.pi.pi_no)"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
              <el-button size="small" @click="doPrint"><el-icon><Printer /></el-icon><span>{{ t("box0832.print") }}</span></el-button>
              <el-button size="small" :loading="busy === 'status'" @click="toggleStatus">{{ isOpen ? t("box0832.close") : t("box0832.reopen") }}</el-button>
              <el-button size="small" type="danger" plain :loading="busy === 'delete'" @click="deletePi">{{ t("box0832.deletePi") }}</el-button>
            </div>
          </div>

          <div class="kpi-grid">
            <div class="kpi"><div class="v">{{ cur.pi.batch_count }}</div><div class="l">{{ t("box0832.kpiBatchesPi") }}</div></div>
            <div class="kpi"><div class="v">{{ cur.pi.total }}</div><div class="l">{{ t("box0832.kpiTotalPi") }}</div></div>
            <div class="kpi"><div class="v">{{ cur.pi.max_box_no }}</div><div class="l">{{ t("box0832.kpiMaxPi") }}</div></div>
            <div class="kpi hi"><div class="v">{{ cur.pi.next_box_no }}</div><div class="l">{{ t("box0832.kpiNextPi") }}</div></div>
          </div>

          <!-- 生成下一批 -->
          <div v-if="isOpen" class="surface no-print">
            <div class="toolbar sec-head">
              <h3>{{ t("box0832.genTitle") }}</h3>
              <span class="muted">{{ t("box0832.genTip") }}</span>
            </div>
            <div class="gen-row">
              <label class="fld">
                <span>{{ t("box0832.site") }}</span>
                <el-select v-model="form.site_code" filterable>
                  <el-option-group v-for="g in siteGroups" :key="g.region" :label="g.region">
                    <el-option v-for="s in g.sites" :key="s.code" :value="s.code" :label="`${s.name}（${s.code}）`" />
                  </el-option-group>
                </el-select>
              </label>
              <label class="fld">
                <span>{{ t("box0832.fillDate") }}</span>
                <el-date-picker v-model="form.fill_date" type="date" value-format="YYYY-MM-DD" :clearable="false" />
              </label>
              <label class="fld">
                <span>{{ t("box0832.qty") }}</span>
                <el-input ref="qtyEl" v-model="form.qty" inputmode="numeric" :placeholder="t('box0832.qtyPh', { max: ov.qty_max })" :class="{ bad: !!qtyErr }"
                  @keyup.enter="generate" />
              </label>
              <label class="fld">
                <span>{{ t("box0832.op") }}</span>
                <el-input v-model="form.op_name" :maxlength="ov.op_max" />
              </label>
              <div class="fld act">
                <span>&nbsp;</span>
                <el-button type="primary" :loading="busy === 'gen'" @click="generate">{{ t("box0832.generate") }}</el-button>
              </div>
            </div>
            <div class="preview" :class="{ empty: !qtyOk }">
              <b class="mono">{{ cur.pi.next_box_no }} – {{ qtyOk ? cur.pi.next_box_no + qtyNum - 1 : "?" }}</b>
              <span class="muted">·</span>
              <span v-if="qtyOk">{{ t("box0832.previewText", { n: qtyNum, max: cur.pi.next_box_no + qtyNum - 1, total: cur.pi.total + qtyNum }) }}</span>
              <span v-else :class="{ err: qtyErr }">{{ qtyErr || t("box0832.previewEmpty") }}</span>
            </div>
          </div>
          <div v-else class="surface closed-bar no-print">{{ t("box0832.closedBar") }}</div>

          <!-- 批次台账 -->
          <div class="surface">
            <div class="toolbar sec-head">
              <h3>{{ t("box0832.ledger") }}</h3>
              <span class="muted">{{ bySiteText }}</span>
              <span class="grow" />
              <el-button class="no-print" size="small" :disabled="!cur.items.length" @click="copyAll"><el-icon><DocumentCopy /></el-icon><span>{{ t("box0832.copyAll") }}</span></el-button>
            </div>
            <el-table :data="cur.items" size="small" :empty-text="t('box0832.emptyLedger')" show-summary :summary-method="summary">
              <el-table-column :label="t('box0832.batch')" width="70"><template #default="{ row }"><span class="mono muted">{{ pad(row.batch_no) }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.site')" min-width="160">
                <template #default="{ row }"><span class="site-tag" :class="`s-${row.site_code}`">{{ row.site_code }}</span>{{ row.site_name }}</template>
              </el-table-column>
              <el-table-column :label="t('box0832.fillDate')" width="110"><template #default="{ row }"><span class="num">{{ dot(row.fill_date) }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.qty')" align="right" width="80"><template #default="{ row }"><span class="num">{{ row.qty }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.cum')" align="right" width="100"><template #default="{ row }"><span class="num">{{ row.end_no }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.range')" min-width="120"><template #default="{ row }"><span class="chip mono">{{ row.start_no }}-{{ row.end_no }}</span></template></el-table-column>
              <el-table-column :label="t('box0832.op')" min-width="100">
                <template #default="{ row }">
                  <el-tooltip :content="t('box0832.enteredBy', { who: who(row.created_name, row.created_by), time: fmt(row.created_at) })" placement="top">
                    <span>{{ row.op_name }}</span>
                  </el-tooltip>
                </template>
              </el-table-column>
              <el-table-column :label="t('common.actions')" width="140" class-name="no-print" label-class-name="no-print">
                <template #default="{ row, $index }">
                  <el-button link type="primary" size="small" @click="copyRange(row)">{{ t("common.copy") }}</el-button>
                  <el-tooltip :disabled="canVoid($index)" :content="t('box0832.voidOnlyLast')" placement="top">
                    <span><el-button link type="danger" size="small" :disabled="!canVoid($index)" @click="voidBatch(row)">{{ t("box0832.void") }}</el-button></span>
                  </el-tooltip>
                </template>
              </el-table-column>
            </el-table>
            <div v-if="cur.voided.length" class="voided no-print">
              <el-button link size="small" @click="showVoided = !showVoided">
                {{ showVoided ? t("box0832.hideVoided") : t("box0832.showVoided", { n: cur.voided.length }) }}
              </el-button>
              <el-table v-if="showVoided" :data="cur.voided" size="small" class="voided-table">
                <el-table-column :label="t('box0832.batch')" width="70"><template #default="{ row }"><span class="mono">{{ pad(row.batch_no) }}</span></template></el-table-column>
                <el-table-column :label="t('box0832.site')" min-width="140" prop="site_name" />
                <el-table-column :label="t('box0832.fillDate')" width="110"><template #default="{ row }">{{ dot(row.fill_date) }}</template></el-table-column>
                <el-table-column :label="t('box0832.qty')" align="right" width="80" prop="qty" />
                <el-table-column :label="t('box0832.range')" min-width="110"><template #default="{ row }"><s class="mono">{{ row.start_no }}-{{ row.end_no }}</s></template></el-table-column>
                <el-table-column :label="t('box0832.op')" min-width="90" prop="op_name" />
                <el-table-column :label="t('box0832.voidedBy')" min-width="200">
                  <template #default="{ row }">{{ who(row.voided_name, row.voided_by) }} · {{ fmt(row.voided_at) }}</template>
                </el-table-column>
              </el-table>
            </div>
          </div>
          <div class="note">{{ t("box0832.rulePi") }}</div>
        </template>
      </main>
    </div>

    <!-- 新建订单 PI -->
    <el-dialog v-model="createDlg" :title="t('box0832.newPi')" width="420px" append-to-body @opened="piInput?.focus()">
      <div class="muted dlg-sub">{{ t("box0832.newPiSub", { customer }) }}</div>
      <el-form label-position="top" @submit.prevent="createPi">
        <el-form-item :label="t('box0832.pi')" :error="piErr">
          <el-input ref="piInput" v-model="newPi" class="mono" :placeholder="`${customer}-2537`" @input="piErr = ''" />
          <div class="muted">{{ t("box0832.piHint", { customer }) }}</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDlg = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'create'" @click="createPi">{{ t("box0832.createPi") }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 登记管理 · 0832箱号登记（2026-12-15，参照需求 demo「0832 客户 · 多订单 PI 箱号管理」）：
 * - 左侧订单 PI 清单（可搜索、新建），右侧为总览或一张 PI 的台账；
 * - 每张 PI 的箱号各自从 1 起、只在本 PI 内连续：起止箱号由后端在 PI 行锁内计算（页面只预览）；
 * - 每次「生成箱号」带幂等键：网络重试、连点不会多生成一段号（成功后才换新键）；
 * - 只能作废最新一批（号段回收）；已结单的 PI 只读；有有效批次的 PI 不能删；
 * - 导出 xlsx（一张 / 全部 PI）、打印（只打印本页内容）、复制号段。
 * 所有页面账户都可用（不按授权组织过滤），与号池、MES 接口无关。
 */
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox, type InputInstance } from "element-plus";
import { api, urls } from "@/api";
import type { Box0832Batch, Box0832Detail, Box0832Overview, Box0832Pi } from "@/types/api";
import { useAuthStore } from "@/stores/auth";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { copyText } from "@/utils/clipboard";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";

const { t } = useI18n();
const auth = useAuthStore();
const { fmt } = useTime();
const route = useRoute();
const router = useRouter();

const ov = ref<Box0832Overview>({
  customer_code: "0832",
  items: [],
  stats: { orders: 0, open: 0, batches: 0, boxes: 0 },
  sites: [],
  next_pi: "",
  qty_max: 9999,
  op_max: 20,
});
const customer = computed(() => ov.value.customer_code);
const loaded = ref(false);
const loading = ref(false);
const busy = ref<"" | "gen" | "status" | "delete" | "create" | "void">("");
const exporting = ref(false);
const kw = ref("");
/** 当前打开的 PI（空 = 总览）；放在地址栏 ?pi= 里，刷新、收藏后还在同一张 PI */
const active = ref(typeof route.query.pi === "string" ? route.query.pi : "");
const cur = ref<Box0832Detail | null>(null);
const showVoided = ref(false);

const shownPis = computed(() => {
  const k = kw.value.trim().toUpperCase();
  return k ? ov.value.items.filter((p) => p.pi_no.includes(k)) : ov.value.items;
});
const isOpen = computed(() => cur.value?.pi.status === "open");
const siteGroups = computed(() => {
  const out: { region: string; sites: Box0832Overview["sites"] }[] = [];
  for (const s of ov.value.sites) {
    let g = out.find((x) => x.region === s.region);
    if (!g) out.push((g = { region: s.region, sites: [] }));
    g.sites.push(s);
  }
  return out;
});
const bySiteText = computed(() =>
  cur.value?.by_site.length
    ? cur.value.by_site.map((x) => t("box0832.bySite", { site: shortOf(x.site_code), qty: x.qty, n: x.batches })).join(" · ")
    : t("box0832.noBatch"),
);

const pad = (n: number) => String(n).padStart(2, "0");
const dot = (d: string | null | undefined) => (d ? d.replace(/-/g, ".") : "—");
const who = (name: string | null, no: string | null) => (name ? `${name}（${no}）` : no || "—");
const statusText = (s: string) => (s === "open" ? t("box0832.statusOpen") : t("box0832.statusClosed"));
const shortOf = (code: string) => ov.value.sites.find((s) => s.code === code)?.short || code;

function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
function newKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c?.randomUUID) return c.randomUUID();
  return `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
}

// ---------------------------------------------------------------- 取数

async function loadOverview() {
  ov.value = await api.box0832Overview();
  loaded.value = true;
}

async function loadDetail() {
  if (!active.value) {
    cur.value = null;
    return;
  }
  try {
    cur.value = await api.box0832Detail(active.value);
  } catch {
    // PI 已被别人删了：回到总览
    cur.value = null;
    active.value = "";
  }
}

async function reload() {
  loading.value = true;
  try {
    await Promise.all([loadOverview(), loadDetail()]);
  } finally {
    loading.value = false;
  }
}

function openPi(pi: string) {
  if (pi === active.value) return;
  active.value = pi;
  showVoided.value = false;
  resetForm();
  router.replace({ query: pi ? { ...route.query, pi } : {} });
  loading.value = true;
  loadDetail().finally(() => (loading.value = false));
}

// ---------------------------------------------------------------- 生成下一批

const form = reactive({ site_code: "SZ-A5", fill_date: today(), qty: "", op_name: "", idem_key: newKey() });
const qtyEl = ref<InputInstance>();

function resetForm() {
  form.qty = "";
  form.fill_date = today();
  form.op_name = auth.profile?.name || "";
  form.idem_key = newKey();
}

/** 新打开一张 PI：厂区默认取上一批的厂区 */
watch(
  () => cur.value?.pi.pi_no,
  () => {
    const last = cur.value?.items[cur.value.items.length - 1];
    if (last) form.site_code = last.site_code;
    else if (ov.value.sites.length && !ov.value.sites.some((s) => s.code === form.site_code)) form.site_code = ov.value.sites[0].code;
  },
);

const qtyRaw = computed(() => String(form.qty ?? "").trim());
const qtyNum = computed(() => (/^\d+$/.test(qtyRaw.value) ? parseInt(qtyRaw.value, 10) : NaN));
const qtyOk = computed(() => Number.isInteger(qtyNum.value) && qtyNum.value >= 1 && qtyNum.value <= ov.value.qty_max);
const qtyErr = computed(() => (qtyRaw.value === "" || qtyOk.value ? "" : t("box0832.qtyRule", { max: ov.value.qty_max })));

async function generate() {
  if (!cur.value || busy.value) return;
  if (!qtyOk.value) {
    ElMessage.error(qtyRaw.value ? qtyErr.value : t("box0832.qtyRequired"));
    qtyEl.value?.focus();
    return;
  }
  const op = form.op_name.trim();
  if (!op) {
    ElMessage.error(t("box0832.opRequired"));
    return;
  }
  busy.value = "gen";
  const pi = cur.value.pi.pi_no;
  try {
    const r = await api.box0832Generate(pi, {
      site_code: form.site_code,
      fill_date: form.fill_date || today(),
      qty: qtyNum.value,
      op_name: op,
      idem_key: form.idem_key,
    });
    // 成功后才换新的幂等键：请求失败（含超时）时再点一次用的还是同一个键，后端返回原批次，不会多出一段号
    form.idem_key = newKey();
    form.qty = "";
    const b = r.batch;
    if (r.duplicate) ElMessage.info(t("box0832.duplicate", { range: `${b.start_no}-${b.end_no}` }));
    else ElMessage.success(t("box0832.generated", { pi, range: `${b.start_no}-${b.end_no}`, n: b.qty, op: b.op_name }));
    if (r.earlier_than) ElMessage.warning(t("box0832.earlier", { date: dot(r.earlier_than) }));
    await reload();
    await nextTick();
    qtyEl.value?.focus();
  } finally {
    busy.value = "";
  }
}

// ---------------------------------------------------------------- 台账操作

const canVoid = (i: number) => isOpen.value && !!cur.value && i === cur.value.items.length - 1;

async function voidBatch(b: Box0832Batch) {
  if (!cur.value) return;
  const pi = cur.value.pi.pi_no;
  try {
    await ElMessageBox.confirm(
      t("box0832.voidConfirm", { pi, no: pad(b.batch_no), site: b.site_name, n: b.qty, range: `${b.start_no}-${b.end_no}`, op: b.op_name, start: b.start_no }),
      t("box0832.voidTitle"),
      { type: "warning", confirmButtonText: t("box0832.void"), confirmButtonClass: "el-button--danger" },
    );
  } catch {
    return;
  }
  busy.value = "void";
  try {
    await api.box0832Void(pi, b.id);
    ElMessage.warning(t("box0832.voided", { start: b.start_no }));
    await reload();
  } finally {
    busy.value = "";
  }
}

async function toggleStatus() {
  if (!cur.value) return;
  const pi = cur.value.pi.pi_no;
  if (isOpen.value) {
    try {
      await ElMessageBox.confirm(t("box0832.closeConfirm", { pi }), t("box0832.close"), { type: "warning" });
    } catch {
      return;
    }
  }
  busy.value = "status";
  try {
    if (isOpen.value) await api.box0832Close(pi);
    else await api.box0832Reopen(pi);
    ElMessage.success(isOpen.value ? t("box0832.closed", { pi }) : t("box0832.reopened", { pi }));
    await reload();
  } finally {
    busy.value = "";
  }
}

async function deletePi() {
  if (!cur.value) return;
  const { pi_no: pi, batch_count: n } = cur.value.pi;
  if (n) {
    ElMessage.warning(t("box0832.deleteHasBatches", { pi, n }));
    return;
  }
  try {
    await ElMessageBox.confirm(t("box0832.deleteConfirm", { pi }), t("box0832.deletePi"), {
      type: "warning",
      confirmButtonText: t("common.delete"),
      confirmButtonClass: "el-button--danger",
    });
  } catch {
    return;
  }
  busy.value = "delete";
  try {
    await api.box0832DeletePi(pi);
    ElMessage.success(t("box0832.deleted", { pi }));
    active.value = "";
    router.replace({ query: {} });
    await reload();
  } finally {
    busy.value = "";
  }
}

async function copyRange(b: Box0832Batch) {
  const s = `${b.start_no}-${b.end_no}`;
  if (await copyText(s)) ElMessage.success(t("box0832.copied", { text: s }));
  else ElMessage.error(t("common.copyFailed"));
}

async function copyAll() {
  if (!cur.value?.items.length) return;
  const s = cur.value.items.map((b) => `${b.start_no}-${b.end_no}`).join(", ");
  if (await copyText(s)) ElMessage.success(t("box0832.copiedAll", { n: cur.value.items.length }));
  else ElMessage.error(t("common.copyFailed"));
}

/** 表尾合计：合计 N 批、箱数、累计、1-最大 */
function summary({ columns }: { columns: unknown[] }) {
  const p = cur.value?.pi;
  const out = columns.map(() => "");
  if (!p || !p.batch_count) return out;
  out[0] = t("box0832.sumLabel", { n: p.batch_count });
  out[3] = String(p.total);
  out[4] = String(p.total);
  out[5] = `1-${p.total}`;
  return out;
}

async function exportXlsx(pi?: string) {
  exporting.value = true;
  try {
    await downloadWithToken(urls.box0832Export(pi), pi ? `0832箱号登记_${pi}.xlsx` : "0832箱号登记_全部订单.xlsx");
  } catch (e) {
    ElMessage.error((e as Error).message);
  } finally {
    exporting.value = false;
  }
}

// ---------------------------------------------------------------- 打印：只打印本页（body 上加标记类，离开页面即去掉）

const printStamp = ref("");
function doPrint() {
  const d = new Date();
  printStamp.value = `${today()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  nextTick(() => window.print());
}
const markPrint = (on: boolean) => document.body.classList.toggle("box0832-print", on);

// ---------------------------------------------------------------- 新建订单 PI

const createDlg = ref(false);
const newPi = ref("");
const piErr = ref("");
const piInput = ref<InputInstance>();
const PI_RE = computed(() => new RegExp(`^${customer.value}-\\d{4}$`));

function openCreate() {
  newPi.value = ov.value.next_pi;
  piErr.value = "";
  createDlg.value = true;
}

async function createPi() {
  const pi = newPi.value.trim().toUpperCase();
  if (!PI_RE.value.test(pi)) {
    piErr.value = t("box0832.piFormat", { customer: customer.value });
    return;
  }
  if (ov.value.items.some((p) => p.pi_no === pi)) {
    piErr.value = t("box0832.piExists", { pi });
    return;
  }
  busy.value = "create";
  try {
    await api.box0832CreatePi(pi);
    createDlg.value = false;
    ElMessage.success(t("box0832.created", { pi }));
    await loadOverview();
    openPi(pi);
  } finally {
    busy.value = "";
  }
}

// ---------------------------------------------------------------- 生命周期

onMounted(async () => {
  markPrint(true);
  resetForm();
  await reload();
});
onActivated(() => markPrint(true));
onDeactivated(() => markPrint(false));
onBeforeUnmount(() => markPrint(false));
usePageRefresh(reload);
</script>

<style scoped>
.box-shell { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 16px; align-items: start; }
.box-side { padding: 12px; position: sticky; top: 0; display: flex; flex-direction: column; gap: 10px; }
.side-list { display: flex; flex-direction: column; gap: 4px; max-height: calc(100vh - 260px); overflow: auto; }
.side-empty { padding: 14px 6px; text-align: center; }
.nav-item, .pi-item {
  all: unset; box-sizing: border-box; width: 100%; cursor: pointer; border-radius: 8px; padding: 8px 10px;
  border: 1px solid transparent;
}
.nav-item { display: flex; align-items: center; gap: 8px; font-weight: 600; }
.nav-item:hover, .pi-item:hover { background: var(--el-fill-color-light); }
.nav-item.on, .pi-item.on { background: var(--el-color-primary-light-9); border-color: var(--el-color-primary-light-7); }
.pi-top { display: flex; align-items: center; justify-content: space-between; font-weight: 600; }
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--el-color-success); }
.dot.closed { background: var(--el-text-color-placeholder); }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }
.box-main { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.kpi.hi { border-color: var(--el-color-primary-light-5); background: var(--el-color-primary-light-9); }
.sec-head { margin-bottom: 10px; }
.sec-head h3 { margin: 0; font-size: 15px; }
.grow { flex: 1; }
.pi-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.pi-head h3 { margin: 0; font-size: 20px; }
.pi-acts { display: flex; gap: 6px; flex-wrap: wrap; }
.gen-row { display: grid; grid-template-columns: 1.6fr 1.2fr 1fr 1fr auto; gap: 12px; align-items: end; }
.fld { display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: var(--el-text-color-regular); font-weight: 600; }
.fld :deep(.el-select), .fld :deep(.el-date-editor) { width: 100%; }
.fld.act .el-button { width: 100%; }
.bad :deep(.el-input__wrapper) { box-shadow: 0 0 0 1px var(--el-color-danger) inset; }
.preview {
  margin-top: 12px; padding: 10px 14px; border-radius: 8px; display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap;
  background: var(--el-color-primary-light-9); border: 1px solid var(--el-color-primary-light-7);
}
.preview b { font-size: 18px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); border-color: var(--el-border-color-lighter); }
.preview.empty b { color: var(--el-text-color-secondary); }
.preview .err { color: var(--el-color-danger); }
.closed-bar { background: var(--el-fill-color-light); color: var(--el-text-color-regular); }
.chip { display: inline-block; padding: 1px 8px; border-radius: 6px; background: var(--el-fill-color); }
.site-tag { display: inline-block; font-size: 11px; font-weight: 700; padding: 0 6px; margin-right: 6px; border-radius: 4px; background: var(--el-fill-color); }
.s-SZ-A5 { background: #e8f0fe; color: #1d4ed8; }
.s-SZ-B5 { background: #eef2ff; color: #4338ca; }
.s-SS { background: #ecfdf5; color: #047857; }
.s-X2-VN { background: #fff7ed; color: #c2410c; }
.s-X3-VN { background: #fdf2f8; color: #be185d; }
.voided { margin-top: 8px; }
.voided-table { margin-top: 6px; opacity: 0.8; }
.note { font-size: 12.5px; color: var(--el-text-color-secondary); line-height: 1.7; padding: 10px 14px; border-left: 3px solid var(--el-color-primary-light-5); background: var(--el-fill-color-lighter); border-radius: 0 8px 8px 0; }
.dlg-sub { margin-bottom: 12px; }
:deep(.click-row) { cursor: pointer; }
.print-head { display: none; }
@media (max-width: 960px) {
  .box-shell { grid-template-columns: 1fr; }
  .box-side { position: static; }
  .gen-row { grid-template-columns: 1fr 1fr; }
}
</style>

<style>
/* 打印只出本页内容：body 带 box0832-print（本页显示时加上，离开即去掉），其他页面的打印不受影响 */
@media print {
  body.box0832-print * { visibility: hidden; }
  body.box0832-print .box-print-area,
  body.box0832-print .box-print-area * { visibility: visible; }
  body.box0832-print .box-print-area { position: absolute; left: 0; top: 0; width: 100%; }
  body.box0832-print .box-print-area .no-print,
  body.box0832-print .box-print-area .page__head,
  body.box0832-print .box-print-area .kpi-grid,
  body.box0832-print .box-print-area .note { display: none !important; }
  body.box0832-print .box-print-area .print-head { display: block; margin-bottom: 10px; }
  body.box0832-print .box-print-area .print-head h1 { font-size: 18px; margin: 0 0 4px; }
  body.box0832-print .box-print-area .box-shell { display: block; }
  body.box0832-print .box-print-area .surface { border: 0; padding: 0; }
}
</style>
