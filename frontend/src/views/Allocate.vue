<template>
  <div class="page page--fill">
    <PageHead :title="t('allocate.title')" :desc="t('allocate.desc')">
      <span class="muted">{{ t("allocate.summary", { pending: num(list.summary.pending_alloc), unbatched: num(list.summary.unbatched) }) }}</span>
    </PageHead>

    <div class="split fill">
      <!-- 左：两个页签都按 PI 列出、可展开该页签的单据（按 PI / 单据编号筛选） -->
      <div class="surface pane list-pane" :style="{ width: `${listPaneW}px` }">
        <div class="toolbar">
          <el-radio-group v-model="tab" size="small" @change="loadList()">
            <el-radio-button v-for="v in TABS" :key="v" :value="v">{{ t(`allocate.tab.${v}`) }}</el-radio-button>
          </el-radio-group>
          <el-input v-model="q" class="kw" size="small" :placeholder="t('allocate.search')" clearable prefix-icon="Search" @keyup.enter="loadList()" @clear="loadList()" />
        </div>
        <!-- 每页条数按高度算，正好放满；展开单据后放不下时表格内滚动、表头不动；处理时间近的在前 -->
        <div ref="listBox" class="list-box">
          <el-table v-loading="listLoading" :data="list.items" size="small" height="100%" class="fit-table" :row-key="rowKey" highlight-current-row
            :expand-row-keys="openPis" :tree-props="{ children: 'children' }" @expand-change="(row: any, on: any) => toggleOpen(row.pi_no, !!on)"
            :row-class-name="({ row }: any) => (isCurrent(row) ? 'current-row' : '')" :empty-text="t('common.empty')" @row-click="pick">
            <!-- PI / 单据编号：完整显示、不截断，列宽按本页的 PI、单据编号量出（listCodeW），左侧宽度随之放宽 -->
            <el-table-column :label="t('allocate.piOrBill')" :min-width="listCodeW">
              <template #default="{ row }">
                <template v-if="row.children"><b>{{ row.pi_no }}</b><span class="muted bill-n">{{ row.children.length }}</span></template>
                <span v-else>{{ row.bill_no }}</span>
              </template>
            </el-table-column>
            <!-- SN 数量：表头与右侧单据物料行统一（allocate.snQty）；列宽至少放下表头，不截断 -->
            <el-table-column :label="t('allocate.snQty')" align="right" :width="listQtyW">
              <template #default="{ row }"><span class="num">{{ num(row.qty) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('common.status')" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="STATE_TAG[row.state as BillState]" disable-transitions>{{ t(`allocate.state.${row.state}`) }}</el-tag>
              </template>
            </el-table-column>
          </el-table>
        </div>
        <el-pagination class="pager" small layout="total, prev, pager, next" :total="list.total" :page-size="listRows"
          :current-page="page" @current-change="(p: number) => loadList(false, p)" />
      </div>

      <!-- 右：所选 PI（全部单据）或单据的分配与推送（待分配页签）/ 已分配的号（已分配页签） -->
      <div v-loading="ctxLoading" class="surface pane detail-pane">
        <!-- 已分配页签：左侧点了 PI 或单据才显示，只有一个页签，头部为筛选框，下面逐枚列出 SN -->
        <template v-if="tab === 'ALLOCATED'">
          <div v-if="pi" class="tabs-wrap">
            <AllocatedPane ref="allocated" :pi="pi" :bill="bill" />
            <!-- 页签右上角：所选单据（或 PI）最近的分配时间、去生成（带 PI 到 SN 生成页） -->
            <div class="tabs-extra">
              <span v-if="allocated?.allocatedAt" class="muted num alloc-at">{{ t("allocate.allocatedAt") }} {{ fmtTime(allocated.allocatedAt) }}</span>
              <el-button type="primary" plain size="small" @click="goGenerate(pi)">{{ t("allocate.goGenerate") }}<el-icon class="el-icon--right"><Right /></el-icon></el-button>
            </div>
          </div>
          <p v-else class="muted empty">{{ list.items.length ? t("allocate.pickPi") : t("common.empty") }}</p>
        </template>
        <p v-else-if="!ctx" class="muted empty">{{ list.items.length ? t("allocate.pickPi") : t("common.empty") }}</p>
        <template v-else>
          <div class="dh">
            <div class="dh-title">
              <b>{{ ctx.pi_no }}</b><template v-if="bill"><span class="muted">/</span><b>{{ bill }}</b></template>
              <span class="muted">{{ t("common.customer") }} {{ ctx.customer_code || "—" }}</span>
              <span class="push" />
              <!-- 与 PI、客户编码同行的右上角：去生成（带本 PI 到 SN 生成页）；本 PI 还有可生成额度时左侧提示枚数 -->
              <span v-if="ctx.summary.quota" class="muted quota">{{ t("allocate.quotaLeft", { n: num(ctx.summary.quota) }) }}</span>
              <el-button type="primary" plain size="small" @click="goGenerate(ctx.pi_no)">{{ t("allocate.goGenerate") }}<el-icon class="el-icon--right"><Right /></el-icon></el-button>
            </div>
            <div v-if="bill" class="kv">
              <span>{{ t("allocate.snQty") }} <b class="num">{{ num(sum("qty")) }}</b></span>
              <span>{{ t("generate.pendingAlloc") }} <b class="num">{{ num(sum("pending_alloc")) }}</b></span>
              <span>{{ t("allocate.unbatched") }} <b class="num">{{ num(sum("to_push") - sum("failed")) }}</b></span>
              <span>{{ t("allocate.failedQty") }} <b class="num">{{ num(sum("failed")) }}</b></span>
            </div>
            <div v-else class="kv">
              <span>{{ t("generate.generated") }} <b class="num">{{ num(ctx.summary.generated_qty) }}</b></span>
              <span v-if="ctx.summary.transferred_in">{{ t("generate.transferredIn") }} <b class="num">{{ num(ctx.summary.transferred_in) }}</b></span>
              <span>{{ t("generate.pendingAlloc") }} <b class="num">{{ num(ctx.summary.pending_alloc) }}</b></span>
              <span>{{ t("generate.allocated") }} <b class="num">{{ num(ctx.summary.allocated_qty) }}</b></span>
              <span>{{ t("allocate.unbatched") }} <b class="num">{{ num(ctx.summary.unbatched) }}</b></span>
              <span v-if="ctx.summary.suspended" class="warn">{{ t("generate.suspendedQty", { n: num(ctx.summary.suspended) }) }}</span>
            </div>
          </div>

          <!-- 单据物料行：勾选有待分配号的物料行为范围，不勾选 = 左侧所选的 PI 或单据；单据头、物料行都带推送进度条；
               列依次为附件项次、物料编码、ERP行号、订单数量、客户 P/N、十进制流水号、SN 数量、SN 范围、推送进度、分到；
               单据内物料行按附件项次从小到大（bills）；各列（推送进度除外）单行完整显示、不截断，列宽按内容量出，放不下时表格左右滑动 -->
          <section v-if="bills.length" class="box lines-box">
            <div class="box-h">
              <b>{{ t("allocate.linesTitle") }}</b>
              <span class="push" />
              <el-button link type="primary" size="small" @click="foldAll(false)">{{ t("common.expandAll") }}</el-button>
              <el-button link type="primary" size="small" @click="foldAll(true)">{{ t("common.collapseAll") }}</el-button>
            </div>
            <!-- 按单据分组，点单据头展开 / 收起；收起只隐藏，勾选保留（勾选记在 pickedKeys，不在表格里） -->
            <div class="bills">
              <div ref="linesBox" class="bills-in">
                <div v-for="b in bills" :key="b.bill_no" class="bill" :class="{ focus: b.bill_no === bill }" :data-bill="b.bill_no">
                  <div class="bill-h" :title="isFolded(b.bill_no) ? t('common.expand') : t('common.collapse')" @click="toggleFold(b.bill_no)">
                    <el-icon class="fold" :class="{ open: !isFolded(b.bill_no) }"><ArrowRight /></el-icon>
                    <b>{{ b.bill_no }}</b>
                    <!-- 单据所属的生产组织名称（小号加粗；不是「分到的生产组织」列，转组织后两者可不同） -->
                    <b v-if="b.org" class="bill-org">{{ b.org }}</b>
                    <el-tag size="small" :type="STATE_TAG[b.state]" disable-transitions>{{ t(`allocate.state.${b.state}`) }}</el-tag>
                    <span class="muted num">{{ t("allocate.billCounts", { n: b.lines.length, qty: num(b.qty) }) }}</span>
                    <el-tag v-if="marks.get(b.bill_no)?.n" size="small" disable-transitions>{{ t("allocate.billPicked", { n: marks.get(b.bill_no)!.n }) }}</el-tag>
                    <span class="push" />
                    <span class="prog">
                      <el-progress :percentage="progressOf(b).pct" :status="PROG_STATUS[progressOf(b).state]" :show-text="false" :stroke-width="8" />
                      <span class="prog-t" :class="{ err: progressOf(b).state === 'FAILED' }">{{ progLabel(b) }}</span>
                    </span>
                  </div>
                  <!-- 只渲染滚动到的附近几十行，其余等高占位（useRowWindow）；收起的单据不渲染 -->
                  <div v-if="!isFolded(b.bill_no)" :data-rows="b.bill_no" :style="rowsWin.holdStyle(b.bill_no)">
                    <!-- 放不下时左右滑动：横向滚动条一直显示（scrollbar-always-on），不用鼠标移上去才出现 -->
                    <el-table v-if="winRows(b)" :data="winRows(b)!" size="small" class="lines" row-key="key" scrollbar-always-on>
                      <el-table-column width="40" class-name="el-table-column--selection" label-class-name="el-table-column--selection">
                        <template #header>
                          <el-checkbox size="small" :model-value="!!marks.get(b.bill_no)?.all" :indeterminate="!!marks.get(b.bill_no)?.some"
                            @change="onPickAll(b)" />
                        </template>
                        <template #default="{ row }">
                          <el-checkbox size="small" :model-value="pickedKeys.has(row.key)" :disabled="!pickable(row)" @change="(v: any) => onPick(row, !!v)" />
                        </template>
                      </el-table-column>
                      <!-- 附件项次：表头与值单行完整显示、不折行，列宽按表头与本 PI 各行的值量出（attachW） -->
                      <el-table-column :label="t('common.attachNo')" :min-width="attachW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }">{{ row.attach_no || "—" }}</template>
                      </el-table-column>
                      <!-- 物料编码、ERP行号、订单数量、分到：同样单行完整显示、不截断，列宽按表头与本 PI 各行的值量出 -->
                      <el-table-column :label="t('common.material')" prop="material_code" :min-width="matW" class-name="nowrap-cell" label-class-name="nowrap-cell" />
                      <el-table-column :label="t('common.lineNo')" :width="lineNoW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <!-- SN 导入的号与生成的号一样按 ERP行号逐行列出、逐行勾选分配，不另加标记 -->
                        <template #default="{ row }">{{ row.seq }}</template>
                      </el-table-column>
                      <!-- 订单数量、客户 P/N：金蝶物料行的值（只显示）；已不在快照的物料行为「—」；
                           客户 P/N 完整显示、单行不折行：列宽按本 PI 各行的值量出（pnW），放不下时表格左右滑动 -->
                      <el-table-column :label="t('generate.orderQty')" align="right" :width="orderQtyW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }"><span class="num">{{ num(row.order_qty) }}</span></template>
                      </el-table-column>
                      <el-table-column :label="t('orders.customerPn')" :min-width="pnW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }">{{ row.customer_pn || "—" }}</template>
                      </el-table-column>
                      <!-- 十进制流水号：本行号中最小、最大的十进制流水（起 ~ 止，只有一枚时只写一个）；导入的号取导入记录的十进制流水号；
                           表头与值单行不折行，列宽按表头与本 PI 各行的值量出（decW） -->
                      <el-table-column :label="t('generate.seqDec')" :min-width="decW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }"><span class="sn-mono">{{ decRange(row) }}</span></template>
                      </el-table-column>
                      <!-- SN 数量：本行号的枚数；表头、数值单行不折行，列宽按表头与各行的值量出（qtyW） -->
                      <el-table-column :label="t('allocate.snQty')" align="right" :width="qtyW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }"><span class="num">{{ num(row.qty) }}</span></template>
                      </el-table-column>
                      <!-- SN 范围：起 ~ 止单行完整显示、不换行，列宽按本 PI 各物料行的值量出（rangeW），放不下时表格左右滑动 -->
                      <el-table-column :label="t('generate.snRange')" :min-width="rangeW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }"><span class="sn-mono">{{ snRange(row) }}</span></template>
                      </el-table-column>
                      <!-- 双 SN：第二 SN 的范围（起 ~ 止，与 SN 范围同一写法；本 PI 单 SN 时不显示） -->
                      <el-table-column v-if="hasSn2" :label="t('generate.dual.sn2Range')" :min-width="range2W" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }"><span class="sn-mono">{{ snRange2(row) }}</span></template>
                      </el-table-column>
                      <el-table-column :label="t('allocate.tabPush')" min-width="100">
                        <template #default="{ row }">
                          <!-- prog-hold：看不见的最长说明，与本格同样换行，使各行一样高（按可见范围渲染要求等高） -->
                          <div class="prog-cell">
                            <div class="prog-hold" aria-hidden="true"><span class="prog prog-row"><i /><span class="prog-t">{{ longestProg }}</span></span></div>
                            <div>
                              <el-tag v-if="row.skip" size="small" type="danger" effect="plain">{{ t(`allocate.skip.${row.skip}`) }}</el-tag>
                              <span v-else class="prog prog-row">
                                <el-progress :percentage="progressOf(row).pct" :status="PROG_STATUS[progressOf(row).state]" :show-text="false" :stroke-width="6" />
                                <span class="prog-t" :class="{ err: progressOf(row).state === 'FAILED' }">{{ progLabel(row) }}</span>
                              </span>
                            </div>
                          </div>
                        </template>
                      </el-table-column>
                      <el-table-column :label="t('allocate.toOrg')" :min-width="orgW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                        <template #default="{ row }">{{ toOrgName(row) }}</template>
                      </el-table-column>
                    </el-table>
                  </div>
                </div>
              </div>
            </div>
            <!-- 底部只有一个按钮，只管当前范围（整张 PI / 所选单据 / 勾选的物料行），文字随状态变（action）；全部完成时只显示状态 -->
            <div class="bar">
              <span><span class="muted">{{ t("generate.scope") }}</span> <b>{{ scopeText }}</b></span>
              <el-button v-if="picked.length" link type="primary" @click="clearSel">{{ t("generate.clearSel") }}</el-button>
              <span class="push" />
              <template v-if="action.kind === 'ALLOC'">
                <span v-loading="alloc.loading" class="orgs">
                  <span v-for="o in alloc.data?.orgs || []" :key="o.org_code" class="muted">
                    {{ o.mes_enabled ? t("allocate.orgPush", { org: o.org_name || nameOf(o.org_code), n: num(o.qty), m: o.pushes }) : t("allocate.orgExport", { org: o.org_name || nameOf(o.org_code), n: num(o.qty) }) }}
                  </span>
                  <span v-if="alloc.data?.skipped.length" class="warn">{{ t("allocate.skippedN", { n: alloc.data.skipped.length }) }}</span>
                </span>
                <el-button type="success" :disabled="alloc.loading || !alloc.data?.qty" :loading="busy === 'alloc'" @click="doAllocate">
                  {{ alloc.data?.pushes ? t("allocate.allocBtnPush", { m: alloc.data.pushes }) : t("allocate.allocBtn", { n: num(alloc.data?.qty || 0) }) }}
                </el-button>
              </template>
              <el-button v-else-if="action.kind === 'PUSHING'" type="primary" disabled>{{ t("allocate.pushing") }}</el-button>
              <template v-else-if="action.kind === 'RESUME'">
                <span class="muted">{{ action.orgs.map((o) => nameOf(o)).join("、") }}</span>
                <el-button type="warning" :loading="busy === 'resume'" @click="resumeAll">{{ t("allocate.resumeBtn", { n: action.n }) }}</el-button>
              </template>
              <el-tag v-else :type="STATE_TAG[action.kind]" disable-transitions>{{ t(`allocate.state.${action.kind}`) }}</el-tag>
            </div>
          </section>

          <!-- 推送进度：始终显示（分配前、推完后也不隐藏，没有推送时为空）；占满右侧剩余高度，内容超出时只在本页签内滚动；
               每个组织一行：状态、第 i / N 次、失败原因（只提示一次；「继续推送」在单据物料行底部）；选了单据时只看该单据的；下面依次分页列出推送批次（只读，
               人工确认、作废在 SN 查询的交付批次中处理） -->
          <el-tabs model-value="push" class="box tabs-box">
            <el-tab-pane :label="t('allocate.tabPush')" name="push">
              <div v-for="p in pushRows" :key="p.factory_code" class="push-row">
                <b>{{ nameOf(p.factory_code) }}</b>
                <el-tag v-if="p.state" size="small" :type="p.waiting_receipt ? 'primary' : TASK_TAG[p.state] || 'info'">{{ taskStateLabel(p.waiting_receipt ? "WAITING_RECEIPT" : p.state) }}</el-tag>
                <span v-if="!bill" class="muted num">{{ t("allocate.pushProgress", { i: p.current_push, n: p.total_batches, qty: num(p.pushed_qty) }) }}</span>
                <span v-if="p.problem" class="err">{{ p.problem.batch_no }}：{{ p.problem.fail_reason || pushStateLabel(p.problem.push_state) }}</span>
                <span v-else-if="p.waiting_receipt" class="muted">{{ t("allocate.waitingReceipt") }}</span>
                <span v-else-if="p.message" class="muted">{{ p.message }}</span>
              </div>
              <!-- 推送批次：生产组织、枚数、建立方式单行完整显示、不截断，列宽按本页各批次的值量出 -->
              <el-table v-loading="batches.state.loading" :data="batches.items.value" size="small" class="batch-table" :empty-text="t('common.empty')">
                <el-table-column :label="t('common.batchNo')" min-width="226">
                  <template #default="{ row }">
                    <el-button link type="primary" class="sn-mono" @click="batchNo = row.batch_no">{{ row.batch_no }}</el-button>
                  </template>
                </el-table-column>
                <el-table-column :label="t('common.factory')" :min-width="bFactoryW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                  <template #default="{ row }">{{ nameOf(row.factory_code) }}</template>
                </el-table-column>
                <el-table-column :label="t('common.qty')" align="right" :width="bQtyW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                  <template #default="{ row }"><span class="num">{{ num(row.qty) }}</span></template>
                </el-table-column>
                <el-table-column :label="t('allocate.batchSource')" :width="bSourceW" class-name="nowrap-cell" label-class-name="nowrap-cell">
                  <template #default="{ row }">{{ batchSourceLabel(row.source) }}</template>
                </el-table-column>
                <el-table-column :label="t('common.status')" width="110">
                  <template #default="{ row }">
                    <el-tooltip :disabled="!row.fail_reason" :content="row.fail_reason || ''">
                      <el-tag size="small" :type="BATCH_RESULT_TYPE[row.result] || 'info'">{{ batchResultLabel(row.result) }}</el-tag>
                    </el-tooltip>
                    <div v-if="row.push_state && row.push_state !== 'IDLE'" class="muted">{{ pushStateLabel(row.push_state) }}</div>
                  </template>
                </el-table-column>
                <el-table-column :label="t('common.time')" width="146">
                  <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
                </el-table-column>
              </el-table>
              <el-pagination v-if="batches.state.total > batches.state.pageSize" class="pager" small layout="total, prev, pager, next"
                :total="batches.state.total" :page-size="batches.state.pageSize" :current-page="batches.state.page" @current-change="batches.load" />
            </el-tab-pane>
          </el-tabs>
        </template>
      </div>
    </div>

    <!-- 批次详情只读：分配页不做人工确认、作废 -->
    <DeliveryBatchDrawer v-model:batch-no="batchNo" :editable="false" @changed="reload" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from "vue";
