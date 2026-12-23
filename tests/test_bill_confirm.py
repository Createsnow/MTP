"""按单据人工确认（5.2.5 第 7 条）：MES 里早就有整张单据的号、每批都报「SN已存在」时，按单据一次处理。"""

from __future__ import annotations

import gzip
import json

import pymysql
import pytest
from conftest import MES, emp, m, mark_bill_stat, ok, uid
from test_delivery import _expire_wait
from test_dual_sn import dual_pi
from test_sn_import import mk, rec, run, xlsx

from app.modules.sn.services import delivery
from app.modules.sn.services.delivery import bills
from app.platform import locks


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


@pytest.mark.parametrize("reply", [True, False])
def test_bills_confirmed_at_once_without_sending(w, sql, reply):
    """两张单据的号 MES 都有：一次确认完，不再发给 MES；批次、原因、依据、痕迹都留着，每日自检不报告警。"""
    org, pi, (a, b), mes = stuck(w, sql, 12, 11, reply=reply)
    first = batches(sql, pi)
    assert [(x["qty"], x["result"], x["push_count"], x["fail_reason"][-5:]) for x in first] == [
        (5, "FAILED", 1, "SN已存在")
    ]
    got = rows(w, pi=pi)
    assert [(got[x]["pushed"], got[x]["todo"], got[x]["expect"], got[x]["block"]) for x in (a, b)] == [
        (0, 12, 12, None),
        (0, 11, 11, None),
    ]
    assert got[b]["batch_no"] == first[0]["batch_no"] and got[b]["push_count"] == 1
    assert rows(w, pi=pi, bill_no=a[3:]).keys() == {a}, "单据编号按部分字符查"
    out = ok(confirm(w, org, pi, {a: 12, b: 11}))
    assert out["qty"] == 23 and out["bills"] == []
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
    assert got.keys() == {b} and (got[b]["todo"], got[b]["block"]) == (11, None)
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
        mp.setattr(bills, "_confirm_failed", busy)
        out = ok(confirm(w, org, pi, {a: 12}))
        assert out["qty"] == 7 and out["bills"] == [{"bill_no": a, "qty": 5}]
        assert confirm(w, org, pi, {a: 5}).code == "CONFLICT_RETRY"
    assert ok(confirm(w, org, pi, {a: 5}))["bills"] == []
    assert pushed(sql, a) == 12


def test_batch_being_resent_meanwhile_is_left_alone(w, sql, monkeypatch):
    """处理期间有人点了「继续推送」、MES 已收到失败的那一批：不动它，等它的回执。"""
    org, pi, (a,), _mes = stuck(w, sql, 12)
    real = bills._confirm_pool

    def resent(*args):
        sql.exec("UPDATE sn_delivery_batch SET result = 'UNCONFIRMED' WHERE pi_no = %s", pi)
        return real(*args)

    monkeypatch.setattr(bills, "_confirm_pool", resent)
    out = ok(confirm(w, org, pi, {a: 12}))
    assert out["qty"] == 7 and out["bills"] == []
    assert [x["result"] for x in batches(sql, pi)] == ["UNCONFIRMED", "SUCCESS"]


def refused(w, sql, org, pi, picked, code) -> None:
    """拒绝，号和批次都没有变。"""
    before = sql.all("SELECT sn, status, delivery_batch_no FROM sn_item WHERE pi_no = %s ORDER BY id", pi)
    n = len(batches(sql, pi))
    assert confirm(w, org, pi, picked).code == code
    assert sql.all("SELECT sn, status, delivery_batch_no FROM sn_item WHERE pi_no = %s ORDER BY id", pi) == before
    assert len(batches(sql, pi)) == n


