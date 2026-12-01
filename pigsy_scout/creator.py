"""M2.3 博主定制产品排序（路径 B，最小切片）。

数据边界：
- 证据只来自运营提供/授权、逐项带出处的博主与受众信号输入文件（`data_class` 必须显式
  声明 simulated / operational）。不读取招标证据库：本模块不连数据库，候选也不声明 OCID。
- 门禁是来源/用途授权：`signal_collection_usage`（能否采集使用该博主受众信号）或
  `commercial_use`（能否用于本次商业评估）任一为 forbidden → blocked（阻断）；
  任一为 unknown，或授权依据本身是 tentative → verify（待核实）；只有 pass 进推荐。
  与 A 相同：粗排不过阈值不精算；排序只读，不写决定与任务。
- 需求证据：截至评估时点既没有已观察到的受众信号、也没有博主确认（暂定记录不算）的候选，
  不能当作有需求证据：不精算、不估算、不建议做 Demo，next_step 提示补信号
  （no_demand_evidence=true）。有非暂定博主确认时即使零信号也可估算并走询价。
- 阶段与下一步：门禁 blocked → stage=blocked，next_step 只写停止；verify → stage=verify，
  next_step 只写核实；两者都不给 Demo 或询价动作，也不精算。门禁通过时：博主明确规格且
  有采购意愿、且 commitment.basis 不是 tentative（暂定记录不能称为博主已确认）→ inquiry；
  否则 → demo，估算仅作“是否制作 Demo”的参考。阶段不改变数字。
- 时间边界：受众信号必须带 observed_at，只计入 observed_at <= 评估时点的条目；晚于评估时点
  的信号单独列出、不计入信号数与需求强度。日精度按当天 23:59:59Z（最晚可能时刻）保守计入；
  无时区或无法解析的时间是输入错误。结果记录评估时点作为信号快照的适用边界。

粗排复用 A 的四维与权重：
- demand_intensity      受众信号数 > 0 得 0.5；博主已明确采购意愿再得 0.5
- payer_identifiability 博主可识别（id 与 handle 必填）：1.0
- supply_fit / verify_cost 与 A 相同

首批模型（creator_product@1.0.0，同币种）：
- 收入 = 交付量 × creator_price_per_unit（我们向博主销售的单价），绝不使用粉丝零售价；
  product 节拒绝一切未知键。交付量 = min(creator_quantity, 生产量)，生产量缺省
  max(creator_quantity, MOQ)；生产量低于首批数量或 MOQ → infeasible；余量不计收入。
- 成本 = 生产 × (unit_production_cost) + 交付 × (fulfillment_per_unit：包装与物流履约)
  + 税(按收入) + design_cost + sampling_cost + 人工 + other_fixed_cost。
- 峰值现金 = 首批成本合计（假设全部现金成本先于回款）；回款假设取 payment 节
  （collection_days：交付后 N 天回款；terms：条件原文）。峰值现金 <= 0 时 ROI 无定义。
- 缺任何关键成本只列待补项，不出 ROI。other_fixed_cost 缺省或 null 都是待补，须显式填 0。
- 补货是独立可选情景：restock.enabled 为真时净收益 = 收入 −（生产 + 包装物流履约 +
  税费 + 跟单人工），这些项在补货批仍会发生，各自是补货自己的假设与出处（basis / source /
  item_basis / item_source），缺任一项补货待补；不重复设计、打样等一次性成本。补货缺项
  不影响首批与排序（排序只用首批 ROI）。合并口径为保守假设：补货资金单独占用，
  合并峰值 = 首批 + 补货。
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re

from .ranking import (
    BASIS_LABELS,
    BASIS_VALUES,
    DATA_CLASSES,
    DATA_CLASS_LABELS,
    DIMENSIONS,
    entry_sort_key,
    score_supply,
    score_verify,
)

MODEL_ID = "creator_product"
MODEL_VERSION = "1.0.0"
RULE_ID = "creator_signal_authorization"
RULE_VERSION = "1.0.0"
GATE_ORDER = {"pass": 0, "verify": 1, "blocked": 2}

USAGES = ("allowed", "forbidden", "unknown")
SIGNAL_TYPES = ("purchase_request", "diy")

# 首批进入模型的关键输入
REQUIRED_KEYS = (
    "creator_quantity",
    "supplier_moq",
    "creator_price_per_unit",
    "unit_production_cost",
    "fulfillment_per_unit",
    "tax_rate",
    "design_cost",
    "sampling_cost",
    "ops_labor_hours",
    "labor_hourly_rate",
    "other_fixed_cost",
)
# 可缺省或 null 的数值键：purchase 同 A，缺省 = max(首批数量, MOQ)
OPTIONAL_KEYS = ("production_quantity",)
RANGE_KEYS = (
    ("creator_price_low", "creator_price_per_unit", "creator_price_high"),
    ("fulfillment_low", "fulfillment_per_unit", "fulfillment_high"),
)
# 必须为正数的键；其余成本项允许显式 0
POSITIVE_KEYS = ("creator_quantity", "supplier_moq", "creator_price_per_unit", "production_quantity")
RANGE_END_KEYS = tuple(key for triple in RANGE_KEYS for key in (triple[0], triple[2]))
PRODUCT_KEYS = REQUIRED_KEYS + OPTIONAL_KEYS + RANGE_END_KEYS
# 补货批仍会发生的收入与成本项：均为补货自己的假设，缺任一项补货待补
RESTOCK_KEYS = (
    "quantity",
    "creator_price_per_unit",
    "unit_production_cost",
    "fulfillment_per_unit",
    "tax_rate",
    "ops_labor_hours",
    "labor_hourly_rate",
)
RESTOCK_POSITIVE_KEYS = ("quantity", "creator_price_per_unit")


class CreatorError(Exception):
    """博主排序输入文件不合规或候选数据无法使用。"""


# ---------------------------------------------------------------- 输入校验


def load_inputs(path: str) -> dict:
    """读取并校验博主/受众信号输入文件。任何结构问题整体报错。"""

    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise CreatorError(f"读不了排序输入文件 {path}：{exc.strerror or exc}") from None
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CreatorError(f"{path} 不是合法 JSON：{exc}") from None
    if not isinstance(raw, dict):
        raise CreatorError(f"{path} 应为 JSON 对象")

    data_class = raw.get("data_class")
    if data_class not in DATA_CLASSES:
        raise CreatorError(
            f"{path} 的 data_class 必须显式声明为 {' / '.join(DATA_CLASSES)} 之一，实际为 {data_class!r}"
        )
    currency = raw.get("currency")
    if not isinstance(currency, str) or not currency.strip():
        raise CreatorError(f"{path} 缺少非空 currency：本模型同一批只用一种币种")
    candidates = raw.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise CreatorError(f"{path} 的 candidates 应为非空数组")

    seen = set()
    for index, cand in enumerate(candidates, start=1):
        where = f"{path} 的 candidates[{index}]"
        _check_candidate(cand, where, currency, seen)

    return {
        "data_class": data_class,
        "currency": currency.strip(),
        "note": raw.get("note") if isinstance(raw.get("note"), str) else None,
        "candidates": candidates,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def _object(value, keys, where, *, optional=()) -> None:
    if not isinstance(value, dict):
        raise CreatorError(f"{where} 应为对象")
    # 每节都允许附带 basis / source（出处），由 _basis_source 校验
    missing = sorted(set(keys) - value.keys())
    unknown = sorted(value.keys() - set(keys) - set(optional) - {"basis", "source"})
    if missing:
        raise CreatorError(f"{where} 缺少字段：{', '.join(missing)}")
    if unknown:
        raise CreatorError(f"{where} 有未知字段：{', '.join(unknown)}")


def _text(container: dict, key: str, where: str) -> None:
    value = container.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CreatorError(f"{where}.{key} 应为非空字符串")


def _bool(container: dict, key: str, where: str) -> None:
    if not isinstance(container.get(key), bool):
        raise CreatorError(f"{where}.{key} 应为布尔值")


def _number(container: dict, key: str, where: str, *, positive=False) -> None:
    value = container.get(key)
    if value is None:
        return  # null = 待补
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CreatorError(f"{where}.{key} 应为数字或 null")
    if not math.isfinite(value):
        raise CreatorError(f"{where}.{key} 必须是有限数，不能是 NaN 或无穷")
    if positive and value <= 0:
        raise CreatorError(f"{where}.{key} 应为正数")
    if not positive and value < 0:
        raise CreatorError(f"{where}.{key} 不应为负数")


def parse_signal_time(text, where: str) -> datetime:
    """信号观察时点：带时区的 ISO 8601 时间，或 YYYY-MM-DD（按当天 23:59:59Z 最晚时刻计）。"""

    value = text.strip() if isinstance(text, str) else ""
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            moment = datetime.fromisoformat(f"{value}T23:59:59+00:00")
        else:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                raise ValueError("no timezone")
    except ValueError:
        raise CreatorError(
            f"{where}.observed_at 应为带时区的 ISO 8601 时间或 YYYY-MM-DD 日期，实际为 {text!r}"
        ) from None
    return moment.astimezone(timezone.utc)


def _basis_source(section: dict, where: str) -> None:
    if section.get("basis") not in BASIS_VALUES:
        raise CreatorError(f"{where}.basis 应为 {' / '.join(BASIS_VALUES)} 之一")
    _text(section, "source", where)


def _ranges(section: dict, where: str) -> None:
    for low_key, center_key, high_key in RANGE_KEYS:
        low_v, center_v, high_v = (
            section.get(low_key), section.get(center_key), section.get(high_key),
        )
        if low_v is not None and center_v is not None and low_v > center_v:
            raise CreatorError(f"{where} 区间反转：{low_key}={low_v!r} 大于 {center_key}={center_v!r}")
        if center_v is not None and high_v is not None and high_v < center_v:
            raise CreatorError(f"{where} 区间反转：{high_key}={high_v!r} 小于 {center_key}={center_v!r}")


def _item_overrides(section: dict, allowed_keys, where: str) -> None:
    for map_key, allowed in (("item_basis", BASIS_VALUES), ("item_source", None)):
        overrides = section.get(map_key)
        if overrides is None:
            continue
        if not isinstance(overrides, dict):
            raise CreatorError(f"{where}.{map_key} 应为对象或缺省")
        for key, value in overrides.items():
            if key not in allowed_keys:
                raise CreatorError(f"{where}.{map_key} 引用未知键：{key!r}")
            if allowed is not None and value not in allowed:
                raise CreatorError(f"{where}.{map_key}.{key} 应为 {' / '.join(allowed)} 之一")
            if allowed is None and (not isinstance(value, str) or not value.strip()):
                raise CreatorError(f"{where}.{map_key}.{key} 应为非空字符串（出处）")


def _check_candidate(cand, where: str, currency: str, seen: set) -> None:
    if not isinstance(cand, dict):
        raise CreatorError(f"{where} 应为对象")
    cid = cand.get("candidate_id")
    if not isinstance(cid, str) or not cid.strip():
        raise CreatorError(f"{where}.candidate_id 应为非空字符串")
    if cid in seen:
        raise CreatorError(f"{where} 重复的 candidate_id：{cid}")
    seen.add(cid)
    _object(
        cand,
        ("candidate_id", "creator", "authorization", "commitment", "demand",
         "supply_fit", "verify_cost", "product", "payment"),
        where,
        optional=("restock",),
    )

    creator = cand["creator"]
    _object(creator, ("creator_id", "handle", "platform"), f"{where}.creator")
    for key in ("creator_id", "handle", "platform"):
        _text(creator, key, f"{where}.creator")

    auth = cand["authorization"]
    _object(
        auth,
        ("evidence_ref", "signal_collection_usage", "commercial_use"),
        f"{where}.authorization",
    )
    _text(auth, "evidence_ref", f"{where}.authorization")
    for key in ("signal_collection_usage", "commercial_use"):
        if auth.get(key) not in USAGES:
            raise CreatorError(
                f"{where}.authorization.{key} 应为 {' / '.join(USAGES)} 之一，实际为 {auth.get(key)!r}"
            )
    _basis_source(auth, f"{where}.authorization")

    commit = cand["commitment"]
    _object(commit, ("spec_confirmed", "purchase_intent_confirmed", "evidence_ref"), f"{where}.commitment")
    for key in ("spec_confirmed", "purchase_intent_confirmed"):
        _bool(commit, key, f"{where}.commitment")
    _text(commit, "evidence_ref", f"{where}.commitment")
    _basis_source(commit, f"{where}.commitment")

    demand = cand["demand"]
    _object(demand, ("audience_signals",), f"{where}.demand")
    signals = demand["audience_signals"]
    if not isinstance(signals, list):
        raise CreatorError(f"{where}.demand.audience_signals 应为数组（没有信号则为空数组）")
    for n, signal in enumerate(signals, start=1):
        swhere = f"{where}.demand.audience_signals[{n}]"
        _object(signal, ("type", "count", "evidence_ref", "observed_at"), swhere)
        if signal["type"] not in SIGNAL_TYPES:
            raise CreatorError(f"{swhere}.type 应为 {' / '.join(SIGNAL_TYPES)} 之一")
        count = signal["count"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise CreatorError(f"{swhere}.count 应为正整数")
        _text(signal, "evidence_ref", swhere)
        parse_signal_time(signal["observed_at"], swhere)
        _basis_source(signal, swhere)
    _basis_source(demand, f"{where}.demand")

    supply = cand["supply_fit"]
    _object(supply, ("category",), f"{where}.supply_fit", optional=("note",))
    _text(supply, "category", f"{where}.supply_fit")
    _basis_source(supply, f"{where}.supply_fit")

    verify = cand["verify_cost"]
    _object(verify, ("estimated_hours",), f"{where}.verify_cost")
    _number(verify, "estimated_hours", f"{where}.verify_cost")
    _basis_source(verify, f"{where}.verify_cost")

    product = cand["product"]
    _object(
        product,
        REQUIRED_KEYS + ("currency",),
        f"{where}.product",
        optional=OPTIONAL_KEYS + RANGE_END_KEYS + ("item_basis", "item_source", "note"),
    )
    if product["currency"] != currency:
        raise CreatorError(
            f"{where}.product.currency 为 {product['currency']!r}，与文件币种 {currency!r} 不一致"
        )
    for key in PRODUCT_KEYS:
        # 数量与价格必须为正；各项成本允许为 0（已知为零），null 为待补
        _number(product, key, f"{where}.product", positive=key in POSITIVE_KEYS)
    tax = product["tax_rate"]
    if tax is not None and not 0 <= tax <= 1:
        raise CreatorError(f"{where}.product.tax_rate 应为 0–1 的比率")
    _ranges(product, f"{where}.product")
    _item_overrides(product, PRODUCT_KEYS, f"{where}.product")
    _basis_source(product, f"{where}.product")

    payment = cand["payment"]
    _object(payment, ("collection_days", "terms"), f"{where}.payment")
    days = payment["collection_days"]
    if days is None or isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise CreatorError(f"{where}.payment.collection_days 应为非负整数（交付后回款天数）")
    _text(payment, "terms", f"{where}.payment")
    _basis_source(payment, f"{where}.payment")

    restock = cand.get("restock")
    if restock is None:
        return
    _object(
        restock, ("enabled",) + RESTOCK_KEYS, f"{where}.restock",
        optional=("item_basis", "item_source"),
    )
    _bool(restock, "enabled", f"{where}.restock")
    for key in RESTOCK_KEYS:
        _number(restock, key, f"{where}.restock", positive=key in RESTOCK_POSITIVE_KEYS)
    tax = restock.get("tax_rate")
    if tax is not None and not 0 <= tax <= 1:
        raise CreatorError(f"{where}.restock.tax_rate 应为 0–1 的比率")
    _item_overrides(restock, RESTOCK_KEYS, f"{where}.restock")
    _basis_source(restock, f"{where}.restock")


# ---------------------------------------------------------------- 授权门禁


@dataclass(frozen=True)
class GateResult:
    status: str  # pass | verify | blocked
    reason_code: str
    reason: str
    evidence_ref: str


def gate_candidate(candidate: dict) -> GateResult:
    """来源/用途授权门禁：明确禁止即阻断，依据不明或暂定即待核实。"""

    auth = candidate["authorization"]
    labels = {"signal_collection_usage": "信号采集使用", "commercial_use": "商业评估用途"}
    for key in ("signal_collection_usage", "commercial_use"):
        if auth[key] == "forbidden":
            return GateResult(
                "blocked", f"{key}_forbidden",
                f"授权记录明确禁止{labels[key]}：阻断后续商业动作",
                auth["evidence_ref"],
            )
    for key in ("signal_collection_usage", "commercial_use"):
        if auth[key] == "unknown":
            return GateResult(
                "verify", f"{key}_unknown",
                f"{labels[key]}是否允许尚不明确：核实完成前暂停相应动作",
                auth["evidence_ref"],
            )
    if auth["basis"] == "tentative":
        return GateResult(
            "verify", "authorization_tentative",
            "授权依据为暂定：关键依据不明，核实完成前暂停相应动作",
            auth["evidence_ref"],
        )
    return GateResult(
        "pass", "authorized",
        f"信号采集使用与商业评估用途均获允许（{auth['source']}）",
        auth["evidence_ref"],
    )


# ---------------------------------------------------------------- 粗排


def split_signals(candidate: dict, evaluated_at) -> tuple[list, list]:
    """按评估时点切分受众信号：(已观察到，可计入)，(观察时点晚于评估时点，不计入)。"""

    eligible, future = [], []
    for signal in candidate["demand"]["audience_signals"]:
        moment = parse_signal_time(signal["observed_at"], "demand.audience_signals")
        (eligible if moment <= evaluated_at else future).append(signal)
    return eligible, future


def signal_count(candidate: dict, evaluated_at) -> int:
    eligible, _ = split_signals(candidate, evaluated_at)
    return sum(int(signal["count"]) for signal in eligible)


def creator_confirmed(candidate: dict) -> bool:
    """博主明确规格与采购意愿，且沟通记录不是暂定（暂定记录不能称为博主已确认）。"""

    commit = candidate["commitment"]
    return (
        commit["spec_confirmed"]
        and commit["purchase_intent_confirmed"]
        and commit["basis"] != "tentative"
    )


def score_demand(candidate: dict, evaluated_at) -> tuple[float, list[str]]:
    reasons, gaps = [], []
    score = 0.0
    eligible, future = split_signals(candidate, evaluated_at)
    count = sum(int(signal["count"]) for signal in eligible)
    if count > 0:
        score += 0.5
        reasons.append(f"截至评估时点已观察到的受众信号共 {count} 条（求购或 DIY，逐项带出处）")
    else:
        gaps.append("截至评估时点没有已观察到的受众信号：需求强度损失 0.5")
    if future:
        gaps.append(
            f"另有 {len(future)} 条信号的观察时点晚于评估时点，未计入"
            + ("" if count else "：需求强度损失 0.5")
        )
    if creator_confirmed(candidate):
        score += 0.5
        reasons.append("博主已明确规格与采购意愿（沟通记录口径：" + commit_basis_label(candidate) + "）")
    else:
        commit = candidate["commitment"]
        if commit["purchase_intent_confirmed"]:
            gaps.append("采购意愿只有暂定记录，不能视为博主已确认：需求强度损失 0.5")
        else:
            gaps.append("博主尚未明确采购意愿：需求强度损失 0.5")
    return score, reasons + gaps


def commit_basis_label(candidate: dict) -> str:
    return BASIS_LABELS[candidate["commitment"]["basis"]]


def score_creator(candidate: dict) -> tuple[float, list[str]]:
    creator = candidate["creator"]
    return 1.0, [
        f"博主可识别：{creator['handle']}（{creator['platform']}，{creator['creator_id']}）"
    ]


def coarse_scores(*, candidate: dict, ranking_cfg, evaluated_at) -> dict:
    parts = {
        "demand_intensity": score_demand(candidate, evaluated_at),
        "payer_identifiability": score_creator(candidate),
        "supply_fit": score_supply(candidate, ranking_cfg),
        "verify_cost": score_verify(candidate),
    }
    weights = ranking_cfg.weights
    weighted = sum(weights[d] * parts[d][0] for d in DIMENSIONS) / sum(weights[d] for d in DIMENSIONS)
    return {
        "scores": {d: round(parts[d][0], 6) for d in DIMENSIONS},
        "weighted": round(weighted, 6),
        "reasons": {d: parts[d][1] for d in DIMENSIONS},
    }


# ---------------------------------------------------------------- 首批与补货模型


def _finite(value: float, cid: str, what: str) -> float:
    if not math.isfinite(value):
        raise CreatorError(f"候选 {cid} 的净收益模型计算溢出（{what} 不是有限数）：请检查量级")
    return value


def _confidence(key_basis: dict) -> dict:
    tentative = sum(1 for basis in key_basis.values() if basis == "tentative")
    confidence = "high" if tentative == 0 else ("medium" if tentative <= 3 else "low")
    summary = {
        value: [key for key, b in key_basis.items() if b == value]
        for value in BASIS_VALUES
        if any(b == value for b in key_basis.values())
    }
    return {
        "confidence": confidence,
        "confidence_detail": {"tentative_count": tentative, "basis_by_key": summary},
    }


def restock_model(restock: dict | None, moq: float, currency: str, cid: str) -> dict:
    """补货情景：独立于首批；缺项只让补货待补。不重复设计、打样等一次性成本。"""

    if restock is None or not restock["enabled"]:
        return {"status": "off", "note": "补货未启用：只评估首批"}
    missing = [key for key in RESTOCK_KEYS if restock.get(key) is None]
    if missing:
        return {
            "status": "pending_inputs",
            "missing": missing,
            "note": "补货缺项只让补货情景待补，不影响首批数字与排序",
        }
    quantity = float(restock["quantity"])
    if quantity < moq:
        return {
            "status": "infeasible",
            "quantity": quantity,
            "supplier_moq": moq,
            "reason": f"补货量 {quantity:g} 低于供应方 MOQ {moq:g}",
        }
    revenue = _finite(quantity * float(restock["creator_price_per_unit"]), cid, "补货收入")
    production = quantity * float(restock["unit_production_cost"])
    fulfillment = quantity * float(restock["fulfillment_per_unit"])
    tax = float(restock["tax_rate"]) * revenue
    labor_hours = float(restock["ops_labor_hours"])
    labor_cost = labor_hours * float(restock["labor_hourly_rate"])
    cost = _finite(production + fulfillment + tax + labor_cost, cid, "补货成本")
    net = _finite(revenue - cost, cid, "补货净收益")
    item_basis = restock.get("item_basis") or {}
    model = {
        "status": "modelled",
        "currency": currency,
        "quantity": quantity,
        "revenue": revenue,
        "production_cost": _finite(production, cid, "补货生产成本"),
        "fulfillment_cost": _finite(fulfillment, cid, "补货履约成本"),
        "tax": _finite(tax, cid, "补货税费"),
        "ops_labor_hours": labor_hours,
        "labor_hourly_rate": float(restock["labor_hourly_rate"]),
        "labor_cost": _finite(labor_cost, cid, "补货人工"),
        "total_cost": cost,
        "net": net,
        "roi": _finite(net / cost, cid, "补货 ROI") if cost > 0 else None,
        "one_time_costs_repeated": False,
        "cost_scope": "生产 + 包装物流履约 + 税费（按补货收入）+ 跟单人工；不含设计、打样等一次性成本",
        "basis": restock["basis"],
        "basis_label": BASIS_LABELS[restock["basis"]],
        "source": restock["source"],
        "item_source": dict(restock.get("item_source") or {}) or None,
    }
    model.update(
        _confidence({key: item_basis.get(key, restock["basis"]) for key in RESTOCK_KEYS})
    )
    return model


def product_model(candidate: dict, currency: str) -> dict:
    """首批净收益区间 / ROI / 峰值现金与回款假设。缺关键输入返回 pending_inputs。"""

    product = candidate["product"]
    cid = candidate["candidate_id"]
    missing = [key for key in REQUIRED_KEYS if product.get(key) is None]
    if missing:
        return {
            "status": "pending_inputs",
            "missing": missing,
            "note": "缺失关键成本或数量输入，只列待补项，不出 ROI 数字"
            + ("；MOQ 未知不得视为已满足" if "supplier_moq" in missing else ""),
        }

    quantity_wanted = float(product["creator_quantity"])
    moq = float(product["supplier_moq"])
    declared = product.get("production_quantity")
    production = float(declared) if declared is not None else max(quantity_wanted, moq)
    if production < quantity_wanted or production < moq:
        short_of = "博主首批数量（不足以履约）" if production < quantity_wanted else "供应方 MOQ（违反起订约束）"
        return {
            "status": "infeasible",
            "quantity": {
                "creator_quantity": quantity_wanted,
                "supplier_moq": moq,
                "production_quantity": production,
            },
            "reason": f"生产量 {production:g} 低于{short_of}；需调整生产量或争取更小起订量后重算",
        }
    delivered = min(quantity_wanted, production)
    leftover = production - delivered

    def point(key: str, fallback: float) -> float:
        value = product.get(key)
        return fallback if value is None else float(value)

    price = float(product["creator_price_per_unit"])
    price_low, price_high = point("creator_price_low", price), point("creator_price_high", price)
    fulfillment = float(product["fulfillment_per_unit"])
    fulfillment_low = point("fulfillment_low", fulfillment)
    fulfillment_high = point("fulfillment_high", fulfillment)
    unit_cost = float(product["unit_production_cost"])
    tax_rate = float(product["tax_rate"])
    design = float(product["design_cost"])
    sampling = float(product["sampling_cost"])
    labor_hours = float(product["ops_labor_hours"])
    hourly_rate = float(product["labor_hourly_rate"])
    other_fixed = float(product["other_fixed_cost"])
    labor_cost = labor_hours * hourly_rate

    def scenario(p: float, f: float) -> dict:
        revenue = _finite(delivered * p, cid, "收入")
        cost = _finite(
            production * unit_cost + delivered * f + tax_rate * revenue
            + design + sampling + labor_cost + other_fixed,
            cid, "成本合计",
        )
        net = _finite(revenue - cost, cid, "净收益")
        return {
            "creator_price_per_unit": p,
            "fulfillment_per_unit": f,
            "revenue": revenue,
            "total_cost": cost,
            "peak_cash": cost,
            "net": net,
            "roi": _finite(net / cost, cid, "ROI") if cost > 0 else None,
        }

    low, mid, high = scenario(price_low, fulfillment_high), scenario(price, fulfillment), scenario(
        price_high, fulfillment_low
    )

    item_basis = product.get("item_basis") or {}
    confidence_keys = REQUIRED_KEYS + ("payment.collection_days",)
    key_basis = {
        key: (
            candidate["payment"]["basis"]
            if key == "payment.collection_days"
            else item_basis.get(key, product["basis"])
        )
        for key in confidence_keys
    }
    item_source = product.get("item_source") or {}
    payment = candidate["payment"]

    model = {
        "status": "modelled",
        "currency": currency,
        "quantity": {
            "creator_quantity": quantity_wanted,
            "supplier_moq": moq,
            "production_quantity": production,
            "delivered": delivered,
            "leftover_not_counted": leftover,
        },
        "scenario_low": low,
        "scenario_mid": mid,
        "scenario_high": high,
        "roi_denominator": "首批峰值现金占用（假设设计、打样、生产、履约、人工等全部现金成本先于回款支付）",
        "collection_assumption": {
            "terms": payment["terms"],
            "collection_days_after_delivery": payment["collection_days"],
            "note": "回款在交付后按上述条件发生；峰值现金不因回款时点变化",
        },
        "labor_hours": labor_hours,
        "labor_hourly_rate": hourly_rate,
        "labor_cost": labor_cost,
        "basis": product["basis"],
        "basis_label": BASIS_LABELS[product["basis"]],
        "source": product["source"],
        "item_source": dict(item_source) or None,
        "peak_cash_positive": mid["peak_cash"] > 0,
    }
    model.update(_confidence(key_basis))
    model["restock"] = restock_model(candidate.get("restock"), moq, currency, cid)

    restock = model["restock"]
    if restock["status"] == "modelled":
        combined = {}
        for name, first in (("low", low), ("mid", mid), ("high", high)):
            net = _finite(first["net"] + restock["net"], cid, "含补货净收益")
            peak = _finite(first["peak_cash"] + restock["total_cost"], cid, "含补货峰值现金")
            combined[name] = {
                "net": net,
                "peak_cash": peak,
                "roi": _finite(net / peak, cid, "含补货 ROI") if peak > 0 else None,
            }
        model["with_restock"] = {
            "scenario_low": combined["low"],
            "scenario_mid": combined["mid"],
            "scenario_high": combined["high"],
            "peak_cash_basis": "保守口径：补货资金单独占用，合并峰值 = 首批峰值 + 补货变动成本；不参与排序",
        }
    return model


# ---------------------------------------------------------------- 汇总


def stage_of(candidate: dict, gate_status: str) -> tuple[str, str]:
    """阶段与下一步。门禁未通过时只写停止或核实，不给 Demo 或询价动作。"""

    if gate_status == "blocked":
        return "blocked", "停止：来源/用途授权明确禁止，不做 Demo、不询价、不推进其他商业动作"
    if gate_status == "verify":
        return "verify", "核实：先核实授权记录（见门禁），核实完成前不做 Demo、不询价、不推进其他商业动作"
    commit = candidate["commitment"]
    if creator_confirmed(candidate):
        return "inquiry", "博主已明确规格与采购意愿：可进入询价（核对起订量、到手价、交期）"
    if commit["spec_confirmed"] and commit["purchase_intent_confirmed"]:
        return (
            "demo",
            "规格与采购意愿只有暂定记录，不能视为博主已确认：待验证，先核实博主沟通记录；"
            "估算仅作是否制作 Demo 的参考",
        )
    if commit["spec_confirmed"]:
        return "demo", "博主已明确规格但未确认采购意愿：待验证，估算仅作是否制作 Demo 的参考"
    return "demo", "仅有粉丝兴趣或规格未定：待验证，生成展示方案或产品效果图任务并留存反馈；估算仅作是否制作 Demo 的参考"


SIGNAL_TIME_BOUNDARY = (
    "受众信号快照：只计入 observed_at 不晚于评估时点的条目；日精度按当天 23:59:59Z 最晚时刻计；"
    "晚于评估时点的条目单独列为 signals_not_counted，不进入信号数与需求强度"
)


def rank_candidates(
    *, config, ranking_cfg, inputs: dict, evaluated_at_str: str, evaluated_at
) -> dict:
    """路径 B 排序主入口：授权门禁 → 粗排 → 首批模型 → 确定性排序。不连数据库。"""

    entries = []
    for candidate in inputs["candidates"]:
        gate = gate_candidate(candidate)
        coarse = coarse_scores(candidate=candidate, ranking_cfg=ranking_cfg, evaluated_at=evaluated_at)
        coarse_pass = coarse["weighted"] >= ranking_cfg.coarse_pass_min
        count = signal_count(candidate, evaluated_at)
        no_demand = gate.status == "pass" and count == 0 and not creator_confirmed(candidate)
        model = None
        if gate.status == "pass" and coarse_pass and not no_demand:
            model = product_model(candidate, inputs["currency"])
        executable = bool(
            model is not None
            and model["status"] == "modelled"
            and model["scenario_mid"]["roi"] is not None
        )
        stage, next_step = stage_of(candidate, gate.status)
        if no_demand:
            stage = "no_demand"
            next_step = (
                "补信号：截至评估时点没有已观察到的受众信号，也没有博主确认（暂定记录不算），"
                "不能作为有需求证据的候选估算或建议做 Demo；先补充受众求购/DIY 信号或取得博主确认后重算"
            )
        _, future_signals = split_signals(candidate, evaluated_at)
        creator = candidate["creator"]
        entries.append(
            {
                "candidate_id": candidate["candidate_id"],
                "creator": dict(creator),
                "signal_count": count,
                "no_demand_evidence": no_demand,
                "signals_not_counted": [
                    {
                        "evidence_ref": signal["evidence_ref"],
                        "observed_at": signal["observed_at"],
                        "reason": "观察时点晚于评估时点，未计入",
                    }
                    for signal in future_signals
                ],
                "stage": stage,
                "next_step": next_step,
                "gate": {
                    "status": gate.status,
                    "reason_code": gate.reason_code,
                    "reason": gate.reason,
                    "evidence_ref": gate.evidence_ref,
                },
                "coarse": coarse,
                "coarse_pass": coarse_pass,
                "executable": executable,
                "model": model,
            }
        )
    entries.sort(key=lambda entry: entry_sort_key(entry, GATE_ORDER))
    return {
        "model_id": f"{MODEL_ID}@{MODEL_VERSION}",
        "rule_id": RULE_ID,
        "rule_version": RULE_VERSION,
        "config_version": config.version,
        "evidence_source": "运营提供/授权的博主与受众信号（输入文件内逐项出处；未读取招标证据库）",
        "signal_time_boundary": SIGNAL_TIME_BOUNDARY,
        "evaluated_at": evaluated_at_str,
        "currency": inputs["currency"],
        "inputs_note": inputs["note"],
        "inputs_sha256": inputs["sha256"],
        "data_class": inputs["data_class"],
        "data_class_label": DATA_CLASS_LABELS[inputs["data_class"]],
        "weights": dict(ranking_cfg.weights),
        "coarse_pass_min": ranking_cfg.coarse_pass_min,
        "entries": entries,
    }
