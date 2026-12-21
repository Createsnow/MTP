-- 运维手册 4.4.3 第 5 步：执行前检查（go_live.sh sn check 调用）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 检查通过。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。

-- 2a. 要带的表在两个库结构相同（字段、顺序、类型）
SELECT '2a', CONCAT('__SRC__ 有、__DST__ 没有或不同：', t.table_name, ' 第 ', t.ordinal_position, ' 列 ', t.column_name, ' ', t.column_type)
FROM information_schema.columns t
LEFT JOIN information_schema.columns p
  ON p.table_schema = '__DST__' AND p.table_name = t.table_name AND p.ordinal_position = t.ordinal_position
 AND p.column_name = t.column_name AND p.column_type = t.column_type
WHERE t.table_schema = '__SRC__' AND p.column_name IS NULL
  AND t.table_name IN
                       ('sn_rule', 'sn_rule_version', 'sn_pi_rule', 'sn_bill_rule', 'sn_pi_dual', 'sn_pi_rule2',
                        'sn_bill_rule2', 'sn_prefix_counter', 'sn_prefix_role', 'sn_line_fill', 'sn_line_void_rule',
                        'sn_item', 'sn_item_sub', 'sn_registry', 'sn_item_deleted', 'sn_item_sub_deleted',
                        'sn_import_item', 'sn_line_count', 'sn_pi_counter', 'sn_bill_stat', 'sn_bill_stat_dirty',
                        'sn_bill_ledger', 'sn_bill_ledger_line')
UNION ALL
SELECT '2a', CONCAT('__DST__ 有、__SRC__ 没有或不同：', p.table_name, ' 第 ', p.ordinal_position, ' 列 ', p.column_name, ' ', p.column_type)
FROM information_schema.columns p
LEFT JOIN information_schema.columns t
  ON t.table_schema = '__SRC__' AND t.table_name = p.table_name AND t.ordinal_position = p.ordinal_position
 AND t.column_name = p.column_name AND t.column_type = p.column_type
WHERE p.table_schema = '__DST__' AND t.column_name IS NULL
  AND p.table_name IN
                       ('sn_rule', 'sn_rule_version', 'sn_pi_rule', 'sn_bill_rule', 'sn_pi_dual', 'sn_pi_rule2',
                        'sn_bill_rule2', 'sn_prefix_counter', 'sn_prefix_role', 'sn_line_fill', 'sn_line_void_rule',
                        'sn_item', 'sn_item_sub', 'sn_registry', 'sn_item_deleted', 'sn_item_sub_deleted',
                        'sn_import_item', 'sn_line_count', 'sn_pi_counter', 'sn_bill_stat', 'sn_bill_stat_dirty',
                        'sn_bill_ledger', 'sn_bill_ledger_line');

-- 2b. 正式库还没有规则和号（sn_line_void_rule 正式库原有的保留，不查）
SELECT '2b', CONCAT('正式库 ', x.t, ' 已有 ', x.n, ' 行')
FROM (SELECT 'sn_rule' AS t, COUNT(*) AS n FROM __DST__.sn_rule
      UNION ALL SELECT 'sn_rule_version', COUNT(*) FROM __DST__.sn_rule_version
      UNION ALL SELECT 'sn_pi_rule', COUNT(*) FROM __DST__.sn_pi_rule
      UNION ALL SELECT 'sn_bill_rule', COUNT(*) FROM __DST__.sn_bill_rule
      UNION ALL SELECT 'sn_pi_dual', COUNT(*) FROM __DST__.sn_pi_dual
      UNION ALL SELECT 'sn_pi_rule2', COUNT(*) FROM __DST__.sn_pi_rule2
      UNION ALL SELECT 'sn_bill_rule2', COUNT(*) FROM __DST__.sn_bill_rule2
      UNION ALL SELECT 'sn_prefix_counter', COUNT(*) FROM __DST__.sn_prefix_counter
      UNION ALL SELECT 'sn_prefix_role', COUNT(*) FROM __DST__.sn_prefix_role
      UNION ALL SELECT 'sn_line_fill', COUNT(*) FROM __DST__.sn_line_fill
      UNION ALL SELECT 'sn_item', COUNT(*) FROM __DST__.sn_item
      UNION ALL SELECT 'sn_item_sub', COUNT(*) FROM __DST__.sn_item_sub
      UNION ALL SELECT 'sn_registry', COUNT(*) FROM __DST__.sn_registry
      UNION ALL SELECT 'sn_item_deleted', COUNT(*) FROM __DST__.sn_item_deleted
      UNION ALL SELECT 'sn_item_sub_deleted', COUNT(*) FROM __DST__.sn_item_sub_deleted
      UNION ALL SELECT 'sn_import_item', COUNT(*) FROM __DST__.sn_import_item
      UNION ALL SELECT 'sn_line_count', COUNT(*) FROM __DST__.sn_line_count
      UNION ALL SELECT 'sn_pi_counter', COUNT(*) FROM __DST__.sn_pi_counter
      UNION ALL SELECT 'sn_bill_stat', COUNT(*) FROM __DST__.sn_bill_stat
      UNION ALL SELECT 'sn_bill_stat_dirty', COUNT(*) FROM __DST__.sn_bill_stat_dirty
      UNION ALL SELECT 'sn_bill_ledger', COUNT(*) FROM __DST__.sn_bill_ledger
      UNION ALL SELECT 'sn_bill_ledger_line', COUNT(*) FROM __DST__.sn_bill_ledger_line) x
