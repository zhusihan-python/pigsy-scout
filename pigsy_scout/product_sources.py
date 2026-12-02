"""P1 · 按市场 + 型号 / GTIN / ASIN 查询公开商品目录（Shopify Global Catalog、Amazon SP-API）。

- 不需要店铺：按市场与商品标识跨商家查询，每个报价保留来源、市场、变体、商家与证据字段。
- 精确命中只认结构化标识（Amazon `modelNumber` / `partNumber` / ASIN / GTIN）且品牌一致；标题或推断字段只算相似候选，
  候选不给价格。Shopify 目录响应没有结构化品牌 / 型号 / GTIN 字段，因此其结果一律是候选。
- 销量、库存一律「未知」，由 P2 的获授权报表提供。
- 显式回放（`replay_only`）零外联：所有请求只走 `fixtures/product-synthetic/*.json` 的合成录制样本。
- 凭据只从服务端配置读取；任何返回值、异常文本都不含密钥或令牌。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Callable
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

SHOPIFY_ENDPOINT = "https://catalog.shopify.com/api/ucp/mcp"
SHOPIFY_HOST = "catalog.shopify.com"
LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"
LWA_HOST = "api.amazon.com"
CATALOG_VERSION = "2022-04-01"
SHOPIFY_TOOL = "search_catalog"
REPLAY_TOKEN = "replay-not-a-token"  # 回放请求头占位；回放不读凭据、不碰令牌缓存
REPLAY_PROFILE = "https://example.invalid/pigsy-scout-replay-profile.json"  # 回放请求体占位；不是真实 profile
CONFIG_FILENAME = "product-sources.local.json"
FIXTURE_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "product-synthetic"
THROTTLE_SECONDS = 0.25  # SP-API 目录 / 报价类约 5 次/秒；真实模式下同一主机两次请求的最小间隔
TIMEOUT_SECONDS = 20
TOKEN_SKEW_SECONDS = 60
OFFER_ITEMS_LIMIT = 5  # 精确命中的 ASIN 最多逐个取几次报价，避免一次查询打满限频
SHOPIFY_PAGE_LIMIT = 50  # catalog.pagination.limit 上限

# 国家码（ISO 3166-1 alpha-2，UK 视同 GB）→ (marketplaceId, 区域)。来源：官方 Store Identifiers。
MARKETS = {
    "US": ("ATVPDKIKX0DER", "na"),
    "CA": ("A2EUQ1WTGCTBG2", "na"),
    "MX": ("A1AM78C64UM0Y8", "na"),
    "BR": ("A2Q3Y263D00KWC", "na"),
    "GB": ("A1F83G8C2ARO7P", "eu"),
    "IE": ("A28R8C7NBKEWEA", "eu"),
    "DE": ("A1PA6795UKMFR9", "eu"),
    "FR": ("A13V1IB3VIYZZH", "eu"),
    "IT": ("APJ6JRA9NG5V4", "eu"),
    "ES": ("A1RKKUPIHCS9HS", "eu"),
    "NL": ("A1805IZSGTT6HS", "eu"),
    "BE": ("AMEN7PMS3EDWL", "eu"),
    "SE": ("A2NODRKZP88ZB9", "eu"),
    "PL": ("A1C3SOZRARQ6R3", "eu"),
    "TR": ("A33AVAJ2PDY3EV", "eu"),
    "SA": ("A17E79C6D8DWNP", "eu"),
    "EG": ("ARBP9OOSHTCHU", "eu"),
    "ZA": ("AE08WJ6KBNBMC", "eu"),
    "AE": ("A2VIGQ35RCS4UG", "eu"),
    "IN": ("A21TJRUUN4KGV", "eu"),
    "SG": ("A19VAU5U5O7RUS", "fe"),
    "AU": ("A39IBJ37TRP1C6", "fe"),
    "JP": ("A1VC38T7YXB528", "fe"),
}
AMAZON_REGIONS = {
    "na": "sellingpartnerapi-na.amazon.com",
    "eu": "sellingpartnerapi-eu.amazon.com",
    "fe": "sellingpartnerapi-fe.amazon.com",
}
IDENTIFIER_TYPES = ("ASIN", "EAN", "GTIN", "ISBN", "JAN", "MINSAN", "SKU", "UPC")
ENV_KEYS = {
    "shopify_profile": "PIGSY_SHOPIFY_UCP_PROFILE",
    "amazon_client_id": "PIGSY_AMAZON_LWA_CLIENT_ID",
    "amazon_client_secret": "PIGSY_AMAZON_LWA_CLIENT_SECRET",
    "amazon_refresh_token": "PIGSY_AMAZON_LWA_REFRESH_TOKEN",
    "amazon_region": "PIGSY_AMAZON_REGION",
}
STATES = {
    "not_configured": "未配置",
    "live": "实时（真实数据源）",
    "replay": "回放（合成样本 · simulated）",
    "forbidden": "无权限 / 被阻断",
    "rate_limited": "限频",
    "error": "出错",
    "no_result": "确无结果",
}
DATA_CLASS = {"live": "operational", "replay": "simulated"}
MATCH_LABEL = {
    "asin": "ASIN 精确命中",
    "gtin": "GTIN 精确命中",
    "model_number": "目录 modelNumber 精确命中",
    "part_number": "目录 partNumber 精确命中",
}
_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
_GTIN_RE = re.compile(r"^[0-9]{8,14}$")
SECRETS_FIELDS = ("shopify_profile", "amazon_client_id", "amazon_client_secret", "amazon_refresh_token")


class SourceError(Exception):
    """可向页面展示的错误；文本不含密钥。"""

    def __init__(self, message: str, *, status: int = 0, code: str = "error", details: str = "", path: str = ""):
        super().__init__(message)
        self.status, self.code, self.details, self.path = status, code, details, path

    def as_dict(self) -> dict:
        out = {"code": self.code, "status": self.status, "message": str(self),
               "details": self.details, "path": self.path}
        if getattr(self, "upstream_code", ""):
            out["upstream_code"] = self.upstream_code
        return out


class AmazonError(SourceError):
    """`amazon_get` 的统一错误；`code` 取值见 PRODUCT-SOURCES.md「P1 → P3 契约」。"""


class ReplayMiss(SourceError):
    """回放样本里没有该请求；回放模式不会改走外网。"""

    def __init__(self, method: str, url: str):
        super().__init__(f"回放样本里没有这次请求（回放模式零外联，未发往真实接口）：{method} {url}", code="replay_miss",
                         path=urlpath(url))


def urlpath(url: str) -> str:
    parts = urlparse.urlsplit(url)
    return parts.path + (f"?{parts.query}" if parts.query else "")


# ---------------------------------------------------------------- 配置


@dataclass(frozen=True)
class SourceConfig:
    """服务端凭据。只读；`public()` 之外的值不得进入页面、日志或异常。"""

    shopify_profile: str = ""
    amazon_client_id: str = ""
    amazon_client_secret: str = ""
    amazon_refresh_token: str = ""
    amazon_region: str = ""

    @staticmethod
    def _clean(value) -> str:
        return (value or "").strip() if isinstance(value, str) else ""

    @classmethod
    def load(cls, *, env=None, db_path=None, project_dir=None) -> "SourceConfig":
        """环境变量优先，其次工作台库旁的本机配置文件；都缺则为未配置。"""

        values: dict = {}
        candidates = []
        if db_path is not None:
            candidates.append(Path(db_path).resolve().parent / CONFIG_FILENAME)
        if project_dir is not None:
            candidates.append(Path(project_dir).resolve() / "data" / CONFIG_FILENAME)
        for path in candidates:
            if path.is_file():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(loaded, dict):
                    for key in ENV_KEYS:
                        if not values.get(key):
                            values[key] = cls._clean(loaded.get(key))
                    break
        env = os.environ if env is None else env
        for key, env_name in ENV_KEYS.items():
            if cls._clean(env.get(env_name)):
                values[key] = cls._clean(env[env_name])
        return cls(**{k: values.get(k, "") for k in ENV_KEYS})

    @property
    def shopify_configured(self) -> bool:
        return bool(self.shopify_profile)

    def amazon_missing(self) -> tuple[str, ...]:
        return tuple(label for key, label in (
            ("amazon_client_id", "client_id"), ("amazon_client_secret", "client_secret"),
            ("amazon_refresh_token", "refresh_token")) if not getattr(self, key))

    @property
    def amazon_configured(self) -> bool:
        return not self.amazon_missing()

    def public(self) -> dict:
        """可安全展示的状态：只有「已配置 / 未配置」与配置来源名，不含任何值。"""

        return {
            "shopify": "已配置" if self.shopify_configured else "未配置",
            "amazon": "已配置" if self.amazon_configured else "未配置（缺 " + "、".join(self.amazon_missing()) + "）",
            "amazon_region_override": self.amazon_region if self.amazon_region in AMAZON_REGIONS else "",
        }


def normalize_market(raw: str) -> str:
    code = (raw or "").strip().upper()
    if code == "UK":
        code = "GB"
    if code not in MARKETS:
        raise ValueError(f"暂不支持的市场 {raw!r}；可用：" + "、".join(sorted(MARKETS)))
    return code


def amazon_host(market: str, config: SourceConfig | None = None) -> str:
    override = (config.amazon_region or "").strip().lower() if config else ""
    region = override if override in AMAZON_REGIONS else MARKETS[normalize_market(market)][1]
    return AMAZON_REGIONS[region]


# ---------------------------------------------------------------- 传输层：fetch、回放、真实 HTTP

Fetch = Callable[..., tuple]


class _NoRedirect(urlrequest.HTTPRedirectHandler):
    """任何 3xx 都不跟随：跨域重定向会把 x-amz-access-token 带到别的主机。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - 标准库签名
        return None


