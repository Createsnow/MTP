import test from "node:test";
import assert from "node:assert/strict";
import { headerKey, normDate, parsePallets, parseTsv } from "./palletPaste.js";

test("headers: packing-sheet names, units and brackets ignored, no half matches", () => {
  assert.equal(headerKey("托盘号"), "pallet");
  assert.equal(headerKey(" 生产PI "), "pi_no");
  assert.equal(headerKey("毛重(kg)"), "box_kg");
  assert.equal(headerKey("重量"), "box_kg");
  assert.equal(headerKey("托盘尺寸（cm）"), "size_text");
  assert.equal(headerKey("托盘总重"), "gross_kg");
  assert.equal(headerKey("Pallet size"), "size_text");
  assert.equal(headerKey("托盘号码"), undefined);
  assert.equal(headerKey("是否带TM"), undefined);
});

test("tsv: quoted cells keep tabs / newlines; blank rows dropped", () => {
  assert.deepEqual(parseTsv('a\t"x\ny"\tb\r\n\t\t\n"q""q"\tz'), [["a", "x\ny", "b"], ['q"q', "z"]]);
  assert.equal(normDate("2026/11/2"), "2026-11-02");
  assert.equal(normDate("2026.11.13"), "2026-11-13");
});

test("merged pallet cells: blank 托盘号 joins the pallet above; order / PI carried down", () => {
  const text = [
    "生产单号\t生产PI\t箱号\t项数\t数量\t毛重\t箱子尺寸\t托盘号\t托盘尺寸\t托盘材质\t托盘总重",
    "ADT2026100569\t0527-3285-HKTM\t01\t1\t1\t20\t\t1\t125*125*135\tIPPC重蒸托盘\t339",
    "\t\t02-16\t2\t15\t20\t\t\t\t\t",
    "\t\t17\t13\t1\t21\t\t2\t125*125*135\t\t367.9",
    "ADT2026100570\t\t18-32\t14\t15\t21\t\t\t\t\t",
  ].join("\n");
  const r = parsePallets(text);
  assert.equal(r.header, true);
  assert.deepEqual(r.ignored, ["箱子尺寸"]);
  assert.equal(r.pallets.length, 2);
  assert.deepEqual(r.pallets.map((p) => [p.src, p.rows]), [["1", [2, 3]], ["2", [4, 5]]]);
  const [a, b] = r.pallets.map((p) => p.body);
  assert.equal(a.size_text, "125*125*135");
  assert.equal(a.gross_kg, "339");
  assert.deepEqual(a.lines.map((x) => [x.order_no, x.pi_no, x.box_from, x.qty, x.box_kg]), [
    ["ADT2026100569", "0527-3285-HKTM", "01", "1", "20"],
    ["ADT2026100569", "0527-3285-HKTM", "02-16", "15", "20"],
  ]);
  assert.equal(b.material, undefined);
  assert.deepEqual(b.lines.map((x) => [x.order_no, x.pi_no, x.box_from]), [
    ["ADT2026100569", "0527-3285-HKTM", "17"],
    ["ADT2026100570", "0527-3285-HKTM", "18-32"],
  ]);
  // 不沿用：空的就是空
  const r2 = parsePallets(text, { inherit: false });
  assert.equal(r2.pallets[0].body.lines[1].order_no, "");
});

test("no header: default column order; same pallet number on consecutive rows = one pallet", () => {
  const text = "1/2\tADT1\tP1\t001-036\t1\t1260\t5.4\t102*102*140\tIPPC熏蒸托盘\t13\n1/2\tADT1\tP1\t037\t2\t20\t1\n2/2\tADT1\tP1\t038-060\t2\t800\t5";
  const r = parsePallets(text);
  assert.equal(r.header, false);
  assert.deepEqual(r.pallets.map((p) => [p.src, p.body.lines.length]), [["1/2", 2], ["2/2", 1]]);
  assert.equal(r.pallets[0].body.tare_kg, "13");
  assert.equal(r.pallets[0].body.lines[0].box_kg, "5.4");
});

test("no pallet column: every row is its own pallet", () => {
  const r = parsePallets("箱号\t数量\t托盘尺寸\n01-20\t20\t97*97*135\n21-28\t8\t97*97*62");
  assert.deepEqual(r.pallets.map((p) => [p.src, p.body.size_text, p.body.lines[0].box_from]), [
    ["", "97*97*135", "01-20"],
    ["", "97*97*62", "21-28"],
  ]);
});
