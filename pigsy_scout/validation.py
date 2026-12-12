"""M3.1 人工验证闭环：从通过 M2 筛选的候选打开询价 / Demo 任务，人工记录结果。

数据边界：
- 只有门禁通过且粗排通过的候选才能打开任务。A 的硬规则 reject / verify / 范围不符 /
  无入池证据，B 的 blocked / verify / no_demand 一律拒绝；通过筛选但缺供应商报价
  （模型待补）的候选允许询价。任务分支沿用 M2：A 为询价，B 按 stage 取 Demo 或询价。
- 事件是运营人工录入的事实，只追加；任务结果由事件推导，不单独改写。
  同一 (source, candidate_id, kind) 至多一条未关闭任务：重复触发不重复建任务。
- 供应商报价不会自动成为买家确认或推进；粉丝/受众兴趣只能记为 reply，永不计确认。
  运营发给买家的外联记为 role=operator 且带 recipient（须是该候选的付款方/博主）的 reply：M3.2 据此算“已联系”，
  不带 recipient 的 reply 只是普通往来记录。
  买家推进必须引用本任务内、覆盖已确认规格与数量、且早于推进时刻的报价。
- 每个事件文件显式声明 data_class，必须与任务一致：模拟与运营数据不混用。
- 建任务、记事件与关闭任务各自在一个事务内完成：提交前中断则一行都不留下。
"""

import hashlib
from datetime import timedelta
import json
import math
from pathlib import Path
import sqlite3

from . import ocds, rules
from .ranking import DATA_CLASSES, DATA_CLASS_LABELS

KINDS = ("demo", "inquiry")
KIND_LABELS = {"demo": "Demo", "inquiry": "询价"}

ROLES = ("buyer", "procurement_lead", "supplier", "audience", "operator")
ROLE_LABELS = {
    "buyer": "买家",
    "procurement_lead": "采购负责人",
    "supplier": "供应商",
    "audience": "粉丝/受众",
    "operator": "运营",
}
BUYER_ROLES = ("buyer", "procurement_lead")
ACTIONS = ("sample", "trial_order", "contract")
ACTION_LABELS = {"sample": "索样", "trial_order": "试单", "contract": "进入合同讨论"}

TYPES = (
    "buyer_confirmation", "quote", "advance", "reply", "reject", "expire", "withdraw", "demo",
)
TYPE_LABELS = {
    "buyer_confirmation": "买家确认",
    "quote": "供应商报价",
    "advance": "买家推进",
    "reply": "回复（不计确认/推进）",
    "reject": "买家拒绝",
    "expire": "超时",
    "withdraw": "运营淘汰",
    "demo": "Demo 文件",
}
# 事件类型 → (类型专属必填键, 类型专属可选键)。公共键另计。
EVENT_KEYS = {
    "buyer_confirmation": ({"organization", "spec", "quantity"}, set()),
    "quote": ({"supplier", "spec"}, {
        "quantity", "quantity_low", "quantity_high", "unit_price", "currency",
        "delivery_terms", "moq", "valid_until",
    }),
    "advance": ({"organization", "quote_event_id", "action"}, set()),
    "reply": (set(), {"recipient", "organization"}),
    "reject": ({"organization", "reason"}, set()),
    "expire": (set(), {"reason"}),
    "withdraw": ({"reason"}, set()),
    "demo": ({"file", "title"}, set()),
}
COMMON_REQUIRED = {"event_id", "data_class", "type", "at", "by", "role", "evidence_ref"}
COMMON_OPTIONAL = {"note"}
# 关闭任务的事件类型 → 任务结果
CLOSING_OUTCOMES = {"advance": "advanced", "reject": "rejected", "expire": "expired",
                    "withdraw": "withdrawn"}

STATE_LABELS = {
    "unconfirmed": "未确认（无买家确认证据）",
    "confirmed_awaiting_quote": "已确认·尚无报价",
    "confirmed_no_valid_quote": "已确认·报价不足（无有效报价）",
    "quoted_only": "仅报价（买家未推进）",
    "advanced": "买家愿推进",
    "rejected": "买家拒绝",
    "expired": "超时",
    "withdrawn": "运营淘汰",
}
OUTCOME_LABELS = {
    "pending": "进行中", "advanced": "买家愿推进", "rejected": "买家拒绝",
    "expired": "超时", "withdrawn": "运营淘汰",
}

