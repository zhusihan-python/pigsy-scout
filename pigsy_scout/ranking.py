"""M2.2 跨境小批量采购排序（仅路径 A，最小采购切片）。

数据边界：
- 硬规则门禁复用 M2.1：对候选声明的 (source, ocid, round_id, lot_id)，在评估时点按
  “截至评估时点已知”口径重算截止时间规则；只有 outcome == pass 的候选可进入推荐。
  过期（reject）与待核实（verify）一律不混入推荐；范围不匹配也不进入推荐。
  排序是只读命令：不写 rule_decisions、不触碰核实任务。
- 排序与模型的运营输入来自显式声明数据类别的输入文件：`data_class` 为 `simulated`
  （验收夹具）或 `operational`（运营录入），二者都必须显式标注，输出保留原类别；
  真实公告预算（evidence.amount）只作背景展示，绝不自动充当收入或成本。
  缺任何关键成本 → 只给待补项，不出 ROI 数字。

粗排四维（0–1 分，权重可配）：
- demand_intensity      需求强度：买家数量已知(0.5) + 买家明确请求(0.5)
- payer_identifiability 付款方可识别性：来自截至评估时点最新的入池证据 buyer 字段，
                        id+name=1.0，仅其一=0.6，都没有=0.0
- supply_fit            国内供给适配：运营按配置里的 supply_fit_scores 给出类别映射
- verify_cost           核实成本：score = max(0, 1 - estimated_hours / 20)；未知按中性 0.5 计

加权分 = Σ w_i·s_i / Σ w_i。粗排阈值 coarse_pass_min（默认 0.5）。

净收益模型（procurement_batch@1.0.0，整批同币种）：
- 买家数量只取自 demand.buyer_quantity（单一可信来源）；供应方 MOQ 是独立必填输入，
  未知 MOQ 不得视为已满足。采购量 Q 缺省 max(买家量, MOQ)；Q 低于买家量（不足以履约）
  或低于 MOQ（违反起订约束）时状态为 infeasible，不可作为可估算整批候选。
  可售量 S = min(买家量, Q)；未售余量 L = Q - S 不计收入，单独列出。
- 收入 = S × 售价；成本项 = 采购(按 Q) + 运费(按 Q) + 包装(按 S) + 税费(按收入) +
  打样 + 人工(小时×时薪) + 其他固定，全部同一币种。
- 净收益区间：售价取 [低, 高]、运费取 [低, 高] 组合出净收益低/高；中位用中点值。
- ROI = 净收益 ÷ 峰值现金占用；分母明示为“峰值现金占用”，假设全部现金成本
  （含税费）先于回款支付。峰值现金 <= 0 时 ROI 无定义（None），与缺成本候选同组，
  绝不按 ROI=0 混入亏损候选排序。
- 可信度：逐个关键输入取自己的 basis（procurement.item_basis 键级覆盖优先于节级缺省），
  tentative 计数 0 → 高；1–3 → 中；>3 → 低。null 的语义：数值键一律“待补”，
  仅两类例外：purchase_quantity（缺省 = max(买家量, MOQ)）与区间端点
  sell_price_low/high、freight_low/high（回退到点估计，区间退化为点）。
  other_fixed_cost 显式 null 为“额外费用未知”→ 待补；显式 0 才是“已知为零”。
  estimated_hours 为 null 时核实成本按中性 0.5 计。
- 买家数量单一来源是 demand.buyer_quantity；procurement 里若重复给出 buyer_quantity，
  必须与 demand 一致，否则整个文件报错（不静默忽略）。
- 所有模型输出必须为有限数：输入本身有限但相乘溢出时报错，不输出 NaN/Inf。
- 每节输入须带 basis（reported / historical / tentative）与 source 出处；
  procurement 支持 item_basis / item_source 键级覆盖，价、运费、MOQ 等可各有出处。
- 粗排不过阈值的候选不进入精算：不建模型、不出数字，只留粗排理由与缺口。
"""

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path

from . import ocds, rules

