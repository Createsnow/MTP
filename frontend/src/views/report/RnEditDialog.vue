<template>
  <el-dialog v-model="visible" :title="t('rnEdit.title')" width="780px" append-to-body :close-on-click-modal="false" :close-on-press-escape="!saving" destroy-on-close>
    <div ref="body" v-loading="loading" class="body">
      <div class="names">
        <span class="muted">{{ t("rnEdit.before") }}</span>
        <b class="chip mono">{{ info?.report_name || "—" }}</b>
      </div>
      <el-alert v-if="info && !info.composed" class="note" type="warning" show-icon :closable="false" :title="t('rnEdit.notComposed')" />

      <!-- 名称各段：做法同生成（勾选才写进名称，拖动手柄或按 ← → 换位置，可加减自定义）；内容取这一条原来的 -->
      <TransitionGroup v-if="info" tag="div" name="seg" class="segs">
        <div v-for="(x, i) in segs" :key="x.id" class="seg" :class="{ offed: !x.on, dragging: drag === x.id }" :data-seg="x.id"
          @dragover.prevent="dragOver(x.id, $event)" @drop.prevent>
          <span class="grip" draggable="true" tabindex="0" role="button" :title="t('rn.moveTip')" :aria-label="t('rn.move', { x: segLabel(x) })"
            @dragstart="dragStart(x.id, $event)" @dragend="drag = ''" @keydown.left.prevent="move(i, -1)" @keydown.right.prevent="move(i, 1)"><i v-for="n in 6" :key="n" /></span>
          <el-tooltip v-if="x.id === SERIAL" :content="t('rnEdit.serialTip')" placement="top"><span>{{ segLabel(x) }}</span></el-tooltip>
          <el-checkbox v-else v-model="x.on"><span>{{ segLabel(x) }}</span></el-checkbox>
          <el-select v-if="isPick(x.id)" :model-value="picks[x.id]" :style="{ width: `${selWidth(picks[x.id])}px` }" :placeholder="segLabel(x)"
            filterable allow-create default-first-option :disabled="!x.on" :reserve-keyword="false" @update:model-value="(v: string) => setPick(x.id as PickKey, v)">
            <el-option v-for="o in pickList(x.id)" :key="o.code" :value="o.code" :label="o.code + (o.enabled ? '' : t('rn.optionOffHint'))" />
          </el-select>
          <el-input-number v-else-if="isDate(x.id)" :model-value="dateShown(x.id)" :min="x.id === 'year' ? 0 : 1" :max="DATE_MAX[x.id]" :step="1" step-strictly
            controls-position="right" class="w-num" :disabled="!x.on" @update:model-value="(v?: number) => setDate(x.id as DateKey, v)" />
          <el-input v-else-if="x.id === SERIAL" :model-value="serial" :placeholder="t('rn.auto')" :aria-label="segLabel(x)" inputmode="numeric" clearable class="w-serial" @update:model-value="setSerial" />
          <template v-else>
            <el-input v-model="x.v" :disabled="!x.on" :placeholder="t('rn.extraPh')" :maxlength="EXTRA_LEN" :style="{ width: `${Math.max(104, selWidth(x.v || ''))}px` }" />
            <el-button link class="x-del" :title="t('rn.extraRemove')" :aria-label="t('rn.extraRemove')" @click="segs.splice(i, 1)"><el-icon><Close /></el-icon></el-button>
          </template>
        </div>
        <el-button v-if="extraCount < EXTRA_MAX" key="add" class="x-add" @click="addExtra"><el-icon><Plus /></el-icon><span>{{ t("rn.extra") }}</span></el-button>
      </TransitionGroup>

      <div v-if="info" class="preview" :class="{ empty: !previewName }" :title="previewName">
        <template v-if="previewName">
          <span class="muted">{{ t("rnEdit.after") }}</span>
          <b class="mono">{{ previewName }}</b>
          <span v-if="!preview.changed" class="muted">{{ t("rnEdit.unchanged") }}</span>
        </template>
        <span v-else>{{ hint || previewError }}</span>
      </div>
      <p v-if="groupHint" class="muted small group">{{ groupHint }}</p>
      <p class="muted help">{{ t("rnEdit.help") }}</p>
    </div>

    <template #footer>
      <el-button :disabled="saving" @click="visible = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!canSave" @click="save">{{ t("rnEdit.save") }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
/**
 * 报告命名排号 · 修改一条（2026-12-28）：排错了直接改，周流水号默认保留原来的。
 * - 各段按这一条原来的顺序与内容列出，名称里没有的段不勾选、放在默认顺序的位置上；勾选、拖动、加减自定义的做法同生成，
 *   名称随之重新组成。规则由后端按生成的规则校验（预览、保存都由后端算，不占号）。
 * - 周流水号默认原来的号：改了工厂位置或年、月、周、日（换到另一组）时须在新的一组里没用过，清空则接着新的一组排；
 *   换了组时提示新的一组已排到几。
 * - 保存带页面上看到的名称：期间别人改过或删了就拒绝，关掉弹窗、刷新列表。
 * 组织、创建人、创建时间不变；与号池、MES 接口无关。
 */
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElMessage } from "element-plus";
import { api } from "@/api";
import { ApiError } from "@/api/http";
import type { RnEditInfo, RnItem, RnOption, RnOptions, RnPart } from "@/types/api";
import { copyText } from "@/utils/clipboard";

