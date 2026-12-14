-- =====================================================================
-- V2（2026-12-14）前缀历史水位：正式库从空库上线，只从测试库带规则、不带号（运维手册 7.2）。
-- 带过来的每个前缀记下测试库当时的前缀最大流水（水位）：水位及以下的流水视为已用（号在测试库，没有带过来），
-- 正式库永远不会再编出这些号——
--   生成接在 max(前缀最大号, 水位) 之后（rules.prefix_last）；
--   不算空号段，手动起止号也取不到（generate.gap_segments）；
--   删号退回前缀最大号时不低于水位（deletion）；
--   有水位的前缀视为「有号」（rules._live）：规则不能删、进制 / 流水位数 / 字符表锁定、与它互为开头的前缀照常拦下。
-- 本系统只读这张表：只由运维手册 7.2 的 SQL 写入，只增不删。没有记录的前缀与原来完全相同（测试库没有记录）。
-- 同一脚本另建 sn_prefix_floor_usage（前缀历史用量，2026-12-14 并入 V2）：7.2 带规则时同时记下测试库各 PI 在各前缀
-- 占用的流水（最小、最大流水与对应 SN、枚数）与 PI 最大号，只给「SN 规则库」前缀详情显示用（号没带过来，不记下来时
-- 带过去的前缀只剩规则，PI 的流水范围、枚数、开始 SN 都是空的）；不参与防重。
-- 增量迁移：只新建两张空表，不改 V1 的任何表、不动已有数据（V1 已随正式库冻结，见运维手册 10.3）。
-- =====================================================================
CREATE TABLE sn_prefix_floor (
  prefix         VARCHAR(64)  NOT NULL COMMENT '规则前缀（第一 SN 或第二 SN；带识别码的为完整号段前缀，与 sn_prefix_counter 相同）',
  floor_seq_dec  BIGINT       NOT NULL COMMENT '水位：带过来时测试库的前缀最大流水（十进制）；水位及以下的流水视为已用',
  src_db         VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '从哪个库带来（如 sn_test）',
  created_by     VARCHAR(32)  NOT NULL,
  created_at     DATETIME     NOT NULL,
  PRIMARY KEY (prefix)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='前缀历史水位（上线时从测试库带来，只增不删）';

CREATE TABLE sn_prefix_floor_usage (
  prefix           VARCHAR(64)  NOT NULL COMMENT '规则前缀（号池的 seq_prefix；带识别码的为完整号段前缀）',
  slot             TINYINT      NOT NULL COMMENT '1 = 第一 SN（测试库 sn_item）/ 2 = 第二 SN（测试库 sn_item_sub）',
  pi_no            VARCHAR(64)  NOT NULL COMMENT '流水归属 PI（号池的 seq_pi_no，含已转出的号）',
  rule_version_id  BIGINT       NOT NULL COMMENT '号挂的规则版本（与带过来的 sn_rule_version.id 相同）',
  qty              BIGINT       NOT NULL COMMENT '测试库现存的号的枚数',
  min_seq_dec      BIGINT       NOT NULL COMMENT '最小十进制流水',
  max_seq_dec      BIGINT       NOT NULL COMMENT '最大十进制流水',
  min_sn           VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '最小流水的号（第一 SN 或第二 SN）',
  max_sn           VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '最大流水的号',
  pi_top_seq       BIGINT       NOT NULL DEFAULT 0 COMMENT '测试库这张 PI 自己生成到的最大流水（sn_pi_counter.last_seq_dec）',
  src_db           VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '从哪个库带来（如 sn_test）',
  created_by       VARCHAR(32)  NOT NULL,
  created_at       DATETIME     NOT NULL,
  PRIMARY KEY (prefix, slot, pi_no, rule_version_id),
  KEY ix_prefix_floor_usage_pi (pi_no, rule_version_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='前缀历史用量（上线时从测试库带来，只用于显示，只增不删）';
