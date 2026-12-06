"""W2/W4 本地 Web 工作台页面渲染与表单解析（免登录中文页面）。

职责边界：
- 只负责 HTML 页面渲染与 application/x-www-form-urlencoded 表单字段解析。
- 严格复用 workbench.WorkbenchStore / workbench.compare_runs，不修改 web.py / cli.py / workbench.py。
- 兼容 Python 3.11+（不嵌套 f-string，表达式内不用反斜杠）。
- 无 W4 数据或无状态时如实展示空值「—」，绝不编造数字，不伪造未核实的旧批次 Scout 归属。
- 所有操作表单均为真实可提交的原生 HTML <form method="post">，禁用 JS 时仍可完整提交。
"""

from __future__ import annotations

import html
import json
from urllib.parse import quote, urlencode

from . import workbench

try:
    from . import demand_pilot  # noqa: F401 - 导入即向主线注册需求线索运营批次路由
    demand_pilot.register()
except Exception:  # noqa: BLE001 - 可选模块
    demand_pilot = None

try:
    from . import product_sources_ui  # noqa: F401 - 导入即向主线注册商品目录查询路由；缺失不影响页面
except Exception:  # noqa: BLE001 - 可选模块
    product_sources_ui = None

from . import creator_discovery
from . import youtube_discovery
try:
    from . import creator_discovery_ui  # noqa: F401 - 导入即向主线注册预览与演示路由
    creator_discovery_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    creator_discovery_ui = None
try:
    from . import youtube_discovery_ui  # noqa: F401 - 导入即向主线注册 YouTube 预览/重跑/标记路由
    youtube_discovery_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    youtube_discovery_ui = None
try:
    from . import pathb_demand_ui  # noqa: F401 - 导入即向主线注册路径 B 单条需求复核路由
    pathb_demand_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    pathb_demand_ui = None
try:
    from . import pathb_comments_ui  # noqa: F401 - 导入即注册 P1 YouTube 评论取证路由（独立 worker 维护）
    pathb_comments_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    pathb_comments_ui = None
try:
    from . import pathb_analysis_ui  # noqa: F401 - 导入即注册 P0 批量分析与待复核候选路由
    pathb_analysis_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    pathb_analysis_ui = None
try:
    from . import pathb_aggregate_ui  # noqa: F401 - 导入即注册 P1 跨视频需求聚合路由
    pathb_aggregate_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    pathb_aggregate_ui = None
try:
    from . import pathb_supply_ui  # noqa: F401 - 导入即注册 P1 竞争与供给路由
    pathb_supply_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    pathb_supply_ui = None
try:
    from . import scout_schedule_ui  # noqa: F401 - 导入即注册 P1 定时增量路由
    scout_schedule_ui.register()
except Exception:  # noqa: BLE001 - 可选模块
    scout_schedule_ui = None


PATH_LABELS = {
    "procurement": "跨境小批量采购（路径 A）",
    "creator": "博主定制产品（路径 B）",
}

SCOUT_STATUS_LABELS = {
    "enabled": "已启用",
    "draft": "草稿",
}

OUTCOME_LABELS = {
    "pass": "通过",
    "reject": "淘汰",
    "verify": "待核实",
    "blocked": "阻断",
}

TRIGGER_LABELS = {
    "manual": "手动运行",
    "scheduled": "计划运行",
    "retry": "中断重试",
    "preview": "预览",
}

ACCESS_MODE_LABELS = {
    "api": "公开接口",
    "replay_file": "录制回放包",
    "operator_file": "授权运营文件",
    "creator_export_file": "博主发现合规导出",
    "youtube_data_api": "YouTube 公开只读接口",
    "rss": "RSS 订阅（待适配）",
    "web": "网页抓取（待适配）",
}

ASSESS_CSS_URL = "/static/webassess.css"

# 首页数据口径两态，标签与 W4 webfollow.DATA_CLASS_LABELS 保持同一措辞
MODE_LABELS = {"operational": "运营数据", "simulated": "演示 / 模拟数据"}

FORUM_CONNECTOR = "stackexchange-forum"
FORUM_SUPPORTED_MODE = "stackexchange-api"

STAGE_ICONS = {
    "source": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 3 7.5 12 12l9-4.5L12 3Zm-9 9 9 4.5 9-4.5M3 16.5 12 21l9-4.5"/></svg>',
    "pooling": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18l-7 8v6l-4-2v-4L3 5Z"/></svg>',
    "screening": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16M9 4v4M15 10v4M11 16v4"/></svg>',
    "coarse": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h12M4 17h8"/></svg>',
    "fine": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 19V11M10 19V7M15 19v-5M20 19V4"/></svg>',
    "validation": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 5 6v6c0 4.5 3 7.8 7 9 4-1.2 7-4.5 7-9V6l-7-3Zm-3 9 2 2 4-4"/></svg>',
    "implementation": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M4.2 7.5l2.2 1.3M17.6 15.2l2.2 1.3M4.2 16.5l2.2-1.3M17.6 8.8l2.2-1.3"/></svg>',
    "delivery": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4 7v10l8 4 8-4V7l-8-4Zm0 8 8-4M12 11 4 7m8 4v10"/></svg>',
    "maintenance": '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0 5 5l-8.4 8.4a2 2 0 1 1-2.8-2.8l8.4-8.4a4 4 0 0 0-2.2-2.2Z"/></svg>',
}

PATH_ICONS = {
    "procurement": '<svg class="ico ico-lg" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9V4h12v5M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M6 14h12v6H6v-6Z"/></svg>',
    "creator": '<svg class="ico ico-lg" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 8h12l1 12H5L6 8Zm3 0a3 3 0 0 1 6 0"/></svg>',
    "forum": '<svg class="ico ico-lg" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v11H9l-5 4V5Z"/></svg>',
}

STAGE_ORDER = tuple(
    key for _, items in workbench.STAGE_GROUPS for key, _ in items
)

STAGE_TITLES = {
    key: label for _, items in workbench.STAGE_GROUPS for key, label in items
}

STAGE_DESCRIPTIONS = {
    "source": "选择已授权的数据源与采集参数；保存配置与运行采集是两个独立动作。",
    "pooling": "定义去重主键与跨运行归并规则，重复触发或中断重试不增加商机与证据计数。",
    "screening": "设置硬规则与附加筛选条件；命中禁止项阻断，缺失关键信息进入待核实队列。",
    "coarse": "配置四维度权重与粗排通过阈值，筛选值得投入核实精力的候选商机。",
    "fine": "为商机详情指定默认收益模型与输入参考，Web 与 CLI 共用同一套公式。",
    "validation": "设置验证任务的默认报价时限与负责人，用于询价或 Demo 推进跟踪。",
    "implementation": "为每条进入实施的商机设置交接要求。",
    "delivery": "为每条完成实施、准备交付验收的商机设置交接要求。",
    "maintenance": "为交付后进入持续服务或复购跟进的商机设置交接要求。",
}


# ---------------------------------------------------------------- 基础渲染工具


def e(value) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def safe_external_url(url: str | None) -> str:
    text = (url or "").strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    return ""


def ext_link(url: str | None, label: str, *, css: str = "") -> str:
    safe = safe_external_url(url)
    if not safe:
        return f'<span class="sub">{e(label)}</span>'
    cls = f' class="{e(css)}"' if css else ""
    return f'<a{cls} href="{e(safe)}" target="_blank" rel="noopener noreferrer">{e(label)}</a>'


def badge(text: str, kind: str = "grey") -> str:
    return f'<span class="badge badge-{e(kind)}">{e(text)}</span>'


def when(text: str | None) -> str:
    if not text:
        return "—"
    cleaned = str(text).replace("T", " ").replace("+00:00", " UTC")
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + " UTC"
    return e(cleaned)


def short_sha(sha: str | None) -> str:
    if not sha:
        return "—"
    return str(sha)[:12]


def num_or_dash(val) -> str:
    if val is None or val == "":
        return "—"
    return e(val)


def kv_list(pairs: list[tuple[str, str]]) -> str:
    parts = [f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in pairs]
    return '<dl class="kv">' + "".join(parts) + "</dl>"


def outcome_badge(outcome: str | None) -> str:
    code = (outcome or "").strip()
    kind_map = {"pass": "green", "reject": "grey", "verify": "amber", "blocked": "red"}
    label = OUTCOME_LABELS.get(code, code or "—")
    return badge(label, kind_map.get(code, "grey"))


def run_status_badge(status: str | None) -> str:
    code = (status or "").strip()
    kind_map = {
        "succeeded": "green",
        "running": "blue",
        "queued": "blue",
        "failed": "red",
        "blocked": "amber",
    }
    label = workbench.RUN_STATUS_LABELS.get(code, code or "—")
    return badge(label, kind_map.get(code, "grey"))


def policy_badge(policy: str | None) -> str:
    code = (policy or "").strip()
    kind_map = {"allowed": "green", "forbidden": "red", "missing_auth": "amber"}
    label = workbench.USAGE_POLICY_LABELS.get(code, code or "—")
    return badge(label, kind_map.get(code, "grey"))


def data_class_badge(data_class: str | None) -> str:
    code = (data_class or "").strip()
    kind_map = {"real": "green", "operational": "green", "replay": "amber", "simulated": "purple"}
    label = workbench.DATA_CLASS_LABELS.get(code, code or "—")
    return badge(label, kind_map.get(code, "grey"))


def _form_str(form: dict | None, key: str, default: str = "") -> str:
    if not form or key not in form:
        return default
    val = form[key]
    if isinstance(val, list):
        return str(val[0]) if val else default
    return str(val)


def _form_list(form: dict | None, key: str) -> list[str]:
    if not form or key not in form:
        return []
    val = form[key]
    if isinstance(val, list):
        return [str(v) for v in val]
    return [str(val)]


def _form_bool(form: dict | None, key: str, default: bool = False) -> bool:
    if not form or key not in form:
        return default
    raw = _form_str(form, key, "").strip().lower()
    return raw in ("1", "true", "on", "yes")


def _split_keywords(text: str) -> list[str]:
    cleaned = text.replace("，", ",").replace("\n", ",").replace(";", ",")
    seen: list[str] = []
    for part in cleaned.split(","):
        word = part.strip()
        if word and word not in seen:
            seen.append(word)
    return seen


def _is_forum_source(source: dict | None) -> bool:
    if not source:
        return False
    cfg = source.get("config") or {}
    return source.get("connector") == FORUM_CONNECTOR or "site" in cfg or cfg.get("mode") in (
        FORUM_SUPPORTED_MODE, "rss", "web",
    )


def _source_mode_label(source: dict) -> str:
    cfg = source.get("config") or {}
    if _is_forum_source(source):
        mode = cfg.get("mode") or FORUM_SUPPORTED_MODE
        if mode != FORUM_SUPPORTED_MODE:
            return f"论坛 · {mode}（待适配）"
        if cfg.get("replay_dir"):
            return "论坛 API · 合成回放"
        return "Stack Exchange API"
    return ACCESS_MODE_LABELS.get(source.get("access_mode", ""), source.get("access_mode", "—"))


def _scout_icon_key(scout: dict) -> str:
    lv = scout.get("latest_version") or {}
    src_id = ((lv.get("config") or {}).get("source") or {}).get("source_id") or ""
    if "forum" in src_id or "stackexchange" in src_id or ((lv.get("config") or {}).get("source") or {}).get("forum_site"):
        return "forum"
    return scout.get("path_type") or "procurement"


# ---------------------------------------------------------------- 共用顶栏与整页壳


def render_topbar(active_tab: str = "scouts") -> str:
    tabs = [
        ("scouts", "探测流程", "/scouts"),
        ("sources", "数据源", "/sources"),
        ("batches", "批次记录", "/batches"),
        ("demands", "需求线索", "/demand-pilot"),
        ("creator-discovery", "路径 B · 发现博主", "/creator-discovery"),
        ("pathb-demands", "路径 B · 单条需求", "/demands"),
        ("pathb-aggregate", "路径 B · 需求聚合", "/pathb/aggregate"),
        ("pathb-supply", "路径 B · 竞争与供给", "/pathb/supply"),
        ("schedules", "定时增量", "/schedules"),
    ]
    nav_links = []
    for key, label, href in tabs:
        cls = "tab is-active" if key == active_tab else "tab"
        nav_links.append(f'<a class="{cls}" href="{href}">{e(label)}</a>')
    return (
        '<header class="topbar">'
        '<a class="brand" href="/scouts"><img src="/static/boar.png" alt="小野猪标志">Pigsy Scout</a>'
        '<span class="brand-sep" aria-hidden="true"></span>'
        '<nav class="tabs" aria-label="主导航">' + "".join(nav_links) + "</nav>"
        "</header>"
    )


def render_page(
    title: str,
    body: str,
    *,
    active_tab: str = "scouts",
    sourcebar_html: str = "",
    notice: str = "",
    error: str = "",
    extra_head: str = "",
) -> str:
    """整页壳。主线 web.page() 可用时委托之（共用顶栏/导航/sourcebar，保持 W1 样式一致）。"""

    alerts = []
    if notice:
        alerts.append(f'<div class="notice notice-ok" role="status">{e(notice)}</div>')
    if error:
        alerts.append(f'<div class="notice notice-bad" role="alert">{e(error)}</div>')
    alert_html = "".join(alerts)
    full_body = alert_html + body
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{e(title)} · Pigsy Scout</title>"
        '<link rel="icon" href="/static/boar.png">'
        '<link rel="stylesheet" href="/static/app.css">'
        f"{extra_head}"
        "</head><body>"
        f"{render_topbar(active_tab)}"
        f"{sourcebar_html}"
        f"<main>{full_body}</main>"
        '<script src="/static/app.js" defer></script>'
        "</body></html>"
    )


# ---------------------------------------------------------------- 表单解析（供主线 POST 路由直接复用）


def parse_status_form(form: dict) -> str:
    status = _form_str(form, "status", "").strip()
    if status not in ("draft", "enabled"):
        raise workbench.WorkbenchError(f"无效的 Scout 状态：{status or '（空）'}")
    return status


def parse_run_form(form: dict) -> dict:
    trigger_kind = _form_str(form, "trigger_kind", "manual").strip() or "manual"
    if trigger_kind not in ("manual", "scheduled"):
        raise workbench.WorkbenchError(f"无效的运行触发类型：{trigger_kind}")
    return {
        "version_id": _form_str(form, "version_id", "").strip() or None,
        "trigger_kind": trigger_kind,
        "window_from": _form_str(form, "window_from", "").strip() or None,
        "window_to": _form_str(form, "window_to", "").strip() or None,
        "input_override": _form_str(form, "input_override", "").strip() or None,
        "evaluated_at": _form_str(form, "evaluated_at", "").strip() or None,
    }


def parse_preview_form(form: dict) -> dict:
    return {
        "purpose": _form_str(form, "purpose", "").strip() or None,
        "stages": _form_str(form, "stages", "").strip() or None,
        "window_from": _form_str(form, "window_from", "").strip() or None,
        "window_to": _form_str(form, "window_to", "").strip() or None,
        "file_override": _form_str(form, "file_override", "").strip() or None,
    }


def parse_source_form(form: dict, *, existing_source: dict | None = None) -> dict:
    name = _form_str(form, "name", "").strip()
    connector = _form_str(
        form,
        "connector",
        (existing_source or {}).get("connector", ""),
    ).strip()
    access_mode = _form_str(
        form,
        "access_mode",
        (existing_source or {}).get("access_mode", ""),
    ).strip()
    description = _form_str(form, "description", "").strip()
    data_scope = _form_str(form, "data_scope", "").strip()
    auth_subject = _form_str(form, "auth_subject", "").strip()
    allowed_purposes = [p.strip() for p in _form_list(form, "allowed_purposes") if p.strip()]
    usage_policy = _form_str(form, "usage_policy", "missing_auth").strip() or "missing_auth"
    auth_note = _form_str(form, "auth_note", "").strip()
    endpoint_or_path = _form_str(form, "endpoint_or_path", "").strip()

    raw_rate = _form_str(form, "rate_limit_per_hour", "60").strip()
    try:
        rate_limit = int(raw_rate)
    except ValueError:
        raise workbench.WorkbenchError("每小时频率上限必须是整数") from None

    config = json.loads(json.dumps((existing_source or {}).get("config") or {}))

    # 论坛专属结构化字段（不要求手写 JSON）
    forum_mode = _form_str(form, "forum_mode", "").strip()
    forum_site = _form_str(form, "forum_site", "").strip()
    forum_url = _form_str(form, "forum_url", "").strip()
    forum_keywords_raw = _form_str(form, "forum_keywords", "").strip()
    forum_window = _form_str(form, "forum_window_days", "").strip()
    forum_interval = _form_str(form, "forum_min_interval_seconds", "").strip()
    forum_max_pages = _form_str(form, "forum_max_pages", "").strip()
    forum_pagesize = _form_str(form, "forum_pagesize", "").strip()
    forum_replay_dir = _form_str(form, "forum_replay_dir", "").strip()

    is_forum = connector == FORUM_CONNECTOR or bool(forum_mode or forum_site)
    if is_forum:
        if forum_mode:
            config["mode"] = forum_mode
        elif "mode" not in config:
            config["mode"] = FORUM_SUPPORTED_MODE
        if forum_site:
            config["site"] = forum_site
        if forum_url:
            config["url"] = forum_url
            if not endpoint_or_path:
                endpoint_or_path = forum_url
        elif endpoint_or_path and "url" not in config:
            config["url"] = endpoint_or_path
        if forum_keywords_raw:
            config["keywords"] = _split_keywords(forum_keywords_raw)
        for cfg_key, raw_val, label in (
            ("window_days", forum_window, "论坛观察窗口天数"),
            ("min_interval_seconds", forum_interval, "论坛最小请求间隔秒数"),
            ("max_pages", forum_max_pages, "论坛每次最多页数"),
            ("pagesize", forum_pagesize, "论坛每页条数"),
        ):
            if raw_val:
                try:
                    config[cfg_key] = int(raw_val)
                except ValueError:
                    raise workbench.WorkbenchError(f"{label}必须是整数") from None
        if forum_replay_dir:
            config["replay_dir"] = forum_replay_dir
        elif "forum_replay_dir" in form and not forum_replay_dir:
            config.pop("replay_dir", None)
        if not allowed_purposes:
            allowed_purposes = ["forum_scouting"]

    # 博主发现导出：平台与字段权限是数据源登记的一部分（勾选 = 运营记录的授权，未勾选一律 not_granted）
    if "discovery_fields_present" in form:
        config["platform"] = _form_str(form, "discovery_platform", "").strip().lower()
        granted = set(_form_list(form, "field_permissions"))
        config["field_permissions"] = {
            f: ("granted" if f in granted else "not_granted") for f in creator_discovery.PERMISSION_FIELDS
        }

    create_kwargs = {
        "name": name,
        "connector": connector,
        "access_mode": access_mode,
        "description": description,
        "data_scope": data_scope,
        "auth_subject": auth_subject,
        "allowed_purposes": allowed_purposes,
        "usage_policy": usage_policy,
        "auth_note": auth_note,
        "rate_limit_per_hour": rate_limit,
        "endpoint_or_path": endpoint_or_path,
        "config": config,
    }
    update_kwargs = {
        "name": name,
        "description": description,
        "data_scope": data_scope,
        "auth_subject": auth_subject,
        "allowed_purposes": allowed_purposes,
        "usage_policy": usage_policy,
        "auth_note": auth_note,
        "rate_limit_per_hour": rate_limit,
        "endpoint_or_path": endpoint_or_path,
    }
    if "discovery_fields_present" in form:
        update_kwargs["config"] = config
    return {"create": create_kwargs, "update": update_kwargs, "config": config}


