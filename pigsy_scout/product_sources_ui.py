"""P1 · 商品目录查询的页面片段与 Web 路由挂载。

- `render_panel(wb)`：数据源页（webviews.render_sources）里的入口表单，提交到 GET /product-sources。
- 扩展函数经 web.register_web_extension 注册（不改 web.py）：
  - GET  /product-sources                本页查询（只读，不写入）
  - GET/POST /product-quantities[/import, /records/<id>]   转交 P2 QuantityRouter.dispatch（POST 已先过主线同源校验）
  - GET  /amazon-quantities              转交 P3 amazon_quantities.handle（模块缺失则不注册）
- 显式 --replay（wb.replay_only）时查询零外联，只读合成样本；P2 的数据性质由其自身按 replay_only 限制为 simulated。
"""

from __future__ import annotations

from html import escape
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from . import product_sources as ps

ROUTE = "/product-sources"
P2_PATTERN = r"^/product-quantities((?:/import|/records/[A-Za-z0-9_]+)?)$"
STATE_BADGE = {
    "live": "green", "replay": "blue", "not_configured": "grey", "forbidden": "red",
    "rate_limited": "amber", "error": "red", "no_result": "grey",
}
MARKET_OPTIONS = ("US", "CA", "MX", "UK", "DE", "FR", "IT", "ES", "JP", "AU", "BR", "NL", "SE", "PL", "TR", "IN", "AE", "SA", "SG")


def e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def badge(text: str, kind: str = "grey") -> str:
    return f'<span class="badge badge-{e(kind)}">{e(text)}</span>'


def _first(mapping, key, default=""):
    values = (mapping or {}).get(key)
    if isinstance(values, (list, tuple)):
        values = values[0] if values else ""
    return values if isinstance(values, str) else default


def _mode(wb) -> tuple[bool, str]:
    replay = bool(getattr(wb, "replay_only", False))
    return replay, ("回放（显式 --replay · 零外联 · simulated）" if replay else "实时（真实接口 · 需服务端凭据）")


def _form(q: dict, market: str) -> str:
    opts = "".join(f'<option value="{e(code)}"{" selected" if code == market else ""}>{e(code)}</option>' for code in MARKET_OPTIONS)
    platform_opts = "".join(
        f'<option value="{e(value)}"{" selected" if q.get("platform") == value else ""}>{e(label)}</option>'
        for value, label in (("amazon", "Amazon SP-API"), ("shopify", "Shopify Global Catalog"), ("both", "两者")))
    def input_field(name, label, hint):
        value = e(q.get(name, ""))
        return (f'<div class="field"><label for="pq-{e(name)}">{e(label)}</label>'
                f'<input id="pq-{e(name)}" type="text" name="{e(name)}" value="{value}" placeholder="{e(hint)}"></div>')

    fields = "".join(input_field(*spec) for spec in (
            ("brand", "品牌（原样）", "例如 Acme"), ("model", "完整型号", "例如 SYN-X1"),
            ("gtin", "GTIN", "8–14 位数字，可不填"), ("asin", "ASIN", "10 位，仅 Amazon")))
    return (
        '<form method="get" action="/product-sources" id="product-sources-form"><div class="form-grid">'
        f'<div class="field"><label for="pq-platform">来源</label><select id="pq-platform" name="platform">{platform_opts}</select></div>'
        f'<div class="field"><label for="pq-market">市场</label><select id="pq-market" name="market">{opts}</select></div>'
        f'{fields}</div>'
        '<p><button class="btn btn-primary" type="submit">查询</button> '
        '<span class="sub">按市场 + 型号 / GTIN / ASIN 跨商家查询，无需店铺。查询为只读请求，不写入任何数据。</span></p></form>')


def _p3_links(mounted: bool, market: str, asin: str = "") -> str:
    if not mounted:
        return ""
    code = "UK" if market == "GB" else market  # P3 使用 UK 站点码
    params = {"market": code, **({"asin": asin} if asin else {})}
    return f'<a href="/amazon-quantities?{e(urlencode(params))}">Amazon 销量 / FBA 库存</a>'


