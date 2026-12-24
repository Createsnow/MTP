"""推送失败的批次不挡住别的号（F-11 第 5、6 条）：同一 PI 别的组织、同组织别的物料行照常分配推送；转移的批次同样
不被挡住；失败的批次不重发，留给「继续推送」。"""

from __future__ import annotations

import pytest
from conftest import MES, m, ok, uid
from test_transfers import org_direct

from app.core.config import settings
from app.core.security import CurrentUser
from app.modules.sn.services import delivery
from app.modules.sn.services.delivery import push


def two_orgs(w, monkeypatch, mode: str = "reject"):
    """同一 PI：甲的单据有 M1（3 枚）、M2（2 枚），乙的单据 4 枚。甲只分配 M1、推送失败停下，之后 MES 恢复正常。
    返回 (甲, 乙, PI, 甲的单据, 乙的单据)。"""
    a, b = w.org(uid("A")), w.org(uid("B"))
    w.enable_mes(a)
    w.enable_mes(b)
    pi, ba, bb = uid("PI"), uid("MO"), uid("MO")
    w.order(ba, a, "C1", pi, ("M1", 3), ("M2", 2))
    w.order(bb, b, "C1", pi, ("M1", 4))
    ok(w.bind_pi(pi, w.rule("P" + uid("").replace("-", ""))))
    w.generate(pi)
    MES.set_fault(a, {"mode": mode})
    w.allocate(pi, lines=[(ba, 1)])
    with monkeypatch.context() as mp:
        if mode == "no_receipt":
            mp.setattr(type(settings), "push_receipt_waits", property(lambda s: [0, 0]))
        w.push()
    MES.clear_fault(a)
    return a, b, pi, ba, bb


def sent(sql, org: str, btype: str = "NEW") -> list[tuple]:
    """组织的批次，按建立先后：（结果，枚数，发送次数）。"""
    rows = sql.all(
        "SELECT result, qty, push_count FROM sn_delivery_batch WHERE factory_code = %s AND batch_type = %s ORDER BY id",
        org,
        btype,
    )
    return [(x["result"], x["qty"], x["push_count"]) for x in rows]


def status(w, pi: str, org: str) -> tuple:
    """分配页上该组织的（任务状态，是否推送中断，已分配还没推的枚数）。"""
    ctx = ok(w.api.get(f"/api/allocation/context?pi={pi}", w.admin))
    p = next(x for x in ctx["push"] if x["factory_code"] == org)
    return p["task"]["state"], p["interrupted"], p["idle"]


def resume(w, org: str, key: str) -> None:
    ok(w.api.post("/api/delivery/resume", m(factory_code=org, key=key), w.admin))


@pytest.mark.parametrize("mode", ["reject", "drop", "no_receipt"])
def test_failed_line_blocks_neither_other_org_nor_other_line(w, sql, monkeypatch, mode):
    """整批退回、没送达、没有回执而停下：乙的单据、甲的另一物料行照常推送，失败的批次不重发；续推后全部完成。"""
    a, b, pi, ba, bb = two_orgs(w, monkeypatch, mode)
    failed = sent(sql, a)[0]
    assert failed[0] != "SUCCESS" and status(w, pi, a) == ("STOPPED", True, 0)
    w.allocate(pi, bills=[bb])
    w.push()
    assert sent(sql, b) == [("SUCCESS", 4, 1)] and sent(sql, a) == [failed]
    w.allocate(pi, lines=[(ba, 2)])
    w.push()
    assert sent(sql, a) == [failed, ("SUCCESS", 2, 1)]
    assert status(w, pi, a) == ("STOPPED", True, 0), "失败的批次还在：仍为推送中断"
    resume(w, a, pi)
    w.push()
    assert [x[0] for x in sent(sql, a)] == ["SUCCESS", "SUCCESS"] and status(w, pi, a) == ("DONE", False, 0)


def test_new_failure_stops_again(w, sql):
    """一次分配 3 批、第 1 批失败：再点「分配」跳过它推第 2 批，第 2 批又失败即停，不把后面的一次全推出去。"""
    org, pi, bill = w.org(uid("O")), uid("PI"), uid("MO")
    w.enable_mes(org, batch_size=2)
    w.order(bill, org, "C1", pi, ("M1", 6))
    ok(w.bind_pi(pi, w.rule("P" + uid("").replace("-", ""))))
    w.generate(pi)
    MES.set_fault(org, {"mode": "reject"})
    w.allocate(pi)
    w.push()
    assert sent(sql, org) == [("FAILED", 2, 1)] and status(w, pi, org) == ("STOPPED", True, 4)
    pre = ok(w.api.post("/api/allocation/preview", m(pi_no=pi), w.admin))
    assert (pre["qty"], pre["requeue"], pre["pushes"]) == (4, 4, 2), "排在失败批次后面的号可再分配"
    w.allocate(pi)
    w.push()
    assert sent(sql, org) == [("FAILED", 2, 1)] * 2 and status(w, pi, org) == ("STOPPED", True, 2)
    MES.clear_fault(org)
    w.allocate(pi)
    w.push()
    assert sent(sql, org) == [("FAILED", 2, 1)] * 2 + [("SUCCESS", 2, 1)]


