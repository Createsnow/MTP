/** 重号（2026-12-15）：规则层的重号风险提示文字（选规则、规则编辑示例、规则库保存）与生成确认框的重号号段文字。
 *  风险只提示不拦截；是否真的重号以生成时逐号查重为准。 */
type T = (key: string, params?: Record<string, unknown>) => string;

/** 后台 risks 的一条：prefix 本次前缀，other 与之互为开头的前缀，pis 用 other 的 PI（最多 5 个），pi_count 合计，
 *  generated other 上现在有号，range 可能重号的流水范围（短前缀的流水，给不出为 null）。 */
export interface DupRisk {
  prefix: string;
  other: string;
  pis: string[];
  pi_count: number;
  generated: boolean;
  range: { prefix: string; start: number; end: number } | null;
}

export function riskLines(risks: DupRisk[] | undefined | null, t: T): string[] {
  return (risks || []).map((r) => {
    const more = r.pi_count > r.pis.length ? t("dupSn.riskMore", { n: r.pi_count }) : "";
    return t("dupSn.riskLine", {
      prefix: r.prefix,
      other: r.other,
      range: r.range ? t("dupSn.riskRange", { short: r.range.prefix, start: r.range.start, end: r.range.end }) : "",
      state: r.generated ? t("dupSn.riskHas") : t("dupSn.riskNone"),
      pis: r.pis.length ? t("dupSn.riskPis", { pis: r.pis.join("、") + more }) : "",
    });
  });
}

/** 预演 dup.segments 的一段：本批第 slot 个 SN（1/2）的 start_sn～end_sn 与谁重号。 */
export function segText(g: any, t: T): string {
  const slot = (n: number) => t(n === 2 ? "dupSn.slot2" : "dupSn.slot1");
  const who =
    g.hit_origin === "BATCH"
      ? t("dupSn.whoBatch", { line: g.hit_line || "", slot: slot(g.hit_slot) })
      : t(g.hit_origin === "IMPORT" ? "dupSn.whoImport" : "dupSn.whoGen", { pi: g.hit_pi, slot: slot(g.hit_slot) });
  return t("dupSn.seg", {
    slot: slot(g.slot),
    range: g.start_sn === g.end_sn ? g.start_sn : `${g.start_sn} ~ ${g.end_sn}`,
    qty: g.qty,
    bill: g.bill_no,
    line: g.line_seq,
    who,
  });
}
