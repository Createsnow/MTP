import { nextTick, onUnmounted, shallowRef, watch, type Ref } from "vue";
import { rowRange } from "@/genScope.js";

/** 表头高、行高的初始值（小号表格、行内带输入框）；表格出来后按实际量出 */
const HEAD_H = 40;
const ROW_H = 41;

/**
 * 生成详情、分配详情的物料行按可见范围渲染：单据、物料行很多时，表格里只放详情滚动到的附近几十行，其余用等高的空白占位
 * （滚动条长度、位置与全部渲染时相同；一行一个高度，单元格不折行）。只影响显示：勾选、排号、预演都按全部物料行。
 *
 * host：详情内容的元素（在滚动容器 scroller 内，高度随内容），其中每张展开的单据有一个 [data-rows=单据编号] 的块；
 * count(单据编号)：该单据当前列出的行数。
 */
export function useRowWindow(host: Ref<HTMLElement | null | undefined>, count: (no: string) => number, scroller = ".el-drawer__body") {
  /** 单据编号 → 渲染的行 [起, 止)；不在可见范围附近的单据没有 */
  const ranges = shallowRef(new Map<string, [number, number]>());
  const size = shallowRef({ head: HEAD_H, row: ROW_H });
  let body: HTMLElement | null = null;
  let ob: ResizeObserver | undefined;
  let raf = 0;

  /** 正在填写的行要移出渲染范围时先失焦（与点到别处相同：失焦即保存），不丢填写的内容 */
  function leaveInput(next: Map<string, [number, number]>) {
    const el = document.activeElement as HTMLElement | null;
    const tr = el?.closest<HTMLElement>("[data-rows] .el-table__row");
    if (!el || !tr || !body?.contains(tr)) return;
    const no = tr.closest<HTMLElement>("[data-rows]")!.dataset.rows!;
    const i = (ranges.value.get(no)?.[0] ?? 0) + [...tr.parentElement!.children].indexOf(tr);
    const r = next.get(no);
    if (!r || i < r[0] || i >= r[1]) el.blur();
  }

  function sync() {
    cancelAnimationFrame(raf);
    raf = 0;
    if (!body || !host.value) return;
    const tr = host.value.querySelector<HTMLElement>("[data-rows] .el-table__row");
    const th = host.value.querySelector<HTMLElement>("[data-rows] .el-table__header-wrapper");
    const row = tr?.getBoundingClientRect().height || size.value.row;
    const head = th?.getBoundingClientRect().height || size.value.head;
    if (Math.abs(row - size.value.row) > 0.01 || Math.abs(head - size.value.head) > 0.01) size.value = { head, row };
    const view = body.getBoundingClientRect();
    const next = new Map<string, [number, number]>();
    for (const el of host.value.querySelectorAll<HTMLElement>("[data-rows]")) {
      const no = el.dataset.rows!;
      const top = el.getBoundingClientRect().top + head;
      const r = rowRange(view.top - top, view.bottom - top, row, count(no));
      if (r) next.set(no, r);
    }
    const old = ranges.value;
    if (next.size === old.size && [...next].every(([no, r]) => old.get(no)?.[0] === r[0] && old.get(no)?.[1] === r[1])) return;
    leaveInput(next);
    ranges.value = next;
  }
  const later = () => {
    raf ||= requestAnimationFrame(sync);
  };

  function detach() {
    cancelAnimationFrame(raf);
    raf = 0;
    ob?.disconnect();
    body?.removeEventListener("scroll", later);
    body = null;
  }
  watch(
    host,
    (el) => {
      detach();
      ranges.value = new Map();
      body = el?.closest<HTMLElement>(scroller) ?? null;
      if (!el || !body) return;
      body.addEventListener("scroll", later, { passive: true });
      ob = new ResizeObserver(later);
      ob.observe(el);
      ob.observe(body);
      sync();
    },
    { flush: "post" },
  );
  onUnmounted(detach);

  /** 块的高度占位：未渲染时整块，渲染后为表格上、下没渲染的行 */
  function holdStyle(no: string): Record<string, string> {
    const { head, row } = size.value;
    const n = count(no);
    const r = ranges.value.get(no);
    if (!r) return { height: `${head + n * row}px` };
    return { "--rows-above": `${r[0] * row}px`, "--rows-below": `${Math.max(0, n - r[1]) * row}px` };
  }

  /** 滚动到单据的第 i 行（放在中间）并等它渲染出来，返回该行元素 */
  async function reveal(no: string, i: number): Promise<HTMLElement | null> {
    for (let k = 0; k < 30; k++) {
      await nextTick();
      const el = [...(host.value?.querySelectorAll<HTMLElement>("[data-rows]") ?? [])].find((x) => x.dataset.rows === no);
      if (el && body) {
        const r = ranges.value.get(no);
        const tr = r && i >= r[0] && i < r[1] ? el.querySelectorAll<HTMLElement>(".el-table__row")[i - r[0]] : null;
        // 列在表格挂载后才注册，行里有内容了才算出来
        if (tr?.querySelector(".cell")) {
          tr.scrollIntoView({ block: "center" });
          return tr;
        }
        const { head, row } = size.value;
        const top = el.getBoundingClientRect().top - body.getBoundingClientRect().top + head + i * row;
        body.scrollTop += top - (body.clientHeight - row) / 2;
        sync();
      }
      await new Promise((ok) => setTimeout(ok, 16));
    }
    return null;
  }

  return { ranges, holdStyle, reveal, sync };
}
