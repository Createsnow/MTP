-- 运维手册 3.5.3 第 3 步：规则、前缀水位、前缀历史用量、物料行已用额度从测试库同步到正式库，号不带
-- （go_live.sh rules run 调用）。一个事务：中途出错整体回滚，库不改。
-- __SRC__ / __DST__ 由脚本换成测试库、正式库的库名。
SET NAMES utf8mb4;
START TRANSACTION;

-- 3a. 规则、PI / 单据选的规则、双 SN 的 PI、前缀最大号与用途、物料行补填与失效条件：原样带过去
INSERT IGNORE INTO __DST__.sn_rule           SELECT * FROM __SRC__.sn_rule;
INSERT IGNORE INTO __DST__.sn_rule_version   SELECT * FROM __SRC__.sn_rule_version;
INSERT IGNORE INTO __DST__.sn_pi_rule        SELECT * FROM __SRC__.sn_pi_rule;
INSERT IGNORE INTO __DST__.sn_bill_rule      SELECT * FROM __SRC__.sn_bill_rule;
INSERT IGNORE INTO __DST__.sn_pi_dual        SELECT * FROM __SRC__.sn_pi_dual;
INSERT IGNORE INTO __DST__.sn_pi_rule2       SELECT * FROM __SRC__.sn_pi_rule2;
INSERT IGNORE INTO __DST__.sn_bill_rule2     SELECT * FROM __SRC__.sn_bill_rule2;
INSERT IGNORE INTO __DST__.sn_prefix_counter SELECT * FROM __SRC__.sn_prefix_counter;
INSERT IGNORE INTO __DST__.sn_prefix_role    SELECT * FROM __SRC__.sn_prefix_role;
INSERT IGNORE INTO __DST__.sn_line_fill      SELECT * FROM __SRC__.sn_line_fill;
INSERT IGNORE INTO __DST__.sn_line_void_rule SELECT * FROM __SRC__.sn_line_void_rule;

-- 3b. 前缀历史水位 = 测试库这个前缀用过的最大流水（前缀最大号与现存第一 SN、第二 SN 的最大流水取大）
INSERT INTO __DST__.sn_prefix_floor (prefix, floor_seq_dec, src_db, created_by, created_at)
SELECT x.prefix, x.top, '__SRC__', 'ops-7.2', UTC_TIMESTAMP()
FROM (SELECT u.prefix, MAX(u.top) AS top
      FROM (SELECT prefix, last_seq_dec AS top FROM __SRC__.sn_prefix_counter
            UNION ALL
            SELECT seq_prefix, MAX(seq_dec) FROM __SRC__.sn_item WHERE seq_prefix <> '' GROUP BY seq_prefix
            UNION ALL
            SELECT seq_prefix, MAX(seq_dec) FROM __SRC__.sn_item_sub WHERE seq_prefix <> '' GROUP BY seq_prefix) u
      GROUP BY u.prefix) x
WHERE x.top > 0
ON DUPLICATE KEY UPDATE floor_seq_dec = GREATEST(__DST__.sn_prefix_floor.floor_seq_dec, x.top);
-- 前缀最大号不低于水位
UPDATE __DST__.sn_prefix_counter c JOIN __DST__.sn_prefix_floor f ON f.prefix = c.prefix
SET c.last_seq_dec = f.floor_seq_dec, c.updated_at = UTC_TIMESTAMP()
WHERE c.last_seq_dec < f.floor_seq_dec;

-- 3c. 物料行已用的额度：测试环境出过号、导入过号的物料行，在正式库只能生成剩下的，不会整行再出一遍
INSERT IGNORE INTO __DST__.sn_line_count (bill_no, seq, material_code, own_generated, gen_count, alloc_count, updated_at)
SELECT u.bill_no, u.seq, COALESCE(MAX(u.gen_material), MAX(u.imp_material)), SUM(u.n), 0, 0, UTC_TIMESTAMP()
FROM (SELECT bill_no, seq, material_code AS gen_material, NULL AS imp_material, own_generated AS n
      FROM __SRC__.sn_line_count WHERE own_generated > 0
      UNION ALL
      SELECT bill_no, bill_seq, NULL, material_code, COUNT(*)
      FROM __SRC__.sn_import_item WHERE deleted_at IS NULL OR deleted_away = 1
      GROUP BY bill_no, bill_seq, material_code) u
GROUP BY u.bill_no, u.seq;

-- 3d. 前缀历史用量（只给「SN 规则库」显示，不参与防重）：测试库各 PI 在各前缀上现存的号——最小、最大流水与对应 SN、
--     枚数，以及这张 PI 自己生成到的最大流水。号没带过来，不记下来时规则库里这些前缀的 PI 流水范围、枚数都是空的。
--     测试库号多时要扫一遍号池（几百万枚约一两分钟）。
INSERT INTO __DST__.sn_prefix_floor_usage
  (prefix, slot, pi_no, rule_version_id, qty, min_seq_dec, max_seq_dec, min_sn, max_sn, pi_top_seq, src_db, created_by, created_at)
SELECT x.prefix, x.slot, x.pi_no, x.vid, x.n, x.lo, x.hi, x.lo_sn, x.hi_sn, x.top, '__SRC__', 'ops-7.2', UTC_TIMESTAMP()
FROM (SELECT g.seq_prefix AS prefix, 1 AS slot, g.seq_pi_no AS pi_no, g.rule_version_id AS vid, g.n, g.lo, g.hi,
             a.sn AS lo_sn, b.sn AS hi_sn, COALESCE(c.last_seq_dec, 0) AS top
      FROM (SELECT seq_prefix, seq_pi_no, rule_version_id, COUNT(*) n, MIN(seq_dec) lo, MAX(seq_dec) hi
            FROM __SRC__.sn_item WHERE seq_prefix <> '' GROUP BY seq_prefix, seq_pi_no, rule_version_id) g
      JOIN __SRC__.sn_item a ON a.seq_prefix = g.seq_prefix AND a.seq_dec = g.lo
      JOIN __SRC__.sn_item b ON b.seq_prefix = g.seq_prefix AND b.seq_dec = g.hi
      LEFT JOIN __SRC__.sn_pi_counter c ON c.pi_no = g.seq_pi_no
      UNION ALL
      SELECT g.seq_prefix, 2, g.seq_pi_no, g.rule_version_id, g.n, g.lo, g.hi, a.sn2, b.sn2, COALESCE(c.last_seq_dec, 0)
      FROM (SELECT seq_prefix, seq_pi_no, rule_version_id, COUNT(*) n, MIN(seq_dec) lo, MAX(seq_dec) hi
            FROM __SRC__.sn_item_sub WHERE seq_prefix <> '' GROUP BY seq_prefix, seq_pi_no, rule_version_id) g
      JOIN __SRC__.sn_item_sub a ON a.seq_prefix = g.seq_prefix AND a.seq_dec = g.lo
      JOIN __SRC__.sn_item_sub b ON b.seq_prefix = g.seq_prefix AND b.seq_dec = g.hi
      LEFT JOIN __SRC__.sn_pi_counter c ON c.pi_no = g.seq_pi_no) x
ON DUPLICATE KEY UPDATE qty = x.n, min_seq_dec = x.lo, max_seq_dec = x.hi, min_sn = x.lo_sn, max_sn = x.hi_sn,
  pi_top_seq = x.top, src_db = '__SRC__', created_by = 'ops-7.2', created_at = UTC_TIMESTAMP();

COMMIT;
