import test from "node:test";
import assert from "node:assert/strict";
import { activeGroups, autoSeq, candidates, defaultCfg, groupKey, groupsOf, lineIssue, linesBody, selectedQty, sn2Bad } from "./transferLines.js";

const ROWS = [
  { material_code: "M1", attach_no: "1", factory_code: "A", qty: 5, customers: ["C1"], attach_nos: ["1"], lengths: ["100"] },
  { material_code: "M1", attach_no: "2", factory_code: "A", qty: 3, customers: ["C1"], attach_nos: ["2"], lengths: ["100"] },
  { material_code: "M2", attach_no: "1", factory_code: "A", qty: 4, customers: ["C1"], attach_nos: ["1"], lengths: ["200"] },
  { material_code: "M2", attach_no: "1", factory_code: "B", qty: 9, customers: ["C1"], attach_nos: ["1"], lengths: ["200"] },
];
const TARGET = [
  { seq: 1, material_code: "M1", attach_no: "1", length: "100" },
  { seq: 2, material_code: "M1", attach_no: "2", length: "100" },
  { seq: 3, material_code: "M1", attach_no: "2", length: "100" },
  { seq: 4, material_code: "M2", attach_no: "1", length: "300" },
  { seq: 5, material_code: "M2", attach_no: "1", length: "200" },
];
const cfg = (x = {}) => ({ ...defaultCfg(), ...x });

test("material code and attachment item are grouped at the same level, per source org", () => {
  const gs = groupsOf(ROWS, "A");
  assert.deepEqual(gs.map((g) => [g.material_code, g.attach_no, g.qty]), [["M1", "1", 5], ["M1", "2", 3], ["M2", "1", 4]]);
  assert.equal(groupsOf(ROWS, "B")[0].qty, 9);
  assert.deepEqual(groupsOf([{ ...ROWS[0], attach_no: undefined }], "A")[0].attach_no, "1", "older payloads: attach_nos");
  const merged = groupsOf([{ ...ROWS[0], seqs: [3] }, { ...ROWS[0], factory_code: "A", seqs: [1, 3] }], "A");
  assert.deepEqual(merged[0].seqs, [1, 3], "ERP line Nos. of the group, merged and sorted");
  assert.deepEqual(groupsOf(ROWS, "A")[0].seqs, [], "older payloads without seqs");
});

test("only lines with the same material code and attachment item are candidates", () => {
  const [m1a, m1b, m2] = groupsOf(ROWS, "A");
  assert.deepEqual(candidates(TARGET, m1a).map((l) => l.seq), [1]);
  assert.deepEqual(candidates(TARGET, m1b).map((l) => l.seq), [2, 3]);
  assert.equal(autoSeq(TARGET, m1a, cfg()), 1);
  assert.equal(autoSeq(TARGET, m1b, cfg()), undefined, "two fitting lines: choose one");
  assert.equal(autoSeq(TARGET, m1b, cfg({ to_seq: 3 })), 3, "keeps a valid choice");
  assert.equal(autoSeq(TARGET, m2, cfg()), 5, "picks the only line whose length matches");
  assert.equal(autoSeq(TARGET, m1a, cfg({ to_seq: 4 })), 1, "drops a line of another material");
});

test("line issues", () => {
  const [m1a, m1b, m2] = groupsOf(ROWS, "A");
  assert.equal(lineIssue("MATERIAL", m1a, cfg({ to_seq: 1 }), TARGET, false), "");
  assert.equal(lineIssue("MATERIAL", m1b, cfg(), TARGET, false), "PICK_SEQ");
  assert.equal(lineIssue("MATERIAL", m1b, cfg(), TARGET, true), "", "same bill: stays on its own line");
  assert.equal(lineIssue("MATERIAL", m2, cfg(), [TARGET[3]], false), "LENGTH");
  assert.equal(lineIssue("MATERIAL", m2, cfg(), [TARGET[0]], false), "NO_MATCH");
  assert.equal(lineIssue("MATERIAL", m1a, cfg({ mode: "RANGE", to_seq: 1 }), TARGET, false), "NEED_SN");
  assert.equal(lineIssue("MATERIAL", m1a, cfg({ mode: "QTY", qty: 6, to_seq: 1 }), TARGET, false), "BAD_QTY");
  assert.equal(lineIssue("MATERIAL", m1a, cfg({ mode: "QTY", qty: 5, to_seq: 1 }), TARGET, false), "");
  assert.equal(lineIssue("BILL", m1a, cfg({ mode: "QTY", to_seq: 1 }), TARGET, false), "", "whole bill ignores the mode");
});

