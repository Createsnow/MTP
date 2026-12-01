import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_CHARSETS, TEMPLATES, addIndex, charsetError, charsetOf, normCharset, attachText, attachWarn, growWarn, maxSeqOf, seqText, autoIndex, blockReason, defaultParts, formatDate, fromSpec, insertAt, isoWeek, movePart, moveTo, newErrors, newPart,
  partValue, partsSig, sampleSegments, todayIn, toSpec,
} from "./snParts.js";

const P = (kind, extra = {}) => ({ ...newPart(kind, "2026-11-05"), ...extra });
const ctx = { pi: "P2610-0701", billNo: "26100701" };
const codes = (r) => r.errors.map((e) => e.code);

/** 与后台 encoding.format_sn 同算法（10 / 32 进制），只用来核对换算结果能拼出示例 SN */
const CS = { 10: "0123456789", 32: "0123456789ABCDEFGHIJKLMNOPQRSTUV" };
function sn(spec, seq, length = "", unit = "") {
  let s = "";
  for (let i = 0, x = seq; i < spec.seq_len; i++, x = Math.floor(x / spec.base)) s = (spec.charset || CS[spec.base])[x % spec.base] + s;
  const len = spec.length_pad ? length.padStart(spec.length_pad, "0") : length;
  const mid = spec.with_length ? spec.sep_before + len + spec.sep_after : "";
  return spec.prefix + s + mid + (spec.with_unit ? unit : "") + spec.suffix;
}

test("ISO week and date formats", () => {
  assert.deepEqual(isoWeek(2026, 11, 5), { year: 2026, week: 45 });
  assert.deepEqual(isoWeek(2026, 1, 1), { year: 2026, week: 1 });
  assert.deepEqual(isoWeek(2027, 1, 1), { year: 2026, week: 53 });
  assert.deepEqual(isoWeek(2024, 12, 30), { year: 2025, week: 1 });
  assert.equal(formatDate("YYWW", "2026-01-29"), "2605");
  assert.equal(formatDate("YYYYWW", "2027-01-01"), "202653");
  assert.equal(formatDate("YYMMDD", "2026-10-26"), "261026");
  assert.equal(formatDate("YYYYMMDD", "2026-04-09"), "20260409");
  assert.equal(formatDate("YYMM", "2026-04-09"), "2604");
  assert.equal(formatDate("YY", "2026-04-09"), "26");
  assert.equal(formatDate("YYMMDD", "2026-02-30"), "");
  assert.equal(formatDate("YYMMDD", ""), "");
});

test("today in the display time zone", () => {
  const now = Date.UTC(2026, 10, 4, 17, 0); // 11-04 17:00 UTC = 11-05 01:00 东八区
  assert.equal(todayIn(480, now), "2026-11-05");
  assert.equal(todayIn(0, now), "2026-11-04");
});

test("default is bill No. last 7 + 4-digit base-10 serial (same as before)", () => {
  const r = toSpec(defaultParts(), ctx);
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.spec, {
    prefix: "6100701", base: 10, seq_len: 4, with_length: false, length_pad: 0, sep_before: "", sep_after: "",
    with_unit: false, suffix: "", seq_start: null, seq_grow: true,
  });
});

test("PI and bill No. cut", () => {
  assert.equal(partValue(P("BILL", { cut: "ALL" }), ctx), "26100701");
  assert.equal(partValue(P("BILL", { cut: "FIRST", n: 4 }), ctx), "2610");
  assert.equal(partValue(P("PI", { cut: "LAST", n: 4 }), ctx), "0701");
});