_urllib_opener = urlrequest.build_opener(_NoRedirect)


def urllib_fetch(method: str, url: str, *, headers: dict | None = None, body: bytes = b"",
                 timeout: float = TIMEOUT_SECONDS) -> tuple[int, dict, bytes]:
    """真实外联。只在非回放模式的实时查询里使用；不跟随重定向，3xx 原样返回给调用方按错误处理。"""

    req = urlrequest.Request(url, data=body or None, method=method, headers=headers or {})
    try:
        with _urllib_opener.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urlerror.HTTPError as exc:
        try:
            return exc.code, dict(exc.headers or {}), exc.read()
        finally:
            exc.close()  # HTTPError 持有的响应对象不关会告警；3xx（拒绝跟随）与 4xx/5xx 都走这里
    except (urlerror.URLError, OSError, TimeoutError) as exc:
        raise SourceError(f"连接失败：{type(exc).__name__}", code="network") from None


class ReplayFetch:
    """只读合成录制样本的 fetch；绝不外联。匹配规则见 PRODUCT-SOURCES.md「P1 → P3 契约」。"""

    def __init__(self, fixture_dir=FIXTURE_DIR):
        self.fixture_dir = Path(fixture_dir or FIXTURE_DIR)
        self.records: list[dict] = []
        self.misses: list[str] = []
        for path in sorted(self.fixture_dir.glob("*.json")):
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.records.extend(loaded if isinstance(loaded, list) else loaded.get("recordings", []))

    @staticmethod
    def _matches(rec: dict, method: str, url: str, body: bytes) -> bool:
        want = rec.get("request") or {}
        parts = urlparse.urlsplit(url)
        if want.get("method") != method or want.get("host") != parts.netloc or want.get("path") != parts.path:
            return False
        have = urlparse.parse_qs(parts.query, keep_blank_values=True)
        for key, value in (want.get("query") or {}).items():
            if have.get(key) != [str(value)]:
                return False
        if want.get("json") is not None:
            try:
                sent = json.loads(body.decode("utf-8") or "{}")
            except ValueError:
                return False
            for key, value in want["json"].items():  # 键可用点号表示层级，如 catalog.context.address_country
                node = sent
                for part in key.split("."):
                    node = node.get(part) if isinstance(node, dict) else None
                if node != value:
                    return False
        return True

    def __call__(self, method: str, url: str, *, headers=None, body=b"", timeout=TIMEOUT_SECONDS):
        if not self.fixture_dir.joinpath("README.md").is_file():
            raise SourceError(f"回放样本目录缺少 README.md：{self.fixture_dir}", code="replay_miss")
        for rec in self.records:
            if self._matches(rec, method, url, body):
                payload = rec.get("body", {})
                text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
                resp_headers = dict(rec.get("headers") or {"Content-Type": "application/json"})
                return int(rec.get("status", 200)), resp_headers, text.encode("utf-8")
        self.misses.append(f"{method} {urlpath(url)}")
        raise ReplayMiss(method, url)