const props = defineProps<{ opts: RnOptions }>();
/** item：改好的这一条；没有 item 时这一条已被别人改过或删了，页面刷新列表 */
const emit = defineEmits<{ done: [item?: RnItem] }>();
const { t } = useI18n();

const visible = ref(false);
const loading = ref(false);
const saving = ref(false);
const info = ref<RnEditInfo | null>(null);
const body = ref<HTMLElement>();

type PickKey = "location" | "file_type" | "mode_type";
type DateKey = "year" | "month" | "week" | "day";
interface Seg {
  id: string;
  on: boolean;
  /** 自定义段的内容 */
  v?: string;
}
const PICK_KEYS: PickKey[] = ["location", "file_type", "mode_type"];
const DATE_KEYS: DateKey[] = ["year", "month", "week", "day"];
const SERIAL = "serial";
/** 与后端一致：选项值最多 16 个字符；自定义最多 5 段、每段 32 个字符 */
const CODE_MAX = 16;
const EXTRA_MAX = 5;
const EXTRA_LEN = 32;
/** 年显示 2 位（同生成）；周、日的上限由后端按年、月校验 */
const DATE_MAX: Record<DateKey, number> = { year: 99, month: 12, week: 53, day: 31 };
const YEAR_BASE = 2000;
/** 默认顺序（同生成页） */
const DEFAULT_ORDER = ["location", "file_type", "mode_type", "month", "day", "week", "year", SERIAL];
const SEG_LABEL: Record<string, string> = {
  location: "rn.location", file_type: "rn.fileType", mode_type: "rn.mode",
  year: "rn.year", month: "rn.month", week: "rn.week", day: "rn.day", serial: "rn.serial",
};
const isPick = (id: string): id is PickKey => (PICK_KEYS as string[]).includes(id);
const isDate = (id: string): id is DateKey => (DATE_KEYS as string[]).includes(id);
const isExtra = (id: string) => !DEFAULT_ORDER.includes(id);
const okCode = (s: string) => [...s].length >= 1 && [...s].length <= CODE_MAX && !/\p{C}/u.test(s);
const textWidth = (s: string, font: number) => [...s].reduce((w, c) => w + (c.charCodeAt(0) > 0x2e80 ? font : font * 0.6), 0);
const selWidth = (v: string) => Math.min(220, Math.max(84, Math.ceil(textWidth(v || "", 14) + 52)));
const yy = (y: number) => String(y % 100).padStart(2, "0");