import { useRouter } from "vue-router";
import { usePageRoute } from "@/composables/usePageRoute";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "@/api";
import { useFactories } from "@/composables/useFactories";
import { useFitRows } from "@/composables/useFitRows";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import { BATCH_RESULT_TYPE, BILL_FOLD_OVER, batchResultLabel, batchSourceLabel, pushStateLabel, taskStateLabel } from "@/constants";
import { lineSort } from "@/genScope.js";
import { colWidth, textWidth } from "@/colWidth.js";
import PageHead from "@/components/PageHead.vue";
import { usePageRefresh } from "@/composables/usePageRefresh";
import DeliveryBatchDrawer from "@/components/batch/DeliveryBatchDrawer.vue";
import { useRowWindow } from "@/views/generate/useRowWindow";
import AllocatedPane from "./allocate/AllocatedPane.vue";

type Tab = "TO_ALLOCATE" | "ALLOCATED";
/** 单据状态：待分配 / 待处理（已分配但推送未完成，含推送失败）/ 已分配。 */
type BillState = "PENDING" | "PROCESSING" | "ALLOCATED";
/** 物料行、单据的推送进度：待分配 / 待推送 / 推送失败 / 已完成。 */
type ProgState = "PENDING" | "TO_PUSH" | "FAILED" | "DONE";
type TagType = "" | "info" | "primary" | "success" | "warning" | "danger";
type LineRef = { bill_no: string; seq: number };
type Counts = { qty: number; pending_alloc: number; to_push: number; failed: number };
/** 左侧列表的行：PI（bill_no 为空，children 为其属于本页签的单据）或其下的单据。 */
type BillRow = { pi_no: string; bill_no: string; children?: BillRow[] };
/** 单据没推完的号，按组织（后台 push_scopes）：未入批枚数、停下的批次、在途的批次、停下的原因。 */
type Scope = { org: string; unbatched: number; broken: string[]; inflight: string[]; problem: { batch_no: string; fail_reason: string } | null };
/** 底部唯一按钮：分配 / 推送中 / 继续推送；没有可做的操作时为单据状态。 */
type Action = { kind: "ALLOC" | "PUSHING" | "RESUME"; n: number; orgs: string[] } | { kind: BillState };

