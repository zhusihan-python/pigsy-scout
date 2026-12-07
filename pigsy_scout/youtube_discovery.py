"""路径 B · YouTube Data API v3 公开只读查询、筛选评估与到期清理。

安全与合规边界：
- 仅向官方 https://www.googleapis.com/youtube/v3 发起只读 HTTPS GET 请求，禁用所有 HTTP 重定向。
- API 密钥仅由服务端受信配置（环境变量 PIGSY_YOUTUBE_API_KEY_FILE 或启动参数）在进程内读取，
  以 X-Goog-Api-Key 请求头发送；绝不拼入 URL、绝不记录到日志或异常、绝不接受表单指定路径或端点。
- 仅读取公开视频搜索（search.list）与公开频道信息（channels.list）；不映射为博主居住地或内容类别。
- 明确区分网络/API 失败（抛 YouTubeFetchError）与合法空结果（videos_total == 0）。
- 遵循 YouTube API 数据留存期限（默认 30 天 TTL，可由 PIGSY_YOUTUBE_DATA_TTL_DAYS 覆盖），到期后清理原始数据。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

from . import creator_discovery as discovery


CONNECTOR = "youtube_public_api"
ACCESS_MODE = "youtube_data_api"
OFFICIAL_BASE_URL = "https://www.googleapis.com/youtube/v3"
KEY_FILE_ENV = "PIGSY_YOUTUBE_API_KEY_FILE"
TTL_DAYS_ENV = "PIGSY_YOUTUBE_DATA_TTL_DAYS"
DEFAULT_TTL_DAYS = 30
DEFAULT_MAX_PAGES = 2
MAX_PAGES_LIMIT = 3
PAGE_SIZE = 50
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")

DEFAULT_FILTERS = {
    "query": "",
    "seed_terms": [],
    "expansion_rules": [],
    "channel_country": [],
    "followers_min": None,
    "followers_max": None,
    "max_pages": DEFAULT_MAX_PAGES,
    "published_days": None,
}

# 多关键词探测：种子词与扩展规则的数量上限，以及扩展去重后的词表总量上限（预算硬顶）。
MAX_SEED_TERMS = 8
MAX_EXPANSION_RULES = 8
MAX_TERMS = 40
MAX_TERM_LENGTH = 200
# 仅看近期视频：search.list 的 publishedAfter 取「查询时刻向前 N 天」，本地硬顶 365 天。
MAX_PUBLISHED_DAYS = 365
SEED_PLACEHOLDER = "{seed}"
TERM_SOURCE_SEED = "种子词"
TERM_SOURCE_QUERY = "关键词"
QUOTA_EXCEEDED_REASON = "quotaExceeded"
_MULTI_RESULT_KEYS = (
    "complete",
    "unique_videos",
    "cross_term_videos",
    "reused_terms",
    "failed_terms",
    "skipped_terms",
    "terms",
)

MARK_STATUSES = (
    ("", "未标记"),
    ("follow_up", "值得跟进"),
    ("watch", "暂观察"),
    ("skip", "暂不跟进"),
)
MARK_STATUS_LABELS = dict(MARK_STATUSES)


class YouTubeError(Exception):
    """YouTube 查询或筛选配置错误基类。"""


class YouTubeConfigError(YouTubeError):
    """服务端密钥未配置或筛选条件不合法。"""


class YouTubeFetchError(YouTubeError):
    """网络、超时、重定向或 YouTube API 非 200 错误（区别于合法空结果）。"""

    def __init__(self, message: str, *, kind: str = "network", status_code: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.status_code = status_code


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁用所有 HTTP 重定向，防止密钥头或请求被转发至非官方端点。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise YouTubeFetchError(
            f"YouTube 请求收到 HTTP {code} 重定向，已按安全策略拒绝",
            kind="redirect_blocked",
            status_code=code,
        )


def default_filters() -> dict:
    return json.loads(json.dumps(DEFAULT_FILTERS))


def get_ttl_days() -> int:
    raw = (os.environ.get(TTL_DAYS_ENV) or "").strip()
    if not raw:
        return DEFAULT_TTL_DAYS
    try:
        val = int(raw)
    except ValueError:
        return DEFAULT_TTL_DAYS
    return max(1, min(30, val))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compute_expires_at(queried_at: str, ttl_days: int | None = None) -> str:
    days = get_ttl_days() if ttl_days is None else max(1, min(30, int(ttl_days)))
    dt = datetime.fromisoformat(queried_at.replace("Z", "+00:00"))
    return (dt + timedelta(days=days)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def resolve_key_file(key_file: str | None = None) -> Path | None:
    raw = (key_file or os.environ.get(KEY_FILE_ENV) or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def key_status(key_file: str | None = None) -> dict:
    """检查服务端密钥是否可用（不返回密钥内容或完整敏感路径）。"""

    path = resolve_key_file(key_file)
    if path is None:
        return {
            "configured": False,
            "reason": f"服务端未配置 YouTube API 密钥（请通过启动参数 --youtube-api-key-file 或环境变量 {KEY_FILE_ENV} 配置）",
        }
    if not path.is_file():
        return {"configured": False, "reason": "服务端配置的 YouTube API 密钥文件不存在或不可读"}
    try:
        load_api_key(key_file)
    except YouTubeConfigError as exc:
        return {"configured": False, "reason": str(exc)}
    return {"configured": True, "reason": "服务端已配置受信 YouTube Data API v3 密钥"}


def load_api_key(key_file: str | None = None) -> str:
    path = resolve_key_file(key_file)
    if path is None:
        raise YouTubeConfigError(
            f"服务端未配置 YouTube API 密钥（请通过 --youtube-api-key-file 或 {KEY_FILE_ENV} 指定只读密钥文件）"
        )
    try:
        secret = path.read_text(encoding="utf-8").strip()
    except OSError:
        raise YouTubeConfigError("服务端 YouTube API 密钥文件不可读，请检查服务端配置") from None
    if not secret:
        raise YouTubeConfigError("服务端 YouTube API 密钥文件为空")
    # 密钥将作为 HTTP header 值发送：换行或非可见 ASCII 会让底层请求构造抛错并可能回显原值，
    # 这里只报格式问题，绝不把密钥内容带进异常或日志。
    if ("\n" in secret or "\r" in secret) and len([ln for ln in secret.splitlines() if ln.strip()]) != 1:
        raise YouTubeConfigError("服务端 YouTube API 密钥文件格式无效：必须是单行密钥")
    if any(not (0x21 <= ord(ch) <= 0x7E) for ch in secret):
        raise YouTubeConfigError("服务端 YouTube API 密钥文件格式无效：含有不能作为请求头的字符")
    return secret


def _sanitize_error_text(text: str, api_key: str) -> str:
    cleaned = str(text or "")
    if api_key:
        cleaned = cleaned.replace(api_key, "[REDACTED]")
    return cleaned


def _parse_int_opt(val, label: str, *, minimum: int = 0) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        raise YouTubeConfigError(f"{label} 须为整数")
    try:
        num = int(str(val).strip().replace(",", ""))
    except ValueError:
        raise YouTubeConfigError(f"{label} 须为整数") from None
    if num < minimum:
        raise YouTubeConfigError(f"{label} 不能小于 {minimum}")
    return num


def _parse_countries(raw) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        parts = [p.strip().upper() for p in re.split(r"[,，\s]+", raw) if p.strip()]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p).strip().upper() for p in raw if str(p).strip()]
    else:
        raise YouTubeConfigError("频道公开国家格式不正确")
    seen: list[str] = []
    for code in parts:
        if not _COUNTRY_RE.match(code):
            raise YouTubeConfigError(f"频道公开国家代码「{code}」无效，请使用两位 ISO 国家代码（如 US、CA、GB）")
        if code not in seen:
            seen.append(code)
    return seen


def normalize_filters(raw: dict | None, *, require_query: bool = True) -> dict:
    """校验并标准化 YouTube 查询与筛选条件。"""

    src = dict(DEFAULT_FILTERS)
    if isinstance(raw, dict):
        src.update(raw)
    query = str(src.get("query") or "").strip()
    if len(query) > MAX_TERM_LENGTH:
        raise YouTubeConfigError("搜索关键词长度不能超过 200 字符")
    seeds = _parse_term_list(src.get("seed_terms"), "种子词", max_items=MAX_SEED_TERMS)
    rules = _parse_term_list(src.get("expansion_rules"), "扩展规则", max_items=MAX_EXPANSION_RULES)
    if seeds and query:
        raise YouTubeConfigError("种子词与旧版单关键词不能同时填写：改用多关键词时请清空「搜索关键词」")
    if rules and not seeds:
        raise YouTubeConfigError("填写扩展规则时必须至少提供一个种子词")
    for rule in rules:
        placeholders = re.findall(r"\{(\w*)\}", rule)
        if not placeholders or any(name != "seed" for name in placeholders):
            raise YouTubeConfigError(f"扩展规则「{rule}」无效：须用 {SEED_PLACEHOLDER} 代表种子词，且不含其他占位符")
    if require_query and not seeds and not query:
        raise YouTubeConfigError("请填写 YouTube 搜索关键词")
    if seeds:
        expand_terms({**src, "query": query, "seed_terms": seeds, "expansion_rules": rules})

    countries = _parse_countries(src.get("channel_country"))
    lo = _parse_int_opt(src.get("followers_min"), "订阅数下限", minimum=0)
    hi = _parse_int_opt(src.get("followers_max"), "订阅数上限", minimum=0)
    if lo is not None and hi is not None and lo > hi:
        raise YouTubeConfigError("订阅数下限不能大于上限")

    max_pages = _parse_int_opt(src.get("max_pages"), "查询页数", minimum=1)
    if max_pages is None:
        max_pages = DEFAULT_MAX_PAGES
    if max_pages > MAX_PAGES_LIMIT:
        raise YouTubeConfigError(f"单次最多查询 {MAX_PAGES_LIMIT} 页（每页 50 条视频）")
    published_days = _parse_int_opt(src.get("published_days"), "仅看近几天", minimum=1)
    if published_days is not None and published_days > MAX_PUBLISHED_DAYS:
        raise YouTubeConfigError(f"「仅看近几天」最多 {MAX_PUBLISHED_DAYS} 天")

    return {
        "query": query,
        "seed_terms": seeds,
        "expansion_rules": rules,
        "channel_country": countries,
        "followers_min": lo,
        "followers_max": hi,
        "max_pages": max_pages,
        "published_days": published_days,
    }


def published_after(filters: dict, queried_at: str) -> str:
    """按查询时刻算出 publishedAfter（RFC 3339，UTC）。未设置「仅看近几天」时返回空串，即不加时间条件。"""

    norm = normalize_filters(filters, require_query=True)
    days = norm["published_days"]
    if not days:
        return ""
    moment = datetime.fromisoformat(str(queried_at).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (moment - timedelta(days=days)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_term_list(raw, label: str, *, max_items: int) -> list[str]:
    """逗号/分号/换行分隔的文本或列表 → 去空白并按首次出现去重（大小写不敏感）的原序列表。"""

    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[\n,，;；]+", raw)]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw]
    else:
        raise YouTubeConfigError(f"{label}格式不正确")
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        if len(part) > MAX_TERM_LENGTH:
            raise YouTubeConfigError(f"{label}「{part[:40]}…」长度不能超过 {MAX_TERM_LENGTH} 字符")
        if part.casefold() in seen:
            continue
        seen.add(part.casefold())
        out.append(part)
    if len(out) > max_items:
        raise YouTubeConfigError(f"{label}最多 {max_items} 项（当前 {len(out)} 项）")
    return out


def is_multi_term(norm: dict) -> bool:
    return bool(norm.get("seed_terms"))


def expand_terms(norm: dict) -> list[dict]:
    """由关键词或「种子词 × 扩展规则」生成实际词表：原序、大小写不敏感去重，并保留每个词的来源。"""

    seeds = list(norm.get("seed_terms") or [])
    rules = list(norm.get("expansion_rules") or [])
    if not seeds:
        return [{"term": norm["query"], "sources": [TERM_SOURCE_QUERY]}]
    out: list[dict] = []
    index: dict[str, int] = {}

    def _add(term: str, source: str):
        term = term.strip()
        if len(term) > MAX_TERM_LENGTH:
            raise YouTubeConfigError(f"扩展后的词「{term[:40]}…」长度不能超过 {MAX_TERM_LENGTH} 字符")
        key = term.casefold()
        if key in index:
            if source not in out[index[key]]["sources"]:
                out[index[key]]["sources"].append(source)
            return
        index[key] = len(out)
        out.append({"term": term, "sources": [source]})

    for seed in seeds:
        _add(seed, TERM_SOURCE_SEED)
    for rule in rules:
        for seed in seeds:
            _add(rule.replace(SEED_PLACEHOLDER, seed), f"规则 {rule}")
    if len(out) > MAX_TERMS:
        raise YouTubeConfigError(f"扩展后词表共 {len(out)} 个词，超过上限 {MAX_TERMS}：请减少种子词或扩展规则")
    return out


def plan_terms(filters: dict) -> dict:
    """离线预览实际词表与请求预算：只做本地校验与计算，不读密钥、不发起任何网络请求。"""

    norm = normalize_filters(filters, require_query=True)
    expanded = expand_terms(norm)
    pages = norm["max_pages"]
    generated = len(norm["seed_terms"]) + len(norm["seed_terms"]) * len(norm["expansion_rules"])
    search_max = len(expanded) * pages
    return {
        "mode": "multi" if is_multi_term(norm) else "single",
        "seed_terms": norm["seed_terms"],
        "expansion_rules": norm["expansion_rules"],
        "terms": expanded,
        "term_count": len(expanded),
        "generated_count": generated if is_multi_term(norm) else 1,
        "duplicates_removed": max(0, generated - len(expanded)),
        "max_pages": pages,
        "page_size": PAGE_SIZE,
        "budget": {
            "search_requests_max": search_max,
            "channels_requests_max": search_max,
            "requests_max_total": 2 * search_max,
            "videos_max": search_max * PAGE_SIZE,
        },
        "query_params": canonical_query_params(norm),
    }


def canonical_query_params(filters: dict) -> dict:
    """返回用于快照绑定的规范查询参数。

    旧版单关键词仍是「关键词 + 页数」，历史快照可继续复用；多关键词绑定种子词、规则、实际词表与页数，
    任一条件变更都视为不同参数，不会误复用旧快照。
    """

    norm = normalize_filters(filters, require_query=True)
    if is_multi_term(norm):
        params = {
            "seed_terms": norm["seed_terms"],
            "expansion_rules": norm["expansion_rules"],
            "terms": [t["term"] for t in expand_terms(norm)],
            "max_pages": norm["max_pages"],
        }
    else:
        params = {"query": norm["query"], "max_pages": norm["max_pages"]}
    if norm["published_days"]:
        # 未设置时不写入该键，旧版快照的参数哈希不变
        params["published_days"] = norm["published_days"]
    return params


def _http_get_json(
    endpoint: str,
    params: dict,
    api_key: str,
    *,
    opener=None,
    timeout: float = 20.0,
    before_request=None,
) -> dict:
    if endpoint not in ("search", "channels"):
        raise YouTubeFetchError(f"不允许的 YouTube API 端点：{endpoint}", kind="invalid_endpoint")
    url = f"{OFFICIAL_BASE_URL}/{endpoint}?{urllib.parse.urlencode(params)}"
    if not url.startswith(f"{OFFICIAL_BASE_URL}/"):
        raise YouTubeFetchError("仅允许请求官方 YouTube Data API v3 HTTPS 端点", kind="invalid_endpoint")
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
    active_opener = opener if opener is not None else urllib.request.build_opener(_NoRedirectHandler())
    try:
        with active_opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            body = resp.read().decode("utf-8", errors="replace")
    except YouTubeFetchError:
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
        reason = ""
        try:
            parsed = json.loads(err_body)
            err_obj = parsed.get("error") or {}
            reason = str(err_obj.get("message") or "")
            errors = err_obj.get("errors") or []
            if errors and isinstance(errors, list) and errors[0].get("reason"):
                reason = f"{errors[0]['reason']}: {reason}" if reason else str(errors[0]["reason"])
        except Exception:
            reason = err_body[:200]
        reason = _sanitize_error_text(reason, api_key)
        # 配额用尽以 HTTP 403 quotaExceeded 返回：与普通 403 区分，调用方据此立即停止后续请求
        quota_exceeded = exc.code == 403 and QUOTA_EXCEEDED_REASON in reason
        raise YouTubeFetchError(
            f"YouTube API 请求失败（HTTP {exc.code}）：{reason or exc.reason}",
            kind="quota_exceeded" if quota_exceeded else "http_error",
            status_code=exc.code,
        ) from None
    except urllib.error.URLError as exc:
        raise YouTubeFetchError(
            f"YouTube 网络请求失败：{_sanitize_error_text(str(exc.reason), api_key)}",
            kind="network",
        ) from None
    except TimeoutError:
        raise YouTubeFetchError("YouTube API 请求超时，请稍后重试", kind="timeout") from None
    except OSError as exc:
        raise YouTubeFetchError(
            f"YouTube 网络连接异常：{_sanitize_error_text(str(exc), api_key)}",
            kind="network",
        ) from None

    if status != 200:
        raise YouTubeFetchError(f"YouTube API 返回非 200 状态：HTTP {status}", kind="http_error", status_code=status)
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise YouTubeFetchError("YouTube API 返回内容不是合法 JSON", kind="parse_error", status_code=status) from None
    if not isinstance(data, dict):
        raise YouTubeFetchError("YouTube API 返回结构异常", kind="parse_error", status_code=status)
    return data


def _now_iso(queried_at: str | None) -> str:
    return queried_at or utc_now_iso()


def _search_term(
    term: str,
    *,
    max_pages: int,
    api_key: str,
    opener,
    timeout: float,
    before_request,
    published_after: str = "",
) -> tuple[list[dict], int, int]:
    """对单个词执行 search.list 分页查询，返回（按 videoId 去重的命中、成功返回的页数、原始条数）。"""

    hits: list[dict] = []
    raw_hits = 0
    page_token = ""
    requests = 0
    for _ in range(max_pages):
        params = {
            "part": "snippet",
            "type": "video",
            "q": term,
            "maxResults": str(PAGE_SIZE),
        }
        if published_after:
            params["publishedAfter"] = published_after
        if page_token:
            params["pageToken"] = page_token
        payload = _http_get_json(
            "search",
            params,
            api_key,
            opener=opener,
            timeout=timeout,
            before_request=before_request,
        )
        requests += 1
        items = payload.get("items") or []
        if not isinstance(items, list):
            raise YouTubeFetchError("YouTube search.list 返回 items 结构异常", kind="parse_error")
        for item in items:
            if not isinstance(item, dict):
                continue
            vid = str((item.get("id") or {}).get("videoId") or "").strip()
            snippet = item.get("snippet") or {}
            cid = str(snippet.get("channelId") or "").strip()
            if not cid:
                continue
            raw_hits += 1
            if vid and all(h["video_id"] != vid for h in hits):
                hits.append(
                    {
                        "video_id": vid,
                        "channel_id": cid,
                        "title": str(snippet.get("title") or "").strip() or vid,
                        "published_at": str(snippet.get("publishedAt") or "").strip(),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "description": str(snippet.get("description") or "").strip()[:240],
                    }
                )
        page_token = str(payload.get("nextPageToken") or "").strip()
        if not page_token or not items:
            break
    return hits, requests, raw_hits


def _term_record(term: str, status: str, **extra) -> dict:
    record = {"term": term, "status": status, "observed_at": "", "search_requests": 0, "video_hits": 0}
    record.update(extra)
    return record


def _prior_terms(resume_from: dict, terms: list[str]) -> dict[str, dict]:
    """把未完成快照拆回「词 → 命中」；仅复用其中已成功的词（含成功但零命中的词），其余词都重新查询。"""

    wanted = set(terms)
    prior: dict[str, dict] = {}
    for rec in resume_from.get("terms") or []:
        if not isinstance(rec, dict) or rec.get("term") not in wanted or rec.get("status") != "ok":
            continue
        prior[rec["term"]] = {
            "hits": [],
            "observed_at": rec.get("observed_at") or "",
            "search_requests": int(rec.get("search_requests") or 0),
            "raw_hits": int(rec.get("video_hits") or 0),
        }
    for ch in resume_from.get("channels") or []:
        cid = ch.get("channel_id")
        for video in ch.get("matched_videos") or []:
            observed = video.get("observed_at") or {}
            for term in video.get("matched_terms") or []:
                entry = prior.get(term)
                if entry is None:
                    continue
                entry["observed_at"] = entry["observed_at"] or observed.get(term) or ""
                entry["hits"].append(
                    {
                        "video_id": video.get("video_id"),
                        "channel_id": cid,
                        "title": video.get("title"),
                        "published_at": video.get("published_at"),
                        "url": video.get("url"),
                        "description": video.get("description"),
                    }
                )
    return prior


def fetch_youtube_public(
    filters: dict,
    *,
    key_file: str | None = None,
    opener=None,
    timeout: float = 20.0,
    queried_at: str | None = None,
    ttl_days: int | None = None,
    before_request=None,
    resume_from: dict | None = None,
) -> dict:
    """调用官方 YouTube Data API v3（search.list + channels.list）返回标准化快照。

    多关键词时逐词 search.list 后合并：同一视频跨词只保留一条并记录全部命中词与各词观察时间，
    同一频道的多条视频都保留。某个词遇到接口错误时记为 failed 并继续下一个词；网络、超时或
    解析错误视为系统性故障，后续词记为 skipped。限流与撤权异常直接向上抛出，由调用方决定是否保留。
    resume_from 传入同一词表的未完成快照时，只重新查询其中未成功的词，已成功词复用原命中与观察时间。
    """

    norm = normalize_filters(filters, require_query=True)
    api_key = load_api_key(key_file)
    multi = is_multi_term(norm)
    now_iso = _now_iso(queried_at)
    expires_at = compute_expires_at(now_iso, ttl_days=ttl_days)
    expanded = expand_terms(norm)
    term_names = [t["term"] for t in expanded]
    prior: dict[str, dict] = {}
    if resume_from is not None:
        if not multi:
            raise YouTubeConfigError("仅多关键词查询支持按失败词续查")
        if (resume_from.get("query_params") or {}) != canonical_query_params(norm):
            raise YouTubeConfigError("用于续查的快照与当前词表或页数不一致，拒绝拼接，请重新查询")
        if resume_from.get("complete", True):
            raise YouTubeConfigError("用于续查的快照已完整，无需续查")
        # 复用的命中来自更早的观察，整体保留期限不得晚于原快照
        prior_expires = str(resume_from.get("expires_at") or "")
        if prior_expires and prior_expires < expires_at:
            expires_at = prior_expires
        prior = _prior_terms(resume_from, term_names)

    term_results: list[dict] = []
    systemic_stop = False
    for term in term_names:
        if term in prior:
            entry = prior[term]
            term_results.append(
                _term_record(
                    term,
                    "ok",
                    observed_at=entry["observed_at"] or now_iso,
                    search_requests=entry["search_requests"],
                    video_hits=entry["raw_hits"],
                    hits=entry["hits"],
                    raw_hits=entry["raw_hits"],
                    reused=True,
                )
            )
            continue
        if systemic_stop:
            term_results.append(_term_record(term, "skipped"))
            continue
        term_at = _now_iso(queried_at)
        try:
            hits, requests, raw_hits = _search_term(
                term,
                max_pages=norm["max_pages"],
                api_key=api_key,
                opener=opener,
                timeout=timeout,
                before_request=before_request,
                published_after=published_after(norm, now_iso),
            )
        except YouTubeFetchError as exc:
            if not multi:
                # 旧版单词查询保持原行为：接口失败直接抛出，绝不记成空结果
                raise
            quota_stop = exc.kind == "quota_exceeded"
            term_results.append(
                _term_record(
                    term,
                    "failed",
                    observed_at=term_at,
                    kind=exc.kind,
                    status_code=exc.status_code,
                    error=(
                        f"配额已用尽，已停止后续关键词与频道详情请求，未执行的词不计为零命中。{exc}"
                        if quota_stop
                        else str(exc)[:300]
                    ),
                )
            )
            if quota_stop:
                systemic_stop = True
            elif exc.kind != "http_error":
                systemic_stop = True
            continue
        term_results.append(
            _term_record(
                term, "ok", observed_at=term_at, search_requests=requests, video_hits=raw_hits, hits=hits, raw_hits=raw_hits
            )
        )

    videos_by_channel: dict[str, list[dict]] = {}
    channel_order: list[str] = []
    videos_total = 0
    for result in term_results:
        for hit in result.get("hits") or []:
            cid = hit["channel_id"]
            videos_total += 1
            if cid not in videos_by_channel:
                videos_by_channel[cid] = []
                channel_order.append(cid)
            existing = next((v for v in videos_by_channel[cid] if v["video_id"] == hit["video_id"]), None)
            if existing is None:
                existing = {
                    "video_id": hit["video_id"],
                    "title": hit["title"],
                    "published_at": hit["published_at"],
                    "url": hit["url"],
                    "description": hit["description"],
                }
                if multi:
                    existing.update(
                        {
                            "matched_terms": [],
                            "observed_at": {},
                            "source": "youtube search.list",
                            "source_url": hit["url"],
                        }
                    )
                videos_by_channel[cid].append(existing)
            if multi and result["term"] not in existing["matched_terms"]:
                existing["matched_terms"].append(result["term"])
                existing["observed_at"][result["term"]] = result["observed_at"]

    prior_channels: dict[str, dict] = {}
    if resume_from is not None:
        for ch in resume_from.get("channels") or []:
            # channel_missing 是配额停止时未取到的频道信息，续查时须重新请求，不能沿用占位记录
            if isinstance(ch, dict) and ch.get("channel_id") and not ch.get("channel_missing"):
                prior_channels[ch["channel_id"]] = ch

    channels_map: dict[str, dict] = {}
    channel_requests = 0
    # 配额已用尽：不再发出任何频道详情请求，命中先以 channel_missing 占位存入未完成快照
    quota_stopped = any(r.get("kind") == "quota_exceeded" for r in term_results)
    fetch_ids = [] if quota_stopped else [cid for cid in channel_order if cid not in prior_channels]
    for idx in range(0, len(fetch_ids), PAGE_SIZE):
        batch = fetch_ids[idx : idx + PAGE_SIZE]
        if not batch:
            continue
        payload = _http_get_json(
            "channels",
            {"part": "snippet,statistics", "id": ",".join(batch), "maxResults": str(PAGE_SIZE)},
            api_key,
            opener=opener,
            timeout=timeout,
            before_request=before_request,
        )
        channel_requests += 1
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            if not cid:
                continue
            snippet = item.get("snippet") or {}
            stats = item.get("statistics") or {}
            hidden = bool(stats.get("hiddenSubscriberCount"))
            sub_raw = stats.get("subscriberCount")
            subscribers: int | None = None
            if not hidden and sub_raw not in (None, ""):
                try:
                    subscribers = int(sub_raw)
                except (TypeError, ValueError):
                    subscribers = None
            country = str(snippet.get("country") or "").strip().upper() or None
            custom_url = str(snippet.get("customUrl") or "").strip()
            title = str(snippet.get("title") or "").strip() or cid
            handle = custom_url or title
            profile_url = (
                f"https://www.youtube.com/{custom_url.lstrip('/')}"
                if custom_url.startswith("@")
                else f"https://www.youtube.com/channel/{cid}"
            )
            channels_map[cid] = {
                "channel_id": cid,
                "account_key": f"youtube:{cid}",
                "handle": handle,
                "display_name": title,
                "profile_url": profile_url,
                "channel_country": country,
                "subscribers": subscribers,
                "hidden_subscriber_count": hidden,
                "video_count": _safe_int(stats.get("videoCount")),
                "view_count": _safe_int(stats.get("viewCount")),
                "matched_videos": videos_by_channel.get(cid) or [],
                "channel_observed_at": now_iso,
            }

    channels: list[dict] = []
    for cid in channel_order:
        if cid in channels_map:
            channels.append(channels_map[cid])
        elif cid in prior_channels:
            reused_channel = dict(prior_channels[cid])
            reused_channel["matched_videos"] = videos_by_channel.get(cid) or []
            channels.append(reused_channel)
        else:
            channels.append(
                {
                    "channel_id": cid,
                    "account_key": f"youtube:{cid}",
                    "handle": cid,
                    "display_name": cid,
                    "profile_url": f"https://www.youtube.com/channel/{cid}",
                    "channel_country": None,
                    "subscribers": None,
                    "hidden_subscriber_count": False,
                    "channel_missing": True,
                    "video_count": None,
                    "view_count": None,
                    "matched_videos": videos_by_channel.get(cid) or [],
                }
            )

    failed_terms = [r["term"] for r in term_results if r["status"] == "failed"]
    complete = not failed_terms and not systemic_stop
    if not multi:
        for ch in channels:
            ch.pop("channel_observed_at", None)

    all_videos = [v for cid in channel_order for v in videos_by_channel[cid]]
    search_requests = sum(int(r.get("search_requests") or 0) for r in term_results if not r.get("reused"))
    snapshot = {
        "schema_version": "youtube-public-v2" if multi else "youtube-public-v1",
        "data_class": "operational",
        "platform": "youtube",
        "queried_at": now_iso,
        "expires_at": expires_at,
        "query_params": canonical_query_params(norm),
        "api_calls": {
            "search_list": search_requests,
            "channels_list": channel_requests,
        },
        "videos_total": videos_total,
        "unique_channels": len(channels),
        "duplicate_video_hits": (
            max(0, videos_total - len(all_videos)) if multi else max(0, videos_total - len(channels))
        ),
        "channels": channels,
    }
    if multi:
        for ch in channels:
            matched: list[str] = []
            for video in ch["matched_videos"]:
                for term in video["matched_terms"]:
                    if term not in matched:
                        matched.append(term)
            ch["matched_terms"] = matched
        snapshot.update(
            {
                "complete": complete,
                "unique_videos": len(all_videos),
                "cross_term_videos": sum(1 for v in all_videos if len(v["matched_terms"]) > 1),
                "reused_terms": [r["term"] for r in term_results if r.get("reused")],
                "failed_terms": failed_terms,
                "skipped_terms": [r["term"] for r in term_results if r["status"] == "skipped"],
                "terms": [
                    {k: v for k, v in r.items() if k not in ("hits", "raw_hits")} for r in term_results
                ],
            }
        )
    return snapshot


def _safe_int(val) -> int | None:
    if val in (None, ""):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def snapshot_sha256(snapshot: dict) -> str:
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def evaluate_snapshot(snapshot: dict, filters: dict) -> dict:
    """按给定条件评估已拉取的 YouTube 频道快照，返回与路径 B 同构的三态结果。"""

    norm = normalize_filters(filters, require_query=False)
    want_countries = norm["channel_country"]
    lo = norm["followers_min"]
    hi = norm["followers_max"]

    accounts: list[dict] = []
    counts = {discovery.HIT: 0, discovery.UNKNOWN: 0, discovery.EXCLUDED: 0}
    hit_keys: list[str] = []
    excluded_by_country = 0
    excluded_by_followers = 0
    missing_country_count = 0
    hidden_subscribers_count = 0
    missing_subscribers_count = 0

    for ch in snapshot.get("channels") or []:
        checks: list[dict] = []
        gaps: list[str] = []
        worst = discovery.PASS

        def _record(field: str, label: str, state: str, detail: str, gap: str | None = None):
            nonlocal worst
            checks.append({"field": field, "label": label, "state": state, "detail": detail})
            if gap:
                gaps.append(gap)
            if discovery._WORST[state] > discovery._WORST[worst]:
                worst = state

        # 1. 频道公开国家（snippet.country，不映射为博主居住地）
        country = ch.get("channel_country")
        if want_countries:
            if not country:
                missing_country_count += 1
                _record(
                    "channel_country",
                    "频道公开国家",
                    discovery.GONE,
                    f"未公开国家（要求 {', '.join(want_countries)}）",
                    gap="频道未公开国家（snippet.country 缺失）",
                )
            elif country in want_countries:
                _record("channel_country", "频道公开国家", discovery.PASS, f"{country}（命中）")
            else:
                excluded_by_country += 1
                _record(
                    "channel_country",
                    "频道公开国家",
                    discovery.FAIL,
                    f"{country}（不在 {', '.join(want_countries)}）",
                )

        # 2. 公开订阅数（statistics.subscriberCount，3 位有效数字向下取整）
        subs = ch.get("subscribers")
        hidden = bool(ch.get("hidden_subscriber_count"))
        subscribers_status = "hidden" if hidden else ("available" if subs is not None else "not_provided")
        if lo is not None or hi is not None:
            range_desc = f"{lo if lo is not None else 0:,}–{hi if hi is not None else '不限'}"
            if hidden:
                hidden_subscribers_count += 1
                gap_msg = "频道隐藏订阅数"
                _record(
                    "followers",
                    "公开订阅数",
                    discovery.GONE,
                    f"{gap_msg}（要求 {range_desc}）",
                    gap=gap_msg,
                )
            elif subs is None:
                missing_subscribers_count += 1
                gap_msg = (
                    "未提供频道信息与公开订阅数（channels.list 未返回该频道）"
                    if ch.get("channel_missing")
                    else "未提供公开订阅数（接口未返回 subscriberCount）"
                )
                _record(
                    "followers",
                    "公开订阅数",
                    discovery.GONE,
                    f"{gap_msg}（要求 {range_desc}）",
                    gap=gap_msg,
                )
            elif (lo is not None and subs < lo) or (hi is not None and subs > hi):
                excluded_by_followers += 1
                _record(
                    "followers",
                    "公开订阅数",
                    discovery.FAIL,
                    f"{subs:,}（超出 {range_desc}）",
                )
            else:
                _record(
                    "followers",
                    "公开订阅数",
                    discovery.PASS,
                    f"{subs:,}（命中 {range_desc}，YouTube 按 3 位有效数字向下取整）",
                )

        if not checks:
            _record("query", "视频搜索命中", discovery.PASS, f"命中 {len(ch.get('matched_videos') or [])} 条视频")

        if worst == discovery.PASS:
            outcome = discovery.HIT
        elif worst == discovery.GONE:
            outcome = discovery.UNKNOWN
        else:
            outcome = discovery.EXCLUDED

        counts[outcome] += 1
        if outcome == discovery.HIT:
            hit_keys.append(ch["account_key"])

        reason_parts = [f"{c['label']}：{c['detail']}" for c in checks]
        accounts.append(
            {
                "account_key": ch["account_key"],
                "account_id": ch["channel_id"],
                "platform": "youtube",
                "handle": ch["handle"],
                "display_name": ch["display_name"],
                "profile_url": ch["profile_url"],
                "outcome": outcome,
                "reason": "；".join(reason_parts),
                "checks": checks,
                "gaps": gaps,
                "values": {
                    "channel_country": country,
                    "followers": subs,
                    "hidden_subscriber_count": hidden,
                    "subscribers_status": subscribers_status,
                    "video_count": ch.get("video_count"),
                    "view_count": ch.get("view_count"),
                },
                "matched_videos": list(ch.get("matched_videos") or []),
            }
        )

    # 命中优先、其次待核实、最后排除
    order = {discovery.HIT: 0, discovery.UNKNOWN: 1, discovery.EXCLUDED: 2}
    accounts.sort(key=lambda a: (order[a["outcome"]], -(a["values"]["followers"] or -1), a["handle"].lower()))

    return {
        "platform": "youtube",
        "queried_at": snapshot.get("queried_at") or "",
        "expires_at": snapshot.get("expires_at") or "",
        "query_params": snapshot.get("query_params") or {},
        "api_calls": snapshot.get("api_calls") or {},
        "filters": norm,
        "videos_total": int(snapshot.get("videos_total") or 0),
        "unique_channels": int(snapshot.get("unique_channels") or len(accounts)),
        "duplicate_video_hits": int(snapshot.get("duplicate_video_hits") or 0),
        "counts": counts,
        "hit_keys": hit_keys,
        "breakdown": {
            "excluded_by_country": excluded_by_country,
            "excluded_by_followers": excluded_by_followers,
            "missing_country": missing_country_count,
            "hidden_subscribers": hidden_subscribers_count,
            "missing_subscribers": missing_subscribers_count,
            "unavailable_subscribers": hidden_subscribers_count + missing_subscribers_count,
        },
        "accounts": accounts,
        # 多关键词探测的词状态随结果一起返回；旧版单词快照没有这些字段，保持原样
        **{key: snapshot[key] for key in _MULTI_RESULT_KEYS if key in snapshot},
    }


def is_expired(expires_at: str | None, now: str | None = None) -> bool:
    if not expires_at:
        return False
    now_dt = datetime.fromisoformat((now or utc_now_iso()).replace("Z", "+00:00"))
    exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    return now_dt >= exp_dt
