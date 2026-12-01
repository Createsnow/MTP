"""额度规则（转移、删号）：已生成 = 物料行现在挂着的号；
可生成 = 订单数量 − 在本行出生的号（本行生成的 + 导入到本行的）。

- 转移：来源行已生成 −N、目标行已生成 +N，两边可生成都不变（转移不退额度）。
- 删号：所在行已生成 −N；号还在出生行（同单据同行，只换生产组织的也算）时退额度，转到别的单据或别的行
  （含同单据换行）后删掉的不退，所在行与出生行的可生成都不变；要退额度先转回出生行再删。
  生成的号与 SN 导入的号同一规则；在别处删掉的导入号照常可以重新导入（重新占额度）。

例子统一用订单数量 10（个别用例另注），断言写成（已生成, 可生成）。来源 A、目标 B 是同一 PI 的不同单据。
"""

from __future__ import annotations

import itertools

from conftest import BILLS, m, ok, uid
from test_sn_import import _line, rec, run, xlsx

_serial = itertools.count(1)


def _col(sql, q: str, *args) -> list:
    return [next(iter(r.values())) for r in sql.all(q, *args)]


class Case:
    """一张 PI（同一规则前缀）下建单据、导入、生成、分配、转移、删号。"""

    def __init__(self, w, api, sql, org: str | None = None) -> None:
        self.w, self.api, self.sql = w, api, sql
        self.org = org or w.org(uid("O")[:10])
        self.pi = uid("PI")
        self._ruled = False

    def bill(self, *lines: tuple) -> str:
        no = uid("MO")
        self.w.order(no, self.org, "C1", self.pi, *(lines or (("M1", 10),)))
        return no

    def _rule(self) -> None:
        if not self._ruled:
            ok(self.w.bind_pi(self.pi, self.w.rule("Q" + uid("").replace("-", ""), with_length=False, pi=self.pi)))
            self._ruled = True

    def imp(self, bill: str, n: int, seq: int = 1) -> list[str]:
        sns = [uid("SI") for _ in range(n)]
        rows = [rec(self.pi, bill, s, self.org, seq=str(seq), serial=f"{next(_serial):06d}") for s in sns]
        ok(run(self.api, xlsx(*rows), self.w.admin))
        return sns

    def gen(self, bill: str, keep: int | None = None, seq: int = 1) -> list[str]:
        """这一行剩下的额度全部生成，再在本行删掉尾部只留 keep 枚（在出生行删，额度退回）；返回留下的生成号。"""
        self._rule()
        self.w.generate(self.pi, lines=[(bill, seq)])
        sns = _col(
            self.sql,
            "SELECT sn FROM sn_item WHERE bill_no = %s AND bill_seq = %s AND origin = 'GEN' ORDER BY seq_dec",
            bill,
            seq,
        )
        if keep is not None and keep < len(sns):
            ok(
                self.api.post(
                    "/api/generate/delete", m(pi_no=self.pi, start_sn=sns[keep], end_sn=sns[-1]), self.w.admin
                )
            )
            sns = sns[:keep]
        return sns

    def alloc(self) -> None:
        self.w.allocate(self.pi)

    def move(self, src: str, dst: str, qty: int, to_seq: int | None = None, to_factory: str | None = None) -> list[str]:
        """按物料编码 M1（附件项次 1）转 qty 枚（按流水从小到大取，导入的号在前）；返回转走的号。"""
        before = set(_col(self.sql, "SELECT sn FROM sn_item WHERE bill_no = %s", dst))
        body = m(
            factory_code=self.org,
            pi_no=self.pi,
            bill_no=src,
            scope="MATERIAL",
            lines=[m(material_code="M1", attach_no="1", mode="QTY", qty=qty, to_seq=to_seq)],
            to_pi=self.pi,
            to_bill=dst,
            to_factory=to_factory or self.org,
            reason="测试",
        )
        ok(self.api.post("/api/transfers", body, self.w.admin))
        if src == dst:
            return []
        return sorted(set(_col(self.sql, "SELECT sn FROM sn_item WHERE bill_no = %s", dst)) - before)

    def delete(self, sns: list[str]) -> None:
        for s in sns:
            ok(self.api.post("/api/generate/delete", m(pi_no=self.pi, start_sn=s), self.w.admin))

    def line(self, bill: str, seq: int = 1) -> tuple[int, int]:
        x = _line(self.api, self.w, self.pi, bill, seq)
        return x["generated_qty"], x["quota"]


