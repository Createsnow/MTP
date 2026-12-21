-- 运维手册 4.3 第 5 步：执行前检查（二）（go_live.sh check / run 调用；结构检查通过后才执行）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 检查通过。

-- P2. 正式库启动时建了系统管理员（只有空库首次启动才建）
SELECT 'P2', '正式库没有系统管理员：不是空库首次启动建的表，按运维手册 6.2 删除正式库重建后再启动一次'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM __DST__.sn_user WHERE role = 'admin');

-- 2b. 正式库还没投入使用：没有规则、号、导入、生成、交付、转移、台账，没有系统管理员之外的账户。
--     复制会先清掉正式库这些表，已投入使用的正式库不能这样迁移
SELECT '2b', CONCAT('正式库 ', x.t, ' 已有 ', x.n, ' 行')
FROM (SELECT 'sn_rule' AS t, COUNT(*) AS n FROM __DST__.sn_rule
      UNION ALL SELECT 'sn_pi_rule', COUNT(*) FROM __DST__.sn_pi_rule
      UNION ALL SELECT 'sn_bill_rule', COUNT(*) FROM __DST__.sn_bill_rule
      UNION ALL SELECT 'sn_prefix_counter', COUNT(*) FROM __DST__.sn_prefix_counter
      UNION ALL SELECT 'sn_item', COUNT(*) FROM __DST__.sn_item
      UNION ALL SELECT 'sn_item_deleted', COUNT(*) FROM __DST__.sn_item_deleted
      UNION ALL SELECT 'sn_registry', COUNT(*) FROM __DST__.sn_registry
      UNION ALL SELECT 'sn_import_item', COUNT(*) FROM __DST__.sn_import_item
      UNION ALL SELECT 'sn_gen_job', COUNT(*) FROM __DST__.sn_gen_job
      UNION ALL SELECT 'sn_delivery_batch', COUNT(*) FROM __DST__.sn_delivery_batch
      UNION ALL SELECT 'sn_bill_transfer', COUNT(*) FROM __DST__.sn_bill_transfer
      UNION ALL SELECT 'sn_transfer', COUNT(*) FROM __DST__.sn_transfer
      UNION ALL SELECT 'sn_bill_ledger', COUNT(*) FROM __DST__.sn_bill_ledger
      UNION ALL SELECT 'sn_user（系统管理员之外）', COUNT(*) FROM __DST__.sn_user WHERE role <> 'admin') x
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
