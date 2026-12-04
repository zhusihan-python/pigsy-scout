"""路径 B · 按条件发现博主的页面接入：筛选条件表单、原生预览、运行详情与演示入口。

扩展函数经 web.register_web_extension 注册（不改 web.py 的路由主体）：
- POST /scouts/preview-creator 与 /scouts/<id>/preview-creator：新增 / 编辑页的「预览命中账号」按钮。
  整份编辑表单原样提交，服务端用与保存相同的 parse_scout_form 解析，再走与运行同一套评估。
- GET /creator-discovery：从顶部导航可达的演示入口，说明生产授权缺口并链接到预填好的新建页。
"""

from __future__ import annotations

import re

from . import config as cfg_mod
from . import creator_discovery as discovery

NEW_PREVIEW_ROUTE = r"^/scouts/preview-creator$"
EDIT_PREVIEW_ROUTE = r"^/scouts/([A-Za-z0-9_-]+)/preview-creator$"
DEMO_ROUTE = r"^/creator-discovery$"
DEMO_PRESET = "diy-us"
# 演示场景：DIY、博主所在地美国、粉丝 1 万–10 万、近 30 天增长率至少 5%
DEMO_FILTERS = {
    "enabled": True, "platform": "youtube", "category": ["DIY"], "creator_location": ["US"],
    "followers_min": 10000, "followers_max": 100000,
    "growth_enabled": True, "growth_window_days": 30, "growth_min_rate_pct": 5.0,
}

TEXT_FIELDS = (
    ("category", "博主类别", "例如 DIY, electronics（逗号分隔，任一命中）"),
    ("creator_location", "博主所在地", "两位国家/地区代码，例如 US, CA"),
    ("audience_region", "受众主要地区", "两位国家/地区代码，例如 US"),
    ("creator_nationality", "国籍（仅本人披露且获准筛选）", "两位代码；数据源未授权时不可用"),
    ("creator_gender", "性别（仅本人披露且获准筛选）", "例如 female, male, nonbinary"),
)
GROUPS = (
    (None, "画像标签", ("category", "creator_location", "audience_region", "creator_nationality", "creator_gender")),
    (discovery.FOLLOWERS, "粉丝数区间", ()),
    (discovery.GROWTH, "粉丝增长（指定窗口）", ()),
    (discovery.ACTIVE, "活跃粉丝数", ()),
    (discovery.ALT, "活跃替代指标（来源只有互动率 / 观看 / 互动账号数时可选）", ()),
)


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


def _joined(values) -> str:
    if isinstance(values, (list, tuple)):
        return ", ".join(str(v) for v in values)
    return str(values or "")


def parse_filter_form(form: dict) -> dict | None:
    """把 cd_* 表单字段解析为筛选条件原始字典；表单未带该区块时返回 None（历史配置不受影响）。"""

    if "cd_fields_present" not in form:
        return None
    raw = discovery.default_filters()
    raw["enabled"] = _form_str(form, "cd_enabled") == "1"
    raw["platform"] = _form_str(form, "cd_platform").strip().lower()
    for key, _, _ in TEXT_FIELDS:
        raw[key] = _form_str(form, f"cd_{key}").strip()
    for key in ("followers_min", "followers_max", "growth_min_net", "growth_min_rate_pct", "active_min", "alt_min"):
        raw[key] = _form_str(form, f"cd_{key}").strip()
    raw["growth_window_days"] = _form_str(form, "cd_growth_window_days", "30").strip() or "30"
    raw["growth_enabled"] = _form_str(form, "cd_growth_enabled") == "1"
    raw["active_enabled"] = _form_str(form, "cd_active_enabled") == "1"
    raw["alt_enabled"] = _form_str(form, "cd_alt_enabled") == "1"
    raw["alt_metric"] = _form_str(form, "cd_alt_metric").strip()
    return raw


