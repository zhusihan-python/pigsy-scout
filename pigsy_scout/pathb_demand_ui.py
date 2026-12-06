"""路径 B · 单条需求复核的页面接入：队列、新建 / 编辑、详情、归档、收益估算与转入验证。

通过 web.register_web_extension 注册（不改 web.py 的路由主体）：
- GET  /demands、GET /demands/new、POST /demands
- GET  /demands/<id>；POST /demands/<id>/note|archive|reopen|assess|forward
公开视频与公开评论只是受众信号线索，不能充当买家确认；归档的需求不进跟进队列与商机 KPI。
"""

from __future__ import annotations

import re
from urllib.parse import quote, urlencode

from . import creator as creator_mod
from . import pathb_demand as core
from . import webassess_ui

QUEUE_ROUTE = r"^/demands$"
NEW_ROUTE = r"^/demands/new$"
DETAIL_ROUTE = r"^/demands/(dem-[0-9a-f]{12})$"
ACTION_ROUTE = r"^/demands/(dem-[0-9a-f]{12})/(edit|note|archive|reopen|assess|forward)$"
TOKEN_FIELD = 'version'

STATUS_FILTERS = (("", "全部"), (core.STATUS_VERIFY, "待核实"), (core.STATUS_FORWARDED, "已转入验证"),
                  (core.STATUS_ARCHIVED, "已归档"))
SIGNAL_LABELS = {"purchase_request": "求购", "diy": "DIY"}
_API_WITHHELD = "（接口原文不展示）"

MODEL_FIELDS = (
    # (键, 标签, 是否必填)
    ("creator_quantity", "首批数量", True), ("supplier_moq", "供应商起订量", True),
    ("creator_price_per_unit", "博主采购单价", True), ("unit_production_cost", "单件生产成本", False),
    ("fulfillment_per_unit", "单件履约成本", False), ("tax_rate", "税率（0–1）", False),
    ("design_cost", "设计成本", False), ("sampling_cost", "打样成本", False),
    ("ops_labor_hours", "跟单人工小时", False), ("labor_hourly_rate", "人工时薪", False),
    ("other_fixed_cost", "其他固定成本", False), ("collection_days", "交付后回款天数", True),
)


def _views():
    from . import webviews

    return webviews


def _service(app):
    svc = getattr(app, "pathb_demand", None)
    if svc is None:
        from . import pathb_demand

        follow_store = getattr(getattr(app, "follow_router", None), "follow_store", None)
        assess_store = getattr(getattr(app, "assess_router", None), "store", None)
        svc = pathb_demand.PathBDemandService(app.workbench, assess_store, follow_store)
        app.pathb_demand = svc
    return svc


def _form_str(form, key, default=""):
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode("utf-8")


def _page(app, title, body, *, notice="", error=""):
    v = _views()
    return 200, "text/html; charset=utf-8", v.render_page(
        title, body, active_tab="scouts", sourcebar_html=app._sourcebar_html(), notice=notice, error=error,
    ).encode("utf-8")


def _status_badge(status: str) -> str:
    v = _views()
    kind = {core.STATUS_VERIFY: "amber", core.STATUS_ARCHIVED: "grey", core.STATUS_FORWARDED: "green"}[status]
    return v.badge(core.STATUS_LABELS[status], kind)


def _data_class_badge(data_class: str) -> str:
    v = _views()
    return v.badge("模拟案例" if data_class == "simulated" else "真实来源", "purple" if data_class == "simulated" else "green")


