"""登记表的提交记录：后退、前进、撤销某条提交、发布版本、回滚（整表或单行）。所有页面账户都可用，每步留操作痕迹。

类似 git：登记表的每次改动（增、改、删行，导入，增、改、删列）都自动「提交」一条（register.record），
提交里存每个被改的行 / 列改前、改后的完整内容；本模块的操作本身也是一条新提交，历史只增不删。

- 后退（UNDO）：撤销最近一条仍有效的提交（不论是谁改的），把它改过的行 / 列恢复为改前的样子；可以连续后退。
- 前进（REDO）：重做最近一次后退；后退之后有了新提交（任何人改了登记表）就不能再前进。
- 撤销某条提交（REVERT）：在提交记录里单独撤销较早的一条；它改过的行 / 列之后又被改过时拒绝（请用回滚）。
- 发布：给当前时刻起名（版本），之后可整表回滚到这个版本。
- 回滚（ROLLBACK）：整表回到某个版本或某条提交之后的样子：之后改过的行 / 列全部恢复，之后新增的删掉、删掉的恢复
  （删除的列连值一起回来）。回滚本身也是一条提交，可以再后退。
- 单行：查看一行的历史版本，把这一行恢复到其中某个版本（ROW_RESTORE）；已删除的行在整表提交记录里撤销删除或回滚。

后退 / 前进 / 撤销时先核对：要恢复的行 / 列现在的内容必须与那条提交改后的内容一致，否则说明之后又被改过，拒绝。
所有写都在 register.write_lock 内，与登记表的增删改、导入、列设置串行。
"""

from __future__ import annotations

import json
from datetime import datetime

from app.core import utils as util
from app.core.errors import ErrorCode, biz
from app.core.security import CurrentUser
from app.db.session import db
from app.modules.report.services import register as reg
from app.platform import audit

#: 后退 / 前进本身不算「直接修改」：后退找最近一条有效的直接修改，前进找最近一次后退
_NOT_REGULAR = ("UNDO", "REDO")
#: 提交详情、单行历史最多返回的改动条数
DETAIL_MAX = 500
#: 冲突时列出的对象个数
CONFLICT_SHOW = 5
RELEASE_NAME_MAX = 64


# ================================================================== 读


def _commit(cid: int) -> dict:
    c = db.one("SELECT * FROM rpt_register_commit WHERE id = %s", cid)
    if c is None:
        raise biz(ErrorCode.REPORT_REGISTER_COMMIT_NOT_FOUND)
    return c


def _brief(c: dict | None) -> dict | None:
    if c is None:
        return None
    return {
        "id": c["id"],
        "kind": c["kind"],
        "summary": c["summary"],
        "created_by": c["created_by"],
        "created_name": c["created_name"],
        "created_at": util.jv(c["created_at"]),
    }


def _undo_target() -> dict | None:
    """最近一条仍有效的直接修改（后退的对象）。"""
    return db.one(
        "SELECT * FROM rpt_register_commit WHERE kind NOT IN ('UNDO', 'REDO') AND undone_by IS NULL "
        "ORDER BY id DESC LIMIT 1"
    )


def _redo_target() -> dict | None:
    """最近一次后退所撤销的提交（前进的对象）：只认最后一条直接修改之后的后退。"""
    last = int(db.scalar("SELECT COALESCE(MAX(id), 0) FROM rpt_register_commit WHERE kind NOT IN ('UNDO', 'REDO')"))
    return db.one(
        "SELECT t.* FROM rpt_register_commit u JOIN rpt_register_commit t ON t.id = u.target_id "
        "WHERE u.kind = 'UNDO' AND u.id > %s AND t.undone_by = u.id ORDER BY u.id DESC LIMIT 1",
        last,
    )


def head() -> dict:
    """最新提交 id、现在后退 / 前进各会撤销 / 重做哪一条（页面按钮的提示）。"""
    return {
        "head": int(db.scalar("SELECT COALESCE(MAX(id), 0) FROM rpt_register_commit")),
        "undo": _brief(_undo_target()),
        "redo": _brief(_redo_target()),
    }


