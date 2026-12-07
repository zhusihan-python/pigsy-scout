"""路径 B P0 · 批量分析与集成的页面接入。

通过 web.register_web_extension 注册（不改 web.py 的路由主体）：
- GET  /analysis                              待复核候选队列（按判定筛选）
- GET  /analysis/batches/<id>                 批次进度：逐视频进度、覆盖、限额、失败与重试
- POST /analysis/batches                      运行页多选命中视频后提交
- POST /analysis/batches/<id>/retry           只重试失败 / 跳过 / 未处理的视频
- GET  /analysis/candidates/<id>              候选详情：识别、六问卡、原帖、补证历史、关联需求
- POST /analysis/candidates/<id>/rescreen     人工补证后重算
- POST /analysis/candidates/<id>/link         转入既有单条需求并关联评论引用
- GET  /analysis/forum、POST /analysis/forum/rescreen   论坛条目的同一张分析卡
没有任何自动确认、外联、归档或恢复入口；全部页面是原生表单，禁用 JS 仍可提交。
"""

from __future__ import annotations

import sqlite3
from urllib.parse import quote, urlencode

from . import pathb_analysis as core
from . import pathb_comments as comments
from . import pathb_comments_ui
from . import pathb_demand as demand_mod

QUEUE_ROUTE = r"^/analysis$"
BATCH_ROUTE = r"^/analysis/batches$"
BATCH_ITEM_ROUTE = r"^/analysis/batches/(bat-[0-9a-f]{12})$"
BATCH_RETRY_ROUTE = r"^/analysis/batches/(bat-[0-9a-f]{12})/retry$"
CANDIDATE_ROUTE = r"^/analysis/candidates/(ana-[0-9a-f]{12})$"
RESCREEN_ROUTE = r"^/analysis/candidates/(ana-[0-9a-f]{12})/rescreen$"
LINK_ROUTE = r"^/analysis/candidates/(ana-[0-9a-f]{12})/link$"
FORUM_ROUTE = r"^/analysis/forum$"
FORUM_RESCREEN_ROUTE = r"^/analysis/forum/rescreen$"

DECISION_FILTERS = (
    ("", "全部"), ("review", "优先复核"), ("hold", "待补证"), ("exclude", "排除"),
)
_DECISION_BADGE = {"review": "green", "hold": "amber", "exclude": "grey"}
_STATUS_BADGE = {core.STATUS_CANDIDATE: "amber", core.STATUS_LINKED: "green", core.STATUS_ARCHIVED_CITED: "grey"}
_BATCH_BADGE = {
    core.BATCH_RUNNING: "blue", core.BATCH_DONE: "green", core.BATCH_PARTIAL: "amber", core.BATCH_INTERRUPTED: "red",
}
_VIDEO_BADGE = {core.VIDEO_PENDING: "grey", core.VIDEO_DONE: "green", core.VIDEO_FAILED: "red", core.VIDEO_SKIPPED: "grey"}
MAX_LISTED_VIDEOS = 300
MAX_LISTED_POSTS = 100


def _views():
    from . import webviews

    return webviews


def _service(app) -> core.PathBAnalysisService:
    svc = getattr(app, "pathb_analysis", None)
    if svc is None:
        comment_svc = getattr(app, "pathb_comments", None)
        if comment_svc is None:
            comment_svc = comments.PathBCommentService(
                app.workbench, key_file=getattr(app, "youtube_api_key_file", None),
            )
        svc = core.PathBAnalysisService(app.workbench, comment_svc=comment_svc)
        app.pathb_analysis = svc
    return svc


def _form_str(form: dict, key: str, default: str = "") -> str:
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode("utf-8")


def _page(app, title: str, body: str, *, notice: str = "", error: str = "", status: int = 200):
    v = _views()
    try:
        html = v.render_page(
            title, body, active_tab="scouts", sourcebar_html=app._sourcebar_html(), notice=notice, error=error,
        )
    except Exception as exc:  # noqa: BLE001 - 页面渲染出错要给出可见的 500，而不是让连接无声断开
        return _page(app, title, '<p class="muted">页面渲染失败。</p>', error=str(exc)[:300], status=500)
    return status, "text/html; charset=utf-8", html.encode("utf-8")


def _badge(text: str, kind: str) -> str:
    return _views().badge(text, kind)


def _decision_badge(decision: str) -> str:
    labels = {"review": "优先复核", "hold": "待补证", "exclude": "排除"}
    return _badge(labels.get(decision, decision or "未判定"), _DECISION_BADGE.get(decision, "grey"))


def _data_class_badge(data_class: str) -> str:
    return _badge("模拟数据" if data_class == "simulated" else "真实来源",
                  "purple" if data_class == "simulated" else "green")


def _safe_href(url: str) -> str:
    return url if isinstance(url, str) and url.startswith(("http://", "https://")) else ""


# ---------------------------------------------------------------- 运行页挂载块


def _video_read_state(svc, run_id: str, item_key: str, video_id: str) -> str:
    fetch = svc.comments.store.get_fetch(run_id, item_key, video_id)
    if not fetch:
        return "未读取"
    state = f"已读 {int(fetch.get('pages_fetched') or 0)} 页 · 顶层 {int(fetch.get('top_level_count') or 0)} · 回复 {int(fetch.get('reply_count') or 0)}"
    return state + (" · 有下一页" if fetch.get("truncated") else " · 已到末尾")


