-- 运维手册 4.5.2 第 7 步：正式库现状（go_live.sh registers verify 显示，供人工核对）。
SET NAMES utf8mb4;
-- 4c. 各表行数：测试库与正式库应相同
SELECT 'rpt_register' AS table_name, (SELECT COUNT(*) FROM __SRC__.rpt_register) AS src_rows,
       (SELECT COUNT(*) FROM __DST__.rpt_register) AS dst_rows
UNION ALL SELECT 'rpt_register_col', (SELECT COUNT(*) FROM __SRC__.rpt_register_col),
       (SELECT COUNT(*) FROM __DST__.rpt_register_col)
UNION ALL SELECT 'rpt_register_commit', (SELECT COUNT(*) FROM __SRC__.rpt_register_commit),
       (SELECT COUNT(*) FROM __DST__.rpt_register_commit)
UNION ALL SELECT 'rpt_register_change', (SELECT COUNT(*) FROM __SRC__.rpt_register_change),
       (SELECT COUNT(*) FROM __DST__.rpt_register_change)
UNION ALL SELECT 'rpt_register_release', (SELECT COUNT(*) FROM __SRC__.rpt_register_release),
       (SELECT COUNT(*) FROM __DST__.rpt_register_release);

-- 4d. 登记行用到、正式库「生产组织」里没有的组织编码（只影响按组织筛选与显示名称，不影响数据）
SELECT r.factory_code, COUNT(*) AS rows_
FROM __DST__.rpt_register r
LEFT JOIN __DST__.sn_factory f ON f.factory_code = r.factory_code
WHERE r.factory_code IS NOT NULL AND r.factory_code <> '' AND f.factory_code IS NULL
GROUP BY r.factory_code ORDER BY r.factory_code;
