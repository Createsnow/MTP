-- 运维手册 4.5.2 第 6 步：登记表（SN号登记）从测试库同步到正式库（go_live.sh registers run 调用）。
-- 5 张表整行原样复制（id、创建 / 修改人与时间、版本都不变），提交记录、后退 / 前进、发布版本、回滚照常可用。
-- 复制在一个事务里，中途出错整体回滚；提交后把各表的自增值对齐测试库（ALTER 不能放在事务里），
-- 删掉的行 id 不会被正式库的新行占用（提交记录按 id 恢复行）。
SET NAMES utf8mb4;
SET SESSION information_schema_stats_expiry = 0;
START TRANSACTION;

-- 3a. 登记行、新增列
INSERT INTO __DST__.rpt_register SELECT * FROM __SRC__.rpt_register;
INSERT INTO __DST__.rpt_register_col SELECT * FROM __SRC__.rpt_register_col;
-- 3b. 提交记录、改动明细、发布版本
INSERT INTO __DST__.rpt_register_commit SELECT * FROM __SRC__.rpt_register_commit;
INSERT INTO __DST__.rpt_register_change SELECT * FROM __SRC__.rpt_register_change;
INSERT INTO __DST__.rpt_register_release SELECT * FROM __SRC__.rpt_register_release;

COMMIT;

-- 3c. 自增值对齐测试库（取测试库自增值与正式库现有最大 id + 1 的大者）
SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'rpt_register'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.rpt_register)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.rpt_register AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'rpt_register_col'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.rpt_register_col)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.rpt_register_col AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'rpt_register_commit'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.rpt_register_commit)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.rpt_register_commit AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'rpt_register_change'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.rpt_register_change)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.rpt_register_change AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SELECT GREATEST(IFNULL((SELECT auto_increment FROM information_schema.tables
                        WHERE table_schema = '__SRC__' AND table_name = 'rpt_register_release'), 1),
                (SELECT IFNULL(MAX(id), 0) + 1 FROM __DST__.rpt_register_release)) INTO @ai;
SET @s = CONCAT('ALTER TABLE __DST__.rpt_register_release AUTO_INCREMENT = ', @ai);
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;
