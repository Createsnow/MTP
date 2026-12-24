"""SN 分配页按 PI / 单据操作（F-10 第 3、5 条，F-11 第 6 条）：待分配列表按 PI 列出、可展开单据；
详情给出各单据没推完的号（页面据此决定唯一的按钮）；
「继续推送」可只重推所选单据的批次，不动同组织同 PI 别的单据停下的批次。"""

from __future__ import annotations

import pytest
from conftest import MES, emp, m, ok, uid, xlsx_rows

from app.core.config import settings


def make(w, *qtys: int, batch_size: int = 5000):
    """一个组织、一张 PI、每个枚数一张单据，号已生成。返回（组织，PI，单据列表）。"""
    org, pi = w.org(uid("O")[:10]), uid("PI")
    w.enable_mes(org, batch_size=batch_size)
    bills = [f"{uid('MO')}-{i}" for i in range(len(qtys))]
    for no, n in zip(bills, qtys, strict=True):
        w.order(no, org, "C1", pi, ("M1", n))
    ok(w.bind_pi(pi, w.rule("P" + uid("").replace("-", ""))))
    w.generate(pi)
    return org, pi, bills


def fail_each(w, org: str, pi: str, bills: list[str], mode: str = "reject") -> None:
    """逐张单据分配并推送失败，之后 MES 恢复正常。"""
    MES.set_fault(org, {"mode": mode})
    for no in bills:
        w.allocate(pi, bills=[no])
        w.push()
    MES.clear_fault(org)


def resume(w, org: str, pi: str, bill: str):
    return w.api.post("/api/delivery/resume", m(factory_code=org, key=pi, bill_no=bill), w.admin)


def sent(sql, org: str) -> list[tuple]:
    rows = sql.all("SELECT result, qty, push_count FROM sn_delivery_batch WHERE factory_code = %s ORDER BY id", org)
    return [(x["result"], x["qty"], x["push_count"]) for x in rows]


def scope(w, pi: str, bill: str) -> tuple | None:
    """详情里该单据没推完的号：（未入批枚数，停下的批次数，在途的批次数）；都推完时为 None。"""
    x = ok(w.api.get(f"/api/allocation/context?pi={pi}", w.admin))["scopes"].get(bill)
    return x and (x[0]["unbatched"], len(x[0]["broken"]), len(x[0]["inflight"]))


def pis(w, q: str, token: str | None = None) -> list[dict]:
    return ok(w.api.get(f"/api/allocation/pis?q={q}", token or w.admin))["items"]


def test_pis_lists_open_bills_under_pi(w):
    """每张 PI 一行，带没分配完的单据；按单据编号也能查到，列出整张 PI；全部分配完的单据、PI 不再列出。"""
    org, pi, (a, b) = make(w, 3, 2)
    row = pis(w, b)[0]
    assert (row["pi_no"], row["bill_no"], row["qty"], row["state"]) == (pi, "", 5, "PENDING")
    assert [(x["bill_no"], x["qty"], x["state"]) for x in row["children"]] == [(a, 3, "PENDING"), (b, 2, "PENDING")]
    fail_each(w, org, pi, [a])
    row = pis(w, pi)[0]
    assert row["state"] == "PENDING" and [x["state"] for x in row["children"]] == ["PROCESSING", "PENDING"]
    w.allocate(pi, bills=[b])
    w.push()
    row = pis(w, pi)[0]
    assert (row["qty"], row["state"]) == (3, "PROCESSING") and [x["bill_no"] for x in row["children"]] == [a]
    ok(resume(w, org, pi, a))
    w.push()
    assert pis(w, pi) == []


def test_pis_pages_by_pi_and_keeps_org_scope(w):
    """按 PI 分页；普通操作员只看到授权组织的单据，枚数也只算这些。"""
    a, b, pi = w.org(uid("O")[:10]), w.org(uid("O")[:10]), uid("PI")
    ba, bb = uid("MO"), uid("MO")
    w.order(ba, a, "C1", pi, ("M1", 3))
    w.order(bb, b, "C1", pi, ("M1", 2))
    ok(w.bind_pi(pi, w.rule("P" + uid("").replace("-", ""))))
    w.generate(pi)
    op = w.user(emp("F"), "operator", a)
    got = ok(w.api.get("/api/allocation/pis?page=1&page_size=1", op))
    assert got["total"] == 1 and got["summary"]["pending_alloc"] == 3
    row = got["items"][0]
    assert (row["pi_no"], row["qty"], [x["bill_no"] for x in row["children"]]) == (pi, 3, [ba])
    assert pis(w, bb, op) == [] and len(pis(w, bb)[0]["children"]) == 2


