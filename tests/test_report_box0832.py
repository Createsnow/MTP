"""登记管理 · 0832箱号登记（模块 report，2026-12-15）：客户 0832 的多订单 PI 箱号台账。

- 每张 PI 的箱号各自从 1 起、只在本 PI 内连续：新批次起始 = 本 PI 当前最大箱号 + 1；
- 箱数 1～9999 的整数；厂区从下拉选；操作人取登录账户（不收页面传的）；填写时间早于上一批时提示但允许（补录）；
- 幂等键：重复提交返回原批次；只能作废最新一批（号段回收）；已结单的 PI 只读；有有效批次的 PI 不能删；
- 所有页面账户都可用（不按授权组织过滤），每步留操作痕迹；同一 PI 并发生成不撞号、不跳号。
"""

from __future__ import annotations

import threading

import pytest
from conftest import m, ok, q, raw_conn, uid, xlsx_rows

from app.core.security import CurrentUser

BASE = "/api/report/box0832"


@pytest.fixture(autouse=True)
def _clean_box(app_client):
    """0832箱号登记的表不在每个用例前清空的 SN 表里：PI 编号只有 4 位，本文件的用例各自从空表开始。"""
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_box_batch")
        cur.execute("DELETE FROM rpt_box_pi")
    yield


def _emp() -> str:
    return "B" + uid("").replace("-", "")[:10]


def _gen(api, tok, pi, qty, site="X2-VN", fill="2026-12-02", key=None):
    body = m(site_code=site, fill_date=fill, qty=qty, idem_key=uid("k") if key is None else key)
    return api.post(f"{BASE}/{pi}/batches", body, tok)


def test_box_numbers_per_pi_any_account_with_trace(w, api, sql):
    a, b = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    emp_a, emp_b = _emp(), _emp()
    op_a = w.user(emp_a, "operator", a)
    aud_b = w.user(emp_b, "auditor", b)

    # 空：建议从 0832-2534 起
    ov = ok(api.get(BASE, op_a))
    assert ov["customer_code"] == "0832" and ov["items"] == [] and ov["next_pi"] == "0832-2534"
    assert [s["code"] for s in ov["sites"]] == ["SZ-A5", "SZ-B5", "SS", "X2-VN", "X3-VN"]

    # 新建 PI：格式、重复（小写、前后空白可以）
    assert api.post(BASE, m(pi_no="2534"), op_a).code == "REPORT_BOX_PI_FORMAT"
    assert api.post(BASE, m(pi_no="0832-25345"), op_a).code == "REPORT_BOX_PI_FORMAT"
    assert api.post(BASE, m(pi_no="0833-2534"), op_a).code == "REPORT_BOX_PI_FORMAT"
    p1 = ok(api.post(BASE, m(pi_no=" 0832-2534 "), op_a))
    assert p1["pi_no"] == "0832-2534" and p1["status"] == "open" and p1["next_box_no"] == 1
    assert api.post(BASE, m(pi_no="0832-2534"), aud_b).code == "REPORT_BOX_PI_EXISTS"
    ok(api.post(BASE, m(pi_no="0832-2535"), aud_b))
    assert ok(api.get(BASE, op_a))["next_pi"] == "0832-2536"

    # 2534：30 → 31-95 → 96-130（别的组织的审计员也能登记）
    r1 = ok(_gen(api, op_a, "0832-2534", 30))
    assert (r1["batch"]["batch_no"], r1["batch"]["start_no"], r1["batch"]["end_no"]) == (1, 1, 30)
    assert r1["duplicate"] is False and r1["earlier_than"] is None and r1["pi"]["max_box_no"] == 30
    r2 = ok(_gen(api, aud_b, "0832-2534", "65", site="X3-VN", fill="2026-12-04"))
    assert (r2["batch"]["start_no"], r2["batch"]["end_no"], r2["batch"]["site_name"]) == (31, 95, "三厂-越南")
    # 填写时间早于上一批：按补录处理，提示上一批的日期
    r3 = ok(_gen(api, op_a, "0832-2534", 35, fill="2026-12-03"))
    assert (r3["batch"]["start_no"], r3["batch"]["end_no"]) == (96, 130) and r3["earlier_than"] == "2026-12-04"
    # 2535 重新从 1 开始，互不占号
    r4 = ok(_gen(api, op_a, "0832-2535", 40))
    assert (r4["batch"]["batch_no"], r4["batch"]["start_no"], r4["batch"]["end_no"]) == (1, 1, 40)

    d = ok(api.get(f"{BASE}/0832-2534", aud_b))
    assert [(x["batch_no"], x["start_no"], x["end_no"], x["qty"]) for x in d["items"]] == [
        (1, 1, 30, 30),
        (2, 31, 95, 65),
        (3, 96, 130, 35),
    ]
    assert d["pi"]["total"] == 130 and d["pi"]["batch_count"] == 3 and d["pi"]["last_fill_date"] == "2026-12-04"
    assert {x["site_code"]: (x["qty"], x["batches"]) for x in d["by_site"]} == {"X2-VN": (65, 2), "X3-VN": (65, 1)}
    # 操作人就是登记的账户（工号、姓名取登录态），不是页面填的
    assert [x["created_by"] for x in d["items"]] == [emp_a, emp_b, emp_a] and d["voided"] == []
    assert d["items"][0]["created_name"] == emp_a and "op_name" not in d["items"][0]
    ov = ok(api.get(BASE, aud_b))
    assert ov["stats"] == {"orders": 2, "open": 2, "batches": 4, "boxes": 170}

    # 痕迹：新建、生成都记，起止箱号、箱数、PI
    acts = sql.all(
        "SELECT action, pi_no, start_sn, end_sn, qty FROM sn_audit WHERE pi_no = '0832-2534' AND result = 'OK' "
        "ORDER BY id"
    )
    assert [(x["action"], x["start_sn"], x["end_sn"], x["qty"]) for x in acts] == [
        ("REPORT_BOX_PI_CREATE", None, None, None),
        ("REPORT_BOX_GENERATE", "1", "30", 30),
        ("REPORT_BOX_GENERATE", "31", "95", 65),
        ("REPORT_BOX_GENERATE", "96", "130", 35),
    ]