MODEL_ID = "procurement_batch"
MODEL_VERSION = "1.0.0"
CREATOR_MODEL_ID = "creator_product@1.0.0"  # M2.3 路径 B，实现在 creator.py
MODEL_IDS = (f"{MODEL_ID}@{MODEL_VERSION}", CREATOR_MODEL_ID)

# 门禁状态在被拦下组内的先后：待核实 > 明确淘汰/禁止 > 范围不符或无证据
GATE_ORDER = {"pass": 0, "verify": 1, "reject": 2, "scope_mismatch": 3, "unknown_ocid": 3}

DIMENSIONS = ("demand_intensity", "payer_identifiability", "supply_fit", "verify_cost")

BASIS_VALUES = ("reported", "historical", "tentative")
BASIS_LABELS = {"reported": "实报", "historical": "历史", "tentative": "暂定"}

DATA_CLASSES = ("simulated", "operational")
DATA_CLASS_LABELS = {"simulated": "模拟验收夹具", "operational": "运营录入"}

# 进入净收益模型的关键输入；buyer_quantity 只取自 demand（单一可信来源），
# supplier_moq 必填：未知 MOQ 不得视为已满足。
REQUIRED_KEYS = (
    "buyer_quantity",
    "supplier_moq",
    "sell_price_per_unit",
    "unit_purchase_cost",
    "freight_per_unit",
    "packaging_per_unit",
    "tax_rate",
    "sampling_cost",
    "ops_labor_hours",
    "labor_hourly_rate",
)

# procurement 允许键级覆盖 basis / source 的键
PROCUREMENT_KEYS = (
    "supplier_moq",
    "purchase_quantity",
    "sell_price_per_unit",
    "sell_price_low",
    "sell_price_high",
    "unit_purchase_cost",
    "packaging_per_unit",
    "freight_per_unit",
    "freight_low",
    "freight_high",
    "tax_rate",
    "sampling_cost",
    "ops_labor_hours",
    "labor_hourly_rate",
    "other_fixed_cost",
)

# 可带上下限区间的键：要求 low <= center <= high
RANGE_KEYS = (("sell_price_low", "sell_price_per_unit", "sell_price_high"),
              ("freight_low", "freight_per_unit", "freight_high"))


class RankingError(Exception):
    """排序输入文件不合规或候选数据无法使用。"""


@dataclass(frozen=True)
class RankingConfig:
    """configs 里可选 ranking 段的解析结果。"""

    model_id: str
    inputs: str  # 默认输入文件路径，可被 --inputs 覆盖
    weights: dict[str, float]
    supply_fit_scores: dict[str, float]
    coarse_pass_min: float