def parse_scout_form(form: dict, *, existing_config: dict | None = None) -> dict:
    """将 9 阶段 HTML 表单解析为 workbench.create_scout / save_scout_version 所需的配置字典。"""

    name = _form_str(form, "name", "").strip()
    path_type = _form_str(form, "path_type", "procurement").strip() or "procurement"
    source_id = _form_str(form, "source_id", "").strip()
    change_note = _form_str(form, "change_note", "").strip()
    base_version_id = _form_str(form, "base_version_id", "").strip() or None
    save_mode = _form_str(form, "save_mode", "new_version").strip()
    create_new_version = save_mode != "update_draft"

    base = (
        json.loads(json.dumps(existing_config))
        if existing_config
        else workbench.default_scout_config(path_type, source_id or None)
    )

    # 1. 采集来源
    src_cfg = dict(base.get("source") or {})
    src_cfg["source_id"] = source_id
    purpose = _form_str(form, "source_purpose", src_cfg.get("purpose", "")).strip()
    if purpose:
        src_cfg["purpose"] = purpose

    for field in ("stages", "initial_from", "replay_file", "operator_file", "manual_web_note"):
        if f"source_{field}" in form:
            src_cfg[field] = _form_str(form, f"source_{field}", "").strip()

    for field, label in (("page_size", "每页条数"), ("max_window_minutes", "最大窗口（分钟）")):
        raw = _form_str(form, f"source_{field}", "").strip()
        if raw:
            try:
                src_cfg[field] = int(raw)
            except ValueError:
                raise workbench.WorkbenchError(f"{label}必须是整数") from None

    # 论坛按字段配置（仅当提交了对应字段时写入）
    if "forum_keywords" in form:
        kw_raw = _form_str(form, "forum_keywords", "").strip()
        if kw_raw:
            src_cfg["forum_keywords"] = _split_keywords(kw_raw)
        else:
            src_cfg.pop("forum_keywords", None)
    for fkey, label in (
        ("forum_window_days", "论坛观察窗口天数"),
        ("forum_min_interval_seconds", "论坛最小请求间隔秒数"),
        ("forum_max_pages", "论坛每次最多页数"),
        ("forum_pagesize", "论坛每页条数"),
        ("forum_schedule_minutes", "论坛计划运行间隔分钟数"),
    ):
        if fkey in form:
            raw = _form_str(form, fkey, "").strip()
            if raw:
                try:
                    src_cfg[fkey] = int(raw)
                except ValueError:
                    raise workbench.WorkbenchError(f"{label}必须是整数") from None
            else:
                src_cfg.pop(fkey, None)

    # 2. 入池去重
    pooling_cfg = dict(base.get("pooling") or {})
    if "pooling_dedup_key" in form:
        pooling_cfg["dedup_key"] = _form_str(form, "pooling_dedup_key", "").strip()
    if "pooling_merge_rule" in form:
        pooling_cfg["merge_rule"] = _form_str(form, "pooling_merge_rule", "").strip()

    # 3. 初筛规则
    screen_cfg = dict(base.get("screening") or {})
    if "screening_fields_present" in form:
        screen_cfg["tender_deadline_enabled"] = _form_bool(form, "screening_tender_deadline_enabled", False)
        screen_cfg["creator_auth_gate"] = _form_bool(form, "screening_creator_auth_gate", False)
    if "screening_tender_deadline_version" in form:
        screen_cfg["tender_deadline_version"] = (
            _form_str(form, "screening_tender_deadline_version", "1.0.0").strip() or "1.0.0"
        )
    if "screening_evaluated_at" in form:
        screen_cfg["evaluated_at"] = _form_str(form, "screening_evaluated_at", "").strip()
    if "screening_title_keywords" in form:
        screen_cfg["title_keywords"] = _form_str(form, "screening_title_keywords", "").strip()
    if "screening_exclude_keywords" in form:
        screen_cfg["exclude_keywords"] = _form_str(form, "screening_exclude_keywords", "").strip()
    if "screening_min_amount" in form:
        raw_min = _form_str(form, "screening_min_amount", "").strip()
        if raw_min == "":
            screen_cfg["min_amount"] = None
        else:
            try:
                screen_cfg["min_amount"] = float(raw_min)
            except ValueError:
                raise workbench.WorkbenchError("最低金额门槛必须是数字") from None

    # 路径 B 按条件发现博主：仅当表单带该区块时写入；无筛选的历史版本不受影响
    discovery_raw = creator_discovery_ui.parse_filter_form(form)
    if discovery_raw is not None:
        screen_cfg["creator_discovery"] = discovery_raw
    if youtube_discovery_ui is not None:
        yt_raw = youtube_discovery_ui.parse_filter_form(form)
        if yt_raw is not None:
            screen_cfg["youtube_discovery"] = yt_raw

    # 4. 粗排
    coarse_cfg = dict(base.get("coarse") or {})
    weights = dict(coarse_cfg.get("weights") or {})
    for dim in ("demand_intensity", "payer_identifiability", "supply_fit", "verify_cost"):
        key = f"coarse_w_{dim}"
        if key in form:
            raw = _form_str(form, key, "").strip()
            try:
                weights[dim] = float(raw)
            except ValueError:
                raise workbench.WorkbenchError(f"粗排权重 {dim} 必须是数字") from None
    coarse_cfg["weights"] = weights
    if "coarse_pass_min" in form:
        raw_pass = _form_str(form, "coarse_pass_min", "0.5").strip()
        try:
            coarse_cfg["coarse_pass_min"] = float(raw_pass)
        except ValueError:
            raise workbench.WorkbenchError("粗排通过阈值必须是 0–1 的数字") from None

    # 5. 精排
    fine_cfg = dict(base.get("fine") or {})
    if "fine_model_id" in form:
        fine_cfg["model_id"] = _form_str(form, "fine_model_id", "").strip() or fine_cfg.get("model_id", "")
    if "fine_inputs_file" in form:
        fine_cfg["inputs_file"] = _form_str(form, "fine_inputs_file", "").strip()

    # 6. 验证
    val_cfg = dict(base.get("validation") or {})
    if "validation_quote_deadline_hours" in form:
        raw_qh = _form_str(form, "validation_quote_deadline_hours", "72").strip()
        try:
            val_cfg["quote_deadline_hours"] = int(raw_qh)
        except ValueError:
            raise workbench.WorkbenchError("报价时限（小时）必须是整数") from None
    if "validation_default_owner" in form:
        val_cfg["default_owner"] = _form_str(form, "validation_default_owner", "ops-team").strip() or "ops-team"

    # 7-9. 实施 / 交付 / 维护交接要求
    followup: dict[str, dict] = {}
    for stage_key in ("implementation", "delivery", "maintenance"):
        default_stage = json.loads(json.dumps(workbench.DEFAULT_FOLLOWUP[stage_key]))
        stage_cfg = dict(base.get(stage_key) or default_stage)
        cond_key = f"{stage_key}_entry_condition"
        if cond_key in form:
            stage_cfg["entry_condition"] = _form_str(form, cond_key, "").strip()
        names_key = f"{stage_key}_field_name"
        reqs_key = f"{stage_key}_field_req"
        if names_key in form:
            names = _form_list(form, names_key)
            reqs = _form_list(form, reqs_key)
            fields = []
            for idx, raw_fname in enumerate(names):
                fname = raw_fname.strip()
                if not fname:
                    continue
                req = reqs[idx].strip() if idx < len(reqs) and reqs[idx].strip() in ("必填", "选填") else "必填"
                fields.append({"name": fname, "requirement": req})
            stage_cfg["fields"] = fields
        next_key = f"{stage_key}_next_stage"
        if next_key in form:
            stage_cfg["next_stage"] = _form_str(form, next_key, default_stage["next_stage"]).strip()
        followup[stage_key] = stage_cfg

    config = {
        "source": src_cfg,
        "pooling": pooling_cfg,
        "screening": screen_cfg,
        "coarse": coarse_cfg,
        "fine": fine_cfg,
        "validation": val_cfg,
        "implementation": followup["implementation"],
        "delivery": followup["delivery"],
        "maintenance": followup["maintenance"],
    }
    return {
        "name": name,
        "path_type": path_type,
        "change_note": change_note,
        "base_version_id": base_version_id,
        "create_new_version": create_new_version,
        "config": config,
    }


# ---------------------------------------------------------------- 首页：探测流程总览与列表


def _extract_overview_metrics(wb: workbench.WorkbenchStore, metrics: dict | None, days: int, mode: str) -> dict:
    """统一解析 W4 后端指标或回退到工作台诚实空值（绝不编造数字）。

    返回的 "mode" 是实际生效口径：有 W4 指标时取其 data_class（W4 实际按哪个口径算的），
    徽标、下拉选中项、下钻链接与列表隐藏域都必须用它，不能各取各的默认值。
    """

    if metrics is not None and metrics.get("data_class") in MODE_LABELS:
        mode = metrics["data_class"]
    default_drill = {
        key: f"/overview/drilldown/{key}?{urlencode({'mode': mode, 'window_days': days})}"
        for key in ("total_scouts", "active_scouts", "discovered", "effective", "validated")
    }
    if metrics is not None:
        # W4 FollowStore.overview_metrics 形状：stats{五项计数} + drilldown{各指标明细行} + data_class/window_days
        stats = metrics.get("stats") if isinstance(metrics.get("stats"), dict) else metrics
        kpis = stats.get("kpis") if isinstance(stats.get("kpis"), dict) else stats

        def _val(key: str):
            raw = kpis.get(key)
            if isinstance(raw, dict):
                return raw.get("count", raw.get("value"))
            return raw

        drilldowns = dict(default_drill)
        if isinstance(metrics.get("drilldowns"), dict):
            drilldowns.update(metrics["drilldowns"])
        # 按 Scout 聚合发现 / 有效 / 通过验证（仅用于流程列表的每行数字）
        drill = metrics.get("drilldown") if isinstance(metrics.get("drilldown"), dict) else {}
        per_scout: dict[str, dict] = {}
        for metric_key, rows in (
            ("discovered", drill.get("discovered") or []),
            ("effective", drill.get("effective") or []),
            ("validated", drill.get("validated") or []),
        ):
            for row in rows:
                for sid in row.get("scout_ids") or []:
                    per_scout.setdefault(sid, {"discovered": 0, "effective": 0, "validated": 0})
                    per_scout[sid][metric_key] += 1
        return {
            "has_w4": True,
            "mode": mode,
            "source_label": metrics.get("data_class_label") or MODE_LABELS[mode],
            "values": {
                "total_scouts": _val("total_scouts"),
                "active_scouts": _val("active_scouts"),
                "discovered": _val("discovered"),
                "effective": _val("effective"),
                "validated": _val("validated"),
            },
            "drilldowns": drilldowns,
            "per_scout": per_scout if per_scout else (
                metrics.get("per_scout") if isinstance(metrics.get("per_scout"), dict) else {}
            ),
        }

    # 无 W4 后端时：只从 WorkbenchStore 读取已有真实统计，有效商机与通过验证展示空值「—」
    stats = wb.overview_stats()
    return {
        "has_w4": False,
        "mode": mode,
        "source_label": f"{MODE_LABELS[mode]} · 有效/验证待接入",
        "values": {
            "total_scouts": stats["total_scouts"],
            "active_scouts": stats["active_scouts"],
            "discovered": stats["discovered"],
            "effective": None,
            "validated": None,
        },
        "drilldowns": {},
        "per_scout": {},
    }


def render_overview(
    wb: workbench.WorkbenchStore,
    *,
    days: int = 30,
    mode: str = "operational",
    query: str = "",
    status_filter: str = "",
    path_filter: str = "",
    metrics: dict | None = None,
    notice: str = "",
    error: str = "",
) -> str:
    """探测流程首页（对齐 design/scout-overview-v3.png）。"""

    m = _extract_overview_metrics(wb, metrics, days, mode)
    mode = m["mode"]  # 实际生效口径：下拉 / 徽标 / 下钻 / 隐藏域统一用它
    all_scouts = wb.list_scouts(query=query)
    scouts = []
    for sc in all_scouts:
        if status_filter and sc["status"] != status_filter:
            continue
        if path_filter == "forum":
            if _scout_icon_key(sc) != "forum":
                continue
        elif path_filter and sc["path_type"] != path_filter:
            continue
        scouts.append(sc)

    # 数据概览五项指标卡
    kpi_defs = (
        ("total_scouts", "Scout 总数", "含草稿，跨版本计一次"),
        ("active_scouts", "活跃 Scout", "期间至少成功运行一次"),
        ("discovered", "发现商机", "去重入池需求数"),
        ("effective", "有效商机", "已有合格买家确认"),
        ("validated", "通过验证", "有效报价且买家明确推进"),
    )
    kpi_cells = []
    for key, label, tip in kpi_defs:
        val = m["values"].get(key)
        is_empty = val is None
        val_cls = "kpi-num is-empty" if is_empty else "kpi-num"
        val_text = "—" if is_empty else e(val)
        href = m["drilldowns"].get(key)
        if href and not is_empty:
            inner = (
                f'<a class="kpi-link" href="{e(href)}" title="{e(tip)}">'
                f'<span class="{val_cls}">{val_text}</span>'
                f'<span class="kpi-label">{e(label)}</span>'
                "</a>"
            )
        else:
            note_html = '<span class="kpi-note">待接入</span>' if is_empty and not m["has_w4"] else ""
            inner = (
                f'<div class="kpi-static" title="{e(tip)}">'
                f'<span class="{val_cls}">{val_text}</span>'
                f'<span class="kpi-label">{e(label)}</span>'
                f"{note_html}</div>"
            )
        kpi_cells.append(f'<div class="kpi-item" data-kpi="{e(key)}">{inner}</div>')

    # 期间与口径筛选表单
    day_options = []
    for d_val, d_label in ((7, "近 7 天"), (30, "近 30 天"), (90, "近 90 天"), (365, "近 365 天")):
        sel = " selected" if int(days) == d_val else ""
        day_options.append(f'<option value="{d_val}"{sel}>{e(d_label)}</option>')
    mode_options = []
    for m_val, m_label in MODE_LABELS.items():
        sel = " selected" if mode == m_val else ""
        mode_options.append(f'<option value="{m_val}"{sel}>{e(m_label)}</option>')

    filter_hidden = ""
    if query:
        filter_hidden += f'<input type="hidden" name="q" value="{e(query)}">'
    if status_filter:
        filter_hidden += f'<input type="hidden" name="status" value="{e(status_filter)}">'
    if path_filter:
        filter_hidden += f'<input type="hidden" name="path_type" value="{e(path_filter)}">'

    overview_card = (
        '<section class="card" id="overview-metrics">'
        '<div class="card-head">'
        f'<div class="title-row"><h2>数据概览</h2>{badge(m["source_label"], "green" if m["has_w4"] else "amber")}</div>'
        '<form class="inline-form" method="get" action="/overview">'
        f'<select id="overview-mode" name="mode" class="select-sm" aria-label="数据口径">'
        f'{"".join(mode_options)}</select>'
        f'<select id="overview-days" name="window_days" class="select-sm" aria-label="统计周期">'
        f'{"".join(day_options)}</select>'
        '<button type="submit" class="btn btn-ghost btn-sm">应用</button>'
        "</form></div>"
        '<div class="kpi-strip">' + "".join(kpi_cells) + "</div>"
        '<div class="sub" style="margin-top:6px">口径：Scout 总数含草稿、跨版本计一次；活跃 Scout 为所选期间内至少成功运行一次；'
        '发现商机按需求跨 Scout 去重；有效商机与通过验证取自验证记录。无数据时显示「—」，不估算。</div>'
        "</section>"
    )

    # 流程列表
    status_opts = []
    for sv, sl in (("", "全部状态"), ("enabled", "已启用"), ("draft", "草稿")):
        sel = " selected" if status_filter == sv else ""
        status_opts.append(f'<option value="{sv}"{sel}>{e(sl)}</option>')
    path_opts = []
    for pv, pl in (("", "全部路径"), ("procurement", "跨境采购 · 路径 A"), ("creator", "博主定制 · 路径 B"), ("forum", "社区论坛")):
        sel = " selected" if path_filter == pv else ""
        path_opts.append(f'<option value="{pv}"{sel}>{e(pl)}</option>')

    rows_html = []
    for sc in scouts:
        sid = sc["scout_id"]
        lv = sc.get("latest_version")
        vtag = lv["version_tag"] if lv else "—"
        icon_key = _scout_icon_key(sc)
        icon_svg = PATH_ICONS.get(icon_key, PATH_ICONS["procurement"])
        st_badge = badge(
            SCOUT_STATUS_LABELS.get(sc["status"], sc["status"]),
            "green" if sc["status"] == "enabled" else "grey",
        )
        per = m["per_scout"].get(sid) or {}
        # 列表每行与上方五项面板同口径（同数据性质、同时窗，均来自验证记录的下钻）：
        # 验证记录已接入时，当期没有该 Scout 的来源就记 0；未接入时记未知「—」。
        # 不回退到跨口径的全部历史 discovered_count，否则运营总览为 0 而列表显示模拟发现数。
        if m["has_w4"]:
            disc_val, eff_val, val_val = per.get("discovered", 0), per.get("effective", 0), per.get("validated", 0)
        else:
            disc_val = eff_val = val_val = None

        last_run = sc.get("last_run")
        if last_run:
            run_cell = (
                f'<a href="/runs/{e(last_run["run_id"])}">{run_status_badge(last_run["status"])}</a>'
                f'<div class="sub mono">{when(last_run["created_at"])}</div>'
            )
        else:
            run_cell = '<span class="sub">尚未运行</span>'

        rows_html.append(
            f'<tr data-scout-row="{e(sid)}">'
            '<td><div class="scout-name-cell">'
            f'<span class="scout-icon">{icon_svg}</span>'
            f'<div><a class="row-title" href="/scouts/{e(sid)}">{e(sc["name"])}</a>'
            f'<div class="sub mono">{e(vtag)} · {e(PATH_LABELS.get(sc["path_type"], sc["path_type"]))}</div></div>'
            "</div></td>"
            f"<td>{st_badge}</td>"
            f'<td class="num">{num_or_dash(disc_val)}</td>'
            f'<td class="num">{num_or_dash(eff_val)}</td>'
            f'<td class="num">{num_or_dash(val_val)}</td>'
            f"<td>{run_cell}</td>"
            '<td class="actions-cell">'
            f'<a href="/scouts/{e(sid)}">查看</a>'
            f'<a href="/scouts/{e(sid)}/edit">编辑</a>'
            f'<form class="inline-action" method="post" action="/scouts/{e(sid)}/run">'
            '<input type="hidden" name="trigger_kind" value="manual">'
            '<button type="submit" class="link-btn">运行</button></form>'
            "</td></tr>"
        )

    if rows_html:
        table_body = (
            '<table><thead><tr><th>Scout 名称</th><th>状态</th><th class="num">发现</th>'
            '<th class="num">有效</th><th class="num">通过验证</th><th>最近运行</th><th>操作</th></tr></thead>'
            '<tbody>' + "".join(rows_html) + "</tbody></table>"
        )
    else:
        empty_tip = "没有匹配的 Scout，可调整筛选条件或新建。" if (query or status_filter or path_filter) else "当前工作台还没有保存的 Scout。点击右上角「+ 新增 Scout」开始配置采购、博主定制或论坛探测流程。"
        table_body = (
            '<div class="empty-state">'
            f"<p>{e(empty_tip)}</p>"
            '<a class="btn btn-primary" href="/scouts/new">+ 新增 Scout</a>'
            "</div>"
        )

    list_card = (
        '<section class="card" id="scout-list">'
        '<div class="card-head">'
        "<h2>流程列表</h2>"
        '<form class="inline-form" method="get" action="/scouts">'
        f'<input type="hidden" name="days" value="{int(days)}">'
        f'<input type="hidden" name="mode" value="{e(mode)}">'
        f'<select name="status" class="select-sm" aria-label="按状态筛选">{"".join(status_opts)}</select>'
        f'<select name="path_type" class="select-sm" aria-label="按路径筛选">{"".join(path_opts)}</select>'
        f'<input type="search" name="q" class="input-sm" value="{e(query)}" placeholder="搜索 Scout">'
        '<button type="submit" class="btn btn-ghost btn-sm">筛选</button>'
        "</form></div>"
        f"{table_body}"
        f'<div class="card-foot">共 {len(scouts)} 个 Scout</div>'
        "</section>"
    )

    head = (
        '<div class="page-head page-head-split">'
        "<h1>探测流程</h1>"
        '<div class="head-actions">'
        '<a class="btn btn-primary" href="/scouts/new">+ 新增 Scout</a>'
        "</div></div>"
    )
    return render_page("探测流程", head + overview_card + list_card, active_tab="scouts", notice=notice, error=error)