def source_permissions(source: dict | None) -> dict:
    """数据源登记的字段权限（未登记一律按未授权）。"""

    perms = dict((source or {}).get("config", {}).get("field_permissions") or {})
    return {f: perms.get(f) == discovery.GRANTED for f in discovery.PERMISSION_FIELDS}


def filters_summary(filters: dict | None) -> list[tuple[str, str]]:
    """筛选条件的可读摘要（只读配置页与版本差异用）。"""

    filters = filters or discovery.default_filters()
    if not filters.get("enabled"):
        return [("博主筛选条件", "未启用（沿用受众求购 / DIY 运营输入，不按画像筛选）")]
    parts = []
    if filters.get("platform"):
        parts.append(f"平台 {filters['platform']}")
    for key, label, _ in TEXT_FIELDS:
        if filters.get(key):
            parts.append(f"{label.split('（')[0]} {', '.join(filters[key])}")
    lo, hi = filters.get("followers_min"), filters.get("followers_max")
    if lo is not None or hi is not None:
        parts.append(f"粉丝 {lo if lo is not None else 0:,}–{hi if hi is not None else '不限'}")
    if filters.get("growth_enabled"):
        sub = [f"近 {filters['growth_window_days']} 天"]
        if filters.get("growth_min_net") is not None:
            sub.append(f"净增 ≥ {filters['growth_min_net']:,}")
        if filters.get("growth_min_rate_pct") is not None:
            sub.append(f"增长率 ≥ {filters['growth_min_rate_pct']}%")
        parts.append("".join(sub))
    if filters.get("active_enabled"):
        parts.append(f"活跃粉丝 ≥ {filters['active_min']:,}")
    if filters.get("alt_enabled"):
        parts.append(f"{discovery.ALT_METRIC_LABELS.get(filters['alt_metric'], filters['alt_metric'])} ≥ {filters['alt_min']}")
    return [("博主筛选条件", "；".join(parts) if parts else "已启用但未设置条件")]


# ---------------------------------------------------------------- 表单区块

# 新建数据源时的默认授权：画像与统计字段勾选；本人披露字段与受众性别分布默认不勾选，由运营按实际授权登记
DEFAULT_CHECKED = tuple(
    f for f in discovery.PERMISSION_FIELDS
    if f not in (discovery.NATIONALITY, discovery.GENDER, discovery.AUDIENCE_GENDER)
)


def render_source_permission_box(*, connector: str, form_values: dict | None, existing: dict | None) -> str:
    """数据源表单里的「博主发现导出」区块：登记平台与字段权限。非该连接器时不渲染，也不提交。"""

    views = _views()
    e = views.e
    if connector != cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
        return ""
    cfg = (existing or {}).get("config") or {}
    platform = _form_str(form_values or {}, "discovery_platform", cfg.get("platform") or "youtube").strip().lower()
    if form_values and "field_permissions" in form_values:
        checked = set(_form_list(form_values, "field_permissions"))
    elif existing:
        checked = {f for f, v in (cfg.get("field_permissions") or {}).items() if v == discovery.GRANTED}
    else:
        checked = set(DEFAULT_CHECKED)
    plat_opts = []
    for pid, plabel in (("youtube", "YouTube"), ("tiktok", "TikTok"), ("instagram", "Instagram")):
        sel = " selected" if pid == platform else ""
        plat_opts.append(f'<option value="{pid}"{sel}>{plabel}</option>')
    boxes = "".join(
        f'<label class="check-inline"><input type="checkbox" name="field_permissions" value="{f}"'
        f'{" checked" if f in checked else ""}> {e(discovery.FIELD_LABELS[f])} <span class="sub">({f})</span></label>'
        for f in discovery.PERMISSION_FIELDS
    )
    return (
        '<div class="sub-box" style="margin-top:16px" id="discovery-source-box">'
        '<h3>博主发现合规导出（连接器为博主发现时填写）</h3>'
        '<input type="hidden" name="discovery_fields_present" value="1">'
        '<div class="field"><label for="ds-platform">导出文件所属平台（须与文件内声明一致）</label>'
        f'<select id="ds-platform" name="discovery_platform">{"".join(plat_opts)}</select>'
        '<div class="hint">文件路径填上方「接口地址 / 项目内文件路径」；接入方式选 creator_export_file。</div></div>'
        '<div class="field"><label>允许用于筛选 / 列示的字段（未勾选 = 未授权：取值不用于命中、显示、保存或日志）</label>'
        f'<div class="check-group">{boxes}</div>'
        '<div class="hint">国籍与性别只在本人披露且获准筛选时勾选；受众性别分布只列示、不作筛选。</div></div>'
        "</div>"
    )