def _releases_at(ids: list[int]) -> dict[int, list[str]]:
    if not ids:
        return {}
    rows = db.all(
        f"SELECT commit_id, name FROM rpt_register_release WHERE commit_id IN ({','.join(['%s'] * len(ids))}) "
        "ORDER BY id",
        *ids,
    )
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(r["commit_id"], []).append(r["name"])
    return out


def _commit_json(c: dict, releases: dict[int, list[str]]) -> dict:
    out = _brief(c) or {}
    out.update(
        {
            "row_id": c["row_id"],
            "target_id": c["target_id"],
            "undone_by": c["undone_by"],
            "n_changes": c["n_changes"],
            "releases": releases.get(c["id"], []),
        }
    )
    return out


def commits(page: util.Page, row_id: int | None = None) -> dict:
    """提交记录，新的在前；row_id：只看改过这一行的提交。"""
    if row_id is not None:
        where = " WHERE id IN (SELECT commit_id FROM rpt_register_change WHERE entity = 'row' AND entity_id = %s)"
        args: list = [row_id]
    else:
        where, args = "", []
    total = int(db.scalar(f"SELECT COUNT(*) FROM rpt_register_commit{where}", *args) or 0)
    rows = db.all(
        f"SELECT * FROM rpt_register_commit{where} ORDER BY id DESC LIMIT %s, %s", *args, page.offset, page.size
    )
    rel = _releases_at([r["id"] for r in rows])
    out = util.page_result([_commit_json(r, rel) for r in rows], total, page)
    out.update(head())
    return out


def _load(v: object) -> dict | None:
    if v is None:
        return None
    return json.loads(v) if isinstance(v, (str, bytes)) else v


def _col_labels() -> dict[str, str]:
    """列键 → 列名（内置列 + 全部新增列，含已删除的），用于显示改动。"""
    out = dict(reg.BUILTIN_LABELS)
    for r in reg.all_cols(lock=False).values():
        out[f"c{r['id']}"] = r["label"]
    return out


def _deleted_keys() -> list[str]:
    """已删除列的键：页面在列名后标「已删除」（按界面语言）。"""
    return [f"c{r['id']}" for r in reg.all_cols(lock=False).values() if r["deleted_at"] is not None]


def _change_json(ch: dict) -> dict:
    return {
        "id": ch["id"],
        "commit_id": ch["commit_id"],
        "entity": ch["entity"],
        "entity_id": ch["entity_id"],
        "before": reg.data_of(_load(ch["before_json"])),
        "after": reg.data_of(_load(ch["after_json"])),
    }


def commit_detail(cid: int) -> dict:
    """一条提交改了哪些行 / 列（改前、改后的内容），最多 DETAIL_MAX 条。"""
    c = _commit(cid)
    chs = db.all("SELECT * FROM rpt_register_change WHERE commit_id = %s ORDER BY id LIMIT %s", cid, DETAIL_MAX)
    return {
        "commit": _commit_json(c, _releases_at([cid])),
        "changes": [_change_json(x) for x in chs],
        "truncated": c["n_changes"] > len(chs),
        "labels": _col_labels(),
        "deleted_keys": _deleted_keys(),
    }


def row_history(row_id: int) -> dict:
    """一行的历史版本（新的在前）：每条是一次提交后这一行的内容（after 为空 = 这次被删除）。"""
    chs = db.all(
        "SELECT * FROM rpt_register_change WHERE entity = 'row' AND entity_id = %s ORDER BY id DESC LIMIT %s",
        row_id,
        DETAIL_MAX,
    )
    commits_by = {
        c["id"]: c
        for c in (
            db.all(
                f"SELECT * FROM rpt_register_commit WHERE id IN ({','.join(['%s'] * len(chs))})",
                *[x["commit_id"] for x in chs],
            )
            if chs
            else []
        )
    }
    rel = _releases_at(list(commits_by))
    items = []
    for x in chs:
        c = commits_by.get(x["commit_id"])
        if c is None:
            continue
        items.append({**_change_json(x), "commit": _commit_json(c, rel)})
    exists = db.scalar("SELECT COUNT(*) FROM rpt_register WHERE id = %s", row_id)
    return {
        "row_id": row_id,
        "exists": bool(exists),
        "items": items,
        "labels": _col_labels(),
        "deleted_keys": _deleted_keys(),
    }


