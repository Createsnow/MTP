/**
 * 生成与分配页的范围选择（F-09 生成范围、F-11 分配范围）。
 * 勾选单据 = 整单；点选物料行 = 按物料行。两者只有一种生效（生成时的排号顺序见 genOrder）：
 * 已勾选单据时再点选物料行，先把已勾选的单据展开成它们的物料行（顺序不变）；已点选物料行时再勾选单据，
 * 把该单据的物料行按序号接在后面。都不选时不能选规则、不能生成。
 *
 * linesOf(billNo) 返回该单据的物料行 [{ bill_no, seq }]，按序号从小到大。
 * @typedef {{ bill_no: string, seq: number }} LineRef
 * @typedef {{ bills: string[], lines: LineRef[] }} Sel
 */

const same = (a, b) => a.bill_no === b.bill_no && a.seq === b.seq;
const ref = (l) => ({ bill_no: l.bill_no, seq: l.seq });

/** @returns {Sel} */
export function emptySel() {
  return { bills: [], lines: [] };
}

/** 选中的物料行（勾选的单据展开成物料行），按排号顺序。 */
export function selectedLines(sel, linesOf) {
  return sel.lines.length ? sel.lines : sel.bills.flatMap((no) => linesOf(no).map(ref));
}

/** 勾选 / 取消勾选单据。 */
export function toggleBill(sel, billNo, on, linesOf) {
  if (sel.lines.length) {
    const rest = sel.lines.filter((x) => x.bill_no !== billNo);
    return { bills: [], lines: on ? [...rest, ...linesOf(billNo).map(ref)] : rest };
  }
  const rest = sel.bills.filter((x) => x !== billNo);
  return { bills: on ? [...rest, billNo] : rest, lines: [] };
}

/** 点选 / 取消点选物料行；已勾选单据时先展开成物料行。 */
export function toggleLine(sel, line, on, linesOf) {
  const rest = selectedLines(sel, linesOf).filter((x) => !same(x, line));
  return { bills: [], lines: on ? [...rest, ref(line)] : rest };
}

/** 物料行的排号次序（从 0 起），没选中为 -1；整单勾选时不标物料行次序。 */
export function lineOrder(sel, line) {
  return sel.lines.findIndex((x) => same(x, line));
}

/** 单据勾选框：checked / indeterminate，以及整单勾选时的次序（从 0 起，没有为 -1）。 */
export function billMark(sel, billNo, linesOf) {
  if (!sel.lines.length) {
    const order = sel.bills.indexOf(billNo);
    return { checked: order >= 0, indeterminate: false, order };
  }
  const all = linesOf(billNo);
  const n = all.filter((l) => sel.lines.some((x) => same(x, l))).length;
  return { checked: n > 0 && n === all.length, indeterminate: n > 0 && n < all.length, order: -1 };
}

/** 全部单据的勾选框（Map：单据编号 → 同 billMark）：一次算完，单据、物料行多时不必每张单据都扫一遍已选的行。 */
export function billMarks(sel, billNos, linesOf) {
  const out = new Map();
  if (!sel.lines.length) {
    const order = new Map();
    sel.bills.forEach((no, i) => order.has(no) || order.set(no, i));
    for (const no of billNos) out.set(no, { checked: order.has(no), indeterminate: false, order: order.get(no) ?? -1 });
    return out;
  }
  const picked = new Map();
  for (const l of sel.lines) {
    if (!picked.has(l.bill_no)) picked.set(l.bill_no, new Set());
    picked.get(l.bill_no).add(l.seq);
  }
  for (const no of billNos) {
    const seqs = picked.get(no);
    const all = seqs ? linesOf(no) : [];
    const n = all.filter((l) => seqs.has(l.seq)).length;
    out.set(no, { checked: n > 0 && n === all.length, indeterminate: n > 0 && n < all.length, order: -1 });
  }
  return out;
}

/** 发给后台的范围：{ scope, bills } / { scope, lines }；都没选时为 null（生成页不能选规则、不能生成）。 */
export function scopeBody(sel) {
  if (sel.lines.length) return { scope: "LINES", lines: sel.lines };
  if (sel.bills.length) return { scope: "BILLS", bills: sel.bills };
  return null;
}

/**
 * 本次生成数量（所选物料行整行额度之和）与单次上限：超过硬上限为 "MAX"（须少选几行），
 * 超过默认上限且没勾选「解除限制」为 "UNLOCK"，否则 null。
 */
export function genLimit(qty, limits, unlocked) {
  const q = Number(qty) || 0;
  if (Number(limits?.max) > 0 && q > Number(limits.max)) return "MAX";
  if (Number(limits?.default) > 0 && q > Number(limits.default) && !unlocked) return "UNLOCK";
  return null;
}

