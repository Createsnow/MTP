<template>
  <el-dialog v-model="visible" :title="t('generate.deleteTitle')" width="min(560px, 96vw)">
    <!-- 按所选物料行删（打开即列出）或按 SN 起止号删（填起止号，只填起号 = 单枚，查出后再确认）；有所选行时可切换 -->
    <el-radio-group v-if="lines.length" :model-value="mode" class="modes" @update:model-value="(v: any) => switchMode(v)">
      <el-radio-button value="LINES">{{ t("generate.deleteByLines", { n: lines.length }) }}</el-radio-button>
      <el-radio-button value="SN">{{ t("generate.deleteBySn") }}</el-radio-button>
    </el-radio-group>
    <div v-if="mode === 'SN'" class="sn-row">
      <el-input v-model="startSn" :placeholder="t('generate.deleteStartSn')" clearable class="sn-mono" @change="reset" />
      <span class="muted">~</span>
      <el-input v-model="endSn" :placeholder="t('generate.deleteEndSn')" clearable class="sn-mono" @change="reset" />
      <el-button :loading="loading" :disabled="!startSn.trim()" @click="load">{{ t("common.search") }}</el-button>
    </div>
    <!-- 双 SN：起止号可填第二 SN（2026-12-28） -->
    <p v-if="mode === 'SN' && dual" class="muted dual-hint">{{ t("generate.deleteSnDual") }}</p>
    <div v-if="info" v-loading="loading" class="info">
      <!-- 不列状态、枚数（枚数在删除按钮上）；删的是前缀最后一段时提示最大号退回到几、下次从几生成 -->
      <p v-if="info.orgs.length" class="muted">{{ t("common.factory") }}：{{ info.orgs.map((o: string) => nameOf(o)).join("、") }}</p>
      <!-- 其中 SN 导入的号：与生成的号一样删除，删后导入页不再列出、额度退回导入时的物料行 -->
      <p v-if="info.imported" class="muted">{{ t("generate.deleteImported", { n: num(info.imported) }) }}</p>
      <el-alert
        v-for="x in info.prefix_rollback || []"
        :key="x.prefix"
        type="warning"
        :closable="false"
        show-icon
        :title="t('generate.deletePrefixBack', { prefix: x.prefix, from: num(x.last_seq), to: num(x.new_last), next: num(x.next_seq) })"
      />
      <!-- 删后号已删光的单据规则、PI 默认规则自动解除（沿用 PI 默认规则、还没生成的单据一起失去规则） -->
      <el-alert v-if="info.unbind?.length" type="info" :closable="false" show-icon :title="t('generate.deleteUnbind', { list: unbindText(info.unbind) })" />
      <el-input v-model="reason" maxlength="500" show-word-limit :placeholder="t('generate.deleteReason')" />
    </div>
    <template #footer>
      <el-button @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="danger" :loading="busy" :disabled="!info?.qty" @click="submit">
        {{ t("generate.deleteBtn", { n: num(info?.qty || 0) }) }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 删号：按物料行 / 单据（打开时给出），或按 SN 起止号（弹窗里填）。生成的号与 SN 导入的号都能删（导入的号只能
 *  单枚删，起止号里有导入的号时后端拒绝）。先取确认框数据（枚数、生产组织、其中导入的枚数）再确认，
 *  弹窗只列生产组织与原因，枚数显示在删除按钮上；原因选填（不填后端记默认原因）。号的状态不限；删的是前缀最后一段时
 *  前缀最大号退回（不留空号段，确认框提示退回到几、下次从几生成），删中间或前面的号留下空号段。
 *  删后号已删光的规则登记自动解除，确认框列出（unbind）。
 *  父组件用 ref 调 open({ lines }) 或 open({ sn: true })，完成后收到 done（带删后的空号段）。 */
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage } from "element-plus";
import { api } from "@/api";
import { useFactories } from "@/composables/useFactories";
import { num } from "./format";

type LineRef = { bill_no: string; seq: number };

const props = defineProps<{ pi: string; dual?: boolean }>();
const emit = defineEmits<{ done: [result: any] }>();

const { t } = useI18n();
const { nameOf } = useFactories();
const visible = ref(false);
const mode = ref<"LINES" | "SN">("LINES");
const lines = ref<LineRef[]>([]);
const startSn = ref("");
const endSn = ref("");
const reason = ref("");
const info = ref<any>(null);
const loading = ref(false);
const busy = ref(false);

function body() {
  return mode.value === "SN"
    ? { pi_no: props.pi, start_sn: startSn.value.trim(), end_sn: endSn.value.trim() || null }
    : { pi_no: props.pi, lines: lines.value };
}

function reset() {
  info.value = null;
}

type Unbind = { slot: number; pi_no: string; bill_no: string | null; prefix: string };

/** 删后自动解除的登记：PI 默认规则 / 单据规则（第二 SN 另标出） */
function unbindText(xs: Unbind[]) {
  return xs
    .map((x) => {
      const slot = x.slot === 2 ? t("generate.unbindSecond") : "";
      return x.bill_no
        ? t("generate.unbindBill", { slot, bill: x.bill_no, prefix: x.prefix })
        : t("generate.unbindPi", { slot, prefix: x.prefix });
    })
    .join("；");
}

async function load() {
  loading.value = true;
  try {
    info.value = await api.genDeletePreview(body());
  } catch {
    info.value = null;
  } finally {
    loading.value = false;
  }
}

function switchMode(m: "LINES" | "SN") {
  mode.value = m;
  info.value = null;
  if (m === "LINES") load();
}

/** lines 为空或给了 sn 时按 SN 起止号删；否则按所选物料行删（可切到按 SN 起止号）。 */
function open(opts: { lines?: LineRef[]; sn?: boolean }) {
  lines.value = (opts.lines || []).map((x) => ({ bill_no: x.bill_no, seq: x.seq }));
  mode.value = opts.sn || !lines.value.length ? "SN" : "LINES";
  startSn.value = "";
  endSn.value = "";
  reason.value = "";
  info.value = null;
  visible.value = true;
  if (mode.value === "LINES") load();
}

async function submit() {
  busy.value = true;
  try {
    const r = await api.genDelete({ ...body(), reason: reason.value.trim() || null });
    ElMessage.success(t("generate.deletedN", { n: num(r.qty), no: r.del_no }));
    visible.value = false;
    emit("done", r);
  } finally {
    busy.value = false;
  }
}

defineExpose({ open });
</script>

<style scoped>
.modes { margin-bottom: 12px; }
.sn-row { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.dual-hint { margin: -4px 0 10px; font-size: 12px; }
.info { display: flex; flex-direction: column; gap: 8px; }
.info p { margin: 0; }
.sn-mono :deep(input) { font-family: var(--app-mono, monospace); }
</style>
