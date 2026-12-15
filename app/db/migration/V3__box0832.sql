-- =====================================================================
-- V3（2026-12-15）模块 report：登记管理 · 0832箱号登记（多订单 PI 箱号台账）。
-- 客户 0832 的每张订单 PI 各自从 1 起编箱号，只在本 PI 内连续：新批次起始箱号 = 本 PI 当前最大箱号 + 1，
-- 结束箱号 = 起始 + 箱数 - 1。只能作废最新一批（号段回收，下一批从它的起始箱号重新起号）；已结单的 PI 只读。
-- 与号池、MES 接口无关（不读写 sn_item 等 SN 表，不改 MES 报文）；所有页面账户都可查看和登记，不按授权组织过滤。
-- 增量迁移：只新建两张空表，不改 V1、V2 的任何表、不动已有数据（V1、V2 已冻结，见运维手册 10.3）。
-- =====================================================================

-- 订单 PI：一张 PI 一行；max_box_no 是本 PI 当前最大箱号，生成、作废时在事务里先锁这一行（SELECT ... FOR UPDATE），
-- 同一 PI 的生成串行、不同 PI 互不阻塞
CREATE TABLE rpt_box_pi (
  pi_no          VARCHAR(32)   NOT NULL COMMENT '订单 PI（如 0832-2534）',
  customer_code  VARCHAR(16)   NOT NULL COMMENT '客户（0832）',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1 进行中（可追加批次）/ 0 已结单（台账只读）',
  max_box_no     INT           NOT NULL DEFAULT 0 COMMENT '当前最大箱号 = 有效批次的箱数合计（行锁对象）',
  batch_count    INT           NOT NULL DEFAULT 0 COMMENT '有效批次数',
  last_fill_date DATE          NULL COMMENT '有效批次里最晚的填写时间',
  created_by     VARCHAR(32)   NOT NULL COMMENT '创建人工号',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '创建人姓名',
  created_at     DATETIME      NOT NULL,
  updated_by     VARCHAR(32)   NULL COMMENT '最后修改人工号（生成、作废、结单、恢复）',
  updated_name   VARCHAR(64)   NULL,
  updated_at     DATETIME      NULL,
  PRIMARY KEY (pi_no),
  KEY ix_rpt_box_pi_customer (customer_code, pi_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='0832箱号登记：订单 PI';

-- 批次：每次「生成箱号」一行。作废只标 status = 0（不删行，留作追溯），同时把 live_batch / live_start 置空：
-- 唯一键只管有效批次，同一 PI 内有效批次的批次序号、起始箱号都不会重复（程序算错时数据库最后把关），
-- 作废后下一批可沿用同一批次序号与起始箱号。idem_key 由页面每次提交生成：重复提交（连点、网络重试）返回原批次
CREATE TABLE rpt_box_batch (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  pi_no          VARCHAR(32)   NOT NULL COMMENT '订单 PI（rpt_box_pi.pi_no）',
  batch_no       INT           NOT NULL COMMENT 'PI 内批次序号 1..n',
  site_code      VARCHAR(16)   NOT NULL COMMENT '厂区编码（如 SZ-A5、X2-VN）',
  fill_date      DATE          NOT NULL COMMENT '填写时间（页面默认当天，可补录）',
  qty            INT           NOT NULL COMMENT '箱数（1～9999）',
  start_no       INT           NOT NULL COMMENT '起始箱号',
  end_no         INT           NOT NULL COMMENT '结束箱号（= 生成后本 PI 的累计箱号）',
  op_name        VARCHAR(32)   NOT NULL COMMENT '操作人（页面填写，默认当前登录账户的姓名）',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1 有效 / 0 已作废',
  live_batch     INT           NULL COMMENT '有效时 = batch_no，作废后为 NULL',
  live_start     INT           NULL COMMENT '有效时 = start_no，作废后为 NULL',
  idem_key       VARCHAR(64)   NOT NULL COMMENT '幂等键（页面每次提交生成）',
  created_by     VARCHAR(32)   NOT NULL COMMENT '登记账户工号',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '登记账户姓名',
  created_at     DATETIME      NOT NULL,
  voided_by      VARCHAR(32)   NULL COMMENT '作废人工号',
  voided_name    VARCHAR(64)   NULL,
  voided_at      DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rpt_box_batch_no (pi_no, live_batch),
  UNIQUE KEY uk_rpt_box_batch_start (pi_no, live_start),
  UNIQUE KEY uk_rpt_box_batch_idem (idem_key),
  KEY ix_rpt_box_batch_pi (pi_no, status, batch_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='0832箱号登记：批次';