/**
 * 生成的流水来源（预演请求体的一部分）：mode = "MAX" 接在本 PI 规则前缀的最大号之后（同一前缀各 PI 共用一套流水）；
 * "RANGE" 手动起止流水号（十进制），在空号段与未使用的号中取，不够时用 gaps（勾选的空号段 [[起, 止], …]，按从小到大），
 * 再不够（或没勾选）后台从最大号之后接着编。只填起号按单个号。
 * 返回 { body, error }：body 合并进预演请求；起止号不合法时 body 为 null、error 为 "SEQ_RANGE"。
 */
export function seqSource(mode, start, end, gaps) {
  if (mode !== "RANGE") return { body: { seq_mode: "MAX" }, error: null };
  const toInt = (v) => (v === "" || v === null || v === undefined ? null : Number(v));
  const a = toInt(start);
  const b = toInt(end) ?? a;
  if (!Number.isSafeInteger(a) || !Number.isSafeInteger(b) || a < 1 || b < a) return { body: null, error: "SEQ_RANGE" };
  const body = { seq_mode: "RANGE", seq_start: a, seq_end: b };
  // 范围不够时剩下的号用的空号段（按从小到大）；没选为接在最大号之后（请求体与原来相同）
  const picked = (gaps || []).map((g) => [Number(g[0]), Number(g[1])]).sort((x, y) => x[0] - y[0]);
  if (picked.length) body.seq_gaps = picked;
  return { body, error: null };
}

/**
 * 双 SN 第二 SN 的流水（预演请求体的一部分，2026-12-28）：mode = "FOLLOW" 跟随第一 SN（默认：十进制流水与第一 SN 相同，
 * 第二前缀下该流水已有号时第一、第二 SN 一起跳过）；"MAX" / "RANGE" 为独立编号，在第二前缀下排，含义同 seqSource。
 * 返回 { body, error }：body 的键为 seq2_mode / seq2_start / seq2_end / seq2_gaps；起止号不合法时 body 为 null。
 */
export function seq2Source(mode, start, end, gaps) {
  if (mode !== "MAX" && mode !== "RANGE") return { body: { seq2_mode: "FOLLOW" }, error: null };
  const r = seqSource(mode, start, end, gaps);
  if (!r.body) return r;
  return { body: Object.fromEntries(Object.entries(r.body).map(([k, v]) => [k.replace(/^seq_/, "seq2_"), v])), error: null };
}

/**
 * 「选规则」的默认前缀。rulePrefix 为生成详情的 rule_prefix（见后台 rules.pi_prefix），lines 为所选物料行（按点选顺序）。
 * - 本 PI 已登记规则（rulePrefix.custom 非空；一个 PI 一个规则前缀）：沿用登记的前缀 rulePrefix.prefix；
 * - 否则：点选的第一个单据编码后 7 位；
 * - 都取不到：PI 第一张单据编码后 7 位（rulePrefix.prefix）。
 */
export function defaultRulePrefix(rulePrefix, lines) {
  if (rulePrefix?.custom) return rulePrefix.prefix;
  return (lines?.[0]?.bill_no ?? "").slice(-7) || rulePrefix?.prefix || "";
}

const ATTACH_NUM = /^\d+(\.\d+)?$/;

/** 附件项次的比较键：两个附件项次键相同 = compareAttach 为 0（数字去掉前导 0、小数末尾 0；不是数字的为原文）。 */
function attachKey(a) {
  const v = String(a ?? "").trim();
  if (!ATTACH_NUM.test(v)) return `T${v}`;
  const [i, f = ""] = v.split(".");
  return `N${i.replace(/^0+/, "")}.${f.replace(/0+$/, "")}`;
}

/** 附件项次按数字比大小（"2" 在 "10" 前，"01" 与 "1" 相同，不限位数）；不是数字的排在数字之后、按文字比。
 *  与后台 generate.attach_order 一致。返回 -1 / 0 / 1。 */
export function compareAttach(a, b) {
  const x = String(a ?? "").trim();
  const y = String(b ?? "").trim();
  const nx = ATTACH_NUM.test(x);
  const ny = ATTACH_NUM.test(y);
  if (nx !== ny) return nx ? -1 : 1;
  if (!nx) return x < y ? -1 : x > y ? 1 : 0;
  const split = (v) => {
    const [i, f = ""] = v.split(".");
    return [i.replace(/^0+/, ""), f.replace(/0+$/, "")];
  };
  const [ix, fx] = split(x);
  const [iy, fy] = split(y);
  if (ix.length !== iy.length) return ix.length < iy.length ? -1 : 1;
  if (ix !== iy) return ix < iy ? -1 : 1;
  const n = Math.max(fx.length, fy.length);
  const px = fx.padEnd(n, "0");
  const py = fy.padEnd(n, "0");
  return px < py ? -1 : px > py ? 1 : 0;
}

