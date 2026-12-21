-- 运维手册 4.4.3 第 7 步：执行后核对（go_live.sh sn verify 调用，run 结束时自动执行；正式库出号前再执行一次，
-- 确认测试库没有再出号）。每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 核对通过。

-- 4a. 带过去的行数与测试库相同。号池、第二 SN 只比已分配给组织的号（已分配、待推送、已推送），唯一登记 = 这些号的第一 SN + 第二 SN；
--     sn_line_void_rule 正式库原来就有的以正式库为准，删号存档、单据汇总不带，都不比
SELECT '4a', CONCAT(x.t, '：测试库 ', x.test, ' 行，正式库 ', x.prod, ' 行')
FROM (SELECT 'sn_rule' AS t, (SELECT COUNT(*) FROM __SRC__.sn_rule) AS test, (SELECT COUNT(*) FROM __DST__.sn_rule) AS prod
      UNION ALL SELECT 'sn_rule_version', (SELECT COUNT(*) FROM __SRC__.sn_rule_version), (SELECT COUNT(*) FROM __DST__.sn_rule_version)
      UNION ALL SELECT 'sn_pi_rule', (SELECT COUNT(*) FROM __SRC__.sn_pi_rule), (SELECT COUNT(*) FROM __DST__.sn_pi_rule)
      UNION ALL SELECT 'sn_bill_rule', (SELECT COUNT(*) FROM __SRC__.sn_bill_rule), (SELECT COUNT(*) FROM __DST__.sn_bill_rule)
      UNION ALL SELECT 'sn_pi_dual', (SELECT COUNT(*) FROM __SRC__.sn_pi_dual), (SELECT COUNT(*) FROM __DST__.sn_pi_dual)
      UNION ALL SELECT 'sn_pi_rule2', (SELECT COUNT(*) FROM __SRC__.sn_pi_rule2), (SELECT COUNT(*) FROM __DST__.sn_pi_rule2)
      UNION ALL SELECT 'sn_bill_rule2', (SELECT COUNT(*) FROM __SRC__.sn_bill_rule2), (SELECT COUNT(*) FROM __DST__.sn_bill_rule2)
      UNION ALL SELECT 'sn_prefix_counter', (SELECT COUNT(*) FROM __SRC__.sn_prefix_counter), (SELECT COUNT(*) FROM __DST__.sn_prefix_counter)
      UNION ALL SELECT 'sn_prefix_role', (SELECT COUNT(*) FROM __SRC__.sn_prefix_role), (SELECT COUNT(*) FROM __DST__.sn_prefix_role)
      UNION ALL SELECT 'sn_line_fill', (SELECT COUNT(*) FROM __SRC__.sn_line_fill), (SELECT COUNT(*) FROM __DST__.sn_line_fill)
      UNION ALL SELECT 'sn_item（已分配给组织）', (SELECT COUNT(*) FROM __SRC__.sn_item WHERE status IN ('ALLOCATED', 'TO_PUSH', 'PUSHED')), (SELECT COUNT(*) FROM __DST__.sn_item)
      UNION ALL SELECT 'sn_item_sub（已分配给组织）', (SELECT COUNT(*) FROM __SRC__.sn_item_sub s JOIN __SRC__.sn_item i ON i.id = s.item_id AND i.status IN ('ALLOCATED', 'TO_PUSH', 'PUSHED')),
                       (SELECT COUNT(*) FROM __DST__.sn_item_sub)
      UNION ALL SELECT 'sn_registry', (SELECT COUNT(*) FROM __DST__.sn_item) + (SELECT COUNT(*) FROM __DST__.sn_item_sub), (SELECT COUNT(*) FROM __DST__.sn_registry)
      UNION ALL SELECT 'sn_import_item', (SELECT COUNT(*) FROM __SRC__.sn_import_item), (SELECT COUNT(*) FROM __DST__.sn_import_item)
      UNION ALL SELECT 'sn_line_count', (SELECT COUNT(*) FROM __SRC__.sn_line_count), (SELECT COUNT(*) FROM __DST__.sn_line_count)
      UNION ALL SELECT 'sn_pi_counter', (SELECT COUNT(*) FROM __SRC__.sn_pi_counter), (SELECT COUNT(*) FROM __DST__.sn_pi_counter)
      UNION ALL SELECT 'sn_bill_ledger', (SELECT COUNT(*) FROM __SRC__.sn_bill_ledger), (SELECT COUNT(*) FROM __DST__.sn_bill_ledger)
      UNION ALL SELECT 'sn_bill_ledger_line', (SELECT COUNT(*) FROM __SRC__.sn_bill_ledger_line), (SELECT COUNT(*) FROM __DST__.sn_bill_ledger_line)) x
