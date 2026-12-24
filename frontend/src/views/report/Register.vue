<template>
  <div ref="rootEl" class="page page--fill">
    <PageHead :title="t('register.title')" :desc="t('register.desc')">
      <el-tooltip :content="hd.undo ? t('register.undoTip', tipArgs(hd.undo)) : t('register.nothingUndo')" placement="bottom">
        <span><el-button :disabled="!hd.undo" :loading="busy === 'undo'" @click="undo"><el-icon><RefreshLeft /></el-icon><span>{{ t("register.undo") }}</span></el-button></span>
      </el-tooltip>
      <el-tooltip :content="hd.redo ? t('register.redoTip', tipArgs(hd.redo)) : t('register.nothingRedo')" placement="bottom">
        <span><el-button :disabled="!hd.redo" :loading="busy === 'redo'" @click="redo"><el-icon><RefreshRight /></el-icon><span>{{ t("register.redo") }}</span></el-button></span>
      </el-tooltip>
      <el-button @click="openHistory"><el-icon><Clock /></el-icon><span>{{ t("register.history") }}</span></el-button>
      <el-button @click="openImport"><el-icon><Upload /></el-icon><span>{{ t("register.import") }}</span></el-button>
      <el-button :loading="exporting" @click="exportFile"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
      <!-- 新增：点按钮在表头插入一行；下拉里「从 Excel 粘贴多行」（2026-12-15） -->
      <el-dropdown split-button type="primary" trigger="click" class="add-split" @click="addRow" @command="openPaste()">
        <el-icon><Plus /></el-icon><span>{{ t("register.add") }}</span>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="paste"><el-icon><DocumentCopy /></el-icon>{{ t("register.paste") }}</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </PageHead>
    <div class="surface fill">
      <div class="toolbar reg-toolbar">
        <el-select v-model="f.year" :placeholder="t('register.yearAll')" clearable filterable class="w-year" @change="load(1)">
          <el-option v-for="y in yearOptions" :key="y" :label="String(y)" :value="y" />
        </el-select>
        <el-select v-model="f.factories" :placeholder="t('register.factoryAll')" multiple collapse-tags collapse-tags-tooltip clearable filterable
          class="w-fac" @change="load(1)">
          <el-option v-for="o in factoryOptions" :key="o.code" :label="factoryLabel(o.code)" :value="o.code" />
        </el-select>
        <el-input v-model="f.keyword" :placeholder="t('register.keyword')" clearable prefix-icon="Search" class="w-kw" @keyup.enter="load(1)" />
        <el-tooltip :content="t('register.dueTip')" placement="top">
          <el-date-picker v-model="due" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="t('register.dueFrom')" :end-placeholder="t('register.dueTo')"
            class="w-due" @change="load(1)" />
        </el-tooltip>
        <!-- 按列筛选（2026-12-15）：任意一列（含新增列）包含 / 等于 / 为空 / 不为空，几条为「且」；导出同样按它 -->
        <el-popover v-model:visible="condPop" placement="bottom-start" :width="600" trigger="click" @show="openCond">
          <template #reference>
            <el-button :type="conds.length ? 'primary' : 'default'" :plain="!!conds.length">
              <el-icon><Filter /></el-icon><span>{{ t("register.cond") }}</span><span v-if="conds.length" class="cnt">{{ conds.length }}</span>
            </el-button>
          </template>
          <p class="muted help top">{{ t("register.condHelp") }}</p>
          <div v-for="(c, i) in condDraft" :key="i" class="cond-row">
            <el-select v-model="c.key" filterable :teleported="false" class="c-col" :placeholder="t('register.condCol')">
              <el-option v-for="x in cols" :key="x.key" :label="colLabel(x)" :value="x.key" />
            </el-select>
            <el-select v-model="c.op" :teleported="false" class="c-op">
              <el-option v-for="o in COND_OPS" :key="o" :label="t(`register.condOp.${o}`)" :value="o" />
            </el-select>
            <el-select v-if="c.key === 'factory_code' && c.op === 'eq'" v-model="c.value" filterable :teleported="false" class="c-val" :placeholder="t('register.condValue')">
              <el-option v-for="o in opts.factories" :key="o.code" :label="factoryLabel(o.code)" :value="o.code" />
            </el-select>
            <el-input v-else v-model="c.value" class="c-val" :disabled="c.op === 'empty' || c.op === 'filled'" :placeholder="t('register.condValue')"
              clearable @keyup.enter="applyCond" />
            <el-button link type="danger" @click="condDraft.splice(i, 1)"><el-icon><Delete /></el-icon></el-button>
          </div>
          <p v-if="!condDraft.length" class="muted">{{ t("register.condEmpty") }}</p>
          <div class="cond-foot">
            <el-button size="small" :disabled="condDraft.length >= 10" @click="condDraft.push({ key: cols[0]?.key || 'order_text', op: 'like', value: '' })">
              <el-icon><Plus /></el-icon><span>{{ t("register.condAdd") }}</span>
            </el-button>
            <span class="grow" />
            <el-button size="small" @click="clearCond">{{ t("register.condClear") }}</el-button>
            <el-button size="small" type="primary" @click="applyCond">{{ t("register.condApply") }}</el-button>
          </div>
        </el-popover>
        <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
        <el-button @click="reset">{{ t("common.reset") }}</el-button>
        <!-- 视图（2026-12-15）：本机本账户的显示偏好：显示哪些列、列宽（拖动表头边线）、紧凑行；不改「列设置」与导出 -->
        <el-popover placement="bottom-end" :width="340" trigger="click">
          <template #reference>
            <span class="view-btn">
              <el-tooltip :content="view.hidden.length ? t('register.view') + ' · ' + t('register.hiddenCols', { n: view.hidden.length }) : t('register.view')" placement="top">
                <el-button :type="view.hidden.length || view.compact ? 'primary' : 'default'" :plain="!!(view.hidden.length || view.compact)">
                  <el-icon><View /></el-icon><span v-if="view.hidden.length" class="cnt">{{ view.hidden.length }}</span>
                </el-button>
              </el-tooltip>
            </span>
          </template>
          <p class="muted help top">{{ t("register.viewHelp") }}</p>
          <div class="view-sec">{{ t("register.viewCols") }}</div>
          <el-checkbox-group :model-value="shownKeys" class="view-cols" @update:model-value="setShown">
            <el-checkbox v-for="c in allViewCols" :key="c.key" :value="c.key" :label="c.label" />
          </el-checkbox-group>
          <el-divider />
          <el-switch v-model="view.compact" :active-text="t('register.viewCompact')" @change="saveView" />
          <div class="cond-foot"><span class="grow" /><el-button size="small" @click="resetView">{{ t("register.viewReset") }}</el-button></div>
        </el-popover>
        <!-- 勾选行后：批量修改一列、复制为新行、删除（2026-12-15）；各一条提交，一次「后退」整批撤销。
             盖在筛选行上（同高），不把表格往下推：否则勾第一行时表格下移，紧接着的点击会落到别的行 -->
        <div v-if="sel.length" class="batch-bar">
          <span class="sel-n">{{ t("register.selected", { n: sel.length }) }}</span>
          <el-button size="small" type="primary" plain @click="openBatch"><el-icon><EditPen /></el-icon><span>{{ t("register.batchEdit") }}</span></el-button>
          <el-button size="small" :loading="busy === 'copy'" @click="copyRows"><el-icon><CopyDocument /></el-icon><span>{{ t("register.batchCopy") }}</span></el-button>
          <el-button size="small" type="danger" plain :loading="busy === 'del'" @click="removeRows"><el-icon><Delete /></el-icon><span>{{ t("register.batchDelete") }}</span></el-button>
          <el-button size="small" link @click="clearSel">{{ t("register.clearSel") }}</el-button>
        </div>
      </div>

      <!-- 像 xlsx 一样：列宽固定、不压缩，超出时左右滑动（所有列都随表格滑动，含末尾「操作」列）；长内容换行完整显示；双击行（单元格）修改 -->
      <div class="fill-body">
        <el-table ref="tableRef" v-loading="state.loading" :data="items" size="small" height="100%" border scrollbar-always-on class="reg-table"
          :class="{ compact: view.compact }" :empty-text="t('common.empty')" row-key="_key" :row-class-name="rowClass" :cell-class-name="editCellClass" @sort-change="onSort"
          @row-dblclick="onRowDblclick" @mousedown="onTableMouseDown" @selection-change="onSel" @header-dragend="onColResize"
          @header-contextmenu="onHeaderMenu">
          <el-table-column type="selection" width="36" align="center" :selectable="(r: Row) => !!r.id" />
          <el-table-column prop="id" :label="t('register.no')" width="72" align="left" sortable="custom">
            <template #default="{ row }">
              <span v-if="row.id" class="num">{{ row.id }}</span>
              <el-tag v-else size="small" type="warning" disable-transitions>{{ t("register.draft") }}</el-tag>
            </template>
          </el-table-column>
          <!-- 数据列：内置列与新增列按列顺序（表头列菜单可插入、移动） -->
          <el-table-column v-for="c in viewCols" :key="c.key" :prop="c.key" :column-key="c.key" :label="colLabel(c)" v-bind="colProps(c)"
            :sortable="c.sortable ? 'custom' : false" :class-name="'edit-col'">
            <!-- 列名：右键或点 ▾ 打开列菜单（插入、重命名、移动、删除列等，像 Excel 右键列标题；2026-12-15） -->
            <template #header>
              <span class="hdr" :title="t('register.hdrTip')">{{ colLabel(c) }}</span>
              <el-icon class="hdr-more" @click.stop="openHdrMenu($event, c)"><ArrowDown /></el-icon>
            </template>
            <template #default="{ row }">
              <div v-if="isEditing(row, c.key)" class="cell-edit" :data-edit="row._key + ':' + c.key" @keydown.esc.stop.prevent="cancelEdit"
                @keydown.tab.prevent="commitAndMove(row, c.key, $event.shiftKey ? -1 : 1)">
                <el-date-picker v-if="c.key === 'year_no'" v-model="edit.value" type="year" value-format="YYYY" class="w-full" :placeholder="t('register.yearPick')"
                  @change="commitEdit" />
                <el-select v-else-if="c.key === 'factory_code'" v-model="edit.value" filterable clearable class="w-full" :placeholder="t('register.factoryPick')"
                  @change="commitEdit">
                  <el-option v-for="o in factoryOptions" :key="o.code" :label="factoryLabel(o.code)" :value="o.code" />
                </el-select>
                <div v-else-if="isDateKey(c.key)" class="date-cell">
                  <el-input v-model="edit.value" maxlength="64" :placeholder="t('register.dateHint')" @keydown.enter.prevent="commitAndDown(row, c.key)" />
                  <el-date-picker class="pick" type="date" value-format="YYYY-MM-DD" :title="t('register.pickDate')" :clearable="false"
                    :model-value="isDate(edit.value) ? edit.value : ''" @update:model-value="(v: string) => { edit.value = v || ''; commitEdit(); }" />
                </div>
                <el-input v-else v-model="edit.value" type="textarea" :autosize="{ minRows: 1, maxRows: 8 }" :maxlength="maxLen(c.key)"
                  @keydown.enter.exact.prevent="commitAndDown(row, c.key)" />
              </div>
              <div v-else class="cell-view" :class="{ saving: row._saving }" :title="view.compact && cellText(row, c.key) ? cellText(row, c.key) : t('register.editTip')">{{ cellText(row, c.key) }}</div>
            </template>
          </el-table-column>
          <el-table-column v-if="shown('_created_by')" column-key="_created_by" :label="t('register.createdBy')" :width="widthOf('_created_by', 120)">
            <template #default="{ row }">{{ row.id ? who(row.created_by, row.created_name) : "" }}</template>
          </el-table-column>
          <el-table-column v-if="shown('created_at')" prop="created_at" column-key="created_at" :label="t('register.createdAt')" :width="widthOf('created_at', 160)"
            align="center" sortable="custom">
            <template #default="{ row }"><span class="num">{{ row.created_at ? fmt(row.created_at) : "" }}</span></template>
          </el-table-column>
          <el-table-column v-if="shown('_updated_by')" column-key="_updated_by" :label="t('register.updatedBy')" :width="widthOf('_updated_by', 120)">
            <template #default="{ row }">{{ row.updated_by ? who(row.updated_by, row.updated_name) : "—" }}</template>
          </el-table-column>
          <el-table-column v-if="shown('updated_at')" prop="updated_at" column-key="updated_at" :label="t('register.updatedAt')" :width="widthOf('updated_at', 160)"
            align="center" sortable="custom">
            <template #default="{ row }"><span class="num">{{ row.updated_at ? fmt(row.updated_at) : "—" }}</span></template>
          </el-table-column>
          <!-- 操作列（历史、删除）放在表格末尾、不固定（2026-12-10）：原先固定在右侧，会盖住右边几列数据 -->
          <el-table-column :label="t('common.actions')" width="130" class-name="op-col">
            <template #default="{ row }">
              <template v-if="row.id">
                <el-button link type="primary" @click="openRowHistory(row.id)">{{ t("register.rowHistory") }}</el-button>
                <el-button link type="danger" @click="remove(row)">{{ t("common.delete") }}</el-button>
              </template>
              <el-button v-else link @click="dropDraft(row)">{{ t("common.cancel") }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="foot">
        <span class="muted tip">{{ t("register.editHelp") }}</span>
        <el-pagination layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
          :current-page="state.page" :page-sizes="[20, 50, 100, 200]" @current-change="load" @size-change="onSize" />
      </div>
    </div>

    <!-- 列菜单（右键列名 / 点 ▾）：像 Excel 右键列标题。内置列不能改名、移动、删除（与「列设置」同一规则） -->
    <Teleport to="body">
      <div v-if="hm.col" class="hdr-menu" :style="{ left: hm.x + 'px', top: hm.y + 'px' }" @contextmenu.prevent>
        <div class="hm-title">
          <span>{{ colLabel(hm.col) }}</span>
          <el-tag size="small" :type="hm.col.builtin ? 'info' : 'success'" disable-transitions>{{ hm.col.builtin ? t("register.colBuiltin") : t("register.colCustom") }}</el-tag>
        </div>
        <template v-if="hm.col.sortable">
          <button class="hm-item" @click="hmSort('ascending')"><el-icon><SortUp /></el-icon>{{ t("register.sortAsc") }}</button>
          <button class="hm-item" @click="hmSort('descending')"><el-icon><SortDown /></el-icon>{{ t("register.sortDesc") }}</button>
          <div class="hm-sep" />
        </template>
        <button class="hm-item" :disabled="!insertAfter(hm.col, -1) || full" @click="insertCol(hm.col, -1)"><el-icon><Back /></el-icon>{{ t("register.colInsertLeft") }}</button>
        <button class="hm-item" :disabled="full" @click="insertCol(hm.col, 1)"><el-icon><Right /></el-icon>{{ t("register.colInsertRight") }}</button>
        <div class="hm-sep" />
        <button class="hm-item" :disabled="hm.col.builtin" @click="renameCol(hm.col)"><el-icon><EditPen /></el-icon>{{ t("register.colRename") }}</button>
        <button class="hm-item" :disabled="hm.col.builtin || !moveAfter(hm.col, -1)" @click="moveCol(hm.col, -1)"><el-icon><DArrowLeft /></el-icon>{{ t("register.colMoveLeft") }}</button>
        <button class="hm-item" :disabled="hm.col.builtin || !moveAfter(hm.col, 1)" @click="moveCol(hm.col, 1)"><el-icon><DArrowRight /></el-icon>{{ t("register.colMoveRight") }}</button>
        <button class="hm-item" :disabled="hm.col.builtin" @click="moveTo(hm.col)"><el-icon><Rank /></el-icon>{{ t("register.colMoveTo") }}</button>
        <button class="hm-item danger" :disabled="hm.col.builtin" @click="hmDelete(hm.col)"><el-icon><Delete /></el-icon>{{ t("register.colDelete") }}</button>
        <div class="hm-sep" />
        <button class="hm-item" :disabled="viewCols.length <= 1" @click="hideCol(hm.col)"><el-icon><Hide /></el-icon>{{ t("register.colHide") }}</button>
        <p v-if="hm.col.builtin" class="hm-note">{{ t("register.builtinLocked") }}</p>
        <p v-else-if="full" class="hm-note">{{ t("register.colFull", { max: colMax }) }}</p>
      </div>
    </Teleport>

    <!-- 移动到… / 修改列：列名与插在哪一列之后（列菜单「移动到…」打开；2026-12-15 起「列设置」弹窗并入表头列菜单） -->
    <el-dialog v-model="colForm.visible" :title="t('register.colEditTitle')" width="440px"
      :close-on-click-modal="false" append-to-body destroy-on-close>
      <el-form label-position="top" @submit.prevent>
        <el-form-item :label="t('register.colLabel')" required>
          <el-input v-model="colForm.label" :maxlength="colLabelMax" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('register.colAfter')" required>
          <el-select v-model="colForm.after" filterable class="w-full">
            <el-option v-for="c in afterOptions" :key="c.key" :label="colLabel(c)" :value="c.key" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="colForm.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="colForm.saving" :disabled="!colForm.label.trim() || !colForm.after" @click="saveCol">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>

    <!-- 提交记录与发布版本 -->
    <el-dialog v-model="hist.visible" :title="t('register.historyTitle')" width="1040px" destroy-on-close>
      <p class="muted help top">{{ t("register.historyHelp") }}</p>
      <el-tabs v-model="hist.tab" @tab-change="onHistTab">
        <el-tab-pane :label="t('register.tabCommits')" name="commits">
          <div class="cols-bar">
            <span />
            <el-button type="primary" size="small" @click="openRelease"><el-icon><Flag /></el-icon><span>{{ t("register.release") }}</span></el-button>
          </div>
          <el-table v-loading="hist.loading" :data="hist.items" size="small" border max-height="440" row-key="id" :empty-text="t('common.empty')">
            <el-table-column :label="t('register.commitNo')" width="88" align="left">
              <template #default="{ row }">
                <span class="num">#{{ row.id }}</span>
                <div v-for="n in row.releases" :key="n"><el-tag size="small" type="warning" disable-transitions>{{ n }}</el-tag></div>
              </template>
            </el-table-column>
            <el-table-column :label="t('register.commitKind')" width="96">
              <template #default="{ row }">
                <el-tag size="small" :type="kindTag(row.kind)" disable-transitions>{{ t(`register.kind.${row.kind}`) }}</el-tag>
                <div v-if="row.undone_by" class="muted small">{{ t("register.commitUndone") }} #{{ row.undone_by }}</div>
              </template>
            </el-table-column>
            <el-table-column prop="summary" :label="t('register.commitSummary')" min-width="320" show-overflow-tooltip>
              <template #default="{ row }"><span :class="{ struck: row.undone_by }">{{ row.summary }}</span></template>
            </el-table-column>
            <el-table-column prop="n_changes" :label="t('register.commitChanges')" width="70" align="right" />
            <el-table-column :label="t('register.commitBy')" width="140" show-overflow-tooltip>
              <template #default="{ row }">{{ who(row.created_by, row.created_name) }}</template>
            </el-table-column>
            <el-table-column :label="t('register.commitAt')" width="170" align="center">
              <template #default="{ row }"><span class="num nowrap">{{ fmt(row.created_at) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('common.actions')" width="190" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openCommit(row.id)">{{ t("register.commitView") }}</el-button>
                <el-button v-if="revertible(row)" link type="warning" @click="revert(row)">{{ t("register.commitRevert") }}</el-button>
                <el-button link type="danger" @click="rollback(row.id, t('register.rollbackTargetCommit', { id: row.id }))">{{ t("register.rollbackHere") }}</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div class="foot">
            <span />
            <el-pagination layout="total, prev, pager, next" :total="hist.total" :page-size="hist.pageSize" :current-page="hist.page" @current-change="loadHistory" />
          </div>
        </el-tab-pane>
        <el-tab-pane :label="t('register.tabReleases')" name="releases">
          <div class="cols-bar">
            <span />
            <el-button type="primary" size="small" @click="openRelease"><el-icon><Flag /></el-icon><span>{{ t("register.release") }}</span></el-button>
          </div>
          <el-table v-loading="hist.loading" :data="hist.releases" size="small" border max-height="440" row-key="id" :empty-text="t('common.empty')">
            <el-table-column prop="name" :label="t('register.releaseName')" min-width="180" show-overflow-tooltip />
            <el-table-column prop="note" :label="t('register.releaseNote')" min-width="200" show-overflow-tooltip />
            <el-table-column :label="t('register.releaseAt')" width="100" align="left">
              <template #default="{ row }"><span class="num">#{{ row.commit_id }}</span></template>
            </el-table-column>
            <el-table-column :label="t('register.commitBy')" width="140" show-overflow-tooltip>
              <template #default="{ row }">{{ who(row.created_by, row.created_name) }}</template>
            </el-table-column>
            <el-table-column :label="t('register.commitAt')" width="170" align="center">
              <template #default="{ row }"><span class="num nowrap">{{ fmt(row.created_at) }}</span></template>
            </el-table-column>
            <el-table-column :label="t('common.actions')" width="110" fixed="right">
              <template #default="{ row }">
                <el-button link type="danger" @click="rollback(row.commit_id, t('register.rollbackTargetRelease', { name: row.name }))">{{ t("register.rollbackHere") }}</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-dialog>

    <!-- 发布版本 -->
    <el-dialog v-model="rel.visible" :title="t('register.releaseTitle')" width="440px" :close-on-click-modal="false" append-to-body destroy-on-close>
      <p class="muted help top">{{ t("register.releaseHint", { id: hd.head }) }}</p>
      <el-form label-position="top" @submit.prevent>
        <el-form-item :label="t('register.releaseName')" required>
          <el-input v-model="rel.name" maxlength="64" show-word-limit />
        </el-form-item>
        <el-form-item :label="t('register.releaseNote')">
          <el-input v-model="rel.note" type="textarea" :rows="2" maxlength="500" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rel.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="rel.saving" :disabled="!rel.name.trim()" @click="saveRelease">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>

    <!-- 一条提交的改动 -->
    <el-dialog v-model="detail.visible" :title="t('register.detailTitle', { id: detail.id })" width="860px" append-to-body destroy-on-close>
      <p v-if="detail.truncated" class="muted help top">{{ t("register.detailTruncated", { n: detail.items.length }) }}</p>
      <el-table v-loading="detail.loading" :data="detail.items" size="small" border max-height="480" :empty-text="t('common.empty')">
        <el-table-column :label="t('register.colLabel')" width="140">
          <template #default="{ row }">{{ entityName(row) }}</template>
        </el-table-column>
        <el-table-column :label="t('register.before') + ' → ' + t('register.after')" min-width="560">
          <template #default="{ row }">
            <div v-for="(d, i) in diffLines(row.entity, row.before, row.after, detail.labels)" :key="i" class="diff-line">{{ d }}</div>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <!-- 单行历史 -->
    <el-dialog v-model="rh.visible" :title="t('register.rowHistoryTitle', { id: rh.rowId })" width="900px" append-to-body destroy-on-close>
      <p v-if="!rh.loading && !rh.items.length" class="muted help top">{{ t("register.rowHistoryEmpty") }}</p>
      <el-table v-loading="rh.loading" :data="rh.items" size="small" border max-height="480" row-key="id" :empty-text="t('common.empty')">
        <el-table-column :label="t('register.commitNo')" width="80" align="left">
          <template #default="{ row }"><span class="num">#{{ row.commit_id }}</span></template>
        </el-table-column>
        <el-table-column :label="t('register.commitKind')" width="96">
          <template #default="{ row }"><el-tag size="small" :type="kindTag(row.commit.kind)" disable-transitions>{{ t(`register.kind.${row.commit.kind}`) }}</el-tag></template>
        </el-table-column>
        <el-table-column :label="t('register.before') + ' → ' + t('register.after')" min-width="380">
          <template #default="{ row }">
            <div v-for="(d, i) in diffLines('row', row.before, row.after, rh.labels)" :key="i" class="diff-line">{{ d }}</div>
          </template>
        </el-table-column>
        <el-table-column :label="t('register.commitBy')" width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ who(row.commit.created_by, row.commit.created_name) }}</template>
        </el-table-column>
        <el-table-column :label="t('register.commitAt')" width="170" align="center">
          <template #default="{ row }"><span class="num nowrap">{{ fmt(row.commit.created_at) }}</span></template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="120" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.after" link type="primary" @click="restoreRow(row.commit_id)">{{ t("register.restoreHere") }}</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <!-- 批量修改一列（2026-12-15） -->
    <el-dialog v-model="bat.visible" :title="t('register.batchEditTitle', { n: sel.length })" width="480px" :close-on-click-modal="false" destroy-on-close>
      <p class="muted help top">{{ t("register.batchHint") }}</p>
      <el-form label-position="top" @submit.prevent>
        <el-form-item :label="t('register.batchCol')" required>
          <el-select v-model="bat.key" filterable class="w-full" @change="bat.value = ''">
            <el-option v-for="c in cols" :key="c.key" :label="colLabel(c)" :value="c.key" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('register.batchValue')">
          <el-date-picker v-if="bat.key === 'year_no'" v-model="bat.value" type="year" value-format="YYYY" class="w-full" clearable />
          <el-select v-else-if="bat.key === 'factory_code'" v-model="bat.value" filterable clearable class="w-full" :placeholder="t('register.factoryPick')">
            <el-option v-for="o in opts.factories.filter((x) => x.enabled)" :key="o.code" :label="factoryLabel(o.code)" :value="o.code" />
          </el-select>
          <div v-else-if="isDateKey(bat.key)" class="date-cell">
            <el-input v-model="bat.value" maxlength="64" clearable :placeholder="t('register.dateHint')" />
            <el-date-picker class="pick" type="date" value-format="YYYY-MM-DD" :clearable="false" :model-value="isDate(bat.value) ? bat.value : ''"
              @update:model-value="(v: string) => (bat.value = v || '')" />
          </div>
          <el-input v-else v-model="bat.value" type="textarea" :autosize="{ minRows: 1, maxRows: 6 }" :maxlength="maxLen(bat.key)" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="bat.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="bat.saving" :disabled="!bat.key" @click="saveBatch">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>

    <!-- 从 Excel 粘贴多行（2026-12-15）：预览核对后一次新增 -->
    <el-dialog v-model="pst.visible" :title="t('register.pasteTitle')" width="1100px" :close-on-click-modal="false" destroy-on-close>
      <p class="muted help top">{{ t("register.pasteHint") }}</p>
      <el-input v-model="pst.text" type="textarea" :rows="4" :placeholder="t('register.pasteBox')" class="paste-box" />
      <div class="paste-opts">
        <el-checkbox v-model="pst.header">{{ t("register.pasteHeader") }}</el-checkbox>
        <template v-if="!pst.header">
          <el-tooltip :content="t('register.pasteStartTip')" placement="top">
            <span class="muted">{{ t("register.pasteStart") }}</span>
          </el-tooltip>
          <el-select v-model="pst.start" filterable size="small" class="w-start">
            <el-option v-for="c in viewCols" :key="c.key" :label="colLabel(c)" :value="c.key" />
          </el-select>
        </template>
        <el-checkbox v-model="pst.fillYear">{{ t("register.pasteYear", { year: thisYear }) }}</el-checkbox>
        <el-checkbox v-if="defaultFactory" v-model="pst.fillFactory">{{ t("register.pasteFactory", { name: factoryLabel(defaultFactory) }) }}</el-checkbox>
      </div>
      <template v-if="parsed.rows.length">
        <div class="paste-stat">
          <span>{{ t("register.pasteRows", { n: parsed.rows.length }) }}</span>
          <span v-if="parsed.bad" class="bad">{{ t("register.pasteBad", { n: parsed.bad }) }}</span>
          <span v-if="parsed.rows.length > PASTE_MAX" class="bad">{{ t("register.pasteMax", { max: PASTE_MAX }) }}</span>
          <span v-if="parsed.ignored.length" class="muted">{{ t("register.pasteIgnored", { cols: parsed.ignored.join("、") }) }}</span>
          <span v-if="parsed.rows.length > PREVIEW_MAX" class="muted">{{ t("register.pasteMore", { n: PREVIEW_MAX }) }}</span>
        </div>
        <el-table :data="parsed.rows.slice(0, PREVIEW_MAX)" size="small" border max-height="340" :row-class-name="({ row }: any) => (row.errors.length ? 'bad-row' : '')">
          <el-table-column type="index" label="#" width="48" />
          <el-table-column v-for="c in parsed.cols" :key="c.key" :label="colLabel(c)" :min-width="c.key === 'factory_code' ? 160 : 110">
            <template #default="{ row }">
              <span class="pv">{{ c.key === "factory_code" ? factoryLabel(row.body.factory_code) : row.show[c.key] }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('register.pasteProblem')" min-width="180">
            <template #default="{ row }"><span class="bad">{{ row.errors.join("；") }}</span></template>
          </el-table-column>
        </el-table>
      </template>
      <template #footer>
        <el-button @click="pst.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="pst.saving" :disabled="!parsed.rows.length || !!parsed.bad || parsed.rows.length > PASTE_MAX" @click="savePaste">
          {{ t("register.pasteRun", { n: parsed.rows.length }) }}
        </el-button>
      </template>
    </el-dialog>

    <!-- 导入 -->
    <el-dialog v-model="imp.visible" :title="t('register.importTitle')" width="640px" :close-on-click-modal="false" destroy-on-close>
      <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :on-change="onPick">
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div>{{ imp.file ? imp.file.name : t("register.importDrop") }}</div>
      </el-upload>
      <el-alert v-if="imp.problems.length" class="imp-bad" type="error" show-icon :closable="false" :title="t('register.importProblems')">
        <div v-for="(x, i) in imp.problems" :key="i">{{ x }}</div>
      </el-alert>
      <p class="muted help">{{ t("register.importHelp") }}</p>
      <template #footer>
        <el-button @click="imp.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="imp.running" :disabled="!imp.file || !!imp.problems.length" @click="runImport">{{ t("register.importRun") }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/**
 * SN号登记（原登记表，登记管理）：所有账户都可查看、新增、修改、删除、导入、导出，不按授权组织过滤；每行记创建 / 最后修改的人和时间。
 * 2026-12-10：像 xlsx 一样在表上直接修改（双击行 / 单元格，回车 / 点别处保存，Esc 取消，Tab 到下一格），不用弹窗；
 * 改为双击（2026-12-10）：单击只看、选文字，免得误点就进入修改；「操作」列（历史、删除）放表格末尾不固定，不遮挡数据；
 * 列宽固定不压缩、左右滑动，长内容换行完整显示；「新增」在表头插入一行新行；默认按修改时间从新到旧；
 * 筛选：年度（默认当年）、生产组织（默认本账户的授权组织）、关键字、交期；线别筛选框 2026-12-15 移除（用「按列筛选」）。
 * 2026-12-15 灵活使用（原有的数据规则、版本校验、提交记录、操作日志都不变）：
 * - 按列筛选：任意一列（含新增列）包含 / 等于 / 为空 / 不为空，几条为「且」，导出同样按它（接口参数 cond）；
 * - 视图：显示哪些列、列宽（拖动表头边线）、紧凑行，存本机（按账户），不改「列设置」、不影响导出和其他人；
 * - 勾选行批量修改一列、复制为新行、删除：各一条提交，一次「后退」整批撤销；操作日志仍逐行记；
 * - 从 Excel 粘贴多行新增（「新增」下拉，或在表格上直接 Ctrl+V）：预览核对后一次新增；
 * - 键盘：回车保存并到下一行同一列（像 Excel），Tab 到行尾接下一行第一格；
 * - 列菜单：右键列名（或点 ▾）在表上直接插入、重命名、左移 / 右移、移动到…、删除列，以及隐藏、排序（用原「列设置」同一组接口和规则；
 *   「列设置」按钮与弹窗去掉）。
 */
import { computed, nextTick, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type TableInstance, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { downloadWithToken } from "@/utils/download";
import { translateApiError } from "@/i18n";
import { useAuthStore } from "@/stores/auth";
import PageHead from "@/components/PageHead.vue";

type Row = {
  id: number; order_text: string; year_no: number | null; factory_code: string | null; label_text: string; line_text: string; description: string;
  due_text: string; qc_sent_text: string; qc_ok_text: string; follow_text: string; remark: string; ver: number;
  /** 新增列的值：c<列 id> → 文字 */
  ext: Record<string, string>;
  created_by: string; created_name: string; created_at: string; updated_by: string | null; updated_name: string | null; updated_at: string | null;
  /** 页面用：表格行键（新行没有 id）、是否正在保存 */
  _key: string; _saving?: boolean;
};
const TEXT_KEYS = ["order_text", "label_text", "line_text", "description", "due_text", "qc_sent_text", "qc_ok_text", "follow_text", "remark"] as const;
type TextKey = (typeof TEXT_KEYS)[number];
const DATE_KEYS: readonly string[] = ["due_text", "qc_sent_text", "qc_ok_text", "follow_text"];
/** 各文字列的长度上限（与后端相同）；新增列 500 */
const MAX_LEN: Record<string, number> = {
  order_text: 500, label_text: 500, line_text: 255, description: 500, due_text: 64, qc_sent_text: 64, qc_ok_text: 64, follow_text: 64, remark: 500,
};
/** 数据列：内置列（key 为字段名）或表头上新增的列（key 为 c<id>），按后端给的顺序 */
type Col = { key: string; label: string; builtin: boolean; sortable: boolean; id?: number; after_key?: string; ver?: number };
const BUILTIN_I18N: Record<string, string> = {
  order_text: "register.order", year_no: "register.year", factory_code: "register.factory", label_text: "register.label", line_text: "register.line",
  description: "register.description", due_text: "register.due", qc_sent_text: "register.qcSent",
  qc_ok_text: "register.qcOk", follow_text: "register.follow", remark: "register.remark",
};
/** 列宽固定（不随窗口压缩，合计超出时左右滑动）；内容超出列宽时换行完整显示。新增列 160。
 * 对齐（2026-12-10）：序号、文字居左，时间类（年度、交期 / 发品质 / 品质OK / 跟单、创建 / 修改时间）居中。
 * 序号、订单不固定（2026-12-10）：和其他列一样随表格左右滑动；「操作」列也不固定（2026-12-10），放在表格末尾 */
const BUILTIN_PROPS: Record<string, Record<string, unknown>> = {
  order_text: { width: 240 }, label_text: { width: 200 }, line_text: { width: 130 }, description: { width: 200 },
  due_text: { width: 116, align: "center" }, qc_sent_text: { width: 116, align: "center" }, qc_ok_text: { width: 116, align: "center" },
  follow_text: { width: 116, align: "center" }, year_no: { width: 90, align: "center" }, factory_code: { width: 190 }, remark: { width: 220 },
};
type Factory = { code: string; name: string; enabled: boolean };

const { t } = useI18n();
const { fmt } = useTime();
const auth = useAuthStore();
const thisYear = new Date().getFullYear();
/** 默认筛选：当年、本账户的授权组织（系统管理员不限组织） */
const defaults = () => ({ year: thisYear as number | null, factories: [...auth.scopeFactories], keyword: "" });
const f = reactive(defaults());
const due = ref<[string, string] | null>(null);
const exporting = ref(false);
/** 排序：后端排序（跨页），prop 为空 = 默认按最后修改时间从新到旧；导出按同样的顺序 */
const sort = reactive<{ prop: string; dir: "asc" | "desc" }>({ prop: "", dir: "desc" });

const params = () => ({
  year: f.year ?? undefined, factory: f.factories.join(",") || undefined, keyword: f.keyword.trim(),
  due_from: due.value?.[0], due_to: due.value?.[1],
  sort: sort.prop || undefined, dir: sort.prop ? sort.dir : undefined,
  cond: conds.value.length ? JSON.stringify(conds.value) : undefined,
});
const { items, state, load: loadPage, onSize } = usePaged<Row>(async (q) => {
  const r = await api.registerList({ ...params(), ...q });
  return { ...r, items: r.items.map((x: Row) => ({ ...x, _key: `r${x.id}` })) };
}, 50);
/** 重新读列表：正在改的单元格、没保存的新行、勾选都放弃 */
function load(page?: number) {
  edit.key = "";
  clearSel();
  return loadPage(page);
}

// ---------------- 下拉选项：年度、生产组织
const opts = reactive<{ years: number[]; factories: Factory[] }>({ years: [], factories: [] });
const yearOptions = computed(() => [...new Set([thisYear, ...opts.years, ...(f.year ? [f.year] : [])])].sort((a, b) => b - a));
const factoryNames = computed(() => Object.fromEntries(opts.factories.map((o) => [o.code, o.name])));
/** 启用的组织；已填在行上、已停用的组织也列出，免得显示成编码 */
const factoryOptions = computed(() => opts.factories.filter((o) => o.enabled || f.factories.includes(o.code) || o.code === edit.value));
const factoryLabel = (code?: string | null) => {
  if (!code) return "";
  const name = factoryNames.value[code];
  return name && name !== code ? `${name}（${code}）` : code;
};

async function loadOptions() {
  try {
    Object.assign(opts, await api.registerOptions());
  } catch {
    /* 错误已提示 */
  }
}

const who = (no?: string | null, name?: string | null) => [no, name].filter(Boolean).join(" ");
const isDate = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v || "");
const isDateKey = (k: string) => DATE_KEYS.includes(k);
const maxLen = (k: string) => MAX_LEN[k] ?? 500;

function onSort({ prop, order }: { prop: string; order: "ascending" | "descending" | null }) {
  sort.prop = order ? prop : "";
  sort.dir = order === "ascending" ? "asc" : "desc";
  load(1);
}

function reset() {
  Object.assign(f, defaults());
  due.value = null;
  conds.value = [];
  load(1);
}

// ---------------- 按列筛选（2026-12-15）：几条之间为「且」；「包含 / 等于」没填值的不算
type Cond = { key: string; op: "like" | "eq" | "empty" | "filled"; value: string };
const COND_OPS = ["like", "eq", "empty", "filled"] as const;
const conds = ref<Cond[]>([]);
const condDraft = ref<Cond[]>([]);
const condPop = ref(false);

function openCond() {
  condDraft.value = conds.value.length ? conds.value.map((c) => ({ ...c })) : [{ key: cols.value[0]?.key || "order_text", op: "like", value: "" }];
}

function applyCond() {
  conds.value = condDraft.value
    .filter((c) => c.key && (c.op === "empty" || c.op === "filled" || (c.value || "").trim()))
    .map((c) => ({ key: c.key, op: c.op, value: c.op === "empty" || c.op === "filled" ? "" : (c.value || "").trim() }));
  condPop.value = false;
  load(1);
}

function clearCond() {
  condDraft.value = [];
  if (conds.value.length) applyCond();
}

// ---------------- 视图（2026-12-15）：显示哪些列、列宽、紧凑行；存本机 localStorage（按账户），不影响别人和导出
/** 创建 / 修改人、时间这四列也可隐藏（键不与数据列重复） */
const META_COLS = [
  { key: "_created_by", i18n: "register.createdBy" }, { key: "created_at", i18n: "register.createdAt" },
  { key: "_updated_by", i18n: "register.updatedBy" }, { key: "updated_at", i18n: "register.updatedAt" },
];
type View = { hidden: string[]; widths: Record<string, number>; compact: boolean };
const viewKey = computed(() => `sn.register.view.${auth.profile?.emp_no || "-"}`);
const view = reactive<View>({ hidden: [], widths: {}, compact: false });

function loadView() {
  try {
    const v = JSON.parse(localStorage.getItem(viewKey.value) || "{}");
    Object.assign(view, {
      hidden: Array.isArray(v.hidden) ? v.hidden.filter((x: unknown) => typeof x === "string") : [],
      widths: v.widths && typeof v.widths === "object" ? v.widths : {},
      compact: !!v.compact,
    });
  } catch {
    Object.assign(view, { hidden: [], widths: {}, compact: false });
  }
}
function saveView() {
  try {
    localStorage.setItem(viewKey.value, JSON.stringify(view));
  } catch {
    /* 浏览器不让存：只在本次生效 */
  }
}
function resetView() {
  Object.assign(view, { hidden: [], widths: {}, compact: false });
  saveView();
}
const shown = (key: string) => !view.hidden.includes(key);
/** 显示的数据列（按列顺序，去掉隐藏的） */
const viewCols = computed(() => cols.value.filter((c) => shown(c.key)));
const allViewCols = computed(() => [
  ...cols.value.map((c) => ({ key: c.key, label: colLabel(c) })),
  ...META_COLS.map((c) => ({ key: c.key, label: t(c.i18n) })),
]);
const shownKeys = computed(() => allViewCols.value.map((c) => c.key).filter(shown));
function setShown(keys: (string | number)[]) {
  const on = new Set(keys.map(String));
  // 至少留一个数据列（双击修改要有地方落）
  if (!cols.value.some((c) => on.has(c.key))) return;
  view.hidden = allViewCols.value.map((c) => c.key).filter((k) => !on.has(k));
  saveView();
}
const widthOf = (key: string, def: number) => view.widths[key] || def;
function onColResize(width: number, _old: number, column: { columnKey?: string; property?: string }) {
  const key = column.columnKey || column.property;
  if (!key || key === "id") return;
  view.widths[key] = Math.max(48, Math.round(width));
  saveView();
}

// ---------------- 列（内置列 + 新增列）
const cols = ref<Col[]>([]);
const colMax = ref(20);
const colLabelMax = ref(32);
const customCols = computed(() => cols.value.filter((c) => !c.builtin));
const lastKey = computed(() => cols.value[cols.value.length - 1]?.key || "remark");
const colLabel = (c: Col) => (c.builtin && BUILTIN_I18N[c.key] ? t(BUILTIN_I18N[c.key]) : c.label);
const colProps = (c: Col) => {
  const p = BUILTIN_PROPS[c.key] || { width: 160 };
  return view.widths[c.key] ? { ...p, width: view.widths[c.key] } : p;
};

/** 单元格里的值（编辑用的文字）：年度为 yyyy，生产组织为编码，新增列取 ext */
function rawOf(row: Row, key: string): string {
  if (key === "year_no") return row.year_no == null ? "" : String(row.year_no);
  if (key === "factory_code") return row.factory_code || "";
  if (key in BUILTIN_I18N) return ((row as unknown as Record<string, string>)[key]) ?? "";
  return row.ext?.[key] ?? "";
}
/** 单元格显示的文字：生产组织显示「名称（编码）」 */
const cellText = (row: Row, key: string) => (key === "factory_code" ? factoryLabel(row.factory_code) : rawOf(row, key));

function applyCols(r: { items: Col[]; max: number; label_max: number }) {
  cols.value = r.items;
  colMax.value = r.max;
  colLabelMax.value = r.label_max;
  // 正按某个新增列排序、该列已被删除：回到默认顺序
  if (sort.prop.startsWith("c") && !r.items.some((c) => c.key === sort.prop)) sort.prop = "";
}

async function loadCols() {
  applyCols(await api.registerColumns());
}

// ---------------- 在表上直接修改（像 xlsx）
/** 正在改的单元格：key = 行键:列键；value 为编辑中的文字 */
const edit = reactive<{ key: string; row: Row | null; col: string; value: string }>({ key: "", row: null, col: "", value: "" });
const isEditing = (row: Row, col: string) => edit.key === `${row._key}:${col}`;
/** 正在改的单元格整格标记 is-editing：整个格子就是填写框（像 Excel 选中格的粗框），不再在格子里出现一个圆角小框（2026-12-15） */
const editCellClass = ({ row, column }: { row: Row; column: { columnKey?: string } }) =>
  column.columnKey && isEditing(row, column.columnKey) ? "is-editing" : "";
let draftSeq = 0;

function startEdit(row: Row, col: string) {
  if (row._saving || isEditing(row, col)) return;
  if (edit.key) commitEdit();
  Object.assign(edit, { key: `${row._key}:${col}`, row, col, value: rawOf(row, col) });
  focusEditor();
}

function focusEditor() {
  nextTick(() => {
    const box = document.querySelector<HTMLElement>(`[data-edit="${edit.key}"]`);
    // 下拉（生产组织）一点开就展开；其他（文字、年度、日期）聚焦输入框，年度选择框聚焦即展开
    const select = box?.querySelector<HTMLElement>(".el-select__wrapper");
    if (select) select.click();
    else box?.querySelector<HTMLElement>("textarea, input")?.focus();
  });
}

function cancelEdit() {
  edit.key = "";
}

/** 一行的完整内容（保存时整行提交，带读到的版本 ver） */
function bodyOf(row: Row, col: string, value: string) {
  const v = (k: string) => (k === col ? value : rawOf(row, k)).trim();
  return {
    ...Object.fromEntries(TEXT_KEYS.map((k: TextKey) => [k, v(k)])),
    year_no: v("year_no") || null,
    factory_code: v("factory_code") || null,
    ext: Object.fromEntries(customCols.value.map((c) => [c.key, v(c.key)])),
  };
}

/** 同一行的保存排队进行（后一次要用前一次保存后的版本） */
const chains = new Map<string, Promise<unknown>>();

/** 保存正在改的单元格：值没变不保存；新行第一次保存时新建 */
function commitEdit() {
  if (!edit.key || !edit.row) return;
  const row = edit.row, col = edit.col, value = edit.value ?? "";
  edit.key = "";
  if (value.trim() === rawOf(row, col).trim()) return;
  const prev = chains.get(row._key) || Promise.resolve();
  const next = prev.then(() => saveCell(row, col, value)).catch(() => undefined);
  chains.set(row._key, next);
}

async function saveCell(row: Row, col: string, value: string) {
  row._saving = true;
  try {
    const body = bodyOf(row, col, value);
    const saved: Row = row.id ? await api.registerUpdate(row.id, { ...body, ver: row.ver }) : await api.registerCreate(body);
    Object.assign(row, saved, { _saving: false });
    loadHead();
    if (col === "year_no" && saved.year_no && !opts.years.includes(saved.year_no)) opts.years.push(saved.year_no);
  } catch (e: any) {
    row._saving = false;
    // 错误已由 http 拦截器提示。别人先改了 / 已删除：刷新；其他（如超长）回到这一格继续改
    const code = e?.response?.data?.code || e?.code;
    if (code === "REPORT_REGISTER_CHANGED" || code === "REPORT_REGISTER_NOT_FOUND") load(state.page);
    else if (!edit.key) {
      Object.assign(edit, { key: `${row._key}:${col}`, row, col, value });
      focusEditor();
    }
  }
}

/** 双击行修改：双击数据列的单元格改这一格；双击序号、创建 / 修改人和时间等不可改的列，从第一个显示的数据列开始改；
 * 双击「操作」列（历史、删除按钮）、勾选框列不进入修改 */
function onRowDblclick(row: Row, column: { property?: string } | undefined, e?: MouseEvent) {
  const el = e?.target as HTMLElement | null;
  if (el?.closest(".op-col, button, .el-table-column--selection, .el-checkbox")) return;
  const prop = column?.property || "";
  const col = viewCols.value.some((c) => c.key === prop) ? prop : viewCols.value[0]?.key;
  if (!col) return;
  startEdit(row, col);
}

/** 双击时浏览器会选中一段文字：在正在改的格子以外，第二下按下不选文字（单击、拖选文字照常） */
function onTableMouseDown(e: MouseEvent) {
  if (e.detail > 1 && !(e.target as HTMLElement | null)?.closest(".cell-edit")) e.preventDefault();
}

/** Tab / Shift+Tab：保存并改同一行的下一 / 上一格（只走显示的列）；到行尾接下一行第一格、行首接上一行最后一格 */
function commitAndMove(row: Row, col: string, step: number) {
  const keys = viewCols.value.map((c) => c.key);
  const next = keys[keys.indexOf(col) + step];
  commitEdit();
  if (next) return startEdit(row, next);
  const other = items.value[items.value.indexOf(row) + step];
  if (other) startEdit(other, step > 0 ? keys[0] : keys[keys.length - 1]);
}

/** 回车：保存并改下一行的同一列（像 Excel）；最后一行只保存 */
function commitAndDown(row: Row, col: string) {
  commitEdit();
  const next = items.value[items.value.indexOf(row) + 1];
  if (next) startEdit(next, col);
}

/** 点在正在改的单元格和下拉框以外：保存。点在这一格的空白边上（整格都是填写框）：不保存、也不让输入框失去焦点 */
function onDocDown(e: MouseEvent) {
  if (!edit.key) return;
  const el = e.target as HTMLElement | null;
  if (el?.closest(`[data-edit="${edit.key}"]`) || el?.closest(".el-popper")) return;
  if (el?.closest("td.is-editing")) return e.preventDefault();
  commitEdit();
}

/** 新增行默认的生产组织：筛选里唯一的组织，或本账户唯一的授权组织 */
const defaultFactory = computed(() => (f.factories.length === 1 ? f.factories[0] : auth.boundFactory || ""));

/** 新增：在表头插入一行新行（年度默认当年，生产组织默认筛选里唯一的组织或本账户唯一的授权组织），从「订单」开始填 */
function addRow() {
  if (edit.key) commitEdit();
  const fac = defaultFactory.value || null;
  const row: Row = {
    id: 0, order_text: "", year_no: thisYear, factory_code: fac, label_text: "", line_text: "", description: "", due_text: "", qc_sent_text: "",
    qc_ok_text: "", follow_text: "", remark: "", ver: 0, ext: {}, created_by: "", created_name: "", created_at: "",
    updated_by: null, updated_name: null, updated_at: null, _key: `n${++draftSeq}`,
  };
  items.value = [row, ...items.value];
  startEdit(row, viewCols.value[0]?.key || "order_text");
}

function dropDraft(row: Row) {
  if (edit.row === row) edit.key = "";
  items.value = items.value.filter((x) => x !== row);
}

const rowClass = ({ row }: { row: Row }) => (row.id ? "" : "draft-row");

async function remove(row: Row) {
  try {
    await ElMessageBox.confirm(t("register.deleteConfirm", { order: row.order_text }), t("common.delete"), { type: "warning" });
  } catch {
    return;
  }
  try {
    await api.registerDelete(row.id);
  } catch {
    load(state.page);
    return;
  }
  ElMessage.success(t("register.deleted"));
  load(items.value.length === 1 && state.page > 1 ? state.page - 1 : state.page);
  loadHead();
}

// ---------------- 列菜单：在表头上直接插入、重命名、移动、删除列（2026-12-15）。用「列设置」同一组接口，规则不变：
// 新增列插在某一列之后、最多 colMax 列；内置列不能改名、移动、删除；每次改动记一条提交和操作日志，可「后退」
const hm = reactive<{ col: Col | null; x: number; y: number }>({ col: null, x: 0, y: 0 });
/** 菜单打开的时刻：刚打开时表头为对齐被点的列会滚动一下（晚一帧到），这时不因滚动关菜单 */
let hmOpenedAt = 0;
const full = computed(() => customCols.value.length >= colMax.value);

function openHdrMenu(e: MouseEvent, c: Col) {
  if (edit.key) commitEdit();
  const menuH = 380, menuW = 220;
  Object.assign(hm, { col: c, x: Math.min(e.clientX, window.innerWidth - menuW - 8), y: Math.min(e.clientY + 4, window.innerHeight - menuH - 8) });
  hmOpenedAt = Date.now();
}
function onHeaderMenu(column: { property?: string; columnKey?: string }, e: MouseEvent) {
  const c = cols.value.find((x) => x.key === (column.columnKey || column.property));
  if (!c) return; // 序号、创建 / 修改人和时间、操作列：用浏览器默认菜单
  e.preventDefault();
  openHdrMenu(e, c);
}
const closeHdrMenu = () => (hm.col = null);
const onMenuScroll = () => hm.col && Date.now() - hmOpenedAt > 300 && closeHdrMenu();
function onMenuOutside(e: Event) {
  if (hm.col && !(e.target as HTMLElement | null)?.closest?.(".hdr-menu, .hdr-more")) closeHdrMenu();
}
const onMenuKey = (e: KeyboardEvent) => e.key === "Escape" && closeHdrMenu();

/** 插入新列时的 after_key：右侧 = 本列之后；左侧 = 完整列顺序里的前一列之后（第一列左侧不能插） */
function insertAfter(c: Col, side: -1 | 1): string | null {
  if (side === 1) return c.key;
  const i = cols.value.findIndex((x) => x.key === c.key);
  return i > 0 ? cols.value[i - 1].key : null;
}
/** 新增列左移 / 右移一格（按显示的列）：右移 = 插到右边那一列之后；左移 = 插到左边那一列的前一列之后（不能移到第一列之前） */
function moveAfter(c: Col, step: -1 | 1): string | null {
  const vis = viewCols.value;
  const vi = vis.findIndex((x) => x.key === c.key);
  const nb = vis[vi + step];
  if (!nb) return null;
  if (step === 1) return nb.key;
  const pi = cols.value.findIndex((x) => x.key === nb.key);
  return pi > 0 ? cols.value[pi - 1].key : null;
}

async function askLabel(title: string, value = "") {
  try {
    const r = await ElMessageBox.prompt(t("register.colLabel"), title, {
      inputValue: value,
      inputPlaceholder: t("register.colLabel"),
      inputValidator: (v: string) => (!!v?.trim() && v.trim().length <= colLabelMax.value) || t("register.colLabelRule", { max: colLabelMax.value }),
      closeOnClickModal: false,
    });
    return (r as { value: string }).value.trim();
  } catch {
    return null;
  }
}

async function colChange(fn: () => Promise<{ items: Col[]; max: number; label_max: number }>, done: string) {
  try {
    const r = await fn();
    ElMessage.success(done);
    await afterColChange(r);
  } catch {
    /* 错误已提示（重名、别人先改了等）；刷新列 */
    loadCols().catch(() => undefined);
  }
}

async function insertCol(c: Col, side: -1 | 1) {
  closeHdrMenu();
  const after = insertAfter(c, side);
  if (!after) return;
  const label = await askLabel(t(side < 0 ? "register.colInsertLeftTitle" : "register.colInsertRightTitle", { label: colLabel(c) }));
  if (label) await colChange(() => api.registerColCreate({ label, after_key: after }), t("common.saved"));
}

async function renameCol(c: Col) {
  closeHdrMenu();
  const label = await askLabel(t("register.colRenameTitle", { label: c.label }), c.label);
  if (label && label !== c.label) await colChange(() => api.registerColUpdate(c.id!, { label, after_key: c.after_key, ver: c.ver }), t("common.saved"));
}

async function moveCol(c: Col, step: -1 | 1) {
  closeHdrMenu();
  const after = moveAfter(c, step);
  if (after) await colChange(() => api.registerColUpdate(c.id!, { label: c.label, after_key: after, ver: c.ver }), t("common.saved"));
}

/** 移动到…：一次移到任意一列之后（打开「修改列」，可同时改名） */
function moveTo(c: Col) {
  closeHdrMenu();
  openCol(c);
}

function hmDelete(c: Col) {
  closeHdrMenu();
  removeCol(c);
}

function hideCol(c: Col) {
  closeHdrMenu();
  setShown(shownKeys.value.filter((k) => k !== c.key));
}

function hmSort(order: "ascending" | "descending") {
  const c = hm.col!;
  closeHdrMenu();
  tableRef.value?.sort(c.key, order); // 触发 sort-change，与点列名旁的箭头相同
}

// ---------------- 修改列（列名、位置）：列菜单「移动到…」打开；所有账户都可改，每次修改记提交与操作日志
const colForm = reactive<{ visible: boolean; saving: boolean; col: Col | null; label: string; after: string }>({
  visible: false, saving: false, col: null, label: "", after: "",
});
/** 插入位置：所有数据列（修改时不含本列） */
const afterOptions = computed(() => cols.value.filter((c) => c.key !== colForm.col?.key));

function openCol(col: Col) {
  colForm.col = col;
  colForm.label = col.label;
  colForm.after = col.after_key || lastKey.value;
  colForm.visible = true;
}

async function afterColChange(r: { items: Col[]; max: number; label_max: number }) {
  applyCols(r);
  await Promise.all([load(state.page), loadHead()]);
}

async function saveCol() {
  colForm.saving = true;
  try {
    const body = { label: colForm.label.trim(), after_key: colForm.after };
    const r = await api.registerColUpdate(colForm.col!.id!, { ...body, ver: colForm.col!.ver });
    ElMessage.success(t("common.saved"));
    colForm.visible = false;
    await afterColChange(r);
  } catch {
    /* 错误已提示；别人先改了（REPORT_REGISTER_COL_CHANGED）时刷新列 */
    loadCols().catch(() => undefined);
  } finally {
    colForm.saving = false;
  }
}

async function removeCol(col: Col) {
  try {
    await ElMessageBox.confirm(t("register.colDeleteConfirm", { label: col.label }), t("common.delete"), { type: "warning" });
  } catch {
    return;
  }
  try {
    const r = await api.registerColDelete(col.id!);
    ElMessage.success(t("register.colDeleted"));
    await afterColChange(r);
  } catch {
    loadCols().catch(() => undefined);
  }
}

// ---------------- 提交记录：后退、前进、撤销、发布、回滚
type Brief = { id: number; kind: string; summary: string; created_by: string; created_name: string; created_at: string };
type Commit = Brief & { row_id: number | null; target_id: number | null; undone_by: number | null; n_changes: number; releases: string[] };
type Change = { id: number; commit_id: number; entity: "row" | "col"; entity_id: number; before: Record<string, any> | null; after: Record<string, any> | null };
type Release = { id: number; name: string; note: string; commit_id: number; created_by: string; created_name: string; created_at: string };

const hd = reactive<{ head: number; undo: Brief | null; redo: Brief | null }>({ head: 0, undo: null, redo: null });
const busy = ref<"" | "undo" | "redo" | "copy" | "del">("");
const tipArgs = (b: Brief) => ({ id: b.id, summary: b.summary, who: who(b.created_by, b.created_name), at: fmt(b.created_at) });

async function loadHead() {
  try {
    Object.assign(hd, await api.registerHead());
  } catch {
    /* 错误已提示 */
  }
}

/** 登记表数据变了（后退、前进、回滚等）：列、行、按钮状态一起刷新 */
async function refreshAll() {
  await loadCols().catch(() => undefined);
  await Promise.all([load(state.page), loadHead()]);
  if (hist.visible) await loadHistoryTab();
}

async function undo() {
  if (!hd.undo) return;
  busy.value = "undo";
  try {
    await api.registerUndo(hd.undo.id);
    ElMessage.success(t("register.undone"));
  } catch {
    /* 错误已提示（别人刚改过时刷新后再点） */
  } finally {
    busy.value = "";
    await refreshAll();
  }
}

async function redo() {
  if (!hd.redo) return;
  busy.value = "redo";
  try {
    await api.registerRedo(hd.redo.id);
    ElMessage.success(t("register.redone"));
  } catch {
    /* 错误已提示 */
  } finally {
    busy.value = "";
    await refreshAll();
  }
}

const hist = reactive<{ visible: boolean; tab: "commits" | "releases"; loading: boolean; items: Commit[]; total: number; page: number; pageSize: number; releases: Release[] }>({
  visible: false, tab: "commits", loading: false, items: [], total: 0, page: 1, pageSize: 50, releases: [],
});

async function loadHistory(page = hist.page) {
  hist.loading = true;
  try {
    const r = await api.registerHistory({ page, page_size: hist.pageSize });
    hist.items = r.items;
    hist.total = r.total;
    hist.page = page;
    Object.assign(hd, { head: r.head, undo: r.undo, redo: r.redo });
  } finally {
    hist.loading = false;
  }
}

async function loadReleases() {
  hist.loading = true;
  try {
    hist.releases = (await api.registerReleases()).items;
  } finally {
    hist.loading = false;
  }
}

const loadHistoryTab = () => (hist.tab === "commits" ? loadHistory() : loadReleases());
const onHistTab = () => loadHistoryTab().catch(() => undefined);

async function openHistory() {
  hist.visible = true;
  hist.tab = "commits";
  await loadHistory(1).catch(() => undefined);
}

const kindTag = (k: string) =>
  (({ UNDO: "info", REDO: "info", REVERT: "warning", ROLLBACK: "danger", ROW_RESTORE: "warning", ROW_DELETE: "danger", COL_DELETE: "danger" }) as Record<string, string>)[k] || "success";
const revertible = (c: Commit) => !c.undone_by && c.kind !== "UNDO" && c.kind !== "REDO" && c.n_changes > 0;

async function revert(c: Commit) {
  try {
    await ElMessageBox.confirm(t("register.revertConfirm", { id: c.id, summary: c.summary }), t("register.commitRevert"), { type: "warning" });
  } catch {
    return;
  }
  try {
    await api.registerRevert(c.id);
    ElMessage.success(t("register.reverted"));
  } catch {
    /* 错误已提示 */
  }
  await refreshAll();
}

async function rollback(commitId: number, target: string) {
  try {
    await ElMessageBox.confirm(t("register.rollbackConfirm", { target }), t("register.rollbackHere"), { type: "warning" });
  } catch {
    return;
  }
  try {
    const r = await api.registerRollback(commitId);
    ElMessage.success(t("register.rolledBack", { n: r.changes }));
  } catch {
    /* 错误已提示 */
  }
  await refreshAll();
}

const rel = reactive({ visible: false, saving: false, name: "", note: "" });
async function openRelease() {
  await loadHead();
  Object.assign(rel, { visible: true, saving: false, name: "", note: "" });
}
async function saveRelease() {
  rel.saving = true;
  try {
    await api.registerRelease({ name: rel.name.trim(), note: rel.note.trim() });
    ElMessage.success(t("register.released"));
    rel.visible = false;
    if (hist.visible) await loadHistoryTab();
  } catch {
    /* 错误已提示 */
  } finally {
    rel.saving = false;
  }
}

// 改动明细：行按列名列出改了哪些格；列显示列名、位置、是否删除
const detail = reactive<{ visible: boolean; loading: boolean; id: number; items: Change[]; truncated: boolean; labels: Record<string, string> }>({
  visible: false, loading: false, id: 0, items: [], truncated: false, labels: {},
});

async function openCommit(id: number) {
  Object.assign(detail, { visible: true, loading: true, id, items: [], truncated: false });
  try {
    const r = await api.registerCommit(id);
    Object.assign(detail, { items: r.changes, truncated: r.truncated, labels: markDeleted(r.labels, r.deleted_keys) });
  } catch {
    detail.visible = false;
  } finally {
    detail.loading = false;
  }
}

/** 已删除列的列名后加「（已删除）」 */
function markDeleted(labels: Record<string, string>, deleted: string[] = []) {
  const out = { ...labels };
  for (const [k, key] of Object.entries(BUILTIN_I18N)) out[k] = t(key);
  for (const k of deleted) if (out[k]) out[k] = `${out[k]}（${t("register.colDeletedFlag")}）`;
  return out;
}

function entityName(c: Change) {
  if (c.entity === "row") return t("register.entityRow", { id: c.entity_id }) + (c.after?.order_text || c.before?.order_text ? ` ${c.after?.order_text || c.before?.order_text}` : "");
  return t("register.entityCol", { id: c.entity_id }) + ` ${c.after?.label || c.before?.label || ""}`;
}

/** 一处改动的逐项对比：「列名：改前 → 改后」；新建 / 删除时整行列出 */
function diffLines(entity: string, before: Record<string, any> | null, after: Record<string, any> | null, labels: Record<string, string>): string[] {
  const none = t("register.none");
  const flat = (o: Record<string, any> | null): Record<string, string> => {
    if (!o) return {};
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(o)) {
      if (k === "ext") for (const [ek, ev] of Object.entries((v || {}) as Record<string, string>)) out[ek] = String(ev ?? "");
      else if (entity === "col" && k === "deleted") out[k] = v ? t("register.colDeletedFlag") : "";
      else if (entity === "col" && k === "after_key") out[k] = t("register.colAfterKey", { key: labels[v] || v });
      else out[k] = v == null ? "" : String(v);
    }
    return out;
  };
  const name = (k: string) => labels[k] || ({ label: t("register.colLabel"), after_key: t("register.colAfter"), deleted: t("register.colDeletedFlag") } as Record<string, string>)[k] || k;
  const b = flat(before), a = flat(after);
  const keys = [...new Set([...Object.keys(b), ...Object.keys(a)])];
  const lines = keys.filter((k) => (b[k] || "") !== (a[k] || "")).map((k) => `${name(k)}：${b[k] || none} → ${a[k] || none}`);
  if (!before) lines.unshift(t("register.diffCreated"));
  if (!after) lines.unshift(t("register.diffDeleted"));
  return lines;
}

