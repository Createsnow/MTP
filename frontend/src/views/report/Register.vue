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
      <el-button type="primary" @click="openEdit(null)"><el-icon><Plus /></el-icon><span>{{ t("register.add") }}</span></el-button>
    </PageHead>
    <div class="surface fill">
      <div class="toolbar">
        <el-input v-model="f.keyword" :placeholder="t('register.keyword')" clearable prefix-icon="Search" class="w-kw" @keyup.enter="load(1)" />
        <el-input v-model="f.line" :placeholder="t('register.line')" clearable class="w-mid" @keyup.enter="load(1)" />
        <el-input v-model="f.operator" :placeholder="t('register.operator')" clearable class="w-mid" @keyup.enter="load(1)" />
        <el-tooltip :content="t('register.dateTip', { tz })" placement="top">
          <el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" :start-placeholder="t('common.dateFrom')" :end-placeholder="t('common.dateTo')" />
        </el-tooltip>
        <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
        <el-button @click="reset">{{ t("common.reset") }}</el-button>
      </div>
      <div class="fill-body">
        <el-table v-loading="state.loading" :data="items" size="small" height="100%" border :empty-text="t('common.empty')" row-key="id"
          :default-sort="sortDefault" @row-dblclick="openEdit" @sort-change="onSort">
          <el-table-column prop="id" :label="t('register.no')" width="80" align="right" fixed="left" sortable="custom" />
          <!-- 数据列：内置列与新增列按「列设置」的顺序 -->
          <el-table-column v-for="c in cols" :key="c.key" :prop="c.key" :label="colLabel(c)" v-bind="colProps(c)"
            :sortable="c.sortable ? 'custom' : false" show-overflow-tooltip>
            <template #default="{ row }">{{ cellOf(row, c.key) }}</template>
          </el-table-column>
          <el-table-column :label="t('register.createdBy')" width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ who(row.created_by, row.created_name) }}</template>
          </el-table-column>
          <el-table-column prop="created_at" :label="t('register.createdAt')" width="160" sortable="custom">
            <template #default="{ row }"><span class="num nowrap">{{ fmt(row.created_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('register.updatedBy')" width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ row.updated_by ? who(row.updated_by, row.updated_name) : "—" }}</template>
          </el-table-column>
          <el-table-column prop="updated_at" :label="t('register.updatedAt')" width="160" sortable="custom">
            <template #default="{ row }"><span class="num">{{ row.updated_at ? fmt(row.updated_at) : "—" }}</span></template>
          </el-table-column>
          <el-table-column :label="t('common.actions')" width="150" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEdit(row)">{{ t("common.edit") }}</el-button>
              <el-button link type="primary" @click="openRowHistory(row.id)">{{ t("register.rowHistory") }}</el-button>
              <el-button link type="danger" @click="remove(row)">{{ t("common.delete") }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="foot">
        <span class="muted tip">{{ t("register.sortTip") }}</span>
        <el-pagination layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
          :current-page="state.page" :page-sizes="[20, 50, 100, 200]" @current-change="load" @size-change="onSize" />
      </div>
    </div>

    <!-- 新增 / 修改 -->
    <el-dialog v-model="dlg.visible" :title="dlg.row ? t('register.editTitle') : t('register.createTitle')" width="760px" :close-on-click-modal="false" destroy-on-close>
      <el-form label-position="top" class="reg-form" @submit.prevent>
        <el-form-item :label="t('register.order')" class="span2">
          <el-input v-model="form.order_text" type="textarea" :autosize="{ minRows: 1, maxRows: 3 }" maxlength="500" />
        </el-form-item>
        <el-form-item :label="t('register.year')">
          <el-date-picker v-model="year" type="year" value-format="YYYY" :placeholder="t('register.yearPick')" class="w-full" />
        </el-form-item>
        <el-form-item :label="t('register.label')">
          <el-input v-model="form.label_text" maxlength="500" />
        </el-form-item>
        <el-form-item :label="t('register.line')">
          <el-input v-model="form.line_text" maxlength="255" />
        </el-form-item>
        <el-form-item :label="t('register.description')">
          <el-input v-model="form.description" maxlength="500" />
        </el-form-item>
        <el-form-item v-for="k in DATE_KEYS" :key="k" :label="t(DATE_LABELS[k])">
          <div class="date-cell">
            <el-input v-model="form[k]" maxlength="64" :placeholder="t('register.dateHint')" />
            <el-date-picker class="pick" type="date" value-format="YYYY-MM-DD" :title="t('register.pickDate')" :clearable="false"
              :model-value="isDate(form[k]) ? form[k] : ''" @update:model-value="(v: string) => (form[k] = v || '')" />
          </div>
        </el-form-item>
        <el-form-item :label="t('register.remark')" class="span2">
          <el-input v-model="form.remark" maxlength="500" />
        </el-form-item>
        <template v-if="customCols.length">
          <div class="span2 sub-title">{{ t("register.customFields") }}</div>
          <el-form-item v-for="c in customCols" :key="c.key" :label="c.label">
            <el-input v-model="ext[c.key]" maxlength="500" />
          </el-form-item>
        </template>
      </el-form>
      <div v-if="dlg.row" class="muted trace">
        {{ t("register.createdBy") }} {{ who(dlg.row.created_by, dlg.row.created_name) }} · {{ fmt(dlg.row.created_at) }}
        <template v-if="dlg.row.updated_by">；{{ t("register.updatedBy") }} {{ who(dlg.row.updated_by, dlg.row.updated_name) }} · {{ fmt(dlg.row.updated_at) }}</template>
      </div>
      <template #footer>
        <el-button @click="dlg.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="dlg.saving" :disabled="!hasValue" @click="save">{{ t("common.save") }}</el-button>
      </template>
    </el-dialog>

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
        <el-table-column type="index" :label="t('register.colOrder')" width="64" align="right" />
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
            <el-table-column :label="t('register.commitNo')" width="88" align="right">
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
            <el-table-column :label="t('register.commitAt')" width="170">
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
            <el-table-column :label="t('register.releaseAt')" width="100" align="right">
              <template #default="{ row }"><span class="num">#{{ row.commit_id }}</span></template>
            </el-table-column>
            <el-table-column :label="t('register.commitBy')" width="140" show-overflow-tooltip>
              <template #default="{ row }">{{ who(row.created_by, row.created_name) }}</template>
            </el-table-column>
            <el-table-column :label="t('register.commitAt')" width="170">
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
        <el-table-column :label="t('register.commitNo')" width="80" align="right">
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
        <el-table-column :label="t('register.commitAt')" width="170">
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
/** SN号登记（原登记表，登记管理）：所有账户都可查看、新增、修改、删除、导入、导出，不按授权组织过滤；每行记创建 / 最后修改的人和时间。 */
import { computed, onMounted, reactive, ref } from "vue";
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
  id: number; order_text: string; year_no: number | null; label_text: string; line_text: string; description: string;
  due_text: string; qc_sent_text: string; qc_ok_text: string; follow_text: string; remark: string; ver: number;
  /** 新增列的值：c<列 id> → 文字 */
  ext: Record<string, string>;
  created_by: string; created_name: string; created_at: string; updated_by: string | null; updated_name: string | null; updated_at: string | null;
};
const TEXT_KEYS = ["order_text", "label_text", "line_text", "description", "due_text", "qc_sent_text", "qc_ok_text", "follow_text", "remark"] as const;
type TextKey = (typeof TEXT_KEYS)[number];
const DATE_KEYS = ["due_text", "qc_sent_text", "qc_ok_text", "follow_text"] as const;
const DATE_LABELS: Record<(typeof DATE_KEYS)[number], string> = {
  due_text: "register.due", qc_sent_text: "register.qcSent", qc_ok_text: "register.qcOk", follow_text: "register.follow",
};
/** 数据列：内置列（key 为字段名）或「列设置」里新增的列（key 为 c<id>），按后端给的顺序 */
type Col = { key: string; label: string; builtin: boolean; sortable: boolean; id?: number; after_key?: string; ver?: number };
const BUILTIN_I18N: Record<string, string> = {
  order_text: "register.order", year_no: "register.year", label_text: "register.label", line_text: "register.line",
  description: "register.description", due_text: "register.due", qc_sent_text: "register.qcSent",
  qc_ok_text: "register.qcOk", follow_text: "register.follow", remark: "register.remark",
};
/** 内置列的宽度（与原来相同）；新增列 min-width 140 */
const BUILTIN_PROPS: Record<string, Record<string, unknown>> = {
  order_text: { minWidth: 260, fixed: "left" }, year_no: { width: 90, align: "right" }, label_text: { minWidth: 220 },
  line_text: { minWidth: 150 }, description: { minWidth: 160 }, due_text: { width: 112 }, qc_sent_text: { width: 112 },
  qc_ok_text: { width: 112 }, follow_text: { width: 112 }, remark: { minWidth: 120 },
};

