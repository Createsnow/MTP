<template>
  <!-- 月度生成目标（只有系统管理员可打开）：组织 × 12 个月，留空 = 不设目标；只提交改过的格子 -->
  <el-dialog v-model="visible" :title="t('dashboard.target.title')" width="min(1260px, 96vw)" top="6vh" destroy-on-close>
    <div class="toolbar">
      <span>{{ t("dashboard.target.year") }}</span>
      <el-input-number v-model="year" :min="2000" :max="2100" :controls="true" size="small" @change="load" />
      <span class="muted">{{ t("dashboard.target.hint") }}</span>
    </div>
    <el-table :data="rows" size="small" border v-loading="loading" max-height="60vh">
      <el-table-column :label="t('common.factory')" min-width="150" fixed show-overflow-tooltip>
        <template #default="{ row }">
          <div class="strong">{{ row.factory_name }}</div>
          <el-button link type="primary" size="small" @click="fillYear(row)">{{ t("dashboard.target.fill") }}</el-button>
        </template>
      </el-table-column>
      <el-table-column v-for="m in 12" :key="m" :label="t('dashboard.target.month', { m })" width="74" align="center">
        <template #default="{ row }">
          <el-input v-model="row.months[m]" size="small" class="cell" :class="{ changed: isChanged(row, m) }" inputmode="numeric"
            @input="(v: string) => (row.months[m] = v.replace(/\D/g, '').slice(0, 13))" />
        </template>
      </el-table-column>
      <el-table-column :label="t('dashboard.target.total')" width="100" align="right" fixed="right">
        <template #default="{ row }"><span class="num strong">{{ rowTotal(row).toLocaleString() }}</span></template>
      </el-table-column>
    </el-table>
    <template #footer>
      <span class="muted foot">{{ t("dashboard.target.changed", { n: changes.length }) }}</span>
      <el-button @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :disabled="!changes.length" :loading="saving" @click="save">{{ t("common.save") }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage } from "element-plus";
import { api } from "@/api";

type Row = { factory_code: string; factory_name: string; months: Record<number, string>; orig: Record<number, string> };
const emit = defineEmits<{ saved: [] }>();
const { t } = useI18n();
const visible = ref(false);
const loading = ref(false);
const saving = ref(false);
const year = ref(new Date().getFullYear());
const rows = ref<Row[]>([]);

const val = (s: string | undefined) => (s ? Number(s) : 0);
const isChanged = (r: Row, m: number) => val(r.months[m]) !== val(r.orig[m]);
const rowTotal = (r: Row) => Object.values(r.months).reduce((a, s) => a + val(s), 0);
const changes = computed(() =>
  rows.value.flatMap((r) =>
    Array.from({ length: 12 }, (_, i) => i + 1)
      .filter((m) => isChanged(r, m))
      .map((m) => ({ factory_code: r.factory_code, month: m, target_qty: val(r.months[m]) })),
  ),
);

function fillYear(r: Row) {
  const first = Array.from({ length: 12 }, (_, i) => r.months[i + 1]).find((s) => !!s) || "";
  for (let m = 1; m <= 12; m++) r.months[m] = first;
}

async function load() {
  loading.value = true;
  try {
    apply(await api.genTargets(year.value));
  } finally {
    loading.value = false;
  }
}
function apply(d: any) {
  const by: Record<string, Record<string, number>> = {};
  for (const it of d.items || []) by[it.factory_code] = it.months;
  const codes = new Set((d.factories || []).map((f: any) => f.factory_code));
  // 已停用但有目标的组织也列出来，方便清除
  const extra = (d.items || []).filter((it: any) => !codes.has(it.factory_code)).map((it: any) => ({ factory_code: it.factory_code, factory_name: it.factory_code }));
  rows.value = [...(d.factories || []), ...extra].map((f: any) => {
    const months: Record<number, string> = {};
    for (let m = 1; m <= 12; m++) months[m] = by[f.factory_code]?.[m] ? String(by[f.factory_code][m]) : "";
    return { factory_code: f.factory_code, factory_name: f.factory_name || f.factory_code, months, orig: { ...months } };
  });
}
async function save() {
  saving.value = true;
  try {
    const d = await api.saveGenTargets({ year: year.value, items: changes.value });
    apply(d);
    ElMessage.success(t("dashboard.target.saved", { n: d.changed }));
    emit("saved");
  } finally {
    saving.value = false;
  }
}
function open() {
  visible.value = true;
  load();
}
defineExpose({ open });
</script>

<style scoped>
.cell :deep(.el-input__inner) { text-align: right; font-variant-numeric: tabular-nums; }
.cell.changed :deep(.el-input__wrapper) { box-shadow: 0 0 0 1px var(--el-color-warning) inset; background: #fffbeb; }
.strong { font-weight: 600; }
.foot { margin-right: 12px; }
</style>