const segs = ref<Seg[]>([]);
const picks = reactive<Record<PickKey, string>>({ location: "", file_type: "", mode_type: "" });
/** 这一条原来的选项值：停用了也可保留，下拉里照常列出 */
const own = reactive<Record<PickKey, string>>({ location: "", file_type: "", mode_type: "" });
/** 年为 4 位；名称里原来没有的段为空，勾选后须填 */
const dates = reactive<Partial<Record<DateKey, number>>>({});
/** 周流水号：默认原来的号；空为自动（接着这一组排） */
const serial = ref("");
let extraNo = 0;

const extraCount = computed(() => segs.value.filter((x) => isExtra(x.id)).length);
const segLabel = (x: Seg) => {
  if (SEG_LABEL[x.id]) return t(SEG_LABEL[x.id]);
  const n = segs.value.filter((y) => isExtra(y.id)).findIndex((y) => y.id === x.id) + 1;
  return extraCount.value > 1 ? t("rn.extraN", { n }) : t("rn.extra");
};
function pickList(id: string): RnOption[] {
  const k = id as PickKey;
  const all = k === "location" ? props.opts.locations : k === "file_type" ? props.opts.file_types : props.opts.modes;
  const list = all.filter((o) => o.enabled);
  const mine = own[k];
  if (mine && !list.some((o) => o.code === mine)) list.push({ code: mine, enabled: all.find((o) => o.code === mine)?.enabled ?? true });
  return list;
}
function setPick(k: PickKey, v: string) {
  const code = (v || "").trim();
  if (!okCode(code)) {
    ElMessage.error(t("rn.optionCode"));
    return;
  }
  picks[k] = code;
}
const dateShown = (id: string) => {
  const v = dates[id as DateKey];
  return v == null ? undefined : id === "year" ? v % 100 : v;
};
function setDate(k: DateKey, v?: number) {
  if (v == null) delete dates[k];
  else dates[k] = k === "year" ? YEAR_BASE + v : v;
}
const setSerial = (v: string) => (serial.value = v.replace(/\D/g, "").replace(/^0+/, "").slice(0, 6));
function addExtra() {
  // 放在流水号前面；流水号不在末尾时放最后（同生成）
  const n = segs.value.length;
  segs.value.splice(segs.value[n - 1]?.id === SERIAL ? n - 1 : n, 0, { id: `x${++extraNo}`, on: true, v: "" });
}

// 拖动换位置（同生成页）
const drag = ref("");
let lastMove = 0;
function dragStart(id: string, e: DragEvent) {
  if (!e.dataTransfer) return;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", id);
  e.dataTransfer.setDragImage((e.currentTarget as HTMLElement).parentElement!, 10, 16);
  drag.value = id;
}
function dragOver(id: string, e: DragEvent) {
  if (!drag.value || id === drag.value || Date.now() - lastMove < 160) return;
  const from = segs.value.findIndex((x) => x.id === drag.value);
  const to = segs.value.findIndex((x) => x.id === id);
  const box = (e.currentTarget as HTMLElement).getBoundingClientRect();
  const at = to + (e.clientX > box.left + box.width / 2 ? 1 : 0) - (from < to ? 1 : 0);
  if (from < 0 || at === from) return;
  lastMove = Date.now();
  segs.value.splice(at, 0, ...segs.value.splice(from, 1));
}
function move(i: number, d: number) {
  const j = i + d;
  if (j < 0 || j >= segs.value.length) return;
  const id = segs.value[i].id;
  segs.value.splice(j, 0, ...segs.value.splice(i, 1));
  nextTick(() => body.value?.querySelector<HTMLElement>(`[data-seg="${id}"] .grip`)?.focus());
}

/** 按读到的一条摆好各段：原来的段按原来的顺序勾选；名称里没有的段不勾选，放在默认顺序里它前面那一段的后面 */
function init(r: RnEditInfo) {
  extraNo = 0;
  for (const k of PICK_KEYS) picks[k] = own[k] = "";
  for (const k of DATE_KEYS) delete dates[k];
  serial.value = "";
  const list: Seg[] = [];
  for (const p of r.parts) {
    if (isPick(p.k)) {
      picks[p.k] = own[p.k] = String(p.v ?? "");
      list.push({ id: p.k, on: true });
    } else if (isDate(p.k)) {
      if (p.v != null) dates[p.k] = Number(p.v);
      list.push({ id: p.k, on: true });
    } else if (p.k === SERIAL) {
      serial.value = p.v == null ? "" : String(p.v);
      list.push({ id: SERIAL, on: true });
    } else {
      list.push({ id: `x${++extraNo}`, on: true, v: String(p.v ?? "") });
    }
  }
  DEFAULT_ORDER.forEach((id, i) => {
    if (list.some((x) => x.id === id)) return;
    const before = DEFAULT_ORDER.slice(0, i).reverse().find((b) => list.some((x) => x.id === b));
    list.splice(before ? list.findIndex((x) => x.id === before) + 1 : 0, 0, { id, on: false });
  });
  segs.value = list;
}