# ---------------------------------------------------------------- Scout 新增与编辑（9 阶段表单）


def _stage_sidebar_html(active_stage: str, *, mode: str = "edit", base_url: str = "") -> str:
    parts = ['<aside class="stage-sidebar" aria-label="流程阶段"><h2>流程阶段</h2>']
    for group_title, items in workbench.STAGE_GROUPS:
        parts.append(f'<div class="stage-group-title">{e(group_title)}</div><ul class="stage-list">')
        for key, label in items:
            cls = "stage-nav-item is-active" if key == active_stage else "stage-nav-item"
            href = f"{base_url}&stage={key}" if (mode == "view" and "?" in base_url) else (
                f"{base_url}?stage={key}" if mode == "view" and base_url else f"#stage-{key}"
            )
            icon = STAGE_ICONS.get(key, "")
            parts.append(
                f'<li><a class="{cls}" href="{e(href)}" data-stage-link="{e(key)}">'
                f'<span class="stage-dot" aria-hidden="true"></span>{icon}<span>{e(label)}</span></a></li>'
            )
        parts.append("</ul>")
    parts.append("</aside>")
    return "".join(parts)


def _next_stage_key(stage_key: str) -> str | None:
    try:
        idx = STAGE_ORDER.index(stage_key)
    except ValueError:
        return None
    if idx + 1 < len(STAGE_ORDER):
        return STAGE_ORDER[idx + 1]
    return None


def _render_stage_footer(stage_key: str) -> str:
    nxt = _next_stage_key(stage_key)
    if nxt is None:
        return (
            '<div class="stage-next">'
            '<div class="sub">已完成全部 9 个阶段配置，点击右上角按钮即可保存（不自动运行）。</div>'
            "</div>"
        )
    nxt_label = STAGE_TITLES[nxt]
    return (
        '<div class="stage-next">'
        '<div class="field-label">下一阶段</div>'
        f'<a class="next-pill" href="#stage-{e(nxt)}" data-stage-link="{e(nxt)}">{e(nxt_label)} →</a>'
        '<div class="sub" style="margin-top:10px">阶段设置随 Scout 版本保存。</div>'
        "</div>"
    )


