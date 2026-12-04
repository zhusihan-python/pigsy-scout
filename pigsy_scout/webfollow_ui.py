"""W4 / W5 独立 Web 渲染层、表单处理与可挂载路由适配器（FollowRouter）。

设计目标：
1. 供 W2 主线 `web.py` 一行挂载（`router.dispatch(method, path, query=..., form=...)`），
   同时提供可嵌入商机详情页与首页的 HTML 片段函数。
2. 在 W2 `web.py` 尚未合入前，提供独立的本机回环调试服务 `open_follow_server(...)`，
   用于独立 HTTP 与浏览器验证（仅监听 127.0.0.1，严格校验 Host，不写 data/ops-*）。
3. 零外部依赖、零内联脚本（兼容严格 CSP：`form-action 'self'`），兼容 Python 3.11。
"""

from __future__ import annotations

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import validation, webfollow
from .webfollow import FollowError, FollowStore

HOST = "127.0.0.1"
STATIC_DIR = Path(__file__).resolve().parent / "webstatic"
STATIC_FILES = {
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/static/boar.png": ("boar.png", "image/png"),
}
ALLOWED_HOST_RE = re.compile(r"^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$", re.IGNORECASE)

EXTRA_CSS = """
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; margin-bottom: 18px; }
.kpi-card { display: block; background: var(--card); border: 1px solid var(--line); border-radius: var(--radius); padding: 16px 18px; color: var(--ink); }
.kpi-card:hover { border-color: var(--green); text-decoration: none; }
.kpi-label { font-size: 13px; color: var(--muted); }
.kpi-value { font-size: 32px; font-weight: 700; margin: 4px 0; color: var(--green); }
.kpi-desc { font-size: 12px; color: var(--muted); }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; background: var(--head); color: var(--ink); }
.badge-ok { background: var(--green-soft); color: var(--green-text); }
.badge-warn { background: var(--amber-soft); color: var(--amber-ink); }
.badge-bad { background: var(--red-soft); color: var(--red); }
.badge-info { background: var(--blue-soft); color: var(--blue-ink); }
.notice-banner { padding: 10px 14px; border-radius: var(--radius); margin-bottom: 14px; font-size: 14px; }
.notice-ok { background: var(--green-soft); color: var(--green-text); }
.notice-warn { background: var(--amber-soft); color: var(--amber-ink); }
.notice-bad { background: var(--red-soft); color: var(--red); }
.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin: 12px 0; }
.form-field { display: flex; flex-direction: column; gap: 4px; font-size: 13px; }
.form-field label { font-weight: 600; color: var(--ink); }
.form-field input, .form-field select, .form-field textarea {
  padding: 7px 10px; border: 1px solid var(--line); border-radius: 8px; font: inherit; background: #fff; color: var(--ink);
}
.btn { display: inline-block; padding: 8px 16px; border-radius: 8px; border: 1px solid var(--green); background: var(--green); color: #fff; font-weight: 600; cursor: pointer; font-size: 14px; }
.btn:hover { opacity: 0.92; text-decoration: none; }
.btn-secondary { background: var(--card); color: var(--green); }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { background: var(--head); font-weight: 600; }
.kv { display: grid; grid-template-columns: 180px 1fr; gap: 6px 14px; font-size: 14px; }
.kv dt { color: var(--muted); font-weight: 600; }
.kv dd { margin: 0; word-break: break-word; }
pre.demo-box { background: #f8faf9; border: 1px solid var(--line); border-radius: 8px; padding: 14px; overflow-x: auto; white-space: pre-wrap; }
.pill-nav { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.pill { padding: 5px 12px; border-radius: 999px; border: 1px solid var(--line); background: var(--card); font-size: 13px; color: var(--ink); }
.pill.is-active { background: var(--green); color: #fff; border-color: var(--green); }
"""


def _e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def _badge(text: str, kind: str = "info") -> str:
    cls = {
        "ok": "badge badge-ok",
        "warn": "badge badge-warn",
        "bad": "badge badge-bad",
        "info": "badge badge-info",
    }.get(kind, "badge")
    return f'<span class="{cls}">{_e(text)}</span>'


def _fmt_rate(block: dict) -> str:
    num = block["numerator"]
    den = block["denominator"]
    if den == 0 or block.get("rate") is None:
        return f"{num}/{den}（暂无数据）"
    pct = block["rate"] * 100.0
    return f"{num}/{den}（{pct:.1f}%）"


def _fmt_num(value, currency: str = "") -> str:
    if value is None:
        return "—"
    prefix = f"{currency} " if currency else ""
    return f"{prefix}{float(value):,.2f}"


def _fmt_delta(value, currency: str = "") -> str:
    if value is None:
        return "—"
    v = float(value)
    sign = "+" if v > 0 else ""
    prefix = f"{currency} " if currency else ""
    return f"{sign}{prefix}{v:,.2f}"


def _enc(text: str) -> str:
    return quote(str(text), safe="")


def _page_shell(title: str, body: str, *, active_tab: str = "overview", mode_label: str = "", is_simulated: bool = False) -> str:
    tabs = [
        ("overview", "探测流程 · 指标总览", "/overview"),
        ("review", "批次复盘 · A6", "/review"),
    ]
    nav_parts = []
    for key, label, href in tabs:
        cls = "tab is-active" if key == active_tab else "tab"
        nav_parts.append(f'<a class="{cls}" href="{href}">{_e(label)}</a>')
    nav_html = "".join(nav_parts)
    bar_cls = "sourcebar is-replay" if is_simulated else "sourcebar"
    bar_html = (
        f'<div class="{bar_cls}"><strong>当前视角：</strong><span>{_e(mode_label)}</span>'
        f" · <span>仅本机内部记录，不代替运营执行对外联系</span></div>"
        if mode_label
        else ""
    )
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{_e(title)} · Pigsy Scout</title>"
        '<link rel="stylesheet" href="/static/app.css">'
        f"<style>{EXTRA_CSS}</style></head><body>"
        '<header class="topbar">'
        '<a class="brand" href="/overview"><img src="/static/boar.png" alt=""><span>Pigsy Scout</span></a>'
        f'<nav class="tabs">{nav_html}</nav></header>'
        f"{bar_html}"
        f"<main>{body}</main></body></html>"
    )


def _flash_html(msg: str | None, err: str | None) -> str:
    parts = []
    if msg:
        parts.append(f'<div class="notice-banner notice-ok">{_e(msg)}</div>')
    if err:
        parts.append(f'<div class="notice-banner notice-bad">操作未通过：{_e(err)}</div>')
    return "".join(parts)


# ---------------------------------------------------------------- 可嵌入片段（供 W2/W3 共用）


def render_overview_panel(overview: dict, *, base_url: str = "") -> str:
    """首页五项指标面板 HTML 片段（可直接嵌入 W2 首页）。"""

    dc = overview["data_class"]
    wd = overview.get("window_days", webfollow.DEFAULT_WINDOW_DAYS)
    as_of = overview["as_of"]
    qs = f"?mode={_enc(dc)}&window_days={wd}&as_of={_enc(as_of)}"
    cards = []
    for key in webfollow.METRIC_KEYS:
        label = webfollow.METRIC_LABELS[key]
        desc = webfollow.METRIC_DESCRIPTIONS[key]
        val = overview["stats"][key]
        href = f"{base_url}/overview/drilldown/{key}{qs}"
        cards.append(
            f'<a class="kpi-card" href="{href}" data-metric="{key}">'
            f'<div class="kpi-label">{_e(label)}</div>'
            f'<div class="kpi-value">{val}</div>'
            f'<div class="kpi-desc">{_e(desc)}</div></a>'
        )
    notes = (
        f'<p class="sub">统计窗口：{_e(overview["window_from"])} 至 {_e(as_of)}（近 {wd} 天）'
        f' · 口径：{_badge(overview["data_class_label"], "warn" if dc == "simulated" else "ok")}'
        f' · 跨 Scout 去重命中：{overview["cross_scout_dedup_count"]} 条'
        f' · 首页通过验证含超期推进：{overview["late_advance_count"]} 条（批次复盘将超期单列）</p>'
    )
    return f'<section class="overview-panel"><div class="kpi-grid">{"".join(cards)}</div>{notes}</section>'


def render_opportunity_validation_panel(
    val_data: dict,
    *,
    run_id: str | None = None,
    item_key: str | None = None,
    item_meta: dict | None = None,
    default_owner: str = "ops-team",
    default_quote_hours: int = 72,
    base_url: str = "",
) -> str:
    """商机详情页的验证区 HTML 片段（询价/Demo 任务入口 + 已有任务状态）。"""

    opp_key = val_data["opportunity_key"]
    dc = val_data["data_class"]
    parts = ['<section class="card">']
    parts.append('<div class="card-head"><h2>商机验证（询价 / Demo）</h2>')
    parts.append(_badge(webfollow.DATA_CLASS_LABELS.get(dc, dc), "warn" if dc == "simulated" else "ok"))
    parts.append("</div>")
    parts.append(
        '<div class="notice-banner notice-warn">'
        "对外联系由运营人员自行决定并执行；此处仅记录真实买家确认、报价、推进、拒绝、超时与 Demo 证据。"
        "</div>"
    )

    if val_data["has_validated"]:
        vp = val_data["validation_passed"]
        late_tag = _badge("超期推进（首页计累计，批次单列超期）", "warn") if vp["late_advance"] else _badge("按时推进", "ok")
        parts.append(
            f'<div class="notice-banner notice-ok">已通过验证：任务 #{vp["task_id"]}'
            f' · 报价 {_e(vp["quote_event_id"])} → 买家推进 {_e(vp["advance_event_id"])}'
            f'（{_e(vp["advance_action_label"])}） {late_tag}</div>'
        )
    elif val_data["has_confirmed"]:
        cf = val_data["confirmation"]
        parts.append(
            f'<div class="notice-banner notice-info">已有买家确认：{_e(cf["organization"])}'
            f'（规格：{_e(cf["spec"])}，数量：{cf["quantity"]:g}，证据：{_e(cf["evidence_ref"])}）</div>'
        )

    tasks = val_data["tasks"]
    if tasks:
        rows = []
        for entry in tasks:
            t = entry["task"]
            d = entry["derived"]
            state_kind = "ok" if d["state"] == "advanced" else ("bad" if d["state"] in ("rejected", "expired", "withdrawn") else "warn")
            rows.append(
                "<tr>"
                f'<td><a href="{base_url}/validation/tasks/{t["task_id"]}">#{t["task_id"]}</a></td>'
                f'<td>{_e(t["kind_label"])}</td>'
                f'<td>{_badge(d["state_label"], state_kind)}</td>'
                f'<td>{_e(t["owner"])}</td>'
                f'<td>{_e(t["question"])}</td>'
                f'<td>{d["valid_quote_count"]}/{d["quote_count"]}</td>'
                f'<td>{_e(d["quote_deadline_at"] or "待确认后冻结")}</td>'
                f'<td><a class="btn btn-secondary" href="{base_url}/validation/tasks/{t["task_id"]}">打开时间线与录入</a></td>'
                "</tr>"
            )
        parts.append(
            "<table><thead><tr>"
            "<th>任务</th><th>分支</th><th>推导状态</th><th>负责人</th>"
            "<th>关键疑问</th><th>有效/总报价</th><th>报价时限</th><th>操作</th>"
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table>'
        )
    else:
        parts.append('<p class="sub">该商机尚未创建验证任务。</p>')

    if run_id and item_key and (item_meta or {}).get("needs_assessment"):
        parts.append(
            '<div class="notice-banner notice-warn"><strong>先完成真实估算，再打开验证任务。</strong>'
            '硬规则通过只代表可以估算，不代表值得核实；系统不会用默认粗排分代开询价。'
            f'<p><a class="btn" href="/runs/{_enc(run_id)}/items/{_enc(item_key)}/assess">去完成 W3 收益估算（补数量、供给适配、核实工时与成本）</a></p></div>'
        )
    elif run_id and item_key:
        default_due = webfollow._fmt_utc("2026-12-31T12:00:00Z")
        suggested_kind = (item_meta or {}).get("stage") or "inquiry"
        parts.append(
            f'<form method="post" action="{base_url}/runs/{_enc(run_id)}/items/{_enc(item_key)}/validation/open">'
            "<h3>创建验证任务（同一范围同分支幂等去重）</h3>"
            '<div class="form-grid">'
            f'<div class="form-field"><label>分支类型</label><select name="kind">'
            f'<option value="inquiry" {"selected" if suggested_kind == "inquiry" else ""}>询价（inquiry）</option>'
            f'<option value="demo" {"selected" if suggested_kind == "demo" else ""}>Demo 展示（demo）</option>'
            "</select></div>"
            f'<div class="form-field"><label>负责人</label><input name="owner" value="{_e(default_owner)}" required></div>'
            f'<div class="form-field"><label>期限（UTC ISO）</label><input name="due_at" value="{_e(default_due)}" required></div>'
            f'<div class="form-field"><label>报价时限（小时）</label><input name="quote_deadline_hours" type="number" min="1" max="8760" value="{int(default_quote_hours)}"></div>'
            "</div>"
            '<div class="form-field"><label>本次验证要消除的关键疑问</label>'
            '<input name="question" value="核实买家明确规格、数量、目标交付条件及供应商有效报价" required></div>'
            '<p><button class="btn" type="submit">打开验证任务</button></p>'
            "</form>"
        )
    parts.append("</section>")
    return "".join(parts)


