"""登记管理 · 0832托号登记（模块 report，2026-12-17 复制 0832箱号登记）：客户 0832 的多订单 PI 托号台账。

用例照 tests/test_report_box0832.py 复制（不含示例数据，托号登记不带）：
- 每张 PI 的托号各自从 1 起、只在本 PI 内连续：新批次起始 = 本 PI 当前最大托号 + 1；
- 托数 1～9999 的整数；生产部门从下拉选（「组织管理 → 生产部门」的部门名称）；
  操作人取登录账户（不收页面传的）；填写时间早于上一批时提示但允许（补录）；
- 幂等键：重复提交返回原批次；只能作废最新一批（号段回收）；已结单的 PI 只读；有有效批次的 PI 不能删；
- 所有页面账户都可用（不按授权组织过滤），每步留操作痕迹；同一 PI 并发生成不撞号、不跳号；
- 托号与箱号互不关联：同一张 PI 在两边各自编号，编号规则配置（SN_PLT0832_* / SN_BOX0832_*）互不影响。
"""

from __future__ import annotations

import threading

import pytest
from conftest import m, ok, q, raw_conn, uid, xlsx_rows

from app.core.security import CurrentUser

BASE = "/api/report/pallet"
#: 0832托号登记（托号与它互不关联）
BOX = "/api/report/box0832"


#: 生产部门（订单快照里的生产车间，「组织管理 → 生产部门」）：(生产组织, 组织名称, 部门编码, 部门名称)
D2, D3, DA, DS = "二厂", "三厂", "A栋5楼", "深汕"
#: 名称超过 16 个字的部门（批次表 site_code 列为 VARCHAR(16)，不能登记）
DLONG = "越南二厂成品包装车间第一班组夜班生产线"
DEPTS = (
    ("PLT-O1", "组织一", "WS-A5", DA),
    ("PLT-O1", "组织一", "WS-SS", DS),
    ("PLT-O2", "组织二", "WS02", D2),
    ("PLT-O2", "组织二", "WS03", D3),
    ("PLT-O2", "组织二", "WS99", DLONG),
    # 同名部门在另一个生产组织下（下拉只列一次，导出的部门编码两个都列）
    ("PLT-O3", "", "WS-A5B", DA),
)


@pytest.fixture(autouse=True)
def _clean_plt(app_client, _fresh_sn):
    """0832托号登记的表不在每个用例前清空的 SN 表里：PI 编号只有 4 位，本文件的用例各自从空表开始。
    订单快照（每个用例前已清空）写入上面的生产部门；另写一行没有部门的物料行（不进下拉）。"""
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_plt_batch")
        cur.execute("DELETE FROM rpt_plt_pi")
        for i, (org, org_name, code, name) in enumerate(DEPTS + (("PLT-O1", "组织一", "", ""),), 1):
            cur.execute(
                "INSERT INTO sn_prd_mo(bill_no, seq, org_code, org_name, dept_code, dept_name, synced_at) "
                "VALUES (%s, 1, %s, %s, %s, %s, NOW())",
                (f"PLT-MO-{i}", org, org_name, code, name),
            )
    yield
    # 本文件与 0832箱号登记的用例用同样的 PI 编号：用完把托号登记的操作痕迹清掉，不混进箱号用例按 PI 查的痕迹
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM sn_audit WHERE action LIKE 'REPORT\\_PLT\\_%%'")


def _emp() -> str:
    return "B" + uid("").replace("-", "")[:10]


def _gen(api, tok, pi, qty, site=D2, fill="2026-12-02", key=None):
    body = m(site_code=site, fill_date=fill, qty=qty, idem_key=uid("k") if key is None else key)
    return api.post(f"{BASE}/{pi}/batches", body, tok)


