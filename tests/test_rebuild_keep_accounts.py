"""devtools/rebuild_keep_accounts：保留账户与登记表、按 V1 重建其他表。用单独的库，不碰集成测试的会话库。"""

from __future__ import annotations

import pymysql
import pytest

from app.db.migrate import HISTORY, HISTORY_DDL, migrations
from devtools import rebuild_keep_accounts as rk
from tests.conftest import DB, mysql_available, raw_conn

REBUILD_DB = DB + "_rebuild"

pytestmark = pytest.mark.skipif(not mysql_available(), reason="MySQL 不可用")

NOW = "2026-11-01 00:00:00"

#: 登记管理的表：SN号登记 5 张 + 0832箱号登记 2 张（2026-12-15）+ 0832托号登记 2 张（2026-12-17，复制 0832箱号登记，
#: 都在 V1）+ 报告命名排号 3 张（2026-12-18，也在 V1），重建时都搬数据
RPT = [
    "rpt_box_batch",
    "rpt_box_pi",
    "rpt_plt_batch",
    "rpt_plt_pi",
    "rpt_register",
    "rpt_register_change",
    "rpt_register_col",
    "rpt_register_commit",
    "rpt_register_release",
    # 报告命名排号（2026-12-18，V1）
    "rpt_rn_option",
    "rpt_rn_report",
    "rpt_rn_seq",
]


def _history(c) -> None:
    """迁移记录：当前全部建表脚本都已执行（V1 及之后的增量脚本），校验和是旧的（12345 + 版本序号），
    重建后应改成当前的。"""
    c.execute(HISTORY_DDL)
    for rank, m in enumerate(migrations(), 1):
        c.execute(
            f"INSERT INTO {HISTORY} VALUES (%s,%s,%s,'SQL',%s,%s,'appuser',NOW(),10,1)",
            (rank, m.version, m.description, m.script, 12345 + rank),
        )


def _rows(c, table: str) -> list[tuple]:
    # 按主键排（rpt_box_pi、rpt_plt_pi 的主键是 pi_no；报告命名排号的选项、计数器是联合主键；其他登记表是 id）
    key = {
        "rpt_box_pi": "pi_no",
        "rpt_plt_pi": "pi_no",
        "rpt_rn_option": "kind, code",
        "rpt_rn_seq": "location, year_no, week_no",
    }.get(table, "id")
    c.execute(f"SELECT * FROM `{table}` ORDER BY {key}")
    return [tuple(r.values()) for r in c.fetchall()]


