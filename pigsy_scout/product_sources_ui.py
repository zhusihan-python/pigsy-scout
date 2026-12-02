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

from . import model_probe as mp
from . import product_sources as ps

ROUTE = "/product-sources"
P2_PATTERN = r"^/product-quantities((?:/import|/records/[A-Za-z0-9_]+)?)$"
STATE_BADGE = {
    "live": "green", "authorized_file": "green", "sandbox": "blue", "replay": "blue", "not_configured": "grey", "forbidden": "red",
    "rate_limited": "amber", "error": "red", "no_result": "grey",
}
MARKET_OPTIONS = ("US", "CA", "MX", "UK", "DE", "FR", "IT", "ES", "JP", "AU", "BR", "NL", "SE", "PL", "TR", "IN", "AE", "SA", "SG")
LM358DR_EXAMPLE_URL = "/product-sources?" + urlencode({
    "platform": "probe", "market": "US", "brand": "Texas Instruments", "model": "LM358DR",
})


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
        for value, label in (
            ("probe", "型号探测（TI 原厂 + DigiKey + Keepa）"),
            ("ti", "TI 原厂料号页"),
            ("digikey", "DigiKey v4（分销报价与库存）"),
            ("keepa", "Keepa（Amazon 商品与需求信号）"),
            ("amazon", "Amazon SP-API"),
            ("shopify", "Shopify Global Catalog"),
            ("both", "Amazon SP-API + Shopify"),
        ))
    def input_field(name, label, hint):
        value = e(q.get(name, ""))
        return (f'<div class="field"><label for="pq-{e(name)}">{e(label)}</label>'
                f'<input id="pq-{e(name)}" type="text" name="{e(name)}" value="{value}" placeholder="{e(hint)}"></div>')

    fields = "".join(input_field(*spec) for spec in (
            ("brand", "制造商 / 品牌（原样）", "例如 Texas Instruments"), ("model", "完整型号（OPN）", "例如 LM358DR"),
            ("gtin", "GTIN", "8–14 位数字，可不填"), ("asin", "ASIN", "10 位，Amazon / Keepa")))
    return (
        '<form method="get" action="/product-sources" id="product-sources-form"><div class="form-grid">'
        f'<div class="field"><label for="pq-platform">来源</label><select id="pq-platform" name="platform">{platform_opts}</select></div>'
        f'<div class="field"><label for="pq-market">市场</label><select id="pq-market" name="market">{opts}</select></div>'
        f'{fields}</div>'
        '<p><button class="btn btn-primary" type="submit">查询</button> '
        f'<a class="btn" href="{e(LM358DR_EXAMPLE_URL)}">示例：Texas Instruments LM358DR（US 探测）</a> '
        '<span class="sub">按市场 + 制造商 / 完整型号查询，无需卖家凭据或店铺。</span></p></form>')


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


def _safe_http_url(url) -> str:
    """只允许 http / https 且带主机的外链；其余方案（javascript:/data:/file: 等）返回空串。"""

    text = str(url or "").strip()
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        return text
    return ""


def _render_external_link(url, label: str | None = None) -> str:
    """安全渲染外链：仅 http/https 输出 <a>，其余方案只作转义纯文本显示。"""

    raw = str(url or "").strip()
    if not raw:
        return "—"
    safe = _safe_http_url(raw)
    if safe:
        text = label if label is not None else safe
        return f'<a href="{e(safe)}" target="_blank" rel="noopener noreferrer">{e(text)}</a>'
    return f'<span class="mono">{e(raw)}</span> <span class="sub">（非 http/https 链接，仅作文本显示）</span>'


