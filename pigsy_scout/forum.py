"""W2.3 论坛试点：Stack Exchange 公开 API 连接器与本机状态。

只读 GET 官方 v2.3 的 /questions，按创建时间倒序取观察窗内的公开问题，用确定性关键词
在标题和正文里找命中。

两份状态各管各的：
- 共享库（同站点的预览、手动、定时和所有 Scout 共用）：请求缓存、最近请求时刻、backoff
  截止时刻、剩余额度、在途请求，以及原帖身份（站点、帖子 ID、首见时间）。存在同一个
  SQLite 里，不同进程也受同一频率上限约束。
- 当批库（按运行冻结）：本次运行实际看到的帖子、按本 Scout 关键词算出的命中依据、当时的
  正文版本。共享连接的预览或另一个 Scout 不会改动它。

错误响应、坏 JSON、缺少合法 items 的响应不进缓存。帖子正文只存本机，命令行入口只输出
数量、状态和哈希。用途不是「允许」的来源在发任何请求之前就被阻断。mode 不是
stackexchange-api 的来源如实报「未适配」。

已核实的官方约定（2026-12-01，api.stackexchange.com/docs：questions、paging、filters、
throttle、types/question；stackoverflow.com/legal/api-terms-of-use）：pagesize 上限 100；
has_more 表示还有下一页；内置 withbody 过滤器附带正文；响应带 backoff 时必须等待该秒数
才能再请求同一方法；语义相同的请求不应超过每分钟一次；应用须标明 Stack Exchange 为来源。
额度以每次响应返回的 quota_remaining 为准，为 0 时停止请求。
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import html
import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

API_ROOT = "https://api.stackexchange.com/2.3"
API_VERSION = "2.3"
TIMEOUT_SECONDS = 30
USER_AGENT = "pigsy-scout/0.1"
SUPPORTED_MODE = "stackexchange-api"
TRIGGERS = ("preview", "manual", "scheduled")
MIN_CACHE_SECONDS = 60  # 官方：相同请求不应超过每分钟一次
MAX_PAGE_SIZE = 100
INFLIGHT_TIMEOUT_SECONDS = 60.0
# 额度按日计，官方没有写明重置时刻。耗尽后至少等这么久才允许再发一次探测请求，
# 任何一次响应带回正的 quota_remaining 就立即恢复。确信度中。
DEFAULT_QUOTA_RETRY_SECONDS = 900
# 参与匹配与展示、需要整体冻结的字段
VERSION_FIELDS = ("title", "body", "tags", "author_name", "author_link", "content_license", "link", "created_at")


class ForumError(Exception):
    """论坛采集失败：配置、请求或响应任一环节出了问题。"""


class UnsupportedSource(ForumError):
    """来源的 mode 没有连接器，如实提示而不是猜着解析。"""


class SourceBlocked(ForumError):
    """来源用途不是「允许」，在取数之前阻断。"""


class RateLimited(ForumError):
    """来源的每小时频率上限已满：这次请求没有发出。rate 是工作台限流检查的返回。"""

    def __init__(self, message: str, rate: dict):
        super().__init__(message)
        self.rate = rate


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ForumError(f"{where} 必须是非空字符串")
    return value.strip()


def _integer(value, where: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ForumError(f"{where} 必须是 {low} 到 {high} 之间的整数")
    return value


def load_source(raw: dict) -> dict:
    """校验数据源页保存的论坛配置，返回规范化后的字典。"""

    if not isinstance(raw, dict):
        raise ForumError("来源配置必须是对象")
    mode = raw.get("mode")
    if mode != SUPPORTED_MODE:
        raise UnsupportedSource(f"来源方式「{mode}」尚未适配，目前只支持 {SUPPORTED_MODE}")
    site = _text(raw.get("site"), "site")
    if not re.fullmatch(r"[a-z0-9.-]+", site):
        raise ForumError("site 必须是 API 的站点参数，如 boardgames")
    keywords = raw.get("keywords")
    if not isinstance(keywords, list) or not keywords:
        raise ForumError("keywords 必须是非空数组")
    seen: list[str] = []
    for index, keyword in enumerate(keywords):
        word = _text(keyword, f"keywords[{index}]").casefold()
        if word not in seen:
            seen.append(word)
    purpose = raw.get("purpose")
    if purpose not in ("allowed", "forbidden", "unknown"):
        raise ForumError("purpose 必须是 allowed、forbidden 或 unknown")
    return {
        "name": _text(raw.get("name"), "name"),
        "mode": mode,
        "site": site,
        "url": _text(raw.get("url"), "url"),
        "purpose": purpose,
        "purpose_note": _text(raw.get("purpose_note", ""), "purpose_note"),
        "keywords": seen,
        "window_days": _integer(raw.get("window_days", 30), "window_days", 1, 90),
        "min_interval_seconds": _integer(
            raw.get("min_interval_seconds", 2), "min_interval_seconds", 1, 3600
        ),
        "max_pages": _integer(raw.get("max_pages", 2), "max_pages", 1, 10),
        "pagesize": _integer(raw.get("pagesize", 100), "pagesize", 1, MAX_PAGE_SIZE),
        "cache_seconds": _integer(
            raw.get("cache_seconds", MIN_CACHE_SECONDS), "cache_seconds", MIN_CACHE_SECONDS, 86400
        ),
        "quota_retry_seconds": _integer(
            raw.get("quota_retry_seconds", DEFAULT_QUOTA_RETRY_SECONDS), "quota_retry_seconds", 60, 86400
        ),
    }


def plain_text(markup: str) -> str:
    """去掉 HTML 标签并压掉多余空白，供关键词匹配和摘要使用。"""

    text = re.sub(r"<[^>]*>", " ", markup or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def find_hits(item: dict, keywords: list[str]) -> list[dict]:
    """确定性匹配：按关键词配置顺序，逐个统计在标题、正文中的出现次数。"""

    title = plain_text(str(item.get("title", "")))
    body = plain_text(str(item.get("body", "")))
    hits = []
    for keyword in keywords:
        pattern = re.compile(r"(?<!\w)" + re.escape(keyword) + r"(?!\w)")
        in_title = len(pattern.findall(title.casefold()))
        in_body = len(pattern.findall(body.casefold()))
        if not in_title and not in_body:
            continue
        found = pattern.search(body.casefold())
        start = max(0, found.start() - 60) if found else 0
        hits.append(
            {
                "keyword": keyword,
                "in_title": in_title,
                "in_body": in_body,
                "excerpt": body[start : start + 160] if found else title[:160],
            }
        )
    return hits


# 共享表（forum_*）与当批表（forum_members、evidence）都建在每个库里，用哪个由调用方决定。
# evidence 的列名与工作台 get_run_evidence 的读取口径一致，ocid 为 "站点:帖子ID"，
# release_id 为当时正文的哈希，raw_json 为当时正文。
SCHEMA = """
CREATE TABLE IF NOT EXISTS forum_identity (
    site TEXT NOT NULL,
    post_id INTEGER NOT NULL,
    link TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    first_trigger TEXT NOT NULL,
    sightings INTEGER NOT NULL,
    PRIMARY KEY (site, post_id)
);
CREATE TABLE IF NOT EXISTS forum_cache (
    cache_key TEXT PRIMARY KEY,
    body BLOB NOT NULL,
    fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS forum_inflight (
    cache_key TEXT PRIMARY KEY,
    started_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS forum_requests (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    trigger TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    status TEXT NOT NULL,
    quota_remaining INTEGER,
    backoff INTEGER,
    error TEXT
);
CREATE TABLE IF NOT EXISTS forum_throttle (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS forum_members (
    run_id TEXT NOT NULL,
    site TEXT NOT NULL,
    post_id INTEGER NOT NULL,
    scout_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    trigger TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT NOT NULL,
    author_name TEXT,
    author_link TEXT,
    content_license TEXT,
    created_at INTEGER NOT NULL,
    tags TEXT NOT NULL,
    body_sha256 TEXT NOT NULL,
    body TEXT NOT NULL,
    keywords TEXT NOT NULL,
    matched INTEGER NOT NULL,
    hits TEXT NOT NULL,
    version_sha256 TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (run_id, site, post_id)
);
CREATE TABLE IF NOT EXISTS forum_member_revisions (
    run_id TEXT NOT NULL,
    site TEXT NOT NULL,
    post_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    frozen_version_sha256 TEXT NOT NULL,
    seen_version_sha256 TEXT NOT NULL,
    seen_body_sha256 TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (run_id, site, post_id, seq)
);
CREATE TABLE IF NOT EXISTS evidence (
    source TEXT NOT NULL,
    ocid TEXT NOT NULL,
    release_id TEXT NOT NULL,
    title TEXT,
    buyer_name TEXT,
    tender_status TEXT,
    tender_period_end TEXT,
    amount REAL,
    currency TEXT,
    notice_url TEXT,
    raw_json TEXT NOT NULL,
    release_date TEXT,
    observed_at TEXT,
    config_version TEXT,
    license TEXT,
    buyer_id TEXT,
    author_name TEXT,
    author_link TEXT,
    content_license TEXT,
    PRIMARY KEY (source, ocid, release_id)
);
"""


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


def _window_start(moment: float, window_days: int) -> int:
    """观察窗起点取 window_days 天前的 UTC 零点：同一天内请求地址稳定，缓存才能命中。"""

    start = datetime.fromtimestamp(moment, timezone.utc) - timedelta(days=window_days)
    return int(start.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _window_end(moment: float) -> int:
    """请求里的窗口上界取 moment 所在 UTC 日的最后一秒：同一天内请求地址稳定，缓存才能命中。
    真实的冻结上界由调用方在客户端另行拦截。"""

    start = datetime.fromtimestamp(moment, timezone.utc)
    day_end = start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return int(day_end.timestamp()) - 1


def _parse_iso(text: str) -> datetime:
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _decode(body: bytes) -> bytes:
    """API 可能以 GZIP 或 DEFLATE 压缩返回。能直接当 JSON 读的原样返回，
    否则依次尝试 GZIP、zlib 封装和 raw DEFLATE；都不行就原样交回，由调用方报错。"""

    if _is_json(body):
        return body
    attempts = [lambda: gzip.decompress(body)]
    attempts += [lambda wbits=wbits: zlib.decompress(body, wbits) for wbits in (15, -15)]
    for attempt in attempts:
        try:
            candidate = attempt()
        except (OSError, zlib.error):
            continue
        if _is_json(candidate):
            return candidate
    return body


def _is_json(body: bytes) -> bool:
    try:
        json.loads(body)
    except ValueError:
        return False
    return True


def parse_response(body: bytes, url: str) -> tuple[dict, bytes]:
    """解压并校验一个 /questions 响应外壳，返回 (外壳, 解压后的字节)。
    不合格的抛 ForumError，调用方不得缓存。"""

    decoded = _decode(body)
    try:
        wrapper = json.loads(decoded)
    except ValueError:
        raise ForumError(f"响应不是 JSON：{url}") from None
    if not isinstance(wrapper, dict):
        raise ForumError(f"响应不是对象：{url}")
    if "error_id" in wrapper or "error_name" in wrapper:
        raise ForumError(
            f"API 错误 {wrapper.get('error_id')} {wrapper.get('error_name')}："
            f"{wrapper.get('error_message')}"
        )
    items = wrapper.get("items")
    if not isinstance(items, list):
        raise ForumError(f"响应缺少合法 items：{url}")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("question_id"), int):
            raise ForumError(f"items 里有缺少 question_id 的条目：{url}")
        if not isinstance(item.get("creation_date"), int):
            raise ForumError(f"items 里有缺少 creation_date 的条目：{url}")
    return wrapper, decoded


def http_get(url: str) -> bytes:
    """GET 一个 Stack Exchange API 地址；失败转成 ForumError。"""

    if not url.startswith(API_ROOT + "/"):
        raise ForumError(f"拒绝请求非 API 地址：{url}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise ForumError(f"HTTP {exc.code}　{url}") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ForumError(f"{type(exc).__name__}: {exc}　{url}") from None


class ForumState:
    """论坛连接器的本机状态库。共享表与当批表由调用方分工使用。"""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------------- 共享：频率、额度、缓存、在途
    def reserve_request(self, now: float, min_interval: float) -> float:
        """尝试占住一次请求时刻。返回还需等待的秒数，0 表示已占住。"""

        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            earliest = self._number("backoff_until", 0.0)
            last = self._number("last_request_at", None)
            if last is not None:
                earliest = max(earliest, last + min_interval)
            if earliest > now:
                return earliest - now
            self._set("last_request_at", repr(now))
            return 0.0

    def quota_remaining(self):
        return self._number("quota_remaining", None)

    def quota_available(self, now: float, retry_seconds: float) -> bool:
        """还有额度，或尚未收到过额度信息。耗尽后到恢复时点才放行一次探测请求。"""

        remaining = self.quota_remaining()
        if remaining is None or remaining > 0:
            return True
        return now >= self._number("quota_resume_at", 0.0)

    def cached(self, cache_key: str, now: float, cache_seconds: float):
        row = self.conn.execute(
            "SELECT body, fetched_at FROM forum_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row is None or now - row[1] >= cache_seconds:
            return None
        return bytes(row[0])

    def cache_rows(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM forum_cache").fetchone()[0]

    def claim_inflight(self, cache_key: str, now: float, cache_seconds: float):
        """在同一个写事务里做三件事：缓存仍新鲜就返回 ("cached", 正文)；已有未超时的在途
        请求返回 ("busy", None)；否则占住在途标记并返回 ("claimed", None)。

        查缓存与占位必须原子：否则后来者先查到缓存未命中，先到者恰好完成并释放标记，
        后来者再占位就会成功，同一页被发两次。
        """

        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute(
                "SELECT body, fetched_at FROM forum_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if row is not None and now - row[1] < cache_seconds:
                return "cached", bytes(row[0])
            row = self.conn.execute(
                "SELECT started_at FROM forum_inflight WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if row is not None and now - row[0] < INFLIGHT_TIMEOUT_SECONDS:
                return "busy", None
            self.conn.execute(
                "INSERT INTO forum_inflight (cache_key, started_at) VALUES (?, ?)"
                " ON CONFLICT(cache_key) DO UPDATE SET started_at = excluded.started_at",
                (cache_key, now),
            )
            return "claimed", None

    def inflight(self, cache_key: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM forum_inflight WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        return row is not None

    def release_inflight(self, cache_key: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM forum_inflight WHERE cache_key = ?", (cache_key,))

    def store_cache(self, cache_key: str, body: bytes, now: float) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO forum_cache (cache_key, body, fetched_at) VALUES (?, ?, ?)"
                " ON CONFLICT(cache_key) DO UPDATE SET body = excluded.body,"
                " fetched_at = excluded.fetched_at",
                (cache_key, body, now),
            )

    def observe_response(self, now: float, wrapper: dict, *, quota_retry_seconds=None) -> None:
        if "backoff" in wrapper:
            self._set("backoff_until", repr(now + float(wrapper["backoff"])))
        for name in ("quota_remaining", "quota_max"):
            if wrapper.get(name) is not None:
                self._set(name, str(wrapper[name]))
        remaining = wrapper.get("quota_remaining")
        if remaining is not None:
            if float(remaining) > 0:
                self._set("quota_resume_at", "0")
            elif quota_retry_seconds is not None:
                self._set("quota_resume_at", repr(now + float(quota_retry_seconds)))

    def throttle(self) -> dict:
        rows = self.conn.execute("SELECT name, value FROM forum_throttle").fetchall()
        return {row[0]: row[1] for row in rows}

    def record_request(
        self, *, trigger, cache_key, status, quota_remaining=None, backoff=None, error=None
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO forum_requests (at, trigger, cache_key, status, quota_remaining,"
                " backoff, error) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (_iso(time.time()), trigger, cache_key, status, quota_remaining, backoff, error),
            )

    def requests(self, limit: int = 50) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM forum_requests ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

    def _number(self, name: str, default):
        row = self.conn.execute(
            "SELECT value FROM forum_throttle WHERE name = ?", (name,)
        ).fetchone()
        try:
            return float(row[0]) if row else default
        except ValueError:
            return default

    def _set(self, name: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO forum_throttle (name, value) VALUES (?, ?)"
                " ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (name, value),
            )

    # ---------------- 共享：原帖身份
    def see_post(self, site: str, post_id: int, link: str, *, observed_at: str, trigger: str) -> bool:
        """记下「这个站点见过这条帖子」。返回是否首次见到。"""

        with self.conn:
            # 查与插必须在同一个写事务里：普通 SELECT 不开事务，并发运行会都判为「首次见到」而撞主键
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute(
                "SELECT 1 FROM forum_identity WHERE site = ? AND post_id = ?", (site, post_id)
            ).fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO forum_identity (site, post_id, link, first_seen_at, last_seen_at,"
                    " first_trigger, sightings) VALUES (?, ?, ?, ?, ?, ?, 1)",
                    (site, post_id, link, observed_at, observed_at, trigger),
                )
                return True
            self.conn.execute(
                "UPDATE forum_identity SET last_seen_at = ?, sightings = sightings + 1, link = ?"
                " WHERE site = ? AND post_id = ?",
                (observed_at, link, site, post_id),
            )
            return False

    def identity_counts(self) -> dict:
        row = self.conn.execute(
            "SELECT COUNT(*), MAX(sightings) FROM forum_identity"
        ).fetchone()
        return {"total": row[0], "max_sightings": row[1] or 0}


def version_sha256(post: dict) -> str:
    """一条帖子冻结版本的哈希：对参与匹配与展示的全部字段做规范化 JSON 后取 SHA-256。"""

    material = {name: post.get(name) for name in VERSION_FIELDS}
    return hashlib.sha256(
        json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _post(site: str, item: dict, keywords: list[str]) -> dict:
    owner = item.get("owner") or {}
    body = str(item.get("body", ""))
    title = html.unescape(str(item.get("title", "")))
    hits = find_hits({"title": title, "body": body}, keywords)
    return {
        "site": site,
        "post_id": int(item["question_id"]),
        "title": title,
        "link": str(item.get("link", "")),
        "author_name": owner.get("display_name"),
        "author_link": owner.get("link"),
        "content_license": item.get("content_license"),
        "created_at": int(item["creation_date"]),
        "tags": json.dumps(item.get("tags") or [], ensure_ascii=False),
        "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "body": body,
        "keywords": list(keywords),
        "matched": int(bool(hits)),
        "hits": hits,
    }


def batch_hash(members: list[dict]) -> str:
    """一批冻结成员的内容哈希：站点、帖子 ID、完整帖子版本（标题、正文、署名、许可等）、
    是否命中，排序后逐行拼接。"""

    lines = sorted(
        f"{m['site']}:{m['post_id']}:{m['version_sha256']}:{m['matched']}" for m in members
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def freeze_batch(state: ForumState, run_id: str, posts: list[dict], *, scout_id: str,
                 version_id: str, trigger: str, observed_at: str) -> dict:
    """把本次运行实际看到的帖子连同各自的命中依据冻结到当批。

    同一 run 内先冻结的版本不被覆盖：再次写入同一帖子时，版本相同则不动，版本不同则原样
    保留并往 forum_member_revisions 记一条修订，供追溯。
    """

    with state.conn:
        state.conn.execute("BEGIN IMMEDIATE")  # 同一池库被并发运行写入时串行化，查与写保持原子
        for post in posts:
            digest = version_sha256(post)
            row = state.conn.execute(
                "SELECT version_sha256 FROM forum_members WHERE run_id = ? AND site = ? AND post_id = ?",
                (run_id, post["site"], post["post_id"]),
            ).fetchone()
            if row is not None:
                if row[0] != digest:
                    seq = state.conn.execute(
                        "SELECT COALESCE(MAX(seq), 0) + 1 FROM forum_member_revisions"
                        " WHERE run_id = ? AND site = ? AND post_id = ?",
                        (run_id, post["site"], post["post_id"]),
                    ).fetchone()[0]
                    state.conn.execute(
                        "INSERT INTO forum_member_revisions (run_id, site, post_id, seq,"
                        " frozen_version_sha256, seen_version_sha256, seen_body_sha256, seen_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (run_id, post["site"], post["post_id"], seq, row[0], digest,
                         post["body_sha256"], observed_at),
                    )
                continue
            state.conn.execute(
                "INSERT INTO forum_members (run_id, site, post_id, scout_id, version_id, trigger,"
                " title, link, author_name, author_link, content_license, created_at, tags,"
                " body_sha256, body, keywords, matched, hits, version_sha256, observed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, post["site"], post["post_id"], scout_id, version_id, trigger,
                    post["title"], post["link"], post["author_name"], post["author_link"],
                    post["content_license"], post["created_at"], post["tags"], post["body_sha256"],
                    post["body"], json.dumps(post["keywords"], ensure_ascii=False),
                    post["matched"], json.dumps(post["hits"], ensure_ascii=False), digest, observed_at,
                ),
            )
            # 买家字段留空：作者是发帖人，不是买家。署名与许可是独立列。
            # release_id 用完整版本哈希：同一帖只改标题、正文不变时也是另一条证据，
            # 原文入口（按 source/ocid/release_id 取）返回的就是本次的标题和指纹。
            state.conn.execute(
                "INSERT INTO evidence (source, ocid, release_id, title, notice_url, raw_json,"
                " release_date, observed_at, config_version, license, buyer_id, buyer_name,"
                " author_name, author_link, content_license)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)"
                " ON CONFLICT(source, ocid, release_id) DO NOTHING",
                (
                    f"stackexchange:{post['site']}", f"{post['site']}:{post['post_id']}",
                    digest, post["title"], post["link"], post["body"],
                    _iso(post["created_at"]), observed_at, version_id, post["content_license"],
                    post["author_name"], post["author_link"], post["content_license"],
                ),
            )
    return batch_counts(state, run_id)


def revisions(state: ForumState, run_id: str) -> list[dict]:
    rows = state.conn.execute(
        "SELECT * FROM forum_member_revisions WHERE run_id = ? ORDER BY site, post_id, seq", (run_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def batch_members(state: ForumState, run_id: str, *, matched_only: bool = False) -> list[dict]:
    """读取当批成员，并逐条校验：版本哈希与存下的字段一致，命中能由存下的标题和正文复现。"""

    sql = "SELECT * FROM forum_members WHERE run_id = ?"
    if matched_only:
        sql += " AND matched = 1"
    rows = state.conn.execute(sql + " ORDER BY created_at DESC, post_id DESC", (run_id,)).fetchall()
    members = []
    for row in rows:
        raw = dict(row)  # 库里存的原样，用来做校验
        item = dict(row)
        for name in ("tags", "keywords", "hits"):
            item[name] = json.loads(item[name])
        item["intact"] = version_sha256(raw) == raw["version_sha256"]
        item["hits_reproduced"] = (
            find_hits(raw, json.loads(raw["keywords"])) == json.loads(raw["hits"])
        )
        members.append(item)
    return members


def batch_counts(state: ForumState, run_id: str) -> dict:
    members = batch_members(state, run_id)
    matched = [m for m in members if m["matched"]]
    return {
        "members": len(members),
        "matched": len(matched),
        "batch_sha256": batch_hash(members),
        "matched_sha256": batch_hash(matched),
        "intact": sum(1 for m in members if m["intact"] and m["hits_reproduced"]),
    }


class StackExchange:
    """一个已适配的 Stack Exchange 站点。fetch、clock、sleep 可换成测试替身。"""

    def __init__(self, source: dict, state: ForumState, *, fetch=None, clock=None, sleep=None,
                 api_state: ForumState | None = None, before_request=None):
        self.source = load_source(source)
        self.state = state  # 缓存、在途、原帖身份：按站点与输入各自一份
        self.api = api_state or state  # backoff 与额度：真实连接之间共用，录制输入各用各的
        self.fetch = fetch or http_get
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        # 每次真正发往上游之前调用（缓存命中、限流、额度耗尽都不调用），用来按真实请求计费
        self.before_request = before_request
        self.last_waited = 0.0

    def blocked_reason(self) -> str | None:
        if self.source["purpose"] == "allowed":
            return None
        label = {"forbidden": "用途被禁止", "unknown": "用途未确认"}[self.source["purpose"]]
        return f"{label}：{self.source['purpose_note'] or '未说明'}"

    def questions_url(self, page: int, fromdate: int, todate: int | None = None) -> str:
        params = {
                "site": self.source["site"],
                "order": "desc",
                "sort": "creation",
                "fromdate": fromdate,
                "pagesize": self.source["pagesize"],
                "filter": "withbody",
                "page": page,
        }
        if todate is not None:
            params["todate"] = todate
        return f"{API_ROOT}/questions?{urllib.parse.urlencode(params)}"

    def _record(self, trigger, key, status, **fields) -> None:
        self.state.record_request(trigger=trigger, cache_key=key, status=status, **fields)

    def get(self, url: str, trigger: str) -> tuple[dict, bool]:
        """带共享缓存、在途合用、限频与退避的 GET。返回 (响应外壳, 是否来自缓存)。"""

        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        outcome, body = self.state.claim_inflight(key, self.clock(), self.source["cache_seconds"])
        if outcome == "cached":
            self._record(trigger, key, "cache_hit")
            return json.loads(body), True
        if outcome == "busy":
            # 同一地址已有在途请求：等它结束后重查缓存，不重复发请求
            deadline = self.clock() + INFLIGHT_TIMEOUT_SECONDS
            while self.state.inflight(key) and self.clock() < deadline:
                self.sleep(0.05)
            body = self.state.cached(key, self.clock(), self.source["cache_seconds"])
            if body is None:
                self._record(trigger, key, "inflight_unresolved")
                raise ForumError(f"并发的同一请求没有取得可共用的响应：{url}")
            self._record(trigger, key, "cache_hit", error="shared_inflight")
            return json.loads(body), True
        try:
            wrapper, decoded = self._request(url, trigger, key)
        except BaseException:
            self.state.release_inflight(key)
            raise
        # 只有通过校验的响应才进缓存
        self.state.store_cache(key, decoded, self.clock())
        self.state.release_inflight(key)
        return wrapper, False

    def _request(self, url: str, trigger: str, key: str) -> tuple[dict, bytes]:
        waited = 0.0
        while True:
            now = self.clock()
            if not self.api.quota_available(now, self.source["quota_retry_seconds"]):
                self._record(trigger, key, "quota_exhausted")
                raise ForumError(
                    "API 额度已用尽（quota_remaining=0），到恢复时点前停止请求"
                )
            wait = self.api.reserve_request(now, self.source["min_interval_seconds"])
            if wait <= 0:
                break
            self.sleep(wait)
            waited += wait
        if self.before_request is not None:
            try:
                self.before_request()
            except ForumError as exc:
                self._record(trigger, key, "rate_limited", error=str(exc))
                raise
        try:
            raw = self.fetch(url)
        except ForumError as exc:
            self._record(trigger, key, "fetch_error", error=str(exc))
            raise
        try:
            wrapper, decoded = parse_response(raw, url)
        except ForumError as exc:
            self._record(trigger, key, "bad_response", error=str(exc))
            raise ForumError(f"响应不可用，未缓存：{exc}") from None
        self.api.observe_response(
            self.clock(), wrapper, quota_retry_seconds=self.source['quota_retry_seconds']
        )
        self.last_waited = waited
        self._record(
            trigger, key, "ok", quota_remaining=wrapper.get("quota_remaining"),
            backoff=wrapper.get("backoff"),
        )
        return wrapper, decoded

    def fetch_window(self, trigger: str, *, now=None, keywords=None, fromdate=None,
                     todate=None) -> tuple[list[dict], dict]:
        """取 [fromdate, todate] 内的问题：共享库只记身份，返回的帖子带本次关键词的命中。

        两个界都随请求发出并由调用方冻结传入；没传时下界取 window_days 天前的 UTC 零点，
        上界取观察时刻 moment。录制输入应由调用方把 moment 设为录制自带的演示观察时刻，
        否则旧样本会因早于下界被整批拦下。
        """

        if trigger not in TRIGGERS:
            raise ForumError(f"trigger 必须是 {TRIGGERS} 之一")
        reason = self.blocked_reason()
        if reason:
            raise SourceBlocked(reason)
        words = list(keywords) if keywords is not None else self.source["keywords"]
        moment = now if now is not None else self.clock()
        fromdate = int(fromdate) if fromdate is not None else _window_start(moment, self.source["window_days"])
        todate = int(todate) if todate is not None else int(moment)
        if todate <= fromdate:
            raise ForumError("窗口上界必须晚于下界")
        observed_at = _iso(moment)
        posts: list[dict] = []
        requests = cache_hits = 0
        early = late = 0
        for page in range(1, self.source["max_pages"] + 1):
            wrapper, hit = self.get(self.questions_url(page, fromdate, _window_end(todate)), trigger)
            requests += 1
            cache_hits += int(hit)
            for item in wrapper["items"]:
                # 冻结的上下界对录制样本和网络响应一样硬检查：早于下界的旧帖和晚于上界的
                # 新帖都不进当批。接口自己也会按 fromdate 过滤，这里是第二道。
                if item["creation_date"] < fromdate:
                    early += 1
                    continue
                if item["creation_date"] > todate:
                    late += 1
                    continue
                post = _post(self.source["site"], item, words)
                post["first_time"] = self.state.see_post(
                    post["site"], post["post_id"], post["link"], observed_at=observed_at,
                    trigger=trigger,
                )
                posts.append(post)
            if not wrapper.get("has_more"):
                break
        stats = {
            "requests": requests,
            "cache_hits": cache_hits,
            "fetched": len(posts),
            "new_identity": sum(1 for p in posts if p["first_time"]),
            "observed_at": observed_at,
            "window_from": _iso(fromdate),
            "window_to": _iso(todate),
            "window_fromdate": fromdate,
            "window_todate": todate,
            "excluded_before_window": early,
            "excluded_after_window": late,
            "excluded_outside_window": early + late,
            "throttle_waited_seconds": round(self.last_waited, 3),
        }
        return posts, stats

    def summary(self, trigger: str, **extra) -> dict:
        counts = self.state.identity_counts()
        summary = {
            "status": "ok",
            "mode": "live",
            "api": f"stackexchange/{API_VERSION}",
            "trigger": trigger,
            "source": self.source["name"],
            "site": self.source["site"],
            "keywords": self.source["keywords"],
            "requests": 0,
            "cache_hits": 0,
            "fetched": 0,
            "identity_total": counts["total"],
            "max_sightings": counts["max_sightings"],
            "throttle": self.api.throttle(),
        }
        summary.update(extra)
        return summary

    def collect(self, trigger: str, *, now=None, run_id=None, keywords=None, fromdate=None,
                todate=None) -> dict:
        """取一窗并冻结到当批（run_id 默认按观察时刻生成），返回只含数量的摘要。"""

        posts, stats = self.fetch_window(trigger, now=now, keywords=keywords, fromdate=fromdate,
                                         todate=todate)
        run_id = run_id or f"{trigger}-{stats['observed_at']}"
        frozen = freeze_batch(
            self.state, run_id, posts, scout_id=self.source["name"], version_id="",
            trigger=trigger, observed_at=stats["observed_at"],
        )
        return self.summary(trigger, **stats, **frozen, run_id=run_id)


def connect(source: dict, state_path, *, fetch=None, clock=None, sleep=None) -> StackExchange:
    """按来源配置建立连接器。未适配或配置无效时先报错，不建库。"""

    source = load_source(source)
    return StackExchange(source, ForumState(state_path), fetch=fetch, clock=clock, sleep=sleep)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="论坛试点连接器（只输出数量、状态和哈希）")
    parser.add_argument("--source", required=True, help="来源配置 JSON")
    parser.add_argument("--state", required=True, help="本机状态库路径")
    parser.add_argument("--trigger", required=True, choices=TRIGGERS)
    parser.add_argument("--record", help="把摘要 JSON 追加写到这个文件")
    parser.add_argument("--window-from", help="冻结窗口下界（ISO 时间），与 --window-to 同时给出")
    parser.add_argument("--window-to", help="冻结窗口上界（ISO 时间）")
    args = parser.parse_args(argv)
    try:
        raw = json.loads(Path(args.source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "config_error", "error": str(exc)}, ensure_ascii=False))
        return 2
    try:
        connector = connect(raw, args.state)
    except UnsupportedSource as exc:
        print(json.dumps({"status": "unsupported", "error": str(exc)}, ensure_ascii=False))
        return 3
    except ForumError as exc:
        print(json.dumps({"status": "config_error", "error": str(exc)}, ensure_ascii=False))
        return 2
    bounds = {}
    if args.window_from or args.window_to:
        if not (args.window_from and args.window_to):
            print(json.dumps({"status": "config_error", "error": "--window-from 与 --window-to 须同时给出"},
                             ensure_ascii=False))
            return 2
        try:
            bounds = {"fromdate": int(_parse_iso(args.window_from).timestamp()),
                      "todate": int(_parse_iso(args.window_to).timestamp())}
        except ValueError as exc:
            print(json.dumps({"status": "config_error", "error": str(exc)}, ensure_ascii=False))
            return 2
    try:
        summary = connector.collect(args.trigger, **bounds)
    except SourceBlocked as exc:
        summary = {"status": "blocked", "reason": str(exc), "site": connector.source["site"]}
        code = 4
    except ForumError as exc:
        summary = connector.summary(args.trigger)
        summary.update(status="error", error=str(exc))
        code = 5
    else:
        code = 0
    finally:
        connector.state.close()
    if args.record:
        record = Path(args.record)
        record.parent.mkdir(parents=True, exist_ok=True)
        with record.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(summary, ensure_ascii=False) + "\n")
    print(json.dumps(summary, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