# ---------------------------------------------------------------- Amazon：公共授权 GET

_token_lock = threading.Lock()
_token_cache: dict[tuple, tuple[float, str]] = {}
_last_request: dict[str, float] = {}


def reset_runtime_cache() -> None:
    """清空进程内的 LWA 令牌缓存与节流时间戳（测试用）。"""

    with _token_lock:
        _token_cache.clear()
        _last_request.clear()


def _throttle(host: str) -> None:
    wait = THROTTLE_SECONDS - (time.monotonic() - _last_request.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)
    _last_request[host] = time.monotonic()


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "‹已隐去›")
    return text


def _spapi_error(status: int, payload, path: str, secrets: tuple[str, ...] = ()) -> AmazonError:
    first = (payload.get("errors") or [{}])[0] if isinstance(payload, dict) else {}
    code = str(first.get("code") or "")
    message = _redact(str(first.get("message") or "Amazon SP-API 返回错误"), secrets)
    details = _redact(str(first.get("details") or ""), secrets)
    bucket = {403: "forbidden", 429: "rate_limited", 404: "not_found", 400: "bad_request"}.get(status)
    if bucket is None:
        bucket = "server_error" if status >= 500 else "invalid_response"
    if code:
        message = f"{message}（code={code}）"
    err = AmazonError(message, status=status, code=bucket, details=details, path=path)
    err.upstream_code = code  # 上游原始 errors[0].code，如 Unauthorized / QuotaExceeded；页面与 detail 原样展示
    return err


def _lwa_token(config: SourceConfig, fetch) -> str:
    """真实模式：LWA refresh_token 换 access token，进程内按 (client_id, refresh_token) 缓存。回放不经此函数。"""

    secrets = tuple(getattr(config, name) for name in SECRETS_FIELDS)
    missing = config.amazon_missing()
    if missing:
        raise AmazonError("Amazon SP-API 未配置：缺 " + "、".join(missing), code="not_configured")
    key = (config.amazon_client_id, config.amazon_refresh_token)
    with _token_lock:
        cached = _token_cache.get(key)
        if cached and cached[0] > time.time():
            return cached[1]
        body = urlparse.urlencode({
            "grant_type": "refresh_token", "refresh_token": config.amazon_refresh_token,
            "client_id": config.amazon_client_id, "client_secret": config.amazon_client_secret,
        }).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        status, _, raw = fetch("POST", LWA_TOKEN_URL, headers=headers, body=body)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = {}
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if status != 200 or not isinstance(token, str) or not token:
            err = payload.get("error", "") if isinstance(payload, dict) else ""
            desc = payload.get("error_description", "") if isinstance(payload, dict) else ""
            raise AmazonError(
                "Amazon 登录授权（LWA）换令牌失败：" + _redact(f"{err} {desc}".strip() or f"HTTP {status}", secrets),
                status=status, code="token_failed", path=LWA_TOKEN_URL)
        expires_in = payload.get("expires_in") or 3600
        ttl = float(expires_in) if isinstance(expires_in, (int, float)) and expires_in > 0 else 3600.0
        _token_cache[key] = (time.time() + max(ttl - TOKEN_SKEW_SECONDS, 30.0), token)
        return token