def _quantity_block(router, q: dict, *, replay: bool) -> str:
    """同页并列 P2 的精确数量证据（不求和）：表格复用 P2 的 render_results_fragment，字段口径由 P2 统一维护。"""

    if router is None:
        return '<p class="sub">数量证据模块未安装。</p>'
    term = q.get("gtin") or q.get("model") or ""
    dc = "simulated" if replay else "operational"
    params = {"q": term, "brand": q.get("brand", ""), "market": q.get("market", ""), "data_class": dc}
    links = (f'<a href="/product-quantities?{e(urlencode(params))}">数量证据查询</a> · '
             f'<a href="/product-quantities/import?data_class={e(dc)}">本机粘贴导入入口</a>')
    head = f'<div class="card-head"><h3>数量证据（{e(dc)}）</h3><span class="sub">{links}</span></div>'
    if not term:
        return f'<section class="card">{head}<p class="sub">填写型号或 GTIN 后可查对应的数量证据。</p></section>'
    try:
        records = router.store.query(q=term, brand=q.get("brand", ""), market=q.get("market", ""), data_class=dc)
    except Exception as exc:  # noqa: BLE001 - 可选模块
        return f'<section class="card">{head}<p class="sub">数量证据读取失败：{e(type(exc).__name__)}。</p></section>'
    if not records:
        return (f'<section class="card">{head}<p>没有与该型号精确匹配的数量证据 —— 销量与库存为<b>未知</b>（不是 0）。'
                '<span class="sub">目录与报价接口不提供销量 / 库存；只能由获授权的报表导入。</span></p></section>')
    return f'<section class="card">{head}{router.render_results_fragment(records, data_class=dc, term=term)}</section>'


def _offer_table(hit: dict) -> str:
    if hit["offers_state"] != "ok" and not hit["offers"]:
        return f'<p class="sub">{e(hit["offers_note"] or "无报价")}</p>'
    rows = "".join(
        f'<tr><td>{e(o["seller"])}<div class="sub">{e(o["seller_role"])}</div></td>'
        f'<td>{e(o["price"])}<div class="sub">{e(o.get("unit_note") or "")}</div></td>'
        f'<td>{e(o["fulfillment"])}</td>'
        + (f'<td>{e("；".join(o["extra"]))}</td>' if o.get("extra") else "<td>—</td>")
        + (f'<td>{badge("缺字段：" + "、".join(o["missing"]), "amber")}</td>' if o["missing"] else "<td>—</td>")
        + "</tr>"
        for o in hit["offers"])
    return ('<table><thead><tr><th>报价方</th><th>价格（New）</th><th>配送</th><th>其他</th><th>字段完整性</th></tr></thead>'
            f'<tbody>{rows}</tbody></table><p class="sub">{e(hit["offers_note"])}</p>')


def _shopify_offer_table(hit: dict) -> str:
    """Shopify 候选的逐变体清单：商家、可售性、链接。不给价格。"""

    rows = "".join(
        f'<tr><td>{e(o["seller"])}</td><td>{e(o["available"])}<div class="sub">{e(o["source"])}</div></td>'
        + (f'<td><a href="{e(o["url"])}" target="_blank" rel="noopener noreferrer">商品页</a></td>' if o["url"] else "<td>—</td>")
        + "</tr>"
        for o in hit["offers"])
    if not rows:
        return '<p class="sub">响应没有 variants[]</p>'
    return ('<table><thead><tr><th>商家（seller.name / domain）</th><th>可售（availability.available）</th><th>链接</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>')