test("collected formats map onto the existing fields", () => {
  const cases = [
    // #1 CS-年周-流水-米数单位
    [[P("TEXT", { text: "CS" }), P("SEP"), P("DATE", { fmt: "YYWW", date: "2026-01-29" }), P("SEP"), P("SEQ"), P("SEP"), P("LEN", { pad: 3 }), P("UNIT")], 1, "CS-2605-0001-012M"],
    // #2 订单号-08 + 流水 + 米数单位
    [[P("BILL", { cut: "ALL" }), P("SEP"), P("TEXT", { text: "08" }), P("SEQ"), P("LEN", { pad: 3 }), P("UNIT")], 1, "26100701-080001012M"],
    // #3 订单号-SX-流水-米数-单位
    [[P("BILL", { cut: "ALL" }), P("SEP"), P("TEXT", { text: "SX" }), P("SEP"), P("SEQ", { len: 3 }), P("SEP"), P("LEN", { pad: 3 }), P("SEP"), P("UNIT")], 1, "26100701-SX-001-012-M"],
    // #5 年月日-Z01-流水
    [[P("DATE", { date: "2026-10-26" }), P("SEP"), P("TEXT", { text: "Z" }), P("TEXT", { text: "01" }), P("SEP"), P("SEQ", { len: 3 })], 1, "261026-Z01-001"],
    // #7 字母日期码（手动输入的固定文本）+ 数字标识 + 流水
    [[P("TEXT", { text: "AVFH" }), P("TEXT", { text: "6" }), P("SEQ")], 8, "AVFH60008"],
    // #8 CC-年月日流水-米数单位-01-04
    [[P("TEXT", { text: "CC" }), P("SEP"), P("DATE", { date: "2026-10-26" }), P("SEQ"), P("SEP"), P("LEN", { pad: 3 }), P("UNIT"), P("SEP"), P("TEXT", { text: "01" }), P("SEP"), P("TEXT", { text: "04" })], 1, "CC-2610260001-012M-01-04"],
    // #11 81 + 年周 + 4 位 32 进制（01AD = 1357）
    [[P("TEXT", { text: "81" }), P("DATE", { fmt: "YYWW", date: "2026-11-05" }), P("SEQ", { base: 32 })], 1357, "81264501AD"],
    // #15 年月日 + 5 位流水
    [[P("DATE", { date: "2026-04-09" }), P("SEQ", { len: 5 })], 1, "26040900001"],
  ];
  for (const [parts, seq, expect] of cases) {
    const r = toSpec(parts, ctx);
    assert.deepEqual(r.errors, [], expect);
    assert.equal(sn(r.spec, seq, "12", "M"), expect);
  }
});

test("text after length without unit goes to the suffix", () => {
  const r = toSpec([P("BILL"), P("SEQ"), P("SEP"), P("LEN"), P("SEP"), P("TEXT", { text: "A" })], ctx);
  assert.deepEqual(r.errors, []);
  assert.equal(r.spec.sep_before, "-");
  assert.equal(r.spec.sep_after, "");
  assert.equal(r.spec.suffix, "-A");
});

test("order rules", () => {
  assert.deepEqual(codes(toSpec([P("BILL")], ctx)), ["NO_SEQ"]);
  assert.deepEqual(codes(toSpec([P("SEQ"), P("BILL")], ctx)), ["PREFIX_EMPTY"]);
  assert.deepEqual(codes(toSpec([P("TEXT", { text: " " }), P("SEQ")], ctx)), ["PREFIX_EMPTY"]);
  assert.deepEqual(codes(toSpec([P("BILL"), P("LEN"), P("SEQ")], ctx)), ["AFTER_SEQ"]);
  assert.deepEqual(codes(toSpec([P("BILL"), P("SEQ"), P("UNIT"), P("LEN")], ctx)), ["UNIT_AFTER_LEN"]);
  assert.deepEqual(codes(toSpec([P("BILL"), P("SEQ"), P("SEP"), P("UNIT")], ctx)), ["UNIT_GAP"]);
  assert.deepEqual(codes(toSpec([P("BILL"), P("SEQ"), P("SEQ")], ctx)), ["DUPLICATE"]);
  assert.deepEqual(codes(toSpec([P("TEXT", { text: "X".repeat(33) }), P("SEQ")], ctx)), ["PREFIX_TOO_LONG"]);
  assert.deepEqual(codes(toSpec([P("BILL"), P("SEQ"), P("TEXT", { text: "Y".repeat(17) }), P("LEN")], ctx)), ["SEP_TOO_LONG"]);
});

