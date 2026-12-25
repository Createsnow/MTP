"""SN 查询「完整 SN / 物料编码」共用一个框（code，query.with_code）：号池里有这个完整 SN（第一或第二 SN）按 SN 查，
否则按物料编码查；原来的 sn、material_code 参数照旧；列表与导出用同一套条件。"""

from __future__ import annotations

from conftest import ok, q, uid
from test_dual_sn import dual_pi

from app.modules.sn.services import query


def _sns(api, token: str, **filters) -> list[str]:
    return [i["sn"] for i in ok(api.get("/api/sn" + q(page=1, page_size=100, **filters), token))["items"]]


def test_code_matches_sn_or_material(w, api, sql):
    m1, m2 = uid("M"), uid("M")
    _org, pi, _bill, a, b = dual_pi(w, (m1, 2, "100", "1"), (m2, 3, "100", "2"))
    w.generate(pi)
    tok = w.admin

    # 完整 SN：第一 SN、第二 SN 都按 SN 查，只出这一枚
    assert _sns(api, tok, code=f"{a}0002") == [f"{a}0002"]
    assert _sns(api, tok, code=f"{b}0004") == [f"{a}0004"]
    # 号池里没有这个 SN：按物料编码查（首尾空格去掉）
    assert _sns(api, tok, pi=pi, code=f" {m2} ") == [f"{a}0003", f"{a}0004", f"{a}0005"]
    assert _sns(api, tok, pi=pi, code=m1) == [f"{a}0001", f"{a}0002"]
    # 既不是 SN 也不是物料：查不到
    assert _sns(api, tok, pi=pi, code=uid("X")) == []
    # 与其他条件一起用（PI、状态）
    assert _sns(api, tok, pi=pi, code=m2, status="PENDING_ALLOC") == [f"{a}0003", f"{a}0004", f"{a}0005"]
    assert _sns(api, tok, pi=pi, code=m2, status="ALLOCATED") == []

    # 原来的 sn、material_code 参数照旧；给了它们时 code 不生效
    assert _sns(api, tok, sn=f"{a}0001") == [f"{a}0001"]
    assert _sns(api, tok, pi=pi, material_code=m1) == [f"{a}0001", f"{a}0002"]
    assert _sns(api, tok, pi=pi, material_code=m1, code=m2) == [f"{a}0001", f"{a}0002"]

    # 导出前检查、导出用同一套条件
    assert ok(api.get("/api/sn/export-check" + q(pi=pi, code=m2), tok))["truncated"] is False


def test_with_code_keeps_filter_without_code():
    f = query.Filter(pi_no="P1")
    assert query.with_code(f, None) is f
    assert query.with_code(f, "  ") is f
