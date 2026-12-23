/**
 * 交付批次「批量人工确认」的纯逻辑（不依赖 Vue，便于测试）；页面在 components/batch/BatchBulkConfirmDialog.vue。
 */

/** MES 可能没收到的失败：误确认后号记为已推送、不再推，MES 就收不到了，所以批量时不能勾选；核实已入库的可单批确认。 */
const MAYBE_LOST = new Set(["ADDRESS", "AUTH", "TOO_LARGE", "NETWORK", "TIMEOUT"]);

/**
 * 能否批量确认：已停下的批次（失败，或自动重试用尽仍未确认）；正在推送、等回执、等重试的不能。
 * @param {{ result: string, push_state: string, fail_code?: string | null }} b
 */
export const canBulkConfirm = (b) =>
  (b.result === "FAILED" || (b.result === "UNCONFIRMED" && b.push_state === "EXHAUSTED")) && !MAYBE_LOST.has(b.fail_code || "");

/**
 * 同一推送任务的两批之间隔这么久（毫秒）：前一批确认后推送马上接着跑，紧跟着确认下一批时，
 * 推送可能刚读到下一批还是失败而停下，停下后不会自己恢复。
 */
export const SAME_TASK_GAP = 1000;

/** 推送任务：同组织同 PI 一个，转出批次同组织一个（与后端 sn_push_task 一致）。 */
const taskOf = (b) => `${b.factory_code} ${b.batch_type === "TRANSFER_OUT" ? "" : b.pi_no}`;

/**
 * 逐批调用单批的人工确认，处理中写回每行的 state（doing / ok / error）与 error（原因）。
 * 各批各自提交，一批不成功不影响后面的；断网、登录失效时停下，后面的保持未处理。
 * @param {any[]} rows
 * @param {(b: any) => Promise<unknown>} confirmOne
 * @param {(ms: number) => Promise<unknown>} [sleep]
 */
export async function confirmEach(rows, confirmOne, sleep = (ms) => new Promise((done) => setTimeout(done, ms))) {
  const confirmed = new Set();
  for (const b of rows) {
    b.state = "doing";
    if (confirmed.has(taskOf(b))) await sleep(SAME_TASK_GAP);
    try {
      await confirmOne(b);
      b.state = "ok";
      confirmed.add(taskOf(b));
    } catch (e) {
      b.state = "error";
      b.error = e.message;
      if (!e.status || e.status === 401) return;
    }
  }
}