test("start number only when a positive integer", () => {
  assert.equal(toSpec([P("BILL"), P("SEQ", { start: 101 })], ctx).spec.seq_start, 101);
  assert.equal(toSpec([P("BILL"), P("SEQ", { start: null })], ctx).spec.seq_start, null);
  assert.equal(toSpec([P("BILL"), P("SEQ", { start: 0 })], ctx).spec.seq_start, null);
});

test("existing custom rule splits back into parts and round-trips", () => {
  const spec = {
    prefix: "CS-2605-", base: 32, seq_len: 5, with_length: true, length_pad: 3, sep_before: "-", sep_after: "/",
    with_unit: true, suffix: "-01-04", seq_start: 9, seq_grow: false,
  };
  const parts = fromSpec(spec, [P("TEXT", { text: spec.prefix })]);
  assert.deepEqual(parts.map((p) => p.kind), ["TEXT", "SEQ", "SEP", "LEN", "SEP", "UNIT", "TEXT"]);
  assert.deepEqual(toSpec(parts, ctx).spec, spec);
  const plain = fromSpec({ base: 10, seq_len: 4, with_length: false, with_unit: false, suffix: "" }, [P("BILL")]);
  assert.deepEqual(plain.map((p) => p.kind), ["BILL", "SEQ"]);
});

test("move part", () => {
  const a = [P("BILL"), P("SEQ"), P("UNIT")];
  assert.deepEqual(movePart(a, 2, -1).map((p) => p.kind), ["BILL", "UNIT", "SEQ"]);
  assert.equal(movePart(a, 0, -1), a);
  assert.equal(new Set([...a, P("SEQ")].map((p) => p.id)).size, 4);
});

const kinds = (ps) => ps.map((p) => p.kind);

test("moveTo / insertAt", () => {
  const a = [P("TEXT"), P("SEP"), P("SEQ")];
  assert.deepEqual(kinds(moveTo(a, 0, 3)), ["SEP", "SEQ", "TEXT"]);
  assert.deepEqual(kinds(moveTo(a, 2, 0)), ["SEQ", "TEXT", "SEP"]);
  assert.deepEqual(kinds(moveTo(a, 0, 2)), ["SEP", "TEXT", "SEQ"]);
  assert.deepEqual(kinds(insertAt(a, 1, P("BILL"))), ["TEXT", "BILL", "SEP", "SEQ"]);
  assert.equal(a.length, 3);
});

test("placement checks only count new errors", () => {
  const a = [P("BILL"), P("SEQ"), P("UNIT")];
  assert.deepEqual(newErrors(a, moveTo(a, 2, 1), ctx), ["AFTER_SEQ"]);
  assert.deepEqual(newErrors(a, moveTo(a, 1, 0), ctx), ["UNIT_GAP", "PREFIX_EMPTY"]);
  assert.equal(blockReason(a, "LEN", 1, ctx), "AFTER_SEQ");
  assert.equal(blockReason(a, "LEN", 2, ctx), "");
  assert.equal(blockReason(a, "SEP", 2, ctx), "UNIT_GAP");
  assert.equal(blockReason(a, "UNIT", 3, ctx), "TAKEN");
  assert.equal(blockReason(a, "TEXT", 3, ctx), "");
  // 已有的错误不挡别的操作
  const bad = [P("SEQ"), P("BILL")];
  assert.deepEqual(newErrors(bad, insertAt(bad, 2, P("SEP")), ctx), []);
});

