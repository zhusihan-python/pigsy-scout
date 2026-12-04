"""路径 B · YouTube 公开只读查询的页面接入：表单、预览、同数据重跑、重新查询、视频证据与持久人工标记。

通过 web.register_web_extension 注册以下路由：
- POST /scouts/preview-youtube 与 /scouts/<id>/preview-youtube：新增/编辑页预览 YouTube 查询
- POST /scouts/<id>/youtube-requery：重新查询 YouTube（拉取新快照并记录差异）
- POST /scouts/<id>/youtube-rerun：用同一份快照重跑（不调 API，名单与计数一致）
- POST /scouts/<id>/creator-marks：保存运营「值得跟进」标记与理由（本地持久化，不产生商机或确认）
"""

from __future__ import annotations

import re
from urllib.parse import quote

from . import config as cfg_mod
from . import creator_discovery as discovery
from . import youtube_discovery as yt_discovery

NEW_PREVIEW_ROUTE = r"^/scouts/preview-youtube$"
EDIT_PREVIEW_ROUTE = r"^/scouts/([A-Za-z0-9_-]+)/preview-youtube$"
REQUERY_ROUTE = r"^/scouts/([A-Za-z0-9_-]+)/youtube-requery$"
RERUN_ROUTE = r"^/scouts/([A-Za-z0-9_-]+)/youtube-rerun$"
MARKS_ROUTE = r"^/scouts/([A-Za-z0-9_-]+)/creator-marks$"


def _views():
    from . import webviews

    return webviews


def _wb_mod():
    from . import workbench

    return workbench


def _form_str(form, key, default=""):
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def parse_filter_form(form: dict) -> dict | None:
    """解析 yt_* 表单字段；表单未带该区块时返回 None。"""

    if "yt_fields_present" not in form:
        return None
    return {
        "query": _form_str(form, "yt_query").strip(),
        "channel_country": _form_str(form, "yt_channel_country").strip(),
        "followers_min": _form_str(form, "yt_followers_min").strip(),
        "followers_max": _form_str(form, "yt_followers_max").strip(),
        "max_pages": _form_str(form, "yt_max_pages", str(yt_discovery.DEFAULT_MAX_PAGES)).strip()
        or str(yt_discovery.DEFAULT_MAX_PAGES),
    }


def filters_summary(filters: dict | None) -> list[tuple[str, str]]:
    f = filters or yt_discovery.default_filters()
    countries = f.get("channel_country") or []
    if isinstance(countries, list):
        country_text = ", ".join(countries) if countries else "不限"
    else:
        country_text = str(countries) or "不限"
    lo, hi = f.get("followers_min"), f.get("followers_max")
    if lo is None and hi is None:
        sub_text = "不限"
    else:
        sub_text = f"{lo if lo is not None else 0:,}–{hi if hi is not None else '不限'}"
    return [
        ("YouTube 关键词", str(f.get("query") or "—")),
        ("频道公开国家（snippet.country）", country_text),
        ("公开订阅数区间", f"{sub_text}（3 位有效数字向下取整）"),
        ("单次查询页数", f"{f.get('max_pages', yt_discovery.DEFAULT_MAX_PAGES)} 页（每页最多 50 条视频）"),
    ]