const TABS: Tab[] = ["TO_ALLOCATE", "ALLOCATED"];
const STATE_TAG: Record<BillState, TagType> = { PENDING: "success", PROCESSING: "warning", ALLOCATED: "info" };
const PROG_STATUS: Record<ProgState, "" | "success" | "exception"> = { PENDING: "", TO_PUSH: "", FAILED: "exception", DONE: "success" };
const TASK_TAG: Record<string, TagType> = { QUEUED: "primary", RUNNING: "primary", WAITING: "warning", STOPPED: "danger", DONE: "success" };
const ACTIVE_TASK = ["QUEUED", "RUNNING", "WAITING"];

const { t } = useI18n();
// 页签缓存下本页在后台时不跟随别的页面的地址参数，也不改写地址（列表异步返回时可能已切到别的页签）
const route = usePageRoute();
const router = useRouter();
const { nameOf } = useFactories();
const { fmt: fmtTime } = useTime();
const num = (n: number | string | null | undefined) => (n == null ? "—" : Number(n).toLocaleString());
const busy = ref("");

// ================================================================ 左侧列表

const tab = ref<Tab>(route.query.tab === "ALLOCATED" ? "ALLOCATED" : "TO_ALLOCATE");
const q = ref("");
const page = ref(1);
const listLoading = ref(false);
const list = ref<any>({ items: [], total: 0, summary: { pending_alloc: 0, unbatched: 0 } });
const listBox = ref<HTMLElement | null>(null);
const { rows: listRows } = useFitRows(listBox, () => loadList());
const rowKey = (row: BillRow) => `${row.pi_no}|${row.bill_no}`;
/** 展开的 PI（行键）。 */
const openPis = ref<string[]>([]);
function toggleOpen(no: string, on: boolean) {
  const k = rowKey({ pi_no: no, bill_no: "" });
  openPis.value = on ? [...new Set([...openPis.value, k])] : openPis.value.filter((x) => x !== k);
}
const isCurrent = (row: BillRow) => row.pi_no === pi.value && row.bill_no === bill.value;

