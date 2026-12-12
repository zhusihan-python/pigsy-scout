"""本机回环 Web 入口（W1 只读历史批次 + W2 本地工作台主线与扩展路由整合）。

只监听 127.0.0.1：
- W1 历史冻结批次（/batches*）永远只读：只接受 GET，POST 等一律 405，绝不修改 data/ops-* 或 fixtures/。
- W2 工作台（默认启用，--read-only 可退回纯 W1 只读模式）：
  /scouts（探测流程首页）、/scouts/new、/scouts/<id>、/scouts/<id>/edit、/scouts/<id>/toggle、
  /scouts/<id>/run、/runs/<id>、/runs/<id>/items/<item_key>、/runs/<id>/retry、
  /sources、/sources/new、/sources/<id>、/sources/<id>/edit、/sources/<id>/preview。
- 本机写入来源保护：所有 POST 校验回环 Host、Sec-Fetch-Site、Origin 与 Referer，阻断跨站提交。
- 页面呈现协作：若独立页面 worker 已提供 pigsy_scout.webviews，自动优先委托其 render_* 函数，
  否则使用本模块内置的简洁标准表单视图。
- 扩展挂载：提供 register_web_extension(fn)、App.add_route(...)、App.add_nav_tab(...)，
  供 W2.3 论坛、W3 收益评估与 W4/W5 模块挂载。

写 f-string 的约定：外层双引号，表达式内只用单引号，不嵌套 f-string，以兼容 Python 3.11。
"""

from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import logging
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import find_tender, webstore, workbench as wb_mod
from .webstore import LOT_ID, OCID, RELEASE_ID, ROUND_ID, WebStoreError
from .workbench import WorkbenchError, WorkbenchStore

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_POST_BYTES = 1_048_576
STATIC_DIR = Path(__file__).resolve().parent / "webstatic"
STATIC = {
    "/static/app.css": ("text/css; charset=utf-8", "app.css"),
    "/static/boar.png": ("image/png", "boar.png"),
    "/static/app.js": ("application/javascript; charset=utf-8", "app.js"),
}
# 需求模拟边界：demand_pilot simulate 起的服务，以及误配了模拟库的普通服务，都只放行需求演示的路由，
# 加整页壳引用的三个静态资源；其余（含历史批次 /batches*，演示样本只是启动来源）一律 403。
# 这里逐条写死而不引用需求模块的路由常量：边界要一眼看得全，需求模块改路由时由专项测试报出差异。
DEMAND_DEMO_STATIC = ("/static/app.css", "/static/app.js", "/static/boar.png")
DEMAND_DEMO_ROUTES = (
    ("GET", re.compile(r"^/demand-pilot$")),
    ("GET", re.compile(r"^/demand-pilot/([a-z0-9][a-z0-9-]{0,63})$")),
    ("GET", re.compile(r"^/demand-pilot/([a-z0-9][a-z0-9-]{0,63})/([a-z0-9][a-z0-9-]{0,63})$")),
    ("POST", re.compile(r"^/demand-pilot/repost$")),
    ("POST", re.compile(r"^/demand-pilot/import$")),
    ("POST", re.compile(r"^/demand-pilot/import-evidence$")),
)
# 需求模块记库类别的表：只有模拟库有。需求模块不可用时，这里只能直接看这张表在不在。
DEMAND_STORE_CLASS_TABLE = "demand_store_class"
W1_ROUTES = (
    ("batches", re.compile(r"^/batches$")),
    ("batch", re.compile(r"^/batches/([a-z0-9-]+)$")),
    ("lead", re.compile(r"^/batches/([a-z0-9-]+)/leads/([^/]+)/([^/]+)/(.+)$")),
    ("notice", re.compile(r"^/batches/([a-z0-9-]+)/notices/([^/]+)$")),
    ("diagnostic", re.compile(r"^/batches/([a-z0-9-]+)/diagnostic$")),
)
ROUTES = W1_ROUTES  # 兼容 W1 引用

W2_GET_ROUTES = (
    ("scouts", re.compile(r"^/scouts$")),
    ("scout_new", re.compile(r"^/scouts/new$")),
    ("scout_detail", re.compile(r"^/scouts/([A-Za-z0-9_-]+)$")),
    ("scout_edit", re.compile(r"^/scouts/([A-Za-z0-9_-]+)/edit$")),
    ("run_detail", re.compile(r"^/runs/([A-Za-z0-9_-]+)$")),
    ("run_item", re.compile(r"^/runs/([A-Za-z0-9_-]+)/items/(.+)$")),
    ("sources", re.compile(r"^/sources$")),
    ("source_new", re.compile(r"^/sources/new$")),
    ("source_detail", re.compile(r"^/sources/([A-Za-z0-9_-]+)$")),
)
W2_POST_ROUTES = (
    ("scout_new_post", re.compile(r"^/scouts/new$")),
    ("scout_edit_post", re.compile(r"^/scouts/([A-Za-z0-9_-]+)/edit$")),
    ("scout_toggle_post", re.compile(r"^/scouts/([A-Za-z0-9_-]+)/toggle$")),
    ("scout_run_post", re.compile(r"^/scouts/([A-Za-z0-9_-]+)/run$")),
    ("run_retry_post", re.compile(r"^/runs/([A-Za-z0-9_-]+)/retry$")),
    ("source_new_post", re.compile(r"^/sources/new$")),
    ("source_edit_post", re.compile(r"^/sources/([A-Za-z0-9_-]+)/edit$")),
    ("source_preview_post", re.compile(r"^/sources/([A-Za-z0-9_-]+)/preview$")),
)

LOT_LABEL = {"*": "整包"}
BASIS = {"reported": "实报", "tentative": "暂定", "historical": "历史", "simulated": "模拟"}
TASK_STATUS = {"open": "待处理", "closed": "已关闭"}
TASK_OUTCOME = {"withdrawn": "运营撤回", "resolved": "已处理", "confirmed": "已确认", "rejected": "已拒绝",
                "expired": "超时"}
EVENT_TYPE = {"withdraw": "运营撤回", "buyer_confirmation": "买家确认", "quote": "报价",
              "buyer_advance": "买家推进", "buyer_reject": "买家拒绝", "expire": "超时"}
KIND = {"inquiry": "询价", "demo": "Demo"}
OUTCOME_LABELS = {"pass": "通过", "reject": "淘汰", "verify": "待核实", "blocked": "阻断"}
OUTCOME_BADGE = {"pass": "green", "reject": "red", "verify": "amber", "blocked": "red"}
RUN_BADGE = {"queued": "blue", "running": "blue", "succeeded": "green", "failed": "red", "blocked": "amber"}

WEB_EXTENSIONS: list = []


def register_web_extension(fn) -> None:
    """注册 Web 路由/导航扩展回调 fn(app)。供 W2.3 论坛、W3、W4/W5 在主线之外挂载。"""

    if fn not in WEB_EXTENSIONS:
        WEB_EXTENSIONS.append(fn)


def _view_module():
    """若页面 worker 交付了 pigsy_scout.webviews，则优先使用其渲染函数。"""

    try:
        return importlib.import_module("pigsy_scout.webviews")
    except ModuleNotFoundError as exc:
        if exc.name == "pigsy_scout.webviews":
            return None
        raise


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


def e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def short(sha) -> str:
    return f"{sha[:12]}…" if isinstance(sha, str) and len(sha) > 12 else (sha or "—")


def when(text) -> str:
    return e((text or "—").replace("T", " "))


def badge(text, kind: str = "grey") -> str:
    return f'<span class="badge badge-{kind}">{e(text)}</span>'


def lot_label(lot_id: str) -> str:
    return LOT_LABEL.get(lot_id, f"标段 {lot_id}")


def mode_badge(store) -> str:
    kind = "green" if store.mode == "operational" else "amber"
    return badge(store.mode_label, kind)


def ingest_badge(channel: str) -> str:
    kind = "blue" if channel == webstore.INGEST["api"] else "purple" if channel != webstore.INGEST["unknown"] else "grey"
    return badge(channel, kind)


def rate(block: dict) -> str:
    """分母为 0 时显示「0/0，暂无数据」，不给百分数。"""

    if not block["denominator"]:
        return f"{block['numerator']}/{block['denominator']}，暂无数据"
    return f"{block['numerator']}/{block['denominator']}（{block['rate']:.1%}）"


def rate_card(label: str, block: dict, note: str, anchor: str) -> str:
    value = rate(block)
    empty = " is-empty" if not block["denominator"] else ""
    return (f'<div class="rate-card"><div class="label">{e(label)}</div>'
            f'<div class="value{empty}" id="{anchor}">{e(value)}</div>'
            f'<div class="note">{note}</div></div>')


def lead_href(batch_id: str, lead: dict) -> str:
    return (f"/batches/{batch_id}/leads/{quote(lead['ocid'], safe='')}"
            f"/{quote(lead['lot_id'], safe='')}/{quote(lead['round_id'], safe='/')}")


def lead_link(batch_id: str, lead: dict, text: str) -> str:
    return f'<a href="{lead_href(batch_id, lead)}">{text}</a>'


def notice_href(batch_id: str, release_id: str) -> str:
    return f"/batches/{batch_id}/notices/{quote(release_id, safe='')}"


def check_line(difference) -> str:
    """冻结快照的核对结论：只用清单复算的报告与快照所存报告是否一致。"""

    if difference is None:
        return f'{badge("复算一致", "green")} <span class="sub">只用快照清单复算，与冻结时所存报告逐项相同</span>'
    return f'{badge("复算不一致", "red")} <span class="sub">{e(difference)}（以下数字取快照所存报告）</span>'