def render_queue(svc, *, status: str = "") -> str:
    v = _views()
    e = v.e
    svc.purge_expired()
    rows = []
    for d in svc.list_visible(status=status or None):
        rows.append(
            f'<tr data-demand-row="{e(d["demand_id"])}">'
            f'<td>{_status_badge(d["status"])} {_data_class_badge(d["data_class"])}</td>'
            f'<td><a href="/demands/{e(d["demand_id"])}">{e(d["title"])}</a></td>'
            f'<td>{e(d["creator_handle"] or d["item_key"])}<div class="muted mono">{e(d["item_key"])}</div></td>'
            f'<td><a href="{e(d["video_url"])}" target="_blank" rel="noopener noreferrer">{e(d["video_id"])}</a>'
            f'<div class="muted">{e(d["video_title"] or d.get("api_withheld") or "（已到期清理）")}</div></td>'
            f'<td>{e(SIGNAL_LABELS.get(d["signal_type"], d["signal_type"]))} {d["signal_count"]} 条<div class="muted">{e(d["signal_observed_at"])}</div></td>'
            f'<td class="wrap">{e(d["reason"][:160])}</td>'
            f'<td class="mono">{e((d["updated_at"] or "").replace("T", " "))}</td></tr>'
        )
    all_rows = svc.list_visible()
    counts = {
        "": len(all_rows), core.STATUS_VERIFY: sum(1 for d in all_rows if d["status"] == core.STATUS_VERIFY),
        core.STATUS_FORWARDED: sum(1 for d in all_rows if d["status"] == core.STATUS_FORWARDED),
        core.STATUS_ARCHIVED: sum(1 for d in all_rows if d["status"] == core.STATUS_ARCHIVED),
    }
    filters = " ".join(
        f'<a class="btn btn-sm" href="/demands{f"?status={code}" if code else ""}" '
        f'{"aria-current=page" if code == status else ""}>{e(label)}（{counts.get(code, 0)}）</a>'
        for code, label in STATUS_FILTERS
    )
    table = (
        '<table><thead><tr><th>状态 / 性质</th><th>需求</th><th>博主</th><th>来源视频</th>'
        '<th>受众信号</th><th>来源与决定及原因</th><th>更新时间（UTC）</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
        if rows else '<p class="muted">暂无对应状态的单条需求。从路径 B 候选的命中视频进入「建立单条需求」。</p>'
    )
    body = (
        '<div class="card" id="demands-queue"><div class="card-head"><h2>路径 B · 单条需求复核队列</h2>'
        '<span class="sub">一条需求 = 一个博主的一项具体需求；同一博主的不同需求分别处理。'
        '公开视频与公开评论只是受众信号线索，不是买家确认。归档的需求保留理由，不进跟进队列与商机 KPI。</span></div>'
        f'<div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0">{filters}</div>{table}</div>'
    )
    return body


def render_new_form(svc, *, run_id: str, item_key: str, video_id: str, form: dict | None, error: str) -> str:
    v = _views()
    e = v.e
    form = form or {}
    if not (run_id and item_key and video_id):
        return (
            '<section class="card" id="demand-new"><h2>建立单条需求</h2>'
            '<div class="notice notice-warn">请从路径 B 候选详情的命中视频进入（需要 run_id、item_key 与 video_id），'
            '不支持手工指定来源。</div></section>'
        )
    run, item, video = svc.resolve_source(run_id, item_key, video_id)
    sim = "simulated" if run.get("data_class") not in ("real", "operational") else "operational"
    fields = (
        ("title", "需求名称（同一博主的不同产品分别建立）", "input"),
        ("payer", "付款方（谁付钱；不明确时写「待核实」）", "input"),
        ("deliverable", "交付物（规格与数量口径）", "input"),
        ("need_text", "需求（受众 / 博主在视频或评论里表达的具体需求）", "textarea"),
        ("existing_supply", "现有供给（他们现在怎么解决：自制、市售、替代品）", "textarea"),
        ("our_value", "我方可交付价值（我们能提供什么、为什么更好或更便宜）", "textarea"),
        ("reason", "来源与决定及原因（为什么先待核实 / 归档 / 转入；引用具体时间点或评论）", "textarea"),
    )
    inputs = "".join(
        (
            f'<label>{e(label)}<textarea name="{key}" rows="3" required>{e(_form_str(form, key))}</textarea></label>'
            if kind == "textarea" else
            f'<label>{e(label)}<input type="text" name="{key}" maxlength="500" required value="{e(_form_str(form, key))}"></label>'
        )
        for key, label, kind in fields
    )
    signal_opts = "".join(
        f'<option value="{t}"{" selected" if _form_str(form, "signal_type") == t else ""}>{e(SIGNAL_LABELS[t])}</option>'
        for t in creator_mod.SIGNAL_TYPES
    )
    body = (
        '<section class="card" id="demand-new"><h2>建立单条产品需求</h2>'
        '<p class="sub">来源为已核对的真实运行记录与命中视频；同一博主 + 同一视频 + 同一需求名称重复提交只保留一条。</p>'
        f'<div class="notice notice-info"><strong>来源：</strong>{e(item.get("display_name") or item["item_key"])} · '
        f'<a href="{e(video.get("url") or "")}" target="_blank" rel="noopener noreferrer">{e(video.get("title") or video_id)}</a> '
        f'<span class="muted">（{e((video.get("published_at") or "")[:10])}）· 快照 <code>{e((run.get("summary") or {}).get("snapshot_id"))}</code> · 运行 <code>{e(run_id)}</code></span></div>'
        f'<form method="post" action="/demands"><input type="hidden" name="run_id" value="{e(run_id)}">'
        f'<input type="hidden" name="item_key" value="{e(item_key)}"><input type="hidden" name="video_id" value="{e(video_id)}">'
        # P0 批量分析：来自待复核候选时带上候选标识，建立后回到候选页确认挂引用
        + (f'<input type="hidden" name="analysis_id" value="{e(_form_str(form, "analysis_id"))}">'
           if _form_str(form, "analysis_id") else "")
        + f'<div class="form-grid">{inputs}</div>'
        '<div class="form-grid">'
        '<label>受众信号类型<select name="signal_type">' + signal_opts + '</select></label>'
        f'<label>已观察到的信号条数（正整数）<input type="number" name="signal_count" min="1" step="1" required value="{e(_form_str(form, "signal_count", "1"))}"></label>'
        f'<label>信号观察日期（YYYY-MM-DD）<input type="text" name="signal_observed_at" required value="{e(_form_str(form, "signal_observed_at"))}" placeholder="2026-12-03"></label>'
        f'<label class="check-row"><input type="checkbox" name="simulated" value="1"{" checked" if _form_str(form, "simulated") == "1" else ""}>'
        '<span><strong>标明为模拟案例</strong>：博主、信号与后续估算均为构造的验收样例，记为 simulated，不进入运营数据。</span></label>'
        '</div>'
        '<div class="form-actions"><button type="submit" class="btn btn-primary" id="btn-demand-create">建立需求（进入待核实）</button>'
        f'<a class="btn" href="/runs/{e(run_id)}/items/{quote(item_key, safe="")}">返回候选</a></div>'
        '</form></section>'
    )
    return body