def test_plt_numbers_per_pi_any_account_with_trace(w, api, sql):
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
    assert api.post(BASE, m(pi_no="2534"), op_a).code == "REPORT_PLT_PI_FORMAT"
    assert api.post(BASE, m(pi_no="0832-25345"), op_a).code == "REPORT_PLT_PI_FORMAT"
    assert api.post(BASE, m(pi_no="0833-2534"), op_a).code == "REPORT_PLT_PI_FORMAT"
    p1 = ok(api.post(BASE, m(pi_no=" 0832-2534 "), op_a))
    assert p1["pi_no"] == "0832-2534" and p1["status"] == "open" and p1["next_pallet_no"] == 1
    assert api.post(BASE, m(pi_no="0832-2534"), aud_b).code == "REPORT_PLT_PI_EXISTS"
    ok(api.post(BASE, m(pi_no="0832-2535"), aud_b))
    assert ok(api.get(BASE, op_a))["next_pi"] == "0832-2536"

    # 2534：30 → 31-95 → 96-130（别的组织的审计员也能登记）
    r1 = ok(_gen(api, op_a, "0832-2534", 30))
    assert (r1["batch"]["batch_no"], r1["batch"]["start_no"], r1["batch"]["end_no"]) == (1, 1, 30)
    assert r1["duplicate"] is False and r1["earlier_than"] is None and r1["pi"]["max_pallet_no"] == 30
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
    assert ov["stats"] == {"orders": 2, "open": 2, "batches": 4, "pallets": 170}

    # 痕迹：新建、生成都记，起止托号、托数、PI
    acts = sql.all(
        "SELECT action, pi_no, start_sn, end_sn, qty FROM sn_audit WHERE pi_no = '0832-2534' AND result = 'OK' "
        "AND action LIKE 'REPORT\\_PLT\\_%%' "
        "ORDER BY id"
    )
    assert [(x["action"], x["start_sn"], x["end_sn"], x["qty"]) for x in acts] == [
        ("REPORT_PLT_PI_CREATE", None, None, None),
        ("REPORT_PLT_GENERATE", "1", "30", 30),
        ("REPORT_PLT_GENERATE", "31", "95", 65),
        ("REPORT_PLT_GENERATE", "96", "130", 35),
    ]