@pytest.mark.parametrize("mode", ["reject", "drop"])
def test_resume_only_this_bill(w, sql, mode):
    """两张单据都推送失败：在一张上续推，只重推它的批次，另一张不动、仍可单独续推。"""
    org, pi, (a, b) = make(w, 3, 2)
    fail_each(w, org, pi, [a, b], mode)
    before = sent(sql, org)
    assert scope(w, pi, a) == scope(w, pi, b) == (0, 1, 0)
    ok(resume(w, org, pi, b))
    assert scope(w, pi, b) == (0, 0, 1) and scope(w, pi, a) == (0, 1, 0), "点了续推马上算在推"
    assert sent(sql, org) == before, "点续推不改批次结果"
    w.push()
    assert sent(sql, org) == [before[0], ("SUCCESS", 2, before[1][2] + 1)] and scope(w, pi, b) is None
    ok(resume(w, org, pi, a))
    w.push()
    assert [x[0] for x in sent(sql, org)] == ["SUCCESS", "SUCCESS"]


def test_resume_bill_failing_again(w, sql):
    """单据有 2 个失败批次，续推又都失败：各重推一次后停下；别的单据失败的批次、已分配没推的号都不动。"""
    org, pi, (a, b, c) = make(w, 4, 2, 2, batch_size=2)
    MES.set_fault(org, {"mode": "reject"})
    for _ in range(2):
        w.allocate(pi, bills=[a])
        w.push()
    w.allocate(pi, bills=[b])
    w.push()
    assert sent(sql, org) == [("FAILED", 2, 1)] * 3
    ok(resume(w, org, pi, a))
    w.push()
    MES.clear_fault(org)
    assert sent(sql, org) == [("FAILED", 2, 2)] * 2 + [("FAILED", 2, 1)]
    assert scope(w, pi, a) == (0, 2, 0) and scope(w, pi, b) == (0, 1, 0)
    # 停下后照常分配第三张单据
    w.allocate(pi, bills=[c])
    w.push()
    assert sent(sql, org)[-1] == ("SUCCESS", 2, 1) and sent(sql, org)[:3] == [("FAILED", 2, 2)] * 2 + [("FAILED", 2, 1)]


def test_resume_bill_while_other_bill_waits_receipt(w, sql):
    """别的单据的批次在等回执时续推本单据：等它有结果后接着重推，它被退回也不耽误。"""
    org, pi, (a, b) = make(w, 3, 2)
    fail_each(w, org, pi, [a])
    w.allocate(pi, bills=[b])
    w.push(receipts=False)
    MES.take_outbox()
    assert scope(w, pi, b) == (0, 0, 1)
    ok(resume(w, org, pi, a))
    batch = sql.scalar("SELECT batch_no FROM sn_delivery_batch WHERE factory_code = %s ORDER BY id DESC LIMIT 1", org)
    ok(w.mes_receipt(w.receipt_token(org), {"batchNo": batch, "code": "NG", "message": "退回"}))
    w.push()
    assert sent(sql, org) == [("SUCCESS", 3, 2), ("FAILED", 2, 1)]


def test_resume_bill_retries_automatically(w, sql, monkeypatch):
    """续推时没送达：照样自动重试，不被同 PI 别的失败批次挡住。"""
    org, pi, (a, b) = make(w, 3, 2)
    fail_each(w, org, pi, [a, b])
    monkeypatch.setattr(type(settings), "push_retry_intervals", property(lambda s: [5]))
    MES.set_fault(org, {"mode": "drop"})
    ok(resume(w, org, pi, b))
    w.push()
    MES.clear_fault(org)
    assert scope(w, pi, b) == (0, 0, 1) and sent(sql, org)[1][2] == 2
    sql.exec(
        "UPDATE sn_delivery_batch SET next_retry_at = '2020-01-01' WHERE factory_code = %s "
        "AND next_retry_at IS NOT NULL",
        org,
    )
    sql.exec("UPDATE sn_push_task SET run_after = '2020-01-01' WHERE factory_code = %s", org)
    w.push()
    assert sent(sql, org) == [("FAILED", 3, 1), ("SUCCESS", 2, 3)]