def render_filter_box(
    filters: dict | None,
    *,
    visible: bool,
    preview_action: str,
    key_file: str | None = None,
) -> str:
    """渲染路径 B 新建/编辑页中的 YouTube 公开只读查询配置区块。"""

    v = _views()
    e = v.e
    f = dict(yt_discovery.default_filters())
    if isinstance(filters, dict):
        f.update(filters)
    countries = f.get("channel_country") or []
    country_val = ", ".join(countries) if isinstance(countries, list) else str(countries)
    lo_val = "" if f.get("followers_min") in (None, "") else str(f.get("followers_min"))
    hi_val = "" if f.get("followers_max") in (None, "") else str(f.get("followers_max"))
    pages_val = str(f.get("max_pages") or yt_discovery.DEFAULT_MAX_PAGES)

    kstat = yt_discovery.key_status(key_file)
    key_badge = (
        f'<span class="tag tag-pass">{e(kstat["reason"])}</span>'
        if kstat["configured"]
        else f'<span class="tag tag-warn">{e(kstat["reason"])}</span>'
    )
    hidden_attr = "" if visible else " hidden"
    return (
        f'<div id="youtube-discovery-box" class="card" style="margin-top:12px;border-left:3px solid #2563eb"{hidden_attr}>'
        f'<input type="hidden" name="yt_fields_present" value="1">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">'
        f'<h3 style="margin:0">YouTube Data API v3 公开只读查询条件</h3>'
        f'{key_badge}'
        f'</div>'
        f'<p class="muted" style="margin:6px 0 10px">'
        f'仅向官方 <code>{e(yt_discovery.OFFICIAL_BASE_URL)}</code> 发起只读 HTTPS GET（禁重定向，密钥仅由服务端读取）。'
        f'频道公开国家仅代表 <code>snippet.country</code>（不映射为博主居住地）；订阅数按 3 位有效数字向下取整；'
        f'API 数据按 30 天期限自动清理，人工标记属于本地备注且不产生商机或确认。'
        f'</p>'
        f'<div class="grid-2">'
        f'<label>搜索关键词（必填）'
        f'<input type="text" name="yt_query" value="{e(f.get("query") or "")}" placeholder="例如 DIY woodworking jig">'
        f'</label>'
        f'<label>频道公开国家（两位 ISO 代码，可留空或逗号分隔）'
        f'<input type="text" name="yt_channel_country" value="{e(country_val)}" placeholder="例如 US 或 US, CA">'
        f'</label>'
        f'<label>公开订阅数下限（可留空）'
        f'<input type="text" name="yt_followers_min" value="{e(lo_val)}" placeholder="例如 10000">'
        f'</label>'
        f'<label>公开订阅数上限（可留空）'
        f'<input type="text" name="yt_followers_max" value="{e(hi_val)}" placeholder="例如 100000">'
        f'</label>'
        f'<label>单次查询页数（1–3 页，每页最多 50 条视频）'
        f'<input type="number" name="yt_max_pages" min="1" max="3" value="{e(pages_val)}">'
        f'</label>'
        f'</div>'
        f'<div style="margin-top:10px;display:flex;gap:8px;align-items:center">'
        f'<button type="submit" class="btn" formaction="{e(preview_action)}" formmethod="post" '
        f'formnovalidate id="btn-preview-youtube">预览 YouTube 查询</button>'
        f'<span class="muted">实时调用 YouTube 公开接口并按上方条件试算，不保存也不入池。</span>'
        f'</div>'
        f'</div>'
    )


def _render_videos_html(videos: list[dict], *, limit: int = 3) -> str:
    v = _views()
    e = v.e
    if not videos:
        return '<span class="muted">无关联视频</span>'
    parts = []
    for vid in videos[:limit]:
        title = e(vid.get("title") or vid.get("video_id") or "")
        url = e(vid.get("url") or "")
        pub = e((vid.get("published_at") or "")[:10])
        parts.append(
            f'<div><a href="{url}" target="_blank" rel="noopener noreferrer">{title}</a>'
            f'{f" <span class=muted>({pub})</span>" if pub else ""}</div>'
        )
    if len(videos) > limit:
        parts.append(f'<div class="muted">另有 {len(videos) - limit} 条命中视频</div>')
    return "".join(parts)


