<template>
  <el-dialog v-model="visible" :title="t('rnImp.title')" width="min(1240px, 96vw)" append-to-body :close-on-click-modal="false" :close-on-press-escape="!running" destroy-on-close>
    <div class="head">
      <label class="org">
        <span>{{ t("rn.org") }}</span>
        <el-select v-if="factories.length > 1" v-model="org" class="w-org" filterable :disabled="running" @change="check">
          <el-option v-for="f in factories" :key="f.code" :value="f.code" :label="f.name || f.code" />
        </el-select>
        <b v-else>{{ factories[0]?.name || factories[0]?.code }}</b>
      </label>
      <span class="grow" />
      <el-button link type="primary" @click="downloadTemplate"><el-icon><Download /></el-icon><span>{{ t("rnImp.template") }}</span></el-button>
    </div>
    <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :disabled="running" :on-change="onPick" :class="{ slim: !!result }">
      <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
      <div>{{ file ? file.name : t("rnImp.drop") }}</div>
    </el-upload>
    <p class="muted help">{{ t("rnImp.help") }}</p>

    <div v-if="checking" class="muted">{{ t("rnImp.checking") }}</div>
    <template v-else-if="result">
      <el-alert v-if="result.ignored.length" class="tip" type="warning" show-icon :closable="false" :title="t('rnImp.ignored', { x: result.ignored.join('、') })" />
      <el-alert v-if="result.missing.length" class="tip" type="info" show-icon :closable="false" :title="t('rnImp.missing', { x: result.missing.join('、') })" />
      <el-alert v-if="notes.length" class="tip" type="info" show-icon :closable="false">
        <div class="notes"><div v-for="(x, i) in notes" :key="i">{{ x }}</div></div>
      </el-alert>
      <div class="sum">
        <span>{{ t("rnImp.nNew", { n: result.new }) }}<template v-if="result.auto">{{ t("rnImp.nAuto", { n: result.auto }) }}</template></span>
        <span v-if="result.skipped" class="muted">{{ t("rnImp.nSkipped", { n: result.skipped }) }}</span>
      </div>
      <el-table :data="result.rows" size="small" border max-height="340">
        <el-table-column prop="row" :label="t('rnImp.row')" width="60" align="center" />
        <el-table-column v-for="c in columns" :key="c.key" :prop="c.key" :label="t(c.label)" :min-width="c.width" :align="c.left ? 'left' : 'center'" show-overflow-tooltip />
      </el-table>
      <div v-if="result.new > result.rows.length" class="muted listed">{{ t("rnImp.listed", { n: result.rows.length }) }}</div>
    </template>

    <template #footer>
      <el-button :disabled="running" @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :loading="running" :disabled="!file || checking || !result?.new" @click="run">
        {{ result?.new ? t("rnImp.runN", { n: result.new }) : t("rnImp.run") }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 报告命名排号的导入（2026-12-24）：选文件即由后端检查列名（不写库）。
 *  列名相同的列导入数据，列名不同的列提示不能导入；表格里是将登记的内容，跳过的行在表格上方说明。 */
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { translateApiError } from "@/i18n";
import type { RnFactory, RnImportCheck, RnImportRow } from "@/types/api";
import { downloadWithToken } from "@/utils/download";

const props = defineProps<{ factories: RnFactory[]; factory: string; newKey: () => string }>();
const emit = defineEmits<{ done: [] }>();
const { t } = useI18n();

/** 顺序同列表页。名称、周流水号文件里没有时由系统拼出、排出，所以总是显示；其余只显示能导入的列 */
const COLUMNS: { key: keyof RnImportRow; label: string; width: number; left?: boolean }[] = [
  { key: "location", label: "rn.location", width: 80 },
  { key: "file_type", label: "rn.fileType", width: 100 },
  { key: "mode_type", label: "rn.mode", width: 80 },
  { key: "extra", label: "rn.extra", width: 90 },
  { key: "year", label: "rn.year", width: 56 },
  { key: "month", label: "rn.month", width: 52 },
  { key: "week", label: "rn.week", width: 52 },
  { key: "day", label: "rn.day", width: 52 },
  { key: "serial", label: "rn.serial", width: 84 },
  { key: "name", label: "rn.name", width: 200, left: true },
  { key: "creator", label: "rn.creator", width: 110, left: true },
  { key: "created_at", label: "rn.createdAt", width: 150, left: true },
];
const visible = ref(false);
const checking = ref(false);
const running = ref(false);
const org = ref("");
const file = ref<File | null>(null);
const result = ref<RnImportCheck | null>(null);
const uploader = ref<UploadInstance>();
const columns = computed(() => COLUMNS.filter((c) => c.key === "name" || c.key === "serial" || result.value?.columns.includes(c.key)));
/** 原因相同的行合成一条 */
const notes = computed(() => {
  const by = new Map<string, { rows: number[]; skipped: boolean; why: string }>();
  for (const x of result.value?.notes ?? []) {
    const why = translateApiError(x, x.message);
    const k = `${x.skipped}|${why}`;
    if (!by.has(k)) by.set(k, { rows: [], skipped: x.skipped, why });
    by.get(k)!.rows.push(x.row);
  }
  return [...by.values()].map((g) => t(g.skipped ? "rnImp.rowSkipped" : "rnImp.rowNote", { rows: g.rows.join("、"), why: g.why }));
});
/** 换文件、换组织时换新；导入失败（含超时）再点一次用的还是同一个，后端不会重复排号 */
let idemKey = "";
let checkNo = 0;

function open() {
  org.value = props.factory || props.factories[0]?.code || "";
  file.value = null;
  result.value = null;
  visible.value = true;
}
defineExpose({ open });

function onPick(f: UploadFile) {
  uploader.value?.clearFiles();
  file.value = f.raw ?? null;
  check();
}

async function check() {
  result.value = null;
  if (!file.value) return;
  idemKey = props.newKey();
  const no = ++checkNo;
  checking.value = true;
  try {
    const r = await api.rnImportCheck(file.value, org.value);
    if (no === checkNo) result.value = r;
  } catch {
    if (no === checkNo) file.value = null; // 错误已提示；改好后重新选文件
  } finally {
    if (no === checkNo) checking.value = false;
  }
}

async function run() {
  if (!file.value || running.value) return;
  running.value = true;
  try {
    const r = await api.rnImport(file.value, { factory_code: org.value, file_name: file.value.name, idem_key: idemKey });
    ElMessage.success(r.skipped ? t("rnImp.doneSkipped", { n: r.imported, skipped: r.skipped }) : t("rnImp.done", { n: r.imported }));
    visible.value = false;
    emit("done");
  } catch {
    /* 错误已提示 */
  } finally {
    running.value = false;
  }
}

async function downloadTemplate() {
  try {
    await downloadWithToken(urls.rnImportTemplate(), "报告命名排号导入模板.xlsx");
  } catch (e) {
    ElMessage.error((e as Error).message);
  }
}
</script>

<style scoped>
.head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.org { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.w-org { width: 220px; }
.grow { flex: 1; }
.slim :deep(.el-upload-dragger) { padding: 8px 16px; display: flex; align-items: center; justify-content: center; gap: 8px; }
.slim :deep(.el-icon--upload) { font-size: 22px; margin: 0; }
.help { margin: 8px 0 10px; font-size: 12px; line-height: 1.7; }
.sum { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: 13px; }
.tip { margin-bottom: 8px; }
.notes { max-height: 88px; overflow: auto; line-height: 1.6; }
.listed { margin-top: 6px; font-size: 12px; }
</style>
