import { computed, nextTick, ref, shallowRef, watch, type Ref } from "vue";
import { tallRange } from "@/genScope.js";

/**
 * 限高表格（el-table max-height，表格自己滚动）按可见范围渲染：只放滚动到的附近的行，其余用等高空白占位。
 * 与 useRowWindow 不同，各行高度可以不一样（一行几段号、长 SN 折行）：先按 estimate(row) 估，渲染过的按实际量出的算。
 * 用法：外层元素绑 ref="box"、:style="hold"、@scroll.capture="sync"，表格 :data="rows"；占位由样式按 --rows-above / --rows-below 留出。
 */
export function useTallRows<T>(items: () => T[], estimate: (row: T) => number, viewH: number) {
  const box: Ref<HTMLElement | null> = ref(null);
  const win = shallowRef({ from: 0, to: 0, above: 0, below: 0 });
  let heights: number[] = [];

  function apply(top: number) {
    const w = tallRange(heights, top, top + viewH);
    const o = win.value;
    if (w.from !== o.from || w.to !== o.to || w.above !== o.above || w.below !== o.below) win.value = w;
  }
  function sync() {
    const wrap = box.value?.querySelector<HTMLElement>(".el-table__body-wrapper .el-scrollbar__wrap");
    if (!wrap) return;
    // 量渲染出来的行（弹窗关着时高度为 0，不算）
    const trs = wrap.querySelectorAll<HTMLElement>(".el-table__row");
    if (trs.length === win.value.to - win.value.from) {
      trs.forEach((tr, i) => {
        const h = tr.getBoundingClientRect().height;
        if (h && tr.querySelector(".cell")) heights[win.value.from + i] = h;
      });
    }
    apply(wrap.scrollTop);
  }
  watch(
    items,
    (xs) => {
      heights = xs.map(estimate);
      apply(0);
      nextTick(() => {
        const wrap = box.value?.querySelector<HTMLElement>(".el-table__body-wrapper .el-scrollbar__wrap");
        if (wrap) wrap.scrollTop = 0;
      });
    },
    { immediate: true },
  );

  const rows = computed(() => items().slice(win.value.from, win.value.to));
  const hold = computed(() => ({ "--rows-above": `${win.value.above}px`, "--rows-below": `${win.value.below}px` }));
  return { box, rows, hold, sync };
}
