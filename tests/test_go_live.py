"""上线迁移脚本 ops/go_live/go_live.sh（运维手册 4.3 账户、4.4 规则与号池）：在真实 MySQL 上按手册的顺序跑一遍。

为了不受其他用例的数据影响，另建两个库：
- 源库（模拟 sn_test）：按建表脚本建空库，只放本用例造的账户、组织、规则和号（从测试库按条件复制）；
- 目标库（模拟 sn_prod）：按建表脚本建空库，放系统管理员与从金蝶同步来的组织（MES 配置为空），即正式库首次启动后的样子。
脚本通过 GO_LIVE_MYSQL 连本地测试 MySQL；没有 mysql 命令行客户端时跳过。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DB, PASSWORD, USER, _host_port, m, ok, raw_conn, uid

from app.db.migrate import migrations

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "go_live" / "go_live.sh"
SRC, DST = f"{DB}_golive_src", f"{DB}_golive_dst"

pytestmark = pytest.mark.skipif(shutil.which("mysql") is None, reason="需要 mysql 命令行客户端")


def go(*args: str, script: Path = SCRIPT) -> subprocess.CompletedProcess:
    h, p = _host_port()
    env = {**os.environ, "GO_LIVE_MYSQL": f"mysql -h {h} -P {p} -u {USER}", "MYSQL_PWD": PASSWORD}
    extra = ["--src", SRC, "--dst", DST]
    return subprocess.run(
        ["bash", str(script), *args, *extra], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL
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


def P() -> str:
    return "F" + uid("").replace("-", "")


def mk(w, *lines, org=None):
    org = org or w.org(uid("O")[:10])
    pi, bill = uid("PI"), uid("MO")
    w.order(bill, org, "C1", pi, *lines)
    return org, pi, bill


def custom(prefix: str, **kv) -> dict:
    return m(prefix=prefix, base=10, seq_len=4, with_length=False) | kv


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
    # 第一 SN 前缀 p1、第二 SN 前缀 p2：第 1 行 5 枚、第 2 行 3 枚，共 8 枚；第 2 行分配（a 对接 MES，分配后为待推送，
    # 复制到源库后三枚分别改为已推送、已分配、待推送，覆盖「已分配给组织」的三种状态）；删掉一枚第 1 行的号
    # （进删号存档，删的是中间的号，前缀最大号不退回）；第 1 行剩下的 4 枚是待分配，不带
    _, pi, bill = mk(w, ("M1", 5), ("M2", 3), org=a)
    ok(w.api.post("/api/generate/dual", m(pi_no=pi, dual=True), w.admin))
    p1, p2 = P(), P()
    ok(w.select(pi, [(bill, 1), (bill, 2)], custom=custom(p1)))
    ok(
        w.api.post(
            "/api/rules/line-select",
            m(pi_no=pi, lines=[m(bill_no=bill, seq=1), m(bill_no=bill, seq=2)], custom=custom(p2), slot=2),
            w.admin,
        )
    )
    w.generate(pi)
    w.allocate(pi, lines=[(bill, 2)])
    first = sql.scalar("SELECT MIN(sn) FROM sn_item WHERE seq_prefix = %s AND bill_seq = 1", p1)
    ok(w.delete(pi, start_sn=first, reason="go-live test"))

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
    for t in ("sn_pi_rule", "sn_pi_rule2", "sn_pi_dual", "sn_pi_counter", "sn_bill_stat"):
        copy(c, t, "pi_no = %s", pi)
    for t in (
        "sn_bill_rule",
        "sn_bill_rule2",
        "sn_line_fill",
        "sn_line_count",
        "sn_bill_ledger",
        "sn_bill_ledger_line",
    ):
        copy(c, t, "bill_no = %s", bill)
    for t in ("sn_prefix_counter", "sn_prefix_role"):
        copy(c, t, "prefix IN (%s, %s)", p1, p2)
    copy(c, "sn_item", "seq_prefix = %s", p1)
    copy(c, "sn_item_sub", "seq_prefix = %s", p2)
    copy(c, "sn_item_deleted", "seq_prefix = %s", p1)
    copy(c, "sn_item_sub_deleted", "seq_prefix = %s", p2)
    with c.cursor() as cur:
        cur.execute(
            f"INSERT INTO {SRC}.sn_registry SELECT * FROM {DB}.sn_registry WHERE sn IN "
            f"(SELECT sn FROM {SRC}.sn_item UNION ALL SELECT sn2 FROM {SRC}.sn_item_sub)"
        )
        # 第 2 行的 3 枚号（待推送）：第一枚改为已推送（带测试期的批次号，批次本身不带）、第二枚改为已分配、
        # 第三枚仍为待推送
        cur.execute(f"SELECT id FROM {SRC}.sn_item WHERE status = 'TO_PUSH' ORDER BY id")
        ids = [x["id"] for x in cur.fetchall()]
        assert len(ids) == 3
        cur.execute(
            f"UPDATE {SRC}.sn_item SET status = 'PUSHED', delivery_mode = 'PUSH', "
            "delivery_batch_no = 'PS-20261214-007', mes_holder = factory_code, delivered_at = NOW() WHERE id = %s",
            (ids[0],),
        )
        cur.execute(f"UPDATE {SRC}.sn_item SET status = 'ALLOCATED' WHERE id = %s", (ids[1],))
        # SN 导入的号（待分配，不带）：一枚还在导入时的物料行，一枚已转到第 2 行（额度不退回，标 deleted_away）
        for k, (iid, cur_seq) in enumerate(((900001, 1), (900002, 2))):
            sn = f"{p1}IMP{k}"
            cur.execute(
                f"INSERT INTO {SRC}.sn_import_item (id, import_no, sn, pi_no, bill_no, bill_seq, cur_bill_seq, "
                "material_code, attach_no, serial_text, seq_base, seq_len, seq_dec, customer_code, factory_code, "
                "row_no, created_by, created_at) VALUES (%s, 'IMGL', %s, %s, %s, 1, %s, 'M1', '', '0001', 10, 4, 1, "
                "'C1', %s, %s, 'admin', NOW())",
                (iid, sn, pi, bill, cur_seq, a, k + 1),
            )
            cur.execute(
                f"INSERT INTO {SRC}.sn_item (sn, origin, factory_code, pi_no, customer_code, bill_no, bill_seq, "
                "material_code, gen_bill_no, gen_bill_seq, seq_pi_no, seq_dec, seq_prefix, rule_version_id, gen_batch, "
                "status, created_at, updated_at) VALUES (%s, 'IMPORT', NULL, %s, 'C1', %s, 0, 'M1', %s, 0, '', %s, "
                "NULL, 0, 'IMGL', 'PENDING_ALLOC', NOW(), NOW())",
                (sn, pi, bill, bill, iid),
            )
            cur.execute(f"INSERT INTO {SRC}.sn_registry (sn, kind) VALUES (%s, 1)", (sn,))
        # 测试库号池的自增值：删掉的号的 id 不能再给新号（复制的行比它小，单独对齐）
        cur.execute(
            f"SELECT GREATEST((SELECT MAX(id) FROM {SRC}.sn_item_deleted), (SELECT MAX(id) FROM {SRC}.sn_item)) + 1 n"
        )
        cur.execute(f"ALTER TABLE {SRC}.sn_item AUTO_INCREMENT = {int(cur.fetchone()['n'])}")
        # 测试期删过规则：规则、规则版本的自增值比现有最大 id 大（删掉的 id 正式库也不能再给新规则、新版本）
        for t in ("sn_rule", "sn_rule_version"):
            cur.execute(f"SELECT MAX(id) + 10 n FROM {SRC}.{t}")
            cur.execute(f"ALTER TABLE {SRC}.{t} AUTO_INCREMENT = {int(cur.fetchone()['n'])}")
    # 目标库 = 正式库首次启动、从金蝶同步组织后：有系统管理员，组织没有 MES 配置
    with c.cursor() as cur:
        cur.execute(f"INSERT INTO {DST}.sn_user SELECT * FROM {SRC}.sn_user WHERE role = 'admin'")
        cur.execute(f"INSERT INTO {DST}.sn_factory SELECT * FROM {SRC}.sn_factory")
        cur.execute(
            f"UPDATE {DST}.sn_factory SET mes_url = '', mes_credential = '', mes_enabled = 0, "
            "cfg_status = 'UNCONFIGURED', cfg_tested = '', cfg_message = '', cfg_checked_at = NULL"
        )
    c.close()
    yield {"a": a, "op": op, "mes": mes_emp, "pi": pi, "bill": bill, "p1": p1, "p2": p2}
    c = raw_conn(None)
    with c.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {SRC}")
        cur.execute(f"DROP DATABASE IF EXISTS {DST}")
    c.close()


def test_go_live_accounts_then_sn(dbs):
    """按手册顺序：账户（4.3）check → run → 规则与号池（4.4）check → run；每步的检查、核对都由脚本判断。
    脚本不管备份（手册里单独一步）：没有备份参数，run 不看备份文件。"""
    c = raw_conn(None)
    users = f"SELECT COUNT(*) FROM {DST}.sn_user"

    # ---- 4.3 账户
    r = go("accounts", "check")
    assert r.returncode == 0 and "检查通过" in r.stdout, r.stdout + r.stderr
    r = go("accounts", "run", "--yes")
    assert r.returncode == 2 and "--same-secret" in r.stderr, "accounts run 必须写明 SN_SECRET 是否相同"
    r = go("accounts", "run", "--same-secret", "1")
    assert r.returncode == 1 and "没有执行" in r.stdout and one(c, users) == 1, "没输入 yes 不执行"
    r = go("accounts", "run", "--same-secret", "1", "--yes")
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
    r = go("accounts", "run", "--same-secret", "1", "--yes")
    assert r.returncode == 0 and one(c, users) == 3, r.stdout

    # ---- 4.4 规则与号池
    # 4.3 之后到停机前测试环境又建过批次：当天序号涨了、多了新的一天；正式库已有更大序号的保留
    with c.cursor() as cur:
        cur.execute(f"UPDATE {SRC}.sn_seq SET val = 9 WHERE name = 'PS-20261214'")
        cur.execute(f"INSERT INTO {SRC}.sn_seq (name, val) VALUES ('PL-GL-20261221', 3), ('XO-GL-20261221', 2)")
        cur.execute(f"INSERT INTO {DST}.sn_seq (name, val) VALUES ('XO-GL-20261221', 5)")
    rules = f"SELECT COUNT(*) FROM {DST}.sn_rule"
    items = f"SELECT COUNT(*) FROM {DST}.sn_item"
    # 测试库还有连接（后端没停）：不执行
    busy = raw_conn(SRC)
    r = go("sn", "run", "--yes")
    busy.close()
    assert r.returncode == 1 and "[2c]" in r.stdout and one(c, rules) == 0, r.stdout
    # 没选库、但事务里用着测试库的表（如 Navicat 开着事务）：也拦下
    idle = raw_conn(None)
    with idle.cursor() as cur:
        cur.execute("START TRANSACTION")
        cur.execute(f"SELECT COUNT(*) FROM {SRC}.sn_rule")
    r = go("sn", "check")
    idle.rollback()
    idle.close()
    assert r.returncode == 1 and "[2c]" in r.stdout and f"{SRC}.sn_rule" in r.stdout, r.stdout
    # 切换前测试库要处理完的：未确认的交付批次（2d）、暂停交付（2e）、未处理的订单变更提醒（2f）、正在生成（2g）
    with c.cursor() as cur:
        cur.execute(
            f"INSERT INTO {SRC}.sn_delivery_batch (batch_no, source, batch_type, factory_code, pi_no, qty, "
            "items_digest, body_gz, created_by, created_at, updated_at) VALUES ('PS-GL-1', 'PUSH', 'NEW', %s, %s, 1, "
            "'sha256:x', '', 'admin', NOW(), NOW())",
            (dbs["a"], dbs["pi"]),
        )
        cur.execute(f"UPDATE {SRC}.sn_bill_ledger SET suspend = 'CHANGE' WHERE bill_no = %s", (dbs["bill"],))
        cur.execute(
            f"INSERT INTO {SRC}.sn_order_alert (bill_no, alert_type, created_at, updated_at) "
            "VALUES (%s, 'QTY', NOW(), NOW())",
            (dbs["bill"],),
        )
    r = go("sn", "check")
    assert r.returncode == 1 and all(x in r.stdout for x in ("[2d]", "PS-GL-1", "[2e]", "[2f]")), r.stdout
    with c.cursor() as cur:
        cur.execute(f"DELETE FROM {SRC}.sn_delivery_batch")
        cur.execute(f"UPDATE {SRC}.sn_bill_ledger SET suspend = NULL")
        cur.execute(f"DELETE FROM {SRC}.sn_order_alert")
    # 中途出错整体回滚：检查都过，写到 sn_item_sub 时出错（正式库上临时的触发器报错），前面写进去的规则、号也不留
    with c.cursor() as cur:
        cur.execute(
            f"CREATE TRIGGER {DST}.gl_fail BEFORE INSERT ON {DST}.sn_item_sub FOR EACH ROW "
            "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'drill'"
        )
    r = go("sn", "run", "--yes")
    with c.cursor() as cur:
        cur.execute(f"DROP TRIGGER {DST}.gl_fail")
    assert r.returncode == 1 and "事务已回滚" in r.stdout and one(c, rules) == 0 and one(c, items) == 0, r.stdout
    assert one(c, f"SELECT val FROM {DST}.sn_seq WHERE name = 'PS-20261214'") == 7, "序号对齐在同一事务里，一起回滚"
    r = go("sn", "check")
    assert r.returncode == 0 and "检查通过" in r.stdout, r.stdout + r.stderr
    r = go("sn", "run", "--yes")
    assert r.returncode == 0 and "完成" in r.stdout, r.stdout + r.stderr
    assert "✗" not in r.stdout, r.stdout
    p1 = dbs["p1"]
    assert one(c, rules) == one(c, f"SELECT COUNT(*) FROM {SRC}.sn_rule") > 0
    # 号池只带已分配给组织的号（已推送、已分配、待推送各一枚）：第 2 行的 3 枚第一 SN 与第二 SN，状态、批次号原样；
    # 唯一登记只有这些号；待分配的号（第 1 行 4 枚、导入的 2 枚）、删号存档、单据汇总不带
    q = "SELECT sn, status, delivery_batch_no FROM {}.sn_item WHERE status <> 'PENDING_ALLOC' ORDER BY id"
    moved = [(x["sn"], x["status"], x["delivery_batch_no"]) for x in _all(c, q.format(SRC))]
    assert sorted(x[1] for x in moved) == ["ALLOCATED", "PUSHED", "TO_PUSH"], moved
    assert [(x["sn"], x["status"], x["delivery_batch_no"]) for x in _all(c, q.format(DST))] == moved
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_item") == 3
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_item_sub") == 3
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_registry") == 6
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_registry WHERE sn LIKE %s", f"{p1}IMP%") == 0
    for t in ("sn_item_deleted", "sn_item_sub_deleted", "sn_bill_stat", "sn_bill_stat_dirty"):
        assert one(c, f"SELECT COUNT(*) FROM {DST}.{t}") == 0, t
    # 前缀最大号不退回（与测试库相同，8）
    assert one(c, f"SELECT last_seq_dec FROM {DST}.sn_prefix_counter WHERE prefix = %s", p1) == 8
    # 计数按删号扣掉没带的号：第 1 行剩下的 4 枚待分配不带 → 已生成、本单生成数归 0（额度退回）；第 2 行（已推送、
    # 已分配、待推送）不变，额度照占
    lc = {
        x["seq"]: (x["gen_count"], x["alloc_count"], x["own_generated"])
        for x in _all(c, f"SELECT * FROM {DST}.sn_line_count WHERE bill_no = '{dbs['bill']}'")
    }
    assert lc == {1: (0, 0, 0), 2: (3, 3, 3)}, lc
    assert one(c, f"SELECT generated_qty FROM {DST}.sn_pi_counter WHERE pi_no = %s", dbs["pi"]) == 3
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_bill_ledger WHERE bill_no = %s", dbs["bill"]) == 1
    # 没带的导入的号：导入记录标为已删除；已转走的另标 deleted_away（额度不退回）
    imp = {
        x["id"]: (x["deleted_by"], x["deleted_at"] is not None, x["deleted_away"])
        for x in _all(c, f"SELECT * FROM {DST}.sn_import_item WHERE import_no = 'IMGL'")
    }
    assert imp == {900001: ("go_live", True, 0), 900002: ("go_live", True, 1)}, imp
    # 批次号当天序号再对齐一次：取两边较大的（正式库当天不会建出与号上记着的测试期批次号同名的批次）
    rows = _all(c, f"SELECT name, val FROM {DST}.sn_seq WHERE name REGEXP '^(PS|PL|XO)-'")
    seqs = {x["name"]: x["val"] for x in rows}
    assert seqs == {"PS-20261214": 9, "PL-GL-20261221": 3, "XO-GL-20261221": 5}, seqs
    # 号池自增值对齐测试库：新号不占删掉的号的 id
    with c.cursor() as cur:
        cur.execute("SET SESSION information_schema_stats_expiry = 0")
    assert one(
        c,
        "SELECT auto_increment FROM information_schema.tables WHERE table_schema = %s AND table_name = 'sn_item'",
        DST,
    ) > one(c, f"SELECT GREATEST(MAX(i.id), (SELECT MAX(id) FROM {SRC}.sn_item_deleted)) FROM {SRC}.sn_item i")
    # 规则、规则版本的自增值对齐测试库：测试期删掉的规则 id 正式库不再复用
    for t in ("sn_rule", "sn_rule_version"):
        ai = "SELECT auto_increment FROM information_schema.tables WHERE table_schema = %s AND table_name = %s"
        assert one(c, ai, DST, t) >= one(c, ai, SRC, t) > one(c, f"SELECT MAX(id) + 1 FROM {SRC}.{t}"), t
    # 核对可以单独再跑（正式库出号前确认测试库没再出号）
    r = go("sn", "verify")
    assert r.returncode == 0 and "核对通过" in r.stdout, r.stdout
    # 测试库之后又出了号、分配了号：4a、4b、4c 报出来
    with c.cursor() as cur:
        cur.execute(f"UPDATE {SRC}.sn_prefix_counter SET last_seq_dec = 9 WHERE prefix = %s", (p1,))
        cur.execute(f"UPDATE {SRC}.sn_item SET status = 'ALLOCATED' WHERE seq_prefix = %s AND seq_dec = 2", (p1,))
        cur.execute(f"UPDATE {SRC}.sn_seq SET val = 10 WHERE name = 'PS-20261214'")
    r = go("sn", "verify")
    assert r.returncode == 1 and "[4b]" in r.stdout and "[4c]" in r.stdout and p1 in r.stdout, r.stdout
    assert "[4e]" in r.stdout and "PS-20261214" in r.stdout, r.stdout
    # 已同步过：再 run 被 2b 拦下，不改库
    r = go("sn", "run", "--yes")
    assert r.returncode == 1 and "[2b]" in r.stdout and one(c, items) == 3, r.stdout
    # 方面只有 accounts、sn（登记表不迁移）
    r = go("registers", "check")
    assert r.returncode == 2, r.stdout + r.stderr
    c.close()


def test_go_live_sn_post_step_fails(dbs, tmp_path):
    """事务提交后的自增值对齐出错：不能说「回滚」（数据已提交），退出码 1，核对报 [4d]；重跑被 [2b] 拦下。"""
    c = raw_conn(None)
    r = go("accounts", "run", "--same-secret", "1", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    # 拷一份脚本，把提交后的一步换成必然出错的语句
    shutil.copytree(SCRIPT.parent, tmp_path / "go_live")
    (tmp_path / "go_live" / "sql" / "sn_run_post.sql").write_text("SELECT * FROM __DST__.no_such_table;\n")
    r = go("sn", "run", "--yes", script=tmp_path / "go_live" / "go_live.sh")
    assert r.returncode == 1 and "数据已提交" in r.stdout and "事务已回滚" not in r.stdout, r.stdout
    assert "[4d]" in r.stdout and "sn_item" in r.stdout, r.stdout
    assert one(c, f"SELECT COUNT(*) FROM {DST}.sn_item") == 3
    r = go("sn", "run", "--yes")
    assert r.returncode == 1 and "[2b]" in r.stdout, r.stdout
    c.close()


def _all(conn, s: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(s)
        return list(cur.fetchall())