def _build_old_db(c) -> None:
    """按 V1 建库后模拟「测试阶段的旧库」：业务表结构有变、有旧表、有账户、登记表和业务数据、V1 校验和是旧的。"""
    c.execute(f"DROP DATABASE IF EXISTS {REBUILD_DB}")
    c.execute(f"CREATE DATABASE {REBUILD_DB} CHARACTER SET utf8mb4")
    c.execute(f"USE {REBUILD_DB}")
    for m in migrations():
        for s in m.statements():
            c.execute(s)
    _history(c)
    # 旧结构：号池多一列、导入表少一列、旧版本留下的表
    c.execute("ALTER TABLE sn_item ADD COLUMN old_col INT NULL")
    c.execute("ALTER TABLE sn_import_item DROP COLUMN serial_text")
    c.execute("CREATE TABLE sn_batch (id INT PRIMARY KEY) ENGINE=InnoDB")
    c.execute("INSERT INTO sn_batch VALUES (1)")
    # 账户、组织、金蝶连接
    c.execute(
        "INSERT INTO sn_factory(factory_code, factory_name, mes_enabled, mes_url, created_at, updated_at) "
        "VALUES ('110', '一厂', 1, 'http://mes/110', %s, %s)",
        (NOW, NOW),
    )
    for emp, role, org in (("admin", "admin", None), ("op1", "operator", None), ("mes110", "mes", "110")):
        c.execute(
            "INSERT INTO sn_user(emp_no, name, role, factory_code, password_hash, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, 'h', %s, %s)",
            (emp, emp, role, org, NOW, NOW),
        )
    c.execute("INSERT INTO sn_user_factory(user_id, factory_code) SELECT id, '110' FROM sn_user WHERE emp_no='op1'")
    # 业务数据与序号
    c.execute("INSERT INTO sn_seq(name, val) VALUES ('PS-110-20261101', 7), ('PL-110-20261101', 2), ('#daily', 9)")
    c.execute("UPDATE sn_sync_state SET last_message = 'old'")
    # 登记表：3 行删掉最后一行（自增值已到 4，删掉的 id 3 后退 / 恢复时要按原 id 写回）、新增列、提交、改动、发布版本
    c.execute(
        "INSERT INTO rpt_register(order_text, year_no, factory_code, ext, ver, created_by, created_name, created_at, "
        "updated_by, updated_name, updated_at) VALUES "
        "('PO-1', 2026, '110', JSON_OBJECT('c1', '红'), 3, 'op1', '操作员', %s, 'admin', '管理员', %s), "
        "('PO-2', NULL, NULL, NULL, 1, 'op1', '', %s, NULL, NULL, NULL), "
        "('PO-3', NULL, NULL, NULL, 1, 'op1', '', %s, NULL, NULL, NULL)",
        (NOW, NOW, NOW, NOW),
    )
    c.execute("DELETE FROM rpt_register WHERE order_text = 'PO-3'")
    c.execute(
        "INSERT INTO rpt_register_col(label, after_key, created_by, created_at) "
        "VALUES ('颜色', 'order_text', 'op1', %s)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO rpt_register_commit(kind, summary, row_id, n_changes, created_by, created_at) "
        "VALUES ('ROW_DELETE', '删除 PO-3', 3, 1, 'op1', %s)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO rpt_register_change(commit_id, entity, entity_id, before_json, after_json) "
        "VALUES (1, 'row', 3, JSON_OBJECT('order_text', 'PO-3'), NULL)"
    )
    c.execute(
        "INSERT INTO rpt_register_release(name, commit_id, created_by, created_at) VALUES ('基线', 1, 'admin', %s)",
        (NOW,),
    )
    # 0832箱号登记：一张 PI，两批（第 2 批已作废，作废的行也要原样搬过去）
    c.execute(
        "INSERT INTO rpt_box_pi(pi_no, customer_code, status, max_box_no, batch_count, last_fill_date, created_by, "
        "created_at) VALUES ('0832-2534', '0832', 1, 30, 1, '2026-12-02', 'op1', %s)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO rpt_box_batch(pi_no, batch_no, site_code, fill_date, qty, start_no, end_no, status, "
        "live_batch, live_start, idem_key, created_by, created_name, created_at) VALUES "
        "('0832-2534', 1, 'X2-VN', '2026-12-02', 30, 1, 30, 1, 1, 1, 'k1', 'op1', '谢倩', %s), "
        "('0832-2534', 2, 'X3-VN', '2026-12-04', 65, 31, 95, 0, NULL, NULL, 'k2', 'op1', '谢倩', %s)",
        (NOW, NOW),
    )
    # 0832托号登记（2026-12-17，同 0832箱号登记）：一张 PI，一批
    c.execute(
        "INSERT INTO rpt_plt_pi(pi_no, customer_code, status, max_pallet_no, batch_count, last_fill_date, created_by, "
        "created_at) VALUES ('0832-2534', '0832', 1, 12, 1, '2026-12-17', 'op1', %s)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO rpt_plt_batch(pi_no, batch_no, site_code, fill_date, qty, start_no, end_no, status, "
        "live_batch, live_start, idem_key, created_by, created_name, created_at) VALUES "
        "('0832-2534', 1, '包装一部', '2026-12-17', 12, 1, 12, 1, 1, 1, 'p1', 'op1', '谢倩', %s)",
        (NOW,),
    )


@pytest.fixture
def cur():
    with raw_conn(None) as conn, conn.cursor() as c:
        _build_old_db(c)
        yield c
        c.execute(f"DROP DATABASE IF EXISTS {REBUILD_DB}")