def _run_block_notice(run: dict, replay_only: bool) -> str:
    v = _views()
    summary = run.get("summary") or {}
    if replay_only:
        return '<div class="notice notice-warn">当前为纯回放模式（--replay）：不能提交真实 YouTube 评论批量分析，也不展示真实候选原文。</div>'
    if summary.get("auth_blocked"):
        return '<div class="notice notice-warn">来源授权已撤回：不列出命中视频，也不能提交批量分析。</div>'
    if summary.get("youtube_data_purged_at") or summary.get("youtube_data_expired") or (
        summary.get("expires_at") and comments.is_expired(summary["expires_at"])
    ):
        return '<div class="notice notice-warn">来源快照已到期：YouTube API 原始数据已清理，不能再提交批量分析。</div>'
    if run.get("status") != "succeeded":
        return '<div class="notice notice-warn">只有已完成的运行可以提交批量分析。</div>'
    return ""


def _youtube_block(run: dict, *, replay_only: bool, store=None) -> str:
    v = _views()
    e = v.e
    run_id = run["run_id"]
    notice = _run_block_notice(run, replay_only)
    videos: list[tuple[str, dict]] = []
    for item in run.get("items") or []:
        if item.get("final_outcome") != "pass":
            continue
        for video in item.get("matched_videos") or []:
            if video.get("video_id"):
                videos.append((item, video))
    listed = videos[:MAX_LISTED_VIDEOS]
    rows = "".join(
        f'<tr data-analysis-video="{e(video["video_id"])}">'
        f'<td><input type="checkbox" name="video" value="{e(core.encode_target(item["item_key"], video["video_id"]))}"></td>'
        f'<td>{e(item.get("display_name") or item.get("buyer") or item["item_key"])}<div class="muted mono">{e(item["item_key"])}</div></td>'
        f'<td><a href="{e(_safe_href(video.get("url")))}" target="_blank" rel="noopener noreferrer">{e(video.get("title") or video["video_id"])}</a>'
        f'<div class="muted mono">{e(video["video_id"])}</div></td>'
        f'<td class="mono">{e(video.get("published_at") or "—")}</td></tr>'
        for item, video in listed
    )
    more = f'<p class="muted">另有 {len(videos) - len(listed)} 条命中视频未列出。</p>' if len(videos) > len(listed) else ""
    page_opts = "".join(
        f'<option value="{n}"{" selected" if n == core.DEFAULT_PAGES else ""}>{n} 页（每页最多 100 条）</option>'
        for n in range(1, core.MAX_PAGES + 1)
    )
    form = (
        '<form method="post" action="/analysis/batches" id="analysis-batch-form">'
        f'<input type="hidden" name="run_id" value="{e(run_id)}">'
        f'<p class="sub">数量上限：一次最多选择 <strong>{core.MAX_VIDEOS}</strong> 个视频。分页预算：每个视频最多读取 '
        f'<select name="pages">{page_opts}</select>；已读页数达到预算的视频直接用已读数据分析，不再请求接口。'
        '最坏情况请求数 = 所选视频数 × 预算页数。</p>'
        '<table><thead><tr><th>选择</th><th>候选</th><th>命中视频</th><th>发布时间</th></tr></thead>'
        f'<tbody>{rows}</tbody></table>{more}'
        '<div class="form-actions"><button type="submit" class="btn btn-primary" id="btn-analysis-submit">分析所选视频</button></div>'
        '</form>'
    ) if not notice else ""
    return (
        '<section class="card" id="analysis-batch-block"><div class="card-head"><h2>批量评论分析（命中视频多选）</h2>'
        '<span class="sub">复用评论取证接口读取公开评论，逐条识别与价值筛选后生成待复核候选；'
        '公开评论只是受众信号，不是买家确认，不会自动确认、外联或建任务。</span></div>'
        f'{notice}{form}'
        f'<p><a class="btn" href="/analysis?run_id={e(run_id)}">查看本运行的待复核候选</a></p>'
        f'{_batch_table_html(store=store, run_id=run_id)}</section>'
    )


def _forum_block(run: dict, *, replay_only: bool) -> str:
    v = _views()
    e = v.e
    run_id = run["run_id"]
    notice = _run_block_notice(run, replay_only)
    posts = [it for it in (run.get("items") or []) if it.get("final_outcome") == "verify" and it.get("item_key")]
    rows = "".join(
        f'<tr><td><a href="/runs/{e(run_id)}/items/{quote(it["item_key"], safe="")}">{e(it.get("title") or it["item_key"])}</a>'
        f'<div class="muted mono">{e(it["item_key"])}</div></td>'
        f'<td><a class="btn btn-sm" href="/analysis/forum?{e(urlencode({"run_id": run_id, "item_key": it["item_key"]}))}">用分析卡查看</a></td></tr>'
        for it in posts[:MAX_LISTED_POSTS]
    )
    body = (
        '<table><thead><tr><th>论坛条目</th><th>分析卡</th></tr></thead>'
        f'<tbody>{rows}</tbody></table>' if rows else '<p class="muted">本次运行没有命中的论坛条目。</p>'
    )
    return (
        '<section class="card" id="analysis-forum-block"><div class="card-head"><h2>论坛条目分析卡</h2>'
        '<span class="sub">论坛帖子使用与评论相同的识别、价值筛选与六问卡；关键词命中只表示需要人工核实。</span></div>'
        f'{notice}{body}'
        f'<p><a class="btn" href="/analysis?run_id={e(run_id)}">查看本运行的待复核候选</a></p></section>'
    )


def render_run_block(run: dict, *, wb=None, replay_only: bool = False) -> str:
    """供运行详情页嵌入：YouTube 运行给多选表单，论坛运行给逐条分析卡入口；其他运行返回空串。"""

    summary = run.get("summary") or {}
    store = None
    if wb is not None and not replay_only:
        try:
            store = core.PathBAnalysisStore(wb.db_path)
        except sqlite3.Error:
            store = None
    if summary.get("path_type") == "youtube_discovery":
        return _youtube_block(run, replay_only=replay_only, store=store)
    if run.get("connector") == "stackexchange-forum":
        return _forum_block(run, replay_only=replay_only)
    return ""