def amazon_get(market: str, path: str, params: dict | None = None, *, config=None, fetch=None,
               replay_only: bool = False, fixture_dir=None) -> dict:
    """公开的 Amazon 授权 GET。市场 → 区域主机 → LWA 令牌 → GET；返回已解析 JSON，非 2xx 抛 AmazonError。

    replay_only=True：只查合成样本，不读取环境变量 / 配置文件 / 令牌缓存，请求头用占位令牌，零外联。
    """

    replay = replay_only or isinstance(fetch, ReplayFetch)
    if fetch is None:
        fetch = ReplayFetch(fixture_dir) if replay else urllib_fetch
    host = amazon_host(market, None if replay else config)
    url = f"https://{host}{path}"
    if params:
        url += "?" + urlparse.urlencode({str(k): str(v) for k, v in params.items()})
    if replay:
        config, token = SourceConfig(), REPLAY_TOKEN
    else:
        config = config or SourceConfig.load()
        token = _lwa_token(config, fetch)
        _throttle(host)
    # 展示或抛出的任何上游文本都先清掉密钥与本次使用的 access token 本身
    secrets = tuple(getattr(config, name) for name in SECRETS_FIELDS) + (token,)
    try:
        status, headers, raw = fetch("GET", url, headers={"x-amz-access-token": token, "Accept": "application/json"})
    except ReplayMiss as exc:
        raise AmazonError(str(exc), code="replay_miss", path=exc.path) from None
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        payload = None
    if 300 <= status < 400:  # urllib_fetch 不跟随重定向；重定向目标可能把令牌带到别的主机
        location = urlparse.urlsplit(str((headers or {}).get("Location") or ""))
        raise AmazonError(f"Amazon SP-API 返回重定向（HTTP {status}），已拒绝跟随；目标主机 {location.netloc or '未知'}",
                          status=status, code="redirect_refused", path=path)
    if payload is None:
        raise AmazonError("Amazon SP-API 返回了无法解析的内容", status=status, code="invalid_response", path=path)
    if not 200 <= status < 300 or not isinstance(payload, dict):
        raise _spapi_error(status, payload, path, secrets)
    if payload.get("errors"):
        raise _spapi_error(status, payload, path, secrets)
    return payload


# ---------------------------------------------------------------- 查询：输入、匹配与归一化

QUERY_KEYS = ("platform", "market", "brand", "model", "gtin", "asin")
PLATFORMS = ("shopify", "amazon", "both")
OFFER_REQUIRED = ("IsFulfilledByAmazon", "ListingPrice", "Shipping", "ShippingTime", "SubCondition")  # OfferDetail 必填
OFFERS_MAX = 20  # GetOffersResult.Offers：与 Summary.TotalOfferCount 等长或 20，取较小者
SHOPIFY_PAGE_LIMIT = 50  # catalog.pagination.limit 上限


def parse_query(raw: dict) -> dict:
    """从 parse_qs 风格的映射取查询键；缺项为空字符串。平台缺省 amazon。"""

    def first(key):
        values = raw.get(key)
        if isinstance(values, (list, tuple)):  # parse_qs 风格
            values = values[0] if values else ""
        return values.strip() if isinstance(values, str) else ""

    q = {key: first(key) for key in QUERY_KEYS}
    if q["platform"] not in PLATFORMS:
        q["platform"] = "amazon"
    q["market"] = q["market"].upper()
    q["gtin"] = q["gtin"].replace("-", "").replace(" ", "")
    q["asin"] = q["asin"].upper()
    return q


def validate_query(q: dict) -> None:
    if not q["market"]:
        raise SourceError("请选择市场。", code="invalid_input")
    try:
        normalize_market(q["market"])
    except ValueError as exc:
        raise SourceError(str(exc), code="invalid_input") from None
    if q["gtin"] and not _GTIN_RE.match(q["gtin"]):
        raise SourceError("GTIN 需为 8–14 位数字。", code="invalid_input")
    if q["asin"] and not _ASIN_RE.match(q["asin"]):
        raise SourceError("ASIN 需为 10 位大写字母或数字。", code="invalid_input")
    if not (q["model"] or q["gtin"] or q["asin"]):
        raise SourceError("请至少填写型号、GTIN 或 ASIN 之一。", code="invalid_input")
    if len(q["model"]) > 100 or len(q["brand"]) > 100:
        raise SourceError("型号或品牌过长。", code="invalid_input")
    if q["platform"] != "amazon" and q["asin"] and not (q["model"] or q["gtin"]):
        raise SourceError("Shopify 目录只支持按型号 / GTIN 做文本搜索，不接受 ASIN；如只按 ASIN 查询请选 Amazon。",
                          code="invalid_input")


