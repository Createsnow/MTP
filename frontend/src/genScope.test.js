import test from "node:test";
import assert from "node:assert/strict";
import {
  billMark, billMarks, compareAttach, defaultRulePrefix, dupAttach, emptySel, genLimit, genOrder, lineOrder,
  lineSort, rowRange, scopeBody, selectedLines, seq2Source, seqSource, tallRange, toggleBill, toggleLine,
} from "./genScope.js";

const BILLS = { A: [1, 2, 3], B: [1, 2] };
const linesOf = (no) => (BILLS[no] || []).map((seq) => ({ bill_no: no, seq }));
const L = (bill_no, seq) => ({ bill_no, seq });

test("ticking bills keeps the tick order and scopes by bill", () => {
  let s = toggleBill(emptySel(), "B", true, linesOf);
  s = toggleBill(s, "A", true, linesOf);
  assert.deepEqual(scopeBody(s), { scope: "BILLS", bills: ["B", "A"] });
  assert.deepEqual(billMark(s, "A", linesOf), { checked: true, indeterminate: false, order: 1 });
  assert.deepEqual(selectedLines(s, linesOf), [L("B", 1), L("B", 2), L("A", 1), L("A", 2), L("A", 3)]);
  s = toggleBill(s, "B", false, linesOf);
  assert.deepEqual(scopeBody(s), { scope: "BILLS", bills: ["A"] });
});

test("picking a line after ticking bills expands the bills into lines in the same order", () => {
  let s = toggleBill(emptySel(), "B", true, linesOf);
  s = toggleLine(s, L("A", 3), true, linesOf);
  assert.deepEqual(scopeBody(s), { scope: "LINES", lines: [L("B", 1), L("B", 2), L("A", 3)] });
  assert.equal(lineOrder(s, L("A", 3)), 2);
  assert.deepEqual(billMark(s, "B", linesOf), { checked: true, indeterminate: false, order: -1 });
  assert.deepEqual(billMark(s, "A", linesOf), { checked: false, indeterminate: true, order: -1 });
  s = toggleLine(s, L("B", 1), false, linesOf);
  assert.deepEqual(s.lines, [L("B", 2), L("A", 3)]);
});

test("ticking a bill while lines are picked appends its lines; unticking removes them", () => {
  let s = toggleLine(emptySel(), L("A", 2), true, linesOf);
  s = toggleBill(s, "B", true, linesOf);
  assert.deepEqual(s.lines, [L("A", 2), L("B", 1), L("B", 2)]);
  s = toggleBill(s, "A", true, linesOf);
  assert.deepEqual(s.lines, [L("B", 1), L("B", 2), L("A", 1), L("A", 2), L("A", 3)]);
  s = toggleBill(s, "B", false, linesOf);
  s = toggleBill(s, "A", false, linesOf);
  assert.equal(scopeBody(s), null, "都不选 = 整张 PI");
});

test("genLimit: over the default needs unlock, over the hard max is refused", () => {
  const limits = { default: 10000, max: 500000 };
  assert.equal(genLimit(10000, limits, false), null);
  assert.equal(genLimit(10001, limits, false), "UNLOCK");
  assert.equal(genLimit(10001, limits, true), null);
  assert.equal(genLimit(500001, limits, true), "MAX");
  assert.equal(genLimit(5, {}, false), null);
});

test("seqSource: MAX by default, RANGE needs a valid start / end (end defaults to start)", () => {
  assert.deepEqual(seqSource("MAX"), { body: { seq_mode: "MAX" }, error: null });
  assert.deepEqual(seqSource(undefined, 3, 4).body, { seq_mode: "MAX" });
  assert.deepEqual(seqSource("RANGE", 4, 7).body, { seq_mode: "RANGE", seq_start: 4, seq_end: 7 });
  assert.deepEqual(seqSource("RANGE", "5", "").body, { seq_mode: "RANGE", seq_start: 5, seq_end: 5 }, "只填起号 = 单个号");
  // 范围不够时剩下的号用勾选的空号段（按从小到大）；没勾选请求体与原来相同；MAX 时不带
  assert.deepEqual(seqSource("RANGE", 11, 15, [[100, 199], [16, 20]]).body, {
    seq_mode: "RANGE", seq_start: 11, seq_end: 15, seq_gaps: [[16, 20], [100, 199]],
  });
  assert.deepEqual(seqSource("RANGE", 11, 15, []).body, { seq_mode: "RANGE", seq_start: 11, seq_end: 15 });
  assert.deepEqual(seqSource("MAX", null, null, [[1, 2]]).body, { seq_mode: "MAX" });
  for (const [a, b] of [[null, 3], [0, 3], [5, 4], [1.5, 3], ["x", 3]]) {
    assert.deepEqual(seqSource("RANGE", a, b), { body: null, error: "SEQ_RANGE" }, `${a}~${b}`);
  }
});