def _batch_table_html(*, store=None, run_id: str | None = None, svc=None) -> str:
    """运行页与队列页共用的最近批量表；按运行列出，没有存储（未挂工作台）时返回空串。"""

    if store is None and svc is not None:
        store = svc.store
    if store is None:
        return ""
    v = _views()
    e = v.e
    batches = store.list_batches(run_id=run_id, limit=10)
    if not batches:
        return ""
    rows = "".join(
        f'<tr data-analysis-batch="{e(b["batch_id"])}">'
        f'<td><a href="/analysis/batches/{e(b["batch_id"])}"><code>{e(b["batch_id"])}</code></a></td>'
        f'<td>{_badge(core.BATCH_STATUS_LABELS.get(b["status"], b["status"]), _BATCH_BADGE.get(b["status"], "grey"))}</td>'
        f'<td class="num">{len(b["videos"])} 个视频 · 每视频 {int(b["pages_budget"])} 页</td>'
        f'<td class="num">请求 {int(b["summary"].get("requests", 0))} 次 · 分析 {int(b["summary"].get("analyzed", 0))} 条 · 候选 {int(b["summary"].get("hits", 0))} 条</td>'
        f'<td class="mono">{e((b["updated_at"] or "").replace("T", " "))}</td></tr>'
        for b in batches
    )
    return (
        '<h3>最近的批量</h3><table><thead><tr><th>批次</th><th>状态</th><th>范围与预算</th><th>实际用量</th>'
        f'<th>更新时间（UTC）</th></tr></thead><tbody>{rows}</tbody></table>'
    )


# ---------------------------------------------------------------- 批次页


def render_batch_page(app, batch: dict, *, run: dict | None) -> str:
    v = _views()
    e = v.e
    svc = _service(app)
    summary = batch["summary"] or {}
    run_id = batch["run_id"]
    titles: dict[str, str] = {}
    for item in (run or {}).get("items") or []:
        for video in item.get("matched_videos") or []:
            titles[video.get("video_id")] = video.get("title") or ""
    budget_cap = len(batch["videos"]) * int(batch["pages_budget"])
    retryable = [vid for vid in batch["videos"] if vid["status"] in (core.VIDEO_FAILED, core.VIDEO_SKIPPED, core.VIDEO_PENDING)]
    retry_form = (
        f'<form method="post" action="/analysis/batches/{e(batch["batch_id"])}/retry">'
        f'<button type="submit" class="btn btn-primary" id="btn-analysis-retry">重试失败的 {len(retryable)} 个视频</button></form>'
        if retryable and batch["status"] != core.BATCH_RUNNING and not getattr(app.workbench, "replay_only", False)
        else ""
    )
    rows = []
    for vid in batch["videos"]:
        fetch = svc.comments.store.get_fetch(run_id, vid["item_key"], vid["video_id"])
        if fetch and fetch.get("status") == comments.STATUS_DISABLED:
            coverage = "视频已关闭评论"
        elif not int(vid["top_level_count"] or 0) and not fetch:
            coverage = "无已读数据"
        elif int(vid["truncated"] or 0):
            coverage = f'有下一页未读（已读 {int(vid["cached_pages"] or 0) + int(vid["requests"] or 0)} 页，预算 {int(batch["pages_budget"])} 页已用完）'
        else:
            coverage = f'已读到末尾（{int(vid["cached_pages"] or 0) + int(vid["requests"] or 0)} 页）'
        hint = vid.get("total_hint")
        coverage += f" · 平台提示约 {int(hint)} 条" if hint is not None else ""
        error = f'<div class="muted wrap">{e(vid["error_message"])}</div>' if vid.get("error_message") else ""
        title = titles.get(vid["video_id"]) or ""
        rows.append(
            f'<tr data-analysis-progress="{e(vid["video_id"])}">'
            f'<td><a href="https://www.youtube.com/watch?v={e(vid["video_id"])}" target="_blank" rel="noopener noreferrer">{e(title or vid["video_id"])}</a>'
            f'<div class="muted mono">{e(vid["video_id"])}</div>'
            f'<div><a href="/analysis?{e(urlencode({"run_id": run_id}))}">该视频候选</a> · '
            f'<a href="{e(pathb_comments_ui.comments_url(run_id, vid["item_key"], vid["video_id"]))}">评论取证页</a></div></td>'
            f'<td>{_badge(core.VIDEO_STATUS_LABELS.get(vid["status"], vid["status"]), _VIDEO_BADGE.get(vid["status"], "grey"))}</td>'
            f'<td class="num">{int(vid["requests"] or 0)}</td><td class="num">{int(vid["cached_pages"] or 0)}</td>'
            f'<td>顶层 {int(vid["top_level_count"] or 0)} · 回复 {int(vid["reply_count"] or 0)}<div class="muted">{e(coverage)}</div></td>'
            f'<td class="num">{int(vid["analyzed"] or 0)} / {int(vid["hits"] or 0)} / {int(vid["errors"] or 0)}</td>'
            f'<td class="num">{int(vid.get("archived") or 0)}</td>'
            f'<td>{error}</td></tr>'
        )
    stop = f'<div class="notice notice-warn">{e(batch["stop_reason"])}</div>' if batch.get("stop_reason") else ""
    head = (
        '<div class="page-head"><div class="crumbs"><a href="/analysis">← 待复核候选</a></div>'
        f'<h2>批量 {e(batch["batch_id"])} {_badge(core.BATCH_STATUS_LABELS.get(batch["status"], batch["status"]), _BATCH_BADGE.get(batch["status"], "grey"))}</h2></div>'
    )
    return (
        head
        + '<section class="card" id="analysis-batch-summary"><h3>范围、预算与用量</h3>'
        + v.kv_list([
            ("来源运行", f'<a href="/runs/{e(run_id)}">{e(run_id)}</a>'),
            ("数量", f'{len(batch["videos"])} 个视频（上限 {core.MAX_VIDEOS} 个）'),
            ("分页预算", f'每个视频最多 {int(batch["pages_budget"])} 页（上限 {core.MAX_PAGES} 页）；已读页数达到预算的视频不再请求接口'),
            ("请求上限 / 实际", f'{budget_cap} 次 / {int(summary.get("requests", 0))} 次（commentThreads.list 每次约 {core.REQUEST_UNITS} 单位配额）'),
            ("进度", f'完成 {int(summary.get("done", 0))} · 失败 {int(summary.get("failed", 0))} · 跳过 {int(summary.get("skipped", 0))} · 未处理 {int(summary.get("pending", 0))}'),
            ("分析", f'识别 {int(summary.get("analyzed", 0))} 条评论 · 待复核候选 {int(summary.get("hits", 0))} 条 · '
                     f'已有归档引用 {int(summary.get("archived", 0))} 条（不新建引用）· 出错 {int(summary.get("errors", 0))} 条'),
            ("数据性质", f"{_data_class_badge(batch['data_class'])} · 快照 <code>{e(batch.get('snapshot_id'))}</code> · 到期 {e(batch.get('expires_at') or '—')}"),
        ])
        + f'{stop}</section>'
        + '<section class="card" id="analysis-batch-progress"><h3>逐视频进度、覆盖与限额</h3>'
        + '<table><thead><tr><th>视频</th><th>状态</th><th class="num">本批请求</th><th class="num">沿用已读页</th>'
        + '<th>覆盖</th><th class="num">识别 / 候选 / 出错</th><th class="num">已有归档引用</th><th>失败原因</th></tr></thead>'
        + f'<tbody>{"".join(rows)}</tbody></table>'
        + f'<div class="form-actions">{retry_form}<a class="btn" href="/analysis?{e(urlencode({"run_id": run_id}))}">查看候选队列</a></div>'
        + '</section>'
    )