test("auto position for add", () => {
  const a = [P("BILL"), P("SEQ"), P("SEP"), P("TEXT", { text: "A" })];
  assert.equal(autoIndex(a, "UNIT", ctx), 2); // 放最后会隔着分隔符 → 紧跟流水
  assert.equal(autoIndex(a, "LEN", ctx), 4);
  assert.equal(autoIndex(a, "TEXT", ctx), 4);
  const b = [P("BILL"), P("SEQ"), P("UNIT")];
  assert.equal(autoIndex(b, "LEN", ctx), 2);
  assert.equal(autoIndex([P("BILL"), P("LEN"), P("UNIT")], "SEQ", ctx), 1);
  for (const k of ["TEXT", "SEP", "PI", "BILL", "DATE", "LEN"]) {
    assert.deepEqual(newErrors(b, insertAt(b, autoIndex(b, k, ctx), P(k)), ctx), [], k);
  }
});

test("add to prefix / suffix", () => {
  const a = [P("BILL"), P("SEQ"), P("SEP"), P("LEN"), P("UNIT")];
  assert.equal(addIndex(a, "TEXT", "PRE", ctx), 1); // 前缀：放在流水前
  assert.equal(addIndex(a, "DATE", "SUF", ctx), 5); // 后缀：放最后
  assert.equal(addIndex(a, "SEP", "SUF", ctx), 5);
  const b = [P("BILL"), P("SEQ"), P("SEP"), P("TEXT", { text: "A" })];
  for (const t of ["PRE", "SUF"]) {
    assert.equal(addIndex(b, "UNIT", t, ctx), autoIndex(b, "UNIT", ctx), t); // 米数、单位不论选哪段都只放后缀
    assert.equal(addIndex(b, "LEN", t, ctx), autoIndex(b, "LEN", ctx), t);
    for (const k of ["TEXT", "SEP", "PI", "BILL", "DATE", "LEN", "UNIT"]) {
      assert.deepEqual(newErrors(b, insertAt(b, addIndex(b, k, t, ctx), P(k)), ctx), [], `${t} ${k}`);
    }
  }
  assert.equal(addIndex([P("BILL")], "TEXT", "PRE", ctx), 1); // 没有流水时放最后
});

test("common formats are valid and spell the collected samples", () => {
  const expect = {
    BILL_SEQ: [1, "61007010001"],
    CS_WEEK: [1, "CS-2645-0001-012M"],
    BILL_SX: [1, "26100701-SX-001-012-M"],
    DATE_SEQ: [1, "26110500001"],
    WEEK_B32: [1357, "81264501AD"],
  };
  for (const [k, f] of Object.entries(TEMPLATES)) {
    const r = toSpec(f("2026-11-05"), ctx);
    assert.deepEqual(r.errors, [], k);
    assert.equal(sn(r.spec, expect[k][0], "12", "M"), expect[k][1], k);
  }
  assert.equal(partsSig(TEMPLATES.BILL_SEQ()), partsSig(defaultParts()));
  assert.notEqual(partsSig(TEMPLATES.BILL_SEQ()), partsSig(TEMPLATES.DATE_SEQ("2026-11-05")));
});

test("sample segments colour serial, length and unit", () => {
  const ps = TEMPLATES.CS_WEEK("2026-11-05");
  const segs = sampleSegments(ps, ctx, "CS-2645-0001-012M", "0001", "012", "M");
  assert.deepEqual(segs.filter((s) => s.cls).map((s) => [s.text, s.cls]), [["0001", "SEQ"], ["012", "LINE"], ["M", "LINE"]]);
  assert.equal(segs.map((s) => s.text).join(""), "CS-2645-0001-012M");
  assert.equal(sampleSegments(ps, ctx, "OTHER", "0001", "012", "M"), null);
});

