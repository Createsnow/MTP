<template>
  <!-- 导入单展开：逐枚列出这次导入的号（导入时的各列 + 当前状态），分页；筛选沿用页面上的 PI、单据编号、SN -->
  <div class="items">
    <el-table v-loading="list.state.loading" :data="list.items.value" size="small" :empty-text="t('snImport.empty')">
      <el-table-column :label="t('common.sn')" min-width="150">
        <template #default="{ row }"><span class="sn-mono">{{ row.sn }}</span></template>
      </el-table-column>
      <el-table-column v-if="(list.items.value || []).some((r: any) => r.sn2)" :label="t('snImport.col.sn2')" min-width="150">
        <template #default="{ row }"><span class="sn-mono">{{ row.sn2 || "—" }}</span></template>
      </el-table-column>
      <!-- SN2十进制流水号（只记录；这一页有填了的才显示这一列） -->
      <el-table-column v-if="(list.items.value || []).some((r: any) => r.seq2_dec != null)" :label="t('snImport.col.dec2_in')" min-width="120" align="right">
        <template #default="{ row }"><span class="num">{{ row.seq2_dec ?? "—" }}</span></template>
      </el-table-column>
      <el-table-column prop="pi_no" label="PI" min-width="80" show-overflow-tooltip />
      <el-table-column prop="bill_no" :label="t('common.billNo')" min-width="120" show-overflow-tooltip />
      <el-table-column prop="attach_no" :label="t('common.attachNo')" min-width="72" show-overflow-tooltip />
      <el-table-column prop="material_code" :label="t('common.material')" min-width="90" show-overflow-tooltip />
      <el-table-column :label="t('snImport.seq')" width="76" align="right">
        <template #default="{ row }">
          <el-tooltip v-if="row.cur_bill_seq !== row.bill_seq" :content="`${row.bill_seq} → ${row.cur_bill_seq}`" placement="top">
            <span class="num">{{ row.cur_bill_seq }}</span>
          </el-tooltip>
          <span v-else class="num">{{ row.bill_seq }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="length" :label="t('common.length')" min-width="60" show-overflow-tooltip />
      <el-table-column prop="unit" :label="t('common.unit')" min-width="70" show-overflow-tooltip />
      <el-table-column prop="customer_code" :label="t('common.customer')" min-width="80" show-overflow-tooltip />
      <el-table-column :label="t('snImport.serial')" min-width="90" show-overflow-tooltip>
        <template #default="{ row }"><span class="sn-mono">{{ row.serial_text }}</span></template>
      </el-table-column>
      <el-table-column :label="t('snImport.status')" min-width="150">
        <template #default="{ row }">
          <template v-if="row.status">
            <StatusTag :status="row.status" />
            <router-link v-if="row.status === 'PENDING_ALLOC'" class="ml" :to="{ path: '/allocate', query: { pi: row.pi_no, bill: row.bill_no } }">{{ t("snImport.toAllocate") }}</router-link>
            <div v-if="row.cur_bill && (row.cur_bill !== row.bill_no || row.cur_pi !== row.pi_no)" class="muted">{{ t("snImport.current", { pi: row.cur_pi, bill: row.cur_bill }) }}</div>
          </template>
          <span v-else class="muted">—</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('snImport.rowNo')" width="80" align="right">
        <template #default="{ row }"><span class="num">{{ row.row_no }}</span></template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="list.state.total > list.state.pageSize" class="pager" small layout="total, prev, pager, next"
      :total="list.state.total" :page-size="list.state.pageSize" :current-page="list.state.page" @current-change="list.load" />
  </div>
</template>

<script setup lang="ts">
/** SN 导入页：一个导入单展开后的逐枚明细（接口 /sn-import/items 按导入单号筛选，与原来逐枚列表同一接口、同一字段）；
 *  只列没删除、还在原单上的号。 */
import { onMounted } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "@/api";
import StatusTag from "@/components/StatusTag.vue";
import { usePaged } from "@/composables/usePaged";

const props = defineProps<{ importNo: string; pi?: string; billNo?: string; sn?: string }>();
const { t } = useI18n();

const list = usePaged<any>(
  (q) => api.snImportItems({ ...q, import_no: props.importNo, pi: props.pi || "", bill_no: props.billNo || "", sn: props.sn || "" }),
  20,
);

onMounted(() => list.load(1));
defineExpose({ load: () => list.load() });
</script>

<style scoped>
.items { padding: 4px 12px 8px 48px; background: var(--el-fill-color-lighter); }
.items :deep(.el-table) { --el-table-bg-color: transparent; --el-table-tr-bg-color: transparent; --el-table-header-bg-color: transparent; }
.ml { margin-left: 8px; }
.pager { margin-top: 6px; justify-content: flex-end; }
</style>
