"""路径 B · 按条件发现博主：授权导出文件读取、字段权限脱敏、筛选评估与去重。

只处理运营从平台品牌发现工具**合规导出**并登记到工作台的文件；不调用任何平台接口。
预览（表单）与正式运行共用这里的 parse_export / redact / evaluate_accounts，保证同键同逻辑。

权限与能力两层，缺一不可：
- 字段能力：导出文件 ``fields`` 自述是否提供该字段及其口径（platform_label / platform_statistic /
  self_disclosed / reported）。博主国籍与性别必须是 ``self_disclosed``，否则一律视为不可用。
- 来源权限：数据源登记的 ``config.field_permissions``（运营记录的授权）。未授权（granted 以外）
  的字段值在解析之后、任何评估之前被移除——不用于命中、显示、持久化或日志。
"""

from __future__ import annotations

from datetime import timedelta, timezone
import hashlib
import json
import math
import re

from . import rules


ACCESS_MODE = "creator_export_file"
BUNDLED_SIMULATED_EXPORT = "fixtures/creator-discovery/simulated-youtube.json"  # 随库交付的模拟导出
DATA_CLASSES = ("operational", "simulated")
PLATFORMS = ("youtube", "tiktok", "instagram")

CATEGORY = "category"
LOCATION = "creator_location"
AUDIENCE_REGION = "audience_region"
NATIONALITY = "creator_nationality"
GENDER = "creator_gender"
FOLLOWERS = "followers"
GROWTH = "follower_growth"
ACTIVE = "active_followers"
ALT = "alt_metrics"
AUDIENCE_GENDER = "audience_gender"
# 可配置筛选条件的字段；顺序即界面顺序
FILTER_FIELDS = (CATEGORY, LOCATION, AUDIENCE_REGION, NATIONALITY, GENDER, FOLLOWERS, GROWTH, ACTIVE, ALT)
# 只列示、不作筛选的字段；受众性别分布与博主性别是两个字段，权限互不相干
DISPLAY_FIELDS = (AUDIENCE_GENDER,)
PERMISSION_FIELDS = FILTER_FIELDS + DISPLAY_FIELDS
GENDER_SHARES = ("female", "male", "other")
GENDER_SHARE_LABELS = {"female": "女", "male": "男", "other": "其他 / 未说明"}
SELF_DISCLOSED_ONLY = (NATIONALITY, GENDER)
FIELD_LABELS = {
    CATEGORY: "博主类别",
    LOCATION: "博主所在地",
    AUDIENCE_REGION: "受众主要地区",
    NATIONALITY: "国籍（本人披露）",
    GENDER: "性别（本人披露）",
    FOLLOWERS: "粉丝数",
    GROWTH: "粉丝净增 / 增长率",
    ACTIVE: "活跃粉丝数",
    ALT: "活跃替代指标",
    AUDIENCE_GENDER: "受众性别分布",
}
FIELD_BASES = ("platform_label", "platform_statistic", "self_disclosed", "reported")
ALT_METRICS = ("engagement_rate", "avg_views", "interacting_accounts_total")
ALT_METRIC_LABELS = {
    "engagement_rate": "互动率",
    "avg_views": "观看次数",
    "interacting_accounts_total": "互动账号总数",
}
LIST_FIELDS = (CATEGORY, LOCATION, AUDIENCE_REGION, NATIONALITY, GENDER)
COUNTRY_FIELDS = (LOCATION, AUDIENCE_REGION, NATIONALITY)

GRANTED = "granted"
NOT_GRANTED = "not_granted"
NOT_PROVIDED = "not_provided"
NOT_SELF_DISCLOSED = "not_self_disclosed"
PERMISSION_LABELS = {
    GRANTED: "已授权，可用于筛选",
    NOT_GRANTED: "数据源未授权用于筛选",
    NOT_PROVIDED: "来源不提供",
    NOT_SELF_DISCLOSED: "非本人披露，不可用于筛选",
}

# 账号对象允许出现的键；未知键整体报错，防止未经声明的数据绕过脱敏
ACCOUNT_KEYS = (
    "account_id", "handle", "display_name", "profile_url", CATEGORY, LOCATION, AUDIENCE_REGION,
    NATIONALITY, GENDER, AUDIENCE_GENDER, FOLLOWERS, "growth_windows", ACTIVE, "alt_metrics",
)
# 账号里的取值键 → 对应的权限字段（导出文件的字段名与账号键名并不总相同）
VALUE_KEYS = (
    (CATEGORY, CATEGORY), (LOCATION, LOCATION), (AUDIENCE_REGION, AUDIENCE_REGION), (NATIONALITY, NATIONALITY),
    (GENDER, GENDER), (AUDIENCE_GENDER, AUDIENCE_GENDER), (FOLLOWERS, FOLLOWERS), ("growth_windows", GROWTH),
    (ACTIVE, ACTIVE), ("alt_metrics", ALT),
)
_COUNTRY_RE = re.compile(r"[A-Z]{2}$")