def test_plt_input_checks(w, api, sql):
    emp_no = _emp()
    op = w.user(emp_no, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2536"), op))
    for qty in (0, -1, "1.5", "", None, "abc", 10000):
        assert _gen(api, op, "0832-2536", qty).code == "REPORT_PLT_QTY", qty
    # 页面传来的操作人不收：批次的操作人只认登录账户
    body = m(site_code=DS, fill_date="2026-12-02", qty=9999, op_name="冒名", idem_key=uid("k"))
    got = ok(api.post(f"{BASE}/0832-2536/batches", body, op))["batch"]
    assert got["end_no"] == 9999 and (got["created_by"], got["created_name"]) == (emp_no, emp_no)
    assert _gen(api, op, "0832-2536", 1, site="ZZ").code == "REPORT_PLT_SITE"
    # 不在部门里的值（如原厂区编码）、空、名称超长的部门都不能登记
    assert _gen(api, op, "0832-2536", 1, site="X2-VN").code == "REPORT_PLT_SITE"
    assert _gen(api, op, "0832-2536", 1, site="").code == "REPORT_PLT_SITE"
    assert _gen(api, op, "0832-2536", 1, site=DLONG).code == "REPORT_PLT_DEPT_LONG"
    assert _gen(api, op, "0832-2536", 1, fill="2026-13-01").code == "REPORT_PLT_DATE"
    assert _gen(api, op, "0832-2536", 1, fill="").code == "REPORT_PLT_DATE"
    assert _gen(api, op, "0832-2536", 1, key="").code == "VALIDATION"
    assert _gen(api, op, "0832-9999", 1).code == "REPORT_PLT_PI_NOT_FOUND"
    assert api.get(f"{BASE}/0832-9999", op).code == "REPORT_PLT_PI_NOT_FOUND"
    # 被拒绝的都没生成；失败也留痕
    assert sql.count("SELECT COUNT(*) FROM rpt_plt_batch WHERE pi_no = '0832-2536'") == 1
    fails = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_PLT_GENERATE' AND result = 'FAIL' AND operator = %s"
    assert sql.count(fails, emp_no) == 15


def test_plt_idempotent_resubmit(w, api, sql):
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2537"), op))
    key = uid("idem")
    first = ok(_gen(api, op, "0832-2537", 10, key=key))
    again = ok(_gen(api, op, "0832-2537", 99, key=key))
    assert again["duplicate"] is True and again["batch"]["id"] == first["batch"]["id"]
    assert again["batch"]["qty"] == 10 and again["pi"]["max_pallet_no"] == 10
    assert sql.count("SELECT COUNT(*) FROM rpt_plt_batch WHERE pi_no = '0832-2537'") == 1
    # 同一个幂等键用到别的 PI：拒绝
    ok(api.post(BASE, m(pi_no="0832-2538"), op))
    assert _gen(api, op, "0832-2538", 10, key=key).code == "VALIDATION"


def test_plt_void_last_only_and_reuse_range(w, api, sql):
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2540"), op))
    b1 = ok(_gen(api, op, "0832-2540", 10))["batch"]
    b2 = ok(_gen(api, op, "0832-2540", 20))["batch"]
    # 只能作废最新一批
    bad = api.post(f"{BASE}/0832-2540/batches/{b1['id']}/void", {}, op)
    assert bad.status == 409 and bad.code == "REPORT_PLT_VOID_NOT_LAST"
    v = ok(api.post(f"{BASE}/0832-2540/batches/{b2['id']}/void", {}, op))
    assert v["next_pallet_no"] == 11 and v["pi"]["batch_count"] == 1
    assert api.post(f"{BASE}/0832-2540/batches/{b2['id']}/void", {}, op).code == "REPORT_PLT_BATCH_NOT_FOUND"
    # 号段回收：下一批沿用第 2 批的批次序号与起始托号
    b3 = ok(_gen(api, op, "0832-2540", 5))["batch"]
    assert (b3["batch_no"], b3["start_no"], b3["end_no"]) == (2, 11, 15)
    d = ok(api.get(f"{BASE}/0832-2540", op))
    assert [x["id"] for x in d["items"]] == [b1["id"], b3["id"]]
    assert [(x["id"], x["status"], x["start_no"]) for x in d["voided"]] == [(b2["id"], "voided", 11)]
    assert d["voided"][0]["voided_by"] and d["voided"][0]["voided_at"]
    row = sql.one("SELECT live_batch, live_start FROM rpt_plt_batch WHERE id = %s", b2["id"])
    assert row == {"live_batch": None, "live_start": None}
    a = sql.one(
        "SELECT start_sn, end_sn, qty FROM sn_audit WHERE action = 'REPORT_PLT_VOID' AND result = 'OK' AND pi_no = %s "
        "ORDER BY id DESC LIMIT 1",
        "0832-2540",
    )
    assert (a["start_sn"], a["end_sn"], a["qty"]) == ("11", "30", 20)
    # 作废到空：下一批从 1 起
    ok(api.post(f"{BASE}/0832-2540/batches/{b3['id']}/void", {}, op))
    ok(api.post(f"{BASE}/0832-2540/batches/{b1['id']}/void", {}, op))
    assert ok(api.get(f"{BASE}/0832-2540", op))["pi"]["next_pallet_no"] == 1
    b4 = ok(_gen(api, op, "0832-2540", 3))["batch"]
    assert (b4["batch_no"], b4["start_no"], b4["end_no"]) == (1, 1, 3)


def test_plt_close_reopen_delete(w, api, sql):
    emp_no = _emp()
    op = w.user(emp_no, "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2541"), op))
    b = ok(_gen(api, op, "0832-2541", 8))["batch"]
    c = ok(api.post(f"{BASE}/0832-2541/close", {}, op))
    assert c["status"] == "closed"
    # 已结单：不能追加、作废、删除（还有有效批次）
    assert _gen(api, op, "0832-2541", 1).code == "REPORT_PLT_PI_CLOSED"
    assert api.post(f"{BASE}/0832-2541/batches/{b['id']}/void", {}, op).code == "REPORT_PLT_PI_CLOSED"
    bad = api.post(f"{BASE}/0832-2541/delete", {}, op)
    assert bad.code == "REPORT_PLT_PI_HAS_BATCHES" and "1" in str(bad)
    # 重复结单不再记痕迹
    ok(api.post(f"{BASE}/0832-2541/close", {}, op))
    closes = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_PLT_PI_CLOSE' AND result = 'OK' AND operator = %s"
    assert sql.count(closes, emp_no) == 1
    # 恢复进行中后接着编号
    assert ok(api.post(f"{BASE}/0832-2541/reopen", {}, op))["status"] == "open"
    assert ok(_gen(api, op, "0832-2541", 2))["batch"]["start_no"] == 9
    st = sql.one(
        "SELECT before_status, after_status FROM sn_audit WHERE action = 'REPORT_PLT_PI_REOPEN' AND operator = %s",
        emp_no,
    )
    assert (st["before_status"], st["after_status"]) == ("已结单", "进行中")
    # 全部作废后可删除（已作废的批次一并删掉）
    d = ok(api.get(f"{BASE}/0832-2541", op))
    for x in reversed(d["items"]):
        ok(api.post(f"{BASE}/0832-2541/batches/{x['id']}/void", {}, op))
    gone = ok(api.post(f"{BASE}/0832-2541/delete", {}, op))
    assert gone["voided_removed"] == 2
    assert sql.count("SELECT COUNT(*) FROM rpt_plt_batch WHERE pi_no = '0832-2541'") == 0
    assert api.get(f"{BASE}/0832-2541", op).code == "REPORT_PLT_PI_NOT_FOUND"
    deletes = "SELECT COUNT(*) FROM sn_audit WHERE action = 'REPORT_PLT_PI_DELETE' AND result = 'OK' AND operator = %s"
    assert sql.count(deletes, emp_no) == 1
    # 删了可以用同一编号重建，托号从 1 开始
    ok(api.post(BASE, m(pi_no="0832-2541"), op))
    assert ok(_gen(api, op, "0832-2541", 1))["batch"]["start_no"] == 1