def render_assessment_block(assessment: dict | None) -> str:
    if assessment is None:
        return '<p class="sub">尚未做收益估算。转入验证前须先估算：粗排通过才可打开 Demo / 询价任务。</p>'
    return (
        '<div class="card" id="demand-assessment"><h3>关联收益估算（已有模型 creator_product）</h3>'
        + webassess_ui.render_summary_card(assessment)
        + webassess_ui.render_metrics_cards(assessment)
        + f'<p class="sub">估算编号 <code>{webassess_ui.e(assessment["assessment_id"])}</code> · '
        f'<a href="/assessments/{webassess_ui.e(assessment["assessment_id"])}" target="_blank" rel="noopener">打开完整估算页</a></p></div>'
    )


def render_detail(svc, demand: dict, *, form: dict | None = None, error: str = "") -> str:
    v = _views()
    e = v.e
    d = demand
    assessment = None
    if d.get("assessment_id") and svc.assessment_store is not None:
        assessment = svc.assessment_store.get_assessment(d["assessment_id"])
    source = d["source"]
    src_pairs = [
        ("来源视频", f'<a href="{e(d["video_url"])}" target="_blank" rel="noopener noreferrer">{e(d["video_url"])}</a>'),
        ("视频标题", e(d["video_title"]) or _API_WITHHELD), ("博主", e(d["creator_handle"]) or e(d["item_key"])),
        ("运行 / 候选", f'<a href="/runs/{e(d["run_id"])}">{e(d["run_id"])}</a> · '
                        f'<a href="/runs/{e(d["run_id"])}/items/{quote(d["item_key"], safe="")}">{e(d["item_key"])}</a>'),
        ("快照 id / 指纹", f'<code>{e(source.get("snapshot_id"))}</code> / <code>{e((source.get("snapshot_sha256") or "")[:16])}…</code>'),
        ("查询条件", f'{e(source.get("query") or "（已到期清理）")} · 查询于 {e(source.get("queried_at") or "—")}') if source.get("query") else ("查询条件", "（接口数据已到期清理）"),
        ("数据性质", f'{_data_class_badge(d["data_class"])} <span class="muted">{"模拟样例，不对应真实博主" if d["data_class"] == "simulated" else "真实来源"}</span>'),
    ]
    if d.get("api_purged_at"):
        src_pairs.append(("留存", f"YouTube API 原始数据已于 {e(d['api_purged_at'])} 到期清理：接口返回的频道名、标题与查询条件已删除，仅保留运营笔记与标识"))
    elif d.get("api_withheld"):
        src_pairs.append(("留存", f"{e(d['api_withheld'])}：仅展示本地运营信息与标识，数据库内原记录未改动"))
    log_rows = "".join(
        f'<tr><td class="mono">{e(x["at"].replace("T", " "))}</td><td>{e(core.DECISION_LABELS.get(x["action"], x["action"]))}</td>'
        f'<td>{e(core.STATUS_LABELS.get(x.get("from"), x.get("from") or "—"))} → {e(core.STATUS_LABELS.get(x.get("to"), x.get("to") or "—"))}</td>'
        f'<td class="wrap">{e(x["reason"])}</td><td>{e(x["by"])}</td></tr>'
        for x in reversed(d["decision_log"])
    )
    decision_form = ""
    if d["status"] != core.STATUS_FORWARDED:
        edit_fields = "".join(
            f'<label>{e(label)}<textarea name="{key}" rows="2" required>{e(d[key])}</textarea></label>'
            if key != "payer" and key != "deliverable" else
            f'<label>{e(label)}<input type="text" name="{key}" required value="{e(d[key])}"></label>'
            for key, label, _ in core.EDITABLE_FIELDS
        )
        signal_opts_edit = "".join(
            f'<option value="{t}"{" selected" if d["signal_type"] == t else ""}>{e(SIGNAL_LABELS[t])}</option>'
            for t in creator_mod.SIGNAL_TYPES
        )
        decision_form += (
            '<details id="demand-edit"><summary>编辑需求字段与理由</summary>'
            '<form method="post" action="/demands/' + e(d["demand_id"]) + '/edit"><div class="form-grid">' + edit_fields +
            '<label>受众信号类型<select name="signal_type">' + signal_opts_edit + '</select></label>'
            f'<label>已观察到的信号条数<input type="number" name="signal_count" min="1" step="1" required value="{d["signal_count"]}"></label>'
            f'<label>信号观察日期<input type="text" name="signal_observed_at" required value="{e(d["signal_observed_at"])}"></label>'
            '</div><div class="form-actions"><button type="submit" class="btn" id="btn-demand-edit">保存编辑</button></div></form></details>'
        )
    if d["status"] == core.STATUS_VERIFY:
        decision_form += (
            '<form method="post" action="/demands/' + e(d["demand_id"]) + '/note">'
            '<label>更新复核备注（来源与决定及原因）<textarea name="reason" rows="2" required>' + e(d["reason"]) + '</textarea></label>'
            '<div class="form-actions"><button type="submit" class="btn">保存复核备注</button></div></form>'
            '<form method="post" action="/demands/' + e(d["demand_id"]) + '/archive" id="demand-archive-form">'
            '<label>归档原因（必填：为什么不跟）<textarea name="reason" rows="2" required placeholder="例如：仅会员可下载的图纸，无付费需求迹象"></textarea></label>'
            '<div class="form-actions"><button type="submit" class="btn" id="btn-demand-archive">归档（不进跟进与商机 KPI）</button></div></form>'
        )
    elif d["status"] == core.STATUS_ARCHIVED:
        decision_form = (
            '<form method="post" action="/demands/' + e(d["demand_id"]) + '/reopen">'
            '<label>恢复待核实的原因<textarea name="reason" rows="2" required></textarea></label>'
            '<div class="form-actions"><button type="submit" class="btn">恢复为待核实</button></div></form>'
        )
    assess_html = ""
    if d["status"] != core.STATUS_ARCHIVED:
        f = form or {}
        model_inputs = "".join(
            f'<label>{e(label)}{"（必填）" if req else "（未知可留空）"}'
            f'<input type="number" step="any" min="0" name="m_{key}"{" required" if req else ""} value="{e(_form_str(f, f"m_{key}"))}"></label>'
            for key, label, req in MODEL_FIELDS
        )
        supply_opts = "".join(
            f'<option value="{c}"{" selected" if _form_str(f, "m_supply_fit") == c else ""}>{e({"strong": "强", "adequate": "中", "weak": "弱"}[c])}</option>'
            for c in core.SUPPLY_CATEGORIES
        )
        assess_html = (
            '<div class="card" id="demand-assess"><h3>收益估算输入（付款方、交付内容与未知成本）</h3>'
            f'<p class="sub">付款方：{e(d["payer"])} · 交付物：{e(d["deliverable"])}。未知成本留空，估算中保留为未知；'
            '公开评论不是买家确认，阶段固定为待验证（Demo），博主确认只能来自付款人的明确回复。</p>'
            '<form method="post" action="/demands/' + e(d["demand_id"]) + '/assess"><div class="form-grid">'
            '<label class="field-full">商业评估用途授权（逐条登记；采集许可不等于商业许可）<select name="commercial_use">'
            + "".join(
                f'<option value="{u}"{" selected" if _form_str(f, "commercial_use", "unknown") == u else ""}>{e(core.USAGE_LABELS[u])}</option>'
                for u in core.USAGES
            )
            + '</select></label>'
            f'<label class="field-full">商业评估授权出处（登记为允许时必填，如与博主的沟通记录编号）'
            f'<input type="text" name="commercial_evidence" maxlength="300" value="{e(_form_str(f, "commercial_evidence"))}"></label>'
            + model_inputs +
            '<label>国内供给适配度<select name="m_supply_fit">' + supply_opts + '</select></label>'
            f'<label>核实工时（小时，必填）<input type="number" step="any" min="0" name="m_verify_hours" required value="{e(_form_str(f, "m_verify_hours"))}"></label>'
            f'<label>付款条件<input type="text" name="m_terms" maxlength="300" value="{e(_form_str(f, "m_terms"))}" placeholder="未约定"></label>'
            '</div><div class="form-actions"><button type="submit" class="btn btn-primary" id="btn-demand-assess">保存收益估算</button></div></form></div>'
            + render_assessment_block(assessment)
        )
        if assessment is not None and d["status"] == core.STATUS_VERIFY:
            assess_html += (
                '<div class="card" id="demand-forward"><h3>人工转入验证</h3>'
                '<p class="sub">明确人工操作才转入：按估算结论打开 Demo / 询价验证任务并关联同一商机；重复提交返回原任务，不重复建商机、任务或确认。</p>'
                '<form method="post" action="/demands/' + e(d["demand_id"]) + '/forward">'
                f'<label>负责人<input type="text" name="owner" required value="{e(_form_str(f, "owner", "operator"))}"></label>'
                '<label>要消除的关键疑问<textarea name="question" rows="2" required>受众是否愿意为该交付物付费？向博主确认规格与采购意愿</textarea></label>'
                '<label>任务期限（天）<input type="number" name="due_in_days" min="1" max="90" value="7"></label>'
                '<div class="form-actions"><button type="submit" class="btn btn-primary" id="btn-demand-forward">转入验证（打开任务）</button></div></form></div>'
            )
    elif assessment is not None:
        assess_html = render_assessment_block(assessment)
    link_html = ""
    if d["status"] == core.STATUS_FORWARDED:
        link_html = (
            '<div class="card" id="demand-linked"><h3>已关联的商机、收益评估与验证入口</h3>'
            f'<p>商机键 <code>{e(d["opportunity_key"])}</code> · 估算 <a href="/assessments/{e(d["assessment_id"])}" target="_blank" rel="noopener">{e(d["assessment_id"])}</a> · '
            f'验证任务 <a class="btn btn-primary" href="/validation/tasks/{d["task_id"]}">#{d["task_id"]} 打开验证时间线（记录回复 / Demo / 拒绝 / 超时）</a></p>'
            '<p class="sub">转入只是打开任务，不是买家确认；确认须有付款人或采购负责人的回复证据，在验证任务里记录。</p></div>'
        )
    body = (
        '<div class="page-head"><div class="crumbs"><a href="/demands">← 单条需求队列</a></div>'
        f'<h2>{e(d["title"])} {_status_badge(d["status"])} {_data_class_badge(d["data_class"])}</h2></div>'
        '<section class="card" id="demand-detail"><h3>需求</h3>'
        + v.kv_list([
            ("需求", e(d["need_text"])), ("现有供给", e(d["existing_supply"])), ("我方可交付价值", e(d["our_value"])),
            ("付款方", e(d["payer"])), ("交付物", e(d["deliverable"])),
            ("受众信号", f'{e(SIGNAL_LABELS.get(d["signal_type"], d["signal_type"]))} {d["signal_count"]} 条 · 观察于 {e(d["signal_observed_at"])}（公开信号，不是买家确认）'),
            ("来源与决定及原因", e(d["reason"])),
        ])
        + '<h3>来源</h3>' + v.kv_list(src_pairs)
        + f'<h3>决定</h3><table><thead><tr><th>时间（UTC）</th><th>动作</th><th>状态</th><th>原因</th><th>操作人</th></tr></thead><tbody>{log_rows}</tbody></table>'
        + decision_form + '</section>'
        + assess_html + link_html + _comment_section(d, svc.wb)
    )
    # 并发令牌：每个写操作带回页面渲染时的版本号，记录已被改写时拒绝
    token = f'<input type="hidden" name="version" value="{d["version"]}">'
    return _inject_token(body, token)


