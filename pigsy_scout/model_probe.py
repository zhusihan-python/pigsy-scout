"""首期型号探测（TI 原厂核对 + DigiKey v4 分销库存/报价 + Keepa Amazon 商品与需求信号）。

设计约束：
- 复用商品目录查询页（/product-sources）与 P2 数量证据（/product-quantities），不依赖 Amazon 卖家凭据。
- TI 公开料号原页：免费只读，允许从 /orderable-part-details/legacy/en-us/opn/<OPN> 仅在同主机 www.ti.com
  跟随一跳到 /product/<FAMILY>/part-details/<OPN>；跨主机重定向一律拒绝。系列页复核非 200/404（如 403/429/5xx）
  必须报错/标阻断，绝不当作「确无结果」。
- DigiKey Product Information v4：严格按官方 Swagger v4（2-legged client_credentials + POST /products/v4/search/keyword）。
  无凭据明确返回 not_configured 且零外联；对已公开核对的美国商品页（如 LM358DR -> .../276658）可提供人工核验链接，
  但明确禁止将网页历史缓存库存当作实时库存。支持经授权本机文件（authorized_file）走通同一套字段映射，强校验
  SearchLocaleUsed.Site 与请求市场一致、缺观测时刻显式标未知。整卷（TR）/ 剪带（CT）/ Digi-Reel 共享同一卷盘库存池，
  并列展示、严禁重复求和。
- Keepa API：严格按官方 /search?type=product 与 /product 契约，支持 gzip 解压、Keepa 分钟转 UTC、
  最小货币单位转主货币、-1/-2 判未知、key 全程脱敏。授权文件强校验 products[].domainId 与请求市场一致。
  BSR 销售排名保留原指标不折算销量；monthlySold 严格按官方「过去一月至少购买次数（按变体、下限、缺失常见）」口径，
  不作为销量点值或总件数，不得与包装件数（如 10 件装）相乘。
- 显式 --replay（replay_only=True）零外联：只读 fixtures/product-synthetic/ 样本，不读环境变量、配置文件或授权文件。
- 自带演示授权文件显式声明 data_class="simulated"：即使在普通服务下复制改名加载，界面与证据账本仍标模拟、不计运营。
- 幂等独立证据账本拆分为实体表（product_probe_evidence）与查询关联表（product_probe_evidence_queries）：
  主键含 data_class 不撞键；同一证据经料号/ASIN/GTIN 多次查到不增加独立证据数，且按任意查询键统计不误报 0。
- 传输边界按目标 (method, host, path) 记账（不含查询参数密钥与鉴权头）。
- 兼容 Python 3.11。
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import hashlib
import html as html_lib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Callable
from urllib import parse as urlparse

from . import product_sources as ps

TI_HOST = "www.ti.com"
TI_OPN_URL = "https://www.ti.com/orderable-part-details/legacy/en-us/opn/"
TI_PRODUCT_URL = "https://www.ti.com/product/"
TI_USER_AGENT = "PigsyScout/1.0 (part-verification; read-only)"

DIGIKEY_PROD_HOST = "api.digikey.com"
DIGIKEY_SANDBOX_HOST = "sandbox-api.digikey.com"
DIGIKEY_TOKEN_PATH = "/v1/oauth2/token"
DIGIKEY_KEYWORD_PATH = "/products/v4/search/keyword"
DIGIKEY_DETAILS_PATH = "/products/v4/search/{product_number}/productdetails"

# 已公开核对的无凭据人工核验路径（仅作商品页核对，绝不将网页历史缓存库存当实时）
DIGIKEY_PUBLIC_MANUAL_URLS = {
    ("texas instruments", "LM358DR", "US"): "https://www.digikey.com/en/products/detail/texas-instruments/LM358DR/276658",
}

KEEPA_HOST = "api.keepa.com"
KEEPA_SEARCH_PATH = "/search"
KEEPA_PRODUCT_PATH = "/product"
KEEPA_EPOCH_OFFSET_MINUTES = 21564000

PROBE_PLATFORMS = ("probe", "ti", "digikey", "keepa")
ALL_PLATFORMS = ps.PLATFORMS + PROBE_PLATFORMS

PROBE_ENV_KEYS = {
    "digikey_client_id": "PIGSY_DIGIKEY_CLIENT_ID",
    "digikey_client_secret": "PIGSY_DIGIKEY_CLIENT_SECRET",
    "digikey_sandbox": "PIGSY_DIGIKEY_SANDBOX",
    "digikey_authorized_file": "PIGSY_DIGIKEY_AUTHORIZED_FILE",
    "keepa_api_key": "PIGSY_KEEPA_API_KEY",
    "keepa_authorized_file": "PIGSY_KEEPA_AUTHORIZED_FILE",
}
PROBE_SECRET_FIELDS = ("digikey_client_id", "digikey_client_secret", "keepa_api_key")

PROBE_STATES = dict(ps.STATES)
PROBE_STATES["authorized_file"] = "授权文件（本地解析）"
PROBE_STATES["sandbox"] = "Sandbox 沙盒（DigiKey 官方测试环境 · simulated）"

# 市场码 → DigiKey (Site, Language, Currency)
DIGIKEY_LOCALES = {
    "US": ("US", "en", "USD"),
    "CA": ("CA", "en", "CAD"),
    "MX": ("MX", "es", "MXN"),
    "GB": ("UK", "en", "GBP"),
    "DE": ("DE", "de", "EUR"),
    "FR": ("FR", "fr", "EUR"),
    "IT": ("IT", "it", "EUR"),
    "ES": ("ES", "es", "EUR"),
    "NL": ("NL", "en", "EUR"),
    "JP": ("JP", "ja", "JPY"),
    "AU": ("AU", "en", "AUD"),
    "SG": ("SG", "en", "SGD"),
    "IN": ("IN", "en", "INR"),
}

# 市场码 → Keepa (domainId, Amazon 站点域名, 货币码, 最小货币单位除数)
KEEPA_DOMAINS = {
    "US": (1, "amazon.com", "USD", 100),
    "GB": (2, "amazon.co.uk", "GBP", 100),
    "DE": (3, "amazon.de", "EUR", 100),
    "FR": (4, "amazon.fr", "EUR", 100),
    "JP": (5, "amazon.co.jp", "JPY", 1),
    "CA": (6, "amazon.ca", "CAD", 100),
    "IT": (8, "amazon.it", "EUR", 100),
    "ES": (9, "amazon.es", "EUR", 100),
    "IN": (10, "amazon.in", "INR", 100),
    "MX": (11, "amazon.com.mx", "MXN", 100),
    "BR": (12, "amazon.com.br", "BRL", 100),
}

# 品牌规范化别名表：用于跨来源判断同一制造商（绝不把竞争对手混为一谈）
BRAND_ALIASES = {
    "ti": "texas instruments",
    "texas instruments": "texas instruments",
    "texas instruments inc": "texas instruments",
    "texas instruments inc.": "texas instruments",
    "onsemi": "onsemi",
    "on semiconductor": "onsemi",
    "st": "stmicroelectronics",
    "stmicroelectronics": "stmicroelectronics",
    "st microelectronics": "stmicroelectronics",
}

_KIT_RE = re.compile(r"\b(eval(?:uation)?|kit|evm|assortment|pack\s+of|pcs|pieces|module|board|breakout|bundle|lot\s+of)\b", re.IGNORECASE)
_PACK_COUNT_RE = re.compile(r"\b(\d+)\s*(?:pcs|pieces|pack|pk|count|units?)\b", re.IGNORECASE)
_SHARED_REEL_POOL_RE = re.compile(r"(tape\s*&\s*reel|cut\s*tape|digi-?reel)", re.IGNORECASE)

_dk_token_lock = threading.Lock()
_dk_token_cache: dict[tuple[str, str], tuple[float, str]] = {}

# 传输边界观察者：按目标 (method, host, path) 记账，不含查询参数与鉴权头
_transport_lock = threading.Lock()
_transport_observer: Callable[[dict], None] | None = None


def set_transport_observer(observer: Callable[[dict], None] | None) -> None:
    """设置传输边界观察者（用于验收审计，只传 method/host/path/scheme，不传查询参数密钥）。"""

    global _transport_observer
    with _transport_lock:
        _transport_observer = observer


def _call_transport(fetch, method: str, url: str, *, headers=None, body: bytes = b"", timeout: float = ps.TIMEOUT_SECONDS):
    """统一传输出口：仅在非 ReplayFetch 传输时按目标 host/method 记账，绝不记录查询串或密钥。"""

    if not isinstance(fetch, ps.ReplayFetch):
        with _transport_lock:
            obs = _transport_observer
        if obs is not None:
            parts = urlparse.urlsplit(url)
            obs({
                "method": method,
                "scheme": parts.scheme,
                "host": parts.netloc,
                "path": parts.path,
            })
    return fetch(method, url, headers=headers, body=body, timeout=timeout)


def reset_probe_cache() -> None:
    """清空进程内 DigiKey OAuth2 令牌缓存（测试用）。"""

    with _dk_token_lock:
        _dk_token_cache.clear()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canon_brand(name: str) -> str:
    cleaned = re.sub(r"[,\s]+", " ", str(name or "")).strip().casefold()
    return BRAND_ALIASES.get(cleaned, cleaned)


def brands_match(expected: str, actual: str) -> bool:
    if not expected or not actual:
        return False
    return canon_brand(expected) == canon_brand(actual)


def _norm_ident(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).strip().upper()


def _base_series_guess(model: str) -> str:
    """提取常见半导体基础系列前缀，仅用于判断「不同后缀」与「系列名」，绝不用于放宽精确匹配。"""

    m = re.match(r"^([A-Z]{2,5}\d{2,5})", _norm_ident(model))
    return m.group(1) if m else ""


def _norm_digikey_site(raw: str) -> str:
    code = (raw or "").strip().upper()
    return "UK" if code == "GB" else code


def _decode_body(raw: bytes, headers: dict | None = None) -> bytes:
    if not raw:
        return b""
    enc = ""
    for k, v in (headers or {}).items():
        if str(k).lower() == "content-encoding":
            enc = str(v).lower()
            break
    if "gzip" in enc or raw[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    return raw


def _format_money(minor_units, currency: str, divisor: int = 100) -> str:
    if minor_units is None or isinstance(minor_units, bool):
        return "未知"
    if not isinstance(minor_units, (int, float)):
        return "未知"
    if minor_units < 0:
        return "未知"
    val = Decimal(str(minor_units)) / Decimal(str(divisor))
    if divisor == 1:
        text = format(val.quantize(Decimal("1")), "f")
    else:
        text = format(val.quantize(Decimal("0.01")), "f")
    return f"{text} {currency}" if currency else text


def _format_decimal_price(amount, currency: str) -> str:
    if amount is None or isinstance(amount, bool) or not isinstance(amount, (int, float, str)):
        return "未知"
    try:
        dec = Decimal(str(amount))
    except Exception:  # noqa: BLE001
        return "未知"
    if dec < 0:
        return "未知"
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text} {currency}" if currency else text


def keepa_minutes_to_utc(minutes) -> str:
    """Keepa 分钟时间戳转 UTC ISO 8601：(keepaMinutes + 21564000) * 60。"""

    if minutes is None or isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        return ""
    if minutes <= 0:
        return ""
    ts = (int(minutes) + KEEPA_EPOCH_OFFSET_MINUTES) * 60
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- 配置


@dataclass(frozen=True)
class ProbeConfig:
    """型号探测服务端配置（DigiKey v4 与 Keepa）。严禁向页面或异常输出密钥。"""

    digikey_client_id: str = ""
    digikey_client_secret: str = ""
    digikey_sandbox: str = ""
    digikey_authorized_file: str = ""
    keepa_api_key: str = ""
    keepa_authorized_file: str = ""

    @staticmethod
    def _clean(value) -> str:
        return (value or "").strip() if isinstance(value, str) else ""

    @classmethod
    def load(cls, *, env=None, db_path=None, project_dir=None) -> "ProbeConfig":
        values: dict[str, str] = {}
        candidates = []
        if db_path is not None:
            candidates.append(Path(db_path).resolve().parent / ps.CONFIG_FILENAME)
        if project_dir is not None:
            candidates.append(Path(project_dir).resolve() / "data" / ps.CONFIG_FILENAME)
        for path in candidates:
            if path.is_file():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(loaded, dict):
                    for key in PROBE_ENV_KEYS:
                        if not values.get(key):
                            values[key] = cls._clean(loaded.get(key))
                    break
        env = os.environ if env is None else env
        for key, env_name in PROBE_ENV_KEYS.items():
            if cls._clean(env.get(env_name)):
                values[key] = cls._clean(env[env_name])
        return cls(**{k: values.get(k, "") for k in PROBE_ENV_KEYS})

    def digikey_missing(self) -> tuple[str, ...]:
        return tuple(label for key, label in (
            ("digikey_client_id", "client_id"),
            ("digikey_client_secret", "client_secret"),
        ) if not getattr(self, key))

    @property
    def digikey_configured(self) -> bool:
        return not self.digikey_missing()

    @property
    def digikey_use_sandbox(self) -> bool:
        return self.digikey_sandbox.lower() in ("1", "true", "yes", "sandbox")

    @property
    def digikey_host(self) -> str:
        return DIGIKEY_SANDBOX_HOST if self.digikey_use_sandbox else DIGIKEY_PROD_HOST

    @property
    def keepa_configured(self) -> bool:
        return bool(self.keepa_api_key)

    def public(self) -> dict[str, str]:
        if self.digikey_configured:
            dk = "已配置（Sandbox）" if self.digikey_use_sandbox else "已配置"
        elif self.digikey_authorized_file:
            dk = "未配置实时密钥 · 已配置本地文件"
        else:
            dk = "未配置（缺 " + "、".join(self.digikey_missing()) + "）"

        if self.keepa_configured:
            kp = "已配置"
        elif self.keepa_authorized_file:
            kp = "未配置实时密钥 · 已配置本地文件"
        else:
            kp = "未配置（缺 api_key）"

        return {
            "ti": "公开原厂页面（无需密钥）",
            "digikey": dk,
            "keepa": kp,
        }


def _load_authorized_json(path_str: str, *, source_name: str) -> tuple[dict, dict]:
    """加载经授权的本地 JSON 响应文件，返回 (payload, meta)。

    - 文件顶层若声明 data_class="simulated"，无论复制改名到哪里，一律保持 simulated，不计运营。
    - 缺 observed_at 时返回空串，由调用方显式标为「未知」，绝不用本机读取时刻冒充观测时刻。
    """

    path = Path(path_str).expanduser()
    if not path.is_file():
        raise ps.SourceError(f"{source_name} 授权文件不存在：{path.name}", code="error")
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ps.SourceError(f"{source_name} 授权文件无法解析：{type(exc).__name__}", code="invalid_response") from None
    if not isinstance(loaded, dict):
        raise ps.SourceError(f"{source_name} 授权文件根节点必须为 JSON 对象", code="invalid_response")

    raw_dc = loaded.get("data_class")
    if raw_dc is None or raw_dc == "":
        data_class = "operational"
    elif isinstance(raw_dc, str) and raw_dc.strip().lower() in ("operational", "simulated"):
        data_class = raw_dc.strip().lower()
    else:
        raise ps.SourceError(
            f"{source_name} 授权文件 data_class 非法：{raw_dc!r}（仅接受 operational / simulated）",
            code="invalid_response",
        )

    observed_at = str(loaded.get("observed_at") or "").strip() if isinstance(loaded.get("observed_at"), str) else ""
    source_note = str(loaded.get("source_note") or f"授权文件 {path.name}").strip()
    coverage = str(loaded.get("coverage") or "").strip()

    meta = {
        "file_name": path.name,
        "source_note": source_note,
        "observed_at": observed_at,
        "coverage": coverage,
        "data_class": data_class,
    }
    if isinstance(loaded.get("response"), dict):
        return loaded["response"], meta
    return loaded, meta


def _probe_base(
    q: dict,
    platform: str,
    *,
    mode: str,
    data_class: str | None = None,
    market_id: str = "",
    coverage: str = "",
    production_status: str = "",
    observed_at: str | None = None,
) -> dict:
    dc = data_class if data_class in ("operational", "simulated") else ("simulated" if mode in ("replay", "sandbox") else "operational")
    if mode == "authorized_file":
        state_label = "本地模拟样本（simulated）" if dc == "simulated" else "授权文件（本地解析 · operational）"
    else:
        state_label = PROBE_STATES.get(mode, mode)
    return {
        "platform": platform,
        "query": dict(q),
        "market_id": market_id,
        "mode": mode,
        "data_class": dc,
        "state": mode,
        "state_label": state_label,
        "production_status": production_status,
        "observed_at": utc_now() if observed_at is None else observed_at,
        "coverage": coverage,
        "message": "",
        "detail": {},
        "exact": [],
        "similar": [],
        "requests": [],
        "meta": {},
    }


def _probe_fail(res: dict, exc: Exception) -> dict:
    code = getattr(exc, "code", "")
    state = {"forbidden": "forbidden", "rate_limited": "rate_limited"}.get(code, "error")
    detail = exc.as_dict() if isinstance(exc, ps.SourceError) else {
        "code": "error", "status": 0, "message": f"处理出错：{type(exc).__name__}", "details": "", "path": ""
    }
    res.update(state=state, state_label=PROBE_STATES[state], detail=detail, message=detail["message"])
    return res


# ---------------------------------------------------------------- TI 公开原厂核对


def parse_ti_part_html(html_text: str, page_url: str, *, requested_opn: str = "") -> dict:
    """解析 TI 公开料号详情页（https://www.ti.com/product/<family>/part-details/<OPN>）。

    优先使用标准 Schema.org JSON-LD，并用 OPN=<mpn> 锚定 HTML 表格中的封装/引脚/卷盘数量/状态，
    避免把页面上相关替代型号（例如 LM358DR 页面里顺带展示的 LM358D Tube）混入当前料号。
    """

    product_ld = None
    for raw in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", html_text or "", re.S | re.I):
        try:
            obj = json.loads(raw.strip())
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("@type") == "Product":
            product_ld = obj
            break
    if not isinstance(product_ld, dict):
        return {}

    mpn = str(product_ld.get("mpn") or product_ld.get("name") or "").strip()
    brand = str(product_ld.get("brand") or "").strip()
    if isinstance(product_ld.get("brand"), dict):
        brand = str(product_ld["brand"].get("name") or "").strip()
    description = str(product_ld.get("description") or "").strip()
    offers = product_ld.get("offers") if isinstance(product_ld.get("offers"), dict) else {}
    canonical_url = str(offers.get("url") or page_url or "").strip()

    m_fam = re.search(r"/product/([^/]+)/part-details/([^/?#]+)", canonical_url or page_url or "")
    base_family = m_fam.group(1) if m_fam else ""

    pkg_match = re.search(
        r"Package\s*\|\s*Pins</span>\s*(?:<a[^>]*href=\"([^\"]*)\"[^>]*>|<span[^>]*>)\s*([^<]+)",
        html_text or "", re.S | re.I,
    )
    package_pins = re.sub(r"\s+", " ", html_lib.unescape(pkg_match.group(2))).strip() if pkg_match else ""
    package_drawing_url = ""
    if pkg_match and pkg_match.group(1):
        href = pkg_match.group(1).strip()
        package_drawing_url = f"https://{TI_HOST}{href}" if href.startswith("/") else href

    # 按 OPN 精确锚定 Package qty | Carrier，防止误读同页其他变体（如 LM358D 的 75 | TUBE）
    target_opn = mpn or requested_opn
    pack_qty = ""
    carrier = ""
    carrier_raw = ""
    if target_opn:
        pat = (
            r"carrierlookup\?OPN=" + re.escape(target_opn)
            + r"(?:&amp;|&)state=details\"[^>]*>\s*([^<]+)</a>"
        )
        cm = re.search(pat, html_text or "", re.S | re.I)
        if cm:
            carrier_raw = re.sub(r"\s+", " ", html_lib.unescape(cm.group(1))).strip()
            parts = [p.strip() for p in carrier_raw.split("|")]
            if parts:
                pack_qty = parts[0].replace(",", "")
            if len(parts) > 1:
                carrier = parts[1]

    status = ""
    st_match = re.search(r'data-part-status="([A-Z_ ]+)"|>\s*(ACTIVE|OBSOLETE|NRND|PREVIEW|LIFEBUY)\s*<', html_text or "")
    if st_match:
        status = (st_match.group(1) or st_match.group(2) or "").strip()
    elif target_opn and target_opn in (html_text or "") and "ACTIVE" in (html_text or ""):
        if re.search(r'ACTIVE_true|status["\']?\s*[:=]\s*["\']ACTIVE', html_text or ""):
            status = "ACTIVE"

    temp_match = re.search(
        r"Operating temperature range \(°C\)</span>\s*<span[^>]*>\s*([^<]+)",
        html_text or "", re.S | re.I,
    )
    operating_temp = re.sub(r"\s+", " ", html_lib.unescape(temp_match.group(1))).strip() if temp_match else ""

    ds_match = re.search(r'href="(https://www\.ti\.com/lit/gpn/[^"]+)"', html_text or "", re.I)
    datasheet_url = ds_match.group(1) if ds_match else (f"https://{TI_HOST}/lit/gpn/{base_family}" if base_family else "")

    rohs_match = re.search(r"RoHS</span>\s*<span[^>]*>\s*([^<]+)", html_text or "", re.S | re.I)
    rohs = re.sub(r"\s+", " ", html_lib.unescape(rohs_match.group(1))).strip() if rohs_match else ""

    ref_price = _format_decimal_price(offers.get("price"), str(offers.get("priceCurrency") or ""))
    avail_raw = str(offers.get("availability") or "")
    avail_note = avail_raw.rsplit("/", 1)[-1] if "/" in avail_raw else avail_raw

    return {
        "manufacturer": brand,
        "orderable_part_number": mpn,
        "base_family": base_family,
        "description": description,
        "package_pins": package_pins,
        "package_drawing_url": package_drawing_url,
        "pack_qty": pack_qty,
        "carrier": carrier,
        "carrier_raw": carrier_raw,
        "lifecycle_status": status,
        "operating_temp": operating_temp,
        "rohs": rohs,
        "url": canonical_url,
        "datasheet_url": datasheet_url,
        "reference_price": ref_price,
        "availability_schema": avail_note,
    }


def query_ti(q: dict, *, replay_only: bool, fetch=None, fixture_dir=None) -> dict:
    """核对 TI 原厂公开料号页。回放模式零外联，实时模式免密钥只读请求 www.ti.com。"""

    replay = replay_only or isinstance(fetch, ps.ReplayFetch)
    mode = "replay" if replay else "live"
    res = _probe_base(
        q, "ti", mode=mode,
        coverage="TI 原厂公开料号目录（Texas Instruments 订购料号、封装、包装与状态；原厂公开页不提供登录后的分销库存件数）",
        production_status="公开来源可实时核对（回放模式为本地样本）" if replay else "公开原厂页面（实时只读）",
    )
    model = (q.get("model") or "").strip()
    brand = (q.get("brand") or "").strip()
    if not model:
        res.update(state="no_result", state_label=PROBE_STATES["no_result"],
                   message="TI 原厂核对需要提供完整订购料号（OPN）。")
        return res

    if brand and not brands_match("Texas Instruments", brand):
        res.update(
            state="no_result",
            state_label=PROBE_STATES["no_result"],
            message=f"所查品牌为「{brand}」，TI 原厂目录仅覆盖 Texas Instruments 料号；未把其他制造商当作 TI 命中。",
        )
        return res

    if fetch is None:
        fetch = ps.ReplayFetch(fixture_dir) if replay else ps.urllib_fetch

    headers = {"User-Agent": TI_USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    opn_url = TI_OPN_URL + urlparse.quote(model, safe="")
    step1 = {"step": "ti_opn_lookup", "method": "GET", "host": TI_HOST,
             "path": urlparse.urlsplit(opn_url).path, "params": {}, "status": None}
    res["requests"].append(step1)
    try:
        status, resp_headers, raw = _call_transport(fetch, "GET", opn_url, headers=headers)
        step1["status"] = status
        final_url = opn_url
        if status in (301, 302, 303, 307, 308):
            loc = ""
            for k, v in (resp_headers or {}).items():
                if str(k).lower() == "location":
                    loc = str(v).strip()
                    break
            target = urlparse.urljoin(opn_url, loc)
            parts = urlparse.urlsplit(target)
            if parts.scheme != "https" or parts.netloc.lower() != TI_HOST or "/part-details/" not in parts.path:
                raise ps.SourceError(
                    f"TI 重定向目标超出同主机白名单（已拒绝）：{parts.netloc or '未知'}",
                    status=status, code="redirect_refused", path=parts.path,
                )
            step2 = {"step": "ti_part_details", "method": "GET", "host": TI_HOST,
                     "path": parts.path, "params": {}, "status": None}
            res["requests"].append(step2)
            status, resp_headers, raw = _call_transport(fetch, "GET", target, headers=headers)
            step2["status"] = status
            final_url = target
    except Exception as exc:  # noqa: BLE001
        res["requests"][-1]["status"] = "failed"
        return _probe_fail(res, exc)

    if status == 404:
        # 区分「TI 基础系列名（如 LM358）」「确无该料号（404）」与「系列页复核失败（403/429/5xx 等）」
        fam_url = TI_PRODUCT_URL + urlparse.quote(model, safe="")
        fam_path = urlparse.urlsplit(fam_url).path
        step_fam = {"step": "ti_family_check", "method": "GET", "host": TI_HOST,
                    "path": fam_path, "params": {}, "status": None}
        res["requests"].append(step_fam)
        try:
            f_status, _, _ = _call_transport(fetch, "GET", fam_url, headers=headers)
            step_fam["status"] = f_status
        except Exception as exc:  # noqa: BLE001
            step_fam["status"] = "failed"
            return _probe_fail(res, exc)
        if f_status == 200:
            res["similar"].append({
                "part_number": model,
                "manufacturer": "Texas Instruments",
                "base_family": model,
                "match": "similar",
                "reason_code": "series_family",
                "basis": f"「{model}」是 TI 基础产品系列页，不是完整可订购料号（OPN，如 LM358DR），只列候选",
                "url": fam_url,
                "datasheet_url": f"https://{TI_HOST}/lit/gpn/{urlparse.quote(model, safe='')}",
                "package_pins": "未知（基础系列包含多种封装）",
                "pack_qty": "",
                "carrier": "",
                "lifecycle_status": "",
                "observed_at": res["observed_at"],
            })
            res["message"] = f"「{model}」仅命中 TI 基础系列页，缺少封装/包装后缀，不是完整订购料号；请补充完整 OPN（如 LM358DR）。"
            return res
        if f_status == 404:
            res.update(state="no_result", state_label=PROBE_STATES["no_result"],
                       message=f"TI 公开料号页未找到完整订购料号或系列「{model}」（HTTP 404，确无结果）。")
            return res
        if f_status in (401, 403):
            return _probe_fail(
                res,
                ps.SourceError(f"TI 系列页复核被拒绝（HTTP {f_status}），不能当作确无结果", status=f_status, code="forbidden", path=fam_path),
            )
        if f_status == 429:
            return _probe_fail(
                res,
                ps.SourceError("TI 系列页复核限频（HTTP 429），不能当作确无结果", status=429, code="rate_limited", path=fam_path),
            )
        if 300 <= f_status < 400:
            return _probe_fail(
                res,
                ps.SourceError(f"TI 系列页复核返回非预期重定向（HTTP {f_status}），不能当作确无结果", status=f_status, code="redirect_refused", path=fam_path),
            )
        return _probe_fail(
            res,
            ps.SourceError(f"TI 系列页复核失败（HTTP {f_status}），不能当作确无结果", status=f_status, code="error", path=fam_path),
        )

    if status in (401, 403):
        return _probe_fail(res, ps.SourceError(f"TI 原厂页面拒绝访问（HTTP {status}）", status=status, code="forbidden"))
    if status == 429:
        return _probe_fail(res, ps.SourceError("TI 原厂页面限频（HTTP 429）", status=429, code="rate_limited"))
    if not 200 <= status < 300:
        return _probe_fail(res, ps.SourceError(f"TI 原厂页面返回 HTTP {status}", status=status, code="error"))

    html_text = _decode_body(raw, resp_headers).decode("utf-8", errors="replace")
    parsed = parse_ti_part_html(html_text, final_url, requested_opn=model)
    if not parsed or not parsed.get("orderable_part_number"):
        return _probe_fail(res, ps.SourceError("TI 原厂页面缺少可解析的产品结构化字段（JSON-LD）", status=status, code="invalid_response"))

    parsed["observed_at"] = res["observed_at"]
    if _norm_ident(parsed["orderable_part_number"]) == _norm_ident(model) and (
        not brand or brands_match(brand, parsed["manufacturer"])
    ):
        parsed["match"] = "exact"
        parsed["reason_code"] = "exact_opn"
        parsed["basis"] = "TI 原厂公开料号页完整 OPN 精确核对＋制造商一致"
        res["exact"].append(parsed)
    else:
        parsed["match"] = "similar"
        parsed["reason_code"] = "different_suffix"
        parsed["basis"] = f"TI 原页返回料号「{parsed['orderable_part_number']}」与所查「{model}」不一致，只列候选"
        res["similar"].append(parsed)
        res["message"] = "TI 原厂页未与所查完整料号完全一致，保留为候选。"
    return res


# ---------------------------------------------------------------- DigiKey Product Information v4


def _digikey_locale(market: str) -> tuple[str, str, str]:
    code = ps.normalize_market(market)
    return DIGIKEY_LOCALES.get(code, (code, "en", "USD"))


def _digikey_manual_url(q: dict, site: str) -> str:
    brand_key = canon_brand(q.get("brand") or "")
    model_key = _norm_ident(q.get("model") or "")
    if not brand_key and model_key == "LM358DR":
        brand_key = "texas instruments"
    return DIGIKEY_PUBLIC_MANUAL_URLS.get((brand_key, model_key, _norm_digikey_site(site)), "")


def _digikey_token(config: ProbeConfig, fetch) -> str:
    """2-legged OAuth2 client_credentials，进程内缓存；回放模式绝不调用。"""

    secrets = tuple(getattr(config, name) for name in PROBE_SECRET_FIELDS)
    missing = config.digikey_missing()
    if missing:
        raise ps.SourceError("DigiKey API 未配置：缺 " + "、".join(missing), code="not_configured")
    host = config.digikey_host
    key = (config.digikey_client_id, host)
    with _dk_token_lock:
        cached = _dk_token_cache.get(key)
        if cached and cached[0] > time.time():
            return cached[1]
        token_url = f"https://{host}{DIGIKEY_TOKEN_PATH}"
        body = urlparse.urlencode({
            "client_id": config.digikey_client_id,
            "client_secret": config.digikey_client_secret,
            "grant_type": "client_credentials",
        }).encode("utf-8")
        status, resp_headers, raw = _call_transport(
            fetch, "POST", token_url,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            body=body,
        )
        try:
            payload = json.loads(_decode_body(raw, resp_headers).decode("utf-8"))
        except ValueError:
            payload = {}
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if status != 200 or not isinstance(token, str) or not token:
            err = payload.get("error", "") if isinstance(payload, dict) else ""
            desc = payload.get("error_description") or payload.get("detail") or "" if isinstance(payload, dict) else ""
            msg = ps._redact(f"{err} {desc}".strip() or f"HTTP {status}", secrets)
            raise ps.SourceError(
                f"DigiKey OAuth2 换令牌失败：{msg}",
                status=status,
                code="forbidden" if status in (401, 403) else "error",
                path=DIGIKEY_TOKEN_PATH,
            )
        expires_in = payload.get("expires_in") or 600
        ttl = float(expires_in) if isinstance(expires_in, (int, float)) and expires_in > 0 else 600.0
        _dk_token_cache[key] = (time.time() + max(ttl - 60.0, 30.0), token)
        return token


def _digikey_error(status: int, payload, path: str, secrets: tuple[str, ...]) -> ps.SourceError:
    if isinstance(payload, dict):
        title = str(payload.get("title") or payload.get("ErrorMessage") or "")
        detail = str(payload.get("detail") or payload.get("ErrorDetails") or "")
    else:
        title, detail = "", ""
    msg = ps._redact(f"{title} {detail}".strip() or f"DigiKey API 返回 HTTP {status}", secrets)
    bucket = {401: "forbidden", 403: "forbidden", 429: "rate_limited", 404: "no_result"}.get(status, "error")
    return ps.SourceError(msg, status=status, code=bucket, details=ps._redact(detail, secrets), path=path)


def classify_digikey_product(prod: dict, q: dict, *, locale_site: str, currency: str, observed_at: str) -> dict:
    """按 DigiKey Product Information v4 `Product` Schema 归一化并分类（精确命中 vs 分类型候选）。"""

    mpn = str(prod.get("ManufacturerProductNumber") or "").strip()
    mfr_obj = prod.get("Manufacturer") if isinstance(prod.get("Manufacturer"), dict) else {}
    manufacturer = str(mfr_obj.get("Name") or "").strip()
    base_obj = prod.get("BaseProductNumber") if isinstance(prod.get("BaseProductNumber"), dict) else {}
    base_number = str(base_obj.get("Name") or "").strip()
    desc_obj = prod.get("Description") if isinstance(prod.get("Description"), dict) else {}
    description = str(desc_obj.get("ProductDescription") or desc_obj.get("DetailedDescription") or "").strip()
    detailed_desc = str(desc_obj.get("DetailedDescription") or "").strip()
    status_obj = prod.get("ProductStatus") if isinstance(prod.get("ProductStatus"), dict) else {}
    product_status = str(status_obj.get("Status") or "").strip()
    product_url = str(prod.get("ProductUrl") or "").strip()
    datasheet_url = str(prod.get("DatasheetUrl") or "").strip()

    prod_qty = prod.get("QuantityAvailable")
    if isinstance(prod_qty, bool) or not isinstance(prod_qty, int):
        prod_qty_state = "unknown"
        prod_qty_display = "未知（缺字段）"
    elif prod_qty == 0:
        prod_qty_state = "zero"
        prod_qty_display = "0 件（真实零）"
    else:
        prod_qty_state = "ok"
        prod_qty_display = f"{prod_qty:,} 件"

    mfr_pub_qty = prod.get("ManufacturerPublicQuantity")
    if isinstance(mfr_pub_qty, bool) or not isinstance(mfr_pub_qty, int):
        mfr_pub_display = "未知"
    elif mfr_pub_qty == 0:
        mfr_pub_display = "0 件（真实零）"
    else:
        mfr_pub_display = f"{mfr_pub_qty:,} 件"

    variations_out = []
    reel_pool_count = 0
    for var in prod.get("ProductVariations") or []:
        if not isinstance(var, dict):
            continue
        pkg_obj = var.get("PackageType") if isinstance(var.get("PackageType"), dict) else {}
        pkg_name = str(pkg_obj.get("Name") or "").strip() or "未标明包装"
        dk_pn = str(var.get("DigiKeyProductNumber") or "").strip()
        qty = var.get("QuantityAvailableforPackageType")
        if isinstance(qty, bool) or not isinstance(qty, int):
            qty_state, qty_display, qty_value = "unknown", "未知（缺字段）", None
        elif qty == 0:
            qty_state, qty_display, qty_value = "zero", "0 件（真实零）", 0
        else:
            qty_state, qty_display, qty_value = "ok", f"{qty:,} 件", qty

        is_marketplace = bool(var.get("MarketPlace"))
        supplier_obj = var.get("Supplier") if isinstance(var.get("Supplier"), dict) else {}
        supplier_name = str(supplier_obj.get("Name") or ("Marketplace 供应商" if is_marketplace else "DigiKey")).strip()
        shared_pool = (not is_marketplace) and bool(_SHARED_REEL_POOL_RE.search(pkg_name))
        if shared_pool:
            reel_pool_count += 1

        pricing = []
        for pb in var.get("StandardPricing") or []:
            if not isinstance(pb, dict):
                continue
            bq = pb.get("BreakQuantity")
            up = pb.get("UnitPrice")
            tp = pb.get("TotalPrice")
            if isinstance(bq, int) and not isinstance(bq, bool):
                pricing.append({
                    "break_qty": bq,
                    "unit_price": _format_decimal_price(up, currency),
                    "total_price": _format_decimal_price(tp, currency),
                })

        std_pkg = var.get("StandardPackage")
        moq = var.get("MinimumOrderQuantity")
        variations_out.append({
            "digikey_pn": dk_pn,
            "package_type": pkg_name,
            "shared_pool_group": "reel_pool" if shared_pool else ("marketplace" if is_marketplace else "standalone"),
            "shared_pool_note": "共享卷盘库存池（与 TR/CT/Digi-Reel 不重复求和）" if shared_pool else (
                "Marketplace 供应商直发（独立库存）" if is_marketplace else "独立包装库存"
            ),
            "qty_state": qty_state,
            "qty_value": qty_value,
            "qty_display": qty_display,
            "unit": "piece",
            "market": locale_site,
            "observed_at": observed_at,
            "standard_package": std_pkg if isinstance(std_pkg, int) and not isinstance(std_pkg, bool) else None,
            "moq": moq if isinstance(moq, int) and not isinstance(moq, bool) else None,
            "marketplace": is_marketplace,
            "supplier": supplier_name,
            "pricing": pricing,
        })

    want_model = (q.get("model") or "").strip()
    want_brand = (q.get("brand") or "").strip()
    norm_want = _norm_ident(want_model)
    norm_mpn = _norm_ident(mpn)
    norm_base = _norm_ident(base_number)
    brand_ok = (not want_brand) or brands_match(want_brand, manufacturer)
    is_kit = bool(_KIT_RE.search(f"{description} {detailed_desc} {mpn}"))

    if want_model and norm_mpn == norm_want and brand_ok and not is_kit:
        match = "exact"
        reason_code = "exact_mpn"
        basis = "DigiKey ManufacturerProductNumber 精确命中" + ("＋制造商一致" if want_brand else "（未指定品牌）")
    else:
        match = "similar"
        reasons = []
        reason_code = "other"
        if want_brand and not brand_ok:
            reason_code = "different_manufacturer"
            reasons.append(f"不同制造商：目录为「{manufacturer or '未知'}」，查询为「{want_brand}」")
        if is_kit:
            if reason_code == "other":
                reason_code = "kit_or_bundle"
            reasons.append("套装 / 评估板 / 多件组合：非单颗标准器件")
        if want_model and norm_mpn != norm_want:
            want_base = _base_series_guess(want_model)
            mpn_base = _base_series_guess(mpn)
            if norm_want and (norm_want == norm_base or (want_base and norm_want == want_base and mpn_base == want_base)):
                if reason_code == "other":
                    reason_code = "series_family"
                reasons.append(f"仅基础系列名「{want_model}」匹配：目录完整料号为「{mpn or '无'}」（含封装/包装后缀）")
            elif want_base and (want_base == mpn_base or want_base == norm_base):
                if reason_code == "other":
                    reason_code = "different_suffix"
                reasons.append(f"不同后缀 / 包装变体：目录完整料号「{mpn or '无'}」，查询「{want_model}」")
            else:
                reasons.append(f"料号不一致：目录「{mpn or '无'}」，查询「{want_model}」")
        basis = "；".join(reasons) or "关键词返回的相关候选"

    pool_warning = ""
    if reel_pool_count >= 2:
        pool_warning = (
            f"检测到 {reel_pool_count} 个卷盘系包装（TR / CT / Digi-Reel）共享同一库存池："
            "各包装可供数并列展示，严禁相加以免重复计算。"
        )

    return {
        "mpn": mpn,
        "manufacturer": manufacturer,
        "base_number": base_number,
        "description": description,
        "product_status": product_status,
        "url": product_url,
        "datasheet_url": datasheet_url,
        "market": locale_site,
        "currency": currency,
        "observed_at": observed_at,
        "product_qty_available": prod_qty if prod_qty_state != "unknown" else None,
        "product_qty_state": prod_qty_state,
        "product_qty_display": prod_qty_display,
        "manufacturer_public_qty": mfr_pub_display,
        "normally_stocking": prod.get("NormallyStocking"),
        "discontinued": prod.get("Discontinued"),
        "end_of_life": prod.get("EndOfLife"),
        "variations": variations_out,
        "pool_warning": pool_warning,
        "match": match,
        "reason_code": reason_code,
        "basis": basis,
    }


def parse_digikey_response(
    payload: dict,
    q: dict,
    *,
    fallback_site: str,
    fallback_currency: str,
    observed_at: str,
    require_locale_site: str = "",
) -> tuple[list[dict], list[dict], dict]:
    """解析 DigiKey v4 KeywordResponse 或 ProductDetails，返回 (exact, similar, meta)。

    当 require_locale_site 非空（授权文件模式）时，强校验 SearchLocaleUsed.Site 与请求市场一致，
    禁止把 US 记录/USD 币种错套到其他市场。
    """

    if not isinstance(payload, dict):
        raise ps.SourceError("DigiKey 响应不是 JSON 对象", code="invalid_response")

    locale_used = payload.get("SearchLocaleUsed") if isinstance(payload.get("SearchLocaleUsed"), dict) else {}
    raw_site = str(locale_used.get("Site") or "").strip()
    if require_locale_site:
        if not raw_site:
            raise ps.SourceError(
                f"DigiKey 授权文件缺少 SearchLocaleUsed.Site，无法核对是否属于请求市场 {require_locale_site}，已拒绝",
                code="invalid_response",
            )
        if _norm_digikey_site(raw_site) != _norm_digikey_site(require_locale_site):
            raise ps.SourceError(
                f"DigiKey 授权文件站点为 {raw_site}，与请求市场 {require_locale_site} 不符，已拒绝套用",
                code="invalid_response",
            )
    site = raw_site or fallback_site or "US"
    currency = str(locale_used.get("Currency") or fallback_currency or "USD")

    raw_products: list[dict] = []
    if "Product" in payload and isinstance(payload.get("Product"), dict):
        raw_products.append(payload["Product"])
    else:
        has_exact = "ExactMatches" in payload
        has_prods = "Products" in payload
        if not has_exact and not has_prods:
            raise ps.SourceError("DigiKey 响应缺 ExactMatches / Products 字段（缺字段，不能当作无结果）", code="invalid_response")
        if has_exact and not isinstance(payload.get("ExactMatches"), list):
            raise ps.SourceError("DigiKey 响应 ExactMatches 不是列表（缺字段）", code="invalid_response")
        if has_prods and not isinstance(payload.get("Products"), list):
            raise ps.SourceError("DigiKey 响应 Products 不是列表（缺字段）", code="invalid_response")
        seen_keys: set[tuple[str, str]] = set()
        for src_list in (payload.get("ExactMatches") or [], payload.get("Products") or []):
            for item in src_list:
                if not isinstance(item, dict):
                    continue
                k = (
                    _norm_ident(str(item.get("ManufacturerProductNumber") or "")),
                    canon_brand(str((item.get("Manufacturer") or {}).get("Name") or "")),
                )
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                raw_products.append(item)

    classified = [classify_digikey_product(p, q, locale_site=site, currency=currency, observed_at=observed_at) for p in raw_products]
    exact = [c for c in classified if c["match"] == "exact"]
    similar = [c for c in classified if c["match"] != "exact"]
    meta = {
        "locale_site": site,
        "currency": currency,
        "products_count": payload.get("ProductsCount", len(raw_products)),
    }
    return exact, similar, meta


def query_digikey(q: dict, *, config: ProbeConfig | None = None, replay_only: bool = False, fetch=None, fixture_dir=None) -> dict:
    """查询 DigiKey Product Information v4（支持实时 OAuth2、授权文件离线解析、回放零外联）。"""

    market = ps.normalize_market(q["market"])
    site, lang, currency = _digikey_locale(market)
    replay = replay_only or isinstance(fetch, ps.ReplayFetch)
    config = ProbeConfig() if replay else (config or ProbeConfig())
    manual_url = _digikey_manual_url(q, site)

    if replay:
        mode = "replay"
        dk_data_class = "simulated"
        prod_status = "生产状态：待验（仅回放合成样本，零外联，尚无 DigiKey 生产凭据）"
    elif config.digikey_configured and config.digikey_use_sandbox:
        mode = "sandbox"
        dk_data_class = "simulated"
        prod_status = "生产状态：待验（DigiKey Sandbox 沙盒测试环境，非生产实时库存，不计入运营）"
    elif config.digikey_configured:
        mode = "live"
        dk_data_class = "operational"
        prod_status = "已配置 DigiKey 生产凭据"
    elif config.digikey_authorized_file:
        mode = "authorized_file"
        dk_data_class = "operational"
        prod_status = "生产状态：待验（当前为本地文件离线解析，零外联）"
    else:
        res = _probe_base(
            q, "digikey", mode="live", market_id=site,
            coverage=f"DigiKey {site} 分销目录与库存快照（单位：piece，需 OAuth2 凭据或授权导出文件）",
            production_status="生产状态：待验（未配置 DigiKey API 凭据）",
        )
        res.update(
            state="not_configured",
            state_label=PROBE_STATES["not_configured"],
            message="DigiKey Product Information v4 未配置：缺 " + "、".join(config.digikey_missing())
                    + "。未发出任何请求；可配置官方 OAuth2 凭据或经授权的导出 JSON 文件。",
        )
        if manual_url:
            res["meta"]["manual_verify_url"] = manual_url
            res["meta"]["manual_verify_note"] = "无 API 凭据时可人工核验已公开核对的 DigiKey 商品页（不得将网页历史缓存库存当作实时库存）。"
        return res

    if mode == "authorized_file":
        res = _probe_base(
            q, "digikey", mode="authorized_file", data_class="operational", market_id=site,
            coverage=f"DigiKey {site}（{currency}）本地文件离线解析；同一卷盘池（TR/CT/Digi-Reel）并列展示不重复求和",
            production_status=prod_status,
            observed_at="未知",
        )
        res["requests"].append({
            "step": "digikey_authorized_file", "method": "FILE", "host": "local",
            "path": Path(config.digikey_authorized_file).name, "params": {"site": site, "currency": currency}, "status": "ok",
        })
        try:
            payload, meta = _load_authorized_json(config.digikey_authorized_file, source_name="DigiKey")
            dc = meta["data_class"]
            res["data_class"] = dc
            res["state_label"] = "本地模拟样本（simulated）" if dc == "simulated" else "授权文件（本地解析 · operational）"
            res["production_status"] = (
                "生产状态：待验（文件显式声明为模拟样本 simulated，不计入运营数据）"
                if dc == "simulated"
                else "生产状态：待验（授权文件离线解析，实时接口待验）"
            )
            # 缺观测时刻必须显式标为「未知」，不得回退到当前读取时刻
            res["observed_at"] = meta["observed_at"] if meta["observed_at"] else "未知"
            if meta.get("coverage"):
                res["coverage"] = meta["coverage"]
            exact, similar, parsed_meta = parse_digikey_response(
                payload, q,
                fallback_site=site, fallback_currency=currency,
                observed_at=res["observed_at"],
                require_locale_site=site,
            )
            parsed_meta["source_note"] = meta["source_note"]
        except Exception as exc:  # noqa: BLE001
            res["requests"][-1]["status"] = "failed"
            return _probe_fail(res, exc)
    else:
        cov = (
            f"DigiKey Sandbox（{DIGIKEY_SANDBOX_HOST} · {site}/{currency}）官方沙盒测试数据（区别于零外联回放，不计入运营）"
            if mode == "sandbox"
            else f"DigiKey {site}（{currency}）授权分销目录与包装级库存；同一卷盘池（TR/CT/Digi-Reel）并列展示不重复求和"
        )
        res = _probe_base(
            q, "digikey", mode=mode, data_class=dk_data_class, market_id=site,
            coverage=cov,
            production_status=prod_status,
        )
        if fetch is None:
            fetch = ps.ReplayFetch(fixture_dir) if replay else ps.urllib_fetch
        host = DIGIKEY_PROD_HOST if replay else config.digikey_host
        url = f"https://{host}{DIGIKEY_KEYWORD_PATH}"
        keywords = (q.get("model") or q.get("gtin") or "").strip()
        if not keywords:
            res.update(state="no_result", state_label=PROBE_STATES["no_result"], message="DigiKey 查询需要型号或 GTIN。")
            return res
        req_body = {"Keywords": keywords, "Limit": 10, "Offset": 0}
        step = {
            "step": "digikey_keyword_search", "method": "POST", "host": host,
            "path": DIGIKEY_KEYWORD_PATH,
            "params": {"Keywords": keywords, "LocaleSite": site, "LocaleCurrency": currency},
            "status": None,
        }
        res["requests"].append(step)
        try:
            if replay:
                token, client_id, secrets = ps.REPLAY_TOKEN, "replay-client-id", ()
            else:
                token = _digikey_token(config, fetch)
                client_id = config.digikey_client_id
                secrets = tuple(getattr(config, name) for name in PROBE_SECRET_FIELDS) + (token,)
            headers = {
                "Authorization": f"Bearer {token}",
                "X-DIGIKEY-Client-Id": client_id,
                "X-DIGIKEY-Locale-Site": site,
                "X-DIGIKEY-Locale-Language": lang,
                "X-DIGIKEY-Locale-Currency": currency,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            status, resp_headers, raw = _call_transport(
                fetch, "POST", url, headers=headers, body=json.dumps(req_body).encode("utf-8"),
            )
            step["status"] = status
            if 300 <= status < 400:
                raise ps.SourceError(
                    f"DigiKey API 返回重定向（HTTP {status}），已拒绝跟随",
                    status=status, code="redirect_refused", path=DIGIKEY_KEYWORD_PATH,
                )
            decoded = _decode_body(raw, resp_headers)
            try:
                payload = json.loads(decoded.decode("utf-8")) if decoded else None
            except ValueError:
                payload = None
            if not 200 <= status < 300:
                raise _digikey_error(status, payload, DIGIKEY_KEYWORD_PATH, secrets)
            exact, similar, parsed_meta = parse_digikey_response(
                payload, q, fallback_site=site, fallback_currency=currency, observed_at=res["observed_at"],
            )
        except Exception as exc:  # noqa: BLE001
            step["status"] = "failed"
            return _probe_fail(res, exc)

    if manual_url:
        parsed_meta.setdefault("manual_verify_url", manual_url)
        parsed_meta.setdefault("manual_verify_note", "已公开核对的 DigiKey 美国商品页链接（不得将网页历史缓存库存当作实时库存）。")
    res["meta"] = parsed_meta
    res["exact"] = exact
    res["similar"] = similar
    if not exact and not similar:
        res.update(state="no_result", state_label=PROBE_STATES["no_result"],
                   message="DigiKey 目录按所给型号未返回任何商品（确无结果）。")
    elif not exact:
        res["message"] = "DigiKey 没有完整料号精确命中：以下仅为候选（已逐条标明系列名 / 后缀 / 制造商 / 套装差异）。"
    return res


# ---------------------------------------------------------------- Keepa（Amazon 商品与需求信号）


def _keepa_domain(market: str) -> tuple[int, str, str, int]:
    code = ps.normalize_market(market)
    if code not in KEEPA_DOMAINS:
        raise ps.SourceError(f"Keepa 暂不支持市场 {market}", code="invalid_input")
    return KEEPA_DOMAINS[code]


def _stat_at(arr, idx: int):
    if isinstance(arr, list) and len(arr) > idx:
        return arr[idx]
    return None


def _keepa_rank_display(rank_val) -> tuple[str, int | None]:
    if rank_val is None or isinstance(rank_val, bool) or not isinstance(rank_val, int) or rank_val <= 0:
        return "未知", None
    return f"#{rank_val:,}", rank_val


def _keepa_count_display(val) -> tuple[str, str, int | None]:
    """区分 Keepa 计数中的 -2/-1/None（未知）、0（真实零）与正整数。"""

    if val is None or isinstance(val, bool) or not isinstance(val, int) or val < 0:
        return "unknown", "未知", None
    if val == 0:
        return "zero", "0（真实零）", 0
    return "ok", str(val), val


def classify_keepa_product(prod: dict, q: dict, *, domain_host: str, currency: str, divisor: int, fallback_observed: str) -> dict:
    """按 Keepa Product Object + Statistics Object 契约归一化并严格区分有型号依据 ASIN 与候选。"""

    asin = str(prod.get("asin") or "").strip()
    title = str(prod.get("title") or "").strip()
    brand = str(prod.get("brand") or "").strip()
    manufacturer = str(prod.get("manufacturer") or "").strip()
    part_number = str(prod.get("partNumber") or "").strip()
    model_field = str(prod.get("model") or "").strip()
    eans = [str(x) for x in (prod.get("eanList") or []) if x]
    upcs = [str(x) for x in (prod.get("upcList") or []) if x]
    gtins = [str(x) for x in (prod.get("gtinList") or []) if x]
    all_codes = sorted(set(eans + upcs + gtins))

    pkg_qty = prod.get("packageQuantity")
    num_items = prod.get("numberOfItems")
    pkg_count = pkg_qty if isinstance(pkg_qty, int) and not isinstance(pkg_qty, bool) and pkg_qty > 0 else None
    item_count = num_items if isinstance(num_items, int) and not isinstance(num_items, bool) and num_items > 0 else None
    title_pack_match = _PACK_COUNT_RE.search(title)
    title_pack_hint = int(title_pack_match.group(1)) if title_pack_match else None

    if pkg_count and item_count and pkg_count != item_count:
        pack_display = f"packageQuantity={pkg_count} / numberOfItems={item_count} 件"
    elif pkg_count:
        pack_display = f"{pkg_count} 件/包（packageQuantity）"
    elif item_count:
        pack_display = f"{item_count} 件/包（numberOfItems）"
    elif title_pack_hint:
        pack_display = f"未知（标题提及 {title_pack_hint} 件装，未见结构化包装数）"
    else:
        pack_display = "未知"

    observed_at = keepa_minutes_to_utc(prod.get("lastUpdate")) or fallback_observed or "未知"

    stats = prod.get("stats") if isinstance(prod.get("stats"), dict) else {}
    current = stats.get("current") if isinstance(stats.get("current"), list) else []
    avg30 = stats.get("avg30") if isinstance(stats.get("avg30"), list) else []
    avg90 = stats.get("avg90") if isinstance(stats.get("avg90"), list) else []
    min_arr = stats.get("min") if isinstance(stats.get("min"), list) else []
    max_arr = stats.get("max") if isinstance(stats.get("max"), list) else []

    def _minmax_price(arr, idx):
        entry = _stat_at(arr, idx)
        if isinstance(entry, list) and len(entry) >= 2:
            return _format_money(entry[1], currency, divisor)
        return "未知"

    buybox_price = _format_money(stats.get("buyBoxPrice"), currency, divisor)
    buybox_shipping = _format_money(stats.get("buyBoxShipping"), currency, divisor)
    new_current = _format_money(_stat_at(current, 1), currency, divisor)
    amazon_current = _format_money(_stat_at(current, 0), currency, divisor)
    new_avg30 = _format_money(_stat_at(avg30, 1), currency, divisor)
    new_avg90 = _format_money(_stat_at(avg90, 1), currency, divisor)
    new_min = _minmax_price(min_arr, 1)
    new_max = _minmax_price(max_arr, 1)

    bb_seller = stats.get("buyBoxSellerId")
    bb_is_amazon = stats.get("buyBoxIsAmazon")
    bb_is_fba = stats.get("buyBoxIsFBA")
    if bb_seller in (None, "", "-1", "-2"):
        buybox_seller_display = "无 Buy Box 卖家（被抑制或无在售报价）" if bb_seller == "-1" else "未知"
    else:
        flags = []
        if bb_is_amazon is True:
            flags.append("Amazon 自营")
        if bb_is_fba is True:
            flags.append("FBA 配送")
        elif bb_is_fba is False:
            flags.append("FBM 自配送")
        suffix = f"（{' / '.join(flags)}）" if flags else ""
        buybox_seller_display = f"SellerId {bb_seller}{suffix}"

    sellers_list = []
    for offer in prod.get("offers") or []:
        if not isinstance(offer, dict):
            continue
        sid = str(offer.get("sellerId") or "").strip()
        if not sid:
            continue
        o_flags = []
        if offer.get("isAmazon") is True:
            o_flags.append("Amazon")
        if offer.get("isFBA") is True:
            o_flags.append("FBA")
        elif offer.get("isFBA") is False:
            o_flags.append("FBM")
        sellers_list.append(f"{sid}({'/'.join(o_flags)})" if o_flags else sid)

    bsr_cur_display, bsr_cur_val = _keepa_rank_display(_stat_at(current, 3))
    bsr_avg30_display, _ = _keepa_rank_display(_stat_at(avg30, 3))
    bsr_avg90_display, _ = _keepa_rank_display(_stat_at(avg90, 3))
    rank_ref = prod.get("salesRankReference")
    rank_ref_str = str(rank_ref) if isinstance(rank_ref, int) and rank_ref > 0 else "未返回主类目节点"

    drops30_state, drops30_display, drops30_val = _keepa_count_display(stats.get("salesRankDrops30"))
    drops90_state, drops90_display, drops90_val = _keepa_count_display(stats.get("salesRankDrops90"))

    # Keepa 官方 monthlySold：Amazon 过去一月「至少购买次数」档位下限（按变体、缺失常见）；
    # 不作为销量点值或总件数，严禁与包装件数（如 10 件装）相乘。
    monthly_sold_raw = prod.get("monthlySold")
    if monthly_sold_raw is None or isinstance(monthly_sold_raw, bool) or not isinstance(monthly_sold_raw, int) or monthly_sold_raw < 0:
        ms_state = "unknown"
        ms_display = "未知（该 ASIN / 变体未披露月购档位，缺失常见）"
        ms_val = None
    elif monthly_sold_raw == 0:
        ms_state = "zero"
        ms_display = "0（真实零）"
        ms_val = 0
    else:
        ms_state = "ok"
        ms_display = f"至少 {monthly_sold_raw} 次购买 / 过去一月（下限 · 按变体）"
        ms_val = monthly_sold_raw

    total_offers_state, total_offers_display, total_offers_val = _keepa_count_display(stats.get("totalOfferCount"))
    fba_offers_state, fba_offers_display, _ = _keepa_count_display(stats.get("offerCountFBA"))
    fbm_offers_state, fbm_offers_display, _ = _keepa_count_display(stats.get("offerCountFBM"))

    want_model = (q.get("model") or "").strip()
    want_brand = (q.get("brand") or "").strip()
    want_asin = (q.get("asin") or "").strip()
    want_gtin = (q.get("gtin") or "").strip()

    matched = []
    conflicts = []
    reason_code = "other"

    if want_asin:
        if asin == want_asin:
            matched.append("ASIN 一致")
        else:
            conflicts.append(f"ASIN 不一致：返回「{asin}」，查询「{want_asin}」")
    if want_gtin:
        if want_gtin in all_codes:
            matched.append("GTIN/EAN/UPC 精确一致")
        else:
            conflicts.append(f"标识列表无 GTIN {want_gtin}")
    if want_model:
        nw = _norm_ident(want_model)
        if _norm_ident(part_number) == nw:
            matched.append("Keepa partNumber 精确命中")
        elif _norm_ident(model_field) == nw:
            matched.append("Keepa model 精确命中")
        else:
            want_base = _base_series_guess(want_model)
            have_pn = part_number or model_field
            if not have_pn:
                reason_code = "missing_model_evidence"
                conflicts.append("缺少结构化 partNumber / model 字段（仅标题文本提及不可作为精确依据）")
            elif want_base and _norm_ident(have_pn) == want_base:
                reason_code = "series_family"
                conflicts.append(f"仅基础系列名「{have_pn}」，缺少完整料号后缀「{want_model}」")
            elif want_base and _base_series_guess(have_pn) == want_base:
                reason_code = "different_suffix"
                conflicts.append(f"不同后缀：结构化料号「{have_pn}」，查询「{want_model}」")
            else:
                conflicts.append(f"型号不一致：结构化料号「{have_pn}」，查询「{want_model}」")

    if want_brand:
        effective_brand = brand or manufacturer
        if not effective_brand:
            if reason_code == "other":
                reason_code = "missing_brand"
            conflicts.append("缺少结构化 brand / manufacturer 字段：无品牌证据")
        elif not (brands_match(want_brand, brand) or brands_match(want_brand, manufacturer)):
            reason_code = "different_manufacturer"
            conflicts.append(f"品牌/制造商不一致：返回「{effective_brand}」，查询「{want_brand}」")
        else:
            matched.append("品牌/制造商一致")

    is_module_or_kit = bool(re.search(r"\b(module|board|breakout|kit|assortment|amplifier\s+board)\b", title, re.I))
    if is_module_or_kit and want_model:
        if reason_code == "other":
            reason_code = "kit_or_bundle"
        conflicts.append("商品标题为模块/开发板/套装，非标准原厂单颗器件")

    if matched and not conflicts:
        match = "exact"
        reason_code = "exact_structured"
        basis = "＋".join(matched)
    else:
        match = "similar"
        if not conflicts:
            conflicts.append("仅关键词搜索返回，缺少结构化型号依据")
        basis = "；".join(conflicts)

    return {
        "asin": asin,
        "url": f"https://www.{domain_host}/dp/{asin}" if asin else "",
        "market_host": domain_host,
        "title": title,
        "brand": brand,
        "manufacturer": manufacturer,
        "part_number": part_number,
        "model_field": model_field,
        "identifiers": all_codes,
        "package_quantity": pkg_count,
        "number_of_items": item_count,
        "pack_display": pack_display,
        "observed_at": observed_at,
        "seller_buybox": buybox_seller_display,
        "sellers": sellers_list,
        "price_history": {
            "currency": currency,
            "buybox_price": buybox_price,
            "buybox_shipping": buybox_shipping,
            "new_current": new_current,
            "amazon_current": amazon_current,
            "new_avg30": new_avg30,
            "new_avg90": new_avg90,
            "new_min": new_min,
            "new_max": new_max,
            "window_note": "Keepa stats 统计窗口（30天 / 90天 / 历史极值；-1/-2 已记为未知）",
        },
        "demand_signals": {
            "bsr_current": bsr_cur_display,
            "bsr_current_value": bsr_cur_val,
            "bsr_avg30": bsr_avg30_display,
            "bsr_avg90": bsr_avg90_display,
            "bsr_category_id": rank_ref_str,
            "bsr_note": "Amazon 销售排名（BSR 原指标，保留原值，不折算为销量）",
            "rank_drops_30": drops30_display,
            "rank_drops_30_state": drops30_state,
            "rank_drops_30_value": drops30_val,
            "rank_drops_90": drops90_display,
            "rank_drops_90_state": drops90_state,
            "rank_drops_90_value": drops90_val,
            "rank_drops_note": "Keepa 30/90 天 BSR 排名下降次数（活跃度代理信号，非实售件数）",
            "monthly_sold_state": ms_state,
            "monthly_sold_display": ms_display,
            "monthly_sold_value": ms_val,
            "monthly_sold_method": (
                "Keepa 官方 monthlySold 对应 Amazon 过去一月「至少购买次数」档位下限（按变体、缺失常见）；"
                "不作为销量点值或总件数，不得与包装件数（如 10 件装）相乘。"
            ),
            "total_offers_state": total_offers_state,
            "total_offers_display": total_offers_display,
            "total_offers_value": total_offers_val,
            "fba_offers_state": fba_offers_state,
            "fba_offers_display": fba_offers_display,
            "fbm_offers_state": fbm_offers_state,
            "fbm_offers_display": fbm_offers_display,
        },
        "match": match,
        "reason_code": reason_code,
        "basis": basis,
    }


def parse_keepa_response(
    payload: dict,
    q: dict,
    *,
    domain_host: str,
    currency: str,
    divisor: int,
    observed_at: str,
    expected_domain_id: int | None = None,
) -> tuple[list[dict], list[dict], dict]:
    """解析 Keepa `/search` 或 `/product` 响应。

    当 expected_domain_id 非空（授权文件模式）时，强校验每条 products[].domainId 与请求市场一致，
    禁止将其他市场记录套用至当前市场/币种。
    """

    if not isinstance(payload, dict):
        raise ps.SourceError("Keepa 响应不是 JSON 对象", code="invalid_response")
    if isinstance(payload.get("error"), dict):
        err = payload["error"]
        msg = f"{err.get('type') or ''} {err.get('message') or ''}".strip() or "Keepa 返回错误"
        raise ps.SourceError(msg, code="error", details=str(err.get("details") or ""))
    products = payload.get("products")
    if not isinstance(products, list):
        raise ps.SourceError("Keepa 响应缺 products[] 字段（缺字段，不能当作查无匹配）", code="invalid_response")

    if expected_domain_id is not None:
        top_dom = payload.get("domainId")
        if top_dom is not None and top_dom != expected_domain_id:
            raise ps.SourceError(
                f"Keepa 授权文件顶层 domainId={top_dom} 与请求市场 domain={expected_domain_id} 不符，已拒绝套用",
                code="invalid_response",
            )
        for idx, prod in enumerate(products):
            if not isinstance(prod, dict):
                continue
            p_dom = prod.get("domainId")
            if isinstance(p_dom, bool) or not isinstance(p_dom, int):
                raise ps.SourceError(
                    f"Keepa 授权文件第 {idx + 1} 条商品缺少 domainId，无法核对请求市场 domain={expected_domain_id}，已拒绝",
                    code="invalid_response",
                )
            if p_dom != expected_domain_id:
                raise ps.SourceError(
                    f"Keepa 授权文件商品 {prod.get('asin') or idx + 1} 的 domainId={p_dom} 与请求市场 domain={expected_domain_id} 不符，已拒绝套用",
                    code="invalid_response",
                )

    classified = [
        classify_keepa_product(p, q, domain_host=domain_host, currency=currency, divisor=divisor, fallback_observed=observed_at)
        for p in products if isinstance(p, dict)
    ]
    exact = [c for c in classified if c["match"] == "exact"]
    similar = [c for c in classified if c["match"] != "exact"]
    meta = {
        "domain_host": domain_host,
        "currency": currency,
        "tokens_left": payload.get("tokensLeft"),
        "tokens_consumed": payload.get("tokensConsumed"),
        "refill_rate": payload.get("refillRate"),
    }
    return exact, similar, meta


def query_keepa(q: dict, *, config: ProbeConfig | None = None, replay_only: bool = False, fetch=None, fixture_dir=None) -> dict:
    """查询 Keepa API（Amazon 商品、历史价格、包装数量与需求信号）。支持实时、授权文件、回放零外联。"""

    domain_id, domain_host, currency, divisor = _keepa_domain(q["market"])
    replay = replay_only or isinstance(fetch, ps.ReplayFetch)
    config = ProbeConfig() if replay else (config or ProbeConfig())

    if replay:
        mode = "replay"
        prod_status = "生产状态：待验（仅回放合成样本，尚无 Keepa 订阅密钥）"
    elif config.keepa_configured:
        mode = "live"
        prod_status = "已配置 Keepa API 密钥"
    elif config.keepa_authorized_file:
        mode = "authorized_file"
        prod_status = "生产状态：待验（当前为本地文件离线解析，零外联）"
    else:
        res = _probe_base(
            q, "keepa", mode="live", market_id=f"domain={domain_id} ({domain_host})",
            coverage=f"Keepa {domain_host} 商品、历史价格、BSR 排名与月购档位（需付费 API 订阅密钥或授权导出文件）",
            production_status="生产状态：待验（未配置 Keepa API 密钥）",
        )
        res.update(
            state="not_configured",
            state_label=PROBE_STATES["not_configured"],
            message="Keepa API 未配置：缺 api_key。未发出任何请求；可配置订阅密钥或经授权的导出 JSON 文件。",
        )
        return res

    if mode == "authorized_file":
        res = _probe_base(
            q, "keepa", mode="authorized_file", data_class="operational",
            market_id=f"domain={domain_id} ({domain_host})",
            coverage=f"Keepa {domain_host} 本地文件离线解析（BSR 保留原指标；monthlySold 为过去一月至少购买次数下限）",
            production_status=prod_status,
            observed_at="未知",
        )
        res["requests"].append({
            "step": "keepa_authorized_file", "method": "FILE", "host": "local",
            "path": Path(config.keepa_authorized_file).name, "params": {"domain": domain_id}, "status": "ok",
        })
        try:
            payload, meta = _load_authorized_json(config.keepa_authorized_file, source_name="Keepa")
            dc = meta["data_class"]
            res["data_class"] = dc
            res["state_label"] = "本地模拟样本（simulated）" if dc == "simulated" else "授权文件（本地解析 · operational）"
            res["production_status"] = (
                "生产状态：待验（文件显式声明为模拟样本 simulated，不计入运营数据）"
                if dc == "simulated"
                else "生产状态：待验（授权文件离线解析，实时接口待验）"
            )
            # 缺观测时刻必须显式标为「未知」，不得回退到当前读取时刻
            res["observed_at"] = meta["observed_at"] if meta["observed_at"] else "未知"
            if meta.get("coverage"):
                res["coverage"] = meta["coverage"]
            exact, similar, parsed_meta = parse_keepa_response(
                payload, q,
                domain_host=domain_host, currency=currency, divisor=divisor,
                observed_at=res["observed_at"],
                expected_domain_id=domain_id,
            )
            parsed_meta["source_note"] = meta["source_note"]
        except Exception as exc:  # noqa: BLE001
            res["requests"][-1]["status"] = "failed"
            return _probe_fail(res, exc)
    else:
        res = _probe_base(
            q, "keepa", mode=mode, market_id=f"domain={domain_id} ({domain_host})",
            coverage=f"Keepa {domain_host} 商品历史价格、包装数、BSR 排名（原指标）与过去一月至少购买次数下限（按变体、缺失常见）",
            production_status=prod_status,
        )
        if fetch is None:
            fetch = ps.ReplayFetch(fixture_dir) if replay else ps.urllib_fetch
        api_key = ps.REPLAY_TOKEN if replay else config.keepa_api_key
        secrets = () if replay else (config.keepa_api_key,)
        if q.get("asin"):
            path = KEEPA_PRODUCT_PATH
            params = {"key": api_key, "domain": str(domain_id), "asin": q["asin"], "stats": "90", "offers": "20"}
            step_name = "keepa_product_by_asin"
        elif q.get("gtin"):
            path = KEEPA_PRODUCT_PATH
            params = {"key": api_key, "domain": str(domain_id), "code": q["gtin"], "stats": "90", "offers": "20"}
            step_name = "keepa_product_by_code"
        else:
            term = " ".join(p for p in (q.get("brand"), q.get("model")) if p).strip()
            path = KEEPA_SEARCH_PATH
            params = {"key": api_key, "domain": str(domain_id), "type": "product", "term": term, "stats": "90"}
            step_name = "keepa_product_search"

        safe_params = {k: ("‹已隐去›" if k == "key" else v) for k, v in params.items()}
        step = {"step": step_name, "method": "GET", "host": KEEPA_HOST, "path": path, "params": safe_params, "status": None}
        res["requests"].append(step)
        url = f"https://{KEEPA_HOST}{path}?{urlparse.urlencode(params)}"
        try:
            status, resp_headers, raw = _call_transport(
                fetch, "GET", url, headers={"Accept": "application/json", "Accept-Encoding": "gzip"},
            )
            step["status"] = status
            if 300 <= status < 400:
                raise ps.SourceError(f"Keepa API 返回重定向（HTTP {status}），已拒绝跟随", status=status, code="redirect_refused", path=path)
            decoded = _decode_body(raw, resp_headers)
            try:
                payload = json.loads(decoded.decode("utf-8")) if decoded else None
            except ValueError:
                payload = None
            if status == 402:
                err_msg = ""
                if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
                    err_msg = str(payload["error"].get("message") or "")
                raise ps.SourceError(
                    ps._redact(f"Keepa 无访问权 / 订阅未生效（HTTP 402）：{err_msg or 'Payment Required'}", secrets),
                    status=402, code="forbidden", path=path,
                )
            if status == 429:
                raise ps.SourceError("Keepa 令牌余额不足 / 限频（HTTP 429），请等待令牌补充。", status=429, code="rate_limited", path=path)
            if not 200 <= status < 300:
                err_msg = ""
                if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
                    err_msg = str(payload["error"].get("message") or "")
                raise ps.SourceError(
                    ps._redact(f"Keepa API 返回 HTTP {status}：{err_msg or '请求失败'}", secrets),
                    status=status, code="error", path=path,
                )
            exact, similar, parsed_meta = parse_keepa_response(
                payload, q, domain_host=domain_host, currency=currency, divisor=divisor, observed_at=res["observed_at"],
            )
        except Exception as exc:  # noqa: BLE001
            step["status"] = "failed"
            return _probe_fail(res, exc)

    res["meta"] = parsed_meta
    res["exact"] = exact
    res["similar"] = similar
    if not exact and not similar:
        res.update(state="no_result", state_label=PROBE_STATES["no_result"],
                   message=f"Keepa 在 {domain_host} 查无匹配商品（确无结果）。")
    elif not exact:
        res["message"] = "Keepa 未返回具备完整结构化型号依据的 ASIN：以下仅为候选（已逐条标明原因）。"
    return res


# ---------------------------------------------------------------- 幂等独立证据账本（A2 · 实体与查询关联分离）

EVIDENCE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS product_probe_evidence (
    evidence_id    TEXT PRIMARY KEY,
    data_class     TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    source_id      TEXT NOT NULL,
    source_mode    TEXT NOT NULL,
    market         TEXT NOT NULL,
    dedup_sha256   TEXT NOT NULL,
    match_kind     TEXT NOT NULL,
    subject_key    TEXT NOT NULL,
    observed_at    TEXT NOT NULL,
    payload_json   TEXT NOT NULL,
    first_seen_at  TEXT NOT NULL,
    last_seen_at   TEXT NOT NULL,
    hit_count      INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS product_probe_evidence_dedup
    ON product_probe_evidence (data_class, source_id, dedup_sha256);

CREATE TABLE IF NOT EXISTS product_probe_evidence_queries (
    data_class      TEXT NOT NULL CHECK (data_class IN ('operational', 'simulated')),
    market          TEXT NOT NULL,
    query_key       TEXT NOT NULL,
    evidence_id     TEXT NOT NULL,
    first_linked_at TEXT NOT NULL,
    last_linked_at  TEXT NOT NULL,
    PRIMARY KEY (data_class, market, query_key, evidence_id),
    FOREIGN KEY (evidence_id) REFERENCES product_probe_evidence(evidence_id)
);
CREATE INDEX IF NOT EXISTS product_probe_evidence_queries_lookup
    ON product_probe_evidence_queries (data_class, market, query_key);
"""