WHERE x.test <> x.prod;

-- 4b. 各前缀的最大号两边相同（有行：测试库在 run 之后又出过号或删过号）
SELECT '4b', CONCAT('前缀 ', IFNULL(t.prefix, p.prefix), '：测试库最大号 ', IFNULL(t.last_seq_dec, '无'),
                    '，正式库 ', IFNULL(p.last_seq_dec, '无'))
FROM __SRC__.sn_prefix_counter t
LEFT JOIN __DST__.sn_prefix_counter p ON p.prefix = t.prefix
WHERE p.prefix IS NULL OR p.last_seq_dec <> t.last_seq_dec;

-- 4c. 测试库已分配给组织的号都在正式库、状态与挂靠相同；正式库没有测试库里已是待分配或已删的号（有行：测试库在 run 之后又分配、
--     推送、转移、删过号）。暂停交付不比：正式库启动后金蝶同步可能按订单变化标记暂停
SELECT '4c', CONCAT('测试库与正式库不同的号 ', COUNT(*), ' 枚，如 ', MIN(x.sn))
FROM (SELECT t.sn
      FROM __SRC__.sn_item t
      LEFT JOIN __DST__.sn_item p ON p.id = t.id
      WHERE t.status IN ('ALLOCATED', 'TO_PUSH', 'PUSHED')
        AND (p.id IS NULL OR NOT (p.sn <=> t.sn AND p.status <=> t.status AND p.rev <=> t.rev AND p.pi_no <=> t.pi_no
                                  AND p.bill_no <=> t.bill_no AND p.bill_seq <=> t.bill_seq
                                  AND p.factory_code <=> t.factory_code AND p.mes_holder <=> t.mes_holder
                                  AND p.delivery_batch_no <=> t.delivery_batch_no))
      UNION ALL
      SELECT p.sn
      FROM __DST__.sn_item p
      LEFT JOIN __SRC__.sn_item t ON t.id = p.id AND t.status IN ('ALLOCATED', 'TO_PUSH', 'PUSHED')
      WHERE t.id IS NULL) x
HAVING COUNT(*) > 0;

-- 4d. 正式库号池、SN 导入、规则、规则版本的自增值不低于测试库（新号、新规则不占用测试期用过的 id；run 的自增值一步出错时也报这项）
SET SESSION information_schema_stats_expiry = 0;
SELECT '4d', CONCAT(p.table_name, ' 自增值 ', IFNULL(p.auto_increment, 1), ' 低于测试库的 ', t.auto_increment,
                    '：按运维手册 4.4.4 改自增值')
FROM information_schema.tables t
JOIN information_schema.tables p ON p.table_schema = '__DST__' AND p.table_name = t.table_name
WHERE t.table_schema = '__SRC__' AND t.table_name IN ('sn_item', 'sn_import_item', 'sn_rule', 'sn_rule_version')
  AND IFNULL(p.auto_increment, 1) < IFNULL(t.auto_increment, 1);

-- 4e. 正式库批次号当天序号不低于测试库（有行：测试库在 run 之后又建过批次，或 run 没执行完）。正式库自己建批次后
--     比测试库大属正常，不报
SELECT '4e', CONCAT('批次号序号 ', t.name, '：测试库 ', t.val, '，正式库 ', IFNULL(p.val, '无'), '：按运维手册 4.4.4 对齐')
FROM __SRC__.sn_seq t
LEFT JOIN __DST__.sn_seq p ON p.name = t.name
WHERE t.name REGEXP '^(PS|PL|XO)-' AND (p.name IS NULL OR p.val < t.val);