def releases() -> dict:
    rows = db.all("SELECT * FROM rpt_register_release ORDER BY id DESC")
    return {
        "items": [
            {
                "id": r["id"],
                "name": r["name"],
                "note": r["note"],
                "commit_id": r["commit_id"],
                "created_by": r["created_by"],
                "created_name": r["created_name"],
                "created_at": util.jv(r["created_at"]),
            }
            for r in rows
        ]
    }


# ================================================================== 把行 / 列改成指定的样子


def _current(entity: str, eid: int) -> dict | None:
    if entity == "row":
        return reg.row_snap(db.one("SELECT * FROM rpt_register WHERE id = %s FOR UPDATE", eid))
    return reg.col_snap(db.one("SELECT * FROM rpt_register_col WHERE id = %s FOR UPDATE", eid))


def _meta_time(meta: dict, key: str) -> datetime:
    v = meta.get(key)
    try:
        return datetime.strptime(str(v), util.TS)
    except (TypeError, ValueError):
        return util.now()


def _apply(cu: CurrentUser, entity: str, eid: int, cur: dict | None, target: dict | None) -> None:
    """把一行 / 一列改成 target（None = 删除；原来没有 = 按快照里的创建人 / 时间以原 id 新建）。"""
    who, name, now = cu.emp_no or "system", util.cut(cu.name or "", 64), util.now()
    if entity == "row":
        if target is None:
            db.exec("DELETE FROM rpt_register WHERE id = %s", eid)
            return
        ext = target.get("ext") or {}
        # 可空列（年度、生产组织）空为 NULL；2026-12-10 之前的快照没有生产组织，恢复为空
        vals = [target.get(k) if k in reg.NULLABLE else (target.get(k) or "") for k in reg.ROW_DATA if k != "ext"]
        ext_json = json.dumps(ext, ensure_ascii=False, sort_keys=True) if ext else None
        if cur is not None:
            sets = ", ".join(f"{k} = %s" for k in reg.ROW_DATA)
            db.exec(
                f"UPDATE rpt_register SET {sets}, ver = ver + 1, updated_by = %s, updated_name = %s, updated_at = %s "
                "WHERE id = %s",
                *vals,
                ext_json,
                who,
                name,
                now,
                eid,
            )
        else:
            meta = target.get("_meta") or {}
            cols = ", ".join(reg.ROW_DATA)
            db.exec(
                f"INSERT INTO rpt_register(id, {cols}, ver, created_by, created_name, created_at, updated_by, "
                f"updated_name, updated_at) VALUES (%s, {', '.join(['%s'] * len(reg.ROW_DATA))}, 1, %s, %s, %s, "
                "%s, %s, %s)",
                eid,
                *vals,
                ext_json,
                meta.get("created_by") or who,
                meta.get("created_name") or "",
                _meta_time(meta, "created_at"),
                who,
                name,
                now,
            )
        return
    if target is None:
        db.exec("DELETE FROM rpt_register_col WHERE id = %s", eid)
        return
    deleted_at = now if target.get("deleted") else None
    if cur is not None:
        if cur.get("deleted") and target.get("deleted"):
            # 仍是删除状态：不改删除时间
            db.exec(
                "UPDATE rpt_register_col SET label = %s, after_key = %s, ver = ver + 1, updated_by = %s, "
                "updated_name = %s, updated_at = %s WHERE id = %s",
                target["label"],
                target["after_key"],
                who,
                name,
                now,
                eid,
            )
            return
        db.exec(
            "UPDATE rpt_register_col SET label = %s, after_key = %s, deleted_at = %s, ver = ver + 1, updated_by = %s, "
            "updated_name = %s, updated_at = %s WHERE id = %s",
            target["label"],
            target["after_key"],
            deleted_at,
            who,
            name,
            now,
            eid,
        )
    else:
        meta = target.get("_meta") or {}
        db.exec(
            "INSERT INTO rpt_register_col(id, label, after_key, ver, created_by, created_name, created_at, "
            "updated_by, updated_name, updated_at, deleted_at) VALUES (%s, %s, %s, 1, %s, %s, %s, %s, %s, %s, %s)",
            eid,
            target["label"],
            target["after_key"],
            meta.get("created_by") or who,
            meta.get("created_name") or "",
            _meta_time(meta, "created_at"),
            who,
            name,
            now,
            deleted_at,
        )