def test_rebuild_keeps_accounts_and_rebuilds_others(cur) -> None:
    plan = rk.inspect(cur)
    assert rk.problems(plan) == []
    assert plan.diffs == {}
    assert "sn_item" in plan.drop and "sn_import_item" in plan.drop and "sn_batch" in plan.obsolete
    assert not set(rk.KEEP) & set(plan.drop)
    assert [r["name"] for r in plan.seq_rows] == ["PL-110-20261101", "PS-110-20261101"]
    # 登记表（SN号登记 5 张、0832箱号登记 2 张、0832托号登记 2 张）都搬数据，不按空表重建
    assert sorted(plan.carry) == RPT
    register = {t: _rows(cur, t) for t in RPT}

    rk.execute(cur, plan)

    after = rk.inspect(cur)
    assert rk.problems(after) == []
    v1_tables = [t for t, _ in after.creates]
    assert sorted(after.existing) == sorted(v1_tables)
    sql = dict(after.creates)
    # 重建过的表结构与 V1 一致
    assert rk.diff_table(cur, "sn_item", sql["sn_item"]) == []
    assert rk.diff_table(cur, "sn_import_item", sql["sn_import_item"]) == []
    # 账户、组织原样
    cur.execute("SELECT emp_no, role, factory_code FROM sn_user ORDER BY emp_no")
    assert [(r["emp_no"], r["role"], r["factory_code"]) for r in cur.fetchall()] == [
        ("admin", "admin", None),
        ("mes110", "mes", "110"),
        ("op1", "operator", None),
    ]
    cur.execute("SELECT COUNT(*) n FROM sn_user_factory")
    assert cur.fetchone()["n"] == 1
    cur.execute("SELECT mes_url FROM sn_factory")
    assert cur.fetchone()["mes_url"] == "http://mes/110"
    # 登记表一行不差（id、内容、创建 / 修改人与时间、版本），结构与 V1 一致
    assert {t: _rows(cur, t) for t in RPT} == register
    assert all(rk.diff_table(cur, t, sql[t], after.alters.get(t)) == [] for t in RPT)
    # 批次号序号写回，其他序号清掉；订单同步状态回到初始一行；号池等业务表清空
    cur.execute("SELECT name, val FROM sn_seq ORDER BY name")
    assert [(r["name"], r["val"]) for r in cur.fetchall()] == [("PL-110-20261101", 2), ("PS-110-20261101", 7)]
    cur.execute("SELECT id, last_message FROM sn_sync_state")
    assert [(r["id"], r["last_message"]) for r in cur.fetchall()] == [(1, "")]
    # 迁移记录：各建表脚本（V1 及之后的增量脚本）的校验和改成当前脚本的
    cur.execute(f"SELECT version, checksum FROM {HISTORY} ORDER BY installed_rank")
    assert [(r["version"], r["checksum"]) for r in cur.fetchall()] == [(m.version, m.checksum()) for m in migrations()]
    # 比对、搬数据用的临时表不留
    cur.execute("SHOW TABLES LIKE 'tmp\\_rebuild\\_%'")
    assert cur.fetchall() == ()
    # 自增值不回退：删掉的 id 3 不给新行（后退 / 恢复时按原 id 写回 PO-3 不冲突）
    cur.execute("INSERT INTO rpt_register(order_text, created_by, created_at) VALUES ('PO-4', 'op1', NOW())")
    assert cur.lastrowid == 4


def test_refuses_when_kept_table_differs(cur) -> None:
    cur.execute("ALTER TABLE sn_user ADD COLUMN nickname VARCHAR(10) NULL")
    cur.execute("ALTER TABLE sn_factory DROP INDEX `PRIMARY`, ADD UNIQUE KEY ux_code (factory_code)")
    plan = rk.inspect(cur)
    bad = rk.problems(plan)
    assert set(plan.diffs) == {"sn_user", "sn_factory"}
    assert any("sn_user 与 V1 结构不一致" in b and "nickname" in b for b in bad)
    assert any("sn_factory" in b and "PRIMARY" in b for b in bad)
    # 不保留 sn_factory 时可以执行：它也按 V1 重建
    plan2 = rk.inspect(cur, ("sn_user", "sn_user_factory", "sn_k3_config"))
    assert "sn_factory" in plan2.drop and "sn_factory" not in plan2.diffs


def test_missing_kept_table_is_created(cur) -> None:
    cur.execute("DROP TABLE sn_k3_config")
    plan = rk.inspect(cur)
    assert rk.problems(plan) == []
    assert "sn_k3_config" in plan.create
    rk.execute(cur, plan)
    cur.execute("SHOW TABLES LIKE 'sn_k3_config'")
    assert cur.fetchall() != ()


def test_refuses_without_history(cur) -> None:
    cur.execute(f"DROP TABLE {HISTORY}")
    assert any(HISTORY in b for b in rk.problems(rk.inspect(cur)))


def test_refuses_until_latest_migration_applied(cur) -> None:
    """库还没执行最新的建表脚本（代码已更新、服务还没启动过）：先启动一次再重建，否则重建出的表与迁移记录对不上。
    只给这一条（表结构等库到了当前脚本再比）。迁移记录里先放一行基线（版本 0），删掉最新脚本那行后记录不为空。"""
    last = migrations()[-1].version
    cur.execute(
        f"INSERT INTO {HISTORY} VALUES (0,'0','<< Flyway Baseline >>','BASELINE','<< Flyway Baseline >>',NULL,"
        "'appuser',NOW(),0,1)"
    )
    cur.execute(f"DELETE FROM {HISTORY} WHERE version = %s", (last,))
    bad = rk.problems(rk.inspect(cur))
    assert len(bad) == 1 and f"还没执行 V{last}" in bad[0] and "启动一次" in bad[0], bad
    # 库比代码新（有当前建表脚本没有的迁移）也不执行
    cur.execute(f"INSERT INTO {HISTORY} VALUES (9,'99','future','SQL','V99__x.sql',1,'appuser',NOW(),1,1)")
    assert any("V99" in b and "库比代码新" in b for b in rk.problems(rk.inspect(cur)))