// 单行历史
const rh = reactive<{ visible: boolean; loading: boolean; rowId: number; items: (Change & { commit: Commit })[]; labels: Record<string, string> }>({
  visible: false, loading: false, rowId: 0, items: [], labels: {},
});

async function openRowHistory(rowId: number) {
  Object.assign(rh, { visible: true, loading: true, rowId, items: [] });
  try {
    const r = await api.registerRowHistory(rowId);
    Object.assign(rh, { items: r.items, labels: markDeleted(r.labels, r.deleted_keys) });
  } catch {
    rh.visible = false;
  } finally {
    rh.loading = false;
  }
}

async function restoreRow(commitId: number) {
  try {
    await ElMessageBox.confirm(t("register.restoreConfirm", { row: rh.rowId, id: commitId }), t("register.restoreHere"), { type: "warning" });
  } catch {
    return;
  }
  try {
    await api.registerRowRestore(rh.rowId, commitId);
    ElMessage.success(t("register.restored"));
    await openRowHistory(rh.rowId);
  } catch {
    /* 错误已提示 */
  }
  await refreshAll();
}

// ---------------- 勾选行批量操作（2026-12-15）：各一条提交，一次「后退」整批撤销；操作日志仍逐行记
const tableRef = ref<TableInstance>();
const sel = ref<Row[]>([]);
const onSel = (rows: Row[]) => (sel.value = rows.filter((r) => r.id));
function clearSel() {
  sel.value = [];
  tableRef.value?.clearSelection();
}

