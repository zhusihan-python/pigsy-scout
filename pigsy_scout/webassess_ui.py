"""W3 收益评估 HTML 组件与正常路由适配器（独立模块，不修改 web.py、webviews.py 或 app.css）。

提供：
1. AssessmentRouter：面向主线 web.py 的即插即用路由适配器，正常入口只接收 run_id 与 item_key，
   经 WorkbenchResolver 在服务端读取冻结证据与归属，拒绝伪造归属。
2. render_item_detail_slot(run_id, item_key, ...)：直接对接 webviews.render_run_item_detail(..., assess_html=...)，
   从条目页内嵌发起保存基准与新建试算，提交后安全回跳条目详情页。
3. 明确呈现兼容模型选择、不兼容原因、改选理由、canonical opportunity_key 与来源/假设双性质。
4. ASSESS_CSS：独立样式表（GET /static/webassess.css），不改动 app.css。

写 f-string 的约定：外层双引号，表达式内只用单引号，不嵌套 f-string，兼容 Python 3.11。
"""

from __future__ import annotations

from html import escape
import json
import re
from urllib.parse import parse_qs, quote, unquote

from . import creator as creator_mod
from . import ranking
from . import webassess
from .webassess import (
    AssessError,
    AssessForbidden,
    AssessNotFound,
    AssessmentStore,
    CREATOR_FIELD_META,
    CREATOR_MODEL_ID,
    PROCUREMENT_FIELD_META,
    PROCUREMENT_MODEL_ID,
    RESTOCK_FIELD_META,
    ResolvedRunItem,
)

ASSESS_CSS = """
.assess-grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 18px; }
.assess-form-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px 16px; }
.assess-field { display: flex; flex-direction: column; gap: 4px; }
.assess-field label { font-size: 13px; color: var(--muted); font-weight: 600; }
.assess-field input, .assess-field select, .assess-field textarea {
  width: 100%; padding: 8px 10px; border: 1px solid var(--line); border-radius: 8px;
  font: inherit; background: #fff; color: var(--ink);
}
.assess-field-wide { grid-column: 1 / -1; }
.assess-actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 16px; }
.assess-btn {
  display: inline-block; padding: 9px 16px; border: 1px solid var(--green); border-radius: 8px;
  background: var(--green); color: #fff; font: inherit; font-weight: 600; cursor: pointer;
}
.assess-btn-secondary { background: #fff; color: var(--green); }
.assess-delta-neg { color: var(--red); font-weight: 600; }
.assess-delta-pos { color: var(--green-text); font-weight: 600; }
.assess-split { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
.assess-box { border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; background: #fafcfb; }
.assess-check { display: flex; align-items: center; gap: 8px; font-weight: 600; }
.assess-check input { width: auto; }
.assess-compat-list { margin: 8px 0 0; padding-left: 18px; }
.assess-compat-list li { margin: 4px 0; }
@media (max-width: 1000px) {
  .assess-grid-4, .assess-form-grid, .assess-split { grid-template-columns: 1fr; }
}
""".strip()

ROUTE_RUN_ASSESS = re.compile(r"^/runs/([^/]+)/items/(.+)/assess(?:/(baseline|scenario))?$")
ROUTE_ASSESSMENT_VIEW = re.compile(r"^/assessments/(asm_[a-z0-9]+)$")
ROUTE_ASSESSMENT_REF = re.compile(r"^/assessments/(asm_[a-z0-9]+)/snapshot-ref\.json$")
STATIC_CSS_PATH = "/static/webassess.css"

GATE_BADGE = {
    "pass": ("通过", "green"),
    "verify": ("待核实", "amber"),
    "reject": ("淘汰", "red"),
    "blocked": ("已阻断", "red"),
    "scope_mismatch": ("范围不符", "amber"),
    "unknown_ocid": ("无入池证据", "amber"),
}

BASIS_BADGE = {
    "reported": ("实报", "green"),
    "historical": ("历史", "blue"),
    "tentative": ("暂定", "amber"),
}

STAGE_BADGE = {
    "inquiry": ("进入询价", "green"),
    "demo": ("Demo 待验证分支", "amber"),
    "no_demand": ("无需求证据", "amber"),
    "verify": ("授权待核实", "amber"),
    "blocked": ("授权禁止 · 停止", "red"),
}

CONFIRM_BADGE = {
    "confirmed": "green",
    "rfq_observed": "blue",
    "tentative_only": "amber",
    "spec_only": "amber",
    "unconfirmed": "grey",
    "not_requested": "red",
}

CONFIDENCE_BADGE = {
    "high": "green",
    "medium": "blue",
    "low": "amber",
}

CONCLUSION_BADGE = {
    "estimable": "green",
    "estimable_loss": "red",
    "pending_inputs": "amber",
    "infeasible": "amber",
    "roi_undefined": "amber",
    "coarse_failed": "grey",
    "gate_verify": "amber",
    "gate_rejected": "red",
    "gate_blocked": "red",
    "no_demand": "amber",
    "unsupported_source": "grey",
}

SOURCE_DC_BADGE = {
    "real": "green",
    "operational": "green",
    "replay": "blue",
    "simulated": "amber",
}


def e(value) -> str:
    return escape("" if value is None else str(value), quote=True)


def badge(text, kind: str = "grey") -> str:
    return f'<span class="badge badge-{kind}">{e(text)}</span>'


def short_sha(sha) -> str:
    return f"{sha[:12]}…" if isinstance(sha, str) and len(sha) > 12 else (sha or "—")


def fmt_when(text) -> str:
    return e((text or "—").replace("T", " "))


def fmt_money(value, currency: str) -> str:
    if value is None:
        return "—"
    num = float(value)
    if num < 0:
        return f"−{currency} {abs(num):,.2f}"
    return f"{currency} {num:,.2f}"


def fmt_signed_money(value, currency: str) -> str:
    if value is None:
        return "—"
    num = float(value)
    if num < 0:
        return f"−{currency} {abs(num):,.2f}"
    if num > 0:
        return f"+{currency} {num:,.2f}"
    return f"{currency} 0.00"


def fmt_num(value) -> str:
    if value is None:
        return "未知（待补）"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value)


def fmt_roi(value) -> str:
    if value is None:
        return "无定义"
    num = float(value)
    pct = f"{abs(num) * 100:.2f}%"
    if num < 0:
        return f"−{abs(num):.4f}（−{pct}）"
    return f"{num:.4f}（{pct}）"


