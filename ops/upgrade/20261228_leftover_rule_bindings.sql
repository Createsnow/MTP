-- 2026-12-28 删号后号删光自动解除规则登记（PRD 2026-12-28 变更第 7 条）：列出上线前已删光号、登记还留着的规则登记，
-- 供业务核对。只读，不改任何数据；核对确认后再另行清理。
--   sudo mysql <库名> < 本文件
-- 列出的条件（与删号时自动解除同一口径，第一、第二 SN 各按自己的号）：
--   单据规则：单据自己生成的号（含已转出的）现在一枚都没有，删号存档里有它生成的号；
--   PI 默认规则：本 PI 沿用它的单据（没有单据规则的单据）现在都没有自己生成的号，其中有单据的号删过。
-- 登记时间晚于最后一次删号的（号删光后重新选的规则、还没生成）不列。
SET NAMES utf8mb4;

WITH
-- 删号存档里各单据生成的号最后一次删除的时间（第一 SN / 第二 SN）
del1 AS (
  SELECT gen_bill_no bill_no, MAX(deleted_at) last_at FROM sn_item_deleted
  WHERE seq_prefix IS NOT NULL AND seq_prefix <> '' GROUP BY gen_bill_no
),
del2 AS (
  SELECT d.gen_bill_no bill_no, MAX(x.deleted_at) last_at FROM sn_item_sub_deleted x
  JOIN sn_item_deleted d ON d.id = x.item_id
  WHERE x.seq_prefix <> '' GROUP BY d.gen_bill_no
),
-- 各 PI 的单据：快照里的，加上已离开快照、台账记在这张 PI 下的
pb AS (
  SELECT DISTINCT pi pi_no, bill_no FROM sn_prd_mo
  UNION
  SELECT l.pi, l.bill_no FROM sn_bill_ledger l WHERE NOT EXISTS (SELECT 1 FROM sn_prd_mo m WHERE m.bill_no = l.bill_no)
),
bill1 AS (
  SELECT 1 slot, '单据规则' kind, b.pi_no, b.bill_no, b.prefix, b.rule_id, b.bound_at, d.last_at
  FROM sn_bill_rule b JOIN del1 d ON d.bill_no = b.bill_no
  WHERE b.bound_at < d.last_at
    AND NOT EXISTS (SELECT 1 FROM sn_item i WHERE i.gen_bill_no = b.bill_no AND i.origin = 'GEN')
),
bill2 AS (
  SELECT 2 slot, '单据规则' kind, b.pi_no, b.bill_no, b.prefix, b.rule_id, b.bound_at, d.last_at
  FROM sn_bill_rule2 b JOIN del2 d ON d.bill_no = b.bill_no
  WHERE b.bound_at < d.last_at
    AND NOT EXISTS (SELECT 1 FROM sn_item i JOIN sn_item_sub s ON s.item_id = i.id
                    WHERE i.gen_bill_no = b.bill_no AND i.origin = 'GEN' AND s.seq_prefix <> '')
),
pi1 AS (
  SELECT p.pi_no, p.prefix, p.rule_id, p.bound_at, MAX(d.last_at) last_at
  FROM sn_pi_rule p
  JOIN pb ON pb.pi_no = p.pi_no
  JOIN del1 d ON d.bill_no = pb.bill_no
  WHERE NOT EXISTS (SELECT 1 FROM sn_bill_rule b WHERE b.bill_no = pb.bill_no)
  GROUP BY p.pi_no, p.prefix, p.rule_id, p.bound_at
),
pi2 AS (
  SELECT p.pi_no, p.prefix, p.rule_id, p.bound_at, MAX(d.last_at) last_at
  FROM sn_pi_rule2 p
  JOIN pb ON pb.pi_no = p.pi_no
  JOIN del2 d ON d.bill_no = pb.bill_no
  WHERE NOT EXISTS (SELECT 1 FROM sn_bill_rule2 b WHERE b.bill_no = pb.bill_no)
  GROUP BY p.pi_no, p.prefix, p.rule_id, p.bound_at
),
all_rows AS (
  SELECT * FROM bill1
  UNION ALL
  SELECT * FROM bill2
  UNION ALL
  SELECT 1, 'PI 默认规则', p.pi_no, NULL, p.prefix, p.rule_id, p.bound_at, p.last_at FROM pi1 p
  WHERE p.bound_at < p.last_at
    AND NOT EXISTS (SELECT 1 FROM pb JOIN sn_item i ON i.gen_bill_no = pb.bill_no AND i.origin = 'GEN'
                    WHERE pb.pi_no = p.pi_no
                      AND NOT EXISTS (SELECT 1 FROM sn_bill_rule b WHERE b.bill_no = pb.bill_no))
  UNION ALL
  SELECT 2, 'PI 默认规则', p.pi_no, NULL, p.prefix, p.rule_id, p.bound_at, p.last_at FROM pi2 p
  WHERE p.bound_at < p.last_at
    AND NOT EXISTS (SELECT 1 FROM pb JOIN sn_item i ON i.gen_bill_no = pb.bill_no AND i.origin = 'GEN'
                    JOIN sn_item_sub s ON s.item_id = i.id AND s.seq_prefix <> ''
                    WHERE pb.pi_no = p.pi_no
                      AND NOT EXISTS (SELECT 1 FROM sn_bill_rule2 b WHERE b.bill_no = pb.bill_no))
)
SELECT CASE x.slot WHEN 2 THEN '第二 SN' ELSE '第一 SN' END AS sn_slot, x.kind AS reg_kind, x.pi_no, x.bill_no,
       x.prefix, x.rule_id, r.rule_code, x.bound_at, x.last_at AS last_deleted_at
FROM all_rows x LEFT JOIN sn_rule r ON r.id = x.rule_id
ORDER BY x.pi_no, x.slot, x.bill_no;
