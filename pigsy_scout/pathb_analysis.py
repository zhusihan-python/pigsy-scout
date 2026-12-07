"""路径 B P0 · 批量分析与集成：多视频批量读取评论、识别与价值筛选、待复核候选、六问卡、补证重算与关联引用。

边界：
- 复用 pathb_comments 的评论接口（同一套授权、回放、到期与密钥校验），本模块不另发网络请求。
- 候选按「来源类型 + 运行 + 视频 ID + 评论 ID」去重：同一运行内重复提交、中断重试都只有一份；不同运行
  即使命中同一视频也各自成一条，原文、判定与关联只在所属运行内可见，不跨来源合并。
- 识别（intent.classify）与价值筛选（value_screen.screen）只被调用，不被改写；缺任一模块时记为
  「未就绪」，不生成候选，也不编造结果。机器从不填付款方、数量、利润与授权，这些只来自人工补证。
- 禁止自动确认、外联、复活归档：候选只有「待复核」与「已关联需求」两种状态；关联只写入既有评论引用，
  已归档的需求拒绝关联，已挂在归档需求上的评论不再新建引用；任何操作都不建任务、不记确认。
- 候选里只保留评论原文摘录与作者名这两项接口文本，快照到期时真实清空。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
from urllib.parse import quote, unquote

from . import pathb_comments as comments
from . import pathb_demand as demand_mod
from . import workbench as wb_mod

KIND_YOUTUBE = "youtube_comment"
KIND_FORUM = "forum_post"
SOURCE_LABELS = {KIND_YOUTUBE: "YouTube 评论", KIND_FORUM: "论坛帖子"}

INTENT_KINDS = ("buy", "shortage", "quote", "custom", "digital", "diy", "other")
INTENT_KIND_LABELS = {
    "buy": "实体求购", "shortage": "缺货求购", "quote": "询价", "custom": "定制需求",
    "digital": "数字资料需求", "diy": "DIY 自制需求", "other": "无明确需求",
}

BATCH_RUNNING = "running"
BATCH_DONE = "done"
BATCH_PARTIAL = "partial"
BATCH_INTERRUPTED = "interrupted"
BATCH_STATUS_LABELS = {
    BATCH_RUNNING: "处理中", BATCH_DONE: "已完成", BATCH_PARTIAL: "部分失败", BATCH_INTERRUPTED: "处理中断",
}

VIDEO_PENDING = "pending"
VIDEO_DONE = "done"
VIDEO_FAILED = "failed"
VIDEO_SKIPPED = "skipped"
VIDEO_STATUS_LABELS = {VIDEO_PENDING: "未处理", VIDEO_DONE: "完成", VIDEO_FAILED: "失败", VIDEO_SKIPPED: "已跳过"}

STATUS_CANDIDATE = "candidate"
STATUS_LINKED = "linked"
# 评论已挂在归档需求上：留作追溯，不计入待复核，也不能再新建引用
STATUS_ARCHIVED_CITED = "archived_cited"
STATUS_LABELS = {
    STATUS_CANDIDATE: "待复核", STATUS_LINKED: "已关联需求", STATUS_ARCHIVED_CITED: "已有归档引用",
}
OPEN_STATUSES = (STATUS_CANDIDATE, STATUS_LINKED)

MAX_VIDEOS = 10
MAX_PAGES = 3
DEFAULT_PAGES = 1
# commentThreads.list 每次请求计 1 单位配额（YouTube Data API 配额说明）
REQUEST_UNITS = 1
TEXT_EXCERPT_LIMIT = 600

# 人工补证字段：与 value_screen 结果同名；枚举字段用于判定
SUPPLEMENT_FIELDS = (
    ("requester", "提出方（谁提出需求）", 300),
    ("payer", "付款方（谁付钱）", 300),
    ("existing_supply", "现有供给（他们现在怎么解决）", 2000),
    ("our_value", "我方差异价值（市售已满足时，我方还能提供什么）", 2000),
    ("deliverable", "可交付物（规格与数量口径）", 500),
    ("revenue", "收益依据（数量、单价或利润依据及其出处）", 2000),
)
SUPPLEMENT_CHOICES = (
    ("requester_kind", "提出方类型", (("audience", "受众"), ("creator", "博主"), ("unknown", "未知"))),
    ("supply_kind", "现有供给类型", (("gap", "无现有供给，存在供给缺口"), ("market", "已有市售供给"),
                                   ("membership", "博主已有会员资料"), ("unknown", "未知"))),
    # 仅在 supply_kind 为 membership 时参与判定：会员资料就是该产品且无我方委托才排除
    ("membership_subject", "会员资料与需求产品的关系", (("product", "就是该需求产品"), ("other", "无关或其他产品"),
                                                 ("unknown", "不明"))),
    ("authorization", "授权依据", (("allowed", "允许"), ("forbidden", "禁止"), ("unknown", "未知"))),
)
COMMISSION_FIELD = "our_commission"
# 与 value_screen 的枚举逐项一致（集成测试核对），本模块不自行扩展
SCREEN_ENUMS = {
    "supply_kind": ("gap", "market", "membership", "unknown"),
    "membership_subject": ("product", "other", "unknown"),
    "authorization": ("allowed", "forbidden", "unknown"),
    "requester_kind": ("audience", "creator", "unknown"),
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pathb_analysis_batches (
    batch_id       TEXT PRIMARY KEY,
    request_key    TEXT NOT NULL UNIQUE,
    run_id         TEXT NOT NULL,
    targets_json   TEXT NOT NULL,
    pages_budget   INTEGER NOT NULL,
    data_class     TEXT NOT NULL,
    snapshot_id    TEXT NOT NULL DEFAULT '',
    expires_at     TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL,
    stop_reason    TEXT NOT NULL DEFAULT '',
    summary_json   TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    created_by     TEXT NOT NULL DEFAULT 'operator'
);
CREATE TABLE IF NOT EXISTS pathb_analysis_videos (
    batch_id        TEXT NOT NULL,
    video_id        TEXT NOT NULL,
    item_key        TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL,
    requests        INTEGER NOT NULL DEFAULT 0,
    cached_pages    INTEGER NOT NULL DEFAULT 0,
    top_level_count INTEGER NOT NULL DEFAULT 0,
    reply_count     INTEGER NOT NULL DEFAULT 0,
    truncated       INTEGER NOT NULL DEFAULT 0,
    total_hint      INTEGER,
    analyzed        INTEGER NOT NULL DEFAULT 0,
    hits            INTEGER NOT NULL DEFAULT 0,
    archived        INTEGER NOT NULL DEFAULT 0,
    errors          INTEGER NOT NULL DEFAULT 0,
    error_kind      TEXT NOT NULL DEFAULT '',
    error_message   TEXT NOT NULL DEFAULT '',
    processed_at    TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (batch_id, video_id)
);
CREATE TABLE IF NOT EXISTS pathb_analyses (
    analysis_id      TEXT PRIMARY KEY,
    source_kind      TEXT NOT NULL,
    video_id         TEXT NOT NULL DEFAULT '',
    comment_id       TEXT NOT NULL,
    run_id           TEXT NOT NULL,
    item_key         TEXT NOT NULL DEFAULT '',
    evidence_url     TEXT NOT NULL DEFAULT '',
    video_url        TEXT NOT NULL DEFAULT '',
    author_display   TEXT NOT NULL DEFAULT '',
    text             TEXT NOT NULL DEFAULT '',
    signal_json      TEXT NOT NULL DEFAULT '{}',
    intent_json      TEXT NOT NULL DEFAULT '{}',
    screen_json      TEXT NOT NULL DEFAULT '{}',
    supplements_json TEXT NOT NULL DEFAULT '[]',
    decision         TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL,
    demand_id        TEXT,
    citation_id      TEXT,
    data_class       TEXT NOT NULL,
    snapshot_id      TEXT NOT NULL DEFAULT '',
    expires_at       TEXT NOT NULL DEFAULT '',
    first_seen_batch TEXT NOT NULL DEFAULT '',
    last_batch_id    TEXT NOT NULL DEFAULT '',
    analyzed_at      TEXT NOT NULL DEFAULT '',
    updated_at       TEXT NOT NULL,
    purged_at        TEXT NOT NULL DEFAULT '',
    UNIQUE (source_kind, run_id, video_id, comment_id)
);
CREATE INDEX IF NOT EXISTS idx_pathb_analyses_decision ON pathb_analyses (decision, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pathb_analyses_run ON pathb_analyses (run_id, video_id, status);
CREATE INDEX IF NOT EXISTS idx_pathb_analysis_batches_run ON pathb_analysis_batches (run_id, created_at DESC);
"""

