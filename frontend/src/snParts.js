/**
 * 生成页「选规则 → 自定义」的 SN 组成（F-08）：SN 由一串组件按顺序拼成，保存时换算成现有自定义规则的字段，
 * 请求体（/rules/preview、/rules/line-select 的 custom）与后台逻辑都不变。
 *
 * 组件 kind：
 * - TEXT 固定文本 / SEP 分隔符 / PI / BILL 单据编号 / DATE 日期：保存时取值，成为固定字符；
 * - SEQ 流水（进制、位数、字符表、起始号、上限自动突破）：必须且只有一个；上限自动突破默认开启（流水用完位数后自动加位，
 *   保存时为 seq_grow，后台按位数另出版本；关闭时保持原逻辑：位数按订单数量定、用完报规则位数已用尽）；
 *   字符表（charset，2026-12-01 起可改）空串 = 该进制默认字符表（DEFAULT_CHARSETS），保存时不带 charset（请求体与原来相同）；
 *   自定义时只能是数字和大写字母、长度 = 进制、不重复（charsetError），首字符用于左侧补位；
 * - LEN 米数（补 0 位数）、UNIT 单位：各最多一个，生成时取物料行的值；
 * - INC 识别码（中间件，范围 start~end，0–999，位数为结束值的位数、不足补 0）：最多一个，只能在流水之前。
 *   它之前的组件为前缀层（prefix，防重只看它），它与流水之间的固定字符为 inc_tail；值由后台按客户编码下的 PI
 *   依次取（已用最大值 + 1，只预显示，生成时才占用），前缀 + 自增值为本 PI 独占的号段，流水从 1 开始。
 *   不带识别码时请求体与原来相同（没有 inc_* 字段）。
 * - ATTACH 附件项次（前连接符 head、后连接符 tail，默认都是 -，都可以不填）：最多一个，只能在流水之前（前缀与流水之间；
 *   带识别码时在识别码之后）；生成时取物料行的附件项次原样写入（不补 0：1 就是 1，10 就是 10）。它之前的组件为前缀
 *   （带识别码时为识别码的固定字符），head 为 attach_head，tail + 它与流水之间的固定字符为 attach_tail；同一前缀下锁定。
 *   后连接符不填（或以数字、小数点开头）时项次与流水分不开，可能重号（attachWarn，页面提示，不拦）；前连接符不影响。
 *   不带时请求体与原来相同（没有 with_attach / attach_head / attach_tail 字段）。
 * - 上限自动突破开启、流水之后紧跟的字符可能出现在流水里（如米数前不填分隔符）时，加位前后可能重号（growWarn，页面提示，不拦）。
 *
 * 按位置换算（后台编码：前缀 + 流水 + 米数前分隔符 + 米数 + 米数后分隔符 + 单位 + 后缀）：
 * 流水之前 → prefix；流水与米数之间 → sep_before；米数与单位之间 → sep_after；最后一个米数 / 单位 / 流水之后 → suffix。
 * 所以米数、单位须在流水之后、单位在米数之后；不带米数时流水与单位之间不能有组件。
 *
 * @typedef {{ id: number, kind: string, text?: string, cut?: "ALL"|"LAST"|"FIRST", n?: number, fmt?: string,
 *   date?: string, base?: number, len?: number, charset?: string, start?: number|null, grow?: boolean, pad?: number,
 *   end?: number, sep?: string }} Part
 * @typedef {{ pi?: string, billNo?: string, incText?: string }} PartCtx
 * @typedef {{ prefix: string, base: number, seq_len: number, with_length: boolean, length_pad: number,
 *   sep_before: string, sep_after: string, with_unit: boolean, suffix: string, seq_start: number|null,
 *   seq_grow: boolean, inc_start?: number, inc_end?: number, inc_tail?: string, with_attach?: boolean,
 *   attach_head?: string, attach_tail?: string, charset?: string }} CustomSpec
 */

/** 规则进制 → 系统默认字符表（与后台 encoding.DEFAULT_CHARSETS 一致；32 进制为标准写法 0–9、A–V，2026-12-01 起） */
export const DEFAULT_CHARSETS = {
  10: "0123456789",
  16: "0123456789ABCDEF",
  32: "0123456789ABCDEFGHIJKLMNOPQRSTUV",
  36: "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
};
/** 字符表只能是数字和大写字母（后台 encoding._CHARSET_RE） */
const CHARSET_RE = /^[0-9A-Z]+$/;