def render_scout_editor(
    wb: workbench.WorkbenchStore,
    *,
    scout: dict | None = None,
    version: dict | None = None,
    path_type: str = "procurement",
    source_id: str | None = None,
    stage: str = "source",
    form_values: dict | None = None,
    notice: str = "",
    error: str = "",
    discovery_preview: dict | None = None,
    youtube_preview: dict | None = None,
    youtube_terms_plan: dict | None = None,
    preset: str = "",
) -> str:
    """新增或编辑 Scout 的 9 阶段配置页（对齐 design/scout-editor-v3.png）。

    discovery_preview：路径 B「预览命中账号」的结果（与运行同一评估逻辑）；preset：演示入口的预填场景。
    """

    is_edit = scout is not None
    active_stage = stage if stage in STAGE_ORDER else "source"
    requested_path = (
        _form_str(form_values, "path_type", path_type) if form_values else path_type
    )
    # 论坛 Scout 在工作台框架中以 path_type="procurement" 保存（论坛规则放在 source 段）
    effective_path = scout["path_type"] if is_edit else (
        "creator" if requested_path == "creator" else "procurement"
    )

    sources = wb.list_sources()
    if requested_path == "forum":
        compatible_sources = [s for s in sources if _is_forum_source(s)] or [
            s for s in sources if s["connector"] != "operator"
        ]
    else:
        compatible_sources = [
            s for s in sources
            if (effective_path == "creator" and s["connector"] in workbench.cfg_mod.CREATOR_CONNECTORS)
            or (effective_path == "procurement" and s["connector"] not in workbench.cfg_mod.CREATOR_CONNECTORS)
        ]
        # 采购路径默认优先 Find a Tender（论坛数据源排在后面），避免新建采购 Scout 误打论坛实时接口
        compatible_sources.sort(key=lambda s: 1 if _is_forum_source(s) else 0)
    if not compatible_sources:
        compatible_sources = sources

    if requested_path == "forum" and not source_id and compatible_sources:
        source_id = compatible_sources[0]["source_id"]
    base_cfg = (
        version["config"]
        if version is not None
        else workbench.default_scout_config(
            effective_path,
            source_id or (compatible_sources[0]["source_id"] if compatible_sources else None),
        )
    )

    # 新建页不继承 default_scout_config 里的内置 fixture 路径：文件型字段以所选来源的实际端点预填，
    # 非文件型来源留空（留空 = 由 workbench 回退到来源端点）。否则选了自定义来源 A 也会被 fixture 覆盖。
    if version is None and not form_values:
        for key in ("replay_file", "operator_file"):
            (base_cfg.get("source") or {}).pop(key, None)
        (base_cfg.get("fine") or {}).pop("inputs_file", None)
        if base_cfg.get("source"):
            base_cfg["source"]["source_id"] = (
                source_id
                or (compatible_sources[0]["source_id"] if compatible_sources else None)
                or base_cfg["source"].get("source_id")
            )

    # 演示入口：预填 DIY / 美国 / 1 万–10 万 / 近 30 天增长率 ≥ 5%，并固定评估时点（预览与运行同时点）
    if version is None and not form_values and preset == creator_discovery_ui.DEMO_PRESET:
        base_cfg["screening"]["creator_discovery"] = json.loads(json.dumps(creator_discovery_ui.DEMO_FILTERS))
        base_cfg["screening"]["evaluated_at"] = "2026-12-03T00:00:00Z"

    # 如果有校验失败回显，优先叠加表单值
    if form_values:
        try:
            parsed = parse_scout_form(form_values, existing_config=base_cfg)
            cfg = parsed["config"]
            scout_name = parsed["name"]
            change_note = parsed["change_note"]
        except workbench.WorkbenchError:
            cfg = base_cfg
            scout_name = _form_str(form_values, "name", scout["name"] if is_edit else "")
            change_note = _form_str(form_values, "change_note", "")
    else:
        cfg = base_cfg
        scout_name = scout["name"] if is_edit else ""
        change_note = ""

    src_cfg = cfg.get("source") or {}
    selected_source_id = src_cfg.get("source_id") or (compatible_sources[0]["source_id"] if compatible_sources else "")
    selected_source = next((s for s in sources if s["source_id"] == selected_source_id), None)
    selected_is_forum = _is_forum_source(selected_source)
    # 文件型来源用其实际端点预填；其他来源留空（留空即继承来源端点）
    selected_endpoint = (selected_source or {}).get("endpoint_or_path") or ""
    if not selected_source or selected_source.get("access_mode") not in workbench.FILE_ACCESS_MODES:
        selected_endpoint = ""
    if version is None and not form_values:
        replay_default = selected_endpoint if (selected_source or {}).get("access_mode") == "replay_file" else ""
        # 博主发现导出不预填到「运营输入文件」框：切到其他来源时不得带着上一来源的路径提交；留空由服务端回退到所选来源端点
        operator_default = selected_endpoint if (selected_source or {}).get("access_mode") == "operator_file" else ""
    else:
        replay_default = src_cfg.get("replay_file", "")
        operator_default = src_cfg.get("operator_file", "")

    cd_filters = (cfg.get("screening") or {}).get("creator_discovery") or creator_discovery.default_filters()
    discovery_filter_box = creator_discovery_ui.render_filter_box(
        cd_filters, selected_source,
        preview_action=(f'/scouts/{scout["scout_id"]}/preview-creator' if is_edit else "/scouts/preview-creator"),
        preview_result=discovery_preview,
        is_discovery_source=effective_path == "creator",
    )
    yt_filters = (cfg.get("screening") or {}).get("youtube_discovery") or youtube_discovery.default_filters()
    if form_values and youtube_discovery_ui is not None:
        parsed_yt = youtube_discovery_ui.parse_filter_form(form_values)
        if parsed_yt is not None:
            yt_filters = parsed_yt
    selected_is_youtube = (selected_source or {}).get("connector") == youtube_discovery.CONNECTOR
    youtube_filter_box = (
        youtube_discovery_ui.render_filter_box(
            yt_filters,
            visible=(effective_path == "creator" and selected_is_youtube),
            preview_action=(f'/scouts/{scout["scout_id"]}/preview-youtube' if is_edit else "/scouts/preview-youtube"),
            terms_action=(f'/scouts/{scout["scout_id"]}/preview-youtube-terms' if is_edit else "/scouts/preview-youtube-terms"),
            key_file=getattr(wb, "youtube_api_key_file", None),
        )
        if youtube_discovery_ui is not None and effective_path == "creator"
        else ""
    )
    youtube_terms_html = (
        youtube_discovery_ui.render_terms_plan_block(youtube_terms_plan)
        if youtube_discovery_ui is not None and youtube_terms_plan
        else ""
    )
    youtube_preview_html = (
        youtube_discovery_ui.render_preview_block(youtube_preview)
        if youtube_discovery_ui is not None and youtube_preview
        else ""
    )

    action_url = f'/scouts/{scout["scout_id"]}/versions' if is_edit else "/scouts"
    cancel_url = f'/scouts/{scout["scout_id"]}' if is_edit else "/scouts"
    submit_label = "保存新版本" if is_edit else "创建草稿"
    heading = "编辑 Scout" if is_edit else "新增 Scout"

    # 路径切换链接（仅新增页可切路径）：采购 / 论坛 / 博主
    path_switch_html = ""
    if not is_edit:
        tabs = []
        for pt, pl in (
            ("procurement", "路径 A · 跨境小批量采购"),
            ("forum", "论坛 · 社区公开帖子"),
            ("creator", "路径 B · 博主定制产品"),
        ):
            cls = "pill-tab is-active" if pt == requested_path else "pill-tab"
            tabs.append(f'<a class="{cls}" href="/scouts/new?path_type={pt}">{e(pl)}</a>')
        path_switch_html = '<div class="pill-tabs" role="tablist">' + "".join(tabs) + "</div>"

    # 数据源下拉
    src_options = []
    for s in compatible_sources:
        sel = " selected" if s["source_id"] == selected_source_id else ""
        pol_tag = workbench.USAGE_POLICY_LABELS.get(s["usage_policy"], s["usage_policy"])
        label = f"{s['name']}（{_source_mode_label(s)} · {pol_tag}）"
        src_kind = "forum" if _is_forum_source(s) else s["access_mode"]
        # 论坛来源带上自己的默认关键词：切换来源时页面脚本据此更新输入框（见 app.js）
        fkw_default = (s.get("config") or {}).get("keywords")
        fkw_attr = f' data-forum-keywords="{e(", ".join(fkw_default))}"' if _is_forum_source(s) and isinstance(fkw_default, list) else ""
        # 博主发现导出：把数据源登记的可筛选字段带给页面脚本，切换来源时同步筛选控件与权限提示
        cd_attr = ""
        if s["connector"] == creator_discovery_ui.cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
            granted = [f for f, ok in creator_discovery_ui.source_permissions(s).items() if ok]
            cd_attr = f' data-discovery="1" data-cd-perms="{e(",".join(granted))}"'
        elif s["connector"] == youtube_discovery.CONNECTOR:
            cd_attr = ' data-youtube-public="1"'
        src_options.append(
            f'<option value="{e(s["source_id"])}" data-source-kind="{e(src_kind)}" '
            f'data-endpoint="{e(s["endpoint_or_path"])}"{fkw_attr}{cd_attr}{sel}>{e(label)}</option>'
        )

    # 用途下拉
    cur_purpose = src_cfg.get("purpose") or (
        "forum_scouting" if selected_is_forum else ("creator_scouting" if effective_path == "creator" else "procurement_scouting")
    )
    purpose_opts = []
    for pk, pl in workbench.PURPOSES.items():
        sel = " selected" if pk == cur_purpose else ""
        purpose_opts.append(f'<option value="{e(pk)}"{sel}>{e(pl)} ({e(pk)})</option>')

    # 论坛字段值（优先取 Scout 自身配置，次选所选论坛数据源默认值）
    src_defaults = (selected_source or {}).get("config") or {}
    raw_fkw = src_cfg.get("forum_keywords")
    if isinstance(raw_fkw, list):
        forum_kw_text = ", ".join(raw_fkw)
    elif raw_fkw:
        forum_kw_text = str(raw_fkw)
    elif selected_is_forum and isinstance(src_defaults.get("keywords"), list):
        forum_kw_text = ", ".join(src_defaults["keywords"])
    else:
        forum_kw_text = ""
    # 预填的关键词若正好是某个可选论坛来源的默认词，就视为「默认值」：记进隐藏域，
    # 保存时没改动则换成最终所选来源的默认词（web.py _apply_forum_default_keywords）。
    forum_kw_default = next(
        (", ".join(s["config"]["keywords"]) for s in compatible_sources
         if _is_forum_source(s) and isinstance((s.get("config") or {}).get("keywords"), list)
         and ", ".join(s["config"]["keywords"]) == forum_kw_text),
        "",
    ) if forum_kw_text else ""
    f_window = src_cfg.get("forum_window_days", src_defaults.get("window_days", 30) if selected_is_forum else "")
    f_interval = src_cfg.get("forum_min_interval_seconds", src_defaults.get("min_interval_seconds", 2) if selected_is_forum else "")
    f_max_pages = src_cfg.get("forum_max_pages", src_defaults.get("max_pages", 2) if selected_is_forum else "")
    f_pagesize = src_cfg.get("forum_pagesize", src_defaults.get("pagesize", 100) if selected_is_forum else "")
    f_sched = src_cfg.get("forum_schedule_minutes", 0 if selected_is_forum else "")

    # 阶段 1：采集来源
    fts_stage_opts = []
    cur_stage = str(src_cfg.get("stages") or "tender")
    for st in ("tender", "planning", "award"):
        sel = " selected" if st == cur_stage else ""
        fts_stage_opts.append(f'<option value="{st}"{sel}>{st}</option>')

    panel_source = (
        f'<section class="stage-panel{" is-active" if active_stage == "source" else ""}" id="stage-source" data-stage="source">'
        f'<h2>{e(STAGE_TITLES["source"])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS["source"])}</p>'
        '<div class="form-grid">'
        '<div class="field field-full"><label for="f-source-id">选择已授权数据源</label>'
        f'<select id="f-source-id" name="source_id" required>{"".join(src_options)}</select>'
        '<div class="hint">需要新增或调整数据源授权、频率上限或预览内容，请前往 <a href="/sources">数据源页</a>。</div></div>'
        '<div class="field field-full"><label for="f-source-purpose">采集授权用途</label>'
        f'<select id="f-source-purpose" name="source_purpose">{"".join(purpose_opts)}</select>'
        '<div class="hint">运行前先执行授权检查；用途不符或策略为禁止/缺少授权将在取数前直接阻断。</div></div>'
        "</div>"
    )
    if effective_path == "procurement":
        panel_source += (
            '<div class="sub-box" data-kind-group="procurement-fts">'
            '<h3>Find a Tender 采集参数</h3>'
            '<div class="form-grid">'
            '<div class="field"><label for="f-stages">公告阶段（stages）</label>'
            f'<select id="f-stages" name="source_stages">{"".join(fts_stage_opts)}</select></div>'
            '<div class="field"><label for="f-page-size">每页条数（1–100）</label>'
            f'<input id="f-page-size" type="number" min="1" max="100" name="source_page_size" value="{e(src_cfg.get("page_size", 20))}"></div>'
            '<div class="field"><label for="f-initial-from">起始时间（initial_from，UTC）</label>'
            f'<input id="f-initial-from" type="text" name="source_initial_from" value="{e(src_cfg.get("initial_from", "2026-11-30T08:00:00"))}"></div>'
            '<div class="field"><label for="f-max-win">最大采集窗口（分钟）</label>'
            f'<input id="f-max-win" type="number" min="1" max="1000000" name="source_max_window_minutes" value="{e(src_cfg.get("max_window_minutes", 480))}"></div>'
            '<div class="field field-full"><label for="f-replay-file">录制回放文件路径（仅回放数据源使用）</label>'
            f'<input id="f-replay-file" type="text" name="source_replay_file" value="{e(replay_default)}" data-endpoint-field="replay_file" placeholder="留空则使用所选数据源的文件路径"></div>'
            "</div>"
            '<div class="notice notice-warn" style="margin-top:12px;margin-bottom:0">'
            '<strong>人工步骤提示：</strong>采购分类（CPV）和关键词的 Find a Tender 官方网页补查仍为人工步骤；本页只配置官方公开接口时间窗或已授权回放包。'
            "</div></div>"
            '<div class="sub-box" data-kind-group="forum">'
            '<h3>论坛规则配置（选择论坛数据源时生效，无需手写 JSON）</h3>'
            '<div class="form-grid">'
            '<div class="field field-full"><label for="f-forum-kw">命中关键词（英文逗号分隔，不区分大小写）</label>'
            f'<input id="f-forum-kw" type="text" name="forum_keywords" value="{e(forum_kw_text)}" data-default-keywords="{e(forum_kw_default)}" placeholder="例如：manufacturer, custom, prototype, supplier"></div>'
            + (f'<input type="hidden" name="forum_keywords_rendered_default" value="{e(forum_kw_default)}">' if forum_kw_default else "") +
            '<div class="field"><label for="f-forum-days">观察窗口（天，1–90）</label>'
            f'<input id="f-forum-days" type="number" min="1" max="90" name="forum_window_days" value="{e(f_window)}"></div>'
            '<div class="field"><label for="f-forum-interval">最小请求间隔（秒，≥1）</label>'
            f'<input id="f-forum-interval" type="number" min="1" max="3600" name="forum_min_interval_seconds" value="{e(f_interval)}"></div>'
            '<div class="field"><label for="f-forum-pages">每次最多翻页（1–10）</label>'
            f'<input id="f-forum-pages" type="number" min="1" max="10" name="forum_max_pages" value="{e(f_max_pages)}"></div>'
            '<div class="field"><label for="f-forum-pagesize">每页帖子数（1–100）</label>'
            f'<input id="f-forum-pagesize" type="number" min="1" max="100" name="forum_pagesize" value="{e(f_pagesize)}"></div>'
            '<div class="field field-full"><label for="f-forum-sched">计划运行间隔（分钟；0 为不定时，启用定时需 ≥15）</label>'
            f'<input id="f-forum-sched" type="number" min="0" max="1440" name="forum_schedule_minutes" value="{e(f_sched)}">'
            '<div class="hint">计划运行间隔与数据源每小时频率上限是两道独立限制，预览/手动/计划共用同一限流配额。</div></div>'
            "</div></div>"
        )
    else:
        panel_source += (
            '<div class="sub-box">'
            '<h3>博主定制路径 B · 授权运营输入</h3>'
            '<div class="form-grid">'
            '<div class="field field-full"><label for="f-op-file">运营输入文件路径（项目工作区内）</label>'
            f'<input id="f-op-file" type="text" name="source_operator_file" value="{e(operator_default)}" data-endpoint-field="operator_file" placeholder="留空则使用所选数据源的文件路径">'
            '<div class="hint">例如 <code>fixtures/m2/simulated-creator-base.json</code>；文件须带逐条授权出处记录。</div></div>'
            "</div>"
            f"{discovery_filter_box}{youtube_terms_html}{youtube_preview_html}{youtube_filter_box}</div>"
        )
    panel_source += (
        '<div class="field" style="margin-top:14px"><label for="f-manual-note">人工核查 / 合规备注</label>'
        f'<textarea id="f-manual-note" name="source_manual_web_note" rows="2">{e(src_cfg.get("manual_web_note", ""))}</textarea></div>'
        f"{_render_stage_footer('source')}</section>"
    )

    # 阶段 2：入池去重
    pooling_cfg = cfg.get("pooling") or {}
    panel_pooling = (
        f'<section class="stage-panel{" is-active" if active_stage == "pooling" else ""}" id="stage-pooling" data-stage="pooling">'
        f'<h2>{e(STAGE_TITLES["pooling"])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS["pooling"])}</p>'
        '<div class="form-grid">'
        '<div class="field field-full"><label for="f-dedup-key">去重主键说明</label>'
        f'<input id="f-dedup-key" type="text" name="pooling_dedup_key" value="{e(pooling_cfg.get("dedup_key", ""))}"></div>'
        '<div class="field field-full"><label for="f-merge-rule">跨运行归并规则</label>'
        f'<textarea id="f-merge-rule" name="pooling_merge_rule" rows="3">{e(pooling_cfg.get("merge_rule", ""))}</textarea></div>'
        "</div>"
        f"{_render_stage_footer('pooling')}</section>"
    )

    # 阶段 3：初筛规则
    screen_cfg = cfg.get("screening") or {}
    dl_checked = " checked" if screen_cfg.get("tender_deadline_enabled") else ""
    auth_checked = " checked" if screen_cfg.get("creator_auth_gate") else ""
    min_amt = "" if screen_cfg.get("min_amount") is None else str(screen_cfg.get("min_amount"))
    panel_screening = (
        f'<section class="stage-panel{" is-active" if active_stage == "screening" else ""}" id="stage-screening" data-stage="screening">'
        f'<h2>{e(STAGE_TITLES["screening"])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS["screening"])}</p>'
        '<input type="hidden" name="screening_fields_present" value="1">'
        '<div class="form-grid">'
        f'<label class="check-row field-full"><input type="checkbox" name="screening_tender_deadline_enabled" value="1"{dl_checked}>'
        '<span>启用采购截止时间硬规则（已过截止淘汰、缺失截止时间进入待核实）</span></label>'
        f'<label class="check-row field-full"><input type="checkbox" name="screening_creator_auth_gate" value="1"{auth_checked}>'
        '<span>启用博主逐条授权门禁（signal_collection_usage 与 commercial_use）</span></label>'
        '<div class="field"><label for="f-dl-ver">规则版本</label>'
        f'<input id="f-dl-ver" type="text" name="screening_tender_deadline_version" value="{e(screen_cfg.get("tender_deadline_version", "1.0.0"))}"></div>'
        '<div class="field"><label for="f-eval-at">评估时点（留空 = 运行时冻结当前 UTC）</label>'
        f'<input id="f-eval-at" type="text" name="screening_evaluated_at" value="{e(screen_cfg.get("evaluated_at", ""))}" placeholder="例如 2026-11-30T12:00:00Z（可留空）"></div>'
        '<div class="field"><label for="f-title-kw">标题包含关键词（逗号分隔，任一命中通过）</label>'
        f'<input id="f-title-kw" type="text" name="screening_title_keywords" value="{e(screen_cfg.get("title_keywords", ""))}" placeholder="例如 print, packaging"></div>'
        '<div class="field"><label for="f-excl-kw">标题排除关键词（逗号分隔，命中淘汰）</label>'
        f'<input id="f-excl-kw" type="text" name="screening_exclude_keywords" value="{e(screen_cfg.get("exclude_keywords", ""))}" placeholder="例如 software, consultancy"></div>'
        '<div class="field"><label for="f-min-amt">最低金额门槛（留空不限）</label>'
        f'<input id="f-min-amt" type="number" step="any" min="0" name="screening_min_amount" value="{e(min_amt)}"></div>'
        "</div>"
        f"{_render_stage_footer('screening')}</section>"
    )

    # 阶段 4：粗排
    coarse_cfg = cfg.get("coarse") or {}
    weights = coarse_cfg.get("weights") or {}
    # 权重与阈值只要求正数 / 0–1（见 _validate_scout_config）：用 step="any"，避免默认 0.35/0.25/0.15 触发 stepMismatch
    weight_fields = (
        ("demand_intensity", "需求强度权重", "f-w-demand", 0.35),
        ("payer_identifiability", "付款方可识别性权重", "f-w-payer", 0.25),
        ("supply_fit", "国内供给适配度权重", "f-w-supply", 0.25),
        ("verify_cost", "核实成本权重", "f-w-cost", 0.15),
    )
    weight_inputs = "".join(
        f'<div class="field"><label for="{fid}">{e(label)}</label>'
        f'<input id="{fid}" type="number" step="any" min="0" name="coarse_w_{dim}" value="{e(weights.get(dim, default))}"></div>'
        for dim, label, fid, default in weight_fields
    )
    panel_coarse = (
        f'<section class="stage-panel{" is-active" if active_stage == "coarse" else ""}" id="stage-coarse" data-stage="coarse">'
        f'<h2>{e(STAGE_TITLES["coarse"])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS["coarse"])}</p>'
        '<div class="form-grid">'
        f"{weight_inputs}"
        '<div class="field field-full"><label for="f-coarse-min">粗排通过阈值（0–1）</label>'
        f'<input id="f-coarse-min" type="number" step="any" min="0" max="1" name="coarse_pass_min" value="{e(coarse_cfg.get("coarse_pass_min", 0.5))}"></div>'
        "</div>"
        f"{_render_stage_footer('coarse')}</section>"
    )

    # 阶段 5：精排
    fine_cfg = cfg.get("fine") or {}
    cur_model = fine_cfg.get("model_id") or (
        "creator_product@1.0.0" if effective_path == "creator" else "procurement_batch@1.0.0"
    )
    model_opts = []
    for mid, mlabel in (
        ("procurement_batch@1.0.0", "采购供货模型（procurement_batch@1.0.0）"),
        ("creator_product@1.0.0", "博主定制模型（creator_product@1.0.0）"),
    ):
        sel = " selected" if mid == cur_model else ""
        model_opts.append(f'<option value="{e(mid)}"{sel}>{e(mlabel)}</option>')
    panel_fine = (
        f'<section class="stage-panel{" is-active" if active_stage == "fine" else ""}" id="stage-fine" data-stage="fine">'
        f'<h2>{e(STAGE_TITLES["fine"])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS["fine"])}</p>'
        '<div class="form-grid">'
        '<div class="field field-full"><label for="f-fine-model">默认收益模型</label>'
        f'<select id="f-fine-model" name="fine_model_id">{"".join(model_opts)}</select></div>'
        '<div class="field field-full"><label for="f-fine-inputs">默认假设参考文件（选填）</label>'
        f'<input id="f-fine-inputs" type="text" name="fine_inputs_file" value="{e(fine_cfg.get("inputs_file", ""))}"></div>'
        "</div>"
        f"{_render_stage_footer('fine')}</section>"
    )

    # 阶段 6：验证
    val_cfg = cfg.get("validation") or {}
    panel_validation = (
        f'<section class="stage-panel{" is-active" if active_stage == "validation" else ""}" id="stage-validation" data-stage="validation">'
        f'<h2>{e(STAGE_TITLES["validation"])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS["validation"])}</p>'
        '<div class="form-grid">'
        '<div class="field"><label for="f-val-hours">报价时限（小时，1–8760）</label>'
        f'<input id="f-val-hours" type="number" min="1" max="8760" name="validation_quote_deadline_hours" value="{e(val_cfg.get("quote_deadline_hours", 72))}"></div>'
        '<div class="field"><label for="f-val-owner">默认验证负责人</label>'
        f'<input id="f-val-owner" type="text" name="validation_default_owner" value="{e(val_cfg.get("default_owner", "ops-team"))}"></div>'
        "</div>"
        f"{_render_stage_footer('validation')}</section>"
    )

    # 阶段 7–9：实施 / 交付 / 维护（严格对齐 scout-editor-v3.png）
    followup_panels = []
    for stage_key in ("implementation", "delivery", "maintenance"):
        st_cfg = cfg.get(stage_key) or workbench.DEFAULT_FOLLOWUP[stage_key]
        fields = list(st_cfg.get("fields") or [])
        # 始终补 1 行空白备用行，保证禁用 JS 时也能新增交接字段
        rows = []
        for fitem in fields + [{"name": "", "requirement": "选填"}]:
            req = fitem.get("requirement", "必填")
            req_opts = (
                f'<option value="必填"{" selected" if req == "必填" else ""}>必填</option>'
                f'<option value="选填"{" selected" if req == "选填" else ""}>选填</option>'
            )
            rows.append(
                '<tr class="handover-field-row">'
                f'<td><input type="text" name="{stage_key}_field_name" value="{e(fitem.get("name", ""))}" placeholder="字段名称（留空则忽略）"></td>'
                f'<td><select name="{stage_key}_field_req">{req_opts}</select></td>'
                '<td class="row-del-col"><button type="button" class="btn-icon" data-remove-field title="移除此行">×</button></td>'
                "</tr>"
            )
        followup_panels.append(
            f'<section class="stage-panel{" is-active" if active_stage == stage_key else ""}" id="stage-{stage_key}" data-stage="{stage_key}">'
            f'<h2>{e(STAGE_TITLES[stage_key])}</h2><p class="sub">{e(STAGE_DESCRIPTIONS[stage_key])}</p>'
            '<div class="field" style="margin-top:16px">'
            f'<label for="f-{stage_key}-cond">进入条件</label>'
            f'<input id="f-{stage_key}-cond" type="text" name="{stage_key}_entry_condition" value="{e(st_cfg.get("entry_condition", ""))}">'
            "</div>"
            '<div class="field" style="margin-top:18px">'
            '<div class="field-bar"><label>交接字段</label>'
            f'<button type="button" class="btn btn-ghost btn-sm" data-add-field="{stage_key}">+ 添加字段</button></div>'
            f'<table class="handover-table" data-handover-table="{stage_key}">'
            '<thead><tr><th>字段</th><th>填写要求</th><th class="row-del-col"></th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>'
            f'<input type="hidden" name="{stage_key}_next_stage" value="{e(st_cfg.get("next_stage", ""))}">'
            f"{_render_stage_footer(stage_key)}</section>"
        )

    # 编辑页版本策略说明
    ver_banner = ""
    ver_hidden = ""
    if is_edit and version is not None:
        ver_hidden = f'<input type="hidden" name="base_version_id" value="{e(version["version_id"])}">'
        run_cnt = int(version.get("run_count") or 0)
        if run_cnt > 0:
            ver_banner = (
                f'<div class="notice notice-ok" style="margin-bottom:16px">'
                f'当前基于 <strong>{e(version["version_tag"])}</strong>（已运行 {run_cnt} 次）编辑。'
                '为保证历史运行可追溯，保存将自动生成新版本，旧版本保持只读可查。'
                '<input type="hidden" name="save_mode" value="new_version"></div>'
            )
        else:
            ver_banner = (
                '<div class="version-mode-bar">'
                f'<span>基于 <strong>{e(version["version_tag"])}</strong>（尚未运行）：</span>'
                '<label><input type="radio" name="save_mode" value="new_version" checked> 保存为新版本</label>'
                '<label><input type="radio" name="save_mode" value="update_draft"> 原地更新当前草稿</label>'
                "</div>"
            )

    status_chip = badge(
        SCOUT_STATUS_LABELS.get(scout["status"], scout["status"]) if is_edit else "草稿",
        "green" if (is_edit and scout["status"] == "enabled") else "grey",
    )

    body = (
        f'<form method="post" action="{e(action_url)}" class="editor-form" data-scout-editor="1">'
        f'<input type="hidden" name="path_type" value="{e(effective_path)}">'
        f"{ver_hidden}"
        '<div class="page-head page-head-split">'
        '<div>'
        '<div class="crumbs"><a href="/scouts">← 返回流程列表</a></div>'
        f'<div class="title-row"><h1>{e(heading)}</h1>{status_chip}</div>'
        '</div>'
        '<div class="head-actions">'
        f'<a class="btn btn-ghost" href="{e(cancel_url)}">取消</a>'
        f'<button type="submit" class="btn btn-primary">{e(submit_label)}</button>'
        '</div></div>'
        f"{path_switch_html}"
        '<div class="card editor-meta-card"><div class="form-grid">'
        '<div class="field"><label for="f-scout-name">Scout 名称</label>'
        f'<input id="f-scout-name" type="text" name="name" required value="{e(scout_name)}" placeholder="例如：英国印刷采购 / 博主定制产品"></div>'
        '<div class="field"><label for="f-change-note">本次版本变更说明</label>'
        f'<input id="f-change-note" type="text" name="change_note" value="{e(change_note)}" placeholder="例如：调整标题关键词或截止规则"></div>'
        '</div>'
        f"{ver_banner}</div>"
        '<div class="stage-layout">'
        f'{_stage_sidebar_html(active_stage, mode="edit")}'
        '<div class="stage-main card">'
        f"{panel_source}{panel_pooling}{panel_screening}{panel_coarse}{panel_fine}{panel_validation}"
        f'{"".join(followup_panels)}'
        "</div></div></form>"
    )
    return render_page(heading, body, active_tab="scouts", notice=notice, error=error)


