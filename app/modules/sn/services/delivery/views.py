"""页面查询（F-18 交付批次）：批次列表、详情（回执存档、号段）、明细与导出。只读。"""

from __future__ import annotations

from collections.abc import Iterator

from app.core import utils as util
from app.core.security import CurrentUser
from app.db.session import db
from app.modules.org.services import factories
from app.modules.sn.services.delivery.batches import BATCH_FIELDS, HAS_BILL, IS_DELIVERY, batch_json, must_batch


def list_batches(
    cu: CurrentUser,
    factory: str | None,
    pi: str | None,
    batch_no: str | None,
    source: str | None,
    batch_type: str | None,
    result: str | None,
    transfer_no: str | None,
    page: util.Page,
    oldest_first: bool = False,
    bill_no: str | None = None,
) -> dict:
    """oldest_first：按建立先后排（SN 分配页的推送进度依次列出批次）；默认最新的在前。bill_no：只列含该单据的批次。"""
    fsql, fargs = factories.scope_sql(cu.read_factories(factory))
    where = " WHERE 1=1" + fsql
    args = list(fargs)
    if util.trim(batch_type) == "DELIVERY":
        # 「交付」= 全部交付类批次（NEW / SAME_ORG_TRANSFER / TRANSFER_IN / REMAP）
        where += f" AND {IS_DELIVERY}"
        batch_type = None
    for col, v in (
        ("pi_no", pi),
        ("batch_no", batch_no),
        ("source", source),
        ("batch_type", batch_type),
        ("result", result),
        ("transfer_doc_no", transfer_no),
    ):
        if not util.blank(v):
            where += f" AND {col} = %s"
            args.append(util.trim(v))
    if not util.blank(bill_no):
        where += f" AND {HAS_BILL}"
        args.append(util.trim(bill_no))
    total = db.count("SELECT COUNT(*) FROM sn_delivery_batch" + where, *args)
    order = "created_at, id" if oldest_first else "created_at DESC, id DESC"
    rows = db.all(
        f"SELECT {', '.join(BATCH_FIELDS)} FROM sn_delivery_batch{where} ORDER BY {order} LIMIT %s, %s",
        *args,
        page.offset,
        page.size,
    )
    return util.page_result([batch_json(r) for r in rows], total, page)


def batch_detail(cu: CurrentUser, batch_no: str | None) -> dict:
    b = must_batch(batch_no)
    cu.check_read(b["factory_code"])
    out = batch_json(b)
    out["receipts"] = [
        {k: util.jv(v) for k, v in r.items()}
        for r in db.all(
            "SELECT id, method, outcome, verdict, detail, created_by, created_at FROM sn_delivery_receipt "
            "WHERE batch_id = %s ORDER BY id",
            b["id"],
        )
    ]
    out["segments"] = segments_of(b)
    out["bills"] = db.column(
        "SELECT DISTINCT bill_no FROM sn_delivery_item WHERE batch_id = %s ORDER BY bill_no", b["id"]
    )
    out["materials"] = db.column(
        "SELECT DISTINCT material_code FROM sn_delivery_item WHERE batch_id = %s ORDER BY material_code", b["id"]
    )
    return out


def segments_of(b: dict) -> list[dict]:
    """号段清单：连续的号合并为一段（被拉取、转移打散后可有多段）。"""
    # 段内首尾号用窗口函数一并取出（一个批次内同一流水归属 PI、同一规则前缀的十进制流水不重复；一个 PI 可以有多个
    # 前缀，不同前缀的号各自成段：前缀取号池里的号，导入的号没有前缀）
    rows = db.all(
        "SELECT seq_pi_no, p, MIN(seq_dec) s, MAX(seq_dec) e, COUNT(*) n, MAX(first_sn) first_sn, "
        "MAX(last_sn) last_sn "
        "FROM (SELECT seq_pi_no, p, seq_dec, g, FIRST_VALUE(sn) OVER w first_sn, "
        "LAST_VALUE(sn) OVER (w ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) last_sn "
        "FROM (SELECT d.seq_pi_no, IFNULL(i.seq_prefix, '') p, d.seq_dec, d.sn, "
        "d.seq_dec - ROW_NUMBER() OVER (PARTITION BY d.seq_pi_no, IFNULL(i.seq_prefix, '') ORDER BY d.seq_dec) g "
        "FROM sn_delivery_item d LEFT JOIN sn_item i ON i.id = d.item_id WHERE d.batch_id = %s) t "
        "WINDOW w AS (PARTITION BY seq_pi_no, p, g ORDER BY seq_dec)) u "
        "GROUP BY seq_pi_no, p, g ORDER BY seq_pi_no, p, s LIMIT 500",
        b["id"],
    )
    return [
        {
            "seq_pi_no": r["seq_pi_no"],
            "start_seq": int(r["s"]),
            "end_seq": int(r["e"]),
            "qty": int(r["n"]),
            "start_sn": r["first_sn"],
            "end_sn": r["last_sn"],
        }
        for r in rows
    ]


def batch_items_page(cu: CurrentUser, batch_no: str | None, page: util.Page) -> dict:
    b = must_batch(batch_no)
    cu.check_read(b["factory_code"])
    total = b["qty"]
    rows = db.all(
        "SELECT d.*, i.status, i.factory_code current_factory, i.rev current_rev, i.attach_no, i.length_text length "
        "FROM sn_delivery_item d "
        "LEFT JOIN sn_item i ON i.id = d.item_id WHERE d.batch_id = %s ORDER BY d.line_no LIMIT %s, %s",
        b["id"],
        page.offset,
        page.size,
    )
    return util.page_result([{k: util.jv(v) for k, v in r.items()} for r in rows], total, page)


def export_rows(b: dict) -> Iterator[list]:
    """批次明细导出：接收方组织编号与中文名称；物料编码后带附件项次、米数（号上生成时写定的值）。"""
    names = factories.names()
    org_name = names.get(b["factory_code"], "")
    last = 0
    while True:
        rows = db.all(
            "SELECT d.*, i.attach_no, i.length_text FROM sn_delivery_item d LEFT JOIN sn_item i ON i.id = d.item_id "
            "WHERE d.batch_id = %s AND d.line_no > %s ORDER BY d.line_no LIMIT 5000",
            b["id"],
            last,
        )
        if not rows:
            return
        for r in rows:
            last = r["line_no"]
            yield [
                r["line_no"],
                r["sn"],
                r["rev"],
                r["push_type"],
                b["factory_code"],
                org_name,
                r["seq_pi_no"],
                r["seq_dec"],
                r["pi_no"],
                r["bill_no"],
                r["attach_no"] or "",
                r["material_code"],
                r["bill_seq"],
                r["length_text"] or "",
                r["customer_code"],
                r["to_factory"] or "",
                names.get(r["to_factory"], "") if r["to_factory"] else "",
                r["receipt_result"],
            ]


EXPORT_HEADERS = [
    "序号",
    "完整SN",
    "rev",
    "推送类型",
    "组织编号",
    "生产组织名称",
    "流水归属PI",
    "十进制流水",
    "PI（转出为转出前）",
    "单据编号",
    "附件项次",
    "物料编码",
    "ERP行号",
    "米数",
    "客户编码",
    "转入生产组织",
    "转入生产组织名称",
    "回执结果",
]
