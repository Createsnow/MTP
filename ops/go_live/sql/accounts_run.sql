-- 运维手册 4.3.2 第 4 步：账户与 MES 对接配置从测试库同步到正式库（go_live.sh accounts run 调用）。
-- 一个事务：中途出错整体回滚，库不改。可重复执行：正式库已有的同工号跳过、已配过 MES 的组织不覆盖。
-- __SAME_SECRET__：正式、测试环境 .env 的 SN_SECRET 相同为 1，不同为 0（脚本参数 --same-secret）。
SET NAMES utf8mb4;
SET @same_secret = __SAME_SECRET__;
START TRANSACTION;

-- 3a. 账户：管理员、普通操作员、审计员、MES 接口账户（工号、密码 / 密钥原样）
INSERT INTO __DST__.sn_user (emp_no, name, role, factory_code, status, password_hash, secret_sealed,
                             must_change_pwd, lang, pwd_changed_at, auth_failures, locked_until, ip_whitelist,
                             created_by, created_at, updated_at)
SELECT t.emp_no, t.name, t.role, IF(t.role = 'mes', t.factory_code, NULL), t.status, t.password_hash,
       IF(t.role = 'mes' AND @same_secret = 1, t.secret_sealed, ''), t.must_change_pwd, t.lang,
       UTC_TIMESTAMP(), 0, NULL, IF(t.role = 'mes', t.ip_whitelist, ''),
       t.created_by, t.created_at, UTC_TIMESTAMP()
FROM __SRC__.sn_user t
WHERE t.status = 'ACTIVE' AND t.role IN ('manager', 'operator', 'auditor', 'mes')
  AND (t.role <> 'mes' OR EXISTS (SELECT 1 FROM __DST__.sn_factory f
                                  WHERE f.factory_code = t.factory_code AND f.enabled = 1))
  AND NOT EXISTS (SELECT 1 FROM __DST__.sn_user p WHERE p.emp_no = t.emp_no);

-- 3b. 授权组织（管理员、普通操作员、审计员；MES 接口账户的组织已在 3a 带上）
INSERT INTO __DST__.sn_user_factory (user_id, factory_code)
SELECT p.id, f.factory_code
FROM __SRC__.sn_user t
JOIN __SRC__.sn_user_factory f ON f.user_id = t.id
JOIN __DST__.sn_user p ON p.emp_no = t.emp_no AND p.password_hash = t.password_hash
WHERE p.role IN ('manager', 'operator', 'auditor')
  AND NOT EXISTS (SELECT 1 FROM __DST__.sn_user_factory x WHERE x.user_id = p.id AND x.factory_code = f.factory_code);

-- 3c. MES 对接配置：只带到正式库还没配过的组织；「对接 MES」一律关闭、须重新连接测试
UPDATE __DST__.sn_factory p
JOIN __SRC__.sn_factory t ON t.factory_code = p.factory_code
SET p.mes_url = t.mes_url, p.mes_auth_type = t.mes_auth_type,
    p.mes_credential = IF(@same_secret = 1, t.mes_credential, ''),
    p.mes_gzip = t.mes_gzip, p.batch_size = t.batch_size, p.push_timeout_sec = t.push_timeout_sec,
    p.push_concurrency = t.push_concurrency, p.tz_offset_min = t.tz_offset_min,
    p.mes_enabled = 0, p.cfg_status = 'UNCONFIGURED', p.cfg_tested = '', p.cfg_message = '', p.cfg_checked_at = NULL,
    p.updated_at = UTC_TIMESTAMP()
WHERE t.mes_url <> '' AND p.mes_url = '' AND p.cfg_checked_at IS NULL;

-- 3d. 不对接 MES 的组织只带时区（正式库还是默认 UTC+8 的才改）
UPDATE __DST__.sn_factory p
JOIN __SRC__.sn_factory t ON t.factory_code = p.factory_code
SET p.tz_offset_min = t.tz_offset_min, p.updated_at = UTC_TIMESTAMP()
WHERE t.mes_url = '' AND p.tz_offset_min = 480 AND t.tz_offset_min <> 480;

-- 3e. 批次号当天序号：正式库接着测试库编，同一天不与 MES 已收过的批次号重复
INSERT INTO __DST__.sn_seq (name, val)
SELECT t.name, t.val FROM __SRC__.sn_seq t WHERE t.name REGEXP '^(PS|PL|XO)-'
ON DUPLICATE KEY UPDATE val = GREATEST(__DST__.sn_seq.val, t.val);

COMMIT;
