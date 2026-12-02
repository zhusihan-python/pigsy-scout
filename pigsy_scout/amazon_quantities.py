"""P3 · Amazon 精确 ASIN 的授权账号销量与 FBA 可售库存查询。

- 销量：Sales API v1 `getOrderMetrics`，只按单个 ASIN、单个市场、`granularity=Total` 与一个
  ISO8601 区间请求；读取 `payload[].unitCount` 及其 `interval`。
- 库存：FBA Inventory v1 `getInventorySummaries`，只有带卖家 SKU 才请求；展示前核对返回的
  ASIN、SKU 与市场（`payload.granularity.granularityId`）。
- 鉴权与区域主机全部由 P1 的 `product_sources.amazon_get(market, path, params)` 提供；本模块不含
  任何凭据读取代码，也不自行发请求。P1 缺失即为 `not_configured`。
- `replay_only=True` 时只用本文件内置的合成样本，不导入 P1，零外网。

官方模型：amzn/selling-partner-api-models `models/sales-api-model/sales.json`、
`models/fba-inventory-api-model/fbaInventory.json`（指纹见 PRODUCT-SOURCES.md P3 段）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
import importlib
import re
from urllib.parse import parse_qs

ROUTE = "/amazon-quantities"
TITLE = "Amazon ASIN 销量与 FBA 库存"

SALES_PATH = "/sales/v1/orderMetrics"
INVENTORY_PATH = "/fba/inventory/v1/summaries"

# 市场码 → marketplaceId（沿用 PRODUCT-SOURCES.md P1 段已核实的 Marketplace IDs 节选）。
MARKETPLACE_IDS = {
    "US": "ATVPDKIKX0DER", "CA": "A2EUQ1WTGCTBG2", "MX": "A1AM78C64UM0Y8",
    "UK": "A1F83G8C2ARO7P", "DE": "A1PA6795UKMFR9", "FR": "A13V1IB3VIYZZH",
    "IT": "APJ6JRA9NG5V4", "ES": "A1RKKUPIHCS9HS", "JP": "A1VC38T7YXB528",
    "AU": "A39IBJ37TRP1C6", "BR": "A2Q3Y263D00KWC",
}
# 市场码 → 区域码。主机由 P1 按区域选择（sellingpartnerapi-{na|eu|fe}.amazon.com），本模块只传市场码。
REGION_BY_MARKET = {
    "US": "na", "CA": "na", "MX": "na", "BR": "na",
    "UK": "eu", "DE": "eu", "FR": "eu", "IT": "eu", "ES": "eu",
    "JP": "fe", "AU": "fe",
}

_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
# ISO8601：日期，或带 Z / 时区偏移的绝对时刻
_STAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})"
    r"(?:T(\d{2}):(\d{2})(?::(\d{2}(?:\.\d{1,6})?))?(Z|[+-]\d{2}:\d{2}))?$"
)
# getOrderMetrics：granularity=Total 的区间长度上限为 2 年（模型参数说明）
MAX_INTERVAL = timedelta(days=731)

# 销量 / 库存各自可取的状态；阻断状态两项都可能单独出现（权限各自独立）
SALES_STATES = ("ok", "zero", "missing", "no_result", "interval_mismatch")
INVENTORY_STATES = ("ok", "zero", "missing", "no_result", "mismatch", "sku_missing")
BLOCK_STATES = ("not_configured", "forbidden", "rate_limited", "error")


class InputError(ValueError):
    """查询参数不合法。`status` 固定 400，可直接作为页面提示。"""

    status = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _first(query, key, default=""):
    vals = (query or {}).get(key)
    return vals[0] if vals else default


def _e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


# ------------------------------------------------------------------ 参数校验

def norm_asin(raw) -> str:
    asin = (raw or "").strip().upper()
    if not _ASIN_RE.fullmatch(asin):
        raise InputError("ASIN 必须是 10 位字母或数字")
    return asin


def norm_market(raw) -> str:
    market = (raw or "").strip().upper()
    if market not in MARKETPLACE_IDS:
        raise InputError("市场须为受支持的站点码：" + " / ".join(MARKETPLACE_IDS))
    return market


def norm_sku(raw) -> str:
    sku = (raw or "").strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in sku):
        raise InputError("SKU 不能含控制字符")
    return sku


def norm_instant(where: str, raw) -> datetime:
    """接受 `YYYY-MM-DD` 或 ISO8601 绝对时刻，统一换算成 UTC。"""

    text = (raw or "").strip()
    m = _STAMP_RE.fullmatch(text)
    if not m:
        raise InputError(f"{where} 须为 ISO8601 时刻，如 2026-11-01 或 2026-11-01T00:00:00Z")
    # 无时区后缀的裸日期按 UTC 解释；Z 与偏移按原样解析后统一换算成 UTC
    offset = (m[7] or "Z").replace("Z", "+00:00")
    seconds, _, fraction = (m[6] or "00").partition(".")
    micro = (fraction + "000000")[:6]  # Python 3.11 的 fromisoformat 只接受 3 或 6 位小数秒
    iso = f"{m[1]}-{m[2]}-{m[3]}T{m[4] or '00'}:{m[5] or '00'}:{seconds}.{micro}{offset}"
    try:
        return datetime.fromisoformat(iso).astimezone(timezone.utc)
    except ValueError:
        raise InputError(f"{where} 不是有效时刻：{text}") from None


def norm_interval(start_raw, end_raw) -> tuple[datetime, datetime, str]:
    """返回 (start, end, API interval 串)。区间左闭右开，长度不超过 2 年。"""

    start = norm_instant("start", start_raw)
    end = norm_instant("end", end_raw)
    if end <= start:
        raise InputError("end 必须晚于 start")
    if end - start > MAX_INTERVAL:
        raise InputError("区间长度不能超过 2 年（granularity=Total 的限制）")
    return start, end, f"{_z(start)}--{_z(end)}"


def _z(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def sales_params(asin: str, market: str, interval: str) -> dict:
    return {
        "marketplaceIds": MARKETPLACE_IDS[market],
        "interval": interval,
        "granularity": "Total",
        "asin": asin,
    }


def inventory_params(sku: str, market: str) -> dict:
    return {
        "marketplaceIds": MARKETPLACE_IDS[market],
        "granularityType": "Marketplace",
        "granularityId": MARKETPLACE_IDS[market],
        "sellerSku": sku,
        "details": "true",
    }


# ------------------------------------------------------------------ 合成回放样本（模拟，非真实数据）

def _inventory_response(summary, market: str) -> dict:
    """按 getInventorySummaries 的响应形状包一条 summary；summary 为 None 表示账号下无此 SKU。"""

    return {"payload": {"granularity": {"granularityType": "Marketplace", "granularityId": MARKETPLACE_IDS[market]},
                        "inventorySummaries": [summary] if summary else []}}


# 样本销量对应的唯一请求区间（UTC）。回放时请求区间与它不同就不给销量数字。
REPLAY_INTERVAL = "2026-11-01T00:00:00Z--2026-11-08T00:00:00Z"


def _sample(*, unit_count=..., interval=REPLAY_INTERVAL, inventory=None):
    rows = [] if unit_count is ... else [{"interval": interval, "unitCount": unit_count}]
    return {"interval": interval, "sales": {"payload": rows}, "inventory": inventory}


REPLAY_SAMPLES = {
    # 键：(ASIN, 市场)。全部为合成数据，仅用于回放与演示。
    ("B0DEMO0001", "US"): _sample(
        unit_count=128, interval=REPLAY_INTERVAL,
        inventory={"asin": "B0DEMO0001", "sellerSku": "DEMO-SKU-1", "condition": "New",
                   "lastUpdatedTime": "2026-11-20T03:14:00Z",
                   "inventoryDetails": {"fulfillableQuantity": 35}},
    ),
    ("B0DEMO0002", "US"): _sample(
        unit_count=0, interval=REPLAY_INTERVAL,
        inventory={"asin": "B0DEMO0002", "sellerSku": "DEMO-SKU-2", "condition": "New",
                   "lastUpdatedTime": "2026-11-20T03:14:00Z",
                   "inventoryDetails": {"fulfillableQuantity": 0}},
    ),
    ("B0DEMO0003", "US"): _sample(  # 有记录但缺 unitCount；库存缺 inventoryDetails
        unit_count=None,
        inventory={"asin": "B0DEMO0003", "sellerSku": "DEMO-SKU-3", "condition": "New",
                   "lastUpdatedTime": "2026-11-20T03:14:00Z"},
    ),
    ("B0DEMO0004", "US"): _sample(  # 区间内无记录；账号下无此 SKU
        inventory=None,
    ),
    ("B0DEMO0005", "US"): _sample(  # 库存返回的 ASIN / SKU 与请求不一致
        unit_count=7, interval=REPLAY_INTERVAL,
        inventory={"asin": "B0DEMO9999", "sellerSku": "DEMO-OTHER", "condition": "New",
                   "lastUpdatedTime": "2026-11-20T03:14:00Z",
                   "inventoryDetails": {"fulfillableQuantity": 999}},
    ),
    # 与 P1 回放样本 fixtures/product-synthetic/p1-amazon.json 里的精确 ASIN 对齐：从商品查询页点进来可一路走通
    ("B0SYNTH001", "US"): _sample(
        unit_count=64,
        inventory={"asin": "B0SYNTH001", "sellerSku": "SYNTH-SKU-001", "condition": "New",
                   "lastUpdatedTime": "2026-11-20T03:14:00Z",
                   "inventoryDetails": {"fulfillableQuantity": 21}},
    ),
    ("B0DEMO0006", "UK"): _sample(  # 非美国站点
        unit_count=42, interval=REPLAY_INTERVAL,
        inventory={"asin": "B0DEMO0006", "sellerSku": "DEMO-SKU-6", "condition": "New",
                   "lastUpdatedTime": "2026-11-20T03:14:00Z",
                   "inventoryDetails": {"fulfillableQuantity": 12}},
    ),
}
REPLAY_ASINS = ", ".join(sorted({a for a, _ in REPLAY_SAMPLES}))
# 页内可点击的回放示例：固定区间与合成 SKU，用户不必猜参数
REPLAY_EXAMPLES = (
    ("B0SYNTH001", "US", "SYNTH-SKU-001", "P1 回放精确 ASIN B0SYNTH001：销量与 FBA 库存"),
    ("B0DEMO0004", "US", "DEMO-SKU-4", "真实零与无记录的区别"),
)


def example_link(asin: str, market: str, sku: str = "", interval: str = REPLAY_INTERVAL) -> str:
    from urllib.parse import urlencode

    start, end = interval.split("--")
    params = {"asin": asin, "market": market, "start": start, "end": end}
    if sku:
        params["sku"] = sku
    return ROUTE + "?" + urlencode(params)


def sample_sku(asin: str, market: str) -> str:
    """该回放样本对应的合成卖家 SKU（优先取页内示例里的）；没有则空串。"""

    for a, m, sku, _ in REPLAY_EXAMPLES:
        if (a, m) == (asin, market):
            return sku
    summary = (REPLAY_SAMPLES.get((asin, market)) or {}).get("inventory")
    return str(summary.get("sellerSku") or "") if isinstance(summary, dict) else ""


# ------------------------------------------------------------------ 请求与归一化

def _load_amazon_get(injected):
    """延迟导入 P1 的 amazon_get；P1 不存在时返回 None（= not_configured）。"""

    if injected is not None:
        return injected
    try:
        p1 = importlib.import_module("pigsy_scout.product_sources")
    except ModuleNotFoundError as exc:
        if exc.name == "pigsy_scout.product_sources":
            return None
        raise
    fn = getattr(p1, "amazon_get", None)
    return fn if callable(fn) else None


def classify_exc(exc) -> tuple[str, int | None, str]:
    """把 P1 的公开异常（`ps.AmazonError`：`status` / `code`，文本不含密钥）归入阻断状态。

    以 P1 的 `code` 为准：not_configured → 未配置；forbidden（403）→ 拒绝；rate_limited（429）→ 限频；
    其余（not_found / bad_request / server_error / invalid_response / token_failed / network / ValueError）→ error。
    没有 `code` 的异常只给类名，不外泄 str(exc)。
    """

    status = getattr(exc, "status", None)
    if isinstance(status, bool) or not isinstance(status, int) or status <= 0:
        status = None
    code = getattr(exc, "code", None)
    if not isinstance(code, str):
        code = ""
    text = str(exc) if code else type(exc).__name__
    if code in ("not_configured", "forbidden", "rate_limited"):
        return code, status, text
    return "error", status, text


def _api_error(resp) -> str | None:
    if isinstance(resp, dict) and resp.get("errors"):
        return "接口返回 errors"
    return None


def _parse_instant(where: str, text) -> datetime:
    """ISO8601 绝对时刻（必须带 Z 或偏移）；不合法抛 ValueError。"""

    m = _STAMP_RE.fullmatch((text or "").strip()) if isinstance(text, str) else None
    if not m or not m[7]:
        raise ValueError(f"{where} 不是 ISO8601 绝对时刻")
    return norm_instant(where, text)


def read_sales(resp, *, start: datetime, end: datetime) -> dict:
    """从 getOrderMetrics 成功响应中读取单 ASIN 的 unitCount 与对应区间。

    返回区间的两端必须与请求区间是同一物理时刻（换算成 UTC 后分别相等；时区表示可以不同，
    例如市场本地时区），否则数值可能属于别的周期，不给。unitCount 必须是非负整数。
    """

    bad = {"state": "error", "unit_count": None, "interval": None, "message": ""}
    if (msg := _api_error(resp)):
        return {**bad, "message": msg}
    payload = resp.get("payload") if isinstance(resp, dict) else None
    if not isinstance(payload, list):
        return {**bad, "message": "响应缺少 payload 列表"}
    if not payload:
        return {"state": "no_result", "unit_count": None, "interval": None, "message": ""}
    rows = [r for r in payload if isinstance(r, dict)]
    if len(rows) != 1:
        return {**bad, "message": f"granularity=Total 应返回 1 条记录，实际 {len(rows)} 条，不合并"}
    row = rows[0]
    count = row.get("unitCount")
    if isinstance(count, bool) or not isinstance(count, int):
        return {"state": "missing", "unit_count": None, "interval": row.get("interval"),
                "message": "有记录但未返回 unitCount → 未知"}
    returned = row.get("interval")
    try:
        r_start, r_end = (_parse_instant("interval", part) for part in returned.split("--"))
    except (ValueError, AttributeError):
        return {**bad, "state": "missing", "interval": returned if isinstance(returned, str) else None,
                "message": "返回的 interval 缺失或不是 ISO8601 区间 → 未知"}
    if r_end <= r_start or r_start != start or r_end != end:
        return {**bad, "state": "missing", "interval": returned, "message": "返回区间与请求区间不是同一时段 → 未知"}
    if count < 0:
        return {**bad, "interval": returned, "message": "unitCount 为负数，不展示数值"}
    return {"state": "ok" if count else "zero", "unit_count": count, "interval": returned, "message": ""}


def read_inventory(resp, *, asin: str, sku: str, market: str) -> dict:
    """核对 ASIN、SKU、市场后读取 fulfillableQuantity 与 lastUpdatedTime。

    数量必须是非负整数；lastUpdatedTime 必须是合法的 ISO8601 绝对时刻，否则不展示数量（快照时刻不明）。
    """

    base = {"state": "error", "fulfillable": None, "last_updated": None, "message": ""}
    if (msg := _api_error(resp)):
        return {**base, "message": msg}
    payload = resp.get("payload") if isinstance(resp, dict) else None
    if not isinstance(payload, dict):
        return {**base, "message": "响应缺少 payload"}
    gran = payload.get("granularity") if isinstance(payload.get("granularity"), dict) else {}
    summaries = payload.get("inventorySummaries")
    if not isinstance(summaries, list):
        return {**base, "message": "响应缺少 inventorySummaries"}
    rows = [r for r in summaries if isinstance(r, dict)]
    if not rows:
        return {**base, "state": "no_result", "message": ""}
    if len(rows) != 1:
        return {**base, "state": "mismatch", "message": f"按单个 sellerSku 应返回 1 条，实际 {len(rows)} 条，不展示数量"}
    row = rows[0]
    market_ok = gran.get("granularityType") == "Marketplace" and gran.get("granularityId") == MARKETPLACE_IDS[market]
    got_asin = str(row.get("asin") or "")
    got_sku = row.get("sellerSku")
    # SKU 区分大小写、原样比较；ASIN 不区分大小写
    if not market_ok or got_asin.upper() != asin or got_sku != sku:
        return {**base, "state": "mismatch", "message": "返回的 ASIN / SKU / 市场与请求不一致，不展示数量"}
    details = row.get("inventoryDetails")
    qty = details.get("fulfillableQuantity") if isinstance(details, dict) else None
    last = row.get("lastUpdatedTime")
    try:
        _parse_instant("lastUpdatedTime", last)
        last_ok = True
    except (ValueError, InputError):
        last_ok = False
    if isinstance(qty, bool) or not isinstance(qty, int):
        return {**base, "state": "missing", "message": "有库存记录但未返回 inventoryDetails.fulfillableQuantity → 未知"}
    if qty < 0:
        return {**base, "message": "fulfillableQuantity 为负数，不展示数值"}
    if not last_ok:
        return {**base, "state": "missing", "message": "缺少或无法解析 lastUpdatedTime，快照时刻不明，不展示数值"}
    return {"state": "ok" if qty else "zero", "fulfillable": qty, "last_updated": last, "message": ""}


def _request(get, market: str, path: str, params: dict, reader) -> dict:
    """发一次请求并解读；异常按 P1 契约归类成该项自己的状态，不影响另一项。"""

    try:
        return reader(get(market, path, params))
    except Exception as exc:  # noqa: BLE001 - 按 P1 的公开异常契约归类；不外泄无 code 异常的文本
        state, status, text = classify_exc(exc)
        return {"state": state, "status": status, "message": text,
                "unit_count": None, "interval": None, "fulfillable": None, "last_updated": None}


def fetch_quantities(*, asin, market, start, end, sku, replay_only, amazon_get=None) -> dict:
    """执行查询并返回可渲染的结果字典。所有请求都带单个 ASIN（库存为单个 SKU）。

    销量与库存各自请求、各自记状态：一项被拒绝（如账号只授权了 FBA）不影响另一项的结果。
    """

    start_dt, end_dt, interval = norm_interval(start, end)
    result = {
        "mode": "replay" if replay_only else "live",
        "asin": asin, "market": market, "marketplace_id": MARKETPLACE_IDS[market],
        "start": start_dt, "end": end_dt, "interval": interval, "sku": sku,
        "sales": None, "inventory": None, "block": None,
    }
    # 未给 SKU：明确标记「未请求」；给了 SKU：库存结果返回前不渲染库存行
    if not sku:
        result["inventory"] = {"state": "sku_missing", "message": ""}
    if replay_only:
        sample = REPLAY_SAMPLES.get((asin, market))
        if sample is None:
            result["block"] = {"state": "no_sample", "status": None, "message": ""}
            return result
        # 样本销量只对样本自己的请求区间有意义；换了周期不能给原数字
        if sample["interval"] == interval:
            result["sales"] = read_sales(sample["sales"], start=start_dt, end=end_dt)
        else:
            result["sales"] = {"state": "interval_mismatch", "unit_count": None, "interval": None,
                               "message": f"回放样本只覆盖区间 {sample['interval']}；换周期不会返回该数字"}
        if sku:
            result["inventory"] = read_inventory(
                _inventory_response(sample["inventory"], market), asin=asin, sku=sku, market=market)
        return result

    get = _load_amazon_get(amazon_get)
    if get is None:
        result["block"] = {"state": "not_configured", "status": None,
                           "message": "P1 的 product_sources.amazon_get 不可用（未安装或没有该函数）"}
        return result
    sales = _request(get, market, SALES_PATH, sales_params(asin, market, interval),
                     lambda resp: read_sales(resp, start=start_dt, end=end_dt))
    result["sales"] = sales
    if sku:
        if sales["state"] == "not_configured":
            # 没有凭据时第二次请求必然同样失败，不再打接口
            result["inventory"] = {**sales}
        else:
            result["inventory"] = _request(get, market, INVENTORY_PATH, inventory_params(sku, market),
                                           lambda resp: read_inventory(resp, asin=asin, sku=sku, market=market))
    return result


# ------------------------------------------------------------------ 渲染

_SALES_TEXT = {
    "ok": "授权账号自身在该 ASIN 的销量（件）",
    "zero": "区间内该 ASIN 有记录，销量为 0（真实零，非未知）",
    "missing": "有记录但未返回 unitCount → 未知",
    "no_result": "区间内无该 ASIN 的记录 → 无记录（不等于 0）",
    "interval_mismatch": "请求区间不是该回放样本的区间，不展示销量",
}
_INV_TEXT = {
    "ok": "授权账号 FBA 可售库存（件）",
    "zero": "FBA 可售库存为 0（真实零）",
    "missing": "有库存记录但未返回 fulfillableQuantity → 未知",
    "no_result": "授权账号在该市场下无此 SKU 的库存记录",
    "mismatch": "返回的 ASIN / SKU / 市场与请求不一致，不展示数量",
    "sku_missing": "未提供卖家 SKU，未请求库存",
}
_BLOCK_TEXT = {
    "not_configured": "未配置 Amazon 授权",
    "forbidden": "Amazon 拒绝访问（未授权或令牌无效）",
    "rate_limited": "Amazon 限频（429），稍后重试",
    "error": "Amazon 接口出错",
    "no_sample": "回放样本中没有该 ASIN 与市场的组合",
}


def _badge(text: str, kind: str) -> str:
    return f'<span class="badge badge-{kind}">{_e(text)}</span>'


def _num(value) -> str:
    return _e(value) if isinstance(value, int) else "未知"


_VALUE_TEXT = {"missing": "未知", "no_result": "无记录"}


def _part(part: dict, table: dict) -> tuple[str, str]:
    """(数值单元格, 口径文字)。阻断状态用 _BLOCK_TEXT，其余用各自口径表；有具体说明时附上。"""

    state = part["state"]
    value = _e(_VALUE_TEXT.get(state, "未取得"))
    text = _BLOCK_TEXT.get(state) or table[state]
    message = part.get("message") or ""
    if state in _BLOCK_TEXT:
        text += (f" · HTTP {_e(part['status'])}" if part.get("status") else "") + (f" · {_e(message)}" if message else "")
    elif message and message != text:
        text += f" · {_e(message)}"
    else:
        text = _e(text)
    return value, text


def render(result: dict) -> str:
    mode_kind = "amber" if result["mode"] == "replay" else "green"
    mode_text = "回放 · 合成样本（模拟）" if result["mode"] == "replay" else "实时 · 授权账号"
    sales, inv, block = result["sales"], result["inventory"], result["block"]
    notice = ""
    if block:
        notice = (f'<div class="notice-banner notice-bad"><b>{_e(_BLOCK_TEXT.get(block["state"], "受阻"))}</b>'
                  + (f' · {_e(block["message"])}' if block.get("message") else "") + "</div>")
    rows = []
    if sales:
        value, text = _part(sales, _SALES_TEXT)
        if sales["state"] in ("ok", "zero"):
            value = f'<b>{_num(sales["unit_count"])}</b>'
        rows.append('<tr><td>销量 unitCount</td>'
                    f'<td>{_e(result["interval"])}</td>'
                    f'<td>{_e(sales["interval"] or "—")}</td>'
                    f'<td>{value}</td><td>{text}</td></tr>')
    if inv:
        value, text = _part(inv, _INV_TEXT)
        when = "—"
        if inv["state"] in ("ok", "zero"):
            value, when = f'<b>{_num(inv["fulfillable"])}</b>', _e(inv["last_updated"])
        rows.append(
            f'<tr><td>FBA 可售 fulfillableQuantity<br><span class="muted">SKU {_e(result["sku"]) or "—"}</span></td>'
            f'<td>—</td><td>{when}</td><td>{value}</td><td>{text}</td></tr>')
    return (
        '<div class="card" id="amazon-quantities-result">'
        f'<h2>{_e(TITLE)}</h2>'
        f'<p>{_badge(mode_text, mode_kind)} '
        f'ASIN <code>{_e(result["asin"])}</code> · 市场 {_e(result["market"])} '
        f'(<code>{_e(result["marketplace_id"])}</code>)</p>'
        '<div class="notice-banner notice-warn">销量是<b>单个授权账号自身</b>在该 ASIN 上的件数，'
        '不是平台总量，也不区分制造商与卖家身份，<b>包含该账号的所有履约网络</b>（未按 FBA 过滤）；'
        '库存只指该账号的 <b>FBA 可售</b>件数。接口返回的区间可能是市场本地时区，原样展示。'
        '无记录、未知与真实零分别标示；销量与库存各自记状态，一项被拒不影响另一项。</div>'
        + notice
        + (f'<table><thead><tr><th>指标</th><th>请求区间（UTC，左闭右开）</th><th>接口返回区间 / 更新时刻</th>'
           f'<th>数值</th><th>口径</th></tr></thead><tbody>{"".join(rows)}</tbody></table>' if rows else "")
        + "</div>"
    )


def default_interval(now: datetime | None = None) -> tuple[str, str]:
    """表单预填区间：截至昨日的 7 个完整 UTC 日（左闭右开）。"""

    today = (now or datetime.now(timezone.utc)).date()
    return str(today - timedelta(days=7)), str(today)


def _form(q, defaults: tuple[str, str] | None = None) -> str:
    val = lambda key: _e(_first(q, key))  # noqa: E731
    d_start, d_end = defaults or default_interval()
    return (
        '<form method="get" action="/amazon-quantities" class="card"><div class="form-grid">'
        '<div class="form-field"><label>ASIN（必填，10 位）</label>'
        f'<input name="asin" value="{val("asin")}" placeholder="B0DEMO0001"></div>'
        '<div class="form-field"><label>市场（必填）</label>'
        f'<input name="market" value="{val("market") or "US"}" placeholder="US / UK / DE"></div>'
        '<div class="form-field"><label>start（必填，ISO8601）</label>'
        f'<input name="start" value="{val("start") or d_start}"></div>'
        '<div class="form-field"><label>end（必填，ISO8601，不含）</label>'
        f'<input name="end" value="{val("end") or d_end}"></div>'
        '<div class="form-field"><label>卖家 SKU（可选；提供后才查 FBA 库存）</label>'
        f'<input name="sku" value="{val("sku")}" placeholder="DEMO-SKU-1"></div>'
        '</div><p><button class="btn" type="submit">查询</button></p></form>'
    )


def _intro(q) -> str:
    return (
        '<div class="card"><h2>Amazon ASIN 销量与 FBA 库存 · 说明</h2>'
        "<p>按<b>精确 ASIN</b>查询<b>单个授权账号</b>的销量（Sales API v1 getOrderMetrics，"
        "granularity=Total）与该账号的 FBA 可售库存（FBA Inventory v1 getInventorySummaries）。"
        "无需填写店铺；鉴权与区域主机沿用商品查询的 Amazon 授权。</p>"
        "<ul><li>销量区间为 ISO8601、左闭右开，长度不超过 2 年。</li>"
        "<li>库存只有提供卖家 SKU 才请求，并核对返回的 ASIN、SKU 与市场后才展示。</li>"
        "<li>销量是授权账号自身在所有履约网络的件数，不是平台总量，也未按 FBA 过滤；"
        "库存只是该账号的 FBA 可售件数。</li>"
        "<li>无记录、未知（缺字段）与真实零分别标示。</li></ul>"
        "<p>回放示例（合成数据，点击即查）：</p><ul>"
        + "".join(f'<li><a href="{_e(example_link(a, m, k))}">{_e(label)}</a></li>' for a, m, k, label in REPLAY_EXAMPLES)
        + f'</ul><p>其它回放合成 ASIN：{_e(REPLAY_ASINS)}（销量区间须为 {_e(REPLAY_INTERVAL)}）。</p></div>'
    )


def handle(query, *, replay_only: bool, amazon_get=None) -> tuple[int, str, str]:
    """GET /amazon-quantities 的处理函数。

    query：`urllib.parse.parse_qs(..., keep_blank_values=True)` 的形状。
    返回 (status, title, html_fragment)：参数不合法 400，其余 200（阻断状态在片段内说明）。
    只给 ASIN 不给 start / end 时不查询，返回预填区间的表单。
    amazon_get：与 P1 `product_sources.amazon_get(market, path, params) -> dict` 同签名的可注入替身；
    缺省时延迟导入 P1。`replay_only=True` 时不导入 P1、不发请求。
    """

    q = query if isinstance(query, dict) else {}
    replay_only = bool(replay_only)
    error = ""
    prompt = ""
    links = []
    form_defaults = None
    result = None
    asin_raw = _first(q, "asin")
    if asin_raw:
        try:
            asin = norm_asin(asin_raw)
            market = norm_market(_first(q, "market"))
            sku = norm_sku(_first(q, "sku"))
            start, end = _first(q, "start"), _first(q, "end")
            if not start and not end:
                # 只有 ASIN（如从商品查询页的链接进来）：不替用户决定区间，预填后由人确认再查；只给一半算残缺请求
                prompt = "请确认统计区间后点击查询；未给定区间时不会发起请求。"
                if replay_only and (asin, market) in REPLAY_SAMPLES:
                    # 回放样本只覆盖固定区间：预填该区间并给出可点的链接，避免用别的周期查不到
                    form_defaults = tuple(REPLAY_INTERVAL.split("--"))
                    sku_hint = sample_sku(asin, market)
                    prompt = ""
                    links.append(
                        f'<div class="notice-banner notice-warn">该 ASIN 有回放样本，'
                        f'销量只覆盖 {_e(REPLAY_INTERVAL)}。'
                        f'<a href="{_e(example_link(asin, market, sku_hint))}">用回放区间查询</a>'
                        + (f'（合成 SKU <code>{_e(sku_hint)}</code>）' if sku_hint else "")
                        + "，或改区间后查询。</div>")
            else:
                result = fetch_quantities(
                    asin=asin, market=market, start=start, end=end,
                    sku=sku, replay_only=replay_only, amazon_get=amazon_get,
                )
        except InputError as exc:
            error = exc.message
    mode_line = ("回放模式：只读合成样本，零外网。" if replay_only else "实时模式：需要已配置的 Amazon 授权。")
    html = (
        f'<div class="page-head"><h1>{_e(TITLE)}</h1><p class="muted">{mode_line}</p></div>'
        + (f'<div class="notice-banner notice-bad">{_e(error)}</div>' if error else "")
        + (f'<div class="notice-banner notice-warn">{_e(prompt)}</div>' if prompt else "")
        + "".join(links)
        + _form(q, form_defaults)
        + (render(result) if result else (_intro(q) if not asin_raw else ""))
    )
    return (400 if error else 200), TITLE, html
