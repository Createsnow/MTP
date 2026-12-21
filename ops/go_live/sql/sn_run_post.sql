-- 运维手册 4.4.3 第 6 步：sn_run.sql 的事务提交后，对齐号池、SN 导入、规则与规则版本的自增值（go_live.sh sn run 接着调用）。
-- ALTER 会隐式提交，不能放进事务；这里出错时数据已提交、自增值没改，verify 报 [4d]，按运维手册 4.4.4 处理。
-- 4. 自增值对齐：
--    号池 id 不复用——删号存档按原号池 id 存，新号占了删过的 id 再删会主键冲突；导入的号在号池里的流水即导入记录 id。
--    规则、规则版本 id 不复用——测试期删过的规则，删号存档里还记着它的版本 id，正式库新建的版本不能再占这个 id。
--    取测试库的自增值、两边现有最大 id + 1 中最大的（information_schema 的自增值可能是缓存，先关掉缓存）
SET SESSION information_schema_stats_expiry = 0;
SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'sn_item'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.sn_item),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.sn_item_deleted),
                (SELECT IFNULL(MAX(item_id), 0) + 1 FROM __DST__.sn_item_sub_deleted)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.sn_item AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'sn_import_item'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.sn_import_item)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.sn_import_item AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'sn_rule'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.sn_rule)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.sn_rule AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'sn_rule_version'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.sn_rule_version),
                (SELECT IFNULL(MAX(rule_version_id), 0) + 1 FROM __DST__.sn_item_deleted),
                (SELECT IFNULL(MAX(rule_version_id), 0) + 1 FROM __DST__.sn_item_sub_deleted)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.sn_rule_version AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;
