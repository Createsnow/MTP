<template>
  <div class="page page--fill">
    <PageHead :title="t('generate.title')" :desc="t('generate.desc')">
      <span class="muted snap">
        {{ t("generate.snapshotAt", { time: fmtTime(list.synced_at) }) }}
        <router-link to="/orders">{{ t("generate.toOrders") }}</router-link>
      </span>
    </PageHead>

    <div class="surface fill">
      <div class="toolbar">
        <el-radio-group v-model="tab" @change="loadList()">
          <el-radio-button v-for="v in TABS" :key="v" :value="v">{{ t(`generate.tab.${v}`) }}</el-radio-button>
        </el-radio-group>
        <el-input v-model="q" class="kw" :placeholder="t('generate.search')" clearable prefix-icon="Search" @keyup.enter="loadList()" @clear="loadList()" />
        <!-- 生产组织筛选：系统管理员、授权多个组织的账户才有；按 PI 的生产组织在服务端筛（factory_code），详情仍列出本 PI 授权范围内的全部单据 -->
        <FactorySelect v-if="store.multiScope" v-model="factory" scoped clearable :placeholder="t('app.allFactories')" @update:model-value="loadList()" />
        <span class="muted summary">
          {{ t("generate.summary", { quota: num(list.summary.quota) }) }}
          <router-link v-if="list.summary.pending_alloc" to="/allocate">{{ t("generate.summaryPending", { n: num(list.summary.pending_alloc) }) }}</router-link>
        </span>
      </div>

      <div class="fill-body">
        <!-- 列宽按内容自适应（listW），单元格不截断、不折行；超出容器时横向滚动；点行打开 PI 详情 -->
        <el-table v-loading="listLoading" :data="list.items" size="small" row-key="pi_no" height="100%" class="pi-list" :empty-text="t('common.empty')"
          @row-click="(row: any) => openRow(row)">
          <el-table-column label="PI" :min-width="listW.pi" fixed>
            <template #default="{ row }">
              <b>{{ row.pi_no }}</b>
              <el-tag v-if="row.frozen_bills" size="small" type="danger" class="ml">{{ frozenText(row) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('common.customer')" :min-width="listW.customer">
            <template #default="{ row }">{{ row.customer_code || "—" }}</template>
          </el-table-column>
          <el-table-column :label="t('generate.bills')" align="right" :min-width="listW.bills">
            <template #default="{ row }"><span class="num">{{ num(row.bills) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('generate.orderTotal')" align="right" :min-width="listW.total">
            <template #default="{ row }"><span class="num">{{ num(row.total_qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('generate.generated')" align="right" :min-width="listW.generated">
            <template #default="{ row }"><span class="num">{{ num(row.generated_qty) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('generate.transferredIn')" align="right" :min-width="listW.transferredIn">
            <template #default="{ row }"><span class="num" :class="{ zero: !row.transferred_in }">{{ num(row.transferred_in) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('generate.quota')" align="right" :min-width="listW.quota">
            <template #default="{ row }"><span class="num" :class="{ zero: !row.quota }">{{ num(row.quota) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('generate.pendingAlloc')" align="right" :min-width="listW.pendingAlloc">
            <template #default="{ row }">
              <router-link v-if="row.pending_alloc" class="num" :to="{ path: '/allocate', query: { pi: row.pi_no } }" @click.stop>{{ num(row.pending_alloc) }}</router-link>
              <span v-else class="num zero">0</span>
            </template>
          </el-table-column>
          <!-- 一张 PI 可有多个生产组织：各组织名称整段不断开，放不下时在组织之间换行 -->
          <el-table-column :label="t('common.factory')" :min-width="listW.factory" class-name="orgs-cell">
            <template #default="{ row }">
              <span v-for="(o, i) in orgNames(row)" :key="i" class="org">{{ o }}<template v-if="i < row.orgs.length - 1">、</template></span>
            </template>
          </el-table-column>
          <!-- PI 下单据的最新修改日期；列表与订单页同一排序（新的在前） -->
          <el-table-column :label="t('orders.modifyDate')" :min-width="listW.modify">
            <template #default="{ row }"><span class="num">{{ row.modify_time || "—" }}</span></template>
          </el-table-column>
          <!-- 不设状态列：生成中在按钮上显示进度（PRD F-10 第 2 条「行上显示进度」） -->
          <el-table-column :label="t('common.actions')" :min-width="listW.action" align="right" fixed="right">
            <template #default="{ row }">
              <el-button size="small" :type="ACTION_TYPE[actionOf(row)]" :plain="actionOf(row) !== 'gen'"
                :loading="actionOf(row) === 'running'" @click.stop="openRow(row)">
                {{ actionText(row) }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <el-pagination class="pager" layout="total, prev, pager, next" :total="pagerTotal" :page-size="PAGE"
        :current-page="page" @current-change="toPage" />
      <p v-if="limited" class="muted">{{ t("generate.recentOnly", { n: RECENT_PAGES }) }}</p>
      <p v-if="list.capped" class="muted">{{ t("generate.capped", { n: LIST_LIMIT }) }}</p>
    </div>

    <!-- 详情：只管生成与删号。头部（数字、去分配）→ 物料行 / 生成记录 → 底部操作栏（范围、批量、生成）；不能生成的原因看物料行状态列 -->
    <el-drawer :model-value="!!detailPi" size="min(1600px, 96vw)" class="gen-drawer" @close="closeDetail">
      <template #header>
        <div v-if="ctx" class="dh">
          <div class="dh-title">
            <b>{{ ctx.pi_no }}</b>
            <span class="muted">{{ t("common.customer") }} {{ ctx.customer_code || "—" }}</span>
            <!-- 按单据选规则：本 PI 的默认规则（编码或自定义）与前缀（没有单据规则的单据、之后同步进来的单据用它）；还没选时不显示 -->
            <el-tag v-if="piRule" size="small" effect="plain" class="pi-rule">
              {{ t("generate.piRule", { rule: piRule.rule_code || t("generate.piRuleCustom"), prefix: piRule.prefix }) }}
            </el-tag>
            <!-- 双 SN：第二 SN 的规则与前缀（还没选时不显示） -->
            <el-tag v-if="dualOn && piRule2" size="small" effect="plain" type="warning" class="pi-rule">
              {{ t("generate.dual.piRule2", { rule: piRule2.rule_code || t("generate.piRuleCustom"), prefix: piRule2.prefix }) }}
            </el-tag>
            <!-- 双 SN 开关（整张 PI，用户判断）：本 PI 下有号时锁定，须全部删号后才能修改 -->
            <el-tooltip :disabled="!ctx.dual?.locked" :content="t('generate.dual.lockedTip')" placement="bottom">
              <span class="dual-sw">
                <el-switch :model-value="dualOn" size="small" :disabled="!!ctx.dual?.locked" :loading="busy === 'dual'"
                  :active-text="t('generate.dual.label')" @change="(v: any) => toggleDual(!!v)" />
              </span>
            </el-tooltip>
            <span class="push" />
            <el-button size="small" type="success" plain :disabled="!ctx.summary.pending_alloc" @click="goAllocate">
              {{ t("generate.goAllocate") }}<el-icon class="el-icon--right"><Right /></el-icon>
            </el-button>
          </div>
          <div class="kv">
            <span>{{ t("generate.orderTotal") }} <b class="num">{{ num(ctx.summary.total_qty) }}</b></span>
            <span>{{ t("generate.generated") }} <b class="num">{{ num(ctx.summary.generated_qty) }}</b></span>
            <span>{{ t("generate.quota") }} <b class="num">{{ num(ctx.summary.quota) }}</b></span>
            <span v-if="ctx.summary.transferred_in">{{ t("generate.transferredIn") }} <b class="num">{{ num(ctx.summary.transferred_in) }}</b></span>
            <span v-if="ctx.summary.suspended" class="warn">{{ t("generate.suspendedQty", { n: num(ctx.summary.suspended) }) }}</span>
            <span>{{ t("generate.nextSeq") }} <b class="num">{{ ctx.counter.next_seq }}</b></span>
            <el-button v-if="ctx.gaps?.count" link type="warning" size="small" @click="segDlg?.open({})">
              {{ t("generate.gapsLink", { n: num(ctx.gaps.count), qty: num(ctx.gaps.total) }) }}
            </el-button>
            <!-- 双 SN：第二前缀的空号段（第二 SN 独立编号时可用） -->
            <el-button v-if="dualOn && ctx.rule2?.gaps?.count" link type="warning" size="small" @click="segDlg?.open({ tab: 'free2' })">
              {{ t("generate.gaps2Link", { n: num(ctx.rule2.gaps.count), qty: num(ctx.rule2.gaps.total) }) }}
            </el-button>
          </div>
        </div>
      </template>

      <div v-if="ctx" ref="linesBox" v-loading="ctxLoading" class="drawer">
        <!-- 生成中：进度、取消 -->
        <GenProgress v-if="running" :running="running" :canceling="busy === 'cancel'" @cancel="cancelGen" />

        <!-- 只有三个页签：待处理 / 可生成 / 已生成（按处理步骤筛物料行）；页签名后不带数字；
             全部展开 / 全部收起与页签同一行（叠在页签头右端，页签头底线仍贯通整行） -->
        <div class="tabs-row">
          <el-tabs v-model="lineFilter" class="dtabs">
            <el-tab-pane v-for="f in FILTERS" :key="f" :label="t(`generate.filter.${f}`)" :name="f" />
          </el-tabs>
          <span class="fold-ops">
            <!-- 全选：勾选当前页签列出的全部可勾选单据（与逐张勾选单据头相同，整单），再点取消这些单据的勾选 -->
            <el-checkbox v-bind="allBillsMark" :disabled="!pickableBills.length" class="all-bills" @change="(v: any) => onAllBills(!!v)">{{ t("generate.selectAllBills") }}</el-checkbox>
            <el-button link type="primary" size="small" @click="foldAll(false)">{{ t("common.expandAll") }}</el-button>
            <el-button link type="primary" size="small" @click="foldAll(true)">{{ t("common.collapseAll") }}</el-button>
            <!-- 过滤配置（物料行失效条件，全系统一套）：点开弹窗设置业务状态、领料状态；有条件时按钮高亮，后面是本 PI 失效的行数 -->
            <el-button size="small" :type="voidActive ? 'warning' : ''" :plain="voidActive" class="void-btn" @click="openVoidDlg">
              <el-icon><Filter /></el-icon><span>{{ t("generate.void.button") }}</span><span v-if="voidActive" class="void-n num">{{ voidCount }}</span>
            </el-button>
          </span>
        </div>
        <!-- 已分配的单据删号后（或数量增加后）还有额度的，照常勾选生成 -->
        <div v-for="b in shownBills" :key="b.bill_no" class="bill">
          <!-- 点单据头展开 / 收起物料行；勾选框只管勾选 -->
          <div class="bill-h" @click="toggleFold(b.bill_no)">
            <el-icon class="fold" :class="{ open: !isFolded(b.bill_no) }"><ArrowRight /></el-icon>
            <!-- 勾选框跟随勾选状态（model-value 受控；Element Plus 的 checked 只是初始值，清空 / 全选后会对不上） -->
            <span @click.stop><el-checkbox :model-value="billCheck(b.bill_no).checked" :indeterminate="billCheck(b.bill_no).indeterminate" :disabled="!billPickable(b)" @change="(v: any) => onBill(b.bill_no, !!v)" /></span>
            <span v-if="billIdx(b.bill_no) >= 0" class="order">{{ billIdx(b.bill_no) + 1 }}</span>
            <b>{{ b.bill_no }}</b>
            <!-- 单据所属生产组织名称（小号加粗），在号段标签之前 -->
            <b v-if="billOrg(b)" class="bill-org">{{ billOrg(b) }}</b>
            <!-- 单据用的规则前缀：单独选（单据规则）/ 默认（沿用 PI 默认规则）；单据有号时前缀锁定（悬停提示）；双 SN 另显示第二前缀 -->
            <el-tooltip v-if="b.rule_view?.prefix" :disabled="!b.rule_view.locked_prefix" :content="t('generate.billRuleLocked', { prefix: b.rule_view.locked_prefix || '' })" placement="top">
              <el-tag size="small" effect="plain" :type="b.rule_view.layer === 'BILL' ? 'primary' : 'info'">
                {{ t("generate.billRule", { prefix: b.rule_view.prefix }) }} · {{ b.rule_view.layer === "BILL" ? t("generate.billRuleOwn") : t("generate.billRuleDefault") }}
              </el-tag>
            </el-tooltip>
            <el-tag v-if="dualOn && b.rule2_view?.prefix" size="small" effect="plain" type="warning">
              {{ t("generate.billRule", { prefix: b.rule2_view.prefix }) }} · {{ b.rule2_view.layer === "BILL" ? t("generate.billRuleOwn") : t("generate.billRuleDefault") }}
            </el-tag>
            <!-- 双 SN：单据里有「不生成 SN2」的行时显示行数（单据收起时也看得到） -->
            <el-tag v-if="dualOn && sn2OffCount(b)" size="small" type="info">{{ t("generate.sn2Off.billTag", { n: sn2OffCount(b) }) }}</el-tag>
            <!-- 单据号段：已用号段（本单据现有的号）、空闲号段（本单据删号腾出），没有时不显示，点开看明细 -->
            <span v-if="b.segments?.use_count" class="chip use" @click.stop="segDlg?.open({ bill: b.bill_no, tab: 'use' })">
              {{ t("generate.segUse", { n: num(b.segments.use_count), qty: num(b.segments.use_qty) }) }}
            </span>
            <span v-if="b.segments?.free_count" class="chip free" @click.stop="segDlg?.open({ bill: b.bill_no, tab: 'free' })">
              {{ t("generate.segFree", { n: num(b.segments.free_count), qty: num(b.segments.free_qty) }) }}
            </span>
            <el-tag v-if="b.alloc_state === 'ALLOCATED'" size="small" type="info">{{ t("allocate.state.ALLOCATED") }}</el-tag>
            <el-tag v-if="!b.in_snapshot" size="small" type="info">{{ t("generate.notInSnapshot") }}</el-tag>
            <el-tag v-if="b.state.suspend" size="small" type="warning">{{ suspendLabel(b.state.suspend) }}</el-tag>
            <el-tag v-if="b.state.leave_state" size="small" type="danger">{{ leaveStateLabel(b.state.leave_state) }}</el-tag>
            <el-tag v-if="b.state.pi_frozen" size="small" type="danger">{{ t("generate.piFrozen") }}</el-tag>
            <el-tag v-if="b.state.open_alerts" size="small" type="warning">{{ t("generate.openAlerts", { n: b.state.open_alerts }) }}</el-tag>
            <span class="push muted num">{{ t("generate.billCounts", { total: num(b.total_qty), gen: num(b.generated_qty), quota: num(b.quota) }) }}</span>
          </div>
          <!-- 列依次为附件项次、物料编码、ERP行号、客户 P/N、米数、产品单位、数量、已生成、已分配、可生成、状态、业务状态、开始 / 结束 SN 号、操作；
               各列最小宽度按本 PI 全部物料行的内容与表头量出（lineW），单行完整显示、不截断不折行，放不下时表格左右滑动；
               行按附件项次从小到大（shownBills） -->
          <div v-if="b.shown.length && !isFolded(b.bill_no)" :data-rows="b.bill_no" :style="rowsWin.holdStyle(b.bill_no)">
          <el-table v-if="winRows(b)" :data="winRows(b)!" :row-key="lineKey" size="small" class="lines" :row-class-name="lineClass" @row-click="onLineClick">
            <el-table-column :min-width="lineW.sel">
              <template #default="{ row }">
                <span class="sel" @click.stop>
                  <el-checkbox :model-value="isPicked(row)" :disabled="!!row.void" @change="(v: any) => pickLine(row, !!v)" />
                  <span v-if="genIdx(row) >= 0" class="order">{{ genIdx(row) + 1 }}</span>
                </span>
              </template>
            </el-table-column>
            <el-table-column :label="t('common.attachNo')" :min-width="lineW.attach">
              <template #default="{ row }">
                <!-- 金蝶有值也可改（页面值优先，留空即改回金蝶值）；生成时所选物料行不分单据按附件项次从小到大排号 -->
                <span class="cell-input attach-cell" @click.stop>
                  <el-input :model-value="draftOf(row, 'attach')" size="small" maxlength="64" :disabled="!!row.edit_lock || !!row.void"
                    :class="{ missing: !row.edit_lock && !row.void && !draftOf(row, 'attach') && !row.attach_k3 }"
                    :placeholder="row.attach_k3 ? t('generate.attachK3Placeholder', { v: row.attach_k3 }) : t('generate.attachRequired')"
                    @update:model-value="(v: string) => setDraft(row, 'attach', v)" @change="saveAttach(row)" />
                </span>
              </template>
            </el-table-column>
            <el-table-column :label="t('common.material')" :min-width="lineW.material">
              <template #default="{ row }">
                {{ row.material_code || t("generate.noMaterial") }}
              </template>
            </el-table-column>
            <el-table-column :label="t('common.lineNo')" prop="seq" :min-width="lineW.seq" />
            <!-- 客户 P/N：金蝶只显示字段，不参与生成 -->
            <el-table-column :label="t('orders.customerPn')" :min-width="lineW.pn">
              <template #default="{ row }">{{ row.customer_pn || "—" }}</template>
            </el-table-column>
            <el-table-column :label="t('common.length')" :min-width="lineW.length">
              <template #default="{ row }">
                <!-- 金蝶米数原样显示、原样使用，可改（留空即改回金蝶值）；金蝶为空时规则带米数须填写（标红） -->
                <span class="cell-input" @click.stop>
                  <el-input :model-value="draftOf(row, 'length')" size="small" maxlength="64" :disabled="!!row.edit_lock || !!row.void"
                    :class="{ missing: !row.edit_lock && !row.void && lengthMissing(row) }" :placeholder="lengthPlaceholder(row)"
                    @update:model-value="(v: string) => setDraft(row, 'length', v)" @change="saveLength(row)" />
                </span>
              </template>
            </el-table-column>
            <el-table-column :label="t('common.unit')" :min-width="lineW.unit">
              <template #default="{ row }">
                <!-- 金蝶产品单位原样显示、原样使用（含中文也照用），可改（留空即改回金蝶值）；金蝶为空时规则带单位须填写（标红） -->
                <span class="cell-input" @click.stop>
                  <el-input :model-value="draftOf(row, 'unit')" size="small" maxlength="64" :disabled="!!row.edit_lock || !!row.void"
                    :class="{ missing: !row.edit_lock && !row.void && unitMissing(row) }" :placeholder="unitPlaceholder(row)"
                    @update:model-value="(v: string) => setDraft(row, 'unit', v)" @change="saveUnit(row)" />
                </span>
              </template>
            </el-table-column>
            <!-- SN2：物料行生成 / 不生成 SN2，点一下即保存（双 SN 为总开关：关着时整列「不生成」、置灰；行上有号、失效时锁定，与附件项次同一口径） -->
            <el-table-column :label="t('generate.sn2Off.column')" :min-width="lineW.sn2Set">
              <template #default="{ row }">
                <span class="sn2-sw" @click.stop>
                  <el-tooltip :disabled="dualOn" :content="t('generate.sn2Off.dualOffTip')" placement="top">
                    <span>
                      <el-switch :model-value="dualOn && !row.sn2_off" size="small"
                        :disabled="!dualOn || !!row.edit_lock || !!row.void" :loading="busy === 'sn2:' + lineKey(row)"
                        @change="(v: any) => setSn2(row, !v)" />
                      <span class="sn2-txt" :class="{ off: !dualOn || row.sn2_off, dis: !dualOn || !!row.edit_lock || !!row.void }">
                        {{ dualOn && !row.sn2_off ? t("generate.sn2Off.on") : t("generate.sn2Off.off") }}
                      </span>
                    </span>
                  </el-tooltip>
                </span>
              </template>
            </el-table-column>
            <el-table-column :label="t('common.qty')" align="right" :min-width="lineW.qty">
              <template #default="{ row }"><span class="num">{{ num(row.qty) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('generate.generated')" align="right" :min-width="lineW.generated">
              <template #default="{ row }"><span class="num">{{ num(row.generated_qty) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('generate.allocated')" align="right" :min-width="lineW.allocated">
              <template #default="{ row }"><span class="num">{{ num(row.allocated_qty) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('generate.quota')" align="right" :min-width="lineW.quota">
              <template #default="{ row }"><span class="num" :class="{ zero: !row.quota }">{{ num(row.quota) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('common.status')" :min-width="lineW.status">
              <template #default="{ row }">
                <!-- 只显示一个状态，按先后取第一个满足的：待填写 → 需先选规则 → 其他拦截原因 → 可生成 → 已生成 → 已分配（见 stateIssue）；
                     没选中的行不拦（项次先后只管本次选中的范围） -->
                <el-tag v-if="stateIssue(row)" size="small" type="danger" effect="plain">{{ issueText(stateIssue(row)!) }}</el-tag>
                <el-tag v-else size="small" :type="LINE_STATE_TAG[lineState(row)]" disable-transitions>{{ t(`generate.lineState.${lineState(row)}`) }}</el-tag>
              </template>
            </el-table-column>
            <!-- 业务状态：金蝶明细的业务状态 / 领料状态（只显示；过滤配置按这两项判断失效），未取到为「—」 -->
            <el-table-column :label="t('generate.void.column')" :min-width="lineW.k3Status">
              <template #default="{ row }">{{ k3StatusText(row) }}</template>
            </el-table-column>
            <!-- 开始 / 结束 SN 号：物料行现有号中最小、最大的完整 SN（与分配页物料行同一口径）；还没有号为「—」 -->
            <el-table-column :label="t('generate.startSn')" :min-width="lineW.sn">
              <template #default="{ row }"><span class="sn-mono">{{ row.start_sn || "—" }}</span></template>
            </el-table-column>
            <el-table-column :label="t('generate.endSn')" :min-width="lineW.sn">
              <template #default="{ row }"><span class="sn-mono">{{ row.end_sn || "—" }}</span></template>
            </el-table-column>
            <!-- 双 SN：第二 SN 的开始 / 结束号（物料行现有号中最小、最大的第二 SN，与分配页同一口径） -->
            <template v-if="dualOn">
              <el-table-column :label="t('generate.startSn2')" :min-width="lineW.sn2">
                <template #default="{ row }"><span class="sn-mono">{{ row.start_sn2 || "—" }}</span></template>
              </el-table-column>
              <el-table-column :label="t('generate.endSn2')" :min-width="lineW.sn2">
                <template #default="{ row }"><span class="sn-mono">{{ row.end_sn2 || "—" }}</span></template>
              </el-table-column>
            </template>
            <!-- 操作列：有号时删号（生成的与导入的号都能删，状态不限，已分配的也可删）；选规则按整张 PI，在底部操作栏 -->
            <el-table-column :label="t('common.actions')" :min-width="lineW.actions" align="right">
              <template #default="{ row }">
                <span class="ops" @click.stop>
                  <el-button v-if="lineFilter !== 'TODO' && hasSns(row)" link type="danger" size="small"
                    :disabled="!!running" @click="openDelete([row])">{{ t("generate.delete") }}</el-button>
                </span>
              </template>
            </el-table-column>
          </el-table>
          </div>
          <p v-else-if="!b.shown.length && !b.lines.length" v-show="!isFolded(b.bill_no)" class="muted no-lines">{{ t("generate.noLines") }}</p>
        </div>
        <p v-if="!shownBills.length" class="muted no-lines">{{ t("common.empty") }}</p>
      </div>

      <!-- 底部操作栏（三个页签相同；按钮名称固定，不带行数、枚数）：左侧对勾选的行操作（不显示已选几单几行） —— 恢复默认值（所选还没号的行手填的附件项次、米数、
           产品单位改回金蝶值，点了直接执行、不弹确认也不提示成功，没有可恢复的行时置灰；取消勾选用「全选」框或逐个取消）、选规则、
           删号（所选行中有号时可点，按所选行删，弹窗里可改为按 SN 起止号；所选行都没号或未勾选时置灰）；右侧生成 —— 生成范围、
           流水来源（弹层：从最大号之后 / 指定起止号、空闲号段）、生成 N 枚（唯一主按钮） -->
      <template #footer>
        <div v-if="ctx" class="bar">
          <el-button :disabled="!defaultRows.length" :loading="busy === 'default'" @click="restoreDefault(defaultRows)">{{ t("generate.restoreDefault") }}</el-button>
          <!-- 选规则按单据：作用于所选物料行所在的整张单据（起始号记在这些单据的登记上）；没有勾选时置灰 -->
          <el-button :disabled="!pickedRows.length" :loading="busy === 'rule'" @click="openRuleDialog(pickedRows)">{{ t("generate.libraryRuleBtn") }}</el-button>
          <!-- 双 SN：第二 SN 的规则（配置方式、按单据的逻辑与第一 SN 相同） -->
          <el-button v-if="dualOn" :disabled="!pickedRows.length" :loading="busy === 'rule2'" @click="openRuleDialog(pickedRows, true, 2)">{{ t("generate.dual.ruleBtn") }}</el-button>
          <!-- 删号：所选行中有号时可点，按所选行删（弹窗里可改为按 SN 起止号）；所选行都没号或未勾选时置灰 -->
          <el-button type="danger" plain :disabled="!!running || !deleteRows.length" @click="deleteDlg?.open({ lines: deleteRows })">
            {{ t("generate.deleteMenu") }}
          </el-button>
          <span class="push" />
          <span class="scope">
            {{ t("generate.scopeLabel") }}<b>{{ pickedRows.length ? t("generate.scopeLines", { n: pickedRows.length }) : t("generate.scopeNone") }}</b><br>
            <!-- 双 SN：SN2 生成与不生成的行混选时不能一起生成（不预演、按钮置灰），一键只留一种 -->
            <template v-if="sn2Mix">
              <span class="warn">{{ t("generate.sn2Off.mix", sn2Mix) }}</span>
              <span class="mix-links">
                <el-button link type="primary" size="small" class="mix-link" @click="pickOnly(false)">{{ t("generate.sn2Off.onlyOn") }}</el-button>
                <el-button link type="primary" size="small" class="mix-link" @click="pickOnly(true)">{{ t("generate.sn2Off.onlyOff") }}</el-button>
              </span>
            </template>
            <span v-else-if="multiPrefix" class="warn">{{ multiPrefix }}</span>
            <template v-else>{{ pickedRows.length ? t("generate.scopeSelHint") : t("generate.scopeNoneHint") }}</template>
          </span>
          <span class="vsep" />
          <SeqSource v-model="seq" :gaps="selGaps" :first="gen.preview?.generatable ? gen.preview.start_seq : null" />
          <!-- 双 SN：第二 SN 的流水（默认跟随第一 SN；独立编号时与第一 SN 的流水来源同样可选，空号段为第二前缀的） -->
          <SeqSource v-if="dualOn" v-model="seq2" second :disabled="sn1Only" :gaps="selGaps2"
            :first="gen.preview?.generatable && gen.preview.sub?.mode === 'MAX' ? gen.preview.sub.start_seq : null" />
          <el-button type="primary" :loading="gen.loading" :disabled="!canGen" @click="genDlg = true">
            {{ dualOn && !sn1Only ? t("generate.dual.genBtn", { n: num(gen.preview?.generatable ? gen.preview.qty : 0), m: num(gen.preview?.generatable ? gen.preview.qty * 2 : 0) })
              : t("generate.genBtn", { n: num(gen.preview?.generatable ? gen.preview.qty : 0) }) }}
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 默认值按所选单据（selRule：单据规则相同时为它，有锁定的单据时为锁定的，否则为 PI 默认规则） -->
    <RuleDialog v-if="ctx" v-model="ruleDlg.open" :pi="ctx.pi_no" :lines="ruleDlg.lines" :options="ctx.rule_options" :rule-prefix="selRule(1).rulePrefix" :prefix-locked="ctx.prefix_locked" :bill-formats="ctx.bill_formats" :next-seq="selRule(1).nextSeq" :pi-quota="piQuota" :has-default="!!ctx.pi_rule" @saved="reloadCtx" />
    <!-- 双 SN：第二 SN 的规则（同一个对话框，规则选项、默认前缀、锁定前缀取 ctx.rule2） -->
    <RuleDialog v-if="ctx?.rule2" v-model="ruleDlg.open2" :slot="2" :pi="ctx.pi_no" :lines="ruleDlg.lines" :options="ctx.rule2.rule_options" :rule-prefix="selRule(2).rulePrefix" :prefix-locked="ctx.rule2.prefix_locked" :bill-formats="ctx.rule2.bill_formats" :next-seq="selRule(2).nextSeq" :pi-quota="piQuota" :has-default="!!ctx.rule2.rule" @saved="reloadCtx" />

    <GenConfirmDialog v-model="genDlg" :preview="gen.preview" :unlock-limit="unlockLimit"
      :loading="busy === 'run'" @confirm="runGen" />

    <DeleteDialog v-if="ctx" ref="deleteDlg" :pi="ctx.pi_no" :dual="dualOn" @done="afterDelete" />

    <SegmentsDialog v-if="ctx" ref="segDlg" :pi="ctx.pi_no" :gaps="ctx.gaps" :gaps2="ctx.rule2?.gaps" :dual="dualOn" @use="useRange" />

    <!-- 过滤配置（物料行失效条件，全系统一套）：两项都空 = 不过滤；空的一项不限；两项都有值须同时满足。
         命中的物料行不隐藏，整行置灰失效（不能勾选，不参与排号、计数及之后的操作）。点「确定」才保存 -->
    <el-dialog v-model="voidDlg.open" :title="t('generate.void.button')" width="460px" :close-on-click-modal="false" append-to-body>
      <el-form label-width="auto" class="void-form">
        <el-form-item :label="t('generate.void.biz')">
          <el-select v-model="voidDlg.biz" multiple clearable :placeholder="t('generate.void.any')">
            <el-option v-for="c in BIZ_CODES" :key="c" :value="c" :label="t(`generate.void.bizStatus.${c}`)" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('generate.void.pick')">
          <el-select v-model="voidDlg.pick" multiple clearable :placeholder="t('generate.void.any')">
            <el-option v-for="c in PICK_CODES" :key="c" :value="c" :label="t(`generate.void.pickStatus.${c}`)" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="void-foot">
          <span class="muted small">{{ voidUpdated }}</span>
          <span>
            <el-button @click="voidDlg.biz = []; voidDlg.pick = []">{{ t("generate.void.clear") }}</el-button>
            <el-button @click="voidDlg.open = false">{{ t("common.cancel") }}</el-button>
            <el-button type="primary" :loading="voidDlg.saving" @click="saveVoid">{{ t("common.confirm") }}</el-button>
          </span>
        </div>
      </template>
    </el-dialog>

    <!-- PI / 客户规则：整张 PI 的默认规则，不常用 -->
  </div>
</template>

<script setup lang="ts">
import { computed, h, nextTick, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from "vue";
import { useRouter } from "vue-router";
import { usePageRoute } from "@/composables/usePageRoute";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "@/api";
import { ApiError } from "@/api/http";
import {
  billMark, billMarks, dupAttach, emptySel, genLimit, genOrder, lineOrder, lineSort, scopeBody, selectedLines, seq2Source, seqSource, toggleBill, toggleLine,
} from "@/genScope.js";
import { useFactories } from "@/composables/useFactories";
import { useTime } from "@/composables/useTime";
import { leaveStateLabel, suspendLabel } from "@/constants";
import { useAuthStore } from "@/stores/auth";
import type { OrderLine } from "@/types/api";
import PageHead from "@/components/PageHead.vue";
import { usePageRefresh } from "@/composables/usePageRefresh";
import FactorySelect from "@/components/FactorySelect.vue";
import RuleDialog from "@/views/generate/RuleDialog.vue";
import DeleteDialog from "@/views/generate/DeleteDialog.vue";
import SeqSource, { type SeqValue } from "@/views/generate/SeqSource.vue";
import GenConfirmDialog from "@/views/generate/GenConfirmDialog.vue";
import GenProgress from "@/views/generate/GenProgress.vue";
import SegmentsDialog from "@/views/generate/SegmentsDialog.vue";
import { num, pct } from "@/views/generate/format";
import { buttonWidth, colWidth, tagWidth, textWidth } from "@/colWidth.js";
import { useLineDrafts } from "@/views/generate/useLineDrafts";
import { useRowWindow } from "@/views/generate/useRowWindow";

type Tab = "TO_GENERATE" | "GENERATED";
type Action = "running" | "view" | "gen" | "pick";
type TagType = "" | "info" | "primary" | "success" | "warning" | "danger";
type LineRef = { bill_no: string; seq: number };
/** 物料行页签按处理步骤：待处理 → 可生成 → 已生成 */
type Filter = "TODO" | "GEN" | "GENERATED";
type LineState = "TODO" | "GEN" | "GENERATED" | "DONE" | "NONE" | "VOID";

const TABS: Tab[] = ["TO_GENERATE", "GENERATED"];
const FILTERS: Filter[] = ["TODO", "GEN", "GENERATED"];
const PAGE = 20;
/** 各页签只列最近 3 页，更早的用搜索；生成中的 PI 排在「待生成」最前，不受此限（F-10 第 2 条）。 */
const RECENT_PAGES = 3;
const LIST_LIMIT = 500;
const ACTION_TYPE: Record<Action, TagType> = { running: "primary", view: "", gen: "primary", pick: "primary" };
const LINE_STATE_TAG: Record<LineState, TagType> = { TODO: "danger", GEN: "primary", GENERATED: "success", DONE: "info", NONE: "info", VOID: "info" };
/** 物料行失效条件的选项：业务状态（金蝶 1 计划 … 7 结算）、领料状态（1 未领料 … 4 超额领料） */
const BIZ_CODES = ["1", "2", "3", "4", "5", "6", "7"];
const PICK_CODES = ["1", "2", "3", "4"];

const { t } = useI18n();
// 页签缓存下本页在后台时不跟随别的页面的地址参数，也不改写地址
const route = usePageRoute();
const router = useRouter();
const { nameOf } = useFactories();
const store = useAuthStore();
const { fmt: fmtTime } = useTime();
const issueText = (c: string) => t(`generate.issue.${c}`);
/** 重新填写即可（缺附件项次、米数、产品单位，附件项次不是数字）：状态「待填写」（FILL） */
const FILL_ISSUES = ["ATTACH_EMPTY", "LENGTH_EMPTY", "UNIT_EMPTY", "ATTACH_NOT_NUMERIC"];
/** 重新选规则即可（没有规则、规则须换前缀、与单据登记的前缀不同、单据已用别的前缀出号）：状态「需先选规则」（NO_RULE） */
const RULE_ISSUES = ["NO_RULE", "RULE_PREFIX", "RULE_PI_PREFIX", "RULE_BILL_LOCKED"];
/** 双 SN：第二 SN 的规则要重新选（没选、须换前缀、与单据登记的第二前缀不同、单据已用别的第二前缀出号）：状态「需先选第二 SN 规则」（NO_RULE2） */
const RULE2_ISSUES = ["NO_RULE2", "RULE2_PREFIX", "RULE2_PI_PREFIX", "RULE2_BILL_LOCKED"];
/** 状态列的不能生成原因（只显示一个，按先后取第一个）：待填写 → 需先选规则 → 前缀正被第二 SN 使用 → 需先选第二 SN 规则 →
 *  第二前缀正被第一 SN 使用 → 其他拦截原因（PI 变更冻结、失去对应等，按后端给的先后）；没有额度或没有原因时为 null
 *  （按 lineState 显示可生成 / 已生成 / 已分配 / 无额度 / 失效）。
 *  前缀正被另一用途使用（RULE_ROLE / RULE2_ROLE，2026-12-28）：选规则后别的 PI 先按另一用途生成了，须重新选规则。 */
function stateIssue(l: OrderLine): string | null {
  const is = l.quota && !l.void ? l.issues || [] : [];
  if (!is.length) return null;
  if (is.some((i) => FILL_ISSUES.includes(i))) return "FILL";
  if (is.some((i) => RULE_ISSUES.includes(i))) return "NO_RULE";
  if (is.includes("RULE_ROLE")) return "RULE_ROLE";
  if (is.some((i) => RULE2_ISSUES.includes(i))) return "NO_RULE2";
  if (is.includes("RULE2_ROLE")) return "RULE2_ROLE";
  return is[0];
}
const busy = ref("");

// ================================================================ PI 列表

const tab = ref<Tab>("TO_GENERATE");
const q = ref("");
const page = ref(1);
const listLoading = ref(false);
/** 服务端分页：items 只含本页，total 为页签、生产组织筛选后的 PI 数 */
const list = ref<any>({ items: [], total: 0, capped: false, summary: { quota: 0, pending_alloc: 0, unbatched: 0 }, synced_at: null });
/** 生产组织筛选（空 = 全部）：按 PI 的生产组织（orgs，一张 PI 可有多个组织）在服务端筛（factory_code）。 */
const factory = ref("");
const limited = computed(() => !q.value.trim() && list.value.total > PAGE * RECENT_PAGES);
/** 分页器的总数：不搜索时只列最近 RECENT_PAGES 页 */
const pagerTotal = computed(() => (limited.value ? PAGE * RECENT_PAGES : list.value.total));
let listTimer: ReturnType<typeof setTimeout> | undefined;
/** 只认最后一次请求的结果（快速翻页、切换页签时先发的请求可能后回来） */
let listSeq = 0;

/**
 * 取 PI 列表（当前页）。silent：不显示加载中、停在当前页（生成进度轮询、详情操作后刷新）；
 * 否则回到第 1 页（切换页签、搜索、组织筛选）。keepPage：翻页时显示加载中但停在指定页。
 */
async function loadList(silent = false, keepPage = silent) {
  clearTimeout(listTimer);
  if (!keepPage) page.value = 1;
  const seqNo = ++listSeq;
  if (!silent) listLoading.value = true;
  try {
    const r = await api.genPis({ tab: tab.value, q: q.value.trim(), factory_code: factory.value || undefined, page: page.value, page_size: PAGE });
    if (seqNo !== listSeq) return;
    // 本页已没有行（如生成完后 PI 移到别的页签、行数变少）：回到最后一页
    const last = Math.max(1, Math.ceil(Math.min(r.total, !q.value.trim() ? PAGE * RECENT_PAGES : r.total) / PAGE));
    if (!r.items.length && page.value > last) {
      page.value = last;
      return loadList(silent, true);
    }
    list.value = r;
  } finally {
    if (seqNo === listSeq) listLoading.value = false;
  }
  // 有生成中的 PI 时定时刷新进度（生成中的排在「待生成」最前，在第 1 页）
  if (list.value.items.some((x: any) => x.running)) listTimer = setTimeout(() => loadList(true), 3000);
}

function toPage(p: number) {
  page.value = p;
  loadList(false, true);
}

/** 行上按钮（F-10 第 3 条中与生成有关的部分，按顺序判断）。 */
function actionOf(row: any): Action {
  if (row.status === "GENERATING") return "running";
  if (row.status === "CANNOT") return "view";
  if (row.quota > 0) return row.status === "NEED_RULE" ? "pick" : "gen";
  return "view";
}

/** 按钮文字；生成中带进度百分比（列表不设状态列，进度显示在按钮上）。 */
function actionText(row: any): string {
  const a = actionOf(row);
  const label = t(`generate.action.${a}`);
  return a === "running" && row.running ? `${label} ${pct(row.running)}%` : label;
}

const frozenText = (row: any) => t("generate.frozenBills", { n: row.frozen_bills });
const orgNames = (row: any): string[] => (row.orgs || []).map((o: string) => nameOf(o));
/** 详情单据头的生产组织名称：取单据所属组织的名称（详情带的 org_name：金蝶订单快照，已离开快照的取单据台账），
 *  没有名称时按组织编号查生产组织列表。 */
const billOrg = (b: any): string => b.org_name || (b.org_code ? nameOf(b.org_code) : "");

/** 生产组织列放不下时在组织之间换行，列宽不超过此值（单个组织名称更长时按最长的名称）。 */
const ORGS_MAX_W = 240;
/** 按钮加载图标（生成中）占的宽度：图标 14px + 间距 6px。 */
const LOADING_ICON_W = 20;

/** PI 列表各列宽度：按本页的行（服务端分页，只有本页数据）的内容量出。 */
const listW = computed(() => {
  const rows: any[] = list.value.items;
  const nums = (f: (r: any) => unknown) => rows.map((r) => textWidth(num(f(r) as number)));
  const orgW = rows.map((r) => {
    const names = orgNames(r);
    const longest = Math.max(0, ...names.map((n) => textWidth(n + "、")));
    return Math.max(longest, Math.min(ORGS_MAX_W, textWidth(names.join("、"))));
  });
  return {
    pi: colWidth("PI", rows.map((r) => textWidth(r.pi_no, { bold: true }) + (r.frozen_bills ? 6 + tagWidth(frozenText(r)) : 0)), { min: 120 }),
    customer: colWidth(t("common.customer"), rows.map((r) => textWidth(r.customer_code || "—"))),
    bills: colWidth(t("generate.bills"), nums((r) => r.bills)),
    total: colWidth(t("generate.orderTotal"), nums((r) => r.total_qty)),
    generated: colWidth(t("generate.generated"), nums((r) => r.generated_qty)),
    transferredIn: colWidth(t("generate.transferredIn"), nums((r) => r.transferred_in)),
    quota: colWidth(t("generate.quota"), nums((r) => r.quota)),
    pendingAlloc: colWidth(t("generate.pendingAlloc"), nums((r) => r.pending_alloc)),
    factory: colWidth(t("common.factory"), orgW),
    modify: colWidth(t("orders.modifyDate"), rows.map((r) => textWidth(r.modify_time || "—"))),
    action: colWidth(t("common.actions"), rows.map((r) => buttonWidth(actionText(r)) + (actionOf(r) === "running" ? LOADING_ICON_W : 0))),
  };
});

function openRow(row: any) {
  openDetail({ pi: row.pi_no });
}

// ================================================================ 详情

const detailPi = ref("");
/** 详情整份替换、不在原对象上改，用 shallowRef：物料行多时不必逐行做响应式代理 */
const ctx = shallowRef<any>(null);
const ctxLoading = ref(false);

const allLines = computed<OrderLine[]>(() => (ctx.value ? ctx.value.bills.flatMap((b: any) => b.lines) : []));
/** 单据编号 → 单据、物料行 key → 物料行：物料行多时按 key 查，不逐行查找 */
const billByNo = computed(() => new Map<string, any>((ctx.value?.bills ?? []).map((b: any) => [b.bill_no, b])));
const lineByKey = computed(() => new Map(allLines.value.map((l) => [lineKey(l), l])));
/** 可选规则的物料行（失效的除外）：没有勾选时「选规则」按这些行。 */
const ruleLines = computed(() => allLines.value.filter((l) => !l.void));
/** 本 PI 的默认规则（没有单据规则的单据用它），没选时为 null。 */
const piRule = computed<any>(() => (ctx.value?.pi_rule?.prefix ? ctx.value.pi_rule : null));
/** 所选单据（ruleDlg 打开时为对话框的单据）的「选规则」默认值与下一个流水（slot 2 = 第二 SN）：
 *  所选单据用同一个单据规则时为它；有单据已出号锁定时为锁定单据的；否则为 PI 默认规则（rules.pi_prefix）。 */
function selRule(slot: number): { rulePrefix: any; nextSeq: number | undefined } {
  const c = ctx.value;
  const base = slot === 2 ? c?.rule2 : c;
  const def = { rulePrefix: base?.rule_prefix, nextSeq: base?.counter?.next_seq };
  if (!c) return def;
  const rows = ruleDlg.lines.length ? ruleDlg.lines : pickedRows.value;
  const nos = [...new Set(rows.map((l) => l.bill_no))];
  const views = nos.map((no) => billByNo.value.get(no)?.[slot === 2 ? "rule2_view" : "rule_view"]).filter(Boolean);
  if (!views.length) return def;
  const keyOf = (v: any) => (v.layer === "BILL" ? `B:${v.prefix}:${JSON.stringify(v.rule_prefix?.custom ?? null)}` : "PI");
  const locked = views.find((v: any) => v.locked_prefix);
  const pick = new Set(views.map(keyOf)).size === 1 ? views[0] : locked;
  if (!pick || pick.layer !== "BILL" || !pick.rule_prefix) return def;
  const gaps = c.prefix_gaps?.[pick.prefix];
  return { rulePrefix: pick.rule_prefix, nextSeq: gaps ? gaps.next_seq : def.nextSeq };
}
/** 勾选的、还有额度的物料行所在单据用的前缀（第一 SN；双 SN 另看第二 SN）：前缀不止一个时不能一起生成，返回提示，否则为 ""。 */
const multiPrefix = computed(() => {
  const c = ctx.value;
  if (!c) return "";
  for (const key of ["rule_view", ...(dualOn.value ? ["rule2_view"] : [])]) {
    const by = new Map<string, string[]>();
    for (const l of pickedRows.value) {
      if (!(Number(l.quota) > 0)) continue;
      // 不生成 SN2 的行不看 SN2 的前缀
      if (key === "rule2_view" && (l as any).sn2_off) continue;
      const p = billByNo.value.get(l.bill_no)?.[key]?.prefix;
      if (!p) continue;
      const xs = by.get(p) ?? [];
      if (!xs.includes(l.bill_no)) xs.push(l.bill_no);
      by.set(p, xs);
    }
    if (by.size > 1) {
      const detail = [...by.entries()].map(([p, xs]) => `${xs.join("、")} → ${p}`).join("；");
      return t("generate.multiPrefix", { detail: (key === "rule2_view" ? `${t("generate.dual.label")} ` : "") + detail });
    }
  }
  return "";
});
/** 双 SN：所选、还有额度的物料行里 SN2 生成 / 不生成各几行；两种都有时不能一起生成（底部提示、不预演），否则为 null */
const quotaPicked = computed(() => pickedRows.value.filter((l) => Number(l.quota) > 0));
const sn2Mix = computed(() => {
  if (!dualOn.value) return null;
  const off = quotaPicked.value.filter((l: any) => l.sn2_off).length;
  const on = quotaPicked.value.length - off;
  return off && on ? { on, off } : null;
});
/** 只勾了「不生成 SN2」的行：这次只生成 SN1（SN2 流水置灰，按钮「生成 N 枚」） */
const sn1Only = computed(() => dualOn.value && quotaPicked.value.length > 0 && quotaPicked.value.every((l: any) => l.sn2_off));
/** 混选时一键只留一种行（off：只留不生成 SN2 的；没有额度的行照留），按原来的顺序改为点选物料行 */
function pickOnly(off: boolean) {
  const keep = pickedRows.value.filter((l: any) => !(Number(l.quota) > 0) || !!l.sn2_off === off);
  sel.value = { bills: [], lines: keep.map((l) => ({ bill_no: l.bill_no, seq: l.seq })) };
}
/** 单据里设为「不生成 SN2」的行数（失效的不算） */
const sn2OffCount = (b: any) => b.lines.filter((l: any) => l.sn2_off && !l.void).length;
/** 改物料行的 SN2 设置：点一下即保存（不弹确认） */
async function setSn2(row: OrderLine, off: boolean) {
  if (!ctx.value) return;
  busy.value = "sn2:" + lineKey(row);
  try {
    await api.genSn2Off(ctx.value.pi_no, [{ bill_no: row.bill_no, seq: row.seq }], off);
    ElMessage.success(t("common.saved"));
    await reloadCtx();
  } finally {
    busy.value = "";
  }
}
/** 「流水」弹层的空号段：按所选单据用的前缀（与 PI 默认规则不同时取 ctx.prefix_gaps），没有勾选时为 PI 默认规则的。 */
const selGaps = computed(() => {
  const c = ctx.value;
  if (!c) return null;
  const p = [...new Set(pickedRows.value.map((l) => billByNo.value.get(l.bill_no)?.rule_view?.prefix).filter(Boolean))];
  return p.length === 1 && c.prefix_gaps?.[p[0] as string] ? c.prefix_gaps[p[0] as string] : c.gaps;
});
/** 「第二 SN 流水」弹层的空号段：同上，按所选单据第二 SN 用的前缀（ctx.rule2.prefix_gaps），没有勾选时为第二 SN 默认规则的。 */
const selGaps2 = computed(() => {
  const r2 = ctx.value?.rule2;
  if (!r2) return null;
  const p = [...new Set(pickedRows.value.map((l) => billByNo.value.get(l.bill_no)?.rule2_view?.prefix).filter(Boolean))];
  return p.length === 1 && r2.prefix_gaps?.[p[0] as string] ? r2.prefix_gaps[p[0] as string] : r2.gaps;
});
/** 本 PI 全部物料行还可生成的数量之和：各物料行共用 PI 的一套流水，规则对话框按它给流水位数的默认值 */
const piQuota = computed(() => allLines.value.reduce((n, l) => n + (Number(l.quota) || 0), 0));
const limits = computed(() => ctx.value?.limits || { default: 10000, max: 500000, sync_threshold: 5000 });

async function openDetail(key: { pi?: string; bill_no?: string }) {
  detailPi.value = key.pi || key.bill_no || "";
  ctx.value = null;
  clearSelection();
  // 流水来源每张 PI 重新选：默认从最大号之后；双 SN 第二 SN 默认跟随第一 SN
  seq.value = { mode: "MAX", start: null, end: null, gaps: [] };
  seq2.value = { mode: "FOLLOW", start: null, end: null, gaps: [] };
  winCache.clear();
  // 单据默认全部收起（详情到手、渲染之前就收起，免得先把全部物料行画一遍）；从单据进来的展开该单
  await loadCtx(key, true);
  if (!ctx.value) return;
  // 打开时停在第一个还有物料行的步骤
  lineFilter.value = FILTERS.find((f) => filterCount.value[f] > 0) ?? "TODO";
  detailPi.value = ctx.value.pi_no;
  if (key.bill_no && isFolded(key.bill_no)) toggleFold(key.bill_no);
  if (route.active && route.query.pi !== ctx.value.pi_no) router.replace({ query: { pi: ctx.value.pi_no } });
  schedulePreview();
}

async function loadCtx(key: { pi?: string; bill_no?: string }, fold = false) {
  ctxLoading.value = true;
  try {
    const r: any = await api.genContext(key);
    if (fold) folded.value = new Set(r.bills.map((b: any) => b.bill_no as string));
    ctx.value = r;
  } catch {
    if (!ctx.value) detailPi.value = "";
  } finally {
    ctxLoading.value = false;
  }
  const rj = ctx.value?.running_job;
  if (rj && rj.status === "RUNNING") startPoll(rj);
}

async function reloadCtx() {
  if (!detailPi.value) return;
  const before = lineTabs();
  await loadCtx({ pi: detailPi.value });
  nextStep(before);
  schedulePreview();
  loadList(true);
}

const lineKey = (l: LineRef) => `${l.bill_no}#${l.seq}`;
/** 各物料行当前落在哪些页签（刷新前记下，刷新后比较哪些行离开了当前页签）。 */
function lineTabs(): Map<string, Filter[]> {
  return new Map(allLines.value.map((l) => [lineKey(l), FILTERS.filter((f) => FILTER_OK[f](l))]));
}

/** 页签跟着数据走：每次操作刷新后，
 *  1. 有物料行离开了当前页签（如补齐规则 / 附件项次 / 米数后变为可生成、生成后变为已生成、撤销后回到可生成），
 *     转到这些行现在所在的、排在当前页签之后的第一个页签（待处理 → 可生成 → 已生成，到头再从前面找）；
 *  2. 没有行移动但当前页签已空，转到下一个还有物料行的页签。
 *  转过去时不提示，展开这些行所在的单据、回到顶部。 */
function nextStep(before: Map<string, Filter[]>) {
  if (!ctx.value) return;
  const cur = lineFilter.value;
  const i = FILTERS.indexOf(cur);
  const order = [...FILTERS.slice(i + 1), ...FILTERS.slice(0, i)];
  const moved = allLines.value.filter((l) => before.get(lineKey(l))?.includes(cur) && !FILTER_OK[cur](l));
  const to = moved.length
    ? order.find((f) => moved.some((l) => FILTER_OK[f](l)))
    : filterCount.value[cur] > 0
      ? undefined
      : order.find((f) => filterCount.value[f] > 0);
  if (!to) return;
  lineFilter.value = to;
  if (moved.length) {
    const s = new Set(folded.value);
    for (const l of moved) s.delete(l.bill_no);
    folded.value = s;
  }
  document.querySelector(".gen-drawer .el-drawer__body")?.scrollTo({ top: 0 });
}

function closeDetail() {
  // 点选时自动填、还没保存的附件项次先保存
  flushAutoAttach();
  detailPi.value = "";
  ctx.value = null;
  stopPoll();
  if (route.active && (route.query.pi || route.query.bill_no)) router.replace({ query: {} });
}

// ---------------- 规则：物料行

const ruleDlg = reactive({ open: false, open2: false, lines: [] as OrderLine[] });

/** 双 SN：本 PI 是否开启、第二 SN 的规则（PI 级，还没选为 null） */
const dualOn = computed(() => !!ctx.value?.dual?.dual);
const piRule2 = computed(() => (ctx.value?.rule2?.rule as any) ?? null);

/** 开 / 关双 SN（作用于整张 PI）：开启前确认（有号后不能关闭）；本 PI 下有号时开关锁定 */
async function toggleDual(on: boolean) {
  if (!ctx.value) return;
  if (on) {
    try {
      await ElMessageBox.confirm(t("generate.dual.confirmOn"), t("generate.dual.label"), { type: "warning" });
    } catch {
      return;
    }
  }
  busy.value = "dual";
  try {
    await api.genDual(ctx.value.pi_no, on);
    await reloadCtx();
  } finally {
    busy.value = "";
  }
}

/** 底部「选规则」打开规则对话框（按单据：保存时作用于所选物料行所在的整张单据，勾选了本 PI 全部单据时同时改 PI 默认规则；
 *  默认自定义页签，默认值见 selRule：本 PI 还没有规则时前缀默认点选的第一个单据编码后 7 位）。
 *  打开前先查附件项次（只查还有额度、要生成的行；生成时所选物料行不分单据按附件项次从小到大排号）：
 *  1. 有没填的：跳到第一条没填的行（按排号顺序），提示补全，不打开；
 *  2. 有相同的（不分单据）：跳到这些行，提示同一项次内按单据勾选先后、单据内按行号生成，可继续选规则或回去修改。 */
async function openRuleDialog(lines: OrderLine[], check = true, slot = 1) {
  const keys = lines.map(lineKey);
  busy.value = slot === 2 ? "rule2" : "rule";
  try {
    // 点选时自动填、还没保存的附件项次先保存（会刷新详情）
    await flushAutoAttach();
  } finally {
    busy.value = "";
  }
  const rows = keys.map((k) => lineByKey.value.get(k)).filter(Boolean) as OrderLine[];
  if (!rows.length) return;
  // 没有勾选、按整张 PI 选规则时不查附件项次（生成时按所选行再查）
  const todo = check ? genOrder(rows.filter((l) => l.quota > 0), attachOf) : [];
  const missing = todo.filter((l) => !attachOf(l));
  if (missing.length) {
    jumpTo(missing.slice(0, 1), true);
    ElMessage.warning(t("generate.attachMissingJump", { bill: missing[0].bill_no, seq: missing[0].seq, n: missing.length }));
    return;
  }
  const dups = dupAttach(todo, attachOf);
  if (dups.length) {
    jumpTo(dups.flatMap((g: any) => g.lines));
    // 单据多时列出的物料行很长：限高、框内滚动，按钮留在屏幕内
    const items = dups.map((g: any) => t("generate.attachDupItem", { attach: g.attach, lines: dupLines(g.lines) })).join("\n");
    const text = h("div", [
      h("div", t("generate.attachDupHint")),
      h("div", { class: "attach-dups", style: { maxHeight: "min(320px, 50vh)", overflow: "auto" } }, items),
    ]);
    try {
      await ElMessageBox.confirm(text, t("generate.attachDupTitle"), {
        type: "warning",
        confirmButtonText: t("generate.attachDupGoOn"),
        cancelButtonText: t("generate.attachDupEdit"),
        customStyle: { whiteSpace: "pre-line" },
      });
    } catch {
      return;
    }
  }
  ruleDlg.lines = rows;
  // 按单据选规则：只勾了单据里一部分物料行时提示作用于整张单据（失效的行不算）
  const chosen = new Set(rows.map(lineKey));
  const partial = [...new Set(rows.map((l) => l.bill_no))].filter((no) => {
    const b = billByNo.value.get(no);
    return b && b.lines.some((l: OrderLine) => !l.void && !chosen.has(lineKey(l)));
  });
  if (partial.length) ElMessage.info(t("generate.ruleWholeBill", { bills: partial.join("、") }));
  if (slot === 2) ruleDlg.open2 = true;
  else ruleDlg.open = true;
}

/** 相同附件项次提示里一组物料行的文字（按生成顺序）：单据 X ERP行号 n、…… */
const dupLines = (ls: OrderLine[]) => ls.map((l) => t("generate.attachDupLine", { bill: l.bill_no, seq: l.seq })).join("、");

/** 物料行当前的附件项次（含页面上还没保存的填写）。 */
const attachOf = (l: OrderLine) => (draftOf(l, "attach") ?? "").trim();

/** 跳到物料行：切到它所在的页签、展开所在单据、滚动到第一行并高亮这些行；focus 时把光标放进第一行的附件项次。 */
const flash = ref(new Set<string>());
let flashTimer: ReturnType<typeof setTimeout> | undefined;
async function jumpTo(rows: OrderLine[], focus = false) {
  if (!rows.length) return;
  const first = rows[0];
  const tab = FILTER_OK[lineFilter.value](first) ? lineFilter.value : FILTERS.find((f) => FILTER_OK[f](first));
  if (tab) lineFilter.value = tab;
  const s = new Set(folded.value);
  for (const l of rows) s.delete(l.bill_no);
  folded.value = s;
  flash.value = new Set(rows.map(lineKey));
  flashFirst.value = lineKey(first);
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => {
    flash.value = new Set();
    flashFirst.value = "";
  }, 4000);
  // 物料行按可见范围渲染：滚到这一行、等它渲染出来
  const at = shownByNo.value.get(first.bill_no)?.findIndex((l) => lineKey(l) === lineKey(first)) ?? -1;
  const el = at < 0 ? null : await rowsWin.reveal(first.bill_no, at);
  if (focus) el?.querySelector<HTMLInputElement>(".attach-cell input")?.focus();
}
const flashFirst = ref("");

/** 去 SN 分配页（本 PI）；没有待分配的号时按钮置灰。 */
function goAllocate() {
  if (ctx.value) router.push({ path: "/allocate", query: { pi: ctx.value.pi_no } });
}

// ---------------- 单据号段：单据头标签与号段弹窗；空闲号段「用这段」填进底部流水来源

const segDlg = ref<InstanceType<typeof SegmentsDialog> | null>(null);
/** slot 2：第二 SN 的空闲号段「用这段」，第二 SN 改为独立编号、指定这段起止号 */
function useRange(r: { start: number; end: number; slot?: number }) {
  const v: SeqValue = { mode: "RANGE", start: r.start, end: r.end, gaps: [] };
  if (r.slot === 2) seq2.value = v;
  else seq.value = v;
}

// ---------------- 范围：勾选单据（整单，按勾选顺序）或物料行（按点选顺序）；生成、规则配置、撤销共用

const sel = shallowRef(emptySel());
const liveLines = computed(() => new Map<string, LineRef[]>([...billByNo.value].map(([no, b]) => [no, b.lines.filter((l: any) => !l.void)])));
/** 单据的物料行（勾选单据 = 这些行）：失效的行不算，整单勾选、全选都不含它。 */
const linesOf = (no: string): LineRef[] =>
  liveLines.value.get(no) ?? [];
const hasSel = computed(() => !!(sel.value.bills.length || sel.value.lines.length));

function clearSelection() {
  sel.value = emptySel();
  dropAutoAttach();
}
const onBill = (no: string, on: boolean) => (sel.value = toggleBill(sel.value, no, on, linesOf));
const onLine = (l: LineRef, on: boolean) => (sel.value = toggleLine(sel.value, l, on, linesOf));
const lineIdx = (l: LineRef) => lineOrder(sel.value, l);
/** 各单据的勾选框、已选的物料行：选中变化时一次算完，单据头、物料行直接查 */
const marks = computed(() => billMarks(sel.value, [...billByNo.value.keys()], linesOf));
const billCheck = (no: string) => marks.value.get(no) ?? billMark(sel.value, no, linesOf);
const pickedKeys = computed(() => new Set(sel.value.lines.map(lineKey)));
const isPicked = (l: LineRef) => pickedKeys.value.has(lineKey(l)) || billCheck(l.bill_no).order >= 0;
/** 单据可勾选（与单据头勾选框置灰同一条件）：在快照中且有没失效的物料行。 */
const billPickable = (b: any) => !!b.in_snapshot && linesOf(b.bill_no).length > 0;
/** 「全选」作用的单据：当前页签列出的、可勾选的单据（按列出顺序）。 */
const pickableBills = computed<string[]>(() => shownBills.value.filter(billPickable).map((b: any) => b.bill_no as string));
/** 全选框：这些单据都整单勾选为选中，部分勾选（含单据内部分物料行）为半选。 */
const allBillsMark = computed(() => {
  const marks = pickableBills.value.map(billCheck);
  const checked = marks.length > 0 && marks.every((m) => m.checked);
  return { modelValue: checked, indeterminate: !checked && marks.some((m) => m.checked || m.indeterminate) };
});
/** 全选 / 取消全选：逐张走单据头勾选（toggleBill），与一张张勾选单据相同；取消后什么都没选时等同「清空」。 */
function onAllBills(on: boolean) {
  let s = sel.value;
  for (const no of pickableBills.value) {
    // 逐张勾选互不影响：各单据是否已整单勾选按操作前的算
    if (on && billCheck(no).checked) continue;
    s = toggleBill(s, no, on, linesOf);
  }
  if (!on && !s.bills.length && !s.lines.length) return clearSelection();
  sel.value = s;
}
/** 选中的物料行（勾选的单据展开），按排号顺序。 */
const pickedRows = computed(() =>
  selectedLines(sel.value, linesOf)
    .map((r: LineRef) => lineByKey.value.get(lineKey(r)))
    .filter(Boolean) as OrderLine[],
);
/** 点选 / 取消点选物料行（点行或勾选框）：附件项次为空的行自动填上点选顺序（可改），取消点选时撤掉还没保存的自动填值。 */
function pickLine(row: OrderLine, on: boolean) {
  onLine(row, on);
  if (!on) return dropAutoAttach(row);
  const i = lineIdx(row);
  if (i >= 0) autoFillAttach(row, i + 1);
}
function onLineClick(row: OrderLine) {
  if (row.void) return;
  pickLine(row, !isPicked(row));
}
function lineClass({ row }: { row: OrderLine }) {
  const k = lineKey(row);
  return [row.void ? "void" : "", isPicked(row) ? "picked" : "", flash.value.has(k) ? "flash" : "", flashFirst.value === k ? "flash-first" : ""]
    .filter(Boolean)
    .join(" ");
}
/** 生成时的排号顺序（与后台一致）：所选物料行不分单据按附件项次从小到大（按数字比），一个项次排完再排下一个；
 *  项次相同时：点选物料行按点击先后；勾整张单据按单据勾选先后，同一单据内按行号从小到大。勾选框旁的数字按这个顺序标（单据头标单据第一次出现的次序，物料行标排号次序）。 */
const genRows = computed(() => genOrder(pickedRows.value, attachOf, sel.value.lines.length > 0) as OrderLine[]);
const genPos = computed(() => new Map(genRows.value.map((l, i) => [lineKey(l), i])));
const billPos = computed(() => new Map([...new Set(genRows.value.map((x) => x.bill_no))].map((no, i) => [no, i])));
const genIdx = (l: LineRef) => genPos.value.get(lineKey(l)) ?? -1;
const billIdx = (no: string) => billPos.value.get(no) ?? -1;
/** 生成范围：勾选的单据或物料行；必须勾选，都不勾选为 null（不预演、不能生成）。
 *  已分配的单据删号后（或数量增加后）还有额度的照常勾选生成。 */
const genScope = computed(() => (hasSel.value ? scopeBody(sel.value) : null));
/** 流水来源：MAX 从最大号之后（默认）/ RANGE 手动起止号（空号段与未使用的号，不够时从最大号之后接着编）。 */
const seq = ref<SeqValue>({ mode: "MAX", start: null, end: null, gaps: [] });
/** 双 SN 第二 SN 的流水：FOLLOW 跟随第一 SN（默认）/ MAX / RANGE 独立编号 */
const seq2 = ref<SeqValue>({ mode: "FOLLOW", start: null, end: null, gaps: [] });

// ---------------- 物料行：状态、筛选、号段；附件项次、米数、产品单位的填写

function lineState(l: OrderLine): LineState {
  if (l.void) return "VOID";
  if (l.quota > 0) return (l.issues || []).length ? "TODO" : "GEN";
  if (l.generated_qty > l.allocated_qty) return "GENERATED";
  return l.generated_qty > 0 ? "DONE" : "NONE";
}
const lineFilter = ref<Filter>("TODO");

// ---------------- 过滤配置（物料行失效条件，全系统一套）：业务状态、领料状态；弹窗里改，点「确定」保存并刷新详情

/** 当前条件（详情接口带回）：两项都空 = 不过滤 */
const voidRule = computed(() => ctx.value?.void_rule ?? null);
const voidActive = computed(() => !!voidRule.value?.enabled && (voidRule.value.biz_status.length > 0 || voidRule.value.pick_status.length > 0));
/** 本 PI（授权范围内）失效的物料行数，显示在「过滤配置」后面 */
const voidCount = computed(() => allLines.value.filter((l) => l.void).length);
const voidUpdated = computed(() =>
  voidRule.value?.updated_by ? t("generate.void.updated", { by: voidRule.value.updated_by, at: fmtTime(voidRule.value.updated_at) }) : "",
);
const voidDlg = reactive({ open: false, saving: false, biz: [] as string[], pick: [] as string[] });
function openVoidDlg() {
  const r = voidRule.value;
  voidDlg.biz = r?.enabled ? [...r.biz_status] : [];
  voidDlg.pick = r?.enabled ? [...r.pick_status] : [];
  voidDlg.open = true;
}
async function saveVoid() {
  voidDlg.saving = true;
  try {
    // enabled = 有没有条件（两项都空 = 不过滤）；接口字段不变
    await api.saveVoidRule({ enabled: voidDlg.biz.length > 0 || voidDlg.pick.length > 0, biz_status: voidDlg.biz, pick_status: voidDlg.pick });
    voidDlg.open = false;
    await reloadCtx();
    dropVoidPicks();
  } finally {
    voidDlg.saving = false;
  }
}
/** 「业务状态」列：业务状态 / 领料状态（未取到的一项为「—」，两项都没取到为「—」） */
function k3StatusText(l: OrderLine) {
  if (!l.biz_status && !l.pick_status) return "—";
  const b = l.biz_status ? t(`generate.void.bizStatus.${l.biz_status}`) : "—";
  const p = l.pick_status ? t(`generate.void.pickStatus.${l.pick_status}`) : "—";
  return `${b} / ${p}`;
}
/** 失效后从勾选里去掉：失效的物料行，以及没有生效物料行的单据。 */
function dropVoidPicks() {
  const voided = new Set(allLines.value.filter((l) => l.void).map(lineKey));
  const s = sel.value;
  sel.value = { bills: s.bills.filter((no) => linesOf(no).length > 0), lines: s.lines.filter((l) => !voided.has(lineKey(l))) };
}
/** 每条物料行至少落在一个页签：还有额度的按能否生成分到待处理 / 可生成；有号或已没有额度的在已生成（部分生成的行两边都有）。 */
/** 失效、按数量原本还有额度的物料行：置灰列在「可生成」页签它原来的位置（有号的照常也在「已生成」）。 */
const voidWaiting = (l: OrderLine) => !!l.void && (Number(l.qty) || 0) > (Number(l.own_generated_qty) || 0);
const FILTER_OK: Record<Filter, (l: OrderLine) => boolean> = {
  TODO: (l) => lineState(l) === "TODO",
  GEN: (l) => lineState(l) === "GEN" || voidWaiting(l),
  GENERATED: (l) => l.generated_qty > 0 || (l.quota <= 0 && !voidWaiting(l)),
};
/** 各页签的物料行数：只用来决定打开时停在哪个页签、当前页签空了转到哪个（页签名不显示数字）。 */
const filterCount = computed(() =>
  Object.fromEntries(FILTERS.map((f) => [f, allLines.value.filter(FILTER_OK[f]).length])) as Record<Filter, number>,
);
const shownBills = computed(() => {
  const ok = FILTER_OK[lineFilter.value];
  return (ctx.value?.bills ?? [])
    // 单据内物料行按附件项次从小到大列出（已保存的附件项次，与生成排号同一比较；未填的排最后，项次相同按行号）
    .map((b: any) => ({ ...b, shown: lineSort(b.lines.filter(ok)) }))
    // 已不在快照的单据（没有物料行、只有号）列在「已生成」
    .filter((b: any) => b.shown.length || (!b.lines.length && lineFilter.value === "GENERATED"));
});
/** 收起的单据（只影响显示，不影响勾选）；每次打开 PI 时默认全部收起（各页签的单据都收起）。 */
const folded = ref(new Set<string>());
const isFolded = (no: string) => folded.value.has(no);
function toggleFold(no: string) {
  const s = new Set(folded.value);
  if (!s.delete(no)) s.add(no);
  folded.value = s;
}
function foldAll(on: boolean) {
  folded.value = new Set(on ? (ctx.value?.bills ?? []).map((b: any) => b.bill_no as string) : []);
}

// ---------------- 物料行按可见范围渲染：收起的单据不渲染表格，展开的只渲染滚动到的附近几十行（见 useRowWindow）

const linesBox = ref<HTMLElement | null>(null);
const shownByNo = computed(() => new Map<string, OrderLine[]>(shownBills.value.map((b: any) => [b.bill_no, b.shown])));
const rowsWin = useRowWindow(linesBox, (no) => shownByNo.value.get(no)?.length ?? 0);
/** 单据当前渲染的行；行没变时返回同一个数组，免得别处变化（如勾选）时表格整份重算 */
const winCache = new Map<string, { all: OrderLine[]; from: number; to: number; rows: OrderLine[] }>();
function winRows(b: any): OrderLine[] | null {
  const r = rowsWin.ranges.value.get(b.bill_no);
  if (!r) return null;
  const c = winCache.get(b.bill_no);
  if (c && c.all === b.shown && c.from === r[0] && c.to === r[1]) return c.rows;
  const rows = b.shown.slice(r[0], r[1]) as OrderLine[];
  winCache.set(b.bill_no, { all: b.shown, from: r[0], to: r[1], rows });
  return rows;
}
// 切页签、展开 / 收起、刷新详情后按新的位置重算
watch([shownBills, folded], () => rowsWin.sync(), { flush: "post" });

/** 小号输入框除文字外的宽度：左右内边距 7px×2 + 边框 1px×2 + 余量。 */
const INPUT_PAD = 24;
/** 勾选框宽度、生成顺序角标与勾选框的间距、角标左右内边距与最小宽度（.sel / .order） */
const CHECKBOX_W = 14;
/** 小号链接按钮除文字外的宽度：左右内边距 2px×2 + 透明边框 1px×2 */
const linkWidth = (text: string) => textWidth(text) + 6;
/** 输入框里显示的内容：有值显示值，没有值显示占位文字 */
const inputText = (v: string | null | undefined, placeholder: string) => textWidth(v || placeholder) + INPUT_PAD;

/** 物料行各列最小宽度：按本 PI 全部物料行（不分页签，切页签时不跳动，各单据的表同宽、列对齐）的内容与表头量出，
 *  内容单行完整显示、不截断不折行；总宽超出详情宽度时单据物料行表格左右滑动，富余时各列按比例放宽。 */
const lineW = computed(() => {
  const ls = allLines.value;
  const nums = (f: (l: OrderLine) => unknown) => ls.map((l) => textWidth(num(f(l) as number)));
  // 生成顺序角标最多到物料行数
  const badge = Math.max(18, textWidth(String(ls.length)) + 8);
  return {
    sel: colWidth("", [CHECKBOX_W + 4 + badge]),
    attach: colWidth(t("common.attachNo"), ls.map((l) =>
      inputText(draftOf(l, "attach"), l.attach_k3 ? t("generate.attachK3Placeholder", { v: l.attach_k3 }) : t("generate.attachRequired")))),
    material: colWidth(t("common.material"), ls.map((l) => textWidth(l.material_code || t("generate.noMaterial")))),
    seq: colWidth(t("common.lineNo"), ls.map((l) => textWidth(String(l.seq)))),
    pn: colWidth(t("orders.customerPn"), ls.map((l) => textWidth(l.customer_pn || "—"))),
    length: colWidth(t("common.length"), ls.map((l) => inputText(draftOf(l, "length"), lengthPlaceholder(l)))),
    unit: colWidth(t("common.unit"), ls.map((l) => inputText(draftOf(l, "unit"), unitPlaceholder(l)))),
    qty: colWidth(t("common.qty"), nums((l) => l.qty)),
    generated: colWidth(t("generate.generated"), nums((l) => l.generated_qty)),
    allocated: colWidth(t("generate.allocated"), nums((l) => l.allocated_qty)),
    quota: colWidth(t("generate.quota"), nums((l) => l.quota)),
    // 每行只显示一个状态标签
    status: colWidth(t("common.status"), ls.map((l) => {
      const i = stateIssue(l);
      return tagWidth(i ? issueText(i) : t(`generate.lineState.${lineState(l)}`));
    })),
    // 开关 + 「生成 / 不生成」
    sn2Set: colWidth(t("generate.sn2Off.column"), [28 + 6 + Math.max(textWidth(t("generate.sn2Off.on")), textWidth(t("generate.sn2Off.off")))]),
    k3Status: colWidth(t("generate.void.column"), ls.map((l) => textWidth(k3StatusText(l)))),
    sn: Math.max(
      colWidth(t("generate.startSn"), ls.map((l) => textWidth(l.start_sn || "—", { mono: true }))),
      colWidth(t("generate.endSn"), ls.map((l) => textWidth(l.end_sn || "—", { mono: true }))),
    ),
    sn2: Math.max(
      colWidth(t("generate.startSn2"), ls.map((l) => textWidth(l.start_sn2 || "—", { mono: true }))),
      colWidth(t("generate.endSn2"), ls.map((l) => textWidth(l.end_sn2 || "—", { mono: true }))),
    ),
    // 行内只有删号（选规则按整张 PI，在底部操作栏）
    actions: colWidth(t("common.actions"), [linkWidth(t("generate.delete"))]),
  };
});

const {
  draftOf, setDraft, saveAttach, saveLength, saveUnit,
  lengthMissing, lengthPlaceholder, unitMissing, unitPlaceholder,
  autoFillAttach, dropAutoAttach, flushAutoAttach,
} = useLineDrafts(reloadCtx);
// ---------------- 生成：勾选变化后自动预演（所选物料行整行生成）→ 确认 → 当场完成或后台进度 / 取消

const gen = reactive({ loading: false, preview: null as any });
const genDlg = ref(false);
/** 可生成：预演可生成、不在生成中、未超过单次最大上限（超过默认上限时在确认框里解除限制）。 */
const canGen = computed(() => !!gen.preview?.generatable && !running.value && genLimit(gen.preview.qty, limits.value, true) === null);
/** 超过单次默认上限时，确认框里须勾选解除限制；未超过为 0。 */
const unlockLimit = computed(() =>
  gen.preview?.generatable && genLimit(gen.preview.qty, limits.value, false) === "UNLOCK" ? Number(limits.value.default) : 0,
);
let previewTimer: ReturnType<typeof setTimeout> | undefined;

function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreview, 400);
}

async function runPreview() {
  if (!ctx.value || running.value) return;
  const scope = genScope.value;
  const src = seqSource(seq.value.mode, seq.value.start, seq.value.end, seq.value.gaps);
  // 双 SN：第二 SN 的流水（单 SN 时不带，请求体与原来相同）
  const src2 = dualOn.value && !sn1Only.value ? seq2Source(seq2.value.mode, seq2.value.start, seq2.value.end, seq2.value.gaps) : { body: {}, error: null };
  // 手动起止号还没填好、所选单据的前缀不同、SN2 生成与不生成的行混选（底部栏提示）：不预演
  if (!scope || !src.body || !src2.body || multiPrefix.value || sn2Mix.value) return resetGen();
  gen.loading = true;
  try {
    gen.preview = await api.genPreview({ pi_no: ctx.value.pi_no, ...scope, ...src.body, ...src2.body }, true);
  } catch (e) {
    // 预演失败（超过单次最大上限、规则流水用尽等）：底部栏不放说明文字，弹出提示
    gen.preview = null;
    ElMessage.error(e instanceof ApiError ? e.message : String(e));
  } finally {
    gen.loading = false;
  }
}

function resetGen() {
  Object.assign(gen, { preview: null });
}

/** 生成完成：清空勾选、刷新详情；号到「SN 分配」页分配。 */
async function afterGenerated(job: any) {
  ElMessage.success(t("generate.genDone", { n: num(job.qty) }));
  // 确认时同前缀别的 PI 先生成了：号段自动顺延到新的最大号之后，提示实际号段
  if (job.shifted) ElMessage.warning({ message: t("generate.genShifted", { start: job.start_sn, end: job.end_sn }), duration: 8000 });
  // 跳过了重号：提示跳过的枚数（明细见生成记录与审计）
  if (job.dup?.qty) ElMessage.warning({ message: t("dupSn.skipped", { n: num(job.dup.qty) }), duration: 8000 });
  clearSelection();
  resetGen();
  await reloadCtx();
}

/** skipDups：确认框里点「跳过这些号继续生成」（预演有重号时，2026-12-15） */
async function runGen(skipDups = false) {
  const p = gen.preview;
  busy.value = "run";
  try {
    const job = await api.genRun(p.token, skipDups);
    genDlg.value = false;
    if (job.status === "RUNNING") startPoll(job);
    else await afterGenerated(job);
  } catch {
    // 预演失效等：重新预演
    genDlg.value = false;
    schedulePreview();
  } finally {
    busy.value = "";
  }
}

const running = ref<any>(null);
let pollTimer: ReturnType<typeof setInterval> | undefined;

function startPoll(job: any) {
  running.value = job;
  stopPoll(false);
  pollTimer = setInterval(async () => {
    try {
      const r = await api.genProgress(job.gen_batch);
      running.value = r;
      if (r.status !== "RUNNING") finishPoll(r);
    } catch {
      /* 下一次再试 */
    }
  }, 1500);
}

function stopPoll(clear = true) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = undefined;
  if (clear) running.value = null;
}

