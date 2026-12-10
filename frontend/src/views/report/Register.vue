<template>
  <div class="page page--fill">
    <PageHead :title="t('register.title')" :desc="t('register.desc')">
      <el-tooltip :content="hd.undo ? t('register.undoTip', tipArgs(hd.undo)) : t('register.nothingUndo')" placement="bottom">
        <span><el-button :disabled="!hd.undo" :loading="busy === 'undo'" @click="undo"><el-icon><RefreshLeft /></el-icon><span>{{ t("register.undo") }}</span></el-button></span>
      </el-tooltip>
      <el-tooltip :content="hd.redo ? t('register.redoTip', tipArgs(hd.redo)) : t('register.nothingRedo')" placement="bottom">
        <span><el-button :disabled="!hd.redo" :loading="busy === 'redo'" @click="redo"><el-icon><RefreshRight /></el-icon><span>{{ t("register.redo") }}</span></el-button></span>
      </el-tooltip>
      <el-button @click="openHistory"><el-icon><Clock /></el-icon><span>{{ t("register.history") }}</span></el-button>
      <el-button @click="openCols"><el-icon><Setting /></el-icon><span>{{ t("register.columns") }}</span></el-button>
      <el-button @click="openImport"><el-icon><Upload /></el-icon><span>{{ t("register.import") }}</span></el-button>
      <el-button :loading="exporting" @click="exportFile"><el-icon><Download /></el-icon><span>{{ t("common.export") }}</span></el-button>
      <el-button type="primary" @click="addRow"><el-icon><Plus /></el-icon><span>{{ t("register.add") }}</span></el-button>
    </PageHead>
    <div class="surface fill">
      <div class="toolbar">
        <el-select v-model="f.year" :placeholder="t('register.yearAll')" clearable filterable class="w-year" @change="load(1)">
          <el-option v-for="y in yearOptions" :key="y" :label="String(y)" :value="y" />
        </el-select>
        <el-select v-model="f.factories" :placeholder="t('register.factoryAll')" multiple collapse-tags collapse-tags-tooltip clearable filterable
          class="w-fac" @change="load(1)">
          <el-option v-for="o in factoryOptions" :key="o.code" :label="factoryLabel(o.code)" :value="o.code" />
        </el-select>
        <el-input v-model="f.keyword" :placeholder="t('register.keyword')" clearable prefix-icon="Search" class="w-kw" @keyup.enter="load(1)" />
        <el-input v-model="f.line" :placeholder="t('register.line')" clearable class="w-mid" @keyup.enter="load(1)" />
        <el-tooltip :content="t('register.dueTip')" placement="top">
          <el-date-picker v-model="due" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="t('register.dueFrom')" :end-placeholder="t('register.dueTo')"
            class="w-due" @change="load(1)" />
        </el-tooltip>
        <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
        <el-button @click="reset">{{ t("common.reset") }}</el-button>
      </div>
      <!-- 像 xlsx 一样：列宽固定、不压缩，超出时左右滑动（所有列都随表格滑动，含末尾「操作」列）；长内容换行完整显示；双击行（单元格）修改 -->
      <div class="fill-body">
        <el-table v-loading="state.loading" :data="items" size="small" height="100%" border scrollbar-always-on class="reg-table" :empty-text="t('common.empty')"
          row-key="_key" :row-class-name="rowClass" @sort-change="onSort" @row-dblclick="onRowDblclick" @mousedown="onTableMouseDown">
          <el-table-column prop="id" :label="t('register.no')" width="72" align="left" sortable="custom">
            <template #default="{ row }">
              <span v-if="row.id" class="num">{{ row.id }}</span>
              <el-tag v-else size="small" type="warning" disable-transitions>{{ t("register.draft") }}</el-tag>
            </template>
          </el-table-column>
          <!-- 数据列：内置列与新增列按「列设置」的顺序 -->
          <el-table-column v-for="c in cols" :key="c.key" :prop="c.key" :label="colLabel(c)" v-bind="colProps(c)" :sortable="c.sortable ? 'custom' : false"
            :class-name="'edit-col'">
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
                  <el-input v-model="edit.value" maxlength="64" :placeholder="t('register.dateHint')" @keydown.enter.prevent="commitEdit" />
                  <el-date-picker class="pick" type="date" value-format="YYYY-MM-DD" :title="t('register.pickDate')" :clearable="false"
                    :model-value="isDate(edit.value) ? edit.value : ''" @update:model-value="(v: string) => { edit.value = v || ''; commitEdit(); }" />
                </div>
                <el-input v-else v-model="edit.value" type="textarea" :autosize="{ minRows: 1, maxRows: 8 }" :maxlength="maxLen(c.key)"
                  @keydown.enter.exact.prevent="commitEdit" />
              </div>
              <div v-else class="cell-view" :class="{ saving: row._saving }" :title="t('register.editTip')">{{ cellText(row, c.key) }}</div>
            </template>
          </el-table-column>
          <el-table-column :label="t('register.createdBy')" width="120">
            <template #default="{ row }">{{ row.id ? who(row.created_by, row.created_name) : "" }}</template>
          </el-table-column>
          <el-table-column prop="created_at" :label="t('register.createdAt')" width="160" align="center" sortable="custom">
            <template #default="{ row }"><span class="num">{{ row.created_at ? fmt(row.created_at) : "" }}</span></template>
          </el-table-column>
          <el-table-column :label="t('register.updatedBy')" width="120">
            <template #default="{ row }">{{ row.updated_by ? who(row.updated_by, row.updated_name) : "—" }}</template>
          </el-table-column>
          <el-table-column prop="updated_at" :label="t('register.updatedAt')" width="160" align="center" sortable="custom">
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

    <!-- 列设置 -->
    <el-dialog v-model="colDlg.visible" :title="t('register.colsTitle')" width="720px" destroy-on-close>
      <p class="muted help top">{{ t("register.colsHelp", { max: colMax }) }}</p>
      <div class="cols-bar">
        <span />
        <el-button v-if="canManageCols" type="primary" size="small" :disabled="customCols.length >= colMax" @click="openCol(null, lastKey)">
          <el-icon><Plus /></el-icon><span>{{ t("register.colAdd") }}</span>
        </el-button>
      </div>
      <el-table :data="cols" size="small" border max-height="420" row-key="key">
        <el-table-column type="index" :label="t('register.colOrder')" width="64" align="left" />
        <el-table-column :label="t('register.colLabel')" min-width="200">
          <template #default="{ row }">{{ colLabel(row) }}</template>
        </el-table-column>
        <el-table-column :label="t('register.colKind')" width="90">
          <template #default="{ row }">
            <el-tag :type="row.builtin ? 'info' : 'success'" size="small" disable-transitions>{{ row.builtin ? t("register.colBuiltin") : t("register.colCustom") }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column v-if="canManageCols" :label="t('common.actions')" width="220">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="customCols.length >= colMax" @click="openCol(null, row.key)">{{ t("register.colAddAfter") }}</el-button>
            <template v-if="!row.builtin">
              <el-button link type="primary" @click="openCol(row)">{{ t("common.edit") }}</el-button>
              <el-button link type="danger" @click="removeCol(row)">{{ t("common.delete") }}</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <!-- 新增 / 修改列 -->
    <el-dialog v-model="colForm.visible" :title="colForm.col ? t('register.colEditTitle') : t('register.colCreateTitle')" width="440px"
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

    <!-- 导入 -->
    <el-dialog v-model="imp.visible" :title="t('register.importTitle')" width="640px" :close-on-click-modal="false" destroy-on-close>
      <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :on-change="onPick">
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div>{{ imp.file ? imp.file.name : t("register.importDrop") }}</div>
      </el-upload>
      <p class="muted help">{{ t("register.importHelp") }}</p>
      <template #footer>
        <el-button @click="imp.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="imp.running" :disabled="!imp.file" @click="runImport">{{ t("register.importRun") }}</el-button>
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
 * 筛选：年度（默认当年）、生产组织（默认本账户的授权组织）、关键字、线别、交期。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { downloadWithToken } from "@/utils/download";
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
/** 数据列：内置列（key 为字段名）或「列设置」里新增的列（key 为 c<id>），按后端给的顺序 */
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
const defaults = () => ({ year: thisYear as number | null, factories: [...auth.scopeFactories], keyword: "", line: "" });
const f = reactive(defaults());
const due = ref<[string, string] | null>(null);
const exporting = ref(false);
/** 排序：后端排序（跨页），prop 为空 = 默认按最后修改时间从新到旧；导出按同样的顺序 */
const sort = reactive<{ prop: string; dir: "asc" | "desc" }>({ prop: "", dir: "desc" });

const params = () => ({
  year: f.year ?? undefined, factory: f.factories.join(",") || undefined, keyword: f.keyword.trim(), line: f.line.trim(),
  due_from: due.value?.[0], due_to: due.value?.[1],
  sort: sort.prop || undefined, dir: sort.prop ? sort.dir : undefined,
});
const { items, state, load: loadPage, onSize } = usePaged<Row>(async (q) => {
  const r = await api.registerList({ ...params(), ...q });
  return { ...r, items: r.items.map((x: Row) => ({ ...x, _key: `r${x.id}` })) };
}, 50);
/** 重新读列表：正在改的单元格、没保存的新行都放弃 */
function load(page?: number) {
  edit.key = "";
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
  load(1);
}

// ---------------- 列（内置列 + 新增列）
const cols = ref<Col[]>([]);
const colMax = ref(20);
const colLabelMax = ref(32);
const customCols = computed(() => cols.value.filter((c) => !c.builtin));
const lastKey = computed(() => cols.value[cols.value.length - 1]?.key || "remark");
/** 列设置所有页面账户都可改（每次修改记提交与操作日志） */
const canManageCols = computed(() => !!auth.role);
const colLabel = (c: Col) => (c.builtin && BUILTIN_I18N[c.key] ? t(BUILTIN_I18N[c.key]) : c.label);
const colProps = (c: Col) => BUILTIN_PROPS[c.key] || { width: 160 };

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

/** 双击行修改：双击数据列的单元格改这一格；双击序号、创建 / 修改人和时间等不可改的列，从第一个数据列（订单）开始改；
 * 双击「操作」列（历史、删除按钮）不进入修改 */
function onRowDblclick(row: Row, column: { property?: string } | undefined, e?: MouseEvent) {
  const el = e?.target as HTMLElement | null;
  if (el?.closest(".op-col, button")) return;
  const prop = column?.property || "";
  const col = cols.value.some((c) => c.key === prop) ? prop : cols.value[0]?.key;
  if (!col) return;
  startEdit(row, col);
}

/** 双击时浏览器会选中一段文字：在正在改的格子以外，第二下按下不选文字（单击、拖选文字照常） */
function onTableMouseDown(e: MouseEvent) {
  if (e.detail > 1 && !(e.target as HTMLElement | null)?.closest(".cell-edit")) e.preventDefault();
}

/** Tab / Shift+Tab：保存并改同一行的下一 / 上一格 */
function commitAndMove(row: Row, col: string, step: number) {
  const keys = cols.value.map((c) => c.key);
  const next = keys[keys.indexOf(col) + step];
  commitEdit();
  if (next) startEdit(row, next);
}

/** 点在正在改的单元格和下拉框以外：保存 */
function onDocDown(e: MouseEvent) {
  if (!edit.key) return;
  const el = e.target as HTMLElement | null;
  if (el?.closest(`[data-edit="${edit.key}"]`) || el?.closest(".el-popper")) return;
  commitEdit();
}

/** 新增：在表头插入一行新行（年度默认当年，生产组织默认筛选里唯一的组织或本账户唯一的授权组织），从「订单」开始填 */
function addRow() {
  if (edit.key) commitEdit();
  const fac = f.factories.length === 1 ? f.factories[0] : auth.boundFactory || null;
  const row: Row = {
    id: 0, order_text: "", year_no: thisYear, factory_code: fac, label_text: "", line_text: "", description: "", due_text: "", qc_sent_text: "",
    qc_ok_text: "", follow_text: "", remark: "", ver: 0, ext: {}, created_by: "", created_name: "", created_at: "",
    updated_by: null, updated_name: null, updated_at: null, _key: `n${++draftSeq}`,
  };
  items.value = [row, ...items.value];
  startEdit(row, cols.value[0]?.key || "order_text");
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

// ---------------- 列设置（系统管理员、管理员）
const colDlg = reactive({ visible: false });
const colForm = reactive<{ visible: boolean; saving: boolean; col: Col | null; label: string; after: string }>({
  visible: false, saving: false, col: null, label: "", after: "",
});
/** 插入位置：所有数据列（修改时不含本列） */
const afterOptions = computed(() => cols.value.filter((c) => c.key !== colForm.col?.key));

async function openCols() {
  colDlg.visible = true;
  try {
    await loadCols();
  } catch {
    /* 错误已提示 */
  }
}

function openCol(col: Col | null, after?: string) {
  colForm.col = col;
  colForm.label = col?.label || "";
  colForm.after = col?.after_key || after || lastKey.value;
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
    const r = colForm.col
      ? await api.registerColUpdate(colForm.col.id!, { ...body, ver: colForm.col.ver })
      : await api.registerColCreate(body);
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
const busy = ref<"" | "undo" | "redo">("");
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

// ---------------- 导入 / 导出
const uploader = ref<UploadInstance>();
const imp = reactive<{ visible: boolean; running: boolean; file: File | null }>({ visible: false, running: false, file: null });

function openImport() {
  imp.file = null;
  imp.visible = true;
}

function onPick(file: UploadFile) {
  uploader.value?.clearFiles();
  imp.file = file.raw ?? null;
}

async function runImport() {
  if (!imp.file) return;
  imp.running = true;
  try {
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
  loadOptions();
  try {
    await loadCols();
  } finally {
    load(1);
    loadHead();
  }
});
onBeforeUnmount(() => document.removeEventListener("mousedown", onDocDown, true));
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
.toolbar .w-mid { width: 140px; }
.toolbar :deep(.w-due.el-date-editor) { width: 260px; }
/* 像 xlsx：内容不省略，超出列宽时换行完整显示（含没有空格的长串） */
.reg-table :deep(.edit-col .cell) { white-space: normal; overflow: visible; text-overflow: clip; padding: 0 4px; }
.cell-view { min-height: 24px; padding: 2px 4px; line-height: 20px; white-space: pre-wrap; word-break: break-all; cursor: default; border-radius: 2px; }
.cell-view:hover { background: var(--el-fill-color-light); outline: 1px dashed var(--el-border-color); }
.cell-view.saving { opacity: 0.5; cursor: progress; }
.cell-edit { padding: 2px 0; }
.cell-edit :deep(.el-textarea__inner) { padding: 2px 6px; line-height: 20px; word-break: break-all; }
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
.help.top { margin: 0 0 10px; }
.nowrap { white-space: nowrap; }
.diff-line { font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-all; }
.struck { text-decoration: line-through; color: var(--el-text-color-secondary); }
.small { font-size: 11px; }
.cols-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 12px; }
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.6; }
</style>