def _probe_evidence_banner(ev_stats: dict | None) -> str:
    if not ev_stats:
        return ""
    by_class = ev_stats.get("by_class") or {}
    badges = "".join(
        f' {badge(dc, "blue" if dc == "simulated" else "green")}'
        for dc in sorted(by_class)
    ) or f' {badge(ev_stats["data_class"], "blue" if ev_stats["data_class"] == "simulated" else "green")}'
    if len(by_class) > 1:
        rows = "".join(
            f'<li>{badge(dc, "blue" if dc == "simulated" else "green")} '
            f'当前查询累计独立证据：<strong>{e(st["total_for_query"])}</strong> 条'
            f'（本次新增 <strong>{e(st["inserted"])}</strong> 条 · 重复去重 <strong>{e(st["deduplicated"])}</strong> 条 · '
            f'该性质总计 {e(st["total_in_class"])} 条）</li>'
            for dc, st in sorted(by_class.items())
        )
        detail_html = f"<ul>{rows}</ul>"
    else:
        only_dc, st = next(iter(by_class.items())) if by_class else (ev_stats["data_class"], ev_stats)
        detail_html = (
            f'<p>当前查询（{e(ev_stats.get("query_key") or "—")}）累计独立证据：<strong>{e(st["total_for_query"])}</strong> 条'
            f'（本次新增 <strong>{e(st["inserted"])}</strong> 条 · 重复查询已去重 <strong>{e(st["deduplicated"])}</strong> 条；'
            f'{e(only_dc)} 总独立证据 {e(st["total_in_class"])} 条）。</p>'
        )
    return (
        '<section class="card" id="probe-evidence-summary"><div class="card-head">'
        f'<h2>独立证据账本（去重）</h2><span>{badges}</span></div>'
        f'{detail_html}'
        '<p class="sub">按数据性质与核心字段内容指纹幂等去重，实体与查询关联分离：重复查询或经料号/ASIN/GTIN 多次查到同一证据均不增加独立证据数，模拟与运营严格分账。</p></section>'
    )


def _render_ti_card(res: dict) -> str:
    blocks = []
    for hit in res["exact"]:
        pack_str = f'{hit["pack_qty"]} 件 / {hit["carrier"]}' if hit.get("pack_qty") else (hit.get("carrier_raw") or "未知")
        url_html = _render_external_link(hit.get("url"))
        ds_html = _render_external_link(hit.get("datasheet_url"))
        kv = (
            f'<dt>制造商</dt><dd>{e(hit.get("manufacturer") or "—")}</dd>'
            f'<dt>完整订购料号（OPN）</dt><dd><strong>{e(hit.get("orderable_part_number") or "—")}</strong></dd>'
            f'<dt>基础系列</dt><dd>{e(hit.get("base_family") or "—")}</dd>'
            f'<dt>封装 / 引脚</dt><dd>{e(hit.get("package_pins") or "未知")}</dd>'
            f'<dt>原厂标准包装</dt><dd>{e(pack_str)}</dd>'
            f'<dt>生命周期状态</dt><dd>{e(hit.get("lifecycle_status") or "未知")}</dd>'
            f'<dt>工作温度 / RoHS</dt><dd>{e(hit.get("operating_temp") or "未知")} / {e(hit.get("rohs") or "未知")}</dd>'
            f'<dt>原厂页参考价</dt><dd>{e(hit.get("reference_price") or "未知")} <span class="sub">（TI 公开页参考价，非分销实时库存件数）</span></dd>'
            f'<dt>原厂依据链接</dt><dd>{url_html}</dd>'
            f'<dt>数据手册</dt><dd>{ds_html}</dd>'
            f'<dt>核对时间（UTC）</dt><dd>{e(hit.get("observed_at") or res.get("observed_at") or "未知")}</dd>'
        )
        blocks.append(f'<div class="sub-box"><p><strong>{e(hit["basis"])}</strong></p><dl class="kv">{kv}</dl></div>')
    exact_html = (
        '<section class="card"><div class="card-head"><h3>TI 原厂精确核对</h3></div>' + "".join(blocks) + "</section>"
        if blocks else ""
    )
    cand_rows = "".join(
        f'<tr><td>{e(c.get("orderable_part_number") or c.get("part_number") or "—")}</td>'
        f'<td>{e(c.get("manufacturer") or "—")}</td>'
        f'<td>{e(c.get("package_pins") or "未知")}</td>'
        f'<td>{e(c.get("basis") or "")}</td>'
        f'<td>{_render_external_link(c.get("url"), "原页")}</td></tr>'
        for c in res["similar"]
    )
    cand_html = (
        '<section class="card"><div class="card-head"><h3>TI 候选 / 系列提示</h3></div>'
        '<table><thead><tr><th>标识</th><th>制造商</th><th>封装</th><th>匹配理由</th><th>链接</th></tr></thead>'
        f'<tbody>{cand_rows}</tbody></table></section>'
        if cand_rows else ""
    )
    return exact_html + cand_html