def render_preview_block(preview_resp: dict) -> str:
    """渲染新增/编辑页顶部的 YouTube 实时预览结果卡片。"""

    v = _views()
    e = v.e
    if not preview_resp:
        return ""
    if not preview_resp.get("ok"):
        if preview_resp.get("error"):
            err = preview_resp["error"]
            status_part = f" · HTTP {err.get('status_code')}" if err.get("status_code") else ""
            return (
                f'<div class="notice notice-danger" id="youtube-preview-error">'
                f'<strong>YouTube 查询失败（非空结果）：</strong>{e(err.get("message") or "网络或接口异常")}'
                f'<div class="muted" style="margin-top:4px">错误类型：{e(err.get("kind") or "unknown")}'
                f'{status_part}</div>'
                f'</div>'
            )
        if preview_resp.get("rate_limit") and not preview_resp["rate_limit"].get("allowed"):
            return (
                f'<div class="notice notice-warn" id="youtube-preview-blocked">'
                f'<strong>频率限制：</strong>{e(preview_resp["rate_limit"].get("reason") or "")}</div>'
            )
        auth = preview_resp.get("auth") or {}
        return (
            f'<div class="notice notice-warn" id="youtube-preview-blocked">'
            f'<strong>未执行查询：</strong>{e(auth.get("reason") or "数据源未授权或处于回放模式")}</div>'
        )

    prev = preview_resp["preview"]
    res = prev["result"]
    counts = res["counts"]
    bd = res.get("breakdown") or {}
    empty_note = (
        '<div class="notice notice-info" style="margin-top:8px">查询成功（HTTP 200），该关键词当前未命中公开视频（合法空结果）。</div>'
        if res["videos_total"] == 0
        else ""
    )

    rows_html = []
    for acc in res["accounts"][:50]:
        badge_cls = {
            discovery.HIT: "tag-pass",
            discovery.UNKNOWN: "tag-warn",
            discovery.EXCLUDED: "tag-muted",
        }.get(acc["outcome"], "tag-muted")
        vals = acc["values"]
        country_disp = e(vals.get("channel_country") or "缺失")
        if vals.get("hidden_subscriber_count"):
            subs_disp = "已隐藏"
        elif vals.get("followers") is not None:
            subs_disp = f"{vals['followers']:,}"
        else:
            subs_disp = "缺失"
        gaps_html = (
            f'<div class="muted">缺项：{e("、".join(acc["gaps"]))}</div>' if acc.get("gaps") else ""
        )
        rows_html.append(
            f'<tr>'
            f'<td><span class="tag {badge_cls}">{e(discovery.OUTCOME_LABELS[acc["outcome"]])}</span></td>'
            f'<td><a href="{e(acc["profile_url"])}" target="_blank" rel="noopener noreferrer">'
            f'{e(acc["display_name"])}</a><div class="muted">{e(acc["handle"])}</div></td>'
            f'<td>{country_disp}</td>'
            f'<td>{subs_disp}</td>'
            f'<td>{e(acc["reason"])}{gaps_html}</td>'
            f'<td>{_render_videos_html(acc.get("matched_videos") or [], limit=2)}</td>'
            f'</tr>'
        )
    total_accounts = len(res["accounts"])
    trunc_note = (
        f'<div class="notice notice-info" id="youtube-preview-truncated" style="margin-top:8px">'
        f'当前预览仅展示前 50 个独立频道（共 {total_accounts} 个独立频道，已省略其余 {total_accounts - 50} 个）；保存并正式运行后可查看完整名单。'
        f'</div>'
        if total_accounts > 50
        else ""
    )
    table_html = (
        '<table><thead><tr><th>结论</th><th>频道</th><th>公开国家</th><th>公开订阅数</th><th>逐项理由 / 缺项</th><th>命中视频</th></tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table>{trunc_note}'
        if rows_html
        else ""
    )
    return (
        f'<div class="card" id="youtube-preview-result" style="margin-bottom:16px;border-left:3px solid #16a34a">'
        f'<h3 style="margin-top:0">YouTube 实时预览结果（未保存、未入池）</h3>'
        f'<p class="muted" style="margin:4px 0 8px">'
        f'查询时间：<code>{e(res["queried_at"])}</code> · '
        f'视频命中：<strong>{res["videos_total"]}</strong> 条 · '
        f'独立频道：<strong>{res["unique_channels"]}</strong> 个（去重 {res["duplicate_video_hits"]} 条） · '
        f'命中：<strong>{counts[discovery.HIT]}</strong> · '
        f'待核实：<strong>{counts[discovery.UNKNOWN]}</strong>（缺国家 {bd.get("missing_country", 0)} / 隐藏订阅 {bd.get("hidden_subscribers", 0)} / 缺失订阅 {bd.get("missing_subscribers", 0)}） · '
        f'排除：<strong>{counts[discovery.EXCLUDED]}</strong>（国家不符 {bd.get("excluded_by_country", 0)} / 订阅不符 {bd.get("excluded_by_followers", 0)}；分项可重叠）'
        f'</p>'
        f'{empty_note}{table_html}'
        f'</div>'
    )