def test_refuses_leftover_of_failed_carry(cur) -> None:
    """上次搬登记表中途失败（原表还叫 tmp_rebuild_old_<表>，新表已建好）：不执行、给出恢复的 SQL；
    直接执行也不会删掉留下的原数据（改名撞上它就报错停下）。"""
    cur.execute("RENAME TABLE rpt_register TO tmp_rebuild_old_rpt_register")
    cur.execute(dict(rk.v1()[0])["rpt_register"])
    plan = rk.inspect(cur)
    assert plan.leftover == ["tmp_rebuild_old_rpt_register"]
    bad = rk.problems(plan)
    assert any(
        "tmp_rebuild_old_rpt_register" in b and "RENAME TABLE `tmp_rebuild_old_rpt_register` TO `rpt_register`" in b
        for b in bad
    ), bad
    with pytest.raises(pymysql.MySQLError):
        rk.execute(cur, plan)
    cur.execute("SELECT COUNT(*) n FROM tmp_rebuild_old_rpt_register")
    assert cur.fetchone()["n"] == 2
    cur.execute("SELECT COUNT(*) n FROM sn_item")
    assert cur.fetchone()["n"] == 0 and "sn_batch" in rk.inspect(cur).existing, "登记表搬不过去时其他表也没动"


def test_keep_only_account_tables(capsys) -> None:
    """只有两种重建方式：--keep 只能从账户相关的 4 张表里选（sn_user、sn_user_factory 必须保留），
    写别的表（如订单快照）直接拒绝，不连库、不改库。"""
    assert rk.main(["--keep", "sn_user,sn_user_factory,sn_prd_mo"]) == 2
    out = capsys.readouterr().out
    assert "不能保留 sn_prd_mo" in out and "登记表总会保留" in out
    assert rk.main(["--keep", "sn_factory"]) == 2
    assert "必须包含 sn_user、sn_user_factory" in capsys.readouterr().out


def test_only_report_removed(capsys) -> None:
    """原 8.2.1 的 --only-report 已去掉：照旧文档写了它时直接拒绝、不连库，不会按 6.3 清空 sn_ 表。"""
    assert rk.main(["--only-report", "--yes"]) == 2
    out = capsys.readouterr().out
    assert "已去掉" in out and "8.2.1" in out and "什么也没改" in out


# ---------------------------------------------------------------------- 旧结构的登记表（2026-12-08 之前建的库）