/** 实际用的字符表：空串（或没有）为该进制默认字符表。 */
export function charsetOf(base, charset) {
  return (charset ?? "").trim() || DEFAULT_CHARSETS[Number(base)] || DEFAULT_CHARSETS[10];
}

/** 保存用的字符表：与该进制默认字符表相同（或为空）时为空串，否则原样（去首尾空格）。 */
export function normCharset(base, charset) {
  const cs = (charset ?? "").trim();
  return !cs || cs === DEFAULT_CHARSETS[Number(base)] ? "" : cs;
}

/**
 * 字符表的问题（与后台 encoding.validate 同序）：LENGTH 字符数不等于进制 / INVALID 含数字、大写字母以外的字符 /
 * DUPLICATE 有重复字符；空串（= 默认字符表）或合法时为空串。
 */
export function charsetError(base, charset) {
  const cs = (charset ?? "").trim();
  if (!cs) return "";
  if (cs.length !== Number(base)) return "LENGTH";
  if (!CHARSET_RE.test(cs)) return "INVALID";
  if (new Set(cs).size !== cs.length) return "DUPLICATE";
  return "";
}

export const KINDS = ["TEXT", "SEP", "PI", "BILL", "DATE", "INC", "ATTACH", "SEQ", "LEN", "UNIT"];
/** 只能有一个的组件 */
export const SINGLE = ["SEQ", "LEN", "UNIT", "INC", "ATTACH"];
/** 附件项次前、后连接符的默认值；后连接符第一个字符是这些字符（或不填）时可能重号（项次只有数字和小数点，后台
 *  encoding._ATTACH_CHARS） */
export const ATTACH_SEP_DEFAULT = "-";
const ATTACH_CHARS = "0123456789.";
/** 识别码的结束值上限（最多 3 位，后台 rules.INC_MAX） */
export const INC_MAX = 999;
/** 分隔符选项（不含空格：前缀、后缀首尾的空格后台会去掉） */
export const SEPS = ["-", "_", ".", "/"];
export const DATE_FMTS = ["YY", "YYMM", "YYMMDD", "YYYYMMDD", "YYWW", "YYYYWW"];
export const CUTS = ["ALL", "LAST", "FIRST"];
/** 与原页面一致：前缀最多 32 位（输入框 maxlength）；米数前后分隔符最多 16 位（后台 encoding.MAX_SEP） */
export const PREFIX_MAX = 32;
export const SEP_MAX = 16;
export const TEXT_MAX = 32;
export const SEQ_LEN_MAX = 12;
export const PAD_MAX = 32;

let uid = 0;
const withId = (p) => ({ ...p, id: ++uid });

const pad2 = (n) => String(n).padStart(2, "0");

/** 按时区偏移（分钟）取当天日期 YYYY-MM-DD。 */
export function todayIn(offsetMin, now = Date.now()) {
  const d = new Date(now + (Number(offsetMin) || 0) * 60_000);
  return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
}

/** ISO 周（周一为一周第一天，含 1 月 4 日的周为第 1 周）：{ year, week }，year 为该周所属的周年。 */
export function isoWeek(y, m, d) {
  const t = new Date(Date.UTC(y, m - 1, d));
  const day = t.getUTCDay() || 7;
  t.setUTCDate(t.getUTCDate() + 4 - day);
  const y0 = Date.UTC(t.getUTCFullYear(), 0, 1);
  return { year: t.getUTCFullYear(), week: Math.ceil(((t.getTime() - y0) / 86_400_000 + 1) / 7) };
}

/** 日期 YYYY-MM-DD 按格式取值；日期不合法返回 ""。 */
export function formatDate(fmt, date) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || "");
  if (!m) return "";
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const t = new Date(Date.UTC(y, mo - 1, d));
  if (t.getUTCFullYear() !== y || t.getUTCMonth() !== mo - 1 || t.getUTCDate() !== d) return "";
  const Y = m[1];
  const w = isoWeek(y, mo, d);
  const WY = String(w.year);
  switch (fmt) {
    case "YY": return Y.slice(2);
    case "YYMM": return Y.slice(2) + m[2];
    case "YYMMDD": return Y.slice(2) + m[2] + m[3];
    case "YYYYMMDD": return Y + m[2] + m[3];
    case "YYWW": return WY.slice(2) + pad2(w.week);
    case "YYYYWW": return WY + pad2(w.week);
    default: return "";
  }
}

