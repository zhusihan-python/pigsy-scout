"""需求线索的结构化证据（买家确认、供应商报价、买家推进）与限时有效报价率。

demand_pilot 的批次清单只能记录我方外发回执。买家侧的事实从这里进入：一份独立 JSON 文件绑定已有批次的
一条线索，追加若干事件。事件格式与业务校验沿用 M3.1 验证闭环（validation.parse_event、quote_gaps），
不另写口径。V1-ACCEPTANCE 指标二：限时有效报价率＝时限内同时有有效报价和买家推进的需求数 ÷ 时限已满的
已确认需求数。

边界：
- 只收 buyer_confirmation、quote、advance 三类事件。确认与推进必须由买家或采购负责人提供，粉丝兴趣、
  供应商转述、运营代填、内部核查都不算（parse_event 已限定角色）。
- 发生时刻 at 由证据决定；录入时刻 recorded_at 取导入时的真实时钟，文件里写不了。同一
  (batch_id, lead_id, event_id) 内容相同是重复（不写，保留首次的录入时刻），内容不同拒绝；事件号已属于
  别的线索也拒绝；发生时刻晚于录入时刻的证据拒绝。整份文件一个事务，任何一条不合格即全部回滚。
- 推进必须引用同一条线索内的一张报价，且报价在推进时刻有效（覆盖已确认的规格与数量，含价格、币种、交付
  条款，未过有效期），不早于买家确认与报价，推进方与确认方是同一买家。
- 最早的结构化确认是报价与推进的基准。已有确认之后，补录一份更早且规格、数量或买家不同的确认会被拒绝，
  不让它事后换掉基准、使已成立的推进失效。
- 确认与推进同时镜像成 demand_receipts 的一行（回执号＝事件号，方向 buyer_confirmation / buyer_advance）：
  批次计数、详情和商机中心的需求线索都从回执表读，不必各改一处就是同一个事实。它们不是外联，外联仍只认
  direction = outbound。
- 报价率每条线索只计一次：期限＝首次买家确认 + 批次 quote_deadline_hours，含边界；只计 as_of 时已发生且已
  录入的事件。旧库里直接写入的 buyer_confirmation 回执没有录入时刻，按可得的 sent_at 保留分母，不假造录入
  时间；旧推进回执没有可绑定的报价，不能据此判成功。
- 读不写库：没有事件表的旧库照常读取，报价率为 0/0；只有首次导入证据时才建表。旧批次不需要迁移。
- 不发任何网络请求。
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from . import ocds, rules, validation

ID_RE = r"[a-z0-9][a-z0-9-]{0,63}"
EVENT_TYPES = ("buyer_confirmation", "quote", "advance")
TABLE = "demand_lead_events"
SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS demand_lead_events (
    batch_id    TEXT NOT NULL,
    lead_id     TEXT NOT NULL,
    event_id    TEXT NOT NULL UNIQUE,
    type        TEXT NOT NULL CHECK (type IN ('buyer_confirmation', 'quote', 'advance')),
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload     TEXT NOT NULL,
    PRIMARY KEY (batch_id, lead_id, event_id),
    FOREIGN KEY (batch_id, lead_id) REFERENCES demand_leads(batch_id, lead_id)
)""",
)
# 与 metrics 的桶同名同序：一条线索有多张报价、多次推进时取最好的一桶
BUCKET_RANK = {"no_quote": 0, "only_quote": 1, "late_advance": 2, "success": 3}
OUTCOME_LABELS = {
    "success": "按时成功：时限内有有效报价，买家也在时限内推进",
    "late_advance": "超期推进：买家在时限后才对有效报价推进，不计成功",
    "only_quote": "仅报价：时限内有有效报价，买家没有按时推进",
    "no_quote": "无有效报价：时限内没有覆盖已确认规格与数量的有效报价",
}
RECEIPT_COLUMNS = ("receipt_id", "direction", "recipient_role", "recipient", "sent_at", "sender", "url", "body",
                   "result")
# 买家侧事件在回执表里的方向。事件类型 advance 的方向名是 buyer_advance，两者不同名
RECEIPT_DIRECTION = {"buyer_confirmation": "buyer_confirmation", "advance": "buyer_advance"}