# 各阶段由结构化入参自动映射的内置字段名（时间线顶层已逐项展示）
_BUILTIN_FIELD_NAMES = {
    "负责人", "实施范围", "计划交付日", "交付物说明", "实际交付日", "验收结果",
    "维护责任人", "下次跟进时间", "复购/服务备注",
}
_HANDOVER_EVENT_LABELS = {
    "implementation_started": "启动实施",
    "delivery_recorded": "记录交付",
    "rework_started": "拒收后整改",
    "maintenance_entered": "进入维护",
    "maintenance_checkin": "维护跟进",
    "actuals_recorded": "记录实际收益",
}
# 时间线里逐项展示的 payload 键（中文名）；其余键原样列出
_HANDOVER_PAYLOAD_LABELS = {
    "owner": "负责人", "confirmed_scope": "实施范围", "planned_delivery_date": "计划交付日",
    "deliverables": "交付物", "actual_delivery_date": "实际交付日", "acceptance_result": "验收结果",
    "acceptance_evidence_ref": "验收凭据", "acceptance_note": "验收备注", "rework_round": "交付轮次",
    "reason": "拒收 / 整改原因", "corrective_plan": "整改计划", "rejected_delivery_ref": "被拒交付凭据",
    "maintenance_owner": "维护责任人", "next_followup_at": "下次跟进时间", "service_note": "服务备注",
    "actual_id": "实际收益记录", "currency": "币种", "period": "周期", "revenue": "收入",
    "total_cost": "总成本", "net": "净收益", "evidence_ref": "凭据", "note": "备注",
}


def _fmt_payload_value(key: str, value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".") if key not in ("revenue", "total_cost", "net") else f"{value:,.2f}"
    return str(value)


