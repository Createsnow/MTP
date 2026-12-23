-- =====================================================================
-- 多生产组织 SN 防重管控 · MySQL 8 初始表结构（需求 PRD V31）
-- 约定：utf8mb4；编码类字段（SN、PI、物料、组织、单据）用 utf8mb4_bin，区分大小写、精确比较。
-- 时间一律按 UTC 存储（DATETIME 不带时区），页面按账户时区显示。
-- sn_audit 按月 RANGE 分区（过期整月归档后 DROP PARTITION）；分区由应用启动与每日任务维护（PartitionService），
-- 初始只有兜底分区 pmax。sn_item 不分区、不归档、不删除：查重唯一键直接建在它上面。
-- 本脚本独立完整：每张表的全部字段、索引都写在各自的 CREATE TABLE 里，不用 ALTER 补加字段或索引；
-- 表结构有变时直接改本脚本并清库重建（正式上线后才新增 V2__…）。
-- =====================================================================

-- 生产组织（金蝶组织机构同步，只读）+ 本系统唯一可维护的 MES 对接配置
CREATE TABLE sn_factory (
  factory_code     VARCHAR(64)   NOT NULL COMMENT '生产组织编码（金蝶 FNumber）',
  factory_name     VARCHAR(128)  NOT NULL COMMENT '名称（只显示）',
  enabled          TINYINT(1)    NOT NULL DEFAULT 1 COMMENT '金蝶启用状态',
  mes_enabled      TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '对接 MES',
  mes_url          VARCHAR(500)  NOT NULL DEFAULT '' COMMENT 'MES 接收推送的地址',
  mes_auth_type    VARCHAR(8)    NOT NULL DEFAULT 'TOKEN' COMMENT 'TOKEN 固定令牌 + 白名单 / HMAC 签名 / NONE 无认证（不需凭证）',
  mes_credential   VARCHAR(1024) NOT NULL DEFAULT '' COMMENT '凭证（加密保存，不回显）',
  mes_gzip         TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '推送请求体 gzip 压缩（默认 0 = 原始 JSON）',
  batch_size       INT           NOT NULL DEFAULT 5000 COMMENT '单批推送枚数（也是 MES 拉取建批上限）',
  push_timeout_sec INT           NOT NULL DEFAULT 60 COMMENT '推送超时（秒）',
  push_concurrency INT           NOT NULL DEFAULT 2 COMMENT '同组织同时运行的推送任务数',
  tz_offset_min    INT           NOT NULL DEFAULT 480 COMMENT '时区（相对 UTC 的分钟数，UTC+8 = 480）',
  cfg_status       VARCHAR(16)   NOT NULL DEFAULT 'UNCONFIGURED' COMMENT 'UNCONFIGURED / OK / FAILED',
  cfg_tested       VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '最近一次连接测试通过时的配置摘要（开启对接的条件）',
  cfg_message      VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '最近一次测试或推送失败的原因',
  cfg_checked_at   DATETIME      NULL,
  created_at       DATETIME      NOT NULL,
  updated_at       DATETIME      NOT NULL,
  PRIMARY KEY (factory_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='生产组织与 MES 对接配置';

-- 账户：页面账户（admin 系统管理员（唯一）/ operator 普通操作员 / auditor 审计员）与 MES 接口账户（mes）；只停用不删除
CREATE TABLE sn_user (
  id              BIGINT        NOT NULL AUTO_INCREMENT,
  emp_no          VARCHAR(32)   NOT NULL COMMENT '工号，唯一，创建后不能改',
  name            VARCHAR(64)   NOT NULL,
  role            VARCHAR(32)   NOT NULL COMMENT 'admin 系统管理员（唯一）/ operator 普通操作员 / auditor 审计员 / mes MES 接口账户',
  factory_code    VARCHAR(64)   NULL COMMENT 'MES 接口账户的生产组织；普通操作员、审计员的授权组织见 sn_user_factory',
  status          VARCHAR(16)   NOT NULL DEFAULT 'ACTIVE' COMMENT 'ACTIVE / DISABLED',
  password_hash   VARCHAR(128)  NOT NULL COMMENT '密码；MES 接口账户为密钥',
  secret_sealed   VARCHAR(255)  NOT NULL DEFAULT '' COMMENT 'MES 接口账户密钥（加密保存，系统管理员可查看）',
  must_change_pwd TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '管理员重置后下次登录须改密',
  lang            VARCHAR(8)    NULL,
  last_login_at   DATETIME      NULL,
  pwd_changed_at  DATETIME      NULL COMMENT '改密 / 重置密钥时间：令牌版本',
  auth_failures   INT           NOT NULL DEFAULT 0 COMMENT 'MES 接口账户连续换取令牌失败次数',
  locked_until    DATETIME      NULL COMMENT 'MES 接口账户锁定到',
  ip_whitelist    VARCHAR(1000) NOT NULL DEFAULT '' COMMENT 'MES 接口账户来源地址白名单（逗号分隔，空 = 不限）',
  created_by      VARCHAR(32)   NULL,
  created_at      DATETIME      NOT NULL,
  updated_at      DATETIME      NOT NULL,
  disabled_by     VARCHAR(32)   NULL,
  disabled_at     DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_user_emp_no (emp_no),
  KEY ix_user_factory (factory_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='账户';

-- 普通操作员、审计员授权的生产组织：一个或多个，至少一个（没有授权的账户不能登录）
CREATE TABLE sn_user_factory (
  user_id       BIGINT      NOT NULL,
  factory_code  VARCHAR(64) NOT NULL,
  PRIMARY KEY (user_id, factory_code),
  KEY ix_user_factory_code (factory_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='普通操作员、审计员的授权生产组织（至少一个）';

-- 规则 + 规则版本（编码参数；每个版本归属一张 PI）
CREATE TABLE sn_rule (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  rule_code       VARCHAR(64)  NOT NULL,
  rule_name       VARCHAR(128) NOT NULL,
  prefix          VARCHAR(64)  NOT NULL COMMENT '规则前缀：一个前缀一条规则（带识别码的为前缀层文本）；各 PI 在这个前缀下的版本都挂在这条规则上',
  inc_customers   VARCHAR(2000) NULL COMMENT '识别码适用客户（,客户1,客户2, 首尾带逗号；只有带识别码的规则有值）：这组客户下的 PI 共用一套识别码递增序号',
  category_scope  VARCHAR(16)  NOT NULL DEFAULT 'NONE' COMMENT 'NONE 未分类 / CUSTOMER 客户 / PI；只用于筛选和推荐',
  category_value  VARCHAR(64)  NOT NULL DEFAULT '',
  factory_code    VARCHAR(64)  NULL COMMENT '所属生产组织；NULL = 全局规则（只有系统管理员能改、删，普通操作员只能选用）',
  current_version INT          NOT NULL DEFAULT 1,
  created_by      VARCHAR(32)  NULL,
  created_at      DATETIME     NOT NULL,
  updated_by      VARCHAR(32)  NULL,
  updated_at      DATETIME     NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_rule_code (rule_code),
  UNIQUE KEY ux_rule_one_prefix (prefix) COMMENT '一个前缀一条规则',
  KEY ix_rule_category (category_scope, category_value),
  KEY ix_rule_factory (factory_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='SN 规则';

CREATE TABLE sn_rule_version (
  id           BIGINT      NOT NULL AUTO_INCREMENT,
  rule_id      BIGINT      NOT NULL,
  version      INT         NOT NULL,
  prefix       VARCHAR(64) NOT NULL COMMENT '同一前缀下进制、流水位数、字符表相同；不同前缀不能一个是另一个的开头',
  suffix       VARCHAR(64) NOT NULL DEFAULT '',
  base         INT         NOT NULL COMMENT '10 / 16 / 32 / 36',
  seq_len      INT         NOT NULL COMMENT '流水位数',
  charset      VARCHAR(64) NOT NULL COMMENT '字符表，长度 = 进制',
  with_length  TINYINT(1)  NOT NULL DEFAULT 1 COMMENT '带米数',
  length_pad   INT         NOT NULL DEFAULT 0 COMMENT '米数补 0 位数（左侧补 0 到该位数；0 = 不补）',
  length_sep_before VARCHAR(16) NOT NULL DEFAULT '' COMMENT '米数前分隔符',
  length_sep_after  VARCHAR(16) NOT NULL DEFAULT '' COMMENT '米数后分隔符',
  with_unit    TINYINT(1)  NOT NULL DEFAULT 0 COMMENT '带单位（物料行的产品单位）',
  with_attach  TINYINT(1)  NOT NULL DEFAULT 0 COMMENT '带附件项次：前缀与流水之间写入物料行的附件项次（原样，不补 0）（同一前缀下锁定）',
  attach_head  VARCHAR(16) NOT NULL DEFAULT '' COMMENT '附件项次的前连接符（前缀与附件项次之间，可为空；同一前缀下锁定）',
  attach_tail  VARCHAR(16) NOT NULL DEFAULT '' COMMENT '附件项次的后连接符（附件项次与流水之间，可为空，为空时可能撞号；同一前缀下锁定）',
  used         TINYINT(1)  NOT NULL DEFAULT 0 COMMENT '生成过号（含之后撤销的）：再改格式必须另出一版',
  claimed_pi   VARCHAR(64) NULL COMMENT '归属 PI：首次用它生成的 PI，或换前缀另出时的 PI',
  derived_from BIGINT      NULL COMMENT '由哪一版换前缀而来',
  inc_head     VARCHAR(64) NULL COMMENT '自增数值：前缀层文本（防重前缀，如 ABC）；NULL = 不带自增数值。prefix = inc_head + 补 0 的自增值 + inc_tail',
  inc_tail     VARCHAR(64) NOT NULL DEFAULT '' COMMENT '自增数值之后、流水之前的固定字符（中间件）',
  inc_start    INT         NULL COMMENT '自增范围起始值',
  inc_end      INT         NULL COMMENT '自增范围结束值（最大 999；位数 = 结束值的位数，不足补 0；同一自增前缀下位数锁定）',
  inc_value    INT         NULL COMMENT '本版本取到的自增值（归属 PI；同一自增前缀下一个值只归一张 PI）',
  inc_customer VARCHAR(64) NULL COMMENT '取这个识别码值的 PI 的客户编码',
  inc_released TINYINT(1)  NOT NULL DEFAULT 0 COMMENT '识别码号段已释放：原 PI 的客户已移出适用客户、号段上已没有号（可给别的 PI 改选）；值仍计入已用最大值',
  created_by   VARCHAR(32) NULL,
  created_at   DATETIME    NOT NULL,
  updated_at   DATETIME    NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_rule_version (rule_id, version),
  KEY ix_rule_prefix (prefix) COMMENT '前缀不全局唯一：一个前缀只归属一张 PI，可有多个版本（应用层校验，见 rules.check_prefix）',
  KEY ix_rule_version_pi (claimed_pi),
  KEY ix_rule_inc (inc_head, inc_value),
  KEY ix_rule_inc_customer (inc_customer)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='SN 规则版本';

-- PI 默认规则（2026-11-27 起按单据选规则）：本 PI 第一次选规则时登记，勾选本 PI 全部单据再选规则时改；
-- 没有单据规则（sn_bill_rule）的单据都用它，含之后同步进来的单据。改默认规则前，沿用旧默认规则的单据先固化为单据规则。
-- 规则库规则记 rule_id（本 PI 用哪一版按规则版本的归属 PI 解析，见 rules.resolve）；自定义规则记 custom_json，
-- 生成成功后存入规则库、改记 rule_id
CREATE TABLE sn_pi_rule (
  pi_no       VARCHAR(64)  NOT NULL,
  prefix      VARCHAR(64)  NOT NULL COMMENT '本 PI 的规则前缀（排号以前缀为准，见 sn_prefix_counter）',
  rule_id     BIGINT       NULL COMMENT '规则库规则；自定义规则生成前为空',
  custom_json VARCHAR(4000) NULL COMMENT '自定义规则参数（生成前；带识别码的含适用客户及待生效的增删）',
  seq_start   BIGINT       NULL COMMENT '起始号（十进制流水）：下次生成第一个号不小于它，生成后清掉',
  bound_by    VARCHAR(32)  NOT NULL,
  bound_at    DATETIME     NOT NULL,
  PRIMARY KEY (pi_no),
  KEY ix_pi_rule_prefix (prefix),
  KEY ix_pi_rule_rule (rule_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='PI 默认规则';

-- 单据规则（2026-11-27）：生成页勾选单据后选的规则，一张单据一个；单据用的规则 = 单据规则，没有时为 PI 默认规则。
-- 物料行一律用所在单据的规则。单据有本单生成、还没删的号时前缀锁定（删号不动登记，号删光后可改选）。
-- 字段同 sn_pi_rule；pi_no 为登记时单据所属的 PI（单据在金蝶改 PI 时：没号的清掉登记，有号的保留）
CREATE TABLE sn_bill_rule (
  bill_no     VARCHAR(64)  NOT NULL,
  pi_no       VARCHAR(64)  NOT NULL COMMENT '登记时单据所属的 PI',
  prefix      VARCHAR(64)  NOT NULL COMMENT '本单据的规则前缀（排号以前缀为准，见 sn_prefix_counter）',
  rule_id     BIGINT       NULL COMMENT '规则库规则；自定义规则生成前为空',
  custom_json VARCHAR(4000) NULL COMMENT '自定义规则参数（生成前；带识别码的含适用客户及待生效的增删）',
  seq_start   BIGINT       NULL COMMENT '起始号（十进制流水）：下次生成第一个号不小于它，生成后清掉',
  bound_by    VARCHAR(32)  NOT NULL,
  bound_at    DATETIME     NOT NULL,
  PRIMARY KEY (bill_no),
  KEY ix_bill_rule_pi (pi_no),
  KEY ix_bill_rule_prefix (prefix),
  KEY ix_bill_rule_rule (rule_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='单据规则';

-- 规则前缀：排号的基准。同一前缀下各 PI 共用一套十进制流水，最大号只增不减；流水上限自动突破按前缀统一设置
CREATE TABLE sn_prefix_counter (
  prefix       VARCHAR(64) NOT NULL,
  last_seq_dec BIGINT      NOT NULL DEFAULT 0 COMMENT '前缀最大流水（只增不减，删号不退回）',
  seq_grow     TINYINT(1)  NOT NULL DEFAULT 1 COMMENT '流水上限自动突破：第一张 PI 选这个前缀时定下，之后在规则库改；已突破后不能关闭',
  created_by   VARCHAR(32) NOT NULL,
  created_at   DATETIME    NOT NULL,
  updated_at   DATETIME    NOT NULL,
  PRIMARY KEY (prefix)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='规则前缀计数';

-- 金蝶生产订单快照：已审核单据的每条物料行一行（不存单据状态，均为 C）；表头字段写在每一行上；不存单据内码、分录内码
CREATE TABLE sn_prd_mo (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  bill_no       VARCHAR(64)   NOT NULL COMMENT '单据编号',
  seq           INT           NOT NULL COMMENT '序号 = 金蝶明细行号；物料行 = 单据编号 + 序号',
  customer_code VARCHAR(64)   NOT NULL DEFAULT '',
  pi            VARCHAR(64)   NOT NULL DEFAULT '',
  po            VARCHAR(128)  NOT NULL DEFAULT '',
  org_code      VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '生产组织编码（号的归属按它）',
  org_name      VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '生产组织名称（只显示）',
  attach_no     VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '附件项次（金蝶值；空时须补填）',
  material_code VARCHAR(64)   NOT NULL DEFAULT '',
  material_name VARCHAR(255)  NOT NULL DEFAULT '',
  length_raw    VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '米数（金蝶原值，去首尾空格）',
  unit          VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '产品单位（金蝶 FProductUnit，去首尾空格）',
  qty           DECIMAL(18,4) NOT NULL DEFAULT 0,
  customer_pn   VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '客户 P/N（金蝶明细 FPN，只显示）',
  customer_desc VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '客户产品描述（金蝶明细 FCD，只显示）',
  spec_desc     VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '规格描述（金蝶明细 FAdtek，只显示）',
  material_spec VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '物料规格型号（FMaterialId.FSpecification，只显示）',
  dept_code     VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '生产部门编码（金蝶明细生产车间 FWorkShopID，只显示）',
  dept_name     VARCHAR(128)  NOT NULL DEFAULT '' COMMENT '生产部门名称（只显示）',
  biz_status    VARCHAR(8)    NOT NULL DEFAULT '' COMMENT '业务状态（金蝶明细 FStatus：1 计划 … 7 结算；物料行失效用，空 = 未取到）',
  pick_status   VARCHAR(8)    NOT NULL DEFAULT '' COMMENT '领料状态（金蝶明细 FPickMtrlStatus：1 未领料 … 4 超额领料；空 = 未取到）',
  modify_time   DATETIME      NULL COMMENT '金蝶修改日期 ModifyDate（比对同步、订单页排序用）',
  synced_at     DATETIME      NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_prd_mo_line (bill_no, seq),
  KEY ix_prd_mo_customer (customer_code),
  KEY ix_prd_mo_org (org_code, pi),
  KEY ix_prd_mo_modify (modify_time),
  KEY ix_prd_mo_bill_modify (bill_no, modify_time, org_code),
  KEY ix_prd_mo_pi_modify (pi, modify_time, bill_no, org_code) COMMENT '也用于按 PI 查（最左列为 pi，不另建单列索引）'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='生产订单快照';

-- 订单同步状态（一行）
CREATE TABLE sn_sync_state (
  id            TINYINT      NOT NULL,
  last_run_at   DATETIME     NULL COMMENT '最近一次比对同步',
  last_ok       TINYINT(1)   NULL,
  last_message  VARCHAR(500) NOT NULL DEFAULT '',
  last_bills    INT          NULL COMMENT '最近一次变动的单据数',
  last_full_at  DATETIME     NULL COMMENT '最近一次全量重建',
  interval_minutes INT       NULL COMMENT '定时比对同步间隔（分钟，生产订单页「同步设置」保存）；空 = 用 .env 的 SN_SYNC_INTERVAL_MINUTES',
  paused        TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '暂停自动同步（定时比对同步、进页同步）；手动同步不受影响',
  start_date    DATE         NULL COMMENT '同步起始日期（生产订单页「同步设置」）：只同步金蝶审核日期在这天及之后的单据，已出号单据不论日期；空 = 不限。建库时为建库当天往前 3 个月',
  config_by     VARCHAR(64)  NULL COMMENT '同步设置最后修改人',
  config_at     DATETIME     NULL COMMENT '同步设置最后修改时间',
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='订单同步状态';

-- 首次启动默认只同步最近 3 个月审核的单据（按 MySQL 服务器当天日期），管理员可在页面改早或改为不限
INSERT INTO sn_sync_state (id, start_date) VALUES (1, DATE_SUB(CURDATE(), INTERVAL 3 MONTH));

-- 金蝶 K3 Cloud 连接参数（生产订单页「金蝶连接」维护，只有一行 id = 1）；没有这一行时沿用 .env 的 K3_*。
CREATE TABLE sn_k3_config (
  id                 TINYINT       NOT NULL,
  server_url         VARCHAR(500)  NOT NULL COMMENT '服务地址（…/k3cloud/）',
  acct_id            VARCHAR(128)  NOT NULL COMMENT '账套 ID（数据中心 ID）',
  app_id             VARCHAR(255)  NOT NULL COMMENT '应用 ID',
  app_secret         VARCHAR(1024) NOT NULL COMMENT '应用密钥（加密保存，不回显）',
  username           VARCHAR(128)  NOT NULL COMMENT '集成用户',
  lcid               INT           NOT NULL DEFAULT 2052 COMMENT '语言：2052 中文简体 / 1033 英文',
  login_timeout      INT           NOT NULL DEFAULT 30 COMMENT '登录超时（秒）',
  query_timeout      INT           NOT NULL DEFAULT 120 COMMENT '查询超时（秒）',
  view_timeout       INT           NOT NULL DEFAULT 60 COMMENT '单据查看超时（秒）',
  page_retries       INT           NOT NULL DEFAULT 3 COMMENT '分页查询失败重试次数',
  page_retry_seconds INT           NOT NULL DEFAULT 10 COMMENT '分页重试间隔（秒）',
  updated_by         VARCHAR(32)   NOT NULL DEFAULT '' COMMENT '最后修改人工号',
  updated_at         DATETIME      NOT NULL,
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='金蝶连接参数';

-- 物料行失效条件（全系统一套，只有一行 id = 1；生成页详情维护）：开启时业务状态、领料状态都在所选范围内的物料行整行失效，
-- 不参与排号、订单数与可生成的计数，不能选规则、填写、撤销配置，不能作转移目标、导入目标；已有的号照常分配、推送、删号、转移。
-- 没有这一行时按默认（开启，完工 / 结案 / 结算 + 未领料）
CREATE TABLE sn_line_void_rule (
  id           TINYINT      NOT NULL,
  enabled      TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '1 开启（按条件失效）/ 0 关闭（全部生效）',
  biz_status   VARCHAR(64)  NOT NULL COMMENT '业务状态，逗号分隔（如 5,6,7）',
  pick_status  VARCHAR(64)  NOT NULL COMMENT '领料状态，逗号分隔（如 1）',
  updated_by   VARCHAR(32)  NOT NULL DEFAULT '' COMMENT '最后修改人工号',
  updated_at   DATETIME     NOT NULL,
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='物料行失效条件';

-- 按天汇总的计数（无变动的比对同步次数、MES 无批次可给的取批次数）
CREATE TABLE sn_daily_counter (
  day          DATE        NOT NULL,
  kind         VARCHAR(32) NOT NULL,
  factory_code VARCHAR(64) NOT NULL DEFAULT '',
  n            BIGINT      NOT NULL DEFAULT 0,
  PRIMARY KEY (day, kind, factory_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='按天汇总计数';

-- 限流计数（按组织 + 分钟）
CREATE TABLE sn_rate_counter (
  rkey   VARCHAR(80) NOT NULL,
  win    DATETIME    NOT NULL,
  n      INT         NOT NULL DEFAULT 0,
  PRIMARY KEY (rkey, win)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='限流计数';

-- 单号序列（批次号的每日序号）
CREATE TABLE sn_seq (
  name  VARCHAR(96) NOT NULL,
  val   BIGINT      NOT NULL DEFAULT 0,
  PRIMARY KEY (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='单号序列';

-- 物料行补填（快照之外）：页面填写的附件项次、米数、产品单位，每种一行（原 sn_line_attach / sn_line_length / sn_line_unit 三张表合并，
-- 字段与用法不变）。金蝶为空或需改时由总部在生成页填写；留空或填回金蝶值即删掉这一行，改回金蝶值
CREATE TABLE sn_line_fill (
  bill_no        VARCHAR(64) NOT NULL,
  seq            INT         NOT NULL,
  kind           VARCHAR(8)  NOT NULL COMMENT 'ATTACH 附件项次 / LENGTH 米数 / UNIT 产品单位',
  manual_value   VARCHAR(64) NOT NULL COMMENT '手工值（字符串原样；米数、产品单位不含中文）',
  material_code  VARCHAR(64) NOT NULL DEFAULT '' COMMENT '填写时的物料编码；之后同序号物料变了视为对不上',
  k3_value       VARCHAR(64) NOT NULL DEFAULT '' COMMENT '附件项次：金蝶后来返回的值（米数、产品单位不用，为空串）',
  filled_by      VARCHAR(32) NOT NULL,
  filled_at      DATETIME    NOT NULL,
  updated_at     DATETIME    NOT NULL,
  PRIMARY KEY (bill_no, seq, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='物料行补填（附件项次、米数、产品单位）';

-- 物料行计数（快照之外，快照覆盖或单据离开快照都不丢）
CREATE TABLE sn_line_count (
  bill_no        VARCHAR(64) NOT NULL,
  seq            INT         NOT NULL,
  material_code  VARCHAR(64) NOT NULL DEFAULT '',
  own_generated  BIGINT      NOT NULL DEFAULT 0 COMMENT '本单生成数（按号上的生成单据、生成序号）',
  gen_count      BIGINT      NOT NULL DEFAULT 0 COMMENT '已生成数（当前挂在本行下）',
  alloc_count    BIGINT      NOT NULL DEFAULT 0 COMMENT '已分配数（按当前挂靠）',
  updated_at     DATETIME    NOT NULL,
  PRIMARY KEY (bill_no, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='物料行计数';

-- PI 生成统计：一张 PI 一行，生成时 FOR UPDATE
CREATE TABLE sn_pi_counter (
  pi_no          VARCHAR(64) NOT NULL,
  last_seq_dec   BIGINT      NOT NULL DEFAULT 0 COMMENT '本 PI 自己生成的号中最大的十进制流水（含已转出的，不含转入号；排号按前缀，见 sn_prefix_counter）',
  generated_qty  BIGINT      NOT NULL DEFAULT 0 COMMENT '本 PI 自己生成的枚数',
  updated_at     DATETIME    NOT NULL,
  PRIMARY KEY (pi_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='PI 流水';

-- 已出号单据台账：单据第一次生成号时建立；记最近一次在快照中时的表头与各物料行数量（是否在快照直接看 sn_prd_mo）
CREATE TABLE sn_bill_ledger (
  bill_no        VARCHAR(64)  NOT NULL,
  pi             VARCHAR(64)  NOT NULL DEFAULT '',
  customer_code  VARCHAR(64)  NOT NULL DEFAULT '',
  org_code       VARCHAR(64)  NOT NULL DEFAULT '',
  org_name       VARCHAR(128) NOT NULL DEFAULT '',
  leave_state    VARCHAR(16)  NULL COMMENT '离开快照：REVERSAL 反审核中 / VOID_CONFIRMED 已确认作废 / DELETED 已删除',
  left_at        DATETIME     NULL,
  suspend        VARCHAR(8)   NULL COMMENT '暂停交付：REVERSAL / CHANGE',
  pi_frozen      TINYINT(1)   NOT NULL DEFAULT 0 COMMENT 'PI 变更未确认：冻结生成和分配',
  created_at     DATETIME     NOT NULL,
  updated_at     DATETIME     NOT NULL,
  PRIMARY KEY (bill_no),
  KEY ix_ledger_leave (leave_state)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='已出号单据台账';

-- 只用于发现数量下调（物料对应按 sn_line_count.material_code 判断）
CREATE TABLE sn_bill_ledger_line (
  bill_no        VARCHAR(64)   NOT NULL,
  seq            INT           NOT NULL,
  qty            DECIMAL(18,4) NOT NULL DEFAULT 0,
  PRIMARY KEY (bill_no, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='已出号单据台账 · 物料行';

-- 订单变更提醒
CREATE TABLE sn_order_alert (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  bill_no       VARCHAR(64)  NOT NULL,
  alert_type    VARCHAR(24)  NOT NULL COMMENT 'PI / ORG / CUSTOMER / QTY / MATERIAL / ATTACH / REVERSAL / DELETED',
  seq           INT          NULL COMMENT '物料行（数量、物料、附件项次）',
  before_value  VARCHAR(255) NOT NULL DEFAULT '',
  after_value   VARCHAR(255) NOT NULL DEFAULT '',
  status        VARCHAR(8)   NOT NULL DEFAULT 'OPEN' COMMENT 'OPEN / CLOSED',
  created_at    DATETIME     NOT NULL,
  updated_at    DATETIME     NOT NULL,
  closed_by     VARCHAR(32)  NULL,
  closed_at     DATETIME     NULL,
  close_action  VARCHAR(24)  NULL COMMENT 'CONFIRM / MAP / UNRELATED / VOID / ACK / AUTO',
  note          VARCHAR(500) NULL,
  PRIMARY KEY (id),
  KEY ix_alert_status (status, created_at),
  KEY ix_alert_bill (bill_no, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='订单变更提醒';

-- 预演：不落 SN，只记范围、号段与当时的最大号
CREATE TABLE sn_gen_preview (
  token          CHAR(32)    NOT NULL,
  pi_no          VARCHAR(64) NOT NULL,
  qty            BIGINT      NOT NULL,
  base_last_seq  BIGINT      NOT NULL COMMENT '预演时该 PI 的最大号',
  plan_json      MEDIUMTEXT  NOT NULL COMMENT '范围、各物料行数量、号段、所用规则',
  created_by     VARCHAR(32) NOT NULL,
  created_at     DATETIME    NOT NULL,
  expires_at     DATETIME    NOT NULL,
  PRIMARY KEY (token),
  KEY ix_preview_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='生成预演';

-- 生成任务：一次生成一行（= 生成批次）；running_pi 唯一 → 同一 PI 同一时刻只有一个生成
CREATE TABLE sn_gen_job (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  gen_batch      VARCHAR(40)   NOT NULL,
  pi_no          VARCHAR(64)   NOT NULL,
  scope          VARCHAR(8)    NOT NULL COMMENT 'BILLS 整单 / LINES 按物料行',
  qty            BIGINT        NOT NULL,
  start_seq_dec  BIGINT        NOT NULL,
  end_seq_dec    BIGINT        NOT NULL,
  start_sn       VARCHAR(64)   NOT NULL,
  end_sn         VARCHAR(64)   NOT NULL,
  status         VARCHAR(16)   NOT NULL COMMENT 'RUNNING / SUCCESS / FAILED / CANCELED / REVOKED',
  done_qty       BIGINT        NOT NULL DEFAULT 0,
  current_sn     VARCHAR(64)   NULL COMMENT '已写到的号',
  error_code     VARCHAR(64)   NULL,
  error_msg      VARCHAR(1000) NULL,
  running_pi     VARCHAR(64)   NULL COMMENT '运行中 = pi_no，结束置 NULL',
  preview_token  CHAR(32)      NOT NULL,
  plan_json      MEDIUMTEXT    NOT NULL,
  created_by     VARCHAR(32)   NOT NULL,
  cancel_by      VARCHAR(32)   NULL,
  cancel_at      DATETIME      NULL,
  revoke_reason  VARCHAR(500)  NULL,
  created_at     DATETIME      NOT NULL,
  started_at     DATETIME      NULL,
  finished_at    DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_job_batch (gen_batch),
  UNIQUE KEY ux_job_running_pi (running_pi),
  UNIQUE KEY ux_job_preview (preview_token),
  KEY ix_job_pi (pi_no, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='生成任务';

-- SN 号池
CREATE TABLE sn_item (
  id                BIGINT      NOT NULL AUTO_INCREMENT,
  sn                VARCHAR(64) NOT NULL COMMENT '完整 SN，写出后不再修改',
  origin            VARCHAR(8)  NOT NULL DEFAULT 'GEN' COMMENT 'GEN 本系统生成 / IMPORT SN 导入：没有规则与流水（seq_pi_no 为空串、seq_dec 为导入记录 id、rule_version_id 为 0、单据序号为 0），只能分配，不能删号、转移',
  -- 当前挂靠
  factory_code      VARCHAR(64) NULL COMMENT '生产组织（分配后才有）',
  pi_no             VARCHAR(64) NOT NULL,
  customer_code     VARCHAR(64) NOT NULL DEFAULT '',
  bill_no           VARCHAR(64) NOT NULL COMMENT '来源单据编号',
  bill_seq          INT         NOT NULL COMMENT '来源单据序号',
  material_code     VARCHAR(64) NOT NULL DEFAULT '',
  rev               INT         NOT NULL DEFAULT 1 COMMENT '挂靠版本号',
  -- 生成信息（之后不改）
  gen_org_code      VARCHAR(64) NOT NULL DEFAULT '' COMMENT '生成时订单生产组织',
  gen_bill_no       VARCHAR(64) NOT NULL,
  gen_bill_seq      INT         NOT NULL,
  seq_pi_no         VARCHAR(64) NOT NULL COMMENT '流水归属 PI',
  seq_dec           BIGINT      NOT NULL COMMENT '十进制流水',
  seq_prefix        VARCHAR(64) NULL COMMENT '规则前缀（排号基准；SN 导入的号为空）',
  length_text       VARCHAR(64) NULL COMMENT '米数（未补 0 的原值；规则不带米数时为空）',
  attach_no         VARCHAR(64) NOT NULL DEFAULT '' COMMENT '附件项次（生成时写定，转单、转组织不变）',
  rule_version_id   BIGINT      NOT NULL,
  gen_batch         VARCHAR(40) NOT NULL,
  -- 交付信息
  status            VARCHAR(16) NOT NULL COMMENT 'PENDING_ALLOC / TO_PUSH / PUSHED / ALLOCATED',
  delivery_mode     VARCHAR(8)  NULL COMMENT 'PUSH 推送 / PULL 拉取 / PAGE 未对接 MES（SN 导出页下载）',
  push_type         VARCHAR(16) NOT NULL DEFAULT 'NEW' COMMENT '下次推送类型 NEW / REASSIGN',
  delivery_batch_no VARCHAR(40) NULL COMMENT '交付批次（推送或拉取建立）',
  suspend           VARCHAR(8)  NULL COMMENT '暂停交付：REVERSAL 单据反审核中 / CHANGE 订单变更待确认',
  mes_holder        VARCHAR(64) NULL COMMENT 'MES 持有组织',
  transfer_kind     VARCHAR(16) NULL COMMENT '最近一次转移：BILL_TRANSFER / ORG_TRANSFER（推送追溯用）',
  transfer_doc_no   VARCHAR(40) NULL,
  transfer_from_org VARCHAR(64) NULL COMMENT '转移时原组织 MES 已持有：原组织（决定批次类型 SAME_ORG_TRANSFER / TRANSFER_IN）',
  created_at        DATETIME    NOT NULL,
  allocated_at      DATETIME    NULL,
  delivered_at      DATETIME    NULL,
  updated_at        DATETIME    NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_item_sn (sn) COMMENT '完整 SN 全局唯一（utf8mb4_bin，区分大小写）',
  KEY ix_item_seq (seq_pi_no, seq_dec) COMMENT '流水归属 PI + 十进制流水（不唯一：一个 PI 可以有多个前缀，流水唯一见 ux_item_prefix_seq）',
  UNIQUE KEY ux_item_prefix_seq (seq_prefix, seq_dec) COMMENT '同一规则前缀下十进制流水唯一（跨 PI）',
  KEY ix_item_prefix_attach (seq_prefix, attach_no) COMMENT '前缀下已开始的项次',
  KEY ix_item_gen_bill (gen_bill_no, origin, seq_prefix) COMMENT '单据自己生成的号的前缀（按单据锁定前缀，见 rules.bills_used_prefixes）',
  KEY ix_item_claim (pi_no, factory_code, status, suspend, delivery_batch_no, seq_pi_no, seq_dec) COMMENT '取号：过滤和排序都在索引内',
  KEY ix_item_status (status, factory_code, pi_no),
  KEY ix_item_bill (bill_no, bill_seq, status),
  KEY ix_item_delivery (delivery_batch_no),
  KEY ix_item_holder (mes_holder, pi_no),
  KEY ix_item_holder_org (mes_holder, factory_code) COMMENT 'MES 查询已下发 SN 不带 PI：按 id 顺序翻页（隐含主键 id），不再扫号池'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='SN 号池';

-- 单据汇总：每个（PI，单据，号上的生产组织）一行，分配页、SN 导出页的单据列表查它，不对整个号池 GROUP BY。
-- 号变动时标脏（sn_bill_stat_dirty），按单据重算整行（app/services/bill_stats.py）；口径与按号池汇总相同。
CREATE TABLE sn_bill_stat (
  pi_no           VARCHAR(64) NOT NULL COMMENT '号现在挂的 PI',
  bill_no         VARCHAR(64) NOT NULL COMMENT '号现在挂的单据',
  org_key         VARCHAR(64) NOT NULL COMMENT '号上的生产组织；待分配（还没有生产组织）为空串',
  factory_code    VARCHAR(64) NULL COMMENT '号上的生产组织（NULL = 待分配），与号池同口径，授权范围条件直接套用',
  qty             BIGINT      NOT NULL COMMENT '枚数',
  pending         BIGINT      NOT NULL COMMENT '待分配枚数',
  to_push         BIGINT      NOT NULL COMMENT '待推送枚数',
  suspended       BIGINT      NOT NULL COMMENT '暂停交付枚数',
  handled_at      DATETIME    NOT NULL COMMENT '号最近一次变动（号池 updated_at 的最大值）',
  alloc_qty       BIGINT      NOT NULL COMMENT '已分配（不是待分配）的枚数：SN 导出单据列表',
  alloc_suspended BIGINT      NOT NULL COMMENT '已分配且暂停交付的枚数',
  alloc_customer  VARCHAR(64) NULL COMMENT '已分配的号上客户编码的最大值（导出列表显示）',
  refreshed_at    DATETIME    NOT NULL COMMENT '最近一次重算',
  PRIMARY KEY (pi_no, bill_no, org_key),
  KEY ix_bill_stat_bill (bill_no),
  KEY ix_bill_stat_factory (factory_code, pi_no),
  KEY ix_bill_stat_refreshed (refreshed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='单据汇总';

-- 单据汇总待重算：改号的事务提交前写入（同一单据 ver 加 1），重算后只删 ver 未变的行
CREATE TABLE sn_bill_stat_dirty (
  pi_no      VARCHAR(64) NOT NULL,
  bill_no    VARCHAR(64) NOT NULL,
  ver        BIGINT      NOT NULL DEFAULT 1,
  marked_at  DATETIME    NOT NULL,
  PRIMARY KEY (pi_no, bill_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='单据汇总待重算';

-- 删号存档：SN 删除后从号池移除（腾出完整 SN 与流水，可重新生成），删除前的号与挂靠存档备查
CREATE TABLE sn_item_deleted (
  id                BIGINT       NOT NULL COMMENT '原号池 id（号池自增 id 不复用）',
  del_no            VARCHAR(40)  NOT NULL COMMENT '删除单号（一次删除一个）',
  sn                VARCHAR(64)  NOT NULL,
  factory_code      VARCHAR(64)  NULL,
  pi_no             VARCHAR(64)  NOT NULL,
  customer_code     VARCHAR(64)  NOT NULL DEFAULT '',
  bill_no           VARCHAR(64)  NOT NULL,
  bill_seq          INT          NOT NULL,
  material_code     VARCHAR(64)  NOT NULL DEFAULT '',
  rev               INT          NOT NULL,
  gen_org_code      VARCHAR(64)  NOT NULL DEFAULT '',
  gen_bill_no       VARCHAR(64)  NOT NULL,
  gen_bill_seq      INT          NOT NULL,
  seq_pi_no         VARCHAR(64)  NOT NULL,
  seq_dec           BIGINT       NOT NULL,
  seq_prefix        VARCHAR(64)  NULL COMMENT '规则前缀（删除时的号上的）',
  length_text       VARCHAR(64)  NULL,
  attach_no         VARCHAR(64)  NOT NULL DEFAULT '',
  rule_version_id   BIGINT       NOT NULL,
  gen_batch         VARCHAR(40)  NOT NULL,
  status            VARCHAR(16)  NOT NULL COMMENT '删除时的状态',
  delivery_mode     VARCHAR(8)   NULL,
  delivery_batch_no VARCHAR(40)  NULL,
  mes_holder        VARCHAR(64)  NULL,
  created_at        DATETIME     NOT NULL COMMENT '生成时间',
  allocated_at      DATETIME     NULL,
  delivered_at      DATETIME     NULL,
  deleted_by        VARCHAR(32)  NOT NULL,
  deleted_at        DATETIME     NOT NULL,
  reason            VARCHAR(500) NOT NULL,
  PRIMARY KEY (id),
  KEY ix_item_deleted_no (del_no),
  KEY ix_item_deleted_sn (sn),
  KEY ix_item_deleted_pi (pi_no, deleted_at),
  KEY ix_item_deleted_seq (seq_pi_no, seq_dec),
  KEY ix_item_deleted_prefix (seq_prefix, seq_dec),
  KEY ix_item_deleted_line (bill_no, bill_seq) COMMENT '删过号的物料行不挡后面项次（generate 项次拦截）'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='删号存档';

-- 双 SN（PI 级开关，用户在生成页手动开启）：开启的 PI 每件同时生成第一 SN（号池 sn_item）与第二 SN（sn_item_sub）。
-- 本 PI 下有号（自己生成的、转入的、导入的）时开关锁定，须全部删号后才能开 / 关；没有记录 = 单 SN
CREATE TABLE sn_pi_dual (
  pi_no   VARCHAR(64) NOT NULL,
  set_by  VARCHAR(32) NOT NULL,
  set_at  DATETIME    NOT NULL,
  PRIMARY KEY (pi_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='双 SN 的 PI';

-- 第二 SN 的 PI 默认规则：结构、用法同 sn_pi_rule（规则库规则记 rule_id，自定义规则记 custom_json，生成成功后存入规则库）
CREATE TABLE sn_pi_rule2 (
  pi_no       VARCHAR(64)  NOT NULL,
  prefix      VARCHAR(64)  NOT NULL COMMENT '本 PI 的第二 SN 规则前缀（不能与第一前缀相同，前缀用途须为第二 SN，见 sn_prefix_role）',
  rule_id     BIGINT       NULL COMMENT '规则库规则；自定义规则生成前为空',
  custom_json VARCHAR(4000) NULL COMMENT '自定义规则参数（生成前）',
  seq_start   BIGINT       NULL COMMENT '起始号（十进制流水）：下次生成第一个第二 SN 不小于它，生成后清掉',
  bound_by    VARCHAR(32)  NOT NULL,
  bound_at    DATETIME     NOT NULL,
  PRIMARY KEY (pi_no),
  KEY ix_pi_rule2_prefix (prefix),
  KEY ix_pi_rule2_rule (rule_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='第二 SN 的 PI 默认规则';

-- 第二 SN 单据规则：结构、用法同 sn_bill_rule（第二 SN 与第一 SN 按单据选规则的逻辑相同）
CREATE TABLE sn_bill_rule2 (
  bill_no     VARCHAR(64)  NOT NULL,
  pi_no       VARCHAR(64)  NOT NULL COMMENT '登记时单据所属的 PI',
  prefix      VARCHAR(64)  NOT NULL COMMENT '本单据的第二 SN 规则前缀（前缀用途须为第二 SN，见 sn_prefix_role）',
  rule_id     BIGINT       NULL COMMENT '规则库规则；自定义规则生成前为空',
  custom_json VARCHAR(4000) NULL COMMENT '自定义规则参数（生成前）',
  seq_start   BIGINT       NULL COMMENT '起始号（十进制流水）：下次生成第一个第二 SN 不小于它，生成后清掉',
  bound_by    VARCHAR(32)  NOT NULL,
  bound_at    DATETIME     NOT NULL,
  PRIMARY KEY (bill_no),
  KEY ix_bill_rule2_pi (pi_no),
  KEY ix_bill_rule2_prefix (prefix),
  KEY ix_bill_rule2_rule (rule_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='第二 SN 单据规则';

-- 前缀用途：第二 SN 用的前缀（规则前缀，带识别码的为前缀层文本）在第一次被选作第二 SN 时登记，之后不变；
-- 没有记录的前缀为第一 SN 用（已被用过）或还没用过。一个前缀只能当第一 SN 或第二 SN 中的一种
CREATE TABLE sn_prefix_role (
  prefix      VARCHAR(64) NOT NULL,
  role        TINYINT     NOT NULL COMMENT '2 = 第二 SN',
  created_by  VARCHAR(32) NOT NULL,
  created_at  DATETIME    NOT NULL,
  PRIMARY KEY (prefix)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='前缀用途（第二 SN）';

-- 第二 SN：一件一行，挂在号池记录上（item_id = sn_item.id），随号分配、交付、转单、转组织，与号一起删除。
-- 流水按第二前缀排号（同前缀各 PI 共用一套流水，sn_prefix_counter）；同一物料行内第 i 个第一 SN 对第 i 个第二 SN
CREATE TABLE sn_item_sub (
  item_id          BIGINT      NOT NULL COMMENT '号池 id（sn_item.id）',
  sn2              VARCHAR(64) NOT NULL COMMENT '完整第二 SN，写出后不再修改',
  seq_pi_no        VARCHAR(64) NOT NULL COMMENT '流水归属 PI',
  seq_dec          BIGINT      NOT NULL COMMENT '十进制流水',
  seq_prefix       VARCHAR(64) NOT NULL COMMENT '第二 SN 规则前缀',
  rule_version_id  BIGINT      NOT NULL,
  gen_batch        VARCHAR(40) NOT NULL,
  created_at       DATETIME    NOT NULL,
  PRIMARY KEY (item_id),
  UNIQUE KEY ux_item_sub_sn (sn2) COMMENT '第二 SN 全局唯一（与第一 SN 的前缀用途分开，见 sn_prefix_role）',
  UNIQUE KEY ux_item_sub_prefix_seq (seq_prefix, seq_dec),
  KEY ix_item_sub_seq (seq_pi_no, seq_dec) COMMENT '不唯一：一个 PI 可以有多个第二前缀，流水唯一见 ux_item_sub_prefix_seq'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='第二 SN';

-- 第二 SN 删号存档（随号删除，del_no 同 sn_item_deleted）
CREATE TABLE sn_item_sub_deleted (
  item_id          BIGINT      NOT NULL COMMENT '原号池 id',
  del_no           VARCHAR(40) NOT NULL,
  sn2              VARCHAR(64) NOT NULL,
  seq_pi_no        VARCHAR(64) NOT NULL,
  seq_dec          BIGINT      NOT NULL,
  seq_prefix       VARCHAR(64) NOT NULL,
  rule_version_id  BIGINT      NOT NULL,
  gen_batch        VARCHAR(40) NOT NULL,
  created_at       DATETIME    NOT NULL COMMENT '生成时间',
  deleted_by       VARCHAR(32) NOT NULL,
  deleted_at       DATETIME    NOT NULL,
  PRIMARY KEY (item_id),
  KEY ix_item_sub_deleted_no (del_no),
  KEY ix_item_sub_deleted_sn (sn2),
  KEY ix_item_sub_deleted_prefix (seq_prefix, seq_dec)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='第二 SN 删号存档';
-- 全公司 SN 唯一登记（2026-11-26 防重加固）：第一 SN（号池 sn_item，含 SN 导入的号）与第二 SN（sn_item_sub）共用一个主键，
-- 两张表之间撞号也由数据库拦下（两表各自的唯一键互相管不到）。生成、导入写号时同事务登记，删号、导入整单删除时同事务移除；
-- 转单、转组织不改 SN，不动这张表
CREATE TABLE sn_registry (
  sn    VARCHAR(64) NOT NULL COMMENT '完整 SN（第一 SN 或第二 SN）',
  kind  TINYINT     NOT NULL COMMENT '1 第一 SN（sn_item）/ 2 第二 SN（sn_item_sub）',
  PRIMARY KEY (sn)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='全公司 SN 唯一登记（第一 SN 与第二 SN 共用）';

-- 前缀入场在途登记（2026-11-26 防重加固）：生成事务正在用、还没提交的前缀（见 locks 的「前缀入场」）。生成事务结束即删；
-- 只在该前缀的前缀锁仍被持有时有效（进程退出即失效，下次碰到时删掉）
CREATE TABLE sn_prefix_claim (
  prefix      VARCHAR(64) NOT NULL COMMENT '前缀（识别码为前缀层文本）',
  kind        CHAR(1)     NOT NULL COMMENT 'P 普通前缀 / I 识别码前缀层',
  pi_no       VARCHAR(64) NOT NULL COMMENT '正在用它生成的 PI',
  created_at  DATETIME    NOT NULL,
  PRIMARY KEY (prefix, kind)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='前缀入场在途登记';

-- SN 导入记录：本系统之外已有的 SN 按导入模板（PI、单据编号、行号、完整 SN、物料编码、附件项次、米数、流水号、进制位数、
-- 流水位数、产品单位、生产组织编号、客户编码）一次导入一个导入单号，逐枚记在这里；导入功能自成一套，只用这张表：
-- 号同时写入号池（sn_item.origin = 'IMPORT'，号池结构不变：挂在单据序号 0 上，号池的 seq_dec 即本表 id，seq_pi_no 为空串），
-- 物料编码、附件项次、米数、客户编码号池里照常存（分配、转移、推送用）；行号、流水号、进制、流水位数、产品单位只存在本表，
-- 推送 / 拉取 / 转出的明细（billSeq、serial、serialDec、serialPi）与导出、查询从这里取。
-- 导入后不变，只有 cur_bill_seq 在导入的号转移时随号改到目标物料行。
-- 完整 SN 全局唯一由号池的 ux_item_sn 保证（导入撞上已有的号整次不导入，生成撞上导入的号整次回滚）。
-- 导入页可整单删除（一个导入单号的号全部待分配时）：号从号池移除，记录留在这里标为已删除，之后可重新导入同样的号
CREATE TABLE sn_import_item (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  import_no     VARCHAR(40)  NOT NULL COMMENT '导入单号（一次导入一个）',
  sn            VARCHAR(64)  NOT NULL COMMENT '完整 SN',
  pi_no         VARCHAR(64)  NOT NULL COMMENT 'PI（即流水所属 PI，推送的 serialPi）',
  bill_no       VARCHAR(64)  NOT NULL COMMENT '单据编号（导入时须在订单快照中，且 PI、生产组织、客户与之相同）',
  bill_seq      INT          NOT NULL COMMENT '行号（导入时填写，须为该单据金蝶明细行号，物料编码、附件项次与该行相同）',
  cur_bill_seq  INT          NOT NULL COMMENT '当前行号（推送的 billSeq）：导入时同 bill_seq，号转移时随号改到目标物料行',
  material_code VARCHAR(64)  NOT NULL COMMENT '物料编码（导入时）',
  attach_no     VARCHAR(64)  NOT NULL COMMENT '附件项次（导入时）',
  length_text   VARCHAR(64)  NULL     COMMENT '米数（原样；没填为 NULL）',
  serial_text   VARCHAR(12)  NOT NULL COMMENT '流水号（原样，推送的 serial）',
  seq_base      INT          NOT NULL COMMENT '进制位数 10 / 16 / 32 / 36',
  seq_len       INT          NOT NULL COMMENT '流水位数（= 流水号长度）',
  seq_dec       BIGINT       NOT NULL COMMENT '十进制流水（按进制的默认字符表从流水号换算，推送的 serialDec）',
  unit          VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '产品单位（选填）',
  customer_code VARCHAR(64)  NOT NULL COMMENT '客户编码（导入时须与单据相同）',
  factory_code  VARCHAR(64)  NOT NULL COMMENT '生产组织编码（导入时须与单据在订单快照中的生产组织相同；授权范围按它）',
  file_name     VARCHAR(255) NOT NULL DEFAULT '' COMMENT '导入文件名',
  row_no        INT          NOT NULL COMMENT '在导入文件中的行号',
  created_by    VARCHAR(32)  NOT NULL,
  created_at    DATETIME     NOT NULL,
  deleted_by    VARCHAR(32)  NULL COMMENT '整单删除人（未删除为 NULL）',
  deleted_at    DATETIME     NULL COMMENT '整单删除时间',
  deleted_away  TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '删除时已不在导入时的物料行（转到别的单据或别的行）：额度仍占导入时的物料行（转移不退额度）',
  PRIMARY KEY (id),
  KEY ix_import_sn (sn) COMMENT '不唯一：整单删除后可重新导入同样的号（唯一性由号池保证）',
  KEY ix_import_no (import_no),
  KEY ix_import_pi (pi_no, bill_no),
  KEY ix_import_bill (bill_no),
  KEY ix_import_factory (factory_code, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='SN 导入';

-- 交付批次（推送批次、拉取批次、转出批次共用）：内容建立后不变
CREATE TABLE sn_delivery_batch (
  id               BIGINT        NOT NULL AUTO_INCREMENT,
  batch_no         VARCHAR(40)   NOT NULL,
  source           VARCHAR(8)    NOT NULL COMMENT 'PUSH 推送任务建立 / PULL MES 拉取建立',
  batch_type       VARCHAR(24)   NOT NULL COMMENT '交付类：NEW 首次下发 / SAME_ORG_TRANSFER 同组织转移 / TRANSFER_IN 跨组织转入 / REMAP 改挂；TRANSFER_OUT 转出',
  factory_code     VARCHAR(64)   NOT NULL COMMENT '接收方组织：交付为号所属组织，转出为来源组织',
  pi_no            VARCHAR(64)   NULL COMMENT '交付批次只属一张 PI；转出批次涉及多张 PI 时为空',
  qty              INT           NOT NULL,
  items_digest     VARCHAR(80)   NOT NULL COMMENT 'sha256:64 位小写十六进制',
  body_gz          MEDIUMBLOB    NOT NULL COMMENT '推送请求体（gzip，逐字节固定）',
  result           VARCHAR(20)   NOT NULL DEFAULT 'UNCONFIRMED' COMMENT 'UNCONFIRMED / SUCCESS / FAILED / VOIDED',
  confirm_method   VARCHAR(16)   NULL COMMENT 'RECEIPT MES 回执（接口 ③）/ MANUAL 人工确认',
  confirmed_at     DATETIME      NULL,
  fail_code        VARCHAR(40)   NULL,
  fail_reason      VARCHAR(1000) NULL,
  voidable         TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '失败原因允许作废（整批拒绝、报文过大、认证或地址错误）',
  accepted_qty     INT           NOT NULL DEFAULT 0 COMMENT '回执确认接收的枚数',
  push_state       VARCHAR(12)   NOT NULL DEFAULT 'IDLE' COMMENT 'IDLE / WAIT_RETRY 等自动重试 / WAIT_RECEIPT MES 已收到、等 ③ 回执 / EXHAUSTED 重试用尽',
  retry_count      INT           NOT NULL DEFAULT 0 COMMENT '本轮自动重试次数（没送达）',
  receipt_timeouts INT           NOT NULL DEFAULT 0 COMMENT '本轮等 ③ 回执超时次数（每次超时按原批次重推）',
  next_retry_at    DATETIME      NULL COMMENT 'WAIT_RETRY：下次重试时间；WAIT_RECEIPT：等回执截止时间',
  received_at      DATETIME      NULL COMMENT 'MES 最近一次应答已收到',
  push_count       INT           NOT NULL DEFAULT 0 COMMENT '累计发送次数（含自动重试、续推）',
  repush_count     INT           NOT NULL DEFAULT 0 COMMENT '续推次数',
  last_push_at     DATETIME      NULL,
  pulled_at        DATETIME      NULL COMMENT 'MES 最近一次取走',
  transfer_kind    VARCHAR(16)   NULL COMMENT '因转移建立：BILL_TRANSFER / ORG_TRANSFER',
  transfer_doc_no  VARCHAR(40)   NULL,
  rebuilt_from     VARCHAR(40)   NULL COMMENT '作废后重建（转出批次、当场建立的交付批次）：原批次号',
  rebuilt_to       VARCHAR(40)   NULL COMMENT '作废后重建的新批次号',
  manual_reason    VARCHAR(500)  NULL,
  manual_basis     VARCHAR(500)  NULL,
  manual_by        VARCHAR(32)   NULL,
  manual_at        DATETIME      NULL,
  created_by       VARCHAR(32)   NOT NULL,
  created_at       DATETIME      NOT NULL,
  updated_at       DATETIME      NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY ux_delivery_batch_no (batch_no),
  KEY ix_delivery_pick (factory_code, pi_no, result, created_at),
  KEY ix_delivery_type (factory_code, batch_type, result, created_at),
  KEY ix_delivery_result (result, created_at),
  KEY ix_delivery_doc (transfer_doc_no),
  KEY ix_delivery_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='交付批次';

-- 交付批次明细（建批时写定）与接收情况；转出批次另记转出前挂靠与去向（号上不记）
CREATE TABLE sn_delivery_item (
  batch_id         BIGINT      NOT NULL,
  line_no          INT         NOT NULL,
  item_id          BIGINT      NOT NULL,
  sn               VARCHAR(64) NOT NULL,
  rev              INT         NOT NULL,
  push_type        VARCHAR(16) NOT NULL COMMENT 'NEW / REASSIGN / TRANSFER_OUT',
  pi_no            VARCHAR(64) NOT NULL COMMENT '交付：当前 PI；转出：转出前 PI',
  bill_no          VARCHAR(64) NOT NULL,
  bill_seq         INT         NOT NULL,
  material_code    VARCHAR(64) NOT NULL DEFAULT '',
  customer_code    VARCHAR(64) NOT NULL DEFAULT '',
  seq_pi_no        VARCHAR(64) NOT NULL,
  seq_dec          BIGINT      NOT NULL,
  to_factory       VARCHAR(64) NULL COMMENT '转出：转入组织',
  receipt_result   VARCHAR(12) NULL COMMENT 'ACCEPTED 回执已处理（整批记为接收）',
  PRIMARY KEY (batch_id, line_no),
  KEY ix_delivery_item_sn (sn),
  KEY ix_delivery_item_item (item_id),
  KEY ix_delivery_item_bill (batch_id, bill_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='交付批次明细与接收情况';

-- 收到的回执（推送应答、拉取回执，含被拒收和确认后再交的，全部存档）
CREATE TABLE sn_delivery_receipt (
  id           BIGINT        NOT NULL AUTO_INCREMENT,
  batch_id     BIGINT        NOT NULL,
  method       VARCHAR(16)   NOT NULL COMMENT 'RECEIPT MES 回执（接口 ③）',
  outcome      VARCHAR(16)   NOT NULL DEFAULT '' COMMENT 'PROCESSED / REJECTED',
  verdict      VARCHAR(16)   NOT NULL COMMENT 'CONFIRMED 生效 / REJECTED 整批拒绝 / MISMATCH 不符 / ARCHIVED 只存档',
  detail       VARCHAR(1000) NULL,
  body_gz      MEDIUMBLOB    NULL,
  created_by   VARCHAR(32)   NOT NULL,
  created_at   DATETIME      NOT NULL,
  PRIMARY KEY (id),
  KEY ix_receipt_batch (batch_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='交付回执存档';

-- 交付告警：每日自检发现的问题
CREATE TABLE sn_delivery_alert (
  id                BIGINT        NOT NULL AUTO_INCREMENT,
  alert_type        VARCHAR(16)   NOT NULL COMMENT 'CHECK 每日自检',
  factory_code      VARCHAR(64)   NOT NULL DEFAULT '',
  batch_no          VARCHAR(40)   NOT NULL DEFAULT '',
  sn                VARCHAR(64)   NULL,
  detail            VARCHAR(1000) NULL,
  status            VARCHAR(8)    NOT NULL DEFAULT 'OPEN' COMMENT 'OPEN / CLOSED',
  closed_by         VARCHAR(32)   NULL,
  closed_at         DATETIME      NULL,
  note              VARCHAR(500)  NULL COMMENT '核查结论',
  created_at        DATETIME      NOT NULL,
  PRIMARY KEY (id),
  KEY ix_dalert_status (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='交付告警';

-- 推送任务：同组织 + 同一 PI（转出批次用 #XO）一个任务；推送进度按批次与号池实时统计，不在任务上累计
CREATE TABLE sn_push_task (
  factory_code  VARCHAR(64)   NOT NULL,
  task_key      VARCHAR(64)   NOT NULL COMMENT 'PI；转出批次为 #XO',
  state         VARCHAR(12)   NOT NULL COMMENT 'QUEUED / RUNNING / WAITING / STOPPED / DONE',
  run_after     DATETIME      NULL COMMENT 'WAITING：到这个时间再跑（等自动重试）',
  lease_until   DATETIME      NULL COMMENT 'RUNNING：执行实例的租约',
  runner        VARCHAR(64)   NULL,
  current_batch VARCHAR(40)   NULL,
  resend        TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '续推：未确认、失败的批次（含拉取建立的）也重推',
  requeue       TINYINT(1)    NOT NULL DEFAULT 0 COMMENT '运行中又有新号可推：结束后再排队一次',
  message       VARCHAR(500)  NOT NULL DEFAULT '',
  started_by    VARCHAR(32)   NOT NULL DEFAULT '',
  started_at    DATETIME      NULL,
  updated_at    DATETIME      NOT NULL,
  PRIMARY KEY (factory_code, task_key),
  KEY ix_push_task_state (state, run_after)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='推送任务';

-- 转单单
CREATE TABLE sn_bill_transfer (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  transfer_no   VARCHAR(40)  NOT NULL,
  mode          VARCHAR(8)   NOT NULL COMMENT 'VOID 整单作废（范围为整张单据）/ SPLIT 拆单（按物料、单枚或号段）',
  scope         VARCHAR(16)  NOT NULL COMMENT 'BILL 整张单据 / MATERIAL 单据 + 物料 / RANGE 单据 + 物料 + 单枚或连续号段',
  from_bill     VARCHAR(64)  NOT NULL,
  to_bill       VARCHAR(64)  NOT NULL,
  from_pi       VARCHAR(64)  NOT NULL DEFAULT '',
  to_pi         VARCHAR(64)  NOT NULL DEFAULT '',
  to_factory    VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '目标单据的生产组织',
  to_seq        INT          NULL COMMENT '目标物料行序号',
  to_material   VARCHAR(64)  NOT NULL DEFAULT '',
  scope_text    VARCHAR(500) NOT NULL DEFAULT '' COMMENT '范围说明：PI / 单据 / 物料 / 起止号',
  qty           BIGINT       NOT NULL,
  reason        VARCHAR(500) NOT NULL,
  created_by    VARCHAR(32)  NOT NULL,
  created_at    DATETIME(3)  NOT NULL COMMENT '建单时间（毫秒：记录页与转组织合在一起按时间排先后）',
  PRIMARY KEY (id),
  UNIQUE KEY ux_bill_transfer_no (transfer_no),
  KEY ix_bill_transfer_from (from_bill),
  KEY ix_bill_transfer_to (to_bill),
  KEY ix_bill_transfer_pi (from_pi, to_pi)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='转单单';

-- 转组织单
CREATE TABLE sn_transfer (
  id            BIGINT       NOT NULL AUTO_INCREMENT,
  transfer_no   VARCHAR(40)  NOT NULL,
  mode          VARCHAR(8)   NOT NULL COMMENT 'DIRECT 直接转移（没有申请、审批）',
  status        VARCHAR(16)  NOT NULL COMMENT 'APPROVED（生成即生效）',
  scope         VARCHAR(16)  NOT NULL COMMENT 'BILL 整张单据 / MATERIAL 单据 + 物料 / RANGE 单据 + 物料 + 单枚或连续号段',
  from_factory  VARCHAR(64)  NOT NULL,
  from_pi       VARCHAR(64)  NOT NULL,
  from_bill     VARCHAR(64)  NOT NULL DEFAULT '',
  from_material VARCHAR(64)  NOT NULL DEFAULT '',
  from_sn       VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '号段的起号（单枚时即该枚）',
  from_end_sn   VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '号段的止号（单枚时同起号）',
  qty           BIGINT       NOT NULL,
  to_factory    VARCHAR(64)  NOT NULL,
  to_pi         VARCHAR(64)  NOT NULL,
  to_customer   VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '目标单据的客户编码',
  to_bill       VARCHAR(64)  NOT NULL DEFAULT '',
  to_seq        INT          NULL COMMENT '目标物料行序号',
  to_material   VARCHAR(64)  NOT NULL DEFAULT '',
  reason        VARCHAR(500) NOT NULL,
  applied_by    VARCHAR(32)  NOT NULL COMMENT '操作人',
  applied_at    DATETIME(3)  NOT NULL COMMENT '操作时间（毫秒：记录页与转单合在一起按时间排先后）',
  PRIMARY KEY (id),
  UNIQUE KEY ux_transfer_no (transfer_no),
  KEY ix_transfer_from (from_factory, applied_at),
  KEY ix_transfer_to (to_factory, applied_at),
  KEY ix_transfer_from_pi (from_pi),
  KEY ix_transfer_to_pi (to_pi),
  KEY ix_transfer_from_bill (from_bill),
  KEY ix_transfer_to_bill (to_bill)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='转组织单';

-- 转移明细（转单、转组织共用）：每枚号转移前后的挂靠
CREATE TABLE sn_transfer_item (
  kind           VARCHAR(4)  NOT NULL COMMENT 'BILL 转单 / ORG 转组织',
  transfer_id    BIGINT      NOT NULL,
  item_id        BIGINT      NOT NULL,
  sn             VARCHAR(64) NOT NULL,
  seq_pi_no      VARCHAR(64) NOT NULL,
  seq_dec        BIGINT      NOT NULL,
  from_status    VARCHAR(16) NOT NULL,
  from_factory   VARCHAR(64) NULL,
  from_pi        VARCHAR(64) NOT NULL,
  from_customer  VARCHAR(64) NOT NULL DEFAULT '',
  from_bill      VARCHAR(64) NOT NULL,
  from_seq       INT         NOT NULL,
  from_material  VARCHAR(64) NOT NULL DEFAULT '',
  from_delivery_batch VARCHAR(40) NULL COMMENT '原交付批次',
  from_rev       INT         NOT NULL,
  to_status      VARCHAR(16) NULL,
  to_factory     VARCHAR(64) NULL,
  to_pi          VARCHAR(64) NULL,
  to_customer    VARCHAR(64) NULL,
  to_bill        VARCHAR(64) NULL,
  to_seq         INT         NULL,
  to_material    VARCHAR(64) NULL,
  to_rev         INT         NULL,
  out_batch_no   VARCHAR(40) NULL COMMENT '向来源 MES 推送的转出批次',
  PRIMARY KEY (kind, transfer_id, item_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='转移明细';

-- 审计：按月分区；过期分区整体移入归档表
CREATE TABLE sn_audit (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  created_at    DATETIME(3)   NOT NULL,
  operator      VARCHAR(32)   NOT NULL,
  operator_name VARCHAR(64)   NOT NULL DEFAULT '',
  role          VARCHAR(32)   NOT NULL DEFAULT '',
  source        VARCHAR(8)    NOT NULL COMMENT 'PAGE / API / SYSTEM',
  action        VARCHAR(32)   NOT NULL,
  result        VARCHAR(8)    NOT NULL COMMENT 'OK / FAIL',
  factory_code  VARCHAR(64)   NULL,
  pi_no         VARCHAR(64)   NULL,
  customer_code VARCHAR(64)   NULL,
  material_code VARCHAR(64)   NULL,
  bill_no       VARCHAR(64)   NULL,
  start_sn      VARCHAR(64)   NULL,
  end_sn        VARCHAR(64)   NULL,
  qty           BIGINT        NULL,
  before_status VARCHAR(16)   NULL,
  after_status  VARCHAR(16)   NULL,
  batch_no      VARCHAR(40)   NULL,
  request_no    VARCHAR(64)   NULL,
  transfer_no   VARCHAR(40)   NULL,
  reason        VARCHAR(500)  NULL,
  error_msg     VARCHAR(1000) NULL,
  trace_id      VARCHAR(64)   NULL,
  detail        VARCHAR(2000) NULL,
  PRIMARY KEY (id, created_at),
  KEY ix_audit_created (created_at),
  KEY ix_audit_action (action, created_at),
  KEY ix_audit_factory (factory_code, created_at),
  KEY ix_audit_pi (pi_no, created_at),
  KEY ix_audit_operator (operator, created_at),
  KEY ix_audit_bill (bill_no, created_at),
  KEY ix_audit_batch (batch_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='操作痕迹'
PARTITION BY RANGE COLUMNS (created_at) (PARTITION pmax VALUES LESS THAN (MAXVALUE));

CREATE TABLE sn_audit_archive (
  id            BIGINT        NOT NULL,
  created_at    DATETIME(3)   NOT NULL,
  operator      VARCHAR(32)   NOT NULL,
  operator_name VARCHAR(64)   NOT NULL DEFAULT '',
  role          VARCHAR(32)   NOT NULL DEFAULT '',
  source        VARCHAR(8)    NOT NULL,
  action        VARCHAR(32)   NOT NULL,
  result        VARCHAR(8)    NOT NULL,
  factory_code  VARCHAR(64)   NULL,
  pi_no         VARCHAR(64)   NULL,
  customer_code VARCHAR(64)   NULL,
  material_code VARCHAR(64)   NULL,
  bill_no       VARCHAR(64)   NULL,
  start_sn      VARCHAR(64)   NULL,
  end_sn        VARCHAR(64)   NULL,
  qty           BIGINT        NULL,
  before_status VARCHAR(16)   NULL,
  after_status  VARCHAR(16)   NULL,
  batch_no      VARCHAR(40)   NULL,
  request_no    VARCHAR(64)   NULL,
  transfer_no   VARCHAR(40)   NULL,
  reason        VARCHAR(500)  NULL,
  error_msg     VARCHAR(1000) NULL,
  trace_id      VARCHAR(64)   NULL,
  detail        VARCHAR(2000) NULL,
  archived_at   DATETIME      NOT NULL,
  PRIMARY KEY (id, created_at),
  KEY ix_audit_arc_created (created_at),
  KEY ix_audit_arc_pi (pi_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin ROW_FORMAT=COMPRESSED COMMENT='痕迹归档';

-- 报表中心 · 登记表（模块 report，2026-12-08）：各工厂手工登记的电子档订单，所有生产组织、所有页面账户都可查看和维护，
-- 不按授权组织过滤，与号池、MES 接口无关。文字列原样保存；交期、发品质、品质OK、跟单是日期时存 yyyy-MM-dd，
-- 也可写「取消」「待定」等文字。每行记创建人 / 时间与最后修改人 / 时间（时间按 UTC），ver 用于防止两人同时修改互相覆盖。
-- 2026-12-08 补充：年度 year_no（可空，可排序）；页面新增的列（rpt_register_col）的值存 ext（JSON，键为 c<列 id>）
-- 2026-12-10 补充：生产组织 factory_code（可空，sn_factory 的编码；页面按年度、生产组织、交期筛选，默认按修改时间倒序）
CREATE TABLE rpt_register (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  order_text    VARCHAR(500)  NOT NULL COMMENT '订单（客户 PO、PI、合同号等，原样）',
  year_no       SMALLINT      NULL COMMENT '年度（如 2026，可空）',
  factory_code  VARCHAR(64)   NULL COMMENT '生产组织编码（sn_factory.factory_code，可空）',
  label_text    VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '打标贴日期（周次、SN / 标签号段等，原样）',
  line_text     VARCHAR(255)  NOT NULL DEFAULT '' COMMENT '线别 / 楼层',
  description   VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '描述',
  due_text      VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '交期',
  qc_sent_text  VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '发品质（发品质日期）',
  qc_ok_text    VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '品质OK（品质检 OK 未发跟单）',
  follow_text   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '跟单（发跟单日期）',
  remark        VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '备注（负责人等）',
  ext           JSON          NULL COMMENT '新增列的值：{"c<列 id>": "文字"}，只存非空值',
  ver           INT           NOT NULL DEFAULT 1 COMMENT '修改版本：每改一次加 1，保存时须与读到的一致',
  created_by    VARCHAR(32)   NOT NULL COMMENT '创建人工号',
  created_name  VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '创建人姓名',
  created_at    DATETIME      NOT NULL,
  updated_by    VARCHAR(32)   NULL COMMENT '最后修改人工号（没改过为空）',
  updated_name  VARCHAR(64)   NULL,
  updated_at    DATETIME      NULL,
  PRIMARY KEY (id),
  KEY ix_rpt_register_created (created_at),
  KEY ix_rpt_register_updated (updated_at),
  KEY ix_rpt_register_year (year_no),
  KEY ix_rpt_register_factory (factory_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='登记表';

-- 报表中心 · 登记表的新增列（模块 report，2026-12-08）：页面「列设置」里新增的文字列，插在指定列之后，所有页面账户都可改。
-- 列顺序是一条链：每列记它紧跟在哪一列后面（after_key = 内置列的字段名或 c<id>），一列后面最多跟一列新增列；
-- 插入、移动、删除时把原来跟在后面的列接上（在命名锁内改，见 services/register.py）。值存 rpt_register.ext。
-- 删除列只标 deleted_at（不清值、id 不复用），后退 / 回滚时列和值一起回来；列名只在未删除的列之间不重复（程序校验）
CREATE TABLE rpt_register_col (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  label         VARCHAR(32)   NOT NULL COMMENT '列名（导入时按它认列，不与内置列名、其他未删除的列重复）',
  after_key     VARCHAR(32)   NOT NULL COMMENT '紧跟在哪一列后面：内置列字段名（如 order_text）或 c<id>',
  ver           INT           NOT NULL DEFAULT 1,
  created_by    VARCHAR(32)   NOT NULL,
  created_name  VARCHAR(64)   NOT NULL DEFAULT '',
  created_at    DATETIME      NOT NULL,
  updated_by    VARCHAR(32)   NULL,
  updated_name  VARCHAR(64)   NULL,
  updated_at    DATETIME      NULL,
  deleted_at    DATETIME      NULL COMMENT '删除时间（为空 = 在用）；删除的列不显示，值保留在 ext 里',
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='登记表新增列';

-- 报表中心 · 登记表的提交记录（模块 report，2026-12-08）：登记表的每次改动（增、改、删行，导入，增、改、删列，
-- 后退、前进、撤销某次提交、回滚、单行恢复）都是一条提交，按 id 顺序就是登记表的完整变化史（只增不删）。
-- 后退 = 撤销最近一条仍有效的提交（undone_by 记由哪条后退撤销）；前进 = 重做最近一次后退（期间没有新提交时）
CREATE TABLE rpt_register_commit (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  kind          VARCHAR(16)   NOT NULL COMMENT 'ROW_CREATE/ROW_UPDATE/ROW_DELETE/IMPORT/COL_CREATE/COL_UPDATE/COL_DELETE/UNDO/REDO/REVERT/ROLLBACK/ROW_RESTORE',
  summary       VARCHAR(500)  NOT NULL DEFAULT '' COMMENT '说明（改了什么）',
  row_id        BIGINT        NULL COMMENT '只涉及一行时的行 id',
  target_id     BIGINT        NULL COMMENT '后退 / 前进 / 撤销的对象提交；回滚到的提交',
  undone_by     BIGINT        NULL COMMENT '被哪条提交撤销（后退或撤销）；为空 = 有效',
  n_changes     INT           NOT NULL DEFAULT 0,
  created_by    VARCHAR(32)   NOT NULL,
  created_name  VARCHAR(64)   NOT NULL DEFAULT '',
  created_at    DATETIME      NOT NULL,
  PRIMARY KEY (id),
  KEY ix_rpt_commit_row (row_id),
  KEY ix_rpt_commit_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='登记表提交记录';

-- 报表中心 · 登记表每条提交改了哪些行 / 列：改之前、改之后的完整内容（JSON；行不存在 / 列不存在为 NULL）
CREATE TABLE rpt_register_change (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  commit_id     BIGINT        NOT NULL,
  entity        VARCHAR(3)    NOT NULL COMMENT 'row = 登记行，col = 新增列',
  entity_id     BIGINT        NOT NULL,
  before_json   JSON          NULL,
  after_json    JSON          NULL,
  PRIMARY KEY (id),
  KEY ix_rpt_change_commit (commit_id),
  KEY ix_rpt_change_entity (entity, entity_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='登记表提交的改动明细';

-- 报表中心 · 登记表的发布版本：给某一时刻（提交 id）起名，之后可整表回滚到这个版本
CREATE TABLE rpt_register_release (
  id            BIGINT        NOT NULL AUTO_INCREMENT,
  name          VARCHAR(64)   NOT NULL,
  note          VARCHAR(500)  NOT NULL DEFAULT '',
  commit_id     BIGINT        NOT NULL COMMENT '发布时最新的提交 id（0 = 还没有提交）',
  created_by    VARCHAR(32)   NOT NULL,
  created_name  VARCHAR(64)   NOT NULL DEFAULT '',
  created_at    DATETIME      NOT NULL,
  PRIMARY KEY (id),
  KEY ix_rpt_release_commit (commit_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='登记表发布版本';


-- 登记管理 · 0832箱号登记（模块 report，2026-12-15）：客户 0832 的多订单 PI 箱号台账，与号池、MES 接口无关，
-- 所有页面账户都可查看和登记，不按授权组织过滤。每张 PI 各自从 1 起编箱号、只在本 PI 内连续：
-- 新批次起始箱号 = 本 PI 当前最大箱号 + 1，结束箱号 = 起始 + 箱数 - 1；只能作废最新一批；已结单的 PI 只读。
-- 订单 PI：max_box_no 是本 PI 当前最大箱号；生成、作废时在事务里先锁这一行（FOR UPDATE），同一 PI 串行、不同 PI 互不阻塞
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

-- 0832箱号登记的批次：每次「生成箱号」一行，操作人就是登记的账户（created_by / created_name，取登录态，不手填）。
-- 作废只标 status = 0（不删行，留作追溯），同时把 live_batch / live_start 置空：唯一键只管有效批次，
-- 同一 PI 内有效批次的批次序号、起始箱号都不会重复（程序算错时数据库最后把关），作废后下一批可沿用。
-- idem_key 由页面每次提交生成：重复提交（连点、网络重试）返回原批次
CREATE TABLE rpt_box_batch (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  pi_no          VARCHAR(32)   NOT NULL COMMENT '订单 PI（rpt_box_pi.pi_no）',
  batch_no       INT           NOT NULL COMMENT 'PI 内批次序号 1..n',
  site_code      VARCHAR(16)   NOT NULL COMMENT '厂区编码（如 SZ-A5、X2-VN）',
  fill_date      DATE          NOT NULL COMMENT '填写时间（页面默认当天，可补录）',
  qty            INT           NOT NULL COMMENT '箱数（1～9999）',
  start_no       INT           NOT NULL COMMENT '起始箱号',
  end_no         INT           NOT NULL COMMENT '结束箱号（= 生成后本 PI 的累计箱号）',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1 有效 / 0 已作废',
  live_batch     INT           NULL COMMENT '有效时 = batch_no，作废后为 NULL',
  live_start     INT           NULL COMMENT '有效时 = start_no，作废后为 NULL',
  idem_key       VARCHAR(64)   NOT NULL COMMENT '幂等键（页面每次提交生成）',
  created_by     VARCHAR(32)   NOT NULL COMMENT '操作人工号（登记的账户）',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '操作人姓名',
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


-- 登记管理 · 0832托号登记（模块 report，2026-12-17）：复制自 0832箱号登记、托号与箱号互不关联，客户 0832 的多订单 PI 托号台账，
-- 与号池、MES 接口无关，
-- 所有页面账户都可查看和登记，不按授权组织过滤。每张 PI 各自从 1 起编托号、只在本 PI 内连续：
-- 新批次起始托号 = 本 PI 当前最大托号 + 1，结束托号 = 起始 + 托数 - 1；只能作废最新一批；已结单的 PI 只读。
-- 订单 PI：max_pallet_no 是本 PI 当前最大托号；生成、作废时在事务里先锁这一行（FOR UPDATE），同一 PI 串行、不同 PI 互不阻塞
CREATE TABLE rpt_plt_pi (
  pi_no          VARCHAR(32)   NOT NULL COMMENT '订单 PI（如 0832-2534）',
  customer_code  VARCHAR(16)   NOT NULL COMMENT '客户（0832）',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1 进行中（可追加批次）/ 0 已结单（台账只读）',
  max_pallet_no  INT           NOT NULL DEFAULT 0 COMMENT '当前最大托号 = 有效批次的托数合计（行锁对象）',
  batch_count    INT           NOT NULL DEFAULT 0 COMMENT '有效批次数',
  last_fill_date DATE          NULL COMMENT '有效批次里最晚的填写时间',
  created_by     VARCHAR(32)   NOT NULL COMMENT '创建人工号',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '创建人姓名',
  created_at     DATETIME      NOT NULL,
  updated_by     VARCHAR(32)   NULL COMMENT '最后修改人工号（生成、作废、结单、恢复）',
  updated_name   VARCHAR(64)   NULL,
  updated_at     DATETIME      NULL,
  PRIMARY KEY (pi_no),
  KEY ix_rpt_plt_pi_customer (customer_code, pi_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='0832托号登记：订单 PI';

-- 0832托号登记的批次：每次「生成托号」一行，操作人就是登记的账户（created_by / created_name，取登录态，不手填）。
-- 作废只标 status = 0（不删行，留作追溯），同时把 live_batch / live_start 置空：唯一键只管有效批次，
-- 同一 PI 内有效批次的批次序号、起始托号都不会重复（程序算错时数据库最后把关），作废后下一批可沿用。
-- idem_key 由页面每次提交生成：重复提交（连点、网络重试）返回原批次
CREATE TABLE rpt_plt_batch (
  id             BIGINT        NOT NULL AUTO_INCREMENT,
  pi_no          VARCHAR(32)   NOT NULL COMMENT '订单 PI（rpt_plt_pi.pi_no）',
  batch_no       INT           NOT NULL COMMENT 'PI 内批次序号 1..n',
  site_code      VARCHAR(16)   NOT NULL COMMENT '生产部门名称（「组织管理 → 生产部门」，不超过 16 字）',
  fill_date      DATE          NOT NULL COMMENT '填写时间（页面默认当天，可补录）',
  qty            INT           NOT NULL COMMENT '托数（1～9999）',
  start_no       INT           NOT NULL COMMENT '起始托号',
  end_no         INT           NOT NULL COMMENT '结束托号（= 生成后本 PI 的累计托号）',
  status         TINYINT       NOT NULL DEFAULT 1 COMMENT '1 有效 / 0 已作废',
  live_batch     INT           NULL COMMENT '有效时 = batch_no，作废后为 NULL',
  live_start     INT           NULL COMMENT '有效时 = start_no，作废后为 NULL',
  idem_key       VARCHAR(64)   NOT NULL COMMENT '幂等键（页面每次提交生成）',
  created_by     VARCHAR(32)   NOT NULL COMMENT '操作人工号（登记的账户）',
  created_name   VARCHAR(64)   NOT NULL DEFAULT '' COMMENT '操作人姓名',
  created_at     DATETIME      NOT NULL,
  voided_by      VARCHAR(32)   NULL COMMENT '作废人工号',
  voided_name    VARCHAR(64)   NULL,
  voided_at      DATETIME      NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rpt_plt_batch_no (pi_no, live_batch),
  UNIQUE KEY uk_rpt_plt_batch_start (pi_no, live_start),
  UNIQUE KEY uk_rpt_plt_batch_idem (idem_key),
  KEY ix_rpt_plt_batch_pi (pi_no, status, batch_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='0832托号登记：批次';


-- 登记管理 · 报告命名排号（模块 report，2026-12-18）：给电子档测试报告排名称，
-- 默认为 工厂位置-产品文件类型-模式类型-周-年-流水号（如 AD-ENT-SM-51-26-1）；各段可不写进名称、可换顺序，可加月、日、自定义。
-- 流水号按名称里有的「工厂位置、年、月、周、日」各自从 1 起、系统自增，也可手动填；名称不可重复。
-- 与号池、MES 接口无关：不读写 SN 的表。所有页面账户都可查看、新增、维护下拉选项。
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

-- 流水号计数器：每个「工厂位置 + 年 + 月 + 周 + 日」一行（名称里没有的为空串 / 0），last_no 是已排到的最大流水号。
-- 排号时在事务里先锁这一行：同一行串行，不同行互不阻塞
CREATE TABLE rpt_rn_seq (
  location      VARCHAR(16)   NOT NULL COMMENT '工厂位置',
  year_no       SMALLINT      NOT NULL COMMENT '年（4 位；名称里有周、没有月日时为 ISO 周所属的年）',
  month_no      TINYINT       NOT NULL DEFAULT 0 COMMENT '月（0 为不按月计数）',
  week_no       TINYINT       NOT NULL COMMENT '周（ISO 周 1～53）',
  day_no        TINYINT       NOT NULL DEFAULT 0 COMMENT '日（0 为不按日计数）',
  last_no       INT           NOT NULL DEFAULT 0 COMMENT '已排到的最大流水号',
  updated_at    DATETIME      NOT NULL,
  PRIMARY KEY (location, year_no, month_no, week_no, day_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin COMMENT='报告命名排号：流水号计数器（行锁对象）';

-- 报告名称：每次「新增」一行。作废只标 status = 0（不删行），名称与流水号不回收、不再使用（名称不可重复）。
-- 唯一键：名称；位置 + 年 + 月 + 周 + 日 + 流水号（程序算错时数据库最后把关）；幂等键（重复提交返回原记录）
CREATE TABLE rpt_rn_report (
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

INSERT INTO rpt_rn_option(kind, code, enabled, sort_no, created_by, created_at) VALUES
  ('location', 'AD', 1, 1, 'system', UTC_TIMESTAMP()),
  ('location', '81', 1, 2, 'system', UTC_TIMESTAMP()),
  ('location', '82', 1, 3, 'system', UTC_TIMESTAMP()),
  ('mode', 'SM', 1, 1, 'system', UTC_TIMESTAMP()),
  ('mode', 'MM', 1, 2, 'system', UTC_TIMESTAMP());