def test_box_input_checks(w, api, sql):
    emp_no = _emp()
    op = w.user(emp_no, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2536"), op))
    for qty in (0, -1, "1.5", "", None, "abc", 10000):
        assert _gen(api, op, "0832-2536", qty).code == "REPORT_BOX_QTY", qty
    # 页面传来的操作人不收：批次的操作人只认登录账户
    body = m(site_code="SS", fill_date="2026-12-02", qty=9999, op_name="冒名", idem_key=uid("k"))
    got = ok(api.post(f"{BASE}/0832-2536/batches", body, op))["batch"]
    assert got["end_no"] == 9999 and (got["created_by"], got["created_name"]) == (emp_no, emp_no)
    assert _gen(api, op, "0832-2536", 1, site="ZZ").code == "REPORT_BOX_SITE"
    assert _gen(api, op, "0832-2536", 1, fill="2026-13-01").code == "REPORT_BOX_DATE"
    assert _gen(api, op, "0832-2536", 1, fill="").code == "REPORT_BOX_DATE"
    assert _gen(api, op, "0832-2536", 1, key="").code == "VALIDATION"
    assert _gen(api, op, "0832-9999", 1).code == "REPORT_BOX_PI_NOT_FOUND"
    assert api.get(f"{BASE}/0832-9999", op).code == "REPORT_BOX_PI_NOT_FOUND"
    # 被拒绝的都没生成；失败也留痕
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch WHERE pi_no = '0832-2536'") == 1
    fails = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_GENERATE' AND result = 'FAIL' AND operator = %s"
    assert sql.count(fails, emp_no) == 12


def test_box_idempotent_resubmit(w, api, sql):
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2537"), op))
    key = uid("idem")
    first = ok(_gen(api, op, "0832-2537", 10, key=key))
    again = ok(_gen(api, op, "0832-2537", 99, key=key))
    assert again["duplicate"] is True and again["batch"]["id"] == first["batch"]["id"]
    assert again["batch"]["qty"] == 10 and again["pi"]["max_box_no"] == 10
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch WHERE pi_no = '0832-2537'") == 1
    # 同一个幂等键用到别的 PI：拒绝
    ok(api.post(BASE, m(pi_no="0832-2538"), op))
    assert _gen(api, op, "0832-2538", 10, key=key).code == "VALIDATION"


def test_box_void_last_only_and_reuse_range(w, api, sql):
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2540"), op))
    b1 = ok(_gen(api, op, "0832-2540", 10))["batch"]
    b2 = ok(_gen(api, op, "0832-2540", 20))["batch"]
    # 只能作废最新一批
    bad = api.post(f"{BASE}/0832-2540/batches/{b1['id']}/void", {}, op)
    assert bad.status == 409 and bad.code == "REPORT_BOX_VOID_NOT_LAST"
    v = ok(api.post(f"{BASE}/0832-2540/batches/{b2['id']}/void", {}, op))
    assert v["next_box_no"] == 11 and v["pi"]["batch_count"] == 1
    assert api.post(f"{BASE}/0832-2540/batches/{b2['id']}/void", {}, op).code == "REPORT_BOX_BATCH_NOT_FOUND"
    # 号段回收：下一批沿用第 2 批的批次序号与起始箱号
    b3 = ok(_gen(api, op, "0832-2540", 5))["batch"]
    assert (b3["batch_no"], b3["start_no"], b3["end_no"]) == (2, 11, 15)
    d = ok(api.get(f"{BASE}/0832-2540", op))
    assert [x["id"] for x in d["items"]] == [b1["id"], b3["id"]]
    assert [(x["id"], x["status"], x["start_no"]) for x in d["voided"]] == [(b2["id"], "voided", 11)]
    assert d["voided"][0]["voided_by"] and d["voided"][0]["voided_at"]
    row = sql.one("SELECT live_batch, live_start FROM rpt_box_batch WHERE id = %s", b2["id"])
    assert row == {"live_batch": None, "live_start": None}
    a = sql.one(
        "SELECT start_sn, end_sn, qty FROM sn_audit WHERE action = 'REPORT_BOX_VOID' AND result = 'OK' AND pi_no = %s "
        "ORDER BY id DESC LIMIT 1",
        "0832-2540",
    )
    assert (a["start_sn"], a["end_sn"], a["qty"]) == ("11", "30", 20)
    # 作废到空：下一批从 1 起
    ok(api.post(f"{BASE}/0832-2540/batches/{b3['id']}/void", {}, op))
    ok(api.post(f"{BASE}/0832-2540/batches/{b1['id']}/void", {}, op))
    assert ok(api.get(f"{BASE}/0832-2540", op))["pi"]["next_box_no"] == 1
    b4 = ok(_gen(api, op, "0832-2540", 3))["batch"]
    assert (b4["batch_no"], b4["start_no"], b4["end_no"]) == (1, 1, 3)


def test_box_close_reopen_delete(w, api, sql):
    emp_no = _emp()
    op = w.user(emp_no, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2541"), op))
    b = ok(_gen(api, op, "0832-2541", 8))["batch"]
    c = ok(api.post(f"{BASE}/0832-2541/close", {}, op))
    assert c["status"] == "closed"
    # 已结单：不能追加、作废、删除（还有有效批次）
    assert _gen(api, op, "0832-2541", 1).code == "REPORT_BOX_PI_CLOSED"
    assert api.post(f"{BASE}/0832-2541/batches/{b['id']}/void", {}, op).code == "REPORT_BOX_PI_CLOSED"
    bad = api.post(f"{BASE}/0832-2541/delete", {}, op)
    assert bad.code == "REPORT_BOX_PI_HAS_BATCHES" and "1" in str(bad)
    # 重复结单不再记痕迹
    ok(api.post(f"{BASE}/0832-2541/close", {}, op))
    closes = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_PI_CLOSE' AND result = 'OK' AND operator = %s"
    assert sql.count(closes, emp_no) == 1
    # 恢复进行中后接着编号
    assert ok(api.post(f"{BASE}/0832-2541/reopen", {}, op))["status"] == "open"
    assert ok(_gen(api, op, "0832-2541", 2))["batch"]["start_no"] == 9
    st = sql.one(
        "SELECT before_status, after_status FROM sn_audit WHERE action = 'REPORT_BOX_PI_REOPEN' AND operator = %s",
        emp_no,
    )
    assert (st["before_status"], st["after_status"]) == ("已结单", "进行中")
    # 全部作废后可删除（已作废的批次一并删掉）
    d = ok(api.get(f"{BASE}/0832-2541", op))
    for x in reversed(d["items"]):
        ok(api.post(f"{BASE}/0832-2541/batches/{x['id']}/void", {}, op))
    gone = ok(api.post(f"{BASE}/0832-2541/delete", {}, op))
    assert gone["voided_removed"] == 2
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch WHERE pi_no = '0832-2541'") == 0
    assert api.get(f"{BASE}/0832-2541", op).code == "REPORT_BOX_PI_NOT_FOUND"
    deletes = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_PI_DELETE' AND result = 'OK' AND operator = %s"
    assert sql.count(deletes, emp_no) == 1
    # 删了可以用同一编号重建，箱号从 1 开始
    ok(api.post(BASE, m(pi_no="0832-2541"), op))
    assert ok(_gen(api, op, "0832-2541", 1))["batch"]["start_no"] == 1


def test_box_export(w, api):
    emp = _emp()
    aud = w.user(emp, "auditor", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2542"), aud))
    ok(api.post(BASE, m(pi_no="0832-2543"), aud))
    ok(_gen(api, aud, "0832-2542", 30, site="SZ-A5"))
    v = ok(_gen(api, aud, "0832-2542", 5))["batch"]
    ok(api.post(f"{BASE}/0832-2542/batches/{v['id']}/void", {}, aud))
    ok(_gen(api, aud, "0832-2543", 7, site="SS"))
    head = {"Authorization": f"Bearer {aud}"}
    one = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2542"), headers=head).content)
    assert one[0] == [
        "订单PI",
        "客户",
        "批次",
        "厂区编码",
        "厂区",
        "填写时间",
        "箱数",
        "累计箱号",
        "起始箱号",
        "结束箱号",
        "箱号范围",
        "订单状态",
        "操作人",
        "登记时间",
    ]
    # 作废的不导出
    assert [r[:13] for r in one[1:]] == [
        [
            "0832-2542",
            "0832",
            1,
            "SZ-A5",
            "A栋5楼-深圳",
            "2026-12-02",
            30,
            30,
            1,
            30,
            "1-30",
            "进行中",
            f"{emp}（{emp}）",
        ]
    ]
    every = xlsx_rows(api.client.get(f"{BASE}/export", headers=head).content)
    assert [(r[0], r[10]) for r in every[1:]] == [("0832-2542", "1-30"), ("0832-2543", "1-7")]
    assert api.get(f"{BASE}/export" + q(pi_no="0832-0001"), aud).code == "REPORT_BOX_PI_NOT_FOUND"


def test_box_concurrent_generate_same_pi_no_overlap(app_client, w, api, sql):
    """同一 PI 多人同时生成：按 PI 行锁串行，号段首尾相接、不重叠、不跳号；不同 PI 互不影响。"""
    from app.modules.report.services import box0832

    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2550"), op))
    ok(api.post(BASE, m(pi_no="0832-2551"), op))
    cu = CurrentUser(None, "box-test", "并发", "operator", None, "PAGE", None)
    errors: list[BaseException] = []

    def run(pi: str, i: int) -> None:
        try:
            body = m(site_code="X2-VN", fill_date="2026-12-05", qty=str(i % 7 + 1), idem_key=f"c-{pi}-{i}")
            box0832.generate(cu, pi, body)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run, args=(pi, i)) for i in range(12) for pi in ("0832-2550", "0832-2551")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    for pi in ("0832-2550", "0832-2551"):
        rows = sql.all(
            "SELECT batch_no, qty, start_no, end_no FROM rpt_box_batch WHERE pi_no = %s ORDER BY batch_no", pi
        )
        assert [r["batch_no"] for r in rows] == list(range(1, 13))
        nxt = 1
        for r in rows:
            assert r["start_no"] == nxt and r["end_no"] == nxt + r["qty"] - 1
            nxt = r["end_no"] + 1
        assert sql.scalar("SELECT max_box_no FROM rpt_box_pi WHERE pi_no = %s", pi) == nxt - 1
        assert sum(r["qty"] for r in rows) == sum(i % 7 + 1 for i in range(12))
