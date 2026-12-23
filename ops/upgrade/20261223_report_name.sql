-- 2026-12-23 报告命名排号重建（运维手册 5.8）：已有的库上线合并后的 V1 之前执行一次。
-- 只重建 rpt_rn_report、rpt_rn_seq 两张表（按当前 V1，加月、日等字段），已有名称、流水号全部保留；
-- 下拉选项 rpt_rn_option 与其他表不动。最后把 flyway_schema_history 里 V1 的校验和改成当前的。
-- 执行前先停后端、备份。出错即停，可重复执行。
--   sudo mysql <库名> < 本文件
SET NAMES utf8mb4;

-- 检查：库里的 V1 须是合并前或合并后的这一版，否则在这里报错停下（Subquery returns more than 1 row），什么都不改
SET @v1 := (SELECT COUNT(*) FROM flyway_schema_history
            WHERE version = '1' AND success = 1 AND (checksum IS NULL OR checksum IN (-2057861353, 2010649692)));
SET @ok := IF(@v1 = 1, 1, (SELECT 1 UNION ALL SELECT 2));

DROP TABLE IF EXISTS rpt_rn_report_new, rpt_rn_seq_new, rpt_rn_report_old, rpt_rn_seq_old;

CREATE TABLE rpt_rn_seq_new (
  location      VARCHAR(16)   NOT NULL COMMENT '工厂位置',
  year_no       SMALLINT      NOT NULL COMMENT '年（4 位；名称里有周、没有月日时为 ISO 周所属的年）',
  month_no      TINYINT       NOT NULL DEFAULT 0 COMMENT '月（0 为不按月计数）',
  week_no       TINYINT       NOT NULL COMMENT '周（ISO 周 1～53）',
  day_no        TINYINT       NOT NULL DEFAULT 0 COMMENT '日（0 为不按日计数）',
  last_no       INT           NOT NULL DEFAULT 0 COMMENT '已排到的最大流水号',
  updated_at    DATETIME      NOT NULL,
  PRIMARY KEY (location, year_no, month_no, week_no, day_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='报告命名排号：流水号计数器（行锁对象）';

CREATE TABLE rpt_rn_report_new (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  report_name   VARCHAR(64)   NOT NULL COMMENT '电子档测试报告名称，默认为 位置-文件类型-模式-周-年-流水号',
  factory_code  VARCHAR(64)   NOT NULL COMMENT '组织（生产组织编码，取登录账户的授权组织）',
  factory_name  VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '组织名称（登记时的快照）',
  location      VARCHAR(16)   NOT NULL COMMENT '工厂位置',
  file_type     VARCHAR(16)   NOT NULL COMMENT '产品文件类型（固定 ENT）',
  mode_type     VARCHAR(16)   NOT NULL COMMENT '模式类型',
  year_no       SMALLINT      NOT NULL COMMENT '年（4 位；名称里取后 2 位）',
  month_no      TINYINT       NOT NULL DEFAULT 0 COMMENT '月（0 为名称里没有月）',
  week_no       TINYINT       NOT NULL COMMENT '周（ISO 周，按组织时区的当天计算）',
  day_no        TINYINT       NOT NULL DEFAULT 0 COMMENT '日（0 为名称里没有日）',
  serial_no     INT           NOT NULL COMMENT '流水号（位置 + 年 + 月 + 周 + 日内从 1 起）',
  parts         JSON          NULL COMMENT '名称各段的顺序与自定义内容；空为 2026-12-23 之前的固定顺序',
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
  UNIQUE KEY uk_rpt_rn_serial (location, year_no, month_no, week_no, day_no, serial_no),
  UNIQUE KEY uk_rpt_rn_idem (idem_key),
  KEY ix_rpt_rn_week (year_no, week_no, location),
  KEY ix_rpt_rn_factory (factory_code, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='报告命名排号：报告名称';

-- 旧表没有月、日字段时取 0、各段顺序取空（原来的固定格式）；已有的（重复执行、或执行过原 V2、V3）原样带过来
SET @has := (SELECT COUNT(*) FROM information_schema.columns
             WHERE table_schema = DATABASE() AND table_name = 'rpt_rn_seq' AND column_name = 'month_no');
SET @sql := CONCAT(
  'INSERT INTO rpt_rn_seq_new(location, year_no, week_no, last_no, updated_at, month_no, day_no) ',
  'SELECT location, year_no, week_no, last_no, updated_at, ', IF(@has = 1, 'month_no, day_no', '0, 0'), ' FROM rpt_rn_seq');
PREPARE s FROM @sql;
EXECUTE s;
DEALLOCATE PREPARE s;

SET @has := (SELECT COUNT(*) FROM information_schema.columns
             WHERE table_schema = DATABASE() AND table_name = 'rpt_rn_report' AND column_name = 'month_no');
SET @cols := 'id, report_name, factory_code, factory_name, location, file_type, mode_type, year_no, week_no, serial_no, status, idem_key, created_by, created_name, created_at, voided_by, voided_name, voided_at';
SET @sql := CONCAT(
  'INSERT INTO rpt_rn_report_new(', @cols, ', month_no, day_no, parts) ',
  'SELECT ', @cols, IF(@has = 1, ', month_no, day_no, parts', ', 0, 0, NULL'), ' FROM rpt_rn_report ORDER BY id');
PREPARE s FROM @sql;
EXECUTE s;
DEALLOCATE PREPARE s;

-- 核对：新旧两张表行数相同才换表，否则在这里报错停下，原表不动
SET @same := (SELECT COUNT(*) FROM rpt_rn_report) = (SELECT COUNT(*) FROM rpt_rn_report_new)
         AND (SELECT COUNT(*) FROM rpt_rn_seq) = (SELECT COUNT(*) FROM rpt_rn_seq_new);
SET @ok := IF(@same = 1, 1, (SELECT 1 UNION ALL SELECT 2));

RENAME TABLE rpt_rn_report TO rpt_rn_report_old, rpt_rn_report_new TO rpt_rn_report,
             rpt_rn_seq TO rpt_rn_seq_old, rpt_rn_seq_new TO rpt_rn_seq;
DROP TABLE rpt_rn_report_old, rpt_rn_seq_old;

UPDATE flyway_schema_history SET checksum = 2010649692 WHERE version = '1' AND type = 'SQL';
DELETE FROM flyway_schema_history
WHERE script IN ('V2__report_name_parts.sql', 'V3__report_name_seq_month_day.sql');

SELECT '完成' AS result, (SELECT COUNT(*) FROM rpt_rn_report) AS report_names,
       (SELECT COUNT(*) FROM rpt_rn_seq) AS serial_counters;