def sourcebar(store, *, workbench: WorkbenchStore | None = None, active_tab: str = "batches") -> str:
    if workbench is not None and active_tab != "batches":
        wb_name = e(workbench.db_path.name)
        iso = "（回放隔离库，不碰正式工作台库与历史冻结批次）" if store.mode == "replay" else "（独立工作台库，不改动 data/ops-* 历史只读批次）"
        return (f'<div class="sourcebar">{badge("本地工作台 · 本机回环", "green")}'
                f'<span>配置与后台运行保存在 <code>{wb_name}</code>{iso}。保存配置不触发采集；所有运行先做授权检查。</span></div>')
    root = e(store.root.name)
    if store.mode == "operational":
        return (f'<div class="sourcebar">{badge("真实运营数据 · 只读", "green")}'
                f'<span>数据来自本机 <code>{root}/</code> 下已冻结的批次。本页只展示，不提供任何修改、运行或外联操作。</span></div>')
    package = "、".join(e(spec.get("source_package")) for spec in store.batches.values() if spec.get("source_package"))
    missing = len(store.startup_report["optional"])
    hint = ""
    if missing:
        hint = (f'<span class="notice-hint">提示：{missing} 份公告原文缺失或与回放清单不符，'
                f'对应公告页只显示冻结清单；批次成员、线索和两项比率不受影响。</span>')
    return (f'<div class="sourcebar is-replay">{badge("回放样本 · 演示批次", "amber")}'
            f'<span>数据来自随代码交付的演示样本 <code>{root}/</code>：来源包 <code>{package}</code> 里的录制公告，'
            f'经配置入池冻结成演示批次，指标性质 simulated。不是运营批次，没有任务、事件或运营记录；'
            f'启动时已按清单核对 sha256。{hint}</span></div>')


def page(
    store,
    title: str,
    body: str,
    *,
    active_tab: str = "batches",
    workbench: WorkbenchStore | None = None,
    extra_tabs: tuple = (),
) -> str:
    brand_href = "/scouts" if workbench is not None else "/batches"
    if workbench is not None:
        tabs = [
            ("scouts", "探测流程", "/scouts"),
            ("sources", "数据源", "/sources"),
            ("batches", "批次记录", "/batches"),
        ] + list(extra_tabs)
        nav_html = "".join(
            f'<a class="tab{" is-active" if tid == active_tab else ""}" href="{e(href)}">{e(label)}</a>'
            for tid, label, href in tabs
        )
    else:
        nav_html = (
            '<span class="tab is-muted">探测流程<span class="soon">只读模式</span></span>'
            '<a class="tab is-active" href="/batches">批次记录</a>'
        )
    script_tag = ""
    if workbench is not None and (STATIC_DIR / "app.js").is_file():
        script_tag = '<script src="/static/app.js" defer></script>'
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{e(title)} · Pigsy Scout</title>"
        f'<link rel="icon" href="/static/boar.png"><link rel="stylesheet" href="/static/app.css">{script_tag}</head><body>'
        '<header class="topbar">'
        f'<a class="brand" href="{brand_href}"><img src="/static/boar.png" alt="小野猪标志">Pigsy Scout</a>'
        f'<nav class="tabs">{nav_html}</nav></header>'
        f"{sourcebar(store, workbench=workbench, active_tab=active_tab)}<main>{body}</main></body></html>"
    )


def kv(pairs) -> str:
    return '<dl class="kv">' + "".join(f"<dt>{e(key)}</dt><dd>{value}</dd>" for key, value in pairs) + "</dl>"


# ---------------------------------------------------------------- W1 只读冻结批次渲染（保持原样）


def ratio_cards(report: dict) -> str:
    counts, conf, quote_block = report["counts"], report["confirmation"], report["quote"]
    contacted = report["contacted_confirmation"]
    return '<div class="rates">' + "".join([
        rate_card("买家需求确认率", conf,
                  f"观察期已满的入池线索 {counts['matured']} 条，已确认 {counts['confirmed']} 条；未成熟 {counts['immatured']} 条",
                  "rate-confirmation"),
        rate_card("已联系线索中的确认率", contacted,
                  f"已联系 {counts['contacted']} 条，其中确认 {counts['contacted_confirmed']} 条", "rate-contacted"),
        rate_card("限时有效报价率", quote_block,
                  f"报价时限已满的已确认需求 {quote_block['denominator']} 条，按时拿到有效报价且买家推进 {quote_block['numerator']} 条",
                  "rate-quote"),
    ]) + "</div>"


def original_state(original) -> str:
    if original is None:
        return f'{badge("原文不可用", "amber")}<span class="sub">当前数据组里没有这条公告的原文，只显示冻结清单</span>'
    if not original["verified"]:
        return f'{badge("原文 sha256 与冻结快照不一致", "red")}<span class="sub">不把它当原文展示</span>'
    return badge("原文 sha256 与冻结快照一致", "green")


