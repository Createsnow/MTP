-- 运维手册 4.3 第 7 步：正式库现状（go_live.sh verify 显示，供人工核对）。
SET NAMES utf8mb4;
-- 账户：各角色启用 / 停用的个数（用测试环境的工号、密码登录）
SELECT role, status, COUNT(*) AS users FROM __DST__.sn_user GROUP BY role, status ORDER BY role, status;
-- 生产组织与 MES 对接配置（与测试环境相同）
SELECT factory_code, factory_name, enabled, mes_enabled, mes_url, mes_auth_type, cfg_status
FROM __DST__.sn_factory ORDER BY factory_code;
-- 号池：各状态枚数；规则前缀数
SELECT status, COUNT(*) AS qty, SUM(origin = 'IMPORT') AS imported FROM __DST__.sn_item GROUP BY status ORDER BY status;
SELECT (SELECT COUNT(*) FROM __DST__.sn_rule) AS rules, (SELECT COUNT(*) FROM __DST__.sn_prefix_counter) AS prefixes,
       (SELECT COUNT(*) FROM __DST__.sn_item_deleted) AS deleted_sn;