const bat = reactive({ visible: false, saving: false, key: "", value: "" });
function openBatch() {
  if (edit.key) commitEdit();
  Object.assign(bat, { visible: true, saving: false, key: bat.key && cols.value.some((c) => c.key === bat.key) ? bat.key : "", value: "" });
}

async function saveBatch() {
  bat.saving = true;
  try {
    const r = await api.registerBatchUpdate(sel.value.map((x) => ({ id: x.id, ver: x.ver })), bat.key, (bat.value ?? "").toString().trim());
    if (r.updated) ElMessage.success(t("register.batchDone", { n: r.updated }));
    else ElMessage.info(t("register.batchNothing"));
    bat.visible = false;
    await Promise.all([load(state.page), loadHead()]);
  } catch (e: any) {
    // 错误已提示；有行被别人改过 / 删掉：刷新后重选
    const code = e?.response?.data?.code || e?.code;
    if (code === "REPORT_REGISTER_CHANGED" || code === "REPORT_REGISTER_NOT_FOUND") {
      bat.visible = false;
      load(state.page);
    }
  } finally {
    bat.saving = false;
  }
}

/** 一行的完整内容（新增用，不带版本） */
const rowBody = (row: Row) => bodyOf(row, "", "");

async function copyRows() {
  const rows = [...sel.value].sort((a, b) => a.id - b.id);
  try {
    await ElMessageBox.confirm(t("register.copyConfirm", { n: rows.length }), t("register.batchCopy"), { type: "info" });
  } catch {
    return;
  }
  busy.value = "copy";
  try {
    const r = await api.registerBatchCreate(rows.map(rowBody), "copy");
    ElMessage.success(t("register.copied", { n: r.created }));
    await Promise.all([load(1), loadHead()]);
  } catch {
    /* 错误已提示 */
  } finally {
    busy.value = "";
  }
}

