-- 运维手册 4.3 第 5 步：执行前检查（一）——只查 information_schema（go_live.sh check / run 调用）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 检查通过。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。比对范围：除登记管理（rpt_）与建表记录（flyway_schema_history）
-- 之外的全部表，即要复制的表。

-- P1. 正式库已由要上线的版本启动过一次（按新版建表脚本建好表）
SELECT 'P1', '正式库还没有建表：先用 DB_NAME=__DST__ 启动一次要上线的版本（日志有 sn_center_ready）'
FROM DUAL
WHERE NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = '__DST__' AND table_name = 'sn_user');

-- 2a. 两个库要复制的表相同：表、字段（顺序、类型、可否为空、默认值、排序规则）、索引（名字、唯一、字段）
--     测试库按旧版建表脚本建、之后建表脚本又改过时在这里报出
SELECT '2a', CONCAT(x.side, '：表 ', x.table_name)
FROM (SELECT t.table_name, '只在测试库有' side FROM information_schema.tables t
      WHERE t.table_schema = '__SRC__' AND t.table_type = 'BASE TABLE'
        AND NOT EXISTS (SELECT 1 FROM information_schema.tables p WHERE p.table_schema = '__DST__' AND p.table_name = t.table_name)
      UNION ALL
      SELECT p.table_name, '只在正式库有' FROM information_schema.tables p
      WHERE p.table_schema = '__DST__' AND p.table_type = 'BASE TABLE'
        AND NOT EXISTS (SELECT 1 FROM information_schema.tables t WHERE t.table_schema = '__SRC__' AND t.table_name = p.table_name)) x
WHERE x.table_name NOT LIKE 'rpt\_%' AND x.table_name <> 'flyway_schema_history'
  AND EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = '__DST__' AND table_name = 'sn_user')
UNION ALL
SELECT '2a', CONCAT(x.side, '：', x.table_name, ' 第 ', x.ordinal_position, ' 列 ', x.column_name, ' ', x.column_type)
FROM (SELECT t.table_name, t.ordinal_position, t.column_name, t.column_type, '测试库的字段在正式库没有或定义不同' side
      FROM information_schema.columns t
      JOIN information_schema.tables pt ON pt.table_schema = '__DST__' AND pt.table_name = t.table_name
      LEFT JOIN information_schema.columns p
        ON p.table_schema = '__DST__' AND p.table_name = t.table_name AND p.ordinal_position = t.ordinal_position
       AND p.column_name = t.column_name AND p.column_type = t.column_type AND p.is_nullable = t.is_nullable
       AND p.column_default <=> t.column_default AND p.collation_name <=> t.collation_name AND p.extra = t.extra
      WHERE t.table_schema = '__SRC__' AND p.column_name IS NULL
      UNION ALL
      SELECT p.table_name, p.ordinal_position, p.column_name, p.column_type, '正式库的字段在测试库没有或定义不同'
      FROM information_schema.columns p
      JOIN information_schema.tables tt ON tt.table_schema = '__SRC__' AND tt.table_name = p.table_name
      LEFT JOIN information_schema.columns t
        ON t.table_schema = '__SRC__' AND t.table_name = p.table_name AND t.ordinal_position = p.ordinal_position
       AND t.column_name = p.column_name AND t.column_type = p.column_type AND t.is_nullable = p.is_nullable
       AND t.column_default <=> p.column_default AND t.collation_name <=> p.collation_name AND t.extra = p.extra
      WHERE p.table_schema = '__DST__' AND t.column_name IS NULL) x
WHERE x.table_name NOT LIKE 'rpt\_%' AND x.table_name <> 'flyway_schema_history'
UNION ALL
SELECT '2a', CONCAT(x.side, '：', x.table_name, ' 索引 ', x.index_name, IF(x.non_unique = 0, '（唯一）', ''), ' (', x.cols, ')')
FROM (SELECT t.table_name, t.index_name, t.non_unique, t.cols, '测试库的索引在正式库没有或定义不同' side
      FROM (SELECT table_name, index_name, non_unique, GROUP_CONCAT(column_name ORDER BY seq_in_index) cols
            FROM information_schema.statistics WHERE table_schema = '__SRC__' GROUP BY table_name, index_name, non_unique) t
      JOIN information_schema.tables pt ON pt.table_schema = '__DST__' AND pt.table_name = t.table_name
      LEFT JOIN (SELECT table_name, index_name, non_unique, GROUP_CONCAT(column_name ORDER BY seq_in_index) cols
                 FROM information_schema.statistics WHERE table_schema = '__DST__' GROUP BY table_name, index_name, non_unique) p
        ON p.table_name = t.table_name AND p.index_name = t.index_name AND p.non_unique = t.non_unique AND p.cols = t.cols
      WHERE p.index_name IS NULL
      UNION ALL
      SELECT p.table_name, p.index_name, p.non_unique, p.cols, '正式库的索引在测试库没有或定义不同'
      FROM (SELECT table_name, index_name, non_unique, GROUP_CONCAT(column_name ORDER BY seq_in_index) cols
            FROM information_schema.statistics WHERE table_schema = '__DST__' GROUP BY table_name, index_name, non_unique) p
      JOIN information_schema.tables tt ON tt.table_schema = '__SRC__' AND tt.table_name = p.table_name
      LEFT JOIN (SELECT table_name, index_name, non_unique, GROUP_CONCAT(column_name ORDER BY seq_in_index) cols
                 FROM information_schema.statistics WHERE table_schema = '__SRC__' GROUP BY table_name, index_name, non_unique) t
        ON t.table_name = p.table_name AND t.index_name = p.index_name AND t.non_unique = p.non_unique AND t.cols = p.cols
      WHERE t.index_name IS NULL) x
WHERE x.table_name NOT LIKE 'rpt\_%' AND x.table_name <> 'flyway_schema_history';