class DemandEvidenceError(Exception):
    """证据文件不合法、绑错批次或线索、同号异内容，或推进引用的报价不成立。"""


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _link(value, where: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise DemandEvidenceError(f"{where} 的凭证 evidence_ref 只允许 http(s) 链接：{value!r}")
    return value.strip()


def _note(event: dict) -> str:
    return f"；{event['note']}" if event.get("note") else ""


def describe(event: dict) -> str:
    """事件的人读摘要；报价缺的项目照实写「缺」，不补默认值。"""

    kind = event["type"]
    if kind == "buyer_confirmation":
        return f"买家确认规格 {event['spec']}，数量 {event['quantity']:g}{_note(event)}"
    if kind == "advance":
        return f"买家要求{validation.ACTION_LABELS[event['action']]}，针对报价 {event['quote_event_id']}{_note(event)}"
    if "quantity" in event:
        quantity = f"数量 {event['quantity']:g}"
    elif "quantity_low" in event:
        quantity = f"数量 {event['quantity_low']:g}–{event['quantity_high']:g}"
    else:
        quantity = "数量未写"
    price = (f"单价 {event['unit_price']:g} {event['currency']}" if "unit_price" in event and "currency" in event
             else "、".join(gap for missing, gap in (("unit_price", "缺价格"), ("currency", "缺币种"))
                            if missing not in event))
    terms = event.get("delivery_terms", "缺交付条款")
    extra = (f"；起订量 {event['moq']:g}" if "moq" in event else "") + (
        f"；有效期至 {event['valid_until']}" if "valid_until" in event else "")
    return f"报价 {event['spec']}，{quantity}，{price}；{terms}{extra}{_note(event)}"


def party(event: dict) -> str:
    """证据由谁提供。"""

    if event["type"] == "quote":
        return f'供应商 {event["supplier"]}（{event["by"]} 提供）'
    return f'{event["organization"]}（{event["by"]}）→ 我方（运营）'


def receipt_row(event: dict) -> dict:
    """买家确认 / 推进事件在回执表里的镜像行：回执号＝事件号，发生时刻＝sent_at，凭证链接＝url。
    发件方直接写成证据提供方，与收件方分列；不从 party 的展示文字里切分（那里的「→ 我方（运营）」前没有空格，
    切不开，需求中心会把去向显示两遍）。"""

    return {"receipt_id": event["event_id"], "direction": RECEIPT_DIRECTION[event["type"]],
            "recipient_role": event["role"],
            "recipient": "我方（运营）", "sent_at": event["at"],
            "sender": f"{event['organization']}（{event['by']}）",
            "url": event["evidence_ref"], "body": describe(event), "result": ""}


def load_evidence(path) -> dict:
    """读取并整体校验证据文件，返回 {"batch_id", "lead_id", "events"}（事件已按 M3.1 规则规范化）。
    不合格即抛错，不碰库。"""

    return validate_events(read_document(path))


def read_document(path):
    try:
        data = json.loads(Path(path).read_bytes().decode("utf-8"))
    except UnicodeDecodeError:
        raise DemandEvidenceError(f"证据文件不是 UTF-8 文本") from None
    except ValueError as exc:
        raise DemandEvidenceError(f"证据文件不是合法 JSON：{exc}") from None
    if not isinstance(data, dict):
        raise DemandEvidenceError("证据文件必须是 JSON 对象")
    return data


def validate_events(data):
    missing = sorted({"batch_id", "lead_id", "events"} - data.keys())
    unknown = sorted(data.keys() - {"batch_id", "lead_id", "events"})
    if missing or unknown:
        raise DemandEvidenceError("证据文件顶层字段不符（只接受 batch_id、lead_id、events）："
                                  f"缺少 {'、'.join(missing) or '无'}；未知 {'、'.join(unknown) or '无'}")
    for key in ("batch_id", "lead_id"):
        if not isinstance(data[key], str) or not re.fullmatch(ID_RE, data[key]):
            raise DemandEvidenceError(f"{key} 只能用小写字母、数字和连字符：{data[key]!r}")
    if not isinstance(data["events"], list) or not data["events"]:
        raise DemandEvidenceError("证据文件 events 必须是非空数组")
    batch_id, lead_id = data["batch_id"], data["lead_id"]
    events, seen = [], set()
    for no, item in enumerate(data["events"]):
        where = f"{batch_id}/{lead_id}/events[{no}]"
        try:
            event = validation.parse_event(item, where)
        except validation.ValidationError as exc:
            raise DemandEvidenceError(str(exc)) from None
        if event["type"] not in EVENT_TYPES:
            raise DemandEvidenceError(f"{where}.type 为 {event['type']!r}，证据文件只接受 {' / '.join(EVENT_TYPES)}")
        event["evidence_ref"] = _link(event["evidence_ref"], where)
        if event["event_id"] in seen:
            raise DemandEvidenceError(f"{where}：event_id {event['event_id']} 在文件内重复")
        seen.add(event["event_id"])
        events.append(event)
    return {"batch_id": batch_id, "lead_id": lead_id, "events": events}


def lead_events(conn, batch_id: str, lead_id: str | None = None) -> list[dict]:
    """结构化事件（按写入顺序），每条带 lead_id、occurred_at、recorded_at 和规范化 payload（_payload）。
    旧库没有事件表时为空，不建表。"""

    if not _table_exists(conn, TABLE):
        return []
    sql, params = (f"SELECT * FROM {TABLE} WHERE batch_id = ?", [batch_id])
    if lead_id is not None:
        sql, params = sql + " AND lead_id = ?", [*params, lead_id]
    events = []
    for row in conn.execute(sql + " ORDER BY rowid", params).fetchall():
        event = json.loads(row["payload"])
        event.update(lead_id=row["lead_id"], occurred_at=row["occurred_at"], recorded_at=row["recorded_at"],
                     _payload=row["payload"])
        events.append(event)
    return events


def _same_demand(a: dict, b: dict) -> bool:
    """两份买家确认是否针对同一项需求：规格、数量与买家都相同。"""

    return (a["spec"] == b["spec"] and a["quantity"] == b["quantity"]
            and validation.payer_keys_for(a["organization"]) == validation.payer_keys_for(b["organization"]))


def _order(event: dict, recorded_at: str) -> tuple:
    """事件先后：发生时刻、录入时刻、事件号。按时刻比较，不比较 ISO 文本（可能带小数秒）。"""

    return (rules.parse_utc_timestamp(event["at"]), rules.parse_utc_timestamp(recorded_at), event["event_id"])


def _advance_gaps(advance: dict, confirmation: dict, quote: dict) -> list[str]:
    """推进成立的条件，与 validation.record_event 记推进时相同：报价在推进时刻覆盖已确认的规格与数量，含价格
    币种与交付条款，未过有效期；推进不早于确认与报价；推进方与确认方是同一买家（去空白、不区分大小写）。"""

    gaps = validation.quote_gaps(quote, confirmation, at=advance["at"])
    if rules.parse_utc_timestamp(advance["at"]) < rules.parse_utc_timestamp(quote["at"]):
        gaps.append(f"推进时刻 {advance['at']} 早于报价（{quote['at']}）时刻")
    if validation.payer_keys_for(advance["organization"]) != validation.payer_keys_for(confirmation["organization"]):
        gaps.append(f"买家不一致：确认方为 {confirmation['organization']}，本次为 {advance['organization']}")
    return gaps


def append_events(conn, evidence: dict, *, recorded_at: str) -> dict:
    """把一份证据文件追加到已有批次的线索上。调用方已开启事务并启用外键，本函数不提交。

    返回 {"events_added", "events_duplicate"}。同号同内容是重复；同号异内容、事件号属于别的线索、推进不成立
    都抛错，由调用方整份回滚。"""

    batch_id, lead_id = evidence["batch_id"], evidence["lead_id"]
    where = f"{batch_id}/{lead_id}"
    batch = None
    if _table_exists(conn, "demand_batches"):
        batch = conn.execute("SELECT data_class FROM demand_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise DemandEvidenceError(f"批次 {batch_id} 不存在：证据只能追加到已有批次，请先导入该批次的清单")
    if conn.execute("SELECT 1 FROM demand_leads WHERE batch_id = ? AND lead_id = ?", (batch_id, lead_id)).fetchone() is None:
        homes = [r[0] for r in conn.execute("SELECT batch_id FROM demand_leads WHERE lead_id = ? ORDER BY rowid", (lead_id,))]
        hint = f"；该线索属于批次 {'、'.join(homes)}，不能绑到 {batch_id}" if homes else "；请先在该批次的清单里入池"
        raise DemandEvidenceError(f"线索 {where} 不存在{hint}")
    for event in evidence["events"]:
        if event["data_class"] != batch["data_class"]:
            # 与 record_event 相同：模拟与运营数据不得混用
            raise DemandEvidenceError(
                f"事件 {event['event_id']} 的 data_class={event['data_class']} 与批次 {batch_id} 的 "
                f"{batch['data_class']} 不一致：模拟与运营数据不得混用")
    for statement in SCHEMA_STATEMENTS:
        conn.execute(statement)

    entered_at = rules.parse_utc_timestamp(recorded_at)
    stored = lead_events(conn, batch_id, lead_id)
    known = {event["event_id"]: event for event in stored}
    new = []
    for event in evidence["events"]:
        same = known.get(event["event_id"])
        if same is not None:
            if same["_payload"] != validation.payload_of(event):
                raise DemandEvidenceError(
                    f"事件 {event['event_id']} 已存在且内容不同：同一 event_id 只能重导同一内容，更正请使用新的 event_id")
            continue
        owner = conn.execute("SELECT batch_id, lead_id FROM demand_lead_events WHERE event_id = ?",
                             (event["event_id"],)).fetchone()
        if owner is not None:
            raise DemandEvidenceError(
                f"事件 {event['event_id']} 已属于 {owner['batch_id']}/{owner['lead_id']}：不能改绑到 {where}")
        if rules.parse_utc_timestamp(event["at"]) > entered_at:
            # 确认与推进会镜像进回执表，既有读模型不按时间过滤：尚未发生的证据不能提前显示
            raise DemandEvidenceError(
                f"事件 {event['event_id']} 的发生时刻 {event['at']} 晚于录入时刻 {recorded_at}：尚未发生的证据不能录入")
        new.append(event)

    # 先收齐文件内的事件再核对推进：同一份文件里推进可以写在报价前面
    merged = sorted([(_order(e, e["recorded_at"]), e) for e in stored]
                    + [(_order(e, recorded_at), e) for e in new], key=lambda pair: pair[0])
    confirmation = next((e for _, e in merged if e["type"] == "buyer_confirmation"), None)
    recorded_first = next((e for e in sorted(stored, key=lambda e: _order(e, e["recorded_at"]))
                           if e["type"] == "buyer_confirmation"), None)
    for event in new:
        # 最早的确认是报价与推进的基准。事后补录一份更早、内容又不同的确认，会让已成立的推进悄悄失去依据：
        # 拒绝。内容相同的更早确认只是把期限前移，不改变依据。
        if (recorded_first is not None and event["type"] == "buyer_confirmation"
                and _order(event, recorded_at) < _order(recorded_first, recorded_first["recorded_at"])
                and not _same_demand(event, recorded_first)):
            raise DemandEvidenceError(
                f"补录的确认 {event['event_id']}（{event['at']}）早于已有确认 {recorded_first['event_id']}"
                f"（{recorded_first['at']}），且规格、数量或买家不同：会使已有报价与推进失去依据。"
                "如确属另一项需求，请另建线索")
    quotes = {e["event_id"]: e for _, e in merged if e["type"] == "quote"}
    for event in new:
        if event["type"] != "advance":
            continue
        if confirmation is None:
            raise DemandEvidenceError(f"线索 {where} 尚无买家确认事件：不能记录买家推进 {event['event_id']}")
        quote = quotes.get(event["quote_event_id"])
        if quote is None:
            owner = conn.execute("SELECT batch_id, lead_id FROM demand_lead_events WHERE event_id = ?",
                                 (event["quote_event_id"],)).fetchone()
            if owner is not None:
                raise DemandEvidenceError(
                    f"推进 {event['event_id']} 引用的报价 {event['quote_event_id']} 属于 "
                    f"{owner['batch_id']}/{owner['lead_id']}：不是线索 {where} 的报价")
            raise DemandEvidenceError(f"报价引用 {event['quote_event_id']} 不是线索 {where} 内的报价事件")
        gaps = _advance_gaps(event, confirmation, quote)
        if gaps:
            raise DemandEvidenceError(
                f"推进 {event['event_id']} 不成立（{'；'.join(gaps)}）：不能据此推进")

    for event in new:
        conn.execute(
            f"INSERT INTO {TABLE} (batch_id, lead_id, event_id, type, occurred_at, recorded_at, payload)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (batch_id, lead_id, event["event_id"], event["type"], event["at"], recorded_at,
             validation.payload_of(event)))
    for event in evidence["events"]:
        if event["type"] != "quote":
            _mirror_receipt(conn, batch_id, lead_id, event)
    return {"events_added": len(new), "events_duplicate": len(evidence["events"]) - len(new)}


def _mirror_receipt(conn, batch_id: str, lead_id: str, event: dict) -> None:
    """镜像行只能由本事件生成：同号回执已存在时必须逐列相同（重复导入），否则拒绝，不覆盖已有证据。"""

    row = receipt_row(event)
    existing = conn.execute(
        "SELECT * FROM demand_receipts WHERE batch_id = ? AND lead_id = ? AND receipt_id = ?",
        (batch_id, lead_id, row["receipt_id"])).fetchone()
    if existing is not None:
        if any(existing[column] != row[column] for column in RECEIPT_COLUMNS):
            raise DemandEvidenceError(
                f"回执 {row['receipt_id']} 已存在且内容不同：同一回执号不能改写，请使用新的 event_id")
        return
    conn.execute(
        "INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role, recipient,"
        " sent_at, sender, url, body, result) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (batch_id, lead_id, *(row[column] for column in RECEIPT_COLUMNS)))


# ---------------------------------------------------------------- 报价率


def _visible(event: dict, as_of: datetime) -> bool:
    """已发生且已录入：发生时刻与录入时刻都不晚于 as_of（含边界）。"""

    return (rules.parse_utc_timestamp(event["at"]) <= as_of
            and rules.parse_utc_timestamp(event["recorded_at"]) <= as_of)


NO_FLAGS = {"outbound": 0, "confirmed": False, "advanced": False}


def _mirrors(events: list[dict]) -> dict:
    """镜像回执 → 它的事件行。只认同线索、同类型、同号的事件：报价或推进的事件号碰巧与旧回执同号不算。"""

    return {(event["lead_id"], RECEIPT_DIRECTION[event["type"]], event["event_id"]): event
            for event in events if event["type"] in RECEIPT_DIRECTION}


def lead_flags(receipts, events, *, as_of: datetime) -> dict:
    """按线索的回执读数，各读模型共用：outbound 是我方外发回执的条数，只认 direction=outbound；
    confirmed、advanced 只用 as_of 时已发生且已录入的买家来向记录。镜像回执跟随它的事件行（发生时刻与
    录入时刻都不晚于 as_of）；旧回执没有录入时刻，按可得的 sent_at 计，不假造录入时间。
    买家来向确认与推进不是外联。"""

    mirrors = _mirrors(events)
    flags: dict[str, dict] = {}
    for row in receipts:
        flag = flags.setdefault(row["lead_id"], dict(NO_FLAGS))
        direction = row["direction"]
        if direction == "outbound":
            flag["outbound"] += 1
        elif direction in ("buyer_confirmation", "buyer_advance"):
            mirror = mirrors.get((row["lead_id"], direction, row["receipt_id"]))
            if mirror is not None:
                if not _visible(mirror, as_of):
                    continue
            elif rules.parse_utc_timestamp(row["sent_at"]) > as_of:
                continue
            flag["confirmed" if direction == "buyer_confirmation" else "advanced"] = True
    return flags


def _bucket(visible: list[dict], deadline: datetime) -> str:
    """时限已满时的分桶，与 metrics._chain 同口径：报价是否有效按报价给出的时刻判，推进是否按时按推进时刻判。
    报价只对照最早的结构化确认；多次推进取最好的一桶。"""

    confirmation = next((e for e in visible if e["type"] == "buyer_confirmation"), None)
    if confirmation is None:
        # 旧回执只留下确认时刻，没有已确认的规格与数量，无从判定报价是否有效，不能据此判成功
        return "no_quote"
    quotes = {e["event_id"]: e for e in visible if e["type"] == "quote"}
    buckets = []
    for advance in (e for e in visible if e["type"] == "advance"):
        quote = quotes.get(advance["quote_event_id"])
        if quote is not None and not _advance_gaps(advance, confirmation, quote):
            buckets.append("success" if rules.parse_utc_timestamp(advance["at"]) <= deadline else "late_advance")
    if any(not validation.quote_gaps(q, confirmation, at=q["at"]) and rules.parse_utc_timestamp(q["at"]) <= deadline
           for q in quotes.values()):
        buckets.append("only_quote")
    return max(buckets or ["no_quote"], key=BUCKET_RANK.get)


def lead_outcome(legacy: list, events: list, *, hours: int, as_of: datetime) -> dict:
    """一条线索的报价率判定，只用 as_of 时已发生且已录入的事实。

    legacy：该线索的 buyer_confirmation 回执行（demand_receipts）。没有同号结构化事件的是旧库直接写入的回执，
    按可得的 sent_at 计；有同号确认事件的是镜像行，与事件行是同一条事实，只经事件行计一次。
    events：该线索的全部结构化事件（lead_events 的行）。
    返回 status 为 not_confirmed / immature / bucketed，bucketed 时另给 bucket。
    """

    # 只排除确认事件的镜像行：报价或推进的事件号碰巧与旧确认回执同号，不能吞掉那条旧确认
    seen = {event["event_id"] for event in events if event["type"] == "buyer_confirmation"}
    times = [row["sent_at"] for row in legacy
             if row["receipt_id"] not in seen and rules.parse_utc_timestamp(row["sent_at"]) <= as_of]
    visible = sorted((event for event in events if _visible(event, as_of)),
                     key=lambda event: _order(event, event["recorded_at"]))
    times += [event["at"] for event in visible if event["type"] == "buyer_confirmation"]
    outcome = {"status": "not_confirmed", "bucket": None}
    if not times:
        return outcome
    first = min(times, key=rules.parse_utc_timestamp)
    deadline = rules.parse_utc_timestamp(first) + timedelta(hours=hours)
    outcome.update(first_confirmed_at=first, quote_deadline_at=ocds.format_utc(deadline))
    if as_of < deadline:
        outcome["status"] = "immature"
    else:
        outcome.update(status="bucketed", bucket=_bucket(visible, deadline))
    return outcome


def rate_block(numerator: int, denominator: int, immature: int = 0, late: int = 0) -> dict:
    """与前端约定的 quote_rate 对象：四个非负整数加 0–1 的 rate，零分母为 None。"""

    return {"numerator": numerator, "denominator": denominator, "immature": immature, "late": late,
            "rate": round(numerator / denominator, 6) if denominator else None}


def batch_quote_rate(receipts, events, *, hours: int, as_of: datetime) -> dict:
    """批次报价率。receipts 是 demand_receipts 的行，events 是 lead_events(conn, batch_id)。
    分子＝按时成功的线索，分母＝报价时限已满的已确认线索，immature＝已确认但时限未满，late＝超期才推进
    且没有按时成功的线索。跨批的同名线索各批独立。"""

    grouped: dict[str, list] = {}
    for event in events:
        grouped.setdefault(event["lead_id"], []).append(event)
    legacy: dict[str, list] = {}
    for row in receipts:
        if row["direction"] == "buyer_confirmation":
            legacy.setdefault(row["lead_id"], []).append(row)
    counts = {"success": 0, "late_advance": 0, "matured": 0, "immature": 0}
    for lead_id in grouped.keys() | legacy.keys():
        outcome = lead_outcome(legacy.get(lead_id, []), grouped.get(lead_id, []), hours=hours, as_of=as_of)
        if outcome["status"] == "immature":
            counts["immature"] += 1
        elif outcome["status"] == "bucketed":
            counts["matured"] += 1                 # 仅报价与无报价只进分母，不单列
            if outcome["bucket"] in counts:
                counts[outcome["bucket"]] += 1
    return rate_block(counts["success"], counts["matured"], counts["immature"], counts["late_advance"])