async function removeRows() {
  const n = sel.value.length;
  try {
    await ElMessageBox.confirm(t("register.batchDeleteConfirm", { n }), t("register.batchDelete"), { type: "warning" });
  } catch {
    return;
  }
  busy.value = "del";
  try {
    const r = await api.registerBatchDelete(sel.value.map((x) => ({ id: x.id })));
    ElMessage.success(t("register.batchDeleted", { n: r.deleted }));
  } catch {
    /* 错误已提示 */
  } finally {
    busy.value = "";
  }
  const page = n >= items.value.filter((x) => x.id).length && state.page > 1 ? state.page - 1 : state.page;
  await Promise.all([load(page), loadHead()]);
}

// ---------------- 从 Excel 粘贴多行（2026-12-15）
const PASTE_MAX = 500;
const PREVIEW_MAX = 200;
/** 表头认列时的别名（与导入相同）：去掉空白、* 后比较，不分大小写 */
const HEADER_ALIASES: Record<string, string> = {
  线别: "line_text", 楼层: "line_text", 年份: "year_no", 组织: "factory_code", 负责人: "remark",
};
const norm = (v: string) => (v || "").replace(/[\s*＊]/g, "").toLowerCase();
const pst = reactive({ visible: false, saving: false, text: "", header: false, start: "", fillYear: true, fillFactory: true });
type Parsed = { body: Record<string, any>; show: Record<string, string>; errors: string[] };