def load_inputs(path: str) -> dict:
    """读取并校验模拟采购输入文件。任何结构问题整体报错。"""

    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise RankingError(f"读不了排序输入文件 {path}：{exc.strerror or exc}") from None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RankingError(f"{path} 不是合法 JSON：{exc}") from None
    if not isinstance(raw, dict):
        raise RankingError(f"{path} 应为 JSON 对象")

    data_class = raw.get("data_class")
    if data_class not in DATA_CLASSES:
        raise RankingError(
            f"{path} 的 data_class 必须显式声明为 {' / '.join(DATA_CLASSES)} 之一"
            f"（simulated=验收夹具，operational=运营录入），实际为 {data_class!r}"
        )
    currency = raw.get("currency")
    if not isinstance(currency, str) or not currency.strip():
        raise RankingError(f"{path} 缺少非空 currency：本模型同一批只用一种币种")
    candidates = raw.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RankingError(f"{path} 的 candidates 应为非空数组")

    seen = set()
    for index, cand in enumerate(candidates, start=1):
        where = f"{path} 的 candidates[{index}]"
        if not isinstance(cand, dict):
            raise RankingError(f"{where} 应为对象")
        for key in ("candidate_id", "ocid", "round_id", "lot_id"):
            value = cand.get(key)
            if not isinstance(value, str) or not value.strip():
                raise RankingError(f"{where}.{key} 应为非空字符串")
        cid = cand["candidate_id"]
        if cid in seen:
            raise RankingError(f"{path} 重复的 candidate_id：{cid}")
        seen.add(cid)
        demand = cand.get("demand")
        if not isinstance(demand, dict):
            raise RankingError(f"{where}.demand 应为对象")
        supply = cand.get("supply_fit")
        if not isinstance(supply, dict):
            raise RankingError(f"{where}.supply_fit 应为对象")
        verify = cand.get("verify_cost")
        if not isinstance(verify, dict):
            raise RankingError(f"{where}.verify_cost 应为对象")
        procurement = cand.get("procurement")
        if procurement is not None and not isinstance(procurement, dict):
            raise RankingError(f"{where}.procurement 应为对象或 null（null 表示全部成本待补）")
        for section, keys in (
            ("demand", ("buyer_quantity", "explicit_request")),
            ("supply_fit", ("category",)),
            ("verify_cost", ("estimated_hours",)),
        ):
            if keys[0] not in cand[section]:
                raise RankingError(f"{where}.{section} 缺少字段：{keys[0]}")
        _check_number(cand["demand"], "buyer_quantity", f"{where}.demand", positive=True)
        if "explicit_request" not in cand["demand"]:
            raise RankingError(f"{where}.demand 缺少字段：explicit_request")
        if not isinstance(cand["demand"]["explicit_request"], bool):
            raise RankingError(f"{where}.demand.explicit_request 应为布尔值")
        category = cand["supply_fit"]["category"]
        if not isinstance(category, str) or not category.strip():
            raise RankingError(f"{where}.supply_fit.category 应为非空字符串")
        _check_number(cand["verify_cost"], "estimated_hours", f"{where}.verify_cost")
        _check_basis_source(cand["demand"], f"{where}.demand")
        _check_basis_source(cand["supply_fit"], f"{where}.supply_fit")
        _check_basis_source(cand["verify_cost"], f"{where}.verify_cost")
        if procurement is not None:
            _check_procurement(procurement, f"{where}.procurement", currency)
            if "buyer_quantity" in procurement and (
                procurement["buyer_quantity"] != cand["demand"].get("buyer_quantity")
            ):
                raise RankingError(
                    f"{where}.procurement.buyer_quantity={procurement['buyer_quantity']!r} "
                    f"与 demand.buyer_quantity={cand['demand'].get('buyer_quantity')!r} 不一致："
                    "买家数量只以 demand.buyer_quantity 为准"
                )

    return {
        "data_class": data_class,
        "currency": currency.strip(),
        "note": raw.get("note") if isinstance(raw.get("note"), str) else None,
        "candidates": candidates,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def _check_number(container: dict, key: str, where: str, *, positive=False) -> None:
    value = container.get(key)
    if value is None:
        return  # null = 待补（仅 purchase_quantity 例外：缺省 max(买家量, MOQ)）
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RankingError(f"{where}.{key} 应为数字或 null")
    if not math.isfinite(value):
        raise RankingError(f"{where}.{key} 必须是有限数，不能是 NaN 或无穷")
    if positive and value <= 0:
        raise RankingError(f"{where}.{key} 应为正数")
    if not positive and value < 0:
        raise RankingError(f"{where}.{key} 不应为负数")


def _check_basis_source(section: dict, where: str) -> None:
    basis = section.get("basis")
    if basis not in BASIS_VALUES:
        raise RankingError(
            f"{where}.basis 应为 {' / '.join(BASIS_VALUES)} 之一，实际为 {basis!r}"
        )
    source = section.get("source")
    if not isinstance(source, str) or not source.strip():
        raise RankingError(f"{where}.source 应为非空字符串（输入出处）")


def _check_procurement(procurement: dict, where: str, currency: str) -> None:
    for key in PROCUREMENT_KEYS:
        _check_number(procurement, key, where)
    _check_basis_source(procurement, where)
    listed_currency = procurement.get("currency")
    if listed_currency is not None and listed_currency != currency:
        raise RankingError(
            f"{where}.currency 为 {listed_currency!r}，与文件币种 {currency!r} 不一致："
            "本模型同一批只用一种币种"
        )
    tax = procurement.get("tax_rate")
    if tax is not None and not 0 <= tax <= 1:
        raise RankingError(f"{where}.tax_rate 应为 0–1 的比率")
    for low_key, center_key, high_key in RANGE_KEYS:
        low_v, center_v, high_v = (
            procurement.get(low_key),
            procurement.get(center_key),
            procurement.get(high_key),
        )
        if low_v is not None and center_v is not None and low_v > center_v:
            raise RankingError(f"{where} 区间反转：{low_key}={low_v!r} 大于 {center_key}={center_v!r}")
        if center_v is not None and high_v is not None and high_v < center_v:
            raise RankingError(f"{where} 区间反转：{high_key}={high_v!r} 小于 {center_key}={center_v!r}")
        if low_v is not None and high_v is not None and low_v > high_v:
            raise RankingError(f"{where} 区间反转：{low_key}={low_v!r} 大于 {high_key}={high_v!r}")
    for map_key, allowed in (
        ("item_basis", BASIS_VALUES),
        ("item_source", None),
    ):
        overrides = procurement.get(map_key)
        if overrides is None:
            continue
        if not isinstance(overrides, dict):
            raise RankingError(f"{where}.{map_key} 应为对象或缺省")
        for key, value in overrides.items():
            if key not in PROCUREMENT_KEYS:
                raise RankingError(f"{where}.{map_key} 引用未知键：{key!r}")
            if allowed is not None and value not in allowed:
                raise RankingError(
                    f"{where}.{map_key}.{key} 应为 {' / '.join(allowed)} 之一，实际为 {value!r}"
                )
            if allowed is None and (not isinstance(value, str) or not value.strip()):
                raise RankingError(f"{where}.{map_key}.{key} 应为非空字符串（出处）")


# ---------------------------------------------------------------- 硬规则门禁


@dataclass(frozen=True)
class GateResult:
    status: str  # pass | reject | verify | scope_mismatch
    reason_code: str
    reason: str
    evidence_refs: tuple[dict, ...]


def gate_candidate(
    *, source: str, candidate: dict, evidence_rows, evaluated_at, rule_version: str
) -> GateResult:
    """在评估时点对该候选声明的轮次/标段重算 M2.1 截止时间规则。只读，不落库。"""

    drafts = rules.evaluate_process_deadline(
        source=source,
        ocid=candidate["ocid"],
        evidence_rows=evidence_rows,
        evaluated_at=evaluated_at,
        rule_version=rule_version,
    )
    match = next(
        (
            d
            for d in drafts
            if d.round_id == candidate["round_id"] and d.lot_id == candidate["lot_id"]
        ),
        None,
    )
    if match is None:
        available = sorted({(d.round_id, d.lot_id) for d in drafts})
        return GateResult(
            status="scope_mismatch",
            reason_code="scope_mismatch",
            reason=(
                f"候选声明的轮次/标段 ({candidate['round_id']}, {candidate['lot_id']}) "
                f"与规则评估范围不符；可用范围：{available}"
            ),
            evidence_refs=(),
        )
    refs = tuple(ref.to_dict() for ref in match.evidence_refs)
    if match.outcome == "pass":
        return GateResult("pass", match.reason_code, match.reason, refs)
    label = "已过截止" if match.outcome == "reject" else "待核实"
    return GateResult(
        match.outcome,
        match.reason_code,
        f"硬规则未通过（{label}）：{match.reason}",
        refs,
    )


# ---------------------------------------------------------------- 粗排四维


def latest_eligible_evidence(evidence_rows, evaluated_at):
    """截至评估时点已知的最新一条入池证据（用于付款方可识别性）。"""

    eligible = [
        row
        for row in evidence_rows
        if rules.parse_utc_timestamp(row["observed_at"]) <= evaluated_at
        and rules.parse_utc_timestamp(row["release_date"]) <= evaluated_at
    ]
    if not eligible:
        return None
    return max(
        eligible,
        key=lambda row: (
            rules.parse_utc_timestamp(row["release_date"]),
            row["release_id"],
        ),
    )


def score_demand(candidate: dict) -> tuple[float, list[str]]:
    demand = candidate["demand"]
    reasons, gaps = [], []
    score = 0.0
    quantity = demand.get("buyer_quantity")
    if quantity is not None:
        score += 0.5
        reasons.append(f"买家数量已知（{quantity:g}）")
    else:
        gaps.append("买家数量未知：需求强度损失 0.5")
    if demand["explicit_request"]:
        score += 0.5
        reasons.append("买家已提出明确请求")
    else:
        gaps.append("无买家明确请求：需求强度损失 0.5")
    return score, reasons + gaps


def score_payer(evidence_row) -> tuple[float, list[str]]:
    if evidence_row is None:
        return 0.0, ["评估时点尚无已知入池证据：付款方可识别性 0.0"]
    buyer_id, buyer_name = evidence_row["buyer_id"], evidence_row["buyer_name"]
    if buyer_id and buyer_name:
        return 1.0, [f"付款方证据完整：{buyer_name}（{buyer_id}）"]
    if buyer_id or buyer_name:
        return 0.6, [f"付款方仅有部分标识（id={buyer_id}，name={buyer_name}）"]
    return 0.0, ["入池证据缺少付款方标识：付款方可识别性 0.0"]


def score_supply(candidate: dict, ranking_cfg: RankingConfig) -> tuple[float, list[str]]:
    supply = candidate["supply_fit"]
    category = supply["category"]
    scores = ranking_cfg.supply_fit_scores
    if category in scores:
        return scores[category], [
            f"国内供给适配类别 {category!r} → {scores[category]:g}（配置映射，{supply.get('note') or '无备注'}）"
        ]
    return 0.0, [
        f"供给适配类别 {category!r} 不在配置 supply_fit_scores 中：按 0.0 计，需补充映射或核实"
    ]


def score_verify(candidate: dict) -> tuple[float, list[str]]:
    hours = candidate["verify_cost"]["estimated_hours"]
    if hours is None:
        return 0.5, ["核实成本未知：按中性 0.5 计，需估工时"]
    # 负数与错型在 load_inputs 已拒绝（exit 2），不再静默按 0.0 计
    score = max(0.0, 1.0 - hours / 20.0)
    return score, [f"预估核实 {hours:g} 小时 → {score:g}"]


def coarse_scores(
    *, candidate: dict, evidence_rows, evaluated_at, ranking_cfg: RankingConfig
) -> dict:
    evidence_row = latest_eligible_evidence(evidence_rows, evaluated_at)
    parts = {
        "demand_intensity": score_demand(candidate),
        "payer_identifiability": score_payer(evidence_row),
        "supply_fit": score_supply(candidate, ranking_cfg),
        "verify_cost": score_verify(candidate),
    }
    weights = ranking_cfg.weights
    total_weight = sum(weights[d] for d in DIMENSIONS)
    weighted = sum(weights[d] * parts[d][0] for d in DIMENSIONS) / total_weight
    return {
        "scores": {d: round(parts[d][0], 6) for d in DIMENSIONS},
        "weighted": round(weighted, 6),
        "reasons": {d: parts[d][1] for d in DIMENSIONS},
        "latest_evidence": (
            {
                "release_id": evidence_row["release_id"],
                "release_date": evidence_row["release_date"],
                "observed_at": evidence_row["observed_at"],
            }
            if evidence_row is not None
            else None
        ),
    }


# ---------------------------------------------------------------- 净收益模型


def batch_model(candidate: dict, currency: str) -> dict:
    """整批净收益区间 / ROI。缺关键输入返回 pending_inputs，只列待补项。

    买家数量只取自 demand.buyer_quantity；MOQ 必填（未知不得视为已满足）。
    采购量 Q 缺省 max(买家量, MOQ)；Q 低于买家量或 MOQ 时为 infeasible，
    不可作为可估算整批候选。峰值现金 <= 0 时 ROI 为 None（无定义）。
    """

    procurement = candidate.get("procurement")
    buyer_quantity_declared = candidate["demand"].get("buyer_quantity")
    missing = [
        key
        for key in REQUIRED_KEYS
        if (
            procurement is None or procurement.get(key) is None
        )
        and not (key == "buyer_quantity" and buyer_quantity_declared is not None)
    ]
    if missing:
        return {
            "status": "pending_inputs",
            "missing": missing,
            "note": (
                "未提供任何采购与成本输入"
                if procurement is None
                else "缺失关键成本或数量输入，只列待补项，不出 ROI 数字"
                + ("；MOQ 未知不得视为已满足" if "supplier_moq" in missing else "")
            ),
        }

    # 键缺省 = 无其他固定费用（兼容未列此项的输入）；显式 null = 未知 → 待补
    other_fixed_raw = procurement.get("other_fixed_cost", 0.0)
    if other_fixed_raw is None:
        return {
            "status": "pending_inputs",
            "missing": ["other_fixed_cost"],
            "note": "额外固定费用未知（null）：待补，不按 0 计；确无此项请显式填 0",
        }

    buyer_quantity = float(buyer_quantity_declared)
    moq = float(procurement["supplier_moq"])
    declared_q = procurement.get("purchase_quantity")
    quantity = float(declared_q) if declared_q is not None else max(buyer_quantity, moq)
    if quantity < buyer_quantity or quantity < moq:
        short_of = "买家数量（不足以履约）" if quantity < buyer_quantity else "供应方 MOQ（违反起订约束）"
        return {
            "status": "infeasible",
            "quantity": {
                "buyer_quantity": buyer_quantity,
                "supplier_moq": moq,
                "purchase_quantity": quantity,
            },
            "reason": (
                f"采购量 {quantity:g} 低于{short_of}，不可作为可估算整批候选；"
                "需调整采购量或争取更小起订量后重算"
            ),
        }
    sellable = min(buyer_quantity, quantity)
    leftover = quantity - sellable

    def point(key: str, fallback: float) -> float:
        """区间端点为 null 时回退到点估计（区间退化为点）。"""

        value = procurement.get(key)
        return fallback if value is None else float(value)

    price = float(procurement["sell_price_per_unit"])
    price_low = point("sell_price_low", price)
    price_high = point("sell_price_high", price)
    freight = float(procurement["freight_per_unit"])
    freight_low = point("freight_low", freight)
    freight_high = point("freight_high", freight)
    unit_cost = float(procurement["unit_purchase_cost"])
    packaging = float(procurement["packaging_per_unit"])
    tax_rate = float(procurement["tax_rate"])
    sampling = float(procurement["sampling_cost"])
    labor_hours = float(procurement["ops_labor_hours"])
    hourly_rate = float(procurement["labor_hourly_rate"])
    other_fixed = float(other_fixed_raw)
    labor_cost = labor_hours * hourly_rate

    def finite(value: float, what: str) -> float:
        if not math.isfinite(value):
            raise RankingError(
                f"候选 {candidate.get('candidate_id', '?')} 的净收益模型计算溢出"
                f"（{what} 不是有限数）：请检查数量、单价等输入的量级"
            )
        return value

    def scenario(p: float, f: float) -> dict:
        revenue = finite(sellable * p, "收入")
        cost = finite(
            quantity * unit_cost
            + quantity * f
            + sellable * packaging
            + tax_rate * revenue
            + sampling
            + labor_cost
            + other_fixed,
            "成本合计",
        )
        net = finite(revenue - cost, "净收益")
        return {
            "sell_price_per_unit": p,
            "freight_per_unit": f,
            "revenue": revenue,
            "total_cost": cost,
            "peak_cash": cost,
            "net": net,
            "roi": finite(net / cost, "ROI") if cost > 0 else None,
        }

    low = scenario(price_low, freight_high)
    mid = scenario(price, freight)
    high = scenario(price_high, freight_low)

    # 可信度：逐个关键输入取自己的 basis（键级覆盖优先于节级缺省），按 tentative 计数分档
    item_basis = procurement.get("item_basis") or {}
    # buyer_quantity 的口径取 demand.basis；demand 未声明时回退到采购节缺省
    demand_basis = candidate["demand"].get("basis") or procurement["basis"]
    key_basis = {
        key: (
            demand_basis
            if key == "buyer_quantity"
            else item_basis.get(key, procurement["basis"])
        )
        for key in REQUIRED_KEYS
    }
    tentative = sum(1 for basis in key_basis.values() if basis == "tentative")
    confidence = "high" if tentative == 0 else ("medium" if tentative <= 3 else "low")
    item_source = procurement.get("item_source") or {}
    basis_summary = {
        value: [key for key, b in key_basis.items() if b == value]
        for value in BASIS_VALUES
        if any(b == value for b in key_basis.values())
    }

    return {
        "status": "modelled",
        "currency": currency,
        "quantity": {
            "buyer_quantity": buyer_quantity,
            "supplier_moq": moq,
            "purchase_quantity": quantity,
            "sellable": sellable,
            "leftover_not_counted": leftover,
            "note": (
                "买家量与 MOQ 分开声明；可售 = min(买家量, 采购量)；"
                "未售余量不计收入" if leftover > 0 else "无未售余量"
            ),
        },
        "scenario_low": low,
        "scenario_mid": mid,
        "scenario_high": high,
        "roi_denominator": "峰值现金占用（假设采购、运费、包装、税费、打样、人工等全部现金成本先于回款支付）",
        "labor_hours": labor_hours,
        "labor_hourly_rate": hourly_rate,
        "labor_cost": labor_cost,
        "confidence": confidence,
        "confidence_detail": {"tentative_count": tentative, "basis_by_key": basis_summary},
        "basis": procurement["basis"],
        "basis_label": BASIS_LABELS[procurement["basis"]],
        "source": procurement["source"],
        "item_source": {k: v for k, v in item_source.items()} or None,
        "peak_cash_positive": mid["peak_cash"] > 0,
    }


# ---------------------------------------------------------------- 汇总


def rank_candidates(
    *,
    config,
    ranking_cfg: RankingConfig,
    inputs: dict,
    conn,
    evaluated_at,
    ocid: str | None = None,
) -> dict:
    """排序主入口：门禁 → 粗排 → 模型 → 确定性排序。只读。"""

    deadline_rules = [
        rule
        for rule in (config.screening.rules if config.screening else ())
        if rule.id == rules.RULE_TENDER_DEADLINE and rule.enabled
    ]
    if not deadline_rules:
        raise RankingError("配置缺少启用的 tender_deadline 筛选规则：排序以硬规则门禁为前提")
    rule_version = deadline_rules[0].version

    entries = []
    for candidate in inputs["candidates"]:
        cand_ocid = candidate["ocid"]
        if ocid is not None and cand_ocid != ocid:
            continue
        evidence_rows = store_evidence(conn, config.connector, cand_ocid)
        if evidence_rows is None:
            gate = GateResult("unknown_ocid", "unknown_ocid", "库中无该 OCID 的入池证据", ())
            coarse = None
            title = None
        else:
            gate = gate_candidate(
                source=config.connector,
                candidate=candidate,
                evidence_rows=evidence_rows,
                evaluated_at=evaluated_at,
                rule_version=rule_version,
            )
            coarse = coarse_scores(
                candidate=candidate,
                evidence_rows=evidence_rows,
                evaluated_at=evaluated_at,
                ranking_cfg=ranking_cfg,
            )
            # 标题只取截至评估时点已知的入池证据；未来才入池的公告不得泄漏
            title = evidence_title(latest_known_evidence_rows(evidence_rows, evaluated_at))
        coarse_pass = bool(coarse and coarse["weighted"] >= ranking_cfg.coarse_pass_min)
        model = None
        if gate.status == "pass" and coarse_pass:
            # 粗排不过不精算：只有门禁与粗排都通过的候选才建模型
            model = batch_model(candidate, inputs["currency"])
        executable = bool(
            gate.status == "pass"
            and coarse_pass
            and model is not None
            and model["status"] == "modelled"
            and model["scenario_mid"]["roi"] is not None
        )
        entries.append(
            {
                "candidate_id": candidate["candidate_id"],
                "ocid": cand_ocid,
                "round_id": candidate["round_id"],
                "lot_id": candidate["lot_id"],
                "title": title,
                "gate": {
                    "status": gate.status,
                    "reason_code": gate.reason_code,
                    "reason": gate.reason,
                    "evidence_refs": list(gate.evidence_refs),
                },
                "coarse": coarse,
                "coarse_pass": coarse_pass,
                "executable": executable,
                "model": model,
            }
        )

    entries.sort(key=entry_sort_key)

    return {
        "model_id": f"{MODEL_ID}@{MODEL_VERSION}",
        "rule_id": rules.RULE_TENDER_DEADLINE,
        "rule_version": rule_version,
        "config_version": config.version,
        "source": config.connector,
        "evaluated_at": ocds.format_utc(evaluated_at),
        "currency": inputs["currency"],
        "inputs_note": inputs["note"],
        "inputs_sha256": inputs["sha256"],
        "data_class": inputs["data_class"],
        "data_class_label": DATA_CLASS_LABELS[inputs["data_class"]],
        "weights": dict(ranking_cfg.weights),
        "coarse_pass_min": ranking_cfg.coarse_pass_min,
        "entries": entries,
    }


def entry_sort_key(entry: dict, gate_order: dict = GATE_ORDER):
    """排序分组（全部确定性），A、B 两个模型共用：
    0 可估算候选（中性标签，非利润门槛）：按 ROI 中位降序（ROI 无定义者不在此组，绝不按 0 混排）；
      净收益中位为负的候选仍按同口径 ROI 排序，由报告输出亏损提示
    1 通过门禁与粗排但暂不可估算（缺成本待补 / 不可行 / ROI 无定义）：按粗排加权分降序
    2 被门禁或粗排拦下：按 gate_order 给出的门禁状态先后，同状态内粗排未过的在后
    """

    if entry.get("no_demand_evidence"):
        # 博主模型：没有需求证据的候选不估算，与“过门禁但未过粗排”同组
        return (1, gate_order.get("pass", 0), 1, 0.0, entry["candidate_id"])
    model = entry["model"]
    if entry["executable"]:
        return (0, 0, -model["scenario_mid"]["roi"], -entry["coarse"]["weighted"], entry["candidate_id"])
    if entry["gate"]["status"] == "pass" and entry["coarse_pass"]:
        return (0, 1, 0.0, -entry["coarse"]["weighted"], entry["candidate_id"])
    coarse_rank = 1 if (entry["gate"]["status"] == "pass" and not entry["coarse_pass"]) else 0
    return (1, gate_order.get(entry["gate"]["status"], 9), coarse_rank, 0.0, entry["candidate_id"])


def store_evidence(conn, source: str, ocid_val: str):
    rows = conn.execute(
        "SELECT * FROM evidence WHERE source = ? AND ocid = ?"
        " ORDER BY release_date DESC, release_id DESC",
        (source, ocid_val),
    ).fetchall()
    return rows or None


def latest_known_evidence_rows(evidence_rows, evaluated_at):
    """截至评估时点已知的入池证据（observed_at、release_date 均不晚于评估时点）。"""

    return [
        row
        for row in evidence_rows
        if rules.parse_utc_timestamp(row["observed_at"]) <= evaluated_at
        and rules.parse_utc_timestamp(row["release_date"]) <= evaluated_at
    ]


def evidence_title(known_rows) -> str | None:
    """标题只来自截至评估时点已知的证据；已知多条时取最新一条带标题的。"""

    if not known_rows:
        return None
    for row in sorted(
        known_rows,
        key=lambda r: (rules.parse_utc_timestamp(r["release_date"]), r["release_id"]),
        reverse=True,
    ):
        if row["title"]:
            return row["title"]
    return None
