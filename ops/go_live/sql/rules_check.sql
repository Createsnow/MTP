-- 运维手册 3.5.3 第 2 步：执行前检查（go_live.sh rules check 调用）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 检查通过。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。

-- 2a. 要带的表在两个库结构相同（字段、顺序、类型）
SELECT '2a', CONCAT('__SRC__ 有、__DST__ 没有或不同：', t.table_name, ' 第 ', t.ordinal_position, ' 列 ', t.column_name, ' ', t.column_type)
FROM information_schema.columns t
LEFT JOIN information_schema.columns p
  ON p.table_schema = '__DST__' AND p.table_name = t.table_name AND p.ordinal_position = t.ordinal_position
 AND p.column_name = t.column_name AND p.column_type = t.column_type
WHERE t.table_schema = '__SRC__' AND p.column_name IS NULL
  AND t.table_name IN ('sn_rule', 'sn_rule_version', 'sn_pi_rule', 'sn_bill_rule', 'sn_pi_dual', 'sn_pi_rule2',
                       'sn_bill_rule2', 'sn_prefix_counter', 'sn_prefix_role', 'sn_line_fill', 'sn_line_void_rule')
UNION ALL
SELECT '2a', CONCAT('__DST__ 有、__SRC__ 没有或不同：', p.table_name, ' 第 ', p.ordinal_position, ' 列 ', p.column_name, ' ', p.column_type)
FROM information_schema.columns p
LEFT JOIN information_schema.columns t
  ON t.table_schema = '__SRC__' AND t.table_name = p.table_name AND t.ordinal_position = p.ordinal_position
 AND t.column_name = p.column_name AND t.column_type = p.column_type
WHERE p.table_schema = '__DST__' AND t.column_name IS NULL
  AND p.table_name IN ('sn_rule', 'sn_rule_version', 'sn_pi_rule', 'sn_bill_rule', 'sn_pi_dual', 'sn_pi_rule2',
                       'sn_bill_rule2', 'sn_prefix_counter', 'sn_prefix_role', 'sn_line_fill', 'sn_line_void_rule');

-- 2b. 正式库还没有规则、号和额度（报表不存在：正式库还不是最新版本，先更新代码并启动一次）
SELECT '2b', CONCAT('正式库 ', x.t, ' 已有 ', x.n, ' 行')
FROM (SELECT 'sn_rule' AS t, COUNT(*) AS n FROM __DST__.sn_rule
      UNION ALL SELECT 'sn_rule_version', COUNT(*) FROM __DST__.sn_rule_version
      UNION ALL SELECT 'sn_pi_rule', COUNT(*) FROM __DST__.sn_pi_rule
      UNION ALL SELECT 'sn_bill_rule', COUNT(*) FROM __DST__.sn_bill_rule
      UNION ALL SELECT 'sn_pi_rule2', COUNT(*) FROM __DST__.sn_pi_rule2
      UNION ALL SELECT 'sn_bill_rule2', COUNT(*) FROM __DST__.sn_bill_rule2
      UNION ALL SELECT 'sn_prefix_counter', COUNT(*) FROM __DST__.sn_prefix_counter
      UNION ALL SELECT 'sn_prefix_floor', COUNT(*) FROM __DST__.sn_prefix_floor
      UNION ALL SELECT 'sn_prefix_floor_usage', COUNT(*) FROM __DST__.sn_prefix_floor_usage
      UNION ALL SELECT 'sn_line_count', COUNT(*) FROM __DST__.sn_line_count
      UNION ALL SELECT 'sn_item', COUNT(*) FROM __DST__.sn_item
      UNION ALL SELECT 'sn_import_item', COUNT(*) FROM __DST__.sn_import_item) x
WHERE x.n > 0;

-- 2c. 两个库都没有连接（两边后端已停；也关掉连着的 Navicat 等）。测试库还连着就可能还在出号
SELECT '2c', CONCAT('连接 id=', id, ' ', user, '@', host, ' 正连着 ', db)
FROM information_schema.processlist
WHERE db IN ('__SRC__', '__DST__') AND id <> CONNECTION_ID();

-- P1. 3.4 已做完（正式库有系统管理员之外的账户）
SELECT 'P1', '正式库只有系统管理员：先做 3.4（go_live.sh accounts run）'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM __DST__.sn_user WHERE role <> 'admin');
