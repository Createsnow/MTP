"""保留账户相关表与登记表、按 V1 重建其他表（测试阶段 V1__init.sql 改过表结构，又不想重建账户时用；运维手册 6.3）。

「按 V1」= 按全部建表脚本（V1__init.sql 及之后的增量脚本，ALTER TABLE 接在该表的建表语句后面执行）：
库须已执行到当前全部脚本（用当前版本启动一次服务即自动执行），重建后各脚本的校验和都改成当前的。
之后的脚本里有建表、改表、初始行之外的语句时本工具不执行（按运维手册 6.2 删除整库重建）。正式库一律不用本工具。

保留（不删不改）：sn_user、sn_user_factory（账户与授权组织）、sn_factory（生产组织与 MES 对接配置）、
sn_k3_config（金蝶连接）、flyway_schema_history（迁移记录）。保留的表先逐张与 V1 比对结构（字段、索引），
有一张不一致就不执行、列出差异。sn_seq 里批次号的当天序号（PS- / PL- / XO- 开头的行）重建后写回，
避免同一天再建批与 MES 已收过的批次号重复。

登记表（报表管理的 rpt_ 表：登记行、新增列、提交记录、改动明细、发布版本；2026-12-14 起保留）：按 V1 重建，
原表的数据按同名字段搬到新表（id、创建 / 修改人与时间、版本原样，新增的字段为默认值），自增值不回退
（删掉的行、列的 id 不会被新行占用，后退、恢复时按原 id 写回不冲突）；V1 已没有的 rpt_ 旧表删除。
登记表先搬，搬完才删其他表。重建后不要再「导入」重建前导出的登记表文件（导入是追加，会重复）。

其余 sn_ 表（含旧版本留下的）全部删除，按 V1 的顺序重建（空表），最后把 flyway_schema_history 里各脚本的
校验和改成当前脚本的，启动时不再报 migration_checksum_mismatch。

原来的 --only-report（原运维手册 8.2.1：sn_ 表全部保留、只重建 rpt_ 表）2026-12-14 起去掉：登记表由本工具保留；
已发布的建表脚本不再修改，不会再有「V1 只改了 rpt_ 表」的情况。写 --only-report 时什么也不做、不连库。

    uv run python -m devtools.rebuild_keep_accounts          # 只检查，列出会做什么（不改库）
    uv run python -m devtools.rebuild_keep_accounts --yes    # 检查通过后执行

读仓库根 .env 的 DB_*（与启动服务相同）。只用于 sn_dev / sn_test（其他库名加 --allow-db <库名>，库名含 prod 一律拒绝）；
执行前先停服务、备份整库：库里还有其他连接时不执行。
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field

from app.core.config import settings
from app.db.migrate import HISTORY, migrations
from app.db.session import db

#: 保留的表（结构须与 V1 一致）
KEEP = ("sn_user", "sn_user_factory", "sn_factory", "sn_k3_config")
#: 不能不保留的账户表
REQUIRED_KEEP = ("sn_user", "sn_user_factory")
#: 批次号当天序号：重建 sn_seq 后写回这些行
SEQ_KEEP = r"^(PS|PL|XO)-"
ALLOWED_DB = ("sn_dev", "sn_test")
#: 本系统的表名前缀：sn_ 为 SN 中台各表，rpt_ 为报表管理（登记表，2026-12-08）；只删、重建这些前缀的表
PREFIXES = ("sn_", "rpt_")
PROBE = "tmp_rebuild_chk_"
#: 登记表搬数据时原表改成的临时名（中途失败时原数据留在这里）
OLD = "tmp_rebuild_old_"
#: 登记表（报表管理）的表名前缀：按 V1 重建并把数据搬过去（2026-12-14 起保留）
REPORT_PREFIX = "rpt_"

_CREATE = re.compile(r"^CREATE TABLE (\w+) ", re.S)
_INSERT = re.compile(r"^INSERT INTO (\w+)", re.S)
_ALTER = re.compile(r"^ALTER TABLE (\w+)\s", re.S)
_AUTO_INCREMENT = re.compile(r"\bAUTO_INCREMENT=(\d+)")

_COLS = (
    "SELECT column_name AS name, ordinal_position AS pos, column_type AS type, is_nullable AS nullable, "
    "column_default AS dflt, extra, collation_name AS coll FROM information_schema.columns "
    "WHERE table_schema = DATABASE() AND table_name = %s ORDER BY ordinal_position"
)
_IDX = (
    "SELECT index_name AS name, seq_in_index AS seq, column_name AS col, non_unique AS nu, sub_part AS part "
    "FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = %s "
    "ORDER BY index_name, seq_in_index"
)
_TBL = (
    "SELECT engine, table_collation AS coll FROM information_schema.tables "
    "WHERE table_schema = DATABASE() AND table_name = %s"
)


@dataclass
class Plan:
    database: str
    keep: list[str]
    #: V1 的建表顺序，(表名, 语句)
    creates: list[tuple[str, str]]
    #: 增量脚本里的改表语句：表名 → 语句（按脚本顺序，接在建表语句后面执行）
    alters: dict[str, list[str]]
    #: V1 里建表之外的语句（sn_sync_state 的初始行），(表名, 语句)
    inserts: list[tuple[str, str]]
    #: 库里现有的 sn_、rpt_ 表
    existing: list[str]
    #: 保留表与 V1 的差异：表名 → 差异说明
    diffs: dict[str, list[str]] = field(default_factory=dict)
    seq_rows: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    #: 各建表脚本的当前校验和：版本 → 校验和（V1、V2…）
    checksums: dict[str, int] = field(default_factory=dict)
    rows: dict[str, int] = field(default_factory=dict)
    #: 上次搬登记表中途失败留下的原表（tmp_rebuild_old_<表>，原数据在里面）
    leftover: list[str] = field(default_factory=list)

    @property
    def drop(self) -> list[str]:
        return [t for t in self.existing if t not in self.keep]

    @property
    def carry(self) -> list[str]:
        """登记表：重建时搬数据的表（库里有、V1 也有的 rpt_ 表）。"""
        v1 = {t for t, _ in self.creates}
        return [t for t in self.drop if t.startswith(REPORT_PREFIX) and t in v1]

    @property
    def create(self) -> list[str]:
        return [t for t, _ in self.creates if t not in self.keep or t not in self.existing]

    @property
    def obsolete(self) -> list[str]:
        v1 = {t for t, _ in self.creates}
        return [t for t in self.drop if t not in v1]


def v1() -> tuple[list[tuple[str, str]], dict[str, list[str]], list[tuple[str, str]], dict[str, int]]:
    """全部建表脚本（V1 及之后的增量脚本，按版本顺序）的建表语句、改表语句、初始行与各脚本的校验和。
    只认 CREATE TABLE、ALTER TABLE、INSERT INTO：有别的语句时不执行（按运维手册 6.2 删除整库重建）。"""
    creates, alters, inserts, checksums = [], {}, [], {}
    for m in migrations():
        checksums[m.version] = m.checksum()
        for s in m.statements():
            if c := _CREATE.match(s):
                creates.append((c.group(1), s))
            elif i := _INSERT.match(s):
                inserts.append((i.group(1), s))
            elif a := _ALTER.match(s):
                alters.setdefault(a.group(1), []).append(s)
            else:
                raise SystemExit(
                    f"V{m.version} 里有不认识的语句：{s[:60]}（本工具只处理建表脚本，按运维手册 6.2 删除整库重建）"
                )
    return creates, alters, inserts, checksums


def _create(c, table: str, create_sql: str, alters: list[str], name: str | None = None) -> None:
    """按建表语句建表，再依次执行增量脚本里这张表的改表语句；name 为另用的表名（比对用）。"""
    to = f"`{name or table}`"
    c.execute(create_sql.replace(f"CREATE TABLE {table} ", f"CREATE TABLE {to} ", 1))
    for s in alters:
        c.execute(_ALTER.sub(f"ALTER TABLE {to} ", s, count=1))


def _shape(c, table: str) -> tuple[list[tuple], list[tuple], tuple]:
    c.execute(_COLS, (table,))
    cols = [tuple(r.values()) for r in c.fetchall()]
    c.execute(_IDX, (table,))
    idx = [tuple(r.values()) for r in c.fetchall()]
    c.execute(_TBL, (table,))
    return cols, idx, tuple(c.fetchone().values())


def diff_table(c, table: str, create_sql: str, alters: list[str] | None = None) -> list[str]:
    """库里的表与 V1 建表语句的差异（字段、索引、引擎与排序规则；注释不比）。"""
    probe = PROBE + table
    c.execute(f"DROP TABLE IF EXISTS `{probe}`")
    try:
        _create(c, table, create_sql, alters or [], probe)
        have, want = _shape(c, table), _shape(c, probe)
    finally:
        c.execute(f"DROP TABLE IF EXISTS `{probe}`")
    out = []
    hc, wc = {r[0]: r for r in have[0]}, {r[0]: r for r in want[0]}
    for name in wc:
        if name not in hc:
            out.append(f"缺字段 {name}")
        elif hc[name] != wc[name]:
            out.append(f"字段 {name}：库里 {hc[name][1:]}，V1 {wc[name][1:]}")
    out += [f"多出字段 {name}（V1 没有）" for name in hc if name not in wc]
    hi, wi = {}, {}
    for r in have[1]:
        hi.setdefault(r[0], []).append(r[1:])
    for r in want[1]:
        wi.setdefault(r[0], []).append(r[1:])
    for name in wi:
        if name not in hi:
            out.append(f"缺索引 {name}")
        elif hi[name] != wi[name]:
            out.append(f"索引 {name} 与 V1 不同")
    out += [f"多出索引 {name}（V1 没有）" for name in hi if name not in wi]
    if have[2] != want[2]:
        out.append(f"引擎 / 排序规则：库里 {have[2]}，V1 {want[2]}")
    return out


def inspect(c, keep: tuple[str, ...] = KEEP) -> Plan:
    """只读检查（只建、删比对用的临时表），返回执行计划。"""
    creates, alters, inserts, checksums = v1()
    v1_tables = {t for t, _ in creates}
    bad = [t for t in keep if t not in v1_tables]
    if bad:
        raise SystemExit(
            f"--keep 里的表不在 V1：{', '.join(bad)}。建表脚本 {migrations()[0].path} 是旧版本"
            "（Docker 部署时脚本来自镜像：先 git pull 再 docker compose build api，重新执行）；"
            "什么也没改"
        )
    c.execute("SELECT DATABASE() AS d")
    database = c.fetchone()["d"]
    c.execute(
        "SELECT table_name AS t FROM information_schema.tables WHERE table_schema = DATABASE() "
        "AND table_type = 'BASE TABLE' AND ("
        + " OR ".join(["table_name LIKE %s"] * len(PREFIXES))
        + ") ORDER BY table_name",
        tuple(x.replace("_", "\\_") + "%" for x in PREFIXES),
    )
    existing = [r["t"] for r in c.fetchall()]
    p = Plan(database, list(keep), creates, alters, inserts, existing, checksums=checksums)
    sql = dict(creates)
    for t in keep:
        if t in existing:
            d = diff_table(c, t, sql[t], alters.get(t))
            if d:
                p.diffs[t] = d
    for t in existing:
        c.execute(f"SELECT COUNT(*) AS n FROM `{t}`")
        p.rows[t] = c.fetchone()["n"]
    if "sn_seq" in existing:
        c.execute("SELECT name, val FROM sn_seq WHERE name REGEXP %s ORDER BY name", (SEQ_KEEP,))
        p.seq_rows = list(c.fetchall())
    c.execute("SHOW TABLES LIKE %s", (OLD.replace("_", "\\_") + "%",))
    p.leftover = sorted(next(iter(r.values())) for r in c.fetchall())
    c.execute("SHOW TABLES LIKE %s", (HISTORY,))
    if c.fetchone():
        c.execute(f"SELECT installed_rank, version, type, checksum, success FROM {HISTORY} ORDER BY installed_rank")
        p.history = list(c.fetchall())
    return p


def problems(p: Plan) -> list[str]:
    out = []
    missing = [t for t in REQUIRED_KEEP if t not in p.existing]
    if missing:
        out.append(f"库里没有账户表 {', '.join(missing)}：没有账户可保留，按运维手册 6.2 删除整库、重建并授权")
    if p.leftover:
        fix = " ".join(
            f"DROP TABLE IF EXISTS `{t[len(OLD) :]}`; RENAME TABLE `{t}` TO `{t[len(OLD) :]}`;" for t in p.leftover
        )
        out.append(
            f"库里有上次搬登记表中途失败留下的 {', '.join(p.leftover)}（原数据在里面）：先人工恢复（{fix}）"
            "或从备份恢复，再运行本工具"
        )
    history = _history_problems(p)
    if history:
        # 迁移记录不对（库还没执行到当前脚本等）：先处理它，表结构等库到了当前脚本再比
        return out + history
    for t, d in p.diffs.items():
        out.append(f"{t} 与 V1 结构不一致：" + "；".join(d))
    return out


def _history_problems(p: Plan) -> list[str]:
    """迁移记录的问题：没有记录、有失败的、有当前脚本没有的（库比代码新）、还没执行到当前全部脚本。"""
    if not p.history:
        return [f"库里没有 {HISTORY}（或为空）：不是本系统按 V1 建的库，按运维手册 6.2 删除整库、重建并授权"]
    if any(not h["success"] for h in p.history):
        return [f"{HISTORY} 里有失败的迁移记录，先人工处理"]
    out = []
    unknown = [h["version"] for h in p.history if h["version"] not in (None, "0", *p.checksums)]
    if unknown:
        out.append(f"{HISTORY} 里有当前建表脚本没有的迁移 V{'、V'.join(unknown)}（库比代码新），先更新代码")
    base = max((_key(h["version"]) for h in p.history if h["type"] == "BASELINE" and h["version"]), default=())
    done = {h["version"] for h in p.history}
    todo = [v for v in p.checksums if v not in done and not (base and _key(v) <= base)]
    if todo:
        out.append(f"库里还没执行 V{'、V'.join(todo)}：先用当前版本启动一次服务（启动时自动执行），再运行本工具")
    return out


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.split(r"[._]", version))


def report(p: Plan) -> None:
    print(f"保留（{len(p.keep)} 张 + {HISTORY}）：")
    for t in p.keep:
        if t not in p.existing:
            print(f"  {t:<24} 库里没有，按 V1 新建")
        else:
            print(f"  {t:<24} {p.rows.get(t, 0):>8} 行  结构{'与 V1 一致' if t not in p.diffs else '与 V1 不一致'}")
    print(f"登记表：按 V1 重建、原数据搬到新表 {len(p.carry)} 张：")
    for t in p.carry:
        print(f"  {t:<24} {p.rows.get(t, 0):>8} 行")
    rebuilt = [t for t in p.drop if t not in p.obsolete and t not in p.carry]
    print(f"删除后按 V1 重建（空表）{len(rebuilt)} 张：")
    for t in rebuilt:
        print(f"  {t:<24} {p.rows.get(t, 0):>8} 行")
    if p.obsolete:
        print(f"删除、不再重建（V1 已没有的旧表）{len(p.obsolete)} 张：")
        for t in p.obsolete:
            print(f"  {t:<24} {p.rows.get(t, 0):>8} 行")
    new = [t for t in p.create if t not in p.existing]
    if new:
        print(f"库里没有、按 V1 新建：{', '.join(new)}")
    print(f"sn_seq 写回批次号当天序号 {len(p.seq_rows)} 行" + (f"：{_seq_text(p)}" if p.seq_rows else ""))
    _report_history(p)


def _report_history(p: Plan) -> None:
    for h in p.history:
        want = p.checksums.get(h["version"])
        if h["type"] == "SQL" and want is not None:
            same = h["checksum"] == want
            print(f"{HISTORY}：V{h['version']} 校验和 {h['checksum']} → {want}{'（已一致）' if same else ''}")


def _seq_text(p: Plan) -> str:
    return ", ".join(f"{r['name']}={r['val']}" for r in p.seq_rows)


def _columns(c, table: str) -> list[str]:
    c.execute(
        "SELECT column_name AS name FROM information_schema.columns WHERE table_schema = DATABASE() "
        "AND table_name = %s ORDER BY ordinal_position",
        (table,),
    )
    return [r["name"] for r in c.fetchall()]


def auto_increment(c, table: str) -> int | None:
    """表的下一个自增值（SHOW CREATE TABLE 里的 AUTO_INCREMENT=；没有自增列或还没插过行时为 None）。
    不读 information_schema.tables：那里的值有缓存，可能是旧的。"""
    c.execute(f"SHOW CREATE TABLE `{table}`")
    m = _AUTO_INCREMENT.search(c.fetchone()["Create Table"])
    return int(m.group(1)) if m else None


def carry_over(c, table: str, create_sql: str, alters: list[str] | None = None) -> int:
    """登记表：原表改名为 tmp_rebuild_old_<表>，按 V1 建新表，同名字段的数据搬过去，自增值接着原表的
    （删掉的行、列的 id 不会被新行占用），删掉原表。返回搬的行数。
    中途失败时原表留在 tmp_rebuild_old_<表>（数据还在），再执行本工具会先拦下（problems）：删掉同名的新表后
    改回原名，或从备份恢复。"""
    old = OLD + table
    nxt = auto_increment(c, table)
    # 不先删同名的 tmp_ 表：那是上次失败留下的原数据，有它时改名会报错停下
    c.execute(f"RENAME TABLE `{table}` TO `{old}`")
    _create(c, table, create_sql, alters or [])
    have, want = _columns(c, old), _columns(c, table)
    common = [x for x in want if x in have]
    cols = ", ".join(f"`{x}`" for x in common)
    n = c.execute(f"INSERT INTO `{table}` ({cols}) SELECT {cols} FROM `{old}`")
    if nxt:
        c.execute(f"ALTER TABLE `{table}` AUTO_INCREMENT = {int(nxt)}")
    c.execute(f"DROP TABLE `{old}`")
    return n


def execute(c, p: Plan) -> None:
    """按计划删表、重建：先搬登记表，搬完才删其他表。DDL 不能回滚：中途失败时修好原因再执行一次
    （缺的表照常补建；搬登记表时失败的先按 problems 的提示恢复原表），或从备份恢复。"""
    sql = dict(p.creates)
    carried = set()
    for t in p.carry:
        p.rows[t] = carry_over(c, t, sql[t], p.alters.get(t))
        carried.add(t)
    for t in p.drop:
        if t not in carried:
            c.execute(f"DROP TABLE IF EXISTS `{t}`")
    created = set()
    for t, ddl in p.creates:
        if (t in p.keep and t in p.existing) or t in carried:
            continue
        c.execute(f"DROP TABLE IF EXISTS `{t}`")
        _create(c, t, ddl, p.alters.get(t, []))
        created.add(t)
    for t, ins in p.inserts:
        if t in created:
            c.execute(ins)
    if p.seq_rows:
        c.executemany(
            "INSERT INTO sn_seq(name, val) VALUES (%s, %s) ON DUPLICATE KEY UPDATE val = GREATEST(val, VALUES(val))",
            [(r["name"], r["val"]) for r in p.seq_rows],
        )
    for version, checksum in p.checksums.items():
        c.execute(f"UPDATE {HISTORY} SET checksum = %s WHERE version = %s AND type = 'SQL'", (checksum, version))


def other_connections(c) -> list[dict]:
    c.execute(
        "SELECT id, user, host, command, time FROM information_schema.processlist "
        "WHERE db = DATABASE() AND id <> CONNECTION_ID()"
    )
    return list(c.fetchall())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--yes", action="store_true", help="检查通过后执行删表、重建")
    p.add_argument(
        "--keep",
        default=",".join(KEEP),
        help=f"保留的表，逗号分隔（默认 {','.join(KEEP)}；只能从这几张里选，sn_user、sn_user_factory 必须保留；"
        "登记表总会保留）",
    )
    p.add_argument("--allow-db", default="", help="库名不是 sn_dev / sn_test 时，写上当前库名才执行")
    # 原运维手册 8.2.1 的开关，2026-12-14 起去掉：照旧文档写了它时直接拒绝，不会按 6.3 清空 sn_ 表
    p.add_argument("--only-report", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.only_report:
        print(
            "--only-report（原运维手册 8.2.1：sn_ 表全部保留、只重建登记表）已去掉，什么也没改。"
            "登记表现在由 8.2 保留（数据搬到新表）；但 8.2 会清空号池、规则、订单快照等，"
            "确认要这样做时按运维手册 6.3 执行（不加 --only-report）"
        )
        return 2
    keep = tuple(dict.fromkeys(t.strip() for t in a.keep.split(",") if t.strip()))
    if not set(REQUIRED_KEEP) <= set(keep):
        print("--keep 必须包含 sn_user、sn_user_factory；账户也不保留时按运维手册 6.2 删除整库、重建并授权")
        return 2
    other = [x for x in keep if x not in KEEP]
    if other:
        # 只有两种重建方式（运维手册第 6 章）：删整库重建，或保留账户相关表与登记表、其他表全部按 V1 重建
        print(
            f"--keep 只能保留账户相关表 {', '.join(KEEP)}，不能保留 {', '.join(other)}："
            "登记表总会保留，其他表一律按 V1 重建"
        )
        return 2
    db.configure(settings.db_target(), 1)
    t = db.target
    print(f"数据库 {t.host}:{t.port}/{t.database}")
    if "prod" in t.database.lower():
        print("库名含 prod：正式库不做")
        return 2
    if t.database not in ALLOWED_DB and a.allow_db != t.database:
        print(f"库名不是 {' / '.join(ALLOWED_DB)}：确认无误后加 --allow-db {t.database}")
        return 2
    with db.connection() as conn, conn.cursor() as c:
        plan = inspect(c, keep)
        scripts = "、".join(f"{m.script}（校验和 {plan.checksums[m.version]}）" for m in migrations())
        print(f"建表脚本 {scripts}，{len(plan.creates)} 张表")
        report(plan)
        bad = problems(plan)
        if bad:
            print("不能执行：")
            for b in bad:
                print(f"  - {b}")
            return 1
        others = other_connections(c)
        if others:
            print(f"库里还有 {len(others)} 个其他连接（服务没停干净，或开着 Navicat 等客户端），执行前先断开：")
            for o in others:
                print(f"  id={o['id']} {o['user']}@{o['host']} {o['command']} {o['time']}s")
            if a.yes:
                print("未执行：断开上面的连接后重新执行")
                return 1
        if not a.yes:
            print("检查通过。确认已停服务、已备份整库后，加 --yes 执行")
            return 0
        execute(c, plan)
        after = inspect(c, keep)
    moved = "，".join(f"{t} {plan.rows.get(t, 0)} 行" for t in plan.carry) or "无"
    print(
        f"已完成：保留 {', '.join(keep)}；登记表搬到新表（{moved}）；按 V1 重建 {len(plan.create)} 张表；"
        f"sn_seq 写回 {len(plan.seq_rows)} 行"
    )
    missing = [t for t, _ in after.creates if t not in after.existing]
    if problems(after) or missing:
        print("复查发现问题：", problems(after), f"缺表 {missing}" if missing else "")
        return 1
    print("启动服务后日志应有 partition_added、sn_center_ready，不应有 migration_checksum_mismatch")
    print("登记表已保留：不要再导入重建前导出的登记表文件（导入是追加，会重复）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
