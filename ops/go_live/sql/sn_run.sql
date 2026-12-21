-- 运维手册 4.4.3 第 6 步：规则与号池从测试库原样带到正式库（go_live.sh sn run 调用）。
-- 第 3 步在一个事务里：中途出错整体回滚，库不改。第 4 步（自增值）在事务提交后执行。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。
-- 只带规则与号池（及与号池拆不开的表）；交付批次、推送任务、转移单、订单变更提醒、生成任务、操作日志、
-- 订单快照（金蝶同步）、登记管理都不带（运维手册 4.4.2）。
SET NAMES utf8mb4;
START TRANSACTION;

-- 3a. 规则：规则与版本、PI / 单据选的规则、双 SN 的 PI、前缀最大号与用途、物料行补填；失效条件正式库原有的保留
INSERT INTO __DST__.sn_rule              SELECT * FROM __SRC__.sn_rule;
INSERT INTO __DST__.sn_rule_version      SELECT * FROM __SRC__.sn_rule_version;
INSERT INTO __DST__.sn_pi_rule           SELECT * FROM __SRC__.sn_pi_rule;
INSERT INTO __DST__.sn_bill_rule         SELECT * FROM __SRC__.sn_bill_rule;
INSERT INTO __DST__.sn_pi_dual           SELECT * FROM __SRC__.sn_pi_dual;
INSERT INTO __DST__.sn_pi_rule2          SELECT * FROM __SRC__.sn_pi_rule2;
INSERT INTO __DST__.sn_bill_rule2        SELECT * FROM __SRC__.sn_bill_rule2;
INSERT INTO __DST__.sn_prefix_counter    SELECT * FROM __SRC__.sn_prefix_counter;
INSERT INTO __DST__.sn_prefix_role       SELECT * FROM __SRC__.sn_prefix_role;
INSERT INTO __DST__.sn_line_fill         SELECT * FROM __SRC__.sn_line_fill;
INSERT IGNORE INTO __DST__.sn_line_void_rule SELECT * FROM __SRC__.sn_line_void_rule;

-- 3b. 号池：第一 SN、第二 SN、全公司 SN 唯一登记、SN 导入记录（导入的号推送时流水号等从这里取）
INSERT INTO __DST__.sn_item             SELECT * FROM __SRC__.sn_item;
INSERT INTO __DST__.sn_item_sub         SELECT * FROM __SRC__.sn_item_sub;
INSERT INTO __DST__.sn_registry         SELECT * FROM __SRC__.sn_registry;
INSERT INTO __DST__.sn_import_item      SELECT * FROM __SRC__.sn_import_item;

-- 3c. 删号存档：重新生成删过的 SN 时 rev 接着存档里最大的加 1（号可能已交付 MES，rev 回到 1 会被 MES 当旧数据跳过）；
--     删过号的物料行不挡后面的附件项次
INSERT INTO __DST__.sn_item_deleted     SELECT * FROM __SRC__.sn_item_deleted;
INSERT INTO __DST__.sn_item_sub_deleted SELECT * FROM __SRC__.sn_item_sub_deleted;

-- 3d. 计数与台账：物料行已生成 / 已分配 / 本单生成数（可生成按它算）、PI 生成统计、单据汇总、
--     已出号单据台账（金蝶同步按它不论日期同步这些单据、检测反审核 / 删除 / 数量下调）
INSERT INTO __DST__.sn_line_count       SELECT * FROM __SRC__.sn_line_count;
INSERT INTO __DST__.sn_pi_counter       SELECT * FROM __SRC__.sn_pi_counter;
INSERT INTO __DST__.sn_bill_stat        SELECT * FROM __SRC__.sn_bill_stat;
INSERT INTO __DST__.sn_bill_stat_dirty  SELECT * FROM __SRC__.sn_bill_stat_dirty;
INSERT INTO __DST__.sn_bill_ledger      SELECT * FROM __SRC__.sn_bill_ledger;
INSERT INTO __DST__.sn_bill_ledger_line SELECT * FROM __SRC__.sn_bill_ledger_line;

COMMIT;

-- 4. 自增值对齐（ALTER 会隐式提交，放在事务之后）：
--    号池 id 不复用——删号存档按原号池 id 存，新号占了删过的 id 再删会主键冲突；导入的号在号池里的流水即导入记录 id。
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