# ---------------------------------------------------------------- 候选队列


def render_queue(app, *, decision: str = "", run_id: str = "", include_archived: bool = False) -> str:
    v = _views()
    e = v.e
    svc = _service(app)
    all_rows = svc.list_visible(run_id=run_id or None)
    rows = svc.list_visible(decision=decision or None, run_id=run_id or None, include_archived=include_archived)
    archived_count = sum(
        1 for a in svc.list_visible(run_id=run_id or None, include_archived=True)
        if a["status"] == core.STATUS_ARCHIVED_CITED
    )
    counts = {"": len(all_rows)}
    for code, _ in DECISION_FILTERS[1:]:
        counts[code] = sum(1 for a in all_rows if a["decision"] == code)
    filters = " ".join(
        f'<a class="btn btn-sm" href="/analysis?{e(urlencode({k: x for k, x in (("decision", code), ("run_id", run_id)) if x}))}"'
        f'{" aria-current=page" if code == decision else ""}>{e(label)}（{counts.get(code, 0)}）</a>'
        for code, label in DECISION_FILTERS
    )
    body_rows = []
    for a in rows:
        intent = a["intent"] or {}
        kind = intent.get("kind") or (a["signal"] or {}).get("kind") or ""
        confidence = intent.get("confidence")
        conf_text = f"{float(confidence):.2f}" if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else "—"
        href = _safe_href(a.get("evidence_url"))
        origin = f'<a href="{e(href)}" target="_blank" rel="noopener noreferrer">查看原帖</a>' if href else "—"
        text = a.get("text") or ""
        shown = e(text[:160]) + ("…" if len(text) > 160 else "") if text else f'<span class="muted">{e(a.get("withheld") or "（无原文）")}</span>'
        supplements = len(a.get("supplements") or [])
        body_rows.append(
            f'<tr data-analysis-row="{e(a["analysis_id"])}">'
            f'<td>{_decision_badge(a["decision"])} {_badge(core.STATUS_LABELS.get(a["status"], a["status"]), _STATUS_BADGE.get(a["status"], "grey"))}</td>'
            f'<td>{_badge(core.SOURCE_LABELS.get(a["source_kind"], a["source_kind"]), "blue")} {_data_class_badge(a["data_class"])}</td>'
            f'<td class="wrap">{shown}</td>'
            f'<td>{e(core.INTENT_KIND_LABELS.get(kind, kind or "—"))} · 把握 {conf_text}</td>'
            f'<td class="mono">{e(a["comment_id"])}</td>'
            f'<td>{origin}</td><td>{"已补证 " + str(supplements) + " 次" if supplements else "未补证"}</td>'
            f'<td><a href="/analysis/candidates/{e(a["analysis_id"])}">打开分析卡</a></td></tr>'
        )
    table = (
        '<table><thead><tr><th>判定 / 状态</th><th>来源</th><th>原文摘录</th><th>识别</th><th>评论 / 帖子 ID</th>'
        '<th>原帖</th><th>补证</th><th>操作</th></tr></thead>'
        f'<tbody>{"".join(body_rows)}</tbody></table>'
        if body_rows else '<p class="muted">暂无对应判定的候选。到 YouTube 运行页多选命中视频提交批量，或在论坛运行页打开条目分析卡。</p>'
    )
    run_note = (
        f'<p class="sub">仅显示运行 <code>{e(run_id)}</code> 自己的候选；其他运行即使命中同一视频也不在此列。</p>'
        if run_id else ""
    )
    base = {"decision": decision, "run_id": run_id}
    toggle = " ".join(
        f'<a class="btn btn-sm"{" aria-current=page" if on == include_archived else ""} href="/analysis?'
        f'{e(urlencode({**base, "show_archived": "1" if on else ""}))}">{label}</a>'
        for on, label in ((False, "待复核"), (True, f"含已有归档引用（{archived_count}）"))
    )
    empty_batches = "<h3>最近的批量</h3><p class=\"muted\">还没有提交过批量。</p>"  # 3.11 的 f-string 表达式里不能有反斜杠
    return (
        '<section class="card" id="analysis-queue"><div class="card-head"><h2>路径 B · 待复核候选队列</h2>'
        '<span class="sub">机器只给出识别与价值筛选结论；付款方、数量、利润和授权只采信人工补证。'
        '这里没有确认、外联、归档或恢复入口。</span></div>'
        f'<div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0">{filters}</div>{toggle}{run_note}{table}</section>'
        f'<section class="card" id="analysis-batches">{_batch_table_html(svc=svc) or empty_batches}</section>'
    )


