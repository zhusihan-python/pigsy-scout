"""路径 B · P1 竞争与供给页面：需求组的供给来源、实际用途与特性比较、判定、回链与供给核实任务。

路由：
- GET  /pathb/supply?scout_id=&data_class=&decision=     各需求组的供给判定（每次读取现算）
- POST /pathb/supply/source        登记人工可核查来源
- POST /pathb/supply/catalog       用已有商品目录查询并登记命中（运营显式提交才发出）
- POST /pathb/supply/compare       记录一项实际用途 / 特性比较
- POST /pathb/supply/decide        把当前判定连同输入指纹追加到历史
- POST /pathb/supply/task          生成供给核实任务（同组最多一条未关闭）
- POST /pathb/supply/task/<id>/close   记录核实结果并关闭
- POST /pathb/supply/cost          登记国内供应商阶梯价（公开参考）或实报
- GET  /pathb/supply?...&group_id=&cost_qty=&cost_currency=   按目标数量核算国内供应商成本
"""

from __future__ import annotations

import json
from urllib.parse import urlencode

from . import pathb_aggregate as agg
from . import pathb_demand
from . import pathb_supply as core
from .pathb_supply import (CHANNEL_LABELS, COST_KINDS, INCLUDED, ITEM_LABELS, MISSING_ITEMS,  # noqa: F401
                           RELATION_MATCHED, RELATION_MARKET, SEPARATE, UNKNOWN)

COST_SELECTS = {"relation": core.RELATION_LABELS, "kind": core.KIND_LABELS, "channel": core.CHANNEL_LABELS}

PAGE_ROUTE = r"^/pathb/supply$"
SOURCE_ROUTE = r"^/pathb/supply/source$"
CATALOG_ROUTE = r"^/pathb/supply/catalog$"
COMPARE_ROUTE = r"^/pathb/supply/compare$"
DECIDE_ROUTE = r"^/pathb/supply/decide$"
TASK_ROUTE = r"^/pathb/supply/task$"
TASK_CLOSE_ROUTE = r"^/pathb/supply/task/(\d+)/close$"
COST_ROUTE = r"^/pathb/supply/cost$"
DATA_CLASSES = (("operational", "真实接口数据"), ("recorded", "录制样本"), ("simulated", "模拟数据"))
DECISIONS = (("review", "优先复核"), ("hold", "待补证"), ("exclude", "排除"))
STATUS_BADGE = {core.STATUS_SATISFIED: "tag-pass", core.STATUS_GAP: "tag-warn", core.STATUS_VERIFY: "tag-muted"}


def supply_url(scout_id: str = "", **extra) -> str:
    params = {"scout_id": scout_id, **{k: v for k, v in extra.items() if v}}
    return f"/pathb/supply?{urlencode(params)}"


def _views():
    from . import webviews

    return webviews


def _form_str(form: dict, key: str, default: str = "") -> str:
    raw = form.get(key)
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw if raw is not None else default)


def _service(app) -> core.PathBSupplyService:
    svc = getattr(app, "pathb_supply", None)
    if svc is None:
        agg_svc = getattr(app, "pathb_aggregate", None) or agg.PathBAggregateService(app.workbench)
        svc = core.PathBSupplyService(app.workbench, aggregate_svc=agg_svc)
        app.pathb_supply = svc
    return svc


def _page(app, title: str, body: str, *, notice: str = "", error: str = ""):
    return 200, "text/html; charset=utf-8", _views().render_page(
        title, body, active_tab="pathb-supply", notice=notice, error=error,
        sourcebar_html=app._sourcebar_html(),
    ).encode("utf-8")


def _redirect(location: str):
    return 303, "text/plain; charset=utf-8", location.encode()


def _hidden(scout_id: str, data_class: str, decision: str, back: str, group_id: str = "") -> str:
    e = _views().e
    out = "".join(
        f'<input type="hidden" name="{name}" value="{e(value)}">'
        for name, value in (("scout_id", scout_id), ("data_class", data_class), ("decision", decision), ("back", back))
    )
    return out + (f'<input type="hidden" name="group_id" value="{e(group_id)}">' if group_id else "")


def _operator() -> str:
    return '<label>操作人<input type="text" name="by" maxlength="40" required></label>'


def _price(source: dict) -> str:
    if source["price_amount"] is None:
        return "未知"
    return f'{source["price_amount"]:g} {source["currency"]}'