const { t } = useI18n();
const { fmt, tz } = useTime();
const auth = useAuthStore();
const f = reactive({ keyword: "", line: "", operator: "" });
const range = ref<[string, string] | null>(null);
const exporting = ref(false);
/** 排序：后端排序（跨页），prop 为空 = 默认序号倒序；导出按同样的顺序 */
const sort = reactive<{ prop: string; dir: "asc" | "desc" }>({ prop: "", dir: "desc" });
const sortDefault = { prop: "id", order: "descending" as const };

const params = () => ({
  keyword: f.keyword.trim(), line: f.line.trim(), operator: f.operator.trim(),
  from: range.value?.[0], to: range.value?.[1],
  sort: sort.prop || undefined, dir: sort.prop ? sort.dir : undefined,
});
const { items, state, load, onSize } = usePaged<Row>((q) => api.registerList({ ...params(), ...q }), 50);

const who = (no?: string | null, name?: string | null) => [no, name].filter(Boolean).join(" ");
const isDate = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v || "");

function onSort({ prop, order }: { prop: string; order: "ascending" | "descending" | null }) {
  sort.prop = order ? prop : "";
  sort.dir = order === "ascending" ? "asc" : "desc";
  load(1);
}

function reset() {
  Object.assign(f, { keyword: "", line: "", operator: "" });
  range.value = null;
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
const colProps = (c: Col) => BUILTIN_PROPS[c.key] || { minWidth: 140 };
function cellOf(row: Row, key: string): string {
  if (key === "year_no") return row.year_no == null ? "" : String(row.year_no);
  if (key in BUILTIN_I18N) return ((row as unknown as Record<string, string>)[key]) ?? "";
  return row.ext?.[key] ?? "";
}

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

// ---------------- 新增 / 修改
const blank = (): Record<TextKey, string> => Object.fromEntries(TEXT_KEYS.map((k) => [k, ""])) as Record<TextKey, string>;
const form = reactive(blank());
/** 年度（yyyy 文字，空 = 不填）；新增时默认当年 */
const year = ref<string>("");
/** 新增列的值 */
const ext = reactive<Record<string, string>>({});
const dlg = reactive<{ visible: boolean; saving: boolean; row: Row | null }>({ visible: false, saving: false, row: null });
/** 至少填一列才能保存（不要求订单；新增时年度默认当年，不算） */
const hasValue = computed(
  () => TEXT_KEYS.some((k) => form[k].trim()) || customCols.value.some((c) => (ext[c.key] || "").trim()) || (!!dlg.row && !!year.value),
);

function openEdit(row: Row | null) {
  dlg.row = row;
  Object.assign(form, blank(), row ? Object.fromEntries(TEXT_KEYS.map((k) => [k, row[k] ?? ""])) : {});
  year.value = row ? (row.year_no == null ? "" : String(row.year_no)) : String(new Date().getFullYear());
  for (const k of Object.keys(ext)) delete ext[k];
  for (const c of customCols.value) ext[c.key] = row?.ext?.[c.key] ?? "";
  dlg.visible = true;
}

async function save() {
  dlg.saving = true;
  try {
    const body = {
      ...Object.fromEntries(TEXT_KEYS.map((k) => [k, form[k].trim()])),
      year_no: year.value || null,
      ext: Object.fromEntries(customCols.value.map((c) => [c.key, (ext[c.key] || "").trim()])),
    };
    if (dlg.row) await api.registerUpdate(dlg.row.id, { ...body, ver: dlg.row.ver });
    else await api.registerCreate(body);
    ElMessage.success(t("common.saved"));
    dlg.visible = false;
    await load(dlg.row ? state.page : 1);
    loadHead();
  } catch {
    /* 错误已由 http 拦截器提示；别人先改了（REPORT_REGISTER_CHANGED）时刷新列表 */
    if (dlg.row) load(state.page);
  } finally {
    dlg.saving = false;
  }
}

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
  try {
    await loadCols();
  } finally {
    load(1);
    loadHead();
  }
});
usePageRefresh(async () => {
  await loadCols().catch(() => undefined);
  await Promise.all([load(state.page), loadHead()]);
});
</script>