_BATCH_COLUMNS = (
    "batch_id", "request_key", "run_id", "targets_json", "pages_budget", "data_class", "snapshot_id",
    "expires_at", "status", "stop_reason", "summary_json", "created_at", "updated_at", "created_by",
)
_VIDEO_COLUMNS = (
    "batch_id", "video_id", "item_key", "status", "requests", "cached_pages", "top_level_count", "reply_count",
    "truncated", "total_hint", "analyzed", "hits", "archived", "errors", "error_kind", "error_message", "processed_at",
)
_ANALYSIS_COLUMNS = (
    "analysis_id", "source_kind", "video_id", "comment_id", "run_id", "item_key", "evidence_url",
    "video_url", "author_display", "text", "signal_json", "intent_json", "screen_json", "supplements_json",
    "decision", "status", "demand_id", "citation_id", "data_class", "snapshot_id", "expires_at",
    "first_seen_batch", "last_batch_id", "analyzed_at", "updated_at", "purged_at",
)
# 冲突更新时不覆盖的列：标识由唯一键决定，关联与首次发现批次沿用已有记录
_ANALYSIS_KEEP = ("analysis_id", "source_kind", "run_id", "video_id", "comment_id")

_STOP_KINDS = ("quota_exceeded", "unauthorized", "expired", "replay_blocked")