def _query_keys(q: dict) -> list[str]:
    """为当前查询生成规范查询关联键（料号 / GTIN / ASIN），首个为主展示键。"""

    keys: list[str] = []
    model = (q.get("model") or "").strip()
    asin = (q.get("asin") or "").strip().upper()
    gtin = (q.get("gtin") or "").strip()
    if model:
        keys.append(f"model:{model}")
    if asin:
        keys.append(f"asin:{asin}")
    if gtin:
        keys.append(f"gtin:{gtin}")
    return keys


def _extract_evidence_items(res: dict) -> list[dict]:
    """从单来源结果中抽取可去重留存的独立证据项（不含易变时间戳，确保重复查询幂等）。"""

    source_id = res.get("platform", "")
    market = (res.get("query") or {}).get("market", "")
    items: list[dict] = []

    if source_id == "ti":
        for kind, rows in (("exact", res.get("exact") or []), ("candidate", res.get("similar") or [])):
            for row in rows:
                subject = row.get("orderable_part_number") or row.get("part_number") or row.get("base_family") or ""
                canonical = {
                    "source": "ti", "market": market, "match": kind, "subject": subject,
                    "manufacturer": row.get("manufacturer", ""),
                    "package_pins": row.get("package_pins", ""),
                    "pack_qty": row.get("pack_qty", ""),
                    "carrier": row.get("carrier", ""),
                    "lifecycle_status": row.get("lifecycle_status", ""),
                    "url": row.get("url", ""),
                }
                items.append({
                    "match_kind": kind, "subject_key": subject, "canonical": canonical,
                    "observed_at": row.get("observed_at") or res.get("observed_at") or "未知",
                })
    elif source_id == "digikey":
        for kind, rows in (("exact", res.get("exact") or []), ("candidate", res.get("similar") or [])):
            for row in rows:
                subject = f"{row.get('manufacturer', '')}::{row.get('mpn', '')}"
                canonical = {
                    "source": "digikey", "market": row.get("market", market), "match": kind,
                    "mpn": row.get("mpn", ""), "manufacturer": row.get("manufacturer", ""),
                    "reason_code": row.get("reason_code", ""),
                    "product_qty_available": row.get("product_qty_available"),
                    "variations": [
                        {
                            "dk_pn": v.get("digikey_pn", ""),
                            "pkg": v.get("package_type", ""),
                            "qty": v.get("qty_value"),
                            "qty_state": v.get("qty_state", ""),
                            "moq": v.get("moq"),
                        }
                        for v in row.get("variations") or []
                    ],
                }
                items.append({
                    "match_kind": kind, "subject_key": subject, "canonical": canonical,
                    "observed_at": row.get("observed_at") or res.get("observed_at") or "未知",
                })
    elif source_id == "keepa":
        for kind, rows in (("exact", res.get("exact") or []), ("candidate", res.get("similar") or [])):
            for row in rows:
                subject = row.get("asin", "")
                ds = row.get("demand_signals") or {}
                ph = row.get("price_history") or {}
                canonical = {
                    "source": "keepa", "market": row.get("market_host", market), "match": kind,
                    "asin": subject, "brand": row.get("brand", ""), "part_number": row.get("part_number", ""),
                    "reason_code": row.get("reason_code", ""),
                    "package_quantity": row.get("package_quantity"),
                    "number_of_items": row.get("number_of_items"),
                    "buybox_price": ph.get("buybox_price", ""),
                    "new_avg90": ph.get("new_avg90", ""),
                    "bsr_current": ds.get("bsr_current_value"),
                    "monthly_sold": ds.get("monthly_sold_value"),
                    "total_offers": ds.get("total_offers_value"),
                }
                items.append({
                    "match_kind": kind, "subject_key": subject, "canonical": canonical,
                    "observed_at": row.get("observed_at") or res.get("observed_at") or "未知",
                })
    return items