def _norm(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _has_token(haystack: str, token: str) -> bool:
    """完整型号作为独立片段出现（X-1 不匹配 X-10）；大小写不敏感。"""

    return bool(token) and re.search(r"(?<![0-9A-Za-z])" + re.escape(token) + r"(?![0-9A-Za-z])", haystack or "",
                                     re.IGNORECASE) is not None


def _market_entry(rows, market_id: str) -> dict:
    """summaries / identifiers 按 marketplaceId 分组：只取所查市场的那一组。"""

    for row in rows or []:
        if isinstance(row, dict) and row.get("marketplaceId") == market_id:
            return row
    return {}


def _state_of(exc: Exception) -> str:
    code = getattr(exc, "code", "")
    return {"forbidden": "forbidden", "rate_limited": "rate_limited"}.get(code, "error")


def _error_detail(exc: Exception) -> dict:
    if isinstance(exc, SourceError):
        return exc.as_dict()
    return {"code": "error", "status": 0, "message": f"处理出错：{type(exc).__name__}", "details": "", "path": ""}


def _base(q: dict, platform: str, *, replay_only: bool, market_id: str = "") -> dict:
    mode = "replay" if replay_only else "live"
    return {
        "platform": platform, "query": dict(q), "market_id": market_id, "mode": mode,
        "data_class": DATA_CLASS[mode], "state": mode, "state_label": STATES[mode],
        "message": "", "detail": {}, "exact": [], "similar": [], "requests": [],
        "sales": "未知", "stock": "未知",
    }


def _fail(res: dict, exc: Exception) -> dict:
    state = _state_of(exc)
    res.update(state=state, state_label=STATES[state], detail=_error_detail(exc), message=_error_detail(exc)["message"])
    return res


# ---- Amazon

def _amazon_search_params(q: dict, market_id: str) -> dict:
    params = {"marketplaceIds": market_id, "includedData": "summaries,identifiers,relationships"}
    if q["asin"]:
        params.update(identifiers=q["asin"], identifiersType="ASIN")
    elif q["gtin"]:
        params.update(identifiers=q["gtin"], identifiersType="GTIN")
    else:
        params.update(keywords=" ".join(part for part in (q["brand"], q["model"]) if part))
        if q["brand"]:
            params["brandNames"] = q["brand"]
    return params


def classify_amazon_item(item: dict, q: dict, market_id: str) -> dict:
    """精确命中的条件：查询给出的每个标识都与该市场下的目录数据一致，且声明了品牌时目录有品牌证据并且一致。

    任一标识矛盾（如 ASIN 相同但 modelNumber 不同）、品牌不一致、或声明了品牌却无品牌字段 → 只算相似候选。
    """

    summary = _market_entry(item.get("summaries"), market_id)
    identifiers = _market_entry(item.get("identifiers"), market_id).get("identifiers") or []
    out = {
        "asin": item.get("asin") or "", "title": summary.get("itemName") or "", "brand": summary.get("brand") or "",
        "manufacturer": summary.get("manufacturer") or "", "model_number": summary.get("modelNumber") or "",
        "part_number": summary.get("partNumber") or "", "classification": summary.get("itemClassification") or "",
        "identifiers": [f"{i.get('identifierType')}={i.get('identifier')}" for i in identifiers if isinstance(i, dict)],
        "url": "", "match": "", "basis": "", "notes": [], "offers_state": "", "offers_note": "", "offers": [],
    }
    matched, conflicts = [], []
    if q["asin"]:
        (matched if out["asin"] == q["asin"] else conflicts).append(
            ("ASIN 精确命中", f"ASIN 不一致：目录 {out['asin'] or '无'}，查询 {q['asin']}"))
    if q["gtin"]:
        found = {str(i.get("identifier")) for i in identifiers if isinstance(i, dict)}
        (matched if q["gtin"] in found else conflicts).append(
            ("GTIN 精确命中", f"目录标识里没有 GTIN {q['gtin']}（该市场：{'、'.join(sorted(found)) or '无'}）"))
    if q["model"]:
        if _norm(out["model_number"]) == _norm(q["model"]):
            matched.append(("目录 modelNumber 精确命中", ""))
        elif _norm(out["part_number"]) == _norm(q["model"]):
            matched.append(("目录 partNumber 精确命中", ""))
        else:
            conflicts.append(("", f"型号不一致：目录 modelNumber「{out['model_number']}」partNumber「{out['part_number']}」，查询 {q['model']}"))
    if q["brand"]:
        if not _norm(out["brand"]):
            out["notes"].append("声明了品牌，但该市场的目录摘要没有品牌字段：无品牌证据，只算候选")
        elif _norm(out["brand"]) != _norm(q["brand"]):
            conflicts.append(("", f"品牌不一致：目录「{out['brand']}」，查询「{q['brand']}」"))
        else:
            matched.append(("目录品牌一致", ""))
    else:
        out["notes"].append("未提供品牌：未做品牌核对")
    if matched and not conflicts and not any("无品牌证据" in n for n in out["notes"]):
        out.update(match="exact", basis="＋".join(label for label, _ in matched))
    else:
        why = ("标题含完整型号，但标题只是候选依据" if _has_token(out["title"], q["model"])
               else "关键词 / 标识返回，但型号未在该市场的结构化字段中出现")
        out.update(match="similar", basis="；".join([x for _, x in conflicts] + [why]))
    return out


def _amazon_offers(payload: dict) -> tuple[list[dict], list[str]]:
    offers, problems = [], []
    rows = payload.get("Offers")
    if not isinstance(rows, list):
        return [], ["响应缺 payload.Offers[]（缺字段）"]
    for row in rows:
        if not isinstance(row, dict):
            continue
        missing = [name for name in OFFER_REQUIRED if row.get(name) is None]
        if "SellerId" not in row:
            missing.append("SellerId")
        price = row.get("ListingPrice") if isinstance(row.get("ListingPrice"), dict) else {}
        amount, currency = price.get("Amount"), price.get("CurrencyCode")
        if not isinstance(amount, (int, float)) or isinstance(amount, bool) or not currency:
            missing.append("ListingPrice.Amount/CurrencyCode")
        fulfilled = row.get("IsFulfilledByAmazon")
        offers.append({
            "seller": f"SellerId {row['SellerId']}" if row.get("SellerId") else "未返回 SellerId",
            "seller_role": "未知（该接口不返回卖家名称，也不标明是否 Amazon 自营）",
            "price": "未知" if missing else f"{amount} {currency}",  # Amount 即主货币单位，不做换算
            "raw_amount": "" if isinstance(amount, bool) or not isinstance(amount, (int, float)) else str(amount),
            "currency": currency or "", "unit_note": "目录报价原值（主货币单位）",
            "fulfillment": "亚马逊配送（仅配送方式，不代表 Amazon 自营）" if fulfilled is True else (
                "卖家自行配送" if fulfilled is False else "未知"),
            "missing": missing,
            "extra": [f"offerType={row['offerType']}" if row.get("offerType") else "",
                      "本账号自己的报价" if row.get("MyOffer") is True else ""],
        })
        offers[-1]["extra"] = [x for x in offers[-1]["extra"] if x]
    return offers, problems


def _offers_note(payload: dict, offers: list) -> str:
    notes = []
    status = payload.get("status")
    if status is not None and status != "Success":
        notes.append(f"payload.status={status}")
    total = (payload.get("Summary") or {}).get("TotalOfferCount") if isinstance(payload.get("Summary"), dict) else None
    if isinstance(total, int) and total > len(offers):
        notes.append(f"Summary.TotalOfferCount={total}，接口最多返回 {OFFERS_MAX} 条，这里只显示返回的 {len(offers)} 条")
    if not offers:
        notes.append("该市场该 ASIN 无 New 条件报价（确无结果）")
    return "；".join(notes)


def query_amazon(q: dict, *, config: SourceConfig, replay_only: bool, fetch=None, fixture_dir=None) -> dict:
    market, market_id = normalize_market(q["market"]), MARKETS[normalize_market(q["market"])][0]
    res = _base(q, "amazon", replay_only=replay_only, market_id=market_id)
    replay = replay_only or isinstance(fetch, ReplayFetch)
    config = config or SourceConfig()
    if not replay and not config.amazon_configured:
        res.update(state="not_configured", state_label=STATES["not_configured"],
                   message="Amazon SP-API 未配置：缺 " + "、".join(config.amazon_missing()) + "。未发出任何请求。")
        return res
    common = dict(config=config, fetch=fetch, replay_only=replay_only, fixture_dir=fixture_dir)

    def step(label, path, params):
        entry = {"step": label, "method": "GET", "host": amazon_host(market, None if replay else config),
                 "path": path, "params": params, "status": None}
        res["requests"].append(entry)
        payload = amazon_get(market, path, params, **common)
        entry["status"] = "ok"
        return payload

    try:
        found = step("searchCatalogItems", f"/catalog/{CATALOG_VERSION}/items", _amazon_search_params(q, market_id))
    except Exception as exc:  # noqa: BLE001 - 归一成可展示状态
        res["requests"][-1]["status"] = "failed"
        return _fail(res, exc)
    items = found.get("items")
    if not isinstance(items, list):
        return _fail(res, SourceError("目录响应缺 items[]（缺字段），不能当作无结果", code="invalid_response"))
    if not items:
        res.update(state="no_result", state_label=STATES["no_result"],
                   message="目录按所给标识 / 关键词没有返回任何商品（确无结果）。")
        return res
    classified = [classify_amazon_item(item, q, market_id) for item in items if isinstance(item, dict)]
    res["exact"] = [c for c in classified if c["match"] == "exact"]
    res["similar"] = [c for c in classified if c["match"] == "similar"]
    for hit in res["exact"][:OFFER_ITEMS_LIMIT]:
        try:
            payload = step("getItemOffers", f"/products/pricing/v0/items/{hit['asin']}/offers",
                           {"MarketplaceId": market_id, "ItemCondition": "New"}).get("payload") or {}
        except Exception as exc:  # noqa: BLE001
            res["requests"][-1]["status"] = "failed"
            hit.update(offers_state=_state_of(exc), offers_note=_error_detail(exc)["message"], detail=_error_detail(exc))
            continue
        hit["offers"], problems = _amazon_offers(payload)
        hit["offers_note"] = "；".join(problems or [_offers_note(payload, hit["offers"])])
        hit["offers_state"] = res["state"]
    if len(res["exact"]) > OFFER_ITEMS_LIMIT:
        res["message"] = f"精确命中 {len(res['exact'])} 条，只取前 {OFFER_ITEMS_LIMIT} 条的报价。"
    if not res["exact"]:
        res["message"] = "没有精确命中：以下仅为相似候选，不提供价格等精确数值。"
    return res


# ---- Shopify

def _shopify_arguments(q: dict, profile: str) -> dict:
    """JSON-RPC 2.0 tools/call：params.name=search_catalog，params.arguments 才含 meta 与 catalog。"""

    return {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": SHOPIFY_TOOL, "arguments": {
            "meta": {"ucp-agent": {"profile": profile}},
            "catalog": {
                "query": " ".join(part for part in (q["brand"], q["model"] or q["gtin"]) if part),
                "context": {"address_country": normalize_market(q["market"])},
                "filters": {"condition": ["new"]},
                "pagination": {"limit": SHOPIFY_PAGE_LIMIT},
            },
        }},
    }


