-- 运维手册 3.4.2 第 2 步：执行前检查（go_live.sh accounts check 调用）。
-- 每条查询只在有问题时返回行，第一列是检查项编号；全部没有行 = 检查通过。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。

-- 2. 两个库要带的表结构相同（字段、类型）
SELECT '2', CONCAT('__SRC__ 有、__DST__ 没有或类型不同：', t.table_name, '.', t.column_name, ' ', t.column_type)
FROM information_schema.columns t
LEFT JOIN information_schema.columns p
  ON p.table_schema = '__DST__' AND p.table_name = t.table_name AND p.column_name = t.column_name
WHERE t.table_schema = '__SRC__' AND t.table_name IN ('sn_user', 'sn_user_factory', 'sn_factory', 'sn_seq')
  AND (p.column_name IS NULL OR p.column_type <> t.column_type)
UNION ALL
SELECT '2', CONCAT('__DST__ 有、__SRC__ 没有：', p.table_name, '.', p.column_name, ' ', p.column_type)
FROM information_schema.columns p
LEFT JOIN information_schema.columns t
  ON t.table_schema = '__SRC__' AND t.table_name = p.table_name AND t.column_name = p.column_name
WHERE p.table_schema = '__DST__' AND p.table_name IN ('sn_user', 'sn_user_factory', 'sn_factory', 'sn_seq')
  AND t.column_name IS NULL;

-- P1. 正式库已启动过一次（有系统管理员）：先复制账户再启动，正式库就不会建系统管理员
SELECT 'P1', '正式库没有系统管理员：先用 DB_NAME=__DST__ 启动一次后端（日志有 bootstrap_admin）'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM __DST__.sn_user WHERE role = 'admin');

-- P2. 正式库已从金蝶同步生产组织：MES 接口账户绑定的组织不存在时这个账户不带
SELECT 'P2', '正式库没有生产组织：先在「生产组织」页从金蝶同步'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM __DST__.sn_factory);