def _form_list(form: dict, key: str) -> list:
    raw = form.get(key) or []
    return list(raw) if isinstance(raw, (list, tuple)) else [str(raw)]


def render_filter_box(
    filters: dict,
    source: dict | None,
    *,
    preview_action: str,
    preview_result: dict | None = None,
    is_discovery_source: bool,
) -> str:
    views = _views()
    e = views.e
    perms = source_permissions(source)
    is_export = bool(source) and source.get("access_mode") == discovery.ACCESS_MODE
    box_disabled = "" if (is_export and is_discovery_source) else " disabled"
    platform = str(filters.get("platform") or "")

    def text_input(key: str, label: str, hint: str) -> str:
        allowed = perms[key]
        dis = " disabled" if (box_disabled or not allowed) else ""
        cls = "" if allowed else ' class="field-perm-denied"'
        hide_note = " hidden" if (allowed or bool(box_disabled)) else ""
        note = (
            f'<div class="hint cd-perm-note" data-cd-note="{key}"{hide_note}>'
            '数据源未授权该字段用于筛选：不可填写，也不会显示或保存其取值。</div>'
        )
        return (
            f'<div class="field"{cls}><label for="cd-{key}">{e(label)}</label>'
            f'<input id="cd-{key}" type="text" name="cd_{key}" value="{e(_joined(filters.get(key)))}" placeholder="{e(hint)}"{dis}>'
            f"{note}</div>"
        )

    def number_input(key: str, label: str, *, field_perm: str, extra_attrs: str = "", default: str = "") -> str:
        allowed = perms[field_perm]
        dis = " disabled" if (box_disabled or not allowed) else ""
        val = filters.get(key)
        val = default if val is None else val
        return (
            f'<div class="field"><label for="cd-{key}">{e(label)}</label>'
            f'<input id="cd-{key}" type="number" step="any" name="cd_{key}" value="{e(val)}"{extra_attrs}{dis}></div>'
        )

    rows = []
    plat_opts = ['<option value="">不限（跟随数据源登记的平台）</option>']
    for pid, plabel in (("youtube", "YouTube"), ("tiktok", "TikTok"), ("instagram", "Instagram")):
        sel = " selected" if pid == platform else ""
        plat_opts.append(f'<option value="{pid}"{sel}>{plabel}</option>')
    rows.append(
        '<div class="field"><label for="cd-platform">平台</label>'
        f'<select id="cd-platform" name="cd_platform"{box_disabled}>{"".join(plat_opts)}</select></div>'
    )
    for key, label, hint in TEXT_FIELDS:
        rows.append(text_input(key, label, hint))

    growth_rows = (
        '<label class="check-row field-full"><input type="checkbox" name="cd_growth_enabled" value="1"'
        f'{" checked" if filters.get("growth_enabled") else ""}{box_disabled or "" if perms[discovery.GROWTH] else " disabled"}>'
        '<span>启用粉丝净增 / 增长率条件</span></label>'
        + number_input("growth_window_days", "窗口天数（以导出观察日为锚，往前 N 天）", field_perm=discovery.GROWTH, extra_attrs=' min="1" max="3650"', default="30")
        + number_input("growth_min_net", "净增人数下限（可为负；来源直接报告的净增可单独筛）", field_perm=discovery.GROWTH)
        + number_input("growth_min_rate_pct", "增长率下限（% = 净增 ÷ 期初粉丝；期初为零或缺可比快照两端时为未知）", field_perm=discovery.GROWTH)
    )
    active_rows = (
        '<label class="check-row field-full"><input type="checkbox" name="cd_active_enabled" value="1"'
        f'{" checked" if filters.get("active_enabled") else ""}{box_disabled or "" if perms[discovery.ACTIVE] else " disabled"}>'
        '<span>启用活跃粉丝数条件（只认已去重、限已关注账号、有行为与窗口的统计）</span></label>'
        + number_input("active_min", "活跃粉丝数下限", field_perm=discovery.ACTIVE)
    )
    alt_opts = ['<option value="">请选择指标</option>']
    for mid in discovery.ALT_METRICS:
        sel = " selected" if mid == filters.get("alt_metric") else ""
        alt_opts.append(f'<option value="{mid}"{sel}>{e(discovery.ALT_METRIC_LABELS[mid])}（{mid}）</option>')
    alt_rows = (
        '<label class="check-row field-full"><input type="checkbox" name="cd_alt_enabled" value="1"'
        f'{" checked" if filters.get("alt_enabled") else ""}{box_disabled or "" if perms[discovery.ALT] else " disabled"}>'
        '<span>启用活跃替代指标条件（原指标口径，不代表活跃粉丝数）</span></label>'
        f'<div class="field"><label for="cd-alt-metric">替代指标</label><select id="cd-alt-metric" name="cd_alt_metric"'
        f'{"" if perms[discovery.ALT] and not box_disabled else " disabled"}>{"".join(alt_opts)}</select></div>'
        + number_input("alt_min", "替代指标下限（互动率填小数，如 0.03）", field_perm=discovery.ALT)
    )
    perm_legend = "".join(
        f'<li>{e(discovery.FIELD_LABELS[f])}：<em data-cd-status="{f}">{e(discovery.PERMISSION_LABELS[discovery.GRANTED if perms[f] else discovery.NOT_GRANTED])}</em></li>'
        for f in discovery.PERMISSION_FIELDS
    )
    hide_source_notice = " hidden" if (is_export and is_discovery_source) else ""
    html = (
        '<div class="sub-box" id="creator-discovery-box">'
        '<h3>按条件发现博主</h3>'
        '<input type="hidden" name="cd_fields_present" value="1">'
        f'<div class="notice notice-warn cd-source-note" data-cd-notice style="margin:0 0 12px"{hide_source_notice}>'
        '当前所选数据源不是「博主发现合规导出」。筛选条件只对这类数据源生效；受众求购 / DIY 运营输入不按画像筛选。</div>'
        + '<div class="form-grid">'
        '<div class="field field-full"><label class="check-row"><input type="checkbox" name="cd_enabled" value="1"'
        f'{" checked" if filters.get("enabled") else ""}{box_disabled}><span>启用博主筛选条件（关闭时导出内账号全部列出）</span></label></div>'
        + "".join(rows)
        + "</div>"
        f'<div class="field-label" style="margin-top:12px">粉丝数</div><div class="form-grid">'
        + number_input("followers_min", "粉丝下限（含）", field_perm=discovery.FOLLOWERS, extra_attrs=' min="0" step="1"')
        + number_input("followers_max", "粉丝上限（含）", field_perm=discovery.FOLLOWERS, extra_attrs=' min="0" step="1"')
        + "</div>"
        f'<div class="field-label" style="margin-top:12px">粉丝增长</div><div class="form-grid">{growth_rows}</div>'
        f'<div class="field-label" style="margin-top:12px">活跃粉丝</div><div class="form-grid">{active_rows}{alt_rows}</div>'
        '<details style="margin-top:12px"><summary class="sub">数据源登记的字段权限（未授权字段不可筛选、不显示、不保存）</summary>'
        f'<ul class="sub" style="margin:6px 0 0 18px">{perm_legend}</ul></details>'
        '<div class="form-actions" style="margin-top:14px">'
        f'<button type="submit" name="cd_preview" value="1" formaction="{e(preview_action)}" formnovalidate class="btn btn-ghost"{box_disabled}>预览命中账号（不保存、不入库）</button>'
        '<span class="sub">预览与正式运行使用同一筛选逻辑和同一评估时点（评估时点取上方「初筛规则」里的配置，留空为当前 UTC）。</span>'
        "</div>"
        + (render_preview_result(preview_result) if preview_result is not None else "")
        + "</div>"
    )
    return _tag_permission_fields(html)