def test_plt_export(w, api):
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
        "托数",
        "累计托号",
        "起始托号",
        "结束托号",
        "托号范围",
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
    assert api.get(f"{BASE}/export" + q(pi_no="0832-0001"), aud).code == "REPORT_PLT_PI_NOT_FOUND"
    # 按生产部门导出：只出这个部门的批次，累计托号仍按本 PI 全部有效批次累计（与台账相同）
    ok(_gen(api, aud, "0832-2542", 12, site=DS))
    ss = xlsx_rows(api.client.get(f"{BASE}/export" + q(site_code=DS), headers=head).content)
    assert [(r[0], r[3], r[4], r[6], r[7], r[10]) for r in ss[1:]] == [
        ("0832-2542", "WS-SS", DS, 12, 42, "31-42"),
        ("0832-2543", "WS-SS", DS, 7, 7, "1-7"),
    ]
    one_ss = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2542", site_code=DS), headers=head).content)
    assert [r[10] for r in one_ss[1:]] == ["31-42"]
    assert api.get(f"{BASE}/export" + q(site_code="ZZ"), aud).code == "REPORT_PLT_SITE"


def test_plt_concurrent_generate_same_pi_no_overlap(app_client, w, api, sql):
    """同一 PI 多人同时生成：按 PI 行锁串行，号段首尾相接、不重叠、不跳号；不同 PI 互不影响。"""
    from app.modules.report.services import pallet

    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    ok(api.post(BASE, m(pi_no="0832-2550"), op))
    ok(api.post(BASE, m(pi_no="0832-2551"), op))
    cu = CurrentUser(None, "plt-test", "并发", "operator", None, "PAGE", None)
    errors: list[BaseException] = []

    def run(pi: str, i: int) -> None:
        try:
            body = m(site_code=D2, fill_date="2026-12-05", qty=str(i % 7 + 1), idem_key=f"c-{pi}-{i}")
            pallet.generate(cu, pi, body)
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
            "SELECT batch_no, qty, start_no, end_no FROM rpt_plt_batch WHERE pi_no = %s ORDER BY batch_no", pi
        )
        assert [r["batch_no"] for r in rows] == list(range(1, 13))
        nxt = 1
        for r in rows:
            assert r["start_no"] == nxt and r["end_no"] == nxt + r["qty"] - 1
            nxt = r["end_no"] + 1
        assert sql.scalar("SELECT max_pallet_no FROM rpt_plt_pi WHERE pi_no = %s", pi) == nxt - 1
        assert sum(r["qty"] for r in rows) == sum(i % 7 + 1 for i in range(12))


