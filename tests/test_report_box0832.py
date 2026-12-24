"""登记管理 · 0832箱号登记（模块 report，2026-12-15）：客户 0832 的多订单 PI 箱号台账。

- 每张 PI 的箱号各自从 1 起、只在本 PI 内连续：新批次起始 = 本 PI 当前最大箱号 + 1；
- 箱数 1～9999 的整数；生产部门从下拉选（2026-12-17 起取「组织管理 → 生产部门」的部门名称，原厂区只供筛选）；
  操作人取登录账户（不收页面传的）；填写时间早于上一批时提示但允许（补录）；
- 幂等键：重复提交返回原批次；只能作废最新一批（号段回收）；已结单的 PI 只读；有有效批次的 PI 不能删；
- 所有页面账户都可用（不按授权组织过滤），每步留操作痕迹；同一 PI 并发生成不撞号、不跳号。
"""

from __future__ import annotations

import threading

import pytest
from conftest import m, ok, q, raw_conn, uid, xlsx_rows

from app.core.security import CurrentUser

BASE = "/api/report/box0832"


#: 生产部门（订单快照里的生产车间，「组织管理 → 生产部门」）：(生产组织, 组织名称, 部门编码, 部门名称)
D2, D3, DA, DS = "二厂", "三厂", "A栋5楼", "深汕"
#: 名称超过 16 个字的部门（批次表 site_code 列为 VARCHAR(16)，不能登记）
DLONG = "越南二厂成品包装车间第一班组夜班生产线"
DEPTS = (
    ("BOX-O1", "组织一", "WS-A5", DA),
    ("BOX-O1", "组织一", "WS-SS", DS),
    ("BOX-O2", "组织二", "WS02", D2),
    ("BOX-O2", "组织二", "WS03", D3),
    ("BOX-O2", "组织二", "WS99", DLONG),
    # 同名部门在另一个生产组织下（下拉只列一次，导出的部门编码两个都列）
    ("BOX-O3", "", "WS-A5B", DA),
)


@pytest.fixture(autouse=True)
def _clean_box(app_client, _fresh_sn):
    """0832箱号登记的表不在每个用例前清空的 SN 表里：PI 编号只有 4 位，本文件的用例各自从空表开始。
    订单快照（每个用例前已清空）写入上面的生产部门；另写一行没有部门的物料行（不进下拉）。"""
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_box_batch")
        cur.execute("DELETE FROM rpt_box_pi")
        for i, (org, org_name, code, name) in enumerate(DEPTS + (("BOX-O1", "组织一", "", ""),), 1):
            cur.execute(
                "INSERT INTO sn_prd_mo(bill_no, seq, org_code, org_name, dept_code, dept_name, synced_at) "
                "VALUES (%s, 1, %s, %s, %s, %s, NOW())",
                (f"BOX-MO-{i}", org, org_name, code, name),
            )
    yield


def _emp() -> str:
    return "B" + uid("").replace("-", "")[:10]


