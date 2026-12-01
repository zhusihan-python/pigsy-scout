"""列表、详情与运行摘要的终端输出。"""

import json
import textwrap
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from .metrics import BUCKETS
from .ranking import DATA_CLASS_LABELS
from .validation import (
    ACTION_LABELS, KIND_LABELS, OUTCOME_LABELS as TASK_OUTCOME_LABELS, ROLE_LABELS, TYPE_LABELS,
)

STATUS_LABELS = {"open": "未关闭", "closed": "已关闭"}

UNKNOWN = "未知"
LABEL_WIDTH = 16  # 详情里标签占的显示宽度；中文按两格计


def or_unknown(value):
    return UNKNOWN if value is None or value == "" else value


def format_amount(amount, currency) -> str:
    if amount is None:
        return UNKNOWN
    text = f"{amount:,.0f}" if amount.is_integer() else f"{amount:,}"
    return f"{currency} {text}" if currency else text


def run_summary(
    *, source, input_path, database, parsed, inserted, existing, processes, evidence
) -> str:
    return "\n".join(
        [
            f"来源 {source}　回放 {input_path} → {database}",
            f"解析 {parsed} 条公告：新增 {inserted} 条，已存在 {existing} 条",
            f"当前 {processes} 条流程 / {evidence} 条证据",
        ]
    )


def progress_state(completed_to) -> str:
    return (
        f"已完成时间上界 {completed_to}"
        if completed_to
        else "该范围尚无已完成的时间上界"
    )


def progress_line(completed_to) -> str:
    return f"进度　{progress_state(completed_to)}"


def harvest_summary(
    *,
    source,
    database,
    stages,
    updated_from,
    updated_to,
    pages,
    parsed,
    inserted,
    existing,
    processes,
    evidence,
    completed_to,
    manual=False,
    skipped=None,
) -> str:
    """在线采集的运行摘要。updated_to 为空且 skipped 非空表示本轮没有可采的区间，未发请求。"""

    manual_note = "　手动指定，不改动进度" if manual else ""
    if updated_to:
        span = f"窗口 {updated_from} – {updated_to}（伦敦时间，两端含端点）"
    else:
        span = f"起点 {updated_from}（伦敦时间）"
    lines = [f"来源 {source}　在线采集 → {database}", f"范围 stages={stages}　{span}{manual_note}"]
    if skipped:
        lines.append(skipped)
    else:
        first = urlsplit(pages[0].url)
        lines.append(f"请求 GET {first.path}?{first.query}")
        for page in pages:
            releases = page.package["releases"]
            first_id = releases[0]["id"] if releases else "-"
            last_id = releases[-1]["id"] if releases else "-"
            cursor = dict(parse_qsl(urlsplit(page.url).query)).get("cursor", "-")
            lines.append(
                f"第 {page.number} 页　{len(releases)} 条　首 {first_id}　末 {last_id}"
                f"　cursor {cursor}"
            )
        lines.append(f"解析 {parsed} 条公告：新增 {inserted} 条，已存在 {existing} 条")
    lines += [
        f"当前 {processes} 条流程 / {evidence} 条证据",
        progress_line(completed_to),
    ]
    return "\n".join(lines)


COLUMNS = (
    ("来源", "source"),
    ("流程 OCID", "ocid"),
    ("当前公告发布时间（UTC）", "release_date"),
    ("买家", "buyer_name"),
    ("金额", "amount"),
    ("投标截止（UTC）", "tender_period_end"),
    ("证据", "evidence_count"),
    ("标题", "title"),
)


def process_table(rows, *, processes: int, evidence: int) -> str:
    cells = []
    for row in rows:
        cell = {key: str(or_unknown(row[key])) for _, key in COLUMNS}
        cell["amount"] = format_amount(row["amount"], row["currency"])
        cells.append(cell)
    widths = [
        max([_width(name)] + [_width(cell[key]) for cell in cells])
        for name, key in COLUMNS
    ]
    lines = [f"共 {processes} 条流程 / {evidence} 条证据"]
    lines.append("  ".join(_pad(name, width) for (name, _), width in zip(COLUMNS, widths)))
    for cell in cells:
        lines.append(
            "  ".join(_pad(cell[key], width) for (_, key), width in zip(COLUMNS, widths)).rstrip()
        )
    return "\n".join(lines)


def process_detail(process, evidence, *, raw=False) -> str:
    buyer = or_unknown(process["buyer_name"])
    if process["buyer_id"]:
        buyer = f"{buyer}（{process['buyer_id']}）"
    lines = [
        _line("流程", process["ocid"]),
        _line("来源", process["source"]),
        _line("首次入池", process["first_seen_at"]),
        "",
        "当前状态（来源时间最新的公告）",
        _line("公告", f"{process['release_id']}　来源时间 {process['release_date']}", "  "),
        _line("买家", buyer, "  "),
        _line("标的", or_unknown(process["title"]), "  "),
        _line("采购编号", or_unknown(process["tender_id"]), "  "),
        _line("招标状态", or_unknown(process["tender_status"]), "  "),
        _line("公告金额", format_amount(process["amount"], process["currency"]), "  "),
        _line("投标截止（UTC）", or_unknown(process["tender_period_end"]), "  "),
        _line("公告原页", or_unknown(process["notice_url"]), "  "),
        "",
        f"证据 {len(evidence)} 条（按来源时间倒序；[当前] 决定上面的状态）",
    ]
    for row in evidence:
        marker = "[当前]" if row["release_id"] == process["release_id"] else "[历史]"
        lines += [
            f"  {marker} 公告 {row['release_id']}　来源时间 {row['release_date']}"
            f"　公告金额 {format_amount(row['amount'], row['currency'])}",
            _line("采集观察", row["observed_at"], " " * 9),
            _line("配置版本", row["config_version"], " " * 9),
            _line("公告原页", or_unknown(row["notice_url"]), " " * 9),
            _line(
                "来源包",
                f"{or_unknown(row['package_uri'])}　许可 {or_unknown(row['license'])}",
                " " * 9,
            ),
        ]
    if raw:
        lines += ["", "原始证据（入库时的 release JSON）"]
        for row in evidence:
            pretty = json.dumps(json.loads(row["raw_json"]), ensure_ascii=False, indent=2)
            lines += [f"  {row['release_id']}", textwrap.indent(pretty, "    ")]
    return "\n".join(lines)


