/**
 * 托号登记 · 从 Excel 粘贴（2026-12-17）：把《生产线装箱资料汇总》样式的行整理成「托 + 箱号段」。
 * - 按表头认列（托盘号 / 托号、生产单号、生产PI、箱号、项数、箱数、数量、毛重、托盘尺寸、托盘材质、托盘自重、托盘总重、
 *   包装线别、记录日期、备注…）；第一行认不出表头时按默认列序 DEFAULT_COLS；
 * - 托号：托号格有值时开始新的一托（与上一行的托号相同时仍是同一托）；托号格为空的行并入上一托
 *   （Excel 合并单元格复制出来就是这样）；整列都没有托号时每行一托；
 * - 生产单号、PI 为空时沿用上一行（同样是合并单元格），可关掉；
 * - 托号只用来分组和预览，保存时由系统接着本装托单编号（可插在中间）；托盘信息取该托第一行有值的格。
 * 只整理，不计算：箱数、重量由后端按同一套规则计算（dry_run 预览）。
 */

/** 列 → 认得的表头（去空白、小写后比对） */
export const HEADERS = {
  pallet: ["托盘号", "托号", "托盘编号", "palletno", "pallet", "sốpallet", "托号显示"],
  order_no: ["生产单号", "生产单", "单号", "订单号", "orderno"],
  pi_no: ["生产pi", "pi", "订单pi", "pino"],
  box: ["箱号", "箱号段", "cartonno", "carton", "sốthùng"],
  item_text: ["项数", "项次", "项", "item"],
  box_count: ["箱数", "cartons"],
  qty: ["数量", "pcs", "qty", "quantity", "sốlượng"],
  box_kg: ["毛重", "重量", "单箱毛重", "箱重", "grossweight", "weight"],
  size_text: ["托盘尺寸", "托尺寸", "尺寸", "palletsize"],
  material: ["托盘材质", "材质", "material"],
  tare_kg: ["托盘自重", "自重", "tare"],
  gross_kg: ["托盘总重", "实称总重", "总重", "palletweight"],
  line_text: ["包装线别", "线别", "line"],
  fill_date: ["记录日期", "日期", "date"],
  remark: ["备注", "remark", "note"],
};

/** 没有表头时的列序（与装箱资料「托盘号」之后常用的顺序一致） */
export const DEFAULT_COLS = ["pallet", "order_no", "pi_no", "box", "item_text", "qty", "box_kg", "size_text", "material", "tare_kg", "gross_kg"];

const PALLET_KEYS = ["size_text", "material", "tare_kg", "gross_kg", "line_text", "fill_date", "remark"];
const LINE_KEYS = ["order_no", "pi_no", "box", "item_text", "box_count", "qty", "box_kg"];

/** 表头比对用：去空白、括号、冒号，小写，去掉结尾的单位（kg、cm、m³） */
const norm = (v) =>
  String(v ?? "")
    .replace(/[\s*＊()（）:：]/g, "")
    .toLowerCase()
    .replace(/(kg|cm|m3|m³)$/, "");

/** 一个表头认成哪一列（整列名相同才算，不认半截） */
export function headerKey(text) {
  const k = norm(text);
  if (!k) return undefined;
  for (const [key, names] of Object.entries(HEADERS)) {
    if (names.includes(k)) return key;
  }
  return undefined;
}

/** Excel 复制出来的文字：制表符分列、换行分行；含换行 / 引号的格用双引号包住（"" 为一个引号）。去掉全空的行。 */
export function parseTsv(text) {
  const out = [];
  let row = [];
  let cell = "";
  let quoted = false;
  const src = String(text ?? "").replace(/\r\n?/g, "\n");
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (quoted) {
      if (ch === '"' && src[i + 1] === '"') { cell += '"'; i++; continue; }
      if (ch === '"') { quoted = false; continue; }
      cell += ch;
      continue;
    }
    if (ch === '"' && cell === "") { quoted = true; continue; }
    if (ch === "\t") { row.push(cell); cell = ""; continue; }
    if (ch === "\n") { row.push(cell); out.push(row); row = []; cell = ""; continue; }
    cell += ch;
  }
  if (cell !== "" || row.length) { row.push(cell); out.push(row); }
  return out.filter((r) => r.some((c) => c.trim()));
}

/** 日期格：2026-11-02、2026/11/2、2026.11.13 → yyyy-MM-dd；认不出原样（后端报错） */
export function normDate(v) {
  const s = String(v ?? "").trim();
  const m = s.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/);
  if (!m) return s;
  return `${m[1]}-${m[2].padStart(2, "0")}-${m[3].padStart(2, "0")}`;
}

/**
 * @param {string} text 粘贴的文字
 * @param {{ inherit?: boolean }} [opt] inherit：生产单号 / PI 为空时沿用上一行（默认 true）
 * @returns {{ cols: string[], header: boolean, pallets: { src: string, rows: number[], body: any }[], ignored: string[] }}
 *   pallets[i].src 为粘贴里的托号（预览显示），rows 为它占的行号（从 1 起，含表头）
 */
export function parsePallets(text, opt = {}) {
  const inherit = opt.inherit !== false;
  const rows = parseTsv(text);
  if (!rows.length) return { cols: [], header: false, pallets: [], ignored: [] };
  const first = rows[0].map(headerKey);
  const known = first.filter(Boolean).length;
  const header = known >= 2;
  const cols = header ? first : DEFAULT_COLS;
  const ignored = header ? rows[0].filter((c, i) => c.trim() && !first[i]).map((c) => c.trim()) : [];
  const body = header ? rows.slice(1) : rows;
  const hasPallet = cols.includes("pallet") && body.some((r) => (r[cols.indexOf("pallet")] || "").trim());
  const pallets = [];
  let cur = null;
  let last = { order_no: "", pi_no: "" };
  body.forEach((r, i) => {
    const v = {};
    cols.forEach((k, j) => {
      if (k && v[k] === undefined) v[k] = (r[j] ?? "").trim();
    });
    if (inherit) {
      for (const k of ["order_no", "pi_no"]) {
        if (v[k]) last[k] = v[k];
        else if (cols.includes(k)) v[k] = last[k];
      }
    }
    const no = v.pallet || "";
    const fresh = !cur || !hasPallet || (no && no !== cur.src);
    if (fresh) {
      cur = { src: hasPallet ? no : "", rows: [], body: { lines: [] } };
      pallets.push(cur);
    }
    cur.rows.push(i + 1 + (header ? 1 : 0));
    for (const k of PALLET_KEYS) {
      if (v[k] && !cur.body[k]) cur.body[k] = k === "fill_date" ? normDate(v[k]) : v[k];
    }
    if (LINE_KEYS.some((k) => k !== "order_no" && k !== "pi_no" && v[k])) {
      cur.body.lines.push({
        order_no: v.order_no || "",
        pi_no: v.pi_no || "",
        box_from: v.box || "",
        box_count: v.box_count || "",
        item_text: v.item_text || "",
        qty: v.qty || "",
        box_kg: v.box_kg || "",
      });
    }
  });
  return { cols: cols.map((c) => c || ""), header, pallets, ignored };
}