def test_refused_when_earlier_push_may_have_been_stored(w, sql):
    """MES 第一次已收下、回执没回来，自动重推才报「SN已存在」：后面的号 MES 没有，不能按单据确认；
    作废后换批次号再推报的也一样。"""
    org, pi, (a,) = make(w, 12)
    MES.set_fault(org, {"mode": "no_receipt"})
    w.allocate(pi)
    w.push()
    no = batches(sql, pi)[0]["batch_no"]
    MES.clear_fault(org)
    mes = Held(org)
    mes.sns = {r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE delivery_batch_no = %s", no)}
    _expire_wait(sql, no)
    w.push()
    b = batches(sql, pi)[0]
    assert (b["result"], b["push_count"]) == ("FAILED", 2)
    assert rows(w, pi=pi)[a]["block"] == "RESENT"
    refused(w, sql, org, pi, {a: 12}, "BILL_CONFIRM_RESENT")
    log = sql.one("SELECT * FROM sn_audit WHERE pi_no = %s AND action = 'SN_BATCH_MANUAL' ORDER BY id DESC LIMIT 1", pi)
    assert (log["result"], log["factory_code"], log["reason"]) == ("FAIL", org, "MES 早已有这些号")
    # 逐批人工确认这一批后，后面的号 MES 照常收下
    ok(w.api.post(f"/api/delivery/batches/{no}/confirm", m(reason="r", basis="b"), w.admin))
    w.push()
    assert pushed(sql, a) == 12 and {sn for sns in mes.got[1:] for sn in sns}.isdisjoint(mes.sns)


def test_refused_when_voided_after_mes_received(w, sql):
    """等回执时作废、重新组批再推才报「SN已存在」：发送次数虽是 1，号其实是第二次发给 MES。"""
    org, pi, (a,) = make(w, 12)
    MES.set_fault(org, {"mode": "no_receipt"})
    w.allocate(pi)
    w.push()
    MES.clear_fault(org)
    mes, no = Held(org), batches(sql, pi)[0]["batch_no"]
    mes.sns = {r["sn"] for r in sql.all("SELECT sn FROM sn_item WHERE delivery_batch_no = %s", no)}
    ok(w.api.post(f"/api/delivery/batches/{no}/void", m(reason="r", basis="b"), w.admin))
    w.push()
    assert [(x["result"], x["push_count"]) for x in batches(sql, pi)] == [("VOIDED", 1), ("FAILED", 1)]
    assert rows(w, pi=pi)[a]["block"] == "RESENT"
    refused(w, sql, org, pi, {a: 12}, "BILL_CONFIRM_RESENT")


def test_batch_built_by_mes_pull(w, sql):
    """MES 拉取的批次被 ③ 回执退回「SN已存在」同样可以；再推一次又被退回就是第二次发给 MES，不行。"""
    org, pi, (a,) = make(w, 7)
    mes = Held(org)
    mes.hold(sql, a)
    w.allocate(pi)
    token, _ = w.mes_account(org)
    no = ok(w.mes_next(token))["batch"]["batchNo"]
    ng = {"batchNo": no, "code": "NG", "message": "SN已存在", "processedAt": "2026-12-23 10:00:00.000"}
    w.mes_receipt(token, ng)
    b = batches(sql, pi)[0]
    assert (b["source"], b["result"], b["push_count"]) == ("PULL", "FAILED", 0)
    got = rows(w, pi=pi)[a]
    assert (got["todo"], got["block"]) == (7, None)
    ok(w.api.post("/api/delivery/resume", m(factory_code=org, key=pi), w.admin))
    w.push()
    assert batches(sql, pi)[0]["push_count"] == 1 and rows(w, pi=pi)[a]["block"] == "RESENT"
    ok(w.api.post(f"/api/delivery/batches/{no}/confirm", m(reason="r", basis="b"), w.admin))
    w.push()
    assert rows(w, pi=pi)[a]["block"] is None, "人工确认这一批后，下一批第一次就被退回"
    ok(confirm(w, org, pi, {a: 2}))
    assert pushed(sql, a) == 7


def test_refused_for_other_reasons_or_nothing_stuck(w, sql):
    org, pi, (a,), _mes = stuck(w, sql, 7, message="物料编码不存在")
    assert rows(w, pi=pi)[a]["block"] == "OTHER"
    refused(w, sql, org, pi, {a: 7}, "BILL_CONFIRM_BLOCKED")
    org, pi, (a,) = make(w, 7)
    w.allocate(pi)
    assert rows(w, pi=pi) == {}, "PI 没有失败批次：照常推送，不列出"
    refused(w, sql, org, pi, {a: 7}, "BILL_CONFIRM_BLOCKED")


@pytest.mark.parametrize(
    ("text", "code", "hit"),
    [
        ("SN已存在", "REJECTED", True),
        ("HTTP 200 但应答 code 不是 OK（收到 NG）：SN 已存在，请勿重复提交", "RESPONSE_INVALID", True),
        ("序列号重复：P000001", "BAD_REQUEST", True),
        ("SN P000001 already exists", "HTTP_409", True),
        ("Duplicate entry", "REJECTED", True),
        ("PI 不存在，SN已存在", "REJECTED", True),
        ("物料不存在", "REJECTED", False),
        ("PI does not exist", "REJECTED", False),
        ("MES 整批退回", "REJECTED", False),
        (None, "REJECTED", False),
        ("账户已存在异常", "AUTH", False),
        ("批次已存在，内容不同", "CONTENT_MISMATCH", False),
    ],
)
def test_reason_says_sn_exists(text, code, hit):
    assert bills._exists({"fail_reason": text, "fail_code": code}) is hit


def test_only_counted_sns_are_confirmed(w, sql):
    """待分配、暂停交付的号不处理；页面上看到的枚数变了就拒绝，不把没核对过的号一起确认。"""
    org, pi, (a, b), mes = stuck(w, sql, 7, 6)
    # b 的一枚暂停、两枚待分配
    ids = [r["id"] for r in sql.all("SELECT id FROM sn_item WHERE bill_no = %s ORDER BY id", b)]
    sql.exec("UPDATE sn_item SET suspend = 'CHANGE' WHERE id = %s", ids[0])
    sql.exec("UPDATE sn_item SET status = 'PENDING_ALLOC', factory_code = NULL WHERE id IN (%s, %s)", *ids[1:3])
    mark_bill_stat(sql)
    r = rows(w, pi=pi)[b]
    assert (r["todo"], r["expect"], r["suspended"], r["pending"], r["other"], r["block"]) == (3, 3, 1, 2, 0, None)
    refused(w, sql, org, pi, {a: 7, b: 4}, "BILL_CONFIRM_CHANGED")
    assert confirm(w, org, pi, {uid("NO"): 1}).code == "BILL_CONFIRM_CHANGED"
    assert ok(confirm(w, org, pi, {a: 7, b: 3}))["qty"] == 10
    w.push()
    assert len(mes.got) == 1 and pushed(sql, a) == 7 and pushed(sql, b) == 3
    assert {
        (x["status"], x["suspend"])
        for x in sql.all("SELECT status, suspend FROM sn_item WHERE id IN (%s, %s, %s)", *ids[:3])
    } == {("TO_PUSH", "CHANGE"), ("PENDING_ALLOC", None)}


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
    assert (row["todo"], row["expect"], row["block"]) == (8, 8, None), "只看枚数看不出来"


def test_suspended_bills_in_shared_batch(w, sql):
    """拆批时：选了的单据正暂停交付，已入批的号照样确认；没选的单据正暂停交付，号回号池后保持暂停、不推送。"""
    org, pi, (a, b), mes = stuck(w, sql, 3, 11)
    for no in (a, b):
        w.touch(no, status="D")
    w.compare()
    got = rows(w, pi=pi)
    assert (got[a]["todo"], got[b]["todo"], got[b]["suspended"]) == (3, 2, 9)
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


def test_list_puts_ready_bills_first_and_pages(w, sql):
    """能按单据确认的在前，再按 PI、单据编号；翻页衔接。"""
    org, p1, (a,), _ = stuck(w, sql, 7, message="物料编码不存在")
    _, p2, (b, c), _ = stuck(w, sql, 7, 3)
    got = ok(w.api.get("/api/delivery/bills?page_size=2", w.admin))
    assert got["total"] == 3 and [x["bill_no"] for x in got["items"]] == [b, c]
    assert [x["bill_no"] for x in ok(w.api.get("/api/delivery/bills?page_size=2&page=2", w.admin))["items"]] == [a]
    assert rows(w, factory_code=org).keys() == {a} and rows(w, pi=p2[3:]).keys() == {b, c}
    assert rows(w, pi=p1, bill_no=b) == {} == rows(w, pi=p2, page=9)