def shopify_catalog(payload: dict) -> tuple[list[dict], dict]:
    """从 tools/call 结果取 (products[], pagination{})，分页随本次响应返回。

    缺 products 键是响应不完整，不是「没有商品」。不使用任何模块级或函数级共享状态：
    ThreadingHTTPServer 下多个查询并发时，分页计数不会串到另一型号。
    """

    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            raise SourceError("Shopify 目录返回 JSON-RPC 错误：" + str(error.get("message") or "未知错误"),
                              code="forbidden" if error.get("code") == -32001 else "error",
                              details=str((error.get("data") or {}).get("code") or ""))
        raise SourceError("Shopify 目录响应既无 result 也无 error（缺字段）", code="invalid_response")
    if result.get("isError"):
        text = " ".join(str(c.get("text")) for c in result.get("content") or [] if isinstance(c, dict))
        raise SourceError("Shopify 目录工具返回错误：" + text[:300], code="error")
    catalog = result.get("structuredContent")
    if not isinstance(catalog, dict):
        catalog = None
        for part in result.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "text":
                try:
                    loaded = json.loads(part.get("text") or "")
                except ValueError:
                    continue
                if isinstance(loaded, dict):
                    catalog = loaded
                    break
        if catalog is None:
            raise SourceError("Shopify 目录响应没有 structuredContent，content 里也没有 JSON（缺字段）", code="invalid_response")
    status = (catalog.get("ucp") or {}).get("status") if isinstance(catalog.get("ucp"), dict) else None
    if status and status != "success":
        raise SourceError(f"Shopify 目录返回 ucp.status={status}", code="error")
    products = catalog.get("products")
    if not isinstance(products, list):
        raise SourceError("Shopify 目录响应缺 products[]（缺字段），不能当作没有商品", code="invalid_response")
    pagination = catalog.get("pagination") if isinstance(catalog.get("pagination"), dict) else {}
    return [p for p in products if isinstance(p, dict)], pagination


