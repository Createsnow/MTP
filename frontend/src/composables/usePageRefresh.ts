import { inject, onActivated, onDeactivated, onMounted, onUnmounted, provide, ref, type InjectionKey, type Ref } from "vue";
import { useRoute } from "vue-router";
import { createRefresher, registerPage } from "@/pageRefresh.js";

export interface PageRefresh {
  run: () => Promise<void>;
  running: Ref<boolean>;
}
/** 页头（PageHead）取本页的刷新：有就在操作区最前面放「刷新」按钮。 */
export const PAGE_REFRESH: InjectionKey<PageRefresh> = Symbol("pageRefresh");
export const usePageRefreshOf = () => inject(PAGE_REFRESH, null);

/**
 * 本页的静默刷新（逻辑见 pageRefresh.js）：fn 只重新取数，保留筛选、页码、选中项和未保存的输入；
 * 不能调用会去金蝶、MES 或写数据的接口。
 * - 页签切回时刷新一次；页头出现「刷新」按钮；左侧菜单再点一次当前页时刷新。
 * - interval（毫秒）：页面在前台时定时刷新（只用于状态变化多、不需要输入的页面）。
 */
export function usePageRefresh(fn: () => unknown, opts: { interval?: number } = {}) {
  const path = useRoute().path;
  const running = ref(false);
  const ctl = createRefresher(fn, {
    interval: opts.interval,
    hidden: () => document.hidden,
    onRunning: (v) => (running.value = v),
  });
  const run = () => ctl.run();
  const onVisibility = () => ctl.visibility();
  let unregister: (() => void) | undefined;

  provide(PAGE_REFRESH, { run, running });

  onMounted(() => {
    unregister = registerPage(path, run);
    document.addEventListener("visibilitychange", onVisibility);
    ctl.activate();
  });
  onActivated(() => ctl.activate());
  onDeactivated(() => ctl.deactivate());
  onUnmounted(() => {
    ctl.deactivate();
    unregister?.();
    document.removeEventListener("visibilitychange", onVisibility);
  });

  return { run, running };
}
