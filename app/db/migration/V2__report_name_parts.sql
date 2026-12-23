-- 模块 report：报告命名排号，名称各段可开关、可换顺序，新增月、日、自定义（2026-12-23）
-- 旧数据：月、日为 0（没有这一段），parts 为空（按原来的固定顺序），唯一性不变；旧版代码照常可用
ALTER TABLE rpt_rn_report
  ADD COLUMN month_no TINYINT NOT NULL DEFAULT 0 COMMENT '月（0 为名称里没有月）' AFTER year_no,
  ADD COLUMN day_no TINYINT NOT NULL DEFAULT 0 COMMENT '日（0 为名称里没有日）' AFTER week_no,
  ADD COLUMN parts JSON NULL COMMENT '名称各段的顺序与自定义内容；空为 2026-12-23 之前的固定顺序',
  DROP INDEX uk_rpt_rn_serial,
  ADD UNIQUE KEY uk_rpt_rn_serial (location, year_no, month_no, week_no, day_no, serial_no);