def _render_digikey_variations(hit: dict) -> str:
    variations = hit.get("variations") or []
    if not variations:
        return '<p class="sub">该商品未返回 ProductVariations 包装变体。</p>'
    rows = []
    for v in variations:
        pricing_str = "；".join(f'{p["break_qty"]}+：{p["unit_price"]}' for p in v.get("pricing") or []) or "无阶梯价"
        std_pkg = f'{v["standard_package"]} 件/包装' if v.get("standard_package") else "未知"
        moq = f'{v["moq"]} 件' if v.get("moq") else "未知"
        qty_badge = badge("真实零", "amber") if v["qty_state"] == "zero" else (
            badge("未知", "grey") if v["qty_state"] == "unknown" else ""
        )
        rows.append(
            f'<tr><td class="mono">{e(v["digikey_pn"] or "—")}</td>'
            f'<td>{e(v["package_type"])}<div class="sub">标准包：{e(std_pkg)} · {e(v["shared_pool_note"])}</div></td>'
            f'<td>{e(v["qty_display"])} {qty_badge}<div class="sub">单位：{e(v["unit"])} · 地区：{e(v["market"])} · 时间：{e(v["observed_at"] or "未知")}</div></td>'
            f'<td>MOQ {e(moq)}<div class="sub">{e(pricing_str)}</div></td>'
            f'<td>{e(v["supplier"])}</td></tr>'
        )
    warn = f'<div class="notice notice-warn">{e(hit["pool_warning"])}</div>' if hit.get("pool_warning") else ""
    return (
        warn
        + '<table><thead><tr><th>DigiKey 料号</th><th>包装与库存池口径</th><th>渠道可供数（单位 / 地区 / 时间）</th><th>起订量与阶梯报价</th><th>供货方</th></tr></thead>'
        + f'<tbody>{"".join(rows)}</tbody></table>'
    )


def _render_digikey_card(res: dict) -> str:
    exact_blocks = []
    for hit in res["exact"]:
        url_html = _render_external_link(hit.get("url"), "DigiKey 商品页")
        ds_html = _render_external_link(hit.get("datasheet_url"), "数据手册")
        kv = (
            f'<dt>完整料号（MPN）</dt><dd><strong>{e(hit["mpn"])}</strong></dd>'
            f'<dt>制造商</dt><dd>{e(hit["manufacturer"])}</dd>'
            f'<dt>基础系列 / 状态</dt><dd>{e(hit["base_number"] or "—")} / {e(hit["product_status"] or "未知")}</dd>'
            f'<dt>商品级可供数（原值）</dt><dd>{e(hit["product_qty_display"])} <span class="sub">（单位：piece · 地区：{e(hit["market"])} · 不对下方共享卷盘池变体二次相加）</span></dd>'
            f'<dt>原厂公开可供数</dt><dd>{e(hit["manufacturer_public_qty"])}</dd>'
            f'<dt>观察时间（UTC）</dt><dd>{e(hit["observed_at"] or "未知")}</dd>'
            f'<dt>链接</dt><dd>{url_html} · {ds_html}</dd>'
        )
        exact_blocks.append(
            f'<div class="sub-box"><p><strong>{e(hit["basis"])}</strong></p>'
            f'<dl class="kv">{kv}</dl>{_render_digikey_variations(hit)}</div>'
        )
    exact_html = (
        '<section class="card"><div class="card-head"><h3>DigiKey 精确命中（分销报价与渠道库存）</h3></div>'
        + "".join(exact_blocks) + "</section>"
        if exact_blocks else ""
    )
    cand_rows = []
    for c in res["similar"]:
        pkgs = "、".join(f'{v["package_type"]}:{v["qty_display"]}' for v in c.get("variations") or []) or c.get("product_qty_display", "未知")
        cand_rows.append(
            f'<tr><td class="mono">{e(c["mpn"] or "—")}</td>'
            f'<td>{e(c["manufacturer"] or "—")}<div class="sub">基础系列：{e(c["base_number"] or "—")}</div></td>'
            f'<td>{e(c["description"] or "—")}</td>'
            f'<td>{e(c["basis"])}</td>'
            f'<td>{e(pkgs)}<div class="sub">地区：{e(c["market"])} · 时间：{e(c["observed_at"] or "未知")}</div></td></tr>'
        )
    cand_html = (
        '<section class="card"><div class="card-head"><h3>DigiKey 候选（不同后缀 / 不同制造商 / 系列名 / 套装）</h3>'
        '<span class="sub">无完整料号+制造商精确依据的结果保留为候选，不计为精确命中</span></div>'
        '<table><thead><tr><th>料号</th><th>制造商</th><th>描述</th><th>匹配理由</th><th>包装与可供数（不求和）</th></tr></thead>'
        f'<tbody>{"".join(cand_rows)}</tbody></table></section>'
        if cand_rows else ""
    )
    return exact_html + cand_html