/** Excel 复制出来的文字（制表符分列、换行分行；含换行 / 引号的单元格用双引号包住，"" 为一个引号） */
function parseTsv(text: string): string[][] {
  const out: string[][] = [];
  let row: string[] = [], cell = "", i = 0, quoted = false;
  const src = text.replace(/\r\n?/g, "\n");
  while (i < src.length) {
    const ch = src[i];
    if (quoted) {
      if (ch === '"' && src[i + 1] === '"') { cell += '"'; i += 2; continue; }
      if (ch === '"') { quoted = false; i++; continue; }
      cell += ch; i++; continue;
    }
    if (ch === '"' && cell === "") { quoted = true; i++; continue; }
    if (ch === "\t") { row.push(cell); cell = ""; i++; continue; }
    if (ch === "\n") { row.push(cell); out.push(row); row = []; cell = ""; i++; continue; }
    cell += ch; i++;
  }
  if (cell !== "" || row.length) { row.push(cell); out.push(row); }
  return out.filter((r) => r.some((c) => c.trim()));
}

/** 一列表头认成哪一列：列名（中文名与当前语言的名称都认）、导入的别名 */
function headerKey(v: string): string | undefined {
  const k = norm(v);
  if (!k) return undefined;
  const hit = cols.value.find((c) => norm(c.label) === k || norm(colLabel(c)) === k);
  return hit?.key || HEADER_ALIASES[v.replace(/[\s*＊]/g, "")] || (k === "品质ok" ? "qc_ok_text" : undefined);
}