def leads_table(batch, report: dict) -> str:
    leads = report["leads"]
    summaries = batch.summaries()
    head = (f'<div class="card" id="leads"><div class="card-head"><h2>线索 · 冻结成员</h2>'
            f'<span class="sub">共 {len(leads)} 条，按「一个买家的一项需求」去重；同一公告的不同标段各算一条</span></div>')
    if not leads:
        return head + '<p class="sub">暂无线索。</p></div>'
    rows = []
    for index, lead in enumerate(leads, 1):
        rows_for = batch.evidence_for(lead)
        summary = next((summaries[r[2]] for r in rows_for if summaries.get(r[2])), None)
        title = summary["title"] if summary else ""
        buyer = summary["buyer"] if summary else ""
        lot_title = next((lot["title"] for lot in (summary or {}).get("lots", []) if lot["id"] == lead["lot_id"]), "")
        state = badge("已成熟" if lead["matured"] else "未成熟", "green" if lead["matured"] else "grey")
        confirmed = badge("已确认" if lead["confirmed"] else "未确认", "green" if lead["confirmed"] else "grey")
        tasks = ", ".join(f"#{t['task_id']} {e(TASK_STATUS.get(t['status'], t['status']))}" for t in batch.tasks_for(lead)) or "—"
        lot_extra = f'<br><span class="sub">{e(lot_title)}</span>' if lot_title else ""
        buyer_html = e(buyer) if buyer else '<span class="sub">—</span>'
        bound = evidence_binding_badge(batch, lead)
        rows.append(
            f'<tr data-lead-row="{e(lead["ocid"])}|{e(lead["round_id"])}|{e(lead["lot_id"])}"><td class="num">{index}</td>'
            f"<td>{buyer_html}<br><span class=\"mono\">{e(lead['ocid'])}</span></td>"
            f"<td>{e(title)}<br>{badge(lot_label(lead['lot_id']), 'blue')}{lot_extra}</td>"
            f'<td class="mono">{when(lead["first_pooled_at"])}</td><td class="mono">{when(lead["window_end"])}</td>'
            f'<td><div class="chips">{state}{confirmed}</div><span class="sub">{e(lead["quote"]["status"])}</span></td>'
            f"<td>{tasks}</td><td>{bound}</td><td>{lead_link(batch.id, lead, '查看')}</td></tr>")
    return (head + '<table><thead><tr><th>#</th><th>采购方</th><th>标的与标段</th><th>首次入池（UTC）</th>'
            '<th>观察期止（UTC）</th><th>状态</th><th>核实任务</th><th>证据绑定</th><th>操作</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table></div>")


def evidence_binding_badge(batch, lead: dict) -> str:
    ok = webstore.evidence_binding(batch.bundle, lead)
    return badge("按 lead_key 绑定一致", "green") if ok else badge("证据绑定不一致", "red")


def tasks_table(tasks: list) -> str:
    head = (f'<div class="card" id="tasks"><div class="card-head"><h2>核实任务</h2>'
            f'<span class="sub">快照内共 {len(tasks)} 项；运营开启和关闭任务都不构成买家反馈</span></div>')
    if not tasks:
        return head + '<p class="sub">快照内没有核实任务。</p></div>'
    rows = []
    for task in tasks:
        outcome = TASK_OUTCOME.get(task["outcome"], task["outcome"])
        kind = "grey" if task["status"] == "closed" else "amber"
        rows.append(
            f'<tr data-task-row="{task["task_id"]}"><td class="num">{task["task_id"]}</td>'
            f"<td>{KIND.get(task['kind'], e(task['kind']))}</td><td class=\"wrap\">{e(task['question'])}</td>"
            f"<td class=\"mono\">{e(task['candidate_id'])}</td><td class=\"mono\">{when(task['opened_at'])}</td>"
            f'<td class="mono">{when(task["closed_at"])}</td><td>{badge(outcome, kind)}</td></tr>')
    return (head + '<table><thead><tr><th>#</th><th>类型</th><th>要核实的问题</th><th>候选</th><th>开启</th><th>关闭</th><th>结果</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table></div>")


def events_card(events: list, total: int) -> str:
    head = (f'<div class="card" id="events"><div class="card-head"><h2>运营事件</h2>'
            f'<span class="sub">快照内共 {total} 条；本页只展示，不记录新事件</span></div>')
    if not events:
        return head + '<p class="sub">快照内没有运营事件。</p></div>'
    items = []
    for item in events:
        event = item["event"]
        kind = e(EVENT_TYPE.get(event.get("type"), event.get("type")))
        data_class = badge(f"数据属性 {event.get('data_class')}", "blue")
        items.append(
            f'<div class="notice notice-ok" style="margin-bottom:8px" data-event-row="{item["task_id"]}-{item["seq"]}">'
            f"<div><strong>{kind}</strong> · 任务 #{item['task_id']} · {e(event.get('by'))} · "
            f'<span class="mono">{when(item["recorded_at"])}</span> {data_class}</div>'
            f'<div class="wrap">{e(event.get("reason"))}</div></div>')
    return head + "".join(items) + "</div>"


def batch_pane(batch) -> str:
    report = batch.frozen_report
    meta = batch.meta
    store = batch.store
    leads = report["leads"]
    pooled = report["pooled_range"]
    ingest = batch.ingest_counts()
    ingest_html = " · ".join(f"{e(channel)} {count} 条" for channel, count in sorted(ingest.items()))
    data_class = badge(f"数据属性 {meta['data_class']}", "blue")
    config_version = badge(f"配置版本 {meta['config_version']}", "blue")
    out = [
        '<div class="card"><div class="card-head"><h2>冻结参数</h2><div class="chips">'
        f"{mode_badge(store)}{data_class}{config_version}</div></div>",
        kv([
            ("来源", e(meta["source_connector"])), ("排序模型", e(meta["model_id"])),
            ("截止时间（UTC）", when(meta["cutoff"])),
            ("入池窗口（UTC）", f"{when(meta['pooled_from'])} 至 {when(meta['pooled_to'])}"),
            ("观察期", f"{meta['observation_hours']} 小时（自首次入池起算）"),
            ("报价时限", f"{meta['quote_hours']} 小时（自首次合格确认起算）"),
            ("首次 / 最后入池", f"{when(pooled['first'])} / {when(pooled['last'])}"),
            ("证据入库途径", f"{ingest_html}（共 {len(batch.bundle['evidence'])} 条，按入池时的配置版本标注）"),
            ("证据白名单 sha256", f'<span class="mono">{e(short(meta["evidence_list_sha256"]))}</span>'),
            ("运营输入 sha256", f'<span class="mono">{e(short(meta["inputs_sha256"]))}</span>'),
            ("快照文件", f'<span class="mono">{e(batch.display_path)}</span>'),
            ("快照 sha256", f'<span class="mono">{e(batch.sha256)}</span>'),
            ("快照核对", check_line(batch.difference)),
        ]), "</div>", ratio_cards(report), leads_table(batch, report),
        tasks_table(batch.bundle["tasks"]),
    ]
    events = [{"task_id": t, "seq": s, "recorded_at": at, "event": event}
              for t, s, at, event in batch.bundle["events"]]
    out.append(events_card(events, len(events)))
    diagnostic = store.diagnostic(batch)
    if diagnostic is not None:
        count = len(diagnostic["report"]["leads"])
        out.append('<div class="card" id="diagnostic"><div class="card-head"><h2>采集诊断 · 另列</h2>'
                   f'{badge("不计入批次成员", "amber")}</div>'
                   f'<p style="margin:0 0 12px">全行业线索 <strong>{count}</strong> 条，只用于检查采集覆盖，'
                   f"不是本批 {len(leads)} 条冻结成员，也不进两项比率的分子分母。</p>"
                   f'<a class="button" href="/batches/{batch.id}/diagnostic">查看诊断列表</a></div>')
    return "".join(out)


def render_batches(store, *, workbench: WorkbenchStore | None = None, extra_tabs: tuple = ()) -> str:
    rows = []
    for batch in store.all_batches():
        report = batch.frozen_report
        counts = report["counts"]
        diagnostic = store.diagnostic(batch)
        diag = badge(f"采集诊断 {len(diagnostic['report']['leads'])} 条 · 另列", "amber") if diagnostic else "—"
        rows.append(
            f'<tr data-batch-row="{batch.id}"><td><a href="/batches/{batch.id}">'
            f"<strong>{e(batch.id)} · {e(batch.spec['title'])}</strong></a>"
            f'<br><span class="sub">冻结成员：{e(batch.spec["member"])}</span></td>'
            f'<td>{badge("已冻结", "green")}</td><td>{e(batch.meta["config_version"])}</td>'
            f'<td>{e(batch.meta["source_connector"])}</td>'
            f'<td class="mono">{when(batch.meta["cutoff"])}</td><td class="num">{counts["leads"]}</td>'
            f'<td class="num">{counts["matured"]} / {counts["immatured"]}</td>'
            f"<td>{e(rate(report['confirmation']))}</td><td>{e(rate(report['quote']))}</td>"
            f"<td>{diag} {check_line(batch.difference)}</td>"
            f'<td><a href="/batches/{batch.id}">查看</a></td></tr>')
    runs_section = ""
    if workbench is not None:
        recent_runs = workbench.list_runs(limit=10)
        if recent_runs:
            run_rows = []
            for r in recent_runs:
                st_label = wb_mod.RUN_STATUS_LABELS.get(r["status"], r["status"])
                dc_label = wb_mod.DATA_CLASS_LABELS.get(r["data_class"], r["data_class"])
                s = r["summary"]
                run_rows.append(
                    f'<tr data-run-row="{e(r["run_id"])}"><td><a href="/runs/{e(r["run_id"])}"><code>{e(r["run_id"])}</code></a></td>'
                    f'<td><a href="/scouts/{e(r["scout_id"])}">{e(r["version_tag"])}</a></td>'
                    f'<td>{badge(st_label, RUN_BADGE.get(r["status"], "grey"))}</td>'
                    f'<td>{badge(dc_label, "blue")}</td>'
                    f'<td>{e(r["source_id"])}</td>'
                    f'<td class="num">{s.get("evaluated_items", 0)}（通过 {s.get("passed", 0)} / 淘汰 {s.get("rejected", 0)} / 待核实 {s.get("verify", 0)}）</td>'
                    f'<td class="mono">{when(r["created_at"])}</td>'
                    f'<td><a href="/runs/{e(r["run_id"])}">查看运行</a></td></tr>'
                )
            runs_section = (
                '<div class="card"><div class="card-head"><h2>工作台最近运行记录</h2>'
                '<span class="sub">独立保存于工作台库，与上方只读历史冻结批次完全隔离</span></div>'
                '<table><thead><tr><th>运行 ID</th><th>配置版本</th><th>状态</th><th>数据属性</th><th>数据源</th>'
                '<th>当批成员</th><th>创建时间（UTC）</th><th>操作</th></tr></thead>'
                f"<tbody>{''.join(run_rows)}</tbody></table></div>"
            )
    body = (
        f'<div class="page-head"><h1>批次记录</h1>{mode_badge(store)}</div>'
        '<div class="card"><div class="card-head"><h2>冻结批次</h2>'
        '<span class="sub">每个批次按入池时冻结的成员、观察期和报价时限展示；两项比率无成熟样本时显示「0/0，暂无数据」</span></div>'
        '<table><thead><tr><th>批次</th><th>状态</th><th>配置版本</th><th>来源</th><th>截止（UTC）</th><th>线索</th>'
        '<th>成熟 / 未成熟</th><th>买家需求确认率</th><th>限时有效报价率</th><th>其他</th><th>操作</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
        f'<div class="card-foot">共 {len(rows)} 个批次 · 展示模式：{e(store.mode_label)}</div></div>'
        f"{runs_section}"
    )
    return page(store, "批次记录", body, active_tab="batches", workbench=workbench, extra_tabs=extra_tabs)


def render_batch(store, batch_id: str, *, workbench: WorkbenchStore | None = None, extra_tabs: tuple = ()) -> str:
    batch = store.batch(batch_id)
    title = e(batch.spec["title"])
    member = badge(f"冻结成员：{batch.spec['member']}", "green")
    body = (
        f'<div class="page-head"><h1>{e(batch_id)} · {title}</h1>{member}{mode_badge(store)}'
        f'<div class="crumbs"><a href="/batches">批次记录</a> / {e(batch_id)}</div></div>{batch_pane(batch)}')
    return page(store, f"{batch_id} · {batch.spec['title']}", body, active_tab="batches", workbench=workbench, extra_tabs=extra_tabs)


def render_lead(store, batch_id: str, ocid: str, lot_id: str, round_id: str, *, workbench: WorkbenchStore | None = None, extra_tabs: tuple = ()) -> str:
    batch = store.batch(batch_id)
    try:
        lead = batch.lead(ocid, round_id, lot_id)
    except WebStoreError:
        raise NotFound() from None
    rows = batch.evidence_for(lead)
    tasks = batch.tasks_for(lead)
    events = batch.events_for(lead["task_ids"])
    candidates = batch.candidates_for(lead)
    notices = []
    for row in rows:
        try:
            notices.append(batch.notice(row[2]))
        except WebStoreError:
            notices.append(None)
    release = next((n["release"] for n in notices if n and n["release"]), None) or {}
    lot_title = next((lot["title"] for lot in release.get("lots", []) if lot["id"] == lot_id), "")
    title, buyer = release.get("title") or "", release.get("buyer") or ""
    mature_kind = "green" if lead["matured"] else "grey"
    confirm_kind = "green" if lead["confirmed"] else "grey"
    contact_kind = "green" if lead["contacted"] else "grey"
    evidence_items = []
    for row, notice in zip(rows, notices):
        link = notice_href(batch_id, row[2])
        channel = webstore.ingest_channel(row[5], store.mode)
        lots = ", ".join(row[8]) if len(row) > 8 else "未记录"
        state = original_state(notice["original"]) if notice else f'{badge("原文不可用", "amber")}'
        evidence_items.append(
            f'<li data-evidence-row="{e(row[2])}">公告 <a href="{link}">{e(row[2])}</a> · 发布 {when(row[3])} · '
            f"观察 {when(row[4])} 入库途径 {ingest_badge(channel)} {state}"
            f'<br><span class="sub">原文 sha256 <span class="mono">{e(short(row[7]))}</span> · 原文标段 {e(lots)} · '
            f"入池配置版本 <span class=\"mono\">{e(row[5])}</span></span></li>")
    official = release.get("url") or ""
    official_html = ""
    if official:
        official_html = (f'<a href="{e(official)}" target="_blank" rel="noopener noreferrer nofollow">官方公告页 ↗</a>')
    candidate_items = []
    for candidate in candidates:
        demand, supply, cost = candidate["demand"], candidate["supply_fit"], candidate["verify_cost"]
        procurement = candidate.get("procurement")
        hours = f" · 估计 {e(cost.get('estimated_hours'))} 小时" if cost.get("estimated_hours") else ""
        quantity = demand.get("buyer_quantity")
        quantity_text = e(quantity) if quantity is not None else "未知"
        procurement_html = f'<div class="sub wrap">采购：{e(procurement["source"])}</div>' if procurement else ""
        candidate_items.append(
            '<div class="notice notice-ok"><div class="chips">'
            f"{badge('需求', 'blue')}{badge(BASIS.get(demand['basis'], demand['basis']))}"
            f"{badge('供给适配 ' + supply['category'])}{badge(BASIS.get(supply['basis'], supply['basis']))}</div>"
            f'<div class="wrap">{e(demand["source"])}</div>'
            f'<div class="sub wrap">供给判断：{e(supply["note"])}</div>'
            f'<div class="sub wrap">核实成本：{e(cost["source"])}{hours}</div>{procurement_html}'
            f'<div class="sub mono">{e(candidate["candidate_id"])} · 买家数量 {quantity_text}</div></div>')
    task_items = []
    for task in tasks:
        task_items.append(
            f'<li data-task-row="{task["task_id"]}">任务 #{task["task_id"]} · {KIND.get(task["kind"], e(task["kind"]))} · '
            f"{badge(TASK_STATUS.get(task['status'], task['status']))}"
            f"{badge(TASK_OUTCOME.get(task['outcome'], task['outcome']), 'amber')}"
            f'<div class="wrap">{e(task["question"])}</div>'
            f'<div class="sub">开启 {when(task["opened_at"])} · 关闭 {when(task["closed_at"])} · 负责人 {e(task["owner"])} · '
            f"数据属性 {e(task['data_class'])}</div></li>")
    lot_html = badge(lot_label(lot_id), "blue")
    lot_value = f"<strong>{e(lot_title)}</strong>" if lot_title else lot_html
    body = (
        f'<div class="page-head"><h1>{e(buyer or ocid)}</h1>{lot_html}{mode_badge(store)}'
        f'<div class="crumbs"><a href="/batches">批次记录</a> / '
        f'<a href="/batches/{e(batch_id)}">{e(batch_id)} · {e(batch.spec["title"])}</a> / 线索</div></div>'
        f'<div class="card"><div class="card-head"><h2>{e(title or "（标题不可用）")}</h2><div class="chips">{official_html}</div></div>'
        + kv([
            ("采购轮次", f'<span class="mono">{e(lead["round_id"])}</span>'),
            ("OCID", f'<span class="mono">{e(ocid)}</span>'),
            ("标段", f"{lot_html} {lot_value}"),
            ("去重线索键 lead_key", f'<span class="mono">{e(lead["lead_key"])}</span>'),
            ("所属公告", ", ".join(e(r[2]) for r in rows)),
            ("证据绑定", evidence_binding_badge(batch, lead)),
            ("首次入池（UTC）", f'<span class="mono">{when(lead["first_pooled_at"])}</span>'),
            ("观察期止（UTC）", f'<span class="mono">{when(lead["window_end"])}</span>'),
            ("观察期", badge("已成熟" if lead["matured"] else "未成熟", mature_kind)),
            ("原因", f'<span class="wrap">{e(lead["reason"])}</span>'),
            ("买家确认", badge("已确认" if lead["confirmed"] else "未确认", confirm_kind)),
            ("联系", badge("已联系" if lead["contacted"] else "未联系", contact_kind)),
            ("报价状态", e(lead["quote"]["status"])),
        ]) + "</div>"
        '<div class="grid-2"><div class="card" id="evidence"><div class="card-head"><h2>公告与证据</h2>'
        f'<span class="sub">按完整 lead_key 绑定；原文经冻结 sha256 核对后才取展示字段</span></div><ul>{"".join(evidence_items)}</ul></div>'
        '<div class="card" id="inputs"><div class="card-head"><h2>运营输入</h2><span class="sub">冻结时的判断，标注实报 / 暂定</span></div>'
        f'{"".join(candidate_items) or "<p class=sub>冻结快照内没有这条线索的运营输入。</p>"}</div></div>'
        f'<div class="grid-2"><div class="card" id="tasks"><div class="card-head"><h2>核实任务</h2></div>'
        f'<ul>{"".join(task_items) or "<li class=sub>没有核实任务。</li>"}</ul></div>'
        f"<div>{events_card(events, len(events))}</div></div>")
    return page(store, f"{buyer or ocid} · 线索", body, active_tab="batches", workbench=workbench, extra_tabs=extra_tabs)


def render_notice(store, batch_id: str, release_id: str, *, workbench: WorkbenchStore | None = None, extra_tabs: tuple = ()) -> str:
    batch = store.batch(batch_id)
    try:
        notice = batch.notice(release_id)
    except WebStoreError:
        raise NotFound() from None
    release = notice["release"] or {}
    original = notice["original"]
    lots = "".join(
        f"<li>{badge(lot_label(lot['id']), 'blue')} {e(lot['title'])}</li>" for lot in release.get("lots", []))
    owners = [lead for lead in batch.frozen_report["leads"] if notice["ocid"] in lead["ocids"]]
    owner_html = "".join(
        lead_link(batch_id, lead, f"{badge(lot_label(lead['lot_id']), 'blue')} {e(lead['round_id'])}")
        for lead in owners) or "<li>—</li>"
    attr = "真实运营数据 · 原文" if store.mode == "operational" else "回放样本 · 原文"
    warn, raw_html = "", ""
    if original is None:
        warn = ('<div class="notice notice-warn" id="original-state"><strong>原文不可用。</strong>'
                '当前数据组里没有这条公告的原文文件；下面保留冻结清单里的信息，不给标题、采购方等取自原文的字段。</div>')
    elif not original["verified"]:
        warn = ('<div class="notice notice-bad" id="original-state"><strong>原文 sha256 与冻结快照不一致。</strong>'
                '这份文本不是冻结时的原文，不展示。</div>')
    else:
        raw_html = ('<div class="card"><div class="card-head"><h2>接口原文（OCDS release JSON）</h2>'
                    '<span class="sub">逐字展示历史库 / 回放文件里的原文，不改写</span></div>'
                    f'<pre class="raw" id="raw-ocds">{e(original["raw"])}</pre></div>')
    web_txt = notice["web"]
    if web_txt:
        web_html = ('<details><summary>采集时留存的官方公告网页文本</summary>'
                    f'<p class="sub">{e(web_txt["title"])} · 抓取于 {e(web_txt["fetched_at"])} · <span class="mono">{e(web_txt["url"])}</span></p>'
                    f'<pre class="raw">{e(web_txt["text"])}</pre></details>')
    else:
        web_html = '<p class="sub">这条公告没有留存网页文本。</p>'
    official = release.get("url") or ""
    official_html = ""
    if official:
        official_html = (f'<div class="sub">官方页：<a href="{e(official)}" target="_blank" rel="noopener noreferrer nofollow">'
                          f"{e(official)} ↗</a>（外部链接，本服务不代为访问）</div>")
    body = (
        f'<div class="page-head"><h1>公告 {e(release_id)}</h1>{mode_badge(store)}'
        f"{badge(attr, 'green' if store.mode == 'operational' else 'amber')}"
        f'<div class="crumbs"><a href="/batches">批次记录</a> / '
        f'<a href="/batches/{e(batch_id)}">{e(batch_id)} · {e(batch.spec["title"])}</a> / 公告原文</div></div>'
        f"{warn}"
        f'<div class="card"><div class="card-head"><h2>{e(release.get("title") or "（标题不可用）")}</h2>{official_html}</div>'
        + kv([
            ("展示模式", mode_badge(store)),
            ("入库途径", f"{ingest_badge(notice['ingest'])} <span class=\"mono\">{e(notice['config_version'])}</span>"),
            ("来源", e(notice["source"])),
            ("采购方", e(release.get("buyer") or "—")),
            ("OCID", f'<span class="mono">{e(notice["ocid"])}</span>'),
            ("采购轮次", f'<span class="mono">{e(notice["round_id"])}</span>'),
            ("发布时间（UTC）", f'<span class="mono">{when(notice["release_date"])}</span>'),
            ("观察时间（UTC）", f'<span class="mono">{when(notice["observed_at"])}</span>'),
            ("投标截止", f'<span class="mono">{when(release.get("deadline"))}</span>'),
            ("公告状态", e(release.get("status") or "—")),
            ("采购分类", e(release.get("classification") or "—")),
            ("证据核对", f'{original_state(original)}<div class="sub mono">{e(notice["frozen_sha256"])}</div>'),
            ("原文标段", f'<ul style="margin:0;padding-left:18px">{lots or "<li>未记录</li>"}</ul>'),
            ("本批中引用它的线索", f'<ul style="margin:0;padding-left:18px">{owner_html}</ul>'),
        ]) + "</div>"
        f'<div class="card">{web_html}</div>{raw_html}')
    return page(store, f"公告 {release_id}", body, active_tab="batches", workbench=workbench, extra_tabs=extra_tabs)


def render_diagnostic(store, batch_id: str, *, workbench: WorkbenchStore | None = None, extra_tabs: tuple = ()) -> str:
    batch = store.batch(batch_id)
    diagnostic = store.diagnostic(batch)
    if diagnostic is None:
        raise NotFound()
    leads = diagnostic["report"]["leads"]
    member_count = len(batch.frozen_report["leads"])
    releases_by_ocid = {}
    for row in diagnostic["evidence"]:
        releases_by_ocid.setdefault(row[1], set()).add(row[2])
    rows = []
    for index, lead in enumerate(leads, 1):
        releases = ", ".join(sorted(releases_by_ocid.get(lead["ocid"], ())))
        mature_kind = "green" if lead["matured"] else "grey"
        rows.append(
            f'<tr data-diagnostic-row="{index}"><td class="num">{index}</td><td class="mono">{e(lead["ocid"])}</td>'
            f"<td>{badge(lot_label(lead['lot_id']), 'blue')}</td><td class=\"mono\">{e(releases)}</td>"
            f'<td class="mono">{when(lead["first_pooled_at"])}</td><td class="mono">{when(lead["window_end"])}</td>'
            f"<td>{badge('已成熟' if lead['matured'] else '未成熟', mature_kind)}</td></tr>")
    count = len(leads)
    diag_class = diagnostic["data_class"]
    table = ('<div class="card"><div class="card-head"><h2>全行业线索</h2>'
             f'<span class="sub">共 {count} 条；只列出，不开详情页，不进两项比率</span></div>'
             '<table><thead><tr><th>#</th><th>OCID</th><th>标段</th><th>公告</th><th>首次入池（UTC）</th><th>观察期止（UTC）</th><th>状态</th></tr></thead><tbody>'
             + "".join(rows) + "</tbody></table></div>")
    if diagnostic["difference"] is None:
        check = f'{badge("复算一致", "green")} <span class="sub">只用快照清单复算，与冻结时所存报告逐项相同</span>'
    else:
        check = f'{badge("复算不一致", "red")} <span class="sub">{e(diagnostic["difference"])}</span>'
    body = (
        f'<div class="page-head"><h1>{e(batch_id)} · 采集诊断</h1>'
        f'{badge(f"不是冻结成员（本批 {member_count} 条）", "amber")}{mode_badge(store)}'
        f'<div class="crumbs"><a href="/batches">批次记录</a> / '
        f'<a href="/batches/{e(batch_id)}">{e(batch_id)} · {e(batch.spec["title"])}</a> / 采集诊断</div></div>'
        f'<div class="notice notice-warn"><strong>仅用于采集诊断。</strong>这里的 {count} 条是采集窗口内接口与网页补入的全部线索，'
        f"用来检查采集覆盖和漏检；它们<strong>不是</strong>本批 {e(batch.spec['member'])} 的 {member_count} 条冻结成员，"
        '也不计入买家需求确认率和限时有效报价率。</div>'
        '<div class="card"><div class="card-head"><h2>诊断快照</h2>'
        f"{badge(f'数据属性 {diag_class}', 'blue')}</div>"
        + kv([
            ("快照文件", f'<span class="mono">{e(diagnostic["display_path"])}</span>'),
            ("快照 sha256", f'<span class="mono">{e(diagnostic["sha256"])}</span>'),
            ("线索", f"{count} 条"),
            ("数据属性", e(diagnostic["data_class"])),
            ("快照核对", check),
        ]) + "</div>" + table)
    return page(store, f"{batch_id} · 采集诊断", body, active_tab="batches", workbench=workbench, extra_tabs=extra_tabs)


# ---------------------------------------------------------------- 应用路由：W1 只读 + W2 工作台 + W3/W4/W5/论坛扩展
#
# 页面呈现全部委托 pigsy_scout.webviews（生产模块），本文件不再内置任何重复页面或假数据。
# 路由优先级：W1 历史批次（只读）→ W3 收益评估路由 → W4/W5 跟进路由 → W2.3 论坛 API → W2 主线。
# W3/W4 的 /runs/<id>/items/<key>/... 比 W2 的商机详情更具体，必须先匹配。


def _first(mapping: dict, key: str, default: str = "") -> str:
    vals = mapping.get(key)
    return vals[0] if vals else default


def _router_response(resp) -> tuple:
    """把扩展路由的 (status, headers_dict, body) 转成主线形状。W3 的 303 把 Location 放在 headers 里，
    主线 _send 从 body 取地址——这里显式搬过去，保证原生 POST 后 303 跳回正确记录。"""

    status, hdrs, body = resp
    if status in (301, 302, 303, 307, 308) and hdrs:
        location = hdrs.get("Location") or hdrs.get("location")
        if location:
            return status, "text/plain; charset=utf-8", location.encode("ascii")
    return status, (hdrs or {}).get("Content-Type", "text/html; charset=utf-8"), body


def _redirect(location: str) -> tuple:
    return 303, "text/plain; charset=utf-8", location.encode("ascii")


def _html(status: int, text: str) -> tuple:
    return status, "text/html; charset=utf-8", text.encode("utf-8")


def _store_is_simulated(db_path) -> bool:
    """工作台库是不是需求模拟库。只读打开（mode=ro），路径不对也不会凭空建出库，不发任何写语句。

    确认不了的一律按模拟库处理，不默认放行，与需求模块「既不当运营库读，也不当模拟库用」一致：
    类别表异常、库读不出来；需求模块不可用或还没有持久类别时，直接看类别表——表在就确认不了。
    只有「没有类别表」才算普通库：普通库、旧库、空库都是这个样子。"""

    try:
        demand_pilot = importlib.import_module("pigsy_scout.demand_pilot")
    except ImportError:
        demand_pilot = None
    simulated = getattr(demand_pilot, "SIMULATED", None)
    store_class = getattr(demand_pilot, "store_class", None)
    if simulated is None or not callable(store_class):
        demand_pilot, store_class = None, None
    refused = (sqlite3.Error, OSError, ValueError)
    if demand_pilot is not None:
        refused += (demand_pilot.DemandPilotError,)
    try:
        conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=15.0)
        try:
            if store_class is None:
                found = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                                     (DEMAND_STORE_CLASS_TABLE,)).fetchone()
                return found is not None
            return store_class(conn) == demand_pilot.SIMULATED
        finally:
            conn.close()
    except refused:
        return True


