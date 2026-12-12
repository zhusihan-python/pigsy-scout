"""路径 B · 单条需求复核：从命中视频建立需求、待核实、归档、收益估算与人工转入验证。

一条需求 = 一个博主的一项具体需求，与同一博主的其他需求相互独立。只有三种去向：
待核实（默认）、归档（保留理由，不进跟进队列与商机 KPI，不产生任何任务）、
转入验证（人工明确操作，幂等；复用既有 creator_product 收益评估与 validation 任务）。

- 公开视频与公开评论只能作为受众信号线索，不能充当买家确认：转入后阶段固定为待验证（Demo），
  commitment 一律按未确认记录。
- 采集许可不等于商业许可：信号采集用途取自数据源登记的现行授权；商业评估用途须运营逐条登记
  授权与出处，两者都允许才可通过门禁。估算与转入时都按当前配置重新核对，并检查快照是否到期。
- YouTube API 原始数据到期后真实清理本表中的接口文本（频道名、标题、查询条件），不复制进收益模型：
  候选里只用标识（频道 ID、条目键），运营笔记与标识保留。
- 模拟案例由运营显式勾选并计入去重键，数据性质记为 simulated，候选内所有出处均以「模拟」开头。
- 去重键公式不变，历史 ID 不改写。同一数据类别、同一博主、同一视频、同一规范化需求名称跨 Scout 只留首条：
  建需求时在同一写事务内先查后插，另一 Scout 的运行记入首条记录的决定日志，不改首条的归属与状态。
- 所有修改带更新时间令牌：记录已被其他操作改写时拒绝，避免并发归档 / 转入相互覆盖。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from . import config as cfg_mod
from . import creator as creator_mod
from . import ranking, validation, workbench as wb_mod, webassess, youtube_discovery as yt_discovery

STATUS_VERIFY = "verify"
STATUS_ARCHIVED = "archived"
STATUS_FORWARDED = "forwarded"
STATUS_LABELS = {STATUS_VERIFY: "待核实", STATUS_ARCHIVED: "已归档", STATUS_FORWARDED: "已转入验证"}

DECISION_ARCHIVE = "archive"
DECISION_REOPEN = "reopen"
DECISION_NOTE = "note"
DECISION_FORWARD = "forward"
DECISION_EDIT = "edit"
DECISION_DUPLICATE = "duplicate_source"
DECISION_LABELS = {
    DECISION_ARCHIVE: "归档", DECISION_REOPEN: "恢复待核实", DECISION_NOTE: "复核备注",
    DECISION_FORWARD: "转入验证", DECISION_EDIT: "编辑需求", "create": "建立需求", "assess": "收益估算",
    DECISION_DUPLICATE: "跨 Scout 重复命中",
}

USAGES = creator_mod.USAGES  # allowed / forbidden / unknown
USAGE_LABELS = {"allowed": "允许", "forbidden": "禁止", "unknown": "不明"}
SUPPLY_CATEGORIES = ("strong", "adequate", "weak")
SIMULATED_PREFIX = "模拟："
COLLECTION_PURPOSE = "creator_scouting"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pathb_demands (
    demand_id              TEXT PRIMARY KEY,
    dedupe_key             TEXT NOT NULL UNIQUE,
    scout_id               TEXT NOT NULL,
    run_id                 TEXT NOT NULL,
    item_key               TEXT NOT NULL,
    video_id               TEXT NOT NULL,
    video_url              TEXT NOT NULL,
    creator_key            TEXT NOT NULL,
    creator_handle         TEXT NOT NULL,
    video_title            TEXT NOT NULL,
    title                  TEXT NOT NULL,
    need_text              TEXT NOT NULL,
    existing_supply        TEXT NOT NULL,
    our_value              TEXT NOT NULL,
    payer                  TEXT NOT NULL,
    deliverable            TEXT NOT NULL,
    signal_type            TEXT NOT NULL,
    signal_count           INTEGER NOT NULL,
    signal_observed_at     TEXT NOT NULL,
    data_class             TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    status                 TEXT NOT NULL CHECK (status IN ('verify', 'archived', 'forwarded')),
    reason                 TEXT NOT NULL,
    source_json            TEXT NOT NULL,
    decision_log_json      TEXT NOT NULL,
    assessment_id          TEXT,
    task_id                INTEGER,
    opportunity_key        TEXT,
    forwarded_at           TEXT,
    api_purged_at          TEXT,
    version                INTEGER NOT NULL DEFAULT 1,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,
    created_by             TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pathb_demands_status ON pathb_demands (status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pathb_demands_item ON pathb_demands (run_id, item_key);
"""

EDITABLE_FIELDS = (
    ("need_text", "需求", 2000), ("existing_supply", "现有供给", 2000), ("our_value", "我方可交付价值", 2000),
    ("payer", "付款方", 300), ("deliverable", "交付物", 500), ("reason", "来源与决定及原因", 2000),
)
SIGNAL_FIELDS = ("signal_type", "signal_count", "signal_observed_at")
# 接口返回的原始文本：到期清理时清空；其余为标识与运营笔记
_API_SOURCE_KEYS = ("query", "queried_at", "expires_at", "video_published_at")


class DemandError(Exception):
    """需求记录不合法、来源不可核对或当前状态不允许该操作。"""


