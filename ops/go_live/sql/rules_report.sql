-- 运维手册 4.4.3 第 7 步：正式库现状（go_live.sh rules verify 显示，供人工核对）。
SET NAMES utf8mb4;
-- 带过去的前缀：水位、前缀最大号、测试库的 PI 数与枚数（规则库页面「使用的 PI」按这些显示）
SELECT f.prefix, f.floor_seq_dec AS floor_seq, c.last_seq_dec AS prefix_top,
       COUNT(DISTINCT u.pi_no) AS pis, COALESCE(SUM(u.qty), 0) AS carried_qty
FROM __DST__.sn_prefix_floor f
LEFT JOIN __DST__.sn_prefix_counter c ON c.prefix = f.prefix
LEFT JOIN __DST__.sn_prefix_floor_usage u ON u.prefix = f.prefix
GROUP BY f.prefix, f.floor_seq_dec, c.last_seq_dec
ORDER BY f.prefix;