def test_batch_shared_by_two_bills(w, sql):
    """一批里有两张单据的号：在其中一张上续推，整批重推，两张都完成。批次列表可只看含某张单据的。"""
    org, pi, (a, b, c) = make(w, 3, 2, 1)
    MES.set_fault(org, {"mode": "reject"})
    w.allocate(pi, bills=[a, b])
    w.push()
    MES.clear_fault(org)
    w.allocate(pi, bills=[c])
    w.push()
    assert [x[1] for x in sent(sql, org)] == [5, 1]
    listed = ok(w.api.get(f"/api/delivery/batches?pi={pi}&bill_no={b}", w.admin))
    assert listed["total"] == 1 and listed["items"][0]["qty"] == 5
    ok(resume(w, org, pi, b))
    w.push()
    assert sent(sql, org) == [("SUCCESS", 5, 2), ("SUCCESS", 1, 1)]
    assert scope(w, pi, a) is None and scope(w, pi, b) is None


def test_resume_bill_nothing(w):
    """该单据没有未确认、失败的批次：提示没有可推送的，不去推别的单据。"""
    org, pi, (a, b) = make(w, 3, 2)
    fail_each(w, org, pi, [a])
    assert resume(w, org, pi, b).code == "PUSH_NOTHING"


def test_allocated_tab_and_download_by_pi_or_bill(w):
    """「已分配」按 PI 列出已分配完的单据；明细、下载填单据为该单据，不填为整张 PI 已分配完的单据，不含没推送完的。"""
    org, pi, (a, b, c) = make(w, 3, 2, 4)
    fail_each(w, org, pi, [c])
    w.allocate(pi, bills=[b])
    w.allocate(pi, bills=[a])
    w.push()
    row = ok(w.api.get(f"/api/allocation/pis?tab=ALLOCATED&q={pi}", w.admin))["items"][0]
    assert (row["qty"], row["state"], [x["bill_no"] for x in row["children"]]) == (5, "ALLOCATED", [a, b])
    assert [x["bill_no"] for x in pis(w, pi)[0]["children"]] == [c], "没推送完的单据仍在待分配"

    def rows(q: str) -> list[list]:
        r = w.api.client.get(f"/api/export/file?pi={pi}{q}", headers={"Authorization": f"Bearer {w.admin}"})
        assert r.status_code == 200, r.text
        return xlsx_rows(r.content)[1:]

    whole = rows("")
    assert [r[1] for r in whole] == [a] * 3 + [b] * 2
    assert whole == rows(f"&bill_no={a}") + rows(f"&bill_no={b}"), "整张 PI = 各单据依次相接"
    got = ok(w.api.get(f"/api/export/items?pi={pi}&page_size=50", w.admin))
    assert [(x["bill_no"], x["sn"]) for x in got["items"]] == [(r[1], r[5]) for r in whole], "明细与下载同一顺序"
    assert [r[5] for r in rows(f"&sn_from={whole[1][5]}&sn_to={whole[3][5]}")] == [r[5] for r in whole[1:4]]
    lines = ok(w.api.get(f"/api/export/lines?pi={pi}", w.admin)).body
    assert [(x["bill_no"], x["qty"], x["bill_org_code"]) for x in lines] == [(a, 3, org), (b, 2, org)]


def test_pi_download_keeps_org_scope(w):
    """普通操作员按 PI 下载只有授权组织的号；该 PI 没有已分配完的单据时提示没有。"""
    org, pi, (a, _b) = make(w, 3, 2)
    url = f"/api/export/file?pi={pi}"
    assert w.api.get(url, w.admin).code == "EXPORT_NOTHING"
    w.allocate(pi, bills=[a])
    w.push()
    mine, other = w.user(emp("F"), "operator", org), w.user(emp("F"), "operator", w.org(uid("O")[:10]))
    assert ok(w.api.get(f"/api/export/items?pi={pi}", mine))["total"] == 3
    assert ok(w.api.get(f"/api/export/items?pi={pi}", other))["total"] == 0
    assert w.api.get(url, other).code == "EXPORT_NOTHING"
