<template>
  <el-dialog v-model="visible" :title="t('box0832Imp.title')" width="640px" append-to-body :close-on-click-modal="false" :close-on-press-escape="!running" destroy-on-close>
    <div class="head">
      <span class="grow" />
      <el-button link type="primary" @click="downloadTemplate"><el-icon><Download /></el-icon><span>{{ t("box0832Imp.template") }}</span></el-button>
    </div>
    <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :disabled="running" :on-change="onPick">
      <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
      <div>{{ file ? file.name : t("box0832Imp.drop") }}</div>
    </el-upload>
    <el-alert v-if="problems.length" class="bad" type="error" show-icon :closable="false" :title="t('box0832Imp.problems')">
      <div v-for="(x, i) in problems" :key="i">{{ x }}</div>
    </el-alert>
    <p class="muted help">{{ t("box0832Imp.help") }}</p>

    <template #footer>
      <el-button :disabled="running" @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :loading="running" :disabled="!file || !!problems.length" @click="run">{{ t("box0832Imp.run") }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 0832箱号登记的导入（2026-12-24），做法同 SN号登记的导入：列名都相同直接导入；有不同的列名时先列出来，确认后才导入
 *  列名相同的列。内容有问题时全部列出来、整个文件不导入，由用户改好文件后重新选择。
 *  起止箱号由后端按文件顺序逐行生成（与「生成箱号」相同）；系统里没有的订单 PI 由后端自动新建，导入后列出来。 */
import { h, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { translateApiError } from "@/i18n";
import { downloadWithToken } from "@/utils/download";

const props = defineProps<{ newKey: () => string }>();
const emit = defineEmits<{ done: [] }>();
const { t } = useI18n();

const visible = ref(false);
const running = ref(false);
const file = ref<File | null>(null);
const problems = ref<string[]>([]);
const uploader = ref<UploadInstance>();
/** 换文件时换新；导入失败（含超时）再点一次用的还是同一个，后端不会重复登记 */
let idemKey = "";

function reset() {
  problems.value = [];
  idemKey = props.newKey();
}

function open() {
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

const lines = (xs: string[]) => h("div", { style: "max-height: 320px; overflow: auto; line-height: 1.7; word-break: break-all" }, xs.map((x) => h("div", x)));
const joined = (xs: string[]) => xs.join("、");

async function run() {
  if (!file.value || running.value) return;
  running.value = true;
  problems.value = [];
  try {
    const chk = await api.box0832ImportCheck(file.value);
    const cols = chk.ignored.length ? [t("box0832Imp.ignored", { x: joined(chk.ignored) })] : [];
    if (chk.problems.length) {
      problems.value = [...chk.problems.map((x) => translateApiError(x, x.message)), ...cols];
      return;
    }
    if (cols.length) {
      const pis = chk.new_pis.length ? [t("box0832Imp.newPis", { x: joined(chk.new_pis) })] : [];
      const ok = await ElMessageBox.confirm(lines([...cols, ...pis, t("box0832Imp.confirm", { n: chk.total, boxes: chk.boxes })]), t("box0832Imp.title"), {
        type: "warning",
        confirmButtonText: t("box0832Imp.run"),
        closeOnClickModal: false,
      }).then(() => true, () => false);
      if (!ok) return;
    }
    const r = await api.box0832Import(file.value, { file_name: file.value.name, idem_key: idemKey });
    visible.value = false;
    emit("done");
    const done = t(r.duplicate ? "box0832Imp.duplicate" : "box0832Imp.done", { n: r.imported, boxes: r.boxes });
    if (r.created.length) ElMessageBox.alert(lines([done, t("box0832Imp.created", { x: joined(r.created) })]), t("box0832Imp.title"), { type: "success" }).catch(() => {});
    else ElMessage.success(done);
  } catch {
    /* 错误已提示 */
  } finally {
    running.value = false;
  }
}

async function downloadTemplate() {
  try {
    await downloadWithToken(urls.box0832ImportTemplate(), "0832箱号登记导入模板.xlsx");
  } catch (e) {
    ElMessage.error((e as Error).message);
  }
}
</script>

<style scoped>
.head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.grow { flex: 1; }
.bad { margin-top: 10px; }
.bad :deep(.el-alert__description) { max-height: 220px; overflow: auto; line-height: 1.7; word-break: break-all; }
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.7; }
</style>
