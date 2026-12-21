-- 运维手册 4.3 第 7 步：执行后核对（二）（go_live.sh verify 调用，run 结束时自动执行）。各表行数由脚本按表逐一比对（4a）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 核对通过。

-- 4b. 正式库各表的自增值不低于测试库：测试期删掉的行的 id（如删号存档里的号池 id）不再给新行。
--     run 的自增值一步出错时也报这项
SET SESSION information_schema_stats_expiry = 0;
SELECT '4b', CONCAT(p.table_name, ' 自增值 ', IFNULL(p.auto_increment, 1), ' 低于测试库的 ', t.auto_increment,
                    '：按运维手册 4.4 改自增值')
FROM information_schema.tables t
JOIN information_schema.tables p ON p.table_schema = '__DST__' AND p.table_name = t.table_name
WHERE t.table_schema = '__SRC__' AND t.auto_increment IS NOT NULL
  AND t.table_name NOT LIKE 'rpt\_%' AND t.table_name <> 'flyway_schema_history'
  AND IFNULL(p.auto_increment, 1) < t.auto_increment;