def _what(entity: str, eid: int, snap: dict | None) -> str:
    if entity == "row":
        order = (snap or {}).get("order_text")
        return f"第 #{eid} 行" + (f"（{order}）" if order else "")
    return f"列「{(snap or {}).get('label', eid)}」"


def _check_cols() -> None:
    """恢复后在用的新增列：列名不重复、不超过上限（恢复了已删除的列、又新建过同名列时会冲突）。"""
    active = [r for r in reg.all_cols().values() if r["deleted_at"] is None]
    seen: dict[str, str] = {}
    for r in active:
        k = reg._norm(r["label"])
        if k in seen:
            raise biz(ErrorCode.REPORT_REGISTER_COL_RESTORE_DUP, label=r["label"])
        seen[k] = r["label"]
    if len(active) > reg.MAX_COLS:
        raise biz(ErrorCode.REPORT_REGISTER_COL_TOO_MANY, max=reg.MAX_COLS)


def _move(
    cu: CurrentUser,
    kind: str,
    summary: str,
    steps: list[tuple[str, int, dict | None, dict | None]],
    check: bool,
    row_id: int | None = None,
    target_id: int | None = None,
) -> tuple[int, int]:
    """steps：(row / col, id, 应有的现状（check 时核对）, 要改成的样子)。改完记一条提交，返回 (提交 id, 改了几处)。"""
    current = {(e, i): _current(e, i) for e, i, _x, _t in steps}
    if check:
        bad = [(e, i, x or t) for e, i, x, t in steps if reg.data_of(current[(e, i)]) != reg.data_of(x)]
        if bad:
            names = "、".join(_what(e, i, current[(e, i)] or snap) for e, i, snap in bad[:CONFLICT_SHOW])
            more = "等" if len(bad) > CONFLICT_SHOW else ""
            raise biz(ErrorCode.REPORT_REGISTER_HISTORY_CONFLICT, what=names + more)
    changes = []
    for e, i, _expect, target in steps:
        cur = current[(e, i)]
        if reg.data_of(cur) == reg.data_of(target):
            continue
        _apply(cu, e, i, cur, target)
        changes.append((e, i, cur, _current(e, i)))
    _check_cols()
    cid = reg.record(cu, kind, summary, changes, row_id, target_id)
    return cid, len(changes)


def _changes_of(cid: int) -> list[dict]:
    return db.all("SELECT * FROM rpt_register_change WHERE commit_id = %s ORDER BY id", cid)


def _inverse(cid: int) -> list[tuple[str, int, dict | None, dict | None]]:
    """撤销一条提交：按相反顺序把改后的样子恢复为改前的样子。"""
    return [
        (x["entity"], x["entity_id"], _load(x["after_json"]), _load(x["before_json"]))
        for x in reversed(_changes_of(cid))
    ]


def _forward(cid: int) -> list[tuple[str, int, dict | None, dict | None]]:
    return [(x["entity"], x["entity_id"], _load(x["before_json"]), _load(x["after_json"])) for x in _changes_of(cid)]


def _audit(cu: CurrentUser, action: str, cid: int, n: int, info: str) -> None:
    audit.record(cu, audit.entry(action).request(f"commit-{cid}").count(n).info(info))