OUTCOME_LABELS = {
    "pass": "通过",
    "reject": "淘汰本轮投标",
    "verify": "待核实",
}

TASK_STATUS_LABELS = {
    "open": "待处理",
    "resolved": "已解决",
}

TASK_ACTION_LABELS = {
    "created": "新建核实任务",
    "updated": "更新核实任务",
    "unchanged": "已有开放任务（未重复派发）",
    "resolved": "关闭原核实任务",
    "protected_historical": "历史回放（不改当前任务）",
    "skipped_replay": "只读回放（不写库）",
    "none": "-",
}


def _scope_round(round_id: str) -> str:
    return "默认轮次" if round_id == "*" else round_id


def _scope_lot(lot_id: str) -> str:
    return "整包" if lot_id == "*" else lot_id


def _format_refs(refs) -> str:
    if isinstance(refs, str):
        items = json.loads(refs)
    else:
        items = [ref.to_dict() for ref in refs]
    if not items:
        return UNKNOWN
    parts = []
    for item in items:
        raw = item.get("raw_value")
        val = "null" if raw is None else repr(raw)
        role = item.get("role", "effective")
        role_note = "" if role == "effective" else f"/{role}"
        obs = item.get("observed_at")
        obs_note = f",观察 {obs}" if obs else ""
        parts.append(
            f"{item['release_id']}@{item['release_date']}"
            f"({item['field_path']}={val}{role_note}{obs_note})"
        )
    return "；".join(parts)


def screening_summary(
    outcomes,
    *,
    source: str,
    database: str,
    evaluated_at: str,
    config_version: str,
    replay_only: bool,
    open_tasks: int,
    resolved_tasks: int,
    skipped_unborn: int = 0,
) -> str:
    mode = "只读历史回放（不写库）" if replay_only else "规则评估"
    pass_n = sum(1 for item in outcomes if item.draft.outcome == "pass")
    reject_n = sum(1 for item in outcomes if item.draft.outcome == "reject")
    verify_n = sum(1 for item in outcomes if item.draft.outcome == "verify")
    recorded_n = sum(1 for item in outcomes if item.decision_recorded)
    created_n = sum(1 for item in outcomes if item.task_action == "created")
    resolved_n = sum(1 for item in outcomes if item.task_action == "resolved") + sum(
        len(item.superseded_task_ids) for item in outcomes
    )

    lines = [
        f"来源 {source}　{mode} → {database}",
        f"评估时点 {evaluated_at}　配置版本 {config_version}",
        (
            f"评估 {len(outcomes)} 项（通过 {pass_n} / 淘汰本轮投标 {reject_n} / 待核实 {verify_n}）"
            f"　新增决定 {recorded_n} 条"
        ),
        (
            f"核实任务：本次新建 {created_n} / 关闭 {resolved_n}　"
            f"当前库内未关闭 {open_tasks} / 已关闭 {resolved_tasks}"
        ),
    ]
    if skipped_unborn:
        lines.append(f"跳过 {skipped_unborn} 条流程：截至评估时点尚无已知入池证据")

    for item in outcomes:
        d = item.draft
        tag = "[历史回放]" if item.historical else "[现行]"
        dec = f"#{item.decision_id}" if item.decision_id is not None else "未入库"
        deadline_disp = or_unknown(d.deadline_raw)
        if d.deadline_utc and d.deadline_utc != d.deadline_raw:
            deadline_disp = f"{d.deadline_raw}（UTC {d.deadline_utc}）"
        action = TASK_ACTION_LABELS.get(item.task_action, item.task_action)
        if item.task_id is not None:
            action = f"{action} #{item.task_id}"
        if item.superseded_task_ids:
            sup_str = "、".join(f"#{tid}" for tid in item.superseded_task_ids)
            sup_note = f"关闭被替代的占位核实任务 {sup_str}"
            action = sup_note if action == "-" else f"{action}；{sup_note}"
        lines += [
            "",
            f"{tag} {d.ocid}　轮次 {_scope_round(d.round_id)}　标段 {_scope_lot(d.lot_id)}",
            _line("规则", f"{d.rule_id}@{d.rule_version}　决定 {dec}", "  "),
            _line("结果", f"{OUTCOME_LABELS[d.outcome]}（{d.reason_code}）", "  "),
            _line("截止原文", deadline_disp, "  "),
            _line("理由", d.reason, "  "),
            _line("证据引用", _format_refs(d.evidence_refs), "  "),
            _line("任务动作", action, "  "),
        ]
    return "\n".join(lines)


def tasks_table(rows, *, status_filter: str, open_count: int, resolved_count: int) -> str:
    lines = [
        f"核实任务（筛选：{status_filter}）　库内未关闭 {open_count} 条 / 已关闭 {resolved_count} 条"
    ]
    if not rows:
        lines.append("（无匹配核实任务）")
        return "\n".join(lines)
    for row in rows:
        status = TASK_STATUS_LABELS.get(row["status"], row["status"])
        resolved_part = (
            f"　解决决定 #{row['resolved_decision_id']}"
            if row["resolved_decision_id"] is not None
            else ""
        )
        lines += [
            "",
            f"任务 #{row['task_id']} [{status}]　{row['ocid']}"
            f"　轮次 {_scope_round(row['round_id'])}　标段 {_scope_lot(row['lot_id'])}",
            _line("规则", f"{row['rule_id']}@{row['rule_version']}", "  "),
            _line("同步评估时点", row["synced_evaluated_at"], "  "),
            _line(
                "关联决定",
                f"创建 #{row['created_decision_id']}　最新 #{row['latest_decision_id']}{resolved_part}",
                "  ",
            ),
            _line("理由", f"{row['reason']}（{row['reason_code']}）", "  "),
            _line("证据引用", _format_refs(row["evidence_refs"]), "  "),
        ]
    return "\n".join(lines)