def _render_handover_timeline(events: list[dict]) -> str:
    """交接事件时间线（只追加）：按发生顺序显示每个阶段提交了什么、拒收理由与凭据、整改轮次、自定义字段填写值。"""

    if not events:
        return ""
    rows = []
    for ev in events:
        etype = ev["event_type"]
        p = ev.get("payload") or {}
        kind = {
            "delivery_recorded": ("bad" if str(p.get("acceptance_result", "")).startswith("rejected") else "ok"),
            "rework_started": "warn",
            "actuals_recorded": "info",
            "implementation_started": "info",
        }.get(etype, "ok")
        label = _HANDOVER_EVENT_LABELS.get(etype, etype)
        # 拒收 / 复验要一眼看清：交付轮次 + 验收结果
        if etype == "delivery_recorded":
            acc = str(p.get("acceptance_result") or "")
            label += f"（第 {int(p.get('rework_round') or 0) + 1} 轮 · {acc}）"
        lines = []
        for k, v in p.items():
            if k == "field_requirements_snapshot":
                continue
            if k == "field_values":
                # 只列版本自定义字段；与顶层结构化入参同名的内置字段（负责人/实施范围/交付物等）已在上面展示，不重复
                fv = v or {}
                custom = {n: val for n, val in fv.items() if n not in _BUILTIN_FIELD_NAMES}
                if custom:
                    lines.append("自定义字段：" + "；".join(f"{_e(n)}={_e(_fmt_payload_value(n, val))}" for n, val in custom.items()))
                continue
            if k in _HANDOVER_PAYLOAD_LABELS:
                text_v = _fmt_payload_value(k, v)
                if text_v == "—":
                    continue  # 空值不展示，避免一排「—」
                lines.append(f"{_HANDOVER_PAYLOAD_LABELS[k]}：{_e(text_v)}")
        snap = p.get("field_requirements_snapshot")
        if snap and snap.get("required"):
            lines.append(f"当时必填字段：{_e('、'.join(snap['required']))}")
        rows.append(
            "<tr>"
            f'<td class="mono">{_e(ev["occurred_at"])}</td>'
            f"<td>{_badge(label, kind)}</td>"
            f'<td>{_e(ev["recorded_by"])}</td>'
            f'<td>{"<br>".join(lines)}</td>'
            "</tr>"
        )
    return (
        '<div class="card"><div class="card-head"><h2>交接时间线（只追加，可审计）</h2>'
        f'<span class="sub">共 {len(events)} 条</span></div>'
        "<table><thead><tr><th>发生时刻</th><th>事件</th><th>记录人</th><th>内容</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def _render_actuals_history(
    opportunity_key: str, data_class: str, history: list[dict], comparison: dict | None
) -> str:
    """全部实际收益记录（新→旧）：口径 / 周期 / 记录时刻 / 凭据 / 净收益；当前查看的一笔高亮，其余可点切换。"""

    current_id = comparison["actual_id"] if comparison else None
    rows = []
    for a in history:
        is_cur = a["actual_id"] == current_id
        scope_label = "补货" if a["scope"] == "restock" else ("首批" if a["scope"] == "primary" and "·" in a["period"] else "整批/首批")
        href = f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(data_class)}&actual_id={_enc(a['actual_id'])}"
        link = (
            f'<span class="mono">{_e(a["actual_id"])}</span> {_badge("当前查看", "info")}'
            if is_cur
            else f'<a class="mono" href="{href}">{_e(a["actual_id"])}</a>'
        )
        rows.append(
            "<tr>"
            f"<td>{link}</td>"
            f"<td>{_e(scope_label)}（{ _e(a['scope']) }）</td>"
            f'<td class="mono">{_e(a["period"])}</td>'
            f'<td class="mono">{_e(a["recorded_at"])}</td>'
            f'<td class="mono">{_e(a["evidence_ref"])}</td>'
            f"<td>{_e(a['currency'])} {_fmt_num(a['net'])}</td>"
            f"<td>{_e(a['recorded_by'])}</td>"
            "</tr>"
        )
    return (
        '<div class="card"><div class="card-head"><h2>实际收益记录（全部）</h2>'
        f'<span class="sub">共 {len(history)} 笔；点记录号查看该笔与当时估算的差额</span></div>'
        "<table><thead><tr><th>记录</th><th>口径</th><th>周期</th><th>记录时刻</th><th>凭据</th><th>净收益</th><th>记录人</th></tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def render_opportunity_handover_panel(
    *,
    opportunity_key: str,
    data_class: str,
    handover: dict | None,
    comparison: dict | None,
    assessments: list[dict] = (),
    scout_id: str = "",
    version_id: str = "",
    has_validated: bool = False,
    base_url: str = "",
    requirements: dict | None = None,
    actuals_history: list[dict] | None = None,
    default_owner: str = "",
) -> str:
    """W5 单商机交接（实施→交付→维护）与实际收益复盘 HTML 片段。

    表单不预填任何实际事实：负责人仅带入 Scout 配置的 validation.default_owner（已知配置），其余留空必填；
    日期留空并以今天为可选下限，保留人工输入。

    `requirements` 形如 {"implementation": {...}, "delivery": {...}, "maintenance": {...}}，来自
    HandoverStore.stage_requirements(version_id, stage)。每个阶段表单按该 Scout 版本配置动态渲染自定义交接字段
    （必填加 required）；内置同名字段（负责人/实施范围/计划交付日等）由结构化输入自动映射，不重复渲染。
    `actuals_history` 是该商机全部实际收益记录（新→旧）；每行可点 `?actual_id=` 切换查看该笔与当时估算的差额。
    `handover["events"]` 渲染为只追加的时间线（提交/拒收理由与凭据、整改轮次、自定义字段填写值）。
    """

    stage_labels = {
        "none": "尚未启动实施",
        "implementation": "实施中",
        "delivered": "已交付",
        "maintenance": "维护中",
        "closed": "已完结",
    }
    stage = handover["stage"] if handover else "none"
    today = webfollow.utc_now()[:10]  # 供日期选择器作为下限提示，不作为预填值
    owner_attr = f' value="{_e(default_owner)}"' if default_owner else ' placeholder="填写实施负责人"'
    reqs = requirements or {}
    builtin_names = {
        "implementation": {"负责人", "实施范围", "计划交付日"},
        "delivery": {"交付物说明", "实际交付日", "验收结果"},
        "maintenance": {"维护责任人", "下次跟进时间", "复购/服务备注"},
    }

    def custom_field_inputs(stage_key: str) -> str:
        r = reqs.get(stage_key) or {}
        inputs = []
        for f in r.get("fields") or []:
            if f["name"] in builtin_names.get(stage_key, set()):
                continue
            req_attr = " required" if f["requirement"] == "必填" else ""
            opt_tag = "" if f["requirement"] == "必填" else "（选填）"
            inputs.append(
                f'<div class="form-field"><label>{_e(f["name"])}{opt_tag}</label>'
                f'<input name="field.{_e(f["name"])}"{req_attr}></div>'
            )
        cond = r.get("entry_condition")
        cond_html = f'<p class="sub">进入条件：{_e(cond)}</p>' if cond else ""
        extra = "".join(inputs) if inputs else '<p class="sub">该版本未配置额外交接字段。</p>'
        return cond_html + extra

    parts = ['<section class="card">']
    parts.append(
        f'<div class="card-head"><h2>W5 实施、交付、维护与实际收益复盘</h2>'
        f'{_badge(stage_labels.get(stage, stage), "ok" if stage in ("delivered", "maintenance") else "info")}</div>'
    )

    if handover is None:
        if not has_validated:
            parts.append('<p class="sub">商机尚未通过验证（须有有效报价与买家推进证据），暂不可启动实施。</p>')
        else:
            opts = []
            for a in assessments:
                label = f'{a["assessment_id"]} · {a["scenario_name"]} · {a["currency"]} · {a["conclusion_label"]}'
                opts.append(f'<option value="{_e(a["assessment_id"])}">{_e(label)}</option>')
            assess_input = (
                f'<select name="assessment_id" required>{"".join(opts)}</select>'
                if opts
                else '<input name="assessment_id" placeholder="填入 W3 assessment_id（须完成精算）" required>'
            )
            parts.append(
                f'<form method="post" action="{base_url}/opportunities/{_enc(opportunity_key)}/implementation/start">'
                f'<input type="hidden" name="data_class" value="{_e(data_class)}">'
                f'<input type="hidden" name="scout_id" value="{_e(scout_id)}">'
                f'<input type="hidden" name="version_id" value="{_e(version_id)}">'
                "<h3>人工启动实施（冻结所选 W3 估算基准）</h3>"
                '<div class="form-grid">'
                f'<div class="form-field"><label>负责人</label><input name="owner"{owner_attr} required></div>'
                f'<div class="form-field"><label>计划交付日</label><input name="planned_delivery_date" type="date" min="{today}" required></div>'
                f'<div class="form-field"><label>采用 W3 估算引用</label>{assess_input}</div>'
                '<div class="form-field"><label>记录人</label><input name="recorded_by" required></div>'
                "</div>"
                '<div class="form-field"><label>双方确认的实施范围</label>'
                '<input name="confirmed_scope" placeholder="填写与买家/博主双方确认的交付范围" required></div>'
                f"{custom_field_inputs('implementation')}"
                '<p><button class="btn" type="submit">启动实施并冻结基准估算</button></p>'
                "</form>"
            )
        parts.append("</section>")
        return "".join(parts)

    ref = handover["assessment_ref"]
    sm = ref.get("summary_metrics") or {}
    parts.append('<dl class="kv">')
    parts.append(f'<dt>商机标识</dt><dd class="mono">{_e(handover["opportunity_key"])}</dd>')
    parts.append(f'<dt>数据性质</dt><dd>{_badge(webfollow.DATA_CLASS_LABELS.get(handover["data_class"], handover["data_class"]), "warn" if handover["data_class"] == "simulated" else "ok")}</dd>')
    parts.append(f'<dt>实施负责人 / 范围</dt><dd>{_e(handover["owner"])} · {_e(handover["confirmed_scope"])}</dd>')
    parts.append(f'<dt>计划交付日</dt><dd>{_e(handover["planned_delivery_date"])}</dd>')
    parts.append(f'<dt>实施进入条件快照</dt><dd>{_e(handover["implementation_entry_condition"])}</dd>')
    parts.append(
        f'<dt>冻结 W3 估算基准</dt><dd class="mono">{_e(ref["assessment_id"])}'
        f' · 指纹 {_e(ref["snapshot_sha256"][:16])}… · {_e(ref["model_id"])}'
        f' · {_e(ref["currency"])} · {_e(ref["period"])}'
        f' · 基准净收益 {_e(_fmt_num(sm.get("net_mid"), ref["currency"]))}</dd>'
    )
    if handover.get("actual_delivery_date"):
        parts.append(
            f'<dt>交付与验收</dt><dd>实际交付日 {_e(handover["actual_delivery_date"])}'
            f' · 交付物：{_e(handover["deliverables"])}'
            f' · 验收结果：{_e(handover["acceptance_result"])}'
            f' · 验收凭据：<code>{_e(handover["acceptance_evidence_ref"])}</code></dd>'
        )
    if handover.get("maintenance_owner"):
        parts.append(
            f'<dt>维护跟进</dt><dd>责任人：{_e(handover["maintenance_owner"])}'
            f' · 下次跟进：{_e(handover.get("next_followup_at") or "未指定")}'
            f' · 备注：{_e(handover.get("service_note") or "—")}</dd>'
        )
    parts.append("</dl>")

    # 交接事件时间线（只追加、可审计）：每个阶段的提交、拒收理由与凭据、整改轮次、自定义字段填写值
    parts.append(_render_handover_timeline(handover.get("events") or []))

    if stage == "implementation":
        parts.append(
            f'<form method="post" action="{base_url}/opportunities/{_enc(opportunity_key)}/delivery/record">'
            f'<input type="hidden" name="data_class" value="{_e(data_class)}">'
            "<h3>记录交付与验收凭据</h3>"
            '<div class="form-grid">'
            '<div class="form-field"><label>交付物说明</label><input name="deliverables" required></div>'
            f'<div class="form-field"><label>实际交付日</label><input name="actual_delivery_date" type="date" required></div>'
            '<div class="form-field"><label>验收结果</label><select name="acceptance_result">'
            '<option value="accepted">验收通过（accepted）</option>'
            '<option value="accepted_with_notes">附条件通过（accepted_with_notes）</option>'
            '<option value="rejected">验收未通过（rejected）</option>'
            "</select></div>"
            '<div class="form-field"><label>验收凭据引用</label><input name="acceptance_evidence_ref" placeholder="填写可核对的验收凭据位置（签收单、验收邮件归档号等）" required></div>'
            '<div class="form-field"><label>记录人</label><input name="recorded_by" required></div>'
            "</div>"
            f"{custom_field_inputs('delivery')}"
            '<p><button class="btn" type="submit">确认交付验收</button></p>'
            "</form>"
        )
    if stage == "delivered" and handover.get("acceptance_result") in ("rejected", "accepted_with_notes"):
        acc_badge = _badge("验收未通过 · 需整改", "bad") if handover["acceptance_result"] == "rejected" else _badge("附条件通过 · 可整改", "warn")
        parts.append(
            f'<div class="notice-banner notice-bad">交付验收结果：{acc_badge}'
            f'（第 {int(handover.get("rework_round") or 0) + 1} 轮交付）· 验收凭据 <code>{_e(handover["acceptance_evidence_ref"])}</code>'
            f'{" · 备注：" + _e(handover["acceptance_note"]) if handover.get("acceptance_note") else ""}</div>'
        )
        parts.append(
            f'<form method="post" action="{base_url}/opportunities/{_enc(opportunity_key)}/rework/start">'
            f'<input type="hidden" name="data_class" value="{_e(data_class)}">'
            "<h3>拒收后整改：记录原因与整改计划，回到实施</h3>"
            '<div class="form-grid">'
            '<div class="form-field"><label>拒收 / 整改原因</label><input name="reason" required></div>'
            '<div class="form-field"><label>整改计划</label><input name="corrective_plan" placeholder="更换包装、补发短缺数量等"></div>'
            '<div class="form-field"><label>记录人</label><input name="recorded_by" required></div>'
            "</div>"
            '<p><button class="btn" type="submit">启动整改（回到实施，再次交付后重新验收）</button></p>'
            "</form>"
        )
    if stage == "delivered" and handover.get("acceptance_result") != "rejected":
        parts.append(
            f'<form method="post" action="{base_url}/opportunities/{_enc(opportunity_key)}/maintenance/enter">'
            f'<input type="hidden" name="data_class" value="{_e(data_class)}">'
            "<h3>进入维护与复购跟进</h3>"
            '<div class="form-grid">'
            '<div class="form-field"><label>维护责任人</label><input name="maintenance_owner" required></div>'
            f'<div class="form-field"><label>下次跟进时间（UTC ISO，选填）</label><input name="next_followup_at" type="datetime-local" min="{today}T00:00"></div>'
            '<div class="form-field"><label>记录人</label><input name="recorded_by" required></div>'
            '<div class="form-field"><label>复购 / 服务备注（选填）</label><input name="service_note"></div>'
            "</div>"
            f"{custom_field_inputs('maintenance')}"
            '<p><button class="btn" type="submit">进入维护阶段</button></p>'
            "</form>"
        )

    if stage in ("delivered", "maintenance", "closed"):
        history = actuals_history or []
        if history:
            parts.append(_render_actuals_history(opportunity_key, data_class, history, comparison))

        if comparison is not None:
            cur = comparison["currency"]
            parts.append("<h3>W5.2 实际收益 vs 实施时采用估算（同币种同周期逐项对比）</h3>")
            ok_badge = _badge("基准指纹完好（未受后续情景影响）", "ok") if comparison["baseline_integrity_ok"] else _badge("基准指纹异常", "bad")
            recon_badge = _badge("逐项勾稽一致", "ok") if comparison["reconciliation_ok"] else _badge("勾稽异常", "bad")
            parts.append(
                f'<p class="sub">币种：<strong>{_e(cur)}</strong> · 周期：<strong>{_e(comparison["period"])}</strong>'
                f' · {ok_badge} · {recon_badge}</p>'
            )
            q_rows = []
            for q in comparison["quantity_variances"]:
                q_rows.append(
                    f'<tr><td>{_e(q["label"])}</td><td>{q["estimated"]}</td><td>{q["actual"]}</td>'
                    f'<td>{_e(_fmt_delta(q["delta"]))}</td></tr>'
                )
            if q_rows:
                parts.append(
                    "<table><thead><tr><th>数量口径</th><th>实施时估算</th><th>交付实际</th><th>差额</th></tr></thead>"
                    f'<tbody>{"".join(q_rows)}</tbody></table>'
                )
            l_rows = []
            for line in comparison["line_items"]:
                l_rows.append(
                    f'<tr><td>{_e(line["label"])}</td><td>{_e(_fmt_num(line["estimated"], cur))}</td>'
                    f'<td>{_e(_fmt_num(line["actual"], cur))}</td>'
                    f'<td>{_e(_fmt_delta(line["delta"], cur))}</td>'
                    f'<td>{_e(_fmt_delta(line["profit_impact"], cur))}</td></tr>'
                )
            parts.append(
                "<table><thead><tr><th>收支项目</th><th>实施时估算</th><th>交付实际</th><th>项目差额</th><th>对净收益影响</th></tr></thead>"
                f'<tbody>{"".join(l_rows)}</tbody></table>'
            )
            labor = comparison["labor_variance"]
            parts.append(
                f'<p class="sub">人工分解：工时 {labor["estimated_hours"]}h → {labor["actual_hours"]}h'
                f'（差额 {_e(_fmt_delta(labor["hours_delta"]))}h），'
                f'时薪 {_e(_fmt_num(labor["estimated_rate"], cur))} → {_e(_fmt_num(labor["actual_rate"], cur))}，'
                f'净收益：{_e(_fmt_num(comparison["summary"]["estimated_net"], cur))} → '
                f'{_e(_fmt_num(comparison["summary"]["actual_net"], cur))}'
                f'（总差额 {_e(_fmt_delta(comparison["summary"]["net_delta"], cur))}）</p>'
            )
            # 差额可解释：量效 / 率效 / 固定与税费 → 净收益差额，剩余为未分配
            exp = comparison.get("explanation")
            if exp:
                exp_badge = _badge("差额已全部解释", "ok") if exp["fully_explained"] else _badge("存在未分配残差", "warn")
                parts.append(f"<h3>差额归因（为什么实际与估算不同） {exp_badge}</h3>")
                a_rows = []
                for a in exp["items"]:
                    a_rows.append(
                        f'<tr><td>{_e(a["label"])}</td>'
                        f'<td>{_e(_fmt_delta(a["volume_effect"], cur))}</td>'
                        f'<td>{_e(_fmt_delta(a["rate_effect"], cur))}</td>'
                        f'<td>{_e(_fmt_delta(a["total"], cur))}</td></tr>'
                    )
                a_rows.append(
                    f'<tr><td>固定与税费项（打样/设计/其他/税费整体）</td><td>—</td><td>—</td>'
                    f'<td>{_e(_fmt_delta(exp["fixed_and_tax_delta"], cur))}</td></tr>'
                )
                a_rows.append(
                    f'<tr><td>未分配残差</td><td>—</td><td>—</td><td>{_e(_fmt_delta(exp["residual"], cur))}</td></tr>'
                )
                parts.append(
                    "<table><thead><tr><th>项目</th><th>量效（Δ数量 × 估算单价）</th>"
                    "<th>率效（实际数量 × Δ单价）</th><th>对净收益影响</th></tr></thead>"
                    f'<tbody>{"".join(a_rows)}</tbody></table>'
                    f'<p class="sub">合计：量效 {_e(_fmt_delta(exp["volume_effect"], cur))} · 率效 {_e(_fmt_delta(exp["rate_effect"], cur))}'
                    f' · 固定与税费 {_e(_fmt_delta(exp["fixed_and_tax_delta"], cur))} · 残差 {_e(_fmt_delta(exp["residual"], cur))}'
                    f' · 解释比例 {exp["explained_ratio"] * 100:.1f}%</p>'
                )
        else:
            parts.append('<p class="sub">尚未录入交付后实际收支与工时。</p>')

        # 录入实际收益表单
        is_creator_model = ref["model_id"].startswith("creator_product")
        bd = ref.get("cost_breakdown") or {}
        has_restock = is_creator_model and isinstance(bd.get("restock"), dict)
        # 首批 / 补货两套口径分别录入（补货不含一次性设计与打样）；采购只有整批口径
        qty_by_scope = {
            "primary": (
                [("qty.delivered", "实际交付数量"), ("qty.production_quantity", "实际生产数量")]
                if is_creator_model
                else [
                    ("qty.buyer_quantity", "实际买家数量"),
                    ("qty.sellable", "实际可售/交付数量"),
                    ("qty.purchase_quantity", "实际采购数量"),
                    ("qty.leftover_not_counted", "未售余量（不计收入）"),
                ]
            ),
            "restock": [("qty.quantity", "实际补货数量")],
        }
        cost_by_scope = {
            "primary": (
                [
                    ("item.production_cost", "实际生产成本"), ("item.fulfillment_cost", "实际履约/运费成本"),
                    ("item.tax_cost", "实际税费"), ("item.design_cost", "实际一次性设计费"),
                    ("item.sampling_cost", "实际一次性打样费"), ("item.labor_cost", "实际人工成本"),
                    ("item.other_fixed_cost", "实际其他固定费用"),
                ]
                if is_creator_model
                else [
                    ("item.purchase_cost", "实际采购成本"), ("item.freight_cost", "实际运费成本"),
                    ("item.packaging_cost", "实际包装成本"), ("item.tax_cost", "实际税费"),
                    ("item.sampling_cost", "实际打样成本"), ("item.labor_cost", "实际人工成本"),
                    ("item.other_fixed_cost", "实际其他固定费用"),
                ]
            ),
            "restock": [
                ("item.production_cost", "实际补货生产成本"), ("item.fulfillment_cost", "实际补货履约/运费成本"),
                ("item.tax_cost", "实际补货税费"), ("item.labor_cost", "实际补货人工成本"),
            ],
        }
        for scope in (["primary", "restock"] if has_restock else ["primary"]):
            scope_label = "首批" if (is_creator_model and scope == "primary") else ("补货" if scope == "restock" else "整批")
            field_inputs = []
            for fname, flabel in qty_by_scope[scope] + cost_by_scope[scope]:
                field_inputs.append(
                    f'<div class="form-field"><label>{_e(flabel)}</label>'
                    f'<input name="{fname}" type="number" step="any" required></div>'
                )
            parts.append(
                f'<form method="post" action="{base_url}/opportunities/{_enc(opportunity_key)}/actuals/record">'
                f'<input type="hidden" name="data_class" value="{_e(data_class)}">'
                f'<input type="hidden" name="scope" value="{scope}">'
                f'<input type="hidden" name="currency" value="{_e(ref["currency"])}">'
                f'<input type="hidden" name="period" value="{_e(ref["period"])}">'
                f'<h3>录入{scope_label}实际收益与成本（必须与估算同币种 {_e(ref["currency"])} / 同周期）</h3>'
                '<div class="form-grid">'
                '<div class="form-field"><label>实际收入</label><input name="revenue" type="number" step="any" required></div>'
                '<div class="form-field"><label>实际人工小时</label><input name="labor_hours" type="number" step="any" required></div>'
                '<div class="form-field"><label>实际人工时薪（选填）</label><input name="labor_hourly_rate" type="number" step="any"></div>'
                '<div class="form-field"><label>实际峰值资金占用（选填）</label><input name="peak_cash" type="number" step="any"></div>'
                '<div class="form-field"><label>凭据引用</label><input name="evidence_ref" required></div>'
                '<div class="form-field"><label>记录人</label><input name="recorded_by" required></div>'
                f'{"".join(field_inputs)}'
                "</div>"
                '<p><button class="btn" type="submit">保存实际收益并复盘差额</button></p>'
                "</form>"
            )

    parts.append("</section>")
    return "".join(parts)