# ---------------------------------------------------------------- 分析卡


def render_intent_block(intent: dict, signal: dict) -> str:
    v = _views()
    e = v.e
    kind = intent.get("kind") or signal.get("kind") or ""
    confidence = intent.get("confidence")
    conf_text = f"{float(confidence):.2f}" if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else "—"
    pairs = [
        ("识别类别", e(core.INTENT_KIND_LABELS.get(kind, kind or "—"))),
        ("分类把握（0~1，越低越不确定）", e(conf_text)),
    ]
    for key, label in (("evidence", "原文片段"), ("reason", "识别理由"), ("version", "识别模型 / 版本")):
        if key in intent:
            pairs.append((label, e(intent.get(key)) if intent.get(key) not in (None, "") else "—"))
    for key, value in intent.items():
        if key not in ("kind", "confidence", "evidence", "reason", "version"):
            pairs.append((key, e(value)))
    return "<h3>识别</h3>" + v.kv_list(pairs)


def render_six_question_card(signal: dict, result: dict) -> str:
    """六问卡交给 value_screen.render_card 渲染（严格转义）；渲染失败时只给出判定，不编造卡片。"""

    screen = core.screen_module()
    if screen is None or not result:
        return '<p class="muted">价值筛选模块未就绪：没有六问卡，也没有判定。</p>'
    try:
        return screen.render_card(signal, result)
    except Exception as exc:  # noqa: BLE001 - 卡片渲染失败要可见，不能静默成空白
        return f'<div class="notice notice-bad">六问卡渲染失败：{_views().e(str(exc))}</div>'


def render_supplement_form(action: str, history: list[dict], *, hidden: str = "") -> str:
    v = _views()
    e = v.e

    def fields_text(entry: dict) -> str:  # 嵌套 f-string 另算：3.11 不支持在内层复用外层引号
        return "；".join(f"{k}={'是' if val is True else val}" for k, val in (entry.get("fields") or {}).items())

    latest = dict((history[-1] if history else {}).get("fields") or {})
    parts = []
    for key, label, allowed in core.SUPPLEMENT_CHOICES:
        opts = "".join(
            f'<option value="{e(code)}"{" selected" if latest.get(key) == code else ""}>{e(text)}</option>'
            for code, text in (("", "未补证"), *allowed)
        )
        parts.append(f'<label>{e(label)}<select name="{key}">{opts}</select></label>')
    for key, label, limit in core.SUPPLEMENT_FIELDS:
        parts.append(
            f'<label>{e(label)}<textarea name="{key}" rows="2" maxlength="{limit}">{e(latest.get(key) or "")}</textarea></label>'
        )
    checked = " checked" if latest.get(core.COMMISSION_FIELD) is True else ""
    history_rows = "".join(
        f'<tr data-supplement="{e(str(i))}"><td class="mono">{e(str(entry.get("at", "")).replace("T", " "))}</td>'
        f'<td>{e(entry.get("by", ""))}</td>'
        f'<td class="wrap">{e(fields_text(entry) or "（清空补证，仅凭原文）")}</td>'
        f'<td>{_decision_badge(entry.get("decision", ""))}</td><td class="wrap">{e(entry.get("reason", ""))}</td>'
        f'<td class="mono">{e(entry.get("version", ""))}</td></tr>'
        for i, entry in enumerate(reversed(history), 1)
    )
    history_html = (
        '<h3>补证与重算历史（每次决定都保留，可追溯）</h3>'
        '<table><thead><tr><th>时间（UTC）</th><th>操作人</th><th>补证字段</th><th>决定</th><th>理由</th><th>规则版本</th></tr></thead>'
        f'<tbody>{history_rows}</tbody></table>'
        if history else '<p class="muted">尚未人工补证。当前判定只凭原文，缺项见六问卡「待补项」。</p>'
    )
    return (
        '<details id="analysis-supplement"><summary>人工补证后重算</summary>'
        f'<form method="post" action="{e(action)}">{hidden}<div class="form-grid">{"".join(parts)}'
        f'<label class="check-row"><input type="checkbox" name="{core.COMMISSION_FIELD}" value="1"{checked}>'
        '<span><strong>我方已受委托</strong>：勾选后「博主已有会员资料」不再自动排除。</span></label></div>'
        '<div class="form-actions"><button type="submit" class="btn btn-primary" id="btn-analysis-rescreen">补证并重算</button></div></form>'
        f'{history_html}</details>'
    )