def _render_keepa_card(res: dict, *, p3: bool = False) -> str:
    market = (res.get("query") or {}).get("market", "US")
    exact_blocks = []
    for hit in res["exact"]:
        ph = hit["price_history"]
        ds = hit["demand_signals"]
        url_html = _render_external_link(hit.get("url"), hit["asin"]) if hit.get("url") else e(hit["asin"])
        sellers_extra = "、".join(hit["sellers"]) if hit.get("sellers") else "未返回 offers 列表"
        kv = (
            f'<dt>ASIN</dt><dd><strong>{url_html}</strong> · {e(hit["market_host"])}</dd>'
            f'<dt>标题</dt><dd>{e(hit["title"] or "—")}</dd>'
            f'<dt>结构化品牌 / 料号</dt><dd>{e(hit["brand"] or "未知")} / partNumber={e(hit["part_number"] or "未知")} / model={e(hit["model_field"] or "未知")}</dd>'
            f'<dt>包装数量</dt><dd><strong>{e(hit["pack_display"])}</strong></dd>'
            f'<dt>销售商（Buy Box）</dt><dd>{e(hit["seller_buybox"])}<div class="sub">报价方：{e(sellers_extra)}</div></dd>'
            f'<dt>历史价格（{e(ph["currency"])}）</dt><dd>Buy Box：{e(ph["buybox_price"])}（运费 {e(ph["buybox_shipping"])}） · '
            f'New 当前：{e(ph["new_current"])} · 30天均价：{e(ph["new_avg30"])} · 90天均价：{e(ph["new_avg90"])} · '
            f'区间最低/最高：{e(ph["new_min"])} / {e(ph["new_max"])}<div class="sub">{e(ph["window_note"])}</div></dd>'
            f'<dt>销售排名（BSR 原指标）</dt><dd>当前：{e(ds["bsr_current"])} · 30天均值：{e(ds["bsr_avg30"])} · 90天均值：{e(ds["bsr_avg90"])} · '
            f'主类目节点：{e(ds["bsr_category_id"])}<div class="sub">{e(ds["bsr_note"])}</div></dd>'
            f'<dt>排名下降频次（代理信号）</dt><dd>30天：{e(ds["rank_drops_30"])} 次 · 90天：{e(ds["rank_drops_90"])} 次'
            f'<div class="sub">{e(ds["rank_drops_note"])}</div></dd>'
            f'<dt>过去一月至少购买次数（Keepa monthlySold）</dt><dd><strong>{e(ds["monthly_sold_display"])}</strong>'
            f'<div class="sub">{e(ds["monthly_sold_method"])}</div></dd>'
            f'<dt>在售报价数</dt><dd>总计：{e(ds["total_offers_display"])} · FBA：{e(ds["fba_offers_display"])} · FBM：{e(ds["fbm_offers_display"])}</dd>'
            f'<dt>数据更新时间（UTC）</dt><dd>{e(hit["observed_at"] or "未知")}</dd>'
        )
        p3_html = f'<p>{_p3_links(p3, market, hit["asin"])}</p>' if p3 and hit.get("asin") else ""
        exact_blocks.append(f'<div class="sub-box"><p><strong>{e(hit["basis"])}</strong></p><dl class="kv">{kv}</dl>{p3_html}</div>')

    exact_html = (
        '<section class="card"><div class="card-head"><h3>Keepa · 有型号依据的 Amazon ASIN</h3></div>'
        + "".join(exact_blocks) + "</section>"
        if exact_blocks else ""
    )
    cand_rows = []
    for c in res["similar"]:
        ph = c["price_history"]
        ds = c["demand_signals"]
        cand_rows.append(
            f'<tr><td class="mono">{e(c["asin"] or "—")}</td>'
            f'<td>{e(c["title"] or "—")}<div class="sub">品牌：{e(c["brand"] or "无")} · partNumber：{e(c["part_number"] or "无")} · 包装：{e(c["pack_display"])}</div></td>'
            f'<td>{e(c["basis"])}</td>'
            f'<td>New 当前：{e(ph["new_current"])} · BSR：{e(ds["bsr_current"])} · 报价数：{e(ds["total_offers_display"])}'
            f'<div class="sub">时间：{e(c["observed_at"] or "未知")}</div></td></tr>'
        )
    cand_html = (
        '<section class="card"><div class="card-head"><h3>Keepa · 候选 ASIN（缺少型号依据 / 不同后缀 / 不同品牌 / 套装）</h3>'
        '<span class="sub">缺少结构化型号依据的结果只列候选，不视作精确对应</span></div>'
        '<table><thead><tr><th>ASIN</th><th>商品与包装</th><th>为何仅列候选</th><th>参考指标（原值，不折算销量）</th></tr></thead>'
        f'<tbody>{"".join(cand_rows)}</tbody></table></section>'
        if cand_rows else ""
    )
    return exact_html + cand_html