DEFAULT_FILTERS = {
    "enabled": False,
    "platform": "",
    "category": [],
    "creator_location": [],
    "audience_region": [],
    "creator_nationality": [],
    "creator_gender": [],
    "followers_min": None,
    "followers_max": None,
    "growth_enabled": False,
    "growth_window_days": 30,
    "growth_min_net": None,
    "growth_min_rate_pct": None,
    "active_enabled": False,
    "active_min": None,
    "alt_enabled": False,
    "alt_metric": "",
    "alt_min": None,
}

# 模拟样本来源的默认登记：字段权限均为运营在数据源页可改的授权记录，平台固定
DEFAULT_SOURCE_CONFIG = {
    "platform": "youtube",
    "field_permissions": {
        CATEGORY: GRANTED, LOCATION: GRANTED, AUDIENCE_REGION: GRANTED,
        # 国籍与性别：只有本人披露且获准用于筛选时才登记为 granted；默认未授权
        NATIONALITY: NOT_GRANTED, GENDER: NOT_GRANTED,
        FOLLOWERS: GRANTED, GROWTH: GRANTED, ACTIVE: GRANTED, ALT: GRANTED,
    },
}

HIT = "hit"
UNKNOWN = "unknown"
EXCLUDED = "excluded"
OUTCOME_LABELS = {HIT: "命中", UNKNOWN: "待核实", EXCLUDED: "排除"}
OUTCOME_TO_RUN = {HIT: "pass", UNKNOWN: "verify", EXCLUDED: "reject"}
PASS, FAIL, GONE = "pass", "fail", "unknown"
_WORST = {PASS: 0, GONE: 1, FAIL: 2}


class DiscoveryError(Exception):
    """导出文件结构、筛选条件或取值不合法。"""


def default_filters() -> dict:
    return json.loads(json.dumps(DEFAULT_FILTERS))


# ---------------------------------------------------------------- 基础校验


def _fail(message: str) -> None:
    raise DiscoveryError(message)