<style scoped>
.toolbar .w-kw { width: 280px; }
.toolbar .w-mid { width: 160px; }
.reg-form { display: grid; grid-template-columns: 1fr 1fr; column-gap: 16px; }
.reg-form .span2 { grid-column: span 2; }
.date-cell { display: flex; width: 100%; gap: 6px; }
.date-cell > .el-input { flex: 1; min-width: 0; }
/* 只露出日历图标：点开选日期，写进左边的文字框。日期框根节点经 tooltip 渲染、不带本组件的 scoped 属性，要用 :deep */
.date-cell :deep(.pick.el-date-editor) { width: 34px; flex: none; }
.date-cell :deep(.pick .el-input__wrapper) { padding: 0 8px; }
.date-cell :deep(.pick .el-input__inner) { width: 0; padding: 0; }
.trace { margin-top: 4px; font-size: 12px; }
.reg-form .sub-title { margin: 4px 0 8px; font-size: 13px; font-weight: 600; color: var(--el-text-color-regular); }
.w-full { width: 100%; }
.reg-form :deep(.el-date-editor.w-full) { width: 100%; }
.foot .tip { font-size: 12px; }
.help.top { margin: 0 0 10px; }
.nowrap { white-space: nowrap; }
.diff-line { font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-all; }
.struck { text-decoration: line-through; color: var(--el-text-color-secondary); }
.small { font-size: 11px; }
.cols-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; font-size: 12px; }
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.6; }
</style>