# ---------------------------------------------------------------------- 编号规则（2026-12-16 抽出、可配置）

RULE_KEYS = (
    "SN_PLT0832_SCOPE",
    "SN_PLT0832_START_NO",
    "SN_PLT0832_QTY_MAX",
    "SN_PLT0832_LABEL",
    "SN_PLT0832_LABEL_WIDTH",
)


@pytest.fixture
def rule_env(monkeypatch):
    """改编号规则配置（只在本用例内）：先清掉全部配置项，回到默认值。"""
    for k in RULE_KEYS:
        monkeypatch.setenv(k, "")

    def put(**kv: str) -> None:
        for k, v in kv.items():
            monkeypatch.setenv(f"SN_PLT0832_{k.upper()}", v)

    return put


def test_pallet_rule_defaults_same_as_box(rule_env):
    """不配置时与 0832箱号登记的默认相同：按 PI 独立、从 1 起、上一批结束 + 1、托数 1～9999 的整数、只显示数字。"""
    from app.modules.report.services import pallet_rule

    r = pallet_rule.rule()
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
    p = pallet_rule.PalletRule(label="pi")
    assert (p.label_of("0832-2534", 30), p.range_label("0832-2534", 1, 30)) == ("2534-0030", "2534-0001~2534-0030")
    assert pallet_rule.PalletRule(label="pi", width=2).label_of("0832-2534", 123) == "2534-123", "超出位数不截断"
    # 起始托号：还没有批次时从它起，之后接着最大托号
    s = pallet_rule.PalletRule(start_no=1001)
    assert (s.range_for(0, 5), s.range_for(1005, 2)) == ((1001, 1005), (1006, 1007))


def test_pallet_rule_bad_config_refuses(rule_env):
    from app.modules.report.services import pallet_rule

    rule_env(scope="team", start_no="0", qty_max="1.5", label="x", label_width="9")
    r, problems = pallet_rule.load()
    assert r == pallet_rule.PalletRule() and len(problems) == 5, problems
    with pytest.raises(RuntimeError, match="SN_PLT0832_SCOPE=team"):
        pallet_rule.check()
    rule_env(scope="CUSTOMER", start_no="", qty_max="", label="", label_width="")
    assert pallet_rule.rule().scope == "customer", "大小写不论"