def render_run_block(run: dict, *, marks: dict[str, dict] | None = None, csrf_token: str = "") -> str:
    """在运行详情页渲染 YouTube 查询摘要、同数据重跑/重新查询按钮、视频依据及人工标记表单。"""

    summary = run.get("summary") or {}
    if summary.get("path_type") != "youtube_discovery":
        return ""
    v = _views()
    e = v.e
    marks = marks or {}
    scout_id = run["scout_id"]
    run_id = run["run_id"]
    version_id = run.get("version_id") or ""
    snap_id = summary.get("snapshot_id") or ""
    reused = bool(summary.get("reused_snapshot"))
    bd = summary.get("breakdown") or {}
    purged_at = summary.get("youtube_data_purged_at")

    filter_items = filters_summary(summary.get("filters"))
    filters_html = " · ".join(f"{e(k)}：<strong>{e(val)}</strong>" for k, val in filter_items)

    actions_html = (
        f'<div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0">'
        + (
            f'<form method="post" action="/scouts/{e(scout_id)}/youtube-rerun" style="margin:0">'
            f'<input type="hidden" name="csrf_token" value="{e(csrf_token)}">'
            f'<input type="hidden" name="run_id" value="{e(run_id)}">'
            f'<input type="hidden" name="version_id" value="{e(version_id)}">'
            f'<input type="hidden" name="snapshot_id" value="{e(snap_id)}">'
            f'<button type="submit" class="btn" id="btn-youtube-rerun">用同一份数据重跑</button>'
            f'</form>'
            if snap_id and not purged_at
            else ""
        )
        + f'<form method="post" action="/scouts/{e(scout_id)}/youtube-requery" style="margin:0">'
        f'<input type="hidden" name="csrf_token" value="{e(csrf_token)}">'
        f'<input type="hidden" name="run_id" value="{e(run_id)}">'
        f'<input type="hidden" name="version_id" value="{e(version_id)}">'
        f'<button type="submit" class="btn btn-primary" id="btn-youtube-requery">重新查询 YouTube</button>'
        f'</form>'
        f'</div>'
    )

    purged_banner = (
        f'<div class="notice notice-warn">该批次 YouTube API 原始数据已于 <code>{e(purged_at)}</code> 到期自动清理，仅保留无个人数据统计摘要与本地运营标记。</div>'
        if purged_at
        else ""
    )

    rows = []
    for item in run.get("items") or []:
        acc_key = item["item_key"]
        mark = marks.get(acc_key) or {}
        mark_status = mark.get("mark_status") or ""
        mark_reason = mark.get("reason") or ""
        mark_badge = (
            f'<span class="tag tag-pass">{e(yt_discovery.MARK_STATUS_LABELS.get(mark_status, mark_status))}</span>'
            if mark_status == "follow_up"
            else (
                f'<span class="tag tag-muted">{e(yt_discovery.MARK_STATUS_LABELS.get(mark_status, mark_status))}</span>'
                if mark_status
                else '<span class="muted">未标记</span>'
            )
        )
        vals = item.get("matched_values") or {}
        country_disp = e(vals.get("channel_country") or "缺失")
        if vals.get("hidden_subscriber_count"):
            subs_disp = "已隐藏"
        elif vals.get("followers") is not None:
            subs_disp = f"{vals['followers']:,}"
        else:
            subs_disp = "缺失"
        item_url = f"/runs/{e(run_id)}/items/{quote(acc_key, safe='')}"
        opts = "".join(
            f'<option value="{e(code)}"{" selected" if code == mark_status else ""}>{e(label)}</option>'
            for code, label in yt_discovery.MARK_STATUSES
        )
        mark_form = (
            f'<form method="post" action="/scouts/{e(scout_id)}/creator-marks" style="display:flex;flex-direction:column;gap:4px;min-width:200px">'
            f'<input type="hidden" name="csrf_token" value="{e(csrf_token)}">'
            f'<input type="hidden" name="run_id" value="{e(run_id)}">'
            f'<input type="hidden" name="account_key" value="{e(acc_key)}">'
            f'<input type="hidden" name="return_to" value="/runs/{e(run_id)}">'
            f'<select name="mark_status">{opts}</select>'
            f'<input type="text" name="reason" value="{e(mark_reason)}" placeholder="填写值得跟进的理由（仅本地备注）">'
            f'<button type="submit" class="btn btn-sm">保存标记</button>'
            f'</form>'
        )
        rows.append(
            f'<tr data-account-key="{e(acc_key)}">'
            f'<td><span class="tag">{e(item["final_outcome"])}</span></td>'
            f'<td><a href="{item_url}">{e(item.get("display_name") or item["buyer"])}</a>'
            f'<div class="muted">{e(item["buyer"])}</div></td>'
            f'<td>{country_disp}</td>'
            f'<td>{subs_disp}</td>'
            f'<td>{e(item["reason"])}</td>'
            f'<td>{_render_videos_html(item.get("matched_videos") or [], limit=2)}</td>'
            f'<td>{mark_badge}{f"<div class=muted>{e(mark_reason)}</div>" if mark_reason else ""}{mark_form}</td>'
            f'</tr>'
        )

    table_html = (
        '<table><thead><tr><th>状态</th><th>频道</th><th>公开国家</th><th>订阅数</th><th>逐项理由</th><th>命中视频</th><th>运营标记（本地备注）</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
        if rows
        else '<p class="muted">本批次暂无可展示候选（空结果或已到期清理）。</p>'
    )

    return (
        f'<div class="card" id="youtube-run-block" style="margin-top:16px">'
        f'<h3 style="margin-top:0">YouTube 公开只读查询结果（仅博主画像，不产生商机或买家确认）</h3>'
        f'<p class="muted">'
        f'查询时间：<code>{e(summary.get("queried_at") or "—")}</code> · '
        f'数据到期：<code>{e(summary.get("expires_at") or "—")}</code> · '
        f'快照：<code>{e(snap_id or "—")}</code>（{"复用同一份数据" if reused else "实时新查询"}） · '
        f'视频：<strong>{summary.get("videos_total", 0)}</strong> 条 · '
        f'独立频道：<strong>{summary.get("unique_channels", 0)}</strong> 个 · '
        f'命中 <strong>{summary.get("passed", 0)}</strong> / '
        f'待核实 <strong>{summary.get("verify", 0)}</strong>（缺国家 {bd.get("missing_country", 0)} / 隐藏订阅 {bd.get("hidden_subscribers", 0)} / 缺失订阅 {bd.get("missing_subscribers", 0)}） / '
        f'排除 <strong>{summary.get("rejected", 0)}</strong>（国家不符 {bd.get("excluded_by_country", 0)} / 订阅不符 {bd.get("excluded_by_followers", 0)}；分项可重叠）'
        f'</p>'
        f'<p class="muted" id="youtube-run-filters" style="margin:4px 0 6px">{filters_html}</p>'
        f'{actions_html}{purged_banner}{table_html}'
        f'</div>'
    )