# ---------------------------------------------------------------- Scout 详情页（只读配置 + 版本 + 手动/计划运行 + 运行记录）


def render_scout_detail(
    wb: workbench.WorkbenchStore,
    scout_id: str,
    *,
    version_id: str | None = None,
    stage: str = "source",
    schedule_info: dict | None = None,
    scout_metrics: dict | None = None,
    notice: str = "",
    error: str = "",
) -> str:
    scout = wb.get_scout(scout_id)
    versions = scout["versions"]
    current_ver = (
        next((v for v in versions if v["version_id"] == version_id), None)
        or scout.get("active_version")
        or scout.get("latest_version")
    )
    if current_ver is None:
        raise workbench.WorkbenchError(f"Scout {scout_id} 缺少版本配置")

    cfg = current_ver["config"]
    src_cfg = cfg.get("source") or {}
    source_obj = None
    try:
        if src_cfg.get("source_id"):
            source_obj = wb.get_source(src_cfg["source_id"])
    except workbench.WorkbenchError:
        source_obj = None

    active_stage = stage if stage in STAGE_ORDER else "source"
    st_badge = badge(
        SCOUT_STATUS_LABELS.get(scout["status"], scout["status"]),
        "green" if scout["status"] == "enabled" else "grey",
    )
    toggle_target = "draft" if scout["status"] == "enabled" else "enabled"
    toggle_label = "切换为草稿" if scout["status"] == "enabled" else "启用 Scout"

    head = (
        '<div class="page-head page-head-split">'
        '<div>'
        '<div class="crumbs"><a href="/scouts">← 返回流程列表</a></div>'
        f'<div class="title-row"><h1>{e(scout["name"])}</h1>{st_badge}'
        f'{badge(current_ver["version_tag"], "blue")}</div>'
        f'<div class="sub">{e(PATH_LABELS.get(scout["path_type"], scout["path_type"]))} · ID <code>{e(scout_id)}</code></div>'
        '</div>'
        '<div class="head-actions">'
        f'<form method="post" action="/scouts/{e(scout_id)}/status" class="inline-action">'
        f'<input type="hidden" name="status" value="{toggle_target}">'
        f'<button type="submit" class="btn btn-ghost">{e(toggle_label)}</button></form>'
        f'<a class="btn btn-primary" href="/scouts/{e(scout_id)}/edit?base={e(current_ver["version_id"])}">编辑 / 保存新版本</a>'
        '</div></div>'
    )

    # 商机指标条（有 W4 数据显示，否则诚实空值）
    disc_cnt = (scout_metrics or {}).get("discovered")
    if disc_cnt is None:
        disc_cnt = next(
            (s.get("discovered_count") for s in wb.list_scouts() if s["scout_id"] == scout_id), None,
        )
    eff_cnt = (scout_metrics or {}).get("effective")
    val_cnt = (scout_metrics or {}).get("validated")
    profile = next((s.get("profile_stats") for s in wb.list_scouts() if s["scout_id"] == scout_id), None)
    if profile:  # 按条件发现博主：命中只是账号，画像带来的商机为 0；区分本次与累计
        latest = profile.get("latest") or {}
        if profile.get("auth_blocked"):
            hit_text = "—"
            verify_text = "—"
        else:
            hit_text = f'{num_or_dash(latest.get("hit"))} / {num_or_dash(profile.get("hit"))}'
            verify_text = f'{num_or_dash(latest.get("verify"))} / {num_or_dash(profile.get("verify"))}'
        summary_bar = (
            '<div class="mini-kpis">'
            f'<div class="mini-kpi"><span>累计版本</span><strong>{len(versions)}</strong></div>'
            f'<div class="mini-kpi"><span>运行次数</span><strong>{len(scout["runs"])}</strong></div>'
            f'<div class="mini-kpi"><span>命中账号（本次 / 累计）</span><strong>{hit_text}</strong></div>'
            f'<div class="mini-kpi"><span>待核实账号（本次 / 累计）</span><strong>{verify_text}</strong></div>'
            f'<div class="mini-kpi"><span>画像带来的商机</span><strong>{profile["opportunities"]}</strong></div>'
            "</div>"
        )
    else:
        summary_bar = (
            '<div class="mini-kpis">'
            f'<div class="mini-kpi"><span>累计版本</span><strong>{len(versions)}</strong></div>'
            f'<div class="mini-kpi"><span>运行次数</span><strong>{len(scout["runs"])}</strong></div>'
            f'<div class="mini-kpi"><span>发现商机</span><strong>{num_or_dash(disc_cnt)}</strong></div>'
            f'<div class="mini-kpi"><span>有效商机</span><strong>{num_or_dash(eff_cnt)}</strong></div>'
            f'<div class="mini-kpi"><span>通过验证</span><strong>{num_or_dash(val_cnt)}</strong></div>'
            "</div>"
        )

    # 手动运行与计划运行卡片
    ver_opts = []
    for v in versions:
        sel = " selected" if v["version_id"] == current_ver["version_id"] else ""
        ver_opts.append(
            f'<option value="{e(v["version_id"])}"{sel}>{e(v["version_tag"])} · {e(v["change_note"])}</option>'
        )

    is_api_fts = source_obj and source_obj["connector"] == "find-a-tender" and source_obj["access_mode"] == "api"
    is_file_src = source_obj and source_obj["access_mode"] in ("replay_file", "operator_file")
    extra_run_fields = ""
    if is_api_fts:
        extra_run_fields = (
            '<div class="field"><label for="r-wfrom">手动窗口起（选填，留空自动推进）</label>'
            '<input id="r-wfrom" type="text" name="window_from" placeholder="2026-11-30T08:00:00"></div>'
            '<div class="field"><label for="r-wto">手动窗口止（选填）</label>'
            '<input id="r-wto" type="text" name="window_to" placeholder="2026-11-30T16:00:00"></div>'
        )
    elif is_file_src:
        extra_run_fields = (
            '<div class="field field-full"><label for="r-input">覆盖输入文件（选填，留空使用版本配置）</label>'
            '<input id="r-input" type="text" name="input_override" placeholder="例如 fixtures/m2/simulated-creator-restock.json"></div>'
        )

    # 计划运行状态展示（无状态展示空值）
    sched_mins = src_cfg.get("forum_schedule_minutes")
    if schedule_info:
        sched_lines = kv_list([
            ("计划状态", e(schedule_info.get("status", "—"))),
            ("执行周期", e(schedule_info.get("interval", "—"))),
            ("上次计划触发", when(schedule_info.get("last_run_at"))),
            ("下次预计运行", when(schedule_info.get("next_run_at"))),
        ])
    elif sched_mins:
        sched_lines = kv_list([
            ("计划间隔", f"每 {int(sched_mins)} 分钟"),
            ("限流说明", "与手动运行、来源预览共用同一每小时频率上限与请求缓存"),
        ])
    else:
        sched_lines = '<p class="sub">当前未配置自动计划运行（—）。可在编辑页「采集来源」中设置计划间隔，或使用下方「计划触发」演练定时链路。</p>'

    run_card = (
        '<div class="grid-2">'
        '<section class="card">'
        '<div class="card-head"><h2>发起运行</h2><span class="sub">后台独立执行，关闭标签页不中断</span></div>'
        f'<form method="post" action="/scouts/{e(scout_id)}/run">'
        '<div class="form-grid">'
        '<div class="field field-full"><label for="r-ver">使用配置版本</label>'
        f'<select id="r-ver" name="version_id">{"".join(ver_opts)}</select></div>'
        '<div class="field"><label for="r-trigger">触发方式</label>'
        '<select id="r-trigger" name="trigger_kind">'
        '<option value="manual">手动运行</option>'
        '<option value="scheduled">计划触发（须先启用 Scout，共用限流）</option>'
        "</select></div>"
        '<div class="field"><label for="r-eval">评估时点覆盖（选填）</label>'
        '<input id="r-eval" type="text" name="evaluated_at" placeholder="留空则按版本配置或当前 UTC"></div>'
        f"{extra_run_fields}"
        '</div>'
        '<div class="form-actions"><button type="submit" class="btn btn-primary">立即运行</button></div>'
        "</form></section>"
        '<section class="card">'
        '<div class="card-head"><h2>计划运行状态</h2><span class="sub">与手动运行共用频率上限</span></div>'
        f"{sched_lines}"
        "</section></div>"
    )

    # 只读 9 阶段视图
    stage_blocks = _render_readonly_stages(cfg, source_obj, active_stage)
    base_detail_url = f"/scouts/{scout_id}?version={current_ver['version_id']}"
    config_card = (
        '<section class="stage-layout" style="margin-bottom:20px">'
        f'{_stage_sidebar_html(active_stage, mode="view", base_url=base_detail_url)}'
        '<div class="stage-main card">'
        f'<div class="card-head"><h2>版本配置详情 · {e(current_ver["version_tag"])}</h2>'
        f'<span class="sub">创建于 {when(current_ver["created_at"])} · {e(current_ver["change_note"])}</span></div>'
        f"{stage_blocks}</div></section>"
    )

    # 版本历史表
    ver_rows = []
    for v in versions:
        is_cur = v["version_id"] == current_ver["version_id"]
        ver_rows.append(
            f'<tr><td><strong>{e(v["version_tag"])}</strong>'
            f'{" " + badge("当前查看", "blue") if is_cur else ""}</td>'
            f'<td>{e(v["change_note"])}</td>'
            f'<td class="num">{int(v.get("run_count") or 0)}</td>'
            f'<td class="mono">{when(v["created_at"])}</td>'
            '<td class="actions-cell">'
            f'<a href="/scouts/{e(scout_id)}?version={e(v["version_id"])}">查看</a>'
            f'<a href="/scouts/{e(scout_id)}/edit?base={e(v["version_id"])}">复制并编辑</a>'
            "</td></tr>"
        )
    versions_card = (
        '<section class="card"><div class="card-head"><h2>版本历史</h2>'
        f'<span class="sub">共 {len(versions)} 个版本；已运行版本不可覆盖</span></div>'
        '<table><thead><tr><th>版本</th><th>变更说明</th><th class="num">运行次数</th><th>创建时间</th><th>操作</th></tr></thead>'
        f'<tbody>{"".join(ver_rows)}</tbody></table></section>'
    )

    # 该 Scout 的运行列表与快捷对比
    runs_html = render_runs_section(wb, scout_id=scout_id, limit=30)

    body = head + summary_bar + run_card + config_card + versions_card + runs_html
    return render_page(scout["name"], body, active_tab="scouts", notice=notice, error=error)


def _render_readonly_stages(cfg: dict, source_obj: dict | None, active_stage: str) -> str:
    src = cfg.get("source") or {}
    pooling = cfg.get("pooling") or {}
    screen = cfg.get("screening") or {}
    coarse = cfg.get("coarse") or {}
    fine = cfg.get("fine") or {}
    val = cfg.get("validation") or {}

    src_link = (
        f'<a href="/sources/{e(source_obj["source_id"])}">{e(source_obj["name"])}</a> {policy_badge(source_obj["usage_policy"])}'
        if source_obj
        else e(src.get("source_id") or "—")
    )
    src_pairs = [
        ("数据源", src_link),
        ("授权用途", e(workbench.PURPOSES.get(src.get("purpose", ""), src.get("purpose") or "—"))),
    ]
    if src.get("stages"):
        src_pairs.append(("公告阶段 stages", e(src.get("stages"))))
    if src.get("initial_from"):
        src_pairs.append(("起始时间", e(src.get("initial_from"))))
    if src.get("max_window_minutes"):
        src_pairs.append(("最大窗口（分钟）", e(src.get("max_window_minutes"))))
    if src.get("replay_file"):
        src_pairs.append(("回放文件", f'<code>{e(src.get("replay_file"))}</code>'))
    if src.get("operator_file"):
        src_pairs.append(("运营输入文件", f'<code>{e(src.get("operator_file"))}</code>'))
    if src.get("forum_keywords"):
        kws = src["forum_keywords"]
        src_pairs.append(("论坛关键词", e(", ".join(kws) if isinstance(kws, list) else str(kws))))
    if src.get("forum_window_days"):
        src_pairs.append(("论坛观察窗口", f'{e(src["forum_window_days"])} 天'))
    if src.get("forum_schedule_minutes") is not None:
        mins = int(src["forum_schedule_minutes"])
        src_pairs.append(("计划运行间隔", f"每 {mins} 分钟" if mins > 0 else "未启用定时"))
    if src.get("manual_web_note"):
        src_pairs.append(("人工核查说明", e(src["manual_web_note"])))

    weights = coarse.get("weights") or {}
    blocks = {
        "source": kv_list(src_pairs),
        "pooling": kv_list([
            ("去重主键", e(pooling.get("dedup_key") or "—")),
            ("归并规则", e(pooling.get("merge_rule") or "—")),
        ]),
        "screening": kv_list([
            ("截止时间硬规则", "已启用" if screen.get("tender_deadline_enabled") else "已停用"),
            ("规则版本", e(screen.get("tender_deadline_version") or "—")),
            ("评估时点", e(screen.get("evaluated_at") or "运行时自动冻结（当前 UTC）")),
            ("标题关键词", e(screen.get("title_keywords") or "—")),
            ("排除关键词", e(screen.get("exclude_keywords") or "—")),
            ("最低金额门槛", num_or_dash(screen.get("min_amount"))),
            ("博主授权门禁", "已启用" if screen.get("creator_auth_gate") else "未启用"),
            ("导出平台", e((screen.get("creator_discovery") or {}).get("platform") or "—")),
            *creator_discovery_ui.filters_summary(screen.get("creator_discovery")),
            *(
                [(k, e(val)) for k, val in youtube_discovery_ui.filters_summary(screen.get("youtube_discovery"))]
                if youtube_discovery_ui is not None and screen.get("youtube_discovery")
                else []
            ),
        ]),
        "coarse": kv_list([
            ("粗排通过阈值", e(coarse.get("coarse_pass_min", "—"))),
            ("需求强度权重", e(weights.get("demand_intensity", "—"))),
            ("付款方可识别性权重", e(weights.get("payer_identifiability", "—"))),
            ("国内供给适配度权重", e(weights.get("supply_fit", "—"))),
            ("核实成本权重", e(weights.get("verify_cost", "—"))),
        ]),
        "fine": kv_list([
            ("默认收益模型", f'<code>{e(fine.get("model_id") or "—")}</code>'),
            ("输入参考文件", f'<code>{e(fine.get("inputs_file") or "—")}</code>'),
        ]),
        "validation": kv_list([
            ("报价时限", f'{e(val.get("quote_deadline_hours", "—"))} 小时'),
            ("默认负责人", e(val.get("default_owner") or "—")),
        ]),
    }

    for st_key in ("implementation", "delivery", "maintenance"):
        st_cfg = cfg.get(st_key) or workbench.DEFAULT_FOLLOWUP[st_key]
        frows = "".join(
            f'<tr><td>{e(f.get("name", ""))}</td><td>{e(f.get("requirement", ""))}</td></tr>'
            for f in (st_cfg.get("fields") or [])
        ) or '<tr><td colspan="2" class="sub">未配置交接字段</td></tr>'
        blocks[st_key] = (
            '<div class="field-label">进入条件</div>'
            f'<div class="cond-box">{e(st_cfg.get("entry_condition") or "—")}</div>'
            '<div class="field-label" style="margin-top:16px">交接字段</div>'
            f'<table><thead><tr><th>字段</th><th>填写要求</th></tr></thead><tbody>{frows}</tbody></table>'
            '<div class="field-label" style="margin-top:16px">下一阶段</div>'
            f'<span class="next-pill">{e(st_cfg.get("next_stage") or "—")}</span>'
        )

    out = []
    for key in STAGE_ORDER:
        cls = "stage-panel is-active" if key == active_stage else "stage-panel"
        out.append(
            f'<section class="{cls}" id="stage-{key}" data-stage="{key}">'
            f'<h3>{e(STAGE_TITLES[key])}</h3>{blocks[key]}</section>'
        )
    return "".join(out)


# ---------------------------------------------------------------- 数据源管理、授权、候选平台与预览