/** 分页取 PI 及其单据，处理时间近的在前；silent = 刷新当前页，不改右侧所选；
 *  keep = 所选单据不在本页时也保持（分配完成自动切到已分配页签时，右侧仍看这张单据）。 */
async function loadList(silent = false, p = 1, keep = false) {
  if (!listRows.value) return;
  if (!silent) listLoading.value = true;
  try {
    const params = { tab: tab.value, q: q.value.trim(), page: silent ? page.value : p, page_size: listRows.value };
    const r = await api.allocPis(params);
    // 等待期间切了页签：由切换后的那次加载显示
    if (params.tab !== tab.value) return;
    list.value = r;
    // 按关键字筛选时展开，便于看到匹配的单据
    if (!silent && params.q) openPis.value = r.items.map(rowKey);
    page.value = list.value.page;
  } finally {
    listLoading.value = false;
  }
  if (silent) return;
  // 右侧跟随左侧列表：所选 PI 在本页时保持；不在时待分配页签改选第一张 PI，已分配页签等左侧点选；列表为空时右侧也为空
  const items: BillRow[] = list.value.items;
  const cur = items.find((r) => r.pi_no === pi.value);
  if ((keep && bill.value) || (cur && (!bill.value || cur.children?.some(isCurrent)))) {
    toggleOpen(pi.value, true);
    return;
  }
  // 所选单据已不在本页签中（如切了页签）：改看它的 PI
  const hit = cur ?? (tab.value === "TO_ALLOCATE" ? items[0] : undefined);
  if (hit) pick(hit);
  else if (pi.value && route.active) router.replace({ query: { tab: tab.value } });
}

function pick(row: BillRow) {
  if (route.active && (row.pi_no !== pi.value || row.bill_no !== bill.value)) router.replace({ query: { pi: row.pi_no, ...(row.bill_no ? { bill: row.bill_no } : {}), tab: tab.value } });
  toggleOpen(row.pi_no, true);
}

// ================================================================ 详情（所选 PI；选了单据时只显示该单据）

const pi = computed(() => String(route.query.pi || ""));
const bill = computed(() => String(route.query.bill || ""));
const ctx = shallowRef<any>(null);
const ctxLoading = ref(false);
const allocated = ref<InstanceType<typeof AllocatedPane> | null>(null);
/** 待分配页签下本 PI 列出过的单据：推送完成变为已分配后仍留在原处，换 PI 时清空。 */
const shownBills = ref(new Set<string>());
let ctxTimer: ReturnType<typeof setTimeout> | undefined;

async function loadCtx(silent = false) {
  clearTimeout(ctxTimer);
  // 已分配页签右侧只看 SN 明细，不取分配详情
  if (!pi.value || tab.value !== "TO_ALLOCATE") {
    ctx.value = null;
    return;
  }
  if (!silent) ctxLoading.value = true;
  try {
    const c = await api.allocContext(pi.value);
    c.lines.forEach((l: any) => (l.key = `${l.bill_no}/${l.seq}`));
    const fresh = c.pi_no !== ctx.value?.pi_no;
    // 所选单据这次刷新前后的状态：由待分配 / 待处理变为已分配（分配完成、推送全部完成）时自动切到已分配页签
    const before = fresh ? undefined : billStateOf(ctx.value, bill.value);
    const after = billStateOf(c, bill.value);
    if (fresh) shownBills.value = new Set();
    const s = new Set(shownBills.value);
    c.lines.forEach((l: any) => l.bill_state !== "ALLOCATED" && s.add(l.bill_no));
    shownBills.value = s;
    ctx.value = c;
    // 重新加载清空勾选；静默刷新保留勾选，去掉已不能分配的行
    if (!silent) pickedKeys.value = new Set();
    else prunePicked();
    // 换了 PI：单据多时先都收起；同一 PI 刷新保持原样
    if (fresh) foldAll(!bill.value && bills.value.length > BILL_FOLD_OVER);
    if (before && before !== "ALLOCATED" && after === "ALLOCATED" && route.active) {
      switchToAllocated();
      return;
    }
  } finally {
    ctxLoading.value = false;
  }
  if (!silent) {
    loadAlloc();
  }
  batches.load(silent ? batches.state.page : 1);
  // 有推送任务在跑时，定时刷新推送进度与左侧状态
  if (ctx.value?.push.some((p: any) => p.task && ACTIVE_TASK.includes(p.task.state))) {
    ctxTimer = setTimeout(() => {
      loadCtx(true);
      loadList(true);
    }, 5000);
  }
}

