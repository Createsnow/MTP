<template>
  <div class="page page--fill plt-page plt-print-area">
    <PageHead :title="t('pallet.title')" :desc="t('pallet.desc')">
      <el-button class="no-print" @click="openGroupDlg()"><el-icon><Plus /></el-icon><span>{{ t("pallet.newGroup") }}</span></el-button>
    </PageHead>

    <!-- 打印时的抬头（屏幕上不显示） -->
    <div class="print-head">
      <template v-if="cur">
        <h1>{{ t("pallet.printTitle", { no: cur.group.group_no }) }}</h1>
        <div>{{ t("pallet.printSub", { customer: cur.group.customer_code || "—", n: cur.summary.pallets, boxes: cur.summary.boxes, qty: cur.summary.qty, kg: kgText(cur.summary.kg), time: printStamp }) }}</div>
      </template>
      <template v-else>
        <h1>{{ t("pallet.printOverview") }}</h1>
        <div>{{ t("pallet.printOverviewSub", { n: ov.items.length, time: printStamp }) }}</div>
      </template>
    </div>

    <!-- 第一行：切换装托单 + 概况 + 操作 -->
    <div class="surface bar no-print">
      <el-select v-model="picker" class="grp-pick" filterable :placeholder="t('pallet.switchGroup')" @change="openGroup">
        <el-option :value="ALL" :label="t('pallet.overview')">
          <span class="opt"><b>{{ t("pallet.overview") }}</b><span class="muted">{{ t("pallet.groupCount", { n: ov.items.length }) }}</span></span>
        </el-option>
        <el-option v-for="g in ov.items" :key="g.id" :value="g.id" :label="g.group_no">
          <span class="opt">
            <span class="mono">{{ g.group_no }}</span>
            <span class="muted">{{ t("pallet.groupMeta", { n: g.pallets, boxes: g.boxes }) }}<template v-if="g.status === 'closed'"> · {{ statusText(g.status) }}</template></span>
          </span>
        </el-option>
      </el-select>

      <template v-if="cur">
        <el-tag :type="isOpen ? 'success' : 'info'">{{ statusText(cur.group.status) }}</el-tag>
        <div class="facts">
          <span><b class="num">{{ cur.summary.pallets }}</b> {{ t("pallet.unitPallet") }}</span>
          <span><b class="num">{{ cur.summary.boxes }}</b> {{ t("pallet.unitBox") }}</span>
          <span><b class="num">{{ cur.summary.qty }}</b> PCS</span>
          <el-tooltip :content="cur.summary.kg_complete ? t('pallet.kgTip') : t('pallet.kgPartial')" placement="bottom">
            <span><b class="num" :class="{ warn: !cur.summary.kg_complete }">{{ kgText(cur.summary.kg) }}</b> kg</span>
          </el-tooltip>
          <el-tooltip :content="cur.summary.volume_complete ? t('pallet.volTip') : t('pallet.volPartial')" placement="bottom">
            <span><b class="num" :class="{ warn: !cur.summary.volume_complete }">{{ cur.summary.volume_m3 }}</b> m³</span>
          </el-tooltip>
          <span>{{ t("pallet.nextNo") }} <b class="num hi">{{ labelOf(cur.group.next_no) }}</b></span>
          <span class="muted small">{{ ruleText(cur.group) }}</span>
        </div>
        <span class="grow" />
        <el-button :loading="exporting" @click="exportXlsx(cur.group.id)"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
        <el-button @click="doPrint"><el-icon><Printer /></el-icon><span>{{ t("pallet.print") }}</span></el-button>
        <el-dropdown trigger="click" @command="onMore">
          <el-button><span>{{ t("pallet.more") }}</span><el-icon class="el-icon--right"><ArrowDown /></el-icon></el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="settings" :disabled="!isOpen">{{ t("pallet.settings") }}</el-dropdown-item>
              <el-dropdown-item command="renumber" :disabled="!isOpen || !cur.summary.gap_count">{{ t("pallet.renumber") }}</el-dropdown-item>
              <el-dropdown-item command="status" divided>{{ isOpen ? t("pallet.close") : t("pallet.reopen") }}</el-dropdown-item>
              <el-dropdown-item command="delete" class="danger-item">{{ t("pallet.deleteGroup") }}</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </template>
      <template v-else>
        <div class="facts">
          <span><b class="num">{{ ov.stats.groups }}</b> {{ t("pallet.unitGroup") }}<span class="muted">{{ t("pallet.openOf", { n: ov.stats.open }) }}</span></span>
          <span><b class="num">{{ ov.stats.pallets }}</b> {{ t("pallet.unitPallet") }}</span>
          <span><b class="num">{{ ov.stats.boxes }}</b> {{ t("pallet.unitBox") }}</span>
        </div>
        <span class="grow" />
        <el-button :loading="exporting" :disabled="!ov.items.length" @click="exportXlsx()"><el-icon><Download /></el-icon><span>{{ t("pallet.exportAll") }}</span></el-button>
        <el-button @click="doPrint"><el-icon><Printer /></el-icon><span>{{ t("pallet.print") }}</span></el-button>
      </template>
    </div>

    <!-- 第二行：按每托箱数自动拆托（预览后生成）；手工加托、从 Excel 粘贴 -->
    <div v-if="cur && isOpen" class="surface entry no-print">
      <div class="entry-row">
        <label class="fld"><span>{{ t("pallet.orderNo") }}</span><el-input v-model="sp.order_no" class="w-order" clearable /></label>
        <label class="fld"><span>PI</span><el-input v-model="sp.pi_no" class="w-pi" clearable /></label>
        <label class="fld"><span>{{ t("pallet.item") }}</span><el-input v-model="sp.item_text" class="w-item" /></label>
        <label class="fld">
          <span>{{ t("pallet.boxRange") }}</span>
          <el-input v-model="sp.box_from" class="w-box" :placeholder="t('pallet.boxFromPh')" />
          <span class="muted">–</span>
          <el-input v-model="sp.box_to" class="w-box" :placeholder="t('pallet.boxToPh')" />
        </label>
        <label class="fld"><span>{{ t("pallet.orBoxes") }}</span><el-input v-model="sp.boxes" class="w-num" inputmode="numeric" /></label>
        <label class="fld req"><span>{{ t("pallet.perPallet") }}</span><el-input ref="perEl" v-model="sp.per_pallet" class="w-num" inputmode="numeric" @keyup.enter="runSplit" /></label>
        <label class="fld"><span>{{ t("pallet.qtyPerBox") }}</span><el-input v-model="sp.qty_per_box" class="w-num" inputmode="numeric" /></label>
        <el-tooltip :content="t('pallet.qtyTotalTip')" placement="top">
          <label class="fld"><span>{{ t("pallet.qtyTotal") }}</span><el-input v-model="sp.qty_total" class="w-num" inputmode="numeric" /></label>
        </el-tooltip>
        <label class="fld"><span>{{ t("pallet.boxKg") }}</span><el-input v-model="sp.box_kg" class="w-num" inputmode="decimal" /></label>
      </div>
      <div class="entry-row">
        <label class="fld"><span>{{ t("pallet.size") }}</span><el-input v-model="sp.size_text" class="w-size" placeholder="97*97*135" /></label>
        <el-tooltip :content="t('pallet.lastSizeTip')" placement="top">
          <label class="fld"><span>{{ t("pallet.lastSize") }}</span><el-input v-model="sp.last_size_text" class="w-size" placeholder="97*97*60" /></label>
        </el-tooltip>
        <label class="fld">
          <span>{{ t("pallet.material") }}</span>
          <el-select v-model="sp.material" class="w-mat" filterable allow-create default-first-option clearable>
            <el-option v-for="x in ov.materials" :key="x" :value="x" :label="x" />
          </el-select>
        </label>
        <label class="fld"><span>{{ t("pallet.tare") }}</span><el-input v-model="sp.tare_kg" class="w-num" inputmode="decimal" /></label>
        <label class="fld"><span>{{ t("pallet.line") }}</span><el-input v-model="sp.line_text" class="w-line" /></label>
        <label class="fld"><span>{{ t("pallet.date") }}</span><el-date-picker v-model="sp.fill_date" type="date" value-format="YYYY-MM-DD" style="width: 140px" /></label>
        <label class="fld">
          <span>{{ t("pallet.position") }}</span>
          <el-select v-model="sp.after" class="w-pos" clearable :placeholder="t('pallet.posEnd')">
            <el-option v-for="o in positionOptions" :key="o.value" :value="o.value" :label="o.label" />
          </el-select>
        </label>
      </div>
      <div class="entry-row">
        <div class="preview" :class="{ empty: !splitPv && !splitErr, err: !!splitErr }">
          <template v-if="splitPv">
            <span class="muted">{{ t("pallet.thisSplit") }}</span>
            <b class="mono">{{ labelOf(splitPv.first ?? 0, splitPv.pallets[0]?.label) }}{{ splitPv.pallets.length > 1 ? ` – ${splitPv.pallets[splitPv.pallets.length - 1].label}` : "" }}</b>
            <span class="muted">{{ splitText }}</span>
          </template>
          <span v-else>{{ splitErr || t("pallet.splitEmpty") }}</span>
        </div>
        <el-button type="primary" class="gen-btn" :disabled="!splitPv" :loading="busy === 'split'" @click="runSplit">{{ t("pallet.split") }}</el-button>
        <el-button @click="openEdit(null)"><el-icon><Plus /></el-icon><span>{{ t("pallet.addOne") }}</span></el-button>
        <el-button @click="openPaste"><el-icon><DocumentCopy /></el-icon><span>{{ t("pallet.paste") }}</span></el-button>
      </div>
    </div>
    <div v-else-if="cur" class="surface closed-bar no-print">
      <span>{{ t("pallet.closedBar") }}</span>
      <el-button size="small" :loading="busy === 'status'" @click="toggleStatus">{{ t("pallet.reopen") }}</el-button>
    </div>

    <!-- 主体：一张装托单的托（一段箱号一行，托的信息合并显示）/ 全部装托单 -->
    <div v-loading="loading" class="surface fill">
      <template v-if="cur">
        <div class="toolbar no-print">
          <h3 class="sec">{{ t("pallet.list") }}</h3>
          <el-input v-model="filterKw" class="w-kw" size="small" :placeholder="t('pallet.filterPh')" clearable prefix-icon="Search" />
          <template v-if="sel.length">
            <span class="small">{{ t("pallet.selected", { n: sel.length }) }}</span>
            <el-button size="small" :disabled="!isOpen" @click="openBatch"><el-icon><Edit /></el-icon><span>{{ t("pallet.batchEdit") }}</span></el-button>
            <el-button size="small" type="danger" plain :disabled="!isOpen" @click="deleteSel"><el-icon><Delete /></el-icon><span>{{ t("pallet.batchDelete") }}</span></el-button>
            <el-button size="small" link @click="sel = []">{{ t("pallet.clearSel") }}</el-button>
          </template>
          <span class="grow" />
          <el-popover placement="bottom-end" :width="560" trigger="click">
            <template #reference><el-button size="small"><el-icon><DataAnalysis /></el-icon><span>{{ t("pallet.byPi") }}</span></el-button></template>
            <el-table :data="cur.summary.by_pi" size="small" max-height="360">
              <el-table-column :label="t('pallet.orderNo')" prop="order_no" min-width="130" />
              <el-table-column label="PI" prop="pi_no" min-width="140" />
              <el-table-column :label="t('pallet.pallets')" prop="pallets" align="right" width="70" />
              <el-table-column :label="t('pallet.boxes')" prop="boxes" align="right" width="70" />
              <el-table-column :label="t('pallet.qty')" prop="qty" align="right" width="90" />
            </el-table>
          </el-popover>
        </div>
        <el-alert v-if="cur.summary.overlaps.length" class="no-print warn-bar" type="warning" :closable="false" show-icon
          :title="t('pallet.overlapWarn', { list: overlapText })" />
        <el-alert v-if="cur.summary.gap_count" class="no-print warn-bar" type="info" :closable="false" show-icon
          :title="t('pallet.gapWarn', { n: cur.summary.gap_count, list: cur.summary.gaps.slice(0, 10).join('、') })" />
        <div class="fill-body no-print">
          <el-table :data="flatRows" size="small" height="100%" border :span-method="spanOf" :row-class-name="rowClass" :empty-text="filterKw ? t('pallet.noMatchPallet') : t('pallet.emptyPallets')">
            <el-table-column width="42" align="center" class-name="nowrap">
              <template #header>
                <el-checkbox :model-value="allSel" :indeterminate="sel.length > 0 && !allSel" :disabled="!shownPallets.length" @change="toggleAll" />
              </template>
              <template #default="{ row }"><el-checkbox :model-value="sel.includes(row.p.id)" @change="toggleSel(row.p.id)" /></template>
            </el-table-column>
            <el-table-column :label="t('pallet.palletNo')" width="84" align="center">
              <template #default="{ row }"><b class="mono pno">{{ row.p.label }}</b></template>
            </el-table-column>
            <el-table-column :label="t('pallet.orderNo')" min-width="130" show-overflow-tooltip><template #default="{ row }">{{ row.l?.order_no }}</template></el-table-column>
            <el-table-column label="PI" min-width="140" show-overflow-tooltip><template #default="{ row }">{{ row.l?.pi_no }}</template></el-table-column>
            <el-table-column :label="t('pallet.boxNo')" min-width="104"><template #default="{ row }"><span class="mono">{{ row.l?.range }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.item')" width="60" align="center"><template #default="{ row }">{{ row.l?.item_text }}</template></el-table-column>
            <el-table-column :label="t('pallet.boxes')" width="72" align="right"><template #default="{ row }"><span class="num">{{ row.l?.box_count }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.qty')" width="80" align="right"><template #default="{ row }"><span class="num">{{ row.l?.qty ?? "" }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.boxKg')" width="80" align="right"><template #default="{ row }"><span class="num">{{ kgText(row.l?.box_kg) }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.totalKg')" width="100" align="right">
              <template #default="{ row }">
                <el-tooltip :content="kgTip(row.p)" placement="top">
                  <span class="num" :class="{ warn: row.p.final_kg === null, diff: row.p.diff_kg }">
                    {{ row.p.final_kg === null ? t("pallet.kgMissing") : kgText(row.p.final_kg) }}<sup v-if="row.p.gross_kg !== null">{{ t("pallet.weighedMark") }}</sup>
                  </span>
                </el-tooltip>
              </template>
            </el-table-column>
            <el-table-column :label="t('pallet.size')" width="112"><template #default="{ row }"><span class="mono">{{ row.p.size_text }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.material')" min-width="110" show-overflow-tooltip><template #default="{ row }">{{ row.p.material }}</template></el-table-column>
            <el-table-column :label="t('pallet.tare')" width="66" align="right"><template #default="{ row }"><span class="num">{{ kgText(row.p.tare_kg) }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.line')" min-width="100" show-overflow-tooltip><template #default="{ row }">{{ row.p.line_text }}</template></el-table-column>
            <el-table-column :label="t('pallet.date')" width="96"><template #default="{ row }"><span class="num">{{ dot(row.p.fill_date) }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.recorder')" min-width="96" show-overflow-tooltip><template #default="{ row }">{{ who(row.p.created_name, row.p.created_by) }}</template></el-table-column>
            <el-table-column :label="t('common.actions')" width="190" class-name="nowrap" fixed="right">
              <template #default="{ row }">
                <template v-if="isOpen">
                  <el-button link type="primary" size="small" @click="openEdit(row.p)">{{ t("common.edit") }}</el-button>
                  <el-button link type="primary" size="small" @click="openCopy(row.p)">{{ t("pallet.copy") }}</el-button>
                  <el-button link type="primary" size="small" :disabled="cur.pallets.length < 2" @click="openMove(row.p)">{{ t("pallet.move") }}</el-button>
                  <el-button link type="danger" size="small" @click="deleteOne(row.p)">{{ t("common.delete") }}</el-button>
                </template>
                <span v-else class="muted small">{{ t("pallet.readOnly") }}</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>

      <template v-else>
        <div class="toolbar no-print">
          <h3 class="sec">{{ t("pallet.groupList") }}</h3>
          <el-input v-model="kw" class="w-kw" size="small" :placeholder="t('pallet.searchGroup')" clearable prefix-icon="Search" @input="searchLater" />
          <el-select v-model="statusSel" class="w-status" size="small" @change="loadOverview">
            <el-option value="" :label="t('pallet.allStatus')" />
            <el-option value="open" :label="t('pallet.statusOpen')" />
            <el-option value="closed" :label="t('pallet.statusClosed')" />
          </el-select>
          <span v-if="ov.truncated" class="muted small">{{ t("pallet.truncated", { n: ov.items.length }) }}</span>
          <span class="grow" />
          <span class="muted small">{{ t("pallet.clickRow") }}</span>
        </div>
        <div class="fill-body no-print">
          <el-table :data="ov.items" size="small" height="100%" row-class-name="click-row" :empty-text="kw || statusSel ? t('pallet.noMatch') : t('pallet.noGroup')"
            @row-click="(r: PltGroup) => openGroup(r.id)">
            <el-table-column :label="t('pallet.groupNo')" min-width="160"><template #default="{ row }"><b class="mono">{{ row.group_no }}</b></template></el-table-column>
            <el-table-column :label="t('pallet.customer')" width="90"><template #default="{ row }"><span class="mono">{{ row.customer_code || "—" }}</span></template></el-table-column>
            <el-table-column :label="t('common.status')" width="90">
              <template #default="{ row }"><el-tag :type="row.status === 'open' ? 'success' : 'info'" size="small">{{ statusText(row.status) }}</el-tag></template>
            </el-table-column>
            <el-table-column :label="t('pallet.labelMode')" width="150"><template #default="{ row }"><span class="small">{{ ruleText(row) }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.pallets')" align="right" width="70"><template #default="{ row }"><span class="num">{{ row.pallets }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.boxes')" align="right" width="80"><template #default="{ row }"><span class="num">{{ row.boxes }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.qty')" align="right" width="96"><template #default="{ row }"><span class="num">{{ row.qty }}</span></template></el-table-column>
            <el-table-column :label="t('pallet.totalKg')" align="right" width="110">
              <template #default="{ row }"><span class="num" :class="{ warn: row.pallets && !row.kg_complete }">{{ row.pallets ? kgText(row.kg) : "—" }}</span></template>
            </el-table-column>
            <el-table-column :label="t('pallet.remark')" min-width="140" show-overflow-tooltip><template #default="{ row }">{{ row.remark }}</template></el-table-column>
            <el-table-column :label="t('pallet.lastChange')" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">
                <span v-if="row.updated_at">{{ who(row.updated_name, row.updated_by) }} · <span class="num">{{ fmt(row.updated_at) }}</span></span>
                <span v-else class="muted">{{ who(row.created_name, row.created_by) }} · <span class="num">{{ fmt(row.created_at) }}</span></span>
              </template>
            </el-table-column>
            <el-table-column width="50" align="right"><template #default><el-icon class="go"><ArrowRight /></el-icon></template></el-table-column>
          </el-table>
        </div>
      </template>

      <!-- 打印用的普通表格（装箱资料样式：一段箱号一行，托的信息合并） -->
      <table v-if="cur" class="print-table">
        <thead>
          <tr>
            <th>{{ t("pallet.palletNo") }}</th><th>{{ t("pallet.orderNo") }}</th><th>PI</th><th>{{ t("pallet.boxNo") }}</th><th>{{ t("pallet.item") }}</th>
            <th class="r">{{ t("pallet.boxes") }}</th><th class="r">{{ t("pallet.qty") }}</th><th class="r">{{ t("pallet.boxKg") }}</th>
            <th>{{ t("pallet.size") }}</th><th>{{ t("pallet.material") }}</th><th class="r">{{ t("pallet.totalKg") }}</th><th>{{ t("pallet.line") }}</th><th>{{ t("pallet.date") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in flatRows" :key="r.key">
            <td v-if="r.first" :rowspan="r.span">{{ r.p.label }}</td>
            <td>{{ r.l?.order_no }}</td><td>{{ r.l?.pi_no }}</td><td>{{ r.l?.range }}</td><td>{{ r.l?.item_text }}</td>
            <td class="r">{{ r.l?.box_count }}</td><td class="r">{{ r.l?.qty ?? "" }}</td><td class="r">{{ kgText(r.l?.box_kg) }}</td>
            <template v-if="r.first">
              <td :rowspan="r.span">{{ r.p.size_text }}</td><td :rowspan="r.span">{{ r.p.material }}</td><td :rowspan="r.span" class="r">{{ kgText(r.p.final_kg) }}</td>
              <td :rowspan="r.span">{{ r.p.line_text }}</td><td :rowspan="r.span">{{ dot(r.p.fill_date) }}</td>
            </template>
          </tr>
        </tbody>
        <tfoot>
          <tr><td colspan="5">{{ t("pallet.sumLabel", { n: shownPallets.length }) }}</td><td class="r">{{ shownSum.boxes }}</td><td class="r">{{ shownSum.qty }}</td><td colspan="3" /><td class="r">{{ kgText(shownSum.kg) }}</td><td colspan="2" /></tr>
        </tfoot>
      </table>
      <table v-else class="print-table">
        <thead>
          <tr><th>{{ t("pallet.groupNo") }}</th><th>{{ t("pallet.customer") }}</th><th>{{ t("common.status") }}</th><th class="r">{{ t("pallet.pallets") }}</th><th class="r">{{ t("pallet.boxes") }}</th><th class="r">{{ t("pallet.qty") }}</th><th class="r">{{ t("pallet.totalKg") }}</th></tr>
        </thead>
        <tbody>
          <tr v-for="g in ov.items" :key="g.id">
            <td>{{ g.group_no }}</td><td>{{ g.customer_code }}</td><td>{{ statusText(g.status) }}</td><td class="r">{{ g.pallets }}</td><td class="r">{{ g.boxes }}</td><td class="r">{{ g.qty }}</td><td class="r">{{ kgText(g.kg) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 新建 / 修改装托单 -->
    <el-dialog v-model="grpDlg.visible" :title="grpDlg.id ? t('pallet.settings') : t('pallet.newGroup')" width="520px" append-to-body>
      <el-form label-position="top" @submit.prevent="saveGroup">
        <el-form-item :label="t('pallet.groupNo')" required>
          <el-input v-model="grpDlg.group_no" maxlength="64" :placeholder="t('pallet.groupNoPh')" />
          <div class="muted small">{{ t("pallet.groupNoHint") }}</div>
        </el-form-item>
        <div class="two">
          <el-form-item :label="t('pallet.customer')"><el-input v-model="grpDlg.customer_code" maxlength="32" placeholder="0832" /></el-form-item>
          <el-form-item :label="t('pallet.startNo')">
            <el-input v-model="grpDlg.start_no" inputmode="numeric" />
          </el-form-item>
        </div>
        <div class="muted small form-note">{{ t("pallet.startNoHint") }}</div>
        <el-form-item :label="t('pallet.labelMode')">
          <el-radio-group v-model="grpDlg.label_mode">
            <el-radio value="plain">{{ t("pallet.modePlain") }}</el-radio>
            <el-radio value="total">{{ t("pallet.modeTotal") }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="grpDlg.label_mode === 'total'" :label="t('pallet.planTotal')">
          <el-input v-model="grpDlg.plan_total" inputmode="numeric" :placeholder="t('pallet.planTotalPh')" />
        </el-form-item>
        <el-form-item :label="t('pallet.remark')"><el-input v-model="grpDlg.remark" maxlength="255" /></el-form-item>
        <el-alert v-if="grpDlg.id && startChanged" type="warning" :closable="false" show-icon :title="t('pallet.startChangeWarn', { n: cur?.pallets.length || 0, start: grpDlg.start_no })" />
      </el-form>
      <template #footer>
        <el-button @click="grpDlg.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'group'" @click="saveGroup">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>

    <!-- 加一托 / 修改一托：托盘信息 + 箱号段 -->
    <el-dialog v-model="ed.visible" :title="ed.id ? t('pallet.editTitle', { no: ed.label }) : t('pallet.addOne')" width="1060px" append-to-body :close-on-click-modal="false">
      <div class="ed-grid">
        <label class="fld"><span>{{ t("pallet.size") }}</span><el-input v-model="ed.size_text" placeholder="97*97*135" /></label>
        <label class="fld">
          <span>{{ t("pallet.material") }}</span>
          <el-select v-model="ed.material" filterable allow-create default-first-option clearable>
            <el-option v-for="x in ov.materials" :key="x" :value="x" :label="x" />
          </el-select>
        </label>
        <label class="fld"><span>{{ t("pallet.tare") }}</span><el-input v-model="ed.tare_kg" inputmode="decimal" /></label>
        <el-tooltip :content="t('pallet.grossTip')" placement="top">
          <label class="fld"><span>{{ t("pallet.gross") }}</span><el-input v-model="ed.gross_kg" inputmode="decimal" :placeholder="t('pallet.grossPh')" /></label>
        </el-tooltip>
        <label class="fld"><span>{{ t("pallet.line") }}</span><el-input v-model="ed.line_text" /></label>
        <label class="fld"><span>{{ t("pallet.date") }}</span><el-date-picker v-model="ed.fill_date" type="date" value-format="YYYY-MM-DD" style="width: 150px" /></label>
        <label class="fld wide"><span>{{ t("pallet.remark") }}</span><el-input v-model="ed.remark" /></label>
        <label v-if="!ed.id" class="fld">
          <span>{{ t("pallet.position") }}</span>
          <el-select v-model="ed.after" clearable :placeholder="t('pallet.posEnd')" style="width: 170px">
            <el-option v-for="o in positionOptions" :key="o.value" :value="o.value" :label="o.label" />
          </el-select>
        </label>
      </div>
      <el-table :data="ed.lines" size="small" class="ed-lines" border>
        <el-table-column type="index" width="40" />
        <el-table-column :label="t('pallet.orderNo')" min-width="130"><template #default="{ row }"><el-input v-model="row.order_no" size="small" /></template></el-table-column>
        <el-table-column label="PI" min-width="140"><template #default="{ row }"><el-input v-model="row.pi_no" size="small" /></template></el-table-column>
        <el-table-column :label="t('pallet.boxFrom')" width="100"><template #default="{ row }"><el-input v-model="row.box_from" size="small" :placeholder="t('pallet.boxFromLinePh')" /></template></el-table-column>
        <el-table-column :label="t('pallet.boxTo')" width="90"><template #default="{ row }"><el-input v-model="row.box_to" size="small" /></template></el-table-column>
        <el-table-column :label="t('pallet.boxes')" width="80">
          <template #default="{ row }">
            <el-tooltip :content="t('pallet.boxCountTip')" placement="top" :disabled="autoCount(row) === null">
              <el-input v-model="row.box_count" size="small" :disabled="autoCount(row) !== null" :placeholder="autoCount(row) === null ? '' : String(autoCount(row))" />
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column :label="t('pallet.item')" width="70"><template #default="{ row }"><el-input v-model="row.item_text" size="small" /></template></el-table-column>
        <el-table-column :label="t('pallet.qty')" width="90"><template #default="{ row }"><el-input v-model="row.qty" size="small" inputmode="numeric" /></template></el-table-column>
        <el-table-column :label="t('pallet.boxKg')" width="90"><template #default="{ row }"><el-input v-model="row.box_kg" size="small" inputmode="decimal" /></template></el-table-column>
        <el-table-column width="76" align="center">
          <template #default="{ $index }">
            <el-button link size="small" :disabled="$index === 0" @click="moveLine($index, -1)"><el-icon><Top /></el-icon></el-button>
            <el-button link size="small" type="danger" @click="ed.lines.splice($index, 1)"><el-icon><Delete /></el-icon></el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="ed-foot">
        <el-button size="small" :disabled="ed.lines.length >= ov.limits.lines" @click="addLine"><el-icon><Plus /></el-icon><span>{{ t("pallet.addLine") }}</span></el-button>
        <span class="grow" />
        <span class="calc-line">{{ edCalcText }}</span>
      </div>
      <template #footer>
        <el-button @click="ed.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'edit'" @click="saveEdit">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>

    <!-- 从 Excel 粘贴 -->
    <el-dialog v-model="pst.visible" :title="t('pallet.pasteTitle')" width="1100px" append-to-body :close-on-click-modal="false" destroy-on-close>
      <p class="muted small top">{{ t("pallet.pasteHint") }}</p>
      <el-input v-model="pst.text" type="textarea" :rows="5" :placeholder="t('pallet.pasteBox')" class="mono" @input="pastePreviewLater" />
      <div class="paste-opts">
        <el-checkbox v-model="pst.inherit" @change="pastePreviewLater">{{ t("pallet.pasteInherit") }}</el-checkbox>
        <label class="fld">
          <span>{{ t("pallet.position") }}</span>
          <el-select v-model="pst.after" clearable :placeholder="t('pallet.posEnd')" style="width: 170px" @change="pastePreviewLater">
            <el-option v-for="o in positionOptions" :key="o.value" :value="o.value" :label="o.label" />
          </el-select>
        </label>
        <span class="grow" />
        <span v-if="pasted.pallets.length" class="small">{{ t("pallet.pasteStat", { n: pasted.pallets.length, lines: pasteLines }) }}</span>
        <span v-if="pasted.ignored.length" class="muted small">{{ t("pallet.pasteIgnored", { cols: pasted.ignored.join("、") }) }}</span>
        <span v-if="!pasted.header && pasted.pallets.length" class="muted small">{{ t("pallet.pasteNoHeader") }}</span>
      </div>
      <el-alert v-if="pst.err" type="error" :closable="false" show-icon :title="pst.err" class="warn-bar" />
      <el-table v-if="pst.pv" :data="pastePvRows" size="small" max-height="340" border :span-method="pasteSpan">
        <el-table-column :label="t('pallet.pasteSrcNo')" width="80"><template #default="{ row }">{{ row.src }}</template></el-table-column>
        <el-table-column :label="t('pallet.palletNo')" width="80"><template #default="{ row }"><b class="mono">{{ row.p.label }}</b></template></el-table-column>
        <el-table-column :label="t('pallet.orderNo')" min-width="120"><template #default="{ row }">{{ row.l?.order_no }}</template></el-table-column>
        <el-table-column label="PI" min-width="130"><template #default="{ row }">{{ row.l?.pi_no }}</template></el-table-column>
        <el-table-column :label="t('pallet.boxNo')" width="100"><template #default="{ row }"><span class="mono">{{ row.l?.range }}</span></template></el-table-column>
        <el-table-column :label="t('pallet.boxes')" width="60" align="right"><template #default="{ row }">{{ row.l?.box_count }}</template></el-table-column>
        <el-table-column :label="t('pallet.qty')" width="80" align="right"><template #default="{ row }">{{ row.l?.qty ?? "" }}</template></el-table-column>
        <el-table-column :label="t('pallet.size')" width="110"><template #default="{ row }">{{ row.p.size_text }}</template></el-table-column>
        <el-table-column :label="t('pallet.totalKg')" width="110" align="right">
          <template #default="{ row }"><el-tooltip :content="kgTip(row.p)" placement="top"><span :class="{ warn: row.p.final_kg === null }">{{ row.p.final_kg === null ? t("pallet.kgMissing") : kgText(row.p.final_kg) }}</span></el-tooltip></template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="pst.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'paste'" :disabled="!pst.pv || !!pst.err" @click="savePaste">{{ t("pallet.pasteRun", { n: pasted.pallets.length }) }}</el-button>
      </template>
    </el-dialog>

    <!-- 复制一托 -->
    <el-dialog v-model="cp.visible" :title="t('pallet.copyTitle', { no: cp.label })" width="460px" append-to-body>
      <el-form label-position="top" @submit.prevent="runCopy">
        <el-form-item :label="t('pallet.copyTimes')"><el-input-number v-model="cp.times" :min="1" :max="ov.limits.copy" /></el-form-item>
        <el-checkbox v-model="cp.shift">{{ t("pallet.copyShift", { n: cp.boxes }) }}</el-checkbox>
        <div class="muted small form-note">{{ cp.shift ? t("pallet.copyShiftHint", { range: cp.nextRange }) : t("pallet.copySameHint") }}</div>
      </el-form>
      <template #footer>
        <el-button @click="cp.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'copy'" @click="runCopy">{{ t("pallet.copy") }}</el-button>
      </template>
    </el-dialog>

    <!-- 挪位置 -->
    <el-dialog v-model="mv.visible" :title="t('pallet.moveTitle', { no: mv.label })" width="420px" append-to-body>
      <el-form label-position="top" @submit.prevent="runMove">
        <el-form-item :label="t('pallet.moveTo')">
          <el-select v-model="mv.to" filterable style="width: 100%">
            <el-option v-for="p in cur?.pallets || []" :key="p.pallet_no" :value="p.pallet_no" :label="t('pallet.moveOpt', { no: p.label, range: p.lines.map((x) => x.range).join('、') })" />
          </el-select>
        </el-form-item>
        <div class="muted small">{{ t("pallet.moveHint") }}</div>
      </el-form>
      <template #footer>
        <el-button @click="mv.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'move'" @click="runMove">{{ t("pallet.move") }}</el-button>
      </template>
    </el-dialog>

    <!-- 勾选的托改同一列 -->
    <el-dialog v-model="bt.visible" :title="t('pallet.batchEditTitle', { n: sel.length })" width="440px" append-to-body>
      <el-form label-position="top" @submit.prevent="runBatch">
        <el-form-item :label="t('pallet.batchCol')">
          <el-select v-model="bt.key" style="width: 100%">
            <el-option v-for="k in BATCH_KEYS" :key="k" :value="k" :label="batchLabel(k)" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('pallet.batchValue')">
          <el-date-picker v-if="bt.key === 'fill_date'" v-model="bt.value" type="date" value-format="YYYY-MM-DD" style="width: 100%" />
          <el-select v-else-if="bt.key === 'material'" v-model="bt.value" filterable allow-create default-first-option clearable style="width: 100%">
            <el-option v-for="x in ov.materials" :key="x" :value="x" :label="x" />
          </el-select>
          <el-input v-else v-model="bt.value" clearable :placeholder="t('pallet.batchEmpty')" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bt.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="busy === 'batch'" @click="runBatch">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * 登记管理 · 托号登记（2026-12-17，从《生产线装箱资料汇总》的托盘号 / 托盘尺寸 / 材质 / 总重整理）：
 * - 装托单 = 托号的编号范围（一次出货 / 一个托号组，可装多个生产单、多个 PI）；托号从起始托号起连续，
 *   显示为「序号」或「序号/总托数」（总托数 = 计划总托数，没填为当前最大托号）；
 * - 录入：按每托箱数自动拆托（输入即预览：托号、箱号段、最后一托余数、数量、重量，确认后生成）；手工加一托（可多段箱号、混装）；
 *   从 Excel 粘贴（装箱资料样式：托号格为空的行并入上一托，先预览）；复制一托（箱号顺延续装）；都可插在某个托号之后；
 * - 维护：改一托（版本核对）、勾选多托改同一列 / 删除（默认后面的托号前移）、挪位置、重排托号、改起始托号整体重编；
 * - 计算全部由后端 pallet_calc 完成（页面预览调用 dry_run），页面只显示：托盘总重 = Σ（单箱毛重 × 箱数）+ 自重，实称优先；
 * - 提示：同一生产单 + PI 的箱号段重叠、空托号；按 PI 汇总箱数 / 数量；导出 xlsx、打印（装箱资料样式）。
 * 所有页面账户都可用（不按授权组织过滤），记录人取登录账户；与号池、MES 接口无关。
 */
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox, type InputInstance } from "element-plus";
import { api, urls } from "@/api";
import type { PltAddResult, PltDetail, PltGroup, PltLine, PltOverview, PltPallet } from "@/types/api";
import { parsePallets } from "@/palletPaste.js";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";

const { t } = useI18n();
const { fmt } = useTime();
const route = useRoute();
const router = useRouter();

/** 下拉里「全部装托单」的取值 */
const ALL = 0;
const BATCH_KEYS = ["size_text", "material", "tare_kg", "gross_kg", "line_text", "fill_date", "remark"] as const;

const ov = ref<PltOverview>({
  items: [],
  truncated: false,
  stats: { groups: 0, open: 0, pallets: 0, boxes: 0 },
  materials: [],
  limits: { pallets: 9999, split: 999, boxes: 99999, lines: 50, copy: 200, batch: 2000 },
});
const loading = ref(false);
const busy = ref<"" | "split" | "status" | "delete" | "group" | "edit" | "paste" | "copy" | "move" | "batch" | "renumber">("");
const exporting = ref(false);
const kw = ref("");
const statusSel = ref("");
/** 当前打开的装托单（0 = 全部）；放在地址栏 ?g= 里，刷新后还在同一张 */
const active = ref(Number(route.query.g) || 0);
const picker = ref<number>(active.value || ALL);
const cur = ref<PltDetail | null>(null);
const isOpen = computed(() => cur.value?.group.status === "open");
const filterKw = ref("");
const sel = ref<number[]>([]);

const pad = (n: number) => String(n).padStart(2, "0");
const dot = (d: string | null | undefined) => (d ? d.replace(/-/g, ".") : "");
const who = (name: string | null, no: string | null) => (name && name !== no ? `${name}（${no}）` : no || name || "—");
const statusText = (s: string) => (s === "open" ? t("pallet.statusOpen") : t("pallet.statusClosed"));
/** 重量显示：最多三位小数、去掉多余的 0 */
const kgText = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(Math.round(v * 1000) / 1000));
const ruleText = (g: PltGroup) =>
  g.label_mode === "total"
    ? t("pallet.ruleTotal", { start: g.start_no, total: g.plan_total ? t("pallet.planShort", { n: g.plan_total }) : t("pallet.liveTotal") })
    : t("pallet.rulePlain", { start: g.start_no });
/** 托号显示（预览用）：已有 label 直接用，否则按装托单的显示方式 */
function labelOf(no: number, label?: string): string {
  if (label) return label;
  const g = cur.value?.group;
  if (!g) return String(no);
  return g.label_mode === "total" ? `${no}/${Math.max(g.total, no)}` : String(no);
}
function kgTip(p: PltPallet): string {
  const parts = [t("pallet.kgCalc", { boxes: kgText(p.boxes_kg), tare: kgText(p.tare_kg) || "?", calc: kgText(p.calc_kg) })];
  if (!p.calc_complete) parts.push(t("pallet.kgIncomplete"));
  if (p.gross_kg !== null) parts.push(t("pallet.kgWeighed", { kg: kgText(p.gross_kg) }) + (p.diff_kg !== null ? t("pallet.kgDiff", { d: (p.diff_kg > 0 ? "+" : "") + kgText(p.diff_kg) }) : ""));
  return parts.join("；");
}
function newKey(): string {
  const c = globalThis.crypto as Crypto | undefined;
  if (c?.randomUUID) return c.randomUUID();
  return `k${Date.now().toString(36)}${Math.random().toString(36).slice(2, 12)}`;
}
function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** 插入位置下拉：放在最前（起始托号 - 1）、插在每个托号之后；不选 = 放在最后 */
const positionOptions = computed(() => {
  const g = cur.value?.group;
  if (!g || !cur.value?.pallets.length) return [];
  return [
    { value: String(g.start_no - 1), label: t("pallet.posFirst") },
    ...cur.value.pallets.slice(0, -1).map((p) => ({ value: String(p.pallet_no), label: t("pallet.posAfter", { no: p.label }) })),
  ];
});

// ---------------------------------------------------------------- 托的表格：一段箱号一行，托的信息合并

type Row = { key: string; p: PltPallet; l: PltLine | null; first: boolean; span: number };
const matchKw = (p: PltPallet, k: string) =>
  p.label.toUpperCase().includes(k) ||
  p.size_text.toUpperCase().includes(k) ||
  p.lines.some((x) => x.order_no.toUpperCase().includes(k) || x.pi_no.toUpperCase().includes(k) || x.range.toUpperCase().includes(k));
const shownPallets = computed<PltPallet[]>(() => {
  const k = filterKw.value.trim().toUpperCase();
  return (cur.value?.pallets || []).filter((p) => !k || matchKw(p, k));
});
function flatten(pallets: PltPallet[]): Row[] {
  const out: Row[] = [];
  for (const p of pallets) {
    const lines = p.lines.length ? p.lines : [null];
    lines.forEach((l, i) => out.push({ key: `${p.pallet_no}-${i}`, p, l, first: i === 0, span: lines.length }));
  }
  return out;
}
const flatRows = computed(() => flatten(shownPallets.value));
/** 合并的列：勾选、托号，以及托盘总重起的托信息列（第 0、1 列与第 9 列之后） */
const MERGED = new Set([0, 1, 9, 10, 11, 12, 13, 14, 15, 16]);
function spanOf({ row, columnIndex }: { row: Row; columnIndex: number }) {
  if (!MERGED.has(columnIndex)) return [1, 1];
  return row.first ? [row.span, 1] : [0, 0];
}
const rowClass = ({ row }: { row: Row }) => (sel.value.includes(row.p.id as number) ? "sel-row" : row.p.pallet_no % 2 ? "" : "even-pallet");
const shownSum = computed(() => ({
  boxes: shownPallets.value.reduce((n, p) => n + p.boxes, 0),
  qty: shownPallets.value.reduce((n, p) => n + p.qty, 0),
  kg: shownPallets.value.reduce((n, p) => n + (p.final_kg || 0), 0),
}));
const overlapText = computed(() =>
  (cur.value?.summary.overlaps || [])
    .slice(0, 5)
    .map((x) => t("pallet.overlapItem", { pi: [x.order_no, x.pi_no].filter(Boolean).join(" / ") || "—", box: x.box, nos: x.pallets.join("、") }))
    .join("；"),
);

const allSel = computed(() => shownPallets.value.length > 0 && shownPallets.value.every((p) => sel.value.includes(p.id as number)));
function toggleAll() {
  if (allSel.value) sel.value = [];
  else sel.value = shownPallets.value.map((p) => p.id as number);
}
function toggleSel(id: number | null) {
  if (id === null) return;
  const i = sel.value.indexOf(id);
  if (i >= 0) sel.value.splice(i, 1);
  else sel.value.push(id);
}

// ---------------------------------------------------------------- 取数

async function loadOverview() {
  ov.value = await api.pltOverview({ kw: kw.value.trim() || undefined, status: statusSel.value || undefined });
}
let searchTimer: ReturnType<typeof setTimeout> | undefined;
function searchLater() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(loadOverview, 300);
}

async function loadDetail() {
  if (!active.value) {
    cur.value = null;
    return;
  }
  try {
    cur.value = await api.pltDetail(active.value);
    const ids = new Set(cur.value.pallets.map((p) => p.id));
    sel.value = sel.value.filter((id) => ids.has(id));
  } catch {
    // 装托单已被别人删了：回到全部
    cur.value = null;
    active.value = 0;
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

function openGroup(value: number) {
  const id = value || 0;
  picker.value = id || ALL;
  if (id === active.value) return;
  active.value = id;
  sel.value = [];
  filterKw.value = "";
  resetSplit(true);
  router.replace({ query: id ? { ...route.query, g: String(id) } : {} });
  loading.value = true;
  loadDetail().finally(() => (loading.value = false));
}

// ---------------------------------------------------------------- 按每托箱数自动拆托（输入即预览）

const sp = reactive({
  order_no: "", pi_no: "", item_text: "", box_from: "", box_to: "", boxes: "", per_pallet: "", qty_per_box: "", qty_total: "", box_kg: "",
  size_text: "", last_size_text: "", material: "IPPC熏蒸托盘", tare_kg: "", line_text: "", fill_date: today(), after: "" as string | undefined,
  idem_key: newKey(),
});
const perEl = ref<InputInstance>();
const splitPv = ref<PltAddResult | null>(null);
const splitErr = ref("");

/** 换装托单时清空箱号段（托盘信息保留，下一张多半一样） */
function resetSplit(all = false) {
  sp.box_from = "";
  sp.box_to = "";
  sp.boxes = "";
  sp.qty_total = "";
  sp.after = "";
  sp.idem_key = newKey();
  if (all) {
    sp.order_no = "";
    sp.pi_no = "";
    sp.item_text = "";
  }
  splitPv.value = null;
  splitErr.value = "";
}

const splitBody = () => ({ ...sp, after: sp.after || undefined });
let pvTimer: ReturnType<typeof setTimeout> | undefined;
let pvSeq = 0;
watch(
  () => [sp.box_from, sp.box_to, sp.boxes, sp.per_pallet, sp.qty_per_box, sp.qty_total, sp.box_kg, sp.size_text, sp.last_size_text, sp.tare_kg, sp.after, sp.fill_date],
  () => {
    clearTimeout(pvTimer);
    if (!cur.value || !sp.box_from.trim() || !sp.per_pallet.trim()) {
      splitPv.value = null;
      splitErr.value = "";
      return;
    }
    pvTimer = setTimeout(previewSplit, 300);
  },
);
async function previewSplit() {
  if (!cur.value) return;
  const seq = ++pvSeq;
  try {
    const r = await api.pltSplit(cur.value.group.id, { ...splitBody(), dry_run: true }, true);
    if (seq !== pvSeq) return;
    splitPv.value = r;
    splitErr.value = "";
  } catch (e) {
    if (seq !== pvSeq) return;
    splitPv.value = null;
    splitErr.value = (e as Error).message;
  }
}
/** 预览说明：共几托、每托几箱、最后一托几箱、数量、每托重量；插在中间时后面顺延几托 */
const splitText = computed(() => {
  const r = splitPv.value;
  if (!r || !r.pallets.length) return "";
  const ps = r.pallets;
  const last = ps[ps.length - 1];
  const parts = [t("pallet.pvCount", { n: ps.length, boxes: r.boxes, qty: r.qty })];
  if (ps.length > 1 && last.boxes !== ps[0].boxes) parts.push(t("pallet.pvLast", { range: last.lines[0]?.range, n: last.boxes }));
  else if (ps.length === 1) parts.push(t("pallet.pvOne", { range: ps[0].lines[0]?.range }));
  if (ps[0].final_kg !== null) parts.push(t("pallet.pvKg", { kg: kgText(ps[0].final_kg) }) + (ps.length > 1 && last.final_kg !== ps[0].final_kg ? t("pallet.pvKgLast", { kg: kgText(last.final_kg) }) : ""));
  if (r.shifted) parts.push(t("pallet.pvShift", { n: r.shifted, by: ps.length }));
  return parts.join(" · ");
});

async function runSplit() {
  if (!cur.value || busy.value || !splitPv.value) return;
  busy.value = "split";
  const gid = cur.value.group.id;
  try {
    const r = await api.pltSplit(gid, splitBody());
    // 成功后才换新的幂等键：失败（含超时）时再点一次还是同一个键，后端返回原来的托，不会多加
    resetSplit();
    const range = r.first === r.last ? String(r.first) : `${r.first}–${r.last}`;
    if (r.duplicate) ElMessage.info(t("pallet.duplicate", { range }));
    else ElMessage.success(t("pallet.added", { range, n: r.pallets.length }));
    await reload();
    await nextTick();
    perEl.value?.focus();
  } finally {
    busy.value = "";
  }
}

// ---------------------------------------------------------------- 加一托 / 改一托

type EdLine = { order_no: string; pi_no: string; box_from: string; box_to: string; box_count: string; item_text: string; qty: string; box_kg: string };
const blankLine = (src?: Partial<EdLine>): EdLine => ({ order_no: "", pi_no: "", box_from: "", box_to: "", box_count: "", item_text: "", qty: "", box_kg: "", ...src });
const ed = reactive({
  visible: false, id: 0, ver: 0, label: "", size_text: "", material: "", tare_kg: "", gross_kg: "", line_text: "", fill_date: "" as string | null,
  remark: "", after: "" as string | undefined, idem_key: "", lines: [] as EdLine[],
});
const str = (v: unknown) => (v === null || v === undefined ? "" : String(v));

function openEdit(p: PltPallet | null) {
  if (p) {
    Object.assign(ed, {
      id: p.id, ver: p.ver, label: p.label, size_text: p.size_text, material: p.material, tare_kg: str(p.tare_kg), gross_kg: str(p.gross_kg),
      line_text: p.line_text, fill_date: p.fill_date, remark: p.remark, after: "",
      lines: p.lines.map((x) => blankLine({ order_no: x.order_no, pi_no: x.pi_no, box_from: x.box_from, box_to: x.box_to, box_count: String(x.box_count), item_text: x.item_text, qty: str(x.qty), box_kg: str(x.box_kg) })),
    });
  } else {
    // 新的一托：托盘信息与第一段的生产单 / PI 默认取最后一托（多半相同）
    const last = cur.value?.pallets[cur.value.pallets.length - 1];
    const l = last?.lines[last.lines.length - 1];
    Object.assign(ed, {
      id: 0, ver: 0, label: "", size_text: last?.size_text || sp.size_text, material: last?.material || sp.material, tare_kg: str(last?.tare_kg ?? sp.tare_kg),
      gross_kg: "", line_text: last?.line_text || sp.line_text, fill_date: today(), remark: "", after: "", idem_key: newKey(),
      lines: [blankLine({ order_no: l?.order_no || sp.order_no, pi_no: l?.pi_no || sp.pi_no, item_text: l?.item_text || "", box_kg: str(l?.box_kg ?? "") })],
    });
  }
  ed.visible = true;
}
function addLine() {
  const prev = ed.lines[ed.lines.length - 1];
  ed.lines.push(blankLine({ order_no: prev?.order_no || "", pi_no: prev?.pi_no || "" }));
}
function moveLine(i: number, d: number) {
  const [x] = ed.lines.splice(i, 1);
  ed.lines.splice(i + d, 0, x);
}
/** 箱数能由号段算出时（与后端同一规则：同前缀、结束不小于起始；起始里写 01-20 也认）返回箱数，否则 null（手填） */
function autoCount(l: EdLine): number | null {
  let a = l.box_from.trim();
  let b = l.box_to.trim();
  if (!b) {
    const m = a.match(/^([A-Za-z]{0,8}\d{1,7})\s*[-~～—–]\s*([A-Za-z]{0,8}\d{1,7})$/);
    if (m) [a, b] = [m[1], m[2]];
  }
  const pa = a.match(/^([A-Za-z]{0,8})(\d{1,7})$/);
  if (!pa) return null;
  if (!b) return 1;
  const pb = b.match(/^([A-Za-z]{0,8})(\d{1,7})$/);
  if (!pb) return null;
  const pre = pb[1] || pa[1];
  if (pre.toUpperCase() !== pa[1].toUpperCase() || +pb[2] < +pa[2]) return null;
  return +pb[2] - +pa[2] + 1;
}
const num = (s: string) => (s.trim() === "" || Number.isNaN(Number(s)) ? null : Number(s));
/** 弹窗里的即时合计（只是提示，保存时以后端计算为准） */
const edCalcText = computed(() => {
  let boxes = 0;
  let kg = 0;
  let complete = ed.lines.length > 0;
  for (const l of ed.lines) {
    const n = autoCount(l) ?? num(l.box_count);
    const w = num(l.box_kg);
    if (n !== null) boxes += n;
    if (n === null || w === null) complete = false;
    else kg += n * w;
  }
  const tare = num(ed.tare_kg);
  if (tare === null) complete = false;
  const calc = Math.round((kg + (tare || 0)) * 1000) / 1000;
  return t("pallet.edCalc", { boxes, kg: kgText(kg), tare: tare === null ? "?" : kgText(tare), calc }) + (complete ? "" : t("pallet.edCalcPartial"));
});
const edBody = () => ({
  size_text: ed.size_text, material: ed.material, tare_kg: ed.tare_kg, gross_kg: ed.gross_kg, line_text: ed.line_text,
  fill_date: ed.fill_date || "", remark: ed.remark, lines: ed.lines.map((l) => ({ ...l, box_count: autoCount(l) === null ? l.box_count : "" })),
});

async function saveEdit() {
  if (!cur.value || busy.value) return;
  const gid = cur.value.group.id;
  busy.value = "edit";
  try {
    if (ed.id) {
      await api.pltUpdate(gid, ed.id, { ...edBody(), ver: ed.ver });
      ElMessage.success(t("pallet.saved", { no: ed.label }));
    } else {
      const r = await api.pltBatchCreate(gid, { pallets: [edBody()], after: ed.after || undefined, idem_key: ed.idem_key });
      ElMessage.success(t("pallet.added", { range: String(r.first), n: 1 }));
    }
    ed.visible = false;
    await reload();
  } finally {
    busy.value = "";
  }
}

// ---------------------------------------------------------------- 从 Excel 粘贴（装箱资料样式）

const pst = reactive({ visible: false, text: "", inherit: true, after: "" as string | undefined, idem_key: "", pv: null as PltAddResult | null, err: "" });
const pasted = computed(() => parsePallets(pst.text, { inherit: pst.inherit }));
const pasteLines = computed(() => pasted.value.pallets.reduce((n, p) => n + p.body.lines.length, 0));
const pastePvRows = computed(() => {
  const pv = pst.pv;
  if (!pv) return [];
  return flatten(pv.pallets).map((r) => {
    const i = pv.pallets.indexOf(r.p);
    return { ...r, src: pasted.value.pallets[i]?.src || "" };
  });
});
function pasteSpan({ row, columnIndex }: { row: Row; columnIndex: number }) {
  if (![0, 1, 7, 8].includes(columnIndex)) return [1, 1];
  return row.first ? [row.span, 1] : [0, 0];
}
function openPaste() {
  Object.assign(pst, { visible: true, text: "", after: "", idem_key: newKey(), pv: null, err: "" });
}
let pasteTimer: ReturnType<typeof setTimeout> | undefined;
let pasteSeq = 0;
function pastePreviewLater() {
  clearTimeout(pasteTimer);
  pasteTimer = setTimeout(pastePreview, 300);
}
async function pastePreview() {
  if (!cur.value) return;
  const items = pasted.value.pallets;
  const seq = ++pasteSeq;
  if (!items.length) {
    pst.pv = null;
    pst.err = "";
    return;
  }
  if (items.length > ov.value.limits.batch) {
    pst.pv = null;
    pst.err = t("pallet.pasteMax", { max: ov.value.limits.batch });
    return;
  }
  try {
    const r = await api.pltBatchCreate(cur.value.group.id, { pallets: items.map((p) => p.body), after: pst.after || undefined, dry_run: true }, true);
    if (seq !== pasteSeq) return;
    pst.pv = r;
    pst.err = "";
  } catch (e) {
    if (seq !== pasteSeq) return;
    pst.pv = null;
    pst.err = (e as Error).message;
  }
}
async function savePaste() {
  if (!cur.value || busy.value || !pst.pv) return;
  busy.value = "paste";
  try {
    const r = await api.pltBatchCreate(cur.value.group.id, {
      pallets: pasted.value.pallets.map((p) => p.body), after: pst.after || undefined, idem_key: pst.idem_key,
    });
    const range = r.first === r.last ? String(r.first) : `${r.first}–${r.last}`;
    if (r.duplicate) ElMessage.info(t("pallet.duplicate", { range }));
    else ElMessage.success(t("pallet.added", { range, n: r.pallets.length }));
    pst.visible = false;
    await reload();
  } finally {
    busy.value = "";
  }
}

// ---------------------------------------------------------------- 复制、挪位置、批量改列、删除

const cp = reactive({ visible: false, id: 0, label: "", times: 1, shift: true, boxes: 0, nextRange: "", idem_key: "" });
function openCopy(p: PltPallet) {
  const first = p.lines[0];
  const shiftOk = p.lines.length > 0 && p.lines.every((x) => /^[A-Za-z]{0,8}\d{1,7}$/.test(x.box_from));
  Object.assign(cp, { visible: true, id: p.id, label: p.label, times: 1, shift: shiftOk, boxes: p.boxes, idem_key: newKey() });
  cp.nextRange = first ? shiftRange(first.box_from, first.box_to, p.boxes) : "";
}
/** 顺延后的第一段号段（提示用）：037-044 顺延 8 → 045-052 */
function shiftRange(a: string, b: string, by: number): string {
  const sh = (s: string) => {
    const m = s.match(/^([A-Za-z]*)(\d+)$/);
    return m ? `${m[1]}${String(+m[2] + by).padStart(m[2].length, "0")}` : s;
  };
  return b ? `${sh(a)}-${sh(b)}` : sh(a);
}
async function runCopy() {
  if (!cur.value || busy.value) return;
  busy.value = "copy";
  try {
    const r = await api.pltCopy(cur.value.group.id, cp.id, { times: cp.times, shift_boxes: cp.shift, idem_key: cp.idem_key });
    const range = r.first === r.last ? String(r.first) : `${r.first}–${r.last}`;
    ElMessage.success(t("pallet.added", { range, n: r.pallets.length }));
    cp.visible = false;
    await reload();
  } finally {
    busy.value = "";
  }
}

const mv = reactive({ visible: false, id: 0, label: "", to: 0 });
function openMove(p: PltPallet) {
  Object.assign(mv, { visible: true, id: p.id, label: p.label, to: p.pallet_no });
}
async function runMove() {
  if (!cur.value || busy.value) return;
  busy.value = "move";
  try {
    cur.value = await api.pltMove(cur.value.group.id, mv.id, mv.to);
    ElMessage.success(t("pallet.moved", { no: mv.label, to: mv.to }));
    mv.visible = false;
    await loadOverview();
  } finally {
    busy.value = "";
  }
}

const bt = reactive({ visible: false, key: "size_text" as (typeof BATCH_KEYS)[number], value: "" as string | null });
const batchLabel = (k: string) =>
  ({ size_text: t("pallet.size"), material: t("pallet.material"), tare_kg: t("pallet.tare"), gross_kg: t("pallet.gross"), line_text: t("pallet.line"), fill_date: t("pallet.date"), remark: t("pallet.remark") })[k] || k;
function openBatch() {
  Object.assign(bt, { visible: true, value: "" });
}
async function runBatch() {
  if (!cur.value || busy.value || !sel.value.length) return;
  busy.value = "batch";
  try {
    const r = await api.pltBatchUpdate(cur.value.group.id, { ids: sel.value, key: bt.key, value: bt.value || "" });
    ElMessage.success(t("pallet.batchDone", { n: r.updated, col: batchLabel(bt.key) }));
    bt.visible = false;
    await reload();
  } finally {
    busy.value = "";
  }
}

async function deletePallets(ids: number[], what: string) {
  if (!cur.value) return;
  let renumber = true;
  try {
    await ElMessageBox.confirm(t("pallet.deleteConfirm", { what }), t("pallet.deleteTitle"), {
      type: "warning",
      distinguishCancelAndClose: true,
      confirmButtonText: t("pallet.deleteRenumber"),
      cancelButtonText: t("pallet.deleteKeepGap"),
      confirmButtonClass: "el-button--danger",
    });
  } catch (action) {
    if (action !== "cancel") return;
    renumber = false;
  }
  busy.value = "delete";
  try {
    const r = await api.pltBatchDelete(cur.value.group.id, { ids, renumber });
    ElMessage.success(renumber && r.renumbered ? t("pallet.deletedRenum", { n: r.deleted, m: r.renumbered }) : t("pallet.deleted", { n: r.deleted }));
    sel.value = sel.value.filter((id) => !ids.includes(id));
    await reload();
  } finally {
    busy.value = "";
  }
}
const deleteOne = (p: PltPallet) => deletePallets([p.id as number], t("pallet.deleteOne", { no: p.label }));
const deleteSel = () => deletePallets([...sel.value], t("pallet.deleteMany", { n: sel.value.length }));

// ---------------------------------------------------------------- 装托单：新建、设置、结单、重排、删除

const grpDlg = reactive({ visible: false, id: 0, ver: 0, group_no: "", customer_code: "", label_mode: "plain" as "plain" | "total", start_no: "1", plan_total: "", remark: "" });
const startChanged = computed(() => !!cur.value && String(cur.value.group.start_no) !== String(grpDlg.start_no).trim() && cur.value.pallets.length > 0);
function openGroupDlg(g?: PltGroup) {
  if (g) Object.assign(grpDlg, { visible: true, id: g.id, ver: g.ver, group_no: g.group_no, customer_code: g.customer_code, label_mode: g.label_mode, start_no: String(g.start_no), plan_total: str(g.plan_total), remark: g.remark });
  else Object.assign(grpDlg, { visible: true, id: 0, ver: 0, group_no: "", customer_code: "", label_mode: "plain", start_no: "1", plan_total: "", remark: "" });
}
async function saveGroup() {
  if (busy.value) return;
  if (!grpDlg.group_no.trim()) {
    ElMessage.error(t("pallet.groupNoRequired"));
    return;
  }
  busy.value = "group";
  const body = { group_no: grpDlg.group_no, customer_code: grpDlg.customer_code, label_mode: grpDlg.label_mode, start_no: grpDlg.start_no, plan_total: grpDlg.label_mode === "total" ? grpDlg.plan_total : "", remark: grpDlg.remark };
  try {
    if (grpDlg.id) {
      await api.pltUpdateGroup(grpDlg.id, { ...body, ver: grpDlg.ver });
      ElMessage.success(t("pallet.groupSaved"));
      grpDlg.visible = false;
      await reload();
    } else {
      const g = await api.pltCreateGroup(body);
      ElMessage.success(t("pallet.groupCreated", { no: g.group_no }));
      grpDlg.visible = false;
      await loadOverview();
      openGroup(g.id);
    }
  } finally {
    busy.value = "";
  }
}

function onMore(cmd: string) {
  if (!cur.value) return;
  if (cmd === "settings") openGroupDlg(cur.value.group);
  else if (cmd === "renumber") renumberAll();
  else if (cmd === "status") toggleStatus();
  else if (cmd === "delete") deleteGroup();
}
async function renumberAll() {
  if (!cur.value) return;
  try {
    await ElMessageBox.confirm(t("pallet.renumberConfirm", { start: cur.value.group.start_no, n: cur.value.summary.gap_count }), t("pallet.renumber"), { type: "warning" });
  } catch {
    return;
  }
  busy.value = "renumber";
  try {
    const r = await api.pltRenumber(cur.value.group.id);
    cur.value = r;
    ElMessage.success(t("pallet.renumbered", { n: r.renumbered }));
    await loadOverview();
  } finally {
    busy.value = "";
  }
}
async function toggleStatus() {
  if (!cur.value) return;
  const g = cur.value.group;
  if (isOpen.value) {
    try {
      await ElMessageBox.confirm(t("pallet.closeConfirm", { no: g.group_no }), t("pallet.close"), { type: "warning" });
    } catch {
      return;
    }
  }
  busy.value = "status";
  try {
    if (isOpen.value) await api.pltClose(g.id);
    else await api.pltReopen(g.id);
    ElMessage.success(isOpen.value ? t("pallet.closed", { no: g.group_no }) : t("pallet.reopened", { no: g.group_no }));
    await reload();
  } finally {
    busy.value = "";
  }
}
async function deleteGroup() {
  if (!cur.value) return;
  const g = cur.value.group;
  if (cur.value.pallets.length) {
    ElMessage.warning(t("pallet.deleteGroupHas", { no: g.group_no, n: cur.value.pallets.length }));
    return;
  }
  try {
    await ElMessageBox.confirm(t("pallet.deleteGroupConfirm", { no: g.group_no }), t("pallet.deleteGroup"), {
      type: "warning", confirmButtonText: t("common.delete"), confirmButtonClass: "el-button--danger",
    });
  } catch {
    return;
  }
  busy.value = "delete";
  try {
    await api.pltDeleteGroup(g.id);
    ElMessage.success(t("pallet.groupDeleted", { no: g.group_no }));
    openGroup(0);
    await loadOverview();
  } finally {
    busy.value = "";
  }
}

async function exportXlsx(gid?: number) {
  exporting.value = true;
  try {
    const name = gid && cur.value ? `托号登记_${cur.value.group.group_no}` : "托号登记_全部装托单";
    await downloadWithToken(urls.pltExport(gid), `${name}.xlsx`);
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
const markPrint = (on: boolean) => document.body.classList.toggle("plt-print", on);

onMounted(async () => {
  markPrint(true);
  await reload();
});
onActivated(() => markPrint(true));
onDeactivated(() => markPrint(false));
onBeforeUnmount(() => markPrint(false));
usePageRefresh(reload);
</script>

<style scoped>
.plt-page { gap: 12px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }
.num { font-variant-numeric: tabular-nums; }
.grow { flex: 1; }
.small { font-size: 12px; }
.top { margin-top: 0; }
.warn { color: var(--el-color-warning); }
.diff { text-decoration: underline dotted; }
sup { font-size: 10px; color: var(--el-color-primary); margin-left: 1px; }

.bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 10px 16px; }
.grp-pick { width: 240px; }
.grp-pick :deep(.el-select__selected-item), .grp-pick :deep(.el-select__placeholder) { font-weight: 700; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.opt { display: flex; justify-content: space-between; gap: 16px; }
.facts { display: flex; align-items: baseline; gap: 18px; flex-wrap: wrap; color: var(--el-text-color-regular); }
.facts b { font-size: 18px; color: var(--el-text-color-primary); margin-right: 2px; }
.facts b.hi { color: var(--el-color-primary); }
.facts b.warn { color: var(--el-color-warning); }
:deep(.danger-item) { color: var(--el-color-danger); }

.entry { display: flex; flex-direction: column; gap: 8px; padding: 10px 16px; border-color: var(--el-color-primary-light-7); }
.entry-row { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.fld { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--el-text-color-regular); white-space: nowrap; }
.fld.req > span::after { content: " *"; color: var(--el-color-danger); }
.w-order { width: 150px; }
.w-pi { width: 160px; }
.w-item { width: 64px; }
.w-box { width: 84px; }
.w-num { width: 84px; }
.w-size { width: 120px; }
.w-mat { width: 150px; }
.w-line { width: 130px; }
.w-pos { width: 150px; }
.w-kw { width: 220px; }
.w-status { width: 110px; }
.preview {
  flex: 1; min-width: 300px; display: flex; align-items: baseline; gap: 8px; padding: 6px 12px; border-radius: 8px;
  background: var(--el-color-primary-light-9); overflow: hidden; flex-wrap: wrap;
}
.preview b { font-size: 18px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.preview.err { color: var(--el-color-danger); background: var(--el-color-danger-light-9); }
.gen-btn { min-width: 110px; }
.closed-bar { display: flex; align-items: center; gap: 12px; padding: 10px 16px; background: var(--el-fill-color-light); color: var(--el-text-color-regular); }

.toolbar { margin-bottom: 8px; }
.toolbar .sec { margin: 0; font-size: 15px; }
.warn-bar { margin-bottom: 8px; }
.pno { font-size: 14px; }
:deep(.even-pallet td) { background: var(--el-fill-color-lighter); }
:deep(.sel-row td) { background: var(--el-color-primary-light-9) !important; }
:deep(.click-row) { cursor: pointer; }
:deep(.nowrap .cell) { white-space: nowrap; }
.go { color: var(--el-text-color-placeholder); }

.two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.form-note { margin: -8px 0 12px; }
.ed-grid { display: flex; flex-wrap: wrap; gap: 10px 16px; margin-bottom: 12px; }
.ed-grid .fld .el-input, .ed-grid .fld .el-select { width: 150px; }
.ed-grid .fld.wide .el-input { width: 340px; }
.ed-foot { display: flex; align-items: center; gap: 12px; margin-top: 8px; }
.calc-line { font-size: 13px; color: var(--el-text-color-regular); }
.paste-opts { display: flex; align-items: center; gap: 16px; margin: 10px 0; flex-wrap: wrap; }
.print-head, .print-table { display: none; }
</style>

<style>
/* 打印只出本页（同 0832箱号登记）：body 带 plt-print（本页显示时加上，离开即去掉），其他页面的打印不受影响 */
@media print {
  body.plt-print *:not(:has(.plt-print-area)):not(.plt-print-area):not(.plt-print-area *) { display: none !important; }
  body.plt-print *:has(.plt-print-area) {
    display: block !important; height: auto !important; min-height: 0 !important; max-height: none !important;
    overflow: visible !important; position: static !important; margin: 0 !important; padding: 0 !important;
    width: auto !important; border: 0 !important; box-shadow: none !important; background: none !important;
  }
  body.plt-print, body.plt-print .plt-print-area { background: #fff !important; }
  body.plt-print .plt-print-area { display: block !important; height: auto !important; padding: 0 !important; }
  body.plt-print .plt-print-area .no-print,
  body.plt-print .plt-print-area .page__head { display: none !important; }
  body.plt-print .plt-print-area .surface { border: 0; padding: 0; height: auto; }
  body.plt-print .plt-print-area .print-head { display: block; margin-bottom: 10px; }
  body.plt-print .plt-print-area .print-head h1 { font-size: 18px; margin: 0 0 4px; }
  body.plt-print .plt-print-area .print-table { display: table; width: 100%; border-collapse: collapse; font-size: 11px; }
  body.plt-print .plt-print-area .print-table th,
  body.plt-print .plt-print-area .print-table td { border: 1px solid #999; padding: 3px 5px; text-align: left; }
  body.plt-print .plt-print-area .print-table .r { text-align: right; }
  body.plt-print .plt-print-area .print-table thead { display: table-header-group; }
  body.plt-print .plt-print-area .print-table tfoot td { font-weight: 700; }
  body.plt-print .plt-print-area .print-table tr { break-inside: avoid; }
}
</style>