# ================================================================== 4 种组合（转移、在目标删除）


def test_1_ungenerated_to_ungenerated_imported(w, api, sql):
    """未生成过 → 未生成过，转 A 导入的号：转移后 A 1/7、B 2/10；在 B 删掉后 B 0/10，A 仍 1/7（不退回）。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    c.imp(a, 3)
    c.alloc()
    assert (c.line(a), c.line(b)) == ((3, 7), (0, 10))
    moved = c.move(a, b, 2)
    assert (c.line(a), c.line(b)) == ((1, 7), (2, 10))
    c.delete(moved)
    assert (c.line(a), c.line(b)) == ((1, 7), (0, 10))
    assert (
        sql.count(f"SELECT COUNT(*) FROM sn_import_item WHERE sn IN ('{moved[0]}','{moved[1]}') AND deleted_away = 1")
        == 2
    )


def test_1b_ungenerated_relays_generated_from_c(w, api, sql):
    """未生成过 → 未生成过，转 A 从 C 转入的生成号（出生行 C，数量 3 已生成完）：在 B 删掉后 C、A、B 的可生成都不变。"""
    c = Case(w, api, sql)
    a, b, src = c.bill(), c.bill(), c.bill(("M1", 3))
    c.gen(src)
    c.alloc()
    c.move(src, a, 3)
    assert (c.line(src), c.line(a)) == ((0, 0), (3, 10))
    moved = c.move(a, b, 2)
    assert (c.line(a), c.line(b)) == ((1, 10), (2, 10))
    c.delete(moved)
    assert (c.line(src), c.line(a), c.line(b)) == ((0, 0), (1, 10), (0, 10))


def test_2_ungenerated_to_generated_imported(w, api, sql):
    """未生成过 → 生成过，转 A 导入的号：A 1/7、B 8/4；在 B 删掉后 A 1/7、B 6/4。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    c.imp(a, 3)
    c.gen(b, keep=6)
    c.alloc()
    assert (c.line(a), c.line(b)) == ((3, 7), (6, 4))
    moved = c.move(a, b, 2)
    assert (c.line(a), c.line(b)) == ((1, 7), (8, 4))
    c.delete(moved)
    assert (c.line(a), c.line(b)) == ((1, 7), (6, 4))


def test_3_generated_to_ungenerated(w, api, sql):
    """生成过 → 未生成过，转 A 生成的号：A 4/4、B 2/10；在 B 删掉后 A 4/4（不退回）、B 0/10。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    c.gen(a, keep=6)
    c.alloc()
    assert c.line(a) == (6, 4), "在出生行删号退额度"
    moved = c.move(a, b, 2)
    assert (c.line(a), c.line(b)) == ((4, 4), (2, 10))
    c.delete(moved)
    assert (c.line(a), c.line(b)) == ((4, 4), (0, 10))


def test_3b_generated_line_transfers_imported(w, api, sql):
    """生成过 → 未生成过，A 先导入 2、再生成 4（6/4），转 A 导入的号：在 B 删掉后 A 4/4、B 0/10。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    imported = c.imp(a, 2)
    c.gen(a, keep=4)
    c.alloc()
    assert c.line(a) == (6, 4)
    moved = c.move(a, b, 2)
    assert sorted(moved) == sorted(imported), "导入的号在前"
    assert (c.line(a), c.line(b)) == ((4, 4), (2, 10))
    c.delete(moved)
    assert (c.line(a), c.line(b)) == ((4, 4), (0, 10))


def test_4_generated_to_generated(w, api, sql):
    """生成过 → 生成过，转 A 生成的号：A 4/4、B 8/4；在 B 删掉后 A 4/4、B 6/4（B 不多出额度，不会超生成）。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    c.gen(a, keep=6)
    c.gen(b, keep=6)
    c.alloc()
    moved = c.move(a, b, 2)
    assert (c.line(a), c.line(b)) == ((4, 4), (8, 4))
    c.delete(moved)
    assert (c.line(a), c.line(b)) == ((4, 4), (6, 4))
    assert sql.scalar("SELECT own_generated FROM sn_line_count WHERE bill_no = %s AND seq = 1", b) == 6


def test_4b_generated_to_generated_imported(w, api, sql):
    """生成过 → 生成过，A 先导入 2、再生成 4，转 A 导入的号：在 B 删掉后 A 4/4、B 6/4。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    c.imp(a, 2)
    c.gen(a, keep=4)
    c.gen(b, keep=6)
    c.alloc()
    moved = c.move(a, b, 2)
    assert (c.line(a), c.line(b)) == ((4, 4), (8, 4))
    c.delete(moved)
    assert (c.line(a), c.line(b)) == ((4, 4), (6, 4))


