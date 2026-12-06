"""路径 B · P1 竞争与供给（A3 / A4 / A5）。

把跨视频需求组与已有商品目录或人工可核查来源关联，记录市场、规格、价格币种、时间和差异，
给出已满足 / 有缺口 / 待核实及依据，并回链原估算与验证任务。

- 产品未识别的组不是一项需求：其证据不能合成同一需求，拒绝做供给核对。
- 判定只来自可追溯的比较记录：现货（精确命中）仍须比较实际用途才算已满足；
  有缺口必须有「需求方提出、被核对现货不具备」的特性记录。目录空结果不证明缺口。
- 价格缺失、币种缺失或资料过期时成本保持未知，不按零处理。
- 每次判定追加一行（带输入指纹），补入证据后重算可追溯两次决定。
- 供给核实任务存独立表：同一组同时最多一条未关闭任务，重复操作不重复建任务，
  不进入商业验证任务与商机漏斗。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from . import pathb_aggregate as agg
from . import product_sources as ps

STATUS_SATISFIED = "satisfied"
STATUS_GAP = "gap"
STATUS_VERIFY = "verify"
STATUS_LABELS = {STATUS_SATISFIED: "已满足", STATUS_GAP: "有缺口", STATUS_VERIFY: "待核实"}

ORIGIN_MANUAL = "manual"
ORIGIN_CATALOG = "catalog"
ORIGIN_LABELS = {ORIGIN_MANUAL: "人工可核查来源", ORIGIN_CATALOG: "商品目录"}
MATCHES = ("exact", "similar")
MATCH_LABELS = {"exact": "现货（精确命中）", "similar": "相似品"}
KIND_USE = "use"
KIND_FEATURE = "feature"
KINDS = (KIND_USE, KIND_FEATURE)
TRI = ("yes", "no", "unknown")
USE_FEATURE = "实际用途"
STALE_AFTER = timedelta(days=30)
MAX_TEXT = {"title": 200, "market": 30, "spec": 300, "basis": 500, "feature": 80}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pathb_supply_sources (
    source_id     TEXT PRIMARY KEY,
    scout_id      TEXT NOT NULL,
    data_class    TEXT NOT NULL,
    group_id      TEXT NOT NULL,
    origin        TEXT NOT NULL,
    match         TEXT NOT NULL,
    url           TEXT NOT NULL DEFAULT '',
    title         TEXT NOT NULL DEFAULT '',
    platform      TEXT NOT NULL DEFAULT '',
    market        TEXT NOT NULL DEFAULT '',
    spec_text     TEXT NOT NULL DEFAULT '',
    price_amount  REAL,
    currency      TEXT NOT NULL DEFAULT '',
    observed_at   TEXT NOT NULL DEFAULT '',
    basis         TEXT NOT NULL DEFAULT '',
    extra_json    TEXT NOT NULL DEFAULT '{}',
    fingerprint   TEXT NOT NULL,
    recorded_at   TEXT NOT NULL,
    recorded_by   TEXT NOT NULL DEFAULT '',
    UNIQUE (scout_id, data_class, group_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS pathb_supply_lookups (
    lookup_id          TEXT PRIMARY KEY,
    scout_id           TEXT NOT NULL,
    data_class         TEXT NOT NULL,
    group_id           TEXT NOT NULL,
    query_json         TEXT NOT NULL,
    platform           TEXT NOT NULL,
    market             TEXT NOT NULL,
    state              TEXT NOT NULL,
    message            TEXT NOT NULL DEFAULT '',
    result_data_class  TEXT NOT NULL DEFAULT '',
    requests           INTEGER NOT NULL DEFAULT 0,
    class_matches      INTEGER NOT NULL DEFAULT 0,
    exact_count        INTEGER NOT NULL DEFAULT 0,
    similar_count      INTEGER NOT NULL DEFAULT 0,
    looked_at          TEXT NOT NULL,
    looked_by          TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pathb_supply_comparisons (
    comparison_id      TEXT PRIMARY KEY,
    scout_id           TEXT NOT NULL,
    data_class         TEXT NOT NULL,
    group_id           TEXT NOT NULL,
    source_id          TEXT NOT NULL,
    kind               TEXT NOT NULL,
    feature            TEXT NOT NULL,
    demanded           TEXT NOT NULL,
    offered            TEXT NOT NULL,
    basis              TEXT NOT NULL,
    evidence_keys_json TEXT NOT NULL DEFAULT '[]',
    compared_at        TEXT NOT NULL,
    compared_by        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_pathb_supply_comparisons_group
    ON pathb_supply_comparisons (scout_id, data_class, group_id, compared_at);
CREATE TABLE IF NOT EXISTS pathb_supply_decisions (
    decision_id   TEXT PRIMARY KEY,
    scout_id      TEXT NOT NULL,
    data_class    TEXT NOT NULL,
    group_id      TEXT NOT NULL,
    status        TEXT NOT NULL,
    basis_json    TEXT NOT NULL,
    inputs_sha256 TEXT NOT NULL,
    decided_at    TEXT NOT NULL,
    decided_by    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_pathb_supply_decisions_group
    ON pathb_supply_decisions (scout_id, data_class, group_id, decided_at);
CREATE TABLE IF NOT EXISTS pathb_supply_tasks (
    task_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    scout_id    TEXT NOT NULL,
    data_class  TEXT NOT NULL,
    group_id    TEXT NOT NULL,
    question    TEXT NOT NULL,
    owner       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    outcome     TEXT NOT NULL DEFAULT '',
    opened_at   TEXT NOT NULL,
    due_at      TEXT NOT NULL,
    closed_at   TEXT NOT NULL DEFAULT '',
    created_by  TEXT NOT NULL DEFAULT '',
    decision_id TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pathb_supply_tasks_open
    ON pathb_supply_tasks (scout_id, data_class, group_id) WHERE status = 'open';
"""

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_CLASS_LABELS = {"simulated": "模拟", "operational": "真实", "recorded": "录制"}