/** 详情里某张单据的状态（物料行上的 bill_state）；本 PI 没有该单据时为 undefined。 */
function billStateOf(c: any, no: string): BillState | undefined {
  return c?.lines.find((l: any) => l.bill_no === no)?.bill_state;
}

/** 刚点「分配」分到的枚数：分配后的刷新里自动切到已分配页签时与切换提示合成一条，用过即清空。 */
let allocDoneQty: number | null = null;

/** 所选单据分配完成（按单据：本单据没有待分配、待推送的号）：提示后切到已分配页签，左侧列表回到第一页，
 *  右侧仍是这张单据的 SN 明细。刚点「分配」引起的切换只提示一条（已分配 N 枚 + 已切换）。 */
function switchToAllocated() {
  const n = allocDoneQty;
  allocDoneQty = null;
  ElMessage.success(n != null ? t("allocate.allocDoneSwitched", { n: num(n), bill: bill.value }) : t("allocate.autoSwitched", { bill: bill.value }));
  tab.value = "ALLOCATED";
  loadList(false, 1, true);
}

/** 去生成：带 PI 打开 SN 生成页（生成页按 PI 打开详情）。 */
function goGenerate(no: string) {
  router.push({ path: "/generate", query: { pi: no } });
}

async function reload() {
  await loadCtx();
  allocated.value?.load();
  loadList(true);
}

// ---------------- 当前范围：选中 PI = 本 PI 全部单据，选中单据 = 该单据

/** 范围内的物料行。 */
const scopeLines = computed<any[]>(() => (ctx.value?.lines ?? []).filter((l: any) => !bill.value || l.bill_no === bill.value));
const scopeText = computed(() => (picked.value.length ? t("generate.scopeLinesN", { n: picked.value.length }) : bill.value ? t("allocate.scopeBill", { bill: bill.value }) : t("allocate.scopePi", { n: bills.value.length })));
/** 正在推送（排队、推送、等回执、等重试）的组织。 */
const running = computed(() => new Set<string>((ctx.value?.push ?? []).filter((p: any) => p.task && ACTIVE_TASK.includes(p.task.state)).map((p: any) => p.factory_code)));
/** 范围内没推完的号，按单据、组织。 */
const scopes = computed<Scope[]>(() => {
  const all: Record<string, Scope[]> = ctx.value?.scopes ?? {};
  return bill.value ? (all[bill.value] ?? []) : Object.values(all).flat();
});
/** 该组织正在推范围内的号。 */
const pushingIn = (x: Scope) => running.value.has(x.org) && (x.unbatched > 0 || x.inflight.length > 0);
/** 按顺序判断：有能分配的号，或已分配、没有在推的号 → 分配（跳过停下的批次）；在推 → 推送中；
 *  只剩停下的批次 → 继续推送（N 为批次数）；都不是 → 单据状态（全部完成，或剩下的都不能分配、暂停交付）。 */
const action = computed<Action>(() => {
  const xs = scopes.value;
  if (scopeLines.value.some(pickable) || xs.some((x) => x.unbatched && !running.value.has(x.org))) return { kind: "ALLOC", n: 0, orgs: [] };
  if (xs.some(pushingIn)) return { kind: "PUSHING", n: 0, orgs: [] };
  const stopped = xs.filter((x) => x.broken.length || x.inflight.length);
  if (stopped.length) {
    return { kind: "RESUME", n: new Set(stopped.flatMap((x) => [...x.broken, ...x.inflight])).size, orgs: [...new Set(stopped.map((x) => x.org))] };
  }
  return { kind: scopeLines.value.some((l) => l.pending_alloc) ? "PENDING" : scopeLines.value.some((l) => l.to_push) ? "PROCESSING" : "ALLOCATED" };
});
/** 推送进度各组织一行：选中 PI 时为该组织在本 PI 的推送；选中单据时只列该单据在推或停下的组织，状态、原因只看该单据的批次。 */
const pushRows = computed<any[]>(() => {
  const rows: any[] = ctx.value?.push ?? [];
  if (!bill.value) return rows.map((p) => ({ ...p, state: p.task?.state, problem: p.last_problem, message: p.task?.message }));
  return scopes.value.flatMap((x) => {
    const p = rows.find((r) => r.factory_code === x.org);
    const on = pushingIn(x);
    if (!p || (!on && !x.broken.length && !x.inflight.length)) return [];
    return [{ factory_code: x.org, state: on ? p.task.state : "STOPPED", waiting_receipt: on && x.inflight.length > 0 && p.waiting_receipt, problem: x.problem && { ...x.problem, push_state: "EXHAUSTED" } }];
  });
});
const sum = (k: string) => scopeLines.value.reduce((n, l) => n + l[k], 0);
/** 推送批次（推送与拉取建立的交付批次）按建立先后依次分页列出。 */
const batches = usePaged((q) => api.deliveryBatches({ ...q, pi: ctx.value.pi_no, batch_type: "DELIVERY", asc: 1, ...(bill.value ? { bill: bill.value } : {}) }), 20);

// ---------------- 推送进度：已完成 = 已推送或已分配（未对接 MES）的号；有失败批次时标红

function progressOf(x: Counts): { pct: number; state: ProgState } {
  const done = x.qty - x.pending_alloc - x.to_push;
  const pct = x.qty ? Math.floor((done * 100) / x.qty) : 0;
  const state: ProgState = x.failed ? "FAILED" : x.to_push ? "TO_PUSH" : x.pending_alloc ? "PENDING" : "DONE";
  return { pct, state };
}
function progLabel(x: Counts) {
  const p = progressOf(x);
  if (p.state === "FAILED") return t("allocate.prog.FAILED", { n: num(x.failed) });
  return `${t(`allocate.prog.${p.state}`)} ${p.pct}%`;
}

// ---------------- 分配：勾选物料行为范围，不勾选 = 所选 PI 或单据；按钮写「分配（推送 M 次）」，未对接 MES 时写「分配 N 枚」

/** 待分配页签下列出的单据（选中 PI：待分配、待处理，及本 PI 列出过的；选中单据：只有该单据），物料行按单据分组（单据保持接口给的顺序）；
 *  单据内物料行按附件项次从小到大（号上的附件项次，按数字比、与生成排号同一比较；空的排最后，项次相同按行号），
 *  只管显示，不影响勾选与分配范围。 */
