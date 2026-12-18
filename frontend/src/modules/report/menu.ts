/**
 * 登记管理（后端模块 report；原名报表管理，2026-12-09 改名）：SN号登记（原登记表）、0832箱号登记（2026-12-15 接入）、托号登记（2026-12-17 接入）、报告命名排号（2026-12-18 接入）；
 * 所有账户都可用，不按授权组织过滤。SN 报表已移除。路径不变（/report/register），旧书签照常可用。
 */
import { ALL } from "@/router/roles";
import type { ModuleMenu } from "@/router/types";

export default {
  module: "report",
  order: 35,
  group: { group: "nav.groupReport", icon: "Notebook", items: [
    { path: "/report/register", title: "nav.register", icon: "Notebook", roles: ALL, view: () => import("@/views/report/Register.vue") },
    { path: "/report/box0832", title: "nav.box0832Register", icon: "Box", roles: ALL, view: () => import("@/views/report/Box0832.vue") },
    { path: "/report/pallet", title: "nav.palletRegister", icon: "Van", roles: ALL, view: () => import("@/views/report/PalletRegister.vue") },
    { path: "/report/report-name", title: "nav.reportName", icon: "Tickets", roles: ALL, view: () => import("@/views/report/ReportName.vue") },
  ] },
} satisfies ModuleMenu;