# 只在首次写入验证任务时建表；M1/M2 命令与只读查询不碰这两张表。
TABLES_SQL = """
CREATE TABLE IF NOT EXISTS validation_tasks (
    task_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source           TEXT NOT NULL,
    candidate_id     TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('demo', 'inquiry')),
    status           TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    outcome          TEXT NOT NULL CHECK (outcome IN ('pending', 'advanced', 'rejected', 'expired', 'withdrawn')),
    data_class       TEXT NOT NULL CHECK (data_class IN ('simulated', 'operational')),
    model_id         TEXT NOT NULL,
    rule_id          TEXT NOT NULL,
    rule_version     TEXT NOT NULL,
    config_path      TEXT NOT NULL,
    config_version   TEXT NOT NULL,
    inputs_path      TEXT NOT NULL,
    inputs_sha256    TEXT NOT NULL,
    evaluated_at     TEXT NOT NULL,
    opened_at        TEXT NOT NULL,
    due_at           TEXT NOT NULL,
    owner            TEXT NOT NULL,
    question         TEXT NOT NULL,
    demand_quantity  REAL,
    origin           TEXT NOT NULL,
    scope_key        TEXT NOT NULL,
    payer_keys       TEXT NOT NULL,
    quote_deadline_hours INTEGER NOT NULL,
    quote_deadline_at TEXT,
    closed_at        TEXT,
    closing_event_id TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS validation_tasks_one_open
    ON validation_tasks (data_class, scope_key, kind) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS validation_events (
    event_seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      TEXT NOT NULL UNIQUE,
    task_id       INTEGER NOT NULL REFERENCES validation_tasks(task_id),
    type          TEXT NOT NULL CHECK (type IN ('buyer_confirmation', 'quote', 'advance', 'reply', 'reject', 'expire', 'withdraw', 'demo')),
    occurred_at   TEXT NOT NULL,
    recorded_at   TEXT NOT NULL,
    data_class    TEXT NOT NULL,
    payload       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS validation_events_by_task
    ON validation_events (task_id, occurred_at, event_seq);
CREATE UNIQUE INDEX IF NOT EXISTS validation_events_one_confirmation
    ON validation_events (task_id) WHERE type = 'buyer_confirmation';
"""


class ValidationError(Exception):
    """验证任务输入不合法或与已记录事实冲突；CLI 归入退出码 2。"""


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _create_tables(conn: sqlite3.Connection) -> None:
    """在调用方已开启的事务内建表，建表与写入一起提交或回滚。"""

    for stmt in TABLES_SQL.strip().split(";"):
        stmt = stmt.strip()
        if stmt:
            conn.execute(stmt)


def _parse_utc(text: str):
    """库里与事件里的时刻一律解析成 UTC datetime 再比较，不比较 ISO 文本。"""

    return rules.parse_utc_timestamp(text)


def scope_key(kind: str, *parts) -> str:
    """候选范围键：JSON 数组，逐项转义，不用分隔符手工拼接（避免值里含分隔符的歧义）。

    A：["tender", connector, ocid, round_id, lot_id]（同一采购标段，与候选 ID 写法无关）；
    B：["creator", platform, creator_id, candidate_id]（同一博主的不同需求是不同候选）。
    """

    return json.dumps([kind, *parts], ensure_ascii=False)


def _identity_key(text: str) -> str:
    return " ".join(text.split()).casefold()


def payer_keys_for(*values) -> list[str]:
    """候选付款方/博主身份的可接受写法（去空白、不区分大小写），空值不收。"""

    return sorted({_identity_key(v) for v in values if isinstance(v, str) and v.strip()})


def is_payer(task: dict, organization: str) -> bool:
    return _identity_key(organization) in json.loads(task["payer_keys"])


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{where} 应为非空字符串")
    return value.strip()