async function finishPoll(r: any) {
  stopPoll();
  if (r.status === "SUCCESS") return afterGenerated(r);
  if (r.status === "CANCELED") ElMessage.info(t("generate.genCanceled"));
  else ElMessage.error(r.error_msg || t("generate.job.FAILED"));
  resetGen();
  await reloadCtx();
}

async function cancelGen() {
  await ElMessageBox.confirm(t("generate.cancelConfirm"), t("generate.cancelGen"), { type: "warning" });
  busy.value = "cancel";
  try {
    const r = await api.cancelGen(running.value.gen_batch);
    running.value = { ...running.value, ...r, cancel_at: r.cancel_at || new Date().toISOString() };
  } finally {
    busy.value = "";
  }
}

// ---------------- 删号：所选物料行的号（状态不限），或按 SN 起止号；删前缀最后一段时最大号退回，删中间或前面的号留下空号段

/** 物料行挂着号（生成的与导入的都算：导入的号与生成的号一样能删，状态不限）。 */
const hasSns = (l: OrderLine) => l.generated_qty > 0;
/** 底部「删号」的对象：所选物料行中挂着号的。 */
const deleteRows = computed(() => pickedRows.value.filter(hasSns));

const deleteDlg = ref<InstanceType<typeof DeleteDialog> | null>(null);