def shopify_products(payload: dict) -> list[dict]:
    """只要商品列表时的便捷封装；需要分页信息请用 shopify_catalog。"""

    return shopify_catalog(payload)[0]


def classify_shopify_product(product: dict, q: dict) -> dict:
    """Shopify 目录响应无结构化品牌 / 型号 / GTIN 字段：一律相似候选。逐个变体列出商家、可售性与链接，不给价格。"""

    title = str(product.get("title") or "")
    variants = [v for v in product.get("variants") or [] if isinstance(v, dict)]
    sellers, offers = [], []
    for var in variants:
        seller = var.get("seller") if isinstance(var.get("seller"), dict) else {}
        # 真实响应里 seller.name 可能带尾随空格（如 "Future Electronics Egypt "），去掉再展示
        name, domain = str(seller.get("name") or "").strip(), str(seller.get("domain") or "").strip()
        label = f"{name}（{domain}）" if name and domain else (name or "")
        if label:
            sellers.append(label)
        source = str(var.get("source") or "")
        availability = var.get("availability") if isinstance(var.get("availability"), dict) else {}
        available = availability.get("available")
        url = var.get("url") if isinstance(var.get("url"), str) and var["url"].startswith(("https://", "http://")) else ""
        offers.append({
            "seller": label or "未返回 seller.name",
            "seller_url": seller.get("url") if isinstance(seller.get("url"), str) else "",
            "available": "可售" if available is True else ("不可售" if available is False else "未知"),
            "source": source, "url": url,
        })
    haystack = " ".join([title, str(product.get("handle") or "")] + [str(v.get("title") or "") for v in variants])
    if q["gtin"] and not q["model"]:
        basis = "按 GTIN 文本搜索返回；响应不含 GTIN 字段，无法核实是否同一商品"
    elif _norm(title) == _norm(q["model"]):
        basis = "标题恰为该型号，但目录没有结构化料号 / 型号字段，无法核实，仍只是候选"
    elif _has_token(haystack, q["model"]):
        basis = "标题含完整型号；目录无品牌 / 型号字段，标题只是候选依据"
    else:
        basis = "文本搜索返回，标题未出现完整型号"
    if q["brand"] and not _has_token(haystack, q["brand"]):
        basis += "；标题未出现所查品牌"
    return {
        "asin": "", "title": title, "brand": "", "manufacturer": "", "model_number": "", "part_number": "",
        "classification": "Shopify 商品（按 UPID 聚合）", "identifiers": [str(product.get("id") or "")],
        "url": "", "match": "similar", "basis": basis,
        "notes": [f"{len(variants)} 个变体 / 报价方；销量与库存未知，可售性不折算成件数"],
        "offers_state": "", "offers_note": "", "offers": offers,
        "sellers": sorted(set(sellers)),
    }


