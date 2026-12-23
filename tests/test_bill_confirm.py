"""按单据人工确认（5.2.5 第 7 条）：所选单据还没推送成功的号一次全部记为已推送，不再发给 MES，单据变为已分配；
不看推送到哪一步、为什么失败、推送过几次。"""

from __future__ import annotations

import gzip
import json

import pymysql
import pytest
from conftest import MES, emp, m, mark_bill_stat, ok, uid
from test_dual_sn import dual_pi
from test_sn_import import mk, rec, run, xlsx
from test_transfers import org_direct

from app.core.security import CurrentUser
from app.modules.sn.services import delivery
from app.modules.sn.services.delivery import bills
from app.platform import locks, mes_client


class Held:
    """MES 里早就有 sns 这些号：批里有一枚就整批退回「SN已存在」，其余批次正常处理。
    reply：在推送应答里直接退回；否则应答已收到，再用 ③ 回执退回。"""

    def __init__(self, org: str, reply: bool = True, message: str = "SN已存在") -> None:
        self.org, self.reply, self.message = org, reply, message
        self.sns: set[str] = set()
        #: 收到的每一批的号
        self.got: list[list[str]] = []
        MES.behavior[org] = self

    def hold(self, sql, bill_no: str) -> None:
        self.sns |= {r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE bill_no = %s", bill_no)}

    def __call__(self, batch, headers):
        sns = [x["sn"] for x in batch["items"]]
        self.got.append(sns)
        if not self.sns & set(sns):
            return None, None
        r = {"batchNo": batch["batchNo"], "code": "NG", "message": self.message}
        if self.reply:
            return 200, r
        MES.emit(self.org, r | {"processedAt": "2026-12-23 10:00:00.000"})
        return 200, {**r, "code": "OK", "message": "已收到", "receivedAt": "2026-12-23 10:00:00.000"}


def make(w, *qtys: int, batch_size: int = 5):
    """一张 PI、几张单据（各多少枚），已生成；返回 (org, pi, 单据编号按流水先后)。"""
    org = w.org(uid("O")[:10])
    w.enable_mes(org, batch_size=batch_size)
    pi, nos = uid("PI"), sorted(uid("MO") for _ in qtys)
    for no, qty in zip(nos, qtys, strict=True):
        w.order(no, org, "C1", pi, ("M1", qty, "0100"))
    ok(w.bind_pi(pi, w.rule("P" + uid("").replace("-", ""), seq_len=6)))
    w.generate(pi)
    return org, pi, nos


def stuck(w, sql, *qtys: int, held: int | None = None, **kw):
    """make 之后分配、推送，前 held 张单据（默认全部）的号 MES 里早就有：第一批即失败。返回 (org, pi, 单据, Held)。"""
    org, pi, nos = make(w, *qtys)
    mes = Held(org, **kw)
    for no in nos[:held]:
        mes.hold(sql, no)
    w.allocate(pi)
    w.push()
    return org, pi, nos, mes


def rows(w, **q) -> dict[str, dict]:
    qs = "&".join(f"{k}={v}" for k, v in q.items())
    return {r["bill_no"]: r for r in ok(w.api.get("/api/delivery/bills?" + qs, w.admin))["items"]}


def confirm(w, org, pi, picked: dict[str, int], token=None, reason="MES 早已有这些号", basis="已按单据核对"):
    items = [m(bill_no=k, qty=v) for k, v in picked.items()]
    body = m(factory_code=org, pi=pi, bills=items, reason=reason, basis=basis)
    return w.api.post("/api/delivery/bills/confirm", body, token or w.admin)


def batches(sql, pi) -> list[dict]:
    return sql.all(
        "SELECT b.*, (SELECT GROUP_CONCAT(DISTINCT d.bill_no ORDER BY d.bill_no) FROM sn_delivery_item d "
        "WHERE d.batch_id = b.id) bills FROM sn_delivery_batch b WHERE pi_no = %s ORDER BY id",
        pi,
    )


def pushed(sql, no: str) -> int:
    return sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND status = 'PUSHED'", no)


def states(w, pi) -> dict[str, str]:
    """分配页各单据的状态：PENDING 待分配 / PROCESSING 待处理 / ALLOCATED 已分配。"""
    items = ok(w.api.get(f"/api/allocation/bills?q={pi}", w.admin))["items"]
    return {r["bill_no"]: r["state"] for r in items}


@pytest.mark.parametrize("reply", [True, False])
def test_bills_confirmed_at_once_without_sending(w, sql, reply):
    """两张单据的号 MES 都有：一次确认完，不再发给 MES；批次、原因、依据、痕迹都留着，每日自检不报告警。"""
    org, pi, (a, b), mes = stuck(w, sql, 12, 11, reply=reply)
    first = batches(sql, pi)
    assert [(x["qty"], x["result"], x["push_count"], x["fail_reason"][-5:]) for x in first] == [
        (5, "FAILED", 1, "SN已存在")
    ]
    got = rows(w, pi=pi)
    assert [(got[x]["pushed"], got[x]["todo"], got[x]["expect"]) for x in (a, b)] == [(0, 12, 12), (0, 11, 11)]
    assert {k: got[b][k] for k in ("batch_no", "result", "push_state", "fail_reason")} == {
        k: first[0][k] for k in ("batch_no", "result", "push_state", "fail_reason")
    }, "附上挡着该 PI 的批次"
    assert rows(w, pi=pi, bill_no=a[3:]).keys() == {a}, "单据编号按部分字符查"
    assert set(states(w, pi).values()) == {"PROCESSING"}
    out = ok(confirm(w, org, pi, {a: 12, b: 11}))
    assert out["qty"] == 23 and out["bills"] == []
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"}
    w.push()
    assert len(mes.got) == 1, "除了开头那一批，没有再发给 MES"
    done = batches(sql, pi)
    assert [(x["bills"], x["qty"], x["push_count"]) for x in done] == [(a, 5, 1), (a, 7, 0), (b, 11, 0)]
    assert {(x["result"], x["confirm_method"], x["manual_reason"], x["manual_basis"]) for x in done} == {
        ("SUCCESS", "MANUAL", "MES 早已有这些号", "已按单据核对")
    }
    assert sql.all("SELECT status, mes_holder, COUNT(*) n FROM sn_item WHERE pi_no = %s GROUP BY 1, 2", pi) == [
        {"status": "PUSHED", "mes_holder": org, "n": 23}
    ]
    logs = sql.all(
        "SELECT bill_no, qty, reason, detail FROM sn_audit WHERE pi_no = %s AND action = 'SN_BATCH_MANUAL' ORDER BY id",
        pi,
    )
    assert [(x["bill_no"], x["qty"], x["detail"].split()[-1]) for x in logs] == [
        (a, 7, "was=NOT_SENT"),
        (b, 11, "was=NOT_SENT"),
        (a, 5, "was=FAILED"),
    ]
    assert delivery.task_state(org, pi)["state"] == "DONE" and rows(w, pi=pi) == {}
    n = sql.count("SELECT COUNT(*) FROM sn_delivery_alert")
    delivery.self_check()
    assert sql.count("SELECT COUNT(*) FROM sn_delivery_alert") == n


@pytest.mark.parametrize("reply", [True, False])
def test_batch_shared_with_unpicked_bill_is_split(w, sql, reply):
    """失败批次里还有没选的单据（MES 里没有）：拆开，选了的确认，没选的换新批次号自动推送。"""
    org, pi, (a, b), mes = stuck(w, sql, 3, 11, held=1, reply=reply)
    old = batches(sql, pi)[0]
    assert old["bills"] == f"{a},{b}" and rows(w, pi=pi)[a]["todo"] == 3
    assert ok(confirm(w, org, pi, {a: 3}))["qty"] == 3
    w.push()
    now = batches(sql, pi)
    assert [(x["bills"], x["qty"], x["result"], x["confirm_method"]) for x in now] == [
        (f"{a},{b}", 5, "VOIDED", None),
        (a, 3, "SUCCESS", "MANUAL"),
        (b, 5, "SUCCESS", "RECEIPT"),
        (b, 5, "SUCCESS", "RECEIPT"),
        (b, 1, "SUCCESS", "RECEIPT"),
    ]
    assert (now[0]["rebuilt_to"], now[1]["rebuilt_from"]) == (now[1]["batch_no"], old["batch_no"])
    assert pushed(sql, a) == 3 and pushed(sql, b) == 11
    assert not {sn for sns in mes.got[1:] for sn in sns} & mes.sns, "确认过的号没有再发给 MES"


def test_unpicked_bill_also_in_mes_can_be_confirmed_next(w, sql):
    """两张单据 MES 都有，先只确认一张：另一张换批次号再推又被退回，照样可以接着按单据确认。"""
    org, pi, (a, b), _mes = stuck(w, sql, 3, 11)
    ok(confirm(w, org, pi, {a: 3}))
    w.push()
    got = rows(w, pi=pi)
    assert got.keys() == {b} and (got[b]["todo"], got[b]["result"]) == (11, "FAILED")
    ok(confirm(w, org, pi, {b: 11}))
    w.push()
    assert pushed(sql, a) + pushed(sql, b) == 14


def test_long_work_continues_and_keeps_blocking_until_last(w, sql, monkeypatch):
    """一次做不完时返回剩余枚数，照它接着调；失败批次最后才处理，之前剩下的号不会发给 MES。"""
    org, pi, (a, b), mes = stuck(w, sql, 12, 11)
    monkeypatch.setattr(bills, "BUDGET_SECONDS", 0)
    monkeypatch.setattr(bills, "BATCH_SIZE", 4)
    picked, seen = {a: 12, b: 11}, []
    while picked:
        assert batches(sql, pi)[0]["result"] == "FAILED"
        w.api.post("/api/allocation/allocate", m(pi_no=pi), w.admin)
        w.push()
        assert len(mes.got) == 1
        out = ok(confirm(w, org, pi, picked))
        seen.append(out["qty"])
        picked = {x["bill_no"]: x["qty"] for x in out["bills"]}
    w.push()
    assert seen == [4, 3, 4, 4, 3, 5] and len(mes.got) == 1
    assert pushed(sql, a) == 12 and pushed(sql, b) == 11


def test_lock_conflict_returns_what_is_done(w, sql, monkeypatch):
    """中途碰上数据库锁冲突：已处理的不丢，返回剩余枚数接着调；一批都没处理就按稍后重试报错。"""
    org, pi, (a,), _mes = stuck(w, sql, 12)

    def busy(*_args):
        raise pymysql.err.OperationalError(1205, "Lock wait timeout exceeded")

    with monkeypatch.context() as mp:
        mp.setattr(bills, "_confirm_batch", busy)
        out = ok(confirm(w, org, pi, {a: 12}))
        assert out["qty"] == 7 and out["bills"] == [{"bill_no": a, "qty": 5}]
        assert confirm(w, org, pi, {a: 5}).code == "CONFLICT_RETRY"
    assert ok(confirm(w, org, pi, {a: 5}))["bills"] == []
    assert pushed(sql, a) == 12


#: 一张 PI 推送停在各种情形：准备好以后第一批（5 枚）所处的状态
def _mes(mode: str, **kw):
    """模拟 MES 按 mode 应答（见 mes_mock.FAULT_MODES），分配后推送。"""

    def go(w, org, pi):
        MES.set_fault(org, {"mode": mode, **kw})
        w.allocate(pi)
        delivery.run_pending()
        while mode == "reject" and (box := MES.take_outbox()):
            for o, r in box:
                w.mes_receipt(w.receipt_token(o), r)

    return go


def _waiting_retry(w, org, pi):
    """没送达，等自动重试（测试里重试间隔为 0，这里改成等着）。"""
    _mes("http", status=503, retryAfter=600)(w, org, pi)


def _idle(w, org, pi):
    """分配了，推送任务还没轮到。"""
    w.allocate(pi)


def _pulled(w, org, pi):
    """MES 取走了一批，还没回执。"""
    w.allocate(pi)
    ok(w.mes_next(w.mes_account(org)[0]))


def _resent(w, org, pi):
    """推送过不止一次：MES 退回后点「继续推送」，又退回。"""
    _mes("reject", message="SN已存在")(w, org, pi)
    ok(w.api.post("/api/delivery/resume", m(factory_code=org, key=pi), w.admin))
    w.push()


STUCK = {
    "未推送": (_idle, None),
    "等回执": (_mes("no_receipt"), ("UNCONFIRMED", "WAIT_RECEIPT")),
    "等重试": (_waiting_retry, ("UNCONFIRMED", "WAIT_RETRY")),
    "重试用尽": (_mes("drop"), ("UNCONFIRMED", "EXHAUSTED")),
    "MES取走": (_pulled, ("UNCONFIRMED", "IDLE")),
    "SN已存在": (_mes("reject", message="SN已存在"), ("FAILED", "IDLE")),
    "其他原因退回": (_mes("reject", message="物料编码不存在"), ("FAILED", "IDLE")),
    "认证失败": (_mes("http", status=401), ("FAILED", "IDLE")),
    "应答不符": (_mes("bad_response"), ("FAILED", "IDLE")),
    "退回两次": (_resent, ("FAILED", "IDLE")),
}
#: 第一批 MES 已收到或已取走、还没给结论
AT_MES = {"等回执", "MES取走"}


def sent_after(org, n: int) -> set[str]:
    """第 n 次以后发给 MES 的号。"""
    return {x["sn"] for r in MES.received[n:] if r["org"] == org for x in r["batch"]["items"]}


@pytest.mark.parametrize("how", STUCK)
def test_any_state_can_be_confirmed(w, sql, how):
    """推送到哪一步、为什么失败、推送过几次都能确认：两张单据一次变为已分配，确认后不再发给 MES。"""
    go, first = STUCK[how]
    org, pi, (a, b) = make(w, 3, 11)
    go(w, org, pi)
    assert [(x["qty"], x["result"], x["push_state"]) for x in batches(sql, pi)] == ([(5, *first)] if first else [])
    got = rows(w, pi=pi)
    assert [(got[x]["todo"], got[x]["result"], got[x]["push_state"]) for x in (a, b)] == [
        (3, *(first or (None, None))),
        (11, *(first or (None, None))),
    ]
    MES.clear_fault(org)
    n = len(MES.received)
    assert ok(confirm(w, org, pi, {a: 3, b: 11}))["bills"] == []
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"} and rows(w, pi=pi) == {}
    w.push()
    assert len(MES.received) == n and {x["result"] for x in batches(sql, pi)} == {"SUCCESS"}


@pytest.mark.parametrize("how", STUCK)
def test_any_state_can_be_confirmed_one_bill_at_a_time(w, sql, how):
    """只确认其中一张：这张变为已分配，它的号不再发给 MES；没选的不动，照常推送或接着确认。"""
    go, first = STUCK[how]
    org, pi, (a, b) = make(w, 3, 11)
    go(w, org, pi)
    MES.clear_fault(org)
    MES.take_outbox()
    n = len(MES.received)
    ok(confirm(w, org, pi, {a: 3}))
    assert states(w, pi) == {a: "ALLOCATED", b: "PROCESSING"}
    old = batches(sql, pi)[0]
    mine = {r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE bill_no = %s", a)}
    if how in AT_MES:
        # 原批次等 MES 的结论，其间后面的号照旧不发
        assert (old["result"], old["push_state"]) == first
        w.push()
        assert len(MES.received) == n or how == "MES取走"
        assert not sent_after(org, n) & mine
        ok(confirm(w, org, pi, {b: 11 - pushed(sql, b)}))
    else:
        assert first is None or old["result"] == "VOIDED"
        w.push()
        assert not sent_after(org, n) & mine and len(sent_after(org, n)) == 11
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"} and pushed(sql, a) + pushed(sql, b) == 14


@pytest.mark.parametrize("receipt", ["OK", "NG"])
def test_receipt_arrives_after_bill_split_from_waiting_batch(w, sql, receipt):
    """MES 已收到、等回执的批次只确认了其中一张单据，随后回执才到：没选的按回执走，确认过的不受影响；
    确认过的号在两个成功批次里，但只发过一次，每日自检不报告警。"""
    org, pi, (a, b) = make(w, 3, 2)
    _mes("no_receipt")(w, org, pi)
    no = batches(sql, pi)[0]["batch_no"]
    ok(confirm(w, org, pi, {a: 3}))
    r = {"batchNo": no, "code": receipt, "message": "处理完", "processedAt": "2026-12-23 10:00:00.000"}
    assert ok(w.mes_receipt(w.receipt_token(org), r))["batchResult"] == ("SUCCESS" if receipt == "OK" else "FAILED")
    MES.clear_fault(org)
    if receipt == "NG":
        assert states(w, pi) == {a: "ALLOCATED", b: "PROCESSING"}
        ok(confirm(w, org, pi, {b: 2}))
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"}
    delivery.self_check()
    assert sql.count("SELECT COUNT(*) FROM sn_delivery_alert WHERE alert_type = 'CHECK'") == 0


@pytest.mark.parametrize("both", [True, False])
def test_confirmed_while_batch_is_being_sent(w, sql, monkeypatch, both):
    """批次正在发送时确认：MES 随后的应答不把它改回去；没选的单据换新批次推送。"""
    org, pi, (a, b) = make(w, 3, 11)
    real = mes_client.send
    seen: list[str] = []

    def send(t, batch_no, body_gz, attempt, ping=False):
        seen.append(batch_no)
        if len(seen) == 1:
            ok(confirm(w, org, pi, {a: 3, b: 11} if both else {a: 3}))
        return real(t, batch_no, body_gz, attempt, ping)

    monkeypatch.setattr(mes_client, "send", send)
    w.allocate(pi)
    w.push()
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"}
    assert len(seen) == (1 if both else 4)
    assert [x["result"] for x in batches(sql, pi)][0] == ("SUCCESS" if both else "VOIDED")


def test_sns_taken_by_push_meanwhile_are_continued(w, sql, monkeypatch):
    """处理期间推送把没入批的号取走建批：返回剩余枚数，照它接着调就能处理完；一枚都没处理成时按稍后重试报错。"""
    org, pi, (a,) = make(w, 7)
    w.allocate(pi)
    real = bills._confirm_pool

    def taken(*args):
        delivery.batches.build_delivery(CurrentUser.system(), org, pi, "PUSH")
        return real(*args)

    with monkeypatch.context() as mp:
        mp.setattr(bills, "_confirm_pool", taken)
        out = ok(confirm(w, org, pi, {a: 7}))
        assert (out["qty"], out["bills"]) == (2, [{"bill_no": a, "qty": 5}])
        assert ok(confirm(w, org, pi, {a: 5}))["bills"] == []
    assert states(w, pi) == {a: "ALLOCATED"}
    org, pi, (a,) = make(w, 5)
    w.allocate(pi)
    monkeypatch.setattr(bills, "_confirm_pool", taken)
    assert confirm(w, org, pi, {a: 5}).code == "CONFLICT_RETRY"


def test_suspended_and_pending_sns(w, sql):
    """暂停交付的号照样记为已推送并解除暂停；待分配的号还没有生产组织，不处理，单据仍是待分配。"""
    org, pi, (a, b), mes = stuck(w, sql, 7, 6)
    ids = [r["id"] for r in sql.all("SELECT id FROM sn_item WHERE bill_no = %s ORDER BY id", b)]
    sql.exec("UPDATE sn_item SET suspend = 'CHANGE' WHERE id = %s", ids[0])
    sql.exec("UPDATE sn_item SET status = 'PENDING_ALLOC', factory_code = NULL WHERE id IN (%s, %s)", *ids[1:3])
    mark_bill_stat(sql)
    r = rows(w, pi=pi)[b]
    assert (r["todo"], r["expect"], r["suspended"], r["pending"]) == (4, 4, 1, 2)
    assert ok(confirm(w, org, pi, {a: 7, b: 4}))["qty"] == 11
    w.push()
    assert len(mes.got) == 1 and pushed(sql, a) == 7 and pushed(sql, b) == 4
    assert states(w, pi) == {a: "ALLOCATED", b: "PENDING"}
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE pi_no = %s AND suspend IS NOT NULL", pi) == 0
    was = "SELECT qty FROM sn_audit WHERE pi_no = %s AND action = 'SN_BATCH_MANUAL' AND detail LIKE '%%was=SUSPENDED'"
    assert sql.scalar(was, pi) == 1


def test_whole_bill_suspended_stays_allocated(w, sql):
    """反审核、一枚都没推送过的单据：确认后变为已分配；再同步订单也不会又暂停。"""
    org, pi, (a,) = make(w, 6)
    w.allocate(pi)
    w.touch(a, status="D")
    w.compare()
    assert rows(w, pi=pi)[a]["suspended"] == 6 and rows(w, pi=pi)[a]["batch_no"] is None
    ok(confirm(w, org, pi, {a: 6}))
    w.compare()
    assert states(w, pi) == {a: "ALLOCATED"}
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND suspend IS NOT NULL", a) == 0


def test_todo_grown_meanwhile_is_refused(w, sql):
    """待确认的号比页面上看到的多了：拒绝，什么都不改；少了照常处理；都处理完了、没有的单据不报错。"""
    org, pi, (a, b), _mes = stuck(w, sql, 7, 6)
    before = sql.all("SELECT sn, status, delivery_batch_no FROM sn_item WHERE pi_no = %s ORDER BY id", pi)
    r = confirm(w, org, pi, {a: 7, b: 5})
    assert r.code == "BILL_CONFIRM_CHANGED" and b in r["message"] and "6 枚" in r["message"]
    assert sql.all("SELECT sn, status, delivery_batch_no FROM sn_item WHERE pi_no = %s ORDER BY id", pi) == before
    log = sql.one("SELECT * FROM sn_audit WHERE pi_no = %s AND action = 'SN_BATCH_MANUAL' ORDER BY id DESC LIMIT 1", pi)
    assert (log["result"], log["factory_code"], log["reason"]) == ("FAIL", org, "MES 早已有这些号")
    assert ok(confirm(w, org, pi, {a: 9, b: 6}))["qty"] == 13
    out = ok(confirm(w, org, pi, {a: 7, uid("NO"): 1}))
    assert (out["qty"], out["bills"]) == (0, [])


def test_transferred_and_remapped_sns(w, sql):
    """转移、改挂待重推的号同样处理：批次类型、转移单号照旧，MES 持有组织记为现在的生产组织。"""
    org, pi, (a, b) = make(w, 3, 4)
    w.allocate(pi)
    w.push()
    to = w.org(uid("O")[:10])
    w.enable_mes(to, batch_size=50)
    MES.set_fault(to, {"mode": "reject", "message": "SN已存在"})
    doc = ok(org_direct(w, org, pi, a, to))["transfer_no"]
    # b 的号改挂待重推：两枚暂停交付
    sql.exec(
        "UPDATE sn_item SET status = 'TO_PUSH', push_type = 'REASSIGN', delivery_batch_no = NULL, rev = rev + 1 "
        "WHERE bill_no = %s",
        b,
    )
    sql.exec("UPDATE sn_item SET suspend = 'CHANGE' WHERE bill_no = %s ORDER BY id LIMIT 2", b)
    mark_bill_stat(sql)
    w.push()
    got = rows(w, pi=pi)
    assert [(got[x]["factory_code"], got[x]["todo"], got[x]["result"]) for x in (a, b)] == [
        (to, 3, "FAILED"),
        (org, 4, None),
    ]
    ok(confirm(w, to, pi, {a: 3}))
    ok(confirm(w, org, pi, {b: 4}))
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"}
    kinds = {
        (x["batch_type"], x["qty"], x["transfer_doc_no"]) for x in batches(sql, pi) if x["confirm_method"] == "MANUAL"
    }
    assert kinds == {("TRANSFER_IN", 3, doc), ("REMAP", 2, None)}
    assert sql.all(
        "SELECT bill_no, mes_holder, COUNT(*) n FROM sn_item WHERE pi_no = %s GROUP BY 1, 2 ORDER BY 1", pi
    ) == [
        {"bill_no": a, "mes_holder": to, "n": 3},
        {"bill_no": b, "mes_holder": org, "n": 4},
    ]


def test_transfer_batch_split_keeps_transfer_no(w, sql):
    """转移的批次拆开：两边都带转移单号，没选的单据照原类型重建推送。"""
    org, pi, (a, b) = make(w, 3, 2)
    _mes("reject", message="SN已存在")(w, org, pi)
    sql.exec(
        "UPDATE sn_delivery_batch SET batch_type = 'TRANSFER_IN', transfer_kind = 'ORG_TRANSFER', "
        "transfer_doc_no = 'ZZ-1' WHERE pi_no = %s",
        pi,
    )
    sql.exec("UPDATE sn_item SET push_type = 'REASSIGN', transfer_from_org = 'X' WHERE pi_no = %s", pi)
    MES.clear_fault(org)
    ok(confirm(w, org, pi, {a: 3}))
    w.push()
    assert [(x["bills"], x["batch_type"], x["result"], x["transfer_doc_no"]) for x in batches(sql, pi)] == [
        (f"{a},{b}", "TRANSFER_IN", "VOIDED", "ZZ-1"),
        (a, "TRANSFER_IN", "SUCCESS", "ZZ-1"),
        (b, "TRANSFER_IN", "SUCCESS", "ZZ-1"),
    ]
    assert states(w, pi) == {a: "ALLOCATED", b: "ALLOCATED"}


def test_org_just_connected_to_mes(w, sql):
    """组织刚开启对接 MES，早先分配的号都变成待推送：确认一张，别的单据不会跟着推送。"""
    org, pi, (a, b) = make(w, 3, 4)
    ok(w.api.post(f"/api/factories/{org}/mes-toggle", m(enabled=False), w.admin))
    w.allocate(pi)
    ok(w.api.post(f"/api/factories/{org}/mes-toggle", m(enabled=True), w.admin))
    n = len(MES.received)
    assert states(w, pi) == {a: "PROCESSING", b: "PROCESSING"}
    ok(confirm(w, org, pi, {a: 3}))
    w.push()
    assert states(w, pi) == {a: "ALLOCATED", b: "PROCESSING"} and len(MES.received) == n


def test_batch_missing_from_database(w, sql):
    """号上记着批次号、批次却不在库里（号从别的库带来）：推不出去，也没有批次可以人工确认，按单据照样能处理。"""
    org, pi, (a, b) = make(w, 3, 4)
    w.allocate(pi)
    sql.exec(
        "UPDATE sn_item SET delivery_batch_no = IF(bill_no = %s, 'PS-X-20260101-000001', NULL) WHERE pi_no = %s", a, pi
    )
    ok(confirm(w, org, pi, {a: 3}))
    assert states(w, pi) == {a: "ALLOCATED", b: "PROCESSING"}
    assert [(x["bills"], x["qty"], x["confirm_method"]) for x in batches(sql, pi)] == [(a, 3, "MANUAL")]


@pytest.mark.parametrize("how", [k for k, v in STUCK.items() if v[1]])
def test_single_batch_confirm_in_any_state(w, sql, how):
    """单批人工确认同样不看推送到哪一步、为什么失败：这一批记为已推送，单据没有别的号要推时变为已分配。"""
    go, first = STUCK[how]
    org, pi, (a,) = make(w, 5)
    go(w, org, pi)
    no = batches(sql, pi)[0]["batch_no"]
    assert states(w, pi) == {a: "PROCESSING"}
    r = ok(w.api.post(f"/api/delivery/batches/{no}/confirm", m(reason="r", basis="b"), w.admin))
    assert (r["result"], r["confirm_method"]) == ("SUCCESS", "MANUAL")
    assert states(w, pi) == {a: "ALLOCATED"}
    r = w.api.post(f"/api/delivery/batches/{no}/confirm", m(reason="r", basis="b"), w.admin)
    assert r.code == "BATCH_NOT_PENDING", "已有结论的批次不用再确认"


def test_list_marks_bills_with_replaced_sns(w, sql):
    """分配以后删号重新生成的单据：MES 里还是旧号，枚数一样、号不一样，列表标出删过的枚数。
    待分配时删的（没有发过）、又生成出同样号的不算。"""
    org, pi, (a, b, c) = make(w, 6, 7, 8)
    mes = Held(org)
    for no in (a, b, c):
        mes.hold(sql, no)

    def regen(no: str) -> list[str]:
        ok(w.delete(pi, lines=[(no, 1)]))
        w.generate(pi)
        return [r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE bill_no = %s", no)]

    def deleted() -> dict[str, int]:
        return {k: r["deleted"] for k, r in rows(w, pi=pi).items()}

    first = regen(b)
    w.allocate(pi)
    w.push()
    assert deleted() == {a: 0, b: 0, c: 0}, "待分配时删的不算"
    assert sorted(regen(b)) == sorted(first), "删的是前缀最后一段：重新生成的还是同样的号"
    new = regen(c)
    w.allocate(pi)
    assert deleted() == {a: 0, b: 0, c: 8} and not mes.sns & set(new)
    row = rows(w, pi=pi)[c]
    assert (row["todo"], row["expect"]) == (8, 8), "只看枚数看不出来"


def test_suspended_bills_in_shared_batch(w, sql):
    """拆批时：选了的单据正暂停交付，已入批的号照样确认；没选的单据正暂停交付，号回号池后保持暂停、不推送。"""
    org, pi, (a, b), mes = stuck(w, sql, 3, 11)
    for no in (a, b):
        w.touch(no, status="D")
    w.compare()
    got = rows(w, pi=pi)
    assert (got[a]["todo"], got[b]["todo"], got[b]["suspended"]) == (3, 11, 9)
    ok(confirm(w, org, pi, {a: 3}))
    w.push()
    assert len(mes.got) == 1 and pushed(sql, a) == 3
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND suspend IS NOT NULL", a) == 0
    assert sql.count("SELECT COUNT(*) FROM sn_item WHERE bill_no = %s AND suspend = 'REVERSAL'", b) == 11


def test_imported_sns(w, api, sql):
    """SN 导入的号同样处理。"""
    org, pi, bill = mk(w, ("M1", 6))
    w.enable_mes(org, batch_size=4)
    sns = [f"IMP{uid('')[-6:]}{i}" for i in range(6)]
    ok(run(api, xlsx(*[rec(pi, bill, s, org, serial=f"{i + 1:06d}") for i, s in enumerate(sns)]), w.admin))
    mes = Held(org)
    mes.hold(sql, bill)
    w.allocate(pi)
    w.push()
    assert ok(confirm(w, org, pi, {bill: 6}))["qty"] == 6
    w.push()
    assert len(mes.got) == 1 and pushed(sql, bill) == 6


def test_dual_sn(w, sql):
    """双 SN 的 PI 按件确认，批次内容照样带第二 SN。"""
    org, pi, bill, a, b = dual_pi(w, ("M1", 6, "100", "1"))
    w.enable_mes(org, batch_size=4)
    w.generate(pi)
    mes = Held(org)
    mes.hold(sql, bill)
    w.allocate(pi)
    w.push()
    assert ok(confirm(w, org, pi, {bill: 6}))["qty"] == 6
    w.push()
    assert len(mes.got) == 1 and pushed(sql, bill) == 6
    body = json.loads(gzip.decompress(batches(sql, pi)[-1]["body_gz"]))
    assert [(x["sn"], x["sn2"]) for x in body["items"]] == [(f"{a}{i:04d}", f"{b}{i:04d}") for i in (5, 6)]


def test_scope_roles_and_input(w, sql):
    org, pi, (a,), _mes = stuck(w, sql, 7)
    other = w.org(uid("O")[:10])
    mine, far = w.user(emp("Q"), "operator", org), w.user(emp("Q"), "operator", other)
    assert ok(w.api.get(f"/api/delivery/bills?pi={pi}", mine))["total"] == 1
    assert ok(w.api.get(f"/api/delivery/bills?pi={pi}", far))["total"] == 0
    assert w.api.get(f"/api/delivery/bills?factory_code={org}", far).code == "FACTORY_FORBIDDEN"
    assert confirm(w, org, pi, {a: 7}, far).code == "FACTORY_FORBIDDEN"
    auditor = w.user(emp("Q"), "auditor", org)
    assert w.api.get("/api/delivery/bills", auditor).code == "FORBIDDEN"
    assert confirm(w, org, pi, {a: 7}, auditor).code == "FORBIDDEN"
    assert confirm(w, org, pi, {a: 7}, reason=" ").code == "REASON_REQUIRED"
    assert confirm(w, org, pi, {a: 7}, basis="").code == "BATCH_BASIS_REQUIRED"
    assert confirm(w, org, "", {a: 7}).code == "PI_REQUIRED"
    assert confirm(w, org, pi, {}).code == "VALIDATION" and confirm(w, org, pi, {a: 0}).code == "VALIDATION"
    with locks.with_pi_lock(pi):
        assert confirm(w, org, pi, {a: 7}).code == "PI_BUSY"
    assert pushed(sql, a) == 0
    ok(confirm(w, org, pi, {a: 7}, mine))
    assert pushed(sql, a) == 7


def test_list_puts_stopped_pis_first_and_pages(w, sql):
    """推送已停下的 PI 在前，再按 PI、单据编号；翻页衔接。推送中的也列出。"""
    org0, p0, (z,) = make(w, 7)
    _mes("no_receipt")(w, org0, p0)
    org, p1, (a,), _ = stuck(w, sql, 7, message="物料编码不存在")
    _, p2, (b, c), _ = stuck(w, sql, 7, 3)
    stopped = [x for _p, nos in sorted([(p1, [a]), (p2, [b, c])]) for x in nos]
    got = ok(w.api.get("/api/delivery/bills?page_size=3", w.admin))
    assert got["total"] == 4 and [x["bill_no"] for x in got["items"]] == stopped
    assert [x["bill_no"] for x in ok(w.api.get("/api/delivery/bills?page_size=3&page=2", w.admin))["items"]] == [z]
    assert rows(w, pi=p0)[z]["push_state"] == "WAIT_RECEIPT"
    assert rows(w, factory_code=org).keys() == {a} and rows(w, pi=p2[3:]).keys() == {b, c}
    assert rows(w, pi=p1, bill_no=b) == {} == rows(w, pi=p2, page=9)