def _comment_section(demand: dict, wb) -> str:
    """P1 评论取证接线（按契约）：已挂入评论区块 + 去该视频继续取证；模块缺失时返回空串。"""

    try:
        from . import pathb_comments_ui

        url = pathb_comments_ui.comments_url(
            demand["run_id"], demand["item_key"], demand["video_id"], demand_id=demand["demand_id"]
        )
        html = pathb_comments_ui.render_demand_citations_section(wb, demand)
    except Exception:  # noqa: BLE001 - 可选模块
        return ""
    return (
        f'<div class="card" id="demand-comment-entry"><h3>评论证据</h3>'
        f'<p class="sub">公开评论只作为受众信号证据，不能充当买家确认；可选择具体评论挂入本需求。</p>'
        f'<a class="btn" href="{_views().e(url)}">去该视频做评论取证 / 挂入评论</a></div>' + html
    )


def _inject_token(html: str, token: str) -> str:
    """在本页每个写操作表单的开标签后插入并发令牌。"""

    return re.sub(
        r'<form method="post" (?=[^>]*action="/demands/dem-[0-9a-f]{12}/[^"]*")[^>]*>',
        lambda m: m.group(0) + token, html,
    )



# ---------------------------------------------------------------- handlers


def _get_queue(app, _groups, query, _form):
    svc = _service(app)
    status = _form_str(query, "status") or ""
    if status and status not in (code for code, _ in STATUS_FILTERS if code):
        return _page(app, "单条需求", render_queue(svc), error="未知的状态筛选")
    return _page(app, "单条需求复核", render_queue(svc, status=status),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _get_new(app, _groups, query, _form):
    svc = _service(app)
    run_id, item_key, video_id = (_form_str(query, k) for k in ("run_id", "item_key", "video_id"))
    if getattr(app.workbench, "replay_only", False):
        return _page(app, "建立单条需求", '<section class="card"><p class="muted">纯回放模式不读取真实 YouTube 运行记录。</p></section>')
    form = None
    analysis_id = _form_str(query, "analysis_id")
    if analysis_id:
        # P0 批量分析：补证到「优先复核」的候选带着预填进入本页；需求仍由运营在此确认提交
        from . import pathb_analysis
        from . import pathb_analysis_ui

        try:
            form = pathb_analysis_ui._service(app).new_demand_prefill(analysis_id, run_id, item_key, video_id)
        except pathb_analysis.AnalysisError as exc:
            back = f"/analysis/candidates/{quote(analysis_id, safe='')}"
            return _page(app, "建立单条需求",
                         f'<section class="card"><div class="notice notice-warn">{_views().e(str(exc))}</div>'
                         f'<p><a class="btn" href="{_views().e(back)}">返回候选分析卡</a> · '
                         '<a class="btn" href="/demands">返回队列</a></p></section>', error=str(exc))
    try:
        body = render_new_form(svc, run_id=run_id, item_key=item_key, video_id=video_id, form=form, error="")
    except core.DemandError as exc:
        body = f'<section class="card"><div class="notice notice-warn">{_views().e(str(exc))}</div><p><a class="btn" href="/demands">返回队列</a></p></section>'
    return _page(app, "建立单条需求", body)


def _post_create(app, _groups, _query, form):
    svc = _service(app)
    try:
        demand, created = svc.create(form)
    except core.DemandError as exc:
        run_id, item_key, video_id = (_form_str(form, k) for k in ("run_id", "item_key", "video_id"))
        try:
            body = render_new_form(svc, run_id=run_id, item_key=item_key, video_id=video_id, form=form, error=str(exc))
        except core.DemandError:
            body = f'<section class="card"><div class="notice notice-warn">{_views().e(str(exc))}</div></section>'
        return _page(app, "建立单条需求", body, error=str(exc))
    msg = "已建立需求并进入待核实" if created else "相同需求已存在，未重复建立"
    analysis_id = _form_str(form, "analysis_id")
    if analysis_id:
        # P0 批量分析：需求已确认建立，回到候选页由运营确认后再挂引用（这里不自动挂）
        msg += "；请回到候选分析卡确认是否把这条评论挂为引用"
        return _redirect(f"/analysis/candidates/{analysis_id}?"
                         + urlencode({"msg": msg, "demand_id": demand["demand_id"]}))
    return _redirect(f"/demands/{demand['demand_id']}?{urlencode({'msg': msg})}")


def _get_detail(app, groups, query, _form):
    svc = _service(app)
    try:
        demand = svc.demands.get(groups[0])
    except core.DemandError as exc:
        return _page(app, "单条需求", '<p class="muted">记录不存在。</p>', error=str(exc))
    if svc.is_hidden(demand):
        return _page(app, "单条需求", '<p class="muted">记录不存在。</p>',
                     error="纯回放模式（--replay）不展示真实来源的单条需求记录")
    svc.purge_expired()
    demand = svc.for_display(svc.demands.get(groups[0]))
    return _page(app, f"单条需求 · {demand['title']}", render_detail(svc, demand),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _post_action(app, groups, _query, form):
    svc = _service(app)
    demand_id, action = groups
    reason = _form_str(form, "reason")
    token = _form_str(form, TOKEN_FIELD).strip()
    if not token.isdigit():  # 正常入口的写操作必须带页面版本号，缺令牌等于跳过并发保护
        return _redirect(f"/demands/{demand_id}?{urlencode({'err': '页面缺少版本号，本次写入未生效；请刷新后重试'})}")
    token = int(token)
    try:
        svc.demands.get(demand_id)
        if action == "edit":
            svc.edit(demand_id, form)
            msg = "已保存编辑"
        elif action == "note":
            svc.note(demand_id, reason, expected_version=token)
            msg = "已保存复核备注"
        elif action == "archive":
            svc.archive(demand_id, reason, expected_version=token)
            msg = "已归档：不进跟进队列与商机 KPI，未触发任何商业动作"
        elif action == "reopen":
            svc.reopen(demand_id, reason, expected_version=token)
            msg = "已恢复为待核实"
        elif action == "assess":
            svc.assess(demand_id, form, expected_version=token)
            msg = "已保存收益估算"
        else:
            due = _form_str(form, "due_in_days", "7") or "7"
            _, created = svc.forward(
                demand_id, owner=_form_str(form, "owner"), question=_form_str(form, "question"),
                due_in_days=int(due) if due.isdigit() else 7, expected_version=token,
            )
            msg = "已转入验证并打开任务" if created else "该需求已转入验证，返回原任务（未重复建立）"
    except core.DemandError as exc:
        return _redirect(f"/demands/{demand_id}?{urlencode({'err': str(exc)})}")
    return _redirect(f"/demands/{demand_id}?{urlencode({'msg': msg})}")


def _mount(app) -> None:
    # 未挂工作台（路径 A 演示、--read-only、回放夹具）时没有路径 B 的库：不建服务，也不注册路由
    if app.workbench is None:
        return
    # P1 评论取证服务按契约读取 app.youtube_api_key_file：只读透传工作台的受信密钥文件配置
    app.youtube_api_key_file = getattr(app.workbench, "youtube_api_key_file", None)
    # 工作台启动与定期的到期清理顺带清理单条需求表与评论取证表（评论模块按契约联动）
    svc = _service(app)
    hooks = getattr(app.workbench, "youtube_purge_hooks", None)
    if hooks is not None and not any(getattr(h, "__name__", "") == "purge_expired" for h in hooks):
        hooks.append(svc.purge_expired)
    app.add_route("GET", QUEUE_ROUTE, _get_queue)
    app.add_route("GET", NEW_ROUTE, _get_new)
    app.add_route("POST", QUEUE_ROUTE, _post_create)
    app.add_route("GET", DETAIL_ROUTE, _get_detail)
    app.add_route("POST", ACTION_ROUTE, _post_action)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