class App:
    def __init__(self, store, workbench: WorkbenchStore | None = None, *, extensions: bool = True):
        self.store = store
        self.workbench = workbench
        self.extra_routes: list[tuple[str, re.Pattern, object]] = []
        self.extra_nav_tabs: list[tuple[str, str, str]] = []
        self.assess_router = None
        self.follow_router = None
        self.forum = None
        self.modules = {}
        # 需求模拟标记：只有 demand_pilot simulate 命令在本进程里给自己建的服务置 True；
        # 没有任何请求参数、请求头或路由能改它。工作台库是不是模拟库，首次用到时才读，读到后记住。
        self.demand_simulation = False
        self._simulated_store: bool | None = None
        if workbench is not None and extensions:
            self._mount_extensions()
        for ext in WEB_EXTENSIONS:
            ext(self)

    def _mount_extensions(self) -> None:
        """挂载可选模块；缺哪个模块就只少哪一块，不影响主线启动。"""

        import logging

        log = logging.getLogger("pigsy_scout.web")
        wb = self.workbench
        try:
            from pigsy_scout import forum_workbench

            forum_workbench.register()
            forum_workbench.ensure_sources(wb)
            self.forum = forum_workbench
            self.modules["forum"] = True
        except Exception as exc:  # noqa: BLE001 - 可选模块，记录后继续
            log.warning("论坛模块未挂载：%s", exc)
        try:
            from pigsy_scout import webassess, webassess_ui

            store = webassess.AssessmentStore(wb.db_path)
            self.assess_router = webassess_ui.AssessmentRouter(
                store, webassess.WorkbenchResolver(wb), render_page_fn=self._extension_page
            )
            self.modules["assess"] = True
        except Exception as exc:  # noqa: BLE001
            log.warning("收益评估模块未挂载：%s", exc)
        try:
            from pigsy_scout import opportunity_traces, webfollow, webfollow_ui

            follow_store = webfollow.FollowStore(
                wb.db_path, project_dir=wb.project_dir, workbench=wb, w1_store=self.store,
                assessment_store=getattr(self.assess_router, "store", None),
            )
            # 整份公告条目有没有验证表之外的操作痕迹：与商机中心同一份只读判据（G2 LOT · D3 · WIRE）。
            # 这里没有管理 API 注入的视图，五类痕迹都读同一张工作台库；不接入则被标段覆盖的整包一条也不排除。
            follow_store.operator_traces_view = opportunity_traces.table_view(wb.db_path, wb)
            handover_store = None
            try:
                from pigsy_scout.webfollow_w5 import HandoverStore

                handover_store = HandoverStore(
                    wb.db_path, follow_store=follow_store, workbench=wb,
                    assessment_store=getattr(self.assess_router, "store", None),
                )
                self.modules["handover"] = True
            except Exception as exc:  # noqa: BLE001 - W5 可选；缺失时 /opportunities/*/followup 返回 501
                logging.getLogger("pigsy_scout.web").warning("W5 交接模块未挂载：%s", exc)
            self.follow_router = webfollow_ui.FollowRouter(
                follow_store, handover_store=handover_store,
                default_mode="simulated" if self.store.mode == "replay" else "operational",
            )
            self.follow_router.handover_store = handover_store
            self.modules["follow"] = True
        except Exception as exc:  # noqa: BLE001
            log.warning("验证跟进模块未挂载：%s", exc)

    def _extension_page(self, title: str, body: str) -> str:
        """W3 独立页面共用主线页面壳，保持同一导航。"""

        views = webviews
        return views.render_page(
            title, body, active_tab="scouts",
            sourcebar_html=self._sourcebar_html(),
        )

    def _sourcebar_html(self) -> str:
        wb = self.workbench
        if wb is None:
            return ""
        if getattr(wb, "replay_only", False):
            return (f'<div class="notice notice-warn" id="replay-only-banner"><strong>显式 --replay · 纯回放模式。</strong>'
                    f'本服务承诺不请求真实外网：新建默认选录制来源；预览、运行、定时与既有版本的真实在线来源'
                    f'一律在联网前阻断并说明原因。工作台库 <code>{e(wb.db_path.name)}</code> 为隔离库，'
                    '反馈与评估均为模拟，不进入运营数据。需要真实采集请不带 --replay 启动。</div>')
        if self.store.mode == "replay":
            return (f'<div class="notice notice-warn">回放样本 · 工作台库 <code>{e(wb.db_path.name)}</code> 为隔离库，'
                    '不读取本机真实运营批次，也不改动 data/ops-*。</div>')
        return (f'<div class="notice notice-ok">本地工作台 · 本机回环 · 独立库 <code>{e(wb.db_path.name)}</code>；'
                '历史冻结批次只读。保存配置不触发采集，运行前先做授权检查。</div>')

    # ---- 扩展注册（W2.3 / W3 / W4 / W5）

    def add_route(self, method: str, pattern, handler) -> None:
        compiled = re.compile(pattern) if isinstance(pattern, str) else pattern
        self.extra_routes.append((method.upper(), compiled, handler))

    def add_nav_tab(self, tab_id: str, label: str, href: str) -> None:
        if not any(t[0] == tab_id for t in self.extra_nav_tabs):
            self.extra_nav_tabs.append((tab_id, label, href))

    # ---- 请求来源保护

    def _host_ok(self, host) -> bool:
        """拒绝非回环 Host，挡住 DNS 重绑定。"""

        if not host:
            return False
        hostname = host.rsplit(":", 1)[0] if ":" in host else host
        return hostname in ("127.0.0.1", "localhost")

    def _write_origin_ok(self, headers: dict, host: str) -> bool:
        """本机写入来源保护：阻断跨站 Origin / Sec-Fetch-Site / Referer 发起的 POST。"""

        norm = {k.lower(): v for k, v in (headers or {}).items()}
        sec_fetch = (norm.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch and sec_fetch not in ("same-origin", "none"):
            return False
        origin = (norm.get("origin") or "").strip()
        if origin:
            # "null" 是浏览器在不透明来源（沙箱 iframe、data: 页、重定向后）下发出的 Origin，
            # 不是本机同源表单；本机同源的原生表单会给出 http://127.0.0.1:<port>。
            if origin.lower() == "null":
                return False
            parts = urlsplit(origin)
            if parts.scheme != "http" or parts.netloc.lower() != host.lower():
                return False
        referer = (norm.get("referer") or "").strip()
        if referer and not origin:
            parts = urlsplit(referer)
            if parts.scheme != "http" or parts.netloc.lower() != host.lower():
                return False
        return True

    # ---- 需求模拟边界

    def _opens_simulated_store(self) -> bool:
        if self.workbench is None:
            return False
        if self._simulated_store is None:
            self._simulated_store = _store_is_simulated(self.workbench.db_path)
        return self._simulated_store

    def _demand_demo_gate(self, method: str, path: str):
        """模拟服务（或误配了模拟库的普通服务）只放行需求演示路由与静态资源。

        放行返回 None，拒绝返回 403 页。需求路由一律放行，由需求模块按「标记与库类别是否一致」
        决定 200 还是 409，这里的拒绝不替代它。"""

        simulated = bool(self.demand_simulation)
        if not simulated and not self._opens_simulated_store():
            return None
        target = urlsplit(path).path
        if method == "GET" and target in DEMAND_DEMO_STATIC:
            return None
        if any(method == allowed and pattern.fullmatch(target) for allowed, pattern in DEMAND_DEMO_ROUTES):
            return None
        if simulated:
            return self._error(403, "需求模拟服务只开放需求演示（/demand-pilot）及其静态资源，"
                                    "不提供运营页面、动作、运行与写入。运营请另起普通工作台。")
        return self._error(403, "本工作台库是需求模拟库（simulated），普通服务不读也不写它："
                                "不提供运营页面、动作、运行与写入。需求演示请用 demand_pilot simulate 命令打开。")

    def _not_found(self) -> NotFound:
        return NotFound()

    def is_interactive_page(self, path: str) -> bool:
        """工作台交互页（有表单）用 same-origin 保留 Referer；W1 历史批次只读页保持 no-referrer。"""

        if self.workbench is None:
            return False
        p = urlsplit(path).path
        return not (p == "/batches" or p.startswith("/batches/"))

    # ---- GET

    def get(self, path: str, host):
        if not self._host_ok(host):
            return self._error(403, "只接受本机回环地址的请求")
        refused = self._demand_demo_gate("GET", path)
        if refused is not None:
            return refused
        parts = urlsplit(path)
        if parts.fragment:
            raise NotFound()

        for name, pattern in W1_ROUTES:
            found = pattern.match(parts.path)
            if found:
                if parts.query:
                    raise NotFound()
                html = self._render_w1(name, [unquote(part) for part in found.groups()])
                return 200, "text/html; charset=utf-8", html.encode("utf-8")

        if parts.path == "/":
            if parts.query:
                raise NotFound()
            return 303, "text/plain; charset=utf-8", (b"/scouts" if self.workbench else b"/batches")

        if parts.path in STATIC:
            if parts.query:
                raise NotFound()
            fpath = STATIC_DIR / STATIC[parts.path][1]
            if not fpath.is_file():
                raise NotFound()
            return 200, STATIC[parts.path][0], fpath.read_bytes()

        if self.workbench is None:
            raise NotFound()

        query = parse_qs(parts.query, keep_blank_values=True)

        # W3 收益评估（含静态样式与独立页面）
        if self.assess_router is not None:
            resp = self.assess_router.dispatch("GET", parts.path, parts.query, b"")
            if resp is not None:
                return _router_response(resp)

        # W4 / W5 验证与跟进
        if self.follow_router is not None:
            resp = self.follow_router.dispatch("GET", path, query=query)
            if resp is not None:
                return resp

        # W2.3 论坛 API（JSON）
        if self.forum is not None:
            status, payload = self.forum.handle(self.workbench, "GET", parts.path, {})
            if status != 404:
                return status, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8")

        for method, pattern, handler in self.extra_routes:
            if method == "GET" and pattern.match(parts.path):
                return handler(self, [unquote(p) for p in pattern.match(parts.path).groups()], query, {})

        html = self._render_w2_get(parts.path, query)
        html = self._with_replay_banner(html)
        return 200, "text/html; charset=utf-8", html.encode("utf-8")

    def _render_w1(self, name: str, args: list) -> str:
        store, wb = self.store, self.workbench
        if name == "batches":
            runs_section = ""
            if wb is not None:
                try:
                    runs_section = webviews.render_runs_section(wb, legacy_batches_html=self._legacy_batches_html(store))
                except Exception:  # noqa: BLE001 - 运行卡片失败不退化历史只读页
                    runs_section = self._legacy_batches_html(store)
            shell = (
                webviews.render_page("批次记录", runs_section, active_tab="batches", sourcebar_html=self._sourcebar_html())
                if wb is not None else page(store, "批次记录", self._legacy_batches_html(store))
            )
            return shell
        batch_id = args[0]
        if batch_id not in store.batches:
            raise NotFound()
        kwargs = {"workbench": wb, "extra_tabs": tuple(self.extra_nav_tabs)}
        if name == "batch":
            return render_batch(store, batch_id, **kwargs)
        if name == "lead":
            if not (OCID.fullmatch(args[1]) and LOT_ID.fullmatch(args[2]) and ROUND_ID.fullmatch(args[3])):
                raise NotFound()
            return render_lead(store, batch_id, args[1], args[2], args[3], **kwargs)
        if name == "notice":
            if not RELEASE_ID.fullmatch(args[1]):
                raise NotFound()
            return render_notice(store, batch_id, args[1], **kwargs)
        return render_diagnostic(store, batch_id, **kwargs)

    def _legacy_batches_html(self, store) -> str:
        """W1 只读冻结批次表（原 render_batches 的表格部分，保持 data-batch-row 等既有断言）。"""

        rows = []
        for batch in store.all_batches():
            report = batch.frozen_report
            counts = report["counts"]
            diagnostic = store.diagnostic(batch)
            diag = badge(f"采集诊断 {len(diagnostic['report']['leads'])} 条 · 另列", "amber") if diagnostic else "—"
            rows.append(
                f'<tr data-batch-row="{batch.id}"><td><a href="/batches/{batch.id}">'
                f"<strong>{e(batch.id)} · {e(batch.spec['title'])}</strong></a>"
                f'<br><span class="sub">冻结成员：{e(batch.spec["member"])}</span></td>'
                f'<td>{badge("已冻结", "green")}</td><td>{e(batch.meta["config_version"])}</td>'
                f'<td>{e(batch.meta["source_connector"])}</td>'
                f'<td class="mono">{when(batch.meta["cutoff"])}</td><td class="num">{counts["leads"]}</td>'
                f'<td class="num">{counts["matured"]} / {counts["immatured"]}</td>'
                f"<td>{e(rate(report['confirmation']))}</td><td>{e(rate(report['quote']))}</td>"
                f"<td>{diag} {check_line(batch.difference)}</td>"
                f'<td><a href="/batches/{batch.id}">查看</a></td></tr>')
        return (
            '<div class="page-head"><h1>历史冻结批次</h1>' + mode_badge(store) + '</div>'
            '<div class="card"><div class="card-head"><h2>冻结批次 · 只读</h2>'
            '<span class="sub">按入池时冻结的成员、观察期和报价时限展示；两项比率无成熟样本时显示「0/0，暂无数据」</span></div>'
            '<table><thead><tr><th>批次</th><th>状态</th><th>配置版本</th><th>来源</th><th>截止（UTC）</th><th>线索</th>'
            '<th>成熟 / 未成熟</th><th>买家需求确认率</th><th>限时有效报价率</th><th>其他</th><th>操作</th></tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>"
            f'<div class="card-foot">共 {len(rows)} 个批次 · 展示模式：{e(store.mode_label)}</div></div>'
        )

    def _with_replay_banner(self, html: str) -> str:
        """显式 --replay 模式：在工作台每页 <main> 顶部注入纯回放承诺横幅。
        页面壳由 webviews 提供，这里在路由层注入，不依赖页面函数签名。"""

        if not getattr(self.workbench, "replay_only", False):
            return html
        if 'id="replay-only-banner"' in html:
            return html
        banner = self._sourcebar_html()
        marker = "<main>"
        if marker not in html:
            return html
        return html.replace(marker, marker + banner, 1)

    def _default_source_for(self, path_type: str) -> str | None:
        """新建页默认数据源。显式 --replay 模式下选该路径的录制来源（真实在线来源不作默认）；
        普通启动保持页面自身的默认顺序。"""

        if not getattr(self.workbench, "replay_only", False):
            return None
        return self._first_recorded_source(path_type)

    # 历史上唯一的论坛录制来源：--replay 下桌游在线来源固定映射到它，不靠列表顺序
    LEGACY_FORUM_REPLAY = "forum-synthetic-replay"

    def _first_recorded_source_of_connector(self, connector: str, site: str | None = None) -> str | None:
        """同一连接器下的录制来源；绝不跨连接器改类型（论坛在线来源 → 论坛合成回放，不会变成采购/博主）。

        - 给了 site（论坛 API 站点参数）：只返回**同站点**的录制来源；没有同站样本时，只有历史的
          桌游站点固定映射到通用论坛样本，其余站点一律返回 None——页面会提示未改选，不会悄悄换成
          另一个论坛。
        - 没给 site（采购、博主等不带站点的连接器，或论坛的新建页默认）：返回通用录制来源，即站点
          不对应任何在线来源的那一个；没有通用样本才取列表首个。
        """

        sources = self.workbench.list_sources()
        recorded = [s for s in sources
                    if s["connector"] == connector and wb_mod.source_is_recorded(s)]
        if not recorded:
            return None
        if site:
            for s in recorded:
                if (s.get("config") or {}).get("site") == site:
                    return s["source_id"]
            if site == "boardgames" and any(s["source_id"] == self.LEGACY_FORUM_REPLAY for s in recorded):
                return self.LEGACY_FORUM_REPLAY
            return None
        live_sites = {(s.get("config") or {}).get("site") for s in sources
                      if s["connector"] == connector and not wb_mod.source_is_recorded(s)}
        generic = [s for s in recorded if (s.get("config") or {}).get("site") not in live_sites]
        pool = generic or recorded
        legacy = [s for s in pool if s["source_id"] == self.LEGACY_FORUM_REPLAY]
        return (legacy or pool)[0]["source_id"]

    def _apply_forum_default_keywords(self, parsed: dict, form: dict) -> None:
        """新建/编辑页切换了论坛来源但没动关键词时，把关键词换成最终所选来源的默认词。

        页面用隐藏域 forum_keywords_rendered_default 记下渲染时预填的默认值；提交的关键词与它
        逐字相同即视为「未手改」。手工改过的不动。不依赖浏览器脚本。
        """

        rendered = _first(form, "forum_keywords_rendered_default").strip()  # 表单值是 parse_qs 的列表
        if not rendered:
            return
        submitted = _first(form, "forum_keywords").strip()
        if submitted != rendered:
            return
        source_id = (parsed.get("config", {}).get("source") or {}).get("source_id")
        try:
            source = self.workbench.get_source(source_id) if source_id else None
        except Exception:
            source = None
        defaults = (source or {}).get("config", {}).get("keywords")
        if source is not None and isinstance(defaults, list) and defaults:
            parsed["config"]["source"]["forum_keywords"] = list(defaults)

    def _first_recorded_source(self, path_type: str) -> str | None:
        """该路径类型下的第一个录制（非 api）来源；只在该路径页面会列出的来源里选，避免给出不在选项里的值。

        forum：论坛连接器（非采购 find_tender、非 operator）；creator：operator；procurement：其余。
        """

        wb = self.workbench
        views = webviews
        for s in wb.list_sources():
            if not wb_mod.source_is_recorded(s):
                continue
            if path_type == "forum":
                if s["connector"] in (find_tender.CONNECTOR, *wb_mod.cfg_mod.CREATOR_CONNECTORS):
                    continue
                # 同一连接器内沿用同一规则：优先通用样本，不用某个站点的专用样本作默认
                return self._first_recorded_source_of_connector(s["connector"])
            elif path_type == "creator":
                if s["connector"] not in wb_mod.cfg_mod.CREATOR_CONNECTORS:
                    continue
            else:
                if s["connector"] in wb_mod.cfg_mod.CREATOR_CONNECTORS or views._is_forum_source(s):
                    continue
            return s["source_id"]
        return None

    def _render_w2_get(self, path: str, query: dict) -> str:
        wb, views, first = self.workbench, webviews, _first
        notice, error = first(query, "notice", ""), first(query, "error", "")
        try:
            if path == "/scouts":
                metrics = None
                if self.follow_router is not None:
                    mode = first(query, "mode", self.follow_router.default_mode)
                    try:
                        wd = int(first(query, "window_days", "30"))
                    except ValueError:
                        wd = 30
                    try:
                        metrics = self.follow_router.follow_store.overview_metrics(
                            data_class=mode, as_of=first(query, "as_of") or None, window_days=wd
                        )
                    except Exception:  # noqa: BLE001 - W4 指标不可用时按契约显示空值，不编数字
                        metrics = None
                return views.render_overview(
                    wb, days=30, mode=first(query, "mode", "operational"), query=first(query, "q"),
                    status_filter=first(query, "status"), path_filter=first(query, "path"),
                    metrics=metrics, notice=notice, error=error,
                )
            if path == "/scouts/new":
                pt = first(query, "path_type", "procurement")
                pt = pt if pt in ("procurement", "creator", "forum") else "procurement"
                return views.render_scout_editor(
                    wb, path_type=pt, source_id=first(query, "source_id") or self._default_source_for(pt),
                    stage=first(query, "stage", "source"), notice=notice, error=error,
                    preset=first(query, "preset", ""),
                )
            if path == "/runs/compare":
                return views.render_run_compare(
                    wb, run_a_id=first(query, "run_a"), run_b_id=first(query, "run_b"),
                    scout_id=first(query, "scout_id"), error=error,
                )
            if path == "/runs":
                return views.render_runs_page(
                    wb, legacy_batches_html=self._legacy_batches_html(self.store), scout_id=first(query, "scout_id"),
                    status_filter=first(query, "status"), data_class=first(query, "data_class"), notice=notice, error=error,
                )
            if path == "/sources":
                return views.render_sources(
                    wb, platform=first(query, "platform"), show_create=first(query, "show_create") == "1",
                    notice=notice, error=error,
                )
            if path == "/sources/new":
                return views.render_source_form(wb, error=error)
            m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)", path)
            if m:
                schedule_info = None
                if self.forum is not None and m.group(1) in {s["scout_id"] for s in self.forum.due_scouts(wb)}:
                    schedule_info = {"due": True}
                return views.render_scout_detail(
                    wb, m.group(1), version_id=first(query, "version") or None, stage=first(query, "stage", "source"),
                    schedule_info=schedule_info, notice=notice, error=error,
                )
            m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)/edit", path)
            if m:
                scout = wb.get_scout(m.group(1))
                base_id = first(query, "base") or scout["latest_version_id"]
                version = next((v for v in scout["versions"] if v["version_id"] == base_id), None) or scout["latest_version"]
                return views.render_scout_editor(
                    wb, scout=scout, version=version, stage=first(query, "stage", "source"), notice=notice, error=error,
                )
            m = re.fullmatch(r"/runs/([A-Za-z0-9_-]+)", path)
            if m:
                return views.render_run_detail(
                    wb, m.group(1), outcome_filter=first(query, "outcome"), query=first(query, "q"), notice=notice, error=error,
                )
            m = re.fullmatch(r"/runs/([A-Za-z0-9_-]+)/items/(.+)", path)
            if m:
                assess_html = ""
                if self.assess_router is not None:
                    status, assess_html = self.assess_router.render_embedded_section(
                        m.group(1), unquote(m.group(2)),
                        active_id=first(query, "active") or None, compare_id=first(query, "compare") or None,
                    )
                item_key = unquote(m.group(2))
                return views.render_run_item_detail(
                    wb, m.group(1), item_key, assess_html=assess_html,
                    verify_html="", follow_url=f"/runs/{m.group(1)}/items/{quote(item_key, safe='')}/follow",
                    notice=notice, error=error,
                )
            m = re.fullmatch(r"/sources/([A-Za-z0-9_-]+)", path)
            if m:
                return views.render_source_detail(wb, m.group(1), notice=notice, error=error)
        except WorkbenchError as exc:
            if "找不到" in str(exc):
                raise NotFound() from None
            raise
        raise NotFound()

    # ---- POST

    def post(self, path: str, host, body_bytes: bytes, headers: dict):
        if not self._host_ok(host):
            return self._error(403, "只接受本机回环地址的请求")
        refused = self._demand_demo_gate("POST", path)
        if refused is not None:
            return refused
        parts = urlsplit(path)
        if parts.path == "/batches" or parts.path.startswith("/batches/"):
            return 405, "text/plain; charset=utf-8", b""  # W1 历史批次永远只读
        if self.workbench is None:
            return 405, "text/plain; charset=utf-8", b""
        if not self._write_origin_ok(headers, host):
            return self._error(403, "拒绝非本机同源的写入请求（Origin / Sec-Fetch-Site / Referer 校验未通过）")
        if len(body_bytes) > MAX_POST_BYTES:
            return self._error(413, "请求体过大")

        form = parse_qs(body_bytes.decode("utf-8", errors="replace"), keep_blank_values=True)
        query = parse_qs(parts.query, keep_blank_values=True)

        # W3 / W4 / W5 写入
        if self.assess_router is not None:
            resp = self.assess_router.dispatch("POST", parts.path, parts.query, body_bytes)
            if resp is not None:
                return _router_response(resp)
        if self.follow_router is not None:
            resp = self.follow_router.dispatch("POST", path, query=query, form=form)
            if resp is not None:
                return resp
        # W2.3 论坛 API
        if self.forum is not None:
            status, payload = self.forum.handle(self.workbench, "POST", parts.path, form)
            if status != 404:
                return status, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8")

        for method, pattern, handler in self.extra_routes:
            found = pattern.match(parts.path)
            if method == "POST" and found:
                return handler(self, [unquote(p) for p in found.groups()], query, form)

        return self._handle_w2_post(parts.path, form)

    def _handle_w2_post(self, path: str, form: dict) -> tuple:
        wb, views = self.workbench, webviews
        notice, error = "", ""
        try:
            if path == "/scouts":
                parsed = views.parse_scout_form(form)
                replay_note = ""
                if getattr(wb, "replay_only", False):
                    chosen = wb.get_source((parsed["config"].get("source") or {}).get("source_id"))
                    # 按已选连接器的真实录制能力判断，不看 access_mode：论坛合成回放也是 api 方式注册，
                    # 但是录制来源，必须原样保留；页面 hidden path_type 可能是 procurement，不能据此改类型。
                    if not wb_mod.source_is_recorded(chosen):
                        recorded = self._first_recorded_source_of_connector(
                            chosen["connector"], (chosen.get("config") or {}).get("site"))
                        if recorded is None and (chosen.get("config") or {}).get("site"):
                            # 所选站点没有同站录制样本：不改选，照原样保存，交由引擎在采集前阻断并说明
                            replay_note = (f"本服务以 --replay 显式启动，不请求真实外网：「{chosen['name']}」是真实在线来源，"
                                           f"站点「{(chosen.get('config') or {}).get('site')}」没有同站录制样本，"
                                           "未改选为其他论坛；运行前会被阻断。")
                        elif recorded:
                            parsed["config"]["source"]["source_id"] = recorded
                            # 保留原兼容文本「已改选录制回放来源「…」」，同一连接器作为补充说明放在后面
                            replay_note = (f"本服务以 --replay 显式启动，不请求真实外网：已改选录制回放来源「{wb.get_source(recorded)['name']}」，"
                                           "与所选来源使用同一连接器。")
                        else:
                            # 该连接器没有录制来源：交由引擎在采集前阻断并说明原因，不改成别的类型
                            replay_note = f"本服务以 --replay 显式启动，不请求真实外网：「{chosen['name']}」是真实在线来源且该连接器没有录制来源可替代。"
                self._apply_forum_default_keywords(parsed, form)
                scout = wb.create_scout(
                    name=parsed["name"], path_type=parsed["path_type"], config=parsed["config"],
                    change_note=parsed.get("change_note") or "初始草稿",
                )
                notice_text = (replay_note + " " if replay_note else "") + "Scout 已保存为草稿；保存不触发采集。"
                return _redirect(f"/scouts/{scout['scout_id']}?notice={quote(notice_text)}")
            m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)/versions", path)
            if m:
                scout = wb.get_scout(m.group(1))
                base = views._form_str(form, "base_version_id") or scout["latest_version_id"]
                base_ver = wb.get_version(base)
                parsed = views.parse_scout_form(form, existing_config=base_ver["config"])
                self._apply_forum_default_keywords(parsed, form)
                scout, _ = wb.save_scout_version(
                    m.group(1), name=parsed["name"], config=parsed["config"], base_version_id=base,
                    change_note=parsed.get("change_note", ""),
                    create_new_version=parsed.get("create_new_version", True),
                )
                return _redirect(f"/scouts/{scout['scout_id']}?notice={quote('配置已保存；旧版本保留且未被覆盖。')}")
            m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)/status", path)
            if m:
                wb.set_scout_status(m.group(1), views.parse_status_form(form))
                return _redirect(f"/scouts/{m.group(1)}?notice={quote('启用状态已更新（不触发采集）。')}")
            m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)/run", path)
            if m:
                run_row = wb.start_run(m.group(1), sync=False, **views.parse_run_form(form))
                return _redirect(f"/runs/{run_row['run_id']}")
            m = re.fullmatch(r"/runs/([A-Za-z0-9_-]+)/retry", path)
            if m:
                return _redirect(f"/runs/{wb.retry_run(m.group(1), sync=False)['run_id']}")
            if path == "/sources":
                parsed = views.parse_source_form(form)
                src = wb.create_source(**parsed["create"])
                return _redirect(f"/sources/{src['source_id']}?notice={quote('数据源已创建。')}")
            m = re.fullmatch(r"/sources/([A-Za-z0-9_-]+)", path)
            if m:
                existing = wb.get_source(m.group(1))
                parsed = views.parse_source_form(form, existing_source=existing)
                if parsed.get("update"):
                    wb.update_source(m.group(1), **parsed["update"])
                return _redirect(f"/sources/{m.group(1)}?notice={quote('数据源配置已保存。')}")
            m = re.fullmatch(r"/sources/([A-Za-z0-9_-]+)/preview", path)
            if m:
                res = wb.preview_source(m.group(1), **views.parse_preview_form(form))
                return _html(200, views.render_source_detail(wb, m.group(1), preview_result=res, preview_form=form))
        except WorkbenchError as exc:
            error = str(exc)
            return self._w2_post_error(path, form, error)
        raise NotFound()

    def _w2_post_error(self, path: str, form: dict, error: str) -> tuple:
        """POST 校验失败：原始表单回显 + 错误，HTTP 400。"""

        wb, views = self.workbench, webviews
        if path == "/scouts":
            return _html(400, views.render_scout_editor(wb, form_values=form, error=error))
        m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)/versions", path)
        if m:
            scout = wb.get_scout(m.group(1))
            base = views._form_str(form, "base_version_id") or scout["latest_version_id"]
            version = next((v for v in scout["versions"] if v["version_id"] == base), None)
            return _html(400, views.render_scout_editor(wb, scout=scout, version=version, form_values=form, error=error))
        if path == "/sources":
            return _html(400, views.render_source_form(wb, form_values=form, error=error))
        m = re.fullmatch(r"/sources/([A-Za-z0-9_-]+)", path)
        if m:
            try:
                return _html(400, views.render_source_detail(wb, m.group(1), form_values=form, error=error))
            except WorkbenchError:
                pass
        m = re.fullmatch(r"/scouts/([A-Za-z0-9_-]+)(/.*)?", path)
        if m:
            return _redirect(f"/scouts/{m.group(1)}?error={quote(error, safe='')}")
        return self._error(400, error)

    def _error(self, status: int, message: str) -> tuple:
        titles = {400: "参数有误", 403: "403", 404: "找不到页面", 405: "不允许的方法", 413: "请求体过大", 500: "服务处理出错"}
        if self.workbench is not None:
            body = f'<div class="error-page"><h1>{titles.get(status, status)}</h1><p>{e(message)}</p><p><a href="/scouts">回到探测流程</a></p></div>'
            return status, "text/html; charset=utf-8", self._extension_page(titles.get(status, ""), body).encode("utf-8")
        back = "回到批次记录"
        body = (f'<div class="error-page"><img src="/static/boar.png" alt="" width="96" height="96">'
                f"<h1>{titles.get(status, status)}</h1><p>{e(message)}</p>"
                f'<p><a href="/batches">{back}</a></p></div>')
        return status, "text/html; charset=utf-8", page(self.store, titles.get(status, ""), body).encode("utf-8")


