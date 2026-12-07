"""路径 B P1 · YouTube 公开评论取证：分页读取、展开回复、挂载到单条需求与到期清理。

安全与合规边界：
- 仅向官方 https://www.googleapis.com/youtube/v3/commentThreads 与 /comments 发起只读 HTTPS GET，
  禁用所有 HTTP 重定向，API key 仅通过 X-Goog-Api-Key 请求头发送且绝不写入 URL/日志/DB/页面。
- 严格校验来源运行、频道、命中视频、快照有效期、非回放模式与现行来源授权；
  授权撤回或 --replay 模式下绝不发起真实网络请求。
- 公开评论仅作为受众信号证据，不构成买家确认。
- 按快照 expires_at 到期实际清理 SQLite 中的 YouTube API 评论数据。
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import urllib.error
import urllib.parse
import urllib.request

from . import config as cfg_mod
from . import workbench as wb_mod
from . import youtube_discovery as yt

ALLOWED_ENDPOINTS = ("commentThreads", "comments")
ALLOWED_ORDERS = ("relevance", "time")
DEFAULT_MAX_RESULTS = 20
MAX_RESULTS_LIMIT = 100
DEFAULT_PURPOSE = "creator_public_discovery"

STATUS_IDLE = "idle"
STATUS_OK = "ok"
STATUS_EMPTY = "empty"
STATUS_DISABLED = "disabled"
STATUS_UNAUTHORIZED = "unauthorized"
STATUS_QUOTA = "quota_exceeded"
STATUS_RATE_LIMITED = "rate_limited"
STATUS_ERROR = "error"
STATUS_PURGED = "purged"

STATUS_LABELS = {
    STATUS_IDLE: "尚未读取",
    STATUS_OK: "已读取",
    STATUS_EMPTY: "零评论",
    STATUS_DISABLED: "视频已关闭评论",
    STATUS_UNAUTHORIZED: "未授权 / 权限不足",
    STATUS_QUOTA: "API 配额已耗尽",
    STATUS_RATE_LIMITED: "请求触发限频",
    STATUS_ERROR: "读取失败",
    STATUS_PURGED: "快照已到期并清理 API 数据",
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pathb_comment_fetches (
    run_id              TEXT NOT NULL,
    item_key            TEXT NOT NULL,
    video_id            TEXT NOT NULL,
    creator_channel_id  TEXT NOT NULL,
    snapshot_id         TEXT NOT NULL,
    expires_at          TEXT NOT NULL,
    status              TEXT NOT NULL,
    pages_fetched       INTEGER NOT NULL DEFAULT 0,
    top_level_count     INTEGER NOT NULL DEFAULT 0,
    reply_count         INTEGER NOT NULL DEFAULT 0,
    total_results_hint  INTEGER,
    next_page_token     TEXT NOT NULL DEFAULT '',
    truncated           INTEGER NOT NULL DEFAULT 0,
    order_by            TEXT NOT NULL DEFAULT 'relevance',
    last_fetched_at     TEXT NOT NULL DEFAULT '',
    purged_at           TEXT NOT NULL DEFAULT '',
    error_kind          TEXT NOT NULL DEFAULT '',
    error_message       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, item_key, video_id)
);

CREATE TABLE IF NOT EXISTS pathb_comment_items (
    run_id                  TEXT NOT NULL,
    item_key                TEXT NOT NULL,
    video_id                TEXT NOT NULL,
    comment_id              TEXT NOT NULL,
    parent_id               TEXT NOT NULL DEFAULT '',
    is_reply                INTEGER NOT NULL DEFAULT 0,
    is_creator_reply        INTEGER NOT NULL DEFAULT 0,
    author_display          TEXT NOT NULL DEFAULT '',
    author_channel_id       TEXT NOT NULL DEFAULT '',
    text_original           TEXT NOT NULL DEFAULT '',
    like_count              INTEGER NOT NULL DEFAULT 0,
    reply_count_hint        INTEGER NOT NULL DEFAULT 0,
    replies_next_page_token TEXT NOT NULL DEFAULT '',
    replies_fetched_count   INTEGER NOT NULL DEFAULT 0,
    published_at            TEXT NOT NULL DEFAULT '',
    updated_at              TEXT NOT NULL DEFAULT '',
    comment_url             TEXT NOT NULL DEFAULT '',
    fetched_at              TEXT NOT NULL,
    expires_at              TEXT NOT NULL,
    PRIMARY KEY (run_id, video_id, comment_id)
);
CREATE INDEX IF NOT EXISTS idx_pathb_comment_items_video
    ON pathb_comment_items (run_id, video_id, is_reply, parent_id, published_at);

CREATE TABLE IF NOT EXISTS pathb_comment_citations (
    citation_id       TEXT PRIMARY KEY,
    demand_id         TEXT NOT NULL,
    run_id            TEXT NOT NULL,
    item_key          TEXT NOT NULL,
    video_id          TEXT NOT NULL,
    comment_id        TEXT NOT NULL,
    parent_id         TEXT NOT NULL DEFAULT '',
    is_reply          INTEGER NOT NULL DEFAULT 0,
    is_creator_reply  INTEGER NOT NULL DEFAULT 0,
    author_display    TEXT NOT NULL DEFAULT '',
    text_excerpt      TEXT NOT NULL DEFAULT '',
    comment_url       TEXT NOT NULL DEFAULT '',
    published_at      TEXT NOT NULL DEFAULT '',
    note              TEXT NOT NULL DEFAULT '',
    snapshot_id       TEXT NOT NULL DEFAULT '',
    expires_at        TEXT NOT NULL DEFAULT '',
    cited_at          TEXT NOT NULL,
    cited_by          TEXT NOT NULL DEFAULT 'operator',
    purged_at         TEXT NOT NULL DEFAULT '',
    UNIQUE (demand_id, comment_id)
);
CREATE INDEX IF NOT EXISTS idx_pathb_comment_citations_demand
    ON pathb_comment_citations (demand_id, cited_at DESC);
"""


