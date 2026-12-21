-- 运维手册 4.4.3 第 7 步：正式库现状（go_live.sh sn verify 显示，供人工核对）。
SET NAMES utf8mb4;
-- 各前缀：最大号、第一 SN / 第二 SN 枚数、涉及的 PI 数（规则库页面按这些显示）
SELECT c.prefix, c.last_seq_dec AS prefix_top,
       (SELECT COUNT(*) FROM __DST__.sn_item i WHERE i.seq_prefix = c.prefix) AS sn1_qty,
       (SELECT COUNT(*) FROM __DST__.sn_item_sub s WHERE s.seq_prefix = c.prefix) AS sn2_qty,
       (SELECT COUNT(DISTINCT i.seq_pi_no) FROM __DST__.sn_item i WHERE i.seq_prefix = c.prefix)
     + (SELECT COUNT(DISTINCT s.seq_pi_no) FROM __DST__.sn_item_sub s WHERE s.seq_prefix = c.prefix) AS pis
FROM __DST__.sn_prefix_counter c
ORDER BY c.prefix;
-- 号的状态：测试库各状态枚数与带过去的枚数（只带已分配的号，带过去的号只为防重）；没带的（待分配、已推送）在正式库按删过处理
SELECT t.status, COUNT(*) AS test_qty, SUM(p.id IS NOT NULL) AS moved, SUM(t.origin = 'IMPORT') AS imported
FROM __SRC__.sn_item t
LEFT JOIN __DST__.sn_item p ON p.id = t.id
GROUP BY t.status
ORDER BY t.status;