def fmt_input_val(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def run_item_detail_url(run_id: str, item_key: str) -> str:
    return f"/runs/{quote(run_id, safe='')}/items/{quote(item_key, safe='')}"


def run_item_assess_url(run_id: str, item_key: str) -> str:
    return f"{run_item_detail_url(run_id, item_key)}/assess"


def _kv(pairs) -> str:
    return '<dl class="kv">' + "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in pairs) + "</dl>"


def _render_compatible_models_box(compatible: list[dict] | None, *, default_model_id: str = "", current_model_id: str = "", change_reason: str | None = None) -> str:
    if not compatible:
        return ""
    items = []
    for item in compatible:
        ckind = "green" if item["compatible"] else "grey"
        ctext = "兼容" if item["compatible"] else "不兼容"
        cur_mark = f" {badge('当前使用', 'blue')}" if item["model_id"] == current_model_id else ""
        def_mark = f" {badge('Scout 默认', 'grey')}" if item["model_id"] == default_model_id else ""
        items.append(
            f'<li data-compat-model="{e(item["model_id"])}" data-compatible="{"1" if item["compatible"] else "0"}">'
            f"<code>{e(item['model_id'])}</code>（{e(item['label'])}）{badge(ctext, ckind)}{def_mark}{cur_mark} — "
            f'<span class="sub">{e(item["reason"])}</span></li>'
        )
    reason_line = ""
    if current_model_id and default_model_id and current_model_id != default_model_id:
        reason_line = (
            f'<div class="notice notice-ok" style="margin-top:8px" data-model-change-reason="1">'
            f"<strong>已改选兼容模型：</strong><code>{e(default_model_id)}</code> → <code>{e(current_model_id)}</code>"
            f" · 改选理由：{e(change_reason or '未记录')}</div>"
        )
    return (
        '<div class="assess-box" style="margin-top:12px" data-block="compatible-models">'
        "<h3>收益模型兼容性与改选说明</h3>"
        f'<ul class="assess-compat-list">{"".join(items)}</ul>{reason_line}</div>'
    )


def _render_model_selector_fields(
    compatible: list[dict] | None,
    *,
    current_model_id: str,
    default_model_id: str,
    current_reason: str,
    form_values: dict | None = None,
) -> list[str]:
    if not compatible:
        return []
    fv = form_values or {}
    selected = fv.get("model_id", current_model_id)
    reason_val = fv.get("model_change_reason", current_reason)
    opts = []
    for item in compatible:
        mid = item["model_id"]
        if item["compatible"]:
            sel = " selected" if selected == mid else ""
            opts.append(f'<option value="{e(mid)}"{sel}>{e(item["label"])} ({e(mid)}) · 兼容</option>')
        else:
            opts.append(f'<option value="{e(mid)}" disabled>{e(item["label"])} ({e(mid)}) · 不兼容（{e(item["reason"])}）</option>')
    return [
        '<div class="assess-field">'
        '<label for="f-model_id">收益模型选择（仅可选兼容模型；默认 '
        f"{e(default_model_id)}）</label>"
        f'<select id="f-model_id" name="model_id">{"".join(opts)}</select></div>',
        '<div class="assess-field">'
        '<label for="f-model_change_reason">改选模型理由（改选非 Scout 默认模型时必填）</label>'
        f'<input id="f-model_change_reason" name="model_change_reason" type="text" '
        f'value="{e(reason_val)}" placeholder="仅在改选兼容模型时填写原因"></div>',
    ]


def render_unsupported_source_card(resolved: ResolvedRunItem) -> str:
    """论坛帖子等非采购/非博主来源的诚实展示卡：不套用采购模型，列明兼容模型检查结果。"""

    connector = resolved.run_meta.get("connector") or ""
    compat = webassess.compatible_models(None, source_connector=connector)
    compat_box = _render_compatible_models_box(compat)
    return (
        '<section class="assess-section" data-opportunity-key="'
        + e(resolved.opportunity_key)
        + '" data-unsupported-source="1">'
        '<div class="card" id="assessment-unsupported">'
        '<div class="card-head"><h2>收益评估 · 暂不适用现有模型</h2>'
        f'<div class="chips">{badge("不套用采购供货模型", "amber")}'
        f'{badge(f"连接器：{connector}", "grey")}</div></div>'
        f'<div class="notice notice-warn">{e(resolved.unsupported_reason)}</div>'
        + _kv(
            [
                ("规范商机标识（W3/W4 一致）", f'<span class="mono">{e(resolved.opportunity_key)}</span>'),
                ("运行 / 条目引用", f'<span class="mono">{e(resolved.run_id)}</span> / <span class="mono">{e(resolved.item_key)}</span>'),
                ("最终筛选结论", e(resolved.item_meta.get("final_outcome") or "—")),
            ]
        )
        + compat_box
        + "</div></section>"
    )


def render_summary_card(assessment: dict, compatible: list[dict] | None = None) -> str:
    """收益评估摘要：交易三问、规范商机键、来源/假设双标签、模型兼容与改选理由、门禁、粗排、确认与可信度分栏。"""

    res = assessment["result"]
    trade = res["trade_summary"]
    gate = res["gate"]
    gate_text, gate_kind = GATE_BADGE.get(gate["status"], (gate["status"], "grey"))
    concl_kind = CONCLUSION_BADGE.get(assessment["conclusion"], "grey")
    src_dc = assessment.get("source_data_class") or res.get("source_data_class") or assessment["data_class"]
    src_dc_label = assessment.get("source_data_class_label") or res.get("source_data_class_label") or src_dc
    src_kind = SOURCE_DC_BADGE.get(src_dc, "grey")
    assump_kind = "green" if assessment["data_class"] == "operational" else "amber"
    scen_kind = "blue" if assessment["scenario_kind"] == "baseline" else "purple"
    is_preview = not assessment.get("assessment_id")
    integrity = (
        badge("只读预览（未保存）", "grey")
        if is_preview
        else (badge("快照指纹一致", "green") if assessment.get("integrity_ok", True) else badge("快照指纹不一致", "red"))
    )

    chips = "".join(
        [
            badge(assessment["conclusion_label"], concl_kind),
            badge(assessment["scenario_kind_label"], scen_kind),
            badge(f"来源性质：{src_dc_label}", src_kind),
            badge(f"估算假设：{assessment['data_class_label']}", assump_kind),
            badge(f"模型：{assessment['model_id']}", "blue"),
            badge(f"Scout 版本：{assessment['scout_version']}", "grey"),
            integrity,
        ]
    )

    model_switch_html = f"使用 Scout 默认模型 <code>{e(assessment['default_model_id'])}</code>"
    if assessment["model_id"] != assessment["default_model_id"]:
        reason_text = e(assessment.get("model_change_reason") or "未记录")
        model_switch_html = (
            f"{badge('已改选兼容模型', 'purple')} 默认 <code>{e(assessment['default_model_id'])}</code>"
            f" → 当前 <code>{e(assessment['model_id'])}</code>；原因：{reason_text}"
        )

    parent_html = "—"
    if assessment.get("parent_assessment_id"):
        parent_html = f'<span class="mono">{e(assessment["parent_assessment_id"])}</span>（试算衍生，原估算保持不变）'

    confirm = res["buyer_confirmation"]
    confirm_kind = CONFIRM_BADGE.get(confirm.get("status", "unconfirmed"), "grey")
    conf_val = res.get("confidence")
    conf_kind = CONFIDENCE_BADGE.get(conf_val, "grey")

    split_html = (
        '<div class="assess-split" data-assess-split="confirmation-vs-confidence">'
        '<div class="assess-box" data-block="buyer-confirmation">'
        f"<h3>买家确认状态 {badge(confirm.get('status', 'unconfirmed'), confirm_kind)}</h3>"
        f'<div class="wrap">{e(confirm.get("label"))}</div>'
        f'<div class="sub wrap">原始出处（只读）：{e(confirm.get("source") or "—")}</div>'
        "</div>"
        '<div class="assess-box" data-block="assessment-confidence">'
        f"<h3>收益可信度 {badge(conf_val or '未建模', conf_kind)}</h3>"
        f'<div class="wrap">{e(res.get("confidence_label"))}</div>'
        '<div class="sub">可信度仅反映关键输入中「暂定」项数量，与买家是否确认需求相互独立。</div>'
        "</div></div>"
    )

    degraded_banner = ""
    if res.get("evidence_degraded"):
        degraded_banner = (
            '<div class="notice notice-warn" data-evidence-degraded="1">'
            f"<strong>原文降级提示：</strong>有 {res.get('degraded_evidence_count', 1)} 条冻结证据缺少原文或 sha256 校验未通过（verified=False），"
            "已按安全降级口径处理，不凭缺失原文强行通过门禁。</div>"
        )

    unverified_inputs_banner = ""
    if res.get("unverified_inputs_note"):
        unverified_inputs_banner = (
            '<div class="notice notice-warn" data-unverified-inputs="1">'
            f"<strong>经济样本指纹提示：</strong>{e(res['unverified_inputs_note'])}</div>"
        )

    coarse = res.get("coarse")
    if coarse:
        coarse_label = "通过" if res["coarse_pass"] else "未通过"
        coarse_kind = "green" if res["coarse_pass"] else "amber"
        dim_names = {
            "demand_intensity": "需求强度",
            "payer_identifiability": "付款方可识别性",
            "supply_fit": "国内供给适配",
            "verify_cost": "核实成本",
        }
        dim_rows = []
        for dim in ranking.DIMENSIONS:
            score = coarse["scores"][dim]
            weight = res["weights"][dim]
            reason_txt = "；".join(coarse["reasons"][dim])
            dim_rows.append(
                f"<tr><td>{e(dim_names[dim])}</td><td class=\"num\">{score:.2f}</td>"
                f"<td class=\"num\">{weight:g}</td><td class=\"wrap\">{e(reason_txt)}</td></tr>"
            )
        coarse_html = (
            '<details><summary>'
            f"粗排四维加权分：{coarse['weighted']:.4f}（阈值 {res['coarse_pass_min']:g}）"
            f" {badge(coarse_label, coarse_kind)}</summary>"
            '<table><thead><tr><th>维度</th><th class="num">得分</th><th class="num">权重</th><th>理由与缺口</th></tr></thead>'
            f"<tbody>{''.join(dim_rows)}</tbody></table></details>"
        )
    else:
        coarse_html = '<div class="sub">无可用入池证据，未计算粗排分数。</div>'

    compat_html = _render_compatible_models_box(
        compatible,
        default_model_id=assessment["default_model_id"],
        current_model_id=assessment["model_id"],
        change_reason=assessment.get("model_change_reason"),
    )

    stage_banner = ""
    if res.get("stage"):
        st_text, st_kind = STAGE_BADGE.get(res["stage"], (res["stage"], "grey"))
        notice_cls = "notice-bad" if st_kind == "red" else ("notice-ok" if st_kind == "green" else "notice-warn")
        stage_banner = (
            f'<div class="notice {notice_cls}" data-creator-stage="{e(res["stage"])}">'
            f"<strong>验证分支：{badge(st_text, st_kind)}</strong> "
            f'<span class="wrap">{e(res.get("next_step"))}</span></div>'
        )

    id_html = (
        "尚未保存（点击下方按钮保存基准估算后生成不可变引用）"
        if is_preview
        else f'<span class="mono">{e(assessment["assessment_id"])}</span> · sha256 <span class="mono">{e(short_sha(assessment["snapshot_sha256"]))}</span>'
    )
    seq_label = "预览" if is_preview else f"#{assessment['scenario_seq']}"
    run_ref = (
        f'<span class="mono">{e(assessment.get("run_id") or "—")}</span> / <span class="mono">{e(assessment.get("item_key") or "—")}</span>'
    )

    return (
        '<div class="card" id="assessment-summary">'
        f'<div class="card-head"><h2>收益评估 · {seq_label} {e(assessment["scenario_name"])}</h2>'
        f'<div class="chips">{chips}</div></div>'
        f"{stage_banner}{degraded_banner}{unverified_inputs_banner}"
        + _kv(
            [
                ("谁付款", e(trade["payer"])),
                ("我们交付什么", e(trade["deliverable"])),
                ("按哪一批测算", e(trade["batch_scope"])),
                ("规范商机标识（W3/W4/W5 共用）", f'<span class="mono">{e(assessment["opportunity_key"])}</span>'),
                ("来源运行 / 条目引用", run_ref),
                ("币种与周期", f"{e(assessment['currency'])} · {e(assessment['period'])}"),
                ("评估时点（UTC）", f'<span class="mono">{fmt_when(assessment["evaluated_at"])}</span>'),
                ("保存时点（UTC）", f'<span class="mono">{fmt_when(assessment.get("created_at"))}</span>'),
                ("评估标识（W5 可引用）", id_html),
                ("父估算引用", parent_html),
                ("模型选择", model_switch_html),
                ("门禁与最终筛选", f"{badge(gate_text, gate_kind)} <span class=\"wrap\">{e(gate['reason'])}</span>"),
            ]
        )
        + split_html
        + compat_html
        + coarse_html
        + "</div>"
    )


def render_metrics_cards(assessment: dict) -> str:
    """并列展示净收益区间、峰值现金与回款假设、工时、ROI、数量/余量；缺项或未建模时真实展示待补项。"""

    res = assessment["result"]
    currency = assessment["currency"]
    model = res.get("model")
    missing = res.get("missing_items") or []

    blocks = []

    if model and model.get("status") == "modelled":
        low = model["scenario_low"]
        mid = model["scenario_mid"]
        high = model["scenario_high"]
        qty = model["quantity"]
        is_creator = assessment["model_id"] == CREATOR_MODEL_ID

        if mid["net"] < 0:
            blocks.append(
                '<div class="notice notice-bad" data-loss-warning="1">'
                f"<strong>亏损提示：</strong>基准净收益中位为 <strong>{e(fmt_money(mid['net'], currency))}</strong>"
                f"（区间 {e(fmt_money(low['net'], currency))} 至 {e(fmt_money(high['net'], currency))}），"
                "仍按同口径展示，推进前须调整价格、MOQ 或成本方案。</div>"
            )

        leftover = qty.get("leftover_not_counted", 0)
        if is_creator:
            qty_note = (
                f"博主首批 {qty['creator_quantity']:g} / MOQ {qty['supplier_moq']:g} / "
                f"生产 {qty['production_quantity']:g} / 交付 {qty['delivered']:g} / "
                f"未售余量 {leftover:g}（不计收入）"
            )
            pay = model["collection_assumption"]
            cash_note = (
                f"回款假设：交付后 {pay['collection_days_after_delivery']} 天（{e(pay['terms'])}）；"
                "峰值现金假设全部现金成本先于回款支付"
            )
        else:
            qty_note = (
                f"买家量 {qty['buyer_quantity']:g} / MOQ {qty['supplier_moq']:g} / "
                f"采购量 {qty['purchase_quantity']:g} / 可售 {qty['sellable']:g} / "
                f"未售余量 {leftover:g}（不计收入）"
            )
            cash_note = e(model["roi_denominator"])

        roi_empty = " is-empty" if mid["roi"] is None else ""
        net_range = f"{fmt_money(low['net'], currency)} ～ {fmt_money(high['net'], currency)}"
        cards_html = (
            '<div class="assess-grid-4" data-assess-metrics="primary">'
            '<div class="rate-card" data-metric="net">'
            '<div class="label">基准净收益（中位）</div>'
            f'<div class="value">{e(fmt_money(mid["net"], currency))}</div>'
            f'<div class="note">区间：{e(net_range)}<br>{e(qty_note)}</div></div>'
            '<div class="rate-card" data-metric="peak_cash">'
            '<div class="label">峰值资金占用</div>'
            f'<div class="value">{e(fmt_money(mid["peak_cash"], currency))}</div>'
            f'<div class="note">{cash_note}</div></div>'
            '<div class="rate-card" data-metric="labor">'
            '<div class="label">人工投入</div>'
            f'<div class="value">{model["labor_hours"]:g} 小时</div>'
            f'<div class="note">时薪 {e(fmt_money(model["labor_hourly_rate"], currency))} · 人工成本 {e(fmt_money(model["labor_cost"], currency))}</div></div>'
            '<div class="rate-card" data-metric="roi">'
            '<div class="label">ROI（净收益 ÷ 峰值现金）</div>'
            f'<div class="value{roi_empty}">{e(fmt_roi(mid["roi"]))}</div>'
            f'<div class="note">收入 {e(fmt_money(mid["revenue"], currency))} · 总成本 {e(fmt_money(mid["total_cost"], currency))}</div></div>'
            "</div>"
        )
        blocks.append(cards_html)

        if is_creator:
            blocks.append(_render_creator_restock_card(model, currency))
    else:
        reason = res.get("next_step") or assessment["conclusion_label"]
        if model and model.get("status") == "infeasible":
            reason = model["reason"]
        elif model and model.get("status") == "pending_inputs":
            reason = model["note"]
        blocks.append(
            '<div class="notice notice-warn" data-assess-unmodelled="1">'
            f"<strong>结论：{e(assessment['conclusion_label'])}</strong> — "
            f'<span class="wrap">{e(reason)}</span>（不填虚构利润或默认 0）</div>'
        )

    if missing:
        rows = "".join(
            f"<tr><td class=\"mono\">{e(item['key'])}</td><td>{e(item['label'])}</td>"
            f'<td class="wrap">{e(item["next_action"])}</td></tr>'
            for item in missing
        )
        blocks.append(
            '<div class="card" id="assessment-missing" data-missing-count="'
            f'{len(missing)}"><div class="card-head"><h2>缺失关键字段与下一步核实动作</h2>'
            f'{badge(f"待补 {len(missing)} 项", "amber")}</div>'
            '<table><thead><tr><th>字段键</th><th>缺失项</th><th>建议核实动作</th></tr></thead>'
            f"<tbody>{rows}</tbody></table></div>"
        )

    return "".join(blocks)


def _render_creator_restock_card(model: dict, currency: str) -> str:
    restock = model.get("restock") or {"status": "off", "note": "补货未启用：只评估首批"}
    status = restock.get("status", "off")
    head = (
        '<div class="card" id="creator-restock" data-restock-status="'
        f'{e(status)}"><div class="card-head"><h2>补货情景（独立于首批）</h2>'
        '<span class="sub">一次性设计、打样成本只在首批计一次，绝不重复计入补货；补货不参与排序</span></div>'
    )
    if status == "off":
        return head + f'<p class="sub">{e(restock.get("note", "补货未启用：只评估首批"))}</p></div>'
    if status == "pending_inputs":
        miss = "、".join(restock.get("missing") or [])
        return (
            head
            + '<div class="notice notice-warn"><strong>补货待补：</strong>'
            + f"缺失 {e(miss)}；{e(restock.get('note'))}</div></div>"
        )
    if status == "infeasible":
        return head + f'<div class="notice notice-warn"><strong>补货不可行：</strong>{e(restock.get("reason"))}</div></div>'

    with_r = model.get("with_restock")
    merged_html = ""
    if with_r:
        rmid = with_r["scenario_mid"]
        rlow = with_r["scenario_low"]
        rhigh = with_r["scenario_high"]
        merged_html = (
            '<div class="notice notice-ok" style="margin-top:12px" data-with-restock="1">'
            f"<strong>首批 + 补货合并参考（不参与排序）：</strong>"
            f"合并净收益中位 <strong>{e(fmt_money(rmid['net'], currency))}</strong>"
            f"（区间 {e(fmt_money(rlow['net'], currency))} ～ {e(fmt_money(rhigh['net'], currency))}），"
            f"合并峰值现金 <strong>{e(fmt_money(rmid['peak_cash'], currency))}</strong>，"
            f"合并 ROI <strong>{e(fmt_roi(rmid['roi']))}</strong>。"
            f'<br><span class="sub">{e(with_r["peak_cash_basis"])}</span></div>'
        )
    return (
        head
        + _kv(
            [
                ("补货数量", f"{restock['quantity']:g}"),
                ("补货收入", e(fmt_money(restock["revenue"], currency))),
                ("补货总成本", e(fmt_money(restock["total_cost"], currency))),
                ("补货净收益", f"<strong>{e(fmt_money(restock['net'], currency))}</strong>"),
                ("补货 ROI", e(fmt_roi(restock["roi"]))),
                ("补货成本明细", f"生产 {e(fmt_money(restock['production_cost'], currency))} + 履约 {e(fmt_money(restock['fulfillment_cost'], currency))} + 税费 {e(fmt_money(restock['tax'], currency))} + 跟单人工 {e(fmt_money(restock['labor_cost'], currency))}（{restock['ops_labor_hours']:g} 小时）"),
                ("一次性成本", badge("不重复计入设计/打样", "green")),
                ("补货依据", f"{badge(restock['basis_label'], BASIS_BADGE.get(restock['basis'], ('暂定', 'amber'))[1])} {e(restock['source'])}"),
            ]
        )
        + merged_html
        + "</div>"
    )


def render_inputs_table(assessment: dict) -> str:
    rows_data = assessment["result"].get("input_rows") or []
    rows = []
    for item in rows_data:
        b_text, b_kind = BASIS_BADGE.get(item["basis"], (item["basis_label"], "grey"))
        if item["missing"]:
            val_html = badge("未知（待补）", "amber")
        elif item["value"] is None:
            val_html = '<span class="sub">留空（自动/回退点估计）</span>'
        elif item.get("currency"):
            val_html = e(fmt_money(item["value"], item["currency"]))
        else:
            val_html = e(fmt_num(item["value"]))
        rows.append(
            f'<tr data-input-key="{e(item["key"])}">'
            f"<td>{e(item['label'])}<br><span class=\"mono\">{e(item['key'])}</span></td>"
            f"<td class=\"num\">{val_html}</td>"
            f"<td>{badge(b_text, b_kind)}</td>"
            f'<td class="wrap">{e(item["source"])}</td></tr>'
        )
    return (
        '<div class="card" id="assessment-inputs">'
        '<div class="card-head"><h2>输入假设与数据依据</h2>'
        '<span class="sub">区分实报、历史与暂定假设；缺失项保留为未知；原始 RFQ 数量只读留痕</span></div>'
        '<table><thead><tr><th>输入项</th><th class="num">数值</th><th>口径</th><th>出处 / 依据</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def render_comparison_card(comparison: dict) -> str:
    base = comparison["base"]
    target = comparison["target"]
    currency = comparison["currency"]
    rows = []
    for m in comparison["metrics"]:
        if m["key"] == "roi":
            b_txt, t_txt = fmt_roi(m["base"]), fmt_roi(m["target"])
            d_txt = "—" if m["delta"] is None else f"{m['delta']:+.4f}"
        elif m["is_money"]:
            b_txt = fmt_money(m["base"], currency)
            t_txt = fmt_money(m["target"], currency)
            d_txt = fmt_signed_money(m["delta"], currency)
        else:
            b_txt = fmt_num(m["base"]) if m["base"] is not None else "—"
            t_txt = fmt_num(m["target"]) if m["target"] is not None else "—"
            d_txt = "—" if m["delta"] is None else f"{m['delta']:+g}"

        d_cls = ""
        if m["delta"] is not None:
            if m["key"] in ("net_mid", "net_low", "net_high", "roi", "restock_net", "with_restock_net"):
                d_cls = "assess-delta-neg" if m["delta"] < 0 else ("assess-delta-pos" if m["delta"] > 0 else "")
            elif m["key"] in ("leftover", "peak_cash", "with_restock_peak"):
                d_cls = "assess-delta-neg" if m["delta"] > 0 else ("assess-delta-pos" if m["delta"] < 0 else "")
        rows.append(
            f'<tr data-compare-metric="{e(m["key"])}">'
            f"<td>{e(m['label'])}</td>"
            f'<td class="num">{e(b_txt)}</td>'
            f'<td class="num">{e(t_txt)}</td>'
            f'<td class="num {d_cls}">{e(d_txt)}</td></tr>'
        )

    diff_rows = []
    for d in comparison["param_diffs"]:
        diff_rows.append(
            f"<tr><td>{e(d['label'])} <span class=\"mono\">({e(d['key'])})</span></td>"
            f"<td class=\"num\">{e(fmt_num(d['base_value']))}</td>"
            f"<td class=\"num\">{e(fmt_num(d['target_value']))}</td>"
            f'<td class="wrap">{e(d.get("target_source") or "—")}</td></tr>'
        )
    diff_html = ""
    if diff_rows:
        diff_html = (
            '<details open><summary>关键参数变化明细</summary>'
            '<table><thead><tr><th>参数</th><th class="num">基准值</th><th class="num">试算值</th><th>修改依据</th></tr></thead>'
            f"<tbody>{''.join(diff_rows)}</tbody></table></details>"
        )

    return (
        '<div class="card" id="assessment-compare" data-compare-base="'
        f'{e(base["assessment_id"])}" data-compare-target="{e(target["assessment_id"])}">'
        '<div class="card-head"><h2>估算情景对比</h2>'
        f'<span class="sub">#{base["scenario_seq"]} {e(base["scenario_name"])} ({e(base["assessment_id"])})'
        f' vs #{target["scenario_seq"]} {e(target["scenario_name"])} ({e(target["assessment_id"])})'
        f' · 同对象 / {e(currency)} / {e(comparison["source_data_class"])}</span></div>'
        '<table><thead><tr><th>指标</th>'
        f'<th class="num">基准：#{base["scenario_seq"]} {e(base["scenario_name"])}</th>'
        f'<th class="num">对比：#{target["scenario_seq"]} {e(target["scenario_name"])}</th>'
        '<th class="num">变化</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>{diff_html}</div>"
    )


def render_history_table(
    history: list[dict],
    *,
    active_id: str,
    compare_id: str | None = None,
    select_url_fn=None,
    compare_url_fn=None,
) -> str:
    rows = []
    for item in history:
        aid = item["assessment_id"]
        res = item["result"]
        model = res.get("model") or {}
        if model.get("status") == "modelled":
            net_str = fmt_money(model["scenario_mid"]["net"], item["currency"])
            roi_str = fmt_roi(model["scenario_mid"]["roi"])
        else:
            net_str = "未建模"
            roi_str = "—"
        scen_kind = "blue" if item["scenario_kind"] == "baseline" else "purple"
        active_tag = f" {badge('当前查看', 'solid')}" if aid == active_id else ""
        links = []
        if select_url_fn and aid != active_id:
            links.append(f'<a href="{e(select_url_fn(aid))}">查看</a>')
        if compare_url_fn and aid != active_id:
            links.append(f'<a href="{e(compare_url_fn(aid, active_id))}">与当前对比</a>')
        links.append(f'<a href="/assessments/{quote(aid, safe="")}/snapshot-ref.json">W5引用</a>')
        action_html = " · ".join(links)
        rows.append(
            f'<tr data-history-id="{e(aid)}">'
            f'<td class="num">#{item["scenario_seq"]}</td>'
            f"<td><strong>{e(item['scenario_name'])}</strong>{active_tag}<br>"
            f'<span class="mono">{e(aid)}</span></td>'
            f"<td>{badge(item['scenario_kind_label'], scen_kind)}</td>"
            f"<td><code>{e(item['model_id'])}</code><br><span class=\"sub\">Scout {e(item['scout_version'])}</span></td>"
            f"<td>{badge(item['conclusion_label'], CONCLUSION_BADGE.get(item['conclusion'], 'grey'))}</td>"
            f'<td class="num">{e(net_str)}</td>'
            f'<td class="num">{e(roi_str)}</td>'
            f'<td class="mono">{fmt_when(item["created_at"])}</td>'
            f"<td>{action_html}</td></tr>"
        )
    return (
        '<div class="card" id="assessment-history">'
        '<div class="card-head"><h2>历史估算记录（不可变）</h2>'
        f'<span class="sub">共 {len(history)} 条；新试算不覆盖历史，实施阶段可按评估标识引用</span></div>'
        '<table><thead><tr><th class="num">#</th><th>情景名称与标识</th><th>类型</th><th>模型与 Scout 版本</th>'
        '<th>结论</th><th class="num">中位净收益</th><th class="num">ROI</th><th>保存时间（UTC）</th><th>操作</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def render_scenario_form(
    assessment: dict,
    *,
    action_url: str,
    compatible: list[dict] | None = None,
    form_values: dict | None = None,
    error_message: str | None = None,
    return_to: str = "assess",
) -> str:
    """可编辑假设试算表单：始终呈现兼容模型选择与改选理由、支持自动/手动采购量与 other_fixed_cost 区分。"""

    fv = form_values or {}
    cand = assessment["candidate"]
    assumptions = assessment.get("scenario_assumptions") or {}
    is_creator = assessment["model_id"] == CREATOR_MODEL_ID

    err_html = ""
    if error_message:
        err_html = f'<div class="notice notice-bad" data-form-error="1">{e(error_message)}</div>'

    def field_input(name: str, label: str, default_val, *, placeholder: str = "", input_type: str = "text") -> str:
        val = fv[name] if name in fv else default_val
        return (
            '<div class="assess-field">'
            f'<label for="f-{e(name)}">{e(label)}</label>'
            f'<input id="f-{e(name)}" name="{e(name)}" type="{input_type}" '
            f'value="{e(val)}" placeholder="{e(placeholder)}"></div>'
        )

    def select_input(name: str, label: str, options: list[tuple[str, str]], default_val: str) -> str:
        cur = fv.get(name, default_val)
        opts_html = "".join(
            f'<option value="{e(val)}"{" selected" if cur == val else ""}>{e(text)}</option>'
            for val, text in options
        )
        return (
            '<div class="assess-field">'
            f'<label for="f-{e(name)}">{e(label)}</label>'
            f'<select id="f-{e(name)}" name="{e(name)}">{opts_html}</select></div>'
        )

    fields = [
        field_input("scenario_name", "新情景名称", f"试算（基于 #{assessment['scenario_seq']}）"),
        select_input(
            "default_basis",
            "本次调整默认口径",
            [("tentative", "暂定（试算假设）"), ("historical", "历史数据"), ("reported", "实报（有明确报价/确认）")],
            "tentative",
        ),
        field_input("edit_source", "本次调整依据 / 出处（必填）", "", placeholder="例如：试算 MOQ 提至 260 对余量与净收益的影响"),
        select_input(
            "assumption_data_class",
            "估算假设性质",
            [("simulated", "模拟试算假设（simulated）"), ("operational", "运营录入假设（operational）")],
            assessment["data_class"],
        ),
    ]
    fields.extend(
        _render_model_selector_fields(
            compatible,
            current_model_id=assessment["model_id"],
            default_model_id=assessment["default_model_id"],
            current_reason=assessment.get("model_change_reason") or "",
            form_values=fv,
        )
    )

    if not is_creator:
        proc = cand.get("procurement") or {}
        eff_bq = (
            assumptions["buyer_quantity"]["value"]
            if "buyer_quantity" in assumptions
            else cand["demand"].get("buyer_quantity")
        )
        moq_val = proc.get("supplier_moq")
        pq_val = proc.get("purchase_quantity")
        if pq_val is None or (
            eff_bq is not None and moq_val is not None and float(pq_val) == max(float(eff_bq), float(moq_val))
        ):
            default_pq_mode = "auto"
        else:
            default_pq_mode = "manual"

        fields.append(
            field_input(
                "buyer_quantity",
                PROCUREMENT_FIELD_META["buyer_quantity"][0],
                fmt_input_val(eff_bq),
                placeholder="留空表示未知；不改动原始 RFQ 记录",
            )
        )
        fields.append(
            select_input(
                "purchase_quantity_mode",
                "采购数量计算方式",
                [
                    ("auto", "按 max(买家量, MOQ) 自动计算（推荐，改 MOQ 时自动重算余量）"),
                    ("manual", "手动指定采购量（使用下方采购量输入值）"),
                ],
                default_pq_mode,
            )
        )
        for key in ranking.PROCUREMENT_KEYS:
            label = PROCUREMENT_FIELD_META.get(key, (key, ""))[0]
            if key == "other_fixed_cost":
                explicit_null = "other_fixed_cost" in proc and proc["other_fixed_cost"] is None
                default_other = "" if explicit_null else fmt_input_val(proc.get("other_fixed_cost", 0))
                fields.append(field_input("proc.other_fixed_cost", label, default_other, placeholder="默认 0"))
                chk = " checked" if (fv.get("proc.other_fixed_cost_unknown") in ("1", "true", "on", "yes") if fv else explicit_null) else ""
                fields.append(
                    '<div class="assess-field"><label class="assess-check">'
                    f'<input type="checkbox" name="proc.other_fixed_cost_unknown" value="1"{chk}> 将其他固定费用标为未知（待补）'
                    "</label></div>"
                )
            else:
                ph = "仅手动模式生效；自动模式会忽略此值" if key == "purchase_quantity" else "留空表示未知/回退"
                fields.append(field_input(f"proc.{key}", label, fmt_input_val(proc.get(key)), placeholder=ph))
    else:
        prod = cand["product"]
        pay = cand["payment"]
        cq_val = prod.get("creator_quantity")
        moq_val = prod.get("supplier_moq")
        prod_q_val = prod.get("production_quantity")
        if prod_q_val is None or (
            cq_val is not None and moq_val is not None and float(prod_q_val) == max(float(cq_val), float(moq_val))
        ):
            default_prod_q_mode = "auto"
        else:
            default_prod_q_mode = "manual"

        fields.append(
            select_input(
                "production_quantity_mode",
                "首批生产量计算方式",
                [
                    ("auto", "按 max(首批数量, MOQ) 自动计算（推荐）"),
                    ("manual", "手动指定首批生产量（使用下方输入值）"),
                ],
                default_prod_q_mode,
            )
        )
        for key in creator_mod.PRODUCT_KEYS:
            label = CREATOR_FIELD_META.get(key, (key, ""))[0]
            ph = "仅手动模式生效" if key == "production_quantity" else "留空表示未知/回退"
            fields.append(field_input(f"product.{key}", label, fmt_input_val(prod.get(key)), placeholder=ph))
        fields.append(field_input("payment.collection_days", "交付后回款天数", fmt_input_val(pay.get("collection_days"))))
        fields.append(field_input("payment.terms", "回款条件说明", pay.get("terms") or ""))

        restock = cand.get("restock") or {}
        checked = " checked" if (fv.get("restock.enabled") in ("1", "true", "on", "yes") if fv else restock.get("enabled")) else ""
        fields.append(
            '<div class="assess-field assess-field-wide"><label class="assess-check">'
            f'<input type="checkbox" name="restock.enabled" value="1"{checked}> 启用独立补货情景（不重复设计、打样等一次性成本）'
            "</label></div>"
        )
        for key in creator_mod.RESTOCK_KEYS:
            label = RESTOCK_FIELD_META.get(key, (key, ""))[0]
            fields.append(field_input(f"restock.{key}", label, fmt_input_val(restock.get(key)), placeholder="启用补货时必填"))

    return (
        '<div class="card" id="assessment-scenario-form">'
        '<div class="card-head"><h2>复制并调整假设（新建试算情景）</h2>'
        '<span class="sub">仅可调整白名单内的合格假设；保存后生成新情景记录，绝不改写原始 RFQ、授权记录与历史估算</span></div>'
        f"{err_html}"
        f'<form method="POST" action="{e(action_url)}">'
        f'<input type="hidden" name="parent_assessment_id" value="{e(assessment["assessment_id"])}">'
        f'<input type="hidden" name="return_to" value="{e(return_to)}">'
        f'<div class="assess-form-grid">{"".join(fields)}</div>'
        '<div class="assess-actions">'
        '<button type="submit" class="assess-btn">保存为新试算情景</button>'
        '<span class="sub">提交后复用既有采购/博主公式重算并追加保存</span>'
        "</div></form></div>"
    )


def render_baseline_cta(
    baseline_action_url: str,
    *,
    assessment: dict | None = None,
    compatible: list[dict] | None = None,
    error_message: str | None = None,
    return_to: str = "assess",
) -> str:
    err_html = f'<div class="notice notice-bad" data-form-error="1">{e(error_message)}</div>' if error_message else ""
    fields = [
        '<div class="assess-field"><label for="f-base-name">基准名称</label>'
        '<input id="f-base-name" name="scenario_name" type="text" value="基准估算"></div>'
    ]
    if assessment is not None and compatible:
        fields.extend(
            _render_model_selector_fields(
                compatible,
                current_model_id=assessment["model_id"],
                default_model_id=assessment["default_model_id"],
                current_reason=assessment.get("model_change_reason") or "",
            )
        )
    return (
        '<div class="card" id="assessment-baseline-cta">'
        '<div class="card-head"><h2>保存基准估算</h2>'
        '<span class="sub">上述为基于运行冻结数据的只读预览；保存后将生成不可变基准估算，随后可复制新建试算情景</span></div>'
        f"{err_html}"
        f'<form method="POST" action="{e(baseline_action_url)}">'
        f'<input type="hidden" name="return_to" value="{e(return_to)}">'
        f'<div class="assess-form-grid">{"".join(fields)}</div>'
        '<div class="assess-actions">'
        '<button type="submit" class="assess-btn">保存为基准估算</button>'
        "</div></form></div>"
    )


def render_assessment_section(
    assessment: dict,
    *,
    history: list[dict],
    comparison: dict | None = None,
    compare_error: str | None = None,
    compatible: list[dict] | None = None,
    action_url: str = "",
    baseline_action_url: str = "",
    select_url_fn=None,
    compare_url_fn=None,
    form_values: dict | None = None,
    error_message: str | None = None,
    return_to: str = "assess",
    include_css: bool = False,
) -> str:
    """商机详情页可整体嵌入的收益评估区块（按 W3 布局组合全部子组件）。"""

    parts = []
    if include_css:
        parts.append(f"<style>{ASSESS_CSS}</style>")
    parts.append(render_summary_card(assessment, compatible=compatible))
    parts.append(render_metrics_cards(assessment))
    if compare_error:
        parts.append(f'<div class="notice notice-bad" data-compare-error="1">{e(compare_error)}</div>')
    if comparison is not None:
        parts.append(render_comparison_card(comparison))
    parts.append(render_inputs_table(assessment))
    if history:
        parts.append(
            render_history_table(
                history,
                active_id=assessment.get("assessment_id", ""),
                compare_id=comparison["base"]["assessment_id"] if comparison else None,
                select_url_fn=select_url_fn,
                compare_url_fn=compare_url_fn,
            )
        )
    if assessment.get("assessment_id") and action_url:
        parts.append(
            render_scenario_form(
                assessment,
                action_url=action_url,
                compatible=compatible,
                form_values=form_values,
                error_message=error_message,
                return_to=return_to,
            )
        )
    elif baseline_action_url:
        parts.append(
            render_baseline_cta(
                baseline_action_url,
                assessment=assessment,
                compatible=compatible,
                error_message=error_message,
                return_to=return_to,
            )
        )
    return (
        '<section class="assess-section" data-opportunity-key="'
        + e(assessment["opportunity_key"])
        + '">'
        + "".join(parts)
        + "</section>"
    )


# ---------------------------------------------------------------- 正常路由适配器（供 W2 主线直接挂载）


def _default_page_shell(title: str, body_html: str) -> str:
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{e(title)} · Pigsy Scout</title>"
        '<link rel="stylesheet" href="/static/app.css">'
        f'<link rel="stylesheet" href="{STATIC_CSS_PATH}"></head><body>'
        f"<main>{body_html}</main></body></html>"
    )


def _preview_record_from_resolved(resolved: ResolvedRunItem) -> dict:
    result = webassess.evaluate_opportunity(
        resolved.candidate,
        context=resolved.context,
        evidence_rows=resolved.evidence_rows,
    )
    src_dc = resolved.context.resolved_source_data_class()
    return {
        "assessment_id": "",
        "opportunity_key": resolved.opportunity_key,
        "scout_id": resolved.context.scout_id,
        "scout_version": resolved.context.scout_version,
        "run_id": resolved.run_id,
        "item_key": resolved.item_key,
        "source_data_class": src_dc,
        "source_data_class_label": webassess.SOURCE_DATA_CLASS_LABELS[src_dc],
        "data_class": resolved.context.data_class,
        "data_class_label": webassess.ASSUMPTION_DATA_CLASS_LABELS[resolved.context.data_class],
        "scenario_kind": "baseline",
        "scenario_kind_label": webassess.SCENARIO_KIND_LABELS["baseline"],
        "scenario_seq": 0,
        "scenario_name": "基准预览（尚未保存）",
        "parent_assessment_id": None,
        "model_id": result["model_id"],
        "model_version": result["model_version"],
        "default_model_id": resolved.context.default_model_id,
        "model_change_reason": result["model_change_reason"],
        "currency": result["currency"],
        "period": result["period"],
        "evaluated_at": result["evaluated_at"],
        "created_at": None,
        "conclusion": result["conclusion"],
        "conclusion_label": result["conclusion_label"],
        "inputs_sha256": resolved.context.inputs_sha256 or "",
        "snapshot_sha256": "",
        "candidate": resolved.candidate,
        "scenario_assumptions": {},
        "result": result,
        "changes": [],
        "context": resolved.context.to_dict(),
        "integrity_ok": True,
    }


def _parse_urlencoded(body: bytes | dict[str, str]) -> dict[str, str]:
    if isinstance(body, dict):
        return {str(k): str(v) for k, v in body.items()}
    qs = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: v[-1] for k, v in qs.items()}