function cutText(v, cut, n) {
  const s = v || "";
  const k = Math.max(1, Number(n) || 1);
  if (cut === "LAST") return s.slice(-k);
  if (cut === "FIRST") return s.slice(0, k);
  return s;
}

/** 新组件（默认值）；today 为日期组件的默认日期。 */
export function newPart(kind, today = "") {
  switch (kind) {
    case "TEXT": return withId({ kind, text: "" });
    case "SEP": return withId({ kind, text: "-" });
    case "PI": return withId({ kind, cut: "ALL", n: 7 });
    case "BILL": return withId({ kind, cut: "LAST", n: 7 });
    case "DATE": return withId({ kind, fmt: "YYMMDD", date: today });
    case "SEQ": return withId({ kind, base: 10, len: 4, charset: "", start: null, grow: true });
    case "LEN": return withId({ kind, pad: 0 });
    case "UNIT": return withId({ kind });
    case "INC": return withId({ kind, start: 0, end: 9 });
    case "ATTACH": return withId({ kind, head: ATTACH_SEP_DEFAULT, tail: ATTACH_SEP_DEFAULT });
    default: throw new Error(`unknown part ${kind}`);
  }
}

/** 流水位数默认值的下限（原来的固定默认值）：PI 订单数量小时仍是 4 位，SN 格式与原来相同 */
export const SEQ_LEN_DEFAULT = 4;
/** 按订单数量定位数时留的余量：订单加量、补号不至于马上用完 */
export const SEQ_HEADROOM = 1.2;

/**
 * 本 PI 还要用到的最大十进制流水：一张 PI 下所有物料行、所有规则共用一套流水，
 * 所以 = 已用到的（下一个号 − 1）+ 全部物料行还可生成的数量（订单数量 − 本单已生成）× 余量。
 * @param {number | null | undefined} nextSeq 本 PI 接续的下一个号（ctx.counter.next_seq）
 * @param {number | null | undefined} quota 本 PI 全部物料行的 quota 之和
 * @param {number} headroom 余量倍数（定默认位数用 SEQ_HEADROOM；判断够不够用 1）
 */
export function seqNeed(nextSeq, quota, headroom = SEQ_HEADROOM) {
  const used = Math.max((Number(nextSeq) || 1) - 1, 0);
  const rest = Math.max(Number(quota) || 0, 0);
  return used + Math.ceil(rest * headroom);
}

/**
 * 流水文本（与后台 encoding.encode_seq 相同）：左侧用字符表首字符补到 len 位；grow（上限自动突破）时装不下就按实际位数
 * （4 位 9999 之后 10000），不开启时只取低 len 位（与原来相同，调用方保证不超出）。
 */
export function seqText(n, base, len, charset, grow = false) {
  const b = Number(base) || 10;
  let s = "";
  for (let i = 0, x = Math.max(Number(n) || 0, 0); i < len || (grow && x > 0); i++, x = Math.floor(x / b)) s = charset[x % b] + s;
  return s;
}

/** 当前进制、位数下的最大流水；grow（上限自动突破）时为加到 SEQ_LEN_MAX 位的最大流水。不超过 Number.MAX_SAFE_INTEGER。 */
export function maxSeqOf(base, len, grow = false) {
  return Math.min((Number(base) || 10) ** (grow ? SEQ_LEN_MAX : Number(len) || 4) - 1, Number.MAX_SAFE_INTEGER);
}

/** 装得下 need 的最少流水位数（进制^位数 − 1 ≥ need），不少于 SEQ_LEN_DEFAULT、不超过 SEQ_LEN_MAX。 */
export function seqLenFor(base, need) {
  const b = Number(base) || 10;
  const n = Math.max(Number(need) || 0, 0);
  let len = SEQ_LEN_DEFAULT;
  while (len < SEQ_LEN_MAX && b ** len - 1 < n) len++;
  return len;
}

/** 默认配置：单据编号后 7 位 + 4 位 10 进制流水。 */
export function defaultParts() {
  return [newPart("BILL"), newPart("SEQ")];
}

