<template>
  <!-- 处理中不让关：关掉就看不到哪些单据没成功 -->
  <el-dialog v-model="open" :title="t('batch.billConfirm')" width="min(1400px, 96vw)" top="6vh" append-to-body
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
    <template v-if="!checking">
      <el-alert type="warning" :closable="false" show-icon :title="t('batch.billPickTip')" class="mb" />
      <div class="toolbar">
        <FactorySelect v-if="store.multiScope" v-model="f.factory_code" scoped clearable />
        <el-input v-model="f.pi" placeholder="PI" clearable @keyup.enter="load(1)" />
        <el-input v-model="f.bill_no" :placeholder="t('common.billNo')" clearable @keyup.enter="load(1)" />
        <el-button type="primary" @click="load(1)">{{ t("common.search") }}</el-button>
      </div>
      <el-table v-loading="state.loading" :data="items" size="small" max-height="380" :empty-text="t('batch.billEmpty')">
        <el-table-column width="40" align="center">
          <template #header>
            <el-checkbox size="small" :model-value="!!pickedHere && pickedHere === pickables.length" :indeterminate="!!pickedHere && pickedHere < pickables.length"
              :disabled="!pickables.length" @change="(v: any) => pick(pickables, !!v)" />
          </template>
          <template #default="{ row }">
            <el-checkbox size="small" :model-value="picked.has(billKey(row))" :disabled="!pickable(row)" @change="(v: any) => pick([row], !!v)" />
          </template>
        </el-table-column>
        <el-table-column prop="bill_no" :label="t('common.billNo')" min-width="140" />
        <el-table-column prop="pi_no" label="PI" min-width="130" />
        <el-table-column :label="t('common.factory')" width="110" show-overflow-tooltip><template #default="{ row }">{{ nameOf(row.factory_code) }}</template></el-table-column>
        <el-table-column prop="pushed" :label="t('batch.billPushed')" width="80" align="right" />
        <el-table-column prop="todo" :label="t('batch.billTodo')" width="80" align="right" />
        <el-table-column :label="t('batch.billExpect')" width="90" align="right"><template #default="{ row }"><b>{{ row.block ? "—" : row.expect }}</b></template></el-table-column>
        <el-table-column :label="t('batch.billSkipped')" min-width="120">
          <template #default="{ row }">
            <template v-for="k in SKIPPED" :key="k"><div v-if="row[k]">{{ t(`batch.billSkip.${k}`, { n: row[k] }) }}</div></template>
          </template>
        </el-table-column>
        <el-table-column :label="t('query.pushCount')" width="130" align="center"><template #default="{ row }">{{ row.push_count }} / {{ row.repush_count }}</template></el-table-column>
        <!-- 失败原因完整显示（换行，不截断） -->
        <el-table-column :label="t('query.failReason')" min-width="260">
          <template #default="{ row }">
            <div>{{ row.fail_reason }}</div>
            <div v-if="row.block" class="error">{{ t(`batch.billBlock.${row.block}`, { no: row.batch_no }) }}</div>
            <div v-else-if="row.deleted" class="error">{{ t("batch.billDeleted", { n: row.deleted }) }}</div>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination class="pager" layout="total, sizes, prev, pager, next" :total="state.total" :page-size="state.pageSize"
        :current-page="state.page" :page-sizes="[20, 50, 100, 200]" @current-change="load" @size-change="onSize" />
    </template>
    <template v-else>
      <el-alert type="warning" :closable="false" show-icon :title="t('batch.billWarn')" class="mb" />
      <el-table :data="rows" size="small" max-height="300" class="mb">
        <el-table-column prop="bill_no" :label="t('common.billNo')" min-width="150" />
        <el-table-column prop="pi_no" label="PI" min-width="130" />
        <el-table-column :label="t('common.factory')" min-width="120" show-overflow-tooltip><template #default="{ row }">{{ nameOf(row.factory_code) }}</template></el-table-column>
        <el-table-column prop="pushed" :label="t('batch.billPushed')" width="90" align="right" />
        <el-table-column prop="todo" :label="t('batch.billTodo')" width="90" align="right" />
        <el-table-column :label="t('batch.billExpect')" width="100" align="right"><template #default="{ row }"><b>{{ row.expect }}</b></template></el-table-column>
        <el-table-column :label="t('batch.bulkState')" min-width="230">
          <template #default="{ row }">
            <div :class="row.state">{{ stateText(row) }}</div>
            <div v-if="row.deleted && row.state === 'wait'" class="error">{{ t("batch.billDeleted", { n: row.deleted }) }}</div>
          </template>
        </el-table-column>
      </el-table>
      <el-form label-position="top" :disabled="busy" @submit.prevent>
        <el-form-item :label="t('common.reason')" required>
          <el-input v-model="reason" type="textarea" :rows="2" maxlength="500" show-word-limit :placeholder="t('common.reasonPlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('batch.basis')" required>
          <el-input v-model="basis" type="textarea" :rows="2" maxlength="500" show-word-limit :placeholder="t('batch.basisPlaceholder')" />
        </el-form-item>
        <el-checkbox v-model="checked" class="checked">{{ t("batch.billChecked") }}</el-checkbox>
      </el-form>
    </template>
    <template #footer>
      <template v-if="!checking">
        <el-button @click="open = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :disabled="!picked.size" @click="toCheck">{{ t("batch.billNext", { n: picked.size }) }}</el-button>
      </template>
      <template v-else>
        <el-button :disabled="busy" @click="back">{{ t("batch.billBack") }}</el-button>
        <el-button type="primary" :loading="busy" :disabled="!todo.length || !checked || !reason.trim() || !basis.trim()" @click="submit">
          {{ t("batch.billSubmit", { n: todo.length, qty: todo.reduce((n, r) => n + r.left, 0).toLocaleString() }) }}
        </el-button>
      </template>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/** 交付批次「按单据人工确认」：先勾选在 MES 按单据编号核对过枚数的单据，再填原因、依据一次确认。
 *  逐张 PI 调用后端（规则见 billConfirm.js）。父组件用 ref 调 open(初始筛选)，处理过收到 done；没处理完的留在弹窗里。 */