def render_sources(
    wb: workbench.WorkbenchStore,
    *,
    platform: str = "",
    show_create: bool = False,
    form_values: dict | None = None,
    notice: str = "",
    error: str = "",
) -> str:
    """数据源页（对齐 design/scout-data-sources-v2.png）。"""

    sources = wb.list_sources()
    rows = []
    for src in sources:
        sid = src["source_id"]
        rate = wb.check_rate_limit(sid, src["rate_limit_per_hour"])
        last_summary = src.get("last_result_summary") or "—"
        last_at = when(src.get("last_run_at"))
        rows.append(
            f'<tr data-source-row="{e(sid)}">'
            f'<td><a class="row-title" href="/sources/{e(sid)}">{e(src["name"])}</a>'
            f'<div class="sub mono">{e(sid)}</div></td>'
            f'<td>{e(src["description"] or "—")}</td>'
            f'<td>{e(_source_mode_label(src))}</td>'
            f'<td>{e(src["data_scope"] or "—")}</td>'
            f'<td>{policy_badge(src["usage_policy"])}'
            f'<div class="sub">近 1 小时 {rate["used_last_hour"]}/{rate["limit_per_hour"]}</div></td>'
            f'<td><div>{e(last_summary)}</div><div class="sub mono">{last_at}</div></td>'
            f'<td class="actions-cell"><a href="/sources/{e(sid)}">查看详情</a></td>'
            "</tr>"
        )

    avail_card = (
        '<section class="card" id="available-sources">'
        '<div class="card-head"><h2>可用数据源</h2>'
        '<span class="sub">同一连接可供用途相符的多个 Scout 复用；凭据仅保存在本机服务</span></div>'
        '<table><thead><tr><th>数据源</th><th>描述</th><th>接入方式</th><th>数据范围</th>'
        '<th>授权与频率</th><th>最近采集</th><th></th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></section>'
    )

    # 候选平台（对齐 scout-data-sources-v2.png）
    selected_plat = next(
        (p for p in workbench.CANDIDATE_PLATFORMS if p["id"] == platform),
        workbench.CANDIDATE_PLATFORMS[0] if workbench.CANDIDATE_PLATFORMS else None,
    )
    plat_rows = []
    for p in workbench.CANDIDATE_PLATFORMS:
        is_sel = selected_plat is not None and p["id"] == selected_plat["id"]
        row_cls = ' class="is-selected"' if is_sel else ""
        plat_rows.append(
            f'<tr{row_cls} data-platform-row="{e(p["id"])}">'
            f'<td><strong>{e(p["name"])}</strong></td>'
            f'<td>{e(p["data_content"])}</td>'
            f'<td>{badge(p["status"], "grey")}</td>'
            f'<td class="actions-cell"><a href="/sources?platform={e(p["id"])}#platform-detail">查看权限要求</a></td>'
            "</tr>"
        )

    plat_detail = ""
    if selected_plat is not None:
        plat_detail = (
            '<div class="platform-panel" id="platform-detail">'
            f'<div class="platform-panel-head">权限说明 · {e(selected_plat["name"])}</div>'
            '<table class="platform-kv-table"><tbody>'
            f'<tr><th>授权对象</th><td>{e(selected_plat["auth_subject"])}</td></tr>'
            f'<tr><th>申请范围</th><td>{e(selected_plat["scope"])}</td></tr>'
            f'<tr><th>接入说明</th><td>{e(selected_plat["note"])}</td></tr>'
            f'{_candidate_platform_query_note(selected_plat["id"])}'
            '</tbody></table>'
            f'<div class="platform-panel-foot">{ext_link(selected_plat["doc_url"], "查看平台官方说明 ↗")}</div>'
            "</div>"
        )

    candidates_card = (
        '<section class="card" id="candidate-platforms">'
        '<div class="card-head"><div class="title-row"><h2>候选平台</h2>'
        '<span class="sub">连接器接入后可申请授权。</span></div></div>'
        '<table><thead><tr><th>平台</th><th>数据内容</th><th>状态</th><th></th></tr></thead>'
        f'<tbody>{"".join(plat_rows)}</tbody></table>'
        f"{plat_detail}</section>"
    )

    create_block = _render_create_source_card(wb, form_values=form_values) if show_create else ""

    head = (
        '<div class="page-head page-head-split">'
        '<div><h1>数据源</h1><div class="sub">管理可供 Scout 使用的数据和授权范围。</div></div>'
        '<div class="head-actions">'
        '<a class="btn btn-primary" href="/sources/new">+ 新增数据源</a>'
        "</div></div>"
    )
    return render_page(
        "数据源",
        head + create_block + avail_card + candidates_card + _product_sources_panel(wb),
        active_tab="sources",
        notice=notice,
        error=error,
    )


# 已接入「按型号查询商品目录」的候选平台 → (查询页参数, 说明)。只读查询不等于 Scout 采集连接器。
_PRODUCT_QUERY_PLATFORMS = {
    "shopify": ("platform=shopify&market=US", "已接入 Shopify Global Catalog 只读商品查询（按市场 + 型号 / GTIN 文本搜索，结果一律为相似候选）。"),
    "amazon-sp-api": ("platform=amazon&market=US", "已接入 Amazon SP-API 只读商品目录与 New 报价查询（按市场 + 型号 / GTIN / ASIN）。"),
}


def _candidate_platform_query_note(platform_id: str) -> str:
    if product_sources_ui is None or platform_id not in _PRODUCT_QUERY_PLATFORMS:
        return ""
    params, text = _PRODUCT_QUERY_PLATFORMS[platform_id]
    return (f'<tr><th>商品查询</th><td>{e(text)}'
            f'<a href="/product-sources?{e(params)}#product-sources-form-card">打开商品目录查询</a>'
            ' <span class="sub">作为 Scout 采集连接器仍未适配：上面的「待接入」指连接器与授权范围，不包含此只读查询。</span></td></tr>')


def _product_sources_panel(wb: workbench.WorkbenchStore) -> str:
    """P1 商品目录查询入口；模块缺失或出错时只少这一块，不影响数据源页。"""

    if product_sources_ui is None:
        return ""
    try:
        return product_sources_ui.render_panel(wb)
    except Exception:  # noqa: BLE001 - 可选模块
        return ""


def _render_create_source_card(wb: workbench.WorkbenchStore, *, form_values: dict | None = None) -> str:
    connectors = workbench.list_connectors()
    conn_opts = []
    cur_conn = _form_str(form_values, "connector", connectors[0]["id"] if connectors else "find-a-tender")
    for spec in connectors:
        sel = " selected" if spec["id"] == cur_conn else ""
        modes = " / ".join(spec["access_modes"])
        conn_opts.append(f'<option value="{e(spec["id"])}"{sel}>{e(spec["label"])}（{e(modes)}）</option>')

    cur_mode = _form_str(form_values, "access_mode", "api")
    mode_opts = []
    for mv, ml in (
        ("api", "api · 公开接口 / 论坛 API"),
        ("replay_file", "replay_file · 录制回放文件"),
        ("operator_file", "operator_file · 博主授权运营文件"),
        ("creator_export_file", "creator_export_file · 博主发现合规导出文件"),
        ("youtube_data_api", "youtube_data_api · YouTube 公开只读接口（固定官方端点）"),
    ):
        sel = " selected" if mv == cur_mode else ""
        mode_opts.append(f'<option value="{mv}"{sel}>{e(ml)}</option>')

    cur_policy = _form_str(form_values, "usage_policy", "allowed")
    pol_opts = []
    for pol in workbench.USAGE_POLICIES:
        sel = " selected" if pol == cur_policy else ""
        pol_opts.append(f'<option value="{pol}"{sel}>{e(workbench.USAGE_POLICY_LABELS[pol])}</option>')

    cur_purposes = set(_form_list(form_values, "allowed_purposes")) if form_values else {"procurement_scouting"}
    purpose_checks = []
    for pk, pl in workbench.PURPOSES.items():
        chk = " checked" if pk in cur_purposes else ""
        purpose_checks.append(
            f'<label class="check-inline"><input type="checkbox" name="allowed_purposes" value="{e(pk)}"{chk}> {e(pl)}</label>'
        )

    cur_fmode = _form_str(form_values, "forum_mode", FORUM_SUPPORTED_MODE)
    fmode_opts = []
    for fm, fl in (
        ("stackexchange-api", "Stack Exchange API（已支持）"),
        ("rss", "RSS 订阅（待适配）"),
        ("web", "普通网页结构（待适配）"),
    ):
        sel = " selected" if fm == cur_fmode else ""
        fmode_opts.append(f'<option value="{fm}"{sel}>{e(fl)}</option>')

    discovery_box = creator_discovery_ui.render_source_permission_box(
        connector=cur_conn, form_values=form_values, existing=None)
    return (
        '<section class="card" id="new-source-form">'
        '<div class="card-head"><h2>新增数据源</h2><span class="sub">按字段填写，无需手写 JSON</span></div>'
        '<form method="post" action="/sources">'
        '<div class="form-grid">'
        '<div class="field"><label for="ns-name">数据源名称</label>'
        f'<input id="ns-name" type="text" name="name" required value="{e(_form_str(form_values, "name"))}" placeholder="例如：桌游论坛公开问题"></div>'
        '<div class="field"><label for="ns-conn">连接器</label>'
        f'<select id="ns-conn" name="connector">{"".join(conn_opts)}</select></div>'
        '<div class="field"><label for="ns-mode">接入方式</label>'
        f'<select id="ns-mode" name="access_mode">{"".join(mode_opts)}</select></div>'
        '<div class="field"><label for="ns-rate">每小时频率上限（1–10000）</label>'
        f'<input id="ns-rate" type="number" min="1" max="10000" name="rate_limit_per_hour" value="{e(_form_str(form_values, "rate_limit_per_hour", "30"))}"></div>'
        '<div class="field field-full"><label for="ns-endpoint">接口地址 / 版块种子网址 / 项目内文件路径</label>'
        f'<input id="ns-endpoint" type="text" name="endpoint_or_path" required value="{e(_form_str(form_values, "endpoint_or_path"))}" placeholder="例如 https://boardgames.stackexchange.com 或 fixtures/fts-2026-11-30.json"></div>'
        '<div class="field"><label for="ns-desc">描述</label>'
        f'<input id="ns-desc" type="text" name="description" value="{e(_form_str(form_values, "description"))}"></div>'
        '<div class="field"><label for="ns-scope">允许的数据范围</label>'
        f'<input id="ns-scope" type="text" name="data_scope" value="{e(_form_str(form_values, "data_scope"))}"></div>'
        '<div class="field"><label for="ns-policy">授权策略</label>'
        f'<select id="ns-policy" name="usage_policy">{"".join(pol_opts)}</select></div>'
        '<div class="field"><label for="ns-auth-subj">授权对象与许可依据</label>'
        f'<input id="ns-auth-subj" type="text" name="auth_subject" value="{e(_form_str(form_values, "auth_subject"))}" placeholder="例如 Stack Exchange API v2.3 / OGL v3.0"></div>'
        '<div class="field field-full"><label>允许的用途</label>'
        f'<div class="check-group">{"".join(purpose_checks)}</div></div>'
        '<div class="field field-full"><label for="ns-auth-note">授权与合规说明</label>'
        f'<textarea id="ns-auth-note" name="auth_note" rows="2">{e(_form_str(form_values, "auth_note"))}</textarea></div>'
        "</div>"
        '<div class="sub-box" style="margin-top:16px">'
        '<h3>论坛连接参数（连接器为论坛时按字段填写）</h3>'
        '<div class="form-grid">'
        '<div class="field"><label for="ns-fmode">论坛采集方式</label>'
        f'<select id="ns-fmode" name="forum_mode">{"".join(fmode_opts)}</select>'
        '<div class="hint">非 stackexchange-api 将明确标为「待适配」，不会猜测解析。</div></div>'
        '<div class="field"><label for="ns-fsite">版块 / API 站点参数（site）</label>'
        f'<input id="ns-fsite" type="text" name="forum_site" value="{e(_form_str(form_values, "forum_site"))}" placeholder="例如 boardgames"></div>'
        '<div class="field field-full"><label for="ns-furl">种子 / 版块网址（url）</label>'
        f'<input id="ns-furl" type="text" name="forum_url" value="{e(_form_str(form_values, "forum_url"))}" placeholder="例如 https://boardgames.stackexchange.com"></div>'
        '<div class="field field-full"><label for="ns-fkw">默认关键词（逗号分隔）</label>'
        f'<input id="ns-fkw" type="text" name="forum_keywords" value="{e(_form_str(form_values, "forum_keywords"))}" placeholder="例如 manufacturer, custom, prototype, supplier"></div>'
        '<div class="field"><label for="ns-fdays">默认观察窗口（天，1–90）</label>'
        f'<input id="ns-fdays" type="number" min="1" max="90" name="forum_window_days" value="{e(_form_str(form_values, "forum_window_days", "30"))}"></div>'
        '<div class="field"><label for="ns-fint">最小请求间隔（秒）</label>'
        f'<input id="ns-fint" type="number" min="1" max="3600" name="forum_min_interval_seconds" value="{e(_form_str(form_values, "forum_min_interval_seconds", "2"))}"></div>'
        '<div class="field"><label for="ns-fpages">每次最多页数（1–10）</label>'
        f'<input id="ns-fpages" type="number" min="1" max="10" name="forum_max_pages" value="{e(_form_str(form_values, "forum_max_pages", "2"))}"></div>'
        '<div class="field"><label for="ns-fpsize">每页条数（1–100）</label>'
        f'<input id="ns-fpsize" type="number" min="1" max="100" name="forum_pagesize" value="{e(_form_str(form_values, "forum_pagesize", "100"))}"></div>'
        '<div class="field field-full"><label for="ns-freplay">合成回放目录（选填，仅离线回放用）</label>'
        f'<input id="ns-freplay" type="text" name="forum_replay_dir" value="{e(_form_str(form_values, "forum_replay_dir"))}" placeholder="例如 fixtures/forum-synthetic"></div>'
        "</div></div>"
        f"{discovery_box}"
        '<div class="form-actions">'
        '<a class="btn btn-ghost" href="/sources">取消</a>'
        '<button type="submit" class="btn btn-primary">保存数据源</button>'
        "</div></form></section>"
    )


def render_source_form(
    wb: workbench.WorkbenchStore,
    *,
    form_values: dict | None = None,
    error: str = "",
) -> str:
    head = (
        '<div class="page-head">'
        '<div class="crumbs"><a href="/sources">← 返回数据源列表</a></div>'
        "<h1>新增数据源</h1></div>"
    )
    return render_page(
        "新增数据源",
        head + _render_create_source_card(wb, form_values=form_values),
        active_tab="sources",
        error=error,
    )


def render_source_detail(
    wb: workbench.WorkbenchStore,
    source_id: str,
    *,
    preview_result: dict | None = None,
    preview_form: dict | None = None,
    form_values: dict | None = None,
    notice: str = "",
    error: str = "",
) -> str:
    source = wb.get_source(source_id)
    rate = wb.check_rate_limit(source_id, source["rate_limit_per_hour"])
    is_forum = _is_forum_source(source)
    cfg = source.get("config") or {}

    head = (
        '<div class="page-head page-head-split">'
        '<div><div class="crumbs"><a href="/sources">← 返回数据源列表</a></div>'
        f'<div class="title-row"><h1>{e(source["name"])}</h1>{policy_badge(source["usage_policy"])}'
        f'{badge(_source_mode_label(source), "blue")}</div>'
        f'<div class="sub mono">ID {e(source_id)} · 连接器 {e(source["connector"])} · 近 1 小时已用 {rate["used_last_hour"]}/{rate["limit_per_hour"]}</div>'
        "</div></div>"
    )

    # 1. 预览表单与预览结果
    purpose_opts = []
    default_purpose = (source["allowed_purposes"][0] if source["allowed_purposes"] else "procurement_scouting")
    sel_purpose = _form_str(preview_form, "purpose", default_purpose)
    for pk, pl in workbench.PURPOSES.items():
        sel = " selected" if pk == sel_purpose else ""
        purpose_opts.append(f'<option value="{e(pk)}"{sel}>{e(pl)}</option>')

    prev_extra = ""
    if source["connector"] == "find-a-tender" and source["access_mode"] == "api":
        prev_extra = (
            '<div class="field"><label for="p-stages">公告阶段</label>'
            f'<input id="p-stages" type="text" name="stages" value="{e(_form_str(preview_form, "stages", cfg.get("stages", "tender")))}"></div>'
            '<div class="field"><label for="p-from">窗口起（选填）</label>'
            f'<input id="p-from" type="text" name="window_from" value="{e(_form_str(preview_form, "window_from"))}" placeholder="留空按最近 60 分钟"></div>'
            '<div class="field"><label for="p-to">窗口止（选填）</label>'
            f'<input id="p-to" type="text" name="window_to" value="{e(_form_str(preview_form, "window_to"))}"></div>'
        )
    elif source["access_mode"] in ("replay_file", "operator_file"):
        prev_extra = (
            '<div class="field field-full"><label for="p-file">预览文件路径（留空用默认路径）</label>'
            f'<input id="p-file" type="text" name="file_override" value="{e(_form_str(preview_form, "file_override", source["endpoint_or_path"]))}"></div>'
        )

    preview_btn_label = "预览最近帖子" if is_forum else "预览采集内容"
    if source["connector"] == youtube_discovery.CONNECTOR:
        kstat = youtube_discovery.key_status(getattr(wb, "youtube_api_key_file", None))
        ktag = "tag-pass" if kstat["configured"] else "tag-warn"
        preview_box = (
            '<section class="card" id="source-preview">'
            '<div class="card-head"><h2>YouTube 公开只读查询预览</h2>'
            f'<span class="tag {ktag}">{e(kstat["reason"])}</span></div>'
            '<p class="sub">YouTube 公开查询需要填写搜索关键词及频道筛选条件，请使用路径 B 正常新建页进行预览与保存。</p>'
            f'<div class="form-actions"><a class="btn btn-primary" href="/scouts/new?path_type=creator&source_id={e(source_id)}">'
            '前往路径 B 新建页预览 YouTube 查询</a></div>'
            "</section>"
        )
    else:
        preview_box = (
            '<section class="card" id="source-preview">'
            f'<div class="card-head"><h2>{e(preview_btn_label)}</h2>'
            '<span class="sub">先做授权检查与原子限流占位，不写入商机池</span></div>'
            f'<form method="post" action="/sources/{e(source_id)}/preview">'
            '<div class="form-grid">'
            '<div class="field"><label for="p-purpose">校验用途</label>'
            f'<select id="p-purpose" name="purpose">{"".join(purpose_opts)}</select></div>'
            f"{prev_extra}"
            "</div>"
            f'<div class="form-actions"><button type="submit" class="btn btn-primary">{e(preview_btn_label)}</button></div>'
            "</form>"
            f"{_render_preview_result(preview_result, is_forum=is_forum)}"
            "</section>"
        )

    # 2. 详情与授权编辑表单
    pol_opts = []
    cur_policy = _form_str(form_values, "usage_policy", source["usage_policy"])
    for pol in workbench.USAGE_POLICIES:
        sel = " selected" if pol == cur_policy else ""
        pol_opts.append(f'<option value="{pol}"{sel}>{e(workbench.USAGE_POLICY_LABELS[pol])}</option>')

    cur_purposes = (
        set(_form_list(form_values, "allowed_purposes"))
        if form_values is not None
        else set(source.get("allowed_purposes") or [])
    )
    purpose_checks = []
    for pk, pl in workbench.PURPOSES.items():
        chk = " checked" if pk in cur_purposes else ""
        purpose_checks.append(
            f'<label class="check-inline"><input type="checkbox" name="allowed_purposes" value="{e(pk)}"{chk}> {e(pl)}</label>'
        )

    forum_readonly_info = ""
    if is_forum:
        f_mode = cfg.get("mode", FORUM_SUPPORTED_MODE)
        f_kws = ", ".join(cfg.get("keywords") or []) if isinstance(cfg.get("keywords"), list) else str(cfg.get("keywords") or "—")
        mode_tag = badge("已支持", "green") if f_mode == FORUM_SUPPORTED_MODE else badge("待适配", "amber")
        forum_readonly_info = (
            '<div class="sub-box" style="margin-top:16px">'
            f'<h3>论坛站点配置 {mode_tag}</h3>'
            + kv_list([
                ("采集方式", f'<code>{e(f_mode)}</code>'),
                ("站点参数 site", f'<code>{e(cfg.get("site") or "—")}</code>'),
                ("种子 / 版块网址", ext_link(cfg.get("url") or source["endpoint_or_path"], cfg.get("url") or source["endpoint_or_path"])),
                ("默认关键词", e(f_kws)),
                ("观察窗口", f'{e(cfg.get("window_days", "—"))} 天'),
                ("最小请求间隔", f'{e(cfg.get("min_interval_seconds", "—"))} 秒'),
                ("翻页上限", f'{e(cfg.get("max_pages", "—"))} 页 × {e(cfg.get("pagesize", "—"))} 条'),
                ("回放目录", f'<code>{e(cfg.get("replay_dir"))}</code>' if cfg.get("replay_dir") else "—（实时接口）"),
            ])
            + "</div>"
        )

    edit_card = (
        '<section class="card" id="source-edit">'
        '<div class="card-head"><h2>授权与连接配置</h2>'
        f'<span class="sub">最近更新 {when(source.get("updated_at"))}</span></div>'
        f'<form method="post" action="/sources/{e(source_id)}">'
        '<div class="form-grid">'
        '<div class="field"><label for="es-name">数据源名称</label>'
        f'<input id="es-name" type="text" name="name" required value="{e(_form_str(form_values, "name", source["name"]))}"></div>'
        '<div class="field"><label for="es-rate">每小时频率上限（1–10000）</label>'
        f'<input id="es-rate" type="number" min="1" max="10000" name="rate_limit_per_hour" value="{e(_form_str(form_values, "rate_limit_per_hour", str(source["rate_limit_per_hour"])))}"></div>'
        '<div class="field field-full"><label for="es-endpoint">接口地址 / 文件路径</label>'
        f'<input id="es-endpoint" type="text" name="endpoint_or_path" required value="{e(_form_str(form_values, "endpoint_or_path", source["endpoint_or_path"]))}"></div>'
        '<div class="field"><label for="es-desc">描述</label>'
        f'<input id="es-desc" type="text" name="description" value="{e(_form_str(form_values, "description", source["description"]))}"></div>'
        '<div class="field"><label for="es-scope">允许的数据范围</label>'
        f'<input id="es-scope" type="text" name="data_scope" value="{e(_form_str(form_values, "data_scope", source["data_scope"]))}"></div>'
        '<div class="field"><label for="es-policy">授权策略</label>'
        f'<select id="es-policy" name="usage_policy">{"".join(pol_opts)}</select></div>'
        '<div class="field"><label for="es-subj">授权对象与许可依据</label>'
        f'<input id="es-subj" type="text" name="auth_subject" value="{e(_form_str(form_values, "auth_subject", source["auth_subject"]))}"></div>'
        '<div class="field field-full"><label>允许的用途</label>'
        f'<div class="check-group">{"".join(purpose_checks)}</div></div>'
        '<div class="field field-full"><label for="es-note">授权与合规说明</label>'
        f'<textarea id="es-note" name="auth_note" rows="3">{e(_form_str(form_values, "auth_note", source["auth_note"]))}</textarea></div>'
        "</div>"
        f"{forum_readonly_info}"
        f"{creator_discovery_ui.render_source_permission_box(connector=source['connector'], form_values=form_values, existing=source)}"
        '<div class="form-actions"><button type="submit" class="btn btn-primary">保存配置</button></div>'
        "</form></section>"
    )

    return render_page(
        f"{source['name']} · 数据源",
        head + preview_box + edit_card,
        active_tab="sources",
        notice=notice,
        error=error,
    )