/** 附件项次组件的文本：前连接符 + 附件项次原样（不补 0）+ 后连接符。 */
export function attachText(p, attach) {
  return (p?.head ?? "").trim() + String(attach ?? "").trim() + (p?.tail ?? "").trim();
}

/** 后连接符不填（或以数字、小数点开头）：项次长短不同时与流水分不开，可能重号（只提示，不拦）。spec 为 toSpec 的结果。 */
export function attachWarn(spec) {
  const t = spec?.attach_tail ?? "";
  return !!spec?.with_attach && (!t || ATTACH_CHARS.includes(t[0]));
}

/**
 * 上限自动突破时流水位数会变（4 位用完接 5 位）：流水之后紧跟的第一个字符可能出现在流水里时，加位前后的号可能拼出相同的
 * （如 4 位 1000 + 米数 15 与 5 位 10001 + 米数 5 都是 …100015；撞号时号池唯一键拦下、整次生成回滚）。只提示，不拦。
 * 紧跟流水的：带米数时为米数前分隔符（不填时为米数本身，米数以数字开头居多）；不带米数、带单位时为单位（字符表带字母时
 * 可能以字母开头）；都不带时为后缀（不填时流水在最后，不会撞）。spec 为 toSpec 的结果或规则版本（sep_before /
 * length_sep_before 都认）；charset 为流水字符表。
 */
export function growWarn(spec, charset) {
  if (!spec || spec.seq_grow === false || !charset) return false;
  if (spec.with_length) {
    const sep = (spec.sep_before ?? spec.length_sep_before ?? "").trim();
    return !sep || charset.includes(sep[0]);
  }
  if (spec.with_unit) return /[^0-9]/.test(charset);
  const suf = (spec.suffix ?? "").trim();
  return !!suf && charset.includes(suf[0]);
}

/** 识别码的位数（结束值的位数）。 */
export const incWidth = (p) => String(Math.max(Number(p?.end) || 0, 0)).length;
/** 自增值文本：左侧补 0 到结束值的位数。 */
export const incText = (p, v) => String(Math.max(Number(v) || 0, 0)).padStart(incWidth(p), "0");

/** 保存时就定值的组件取值（SEQ / LEN / UNIT 返回 null）；INC 为后台预显示的值（ctx.incText），没有时为起始值。 */
export function partValue(p, ctx = {}) {
  switch (p.kind) {
    case "TEXT": case "SEP": return p.text || "";
    case "PI": return cutText(ctx.pi, p.cut, p.n);
    case "BILL": return cutText(ctx.billNo, p.cut, p.n);
    case "DATE": return formatDate(p.fmt, p.date);
    case "INC": return ctx.incText ?? incText(p, p.start);
    default: return null;
  }
}

/** 固定文本组件（如本 PI 已用的前缀）。 */
export function textPart(text) {
  return withId({ kind: "TEXT", text: text || "" });
}

/** 一段固定文本 → 组件（单个分隔符为 SEP，其余为 TEXT，空为无）。 */
function textParts(s) {
  const v = s || "";
  if (!v) return [];
  return [withId(SEPS.includes(v) ? { kind: "SEP", text: v } : { kind: "TEXT", text: v })];
}

/**
 * 现有自定义规则字段 → 组件（反向拆回）：head 为流水之前的组件（前缀），之后按流水、米数前分隔符、米数、
 * 米数后分隔符、单位、后缀排列。
 */
export function fromSpec(spec, head) {
  const s = spec || {};
  const seq = withId({
    kind: "SEQ", base: Number(s.base) || 10, len: Number(s.seq_len) || 4, charset: normCharset(Number(s.base) || 10, s.charset),
    start: s.seq_start ?? null, grow: s.seq_grow ?? true,
  });
  // 识别码：前缀层（head）之后、流水之前，后面接它与流水之间的固定字符
  const inc = s.inc_end != null ? [withId({ kind: "INC", start: Number(s.inc_start) || 0, end: Number(s.inc_end) }), ...textParts(s.inc_tail)] : [];
  // 附件项次：前缀（及识别码）之后、流水之前，后面接它与流水之间的固定字符
  const att = s.with_attach ? [withId({ kind: "ATTACH", head: s.attach_head ?? "", tail: s.attach_tail ?? "" })] : [];
  const out = [...head, ...inc, ...att, seq];
  if (s.with_length) {
    out.push(...textParts(s.sep_before), withId({ kind: "LEN", pad: Number(s.length_pad) || 0 }), ...textParts(s.sep_after));
  }
  if (s.with_unit) out.push(withId({ kind: "UNIT" }));
  out.push(...textParts(s.suffix));
  return out;
}

