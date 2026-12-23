import test from "node:test";
import assert from "node:assert/strict";
import { billKey, confirmBills } from "./billConfirm.js";

const row = (bill_no, left, pi_no = "P1", factory_code = "100") => ({ factory_code, pi_no, bill_no, left, state: "wait", error: "" });
const states = (rows) => rows.map((r) => r.state);
const fail = (status, message = "x") => Object.assign(new Error(message), { status });
const qtyOf = (bills) => bills.reduce((n, b) => n + b.qty, 0);

test("bills are sent once per factory and PI", async () => {
  const rows = [row("A", 3), row("B", 4, "P2"), row("C", 5), row("A", 6, "P1", "200")];
  const calls = [];
  const qty = await confirmBills(rows, async (org, pi, bills) => {
    calls.push([org, pi, bills.map((b) => `${b.bill_no}:${b.qty}`).join()]);
    return { qty: qtyOf(bills), bills: [] };
  });
  assert.deepEqual(calls, [["100", "P1", "A:3,C:5"], ["100", "P2", "B:4"], ["200", "P1", "A:6"]]);
  assert.equal(qty, 18);
  assert.deepEqual(states(rows), ["ok", "ok", "ok", "ok"]);
  assert.equal(new Set(rows.map(billKey)).size, 4, "同一单据分在两个组织是两行");
});

test("unfinished bills are sent again with what is left", async () => {
  const rows = [row("A", 12), row("B", 11)];
  const seen = [];
  const replies = [[["A", 5], ["B", 11]], [["A", 5]], []];
  const qty = await confirmBills(rows, async (_org, _pi, bills) => {
    seen.push(bills.map((b) => `${b.bill_no}:${b.qty}`).join());
    const left = replies[seen.length - 1].map(([bill_no, n]) => ({ bill_no, qty: n }));
    return { qty: qtyOf(bills) - qtyOf(left), bills: left };
  });
  assert.deepEqual(seen, ["A:12,B:11", "A:5,B:11", "A:5"]);
  assert.equal(qty, 23);
  assert.deepEqual(states(rows), ["ok", "ok"]);
});

test("one PI failing does not stop the others; what is already done stays done", async () => {
  const rows = [row("A", 12), row("B", 7), row("C", 5, "P2")];
  let n = 0;
  await confirmBills(rows, async (_org, pi, bills) => {
    if (pi === "P2") return { qty: qtyOf(bills), bills: [] };
    if (n++) throw fail(409, "PI P1 正在处理");
    return { qty: 14, bills: [{ bill_no: "A", qty: 5 }] };
  });
  assert.deepEqual(states(rows), ["error", "ok", "ok"]);
  assert.deepEqual([rows[0].left, rows[0].error], [5, "PI P1 正在处理"], "剩下的可以直接再试");
});

test("network failure or expired login stops; the rest stay unprocessed", async () => {
  for (const status of [0, 401]) {
    const rows = [row("A", 3), row("B", 4, "P2")];
    const sent = [];
    await confirmBills(rows, async (_org, pi) => {
      sent.push(pi);
      throw fail(status);
    });
    assert.deepEqual(states(rows), ["error", "wait"]);
    assert.deepEqual(sent, ["P1"]);
  }
});

test("SNs handled elsewhere meanwhile are reported", async () => {
  const rows = [row("A", 12), row("B", 4, "P2")];
  const qty = await confirmBills(rows, async (_org, pi, bills) => ({ qty: pi === "P1" ? 7 : qtyOf(bills), bills: [] }));
  assert.equal(qty, 11);
  assert.deepEqual(states(rows), ["part", "ok"]);
  assert.equal(rows[0].missed, 5);
});