def _origin_html(a: dict, *, forum: bool = False) -> str:
    v = _views()
    e = v.e
    text = a.get("text") or ""
    if a.get("withheld") or not text:
        body = f'<p class="muted">{e(a.get("withheld") or "（无原文）")}</p>'
    else:
        body = f'<blockquote class="wrap" id="analysis-origin-text">{e(text)}</blockquote>'
    href = _safe_href(a.get("evidence_url"))
    links = [f'<a href="{e(href)}" target="_blank" rel="noopener noreferrer">查看原帖（外部链接，本服务不代为访问）</a>'] if href else []
    if not forum:
        links.append(f'<a href="{e(pathb_comments_ui.comments_url(a["run_id"], a["item_key"], a["video_id"]))}">本视频评论取证页</a>')
    meta = []
    if a.get("author_display"):
        meta.append(f'作者：{e(a["author_display"])}')
    signal = a.get("signal") or {}
    if signal.get("published_at"):
        meta.append(f'发布于 {e(signal["published_at"])}')
    if signal.get("is_creator_reply"):
        meta.append("博主本人回复")
    if signal.get("is_reply"):
        meta.append("回复")
    if forum and (a.get("item_key") or ""):
        meta.append(f'条目：{e(a["item_key"])}')
    return (
        '<section class="card" id="analysis-origin"><h3>原文与原帖</h3>'
        f'<p class="sub">接口原文只保存前 {core.TEXT_EXCERPT_LIMIT} 字；快照到期后真实清空，只保留标识与判定。</p>'
        f'{body}<p class="sub">{" · ".join(meta)}</p><p>{" ".join(links)}</p></section>'
    )


def _link_section(svc, a: dict, *, selected_demand_id: str = "") -> str:
    v = _views()
    e = v.e
    if a["source_kind"] != core.KIND_YOUTUBE:
        return ""
    demands = svc.linkable_demands(a)
    opts = "".join(
        f'<option value="{e(d["demand_id"])}"{" selected" if d["demand_id"] == selected_demand_id else ""}>{e(d["title"])}（{e(demand_mod.STATUS_LABELS.get(d["status"], d["status"]))} · {e(d["demand_id"])}）</option>'
        for d in demands
    )
    linked = ""
    if a.get("demand_id"):
        linked = (
            f'<p>已关联需求：<a href="/demands/{e(a["demand_id"])}">{e(a["demand_id"])}</a>'
            f' · 引用 <code>{e(a.get("citation_id") or "")}</code>'
            + (f' · <a href="/demands/{e(a["demand_id"])}#demand-comment-citations">在需求页查看引用</a>' if a.get("citation_id") else "")
            + '</p><p class="sub">关联只把这条评论作为引用挂入既有需求；不改需求状态，不建任务，不记确认。</p>'
        )
    form = (
        f'<form method="post" action="/analysis/candidates/{e(a["analysis_id"])}/link" id="analysis-link-form">'
        f'<label>转入既有单条需求<select name="demand_id" required>{opts}</select></label>'
        '<label>引用说明（可选）<input type="text" name="note" maxlength="500"></label>'
        '<div class="form-actions"><button type="submit" class="btn" id="btn-analysis-link">关联到该需求</button></div></form>'
        if demands else '<p class="muted">该视频还没有可关联的既有需求（已归档的需求不列出，也不能借关联恢复）。</p>'
    )
    return (
        '<section class="card" id="analysis-link"><h3>转入已有单条需求并关联引用</h3>'
        f'{linked}{form}</section>'
    )


def _new_demand_section(a: dict) -> str:
    """补证到「优先复核」后可进入既有新建需求页（带候选预填）；需求建立后回到本页确认挂引用。"""

    v = _views()
    e = v.e
    if a["source_kind"] != core.KIND_YOUTUBE:
        return ""
    if a["decision"] != "review":
        return (
            '<section class="card" id="analysis-new-demand"><h3>建立单条需求</h3>'
            '<p class="muted">须先人工补证并重算为「优先复核」，才能带着候选进入既有新建需求页；'
            '当前判定为' + e(_decision_label(a["decision"])) + '。</p></section>'
        )
    href = "/demands/new?" + urlencode({
        "run_id": a["run_id"], "item_key": a["item_key"], "video_id": a["video_id"], "analysis_id": a["analysis_id"],
    })
    return (
        '<section class="card" id="analysis-new-demand"><h3>建立单条需求</h3>'
        '<p class="sub">进入既有新建需求页，已按本候选预填（需求名称、需求、付款方、交付物等）。'
        '需求由你在那一页确认提交；建立后回到本页，再确认把这条评论挂为引用。不会自动建需求或挂引用。</p>'
        f'<p><a class="btn btn-primary" id="btn-analysis-new-demand" href="{e(href)}">带着本候选去新建需求页</a></p></section>'
    )