/** 单据物料行的列宽（本 PI 各单据的表同宽、列对齐）：
 *  客户 P/N 按各行的值量出、不设上限，完整单行显示，总宽超出右侧时表格左右滑动；SN 数量按表头与各行数值量出，不折行。 */
const pnW = computed(() =>
  colWidth(t("orders.customerPn"), (ctx.value?.lines ?? []).map((l: any) => textWidth(l.customer_pn || "—")), { min: 56 }),
);
/** SN 范围：起 ~ 止（与原来同一写法）；列宽按本 PI 各物料行的值以等宽字体量出、不设上限，单行完整显示。 */
const snRange = (l: any) => `${l.start_sn} ~ ${l.end_sn}`;
const rangeW = computed(() =>
  colWidth(t("generate.snRange"), (ctx.value?.lines ?? []).map((l: any) => textWidth(snRange(l), { mono: true })), { min: 104 }),
);
/** 双 SN：第二 SN 的范围（后台物料行 start_sn2 / end_sn2，单 SN 的 PI 没有）。 */
const hasSn2 = computed(() => (ctx.value?.lines ?? []).some((l: any) => l.start_sn2));
const snRange2 = (l: any) => (l.start_sn2 ? `${l.start_sn2} ~ ${l.end_sn2}` : "—");
const range2W = computed(() =>
  colWidth(t("generate.dual.sn2Range"), (ctx.value?.lines ?? []).map((l: any) => textWidth(snRange2(l), { mono: true })), { min: 104 }),
);
/** 附件项次、十进制流水号：表头与值单行不折行，列宽按表头与本 PI 各物料行的值量出（原 56 / 64px 时表头折成两行）。 */
const attachW = computed(() => colWidth(t("common.attachNo"), (ctx.value?.lines ?? []).map((l: any) => textWidth(l.attach_no || "—")), { min: 56 }));
const decW = computed(() =>
  colWidth(t("generate.seqDec"), (ctx.value?.lines ?? []).map((l: any) => textWidth(decRange(l), { mono: true })), { min: 64 }),
);
const qtyW = computed(() => colWidth(t("allocate.snQty"), (ctx.value?.lines ?? []).map((l: any) => textWidth(num(l.qty)))));

/** 物料编码、ERP行号、订单数量、分到的生产组织：按表头与本 PI 各物料行的值量出，单行完整显示（原最小宽度为下限）。 */
const matW = computed(() => colWidth(t("common.material"), (ctx.value?.lines ?? []).map((l: any) => textWidth(l.material_code)), { min: 72 }));
const lineNoW = computed(() => colWidth(t("common.lineNo"), (ctx.value?.lines ?? []).map((l: any) => textWidth(l.seq)), { min: 72 }));
const orderQtyW = computed(() => colWidth(t("generate.orderQty"), (ctx.value?.lines ?? []).map((l: any) => textWidth(num(l.order_qty))), { min: 64 }));
const toOrgName = (l: any) => (l.org_code ? l.org_name || nameOf(l.org_code) : "—");
const orgW = computed(() => colWidth(t("allocate.toOrg"), (ctx.value?.lines ?? []).map((l: any) => textWidth(toOrgName(l))), { min: 56 }));

/** 推送批次表的生产组织、枚数、建立方式：按表头与本页各批次的值量出（原宽度为下限）。 */
const bFactoryW = computed(() => colWidth(t("common.factory"), batches.items.value.map((b: any) => textWidth(nameOf(b.factory_code))), { min: 90 }));
const bQtyW = computed(() => colWidth(t("common.qty"), batches.items.value.map((b: any) => textWidth(num(b.qty))), { min: 56 }));
const bSourceW = computed(() => colWidth(t("allocate.batchSource"), batches.items.value.map((b: any) => textWidth(batchSourceLabel(b.source))), { min: 76 }));

/** 左侧单据列表 SN 数量列宽：原 86px，各语言表头更长时按表头放宽（如越南语）。 */
const listQtyW = computed(() => Math.max(86, colWidth(t("allocate.snQty"), [])));
/** 左侧「PI / 单据编号」列宽：按本页各 PI（加粗 + 单据数，带展开箭头）与单据编号（缩进一级）量出，完整显示、不截断；
 *  原最小宽度（150，SN 数量列放宽时相应扣减）为下限，PI、单据编号不长时左侧宽度与原来相同。 */
const TREE_ICON = 20; // 展开箭头 / 占位（12px + 右边距 8px）
const TREE_INDENT = 16; // 子行缩进一级
const listCodeW = computed(() =>
  colWidth(
    t("allocate.piOrBill"),
    (list.value.items as BillRow[]).flatMap((p) => [
      TREE_ICON + textWidth(p.pi_no, { bold: true }) + 6 + textWidth(p.children?.length ?? 0),
      ...(p.children ?? []).map((c) => TREE_INDENT + TREE_ICON + textWidth(c.bill_no)),
    ]),
    { min: 150 - (listQtyW.value - 86) },
  ),
);
/** 左侧宽度：三列之和加左右内边距（42px），至少原来的 380px。 */
const listPaneW = computed(() => Math.max(380, listCodeW.value + listQtyW.value + 100 + 42));

/** 单据所属的生产组织名称（详情物料行上的 bill_org_name：金蝶订单，已离开快照的取单据台账；没有名称时按编号查组织列表）。 */
const billOrgName = (l: any): string => l.bill_org_name || (l.bill_org_code ? nameOf(l.bill_org_code) : "");

const bills = computed(() => {
  const m = new Map<string, Counts & { bill_no: string; org: string; state: BillState; lines: any[] }>();
  for (const l of ctx.value?.lines ?? []) {
    if (bill.value ? l.bill_no !== bill.value : !shownBills.value.has(l.bill_no)) continue;
    let b = m.get(l.bill_no);
    if (!b) m.set(l.bill_no, (b = { bill_no: l.bill_no, org: billOrgName(l), state: l.bill_state, qty: 0, pending_alloc: 0, to_push: 0, failed: 0, lines: [] }));
    b.qty += l.qty;
    b.pending_alloc += l.pending_alloc;
    b.to_push += l.to_push;
    b.failed += l.failed;
    b.lines.push(l);
  }
  for (const b of m.values()) b.lines = lineSort(b.lines);
  return [...m.values()];
});

/** 物料行的十进制流水号：起 ~ 止，只有一枚时只写一个（导入的号取导入记录的十进制流水号）；没有时为「—」。 */
function decRange(row: any): string {
  if (row.start_seq == null) return "—";
  return row.start_seq === row.end_seq ? String(row.start_seq) : `${row.start_seq} ~ ${row.end_seq}`;
}

/** 收起的单据（只影响显示，不影响勾选）。 */
const folded = ref(new Set<string>());
const isFolded = (no: string) => folded.value.has(no);
function toggleFold(no: string) {
  const s = new Set(folded.value);
  if (!s.delete(no)) s.add(no);
  folded.value = s;
}
function foldAll(on: boolean) {
  folded.value = new Set(on ? bills.value.map((b) => b.bill_no) : []);
}
// ---------------- 物料行按可见范围渲染