def test_pallet_rule_start_qty_label_configured(w, api, sql, rule_env):
    rule_env(start_no="1001", qty_max="50", label="pi", label_width="5")
    emp_no = _emp()
    op = w.user(emp_no, "operator", w.org(uid("O")[:10]))
    ov = ok(api.get(BASE, op))
    assert ov["rule"] == {"scope": "pi", "start_no": 1001, "qty_max": 50, "label": "pi", "width": 5}
    assert ov["qty_max"] == 50
    ok(api.post(BASE, m(pi_no="0832-2560"), op))
    assert _gen(api, op, "0832-2560", 51).code == "REPORT_PLT_QTY"
    b1 = ok(_gen(api, op, "0832-2560", 30))
    assert (b1["batch"]["start_no"], b1["batch"]["end_no"]) == (1001, 1030)
    assert b1["batch"]["range_label"] == "2560-01001~2560-01030" and b1["pi"]["next_label"] == "2560-01031"
    b2 = ok(_gen(api, op, "0832-2560", 20))["batch"]
    assert (b2["start_no"], b2["end_no"], b2["cum"]) == (1031, 1050, None)
    d = ok(api.get(f"{BASE}/0832-2560", op))
    assert [x["cum"] for x in d["items"]] == [30, 50], "累计托数 = 本 PI 托数合计，不是最大托号"
    assert (d["pi"]["total"], d["pi"]["max_pallet_no"], d["pi"]["next_pallet_no"]) == (50, 1050, 1051)
    a = sql.one(
        "SELECT start_sn, end_sn FROM sn_audit WHERE action = 'REPORT_PLT_GENERATE' AND result = 'OK' AND pi_no = %s "
        "ORDER BY id LIMIT 1",
        "0832-2560",
    )
    assert (a["start_sn"], a["end_sn"]) == ("2560-01001", "2560-01030"), "操作痕迹记显示的托号"
    head = {"Authorization": f"Bearer {op}"}
    rows = xlsx_rows(api.client.get(f"{BASE}/export" + q(pi_no="0832-2560"), headers=head).content)
    assert [r[6:11] for r in rows[1:]] == [
        [30, 30, "2560-01001", "2560-01030", "2560-01001~2560-01030"],
        [20, 50, "2560-01031", "2560-01050", "2560-01031~2560-01050"],
    ]
    # 改回只显示数字：已生成的号段不重排，只是显示变了
    rule_env(label="")
    assert ok(api.get(f"{BASE}/0832-2560", op))["items"][0]["range_label"] == "1001-1030"


def test_pallet_rule_customer_scope(w, api, rule_env):
    """按客户连续编号：跨 PI 顺延；只能作废客户的最新一批；改回按 PI 后各 PI 接着自己的最大托号。"""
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
    assert {p["pi_no"]: (p["next_pallet_no"], p["total"]) for p in ov["items"]} == {
        "0832-2570": (81, 40),
        "0832-2571": (81, 40),
    }
    # 2571 的批次是它自己的最新一批，但不是客户的最新一批
    bad = api.post(f"{BASE}/0832-2571/batches/{b1['id']}/void", {}, op)
    assert bad.status == 409 and bad.code == "REPORT_PLT_VOID_NOT_LAST_CUSTOMER"
    assert bad["params"] == {"pi": "0832-2570", "batch": "02"}
    v = ok(api.post(f"{BASE}/0832-2570/batches/{a2['id']}/void", {}, op))
    assert v["next_pallet_no"] == 71
    assert ok(_gen(api, op, "0832-2571", 5))["batch"]["start_no"] == 71
    # 改回按 PI 独立：各 PI 接着自己的最大托号，已生成的不重排
    rule_env(scope="")
    assert ok(_gen(api, op, "0832-2570", 1))["batch"]["start_no"] == 31
    assert ok(_gen(api, op, "0832-2571", 1))["batch"]["start_no"] == 76