def _gen(api, tok, pi, qty, site=D2, fill="2026-12-02", key=None):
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
    # 下拉：生产部门名称按生产组织分组，同名只列一次；还没有批次，没有历史分组
    assert [(s["code"], s["name"], s["region"], s["legacy"]) for s in ov["sites"]] == [
        (DA, DA, "组织一", False),
        (DS, DS, "组织一", False),
        (D2, D2, "组织二", False),
        (D3, D3, "组织二", False),
        (DLONG, DLONG, "组织二", False),
    ]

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
    r2 = ok(_gen(api, aud_b, "0832-2534", "65", site=D3, fill="2026-12-04"))
    assert (r2["batch"]["start_no"], r2["batch"]["end_no"], r2["batch"]["site_name"]) == (31, 95, D3)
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
    assert {x["site_code"]: (x["qty"], x["batches"]) for x in d["by_site"]} == {D2: (65, 2), D3: (65, 1)}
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
    body = m(site_code=DS, fill_date="2026-12-02", qty=9999, op_name="冒名", idem_key=uid("k"))
    got = ok(api.post(f"{BASE}/0832-2536/batches", body, op))["batch"]
    assert got["end_no"] == 9999 and (got["created_by"], got["created_name"]) == (emp_no, emp_no)
    assert _gen(api, op, "0832-2536", 1, site="ZZ").code == "REPORT_BOX_SITE"
    # 原厂区编码（只在历史分组里）、空、名称超长的部门都不能登记
    assert _gen(api, op, "0832-2536", 1, site="X2-VN").code == "REPORT_BOX_SITE"
    assert _gen(api, op, "0832-2536", 1, site="").code == "REPORT_BOX_SITE"
    assert _gen(api, op, "0832-2536", 1, site=DLONG).code == "REPORT_BOX_DEPT_LONG"
    assert _gen(api, op, "0832-2536", 1, fill="2026-13-01").code == "REPORT_BOX_DATE"
    assert _gen(api, op, "0832-2536", 1, fill="").code == "REPORT_BOX_DATE"
    assert _gen(api, op, "0832-2536", 1, key="").code == "VALIDATION"
    assert _gen(api, op, "0832-9999", 1).code == "REPORT_BOX_PI_NOT_FOUND"
    assert api.get(f"{BASE}/0832-9999", op).code == "REPORT_BOX_PI_NOT_FOUND"
    # 被拒绝的都没生成；失败也留痕
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch WHERE pi_no = '0832-2536'") == 1
    fails = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_GENERATE' AND result = 'FAIL' AND operator = %s"
    assert sql.count(fails, emp_no) == 15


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
    ok(_gen(api, aud, "0832-2542", 30, site=DA))
    v = ok(_gen(api, aud, "0832-2542", 5))["batch"]
    ok(api.post(f"{BASE}/0832-2542/batches/{v['id']}/void", {}, aud))
    ok(_gen(api, aud, "0832-2543", 7, site=DS))
    head = {"Authorization": f"Bearer {aud}"}
    one = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2542"), headers=head).content)
    assert one[0] == [
        "订单PI",
        "客户",
        "批次",
        "生产部门编码",
        "生产部门",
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
            "WS-A5、WS-A5B",
            DA,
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
    # 按生产部门导出：只出这个部门的批次，累计箱号仍按本 PI 全部有效批次累计（与台账相同）
    ok(_gen(api, aud, "0832-2542", 12, site=DS))
    ss = xlsx_rows(api.client.get(f"{BASE}/export" + q(site_code=DS), headers=head).content)
    assert [(r[0], r[3], r[4], r[6], r[7], r[10]) for r in ss[1:]] == [
        ("0832-2542", "WS-SS", DS, 12, 42, "31-42"),
        ("0832-2543", "WS-SS", DS, 7, 7, "1-7"),
    ]
    one_ss = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2542", site_code=DS), headers=head).content)
    assert [r[10] for r in one_ss[1:]] == ["31-42"]
    assert api.get(f"{BASE}/export" + q(site_code="ZZ"), aud).code == "REPORT_BOX_SITE"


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
            body = m(site_code=D2, fill_date="2026-12-05", qty=str(i % 7 + 1), idem_key=f"c-{pi}-{i}")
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


# ---------------------------------------------------------------------- 编号规则（2026-12-16 抽出、可配置）

RULE_KEYS = (
    "SN_BOX0832_SCOPE",
    "SN_BOX0832_START_NO",
    "SN_BOX0832_QTY_MAX",
    "SN_BOX0832_LABEL",
    "SN_BOX0832_LABEL_WIDTH",
)


@pytest.fixture
def rule_env(monkeypatch):
    """改编号规则配置（只在本用例内）：先清掉全部配置项，回到默认值。"""
    for k in RULE_KEYS:
        monkeypatch.setenv(k, "")

    def put(**kv: str) -> None:
        for k, v in kv.items():
            monkeypatch.setenv(f"SN_BOX0832_{k.upper()}", v)

    return put


def test_box_rule_defaults_follow_demo(rule_env):
    """不配置时与需求 demo 一致：按 PI 独立、从 1 起、上一批结束 + 1、箱数 1～9999 的整数、只显示数字。"""
    from app.modules.report.services import box_rule

    r = box_rule.rule()
    assert r.to_json() == {"scope": "pi", "start_no": 1, "qty_max": 9999, "label": "plain", "width": 4}
    # demo 的例子：0832-2534：30 → 31-95(65) → 96-130(35)
    top = 0
    for qty, want in ((30, (1, 30)), (65, (31, 95)), (35, (96, 130))):
        assert r.range_for(top, qty) == want
        top = want[1]
    assert [r.qty_ok(x) for x in ("1", 9999, " 7 ")] == [1, 9999, 7]
    assert [r.qty_ok(x) for x in (0, -1, "1.5", "", None, "abc", 10000, True, "１２")] == [None] * 9
    assert (r.label_of("0832-2534", 30), r.range_label("0832-2534", 1, 30)) == ("30", "1-30")
    # 带 PI 前缀（demo 方案说明的「PI 末四位 + 4 位序号」）
    p = box_rule.BoxRule(label="pi")
    assert (p.label_of("0832-2534", 30), p.range_label("0832-2534", 1, 30)) == ("2534-0030", "2534-0001~2534-0030")
    assert box_rule.BoxRule(label="pi", width=2).label_of("0832-2534", 123) == "2534-123", "超出位数不截断"
    # 起始箱号：还没有批次时从它起，之后接着最大箱号
    s = box_rule.BoxRule(start_no=1001)
    assert (s.range_for(0, 5), s.range_for(1005, 2)) == ((1001, 1005), (1006, 1007))


def test_box_rule_bad_config_refuses(rule_env):
    from app.modules.report.services import box_rule

    rule_env(scope="team", start_no="0", qty_max="1.5", label="x", label_width="9")
    r, problems = box_rule.load()
    assert r == box_rule.BoxRule() and len(problems) == 5, problems
    with pytest.raises(RuntimeError, match="SN_BOX0832_SCOPE=team"):
        box_rule.check()
    rule_env(scope="CUSTOMER", start_no="", qty_max="", label="", label_width="")
    assert box_rule.rule().scope == "customer", "大小写不论"


def test_box_rule_start_qty_label_configured(w, api, sql, rule_env):
    rule_env(start_no="1001", qty_max="50", label="pi", label_width="5")
    emp_no = _emp()
    op = w.user(emp_no, "operator", w.org(uid("O")[:10]))
    ov = ok(api.get(BASE, op))
    assert ov["rule"] == {"scope": "pi", "start_no": 1001, "qty_max": 50, "label": "pi", "width": 5}
    assert ov["qty_max"] == 50
    ok(api.post(BASE, m(pi_no="0832-2560"), op))
    assert _gen(api, op, "0832-2560", 51).code == "REPORT_BOX_QTY"
    b1 = ok(_gen(api, op, "0832-2560", 30))
    assert (b1["batch"]["start_no"], b1["batch"]["end_no"]) == (1001, 1030)
    assert b1["batch"]["range_label"] == "2560-01001~2560-01030" and b1["pi"]["next_label"] == "2560-01031"
    b2 = ok(_gen(api, op, "0832-2560", 20))["batch"]
    assert (b2["start_no"], b2["end_no"], b2["cum"]) == (1031, 1050, None)
    d = ok(api.get(f"{BASE}/0832-2560", op))
    assert [x["cum"] for x in d["items"]] == [30, 50], "累计箱数 = 本 PI 箱数合计，不是最大箱号"
    assert (d["pi"]["total"], d["pi"]["max_box_no"], d["pi"]["next_box_no"]) == (50, 1050, 1051)
    a = sql.one(
        "SELECT start_sn, end_sn FROM sn_audit WHERE action = 'REPORT_BOX_GENERATE' AND result = 'OK' AND pi_no = %s "
        "ORDER BY id LIMIT 1",
        "0832-2560",
    )
    assert (a["start_sn"], a["end_sn"]) == ("2560-01001", "2560-01030"), "操作痕迹记显示的箱号"
    head = {"Authorization": f"Bearer {op}"}
    rows = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2560"), headers=head).content)
    assert [r[6:11] for r in rows[1:]] == [
        [30, 30, "2560-01001", "2560-01030", "2560-01001~2560-01030"],
        [20, 50, "2560-01031", "2560-01050", "2560-01031~2560-01050"],
    ]
    # 改回只显示数字：已生成的号段不重排，只是显示变了
    rule_env(label="")
    assert ok(api.get(f"{BASE}/0832-2560", op))["items"][0]["range_label"] == "1001-1030"


def test_box_rule_customer_scope(w, api, rule_env):
    """按客户连续编号：跨 PI 顺延；只能作废客户的最新一批；改回按 PI 后各 PI 接着自己的最大箱号。"""
    rule_env(scope="customer")
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    for pi in ("0832-2570", "0832-2571"):
        ok(api.post(BASE, m(pi_no=pi), op))
    a1 = ok(_gen(api, op, "0832-2570", 30))["batch"]
    b1 = ok(_gen(api, op, "0832-2571", 40))["batch"]
    a2 = ok(_gen(api, op, "0832-2570", 10))["batch"]
    assert [(x["start_no"], x["end_no"]) for x in (a1, b1, a2)] == [(1, 30), (31, 70), (71, 80)]
    assert [x["batch_no"] for x in (a1, b1, a2)] == [1, 1, 2], "批次序号仍按 PI 各自编"
    ov = ok(api.get(BASE, op))
    assert {p["pi_no"]: (p["next_box_no"], p["total"]) for p in ov["items"]} == {
        "0832-2570": (81, 40),
        "0832-2571": (81, 40),
    }
    # 2571 的批次是它自己的最新一批，但不是客户的最新一批
    bad = api.post(f"{BASE}/0832-2571/batches/{b1['id']}/void", {}, op)
    assert bad.status == 409 and bad.code == "REPORT_BOX_VOID_NOT_LAST_CUSTOMER"
    assert bad["params"] == {"pi": "0832-2570", "batch": "02"}
    v = ok(api.post(f"{BASE}/0832-2570/batches/{a2['id']}/void", {}, op))
    assert v["next_box_no"] == 71
    assert ok(_gen(api, op, "0832-2571", 5))["batch"]["start_no"] == 71
    # 改回按 PI 独立：各 PI 接着自己的最大箱号，已生成的不重排
    rule_env(scope="")
    assert ok(_gen(api, op, "0832-2570", 1))["batch"]["start_no"] == 31
    assert ok(_gen(api, op, "0832-2571", 1))["batch"]["start_no"] == 76


def test_box_customer_scope_concurrent_no_overlap(app_client, w, api, sql, rule_env):
    """按客户连续编号时多 PI 同时生成：整个客户串行，号段首尾相接、不重叠、不跳号。"""
    from app.modules.report.services import box0832

    rule_env(scope="customer")
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    pis = ("0832-2580", "0832-2581", "0832-2582")
    for pi in pis:
        ok(api.post(BASE, m(pi_no=pi), op))
    cu = CurrentUser(None, "box-test", "并发", "operator", None, "PAGE", None)
    errors: list[BaseException] = []

    def run(pi: str, i: int) -> None:
        try:
            box0832.generate(
                cu, pi, m(site_code=DS, fill_date="2026-12-05", qty=str(i % 5 + 1), idem_key=f"cc-{pi}-{i}")
            )
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run, args=(pi, i)) for i in range(8) for pi in pis]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    rows = sql.all("SELECT start_no, end_no FROM rpt_box_batch WHERE pi_no IN (%s, %s, %s) ORDER BY start_no", *pis)
    nxt = 1
    for r in rows:
        assert r["start_no"] == nxt
        nxt = r["end_no"] + 1
    assert len(rows) == 24