# webviews 为生产页面模块；缺失时主线无法呈现工作台页面（启动即报错，不回落到旧内置表单）
webviews = importlib.import_module("pigsy_scout.webviews")


class Handler(BaseHTTPRequestHandler):
    server_version = "PigsyScoutWeb/2"
    sys_version = ""

    def _send(self, status: int, content_type: str, body: bytes, *, interactive: bool):
        if status == 405:
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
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
        if interactive:
            # 工作台交互页：同源保留 Referer，原生表单 POST 才能带上本机 Origin 供下面的来源核对；
            # 跨站仍由 Origin / Sec-Fetch-Site / Referer 三项任一不符即阻断。W1 只读页保持 no-referrer。
            self.send_header("Referrer-Policy", "same-origin")
        else:
            self.send_header("Referrer-Policy", "no-referrer")
        if interactive:
            csp = ("default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; "
                   "base-uri 'none'; form-action 'self'")
        else:
            csp = "default-src 'none'; img-src 'self'; style-src 'self'; base-uri 'none'; form-action 'none'"
        self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        app = self.server.app
        try:
            status, content_type, body = app.get(self.path, self.headers.get("Host"))
        except NotFound:
            status, content_type, body = app._error(404, "没有这个页面。")
        except (WebStoreError, WorkbenchError, sqlite3.Error, OSError) as exc:
            status, content_type, body = app._error(500, str(exc))
        self._send(status, content_type, body, interactive=app.is_interactive_page(self.path))

    def do_POST(self):
        app = self.server.app
        if app.workbench is None:
            self._refuse()
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send(400, "text/html; charset=utf-8", app._error(400, "非法的 Content-Length")[2], interactive=True)
            return
        if length < 0 or length > MAX_POST_BYTES:
            status, content_type, body = app._error(413, "请求体过大")
            self._send(status, content_type, body, interactive=True)
            return
        body_bytes = self.rfile.read(length) if length else b""
        try:
            status, content_type, body = app.post(self.path, self.headers.get("Host"), body_bytes, dict(self.headers.items()))
        except NotFound:
            status, content_type, body = app._error(404, "没有这个操作入口。")
        except (WebStoreError, WorkbenchError, sqlite3.Error, OSError) as exc:
            status, content_type, body = app._error(500, str(exc))
        self._send(status, content_type, body, interactive=True)

    def _refuse(self):
        self.send_response(405)
        self.send_header("Allow", "GET")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse

    def log_message(self, format, *args):  # noqa: A002 - 标准库约定的参数名
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    def __init__(self, port: int, app: App):
        self.app = app
        self.workbench = app.workbench
        super().__init__((HOST, port), Handler)

    def server_close(self):
        try:
            super().server_close()
        finally:
            if self.workbench is not None:
                self.workbench.close()


