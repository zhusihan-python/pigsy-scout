"""需求转载的直接归属。只追加决策，原帖和转载的行、事件、回执均保持原样。"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
import json

from . import demand_evidence, validation


class RepostError(ValueError):
    pass


SCHEMA = """CREATE TABLE IF NOT EXISTS demand_repost_log (
    seq INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL, lead_id TEXT NOT NULL,
    original_batch_id TEXT NOT NULL, original_lead_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('link','unlink')),
    reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
    FOREIGN KEY(batch_id,lead_id) REFERENCES demand_leads(batch_id,lead_id),
    FOREIGN KEY(original_batch_id,original_lead_id) REFERENCES demand_leads(batch_id,lead_id)
)"""


def _utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def active_links(conn, *, as_of=None):
    """截至读取时点的直接归属。缺少日志表的旧库无需迁移。"""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demand_repost_log'").fetchone():
        return {}
    links = {}
    for row in conn.execute("SELECT * FROM demand_repost_log WHERE recorded_at <= ? ORDER BY seq",
                            (_utc(as_of or datetime.now(timezone.utc)),)):
        key = row["batch_id"], row["lead_id"]
        if row["action"] == "link":
            links[key] = dict(row)
        else:
            links.pop(key, None)
    return links


def target(row):
    return row["original_batch_id"], row["original_lead_id"]


def members(links, batch_id, lead_id):
    original = batch_id, lead_id
    return [original, *(key for key, row in links.items() if target(row) == original)]


def _lead(conn, key):
    row = conn.execute(
        "SELECT b.data_class, b.first_discovered_at, b.quote_deadline_hours, l.data_json "
        "FROM demand_leads l JOIN demand_batches b USING(batch_id) WHERE l.batch_id=? AND l.lead_id=?", key
    ).fetchone()
    if row is None:
        raise RepostError("指定的线索不存在")
    return row, json.loads(row["data_json"])


def check_group(conn, key, links):
    """新增归并或补录确认时核对整个组。只凭旧回执无法证明两个不同线索上确认的是同一买家。"""
    original = target(links[key]) if key in links else key
    group = members(links, *original)
    if len(group) == 1:
        return
    confirmed, legacy, first = set(), False, None
    payers = None
    mirror_owners = {}
    receipts = []
    for pair in group:
        _, item = _lead(conn, pair)
        if not all(isinstance(v, str) for v in item.get("payer_keys", [])):
            raise RepostError("转载组付款方格式错误")
        names = set(validation.payer_keys_for(*item.get("payer_keys", [])))
        if names:
            payers = names if payers is None else payers & names
            if not payers:
                raise RepostError("转载组付款方不一致")
        events = demand_evidence.lead_events(conn, *pair)
        for _, direction, event_id in demand_evidence._mirrors(events):
            mirror_owners[direction, event_id] = pair
        mirrors = set()
        for event in events:
            if event["type"] == "buyer_confirmation":
                mirrors.add(event["event_id"])
                if first and not demand_evidence._same_demand(first, event):
                    raise RepostError("转载组确认的买家、规格或数量不一致")
                first = event
        for receipt, direction in conn.execute(
                "SELECT receipt_id,direction FROM demand_receipts WHERE batch_id=? AND lead_id=? "
                "AND direction <> 'outbound'", pair):
            receipts.append((pair, direction, receipt))
            if direction != "buyer_confirmation":
                continue
            confirmed.add(pair)
            if receipt not in mirrors:
                legacy = True
    if first and payers and not payers.intersection(validation.payer_keys_for(first["organization"])):
        raise RepostError("转载组确认的买家与付款方不一致")
    if any(mirror_owners.get((direction, rid), pair) != pair for pair, direction, rid in receipts):
        raise RepostError("旧回执与其他来源事件编号冲突，无法安全归并")
    if legacy and len(confirmed) > 1:
        raise RepostError("旧回执无法核对跨线索的确认主体，请先核实")


def record(conn, key, original_url, reason, *, unlink, at):
    """调用方已在写事务内完成库类别准入。原帖必须使用入池时的完整 URL，避免丢失标段信息。"""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demand_leads'").fetchone():
        raise RepostError("请先导入需求清单")
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise RepostError("归并或撤销理由须为 1–500 字")
    matches = [(r["batch_id"], r["lead_id"]) for r in conn.execute(
        "SELECT batch_id,lead_id,data_json FROM demand_leads")
        if json.loads(r["data_json"]).get("post_url") == original_url]
    if len(matches) != 1:
        raise RepostError("原帖链接未命中唯一已入池线索，请复制完整原帖链接")
    original = matches[0]
    if key == original:
        raise RepostError("不可将原帖关联到自身")
    src, copy = _lead(conn, key)
    dst, post = _lead(conn, original)
    links = active_links(conn, as_of=at)
    current = links.get(key)
    if current and target(current) != original:
        raise RepostError("原帖与已有归属不一致，请先核实并撤销")
    if unlink:
        if not current:
            return False
    else:
        if current:
            return False
        if original in links or any(target(row) == key for row in links.values()):
            raise RepostError("不允许串联或循环转载，请直接指向原帖")
        if src["data_class"] != dst["data_class"] or src["quote_deadline_hours"] != dst["quote_deadline_hours"]:
            raise RepostError("转载与原帖的数据类别或报价时限不一致")
        parts = {p["part"].strip().casefold() for p in post["parts"]}
        if parts.isdisjoint(p["part"].strip().casefold() for p in copy["parts"]):
            raise RepostError("转载与原帖没有相同料号")
        if date.fromisoformat(src["first_discovered_at"]) < date.fromisoformat(dst["first_discovered_at"]):
            raise RepostError("原帖批次发现日晚于转载批次，不能推迟首次入池时点")
    conn.execute(SCHEMA)
    conn.execute("INSERT INTO demand_repost_log(batch_id,lead_id,original_batch_id,original_lead_id,"
                 "action,reason,recorded_at) VALUES(?,?,?,?,?,?,?)",
                 (*key, *original, "unlink" if unlink else "link", reason, _utc(at)))
    if not unlink:
        check_group(conn, key, active_links(conn, as_of=at))
    return True


def grouped_batch(conn, batch_id, links, *, evidence_rows=None):
    """按原帖批次归属，保留每行内的重复次数，仅消除来源之间重叠的外发及供应凭据。"""
    owners = [r[0] for r in conn.execute("SELECT lead_id FROM demand_leads WHERE batch_id=?", (batch_id,))
              if (batch_id, r[0]) not in links]
    if evidence_rows is None and not any(batch_id in (pair[0], target(row)[0]) for pair, row in links.items()):
        counts = dict(conn.execute("SELECT lead_id,count(*) FROM demand_evidence WHERE batch_id=? GROUP BY lead_id",
                                   (batch_id,)))
        return (owners, conn.execute("SELECT * FROM demand_receipts WHERE batch_id=?", (batch_id,)).fetchall(),
                demand_evidence.lead_events(conn, batch_id), {lead: counts.get(lead, 0) for lead in owners})
    sources = {batch_id}
    sources.update(pair[0] for pair, row in links.items() if target(row)[0] == batch_id)
    receipts, events, evidence = [], [], dict.fromkeys(owners, 0)
    seen, local = Counter(), Counter()

    def owner(src, lead):
        pair = src, lead
        batch, lead = target(links[pair]) if pair in links else pair
        return lead if batch == batch_id else None

    def fresh(src, row, dest, fields):
        # 同一凭据在多个站点重复出现，组内计各站最大副本数，不影响未归并线索。
        identity = dest, tuple(row[k] for k in fields)
        key = src, row["lead_id"], identity
        local[key] += 1
        if local[key] <= seen[identity]:
            return False
        seen[identity] += 1
        return True

    for src in [batch_id, *sorted(sources - {batch_id})]:
        for row in conn.execute("SELECT * FROM demand_receipts WHERE batch_id=?", (src,)):
            dest = owner(src, row["lead_id"])
            if dest is None:
                continue
            if row["direction"] == "outbound" and not fresh(
                    src, row, dest, ("url", "sent_at", "sender", "recipient", "body")):
                continue
            receipts.append({**row, "lead_id": dest})
        for event in demand_evidence.lead_events(conn, src):
            dest = owner(src, event["lead_id"])
            if dest is not None:
                events.append({**event, "lead_id": dest})
        for row in conn.execute("SELECT * FROM demand_evidence WHERE batch_id=?", (src,)):
            dest = owner(src, row["lead_id"])
            if dest is not None and fresh(src, row, dest, ("url", "part", "channel", "basis", "observation")):
                evidence[dest] += 1
                if evidence_rows is not None:
                    evidence_rows.append({**row, "lead_id": dest})
    return owners, receipts, events, evidence
