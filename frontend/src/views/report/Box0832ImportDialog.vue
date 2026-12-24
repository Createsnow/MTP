<template>
  <el-dialog v-model="visible" :title="t('box0832Imp.title')" width="680px" append-to-body :close-on-click-modal="false" :close-on-press-escape="!running" destroy-on-close>
    <div class="head">
      <span class="grow" />
      <el-button link type="primary" @click="downloadTemplate"><el-icon><Download /></el-icon><span>{{ t("box0832Imp.template") }}</span></el-button>
    </div>
    <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :disabled="running" :on-change="onPick">
      <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
      <div>{{ file ? file.name : t("box0832Imp.drop") }}</div>
    </el-upload>
    <el-alert v-if="problems.length" class="note" type="error" show-icon :closable="false" :title="t('box0832Imp.problems')">
      <div v-for="(x, i) in problems" :key="i">{{ x }}</div>
    </el-alert>
    <el-alert v-if="warnings.length" class="note" type="warning" show-icon :closable="false" :title="t('box0832Imp.warnings')">
      <div v-for="(x, i) in warnings" :key="i">{{ x }}</div>
    </el-alert>
    <p class="muted help">{{ t("box0832Imp.help") }}</p>

    <template #footer>
      <el-button :disabled="running" @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button :type="confirm ? 'warning' : 'primary'" :loading="running" :disabled="!file || !!problems.length" @click="run">
        {{ t(confirm ? "box0832Imp.asIs" : "box0832Imp.run") }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 0832箱号登记的导入（2026-12-24），做法同 SN号登记的导入：列名都相同直接导入；有不同的列名时先列出来，确认后才导入
 *  列名相同的列。起止箱号按文件登记，不由系统生成：
 *  - 须改的问题（红色）：整个文件不导入，由用户改好文件后重新选择；
 *  - 箱号与编号规则不一致（黄色：没有接着排、与已有箱号重复、箱数对不上）：可改文件，或点「按文件原样导入」，
 *    带检查给的 confirm 导入；检查之后情况有变化（别人刚登记了这张 PI 等）时后端不导入，这里重新检查、请用户再确认。
 *  系统里没有的订单 PI 由后端自动新建，导入后列出来。 */
import { h, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import { ApiError } from "@/api/http";
import { translateApiError } from "@/i18n";
import type { Box0832ImportCheck, Box0832ImportNote } from "@/types/api";
import { downloadWithToken } from "@/utils/download";

const props = defineProps<{ newKey: () => string }>();
const emit = defineEmits<{ done: [] }>();
const { t } = useI18n();

const visible = ref(false);
const running = ref(false);
const file = ref<File | null>(null);
const problems = ref<string[]>([]);
const warnings = ref<string[]>([]);
/** 箱号有不一致时检查给的确认摘要：有值时按钮为「按文件原样导入」，点了带上它导入 */
const confirm = ref("");
const uploader = ref<UploadInstance>();
/** 最近一次检查的结果（换文件时清空） */
let checked: Box0832ImportCheck | null = null;
/** 换文件时换新；导入失败（含超时）再点一次用的还是同一个，后端不会重复登记 */
let idemKey = "";

function reset() {
  problems.value = [];
  warnings.value = [];
  confirm.value = "";
  checked = null;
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
const texts = (xs: Box0832ImportNote[], total: number) => [
  ...xs.map((x) => translateApiError(x, x.message)),
  ...(total > xs.length ? [t("box0832Imp.more", { n: total })] : []),
];

/** 检查文件（不写库），列出须改的问题和箱号的不一致。 */
async function inspect(f: File): Promise<Box0832ImportCheck> {
  const r = await api.box0832ImportCheck(f);
  const cols = r.ignored.length ? [t("box0832Imp.ignored", { x: joined(r.ignored) })] : [];
  problems.value = r.problems.length ? [...texts(r.problems, r.problem_count), ...cols] : [];
  warnings.value = texts(r.warnings, r.warning_count);
  confirm.value = r.confirm;
  checked = r;
  return r;
}

async function run() {
  const f = file.value;
  if (!f || running.value) return;
  running.value = true;
  let sent = false;
  try {
    // 第一次点先检查：有须改的问题时停下；箱号有不一致时列出来，按钮换成「按文件原样导入」，等用户再点
    let chk = checked;
    if (!chk) {
      chk = await inspect(f);
      if (chk.problems.length || chk.confirm) return;
    }
    if (chk.ignored.length) {
      const pis = chk.new_pis.length ? [t("box0832Imp.newPis", { x: joined(chk.new_pis) })] : [];
      const cols = t("box0832Imp.ignored", { x: joined(chk.ignored) });
      const ok = await ElMessageBox.confirm(lines([cols, ...pis, t("box0832Imp.confirm", { n: chk.total, boxes: chk.boxes })]), t("box0832Imp.title"), {
        type: "warning",
        confirmButtonText: t(confirm.value ? "box0832Imp.asIs" : "box0832Imp.run"),
        closeOnClickModal: false,
      }).then(() => true, () => false);
      if (!ok) return;
    }
    sent = true;
    const r = await api.box0832Import(f, { file_name: f.name, idem_key: idemKey, confirm: confirm.value || undefined });
    visible.value = false;
    emit("done");
    const done = [t(r.duplicate ? "box0832Imp.duplicate" : "box0832Imp.done", { n: r.imported, boxes: r.boxes })];
    if (r.as_is) done.push(t("box0832Imp.asIsDone", { n: r.as_is }));
    if (r.created.length) done.push(t("box0832Imp.created", { x: joined(r.created) }));
    if (done.length > 1) ElMessageBox.alert(lines(done), t("box0832Imp.title"), { type: "success" }).catch(() => {});
    else ElMessage.success(done[0]);
  } catch (e) {
    // 导入时发现检查之后情况有变化（别人刚登记了、结单了这张 PI 等）：错误已提示；重新检查，按新的结果改文件或再确认
    if (sent && e instanceof ApiError && e.code?.startsWith("REPORT_BOX_IMPORT_")) await inspect(f).catch(() => undefined);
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
.note { margin-top: 10px; }
.note :deep(.el-alert__description) { max-height: 220px; overflow: auto; line-height: 1.7; word-break: break-all; }
.help { margin: 10px 0 0; font-size: 12px; line-height: 1.7; }
</style>