/** 认生产组织（与导入相同）：编码、名称（不重名时）、「名称（编码）」都认；先按原样认，认不出再把全角、半角括号视为相同 */
const brackets = (v: string) => norm(v).replace(/（/g, "(").replace(/）/g, ")");
const factoryIndex = computed(() =>
  [norm, brackets].map((key) => {
    const m = new Map<string, string>();
    const byName = new Map<string, string[]>();
    for (const o of opts.factories) byName.set(key(o.name), [...(byName.get(key(o.name)) || []), o.code]);
    for (const [k, v] of byName) if (k && v.length === 1) m.set(k, v[0]);
    for (const o of opts.factories) for (const s of [o.code, `${o.name}（${o.code}）`, `${o.name}(${o.code})`]) m.set(key(s), o.code);
    return m;
  }),
);
const findFactory = (v: string) => factoryIndex.value[0].get(norm(v)) || factoryIndex.value[1].get(brackets(v));

/** 日期列里 Excel 显示的日期（2026/12/5、2026-12-5、2026.12.5）写成 yyyy-MM-dd（与导入相同）；其他文字原样 */
function dateText(v: string) {
  const m = /^(\d{4})[/.\-年](\d{1,2})[/.\-月](\d{1,2})日?$/.exec(v);
  return m ? `${m[1]}-${m[2].padStart(2, "0")}-${m[3].padStart(2, "0")}` : v;
}

