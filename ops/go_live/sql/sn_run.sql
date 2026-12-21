-- 运维手册 4.4.3 第 6 步：规则与已分配给组织的号从测试库带到正式库（go_live.sh sn run 调用）。
-- 一个事务：中途出错整体回滚，库不改。自增值对齐在事务提交后单独执行（sn_run_post.sql，ALTER 会隐式提交）。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。
-- 号池只带已分配给组织的号：已分配（ALLOCATED，组织不对接 MES）、待推送（TO_PUSH）、已推送（PUSHED）；
-- 待分配（PENDING_ALLOC）的号不带，在正式库按删过处理（计数、导入额度同删号，不留删号存档；前缀最大号不退回）。删号存档、单据汇总（正式库启动时按号池重建）、交付批次、推送任务、转移单、
-- 订单变更提醒、生成任务、操作日志、订单快照（金蝶同步）、登记管理都不带（运维手册 4.4.2）。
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

-- 3b. 号池：只带已分配给组织的号（id 不变）；第二 SN 随号带；全公司 SN 唯一登记按带过去的号重建
INSERT INTO __DST__.sn_item     SELECT * FROM __SRC__.sn_item WHERE status IN ('ALLOCATED', 'TO_PUSH', 'PUSHED');
INSERT INTO __DST__.sn_item_sub SELECT s.* FROM __SRC__.sn_item_sub s
                                JOIN __SRC__.sn_item i ON i.id = s.item_id AND i.status IN ('ALLOCATED', 'TO_PUSH', 'PUSHED');
INSERT INTO __DST__.sn_registry (sn, kind) SELECT sn, 1 FROM __DST__.sn_item;
INSERT INTO __DST__.sn_registry (sn, kind) SELECT sn2, 2 FROM __DST__.sn_item_sub;

-- 3c. SN 导入记录：整表带（导入的号推送时流水号等从这里取，号池的 seq_dec 即记录 id；已删除的记录仍占导入时物料行的额度）。
--     没带过去的导入的号，记录同删号标为已删除：已不在导入时的物料行（转到别的单据或别的行）的另标 deleted_away，额度不退回
INSERT INTO __DST__.sn_import_item SELECT * FROM __SRC__.sn_import_item;
UPDATE __DST__.sn_import_item im
JOIN __SRC__.sn_item i ON i.origin = 'IMPORT' AND i.seq_pi_no = '' AND i.seq_dec = im.id
SET im.deleted_by = 'go_live', im.deleted_at = UTC_TIMESTAMP(),
    im.deleted_away = IF(i.bill_no <> im.bill_no OR im.cur_bill_seq <> im.bill_seq, 1, im.deleted_away)
WHERE i.status NOT IN ('ALLOCATED', 'TO_PUSH', 'PUSHED') AND im.deleted_at IS NULL;

-- 3d. 计数与台账：物料行已生成 / 已分配 / 本单生成数（可生成按它算）、PI 生成统计、已出号单据台账（金蝶同步按它
--     不论日期同步这些单据、检测反审核 / 删除 / 数量下调）原样带，再按删号的规则扣掉没带过去的生成的号：
--     号现在挂的物料行减已生成、已分配；还在出生行（生成单据、生成序号）上的号退额度（本单生成数减），转走的不退；
--     流水归属 PI 的生成枚数减。前缀最大号、PI 的最大流水不退回
INSERT INTO __DST__.sn_line_count       SELECT * FROM __SRC__.sn_line_count;
INSERT INTO __DST__.sn_pi_counter       SELECT * FROM __SRC__.sn_pi_counter;
INSERT INTO __DST__.sn_bill_ledger      SELECT * FROM __SRC__.sn_bill_ledger;
INSERT INTO __DST__.sn_bill_ledger_line SELECT * FROM __SRC__.sn_bill_ledger_line;
UPDATE __DST__.sn_line_count c
JOIN (SELECT bill_no, bill_seq, COUNT(*) n, SUM(status <> 'PENDING_ALLOC') a,
             SUM(bill_no = gen_bill_no AND bill_seq = gen_bill_seq) own
      FROM __SRC__.sn_item WHERE status NOT IN ('ALLOCATED', 'TO_PUSH', 'PUSHED') AND origin = 'GEN'
      GROUP BY bill_no, bill_seq) d ON d.bill_no = c.bill_no AND d.bill_seq = c.seq
SET c.gen_count = GREATEST(c.gen_count - d.n, 0), c.alloc_count = GREATEST(c.alloc_count - d.a, 0),
    c.own_generated = GREATEST(c.own_generated - d.own, 0), c.updated_at = UTC_TIMESTAMP();
UPDATE __DST__.sn_pi_counter p
JOIN (SELECT seq_pi_no, COUNT(*) n FROM __SRC__.sn_item WHERE status NOT IN ('ALLOCATED', 'TO_PUSH', 'PUSHED') AND origin = 'GEN'
      GROUP BY seq_pi_no) d ON d.seq_pi_no = p.pi_no
SET p.generated_qty = GREATEST(p.generated_qty - d.n, 0), p.updated_at = UTC_TIMESTAMP();

-- 3e. 批次号当天序号：再对齐一次（4.3 带过，之后到停机前测试环境可能又建过批次）。号上记着测试期的批次号，
--     正式库当天的序号落后会建出同名批次，按批次号取号（接口 ⑤）就会带出测试期已交付的号。取两边较大的
INSERT INTO __DST__.sn_seq (name, val)
SELECT t.name, t.val FROM __SRC__.sn_seq t WHERE t.name REGEXP '^(PS|PL|XO)-'
ON DUPLICATE KEY UPDATE val = GREATEST(__DST__.sn_seq.val, t.val);

COMMIT;
