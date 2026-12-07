"""路径 B · P1 定时增量页面：按 Scout 保存定时设置，查看运行历史与分来源游标，暂停、恢复、重试与手动检查。

路由：
- GET  /schedules                         定时设置与运行历史
- POST /schedules/save                    新建或修改定时设置
- POST /schedules/(pause|resume)          暂停 / 恢复
- POST /schedules/tick                    立即检查到点计划并执行一次（只在点击时发生，不常驻）
- POST /schedules/runs/<run_id>/retry     只重做该次运行里失败、跳过或未执行的步骤
"""

from __future__ import annotations

from urllib.parse import urlencode

from . import pathb_comments, pathb_analysis
from . import scout_schedule as core

PAGE_ROUTE = r"^/schedules$"
SAVE_ROUTE = r"^/schedules/save$"
PAUSE_ROUTE = r"^/schedules/pause$"
RESUME_ROUTE = r"^/schedules/resume$"
TICK_ROUTE = r"^/schedules/tick$"
RETRY_ROUTE = r"^/schedules/runs/(sch-[0-9a-f]{12})/retry$"


def _views():
    from . import webviews

    return webviews


def _form_str(form: dict, key: str, default: str = "") -> str:
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def _service(app) -> core.ScheduleService:
    svc = getattr(app, "scout_schedule", None)
    if svc is None:
        wb = app.workbench
        comment_svc = getattr(app, "pathb_comments", None)
        if comment_svc is None:
            comment_svc = pathb_comments.PathBCommentService(
                wb, key_file=getattr(app, "youtube_api_key_file", getattr(wb, "youtube_api_key_file", None)))
        svc = core.ScheduleService(wb, comments=comment_svc, analysis=getattr(app, "pathb_analysis", None))
        app.scout_schedule = svc
    return svc


def _page(app, body: str, *, notice: str = "", error: str = ""):
    return 200, "text/html; charset=utf-8", _views().render_page(
        "定时增量", body, active_tab="schedules", notice=notice, error=error,
        sourcebar_html=app._sourcebar_html(),
    ).encode("utf-8")


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode()


def _done(msg: str):
    return _redirect(f"/schedules?{urlencode({'msg': msg})}")


def _fail(exc: Exception):
    return _redirect(f"/schedules?{urlencode({'err': str(exc)})}")


def _form_html(app, schedule: dict | None) -> str:
    e = _views().e
    s = schedule or {"scout_id": "", "timezone": "Asia/Shanghai", "frequency": "interval", "interval_minutes": "60",
                     "daily_at": "09:00", "budget_requests": "20", "page_size": "100"}
    opts = "".join(
        f'<option value="{e(x["scout_id"])}"{" selected" if x["scout_id"] == s["scout_id"] else ""}>{e(x["name"])}'
        f'（{e(x.get("status"))}）</option>' for x in app.workbench.list_scouts()
    )
    freq = s.get("frequency") or "interval"
    return (
        '<section class="card" id="schedule-form"><h2 style="margin-top:0">定时设置</h2>'
        '<form method="post" action="/schedules/save" class="inline-form">'
        f'<select name="scout_id" required>{opts}</select>'
        f'<input type="text" name="timezone" value="{e(s["timezone"])}" list="tz-list" required>'
        '<datalist id="tz-list"><option value="UTC"></option><option value="Asia/Shanghai"></option>'
        '<option value="America/New_York"></option><option value="Europe/London"></option></datalist>'
        f'<select name="frequency"><option value="interval"{" selected" if freq == "interval" else ""}>每隔若干分钟</option>'
        f'<option value="daily"{" selected" if freq == "daily" else ""}>每日固定时间</option></select>'
        f'<input type="number" name="interval_minutes" min="15" value="{e(s.get("interval_minutes") or 60)}" style="max-width:110px" aria-label="间隔分钟">'
        f'<input type="time" name="daily_at" value="{e(s.get("daily_at") or "09:00")}" aria-label="每日时间">'
        f'<input type="number" name="budget_requests" min="1" max="100" value="{e(s.get("budget_requests") or 20)}" style="max-width:110px" aria-label="每次执行的评论请求预算">'
        f'<input type="number" name="page_size" min="1" max="100" value="{e(s.get("page_size") or 100)}" style="max-width:110px" aria-label="每页条数">'
        '<input type="text" name="by" maxlength="40" placeholder="操作人" required>'
        '<button type="submit" class="btn btn-primary">保存定时设置</button></form>'
        '<p class="muted">保存即绑定该 Scout 当前的配置版本，版本变化后到点也不执行并提示重新保存。'
        '新建的计划默认是暂停状态，需要点「恢复」才会到点执行。最短间隔 15 分钟。</p>'
        '<p class="muted"><strong>两种额度分开计：</strong>「评论请求预算」是每次执行读评论的总请求数，'
        '所有视频共用，视频多页积压时先读完一个再读下一个，用完留到下次；失败步骤已发出的请求也计入。'
        '探测（搜索新视频）不受这个数限制，每次到点重新查询，请求数为「关键词数 + 有命中的频道数」，'
        '不占评论预算。两种请求每次实际发出前都扣减来源的每小时频率上限（共用一份计数，每个请求只记一次），'
        '达到上限即停止、不发请求、不推进游标并留下原因。</p></section>'
    )