# ---------------------------------------------------------------- 路由分发器（主线挂载契约）


def _demand_backlink(db_path, task_id: int) -> str:
    """由单条需求转入的验证任务：提供回到原需求的链接（模块缺失或无对应需求时为空串）。"""

    try:
        from . import pathb_demand
    except Exception:  # noqa: BLE001 - 可选模块
        return ""
    return pathb_demand.backlink_html(db_path, task_id=task_id)


class FollowRouter:
    """W4/W5 路由处理器：主线 `web.py` 与独立调试服务共用同一实现。"""

    def __init__(
        self,
        follow_store: FollowStore,
        *,
        handover_store=None,
        default_mode: str = "operational",
    ):
        self.follow_store = follow_store
        self.handover_store = handover_store
        self.default_mode = webfollow.normalize_data_class(default_mode)

    def _html(self, status: int, body_html: str) -> tuple[int, str, bytes]:
        return status, "text/html; charset=utf-8", body_html.encode("utf-8")

    def _redirect(self, location: str) -> tuple[int, str, bytes]:
        return 303, "text/plain; charset=ascii", location.encode("ascii")

    @staticmethod
    def _field_values(form: dict[str, list[str]]) -> dict:
        """收集阶段表单里版本自定义交接字段（键形如 field.<字段名>），只取非空值。"""

        out = {}
        for k, vals in (form or {}).items():
            if k.startswith("field.") and vals and vals[0].strip():
                out[k[len("field."):]] = vals[0].strip()
        return out

    def _first(self, mapping: dict[str, list[str]], key: str, default: str = "") -> str:
        vals = mapping.get(key)
        if not vals:
            return default
        return vals[0]

    def dispatch(
        self,
        method: str,
        raw_path: str,
        *,
        query: dict[str, list[str]] | None = None,
        form: dict[str, list[str]] | None = None,
    ) -> tuple[int, str, bytes] | None:
        """命中 W4/W5 路由返回 (status, content_type, body)，未命中返回 None 交回主线。"""

        split = urlsplit(raw_path)
        path = split.path
        q = query if query is not None else parse_qs(split.query, keep_blank_values=True)
        f = form if form is not None else {}

        if method == "GET" and path in ("/", "/overview"):
            return self._get_overview(q)

        m = re.fullmatch(r"/overview/drilldown/([a-z_]+)", path)
        if method == "GET" and m:
            return self._get_drilldown(m.group(1), q)

        if method == "GET" and path == "/review":
            return self._get_review_hub(q)

        if method == "GET" and path == "/review/a6":
            return self._get_review_a6(q)

        m = re.fullmatch(r"/review/frozen/([A-Za-z0-9._-]+)", path)
        if method == "GET" and m:
            return self._get_review_frozen(m.group(1))

        if path == "/review/workbench":
            if method == "GET":
                return self._get_review_hub(q)
            if method == "POST":
                return self._post_review_workbench(f)

        m = re.fullmatch(r"/runs/([^/]+)/items/([^/]+)/follow", path)
        if method == "GET" and m:
            return self._get_run_item_follow(unquote(m.group(1)), unquote(m.group(2)), q)

        m = re.fullmatch(r"/runs/([^/]+)/items/([^/]+)/validation/open", path)
        if method == "POST" and m:
            return self._post_open_validation(unquote(m.group(1)), unquote(m.group(2)), f)

        m = re.fullmatch(r"/validation/tasks/(\d+)", path)
        if method == "GET" and m:
            return self._get_task_detail(int(m.group(1)), q)

        m = re.fullmatch(r"/validation/tasks/(\d+)/events", path)
        if method == "POST" and m:
            return self._post_record_event(int(m.group(1)), f)

        m = re.fullmatch(r"/validation/tasks/(\d+)/demo/([^/]+)", path)
        if method == "GET" and m:
            return self._get_demo_view(int(m.group(1)), unquote(m.group(2)))

        m = re.fullmatch(r"/opportunities/([^/]+)/followup", path)
        if method == "GET" and m:
            return self._get_opportunity_followup(unquote(m.group(1)), q)

        m = re.fullmatch(r"/opportunities/([^/]+)/implementation/start", path)
        if method == "POST" and m:
            return self._post_w5_start_impl(unquote(m.group(1)), f)

        m = re.fullmatch(r"/opportunities/([^/]+)/delivery/record", path)
        if method == "POST" and m:
            return self._post_w5_record_delivery(unquote(m.group(1)), f)

        m = re.fullmatch(r"/opportunities/([^/]+)/rework/start", path)
        if method == "POST" and m:
            return self._post_w5_start_rework(unquote(m.group(1)), f)

        m = re.fullmatch(r"/opportunities/([^/]+)/maintenance/enter", path)
        if method == "POST" and m:
            return self._post_w5_enter_maintenance(unquote(m.group(1)), f)

        m = re.fullmatch(r"/opportunities/([^/]+)/actuals/record", path)
        if method == "POST" and m:
            return self._post_w5_record_actuals(unquote(m.group(1)), f)

        return None

    # ---- W4.2 首页与下钻

    def _get_overview(self, q: dict[str, list[str]]) -> tuple[int, str, bytes]:
        mode = self._first(q, "mode", self.default_mode)
        wd_raw = self._first(q, "window_days", str(webfollow.DEFAULT_WINDOW_DAYS))
        as_of = self._first(q, "as_of", "") or None
        try:
            wd = int(wd_raw)
            ov = self.follow_store.overview_metrics(data_class=mode, as_of=as_of, window_days=wd)
        except (ValueError, FollowError) as exc:
            body = _flash_html(None, str(exc)) + '<p><a href="/overview">返回默认总览</a></p>'
            return self._html(400, _page_shell("首页指标", body, active_tab="overview"))

        dc = ov["data_class"]
        pills = []
        for m_val, m_label in (("operational", "运营数据"), ("simulated", "演示 / 模拟数据")):
            cls = "pill is-active" if dc == m_val else "pill"
            pills.append(f'<a class="{cls}" href="/overview?mode={m_val}&window_days={wd}">{_e(m_label)}</a>')
        for days in (7, 30, 90):
            cls = "pill is-active" if wd == days else "pill"
            pills.append(f'<a class="{cls}" href="/overview?mode={dc}&window_days={days}">近 {days} 天</a>')

        panel = render_overview_panel(ov)
        # 展示该模式下的工作台运行商机入口（如有）
        runs_card = self._render_recent_runs_card(dc)
        body = (
            '<div class="page-head"><h1>探测流程 · 五项核心指标</h1></div>'
            f'<div class="pill-nav">{"".join(pills)}</div>'
            f"{panel}"
            '<div class="card"><div class="card-head"><h2>口径说明（首页累计 vs 批次冻结）</h2></div>'
            "<ul>"
            "<li>首页「有效商机」与「通过验证」反映截至统计时点的累计进展，<strong>不依赖观察期或报价时限成熟</strong>；超期推进体现在首页并带超期标注。</li>"
            "<li>「买家需求确认率」与「限时有效报价率」在<a href=\"/review\">批次复盘</a>中严格按冻结观察期、报价时限与截止时间复算，超期推进单列。</li>"
            "<li>演示/模拟数据与运营数据严格隔离，切换视角即可分别核对。</li>"
            "</ul></div>"
            f"{runs_card}"
        )
        return self._html(
            200,
            _page_shell(
                "探测流程总览",
                body,
                active_tab="overview",
                mode_label=ov["data_class_label"],
                is_simulated=(dc == "simulated"),
            ),
        )

    def _render_recent_runs_card(self, data_class: str) -> str:
        wb = self.follow_store.workbench
        if wb is None:
            return ""
        runs = [
            r
            for r in wb.list_runs(limit=20)
            if r["status"] == "succeeded" and webfollow.normalize_data_class(r["data_class"]) == data_class
        ]
        if not runs:
            return '<div class="card"><div class="card-head"><h2>近期运行商机入口</h2></div><p class="sub">当前视角暂无已完成的运行记录。</p></div>'
        rows = []
        for r in runs[:10]:
            for it in (r.get("items") or [])[:10]:
                href = f'/runs/{_enc(r["run_id"])}/items/{_enc(it["item_key"])}/follow'
                rows.append(
                    "<tr>"
                    f'<td class="mono">{_e(r["run_id"])}</td>'
                    f'<td>{_e(r["version_tag"])}</td>'
                    f'<td>{_e(it["title"])}</td>'
                    f'<td>{_e(it.get("buyer") or "—")}</td>'
                    f'<td>{_badge(it.get("final_outcome") or "—", "ok" if it.get("final_outcome") == "pass" else "warn")}</td>'
                    f'<td><a href="{href}">打开验证 / 跟进</a></td>'
                    "</tr>"
                )
        return (
            '<div class="card"><div class="card-head"><h2>近期运行商机入口</h2></div>'
            "<table><thead><tr><th>运行</th><th>配置版本</th><th>商机标题</th><th>买家 / 博主</th><th>初筛</th><th>操作</th></tr></thead>"
            f'<tbody>{"".join(rows)}</tbody></table></div>'
        )

    def _get_drilldown(self, metric: str, q: dict[str, list[str]]) -> tuple[int, str, bytes]:
        if metric not in webfollow.METRIC_KEYS:
            return self._html(404, _page_shell("指标不存在", '<p>未知指标项。</p><p><a href="/overview">返回总览</a></p>'))
        mode = self._first(q, "mode", self.default_mode)
        wd_raw = self._first(q, "window_days", str(webfollow.DEFAULT_WINDOW_DAYS))
        as_of = self._first(q, "as_of", "") or None
        try:
            wd = int(wd_raw)
            ov = self.follow_store.overview_metrics(data_class=mode, as_of=as_of, window_days=wd)
        except (ValueError, FollowError) as exc:
            return self._html(400, _page_shell("下钻参数错误", _flash_html(None, str(exc))))

        rows_data = ov["drilldown"][metric]
        label = webfollow.METRIC_LABELS[metric]
        dc = ov["data_class"]
        table_html = ""
        if metric in ("total_scouts", "active_scouts"):
            tr = []
            for sc in rows_data:
                runs_txt = ", ".join(r["run_id"] for r in sc.get("succeeded_runs_in_window") or []) or "—"
                tr.append(
                    "<tr>"
                    f'<td class="mono">{_e(sc["scout_id"])}</td>'
                    f'<td>{_e(sc["name"])}</td>'
                    f'<td>{_e(sc["path_type"])}</td>'
                    f'<td>{_e(sc["status"])}</td>'
                    f'<td>{_e(sc.get("latest_version_tag") or "—")}</td>'
                    f'<td class="mono">{_e(runs_txt)}</td>'
                    "</tr>"
                )
            table_html = (
                "<table><thead><tr><th>Scout ID</th><th>名称</th><th>路径</th><th>状态</th><th>最新版本</th><th>窗口内成功运行</th></tr></thead>"
                f'<tbody>{"".join(tr) or "<tr><td colspan=6>暂无记录</td></tr>"}</tbody></table>'
            )
        else:
            tr = []
            for item in rows_data:
                scouts_txt = "、".join(item["scout_names"].values())
                ev_txt = "—"
                if metric == "effective" and item.get("confirmation"):
                    c = item["confirmation"]
                    ev_txt = f'确认 {c["event_id"]}（{c["organization"]} · {c["evidence_ref"]}）'
                elif metric == "validated" and item.get("validation"):
                    v = item["validation"]
                    tag = " [超期推进]" if v["late_advance"] else " [按时]"
                    ev_txt = f'报价 {v["quote_event_id"]} → 推进 {v["advance_event_id"]}{tag}'
                if str(item["primary_run_id"]).startswith("legacy:"):
                    bid = str(item["primary_run_id"]).split("legacy:", 1)[1]
                    href = f'/review/frozen/{_enc(bid)}'
                else:
                    href = f'/runs/{_enc(item["primary_run_id"])}/items/{_enc(item["primary_item_key"])}/follow'
                tr.append(
                    "<tr>"
                    f'<td class="mono">{_e(item["opportunity_key"])}</td>'
                    f'<td>{_e(item["title"])}</td>'
                    f'<td>{_e(item["buyer"])}</td>'
                    f'<td>{_e(item["first_pooled_at"])}</td>'
                    f'<td>{_e(scouts_txt)}（{len(item["scout_ids"])} 个 Scout / {item["discovery_count"]} 次命中）</td>'
                    f'<td>{_e(item["validation_state_label"])}</td>'
                    f'<td>{_e(ev_txt)}</td>'
                    f'<td><a href="{href}">详情</a></td>'
                    "</tr>"
                )
            table_html = (
                "<table><thead><tr><th>商机键</th><th>标题</th><th>买家/博主</th><th>首次入池</th>"
                "<th>发现来源（已去重）</th><th>验证状态</th><th>关键证据</th><th>入口</th></tr></thead>"
                f'<tbody>{"".join(tr) or "<tr><td colspan=8>暂无记录</td></tr>"}</tbody></table>'
            )

        body = (
            f'<div class="page-head"><div class="crumbs"><a href="/overview?mode={dc}&window_days={wd}">← 返回指标总览</a></div>'
            f'<h1>{_e(label)} · 明细（共 {len(rows_data)} 条）</h1></div>'
            f'<div class="card"><p class="sub">{_e(webfollow.METRIC_DESCRIPTIONS[metric])}</p>{table_html}</div>'
        )
        return self._html(
            200,
            _page_shell(
                f"{label} 下钻",
                body,
                active_tab="overview",
                mode_label=ov["data_class_label"],
                is_simulated=(dc == "simulated"),
            ),
        )

    # ---- W4.2 批次复盘与 A6

    def _get_review_hub(self, q: dict[str, list[str]], *, extra_html: str = "") -> tuple[int, str, bytes]:
        frozen = self.follow_store.list_frozen_batches()
        # 复算表单默认时间窗以当前时刻推算（近 30 天），可人工改写；不写死任何日期
        now_ts = webfollow.utc_now()
        win_from = webfollow.ocds.format_utc(webfollow._parse_utc(now_ts) - webfollow.timedelta(days=30))
        frozen_rows = []
        for b in frozen:
            frozen_rows.append(
                "<tr>"
                f'<td><a href="/review/frozen/{_enc(b["batch_id"])}">{_e(b["batch_id"])}</a></td>'
                f'<td>{_e(b["title"])} · {_e(b["member"])}</td>'
                f'<td>{b["leads"]}</td>'
                f'<td>{_e(_fmt_rate(b["confirmation"]))}</td>'
                f'<td>{_e(_fmt_rate(b["quote"]))}</td>'
                f'<td>{_badge("复算一致" if b["difference"] is None else b["difference"], "ok" if b["difference"] is None else "bad")}</td>'
                "</tr>"
            )
        frozen_card = (
            '<div class="card"><div class="card-head"><h2>W1 冻结历史批次（只读复算）</h2></div>'
            "<table><thead><tr><th>批次</th><th>说明</th><th>冻结线索</th><th>买家确认率</th><th>限时有效报价率</th><th>快照核对</th></tr></thead>"
            f'<tbody>{"".join(frozen_rows) or "<tr><td colspan=6>未绑定 W1 冻结批次目录</td></tr>"}</tbody></table></div>'
        )
        a6_card = (
            '<div class="card"><div class="card-head"><h2>A6 合成验收样例与超期口径对照</h2>'
            f'{_badge("simulated · 隔离运算", "warn")}</div>'
            "<p>按 V1-ACCEPTANCE.md 合成 100 条去重成熟线索（10 联系、5 确认、2 按时有效报价+推进、1 仅报价、1 超期推进、1 无报价），"
            "同屏对比首页累计口径与批次冻结成熟期口径，并核对跨 Scout 去重、重复报价、仅供应商报价与零分母。</p>"
            '<p><a class="btn" href="/review/a6">打开 A6 合成样例复算报告</a></p></div>'
        )
        wb_form = (
            '<div class="card"><div class="card-head"><h2>工作台批次复算（按冻结观察期与报价时限）</h2></div>'
            '<form method="post" action="/review/workbench">'
            '<div class="form-grid">'
            '<div class="form-field"><label>数据性质</label><select name="data_class">'
            '<option value="operational">运营数据（operational）</option>'
            '<option value="simulated">演示 / 模拟（simulated）</option></select></div>'
            '<div class="form-field"><label>商机路径</label><select name="path_type">'
            '<option value="procurement">采购（A）</option>'
            '<option value="creator">博主定制（B）</option></select></div>'
            '<div class="form-field"><label>观察期（小时）</label><input name="observation_hours" type="number" value="336" required></div>'
            '<div class="form-field"><label>报价时限（小时）</label><input name="quote_hours" type="number" value="72" required></div>'
            f'<div class="form-field"><label>入池起（UTC ISO）</label><input name="pooled_from" value="{_e(win_from)}" required></div>'
            f'<div class="form-field"><label>入池止（UTC ISO）</label><input name="pooled_to" value="{_e(now_ts)}" required></div>'
            f'<div class="form-field"><label>统计截止（UTC ISO）</label><input name="cutoff" value="{_e(now_ts)}" required></div>'
            "</div>"
            '<p><button class="btn" type="submit">执行批次指标复算</button></p>'
            "</form></div>"
        )
        body = (
            '<div class="page-head"><h1>批次复盘 · 核心指标核对</h1></div>'
            f"{extra_html}{a6_card}{frozen_card}{wb_form}"
        )
        return self._html(200, _page_shell("批次复盘", body, active_tab="review", mode_label="批次冻结复盘（只读复用 metrics.py）"))

    def _get_review_a6(self, q: dict[str, list[str]]) -> tuple[int, str, bytes]:
        data = self.follow_store.batch_review_a6_synthetic()
        br = data["batch_report"]
        zr = data["zero_denominator_report"]
        ov = data["overview_comparison"]
        cs = data["contrast_summary"]
        buckets = br["quote"]["buckets"]

        body = (
            '<div class="page-head"><div class="crumbs"><a href="/review">← 返回批次复盘</a></div>'
            f'<h1>A6 合成验收样例复算 {_badge("模拟数据 · 与运营库隔离", "warn")}</h1></div>'
            '<div class="card"><div class="card-head"><h2>一、批次冻结指标（沿用观察期 336h + 报价时限 72h）</h2></div>'
            '<div class="kpi-grid">'
            f'<div class="kpi-card"><div class="kpi-label">买家需求确认率</div><div class="kpi-value">{_e(_fmt_rate(br["confirmation"]))}</div>'
            '<div class="kpi-desc">观察期已满 100 条去重线索中取得明确确认 5 条</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">已联系线索确认率</div><div class="kpi-value">{_e(_fmt_rate(br["contacted_confirmation"]))}</div>'
            '<div class="kpi-desc">已联系 10 条中取得确认 5 条</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">限时有效报价率</div><div class="kpi-value">{_e(_fmt_rate(br["quote"]))}</div>'
            f'<div class="kpi-desc">按时成功 {buckets["success"]} · 仅报价 {buckets["only_quote"]} · 超期推进 {buckets["late_advance"]} · 无报价 {buckets["no_quote"]}</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">超期推进（单列）</div><div class="kpi-value">{buckets["late_advance"]}</div>'
            '<div class="kpi-desc">不计入限时有效报价率分子，单独列出</div></div>'
            "</div></div>"
            '<div class="card"><div class="card-head"><h2>二、同一数据集：首页累计口径 vs 批次冻结口径对照</h2></div>'
            "<table><thead><tr><th>维度</th><th>首页累计面板（不依赖成熟期）</th><th>批次冻结复盘（沿用成熟期与时限）</th><th>差异原因</th></tr></thead><tbody>"
            f'<tr><td>发现商机 / 分母线索</td><td>{cs["overview_discovered"]}</td><td>{br["counts"]["matured"]}（总 {br["counts"]["leads"]}）</td><td>跨 Scout 命中同一需求（{cs["cross_scout_dedup_lead"]}）均去重为 1 条</td></tr>'
            f'<tr><td>有效商机 / 确认率</td><td>{cs["overview_effective"]}</td><td>{_e(_fmt_rate(br["confirmation"]))}</td><td>仅供应商报价的 {cs["supplier_only_quote_lead"]} 不计有效、不计确认</td></tr>'
            f'<tr><td>通过验证 / 限时报价率</td><td><strong>{cs["overview_validated"]}</strong>（含超期推进 {cs["overview_late_advance"]} 条）</td>'
            f'<td><strong>{_e(_fmt_rate(br["quote"]))}</strong>（超期推进单列 {cs["batch_late_advance"]} 条）</td>'
            "<td>买家超期推进体现在首页累计进展，批次指标严格按 72h 报价时限单列超期</td></tr>"
            f'<tr><td>未到期 / 零分母样例</td><td>累计发现仍可见</td><td>确认率 {_e(_fmt_rate(zr["confirmation"]))} · 报价率 {_e(_fmt_rate(zr["quote"]))}</td>'
            "<td>观察期未满时分母为 0，明确展示「0/0（暂无数据）」</td></tr>"
            "</tbody></table></div>"
            '<div class="card"><div class="card-head"><h2>三、边缘场景核对</h2></div><ul>'
            f'<li>跨 Scout 去重：<code>{cs["cross_scout_dedup_lead"]}</code> 同时命中 2 个 Scout，首页与批次均计 1 条。</li>'
            f'<li>重复报价不重计：<code>{cs["duplicate_quote_lead"]}</code> 录入 2 条有效报价，分子仅计 1 条。</li>'
            f'<li>仅供应商报价未确认：<code>{cs["supplier_only_quote_lead"]}</code> 仅获供应商报价，不计入有效商机或已联系分母。</li>'
            f'<li>失败运行 Scout 不计活跃：共 {ov["stats"]["total_scouts"]} 个 Scout，活跃仅 {ov["stats"]["active_scouts"]} 个。</li>'
            "</ul></div>"
        )
        return self._html(
            200,
            _page_shell("A6 合成样例复算", body, active_tab="review", mode_label=data["data_class_label"], is_simulated=True),
        )

    def _get_review_frozen(self, batch_id: str) -> tuple[int, str, bytes]:
        try:
            data = self.follow_store.batch_review_frozen(batch_id)
        except FollowError as exc:
            return self._html(404, _page_shell("冻结批次不存在", _flash_html(None, str(exc)), active_tab="review"))
        rep = data["report"]
        buckets = rep["quote"]["buckets"]
        lead_rows = []
        for ld in rep.get("leads") or []:
            lead_rows.append(
                "<tr>"
                f'<td class="mono">{_e(ld.get("ocid") or ld["lead_key"])}</td>'
                f'<td>{_e(ld.get("round_id") or "*")} / {_e(ld.get("lot_id") or "*")}</td>'
                f'<td>{_e(ld.get("config_version") or "—")}</td>'
                f'<td>{_e(ld.get("first_pooled_at") or "—")}</td>'
                f'<td>{"已成熟" if ld.get("matured") else "未成熟"}</td>'
                f'<td>{_e(ld.get("reason") or "—")}</td>'
                "</tr>"
            )
        body = (
            '<div class="page-head"><div class="crumbs"><a href="/review">← 返回批次复盘</a></div>'
            f'<h1>冻结批次复核：{_e(data["batch_id"])} · {_e(data["title"])}（{_e(data["member"])}）</h1></div>'
            '<div class="card"><div class="kpi-grid">'
            f'<div class="kpi-card"><div class="kpi-label">冻结线索数</div><div class="kpi-value">{rep["counts"]["leads"]}</div>'
            f'<div class="kpi-desc">已成熟 {rep["counts"]["matured"]} · 未成熟 {rep["counts"]["immatured"]}</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">买家需求确认率</div><div class="kpi-value">{_e(_fmt_rate(rep["confirmation"]))}</div>'
            f'<div class="kpi-desc">已联系确认率：{_e(_fmt_rate(rep["contacted_confirmation"]))}</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">限时有效报价率</div><div class="kpi-value">{_e(_fmt_rate(rep["quote"]))}</div>'
            f'<div class="kpi-desc">超期推进单列：{buckets["late_advance"]}</div></div>'
            "</div>"
            f'<p class="sub">截止时间：{_e(rep["batch"]["cutoff"])} · 观察期：{rep["batch"]["observation_hours"]}h'
            f' · 报价时限：{rep["batch"]["quote_hours"]}h · 快照复算：'
            f'{_badge("一致" if data["snapshot_difference"] is None else data["snapshot_difference"], "ok" if data["snapshot_difference"] is None else "bad")}</p>'
            "</div>"
            '<div class="card"><div class="card-head"><h2>冻结成员明细（只读）</h2></div>'
            "<table><thead><tr><th>OCID / 线索</th><th>轮次 / 标段</th><th>配置版本</th><th>首次入池</th><th>成熟度</th><th>复算依据</th></tr></thead>"
            f'<tbody>{"".join(lead_rows) or "<tr><td colspan=6>无成员</td></tr>"}</tbody></table></div>'
        )
        return self._html(
            200,
            _page_shell(
                f"冻结批次 {batch_id}",
                body,
                active_tab="review",
                mode_label=data["mode_label"],
                is_simulated=(data["data_class"] == "simulated"),
            ),
        )

    def _post_review_workbench(self, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        try:
            path_type = self._first(form, "path_type", "").strip() or None
            run_id_raw = self._first(form, "run_id", "").strip()
            run_ids = [run_id_raw] if run_id_raw else None
            res = self.follow_store.batch_review_workbench(
                data_class=self._first(form, "data_class", "operational"),
                observation_hours=int(self._first(form, "observation_hours", "336")),
                quote_hours=int(self._first(form, "quote_hours", "72")),
                cutoff=self._first(form, "cutoff", ""),
                pooled_from=self._first(form, "pooled_from", ""),
                pooled_to=self._first(form, "pooled_to", ""),
                path_type=path_type,
                run_ids=run_ids,
            )
        except (ValueError, FollowError) as exc:
            return self._get_review_hub({}, extra_html=_flash_html(None, str(exc)))

        rep = res["report"]
        buckets = rep["quote"]["buckets"]
        result_card = (
            '<div class="card"><div class="card-head"><h2>工作台批次复算结果</h2>'
            f'{_badge(webfollow.DATA_CLASS_LABELS[res["data_class"]], "warn" if res["data_class"] == "simulated" else "ok")}</div>'
            f'<p class="sub">纳入运行数：{len(res["selected_run_ids"])} · 批次指纹 <code>{_e(rep["batch"]["sha256"][:16])}…</code></p>'
            '<div class="kpi-grid">'
            f'<div class="kpi-card"><div class="kpi-label">线索数 / 成熟数</div><div class="kpi-value">{rep["counts"]["leads"]} / {rep["counts"]["matured"]}</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">买家需求确认率</div><div class="kpi-value">{_e(_fmt_rate(rep["confirmation"]))}</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">已联系确认率</div><div class="kpi-value">{_e(_fmt_rate(rep["contacted_confirmation"]))}</div></div>'
            f'<div class="kpi-card"><div class="kpi-label">限时有效报价率</div><div class="kpi-value">{_e(_fmt_rate(rep["quote"]))}</div>'
            f'<div class="kpi-desc">超期推进单列：{buckets["late_advance"]}</div></div>'
            "</div></div>"
        )
        return self._get_review_hub({}, extra_html=result_card)

    # ---- W4.1 运行商机与验证任务

    def _get_run_item_follow(self, run_id: str, item_key: str, q: dict[str, list[str]]) -> tuple[int, str, bytes]:
        if self.follow_store.workbench is None:
            return self._html(500, _page_shell("未绑定工作台", _flash_html(None, "未绑定 WorkbenchStore")))
        try:
            bundle = self.follow_store.workbench.get_run_item(run_id, item_key)
            run_row = bundle["run"]
            item = bundle["item"]
            ev_rows = bundle["evidence"]
            version = self.follow_store.workbench.get_version(run_row["version_id"])
            canon = webfollow.canonical_opportunity(
                run_row,
                item,
                merge_groups=self.follow_store.list_merge_groups(),
                evidence_rows=ev_rows,
            )
            val_data = self.follow_store.get_opportunity_validation(
                canon["opportunity_key"],
                data_class=canon["data_class"],
                lead_key=canon["lead_key"],
            )
        except Exception as exc:
            return self._html(404, _page_shell("商机不存在", _flash_html(None, str(exc))))

        val_cfg = (version.get("config") or {}).get("validation") or {}
        w3_latest = self.follow_store.latest_w3_assessment(run_row, item_key, canon)
        canon = dict(canon, needs_assessment=(w3_latest is None))
        if w3_latest is not None:
            w3_res = w3_latest["result"]
            canon = dict(
                canon,
                stage=w3_res.get("stage") or canon.get("stage"),
                w3_summary=(
                    f'W3 估算 {w3_latest["assessment_id"]}（{w3_latest["scenario_name"]}）：'
                    f'门禁 {w3_res["gate"]["status"]} · 粗排 {w3_res["coarse"]["weighted"]:.3f}'
                    f'（阈值 {w3_res["coarse_pass_min"]:g}，{"通过" if w3_res["coarse_pass"] else "未过"}）'
                    f' · 结论 {w3_latest["conclusion_label"]}'
                ),
            )
        val_panel = render_opportunity_validation_panel(
            val_data,
            run_id=run_id,
            item_key=item_key,
            item_meta=canon,
            default_owner=val_cfg.get("default_owner") or "ops-team",
            default_quote_hours=int(val_cfg.get("quote_deadline_hours", 72)),
        )

        handover_panel = ""
        actuals_error = None
        if self.handover_store is not None:
            handover = self.handover_store.get_handover(canon["opportunity_key"], data_class=canon["data_class"])
            comparison, actuals_history, actuals_error = self._actuals_view(
                self.handover_store, canon["opportunity_key"], canon["data_class"], handover, q
            )
            assessments = []
            if self.follow_store.assessment_store is not None:
                assessments = [
                    a
                    for a in self.follow_store.assessment_store.list_assessments(
                        opportunity_key=canon["opportunity_key"],
                        data_class=canon["data_class"],
                    )
                    if (a["result"].get("model") or {}).get("status") == "modelled"
                ]
            handover_panel = render_opportunity_handover_panel(
                opportunity_key=canon["opportunity_key"],
                data_class=canon["data_class"],
                handover=handover,
                comparison=comparison,
                actuals_history=actuals_history,
                assessments=assessments,
                scout_id=run_row["scout_id"],
                version_id=run_row["version_id"],
                has_validated=val_data["has_validated"],
                requirements=self._stage_requirements(self.handover_store, handover, run_row["version_id"]),
                default_owner=(version.get("config") or {}).get("validation", {}).get("default_owner") or "",
            )

        flash = _flash_html(self._first(q, "msg") or None, self._first(q, "err") or None or actuals_error)
        body = (
            f'<div class="page-head"><div class="crumbs"><a href="/overview?mode={canon["data_class"]}">← 返回指标总览</a></div>'
            f'<h1>{_e(canon["title"])}</h1></div>'
            f"{flash}"
            '<div class="card"><div class="card-head"><h2>商机与运行来源</h2></div>'
            '<dl class="kv">'
            f'<dt>规范商机键</dt><dd class="mono">{_e(canon["opportunity_key"])}</dd>'
            f'<dt>运行 / 配置版本</dt><dd class="mono">{_e(run_id)} · {_e(run_row["version_tag"])}</dd>'
            f'<dt>买家 / 博主身份</dt><dd>{_e(canon["buyer_display"])}（核对键：<code>{_e(", ".join(canon["payer_keys"]) or "无")}</code>）</dd>'
            f'<dt>初筛结论</dt><dd>{_e(item.get("final_outcome"))} · {_e(item.get("reason"))}</dd>'
            f'<dt>冻结证据条数</dt><dd>{len(ev_rows)} 条</dd>'
            f'<dt>当前依据的 W3 评估</dt><dd>{_e(canon.get("w3_summary") or "尚无实际 W3 评估（不能开验证任务）")}</dd>'
            "</dl></div>"
            f"{val_panel}{handover_panel}"
        )
        return self._html(
            200,
            _page_shell(
                canon["title"],
                body,
                active_tab="overview",
                mode_label=webfollow.DATA_CLASS_LABELS[canon["data_class"]],
                is_simulated=(canon["data_class"] == "simulated"),
            ),
        )

    def _post_open_validation(self, run_id: str, item_key: str, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        # 缺实际 W3 评估时直接回显引导（与页面一致），不尝试打开
        try:
            probe = self.follow_store.workbench.get_run_item(run_id, item_key) if self.follow_store.workbench else None
        except Exception:
            probe = None
        if probe is not None:
            canon_probe = webfollow.canonical_opportunity(
                probe["run"], probe["item"],
                merge_groups=self.follow_store.list_merge_groups(),
                evidence_rows=probe["evidence"],
            )
            if self.follow_store.latest_w3_assessment(probe["run"], item_key, canon_probe) is None:
                return self._redirect(
                    f"/runs/{_enc(run_id)}/items/{_enc(item_key)}/follow?err="
                    + _enc(self.follow_store._guidance_missing_w3(run_id, item_key))
                )
        try:
            q_hours_raw = self._first(form, "quote_deadline_hours", "")
            q_hours = int(q_hours_raw) if q_hours_raw.strip() else None
            task, created = self.follow_store.open_validation_from_run(
                run_id,
                item_key,
                owner=self._first(form, "owner", ""),
                question=self._first(form, "question", ""),
                due_at=self._first(form, "due_at", ""),
                opened_at=self._first(form, "opened_at", "") or None,
                kind=self._first(form, "kind", "") or None,
                quote_deadline_hours=q_hours,
            )
            msg = f"已新建验证任务 #{task['task_id']}" if created else f"复用已有未关闭任务 #{task['task_id']}（幂等去重）"
            return self._redirect(f"/validation/tasks/{task['task_id']}?msg={_enc(msg)}")
        except (ValueError, FollowError) as exc:
            return self._redirect(f"/runs/{_enc(run_id)}/items/{_enc(item_key)}/follow?err={_enc(str(exc))}")

    def _get_task_detail(self, task_id: int, q: dict[str, list[str]]) -> tuple[int, str, bytes]:
        try:
            detail = self.follow_store.get_task_detail(task_id, reference_at=self._first(q, "at") or None)
        except FollowError as exc:
            return self._html(404, _page_shell("任务不存在", _flash_html(None, str(exc))))

        t = detail["task"]
        d = detail["derived"]
        events = detail["events"]
        demos = detail["demos"]
        flash = _flash_html(self._first(q, "msg") or None, self._first(q, "err") or None)

        quote_rows = []
        for qr in d["quotes"]:
            v_badge = _badge("有效", "ok") if qr["valid"] else _badge("无效：" + "；".join(qr["gaps"]), "bad")
            t_badge = (
                _badge("按时", "ok")
                if qr["on_time"] is True
                else (_badge("晚于报价时限", "warn") if qr["on_time"] is False else _badge("待定", "info"))
            )
            qty_txt = str(qr["quantity"]) if qr["quantity"] is not None else (
                f"{qr['quantity_range'][0]:g}–{qr['quantity_range'][1]:g}" if qr["quantity_range"] else "—"
            )
            quote_rows.append(
                "<tr>"
                f'<td class="mono">{_e(qr["event_id"])}</td>'
                f'<td>{_e(qr["supplier"])}</td>'
                f'<td>{_e(qr["spec"])}</td>'
                f'<td>{_e(qty_txt)}</td>'
                f'<td>{_e(qr["unit_price"])} {_e(qr["currency"] or "")}</td>'
                f'<td>{_e(qr["delivery_terms"] or "—")}</td>'
                f'<td>{v_badge} {t_badge}</td>'
                "</tr>"
            )

        demo_rows = []
        for dm in demos:
            st = _badge("指纹校验通过 · 可查看", "ok") if dm["openable"] else _badge(dm["problem"] or "不可用", "bad")
            demo_rows.append(
                "<tr>"
                f'<td class="mono">{_e(dm["event_id"])}</td>'
                f'<td>{_e(dm["title"])}</td>'
                f'<td class="mono">{_e((dm.get("file_sha256") or "")[:16])}…</td>'
                f"<td>{st}</td>"
                f'<td><a href="/validation/tasks/{task_id}/demo/{_enc(dm["event_id"])}">查看 Demo 内容</a></td>'
                "</tr>"
            )

        ev_rows = []
        for ev in events:
            ev_rows.append(
                "<tr>"
                f'<td class="mono">{_e(ev["event_id"])}</td>'
                f'<td>{_e(validation.TYPE_LABELS.get(ev["type"], ev["type"]))}</td>'
                f'<td>{_e(ev["at"])}</td>'
                f'<td>{_e(ev["by"])}（{_e(validation.ROLE_LABELS.get(ev["role"], ev["role"]))}）</td>'
                f'<td class="mono">{_e(ev["evidence_ref"])}</td>'
                f'<td>{_e(ev.get("note") or ev.get("reason") or ev.get("spec") or ev.get("title") or "")}</td>'
                "</tr>"
            )

        now_ts = webfollow.utc_now()
        payer_hint = (t["payer_keys_list"][0] if t["payer_keys_list"] else "")
        event_form = (
            f'<div class="card"><div class="card-head"><h2>录入验证事件与证据</h2></div>'
            '<div class="notice-banner notice-warn">本系统仅记录已发生的真实或模拟验证事实，不代替运营发送任何外部邮件或消息。</div>'
            f'<form method="post" action="/validation/tasks/{task_id}/events">'
            '<div class="form-grid">'
            '<div class="form-field"><label>事件类型</label><select name="type">'
            '<option value="buyer_confirmation">买家确认（buyer_confirmation）</option>'
            '<option value="quote">供应商报价（quote）</option>'
            '<option value="advance">买家推进（advance）</option>'
            '<option value="demo">Demo 文件（demo）</option>'
            '<option value="reply">联系 / 回复（reply）</option>'
            '<option value="reject">买家拒绝（reject）</option>'
            '<option value="expire">超时关闭（expire）</option>'
            '<option value="withdraw">运营淘汰（withdraw）</option>'
            "</select></div>"
            '<div class="form-field"><label>事件 ID（留空自动生成；同 ID 同内容幂等）</label><input name="event_id" placeholder="evt-..."></div>'
            f'<div class="form-field"><label>发生时刻（UTC ISO）</label><input name="at" value="{_e(now_ts)}" required></div>'
            '<div class="form-field"><label>提供方（by）</label><input name="by" required></div>'
            '<div class="form-field"><label>角色（role）</label><select name="role">'
            '<option value="buyer">买家（buyer）</option>'
            '<option value="procurement_lead">采购负责人（procurement_lead）</option>'
            '<option value="supplier">供应商（supplier）</option>'
            '<option value="operator">运营（operator）</option>'
            '<option value="audience">粉丝/受众（audience）</option>'
            "</select></div>"
            '<div class="form-field"><label>证据引用（evidence_ref）</label>'
            '<input name="evidence_ref" placeholder="填写可核对的原始凭据位置（如邮件归档编号、RFQ 文件路径）" required></div>'
            f'<div class="form-field"><label>买方组织（确认/推进/拒绝/买家回复）</label><input name="organization" value="{_e(payer_hint)}"></div>'
            '<div class="form-field"><label>收件方（运营外联 reply 填付款方）</label><input name="recipient"></div>'
            '<div class="form-field"><label>规格（确认/报价）</label><input name="spec"></div>'
            '<div class="form-field"><label>数量（确认/报价）</label><input name="quantity" type="number" step="any"></div>'
            '<div class="form-field"><label>供应商名称（报价）</label><input name="supplier"></div>'
            '<div class="form-field"><label>单价（报价）</label><input name="unit_price" type="number" step="any"></div>'
            '<div class="form-field"><label>币种（报价）</label><input name="currency" value="USD"></div>'
            '<div class="form-field"><label>交付条款（报价）</label><input name="delivery_terms" placeholder="DDP UK"></div>'
            '<div class="form-field"><label>MOQ（报价选填）</label><input name="moq" type="number" step="any"></div>'
            '<div class="form-field"><label>关联报价事件 ID（推进）</label><input name="quote_event_id"></div>'
            '<div class="form-field"><label>推进动作（advance）</label><select name="action">'
            '<option value="sample">索样（sample）</option>'
            '<option value="trial_order">试单（trial_order）</option>'
            '<option value="contract">进入合同讨论（contract）</option></select></div>'
            '<div class="form-field"><label>拒绝 / 超时 / 淘汰原因</label><input name="reason"></div>'
            '<div class="form-field"><label>Demo 标题（demo）</label><input name="title"></div>'
            '<div class="form-field"><label>Demo 已有文件路径（受控目录内）</label><input name="file" placeholder="fixtures/m3/demo-sim-creator-a.md"></div>'
            '<div class="form-field"><label>或新建 Demo 文件名</label><input name="demo_filename" placeholder="demo-brief.md"></div>'
            '<div class="form-field"><label>备注（note）</label><input name="note"></div>'
            "</div>"
            '<div class="form-field"><label>新建 Demo 文本内容（填写文件名时生效）</label><textarea name="demo_content" rows="3"></textarea></div>'
            '<p><button class="btn" type="submit">记录事件</button></p>'
            "</form></div>"
        )

        link = t.get("link")
        back_href = (
            f'/runs/{_enc(link["run_id"])}/items/{_enc(link["item_key"])}/follow'
            if link and link.get("run_id") and link.get("item_key")
            else f'/overview?mode={t["data_class"]}'
        )
        body = (
            f'<div class="page-head">{_demand_backlink(self.follow_store.db_path, task_id)}<div class="crumbs"><a href="{back_href}">← 返回商机详情</a></div>'
            f'<h1>验证任务 #{task_id} · {_e(t["kind_label"])} · {_badge(d["state_label"], "ok" if d["state"] == "advanced" else "warn")}</h1></div>'
            f"{flash}"
            '<div class="card"><dl class="kv">'
            f'<dt>商机键 / 范围键</dt><dd class="mono">{_e(t["opportunity_key"])} / {_e(t["scope_key"])}</dd>'
            f'<dt>数据性质</dt><dd>{_badge(t["data_class_label"], "warn" if t["data_class"] == "simulated" else "ok")}</dd>'
            f'<dt>可核对付款方身份</dt><dd class="mono">{_e(", ".join(t["payer_keys_list"]))}</dd>'
            f'<dt>负责人 / 期限</dt><dd>{_e(t["owner"])} · {_e(t["due_at"])}</dd>'
            f'<dt>报价时限</dt><dd>{t["quote_deadline_hours"]} 小时（冻结截止：{_e(d["quote_deadline_at"] or "待首次买家确认后冻结")}）</dd>'
            f'<dt>关键疑问</dt><dd>{_e(t["question"])}</dd>'
            "</dl></div>"
            '<div class="card"><div class="card-head"><h2>报价核对（有效性按 validation.quote_gaps 推导）</h2></div>'
            "<table><thead><tr><th>事件 ID</th><th>供应商</th><th>规格</th><th>数量</th><th>单价</th><th>交付条款</th><th>核对结论</th></tr></thead>"
            f'<tbody>{"".join(quote_rows) or "<tr><td colspan=7>暂无报价事件</td></tr>"}</tbody></table></div>'
            '<div class="card"><div class="card-head"><h2>Demo 文件</h2></div>'
            "<table><thead><tr><th>事件 ID</th><th>标题</th><th>SHA-256</th><th>完整性</th><th>操作</th></tr></thead>"
            f'<tbody>{"".join(demo_rows) or "<tr><td colspan=5>暂无 Demo 事件</td></tr>"}</tbody></table></div>'
            '<div class="card"><div class="card-head"><h2>事件时间线（只追加）</h2></div>'
            "<table><thead><tr><th>事件 ID</th><th>类型</th><th>发生时刻</th><th>提供方</th><th>证据引用</th><th>摘要</th></tr></thead>"
            f'<tbody>{"".join(ev_rows) or "<tr><td colspan=6>暂无事件</td></tr>"}</tbody></table></div>'
            f"{event_form}"
        )
        return self._html(
            200,
            _page_shell(
                f"验证任务 #{task_id}",
                body,
                active_tab="overview",
                mode_label=t["data_class_label"],
                is_simulated=(t["data_class"] == "simulated"),
            ),
        )

    def _post_record_event(self, task_id: int, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        try:
            ev_type = self._first(form, "type", "").strip()
            raw: dict = {
                "type": ev_type,
                "at": self._first(form, "at", "").strip(),
                "by": self._first(form, "by", "").strip(),
                "role": self._first(form, "role", "").strip(),
                "evidence_ref": self._first(form, "evidence_ref", "").strip(),
            }
            ev_id = self._first(form, "event_id", "").strip()
            if ev_id:
                raw["event_id"] = ev_id
            dc = self._first(form, "data_class", "").strip()
            if dc:
                raw["data_class"] = dc
            note = self._first(form, "note", "").strip()
            if note:
                raw["note"] = note

            def opt_float(k: str):
                s = self._first(form, k, "").strip()
                return float(s) if s else None

            if ev_type == "buyer_confirmation":
                raw["organization"] = self._first(form, "organization", "").strip()
                raw["spec"] = self._first(form, "spec", "").strip()
                q_val = opt_float("quantity")
                if q_val is not None:
                    raw["quantity"] = q_val
            elif ev_type == "quote":
                raw["supplier"] = self._first(form, "supplier", "").strip()
                raw["spec"] = self._first(form, "spec", "").strip()
                for k in ("quantity", "quantity_low", "quantity_high", "unit_price", "moq"):
                    val = opt_float(k)
                    if val is not None:
                        raw[k] = val
                for k in ("currency", "delivery_terms", "valid_until"):
                    s = self._first(form, k, "").strip()
                    if s:
                        raw[k] = s
            elif ev_type == "advance":
                raw["organization"] = self._first(form, "organization", "").strip()
                raw["quote_event_id"] = self._first(form, "quote_event_id", "").strip()
                raw["action"] = self._first(form, "action", "").strip()
            elif ev_type == "reply":
                for k in ("recipient", "organization"):
                    s = self._first(form, k, "").strip()
                    if s:
                        raw[k] = s
            elif ev_type == "reject":
                raw["organization"] = self._first(form, "organization", "").strip()
                raw["reason"] = self._first(form, "reason", "").strip()
            elif ev_type == "withdraw":
                raw["reason"] = self._first(form, "reason", "").strip()
            elif ev_type == "expire":
                s = self._first(form, "reason", "").strip()
                if s:
                    raw["reason"] = s
            elif ev_type == "demo":
                raw["title"] = self._first(form, "title", "").strip()
                demo_fn = self._first(form, "demo_filename", "").strip()
                demo_content = self._first(form, "demo_content", "")
                if demo_fn and demo_content:
                    saved = self.follow_store.save_demo_artifact(
                        demo_fn, demo_content.encode("utf-8"), task_id=task_id
                    )
                    raw["file"] = saved
                else:
                    raw["file"] = self._first(form, "file", "").strip()

            rec_at = self._first(form, "recorded_at", "").strip() or None
            res = self.follow_store.record_validation_event(task_id, raw, recorded_at=rec_at)
            msg = (
                f"事件 {res['event_id']} 已重复提交并幂等忽略"
                if res["action"] == "duplicate"
                else f"已记录事件 {res['event_id']}（{res['type']}）"
            )
            return self._redirect(f"/validation/tasks/{task_id}?msg={_enc(msg)}")
        except (ValueError, FollowError) as exc:
            return self._redirect(f"/validation/tasks/{task_id}?err={_enc(str(exc))}")

    def _get_demo_view(self, task_id: int, event_id: str) -> tuple[int, str, bytes]:
        try:
            dm = self.follow_store.get_demo_content(task_id, event_id)
        except FollowError as exc:
            return self._html(404, _page_shell("Demo 不存在", _flash_html(None, str(exc))))

        status_html = (
            _badge("SHA-256 核对通过", "ok")
            if dm["openable"]
            else _badge(dm["problem"] or "文件不可读", "bad")
        )
        content_html = (
            f'<pre class="demo-box">{_e(dm.get("content") or "")}</pre>'
            if dm["openable"]
            else f'<div class="notice-banner notice-bad">{_e(dm.get("problem") or "无法读取 Demo 文件")}</div>'
        )
        body = (
            f'<div class="page-head"><div class="crumbs"><a href="/validation/tasks/{task_id}">← 返回验证任务 #{task_id}</a></div>'
            f'<h1>Demo 查看：{_e(dm["title"])} {status_html}</h1></div>'
            '<div class="card"><dl class="kv">'
            f'<dt>事件 ID</dt><dd class="mono">{_e(dm["event_id"])}</dd>'
            f'<dt>文件引用</dt><dd class="mono">{_e(dm["file"])}</dd>'
            f'<dt>记录指纹</dt><dd class="mono">{_e(dm.get("file_sha256") or "—")}</dd>'
            f"</dl>{content_html}</div>"
        )
        return self._html(200, _page_shell(f"Demo · {dm['title']}", body, active_tab="overview"))

    # ---- W5 交接与实际收益复盘路由（委托 HandoverStore）

    def _default_owner_for(self, version_id: str) -> str:
        """Scout 版本配置的 validation.default_owner（已知配置，不是虚构人名）；读不到则留空。"""

        if not version_id or self.follow_store.workbench is None:
            return ""
        try:
            return str(((self.follow_store.workbench.get_version(version_id).get("config") or {}).get("validation") or {}).get("default_owner") or "")
        except Exception:
            return ""

    def _actuals_view(
        self, hs, opportunity_key: str, dc: str, handover: dict | None, q: dict[str, list[str]]
    ) -> tuple[dict | None, list[dict], str | None]:
        """返回 (当前选中的对比, 全部实际收益历史, 错误信息)。

        `?actual_id=` 可切换查看任一笔；记录必须归同一商机且同一数据性质（store 层严格校验），
        越界或不存在时回显错误，不静默回退到最新一笔。
        """

        if handover is None or handover["stage"] not in ("delivered", "maintenance", "closed"):
            return None, [], None
        try:
            history = hs.list_actuals(opportunity_key, data_class=dc)
        except FollowError as exc:
            return None, [], str(exc)
        if not history:
            return None, [], None
        wanted = (q.get("actual_id") or [""])[0].strip()
        try:
            comparison = hs.compare_actual_vs_estimate(opportunity_key, data_class=dc, actual_id=wanted or None)
        except FollowError as exc:
            # 指定的一笔越界/不存在：显示错误，并退回最新一笔以便页面仍可读
            comparison = None
            if wanted:
                try:
                    comparison = hs.compare_actual_vs_estimate(opportunity_key, data_class=dc)
                except FollowError:
                    comparison = None
                return comparison, history, str(exc)
            return None, history, str(exc)
        return comparison, history, None

    @staticmethod
    def _stage_requirements(hs, handover: dict | None, version_id: str) -> dict:
        """三个阶段的交接字段要求：已有交接按其冻结的版本配置（进行中不受改版本影响），否则按当前版本。"""

        out = {}
        for stage_key in ("implementation", "delivery", "maintenance"):
            try:
                if handover is not None:
                    out[stage_key] = hs._requirements_from_cfg(handover["followup_config"], stage_key)
                else:
                    out[stage_key] = hs.stage_requirements(version_id, stage_key)
            except Exception:
                out[stage_key] = {"stage": stage_key, "fields": [], "required": [], "optional": [], "entry_condition": "", "next_stage": ""}
        return out

    def _require_w5(self):
        if self.handover_store is None:
            raise FollowError("尚未挂载 W5 HandoverStore")
        return self.handover_store

    def _get_opportunity_followup(self, opportunity_key: str, q: dict[str, list[str]]) -> tuple[int, str, bytes]:
        try:
            hs = self._require_w5()
            dc = webfollow.normalize_data_class(self._first(q, "data_class", self.default_mode))
            val_data = self.follow_store.get_opportunity_validation(opportunity_key, data_class=dc)
            handover = hs.get_handover(opportunity_key, data_class=dc)
            comparison, actuals_history, actuals_error = self._actuals_view(hs, opportunity_key, dc, handover, q)
            assessments = []
            if self.follow_store.assessment_store is not None:
                assessments = [
                    a
                    for a in self.follow_store.assessment_store.list_assessments(
                        opportunity_key=opportunity_key, data_class=dc
                    )
                    if (a["result"].get("model") or {}).get("status") == "modelled"
                ]
        except FollowError as exc:
            return self._html(400, _page_shell("W5 跟进", _flash_html(None, str(exc))))

        flash = _flash_html(self._first(q, "msg") or None, self._first(q, "err") or None or actuals_error)
        panel = render_opportunity_handover_panel(
            opportunity_key=opportunity_key,
            data_class=dc,
            handover=handover,
            comparison=comparison,
            actuals_history=actuals_history,
            assessments=assessments,
            scout_id=self._first(q, "scout_id", handover["scout_id"] if handover else ""),
            version_id=self._first(q, "version_id", handover["version_id"] if handover else ""),
            has_validated=val_data["has_validated"],
            requirements=self._stage_requirements(
                self.handover_store, handover,
                self._first(q, "version_id", (handover or {}).get("version_id") or ""),
            ),
            default_owner=self._default_owner_for(self._first(q, "version_id", (handover or {}).get("version_id") or "")),
        )
        body = (
            f'<div class="page-head"><div class="crumbs"><a href="/overview?mode={dc}">← 返回总览</a></div>'
            f'<h1>商机跟进与收益复盘：<code>{_e(opportunity_key)}</code></h1></div>'
            f"{flash}{panel}"
        )
        return self._html(
            200,
            _page_shell(
                f"W5 跟进 · {opportunity_key}",
                body,
                active_tab="overview",
                mode_label=webfollow.DATA_CLASS_LABELS[dc],
                is_simulated=(dc == "simulated"),
            ),
        )

    def _post_w5_start_impl(self, opportunity_key: str, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        dc = self._first(form, "data_class", self.default_mode)
        try:
            hs = self._require_w5()
            hs.start_implementation(
                opportunity_key,
                data_class=dc,
                scout_id=self._first(form, "scout_id", ""),
                version_id=self._first(form, "version_id", ""),
                owner=self._first(form, "owner", ""),
                confirmed_scope=self._first(form, "confirmed_scope", ""),
                planned_delivery_date=self._first(form, "planned_delivery_date", ""),
                assessment_id=self._first(form, "assessment_id", ""),
                recorded_by=self._first(form, "recorded_by", "") or "ops",
                at=self._first(form, "at", "") or None,
                note=self._first(form, "note", ""),
                field_values=self._field_values(form),
            )
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&msg={_enc('已人工启动实施并冻结 W3 基准估算')}"
            )
        except FollowError as exc:
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&err={_enc(str(exc))}"
            )

    def _post_w5_record_delivery(self, opportunity_key: str, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        dc = self._first(form, "data_class", self.default_mode)
        try:
            hs = self._require_w5()
            hs.record_delivery(
                opportunity_key,
                data_class=dc,
                deliverables=self._first(form, "deliverables", ""),
                actual_delivery_date=self._first(form, "actual_delivery_date", ""),
                acceptance_result=self._first(form, "acceptance_result", ""),
                acceptance_evidence_ref=self._first(form, "acceptance_evidence_ref", ""),
                recorded_by=self._first(form, "recorded_by", "") or "ops",
                at=self._first(form, "at", "") or None,
                acceptance_note=self._first(form, "acceptance_note", ""),
                field_values=self._field_values(form),
            )
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&msg={_enc('已记录交付与验收凭据')}"
            )
        except FollowError as exc:
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&err={_enc(str(exc))}"
            )

    def _post_w5_start_rework(self, opportunity_key: str, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        dc = self._first(form, "data_class", self.default_mode)
        try:
            hs = self._require_w5()
            hs.start_rework(
                opportunity_key,
                data_class=dc,
                reason=self._first(form, "reason", ""),
                recorded_by=self._first(form, "recorded_by", "") or "ops",
                at=self._first(form, "at", "") or None,
                corrective_plan=self._first(form, "corrective_plan", ""),
            )
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&msg={_enc('已记录拒收原因与整改计划，回到实施整改')}"
            )
        except FollowError as exc:
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&err={_enc(str(exc))}"
            )

    def _post_w5_enter_maintenance(self, opportunity_key: str, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        dc = self._first(form, "data_class", self.default_mode)
        try:
            hs = self._require_w5()
            hs.enter_maintenance(
                opportunity_key,
                data_class=dc,
                maintenance_owner=self._first(form, "maintenance_owner", ""),
                next_followup_at=self._first(form, "next_followup_at", "") or None,
                service_note=self._first(form, "service_note", ""),
                recorded_by=self._first(form, "recorded_by", "") or "ops",
                at=self._first(form, "at", "") or None,
                field_values=self._field_values(form),
            )
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&msg={_enc('已进入维护阶段')}"
            )
        except FollowError as exc:
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&err={_enc(str(exc))}"
            )

    def _post_w5_record_actuals(self, opportunity_key: str, form: dict[str, list[str]]) -> tuple[int, str, bytes]:
        dc = self._first(form, "data_class", self.default_mode)
        try:
            hs = self._require_w5()
            quantities = {}
            items = {}
            for k, vals in form.items():
                if not vals or not vals[0].strip():
                    continue
                if k.startswith("qty."):
                    quantities[k[4:]] = float(vals[0])
                elif k.startswith("item."):
                    items[k[5:]] = float(vals[0])
            rate_raw = self._first(form, "labor_hourly_rate", "").strip()
            peak_raw = self._first(form, "peak_cash", "").strip()
            hs.record_actuals(
                opportunity_key,
                data_class=dc,
                scope=self._first(form, "scope", "primary") or "primary",
                currency=self._first(form, "currency", ""),
                period=self._first(form, "period", ""),
                revenue=float(self._first(form, "revenue", "0")),
                quantities=quantities,
                items=items,
                labor_hours=float(self._first(form, "labor_hours", "0")),
                labor_hourly_rate=float(rate_raw) if rate_raw else None,
                peak_cash=float(peak_raw) if peak_raw else None,
                recorded_by=self._first(form, "recorded_by", "") or "ops",
                evidence_ref=self._first(form, "evidence_ref", ""),
                at=self._first(form, "at", "") or None,
                note=self._first(form, "note", ""),
            )
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&msg={_enc('已记录交付实际收益并完成差额复盘')}"
            )
        except (ValueError, FollowError) as exc:
            return self._redirect(
                f"/opportunities/{_enc(opportunity_key)}/followup?data_class={_enc(dc)}&err={_enc(str(exc))}"
            )


