/** 重号（2026-12-15）：规则层的重号风险提示文字（选规则、规则编辑示例、规则库保存）与生成确认框的重号号段文字。
 *  风险只提示不拦截；是否真的重号以生成时逐号查重为准。 */
type T = (key: string, params?: Record<string, unknown>) => string;

/** 后台 risks 的一条：prefix 本次前缀，other 与之互为开头的前缀，pis 用 other 的 PI（最多 5 个），pi_count 合计，
 *  generated other 上现在有号，range 可能重号的流水范围（短前缀的流水，给不出为 null）。
 *  kind = FORMAT（2026-12-16）：同一前缀下别的流水格式（other 即本前缀，fmt 为那种格式，generated 为那种格式生成过号）；
 *  变更（六）起 fmt 另带附件项次段（attach_diff 为与本次的不同）与 tail（流水格式、附件项次段都相同，只是流水之后的
 *  米数 / 单位 / 后缀不同，开着上限自动突破时加位前后可能重号）。 */
export interface DupRisk {
  prefix: string;
  other: string;
  kind?: "PREFIX" | "FORMAT";
  fmt?: {
    base: number; seq_len: number; charset: string;
    with_attach?: boolean; attach_head?: string; attach_tail?: string; attach_diff?: boolean; tail?: boolean;
  } | null;
  pis: string[];
  pi_count: number;
  generated: boolean;
  range: { prefix: string; start: number; end: number } | null;
}

/** 默认字符表（同后台 DEFAULT_CHARSETS）：前 base 个 0-9A-Z */
const DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";

/** 流水格式文字：10进制4位，自定义字符表时带上字符表 */
export function fmtText(f: { base: number; seq_len: number; charset?: string | null }, t: T): string {
  const own = f.charset && f.charset !== DIGITS.slice(0, f.base) ? t("dupSn.fmtCharset", { charset: f.charset }) : "";
  return t("dupSn.fmt", { base: f.base, len: f.seq_len }) + own;
}

/** 后台 capacity（rules.capacity，2026-12-16）：前缀最大号已到本格式的上限；grow 开着时 width 为下一个号的位数 */
export interface Capacity {
  prefix: string;
  seq_len: number;
  max_seq: number;
  last: number;
  grow: boolean;
  width: number | null;
  base: number;
  charset: string;
}

export function capacityLine(c: Capacity | null | undefined, t: T): string {
  if (!c) return "";
  const format = fmtText({ base: c.base ?? 10, seq_len: c.seq_len, charset: c.charset }, t);
  const p = { prefix: c.prefix, last: c.last, format, width: c.width ?? "" };
  return c.grow && c.width ? t("dupSn.capGrow", p) : t("dupSn.capFull", p);
}

/** 风险里那种格式的文字：流水格式；附件项次段与本次不同时带上它；只是流水之后的部分不同时说明 */
function riskFmtText(f: NonNullable<DupRisk["fmt"]>, t: T): string {
  let out = fmtText(f, t);
  if (f.attach_diff)
    out += f.with_attach ? t("dupSn.fmtAttach", { head: f.attach_head ?? "", tail: f.attach_tail ?? "" }) : t("dupSn.fmtNoAttach");
  if (f.tail) out += t("dupSn.fmtTail");
  return out;
}

export function riskLines(risks: DupRisk[] | undefined | null, t: T): string[] {
  return (risks || []).map((r) => {
    const more = r.pi_count > r.pis.length ? t("dupSn.riskMore", { n: r.pi_count }) : "";
    if (r.kind === "FORMAT")
      return t("dupSn.riskFormat", {
        prefix: r.prefix,
        format: r.fmt ? riskFmtText(r.fmt, t) : "",
        state: r.generated ? t("dupSn.riskFormatHas") : t("dupSn.riskFormatNone"),
        pis: r.pis.length ? t("dupSn.riskPis", { pis: r.pis.join("、") + more }) : "",
      });
    return t("dupSn.riskLine", {
      prefix: r.prefix,
      other: r.other,
      range: r.range ? t("dupSn.riskRange", { short: r.range.prefix, start: r.range.start, end: r.range.end }) : "",
      state: r.generated ? t("dupSn.riskHas") : t("dupSn.riskNone"),
      pis: r.pis.length ? t("dupSn.riskPis", { pis: r.pis.join("、") + more }) : "",
    });
  });
}

/** 预演 dup.segments 的一段：本批第 slot 个 SN（1/2）的 start_sn～end_sn 与谁重号。
 *  hit_origin = TAKEN2（2026-12-28）：第二 SN 跟随第一 SN 时第二前缀下这些流水已有号（hit_pi 的），第一、第二 SN 一起跳过。 */
export function segText(g: any, t: T): string {
  const slot = (n: number) => t(n === 2 ? "dupSn.slot2" : "dupSn.slot1");
  const range = g.start_sn === g.end_sn ? g.start_sn : `${g.start_sn} ~ ${g.end_sn}`;
  if (g.hit_origin === "TAKEN2")
    return t("dupSn.segTaken2", { slot: slot(g.slot), range, qty: g.qty, bill: g.bill_no, line: g.line_seq, pi: g.hit_pi });
  const who =
    g.hit_origin === "BATCH"
      ? t("dupSn.whoBatch", { line: g.hit_line || "", slot: slot(g.hit_slot) })
      : t(g.hit_origin === "IMPORT" ? "dupSn.whoImport" : "dupSn.whoGen", { pi: g.hit_pi, slot: slot(g.hit_slot) });
  return t("dupSn.seg", {
    slot: slot(g.slot),
    range,
    qty: g.qty,
    bill: g.bill_no,
    line: g.line_seq,
    who,
  });
}