class ProbeEvidenceStore:
    """型号探测独立证据账本：实体表与查询关联表分离，跨性质独立主键，重复查询与换标识查同证据均不重复计数。"""

    def __init__(self, db_path: str | Path, *, replay_only: bool = False):
        self.db_path = Path(db_path)
        self.replay_only = bool(replay_only)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(EVIDENCE_SCHEMA_SQL)

    @staticmethod
    def _evidence_id(data_class: str, source_id: str, dedup_sha256: str) -> str:
        scoped = hashlib.sha256(f"{data_class}|{source_id}|{dedup_sha256}".encode("utf-8")).hexdigest()
        return f"pe_{scoped[:16]}"

    def record_results(self, results: list[dict], q: dict) -> dict:
        """写入去重后的独立证据并维护查询关联；分 data_class 独立统计，重复查询 inserted=0。"""

        now = utc_now()
        market = (q.get("market") or "").upper()
        q_keys = _query_keys(q)
        primary_qkey = q_keys[0] if q_keys else ""

        per_class: dict[str, dict[str, int]] = {}

        with self._connect() as conn:
            for res in results:
                dc = "simulated" if self.replay_only else (
                    res.get("data_class") if res.get("data_class") in ("operational", "simulated") else "operational"
                )
                if self.replay_only and dc != "simulated":
                    continue
                bucket = per_class.setdefault(dc, {"inserted": 0, "deduplicated": 0})
                source_id = res.get("platform", "")
                source_mode = res.get("mode", "")
                for item in _extract_evidence_items(res):
                    payload_text = json.dumps(item["canonical"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    digest = hashlib.sha256(payload_text.encode("utf-8")).hexdigest()
                    ev_id = self._evidence_id(dc, source_id, digest)
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO product_probe_evidence (
                            evidence_id, data_class, source_id, source_mode, market,
                            dedup_sha256, match_kind, subject_key, observed_at, payload_json,
                            first_seen_at, last_seen_at, hit_count
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                        """,
                        (
                            ev_id, dc, source_id, source_mode, market,
                            digest, item["match_kind"], item["subject_key"],
                            item["observed_at"], payload_text, now, now,
                        ),
                    )
                    if cur.rowcount > 0:
                        bucket["inserted"] += 1
                    else:
                        bucket["deduplicated"] += 1
                        conn.execute(
                            """
                            UPDATE product_probe_evidence
                               SET last_seen_at = ?, hit_count = hit_count + 1
                             WHERE evidence_id = ?
                            """,
                            (now, ev_id),
                        )
                    for qk in q_keys:
                        lcur = conn.execute(
                            """
                            INSERT OR IGNORE INTO product_probe_evidence_queries (
                                data_class, market, query_key, evidence_id, first_linked_at, last_linked_at
                            ) VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (dc, market, qk, ev_id, now, now),
                        )
                        if lcur.rowcount == 0:
                            conn.execute(
                                """
                                UPDATE product_probe_evidence_queries
                                   SET last_linked_at = ?
                                 WHERE data_class = ? AND market = ? AND query_key = ? AND evidence_id = ?
                                """,
                                (now, dc, market, qk, ev_id),
                            )

            by_class_out: dict[str, dict[str, int]] = {}
            for dc in sorted(per_class):
                q_cnt = 0
                if primary_qkey:
                    row = conn.execute(
                        """
                        SELECT COUNT(DISTINCT evidence_id) AS cnt
                          FROM product_probe_evidence_queries
                         WHERE data_class = ? AND market = ? AND query_key = ?
                        """,
                        (dc, market, primary_qkey),
                    ).fetchone()
                    q_cnt = int(row["cnt"]) if row else 0
                all_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM product_probe_evidence WHERE data_class = ?",
                    (dc,),
                ).fetchone()
                by_class_out[dc] = {
                    "inserted": per_class[dc]["inserted"],
                    "deduplicated": per_class[dc]["deduplicated"],
                    "total_for_query": q_cnt,
                    "total_in_class": int(all_row["cnt"]) if all_row else 0,
                }

        if not by_class_out:
            default_dc = "simulated" if self.replay_only else "operational"
            by_class_out[default_dc] = {
                "inserted": 0,
                "deduplicated": 0,
                "total_for_query": self.count(data_class=default_dc, market=market, query_key=primary_qkey) if primary_qkey else 0,
                "total_in_class": self.count(data_class=default_dc),
            }

        # 主视图：若本次只涉及单一数据性质则直接展示该性质，混合时汇总各性质并在 UI 分行标明
        primary_dc = next(iter(by_class_out)) if len(by_class_out) == 1 else "mixed"
        return {
            "data_class": primary_dc,
            "query_key": primary_qkey,
            "inserted": sum(v["inserted"] for v in by_class_out.values()),
            "deduplicated": sum(v["deduplicated"] for v in by_class_out.values()),
            "total_for_query": sum(v["total_for_query"] for v in by_class_out.values()),
            "total_in_class": sum(v["total_in_class"] for v in by_class_out.values()),
            "by_class": by_class_out,
        }

    def count(
        self,
        *,
        data_class: str | None = None,
        market: str = "",
        query_model: str = "",
        query_asin: str = "",
        query_gtin: str = "",
        query_key: str = "",
    ) -> int:
        qkey = query_key
        if not qkey:
            if query_model:
                qkey = f"model:{query_model.strip()}"
            elif query_asin:
                qkey = f"asin:{query_asin.strip().upper()}"
            elif query_gtin:
                qkey = f"gtin:{query_gtin.strip()}"

        with self._connect() as conn:
            if qkey:
                sql = "SELECT COUNT(DISTINCT evidence_id) AS cnt FROM product_probe_evidence_queries WHERE query_key = ?"
                params: list = [qkey]
                if data_class:
                    sql += " AND data_class = ?"
                    params.append(data_class)
                if market:
                    sql += " AND market = ?"
                    params.append(market.upper())
                row = conn.execute(sql, params).fetchone()
                return int(row["cnt"]) if row else 0

            sql = "SELECT COUNT(*) AS cnt FROM product_probe_evidence WHERE 1=1"
            params = []
            if data_class:
                sql += " AND data_class = ?"
                params.append(data_class)
            if market:
                sql += " AND market = ?"
                params.append(market.upper())
            row = conn.execute(sql, params).fetchone()
            return int(row["cnt"]) if row else 0


# ---------------------------------------------------------------- 统一探测入口


def parse_probe_query(raw: dict) -> dict:
    """兼容既有 P1 查询字段，并允许 probe / ti / digikey / keepa 平台值。"""

    def first(key):
        values = (raw or {}).get(key)
        if isinstance(values, (list, tuple)):
            values = values[0] if values else ""
        return values.strip() if isinstance(values, str) else ""

    q = {key: first(key) for key in ps.QUERY_KEYS}
    if q["platform"] not in ALL_PLATFORMS:
        q["platform"] = "amazon"
    q["market"] = q["market"].upper()
    q["gtin"] = q["gtin"].replace("-", "").replace(" ", "")
    q["asin"] = q["asin"].upper()
    return q


def validate_probe_query(q: dict) -> None:
    if not q["market"]:
        raise ps.SourceError("请选择市场。", code="invalid_input")
    try:
        ps.normalize_market(q["market"])
    except ValueError as exc:
        raise ps.SourceError(str(exc), code="invalid_input") from None
    if q["gtin"] and not ps._GTIN_RE.match(q["gtin"]):
        raise ps.SourceError("GTIN 需为 8–14 位数字。", code="invalid_input")
    if q["asin"] and not ps._ASIN_RE.match(q["asin"]):
        raise ps.SourceError("ASIN 需为 10 位大写字母或数字。", code="invalid_input")
    if not (q["model"] or q["gtin"] or q["asin"]):
        raise ps.SourceError("请至少填写完整型号、GTIN 或 ASIN 之一。", code="invalid_input")
    if len(q["model"]) > 100 or len(q["brand"]) > 100:
        raise ps.SourceError("型号或品牌过长。", code="invalid_input")


def query_probe(
    raw_query: dict,
    *,
    config: ProbeConfig | None = None,
    replay_only: bool = False,
    fetch=None,
    fixture_dir=None,
    db_path=None,
    project_dir=None,
    env=None,
) -> list[dict]:
    """执行首期型号探测（ti / digikey / keepa 或三源联合 probe）。"""

    q = parse_probe_query(raw_query or {})
    validate_probe_query(q)
    replay = replay_only or isinstance(fetch, ps.ReplayFetch)
    if config is None:
        config = ProbeConfig() if replay else ProbeConfig.load(env=env, db_path=db_path, project_dir=project_dir)

    targets = ["ti", "digikey", "keepa"] if q["platform"] == "probe" else [q["platform"]]
    results = []
    for target in targets:
        if target == "ti":
            results.append(query_ti(q, replay_only=replay_only, fetch=fetch, fixture_dir=fixture_dir))
        elif target == "digikey":
            results.append(query_digikey(q, config=config, replay_only=replay_only, fetch=fetch, fixture_dir=fixture_dir))
        elif target == "keepa":
            results.append(query_keepa(q, config=config, replay_only=replay_only, fetch=fetch, fixture_dir=fixture_dir))
    return results
