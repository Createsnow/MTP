import test from "node:test";
import assert from "node:assert/strict";
import { SAME_TASK_GAP, confirmEach } from "./bulkConfirm.js";

const row = (batch_no, pi_no, more = {}) => ({ batch_no, factory_code: "100", pi_no, batch_type: "NEW", state: "wait", error: "", ...more });
const states = (rows) => rows.map((r) => r.state);
const noSleep = async () => undefined;

test("one batch failing does not stop the others", async () => {
  const rows = [row("A", "P1"), row("B", "P2"), row("C", "P3")];
  await confirmEach(rows, async (b) => {
    if (b.batch_no === "B") throw Object.assign(new Error("批次 B 已是 SUCCESS，不能再处理"), { status: 409 });
  }, noSleep);
  assert.deepEqual(states(rows), ["ok", "error", "ok"]);
  assert.equal(rows[1].error, "批次 B 已是 SUCCESS，不能再处理");
});

test("network failure or expired login stops; the rest stay unprocessed", async () => {
  for (const status of [0, 401]) {
    const rows = [row("A", "P1"), row("B", "P2"), row("C", "P3")];
    const sent = [];
    await confirmEach(rows, async (b) => {
      sent.push(b.batch_no);
      if (b.batch_no === "B") throw Object.assign(new Error("x"), { status });
    }, noSleep);
    assert.deepEqual(states(rows), ["ok", "error", "wait"]);
    assert.deepEqual(sent, ["A", "B"]);
  }
});

test("batches of the same push task are spaced out, others are not", async () => {
  const log = [];
  const rows = [
    row("A", "P1"), row("B", "P2"), row("C", "P1"), row("D", "P1", { factory_code: "200" }),
    row("E", "P1", { batch_type: "TRANSFER_OUT" }), row("F", "P9", { batch_type: "TRANSFER_OUT" }),
  ];
  await confirmEach(rows, async (b) => log.push(b.batch_no), async (ms) => log.push(ms));
  // C 与 A 同组织同 PI；F 与 E 同为本组织的转出批次
  assert.deepEqual(log, ["A", "B", SAME_TASK_GAP, "C", "D", "E", SAME_TASK_GAP, "F"]);
});

test("batches are confirmed one at a time", async () => {
  let busy = 0;
  await confirmEach([row("A", "P1"), row("B", "P2")], async () => {
    assert.equal(++busy, 1);
    await new Promise((r) => setTimeout(r, 1));
    busy--;
  }, noSleep);
});