#: 2026-12-17 前按原厂区登记的旧批次：PI → [(原厂区编码, 填写时间, 箱数)]，按批次顺序
LEGACY = {
    "0832-2534": (("X3-VN", "2026-12-04", 65), ("X2-VN", "2026-12-06", 30), ("X3-VN", "2026-12-07", 35)),
    "0832-2536": (
        ("SS", "2026-12-06", 10),
        ("SZ-A5", "2026-12-01", 177),
        ("SZ-B5", "2026-12-03", 60),
        ("SS", "2026-12-08", 20),
    ),
}


def test_box_legacy_site_batches(w, api, sql, admin):
    """原厂区的旧批次：照常显示原厂区名称，分布按下拉的顺序（生产部门在前），列在下拉的历史分组（只供筛选），
    可筛选导出，不能再登记。「载入示例数据」已移除（2026-12-24），接口不在了。"""
    from datetime import date

    from app.modules.report.services import box0832, box_rule

    assert api.post(f"{BASE}/demo", {}, admin).status in (404, 405)
    assert sql.count("SELECT COUNT(*) FROM rpt_box_pi") == 0

    # 旧批次：现在的页面只能选生产部门，这里绕过页面的校验，按正常的生成逻辑写入
    cu = CurrentUser(None, "box-test", "旧批次", "operator", None, "PAGE", None)
    rule = box_rule.rule()
    for pi, rows in LEGACY.items():
        box0832.create_pi(cu, pi)
        for i, (site, fill, qty) in enumerate(rows, 1):
            box0832._generate(cu, rule, pi, qty, site, date.fromisoformat(fill), f"legacy-{pi}-{i}")
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    # 有旧批次的 PI 照常接着登记生产部门（旧批次共 267 箱）
    r = ok(_gen(api, op, "0832-2536", 5))
    assert (r["batch"]["start_no"], r["batch"]["end_no"], r["batch"]["site_name"]) == (268, 272, D2)

    d = ok(api.get(f"{BASE}/0832-2534", op))
    assert [(x["site_code"], x["site_name"], x["range_label"]) for x in d["items"]] == [
        ("X3-VN", "三厂-越南", "1-65"),
        ("X2-VN", "二厂-越南", "66-95"),
        ("X3-VN", "三厂-越南", "96-130"),
    ]
    ov = ok(api.get(BASE, op))
    assert [(x["site_code"], x["site_name"], x["qty"], x["batches"]) for x in ov["items"][0]["by_site"]] == [
        ("X2-VN", "二厂-越南", 30, 1),
        ("X3-VN", "三厂-越南", 100, 2),
    ]
    assert [(x["site_code"], x["qty"], x["batches"]) for x in ov["items"][1]["by_site"]] == [
        (D2, 5, 1),
        ("SZ-A5", 177, 1),
        ("SZ-B5", 60, 1),
        ("SS", 30, 2),
    ]
    # 下拉：生产部门在前；批次里的原厂区编码不在生产部门里，列在历史分组（legacy，只供筛选），按原厂区的顺序
    assert [(x["code"], x["name"], x["legacy"]) for x in ov["sites"] if x["legacy"]] == [
        ("SZ-A5", "A栋5楼-深圳", True),
        ("SZ-B5", "B栋5楼-深圳", True),
        ("SS", "深汕", True),
        ("X2-VN", "二厂-越南", True),
        ("X3-VN", "三厂-越南", True),
    ]
    assert [x["code"] for x in ov["sites"] if not x["legacy"]] == [DA, DS, D2, D3, DLONG]
    # 历史分组里的值可以筛选导出（导出的生产部门编码列为原厂区编码），但不能再登记
    head = {"Authorization": f"Bearer {op}"}
    ss = xlsx_rows(api.client.get(f"{BASE}/export" + q(site_code="SS"), headers=head).content)
    assert {(r[0], r[3], r[4]) for r in ss[1:]} == {("0832-2536", "SS", "深汕")} and len(ss) == 3
    assert _gen(api, op, "0832-2536", 1, site="SS").code == "REPORT_BOX_SITE"