def _exact_card(res: dict, *, p3: bool) -> str:
    if not res["exact"]:
        return ""
    market = res["query"]["market"]
    blocks = []
    for hit in res["exact"]:
        kv = "".join(
            f'<dt>{e(label)}</dt><dd>{e(hit[key]) or "—"}</dd>'
            for key, label in (("asin", "ASIN"), ("brand", "品牌（目录）"), ("manufacturer", "制造商（目录）"),
                               ("model_number", "modelNumber"), ("part_number", "partNumber"), ("classification", "分类"),
                               ("identifiers", "该市场标识")))
        notes = "".join(f'<li>{e(n)}</li>' for n in hit["notes"])
        offers = hit["offers"]
        if hit["offers_state"] in ("forbidden", "rate_limited", "error"):
            d = hit.get("detail") or {}
            offer_html = (f'<p>{badge(ps.STATES[hit["offers_state"]], STATE_BADGE[hit["offers_state"]])} '
                          f'{e(hit["offers_note"])}</p>'
                          f'<p class="sub mono">HTTP {e(d.get("status"))} · code={e(d.get("code"))} · {e(d.get("path"))}</p>'
                          + (f'<p class="sub">{e(d.get("details"))}</p>' if d.get("details") else ""))
        else:
            offer_html = _offer_table(hit)
        blocks.append(
            '<div class="sub-box"><dl class="kv">' + kv + "</dl>"
            + (f'<ul class="sub">{notes}</ul>' if notes else "")
            + f'<p><strong>{e(hit["basis"])}</strong> · 已返回报价 {len(offers)} 条 · 销量 / 库存：未知</p>{offer_html}'
            + f'<p>{_p3_links(p3, market, hit["asin"])}</p></div>')
    return (f'<section class="card"><div class="card-head"><h2>精确命中</h2><span class="sub">'
            f'{e(res["query"]["market"])}（marketplaceId {e(res["market_id"])}）· 共 {len(res["exact"])} 条</span></div>'
            + "".join(blocks) + "</section>")


def _similar_card(res: dict) -> str:
    if not res["similar"]:
        return ""
    cells = []
    for h in res["similar"]:
        ident = h["asin"] or (h["identifiers"][0] if h["identifiers"] else "")
        notes = "".join(f'<div class="sub">{e(n)}</div>' for n in h["notes"])
        detail = (_shopify_offer_table(h) if h["offers"] else
                  (f'<div class="sub">{e(h["url"])}</div>' if h["url"] else ""))
        cells.append(f'<tr><td>{e(ident)}</td><td>{e(h["title"])}'
                     f'<div class="sub">{e(h["brand"])} {e(h["model_number"])} {e(h["part_number"])}</div></td>'
                     f'<td>{e(h["basis"])}{notes}{detail}</td><td class="sub">不提供</td></tr>')
    return ('<section class="card"><div class="card-head"><h2>相似候选</h2>'
            '<span class="sub">标题或推断字段只作线索：不提供价格等精确数值，不计为命中</span></div>'
            '<table><thead><tr><th>标识</th><th>标题</th><th>为何只是候选 / 逐变体清单</th><th>价格</th></tr></thead>'
            f'<tbody>{"".join(cells)}</tbody></table></section>')


def _requests_card(res: dict) -> str:
    rows = "".join(
        f'<tr><td>{e(r["step"])}</td><td class="mono">{e(r["method"])} {e(r["host"])}{e(r["path"])}</td>'
        f'<td class="mono">{e(urlencode(r["params"], doseq=True))}</td><td>{e(r["status"])}</td></tr>'
        for r in res["requests"])
    return ('<details><summary>证据：本次发出的请求（' + str(len(res["requests"])) + '）</summary><table>'
            '<thead><tr><th>步骤</th><th>请求</th><th>参数</th><th>结果</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></details>')


def render_result(res: dict, *, router=None, p3: bool = False) -> str:
    state = res["state"]
    out = [f'<section class="card"><div class="card-head"><h2>{e(res["platform"])}</h2>'
           f'<span>{badge(ps.STATES[state], STATE_BADGE[state])} {badge(res["data_class"], "blue" if res["mode"] == "replay" else "green")}'
           f' <span class="sub">市场 {e(res["query"]["market"])} · 型号「{e(res["query"]["model"])}」'
           f' · 品牌「{e(res["query"]["brand"])}」 · GTIN {e(res["query"]["gtin"]) or "—"} · ASIN {e(res["query"]["asin"]) or "—"}</span></span></div>']
    if res["message"]:
        kind = "notice-ok" if state in ("live", "replay") and res["exact"] else ("notice-bad" if state in ("forbidden", "error") else "notice-warn")
        out.append(f'<div class="notice {kind}">{e(res["message"])}</div>')
    if res["detail"]:
        d = res["detail"]
        out.append(f'<p class="sub mono">code={e(d.get("code"))} · HTTP {e(d.get("status"))} · {e(d.get("path"))}'
                   + (f'<br>{e(d.get("details"))}' if d.get("details") else "") + "</p>")
    out.append("</section>")
    out.append(_exact_card(res, p3=p3))
    out.append(_similar_card(res))
    out.append(_requests_card(res))
    return "".join(out)