def _obj(value, where: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        _fail(f"{where} 应为对象")
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _fail(f"{where} 有未知字段：{', '.join(unknown)}")
    return value


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(f"{where} 应为非空字符串")
    return value.strip()


def _count(value, where: str, *, allow_none: bool = False):
    if value is None:
        if allow_none:
            return None
        _fail(f"{where} 缺失")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _fail(f"{where} 应为非负整数")
    return value


def _moment(value, where: str) -> tuple:
    text = _text(value, where)
    try:
        return rules.parse_evaluated_at(text), text
    except ValueError as exc:
        _fail(f"{where}：{exc}")
    return None, text  # pragma: no cover - _fail 总是抛出


def _split_list(raw, where: str) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace("，", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw]
    else:
        _fail(f"{where} 应为逗号分隔文本或数组")
    return [p for p in parts if p]


def _country(raw, where: str) -> list[str]:
    out = []
    for part in _split_list(raw, where):
        code = part.upper()
        if not _COUNTRY_RE.fullmatch(code):
            _fail(f"{where} 应为两位国家/地区代码（如 US）")  # 不回显原值：该字段可能未获授权
        out.append(code)
    return out


def _number(raw, where: str, *, minimum=None, maximum=None, integer: bool = False):
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        _fail(f"{where} 应为数字")
    try:
        value = int(raw) if integer else float(raw)
    except (TypeError, ValueError):
        _fail(f"{where} 应为数字")
    if not math.isfinite(value):
        _fail(f"{where} 必须是有限数")
    if minimum is not None and value < minimum:
        _fail(f"{where} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        _fail(f"{where} 不能大于 {maximum}")
    return value


# ---------------------------------------------------------------- 筛选条件


def used_fields(filters: dict) -> list[str]:
    """该配置实际启用为筛选条件的字段（用于权限核对）。"""

    used = [field for field in LIST_FIELDS if filters.get(field)]
    if filters.get("followers_min") is not None or filters.get("followers_max") is not None:
        used.append(FOLLOWERS)
    if filters.get("growth_enabled"):
        used.append(GROWTH)
    if filters.get("active_enabled"):
        used.append(ACTIVE)
    if filters.get("alt_enabled"):
        used.append(ALT)
    return used


def normalize_filters(raw) -> dict:
    """校验并规范化筛选条件；None / 空对象等于「未启用」（兼容无筛选的历史版本）。"""

    filters = default_filters()
    if not raw:
        return filters
    if not isinstance(raw, dict):
        _fail("博主筛选条件应为对象")
    for key, value in raw.items():
        if key not in DEFAULT_FILTERS:
            _fail(f"博主筛选条件有未知字段：{key}")
        filters[key] = value

    platform = str(filters["platform"] or "").strip().lower()
    if platform and platform not in PLATFORMS:
        _fail(f"平台只能是 {' / '.join(PLATFORMS)} 之一")
    filters["category"] = [c.lower() for c in _split_list(filters["category"], FIELD_LABELS[CATEGORY])]
    for field in COUNTRY_FIELDS:
        filters[field] = _country(filters[field], FIELD_LABELS[field])
    filters["creator_gender"] = [g.lower() for g in _split_list(filters["creator_gender"], FIELD_LABELS[GENDER])]
    filters["followers_min"] = _number(filters["followers_min"], "粉丝区间下限", minimum=0, integer=True)
    filters["followers_max"] = _number(filters["followers_max"], "粉丝区间上限", minimum=0, integer=True)
    if filters["followers_min"] is not None and filters["followers_max"] is not None \
            and filters["followers_min"] > filters["followers_max"]:
        _fail("粉丝区间下限不能大于上限")
    filters["growth_enabled"] = bool(filters["growth_enabled"])
    days = _number(filters["growth_window_days"], "增长窗口天数", minimum=1, maximum=3650, integer=True)
    filters["growth_window_days"] = days if days is not None else 30
    filters["growth_min_net"] = _number(filters["growth_min_net"], "净增人数下限", integer=True)
    filters["growth_min_rate_pct"] = _number(filters["growth_min_rate_pct"], "增长率下限（%）")
    if filters["growth_enabled"] and filters["growth_min_net"] is None and filters["growth_min_rate_pct"] is None:
        _fail("启用粉丝增长条件时须填写净增人数下限或增长率下限（%）至少一项")
    filters["active_enabled"] = bool(filters["active_enabled"])
    filters["active_min"] = _number(filters["active_min"], "活跃粉丝数下限", minimum=0, integer=True)
    if filters["active_enabled"] and filters["active_min"] is None:
        _fail("启用活跃粉丝数条件时须填写下限")
    filters["alt_enabled"] = bool(filters["alt_enabled"])
    metric = str(filters["alt_metric"] or "").strip()
    if metric and metric not in ALT_METRICS:
        _fail(f"替代指标只能是 {' / '.join(ALT_METRICS)} 之一")
    filters["alt_metric"] = metric
    filters["alt_min"] = _number(filters["alt_min"], "替代指标下限")
    if filters["alt_enabled"] and (not metric or filters["alt_min"] is None):
        _fail("启用替代指标条件时须选择指标并填写下限")

    filters["enabled"] = bool(filters["enabled"])
    if filters["enabled"] and not used_fields(filters):
        _fail("启用博主筛选时至少设置一个条件")
    if not filters["enabled"]:
        # 未启用时不保留条件值：无筛选版本不依赖任何字段权限
        filters = default_filters()
    filters["platform"] = platform
    return filters


# ---------------------------------------------------------------- 导出文件


def _parse_fields(raw, where: str) -> dict:
    fields = {}
    if raw is None:
        return fields
    if not isinstance(raw, dict):
        _fail(f"{where} 应为对象")
    for name, spec in raw.items():
        if name not in PERMISSION_FIELDS:
            _fail(f"{where} 有未知字段：{name}")
        spec = _obj(spec, f"{where}.{name}", ("provided", "basis", "source", "note"))
        if not isinstance(spec.get("provided"), bool):
            _fail(f"{where}.{name}.provided 应为布尔值")
        if spec.get("basis") not in FIELD_BASES:
            _fail(f"{where}.{name}.basis 应为 {' / '.join(FIELD_BASES)} 之一")
        fields[name] = {
            "provided": spec["provided"],
            "basis": spec["basis"],
            "source": _text(spec.get("source"), f"{where}.{name}.source"),
            "note": str(spec.get("note") or "").strip(),
        }
    return fields


def _signed(value, where: str):
    """可为负的整数（净增人数允许为负，表示掉粉）。"""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        _fail(f"{where} 应为整数（可为负）或 null")
    return value


def _parse_window(win, w: str, exported_at) -> dict:
    win = _obj(win, w, ("days", "start_at", "end_at", "start_followers", "end_followers", "net_add",
                        "rate_pct", "basis", "retention", "comparable", "source"))
    days = _count(win.get("days"), f"{w}.days")
    if not days:
        _fail(f"{w}.days 应为正整数")
    start_dt, start_at = _moment(win.get("start_at"), f"{w}.start_at")
    end_dt, end_at = _moment(win.get("end_at"), f"{w}.end_at")
    if end_dt <= start_dt:
        _fail(f"{w} 的 end_at 必须晚于 start_at")
    # 窗口天数必须等于起止间隔（按日历日），并以导出观察日为锚：起点 = 观察日 - days，终点 = 观察日
    if (end_dt.date() - start_dt.date()).days != days:
        _fail(f"{w} 的 days={days} 与起止间隔 {(end_dt.date() - start_dt.date()).days} 天不一致")
    if isinstance(exported_at, str):
        exported_at = rules.parse_evaluated_at(exported_at)
    anchor = exported_at.date()
    if end_dt.date() != anchor or start_dt.date() != anchor - timedelta(days=days):
        _fail(
            f"{w} 未以导出观察日 {anchor.isoformat()} 为锚：应为 {anchor.isoformat()} 起往前 {days} 天"
            f"（实际 {start_at} 至 {end_at}）"
        )
    if win.get("basis") not in ("reported", "computed", "tentative"):
        _fail(f"{w}.basis 应为 reported / computed / tentative 之一")
    if win.get("retention") not in ("allowed", "not_allowed"):
        _fail(f"{w}.retention 应为 allowed / not_allowed（快照是否允许留存）")
    comparable = win.get("comparable") is True  # 缺省或非真布尔均按口径不可比处理，不自行计算
    return {
        "days": days, "start_at": start_at, "end_at": end_at,
        "start_followers": _count(win.get("start_followers"), f"{w}.start_followers", allow_none=True),
        "end_followers": _count(win.get("end_followers"), f"{w}.end_followers", allow_none=True),
        "net_add": _signed(win.get("net_add"), f"{w}.net_add"),
        "rate_pct": _number(win.get("rate_pct"), f"{w}.rate_pct"),
        "basis": win["basis"], "retention": win["retention"],
        "comparable": comparable, "source": _text(win.get("source"), f"{w}.source"),
    }


def _parse_active(raw, a: str) -> dict:
    raw = _obj(raw, a, ("count", "window_days", "action", "followers_only", "deduplicated", "basis", "source"))
    window_days = _count(raw.get("window_days"), f"{a}.window_days")
    if not window_days:
        _fail(f"{a}.window_days 应为正整数")
    return {
        "count": _count(raw.get("count"), f"{a}.count", allow_none=True),
        "window_days": window_days,
        "action": _text(raw.get("action"), f"{a}.action"),
        # 只有真布尔才算数：False、字符串 "false"/"true"、0/1 一律按 False，不会被误计为活跃粉丝口径
        "followers_only": raw.get("followers_only") is True,
        "deduplicated": raw.get("deduplicated") is True,
        "basis": raw.get("basis"),
        "source": _text(raw.get("source"), f"{a}.source"),
    }


def active_is_countable(active: dict | None) -> bool:
    """只有口径完整的统计才算活跃粉丝人数：已去重、限已关注账号、有活跃行为和时间窗。

    互动账号总数、未去重或未限定关注范围的统计不算活跃粉丝，原数不保留；互动类指标走 alt_metrics 单独列示。
    """

    return bool(
        active is not None
        and active.get("deduplicated") is True
        and active.get("followers_only") is True
        and active.get("action")
        and active.get("window_days")
    )


def _parse_active(raw, a: str) -> dict:
    raw = _obj(raw, a, ("count", "window_days", "action", "followers_only", "deduplicated", "basis", "source"))
    window_days = _count(raw.get("window_days"), f"{a}.window_days")
    if not window_days:
        _fail(f"{a}.window_days 应为正整数")
    return {
        "count": _count(raw.get("count"), f"{a}.count", allow_none=True),
        "window_days": window_days,
        "action": _text(raw.get("action"), f"{a}.action"),
        # 只有真布尔才算数：False、字符串 "false"/"true"、0/1 一律按 False，不会被误计为活跃粉丝口径
        "followers_only": raw.get("followers_only") is True,
        "deduplicated": raw.get("deduplicated") is True,
        "basis": raw.get("basis"),
        "source": _text(raw.get("source"), f"{a}.source"),
    }


def _parse_alt(raw, a: str) -> dict:
    raw = _obj(raw, a, ("value", "unit", "window_days", "basis", "source"))
    if raw.get("unit") not in ("ratio", "count"):
        _fail(f"{a}.unit 应为 ratio / count 之一")
    return {
        "value": _number(raw.get("value"), f"{a}.value"),
        "unit": raw["unit"],
        "window_days": _count(raw.get("window_days"), f"{a}.window_days", allow_none=True),
        "basis": _text(raw.get("basis"), f"{a}.basis"),
        "source": _text(raw.get("source"), f"{a}.source"),
    }


def _parse_audience_gender(raw, where: str) -> dict | None:
    """受众性别分布：各项为占比（0–1），只列示。缺失或无权限时整体未知，不从博主性别推断。"""

    if raw is None:
        return None
    raw = _obj(raw, where, GENDER_SHARES)
    if not raw:
        _fail(f"{where} 不能为空对象（无数据请填 null）")
    out = {}
    for key, value in raw.items():
        value = _number(value, f"{where}.{key}", minimum=0, maximum=1)
        if value is None:
            _fail(f"{where}.{key} 应为 0–1 的占比")
        out[key] = value
    return out


def _parse_account(account, where: str, exported_at) -> dict:
    account = _obj(account, where, ACCOUNT_KEYS)
    out = {
        "account_id": _text(account.get("account_id"), f"{where}.account_id"),
        "handle": _text(account.get("handle"), f"{where}.handle"),
    }
    for key in ("display_name", "profile_url"):
        out[key] = _text(account[key], f"{where}.{key}") if account.get(key) is not None else None
    cats = account.get(CATEGORY)
    if cats is not None and (not isinstance(cats, list) or not all(isinstance(c, str) and c.strip() for c in cats)):
        _fail(f"{where}.{CATEGORY} 应为非空字符串数组")
    out[CATEGORY] = [c.strip().lower() for c in cats] if cats is not None else None
    for key in COUNTRY_FIELDS:
        value = account.get(key)
        out[key] = _country(value, f"{where}.{key}")[0] if value not in (None, "") else None
    gender = account.get(GENDER)
    out[GENDER] = _text(gender, f"{where}.{GENDER}").lower() if gender not in (None, "") else None
    out[AUDIENCE_GENDER] = _parse_audience_gender(account.get(AUDIENCE_GENDER), f"{where}.{AUDIENCE_GENDER}")
    out[FOLLOWERS] = _count(account.get(FOLLOWERS), f"{where}.{FOLLOWERS}", allow_none=True)
    windows = account.get("growth_windows")
    if windows is not None and not isinstance(windows, list):
        _fail(f"{where}.growth_windows 应为数组")
    out["growth_windows"] = [
        _parse_window(win, f"{where}.growth_windows[{n}]", exported_at) for n, win in enumerate(windows or [], start=1)
    ]
    out[ACTIVE] = _parse_active(account[ACTIVE], f"{where}.{ACTIVE}") if account.get(ACTIVE) is not None else None
    if out[ACTIVE] is not None and not active_is_countable(out[ACTIVE]):
        # 口径不完整（未去重 / 未说明关注范围 / 无行为或窗口）的统计不当作活跃粉丝人数，原数不保留
        out[ACTIVE] = None
    alts = account.get("alt_metrics")
    if alts is not None and not isinstance(alts, dict):
        _fail(f"{where}.alt_metrics 应为对象")
    parsed_alts = {}
    for name, spec in (alts or {}).items():
        if name not in ALT_METRICS:
            _fail(f"{where}.alt_metrics 有未知指标：{name}")
        parsed_alts[name] = _parse_alt(spec, f"{where}.alt_metrics.{name}")
    out["alt_metrics"] = parsed_alts
    return out


def parse_export(text: str, where: str = "博主发现导出文件") -> dict:
    """校验导出文件结构；不在这里做权限判断（见 redact）。"""

    try:
        raw = json.loads(text)
    except ValueError as exc:
        _fail(f"{where} 不是合法 JSON：{exc}")
    raw = _obj(raw, where, ("data_class", "platform", "export", "fields", "accounts", "note"))
    if raw.get("data_class") not in DATA_CLASSES:
        _fail(f"{where} 的 data_class 必须显式声明为 {' / '.join(DATA_CLASSES)} 之一")
    platform = str(raw.get("platform") or "").strip().lower()
    if platform not in PLATFORMS:
        _fail(f"{where} 的 platform 必须是 {' / '.join(PLATFORMS)} 之一")
    export = _obj(raw.get("export"), f"{where}.export", ("source", "exported_at", "ref", "note"))
    _text(export.get("source"), f"{where}.export.source")
    exported_at, _ = _moment(export.get("exported_at"), f"{where}.export.exported_at")  # 增长窗口的观察日锚点
    accounts = raw.get("accounts")
    if not isinstance(accounts, list):
        _fail(f"{where} 的 accounts 应为数组（没有账号则为空数组）")
    return {
        "data_class": raw["data_class"],
        "platform": platform,
        "export": {k: export.get(k) for k in ("source", "exported_at", "ref", "note")},
        "fields": _parse_fields(raw.get("fields"), f"{where}.fields"),
        "note": raw.get("note"),
        "accounts": [_parse_account(a, f"{where}.accounts[{n}]", exported_at) for n, a in enumerate(accounts, start=1)],
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def field_access(doc: dict, field_permissions: dict | None) -> dict:
    """每个筛选字段的可用性：能力（文件自述）× 权限（来源登记）。"""

    access = {}
    for field in PERMISSION_FIELDS:
        spec = doc["fields"].get(field)
        if not spec or not spec["provided"]:
            status = NOT_PROVIDED
        elif field in SELF_DISCLOSED_ONLY and spec["basis"] != "self_disclosed":
            status = NOT_SELF_DISCLOSED
        elif (field_permissions or {}).get(field) != GRANTED:
            status = NOT_GRANTED
        else:
            status = GRANTED
        access[field] = {
            "status": status,
            "label": PERMISSION_LABELS[status],
            "usable": status == GRANTED,
            "basis": spec["basis"] if spec else None,
            "source": spec["source"] if spec else None,
        }
    return access


def redact(doc: dict, field_permissions: dict | None) -> dict:
    """按有效权限移除不可用字段的取值；返回新对象，原 doc 不变。

    替代指标 alt_metrics 是一个权限单元，不可用时整体清空；增长与活跃字段连同其快照一并移除。
    """

    access = field_access(doc, field_permissions)
    out = json.loads(json.dumps(doc))
    out["field_access"] = access
    for account in out["accounts"]:
        # 不允许留存的快照原数不进入任何持久化（与来源是否授权 growth 无关）
        for w in account["growth_windows"]:
            if w["retention"] != "allowed":
                w["start_followers"] = None
                w["end_followers"] = None
        for key, field in VALUE_KEYS:
            if not access[field]["usable"]:
                account[key] = {} if key == "alt_metrics" else [] if key == "growth_windows" else None
    out["fields"] = {name: spec for name, spec in out["fields"].items() if access[name]["usable"]}
    return out


def reapply_permissions(doc: dict, field_permissions: dict | None) -> dict:
    """对**已脱敏**的冻结输入按当前来源授权再脱敏：可用 = 冻结时可用 ∩ 当前仍授权。

    重试或授权被撤回后，只展示的字段（如受众性别分布）同样不得返回曾授权的旧值。
    """

    current = field_access(doc, field_permissions)
    access = {}
    for field in PERMISSION_FIELDS:
        was = (doc.get("field_access") or {}).get(field, {}).get("usable", False)
        info = dict(current[field])
        if was and not info["usable"]:
            info["status"] = NOT_GRANTED
            info["label"] = "授权已撤回，不再显示"
        info["usable"] = bool(was and info["usable"])
        access[field] = info
    out = json.loads(json.dumps(doc))
    out["field_access"] = access
    for account in out["accounts"]:
        for key, field in VALUE_KEYS:
            if not access[field]["usable"]:
                account[key] = {} if key == "alt_metrics" else [] if key == "growth_windows" else None
    return out


def redacted_text(doc: dict) -> tuple[str, str]:
    """脱敏导出的规范文本与其 sha256（冻结输入与重试核对用）。"""

    text = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 评估


def _check(field: str, status: str, text: str) -> dict:
    return {"field": field, "status": status, "text": text}


def _pick_window(account: dict, window_days: int, as_of) -> tuple[dict | None, list[str]]:
    """选取指定窗口：同一账号、允许留存且口径可比的快照，取结束时刻不晚于评估时点的最新一段。"""

    candidates = [w for w in account["growth_windows"] if w["days"] == window_days]
    if not candidates:
        other = sorted({w["days"] for w in account["growth_windows"]})
        return None, [
            f"缺少近 {window_days} 天的可比快照"
            + (f"（导出仅有 {', '.join(map(str, other))} 天窗口）" if other else "（导出无快照）")
        ]
    notes = []
    usable = [w for w in candidates if w["comparable"]]  # 禁止留存的快照原数已在脱敏时抹掉
    if len(usable) < len(candidates):
        notes.append(f"{len(candidates) - len(usable)} 段快照口径不可比，已忽略")
    usable = [w for w in usable if rules.parse_evaluated_at(w["end_at"]) <= as_of]
    if not usable:
        return None, notes + [f"近 {window_days} 天的快照均晚于评估时点"]
    return max(usable, key=lambda w: w["end_at"]), notes


def _fmt_rate(value: float) -> str:
    """增长率按原值显示（最多 4 位小数），避免 4.9975% 被显示成 5.00% 却判为低于下限。"""

    return f"{value:.4f}".rstrip("0").rstrip(".") + "%"


def _growth_check(account: dict, filters: dict, as_of, used_values: dict) -> dict:
    win, notes = _pick_window(account, filters["growth_window_days"], as_of)
    if win is None:
        return _check(GROWTH, GONE, "；".join(notes))
    if win["basis"] == "tentative":
        return _check(GROWTH, GONE, f"近 {win['days']} 天增长依据为暂定，核实前不参与命中")
    start, end = win["start_followers"], win["end_followers"]
    # 净增：授权来源直接报告的窗口净增（可为负）可单独使用；否则须有允许留存的可比快照两端才能计算。
    # 增长率不把净增等当：须有允许留存的可比快照两端且期初大于零；期初为零或两端不齐一律未知，
    # 来源报告的 rate_pct 也不能绕过。
    both_ends = start is not None and end is not None
    if win["net_add"] is not None:
        net, net_basis = win["net_add"], "来源报告"
    elif both_ends:
        net, net_basis = end - start, "按可比快照计算"
    else:
        net, net_basis = None, ""
    rate, rate_basis, rate_gap = None, "来源报告", None
    if not both_ends:
        rate_gap = "增长率未知（缺少允许留存的可比快照两端）"
    elif start == 0:
        rate_gap = "增长率未知（期初粉丝为零）"
    elif win["rate_pct"] is not None:
        rate, rate_basis = win["rate_pct"], "来源报告"
    else:
        rate, rate_basis = net / start * 100, "按可比快照计算"
    net_gap = None if net is not None else "净增人数未知（来源未报告，且缺少可比快照两端）"
    used_values["growth_window"] = {
        "days": win["days"], "start_at": win["start_at"], "end_at": win["end_at"],
        "start_followers": start, "end_followers": end, "net_add": net, "rate_pct": rate,
        "basis": win["basis"], "source": win["source"],
    }
    parts, statuses = [], []
    if net is not None:
        parts.append(f"净增 {net:+,}（{net_basis}）")
    if rate is not None:
        parts.append(f"增长率 {_fmt_rate(rate)}（{rate_basis}）")
    min_net, min_rate = filters["growth_min_net"], filters["growth_min_rate_pct"]
    if min_net is not None:
        if net is None:
            parts.append(net_gap)
            statuses.append(GONE)
        elif net < min_net:
            parts.append(f"净增 {net:+,} 低于下限 {min_net:,}")
            statuses.append(FAIL)
        else:
            parts.append(f"净增 {net:+,} 达到下限 {min_net:,}")
            statuses.append(PASS)
    if min_rate is not None:
        if rate is None:
            parts.append(rate_gap)
            statuses.append(GONE)
        elif rate < min_rate:
            parts.append(f"增长率 {_fmt_rate(rate)} 低于下限 {_fmt_rate(min_rate)}")
            statuses.append(FAIL)
        else:
            parts.append(f"增长率 {_fmt_rate(rate)} 达到下限 {_fmt_rate(min_rate)}")
            statuses.append(PASS)
    if not statuses:
        return _check(GROWTH, GONE, "；".join(parts) if parts else "快照两端不齐，净增与增长率未知")
    return _check(GROWTH, max(statuses, key=lambda s: _WORST[s]), "；".join(parts))


def _fmt_metric(spec: dict) -> str:
    value = spec["value"]
    return f"{value * 100:.2f}%" if spec["unit"] == "ratio" else f"{value:,.0f}" if float(value).is_integer() else f"{value:,}"


def evaluate_account(account: dict, filters: dict, access: dict, as_of) -> dict:
    """单个账号的筛选结论：命中 / 待核实（缺字段或口径不可用）/ 排除（明确不满足）。"""

    checks: list[dict] = []
    values: dict = {}

    def gap(field: str, why: str | None = None) -> None:
        status = access[field]["status"]
        if why:
            text = why
        elif status == NOT_PROVIDED:
            text = f"来源不提供「{FIELD_LABELS[field]}」"
        elif status != GRANTED:
            text = PERMISSION_LABELS[status]
        else:
            text = f"缺少「{FIELD_LABELS[field]}」"
        checks.append(_check(field, GONE, text))

    for field in LIST_FIELDS:
        wanted = filters[field]
        if not wanted:
            continue
        if not access[field]["usable"]:
            gap(field)
            continue
        value = account.get(field)
        if value is None or value == []:
            gap(field)
            continue
        values[field] = value
        if field == CATEGORY:
            matched = [c for c in value if c in wanted]
            checks.append(
                _check(field, PASS, f"类别命中 {', '.join(matched)}") if matched
                else _check(field, FAIL, f"类别为 {', '.join(value)}，未命中 {', '.join(wanted)}")
            )
        elif value in wanted:
            checks.append(_check(field, PASS, f"{FIELD_LABELS[field]} {value} 命中"))
        else:
            checks.append(_check(field, FAIL, f"{FIELD_LABELS[field]} {value} 不在 {', '.join(wanted)}"))

    lo, hi = filters["followers_min"], filters["followers_max"]
    if lo is not None or hi is not None:
        value = account.get(FOLLOWERS)
        if not access[FOLLOWERS]["usable"] or value is None:
            gap(FOLLOWERS)
        else:
            values[FOLLOWERS] = value
            inside = (lo is None or value >= lo) and (hi is None or value <= hi)
            span = f"{lo if lo is not None else 0:,}–{hi if hi is not None else '不限'}"
            checks.append(_check(FOLLOWERS, PASS if inside else FAIL, f"粉丝 {value:,} {'在区间' if inside else '不在区间'} {span}（含两端）"))

    if filters["growth_enabled"]:
        if access[GROWTH]["usable"]:
            check = _growth_check(account, filters, as_of, values)
            checks.append(check)
        else:
            gap(GROWTH)

    if filters["active_enabled"]:
        active = account.get(ACTIVE)
        if not access[ACTIVE]["usable"]:
            gap(ACTIVE)
        elif active is None or active.get("count") is None:
            gap(ACTIVE, "活跃粉丝数不可用（来源未提供已去重、含关注范围/行为/窗口的统计）")
        else:
            values[ACTIVE] = active
            count = active["count"]
            scope = "限已关注账号" if active.get("followers_only") else "全部互动账号"
            ok = count >= filters["active_min"]
            checks.append(_check(
                ACTIVE, PASS if ok else FAIL,
                f"活跃粉丝 {count:,}（近 {active['window_days']} 天{active['action']}，{scope}）"
                f"{'达到' if ok else '低于'}下限 {filters['active_min']:,}",
            ))

    if filters["alt_enabled"]:
        metric = filters["alt_metric"]
        spec = (account.get("alt_metrics") or {}).get(metric)
        if not access[ALT]["usable"]:
            gap(ALT)
        elif spec is None or spec.get("value") is None:
            gap(ALT, f"来源未提供「{ALT_METRIC_LABELS[metric]}」")
        else:
            values["alt_metric"] = {"metric": metric, **spec}
            value = spec["value"]
            ok = value >= filters["alt_min"]
            checks.append(_check(
                ALT, PASS if ok else FAIL,
                f"{ALT_METRIC_LABELS[metric]} {_fmt_metric(spec)} {'达到' if ok else '低于'}下限",
            ))

    statuses = {c["status"] for c in checks}
    outcome = EXCLUDED if FAIL in statuses else UNKNOWN if GONE in statuses or not checks else HIT
    labels = {PASS: "满足", FAIL: "不满足", GONE: "未知"}
    return {
        "account_id": account["account_id"],
        "handle": account["handle"],
        "outcome": outcome,
        # 受众性别分布只列示；无值或无权限时为 None（界面显示未知），不参与命中
        "audience_gender": account.get(AUDIENCE_GENDER) or None,
        "checks": checks,
        "gaps": [c["text"] for c in checks if c["status"] == GONE],
        "reason": "；".join(f"[{FIELD_LABELS[c['field']]}·{labels[c['status']]}] {c['text']}" for c in checks),
        "values": values,
    }


def evaluate_accounts(doc: dict, filters: dict, as_of) -> dict:
    """对**已脱敏**导出逐个账号评估，按 平台:账号ID 去重（先出现者保留，后续记为重复）。

    未启用筛选时全部账号列为「命中」（仅列出，不代表满足任何画像）。
    """

    access = doc["field_access"]
    as_of = rules.parse_evaluated_at(as_of) if isinstance(as_of, str) else as_of
    seen: set[str] = set()
    results = []
    duplicates = 0
    for account in doc["accounts"]:
        key = account_key(doc["platform"], account["account_id"])
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        result = evaluate_account(account, filters, access, as_of)
        result = {"platform": doc["platform"], "account_key": key, **result}
        if not filters["enabled"]:
            result.update(outcome=HIT, checks=[], gaps=[], reason="未启用博主筛选条件：导出内账号全部列出", values={},
                          audience_gender=account.get(AUDIENCE_GENDER) or None)
        results.append(result)
    counts = {HIT: 0, UNKNOWN: 0, EXCLUDED: 0}
    for r in results:
        counts[r["outcome"]] += 1
    return {
        "platform": doc["platform"],
        "accounts": results,
        "total": len(doc["accounts"]),
        "unique_accounts": len(results),
        "duplicates": duplicates,
        "counts": counts,
        "hit_keys": sorted(r["account_key"] for r in results if r["outcome"] == HIT),
        "field_access": access,
        "filters": json.loads(json.dumps(filters)),
        "as_of": ocds_text(as_of),
        # 增长窗口的观察日锚点：导出观察日往前 N 天；界面须标明
        "anchor_date": doc["export"]["exported_at"],
    }


def ocds_text(moment) -> str:
    """评估时点的规范 UTC 文本（如 2026-12-03T00:00:00Z）。"""

    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def audience_gender_text(share: dict | None) -> str:
    """受众性别分布的展示文本；无值或无权限一律「未知」。"""

    if not share:
        return "未知"
    return " / ".join(f"{GENDER_SHARE_LABELS[k]} {share[k]:.0%}" for k in GENDER_SHARES if k in share)


def account_key(platform: str, account_id: str) -> str:
    """跨运行稳定的候选博主去重键：平台 + 账号 ID（不含昵称，改名不影响去重）。"""

    return f"{platform}:{account_id}"


def filter_permission(source: dict, filters: dict) -> dict | None:
    """采集前核对：启用的筛选字段须全部在数据源登记的授权范围内，且平台一致。

    返回 None 表示通过；否则返回阻断结论（缺 checked_at，由调用方补充当前时间）。
    只读数据源登记，不打开任何文件。
    """

    source_cfg = source.get("config") or {}
    platform = str(source_cfg.get("platform") or "").strip().lower()
    if filters.get("platform") and platform and platform != filters["platform"]:
        return {
            "allowed": False,
            "status": "platform_mismatch",
            "purpose": (source.get("allowed_purposes") or [""])[0],
            "reason": (
                f"筛选平台 {filters['platform']} 与数据源「{source['name']}」登记的平台 {platform} 不一致，"
                "已在采集前阻断，未打开导出文件。"
            ),
        }
    granted = source_cfg.get("field_permissions") or {}
    denied = [f"{FIELD_LABELS[f]}（{f}）" for f in used_fields(filters) if granted.get(f) != GRANTED]
    if not denied:
        return None
    return {
        "allowed": False,
        "status": "field_permission_missing",
        "purpose": (source.get("allowed_purposes") or [""])[0],
        "reason": (
            f"数据源「{source['name']}」未授权将以下字段用于筛选：{'、'.join(denied)}。"
            "已在采集前阻断，未打开导出文件。请在数据源页补录授权，或关闭对应的筛选条件。"
        ),
    }
