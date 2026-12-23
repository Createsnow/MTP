-- 模块 report：报告命名排号的流水号计数器加月、日（2026-12-23）：勾选月 / 日的名称按月 / 按日各自从 1 起
-- 旧数据：月、日为 0，按「位置 + 年 + 周」的计数接着排
ALTER TABLE rpt_rn_seq
  ADD COLUMN month_no TINYINT NOT NULL DEFAULT 0 COMMENT '月（0 为不按月计数）' AFTER year_no,
  ADD COLUMN day_no TINYINT NOT NULL DEFAULT 0 COMMENT '日（0 为不按日计数）' AFTER week_no,
  DROP PRIMARY KEY,
  ADD PRIMARY KEY (location, year_no, month_no, week_no, day_no);