def render_panel(wb, *, platform: str = "") -> str:
    """数据源页入口。只显示配置状态（已配置 / 未配置），不显示任何凭据。"""

    replay, mode_label = _mode(wb)
    public = _public_status(wb, replay)
    try:
        from pigsy_scout import amazon_quantities  # noqa: F401
        p3 = True
    except Exception:  # noqa: BLE001 - 可选模块
        p3 = False
    market = "US"
    return (
        '<section class="card" id="product-sources-panel"><div class="card-head"><h2>按型号查询商品目录</h2>'
        f'<span>{badge(mode_label, "blue" if replay else "green")}</span></div>'
        '<p>按市场 + 型号 / GTIN / ASIN 跨商家查询 Amazon 目录与 New 报价、Shopify Global Catalog，无需店铺。'
        '精确命中与相似候选分开；销量与库存不在目录里，显示为未知。</p>'
        f'<p class="sub">Amazon SP-API：{e(public["amazon"])} · Shopify Global Catalog：{e(public["shopify"])}'
        + ("（凭据只存服务端）" if not replay else "") + "</p>"
        f'{_form({"platform": platform}, market)}'
        '<p class="sub"><a href="/product-quantities?data_class=' + ("simulated" if replay else "operational") + '">数量证据（P2）</a>'
        + (f' · {_p3_links(True, market)}（P3）' if p3 else "") + "</p></section>")


# ---------------------------------------------------------------- 路由与挂载

def _mount(app) -> None:
    wb = app.workbench
    if wb is None:
        return
    replay = bool(getattr(wb, "replay_only", False))
    router = None
    try:
        from pigsy_scout import product_quantities as pq

        router = pq.QuantityRouter(pq.QuantityStore(wb.db_path, replay_only=replay), render_page_fn=app._extension_page)
    except Exception as exc:  # noqa: BLE001 - 可选模块
        import logging

        logging.getLogger("pigsy_scout.web").warning("数量证据模块未挂载：%s", type(exc).__name__)
    app.product_sources = SimpleNamespace(router=router, replay=replay, p3=False)
    app.add_route("GET", f"^{ROUTE}$", _get_product_sources)
    if router is not None:
        app.add_route("GET", P2_PATTERN, _get_quantities)
        app.add_route("POST", P2_PATTERN, _post_quantities)
    try:
        from pigsy_scout import amazon_quantities

        app.add_route("GET", r"^/amazon-quantities$", _get_amazon_quantities)
        app.product_sources.p3 = True
    except Exception as exc:  # noqa: BLE001 - 可选模块
        import logging

        logging.getLogger("pigsy_scout.web").warning("Amazon 数量模块未挂载：%s", type(exc).__name__)


def _page(app, status: int, title: str, body: str) -> tuple[int, str, bytes]:
    return status, "text/html; charset=utf-8", app._extension_page(title, body).encode("utf-8")