def decisions_history(rows, *, current_ids: set[int]) -> str:
    lines = [f"共 {len(rows)} 条规则决定（按范围及评估时点倒序）"]
    if not rows:
        lines.append("（暂无规则决定记录）")
        return "\n".join(lines)
    for row in rows:
        marker = "[当前]" if row["decision_id"] in current_ids else "[历史]"
        deadline_disp = or_unknown(row["deadline_raw"])
        if row["deadline_utc"] and row["deadline_utc"] != row["deadline_raw"]:
            deadline_disp = f"{row['deadline_raw']}（UTC {row['deadline_utc']}）"
        lines += [
            "",
            f"{marker} 决定 #{row['decision_id']}　{row['ocid']}"
            f"　轮次 {_scope_round(row['round_id'])}　标段 {_scope_lot(row['lot_id'])}",
            _line("评估时点", f"{row['evaluated_at']}　记录于 {row['recorded_at']}", "  "),
            _line(
                "规则与配置",
                f"{row['rule_id']}@{row['rule_version']}　配置 {row['config_version']}",
                "  ",
            ),
            _line("结果", f"{OUTCOME_LABELS[row['outcome']]}（{row['reason_code']}）", "  "),
            _line("截止原文", deadline_disp, "  "),
            _line("理由", row["reason"], "  "),
            _line("证据引用", _format_refs(row["evidence_refs"]), "  "),
        ]
    return "\n".join(lines)


def _line(label, value, indent="") -> str:
    return f"{indent}{_pad(label, LABEL_WIDTH)}{value}"


def _width(text) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _pad(text, width) -> str:
    return text + " " * (width - _width(text))


GATE_LABELS = {
    "pass": "硬规则通过",
    "blocked": "禁止（来源/用途不允许）",
    "reject": "硬规则淘汰",
    "verify": "待核实",
    "scope_mismatch": "范围不符",
    "unknown_ocid": "无入池证据",
}
DIM_LABELS = {
    "demand_intensity": "需求强度",
    "payer_identifiability": "付款方可识别",
    "supply_fit": "国内供给适配",
    "verify_cost": "核实成本",
}


def _money(value, currency) -> str:
    return f"{currency} {value:,.2f}"


def ranking_report(result: dict, *, config_path: str, inputs_path: str) -> str:
    lines = [
        f"采购排序　模型 {result['model_id']}　硬规则 {result['rule_id']}@{result['rule_version']}",
        f"配置 {config_path}（版本 {result['config_version']}）　输入 {inputs_path}（data_class={result['data_class']}，sha256 {result['inputs_sha256'][:16]}…）",
        f"来源 {result['source']}　评估时点 {result['evaluated_at']}　币种 {result['currency']}　只读，不写决定与任务",
    ]
    if result.get("inputs_note"):
        lines.append(f"输入说明　{result['inputs_note']}")
    weights = " / ".join(f"{DIM_LABELS[d]} w={result['weights'][d]:g}" for d in DIM_LABELS)
    lines.append(f"粗排权重　{weights}　粗排阈值 {result['coarse_pass_min']:g}")
    if not result["entries"]:
        lines.append("没有可排序的候选")
        return "\n".join(lines)

    recommended = [e for e in result["entries"] if e["executable"]]
    nonexec = [
        e
        for e in result["entries"]
        if not e["executable"] and e["gate"]["status"] == "pass" and e["coarse_pass"]
    ]
    excluded = [
        e
        for e in result["entries"]
        if not e["executable"] and not (e["gate"]["status"] == "pass" and e["coarse_pass"])
    ]
    lines.append("")
    lines.append(
        f"可估算候选（按 ROI 排序，共 {len(recommended)} 条；真实公告预算仅作背景，未计入收入；"
        f"数据类别 {result.get('data_class_label', result['data_class'])}；非利润门槛，亏损候选仍按同口径 ROI 列出）"
    )
    if not recommended:
        lines.append("　（无：没有同时通过门禁、粗排且可精算出 ROI 的候选）")
    for index, entry in enumerate(recommended, start=1):
        lines.extend(_candidate_block(entry, index))
    if nonexec:
        lines.append("")
        lines.append(
            "通过门禁与粗排但暂不可估算（缺成本待补 / 数量不可行 / ROI 无定义；不与可估算候选混排）"
        )
        for entry in nonexec:
            lines.extend(_candidate_block(entry, None))
    if excluded:
        lines.append("")
        lines.append("未进入推荐（不可混入）")
        for entry in excluded:
            lines.extend(_candidate_block(entry, None))
    return "\n".join(lines)