def test_waits_while_auto_retrying(w, sql, monkeypatch):
    """失败的批次还在自动重试：新分配的号等它；重试用尽停下后，再点「分配」即推送。"""
    with monkeypatch.context() as mp:
        mp.setattr(type(settings), "push_retry_intervals", property(lambda s: [5]))
        a, _b, pi, ba, _bb = two_orgs(w, monkeypatch, "drop")
        w.allocate(pi, lines=[(ba, 2)])
        w.push()
        assert sent(sql, a) == [("UNCONFIRMED", 3, 1)] and status(w, pi, a) == ("WAITING", False, 0)
        MES.set_fault(a, {"mode": "drop"})
        sql.exec("UPDATE sn_delivery_batch SET next_retry_at = '2020-01-01' WHERE factory_code = %s", a)
        sql.exec("UPDATE sn_push_task SET run_after = '2020-01-01' WHERE factory_code = %s", a)
        w.push()
        MES.clear_fault(a)
    assert status(w, pi, a) == ("STOPPED", True, 2)
    w.allocate(pi)
    w.push()
    assert sent(sql, a) == [("UNCONFIRMED", 3, 2), ("SUCCESS", 2, 1)]


@pytest.mark.parametrize("first", ["resume", "allocate"])
def test_resume_and_allocate_back_to_back(w, sql, monkeypatch, first):
    """「继续推送」与「分配」连着点（任务还在排队）：两个都生效；其间系统启动推送也不改掉。"""
    a, _b, pi, ba, _bb = two_orgs(w, monkeypatch)
    if first == "resume":
        resume(w, a, pi)
    w.allocate(pi, lines=[(ba, 2)])
    if first == "allocate":
        delivery.start_task(CurrentUser.system(), a, pi)
        assert sql.scalar("SELECT resend FROM sn_push_task WHERE factory_code = %s", a) == push.SKIP
        resume(w, a, pi)
    w.push()
    assert sent(sql, a) == [("SUCCESS", 3, 2), ("SUCCESS", 2, 1)]


def test_allocate_while_finishing_is_not_missed(w, sql, monkeypatch):
    """跳过失败批次、推完正要收尾时又分配了新号：再排一次，不漏推。"""
    a, _b, pi, ba, _bb = two_orgs(w, monkeypatch)
    w.order(ba, a, "C1", pi, ("M1", 3), ("M2", 2), ("M3", 1))
    w.generate(pi, lines=[(ba, 3)])
    real, hit = push._end_task, []

    def end(t, state, *args, **kw):
        if kw.get("rerun") and not hit:
            hit.append(state)
            w.allocate(pi, lines=[(ba, 3)])
        real(t, state, *args, **kw)

    monkeypatch.setattr(push, "_end_task", end)
    w.allocate(pi, lines=[(ba, 2)])
    w.push()
    assert hit == ["STOPPED"] and sent(sql, a) == [("FAILED", 3, 1), ("SUCCESS", 2, 1), ("SUCCESS", 1, 1)]


def test_transfer_in_not_blocked(w, sql, monkeypatch):
    """甲在本 PI 有失败批次，乙已推送的号转给甲：转入批次马上推送，失败的批次不重发。"""
    a, b, pi, _ba, bb = two_orgs(w, monkeypatch)
    w.allocate(pi, bills=[bb])
    w.push()
    ok(org_direct(w, b, pi, bb, a))
    w.push()
    assert sent(sql, a, "TRANSFER_IN") == [("SUCCESS", 4, 1)] and sent(sql, a) == [("FAILED", 3, 1)]
    assert sent(sql, b, "TRANSFER_OUT") == [("SUCCESS", 4, 1)]


def test_transfer_out_not_blocked_by_other_transfer_out(w, sql, monkeypatch):
    """来源组织的转出批次共用一个推送任务：前一张转组织单的转出失败，不挡住后一张。"""
    a, b, pi, ba, _bb = two_orgs(w, monkeypatch)
    resume(w, a, pi)
    w.allocate(pi, lines=[(ba, 2)])
    w.push()
    MES.set_fault(a, {"mode": "reject"})
    ok(org_direct(w, a, pi, ba, b, scope="MATERIAL", to_material=None, lines=[{"material_code": "M1"}]))
    w.push()
    MES.clear_fault(a)
    assert sent(sql, a, "TRANSFER_OUT") == [("FAILED", 3, 1)]
    ok(org_direct(w, a, pi, ba, b, scope="MATERIAL", to_material=None, lines=[{"material_code": "M2"}]))
    w.push()
    assert sent(sql, a, "TRANSFER_OUT") == [("FAILED", 3, 1), ("SUCCESS", 2, 1)]


def test_resume_sends_waiting_transfer_first(w, sql, monkeypatch):
    """转移时失败的批次还在自动重试，之后重试用尽：转入批次停在库里没发过。点「继续推送」先发它，
    失败的批次重推后又被退回也不影响它。"""
    with monkeypatch.context() as mp:
        mp.setattr(type(settings), "push_retry_intervals", property(lambda s: [5]))
        a, b, pi, _ba, bb = two_orgs(w, monkeypatch, "drop")
        w.allocate(pi, bills=[bb])
        w.push()
        ok(org_direct(w, b, pi, bb, a))
        MES.set_fault(a, {"mode": "drop"})
        sql.exec("UPDATE sn_delivery_batch SET next_retry_at = '2020-01-01' WHERE factory_code = %s", a)
        sql.exec("UPDATE sn_push_task SET run_after = '2020-01-01' WHERE factory_code = %s", a)
        w.push()
        MES.clear_fault(a)
    assert sent(sql, a, "TRANSFER_IN") == [("UNCONFIRMED", 4, 0)] and status(w, pi, a)[:2] == ("STOPPED", True)
    MES.behavior[a] = lambda batch, h: (400, {"code": "BAD"}) if batch["batchType"] == "NEW" else (None, None)
    try:
        resume(w, a, pi)
        w.push()
    finally:
        MES.behavior.pop(a)
    assert sent(sql, a, "TRANSFER_IN") == [("SUCCESS", 4, 1)] and sent(sql, a) == [("FAILED", 3, 3)]
