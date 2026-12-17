/**
 * 0832托号登记的托号显示（2026-12-17 复制 boxLabel.js；与后端 app/modules/report/services/pallet_rule.py 的 label_of / range_label 同一算法）：
 * - plain：只显示数字，号段写作 1-30；
 * - pi：「PI 末四位 + 序号」，序号补足 width 位，如 2534-0030；号段写作 2534-0001~2534-0030（PI 前缀本身带「-」）。
 * 页面只用它显示预览、表尾号段；起止托号由后端按编号规则（SN_PLT0832_*，与箱号的各自独立）计算。
 */

/**
 * @param {{ label: string, width: number }} rule
 * @param {string} pi
 * @param {number} n
 * @returns {string}
 */
export function palletLabel(rule, pi, n) {
  if (rule.label !== "pi") return String(n);
  const suffix = pi.slice(pi.lastIndexOf("-") + 1);
  return `${suffix}-${String(n).padStart(rule.width, "0")}`;
}

/**
 * @param {{ label: string, width: number }} rule
 * @param {string} pi
 * @param {number} start
 * @param {number} end
 * @returns {string}
 */
export function palletRange(rule, pi, start, end) {
  if (rule.label !== "pi") return `${start}-${end}`;
  return `${palletLabel(rule, pi, start)}~${palletLabel(rule, pi, end)}`;
}