def query_shopify(q: dict, *, config: SourceConfig, replay_only: bool, fetch=None, fixture_dir=None) -> dict:
    market = normalize_market(q["market"])
    res = _base(q, "shopify", replay_only=replay_only)
    replay = replay_only or isinstance(fetch, ReplayFetch)
    config = config or SourceConfig()
    if not replay and not config.shopify_configured:
        res.update(state="not_configured", state_label=STATES["not_configured"],
                   message="Shopify Global Catalog 未配置：缺本 agent 自己的 UCP profile 地址。未发出任何请求。")
        return res
    if fetch is None:
        fetch = ReplayFetch(fixture_dir) if replay else urllib_fetch
    # 真实请求带本 agent 自己的 profile；回放请求体用合成占位，不读取、不发送任何真实 profile
    profile = REPLAY_PROFILE if replay else config.shopify_profile
    body = json.dumps(_shopify_arguments(q, profile)).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    entry = {"step": "tools/call search_catalog", "method": "POST", "host": SHOPIFY_HOST, "path": "/api/ucp/mcp",
             "params": {"query": q["model"] or q["gtin"], "address_country": market}, "status": None}
    res["requests"].append(entry)
    try:
        status, _, raw = fetch("POST", SHOPIFY_ENDPOINT, headers=headers, body=body)
        entry["status"] = status
        payload = json.loads(raw.decode("utf-8")) if raw else None
        if status == 429:
            raise SourceError("Shopify 目录限频（HTTP 429），请稍后再试。", status=429, code="rate_limited")
        if status in (401, 403, 422):
            error = payload.get("error") if isinstance(payload, dict) else None
            data = (error or {}).get("data") or {} if isinstance(error, dict) else {}
            raise SourceError(
                "Shopify 目录拒绝请求（HTTP %d）：%s" % (status, (error or {}).get("message") if isinstance(error, dict) else "被阻断"),
                status=status, code="forbidden",
                details=f"{data.get('code') or ''} {data.get('content') or ''}".strip())
        if not 200 <= status < 300:
            raise SourceError(f"Shopify 目录返回 HTTP {status}" + ("（重定向，已拒绝跟随）" if 300 <= status < 400 else ""),
                              status=status, code="error")
        products, pagination = shopify_catalog(payload)
    except Exception as exc:  # noqa: BLE001
        entry["status"] = entry["status"] if entry["status"] is not None and 200 <= entry["status"] < 300 else "failed"
        return _fail(res, exc)
    if not products:
        res.update(state="no_result", state_label=STATES["no_result"], message="目录文本搜索没有返回任何商品（确无结果）。")
        return res
    res["similar"] = [classify_shopify_product(p, q) for p in products]
    res["pagination"] = {"total_count": pagination.get("total_count"), "has_next_page": bool(pagination.get("has_next_page"))}
    res["message"] = "Shopify 目录只做文本搜索，响应无结构化品牌 / 型号 / GTIN 字段：以下一律为相似候选，不提供价格。"
    if res["pagination"]["has_next_page"]:
        res["message"] += f" 结果未取全：目录共 {res['pagination']['total_count'] or '?'} 条，这里只显示前 {len(products)} 条。"
    return res


def query(raw_query: dict, *, config: SourceConfig | None = None, replay_only: bool = False, fetch=None,
          fixture_dir=None, db_path=None, project_dir=None, env=None) -> list[dict]:
    """入口：解析并校验查询，按所选平台返回结果列表（参数不合法抛 SourceError，由路由转 400）。"""

    q = parse_query(raw_query or {})
    validate_query(q)
    replay = replay_only or isinstance(fetch, ReplayFetch)
    config = config if (config is not None or replay) else SourceConfig.load(env=env, db_path=db_path, project_dir=project_dir)
    platforms = ["amazon", "shopify"] if q["platform"] == "both" else [q["platform"]]
    results = []
    for platform in platforms:
        runner = query_amazon if platform == "amazon" else query_shopify
        results.append(runner(q, config=config, replay_only=replay_only, fetch=fetch, fixture_dir=fixture_dir))
    return results
