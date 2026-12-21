"""上线迁移脚本 ops/go_live/go_live.sh（运维手册第 4 章，整库迁移）：在真实 MySQL 上按手册的顺序跑一遍。

为了不受其他用例的数据影响，另建两个库：
- 源库（模拟 sn_test）：按建表脚本建空库，再把整个测试库（各用例造的账户、规则、号、删号存档等）逐表复制进去，
  外加登记管理的数据（不该带过去）；
- 目标库（模拟 sn_prod）：按建表脚本建空库，放系统管理员、操作日志用到的单号序列等，即正式库首次启动后的样子。
脚本通过 GO_LIVE_MYSQL 连本地测试 MySQL；没有 mysql 命令行客户端时跳过。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DB, PASSWORD, USER, _host_port, ok, raw_conn, uid
from test_delete import P, mk

from app.db.migrate import migrations

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "go_live" / "go_live.sh"
SRC, DST = f"{DB}_golive_src", f"{DB}_golive_dst"

pytestmark = pytest.mark.skipif(shutil.which("mysql") is None, reason="需要 mysql 命令行客户端")


def go(*args: str, extra: bool = True) -> subprocess.CompletedProcess:
    h, p = _host_port()
    env = {**os.environ, "GO_LIVE_MYSQL": f"mysql -h {h} -P {p} -u {USER}", "MYSQL_PWD": PASSWORD}
    more = ["--src", SRC, "--dst", DST] if extra else []
    return subprocess.run(
        ["bash", str(SCRIPT), *args, *more], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )


def fresh(name: str) -> None:
    """按全部建表脚本建空库（与正式库首次启动时相同）。"""
    c = raw_conn(None)
    with c.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {name}")
        cur.execute(f"CREATE DATABASE {name}")
    c.close()
    c = raw_conn(name)
    with c.cursor() as cur:
        for mig in migrations():
            for stmt in mig.statements():
                cur.execute(stmt)
    c.close()


def run(conn, s: str, *args) -> None:
    with conn.cursor() as cur:
        cur.execute(s, args or None)


def one(conn, s: str, *args):
    with conn.cursor() as cur:
        cur.execute(s, args or None)
        row = cur.fetchone()
        return None if row is None else next(iter(row.values()))


def tables(conn, schema: str) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT table_name t FROM information_schema.tables WHERE table_schema = %s AND table_type = 'BASE TABLE' "
            "ORDER BY table_name",
            (schema,),
        )
        return [r["t"] for r in cur.fetchall()]


def auto_inc(conn, schema: str, table: str) -> int:
    run(conn, "SET SESSION information_schema_stats_expiry = 0")
    return int(
        one(
            conn,
            "SELECT auto_increment FROM information_schema.tables WHERE table_schema = %s AND table_name = %s",
            schema,
            table,
        )
        or 1
    )


@pytest.fixture
def dbs(w, sql):
    """造数据（测试库里），建源库（整个测试库）、目标库（正式库首次启动后）；返回本用例的标识。"""
    org, pi, bill = mk(w, ("M1", 3), ("M2", 4), ("M3", 2))
    ok(w.bind_pi(pi, w.rule(P(), with_length=False)))
    w.user(uid("OP")[:16], "operator", None, [org])
    w.generate(pi)
    w.allocate(pi, lines=[(bill, 2)])
    # 删最后一段：删号存档里的号池 id 比号池现存的都大，正式库的自增值要接着测试库，不能再给新号
    ok(w.delete(pi, lines=[(bill, 3)], reason="go-live test"))
    prefix = sql.scalar("SELECT prefix FROM sn_pi_rule WHERE pi_no = %s", pi)

    fresh(SRC)
    fresh(DST)
    c = raw_conn(None)
    # 源库 = 整个测试库（建表记录不算）；自增值同测试库
    for t in tables(c, DB):
        if t == "flyway_schema_history":
            continue
        run(c, f"DELETE FROM {SRC}.{t}")
        run(c, f"INSERT INTO {SRC}.{t} SELECT * FROM {DB}.{t}")
        run(c, f"ALTER TABLE {SRC}.{t} AUTO_INCREMENT = {auto_inc(c, DB, t)}")
    # 登记管理（不迁移）：测试期排过号、加过选项
    run(c, f"INSERT INTO {SRC}.rpt_rn_seq VALUES ('AD', 2026, 51, 7, NOW())")
    run(
        c,
        f"INSERT INTO {SRC}.rpt_rn_option (kind, code, created_by, created_at) VALUES ('location', 'ZZ', 'x', NOW())",
    )
    # 目标库 = 正式库首次启动后：系统管理员（密码与测试库不同）、每日维护记号
    run(
        c,
        f"INSERT INTO {DST}.sn_user SELECT * FROM {SRC}.sn_user WHERE role = 'admin'",
    )
    run(c, f"UPDATE {DST}.sn_user SET password_hash = 'prod-hash'")
    run(c, f"INSERT INTO {DST}.sn_seq (name, val) VALUES ('#daily_maintain', 1)")
    c.close()
    yield {"pi": pi, "bill": bill, "prefix": prefix}
    c = raw_conn(None)
    run(c, f"DROP DATABASE IF EXISTS {SRC}")
    run(c, f"DROP DATABASE IF EXISTS {DST}")
    c.close()


def copied(c) -> list[str]:
    return [t for t in tables(c, DST) if not t.startswith("rpt_") and t != "flyway_schema_history"]


def test_go_live_whole_db(dbs):
    """check → run → verify：除登记管理外整库复制，行数、自增值与测试库相同；正式库原有的系统管理员被替换；
    登记管理不动；再执行被 [2b] 拦下。脚本不管备份：没有备份参数，run 不看备份文件。"""
    c = raw_conn(None)
    rpt_before = {t: one(c, f"SELECT COUNT(*) FROM {DST}.{t}") for t in tables(c, DST) if t.startswith("rpt_")}

    r = go("check")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "检查通过" in r.stdout and "要复制的表" in r.stdout
    r = go("verify")
    assert r.returncode == 1 and "[4a] sn_item：" in r.stdout, r.stdout

    r = go("run", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "已提交" in r.stdout and "自增值已对齐" in r.stdout and "核对通过" not in r.stdout
    assert r.stdout.rstrip().endswith("完成。按运维手册 4.3 第 7 步起继续。"), r.stdout

    for t in copied(c):
        assert one(c, f"SELECT COUNT(*) FROM {DST}.{t}") == one(c, f"SELECT COUNT(*) FROM {SRC}.{t}"), t
        assert auto_inc(c, DST, t) >= auto_inc(c, SRC, t), t
    # 号、删号存档、前缀最大号原样
    p = dbs["prefix"]
    for q in (
        "SELECT GROUP_CONCAT(sn ORDER BY id) FROM {}.sn_item WHERE seq_prefix = %s",
        "SELECT GROUP_CONCAT(sn ORDER BY id) FROM {}.sn_item_deleted WHERE seq_prefix = %s",
        "SELECT last_seq_dec FROM {}.sn_prefix_counter WHERE prefix = %s",
    ):
        assert one(c, q.format(DST), p) == one(c, q.format(SRC), p), q
    assert one(c, f"SELECT last_seq_dec FROM {DST}.sn_prefix_counter WHERE prefix = %s", p) == 7
    # 删号存档里的号池 id 不再给新号
    assert auto_inc(c, DST, "sn_item") > one(c, f"SELECT MAX(id) FROM {DST}.sn_item_deleted")
    # 账户换成测试库的（系统管理员的密码也是测试库的）；正式库原有的单号序列行被替换
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_user WHERE password_hash = 'prod-hash'") == 0
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_seq WHERE name = '#daily_maintain' AND val = 1") == 0
    # 登记管理不动：测试库的排号、选项没带过去，正式库的默认选项还在
    rpt_after = {t: one(c, f"SELECT COUNT(*) FROM {DST}.{t}") for t in tables(c, DST) if t.startswith("rpt_")}
    assert rpt_after == rpt_before and rpt_after["rpt_rn_option"] > 0
    assert one(c, f"SELECT COUNT(*) FROM {DST}.rpt_rn_option WHERE code = 'ZZ'") == 0
    assert one(c, f"SELECT COUNT(*) FROM {DST}.rpt_rn_seq") == 0

    r = go("verify")
    assert r.returncode == 0 and r.stdout.rstrip().endswith("核对通过。"), r.stdout
    # 已复制过：再执行被 [2b] 拦下，正式库不改
    r = go("run", "--yes")
    assert r.returncode == 1 and "[2b] 正式库 sn_item 已有" in r.stdout and "已提交" not in r.stdout, r.stdout
    assert "[2b] 正式库 sn_user（系统管理员之外） 已有" in r.stdout
    c.close()


def test_go_live_structure_differs(dbs):
    """测试库按旧版建表脚本建（少索引、字段长度不同、多一张表）：[2a] 逐项报出，run 不执行。"""
    c = raw_conn(None)
    run(c, f"ALTER TABLE {SRC}.sn_item DROP INDEX ix_item_holder")
    run(c, f"ALTER TABLE {SRC}.sn_rule MODIFY rule_name VARCHAR(100) NOT NULL")
    run(c, f"CREATE TABLE {SRC}.sn_old_only (id INT PRIMARY KEY)")
    r = go("run", "--yes")
    assert r.returncode == 1, r.stdout
    assert "[2a] 正式库的索引在测试库没有或定义不同：sn_item 索引 ix_item_holder" in r.stdout
    assert "[2a] 测试库的字段在正式库没有或定义不同：sn_rule 第 3 列 rule_name varchar(100)" in r.stdout
    assert "[2a] 只在测试库有：表 sn_old_only" in r.stdout
    assert "已提交" not in r.stdout
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_item") == 0
    c.close()


def test_go_live_dst_not_started(dbs):
    """正式库还没建表：只报 [P1]，不报一长串结构差异。"""
    c = raw_conn(None)
    run(c, f"DROP DATABASE {DST}")
    run(c, f"CREATE DATABASE {DST}")
    r = go("check")
    assert r.returncode == 1 and "[P1] 正式库还没有建表" in r.stdout, r.stdout
    assert "[2a]" not in r.stdout
    c.close()


def test_go_live_rolls_back_on_error(dbs):
    """复制中途出错（这里用触发器让写账户表失败）：整体回滚，正式库已清掉的表、原有的系统管理员都恢复。"""
    c = raw_conn(None)
    run(
        c,
        f"CREATE TRIGGER {DST}.golive_fail BEFORE INSERT ON {DST}.sn_user FOR EACH ROW "
        "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'golive test'",
    )
    r = go("run", "--yes")
    assert r.returncode == 1 and "事务已回滚，正式库没有改动" in r.stdout and "golive test" in r.stdout, r.stdout
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_item") == 0
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_prefix_counter") == 0
    assert one(c, f"SELECT password_hash FROM {DST}.sn_user WHERE role = 'admin'") == "prod-hash"
    assert one(c, f"SELECT val FROM {DST}.sn_seq WHERE name = '#daily_maintain'") == 1
    c.close()


def test_go_live_verify_reports_later_change(dbs):
    """复制后测试库又改过（测试环境没停又出号、建批次）：verify 报 [4a]。"""
    r = go("run", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    c = raw_conn(None)
    run(c, f"INSERT INTO {SRC}.sn_seq (name, val) VALUES (%s, 1)", "PS-" + uid("X")[:20])
    r = go("verify")
    assert r.returncode == 1 and "[4a] sn_seq：" in r.stdout, r.stdout
    c.close()


def test_go_live_args():
    assert go("copy", extra=False).returncode == 2
    assert go(extra=False).returncode == 2
    assert go("check", "--src", "a;b", extra=False).returncode == 2
    assert go("check", "--src", "x", "--dst", "x", extra=False).returncode == 2
    r = go("--help", extra=False)
    assert r.returncode == 0 and "go_live.sh check" in r.stdout and "退出码" in r.stdout