def resolve_workbench_db(project_dir, *, mode: str, replay: bool, workbench_db=None) -> Path:
    """工作台独立可写库：绝不放进 data/ops-* 或 fixtures/；回放与正式隔离。"""

    if workbench_db is not None:
        return Path(workbench_db).resolve()
    project = Path(project_dir).resolve()
    # 只由显式 --replay 决定：历史批次因无 ops 记录而自动回退到随库样本，不影响工作台库——
    # 普通新安装写正式库 workbench.sqlite；显式 --replay 写演示库 workbench-replay.sqlite。
    name = "workbench-replay.sqlite" if replay else "workbench.sqlite"
    return project / "data" / name


def open_server(
    port: int,
    project_dir,
    *,
    replay: bool = False,
    root=None,
    workbench_db=None,
    read_only: bool = False,
    youtube_api_key_file: str | None = None,
):
    """真实启动入口：历史冻结批次启动核对 → 独立工作台库 → 挂载扩展 → 建服务。"""

    resolved, mode = webstore.resolve_root(project_dir, replay=replay, root=root)
    store = webstore.Store(resolved, mode)
    report = store.startup()
    if report["fatal"]:
        raise WebStoreError("启动核对未通过：" + "；".join(report["fatal"][:5]))
    workbench = None
    if not read_only:
        wb_path = resolve_workbench_db(project_dir, mode=mode, replay=replay, workbench_db=workbench_db)
        # 显式 --replay 才作纯回放承诺；data/ 缺失时的自动回退只是展示历史样本，不限制真实来源
        workbench = WorkbenchStore(
            wb_path,
            project_dir,
            claim_writer=True,
            replay_only=replay,
            youtube_api_key_file=youtube_api_key_file,
        )
        if not workbench.is_writer_owner:
            # 同一工作台库已有可写服务在运行：本实例不得再写（否则会把对方在途任务误判为中断、双写运行记录）
            workbench.close()
            raise WebStoreError(
                f"工作台库 {wb_path} 已被另一个可写服务占用（独占写锁 {workbench.lock_path.name}）。"
                "同一工作区同一时间只允许一个可写服务；如只需查看历史批次请加 --read-only，"
                "或用 --workbench-db 指定另一个独立库。"
            )
    return Server(port, App(store, workbench=workbench)), store