/**
 * 生成的排号顺序（与后台 generate._gen_order 一致）：所选物料行不分单据（不分组织）按附件项次从小到大
 * （compareAttach），一个项次排完再排下一个；项次相同时：
 * - byClick（点选物料行）：严格按点击先后（lines 即点击顺序），不按单据分组；
 * - 否则（勾整张单据）：按单据勾选先后（第一次出现的先后），同一单据内按行号（单据序号）从小到大。
 * attachOf(line) 取物料行的附件项次。返回新数组。
 */
export function genOrder(lines, attachOf, byClick = false) {
  if (byClick) {
    const idx = new Map(lines.map((l, i) => [l, i]));
    return [...lines].sort((a, b) => compareAttach(attachOf(a), attachOf(b)) || idx.get(a) - idx.get(b));
  }
  const rank = new Map();
  for (const l of lines) if (!rank.has(l.bill_no)) rank.set(l.bill_no, rank.size);
  return [...lines].sort(
    (a, b) => compareAttach(attachOf(a), attachOf(b)) || rank.get(a.bill_no) - rank.get(b.bill_no) || a.seq - b.seq,
  );
}

/**
 * 生成页、分配页（待分配页签）单据下物料行的显示顺序：按附件项次（line.attach_no；生成页为已保存的生效值，
 * 分配页为号上的值）从小到大（compareAttach），附件项次为空的排在最后，项次相同按行号（单据序号）从小到大。
 * 只管显示，不影响勾选、排号与分配范围。返回新数组。
 */
export function lineSort(lines) {
  const attach = (l) => String(l.attach_no ?? "").trim();
  return [...lines].sort((a, b) => {
    const x = attach(a);
    const y = attach(b);
    if (!x !== !y) return x ? -1 : 1;
    return compareAttach(x, y) || a.seq - b.seq;
  });
}

/**
 * 附件项次相同（按数字比相同）的物料行，不分单据：[{ attach, lines }]；附件项次为空的不算。各组按附件项次从小到大列出。
 * lines 须已按生成顺序排好（genOrder 的结果或预演的 items），组内保持该顺序（单据按勾选 / 点选先后，同一单据内按行号）。
 */
export function dupAttach(lines, attachOf) {
  const groups = [];
  const byKey = new Map();
  for (const l of lines) {
    const v = String(attachOf(l) ?? "").trim();
    if (!v) continue;
    const k = attachKey(v);
    let g = byKey.get(k);
    if (!g) {
      g = { attach: v, lines: [] };
      byKey.set(k, g);
      groups.push(g);
    }
    g.lines.push(l);
  }
  return groups
    .filter((g) => g.lines.length > 1)
    .sort((a, b) => compareAttach(a.attach, b.attach))
    .map((g) => ({ ...g, lines: [...g.lines] }));
}

const ROW_STEP = 20;

/**
 * 物料行表格按可见范围渲染的行 [起, 止)：top / bottom 为可见范围上、下边相对第一行顶部的位置（像素），rowH 行高，n 总行数。
 * 上下各多渲染一段、起止按 ROW_STEP 取整（滚动几行不重画）；整张表离可见范围较远时为 null（不渲染）。
 * @returns {[number, number] | null}
 */
export function rowRange(top, bottom, rowH, n) {
  const a = Math.floor(top / rowH) - ROW_STEP / 2;
  const b = Math.ceil(bottom / rowH) + ROW_STEP / 2;
  if (n <= 0 || b <= 0 || a >= n) return null;
  return [Math.max(0, Math.floor(a / ROW_STEP) * ROW_STEP), Math.min(n, Math.ceil(b / ROW_STEP) * ROW_STEP)];
}

/**
 * 各行高度不同的表格按可见范围渲染的行 [from, to) 与上下占位高度：heights 为各行高度（像素），top / bottom 为可见范围
 * 相对第一行顶部的位置。上下各多渲染一段、起止按 ROW_STEP 取整。
 * @param {number[]} heights
 */
export function tallRange(heights, top, bottom) {
  const n = heights.length;
  let y = 0;
  let a = 0;
  while (a < n && y + heights[a] <= top) y += heights[a++];
  let b = a;
  while (b < n && y < bottom) y += heights[b++];
  const from = Math.max(0, Math.floor((Math.min(a, n - 1) - ROW_STEP / 2) / ROW_STEP) * ROW_STEP);
  const to = Math.min(n, Math.ceil((b + ROW_STEP / 2) / ROW_STEP) * ROW_STEP);
  const sum = (i, j) => heights.slice(i, j).reduce((x, h) => x + h, 0);
  return { from, to, above: sum(0, from), below: sum(to, n) };
}
