"""SN 查询列表不带 PI、单据、SN、流水范围时按 PI 区间取页（query._pi_window）：与整池排序逐行相同。

进页不带条件时原来要对整个号池按 PI + 附件项次表达式排序（300 万行约 5 秒）；改为按 PI 索引逐张数出本页落在哪几张 PI，
只对这几张排序。这里逐页、带各种不走索引的条件、换不同账户，与原来的整池排序（PI_WINDOW_MAX = 0 时的回退路径）比较。
"""

from __future__ import annotations

import pytest
from conftest import emp, ok, q, uid

from app.modules.sn.services import query


def _pages(api, token: str, size: int, **filters) -> tuple[list[list[str]], int]:
    out, total, page = [], None, 1
    while True:
        r = ok(api.get("/api/sn" + q(page=page, page_size=size, **filters), token))
        total = r["total"] if total is None else total
        if not r["items"]:
            break
        out.append([i["sn"] for i in r["items"]])
        page += 1
    return out, total


@pytest.fixture
def pool(w):
    a, b = w.org(uid("O")[:10]), w.org(uid("O")[:10])
    pis = []
    # 枚数参差（有一张只有 1 枚），两个组织，部分分配：一页会跨几张 PI，也会落在一张 PI 中间
    for org, qty in ((a, 7), (b, 3), (a, 12), (b, 1), (a, 9), (b, 5)):
        pi = uid("PI")
        w.order(uid("MO"), org, "C1", pi, ("M1", qty))
        ok(w.bind_pi(pi, w.rule("RW" + uid("")[:6].upper(), pi=pi)))
        w.generate(pi)
        pis.append(pi)
    for pi in pis[::2]:
        w.allocate(pi)
    return a, b, pis


def test_window_matches_full_sort(w, api, pool, monkeypatch):
    a, b, _pis = pool
    op = w.user(emp("F"), "operator", a)
    # b 的号都待分配：授权范围按所在单据的组织（单据台账子查询）
    op_b = w.user(emp("F"), "auditor", b)
    used = []
    real = query._pi_window

    def spy(*args, **kw):
        got = real(*args, **kw)
        used.append(got is not None)
        return got

    monkeypatch.setattr(query, "_pi_window", spy)
    cases = [
        (w.admin, 4, {}),
        (w.admin, 5, {}),
        (w.admin, 50, {}),
        (w.admin, 3, {"status": "PENDING_ALLOC"}),
        (w.admin, 4, {"status": "ALLOCATED"}),
        (w.admin, 4, {"factory_code": a}),
        (w.admin, 2, {"customer_code": "C1"}),
        (op, 4, {}),
        (op, 3, {"status": "ALLOCATED"}),
        (op_b, 2, {}),
        (op_b, 2, {"status": "PENDING_ALLOC"}),
    ]
    for token, size, f in cases:
        used.clear()
        fast = _pages(api, token, size, **f)
        assert any(used), f
        monkeypatch.setattr(query, "PI_WINDOW_MAX", 0)
        slow = _pages(api, token, size, **f)
        monkeypatch.setattr(query, "PI_WINDOW_MAX", 200)
        assert fast == slow, f
        assert sum(len(p) for p in fast[0]) == fast[1], f


def test_window_not_used_with_indexed_filters(w, api, pool, monkeypatch):
    _a, _b, pis = pool
    used = []
    real = query._pi_window
    monkeypatch.setattr(query, "_pi_window", lambda *a, **k: used.append(real(*a, **k)) or used[-1])
    ok(api.get("/api/sn" + q(pi=pis[0]), w.admin))
    assert used == [None]


def test_window_page_past_end(w, api, pool):
    r = ok(api.get("/api/sn" + q(page=99, page_size=20), w.admin))
    assert r["items"] == [] and r["total"] == 37
