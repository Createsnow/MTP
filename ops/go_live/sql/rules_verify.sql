-- 运维手册 3.5.3 第 4 步：执行后核对（go_live.sh rules verify 调用，run 结束时自动执行；正式库出号前再执行一次，
-- 确认测试库没有再出号）。每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 核对通过。

-- 4a. 带过去的行数：测试库、正式库相等（sn_line_void_rule 正式库原来就有的以正式库为准，不比）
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
      UNION ALL SELECT '物料行已用额度',
        (SELECT COALESCE(SUM(own_generated), 0) FROM __SRC__.sn_line_count)
        + (SELECT COUNT(*) FROM __SRC__.sn_import_item WHERE deleted_at IS NULL OR deleted_away = 1),
        (SELECT COALESCE(SUM(own_generated), 0) FROM __DST__.sn_line_count)) x
WHERE x.test <> x.prod;

-- 4b. 水位不低于测试库用过的最大流水、前缀最大号不低于水位（有行：测试库在 run 之后又出过号，或带漏了）
SELECT '4b', CONCAT('前缀 ', u.prefix, '：测试库最大流水 ', MAX(u.top), '，正式库水位 ', IFNULL(f.floor_seq_dec, '无'),
                    '，前缀最大号 ', IFNULL(c.last_seq_dec, '无'))
FROM (SELECT prefix, last_seq_dec AS top FROM __SRC__.sn_prefix_counter
      UNION ALL
      SELECT seq_prefix, MAX(seq_dec) FROM __SRC__.sn_item WHERE seq_prefix <> '' GROUP BY seq_prefix
      UNION ALL
      SELECT seq_prefix, MAX(seq_dec) FROM __SRC__.sn_item_sub WHERE seq_prefix <> '' GROUP BY seq_prefix) u
LEFT JOIN __DST__.sn_prefix_floor f ON f.prefix = u.prefix
LEFT JOIN __DST__.sn_prefix_counter c ON c.prefix = u.prefix
GROUP BY u.prefix, f.floor_seq_dec, c.last_seq_dec
HAVING MAX(u.top) > 0 AND (f.floor_seq_dec IS NULL OR f.floor_seq_dec < MAX(u.top) OR c.last_seq_dec < f.floor_seq_dec);

-- 4c. 测试库导入的号（含第二 SN）以带过去的前缀开头（正式库不知道这些号，见运维手册 3.5.5「导入过的号」手工提水位）
SELECT '4c', CONCAT('前缀 ', f.prefix, '（水位 ', f.floor_seq_dec, '）：测试库导入过 ', i.sn,
                    IFNULL(CONCAT('，按导入格式的流水 ', i.seq_dec), ''))
FROM __DST__.sn_prefix_floor f
JOIN __SRC__.sn_import_item i ON LEFT(i.sn, CHAR_LENGTH(f.prefix)) = f.prefix
WHERE i.deleted_at IS NULL
UNION ALL
SELECT '4c', CONCAT('前缀 ', f.prefix, '（水位 ', f.floor_seq_dec, '）：测试库导入过第二 SN ', s.sn2)
FROM __DST__.sn_prefix_floor f
JOIN __SRC__.sn_item_sub s ON s.seq_prefix = '' AND LEFT(s.sn2, CHAR_LENGTH(f.prefix)) = f.prefix;

-- 4d. 前缀历史用量：测试库现存的、按规则生成的号的枚数与正式库记下的相等
SELECT '4d', CONCAT('前缀历史用量：测试库 ', x.test, ' 枚，正式库记了 ', x.prod, ' 枚')
FROM (SELECT (SELECT COUNT(*) FROM __SRC__.sn_item WHERE seq_prefix <> '')
           + (SELECT COUNT(*) FROM __SRC__.sn_item_sub WHERE seq_prefix <> '') AS test,
             (SELECT COALESCE(SUM(qty), 0) FROM __DST__.sn_prefix_floor_usage) AS prod) x
WHERE x.test <> x.prod;
