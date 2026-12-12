"""已入池需求的外发凭证。保留原清单与既有回执，补录时间只由服务写入。"""

from . import demand_evidence, rules


SCHEMA = """CREATE TABLE IF NOT EXISTS demand_outbound_imports (
    batch_id TEXT NOT NULL, lead_id TEXT NOT NULL, receipt_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (batch_id, lead_id, receipt_id),
    FOREIGN KEY (batch_id, lead_id, receipt_id) REFERENCES demand_receipts(batch_id, lead_id, receipt_id)
)"""


def read_receipts(conn, batch_id, as_of, lead_id=None):
    """外发先按发生和录入时点过滤，再做转载去重。旧清单无单笔补录时点，沿用发出时点。"""
    sql = "SELECT r.*, NULL AS recorded_at FROM demand_receipts r"
    if demand_evidence._table_exists(conn, "demand_outbound_imports"):
        sql = ("SELECT r.*, o.recorded_at FROM demand_receipts r "
               "LEFT JOIN demand_outbound_imports o USING(batch_id,lead_id,receipt_id)")
    sql += " WHERE r.batch_id=?"
    args = [batch_id]
    if lead_id is not None:
        sql += " AND r.lead_id=?"
        args.append(lead_id)
    rows = []
    for row in conn.execute(sql + " ORDER BY r.sent_at", args):
        if row["direction"] == "outbound" and any(
            value and rules.parse_utc_timestamp(value) > as_of for value in (row["sent_at"], row["recorded_at"])
        ):
            continue
        rows.append(row)
    return rows


def append(conn, data, recorded_at):
    key = data["batch_id"], data["lead_id"]
    if not demand_evidence._table_exists(conn, "demand_leads") or not conn.execute(
        "SELECT 1 FROM demand_leads JOIN demand_batches USING(batch_id) "
        "WHERE batch_id=? AND lead_id=? AND data_class=?", (*key, data["data_class"])
    ).fetchone():
        raise demand_evidence.DemandEvidenceError("补录外发必须指定同类别已入池的线索")
    conn.execute(SCHEMA)
    inserted = 0
    for r in data["outbound_receipts"]:
        row = (r["receipt_id"], "outbound", r["kind"], r["recipient"], r["sent_at"],
               r["sender"], r["url"], r["body"], r.get("result", ""))
        old = conn.execute("SELECT * FROM demand_receipts WHERE batch_id=? AND lead_id=? AND receipt_id=?",
                           (*key, r["receipt_id"])).fetchone()
        if old:
            if tuple(old[k] for k in demand_evidence.RECEIPT_COLUMNS) != row:
                raise demand_evidence.DemandEvidenceError("同号回执内容冲突，拒绝覆盖")
            continue
        if conn.execute(
            "SELECT 1 FROM demand_receipts WHERE batch_id=? AND lead_id=? AND direction='outbound' "
            "AND sent_at=? AND sender=? AND recipient=? AND url=? AND body=?",
            (*key, r["sent_at"], r["sender"], r["recipient"], r["url"], r["body"])
        ).fetchone():
            raise demand_evidence.DemandEvidenceError("同一外发已使用另一回执编号")
        conn.execute("INSERT INTO demand_receipts(batch_id, lead_id, receipt_id, direction, recipient_role, "
                     "recipient, sent_at, sender, url, body, result) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (*key, *row))
        conn.execute("INSERT INTO demand_outbound_imports VALUES(?,?,?,?)", (*key, r["receipt_id"], recorded_at))
        inserted += 1
    return {"receipt_rows": inserted}
