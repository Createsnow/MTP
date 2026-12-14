-- 运维手册 4.5.2 第 7 步：执行后核对（go_live.sh registers verify 调用，run 结束时自动执行）。
-- 每条查询只在有需处理的项时返回行，第一列是检查项编号。
SET SESSION information_schema_stats_expiry = 0;

-- 4a. 测试库有、正式库没有（或内容不同）的行：同步之后测试库又改过登记表，或同步不完整
SELECT '4a', CONCAT(x.t, '：', x.n, ' 行在正式库没有或内容不同')
FROM (SELECT 'rpt_register' AS t, COUNT(*) AS n FROM __SRC__.rpt_register s
      LEFT JOIN __DST__.rpt_register d ON d.id = s.id AND d.ver = s.ver
      WHERE d.id IS NULL
      UNION ALL
      SELECT 'rpt_register_col', COUNT(*) FROM __SRC__.rpt_register_col s
      LEFT JOIN __DST__.rpt_register_col d ON d.id = s.id AND d.ver = s.ver AND d.deleted_at <=> s.deleted_at
      WHERE d.id IS NULL
      UNION ALL
      SELECT 'rpt_register_commit', COUNT(*) FROM __SRC__.rpt_register_commit s
      LEFT JOIN __DST__.rpt_register_commit d ON d.id = s.id AND d.undone_by <=> s.undone_by
      WHERE d.id IS NULL
      UNION ALL
      SELECT 'rpt_register_change', COUNT(*) FROM __SRC__.rpt_register_change s
      LEFT JOIN __DST__.rpt_register_change d ON d.id = s.id
      WHERE d.id IS NULL
      UNION ALL
      SELECT 'rpt_register_release', COUNT(*) FROM __SRC__.rpt_register_release s
      LEFT JOIN __DST__.rpt_register_release d ON d.id = s.id
      WHERE d.id IS NULL) x
WHERE x.n > 0;

-- 4b. 正式库的自增值低于测试库：删掉的行 id 会被新行占用
SELECT '4b', CONCAT(d.table_name, '：正式库自增值 ', IFNULL(d.auto_increment, 1), ' 低于测试库 ', s.auto_increment)
FROM information_schema.tables s
JOIN information_schema.tables d ON d.table_schema = '__DST__' AND d.table_name = s.table_name
WHERE s.table_schema = '__SRC__'
  AND s.table_name IN ('rpt_register', 'rpt_register_col', 'rpt_register_commit', 'rpt_register_change',
                       'rpt_register_release')
  AND IFNULL(d.auto_increment, 1) < IFNULL(s.auto_increment, 1);
