/**
 * 0832箱号登记的箱号显示（与后端 app/modules/report/services/box_rule.py 的 label_of / range_label 同一算法）：
 * - plain：只显示数字，号段写作 1-30；
 * - pi：「PI 末四位 + 序号」，序号补足 width 位，如 2534-0030；号段写作 2534-0001~2534-0030（PI 前缀本身带「-」）。
 * 页面只用它显示预览、表尾号段；起止箱号由后端按编号规则计算。
 */

/**
 * @param {{ label: string, width: number }} rule
 * @param {string} pi
 * @param {number} n
 * @returns {string}
 */
export function boxLabel(rule, pi, n) {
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
export function boxRange(rule, pi, start, end) {
  if (rule.label !== "pi") return `${start}-${end}`;
  return `${boxLabel(rule, pi, start)}~${boxLabel(rule, pi, end)}`;
}