function openDelete(rows: LineRef[]) {
  if (rows.length) deleteDlg.value?.open({ lines: rows });
}

async function afterDelete() {
  clearSelection();
  await reloadCtx();
}

// ---------------- 恢复默认值（底部第一个按钮，原「已选信息 · 清空」的位置）：所选还没有号的物料行，手填的附件项次、米数、产品单位删掉，
// 改回金蝶值（金蝶为空的回到待填写）；规则登记在 PI 上，不在这里改（要换用「选规则」）。点了直接执行，不弹确认、不提示成功
// （出错照常报错），完成后保留勾选

/** 物料行手填过附件项次 / 米数 / 产品单位（与金蝶值不同的页面填写）。 */
const hasManual = (l: OrderLine) => l.attach_manual != null || l.length_manual != null || l.unit_manual != null;
/** 恢复默认值的对象：所选、未失效、还没有号、手填过的物料行（不分页签）。 */
const defaultRows = computed(() => pickedRows.value.filter((l) => !l.void && !l.edit_lock && hasManual(l)));

async function restoreDefault(rows: OrderLine[]) {
  if (!ctx.value || !rows.length) return;
  busy.value = "default";
  try {
    await api.revokeConfig(ctx.value.pi_no, rows.map((l) => ({ bill_no: l.bill_no, seq: l.seq })));
    await reloadCtx();
  } finally {
    busy.value = "";
  }
}