def _candidate_block(entry: dict, index: int | None) -> list[str]:
    head = (
        f"#{index}　{entry['candidate_id']}　{entry['ocid']}　轮次 {entry['round_id']} / 标段 {entry['lot_id']}"
        if index is not None
        else f"-　{entry['candidate_id']}　{entry['ocid']}　轮次 {entry['round_id']} / 标段 {entry['lot_id']}"
    )
    lines = [head]
    if entry["title"]:
        lines.append(f"　　标的　{entry['title']}")
    gate = entry["gate"]
    lines.append(f"　　门禁　{GATE_LABELS[gate['status']]}（{gate['reason_code']}）　{gate['reason']}")
    coarse = entry["coarse"]
    if coarse is not None:
        scores = "　".join(f"{DIM_LABELS[d]}={coarse['scores'][d]:g}" for d in DIM_LABELS)
        verdict = "通过粗排" if entry["coarse_pass"] else "未过粗排阈值"
        lines.append(f"　　粗排　加权 {coarse['weighted']:g}（{verdict}）　{scores}")
        for dim in DIM_LABELS:
            for reason in coarse["reasons"][dim]:
                lines.append(f"　　　· [{DIM_LABELS[dim]}] {reason}")
    model = entry["model"]
    if model is None:
        lines.append("　　模型　不适用（未过门禁或粗排，不精算）")
        return lines
    if model["status"] == "pending_inputs":
        lines.append(f"　　模型　待补项（pending_inputs）：{', '.join(model['missing'])}")
        lines.append(f"　　　　{model['note']}")
        return lines
    if model["status"] == "infeasible":
        qty = model["quantity"]
        lines.append(
            f"　　模型　不可执行（infeasible）：买家量 {qty['buyer_quantity']:g} / MOQ {qty['supplier_moq']:g}"
            f" / 采购量 {qty['purchase_quantity']:g}"
        )
        lines.append(f"　　　　{model['reason']}")
        return lines
    mid, low, high = model["scenario_mid"], model["scenario_low"], model["scenario_high"]
    cur = model["currency"]
    qty = model["quantity"]
    lines.append(
        f"　　模型　procurement_batch@1.0.0　"
        f"买家量 {qty['buyer_quantity']:g} / MOQ {qty['supplier_moq']:g}"
        f" / 采购量 {qty['purchase_quantity']:g} / 可售 {qty['sellable']:g}"
        + (f" / 未售余量 {qty['leftover_not_counted']:g}（不计收入）" if qty["leftover_not_counted"] else "")
    )
    lines.append(
        f"　　净收益　低 {_money(low['net'], cur)} – 中 {_money(mid['net'], cur)} – 高 {_money(high['net'], cur)}"
    )
    if mid["roi"] is None:
        lines.append(
            f"　　ROI　无定义（峰值现金 {_money(mid['peak_cash'], cur)} 非正，分母无效；不按 0 参与排序）"
        )
    else:
        lines.append(
            f"　　ROI　低 {low['roi']:.4f} – 中 {mid['roi']:.4f} – 高 {high['roi']:.4f}"
            f"（分母：{model['roi_denominator']}；中位峰值现金 {_money(mid['peak_cash'], cur)}）"
        )
    if mid["net"] < 0:
        lines.append(
            f"　　⚠ 亏损提示：净收益中位 {_money(mid['net'], cur)} < 0，该批按当前输入预期亏损"
            + (f"；区间下限低至 {_money(low['net'], cur)}" if low["net"] < mid["net"] else "")
            + "。仍按同口径 ROI 参与排序，非利润门槛，推进前需先消除亏损假设"
        )
    detail = model.get("confidence_detail") or {}
    basis_note = ""
    if detail.get("basis_by_key"):
        parts = [
            f"{basis} {len(keys)} 项" for basis, keys in detail["basis_by_key"].items()
        ]
        basis_note = f"（关键输入口径：{', '.join(parts)}）"
    lines.append(
        f"　　人工　{model['labor_hours']:g} 小时 × {model['labor_hourly_rate']:g} = {_money(model['labor_cost'], cur)}　"
        f"可信度 {model['confidence']}{basis_note}"
    )
    if model.get("item_source"):
        overrides = "；".join(f"{k}: {v}" for k, v in model["item_source"].items())
        lines.append(f"　　键级出处　{overrides}")
    return lines


STAGE_LABELS = {
    "demo": "待验证（仅粉丝兴趣）",
    "inquiry": "可进入询价",
    "blocked": "已停止（授权禁止）",
    "verify": "待核实（授权未明）",
    "no_demand": "缺需求证据（待补信号）",
}


def creator_report(result: dict, *, config_path: str, inputs_path: str) -> str:
    """路径 B 终端报告：分组与 A 相同（可估算 → 暂不可估算 → 未进入推荐）。"""

    lines = [
        f"博主定制产品排序　模型 {result['model_id']}　门禁 {result['rule_id']}@{result['rule_version']}",
        f"配置 {config_path}（版本 {result['config_version']}）　输入 {inputs_path}"
        f"（data_class={result['data_class']}，sha256 {result['inputs_sha256'][:16]}…）",
        f"证据 {result['evidence_source']}　评估时点 {result['evaluated_at']}　币种 {result['currency']}",
        f"信号时间边界　{result['signal_time_boundary']}",
    ]
    if result.get("inputs_note"):
        lines.append(f"输入说明　{result['inputs_note']}")
    weights = " / ".join(f"{DIM_LABELS[d]} w={result['weights'][d]:g}" for d in DIM_LABELS)
    lines.append(f"粗排权重　{weights}　粗排阈值 {result['coarse_pass_min']:g}")
    if not result["entries"]:
        lines.append("没有可排序的候选")
        return "\n".join(lines)

    recommended = [e for e in result["entries"] if e["executable"]]
    nonexec = [
        e for e in result["entries"]
        if not e["executable"] and e["gate"]["status"] == "pass" and e["coarse_pass"]
        and not e["no_demand_evidence"]
    ]
    excluded = [
        e for e in result["entries"]
        if not e["executable"] and not (
            e["gate"]["status"] == "pass" and e["coarse_pass"] and not e["no_demand_evidence"]
        )
    ]
    lines.append("")
    lines.append(
        f"可估算候选（按首批 ROI 排序，共 {len(recommended)} 条；收入 = 我们向博主的销售价，"
        f"不含粉丝零售价；数据类别 {result['data_class_label']}；非利润门槛，亏损候选仍按同口径 ROI 列出）"
    )
    if not recommended:
        lines.append("　（无：没有同时通过授权门禁、粗排且可精算出 ROI 的候选）")
    for index, entry in enumerate(recommended, start=1):
        lines.extend(_creator_block(entry, index))
    if nonexec:
        lines.append("")
        lines.append("通过门禁与粗排但暂不可估算（缺成本待补 / 数量不可行 / ROI 无定义；不与可估算候选混排）")
        for entry in nonexec:
            lines.extend(_creator_block(entry, None))
    if excluded:
        lines.append("")
        lines.append("未进入推荐（不可混入）")
        for entry in excluded:
            lines.extend(_creator_block(entry, None))
    return "\n".join(lines)