# ---------------------------------------------------------------------- 导入（2026-12-24）

TEMPLATE = ["订单PI", "生产部门", "填写时间", "箱数", "起始箱号", "结束箱号", "操作人"]


def _xlsx(*rows, head=TEMPLATE, title=None) -> bytes:
    import io

    from openpyxl import Workbook

    wb = Workbook()
    for r in ([[title]] if title else []) + ([head] if head else []) + [list(r) for r in rows]:
        wb.active.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _import(api, tok, content, check=False, key=None, name="箱号.xlsx", confirm=None):
    """返回 Res（status、code、body）。"""
    from conftest import Res

    params = {"check": "true"} if check else {"file_name": name, "idem_key": key or uid("k"), "confirm": confirm}
    r = api.client.request(
        "POST",
        f"{BASE}/import" + q(**params),
        content=content,
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/octet-stream"},
    )
    return Res(r.status_code, r.json(), r.content)


def _batches(sql, pi):
    return [
        (
            r["batch_no"],
            r["site_code"],
            r["fill_date"].isoformat(),
            r["qty"],
            r["start_no"],
            r["end_no"],
            r["created_by"],
            r["created_name"],
        )
        for r in sql.all("SELECT * FROM rpt_box_batch WHERE pi_no = %s AND status = 1 ORDER BY batch_no", pi)
    ]


def _codes(xs):
    return [(x["code"], x["params"]) for x in xs]


def _contiguous(sql, pi):
    """有效批次的批次序号 1..n、箱号从 1 起接着排、不重不跳。"""
    rows = sql.all(
        "SELECT batch_no, qty, start_no, end_no FROM rpt_box_batch WHERE pi_no = %s AND status = 1 ORDER BY batch_no",
        pi,
    )
    assert [r["batch_no"] for r in rows] == list(range(1, len(rows) + 1))
    nxt = 1
    for r in rows:
        assert (r["start_no"], r["end_no"]) == (nxt, nxt + r["qty"] - 1)
        nxt = r["end_no"] + 1
    return rows


def test_box_import_template_and_columns(w, api):
    """模板只有表头；按列名认列（顺序不限、可有抬头行）；有不同的列时检查列出来（确认后才导入）；缺必填列、
    没有模板的列、同一列两次、不是 xlsx、没有数据行、行数超过上限都不能导入。"""
    from datetime import datetime

    from app.modules.report.services import box0832_import
    from app.modules.report.services.box0832 import EXPORT_HEADERS

    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    head = {"Authorization": f"Bearer {op}"}
    r = api.client.get(f"{BASE}/import/template", headers=head)
    assert r.status_code == 200 and "filename*=UTF-8''" in r.headers["content-disposition"]
    assert xlsx_rows(r.content) == [TEMPLATE]

    # 列名都相同：没有不同的列、箱号接着排，可以直接导入；顺序不限，列名前后空白、带 * 号也认
    book = _xlsx(
        [3, 1, "0832-2600", datetime(2026, 12, 3), None, D2, 3],
        [12, "1", " 0832-2601 ", "2026/12/4", "张三（Z001）", DA, 12.0],
        head=["箱数", "起始箱号", "订单PI", "填写时间", "操作人", " 生产部门* ", "结束箱号"],
    )
    chk = ok(_import(api, op, book, check=True)).body
    assert chk == {
        "total": 2,
        "boxes": 15,
        "new_pis": ["0832-2600", "0832-2601"],
        "ignored": [],
        "problems": [],
        "problem_count": 0,
        "warnings": [],
        "warning_count": 0,
        "confirm": "",
    }
    # 导出的文件：其他列列出来（不导入），第一行是抬头也认
    row = ["0832-2600", "0832", 1, "WS02", D2, "2026-12-02", 30, 30, 1, 30, "1-30", "进行中", "张三（Z001）", ""]
    chk = ok(_import(api, op, _xlsx(row, head=EXPORT_HEADERS, title="0832箱号登记"), check=True)).body
    assert chk["ignored"] == ["客户", "批次", "生产部门编码", "累计箱号", "箱号范围", "订单状态", "登记时间"]
    assert (chk["total"], chk["boxes"], chk["problems"], chk["warnings"]) == (1, 30, [], [])

    bad = _import(api, op, _xlsx(["0832-2600", D2, 3], head=["订单PI", "生产部门", "箱数", "备注"]), check=True)
    assert bad.status == 400 and bad.code == "REPORT_BOX_IMPORT_MISSING"
    assert bad["params"]["missing"] == "填写时间、起始箱号、结束箱号"
    bad = _import(api, op, _xlsx(["a", "b"], head=["名称", "备注"]), check=True)
    assert bad.code == "REPORT_BOX_IMPORT_HEADER" and bad["params"]["columns"] == "、".join(TEMPLATE)
    bad = _import(api, op, _xlsx(head=TEMPLATE + ["箱数"]), check=True)
    assert bad.code == "IMPORT_HEADER_DUPLICATE" and bad["params"] == {"column": "箱数"}
    assert _import(api, op, _xlsx([None, " ", None]), check=True).code == "IMPORT_EMPTY"
    most = box0832_import.MAX_ROWS
    many = _import(api, op, _xlsx(*[["0832-2600", D2, "2026-12-01", 1, 1, 1]] * (most + 1)), check=True)
    assert many.code == "IMPORT_TOO_MANY" and many["params"] == {"max": most, "rows": f"{most}+"}
    assert _import(api, op, b"not a workbook", check=True).code == "IMPORT_FILE_INVALID"
    assert _import(api, op, b"", key=uid("k")).code == "IMPORT_EMPTY"
    assert _import(api, op, book, key="bad key!").code == "VALIDATION"