def render_candidate_page(app, a: dict, *, selected_demand_id: str = "") -> str:
    v = _views()
    e = v.e
    svc = _service(app)
    intent, signal, result = a.get("intent") or {}, a.get("signal") or {}, a.get("screen") or {}
    trace = [
        ("状态", f'{_badge(core.STATUS_LABELS.get(a["status"], a["status"]), _STATUS_BADGE.get(a["status"], "grey"))}'),
        ("数据性质", f'{_data_class_badge(a["data_class"])}'),
        ("来源", f'{e(core.SOURCE_LABELS.get(a["source_kind"], a["source_kind"]))} · 运行 <a href="/runs/{e(a["run_id"])}">{e(a["run_id"])}</a>'
                 f' · 候选 <a href="/runs/{e(a["run_id"])}/items/{quote(a["item_key"], safe="")}">{e(a["item_key"])}</a>'),
        ("评论 / 视频 ID", f'<code>{e(a["comment_id"])}</code> / <code>{e(a["video_id"])}</code>'),
        ("快照 / 到期", f'<code>{e(a.get("snapshot_id"))}</code> · {e(a.get("expires_at") or "—")}'),
        ("分析时间（UTC）", e((a.get("analyzed_at") or "").replace("T", " ") or "—")),
        ("首次 / 最近批次", f'<code>{e(a.get("first_seen_batch"))}</code> / <a href="/analysis/batches/{e(a.get("last_batch_id"))}"><code>{e(a.get("last_batch_id"))}</code></a>'),
    ]
    if a.get("purged_at"):
        trace.append(("留存", f"接口原文已于 {e(a['purged_at'])} 到期清理"))
    supplement = render_supplement_form(  # 先算好再放进 f-string：3.11 不支持在表达式里复用外层引号
        f"/analysis/candidates/{e(a['analysis_id'])}/rescreen", a.get("supplements") or [],
    )
    return (
        '<div class="page-head"><div class="crumbs"><a href="/analysis">← 待复核候选</a></div>'
        f'<h2>候选分析卡 {_decision_badge(a["decision"])}</h2></div>'
        + '<section class="card" id="analysis-card">'
        + render_intent_block(intent, signal)
        + '<h3>六问卡</h3>' + render_six_question_card({**signal, "evidence_ref": f"analysis:{a['analysis_id']}"}, result)
        + '<h3>追溯</h3>' + v.kv_list(trace) + '</section>'
        + _origin_html(a)
        + (
            f'<section class="card" id="analysis-archived"><h3>已有归档引用，不再新建</h3>'
            f'<p>这条评论已挂在已归档需求 <a href="/demands/{e(a["demand_id"])}">{e(a["demand_id"])}</a> 上'
            f'（引用 <code>{e(a.get("citation_id") or "")}</code>）。保留当时的归档决定：不补证重算，不新建引用，不计入待复核。'
            '如需继续，请先在需求页填写原因恢复为待核实。</p></section>'
            if a["status"] == core.STATUS_ARCHIVED_CITED
            else f'<section class="card" id="analysis-supplement-card">'
                 f'{supplement}</section>'
                 + _link_section(svc, a, selected_demand_id=selected_demand_id) + _new_demand_section(a)
        )
    )


def render_forum_page(app, view: dict) -> str:
    v = _views()
    e = v.e
    run, member, signal = view["run"], view["member"], view["signal"]
    stored = view["stored"]
    a = stored or {
        "analysis_id": view["analysis_id"], "status": core.STATUS_CANDIDATE, "decision": (view["screen"] or {}).get("decision", ""),
        "data_class": view["data_class"], "run_id": run["run_id"], "item_key": member and f"{member['site']}:{member['post_id']}",
        "comment_id": signal["comment_id"], "video_id": "", "evidence_url": signal["comment_url"],
        "text": signal["text"][:core.TEXT_EXCERPT_LIMIT], "supplements": view["history"], "withheld": "",
        "signal": signal, "analyzed_at": "",
    }
    card = (
        render_intent_block(view["intent"] or {}, signal)
        + '<h3>六问卡</h3>' + render_six_question_card({**signal, "evidence_ref": f"forum:{run['run_id']}:{signal['comment_id']}"}, view["screen"] or {})
        if not view["module_missing"]
        else '<div class="notice notice-warn">识别或价值筛选模块未就绪：只展示帖子原文，不给出判定。</div>'
    )
    unauthor = member.get("author_name") or ""
    meta = [
        ("来源运行", f'<a href="/runs/{e(run["run_id"])}">{e(run["run_id"])}</a>'),
        ("条目", f'<a href="/runs/{e(run["run_id"])}/items/{quote(a["item_key"], safe="")}">{e(a["item_key"])}</a>'),
        ("作者署名", e(unauthor) or "未知作者"),
        ("内容许可", e(member.get("content_license") or "未提供")),
        ("命中关键词", e("、".join(member.get("keywords") or []) or "—")),
        ("数据性质", _data_class_badge(view["data_class"])),
        ("是否已保存为候选", "已保存（补证后进入队列）" if stored else "未保存：补证并重算后才进入待复核候选队列"),
    ]
    body = (
        '<div class="page-head"><div class="crumbs"><a href="/analysis">← 待复核候选</a></div><h2>论坛条目分析卡</h2></div>'
        '<section class="card" id="analysis-card"><h3>来源与署名</h3>'
        + v.kv_list(meta) + card + '</section>'
        + _origin_html(a, forum=True)
        + '<section class="card" id="analysis-supplement-card">'
        + render_supplement_form(
            "/analysis/forum/rescreen", view["history"],
            hidden=f'<input type="hidden" name="run_id" value="{e(run["run_id"])}">'
                   f'<input type="hidden" name="item_key" value="{e(a["item_key"])}">',
        )
        + '</section>'
    )
    return body


# ---------------------------------------------------------------- handlers


