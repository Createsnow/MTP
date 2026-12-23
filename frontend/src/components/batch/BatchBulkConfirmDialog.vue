<template>
  <!-- 处理中不让关：关掉就看不到哪些批次没成功 -->
  <el-dialog v-model="open" :title="t('batch.bulkTitle', { n: rows.length, qty: qty.toLocaleString() })" width="min(1040px, 96vw)" append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
    <el-alert type="warning" :closable="false" show-icon :title="t('batch.bulkWarn')" class="mb" />
    <el-table :data="rows" size="small" max-height="300" class="mb">
      <el-table-column prop="batch_no" :label="t('common.batchNo')" min-width="215" />
      <el-table-column :label="t('query.batchType')" width="90"><template #default="{ row }">{{ batchTypeLabel(row.batch_type) }}</template></el-table-column>
      <el-table-column :label="t('common.factory')" width="120" show-overflow-tooltip><template #default="{ row }">{{ nameOf(row.factory_code) }}</template></el-table-column>
      <el-table-column prop="pi_no" label="PI" min-width="120" show-overflow-tooltip />
      <el-table-column prop="qty" :label="t('common.qty')" width="70" align="right" />
      <!-- 失败原因完整显示（换行，不截断）：核对时要看 MES 报的是什么 -->
      <el-table-column :label="t('batch.billPush')" min-width="230">
        <template #default="{ row }"><div>{{ batchProgressLabel(row) }}</div><div class="muted">{{ row.fail_reason }}</div></template>
      </el-table-column>
      <el-table-column :label="t('batch.bulkState')" min-width="120">
        <template #default="{ row }"><span :class="row.state">{{ row.state === "error" ? row.error : t(`batch.bulkStates.${row.state}`) }}</span></template>
      </el-table-column>
    </el-table>
    <el-form label-position="top" :disabled="busy" @submit.prevent>
      <el-form-item :label="t('common.reason')" required>
        <el-input v-model="reason" type="textarea" :rows="2" maxlength="500" show-word-limit :placeholder="t('common.reasonPlaceholder')" />
      </el-form-item>
      <el-form-item :label="t('batch.basis')" required>
        <el-input v-model="basis" type="textarea" :rows="2" maxlength="500" show-word-limit :placeholder="t('batch.basisPlaceholder')" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="open = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :loading="busy" :disabled="!reason.trim() || !basis.trim()" @click="submit">{{ t("batch.bulkSubmit", { n: left }) }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 交付批次批量人工确认：原因、依据填一次，逐批调用单批的确认接口（规则见 bulkConfirm.js）。
 *  父组件用 ref 调 open(批次列表)，处理完收到 done；没成功的批次留在弹窗里，可直接再试。 */
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage } from "element-plus";
import { api } from "@/api";
import { confirmEach } from "@/bulkConfirm.js";
import { batchProgressLabel, batchTypeLabel } from "@/constants";
import { useFactories } from "@/composables/useFactories";

const emit = defineEmits<{ done: [] }>();
const { t } = useI18n();
const { nameOf } = useFactories();
const open = ref(false);
const rows = ref<any[]>([]);
const reason = ref("");
const basis = ref("");
const busy = ref(false);
const qty = computed(() => rows.value.reduce((n, b) => n + b.qty, 0));
const left = computed(() => rows.value.filter((b) => b.state !== "ok").length);

function show(list: any[]) {
  rows.value = list.map((b) => ({ ...b, state: "wait", error: "" }));
  reason.value = "";
  basis.value = "";
  open.value = true;
}

async function submit() {
  const n = rows.value.length;
  busy.value = true;
  await confirmEach(rows.value, (b) => api.confirmBatch(b.batch_no, reason.value.trim(), basis.value.trim(), true));
  busy.value = false;
  emit("done");
  rows.value = rows.value.filter((b) => b.state !== "ok");
  const bad = rows.value.length;
  if (bad) {
    ElMessage.warning(t("batch.bulkPartial", { ok: n - bad, n: bad }));
    return;
  }
  ElMessage.success(t("batch.bulkDone", { n }));
  open.value = false;
}

defineExpose({ open: show });
</script>

<style scoped>
.mb { margin-bottom: 12px; }
.ok { color: var(--el-color-success); }
.error { color: var(--el-color-danger); }
</style>