import { computed, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage } from "element-plus";
import { api } from "@/api";
import { billKey, confirmBills } from "@/billConfirm.js";
import { useFactories } from "@/composables/useFactories";
import { usePaged } from "@/composables/usePaged";
import { useAuthStore } from "@/stores/auth";
import type { StuckBill } from "@/types/api";
import FactorySelect from "@/components/FactorySelect.vue";
import { trimmed } from "@/views/query/filters";

/** 核对、确认这一步的行：left 还没确认的枚数，其余见 billConfirm.js */
type Row = StuckBill & { left: number; state: "wait" | "doing" | "ok" | "part" | "error"; error: string; missed?: number };
/** 单据里不处理的号 */
const SKIPPED = ["pending", "suspended", "other"] as const;

const emit = defineEmits<{ done: [] }>();
const { t } = useI18n();
const store = useAuthStore();
const { nameOf } = useFactories();

const open = ref(false);
/** 第一步勾选单据，第二步（checking）核对、确认 */
const checking = ref(false);
const f = reactive({ factory_code: "", pi: "", bill_no: "" });
const { items, state, load, onSize } = usePaged<StuckBill>((q) => api.deliveryBills({ ...trimmed(f), ...q }));

/** 勾选跨页保留；重新查到的换成新数，不能再勾选的去掉 */
const picked = ref(new Map<string, StuckBill>());
const pickable = (r: StuckBill) => !r.block && store.canWrite(r.factory_code);
const pickables = computed(() => items.value.filter(pickable));
const pickedHere = computed(() => pickables.value.filter((r) => picked.value.has(billKey(r))).length);
function pick(list: StuckBill[], on: boolean) {
  for (const r of list) {
    if (on) picked.value.set(billKey(r), r);
    else picked.value.delete(billKey(r));
  }
}
watch(() => items.value, (list) => {
  for (const r of list) if (picked.value.has(billKey(r))) pick([r], pickable(r));
});

const rows = ref<Row[]>([]);
const todo = computed(() => rows.value.filter((r) => r.left));
const reason = ref("");
const basis = ref("");
const checked = ref(false);
const busy = ref(false);

function show(init: { factory_code: string; pi: string }) {
  Object.assign(f, { bill_no: "", ...init });
  picked.value.clear();
  rows.value = [];
  reason.value = basis.value = "";
  checking.value = false;
  open.value = true;
  load(1);
}

function toCheck() {
  rows.value = [...picked.value.values()].map((r) => ({ ...r, left: r.todo, state: "wait", error: "" }));
  checked.value = false;
  checking.value = true;
}

/** 处理过以后各数都变了：回到勾选时清空勾选，重新查 */
function back() {
  if (rows.value.some((r) => r.state !== "wait")) picked.value.clear();
  checking.value = false;
  load();
}

function stateText(r: Row) {
  if (r.state === "error") return r.error;
  if (r.state === "part") return t("batch.billPart", { n: r.missed });
  if (r.state === "doing" && r.left && r.left < r.todo) return t("batch.billDoing", { n: r.left });
  return t(`batch.bulkStates.${r.left ? r.state : "ok"}`);
}

async function submit() {
  busy.value = true;
  const qty = await confirmBills(todo.value, (factory_code, pi, bills) =>
    api.confirmBills({ factory_code, pi, bills, reason: reason.value.trim(), basis: basis.value.trim() }, true));
  busy.value = false;
  emit("done");
  const n = rows.value.length;
  rows.value = rows.value.filter((r) => r.state !== "ok");
  const bad = rows.value.length;
  if (bad) {
    ElMessage.warning(t("batch.billPartial", { qty: qty.toLocaleString(), n: bad }));
    return;
  }
  ElMessage.success(t("batch.billDone", { n, qty: qty.toLocaleString() }));
  open.value = false;
}

defineExpose({ open: show });
</script>

<style scoped>
.mb { margin-bottom: 12px; }
.checked { height: auto; white-space: normal; }
.ok { color: var(--el-color-success); }
.error, .part { color: var(--el-color-danger); }
</style>