async function open(row: RnItem) {
  info.value = null;
  segs.value = [];
  preview.value = { key: "", name: "", last: 0, changed: false, error: "" };
  visible.value = true;
  loading.value = true;
  try {
    const r = await api.rnEditInfo(row.id);
    init(r);
    info.value = r;
  } catch {
    // 已被别人删了等：错误已提示，关掉弹窗、刷新列表
    visible.value = false;
    emit("done");
  } finally {
    loading.value = false;
  }
}
defineExpose({ open });

/** 请求里的各段（勾选的，按顺序）；年月周日带上内容 */
const parts = computed<RnPart[]>(() =>
  segs.value
    .filter((x) => x.on)
    .map((x): RnPart => {
      if (isPick(x.id)) return { k: x.id, v: picks[x.id] };
      if (isDate(x.id)) return dates[x.id] == null ? { k: x.id } : { k: x.id, v: dates[x.id] };
      if (x.id === SERIAL) return serial.value ? { k: SERIAL, v: Number(serial.value) } : { k: SERIAL };
      return { k: "extra", v: (x.v || "").trim() };
    }),
);
/** 还不能预览、保存的原因 */
const hint = computed(() => {
  for (const x of segs.value) {
    if (!x.on) continue;
    if (isPick(x.id) && !picks[x.id]) return t("rn.needPick", { x: segLabel(x) });
    if ((isDate(x.id) && dates[x.id] == null) || (isExtra(x.id) && !(x.v || "").trim())) return t("rn.needExtra", { x: segLabel(x) });
  }
  return parts.value.length > 1 ? "" : t("rn.needPart");
});

/** 预览修改后的名称（后端算，不占号）；内容变了稍等再查，结果对不上当前内容的不显示 */
const previewKey = computed(() => (info.value && !hint.value ? JSON.stringify([info.value.id, parts.value]) : ""));
const preview = ref({ key: "", name: "", last: 0, changed: false, error: "" });
let previewTimer: ReturnType<typeof setTimeout> | undefined;
async function loadPreview() {
  clearTimeout(previewTimer);
  const key = previewKey.value;
  if (!key || !info.value) return;
  const done = (r: { name?: string; last_no?: number; changed?: boolean; error?: string }) => {
    if (key === previewKey.value) preview.value = { key, name: r.name || "", last: r.last_no || 0, changed: !!r.changed, error: r.error || "" };
  };
  try {
    done(await api.rnEditPreview(info.value.id, JSON.stringify(parts.value)));
  } catch (e) {
    done({ error: (e as Error).message });
  }
}
watch(previewKey, () => {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(loadPreview, 200);
});
onBeforeUnmount(() => clearTimeout(previewTimer));
const fresh = computed(() => !!previewKey.value && preview.value.key === previewKey.value);
const previewName = computed(() => (previewKey.value ? preview.value.name : ""));
const previewError = computed(() => (previewKey.value ? preview.value.error : ""));
/** 预览是当前内容的、有改动、没有错误才能保存 */
const canSave = computed(() => fresh.value && !!preview.value.name && preview.value.changed && !saving.value);

/** 计数的一组：名称里的工厂位置、年、月、周、日；换到另一组时提示那一组已排到几 */
const GROUP_KEYS = ["location", "year", "month", "week", "day"];
const groupOf = (ps: { k: string; v?: string | number | null }[]) =>
  GROUP_KEYS.map((k) => ps.find((p) => p.k === k)?.v ?? "").join("|");
