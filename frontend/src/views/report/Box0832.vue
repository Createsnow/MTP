<template>
  <div class="page page--fill box-page box-print-area">
    <PageHead :title="t('box0832.title')" :desc="t('box0832.desc')">
      <el-button class="no-print" @click="openCreate"><el-icon><Plus /></el-icon><span>{{ t("box0832.newPi") }}</span></el-button>
    </PageHead>

    <!-- 打印时的抬头（屏幕上不显示） -->
    <div class="print-head">
      <h1>{{ cur ? t("box0832.printLedger") : t("box0832.printOverview") }}</h1>
      <div v-if="cur">
        {{ t("box0832.printLedgerSub", { customer, pi: cur.pi.pi_no, batches: cur.pi.batch_count, boxes: cur.pi.total, time: printStamp }) }}
      </div>
      <div v-else>{{ t("box0832.printOverviewSub", { customer, n: shownPis.length, time: printStamp }) }}</div>
      <div v-if="siteFilter">{{ t("box0832.printSite", { site: siteLabel(siteFilter) }) }}</div>
    </div>

    <!-- 第一行：切换订单 PI + 本 PI 概况 + 操作 -->
    <div class="surface bar no-print">
      <el-select v-model="picker" class="pi-pick" filterable :placeholder="t('box0832.switchPi')" @change="openPi">
        <el-option :value="ALL" :label="t('box0832.overview')">
          <span class="opt"><b>{{ t("box0832.overview") }}</b><span class="muted">{{ t("box0832.piCount", { n: ov.items.length }) }}</span></span>
        </el-option>
        <el-option v-for="p in ov.items" :key="p.pi_no" :value="p.pi_no" :label="p.pi_no">
          <span class="opt">
            <span class="mono">{{ p.pi_no }}</span>
            <span class="muted">{{ t("box0832.piMeta", { batches: p.batch_count, boxes: p.total }) }}<template v-if="p.status === 'closed'"> · {{ statusText(p.status) }}</template></span>
          </span>
        </el-option>
      </el-select>

      <template v-if="cur">
        <el-tag :type="isOpen ? 'success' : 'info'">{{ statusText(cur.pi.status) }}</el-tag>
        <div class="facts">
          <span><b class="num">{{ cur.pi.batch_count }}</b> {{ t("box0832.unitBatch") }}</span>
          <span><b class="num">{{ cur.pi.total }}</b> {{ t("box0832.unitBox") }}</span>
          <span>{{ t("box0832.maxNo") }} <b class="num">{{ maxText(cur.pi) }}</b></span>
          <span>{{ t("box0832.nextNo") }} <b class="num hi">{{ cur.pi.next_label }}</b></span>
          <span v-if="cur.by_site.length" class="muted sites">{{ bySiteText }}</span>
        </div>
        <span class="grow" />
        <el-button :loading="exporting" @click="exportXlsx(cur.pi.pi_no)"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
        <el-button @click="doPrint"><el-icon><Printer /></el-icon><span>{{ t("box0832.print") }}</span></el-button>
        <el-dropdown trigger="click" @command="onMore">
          <el-button><span>{{ t("box0832.more") }}</span><el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="status">{{ isOpen ? t("box0832.close") : t("box0832.reopen") }}</el-dropdown-item>
              <el-dropdown-item command="delete" divided class="danger-item">{{ t("box0832.deletePi") }}</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </template>
      <template v-else>
        <div class="facts">
          <span><b class="num">{{ ov.stats.orders }}</b> {{ t("box0832.unitPi") }}<span class="muted">{{ t("box0832.openOf", { n: ov.stats.open }) }}</span></span>
          <span><b class="num">{{ ov.stats.batches }}</b> {{ t("box0832.unitBatch") }}</span>
          <span><b class="num">{{ ov.stats.boxes }}</b> {{ t("box0832.unitBox") }}</span>
        </div>
        <span class="grow" />
        <el-button v-if="canLoadDemo" :loading="busy === 'demo'" @click="loadDemo"><el-icon><DataAnalysis /></el-icon><span>{{ t("box0832.loadDemo") }}</span></el-button>
        <el-button :loading="exporting" :disabled="!shownPis.length" @click="exportXlsx()"><el-icon><Download /></el-icon><span>{{ t("box0832.exportAll") }}</span></el-button>
        <el-button @click="doPrint"><el-icon><Printer /></el-icon><span>{{ t("box0832.print") }}</span></el-button>
      </template>
    </div>

    <!-- 第二行：录入下一批（一行录完，回车即生成） -->
    <div v-if="cur && isOpen" class="surface entry no-print">
      <label class="fld">
        <span>{{ t("box0832.site") }}</span>
        <el-select v-model="form.site_code" class="w-site" filterable :no-data-text="t('box0832.noDept')">
          <el-option-group v-for="g in deptGroups" :key="g.key" :label="g.region">
            <el-option v-for="s in g.sites" :key="s.code" :value="s.code" :label="optLabel(s)" />
          </el-option-group>
        </el-select>
      </label>
      <label class="fld">
        <span>{{ t("box0832.fillDate") }}</span>
        <el-date-picker v-model="form.fill_date" class="w-date" style="width: 150px" type="date" value-format="YYYY-MM-DD" :clearable="false" />
      </label>
      <label class="fld">
        <span>{{ t("box0832.qty") }}</span>
        <el-input ref="qtyEl" v-model="form.qty" class="w-qty" inputmode="numeric" :placeholder="t('box0832.qtyPh', { max: ov.qty_max })" :class="{ bad: !!qtyErr }"
          @keyup.enter="generate" />
      </label>
      <div class="preview" :class="{ empty: !qtyOk, err: !!qtyErr }">
        <template v-if="qtyOk">
          <span class="muted">{{ t("box0832.thisBatch") }}</span>
          <b class="mono">{{ cur.pi.next_label }} – {{ labelOf(cur.pi.pi_no, cur.pi.next_box_no + qtyNum - 1) }}</b>
          <span class="muted">{{ t("box0832.previewText", { n: qtyNum, max: labelOf(cur.pi.pi_no, cur.pi.next_box_no + qtyNum - 1), total: cur.pi.total + qtyNum }) }}</span>
        </template>
        <span v-else>{{ qtyErr || t("box0832.previewEmpty", { start: cur.pi.next_label }) }}</span>
      </div>
      <el-button type="primary" class="gen-btn" :loading="busy === 'gen'" @click="generate">{{ t("box0832.generate") }}</el-button>
    </div>
    <div v-else-if="cur" class="surface closed-bar no-print">
      <span>{{ t("box0832.closedBar") }}</span>
      <el-button size="small" :loading="busy === 'status'" @click="toggleStatus">{{ t("box0832.reopen") }}</el-button>
    </div>

    <!-- 主体：一张 PI 的批次台账 / 全部订单 PI -->
    <div v-loading="loading" class="surface fill">
      <template v-if="cur">
        <div class="toolbar no-print">
          <h3 class="sec">{{ t("box0832.ledger") }}</h3>
          <el-select v-model="siteSel" class="w-site-filter" size="small">
            <el-option :value="ALL" :label="t('box0832.allSites')" />
            <el-option-group v-for="g in siteGroups" :key="g.key" :label="g.region">
              <el-option v-for="s in g.sites" :key="s.code" :value="s.code" :label="optLabel(s)" />
            </el-option-group>
          </el-select>
          <span class="muted small">{{ ruleText }}</span>
          <span class="grow" />
          <el-checkbox v-if="cur.voided.length" v-model="showVoided" size="small">{{ t("box0832.withVoided", { n: cur.voided.length }) }}</el-checkbox>
          <el-button size="small" :disabled="!shownItems.length" @click="copyAll"><el-icon><DocumentCopy /></el-icon><span>{{ t("box0832.copyAll") }}</span></el-button>
        </div>
        <div class="fill-body no-print">
          <el-table :data="ledgerRows" size="small" height="100%" :empty-text="cur.items.length && siteFilter ? t('box0832.noSiteBatch', { site: siteLabel(siteFilter) }) : t('box0832.emptyLedger')" :row-class-name="ledgerRowClass"
            show-summary :summary-method="summary">
            <el-table-column :label="t('box0832.batch')" width="64"><template #default="{ row }"><span class="mono muted">{{ pad(row.batch_no) }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.site')" min-width="150">
              <template #default="{ row }"><template v-if="row.site_name !== row.site_code"><span class="site-tag" :class="`s-${row.site_code}`">{{ row.site_code }}</span></template>{{ row.site_name }}</template>
            </el-table-column>
            <el-table-column :label="t('box0832.fillDate')" width="104"><template #default="{ row }"><span class="num">{{ dot(row.fill_date) }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.qty')" align="right" width="80"><template #default="{ row }"><span class="num">{{ row.qty }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.cum')" align="right" width="92">
              <template #default="{ row }"><span v-if="row.cum !== null" class="num">{{ row.cum }}</span></template>
            </el-table-column>
            <el-table-column :label="t('box0832.range')" :min-width="ov.rule.label === 'pi' ? 210 : 130">
              <template #default="{ row }">
                <span class="chip mono" :class="{ gone: row.status !== 'valid' }">{{ row.range_label }}</span>
                <el-tag v-if="row.status !== 'valid'" size="small" type="info" class="void-tag">{{ t("box0832.voidedTag") }}</el-tag>
              </template>
            </el-table-column>
            <!-- 表尾合计（summary）按列序号填，插在箱号范围之前的列要同步改序号 -->
            <el-table-column :label="t('box0832.startNo')" :min-width="ov.rule.label === 'pi' ? 110 : 90"><template #default="{ row }"><span class="mono">{{ row.start_label }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.endNo')" :min-width="ov.rule.label === 'pi' ? 110 : 90"><template #default="{ row }"><span class="mono">{{ row.end_label }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.op')" min-width="150" show-overflow-tooltip>
              <template #default="{ row }">{{ who(row.created_name, row.created_by) }}</template>
            </el-table-column>
            <el-table-column :label="t('box0832.enteredAt')" width="170" class-name="nowrap">
              <template #default="{ row }">
                <span class="num">{{ fmt(row.created_at) }}</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('common.actions')" min-width="150" fixed="right" class-name="nowrap">
              <template #default="{ row }">
                <template v-if="row.status === 'valid'">
                  <el-button link type="primary" size="small" @click="copyRange(row)">{{ t("common.copy") }}</el-button>
                  <el-tooltip :disabled="canVoid(row)" :content="t('box0832.voidOnlyLast')" placement="top">
                    <span><el-button link type="danger" size="small" :disabled="!canVoid(row)" @click="voidBatch(row)">{{ t("box0832.void") }}</el-button></span>
                  </el-tooltip>
                </template>
                <el-tooltip v-else :content="t('box0832.voidedInfo', { who: who(row.voided_name, row.voided_by), time: fmt(row.voided_at) })" placement="top">
                  <span class="muted small">{{ t("box0832.voidedByShort", { who: who(row.voided_name, row.voided_by) }) }}</span>
                </el-tooltip>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <template v-else>
        <div class="toolbar no-print">
          <h3 class="sec">{{ t("box0832.piList") }}</h3>
          <el-input v-model="kw" class="w-kw" size="small" :placeholder="t('box0832.searchPi')" clearable prefix-icon="Search" />
          <el-select v-model="siteSel" class="w-site-filter" size="small">
            <el-option :value="ALL" :label="t('box0832.allSites')" />
            <el-option-group v-for="g in siteGroups" :key="g.key" :label="g.region">
              <el-option v-for="s in g.sites" :key="s.code" :value="s.code" :label="optLabel(s)" />
            </el-option-group>
          </el-select>
          <span v-if="siteFilter" class="small">{{ t("box0832.siteStats", siteStats) }}</span>
          <span class="muted small">{{ ruleText }}</span>
          <span class="grow" />
          <span class="muted small">{{ t("box0832.clickRow") }}</span>
        </div>
        <div class="fill-body no-print">
          <el-table :data="shownPis" size="small" height="100%" row-class-name="click-row" :empty-text="overviewEmpty"
            @row-click="(r: Box0832Pi) => openPi(r.pi_no)">
            <el-table-column :label="t('box0832.pi')" min-width="120"><template #default="{ row }"><b class="mono">{{ row.pi_no }}</b></template></el-table-column>
            <el-table-column :label="t('box0832.customer')" width="96"><template #default="{ row }"><span class="mono">{{ row.customer_code }}</span></template></el-table-column>
            <el-table-column :label="t('common.status')" width="96">
              <template #default="{ row }"><el-tag :type="row.status === 'open' ? 'success' : 'info'" size="small">{{ statusText(row.status) }}</el-tag></template>
            </el-table-column>
            <el-table-column :label="t('box0832.batches')" align="right" width="80"><template #default="{ row }"><span class="num">{{ row.batch_count }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.totalBoxes')" align="right" width="100"><template #default="{ row }"><span class="num">{{ row.total }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.maxNo')" align="right" :width="ov.rule.label === 'pi' ? 120 : 100"><template #default="{ row }"><span class="num">{{ maxText(row) }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.lastFill')" width="110"><template #default="{ row }"><span class="num">{{ dot(row.last_fill_date) }}</span></template></el-table-column>
            <el-table-column :label="t('box0832.siteDist')" min-width="240">
              <template #default="{ row }">
                <span v-for="x in siteSums(row)" :key="x.site_code" class="dist"><span class="site-tag" :class="`s-${x.site_code}`">{{ shortOf(x.site_code) }}</span><span class="num">{{ t("box0832.siteSum", { qty: x.qty, n: x.batches }) }}</span></span>
                <span v-if="!siteSums(row).length" class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('box0832.lastChange')" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">
                <span v-if="row.updated_at">{{ who(row.updated_name, row.updated_by) }} · <span class="num">{{ fmt(row.updated_at) }}</span></span>
                <span v-else class="muted">{{ who(row.created_name, row.created_by) }} · <span class="num">{{ fmt(row.created_at) }}</span></span>
              </template>
            </el-table-column>
            <el-table-column width="70" align="right">
              <template #default><el-icon class="go"><ArrowRight /></el-icon></template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <!-- 打印用的普通表格：不受屏幕上表格定高、滚动的影响，多页时每页重复表头 -->
      <table v-if="cur" class="print-table">
        <thead>
          <tr>
            <th>{{ t("box0832.batch") }}</th><th>{{ t("box0832.site") }}</th><th>{{ t("box0832.fillDate") }}</th><th class="r">{{ t("box0832.qty") }}</th>
            <th class="r">{{ t("box0832.cum") }}</th><th>{{ t("box0832.range") }}</th><th>{{ t("box0832.startNo") }}</th><th>{{ t("box0832.endNo") }}</th><th>{{ t("box0832.op") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="b in shownItems" :key="b.id">
            <td>{{ pad(b.batch_no) }}</td><td>{{ siteLabel(b.site_code) }}</td><td>{{ dot(b.fill_date) }}</td><td class="r">{{ b.qty }}</td>
            <td class="r">{{ b.cum }}</td><td>{{ b.range_label }}</td><td>{{ b.start_label }}</td><td>{{ b.end_label }}</td><td>{{ who(b.created_name, b.created_by) }}</td>
          </tr>
        </tbody>
        <tfoot v-if="shownItems.length">
          <tr><td colspan="3">{{ t("box0832.sumLabel", { n: shownItems.length }) }}</td><td class="r">{{ shownQty }}</td><td class="r">{{ siteFilter ? "" : cur.pi.total }}</td><td>{{ spanText }}</td><td colspan="3" /></tr>
        </tfoot>
      </table>
      <table v-else class="print-table">
        <thead>
          <tr>
            <th>{{ t("box0832.pi") }}</th><th>{{ t("box0832.customer") }}</th><th>{{ t("common.status") }}</th><th class="r">{{ t("box0832.batches") }}</th>
            <th class="r">{{ t("box0832.totalBoxes") }}</th><th class="r">{{ t("box0832.maxNo") }}</th><th>{{ t("box0832.lastFill") }}</th><th>{{ t("box0832.siteDist") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in shownPis" :key="p.pi_no">
            <td>{{ p.pi_no }}</td><td>{{ p.customer_code }}</td><td>{{ statusText(p.status) }}</td><td class="r">{{ p.batch_count }}</td>
            <td class="r">{{ p.total }}</td><td class="r">{{ maxText(p) }}</td><td>{{ dot(p.last_fill_date) }}</td><td>{{ siteSumText(p) }}</td>
          </tr>
        </tbody>
        <tfoot v-if="shownPis.length">
          <tr><td colspan="3">{{ t("box0832.printTotal", { n: shownPis.length }) }}</td><td class="r">{{ shownStats.batches }}</td><td class="r">{{ shownStats.boxes }}</td><td colspan="3" /></tr>
        </tfoot>
      </table>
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
 * - 单列布局：第一行切换订单 PI（下拉可搜索）并显示本 PI 概况与操作；第二行一行录完下一批（回车即生成）；
 *   下面的批次台账占满剩余高度。不选 PI 时显示全部订单 PI（点行进入）；
 * - 每张 PI 的箱号各自从 1 起、只在本 PI 内连续：起止箱号由后端在 PI 行锁内计算（页面只预览）；
 * - 操作人就是登录账户（后端取登录态记到批次上），页面不填；
 * - 每次「生成箱号」带幂等键：网络重试、连点不会多生成一段号（成功后才换新键）；
 * - 只能作废最新一批（号段回收）；已结单的 PI 只读；有有效批次的 PI 不能删；
 * - 导出 xlsx（一张 / 全部 PI）、打印（只打印本页的台账）、复制号段。
 * - 2026-12-17：厂区改为生产部门：录入行、筛选的下拉取「组织管理 → 生产部门」的部门名称（按生产组织分组），
 *   批次记部门名称（接口字段 site_code 不变）；旧批次的原厂区等不在部门里的值列在「历史」分组，只供筛选、不能登记；
 * - 2026-12-16：厂区筛选（台账、PI 清单共用，默认全部厂区）：只筛显示、导出、打印、复制，号段仍按 PI 计算；
 *   显示口径与 demo 一致：当前最大箱号、累计箱号、预览「生成后最大箱号 · PI 总箱数」、厂区分布「N 箱 / N 批」；
 *   系统管理员、管理员可「载入示例数据」（demo 的 3 张 PI，已存在的跳过）。
 * 所有页面账户都可用（不按授权组织过滤），与号池、MES 接口无关。
 */
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox, type InputInstance } from "element-plus";
import { api, urls } from "@/api";
import type { Box0832Batch, Box0832Detail, Box0832Overview, Box0832Pi, Box0832Site, Box0832SiteSum } from "@/types/api";
import { boxLabel, boxRange } from "@/boxLabel.js";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { copyText } from "@/utils/clipboard";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";
import { useAuthStore } from "@/stores/auth";

const { t } = useI18n();
const auth = useAuthStore();
const { fmt } = useTime();
const route = useRoute();
const router = useRouter();

/** 下拉里「全部订单」的取值（PI 编号不会是它） */
const ALL = "*";

const ov = ref<Box0832Overview>({
  customer_code: "0832",
  items: [],
  stats: { orders: 0, open: 0, batches: 0, boxes: 0 },
  sites: [],
  next_pi: "",
  qty_max: 9999,
  rule: { scope: "pi", start_no: 1, qty_max: 9999, label: "plain", width: 4 },
});
const customer = computed(() => ov.value.customer_code);
const loading = ref(false);
const busy = ref<"" | "gen" | "status" | "delete" | "create" | "void" | "demo">("");
const exporting = ref(false);
const kw = ref("");
/** 当前打开的 PI（空 = 全部订单）；放在地址栏 ?pi= 里，刷新、收藏后还在同一张 PI */
const active = ref(typeof route.query.pi === "string" ? route.query.pi : "");
const picker = ref(active.value || ALL);
const cur = ref<Box0832Detail | null>(null);
const showVoided = ref(false);
/** 生产部门筛选（空 = 全部生产部门，默认）：台账、PI 清单共用；只筛显示，号段仍按 PI 计算 */
const siteFilter = ref("");
/** 生产部门筛选的取值：「全部生产部门」用 ALL（空串在下拉里会当成没选、显示占位文字） */
const siteSel = computed({
  get: () => siteFilter.value || ALL,
  set: (v: string) => (siteFilter.value = v === ALL ? "" : v),
});
/** 载入示例数据：系统管理员、管理员（后端同样只放这两个角色） */
const canLoadDemo = computed(() => auth.isAdmin || auth.isManager);

/** PI 清单：按 PI 搜索；筛了厂区时只列在这个厂区有有效批次的 PI */
const shownPis = computed(() => {
  const k = kw.value.trim().toUpperCase();
  const site = siteFilter.value;
  return ov.value.items.filter(
    (p) => (!k || p.pi_no.includes(k)) && (!site || (p.by_site || []).some((x) => x.site_code === site)),
  );
});
/** PI 清单当前显示的合计（打印表尾用）：筛了厂区时只算这个厂区的批次、箱数 */
const shownStats = computed(() => {
  let batches = 0;
  let boxes = 0;
  for (const p of shownPis.value) {
    for (const x of siteSums(p)) {
      batches += x.batches;
      boxes += x.qty;
    }
  }
  return { batches, boxes };
});
const siteStats = computed(() => ({ site: siteLabel(siteFilter.value), n: shownPis.value.length, ...shownStats.value }));
const overviewEmpty = computed(() => {
  if (kw.value) return t("box0832.noMatch", { kw: kw.value });
  if (siteFilter.value && ov.value.items.length) return t("box0832.noSitePi", { site: siteLabel(siteFilter.value) });
  return t("box0832.noPi");
});
const isOpen = computed(() => cur.value?.pi.status === "open");
/** 下拉分组：生产部门按生产组织分组；批次里已有、但不在部门名称里的值（原厂区等）放在最后的「历史」分组 */
const groupSites = (list: Box0832Site[]) => {
  const out: { key: string; region: string; sites: Box0832Site[] }[] = [];
  for (const s of list) {
    const key = s.legacy ? "legacy" : `org:${s.region}`;
    let g = out.find((x) => x.key === key);
    if (!g) out.push((g = { key, region: s.legacy ? t("box0832.legacySites") : s.region, sites: [] }));
    g.sites.push(s);
  }
  return out;
};
/** 筛选用：全部（含历史分组） */
const siteGroups = computed(() => groupSites(ov.value.sites));
/** 录入行用：只有现在的生产部门（历史分组不能再登记） */
const deptGroups = computed(() => groupSites(ov.value.sites.filter((s) => !s.legacy)));
/** 厂区分布（同 demo）：A栋5楼 177 箱 / 1 批 · B栋5楼 60 箱 / 1 批 */
const bySiteText = computed(() =>
  (cur.value?.by_site || [])
    .map((x) => t("box0832.bySite", { site: shortOf(x.site_code), qty: x.qty, n: x.batches }))
    .join(" · "),
);
const bySite = (b: Box0832Batch) => !siteFilter.value || b.site_code === siteFilter.value;
/** 台账里当前显示的有效批次（按厂区筛选）；累计箱号、号段都是本 PI 的原值，不因筛选重算 */
const shownItems = computed<Box0832Batch[]>(() => (cur.value?.items || []).filter(bySite));
const shownQty = computed(() => shownItems.value.reduce((n, b) => n + b.qty, 0));
/** 台账行：有效批次按批次序号；勾选「含已作废」时把作废的批次按批次序号插在中间（灰显、划线） */
const ledgerRows = computed<Box0832Batch[]>(() => {
  if (!cur.value) return [];
  if (!showVoided.value) return shownItems.value;
  return [...shownItems.value, ...cur.value.voided.filter(bySite)].sort((a, b) => a.batch_no - b.batch_no || a.id - b.id);
});
const ledgerRowClass = ({ row }: { row: Box0832Batch }) => (row.status === "valid" ? "" : "voided-row");

/** 按编号规则显示箱号（与后端 box_rule 同一算法；库里存的是整数） */
const labelOf = (pi: string, n: number) => boxLabel(ov.value.rule, pi, n);
/** 编号规则说明（台账、PI 清单的工具栏上） */
const ruleText = computed(() => {
  const r = ov.value.rule;
  return t("box0832.ruleLine", {
    scope: r.scope === "customer" ? t("box0832.ruleScopeCustomer") : t("box0832.ruleScopePi"),
    start: r.start_no,
    max: r.qty_max,
    label: r.label === "pi" ? t("box0832.ruleLabelPi", { eg: boxLabel(r, `${customer.value}-2534`, 30) }) : "",
  });
});
/** 表尾号段：按 PI 独立编号时是第一批起始到最后一批结束（首尾相接，同 demo 的 1-合计）；
 * 按客户连续时本 PI 的号段不连续、筛了厂区时显示的批次不连续，都不显示 */
const spanText = computed(() => {
  const items = cur.value?.items || [];
  if (!items.length || ov.value.rule.scope !== "pi" || siteFilter.value) return "";
  return boxRange(ov.value.rule, items[0].pi_no, items[0].start_no, items[items.length - 1].end_no);
});

const pad = (n: number) => String(n).padStart(2, "0");
const dot = (d: string | null | undefined) => (d ? d.replace(/-/g, ".") : "—");
const who = (name: string | null, no: string | null) => (name && name !== no ? `${name}（${no}）` : no || name || "—");
const statusText = (s: string) => (s === "open" ? t("box0832.statusOpen") : t("box0832.statusClosed"));
const shortOf = (code: string) => ov.value.sites.find((s) => s.code === code)?.short || code;
/** 下拉项、打印里的名称：生产部门只显示名称；原厂区显示「名称（编码）」 */
const optLabel = (s: Box0832Site) => (s.name === s.code ? s.name : `${s.name}（${s.code}）`);
const siteLabel = (code: string) => {
  const s = ov.value.sites.find((x) => x.code === code);
  return s ? optLabel(s) : code;
};
/** 当前最大箱号（同 demo：还没有批次时为 0） */
const maxText = (p: Box0832Pi) => (p.batch_count ? p.max_label : "0");
/** PI 清单的生产部门分布：不筛选时列出该 PI 的全部生产部门，筛了生产部门时只列这个部门 */
const siteSums = (p: Box0832Pi): Box0832SiteSum[] =>
  (p.by_site || []).filter((x) => !siteFilter.value || x.site_code === siteFilter.value);
const siteSumText = (p: Box0832Pi) =>
  siteSums(p).map((x) => t("box0832.bySite", { site: shortOf(x.site_code), qty: x.qty, n: x.batches })).join(" · ");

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
}

async function loadDetail() {
  if (!active.value) {
    cur.value = null;
    return;
  }
  try {
    cur.value = await api.box0832Detail(active.value);
  } catch {
    // PI 已被别人删了：回到全部订单
    cur.value = null;
    active.value = "";
    picker.value = ALL;
    router.replace({ query: {} });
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

function openPi(value: string) {
  const pi = value === ALL ? "" : value;
  picker.value = pi || ALL;
  if (pi === active.value) return;
  active.value = pi;
  showVoided.value = false;
  resetForm();
  router.replace({ query: pi ? { ...route.query, pi } : {} });
  loading.value = true;
  loadDetail()
    .then(() => focusQty())
    .finally(() => (loading.value = false));
}

// ---------------------------------------------------------------- 生成下一批

const form = reactive({ site_code: "", fill_date: today(), qty: "", idem_key: newKey() });
const qtyEl = ref<InputInstance>();

function resetForm() {
  form.qty = "";
  form.fill_date = today();
  form.idem_key = newKey();
}

async function focusQty() {
  await nextTick();
  qtyEl.value?.focus();
}

/** 新打开一张 PI：生产部门默认取上一批的生产部门（上一批是历史分组里的值时不取）；
 * 没有可取的就保留当前所选，当前所选也不在部门里时取第一个部门 */
function pickDept(useLast: boolean) {
  const depts = ov.value.sites.filter((s) => !s.legacy);
  const has = (code: string) => depts.some((s) => s.code === code);
  const last = cur.value?.items[cur.value.items.length - 1];
  if (useLast && last && has(last.site_code)) form.site_code = last.site_code;
  else if (!has(form.site_code)) form.site_code = depts.length ? depts[0].code : "";
}
watch(
  () => cur.value?.pi.pi_no,
  () => pickDept(true),
);
/** 部门清单载入 / 刷新后：当前所选不在部门里（还没载入、金蝶改了名）才重新取，不打断正在选的 */
watch(
  () => ov.value.sites,
  () => pickDept(false),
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
  busy.value = "gen";
  const pi = cur.value.pi.pi_no;
  try {
    const r = await api.box0832Generate(pi, {
      site_code: form.site_code,
      fill_date: form.fill_date || today(),
      qty: qtyNum.value,
      idem_key: form.idem_key,
    });
    // 成功后才换新的幂等键：请求失败（含超时）时再点一次用的还是同一个键，后端返回原批次，不会多出一段号
    form.idem_key = newKey();
    form.qty = "";
    const b = r.batch;
    // 筛着别的生产部门时新批次看不到：回到全部生产部门
    if (siteFilter.value && siteFilter.value !== b.site_code) siteFilter.value = "";
    if (r.duplicate) ElMessage.info(t("box0832.duplicate", { range: b.range_label }));
    else ElMessage.success(t("box0832.generated", { pi, range: b.range_label, n: b.qty }));
    if (r.earlier_than) ElMessage.warning(t("box0832.earlier", { date: dot(r.earlier_than) }));
    await reload();
    await focusQty();
  } finally {
    busy.value = "";
  }
}

// ---------------------------------------------------------------- 台账操作

/** 只能作废最新一张有效批次，且 PI 进行中 */
const canVoid = (b: Box0832Batch) => isOpen.value && !!cur.value && cur.value.items[cur.value.items.length - 1]?.id === b.id;

async function voidBatch(b: Box0832Batch) {
  if (!cur.value) return;
  const pi = cur.value.pi.pi_no;
  try {
    await ElMessageBox.confirm(
      t("box0832.voidConfirm", {
        pi,
        no: pad(b.batch_no),
        site: b.site_name,
        n: b.qty,
        range: b.range_label,
        op: who(b.created_name, b.created_by),
        start: b.start_label,
      }),
      t("box0832.voidTitle"),
      { type: "warning", confirmButtonText: t("box0832.void"), confirmButtonClass: "el-button--danger" },
    );
  } catch {
    return;
  }
  busy.value = "void";
  try {
    await api.box0832Void(pi, b.id);
    ElMessage.warning(t("box0832.voided", { start: b.start_label }));
    await reload();
  } finally {
    busy.value = "";
  }
}

function onMore(cmd: string) {
  if (cmd === "status") toggleStatus();
  else if (cmd === "delete") deletePi();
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
    if (isOpen.value) await focusQty();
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
    picker.value = ALL;
    router.replace({ query: {} });
    await reload();
  } finally {
    busy.value = "";
  }
}

async function copyRange(b: Box0832Batch) {
  const s = b.range_label;
  if (await copyText(s)) ElMessage.success(t("box0832.copied", { text: s }));
  else ElMessage.error(t("common.copyFailed"));
}

async function copyAll() {
  const items = shownItems.value;
  if (!items.length) return;
  const s = items.map((b) => b.range_label).join(", ");
  if (await copyText(s)) ElMessage.success(t("box0832.copiedAll", { n: items.length }));
  else ElMessage.error(t("common.copyFailed"));
}

/** 表尾合计（只算有效批次，同 demo：合计 N 批、箱数、累计箱号、号段 1-合计）；
 * 筛了厂区时只合计这个厂区的批次、箱数，累计箱号与号段不显示（筛出的批次不连续） */
function summary({ columns }: { columns: unknown[] }) {
  const p = cur.value?.pi;
  const out = columns.map(() => "");
  if (!p || !shownItems.value.length) return out;
  out[0] = t("box0832.sum");
  out[1] = t("box0832.sumBatches", { n: shownItems.value.length });
  out[3] = String(shownQty.value);
  out[4] = siteFilter.value ? "" : String(p.total);
  out[5] = spanText.value;
  return out;
}

async function exportXlsx(pi?: string) {
  exporting.value = true;
  try {
    const site = siteFilter.value;
    const name = (pi ? `0832箱号登记_${pi}` : "0832箱号登记_全部订单") + (site ? `_${site}` : "");
    await downloadWithToken(urls.box0832Export(pi, site), `${name}.xlsx`);
  } catch (e) {
    ElMessage.error((e as Error).message);
  } finally {
    exporting.value = false;
  }
}

// ---------------------------------------------------------------- 载入示例数据（需求 demo 的 3 张 PI）

async function loadDemo() {
  try {
    await ElMessageBox.confirm(t("box0832.loadDemoConfirm"), t("box0832.loadDemo"), { type: "info" });
  } catch {
    return;
  }
  busy.value = "demo";
  try {
    const r = await api.box0832LoadDemo();
    if (r.created.length)
      ElMessage.success(t("box0832.loadDemoDone", { pis: r.created.join("、"), batches: r.batches, boxes: r.boxes }));
    if (r.skipped.length) ElMessage.warning(t("box0832.loadDemoSkipped", { pis: r.skipped.join("、") }));
    await reload();
  } finally {
    busy.value = "";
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
  await reload();
  if (cur.value && isOpen.value) await focusQty();
});
onActivated(() => markPrint(true));
onDeactivated(() => markPrint(false));
onBeforeUnmount(() => markPrint(false));
usePageRefresh(reload);
</script>

<style scoped>
.box-page { gap: 12px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }
.num { font-variant-numeric: tabular-nums; }
.grow { flex: 1; }
.small { font-size: 12px; }

/* 第一行：PI 切换 + 概况 + 操作 */
.bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 10px 16px; }
.pi-pick { width: 230px; }
.pi-pick :deep(.el-select__selected-item), .pi-pick :deep(.el-select__placeholder) { font-weight: 700; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.opt { display: flex; justify-content: space-between; gap: 16px; }
.facts { display: flex; align-items: baseline; gap: 18px; flex-wrap: wrap; color: var(--el-text-color-regular); }
.facts b { font-size: 18px; color: var(--el-text-color-primary); margin-right: 2px; }
.facts b.hi { color: var(--el-color-primary); }
.facts .sites { font-size: 12px; }
:deep(.danger-item) { color: var(--el-color-danger); }

/* 第二行：一行录入 */
.entry { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; padding: 10px 16px; border-color: var(--el-color-primary-light-7); }
.fld { display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--el-text-color-regular); white-space: nowrap; }
.w-site { width: 200px; }
.w-qty { width: 130px; }
.w-kw { width: 200px; }
.w-site-filter { width: 190px; }
.dist { display: inline-flex; align-items: center; margin-right: 10px; white-space: nowrap; }
.bad :deep(.el-input__wrapper) { box-shadow: 0 0 0 1px var(--el-color-danger) inset; }
.preview {
  flex: 1; min-width: 260px; display: flex; align-items: baseline; gap: 8px; padding: 6px 12px; border-radius: 8px;
  background: var(--el-color-primary-light-9); white-space: nowrap; overflow: hidden;
}
.preview b { font-size: 18px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.preview.err { color: var(--el-color-danger); }
.gen-btn { min-width: 110px; }
.closed-bar { display: flex; align-items: center; gap: 12px; padding: 10px 16px; background: var(--el-fill-color-light); color: var(--el-text-color-regular); }

/* 主体表格 */
.toolbar { margin-bottom: 8px; }
.toolbar .sec { margin: 0; font-size: 15px; }
.chip { display: inline-block; padding: 1px 8px; border-radius: 6px; background: var(--el-fill-color); }
.chip.gone { text-decoration: line-through; color: var(--el-text-color-secondary); }
.void-tag { margin-left: 6px; }
:deep(.voided-row) { color: var(--el-text-color-placeholder); }
.site-tag { display: inline-block; font-size: 11px; font-weight: 700; padding: 0 6px; margin-right: 6px; border-radius: 4px; background: var(--el-fill-color); }
.s-SZ-A5 { background: #e8f0fe; color: #1d4ed8; }
.s-SZ-B5 { background: #eef2ff; color: #4338ca; }
.s-SS { background: #ecfdf5; color: #047857; }
.s-X2-VN { background: #fff7ed; color: #c2410c; }
.s-X3-VN { background: #fdf2f8; color: #be185d; }
:deep(.click-row) { cursor: pointer; }
:deep(.nowrap .cell) { white-space: nowrap; }
.go { color: var(--el-text-color-placeholder); }
.dlg-sub { margin-bottom: 12px; }
.print-head, .print-table { display: none; }
@media (max-width: 1199px) {
  .preview { flex-basis: 100%; order: 9; }
}
</style>

<style>
/* 打印只出本页：body 带 box0832-print（本页显示时加上，离开即去掉），其他页面的打印不受影响。
   不在本页祖先链上的元素都不显示；祖先放开定高与滚动，打印用的普通表格分页时每页重复表头 */
@media print {
  body.box0832-print *:not(:has(.box-print-area)):not(.box-print-area):not(.box-print-area *) { display: none !important; }
  body.box0832-print *:has(.box-print-area) {
    display: block !important; height: auto !important; min-height: 0 !important; max-height: none !important;
    overflow: visible !important; position: static !important; margin: 0 !important; padding: 0 !important;
    width: auto !important; border: 0 !important; box-shadow: none !important; background: none !important;
  }
  body.box0832-print, body.box0832-print .box-print-area { background: #fff !important; }
  body.box0832-print .box-print-area { display: block !important; height: auto !important; padding: 0 !important; }
  body.box0832-print .box-print-area .no-print,
  body.box0832-print .box-print-area .page__head { display: none !important; }
  body.box0832-print .box-print-area .surface { border: 0; padding: 0; height: auto; }
  body.box0832-print .box-print-area .print-head { display: block; margin-bottom: 10px; }
  body.box0832-print .box-print-area .print-head h1 { font-size: 18px; margin: 0 0 4px; }
  body.box0832-print .box-print-area .print-table { display: table; width: 100%; border-collapse: collapse; font-size: 12px; }
  body.box0832-print .box-print-area .print-table th,
  body.box0832-print .box-print-area .print-table td { border: 1px solid #999; padding: 4px 6px; text-align: left; }
  body.box0832-print .box-print-area .print-table .r { text-align: right; }
  body.box0832-print .box-print-area .print-table thead { display: table-header-group; }
  body.box0832-print .box-print-area .print-table tfoot td { font-weight: 700; }
  body.box0832-print .box-print-area .print-table tr { break-inside: avoid; }
}
</style>