class CommentError(Exception):
    """评论取证业务错误基类。"""

    def __init__(self, message: str, *, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


class CommentAuthError(CommentError):
    """来源授权未通过或处于纯回放模式。"""

    def __init__(self, message: str, *, kind: str = "unauthorized"):
        super().__init__(message, kind=kind)


class CommentExpiredError(CommentError):
    """来源快照已到期或已清理。"""

    def __init__(self, message: str):
        super().__init__(message, kind="expired")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime | None:
    raw = str(ts or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def is_expired(expires_at: str, now: str | None = None) -> bool:
    exp_dt = _parse_iso(expires_at)
    if exp_dt is None:
        return False
    now_dt = _parse_iso(now or utc_now_iso()) or datetime.now(timezone.utc)
    return exp_dt <= now_dt


def comment_permalink(video_id: str, comment_id: str) -> str:
    return f"https://www.youtube.com/watch?v={urllib.parse.quote(video_id, safe='')}&lc={urllib.parse.quote(comment_id, safe='')}"


def _extract_channel_id(item: dict) -> str:
    for candidate in (
        item.get("channel_id"),
        (item.get("raw") or {}).get("channel_id") if isinstance(item.get("raw"), dict) else None,
        item.get("creator_key"),
        item.get("item_key"),
    ):
        val = str(candidate or "").strip()
        # 来源键形如 youtube:UC…（旧写法 yt:UC…）：先去掉来源前缀再校验频道 ID
        val = val.rsplit(":", 1)[-1] if ":" in val else val
        if val.startswith("UC") and len(val) >= 12:
            return val
    return ""


def _creator_reply_flag(comment: dict, creator_channel_id: str) -> int:
    """只按 author_channel_id 与真实来源频道 ID 比对，从不按昵称认定。"""

    return 1 if (creator_channel_id and comment.get("author_channel_id") == creator_channel_id) else 0


def _creator_channel_id_of_fetch(conn, run_id: str, video_id: str) -> str:
    """读取记录里的博主频道 ID；旧缓存该列为空时回退到 item_key。"""

    row = conn.execute(
        "SELECT creator_channel_id, item_key FROM pathb_comment_fetches WHERE run_id = ? AND video_id = ?",
        (run_id, video_id),
    ).fetchone()
    if row is None:
        return ""
    return _extract_channel_id({"channel_id": row["creator_channel_id"], "item_key": row["item_key"]})


def _with_creator_reply_flag(row: dict, creator_channel_id: str) -> dict:
    """旧缓存写入时博主频道 ID 解析失败、标记全为 0：读取时按真实频道 ID 重算，不改库。"""

    out = dict(row)
    out["is_creator_reply"] = _creator_reply_flag(out, creator_channel_id)
    return out


def _find_video(item: dict, video_id: str) -> dict:
    for video in item.get("matched_videos") or []:
        if str(video.get("video_id") or "").strip() == video_id:
            return video
    raise CommentError(f"候选 {item.get('item_key')} 的命中视频中不包含 {video_id}", kind="video_mismatch")


def _classify_http_error(code: int, err_body: str, fallback_reason: str, api_key: str) -> tuple[str, str]:
    reason_code = ""
    message = ""
    try:
        parsed = json.loads(err_body)
        err_obj = parsed.get("error") or {}
        message = str(err_obj.get("message") or "")
        errors = err_obj.get("errors") or []
        if errors and isinstance(errors, list) and isinstance(errors[0], dict):
            reason_code = str(errors[0].get("reason") or "")
    except Exception:
        message = err_body[:200]
    safe_msg = yt._sanitize_error_text(message or fallback_reason, api_key)
    safe_reason = yt._sanitize_error_text(reason_code, api_key)
    detail = f"{safe_reason}: {safe_msg}" if safe_reason and safe_msg else (safe_reason or safe_msg or f"HTTP {code}")

    if reason_code == "commentsDisabled":
        return "comments_disabled", f"该视频已关闭公开评论（{detail}）"
    if reason_code in ("quotaExceeded", "dailyLimitExceeded"):
        return "quota_exceeded", f"YouTube API 配额已耗尽（{detail}）"
    if code == 429 or reason_code in ("rateLimitExceeded", "userRateLimitExceeded"):
        return "rate_limited", f"YouTube API 请求触发限频（{detail}）"
    if code in (401, 403) or reason_code in ("forbidden", "keyInvalid", "accessNotConfigured", "insufficientPermissions"):
        return "unauthorized", f"YouTube API 拒绝访问或未授权（{detail}）"
    if code == 404 or reason_code in ("videoNotFound", "commentNotFound"):
        return "not_found", f"目标视频或评论不存在（{detail}）"
    return "http_error", f"YouTube API 请求失败（HTTP {code}）：{detail}"


def _http_get_comment_json(
    endpoint: str,
    params: dict,
    api_key: str,
    *,
    opener=None,
    timeout: float = 20.0,
    before_request=None,
) -> dict:
    if endpoint not in ALLOWED_ENDPOINTS:
        raise yt.YouTubeFetchError(f"不允许的 YouTube 评论 API 端点：{endpoint}", kind="invalid_endpoint")
    url = f"{yt.OFFICIAL_BASE_URL}/{endpoint}?{urllib.parse.urlencode(params)}"
    if not url.startswith(f"{yt.OFFICIAL_BASE_URL}/"):
        raise yt.YouTubeFetchError("仅允许请求官方 YouTube Data API v3 HTTPS 端点", kind="invalid_endpoint")
    if before_request is not None:
        before_request(endpoint, url)

    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            "X-Goog-Api-Key": api_key,
            "User-Agent": "PigsyScout/1.0 (+internal-workbench)",
        },
    )
    active_opener = opener if opener is not None else urllib.request.build_opener(yt._NoRedirectHandler())
    try:
        with active_opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            body = resp.read().decode("utf-8", errors="replace")
    except yt.YouTubeFetchError:
        raise
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            err_body = ""
        finally:
            try:
                exc.close()
            except Exception:
                pass
        kind, msg = _classify_http_error(exc.code, err_body, str(exc.reason or ""), api_key)
        raise yt.YouTubeFetchError(msg, kind=kind, status_code=exc.code) from None
    except urllib.error.URLError as exc:
        raise yt.YouTubeFetchError(
            f"YouTube 评论网络请求失败：{yt._sanitize_error_text(str(exc.reason), api_key)}",
            kind="network",
        ) from None
    except TimeoutError:
        raise yt.YouTubeFetchError("YouTube 评论 API 请求超时，请稍后重试", kind="timeout") from None
    except OSError as exc:
        raise yt.YouTubeFetchError(
            f"YouTube 评论网络连接异常：{yt._sanitize_error_text(str(exc), api_key)}",
            kind="network",
        ) from None

    if status != 200:
        raise yt.YouTubeFetchError(f"YouTube API 返回非 200 状态：HTTP {status}", kind="http_error", status_code=status)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise yt.YouTubeFetchError("YouTube 评论 API 返回内容不是合法 JSON", kind="parse_error", status_code=status) from None
    if not isinstance(data, dict):
        raise yt.YouTubeFetchError("YouTube 评论 API 返回结构异常", kind="parse_error", status_code=status)
    return data