def _get_queue(app, _groups, query, _form):
    svc = _service(app)
    decision = _form_str(query, "decision")
    if decision and decision not in {code for code, _ in DECISION_FILTERS if code}:
        return _page(app, "待复核候选", render_queue(app), error="未知的判定筛选")
    include_archived = _form_str(query, "show_archived") == "1"
    return _page(app, "待复核候选",
                 render_queue(app, decision=decision, run_id=_form_str(query, "run_id"),
                              include_archived=include_archived),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _batch_get(app, batch_id: str):
    svc = _service(app)
    batch = svc.store.get_batch(batch_id)
    if batch is None:
        raise core.AnalysisError("找不到该批次", kind="not_found")
    if batch["data_class"] == "operational" and getattr(app.workbench, "replay_only", False):
        raise core.AnalysisError("纯回放模式（--replay）不展示真实来源的批量", kind="replay_blocked")
    try:
        run = app.workbench.get_run(batch["run_id"])
    except Exception:
        run = None
    if run is not None and ((run.get("summary") or {}).get("auth_blocked")
                            or (run.get("summary") or {}).get("youtube_data_purged_at")):
        run = None
    return svc, batch, run


def _get_batch(app, groups, query, _form):
    try:
        svc, batch, run = _batch_get(app, groups[0])
    except core.AnalysisError as exc:
        return _page(app, "批量进度", '<p class="muted">无法打开该批次。</p>', error=str(exc))
    return _page(app, f"批量 {batch['batch_id']}", render_batch_page(app, batch, run=run),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _submit(app, form, *, retry: bool):
    svc = _service(app)
    v = _views()
    run_id = _form_str(form, "run_id")
    back = f"/analysis/batches/{v.e(_form_str(form, 'batch_id'))}" if retry else (
        f"/runs/{v.e(run_id)}" if run_id else "/analysis"
    )
    try:
        if retry:
            batch_id = _form_str(form, "batch_id")
            svc.retry(batch_id)
            s = svc.store.get_batch(batch_id)["summary"]
            msg = f"已重试：失败 {s['failed']} · 跳过 {s['skipped']} · 未处理 {s['pending']}；累计请求 {s['requests']} 次"
            return _redirect(f"/analysis/batches/{v.e(batch_id)}?{urlencode({'msg': msg})}")
        batch, created, busy = svc.submit(form)
        s = batch["summary"]
        if busy:
            msg = "相同选择已有批次正在处理中，未重复提交"
        elif created:
            msg = f"已分析 {s['videos']} 个视频：请求 {s['requests']} 次，识别 {s['analyzed']} 条评论，待复核候选 {s['hits']} 条、已有归档引用 {s.get('archived', 0)} 条"
        else:
            msg = f"相同选择已有批次：按已读数据刷新分析，未重复生成候选（本次请求 {s['requests']} 次）"
        return _redirect(f"/analysis/batches/{v.e(batch['batch_id'])}?{urlencode({'msg': msg})}")
    except (core.AnalysisError, comments.CommentError) as exc:
        return _redirect(f"{back}?{urlencode({'err': str(exc)})}")


def _get_candidate(app, groups, query, _form):
    svc = _service(app)
    try:
        a = svc.for_display(svc._get_checked(groups[0]))
    except core.AnalysisError as exc:
        return _page(app, "候选分析卡", '<p class="muted">无法打开该候选。</p>', error=str(exc))
    return _page(app, "候选分析卡", render_candidate_page(app, a, selected_demand_id=_form_str(query, "demand_id")),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _candidate_action(app, groups, form, *, action: str):
    svc = _service(app)
    v = _views()
    analysis_id = groups[0]
    back = f"/analysis/candidates/{v.e(analysis_id)}"
    try:
        if action == "rescreen":
            a = svc.rescreen(analysis_id, form)
            msg = f"已补证重算：{_decision_label(a['decision'])}（历史共 {len(a['supplements'])} 次）"
        else:
            _, created = svc.link(analysis_id, _form_str(form, "demand_id"), note=_form_str(form, "note"))
            msg = "已关联到既有需求并写入评论引用" if created else "该评论已挂入此需求（幂等，未重复写入引用）"
        return _redirect(f"{back}?{urlencode({'msg': msg})}")
    except (core.AnalysisError, comments.CommentError, demand_mod.DemandError) as exc:
        return _redirect(f"{back}?{urlencode({'err': str(exc)})}")


def _decision_label(decision: str) -> str:
    return dict(DECISION_FILTERS[1:]).get(decision, decision or "未判定")


def _get_forum(app, _groups, query, _form):
    svc = _service(app)
    run_id, item_key = _form_str(query, "run_id"), _form_str(query, "item_key")
    back = f"/runs/{_views().e(run_id)}" if run_id else "/analysis"
    try:
        view = svc.analyze_forum(run_id, item_key)
    except core.AnalysisError as exc:
        return _page(app, "论坛条目分析卡", f'<p class="muted">无法打开该条目的分析卡。</p><p><a class="btn" href="{_views().e(back)}">返回运行</a></p>',
                     error=str(exc))
    return _page(app, "论坛条目分析卡", render_forum_page(app, view),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _post_forum(app, _groups, _query, form):
    svc = _service(app)
    v = _views()
    run_id, item_key = _form_str(form, "run_id"), _form_str(form, "item_key")
    back = f"/analysis/forum?{urlencode({'run_id': run_id, 'item_key': item_key})}"
    try:
        a = svc.rescreen_forum(run_id, item_key, form)
        msg = f"已补证重算并保存为候选：{_decision_label(a['decision'])}（历史共 {len(a['supplements'])} 次）"
        return _redirect(f"{back}&{urlencode({'msg': msg})}")
    except (core.AnalysisError, demand_mod.DemandError) as exc:
        return _redirect(f"{back}&{urlencode({'err': str(exc)})}")


def _mount(app) -> None:
    # 未挂工作台（路径 A 演示、--read-only、回放夹具）时没有路径 B 的库：不建服务，也不注册路由
    if app.workbench is None:
        return
    svc = _service(app)
    hooks = getattr(app.workbench, "youtube_purge_hooks", None)
    if hooks is not None and svc.purge_expired not in hooks:
        hooks.append(svc.purge_expired)
    app.add_route("GET", QUEUE_ROUTE, _get_queue)
    app.add_route("POST", BATCH_ROUTE, lambda a, g, q, f: _submit(a, f, retry=False))
    app.add_route("GET", BATCH_ITEM_ROUTE, _get_batch)
    app.add_route("POST", BATCH_RETRY_ROUTE, _get_batch_retry)
    app.add_route("GET", CANDIDATE_ROUTE, _get_candidate)
    app.add_route("POST", RESCREEN_ROUTE, lambda a, g, q, f: _candidate_action(a, g, f, action="rescreen"))
    app.add_route("POST", LINK_ROUTE, lambda a, g, q, f: _candidate_action(a, g, f, action="link"))
    app.add_route("GET", FORUM_ROUTE, _get_forum)
    app.add_route("POST", FORUM_RESCREEN_ROUTE, _post_forum)


def _get_batch_retry(app, groups, _query, form):
    form = {**form, "batch_id": groups[0]}
    return _submit(app, form, retry=True)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