def test_plt_customer_scope_concurrent_no_overlap(app_client, w, api, sql, rule_env):
    """按客户连续编号时多 PI 同时生成：整个客户串行，号段首尾相接、不重叠、不跳号。"""
    from app.modules.report.services import pallet

    rule_env(scope="customer")
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    pis = ("0832-2580", "0832-2581", "0832-2582")
    for pi in pis:
        ok(api.post(BASE, m(pi_no=pi), op))
    cu = CurrentUser(None, "plt-test", "并发", "operator", None, "PAGE", None)
    errors: list[BaseException] = []

    def run(pi: str, i: int) -> None:
        try:
            pallet.generate(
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
    rows = sql.all("SELECT start_no, end_no FROM rpt_plt_batch WHERE pi_no IN (%s, %s, %s) ORDER BY start_no", *pis)
    nxt = 1
    for r in rows:
        assert r["start_no"] == nxt
        nxt = r["end_no"] + 1
    assert len(rows) == 24


# ---------------------------------------------------------------------- 托号与箱号互不关联（2026-12-17）


def test_plt_independent_of_box(w, api, sql, rule_env, monkeypatch):
    """同一张 PI 在 0832箱号登记、0832托号登记各自建、各自编号；作废、删除互不影响；
    箱号的编号规则配置不影响托号（反之亦然）；托号登记没有示例数据接口。"""
    for k in ("SN_BOX0832_SCOPE", "SN_BOX0832_START_NO", "SN_BOX0832_QTY_MAX", "SN_BOX0832_LABEL"):
        monkeypatch.setenv(k, "")
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_box_batch WHERE pi_no = '0832-2590'")
        cur.execute("DELETE FROM rpt_box_pi WHERE pi_no = '0832-2590'")
    op = w.user(_emp(), "operator", w.org(uid("O")[:10]))
    start = sql.scalar("SELECT COALESCE(MAX(id), 0) FROM sn_audit")
    ok(api.post(BASE, m(pi_no="0832-2590"), op))
    assert api.get(f"{BOX}/0832-2590", op).code == "REPORT_BOX_PI_NOT_FOUND", "建托号 PI 不建箱号 PI"
    ok(api.post(BOX, m(pi_no="0832-2590"), op))
    box = m(site_code=D2, fill_date="2026-12-02", qty=100, idem_key=uid("k"))
    assert ok(api.post(f"{BOX}/0832-2590/batches", box, op))["batch"]["end_no"] == 100
    p1 = ok(_gen(api, op, "0832-2590", 4))["batch"]
    assert (p1["start_no"], p1["end_no"]) == (1, 4), "托号不接着箱号编"
    # 箱号的配置改了，托号不受影响
    monkeypatch.setenv("SN_BOX0832_START_NO", "5001")
    monkeypatch.setenv("SN_BOX0832_LABEL", "pi")
    p2 = ok(_gen(api, op, "0832-2590", 2))["batch"]
    assert (p2["start_no"], p2["range_label"]) == (5, "5-6")
    assert ok(api.get(f"{BOX}/0832-2590", op))["items"][0]["range_label"] == "2590-0001~2590-0100"
    # 托号的配置改了，箱号不受影响
    monkeypatch.setenv("SN_BOX0832_START_NO", "")
    monkeypatch.setenv("SN_BOX0832_LABEL", "")
    rule_env(label="pi")
    assert [x["range_label"] for x in ok(api.get(f"{BASE}/0832-2590", op))["items"]] == [
        "2590-0001~2590-0004",
        "2590-0005~2590-0006",
    ]
    assert ok(api.get(f"{BOX}/0832-2590", op))["items"][0]["range_label"] == "1-100"
    # 作废托号不动箱号
    ok(api.post(f"{BASE}/0832-2590/batches/{p2['id']}/void", {}, op))
    assert ok(api.get(f"{BOX}/0832-2590", op))["pi"]["max_box_no"] == 100
    assert sql.scalar("SELECT max_pallet_no FROM rpt_plt_pi WHERE pi_no = '0832-2590'") == 4
    # 痕迹各记各的
    acts = sql.all(
        "SELECT action FROM sn_audit WHERE pi_no = '0832-2590' AND result = 'OK' AND id > %s ORDER BY id", start
    )
    assert [a["action"] for a in acts] == [
        "REPORT_PLT_PI_CREATE",
        "REPORT_BOX_PI_CREATE",
        "REPORT_BOX_GENERATE",
        "REPORT_PLT_GENERATE",
        "REPORT_PLT_GENERATE",
        "REPORT_PLT_VOID",
    ]
    # 托号登记不带示例数据
    assert api.post(f"{BASE}/demo", {}, op).status in (404, 405)
    with raw_conn() as c, c.cursor() as cur:
        cur.execute("DELETE FROM rpt_box_batch WHERE pi_no = '0832-2590'")
        cur.execute("DELETE FROM rpt_box_pi WHERE pi_no = '0832-2590'")