def _creator_block(entry: dict, index: int | None) -> list[str]:
    creator = entry["creator"]
    who = f"{entry['candidate_id']}　{creator['handle']}（{creator['platform']}，{creator['creator_id']}）"
    lines = [f"#{index}　{who}" if index is not None else f"-　{who}"]
    gate = entry["gate"]
    lines.append(
        f"　　门禁　{GATE_LABELS[gate['status']]}（{gate['reason_code']}）　{gate['reason']}　授权记录 {gate['evidence_ref']}"
    )
    lines.append(f"　　阶段　{STAGE_LABELS[entry['stage']]}：{entry['next_step']}")
    for skipped in entry["signals_not_counted"]:
        lines.append(
            f"　　　· [未计入] 信号 {skipped['evidence_ref']}（观察时点 {skipped['observed_at']}）：{skipped['reason']}"
        )
    coarse = entry["coarse"]
    scores = "　".join(f"{DIM_LABELS[d]}={coarse['scores'][d]:g}" for d in DIM_LABELS)
    verdict = "通过粗排" if entry["coarse_pass"] else "未过粗排阈值"
    lines.append(f"　　粗排　加权 {coarse['weighted']:g}（{verdict}）　{scores}")
    for dim in DIM_LABELS:
        for reason in coarse["reasons"][dim]:
            lines.append(f"　　　· [{DIM_LABELS[dim]}] {reason}")
    model = entry["model"]
    if model is None:
        if entry["no_demand_evidence"]:
            lines.append("　　模型　不估算：没有需求证据（受众信号数 0 且无博主确认），身份与供给适配分不得充当需求")
        else:
            lines.append("　　模型　不适用（未过门禁或粗排，不精算）")
        return lines
    if model["status"] == "pending_inputs":
        lines.append(f"　　模型　待补项（pending_inputs）：{', '.join(model['missing'])}")
        lines.append(f"　　　　{model['note']}")
        return lines
    if model["status"] == "infeasible":
        qty = model["quantity"]
        lines.append(
            f"　　模型　不可执行（infeasible）：首批数量 {qty['creator_quantity']:g} / MOQ {qty['supplier_moq']:g}"
            f" / 生产量 {qty['production_quantity']:g}"
        )
        lines.append(f"　　　　{model['reason']}")
        return lines
    mid, low, high = model["scenario_mid"], model["scenario_low"], model["scenario_high"]
    cur = model["currency"]
    qty = model["quantity"]
    lines.append(
        f"　　首批（creator_product@1.0.0）　博主首批数量 {qty['creator_quantity']:g} / MOQ {qty['supplier_moq']:g}"
        f" / 生产量 {qty['production_quantity']:g} / 交付 {qty['delivered']:g}"
        + (f" / 余量 {qty['leftover_not_counted']:g}（不计收入）" if qty["leftover_not_counted"] else "")
    )
    lines.append(
        f"　　净收益　低 {_money(low['net'], cur)} – 中 {_money(mid['net'], cur)} – 高 {_money(high['net'], cur)}"
    )
    if mid["roi"] is None:
        lines.append(
            f"　　ROI　无定义（峰值现金 {_money(mid['peak_cash'], cur)} 非正，分母无效；不按 0 参与排序）"
        )
    else:
        lines.append(
            f"　　ROI　低 {low['roi']:.4f} – 中 {mid['roi']:.4f} – 高 {high['roi']:.4f}"
            f"（分母：{model['roi_denominator']}；中位峰值现金 {_money(mid['peak_cash'], cur)}）"
        )
    collect = model["collection_assumption"]
    lines.append(
        f"　　回款假设　交付后 {collect['collection_days_after_delivery']} 天；{collect['terms']}"
        f"（{collect['note']}）"
    )
    if mid["net"] < 0:
        lines.append(
            f"　　⚠ 亏损提示：净收益中位 {_money(mid['net'], cur)} < 0，首批按当前输入预期亏损"
            + (f"；区间下限低至 {_money(low['net'], cur)}" if low["net"] < mid["net"] else "")
            + "。仍按同口径 ROI 参与排序，非利润门槛，推进前需先消除亏损假设"
        )
    detail = model.get("confidence_detail") or {}
    basis_note = ""
    if detail.get("basis_by_key"):
        parts = [f"{basis} {len(keys)} 项" for basis, keys in detail["basis_by_key"].items()]
        basis_note = f"（关键输入口径：{', '.join(parts)}）"
    lines.append(
        f"　　人工　{model['labor_hours']:g} 小时 × {model['labor_hourly_rate']:g} = {_money(model['labor_cost'], cur)}　"
        f"可信度 {model['confidence']}{basis_note}"
    )
    if model.get("item_source"):
        overrides = "；".join(f"{k}: {v}" for k, v in model["item_source"].items())
        lines.append(f"　　键级出处　{overrides}")
    restock = model["restock"]
    if restock["status"] == "off":
        lines.append(f"　　补货　{restock['note']}")
    elif restock["status"] == "pending_inputs":
        lines.append(
            f"　　补货　已启用但待补：{', '.join(restock['missing'])}；{restock['note']}"
        )
    elif restock["status"] == "infeasible":
        lines.append(f"　　补货　不可执行：{restock['reason']}")
    else:
        combined = model["with_restock"]
        lines.append(
            f"　　补货情景（独立假设；{restock['cost_scope']}）　数量 {restock['quantity']:g}"
            f"　收入 {_money(restock['revenue'], cur)}"
            f"　生产 {_money(restock['production_cost'], cur)} + 履约 {_money(restock['fulfillment_cost'], cur)}"
            f" + 税费 {_money(restock['tax'], cur)} + 跟单人工 {restock['ops_labor_hours']:g} 小时 × "
            f"{restock['labor_hourly_rate']:g} = {_money(restock['labor_cost'], cur)}"
        )
        lines.append(
            f"　　　补货净收益 {_money(restock['net'], cur)}　ROI {restock['roi']:.4f}"
            f"　可信度 {restock['confidence']}　口径 {restock['basis_label']}　出处 {restock['source']}"
        )
        lines.append(
            f"　　　含补货合并　净收益低 {_money(combined['scenario_low']['net'], cur)} – 中 "
            f"{_money(combined['scenario_mid']['net'], cur)} – 高 {_money(combined['scenario_high']['net'], cur)}"
            f"　合并峰值现金 {_money(combined['scenario_mid']['peak_cash'], cur)}"
            f"　ROI 中位 {combined['scenario_mid']['roi']:.4f}；{combined['peak_cash_basis']}"
        )
    return lines


