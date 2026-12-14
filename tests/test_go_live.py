"""上线迁移脚本 ops/go_live/go_live.sh（运维手册 7.1 账户、7.2 规则）：在真实 MySQL 上按手册的顺序跑一遍。

为了不受其他用例的数据影响，另建两个库：
- 源库（模拟 sn_test）：按建表脚本建空库，只放本用例造的账户、组织、规则和号（从测试库按条件复制）；
- 目标库（模拟 sn_prod）：按建表脚本建空库，放系统管理员与从金蝶同步来的组织（MES 配置为空），即正式库首次启动后的样子。
脚本通过 GO_LIVE_MYSQL 连本地测试 MySQL；没有 mysql 命令行客户端时跳过。"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from conftest import DB, PASSWORD, USER, _host_port, m, ok, raw_conn, uid
from test_prefix_floor import P, custom, mk

from app.db.migrate import migrations

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "go_live" / "go_live.sh"
SRC, DST = f"{DB}_golive_src", f"{DB}_golive_dst"

pytestmark = pytest.mark.skipif(shutil.which("mysql") is None, reason="需要 mysql 命令行客户端")


def go(*args: str, backup: Path | None = None) -> subprocess.CompletedProcess:
    h, p = _host_port()
    env = {**os.environ, "GO_LIVE_MYSQL": f"mysql -h {h} -P {p} -u {USER}", "MYSQL_PWD": PASSWORD}
    extra = ["--src", SRC, "--dst", DST] + (["--backup", str(backup)] if backup else [])
    return subprocess.run(
        ["bash", str(SCRIPT), *args, *extra], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL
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


def copy(conn, table: str, where: str, *args) -> None:
    with conn.cursor() as cur:
        cur.execute(f"INSERT IGNORE INTO {SRC}.{table} SELECT * FROM {DB}.{table} WHERE {where}", args or None)


def one(conn, s: str, *args):
    with conn.cursor() as cur:
        cur.execute(s, args or None)
        row = cur.fetchone()
        return None if row is None else next(iter(row.values()))


def backup_file(tmp_path: Path, db: str = DST, age: int = 0) -> Path:
    """模拟手册第 1 步的 mysqldump 备份（脚本只看文件头的库名、结尾的 Dump completed 与时间）。"""
    f = tmp_path / f"{db}_backup.sql"
    f.write_text(f"-- MySQL dump\n-- Host: 127.0.0.1    Database: {db}\n-- ----\n\n-- Dump completed on 2026-12-14\n")
    if age:
        t = time.time() - age
        os.utime(f, (t, t))
    return f


@pytest.fixture
def dbs(w, sql):
    """造数据（测试库里），再建源库、目标库；返回本用例的标识。"""
    a, b = uid("GA")[:10], uid("GB")[:10]
    w.org(a)
    w.org(b)
    w.enable_mes(a)
    op = uid("OP")[:16]
    w.user(op, "operator", None, [a, b])
    _, mes_emp = w.mes_account(a)
    # 第一 SN 前缀 p1、第二 SN 前缀 p2，各 5 枚
    _, pi, bill = mk(w, ("M1", 5), org=a)
    ok(w.api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    p1, p2 = P(), P()
    ok(w.select(pi, [(bill, 1)], custom=custom(p1)))
    ok(
        w.api.post(
            "/api/rules/line-select", m(pi_no=pi, lines=[m(bill_no=bill, seq=1)], custom=custom(p2), slot=2), w.admin
        )
    )
    w.generate(pi)

    fresh(SRC)
    fresh(DST)
    c = raw_conn(None)
    users = [op, mes_emp, "admin"]
    um = ",".join(["%s"] * len(users))
    copy(c, "sn_factory", "factory_code IN (%s, %s)", a, b)
    copy(c, "sn_user", f"emp_no IN ({um})", *users)
    with c.cursor() as cur:
        cur.execute(
            f"INSERT INTO {SRC}.sn_user_factory SELECT f.* FROM {DB}.sn_user_factory f JOIN {DB}.sn_user u "
            f"ON u.id = f.user_id WHERE u.emp_no IN ({um})",
            users,
        )
        cur.execute(f"INSERT INTO {SRC}.sn_seq (name, val) VALUES ('PS-20261214', 7)")
    rids = [
        r["id"] for r in sql.all("SELECT DISTINCT rule_id id FROM sn_rule_version WHERE prefix IN (%s, %s)", p1, p2)
    ]
    rm = ",".join(["%s"] * len(rids))
    copy(c, "sn_rule", f"id IN ({rm})", *rids)
    copy(c, "sn_rule_version", f"rule_id IN ({rm})", *rids)
    for t in ("sn_pi_rule", "sn_pi_rule2", "sn_pi_dual", "sn_pi_counter"):
        copy(c, t, "pi_no = %s", pi)
    for t in ("sn_bill_rule", "sn_bill_rule2", "sn_line_fill", "sn_line_count"):
        copy(c, t, "bill_no = %s", bill)
    for t in ("sn_prefix_counter", "sn_prefix_role"):
        copy(c, t, "prefix IN (%s, %s)", p1, p2)
    copy(c, "sn_item", "seq_prefix = %s", p1)
    copy(c, "sn_item_sub", "seq_prefix = %s", p2)
    # 目标库 = 正式库首次启动、从金蝶同步组织后：有系统管理员，组织没有 MES 配置
    with c.cursor() as cur:
        cur.execute(f"INSERT INTO {DST}.sn_user SELECT * FROM {SRC}.sn_user WHERE role = 'admin'")
        cur.execute(f"INSERT INTO {DST}.sn_factory SELECT * FROM {SRC}.sn_factory")
        cur.execute(
            f"UPDATE {DST}.sn_factory SET mes_url = '', mes_credential = '', mes_enabled = 0, "
            "cfg_status = 'UNCONFIGURED', cfg_tested = '', cfg_message = '', cfg_checked_at = NULL"
        )
    c.close()
    yield {"a": a, "op": op, "mes": mes_emp, "pi": pi, "p1": p1, "p2": p2}
    c = raw_conn(None)
    with c.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {SRC}")
        cur.execute(f"DROP DATABASE IF EXISTS {DST}")
    c.close()


def test_go_live_accounts_then_rules(dbs, tmp_path):
    """按手册顺序：账户（7.1）check → run → 规则（7.2）check → run；每步的检查、备份确认、核对都由脚本判断。"""
    c = raw_conn(None)
    users = f"SELECT COUNT(*) FROM {DST}.sn_user"

    # ---- 7.1 账户
    r = go("accounts", "check")
    assert r.returncode == 0 and "检查通过" in r.stdout, r.stdout + r.stderr
    r = go("accounts", "run", "--yes")
    assert r.returncode == 2 and "--same-secret" in r.stderr, "accounts run 必须写明 SN_SECRET 是否相同"
    r = go("accounts", "run", "--same-secret", "1", "--yes", backup=tmp_path / "none.sql")
    assert r.returncode == 1 and "没有备份文件" in r.stdout and one(c, users) == 1, r.stdout
    r = go("accounts", "run", "--same-secret", "1", "--yes", backup=backup_file(tmp_path, age=2 * 86400))
    assert r.returncode == 1 and "超过 24 小时" in r.stdout and one(c, users) == 1, r.stdout
    r = go("accounts", "run", "--same-secret", "1", "--yes", backup=backup_file(tmp_path, db=SRC))
    assert r.returncode == 1 and "不是正式库" in r.stdout and one(c, users) == 1, r.stdout
    r = go("accounts", "run", "--same-secret", "1", backup=backup_file(tmp_path))
    assert r.returncode == 1 and "没有执行" in r.stdout and one(c, users) == 1, "没输入 yes 不执行"
    r = go("accounts", "run", "--same-secret", "1", "--yes", backup=backup_file(tmp_path))
    assert r.returncode == 0 and "完成" in r.stdout, r.stdout + r.stderr
    assert one(c, users) == 3
    assert (
        one(
            c,
            f"SELECT COUNT(*) FROM {DST}.sn_user_factory f JOIN {DST}.sn_user u ON u.id = f.user_id "
            "WHERE u.emp_no = %s",
            dbs["op"],
        )
        == 2
    )
    assert one(c, f"SELECT secret_sealed <> '' FROM {DST}.sn_user WHERE emp_no = %s", dbs["mes"]) == 1
    assert (
        one(c, f"SELECT CONCAT(mes_url <> '', mes_enabled) FROM {DST}.sn_factory WHERE factory_code = %s", dbs["a"])
        == "10"
    ), "MES 配置带过去，「对接 MES」关闭"
    assert one(c, f"SELECT val FROM {DST}.sn_seq WHERE name = 'PS-20261214'") == 7
    # 可重复执行：再跑一次不重复、不报错
    r = go("accounts", "run", "--same-secret", "1", "--yes", backup=backup_file(tmp_path))
    assert r.returncode == 0 and one(c, users) == 3, r.stdout

    # ---- 7.2 规则
    rules = f"SELECT COUNT(*) FROM {DST}.sn_rule"
    # 测试库还有连接（后端没停）：不执行
    busy = raw_conn(SRC)
    r = go("rules", "run", "--yes", backup=backup_file(tmp_path))
    busy.close()
    assert r.returncode == 1 and "[2c]" in r.stdout and one(c, rules) == 0, r.stdout
    # 中途出错整体回滚：同步到 3b 时源库少了 sn_item_sub
    with c.cursor() as cur:
        cur.execute(f"RENAME TABLE {SRC}.sn_item_sub TO {SRC}.sn_item_sub_x")
    r = go("rules", "run", "--yes", backup=backup_file(tmp_path))
    with c.cursor() as cur:
        cur.execute(f"RENAME TABLE {SRC}.sn_item_sub_x TO {SRC}.sn_item_sub")
    assert r.returncode == 1 and "事务已回滚" in r.stdout and one(c, rules) == 0, r.stdout
    r = go("rules", "check")
    assert r.returncode == 0, r.stdout + r.stderr
    r = go("rules", "run", "--yes", backup=backup_file(tmp_path))
    assert r.returncode == 0 and "完成" in r.stdout, r.stdout + r.stderr
    assert "✗" not in r.stdout, r.stdout
    p1, p2, pi = dbs["p1"], dbs["p2"], dbs["pi"]
    assert one(c, rules) == one(c, f"SELECT COUNT(*) FROM {SRC}.sn_rule") > 0
    assert one(c, f"SELECT floor_seq_dec FROM {DST}.sn_prefix_floor WHERE prefix = %s", p1) == 5
    assert one(c, f"SELECT floor_seq_dec FROM {DST}.sn_prefix_floor WHERE prefix = %s", p2) == 5
    got = {
        (x["prefix"], x["slot"]): (x["pi_no"], x["qty"], x["min_sn"], x["max_sn"])
        for x in _all(c, f"SELECT * FROM {DST}.sn_prefix_floor_usage")
    }
    assert got == {
        (p1, 1): (pi, 5, f"{p1}0001", f"{p1}0005"),
        (p2, 2): (pi, 5, f"{p2}0001", f"{p2}0005"),
    }
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_item") == 0, "号不带"
    # 核对可以单独再跑（正式库出号前确认测试库没再出号）
    r = go("rules", "verify")
    assert r.returncode == 0 and "核对通过" in r.stdout, r.stdout
    # 测试库之后又出了号：4b 报出来
    with c.cursor() as cur:
        cur.execute(f"UPDATE {SRC}.sn_prefix_counter SET last_seq_dec = 9 WHERE prefix = %s", p1)
    r = go("rules", "verify")
    assert r.returncode == 1 and "[4b]" in r.stdout and p1 in r.stdout, r.stdout
    # 已同步过：再 run 被 2b 拦下，不改库
    r = go("rules", "run", "--yes", backup=backup_file(tmp_path))
    assert r.returncode == 1 and "[2b]" in r.stdout, r.stdout
    c.close()


def _all(conn, s: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(s)
        return list(cur.fetchall())