def _backlinks(view: dict, data_class: str) -> str:
    e = _views().e
    demands = view["demands"]
    rows = []
    for d in demands:
        estimate = (f'<a href="/assessments/{e(d["assessment_id"])}">原估算 {e(d["assessment_id"])}</a>'
                    if d["assessment_id"] else '<span class="muted">尚无估算</span>')
        task = (f'<a href="/validation/tasks/{d["task_id"]}">验证任务 #{d["task_id"]}</a>'
                if d["task_id"] else '<span class="muted">未转入验证</span>')
        rows.append(f'<tr><td><a href="/demands/{e(d["demand_id"])}">{e(d["title"])}</a></td>'
                    f'<td>{e(pathb_demand.STATUS_LABELS.get(d["status"], d["status"]))}</td>'
                    f'<td>{estimate}</td><td>{task}</td></tr>')
    if not rows:
        return ('<p class="muted" id="supply-backlinks">回链：本组证据尚未建立单条需求，没有原估算与商业验证任务可回链；'
                '聚合本身不建立需求，也不改变漏斗。</p>')
    return ('<p class="muted" id="supply-backlinks">回链原估算与验证任务（命中同一视频的单条需求）：</p>'
            '<table><thead><tr><th>单条需求</th><th>状态</th><th>原估算</th><th>验证任务</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def _options(pairs: dict) -> str:
    return "".join(f'<option value="{code}">{_views().e(label)}</option>' for code, label in pairs.items())


def _money(amount, currency: str) -> str:
    """国内成本金额是十进制字符串（已按分舍入），原样显示；None 显示未知。"""

    return "未知" if amount is None else f"{amount} {currency}"


def _cost_item(row: dict) -> str:
    return " / ".join(f"{label}{ITEM_LABELS.get(row.get(key), UNKNOWN)}" for key, label in MISSING_ITEMS.items())


def _cost_rows_html(rows: list[dict]) -> str:
    e = _views().e

    def tiers_text(r: dict) -> str:  # 嵌套 f-string 另算：3.11 不支持在内层复用外层引号
        return "；".join(f"≥{t['min_qty']} {e(r['unit'])}：{e(t['price'])}" for t in r["tiers"])

    body = "".join(
        f'<tr><td>{e(r["supplier"])}<div class="muted"><a href="{e(r["url"])}" target="_blank" rel="noopener noreferrer">来源链接</a></div></td>'
        f'<td>{e(core.CHANNEL_LABELS.get(r["channel"], r["channel"]))}</td>'
        f'<td>{tiers_text(r)}</td>'
        f'<td>{e(r["currency"])} / {e(r["unit"])}</td><td>{e(r["spec_text"] or "规格未知")}<br><span class="muted">{e(core.SPEC_LABELS.get(r["spec_state"], r["spec_state"]))}</span></td>'
        f'<td>{e(r["difference"] or "差异未说明")}</td><td>{e(_cost_item(r))}</td>'
        f'<td>{e(r["observed_at"])}{"<br>有效至 " + e(r["valid_until"]) if r["valid_until"] else ""}</td>'
        f'<td>{_cost_check_cell(r) if "usable" in r else ""}</td></tr>'
        for r in rows
    )
    return ('<table><thead><tr><th>供应商</th><th>渠道</th><th>阶梯价</th><th>币种 / 单位</th><th>规格</th>'
            '<th>与需求的差异</th><th>税 / 运 / 打样 / 包装</th><th>观察时间</th><th>目标数量核算</th></tr></thead>'
            f'<tbody>{body}</tbody></table>') if rows else '<p class="muted">尚无记录。</p>'


def _cost_check_cell(r: dict) -> str:
    e = _views().e
    if r.get("reference_goods"):
        g = r["reference_goods"]
        return (f'<span class="tag tag-muted">仅市场对照</span> 参考货值 {_money(g["goods"], g["currency"])}'
                f'（单价 {_money(g["unit_price"], g["currency"])}）<br><span class="muted">不算本需求可用，不进入估算</span>')
    if not r["usable"]:
        return f'<span class="tag tag-warn">不可用</span> {e(r["reason"])}'
    missing = ("批次成本未知（" + "、".join(r["missing"]) + "；不按零）") if r["missing"] else f'批次成本 {_money(r["batch_amount"], r["currency"])}'
    return (f'<span class="tag tag-pass">可用</span> 单价 {_money(r["unit_price"], r["currency"])}'
            f'（≥{r["tier_min_qty"]} 档）<br>货款 {_money(r["goods_amount"], r["currency"])}<br>{e(missing)}')


def _supplier_costs_html(view: dict, *, data_class: str, decision: str, back: str, quantity: str, currency: str) -> str:
    e = _views().e
    hidden = _hidden(view["scout_id"], data_class, decision, back, view["group_id"])
    rows = view["supplier_costs"]
    matched = [r for r in rows if r["relation"] == core.RELATION_MATCHED]
    check = view.get("cost_check")
    # 有核算时用核算行：市场对照带参考货值，匹配记录带可用性
    market = (check or {}).get("market") or [r for r in rows if r["relation"] == core.RELATION_MARKET]
    # 公开参考与实报分列；市场对照单列，不进入核算
    columns = ""
    for kind in core.COST_KINDS:
        kept = [r for r in matched if r["kind"] == kind]
        checked = [r for r in (check or {}).get(kind, [])]
        columns += (f'<div id="cost-{kind}"><h5 style="margin:8px 0 4px">{core.KIND_LABELS[kind]}（{len(kept)} 条）</h5>'
                    f'{_cost_rows_html(checked or kept)}</div>')
    items = "".join(
        f'<select name="{key}" aria-label="{label}"><option value="{core.UNKNOWN}">{label}：未知</option>'
        f'<option value="{core.INCLUDED}">{label}：已含</option><option value="{core.SEPARATE}">{label}：另计</option></select>'
        for key, label in core.MISSING_ITEMS.items()
    )
    result = ""
    if check:
        result = (f'<div class="notice notice-warn" id="cost-check-result">目标数量 {check["quantity"]}'
                  f'{(" " + e(check["currency"])) if check["currency"] else "（未限定币种）"}：可用 {check["usable_count"]} 条'
                  f'{"，币种 " + "、".join(e(c) for c in check["usable_currencies"]) if check["usable_currencies"] else ""}。'
                  '逐条列出，不跨供应商、不跨币种相加；市场对照不计入可用。</div>')
    links = "".join(
        f'<li><a href="/demands/{e(d["demand_id"])}">{e(d["title"])}</a> → '
        + (f'<a href="/assessments/{e(d["assessment_id"])}">带入原估算 {e(d["assessment_id"])}</a>'
           if d["assessment_id"] else '<span class="muted">尚无估算</span>') + '</li>'
        for d in (check or {}).get("demands", view["demands"])
    )
    return (
        '<h4 style="margin:12px 0 4px">国内供应商成本核查</h4>'
        + result + columns
        + (f'<h5 style="margin:8px 0 4px">市场对照（不匹配本需求，{len(market)} 条，不进入核算）</h5><div id="cost-market">{_cost_rows_html(market)}</div>'
           if market else "")
        + '<details><summary>登记国内供应商阶梯价或实报</summary>'
        '<form method="post" action="/pathb/supply/cost" class="inline-form">'
        f'{hidden}<input type="text" name="supplier" maxlength="80" placeholder="供应商" required>'
        '<input type="url" name="url" maxlength="500" placeholder="可核查链接（http(s)）" required>'
        '<input type="datetime-local" name="observed_at" required>'
        '<input type="date" name="valid_until" title="报价有效期（可留空）">'
        + "".join(f'<select name="{name}" aria-label="{name}">{_options(COST_SELECTS[name])}</select>'
                  for name in ("relation", "kind", "channel"))
        +         '<input type="text" name="currency" maxlength="3" placeholder="币种（如 CNY）" required style="max-width:130px">'
        '<input type="text" name="unit" maxlength="10" placeholder="计价单位（如 个）" required style="max-width:140px">'
        '<input type="number" name="moq" min="1" placeholder="起订量（留空＝首档起量）" style="max-width:190px">'
        '<textarea name="tiers" rows="3" cols="22" placeholder="阶梯价，每行一档：&#10;200:23&#10;500:22" required></textarea>'
        '<input type="text" name="spec" maxlength="300" placeholder="规格">'
        f'<select name="spec_state" aria-label="规格核对">{_options(core.SPEC_LABELS)}</select>'
        '<input type="text" name="difference" maxlength="300" placeholder="与需求的差异">'
        + items + '<input type="text" name="note" maxlength="300" placeholder="备注">'
        + _operator() + '<button type="submit" class="btn">登记成本</button></form>'
        '<p class="muted">只登记厂家公开阶梯价或实际报价，零售价不能当成本。规格核对为「一致」才可用于本需求；'
        '税、运、打样、包装全部「已含」才有批次成本，「另计」和「未知」都保持未知、不按零。'
        '观察超过 30 天或过了有效期的记录不可用；市场对照只给参考货值，不进入估算。</p></details>'
        + '<details open><summary>按目标数量核算</summary>'
        '<form method="get" action="/pathb/supply" class="inline-form">'
        f'<input type="hidden" name="scout_id" value="{e(view["scout_id"])}"><input type="hidden" name="data_class" value="{e(data_class)}">'
        f'<input type="hidden" name="decision" value="{e(decision)}"><input type="hidden" name="group_id" value="{e(view["group_id"])}">'
        '<input type="number" name="cost_qty" min="1" value="' + e(quantity or "") + '" placeholder="目标数量" style="max-width:130px">'
        '<input type="text" name="cost_currency" maxlength="3" value="' + e(currency) + '" placeholder="币种（可留空）" style="max-width:130px">'
        '<button type="submit" class="btn">核算</button></form>'
        f'<ul class="muted" id="cost-estimation-links">{links}</ul>'
        '<p class="muted">核算结果按供应商逐条列出；可用单价与批次成本需人工带回上面的原估算入口，不自动改估算。</p></details>'
    )


def _tasks_html(view: dict, scout_id: str, data_class: str, decision: str, back: str) -> str:
    e = _views().e
    head = '<h4 style="margin:12px 0 4px">供给核实任务</h4>'
    rows = []
    for t in view["tasks"]:
        state = (f'<form method="post" action="/pathb/supply/task/{t["task_id"]}/close" style="display:flex;gap:4px;flex-wrap:wrap">'
                 f'{_hidden(scout_id, data_class, decision, back, view["group_id"])}'  # 关闭须校验任务属于本组
                 '<input type="text" name="outcome" maxlength="500" placeholder="核实结果" required>'
                 '<button type="submit" class="btn btn-sm">记录结果并关闭</button></form>'
                 if t["status"] == "open" else f'已关闭：{e(t["outcome"])}')
        rows.append(f'<tr><td>#{t["task_id"]}</td><td>{e(t["question"])}</td><td>{e(t["owner"])}</td>'
                    f'<td>{e(t["due_at"][:10])}</td><td>{e(t["status"])}</td><td>{state}</td></tr>')
    table = ('<table><thead><tr><th>#</th><th>要消除的疑问</th><th>负责人</th><th>期限</th><th>状态</th><th>结果</th></tr></thead>'
             f'<tbody>{"".join(rows)}</tbody></table>' if rows else '<p class="muted">尚无供给核实任务。</p>')
    return head + table + (
        '<form method="post" action="/pathb/supply/task" class="inline-form" style="margin-top:6px">'
        f'{_hidden(scout_id, data_class, decision, back, view["group_id"])}'
        '<input type="text" name="question" maxlength="500" placeholder="要核实的关键疑问" required>'
        '<input type="text" name="owner" maxlength="40" placeholder="负责人" required>'
        '<input type="number" name="due_in_days" min="1" max="90" value="7" style="max-width:90px">'
        '<button type="submit" class="btn">生成核实任务（同组不重复）</button></form>'
        '<p class="muted">供给核实任务只用于消除供给疑问，不进入商业验证任务与商机漏斗。</p>'
    )


def _group_card(app, view: dict, *, data_class: str, decision: str, back: str, cost_qty: str = "", cost_currency: str = "") -> str:
    e = _views().e
    gid = view["group_id"]
    scouts_key = (view["scout_id"], data_class, decision, back, gid)
    basis = "".join(f"<li>{e(b)}</li>" for b in view["basis"])
    source_rows = []
    for s in view["sources"]:
        state = core.source_state(s, view["generated_at"])
        flag = {"fresh": "", "stale": ' <span class="tag tag-warn">过期资料</span>',
                "unknown_time": ' <span class="tag tag-warn">时间未知</span>'}[state]
        link = f'<a href="{e(s["url"])}" target="_blank" rel="noopener noreferrer">来源链接</a>' if s["url"] else "无链接"
        source_rows.append(
            f'<tr><td>{e(core.ORIGIN_LABELS.get(s["origin"], s["origin"]))} · {e(core.MATCH_LABELS.get(s["match"], s["match"]))}{flag}</td>'
            f'<td>{e(s["title"] or "—")}<div class="muted">{link}</div></td>'
            f'<td>{e(s["platform"] or "—")} / {e(s["market"] or "市场未知")}</td>'
            f'<td>{e(s["spec_text"] or "规格未知")}</td><td>{e(_price(s))}</td>'
            f'<td>{e(s["observed_at"] or "—")}</td><td class="muted">{e(s["basis"])}</td></tr>'
        )
    compare_rows = [
        f'<tr><td>{e(c["feature"])}</td><td>{e(c["demanded"])}</td><td>{e(c["offered"])}</td>'
        f'<td>{len(c["evidence_keys"])} 条</td><td class="muted">{e(c["basis"])}（{e(c["compared_by"])}）</td></tr>'
        for c in view["comparisons"]
    ]
    source_opts = "".join(
        f'<option value="{e(s["source_id"])}"{"" if core.source_state(s, view["generated_at"]) == "fresh" else " disabled"}>'
        f'{e(s["title"] or s["source_id"])}（{e(core.MATCH_LABELS.get(s["match"], s["match"]))}）</option>'
        for s in view["sources"]
    )
    evidence_opts = "".join(
        f'<label class="muted"><input type="checkbox" name="evidence_keys" value="{e(k)}">{e(k[:8])}</label>'
        for k in view["evidence_keys"][:40]
    )
    cost = view["cost"]
    cost_text = ("未知" if cost is None else f'{cost["amount"]:g} {cost["currency"]}') + {
        "known": "（所核对现货均有价格）", "partial": "（部分现货价格未知）", "unknown": "（不按零处理）"}[view["cost_state"]]
    decision_rows = "".join(
        f'<li>{e(d["decided_at"])} · {e(core.STATUS_LABELS.get(d["status"], d["status"]))} · {e(d["decided_by"])} · '
        f'指纹 <code>{e(d["inputs_sha256"][:16])}</code><ul>{"".join(f"<li>{e(b)}</li>" for b in json.loads(d["basis_json"]))}</ul></li>'
        for d in view["decisions"]
    )
    lookup_rows = "".join(
        f'<li>{e(l["looked_at"])} · {e(l["platform"])} / {e(l["market"])} · {e(core.ps.STATES.get(l["state"], l["state"]))} · '
        f'精确 {l["exact_count"]} 相似 {l["similar_count"]} · 请求 {l["requests"]} 次{(" · " + e(l["message"])) if l["message"] else ""}</li>'
        for l in view["lookups"]
    )
    hidden = _hidden(*scouts_key)
    return (
        f'<section class="card" id="supply-{e(gid)}">'
        f'<h3 style="margin-top:0">{e(view["product"])} · 用途：{e(view["use"])}</h3>'
        f'<p>供给判定：<span class="tag {STATUS_BADGE[view["status"]]}" id="supply-status-{e(gid)}">{e(view["status_label"])}</span> · '
        f'证据 {view["evidence_count"]} 条 / 独立表达者 {view["expressers"]} 人 · 未过期现货 {view["fresh_exact"]} 件 · '
        f'成本 <span id="supply-cost-{e(gid)}">{e(cost_text)}</span></p>'
        f'<ul id="supply-basis-{e(gid)}">{basis}</ul>'
        + (f'<p class="muted">目录查询记录：</p><ul>{lookup_rows}</ul>' if lookup_rows else "")
        + '<h4 style="margin:12px 0 4px">供给来源</h4>'
        + ('<table><thead><tr><th>来源</th><th>商品</th><th>平台 / 市场</th><th>规格</th><th>价格</th><th>观察时间</th><th>依据</th></tr></thead>'
           f'<tbody>{"".join(source_rows)}</tbody></table>' if source_rows else '<p class="muted">尚无供给来源。</p>')
        + '<details><summary>登记人工可核查来源</summary>'
        '<form method="post" action="/pathb/supply/source" class="inline-form">'
        f'{hidden}<input type="url" name="url" maxlength="500" placeholder="可核查链接（http(s)）" required>'
        '<input type="text" name="title" maxlength="200" placeholder="商品 / 来源标题" required>'
        '<input type="text" name="platform" maxlength="30" placeholder="平台（如 Etsy）">'
        '<input type="text" name="market" maxlength="30" placeholder="市场（如 US）">'
        '<input type="text" name="spec" maxlength="300" placeholder="规格 / 型号">'
        '<input type="text" name="price" placeholder="价格（未知留空）">'
        '<input type="text" name="currency" maxlength="3" placeholder="币种（如 USD）" style="max-width:110px">'
        '<input type="datetime-local" name="observed_at" required>'
        '<select name="match"><option value="exact">现货（精确命中）</option><option value="similar">相似品</option></select>'
        '<input type="text" name="basis" maxlength="500" placeholder="与需求的差异 / 备注">'
        + _operator() + '<button type="submit" class="btn">登记来源</button></form>'
        '<p class="muted">价格、币种或市场留空即保持未知；观察时间超过 30 天的资料按过期处理，不作为判定依据。</p></details>'
        + '<details><summary>查询已有商品目录</summary>'
        '<form method="post" action="/pathb/supply/catalog" class="inline-form">'
        f'{hidden}<select name="platform"><option value="amazon">Amazon</option><option value="shopify">Shopify</option>'
        '<option value="both">两者</option></select>'
        '<input type="text" name="market" maxlength="5" placeholder="市场（如 US）" required>'
        '<input type="text" name="brand" maxlength="100" placeholder="品牌"><input type="text" name="model" maxlength="100" placeholder="型号">'
        '<input type="text" name="gtin" placeholder="GTIN"><input type="text" name="asin" maxlength="10" placeholder="ASIN">'
        + _operator() + '<button type="submit" class="btn">查询目录</button></form>'
        '<p class="muted">回放模式只读合成样本（模拟数据，不能充当真实需求的供给证据）；实时模式下目录未配置或无权限会如实标明。</p></details>'
        + '<h4 style="margin:12px 0 4px">实际用途与特性比较</h4>'
        + ('<table><thead><tr><th>比较项</th><th>需求方提出</th><th>来源具备</th><th>证据</th><th>核对依据</th></tr></thead>'
           f'<tbody>{"".join(compare_rows)}</tbody></table>' if compare_rows else '<p class="muted">尚无比较记录：有现货也要比较实际用途才算已满足。</p>')
        + (f'<form method="post" action="/pathb/supply/compare" class="inline-form">{hidden}'
           f'<select name="source_id">{source_opts}</select>'
           '<select name="kind"><option value="use">实际用途</option><option value="feature">特性</option></select>'
           '<input type="text" name="feature" maxlength="80" placeholder="特性名称（比较特性时必填）">'
           '<select name="demanded"><option value="unknown">需求方是否提出：未知</option><option value="yes">提出</option>'
           '<option value="no">未提出</option></select>'
           '<select name="offered"><option value="unknown">来源是否具备：未知</option><option value="yes">具备</option>'
           '<option value="no">不具备</option></select>'
           '<input type="text" name="basis" maxlength="500" placeholder="核对依据（看了什么）" required>'
           f'<span class="muted">证据：{evidence_opts or "（无）"}</span>'
           + _operator() + '<button type="submit" class="btn">记录比较</button></form>' if view["sources"] else "")
        + (f'<form method="post" action="/pathb/supply/decide" class="inline-form" style="margin-top:8px">{hidden}'
           + _operator() + '<button type="submit" class="btn btn-primary">记录当前判定</button></form>' )
        + (f'<details><summary>判定历史（{len(view["decisions"])} 次）</summary><ul>{decision_rows}</ul></details>' if decision_rows else "")
        + _supplier_costs_html(view, data_class=data_class, decision=decision, back=back,
                               quantity=cost_qty, currency=cost_currency)
        + _backlinks(view, data_class)
        + _tasks_html(view, view["scout_id"], data_class, decision, back)
        + '</section>'
    )


def _unlabeled_card(view: dict) -> str:
    e = _views().e
    return (
        f'<section class="card" id="supply-{e(view["group_id"])}" data-unlabeled="1">'
        f'<h3 style="margin-top:0">{e(view["product"])} · 用途：{e(view["use"])}</h3>'
        f'<div class="notice notice-warn">产品未识别：该组 {view["evidence_count"]} 条证据不能合成同一需求，不做供给核对、不生成核实任务；'
        f'请先在<a href="{e(agg_ui_url(view["scout_id"], view["data_class"], view["decision"]))}">需求聚合</a>完善词表或人工改组。</div>'
        f'<p class="muted">证据 {view["evidence_count"]} 条 · 视频 {view["video_count"]} 个 · 独立表达者 {view["expressers"]} 人</p></section>'
    )


def agg_ui_url(scout_id: str, data_class: str, decision: str) -> str:
    from .pathb_aggregate_ui import aggregate_url

    return aggregate_url(scout_id, data_class=data_class, decision=decision)


def render_body(app, views: list[dict], unlabeled: list[dict], *, data_class: str, decision: str, back: str,
                cost_qty: str = "", cost_currency: str = "") -> str:
    e = _views().e
    scouts = app.workbench.list_scouts()
    scout_id = (views + unlabeled)[0]["scout_id"] if (views or unlabeled) else ""
    opts = "".join(
        f'<option value="{e(s["scout_id"])}"{" selected" if s["scout_id"] == scout_id else ""}>{e(s["name"])}</option>'
        for s in scouts
    )
    class_opts = "".join(
        f'<option value="{code}"{" selected" if code == data_class else ""}>{e(label)}</option>' for code, label in DATA_CLASSES
    )
    dec_opts = "".join(
        f'<option value="{code}"{" selected" if code == decision else ""}>{e(label)}</option>' for code, label in DECISIONS
    )
    replay = bool(getattr(app.workbench, "replay_only", False))
    counts = {code: sum(1 for v in views if v["status"] == code) for code in core.STATUS_LABELS}
    body = (
        '<section class="card"><h1 style="margin:0 0 8px;font-size:20px">路径 B · 竞争与供给</h1>'
        '<form method="get" action="/pathb/supply" class="inline-form" id="supply-toolbar">'
        f'<select name="scout_id">{opts}</select>'
        f'<select name="data_class" aria-label="数据类别">{class_opts}</select>'
        f'<select name="decision" aria-label="候选结论">{dec_opts}</select>'
        '<button type="submit" class="btn">查看供给核对</button></form>'
        f'<p id="supply-totals">已满足 <strong>{counts[core.STATUS_SATISFIED]}</strong> 组 · 有缺口 <strong>{counts[core.STATUS_GAP]}</strong> 组 · '
        f'待核实 <strong>{counts[core.STATUS_VERIFY]}</strong> 组 · 产品未识别 <strong>{len(unlabeled)}</strong> 组（不合成需求）</p>'
        + (f'<p class="muted">回放模式：目录查询只读合成样本（模拟数据）。</p>' if replay else "")
        + '</section>'
    )
    if not views and not unlabeled:
        return body + '<section class="card" id="supply-empty"><p class="muted">当前条件下没有可核对的需求组。</p></section>'
    return body + "".join(_group_card(app, v, data_class=data_class, decision=decision, back=back, cost_qty=cost_qty,
                                      cost_currency=cost_currency) for v in views) \
        + "".join(_unlabeled_card(u) for u in unlabeled)


def _get_page(app, _groups, query, _form):
    svc = _service(app)
    scouts = app.workbench.list_scouts()
    scout_id = _form_str(query, "scout_id").strip() or (scouts[0]["scout_id"] if scouts else "")
    data_class = _form_str(query, "data_class") or "operational"
    decision = _form_str(query, "decision") or "review"
    if data_class not in dict(DATA_CLASSES):
        data_class = "operational"
    if decision not in dict(DECISIONS):
        decision = "review"
    if not scout_id:
        return _page(app, "竞争与供给", '<section class="card"><p class="muted">还没有 Scout。</p></section>',
                     notice=_form_str(query, "msg"), error=_form_str(query, "err"))
    try:
        view = svc.agg.aggregate(scout_id, data_class=data_class, decision=decision)
        views, unlabeled = [], []
        for group in view["groups"]:
            if group["product"] == agg.UNLABELED:
                unlabeled.append({**group, "scout_id": scout_id, "data_class": data_class, "decision": decision})
            else:
                views.append(svc.evaluate(scout_id, data_class, decision, group["group_id"]))
        cost_qty = _form_str(query, "cost_qty").strip()
        target = _form_str(query, "group_id").strip()
        for view in views:
            if cost_qty and view["group_id"] == target:
                view["cost_check"] = svc.cost_check(scout_id, data_class, decision, view["group_id"], cost_qty,
                                                    currency=_form_str(query, "cost_currency"))
    except (core.SupplyError, agg.AggregateError) as exc:
        return _page(app, "竞争与供给", f'<section class="card"><div class="notice notice-danger">{_views().e(str(exc))}</div></section>',
                     error=_form_str(query, "err"))
    return _page(app, "竞争与供给", render_body(app, views, unlabeled, data_class=data_class, decision=decision,
                                                back=supply_url(scout_id, data_class=data_class, decision=decision),
                                                cost_qty=_form_str(query, "cost_qty").strip(),
                                                cost_currency=_form_str(query, "cost_currency").strip()),
                 notice=_form_str(query, "msg"), error=_form_str(query, "err"))


def _ctx(form: dict) -> tuple[str, str, str, str]:
    data_class = _form_str(form, "data_class").strip() or "operational"
    decision = _form_str(form, "decision").strip() or "review"
    scout_id = _form_str(form, "scout_id").strip()
    back = _form_str(form, "back").strip()
    if not back.startswith("/pathb/supply?"):
        back = supply_url(scout_id, data_class=data_class, decision=decision)
    return scout_id, data_class, decision, back


def _done(back: str, msg: str):
    return _redirect(f"{back}&{urlencode({'msg': msg})}")


def _fail(back: str, exc: Exception):
    return _redirect(f"{back}&{urlencode({'err': str(exc)})}")


def _post_source(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        _source, created = _service(app).add_manual_source(
            scout_id, data_class, decision, _form_str(form, "group_id").strip(), form, by=_form_str(form, "by"),
        )
    except core.SupplyError as exc:
        return _fail(back, exc)
    return _done(back, "已登记来源并重算" if created else "该来源已登记过，未重复添加")


def _post_catalog(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        out = _service(app).catalog_lookup(
            scout_id, data_class, decision, _form_str(form, "group_id").strip(), form, by=_form_str(form, "by"),
        )
    except core.SupplyError as exc:
        return _fail(back, exc)
    states = "、".join(f'{l["platform"]} {l["state_label"]}' for l in out["lookups"])
    return _done(back, f"目录查询完成（{states}），新增来源 {out['sources_added']} 条"
                 + (f"，{out['class_mismatch']} 条命中因数据类别不同未采用" if out["class_mismatch"] else ""))


def _post_compare(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        view = _service(app).compare(
            scout_id, data_class, decision, _form_str(form, "group_id").strip(), form, by=_form_str(form, "by"),
        )
    except core.SupplyError as exc:
        return _fail(back, exc)
    return _done(back, f'已记录比较，当前判定：{view["status_label"]}')


def _post_decide(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        view = _service(app).decide(
            scout_id, data_class, decision, _form_str(form, "group_id").strip(), by=_form_str(form, "by"),
        )
    except core.SupplyError as exc:
        return _fail(back, exc)
    return _done(back, f'已记录判定：{view["status_label"]}（指纹 {view["recorded"]["inputs_sha256"][:16]}）')


def _post_task(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        task, created = _service(app).open_task(
            scout_id, data_class, decision, _form_str(form, "group_id").strip(), question=_form_str(form, "question"),
            owner=_form_str(form, "owner"), due_in_days=int(_form_str(form, "due_in_days") or 7), by=_form_str(form, "by"),
        )
    except (core.SupplyError, ValueError) as exc:
        return _fail(back, exc)
    return _done(back, f'已生成供给核实任务 #{task["task_id"]}' if created
                 else f'该组已有未关闭的核实任务 #{task["task_id"]}，未重复创建')


def _post_cost(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        _row, created = _service(app).add_supplier_cost(
            scout_id, data_class, decision, _form_str(form, "group_id").strip(), form, by=_form_str(form, "by"))
    except core.SupplyError as exc:
        return _fail(back, exc)
    return _done(back, "已登记国内供应商成本并重算" if created else "该成本记录已登记过，未重复添加")


def _post_task_close(app, _groups, _query, form):
    scout_id, data_class, decision, back = _ctx(form)
    try:
        task = _service(app).close_task(
            int(_groups[0]), scout_id=scout_id, data_class=data_class, decision=decision,
            group_id=_form_str(form, "group_id").strip(), outcome=_form_str(form, "outcome"), by=_form_str(form, "by"))
    except core.SupplyError as exc:
        return _fail(back, exc)
    return _done(back, f'核实任务 #{task["task_id"]} 已记录结果并关闭')


def _mount(app) -> None:
    if app.workbench is None:
        return
    _service(app)
    app.add_route("GET", PAGE_ROUTE, _get_page)
    app.add_route("POST", SOURCE_ROUTE, _post_source)
    app.add_route("POST", CATALOG_ROUTE, _post_catalog)
    app.add_route("POST", COMPARE_ROUTE, _post_compare)
    app.add_route("POST", DECIDE_ROUTE, _post_decide)
    app.add_route("POST", TASK_ROUTE, _post_task)
    app.add_route("POST", TASK_CLOSE_ROUTE, _post_task_close)
    app.add_route("POST", COST_ROUTE, _post_cost)


_REGISTERED = False


def register() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    from . import web

    web.register_web_extension(_mount)
    _REGISTERED = True
