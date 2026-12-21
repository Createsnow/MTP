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
-- 号的状态：各状态枚数，to_push_new 为待推送且还没进批次的号；只用于与测试环境核对（带过去的号只为防重，不用推送）
SELECT status, delivery_mode, COUNT(*) AS qty,
       SUM(status = 'TO_PUSH' AND delivery_batch_no IS NULL) AS to_push_new,
       SUM(origin = 'IMPORT') AS imported
FROM __DST__.sn_item
GROUP BY status, delivery_mode
ORDER BY status, delivery_mode;