_FIELD_BY_CONTROL = {
    "category": "category", "creator_location": "creator_location", "audience_region": "audience_region",
    "creator_nationality": "creator_nationality", "creator_gender": "creator_gender",
    "followers_min": "followers", "followers_max": "followers",
    "growth_enabled": "follower_growth", "growth_window_days": "follower_growth", "growth_min_net": "follower_growth",
    "growth_min_rate_pct": "follower_growth", "active_enabled": "active_followers", "active_min": "active_followers",
    "alt_enabled": "alt_metrics", "alt_metric": "alt_metrics", "alt_min": "alt_metrics",
}


def _tag_permission_fields(html: str) -> str:
    """给筛选区块里的每个控件标注 data-cd-field（对应的权限字段；空串表示只随来源类型启停）。

    页面脚本据此在切换数据源时同步控件的可用状态与权限提示，不改写已填写的值。
    """

    def tag(match: re.Match) -> str:
        chunk = match.group(0)
        name = re.search(r'name="cd_([a-z_]+)"', chunk).group(1)
        if name == "fields_present":
            return chunk
        return chunk[:-1] + f' data-cd-field="{_FIELD_BY_CONTROL.get(name, "")}">'

    return re.sub(r"<(?:input|select)\b[^>]*name=\"cd_[a-z_]+\"[^>]*>", tag, html)