/**
 * 组件 → 现有自定义规则字段与校验错误。errors 为 [{ code, ...params }]（code 对应词条 generate.rule.err.*），
 * 有错误时 spec 仍尽量给出，但不能保存。
 * @returns {{ spec: CustomSpec, errors: { code: string, [k: string]: unknown }[] }}
 */
export function toSpec(parts, ctx = {}) {
  const errors = [];
  const join = (a) => a.map((p) => partValue(p, ctx) ?? "").join("");
  for (const k of SINGLE) {
    if (parts.filter((p) => p.kind === k).length > 1) errors.push({ code: "DUPLICATE", kind: k });
  }
  const iSeq = parts.findIndex((p) => p.kind === "SEQ");
  const seq = iSeq >= 0 ? parts[iSeq] : newPart("SEQ");
  if (iSeq < 0) errors.push({ code: "NO_SEQ" });
  const before = iSeq >= 0 ? parts.slice(0, iSeq) : parts;
  const after = iSeq >= 0 ? parts.slice(iSeq + 1) : [];
  if (iSeq >= 0 && before.some((p) => p.kind === "LEN" || p.kind === "UNIT")) errors.push({ code: "AFTER_SEQ" });
  // 识别码：只能在流水之前；之前的为前缀层（防重），之后到流水（或附件项次）为 inc_tail
  const iInc = before.findIndex((p) => p.kind === "INC");
  const incPart = iInc >= 0 ? before[iInc] : null;
  if (after.some((p) => p.kind === "INC")) errors.push({ code: "INC_AFTER_SEQ" });
  if (incPart) {
    const st = Number(incPart.start), en = Number(incPart.end);
    if (!Number.isInteger(st) || !Number.isInteger(en) || st < 0 || en > INC_MAX || st > en) errors.push({ code: "INC_RANGE", max: INC_MAX });
  }
  // 附件项次：只能在流水之前（前缀与流水之间），带识别码时在识别码之后；之后到流水为 attach_tail
  const iAtt = before.findIndex((p) => p.kind === "ATTACH");
  const attPart = iAtt >= 0 ? before[iAtt] : null;
  if (after.some((p) => p.kind === "ATTACH")) errors.push({ code: "ATTACH_AFTER_SEQ" });
  if (attPart && incPart && iAtt < iInc) errors.push({ code: "ATTACH_BEFORE_INC" });

  const attOk = attPart && !(incPart && iAtt < iInc);
  const headEnd = incPart ? iInc : attOk ? iAtt : before.length;
  const head = before.slice(0, headEnd);
  const incTail = incPart ? join(before.slice(iInc + 1, attOk ? iAtt : before.length)).trim() : "";
  // 连接符 + 它与流水之间的固定字符：必填，第一个字符不能是数字或小数点，不超过 SEP_MAX 位
  // 前连接符；后连接符 + 它与流水之间的固定字符（都可为空，后连接符为空时可能重号，见 attachWarn）
  const attachHead = attOk ? (attPart.head ?? "").trim() : "";
  const attachTail = attOk ? ((attPart.tail ?? "") + join(before.slice(iAtt + 1))).trim() : "";
  if (attachHead.length > SEP_MAX || attachTail.length > SEP_MAX) errors.push({ code: "SEP_TOO_LONG", max: SEP_MAX });
  const iLen = after.findIndex((p) => p.kind === "LEN");
  const iUnit = after.findIndex((p) => p.kind === "UNIT");
  let sepBefore = "";
  let sepAfter = "";
  let suffix = "";
  if (iLen >= 0 && iUnit >= 0 && iUnit < iLen) errors.push({ code: "UNIT_AFTER_LEN" });
  if (iLen >= 0) {
    sepBefore = join(after.slice(0, iLen));
    if (iUnit > iLen) {
      sepAfter = join(after.slice(iLen + 1, iUnit));
      suffix = join(after.slice(iUnit + 1));
    } else {
      suffix = join(after.slice(iLen + 1).filter((p) => p.kind !== "UNIT"));
    }
  } else if (iUnit >= 0) {
    if (join(after.slice(0, iUnit))) errors.push({ code: "UNIT_GAP" });
    suffix = join(after.slice(iUnit + 1));
  } else {
    suffix = join(after);
  }
  const prefix = join(head).trim();
  if (iSeq >= 0 && !prefix) errors.push({ code: "PREFIX_EMPTY" });
  // 前缀总长：带识别码时为「前缀 + 自增值 + 固定字符」（本 PI 号段的完整前缀）
  const fullLen = prefix.length + (incPart ? incWidth(incPart) + incTail.length : 0);
  if (fullLen > PREFIX_MAX) errors.push({ code: "PREFIX_TOO_LONG", max: PREFIX_MAX });
  if (sepBefore.trim().length > SEP_MAX || sepAfter.trim().length > SEP_MAX) errors.push({ code: "SEP_TOO_LONG", max: SEP_MAX });
  // 字符表（流水组件，空串 = 默认）：浮窗里有错不能确定，切换进制时清空，这里兜底
  const csErr = charsetError(Number(seq.base) || 10, seq.charset);
  if (csErr) errors.push({ code: `CHARSET_${csErr}`, base: Number(seq.base) || 10 });
  const charset = normCharset(Number(seq.base) || 10, seq.charset);
  const lenPart = parts.find((p) => p.kind === "LEN");
  const start = Number(seq.start);
  const spec = {
    prefix,
    base: Number(seq.base) || 10,
    seq_len: Number(seq.len) || 4,
    with_length: !!lenPart,
    length_pad: lenPart ? Number(lenPart.pad) || 0 : 0,
    sep_before: lenPart ? sepBefore.trim() : "",
    sep_after: lenPart ? sepAfter.trim() : "",
    with_unit: parts.some((p) => p.kind === "UNIT"),
    suffix: suffix.trim(),
    seq_start: Number.isSafeInteger(start) && start > 0 ? start : null,
    seq_grow: seq.grow !== false,
  };
  if (incPart) Object.assign(spec, { inc_start: Number(incPart.start) || 0, inc_end: Number(incPart.end), inc_tail: incTail });
  if (attPart) Object.assign(spec, { with_attach: true, attach_head: attachHead, attach_tail: attachTail });
  // 自定义字符表：默认字符表时不带（请求体与原来相同）
  if (charset) spec.charset = charset;
  return { spec, errors };
}