OLD_REGISTER = """CREATE TABLE rpt_register (
  id BIGINT NOT NULL AUTO_INCREMENT, order_text VARCHAR(500) NOT NULL, label_text VARCHAR(500) NOT NULL DEFAULT '',
  line_text VARCHAR(255) NOT NULL DEFAULT '', description VARCHAR(500) NOT NULL DEFAULT '',
  due_text VARCHAR(64) NOT NULL DEFAULT '', qc_sent_text VARCHAR(64) NOT NULL DEFAULT '',
  qc_ok_text VARCHAR(64) NOT NULL DEFAULT '', follow_text VARCHAR(64) NOT NULL DEFAULT '',
  remark VARCHAR(500) NOT NULL DEFAULT '', ver INT NOT NULL DEFAULT 1, created_by VARCHAR(32) NOT NULL,
  created_name VARCHAR(64) NOT NULL DEFAULT '', created_at DATETIME NOT NULL, updated_by VARCHAR(32) NULL,
  updated_name VARCHAR(64) NULL, updated_at DATETIME NULL, PRIMARY KEY (id),
  KEY ix_rpt_register_created (created_at), KEY ix_rpt_register_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""


@pytest.fixture
def report_cur():
    """rpt_register 是加年度、新增列之前的旧结构（有数据），没有 rpt_register_col 等，另有一张 V1 已没有的 rpt_ 旧表；
    sn_ 表与 V1 相同且有数据。"""
    with raw_conn(None) as conn, conn.cursor() as c:
        c.execute(f"DROP DATABASE IF EXISTS {REBUILD_DB}")
        c.execute(f"CREATE DATABASE {REBUILD_DB} CHARACTER SET utf8mb4")
        c.execute(f"USE {REBUILD_DB}")
        for m in migrations():
            for s in m.statements():
                # 登记表都不建（V1 里报告命名排号的默认下拉选项 INSERT INTO rpt_rn_option 也跳过）
                if not s.startswith(("CREATE TABLE rpt_", "INSERT INTO rpt_", "ALTER TABLE rpt_")):
                    c.execute(s)
        c.execute(OLD_REGISTER)
        c.execute("CREATE TABLE rpt_old (id INT PRIMARY KEY) ENGINE=InnoDB")
        _history(c)
        c.execute(
            "INSERT INTO sn_user(emp_no, name, role, factory_code, password_hash, created_at, updated_at) "
            "VALUES ('admin', 'admin', 'admin', NULL, 'h', %s, %s)",
            (NOW, NOW),
        )
        c.execute("INSERT INTO sn_seq(name, val) VALUES ('PS-110-20261101', 7), ('#daily', 9)")
        c.execute("UPDATE sn_sync_state SET last_message = 'old'")
        c.execute(
            "INSERT INTO rpt_register(id, order_text, remark, ver, created_by, created_name, created_at, updated_by, "
            "updated_at) VALUES (5, 'PO-5', '刘', 3, 'u1', '张三', %s, 'u2', %s), (9, 'PO-9', '', 1, 'u1', '', %s, "
            "NULL, NULL)",
            (NOW, NOW, NOW),
        )
        yield c
        c.execute(f"DROP DATABASE IF EXISTS {REBUILD_DB}")


def test_carries_register_from_old_structure(report_cur) -> None:
    """登记表是旧结构时也保留：按 V1 建新表，同名字段搬过去，新字段为空；缺的登记表按 V1 新建，V1 已没有的删除。"""
    cur = report_cur
    plan = rk.inspect(cur)
    assert rk.problems(plan) == [] and plan.diffs == {}
    assert plan.carry == ["rpt_register"] and plan.obsolete == ["rpt_old"]
    assert [r["name"] for r in plan.seq_rows] == ["PS-110-20261101"]
    assert {"rpt_register_change", "rpt_register_col", "rpt_register_commit", "rpt_register_release"} <= set(
        plan.create
    ) - set(plan.existing)

    rk.execute(cur, plan)

    after = rk.inspect(cur)
    assert rk.problems(after) == []
    assert sorted(after.existing) == sorted(t for t, _ in after.creates)
    sql = dict(after.creates)
    assert rk.diff_table(cur, "rpt_register", sql["rpt_register"]) == []
    # 增量脚本改过的表：新建时改表语句一起执行（字段、索引与正常升级的库相同）
    for t in ("rpt_rn_report", "rpt_rn_seq"):
        assert after.alters[t] and rk.diff_table(cur, t, sql[t], after.alters[t]) == []
        assert rk.diff_table(cur, t, sql[t]), "只按 V1 建会缺增量脚本加的字段"
    # 登记表的数据原样搬过来（id、创建 / 修改人与时间、版本不变），新字段为空
    cur.execute(
        "SELECT id, order_text, remark, ver, created_by, created_name, updated_by, year_no, factory_code, ext "
        "FROM rpt_register ORDER BY id"
    )
    assert [tuple(r.values()) for r in cur.fetchall()] == [
        (5, "PO-5", "刘", 3, "u1", "张三", "u2", None, None, None),
        (9, "PO-9", "", 1, "u1", "", None, None, None, None),
    ]
    cur.execute("INSERT INTO rpt_register(order_text, created_by, created_at) VALUES ('new', 'x', NOW())")
    assert cur.lastrowid == 10, "自增从原表的自增值继续"
    # 其他 sn_ 表照 6.3 重建：序号只写回批次号的，同步状态回到初始一行
    cur.execute("SELECT name, val FROM sn_seq ORDER BY name")
    assert [(r["name"], r["val"]) for r in cur.fetchall()] == [("PS-110-20261101", 7)]
    cur.execute("SELECT last_message FROM sn_sync_state")
    assert cur.fetchone()["last_message"] == ""
    cur.execute(f"SELECT version, checksum FROM {HISTORY} ORDER BY installed_rank")
    assert [(r["version"], r["checksum"]) for r in cur.fetchall()] == [(m.version, m.checksum()) for m in migrations()]
    cur.execute("SHOW TABLES LIKE 'tmp\\_rebuild\\_%'")
    assert cur.fetchall() == ()
