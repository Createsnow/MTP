-- V2 增量：只加新表，旧版本不读它们，照常运行。
-- 2026-12-30 重建（加 sn_line_sn2_off）：已执行过旧 V2 的库按《运维手册》5.4.1「重建 V2」上线。

-- SN 导入 · SN2十进制流水号（模块 sn，2026-12-29）：导入模板新增选填列「SN2十进制流水号」，填了的按导入记录逐枚记在这里。
-- 只记录（入口），不参与编号、不推送 MES（MES 报文不变）；没填的不写。导入记录不物理删除，这里的行随之保留。
CREATE TABLE sn_import_item_sub (
  import_item_id BIGINT NOT NULL COMMENT '导入记录 id（sn_import_item.id）',
  seq2_dec       BIGINT NOT NULL COMMENT 'SN2十进制流水号（导入时填的；非负整数，最大为 36 进制 12 位流水）',
  PRIMARY KEY (import_item_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='SN 导入：SN2十进制流水号，只记录';

-- 物料行不生成 SN2（模块 sn，2026-12-30）：双 SN 的 PI 在生成页按物料行设「不生成 SN2」，只记不生成的行（没有记录 = 生成）。
-- 物料行有号时不能改；PI 开、关双 SN 时清掉本 PI 各单据的设置。
CREATE TABLE sn_line_sn2_off (
  bill_no  VARCHAR(64) NOT NULL,
  seq      INT         NOT NULL COMMENT 'ERP行号',
  set_by   VARCHAR(32) NOT NULL,
  set_at   DATETIME    NOT NULL,
  PRIMARY KEY (bill_no, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='物料行不生成 SN2（双 SN 的 PI）';
