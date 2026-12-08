<template>
  <div class="page page--fill">
    <PageHead :title="t('register.title')" :desc="t('register.desc')">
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
        <el-table v-loading="state.loading" :data="items" size="small" height="100%" border :empty-text="t('common.empty')" row-key="id" @row-dblclick="openEdit">
          <el-table-column prop="id" :label="t('register.no')" width="70" align="right" fixed="left" />
          <el-table-column prop="order_text" :label="t('register.order')" min-width="260" show-overflow-tooltip fixed="left" />
          <el-table-column prop="label_text" :label="t('register.label')" min-width="220" show-overflow-tooltip />
          <el-table-column prop="line_text" :label="t('register.line')" min-width="150" show-overflow-tooltip />
          <el-table-column prop="description" :label="t('register.description')" min-width="160" show-overflow-tooltip />
          <el-table-column prop="due_text" :label="t('register.due')" width="104" />
          <el-table-column prop="qc_sent_text" :label="t('register.qcSent')" width="104" />
          <el-table-column prop="qc_ok_text" :label="t('register.qcOk')" width="104" />
          <el-table-column prop="follow_text" :label="t('register.follow')" width="104" />
          <el-table-column prop="remark" :label="t('register.remark')" min-width="120" show-overflow-tooltip />
          <el-table-column :label="t('register.createdBy')" width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ who(row.created_by, row.created_name) }}</template>
          </el-table-column>
          <el-table-column :label="t('register.createdAt')" width="160">
            <template #default="{ row }"><span class="num">{{ fmt(row.created_at) }}</span></template>
          </el-table-column>
          <el-table-column :label="t('register.updatedBy')" width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ row.updated_by ? who(row.updated_by, row.updated_name) : "—" }}</template>
          </el-table-column>
          <el-table-column :label="t('register.updatedAt')" width="160">
            <template #default="{ row }"><span class="num">{{ row.updated_at ? fmt(row.updated_at) : "—" }}</span></template>
          </el-table-column>
          <el-table-column :label="t('common.actions')" width="110" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openEdit(row)">{{ t("common.edit") }}</el-button>
              <el-button link type="danger" @click="remove(row)">{{ t("common.delete") }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>
      <div class="foot">
        <span />
        <el-pagination layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
          :current-page="state.page" :page-sizes="[20, 50, 100, 200]" @current-change="load" @size-change="onSize" />
      </div>
    </div>

    <!-- 新增 / 修改 -->
    <el-dialog v-model="dlg.visible" :title="dlg.row ? t('register.editTitle') : t('register.createTitle')" width="760px" :close-on-click-modal="false" destroy-on-close>
      <el-form label-position="top" class="reg-form" @submit.prevent>
        <el-form-item :label="t('register.order')" required class="span2">
          <el-input v-model="form.order_text" type="textarea" :autosize="{ minRows: 1, maxRows: 3 }" maxlength="500" />
        </el-form-item>
        <el-form-item :label="t('register.label')" class="span2">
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
      </el-form>
      <div v-if="dlg.row" class="muted trace">
        {{ t("register.createdBy") }} {{ who(dlg.row.created_by, dlg.row.created_name) }} · {{ fmt(dlg.row.created_at) }}
        <template v-if="dlg.row.updated_by">；{{ t("register.updatedBy") }} {{ who(dlg.row.updated_by, dlg.row.updated_name) }} · {{ fmt(dlg.row.updated_at) }}</template>
      </div>
      <template #footer>
        <el-button @click="dlg.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="dlg.saving" :disabled="!form.order_text.trim()" @click="save">{{ t("common.save") }}</el-button>
      </template>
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
/** 登记表（报表管理）：所有账户都可查看、新增、修改、删除、导入、导出，不按授权组织过滤；每行记创建 / 最后修改的人和时间。 */
import { onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import { usePageRefresh } from "@/composables/usePageRefresh";
import { downloadWithToken } from "@/utils/download";
import PageHead from "@/components/PageHead.vue";

type Row = {
  id: number; order_text: string; label_text: string; line_text: string; description: string;
  due_text: string; qc_sent_text: string; qc_ok_text: string; follow_text: string; remark: string; ver: number;
  created_by: string; created_name: string; created_at: string; updated_by: string | null; updated_name: string | null; updated_at: string | null;
};
const TEXT_KEYS = ["order_text", "label_text", "line_text", "description", "due_text", "qc_sent_text", "qc_ok_text", "follow_text", "remark"] as const;
type TextKey = (typeof TEXT_KEYS)[number];
const DATE_KEYS = ["due_text", "qc_sent_text", "qc_ok_text", "follow_text"] as const;
const DATE_LABELS: Record<(typeof DATE_KEYS)[number], string> = {
  due_text: "register.due", qc_sent_text: "register.qcSent", qc_ok_text: "register.qcOk", follow_text: "register.follow",
};

const { t } = useI18n();
const { fmt, tz } = useTime();
const f = reactive({ keyword: "", line: "", operator: "" });
const range = ref<[string, string] | null>(null);
const exporting = ref(false);

const params = () => ({
  keyword: f.keyword.trim(), line: f.line.trim(), operator: f.operator.trim(),
  from: range.value?.[0], to: range.value?.[1],
});
const { items, state, load, onSize } = usePaged<Row>((q) => api.registerList({ ...params(), ...q }), 50);

const who = (no?: string | null, name?: string | null) => [no, name].filter(Boolean).join(" ");
const isDate = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v || "");

function reset() {
  Object.assign(f, { keyword: "", line: "", operator: "" });
  range.value = null;
  load(1);
}

// ---------------- 新增 / 修改
const blank = (): Record<TextKey, string> => Object.fromEntries(TEXT_KEYS.map((k) => [k, ""])) as Record<TextKey, string>;
const form = reactive(blank());
const dlg = reactive<{ visible: boolean; saving: boolean; row: Row | null }>({ visible: false, saving: false, row: null });

function openEdit(row: Row | null) {
  dlg.row = row;
  Object.assign(form, blank(), row ? Object.fromEntries(TEXT_KEYS.map((k) => [k, row[k] ?? ""])) : {});
  dlg.visible = true;
}

async function save() {
  dlg.saving = true;
  try {
    const body = Object.fromEntries(TEXT_KEYS.map((k) => [k, form[k].trim()]));
    if (dlg.row) await api.registerUpdate(dlg.row.id, { ...body, ver: dlg.row.ver });
    else await api.registerCreate(body);
    ElMessage.success(t("common.saved"));
    dlg.visible = false;
    await load(dlg.row ? state.page : 1);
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
    await downloadWithToken(urls.registerExport(p), "登记表.xlsx");
  } catch (e: any) {
    if (e?.message) ElMessage.error(e.message);
  } finally {
    exporting.value = false;
  }
}

onMounted(() => load(1));
usePageRefresh(() => load(state.page));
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
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.6; }
</style>
