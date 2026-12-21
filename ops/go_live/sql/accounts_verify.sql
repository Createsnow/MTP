-- 运维手册 4.3.2 第 5 步：执行后核对（go_live.sh accounts verify 调用，run 结束时自动执行）。
-- 每条查询只在有需处理的项时返回行，第一列是检查项编号。

-- 4b. 测试库在用、但没带过来的账户
SELECT '4b', CONCAT(t.emp_no, ' ', t.name, ' (', t.role, ')：',
       CASE WHEN p.id IS NOT NULL THEN '正式库已有同工号（密码不同），未覆盖，在「用户」页核对'
            WHEN t.role = 'mes' THEN CONCAT('组织 ', IFNULL(t.factory_code, '-'), ' 在正式库不存在或未启用：同步、启用组织后再执行 run')
            ELSE '未知' END)
FROM __SRC__.sn_user t
LEFT JOIN __DST__.sn_user p ON p.emp_no = t.emp_no
WHERE t.status = 'ACTIVE' AND t.role IN ('manager', 'operator', 'auditor', 'mes')
  AND (p.id IS NULL OR p.password_hash <> t.password_hash);

-- 4c. 授权里有、正式库「生产组织」里没有的组织（该授权不生效，在「用户」页改授权）
SELECT '4c', CONCAT(p.emp_no, ' 授权的组织 ', uf.factory_code, ' 在正式库「生产组织」里没有')
FROM __DST__.sn_user_factory uf JOIN __DST__.sn_user p ON p.id = uf.user_id
LEFT JOIN __DST__.sn_factory f ON f.factory_code = uf.factory_code
WHERE f.factory_code IS NULL;