# ---------------------------------------------------------------- 人工验证（M3.1）


def _yes_no(flag) -> str:
    return "是" if flag else "否"


def validation_opened(task: dict, *, created: bool, config_path: str) -> str:
    origin = json.loads(task["origin"])
    model_status = origin["model_status"]
    model_line = "未建模（粗排未过）" if model_status is None else model_status
    if origin["model_missing"]:
        model_line += f"（待补：{', '.join(origin['model_missing'])}；允许先询价）"
    lines = [
        (
            f"已新建验证任务 #{task['task_id']}：{KIND_LABELS[task['kind']]}　{task['candidate_id']}"
            if created
            else f"已有未关闭任务 #{task['task_id']}：{KIND_LABELS[task['kind']]}　"
                 f"{task['candidate_id']}（未重复创建）"
        ),
        _line("负责人", f"{task['owner']}　打开 {task['opened_at']}　期限 {task['due_at']}"),
        _line("关键疑问", task["question"]),
        _line("来源", f"{task['source']}　输入 {task['inputs_path']}"),
        _line("版本", f"配置 {config_path}（{task['config_version']}）　{task['model_id']}　"
                     f"{task['rule_id']}@{task['rule_version']}　输入 sha256 {task['inputs_sha256'][:12]}…"),
        _line("数据性质", DATA_CLASS_LABELS[task["data_class"]]),
        _line("门禁", f"{origin['gate']['status']}（{origin['gate']['reason_code']}）　"
                     f"粗排 {origin['coarse_weighted']:.4f}　评估 {task['evaluated_at']}"),
        _line("模型", model_line),
    ]
    return "\n".join(lines)


def validation_list(items, *, status_filter: str, reference_at: str) -> str:
    lines = [f"验证任务（筛选：{status_filter}）共 {len(items)} 条　参照时点 {reference_at}"]
    if not items:
        lines.append("（无匹配验证任务）")
    for task, state in items:
        overdue = "　⚠ 已逾期未关闭" if state["overdue"] else ""
        lines += [
            "",
            f"任务 #{task['task_id']} [{KIND_LABELS[task['kind']]}] {task['candidate_id']}"
            f"　{state['state_label']}{overdue}",
            _line("负责人", f"{task['owner']}　期限 {task['due_at']}　{DATA_CLASS_LABELS[task['data_class']]}"),
            _line("关键疑问", task["question"]),
        ]
    return "\n".join(lines)


def _quantity_text(quote: dict) -> str:
    if quote["quantity_range"] is not None:
        low, high = quote["quantity_range"]
        return f"{low:g}–{high:g}"
    return f"{quote['quantity']:g}" if quote["quantity"] is not None else UNKNOWN


def _gate_evidence(gate: dict) -> str:
    """A 的门禁证据是已入库的引用字典列表（走 JSON 文本分支），B 是单个引用字符串。"""

    refs = gate.get("evidence_refs")
    if isinstance(refs, list):
        return _format_refs(json.dumps(refs, ensure_ascii=False))
    return gate.get("evidence_ref") or UNKNOWN


def validation_recorded(result: dict, event: dict, task: dict, state: dict) -> str:
    label = TYPE_LABELS[event["type"]]
    if result["action"] == "duplicate":
        head = f"重复事件 {event['event_id']}（{label}）已存在且内容一致：忽略，未改动任务 #{task['task_id']}"
    else:
        head = f"已记录 事件 #{result['event_seq']} {event['event_id']}（{label}，{event['at']}）"
    lines = [
        head,
        f"任务 #{task['task_id']}　{STATUS_LABELS[task['status']]}（{TASK_OUTCOME_LABELS[task['outcome']]}）　"
        f"当前状态：{state['state_label']}",
    ]
    # 回执写明本事件绑定的是哪条报价：多任务并行时不靠人记
    bound = event["quote_event_id"] if event["type"] == "advance" else (
        event["event_id"] if event["type"] == "quote" else None
    )
    if bound is not None:
        quote = next((q for q in state["quotes"] if q["event_id"] == bound), None)
        if quote is not None:
            if quote["valid"]:
                verdict = "有效·" + ("按时" if quote["on_time"] else "超期")
            else:
                verdict = "无效（" + "；".join(quote["gaps"]) + "）"
            lines.append(f"绑定报价：{bound}　{verdict}　原报价 {quote['evidence_ref']}")
    return "\n".join(lines)