def test_box_import_file_numbers_new_pi_operator_and_trace(w, api, sql):
    """起止箱号、箱数按文件登记（不由系统生成），接着排的直接导入；系统里没有的 PI 自动新建；操作人按文件
    （「姓名（工号）」拆开，其他写法原样，没填为导入的账户）；填写时间认日期、Excel 日期序号与常见写法，箱号也认
    带 PI 前缀的写法；每批一条操作痕迹；同一幂等键重复提交不重复登记；同一个文件再导入一次不能登记。"""
    from datetime import datetime

    emp = _emp()
    op = w.user(emp, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2600"), op))
    ok(_gen(api, op, "0832-2600", 30))
    book = _xlsx(
        ["0832-2600", D2, "2026-12-03", 10, 31, 40, None],
        ["0832-2601", DA, datetime(2026, 12, 4), "5", "1", "5", "张三（Z001）"],
        [None] * 7,
        ["0832-2600", DS, "2026年12月5日", 7.0, 41.0, "47", "李四"],
        ["0832-2601", D3, 46361, 1, "2601-0006", " 2601 - 0006 ", "王五 (W-02)"],
        ["0832-2600", D2, "2026.12.7", 2, 48, 49, " "],
    )
    chk = ok(_import(api, op, book, check=True)).body
    assert (chk["total"], chk["boxes"], chk["new_pis"]) == (5, 25, ["0832-2601"])
    assert (chk["problems"], chk["warnings"], chk["confirm"]) == ([], [], "")
    assert sql.count("SELECT COUNT(*) FROM rpt_box_pi") == 1, "检查不写库"

    key = uid("imp")
    r = ok(_import(api, op, book, key=key, name="12月箱号.xlsx"))
    assert r.body == {"imported": 5, "boxes": 25, "created": ["0832-2601"], "as_is": 0, "duplicate": False}
    assert _batches(sql, "0832-2600") == [
        (1, D2, "2026-12-02", 30, 1, 30, emp, emp),
        (2, D2, "2026-12-03", 10, 31, 40, emp, emp),
        (3, DS, "2026-12-05", 7, 41, 47, "李四", ""),
        (4, D2, "2026-12-07", 2, 48, 49, emp, emp),
    ]
    assert _batches(sql, "0832-2601") == [
        (1, DA, "2026-12-04", 5, 1, 5, "Z001", "张三"),
        (2, D3, "2026-12-05", 1, 6, 6, "W-02", "王五"),
    ]
    p = sql.one("SELECT * FROM rpt_box_pi WHERE pi_no = '0832-2601'")
    assert (p["status"], p["created_by"], p["max_box_no"], p["batch_count"]) == (1, emp, 6, 2)
    p = sql.one("SELECT * FROM rpt_box_pi WHERE pi_no = '0832-2600'")
    assert (p["max_box_no"], p["batch_count"], p["last_fill_date"].isoformat()) == (49, 4, "2026-12-07")
    # 页面接着生成；台账、导出显示文件里的操作人
    assert ok(_gen(api, op, "0832-2600", 1))["batch"]["start_no"] == 50
    d = ok(api.get(f"{BASE}/0832-2601", op))
    assert [(x["created_by"], x["created_name"]) for x in d["items"]] == [("Z001", "张三"), ("W-02", "王五")]
    head = {"Authorization": f"Bearer {op}"}
    ex = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2600"), headers=head).content)
    assert [x[12] for x in ex[1:]] == [
        f"{emp}（{emp}）",
        f"{emp}（{emp}）",
        "李四",
        f"{emp}（{emp}）",
        f"{emp}（{emp}）",
    ]

    # 操作痕迹：每批一条导入（实际导入的账户；说明带文件、行号、操作人），再一条汇总；新建 PI 一条
    logs = sql.all(
        "SELECT pi_no, batch_no, start_sn, end_sn, qty, request_no, detail FROM sn_audit "
        "WHERE action = 'REPORT_BOX_IMPORT' AND result = 'OK' AND operator = %s ORDER BY id",
        emp,
    )
    assert [(x["pi_no"], x["batch_no"], x["start_sn"], x["end_sn"], x["qty"]) for x in logs] == [
        ("0832-2600", "2", "31", "40", 10),
        ("0832-2601", "1", "1", "5", 5),
        ("0832-2600", "3", "41", "47", 7),
        ("0832-2601", "2", "6", "6", 1),
        ("0832-2600", "4", "48", "49", 2),
        (None, None, None, None, 25),
    ]
    assert [x["request_no"] for x in logs] == [f"{key}-{i}" for i in range(1, 6)] + [key]
    assert logs[0]["detail"] == f"0832-2600 第 02 批 {D2} 2026-12-03 10 箱 31-40（导入：文件 12月箱号.xlsx 第 2 行）"
    assert logs[1]["detail"].endswith("1-5（导入：文件 12月箱号.xlsx 第 3 行，操作人 张三（Z001））")
    assert logs[2]["detail"].endswith("41-47（导入：文件 12月箱号.xlsx 第 5 行，操作人 李四）")
    assert (
        logs[5]["detail"] == "文件 12月箱号.xlsx，导入 5 批 / 25 箱；订单 PI：0832-2600、0832-2601；新建 PI：0832-2601"
    )
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_GENERATE' AND detail LIKE '%导入%'") == 0
    assert sql.count("SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_PI_CREATE' AND pi_no = '0832-2601'") == 1

    # 同一幂等键重复提交（超时重试）：返回原来的结果，不重复登记
    again = ok(_import(api, op, book, key=key))
    assert again.body == {"imported": 5, "boxes": 25, "created": [], "as_is": 0, "duplicate": True}
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch") == 7
    # 同一个文件再导入一次：起始箱号与已登记的批次相同，确认了也不能登记
    chk = ok(_import(api, op, book, check=True)).body
    assert [x["code"] for x in chk["problems"]] == ["REPORT_BOX_IMPORT_SAME_START"] * 5
    assert chk["problems"][0]["message"] == (
        "第 2 行：起始箱号 31 与 0832-2600 第 02 批相同，同一张 PI 不能有两批从同一个箱号起"
    )
    assert _import(api, op, book).code == "REPORT_BOX_IMPORT_SAME_START"
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch") == 7


def test_box_import_numbers_not_by_rule_confirm_as_is(w, api, sql):
    """箱号与编号规则不一致（没有接着排、与已有批次或前面的行重复、箱数对不上）：检查时列出来，不确认不导入；
    带检查给的 confirm 按文件原样导入；检查之后情况有变化（这张 PI 又登记了一批）时原来的确认不算，须按新的结果再确认。
    导入后页面接着最大箱号生成，作废照常。"""
    emp = _emp()
    op = w.user(emp, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2640"), op))
    ok(_gen(api, op, "0832-2640", 30))
    book = _xlsx(
        ["0832-2640", D2, "2026-12-03", 10, 41, 50, None],
        ["0832-2640", D2, "2026-12-03", 5, 45, 49, None],
        ["0832-2640", D3, "2026-12-04", 3, 20, 22, None],
        ["0832-2641", D2, "2026-12-04", 9, 1, 10, None],
        ["0832-2641", D2, "2026-12-05", 5, 11, 15, None],
    )
    chk = ok(_import(api, op, book, check=True)).body
    assert chk["problems"] == [] and chk["warning_count"] == 4 and len(chk["confirm"]) == 16
    assert _codes(chk["warnings"]) == [
        ("REPORT_BOX_IMPORT_GAP", {"row": 2, "start": "41", "expected": "31"}),
        ("REPORT_BOX_IMPORT_OVERLAP_ROW", {"row": 3, "range": "45-49", "other": 2, "other_range": "41-50"}),
        ("REPORT_BOX_IMPORT_OVERLAP", {"row": 4, "range": "20-22", "pi": "0832-2640", "batch": "01", "other": "1-30"}),
        ("REPORT_BOX_IMPORT_COUNT", {"row": 5, "qty": 9, "range": "1-10", "n": 10}),
    ]
    assert [x["message"] for x in chk["warnings"]] == [
        "第 2 行：起始箱号 41 没有接着排，按编号规则应为 31",
        "第 3 行：箱号 45-49 与第 2 行（41-50）重复",
        "第 4 行：箱号 20-22 与 0832-2640 第 01 批（1-30）重复",
        "第 5 行：箱数 9 与箱号 1-10 对不上（按箱号为 10 箱）",
    ]

    # 不确认不导入；确认的不是这次检查的结果也不导入
    bad = _import(api, op, book)
    assert bad.status == 400 and bad.code == "REPORT_BOX_IMPORT_CONFIRM" and bad["params"] == {"n": 4}
    assert _import(api, op, book, confirm="0" * 16).code == "REPORT_BOX_IMPORT_CHANGED"
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch") == 1
    # 检查之后这张 PI 又生成了一批（31-32）：原来的确认不算，按新的检查结果再确认
    ok(_gen(api, op, "0832-2640", 2))
    stale = _import(api, op, book, confirm=chk["confirm"])
    assert stale.status == 409 and stale.code == "REPORT_BOX_IMPORT_CHANGED"
    chk2 = ok(_import(api, op, book, check=True)).body
    assert chk2["warnings"][0]["params"] == {"row": 2, "start": "41", "expected": "33"}
    assert chk2["confirm"] not in ("", chk["confirm"])
    r = ok(_import(api, op, book, confirm=chk2["confirm"], name="补录.xlsx"))
    assert r.body == {"imported": 5, "boxes": 32, "created": ["0832-2641"], "as_is": 4, "duplicate": False}
    assert [(b[0], b[3], b[4], b[5]) for b in _batches(sql, "0832-2640")] == [
        (1, 30, 1, 30),
        (2, 2, 31, 32),
        (3, 10, 41, 50),
        (4, 5, 45, 49),
        (5, 3, 20, 22),
    ]
    assert [(b[0], b[3], b[4], b[5]) for b in _batches(sql, "0832-2641")] == [(1, 9, 1, 10), (2, 5, 11, 15)]
    p = sql.one("SELECT max_box_no, batch_count FROM rpt_box_pi WHERE pi_no = '0832-2640'")
    assert (p["max_box_no"], p["batch_count"]) == (50, 5)
    details = [
        x["detail"]
        for x in sql.all(
            "SELECT detail FROM sn_audit WHERE action = 'REPORT_BOX_IMPORT' AND result = 'OK' AND operator = %s "
            "ORDER BY id",
            emp,
        )
    ]
    assert [x.endswith("；箱号与编号规则不一致，按文件原样导入）") for x in details] == [True] * 4 + [False] * 2
    assert details[5].endswith("；新建 PI：0832-2641；其中 4 批的箱号与编号规则不一致，按文件原样导入")

    # 页面接着最大箱号生成；只能作废最新一批，作废后最大箱号按剩下的批次算
    b6 = ok(_gen(api, op, "0832-2640", 1))["batch"]
    assert (b6["batch_no"], b6["start_no"]) == (6, 51)
    ok(api.post(f"{BASE}/0832-2640/batches/{b6['id']}/void", {}, op))
    b5 = sql.one("SELECT id FROM rpt_box_batch WHERE pi_no = '0832-2640' AND batch_no = 5 AND status = 1")
    assert ok(api.post(f"{BASE}/0832-2640/batches/{b5['id']}/void", {}, op))["next_box_no"] == 51
    assert ok(_gen(api, op, "0832-2640", 1))["batch"]["start_no"] == 51


def test_box_import_problems_nothing_imported(w, api, sql):
    """须改的问题有就整个文件不导入：一次列出全部问题和行号（同一种问题的行合成一条）。生产部门名称里的全角、
    半角括号视为相同，登记为系统里的名称。"""
    emp = _emp()
    op = w.user(emp, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2610"), op))
    ok(api.post(f"{BASE}/0832-2610/close", {}, op))
    ok(api.post(BASE, m(pi_no="0832-2612"), op))
    ok(_gen(api, op, "0832-2612", 5))
    sql.exec(
        "INSERT INTO sn_prd_mo(bill_no, seq, org_code, org_name, dept_code, dept_name, synced_at) "
        "VALUES ('BOX-MO-K', 1, 'BOX-O2', '组织二', 'WS05', '包装（一）', NOW())"
    )
    d = "2026-12-01"
    book = _xlsx(
        ["0832-2611", "包装(一)", d, 1, 1, 1, None],
        [None, D2, d, 1, 1, 1, None],
        ["2611", D2, d, 1, 1, 1, None],
        ["0832-2610", D2, d, 1, 1, 1, None],
        ["0832-2610", D2, "2026-12-02", 2, 2, 3, None],
        ["0832-2611", "不存在的部门", d, 1, 2, 2, None],
        ["0832-2611", DLONG, d, 1, 3, 3, None],
        ["0832-2611", D2, "2026-13-01", 1, 4, 4, None],
        ["0832-2611", D2, "1999-12-01", 1, 5, 5, None],
        ["0832-2611", D2, d, 0, 6, 6, None],
        ["0832-2611", D2, d, "1.5", 7, 7, None],
        ["0832-2611", D2, d, 10000, 8, 8, None],
        ["0832-2611", D2, d, None, 9, 9, "x" * 33],
        ["0832-2611", D2, d, 1, "a", 10, None],
        ["0832-2611", D2, d, 1, 11, 0, None],
        ["0832-2611", D2, d, 1, 13, 12, None],
        ["0832-2611", D2, d, 1, 1, 1, None],
        ["0832-2612", D2, d, 5, 1, 5, None],
        ["0832-2611", D2, d, 1, "2535-0014", 14, None],
        ["0832-2611", D2, d, 1, None, None, None],
    )
    chk = ok(_import(api, op, book, check=True)).body
    big = {"max": 999_999_999}
    assert _codes(chk["problems"]) == [
        ("REPORT_BOX_IMPORT_BLANK", {"row": 3, "column": "订单PI"}),
        ("REPORT_BOX_IMPORT_PI", {"row": 4, "value": "2611", "customer": "0832"}),
        ("REPORT_BOX_IMPORT_CLOSED", {"row": "5～6", "pi": "0832-2610"}),
        ("REPORT_BOX_IMPORT_SITE", {"row": 7, "value": "不存在的部门"}),
        ("REPORT_BOX_IMPORT_DEPT_LONG", {"row": 8, "value": DLONG, "max": 16}),
        ("REPORT_BOX_IMPORT_DATE", {"row": 9, "value": "2026-13-01"}),
        ("REPORT_BOX_IMPORT_DATE", {"row": 10, "value": "1999-12-01"}),
        ("REPORT_BOX_IMPORT_QTY", {"row": 11, "value": "0", "max": 9999}),
        ("REPORT_BOX_IMPORT_QTY", {"row": 12, "value": "1.5", "max": 9999}),
        ("REPORT_BOX_IMPORT_QTY", {"row": 13, "value": "10000", "max": 9999}),
        ("REPORT_BOX_IMPORT_BLANK", {"row": 14, "column": "箱数"}),
        ("REPORT_BOX_IMPORT_WHO", {"row": 14, "value": "x" * 33, "emp": 32, "name": 64}),
        ("REPORT_BOX_IMPORT_NO", {"row": 15, "column": "起始箱号", "value": "a", **big}),
        ("REPORT_BOX_IMPORT_NO", {"row": 16, "column": "结束箱号", "value": "0", **big}),
        ("REPORT_BOX_IMPORT_ORDER", {"row": 17, "start": "13", "end": "12"}),
        ("REPORT_BOX_IMPORT_SAME_START_ROW", {"row": 18, "start": "1", "other": 2}),
        ("REPORT_BOX_IMPORT_SAME_START", {"row": 19, "start": "1", "pi": "0832-2612", "batch": "01"}),
        ("REPORT_BOX_IMPORT_NO", {"row": 20, "column": "起始箱号", "value": "2535-0014", **big}),
        ("REPORT_BOX_IMPORT_BLANK", {"row": 21, "column": "起始箱号"}),
        ("REPORT_BOX_IMPORT_BLANK", {"row": 21, "column": "结束箱号"}),
    ]
    assert (chk["problem_count"], chk["warnings"]) == (20, [])
    assert [chk["problems"][i]["message"] for i in (2, 14, 15)] == [
        "第 5～6 行：订单 PI 0832-2610 已结单，不能追加；如需追加请先在页面上恢复进行中",
        "第 17 行：起始箱号 13 大于结束箱号 12",
        "第 18 行：起始箱号 1 与第 2 行相同，同一张 PI 不能有两批从同一个箱号起",
    ]
    bad = _import(api, op, book)
    assert bad.status == 400 and bad.code == "REPORT_BOX_IMPORT_BLANK"
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch") == 1 and sql.count("SELECT COUNT(*) FROM rpt_box_pi") == 2
    fails = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_BOX_IMPORT' AND result = 'FAIL' AND operator = %s"
    assert sql.count(fails, emp) == 1

    # 改好后（只留第 2 行）可以导入：括号不分全角、半角，登记为系统里的名称
    r = ok(_import(api, op, _xlsx(["0832-2611", "包装(一)", d, 1, 1, 1, None])))
    assert r["created"] == ["0832-2611"] and _batches(sql, "0832-2611")[0][1] == "包装（一）"
    # 恢复进行中以后可以追加
    ok(api.post(f"{BASE}/0832-2610/reopen", {}, op))
    assert ok(_import(api, op, _xlsx(["0832-2610", D2, d, 3, 1, 3, None])))["imported"] == 1


def test_box_import_customer_scope_and_pi_label(w, api, sql, rule_env):
    """按客户连续编号时按客户的最大箱号往下推核对（跨 PI），与别的 PI 的箱号重复也列出来；箱号带 PI 前缀显示时，
    提示里的箱号也带前缀。"""
    rule_env(scope="customer", label="pi")
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2620"), op))
    ok(_gen(api, op, "0832-2620", 10))
    book = _xlsx(["0832-2621", D2, "2026-12-01", 5, 11, 15, None], ["0832-2620", D2, "2026-12-01", 3, 16, 18, None])
    chk = ok(_import(api, op, book, check=True)).body
    assert (chk["problems"], chk["warnings"]) == ([], [])
    ok(_import(api, op, book))
    assert [(b[4], b[5]) for b in _batches(sql, "0832-2621")] == [(11, 15)]
    assert [(b[4], b[5]) for b in _batches(sql, "0832-2620")] == [(1, 10), (16, 18)]

    book = _xlsx(
        ["0832-2622", D2, "2026-12-01", 3, "2622-0005", "2622-0007", None],
        ["0832-2622", D2, "2026-12-01", 2, 30, 31, None],
    )
    chk = ok(_import(api, op, book, check=True)).body
    assert _codes(chk["warnings"]) == [
        (
            "REPORT_BOX_IMPORT_OVERLAP",
            {
                "row": 2,
                "range": "2622-0005~2622-0007",
                "pi": "0832-2620",
                "batch": "01",
                "other": "2620-0001~2620-0010",
            },
        ),
        ("REPORT_BOX_IMPORT_GAP", {"row": 3, "start": "2622-0030", "expected": "2622-0019"}),
    ]
    assert ok(_gen(api, op, "0832-2621", 1))["batch"]["start_no"] == 19


def test_box_import_concurrent_with_page_and_resubmit(app_client, w, api, sql):
    """同一个文件同时提交多次（同一幂等键）只登记一次；导入与页面同时登记：导入先锁 PI 再核对，要么导入在先
    （页面接着文件的最大箱号排），要么页面在先（导入因起始箱号相同不导入），号段都不重、不跳。"""
    from app.core.exceptions import BizError
    from app.modules.report.services import box0832, box0832_import

    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2630"), op))
    ok(api.post(BASE, m(pi_no="0832-2632"), op))
    cu = CurrentUser(None, "box-test", "并发", "operator", None, "PAGE", None)
    rows, nxt = [], {"0832-2630": 1, "0832-2631": 1}
    for i in range(20):
        pi, qty = ("0832-2630", "0832-2631")[i % 2], i % 5 + 1
        rows.append([pi, D2, "2026-12-05", qty, nxt[pi], nxt[pi] + qty - 1, None])
        nxt[pi] += qty
    errors: list[BaseException] = []
    results: list[dict] = []

    def imp(content: bytes, key: str) -> None:
        try:
            results.append(box0832_import.import_rows(cu, content, "并发.xlsx", key))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    def page(pi: str, i: int) -> None:
        try:
            box0832.generate(cu, pi, m(site_code=D3, fill_date="2026-12-06", qty="2", idem_key=f"p-{pi}-{i}"))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    def run(threads: list[threading.Thread]) -> None:
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    book, key = _xlsx(*rows), uid("imp")
    run(
        [threading.Thread(target=imp, args=(book, key)) for _ in range(3)]
        + [threading.Thread(target=page, args=("0832-2632", i)) for i in range(6)]
    )
    assert errors == []
    assert sorted(r["duplicate"] for r in results) == [False, True, True]
    assert {(r["imported"], r["boxes"]) for r in results} == {(20, sum(i % 5 + 1 for i in range(20)))}
    assert sql.count("SELECT COUNT(*) FROM rpt_box_batch WHERE idem_key LIKE %s", key + "-%") == 20
    assert [len(_contiguous(sql, pi)) for pi in ("0832-2630", "0832-2631", "0832-2632")] == [10, 10, 6]

    # 同一张 PI：导入接着排的 5 行，同时页面生成 3 批
    n0 = nxt["0832-2630"]
    more = _xlsx(*[["0832-2630", D2, "2026-12-07", 2, n0 + 2 * i, n0 + 2 * i + 1, None] for i in range(5)])
    errors.clear()
    results.clear()
    run(
        [threading.Thread(target=imp, args=(more, uid("imp")))]
        + [threading.Thread(target=page, args=("0832-2630", 100 + i)) for i in range(3)]
    )
    if errors:
        assert results == [] and len(errors) == 1 and isinstance(errors[0], BizError)
        assert errors[0].code == "REPORT_BOX_IMPORT_SAME_START"
    else:
        assert [r["imported"] for r in results] == [5]
    assert len(_contiguous(sql, "0832-2630")) == 10 + 3 + (0 if errors else 5)