def serve(
    project_dir,
    *,
    port: int = DEFAULT_PORT,
    replay: bool = False,
    root=None,
    workbench_db=None,
    read_only: bool = False,
    youtube_api_key_file: str | None = None,
) -> int:
    """启动并在前台服务，Ctrl-C 退出 0。"""

    try:
        server, store = open_server(
            port,
            project_dir,
            replay=replay,
            root=root,
            workbench_db=workbench_db,
            read_only=read_only,
            youtube_api_key_file=youtube_api_key_file,
        )
    except (WebStoreError, WorkbenchError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr, flush=True)
        return 2
    host, bound = server.server_address[:2]
    optional = store.startup_report["optional"]
    entry = "/batches" if read_only else "/scouts"
    print(f"Pigsy Scout Web · http://{host}:{bound}{entry}", flush=True)
    if read_only:
        print(f"监听：仅 {host}（本机回环） · 只读，无写入路径", flush=True)
    else:
        print(f"监听：仅 {host}（本机回环） · 工作台可写（独立库 {server.workbench.db_path}） · 历史批次只读", flush=True)
    print(f"数据：{store.mode_label} · {store.root}", flush=True)
    if optional:
        print(f"提示：{len(optional)} 份公告原文缺失或与回放清单不符，对应公告页只显示冻结清单；"
              f"批次成员、线索和两项比率照常可看。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def command_web(args) -> int:
    """`pigsy_scout web` 子命令：数据根目录按代码所在项目定，不随当前目录变。"""

    project = Path(__file__).resolve().parent.parent
    return serve(
        project,
        port=args.port,
        replay=args.replay,
        root=args.root,
        workbench_db=getattr(args, "workbench_db", None),
        read_only=bool(getattr(args, "read_only", False)),
        youtube_api_key_file=getattr(args, "youtube_api_key_file", None),
    )