def validation_detail(task: dict, events: list, state: dict, *, config_path: str) -> str:
    origin = json.loads(task["origin"])
    overdue = "　⚠ 已逾期未关闭" if state["overdue"] else ""
    lines = [
        f"验证任务 #{task['task_id']} [{KIND_LABELS[task['kind']]}] {task['candidate_id']}"
        f"　{STATUS_LABELS[task['status']]}（{TASK_OUTCOME_LABELS[task['outcome']]}）{overdue}",
        _line("当前状态", state["state_label"]),
        _line("负责人", f"{task['owner']}　打开 {task['opened_at']}　期限 {task['due_at']}"),
        _line("关键疑问", task["question"]),
        _line("数据性质", DATA_CLASS_LABELS[task["data_class"]]),
        _line("候选数量", f"{task['demand_quantity']:g}" if task["demand_quantity"] is not None else UNKNOWN),
        _line("来源", f"{task['source']}　输入 {task['inputs_path']}（sha256 {task['inputs_sha256']}）"),
        _line("版本", f"{config_path}（{task['config_version']}）　{task['model_id']}　"
                     f"{task['rule_id']}@{task['rule_version']}　评估 {task['evaluated_at']}"),
        _line("门禁", f"{origin['gate']['status']}（{origin['gate']['reason_code']}）{origin['gate']['reason']}"),
        _line("证据", _gate_evidence(origin["gate"])),
    ]
    if origin.get("next_step"):
        lines.append(_line("M2 下一步", origin["next_step"]))
    if task["status"] == "closed":
        lines.append(_line("关闭", f"事件 {task['closing_event_id']}（记录于 {task['closed_at']}）"))

    lines.append("")
    lines.append(f"买家确认：{_yes_no(state['confirmation'] is not None)}")
    confirmation = state["confirmation"]
    if confirmation is not None:
        lines += [
            _line("确认人", f"{confirmation['by']}（{ROLE_LABELS[confirmation['role']]}）　"
                            f"{confirmation['organization']}　{confirmation['at']}"),
            _line("规格数量", f"{confirmation['spec']}　数量 {confirmation['quantity']:g}"),
            _line("确认证据", confirmation["evidence_ref"]),
            _line("报价时限", f"确认后至 {state['quote_deadline_at']}"),
        ]
    lines.append(
        f"供应商报价：{state['quote_count']} 条，有效 {state['valid_quote_count']} 条"
        "（报价不自动构成确认或推进）"
    )
    for quote in state["quotes"]:
        if quote["valid"]:
            timing = "按时" if quote["on_time"] else "超期"
            verdict = f"有效·{timing}"
        else:
            verdict = "无效"
        # 无效报价也如实显示已给出的字段，缺口单列
        price = (
            f"{quote['unit_price']:g} {quote['currency']}"
            if quote["unit_price"] is not None and quote["currency"] is not None
            else UNKNOWN
        )
        terms = quote["delivery_terms"] or UNKNOWN
        lines += [
            f"  - {quote['event_id']}　{quote['supplier']}　{verdict}　{quote['at']}",
            _line("规格数量", f"{quote['spec']}　数量 {_quantity_text(quote)}", "      "),
            _line("价格", price, "      "),
            _line("交付条款", terms, "      "),
            _line("原报价", quote["evidence_ref"], "      "),
        ]
        if quote["moq"] is not None or quote["valid_until"] is not None:
            moq = f"MOQ {quote['moq']:g}" if quote["moq"] is not None else "MOQ 未给出"
            lines.append(_line("MOQ/有效期", f"{moq}　有效期至 {quote['valid_until'] or '未给出'}", "      "))
        if quote["gaps"]:
            lines.append(_line("缺口", "；".join(quote["gaps"]), "      "))
    advancement = state["advancement"]
    if advancement is None:
        lines.append("买家推进：否")
    else:
        timing = {True: "按时推进", False: "超期推进（单列）", None: UNKNOWN}[state["advancement_on_time"]]
        lines += [
            f"买家推进：{ACTION_LABELS[advancement['action']]}（{timing}）",
            _line("推进人", f"{advancement['by']}（{ROLE_LABELS[advancement['role']]}）　"
                            f"{advancement['organization']}　{advancement['at']}", "  "),
            _line("对应报价", advancement["quote_event_id"], "  "),
            _line("推进证据", advancement["evidence_ref"], "  "),
        ]
    demo = state["demo"]
    if demo is not None:
        if demo["openable"]:
            demo_line = f"可打开（sha256 {demo['file_sha256']} 一致）"
        else:
            demo_line = f"打不开：{demo['problem']}"
        lines += ["", f"Demo：{demo['title']}　{demo['file']}　{demo_line}"]

    lines += ["", f"事件时间线（共 {len(events)} 条，按发生时刻）"]
    for event in events:
        lines.append(
            f"  #{event['_seq']} {event['at']}　{TYPE_LABELS[event['type']]}　{event['by']}"
            f"（{ROLE_LABELS[event['role']]}）　{event['event_id']}　证据 {event['evidence_ref']}"
        )
    return "\n".join(lines)


BUCKET_LABELS = {
    "success": "限时有效报价且买家推进", "late_advance": "超期推进（单列）", "only_quote": "只有报价",
    "no_quote": "无有效报价",
}
DETAIL_LABELS = {"success": "成功", "late_advance": "超期推进", "only_quote": "只有报价", "no_quote": "无报价"}
NO_QUOTE_LABELS = {"none": "无报价", "invalid": "报价无效或不足", "late": "报价超期"}


def _rate_line(label: str, block: dict, indent: str = "") -> str:
    numerator, denominator, rate = block["numerator"], block["denominator"], block["rate"]
    value = "暂无数据" if rate is None else f"{rate:.2%}"
    return f"{indent}{_pad(label, LABEL_WIDTH)}{numerator}/{denominator}　{value}"


def _summary_row(label: str, row: dict) -> str:
    return (
        f"  {_pad(label, 24)}线索 {row['leads']}　观察期已满 {row['matured']}　确认 {row['confirmed']}"
        f"　已联系 {row['contacted']}　报价分母 {row['quote_denominator']}　成功 {row['success']}"
    )


def _lead_status(row: dict) -> str:
    quote = row["quote"]
    if quote["status"] == "bucketed":
        if quote["bucket"] == "no_quote":
            chains = [c for c in quote["chains"] if c["status"] == "bucketed"]
            sub = next((NO_QUOTE_LABELS[c["no_quote_reason"]] for c in chains if "no_quote_reason" in c), "")
            return f"无报价·{sub}" if sub else "无报价"
        return DETAIL_LABELS[quote["bucket"]]
    if not row["matured"]:
        return "观察期未满"
    if quote["status"] == "immature":
        return "报价时限未满"
    if not row["task_ids"]:
        return "无人跟进"
    return "已联系未确认" if row["contacted"] else "已建任务未联系"