def _number(value, where, *, minimum=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValidationError(f"{where} 应为有限数字")
    if value < minimum:
        raise ValidationError(f"{where} 不应小于 {minimum:g}")
    return float(value)


def _object(value, required, optional, where):
    if not isinstance(value, dict):
        raise ValidationError(f"{where} 应为对象")
    missing = sorted(required - value.keys())
    unknown = sorted(value.keys() - required - optional)
    if missing:
        raise ValidationError(f"{where} 缺少字段：{', '.join(missing)}")
    if unknown:
        raise ValidationError(f"{where} 有未知字段：{', '.join(unknown)}")


def load_event_file(path: str) -> dict:
    """读取并校验事件文件，返回规范化事件（键已排序的普通字典）。"""

    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ValidationError(f"事件文件 {path} 不是 UTF-8 文本") from None
    except OSError as exc:
        raise ValidationError(f"读不了事件文件 {path}：{exc.strerror or exc}") from None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{path} 不是合法 JSON：{exc}") from None
    return parse_event(raw, path)


def parse_event(raw, where: str) -> dict:
    if not isinstance(raw, dict):
        raise ValidationError(f"{where} 应为 JSON 对象")
    event_type = _text(raw.get("type"), f"{where}.type")
    if event_type not in EVENT_KEYS:
        raise ValidationError(f"{where}.type 为 {event_type!r}，只能是 {' / '.join(TYPES)}")
    required, optional = EVENT_KEYS[event_type]
    _object(raw, COMMON_REQUIRED | required, COMMON_OPTIONAL | optional, where)

    event = {key: raw[key] for key in sorted(COMMON_REQUIRED | required | COMMON_OPTIONAL)
             if key in raw}
    event["event_id"] = _text(raw["event_id"], f"{where}.event_id")
    event["by"] = _text(raw["by"], f"{where}.by")
    event["evidence_ref"] = _text(raw["evidence_ref"], f"{where}.evidence_ref")
    if raw["data_class"] not in DATA_CLASSES:
        raise ValidationError(
            f"{where}.data_class 为 {raw['data_class']!r}，必须显式为 "
            f"{' / '.join(DATA_CLASSES)}"
        )
    if raw["role"] not in ROLES:
        raise ValidationError(f"{where}.role 为 {raw['role']!r}，只能是 {' / '.join(ROLES)}")
    role = raw["role"]
    if event_type in ("buyer_confirmation", "advance", "reject") and role not in BUYER_ROLES:
        # 粉丝兴趣、供应商转述、运营代填都不能充当买家确认 / 推进 / 拒绝
        raise ValidationError(
            f"{where}：{TYPE_LABELS[event_type]}须由买家或采购负责人提供"
            f"（{ROLE_LABELS.get(role, role)}不符）；粉丝兴趣请记为 reply"
        )
    if event_type == "quote" and role not in ("supplier", "operator"):
        raise ValidationError(f"{where}：供应商报价须由供应商提供或运营录入（role=supplier/operator）")
    if event_type in ("expire", "withdraw", "demo") and role != "operator":
        raise ValidationError(f"{where}：{TYPE_LABELS[event_type]}须由运营记录（role=operator）")
    try:
        event["at"] = ocds.format_utc(rules.parse_evaluated_at(raw["at"]))
    except ValueError as exc:
        raise ValidationError(f"{where}.at {exc}") from None

    if event_type == "buyer_confirmation":
        event["organization"] = _text(raw["organization"], f"{where}.organization")
        event["spec"] = _text(raw["spec"], f"{where}.spec")
        event["quantity"] = _number(raw["quantity"], f"{where}.quantity", minimum=1.0)
    elif event_type == "quote":
        event["supplier"] = _text(raw["supplier"], f"{where}.supplier")
        event["spec"] = _text(raw["spec"], f"{where}.spec")
        has_point = "quantity" in raw
        has_range = "quantity_low" in raw or "quantity_high" in raw
        if has_point and has_range:
            raise ValidationError(f"{where}：quantity 与 quantity_low/quantity_high 只能提供其一")
        if has_range and not ("quantity_low" in raw and "quantity_high" in raw):
            raise ValidationError(f"{where}：数量范围须同时提供 quantity_low 与 quantity_high")
        for key in ("quantity", "quantity_low", "quantity_high", "moq"):
            if key in raw:
                event[key] = _number(raw[key], f"{where}.{key}", minimum=1.0)
        if has_range and event["quantity_low"] > event["quantity_high"]:
            raise ValidationError(f"{where}：quantity_low 不应大于 quantity_high")
        if "unit_price" in raw:
            event["unit_price"] = _number(raw["unit_price"], f"{where}.unit_price")
        if "currency" in raw:
            event["currency"] = _text(raw["currency"], f"{where}.currency")
        if "delivery_terms" in raw:
            event["delivery_terms"] = _text(raw["delivery_terms"], f"{where}.delivery_terms")
        if "valid_until" in raw:
            # 有效期：带时区的 ISO 8601 时刻，且必须晚于报价时刻
            where_v = f"{where}.valid_until"
            try:
                valid_until = rules.parse_evaluated_at(_text(raw["valid_until"], where_v))
            except ValueError:
                raise ValidationError(
                    f"{where_v} 必须是带时区的 ISO 8601 时刻（如 2026-12-14T12:00:00+01:00）"
                ) from None
            if valid_until <= _parse_utc(event["at"]):
                raise ValidationError(f"{where_v} 必须晚于报价时刻 {event['at']}")
            event["valid_until"] = ocds.format_utc(valid_until)
    elif event_type == "advance":
        event["organization"] = _text(raw["organization"], f"{where}.organization")
        event["quote_event_id"] = _text(raw["quote_event_id"], f"{where}.quote_event_id")
        if raw["action"] not in ACTIONS:
            raise ValidationError(
                f"{where}.action 为 {raw['action']!r}，只能是 {' / '.join(ACTIONS)}"
            )
    elif event_type == "reply" and "recipient" in raw:
        # 运营外联：发给候选付款方/博主的联系记录（确实发出但未回信）；收件方身份在记录时核对
        if role != "operator":
            raise ValidationError(f"{where}：带 recipient 的 reply 是运营外联记录，role 须为 operator")
        event["recipient"] = _text(raw["recipient"], f"{where}.recipient")
    if event_type == "reply" and "organization" in raw:
        # 买家侧的普通回复写明组织：记录时核对是否本任务付款方，M3.2 只把对得上号的算作已联系
        event["organization"] = _text(raw["organization"], f"{where}.organization")
    elif event_type in ("reject", "withdraw"):
        event["reason"] = _text(raw["reason"], f"{where}.reason")
        if event_type == "reject":
            event["organization"] = _text(raw["organization"], f"{where}.organization")
    elif event_type == "expire":
        if "reason" in raw:
            event["reason"] = _text(raw["reason"], f"{where}.reason")
    elif event_type == "demo":
        event["file"] = _text(raw["file"], f"{where}.file")
        event["title"] = _text(raw["title"], f"{where}.title")
    return event


def payload_of(event: dict) -> str:
    return json.dumps(event, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------- 打开任务


def check_openable(entry: dict, *, is_creator: bool) -> str:
    """返回任务分支（demo / inquiry）；不能打开时抛 ValidationError。"""

    candidate_id = entry["candidate_id"]
    gate = entry["gate"]
    if gate["status"] != "pass":
        raise ValidationError(
            f"候选 {candidate_id} 未通过筛选门禁（{gate['status']}：{gate['reason']}）："
            "不能创建商业验证任务"
        )
    if not entry["coarse_pass"]:
        raise ValidationError(
            f"候选 {candidate_id} 未过粗排（{entry['coarse']['weighted']:.4f}）："
            "不是值得花时间核实的候选，不能创建商业验证任务"
        )
    if not is_creator:
        return "inquiry"
    if entry["no_demand_evidence"]:
        raise ValidationError(f"候选 {candidate_id} 没有需求证据：不能创建商业验证任务")
    return entry["stage"]  # demo | inquiry，与 M2.3 stage_of 一致


def dedup_scope_key(conn: sqlite3.Connection, data_class: str, scope_key: str, kind: str) -> str:
    """建任务判重用的范围键：同一商机（平台名只差大小写）另有任务时，用其中最早那个任务的范围键。

    open_task 按精确范围键判重，而范围键保留平台名原写法（G2 KEY · D8），同一条商机可以经另一种写法再开一份。
    这里把这类写法接回同一条规则：有精确匹配时原样返回，原规则不变；没有精确匹配、但同商机（同数据类、同分支、
    同博主、同候选）另有任务时，返回其中最早那个任务的范围键——进行中则由 open_task 原样返回它，已办结则按原规则
    拒绝，文案也在那里，不另写一份。

    建任务时调用方须处在写事务内：查到的任务到判定结束之间不会被并发请求改动。返回的键与入参不同时那个任务一定
    还在，open_task 走不到新建那一步，所以新建任务的范围键始终是请求的原写法。非博主范围键原样返回。
    """

    # 延迟导入：opportunity_identity 依赖 metrics，metrics 又依赖本模块，放在模块顶部会成环
    from . import opportunity_identity

    parts = opportunity_identity.creator_lead_parts(scope_key)
    if parts is None or not _table_exists(conn, "validation_tasks"):
        return scope_key
    platform = opportunity_identity.platform_identity(parts[1])
    aliases = {}
    if platform == "youtube":
        from . import creator_links
        aliases = creator_links.task_aliases(conn, data_class, scope_key)

    def current(key):
        key = opportunity_identity.unified_platform_lead_key(key) or key
        return aliases.get(key, key)

    other_spelling = None
    for row in conn.execute(
        "SELECT scope_key, origin FROM validation_tasks WHERE data_class = ? AND kind = ? ORDER BY task_id",
        (data_class, kind),
    ):
        if row["scope_key"] == scope_key:
            return scope_key
        found = opportunity_identity.creator_lead_parts(row["scope_key"] or "")
        same_opportunity = (found is not None and found[2:] == parts[2:]
                            and opportunity_identity.platform_identity(found[1]) == platform)
        if not same_opportunity and aliases and current(row["scope_key"]) == current(scope_key):
            if not creator_links.task_source_allowed(conn, row["origin"]):
                raise ValidationError("跨来源核查未通过授权检查，请先核实来源权限")
            same_opportunity = True
        if same_opportunity and other_spelling is None:
            other_spelling = row["scope_key"]
    return other_spelling or scope_key


def open_task(
    conn: sqlite3.Connection,
    *,
    entry: dict,
    kind: str,
    source: str,
    data_class: str,
    scope_key: str,
    payer_keys: list[str],
    quote_deadline_hours: int,
    model_id: str,
    rule_id: str,
    rule_version: str,
    config_path: str,
    config_version: str,
    inputs_path: str,
    inputs_sha256: str,
    evaluated_at: str,
    opened_at: str,
    due_at: str,
    owner: str,
    question: str,
    demand_quantity,
    origin: dict,
) -> tuple[dict, bool]:
    """建任务（幂等）。读已有任务、判断与写入在同一写事务内。

    去重键是 (data_class, scope_key, kind)：同一数据性质、同一真实候选范围、同一分支
    已有未关闭任务时直接返回它；已有办结任务时拒绝，不悄悄再建一条。
    博主线同一商机的平台名只差大小写时算同一候选范围（dedup_scope_key）；新建任务的范围键是请求的原写法。
    报价时限小时数随任务保存（quote_deadline_hours），确认时用它算 deadline，之后改配置不影响本任务。
    """

    if not owner.strip() or not question.strip():
        raise ValidationError("负责人与要消除的关键疑问都不能为空")
    if _parse_utc(due_at) <= _parse_utc(opened_at):
        raise ValidationError(f"期限 {due_at} 必须晚于打开时点 {opened_at}")
    if not payer_keys:
        raise ValidationError(
            f"候选 {entry['candidate_id']} 没有可核对的付款方/博主身份："
            "无法确认买家确认来自付款人，不能创建商业验证任务"
        )
    origin_json = json.dumps(origin, ensure_ascii=False, sort_keys=True)
    # 调用方已开启事务时加入其中（任务与调用方的其他写入同成同败），否则自管事务
    nested = bool(conn.in_transaction)
    if not nested:
        conn.execute("BEGIN IMMEDIATE")
    try:
        _create_tables(conn)
        existing = conn.execute(
            "SELECT * FROM validation_tasks WHERE data_class = ? AND scope_key = ?"
            " AND kind = ? ORDER BY task_id LIMIT 1",
            # 判重按同一商机取键；下面新建时写入的仍是请求的原范围键
            (data_class, dedup_scope_key(conn, data_class, scope_key, kind), kind),
        ).fetchone()
        if existing is not None:
            if existing["status"] == "open":
                if not nested:
                    conn.rollback()
                return dict(existing), False
            raise ValidationError(
                f"候选 {entry['candidate_id']} 已有办结任务 #{existing['task_id']}"
                f"（{OUTCOME_LABELS[existing['outcome']]}）：不重复创建；"
                "如确需重新验证，请另建候选并在交付记录里说明原因"
            )
        cursor = conn.execute(
            """
            INSERT INTO validation_tasks (
                source, candidate_id, kind, status, outcome, data_class, model_id, rule_id,
                rule_version, config_path, config_version, inputs_path, inputs_sha256,
                evaluated_at, opened_at, due_at, owner, question, demand_quantity, origin,
                scope_key, payer_keys, quote_deadline_hours
            ) VALUES (?, ?, ?, 'open', 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source, entry["candidate_id"], kind, data_class, model_id, rule_id, rule_version,
                config_path, config_version, inputs_path, inputs_sha256, evaluated_at, opened_at,
                due_at, owner.strip(), question.strip(), demand_quantity, origin_json,
                scope_key, json.dumps(payer_keys, ensure_ascii=False), quote_deadline_hours,
            ),
        )
        if not nested:
            conn.commit()
    except Exception:
        if not nested:
            conn.rollback()
        raise
    row = conn.execute(
        "SELECT * FROM validation_tasks WHERE task_id = ?", (cursor.lastrowid,)
    ).fetchone()
    return dict(row), True


# ---------------------------------------------------------------- 记录事件


def get_task(conn, task_id: int) -> dict:
    task = find_task(conn, task_id)
    if task is None:
        raise ValidationError(f"验证任务 #{task_id} 不存在")
    return task


def find_task(conn, task_id: int) -> dict | None:
    if not _table_exists(conn, "validation_tasks"):
        return None
    row = conn.execute(
        "SELECT * FROM validation_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    return None if row is None else dict(row)


def list_tasks(conn, *, status: str = "open", candidate_id: str | None = None) -> list[dict]:
    if not _table_exists(conn, "validation_tasks"):
        return []
    clauses, params = [], []
    if status != "all":
        clauses.append("status = ?")
        params.append(status)
    if candidate_id is not None:
        clauses.append("candidate_id = ?")
        params.append(candidate_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM validation_tasks {where} ORDER BY task_id", params
    ).fetchall()
    return [dict(row) for row in rows]


def task_events(conn, task_id: int) -> list[dict]:
    if not _table_exists(conn, "validation_events"):
        return []
    rows = conn.execute(
        "SELECT * FROM validation_events WHERE task_id = ? ORDER BY occurred_at, event_seq",
        (task_id,),
    ).fetchall()
    events = []
    for row in rows:
        event = json.loads(row["payload"])
        event["_seq"] = row["event_seq"]
        event["_recorded_at"] = row["recorded_at"]
        events.append(event)
    return events


def quote_gaps(quote: dict, confirmation: dict | None, *, at=None) -> list[str]:
    """有效报价须覆盖已确认的规格、数量，含价格、币种与交付条款，不早于确认；
    起订量不高于确认量；给出 valid_until 时在判定时刻 at 未过期。at 为 None 时不判过期。"""

    if confirmation is None:
        return ["尚无买家确认，无法判定有效性"]
    gaps = []
    if quote["spec"] != confirmation["spec"]:
        gaps.append(f"规格与买家确认不符（已确认：{confirmation['spec']}）")
    wanted = confirmation["quantity"]
    if "quantity" in quote:
        # 固定单量：须与确认量相符；数量更大的整批报价不是“覆盖”，是另一个需求
        matches = quote["quantity"] == wanted
    elif "quantity_low" in quote:
        # 明确给出范围时，范围须能覆盖确认量
        matches = quote["quantity_low"] <= wanted <= quote["quantity_high"]
    else:
        matches = False
    if not matches:
        gaps.append(f"数量与已确认数量 {wanted:g} 不符（固定单量须相等，范围须覆盖）")
    if "moq" in quote and quote["moq"] > wanted:
        # 买家按已确认数量拿不到这个价：须买整批才能成立
        gaps.append(f"起订量 MOQ {quote['moq']:g} 高于已确认数量 {wanted:g}")
    if "unit_price" not in quote:
        gaps.append("缺价格")
    if "currency" not in quote:
        gaps.append("缺币种")
    if "delivery_terms" not in quote:
        gaps.append("缺交付条款")
    if _parse_utc(quote["at"]) < _parse_utc(confirmation["at"]):
        gaps.append("报价早于买家确认时刻")
    if "valid_until" in quote and at is not None and _parse_utc(at) > _parse_utc(quote["valid_until"]):
        gaps.append(f"报价已过有效期（valid_until {quote['valid_until']}，判定时刻 {at}）")
    return gaps


def confirmation_of(events: list[dict]) -> dict | None:
    return next((e for e in events if e["type"] == "buyer_confirmation"), None)


def record_event(
    conn: sqlite3.Connection,
    *,
    task_id: int,
    event: dict,
    recorded_at: str,
) -> dict:
    """校验并追加一条事件；关闭类事件在同一事务里关闭任务。重复事件幂等。"""

    if event["type"] == "demo":
        # 先算文件指纹再比对重复：Demo 事件的内容包含指纹，重试同一文件才是同一事件
        path = Path(event["file"])
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise ValidationError(f"Demo 文件读不了 {path}：{exc.strerror or exc}") from None
        event = dict(
            event, file_sha256=hashlib.sha256(content).hexdigest(), file_bytes=len(content)
        )
    payload = payload_of(event)
    event_type = event["type"]
    closing = CLOSING_OUTCOMES.get(event_type)

    # 校验与写入同一写事务：并发记录时后到者在锁后才读到前者的结果，
    # “已有确认 / 已关闭 / 已有同 id 事件”都以提交后的库为准。
    # 调用方已开启事务时加入其中（事件与调用方的其他写入同成同败），否则自管事务
    nested = bool(conn.in_transaction)
    if not nested:
        conn.execute("BEGIN IMMEDIATE")
    try:
        _create_tables(conn)
        task = get_task(conn, task_id)
        if event["data_class"] != task["data_class"]:
            raise ValidationError(
                f"事件 data_class={event['data_class']} 与任务 #{task_id} 的 {task['data_class']} 不一致："
                "模拟与运营数据不得混用"
            )
        same_id = conn.execute(
            "SELECT task_id, payload FROM validation_events WHERE event_id = ?", (event["event_id"],)
        ).fetchone()
        if same_id is not None:
            if same_id["task_id"] == task_id and same_id["payload"] == payload:
                if not nested:
                    conn.rollback()
                return {"action": "duplicate", "event_seq": None}
            raise ValidationError(
                f"事件 {event['event_id']} 已存在且内容不同（或属于任务 #{same_id['task_id']}）："
                "同一 event_id 只能重试同一内容，更正请使用新的 event_id"
            )
        if task["status"] == "closed" and event_type != "reply":
            raise ValidationError(
                f"任务 #{task_id} 已关闭（{OUTCOME_LABELS[task['outcome']]}）："
                "关闭后只能补记 reply（不改变结果）"
            )
        events = task_events(conn, task_id)
        confirmation = confirmation_of(events)
        if event_type == "buyer_confirmation" and confirmation is not None:
            raise ValidationError(
                f"任务 #{task_id} 已有买家确认事件 {confirmation['event_id']}：不能重复确认"
            )
        if event_type in ("buyer_confirmation", "advance", "reject") \
                and not is_payer(task, event["organization"]):
            # 首次确认与确认前的拒绝都必须是候选本身的付款方/博主，不能由任意组织冒认
            raise ValidationError(
                f"组织 {event['organization']} 与候选 {task['candidate_id']} 的付款方/博主身份"
                f"（{' / '.join(json.loads(task['payer_keys']))}）不符：不能记录{TYPE_LABELS[event_type]}"
            )
        if event_type == "reply" and "organization" in event and not is_payer(task, event["organization"]):
            raise ValidationError(
                f"组织 {event['organization']} 与候选 {task['candidate_id']} 的付款方/博主身份不符："
                "不能记为该买家的回复"
            )
        if event_type == "reply" and "recipient" in event and not is_payer(task, event["recipient"]):
            raise ValidationError(
                f"收件方 {event['recipient']} 与候选 {task['candidate_id']} 的付款方/博主身份"
                f"（{' / '.join(json.loads(task['payer_keys']))}）不符：不能记为发给买家的外联"
            )
        if (event_type in ("advance", "reject") and confirmation is not None
                and _identity_key(event["organization"]) != _identity_key(confirmation["organization"])):
            raise ValidationError(
                f"买家不一致：确认方为 {confirmation['organization']}，本次为 {event['organization']}"
            )
        if event_type == "advance":
            if confirmation is None:
                raise ValidationError(f"任务 #{task_id} 尚无买家确认：不能记录买家推进")
            quote = next((e for e in events if e["event_id"] == event["quote_event_id"]), None)
            if quote is None or quote["type"] != "quote":
                raise ValidationError(
                    f"报价引用 {event['quote_event_id']} 不是任务 #{task_id} 内的报价事件"
                )
            gaps = quote_gaps(quote, confirmation, at=event["at"])
            if gaps:
                raise ValidationError(
                    f"报价 {quote['event_id']} 不是有效报价（{'；'.join(gaps)}）：不能据此推进"
                )
            if (_parse_utc(event["at"]) < _parse_utc(confirmation["at"])
                    or _parse_utc(event["at"]) < _parse_utc(quote["at"])):
                raise ValidationError(
                    f"时序错误：推进时刻 {event['at']} 早于买家确认（{confirmation['at']}）"
                    f"或报价（{quote['at']}）时刻"
                )
        if event_type == "expire" and _parse_utc(event["at"]) < _parse_utc(task["due_at"]):
            raise ValidationError(
                f"尚未到期：期限 {task['due_at']}，记录时刻 {event['at']}"
            )
        cursor = conn.execute(
            """
            INSERT INTO validation_events (event_id, task_id, type, occurred_at, recorded_at,
                                           data_class, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_id"], task_id, event_type, event["at"], recorded_at,
                event["data_class"], payload,
            ),
        )
        if event_type == "buyer_confirmation":
            # 报价时限冻结在任务上：确认时刻 + 建任务时保存的时限；之后改配置不改旧任务
            if task["quote_deadline_at"] is None:
                deadline = ocds.format_utc(
                    _parse_utc(event["at"]) + timedelta(hours=task["quote_deadline_hours"])
                )
                conn.execute(
                    "UPDATE validation_tasks SET quote_deadline_at = ? WHERE task_id = ?",
                    (deadline, task_id),
                )
        if closing:
            conn.execute(
                "UPDATE validation_tasks SET status = 'closed', outcome = ?, closed_at = ?,"
                " closing_event_id = ? WHERE task_id = ? AND status = 'open'",
                (closing, recorded_at, event["event_id"], task_id),
            )
        if not nested:
            conn.commit()
    except Exception:
        if not nested:
            conn.rollback()
        raise
    return {"action": "recorded", "event_seq": cursor.lastrowid}


# ---------------------------------------------------------------- 推导状态


def derive(task: dict, events: list[dict], *, reference_at=None) -> dict:
    """由任务与事件推导当前状态；不读任何单独保存的“确认/推进”标志。"""

    confirmation = confirmation_of(events)
    deadline = task["quote_deadline_at"]  # 首次确认时冻结，不随配置变化
    advancement = next((e for e in events if e["type"] == "advance"), None)
    # 有效期按推进时刻判定（已推进的任务保留当时事实）；未推进的按参照时点展示
    judge_at = advancement["at"] if advancement is not None else reference_at
    quotes = []
    for event in events:
        if event["type"] != "quote":
            continue
        gaps = quote_gaps(event, confirmation, at=judge_at)
        on_time = None
        if not gaps:
            on_time = _parse_utc(event["at"]) <= _parse_utc(deadline)
        quotes.append({
            "event_id": event["event_id"], "at": event["at"], "supplier": event["supplier"],
            "spec": event["spec"], "quantity": event.get("quantity"),
            "quantity_range": [event["quantity_low"], event["quantity_high"]]
            if "quantity_low" in event else None,
            "unit_price": event.get("unit_price"), "currency": event.get("currency"),
            "delivery_terms": event.get("delivery_terms"), "evidence_ref": event["evidence_ref"],
            "moq": event.get("moq"), "valid_until": event.get("valid_until"),
            "valid": not gaps, "on_time": on_time, "gaps": gaps,
        })
    valid = [q for q in quotes if q["valid"]]
    demo = next((e for e in reversed(events) if e["type"] == "demo"), None)
    demo_state = None
    if demo is not None:
        demo_state = demo_file_state(demo)

    outcome = task["outcome"]
    if outcome == "advanced":
        state = "advanced"
    elif outcome == "rejected":
        state = "rejected"
    elif outcome == "expired":
        state = "expired"
    elif outcome == "withdrawn":
        state = "withdrawn"
    elif confirmation is None:
        state = "unconfirmed"
    elif not quotes:
        state = "confirmed_awaiting_quote"
    elif not valid:
        state = "confirmed_no_valid_quote"
    else:
        state = "quoted_only"
    overdue = bool(
        task["status"] == "open" and reference_at is not None
        and _parse_utc(reference_at) > _parse_utc(task["due_at"])
    )
    return {
        "state": state,
        "state_label": STATE_LABELS[state],
        "overdue": overdue,
        "confirmation": confirmation,
        "quote_deadline_at": deadline,
        "quote_count": len(quotes),
        "valid_quote_count": len(valid),
        "quotes": quotes,
        "advancement": advancement,
        "advancement_on_time": (
            _parse_utc(advancement["at"]) <= _parse_utc(deadline)
            if advancement is not None and deadline else None
        ),
        "demo": demo_state,
    }


def demo_file_state(demo: dict, *, root: str = ".") -> dict:
    """Demo 文件是否仍可打开：存在且 sha256 与记录一致。"""

    path = Path(demo["file"])
    if not path.is_absolute():
        path = Path(root) / path
    state = {
        "event_id": demo["event_id"], "file": demo["file"], "title": demo["title"],
        "recorded_at": demo["at"], "file_sha256": demo.get("file_sha256"),
        "openable": False, "problem": None,
    }
    try:
        content = path.read_bytes()
    except OSError as exc:
        state["problem"] = f"文件缺失或读不了：{exc.strerror or exc}"
        return state
    if hashlib.sha256(content).hexdigest() != demo.get("file_sha256"):
        state["problem"] = "文件内容已变更（sha256 与记录不一致）"
        return state
    state["openable"] = True
    state["content"] = content.decode("utf-8", errors="replace")
    return state