# ================================================================== 其他情况


def test_transfer_back_then_delete_returns_quota(w, api, sql):
    """转回出生行再删：额度退回（要退额度的办法）。"""
    c = Case(w, api, sql)
    a, b = c.bill(), c.bill()
    c.imp(a, 2)
    c.gen(a, keep=4)
    c.alloc()
    moved = c.move(a, b, 3)  # 导入的 2 枚 + 生成的 1 枚
    assert (c.line(a), c.line(b)) == ((3, 4), (3, 10))
    c.move(b, a, 3)
    assert (c.line(a), c.line(b)) == ((6, 4), (0, 10))
    c.delete(moved)
    assert c.line(a) == (3, 7)


def test_same_bill_other_line_counts_as_away(w, api, sql):
    """同单据换行（两行同物料、同附件项次，转组织时指定另一行）：换了行就不在出生行，删掉不退额度；
    同单据同行只换生产组织的仍在出生行，删掉照常退。"""
    c = Case(w, api, sql)
    org_b = w.org(uid("O")[:10])
    a = c.bill(("M1", 5), ("M1", 5))
    sns = c.gen(a, seq=1)
    c.alloc()
    c.move(a, a, 2, to_seq=2, to_factory=org_b)
    assert (c.line(a, 1), c.line(a, 2)) == ((3, 0), (2, 5))
    on2 = _col(sql, "SELECT sn FROM sn_item WHERE bill_no = %s AND bill_seq = 2", a)
    c.delete(on2)
    assert (c.line(a, 1), c.line(a, 2)) == ((3, 0), (0, 5))
    # 同行只换组织：仍在出生行
    c.move(a, a, 1, to_factory=org_b)
    stay = _col(sql, "SELECT sn FROM sn_item WHERE bill_no = %s AND bill_seq = 1 AND factory_code = %s", a, org_b)
    assert len(stay) == 1 and stay[0] in sns
    c.delete(stay)
    assert c.line(a, 1) == (2, 1)


def test_reimport_after_deleted_away(w, api, sql):
    """在别处删掉的导入号可以重新导入：原来那次与这次各占 1 个额度。"""
    c = Case(w, api, sql)
    a, b = c.bill(("M1", 3)), c.bill()
    x = c.imp(a, 1)[0]
    c.alloc()
    c.move(a, b, 1)
    c.delete([x])
    assert c.line(a) == (0, 2)
    ok(run(api, xlsx(rec(c.pi, a, x, c.org, serial=f"{next(_serial):06d}")), w.admin))
    assert c.line(a) == (1, 1)


def test_material_map_keeps_birth_line(w, api, sql):
    """物料确认对应（MAP）：出生行随行搬到新行——之后在新行删号照常退额度；之前转走后在别处删掉的号
    （生成的与导入的）占的额度也一起到新行，不退。"""
    c = Case(w, api, sql)
    a, b = c.bill(("M1", 5)), c.bill(("M1", 5))
    c.imp(a, 1)
    c.gen(a)
    c.alloc()
    moved = c.move(a, b, 2)  # 导入的 1 枚 + 生成的 1 枚，转走后在 B 删掉
    c.delete(moved)
    assert c.line(a) == (3, 0)
    BILLS[a]["TreeEntity"][0]["MaterialId"] = {"Number": "M9", "Name": "x"}
    BILLS[a]["TreeEntity"].append(
        {"Seq": 3, "MaterialId": {"Number": "M9", "Name": "x"}, "Qty": 5.0, "Flength": "100", "FTERM": "1"}
    )
    w.touch(a)
    w.compare()
    al = [x for x in ok(api.get(f"/api/orders/alerts?bill_no={a}", w.admin))["items"] if x["alert_type"] == "MATERIAL"]
    ok(api.post(f"/api/orders/alerts/{al[0]['id']}/handle", m(action="MAP", target_seq=3), w.admin))
    assert (c.line(a, 1), c.line(a, 3)) == ((0, 5), (3, 0))
    left = _col(sql, "SELECT sn FROM sn_item WHERE bill_no = %s AND origin = 'GEN' ORDER BY seq_dec", a)
    c.delete(left[:1])
    assert c.line(a, 3) == (2, 1), "新行即出生行：删号退额度"