function parseYear(v: string): number | null | undefined {
  const s = v.replace(/\s+/g, "").replace(/年度?$/, "");
  if (!s) return null;
  if (!/^\d{4}(\.0+)?$/.test(s)) return undefined;
  const y = Math.trunc(Number(s));
  return y >= 1900 && y <= 2100 ? y : undefined;
}

const parsed = computed(() => {
  const grid = parseTsv(pst.text || "");
  const empty = { rows: [] as Parsed[], cols: [] as Col[], bad: 0, ignored: [] as string[] };
  if (!grid.length) return empty;
  // 列对应：有表头按列名；没有表头从「第一列对应」起按显示的列顺序
  let keys: (string | undefined)[];
  let body = grid;
  const ignored: string[] = [];
  if (pst.header) {
    keys = grid[0].map((h) => headerKey(h));
    grid[0].forEach((h, i) => { if (!keys[i] && h.trim()) ignored.push(h.trim()); });
    body = grid.slice(1);
  } else {
    const order = viewCols.value.map((c) => c.key);
    const from = Math.max(0, order.indexOf(pst.start));
    const width = Math.max(...grid.map((r) => r.length));
    keys = Array.from({ length: width }, (_, i) => order[from + i]);
  }
  // 同一列只认最左边的一列
  const seen = new Set<string>();
  keys = keys.map((k) => (k && !seen.has(k) ? (seen.add(k), k) : undefined));
  const used = cols.value.filter((c) => keys.includes(c.key));
  const custom = cols.value.filter((c) => !c.builtin).map((c) => c.key);
  const rows: Parsed[] = body.map((cells) => {
    const errors: string[] = [];
    const show: Record<string, string> = {};
    const b: Record<string, any> = { ext: {} };
    keys.forEach((k, i) => {
      if (!k) return;
      let v = (cells[i] ?? "").trim();
      if (isDateKey(k)) v = dateText(v);
      show[k] = v;
      const label = colLabel(cols.value.find((c) => c.key === k)!);
      if (k === "year_no") {
        const y = parseYear(v);
        if (y === undefined) errors.push(t("register.pasteErrYear", { v }));
        b.year_no = y == null ? null : String(y);
      } else if (k === "factory_code") {
        const code = v ? findFactory(v) : null;
        if (v && !code) errors.push(t("register.pasteErrFactory", { v }));
        b.factory_code = code || null;
      } else {
        if (v.length > maxLen(k)) errors.push(t("register.pasteErrLong", { field: label, max: maxLen(k) }));
        if (custom.includes(k)) b.ext[k] = v;
        else b[k] = v;
      }
    });
    const filled = Object.entries(b).some(([k, v]) => k !== "ext" && v) || Object.values(b.ext).some(Boolean);
    if (!filled) errors.push(t("register.pasteErrEmpty"));
    if (pst.fillYear && !b.year_no) b.year_no = String(thisYear);
    if (pst.fillFactory && defaultFactory.value && !b.factory_code) b.factory_code = defaultFactory.value;
    return { body: b, show, errors };
  });
  // 整行为空的不算问题，直接跳过
  const kept = rows.filter((r) => !(r.errors.length === 1 && r.errors[0] === t("register.pasteErrEmpty")));
  const shownCols = [...used];
  if (pst.fillYear && !shownCols.some((c) => c.key === "year_no")) shownCols.push(cols.value.find((c) => c.key === "year_no")!);
  if (pst.fillFactory && defaultFactory.value && !shownCols.some((c) => c.key === "factory_code"))
    shownCols.push(cols.value.find((c) => c.key === "factory_code")!);
  for (const r of kept) {
    if (r.body.year_no) r.show.year_no = r.body.year_no;
  }
  return { rows: kept, cols: shownCols.filter(Boolean), bad: kept.filter((r) => r.errors.length).length, ignored };
});

/** 第一行像表头（认出的列名不少于有字的格子的一半）就勾上「第一行是表头」 */
watch(
  () => pst.text,
  (text) => {
    const first = parseTsv(text || "")[0] || [];
    const filled = first.filter((c) => c.trim());
    const hits = filled.filter((c) => headerKey(c)).length;
    pst.header = hits > 0 && hits * 2 >= filled.length;
  },
);

function openPaste(text = "") {
  if (edit.key) commitEdit();
  Object.assign(pst, { visible: true, saving: false, text: "", start: viewCols.value[0]?.key || "order_text", fillYear: true, fillFactory: true });
  nextTick(() => (pst.text = text));
}

async function savePaste() {
  pst.saving = true;
  try {
    const r = await api.registerBatchCreate(parsed.value.rows.map((x) => x.body), "paste");
    ElMessage.success(t("register.copied", { n: r.created }));
    pst.visible = false;
    await Promise.all([load(1), loadHead()]);
    if (f.year && parsed.value.rows.some((x) => x.body.year_no && Number(x.body.year_no) !== f.year)) loadOptions();
  } catch {
    /* 错误已提示（某一行不合法时说明带行号，整批未保存） */
  } finally {
    pst.saving = false;
  }
}

