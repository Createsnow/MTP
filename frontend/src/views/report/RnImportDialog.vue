<template>
  <el-dialog v-model="visible" :title="t('rnImp.title')" width="640px" append-to-body :close-on-click-modal="false" :close-on-press-escape="!running" destroy-on-close>
    <div class="head">
      <label class="org">
        <span>{{ t("rn.org") }}</span>
        <el-select v-if="factories.length > 1" v-model="org" class="w-org" filterable :disabled="running" @change="reset">
          <el-option v-for="f in factories" :key="f.code" :value="f.code" :label="f.name || f.code" />
        </el-select>
        <b v-else>{{ factories[0]?.name || factories[0]?.code }}</b>
      </label>
      <span class="grow" />
      <el-button link type="primary" @click="downloadTemplate"><el-icon><Download /></el-icon><span>{{ t("rnImp.template") }}</span></el-button>
    </div>
    <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :disabled="running" :on-change="onPick">
      <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
      <div>{{ file ? file.name : t("rnImp.drop") }}</div>
    </el-upload>
    <el-alert v-if="problems.length" class="bad" type="error" show-icon :closable="false" :title="t('rnImp.problems')">
      <div v-for="(x, i) in problems" :key="i">{{ x }}</div>
      <el-button size="small" @click="emit('options')">{{ t("rn.options") }}</el-button>
    </el-alert>
    <p class="muted help">{{ t("rnImp.help") }}</p>

    <template #footer>
      <el-button :disabled="running" @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :loading="running" :disabled="!file" @click="run">{{ t("rnImp.run") }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 报告命名排号的导入（2026-12-24），做法同 SN号登记的导入：列名都相同直接导入；有不同的列名时先列出来，确认后才导入
 *  列名相同的列。工厂位置、文件类型、模式有系统里没有的值时不导入，列出来由用户先在「选项设置」里增加，再点「确定导入」。
 *  没有名称和流水号的行不自动排号：列出来，确认后才由系统排。跳过的行与没登记的格子，导入后说明原因。 */
import { h, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { translateApiError } from "@/i18n";
import type { RnFactory, RnImportCheck } from "@/types/api";
import { downloadWithToken } from "@/utils/download";

const props = defineProps<{ factories: RnFactory[]; factory: string; newKey: () => string }>();
const emit = defineEmits<{ done: []; options: [] }>();
const { t } = useI18n();

const visible = ref(false);
const running = ref(false);
const org = ref("");
const file = ref<File | null>(null);
const problems = ref<string[]>([]);
const uploader = ref<UploadInstance>();
/** 换文件、换组织时换新；导入失败（含超时）再点一次用的还是同一个，后端不会重复排号 */
let idemKey = "";

function reset() {
  problems.value = [];
  idemKey = props.newKey();
}

function open() {
  org.value = props.factory || props.factories[0]?.code || "";
  file.value = null;
  reset();
  visible.value = true;
}
defineExpose({ open });

function onPick(f: UploadFile) {
  uploader.value?.clearFiles();
  file.value = f.raw ?? null;
  reset();
}

/** 按行的提示，原因相同的行合成一条 */
function notesOf(chk: RnImportCheck): string[] {
  const by = new Map<string, { rows: number[]; skipped: boolean; why: string }>();
  for (const x of chk.notes) {
    const why = translateApiError(x, x.message);
    const k = `${x.skipped}|${why}`;
    if (!by.has(k)) by.set(k, { rows: [], skipped: x.skipped, why });
    by.get(k)!.rows.push(x.row);
  }
  return [...by.values()].map((g) => t(g.skipped ? "rnImp.rowSkipped" : "rnImp.rowNote", { rows: g.rows.join("、"), why: g.why }));
}

const lines = (xs: string[]) => h("div", { style: "max-height: 320px; overflow: auto; line-height: 1.7; word-break: break-all" }, xs.map((x) => h("div", x)));

async function run() {
  if (!file.value || running.value) return;
  running.value = true;
  problems.value = [];
  try {
    const chk = await api.rnImportCheck(file.value, org.value);
    const cols = chk.ignored.length ? [t("rnImp.ignored", { x: chk.ignored.join("、") })] : [];
    if (cols.length && chk.missing.length) cols.push(t("rnImp.missing", { x: chk.missing.join("、") }));
    if (chk.problems.length) {
      problems.value = [...chk.problems.map((x) => translateApiError(x, x.message)), ...cols];
      return;
    }
    const notes = notesOf(chk);
    if (!chk.new) {
      ElMessageBox.alert(lines([t("rnImp.none"), ...notes, ...cols]), t("rnImp.title"), { type: "warning" }).catch(() => {});
      return;
    }
    const autos = chk.auto ? [t("rnImp.auto", { n: chk.auto }), ...chk.auto_rows.map((x) => t("rnImp.autoRow", { row: x.row, name: x.name }))] : [];
    if (chk.auto > chk.auto_rows.length) autos.push("…");
    if (cols.length || autos.length) {
      const ask = t(cols.length ? "rnImp.confirm" : "rnImp.confirmAuto", { n: chk.new });
      const ok = await ElMessageBox.confirm(lines([...cols, ...autos, ask]), t("rnImp.title"), {
        type: "warning",
        confirmButtonText: t("rnImp.run"),
        closeOnClickModal: false,
      }).then(() => true, () => false);
      if (!ok) return;
    }
    const r = await api.rnImport(file.value, { factory_code: org.value, file_name: file.value.name, idem_key: idemKey, auto: chk.auto > 0 });
    visible.value = false;
    emit("done");
    const done = r.skipped ? t("rnImp.doneSkipped", { n: r.imported, skipped: r.skipped }) : t("rnImp.done", { n: r.imported });
    if (notes.length) ElMessageBox.alert(lines([done, ...notes]), t("rnImp.title"), { type: "success" }).catch(() => {});
    else ElMessage.success(done);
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
.bad { margin-top: 10px; }
.bad :deep(.el-alert__description) { max-height: 220px; overflow: auto; line-height: 1.7; word-break: break-all; }
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.7; }
</style>