def _comment_evidence_links(run_id: str, acc_key: str, videos: list[dict]) -> str:
    """每个命中视频的「评论取证」入口（P1 模块，按契约生成 URL；模块缺失时不渲染）。"""

    try:
        from . import pathb_comments_ui
    except Exception:  # noqa: BLE001 - 可选模块
        return ""
    if not hasattr(pathb_comments_ui, "comments_url"):
        return ""
    e = _views().e
    return "".join(
        f'<div><a class="btn btn-sm" href="{e(pathb_comments_ui.comments_url(run_id, acc_key, vid.get("video_id") or ""))}">'
        f'评论取证：{e(vid.get("title") or vid.get("video_id"))}</a></div>'
        for vid in videos[:10]
    )


def render_item_block(run: dict, item: dict, *, mark: dict | None = None, csrf_token: str = "") -> str:
    """在候选详情页展示实际命中的 YouTube 视频与持久人工标记表单。"""

    summary = run.get("summary") or {}
    if summary.get("path_type") != "youtube_discovery":
        return ""
    v = _views()
    e = v.e
    mark = mark or {}
    mark_status = mark.get("mark_status") or ""
    mark_reason = mark.get("reason") or ""
    scout_id = run["scout_id"]
    run_id = run["run_id"]
    acc_key = item["item_key"]
    opts = "".join(
        f'<option value="{e(code)}"{" selected" if code == mark_status else ""}>{e(label)}</option>'
        for code, label in yt_discovery.MARK_STATUSES
    )
    videos_html = _render_videos_html(item.get("matched_videos") or [], limit=10)
    comment_links = _comment_evidence_links(run_id, acc_key, item.get("matched_videos") or [])
    return (
        f'<div class="card" id="youtube-item-block" style="margin-top:16px">'
        f'<h3 style="margin-top:0">实际命中的 YouTube 视频与运营复核标记</h3>'
        f'<div style="margin-bottom:12px"><strong>命中视频：</strong>{videos_html}</div>'
        f'<div style="margin-bottom:12px" id="demand-entry-links"><strong>单条需求复核：</strong>'
        + "".join(
            f'<div><a class="btn btn-sm" href="/demands/new?run_id={e(run_id)}&item_key={quote(acc_key, safe="")}'
            f'&video_id={e(vid.get("video_id") or "")}">从「{e(vid.get("title") or vid.get("video_id"))}」建立单条需求</a></div>'
            for vid in (item.get("matched_videos") or [])[:10]
        )
        + '</div>'
        + (
            '<div style="margin-bottom:12px" id="comment-evidence-links">'
            '<strong>评论取证（公开评论只是受众信号，不是买家确认）：</strong>'
            + comment_links + '</div>'
            if comment_links else ""
        )
        + f'<form method="post" action="/scouts/{e(scout_id)}/creator-marks">'
        f'<input type="hidden" name="csrf_token" value="{e(csrf_token)}">'
        f'<input type="hidden" name="run_id" value="{e(run_id)}">'
        f'<input type="hidden" name="account_key" value="{e(acc_key)}">'
        f'<input type="hidden" name="return_to" value="/runs/{e(run_id)}/items/{quote(acc_key, safe="")}">'
        f'<label>人工复核标记（本地备注，不产生商机或买家确认，未对外联系）'
        f'<select name="mark_status">{opts}</select>'
        f'</label>'
        f'<label>值得跟进 / 复核理由'
        f'<textarea name="reason" rows="3" placeholder="结合实际命中视频填写理由">{e(mark_reason)}</textarea>'
        f'</label>'
        f'<button type="submit" class="btn btn-primary">保存运营标记</button>'
        f'</form>'
        f'</div>'
    )