// ================================================================ 联动

watch([sel, seq, seq2], () => {
  resetGen();
  schedulePreview();
});

watch(() => [route.query.pi, route.query.bill_no], ([pi, bill]) => {
  if (pi && pi !== detailPi.value) openDetail({ pi: String(pi) });
  else if (bill && !pi) openDetail({ bill_no: String(bill) });
});

onMounted(() => {
  loadList();
  const { pi, bill_no } = route.query;
  if (pi) openDetail({ pi: String(pi) });
  else if (bill_no) openDetail({ bill_no: String(bill_no) });
});

/** 切回、页头刷新、再点菜单：静默刷新 PI 列表与打开的 PI 详情（勾选、点选顺序、手填还没保存的值都保留）；
 *  生成、删号等操作进行中或生成任务在跑时只刷新列表（进度另有轮询）。 */
usePageRefresh(() => (detailPi.value && !busy.value && !running.value ? reloadCtx() : loadList(true)));

onUnmounted(() => {
  stopPoll();
  clearTimeout(listTimer);
  clearTimeout(previewTimer);
  clearTimeout(flashTimer);
});
</script>

<style scoped>
.snap { display: inline-flex; gap: 8px; align-items: center; }
.kw { width: 260px; }
.summary { margin-left: auto; display: inline-flex; gap: 10px; align-items: center; }
.ml { margin-left: 6px; }
.small { font-size: 12px; }
.zero { color: var(--el-text-color-placeholder); }
.warn { color: var(--el-color-warning-dark-2); }
.err { color: var(--el-color-danger); }
.push { margin-left: auto; }
/* PI 列表：列宽按内容算好（listW），单元格单行完整显示；生产组织列在组织之间换行，组织名称本身不断开 */
.pi-list :deep(.cell) { white-space: nowrap; text-overflow: clip; }
.pi-list :deep(.orgs-cell .cell) { white-space: normal; }
.pi-list .org { white-space: nowrap; }
.pi-list :deep(.el-table__row) { cursor: pointer; }
.dh { display: flex; flex-direction: column; gap: 6px; }
.dh-title { display: flex; gap: 12px; align-items: center; font-size: 16px; color: var(--app-text); }
.pi-rule { font-family: var(--sn-mono, monospace); }
.dual-sw { display: inline-flex; align-items: center; margin-left: 4px; }
.kv { display: flex; flex-wrap: wrap; gap: 4px 18px; font-size: 12px; color: var(--app-muted); }
.kv b { color: var(--app-text); font-weight: 600; }
.drawer { display: flex; flex-direction: column; gap: 10px; }
.dtabs :deep(.el-tabs__header) { margin-bottom: 8px; }
.tabs-row { position: relative; }
/* 高度与页签头（40px）一致，按钮与页签文字垂直居中；左侧留白避免与页签重叠 */
.dtabs :deep(.el-tabs__nav-wrap) { padding-right: 420px; }
.fold-ops { position: absolute; top: 0; right: 0; height: 40px; display: inline-flex; align-items: center; gap: 4px; }
.all-bills { margin-right: 8px; height: auto; }
.fold-ops :deep(.el-button + .el-button) { margin-left: 0; }
/* 过滤配置按钮：在全选、全部展开 / 收起之后 */
.fold-ops .void-btn { margin-left: 12px; }
.void-btn .el-icon { margin-right: 4px; }
.void-n { margin-left: 6px; padding: 0 6px; border-radius: 9px; font-size: 11px; color: var(--el-color-warning); background: var(--el-color-warning-light-9); }
.void-form :deep(.el-select) { width: 100%; }
.void-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
/* 失效的物料行整行置灰（状态列为「失效」，不能勾选） */
.lines :deep(tr.void td.el-table__cell) { background: var(--el-fill-color-light); color: var(--el-text-color-placeholder); }
.toolbar { margin-bottom: 8px; }
.ops { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ops { justify-content: flex-end; gap: 2px 6px; }
.ops :deep(.el-button + .el-button) { margin-left: 0; }
.cell-input { display: block; }
.cell-input .missing :deep(.el-input__wrapper) { box-shadow: 0 0 0 1px var(--el-color-danger) inset; }
.bill { border: 1px solid var(--el-border-color-lighter); border-radius: 8px; margin-bottom: 10px; overflow: hidden; }
.bill-h { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; background: var(--el-fill-color-light); cursor: pointer; user-select: none; }
.bill-h:hover { background: var(--el-fill-color); }
.fold { color: var(--app-muted); transition: transform 0.15s; }
.fold.open { transform: rotate(90deg); }
.bill-org { font-size: 12px; font-weight: 700; color: var(--app-text); white-space: nowrap; }
.order { display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px; padding: 0 4px; border-radius: 9px; font-size: 11px; color: #fff; background: var(--el-color-primary); }
.sel { display: inline-flex; align-items: center; gap: 4px; }
.lines :deep(tr.picked > td) { background: var(--el-color-primary-light-9); }
.lines :deep(tr.flash > td) { background: var(--el-color-warning-light-8) !important; transition: background 0.3s; }
.lines :deep(.el-table__row) { cursor: pointer; }
/* 物料行表格：表头与各列单行完整显示、不折行不截断（列宽已按内容量出，放不下时表格左右滑动） */
.lines :deep(.cell) { white-space: nowrap; text-overflow: clip; }
.lines .ops { flex-wrap: nowrap; }
/* 没渲染的行的高度占位（useRowWindow） */
.lines :deep(.el-table__body-wrapper .el-scrollbar__view) { padding-top: var(--rows-above, 0); padding-bottom: var(--rows-below, 0); }
.no-lines { padding: 8px 12px; margin: 0; }
.chip { display: inline-flex; align-items: center; height: 22px; padding: 0 9px; border-radius: 11px; font-size: 12px; border: 1px solid; white-space: nowrap; cursor: pointer; }
.chip:hover { text-decoration: underline; }
.chip.use { color: var(--el-color-primary); background: var(--el-color-primary-light-9); border-color: var(--el-color-primary-light-8); }
.chip.free { color: var(--el-color-warning-dark-2); background: var(--el-color-warning-light-9); border-color: var(--el-color-warning-light-5); }
.bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; text-align: left; }
.bar :deep(.el-button + .el-button) { margin-left: 0; }
.scope { font-size: 12px; line-height: 1.35; text-align: right; white-space: nowrap; color: var(--app-muted); }
.scope b { color: var(--app-text); }
.vsep { width: 1px; height: 22px; background: var(--el-border-color); }
.sn2-sw > span { display: inline-flex; align-items: center; gap: 6px; }
.sn2-txt { font-size: 12px; color: var(--app-text); }
.sn2-txt.off { color: var(--el-text-color-secondary); }
.sn2-txt.dis { color: var(--el-text-color-placeholder); }
.mix-links { display: inline-flex; gap: 10px; margin-left: 10px; }
.mix-link { font-size: 12px; height: auto; padding: 0; }
</style>

<style>
.gen-drawer .el-drawer__header { margin-bottom: 8px; align-items: flex-start; }
.gen-drawer .el-drawer__footer { border-top: 1px solid var(--el-border-color); background: var(--el-fill-color-lighter); padding: 10px 20px; }
/* 底部「更多」菜单：菜单项后写出作用的行数 / 枚数；删号为红色 */
</style>
