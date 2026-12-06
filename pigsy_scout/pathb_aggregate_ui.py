"""路径 B · P1 跨视频需求聚合页面：需求组列表、证据与身份、规格冲突、人工拆分与词表。

路由：
- GET  /pathb/aggregate?scout_id=&data_class=            聚合结果（每次读取现算）
- POST /pathb/aggregate/split                            把一条证据拆到指定组（须填理由与操作人）
- POST /pathb/aggregate/restore                          撤销该证据的人工拆分
- POST /pathb/aggregate/lexicon                          保存该 Scout 的产品/用途词表（版本递增）
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

from . import pathb_aggregate as core

PAGE_ROUTE = r"^/pathb/aggregate$"
SPLIT_ROUTE = r"^/pathb/aggregate/split$"
RESTORE_ROUTE = r"^/pathb/aggregate/restore$"
LEXICON_ROUTE = r"^/pathb/aggregate/lexicon$"
DATA_CLASSES = (("operational", "真实接口数据"), ("recorded", "录制样本"), ("simulated", "模拟数据"))
DECISIONS = (("review", "优先复核"), ("hold", "待补证"), ("exclude", "排除"))


def aggregate_url(scout_id: str = "", **extra) -> str:
    params = {"scout_id": scout_id, **{k: v for k, v in extra.items() if v}}
    return f"/pathb/aggregate?{urlencode(params)}"


def _views():
    from . import webviews

    return webviews


def _form_str(form: dict, key: str, default: str = "") -> str:
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def _service(app) -> core.PathBAggregateService:
    svc = getattr(app, "pathb_aggregate", None)
    if svc is None:
        svc = core.PathBAggregateService(app.workbench)
        app.pathb_aggregate = svc
    return svc


def _page(app, title: str, body: str, *, notice: str = "", error: str = ""):
    return 200, "text/html; charset=utf-8", _views().render_page(
        title, body, active_tab="pathb-aggregate", notice=notice, error=error,
        sourcebar_html=app._sourcebar_html(),
    ).encode("utf-8")


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode("utf-8")


def _identity_badge(member: dict) -> str:
    e = _views().e
    cls = member["identity_class"]
    if member.get("is_copy"):
        return '<span class="tag tag-muted" title="与更早一条视频里的长文相同或互相包含，按转载/复制处理，不另计表达者">转载/复制</span>'
    if cls == "channel":
        return '<span class="tag tag-pass">独立表达者</span>'
    if cls == "name":
        return f'<span class="tag tag-warn" title="评论接口未返回作者频道 ID，同名不保证同人">仅显示名</span>'
    return '<span class="tag tag-muted" title="无作者频道 ID 且未显示昵称">身份未知</span>'


def _member_row(m: dict, scout_id: str, data_class: str, decision: str = "review") -> str:
    e = _views().e
    override = m.get("override")
    basis = "、".join(m["matched_product"] + m["matched_use"]) or "词表未命中"
    if override:
        basis += f'；<span class="tag tag-warn">人工改组</span> 原自动归组「{e(override["auto_label"])}」，理由：{e(override["reason"])}（{e(override["by"])}）'
    back = aggregate_url(scout_id, data_class=data_class, decision=decision)  # 操作后回到当前结论视图
    actions = (
        '<form method="post" action="/pathb/aggregate/split" style="display:flex;gap:4px;flex-wrap:wrap;margin-top:4px">'
        f'<input type="hidden" name="scout_id" value="{e(scout_id)}">'
        f'<input type="hidden" name="data_class" value="{e(data_class)}">'
        f'<input type="hidden" name="evidence_key" value="{e(m["evidence_key"])}">'
        f'<input type="hidden" name="back" value="{e(back)}">'
        '<input type="text" name="group_label" maxlength="60" placeholder="目标组名称" required>'
        '<input type="text" name="reason" maxlength="300" placeholder="拆分/改组理由" required>'
        '<input type="text" name="by" maxlength="40" placeholder="操作人" required>'
        '<button type="submit" class="btn btn-sm">拆分 / 改组</button>'
        '</form>'
    )
    if override:
        actions += (
            '<form method="post" action="/pathb/aggregate/restore" style="margin-top:4px">'
            f'<input type="hidden" name="scout_id" value="{e(scout_id)}">'
            f'<input type="hidden" name="data_class" value="{e(data_class)}">'
            f'<input type="hidden" name="evidence_key" value="{e(m["evidence_key"])}">'
            f'<input type="hidden" name="back" value="{e(back)}">'
            '<button type="submit" class="btn btn-sm btn-ghost">撤销人工改组</button>'
            '</form>'
        )
    return (
        f'<tr data-evidence-key="{e(m["evidence_key"])}">'
        f'<td>{_identity_badge(m)}<div>{e(m["author_display"] or "—")}</div></td>'
        f'<td><a href="{e(m["evidence_url"])}" target="_blank" rel="noopener noreferrer">评论证据</a> · '
        f'<a href="{e(m["video_url"])}" target="_blank" rel="noopener noreferrer">视频</a>'
        f'<div class="muted">视频 <code>{e(m["video_id"])}</code> · 发布 {e((m["published_at"] or "")[:10] or "—")} · '
        f'入池 {e((m["analyzed_at"] or "")[:10] or "—")}</div>'
        f'<div class="muted">来源运行：{e("、".join(m["run_ids"]))}</div></td>'
        f'<td>{e(m["excerpt"])}</td>'
        f'<td class="muted">{basis}</td>'
        f'<td>{e(m["spec_signature"] or "—")}</td>'
        f'<td>{actions}</td>'
        f'</tr>'
    )


def render_groups(view: dict, *, data_class: str) -> str:
    e = _views().e
    scout_id = view["scout_id"]
    totals = view["totals"]
    excluded = view["excluded"]
    access_rows = "".join(
        f'<li>{e(reason)}：<strong>{count}</strong> 条</li>' for reason, count in sorted(excluded["access"].items())
    )
    head = (
        f'<section class="card" id="aggregate-summary">'
        f'<h2 style="margin-top:0">{e(view["scout_name"])} · 跨视频需求聚合</h2>'
        f'<p class="muted" id="aggregate-meta">数据类别：{e(dict(DATA_CLASSES).get(data_class, data_class))} · '
        f'只取结论为「{e(view["decision_label"])}」的评论候选 · 覆盖运行 {len(view["runs_covered"])} 次 · '
        f'词表版本 v{view["lexicon_version"]} · 生成时间 {e(view["generated_at"])}（每次打开现算）</p>'
        f'<p id="aggregate-totals">需求组 <strong>{totals["groups"]}</strong> · 证据 <strong>{totals["evidence"]}</strong> 条 · '
        f'视频 <strong>{totals["videos"]}</strong> 个 · 视频所属频道 <strong>{totals["video_channels"]}</strong> 个 · '
        f'独立表达者 <strong>{totals["expressers"]}</strong> 人（按作者频道 ID 去重）· '
        f'仅显示名 <strong>{totals["name_only"]}</strong> 个（单列，不计入）· '
        f'身份未知 <strong>{totals["unknown_identity"]}</strong> 条（单列）· '
        f'转载/复制 <strong>{totals.get("copies", 0)}</strong> 条（不另计表达者）· '
        f'规格冲突 <strong>{totals["spec_conflicts"]}</strong> 组</p>'
        f'<p class="muted">同一评论在不同运行、不同命中词或重跑中重复出现 {len(view["duplicates"])} 次，只计 1 条证据、1 个表达者。'
        f'未进入聚合：其他结论 {excluded["by_decision"]} 条，其他数据类别 {excluded["other_data_class"]} 条，'
        f'已有归档引用 {excluded.get("archived", 0)} 条。</p>'
        + (f'<div class="notice notice-warn" id="aggregate-excluded"><strong>按当前授权与期限排除：</strong><ul>{access_rows}</ul></div>'
           f'<p class="muted">撤权或到期后重新打开即重算，被排除的证据不再出现在任何组里。</p>' if access_rows else "")
        + (f'<div class="notice notice-info" id="aggregate-nolexicon">当前 Scout 还没有产品/用途词表，全部候选落在「未识别」。'
           f'请在下方填写词表后保存。</div>' if view["lexicon_empty"] else "")
        + f'<p class="muted">{e(view.get("funnel_note") or "")}。</p>'
        f'</section>'
    )
    if not view["groups"]:
        return head + '<section class="card" id="aggregate-empty"><p class="muted">没有可聚合的候选。</p></section>'
    cards = []
    for g in view["groups"]:
        sub_rows = []
        for sub in g["spec_subgroups"]:
            flag = ' <span class="tag tag-warn">与其他规格不同</span>' if g["spec_conflict"] and sub["spec"] != "规格未提及" else ""
            sub_rows.append(
                f'<tr><td>{e(sub["spec"])}{flag}</td><td>{sub["evidence_count"]}</td>'
                f'<td>{len({m["identity_key"] for m in sub["members"] if not m["is_copy"] and m["identity_class"] == "channel"})}</td></tr>'
            )
        name_only = "、".join(g["name_only"][:10]) + ("…" if len(g["name_only"]) > 10 else "")
        cards.append(
            f'<section class="card" id="group-{e(g["group_id"])}">'
            + (f'<p style="margin:4px 0"><a class="btn btn-sm" href="/pathb/supply?{urlencode({"scout_id": scout_id, "data_class": data_class, "decision": view["decision"]})}#supply-{e(g["group_id"])}">竞争与供给核对（本组）</a></p>'
               if g["product"] != core.UNLABELED else "")
            + f'<h3 style="margin-top:0">{e(g["product"])} · 用途：{e(g["use"])}</h3>'
            f'<p class="muted">证据 <strong>{g["evidence_count"]}</strong> 条 · 视频 {g["video_count"]} 个 · 视频所属频道 {g["video_channel_count"]} 个 · '
            f'独立表达者 <strong>{g["expressers"]}</strong> 人'
            + (f' · 仅显示名 {len(g["name_only"])} 个（{e(name_only)}）' if g["name_only"] else "")
            + (f' · 身份未知 {g["unknown_identity"]} 条' if g["unknown_identity"] else "")
            + (f' · 转载/复制 {g["copies"]} 条（不另计）' if g.get("copies") else "")
            + (f' · 人工改组 {g["manual_count"]} 条' if g["manual_count"] else "")
            + f'<br>归并依据：{e("、".join(g["basis"]) or "词表未命中（人工指定）")}</p>'
            + (f'<div class="notice notice-warn" id="spec-conflict-{e(g["group_id"])}">规格冲突：组内有 '
               f'{len([s for s in g["spec_subgroups"] if s["spec"] != "规格未提及"])} 种不同规格，已按规格分开，不合并计数。</div>'
               if g["spec_conflict"] else "")
            + '<table><thead><tr><th>规格</th><th>证据</th><th>独立表达者</th></tr></thead>'
            f'<tbody>{"".join(sub_rows)}</tbody></table>'
            + '<details><summary>查看证据与人工拆分</summary>'
            '<table><thead><tr><th>表达者</th><th>证据链接与时间</th><th>原文摘录</th><th>归并依据</th><th>规格</th><th>人工纠错</th></tr></thead>'
            f'<tbody>{"".join(_member_row(m, scout_id, data_class, view["decision"]) for m in g["members"])}</tbody></table></details>'
            f'</section>'
        )
    return head + "".join(cards)


def render_lexicon_form(scout_id: str, view: dict) -> str:
    e = _views().e
    return (
        '<section class="card" id="aggregate-lexicon"><h3 style="margin-top:0">归组词表（每行「标签: 关键词, 关键词」）</h3>'
        '<p class="muted">关键词按原文不区分大小写匹配。保存后版本递增，聚合结果立即重算；人工拆分不受词表变更影响。</p>'
        '<form method="post" action="/pathb/aggregate/lexicon">'
        f'<input type="hidden" name="scout_id" value="{e(scout_id)}">'
        f'<input type="hidden" name="back" value="{e(aggregate_url(scout_id, data_class=view["data_class"]))}">'
        '<div class="grid-2">'
        f'<label>产品词表<textarea name="product_text" rows="8" placeholder="木工夹具: jig, 夹具&#10;定位块: stop block">{e(core.lexicon_to_text(view["lexicon"]["product"]))}</textarea></label>'
        f'<label>用途词表<textarea name="use_text" rows="8" placeholder="桌面收纳: desk, desktop&#10;收纳整理: storage, organize">{e(core.lexicon_to_text(view["lexicon"]["use"]))}</textarea></label>'
        f'</div><label>操作人<input type="text" name="by" maxlength="40" required></label>'
        '<button type="submit" class="btn btn-primary">保存词表</button></form></section>'
    )


def render_body(app, view: dict, *, data_class: str) -> str:
    e = _views().e
    scouts = app.workbench.list_scouts()
    opts = "".join(
        f'<option value="{e(s["scout_id"])}"{" selected" if s["scout_id"] == view["scout_id"] else ""}>{e(s["name"])}</option>'
        for s in scouts
    )
    class_opts = "".join(
        f'<option value="{code}"{" selected" if code == data_class else ""}>{e(label)}</option>' for code, label in DATA_CLASSES
    )
    dec_opts = "".join(
        f'<option value="{code}"{" selected" if code == view["decision"] else ""}>{e(label)}</option>' for code, label in DECISIONS
    )
    toolbar = (
        '<form method="get" action="/pathb/aggregate" class="inline-form" id="aggregate-toolbar">'
        f'<select name="scout_id">{opts}</select>'
        f'<select name="data_class" aria-label="数据类别">{class_opts}</select>'
        f'<select name="decision" aria-label="候选结论">{dec_opts}</select>'
        '<button type="submit" class="btn">查看聚合</button></form>'
    )
    body = (
        '<section class="card"><h1 style="margin:0 0 8px;font-size:20px">路径 B · 跨视频需求聚合</h1>'
        f'{toolbar}</section>'
        + render_groups(view, data_class=data_class)
        + render_lexicon_form(view["scout_id"], view)
    )
    return body


def _get_page(app, _groups, query, _form):
    svc = _service(app)
    wb = app.workbench
    scouts = wb.list_scouts()
    scout_id = _form_str(query, "scout_id").strip() or (scouts[0]["scout_id"] if scouts else "")
    data_class = _form_str(query, "data_class") or "operational"
    if data_class not in dict(DATA_CLASSES):
        data_class = "operational"
    if not scout_id:
        return _page(app, "跨视频需求聚合", '<section class="card"><p class="muted">还没有 Scout。</p></section>',
                     notice=str(query.get("msg") or ""), error=str(query.get("err") or ""))
    try:
        view = svc.aggregate(scout_id, data_class=data_class, decision=_form_str(query, "decision") or "review")
    except core.AggregateError as exc:
        return _page(app, "跨视频需求聚合", f'<section class="card"><div class="notice notice-danger">{_views().e(str(exc))}</div></section>',
                     error=str(query.get("err") or ""))
    return _page(app, "跨视频需求聚合", render_body(app, view, data_class=data_class),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _back(form: dict, scout_id: str, data_class: str) -> str:
    back = _form_str(form, "back").strip()
    return back if back.startswith("/pathb/aggregate?") else core_url(scout_id, data_class)


def core_url(scout_id: str, data_class: str) -> str:
    return aggregate_url(scout_id, data_class=data_class)


def _post_split(app, _groups, _query, form):
    svc = _service(app)
    scout_id = _form_str(form, "scout_id").strip()
    data_class = _form_str(form, "data_class").strip() or "operational"
    back = _back(form, scout_id, data_class)
    try:
        svc.split(
            scout_id, _form_str(form, "evidence_key").strip(), group_label=_form_str(form, "group_label"),
            reason=_form_str(form, "reason"), by=_form_str(form, "by"),
        )
    except core.AggregateError as exc:
        return _redirect(f"{back}&{urlencode({'err': str(exc)})}")
    return _redirect(f"{back}&{urlencode({'msg': '已拆分 / 改组并重算'})}")


def _post_restore(app, _groups, _query, form):
    svc = _service(app)
    scout_id = _form_str(form, "scout_id").strip()
    data_class = _form_str(form, "data_class").strip() or "operational"
    back = _back(form, scout_id, data_class)
    try:
        svc.restore(scout_id, _form_str(form, "evidence_key").strip(), data_class=data_class)
    except core.AggregateError as exc:
        return _redirect(f"{back}&{urlencode({'err': str(exc)})}")
    return _redirect(f"{back}&{urlencode({'msg': '已撤销人工改组并重算'})}")


def _post_lexicon(app, _groups, _query, form):
    svc = _service(app)
    scout_id = _form_str(form, "scout_id").strip()
    data_class = _form_str(form, "data_class").strip() or "operational"
    back = _back(form, scout_id, data_class)
    try:
        lexicon = svc.save_lexicon(
            scout_id, _form_str(form, "product_text"), _form_str(form, "use_text"), by=_form_str(form, "by"),
        )
    except core.AggregateError as exc:
        return _redirect(f"{back}&{urlencode({'err': str(exc)})}")
    return _redirect(f"{back}&{urlencode({'msg': f'词表已保存为 v{lexicon["version"]}'})}")


def _mount(app) -> None:
    if app.workbench is None:
        return
    _service(app)
    app.add_route("GET", PAGE_ROUTE, _get_page)
    app.add_route("POST", SPLIT_ROUTE, _post_split)
    app.add_route("POST", RESTORE_ROUTE, _post_restore)
    app.add_route("POST", LEXICON_ROUTE, _post_lexicon)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
