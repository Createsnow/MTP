/** 报表管理（后端模块 report）：登记表、SN 生成报表；所有账户都可用，不按授权组织过滤。 */
import { ALL } from "@/router/roles";
import type { ModuleMenu } from "@/router/types";

export default {
  module: "report",
  order: 35,
  group: { group: "nav.groupReport", icon: "DataAnalysis", items: [
    { path: "/report/register", title: "nav.register", icon: "Notebook", roles: ALL, view: () => import("@/views/report/Register.vue") },
    { path: "/report/gen", title: "nav.genReport", icon: "Histogram", roles: ALL, view: () => import("@/views/report/GenReport.vue") },
  ] },
} satisfies ModuleMenu;