def _outcome_badge(outcome: str) -> str:
    views = _views()
    kind = {discovery.HIT: "green", discovery.UNKNOWN: "amber", discovery.EXCLUDED: "grey"}.get(outcome, "grey")
    return views.badge(discovery.OUTCOME_LABELS.get(outcome, outcome), kind)


def render_preview_result(res: dict) -> str:
    views = _views()
    e = views.e
    auth = res.get("auth") or {}
    if not res.get("ok"):
        rate = res.get("rate_limit") or {}
        # 只显示授权 / 限流结论文本，不显示任何账号或字段取值
        reason = auth.get("reason") if auth else rate.get("reason")
        return (
            '<div class="notice notice-warn" id="creator-preview" style="margin-top:14px"><strong>预览已阻断，未评估任何账号。</strong>'
            f'{e(reason or "未知原因")}</div>'
        )
    preview = res["preview"]
    disc = preview["discovery"]
    counts = disc["counts"]
    access_rows = "".join(
        f'<tr><td>{e(discovery.FIELD_LABELS[f])}</td><td>{e(info["label"])}</td>'
        f'<td>{e(info["source"] or "—")}</td></tr>'
        for f, info in disc["field_access"].items()
    )
    account_rows = "".join(
        f'<tr><td class="mono">{e(acc["account_key"])}<br><span class="sub">{e(acc["handle"])}</span></td>'
        f'<td>{_outcome_badge(acc["outcome"])}</td>'
        f'<td>{e(discovery.audience_gender_text(acc.get("audience_gender")))}</td>'
        f'<td class="wrap">{e(acc["reason"] or "—")}</td>'
        f'<td class="wrap">{e("；".join(acc["gaps"]) or "—")}</td></tr>'
        for acc in disc["accounts"][:60]
    )
    anchor = disc.get("anchor_date") or "—"
    mode = "版本配置指定" if preview.get("evaluated_at_mode") == "configured" else "当前 UTC（运行时冻结）"
    return (
        '<section class="card" id="creator-preview" style="margin-top:14px">'
        '<div class="card-head"><h2>预览结果</h2>'
        f'<span class="sub">{views.data_class_badge(preview["data_class"])} · {e(preview["source_ref"])}</span></div>'
        f'<p class="sub">{e(preview["note"])}</p>'
        '<div class="form-grid">'
        f'<div class="field"><label>导出内账号</label><div>{disc["total"]} 条（去重后 {disc["unique_accounts"]}，重复 {disc["duplicates"]}）</div></div>'
        f'<div class="field"><label>命中 / 待核实 / 排除</label><div>{counts[discovery.HIT]} / {counts[discovery.UNKNOWN]} / {counts[discovery.EXCLUDED]}（待核实不计入命中）</div></div>'
        f'<div class="field"><label>评估时点</label><div class="mono">{e(disc["as_of"])}（{mode}）</div></div>'
        f'<div class="field"><label>增长窗口锚点</label><div>以导出观察日 {e(anchor)} 为准：近 N 天 = 观察日往前 N 天至观察日</div></div>'
        "</div>"
        '<p class="sub" style="margin:10px 0 4px"><strong>命中只是发现到的账号</strong>，不是需求商机，也不产生买家确认；'
        '受众求购 / DIY 候选仍走既有运营输入流程。预览不写库，正式运行按同一逻辑重新评估。</p>'
        '<table><thead><tr><th>账号（平台:账号ID）</th><th>结果</th><th>受众性别分布</th><th>理由</th><th>缺口（待核实）</th></tr></thead>'
        f"<tbody>{account_rows or '<tr><td colspan=5 class=sub>导出内没有账号</td></tr>'}</tbody></table>"
        '<details style="margin-top:12px"><summary class="sub">字段可用性（能力 × 数据源授权）</summary>'
        f'<table><thead><tr><th>字段</th><th>状态</th><th>字段口径出处</th></tr></thead><tbody>{access_rows}</tbody></table></details>'
        "</section>"
    )