const linesBox = ref<HTMLElement | null>(null);
const linesByNo = computed(() => new Map<string, any[]>(bills.value.map((b) => [b.bill_no, b.lines])));
const rowsWin = useRowWindow(linesBox, (no) => linesByNo.value.get(no)?.length ?? 0, ".bills");
/** 单据当前渲染的行；行没变时返回同一个数组，勾选时表格不整份重算 */
const winCache = new Map<string, { all: any[]; from: number; to: number; rows: any[] }>();
function winRows(b: { bill_no: string; lines: any[] }): any[] | null {
  const r = rowsWin.ranges.value.get(b.bill_no);
  if (!r) return null;
  const c = winCache.get(b.bill_no);
  if (c && c.all === b.lines && c.from === r[0] && c.to === r[1]) return c.rows;
  const rows = b.lines.slice(r[0], r[1]);
  winCache.set(b.bill_no, { all: b.lines, from: r[0], to: r[1], rows });
  return rows;
}
watch(bills, () => winCache.clear());
watch([bills, folded], () => rowsWin.sync(), { flush: "post" });
/** 本 PI 各物料行推送进度说明中最长的一个 */
const longestProg = computed(() => {
  let best = "";
  let w = -1;
  for (const s of new Set<string>((ctx.value?.lines ?? []).map((l: any) => progLabel(l)))) {
    const x = textWidth(s);
    if (x > w) [best, w] = [s, x];
  }
  return best;
});

/** 勾选的物料行（key = 单据/行号）；picked 按单据、物料行顺序列出。 */
const pickedKeys = shallowRef(new Set<string>());
const picked = computed<LineRef[]>(() =>
  pickedKeys.value.size ? bills.value.flatMap((b) => b.lines.filter((l) => pickedKeys.value.has(l.key)).map((l) => ({ bill_no: l.bill_no, seq: l.seq }))) : [],
);
/** 能勾选：有待分配的号且没有不能分配的原因。 */
const pickable = (l: any) => l.pending_alloc > 0 && !l.skip;
/** 各单据的勾选数与表头勾选框：all = 能勾选的全勾了，some = 勾了一部分。 */
const marks = computed(() => {
  const m = new Map<string, { n: number; all: boolean; some: boolean }>();
  for (const b of bills.value) {
    let n = 0;
    let can = 0;
    for (const l of b.lines) {
      if (pickable(l)) can++;
      if (pickedKeys.value.has(l.key)) n++;
    }
    m.set(b.bill_no, { n, all: n > 0 && n === can, some: n > 0 && n < can });
  }
  return m;
});
const alloc = reactive({ loading: false, data: null as any });
let allocTimer: ReturnType<typeof setTimeout> | undefined;
let allocSeq = 0;
/** 分配范围：勾选的物料行 / 所选单据 / 整张 PI。 */
const scopeBody = computed(() => (picked.value.length ? { lines: picked.value } : bill.value ? { bills: [bill.value] } : {}));

function setPicked(s: Set<string>) {
  pickedKeys.value = s;
  // 新范围的枚数取到前「分配」不能点
  alloc.loading = true;
  clearTimeout(allocTimer);
  allocTimer = setTimeout(loadAlloc, 300);
}
function onPick(row: any, on: boolean) {
  const s = new Set(pickedKeys.value);
  if (on) s.add(row.key);
  else s.delete(row.key);
  setPicked(s);
}
/** 表头勾选框：没全勾时勾上本单据全部能勾选的行，已全勾时取消。 */
function onPickAll(b: { bill_no: string; lines: any[] }) {
  const on = !marks.value.get(b.bill_no)?.all;
  const s = new Set(pickedKeys.value);
  for (const l of b.lines) {
    if (on && pickable(l)) s.add(l.key);
    else s.delete(l.key);
  }
  setPicked(s);
}
function clearSel() {
  setPicked(new Set());
}
/** 静默刷新后去掉已不能分配的行。 */
function prunePicked() {
  if (!pickedKeys.value.size) return;
  const ok = new Set<string>(bills.value.flatMap((b) => b.lines.filter(pickable).map((l) => l.key)));
  const s = new Set([...pickedKeys.value].filter((k) => ok.has(k)));
  if (s.size !== pickedKeys.value.size) setPicked(s);
}

async function loadAlloc() {
  clearTimeout(allocTimer);
  if (!ctx.value || tab.value !== "TO_ALLOCATE") return;
  // 连着换范围时只认最后一次
  const seq = ++allocSeq;
  alloc.loading = true;
  let data = null;
  try {
    data = await api.allocPreview({ pi_no: ctx.value.pi_no, ...scopeBody.value });
  } catch {
    // 已由请求层提示
  }
  if (seq !== allocSeq) return;
  alloc.data = data;
  alloc.loading = false;
}

async function doAllocate() {
  const d = alloc.data;
  // 按点下时的范围分配：确认期间的刷新不改变范围
  const scope = scopeBody.value;
  const piNo = ctx.value.pi_no;
  const msg = d.pushes ? t("allocate.allocConfirmPush", { n: num(d.qty), m: d.pushes }) : t("allocate.allocConfirm", { n: num(d.qty) });
  await ElMessageBox.confirm(msg, t("allocate.allocTitle"), { type: "warning" });
  busy.value = "alloc";
  try {
    const r = await api.allocate({ pi_no: piNo, ...scope });
    if (r.skipped?.length) ElMessage.warning(t("allocate.allocSkipped", { n: r.skipped.length }));
    // 分配后留在原处看推送进度条；所选单据就此分配完成时自动切到已分配页签，两条提示合成一条（switchToAllocated）
    allocDoneQty = r.qty;
    await reload();
    if (allocDoneQty != null) ElMessage.success(t("allocate.allocDone", { n: num(allocDoneQty) }));
  } finally {
    allocDoneQty = null;
    busy.value = "";
  }
}

/** 继续推送：范围内有停下批次的组织逐个续推（各组织的推送任务独立）；选中单据时只重推含该单据的批次。 */
async function resumeAll() {
  const a = action.value;
  if (a.kind !== "RESUME") return;
  const piNo = ctx.value.pi_no;
  const billNo = bill.value || undefined;
  busy.value = "resume";
  try {
    let done = 0;
    for (const org of a.orgs) {
      try {
        await api.resumePush(org, piNo, billNo);
        done++;
      } catch {
        // 一个组织续推报错（已由请求层提示）不影响其余组织
      }
    }
    if (done) ElMessage.success(t("allocate.resumed", { n: a.n }));
    setTimeout(reload, 800);
  } finally {
    busy.value = "";
  }
}

// ---------------- 推送批次：批次详情（只读；人工确认、作废在 SN 查询的交付批次中处理，5.2.5 第 7 条）

const batchNo = ref("");

// ================================================================ 联动

