-- 运维手册 4.3.2 第 5 步：正式库现状（go_live.sh accounts verify 显示，供人工核对）。
SET NAMES utf8mb4;
-- 4a. 正式库账户与授权组织（MES 接口账户看 mes_factory；mes_ip 是测试环境的白名单，MES 正式地址不同时在「用户」页改）
SELECT p.emp_no, p.name, p.role, p.status, p.factory_code AS mes_factory,
       GROUP_CONCAT(uf.factory_code ORDER BY uf.factory_code) AS factories,
       IF(p.role = 'mes', p.secret_sealed <> '', NULL) AS key_viewable, IF(p.role = 'mes', p.ip_whitelist, NULL) AS mes_ip
FROM __DST__.sn_user p LEFT JOIN __DST__.sn_user_factory uf ON uf.user_id = p.id
GROUP BY p.id ORDER BY p.role, p.emp_no;

-- 4d. MES 对接配置（mes_enabled 应全为 0；has_credential 为 0 且认证方式不是 NONE 的要重填凭证）
SELECT factory_code, factory_name, mes_enabled, mes_url, mes_auth_type, mes_credential <> '' AS has_credential,
       mes_gzip, batch_size, push_timeout_sec, push_concurrency, tz_offset_min, cfg_status
FROM __DST__.sn_factory ORDER BY factory_code;