# ---------------------------------------------------------------- 运行详情


def render_run_block(run: dict) -> str:
    views = _views()
    e = views.e
    summ = run.get("summary") or {}
    if summ.get("path_type") != "creator_discovery":
        return ""
    if summ.get("auth_blocked"):
        pairs = [
            ("授权状态", "已阻断（不列出账号、姓名或命中明细；归档原件保留在数据库中）"),
            ("阻断原因", e(summ.get("auth_block_reason") or "数据源用途或参与筛选的字段权限已撤回")),
            ("平台 / 评估时点", f'{e(summ.get("platform") or "—")} / {e(summ.get("evaluated_at") or "—")}'),
            ("输入核对", e((summ.get("input_verification") or {}).get("note") or "—")),
        ]
        return (
            '<section class="card" id="discovery-summary"><div class="card-head"><h2>按条件发现博主 · 授权阻断摘要</h2></div>'
            + views.kv_list(pairs)
            + "</section>"
        )
    pairs = [
        ("按条件发现博主", f'命中 {summ.get("passed", 0)} / 待核实 {summ.get("verify", 0)} / 排除 {summ.get("rejected", 0)}'),
        ("导出内账号", f'{summ.get("accounts_total", 0)} 条，去重后 {summ.get("unique_accounts", 0)}（平台 + 账号 ID），重复 {summ.get("duplicates", 0)}'),
        ("发现的独立账号", f'{summ.get("discovered_accounts", 0)}（仅命中；待核实与排除不计入）'),
        ("平台 / 评估时点", f'{e(summ.get("platform") or "—")} / {e(summ.get("evaluated_at") or "—")}'),
        ("增长窗口锚点", f'导出观察日 {e(summ.get("anchor_date") or "—")}'),
        ("导出来源", e((summ.get("export") or {}).get("source") or "—")),
        ("输入核对", e((summ.get("input_verification") or {}).get("note") or "—")),
    ]
    pairs += [(k, v) for k, v in filters_summary(summ.get("filters"))]
    return (
        '<section class="card" id="discovery-summary"><div class="card-head"><h2>按条件发现博主 · 本次结论</h2></div>'
        + views.kv_list(pairs)
        + f'<p class="sub">{e(summ.get("note") or "")}</p></section>'
    )