def _post_preview(app, groups, _query, form):
    v = _views()
    wb_mod = _wb_mod()
    wb = app.workbench
    scout_id = groups[0] if groups else None
    source_id = _form_str(form, "source_id").strip()
    purpose = _form_str(form, "source_purpose").strip() or _form_str(form, "purpose").strip() or None
    yt_raw = parse_filter_form(form) or yt_discovery.default_filters()
    preview_resp = None
    error_msg = None
    try:
        preview_resp = wb.preview_youtube_discovery(source_id, filters=yt_raw, purpose=purpose)
    except wb_mod.WorkbenchError as exc:
        error_msg = str(exc)

    if scout_id:
        scout = wb.get_scout(scout_id)
        base_ver_id = _form_str(form, "base_version_id").strip()
        if base_ver_id:
            ver = wb.get_version(base_ver_id)
            if ver["scout_id"] != scout_id:
                raise wb_mod.WorkbenchError("所选基线版本不属于该 Scout")
        else:
            ver = wb.get_version(scout["latest_version_id"])
        page = v.render_scout_editor(
            wb,
            path_type=scout["path_type"],
            scout=scout,
            version=ver,
            form_values=form,
            error=error_msg or "",
            youtube_preview=preview_resp,
        )
    else:
        page = v.render_scout_editor(
            wb,
            path_type="creator",
            form_values=form,
            error=error_msg or "",
            youtube_preview=preview_resp,
        )
    return 200, "text/html; charset=utf-8", page.encode("utf-8")


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode("utf-8")