def forum_author_html(row: dict) -> str:
    """论坛帖子署名：有作者名则显示（有主页则链接）；只有主页没有名字时只给链接；都没有时只记「未知作者」。"""

    name = (row.get("author_name") or "").strip()
    link = safe_external_url(row.get("author_link"))
    if name and link:
        return f'<a href="{e(link)}" target="_blank" rel="noopener noreferrer">{e(name)}</a>'
    if name:
        return e(name)
    if link:
        return f'<a href="{e(link)}" target="_blank" rel="noopener noreferrer">作者主页（未提供署名）</a>'
    return '<span class="sub">未知作者</span>'


def forum_license_text(row: dict) -> str:
    return (row.get("content_license") or "").strip() or "未提供"


FORUM_SOURCE_LABEL = "Stack Exchange"


def _render_preview_result(res: dict | None, *, is_forum: bool) -> str:
    if not res:
        return ""
    auth = res.get("auth") or {}
    rate = res.get("rate_limit") or {}
    if not res.get("ok"):
        reason = auth.get("reason") if not auth.get("allowed") else rate.get("reason", "预览未通过")
        return f'<div class="notice notice-bad" style="margin-top:16px"><strong>预览阻断：</strong>{e(reason)}</div>'

    prev = res.get("preview") or {}
    items = prev.get("items") or []
    chips = [
        data_class_badge(prev.get("data_class")),
        badge(prev.get("channel", ""), "blue"),
        badge(f"展示 {prev.get('shown', len(items))} / 总计 {prev.get('total', len(items))}", "grey"),
    ]
    if is_forum and "matched" in prev:
        chips.append(badge(f"整窗命中 {prev['matched']} 条", "green" if prev["matched"] else "grey"))

    attribution_html = ""
    if prev.get("attribution"):
        attribution_html = f'<div class="notice notice-ok" style="margin-top:10px">{e(prev["attribution"])}</div>'

    rows = []
    for it in items:
        title_html = ext_link(it.get("url"), it.get("title") or "（无标题）") if it.get("url") else e(it.get("title") or "—")
        if is_forum:
            author_html = forum_author_html(it)
            hits = it.get("hits") or []
            if hits:
                hit_text = "；".join(
                    f"{h.get('keyword', '')}（{h.get('excerpt', '')[:60]}）" for h in hits
                )
            else:
                hit_text = it.get("amount") or "—"
            rows.append(
                f'<tr><td>{title_html}<div class="sub mono">{e(it.get("id"))}</div></td>'
                f'<td>{author_html}</td>'
                f'<td>{e(forum_license_text(it))}</td>'
                f'<td>{badge(it.get("status", "—"), "green" if it.get("status") == "命中" else "grey")}</td>'
                f'<td class="wrap">{e(hit_text)}</td>'
                f'<td class="mono">{when(it.get("published_at"))}</td></tr>'
            )
        else:
            rows.append(
                f'<tr><td>{title_html}<div class="sub mono">{e(it.get("ocid") or it.get("id"))}</div></td>'
                f'<td>{e(it.get("buyer") or "—")}</td>'
                f'<td class="mono">{when(it.get("published_at"))}</td>'
                f'<td class="mono">{e(it.get("deadline") or "—")}</td>'
                f'<td>{e(it.get("amount") or "—")}</td>'
                f'<td>{badge(it.get("status") or "—", "grey")}</td></tr>'
            )

    if is_forum:
        tbl_head = '<thead><tr><th>帖子标题（原帖链接）</th><th>作者署名</th><th>内容许可</th><th>命中</th><th>命中依据</th><th>发布时间</th></tr></thead>'
    else:
        tbl_head = '<thead><tr><th>标题 / 标识</th><th>采购方 / 博主</th><th>发布/时间</th><th>截止/阶段</th><th>金额/参考</th><th>状态</th></tr></thead>'

    table_html = (
        f'<table>{tbl_head}<tbody>{"".join(rows)}</tbody></table>'
        if rows
        else '<p class="sub" style="margin-top:12px">当前窗口或文件没有返回可预览的记录。</p>'
    )
    return (
        '<div class="preview-result" style="margin-top:18px">'
        f'<div class="chips" style="margin-bottom:10px">{"".join(chips)}</div>'
        f'<div class="sub">{e(prev.get("note") or "")} · 来源引用 <code>{e(prev.get("source_ref") or "—")}</code></div>'
        f"{attribution_html}"
        f'<div style="margin-top:12px">{table_html}</div>'
        "</div>"
    )


# ---------------------------------------------------------------- 运行记录、详情、批次差异与证据下钻


def render_runs_section(
    wb: workbench.WorkbenchStore,
    *,
    scout_id: str = "",
    status_filter: str = "",
    data_class: str = "",
    limit: int = 50,
    legacy_batches_html: str = "",
) -> str:
    """可嵌入 W1 `/batches` 页或独立展示的工作台运行记录卡片。

    `legacy_batches_html` 为 W1 只读冻结批次表（由主线生成），原样置于工作台运行卡片之前；
    不触碰也不伪造旧批次的 Scout 归属。
    """

    runs = wb.list_runs(scout_id=scout_id or None, limit=limit)
    scouts_by_id = {s["scout_id"]: s for s in wb.list_scouts()}

    filtered = []
    for r in runs:
        if status_filter and r["status"] != status_filter:
            continue
        if data_class and r["data_class"] != data_class:
            continue
        filtered.append(r)

    rows = []
    for r in filtered:
        rid = r["run_id"]
        sc = scouts_by_id.get(r["scout_id"])
        sc_name = sc["name"] if sc else r["scout_id"]
        summ = r.get("summary") or {}
        trig = TRIGGER_LABELS.get(r["trigger_kind"], r["trigger_kind"])
        retry_note = f' · 重试自 <code>{e(r["retry_of_run_id"])}</code>' if r.get("retry_of_run_id") else ""
        retry_btn = ""
        if r["status"] in ("failed", "blocked", "succeeded"):
            retry_btn = (
                f'<form class="inline-action" method="post" action="/runs/{e(rid)}/retry">'
                '<button type="submit" class="link-btn">重试</button></form>'
            )
        rows.append(
            f'<tr data-run-row="{e(rid)}">'
            f'<td><a class="row-title mono" href="/runs/{e(rid)}">{e(rid)}</a>'
            f'<div class="sub">{e(trig)}{retry_note}</div></td>'
            f'<td><a href="/scouts/{e(r["scout_id"])}">{e(sc_name)}</a>'
            f'<div class="sub mono">{e(r["version_tag"])}</div></td>'
            f'<td><div class="chips">{run_status_badge(r["status"])}{data_class_badge(r["data_class"])}</div>'
            f'<div class="sub">{e(workbench.INGEST_CHANNEL_LABELS.get(r["ingest_channel"], r["ingest_channel"]))}</div></td>'
            f'<td class="num">{num_or_dash(summ.get("evaluated_items"))}</td>'
            f'<td class="num">{num_or_dash(summ.get("passed"))} / {num_or_dash(summ.get("verify"))} / {num_or_dash(summ.get("rejected"))}</td>'
            f'<td class="mono">{when(r["created_at"])}</td>'
            f'<td class="actions-cell"><a href="/runs/{e(rid)}">明细</a>{retry_btn}</td>'
            "</tr>"
        )

    # 快捷对比入口（同 Scout 至少 2 次运行时显示）
    compare_bar = ""
    if len(filtered) >= 2:
        r_new, r_old = filtered[0], filtered[1]
        compare_href = f'/runs/compare?{urlencode({"run_a": r_old["run_id"], "run_b": r_new["run_id"]})}'
        compare_bar = f'<a class="btn btn-ghost btn-sm" href="{e(compare_href)}">对比最近两次运行差异</a>'

    filter_action = f"/scouts/{scout_id}" if scout_id else "/runs"
    st_opts = [f'<option value=""{"" if status_filter else " selected"}>全部状态</option>']
    for st_key, st_label in workbench.RUN_STATUS_LABELS.items():
        sel = " selected" if status_filter == st_key else ""
        st_opts.append(f'<option value="{e(st_key)}"{sel}>{e(st_label)}</option>')
    dc_opts = [f'<option value=""{"" if data_class else " selected"}>全部数据属性</option>']
    for dc_key, dc_label in workbench.DATA_CLASS_LABELS.items():
        sel = " selected" if data_class == dc_key else ""
        dc_opts.append(f'<option value="{e(dc_key)}"{sel}>{e(dc_label)}</option>')

    filter_form = ""
    if not scout_id:
        filter_form = (
            f'<form class="inline-form" method="get" action="{e(filter_action)}">'
            f'<select name="status" class="select-sm" aria-label="运行状态">{"".join(st_opts)}</select>'
            f'<select name="data_class" class="select-sm" aria-label="数据属性">{"".join(dc_opts)}</select>'
            '<button type="submit" class="btn btn-ghost btn-sm">筛选</button>'
            "</form>"
        )

    legacy = f'<div class="legacy-batches">{legacy_batches_html}</div>' if legacy_batches_html else ""
    if rows:
        body = (
            '<table><thead><tr><th>运行 ID / 触发</th><th>Scout / 版本</th><th>状态与来源属性</th>'
            '<th class="num">条目数</th><th class="num">通过 / 待核实 / 淘汰</th><th>创建时间</th><th>操作</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>'
        )
    else:
        body = '<p class="sub">暂无工作台运行记录。</p>'

    return (
        legacy
        + '<section class="card" id="workbench-runs">'
        '<div class="card-head">'
        '<div class="title-row"><h2>工作台运行记录</h2>'
        f'<span class="sub">共 {len(filtered)} 次</span></div>'
        f'<div class="head-actions">{compare_bar}{filter_form}</div></div>'
        f"{body}</section>"
    )


def render_runs_page(
    wb: workbench.WorkbenchStore,
    *,
    legacy_batches_html: str = "",
    scout_id: str = "",
    status_filter: str = "",
    data_class: str = "",
    limit: int = 50,
    notice: str = "",
    error: str = "",
) -> str:
    head = (
        '<div class="page-head page-head-split">'
        '<div><h1>批次记录</h1>'
        '<div class="sub">展示工作台运行批次与已冻结历史批次；历史批次未核实 Scout 归属时保持独立展示，不自动关联。</div></div>'
        '<div class="head-actions"><a class="btn btn-ghost" href="/runs/compare">批次差异对比</a></div>'
        "</div>"
    )
    runs_card = render_runs_section(
        wb,
        scout_id=scout_id,
        status_filter=status_filter,
        data_class=data_class,
        limit=limit,
    )
    return render_page(
        "批次记录",
        head + runs_card + legacy_batches_html,
        active_tab="batches",
        notice=notice,
        error=error,
    )