def render_item_block(run: dict, item: dict) -> str:
    views = _views()
    e = views.e
    # YouTube 公开查询的候选同样带 profile_only，但其 checks 用 state/detail；本区块只渲染导出发现的结果
    if not item.get("profile_only") or (run.get("summary") or {}).get("path_type") != "creator_discovery":
        return ""
    checks = item.get("checks") or []
    rows = "".join(
        f'<tr><td>{e(discovery.FIELD_LABELS.get(c["field"], c["field"]))}</td>'
        f'<td>{ {"pass": "满足", "fail": "不满足"}.get(c["status"], "未知") }</td>'
        f'<td class="wrap">{e(c["text"])}</td></tr>'
        for c in checks
    )
    return (
        '<section class="card" id="profile-checks"><div class="card-head"><h2>账号画像逐项核对</h2>'
        '<span class="sub">仅命中博主画像：不是需求商机，不进入收益评估与买家确认</span></div>'
        + views.kv_list([
            ("受众性别分布", e(discovery.audience_gender_text(item.get("audience_gender")))),
            ("缺口（待核实）", e("；".join(item.get("gaps") or []) or "—")),
        ])
        + (f'<table><thead><tr><th>条件</th><th>结果</th><th>依据</th></tr></thead><tbody>{rows}</tbody></table>'
           if rows else '<p class="sub">未启用筛选条件：仅列出导出内账号。</p>')
        + "</section>"
    )


# ---------------------------------------------------------------- 路由


def _render_editor(app, form: dict, scout, version, res, error: str = "") -> tuple:
    views = _views()
    html = views.render_scout_editor(
        app.workbench, scout=scout, version=version, path_type="creator", stage="source",
        form_values=form, notice="", error=error, discovery_preview=res,
    )
    return 200, "text/html; charset=utf-8", html.encode("utf-8")


def _post_preview(app, groups, query, form):
    wb = app.workbench
    views = _views()
    wb_mod = _wb_mod()
    scout = version = None
    try:
        if groups:
            scout = wb.get_scout(groups[0])
            base_id = _form_str(form, "base_version_id") or scout["latest_version_id"]
            version = next((v for v in scout["versions"] if v["version_id"] == base_id), None) or scout["latest_version"]
        base_cfg = version["config"] if version is not None else None
        parsed = views.parse_scout_form(form, existing_config=base_cfg)
        cfg = parsed["config"]
        source = wb.get_source(cfg["source"]["source_id"])
        if source["connector"] != cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
            raise wb_mod.WorkbenchError("按条件发现博主需要选择「博主发现合规导出」类数据源；当前数据源不按画像筛选。")
        res = wb.preview_creator_discovery(
            source["source_id"], cfg["screening"].get("creator_discovery"),
            purpose=cfg["source"].get("purpose"), evaluated_at=cfg["screening"].get("evaluated_at") or None,
        )
        return _render_editor(app, form, scout, version, res)
    except wb_mod.WorkbenchError as exc:
        return _render_editor(app, form, scout, version, None, error=str(exc))


