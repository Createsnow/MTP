/**
 * 页面自动刷新的纯逻辑（不依赖 Vue，便于测试）；页面里用 composables/usePageRefresh.ts。
 *
 * - 页签缓存（keep-alive）下切回页签：静默刷新一次（第一次打开由页面自己加载，不重复）。
 * - interval > 0：页面在前台、浏览器标签页可见时每隔 interval 毫秒静默刷新；切走、标签页隐藏时暂停，
 *   重新可见时先刷新一次再接着计时；某次刷新出错后停止定时，等下次切回或手动刷新再恢复（避免断网时反复弹错）。
 * - 同一时间只跑一次：上一次还没回来时，新的刷新请求直接忽略。
 */

/**
 * @param {() => unknown} fn 静默刷新（返回 Promise 时等它结束）
 * @param {{ interval?: number, hidden?: () => boolean, setTimer?: (f: () => void, ms: number) => unknown, clearTimer?: (h: unknown) => void,
 *           onRunning?: (running: boolean) => void }} [opts]
 */
export function createRefresher(fn, opts = {}) {
  const interval = opts.interval ?? 0;
  const hidden = opts.hidden ?? (() => false);
  const setTimer = opts.setTimer ?? ((f, ms) => setTimeout(f, ms));
  const clearTimer = opts.clearTimer ?? ((h) => clearTimeout(/** @type {any} */ (h)));
  const onRunning = opts.onRunning ?? (() => undefined);

  let started = false;
  let active = false;
  let running = false;
  let failed = false;
  /** @type {unknown} */
  let timer;

  function stop() {
    if (timer !== undefined) clearTimer(timer);
    timer = undefined;
  }

  function schedule() {
    stop();
    if (active && interval > 0 && !failed && !hidden()) timer = setTimer(run, interval);
  }

  /** 刷新一次（手动刷新、菜单再点一次、切回、定时都走这里）。 */
  async function run() {
    if (running) return;
    running = true;
    failed = false;
    stop();
    onRunning(true);
    try {
      await fn();
    } catch {
      failed = true;
    } finally {
      running = false;
      onRunning(false);
      schedule();
    }
  }

  /** 页面进入前台（挂载、keep-alive 切回）：第一次只开始计时，之后每次切回刷新一次。 */
  function activate() {
    if (active) return;
    active = true;
    if (started) return run();
    started = true;
    schedule();
  }

  /** 页面切到后台或卸载：停止计时。 */
  function deactivate() {
    active = false;
    stop();
  }

  /** 浏览器标签页显示 / 隐藏（只影响定时刷新）。 */
  function visibility() {
    if (!interval || !active) return;
    if (hidden()) stop();
    else return run();
  }

  return { run, activate, deactivate, visibility, get running() { return running; } };
}

/** 菜单路径 → 该页的刷新：左侧菜单再点一次当前页时调用（AppLayout）。 */
const registry = new Map();

/** @param {string} path @param {() => unknown} run */
export function registerPage(path, run) {
  registry.set(path, run);
  return () => {
    if (registry.get(path) === run) registry.delete(path);
  };
}

/** 刷新某页；该页没有登记刷新时返回 false（什么都不做）。 @param {string} path */
export function refreshPage(path) {
  const run = registry.get(path);
  if (!run) return false;
  run();
  return true;
}