BUDGET_DEFERRED_LABEL = "预算已用完，剩余待续"


def budget_deferred(run: dict, steps: list[dict]) -> bool:
    """partial 且未成功的步骤全都只是预算用完而未执行：没有真实失败，只是留到下次。
    含失败步骤，或因暂停、限流、撤权等跳过的，都不算。"""

    if run["status"] != core.RUN_PARTIAL:
        return False
    unfinished = [s for s in steps if s["status"] != core.STEP_OK]
    return bool(unfinished) and all(
        s["status"] == core.STEP_SKIPPED and "预算" in (s["message"] or "") for s in unfinished
    )


def run_face(svc, run: dict) -> tuple[str, str]:
    """页面对一次运行的展示：状态文案与重试按钮文字（无需重试时为空）。"""

    if budget_deferred(run, svc.store.list_steps(run["run_id"])):
        return BUDGET_DEFERRED_LABEL, "继续处理"
    return core.RUN_LABELS.get(run["status"], run["status"]), (
        "重试失败与未执行的步骤"
        if run["status"] in (core.RUN_PARTIAL, core.RUN_FAILED, core.RUN_INTERRUPTED, core.RUN_PAUSED) else ""
    )


def _schedule_table(svc, schedules: list[dict]) -> str:
    e = _views().e
    rows = []
    for s in schedules:
        scout = svc.wb.get_scout(s["scout_id"])
        active = scout.get("active_version_id") or scout.get("latest_version_id")
        stale = active != s["version_id"]
        when = (f'每 {s["interval_minutes"]} 分钟' if s["frequency"] == "interval" else f'每日 {s["daily_at"]}')
        runs = svc.store.list_runs(s["scout_id"], limit=1)
        last = f'{runs[0]["status"]} · {run_face(svc, runs[0])[0]}' if runs else "尚未执行"
        action = (
            '<form method="post" action="/schedules/pause" class="inline-form">'
            f'<input type="hidden" name="scout_id" value="{e(s["scout_id"])}"><input type="text" name="by" maxlength="40" '
            'placeholder="操作人" required><button type="submit" class="btn btn-sm">暂停</button></form>'
            if s["enabled"] else
            '<form method="post" action="/schedules/resume" class="inline-form">'
            f'<input type="hidden" name="scout_id" value="{e(s["scout_id"])}"><input type="text" name="by" maxlength="40" '
            'placeholder="操作人" required><button type="submit" class="btn btn-sm btn-primary">恢复</button></form>'
        )
        state_tag = "<span class=\"tag tag-pass\">已启用</span>" if s["enabled"] else "<span class=\"tag tag-muted\">已暂停</span>"
        stale_tag = " <span class=\"tag tag-warn\">配置版本已变化</span>" if stale else ""  # 3.11 的 f-string 表达式里不能有反斜杠
        rows.append(
            f'<tr id="schedule-{e(s["scout_id"])}"><td>{e(scout["name"])}<div class="muted"><code>{e(s["scout_id"])}</code></div></td>'
            f'<td>{state_tag}{stale_tag}</td>'
            f'<td>{e(when)} · {e(s["timezone"])}</td><td>{e(s["next_run_at"] or "—")}</td>'
            f'<td>每次执行 ≤ {s["budget_requests"]} 次 / 每页 {s["page_size"]} 条</td><td>{e(last)}</td><td>{action}</td></tr>'
        )
    if not rows:
        return '<section class="card" id="schedule-empty"><p class="muted">还没有定时设置。</p></section>'
    return ('<section class="card" id="schedule-list"><h2 style="margin-top:0">计划</h2>'
            '<table><thead><tr><th>Scout</th><th>状态</th><th>频率 · 时区</th><th>下次执行（UTC）</th><th>评论预算</th>'
            f'<th>最近一次</th><th>操作</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
            '<form method="post" action="/schedules/tick" class="inline-form" id="schedule-tick">'
            '<input type="text" name="by" maxlength="40" placeholder="操作人" required>'
            '<button type="submit" class="btn">立即检查到点计划并执行一次</button></form>'
            '<p class="muted">时间均为 UTC。调度不是常驻进程：只有点击上面的按钮或运行 '
            '<code>python3 -m pigsy_scout.scout_schedule --db &lt;工作台库&gt;</code> 时才检查到点计划；'
            '加 <code>--loop &lt;秒&gt;</code> 可让该命令按间隔反复检查，进程退出即停止，中途退出的运行下次标为中断、游标不动。</p></section>')


