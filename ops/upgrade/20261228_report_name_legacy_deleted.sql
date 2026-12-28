-- 2026-12-28 报告命名排号「删多少退回多少」（PRD 2026-12-28 变更第 6 条）：
-- 上线后删除即从库里清除、计数器退回到组里剩下的最大流水号。上线前删除的只打了删除标记（status = 0）、还留在库里：
-- 所在组再有删除（或修改改出）时一并清除、计数器退回；没再动的组，下次生成仍接着以前排到的号，这些名称、流水号仍算用过。
-- 本查询列出这些组供核对。只读，不改任何数据；核对确认后再另行清理。
--   sudo mysql <库名> < 本文件
-- 每组一行（名称里没有的段为空串 / 0）：现在的计数器（last_no）、组里有效记录的最大流水号（valid_max，即退回后的
-- 计数器；导入的负数占位不算）、留在库里的已删除记录（条数、最后删除时间、名称按流水号）。
-- 列出的条件：组里有已删除记录，或计数器比 valid_max 大（如上线前已删光、计数器没归零的组）。
SET NAMES utf8mb4;
SET SESSION group_concat_max_len = 1048576;

SELECT location, year_no, month_no, week_no, day_no, COALESCE(s.last_no, 0) AS last_no,
       COALESCE(v.valid_max, 0) AS valid_max, COALESCE(d.deleted_count, 0) AS deleted_count,
       d.last_deleted_at, COALESCE(d.names, '') AS names
FROM (
  SELECT location, year_no, month_no, week_no, day_no FROM rpt_rn_report WHERE status = 0
  UNION
  SELECT location, year_no, month_no, week_no, day_no FROM rpt_rn_seq
) g
LEFT JOIN rpt_rn_seq s USING (location, year_no, month_no, week_no, day_no)
LEFT JOIN (
  SELECT location, year_no, month_no, week_no, day_no, MAX(serial_no) AS valid_max
  FROM rpt_rn_report
  WHERE status = 1 AND serial_no > 0
  GROUP BY location, year_no, month_no, week_no, day_no
) v USING (location, year_no, month_no, week_no, day_no)
LEFT JOIN (
  SELECT location, year_no, month_no, week_no, day_no, COUNT(*) AS deleted_count, MAX(voided_at) AS last_deleted_at,
         GROUP_CONCAT(report_name ORDER BY serial_no, id SEPARATOR ' ') AS names
  FROM rpt_rn_report
  WHERE status = 0
  GROUP BY location, year_no, month_no, week_no, day_no
) d USING (location, year_no, month_no, week_no, day_no)
WHERE d.deleted_count > 0 OR COALESCE(s.last_no, 0) > COALESCE(v.valid_max, 0)
ORDER BY year_no, month_no, week_no, day_no, location;