test("流水位数默认值：按本 PI 全部物料行还要生成的数量（含已用到的流水、留 20% 余量），至少 4 位", async () => {
  const { seqLenFor, seqNeed, SEQ_LEN_DEFAULT } = await import("./snParts.js");
  assert.equal(SEQ_LEN_DEFAULT, 4);
  // 订单数量小：与原来相同的 4 位
  assert.equal(seqLenFor(10, seqNeed(1, 50)), 4);
  assert.equal(seqLenFor(10, seqNeed(null, 8333)), 5, "8333 × 1.2 = 9999.6 → 10000，4 位最多 9999，不够");
  assert.equal(seqNeed(null, 8333), 10000);
  assert.equal(seqLenFor(10, seqNeed(1, 8332)), 4);
  // 12 万枚：10 进制 6 位、36 进制仍 4 位（1,679,615）
  assert.equal(seqLenFor(10, seqNeed(1, 120_000)), 6);
  assert.equal(seqLenFor(36, seqNeed(1, 120_000)), 4);
  // 已用到的流水也算：下一个号 9001 + 再生成 900 枚
  assert.equal(seqNeed(9001, 900), 9000 + 1080);
  assert.equal(seqLenFor(10, seqNeed(9001, 900)), 5);
  // 判断够不够时不留余量
  assert.equal(seqNeed(9001, 900, 1), 9900);
  // 上限 12 位
  assert.equal(seqLenFor(10, 10 ** 15), 12);
  assert.equal(seqLenFor(10, NaN), 4);
});

test("seq grow (上限自动突破): default on, round-trip, text widens, max", () => {
  assert.equal(newPart("SEQ").grow, true, "默认开启");
  assert.equal(toSpec([P("BILL"), P("SEQ")], ctx).spec.seq_grow, true);
  assert.equal(toSpec([P("BILL"), P("SEQ", { grow: false })], ctx).spec.seq_grow, false);
  // 没带 seq_grow 的旧规则拆回组件按默认开启；带了按原值
  assert.equal(fromSpec({ base: 10, seq_len: 4 }, [P("BILL")])[1].grow, true);
  assert.equal(fromSpec({ base: 10, seq_len: 4, seq_grow: false }, [P("BILL")])[1].grow, false);
  const cs = "0123456789";
  assert.equal(seqText(1, 10, 4, cs, true), "0001");
  assert.equal(seqText(9999, 10, 4, cs, true), "9999");
  assert.equal(seqText(10000, 10, 4, cs, true), "10000");
  assert.equal(seqText(10000, 10, 4, cs), "0000", "关闭时与原来相同（只取低位）");
  assert.equal(maxSeqOf(10, 4), 9999);
  assert.equal(maxSeqOf(10, 4, true), 10 ** 12 - 1);
  assert.equal(maxSeqOf(36, 4, true), Number.MAX_SAFE_INTEGER);
});

test("识别码：前缀层、自增、固定字符、流水换算；不带时请求体没有 inc_* 字段", () => {
  const parts = [P("TEXT", { text: "ABC" }), P("INC", { start: 0, end: 9 }), P("SEP", { text: "-" }), P("SEQ", { len: 4 })];
  const r = toSpec(parts, ctx);
  assert.deepEqual(codes(r), []);
  assert.equal(r.spec.prefix, "ABC");
  assert.equal(r.spec.inc_start, 0);
  assert.equal(r.spec.inc_end, 9);
  assert.equal(r.spec.inc_tail, "-");
  const plain = toSpec([P("TEXT", { text: "ABC" }), P("SEQ")], ctx).spec;
  assert.equal("inc_end" in plain, false);
  // 拆回：前缀 + 识别码 + 固定字符 + 流水
  const back = fromSpec({ ...r.spec }, [P("TEXT", { text: "ABC" })]);
  assert.deepEqual(back.map((p) => p.kind), ["TEXT", "INC", "SEP", "SEQ"]);
  assert.equal(toSpec(back, ctx).spec.inc_tail, "-");
});