def _get_product_sources(app, groups, query, form):
    wb = app.workbench
    replay = bool(getattr(wb, "replay_only", False))
    raw = {key: _first(query, key) for key in ps.QUERY_KEYS}
    submitted = bool(raw["model"] or raw["gtin"] or raw["asin"])  # 只选市场不算查询
    head = ('<div class="page-head"><h1>商品目录查询</h1><div class="sub">'
            + ("回放模式：只读合成样本，零外联，数据性质 simulated。" if replay else "实时查询真实接口；未配置凭据的来源会标明「未配置」且不发出请求。")
            + ' · <a href="/sources">← 数据源</a></div></div>')
    results_html = ""
    status = 200
    if submitted:
        try:
            results = ps.query(query, replay_only=replay, db_path=wb.db_path,
                               project_dir=getattr(wb, "project_dir", None))
            q = results[0]["query"]
            results_html = "".join(render_result(r, router=app.product_sources.router, p3=app.product_sources.p3) for r in results)
            dc = "simulated" if replay else "operational"
            quantity_html = _quantity_block(app.product_sources.router, q, replay=replay)
        except ps.SourceError as exc:
            status = 400
            q = ps.parse_query(query)
            results_html = f'<div class="notice notice-bad">{e(exc)}</div>'
            quantity_html = ""
        except Exception as exc:  # noqa: BLE001 - 扩展路由的异常不在主线 Handler 的捕获范围内，必须自己兜住
            status = 500
            q = ps.parse_query(query)
            results_html = f'<div class="notice notice-bad">商品查询处理出错：{e(type(exc).__name__)}。未写入任何数据。</div>'
            quantity_html = ""
    else:
        q, quantity_html = ps.parse_query({"platform": raw["platform"]}), _quantity_block(app.product_sources.router, {}, replay=replay)
    public = _public_status(wb, replay)
    mode_badge = badge(_mode(wb)[1], "blue" if replay else "green")
    body = (head + '<section class="card" id="product-sources-form-card"><div class="card-head"><h2>查询条件</h2>'
            f'<span>{mode_badge} <span class="sub">Amazon：{e(public["amazon"])} · Shopify：{e(public["shopify"])}</span></span></div>'
            f'{_form(q, q["market"] or "US")}'
            + (f'<p>{_p3_links(app.product_sources.p3, q["market"] or "US")}</p>' if app.product_sources.p3 and q["market"] else "")
            + "</section>" + results_html + quantity_html)
    return _page(app, status, "商品目录查询", body)


def _p2_path(groups) -> str:
    return "/product-quantities" + (groups[0] if groups and groups[0] else "")


def _get_quantities(app, groups, query, form):
    resp = app.product_sources.router.dispatch("GET", _p2_path(groups), query=query)
    if resp is None:
        raise webNotFound()
    return resp


def _post_quantities(app, groups, query, form):
    resp = app.product_sources.router.dispatch("POST", _p2_path(groups), query=query, form=form)
    if resp is None:
        raise webNotFound()
    return resp


def _get_amazon_quantities(app, groups, query, form):
    from pigsy_scout import amazon_quantities

    wb = app.workbench
    replay = bool(getattr(wb, "replay_only", False))
    status, title, fragment = amazon_quantities.handle(query, replay_only=replay, amazon_get=_bound_amazon_get(wb, replay))
    return _page(app, status, title, fragment)


def _source_config(wb):
    return ps.SourceConfig.load(db_path=wb.db_path, project_dir=getattr(wb, "project_dir", None))


def _public_status(wb, replay: bool) -> dict:
    """展示用的配置状态。回放不读任何凭据：合成样本无需授权。"""

    if replay:
        return {"amazon": "回放无需授权", "shopify": "回放无需授权", "amazon_region_override": ""}
    return _source_config(wb).public()


def _bound_amazon_get(wb, replay: bool):
    """P3 在普通模式下必须用与本页同一份服务端配置的 amazon_get：同一账户目录可用则数量也可用。回放由 P3 自带样本。"""

    if replay:
        return None
    config = _source_config(wb)

    def bound(market, path, params=None, **kwargs):
        kwargs.setdefault("config", config)
        return ps.amazon_get(market, path, params, **kwargs)

    return bound


def webNotFound():
    """主线 NotFound：未命中时交回主线按 404 处理。"""

    import importlib

    return importlib.import_module("pigsy_scout.web").NotFound()


def register() -> None:
    import importlib

    web = importlib.import_module("pigsy_scout.web")
    web.register_web_extension(_mount)


register()