test("request lines and selected quantity", () => {
  const gs = groupsOf(ROWS, "A");
  const cfgs = {
    [groupKey("M1", "1")]: cfg({ checked: true, mode: "QTY", qty: 2, to_seq: 1 }),
    [groupKey("M1", "2")]: cfg({ checked: true, mode: "RANGE", start_sn: " S1 ", end_sn: "", to_seq: 3 }),
    [groupKey("M2", "1")]: cfg({ checked: false, to_seq: 5 }),
  };
  assert.equal(activeGroups("MATERIAL", gs, cfgs).length, 2);
  assert.deepEqual(linesBody("MATERIAL", gs, cfgs), [
    { material_code: "M1", attach_no: "1", mode: "QTY", start_sn: null, end_sn: null, qty: 2, to_seq: 1 },
    { material_code: "M1", attach_no: "2", mode: "RANGE", start_sn: "S1", end_sn: null, qty: null, to_seq: 3 },
  ]);
  assert.equal(selectedQty("MATERIAL", gs, cfgs), 3);
  assert.deepEqual(linesBody("BILL", gs, cfgs).map((l) => [l.mode, l.to_seq]), [["ALL", 1], ["ALL", 3], ["ALL", 5]]);
  assert.equal(selectedQty("BILL", gs, cfgs), 12);
  cfgs[groupKey("M1", "2")].end_sn = "S9";
  assert.equal(selectedQty("MATERIAL", gs, cfgs), null, "a range is counted in the confirm box");
});

test("dual SN: lines whose SN2 setting differs are greyed and not auto-picked (2026-12-30)", () => {
  // 双 SN 的 PI：带 SN2 的号（Y）只能转到生成 SN2 的行，不带的（N）只能转到不生成的行；单 SN 的目标 PI（sn2_off 为 null）不按行判断
  const rows = [
    { material_code: "M1", attach_no: "1", factory_code: "A", qty: 5, customers: [], lengths: ["100"], seqs: [1], sn2s: ["Y"] },
    { material_code: "M1", attach_no: "1", factory_code: "A", qty: 2, customers: [], lengths: ["100"], seqs: [2], sn2s: ["N"] },
    { material_code: "M2", attach_no: "1", factory_code: "A", qty: 3, customers: [], lengths: ["200"], seqs: [3], sn2s: ["N"] },
  ];
  const [mixed, off] = groupsOf(rows, "A");
  assert.deepEqual(mixed.sn2s, ["Y", "N"], "kinds of the group, merged");
  assert.deepEqual(groupsOf(ROWS, "A")[0].sn2s, [], "single-SN PI or older payloads: none");
  const target = [
    { seq: 7, material_code: "M1", attach_no: "1", length: "100", sn2_off: false },
    { seq: 8, material_code: "M1", attach_no: "1", length: "100", sn2_off: true },
    { seq: 9, material_code: "M2", attach_no: "1", length: "200", sn2_off: false },
    { seq: 10, material_code: "M2", attach_no: "1", length: "200", sn2_off: true },
    { seq: 11, material_code: "M2", attach_no: "1", length: "200", sn2_off: null },
  ];
  assert.equal(sn2Bad(target[0], mixed, "ALL"), true, "all SNs: both kinds must fit");
  assert.equal(sn2Bad(target[0], mixed, "QTY"), false, "part of the group: one kind fits");
  assert.equal(sn2Bad(target[2], off, "ALL"), true, "SNs without SN2 cannot go to a line that generates SN2");
  assert.equal(sn2Bad(target[3], off, "ALL"), false);
  assert.equal(sn2Bad(target[4], off, "ALL"), false, "single-SN target PI: not checked per line");
  assert.equal(autoSeq(target.slice(2, 4), off, cfg()), 10, "picks the only line whose SN2 setting fits");
  assert.equal(lineIssue("MATERIAL", off, cfg(), target.slice(2, 3), false), "SN2");
  assert.equal(lineIssue("MATERIAL", off, cfg(), target.slice(2, 4), false), "PICK_SEQ");
  assert.equal(lineIssue("MATERIAL", off, cfg(), target.slice(2, 3), true), "", "same bill: stays on its own line");
  assert.equal(lineIssue("MATERIAL", { ...off, lengths: ["300"] }, cfg(), target.slice(2, 4), false), "LENGTH", "length first");
});