def _expect(t: dict | None, expect_id: object, nothing: ErrorCode) -> dict:
    if t is None:
        raise biz(nothing)
    if expect_id is not None and str(expect_id) != str(t["id"]):
        raise biz(ErrorCode.REPORT_REGISTER_HISTORY_CHANGED)
    return t


# ================================================================== 后退、前进、撤销、回滚、单行恢复、发布


def undo(cu: CurrentUser, expect_id: object = None) -> dict:
    """后退一步：撤销最近一条仍有效的提交。expect_id：页面上显示的那条（期间别人又改了就拒绝，刷新后再点）。"""
    with reg.write_lock(), db.tx():
        t = _expect(_undo_target(), expect_id, ErrorCode.REPORT_REGISTER_NOTHING_TO_UNDO)
        info = f"后退：撤销 #{t['id']} {t['summary']}"
        cid, n = _move(cu, "UNDO", info, _inverse(t["id"]), True, t["row_id"], t["id"])
        db.exec("UPDATE rpt_register_commit SET undone_by = %s WHERE id = %s", cid, t["id"])
        if t["kind"] == "REVERT" and t["target_id"]:
            # 后退的是一次「撤销某条提交」：被撤销的那条重新有效
            db.exec("UPDATE rpt_register_commit SET undone_by = NULL WHERE id = %s", t["target_id"])
        _audit(cu, audit.REPORT_REGISTER_UNDO, cid, n, info)
    return {"commit_id": cid, "changes": n, **head()}


def redo(cu: CurrentUser, expect_id: object = None) -> dict:
    """前进一步：重做最近一次后退撤销的提交（后退之后有新提交时不能前进）。"""
    with reg.write_lock(), db.tx():
        t = _expect(_redo_target(), expect_id, ErrorCode.REPORT_REGISTER_NOTHING_TO_REDO)
        info = f"前进：重做 #{t['id']} {t['summary']}"
        cid, n = _move(cu, "REDO", info, _forward(t["id"]), True, t["row_id"], t["id"])
        db.exec("UPDATE rpt_register_commit SET undone_by = NULL WHERE id = %s", t["id"])
        if t["kind"] == "REVERT" and t["target_id"]:
            db.exec("UPDATE rpt_register_commit SET undone_by = %s WHERE id = %s", t["id"], t["target_id"])
        _audit(cu, audit.REPORT_REGISTER_REDO, cid, n, info)
    return {"commit_id": cid, "changes": n, **head()}


def revert(cu: CurrentUser, commit_id: int) -> dict:
    """单独撤销某一条提交（git revert）：它改过的行 / 列之后又被改过时拒绝。"""
    with reg.write_lock(), db.tx():
        t = _commit(commit_id)
        if t["kind"] in _NOT_REGULAR or t["undone_by"] is not None:
            raise biz(ErrorCode.REPORT_REGISTER_NOT_REVERTIBLE)
        info = f"撤销 #{t['id']} {t['summary']}"
        cid, n = _move(cu, "REVERT", info, _inverse(t["id"]), True, t["row_id"], t["id"])
        db.exec("UPDATE rpt_register_commit SET undone_by = %s WHERE id = %s", cid, t["id"])
        _audit(cu, audit.REPORT_REGISTER_REVERT, cid, n, info)
    return {"commit_id": cid, "changes": n, **head()}


def _target_states(after_id: int, row_id: int | None = None) -> list[tuple[str, int, None, dict | None]]:
    """提交 after_id 之后改过的每个行 / 列，在 after_id 时的样子 = 之后第一次改动的改前内容。"""
    sql = (
        "SELECT c.entity, c.entity_id, c.before_json FROM rpt_register_change c JOIN ("
        "SELECT entity, entity_id, MIN(id) AS mid FROM rpt_register_change WHERE commit_id > %s"
        + (" AND entity = 'row' AND entity_id = %s" if row_id is not None else "")
        + " GROUP BY entity, entity_id) m ON c.id = m.mid ORDER BY c.entity, c.entity_id"
    )
    args = [after_id] + ([row_id] if row_id is not None else [])
    return [(r["entity"], r["entity_id"], None, _load(r["before_json"])) for r in db.all(sql, *args)]


