-- SN 导入 · SN2十进制流水号（模块 sn，2026-12-29）：导入模板新增选填列「SN2十进制流水号」，填了的按导入记录逐枚记在这里。
-- 只记录（入口），不参与编号、不推送 MES（MES 报文不变）；没填的不写。导入记录不物理删除，这里的行随之保留。
-- 只加一张新表：旧版本不读它，照常运行。
CREATE TABLE sn_import_item_sub (
  import_item_id BIGINT NOT NULL COMMENT '导入记录 id（sn_import_item.id）',
  seq2_dec       BIGINT NOT NULL COMMENT 'SN2十进制流水号（导入时填的；非负整数，最大为 36 进制 12 位流水）',
  PRIMARY KEY (import_item_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='SN 导入：SN2十进制流水号，只记录';
