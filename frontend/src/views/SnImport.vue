<template>
  <div class="page">
    <PageHead :title="t('snImport.title')" :desc="t('snImport.desc')">
      <el-button :loading="downloading" @click="downloadTemplate"><el-icon><Download /></el-icon><span>{{ t("snImport.template") }}</span></el-button>
      <el-button type="primary" @click="openDialog"><el-icon><Upload /></el-icon><span>{{ t("snImport.import") }}</span></el-button>
    </PageHead>

    <!-- ================= 已导入的号（新的在前） ================= -->
    <div class="surface">
      <div class="toolbar">
        <el-input v-model="lq.pi" placeholder="PI" clearable @keyup.enter="search(1)" @clear="search(1)" />
        <el-input v-model="lq.bill_no" :placeholder="t('common.billNo')" clearable @keyup.enter="search(1)" @clear="search(1)" />
        <el-input v-model="lq.sn" :placeholder="t('snImport.snPrefix')" clearable @keyup.enter="search(1)" @clear="search(1)" />
        <el-input v-model="lq.import_no" :placeholder="t('snImport.importNo')" clearable @keyup.enter="search(1)" @clear="search(1)" />
        <el-button type="primary" @click="search(1)">{{ t("common.search") }}</el-button>
      </div>
      <!-- 一行一个导入单（新的在前）：整单删除在行尾操作列（固定在右侧），点行首箭头展开看逐枚的号 -->
      <el-table v-loading="list.state.loading" :data="list.items.value" size="small" row-key="import_no"
        :expand-row-keys="expanded" :empty-text="t('snImport.empty')" @expand-change="onExpand">
        <el-table-column type="expand" width="36">
          <template #default="{ row }">
            <ImportItems :import-no="row.import_no" :pi="lq.pi.trim()" :bill-no="lq.bill_no.trim()" :sn="lq.sn.trim()" />
          </template>
        </el-table-column>
        <el-table-column :label="t('snImport.importNo')" min-width="190">
          <template #default="{ row }"><span class="sn-mono">{{ row.import_no }}</span></template>
        </el-table-column>
        <el-table-column :label="t('snImport.fileName')" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.file_name || "—" }}</template>
        </el-table-column>
        <el-table-column label="PI" min-width="90" show-overflow-tooltip>
          <template #default="{ row }">{{ row.pis.join("、") }}</template>
        </el-table-column>
        <el-table-column :label="t('common.billNo')" min-width="130" show-overflow-tooltip>
          <template #default="{ row }">{{ row.bills.join("、") }}</template>
        </el-table-column>
        <el-table-column :label="t('common.factory')" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ row.factories.map((c: string) => nameOf(c) || c).join("、") }}</template>
        </el-table-column>
        <el-table-column :label="t('snImport.qty')" width="80" align="right">
          <template #default="{ row }"><span class="num">{{ row.qty.toLocaleString() }}</span></template>
        </el-table-column>
        <!-- 只算没删除、还在原单上的号（删掉的、转到别的单据的不列出） -->
        <el-table-column :label="t('snImport.status')" min-width="170">
          <template #default="{ row }">
            <span class="tags">
              <el-tag v-if="row.pending" size="small" type="success" disable-transitions>{{ t("snImport.pendingN", { n: row.pending.toLocaleString() }) }}</el-tag>
              <el-tag v-if="row.allocated" size="small" type="info" disable-transitions>{{ t("snImport.allocatedN", { n: row.allocated.toLocaleString() }) }}</el-tag>
            </span>
          </template>
        </el-table-column>
        <el-table-column :label="t('snImport.importedBy')" width="150">
          <template #default="{ row }"><div>{{ row.created_by }}</div><div class="muted">{{ fmt(row.created_at) }}</div></template>
        </el-table-column>
        <!-- 操作：去分配（还有待分配的号、只涉及一张单据时直达该单据）、整单删除（状态不限，删原单上的号） -->
        <el-table-column :label="t('common.actions')" width="150" fixed="right">
          <template #default="{ row }">
            <router-link v-if="row.pending" class="op" :to="{ path: '/allocate', query: row.bills.length === 1 ? { pi: row.pis[0], bill: row.bills[0] } : { pi: row.pis[0] } }">
              {{ t("snImport.toAllocate") }}
            </router-link>
            <span class="op">
              <el-button link type="danger" :loading="deleting === row.import_no" @click="deleteImport(row.import_no)">
                {{ t("snImport.deleteAll") }}
              </el-button>
            </span>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination class="pager" layout="total, sizes, prev, pager, next" :total="list.state.total" :page-size="list.state.pageSize"
        :current-page="list.state.page" :page-sizes="[20, 50, 100]" @current-change="search" @size-change="(n: number) => { list.state.pageSize = n; search(1); }" />
    </div>

    <!-- ================= 导入：选文件即检查，没有问题行才能确定导入 ================= -->
    <el-dialog v-model="dlg.visible" :title="t('snImport.dialogTitle')" width="760px" :close-on-click-modal="false" destroy-on-close>
      <el-upload ref="uploader" drag accept=".xlsx" :auto-upload="false" :show-file-list="false" :on-change="onPick">
        <el-icon class="el-icon--upload"><UploadFilled /></el-icon>
        <div>{{ dlg.file ? dlg.file.name : t("snImport.drop") }}</div>
      </el-upload>

      <div v-if="dlg.checking" class="muted result">{{ t("snImport.checking") }}</div>
      <template v-else-if="dlg.result">
        <div class="result">
          <el-tag :type="dlg.result.importable ? 'success' : 'danger'" effect="plain">
            {{ t("snImport.summary", { total: dlg.result.total, ok: dlg.result.ok, bad: dlg.result.bad }) }}
          </el-tag>
          <span class="muted ml">{{ t("snImport.scope", { pis: dlg.result.pis, bills: dlg.result.bills }) }}</span>
        </div>
        <template v-if="dlg.result.issues.length">
          <el-table :data="dlg.result.issues" size="small" max-height="320">
            <el-table-column prop="row" :label="t('snImport.rowNo')" width="70" align="right" />
            <el-table-column prop="pi" label="PI" min-width="110" show-overflow-tooltip />
            <el-table-column prop="bill_no" :label="t('common.billNo')" min-width="120" show-overflow-tooltip />
            <el-table-column :label="t('common.sn')" min-width="150" show-overflow-tooltip>
              <template #default="{ row }"><span class="sn-mono">{{ row.sn }}</span></template>
            </el-table-column>
            <el-table-column :label="t('snImport.problem')" min-width="220">
              <template #default="{ row }">
                <div v-for="(x, i) in row.issues" :key="i" class="bad">{{ issueText(x) }}</div>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="dlg.result.bad > dlg.result.issues.length" class="muted listed">{{ t("snImport.listed", { n: dlg.result.issues.length }) }}</div>
        </template>
      </template>

      <template #footer>
        <el-button @click="dlg.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="dlg.running" :disabled="!dlg.file || !dlg.result?.importable" @click="confirmImport">
          {{ t("snImport.confirm") }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
/** SN 导入：系统之外已有的 SN 按导入模板（2026-12-29 起 9 列：生产订单号、附件项次、物料编码、完整 SN、流水位数、进制位数、
 *  SN1十进制流水号、SN2、SN2十进制流水号；物料行按 生产订单号 + 物料编码 + 附件项次 找，PI、生产组织按单据带出；
 *  旧模板的列（PI、ERP行号、流水号、米数、产品单位、生产组织编号、生产组织）文件里有时照旧检查，分配页「已分配」下载的文件照常导入；
 *  客户编码不在模板里，取单据的；按列名认列、顺序不限、其他列不读）导入；单据在系统中已有生成或已分配的 SN 时不能导入：
 *  号进号池、在 SN 分配页待分配；分配后照常推送 / 拉取，也可转移；生成页与生成的号一样计数（占导入时物料行的额度），
 *  也与生成的号一样能在生成页删号（状态不限）；别的单据生成撞上这些号整次回滚。
 *  列表一行一个导入单，只列没删除、还在原单上的号（转到别的单据的号归目标单据管），一枚都没有的导入单不列出；
 *  展开看逐枚的号（snImport/ImportItems.vue）。
 *  选文件后先由后端检查（不落库，逐行列出不能导入的原因），没有问题行才能确定导入；确定时后端再检查一遍，
 *  有一行不能导入整个文件都不导入。 */
import { onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import PageHead from "@/components/PageHead.vue";
import { usePageRefresh } from "@/composables/usePageRefresh";
import ImportItems from "./snImport/ImportItems.vue";
import { useFactories } from "@/composables/useFactories";
import { usePaged } from "@/composables/usePaged";
import { useTime } from "@/composables/useTime";
import { downloadWithToken } from "@/utils/download";

type IssueItem = { code: string; params: Record<string, unknown> };
type Issue = { row: number; pi: string; bill_no: string; sn: string; issues: IssueItem[] };
type CheckResult = { total: number; ok: number; bad: number; pis: number; bills: number; importable: boolean; issues: Issue[] };

const { t } = useI18n();
const { nameOf } = useFactories();
const { fmt } = useTime();

/** 问题说明：params.column 为列的字段名，换成当前语言的列名。 */
function issueText(x: IssueItem) {
  const p = { ...x.params };
  if (typeof p.column === "string") p.column = t(`snImport.col.${p.column}`);
  return t(`snImport.issue.${x.code}`, p);
}

// ---------------- 已导入的号
const lq = reactive({ pi: "", bill_no: "", sn: "", import_no: "" });
const list = usePaged<any>((q) =>
  api.snImportList({ ...q, pi: lq.pi.trim(), bill_no: lq.bill_no.trim(), sn: lq.sn.trim(), import_no: lq.import_no.trim() }),
);
/** 展开的导入单：重新查询时收起；按导入单号查（导入完成后定位）只有一个导入单时自动展开。 */
const expanded = ref<string[]>([]);
function onExpand(_row: any, rows: any[]) {
  expanded.value = rows.map((r) => r.import_no);
}
async function search(page = 1) {
  expanded.value = [];
  await list.load(page);
  if (lq.import_no.trim() && list.items.value.length === 1) expanded.value = [list.items.value[0].import_no];
}

/** 整单删除（状态不限）：删导入单里还在原单上的号，与生成页删号一样（存入删号记录、作废未确认的交付批次，之后可重新导入）；
 *  转到别的单据的号不删。确认框列出枚数、待分配 / 已分配、单据数、要作废的批次，原因选填。 */
const deleting = ref("");
async function deleteImport(no: string) {
  deleting.value = no;
  try {
    const s = await api.snImportSummary(no);
    const msg = t("snImport.deleteConfirm", { no, qty: s.qty, pending: s.pending, allocated: s.allocated, bills: s.bills.length })
      + (s.batches.length ? t("snImport.deleteBatches", { batches: s.batches.join("、") }) : "");
    const { value } = await ElMessageBox.prompt(msg, t("snImport.deleteAll"), {
      type: "warning",
      confirmButtonText: t("common.delete"),
      inputPlaceholder: t("snImport.deleteReason"),
      inputValidator: (v: string) => (v || "").trim().length <= 500 || t("snImport.deleteReasonTooLong"),
    });
    const r = await api.snImportDelete(no, (value || "").trim() || null);
    ElMessage.success(t("snImport.deletedDone", { no, qty: r.qty }));
    await list.load();
  } catch {
    /* 取消，或错误已提示 */
  } finally {
    deleting.value = "";
  }
}

function byImportNo(no: string) {
  Object.assign(lq, { pi: "", bill_no: "", sn: "", import_no: no });
  search(1);
}

const downloading = ref(false);
async function downloadTemplate() {
  downloading.value = true;
  try {
    await downloadWithToken(urls.snImportTemplate(), "SN导入模板.xlsx");
  } catch (e) {
    ElMessage.error((e as Error).message);
  } finally {
    downloading.value = false;
  }
}

// ---------------- 导入弹窗
const uploader = ref<UploadInstance | null>(null);
const dlg = reactive({
  visible: false,
  file: null as File | null,
  checking: false,
  running: false,
  result: null as CheckResult | null,
});

function openDialog() {
  Object.assign(dlg, { visible: true, file: null, checking: false, running: false, result: null });
}

/** 选了文件就检查；再选一个文件替换上一个。 */
async function onPick(f: UploadFile) {
  uploader.value?.clearFiles();
  if (!f.raw) return;
  dlg.file = f.raw;
  dlg.result = null;
  dlg.checking = true;
  try {
    const picked = f.raw;
    const r = await api.snImportCheck(picked);
    if (dlg.file === picked) dlg.result = r;
  } catch {
    dlg.file = null;
  } finally {
    dlg.checking = false;
  }
}

async function confirmImport() {
  if (!dlg.file) return;
  dlg.running = true;
  try {
    const r = await api.snImportRun(dlg.file, dlg.file.name);
    ElMessage.success(t("snImport.done", { qty: r.qty, no: r.import_no }));
    dlg.visible = false;
    byImportNo(r.import_no);
  } catch {
    // 确定时重新检查发现问题（别人刚生成或导入了同样的号）：重新检查一遍，列出原因
    const picked = dlg.file;
    if (picked) dlg.result = await api.snImportCheck(picked).catch(() => dlg.result);
  } finally {
    dlg.running = false;
  }
}

onMounted(() => search(1));
// 切回、页头刷新、再点菜单：按当前筛选重查当前页，展开的导入单保持展开
usePageRefresh(() => list.load());
</script>

<style scoped>
.ml { margin-left: 8px; }
.toolbar :deep(.el-input) { width: 170px; }
.result { margin: 12px 0 8px; }
.tags { display: inline-flex; gap: 6px; flex-wrap: wrap; }
.op + .op { margin-left: 12px; }
.op { display: inline-flex; vertical-align: middle; }
.listed { margin-top: 6px; }
.bad { color: var(--el-color-danger); }
</style>