def rollback(cu: CurrentUser, commit_id: int) -> dict:
    """整表回滚到提交 commit_id 之后的样子（0 = 开始记录之前）：之后改过的行 / 列全部恢复，
    之后新增的删掉、删除的恢复（删除的列连值一起回来）。回滚本身记一条提交，可再后退。"""
    with reg.write_lock(), db.tx():
        if commit_id != 0:
            _commit(commit_id)
        names = _releases_at([commit_id]).get(commit_id, [])
        label = f"版本「{'、'.join(names)}」（#{commit_id}）" if names else f"#{commit_id} 之后"
        steps = _target_states(commit_id)
        if not steps:
            raise biz(ErrorCode.REPORT_REGISTER_NOTHING_TO_ROLLBACK)
        info = f"回滚到{label}"
        cid, n = _move(cu, "ROLLBACK", info, steps, False, None, commit_id)
        if n == 0:
            # 之后改过的都已改回原样：不记空提交（抛错回滚事务）
            raise biz(ErrorCode.REPORT_REGISTER_NOTHING_TO_ROLLBACK)
        _audit(cu, audit.REPORT_REGISTER_ROLLBACK, cid, n, f"{info}，恢复 {n} 处")
    return {"commit_id": cid, "changes": n, **head()}


def restore_row(cu: CurrentUser, row_id: int, commit_id: int) -> dict:
    """单行恢复到某条提交之后这一行的样子（行已删除时按原 id 恢复）。"""
    with reg.write_lock(), db.tx():
        ch = db.one(
            "SELECT * FROM rpt_register_change WHERE commit_id = %s AND entity = 'row' AND entity_id = %s",
            commit_id,
            row_id,
        )
        if ch is None:
            raise biz(ErrorCode.REPORT_REGISTER_COMMIT_NOT_FOUND)
        target = _load(ch["after_json"])
        if target is None:
            raise biz(ErrorCode.REPORT_REGISTER_ROW_VERSION_DELETED)
        cur = _current("row", row_id)
        if reg.data_of(cur) == reg.data_of(target):
            raise biz(ErrorCode.REPORT_REGISTER_NOTHING_TO_ROLLBACK)
        info = f"#{row_id}（{target.get('order_text') or ''}）恢复到 #{commit_id} 的版本"
        cid, n = _move(cu, "ROW_RESTORE", info, [("row", row_id, None, target)], False, row_id, commit_id)
        _audit(cu, audit.REPORT_REGISTER_RESTORE, cid, n, info)
    return {"commit_id": cid, "changes": n, **head()}


def release(cu: CurrentUser, body: dict) -> dict:
    """发布：给当前最新的提交起名（版本），之后可回滚到这个版本。"""
    name = util.trim(body.get("name") if isinstance(body.get("name"), str) else None)
    note = util.trim(body.get("note") if isinstance(body.get("note"), str) else None)
    if not name or len(name) > RELEASE_NAME_MAX:
        raise biz(ErrorCode.REPORT_REGISTER_RELEASE_NAME, max=RELEASE_NAME_MAX)
    with reg.write_lock(), db.tx():
        at = int(db.scalar("SELECT COALESCE(MAX(id), 0) FROM rpt_register_commit"))
        rid = db.insert(
            "INSERT INTO rpt_register_release(name, note, commit_id, created_by, created_name, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            name,
            util.cut(note, 500),
            at,
            cu.emp_no,
            util.cut(cu.name or "", 64),
            util.now(),
        )
        audit.record(
            cu,
            audit.entry(audit.REPORT_REGISTER_RELEASE)
            .request(f"release-{rid}")
            .info(f"发布版本「{name}」（#{at}）" + (f"：{note}" if note else "")),
        )
    return {"id": rid, "commit_id": at, **releases()}