/** 在本页（没在改单元格、焦点不在输入框、没开弹窗）按 Ctrl+V：打开「从 Excel 粘贴多行」并带上剪贴板内容 */
const rootEl = ref<HTMLElement>();
function onDocPaste(e: ClipboardEvent) {
  if (edit.key || pst.visible || bat.visible || imp.visible || colForm.visible || hist.visible) return;
  if (!rootEl.value || !rootEl.value.offsetParent) return; // 页签切走（keep-alive）时不处理
  const el = e.target as HTMLElement | null;
  if (el?.closest("input, textarea, [contenteditable=true], .el-popper, .el-overlay")) return;
  const text = e.clipboardData?.getData("text/plain") || "";
  if (!text.trim()) return;
  e.preventDefault();
  openPaste(text);
}

// ---------------- 导入 / 导出
const uploader = ref<UploadInstance>();
/** problems：文件内容的问题（整个文件不导入），改好文件后重新选择 */
const imp = reactive<{ visible: boolean; running: boolean; file: File | null; problems: string[] }>({ visible: false, running: false, file: null, problems: [] });

function openImport() {
  imp.file = null;
  imp.problems = [];
  imp.visible = true;
}

function onPick(file: UploadFile) {
  uploader.value?.clearFiles();
  imp.file = file.raw ?? null;
  imp.problems = [];
}

/** 内容有问题时全部列出来、不导入；列名都相同直接导入；有不能导入的列时先列出来，确认后才导入（2026-12-24） */
async function runImport() {
  if (!imp.file || imp.running) return;
  imp.running = true;
  try {
    const chk = await api.registerImportCheck(imp.file);
    if (chk.problems.length) {
      imp.problems = chk.problems.map((x) => translateApiError(x, x.message));
      if (chk.ignored.length) imp.problems.push(t("register.importIgnoredCols", { cols: chk.ignored.join("、") }));
      return;
    }
    if (chk.ignored.length) {
      const ok = await ElMessageBox.confirm(
        t("register.importIgnored", { cols: chk.ignored.join("、"), n: chk.total }),
        t("register.importTitle"),
        { type: "warning", confirmButtonText: t("register.importRun"), closeOnClickModal: false },
      ).then(() => true, () => false);
      if (!ok) return;
    }
    const r = await api.registerImport(imp.file, imp.file.name);
    ElMessage.success(t("register.imported", { n: r.imported }));
    imp.visible = false;
    load(1);
    loadHead();
  } catch {
    /* 错误已提示 */
  } finally {
    imp.running = false;
  }
}

/** 最多 20 万行，超过只导出前 20 万行，先提示。 */
async function exportFile() {
  exporting.value = true;
  try {
    const p = params();
    const c = await api.registerExportCheck(p);
    if (c.truncated) {
      try {
        await ElMessageBox.confirm(t("common.exportTruncated", { limit: c.limit }), t("common.export"), { type: "warning" });
      } catch {
        return;
      }
    }
    await downloadWithToken(urls.registerExport(p), "SN号登记.xlsx");
  } catch (e: any) {
    if (e?.message) ElMessage.error(e.message);
  } finally {
    exporting.value = false;
  }
}

onMounted(async () => {
  document.addEventListener("mousedown", onDocDown, true);
  document.addEventListener("paste", onDocPaste);
  document.addEventListener("mousedown", onMenuOutside, true);
  document.addEventListener("keydown", onMenuKey);
  window.addEventListener("resize", closeHdrMenu);
  document.addEventListener("scroll", onMenuScroll, true);
  loadView();
  loadOptions();
  try {
    await loadCols();
  } finally {
    load(1);
    loadHead();
  }
});
onBeforeUnmount(() => {
  document.removeEventListener("mousedown", onDocDown, true);
  document.removeEventListener("paste", onDocPaste);
  document.removeEventListener("mousedown", onMenuOutside, true);
  document.removeEventListener("keydown", onMenuKey);
  window.removeEventListener("resize", closeHdrMenu);
  document.removeEventListener("scroll", onMenuScroll, true);
});
onDeactivated(closeHdrMenu);
usePageRefresh(async () => {
  loadOptions();
  await loadCols().catch(() => undefined);
  await Promise.all([load(state.page), loadHead()]);
});
</script>

<style scoped>
.toolbar .w-year { width: 110px; }
.toolbar .w-fac { width: 260px; }
.toolbar .w-kw { width: 240px; }
.toolbar :deep(.w-due.el-date-editor) { width: 260px; }
/* 像 xlsx：内容不省略，超出列宽时换行完整显示（含没有空格的长串） */
.reg-table :deep(.edit-col .cell) { white-space: normal; overflow: visible; text-overflow: clip; padding: 0 4px; }
.cell-view { min-height: 24px; padding: 2px 4px; line-height: 20px; white-space: pre-wrap; word-break: break-all; cursor: default; border-radius: 2px; }
.cell-view:hover { background: var(--el-fill-color-light); outline: 1px dashed var(--el-border-color); }
.cell-view.saving { opacity: 0.5; cursor: progress; }
/* 双击修改：整个单元格就是填写框（像 Excel），格子四周一圈主色粗框；里面的输入框去掉圆角边框、底色，文字位置与平时一致（2026-12-15） */
.reg-table :deep(.el-table__body tr > td.is-editing) { background: var(--el-bg-color) !important; }
.reg-table :deep(td.is-editing::after) { content: ""; position: absolute; inset: 0; z-index: 1; border: 2px solid var(--el-color-primary); pointer-events: none; }
.cell-edit { padding: 0; }
.cell-edit :deep(.el-textarea__inner),
.cell-edit :deep(.el-input__wrapper),
.cell-edit :deep(.el-select__wrapper) { box-shadow: none !important; border-radius: 0; background: transparent; }
.cell-edit :deep(.el-textarea__inner) { min-height: 24px !important; padding: 2px 4px; line-height: 20px; word-break: break-all; resize: none; }
.cell-edit :deep(.el-input__wrapper) { padding: 0 4px; }
.cell-edit :deep(.el-select__wrapper) { padding: 0 4px; min-height: 24px; }
.cell-edit :deep(.el-input__inner) { height: 24px; line-height: 24px; }
.cell-edit :deep(.el-textarea), .cell-edit :deep(.el-input), .cell-edit :deep(.el-select__wrapper) { font-size: inherit; }
.reg-table :deep(.draft-row > td) { background: var(--el-color-warning-light-9) !important; }
.date-cell { display: flex; width: 100%; gap: 4px; }
.date-cell > .el-input { flex: 1; min-width: 0; }
/* 只露出日历图标：点开选日期，写进左边的文字框。日期框根节点经 tooltip 渲染、不带本组件的 scoped 属性，要用 :deep */
.date-cell :deep(.pick.el-date-editor) { width: 30px; flex: none; }
.date-cell :deep(.pick .el-input__wrapper) { padding: 0 6px; }
.date-cell :deep(.pick .el-input__inner) { width: 0; padding: 0; }
.w-full { width: 100%; }
.cell-edit :deep(.el-date-editor.w-full) { width: 100%; }
.foot .tip { font-size: 12px; }
.imp-bad { margin-top: 10px; }
.imp-bad :deep(.el-alert__description) { max-height: 180px; overflow: auto; line-height: 1.7; word-break: break-all; }
.help.top { margin: 0 0 10px; }
.nowrap { white-space: nowrap; }
.diff-line { font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-all; }
.struck { text-decoration: line-through; color: var(--el-text-color-secondary); }
.small { font-size: 11px; }
.cols-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 12px; }
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.6; }
/* 列名与 ▾：▾ 平时淡显，悬停表头时显出 */
.hdr { cursor: context-menu; }
.hdr-more { margin-left: 2px; vertical-align: middle; font-size: 12px; color: var(--el-text-color-placeholder); cursor: pointer; opacity: 0.35; }
.reg-table :deep(th:hover) .hdr-more { opacity: 1; }
.hdr-more:hover { color: var(--el-color-primary); }
/* 2026-12-15：按列筛选、视图、批量、粘贴 */
.grow { flex: 1; }
.cnt { margin-left: 6px; min-width: 16px; padding: 0 5px; border-radius: 8px; background: var(--el-color-primary); color: #fff; font-size: 11px; line-height: 16px; }
.toolbar .view-btn { margin-left: auto; }
.toolbar .view-btn .el-button { padding: 8px 10px; }
.small-gap { margin-left: 6px; }
.cond-row { display: flex; gap: 6px; align-items: center; margin-bottom: 8px; }
.cond-row .c-col { width: 170px; }
.cond-row .c-op { width: 100px; }
.cond-row .c-val { flex: 1; }
.cond-foot { display: flex; gap: 8px; align-items: center; margin-top: 8px; }
.view-sec { font-size: 12px; font-weight: 600; margin: 4px 0; }
.view-cols { display: grid; grid-template-columns: 1fr 1fr; column-gap: 8px; }
.view-cols :deep(.el-checkbox) { margin-right: 0; height: 26px; }
.reg-toolbar { position: relative; }
.batch-bar { position: absolute; inset: 0; z-index: 3; display: flex; align-items: center; gap: 8px; padding: 0 10px; border-radius: 4px;
  background: var(--el-color-primary-light-9); border: 1px solid var(--el-color-primary-light-7); }
.batch-bar .sel-n { font-size: 13px; font-weight: 600; color: var(--el-color-primary); margin-right: 4px; }
/* 紧凑行：一行一格高，长内容省略（悬停看全文） */
.reg-table.compact :deep(.edit-col .cell) { white-space: nowrap; }
.reg-table.compact .cell-view { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.add-split :deep(.el-button-group > .el-button:first-child) { gap: 4px; }
.paste-box :deep(textarea) { font-family: var(--el-font-family); font-size: 12px; }
.paste-opts { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin: 10px 0; }
.paste-opts .w-start { width: 150px; }
.paste-stat { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; margin-bottom: 6px; }
.bad { color: var(--el-color-danger); font-size: 12px; }
.pv { white-space: pre-wrap; word-break: break-all; }
:deep(.bad-row > td) { background: var(--el-color-danger-light-9) !important; }
</style>

<style>
/* 列菜单挂在 body 上（Teleport），不用 scoped */
.hdr-menu { position: fixed; z-index: 3000; min-width: 200px; padding: 6px 0; background: var(--el-bg-color-overlay); border: 1px solid var(--el-border-color-light);
  border-radius: 6px; box-shadow: var(--el-box-shadow-light); font-size: 13px; }
.hdr-menu .hm-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 4px 12px 6px; font-weight: 600; }
.hdr-menu .hm-item { display: flex; align-items: center; gap: 8px; width: 100%; padding: 6px 12px; border: 0; background: none; color: var(--el-text-color-regular);
  font: inherit; text-align: left; cursor: pointer; }
.hdr-menu .hm-item:hover:not(:disabled) { background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
.hdr-menu .hm-item.danger:not(:disabled) { color: var(--el-color-danger); }
.hdr-menu .hm-item:disabled { color: var(--el-text-color-disabled); cursor: not-allowed; }
.hdr-menu .hm-sep { height: 1px; margin: 4px 0; background: var(--el-border-color-lighter); }
.hdr-menu .hm-note { margin: 4px 12px 2px; font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.5; max-width: 220px; }
</style>