test("seq2Source: second SN follows the first by default; MAX / RANGE number it independently", () => {
  assert.deepEqual(seq2Source(undefined), { body: { seq2_mode: "FOLLOW" }, error: null });
  assert.deepEqual(seq2Source("FOLLOW", 3, 4).body, { seq2_mode: "FOLLOW" });
  assert.deepEqual(seq2Source("MAX", 3, 4).body, { seq2_mode: "MAX" });
  assert.deepEqual(seq2Source("RANGE", 4, 7, [[20, 21], [10, 12]]).body, {
    seq2_mode: "RANGE", seq2_start: 4, seq2_end: 7, seq2_gaps: [[10, 12], [20, 21]],
  });
  assert.deepEqual(seq2Source("RANGE", "5", "").body, { seq2_mode: "RANGE", seq2_start: 5, seq2_end: 5 });
  assert.deepEqual(seq2Source("RANGE", 5, 4), { body: null, error: "SEQ_RANGE" });
});

test("default rule prefix: first picked bill until the PI has SNs, then the prefix in use", () => {
  const lines = [{ bill_no: "MO24000002", seq: 1 }, { bill_no: "MO24000001", seq: 1 }];
  // 还没有生成的号：点选的第一个单据编码后 7 位，不按单据编号大小
  assert.equal(defaultRulePrefix({ prefix: "4000001", custom: null }, lines), "4000002");
  // 已生成的号还在：沿用已用的前缀（含手填的），不论点选哪张单据
  assert.equal(defaultRulePrefix({ prefix: "HAND-01", custom: { seq_len: 4 } }, lines), "HAND-01");
  // 没有点选的单据：PI 第一张单据
  assert.equal(defaultRulePrefix({ prefix: "4000001", custom: null }, []), "4000001");
  // 单据编号不足 7 位：整个编号
  assert.equal(defaultRulePrefix({ prefix: "", custom: null }, [{ bill_no: "MO1", seq: 1 }]), "MO1");
  assert.equal(defaultRulePrefix(undefined, []), "");
});

test("attachment numbers compare as numbers; non-numbers go after, by text", () => {
  assert.equal(compareAttach("2", "10"), -1);
  assert.equal(compareAttach("01", "1"), 0);
  assert.equal(compareAttach("1.5", "1.50"), 0);
  assert.equal(compareAttach("1.05", "1.5"), -1);
  assert.equal(compareAttach("99999999999999999999", "100000000000000000000"), -1, "不限位数");
  assert.equal(compareAttach("A1", "999"), 1);
  assert.equal(compareAttach("A1", "B0"), -1);
  assert.equal(compareAttach(" 3 ", "3"), 0);
});

test("generation order: attachment no. first across bills, then bill pick order, then line no.", () => {
  // 单据 A：行1 项次3、行2 项次1、行3 项次2；单据 B：行1 项次2、行2 项次4、行3 项次1；先勾 B 再勾 A
  const att = { "A#1": "3", "A#2": "1", "A#3": "2", "B#1": "2", "B#2": "4", "B#3": "1" };
  const of = (l) => att[`${l.bill_no}#${l.seq}`];
  const picked = [L("B", 1), L("B", 2), L("B", 3), L("A", 1), L("A", 2), L("A", 3)];
  assert.deepEqual(genOrder(picked, of), [L("B", 3), L("A", 2), L("B", 1), L("A", 3), L("A", 1), L("B", 2)]);
  assert.deepEqual(picked[0], L("B", 1), "不改原数组");
  // 项次相同：按单据第一次出现的先后，同一单据内按行号；项次按数字比（2 与 02 相同，2 在 10 前，不是数字的排后）
  const att2 = { "A#1": "5", "B#1": "5", "A#2": "10", "B#2": "02", "A#3": "X", "B#3": "2" };
  const of2 = (l) => att2[`${l.bill_no}#${l.seq}`];
  assert.deepEqual(genOrder(picked, of2), [L("B", 2), L("B", 3), L("B", 1), L("A", 1), L("A", 2), L("A", 3)]);
  // 同一项次多张单据、每张多行：先点选的单据把该项次排完再接下一张，该项次排完再排下一个项次
  const att3 = { "A#1": "2", "A#2": "1", "A#3": "1", "B#1": "1", "B#2": "2" };
  const of3 = (l) => att3[`${l.bill_no}#${l.seq}`];
  const ab = [L("A", 1), L("A", 2), L("A", 3), L("B", 1), L("B", 2)];
  assert.deepEqual(genOrder(ab, of3), [L("A", 2), L("A", 3), L("B", 1), L("A", 1), L("B", 2)]);
  const ba = [L("B", 2), L("A", 1), L("B", 1), L("A", 3), L("A", 2)];
  assert.deepEqual(genOrder(ba, of3), [L("B", 1), L("A", 2), L("A", 3), L("B", 2), L("A", 1)], "勾整单：单据按勾选先后，单据内按行号");
  // 点选物料行：同项次严格按点击先后，不按单据分组
  assert.deepEqual(genOrder(ba, of3, true), [L("B", 1), L("A", 3), L("A", 2), L("B", 2), L("A", 1)], "点选物料行：同项次按点击先后");
});

