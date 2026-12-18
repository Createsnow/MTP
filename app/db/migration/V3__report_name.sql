-- =====================================================================
-- V3（2026-12-18）登记管理 · 报告命名排号（模块 report）：给电子档测试报告排名称，
-- 名称 = 工厂位置-产品文件类型-模式类型-周-年-周流水号（如 AD-ENT-SM-51-26-1）。
-- 周流水号按「工厂位置 + 年 + 周」各自从 1 起、系统自增（每周从 1 开始）；名称不可重复。
-- 与号池、MES 接口无关：不读写 SN 的表。
-- 增量迁移：只新建三张表并写入默认下拉选项，不改 V1、V2 的任何表、不动已有数据
-- （在用的测试库启动时自动执行，不用重建；运维手册 6.3 的重建工具会保留 rpt_ 表的数据）。
-- =====================================================================

-- 下拉选项：工厂位置（location，可自定义，如 AD / 81 / 82）、模式类型（mode，如 SM / MM）。
-- 只增不删：停用后不再出现在新增的下拉里，已登记的记录与筛选不受影响
CREATE TABLE rpt_rn_option (
  kind          VARCHAR(16)   NOT NULL COMMENT 'location 工厂位置 / mode 模式类型',
  code          VARCHAR(16)   NOT NULL COMMENT '选项值（大写字母、数字，写进报告名称）',
  enabled       TINYINT       NOT NULL DEFAULT 1 COMMENT '1 启用（新增时可选）/ 0 停用',
  sort_no       INT           NOT NULL DEFAULT 0 COMMENT '下拉顺序（小的在前）',
  created_by    VARCHAR(32)   NOT NULL,
  created_at    DATETIME      NOT NULL,
  updated_by    VARCHAR(32)   NULL,
  updated_at    DATETIME      NULL,
  PRIMARY KEY (kind, code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='报告命名排号：下拉选项';

-- 周流水号计数器：每个「工厂位置 + 年 + 周」一行，last_no 是已排到的最大流水号。
-- 排号时在事务里先锁这一行（FOR UPDATE）：同一位置同一周串行，不同位置 / 不同周互不阻塞
CREATE TABLE rpt_rn_seq (
  location      VARCHAR(16)   NOT NULL COMMENT '工厂位置',
  year_no       SMALLINT      NOT NULL COMMENT '年（ISO 周所属的年，4 位）',
  week_no       TINYINT       NOT NULL COMMENT '周（ISO 周 1～53）',
  last_no       INT           NOT NULL DEFAULT 0 COMMENT '已排到的最大周流水号',
  updated_at    DATETIME      NOT NULL,
  PRIMARY KEY (location, year_no, week_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='报告命名排号：周流水号计数器（行锁对象）';

-- 报告名称：每次「新增」一行。作废只标 status = 0（不删行），名称与流水号不回收、不再使用（名称不可重复）。
-- 唯一键：名称；位置 + 年 + 周 + 流水号（程序算错时数据库最后把关）；幂等键（重复提交返回原记录）
CREATE TABLE rpt_rn_report (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  report_name   VARCHAR(64)   NOT NULL COMMENT '电子档测试报告名称：位置-文件类型-模式-周-年-流水号',
  factory_code  VARCHAR(64)   NOT NULL COMMENT '组织（生产组织编码，取登录账户的授权组织）',
  factory_name  VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '组织名称（登记时的快照）',
  location      VARCHAR(16)   NOT NULL COMMENT '工厂位置',
  file_type     VARCHAR(16)   NOT NULL COMMENT '产品文件类型（固定 ENT）',
  mode_type     VARCHAR(16)   NOT NULL COMMENT '模式类型',
  year_no       SMALLINT      NOT NULL COMMENT '年（4 位；名称里取后 2 位）',
  week_no       TINYINT       NOT NULL COMMENT '周（ISO 周，按组织时区的当天计算）',
  serial_no     INT           NOT NULL COMMENT '周流水号（位置 + 年 + 周内从 1 起）',
  status        TINYINT       NOT NULL DEFAULT 1 COMMENT '1 有效 / 0 已作废',
  idem_key      VARCHAR(64)   NOT NULL COMMENT '幂等键（页面每次提交生成）',
  created_by    VARCHAR(32)   NOT NULL COMMENT '创建人工号（登录账户）',
  created_name  VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '创建人姓名',
  created_at    DATETIME      NOT NULL,
  voided_by     VARCHAR(32)   NULL,
  voided_name   VARCHAR(64)   NULL,
  voided_at     DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rpt_rn_name (report_name),
  UNIQUE KEY uk_rpt_rn_serial (location, year_no, week_no, serial_no),
  UNIQUE KEY uk_rpt_rn_idem (idem_key),
  KEY ix_rpt_rn_week (year_no, week_no, location),
  KEY ix_rpt_rn_factory (factory_code, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='报告命名排号：报告名称';

INSERT INTO rpt_rn_option(kind, code, enabled, sort_no, created_by, created_at) VALUES
  ('location', 'AD', 1, 1, 'system', UTC_TIMESTAMP()),
  ('location', '81', 1, 2, 'system', UTC_TIMESTAMP()),
  ('location', '82', 1, 3, 'system', UTC_TIMESTAMP()),
  ('mode', 'SM', 1, 1, 'system', UTC_TIMESTAMP()),
  ('mode', 'MM', 1, 2, 'system', UTC_TIMESTAMP());