def _get_demo(app, groups, query, form):
    views = _views()
    e = views.e
    wb = app.workbench
    replay_only = bool(getattr(wb, "replay_only", False))
    sources = [s for s in wb.list_sources() if s["connector"] == cfg_mod.CREATOR_DISCOVERY_CONNECTOR]
    cards = []
    for s in sources:
        bundled = s["endpoint_or_path"] == discovery.BUNDLED_SIMULATED_EXPORT
        perms = source_permissions(s)
        rows = "".join(
            f'<tr><td>{e(discovery.FIELD_LABELS[f])}</td><td>{e(discovery.PERMISSION_LABELS[discovery.GRANTED if perms[f] else discovery.NOT_GRANTED])}</td></tr>'
            for f in discovery.PERMISSION_FIELDS
        )
        cards.append(
            f'<div class="card"><div class="card-head"><h2>{e(s["name"])}</h2>'
            f'{views.policy_badge(s["usage_policy"])}<span class="sub">{e(s["endpoint_or_path"])}</span></div>'
            f'<p class="sub">{e(s["description"])}。{e(s["auth_note"])}'
            + ("" if bundled else " 非随库模拟源：演示页只显示登记信息，不打开该文件。") + '</p>'
            f'<table><thead><tr><th>字段</th><th>数据源登记的筛选权限</th></tr></thead><tbody>{rows}</tbody></table></div>'
        )
    # 演示页只读登记元数据：不打开任何数据源文件（运营 / 禁止 / 未获准的文件一概不碰）
    # 预填入口只指向随库的模拟导出源，且它必须处于允许状态
    demo_source = next(
        (s for s in sources if s["endpoint_or_path"] == discovery.BUNDLED_SIMULATED_EXPORT
         and s["usage_policy"] == "allowed" and s.get("status") == "ready"),
        None,
    )

    body = (
        '<div class="page-head"><div><div class="crumbs"><a href="/scouts">← 返回流程列表</a></div>'
        '<div class="title-row"><h1>路径 B · 按条件发现博主</h1></div></div></div>'
        '<div class="notice notice-warn"><strong>生产接入受阻（待授权）。</strong>本机三个工作台库均未配置 YouTube / TikTok / Instagram '
        '数据源，也没有平台授权导出文件或接口凭据。以下为<strong>模拟回放验收</strong>：账号、指标与授权记录均为验收夹具构造，'
        '不代表任何真实平台导出，不能作为生产结果。真实联验所需的许可与字段权限见 WEB-PLAN.md「路径 B 按条件发现博主」交付记录。</div>'
        + (f'<div class="notice notice-warn">当前服务以 --replay 显式启动：data_class=operational 的导出会在任何持久化之前被拒绝，'
           f'只回放 simulated 样本。</div>' if replay_only else "")
        + "".join(cards or ['<div class="notice notice-warn">尚未登记「博主发现合规导出」数据源。</div>'])
        + '<section class="card"><div class="card-head"><h2>演示场景</h2><span class="sub">DIY · 博主所在地美国 · 粉丝 1 万–10 万 · 近 30 天增长率至少 5%</span></div>'
        '<p>打开新建页（已预填条件与评估时点），点击「预览命中账号」，保存后重开、运行、修改阈值再保存为新版本并对比。</p>'
        + (f'<p><a class="btn btn-primary" href="/scouts/new?path_type=creator&source_id={e(demo_source["source_id"])}&preset={DEMO_PRESET}">打开预填的新建页</a> '
           if demo_source else '<p class="sub">随库模拟导出源不可用（缺失或已被停用），暂无预填入口。</p> ')
        + '<a class="btn btn-ghost" href="/sources">管理数据源与字段权限</a></p>'
        '<p class="sub">增长窗口以导出观察日为锚；期初粉丝为零或缺可比快照两端时增长率未知；净增为负表示掉粉。'
        '仅命中画像的账号只算「发现的账号」，不计入需求商机与买家确认。</p></section>'
    )
    return 200, "text/html; charset=utf-8", views.render_page("路径 B · 按条件发现博主", body, active_tab="creator-discovery").encode("utf-8")


def _mount(app) -> None:
    app.add_route("POST", NEW_PREVIEW_ROUTE, lambda a, g, q, f: _post_preview(a, g, q, f))
    app.add_route("POST", EDIT_PREVIEW_ROUTE, _post_preview)
    app.add_route("GET", DEMO_ROUTE, lambda a, g, q, f: _get_demo(a, g, q, f))
    app.add_nav_tab("creator-discovery", "路径 B · 发现博主", "/creator-discovery")


def register() -> None:
    from . import web

    web.register_web_extension(_mount)
