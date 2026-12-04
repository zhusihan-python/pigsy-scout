"""路径 B P1 · YouTube 公开评论取证 Web UI。

通过 web.register_web_extension 注册（不修改共享文件）：
- GET  /youtube/comments          只读展示该命中视频的评论取证页（不发起外部网络请求）
- POST /youtube/comments/fetch    手动分页读取公开顶层评论（commentThreads.list）
- POST /youtube/comments/replies  手动展开/分页读取某条顶层评论下的回复（comments.list）
- POST /youtube/comments/cite     将具体评论挂入该视频的一项单条需求（幂等去重）
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

from . import pathb_comments as core

PAGE_ROUTE = r"^/youtube/comments$"
FETCH_ROUTE = r"^/youtube/comments/fetch$"
REPLIES_ROUTE = r"^/youtube/comments/replies$"
CITE_ROUTE = r"^/youtube/comments/cite$"


def _views():
    from . import webviews

    return webviews


def _service(app) -> core.PathBCommentService:
    svc = getattr(app, "pathb_comments", None)
    if svc is None:
        svc = core.PathBCommentService(
            app.workbench,
            key_file=getattr(app, "youtube_api_key_file", None),
        )
        app.pathb_comments = svc
    return svc


def _form_str(form: dict, key: str, default: str = "") -> str:
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode("utf-8")


def _page(app, title: str, body: str, *, notice: str = "", error: str = ""):
    v = _views()
    return 200, "text/html; charset=utf-8", v.render_page(
        title,
        body,
        active_tab="scouts",
        sourcebar_html=app._sourcebar_html(),
        notice=notice,
        error=error,
    ).encode("utf-8")


def comments_url(run_id: str, item_key: str, video_id: str, *, demand_id: str = "", msg: str = "", err: str = "") -> str:
    params: dict[str, str] = {"run_id": run_id, "item_key": item_key, "video_id": video_id}
    if demand_id:
        params["demand_id"] = demand_id
    if msg:
        params["msg"] = msg
    if err:
        params["err"] = err
    return f"/youtube/comments?{urlencode(params)}"


def _status_badge(status: str) -> str:
    v = _views()
    kind = {
        core.STATUS_IDLE: "grey",
        core.STATUS_OK: "green",
        core.STATUS_EMPTY: "amber",
        core.STATUS_DISABLED: "amber",
        core.STATUS_UNAUTHORIZED: "red",
        core.STATUS_QUOTA: "red",
        core.STATUS_RATE_LIMITED: "amber",
        core.STATUS_ERROR: "red",
        core.STATUS_PURGED: "grey",
    }.get(status, "grey")
    return v.badge(core.STATUS_LABELS.get(status, status), kind)


def _render_citation_item(c: dict) -> str:
    v = _views()
    e = v.e
    creator_tag = f' {v.badge("博主回复", "purple")}' if c.get("is_creator_reply") else ""
    reply_tag = f' {v.badge("回复", "grey")}' if c.get("is_reply") else f' {v.badge("顶层", "grey")}'
    if c.get("purged_at"):
        content = f'<div class="muted">（快照已于 {e(c["purged_at"])} 到期清理，YouTube API 原文已删除）</div>'
    elif c.get("redacted_reason"):
        content = f'<div class="muted">（{e(c["redacted_reason"])}）</div>'
    else:
        content = (
            f'<div><strong>{e(c.get("author_display") or "匿名用户")}</strong></div>'
            f'<div class="wrap" style="margin-top:4px">{e(c.get("text_excerpt") or "")}</div>'
        )
    note_html = f'<div class="muted" style="margin-top:4px">运营备注：{e(c["note"])}</div>' if c.get("note") else ""
    return (
        f'<li data-citation-id="{e(c["citation_id"])}" style="margin-bottom:10px;padding:8px;border:1px solid #e2e8f0;border-radius:6px">'
        f'<div>{reply_tag}{creator_tag} '
        f'<a href="{e(c.get("comment_url") or "")}" target="_blank" rel="noopener noreferrer">原帖链接</a> · '
        f'<span class="mono muted">发布于 {e(c.get("published_at") or "未知")} · 引用 ID {e(c["citation_id"])}</span></div>'
        f'{content}{note_html}</li>'
    )


def render_demand_citations_section(app_or_wb, demand: dict) -> str:
    """供主 worker 在单条需求详情页（/demands/<id>）直接嵌入已挂入评论区块。"""
    v = _views()
    e = v.e
    if hasattr(app_or_wb, "workbench"):
        svc = _service(app_or_wb)
    else:
        svc = core.PathBCommentService(app_or_wb)
    citations = svc.list_citations_for_demand(demand["demand_id"])
    url = comments_url(
        demand["run_id"], demand["item_key"], demand["video_id"], demand_id=demand["demand_id"],
    )
    items_html = (
        f'<ul style="list-style:none;padding-left:0">{"".join(_render_citation_item(c) for c in citations)}</ul>'
        if citations
        else '<p class="muted">尚未挂入任何 YouTube 公开评论证据。</p>'
    )
    return (
        '<section class="card" id="demand-comment-citations">'
        '<div class="card-head"><h3>已挂入的 YouTube 公开评论证据</h3>'
        '<span class="sub">公开评论仅作为受众信号证据，不构成买家确认；随来源快照到期自动清理原文。</span></div>'
        f'{items_html}'
        f'<div class="form-actions"><a class="btn" href="{e(url)}">去该视频进行评论取证</a></div>'
        '</section>'
    )


def _render_cite_form(
    *,
    run_id: str,
    item_key: str,
    video_id: str,
    comment_id: str,
    demands: list[dict],
    selected_demand_id: str,
    disabled: bool,
) -> str:
    v = _views()
    e = v.e
    if not demands:
        new_url = f"/demands/new?{urlencode({'run_id': run_id, 'item_key': item_key, 'video_id': video_id})}"
        return f'<div class="muted" style="margin-top:6px">该视频尚未建立单条需求，<a href="{e(new_url)}">先建立需求</a>后再挂入此评论。</div>'
    if disabled:
        return ""
    opts = "".join(
        f'<option value="{e(d["demand_id"])}"{" selected" if d["demand_id"] == selected_demand_id else ""}>'
        f'{e(d["title"])}（{e(d["demand_id"])}）</option>'
        for d in demands
    )
    return (
        f'<form method="post" action="/youtube/comments/cite" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;align-items:center">'
        f'<input type="hidden" name="run_id" value="{e(run_id)}">'
        f'<input type="hidden" name="item_key" value="{e(item_key)}">'
        f'<input type="hidden" name="video_id" value="{e(video_id)}">'
        f'<input type="hidden" name="comment_id" value="{e(comment_id)}">'
        f'<select name="demand_id" required>{opts}</select>'
        f'<input type="text" name="note" maxlength="500" placeholder="可选：引用说明（为什么这条评论支持该需求）" style="min-width:220px">'
        f'<button type="submit" class="btn btn-sm">挂入此需求</button>'
        f'</form>'
    )


def render_comments_page(state: dict, *, selected_demand_id: str = "") -> str:
    v = _views()
    e = v.e
    run = state["run"]
    item = state["item"]
    video = state["video"]
    fetch = state["fetch"]
    threads = state["threads"]
    citations = state["citations"]
    demands = state["demands"]
    run_id = run["run_id"]
    item_key = item["item_key"]
    video_id = video["video_id"]

    status = fetch["status"] if fetch else (core.STATUS_PURGED if state["expired"] else core.STATUS_IDLE)
    can_fetch = (not state["replay_only"]) and bool(state["auth_check"]["allowed"]) and (not state["expired"])

    banners: list[str] = []
    if state["replay_only"]:
        banners.append('<div class="notice notice-warn">当前处于纯回放模式（--replay）：禁止发起真实 YouTube 评论请求，且不展示真实缓存评论原文。</div>')
    elif not state["auth_check"]["allowed"]:
        banners.append(
            f'<div class="notice notice-warn">来源授权未通过（{e(state["auth_check"]["status"])}）：'
            f'{e(state["auth_check"]["reason"])}。已阻断真实访问并隐藏缓存原文。</div>'
        )
    elif state["expired"]:
        banners.append(
            f'<div class="notice notice-warn">来源快照已到期（expires_at={e(state["expires_at"])}），'
            'YouTube API 评论原文已实际清理。</div>'
        )
    if not state["key_status"]["configured"]:
        banners.append(f'<div class="notice notice-warn">{e(state["key_status"]["reason"])}</div>')
    if fetch and fetch.get("error_message"):
        banners.append(f'<div class="notice notice-warn">最近一次读取状态：{e(fetch["error_message"])}</div>')

    pages_fetched = fetch["pages_fetched"] if fetch else 0
    top_cnt = fetch["top_level_count"] if fetch else 0
    rep_cnt = fetch["reply_count"] if fetch else 0
    next_token = (fetch.get("next_page_token") or "") if fetch else ""
    truncated_text = "有下一页（未读完）" if (fetch and fetch.get("truncated")) else ("已读到末尾" if pages_fetched > 0 else "尚未读取")
    last_fetched = (fetch.get("last_fetched_at") or "—") if fetch else "—"

    controls = ""
    if can_fetch:
        next_btn = (
            f'<form method="post" action="/youtube/comments/fetch" style="display:inline">'
            f'<input type="hidden" name="run_id" value="{e(run_id)}">'
            f'<input type="hidden" name="item_key" value="{e(item_key)}">'
            f'<input type="hidden" name="video_id" value="{e(video_id)}">'
            f'<input type="hidden" name="demand_id" value="{e(selected_demand_id)}">'
            f'<input type="hidden" name="page_token" value="{e(next_token)}">'
            f'<button type="submit" class="btn btn-primary" id="btn-fetch-next">继续读取下一页评论</button></form>'
            if next_token
            else ""
        )
        controls = (
            '<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">'
            f'<form method="post" action="/youtube/comments/fetch" style="display:inline">'
            f'<input type="hidden" name="run_id" value="{e(run_id)}">'
            f'<input type="hidden" name="item_key" value="{e(item_key)}">'
            f'<input type="hidden" name="video_id" value="{e(video_id)}">'
            f'<input type="hidden" name="demand_id" value="{e(selected_demand_id)}">'
            f'<input type="hidden" name="max_results" value="20">'
            f'<button type="submit" class="btn" id="btn-fetch-first">{"刷新第 1 页评论" if pages_fetched else "读取第 1 页公开评论"}</button></form>'
            f'{next_btn}'
            f'<a class="btn" href="/runs/{e(run_id)}/items/{quote(item_key, safe="")}">返回候选</a>'
            '</div>'
        )

    thread_cards: list[str] = []
    for t in threads:
        creator_badge = f' {v.badge("博主", "purple")}' if t.get("is_creator_reply") else ""
        replies_html_parts: list[str] = []
        for rep in t.get("replies") or []:
            rep_creator = f' {v.badge("博主回复", "purple")}' if rep.get("is_creator_reply") else ""
            replies_html_parts.append(
                f'<div data-comment-id="{e(rep["comment_id"])}" style="margin:6px 0 0 20px;padding:8px;border-left:3px solid #cbd5e1;background:#f8fafc">'
                f'<div><strong>{e(rep["author_display"])}</strong>{rep_creator} · '
                f'<a href="{e(rep["comment_url"])}" target="_blank" rel="noopener noreferrer">原帖</a> · '
                f'<span class="mono muted">{e(rep["published_at"])} · 赞 {rep["like_count"]}</span></div>'
                f'<div class="wrap" style="margin-top:4px">{e(rep["text_original"])}</div>'
                f'{_render_cite_form(run_id=run_id, item_key=item_key, video_id=video_id, comment_id=rep["comment_id"], demands=demands, selected_demand_id=selected_demand_id, disabled=not can_fetch)}'
                f'</div>'
            )
        rep_hint = int(t.get("reply_count_hint") or 0)
        rep_fetched = int(t.get("replies_fetched_count") or 0)
        rep_next = str(t.get("replies_next_page_token") or "")
        expand_btn = ""
        if can_fetch and (rep_hint > rep_fetched or rep_next):
            expand_btn = (
                f'<form method="post" action="/youtube/comments/replies" style="display:inline;margin-left:8px">'
                f'<input type="hidden" name="run_id" value="{e(run_id)}">'
                f'<input type="hidden" name="item_key" value="{e(item_key)}">'
                f'<input type="hidden" name="video_id" value="{e(video_id)}">'
                f'<input type="hidden" name="demand_id" value="{e(selected_demand_id)}">'
                f'<input type="hidden" name="parent_id" value="{e(t["comment_id"])}">'
                f'<input type="hidden" name="page_token" value="{e(rep_next)}">'
                f'<button type="submit" class="btn btn-sm">{"继续展开回复" if rep_next else f"展开回复（已读 {rep_fetched}/{rep_hint}）"}</button></form>'
            )
        thread_cards.append(
            f'<div class="card" data-comment-id="{e(t["comment_id"])}" style="margin-bottom:10px">'
            f'<div><strong>{e(t["author_display"])}</strong>{creator_badge} · '
            f'<a href="{e(t["comment_url"])}" target="_blank" rel="noopener noreferrer">原帖链接</a> · '
            f'<span class="mono muted">{e(t["published_at"])} · 赞 {t["like_count"]} · 回复数提示 {rep_hint}</span>{expand_btn}</div>'
            f'<div class="wrap" style="margin-top:6px">{e(t["text_original"])}</div>'
            f'{_render_cite_form(run_id=run_id, item_key=item_key, video_id=video_id, comment_id=t["comment_id"], demands=demands, selected_demand_id=selected_demand_id, disabled=not can_fetch)}'
            f'{"".join(replies_html_parts)}'
            f'</div>'
        )

    if not thread_cards:
        empty_msg = state["redact_reason"] or (
            "该视频公开评论数为 0。" if status == core.STATUS_EMPTY else "尚未读取公开评论，点击上方按钮按页读取。"
        )
        threads_section = f'<p class="muted">{e(empty_msg)}</p>'
    else:
        threads_section = "".join(thread_cards)

    cited_section = (
        f'<ul style="list-style:none;padding-left:0">{"".join(_render_citation_item(c) for c in citations)}</ul>'
        if citations
        else '<p class="muted">本视频暂未挂入任何评论到单条需求。</p>'
    )

    return (
        '<section class="card" id="youtube-comments-header">'
        f'<div class="card-head"><h2>YouTube 公开评论取证 · {_status_badge(status)}</h2>'
        '<span class="sub">仅只读拉取公开评论作为受众信号证据，不构成买家确认，不对外联系博主。</span></div>'
        f'<div class="notice notice-info"><strong>视频：</strong>'
        f'<a href="{e(video.get("url") or "")}" target="_blank" rel="noopener noreferrer">{e(video.get("title") or video_id)}</a> '
        f'· 频道 <strong>{e(item.get("display_name") or item_key)}</strong> '
        f'<span class="mono muted">（run={e(run_id)} · snapshot={e(state["snapshot_id"])} · expires={e(state["expires_at"])}）</span></div>'
        f'{"".join(banners)}'
        f'<p class="mono muted">已读页数：{pages_fetched} · 顶层评论：{top_cnt} · 回复：{rep_cnt} · '
        f'分页状态：{e(truncated_text)} · 最近读取：{e(last_fetched)}</p>'
        f'{controls}</section>'
        f'<section class="card" id="youtube-comments-list"><h3>已读公开评论与回复</h3>{threads_section}</section>'
        f'<section class="card" id="youtube-comments-citations"><h3>本视频已挂入需求的评论</h3>{cited_section}</section>'
    )


def _get_page(app, _groups, query, _form):
    svc = _service(app)
    run_id = _form_str(query, "run_id")
    item_key = _form_str(query, "item_key")
    video_id = _form_str(query, "video_id")
    demand_id = _form_str(query, "demand_id")
    try:
        state = svc.get_view_state(run_id, item_key, video_id)
    except core.CommentError as exc:
        return _page(app, "YouTube 评论取证", '<p class="muted">无法打开评论取证页。</p>', error=str(exc))
    return _page(
        app,
        f"YouTube 评论取证 · {video_id}",
        render_comments_page(state, selected_demand_id=demand_id),
        notice=_form_str(query, "msg"),
        error=_form_str(query, "err"),
    )


def _post_fetch(app, _groups, _query, form):
    svc = _service(app)
    run_id = _form_str(form, "run_id")
    item_key = _form_str(form, "item_key")
    video_id = _form_str(form, "video_id")
    demand_id = _form_str(form, "demand_id")
    page_token = _form_str(form, "page_token")
    order = _form_str(form, "order", "relevance") or "relevance"
    raw_max = _form_str(form, "max_results", str(core.DEFAULT_MAX_RESULTS))
    max_results = int(raw_max) if raw_max.isdigit() else core.DEFAULT_MAX_RESULTS
    try:
        res = svc.fetch_top_level_page(
            run_id, item_key, video_id, page_token=page_token, max_results=max_results, order=order,
        )
        msg = f"已读取本页 {res['fetched_in_page']} 条公开评论/回复（累计顶层 {res['fetch']['top_level_count']} 条）"
    except core.CommentError as exc:
        return _redirect(comments_url(run_id, item_key, video_id, demand_id=demand_id, err=str(exc)))
    return _redirect(comments_url(run_id, item_key, video_id, demand_id=demand_id, msg=msg))


def _post_replies(app, _groups, _query, form):
    svc = _service(app)
    run_id = _form_str(form, "run_id")
    item_key = _form_str(form, "item_key")
    video_id = _form_str(form, "video_id")
    demand_id = _form_str(form, "demand_id")
    parent_id = _form_str(form, "parent_id")
    page_token = _form_str(form, "page_token")
    raw_max = _form_str(form, "max_results", str(core.DEFAULT_MAX_RESULTS))
    max_results = int(raw_max) if raw_max.isdigit() else core.DEFAULT_MAX_RESULTS
    try:
        res = svc.fetch_replies_page(
            run_id, item_key, video_id, parent_id, page_token=page_token, max_results=max_results,
        )
        msg = f"已展开回复 {res['fetched_in_page']} 条"
    except core.CommentError as exc:
        return _redirect(comments_url(run_id, item_key, video_id, demand_id=demand_id, err=str(exc)))
    return _redirect(comments_url(run_id, item_key, video_id, demand_id=demand_id, msg=msg))


def _post_cite(app, _groups, _query, form):
    svc = _service(app)
    run_id = _form_str(form, "run_id")
    item_key = _form_str(form, "item_key")
    video_id = _form_str(form, "video_id")
    comment_id = _form_str(form, "comment_id")
    demand_id = _form_str(form, "demand_id")
    note = _form_str(form, "note")
    return_to = _form_str(form, "return_to", "comments")
    try:
        _, created = svc.cite_comment(run_id, item_key, video_id, comment_id, demand_id, note=note)
        msg = "已将该评论挂入需求" if created else "该评论已挂入此需求（幂等去重，未重复写入）"
    except core.CommentError as exc:
        if return_to == "demand" and demand_id:
            return _redirect(f"/demands/{demand_id}?{urlencode({'err': str(exc)})}")
        return _redirect(comments_url(run_id, item_key, video_id, demand_id=demand_id, err=str(exc)))
    if return_to == "demand" and demand_id:
        return _redirect(f"/demands/{demand_id}?{urlencode({'msg': msg})}")
    return _redirect(comments_url(run_id, item_key, video_id, demand_id=demand_id, msg=msg))


def _mount(app) -> None:
    app.add_route("GET", PAGE_ROUTE, _get_page)
    app.add_route("POST", FETCH_ROUTE, _post_fetch)
    app.add_route("POST", REPLIES_ROUTE, _post_replies)
    app.add_route("POST", CITE_ROUTE, _post_cite)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
