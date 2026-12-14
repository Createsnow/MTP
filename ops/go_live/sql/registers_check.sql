-- 运维手册 4.5.2 第 5 步：执行前检查（go_live.sh registers check 调用）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 检查通过。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。

-- 2a. 登记表的 5 张表在两个库结构相同（字段、顺序、类型）：run 按列顺序整行复制
SELECT '2a', CONCAT('__SRC__ 有、__DST__ 没有或不同：', t.table_name, ' 第 ', t.ordinal_position, ' 列 ', t.column_name, ' ', t.column_type)
FROM information_schema.columns t
LEFT JOIN information_schema.columns p
  ON p.table_schema = '__DST__' AND p.table_name = t.table_name AND p.ordinal_position = t.ordinal_position
 AND p.column_name = t.column_name AND p.column_type = t.column_type
WHERE t.table_schema = '__SRC__' AND p.column_name IS NULL
  AND t.table_name IN ('rpt_register', 'rpt_register_col', 'rpt_register_commit', 'rpt_register_change',
                       'rpt_register_release')
UNION ALL
SELECT '2a', CONCAT('__DST__ 有、__SRC__ 没有或不同：', p.table_name, ' 第 ', p.ordinal_position, ' 列 ', p.column_name, ' ', p.column_type)
FROM information_schema.columns p
LEFT JOIN information_schema.columns t
  ON t.table_schema = '__SRC__' AND t.table_name = p.table_name AND t.ordinal_position = p.ordinal_position
 AND t.column_name = p.column_name AND t.column_type = p.column_type
WHERE p.table_schema = '__DST__' AND t.column_name IS NULL
  AND p.table_name IN ('rpt_register', 'rpt_register_col', 'rpt_register_commit', 'rpt_register_change',
                       'rpt_register_release');

-- 2b. 正式库登记表还是空的：原样带 id（提交记录、发布版本按 id 关联），不与正式库已有的行合并
SELECT '2b', CONCAT('正式库 ', x.t, ' 已有 ', x.n, ' 行')
FROM (SELECT 'rpt_register' AS t, COUNT(*) AS n FROM __DST__.rpt_register
      UNION ALL SELECT 'rpt_register_col', COUNT(*) FROM __DST__.rpt_register_col
      UNION ALL SELECT 'rpt_register_commit', COUNT(*) FROM __DST__.rpt_register_commit
      UNION ALL SELECT 'rpt_register_change', COUNT(*) FROM __DST__.rpt_register_change
      UNION ALL SELECT 'rpt_register_release', COUNT(*) FROM __DST__.rpt_register_release) x
WHERE x.n > 0;

-- 2c. 两个库都没有连接（两边后端已停；也关掉连着的 Navicat 等）：同步期间不能有人在改登记表
SELECT '2c', CONCAT('连接 id=', id, ' ', user, '@', host, ' 正连着 ', db)
FROM information_schema.processlist
WHERE db IN ('__SRC__', '__DST__') AND id <> CONNECTION_ID();