const groupHint = computed(() => {
  if (!info.value || !fresh.value || !preview.value.name || groupOf(parts.value) === groupOf(info.value.parts)) return "";
  const group = GROUP_KEYS.flatMap((k) => {
    const p = parts.value.find((x) => x.k === k);
    return p?.v == null ? [] : [`${t(SEG_LABEL[k])} ${k === "year" ? yy(Number(p.v)) : p.v}`];
  }).join(" / ");
  // 已清空（自动）时预览就是接着排的号，只说这一组排到几
  return t(serial.value ? "rnEdit.group" : "rnEdit.groupAuto", { group: group || "—", n: preview.value.last, next: preview.value.last + 1 });
});

async function save() {
  if (!canSave.value || !info.value) return;
  saving.value = true;
  try {
    const r = await api.rnUpdate(info.value.id, { expect: info.value.report_name, parts: parts.value });
    if (!r.changed) {
      ElMessage.info(t("rnEdit.noChange"));
    } else {
      const name = r.item.report_name;
      // 弹窗还开着：复制用的临时文本框放进弹窗里（焦点陷阱）
      const copied = await copyText(name, body.value);
      // 改出原来的位置、原来的号是那一组最后的号：流水号已退回（2026-12-28，同删除）
      const back = r.back[0];
      ElMessage.success(t(copied ? "rnEdit.saved" : "rnEdit.savedNoCopy", { name }) + (back ? t("rnEdit.backTail", { next: back.to + 1 }) : ""));
    }
    visible.value = false;
    emit("done", r.item);
  } catch (e) {
    // 期间别人改过或删了：错误已提示，关掉弹窗、刷新列表；其他错误（如流水号已用过）留在弹窗里改
    if (e instanceof ApiError && (e.code === "REPORT_RN_CHANGED" || e.code === "REPORT_RN_NOT_FOUND")) {
      visible.value = false;
      emit("done");
    }
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.body { display: flex; flex-direction: column; gap: 12px; min-height: 120px; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; }
.small { font-size: 12px; }
.names { display: flex; align-items: baseline; gap: 8px; }
.chip { display: inline-block; padding: 1px 8px; border-radius: 6px; background: var(--el-fill-color); }
.note { margin: 0; }
.segs { position: relative; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.seg { display: flex; align-items: center; gap: 6px; padding: 4px 6px 4px 4px; border: 1px solid var(--el-border-color-light); border-radius: 8px; background: var(--el-color-primary-light-9); font-size: 13px; white-space: nowrap; }
.seg.offed { background: var(--el-fill-color-light); border-style: dashed; }
.seg.dragging { opacity: 0.45; border-color: var(--el-color-primary); }
.seg-move { transition: transform 0.15s ease; }
.grip { display: grid; grid-template-columns: 3px 3px; gap: 3px; padding: 7px 5px; cursor: grab; border-radius: 5px; }
.grip:active { cursor: grabbing; }
.grip:hover, .grip:focus-visible { background: var(--el-color-primary-light-7); outline: none; }
.grip i { width: 3px; height: 3px; border-radius: 50%; background: var(--el-text-color-secondary); }
.seg :deep(.el-checkbox) { height: auto; margin-right: 0; font-weight: 400; color: var(--el-text-color-regular); }
.seg :deep(.el-checkbox__label) { padding-left: 6px; font-size: 13px; }
.seg.offed :deep(.el-checkbox__label) { color: var(--el-text-color-placeholder); }
.w-serial { width: 84px; }
.w-num { width: 78px; }
.x-del { margin-left: 0; padding: 2px; }
.x-add { border-style: dashed; margin-left: 0; }
.preview { display: flex; align-items: baseline; gap: 8px; padding: 6px 12px; border-radius: 8px; background: var(--el-color-primary-light-9); white-space: nowrap; overflow: hidden; }
.preview b { font-size: 16px; color: var(--el-color-primary); }
.preview.empty { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.group { margin: -4px 0 0; }
.help { margin: 0; line-height: 1.6; }
</style>