test("识别码：只能在流水之前、最多一个、范围 0–999、前缀不能为空；位数按结束值补 0", () => {
  assert.ok(codes(toSpec([P("TEXT", { text: "A" }), P("SEQ"), P("INC")], ctx)).includes("INC_AFTER_SEQ"));
  assert.ok(codes(toSpec([P("TEXT", { text: "A" }), P("INC"), P("INC"), P("SEQ")], ctx)).includes("DUPLICATE"));
  assert.ok(codes(toSpec([P("TEXT", { text: "A" }), P("INC", { start: 5, end: 3 }), P("SEQ")], ctx)).includes("INC_RANGE"));
  assert.ok(codes(toSpec([P("TEXT", { text: "A" }), P("INC", { start: 0, end: 1000 }), P("SEQ")], ctx)).includes("INC_RANGE"));
  assert.ok(codes(toSpec([P("INC"), P("SEQ")], ctx)).includes("PREFIX_EMPTY"));
  const two = P("INC", { start: 0, end: 99 });
  assert.equal(partValue(two, ctx), "00");
  assert.equal(partValue(two, { ...ctx, incText: "07" }), "07");
  // 组件库添加：紧挨流水之前
  const ps = [P("TEXT", { text: "A" }), P("SEQ"), P("LEN")];
  assert.equal(addIndex(ps, "INC", "SUF", ctx), 1);
  assert.equal(blockReason([...ps.slice(0, 1), P("INC"), ...ps.slice(1)], "INC", 1, ctx), "TAKEN");
});

test("识别码：示例分段按后台预显示的值着色", () => {
  const parts = [P("TEXT", { text: "ABC" }), P("INC", { start: 0, end: 9 }), P("SEQ", { len: 4 })];
  const segs = sampleSegments(parts, { ...ctx, incText: "2" }, "ABC20001", "0001", "", "");
  assert.deepEqual(segs, [{ text: "ABC", cls: "" }, { text: "2", cls: "INC" }, { text: "0001", cls: "SEQ" }]);
});

test("附件项次：放在前缀与流水之间，前后连接符换算成 attach_head / attach_tail；不带时请求体没有附件项次字段", () => {
  const none = toSpec([P("BILL"), P("SEQ")], ctx);
  assert.equal("with_attach" in none.spec, false);
  // 默认前后连接符都是 -
  assert.deepEqual([P("ATTACH").head, P("ATTACH").tail], ["-", "-"]);
  const r = toSpec([P("TEXT", { text: "AB" }), P("ATTACH"), P("SEQ"), P("LEN"), P("UNIT")], ctx);
  assert.deepEqual(codes(r), []);
  assert.equal(r.spec.prefix, "AB", "前连接符不算前缀");
  assert.deepEqual([r.spec.with_attach, r.spec.attach_head, r.spec.attach_tail], [true, "-", "-"]);
  // 后连接符之后到流水的固定字符并入 attach_tail
  const r2 = toSpec([P("TEXT", { text: "AB" }), P("ATTACH", { tail: "-" }), P("SEP", { text: "_" }), P("SEQ")], ctx);
  assert.equal(r2.spec.attach_tail, "-_");
  // 拆回：前缀 + 附件项次 + 流水 + …，再换算相同
  const back = fromSpec(r.spec, [P("TEXT", { text: "AB" })]);
  assert.deepEqual(back.map((p) => p.kind), ["TEXT", "ATTACH", "SEQ", "LEN", "UNIT"]);
  assert.deepEqual(toSpec(back, ctx).spec, r.spec);
  // 连接符都可以不填：不是错误，后连接符为空时提示可能重号
  const r3 = toSpec([P("TEXT", { text: "AB" }), P("ATTACH", { head: "", tail: "" }), P("SEQ")], ctx);
  assert.deepEqual(codes(r3), []);
  assert.deepEqual([r3.spec.attach_head, r3.spec.attach_tail], ["", ""]);
  assert.deepEqual(fromSpec(r3.spec, [P("TEXT", { text: "AB" })]).map((p) => [p.head, p.tail]).filter((x) => x[0] !== undefined), [["", ""]]);
  assert.equal(attachWarn(r3.spec), true);
  assert.equal(attachWarn(toSpec([P("TEXT", { text: "AB" }), P("ATTACH", { tail: "0" }), P("SEQ")], ctx).spec), true, "以数字开头同样提示");
  assert.equal(attachWarn(toSpec([P("TEXT", { text: "AB" }), P("ATTACH", { head: "" }), P("SEQ")], ctx).spec), false, "前连接符不影响");
  assert.equal(attachWarn(r.spec), false);
  assert.equal(attachWarn(none.spec), false);
  assert.ok(codes(toSpec([P("TEXT", { text: "AB" }), P("ATTACH", { head: "x".repeat(17) }), P("SEQ")], ctx)).includes("SEP_TOO_LONG"));
});