class SupplyError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def now_iso() -> str:
    return _iso(datetime.now(timezone.utc))


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_instant(raw: str) -> str:
    """接受带 Z / 偏移 / 无时区（按 UTC）/ 仅日期的时间，统一成 UTC 的 ISO 串；无法解析抛 SupplyError。"""

    text = str(raw or "").strip()
    if not text:
        return ""
    candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate):
        candidate += "T00:00:00+00:00"
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        raise SupplyError(f"时间格式无法识别：{text[:30]}") from None
    return _iso(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


def _text(raw, limit: int) -> str:
    return str(raw if raw is not None else "").strip()[:limit]


def _required(raw, label: str, limit: int) -> str:
    value = str(raw if raw is not None else "").strip()
    if not value:
        raise SupplyError(f"请填写{label}")
    if len(value) > limit:
        raise SupplyError(f"{label}长度不能超过 {limit} 字符")
    return value


def _first(raw):
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else "")


def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def check_url(raw: str) -> str:
    url = str(raw or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SupplyError("来源链接必须是可核查的 http(s) 地址")
    return url[:500]


def check_price(raw, currency: str) -> tuple[float | None, str]:
    """价格与币种都齐全才算已知；其余保持未知（None, ''），不补零。"""

    amount = str(raw if raw is not None else "").strip().replace(",", "")
    code = str(currency or "").strip().upper()
    if code and not _CURRENCY_RE.match(code):
        raise SupplyError("币种须为 3 位字母代码（如 USD、CNY）；没有币种请留空")
    if not amount:
        return None, ""
    try:
        value = float(amount)
    except ValueError:
        raise SupplyError("价格须为数字；价格未知请留空") from None
    if not math.isfinite(value) or value < 0:
        raise SupplyError("价格须为不小于 0 的数字")
    if not code:
        return None, ""  # 有金额无币种：不能当作已知成本
    return value, code


class PathBSupplyStore:
    """供给来源、比较、判定与核实任务（与 workbench.sqlite 同库，独立表，短连接）。"""

    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def add_source(self, row: dict) -> tuple[dict, bool]:
        cols = ("source_id", "scout_id", "data_class", "group_id", "origin", "match", "url", "title", "platform",
                "market", "spec_text", "price_amount", "currency", "observed_at", "basis", "extra_json",
                "fingerprint", "recorded_at", "recorded_by")
        with self._conn() as conn:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO pathb_supply_sources ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(row[c] for c in cols),
            )
            saved = conn.execute(
                "SELECT * FROM pathb_supply_sources WHERE scout_id = ? AND data_class = ? AND group_id = ? AND fingerprint = ?",
                (row["scout_id"], row["data_class"], row["group_id"], row["fingerprint"]),
            ).fetchone()
        return dict(saved), cur.rowcount == 1

    def list_sources(self, scout_id: str, data_class: str, group_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_supply_sources WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "ORDER BY observed_at, source_id", (scout_id, data_class, group_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_lookup(self, row: dict) -> None:
        cols = ("lookup_id", "scout_id", "data_class", "group_id", "query_json", "platform", "market", "state",
                "message", "result_data_class", "requests", "class_matches", "exact_count", "similar_count",
                "looked_at", "looked_by")
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO pathb_supply_lookups ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(row[c] for c in cols),
            )

    def list_lookups(self, scout_id: str, data_class: str, group_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_supply_lookups WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "ORDER BY looked_at, lookup_id", (scout_id, data_class, group_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_comparison(self, row: dict) -> dict:
        cols = ("comparison_id", "scout_id", "data_class", "group_id", "source_id", "kind", "feature", "demanded",
                "offered", "basis", "evidence_keys_json", "compared_at", "compared_by")
        with self._conn() as conn:
            # 同一来源的同一项比较只保留最新一条（改判可追溯靠判定历史）
            conn.execute(
                "DELETE FROM pathb_supply_comparisons WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "AND source_id = ? AND kind = ? AND feature = ?",
                (row["scout_id"], row["data_class"], row["group_id"], row["source_id"], row["kind"], row["feature"]),
            )
            conn.execute(
                f"INSERT INTO pathb_supply_comparisons ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(row[c] for c in cols),
            )
            saved = conn.execute(
                "SELECT * FROM pathb_supply_comparisons WHERE comparison_id = ?", (row["comparison_id"],)
            ).fetchone()
        return dict(saved)

    def list_comparisons(self, scout_id: str, data_class: str, group_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_supply_comparisons WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "ORDER BY compared_at, comparison_id", (scout_id, data_class, group_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_decision(self, row: dict) -> dict:
        cols = ("decision_id", "scout_id", "data_class", "group_id", "status", "basis_json", "inputs_sha256",
                "decided_at", "decided_by")
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO pathb_supply_decisions ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(row[c] for c in cols),
            )
            saved = conn.execute("SELECT * FROM pathb_supply_decisions WHERE decision_id = ?", (row["decision_id"],)).fetchone()
        return dict(saved)

    def list_decisions(self, scout_id: str, data_class: str, group_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_supply_decisions WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "ORDER BY decided_at DESC, decision_id DESC LIMIT 20", (scout_id, data_class, group_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def open_task(self, row: dict) -> tuple[dict, bool]:
        """同一组同时最多一条未关闭任务：已有则原样返回（created=False）。"""

        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "INSERT OR IGNORE INTO pathb_supply_tasks (scout_id, data_class, group_id, question, owner, status, "
                "opened_at, due_at, created_by, decision_id) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)",
                (row["scout_id"], row["data_class"], row["group_id"], row["question"], row["owner"], row["opened_at"],
                 row["due_at"], row["created_by"], row["decision_id"]),
            )
            saved = conn.execute(
                "SELECT * FROM pathb_supply_tasks WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "AND status = 'open' ORDER BY task_id LIMIT 1", (row["scout_id"], row["data_class"], row["group_id"]),
            ).fetchone()
        return dict(saved), cur.rowcount == 1

    def list_tasks(self, scout_id: str, data_class: str, group_id: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM pathb_supply_tasks WHERE scout_id = ? AND data_class = ? AND group_id = ? "
                "ORDER BY task_id", (scout_id, data_class, group_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def close_task(self, task_id: int, *, outcome: str, by: str, at: str) -> dict:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE pathb_supply_tasks SET status = 'closed', outcome = ?, closed_at = ? "
                "WHERE task_id = ? AND status = 'open'", (outcome, at, task_id),
            )
            if cur.rowcount != 1:
                raise SupplyError(f"供给核实任务 #{task_id} 不存在或已关闭")
            saved = conn.execute("SELECT * FROM pathb_supply_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return dict(saved)

    def linked_demands(self, scout_id: str, data_class: str, video_ids: list[str]) -> list[dict]:
        """回链原估算：该 Scout、该数据类别下，命中同一视频的单条需求及其估算与验证任务。"""

        ids = sorted(set(video_ids))
        if not ids:
            return []
        with self._conn() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pathb_demands'").fetchone():
                return []
            rows = conn.execute(
                f"SELECT demand_id, title, status, video_id, assessment_id, task_id, data_class FROM pathb_demands "
                f"WHERE scout_id = ? AND data_class = ? AND video_id IN ({', '.join('?' * len(ids))}) ORDER BY created_at",
                (scout_id, data_class, *ids),
            ).fetchall()
        return [dict(r) for r in rows]


class PathBSupplyService:
    def __init__(self, wb, *, aggregate_svc=None, store=None, catalog_query=None):
        self.wb = wb
        self.agg = aggregate_svc or agg.PathBAggregateService(wb)
        self.store = store or PathBSupplyStore(wb.db_path)
        self._catalog_query = catalog_query

    # ---------------------------------------------------------------- 定位需求组

    def _group(self, scout_id: str, data_class: str, decision: str, group_id: str, now: str | None) -> dict:
        if data_class not in agg.DATA_CLASSES:
            raise SupplyError("数据类别取值无效")
        try:
            view = self.agg.aggregate(scout_id, data_class=data_class, decision=decision, now=now)
        except agg.AggregateError as exc:
            raise SupplyError(exc.message) from None
        group = next((g for g in view["groups"] if g["group_id"] == group_id), None)
        if group is None:
            raise SupplyError("该需求组不在当前 Scout、数据类别与候选结论的聚合结果中（可能已撤权、过期或改组）")
        if group["product"] == agg.UNLABELED:
            # 未识别的证据各说各话，不能当成同一项需求去找供给
            raise SupplyError(
                f"产品未识别：该组 {group['evidence_count']} 条证据不能合成同一需求，不做供给核对；请先完善词表或人工改组"
            )
        return group

    def _visible_keys(self, group: dict) -> set[str]:
        return {m["evidence_key"] for m in group["members"]}

    # ---------------------------------------------------------------- 来源

    def add_manual_source(self, scout_id: str, data_class: str, decision: str, group_id: str, form: dict, *,
                          by: str, now: str | None = None) -> tuple[dict, bool]:
        """登记人工可核查来源。价格、币种、市场或观察时间缺失时保持未知，由判定按待核实处理。"""

        at = now or now_iso()
        self._group(scout_id, data_class, decision, group_id, at)
        operator = _required(by, "操作人", 40)
        match = _first(form.get("match")) or MATCHES[0]
        if match not in MATCHES:
            raise SupplyError("匹配类型取值无效")
        observed = parse_instant(_first(form.get("observed_at")))
        price, currency = check_price(_first(form.get("price")), _first(form.get("currency")))
        fields = {
            "url": check_url(_first(form.get("url"))),
            "title": _required(_first(form.get("title")), "来源标题", MAX_TEXT["title"]),
            "platform": _text(_first(form.get("platform")), 30),
            "market": _text(_first(form.get("market")), MAX_TEXT["market"]),
            "spec_text": _text(_first(form.get("spec")), MAX_TEXT["spec"]),
            "basis": _text(_first(form.get("basis")), MAX_TEXT["basis"]),
        }
        fingerprint = _sha({"origin": ORIGIN_MANUAL, "match": match, "observed_at": observed, "price": price,
                            "currency": currency, **fields})[:24]
        return self.store.add_source({
            **fields, "source_id": "sup-" + fingerprint, "scout_id": scout_id, "data_class": data_class,
            "group_id": group_id, "origin": ORIGIN_MANUAL, "match": match, "price_amount": price,
            "currency": currency, "observed_at": observed, "extra_json": "{}", "fingerprint": fingerprint,
            "recorded_at": at, "recorded_by": operator,
        })

    def catalog_lookup(self, scout_id: str, data_class: str, decision: str, group_id: str, form: dict, *,
                       by: str, now: str | None = None) -> dict:
        """用已有商品目录查询并把命中登记为来源。只在运营显式提交时调用；回放模式只读合成样本。"""

        at = now or now_iso()
        self._group(scout_id, data_class, decision, group_id, at)
        operator = _required(by, "操作人", 40)
        raw = {key: _first(form.get(key)) for key in ps.QUERY_KEYS}
        query = self._catalog_query or self._default_catalog_query
        try:
            results = query(raw)
        except ps.SourceError as exc:
            raise SupplyError(str(exc)) from None
        out = {"lookups": [], "sources_added": 0, "class_mismatch": 0, "at": at}
        for res in results:
            hits = res.get("exact") or []
            similar = res.get("similar") or []
            class_matches = res.get("data_class") == data_class
            lookup_id = "lkp-" + _sha([scout_id, group_id, at, res.get("platform"), raw])[:20]
            self.store.add_lookup({
                "lookup_id": "lkp-" + uuid.uuid4().hex[:20], "scout_id": scout_id, "data_class": data_class, "group_id": group_id,
                "query_json": json.dumps(raw, ensure_ascii=False, sort_keys=True), "platform": res.get("platform") or "",
                "market": (res.get("query") or {}).get("market", ""), "state": res.get("state") or "",
                "message": res.get("message") or "", "result_data_class": res.get("data_class") or "",
                "requests": len(res.get("requests") or []), "class_matches": int(class_matches),
                "exact_count": len(hits), "similar_count": len(similar), "looked_at": at, "looked_by": operator,
            })
            out["lookups"].append({
                "lookup_id": lookup_id, "platform": res.get("platform") or "", "state": res.get("state") or "",
                "state_label": ps.STATES.get(res.get("state"), res.get("state") or ""),
                "message": res.get("message") or "", "data_class": res.get("data_class") or "",
                "requests": len(res.get("requests") or []), "exact": len(hits), "similar": len(similar),
            })
            if not class_matches:
                out["class_mismatch"] += len(hits) + len(similar)
                continue  # 回放样本（simulated）不能充当真实需求的供给证据
            for hit, match in [(h, "exact") for h in hits] + [(h, "similar") for h in similar]:
                _saved, created = self._add_catalog_hit(scout_id, data_class, group_id, res, hit, match, operator, at)
                out["sources_added"] += int(created)
        return out

    def _default_catalog_query(self, raw: dict) -> list[dict]:
        replay = bool(getattr(self.wb, "replay_only", False))
        return ps.query(raw, replay_only=replay, db_path=self.wb.db_path,
                        project_dir=getattr(self.wb, "project_dir", None))

    def _add_catalog_hit(self, scout_id, data_class, group_id, res, hit, match, operator, at) -> tuple[dict, bool]:
        offers = [o for o in hit.get("offers") or [] if isinstance(o, dict)]
        priced = [o for o in offers if o.get("raw_amount") not in ("", None) and o.get("currency")]
        price, currency = (float(min(float(o["raw_amount"]) for o in priced)), priced[0]["currency"]) if priced else (None, "")
        fields = {
            "url": str(hit.get("url") or ""),
            "title": _text(hit.get("title") or hit.get("asin"), MAX_TEXT["title"]),
            "platform": res.get("platform") or "",
            "market": (res.get("query") or {}).get("market", ""),
            "spec_text": _text("；".join(x for x in (hit.get("model_number"), hit.get("part_number"),
                                                    *hit.get("identifiers", [])) if x), MAX_TEXT["spec"]),
            "basis": _text(hit.get("basis"), MAX_TEXT["basis"]),
        }
        fingerprint = _sha({"origin": ORIGIN_CATALOG, "match": match, "asin": hit.get("asin") or "",
                            "identifiers": hit.get("identifiers") or [], "title": fields["title"], **fields})[:24]
        return self.store.add_source({
            **fields, "source_id": "sup-" + fingerprint, "scout_id": scout_id, "data_class": data_class,
            "group_id": group_id, "origin": ORIGIN_CATALOG, "match": match, "price_amount": price,
            "currency": currency, "observed_at": at,
            "extra_json": json.dumps({"offers": len(offers), "priced_offers": len(priced)}, ensure_ascii=False),
            "fingerprint": fingerprint, "recorded_at": at, "recorded_by": operator,
        })

    # ---------------------------------------------------------------- 比较

    def compare(self, scout_id: str, data_class: str, decision: str, group_id: str, form: dict, *,
                by: str, now: str | None = None) -> dict:
        """记录一项比较：实际用途是否一致，或某特性需求方是否提出、该来源是否具备。"""

        at = now or now_iso()
        group = self._group(scout_id, data_class, decision, group_id, at)
        operator = _required(by, "操作人", 40)
        source = self._source(scout_id, data_class, group_id, _first(form.get("source_id")))
        if source_state(source, at) != "fresh":
            raise SupplyError("该来源的资料已过期或时间未知，请先更新观察时间再做比较")
        kind = _first(form.get("kind")) or KIND_FEATURE
        if kind not in KINDS:
            raise SupplyError("比较类型取值无效")
        demanded, offered = _first(form.get("demanded")) or "unknown", _first(form.get("offered")) or "unknown"
        if demanded not in TRI or offered not in TRI or (demanded == "unknown" and offered == "unknown"):
            raise SupplyError("请至少说明需求方是否提出、或该来源是否具备")
        basis = _required(_first(form.get("basis")), "核对依据（看了什么）", MAX_TEXT["basis"])
        keys = [k for k in (form.get("evidence_keys") if isinstance(form.get("evidence_keys"), list)
                            else [form.get("evidence_keys")]) if k]
        visible = self._visible_keys(group)
        if kind == KIND_FEATURE:
            feature = _required(_first(form.get("feature")), "特性名称", MAX_TEXT["feature"])
            if demanded == "yes" and not keys:
                raise SupplyError("声明需求方提出某特性，必须至少勾选一条本组证据")
        else:
            feature, demanded = USE_FEATURE, "yes"  # 用途即该组的用途，需求方必然提出
        unknown = [k for k in keys if k not in visible]
        if unknown:
            raise SupplyError("所勾选的证据不在当前需求组中（可能已撤权、过期或改组）")
        row = self.store.add_comparison({
            "comparison_id": "cmp-" + _sha([scout_id, group_id, source["source_id"], kind, feature, at])[:20],
            "scout_id": scout_id, "data_class": data_class, "group_id": group_id, "source_id": source["source_id"],
            "kind": kind, "feature": feature, "demanded": demanded, "offered": offered, "basis": basis,
            "evidence_keys_json": json.dumps(keys, ensure_ascii=False), "compared_at": at, "compared_by": operator,
        })
        return self.evaluate(scout_id, data_class, decision, group_id, now=at) | {"comparison": row}

    def _source(self, scout_id: str, data_class: str, group_id: str, source_id: str) -> dict:
        source = next((s for s in self.store.list_sources(scout_id, data_class, group_id)
                       if s["source_id"] == source_id), None)
        if source is None:
            raise SupplyError("所选来源不在当前需求组中")
        return source

    # ---------------------------------------------------------------- 判定

    def evaluate(self, scout_id: str, data_class: str, decision: str, group_id: str, *, now: str | None = None) -> dict:
        """现算供给判定。依据只来自未过期、同数据类别的来源与比较记录。"""

        at = now or now_iso()
        group = self._group(scout_id, data_class, decision, group_id, at)
        sources = self.store.list_sources(scout_id, data_class, group_id)
        comparisons = self.store.list_comparisons(scout_id, data_class, group_id)
        lookups = self.store.list_lookups(scout_id, data_class, group_id)
        by_state: dict[str, list[dict]] = {"fresh": [], "stale": [], "unknown_time": []}
        for source in sources:
            by_state[source_state(source, at)].append(source)
        fresh_exact = [s for s in by_state["fresh"] if s["match"] == "exact"]
        fresh_ids = {s["source_id"] for s in by_state["fresh"]}
        rows = [{**c, "evidence_keys": json.loads(c["evidence_keys_json"] or "[]")} for c in comparisons
                if c["source_id"] in fresh_ids]
        use_known = group["use"] != agg.UNLABELED
        basis: list[str] = []

        def _missing(src_id: str) -> list[dict]:
            return [r for r in rows if r["source_id"] == src_id and r["kind"] == KIND_FEATURE
                    and r["demanded"] == "yes" and r["offered"] == "no"]

        def _use_ok(src_id: str) -> bool:
            return any(r["source_id"] == src_id and r["kind"] == KIND_USE and r["offered"] == "yes" for r in rows)

        # 逐市场核对：同一需求特性要在该市场每一件有效精确来源上都有明确结论，未比或未知保留待核实
        satisfied_by: list[dict] = []
        gap_features: list[str] = []
        uncompared: list[str] = []
        demanded: dict[str, list[dict]] = {}
        for r in rows:
            if r["kind"] == KIND_FEATURE and r["demanded"] == "yes" and r["evidence_keys"]:
                demanded.setdefault(r["feature"], []).append(r)
        by_market: dict[str, list[dict]] = {}
        for s in fresh_exact:
            by_market.setdefault(s["market"], []).append(s)
        status = STATUS_VERIFY
        for market, stock in by_market.items():
            ids = {s["source_id"] for s in stock}
            for s in stock:
                if use_known and _use_ok(s["source_id"]) and all(
                        any(r["source_id"] == s["source_id"] and r["offered"] == "yes" for r in demanded[f])
                        for f in demanded):
                    satisfied_by.append(s)
            for f, rs in demanded.items():
                mine = [r for r in rs if r["source_id"] in ids]
                if mine and all(r["offered"] == "no" for r in mine) and all(
                        any(r["source_id"] == s["source_id"] for r in mine) for s in stock):
                    gap_features.append(f)
                elif mine and not all(r["offered"] == "yes" for r in mine):
                    uncompared.append(f"{market or '市场未知'}：{f}")
        if satisfied_by:
            status = STATUS_SATISFIED
            basis.append("现货 " + "、".join(s["title"] or s["source_id"] for s in satisfied_by)
                         + " 在同一市场上已比较实际用途且一致，需求方提出的每一项特性都明确具备")
        elif gap_features:
            status = STATUS_GAP
            basis.append("需求方提出且同市场每一件已核对现货都明确不具备：" + "、".join(sorted(set(gap_features)))
                         + "（不代表整个市场都没有）")
        if status != STATUS_SATISFIED:
            if not fresh_exact:
                basis.append("没有未过期的现货（精确命中）来源，无法判断是否已满足")
            else:
                if any(not s["market"] for s in fresh_exact):
                    basis.append("有现货市场未知：不同市场不能合并核对")
                if not use_known:
                    basis.append("组的用途未识别，无法比较实际用途")
                elif not any(_use_ok(s["source_id"]) for s in fresh_exact):
                    basis.append("已有现货尚未比较实际用途：有现货不等于已满足")
                if uncompared:
                    basis.append("以下特性未在每件现货上明确核对或结论未知，保留待核实：" + "、".join(sorted(set(uncompared))))
        for state, note in (("stale", "已过期（超过 30 天）"), ("unknown_time", "观察时间未知")):
            if by_state[state]:
                basis.append(f"{len(by_state[state])} 条资料{note}，不作为判定依据")
        if any(s["match"] == "similar" for s in by_state["fresh"]) and not fresh_exact:
            basis.append("只有相似品：相似不等于满足，也不等于缺口")
        seen = set()
        for lk in lookups:
            reason = lookup_reason(lk)
            if reason and reason not in seen:
                seen.add(reason)
                basis.append(reason)
        priced = [s for s in fresh_exact if s["price_amount"] is not None]
        if not priced:
            cost_state, cost = "unknown", None
        elif len(priced) == len(fresh_exact):
            cost_state = "known"
        else:
            cost_state = "partial"
        cheapest = min(priced, key=lambda s: s["price_amount"]) if priced else None
        cost = ({"amount": cheapest["price_amount"], "currency": cheapest["currency"],
                 "source_id": cheapest["source_id"]} if cheapest else None)
        if fresh_exact and cost_state != "known":
            basis.append("成本未知（价格或币种缺失），不按零处理")
        return {
            "scout_id": scout_id, "data_class": data_class, "decision": decision, "group_id": group_id,
            "product": group["product"], "use": group["use"], "use_known": use_known,
            "evidence_count": group["evidence_count"], "expressers": group["expressers"],
            "evidence_keys": sorted(self._visible_keys(group)),
            "generated_at": at,
            "status": status, "status_label": STATUS_LABELS[status], "basis": basis,
            "sources": sources, "comparisons": rows, "lookups": lookups,
            "fresh_exact": len(fresh_exact), "gap_features": sorted(set(gap_features)),
            "cost": cost, "cost_state": cost_state,
            "demands": self.store.linked_demands(scout_id, data_class, [m["video_id"] for m in group["members"]]),
            "decisions": self.store.list_decisions(scout_id, data_class, group_id),
            "tasks": self.store.list_tasks(scout_id, data_class, group_id),
            "funnel_untouched": True,
        }

    def decide(self, scout_id: str, data_class: str, decision: str, group_id: str, *, by: str,
               now: str | None = None) -> dict:
        """把当前判定连同输入指纹追加到历史；补入来源或比较后再次记录即可追溯两次决定。"""

        at = now or now_iso()
        operator = _required(by, "操作人", 40)
        view = self.evaluate(scout_id, data_class, decision, group_id, now=at)
        inputs = _sha({"evidence": view["evidence_keys"], "status": view["status"], "basis": view["basis"],
                       "sources": [(s["source_id"], s["observed_at"], s["price_amount"]) for s in view["sources"]],
                       "comparisons": [(c["source_id"], c["kind"], c["feature"], c["demanded"], c["offered"])
                                       for c in view["comparisons"]],
                       "lookups": [(l["lookup_id"], l["state"]) for l in view["lookups"]]})
        row = self.store.add_decision({
            "decision_id": "sdc-" + _sha([scout_id, group_id, at, inputs])[:20], "scout_id": scout_id,
            "data_class": data_class, "group_id": group_id, "status": view["status"],
            "basis_json": json.dumps(view["basis"], ensure_ascii=False), "inputs_sha256": inputs,
            "decided_at": at, "decided_by": operator,
        })
        return view | {"decisions": self.store.list_decisions(scout_id, data_class, group_id), "recorded": row}

    def open_task(self, scout_id: str, data_class: str, decision: str, group_id: str, *, question: str, owner: str,
                  due_in_days: int = 7, by: str = "operator", now: str | None = None) -> tuple[dict, bool]:
        """生成供给核实任务：说明要消除哪个疑问。同组已有未关闭任务时直接返回它。"""

        at = now or now_iso()
        self._group(scout_id, data_class, decision, group_id, at)
        q, who = _required(question, "要核实的关键疑问", 500), _required(owner, "负责人", 40)
        try:
            days = max(1, min(90, int(due_in_days)))
        except (TypeError, ValueError):
            raise SupplyError("时限须为 1–90 天的整数") from None
        due = _iso(datetime.fromisoformat(at.replace("Z", "+00:00")) + timedelta(days=days))
        return self.store.open_task({
            "scout_id": scout_id, "data_class": data_class, "group_id": group_id, "question": q, "owner": who,
            "opened_at": at, "due_at": due, "created_by": str(by or "").strip()[:40] or "operator",
            "decision_id": "",
        })

    def close_task(self, task_id: int, *, scout_id: str, data_class: str, decision: str, group_id: str, outcome: str,
                   by: str = "operator", now: str | None = None) -> dict:
        """只能关闭当前可见需求组（同 Scout、数据类别、候选结论）下的任务；撤权、过期或回放中一律拒绝。"""

        at = now or now_iso()
        self._group(scout_id, data_class, decision, group_id, at)
        owned = {t["task_id"] for t in self.store.list_tasks(scout_id, data_class, group_id)}
        if int(task_id) not in owned:
            raise SupplyError("该任务不属于当前需求组，不能在这里关闭")
        return self.store.close_task(int(task_id), outcome=_required(outcome, "核实结果", 500),
                                     by=str(by or ""), at=now or now_iso())


def source_state(source: dict, now: str) -> str:
    """fresh / stale / unknown_time：观察时间缺失或晚于当前时间都不能作为依据。"""

    observed = str(source.get("observed_at") or "")
    if not observed:
        return "unknown_time"
    current = datetime.fromisoformat(now.replace("Z", "+00:00"))
    try:
        at = datetime.fromisoformat(observed.replace("Z", "+00:00"))
    except ValueError:
        return "unknown_time"
    if at > current + timedelta(minutes=5):
        return "unknown_time"
    return "stale" if current - at > STALE_AFTER else "fresh"


def lookup_reason(lookup: dict) -> str:
    """把一次目录查询的结果转成判定依据；空结果明确写出不证明缺口。"""

    state = lookup.get("state") or ""
    if not lookup.get("class_matches", 0):
        kind = _CLASS_LABELS.get(lookup.get("result_data_class") or "", lookup.get("result_data_class") or "")
        return f"目录（{lookup.get('platform') or ''}）返回的是{kind}数据，与该组数据类别不同，未采用"
    if state == "no_result":
        return f"目录（{lookup.get('platform') or ''} / {lookup.get('market') or ''}）空结果：空结果不证明缺口"
    if state == "forbidden":
        return f"目录（{lookup.get('platform') or ''}）无权限或被阻断，未能核对"
    if state == "not_configured":
        return f"目录（{lookup.get('platform') or ''}）未配置，未发出请求"
    if state == "rate_limited":
        return f"目录（{lookup.get('platform') or ''}）限频，未能核对"
    if state == "error":
        return f"目录（{lookup.get('platform') or ''}）查询出错，未能核对"
    return ""