def render_probe_result(res: dict, *, p3: bool = False) -> str:
    state = res["state"]
    state_label = res.get("state_label") or mp.PROBE_STATES.get(state, state)
    badge_kind = "blue" if res.get("data_class") == "simulated" and state == "authorized_file" else STATE_BADGE.get(state, "grey")
    platform_titles = {
        "ti": "TI 原厂公开料号核对",
        "digikey": "DigiKey v4 · 分销报价与渠道库存",
        "keepa": "Keepa · Amazon 商品与需求信号",
    }
    title = platform_titles.get(res["platform"], res["platform"])
    meta = res.get("meta") or {}
    meta_bits = []
    if meta.get("source_note"):
        meta_bits.append(f'出处：{meta["source_note"]}')
    if meta.get("tokens_consumed") is not None:
        meta_bits.append(f'tokensConsumed={meta["tokens_consumed"]} / tokensLeft={meta.get("tokens_left")}')
    meta_line = f'<p class="sub">{e(" · ".join(meta_bits))}</p>' if meta_bits else ""
    manual_line = ""
    if meta.get("manual_verify_url"):
        manual_line = (
            f'<p class="sub">人工核验路径：{_render_external_link(meta["manual_verify_url"])}'
            + (f' — {e(meta.get("manual_verify_note") or "")}' if meta.get("manual_verify_note") else "")
            + "</p>"
        )
    out = [
        f'<section class="card" id="probe-card-{e(res["platform"])}"><div class="card-head"><h2>{e(title)}</h2>'
        f'<span>{badge(state_label, badge_kind)} {badge(res["data_class"], "blue" if res["data_class"] == "simulated" else "green")}'
        + (f' {badge(res["production_status"], "amber" if "待验" in res.get("production_status", "") else "grey")}' if res.get("production_status") else "")
        + "</span></div>"
        f'<p class="sub">市场：{e(res["query"]["market"])}'
        + (f'（{e(res["market_id"])}）' if res.get("market_id") else "")
        + f' · 观察时间（UTC）：{e(res.get("observed_at") or "未知")} · 覆盖范围：{e(res.get("coverage") or "—")}</p>'
        + meta_line
        + manual_line
    ]
    if res.get("message"):
        kind = "notice-ok" if state in ("live", "authorized_file", "sandbox", "replay") and res["exact"] else (
            "notice-bad" if state in ("forbidden", "error") else "notice-warn"
        )
        out.append(f'<div class="notice {kind}">{e(res["message"])}</div>')
    if res.get("detail"):
        d = res["detail"]
        out.append(
            f'<p class="sub mono">code={e(d.get("code"))} · HTTP {e(d.get("status"))} · {e(d.get("path"))}'
            + (f'<br>{e(d.get("details"))}' if d.get("details") else "")
            + "</p>"
        )
    out.append("</section>")
    if res["platform"] == "ti":
        out.append(_render_ti_card(res))
    elif res["platform"] == "digikey":
        out.append(_render_digikey_card(res))
    elif res["platform"] == "keepa":
        out.append(_render_keepa_card(res, p3=p3))
    if res.get("requests"):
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
        '<section class="card" id="product-sources-panel"><div class="card-head"><h2>按型号查询商品目录与型号探测</h2>'
        f'<span>{badge(mode_label, "blue" if replay else "green")}</span></div>'
        '<p>从同一入口执行首期型号探测（TI 原厂核对 + DigiKey v4 分销报价与渠道库存 + Keepa Amazon 需求信号），'
        '或查询 Amazon SP-API / Shopify Global Catalog，无需卖家凭据或店铺。精确命中与候选分开，排名与销量分开，未知与零分开。</p>'
        f'<p class="sub">TI 原厂：{e(public["ti"])} · DigiKey v4：{e(public["digikey"])} · Keepa：{e(public["keepa"])}<br>'
        f'Amazon SP-API：{e(public["amazon"])} · Shopify Global Catalog：{e(public["shopify"])}'
        + ("（凭据只存服务端）" if not replay else "") + "</p>"
        f'{_form({"platform": platform or "probe"}, market)}'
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
    probe_store = mp.ProbeEvidenceStore(wb.db_path, replay_only=replay)
    app.product_sources = SimpleNamespace(router=router, probe_store=probe_store, replay=replay, p3=False)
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
    is_probe = raw["platform"] in mp.PROBE_PLATFORMS
    head = ('<div class="page-head"><h1>商品目录查询与型号探测</h1><div class="sub">'
            + ("回放模式：只读合成样本，零外联，数据性质 simulated。" if replay else "实时模式：TI 公开页可直接核对；未配置密钥的来源标明「未配置」且零外联，支持经授权文件离线解析。")
            + ' · <a href="/sources">← 数据源</a></div></div>')
    results_html = ""
    status = 200
    if submitted:
        try:
            if is_probe:
                results = mp.query_probe(query, replay_only=replay, db_path=wb.db_path,
                                         project_dir=getattr(wb, "project_dir", None))
                q = results[0]["query"]
                ev_stats = None
                probe_store = getattr(app.product_sources, "probe_store", None)
                if probe_store is not None:
                    ev_stats = probe_store.record_results(results, q)
                results_html = _probe_evidence_banner(ev_stats) + "".join(
                    render_probe_result(r, p3=app.product_sources.p3) for r in results
                )
            else:
                results = ps.query(query, replay_only=replay, db_path=wb.db_path,
                                   project_dir=getattr(wb, "project_dir", None))
                q = results[0]["query"]
                results_html = "".join(render_result(r, router=app.product_sources.router, p3=app.product_sources.p3) for r in results)
            quantity_html = _quantity_block(app.product_sources.router, q, replay=replay)
        except ps.SourceError as exc:
            status = 400
            q = mp.parse_probe_query(query) if is_probe else ps.parse_query(query)
            results_html = f'<div class="notice notice-bad">{e(exc)}</div>'
            quantity_html = ""
        except Exception as exc:  # noqa: BLE001 - 扩展路由的异常不在主线 Handler 的捕获范围内，必须自己兜住
            status = 500
            q = mp.parse_probe_query(query) if is_probe else ps.parse_query(query)
            results_html = f'<div class="notice notice-bad">商品查询处理出错：{e(type(exc).__name__)}。未写入任何数据。</div>'
            quantity_html = ""
    else:
        q = mp.parse_probe_query({"platform": raw["platform"] or "probe"})
        quantity_html = _quantity_block(app.product_sources.router, {}, replay=replay)
    public = _public_status(wb, replay)
    mode_badge = badge(_mode(wb)[1], "blue" if replay else "green")
    body = (head + '<section class="card" id="product-sources-form-card"><div class="card-head"><h2>查询条件</h2>'
            f'<span>{mode_badge} <span class="sub">TI：{e(public["ti"])} · DigiKey：{e(public["digikey"])} · Keepa：{e(public["keepa"])}'
            f' · Amazon：{e(public["amazon"])} · Shopify：{e(public["shopify"])}</span></span></div>'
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


def _probe_config(wb):
    return mp.ProbeConfig.load(db_path=wb.db_path, project_dir=getattr(wb, "project_dir", None))


def _public_status(wb, replay: bool) -> dict:
    """展示用的配置状态。回放不读任何凭据：合成样本无需授权。"""

    if replay:
        return {
            "amazon": "回放无需授权", "shopify": "回放无需授权", "amazon_region_override": "",
            "ti": "回放无需授权", "digikey": "回放无需授权", "keepa": "回放无需授权",
        }
    merged = dict(_source_config(wb).public())
    merged.update(_probe_config(wb).public())
    return merged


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