test("附件项次：只能在流水之前、最多一个、在识别码之后、前缀不能为空", () => {
  assert.ok(codes(toSpec([P("BILL"), P("SEQ"), P("ATTACH")], ctx)).includes("ATTACH_AFTER_SEQ"));
  assert.ok(codes(toSpec([P("BILL"), P("ATTACH"), P("ATTACH"), P("SEQ")], ctx)).includes("DUPLICATE"));
  assert.ok(codes(toSpec([P("BILL"), P("ATTACH"), P("INC"), P("SEQ")], ctx)).includes("ATTACH_BEFORE_INC"));
  assert.ok(codes(toSpec([P("ATTACH"), P("SEQ")], ctx)).includes("PREFIX_EMPTY"));
  // 带识别码：前缀 + 识别码 + 固定字符 + 附件项次 + 流水
  const r = toSpec([P("TEXT", { text: "C" }), P("INC"), P("SEP", { text: "_" }), P("ATTACH"), P("SEQ")], ctx);
  assert.deepEqual(codes(r), []);
  assert.equal(r.spec.prefix, "C");
  assert.equal(r.spec.inc_tail, "_");
  assert.deepEqual([r.spec.attach_head, r.spec.attach_tail], ["-", "-"]);
  // 组件库：附件项次紧挨流水之前（识别码之后）；已有时不能再加
  const ps = [P("TEXT", { text: "C" }), P("INC"), P("SEQ")];
  assert.equal(addIndex(ps, "ATTACH", "SUF", ctx), 2);
  const withAtt = insertAt(ps, 2, P("ATTACH"));
  assert.equal(blockReason(withAtt, "ATTACH", 0, ctx), "TAKEN");
  assert.equal(autoIndex(withAtt, "INC", ctx), 2);
});

test("附件项次：原样不补 0，示例分段着色", () => {
  assert.equal(attachText({ head: "-", tail: "-" }, "1"), "-1-");
  assert.equal(attachText({ head: "-", tail: "-" }, "100"), "-100-");
  assert.equal(attachText({ head: "", tail: "" }, " 7 "), "7");
  const ps = [P("TEXT", { text: "AB" }), P("ATTACH"), P("SEQ")];
  const segs = sampleSegments(ps, ctx, "AB-10-0001", "0001", "", "", "10");
  assert.deepEqual(segs.map((g) => [g.text, g.cls]), [["AB", ""], ["-10-", "LINE"], ["0001", "SEQ"]]);
  assert.equal(sampleSegments(ps, ctx, "AB0001", "0001", "", "", "10"), null);
});

test("上限自动突破：流水之后紧跟的字符可能出现在流水里时提示可能重号（只提示，不拦）", () => {
  const D10 = "0123456789", D36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";
  const spec = (parts) => toSpec([P("TEXT", { text: "P" }), ...parts], ctx).spec;
  // 带米数、米数前不填分隔符：4 位 1000 + 米数 15 与 5 位 10001 + 米数 5 都是 P100015
  assert.equal(seqText(1000, 10, 4, D10, true) + "15", seqText(10001, 10, 4, D10, true) + "5");
  assert.equal(growWarn(spec([P("SEQ"), P("LEN")]), D10), true);
  assert.equal(growWarn(spec([P("SEQ"), P("SEP", { text: "-" }), P("LEN")]), D10), false, "米数前有分隔符");
  assert.equal(growWarn(spec([P("SEQ"), P("TEXT", { text: "A" }), P("LEN")]), D36), true, "分隔符是流水里的字符");
  assert.equal(growWarn(spec([P("SEQ", { grow: false }), P("LEN")]), D10), false, "不开自动突破时流水定长，不会撞");
  // 不带米数：紧跟单位（字符表带字母时可能以字母开头）或后缀
  assert.equal(growWarn(spec([P("SEQ"), P("UNIT")]), D10), false);
  assert.equal(growWarn(spec([P("SEQ"), P("UNIT")]), D36), true);
  assert.equal(growWarn(spec([P("SEQ"), P("TEXT", { text: "#A" })]), D10), false, "后缀首字符不在字符表里");
  assert.equal(growWarn(spec([P("SEQ"), P("TEXT", { text: "9X" })]), D10), true);
  assert.equal(growWarn(spec([P("SEQ")]), D10), false, "流水在最后");
  // 规则版本（规则库）的字段名 length_sep_before 也认
  assert.equal(growWarn({ seq_grow: true, with_length: true, length_sep_before: "" }, D10), true);
  assert.equal(growWarn({ seq_grow: true, with_length: true, length_sep_before: "-" }, D10), false);
  assert.equal(growWarn(null, D10), false);
});