def _parse_comment_snippet(
    comment_obj: dict,
    *,
    video_id: str,
    creator_channel_id: str,
    parent_id: str = "",
    is_reply: bool = False,
    reply_count_hint: int = 0,
) -> dict | None:
    cid = str(comment_obj.get("id") or "").strip()
    snippet = comment_obj.get("snippet") or {}
    if not cid or not isinstance(snippet, dict):
        return None
    author_ch = str((snippet.get("authorChannelId") or {}).get("value") or "").strip()
    text = str(snippet.get("textOriginal") or snippet.get("textDisplay") or "").strip()
    return {
        "comment_id": cid,
        "parent_id": parent_id or str(snippet.get("parentId") or "").strip(),
        "is_reply": 1 if is_reply else 0,
        "is_creator_reply": 1 if (creator_channel_id and author_ch == creator_channel_id) else 0,
        "author_display": str(snippet.get("authorDisplayName") or "").strip() or "匿名用户",
        "author_channel_id": author_ch,
        "text_original": text,
        "like_count": int(snippet.get("likeCount") or 0),
        "reply_count_hint": int(reply_count_hint or 0),
        "published_at": str(snippet.get("publishedAt") or "").strip(),
        "updated_at": str(snippet.get("updatedAt") or snippet.get("publishedAt") or "").strip(),
        "comment_url": comment_permalink(video_id, cid),
    }


