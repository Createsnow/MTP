"""登记管理模块（2026-12-08 建，原名报表管理；2026-12-09 改为登记管理）：SN号登记、0832箱号登记、0832托号登记。

- SN号登记（原「登记表」）：各工厂手工登记的电子档订单（表 rpt_register），所有生产组织、所有页面账户都可查看和维护，
  每行记创建人 / 时间与最后修改人 / 时间；增、改、删、导入都留操作痕迹。接口仍为 /api/report/register（不改路径）。
- 0832箱号登记（2026-12-15）：客户 0832 的多订单 PI 箱号台账（表 rpt_box_pi、rpt_box_batch，V1），每张 PI 的箱号
  各自从 1 起、只在本 PI 内连续，接口 /api/report/box0832（routes/box0832.py、services/box0832.py）；
  可按导入模板一次登记多批（2026-12-24，services/box0832_import.py）。
- 0832托号登记（2026-12-17）：复制 0832箱号登记的逻辑，登记托号（表 rpt_plt_pi、rpt_plt_batch，V1）；每张 PI 的托号
  各自从 1 起、只在本 PI 内连续，编号规则 SN_PLT0832_* 与箱号的各自独立，托号与箱号互不关联；接口沿用 /api/report/pallet
  （routes/pallet.py、services/pallet.py、services/pallet_rule.py）。原托号登记（装托单、箱号段、托盘重量）已移除。
  与 app/modules/pallet（托号管理模块模板，默认不启用）无关。
- 报告命名排号（2026-12-18）：给电子档测试报告排名称，默认「工厂位置-产品文件类型-模式类型-周-年-流水号」，
  各段可开关、换顺序，可加月、日、自定义（2026-12-23）（表 rpt_rn_option、rpt_rn_seq、rpt_rn_report，V1）；
  流水号按名称里有的位置、年、月、周、日从 1 自增，名称不可重复；
  可导入已有的名称（2026-12-24，services/report_name_import.py）；
  接口 /api/report/report-name（routes/report_name.py、services/report_name.py）。
- SN 报表（执行订单批次数排行榜）：2026-12-09 移除（页面、接口 /api/report/sn* 一并去掉）。

边界（pyproject.toml 的 import-linter 契约 report）：不引用其他业务模块的代码；其他模块的数据只用 SQL 读
（docs/模块化单体改造方案.md 5.2 节：开发阶段允许跨模块只读），只写自己的 rpt_ 表和操作痕迹（底座）。
与 MES 接口、推送 / 拉取、号的状态无关。
"""