/** 上移 / 下移（d = -1 / 1）一个组件，返回新数组；越界时原样返回。 */
export function movePart(parts, i, d) {
  const j = i + d;
  if (i < 0 || j < 0 || i >= parts.length || j >= parts.length) return parts;
  const out = parts.slice();
  [out[i], out[j]] = [out[j], out[i]];
  return out;
}

/** 把 parts[from] 移到 parts[to] 之前（to 按原数组下标，to = length 为最后），返回新数组。 */
export function moveTo(parts, from, to) {
  const out = parts.slice();
  const [p] = out.splice(from, 1);
  out.splice(to > from ? to - 1 : to, 0, p);
  return out;
}

/** 在 at 处插入组件，返回新数组。 */
export function insertAt(parts, at, part) {
  const out = parts.slice();
  out.splice(at, 0, part);
  return out;
}

/** cand 相比 parts 多出的校验错误码（插入、移动、拖动前判断能否放下：已有的错误不算）。 */
export function newErrors(parts, cand, ctx = {}) {
  const cur = new Set(toSpec(parts, ctx).errors.map((e) => e.code));
  return [...new Set(toSpec(cand, ctx).errors.map((e) => e.code).filter((c) => !cur.has(c)))];
}

/** 「+ 组件」（不指定位置）时的位置：流水放在米数 / 单位之前，米数放在单位之前，单位不带米数时放最后、放不下则紧跟流水，
 *  附件项次紧挨流水之前，识别码紧挨流水之前（已有附件项次时在它之前），其余放最后。 */