class PathBCommentStore:
    """评论取证 SQLite 存储（与 workbench.sqlite 同库，独立表，短连接）。"""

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

    def get_fetch(self, run_id: str, item_key: str, video_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM pathb_comment_fetches WHERE run_id = ? AND item_key = ? AND video_id = ?",
                (run_id, item_key, video_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def upsert_fetch(self, data: dict) -> dict:
        cols = [
            "run_id", "item_key", "video_id", "creator_channel_id", "snapshot_id", "expires_at",
            "status", "pages_fetched", "top_level_count", "reply_count", "total_results_hint",
            "next_page_token", "truncated", "order_by", "last_fetched_at", "purged_at",
            "error_kind", "error_message",
        ]
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols[3:])
        with self._conn() as conn:
            conn.execute(
                f"INSERT INTO pathb_comment_fetches ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                f"ON CONFLICT(run_id, item_key, video_id) DO UPDATE SET {updates}",
                [data[c] for c in cols],
            )
        return self.get_fetch(data["run_id"], data["item_key"], data["video_id"])

    def upsert_comments(self, run_id: str, item_key: str, video_id: str, items: list[dict], *, fetched_at: str, expires_at: str) -> int:
        if not items:
            return 0
        sql = """
        INSERT INTO pathb_comment_items (
            run_id, item_key, video_id, comment_id, parent_id, is_reply, is_creator_reply,
            author_display, author_channel_id, text_original, like_count, reply_count_hint,
            replies_next_page_token, replies_fetched_count, published_at, updated_at,
            comment_url, fetched_at, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(run_id, video_id, comment_id) DO UPDATE SET
            is_creator_reply = excluded.is_creator_reply,
            author_display = excluded.author_display,
            author_channel_id = excluded.author_channel_id,
            text_original = excluded.text_original,
            like_count = excluded.like_count,
            reply_count_hint = MAX(pathb_comment_items.reply_count_hint, excluded.reply_count_hint),
            updated_at = excluded.updated_at,
            fetched_at = excluded.fetched_at,
            expires_at = excluded.expires_at
        """
        with self._conn() as conn:
            for item in items:
                conn.execute(
                    sql,
                    (
                        run_id, item_key, video_id, item["comment_id"], item.get("parent_id", ""),
                        int(item.get("is_reply", 0)), int(item.get("is_creator_reply", 0)),
                        item.get("author_display", ""), item.get("author_channel_id", ""),
                        item.get("text_original", ""), int(item.get("like_count", 0)),
                        int(item.get("reply_count_hint", 0)), item.get("replies_next_page_token", ""),
                        int(item.get("replies_fetched_count", 0)), item.get("published_at", ""),
                        item.get("updated_at", ""), item.get("comment_url", ""), fetched_at, expires_at,
                    ),
                )
        return len(items)

    def update_parent_reply_state(self, run_id: str, video_id: str, parent_id: str, *, next_page_token: str) -> None:
        with self._conn() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM pathb_comment_items WHERE run_id = ? AND video_id = ? AND is_reply = 1 AND parent_id = ?",
                (run_id, video_id, parent_id),
            ).fetchone()[0]
            conn.execute(
                "UPDATE pathb_comment_items SET replies_next_page_token = ?, replies_fetched_count = ? "
                "WHERE run_id = ? AND video_id = ? AND comment_id = ?",
                (next_page_token, int(cnt), run_id, video_id, parent_id),
            )

    def count_comments(self, run_id: str, video_id: str) -> tuple[int, int]:
        with self._conn() as conn:
            top = conn.execute(
                "SELECT COUNT(*) FROM pathb_comment_items WHERE run_id = ? AND video_id = ? AND is_reply = 0",
                (run_id, video_id),
            ).fetchone()[0]
            rep = conn.execute(
                "SELECT COUNT(*) FROM pathb_comment_items WHERE run_id = ? AND video_id = ? AND is_reply = 1",
                (run_id, video_id),
            ).fetchone()[0]
        return int(top), int(rep)

    def get_comment(self, run_id: str, video_id: str, comment_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM pathb_comment_items WHERE run_id = ? AND video_id = ? AND comment_id = ?",
                (run_id, video_id, comment_id),
            ).fetchone()
            creator = _creator_channel_id_of_fetch(conn, run_id, video_id)
        return _with_creator_reply_flag(dict(row), creator) if row is not None else None

    def list_threads(self, run_id: str, video_id: str) -> list[dict]:
        with self._conn() as conn:
            creator = _creator_channel_id_of_fetch(conn, run_id, video_id)
            top_rows = conn.execute(
                "SELECT * FROM pathb_comment_items WHERE run_id = ? AND video_id = ? AND is_reply = 0 "
                "ORDER BY like_count DESC, published_at DESC, comment_id ASC",
                (run_id, video_id),
            ).fetchall()
            reply_rows = conn.execute(
                "SELECT * FROM pathb_comment_items WHERE run_id = ? AND video_id = ? AND is_reply = 1 "
                "ORDER BY published_at ASC, comment_id ASC",
                (run_id, video_id),
            ).fetchall()
        by_parent: dict[str, list[dict]] = {}
        for r in reply_rows:
            d = _with_creator_reply_flag(dict(r), creator)
            by_parent.setdefault(d["parent_id"], []).append(d)
        threads = []
        for r in top_rows:
            d = _with_creator_reply_flag(dict(r), creator)
            d["replies"] = by_parent.get(d["comment_id"], [])
            d["replies_fetched_count"] = len(d["replies"])
            threads.append(d)
        return threads

    def insert_citation(self, row: dict) -> tuple[dict, bool]:
        cols = [
            "citation_id", "demand_id", "run_id", "item_key", "video_id", "comment_id",
            "parent_id", "is_reply", "is_creator_reply", "author_display", "text_excerpt",
            "comment_url", "published_at", "note", "snapshot_id", "expires_at", "cited_at",
            "cited_by", "purged_at",
        ]
        with self._conn() as conn:
            cur = conn.execute(
                f"INSERT OR IGNORE INTO pathb_comment_citations ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                [row[c] for c in cols],
            )
            created = cur.rowcount == 1
            saved = conn.execute(
                "SELECT * FROM pathb_comment_citations WHERE demand_id = ? AND comment_id = ?",
                (row["demand_id"], row["comment_id"]),
            ).fetchone()
        return dict(saved), created

    def list_citations(self, *, demand_id: str | None = None, run_id: str | None = None, video_id: str | None = None) -> list[dict]:
        clauses, params = [], []
        if demand_id:
            clauses.append("demand_id = ?")
            params.append(demand_id)
        if run_id:
            clauses.append("run_id = ?")
            params.append(run_id)
        if video_id:
            clauses.append("video_id = ?")
            params.append(video_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM pathb_comment_citations{where} ORDER BY cited_at DESC, citation_id ASC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def list_all_fetches(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM pathb_comment_fetches").fetchall()
        return [dict(r) for r in rows]

    def purge_target(self, *, run_id: str, video_id: str | None, purged_at: str) -> tuple[int, int, int]:
        with self._conn() as conn:
            if video_id:
                c1 = conn.execute(
                    "DELETE FROM pathb_comment_items WHERE run_id = ? AND video_id = ?",
                    (run_id, video_id),
                ).rowcount
                c2 = conn.execute(
                    "UPDATE pathb_comment_fetches SET status = ?, next_page_token = '', truncated = 0, "
                    "purged_at = ?, error_kind = '', error_message = '' "
                    "WHERE run_id = ? AND video_id = ? AND purged_at = ''",
                    (STATUS_PURGED, purged_at, run_id, video_id),
                ).rowcount
                c3 = conn.execute(
                    "UPDATE pathb_comment_citations SET author_display = '', text_excerpt = '', purged_at = ? "
                    "WHERE run_id = ? AND video_id = ? AND purged_at = ''",
                    (purged_at, run_id, video_id),
                ).rowcount
            else:
                c1 = conn.execute("DELETE FROM pathb_comment_items WHERE run_id = ?", (run_id,)).rowcount
                c2 = conn.execute(
                    "UPDATE pathb_comment_fetches SET status = ?, next_page_token = '', truncated = 0, "
                    "purged_at = ?, error_kind = '', error_message = '' "
                    "WHERE run_id = ? AND purged_at = ''",
                    (STATUS_PURGED, purged_at, run_id),
                ).rowcount
                c3 = conn.execute(
                    "UPDATE pathb_comment_citations SET author_display = '', text_excerpt = '', purged_at = ? "
                    "WHERE run_id = ? AND purged_at = ''",
                    (purged_at, run_id),
                ).rowcount
        return int(c2), int(c1), int(c3)


class PathBCommentService:
    """YouTube 公开评论取证服务：强校验、逐页拉取、回复展开、挂入需求与到期清理。"""

    def __init__(self, wb, *, key_file: str | None = None, opener=None, store: PathBCommentStore | None = None):
        self.wb = wb
        self.key_file = key_file
        self.opener = opener
        self.store = store or PathBCommentStore(wb.db_path)

    def _safe_run(self, run_id: str) -> dict | None:
        try:
            return self.wb.get_run(run_id)
        except Exception:
            return None

    def _run_is_expired(self, run: dict | None, expires_at: str, now: str) -> bool:
        if run is not None:
            summary = run.get("summary") or {}
            if summary.get("youtube_data_purged_at"):
                return True
            run_exp = str(summary.get("expires_at") or "").strip()
            if run_exp and is_expired(run_exp, now):
                return True
        return is_expired(expires_at, now)

    def purge_expired(self, *, now: str | None = None) -> dict:
        now_iso = now or utc_now_iso()
        purged_fetches = 0
        purged_comments = 0
        redacted_citations = 0

        targets: set[tuple[str, str]] = set()
        for f in self.store.list_all_fetches():
            run = self._safe_run(f["run_id"])
            if self._run_is_expired(run, f.get("expires_at") or "", now_iso):
                targets.add((f["run_id"], f["video_id"]))
        for c in self.store.list_citations():
            if not c.get("purged_at"):
                run = self._safe_run(c["run_id"])
                if self._run_is_expired(run, c.get("expires_at") or "", now_iso):
                    targets.add((c["run_id"], c["video_id"]))

        for run_id, video_id in sorted(targets):
            f_cnt, i_cnt, c_cnt = self.store.purge_target(run_id=run_id, video_id=video_id, purged_at=now_iso)
            purged_fetches += f_cnt
            purged_comments += i_cnt
            redacted_citations += c_cnt

        return {
            "purged_fetches": purged_fetches,
            "purged_comments": purged_comments,
            "redacted_citations": redacted_citations,
        }

    def _request_gate(self, ctx: dict, trigger_kind: str, observer=None):
        """评论取证的每次外联都走工作台共享入口：按来源的现行授权、回放门禁与小时限流逐次放行或阻断。
        阻断沿用评论取证的错误类型，尚未发出请求。调用方传入的 before_request 只是观察回调：先于门禁调用、
        不能替代或绕过门禁；回调抛出时尚未扣费。"""

        run = ctx["run"]
        purpose = ((run.get("auth_check") or {}).get("purpose")) or DEFAULT_PURPOSE
        gate = wb_mod.make_youtube_request_gate(self.wb, run.get("source_id"), purpose, trigger_kind)

        def guarded(endpoint: str, url: str) -> None:
            if observer is not None:
                observer(endpoint, url)
            try:
                gate(endpoint, url)
            except wb_mod._RateLimitBlocked as exc:
                raise CommentError(exc.rate["reason"], kind="rate_limited") from None
            except wb_mod._AuthRevoked as exc:
                status = str(exc.auth.get("status") or "")
                kind = "replay_blocked" if status.startswith("replay") else "unauthorized"
                raise CommentAuthError(exc.auth["reason"], kind=kind) from None

        return guarded

    def resolve_context(
        self,
        run_id: str,
        item_key: str,
        video_id: str,
        *,
        require_auth: bool = True,
        allow_replay: bool = False,
        allow_expired: bool = False,
        now: str | None = None,
    ) -> dict:
        now_iso = now or utc_now_iso()
        if not allow_replay and getattr(self.wb, "replay_only", False):
            raise CommentAuthError("纯回放模式（--replay）禁止访问真实 YouTube 评论接口", kind="replay_blocked")

        run_id = str(run_id or "").strip()
        item_key = str(item_key or "").strip()
        video_id = str(video_id or "").strip()
        if not (run_id and item_key and video_id):
            raise CommentError("缺少 run_id、item_key 或 video_id，请从命中视频入口进入", kind="invalid_params")

        try:
            run = self.wb.get_run(run_id)
        except Exception as exc:
            raise CommentError(f"无法核对来源运行：{exc}", kind="source_not_found") from None

        if run.get("status") != "succeeded":
            raise CommentError(f"运行 {run_id} 状态为 {run.get('status')}，仅已完成的运行允许评论取证", kind="run_not_succeeded")
        if run.get("connector") != cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            raise CommentError("评论取证仅支持 YouTube 公开只读候选", kind="unsupported_connector")

        source = self.wb.get_source(run.get("source_id"))
        purpose = ((run.get("auth_check") or {}).get("purpose")) or DEFAULT_PURPOSE
        auth_check = wb_mod.check_source_authorization(source, purpose)
        if require_auth and not auth_check["allowed"]:
            raise CommentAuthError(f"来源授权未通过（{auth_check['status']}）：{auth_check['reason']}", kind="unauthorized")

        summary = run.get("summary") or {}
        snapshot_id = str(summary.get("snapshot_id") or "")
        expires_at = str(summary.get("expires_at") or "")
        expired = self._run_is_expired(run, expires_at, now_iso)
        if expired and not allow_expired:
            self.purge_expired(now=now_iso)
            raise CommentExpiredError("来源快照已到期并清理 YouTube API 数据，不能再拉取或引用评论")

        try:
            bundle = self.wb.get_run_item(run_id, item_key)
            item = bundle["item"]
            video = _find_video(item, video_id)
        except CommentError:
            raise
        except Exception as exc:
            if not require_auth and (not auth_check["allowed"] or expired or getattr(self.wb, "replay_only", False)):
                item = {"item_key": item_key, "display_name": item_key, "matched_videos": []}
                video = {"video_id": video_id, "title": video_id, "url": f"https://www.youtube.com/watch?v={video_id}"}
            else:
                raise CommentError(f"无法核对来源候选：{exc}", kind="source_not_found") from None

        creator_channel_id = _extract_channel_id(item)

        return {
            "run": run,
            "item": item,
            "video": video,
            "creator_channel_id": creator_channel_id,
            "snapshot_id": snapshot_id,
            "expires_at": expires_at,
            "expired": expired,
            "auth_check": auth_check,
        }

    def list_video_demands(self, run_id: str, item_key: str, video_id: str) -> list[dict]:
        """查询同一 run_id + item_key + video_id 下已建立的单条需求，供挂入选择。"""
        with self.store._conn() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pathb_demands'"
            ).fetchone()
            if not exists:
                return []
            rows = conn.execute(
                "SELECT demand_id, title, status, updated_at FROM pathb_demands "
                "WHERE run_id = ? AND item_key = ? AND video_id = ? ORDER BY updated_at DESC, demand_id ASC",
                (run_id, item_key, video_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def _get_demand_for_video(self, demand_id: str, run_id: str, item_key: str, video_id: str) -> dict:
        with self.store._conn() as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pathb_demands'"
            ).fetchone()
            if not exists:
                raise CommentError("尚未初始化单条需求表，无法挂入评论", kind="demand_not_found")
            row = conn.execute(
                "SELECT demand_id, run_id, item_key, video_id, title, status FROM pathb_demands WHERE demand_id = ?",
                (demand_id,),
            ).fetchone()
        if row is None:
            raise CommentError(f"找不到需求 {demand_id}", kind="demand_not_found")
        d = dict(row)
        if (d["run_id"], d["item_key"], d["video_id"]) != (run_id, item_key, video_id):
            raise CommentError(
                f"需求 {demand_id} 不属于当前运行/频道/视频，禁止跨视频挂入评论",
                kind="demand_mismatch",
            )
        return d

    def _is_access_allowed_for_run(self, run_id: str) -> tuple[bool, str]:
        if getattr(self.wb, "replay_only", False):
            return False, "纯回放模式（--replay）隐藏真实缓存评论原文"
        run = self._safe_run(run_id)
        if run is None:
            return False, "来源运行不存在，隐藏评论原文"
        try:
            source = self.wb.get_source(run.get("source_id"))
        except Exception:
            return False, "来源配置不可读，隐藏评论原文"
        purpose = ((run.get("auth_check") or {}).get("purpose")) or DEFAULT_PURPOSE
        check = wb_mod.check_source_authorization(source, purpose)
        if not check["allowed"]:
            return False, f"来源授权已撤回或未通过（{check['status']}），隐藏缓存评论原文"
        return True, ""

    @staticmethod
    def _redact_citation(c: dict, reason: str) -> dict:
        out = dict(c)
        out["author_display"] = ""
        out["text_excerpt"] = ""
        out["redacted_reason"] = reason
        return out

    def get_view_state(self, run_id: str, item_key: str, video_id: str, *, now: str | None = None) -> dict:
        """只读组装页面展示所需状态（绝不触发外部 API 请求）。"""
        self.purge_expired(now=now)
        ctx = self.resolve_context(
            run_id, item_key, video_id, require_auth=False, allow_replay=True, allow_expired=True, now=now,
        )
        replay_only = bool(getattr(self.wb, "replay_only", False))
        allowed_to_view = (not replay_only) and bool(ctx["auth_check"]["allowed"]) and (not ctx["expired"])
        redact_reason = ""
        if replay_only:
            redact_reason = "纯回放模式（--replay）不展示真实缓存评论原文"
        elif not ctx["auth_check"]["allowed"]:
            redact_reason = f"来源授权未通过（{ctx['auth_check']['status']}），不展示真实缓存评论原文"
        elif ctx["expired"]:
            redact_reason = "来源快照已到期，YouTube API 评论原文已清理"

        fetch = self.store.get_fetch(run_id, item_key, video_id)
        threads = self.store.list_threads(run_id, video_id) if allowed_to_view else []
        raw_citations = self.store.list_citations(run_id=run_id, video_id=video_id)
        citations = (
            raw_citations
            if allowed_to_view
            else [self._redact_citation(c, redact_reason) for c in raw_citations]
        )
        demands = self.list_video_demands(run_id, item_key, video_id)
        return {
            **ctx,
            "replay_only": replay_only,
            "allowed_to_view": allowed_to_view,
            "redact_reason": redact_reason,
            "key_status": yt.key_status(self.key_file),
            "fetch": fetch,
            "threads": threads,
            "citations": citations,
            "demands": demands,
        }

    def _record_fetch_error(
        self, ctx: dict, *, run_id: str, item_key: str, video_id: str, order: str, kind: str, message: str, now_iso: str,
    ) -> None:
        status_map = {
            "comments_disabled": STATUS_DISABLED,
            "quota_exceeded": STATUS_QUOTA,
            "rate_limited": STATUS_RATE_LIMITED,
            "unauthorized": STATUS_UNAUTHORIZED,
        }
        status = status_map.get(kind, STATUS_ERROR)
        prev = self.store.get_fetch(run_id, item_key, video_id) or {}
        top_cnt, rep_cnt = self.store.count_comments(run_id, video_id)
        self.store.upsert_fetch({
            "run_id": run_id,
            "item_key": item_key,
            "video_id": video_id,
            "creator_channel_id": ctx["creator_channel_id"],
            "snapshot_id": ctx["snapshot_id"],
            "expires_at": ctx["expires_at"],
            "status": status,
            "pages_fetched": int(prev.get("pages_fetched") or 0),
            "top_level_count": top_cnt,
            "reply_count": rep_cnt,
            "total_results_hint": prev.get("total_results_hint"),
            "next_page_token": str(prev.get("next_page_token") or ""),
            "truncated": int(prev.get("truncated") or 0),
            "order_by": order,
            "last_fetched_at": now_iso,
            "purged_at": "",
            "error_kind": kind,
            "error_message": message[:400],
        })

    def fetch_top_level_page(
        self,
        run_id: str,
        item_key: str,
        video_id: str,
        *,
        page_token: str = "",
        max_results: int = DEFAULT_MAX_RESULTS,
        order: str = "relevance",
        before_request=None,  # 观察回调：不能替代共享门禁
        trigger_kind: str = "manual",
        now: str | None = None,
        resume_token: str | None = None,
        keep_paging: bool = False,
    ) -> dict:
        """读一页顶层评论。resume_token + keep_paging 供定时增量续页：不占用也不改写手动批次的
        分页进度，返回本页自己的 nextPageToken 与评论 ID；两者须同时用于 order=time。"""

        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        order = order if order in ALLOWED_ORDERS else "relevance"
        if resume_token is not None and not (keep_paging and order == "time"):
            raise CommentError("续页读取只用于按时间序的定时增量", kind="invalid_cursor")
        max_results = max(1, min(MAX_RESULTS_LIMIT, int(max_results or DEFAULT_MAX_RESULTS)))

        ctx = self.resolve_context(
            run_id, item_key, video_id, require_auth=True, allow_replay=False, allow_expired=False, now=now_iso,
        )
        prev = self.store.get_fetch(run_id, item_key, video_id) or {}
        req_token = page_token.strip() if resume_token is None else resume_token.strip()
        if req_token and resume_token is None:
            expected_token = str(prev.get("next_page_token") or "").strip()
            if not expected_token or req_token != expected_token:
                raise CommentError("分页游标与当前视频已发出的下一页令牌不匹配，请从当前页继续", kind="invalid_cursor")

        try:
            api_key = yt.load_api_key(self.key_file)
        except yt.YouTubeConfigError as exc:
            self._record_fetch_error(
                ctx, run_id=run_id, item_key=item_key, video_id=video_id, order=order,
                kind="unauthorized", message=str(exc), now_iso=now_iso,
            )
            raise CommentAuthError(str(exc), kind="unauthorized") from None

        params = {
            "part": "snippet,replies",
            "videoId": video_id,
            "maxResults": str(max_results),
            "order": order,
            "textFormat": "plainText",
        }
        if req_token:
            params["pageToken"] = req_token

        before_request = self._request_gate(ctx, trigger_kind, before_request)
        try:
            payload = _http_get_comment_json(
                "commentThreads", params, api_key, opener=self.opener, before_request=before_request,
            )
        except yt.YouTubeFetchError as exc:
            self._record_fetch_error(
                ctx, run_id=run_id, item_key=item_key, video_id=video_id, order=order,
                kind=exc.kind, message=str(exc), now_iso=now_iso,
            )
            raise CommentError(str(exc), kind=exc.kind) from None

        raw_items = payload.get("items") or []
        if not isinstance(raw_items, list):
            raise CommentError("YouTube commentThreads.list 返回 items 结构异常", kind="parse_error")

        parsed: list[dict] = []
        for thread in raw_items:
            if not isinstance(thread, dict):
                continue
            tsnip = thread.get("snippet") or {}
            t_vid = str(tsnip.get("videoId") or "").strip()
            if t_vid and t_vid != video_id:
                continue
            top_obj = tsnip.get("topLevelComment") or {}
            top_snip = top_obj.get("snippet") or {}
            top_vid = str(top_snip.get("videoId") or "").strip()
            if top_vid and top_vid != video_id:
                continue
            total_reply_count = int(tsnip.get("totalReplyCount") or 0)
            top = _parse_comment_snippet(
                top_obj,
                video_id=video_id,
                creator_channel_id=ctx["creator_channel_id"],
                is_reply=False,
                reply_count_hint=total_reply_count,
            )
            if top is None:
                continue
            parsed.append(top)
            embedded_replies = ((thread.get("replies") or {}).get("comments")) or []
            for rep_obj in embedded_replies:
                if not isinstance(rep_obj, dict):
                    continue
                rep_snip = rep_obj.get("snippet") or {}
                rep_vid = str(rep_snip.get("videoId") or "").strip()
                rep_parent = str(rep_snip.get("parentId") or "").strip()
                if (rep_vid and rep_vid != video_id) or (rep_parent and rep_parent != top["comment_id"]):
                    continue
                rep = _parse_comment_snippet(
                    rep_obj,
                    video_id=video_id,
                    creator_channel_id=ctx["creator_channel_id"],
                    parent_id=top["comment_id"],
                    is_reply=True,
                )
                if rep is not None:
                    parsed.append(rep)

        self.store.upsert_comments(
            run_id, item_key, video_id, parsed, fetched_at=now_iso, expires_at=ctx["expires_at"],
        )
        top_cnt, rep_cnt = self.store.count_comments(run_id, video_id)
        prev_pages = int(prev.get("pages_fetched") or 0)
        next_token = str(payload.get("nextPageToken") or "").strip()
        is_repeat_first_page = (not req_token) and (prev_pages >= 1) and (prev.get("status") in (STATUS_OK, STATUS_EMPTY))
        if is_repeat_first_page or keep_paging:
            pages_fetched = prev_pages
            effective_next_token = str(prev.get("next_page_token") or "")
            effective_truncated = int(prev.get("truncated") or 0)
        else:
            pages_fetched = prev_pages + 1
            effective_next_token = next_token
            effective_truncated = 1 if next_token else 0

        page_info = payload.get("pageInfo") or {}
        total_hint = page_info.get("totalResults")
        if total_hint is not None:
            try:
                total_hint = int(total_hint)
            except (TypeError, ValueError):
                total_hint = None

        status = STATUS_EMPTY if (top_cnt == 0 and not effective_next_token) else STATUS_OK
        fetch_row = self.store.upsert_fetch({
            "run_id": run_id,
            "item_key": item_key,
            "video_id": video_id,
            "creator_channel_id": ctx["creator_channel_id"],
            "snapshot_id": ctx["snapshot_id"],
            "expires_at": ctx["expires_at"],
            "status": status,
            "pages_fetched": pages_fetched,
            "top_level_count": top_cnt,
            "reply_count": rep_cnt,
            "total_results_hint": total_hint if total_hint is not None else prev.get("total_results_hint"),
            "next_page_token": effective_next_token,
            "truncated": effective_truncated,
            "order_by": order,
            "last_fetched_at": now_iso,
            "purged_at": "",
            "error_kind": "",
            "error_message": "",
        })
        return {
            "fetch": fetch_row,
            "fetched_in_page": len(parsed),
            "next_page_token": effective_next_token,
            "page_next_token": next_token,
            "page_comment_ids": [c["comment_id"] for c in parsed if not c["is_reply"]],
        }

    def fetch_replies_page(
        self,
        run_id: str,
        item_key: str,
        video_id: str,
        parent_id: str,
        *,
        page_token: str = "",
        max_results: int = DEFAULT_MAX_RESULTS,
        before_request=None,  # 观察回调：不能替代共享门禁
        trigger_kind: str = "manual",
        now: str | None = None,
    ) -> dict:
        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        parent_id = str(parent_id or "").strip()
        if not parent_id:
            raise CommentError("缺少顶层评论 parent_id", kind="invalid_params")
        max_results = max(1, min(MAX_RESULTS_LIMIT, int(max_results or DEFAULT_MAX_RESULTS)))

        ctx = self.resolve_context(
            run_id, item_key, video_id, require_auth=True, allow_replay=False, allow_expired=False, now=now_iso,
        )
        parent = self.store.get_comment(run_id, video_id, parent_id)
        if parent is None or parent.get("is_reply"):
            raise CommentError(f"当前视频已读记录中找不到顶层评论 {parent_id}", kind="parent_not_found")

        req_token = page_token.strip()
        if req_token:
            expected_rep_token = str(parent.get("replies_next_page_token") or "").strip()
            if not expected_rep_token or req_token != expected_rep_token:
                raise CommentError("回复分页游标与该线程已发出的下一页令牌不匹配", kind="invalid_cursor")

        try:
            api_key = yt.load_api_key(self.key_file)
        except yt.YouTubeConfigError as exc:
            raise CommentAuthError(str(exc), kind="unauthorized") from None

        params = {
            "part": "snippet",
            "parentId": parent_id,
            "maxResults": str(max_results),
            "textFormat": "plainText",
        }
        if req_token:
            params["pageToken"] = req_token

        before_request = self._request_gate(ctx, trigger_kind, before_request)
        try:
            payload = _http_get_comment_json(
                "comments", params, api_key, opener=self.opener, before_request=before_request,
            )
        except yt.YouTubeFetchError as exc:
            self._record_fetch_error(
                ctx, run_id=run_id, item_key=item_key, video_id=video_id,
                order=(self.store.get_fetch(run_id, item_key, video_id) or {}).get("order_by") or "relevance",
                kind=exc.kind, message=str(exc), now_iso=now_iso,
            )
            raise CommentError(str(exc), kind=exc.kind) from None

        raw_items = payload.get("items") or []
        parsed: list[dict] = []
        for rep_obj in raw_items:
            if not isinstance(rep_obj, dict):
                continue
            rep_snip = rep_obj.get("snippet") or {}
            rep_vid = str(rep_snip.get("videoId") or "").strip()
            rep_parent = str(rep_snip.get("parentId") or "").strip()
            if (rep_vid and rep_vid != video_id) or (rep_parent != parent_id):
                continue
            rep = _parse_comment_snippet(
                rep_obj,
                video_id=video_id,
                creator_channel_id=ctx["creator_channel_id"],
                parent_id=parent_id,
                is_reply=True,
            )
            if rep is not None:
                parsed.append(rep)

        self.store.upsert_comments(
            run_id, item_key, video_id, parsed, fetched_at=now_iso, expires_at=ctx["expires_at"],
        )
        next_token = str(payload.get("nextPageToken") or "").strip()
        existing_rep_token = str(parent.get("replies_next_page_token") or "").strip()
        effective_rep_token = existing_rep_token if (not req_token and existing_rep_token) else next_token
        self.store.update_parent_reply_state(run_id, video_id, parent_id, next_page_token=effective_rep_token)

        top_cnt, rep_cnt = self.store.count_comments(run_id, video_id)
        prev = self.store.get_fetch(run_id, item_key, video_id) or {}
        if prev:
            prev["top_level_count"] = top_cnt
            prev["reply_count"] = rep_cnt
            prev["last_fetched_at"] = now_iso
            self.store.upsert_fetch(prev)

        return {
            "parent_id": parent_id,
            "fetched_in_page": len(parsed),
            "next_page_token": next_token,
        }

    def cite_comment(
        self,
        run_id: str,
        item_key: str,
        video_id: str,
        comment_id: str,
        demand_id: str,
        *,
        note: str = "",
        by: str = "operator",
        now: str | None = None,
    ) -> tuple[dict, bool]:
        now_iso = now or utc_now_iso()
        self.purge_expired(now=now_iso)
        comment_id = str(comment_id or "").strip()
        demand_id = str(demand_id or "").strip()
        note = str(note or "").strip()
        if len(note) > 500:
            raise CommentError("引用说明不能超过 500 字符", kind="invalid_params")
        if not comment_id or not demand_id:
            raise CommentError("请选择要挂入的评论和目标需求", kind="invalid_params")

        ctx = self.resolve_context(
            run_id, item_key, video_id, require_auth=True, allow_replay=False, allow_expired=False, now=now_iso,
        )
        self._get_demand_for_video(demand_id, run_id, item_key, video_id)

        comment = self.store.get_comment(run_id, video_id, comment_id)
        if comment is None:
            raise CommentError(f"当前视频已读记录中找不到评论 {comment_id}（可能未读取或已到期清理）", kind="comment_not_found")

        raw_key = f"{demand_id}|{comment_id}".encode("utf-8")
        citation_id = f"cit-{hashlib.sha256(raw_key).hexdigest()[:12]}"
        row = {
            "citation_id": citation_id,
            "demand_id": demand_id,
            "run_id": run_id,
            "item_key": item_key,
            "video_id": video_id,
            "comment_id": comment_id,
            "parent_id": comment.get("parent_id") or "",
            "is_reply": int(comment.get("is_reply") or 0),
            "is_creator_reply": int(comment.get("is_creator_reply") or 0),
            "author_display": comment.get("author_display") or "",
            "text_excerpt": (comment.get("text_original") or "")[:600],
            "comment_url": comment.get("comment_url") or comment_permalink(video_id, comment_id),
            "published_at": comment.get("published_at") or "",
            "note": note,
            "snapshot_id": ctx["snapshot_id"],
            "expires_at": ctx["expires_at"],
            "cited_at": now_iso,
            "cited_by": by,
            "purged_at": "",
        }
        return self.store.insert_citation(row)

    def list_citations_for_demand(self, demand_id: str, *, now: str | None = None) -> list[dict]:
        self.purge_expired(now=now)
        rows = self.store.list_citations(demand_id=demand_id)
        out: list[dict] = []
        cache: dict[str, tuple[bool, str]] = {}
        for row in rows:
            rid = row["run_id"]
            if rid not in cache:
                cache[rid] = self._is_access_allowed_for_run(rid)
            allowed, reason = cache[rid]
            if not allowed:
                out.append(self._redact_citation(row, reason))
            else:
                # 历史引用落库时博主标记可能全为 0：原评论仍在时按真实频道 ID 重算展示
                row = dict(row)
                comment = self.store.get_comment(rid, row["video_id"], row["comment_id"])
                if comment is not None:
                    row["is_creator_reply"] = comment["is_creator_reply"]
                out.append(row)
        return out


def purge_expired_comments(wb, *, now: str | None = None) -> dict:
    """供主 worker 联动调用的到期清理入口。"""
    return PathBCommentService(wb).purge_expired(now=now)