test("字符表（2026-12-01）：32 进制默认为 0–9、A–V；只能是数字和大写字母、长度 = 进制、不重复；空 = 默认", () => {
  assert.equal(DEFAULT_CHARSETS[32], "0123456789ABCDEFGHIJKLMNOPQRSTUV");
  assert.equal(seqText(435, 32, 4, DEFAULT_CHARSETS[32]), "00DJ");
  assert.equal(seqText(704, 32, 4, DEFAULT_CHARSETS[32]), "00M0");
  assert.equal(charsetOf(32, ""), DEFAULT_CHARSETS[32]);
  assert.equal(charsetOf(10, "9876543210"), "9876543210");
  assert.equal(charsetError(10, ""), "");
  assert.equal(charsetError(10, "9876543210"), "");
  assert.equal(charsetError(10, "98765"), "LENGTH");
  assert.equal(charsetError(10, "987654321a"), "INVALID");
  assert.equal(charsetError(10, "987654321-"), "INVALID");
  assert.equal(charsetError(10, "9876543211"), "DUPLICATE");
  assert.equal(normCharset(32, DEFAULT_CHARSETS[32]), "", "与默认字符表相同按默认");
  assert.equal(normCharset(10, " 9876543210 "), "9876543210");
});

test("流水组件的字符表：默认时请求体不带 charset；自定义时带上并往返不变；有错不能保存", () => {
  const def = toSpec([P("TEXT", { text: "P" }), P("SEQ")], ctx);
  assert.equal("charset" in def.spec, false, "默认字符表：请求体与原来相同");
  const parts = [P("TEXT", { text: "P" }), P("SEQ", { len: 3, charset: "9876543210" })];
  const r = toSpec(parts, ctx);
  assert.deepEqual(r.errors, []);
  assert.equal(r.spec.charset, "9876543210");
  assert.equal(sn(r.spec, 1), "P998", "首字符补位");
  const back = fromSpec(r.spec, [P("TEXT", { text: "P" })]);
  assert.equal(back.find((p) => p.kind === "SEQ").charset, "9876543210");
  assert.equal(fromSpec({ prefix: "P", base: 32, seq_len: 4 }, []).find((p) => p.kind === "SEQ").charset, "");
  assert.equal(fromSpec({ prefix: "P", base: 32, seq_len: 4, charset: DEFAULT_CHARSETS[32] }, []).find((p) => p.kind === "SEQ").charset, "");
  const bad = toSpec([P("TEXT", { text: "P" }), P("SEQ", { charset: "98765" })], ctx);
  assert.deepEqual(bad.errors.map((e) => e.code), ["CHARSET_LENGTH"]);
  // 上限自动突破的重号提示按实际字符表：字母字符表 + 单位
  const g = toSpec([P("TEXT", { text: "P" }), P("SEQ", { charset: "ABCDEFGHIJ" }), P("UNIT")], ctx).spec;
  assert.equal(growWarn(g, charsetOf(g.base, g.charset)), true);
  assert.equal(growWarn(g, charsetOf(g.base, "")), false);
});
