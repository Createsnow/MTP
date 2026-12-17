-- =====================================================================
-- V3（2026-12-17）模块 report：登记管理 · 托号登记（从《生产线装箱资料汇总》的托盘号 / 托盘尺寸 / 托盘材质 / 托盘总重整理）。
-- 与号池、MES 接口无关，所有页面账户都可查看和登记，不按授权组织过滤。
-- 托号在一张装托单（一次出货 / 一个托号组）内从起始托号起连续编号；一托装一段或多段箱号（可跨生产单、跨 PI）；
-- 托盘总重 = Σ（单箱毛重 × 箱数）+ 托盘自重，另可填实称总重。算法见 app/modules/report/services/pallet_calc.py。
-- 增量迁移：只新建三张空表，不改 V1 / V2 的任何表、不动已有数据（在用的测试库启动时自动执行，不用重建）。
-- =====================================================================

-- 装托单：托号的编号范围。增删托、调整托号时在事务里先锁这一行（FOR UPDATE），同一装托单串行、不同装托单互不阻塞
CREATE TABLE rpt_plt_group (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  group_no       VARCHAR(64)   NOT NULL COMMENT '装托单号（用户填，如 0832-2402 第1柜、0527HK-1113；不能重复）',
  customer_code  VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '客户（如 0832、0527，可空）',
  label_mode     VARCHAR(8)    NOT NULL DEFAULT 'plain' COMMENT '托号显示：plain 只写序号（15）/ total 序号/总托数（1/104）',
  start_no       INT           NOT NULL DEFAULT 1 COMMENT '起始托号（接着别处已编的托号时填，如 15）',
  plan_total     INT           NULL COMMENT '计划总托数（total 显示用；空 = 当前最大托号）',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1 进行中 / 0 已结单（只读）',
  remark         VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '备注',
  ver            INT           NOT NULL DEFAULT 0 COMMENT '版本（改设置时核对，防止两人同时修改互相覆盖）',
  created_by     VARCHAR(32)   NOT NULL COMMENT '创建人工号',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '创建人姓名',
  created_at     DATETIME      NOT NULL,
  updated_by     VARCHAR(32)   NULL COMMENT '最后修改人工号（设置、增删改托都算）',
  updated_name   VARCHAR(64)   NULL,
  updated_at     DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rpt_plt_group_no (group_no),
  KEY ix_rpt_plt_group_customer (customer_code),
  KEY ix_rpt_plt_group_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='托号登记：装托单';

-- 托：pallet_no 为装托单内的托号（唯一键是最后一道闸；调整托号时先整体挪到大号段再写回，不撞键）。
-- 托盘尺寸为装好后的整托 长*宽*高（cm）；gross_kg 为实称总重（空 = 按明细与自重计算）。
-- idem_key：批量新增（拆托、粘贴、复制）时为「页面幂等键:序号」，重复提交返回原来的托，不会多加
CREATE TABLE rpt_plt_pallet (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  group_id       BIGINT        NOT NULL COMMENT '装托单（rpt_plt_group.id）',
  pallet_no      INT           NOT NULL COMMENT '托号（装托单内连续）',
  size_text      VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '托盘尺寸 长*宽*高（cm），如 97*97*135',
  material       VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '托盘材质，如 IPPC熏蒸托盘',
  tare_kg        DECIMAL(10,3) NULL COMMENT '托盘自重（kg）',
  gross_kg       DECIMAL(10,3) NULL COMMENT '实称总重（kg）；空 = 计算总重',
  line_text      VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '包装线别，如 A栋五楼包装',
  fill_date      DATE          NULL COMMENT '记录日期',
  remark         VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '备注',
  idem_key       VARCHAR(80)   NULL COMMENT '批量新增的幂等键:序号',
  ver            INT           NOT NULL DEFAULT 0 COMMENT '版本（修改时核对）',
  created_by     VARCHAR(32)   NOT NULL COMMENT '记录人工号（登录账户）',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '记录人姓名',
  created_at     DATETIME      NOT NULL,
  updated_by     VARCHAR(32)   NULL,
  updated_name   VARCHAR(64)   NULL,
  updated_at     DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rpt_plt_pallet_no (group_id, pallet_no),
  UNIQUE KEY uk_rpt_plt_pallet_idem (idem_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='托号登记：托';

-- 托上的箱号段（一托一段或多段：混装、跨生产单 / PI）。box_count 由起止箱号算出（算不出时手填，如 1 OF 2）；
-- 明细随托整体改写（改托时先删后插），不单独留版本
CREATE TABLE rpt_plt_line (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  group_id       BIGINT        NOT NULL COMMENT '装托单（查询、导出用）',
  pallet_id      BIGINT        NOT NULL COMMENT '托（rpt_plt_pallet.id）',
  seq            INT           NOT NULL COMMENT '托内顺序 1..n',
  order_no       VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '生产单号',
  pi_no          VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '生产 PI',
  box_from       VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '起始箱号（如 01、A14）',
  box_to         VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '结束箱号（单箱为空）',
  box_count      INT           NOT NULL COMMENT '箱数',
  item_text      VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '项数（如 3、7-8）',
  qty            INT           NULL COMMENT '数量（PCS）',
  box_kg         DECIMAL(10,3) NULL COMMENT '单箱毛重（kg）',
  PRIMARY KEY (id),
  KEY ix_rpt_plt_line_pallet (pallet_id, seq),
  KEY ix_rpt_plt_line_group (group_id),
  KEY ix_rpt_plt_line_pi (pi_no),
  KEY ix_rpt_plt_line_order (order_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='托号登记：托上的箱号段';
