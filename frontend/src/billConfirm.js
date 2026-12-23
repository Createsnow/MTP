/**
 * 交付批次「按单据人工确认」的纯逻辑（不依赖 Vue，便于测试）；页面在 components/batch/BatchBillConfirmDialog.vue。
 */

/** 列表里一行的唯一键：同一单据可能分在几个生产组织。 */
export const billKey = (r) => JSON.stringify([r.factory_code, r.pi_no, r.bill_no]);

const total = (rows) => rows.reduce((n, r) => n + r.left, 0);

/**
 * 逐张 PI 确认所选单据（后端一次一个组织的一张 PI）。后端一次只处理十几秒，应答的 bills 是没处理完的，照它接着调。
 * 处理中写回每行的 left（还没确认的枚数）、state 与 error（原因）；state：doing；ok 已确认；error 没成功，可再试；
 * part 有号没处理（其间已在推送或由他人处理，枚数在 missed），要刷新列表再看。
 * 一张 PI 不成功不影响后面的；断网、登录失效时停下，后面的保持未处理。
 * @param {any[]} rows
 * @param {(org: string, pi: string, bills: { bill_no: string, qty: number }[]) => Promise<{ qty: number, bills: { bill_no: string, qty: number }[] }>} confirmPi
 * @returns {Promise<number>} 确认的枚数
 */
export async function confirmBills(rows, confirmPi) {
  const groups = new Map();
  for (const r of rows) {
    const key = JSON.stringify([r.factory_code, r.pi_no]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  let qty = 0;
  for (const group of groups.values()) {
    const { factory_code, pi_no } = group[0];
    let missed = total(group);
    for (const r of group) Object.assign(r, { state: "doing", error: "" });
    try {
      for (let todo = group; todo.length; todo = todo.filter((r) => r.left)) {
        const out = await confirmPi(factory_code, pi_no, todo.map((r) => ({ bill_no: r.bill_no, qty: r.left })));
        const left = new Map(out.bills.map((b) => [b.bill_no, b.qty]));
        for (const r of todo) r.left = left.get(r.bill_no) || 0;
        qty += out.qty;
        missed -= out.qty;
      }
      for (const r of group) Object.assign(r, missed ? { state: "part", missed } : { state: "ok" });
    } catch (e) {
      for (const r of group) Object.assign(r, r.left ? { state: "error", error: e.message } : { state: "ok" });
      if (!e.status || e.status === 401) break;
    }
  }
  return qty;
}
