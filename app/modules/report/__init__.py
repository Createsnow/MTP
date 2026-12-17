"""登记管理模块（2026-12-08 建，原名报表管理；2026-12-09 改为登记管理）：SN号登记、0832箱号登记、托号登记。

- SN号登记（原「登记表」）：各工厂手工登记的电子档订单（表 rpt_register），所有生产组织、所有页面账户都可查看和维护，
  每行记创建人 / 时间与最后修改人 / 时间；增、改、删、导入都留操作痕迹。接口仍为 /api/report/register（不改路径）。
- 0832箱号登记（2026-12-15）：客户 0832 的多订单 PI 箱号台账（表 rpt_box_pi、rpt_box_batch，V1），每张 PI 的箱号
  各自从 1 起、只在本 PI 内连续，接口 /api/report/box0832（routes/box0832.py、services/box0832.py）。
- 托号登记（2026-12-17）：按装托单（一次出货 / 一个托号组）登记托号、托上的箱号段、托盘尺寸 / 材质 / 重量
  （表 rpt_plt_group、rpt_plt_pallet、rpt_plt_line，增量脚本 V3）；托号在装托单内从起始托号起连续，
  托盘总重 = Σ（单箱毛重 × 箱数）+ 托盘自重；接口 /api/report/pallet（routes/pallet.py、services/pallet.py，
  计算在 services/pallet_calc.py）。与 app/modules/pallet（托号管理模块模板，默认不启用）无关。
- SN 报表（执行订单批次数排行榜）：2026-12-09 移除（页面、接口 /api/report/sn* 一并去掉）。

边界（pyproject.toml 的 import-linter 契约 report）：不引用其他业务模块的代码；其他模块的数据只用 SQL 读
（docs/模块化单体改造方案.md 5.2 节：开发阶段允许跨模块只读），只写自己的 rpt_ 表和操作痕迹（底座）。
与 MES 接口、推送 / 拉取、号的状态无关。
"""