def _error_400(message: str):
    v = _views()
    body = (
        '<section class="card">'
        '<h2>请求无法处理</h2>'
        f'<div class="notice notice-danger">{v.e(message)}</div>'
        '<p><a class="btn" href="javascript:history.back()">返回上一页</a></p>'
        '</section>'
    )
    return 400, "text/html; charset=utf-8", v.render_page("请求参数错误", body, active_tab="batches").encode("utf-8")


def _load_verified_youtube_run(wb, scout_id: str, run_id: str):
    wb_mod = _wb_mod()
    if not run_id:
        raise wb_mod.WorkbenchError("缺少原运行标识（run_id）")
    prev = wb.get_run(run_id)
    if prev["scout_id"] != scout_id:
        raise wb_mod.WorkbenchError("所选运行不属于当前 Scout")
    if prev["connector"] != cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        raise wb_mod.WorkbenchError("所选运行不是 YouTube 公开只读连接器记录")
    return prev


def _post_requery(app, groups, _query, form):
    wb = app.workbench
    wb_mod = _wb_mod()
    scout_id = groups[0]
    run_id = _form_str(form, "run_id").strip()
    try:
        prev = _load_verified_youtube_run(wb, scout_id, run_id)
        run = wb.start_run(
            scout_id,
            version_id=prev["version_id"],
            trigger_kind="manual",
            input_override="yt-requery",
            sync=True,
        )
    except wb_mod.WorkbenchError as exc:
        return _error_400(str(exc))
    return _redirect(f"/runs/{run['run_id']}")


def _post_rerun(app, groups, _query, form):
    wb = app.workbench
    wb_mod = _wb_mod()
    scout_id = groups[0]
    run_id = _form_str(form, "run_id").strip()
    try:
        prev = _load_verified_youtube_run(wb, scout_id, run_id)
        prev_ref = str(prev.get("input_ref") or "").strip()
        prev_summary = prev.get("summary") if isinstance(prev.get("summary"), dict) else {}
        snap_id = (
            prev_ref[len("yt-snap:"):].strip()
            if prev_ref.startswith("yt-snap:")
            else str(prev_summary.get("snapshot_id") or "").strip()
        )
        if not snap_id:
            raise wb_mod.WorkbenchError("原运行缺少可复用的 YouTube 快照，拒绝回退联网；请改用「重新查询 YouTube」。")
        snap_sha = prev.get("input_sha256") or prev_summary.get("snapshot_sha256")
        run = wb.start_run(
            scout_id,
            version_id=prev["version_id"],
            trigger_kind="manual",
            input_override=f"yt-snap:{snap_id}",
            expected_input_sha256=snap_sha,
            sync=True,
        )
    except wb_mod.WorkbenchError as exc:
        return _error_400(str(exc))
    return _redirect(f"/runs/{run['run_id']}")


def _post_marks(app, groups, _query, form):
    wb = app.workbench
    wb_mod = _wb_mod()
    scout_id = groups[0]
    run_id = _form_str(form, "run_id").strip() or None
    account_key = _form_str(form, "account_key").strip()
    mark_status = _form_str(form, "mark_status").strip()
    reason = _form_str(form, "reason").strip()
    return_to = _form_str(form, "return_to").strip() or f"/scouts/{scout_id}"
    if not return_to.startswith("/") or return_to.startswith("//"):
        return_to = f"/scouts/{scout_id}"
    try:
        wb.save_creator_review_mark(
            scout_id,
            account_key,
            status=mark_status,
            reason=reason,
            run_id=run_id,
        )
    except wb_mod.WorkbenchError as exc:
        return _error_400(str(exc))
    return _redirect(return_to)


def _mount(app) -> None:
    app.add_route("POST", NEW_PREVIEW_ROUTE, lambda a, g, q, f: _post_preview(a, (), q, f))
    app.add_route("POST", EDIT_PREVIEW_ROUTE, _post_preview)
    app.add_route("POST", REQUERY_ROUTE, _post_requery)
    app.add_route("POST", RERUN_ROUTE, _post_rerun)
    app.add_route("POST", MARKS_ROUTE, _post_marks)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
