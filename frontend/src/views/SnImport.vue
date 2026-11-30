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
        <el-table-column :label="t('snImport.status')" min-width="170">
          <template #default="{ row }">
            <el-tooltip v-if="row.deleted_at" :content="`${row.deleted_by} ${fmt(row.deleted_at)}`" placement="top">
              <el-tag size="small" type="info" effect="plain" disable-transitions>{{ t("snImport.deleted") }}</el-tag>
            </el-tooltip>
            <span v-else class="tags">
              <el-tag v-if="row.pending" size="small" type="success" disable-transitions>{{ t("snImport.pendingN", { n: row.pending.toLocaleString() }) }}</el-tag>
              <el-tag v-if="row.allocated" size="small" type="info" disable-transitions>{{ t("snImport.allocatedN", { n: row.allocated.toLocaleString() }) }}</el-tag>
            </span>
          </template>
        </el-table-column>
        <el-table-column :label="t('snImport.importedBy')" width="150">
          <template #default="{ row }"><div>{{ row.created_by }}</div><div class="muted">{{ fmt(row.created_at) }}</div></template>
        </el-table-column>
        <!-- 操作：去分配（还有待分配的号、只涉及一张单据时直达该单据）、整单删除（有已分配的号时置灰并说明原因；已删除的不显示） -->
        <el-table-column :label="t('common.actions')" width="150" fixed="right">
          <template #default="{ row }">
            <template v-if="!row.deleted_at">
              <router-link v-if="row.pending" class="op" :to="{ path: '/allocate', query: row.bills.length === 1 ? { pi: row.pis[0], bill: row.bills[0] } : { pi: row.pis[0] } }">
                {{ t("snImport.toAllocate") }}
              </router-link>
              <el-tooltip :disabled="row.deletable" :content="t('snImport.cannotDeleteTip', { n: row.allocated })" placement="top">
                <span class="op">
                  <el-button link type="danger" :disabled="!row.deletable" :loading="deleting === row.import_no" @click="deleteImport(row.import_no)">
                    {{ t("snImport.deleteAll") }}
                  </el-button>
                </span>
              </el-tooltip>
            </template>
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
/** SN 导入：系统之外已有的 SN 按导入模板（PI、单据编号、ERP行号、物料编码、完整 SN、流水位数、进制位数、流水号（选填，
 *  不填按十进制流水号换算）、十进制流水号、附件项次、米数、产品单位、生产组织编号（选填）、生产组织，与分配页「已分配」下载的列相同；
 *  客户编码不在模板里，取单据的；按列名认列、顺序不限、其他列不读）导入；单据在系统中已有生成或已分配的 SN 时不能导入：
 *  号进号池、在 SN 分配页待分配；分配后照常推送 / 拉取，也可转移（不能在生成页删号）；生成页与生成的号一样计数（占所在物料行的额度），
 *  别的单据生成撞上这些号整次回滚。列表一行一个导入单，展开看逐枚的号（snImport/ImportItems.vue）。
 *  选文件后先由后端检查（不落库，逐行列出不能导入的原因），没有问题行才能确定导入；确定时后端再检查一遍，
 *  有一行不能导入整个文件都不导入。 */
import { onMounted, reactive, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage, ElMessageBox, type UploadFile, type UploadInstance } from "element-plus";
import { api, urls } from "@/api";
import PageHead from "@/components/PageHead.vue";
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

/** 整单删除：导入单的号全部待分配时才能删（号从号池移除，之后可重新导入）；有已分配的号时只提示、不删。 */
const deleting = ref("");
async function deleteImport(no: string) {
  deleting.value = no;
  try {
    const s = await api.snImportSummary(no);
    if (!s.deletable) {
      await ElMessageBox.alert(t("snImport.cannotDelete", { no, n: s.allocated }), { type: "warning" });
      return;
    }
    await ElMessageBox.confirm(t("snImport.deleteConfirm", { no, qty: s.qty, bills: s.bills.length }), {
      type: "warning",
      confirmButtonText: t("common.delete"),
    });
    const r = await api.snImportDelete(no);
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