class AnalysisError(Exception):
    """批量分析的业务错误。"""

    def __init__(self, message: str, *, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def utc_now_iso() -> str:
    return comments.utc_now_iso()


def _pick(raw) -> str:
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return "" if raw is None else str(raw)


def analysis_id_for(source_kind: str, run_id: str, video_id: str, comment_id: str) -> str:
    raw = f"{source_kind}|{run_id}|{video_id}|{comment_id}".encode("utf-8")
    return f"ana-{hashlib.sha256(raw).hexdigest()[:12]}"


def intent_module():
    """识别模块（P0 第 1 项）。缺失时返回 None，由调用方记为未就绪。"""

    try:
        from . import intent
    except ImportError:
        return None
    return intent


def screen_module():
    """价值筛选模块（P0 第 2 项）。缺失时返回 None。"""

    try:
        from . import value_screen
    except ImportError:
        return None
    return value_screen


def validate_intent(result) -> dict:
    """按约定校验 classify 的输出：固定键齐全，confidence 为 0~1 数值，其余为字符串。"""

    if not isinstance(result, dict):
        raise AnalysisError("识别模块返回的不是字典")
    kind = result.get("kind")
    if kind not in INTENT_KINDS:
        raise AnalysisError(f"识别模块返回的类别不合规：{kind!r}")
    confidence = result.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0.0 <= confidence <= 1.0:
        raise AnalysisError("识别模块返回的 confidence 应为 0~1 数值")
    for key in ("evidence", "reason", "version"):
        if not isinstance(result.get(key), str):
            raise AnalysisError(f"识别模块返回的 {key} 应为字符串")
    return result


def encode_target(item_key: str, video_id: str) -> str:
    """表单里一个勾选值：百分号编码的候选键 + 冒号 + 视频 ID（编码后的候选键不含冒号）。"""

    return f"{quote(item_key, safe='')}:{video_id}"


def decode_target(value: str) -> tuple[str, str]:
    raw = str(value or "")
    if ":" not in raw:
        raise AnalysisError("勾选的视频格式不正确，请从运行页重新勾选", kind="invalid_params")
    item_key, video_id = raw.split(":", 1)
    item_key, video_id = unquote(item_key).strip(), video_id.strip()
    if not item_key or not video_id:
        raise AnalysisError("勾选的视频缺少候选键或视频 ID", kind="invalid_params")
    return item_key, video_id


class _StopBatch(Exception):
    """配额耗尽、授权失效或快照到期：当前视频记失败，其余视频不再请求接口。"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


def _analysis_from_row(row) -> dict:
    out = dict(row)
    for key in ("signal", "intent", "screen", "supplements"):
        out[key] = json.loads(out.pop(f"{key}_json") or ("[]" if key == "supplements" else "{}"))
    return out


class PathBAnalysisStore:
    """批量、逐视频进度与候选表（与 workbench.sqlite 同库，独立表，短连接）。"""

    def __init__(self, db_path):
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
    def _decode_batch(row, videos) -> dict:
        batch = dict(row)
        batch["targets"] = json.loads(batch["targets_json"])
        batch["summary"] = json.loads(batch["summary_json"] or "{}")
        batch["videos"] = [dict(v) for v in videos]
        return batch

    def get_batch(self, batch_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM pathb_analysis_batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if row is None:
                return None
            videos = conn.execute(
                "SELECT * FROM pathb_analysis_videos WHERE batch_id = ? ORDER BY rowid", (batch_id,)
            ).fetchall()
        return self._decode_batch(row, videos)

    def create_batch(self, row: dict, targets: list[dict]) -> tuple[dict, bool]:
        """按 request_key 幂等建批次：并发重复提交只建一条，返回 (批次, 是否新建)。"""

        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                f"INSERT OR IGNORE INTO pathb_analysis_batches ({', '.join(_BATCH_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(_BATCH_COLUMNS))})", [row[c] for c in _BATCH_COLUMNS],
            )
            created = cur.rowcount == 1
            if created:
                conn.executemany(
                    "INSERT INTO pathb_analysis_videos (batch_id, video_id, item_key, status) VALUES (?, ?, ?, ?)",
                    [(row["batch_id"], t["video_id"], t["item_key"], VIDEO_PENDING) for t in targets],
                )
            saved = conn.execute(
                "SELECT * FROM pathb_analysis_batches WHERE batch_id = ?", (row["batch_id"],)
            ).fetchone()
            videos = conn.execute(
                "SELECT * FROM pathb_analysis_videos WHERE batch_id = ? ORDER BY rowid", (row["batch_id"],)
            ).fetchall()
        return self._decode_batch(saved, videos), created

    def set_batch(self, batch_id: str, *, status: str, stop_reason: str | None = None,
                  summary: dict | None = None, now: str = "") -> None:
        sets, params = ["status = ?", "updated_at = ?"], [status, now]
        if stop_reason is not None:
            sets.append("stop_reason = ?")
            params.append(stop_reason)
        if summary is not None:
            sets.append("summary_json = ?")
            params.append(json.dumps(summary, ensure_ascii=False))
        with self._conn() as conn:
            conn.execute(f"UPDATE pathb_analysis_batches SET {', '.join(sets)} WHERE batch_id = ?", [*params, batch_id])

    def upsert_video(self, row: dict) -> None:
        updates = ", ".join(f"{c} = excluded.{c}" for c in _VIDEO_COLUMNS[3:])
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO pathb_analysis_videos ({', '.join(_VIDEO_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(_VIDEO_COLUMNS))}) "
                f"ON CONFLICT(batch_id, video_id) DO UPDATE SET {updates}",
                [row.get(c) for c in _VIDEO_COLUMNS],
            )

    def list_batches(self, *, run_id: str | None = None, limit: int = 50) -> list[dict]:
        where, params = ("WHERE run_id = ?", [run_id]) if run_id else ("", [])
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM pathb_analysis_batches {where} ORDER BY created_at DESC, batch_id DESC LIMIT ?",
                [*params, int(limit)],
            ).fetchall()
            if not rows:
                return []
            by_batch: dict[str, list] = {}
            for v in conn.execute(
                "SELECT * FROM pathb_analysis_videos WHERE batch_id IN "
                f"({', '.join('?' * len(rows))}) ORDER BY rowid", [r["batch_id"] for r in rows]
            ):
                by_batch.setdefault(v["batch_id"], []).append(dict(v))
        return [self._decode_batch(r, by_batch.get(r["batch_id"], [])) for r in rows]

    def archived_citation(self, video_id: str, comment_id: str) -> dict | None:
        """该评论是否已挂在归档需求上；有则不再新建引用，也不把候选当作待复核。"""

        with self._conn() as conn:
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pathb_comment_citations'"
            ).fetchone():
                return None
            row = conn.execute(
                "SELECT c.citation_id, c.demand_id, c.demand_id AS cited_demand FROM pathb_comment_citations c "
                "JOIN pathb_demands d ON d.demand_id = c.demand_id "
                "WHERE c.video_id = ? AND c.comment_id = ? AND d.status = 'archived' LIMIT 1",
                (video_id, comment_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_analysis(self, analysis_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM pathb_analyses WHERE analysis_id = ?", (analysis_id,)).fetchone()
        return _analysis_from_row(row) if row is not None else None

    def find_analysis(self, source_kind: str, run_id: str, video_id: str, comment_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM pathb_analyses WHERE source_kind = ? AND run_id = ? AND video_id = ? AND comment_id = ?",
                (source_kind, run_id, video_id, comment_id),
            ).fetchone()
        return _analysis_from_row(row) if row is not None else None

    def list_analyses(self, *, decision: str | None = None, run_id: str | None = None,
                      source_kind: str | None = None) -> list[dict]:
        """run_id 是硬边界：只列出该运行自己的候选，不同运行即使命中同一视频也互不可见。"""

        clauses, params = [], []
        if decision:
            clauses.append("decision = ?")
            params.append(decision)
        if source_kind:
            clauses.append("source_kind = ?")
            params.append(source_kind)
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM pathb_analyses{where} ORDER BY updated_at DESC, analysis_id ASC LIMIT 2000", params
            ).fetchall()
        return [_analysis_from_row(r) for r in rows]

    def upsert_analysis(self, row: dict) -> tuple[dict, bool]:
        """按 (来源类型, 运行, 视频 ID, 评论 ID) 幂等写入：同一运行内重复提交与重试只保留一份。

        调用方已把既有记录的补证与判定并入 row；这里只沿用关联、状态与首次发现批次。
        """

        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT status, demand_id, citation_id, first_seen_batch FROM pathb_analyses "
                "WHERE source_kind = ? AND run_id = ? AND video_id = ? AND comment_id = ?",
                (row["source_kind"], row["run_id"], row["video_id"], row["comment_id"]),
            ).fetchone()
            if existing is not None:
                row["first_seen_batch"] = existing["first_seen_batch"]
                row["status"] = existing["status"]
                row["demand_id"] = existing["demand_id"]
                row["citation_id"] = existing["citation_id"]
            updates = ", ".join(f"{c} = excluded.{c}" for c in _ANALYSIS_COLUMNS if c not in _ANALYSIS_KEEP)
            conn.execute(
                f"INSERT INTO pathb_analyses ({', '.join(_ANALYSIS_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(_ANALYSIS_COLUMNS))}) "
                f"ON CONFLICT(source_kind, run_id, video_id, comment_id) DO UPDATE SET {updates}",
                [row[c] for c in _ANALYSIS_COLUMNS],
            )
            saved = conn.execute(
                "SELECT * FROM pathb_analyses WHERE source_kind = ? AND run_id = ? AND video_id = ? AND comment_id = ?",
                (row["source_kind"], row["run_id"], row["video_id"], row["comment_id"]),
            ).fetchone()
        return _analysis_from_row(saved), existing is None

    def update_analysis(self, analysis_id: str, *, now: str, **changes) -> dict:
        allowed = {"screen_json", "supplements_json", "decision", "status", "demand_id", "citation_id"}
        unknown = set(changes) - allowed
        if unknown:
            raise AnalysisError(f"未知字段：{', '.join(sorted(unknown))}")
        sets = [f"{key} = ?" for key in changes] + ["updated_at = ?"]
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE pathb_analyses SET {', '.join(sets)} WHERE analysis_id = ?",
                [*changes.values(), now, analysis_id],
            )
            if cur.rowcount != 1:
                raise AnalysisError(f"找不到候选 {analysis_id}", kind="not_found")
        return self.get_analysis(analysis_id)

    def purge_analysis(self, analysis_id: str, now: str) -> None:
        """到期清理：真实清空评论原文摘录、作者名与信号里的同名字段，保留标识、判定与人工补证。"""

        with self._conn() as conn:
            row = conn.execute(
                "SELECT signal_json FROM pathb_analyses WHERE analysis_id = ? AND purged_at = ''", (analysis_id,)
            ).fetchone()
            if row is None:
                return
            signal = json.loads(row["signal_json"] or "{}")
            signal["text"] = ""
            signal["author_display"] = ""
            conn.execute(
                "UPDATE pathb_analyses SET text = '', author_display = '', signal_json = ?, purged_at = ?, "
                "updated_at = ? WHERE analysis_id = ? AND purged_at = ''",
                (json.dumps(signal, ensure_ascii=False), now, now, analysis_id),
            )


class PathBAnalysisService:
    """批量提交、逐视频处理、候选读写、补证重算、关联引用、论坛分析卡与到期清理。"""

    def __init__(self, wb, *, comment_svc: comments.PathBCommentService | None = None, store=None,
                 demand_store=None):
        self.wb = wb
        self.comments = comment_svc or comments.PathBCommentService(wb)
        self.store = store or PathBAnalysisStore(wb.db_path)
        self.demands = demand_store or demand_mod.PathBDemandStore(wb.db_path)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _batch_lock(self, batch_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(batch_id, threading.Lock())

    def _safe_run(self, run_id: str) -> dict | None:
        try:
            return self.wb.get_run(run_id)
        except Exception:
            return None

    @staticmethod
    def _wrap(exc: Exception) -> AnalysisError:
        return AnalysisError(str(exc), kind=getattr(exc, "kind", "") or "error")

    # ---------------------------------------------------------------- 数据性质与访问边界

    @staticmethod
    def data_class_for(run: dict) -> str:
        return "operational" if run.get("data_class") in ("real", "operational") else "simulated"

    def is_hidden(self, analysis: dict) -> bool:
        """纯回放模式（--replay）不展示真实（operational）候选：队列、详情与写操作一律不可达。"""

        return bool(getattr(self.wb, "replay_only", False)) and analysis["data_class"] == "operational"

    def text_access_reason(self, analysis: dict, *, now: str | None = None) -> str:
        """每次读取按来源**当前**授权复核：返回空串表示可展示缓存的接口原文，否则为不展示的原因。"""

        if analysis.get("purged_at"):
            return "来源快照已到期，接口原文已清理"
        if getattr(self.wb, "replay_only", False):
            return "纯回放模式（--replay）不展示真实缓存的评论原文"
        run = self._safe_run(analysis["run_id"])
        if run is None:
            return "来源运行已不存在，无法复核授权，不展示缓存的评论原文"
        summary = run.get("summary") or {}
        if summary.get("auth_blocked"):
            return "来源授权已撤回，不展示缓存的评论原文"
        if summary.get("youtube_data_purged_at") or summary.get("youtube_data_expired"):
            return "来源快照已到期，接口原文已清理"
        try:
            source = self.wb.get_source(run.get("source_id"))
        except Exception:
            return "来源配置不可读，不展示缓存的评论原文"
        purpose = ((run.get("auth_check") or {}).get("purpose")) or comments.DEFAULT_PURPOSE
        if not wb_mod.check_source_authorization(source, purpose)["allowed"]:
            return "来源授权未通过，不展示缓存的评论原文"
        expires_at = analysis.get("expires_at") or ""
        if analysis["source_kind"] == KIND_YOUTUBE and expires_at and comments.is_expired(expires_at, now):
            return "来源快照已到期，接口原文已清理"
        return ""

    def for_display(self, analysis: dict, *, now: str | None = None) -> dict:
        """读取时屏蔽接口原文（不写库）：判定、人工补证、关联与标识照常保留。"""

        reason = self.text_access_reason(analysis, now=now)
        if not reason:
            return analysis
        masked = dict(analysis)
        signal = dict(masked["signal"])
        signal.update(text="", author_display="")
        masked.update(text="", author_display="", signal=signal, withheld=reason)
        return masked

    def list_visible(self, *, decision: str | None = None, run_id: str | None = None,
                     source_kind: str | None = None, now: str = None, include_archived: bool = False) -> list[dict]:
        """include_archived=False（默认）时不列「已有归档引用」的候选：它们不是待复核对象。"""

        now = now or utc_now_iso()
        rows = self.store.list_analyses(decision=decision, run_id=run_id, source_kind=source_kind)
        return [
            self.for_display(a, now=now) for a in rows
            if not self.is_hidden(a) and (include_archived or a["status"] in OPEN_STATUSES)
        ]

    def _get_checked(self, analysis_id: str) -> dict:
        analysis = self.store.get_analysis(str(analysis_id or ""))
        if analysis is None or self.is_hidden(analysis):
            raise AnalysisError("找不到候选，或纯回放模式（--replay）不展示真实来源的候选", kind="not_found")
        return analysis

    # ---------------------------------------------------------------- 批量提交与处理

    def submit(self, form: dict, *, by: str = "operator", fault=None, now: str | None = None):
        """提交一批命中视频，返回 (批次, 是否新建, 是否正由另一请求处理)。

        相同运行 + 相同勾选 + 相同预算对应同一个批次（request_key 唯一）：并发重复提交只建一条，
        后到者不重复处理；已结束的批次再次提交只按已读数据刷新分析，预算用完后不再请求接口。
        """

        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        run_id = _pick(form.get("run_id")).strip()
        if not run_id:
            raise AnalysisError("缺少运行标识，请从运行页进入", kind="invalid_params")
        targets = [decode_target(v) for v in (form.get("video") or [])]
        unique: list[tuple[str, str]] = []
        for item, vid in targets:
            pair = (item, vid.strip())
            if pair[1] and pair not in unique:
                unique.append(pair)
        if not unique:
            raise AnalysisError("请至少勾选一个命中视频", kind="invalid_params")
        if len(unique) > MAX_VIDEOS:
            raise AnalysisError(f"一次最多选择 {MAX_VIDEOS} 个视频（已选 {len(unique)} 个）", kind="invalid_params")
        raw_pages = _pick(form.get("pages")) or str(DEFAULT_PAGES)
        if not raw_pages.isdigit() or not 1 <= int(raw_pages) <= MAX_PAGES:
            raise AnalysisError(f"每视频分页预算须为 1–{MAX_PAGES} 页", kind="invalid_params")
        if getattr(self.wb, "replay_only", False):
            raise AnalysisError("纯回放模式（--replay）禁止提交真实 YouTube 评论批量分析", kind="replay_blocked")

        first_item, first_vid = unique[0]
        try:
            ctx = self.comments.resolve_context(
                run_id, first_item, first_vid, require_auth=True, allow_replay=False, allow_expired=False, now=now_iso,
            )
            checked_items = {first_item: ctx["item"]}
            for item, vid in unique:
                if item not in checked_items:
                    checked_items[item] = self.wb.get_run_item(run_id, item)["item"]
                comments._find_video(checked_items[item], vid)
        except comments.CommentError as exc:
            raise self._wrap(exc) from None
        except Exception as exc:
            raise self._wrap(exc) from None

        run = ctx["run"]
        request_key = hashlib.sha256(
            json.dumps([run_id, sorted(unique), int(raw_pages)], ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        batch_id = f"bat-{request_key[:12]}"
        targets = [{"item_key": item, "video_id": vid} for item, vid in unique]
        row = {
            "batch_id": batch_id, "request_key": request_key,
            "targets_json": json.dumps(targets, ensure_ascii=False), "run_id": run_id,
            "pages_budget": int(raw_pages), "data_class": self.data_class_for(run),
            "snapshot_id": ctx["snapshot_id"], "expires_at": ctx["expires_at"], "status": BATCH_RUNNING,
            "stop_reason": "", "summary_json": "{}", "created_at": now_iso, "updated_at": now_iso, "created_by": by,
        }
        batch, created = self.store.create_batch(row, targets)
        lock = self._batch_lock(batch_id)
        if not lock.acquire(blocking=False):
            return batch, created, True
        try:
            # 进程内拿不到锁却仍是「处理中」即上次处理中断：按已落盘的已读页数续跑，不超预算
            self._process(batch, fault=fault, now_iso=now_iso)
        finally:
            lock.release()
        return self.store.get_batch(batch_id), created, False

    def retry(self, batch_id: str, *, by: str = "operator", fault=None, now: str | None = None) -> dict:
        """只重试失败、跳过与未处理的视频：预算按已落盘的已读页数续算，不重复请求、不重复生成候选。"""

        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        if getattr(self.wb, "replay_only", False):
            raise AnalysisError("纯回放模式（--replay）禁止提交真实 YouTube 评论批量分析", kind="replay_blocked")
        batch = self.store.get_batch(str(batch_id or ""))
        if batch is None:
            raise AnalysisError("找不到该批次", kind="not_found")
        lock = self._batch_lock(batch["batch_id"])
        if not lock.acquire(blocking=False):
            raise AnalysisError("该批次正在处理中，请稍后刷新查看进度", kind="busy")
        try:
            self._process(
                batch, fault=fault, now_iso=now_iso, only=(VIDEO_FAILED, VIDEO_SKIPPED, VIDEO_PENDING),
            )
        finally:
            lock.release()
        return self.store.get_batch(batch["batch_id"])

    def _process(self, batch: dict, *, fault=None, now_iso: str, only=None) -> None:
        batch_id = batch["batch_id"]
        item_keys = {t["video_id"]: t["item_key"] for t in batch["targets"]}
        self.store.set_batch(batch_id, status=BATCH_RUNNING, summary=None, now=now_iso)
        stop_reason = ""
        try:
            for video in batch["videos"]:
                vid = video["video_id"]
                if only and video["status"] not in only:
                    continue
                if stop_reason:
                    self._save_video(batch, vid, {"status": VIDEO_SKIPPED, "error_message": stop_reason}, item_keys, now_iso)
                    continue
                try:
                    result = self._process_video(batch, vid, item_keys.get(vid, ""), now_iso=now_iso)
                except _StopBatch as exc:
                    result = {"status": VIDEO_FAILED, "error_kind": exc.kind, "error_message": exc.message}
                    stop_reason = f"前一视频{comments.STATUS_LABELS.get(exc.kind, '读取失败')}，其余视频未再请求接口"
                except (comments.CommentError, AnalysisError) as exc:
                    result = {"status": VIDEO_FAILED, "error_kind": exc.kind, "error_message": str(exc)}
                self._save_video(batch, vid, result, item_keys, now_iso)
                if fault is not None:
                    fault(batch_id, vid)
        except Exception as exc:  # noqa: BLE001 - 处理中断：落盘状态后原样抛出，重试时续跑
            self.store.set_batch(batch_id, status=BATCH_INTERRUPTED, stop_reason=str(exc)[:400], now=now_iso)
            raise
        counts = self._summarize(self.store.get_batch(batch_id)["videos"])
        open_count = counts["failed"] + counts["skipped"] + counts["pending"]
        status = BATCH_PARTIAL if open_count else BATCH_DONE
        self.store.set_batch(batch_id, status=status, stop_reason=stop_reason, summary=counts, now=now_iso)

    @staticmethod
    def _summarize(videos: list[dict]) -> dict:
        return {
            "videos": len(videos),
            "done": sum(1 for v in videos if v["status"] == VIDEO_DONE),
            "failed": sum(1 for v in videos if v["status"] == VIDEO_FAILED),
            "skipped": sum(1 for v in videos if v["status"] == VIDEO_SKIPPED),
            "pending": sum(1 for v in videos if v["status"] == VIDEO_PENDING),
            "requests": sum(int(v["requests"] or 0) for v in videos),
            "quota_units": sum(int(v["requests"] or 0) for v in videos) * REQUEST_UNITS,
            "analyzed": sum(int(v["analyzed"] or 0) for v in videos),
            "hits": sum(int(v["hits"] or 0) for v in videos),
            "archived": sum(int(v.get("archived") or 0) for v in videos),
            "errors": sum(int(v["errors"] or 0) for v in videos),
        }

    def _save_video(self, batch: dict, video_id: str, result: dict, item_keys: dict, now_iso: str) -> None:
        row = {c: result.get(c) for c in _VIDEO_COLUMNS}
        row.update(
            batch_id=batch["batch_id"], video_id=video_id, item_key=item_keys.get(video_id, ""),
            status=result.get("status", VIDEO_DONE), error_message=str(result.get("error_message") or "")[:400],
            error_kind=str(row.get("error_kind") or ""), processed_at=now_iso,
        )
        for key in ("requests", "cached_pages", "top_level_count", "reply_count", "truncated", "analyzed", "hits",
                    "archived", "errors"):
            row[key] = int(row.get(key) or 0)
        self.store.upsert_video(row)

    def _process_video(self, batch: dict, video_id: str, item_key: str, *, now_iso: str) -> dict:
        run_id = batch["run_id"]
        try:
            ctx = self.comments.resolve_context(
                run_id, item_key, video_id, require_auth=True, allow_replay=False, allow_expired=False, now=now_iso,
            )
        except comments.CommentError as exc:
            if exc.kind in _STOP_KINDS or isinstance(exc, comments.CommentExpiredError):
                raise _StopBatch(exc.kind, str(exc)) from None
            raise

        # 优先已读数据：已读页数达到预算，或已读到末尾，就不再请求接口
        budget = int(batch["pages_budget"])
        fetch = self.comments.store.get_fetch(run_id, item_key, video_id) or {}
        pages_before = int(fetch.get("pages_fetched") or 0)
        requests = 0
        fetch_error, fetch_error_kind = "", ""
        fetch_disabled = str(fetch.get("status") or "") == comments.STATUS_DISABLED
        if not fetch_disabled:
            while pages_before + requests < budget:
                if pages_before + requests == 0:
                    page_token = ""
                else:
                    page_token = str(fetch.get("next_page_token") or "")
                    if not page_token:
                        break  # 已读到末尾
                try:
                    res = self.comments.fetch_top_level_page(
                        run_id, item_key, video_id, page_token=page_token, trigger_kind="batch", now=now_iso,
                    )
                except comments.CommentError as exc:
                    if exc.kind in _STOP_KINDS or isinstance(exc, comments.CommentExpiredError):
                        raise _StopBatch(exc.kind, str(exc)) from None
                    fetch_error, fetch_error_kind = str(exc), exc.kind
                    break
                requests += 1
                fetch = dict(res["fetch"])

        top, rep = self.comments.store.count_comments(run_id, video_id)
        result = {
            "requests": requests, "cached_pages": pages_before, "top_level_count": top, "reply_count": rep,
            "truncated": int(fetch.get("truncated") or 0) if fetch else 0,
            "total_hint": fetch.get("total_results_hint") if fetch else None,
            "status": VIDEO_DONE,
        }
        if fetch_disabled:
            result.update(status=VIDEO_FAILED, error_kind="comments_disabled", error_message="该视频已关闭公开评论")
        elif fetch_error:
            result.update(status=VIDEO_FAILED, error_kind=fetch_error_kind or "fetch", error_message=fetch_error)
        if top:
            counts = self.analyze_cached(ctx, run_id, item_key, video_id, batch_id=batch["batch_id"], now_iso=now_iso)
            result.update(counts)
            if counts["errors"] and result["status"] == VIDEO_DONE:
                result.update(status=VIDEO_FAILED, error_kind="analysis", error_message=counts["error"])
        return result

    # ---------------------------------------------------------------- 识别与筛选

    def build_signal(self, ctx: dict, comment: dict, video_id: str, parent: dict | None = None) -> tuple[dict, str]:
        """评论 → (信号, 识别上下文)。上下文按识别模块约定只给标记：creator、parent=<被回复原文>。

        视频标题不属于约定的标记，不传给识别模块，也不写入候选。
        """

        video = ctx["video"]
        context = ", ".join(m for m in (
            "creator" if comment.get("is_creator_reply") else "",
            f"parent={str(parent.get('text_original') or '')[:300]}" if parent is not None else "",
        ) if m)
        cid = str(comment.get("comment_id") or "")
        signal = {
            "text": str(comment.get("text_original") or ""),
            "comment_id": cid,
            "video_id": video_id,
            "comment_url": comment.get("comment_url") or comments.comment_permalink(video_id, cid),
            "video_url": video.get("url") or f"https://www.youtube.com/watch?v={video_id}",
            "requester_kind": "creator" if comment.get("is_creator_reply") else "audience",
            "author_display": str(comment.get("author_display") or ""),
            "is_reply": bool(comment.get("is_reply")),
            "like_count": int(comment.get("like_count") or 0),
            "published_at": str(comment.get("published_at") or ""),
        }
        return signal, context

    def analyze_cached(self, ctx: dict, run_id: str, item_key: str, video_id: str, *, batch_id: str,
                       now_iso: str) -> dict:
        """对已读缓存的顶层评论与回复逐条识别、筛选并幂等写入候选；识别为 other 的只计数不入库。"""

        counts = {"analyzed": 0, "hits": 0, "archived": 0, "errors": 0, "error": ""}
        threads = self.comments.store.list_threads(run_id, video_id)
        intent, screen = intent_module(), screen_module()
        if intent is None or screen is None:
            counts["errors"] = sum(1 + len(t.get("replies") or []) for t in threads)
            counts["error"] = "识别或价值筛选模块未就绪，未生成候选"
            return counts
        for thread in threads:
            for comment, parent in [(thread, None), *[(r, thread) for r in thread.get("replies") or []]]:
                try:
                    signal, context = self.build_signal(ctx, comment, video_id, parent)
                    intent_result = validate_intent(intent.classify(signal["text"], context=context))
                    counts["analyzed"] += 1
                    if intent_result["kind"] == "other":
                        continue
                    signal["kind"] = intent_result["kind"]
                    signal["confidence"] = intent_result["confidence"]
                    existing = self.store.find_analysis(KIND_YOUTUBE, run_id, video_id, signal["comment_id"])
                    history = list((existing or {}).get("supplements") or [])
                    result = self._screen(signal, screen, history)
                    cited = self.store.archived_citation(video_id, signal["comment_id"])
                    row = {
                        "analysis_id": analysis_id_for(KIND_YOUTUBE, run_id, video_id, signal["comment_id"]),
                        "source_kind": KIND_YOUTUBE, "video_id": video_id, "comment_id": signal["comment_id"],
                        "run_id": run_id, "item_key": item_key,
                        "evidence_url": signal["comment_url"], "video_url": signal["video_url"],
                        "author_display": signal["author_display"], "text": signal["text"][:TEXT_EXCERPT_LIMIT],
                        "signal_json": json.dumps(signal, ensure_ascii=False),
                        "intent_json": json.dumps(intent_result, ensure_ascii=False),
                        "screen_json": json.dumps(result, ensure_ascii=False),
                        "supplements_json": json.dumps(history, ensure_ascii=False),
                        "decision": result["decision"],
                        "status": STATUS_ARCHIVED_CITED if cited else STATUS_CANDIDATE,
                        "demand_id": cited["demand_id"] if cited else None,
                        "citation_id": cited["citation_id"] if cited else None,
                        "data_class": self.data_class_for(ctx["run"]),
                        "snapshot_id": ctx["snapshot_id"], "expires_at": ctx["expires_at"],
                        "first_seen_batch": batch_id, "last_batch_id": batch_id,
                        "analyzed_at": now_iso, "updated_at": now_iso, "purged_at": "",
                    }
                    self.store.upsert_analysis(row)
                    # hits = 本视频的待复核候选（含重跑时已有的），已有归档引用的单列
                    counts["archived" if cited else "hits"] += 1
                except Exception as exc:  # noqa: BLE001 - 单条失败不拖垮整批，计数并留样
                    counts["errors"] += 1
                    counts["error"] = f"{type(exc).__name__}: {exc}"[:300]
        return counts

    @staticmethod
    def _screen(signal: dict, screen, history: list[dict]) -> dict:
        """按最新一次人工补证重算；没有补证就只凭信号本身。"""

        if not history:
            return screen.screen(signal)
        fields = {k: v for k, v in dict(history[-1]["fields"]).items() if v not in ("", None)}
        return screen.screen(signal, context={**fields, "text": signal.get("text") or ""})

    @staticmethod
    def screen_context(form: dict) -> dict:
        """人工补证表单 → screen 的 context：只收非空值；枚举字段取值须合规。"""

        context: dict = {}
        for key, label, allowed in SUPPLEMENT_CHOICES:
            value = _pick(form.get(key)).strip()
            if value and value not in {a[0] for a in allowed}:
                raise AnalysisError(f"{label}取值不合规", kind="invalid_params")
            context[key] = value
        for key, label, limit in SUPPLEMENT_FIELDS:
            value = _pick(form.get(key)).strip()
            if len(value) > limit:
                raise AnalysisError(f"{label}不能超过 {limit} 字符", kind="invalid_params")
            context[key] = value
        if _pick(form.get(COMMISSION_FIELD)) in ("1", "on", "true"):
            context[COMMISSION_FIELD] = True
        return {k: v for k, v in context.items() if v not in ("", None)}

    @staticmethod
    def _validate_screen(result) -> dict:
        if not isinstance(result, dict) or result.get("decision") not in ("review", "hold", "exclude"):
            raise AnalysisError("价值筛选模块返回的 decision 不合规")
        return result

    def _rescreen(self, analysis: dict, form: dict, *, by: str, now_iso: str) -> dict:
        if analysis["status"] == STATUS_ARCHIVED_CITED:
            raise AnalysisError("该评论已有归档引用：保留当时的归档决定，不再补证重算或新建引用", kind="archived")
        screen = screen_module()
        if screen is None:
            raise AnalysisError("价值筛选模块未就绪，不能重算", kind="module_missing")
        # 补证累积：后一次只补一部分时，沿用之前已填的字段
        fields = {**dict((analysis["supplements"][-1] if analysis["supplements"] else {}).get("fields") or {}),
                  **self.screen_context(form)}
        signal = dict(analysis["signal"])
        result = self._validate_screen(screen.screen(signal, context={**fields, "text": signal.get("text") or ""}))
        history = [*analysis["supplements"], {
            "at": now_iso, "by": by, "fields": fields, "decision": result["decision"],
            "reason": result.get("reason", ""), "version": result.get("version", ""),
        }]
        return self.store.update_analysis(
            analysis["analysis_id"], now=now_iso, decision=result["decision"],
            screen_json=json.dumps(result, ensure_ascii=False),
            supplements_json=json.dumps(history, ensure_ascii=False),
        )

    def rescreen(self, analysis_id: str, form: dict, *, by: str = "operator", now: str | None = None) -> dict:
        """人工补证后重算：判定可来回变化，每次补证与结论都留痕（A3）。"""

        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        return self._rescreen(self._get_checked(analysis_id), form, by=by, now_iso=now_iso)

    # ---------------------------------------------------------------- 关联既有单条需求

    def linkable_demands(self, analysis: dict) -> list[dict]:
        """本运行、同一候选、同一视频下可关联的既有需求；已归档的不列出（禁止借关联复活归档）。"""

        if analysis["source_kind"] != KIND_YOUTUBE:
            return []
        return [
            d for d in self.demands.list()
            if self._same_source(analysis, d) and d["status"] != demand_mod.STATUS_ARCHIVED
        ]

    @staticmethod
    def _same_source(analysis: dict, demand: dict) -> bool:
        """候选与需求须同一次运行、同一候选与视频、同一数据性质：真实与模拟不互相挂引用。"""

        return (demand["run_id"] == analysis["run_id"] and demand["item_key"] == analysis["item_key"]
                and demand["video_id"] == analysis["video_id"]
                and demand["data_class"] == analysis["data_class"])

    def link(self, analysis_id: str, demand_id: str, *, note: str = "", by: str = "operator",
             now: str | None = None) -> tuple[dict, bool]:
        """把候选评论作为引用挂入既有单条需求（幂等）。不建需求、不建任务、不记确认、不改需求状态。"""

        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        analysis = self._get_checked(analysis_id)
        if analysis["source_kind"] != KIND_YOUTUBE:
            raise AnalysisError("论坛帖子没有可关联的单条需求", kind="invalid_params")
        demand_id = str(demand_id or "").strip()
        note = str(note or "").strip()
        if not demand_id:
            raise AnalysisError("请选择要关联的既有需求", kind="invalid_params")
        if len(note) > 500:
            raise AnalysisError("引用说明不能超过 500 字符", kind="invalid_params")
        try:
            demand = self.demands.get(demand_id)
        except demand_mod.DemandError as exc:
            raise AnalysisError(str(exc), kind="demand_not_found") from None
        if demand["status"] == demand_mod.STATUS_ARCHIVED:
            raise AnalysisError(
                "该需求已归档：不能借关联引用复活归档需求。如需继续跟进，请先在需求页填写原因恢复为待核实",
                kind="archived",
            )
        if demand["run_id"] != analysis["run_id"]:
            raise AnalysisError("该需求属于另一次运行：跨运行关联会混用来源，请在该需求所属运行重新分析", kind="demand_mismatch")
        if (demand["video_id"], demand["item_key"]) != (analysis["video_id"], analysis["item_key"]):
            raise AnalysisError("该需求不属于当前视频，禁止跨视频关联", kind="demand_mismatch")
        if demand["data_class"] != analysis["data_class"]:
            raise AnalysisError(
                f"数据性质不同（候选 {analysis['data_class']}，需求 {demand['data_class']}）：真实与模拟不互相挂引用",
                kind="demand_mismatch",
            )
        if analysis["status"] == STATUS_ARCHIVED_CITED or self.store.archived_citation(
            analysis["video_id"], analysis["comment_id"]
        ):
            raise AnalysisError(
                "该评论已有归档引用：保留当时的归档决定，不再新建引用；如需继续请先在需求页填写原因恢复",
                kind="archived",
            )
        if analysis["status"] == STATUS_LINKED and analysis["demand_id"] == demand_id and analysis.get("citation_id"):
            return analysis, False  # 幂等：已关联同一需求，不重复写引用
        reason = self.text_access_reason(analysis, now=now_iso)
        if reason:
            raise AnalysisError(f"不能关联：{reason}", kind="unauthorized")
        try:
            ctx = self.comments.resolve_context(
                analysis["run_id"], analysis["item_key"], analysis["video_id"],
                require_auth=True, allow_replay=False, allow_expired=False, now=now_iso,
            )
        except comments.CommentError as exc:
            raise self._wrap(exc) from None
        comment = self.comments.store.get_comment(analysis["run_id"], analysis["video_id"], analysis["comment_id"])
        if comment is None:
            raise AnalysisError("该评论已不在已读记录中，无法关联", kind="comment_not_found")
        try:
            citation, created = self.comments.cite_comment(
                demand["run_id"], demand["item_key"], analysis["video_id"], analysis["comment_id"], demand_id,
                note=note, by=by, now=now_iso,
            )
        except comments.CommentError as exc:
            raise self._wrap(exc) from None
        saved = self.store.update_analysis(
            analysis["analysis_id"], now=now_iso, status=STATUS_LINKED, demand_id=demand_id,
            citation_id=citation["citation_id"],
        )
        return saved, created

    def new_demand_prefill(self, analysis_id: str, run_id: str, item_key: str, video_id: str, *,
                           now: str | None = None) -> dict:
        """补证达到「优先复核」后，为既有新建需求页准备预填表单；不建需求，需求由运营在那页确认提交。"""

        now = now or utc_now_iso()
        analysis = self._get_checked(analysis_id)
        if analysis["source_kind"] != KIND_YOUTUBE:
            raise AnalysisError("论坛帖子不走单条需求新建页", kind="invalid_params")
        if (analysis["run_id"], analysis["item_key"], analysis["video_id"]) != (run_id, item_key, video_id):
            raise AnalysisError("该候选不属于当前运行的这条视频", kind="demand_mismatch")
        if analysis["status"] == STATUS_ARCHIVED_CITED:
            raise AnalysisError("该评论已有归档引用，不再新建需求引用", kind="archived")
        if analysis["decision"] != "review":
            raise AnalysisError(
                "须先人工补证并重算为「优先复核」，才能进入新建需求页：付款方、可交付物和收益依据齐备",
                kind="not_review",
            )
        reason = self.text_access_reason(analysis, now=now)
        if reason:
            raise AnalysisError(f"不能进入新建需求页：{reason}", kind="unauthorized")
        fields = dict((analysis["supplements"][-1] if analysis["supplements"] else {}).get("fields") or {})
        kind = (analysis["intent"] or {}).get("kind") or ""
        published = str((analysis["signal"] or {}).get("published_at") or "")
        return {
            "analysis_id": analysis["analysis_id"], "run_id": run_id, "item_key": item_key, "video_id": video_id,
            "title": f"{INTENT_KIND_LABELS.get(kind, kind)}·{analysis['comment_id']}"[:120],
            "need_text": (analysis["text"] or "待核实")[:2000],
            "payer": str(fields.get("payer") or "待核实")[:300],
            "deliverable": str(fields.get("deliverable") or "待核实")[:500],
            "existing_supply": str(fields.get("existing_supply") or "待核实")[:2000],
            "our_value": str(fields.get("our_value") or "待核实")[:2000],
            "reason": (f"来自批量分析候选 {analysis['analysis_id']}（识别 {INTENT_KIND_LABELS.get(kind, kind)}）；"
                       + str((analysis["screen"] or {}).get("reason") or ""))[:2000],
            "signal_type": "diy" if kind == "diy" else "purchase_request",
            "signal_count": "1",
            "signal_observed_at": published[:10] if len(published) >= 10 and published[4] == "-" else now[:10],
        }

    # ---------------------------------------------------------------- 论坛条目分析卡

    def forum_source(self, run_id: str, item_key: str) -> tuple[dict, dict]:
        """核对论坛运行、现行来源授权，并取出当批成员里的这一条帖子正文。"""

        from . import forum, forum_workbench

        run_id, item_key = str(run_id or "").strip(), str(item_key or "").strip()
        if not run_id or not item_key:
            raise AnalysisError("缺少运行或条目标识，请从论坛运行页进入", kind="invalid_params")
        try:
            run = self.wb.get_run(run_id)
        except Exception as exc:
            raise AnalysisError(f"无法核对来源运行：{exc}", kind="source_not_found") from None
        if run.get("connector") != forum_workbench.CONNECTOR:
            raise AnalysisError("论坛分析卡仅支持论坛条目", kind="unsupported_connector")
        if run.get("status") != "succeeded":
            raise AnalysisError(f"运行 {run_id} 状态为 {run.get('status')}，只有已完成的运行可分析", kind="run_not_succeeded")
        try:
            source = self.wb.get_source(run.get("source_id"))
        except Exception as exc:
            raise AnalysisError(f"来源配置不可读：{exc}", kind="unauthorized") from None
        purpose = ((run.get("auth_check") or {}).get("purpose")) or forum_workbench.FORUM_PURPOSE
        check = wb_mod.check_source_authorization(source, purpose)
        if not check["allowed"]:
            raise AnalysisError(f"来源授权未通过（{check['status']}）：{check['reason']}", kind="unauthorized")
        state = forum.ForumState(Path(run["pool_db_path"]))
        try:
            members = forum.batch_members(state, run_id)
        finally:
            state.close()
        member = next((m for m in members if f"{m['site']}:{m['post_id']}" == item_key and m.get("matched")), None)
        if member is None:
            raise AnalysisError(f"运行 {run_id} 的当批命中条目中没有 {item_key}", kind="source_not_found")
        return run, member

    def forum_signal(self, member: dict) -> dict:
        text = "\n\n".join(p for p in (str(member.get("title") or ""), str(member.get("body") or "")) if p)
        return {
            "text": text,
            "comment_id": f"{member['site']}:{member['post_id']}",
            "comment_url": str(member.get("link") or ""),
            "requester": str(member.get("author_name") or ""),
            "author_display": str(member.get("author_name") or ""),
        }

    def analyze_forum(self, run_id: str, item_key: str, *, now: str | None = None) -> dict:
        """论坛条目的同一张分析卡：读取时只计算不写库；已有人工补证时按最新补证重算。"""

        run, member = self.forum_source(run_id, item_key)
        signal = self.forum_signal(member)
        analysis_id = analysis_id_for(KIND_FORUM, run["run_id"], "", signal["comment_id"])
        stored = self.store.get_analysis(analysis_id)
        if stored is not None and self.is_hidden(stored):
            raise AnalysisError("纯回放模式（--replay）不展示真实来源的候选", kind="replay_blocked")
        history = list((stored or {}).get("supplements") or [])
        intent, screen = intent_module(), screen_module()
        view = {
            "run": run, "member": member, "signal": signal, "analysis_id": analysis_id,
            "stored": stored, "history": history, "data_class": self.data_class_for(run),
            "intent": None, "screen": None, "module_missing": intent is None or screen is None,
        }
        if not view["module_missing"]:
            view["intent"] = validate_intent(intent.classify(signal["text"]))
            view["screen"] = self._validate_screen(
                self._screen({**signal, "kind": view["intent"]["kind"], "confidence": view["intent"]["confidence"]},
                             screen, history)
            )
        return view

    def rescreen_forum(self, run_id: str, item_key: str, form: dict, *, by: str = "operator",
                       now: str | None = None) -> dict:
        """论坛条目补证后重算并落库（同一候选表，来源类型 forum_post）。"""

        now_iso = now or utc_now_iso()
        view = self.analyze_forum(run_id, item_key, now=now_iso)
        if view["module_missing"]:
            raise AnalysisError("识别或价值筛选模块未就绪，不能重算", kind="module_missing")
        run, signal = view["run"], view["signal"]
        screen = screen_module()
        fields = {**dict((view["history"][-1] if view["history"] else {}).get("fields") or {}),
                  **self.screen_context(form)}
        # 与页面读取时同一口径：信号带上识别类别和把握，否则价值筛选会报“识别类别”缺口而落库 hold。
        full_signal = {**signal, "kind": view["intent"]["kind"], "confidence": view["intent"]["confidence"]}
        result = self._validate_screen(screen.screen(full_signal, context={**fields, "text": signal["text"]}))
        history = [*view["history"], {
            "at": now_iso, "by": by, "fields": fields, "decision": result["decision"],
            "reason": result.get("reason", ""), "version": result.get("version", ""),
        }]
        stored = view["stored"]
        self.store.upsert_analysis({
            "analysis_id": view["analysis_id"],
            "source_kind": KIND_FORUM, "video_id": "", "comment_id": signal["comment_id"],
            "run_id": run["run_id"], "item_key": item_key,
            "evidence_url": signal["comment_url"], "video_url": "",
            "author_display": signal["author_display"], "text": signal["text"][:TEXT_EXCERPT_LIMIT],
            "signal_json": json.dumps(full_signal, ensure_ascii=False),
            "intent_json": json.dumps(view["intent"], ensure_ascii=False),
            "screen_json": json.dumps(result, ensure_ascii=False),
            "supplements_json": json.dumps(history, ensure_ascii=False),
            "decision": result["decision"], "status": STATUS_CANDIDATE,
            "demand_id": None, "citation_id": None,
            "data_class": view["data_class"], "snapshot_id": "", "expires_at": "",
            "first_seen_batch": "", "last_batch_id": "",
            "analyzed_at": now_iso, "updated_at": now_iso, "purged_at": "",
        })
        return self._get_checked(view["analysis_id"])

    # ---------------------------------------------------------------- 到期清理

    def purge_expired(self, *, now: str | None = None) -> dict:
        """来源快照到期或已被清理的 YouTube 候选：真实清空本表里的接口原文（判定、补证与标识保留）。"""

        now_iso = now or utc_now_iso()
        run_cache: dict[str, bool] = {}
        purged = 0
        for analysis in self.store.list_analyses(source_kind=KIND_YOUTUBE):
            if analysis.get("purged_at"):
                continue
            run_id = analysis["run_id"]
            if run_id not in run_cache:
                run = self._safe_run(run_id)
                run_cache[run_id] = bool(
                    comments.is_expired(analysis.get("expires_at") or "", now_iso)
                    or (run is not None and self.comments._run_is_expired(
                        run, (run.get("summary") or {}).get("expires_at") or "", now_iso,
                    ))
                )
            if run_cache[run_id]:
                self.store.purge_analysis(analysis["analysis_id"], now_iso)
                purged += 1
        return {"purged_analyses": purged, "checked": now_iso}