class DemandStale(DemandError):
    """记录已被其他操作更新：本次写入未生效。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_title(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def dedupe_key(scout_id: str, item_key: str, video_id: str, title: str, data_class: str) -> str:
    raw = json.dumps([scout_id, item_key, video_id, data_class, normalize_title(title)], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def opportunity_key(run: dict, demand_id: str) -> str:
    """沿用商机键写法 {connector}|{候选}，以需求 id 区分同一博主的不同需求。"""

    return f"{run.get('connector') or cfg_mod.YOUTUBE_PUBLIC_CONNECTOR}|{demand_id}"


def demand_scope_key(demand: dict) -> str:
    return validation.scope_key("creator", "youtube", demand["creator_key"], demand["demand_id"])


def _pick(raw):
    if isinstance(raw, (list, tuple)):
        return raw[0] if raw else ""
    return "" if raw is None else str(raw)


def _text(raw, where: str, limit: int) -> str:
    value = _pick(raw).strip()
    if not value:
        raise DemandError(f"请填写{where}")
    if len(value) > limit:
        raise DemandError(f"{where}不能超过 {limit} 字符")
    return value


def _optional(raw, limit: int, where: str) -> str:
    value = _pick(raw).strip()
    if len(value) > limit:
        raise DemandError(f"{where}不能超过 {limit} 字符")
    return value


def _number(raw, where: str, *, minimum=0.0, integer=False, allow_empty=True):
    value = _pick(raw).strip()
    if not value:
        if allow_empty:
            return None
        raise DemandError(f"请填写{where}")
    try:
        num = int(value.replace(",", "")) if integer else float(value.replace(",", ""))
    except ValueError:
        raise DemandError(f"{where}须为数字") from None
    if not math.isfinite(num):
        raise DemandError(f"{where}须为有限数字")
    if num < minimum:
        raise DemandError(f"{where}不能小于 {minimum:g}")
    return num


def _find_video(item: dict, video_id: str) -> dict:
    for video in item.get("matched_videos") or []:
        if video.get("video_id") == video_id:
            return video
    raise DemandError(f"条目 {item['item_key']} 的命中视频中没有 {video_id}，不能以未命中的视频建立需求")


def source_ref(run: dict, item: dict, video: dict) -> dict:
    summary = run.get("summary") or {}
    return {
        "connector": run.get("connector") or "",
        "source_id": run.get("source_id") or "",
        "snapshot_id": summary.get("snapshot_id") or "",
        "snapshot_sha256": summary.get("snapshot_sha256") or run.get("input_sha256") or "",
        "query": (summary.get("filters") or {}).get("query") or "",
        "queried_at": summary.get("queried_at") or "",
        "expires_at": summary.get("expires_at") or "",
        "run_evaluated_at": run.get("evaluated_at") or "",
        "version_id": run.get("version_id") or "",
        "video_published_at": video.get("published_at") or "",
    }


class PathBDemandStore:
    """需求记录表（与 web_assessments / webfollow_* 同库，短连接，兼容多线程 HTTP）。"""

    def __init__(self, db_path):
        from pathlib import Path

        self.db_path = Path(db_path).resolve()
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)

    @contextlib.contextmanager
    def _conn(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _decode(row) -> dict:
        out = dict(row)
        out["status_label"] = STATUS_LABELS[out["status"]]
        out["version"] = int(out.get("version") or 1)
        out["source"] = json.loads(out["source_json"])
        out["decision_log"] = json.loads(out["decision_log_json"])
        return out

    def get(self, demand_id: str) -> dict:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM pathb_demands WHERE demand_id = ?", (demand_id,)).fetchone()
        if row is None:
            raise DemandError(f"找不到需求 {demand_id}")
        return self._decode(row)

    def find_by_dedupe(self, key: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM pathb_demands WHERE dedupe_key = ?", (key,)).fetchone()
        return self._decode(row) if row is not None else None

    def list(self, *, status: str | None = None, data_class: str | None = None) -> list[dict]:
        clauses, params = [], []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if data_class:
            clauses.append("data_class = ?")
            params.append(data_class)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM pathb_demands{where} ORDER BY updated_at DESC, demand_id ASC", params
            ).fetchall()
        return [self._decode(r) for r in rows]

    _COLS = (
        "demand_id", "dedupe_key", "scout_id", "run_id", "item_key", "video_id", "video_url",
        "creator_key", "creator_handle", "video_title", "title", "need_text", "existing_supply",
        "our_value", "payer", "deliverable", "signal_type", "signal_count", "signal_observed_at",
        "data_class", "status", "reason", "source_json", "decision_log_json", "created_at",
        "updated_at", "created_by",
    )

    def insert(self, d: dict) -> dict:
        with self._conn() as conn:
            conn.execute(
                f"INSERT OR IGNORE INTO pathb_demands ({', '.join(self._COLS)}) VALUES ({', '.join('?' * len(self._COLS))})",
                [d[c] for c in self._COLS],
            )
        return self.find_by_dedupe(d["dedupe_key"])

    def insert_deduped(self, record: dict, trace) -> tuple[dict, bool]:
        """建立需求的写入入口：查重与写入在同一写事务内，并发提交在此串行。

        同去重键直接返回原记录（同 Scout 幂等）；再按数据类别、博主、视频、规范化需求名称找跨 Scout 的
        同一需求：恰有一条则归到首条，按 trace(首条记录) 的返回追加来源条目；一条都没有才新建；
        多于一条是旧库里的历史重复，归属有歧义，拒绝并报告冲突的需求 id，不写任何数据。
        """

        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            same = conn.execute(
                "SELECT * FROM pathb_demands WHERE dedupe_key = ?", (record["dedupe_key"],)
            ).fetchone()
            if same is not None:
                return self._decode(same), False
            title = normalize_title(record["title"])
            matches = [
                row for row in conn.execute(
                    "SELECT * FROM pathb_demands WHERE item_key = ? AND video_id = ? AND data_class = ?",
                    (record["item_key"], record["video_id"], record["data_class"]),
                ) if normalize_title(row["title"]) == title
            ]
            if len(matches) > 1:
                ordered = sorted(matches, key=lambda m: (m["created_at"], m["demand_id"]))
                raise DemandError(
                    f"同一需求在库内已有 {len(matches)} 条历史重复记录"
                    f"（{'、'.join(m['demand_id'] for m in ordered)}），无法判断应归属哪一条；"
                    "未重复建立，请先人工处理"
                )
            if matches:
                first = self._decode(matches[0])
                entry = trace(first)
                if entry is not None:
                    conn.execute(
                        "UPDATE pathb_demands SET decision_log_json = ?, version = version + 1 WHERE demand_id = ?",
                        (json.dumps([*first["decision_log"], entry], ensure_ascii=False), first["demand_id"]),
                    )
                    first = self._decode(conn.execute(
                        "SELECT * FROM pathb_demands WHERE demand_id = ?", (first["demand_id"],)
                    ).fetchone())
                return first, False
            conn.execute(
                f"INSERT INTO pathb_demands ({', '.join(self._COLS)}) VALUES ({', '.join('?' * len(self._COLS))})",
                [record[c] for c in self._COLS],
            )
            return self._decode(conn.execute(
                "SELECT * FROM pathb_demands WHERE dedupe_key = ?", (record["dedupe_key"],)
            ).fetchone()), True

    def update(self, demand_id: str, *, expected_version: int | None, **changes) -> dict:
        """带版本号的条件更新：记录已被改写（版本号已变）时抛 DemandStale，不覆盖他人写入。"""

        allowed = {"reason", "status", "decision_log_json", "assessment_id", "task_id", "opportunity_key",
                   "forwarded_at", *SIGNAL_FIELDS, *(f for f, _, _ in EDITABLE_FIELDS)}
        unknown = set(changes) - allowed
        if unknown:
            raise DemandError(f"未知字段：{', '.join(sorted(unknown))}")
        sets = [f"{key} = ?" for key in changes] + ["updated_at = ?", "version = version + 1"]
        sql = f"UPDATE pathb_demands SET {', '.join(sets)} WHERE demand_id = ?"
        params = [*changes.values(), utc_now(), demand_id]
        if expected_version is not None:
            sql += " AND version = ?"
            params.append(int(expected_version))
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(sql, params)
            if cur.rowcount != 1:
                exists = conn.execute(
                    "SELECT 1 FROM pathb_demands WHERE demand_id = ?", (demand_id,)
                ).fetchone()
                conn.rollback()
                if exists:
                    raise DemandStale("该需求已被其他操作更新，本次写入未生效；请刷新后查看最新状态")
                raise DemandError(f"找不到需求 {demand_id}")
        return self.get(demand_id)

    def purge_api_text(self, demand_ids: list[str], now: str) -> int:
        """到期清理：真实删除接口返回的文本列与来源里的查询条件，保留标识与运营笔记。"""

        if not demand_ids:
            return 0
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            n = 0
            for demand_id in demand_ids:
                row = conn.execute(
                    "SELECT source_json, api_purged_at FROM pathb_demands WHERE demand_id = ?", (demand_id,)
                ).fetchone()
                if row is None or row["api_purged_at"]:
                    continue
                source = json.loads(row["source_json"])
                for key in _API_SOURCE_KEYS:
                    source.pop(key, None)
                conn.execute(
                    "UPDATE pathb_demands SET creator_handle = '', video_title = '', source_json = ?,"
                    " api_purged_at = ?, version = version + 1 WHERE demand_id = ?",
                    (json.dumps(source, ensure_ascii=False), now, demand_id),
                )
                n += 1
        return n


class PathBDemandService:
    """建需求、编辑、归档、收益评估与转入验证；全部写入经 WorkbenchStore 核对的运行记录与来源授权。"""

    def __init__(self, wb, assessment_store, follow_store, *, demand_store=None):
        self.wb = wb
        self.assessment_store = assessment_store
        self.follow_store = follow_store
        self.demands = demand_store or PathBDemandStore(wb.db_path)
        self.purge_expired()

    # ---------------------------------------------------------------- 来源核对

    def _load_run(self, run_id: str) -> dict:
        try:
            return self.wb.get_run(run_id)
        except Exception as exc:
            raise DemandError(str(exc)) from None

    def _check_fresh(self, run: dict, now: str | None = None) -> None:
        summary = run.get("summary") or {}
        if summary.get("youtube_data_purged_at"):
            raise DemandError("来源快照的 YouTube 原始数据已到期清理，不能再用于建立需求、估算或转入验证")
        expires_at = summary.get("expires_at") or ""
        if expires_at and yt_discovery.is_expired(expires_at, now):
            raise DemandError("来源快照的 YouTube 原始数据已到期，不能再用于建立需求、估算或转入验证")

    def resolve_source(self, run_id: str, item_key: str, video_id: str) -> tuple[dict, dict, dict]:
        if getattr(self.wb, "replay_only", False):
            raise DemandError("纯回放模式（--replay）不读取真实 YouTube 运行记录")
        run = self._load_run(run_id)
        if run.get("status") != "succeeded":
            raise DemandError(f"运行 {run_id} 状态为 {run.get('status')}，只有已完成的运行可建立需求")
        if run.get("connector") != cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            raise DemandError("单条需求复核目前只支持 YouTube 公开只读候选")
        self._check_fresh(run)
        try:
            bundle = self.wb.get_run_item(run_id, item_key)
        except Exception as exc:
            raise DemandError(str(exc)) from None
        run, item = bundle["run"], bundle["item"]
        video = _find_video(item, video_id)
        return run, item, video

    def authorization(self, run: dict, *, commercial_use: str, commercial_evidence: str, simulated: bool) -> dict:
        """采集用途取数据源现行授权；商业评估用途须运营逐条登记且采集用途也允许。两者缺一不放行。"""

        source = self.wb.get_source(run.get("source_id"))
        purpose = ((run.get("auth_check") or {}).get("purpose")) or COLLECTION_PURPOSE
        check = wb_mod.check_source_authorization(source, purpose)
        if check["allowed"]:
            signal = "allowed"
        elif check["status"] in ("forbidden", "purpose_mismatch"):
            signal = "forbidden"
        else:
            signal = "unknown"
        if commercial_use not in USAGES:
            raise DemandError("商业评估用途登记须为 允许 / 禁止 / 不明")
        evidence = commercial_evidence.strip()
        if commercial_use == "forbidden" or signal == "forbidden":
            commercial = "forbidden"
        elif commercial_use == "allowed" and evidence and signal == "allowed":
            commercial = "allowed"
        else:
            commercial = "unknown"
        prefix = SIMULATED_PREFIX if simulated else ""
        text = (
            f"信号采集用途：{check['reason']}；商业评估用途：运营逐条登记为{USAGE_LABELS[commercial_use]}"
            + (f"（出处：{evidence}）" if evidence else "（未填出处，按不明处理）")
            + "。采集许可不等于商业许可"
        )
        return {
            "signal": signal,
            "commercial": commercial,
            "evidence_ref": f"workbench-source:{source['source_id']}@{check['checked_at']}",
            "source": prefix + text,
        }

    # ---------------------------------------------------------------- 建立与编辑

    def create(self, form: dict, *, by: str = "operator") -> tuple[dict, bool]:
        run_id = _text(form.get("run_id"), "运行标识", 80)
        item_key = _text(form.get("item_key"), "候选标识", 200)
        video_id = _text(form.get("video_id"), "视频标识", 40)
        run, item, video = self.resolve_source(run_id, item_key, video_id)
        fields = {key: _text(form.get(key), label, limit) for key, label, limit in EDITABLE_FIELDS}
        title = _text(form.get("title"), "需求名称", 120)
        signal_type, signal_count, observed = self._signal_fields(form)
        simulated = _pick(form.get("simulated")) in ("1", "on", "true")
        data_class = "simulated" if simulated else (
            "operational" if run.get("data_class") in ("real", "operational") else "simulated"
        )
        key = dedupe_key(run["scout_id"], item_key, video_id, title, data_class)
        existing = self.demands.find_by_dedupe(key)
        if existing is not None:
            return existing, False
        now = utc_now()
        source = source_ref(run, item, video)
        record = {
            "demand_id": f"dem-{key[:12]}",
            "dedupe_key": key,
            "scout_id": run["scout_id"],
            "run_id": run_id,
            "item_key": item_key,
            "video_id": video_id,
            "video_url": video.get("url") or f"https://www.youtube.com/watch?v={video_id}",
            "creator_key": item["item_key"],
            "creator_handle": item.get("buyer") or item["item_key"],
            "video_title": video.get("title") or video_id,
            "title": title,
            **fields,
            "signal_type": signal_type,
            "signal_count": signal_count,
            "signal_observed_at": observed,
            "data_class": data_class,
            "status": STATUS_VERIFY,
            "reason": fields["reason"],
            "source_json": json.dumps(source, ensure_ascii=False),
            "decision_log_json": json.dumps(
                [{"at": now, "action": "create", "from": None, "to": STATUS_VERIFY, "reason": fields["reason"], "by": by}],
                ensure_ascii=False,
            ),
            "created_at": now,
            "updated_at": now,
            "created_by": by,
        }
        # 查重与写入在同一写事务内：同 Scout 幂等；跨 Scout 的同一需求归到首条，
        # 另一 Scout 的运行记入首条的决定日志，不改首条的归属与状态
        return self.demands.insert_deduped(
            record, trace=lambda first: self._duplicate_trace(first, scout_id=run["scout_id"], run_id=run_id,
                                                               source=source, by=by)
        )

    @staticmethod
    def _duplicate_trace(first: dict, *, scout_id: str, run_id: str, source: dict, by: str) -> dict | None:
        """重复命中首条记录时写进其决定日志的来源条目；本就是首条的来源，或同一运行已记过，则不写。"""

        later = {
            "scout_id": scout_id, "run_id": run_id,
            # 只记标识：不存接口返回的查询条件等原文，到期清理也不经过这里
            "version_id": source.get("version_id") or "",
            "snapshot_id": source.get("snapshot_id") or "", "snapshot_sha256": source.get("snapshot_sha256") or "",
        }
        if (first["scout_id"], first["run_id"]) == (scout_id, run_id):
            return None
        if any(e.get("action") == DECISION_DUPLICATE and (e.get("source") or {}).get("run_id") == run_id
               for e in first["decision_log"]):
            return None
        return {
            "at": utc_now(), "action": DECISION_DUPLICATE, "from": first["status"], "to": first["status"],
            "reason": f"另一 Scout 的运行 {run_id} 重复采到同一需求：保留首条归属，未重复建立",
            "by": by, "source": later,
        }

    @staticmethod
    def _version(form: dict) -> int | None:
        raw = _pick(form.get("version")).strip()
        if not raw:
            return None
        if not raw.isdigit():
            raise DemandStale("页面缺少有效的版本号，请刷新后重试")
        return int(raw)

    @staticmethod
    def _signal_fields(form: dict) -> tuple[str, int, str]:
        signal_type = _text(form.get("signal_type"), "受众信号类型", 20)
        if signal_type not in creator_mod.SIGNAL_TYPES:
            raise DemandError("受众信号类型须为求购（purchase_request）或 DIY（diy）")
        count = _number(form.get("signal_count"), "信号条数", minimum=1, integer=True, allow_empty=False)
        observed = _text(form.get("signal_observed_at"), "信号观察日期", 10)
        try:
            datetime.strptime(observed, "%Y-%m-%d")
        except ValueError:
            raise DemandError("信号观察日期格式应为 YYYY-MM-DD") from None
        return signal_type, int(count), observed

    # ---------------------------------------------------------------- 展示与回放边界

    def is_hidden(self, demand: dict) -> bool:
        """纯回放模式（--replay）不展示真实（operational）记录：队列、详情与写操作一律不可达。"""

        return bool(getattr(self.wb, "replay_only", False)) and demand["data_class"] == "operational"

    def api_text_state(self, demand: dict) -> str:
        """沿用工作台现行边界，每次读取按来源**当前**授权复核：返回空串表示可展示缓存的接口原文，否则为不展示的原因。"""

        if getattr(self.wb, "replay_only", False):
            return "纯回放模式（--replay）不展示真实缓存的频道名、视频标题与查询条件"
        try:
            run = self._load_run(demand["run_id"])
        except DemandError:
            return "来源运行已不存在，无法复核授权，不展示缓存的频道名、视频标题与查询条件"
        summary = run.get("summary") or {}
        if summary.get("auth_blocked"):
            return "来源授权已撤回，不展示缓存的频道名、视频标题与查询条件"
        if summary.get("youtube_data_purged_at") or summary.get("youtube_data_expired"):
            return "来源快照已到期，YouTube API 原始数据已清理"
        return ""

    def for_display(self, demand: dict) -> dict:
        """读取时屏蔽接口原文（不写库）；需求名称、付款方、笔记、决定日志与标识等本地运营信息照常保留。"""

        reason = self.api_text_state(demand)
        if not reason:
            return demand
        masked = dict(demand)
        source = dict(masked["source"])
        for key in _API_SOURCE_KEYS:
            source.pop(key, None)
        masked.update(creator_handle="", video_title="", source=source, api_withheld=reason)
        return masked

    def list_visible(self, *, status: str | None = None) -> list[dict]:
        return [self.for_display(d) for d in self.demands.list(status=status) if not self.is_hidden(d)]

    def _get_checked(self, demand_id: str, expected_version: int | None) -> dict:
        demand = self.demands.get(demand_id)
        if self.is_hidden(demand):
            raise DemandError("纯回放模式（--replay）不展示也不改写真实来源的单条需求记录")
        if expected_version is not None and demand["version"] != int(expected_version):
            raise DemandStale("该需求已被其他操作更新，本次写入未生效；请刷新后查看最新状态")
        return demand

    @staticmethod
    def _log(demand: dict, action: str, to: str | None, reason: str, by: str) -> str:
        log = list(demand["decision_log"])
        log.append({
            "at": utc_now(), "action": action, "from": demand["status"], "to": to or demand["status"],
            "reason": reason, "by": by,
        })
        return json.dumps(log, ensure_ascii=False)

    def _commit(self, demand: dict, log_json: str, **changes) -> dict:
        return self.demands.update(
            demand["demand_id"], expected_version=demand["version"], decision_log_json=log_json, **changes
        )

    def edit(self, demand_id: str, form: dict, *, by: str = "operator") -> dict:
        demand = self._get_checked(demand_id, self._version(form))
        if demand["status"] == STATUS_FORWARDED:
            raise DemandError("已转入验证的需求保持转入时的记录；后续请在验证任务里记录结果")
        self._check_fresh(self._load_run(demand["run_id"]))
        fields = {key: _text(form.get(key), label, limit) for key, label, limit in EDITABLE_FIELDS}
        signal_type, signal_count, observed = self._signal_fields(form)
        edited = self._commit(
            demand, self._log(demand, DECISION_EDIT, None, "编辑需求字段与理由", by),
            **fields, signal_type=signal_type, signal_count=signal_count, signal_observed_at=observed,
            # 估算依据（信号、付款方、交付物等）已变：旧估算不再作为转入依据，须重新估算
            assessment_id=None,
        )
        if demand.get("assessment_id"):
            edited = self._commit(edited, self._log(edited, "assess", None, "编辑后原收益估算失效，须重新估算", by))
        return edited

    # ---------------------------------------------------------------- 决定

    def archive(self, demand_id: str, reason: str, *, by: str = "operator", expected_version: int | None = None) -> dict:
        demand = self._get_checked(demand_id, expected_version)
        reason = (reason or "").strip()
        if not reason:
            raise DemandError("归档必须填写原因")
        if demand["status"] == STATUS_FORWARDED:
            raise DemandError("该需求已转入验证：请到关联的验证任务记录结果，不在此归档")
        if demand["status"] == STATUS_ARCHIVED and demand["reason"] == reason:
            return demand
        return self._commit(
            demand, self._log(demand, DECISION_ARCHIVE, STATUS_ARCHIVED, reason, by),
            reason=reason, status=STATUS_ARCHIVED,
        )

    def reopen(self, demand_id: str, reason: str, *, by: str = "operator", expected_version: int | None = None) -> dict:
        demand = self._get_checked(demand_id, expected_version)
        reason = (reason or "").strip()
        if not reason:
            raise DemandError("恢复待核实必须填写原因")
        if demand["status"] != STATUS_ARCHIVED:
            raise DemandError("只有已归档的需求可以恢复为待核实")
        return self._commit(
            demand, self._log(demand, DECISION_REOPEN, STATUS_VERIFY, reason, by), reason=reason, status=STATUS_VERIFY
        )

    def note(self, demand_id: str, reason: str, *, by: str = "operator", expected_version: int | None = None) -> dict:
        demand = self._get_checked(demand_id, expected_version)
        reason = (reason or "").strip()
        if not reason:
            raise DemandError("请填写复核备注")
        if demand["status"] != STATUS_VERIFY:
            raise DemandError("只有待核实的需求可以更新复核备注")
        return self._commit(demand, self._log(demand, DECISION_NOTE, None, reason, by), reason=reason)

    # ---------------------------------------------------------------- 收益评估

    def build_candidate(self, demand: dict, form: dict | None = None) -> dict:
        form = form or {}
        run = self._load_run(demand["run_id"])
        sim = demand["data_class"] == "simulated"

        def src(label: str) -> dict:
            return {"basis": "tentative", "source": (SIMULATED_PREFIX if sim else "运营复核：") + label}

        product = {}
        for key in creator_mod.PRODUCT_KEYS:
            product[key] = _number(form.get(f"m_{key}"), "估算输入", minimum=0.0)
        tax = product.get("tax_rate")
        if tax is not None and not 0 <= tax <= 1:
            raise DemandError("税率须为 0–1 的比率")
        product.update(src("成本与价格均为运营暂定估计，未知项留空"))
        product["currency"] = "USD"
        days = _number(form.get("m_collection_days"), "交付后回款天数", minimum=0, integer=True, allow_empty=False)
        signals = [{
            "type": demand["signal_type"], "count": demand["signal_count"],
            "evidence_ref": f"demand:{demand['demand_id']}",
            "observed_at": demand["signal_observed_at"], **src("公开受众信号，不是买家确认"),
        }]
        auth = self.authorization(
            run,
            commercial_use=_pick(form.get("commercial_use")) or "unknown",
            commercial_evidence=_pick(form.get("commercial_evidence")),
            simulated=sim,
        )
        return {
            # 只用标识（频道 ID、条目键）：接口返回的频道名与标题不写入收益模型
            "candidate_id": demand["demand_id"],
            "creator": {"creator_id": demand["creator_key"], "handle": demand["item_key"], "platform": "youtube"},
            "authorization": {
                "evidence_ref": auth["evidence_ref"],
                "signal_collection_usage": auth["signal"],
                "commercial_use": auth["commercial"],
                "basis": "reported",
                "source": auth["source"],
            },
            "commitment": {
                "spec_confirmed": False, "purchase_intent_confirmed": False,
                "evidence_ref": f"demand:{demand['demand_id']}",
                **src("公开视频与公开评论不能充当买家确认；博主尚未确认规格与采购意愿"),
            },
            "demand": {"audience_signals": signals, **src("运营从命中视频整理的受众信号")},
            "supply_fit": {
                "category": _text(form.get("m_supply_fit"), "国内供给适配度", 20),
                **src("运营对国内供给的判断"),
            },
            "verify_cost": {
                "estimated_hours": _number(form.get("m_verify_hours"), "核实工时", minimum=0.0, allow_empty=False),
                **src("运营估计的核实工时"),
            },
            "product": product,
            "payment": {
                "collection_days": days, "terms": _optional(form.get("m_terms"), 300, "付款条件") or "未约定",
                **src("付款条件为运营暂定记录"),
            },
        }

    def _ranking_config(self, run: dict) -> ranking.RankingConfig:
        coarse = self.wb.get_version(run["version_id"])["config"]["coarse"]
        return ranking.RankingConfig(
            model_id=creator_mod.MODEL_ID, inputs="", weights=dict(coarse["weights"]),
            supply_fit_scores=dict(coarse["supply_fit_scores"]), coarse_pass_min=float(coarse["coarse_pass_min"]),
        )

    def assess(self, demand_id: str, form: dict, *, by: str = "operator", expected_version: int | None = None) -> dict:
        demand = self._get_checked(demand_id, expected_version)
        if demand["status"] == STATUS_ARCHIVED:
            raise DemandError("已归档的需求不做收益估算；如需继续请先恢复为待核实")
        if self.assessment_store is None:
            raise DemandError("收益评估模块未挂载")
        run = self._load_run(demand["run_id"])
        self._check_fresh(run)
        candidate = self.build_candidate(demand, form)
        try:
            item = self.wb.get_run_item(run["run_id"], demand["item_key"])["item"]
        except Exception as exc:
            # 授权撤回后运行明细不可读：最终筛选记为阻断，门禁随之阻断
            item = {"final_outcome": "blocked", "reason": str(exc)}
        dc = demand["data_class"]
        ctx = webassess.AssessmentContext(
            opportunity_key=opportunity_key(run, demand_id),
            scout_id=run["scout_id"], scout_version=run["version_tag"], version_id=run["version_id"],
            run_id=run["run_id"], item_key=demand["item_key"],
            lead_key=demand_scope_key(demand), scope_key=demand_scope_key(demand),
            data_class=dc, source_data_class=dc, default_model_id=webassess.CREATOR_MODEL_ID, currency="USD",
            evaluated_at=utc_now(), source_connector=run["connector"], ranking_config=self._ranking_config(run),
            rule_version=creator_mod.RULE_VERSION,
            # 最终筛选结论取运行记录里该候选的真实结果，不写死通过
            final_screening={
                "final_outcome": item.get("final_outcome"), "rule_outcome": item.get("rule_outcome"),
                "extra_outcome": item.get("extra_outcome"), "reason_code": item.get("reason_code"),
                "reason": item.get("reason"),
            },
            unverified_inputs_note="单条需求收益估算：输入由运营在复核页填写，公开评论不是买家确认；未知成本保留为空。",
        )
        try:
            existing = self.assessment_store.list_assessments(opportunity_key=ctx.opportunity_key)
            assessment = self.assessment_store.save_assessment(
                candidate=candidate, context=ctx,
                scenario_kind="baseline" if not existing else "what_if",
                scenario_name="基准估算" if not existing else f"试算 #{len(existing) + 1}",
                evidence_rows=[{
                    "source": run["connector"], "candidate_id": demand_id, "evidence_ref": demand["video_url"],
                    "notice_url": demand["video_url"], "verified": True,
                }],
            )
        except (webassess.AssessError, creator_mod.CreatorError) as exc:
            raise DemandError(str(exc)) from None
        return self._commit(
            demand,
            self._log(demand, "assess", None, f"收益估算 {assessment['assessment_id']}（{assessment['conclusion']}）", by),
            assessment_id=assessment["assessment_id"], opportunity_key=ctx.opportunity_key,
        )

    # ---------------------------------------------------------------- 转入验证

    def forward(self, demand_id: str, *, owner: str, question: str, due_in_days: int = 7, by: str = "operator",
                expected_version: int | None = None) -> tuple[dict, bool]:
        current = self.demands.get(demand_id)
        if current["status"] == STATUS_FORWARDED and current.get("task_id"):
            return current, False  # 幂等：已转入直接返回原任务，不重复建商机、任务或确认
        try:
            demand = self._get_checked(demand_id, expected_version)
        except DemandStale:
            latest = self.demands.get(demand_id)
            if latest["status"] == STATUS_FORWARDED:
                return latest, False  # 另一操作已完成转入：返回原任务，不重复建立
            raise
        if demand["status"] == STATUS_ARCHIVED:
            raise DemandError("已归档的需求不进跟进与商机 KPI；如需验证请先恢复为待核实")
        if self.follow_store is None or self.assessment_store is None:
            raise DemandError("验证跟进或收益评估模块未挂载")
        if not (demand.get("assessment_id") or "").strip():
            raise DemandError("转入前须先完成收益估算（门禁与粗排通过才可打开验证任务）")
        # 按当前配置重新核对来源、授权与到期，不沿用估算当时的授权
        run = self._load_run(demand["run_id"])
        self._check_fresh(run)
        assessment = self.assessment_store.get_assessment(demand["assessment_id"])
        if assessment is None:
            raise DemandError("关联的收益估算已不存在，请重新估算")
        source = self.wb.get_source(run.get("source_id"))
        purpose = ((run.get("auth_check") or {}).get("purpose")) or COLLECTION_PURPOSE
        check = wb_mod.check_source_authorization(source, purpose)
        if not check["allowed"]:
            raise DemandError(f"不能转入验证：数据源当前的采集用途授权未通过（{check['reason']}）")
        res = assessment["result"]
        if res.get("gate", {}).get("status") != "pass" or not res.get("coarse_pass"):
            raise DemandError(
                f"不能转入验证：最近一次估算未通过门禁或粗排（门禁 {res.get('gate', {}).get('status')}，"
                f"粗排 {'通过' if res.get('coarse_pass') else '未过'}）"
            )
        entry = {
            "candidate_id": demand_id, "gate": dict(res["gate"]), "coarse_pass": bool(res["coarse_pass"]),
            "coarse": dict(res["coarse"]), "no_demand_evidence": bool(res.get("no_demand_evidence", False)),
            "stage": res.get("stage", "demo"),
        }
        opened = utc_now()
        due = (datetime.fromisoformat(opened.replace("Z", "+00:00"))
               + timedelta(days=max(1, min(90, int(due_in_days))))).isoformat().replace("+00:00", "Z")
        opp_key = demand["opportunity_key"] or opportunity_key(run, demand_id)
        evidence_refs = [{
            "source": run["connector"], "notice_url": demand["video_url"], "candidate_id": demand_id,
            "demand_id": demand_id, "assessment_id": assessment["assessment_id"],
        }]
        origin = {
            "scout_id": run["scout_id"], "version_id": run["version_id"], "version_tag": run["version_tag"],
            "run_id": run["run_id"], "item_key": demand["item_key"],
            "opportunity_key": opp_key, "lead_key": demand_scope_key(demand),
            "source_data_class": demand["data_class"], "ingest_channel": run.get("ingest_channel") or "",
            "evidence_refs": evidence_refs, "demand_id": demand_id,
        }
        link_meta = {
            "opportunity_key": opp_key, "lead_key": demand_scope_key(demand),
            "data_class": demand["data_class"], "scout_id": run["scout_id"], "version_id": run["version_id"],
            "version_tag": run["version_tag"], "run_id": run["run_id"], "item_key": demand["item_key"],
            "source_data_class": demand["data_class"], "ingest_channel": run.get("ingest_channel") or "",
            "title": demand["title"], "buyer_display": demand["item_key"],
            "evidence_refs": evidence_refs,
        }
        log = self._log(demand, DECISION_FORWARD, STATUS_FORWARDED, "转入验证", by)
        # 单一写事务：校验需求行版本 → 建任务 → 写商机关联 → 更新需求行。其他写操作（归档 / 编辑）在
        # SQLite 写锁上排队，拿到锁后按版本号被拒；进程中途崩溃则整体回滚，不会留下无主任务或半成品。
        conn = sqlite3.connect(str(self.demands.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, version, task_id, assessment_id, opportunity_key, decision_log_json"
                " FROM pathb_demands WHERE demand_id = ?", (demand_id,),
            ).fetchone()
            if row is None:
                raise DemandError(f"找不到需求 {demand_id}")
            if row["status"] == STATUS_FORWARDED and row["task_id"]:
                conn.rollback()
                return self.demands.get(demand_id), False  # 另一提交已完成转入：返回原任务，不重复建立
            if row["status"] == STATUS_ARCHIVED:
                raise DemandError("已归档的需求不进跟进与商机 KPI；如需验证请先恢复为待核实")
            if row["version"] != demand["version"]:
                raise DemandStale("该需求已被其他操作更新，本次写入未生效；请刷新后查看最新状态")
            if row["assessment_id"] != assessment["assessment_id"]:
                raise DemandStale("该需求的收益估算已更新，本次转入未生效；请刷新后基于最新估算再转入")
            log = self._log({**demand, "status": row["status"]}, DECISION_FORWARD, STATUS_FORWARDED, "转入验证", by)
            opp_key = row["opportunity_key"] or opp_key
            expected = validation.check_openable(entry, is_creator=True)
            task, created = self.follow_store.open_validation_task_in_tx(
                conn, entry=entry, kind=expected, source=run["connector"], data_class=demand["data_class"],
                scope_key=demand_scope_key(demand),
                payer_keys=validation.payer_keys_for(demand["creator_key"], demand["item_key"]),
                quote_deadline_hours=72, model_id=assessment["model_id"], rule_id=creator_mod.RULE_ID,
                rule_version=creator_mod.RULE_VERSION, config_path=f"workbench:{run['scout_id']}:{run['version_id']}",
                config_version=run["version_tag"], inputs_path=f"demands:{demand_id}",
                inputs_sha256=assessment["inputs_sha256"], evaluated_at=assessment["evaluated_at"],
                opened_at=opened, due_at=due, owner=owner, question=question, demand_quantity=None,
                origin={**origin, "opportunity_key": opp_key},
                link_meta={**link_meta, "opportunity_key": opp_key},
            )
            log_entries = json.loads(log)
            log_entries[-1]["reason"] = f"转入验证任务 #{task['task_id']}"
            cur = conn.execute(
                "UPDATE pathb_demands SET status = ?, task_id = ?, forwarded_at = ?, opportunity_key = ?,"
                " decision_log_json = ?, updated_at = ?, version = version + 1"
                " WHERE demand_id = ? AND version = ?",
                (STATUS_FORWARDED, task["task_id"], opened, opp_key, json.dumps(log_entries, ensure_ascii=False),
                 opened, demand_id, demand["version"]),
            )
            if cur.rowcount != 1:
                raise DemandStale("该需求已被其他操作更新，本次写入未生效；请刷新后查看最新状态")
            conn.commit()
        except Exception as exc:
            conn.rollback()
            if isinstance(exc, (DemandError, validation.ValidationError)):
                if isinstance(exc, validation.ValidationError):
                    raise DemandError(f"不能转入验证：{exc}") from None
                raise
            raise DemandError(f"不能转入验证：{exc}") from None
        finally:
            conn.close()
        return self.demands.get(demand_id), created

    # ---------------------------------------------------------------- 到期清理

    def purge_expired(self, now: str | None = None) -> dict:
        """来源快照到期或已被清理的需求：真实删除本表内的接口文本（运营笔记与标识保留）。"""

        now = now or utc_now()
        purged: list[str] = []
        for demand in self.demands.list():
            try:
                run = self._load_run(demand["run_id"])
            except DemandError:
                run = None
            expired = run is not None and bool((run.get("summary") or {}).get("youtube_data_purged_at"))
            expires_at = (demand.get("source") or {}).get("expires_at") or ""
            if not expired and expires_at and yt_discovery.is_expired(expires_at, now):
                expired = True
            if expired:
                purged.append(demand["demand_id"])
        result = {"purged": self.demands.purge_api_text(purged, now), "checked": now}
        # 联动 P1 评论取证（按契约）：同一轮到期清理 YouTube API 评论数据
        try:
            from . import pathb_comments

            result["comments"] = pathb_comments.purge_expired_comments(self.wb, now=now)
        except ImportError:
            pass
        except Exception as exc:  # noqa: BLE001 - 评论清理失败不阻断需求侧清理，但留下原因
            result["comments_error"] = str(exc)
        return result


def backlink_html(db_path, *, opportunity_key: str | None = None, task_id: int | None = None) -> str:
    """估算详情 / 验证任务详情回到原单条需求的链接；没有对应需求时返回空串。"""

    clause, param = ("opportunity_key = ?", opportunity_key) if opportunity_key else ("task_id = ?", task_id)
    if param is None:
        return ""
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                f"SELECT demand_id, title, status FROM pathb_demands WHERE {clause} LIMIT 1", (param,)
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return ""
    if row is None:
        return ""
    import html as _html

    return (
        f'<div class="crumbs" id="demand-backlink"><a href="/demands/{_html.escape(row["demand_id"])}">'
        f'← 返回原单条需求：{_html.escape(row["title"])}（{STATUS_LABELS.get(row["status"], row["status"])}）</a></div>'
    )
