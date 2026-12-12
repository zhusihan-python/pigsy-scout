"""电子元件需求运营批次 · 工作台接入（DEMAND-PILOT.md「工作台交付」）。

把已在运营记录里整理过的需求线索、供应渠道证据和我方已发布的外联回帖，按批次导入工作台库，
并从本地 Web 正常导航可见（/demand-pilot、/demand-pilot/<batch_id>、/demand-pilot/<batch_id>/<lead_id>）。

边界：
- 只记录，不推进：付款人未知，导入不建询价任务、不写验证事件、不记买家确认，也不给出粗排 / 精排成绩。
- 回执是独立记录，标明我方外发、联系角色和实际时间；它不是买家回复，不计确认或通过验证。
- 买家侧的事实（确认、报价、推进）不走清单，用独立的证据文件追加到已有批次的线索上（import-evidence，
  规则在 demand_evidence）。确认与推进在回执表里各有一行镜像（方向 buyer_confirmation / buyer_advance），
  所以下面的计数与页面不改读法就与报价率一致；它们不是外联，外联仍只认 direction=outbound。
- 去重键是「来源站点 + 原帖」的稳定键 post_key：同帖不同 slug、带片段或追踪参数、DigiKey 楼层链接都归为
  同一帖。批内清单重复或跨批撞键都拒绝，整批回滚。
- 整批一个事务：清单先全量校验，任何一条不合格即整批回滚。批次元数据冻结清单文件指纹，同一 batch_id
  换了内容（包括换光 lead_id）一律拒绝，要改内容请另建 batch_id。
- 导入绑定实际运行中的普通工作台：由持有该工作台的服务进程执行，显式 --replay 的服务拒绝导入并
  不列出任何运营线索。普通服务因 data/ 缺历史批次而自动回退展示样本，不影响运营线索的展示与导入。
- 导入不发任何网络请求；对外联系不由本模块执行。
"""

from __future__ import annotations

import argparse
import contextlib
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import urlencode, urlsplit

from . import demand_evidence

BATCH_ROUTE = "/demand-pilot"
IMPORT_ROUTE = re.compile(r"^/demand-pilot/import$")
EVIDENCE_IMPORT_ROUTE = re.compile(r"^/demand-pilot/import-evidence$")
BATCH_PAGE_ROUTE = re.compile(r"^/demand-pilot/([a-z0-9][a-z0-9-]{0,63})$")
LEAD_ROUTE = re.compile(r"^/demand-pilot/([a-z0-9][a-z0-9-]{0,63})/([a-z0-9][a-z0-9-]{0,63})$")
ID_RE = r"[a-z0-9][a-z0-9-]{0,63}"
DATA_FILE = Path(__file__).resolve().parent.parent / "fixtures" / "demand-pilot-20261202" / "leads.json"
DEFAULT_QUOTE_HOURS = 72
OBSERVATION_DAYS = 14
# 发现时间只有北京时间的日期，没有时分秒。保守起见把发现时刻记为当天最后一刻：
# 北京时间「发现日 + 15 天」的 00:00 起才算满 14 × 24 小时，不把日期当 UTC 零点。
BEIJING = timezone(timedelta(hours=8))

STATUS_LABELS = {
    "manual": "待人工跟进",
    "contacted_poster": "已联系发帖人",
    "contacted_relay": "已联系转述人",
}
STATUS_BADGE = {"manual": "amber", "contacted_poster": "blue", "contacted_relay": "purple"}
RECIPIENT_ROLE_LABELS = {"poster": "发帖人", "relay": "转述人", "buyer": "买家", "procurement_lead": "采购负责人"}
# 清单里能写的联系角色只有这两种；买家与采购负责人两种角色只经证据文件进入（demand_evidence）
MANIFEST_CONTACT_ROLES = ("poster", "relay")
DIRECTION_LABELS = {"outbound": "我方外发", "buyer_confirmation": "买家来向确认", "buyer_advance": "买家推进"}
EVENT_TYPE_LABELS = {"buyer_confirmation": "买家确认", "quote": "供应商报价", "advance": "买家推进"}
QUOTE_KEYS = ("numerator", "denominator", "immature", "late")
# 报价率对象的唯一写法（合计与 UI 后端复用）：四个非负整数加 0–1 的 rate，零分母为 None
rate_block = demand_evidence.rate_block
BASIS_BADGE = {"当日实页": "green", "上周索引快照": "amber", "两周前卖家页索引": "amber", "上月索引": "amber",
               "当日索引": "amber", "原厂文档": "blue", "原厂产品页": "blue", "商品图片": "grey",
               "渠道政策页": "grey", "渠道商品页": "grey"}
WORKBENCH_TABLES = ("sources", "scouts", "scout_versions", "runs")

SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS demand_batches (
    batch_id             TEXT PRIMARY KEY,
    title                TEXT NOT NULL,
    data_class           TEXT NOT NULL CHECK (data_class = 'operational'),
    record_source        TEXT NOT NULL,
    first_discovered_at  TEXT NOT NULL,
    quote_deadline_hours INTEGER NOT NULL,
    file_sha256          TEXT NOT NULL,
    file_path            TEXT NOT NULL,
    imported_at          TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS demand_leads (
    batch_id     TEXT NOT NULL REFERENCES demand_batches(batch_id),
    lead_id      TEXT NOT NULL,
    post_key     TEXT NOT NULL UNIQUE,
    data_json    TEXT NOT NULL,
    PRIMARY KEY (batch_id, lead_id)
)""",
    """CREATE TABLE IF NOT EXISTS demand_evidence (
    batch_id     TEXT NOT NULL REFERENCES demand_batches(batch_id),
    lead_id      TEXT NOT NULL,
    evidence_no  INTEGER NOT NULL,
    part         TEXT NOT NULL,
    channel      TEXT NOT NULL,
    basis        TEXT NOT NULL,
    observed_at  TEXT NOT NULL,
    observation  TEXT NOT NULL,
    url          TEXT NOT NULL,
    PRIMARY KEY (batch_id, lead_id, evidence_no)
)""",
    """CREATE TABLE IF NOT EXISTS demand_receipts (
    batch_id       TEXT NOT NULL REFERENCES demand_batches(batch_id),
    lead_id        TEXT NOT NULL,
    receipt_id     TEXT NOT NULL,
    direction      TEXT NOT NULL CHECK (direction IN ('outbound', 'buyer_confirmation', 'buyer_advance')),
    recipient_role TEXT NOT NULL,
    recipient      TEXT NOT NULL,
    sent_at        TEXT NOT NULL,
    sender         TEXT NOT NULL,
    url            TEXT NOT NULL,
    body           TEXT NOT NULL,
    result         TEXT NOT NULL,
    PRIMARY KEY (batch_id, lead_id, receipt_id)
)""",
)


class DemandPilotError(Exception):
    """清单不合法、目标不是可写的普通工作台，或同批次内容已变 / 原帖撞键。"""


def e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def badge(text: str, kind: str = "grey") -> str:
    return f'<span class="badge badge-{kind}">{e(text)}</span>'


def _link(label: str, url: str) -> str:
    return f'<a href="{e(url)}" target="_blank" rel="noopener noreferrer nofollow">{e(label)} ↗</a>'


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _http_url(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DemandPilotError(f"{where} 缺少链接")
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise DemandPilotError(f"{where} 的链接只允许 http(s)：{value!r}")
    return value.strip()


def post_key(url: str) -> str:
    """「来源站点 + 原帖」的稳定键。去掉协议、片段和全部查询参数（含追踪参数），slug 不参与：
    Discourse 论坛 `/t/[<slug>/]<id>[/<楼层>]`（`/t/73354`、`/t/x/73354/4` 是同一主题）与
    Stack Exchange `/questions/<id>[/<slug>]` 只取帖子号，
    `<slug>-<id>` 形式只取所在版块和编号。"""

    parts = urlsplit(url.strip())
    host = parts.netloc.lower().rsplit("@", 1)[-1].split(":", 1)[0]
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/").lower()
    # slug 不会是纯数字：`/t/73354/4` 的 73354 是主题号、4 是楼层，不能把 73354 当 slug
    forum = re.fullmatch(r"/t/(?:(?:[^/]*[^/\d][^/]*/)?)(\d+)(?:/\d+)?", path)
    if forum:
        return f"{host}/t/{forum.group(1)}"
    question = re.fullmatch(r"/questions/(\d+)(?:/[^/]+)?", path)
    if question:
        return f"{host}/questions/{question.group(1)}"
    slug_id = re.fullmatch(r"(.*/)[^/]*?-(\d{4,})", path)
    if slug_id:
        return f"{host}{slug_id.group(1).rstrip('/')}/{slug_id.group(2)}"
    return f"{host}{path}"


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DemandPilotError(f"{where} 必须是非空字符串")
    return value


def _validate_receipt(r, where: str) -> None:
    if not isinstance(r, dict):
        raise DemandPilotError(f"{where} 不是对象")
    _text(r.get("receipt_id"), f"{where}.receipt_id")
    if r.get("direction") != "outbound" or r.get("kind") not in MANIFEST_CONTACT_ROLES:
        raise DemandPilotError(f"{where} 只能记录我方外发（direction=outbound）及联系角色 kind")
    for key in ("sender", "recipient", "body"):
        _text(r.get(key), f"{where}.{key}")
    try:
        at = datetime.fromisoformat(_text(r.get("sent_at"), f"{where}.sent_at").replace("Z", "+00:00"))
    except ValueError:
        raise DemandPilotError(f"{where}.sent_at 不是 ISO 8601 时刻") from None
    if at.tzinfo is None:
        raise DemandPilotError(f"{where}.sent_at 必须带时区")
    r["sent_at"] = at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    r["url"] = _http_url(r.get("url"), f"{where} 回帖链接")
    if not isinstance(r.get("result", ""), str):
        raise DemandPilotError(f"{where}.result 必须是字符串")


def load_batch(path=DATA_FILE) -> tuple[dict, str]:
    """读取并整体校验清单（含页面渲染要读的每个字段）；返回 (清单, 文件 sha256)。不合格即抛错，不碰库。"""

    raw = Path(path).read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise DemandPilotError(f"清单不是合法 JSON：{exc}") from None
    for key in ("batch_id", "title", "data_class", "record_source", "recorded_at"):
        _text(data.get(key), f"清单 {key}")
    if data["data_class"] != "operational":
        raise DemandPilotError(f"清单 data_class 必须为 operational，现为 {data['data_class']!r}")
    if not re.fullmatch(ID_RE, data["batch_id"]):
        raise DemandPilotError(f"batch_id 只能用小写字母、数字和连字符：{data['batch_id']!r}")
    if not isinstance(data["leads"], list):
        raise DemandPilotError("清单 leads 必须是数组")
    if not data["leads"]:
        raise DemandPilotError("清单没有线索")
    first = data.get("first_discovered_at") or data["recorded_at"]
    try:
        date.fromisoformat(first)
    except (TypeError, ValueError):
        raise DemandPilotError(f"首次发现日 {first!r} 不是 ISO 日期") from None
    hours = data.get("quote_deadline_hours", DEFAULT_QUOTE_HOURS)
    if not isinstance(hours, int) or isinstance(hours, bool) or hours <= 0:
        raise DemandPilotError("quote_deadline_hours 必须是正整数")
    data["quote_deadline_hours"] = hours
    data["first_discovered_at"] = first
    seen_ids, seen_posts = {}, {}
    for lead in data["leads"]:
        if not isinstance(lead, dict) or not re.fullmatch(ID_RE, str(lead.get("lead_id") or "")):
            raise DemandPilotError(f"lead_id 缺失或只能用小写字母、数字和连字符：{lead.get('lead_id')!r}")
        where = f"{data['batch_id']}/{lead['lead_id']}"
        if lead["lead_id"] in seen_ids:
            raise DemandPilotError(f"{where}：清单内 lead_id 重复")
        seen_ids[lead["lead_id"]] = True
        _text(lead.get("title"), f"{where}.title")
        _text(lead.get("posted_at"), f"{where}.posted_at")
        _text(lead.get("post_summary"), f"{where}.post_summary")
        _text(lead.get("next_check"), f"{where}.next_check")
        if lead.get("status") not in STATUS_LABELS:
            raise DemandPilotError(f"{where} 的 status 不在 {sorted(STATUS_LABELS)}")
        lead["post_url"] = _http_url(lead.get("post_url"), f"{where} 原帖")
        key = post_key(lead["post_url"])
        if key in seen_posts:
            raise DemandPilotError(f"{where} 与 {seen_posts[key]} 是同一原帖（{key}）：按来源 + 原帖去重，不能重复入池")
        seen_posts[key] = lead["lead_id"]
        lead["post_key"] = key
        if not isinstance(lead.get("parts"), list) or not lead["parts"]:
            raise DemandPilotError(f"{where}.parts 不能为空")
        for part in lead["parts"]:
            if not isinstance(part, dict):
                raise DemandPilotError(f"{where}.parts 的元素不是对象")
            _text(part.get("part"), f"{where}.parts[].part")
            _text(part.get("manufacturer"), f"{where}.parts[{part.get('part')}].manufacturer")
            _text(part.get("role"), f"{where}.parts[{part.get('part')}].role")
        if not isinstance(lead.get("related_urls", []), list):
            raise DemandPilotError(f"{where}.related_urls 必须是数组")
        for item in lead.get("related_urls", []):
            _text(item.get("label"), f"{where}.related_urls[].label")
            item["url"] = _http_url(item.get("url"), f"{where} 相关链接 {item.get('label')}")
        if "author" in lead:
            _text(lead["author"], f"{where}.author")
        if lead.get("contact") is not None:
            _text(lead["contact"], f"{where}.contact")
        if not isinstance(lead.get("payer_keys", []), list):
            raise DemandPilotError(f"{where}.payer_keys 必须是数组")
        if not isinstance(lead.get("receipts", []), list) or not isinstance(lead.get("supply_evidence"), list):
            raise DemandPilotError(f"{where}.receipts / supply_evidence 必须是数组")
        ids = [r.get("receipt_id") if isinstance(r, dict) else None for r in lead["receipts"]]
        if len(set(ids)) != len(ids):
            raise DemandPilotError(f"{where} 的 receipt_id 缺失或重复")
        for r in lead["receipts"]:
            _validate_receipt(r, f"{where}/{r.get('receipt_id') if isinstance(r, dict) else '?'}")
        if not lead["supply_evidence"]:
            raise DemandPilotError(f"{where} 没有供应证据")
        for item in lead["supply_evidence"]:
            if not isinstance(item, dict):
                raise DemandPilotError(f"{where} 的供应证据元素不是对象")
            for field in ("part", "channel", "basis", "observed_at", "observation"):
                _text(item.get(field), f"{where} 供应证据 {item.get('part')}.{field}")
            item["url"] = _http_url(item.get("url"), f"{where} 供应证据 {item.get('part')}")
    return data, sha256(raw).hexdigest()


def _connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(db_path).resolve()), timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _guard_workbench_db(db_path: Path, conn) -> None:
    """只接受已初始化的工作台库：未初始化的空文件、采购历史库（data/ops-*、fts-*）都不收。"""

    if not db_path.is_file() or db_path.stat().st_size == 0:
        raise DemandPilotError(f"工作台库不存在或未初始化：{db_path}")
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    missing = [t for t in WORKBENCH_TABLES if t not in names]
    if missing:
        raise DemandPilotError(f"{db_path.name} 不是已初始化的工作台库（缺 {', '.join(missing)}）")


def import_batch(db_path, data_file=DATA_FILE, *, now: datetime | None = None) -> dict:
    """幂等导入：同一清单重复执行不增加批次、线索、证据或回执。整批一个事务，失败整批回滚。"""

    db_path = Path(db_path).resolve()
    data, file_sha = load_batch(data_file)
    batch_id = data["batch_id"]
    now_text = _utc(now or datetime.now(timezone.utc))
    file_path = str(Path(data_file).resolve())
    actions = {"batch_created": 0, "leads_added": 0, "evidence_rows": 0, "receipt_rows": 0}
    with contextlib.closing(_connect(db_path)) as conn:
        _guard_workbench_db(db_path, conn)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA_STATEMENTS:
                conn.execute(statement)
            frozen = conn.execute(
                "SELECT file_sha256 FROM demand_batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if frozen is not None and frozen["file_sha256"] != file_sha:
                raise DemandPilotError(
                    f"{batch_id} 的清单指纹已变（库内 {frozen['file_sha256'][:16]}，文件 {file_sha[:16]}）："
                    "批次元数据冻结首次导入的指纹，换内容（包括换光 lead_id）请另建 batch_id")
            # 跨批撞原帖：别的批次已入池的 post_key 不能再入；本批自己的线索除外（复导时原样覆盖）
            for lead in data["leads"]:
                clash = conn.execute(
                    "SELECT batch_id, lead_id FROM demand_leads WHERE post_key = ? AND NOT (batch_id = ? AND lead_id = ?)",
                    (lead["post_key"], batch_id, lead["lead_id"])).fetchone()
                if clash is not None:
                    raise DemandPilotError(
                        f"{batch_id}/{lead['lead_id']} 与 {clash['batch_id']}/{clash['lead_id']} 是同一原帖"
                        f"（{lead['post_key']}）：已入池的需求不重复计数，整批回滚")
            if frozen is None:
                conn.execute(
                    "INSERT INTO demand_batches (batch_id, title, data_class, record_source, first_discovered_at,"
                    " quote_deadline_hours, file_sha256, file_path, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (batch_id, data["title"], data["data_class"], data["record_source"], data["first_discovered_at"],
                     data["quote_deadline_hours"], file_sha, file_path, now_text))
                actions["batch_created"] = 1
            for lead in data["leads"]:
                lead_id = lead["lead_id"]
                known = conn.execute("SELECT 1 FROM demand_leads WHERE batch_id = ? AND lead_id = ?",
                                     (batch_id, lead_id)).fetchone()
                actions["leads_added"] += 0 if known else 1
                conn.execute(
                    "INSERT INTO demand_leads (batch_id, lead_id, post_key, data_json) VALUES (?, ?, ?, ?)"
                    " ON CONFLICT (batch_id, lead_id) DO UPDATE SET post_key = excluded.post_key,"
                    " data_json = excluded.data_json",
                    (batch_id, lead_id, lead["post_key"],
                     json.dumps(lead, ensure_ascii=False, sort_keys=True)))
                conn.execute("DELETE FROM demand_evidence WHERE batch_id = ? AND lead_id = ?", (batch_id, lead_id))
                for no, item in enumerate(lead["supply_evidence"], 1):
                    conn.execute(
                        "INSERT INTO demand_evidence (batch_id, lead_id, evidence_no, part, channel, basis,"
                        " observed_at, observation, url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (batch_id, lead_id, no, item["part"], item["channel"], item["basis"],
                         item["observed_at"], item["observation"], item["url"]))
                    actions["evidence_rows"] += 1
                for r in lead["receipts"]:
                    conn.execute(
                        "INSERT INTO demand_receipts (batch_id, lead_id, receipt_id, direction, recipient_role,"
                        " recipient, sent_at, sender, url, body, result) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                        " ON CONFLICT (batch_id, lead_id, receipt_id) DO UPDATE SET direction = excluded.direction,"
                        " recipient_role = excluded.recipient_role, recipient = excluded.recipient,"
                        " sent_at = excluded.sent_at, sender = excluded.sender, url = excluded.url,"
                        " body = excluded.body, result = excluded.result",
                        (batch_id, lead_id, r["receipt_id"], r["direction"], r["kind"], r["recipient"],
                         r["sent_at"], r["sender"], r["url"], r["body"], r.get("result", "")))
                    actions["receipt_rows"] += 1
            state = summarise(conn, batch_id, as_of=now)
            all_batches = totals(conn, as_of=now)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    state["actions"] = actions
    state["all_batches"] = all_batches
    return state


def import_lead_evidence(db_path, evidence_file, *, now: datetime | None = None) -> dict:
    """把一份证据文件追加到已有批次的线索上（规则见 demand_evidence）。幂等：同一文件重复执行不增加事件
    或回执。录入时刻取 now（缺省为当前时刻），文件里给不了。整份文件一个事务，失败整份回滚。"""

    db_path = Path(db_path).resolve()
    evidence = demand_evidence.load_evidence(evidence_file)
    # 录入时刻、批次读数与合计共用同一个时点
    moment = now or datetime.now(timezone.utc)
    recorded_at = _utc(moment)
    with contextlib.closing(_connect(db_path)) as conn:
        _guard_workbench_db(db_path, conn)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")
        try:
            actions = demand_evidence.append_events(conn, evidence, recorded_at=recorded_at)
            state = summarise(conn, evidence["batch_id"], as_of=moment)
            all_batches = totals(conn, as_of=moment)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    state["actions"] = actions
    state["all_batches"] = all_batches
    return state


def maturity_boundary(first_discovered_at: str) -> datetime:
    """首次发现只有北京时间日期：发现日当天结束（次日 00:00 +08:00）再满 14 × 24 小时的时刻（UTC）。"""

    day = date.fromisoformat(first_discovered_at)
    return datetime.combine(day + timedelta(days=OBSERVATION_DAYS + 1), time.min, tzinfo=BEIJING)


def _as_utc(now: datetime | None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def summarise(conn, batch_id: str, *, as_of: datetime | None = None) -> dict:
    """按批次从库里复算。买家确认只认 buyer_confirmation 记录，通过验证只认 buyer_advance 记录；
    回执表的外发记录两者都不算。两项都按线索去重：同一条线索的多张回执只计一次；跨批的同名线索各批独立。
    确认率只在观察期（首次发现起 14 天）已满的线索上才有分母。
    买家确认与通过验证只用 as_of 时已发生且已录入的记录：证据导入的镜像回执跟随事件行，旧回执没有录入时刻、
    按可得的 sent_at 计。quote_rate 是限时有效报价率，由 demand_evidence 复算：分母是报价时限已满的已确认
    线索；旧的确认回执也留在分母里，但没有可绑定的有效报价，不产生分子；没有已确认线索时为 0/0。"""

    # 一次调用只取一次时点，成熟、计数与报价率共用
    at = _as_utc(as_of)
    meta = conn.execute("SELECT * FROM demand_batches WHERE batch_id = ?", (batch_id,)).fetchone()
    leads = conn.execute("SELECT lead_id FROM demand_leads WHERE batch_id = ?", (batch_id,)).fetchall()
    receipts = conn.execute(
        "SELECT lead_id, direction, receipt_id, sent_at FROM demand_receipts WHERE batch_id = ?", (batch_id,)).fetchall()
    evidence = conn.execute("SELECT count(*) FROM demand_evidence WHERE batch_id = ?", (batch_id,)).fetchone()[0]
    events = demand_evidence.lead_events(conn, batch_id)
    flags = demand_evidence.lead_flags(receipts, events, as_of=at)
    outbound = [r["lead_id"] for r in receipts if r["direction"] == "outbound"]
    confirmed = {lead_id for lead_id, flag in flags.items() if flag["confirmed"]}
    advanced = {lead_id for lead_id, flag in flags.items() if flag["advanced"]}
    boundary = maturity_boundary(meta["first_discovered_at"])
    matured = len(leads) if at >= boundary else 0
    quote = demand_evidence.batch_quote_rate(
        receipts, events, hours=meta["quote_deadline_hours"], as_of=at)
    return {
        "batch_id": batch_id,
        "title": meta["title"],
        "first_discovered_at": meta["first_discovered_at"],
        "observation_days": OBSERVATION_DAYS,
        # 时间精度说明：发现日为北京时间日期，成熟时点保守取当天结束 + 14 天
        "observation_end": boundary.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S%z") + "（北京时间，保守）",
        "observation_end_utc": _utc(boundary),
        "matured": matured,
        "immatured": len(leads) - matured,
        "quote_deadline_hours": meta["quote_deadline_hours"],
        "file_sha256": meta["file_sha256"],
        "leads": len(leads),
        "evidence": evidence,
        "receipts": len(outbound),
        "contacted_leads": len(set(outbound)),
        "buyer_confirmed": len(confirmed),
        "validated": len(advanced),
        "quote_rate": quote,
    }


def totals(conn, *, as_of: datetime | None = None) -> dict:
    """全部批次合计。各批次按「批次 + lead_id」独立存放，互不串计；原帖跨批不重复。
    报价率合计按分子、分母相加后再算比率，不对各批比率取平均。各批次共用入口处取定的同一个时点。"""

    at = _as_utc(as_of)
    states = [summarise(conn, row["batch_id"], as_of=at) for row in
              conn.execute("SELECT batch_id FROM demand_batches ORDER BY rowid")]
    keys = ("leads", "evidence", "receipts", "buyer_confirmed", "validated", "contacted_leads",
            "matured", "immatured")
    quote = rate_block(*(sum(s["quote_rate"][key] for s in states) for key in QUOTE_KEYS))
    return {"batches": len(states), **{key: sum(s[key] for s in states) for key in keys}, "quote_rate": quote}


def list_states(db_path, *, as_of: datetime | None = None) -> list[dict]:
    db_path = Path(db_path)
    if not db_path.is_file():
        return []
    with contextlib.closing(_connect(db_path)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'demand_batches'").fetchone():
            return []
        at = _as_utc(as_of)
        return [summarise(conn, row["batch_id"], as_of=at) for row in
                conn.execute("SELECT batch_id FROM demand_batches ORDER BY rowid")]


# ---------------------------------------------------------------- 页面


def _confirm_cell(state: dict) -> str:
    if state["matured"]:
        return (f'{state["buyer_confirmed"]}/{state["matured"]}'
                f'<br><span class="sub">观察期已满 {state["matured"]} 条</span>')
    return (f'{state["buyer_confirmed"]} 条'
            f'<br><span class="sub">观察期未满 {state["immatured"]} 条，不给确认率</span>')


def _quote_window(state: dict) -> str:
    """批次页「报价窗」一行。零分母也写出分子、分母与「暂无数据」，并说明原因（V1 对无成熟样本的要求）：
    尚无买家确认是未起算；已确认但时限都未满是到期后才计入分母。有已满样本时给 1 位小数的百分比。"""

    q, hours = state["quote_rate"], state["quote_deadline_hours"]
    window = f"自首次买家确认时刻起 {hours} 小时（含边界）"
    if not q["denominator"] and not q["immature"]:
        return f"{window}；本批尚无买家确认，未起算。限时有效报价率 0/0 · 暂无数据"
    text = (f"{window}；时限已满 {q['denominator']} 条，其中按时 {q['numerator']} 条、超期推进 {q['late']} 条；"
            f"时限未满 {q['immature']} 条，到期后才计入分母")
    if q["rate"] is None:
        return text + "。限时有效报价率 0/0 · 暂无数据"
    return text + f"。限时有效报价率 {q['numerator']}/{q['denominator']}（{q['rate']:.1%}）"


def _lead_rows(conn, batch_id: str) -> str:
    rows = []
    receipts = conn.execute(
        "SELECT lead_id, direction, receipt_id, sent_at FROM demand_receipts WHERE batch_id = ?", (batch_id,)).fetchall()
    flags = demand_evidence.lead_flags(
        receipts, demand_evidence.lead_events(conn, batch_id), as_of=datetime.now(timezone.utc))
    for row in conn.execute(
            "SELECT lead_id, data_json FROM demand_leads WHERE batch_id = ? ORDER BY rowid", (batch_id,)):
        lead = json.loads(row["data_json"])
        state = flags.get(row["lead_id"], demand_evidence.NO_FLAGS)
        outbound, confirmed, advanced = state["outbound"], state["confirmed"], state["advanced"]
        href = f"{BATCH_ROUTE}/{e(batch_id)}/{e(row['lead_id'])}"
        rows.append(
            f'<tr data-demand-lead="{e(batch_id)}/{e(row["lead_id"])}" data-post-key="{e(lead["post_key"])}"><td>'
            f'<a href="{href}"><strong>{e(lead["title"])}</strong></a><br><span class="sub">{e(lead.get("author") or "未知")}'
            f'</span></td>'
            f'<td class="mono">{e("、".join(p["part"] for p in lead["parts"]))}</td>'
            f"<td>{badge(STATUS_LABELS[lead['status']], STATUS_BADGE[lead['status']])}</td>"
            f'<td class="num">{len(lead["supply_evidence"])}</td><td class="num">{outbound}</td>'
            f"<td>{badge('已确认' if confirmed else '未确认', 'green' if confirmed else 'grey')}</td>"
            f"<td>{badge('通过' if advanced else '未通过', 'green' if advanced else 'grey')}</td></tr>")
    return "".join(rows)


def render_index(db_path, sourcebar_html: str = "") -> str:
    states = list_states(db_path)
    body = [
        '<div class="page-head"><h1>需求线索 · 运营批次</h1>'
        f'{badge("真实运营记录 · 只记录不推进", "green")}</div>',
        '<div class="notice notice-warn"><strong>本页只展示已记录的需求、供应证据和我方已发布的外联回帖。</strong>'
        '工作台不执行任何对外联系；付款人未知，账号对话、渠道供货和供应商信息都不构成买家确认，'
        '导入不建询价任务、不记验证事件，也没有粗排 / 精排成绩。同一原帖只按来源 + 原帖计一次。</div>',
    ]
    if not states:
        body.append('<div class="card"><p>当前工作台库尚未导入需求线索批次。清单先整体校验，整批导入，可重复执行：</p>'
                    '<pre class="raw">python3 -m pigsy_scout.demand_pilot import --url http://127.0.0.1:&lt;端口&gt; --data-file &lt;清单&gt;</pre>'
                    '<p class="sub">导入由运行中的普通工作台执行；显式 --replay 的服务拒绝导入。</p></div>')
    else:
        sums = {key: sum(s[key] for s in states) for key in
                ("leads", "evidence", "receipts", "buyer_confirmed", "validated", "matured", "immatured")}
        cards = "".join(
            f'<div class="rate-card"><div class="label">{e(label)}</div>'
            f'<div class="value{"" if value else " is-empty"}" id="demand-total-{key}">{value}</div>'
            f'<div class="note">{e(note)}</div></div>'
            for key, label, value, note in (
                ("leads", "去重线索", sums["leads"], f"{len(states)} 个批次，按来源 + 原帖去重"),
                ("evidence", "供应证据", sums["evidence"], "公开页面观察或索引快照，待渠道确认"),
                ("receipts", "我方外发回执", sums["receipts"], "发给发帖人或转述人，不是买家回复"),
                ("buyer_confirmed", "买家确认（条数）", sums["buyer_confirmed"],
                 f"观察期已满 {sums['matured']} 条，未满 {sums['immatured']} 条；未满不给确认率"),
                ("validated", "通过验证（条数）", sums["validated"], "只认买家针对有效报价的推进记录"),
            ))
        body.append(f'<div class="rates">{cards}</div>')
        body.append('<div class="card" id="demand-batches"><div class="card-head"><h2>批次</h2>'
                    '<span class="sub">各批次独立计数，合计仅为展示；重复导入同一清单不增加任何计数</span></div>'
                    '<table><thead><tr><th>批次</th><th>首次发现</th><th>观察期止</th><th>报价窗</th><th>线索</th>'
                    '<th>供应证据</th><th>我方外发回执</th><th>买家确认</th><th>通过验证</th></tr></thead><tbody>'
                    + "".join(
                        f'<tr data-demand-batch="{e(s["batch_id"])}"><td><a href="{BATCH_ROUTE}/{e(s["batch_id"])}">'
                        f"<strong>{e(s['batch_id'])}</strong></a><br><span class=\"sub\">{e(s['title'])}</span></td>"
                        f'<td class="mono">{e(s["first_discovered_at"])}</td>'
                        f'<td class="mono">{e(s["observation_end"].split("（")[0])}</td>'
                        f'<td class="num">{s["quote_deadline_hours"]} 小时</td><td class="num">{s["leads"]}</td>'
                        f'<td class="num">{s["evidence"]}</td><td class="num">{s["receipts"]}</td>'
                        f"<td>{_confirm_cell(s)}</td>"
                        f'<td class="num">{s["validated"]}</td></tr>'
                        for s in states) + "</tbody></table></div>")
    return _shell("需求线索 · 运营批次", "".join(body), sourcebar_html)


def render_batch(db_path, batch_id: str, sourcebar_html: str = "") -> str:
    db_path = Path(db_path)
    state, rows = None, ""
    if db_path.is_file():
        with contextlib.closing(_connect(db_path)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'demand_batches'").fetchone():
                if conn.execute("SELECT 1 FROM demand_batches WHERE batch_id = ?", (batch_id,)).fetchone():
                    state = summarise(conn, batch_id)
                    rows = _lead_rows(conn, batch_id)
    if state is None:
        return ""
    pairs = (
        ("标题", e(state["title"])),
        ("首次发现（北京时间）", f'<span class="mono">{e(state["first_discovered_at"])}</span>（取批次记录，不按原帖发布时间）'),
        ("观察期", f'首次发现起 {state["observation_days"]} 天，至 <span class="mono">{e(state["observation_end"])}</span>；'
                   f'已满 {state["matured"]} 条，未满 {state["immatured"]} 条'
                   '<br><span class="sub">发现时间只有日期，按北京时间当天结束再满 14 × 24 小时计，不提前判成熟</span>'),
        ("买家确认", _confirm_cell(state)),
        ("报价窗", _quote_window(state)),
        ("清单指纹 sha256", f'<span class="mono">{e(state["file_sha256"])}</span>'),
        ("数据属性", badge("operational · 真实运营记录", "green")),
        ("计数", f'线索 {state["leads"]} · 供应证据 {state["evidence"]} · 我方外发回执 {state["receipts"]}'
                 f' · 买家确认 {state["buyer_confirmed"]} · 通过验证 {state["validated"]}'),
    )
    body = (
        f'<div class="page-head"><h1>{e(batch_id)}</h1>{badge("真实运营记录 · 只记录不推进", "green")}'
        f'<div class="crumbs"><a href="{BATCH_ROUTE}">需求线索</a> / {e(batch_id)}</div></div>'
        '<div class="notice notice-warn">回执是我方发出的联系，不是买家回复，不计买家确认或通过验证。</div>'
        '<div class="card">' + '<dl class="kv">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl></div>"
        '<div class="card"><div class="card-head"><h2>线索</h2><span class="sub">按「来源 + 原帖」去重，一帖一条</span></div>'
        '<table><thead><tr><th>线索</th><th>完整料号</th><th>状态</th><th>供应证据</th><th>我方外发回执</th>'
        f'<th>买家确认</th><th>验证</th></tr></thead><tbody>{rows}</tbody></table></div>')
    return _shell(batch_id, body, sourcebar_html)


def _lead_quote(outcome: dict, hours: int) -> str:
    """详情页的报价率判定：期限、当前桶或未满说明。"""

    if outcome["status"] == "not_confirmed":
        return "未确认：没有买家来向确认，不计报价率"
    first, deadline = e(outcome["first_confirmed_at"]), e(outcome["quote_deadline_at"])
    window = f'首次买家确认 <span class="mono">{first}</span> + {hours} 小时，截止 <span class="mono">{deadline}</span>（UTC，含边界）'
    if outcome["status"] == "immature":
        return f"{window}；报价期未满，到期后才计入分母"
    return window + "；" + e(demand_evidence.OUTCOME_LABELS[outcome["bucket"]])


def _buyer_evidence(receipts, events) -> str:
    """详情页「买家来向证据」：结构化事件逐条列出（事件号、发生时刻、录入时刻、凭证）。没有同号事件的
    买家来向回执是旧记录，只写「录入时间未记录」，不补造。按发生时刻排列。"""

    event_ids = {event["event_id"] for event in events}
    items = []
    for event in events:
        event_id, occurred, recorded = e(event["event_id"]), e(event["occurred_at"]), e(event["recorded_at"])
        items.append((event["occurred_at"], 0,
                      f'<li data-demand-event="{event_id}">{badge(EVENT_TYPE_LABELS[event["type"]], "blue")}'
                      f'<div class="wrap">{e(demand_evidence.describe(event))}</div>'
                      f'<div class="sub">{e(demand_evidence.party(event))} · 发生时刻 <span class="mono">{occurred}</span>'
                      f' · 录入时刻 <span class="mono">{recorded}</span> · 事件 <span class="mono">{event_id}</span></div>'
                      f'<div class="sub">凭证：{_link(event["evidence_ref"], event["evidence_ref"])}</div></li>'))
    for r in receipts:
        if r["direction"] == "outbound" or r["receipt_id"] in event_ids:
            continue                                  # 外联在上一张卡片；镜像行只经事件行显示一次
        role = RECIPIENT_ROLE_LABELS.get(r["recipient_role"], r["recipient_role"])
        items.append((r["sent_at"], 1,
                      f'<li data-demand-receipt="{e(r["receipt_id"])}">'
                      f'{badge(DIRECTION_LABELS.get(r["direction"], r["direction"]), "blue")}'
                      f'{badge("联系角色 · " + role, "grey")}<div class="wrap">{e(r["body"])}</div>'
                      f'<div class="sub">{e(r["sender"])} → {e(r["recipient"])} · 实际时间 <span class="mono">{e(r["sent_at"])}</span>'
                      ' · 录入时间未记录</div>'
                      f'<div class="sub">回帖链接：{_link(r["url"], r["url"])}</div></li>'))
    if not items:
        return "<li class=sub>尚无买家来向证据。</li>"
    return "".join(html for _, _, html in sorted(items, key=lambda item: item[:2]))


def render_detail(db_path, batch_id: str, lead_id: str, sourcebar_html: str = "") -> str:
    db_path = Path(db_path)
    row, receipts, events = None, [], []
    if db_path.is_file():
        with contextlib.closing(_connect(db_path)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'demand_leads'").fetchone():
                row = conn.execute(
                    "SELECT b.first_discovered_at, b.quote_deadline_hours FROM demand_batches b"
                    " JOIN demand_leads l ON l.batch_id = b.batch_id WHERE l.batch_id = ? AND l.lead_id = ?",
                    (batch_id, lead_id)).fetchone()
                if row is not None:
                    receipts = conn.execute(
                        "SELECT * FROM demand_receipts WHERE batch_id = ? AND lead_id = ? ORDER BY sent_at",
                        (batch_id, lead_id)).fetchall()
                    events = demand_evidence.lead_events(conn, batch_id, lead_id)
                    data = json.loads(conn.execute(
                        "SELECT data_json FROM demand_leads WHERE batch_id = ? AND lead_id = ?",
                        (batch_id, lead_id)).fetchone()[0])
    if row is None:
        return ""
    lead = data
    observation_end = maturity_boundary(row["first_discovered_at"]).astimezone(BEIJING).strftime("%Y-%m-%d %H:%M%z")
    state = demand_evidence.lead_flags(
        receipts, events, as_of=datetime.now(timezone.utc)).get(lead_id, demand_evidence.NO_FLAGS)
    confirmed, advanced = state["confirmed"], state["advanced"]
    outbound = [r for r in receipts if r["direction"] == "outbound"]
    outcome = demand_evidence.lead_outcome(
        [r for r in receipts if r["direction"] == "buyer_confirmation"], events,
        hours=row["quote_deadline_hours"], as_of=datetime.now(timezone.utc))
    post_links = "".join(f"<li>{_link(item['label'], item['url'])}</li>" for item in lead.get("related_urls", []))
    evidence_rows = "".join(
        f'<tr data-demand-evidence="{e(lead_id)}-{no}"><td class="mono">{e(item["part"])}</td>'
        f"<td>{e(item['channel'])}</td><td>{badge(item['basis'], BASIS_BADGE.get(item['basis'], 'grey'))}</td>"
        f'<td class="mono">{e(item["observed_at"])}</td><td class="wrap">{e(item["observation"])}</td>'
        f"<td>{_link('证据页', item['url'])}</td></tr>"
        for no, item in enumerate(lead["supply_evidence"], 1))
    receipt_items = "".join(
        f'<li data-demand-receipt="{e(r["receipt_id"])}">'
        f'{badge(DIRECTION_LABELS.get(r["direction"], r["direction"]), "blue")}'
        f'{badge("联系角色 · " + RECIPIENT_ROLE_LABELS.get(r["recipient_role"], r["recipient_role"]), "grey")}'
        f'<div class="wrap">{e(r["body"])}</div>'
        f'<div class="sub">{e(r["sender"])} → {e(r["recipient"])} · 实际时间 <span class="mono">{e(r["sent_at"])}</span>'
        f'{" · " + e(r["result"]) if r["result"] else ""}</div><div class="sub">回帖链接：{_link(r["url"], r["url"])}</div></li>'
        for r in outbound)
    part_items = "".join(
        f"<li><span class=\"mono\">{e(p['part'])}</span> · {e(p['manufacturer'])} · {e(p['role'])}</li>"
        for p in lead["parts"])
    pairs = (
        ("状态", badge(STATUS_LABELS[lead["status"]], STATUS_BADGE[lead["status"]])),
        ("完整料号", f"<ul style=\"margin:0;padding-left:18px\">{part_items}</ul>"),
        ("原帖", _link(lead["post_url"], lead["post_url"]) + f'<br><span class="sub mono">去重键 {e(lead["post_key"])}</span>'),
        ("作者", e(lead.get("author") or "未知")),
        ("联系人", e(lead.get("contact") or "尚未联系") if lead.get("contact") is not None else "尚未联系"),
        ("发帖日期（论坛显示）", f'<span class="mono">{e(lead["posted_at"])}</span>（不作为发现时间）'),
        ("所属批次", f'<a href="{BATCH_ROUTE}/{e(batch_id)}">{e(batch_id)}</a>'),
        ("首次发现（北京时间）", f'<span class="mono">{e(row["first_discovered_at"])}</span>'),
        ("观察期止（北京时间，保守）", f'<span class="mono">{e(observation_end)}</span>（{OBSERVATION_DAYS} 天，未满不给确认率）'),
        ("买家确认", badge("已确认" if confirmed else "未确认（无买家来向确认）", "green" if confirmed else "grey")),
        ("通过验证", badge("通过" if advanced else "未通过", "green" if advanced else "grey")),
        ("限时有效报价", _lead_quote(outcome, row["quote_deadline_hours"])),
        ("付款方", "未知；未建询价任务，未做粗排 / 精排"),
    )
    body = (
        f'<div class="page-head"><h1>{e(lead["title"])}</h1>'
        f'{badge(STATUS_LABELS[lead["status"]], STATUS_BADGE[lead["status"]])}'
        f'<div class="crumbs"><a href="{BATCH_ROUTE}">需求线索</a> / '
        f'<a href="{BATCH_ROUTE}/{e(batch_id)}">{e(batch_id)}</a> / {e(lead_id)}</div></div>'
        '<div class="card">' + '<dl class="kv">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl></div>"
        f'<div class="card"><div class="card-head"><h2>原帖与需求</h2></div><p class="wrap">{e(lead["post_summary"])}</p>'
        f'<ul style="margin:0;padding-left:18px">{post_links or "<li class=sub>无其他相关链接。</li>"}</ul></div>'
        '<div class="card" id="supply-evidence"><div class="card-head"><h2>供应渠道证据</h2>'
        f'<span class="sub">共 {len(lead["supply_evidence"])} 条；公开页面的观察或索引快照，'
        '实际可分配数量与发货日待渠道确认，不构成买家确认</span></div>'
        '<table><thead><tr><th>料号</th><th>渠道</th><th>依据</th><th>观察日（北京时间）</th>'
        f'<th>观察到的数量 / 交期</th><th>链接</th></tr></thead><tbody>{evidence_rows}</tbody></table></div>'
        '<div class="card" id="receipts"><div class="card-head"><h2>我方外发回执</h2>'
        f'<span class="sub">共 {len(outbound)} 条；是我方发出的联系，不是买家回复，不计确认 / 推进</span></div>'
        f'<ul style="margin:0;padding-left:18px">{receipt_items or "<li class=sub>尚未联系。</li>"}</ul></div>'
        '<div class="card" id="buyer-evidence"><div class="card-head"><h2>买家来向证据</h2>'
        '<span class="sub">确认与推进来自买家或采购负责人，报价由供应商提供或运营录入；都不是外联。'
        '报价率自首次买家确认起算，推进只认针对有效报价的记录</span></div>'
        f'<ul style="margin:0;padding-left:18px">{_buyer_evidence(receipts, events)}</ul></div>'
        '<div class="card" id="next"><div class="card-head"><h2>下一项确认</h2></div>'
        f'<p class="wrap">{e(lead["next_check"])}</p></div>')
    return _shell(lead["title"], body, sourcebar_html)


def _shell(title: str, body: str, sourcebar_html: str) -> str:
    from . import webviews

    return webviews.render_page(title, body, active_tab="demands", sourcebar_html=sourcebar_html)


def _page_or_404(text: str) -> tuple:
    if not text:
        raise _not_found()
    return 200, "text/html; charset=utf-8", text.encode("utf-8")


def _not_found():
    import importlib

    return importlib.import_module("pigsy_scout.web").NotFound()


def _replay_notice(sourcebar_html: str) -> tuple:
    body = ('<div class="page-head"><h1>需求线索 · 运营批次</h1>'
            f'{badge("显式 --replay · 不展示运营线索", "amber")}</div>'
            '<div class="notice notice-warn"><strong>本服务以 --replay 显式启动，不列出任何真实运营线索、供应证据或回执，'
            '也拒绝导入。</strong>运营批次只在普通服务的独立运营库中提供。</div>')
    return _page_or_404(_shell("需求线索 · 运营批次", body, sourcebar_html))


# ---------------------------------------------------------------- 挂载、导入接口与命令行


def _importable(wb, file, what: str) -> Path:
    """导入只由持有工作台的进程执行。显式 --replay 的工作台一律拒绝，不看库文件名；文件须在项目目录或
    工作台登记的额外根目录内。"""

    if getattr(wb, "replay_only", False):
        raise DemandPilotError("本服务以 --replay 显式启动，是回放隔离库，不导入真实运营记录")
    path = Path(file).resolve()
    roots = [wb.project_dir, *getattr(wb, "extra_roots", ())]
    if not any(_inside(path, Path(root).resolve()) for root in roots):
        raise DemandPilotError(f"{what}必须位于项目目录内：{path}")
    return path


def import_on_workbench(wb, data_file) -> dict:
    return import_batch(wb.db_path, _importable(wb, data_file, "清单"))


def import_evidence_on_workbench(wb, evidence_file) -> dict:
    return import_lead_evidence(wb.db_path, _importable(wb, evidence_file, "证据文件"))


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _json(status: int, payload: dict) -> tuple:
    return status, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _mount(app) -> None:
    wb = app.workbench
    if wb is None:
        return
    # 只认显式 --replay。普通服务的 app.store.mode 可能因 data/ 缺历史批次而自动回退成 replay，
    # 那只影响历史批次页面，不影响运营线索的展示与导入。
    replay = bool(getattr(wb, "replay_only", False))

    def guarded(page):
        def handler(app_, args, query, form):
            if replay:
                return _replay_notice(app_._sourcebar_html())
            result = page(app_, args, query)
            return result if isinstance(result, tuple) else _page_or_404(result)
        return handler

    def index(app_, args, query):
        if (query.get("format") or [""])[0] == "json":
            return _json(200, {"batches": list_states(wb.db_path)})
        return render_index(wb.db_path, app_._sourcebar_html())

    def batch(app_, args, query):
        return render_batch(wb.db_path, args[0], app_._sourcebar_html())

    def detail(app_, args, query):
        return render_detail(wb.db_path, args[0], args[1], app_._sourcebar_html())

    def do_import(app_, args, query, form):
        files = (form or {}).get("data_file") or []
        try:
            if replay:
                raise DemandPilotError("本服务以 --replay 显式启动，是回放隔离库，不导入真实运营记录")
            if len(files) != 1 or not files[0].strip():
                raise DemandPilotError("需要且只需要一个 data_file")
            return _json(200, import_on_workbench(wb, files[0]))
        except (DemandPilotError, OSError, ValueError, sqlite3.Error) as exc:
            return _json(409, {"ok": False, "error": str(exc)})

    def do_import_evidence(app_, args, query, form):
        files = (form or {}).get("evidence_file") or []
        try:
            if replay:
                raise DemandPilotError("本服务以 --replay 显式启动，是回放隔离库，不导入真实运营记录")
            if len(files) != 1 or not files[0].strip():
                raise DemandPilotError("需要且只需要一个 evidence_file")
            return _json(200, import_evidence_on_workbench(wb, files[0]))
        except (DemandPilotError, demand_evidence.DemandEvidenceError, OSError, ValueError,
                sqlite3.Error) as exc:
            return _json(409, {"ok": False, "error": str(exc)})

    app.add_route("GET", f"^{re.escape(BATCH_ROUTE)}$", guarded(index))
    app.add_route("GET", BATCH_PAGE_ROUTE, guarded(batch))
    app.add_route("GET", LEAD_ROUTE, guarded(detail))
    app.add_route("POST", IMPORT_ROUTE, do_import)
    app.add_route("POST", EVIDENCE_IMPORT_ROUTE, do_import_evidence)


def register() -> None:
    import importlib

    web = importlib.import_module("pigsy_scout.web")
    web.register_web_extension(_mount)


def _loopback_url(url: str) -> str:
    parts = urlsplit(url if "://" in url else f"http://{url}")
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost") or parts.path not in ("", "/"):
        raise DemandPilotError("只接受本机回环地址，如 http://127.0.0.1:8893")
    return f"http://{parts.netloc}"


def _call(url: str, command: str, data_file: str | None, evidence_file: str | None = None) -> dict:
    base = _loopback_url(url)
    if command == "import":
        body = urlencode({"data_file": str(Path(data_file).resolve())}).encode("utf-8")
        request = urlrequest.Request(base + "/demand-pilot/import", data=body, method="POST")
    elif command == "import-evidence":
        body = urlencode({"evidence_file": str(Path(evidence_file).resolve())}).encode("utf-8")
        request = urlrequest.Request(base + "/demand-pilot/import-evidence", data=body, method="POST")
    else:
        request = urlrequest.Request(base + "/demand-pilot" + "?format=json")
    try:
        with urlrequest.urlopen(request, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urlerror.HTTPError as exc:
        raise DemandPilotError(f"服务拒绝（HTTP {exc.code}）：{exc.read().decode('utf-8', 'replace')}") from None
    except urlerror.URLError as exc:
        raise DemandPilotError(f"连不上 {base}：{exc.reason}（请先启动普通服务，不带 --replay）") from None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m pigsy_scout.demand_pilot", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("import", "import-evidence", "status"))
    parser.add_argument("--url", required=True, help="运行中的普通工作台，如 http://127.0.0.1:8893")
    parser.add_argument("--data-file", default=str(DATA_FILE), help="批次清单 JSON（项目目录内）")
    parser.add_argument("--evidence-file", help="买家证据 JSON（项目目录内；import-evidence 必填）")
    args = parser.parse_args(argv)
    if args.command == "import-evidence" and not args.evidence_file:
        parser.error("import-evidence 需要 --evidence-file")
    try:
        result = _call(args.url, args.command, args.data_file, args.evidence_file)
    except (DemandPilotError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr, flush=True)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