WHERE x.n > 0;

-- 2c. 两个库都没有连接（两边后端已停；也关掉连着的 Navicat 等）。测试库还连着就可能还在出号
--     前半：当前库是这两个库的连接。后半：没选库（或选了别的库）、但正用着这两个库的表的连接（语句执行中或事务没结束，
--     按元数据锁查）；没选库、也没在用的空闲连接查不到，停后端、关客户端仍按手册做
SELECT '2c', CONCAT('连接 id=', id, ' ', user, '@', host, ' 正连着 ', db)
FROM information_schema.processlist
WHERE db IN ('__SRC__', '__DST__') AND id <> CONNECTION_ID()
UNION ALL
SELECT '2c', CONCAT('连接 id=', t.processlist_id, ' ', IFNULL(t.processlist_user, '-'), '@', IFNULL(t.processlist_host, '-'),
                    ' 正用着 ', MIN(CONCAT(ml.object_schema, '.', ml.object_name)))
FROM performance_schema.metadata_locks ml
JOIN performance_schema.threads t ON t.thread_id = ml.owner_thread_id
WHERE ml.object_type = 'TABLE' AND ml.object_schema IN ('__SRC__', '__DST__')
  AND t.processlist_id IS NOT NULL AND t.processlist_id <> CONNECTION_ID()
  AND (t.processlist_db IS NULL OR t.processlist_db NOT IN ('__SRC__', '__DST__'))
GROUP BY t.processlist_id, t.processlist_user, t.processlist_host;

-- 2d. 测试库没有未确认、失败的交付批次（批次不带：号在这些批次里时正式库再也取不出、推不出，MES 对这些批次的回执、
--     取批在正式库报 BATCH_NOT_FOUND）。在测试环境处理完：等回执、人工确认或作废
SELECT '2d', CONCAT('生产组织 ', factory_code, '：', result, ' 的批次 ', COUNT(*), ' 个，如 ',
                    SUBSTRING_INDEX(GROUP_CONCAT(batch_no ORDER BY id SEPARATOR '、'), '、', 5))
FROM __SRC__.sn_delivery_batch
WHERE result IN ('UNCONFIRMED', 'FAILED')
GROUP BY factory_code, result;

-- 2e. 测试库没有暂停交付、PI 冻结的单据（订单变更提醒不带：带过去的号会一直暂停、没有提醒可处理）
SELECT '2e', CONCAT('单据 ', bill_no, '：', IF(pi_frozen <> 0, 'PI 变更未确认（冻结）', CONCAT('暂停交付 ', suspend)))
FROM __SRC__.sn_bill_ledger
WHERE pi_frozen <> 0 OR suspend IS NOT NULL
UNION ALL
SELECT '2e', CONCAT('单据 ', bill_no, '：', COUNT(*), ' 枚号暂停交付（', MIN(suspend), '）')
FROM __SRC__.sn_item
WHERE suspend IS NOT NULL
GROUP BY bill_no;

-- 2f. 测试库没有未处理的订单变更提醒（提醒不带）
SELECT '2f', CONCAT('单据 ', bill_no, '：未处理的订单变更提醒 ', COUNT(*), ' 条（', GROUP_CONCAT(DISTINCT alert_type), '）')
FROM __SRC__.sn_order_alert
WHERE status = 'OPEN'
GROUP BY bill_no;

-- 2g. 测试库没有正在生成的任务
SELECT '2g', CONCAT('PI ', pi_no, ' 正在生成（', gen_batch, '）')
FROM __SRC__.sn_gen_job
WHERE status = 'RUNNING';

-- P1. 4.3 已做完（正式库有系统管理员之外的账户）
SELECT 'P1', '正式库只有系统管理员：先做 4.3（go_live.sh accounts run）'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM __DST__.sn_user WHERE role <> 'admin');