def render_run_detail(
    wb: workbench.WorkbenchStore,
    run_id: str,
    *,
    outcome_filter: str = "",
    query: str = "",
    notice: str = "",
    error: str = "",
) -> str:
    run = wb.get_run(run_id)
    scout = wb.get_scout(run["scout_id"])
    summ = run.get("summary") or {}
    auth = run.get("auth_check") or {}

    head = (
        '<div class="page-head page-head-split">'
        '<div><div class="crumbs"><a href="/batches">← 批次记录</a> / '
        f'<a href="/scouts/{e(scout["scout_id"])}">{e(scout["name"])}</a></div>'
        f'<div class="title-row"><h1>运行 {e(run_id)}</h1>'
        f'{run_status_badge(run["status"])}{data_class_badge(run["data_class"])}'
        f'{badge(run["version_tag"], "blue")}</div></div>'
        '<div class="head-actions">'
        f'<a class="btn btn-ghost" href="/runs/{e(run_id)}">刷新状态</a>'
        f'<form method="post" action="/runs/{e(run_id)}/retry" class="inline-action">'
        '<button type="submit" class="btn btn-primary">中断重试 / 幂等重跑</button></form>'
        "</div></div>"
    )

    in_progress_tip = ""
    if run["status"] in ("queued", "running"):
        in_progress_tip = (
            '<div class="notice notice-warn">本次运行正在后台执行中，关闭页面不会中断。'
            f'可稍后点击 <a href="/runs/{e(run_id)}">刷新状态</a> 查看最新进度。</div>'
        )
    err_tip = ""
    if run.get("error_message"):
        cls = "notice-warn" if run["status"] == "blocked" else "notice-bad"
        err_tip = f'<div class="notice {cls}"><strong>{"阻断原因" if run["status"] == "blocked" else "运行错误"}：</strong>{e(run["error_message"])}</div>'
    if summ.get("auth_blocked"):
        err_tip += f'<div class="notice notice-warn" id="run-auth-blocked"><strong>授权阻断摘要：</strong>{e(summ.get("auth_block_reason") or "数据源授权已撤回")}</div>'

    window_text = (
        f'{when(run.get("window_from"))} 至 {when(run.get("window_to"))}'
        if (run.get("window_from") or run.get("window_to"))
        else "—"
    )
    retry_html = (
        f'<a class="mono" href="/runs/{e(run["retry_of_run_id"])}">{e(run["retry_of_run_id"])}</a>'
        if run.get("retry_of_run_id")
        else "—"
    )

    meta_card = (
        '<section class="card"><div class="card-head"><h2>运行上下文与采集前授权检查</h2>'
        f'<span class="sub">{e(TRIGGER_LABELS.get(run["trigger_kind"], run["trigger_kind"]))}</span></div>'
        + kv_list([
            ("所属 Scout", f'<a href="/scouts/{e(scout["scout_id"])}">{e(scout["name"])}</a>'),
            ("配置版本", f'<a href="/scouts/{e(scout["scout_id"])}?version={e(run["version_id"])}">{e(run["version_tag"])}</a>'),
            ("数据源", f'<a href="/sources/{e(run["source_id"])}">{e(run["source_id"])}</a>'),
            ("入库途径", e(workbench.INGEST_CHANNEL_LABELS.get(run["ingest_channel"], run["ingest_channel"]))),
            ("采集窗口", window_text),
            ("输入引用 / sha256", f'<code>{e(run.get("input_ref") or "—")}</code> · <span class="mono">{e(short_sha(run.get("input_sha256")))}</span>'),
            ("评估时点", f'{when(run.get("evaluated_at"))}（{e(workbench.EVALUATED_AT_MODE_LABELS.get(run.get("evaluated_at_mode", ""), run.get("evaluated_at_mode") or "—"))}）'),
            ("观察时点", when(run.get("observed_at"))),
            ("开始 / 结束", f'{when(run.get("started_at"))} / {when(run.get("finished_at"))}'),
            ("重试来源", retry_html),
            ("授权检查结果", f'{badge("通过" if auth.get("allowed") else ("待检查" if auth.get("allowed") is None else "阻断"), "green" if auth.get("allowed") else ("grey" if auth.get("allowed") is None else "red"))} {e(auth.get("reason") or "")}'),
        ])
        + "</section>"
    )

    # 汇总计数条
    stats_strip = (
        '<div class="mini-kpis">'
        f'<div class="mini-kpi"><span>解析 / 抓取</span><strong>{num_or_dash(summ.get("parsed", summ.get("fetched")))}</strong></div>'
        f'<div class="mini-kpi"><span>新增入池</span><strong>{num_or_dash(summ.get("inserted"))}</strong></div>'
        f'<div class="mini-kpi"><span>去重复用</span><strong>{num_or_dash(summ.get("existing"))}</strong></div>'
        f'<div class="mini-kpi"><span>通过</span><strong>{num_or_dash(summ.get("passed"))}</strong></div>'
        f'<div class="mini-kpi"><span>待核实</span><strong>{num_or_dash(summ.get("verify"))}</strong></div>'
        f'<div class="mini-kpi"><span>淘汰 / 阻断</span><strong>{num_or_dash(summ.get("rejected"))} / {num_or_dash(summ.get("blocked"))}</strong></div>'
        "</div>"
    )

    # 同 Scout 其他运行对比选择器
    other_runs = [r for r in scout["runs"] if r["run_id"] != run_id]
    compare_card = ""
    if other_runs:
        opts = "".join(
            f'<option value="{e(r["run_id"])}">{e(r["run_id"])} · {e(r["version_tag"])} · {when(r["created_at"])}</option>'
            for r in other_runs
        )
        compare_card = (
            '<section class="card"><div class="card-head"><h2>与其他运行对比批次差异</h2>'
            '<span class="sub">比较配置变更与筛选结果变化</span></div>'
            '<form class="inline-form" method="get" action="/runs/compare">'
            f'<input type="hidden" name="run_b" value="{e(run_id)}">'
            '<label for="cmp-a">基准运行（旧）：</label>'
            f'<select id="cmp-a" name="run_a">{opts}</select>'
            '<button type="submit" class="btn btn-ghost">对比差异</button>'
            "</form></section>"
        )

    # 筛选与明细表
    q_low = (query or "").strip().lower()
    items = run.get("items") or []
    shown_items = []
    for it in items:
        if outcome_filter and it.get("final_outcome") != outcome_filter:
            continue
        if q_low:
            hay = " ".join(str(it.get(k) or "") for k in ("title", "buyer", "item_key", "reason")).lower()
            if q_low not in hay:
                continue
        shown_items.append(it)

    oc_opts = [f'<option value=""{"" if outcome_filter else " selected"}>全部结论</option>']
    for ok, ol in OUTCOME_LABELS.items():
        sel = " selected" if outcome_filter == ok else ""
        oc_opts.append(f'<option value="{ok}"{sel}>{e(ol)}</option>')

    item_rows = []
    for it in shown_items:
        ikey = it["item_key"]
        detail_href = f'/runs/{e(run_id)}/items/{quote(ikey, safe="")}'
        ext_html = f' · {ext_link(it.get("notice_url"), "原文 ↗")}' if it.get("notice_url") else ""
        item_rows.append(
            f'<tr data-item-row="{e(ikey)}">'
            f'<td><a class="row-title" href="{detail_href}">{e(it.get("title") or "（无标题）")}</a>'
            f'<div class="sub mono">{e(ikey)}{ext_html}</div></td>'
            f'<td>{e(it.get("buyer") or "—")}</td>'
            f'<td class="mono">{e(it.get("deadline_raw") or "—")}</td>'
            f'<td>{outcome_badge(it.get("final_outcome"))}</td>'
            f'<td class="wrap">{e(it.get("reason") or "—")}</td>'
            f'<td class="num">{num_or_dash(it.get("evidence_count"))}</td>'
            f'<td class="actions-cell"><a href="{detail_href}">证据 / 详情</a></td>'
            "</tr>"
        )

    empty_items_msg = (
        '<p class="sub">授权已阻断：不列出账号、姓名或命中明细（归档原件保留在数据库中，不对外展示）。</p>'
        if summ.get("auth_blocked")
        else '<p class="sub">当前条件下没有匹配的当批明细条目。</p>'
    )
    items_body = (
        '<table><thead><tr><th>标的 / 候选</th><th>采购方 / 博主</th><th>截止 / 依据</th>'
        '<th>结论</th><th>筛选理由</th><th class="num">证据</th><th>操作</th></tr></thead>'
        f'<tbody>{"".join(item_rows)}</tbody></table>'
        if item_rows
        else empty_items_msg
    )

    items_card = (
        '<section class="card" id="run-items">'
        '<div class="card-head">'
        f'<div class="title-row"><h2>当批明细</h2><span class="sub">展示 {len(shown_items)} / 共 {len(items)} 条</span></div>'
        f'<form class="inline-form" method="get" action="/runs/{e(run_id)}">'
        f'<select name="outcome" class="select-sm" aria-label="按结论筛选">{"".join(oc_opts)}</select>'
        f'<input type="search" name="q" class="input-sm" value="{e(query)}" placeholder="搜索标题/买家/理由">'
        '<button type="submit" class="btn btn-ghost btn-sm">筛选</button>'
        "</form></div>"
        f"{items_body}</section>"
    )

    yt_block = (
        youtube_discovery_ui.render_run_block(run, marks=wb.get_creator_review_marks(run["scout_id"]))
        if youtube_discovery_ui is not None
        else ""
    )
    analysis_block = (
        pathb_analysis_ui.render_run_block(run, wb=wb, replay_only=bool(getattr(wb, "replay_only", False)))
        if pathb_analysis_ui is not None else ""
    )
    aggregate_link = (
        f'<p style="margin:8px 0 0"><a class="btn" href="/pathb/aggregate?scout_id={e(run["scout_id"])}">跨视频需求聚合（本 Scout）</a></p>'
        if pathb_aggregate_ui is not None and run.get("connector") == "youtube_public_api"
        else ""
    )
    body = (head + in_progress_tip + err_tip + stats_strip + meta_card + compare_card + items_card + aggregate_link
            + creator_discovery_ui.render_run_block(run) + yt_block + analysis_block)
    return render_page(f"运行 {run_id}", body, active_tab="batches", notice=notice, error=error)


def render_run_compare(
    wb: workbench.WorkbenchStore,
    *,
    run_a_id: str = "",
    run_b_id: str = "",
    scout_id: str = "",
    error: str = "",
) -> str:
    """批次差异页（复用 workbench.compare_runs）。"""

    all_runs = wb.list_runs(scout_id=scout_id or None, limit=50)
    opts_a = ['<option value="">选择基准运行（旧）</option>']
    opts_b = ['<option value="">选择对比运行（新）</option>']
    for r in all_runs:
        label = f"{r['run_id']} · {r['version_tag']} · {workbench.RUN_STATUS_LABELS.get(r['status'], r['status'])} · {r['created_at']}"
        opts_a.append(f'<option value="{e(r["run_id"])}"{" selected" if r["run_id"] == run_a_id else ""}>{e(label)}</option>')
        opts_b.append(f'<option value="{e(r["run_id"])}"{" selected" if r["run_id"] == run_b_id else ""}>{e(label)}</option>')

    selector_card = (
        '<section class="card">'
        '<div class="card-head"><h2>选择两次运行</h2><span class="sub">定位配置变更引起的筛选结果差异</span></div>'
        '<form class="form-grid" method="get" action="/runs/compare">'
        f'<div class="field"><label for="sel-a">基准运行（A）</label><select id="sel-a" name="run_a">{"".join(opts_a)}</select></div>'
        f'<div class="field"><label for="sel-b">目标运行（B）</label><select id="sel-b" name="run_b">{"".join(opts_b)}</select></div>'
        '<div class="field field-full"><button type="submit" class="btn btn-primary">生成差异报告</button></div>'
        "</form></section>"
    )

    result_html = ""
    if run_a_id and run_b_id:
        run_a = wb.get_run(run_a_id)
        run_b = wb.get_run(run_b_id)
        ver_a = wb.get_version(run_a["version_id"])
        ver_b = wb.get_version(run_b["version_id"])
        diff = workbench.compare_runs(run_a, run_b, ver_a, ver_b)

        if diff.get("auth_blocked"):
            result_html = (
                '<div class="notice notice-warn" id="compare-auth-blocked">'
                f'<strong>授权阻断（批次对比已隐藏）：</strong>{e(diff["explanation"])}</div>'
            )
        else:
            cfg_rows = "".join(
                f'<tr><td>{e(d["label"])}</td><td class="mono">{e(d["before"])}</td><td class="mono">{e(d["after"])}</td></tr>'
                for d in diff["config_changes"]
            ) or '<tr><td colspan="3" class="sub">两次运行的配置完全一致。</td></tr>'

            deltas = diff["metric_deltas"]
            delta_strip = (
                '<div class="mini-kpis">'
                + "".join(
                    f'<div class="mini-kpi"><span>{e(OUTCOME_LABELS.get(k, k))}</span>'
                    f'<strong>{deltas[k][0]} → {deltas[k][1]}</strong></div>'
                    for k in ("passed", "verify", "rejected", "blocked")
                    if k in deltas
                )
                + "</div>"
            )

            chg_rows = "".join(
                f'<tr><td><strong>{e(it["title"])}</strong><div class="sub mono">{e(it["item_key"])}</div></td>'
                f'<td>{outcome_badge(it["before_outcome"])} → {outcome_badge(it["after_outcome"])}</td>'
                f'<td class="wrap"><div class="sub">前：{e(it["before_reason"])}</div><div>后：{e(it["after_reason"])}</div></td></tr>'
                for it in diff["changed_items"]
            ) or '<tr><td colspan="3" class="sub">无状态或理由变化的条目。</td></tr>'

            add_rows = "".join(
                f'<tr><td>{e(it.get("title"))}</td><td class="mono">{e(it.get("item_key"))}</td><td>{outcome_badge(it.get("final_outcome"))}</td></tr>'
                for it in diff["added_items"]
            ) or '<tr><td colspan="3" class="sub">无新增条目。</td></tr>'

            rem_rows = "".join(
                f'<tr><td>{e(it.get("title"))}</td><td class="mono">{e(it.get("item_key"))}</td><td>{outcome_badge(it.get("final_outcome"))}</td></tr>'
                for it in diff["removed_items"]
            ) or '<tr><td colspan="3" class="sub">无减少条目。</td></tr>'

            result_html = (
                f'<div class="notice notice-ok"><strong>差异解释：</strong>{e(diff["explanation"])}</div>'
                f"{delta_strip}"
                '<section class="card"><div class="card-head"><h2>配置项变化</h2>'
                f'<span class="sub">{e(ver_a["version_tag"])} → {e(ver_b["version_tag"])}</span></div>'
                '<table><thead><tr><th>配置项</th><th>旧值（A）</th><th>新值（B）</th></tr></thead>'
                f'<tbody>{cfg_rows}</tbody></table></section>'
                '<section class="card"><div class="card-head"><h2>结论或理由变化明细</h2>'
                f'<span class="sub">共 {len(diff["changed_items"])} 条</span></div>'
                '<table><thead><tr><th>条目</th><th>结论变化</th><th>理由对照</th></tr></thead>'
                f'<tbody>{chg_rows}</tbody></table></section>'
                '<div class="grid-2">'
                '<section class="card"><div class="card-head"><h2>B 中新增条目</h2>'
                f'<span class="sub">{len(diff["added_items"])} 条</span></div>'
                f'<table><thead><tr><th>标题</th><th>键</th><th>结论</th></tr></thead><tbody>{add_rows}</tbody></table></section>'
                '<section class="card"><div class="card-head"><h2>B 中减少条目</h2>'
                f'<span class="sub">{len(diff["removed_items"])} 条</span></div>'
                f'<table><thead><tr><th>标题</th><th>键</th><th>原结论</th></tr></thead><tbody>{rem_rows}</tbody></table></section>'
                "</div>"
            )

    head = (
        '<div class="page-head">'
        '<div class="crumbs"><a href="/batches">← 返回批次记录</a></div>'
        "<h1>批次差异对比</h1></div>"
    )
    return render_page("批次差异对比", head + selector_card + result_html, active_tab="batches", error=error)


def forum_attribution_pairs(run: dict, item: dict) -> list[tuple[str, str]]:
    """论坛帖子在商机信息里的署名 / 许可 / 来源；非论坛运行返回空列表。"""

    if run.get("connector") != FORUM_CONNECTOR:
        return []
    return [
        ("帖子来源", f"来源：{FORUM_SOURCE_LABEL}"),
        ("作者署名", forum_author_html(item)),
        ("内容许可", e(forum_license_text(item))),
    ]


def render_run_item_detail(
    wb: workbench.WorkbenchStore,
    run_id: str,
    item_key: str,
    *,
    assess_html: str = "",
    verify_html: str = "",
    followup_html: str = "",
    follow_url: str = "",
    notice: str = "",
    error: str = "",
) -> str:
    """运行商机与冻结证据下钻页（复用 wb.get_run_item，预留 W3/W4/W5 插槽）。"""

    bundle = wb.get_run_item(run_id, item_key)
    run = bundle["run"]
    item = bundle["item"]
    evidences = bundle["evidence"]
    scout = wb.get_scout(run["scout_id"])
    w4_href = follow_url or f'/runs/{e(run_id)}/items/{quote(item_key, safe="")}/follow'

    head = (
        '<div class="page-head page-head-split">'
        '<div><div class="crumbs"><a href="/batches">批次记录</a> / '
        f'<a href="/runs/{e(run_id)}">运行 {e(run_id)}</a></div>'
        f'<div class="title-row"><h1>{e(item.get("title") or "商机详情")}</h1>'
        f'{outcome_badge(item.get("final_outcome"))}{data_class_badge(run["data_class"])}</div>'
        f'<div class="sub mono">{e(item_key)}</div></div>'
        '<div class="head-actions">'
        f'<a class="btn btn-primary" href="{e(w4_href)}">验证与跟进</a>'
        "</div></div>"
    )

    info_card = (
        '<section class="card"><div class="card-head"><h2>商机与筛选结论</h2>'
        f'<span class="sub">{e(scout["name"])} · {e(run["version_tag"])}</span></div>'
        + kv_list([
            ("采购方 / 博主", e(item.get("buyer") or "—")),
            ("标段 / 阶段", e(f'{item.get("round_id", "—")} / {item.get("lot_id", "—")}')),
            ("截止 / 证据引用", e(item.get("deadline_raw") or "—")),
            ("最终结论", outcome_badge(item.get("final_outcome"))),
            ("规则结论 / 附加条件", f'{e(item.get("rule_outcome") or "—")} / {e(item.get("extra_outcome") or "—")}'),
            ("筛选理由", f'<span class="wrap">{e(item.get("reason") or "—")}</span>'),
            ("入库途径", e(workbench.INGEST_CHANNEL_LABELS.get(run["ingest_channel"], run["ingest_channel"]))),
            ("外部原文", ext_link(item.get("notice_url"), "打开原公告 / 原帖 ↗") if item.get("notice_url") else "—"),
        ] + forum_attribution_pairs(run, item))
        + "</section>"
    )

    ev_cards = []
    for idx, ev in enumerate(evidences, 1):
        ver_state = ev.get("verified")
        if ver_state is True:
            ver_badge = badge("原文 sha256 校验一致", "green")
        elif ver_state is False:
            ver_badge = badge("原文不可用或校验不一致", "amber")
        else:
            ver_badge = badge("冻结索引记录", "blue")

        ev_pairs = [
            ("来源", e(ev.get("source") or "—")),
            ("标识", f'<span class="mono">{e(ev.get("ocid") or ev.get("candidate_id") or "—")}</span>'),
            ("版本 / 证据引用", f'<span class="mono">{e(ev.get("release_id") or ev.get("evidence_ref") or "—")}</span>'),
            ("指纹 sha256", f'<span class="mono">{e(ev.get("raw_sha256") or ev.get("inputs_sha256") or "—")}</span>'),
            ("核验状态", ver_badge),
        ]
        if ev.get("notice_url"):
            ev_pairs.append(("原文链接", ext_link(ev.get("notice_url"), ev.get("notice_url"))))

        raw_block = ""
        if ev.get("raw_json"):
            try:
                pretty = json.dumps(json.loads(ev["raw_json"]), ensure_ascii=False, indent=2)
            except ValueError:
                pretty = str(ev["raw_json"])
            raw_block = f'<details><summary>查看已核验原文</summary><pre class="raw">{e(pretty)}</pre></details>'

        ev_cards.append(
            f'<div class="sub-box" style="margin-bottom:12px" data-evidence-idx="{idx}">'
            f'<h3>证据 #{idx} · {e(ev.get("title") or ev.get("evidence_ref") or ev.get("release_id") or "")}</h3>'
            f'{kv_list(ev_pairs)}{raw_block}</div>'
        )

    evidence_section = (
        '<section class="card" id="frozen-evidence">'
        f'<div class="card-head"><h2>当批冻结证据</h2><span class="sub">共 {len(evidences)} 条</span></div>'
        + ("".join(ev_cards) if ev_cards else '<p class="sub">本次运行未关联到原始证据行。</p>')
        + "</section>"
    )

    slots = assess_html + verify_html + followup_html
    yt_item_block = (
        youtube_discovery_ui.render_item_block(
            run, item, mark=wb.get_creator_review_marks(run["scout_id"]).get(item["item_key"])
        )
        if youtube_discovery_ui is not None
        else ""
    )
    body = head + info_card + creator_discovery_ui.render_item_block(run, item) + yt_item_block + evidence_section + slots
    # 收益评估区块依赖独立样式表（由收益模块按 GET /static/webassess.css 提供）；
    # 用 <link> 引入以满足 CSP style-src 'self'，不放开内联样式。无收益区块时不加载。
    extra_head = ""
    if assess_html:
        extra_head = '<link rel="stylesheet" href="/static/webassess.css">'
    return render_page(
        f"{item.get('title') or '商机详情'} · 证据下钻", body, active_tab="batches",
        notice=notice, error=error, extra_head=extra_head,
    )