# ---------------------------------------------------------------- 独立本机回环调试服务


class _FollowHandler(BaseHTTPRequestHandler):
    server_version = "PigsyScoutFollow/1"
    sys_version = ""

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip()
        if not host or not ALLOWED_HOST_RE.fullmatch(host):
            self._send(403, "text/plain; charset=utf-8", b"Forbidden: loopback Host only")
            return False
        return True

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        if status == 303:
            self.send_header("Location", body.decode("ascii"))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if not self._check_host():
            return
        split = urlsplit(self.path)
        if split.path in STATIC_FILES:
            fname, ctype = STATIC_FILES[split.path]
            target = STATIC_DIR / fname
            if target.is_file():
                self._send(200, ctype, target.read_bytes())
                return
            self._send(404, "text/plain; charset=utf-8", b"Not Found")
            return
        resp = self.server.router.dispatch("GET", self.path)
        if resp is None:
            self._send(404, "text/html; charset=utf-8", _page_shell("404", "<p>找不到页面</p>").encode("utf-8"))
            return
        self._send(*resp)

    def do_POST(self):
        if not self._check_host():
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send(400, "text/plain; charset=utf-8", b"Bad Content-Length")
            return
        if length < 0 or length > 2 * 1024 * 1024:
            self._send(413, "text/plain; charset=utf-8", b"Payload Too Large")
            return
        raw_body = self.rfile.read(length).decode("utf-8", errors="replace")
        form = parse_qs(raw_body, keep_blank_values=True)
        resp = self.server.router.dispatch("POST", self.path, form=form)
        if resp is None:
            self._send(404, "text/html; charset=utf-8", _page_shell("404", "<p>找不到路由</p>").encode("utf-8"))
            return
        self._send(*resp)

    def _refuse(self):
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse

    def log_message(self, format, *args):  # noqa: A002
        pass


class FollowServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    def __init__(self, port: int, router: FollowRouter):
        self.router = router
        super().__init__((HOST, port), _FollowHandler)


def open_follow_server(
    port: int,
    follow_store: FollowStore,
    *,
    handover_store=None,
    default_mode: str = "operational",
) -> FollowServer:
    """开启仅监听 127.0.0.1 的独立 W4/W5 调试与验证服务。"""

    router = FollowRouter(follow_store, handover_store=handover_store, default_mode=default_mode)
    return FollowServer(port, router)