watch(pi, () => loadCtx());
watch(bill, () => {
  if (tab.value !== "TO_ALLOCATE" || ctx.value?.pi_no !== pi.value) return;
  // 同一 PI 内换单据（或回到整张 PI）：数据已有，只换显示范围
  foldAll(!bill.value && bills.value.length > BILL_FOLD_OVER);
  pickedKeys.value = new Set();
  loadAlloc();
  batches.load(1);
});
// 推送停下后又有能分配的号：重新取枚数与推送次数
watch(() => action.value.kind, (k) => k === "ALLOC" && !ctxLoading.value && loadAlloc());
watch(tab, () => {
  if (route.active && route.query.tab !== tab.value) router.replace({ query: { ...route.query, tab: tab.value } });
  loadCtx();
});

// 左侧列表在量出每页能放几行后自动加载（useFitRows）
onMounted(() => loadCtx());

/**
 * 切回、页头刷新、再点菜单、在前台时每 60 秒：静默刷新左侧列表（停在当前页）、右侧推送进度与推送批次（待分配页签）
 * 或已分配明细（已分配页签）。右侧物料行有勾选、正在分配 / 续推或正在加载详情时不刷新右侧详情：
 * 勾选期间详情保持不变（只刷新左侧列表）。所选单据刷新后变为已分配时与原有轮询一样自动切到已分配页签。
 */
async function refreshSilent() {
  const jobs: Promise<unknown>[] = [loadList(true)];
  if (tab.value === "ALLOCATED") jobs.push(Promise.resolve(allocated.value?.load()));
  else if (!picked.value.length && !busy.value && !ctxLoading.value) jobs.push(loadCtx(true).then(loadAlloc));
  await Promise.all(jobs);
}
usePageRefresh(refreshSilent, { interval: 60_000 });

onUnmounted(() => {
  clearTimeout(ctxTimer);
  clearTimeout(allocTimer);
});
</script>

<style scoped>
.split { display: flex; flex-direction: row !important; gap: 16px; }
.pane { display: flex; flex-direction: column; min-height: 0; }
.list-pane { width: 380px; flex: none; }
/* 右侧不出滚动条：头部、单据物料行按内容高度，推送进度页签占满剩余高度、只在页签内滚动 */
.detail-pane { flex: 1; min-width: 0; overflow: hidden; gap: 12px; }
.list-box { flex: 1; min-height: 240px; overflow: hidden; }
.bill-n { margin-left: 6px; }
.list-box :deep(.el-table__expand-icon), .list-box :deep(.el-table__indent), .list-box :deep(.el-table__placeholder) { vertical-align: middle; }
.kw { width: 180px !important; }
.warn { color: var(--el-color-warning-dark-2); }
.err { color: var(--el-color-danger); font-size: 12px; }
.push { margin-left: auto; }
.empty { padding: 40px; text-align: center; }
.dh { display: flex; flex-direction: column; gap: 6px; flex: none; }
.dh-title { display: flex; gap: 12px; align-items: center; font-size: 16px; color: var(--app-text); }
.kv { display: flex; flex-wrap: wrap; gap: 4px 18px; font-size: 12px; color: var(--app-muted); }
.kv b { color: var(--app-text); font-weight: 600; }
.box { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; }
.box-h { display: flex; align-items: center; gap: 10px; padding: 10px 12px; background: var(--el-fill-color-light); border-radius: 8px 8px 0 0; }
/* 单据物料行按内容高度；只有单据多到放不下（推送进度页签已压到最小高度）时才在此处滚动 */
.detail-pane > .lines-box { flex: 0 1 auto; min-height: 120px; display: flex; flex-direction: column; }
.lines-box > .box-h, .lines-box > .bar { flex: none; }
.bills { flex: 0 1 auto; min-height: 0; overflow-y: auto; padding: 8px 12px; }
.bills-in { display: flex; flex-direction: column; gap: 8px; }
.bill { border: 1px solid var(--el-border-color-lighter); border-radius: 6px; overflow: hidden; flex: none; }
.bill.focus { border-color: var(--el-color-primary-light-5); }
.bill-h { display: flex; align-items: center; gap: 8px; padding: 6px 10px; background: var(--el-fill-color-lighter); font-size: 13px; cursor: pointer; user-select: none; }
.bill-h:hover { background: var(--el-fill-color); }
.bill-org { font-size: 12px; font-weight: 700; white-space: nowrap; }
.fold { color: var(--app-muted); transition: transform 0.15s; }
.fold.open { transform: rotate(90deg); }
.prog { display: inline-flex; align-items: center; gap: 8px; }
.prog :deep(.el-progress) { width: 72px; flex: none; }
.prog-t { font-size: 12px; color: var(--app-muted); white-space: nowrap; }
/* 物料行的推送进度：列窄时说明文字换到进度条下面 */
.prog-row { flex-wrap: wrap; row-gap: 2px; }
/* 叠放：看不见的最长说明撑出统一的行高 */
.prog-cell { display: grid; align-items: center; }
.prog-cell > * { grid-area: 1 / 1; min-width: 0; }
.prog-hold { visibility: hidden; }
.prog-hold i { width: 72px; height: 6px; flex: none; }
/* 没渲染的行的高度占位（useRowWindow） */
.lines :deep(.el-table__body-wrapper .el-scrollbar__view) { padding-top: var(--rows-above, 0); padding-bottom: var(--rows-below, 0); }
.bar { display: flex; align-items: center; gap: 10px; padding: 10px 12px; border-top: 1px solid var(--el-border-color); background: var(--el-fill-color-lighter); border-radius: 0 0 8px 8px; font-size: 13px; }
.orgs { display: flex; flex-direction: column; align-items: flex-end; gap: 2px; min-height: 28px; justify-content: center; }
/* 已分配页签：右侧页签外包一层，页签右上角放「去生成」（叠在页签头一行的右端） */
.tabs-wrap { position: relative; flex: 1 1 0; min-height: 0; display: flex; flex-direction: column; }
.tabs-extra { position: absolute; top: 6px; right: 0; z-index: 2; display: flex; align-items: center; gap: 10px; font-size: 12px; }
.quota { font-size: 12px; }
.alloc-at { white-space: nowrap; }
.detail-pane > .tabs-box { flex: 1 1 0; min-height: max(240px, 40%); display: flex; flex-direction: column; padding: 0 12px 8px; }
.tabs-box :deep(.el-tabs__header) { flex: none; }
.tabs-box :deep(.el-tabs__content) { flex: 1; min-height: 0; overflow-y: auto; }
.push-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 0; border-bottom: 1px dashed var(--el-border-color-lighter); font-size: 13px; }
.list-pane :deep(.current-row > td) { background: var(--el-color-primary-light-9) !important; }
.list-pane :deep(.el-table__row) { cursor: pointer; }
/* 附件项次、物料编码、ERP行号、订单数量、客户 P/N、十进制流水号、SN 数量、SN 范围、分到，推送批次的生产组织、枚数、建立方式：表头与数据单行显示、不折行（列宽已按内容量出，放不下时表格左右滑动） */
.bills :deep(.nowrap-cell .cell), .batch-table :deep(.nowrap-cell .cell) { white-space: nowrap; }
</style>