class AssessmentRouter:
    """W3 正常 Web 路由适配器与条目详情嵌入槽位渲染器。"""

    def __init__(self, store: AssessmentStore, resolver, *, render_page_fn=None):
        self.store = store
        self.resolver = resolver
        self.render_page_fn = render_page_fn or _default_page_shell

    def _html_resp(self, status: int, title: str, body_html: str) -> tuple[int, dict[str, str], bytes]:
        page = self.render_page_fn(title, body_html)
        return status, {"Content-Type": "text/html; charset=utf-8"}, page.encode("utf-8")

    def _redirect_base(self, run_id: str, item_key: str, return_to: str | None) -> str:
        """白名单回跳地址：只允许回到本条目的详情页或独立评估页，防止开放重定向。"""

        if (return_to or "").strip() == "item":
            return run_item_detail_url(run_id, item_key)
        return run_item_assess_url(run_id, item_key)

    def render_item_detail_slot(
        self,
        run_id: str,
        item_key: str,
        *,
        active_id: str | None = None,
        compare_id: str | None = None,
        form_values: dict | None = None,
        error_message: str | None = None,
        include_css: bool = False,
    ) -> tuple[int, str]:
        """专为 webviews.render_run_item_detail(..., assess_html=...) 设计的嵌入槽位入口。

        所有切换/对比链接留在 /runs/<run_id>/items/<item_key>?active=...&compare=...，
        表单提交至 /runs/<run_id>/items/<item_key>/assess/{baseline,scenario} 并安全回跳条目页。
        """

        return self.render_embedded_section(
            run_id,
            item_key,
            active_id=active_id,
            compare_id=compare_id,
            base_url=run_item_detail_url(run_id, item_key),
            action_base_url=run_item_assess_url(run_id, item_key),
            return_to="item",
            form_values=form_values,
            error_message=error_message,
            include_css=include_css,
        )

    def render_embedded_section(
        self,
        run_id: str,
        item_key: str,
        *,
        active_id: str | None = None,
        compare_id: str | None = None,
        base_url: str | None = None,
        action_base_url: str | None = None,
        return_to: str = "item",
        form_values: dict | None = None,
        error_message: str | None = None,
        include_css: bool = False,
    ) -> tuple[int, str]:
        """供 W2 商机/条目详情页或独立评估页渲染 W3 区块（只读 GET）。

        默认 return_to="item"：嵌入条目详情页时，保存基准/新建试算的 303 自动跳回条目详情页
        （即主线 web.py 在 /runs/<run_id>/items/<item_key> 的挂载方式），而非独立评估页。
        """

        try:
            resolved = self.resolver.resolve(run_id, item_key)
        except AssessNotFound as exc:
            return 404, f'<div class="notice notice-bad">{e(str(exc))}</div>'
        except AssessError as exc:
            return 400, f'<div class="notice notice-bad">{e(str(exc))}</div>'

        if not resolved.model_supported:
            return 200, render_unsupported_source_card(resolved)

        # 嵌入条目详情页：链接与表单都留在条目页（nav_url 默认为条目详情 URL）
        nav_url = base_url or run_item_detail_url(run_id, item_key)
        post_base = action_base_url or run_item_assess_url(run_id, item_key)
        history = self.store.list_assessments(run_id=run_id, item_key=item_key)
        if not history:
            preview = _preview_record_from_resolved(resolved)
            compat = webassess.compatible_models(
                preview["candidate"],
                source_connector=resolved.context.source_connector,
            )
            html = render_assessment_section(
                preview,
                history=[],
                compatible=compat,
                baseline_action_url=f"{post_base}/baseline",
                error_message=error_message,
                return_to=return_to,
                include_css=include_css,
            )
            return 200, html

        active = None
        if active_id:
            active = next((h for h in history if h["assessment_id"] == active_id), None)
            if active is None:
                return 404, '<div class="notice notice-bad">找不到属于当前运行条目的评估记录。</div>'
        else:
            active = history[-1]

        comparison = None
        compare_error = None
        status = 200
        if compare_id:
            base = self.store.get_assessment(compare_id)
            if base is None:
                compare_error = f"找不到对比基准：{compare_id}"
                status = 404
            elif base["assessment_id"] != active["assessment_id"]:
                try:
                    comparison = webassess.build_comparison(base, active)
                except AssessError as exc:
                    compare_error = str(exc)
                    status = 400
        elif active.get("parent_assessment_id"):
            parent = next((h for h in history if h["assessment_id"] == active["parent_assessment_id"]), None)
            if parent is not None:
                try:
                    comparison = webassess.build_comparison(parent, active)
                except AssessError as exc:
                    compare_error = str(exc)

        compat = webassess.compatible_models(
            active["candidate"],
            source_connector=active["context"].get("source_connector", ""),
        )

        def select_url(aid: str) -> str:
            return f"{nav_url}?active={quote(aid, safe='')}"

        def compare_url(bid: str, tid: str) -> str:
            return f"{nav_url}?active={quote(tid, safe='')}&compare={quote(bid, safe='')}"

        html = render_assessment_section(
            active,
            history=history,
            comparison=comparison,
            compare_error=compare_error,
            compatible=compat,
            action_url=f"{post_base}/scenario",
            select_url_fn=select_url,
            compare_url_fn=compare_url,
            form_values=form_values,
            error_message=error_message,
            return_to=return_to,
            include_css=include_css,
        )
        return status, html

    def handle_post_baseline(
        self,
        run_id: str,
        item_key: str,
        body: bytes | dict[str, str],
        *,
        base_url: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        try:
            resolved = self.resolver.resolve(run_id, item_key)
        except AssessNotFound as exc:
            return self._html_resp(404, "找不到条目", f'<div class="notice notice-bad">{e(str(exc))}</div>')
        except AssessError as exc:
            return self._html_resp(400, "无法建立基准估算", f'<div class="notice notice-bad">{e(str(exc))}</div>')

        if not resolved.model_supported:
            return self._html_resp(400, "不适用收益模型", render_unsupported_source_card(resolved))

        form = _parse_urlencoded(body)
        forged = [k for k in ("scout_id", "scout_version", "ocid", "round_id", "lot_id", "source_data_class", "final_outcome") if k in form]
        if forged:
            return self._html_resp(
                403,
                "拒绝伪造归属",
                f'<div class="notice notice-bad">禁止在请求中指定服务端归属字段：{e(", ".join(forged))}</div>',
            )

        ret_mode = (form.get("return_to") or "").strip() or "assess"
        redir_base = base_url or self._redirect_base(run_id, item_key, ret_mode)
        scenario_name = (form.get("scenario_name") or "").strip() or "基准估算"
        model_id = (form.get("model_id") or "").strip() or None
        model_change_reason = (form.get("model_change_reason") or "").strip() or None

        try:
            saved = self.store.save_baseline_from_resolved(
                resolved,
                scenario_name=scenario_name,
                model_id=model_id,
                model_change_reason=model_change_reason,
            )
        except AssessError as exc:
            _, frag = self.render_embedded_section(
                run_id,
                item_key,
                base_url=redir_base,
                action_base_url=run_item_assess_url(run_id, item_key),
                return_to=ret_mode,
                error_message=str(exc),
            )
            return self._html_resp(400, "保存基准失败", frag)

        location = f"{redir_base}?active={quote(saved['assessment_id'], safe='')}"
        return 303, {"Location": location}, b""

    def handle_post_scenario(
        self,
        run_id: str,
        item_key: str,
        body: bytes | dict[str, str],
        *,
        base_url: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        try:
            resolved = self.resolver.resolve(run_id, item_key)
        except AssessNotFound as exc:
            return self._html_resp(404, "找不到条目", f'<div class="notice notice-bad">{e(str(exc))}</div>')
        except AssessError as exc:
            return self._html_resp(400, "无法创建试算", f'<div class="notice notice-bad">{e(str(exc))}</div>')

        if not resolved.model_supported:
            return self._html_resp(400, "不适用收益模型", render_unsupported_source_card(resolved))

        form = _parse_urlencoded(body)
        forged = [k for k in ("scout_id", "scout_version", "ocid", "round_id", "lot_id", "source_data_class", "final_outcome") if k in form]
        if forged:
            return self._html_resp(
                403,
                "拒绝伪造归属",
                f'<div class="notice notice-bad">禁止在表单中伪造服务端归属或筛选结论字段：{e(", ".join(forged))}</div>',
            )

        ret_mode = (form.get("return_to") or "").strip() or "assess"
        redir_base = base_url or self._redirect_base(run_id, item_key, ret_mode)
        parent_id = (form.get("parent_assessment_id") or "").strip()
        if not parent_id:
            return self._html_resp(400, "缺少父估算", '<div class="notice notice-bad">缺少 parent_assessment_id</div>')

        parent = self.store.get_assessment(parent_id)
        if parent is None:
            return self._html_resp(404, "找不到父估算", f'<div class="notice notice-bad">找不到父估算：{e(parent_id)}</div>')
        if (
            parent["run_id"] != resolved.run_id
            or parent["item_key"] != resolved.item_key
            or parent["opportunity_key"] != resolved.opportunity_key
        ):
            return self._html_resp(
                403,
                "拒绝跨商机派生",
                '<div class="notice notice-bad">父估算不属于当前运行与条目，拒绝伪造归属。</div>',
            )

        try:
            if parent["model_id"] == PROCUREMENT_MODEL_ID:
                parsed = webassess.parse_procurement_form(form, parent["candidate"])
                ev_rows = resolved.evidence_rows
            else:
                parsed = webassess.parse_creator_form(form, parent["candidate"])
                ev_rows = None
            created = self.store.clone_and_assess(
                parent_id,
                parsed["edits"],
                scenario_name=parsed["scenario_name"],
                edit_source=parsed["edit_source"],
                default_basis=parsed["default_basis"],
                assumption_data_class=parsed["assumption_data_class"],
                model_id=parsed["model_id"],
                model_change_reason=parsed["model_change_reason"],
                evidence_rows=ev_rows,
                expected_run_id=resolved.run_id,
                expected_item_key=resolved.item_key,
                expected_opportunity_key=resolved.opportunity_key,
            )
        except AssessForbidden as exc:
            return self._html_resp(403, "拒绝越权派生", f'<div class="notice notice-bad">{e(str(exc))}</div>')
        except AssessError as exc:
            _, frag = self.render_embedded_section(
                run_id,
                item_key,
                active_id=parent_id,
                base_url=redir_base,
                action_base_url=run_item_assess_url(run_id, item_key),
                return_to=ret_mode,
                form_values=form,
                error_message=str(exc),
            )
            return self._html_resp(400, "试算参数校验失败", frag)

        location = (
            f"{redir_base}?active={quote(created['assessment_id'], safe='')}"
            f"&compare={quote(parent_id, safe='')}"
        )
        return 303, {"Location": location}, b""

    def dispatch(
        self,
        method: str,
        path: str,
        query_string: str = "",
        body: bytes = b"",
    ) -> tuple[int, dict[str, str], bytes] | None:
        """统一分发 W3 路由；若路径不属于 W3 返回 None 交回主线处理。"""

        verb = method.upper()
        if path == STATIC_CSS_PATH:
            if verb != "GET":
                return 405, {"Allow": "GET"}, b""
            return 200, {"Content-Type": "text/css; charset=utf-8"}, ASSESS_CSS.encode("utf-8")

        m_ref = ROUTE_ASSESSMENT_REF.match(path)
        if m_ref:
            if verb != "GET":
                return 405, {"Allow": "GET"}, b""
            aid = m_ref.group(1)
            try:
                ref = self.store.snapshot_ref(aid)
            except AssessNotFound as exc:
                payload = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
                return 404, {"Content-Type": "application/json; charset=utf-8"}, payload
            except AssessError as exc:
                payload = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
                return 400, {"Content-Type": "application/json; charset=utf-8"}, payload
            payload = json.dumps(ref, ensure_ascii=False, indent=2).encode("utf-8")
            return 200, {"Content-Type": "application/json; charset=utf-8"}, payload

        m_view = ROUTE_ASSESSMENT_VIEW.match(path)
        if m_view:
            if verb != "GET":
                return 405, {"Allow": "GET"}, b""
            aid = m_view.group(1)
            rec = self.store.get_assessment(aid)
            if rec is None:
                return self._html_resp(404, "找不到评估记录", f'<div class="notice notice-bad">找不到评估记录：{e(aid)}</div>')
            history = self.store.list_assessments(opportunity_key=rec["opportunity_key"])
            compat = webassess.compatible_models(
                rec["candidate"],
                source_connector=rec["context"].get("source_connector", ""),
            )
            frag = render_assessment_section(rec, history=history, compatible=compat)
            try:  # 由单条需求转入的估算：提供回到原需求的链接
                from . import pathb_demand

                frag = pathb_demand.backlink_html(self.store.db_path, opportunity_key=rec["opportunity_key"]) + frag
            except Exception:  # noqa: BLE001 - 可选模块
                pass
            return self._html_resp(200, f"收益评估 · {aid}", frag)

        m_run = ROUTE_RUN_ASSESS.match(path)
        if m_run:
            run_id = unquote(m_run.group(1))
            item_key = unquote(m_run.group(2))
            action = m_run.group(3)
            if action is None:
                if verb != "GET":
                    return 405, {"Allow": "GET"}, b""
                qs = parse_qs(query_string, keep_blank_values=False)
                active_id = (qs.get("active") or [None])[-1]
                compare_id = (qs.get("compare") or [None])[-1]
                status, frag = self.render_embedded_section(
                    run_id,
                    item_key,
                    active_id=active_id,
                    compare_id=compare_id,
                )
                return self._html_resp(status, f"收益评估 · {item_key}", frag)
            if action == "baseline":
                if verb != "POST":
                    return 405, {"Allow": "POST"}, b""
                return self.handle_post_baseline(run_id, item_key, body)
            if action == "scenario":
                if verb != "POST":
                    return 405, {"Allow": "POST"}, b""
                return self.handle_post_scenario(run_id, item_key, body)

        return None