test("duplicate attachment numbers are grouped across bills, lines in generation order", () => {
  const att = { "A#1": "1", "A#2": "01", "A#3": "2", "B#1": "2", "B#2": "", "B#3": "", "C#1": "1" };
  const of = (l) => att[`${l.bill_no}#${l.seq}`];
  const picked = [L("B", 1), L("B", 2), L("B", 3), L("A", 3), L("A", 2), L("C", 1), L("A", 1)];
  assert.deepEqual(
    dupAttach(genOrder(picked, of), of),
    [
      { attach: "1", lines: [L("A", 1), L("A", 2), L("C", 1)] },
      { attach: "2", lines: [L("B", 1), L("A", 3)] },
    ],
    "跨单据也算；组内保持生成顺序（单据按点选先后，单据内按行号）；空项次不算；各组按项次从小到大",
  );
});

test("bill lines are listed by attachment no. (numeric), empty last, ties by line no.", () => {
  const A = (seq, attach_no) => ({ bill_no: "A", seq, attach_no });
  const lines = [A(1, "10"), A(2, ""), A(3, "2"), A(4, "2"), A(5, null), A(6, "1"), A(7, "X")];
  assert.deepEqual(
    lineSort(lines).map((l) => l.seq),
    [6, 3, 4, 1, 7, 2, 5],
  );
  assert.equal(lines[0].seq, 1, "不改原数组");
});

test("billMarks gives the same marks as billMark for every bill", () => {
  const nos = ["A", "B", "X"];
  const same = (s) => {
    const all = billMarks(s, nos, linesOf);
    for (const no of nos) assert.deepEqual(all.get(no), billMark(s, no, linesOf), `${no} ${JSON.stringify(s)}`);
  };
  let s = emptySel();
  same(s);
  same((s = toggleBill(s, "B", true, linesOf)));
  same((s = toggleBill(s, "A", true, linesOf)));
  same((s = toggleLine(s, L("A", 2), false, linesOf)));
  same((s = toggleLine(s, L("B", 1), false, linesOf)));
  same((s = toggleBill(s, "A", true, linesOf)));
  same({ bills: [], lines: [L("X", 9)] });
});

test("duplicate attachment groups: numerically equal values share a group, text values must match", () => {
  const vals = ["1.50", "01.5", "1.5", "0", "00", "0.0", "A", "a", "A", "1.05", ".5", "10", "1"];
  const lines = vals.map((v, i) => ({ ...L("A", i + 1), v }));
  const got = dupAttach(lines, (l) => l.v).map((g) => [g.attach, g.lines.map((l) => l.v)]);
  assert.deepEqual(got, [["0", ["0", "00", "0.0"]], ["1.50", ["1.50", "01.5", "1.5"]], ["A", ["A", "A"]]]);
});

test("row window covers the visible rows with a margin and skips tables far away", () => {
  assert.deepEqual(rowRange(-100, 700, 40, 1500), [0, 40]);
  for (let top = 0; top < 1500 * 40 - 800; top += 777) {
    const [a, b] = rowRange(top, top + 800, 40, 1500);
    assert.ok(a <= top / 40 && (b >= (top + 800) / 40 || b === 1500) && b - a <= 80, `${top} ${a} ${b}`);
  }
  assert.deepEqual(rowRange(-100, 700, 40, 3), [0, 3]);
  assert.equal(rowRange(-5000, -4200, 40, 30), null);
  assert.equal(rowRange(9000, 9800, 40, 30), null);
  assert.equal(rowRange(0, 800, 40, 0), null);
});

test("window over rows of different heights covers the view and keeps the total height", () => {
  const hs = Array.from({ length: 1503 }, (_, i) => (i % 7 ? 33 : 33 + (i % 5) * 23));
  const sum = (xs) => xs.reduce((a, b) => a + b, 0);
  const total = sum(hs);
  for (let top = 0; top <= total - 280; top += 501) {
    const w = tallRange(hs, top, top + 280);
    const mid = sum(hs.slice(w.from, w.to));
    assert.equal(w.above + mid + w.below, total);
    assert.ok(w.above <= top && w.above + mid >= Math.min(total, top + 280) && w.to - w.from <= 60, `${top}`);
  }
  assert.deepEqual(tallRange([33, 33], 0, 320), { from: 0, to: 2, above: 0, below: 0 });
  assert.deepEqual(tallRange([], 0, 320), { from: 0, to: 0, above: 0, below: 0 });
  // 行变少后滚动位置还停在下面
  assert.equal(tallRange([33, 33, 33], 9999, 10319).to, 3);
});