export function autoIndex(parts, kind, ctx = {}) {
  const end = parts.length;
  if (kind === "INC" || kind === "ATTACH") {
    const a = kind === "INC" ? parts.findIndex((p) => p.kind === "ATTACH") : -1;
    if (a >= 0) return a;
    const s = parts.findIndex((p) => p.kind === "SEQ");
    return s >= 0 ? s : end;
  }
  if (kind === "SEQ" || kind === "LEN") {
    const i = parts.findIndex((p) => (kind === "SEQ" ? p.kind === "LEN" || p.kind === "UNIT" : p.kind === "UNIT"));
    if (i >= 0) return i;
  }
  if (kind === "UNIT" && !parts.some((p) => p.kind === "LEN") && newErrors(parts, insertAt(parts, end, newPart("UNIT")), ctx).length) {
    const s = parts.findIndex((p) => p.kind === "SEQ");
    if (s >= 0) return s + 1;
  }
  return end;
}

/**
 * 组件库「添加到 前缀 / 后缀」时的位置（target = "PRE" | "SUF"；流水之前为前缀，流水之后为后缀）：
 * 流水、米数、单位按 autoIndex 放（米数、单位只能在后缀）；其余加到前缀时放在流水前，加到后缀时放最后。
 */
export function addIndex(parts, kind, target, ctx = {}) {
  if (SINGLE.includes(kind)) return autoIndex(parts, kind, ctx);
  const s = parts.findIndex((p) => p.kind === "SEQ");
  return target === "PRE" && s >= 0 ? s : parts.length;
}

/** 在 at 处放不下 kind 的原因：TAKEN（流水 / 米数 / 单位已有）或校验错误码；放得下返回 ""。 */
export function blockReason(parts, kind, at, ctx = {}) {
  if (SINGLE.includes(kind) && parts.some((p) => p.kind === kind)) return "TAKEN";
  return newErrors(parts, insertAt(parts, at, newPart(kind)), ctx)[0] ?? "";
}

/** 常用格式（按已收集的格式）：key 对应词条 generate.rule.tpl.*；today 为日期组件的日期。 */
export const TEMPLATES = {
  BILL_SEQ: () => [newPart("BILL"), newPart("SEQ")],
  CS_WEEK: (today) => [
    { ...newPart("TEXT"), text: "CS" }, newPart("SEP"), { ...newPart("DATE", today), fmt: "YYWW" }, newPart("SEP"),
    newPart("SEQ"), newPart("SEP"), { ...newPart("LEN"), pad: 3 }, newPart("UNIT"),
  ],
  BILL_SX: () => [
    { ...newPart("BILL"), cut: "ALL" }, newPart("SEP"), { ...newPart("TEXT"), text: "SX" }, newPart("SEP"),
    { ...newPart("SEQ"), len: 3 }, newPart("SEP"), { ...newPart("LEN"), pad: 3 }, newPart("SEP"), newPart("UNIT"),
  ],
  DATE_SEQ: (today) => [newPart("DATE", today), { ...newPart("SEQ"), len: 5 }],
  WEEK_B32: (today) => [{ ...newPart("TEXT"), text: "81" }, { ...newPart("DATE", today), fmt: "YYWW" }, { ...newPart("SEQ"), base: 32 }],
};

/** 组成的特征（不含 id），用来标出当前与哪个常用格式相同。 */
export function partsSig(parts) {
  return JSON.stringify(parts.map(({ id, ...rest }) => rest));
}

/**
 * 示例号分段（按组件着色）：seqText 为流水文本，length / unit 为示例米数（已补 0）/ 单位，attach 为示例附件项次（原样，
 * 附件项次组件的文本另带它的连接符）。
 * cls：SEQ 为流水，LINE 为附件项次 / 米数 / 单位，INC 为识别码，其余为空。拼起来与 sn 不一致时返回 null（调用方原样显示 sn）。
 */
export function sampleSegments(parts, ctx, sn, seqText, length, unit, attach = "") {
  const segs = parts.map((p) => {
    if (p.kind === "SEQ") return { text: seqText, cls: "SEQ" };
    if (p.kind === "ATTACH") return { text: attachText(p, attach), cls: "LINE" };
    if (p.kind === "LEN") return { text: length, cls: "LINE" };
    if (p.kind === "UNIT") return { text: unit, cls: "LINE" };
    if (p.kind === "INC") return { text: partValue(p, ctx) ?? "", cls: "INC" };
    return { text: partValue(p, ctx) ?? "", cls: "" };
  });
  return segs.map((s) => s.text).join("") === sn ? segs.filter((s) => s.text) : null;
}