def _runs_html(svc, scout_id: str) -> str:
    e = _views().e
    if not scout_id:
        return ""
    rows, steps_html = [], []
    for r in svc.store.list_runs(scout_id, limit=20):
        steps = svc.store.list_steps(r["run_id"])
        label, retry_text = run_face(svc, r)
        retry = (
            f'<form method="post" action="/schedules/runs/{e(r["run_id"])}/retry" class="inline-form">'
            '<input type="text" name="by" maxlength="40" placeholder="操作人" required>'
            f'<button type="submit" class="btn btn-sm">{retry_text}</button></form>'
            if retry_text else ""
        )
        rows.append(
            f'<tr><td><code>{e(r["run_id"])}</code></td><td>{e(r["planned_for"])} → {e(r["started_at"])}</td>'
            f'<td>{e(r["trigger_kind"])}</td><td>{e(label)}</td>'
            f'<td>{r["requests"]}</td><td>{retry}</td></tr>'
        )
        if steps:
            cells = "".join(
                f'<tr><td>{e(s["source"])}</td><td>{e(s["video_id"] or "—")}</td><td>{e(s["status"])}</td>'
                f'<td>{e(s["cursor_before"] or "—")} → {e(s["cursor_after"] or "（未推进）")}</td>'
                f'<td>{s["requests"]}</td><td>新增 {s["new_comments"]} / 迟到 {s["late_comments"]}</td>'
                f'<td class="muted">{e(s["message"])}</td></tr>' for s in steps)
            steps_html.append(
                f'<details><summary><code>{e(r["run_id"])}</code> 的分来源步骤与游标</summary>'
                '<table><thead><tr><th>来源</th><th>视频</th><th>状态</th><th>游标</th><th>请求</th><th>评论</th><th>说明</th>'
                f'</tr></thead><tbody>{cells}</tbody></table></details>')
    if not rows:
        return ""
    return ('<section class="card" id="schedule-runs"><h2 style="margin-top:0">运行历史</h2>'
            '<table><thead><tr><th>运行</th><th>计划 → 开始</th><th>触发</th><th>状态</th><th>请求（评论＋探测）</th><th>操作</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>{"".join(steps_html)}</section>')


def _get_page(app, _groups, query, _form):
    svc = _service(app)
    scout_id = _form_str(query, "scout_id").strip() or (svc.store.list()[0]["scout_id"] if svc.store.list() else "")
    body = ('<section class="card"><h1 style="margin:0 0 8px;font-size:20px">路径 B · 定时增量</h1>'
            '<p class="muted">按 Scout 和配置版本保存开关、时区、频率、预算与下次执行；每次执行按来源记录步骤与游标，'
            '成功落库才推进。</p></section>'
            + _schedule_table(svc, svc.store.list())
            + _form_html(app, svc.store.get(scout_id) if scout_id else None)
            + _runs_html(svc, scout_id))
    return _page(app, body, notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _post_save(app, _groups, _query, form):
    try:
        saved = _service(app).save(form, by=_form_str(form, "by"))
    except core.ScheduleError as exc:
        return _fail(exc)
    return _done(f'已保存 {saved["scout_id"]} 的定时设置（绑定版本 {saved["version_id"]}，'
                 f'{"已启用" if saved["enabled"] else "已暂停"}）')


def _post_toggle(app, _groups, _query, form, enabled: bool):
    svc = _service(app)
    scout_id, by = _form_str(form, "scout_id").strip(), _form_str(form, "by").strip()
    try:
        saved = svc.resume(scout_id, by=by) if enabled else svc.pause(scout_id, by=by)
    except core.ScheduleError as exc:
        return _fail(exc)
    return _done(f'{"已恢复" if enabled else "已暂停"} {scout_id}，下次执行 {saved["next_run_at"] or "（暂停中）"}')


def _post_tick(app, _groups, _query, form):
    try:
        runs = _service(app).tick()
    except Exception as exc:  # noqa: BLE001 - 执行中断也要给页面一个明确结果
        return _fail(exc)
    if not runs:
        return _done("已检查：没有到点的计划，未执行任何运行")
    svc = _service(app)
    return _done("已执行 " + "；".join(f'{r["run_id"]} {run_face(svc, r)[0]}' for r in runs))


def _post_retry(app, groups, _query, form):
    try:
        run = _service(app).retry(groups[0], by=_form_str(form, "by").strip() or "operator")
    except core.ScheduleError as exc:
        return _fail(exc)
    return _done(f'已重试 {groups[0]}：新运行 {run["run_id"]} {core.RUN_LABELS.get(run["status"], run["status"])}')


def _mount(app) -> None:
    if app.workbench is None:
        return
    _service(app)
    app.add_route("GET", PAGE_ROUTE, _get_page)
    app.add_route("POST", SAVE_ROUTE, _post_save)
    app.add_route("POST", PAUSE_ROUTE, lambda a, g, q, f: _post_toggle(a, g, q, f, enabled=False))
    app.add_route("POST", RESUME_ROUTE, lambda a, g, q, f: _post_toggle(a, g, q, f, enabled=True))
    app.add_route("POST", TICK_ROUTE, _post_tick)
    app.add_route("POST", RETRY_ROUTE, _post_retry)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