def metrics_report(result: dict) -> str:
    batch, counts, pool = result["batch"], result["counts"], result["pool"]
    filters = [
        f"{name}={value}" for name, value in (
            ("来源筛选", batch["source_filter"]), ("配置版本筛选", batch["config_version_filter"]),
        ) if value is not None
    ]
    inputs_line = (
        f"{batch['inputs_path']}　sha256 {batch['inputs_sha256'][:12]}…　数据性质 "
        f"{DATA_CLASS_LABELS[batch['data_class']]}"
        if batch["inputs_path"] else "无运营输入文件：每条入池需求记为一条线索"
    )
    lines = [
        "核心指标复算（按入池批次；同一清单与参数结果不变）",
        _line("批次标识", batch["sha256"]),
        _line(
            "批次",
            f"来源 {batch['source_connector']}　配置 {batch['config_path']}（{batch['config_version']}）"
            f"　{batch['model_id']}" + (f"　{'　'.join(filters)}" if filters else ""),
        ),
        _line(
            "入池范围",
            f"{batch['pooled_from']} 至 {batch['pooled_to']}（含端点）　成员实际首次入池 "
            f"{result['pooled_range']['first'] or '—'} 至 {result['pooled_range']['last'] or '—'}",
        ),
        _line(
            "口径",
            f"{DATA_CLASS_LABELS[batch['data_class']]}　观察期 {batch['observation_hours']}h（自首次入池起算）"
            f"　报价时限 {batch['quote_hours']}h（自每项需求首次可见的合格确认起算）　截止 {batch['cutoff']}",
        ),
    ]
    if batch["pooled_at"] is not None:
        lines.append(_line("首次入池", f"运营文件入池时点 {batch['pooled_at']}"))
    if batch["merge_path"]:
        lines.append(_line("跨来源映射", f"{batch['merge_path']}　sha256 {batch['merge_sha256'][:12]}…"))
    lines.append(_line("运营输入", inputs_line))
    if pool is not None:
        lines.append(_line(
            "入池证据",
            f"截止前可见 {pool['visible_evidence_rows']} 条，归并为 {pool['demands']} 项需求"
            f"（observed_at 与 release_date 均不晚于截止）　来源 {'、'.join(pool['sources']) or '无'}",
        ))
        binding = result["evidence_binding"]
        lines.append(_line(
            "证据绑定",
            f"{DATA_CLASS_LABELS[batch['data_class']]}　证据清单 sha256 {pool['sha256'][:16]}…　依据："
            + ("操作人白名单，逐条核对原文 sha256" if binding["basis"].startswith("operator")
               else "无白名单，整批视为模拟材料")
            + (f"　白名单内截止前不可见 {binding['listed_not_visible']} 条" if binding["listed_not_visible"] else ""),
        ))
    lines += [
        _line(
            "线索",
            f"共 {counts['leads']} 条：观察期已满 {counts['matured']}、未满 {counts['immatured']}；"
            f"不属本批：入池时间在范围外 {counts['outside_window']}、其他来源 {counts['source']}、"
            f"其他配置版本 {counts['config_version']}；排除：候选未入池 {counts['excluded_candidates']}、"
            f"绑不到线索的任务 {counts['excluded_tasks_unbound']}、截止后打开的任务 {counts['excluded_tasks_opened_after_cutoff']}、"
            f"其他数据性质任务 {counts['excluded_tasks_other_data_class']}",
        ),
        _line("事件", f"截止前可见 {counts['events_visible']} 条（业务发生与系统记录均不晚于截止）"),
        "",
        _rate_line("买家需求确认率", result["confirmation"]),
        _rate_line("已联系确认率", result["contacted_confirmation"], indent="  "),
        _rate_line("限时有效报价率", result["quote"]),
        "  " + _pad("分桶", LABEL_WIDTH) + "　".join(
            f"{BUCKET_LABELS[b]} {result['quote']['buckets'][b]}" for b in BUCKETS
        ) + f"　时限未满 {result['quote']['immature']}",
    ]
    for name, key, label_key in (
        ("按来源", "by_source", "source"), ("按配置版本", "by_config_version", "config_version"),
    ):
        lines.append(f"{name}：")
        lines += [_summary_row(row[label_key], row) for row in result[key]] or ["  （无）"]
    lines += ["", f"明细（每条线索一行，共 {len(result['leads'])} 条；理由说明它落在哪个分子分母）"]
    for row in result["leads"]:
        lead = (
            "/".join(str(row[k]) for k in ("ocid", "lot_id") if row[k] is not None)
            if row["ocid"] is not None else f"{row['round_id']}/{row['lot_id']}"
        )
        if row["ocids"] and len(row["ocids"]) > 1:
            lead += "（合并 " + "、".join(row["ocids"]) + "）"
        if row["aliases"]:
            lead += "（映射 " + "、".join(row["aliases"]) + "）"
        if row["lot_id"] != "*" and not row["lot_verified"]:
            lead += "（标段未经证据核对，并入整包线索）"
        lines.append(
            f"  {_pad(_lead_status(row), 20)}[{row['source']}] {lead}"
            f"　入池 {row['first_pooled_at']}　任务 {('/'.join(map(str, row['task_ids']))) or '无'}　{row['reason']}"
        )
    for item in result["excluded"]["candidates"]:
        lines.append(f"  排除候选 {item['candidate_id']}（{item['ocid']}）：{item['reason']}")
    for item in result["excluded"]["tasks_unbound"]:
        lines.append(f"  排除任务 #{item['task_id']}（{item['candidate_id']}）：范围键 {item['scope_key']} 没有对应线索")
    return "\n".join(lines)
