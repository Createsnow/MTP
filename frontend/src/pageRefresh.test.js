import test from "node:test";
import assert from "node:assert/strict";
import { createRefresher, refreshPage, registerPage } from "./pageRefresh.js";

/** 手动驱动的定时器：fire() 触发当前计时。 */
function fakeTimers() {
  let pending = null;
  return {
    setTimer: (f, ms) => (pending = { f, ms }),
    clearTimer: (h) => {
      if (pending === h) pending = null;
    },
    get pending() {
      return pending;
    },
    fire() {
      const p = pending;
      pending = null;
      return p?.f();
    },
  };
}

test("first activation only starts; later activations refresh once", async () => {
  let n = 0;
  const r = createRefresher(() => n++);
  r.activate();
  r.activate(); // keep-alive 挂载后紧接着的 activated：不重复
  assert.equal(n, 0, "page loads itself on mount");
  r.deactivate();
  await r.activate();
  assert.equal(n, 1, "switched back: refreshed once");
});

test("interval runs only while active and visible, pauses when hidden", async () => {
  let n = 0;
  let hidden = false;
  const tm = fakeTimers();
  const r = createRefresher(() => n++, { interval: 60000, hidden: () => hidden, ...tm });
  r.activate();
  assert.equal(tm.pending?.ms, 60000);
  await tm.fire();
  assert.equal(n, 1);
  assert.ok(tm.pending, "keeps ticking");
  hidden = true;
  r.visibility();
  assert.equal(tm.pending, null, "hidden: paused");
  hidden = false;
  await r.visibility();
  assert.equal(n, 2, "visible again: refresh at once");
  assert.ok(tm.pending);
  r.deactivate();
  assert.equal(tm.pending, null, "background tab: stopped");
  r.visibility();
  assert.equal(n, 2, "visibility ignored while in background");
});

test("no interval: never schedules", () => {
  const tm = fakeTimers();
  const r = createRefresher(() => undefined, tm);
  r.activate();
  assert.equal(tm.pending, null);
});

test("a failed refresh stops the timer until the next manual refresh", async () => {
  let fail = true;
  let n = 0;
  const tm = fakeTimers();
  const r = createRefresher(() => {
    n++;
    if (fail) throw new Error("x");
  }, { interval: 1000, ...tm });
  r.activate();
  await tm.fire();
  assert.equal(tm.pending, null, "error: no more automatic refresh");
  fail = false;
  await r.run();
  assert.equal(n, 2);
  assert.ok(tm.pending, "manual refresh succeeded: timer resumes");
});

test("concurrent runs are collapsed; running flag reported", async () => {
  let release;
  let n = 0;
  const flags = [];
  const r = createRefresher(() => {
    n++;
    return new Promise((res) => (release = res));
  }, { onRunning: (v) => flags.push(v) });
  const a = r.run();
  r.run();
  assert.equal(r.running, true);
  release();
  await a;
  assert.equal(n, 1);
  assert.deepEqual(flags, [true, false]);
});

test("menu re-click refreshes the registered page only", () => {
  let n = 0;
  const run = () => n++;
  const off = registerPage("/allocate", run);
  assert.equal(refreshPage("/allocate"), true);
  assert.equal(refreshPage("/factories-unregistered"), false);
  assert.equal(n, 1);
  // 新实例先登记、旧实例后卸载：旧实例的注销不影响新实例
  const run2 = () => n++;
  registerPage("/allocate", run2);
  off();
  assert.equal(refreshPage("/allocate"), true);
  assert.equal(n, 2);
});
