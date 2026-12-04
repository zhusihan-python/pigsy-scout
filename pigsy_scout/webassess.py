"""W3 收益评估组件：采购与博主两套模型的场景评估、服务端冻结解析、可编辑假设与不可变持久化。

设计约束：
- 严格复用 pigsy_scout/ranking.py（路径 A：procurement_batch@1.0.0）与
  pigsy_scout/creator.py（路径 B：creator_product@1.0.0）的既有门禁、粗排与净收益公式，
  确保 Web 与 CLI 逐项一致。
- opportunity_key 直接复用 pigsy_scout/webfollow.py 的 canonical_opportunity(run, item) 规则
  （采购 tender:{group_key}:{round_id}:{lot_id}、博主 creator:{platform}:{creator_id}:{candidate_id}），
  同时保留 run_id + item_key、lead_key、scope_key、轮次/标段与双数据性质，确保 W4/W5 与 W3
  使用同一商机标识互查引用。
- 博主解析严格读取 WorkbenchStore.get_run_evidence 返回的 verified 冻结候选与授权原件，
  绝不重读磁盘同名文件，即使原文件被替换或删除仍可正常打开与复查已存情景。
- 采购 fine.inputs_file 仅在具备冻结指纹（inputs_sha256）且能核对到 frozen_inputs 表原件或
  哈希一致文件时才加载；无法确认时如实列缺项，绝不拿当前磁盘同名文件当旧报价；缺候选时
  explicit_request=False、basis='tentative'，绝不默认 explicit_request=True/reported。
- 论坛等非采购/非博主连接器（如 stackexchange-forum）明确标为不兼容，绝不套用采购供货模型。
- 严格按最终筛选结论（final_outcome）门控；缺 buyer_id、无原文或 verified=False 时安全降级。
- 情景调整绝不改写原始 RFQ/买家确认或其出处；情景数量假设另存于 scenario_assumptions。
- 比较强制校验同对象、同币种、同周期、同来源性质；写入仅面向工作台或临时库，绝不触碰 data/ops-*。
- f-string 遵循外层双引号、表达式内单引号、不嵌套规则，保持 Python 3.11 兼容。
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import uuid

from . import config as cfg_mod
from . import creator as creator_mod
from . import find_tender, ocds, ranking, rules, webfollow

PROCUREMENT_MODEL_ID = f"{ranking.MODEL_ID}@{ranking.MODEL_VERSION}"
CREATOR_MODEL_ID = f"{creator_mod.MODEL_ID}@{creator_mod.MODEL_VERSION}"
SUPPORTED_MODELS = (PROCUREMENT_MODEL_ID, CREATOR_MODEL_ID)

MODEL_LABELS = {
    PROCUREMENT_MODEL_ID: "采购供货（整批）",
    CREATOR_MODEL_ID: "博主定制（首批 + 独立补货）",
}

MODEL_PERIODS = {
    PROCUREMENT_MODEL_ID: "单次整批（按所选标段/轮次测算）",
    CREATOR_MODEL_ID: "首批定制（补货另列独立情景）",
}

SOURCE_DATA_CLASSES = ("real", "replay", "operational", "simulated")
SOURCE_DATA_CLASS_LABELS = {
    "real": "真实在线接入（real）",
    "replay": "录制回放样本（replay）",
    "operational": "真实运营输入（operational）",
    "simulated": "模拟运营样本（simulated）",
}

ASSUMPTION_DATA_CLASSES = ("operational", "simulated")
ASSUMPTION_DATA_CLASS_LABELS = {
    "operational": "运营录入假设（operational）",
    "simulated": "模拟试算假设（simulated）",
}

SCENARIO_KINDS = ("baseline", "what_if")
SCENARIO_KIND_LABELS = {
    "baseline": "基准估算（引用原始证据）",
    "what_if": "试算情景（参数调整）",
}

CONFIDENCE_LABELS = {
    "high": "高（无暂定关键输入）",
    "medium": "中（1–3 项暂定输入）",
    "low": "低（超过 3 项暂定输入）",
}

CONCLUSION_LABELS = {
    "estimable": "可估算",
    "estimable_loss": "可估算（预计亏损）",
    "pending_inputs": "待核实（缺关键输入）",
    "infeasible": "待核实（数量不满足约束）",
    "roi_undefined": "待核实（峰值现金非正，ROI 无定义）",
    "coarse_failed": "未通过粗排（不精算）",
    "gate_verify": "待核实（门禁或原文未明）",
    "gate_rejected": "已淘汰（最终筛选未通过）",
    "gate_blocked": "已停止（门禁阻断）",
    "no_demand": "待核实（无需求证据）",
    "unsupported_source": "暂不适用收益模型（需先核实需求与交易方式）",
}

PROCUREMENT_FIELD_META = {
    "buyer_quantity": ("情景买家数量假设（不改写原始 RFQ）", "向买家核对明确采购数量"),
    "supplier_moq": ("供应方最低起订量（MOQ）", "向供应商核对最低起订量（MOQ 未知不得视为已满足）"),
    "purchase_quantity": ("手动指定采购量（仅手动模式生效）", "按买家量与 MOQ 确认实际下单量"),
    "sell_price_per_unit": ("预计售出单价", "核对买家目标价或可接受报价区间"),
    "sell_price_low": ("售出单价下限（保守）", "补充保守售价假设"),
    "sell_price_high": ("售出单价上限（乐观）", "补充乐观售价假设"),
    "unit_purchase_cost": ("单件采购成本", "向供应商询价获取单件出厂/含税采购价"),
    "packaging_per_unit": ("单件包装成本", "核对出口包装与贴标单件成本"),
    "freight_per_unit": ("单件跨境运费", "向货代询价获取目的地单件运费"),
    "freight_low": ("单件运费下限（乐观）", "补充运费乐观区间"),
    "freight_high": ("单件运费上限（保守）", "补充运费保守区间"),
    "tax_rate": ("税费比率（0–1，按收入计）", "核对目的国关税/增值税适用比率"),
    "sampling_cost": ("打样总成本", "向供应商核对打样费与寄样费"),
    "ops_labor_hours": ("跟单人工小时", "估算运营核实、询价与跟单人工小时"),
    "labor_hourly_rate": ("人工时薪", "按内部口径填写人工小时成本"),
    "other_fixed_cost": ("其他固定费用（默认 0；未知请勾选待补）", "核对认证、质检等额外固定费用，确认无此项请填 0"),
}

CREATOR_FIELD_META = {
    "creator_quantity": ("博主首批采购量", "与博主确认首批定制交付数量"),
    "supplier_moq": ("供应方最低起订量（MOQ）", "向工厂核对最低起订量（MOQ 未知不得视为已满足）"),
    "production_quantity": ("手动指定首批生产量（仅手动模式生效）", "核对实际排产数量"),
    "creator_price_per_unit": ("博主采购单价（非粉丝零售价）", "与博主核对向其供货的采购单价"),
    "creator_price_low": ("博主采购单价下限（保守）", "补充保守采购单价"),
    "creator_price_high": ("博主采购单价上限（乐观）", "补充乐观采购单价"),
    "unit_production_cost": ("单件生产成本", "向工厂询价单件生产成本"),
    "fulfillment_per_unit": ("单件包装与履约成本", "核对包装、贴标与物流履约单件成本"),
    "fulfillment_low": ("单件履约下限（乐观）", "补充履约乐观区间"),
    "fulfillment_high": ("单件履约上限（保守）", "补充履约保守区间"),
    "tax_rate": ("税费比率（0–1，按收入计）", "核对适用税费比率"),
    "design_cost": ("一次性设计成本", "核对工业/视觉设计一次性费用"),
    "sampling_cost": ("一次性打样成本", "向工厂核对打样与改样一次性费用"),
    "ops_labor_hours": ("首批跟单人工小时", "估算首批打样、沟通与履约工时"),
    "labor_hourly_rate": ("人工时薪", "按内部口径填写人工小时成本"),
    "other_fixed_cost": ("其他固定费用（无则显式填 0）", "核对其他固定支出，确无此项请显式填 0"),
    "payment.collection_days": ("交付后回款天数", "与博主约定交付后回款账期"),
}

RESTOCK_FIELD_META = {
    "quantity": ("补货数量", "填写预计补货数量（不得低于 MOQ）"),
    "creator_price_per_unit": ("补货博主采购单价", "确认补货批的博主采购单价"),
    "unit_production_cost": ("补货单件生产成本", "向工厂核对翻单单件生产成本"),
    "fulfillment_per_unit": ("补货单件履约成本", "核对补货包装物流单件成本"),
    "tax_rate": ("补货税费比率（0–1）", "核对补货批适用税率"),
    "ops_labor_hours": ("补货跟单人工小时", "估算补货批跟单工时"),
    "labor_hourly_rate": ("补货人工时薪", "填写补货批人工时薪"),
}

DEFAULT_WEIGHTS = {
    "demand_intensity": 0.35,
    "payer_identifiability": 0.25,
    "supply_fit": 0.25,
    "verify_cost": 0.15,
}
DEFAULT_SUPPLY_FIT_SCORES = {
    "strong": 1.0,
    "adequate": 0.7,
    "weak": 0.3,
}
DEFAULT_COARSE_PASS_MIN = 0.5

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS web_assessments (
    assessment_id        TEXT PRIMARY KEY,
    opportunity_key      TEXT NOT NULL,
    scout_id             TEXT NOT NULL,
    scout_version        TEXT NOT NULL,
    run_id               TEXT,
    item_key             TEXT,
    source_data_class    TEXT NOT NULL,
    data_class           TEXT NOT NULL,
    scenario_kind        TEXT NOT NULL,
    scenario_seq         INTEGER NOT NULL,
    scenario_name        TEXT NOT NULL,
    parent_assessment_id TEXT,
    model_id             TEXT NOT NULL,
    model_version        TEXT NOT NULL,
    default_model_id     TEXT NOT NULL,
    model_change_reason  TEXT,
    currency             TEXT NOT NULL,
    period               TEXT NOT NULL,
    evaluated_at         TEXT NOT NULL,
    created_at           TEXT NOT NULL,
    conclusion           TEXT NOT NULL,
    inputs_sha256        TEXT NOT NULL,
    snapshot_sha256      TEXT NOT NULL,
    candidate_json       TEXT NOT NULL,
    assumptions_json     TEXT NOT NULL,
    result_json          TEXT NOT NULL,
    changes_json         TEXT NOT NULL,
    context_json         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_assessments_opp
    ON web_assessments (opportunity_key, scenario_seq);
CREATE INDEX IF NOT EXISTS idx_web_assessments_run_item
    ON web_assessments (run_id, item_key, scenario_seq);
CREATE INDEX IF NOT EXISTS idx_web_assessments_scout
    ON web_assessments (scout_id, scout_version);
CREATE INDEX IF NOT EXISTS idx_web_assessments_class
    ON web_assessments (source_data_class, data_class);
"""


class AssessError(Exception):
    """收益评估输入校验、模型切换、归属校验或持久化错误。"""


class AssessNotFound(AssessError):
    """找不到指定的运行、条目或评估记录。"""


class AssessForbidden(AssessError):
    """越权归属或拒绝伪造上下文。"""


@dataclass(frozen=True)
class AssessmentContext:
    """商机与 Scout 上下文（正常入口必须由服务端 resolver 生成，绝不信任表单提交）。"""

    opportunity_key: str
    scout_id: str
    scout_version: str
    data_class: str  # 估算假设/指标性质：operational | simulated
    default_model_id: str
    currency: str
    evaluated_at: str
    source_connector: str
    source_data_class: str | None = None  # 来源性质：real | replay | operational | simulated
    ranking_config: ranking.RankingConfig | None = None
    run_id: str | None = None
    item_key: str | None = None
    lead_key: str | None = None
    scope_key: str | None = None
    round_id: str | None = None
    lot_id: str | None = None
    version_id: str | None = None
    ingest_channel: str | None = None
    rule_version: str = "1.0.0"
    period: str | None = None
    final_screening: dict | None = None
    unverified_inputs_note: str | None = None
    buyer_confirmation: dict | None = None
    trade_context: dict | None = None
    source_evidence_refs: tuple[dict, ...] = field(default_factory=tuple)
    inputs_sha256: str | None = None

    def resolved_source_data_class(self) -> str:
        return self.source_data_class or self.data_class

    def resolved_ranking_config(self, model_id: str) -> ranking.RankingConfig:
        if self.ranking_config is not None:
            return self.ranking_config
        return ranking.RankingConfig(
            model_id=model_id,
            inputs="",
            weights=dict(DEFAULT_WEIGHTS),
            supply_fit_scores=dict(DEFAULT_SUPPLY_FIT_SCORES),
            coarse_pass_min=DEFAULT_COARSE_PASS_MIN,
        )

    def to_dict(self) -> dict:
        rc = self.resolved_ranking_config(self.default_model_id)
        return {
            "opportunity_key": self.opportunity_key,
            "scout_id": self.scout_id,
            "scout_version": self.scout_version,
            "version_id": self.version_id,
            "run_id": self.run_id,
            "item_key": self.item_key,
            "lead_key": self.lead_key,
            "scope_key": self.scope_key,
            "round_id": self.round_id,
            "lot_id": self.lot_id,
            "ingest_channel": self.ingest_channel,
            "source_data_class": self.resolved_source_data_class(),
            "data_class": self.data_class,
            "default_model_id": self.default_model_id,
            "currency": self.currency,
            "evaluated_at": self.evaluated_at,
            "source_connector": self.source_connector,
            "rule_version": self.rule_version,
            "period": self.period,
            "final_screening": deepcopy(self.final_screening),
            "unverified_inputs_note": self.unverified_inputs_note,
            "buyer_confirmation": deepcopy(self.buyer_confirmation),
            "trade_context": deepcopy(self.trade_context),
            "source_evidence_refs": [dict(r) for r in self.source_evidence_refs],
            "inputs_sha256": self.inputs_sha256,
            "ranking_config": {
                "model_id": rc.model_id,
                "inputs": rc.inputs,
                "weights": dict(rc.weights),
                "supply_fit_scores": dict(rc.supply_fit_scores),
                "coarse_pass_min": rc.coarse_pass_min,
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AssessmentContext":
        rc_raw = data.get("ranking_config")
        rc = None
        if isinstance(rc_raw, dict):
            rc = ranking.RankingConfig(
                model_id=rc_raw["model_id"],
                inputs=rc_raw.get("inputs", ""),
                weights=dict(rc_raw["weights"]),
                supply_fit_scores=dict(rc_raw["supply_fit_scores"]),
                coarse_pass_min=float(rc_raw["coarse_pass_min"]),
            )
        return cls(
            opportunity_key=data["opportunity_key"],
            scout_id=data["scout_id"],
            scout_version=data["scout_version"],
            version_id=data.get("version_id"),
            data_class=data["data_class"],
            source_data_class=data.get("source_data_class") or data["data_class"],
            default_model_id=data["default_model_id"],
            currency=data["currency"],
            evaluated_at=data["evaluated_at"],
            source_connector=data["source_connector"],
            ranking_config=rc,
            run_id=data.get("run_id"),
            item_key=data.get("item_key"),
            lead_key=data.get("lead_key"),
            scope_key=data.get("scope_key"),
            round_id=data.get("round_id"),
            lot_id=data.get("lot_id"),
            ingest_channel=data.get("ingest_channel"),
            rule_version=data.get("rule_version", "1.0.0"),
            period=data.get("period"),
            final_screening=deepcopy(data.get("final_screening")),
            unverified_inputs_note=data.get("unverified_inputs_note"),
            buyer_confirmation=deepcopy(data.get("buyer_confirmation")),
            trade_context=deepcopy(data.get("trade_context")),
            source_evidence_refs=tuple(data.get("source_evidence_refs") or ()),
            inputs_sha256=data.get("inputs_sha256"),
        )


@dataclass(frozen=True)
class ResolvedRunItem:
    """服务端 resolver 返回的权威商机上下文与冻结数据。"""

    run_id: str
    item_key: str
    opportunity_key: str
    context: AssessmentContext | None
    candidate: dict | None
    evidence_rows: list[dict]
    run_meta: dict
    item_meta: dict
    model_supported: bool = True
    unsupported_reason: str | None = None
    canonical_info: dict = field(default_factory=dict)


def _canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_obj(obj) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _utc_now() -> str:
    return ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0))


def _parse_evaluated_at(text: str) -> datetime:
    if not isinstance(text, str) or not text.strip():
        raise AssessError("evaluated_at 不能为空，须为带时区的 UTC ISO 8601 时间")
    try:
        dt = rules.parse_utc_timestamp(text.strip())
    except ValueError as exc:
        raise AssessError(f"evaluated_at 格式非法（{text!r}）：{exc}") from None
    return dt


def _split_model_id(model_id: str) -> tuple[str, str]:
    if model_id not in SUPPORTED_MODELS:
        raise AssessError(
            f"不支持的模型 {model_id!r}；当前仅支持 {' / '.join(SUPPORTED_MODELS)}"
        )
    name, version = model_id.split("@", 1)
    return name, version


def _validate_context(context: AssessmentContext) -> None:
    if not isinstance(context.opportunity_key, str) or not context.opportunity_key.strip():
        raise AssessError("opportunity_key 必须为非空字符串")
    if not isinstance(context.scout_id, str) or not context.scout_id.strip():
        raise AssessError("scout_id 必须为非空字符串")
    if not isinstance(context.scout_version, str) or not context.scout_version.strip():
        raise AssessError("scout_version 必须为非空字符串")
    if context.data_class not in ASSUMPTION_DATA_CLASSES:
        raise AssessError(
            f"data_class（估算假设性质）必须为 {' / '.join(ASSUMPTION_DATA_CLASSES)} 之一，"
            f"实际为 {context.data_class!r}"
        )
    src_dc = context.resolved_source_data_class()
    if src_dc not in SOURCE_DATA_CLASSES:
        raise AssessError(
            f"source_data_class（来源性质）必须为 {' / '.join(SOURCE_DATA_CLASSES)} 之一，"
            f"实际为 {src_dc!r}"
        )
    if context.default_model_id not in SUPPORTED_MODELS:
        raise AssessError(f"default_model_id 不支持：{context.default_model_id!r}")
    if not isinstance(context.currency, str) or not context.currency.strip():
        raise AssessError("currency 必须为非空字符串")
    _parse_evaluated_at(context.evaluated_at)


def canonical_opportunity_info(
    run_row: dict,
    item: dict,
    *,
    evidence_rows: list[dict] | None = None,
    creator_candidate: dict | None = None,
) -> dict:
    """直接复用 webfollow.canonical_opportunity，确保 W3 与 W4/W5 使用完全一致的 opportunity_key。"""

    return webfollow.canonical_opportunity(
        run_row,
        item,
        evidence_rows=evidence_rows,
        creator_candidate=creator_candidate,
    )


def parse_procurement_inputs_text(text: str, label: str = "<frozen>") -> dict:
    """从已冻结文本解析并校验采购经济样本（不依赖磁盘文件，校验规则与 ranking.load_inputs 一致）。"""

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AssessError(f"{label} 不是合法 JSON：{exc}") from None
    if not isinstance(raw, dict):
        raise AssessError(f"{label} 应为 JSON 对象")
    data_class = raw.get("data_class")
    if data_class not in ranking.DATA_CLASSES:
        raise AssessError(f"{label} 的 data_class 须为 {' / '.join(ranking.DATA_CLASSES)} 之一")
    currency = raw.get("currency")
    if not isinstance(currency, str) or not currency.strip():
        raise AssessError(f"{label} 缺少非空 currency")
    candidates = raw.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise AssessError(f"{label} 的 candidates 应为非空数组")
    seen = set()
    for cand in candidates:
        validate_procurement_candidate(cand, currency.strip())
        cid = cand["candidate_id"]
        if cid in seen:
            raise AssessError(f"{label} 重复的 candidate_id：{cid}")
        seen.add(cid)
    return {
        "data_class": data_class,
        "currency": currency.strip(),
        "note": raw.get("note") if isinstance(raw.get("note"), str) else None,
        "candidates": candidates,
        "sha256": _text_sha256(text),
    }


def freeze_procurement_inputs(wb, inputs_path: str | Path) -> dict:
    """将采购经济样本原件写入工作台 frozen_inputs 表并返回 {inputs_file, inputs_sha256}，供配置/运行绑定指纹。"""

    path = Path(inputs_path)
    text = path.read_text(encoding="utf-8")
    parsed = parse_procurement_inputs_text(text, str(path))
    digest = parsed["sha256"]
    with wb._conn(write=True) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO frozen_inputs (sha256, raw_text, created_at) VALUES (?, ?, ?)",
            (digest, text, _utc_now()),
        )
    return {
        "inputs_file": str(inputs_path),
        "inputs_sha256": digest,
        "data_class": parsed["data_class"],
        "currency": parsed["currency"],
    }


# ---------------------------------------------------------------- 服务端 Resolver（对接 WorkbenchStore）


class WorkbenchResolver:
    """服务端权威解析器：严格经 WorkbenchStore.get_run_item / get_run_evidence 获取冻结状态。

    - 博主：严格读取 get_run_evidence 中 verified 的冻结候选与授权原件，绝不重读磁盘路径。
    - 采购：fine.inputs_file 仅在具备冻结指纹且能核对 frozen_inputs 表或哈希一致文件时加载，
      否则列缺项（绝不把当前磁盘同名文件当旧报价，且缺候选时 explicit_request=False/tentative）。
    - 论坛等非采购/博主连接器：明确返回 model_supported=False，绝不套用采购模型。
    """

    def __init__(self, workbench_store):
        self.wb = workbench_store

    def _read_frozen_input_text(self, sha256: str) -> str | None:
        if not sha256:
            return None
        try:
            with self.wb._conn() as conn:
                row = conn.execute(
                    "SELECT raw_text FROM frozen_inputs WHERE sha256 = ?",
                    (sha256,),
                ).fetchone()
            if row is not None and isinstance(row["raw_text"], str):
                if _text_sha256(row["raw_text"]) == sha256:
                    return row["raw_text"]
        except Exception:
            return None
        return None

    def resolve(self, run_id: str, item_key: str) -> ResolvedRunItem:
        try:
            bundle = self.wb.get_run_item(run_id, item_key)
        except Exception as exc:
            raise AssessNotFound(str(exc)) from None

        run_row = bundle["run"]
        item = bundle["item"]
        evidence = list(bundle["evidence"])
        version = bundle.get("version") or self.wb.get_version(run_row["version_id"])

        if run_row.get("status") != "succeeded":
            raise AssessError(
                f"运行 {run_id} 状态为 {run_row.get('status')!r}（非 succeeded），不能建立收益评估"
            )

        cfg = version["config"]
        coarse_cfg = cfg["coarse"]
        fine_cfg = cfg["fine"]
        screen_cfg = cfg["screening"]
        connector = run_row["connector"]
        final_screening = {
            "final_outcome": item.get("final_outcome"),
            "rule_outcome": item.get("rule_outcome"),
            "extra_outcome": item.get("extra_outcome"),
            "reason_code": item.get("reason_code"),
            "reason": item.get("reason"),
            "decision_id": item.get("decision_id"),
            "task_id": item.get("task_id"),
        }
        source_data_class = run_row["data_class"]

        # 论坛或其他非采购/非博主连接器：绝不套用采购供货或博主定制模型
        if connector not in (find_tender.CONNECTOR, cfg_mod.OPERATOR_CONNECTOR):
            canon = canonical_opportunity_info(run_row, item, evidence_rows=evidence)
            reason = (
                f"来源连接器 {connector!r}（如社区/论坛帖子）尚未转化为采购标段或已授权博主定制候选，"
                "不套用采购供货（procurement_batch@1.0.0）或博主定制（creator_product@1.0.0）模型；"
                "请先人工核实需求、付款方与授权后再建对应商机评估"
            )
            return ResolvedRunItem(
                run_id=run_row["run_id"],
                item_key=item["item_key"],
                opportunity_key=canon["opportunity_key"],
                context=None,
                candidate=None,
                evidence_rows=evidence,
                run_meta=run_row,
                item_meta=item,
                model_supported=False,
                unsupported_reason=reason,
                canonical_info=canon,
            )

        default_model = fine_cfg.get("model_id") or (
            CREATOR_MODEL_ID if connector == cfg_mod.OPERATOR_CONNECTOR else PROCUREMENT_MODEL_ID
        )
        ranking_cfg = ranking.RankingConfig(
            model_id=default_model,
            inputs=fine_cfg.get("inputs_file") or "",
            weights=dict(coarse_cfg["weights"]),
            supply_fit_scores=dict(coarse_cfg["supply_fit_scores"]),
            coarse_pass_min=float(coarse_cfg["coarse_pass_min"]),
        )

        if connector == cfg_mod.OPERATOR_CONNECTOR:
            return self._resolve_creator(
                run_row=run_row,
                item=item,
                evidence=evidence,
                ranking_cfg=ranking_cfg,
                default_model=default_model,
                final_screening=final_screening,
                source_data_class=source_data_class,
            )

        return self._resolve_procurement(
            run_row=run_row,
            item=item,
            evidence=evidence,
            screen_cfg=screen_cfg,
            fine_cfg=fine_cfg,
            ranking_cfg=ranking_cfg,
            default_model=default_model,
            final_screening=final_screening,
            source_data_class=source_data_class,
        )

    def _resolve_creator(
        self,
        *,
        run_row: dict,
        item: dict,
        evidence: list[dict],
        ranking_cfg: ranking.RankingConfig,
        default_model: str,
        final_screening: dict,
        source_data_class: str,
    ) -> ResolvedRunItem:
        # 严格从 W2 get_run_evidence 读取 verified 冻结候选与授权原件，绝不重读磁盘原路径
        if not evidence:
            raise AssessError(f"运行 {run_row['run_id']} 条目 {item['item_key']} 缺少冻结博主证据，拒绝重读磁盘文件")
        ev = evidence[0]
        if not ev.get("verified") or not isinstance(ev.get("candidate"), dict) or not isinstance(ev.get("authorization"), dict):
            vstatus = ev.get("verify_status") or "unverified"
            raise AssessError(
                f"博主冻结候选或授权原件未通过校验（verify_status={vstatus}），拒绝重读磁盘同名文件进行越权补全"
            )

        cand = deepcopy(ev["candidate"])
        if cand.get("authorization") != ev["authorization"]:
            raise AssessError("博主冻结候选内的授权段与独立冻结授权原件不一致，拒绝继续评估")

        canon = canonical_opportunity_info(run_row, item, evidence_rows=evidence, creator_candidate=cand)
        currency = ev.get("currency") or (cand.get("product") or {}).get("currency") or "USD"
        raw_dc = ev.get("data_class") or canon["data_class"]
        assumption_dc = "operational" if raw_dc in ("real", "operational") else "simulated"
        frozen_sha = ev.get("candidate_sha256") or ev.get("inputs_sha256") or run_row.get("input_sha256")

        ctx = AssessmentContext(
            opportunity_key=canon["opportunity_key"],
            scout_id=run_row["scout_id"],
            scout_version=run_row["version_tag"],
            version_id=run_row["version_id"],
            run_id=run_row["run_id"],
            item_key=item["item_key"],
            lead_key=canon["lead_key"],
            scope_key=canon["scope_key"],
            round_id=canon["round_id"],
            lot_id=canon["lot_id"],
            ingest_channel=run_row.get("ingest_channel"),
            source_data_class=source_data_class,
            data_class=assumption_dc,
            default_model_id=default_model,
            currency=currency,
            evaluated_at=run_row["evaluated_at"],
            source_connector=run_row["connector"],
            ranking_config=ranking_cfg,
            rule_version=creator_mod.RULE_VERSION,
            final_screening=final_screening,
            source_evidence_refs=tuple(
                {
                    "source": e_row.get("source"),
                    "candidate_id": e_row.get("candidate_id"),
                    "evidence_ref": e_row.get("evidence_ref"),
                    "candidate_sha256": e_row.get("candidate_sha256"),
                    "authorization_sha256": e_row.get("authorization_sha256"),
                    "inputs_sha256": e_row.get("inputs_sha256"),
                    "verified": e_row.get("verified", False),
                }
                for e_row in evidence
            ),
            inputs_sha256=frozen_sha,
        )
        return ResolvedRunItem(
            run_id=run_row["run_id"],
            item_key=item["item_key"],
            opportunity_key=canon["opportunity_key"],
            context=ctx,
            candidate=cand,
            evidence_rows=evidence,
            run_meta=run_row,
            item_meta=item,
            model_supported=True,
            canonical_info=canon,
        )

    def _resolve_procurement(
        self,
        *,
        run_row: dict,
        item: dict,
        evidence: list[dict],
        screen_cfg: dict,
        fine_cfg: dict,
        ranking_cfg: ranking.RankingConfig,
        default_model: str,
        final_screening: dict,
        source_data_class: str,
    ) -> ResolvedRunItem:
        from . import workbench as wb_mod

        canon = canonical_opportunity_info(run_row, item, evidence_rows=evidence)
        matched_cand = None
        assumption_dc = canon["data_class"]
        currency = None
        inputs_sha = None
        unverified_note = None

        inputs_file = (fine_cfg.get("inputs_file") or "").strip()
        expected_sha = (
            (run_row.get("summary") or {}).get("fine_inputs_sha256")
            or fine_cfg.get("inputs_sha256")
            or run_row.get("fine_inputs_sha256")
            or ""
        ).strip()

        if expected_sha:
            # 必须先核对 frozen_inputs 表中的当次原件；如表内无则仅当磁盘文件 sha256 严格一致时才加载
            raw_text = self._read_frozen_input_text(expected_sha)
            if raw_text is None and inputs_file:
                try:
                    resolved_path = wb_mod.resolve_project_file(
                        self.wb.project_dir, inputs_file, self.wb.extra_roots
                    )
                    disk_text = resolved_path.read_text(encoding="utf-8")
                    if _text_sha256(disk_text) == expected_sha:
                        raw_text = disk_text
                except Exception:
                    raw_text = None
            if raw_text is not None:
                try:
                    loaded = parse_procurement_inputs_text(raw_text, inputs_file or expected_sha[:12])
                    found = next(
                        (
                            c
                            for c in loaded["candidates"]
                            if c["ocid"] == item["ocid"]
                            and c["round_id"] == item["round_id"]
                            and c["lot_id"] == item["lot_id"]
                        ),
                        None,
                    )
                    if found is not None:
                        matched_cand = deepcopy(found)
                        assumption_dc = loaded["data_class"]
                        currency = loaded["currency"]
                        inputs_sha = loaded["sha256"]
                except AssessError as exc:
                    unverified_note = f"冻结经济样本校验失败（{exc}），已按缺项处理"
            else:
                unverified_note = (
                    f"采购经济样本指纹（{expected_sha[:12]}…）无法在冻结原件库或匹配文件中复核，"
                    "拒绝拿当前磁盘同名文件充当旧报价，已按缺项展示"
                )
        elif inputs_file:
            unverified_note = (
                f"配置声明了参考成本文件 {inputs_file}，但本次运行未绑定其 sha256 指纹与冻结原件，"
                "拒绝直接读取当前磁盘同名文件充当旧报价，已按缺项展示"
            )

        if matched_cand is None:
            # 缺候选时绝不默认 explicit_request=True 或 reported，全部如实标为待核实/暂定
            ev_currency = next((row.get("currency") for row in evidence if row.get("verified") and row.get("currency")), None)
            currency = ev_currency or "USD"
            matched_cand = {
                "candidate_id": item["item_key"],
                "ocid": item["ocid"],
                "round_id": item["round_id"],
                "lot_id": item["lot_id"],
                "demand": {
                    "buyer_quantity": None,
                    "explicit_request": False,
                    "basis": "tentative",
                    "source": f"运行 {run_row['run_id']} 冻结公告（未提供经指纹核对的采购数量与 RFQ 核实记录，明确请求与数量均待人工核实）",
                },
                "supply_fit": {
                    "category": "unassessed",
                    "note": "尚未完成国内供给适配核实",
                    "basis": "tentative",
                    "source": f"运行 {run_row['run_id']} 初始待核实记录",
                },
                "verify_cost": {
                    "estimated_hours": None,
                    "basis": "tentative",
                    "source": f"运行 {run_row['run_id']} 尚未评估核实工时",
                },
                "procurement": None,
            }

        ctx = AssessmentContext(
            opportunity_key=canon["opportunity_key"],
            scout_id=run_row["scout_id"],
            scout_version=run_row["version_tag"],
            version_id=run_row["version_id"],
            run_id=run_row["run_id"],
            item_key=item["item_key"],
            lead_key=canon["lead_key"],
            scope_key=canon["scope_key"],
            round_id=canon["round_id"],
            lot_id=canon["lot_id"],
            ingest_channel=run_row.get("ingest_channel"),
            source_data_class=source_data_class,
            data_class=assumption_dc,
            default_model_id=default_model,
            currency=currency,
            evaluated_at=run_row["evaluated_at"],
            source_connector=run_row["connector"],
            ranking_config=ranking_cfg,
            rule_version=screen_cfg.get("tender_deadline_version") or "1.0.0",
            final_screening=final_screening,
            unverified_inputs_note=unverified_note,
            source_evidence_refs=tuple(
                {
                    "source": r.get("source"),
                    "ocid": r.get("ocid"),
                    "release_id": r.get("release_id"),
                    "release_date": r.get("release_date"),
                    "observed_at": r.get("observed_at"),
                    "raw_sha256": r.get("raw_sha256"),
                    "verified": r.get("verified", True),
                }
                for r in evidence
            ),
            inputs_sha256=inputs_sha,
        )
        return ResolvedRunItem(
            run_id=run_row["run_id"],
            item_key=item["item_key"],
            opportunity_key=canon["opportunity_key"],
            context=ctx,
            candidate=matched_cand,
            evidence_rows=evidence,
            run_meta=run_row,
            item_meta=item,
            model_supported=True,
            canonical_info=canon,
        )


# ---------------------------------------------------------------- 采购证据安全归一化与降级


def _extract_ocds_buyer_and_title(raw_json: str) -> tuple[str | None, str | None, str | None]:
    try:
        doc = json.loads(raw_json)
    except (ValueError, TypeError):
        return None, None, None
    if not isinstance(doc, dict):
        return None, None, None
    buyer = doc.get("buyer") if isinstance(doc.get("buyer"), dict) else {}
    tender = doc.get("tender") if isinstance(doc.get("tender"), dict) else {}
    b_id = buyer.get("id") if isinstance(buyer.get("id"), str) and buyer.get("id").strip() else None
    b_name = buyer.get("name") if isinstance(buyer.get("name"), str) and buyer.get("name").strip() else None
    title = tender.get("title") if isinstance(tender.get("title"), str) and tender.get("title").strip() else None
    return b_id, b_name, title


def _normalize_evidence_rows(evidence_rows) -> tuple[list[dict], list[dict]]:
    """把 sqlite3.Row 或 WorkbenchStore.get_run_evidence 字典归一化为 (可用原文行, 缺失/未校验行)。"""

    if not evidence_rows:
        return [], []
    verified_rows: list[dict] = []
    degraded_rows: list[dict] = []
    for raw_row in evidence_rows:
        row = dict(raw_row) if isinstance(raw_row, dict) else {k: raw_row[k] for k in raw_row.keys()}
        verified_flag = row.get("verified", True)
        raw_text = row.get("raw_json")
        has_valid_raw = False
        parsed_bid, parsed_bname, parsed_title = None, None, None
        if verified_flag is not False and isinstance(raw_text, str) and raw_text.strip():
            try:
                parsed_doc = json.loads(raw_text)
                if isinstance(parsed_doc, dict):
                    has_valid_raw = True
                    parsed_bid, parsed_bname, parsed_title = _extract_ocds_buyer_and_title(raw_text)
            except ValueError:
                has_valid_raw = False

        ts_ok = True
        for ts_key in ("observed_at", "release_date"):
            ts_val = row.get(ts_key)
            if not isinstance(ts_val, str) or not ts_val.strip():
                ts_ok = False
                break
            try:
                rules.parse_utc_timestamp(ts_val)
            except ValueError:
                ts_ok = False
                break

        norm = dict(row)
        norm.setdefault("buyer_id", parsed_bid)
        if not norm.get("buyer_id") and parsed_bid:
            norm["buyer_id"] = parsed_bid
        norm.setdefault("buyer_name", parsed_bname)
        if not norm.get("buyer_name") and parsed_bname:
            norm["buyer_name"] = parsed_bname
        norm.setdefault("title", parsed_title)
        if not norm.get("title") and parsed_title:
            norm["title"] = parsed_title
        norm.setdefault("notice_url", None)
        norm.setdefault("tender_status", None)
        norm.setdefault("tender_period_end", None)
        norm.setdefault("amount", None)
        norm.setdefault("currency", None)
        has_release_id = isinstance(norm.get("release_id"), str) and bool(norm["release_id"].strip())

        if has_valid_raw and ts_ok and has_release_id:
            norm["verified"] = True
            verified_rows.append(norm)
        else:
            norm["verified"] = False
            norm["raw_json"] = None
            degraded_rows.append(norm)
    return verified_rows, degraded_rows


def _serialize_evidence_rows(evidence_rows) -> list[dict]:
    if not evidence_rows:
        return []
    out = []
    for raw_row in evidence_rows:
        row = dict(raw_row) if isinstance(raw_row, dict) else {k: raw_row[k] for k in raw_row.keys()}
        out.append(row)
    return out


# ---------------------------------------------------------------- 模型兼容性


def compatible_models(candidate: dict | None, *, source_connector: str = "") -> list[dict]:
    """判断当前候选与哪些收益模型兼容，用于页面呈现与模型改选门控。"""

    has_creator_early = all(
        isinstance((candidate or {}).get(k), dict) for k in ("creator", "authorization", "commitment", "product", "payment")
    ) and isinstance(((candidate or {}).get("demand") or {}).get("audience_signals"), list)
    # YouTube 公开查询的原始条目只有博主画像；经单条需求人工复核后才带博主身份、授权记录、受众信号与首批产品结构
    reviewed_youtube_demand = source_connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR and has_creator_early
    if source_connector and source_connector not in (find_tender.CONNECTOR, cfg_mod.OPERATOR_CONNECTOR) \
            and not reviewed_youtube_demand:
        return [
            {
                "model_id": PROCUREMENT_MODEL_ID,
                "label": MODEL_LABELS[PROCUREMENT_MODEL_ID],
                "compatible": False,
                "reason": f"来源连接器 {source_connector!r}（非公开采购接口）不直接套用采购供货模型",
            },
            {
                "model_id": CREATOR_MODEL_ID,
                "label": MODEL_LABELS[CREATOR_MODEL_ID],
                "compatible": False,
                "reason": f"来源连接器 {source_connector!r} 缺少博主身份、授权记录与定制首批结构，不兼容博主定制模型",
            },
        ]

    cand = candidate or {}
    has_proc_id = all(
        isinstance(cand.get(k), str) and cand[k].strip()
        for k in ("ocid", "round_id", "lot_id")
    )
    has_proc_demand = isinstance(cand.get("demand"), dict) and (
        "buyer_quantity" in cand["demand"] or "explicit_request" in cand["demand"]
    )
    proc_ok = has_proc_id and has_proc_demand and source_connector != cfg_mod.OPERATOR_CONNECTOR
    if proc_ok:
        proc_reason = "具备招标采购标识（OCID/轮次/标段）与需求输入，适用采购供货整批模型"
    else:
        proc_reason = "缺少招标采购标识（ocid/round_id/lot_id）或来源为运营博主文件，不兼容采购供货模型"

    has_creator = all(
        isinstance(cand.get(k), dict)
        for k in ("creator", "authorization", "commitment", "product", "payment")
    ) and isinstance((cand.get("demand") or {}).get("audience_signals"), list)
    if has_creator and reviewed_youtube_demand:
        creator_reason = "YouTube 公开候选经单条需求人工复核：具备博主身份、授权记录、受众信号与首批产品结构，适用博主定制模型"
    elif has_creator:
        creator_reason = "具备博主身份、授权记录、受众信号与首批产品结构，适用博主定制模型"
    else:
        creator_reason = "缺少博主身份、授权记录、受众信号或产品/回款结构，不兼容博主定制模型"

    return [
        {
            "model_id": PROCUREMENT_MODEL_ID,
            "label": MODEL_LABELS[PROCUREMENT_MODEL_ID],
            "compatible": proc_ok,
            "reason": proc_reason,
        },
        {
            "model_id": CREATOR_MODEL_ID,
            "label": MODEL_LABELS[CREATOR_MODEL_ID],
            "compatible": has_creator,
            "reason": creator_reason,
        },
    ]


def _check_model_selection(
    candidate: dict,
    *,
    context: AssessmentContext,
    model_id: str | None,
    model_change_reason: str | None,
) -> tuple[str, str | None]:
    chosen = model_id or context.default_model_id
    _split_model_id(chosen)
    compat = {
        item["model_id"]: item
        for item in compatible_models(candidate, source_connector=context.source_connector)
    }
    if not compat[chosen]["compatible"]:
        raise AssessError(f"无法选用模型 {chosen}：{compat[chosen]['reason']}")
    reason = model_change_reason.strip() if isinstance(model_change_reason, str) else ""
    if chosen != context.default_model_id:
        if not reason:
            raise AssessError(
                f"已将默认模型 {context.default_model_id} 改选为 {chosen}，必须填写改选原因（model_change_reason）"
            )
        return chosen, reason
    return chosen, (reason or None)


# ---------------------------------------------------------------- 采购与博主候选校验


def validate_procurement_candidate(candidate: dict, currency: str) -> None:
    """复用 ranking.py 的全部字段、类型、有限数与区间规则校验单个采购候选。"""

    if not isinstance(candidate, dict):
        raise AssessError("采购候选必须为对象")
    where = f"候选 {candidate.get('candidate_id', '?')}"
    for key in ("candidate_id", "ocid", "round_id", "lot_id"):
        val = candidate.get(key)
        if not isinstance(val, str) or not val.strip():
            raise AssessError(f"{where}.{key} 应为非空字符串")
    for section in ("demand", "supply_fit", "verify_cost"):
        if not isinstance(candidate.get(section), dict):
            raise AssessError(f"{where}.{section} 应为对象")
    procurement = candidate.get("procurement")
    if procurement is not None and not isinstance(procurement, dict):
        raise AssessError(f"{where}.procurement 应为对象或 null")
    if "buyer_quantity" not in candidate["demand"]:
        raise AssessError(f"{where}.demand 缺少字段：buyer_quantity")
    if "explicit_request" not in candidate["demand"]:
        raise AssessError(f"{where}.demand 缺少字段：explicit_request")
    if not isinstance(candidate["demand"]["explicit_request"], bool):
        raise AssessError(f"{where}.demand.explicit_request 应为布尔值")
    if "category" not in candidate["supply_fit"]:
        raise AssessError(f"{where}.supply_fit 缺少字段：category")
    category = candidate["supply_fit"]["category"]
    if not isinstance(category, str) or not category.strip():
        raise AssessError(f"{where}.supply_fit.category 应为非空字符串")
    if "estimated_hours" not in candidate["verify_cost"]:
        raise AssessError(f"{where}.verify_cost 缺少字段：estimated_hours")

    try:
        ranking._check_number(candidate["demand"], "buyer_quantity", f"{where}.demand", positive=True)
        ranking._check_number(candidate["verify_cost"], "estimated_hours", f"{where}.verify_cost")
        ranking._check_basis_source(candidate["demand"], f"{where}.demand")
        ranking._check_basis_source(candidate["supply_fit"], f"{where}.supply_fit")
        ranking._check_basis_source(candidate["verify_cost"], f"{where}.verify_cost")
        if procurement is not None:
            ranking._check_procurement(procurement, f"{where}.procurement", currency)
            if "buyer_quantity" in procurement and (
                procurement["buyer_quantity"] != candidate["demand"].get("buyer_quantity")
            ):
                raise ranking.RankingError(
                    f"{where}.procurement.buyer_quantity={procurement['buyer_quantity']!r} "
                    f"与 demand.buyer_quantity={candidate['demand'].get('buyer_quantity')!r} 不一致："
                    "买家数量只以 demand.buyer_quantity 为准"
                )
    except ranking.RankingError as exc:
        raise AssessError(str(exc)) from None


def validate_creator_candidate(candidate: dict, currency: str) -> None:
    """复用 creator._check_candidate 校验单个博主候选（拒绝未知键、粉丝零售价、补货一次性费用等）。"""

    try:
        creator_mod._check_candidate(candidate, "候选", currency, set())
    except creator_mod.CreatorError as exc:
        raise AssessError(str(exc)) from None


def _validate_scenario_assumptions(assumptions: dict | None) -> dict:
    if not assumptions:
        return {}
    if not isinstance(assumptions, dict):
        raise AssessError("scenario_assumptions 必须为对象")
    allowed = {"buyer_quantity"}
    unknown = sorted(assumptions.keys() - allowed)
    if unknown:
        raise AssessError(f"scenario_assumptions 包含未知字段：{', '.join(unknown)}")
    clean = {}
    if "buyer_quantity" in assumptions:
        entry = assumptions["buyer_quantity"]
        if not isinstance(entry, dict):
            raise AssessError("scenario_assumptions.buyer_quantity 应为对象 {value, basis, source}")
        val = entry.get("value")
        try:
            ranking._check_number({"buyer_quantity": val}, "buyer_quantity", "scenario_assumptions", positive=True)
        except ranking.RankingError as exc:
            raise AssessError(str(exc)) from None
        basis = _check_basis(entry.get("basis"), "scenario_assumptions.buyer_quantity.basis")
        src = _require_edit_source(entry.get("source"))
        clean["buyer_quantity"] = {"value": val, "basis": basis, "source": src}
    return clean


def _apply_procurement_assumptions_for_calc(candidate: dict, assumptions: dict) -> dict:
    """构造仅用于公式计算的临时副本；原始 candidate['demand'] 绝不修改。"""

    calc = deepcopy(candidate)
    if "buyer_quantity" in assumptions:
        qty_entry = assumptions["buyer_quantity"]
        calc["demand"]["buyer_quantity"] = qty_entry["value"]
        calc["demand"]["basis"] = qty_entry["basis"]
        if isinstance(calc.get("procurement"), dict) and "buyer_quantity" in calc["procurement"]:
            calc["procurement"]["buyer_quantity"] = qty_entry["value"]
    return calc


# ---------------------------------------------------------------- 采购路径评估


def _procurement_missing_items(calc_candidate: dict) -> list[dict]:
    procurement = calc_candidate.get("procurement")
    buyer_qty = calc_candidate["demand"].get("buyer_quantity")
    missing_keys = [
        key
        for key in ranking.REQUIRED_KEYS
        if (procurement is None or procurement.get(key) is None)
        and not (key == "buyer_quantity" and buyer_qty is not None)
    ]
    if procurement is not None and "other_fixed_cost" in procurement and procurement["other_fixed_cost"] is None:
        if "other_fixed_cost" not in missing_keys:
            missing_keys.append("other_fixed_cost")
    return [
        {
            "key": key,
            "label": PROCUREMENT_FIELD_META.get(key, (key, "补齐该项数据"))[0],
            "next_action": PROCUREMENT_FIELD_META.get(key, (key, "补齐该项数据"))[1],
        }
        for key in missing_keys
    ]


def _procurement_input_rows(candidate: dict, assumptions: dict, currency: str) -> list[dict]:
    demand = candidate["demand"]
    procurement = candidate.get("procurement")
    item_basis = (procurement or {}).get("item_basis") or {}
    item_source = (procurement or {}).get("item_source") or {}
    rows = []

    orig_bq = demand.get("buyer_quantity")
    rows.append(
        {
            "key": "original_demand.buyer_quantity",
            "label": "原始 RFQ 买家数量（只读，不随试算改写）",
            "value": orig_bq,
            "missing": orig_bq is None,
            "required": False,
            "basis": demand["basis"],
            "basis_label": ranking.BASIS_LABELS[demand["basis"]],
            "source": demand["source"],
            "editable": False,
        }
    )

    if "buyer_quantity" in assumptions:
        q_assump = assumptions["buyer_quantity"]
        rows.append(
            {
                "key": "buyer_quantity",
                "label": PROCUREMENT_FIELD_META["buyer_quantity"][0],
                "value": q_assump["value"],
                "missing": q_assump["value"] is None,
                "required": True,
                "basis": q_assump["basis"],
                "basis_label": ranking.BASIS_LABELS[q_assump["basis"]],
                "source": q_assump["source"],
                "editable": True,
            }
        )
    else:
        rows.append(
            {
                "key": "buyer_quantity",
                "label": PROCUREMENT_FIELD_META["buyer_quantity"][0],
                "value": orig_bq,
                "missing": orig_bq is None,
                "required": True,
                "basis": demand["basis"],
                "basis_label": ranking.BASIS_LABELS[demand["basis"]],
                "source": demand["source"],
                "editable": True,
            }
        )

    default_basis = procurement["basis"] if procurement else "tentative"
    default_source = procurement["source"] if procurement else "未提供经核对的采购与成本输入（待补）"
    for key in ranking.PROCUREMENT_KEYS:
        val = None if procurement is None else procurement.get(key)
        is_omitted_other = key == "other_fixed_cost" and procurement is not None and key not in procurement
        if is_omitted_other:
            val = 0.0
        required = key in ranking.REQUIRED_KEYS or (
            key == "other_fixed_cost" and procurement is not None and key in procurement and procurement[key] is None
        )
        missing = val is None and (required or procurement is None)
        basis = item_basis.get(key, default_basis) if procurement is not None else "tentative"
        source = (
            "未单独列明，按 0 计（同 M2.2 口径）"
            if is_omitted_other
            else (item_source.get(key, default_source) if procurement is not None else default_source)
        )
        rows.append(
            {
                "key": key,
                "label": PROCUREMENT_FIELD_META.get(key, (key, ""))[0],
                "value": val,
                "missing": missing,
                "required": required,
                "basis": basis,
                "basis_label": ranking.BASIS_LABELS[basis],
                "source": source,
                "editable": True,
                "currency": currency if key not in ("supplier_moq", "purchase_quantity", "tax_rate", "ops_labor_hours") else None,
            }
        )
    return rows


def _procurement_cost_breakdown(calc_candidate: dict, model: dict, currency: str, period: str) -> dict | None:
    if not model or model.get("status") != "modelled":
        return None
    proc = calc_candidate["procurement"]
    qty = model["quantity"]
    mid = model["scenario_mid"]
    q = qty["purchase_quantity"]
    s = qty["sellable"]
    unit_cost = float(proc["unit_purchase_cost"])
    freight = float(proc["freight_per_unit"])
    packaging = float(proc["packaging_per_unit"])
    tax_rate = float(proc["tax_rate"])
    sampling = float(proc["sampling_cost"])
    labor_hours = float(proc["ops_labor_hours"])
    hourly_rate = float(proc["labor_hourly_rate"])
    other_fixed = float(proc.get("other_fixed_cost", 0.0))
    revenue = mid["revenue"]
    return {
        "currency": currency,
        "period": period,
        "quantities": dict(qty),
        "unit_rates": {
            "sell_price_per_unit": float(proc["sell_price_per_unit"]),
            "unit_purchase_cost": unit_cost,
            "freight_per_unit": freight,
            "packaging_per_unit": packaging,
            "tax_rate": tax_rate,
            "labor_hourly_rate": hourly_rate,
        },
        "revenue": revenue,
        "items": {
            "purchase_cost": q * unit_cost,
            "freight_cost": q * freight,
            "packaging_cost": s * packaging,
            "tax_cost": tax_rate * revenue,
            "sampling_cost": sampling,
            "labor_cost": labor_hours * hourly_rate,
            "other_fixed_cost": other_fixed,
        },
        "labor_hours": labor_hours,
        "total_cost": mid["total_cost"],
        "peak_cash": mid["peak_cash"],
        "net": mid["net"],
        "roi": mid["roi"],
    }


def _procurement_trade_summary(candidate: dict, evidence_row: dict | None, context: AssessmentContext) -> dict:
    override = context.trade_context or {}
    buyer_name = (evidence_row or {}).get("buyer_name") or ""
    buyer_id = (evidence_row or {}).get("buyer_id") or ""
    if buyer_name and buyer_id:
        default_payer = f"{buyer_name}（{buyer_id}）"
    elif buyer_name or buyer_id:
        default_payer = buyer_name or buyer_id
    else:
        default_payer = "采购公告付款方（待核实原文）"

    title = (evidence_row or {}).get("title") or candidate["candidate_id"]
    lot_text = "整包" if candidate["lot_id"] == "*" else f"标段 {candidate['lot_id']}"
    default_deliverable = f"{title}（按买家采购规格供货交付）"
    default_scope = (
        f"按采购轮次 {candidate['round_id']} / {lot_text} 单次整批测算；"
        "公告预算仅作背景，绝不充当收入"
    )
    return {
        "payer": override.get("payer") or default_payer,
        "deliverable": override.get("deliverable") or default_deliverable,
        "batch_scope": override.get("batch_scope") or default_scope,
    }


def _procurement_buyer_confirmation(original_candidate: dict, context: AssessmentContext) -> dict:
    """买家确认状态：严格只来自不可变的原始 RFQ / 外部 M3 确认记录，绝不因情景假设编辑而变化。"""

    if context.buyer_confirmation:
        return dict(context.buyer_confirmation)
    demand = original_candidate["demand"]
    if demand.get("explicit_request") and demand.get("basis") == "reported":
        return {
            "status": "rfq_observed",
            "label": "已见买家明确询价/公告请求（实报，尚需结合 M3 验证记录确认）",
            "source": demand["source"],
        }
    if demand.get("explicit_request"):
        return {
            "status": "unconfirmed",
            "label": "未取得正式买家确认（原始需求仅暂定/历史记录，待 M3 核实）",
            "source": demand["source"],
        }
    return {
        "status": "not_requested",
        "label": "未核实买家明确采购请求（非有效 RFQ 或待人工确认原文）",
        "source": demand["source"],
    }


def _apply_final_screening_gate(
    gate: ranking.GateResult,
    final_screening: dict | None,
) -> tuple[ranking.GateResult, dict | None]:
    if not final_screening:
        return gate, None
    final_outcome = final_screening.get("final_outcome")
    fs_reason = final_screening.get("reason") or ""
    fs_code = final_screening.get("reason_code") or "final_screening"

    if final_outcome in ("reject", "blocked") and gate.status not in ("reject", "blocked"):
        status = final_outcome
        reason = f"最终筛选结论为{'淘汰' if status == 'reject' else '阻断'}：{fs_reason or fs_code}"
        return ranking.GateResult(status, fs_code, reason, gate.evidence_refs), final_screening
    if final_outcome == "verify" and gate.status == "pass":
        reason = f"最终筛选结论为待核实：{fs_reason or fs_code}"
        return ranking.GateResult("verify", fs_code, reason, gate.evidence_refs), final_screening
    return gate, final_screening


def evaluate_procurement(
    candidate: dict,
    *,
    context: AssessmentContext,
    evidence_rows,
    scenario_assumptions: dict | None = None,
    model_change_reason: str | None = None,
) -> dict:
    """严格复用 ranking.py 的门禁、粗排与 batch_model，并处理缺失/未校验原文降级与最终筛选结论。"""

    _validate_context(context)
    validate_procurement_candidate(candidate, context.currency)
    clean_assumptions = _validate_scenario_assumptions(scenario_assumptions)
    calc_candidate = _apply_procurement_assumptions_for_calc(candidate, clean_assumptions)
    validate_procurement_candidate(calc_candidate, context.currency)

    evaluated_dt = _parse_evaluated_at(context.evaluated_at)
    ranking_cfg = context.resolved_ranking_config(PROCUREMENT_MODEL_ID)
    verified_rows, degraded_rows = _normalize_evidence_rows(evidence_rows)
    evidence_degraded = bool(degraded_rows)

    if verified_rows:
        gate = ranking.gate_candidate(
            source=context.source_connector,
            candidate=calc_candidate,
            evidence_rows=verified_rows,
            evaluated_at=evaluated_dt,
            rule_version=context.rule_version,
        )
        coarse = ranking.coarse_scores(
            candidate=calc_candidate,
            evidence_rows=verified_rows,
            evaluated_at=evaluated_dt,
            ranking_cfg=ranking_cfg,
        )
        known_rows = ranking.latest_known_evidence_rows(verified_rows, evaluated_dt)
        title = ranking.evidence_title(known_rows)
        latest_row = ranking.latest_eligible_evidence(verified_rows, evaluated_dt)
        if degraded_rows and gate.status == "pass":
            gate = ranking.GateResult(
                "verify",
                "partial_unverified_evidence",
                f"本批有 {len(degraded_rows)} 条公告原文缺失或 sha256 校验未通过，待核实原文后再精算",
                gate.evidence_refs,
            )
    elif degraded_rows:
        degraded_refs = tuple(
            {
                "release_id": r.get("release_id"),
                "release_date": r.get("release_date"),
                "observed_at": r.get("observed_at"),
                "verified": False,
            }
            for r in degraded_rows
        )
        gate = ranking.GateResult(
            "verify",
            "evidence_unverified_or_missing_raw",
            "入池公告原文不可用或 sha256 校验未通过（verified=False），无法复算截止时间硬规则；请先核实原文证据",
            degraded_refs,
        )
        parts = {
            "demand_intensity": ranking.score_demand(calc_candidate),
            "payer_identifiability": (0.0, ["原文不可用或校验未通过：付款方可识别性降级为 0.0，待核实原文"]),
            "supply_fit": ranking.score_supply(calc_candidate, ranking_cfg),
            "verify_cost": ranking.score_verify(calc_candidate),
        }
        weights = ranking_cfg.weights
        weighted = sum(weights[d] * parts[d][0] for d in ranking.DIMENSIONS) / sum(weights[d] for d in ranking.DIMENSIONS)
        coarse = {
            "scores": {d: round(parts[d][0], 6) for d in ranking.DIMENSIONS},
            "weighted": round(weighted, 6),
            "reasons": {d: parts[d][1] for d in ranking.DIMENSIONS},
            "latest_evidence": None,
        }
        title = next((r.get("title") for r in degraded_rows if r.get("title")), None)
        latest_row = {"buyer_id": None, "buyer_name": None}
    else:
        gate = ranking.GateResult("unknown_ocid", "unknown_ocid", "库中无该 OCID 的入池证据", ())
        coarse = None
        title = None
        latest_row = None

    gate, applied_fs = _apply_final_screening_gate(gate, context.final_screening)

    coarse_pass = bool(coarse and coarse["weighted"] >= ranking_cfg.coarse_pass_min)
    model = None
    if gate.status == "pass" and coarse_pass:
        try:
            model = ranking.batch_model(calc_candidate, context.currency)
        except ranking.RankingError as exc:
            raise AssessError(str(exc)) from None

    executable = bool(
        gate.status == "pass"
        and coarse_pass
        and model is not None
        and model["status"] == "modelled"
        and model["scenario_mid"]["roi"] is not None
    )

    missing_items = _procurement_missing_items(calc_candidate)
    if gate.status == "blocked":
        conclusion = "gate_blocked"
    elif gate.status == "reject":
        conclusion = "gate_rejected"
    elif gate.status == "verify":
        conclusion = "gate_verify"
    elif gate.status in ("scope_mismatch", "unknown_ocid"):
        conclusion = "gate_blocked"
    elif not coarse_pass:
        conclusion = "coarse_failed"
    elif model is None or model["status"] == "pending_inputs":
        conclusion = "pending_inputs"
    elif model["status"] == "infeasible":
        conclusion = "infeasible"
    elif model["scenario_mid"]["roi"] is None:
        conclusion = "roi_undefined"
    elif model["scenario_mid"]["net"] < 0:
        conclusion = "estimable_loss"
    else:
        conclusion = "estimable"

    next_actions = []
    if gate.status in ("reject", "blocked"):
        next_actions.append(f"最终筛选或硬规则未通过：停止本轮投标准备（{gate.reason}）")
    elif gate.status == "verify":
        next_actions.append(f"优先核实门禁或原文证据：{gate.reason}")
    elif gate.status in ("scope_mismatch", "unknown_ocid"):
        next_actions.append(f"核实入池证据与标段范围：{gate.reason}")
    elif not coarse_pass:
        next_actions.append(
            f"粗排加权分 {coarse['weighted']:.4f} 低于阈值 {ranking_cfg.coarse_pass_min:g}，暂不精算；"
            "若仍拟跟进，先补齐缺失需求/供给核实依据"
        )
    if missing_items:
        next_actions.extend(item["next_action"] for item in missing_items[:6])
    if model and model["status"] == "infeasible":
        next_actions.append(model["reason"])
    if conclusion == "estimable_loss":
        next_actions.append(
            f"基准净收益为负（{context.currency} {model['scenario_mid']['net']:,.2f}）："
            "须议价、降低 MOQ 或调整方案后再决定是否询价"
        )
    elif conclusion == "estimable":
        next_actions.append("核对实报报价、起订量、运费与交期后进入询价验证（W4）")

    period = context.period or MODEL_PERIODS[PROCUREMENT_MODEL_ID]
    evidence_refs = list(gate.evidence_refs) or [dict(r) for r in context.source_evidence_refs]
    breakdown = _procurement_cost_breakdown(calc_candidate, model, context.currency, period) if model else None
    src_dc = context.resolved_source_data_class()

    return {
        "model_id": PROCUREMENT_MODEL_ID,
        "model_name": ranking.MODEL_ID,
        "model_version": ranking.MODEL_VERSION,
        "model_label": MODEL_LABELS[PROCUREMENT_MODEL_ID],
        "default_model_id": context.default_model_id,
        "model_change_reason": model_change_reason,
        "rule_id": rules.RULE_TENDER_DEADLINE,
        "rule_version": context.rule_version,
        "currency": context.currency,
        "period": period,
        "evaluated_at": ocds.format_utc(evaluated_dt),
        "source_data_class": src_dc,
        "source_data_class_label": SOURCE_DATA_CLASS_LABELS[src_dc],
        "data_class": context.data_class,
        "data_class_label": ASSUMPTION_DATA_CLASS_LABELS[context.data_class],
        "candidate_id": candidate["candidate_id"],
        "ocid": candidate["ocid"],
        "round_id": candidate["round_id"],
        "lot_id": candidate["lot_id"],
        "title": title,
        "evidence_degraded": evidence_degraded,
        "degraded_evidence_count": len(degraded_rows),
        "unverified_inputs_note": context.unverified_inputs_note,
        "final_screening": applied_fs,
        "trade_summary": _procurement_trade_summary(candidate, latest_row, context),
        "buyer_confirmation": _procurement_buyer_confirmation(candidate, context),
        "original_demand": deepcopy(candidate["demand"]),
        "scenario_assumptions": deepcopy(clean_assumptions),
        "gate": {
            "status": gate.status,
            "reason_code": gate.reason_code,
            "reason": gate.reason,
            "evidence_refs": evidence_refs,
        },
        "coarse": coarse,
        "coarse_pass": coarse_pass,
        "coarse_pass_min": ranking_cfg.coarse_pass_min,
        "weights": dict(ranking_cfg.weights),
        "executable": executable,
        "conclusion": conclusion,
        "conclusion_label": CONCLUSION_LABELS[conclusion],
        "model": model,
        "confidence": model.get("confidence") if (model and model.get("status") == "modelled") else None,
        "confidence_label": (
            CONFIDENCE_LABELS[model["confidence"]]
            if (model and model.get("status") == "modelled")
            else "未建模（缺项或门禁/粗排未过）"
        ),
        "missing_items": missing_items,
        "next_actions": next_actions,
        "input_rows": _procurement_input_rows(candidate, clean_assumptions, context.currency),
        "cost_breakdown": breakdown,
        "stage": None,
        "next_step": next_actions[0] if next_actions else "",
    }


# ---------------------------------------------------------------- 博主路径评估


def _creator_missing_items(candidate: dict) -> list[dict]:
    product = candidate["product"]
    items = [
        {
            "key": key,
            "scope": "first_batch",
            "label": CREATOR_FIELD_META.get(key, (key, "补齐该项数据"))[0],
            "next_action": CREATOR_FIELD_META.get(key, (key, "补齐该项数据"))[1],
        }
        for key in creator_mod.REQUIRED_KEYS
        if product.get(key) is None
    ]
    restock = candidate.get("restock")
    if isinstance(restock, dict) and restock.get("enabled"):
        for key in creator_mod.RESTOCK_KEYS:
            if restock.get(key) is None:
                items.append(
                    {
                        "key": f"restock.{key}",
                        "scope": "restock",
                        "label": RESTOCK_FIELD_META.get(key, (key, "补齐补货项"))[0],
                        "next_action": RESTOCK_FIELD_META.get(key, (key, "补齐补货项"))[1],
                    }
                )
    return items


def _creator_input_rows(candidate: dict, currency: str) -> list[dict]:
    product = candidate["product"]
    item_basis = product.get("item_basis") or {}
    item_source = product.get("item_source") or {}
    rows = []
    for key in creator_mod.PRODUCT_KEYS:
        val = product.get(key)
        required = key in creator_mod.REQUIRED_KEYS
        basis = item_basis.get(key, product["basis"])
        source = item_source.get(key, product["source"])
        rows.append(
            {
                "key": f"product.{key}",
                "scope": "first_batch",
                "label": CREATOR_FIELD_META.get(key, (key, ""))[0],
                "value": val,
                "missing": val is None and required,
                "required": required,
                "basis": basis,
                "basis_label": ranking.BASIS_LABELS[basis],
                "source": source,
                "editable": True,
                "currency": currency if key not in ("creator_quantity", "supplier_moq", "production_quantity", "tax_rate", "ops_labor_hours") else None,
            }
        )
    payment = candidate["payment"]
    rows.append(
        {
            "key": "payment.collection_days",
            "scope": "first_batch",
            "label": CREATOR_FIELD_META["payment.collection_days"][0],
            "value": payment["collection_days"],
            "missing": False,
            "required": True,
            "basis": payment["basis"],
            "basis_label": ranking.BASIS_LABELS[payment["basis"]],
            "source": f"{payment['source']}（{payment['terms']}）",
            "editable": True,
            "currency": None,
        }
    )
    restock = candidate.get("restock")
    if isinstance(restock, dict) and restock.get("enabled"):
        r_basis = restock.get("item_basis") or {}
        r_source = restock.get("item_source") or {}
        for key in creator_mod.RESTOCK_KEYS:
            val = restock.get(key)
            basis = r_basis.get(key, restock["basis"])
            source = r_source.get(key, restock["source"])
            rows.append(
                {
                    "key": f"restock.{key}",
                    "scope": "restock",
                    "label": RESTOCK_FIELD_META.get(key, (key, ""))[0],
                    "value": val,
                    "missing": val is None,
                    "required": True,
                    "basis": basis,
                    "basis_label": ranking.BASIS_LABELS[basis],
                    "source": source,
                    "editable": True,
                    "currency": currency if key not in ("quantity", "tax_rate", "ops_labor_hours") else None,
                }
            )
    return rows


def _creator_cost_breakdown(candidate: dict, model: dict, currency: str, period: str) -> dict | None:
    if not model or model.get("status") != "modelled":
        return None
    prod = candidate["product"]
    qty = model["quantity"]
    mid = model["scenario_mid"]
    production = qty["production_quantity"]
    delivered = qty["delivered"]
    unit_cost = float(prod["unit_production_cost"])
    fulfillment = float(prod["fulfillment_per_unit"])
    tax_rate = float(prod["tax_rate"])
    design = float(prod["design_cost"])
    sampling = float(prod["sampling_cost"])
    labor_hours = float(prod["ops_labor_hours"])
    hourly_rate = float(prod["labor_hourly_rate"])
    other_fixed = float(prod["other_fixed_cost"])
    revenue = mid["revenue"]
    first_batch = {
        "currency": currency,
        "period": period,
        "quantities": dict(qty),
        "unit_rates": {
            "creator_price_per_unit": float(prod["creator_price_per_unit"]),
            "unit_production_cost": unit_cost,
            "fulfillment_per_unit": fulfillment,
            "tax_rate": tax_rate,
            "labor_hourly_rate": hourly_rate,
        },
        "revenue": revenue,
        "items": {
            "production_cost": production * unit_cost,
            "fulfillment_cost": delivered * fulfillment,
            "tax_cost": tax_rate * revenue,
            "design_cost": design,
            "sampling_cost": sampling,
            "labor_cost": labor_hours * hourly_rate,
            "other_fixed_cost": other_fixed,
        },
        "labor_hours": labor_hours,
        "total_cost": mid["total_cost"],
        "peak_cash": mid["peak_cash"],
        "net": mid["net"],
        "roi": mid["roi"],
        "collection_assumption": dict(model["collection_assumption"]),
    }
    restock_bd = None
    restock = model.get("restock") or {}
    if restock.get("status") == "modelled":
        restock_bd = {
            "currency": currency,
            "quantity": restock["quantity"],
            "revenue": restock["revenue"],
            "items": {
                "production_cost": restock["production_cost"],
                "fulfillment_cost": restock["fulfillment_cost"],
                "tax_cost": restock["tax"],
                "labor_cost": restock["labor_cost"],
            },
            "labor_hours": restock["ops_labor_hours"],
            "labor_hourly_rate": restock["labor_hourly_rate"],
            "total_cost": restock["total_cost"],
            "net": restock["net"],
            "roi": restock["roi"],
            "one_time_costs_repeated": False,
        }
    return {
        "currency": currency,
        "period": period,
        "first_batch": first_batch,
        "restock": restock_bd,
        "with_restock": deepcopy(model.get("with_restock")),
    }


def _creator_trade_summary(candidate: dict, context: AssessmentContext) -> dict:
    override = context.trade_context or {}
    cr = candidate["creator"]
    default_payer = f"博主 {cr['handle']}（{cr['platform']}，{cr['creator_id']}）"
    default_deliverable = "定制产品首批（含一次性设计、打样、生产与履约；收入按博主采购价计，不含粉丝零售价）"
    restock = candidate.get("restock")
    if isinstance(restock, dict) and restock.get("enabled"):
        default_scope = "首批定制为主测算口径，补货单独作为独立情景（不重复设计、打样等一次性成本）"
    else:
        default_scope = "按首批定制测算（补货情景未开启）"
    return {
        "payer": override.get("payer") or default_payer,
        "deliverable": override.get("deliverable") or default_deliverable,
        "batch_scope": override.get("batch_scope") or default_scope,
    }


def _creator_buyer_confirmation(candidate: dict, context: AssessmentContext) -> dict:
    if context.buyer_confirmation:
        return dict(context.buyer_confirmation)
    commit = candidate["commitment"]
    if creator_mod.creator_confirmed(candidate):
        return {
            "status": "confirmed",
            "label": f"博主已确认规格与采购意愿（{ranking.BASIS_LABELS[commit['basis']]}）",
            "source": commit["source"],
            "evidence_ref": commit["evidence_ref"],
        }
    if commit["spec_confirmed"] and commit["purchase_intent_confirmed"]:
        return {
            "status": "tentative_only",
            "label": "沟通记录为暂定，不能视为博主已确认（先核实记录，暂按 Demo 待验证分支）",
            "source": commit["source"],
            "evidence_ref": commit["evidence_ref"],
        }
    if commit["spec_confirmed"]:
        return {
            "status": "spec_only",
            "label": "博主已明确规格但未确认采购意愿（待验证 / Demo 分支）",
            "source": commit["source"],
            "evidence_ref": commit["evidence_ref"],
        }
    return {
        "status": "unconfirmed",
        "label": "未确认（仅有粉丝求购/DIY 信号，保持需求待验证，走 Demo 分支）",
        "source": commit["source"],
        "evidence_ref": commit["evidence_ref"],
    }


def evaluate_creator(
    candidate: dict,
    *,
    context: AssessmentContext,
    model_change_reason: str | None = None,
) -> dict:
    """严格复用 creator.py 的授权门禁、粗排、需求证据检查与首批/补货模型，并遵守最终筛选状态。"""

    _validate_context(context)
    validate_creator_candidate(candidate, context.currency)
    evaluated_dt = _parse_evaluated_at(context.evaluated_at)
    ranking_cfg = context.resolved_ranking_config(CREATOR_MODEL_ID)

    gate = creator_mod.gate_candidate(candidate)
    gate_status = gate.status
    gate_reason_code = gate.reason_code
    gate_reason = gate.reason
    fs = context.final_screening
    if fs:
        f_out = fs.get("final_outcome")
        if f_out == "blocked" and gate_status != "blocked":
            gate_status = "blocked"
            gate_reason_code = fs.get("reason_code") or "final_screening_blocked"
            gate_reason = f"最终筛选结论为阻断：{fs.get('reason') or gate_reason_code}"
        elif f_out == "reject" and gate_status == "pass":
            gate_status = "reject"
            gate_reason_code = fs.get("reason_code") or "final_screening_rejected"
            gate_reason = f"最终筛选结论为淘汰：{fs.get('reason') or gate_reason_code}"
        elif f_out == "verify" and gate_status == "pass":
            gate_status = "verify"
            gate_reason_code = fs.get("reason_code") or "final_screening_verify"
            gate_reason = f"最终筛选结论为待核实：{fs.get('reason') or gate_reason_code}"

    coarse = creator_mod.coarse_scores(
        candidate=candidate,
        ranking_cfg=ranking_cfg,
        evaluated_at=evaluated_dt,
    )
    coarse_pass = coarse["weighted"] >= ranking_cfg.coarse_pass_min
    eligible_signals, future_signals = creator_mod.split_signals(candidate, evaluated_dt)
    count = sum(int(sig["count"]) for sig in eligible_signals)
    confirmed = creator_mod.creator_confirmed(candidate)
    no_demand = gate_status == "pass" and count == 0 and not confirmed

    model = None
    if gate_status == "pass" and coarse_pass and not no_demand:
        try:
            model = creator_mod.product_model(candidate, context.currency)
        except creator_mod.CreatorError as exc:
            raise AssessError(str(exc)) from None

    executable = bool(
        model is not None
        and model["status"] == "modelled"
        and model["scenario_mid"]["roi"] is not None
    )
    if gate_status == "reject":
        stage = "blocked"
        next_step = f"停止：最终筛选已淘汰（{gate_reason}），不做 Demo 或询价"
    else:
        stage, next_step = creator_mod.stage_of(candidate, gate_status)
    if no_demand:
        stage = "no_demand"
        next_step = (
            "补信号：截至评估时点没有已观察到的受众信号，也没有博主确认（暂定记录不算），"
            "不能作为有需求证据的候选估算或建议做 Demo；先补充受众求购/DIY 信号或取得博主确认后重算"
        )

    if gate_status == "blocked":
        conclusion = "gate_blocked"
    elif gate_status == "reject":
        conclusion = "gate_rejected"
    elif gate_status == "verify":
        conclusion = "gate_verify"
    elif no_demand:
        conclusion = "no_demand"
    elif not coarse_pass:
        conclusion = "coarse_failed"
    elif model is None or model["status"] == "pending_inputs":
        conclusion = "pending_inputs"
    elif model["status"] == "infeasible":
        conclusion = "infeasible"
    elif model["scenario_mid"]["roi"] is None:
        conclusion = "roi_undefined"
    elif model["scenario_mid"]["net"] < 0:
        conclusion = "estimable_loss"
    else:
        conclusion = "estimable"

    missing_items = _creator_missing_items(candidate)
    next_actions = [next_step]
    if missing_items and gate_status == "pass" and not no_demand:
        for item in missing_items:
            if item["next_action"] not in next_actions:
                next_actions.append(item["next_action"])

    period = context.period or MODEL_PERIODS[CREATOR_MODEL_ID]
    breakdown = _creator_cost_breakdown(candidate, model, context.currency, period) if model else None
    src_dc = context.resolved_source_data_class()

    evidence_refs = [
        {
            "kind": "authorization",
            "evidence_ref": gate.evidence_ref,
            "source": candidate["authorization"]["source"],
            "basis": candidate["authorization"]["basis"],
        },
        {
            "kind": "commitment",
            "evidence_ref": candidate["commitment"]["evidence_ref"],
            "source": candidate["commitment"]["source"],
            "basis": candidate["commitment"]["basis"],
        },
    ]
    for sig in eligible_signals:
        evidence_refs.append(
            {
                "kind": f"signal:{sig['type']}",
                "evidence_ref": sig["evidence_ref"],
                "observed_at": sig["observed_at"],
                "count": sig["count"],
                "source": sig["source"],
            }
        )

    return {
        "model_id": CREATOR_MODEL_ID,
        "model_name": creator_mod.MODEL_ID,
        "model_version": creator_mod.MODEL_VERSION,
        "model_label": MODEL_LABELS[CREATOR_MODEL_ID],
        "default_model_id": context.default_model_id,
        "model_change_reason": model_change_reason,
        "rule_id": creator_mod.RULE_ID,
        "rule_version": creator_mod.RULE_VERSION,
        "currency": context.currency,
        "period": period,
        "evaluated_at": ocds.format_utc(evaluated_dt),
        "source_data_class": src_dc,
        "source_data_class_label": SOURCE_DATA_CLASS_LABELS[src_dc],
        "data_class": context.data_class,
        "data_class_label": ASSUMPTION_DATA_CLASS_LABELS[context.data_class],
        "candidate_id": candidate["candidate_id"],
        "creator": dict(candidate["creator"]),
        "title": f"{candidate['creator']['handle']}（{candidate['creator']['platform']}）",
        "evidence_degraded": False,
        "degraded_evidence_count": 0,
        "unverified_inputs_note": None,
        "final_screening": deepcopy(fs),
        "trade_summary": _creator_trade_summary(candidate, context),
        "buyer_confirmation": _creator_buyer_confirmation(candidate, context),
        "scenario_assumptions": {},
        "signal_count": count,
        "no_demand_evidence": no_demand,
        "signal_time_boundary": creator_mod.SIGNAL_TIME_BOUNDARY,
        "signals_counted": [dict(sig) for sig in eligible_signals],
        "signals_not_counted": [
            {
                "evidence_ref": sig["evidence_ref"],
                "observed_at": sig["observed_at"],
                "reason": "观察时点晚于评估时点，未计入",
            }
            for sig in future_signals
        ],
        "stage": stage,
        "next_step": next_step,
        "gate": {
            "status": gate_status,
            "reason_code": gate_reason_code,
            "reason": gate_reason,
            "evidence_ref": gate.evidence_ref,
            "evidence_refs": evidence_refs,
        },
        "coarse": coarse,
        "coarse_pass": coarse_pass,
        "coarse_pass_min": ranking_cfg.coarse_pass_min,
        "weights": dict(ranking_cfg.weights),
        "executable": executable,
        "conclusion": conclusion,
        "conclusion_label": CONCLUSION_LABELS[conclusion],
        "model": model,
        "confidence": model.get("confidence") if (model and model.get("status") == "modelled") else None,
        "confidence_label": (
            CONFIDENCE_LABELS[model["confidence"]]
            if (model and model.get("status") == "modelled")
            else "未建模（缺项或门禁/粗排/需求未过）"
        ),
        "missing_items": missing_items,
        "next_actions": next_actions,
        "input_rows": _creator_input_rows(candidate, context.currency),
        "cost_breakdown": breakdown,
    }


def evaluate_opportunity(
    candidate: dict,
    *,
    context: AssessmentContext,
    model_id: str | None = None,
    model_change_reason: str | None = None,
    evidence_rows=None,
    scenario_assumptions: dict | None = None,
) -> dict:
    """统一评估入口：校验模型兼容性与改选理由，分派至采购或博主模型。"""

    _validate_context(context)
    chosen, reason = _check_model_selection(
        candidate,
        context=context,
        model_id=model_id,
        model_change_reason=model_change_reason,
    )
    if chosen == PROCUREMENT_MODEL_ID:
        return evaluate_procurement(
            candidate,
            context=context,
            evidence_rows=evidence_rows,
            scenario_assumptions=scenario_assumptions,
            model_change_reason=reason,
        )
    return evaluate_creator(
        candidate,
        context=context,
        model_change_reason=reason,
    )


# ---------------------------------------------------------------- 可编辑假设（试算情景）


def _require_edit_source(edit_source: str) -> str:
    if not isinstance(edit_source, str) or not edit_source.strip():
        raise AssessError("修改假设或保存试算情景时必须填写依据说明（edit_source）")
    return edit_source.strip()


def _check_basis(basis: str, where: str) -> str:
    if basis not in ranking.BASIS_VALUES:
        raise AssessError(f"{where} 须为 {' / '.join(ranking.BASIS_VALUES)} 之一，实际为 {basis!r}")
    return basis


def apply_procurement_edits(
    base_candidate: dict,
    edits: dict,
    *,
    edit_source: str,
    default_basis: str = "tentative",
    currency: str,
    base_assumptions: dict | None = None,
) -> tuple[dict, dict, list[dict]]:
    """在基准采购候选副本上应用白名单假设调整。不修改原始 RFQ/demand 或标段标识。"""

    source_note = _require_edit_source(edit_source)
    basis_val = _check_basis(default_basis, "default_basis")
    if not isinstance(edits, dict):
        raise AssessError("edits 必须为对象")

    forbidden_keys = {"ocid", "round_id", "lot_id", "candidate_id", "evidence_rows", "explicit_request", "demand"}
    bad = sorted(forbidden_keys & edits.keys())
    if bad:
        raise AssessError(f"禁止在试算情景中修改原始标识、RFQ/买家确认或证据字段：{', '.join(bad)}")

    allowed_top = {
        "buyer_quantity",
        "supply_fit_category",
        "supply_fit_note",
        "verify_estimated_hours",
        "procurement",
        "item_basis",
        "item_source",
        "basis",
        "source",
    } | set(ranking.PROCUREMENT_KEYS)
    unknown = sorted(edits.keys() - allowed_top)
    if unknown:
        raise AssessError(f"采购假设包含未知或不可编辑字段：{', '.join(unknown)}")

    updated = deepcopy(base_candidate)
    assumptions = deepcopy(base_assumptions or {})
    changes = []

    def record(field_key: str, label: str, before, after, basis: str, src: str) -> None:
        if before != after:
            changes.append(
                {
                    "field": field_key,
                    "label": label,
                    "before": before,
                    "after": after,
                    "basis": basis,
                    "source": src,
                }
            )

    if "buyer_quantity" in edits:
        effective_old = (
            assumptions["buyer_quantity"]["value"]
            if "buyer_quantity" in assumptions
            else updated["demand"].get("buyer_quantity")
        )
        new_qty = edits["buyer_quantity"]
        if effective_old != new_qty:
            if new_qty == updated["demand"].get("buyer_quantity") and "buyer_quantity" in assumptions:
                assumptions.pop("buyer_quantity", None)
            else:
                assumptions["buyer_quantity"] = {
                    "value": new_qty,
                    "basis": basis_val,
                    "source": source_note,
                }
            record(
                "scenario_assumptions.buyer_quantity",
                PROCUREMENT_FIELD_META["buyer_quantity"][0],
                effective_old,
                new_qty,
                basis_val,
                source_note,
            )

    if "supply_fit_category" in edits:
        old = updated["supply_fit"].get("category")
        new = edits["supply_fit_category"]
        if old != new:
            updated["supply_fit"]["category"] = new
            updated["supply_fit"]["basis"] = basis_val
            updated["supply_fit"]["source"] = source_note
            record("supply_fit.category", "国内供给适配类别", old, new, basis_val, source_note)

    if "supply_fit_note" in edits:
        old = updated["supply_fit"].get("note")
        new = edits["supply_fit_note"]
        if old != new:
            updated["supply_fit"]["note"] = new
            record("supply_fit.note", "供给适配备注", old, new, basis_val, source_note)

    if "verify_estimated_hours" in edits:
        old = updated["verify_cost"].get("estimated_hours")
        new = edits["verify_estimated_hours"]
        if old != new:
            updated["verify_cost"]["estimated_hours"] = new
            updated["verify_cost"]["basis"] = basis_val
            updated["verify_cost"]["source"] = source_note
            record("verify_cost.estimated_hours", "预估核实工时", old, new, basis_val, source_note)

    proc_patch = {}
    if isinstance(edits.get("procurement"), dict):
        unknown_p = sorted(
            edits["procurement"].keys()
            - set(ranking.PROCUREMENT_KEYS)
            - {"basis", "source", "item_basis", "item_source"}
        )
        if unknown_p:
            raise AssessError(f"procurement 假设包含未知字段：{', '.join(unknown_p)}")
        proc_patch.update(edits["procurement"])
    for key in ranking.PROCUREMENT_KEYS:
        if key in edits:
            proc_patch[key] = edits[key]

    item_basis_patch = dict(edits.get("item_basis") or {})
    item_source_patch = dict(edits.get("item_source") or {})
    if isinstance(proc_patch.get("item_basis"), dict):
        item_basis_patch.update(proc_patch.pop("item_basis"))
    if isinstance(proc_patch.get("item_source"), dict):
        item_source_patch.update(proc_patch.pop("item_source"))

    if proc_patch or item_basis_patch or item_source_patch or "basis" in edits or "source" in edits:
        if updated.get("procurement") is None:
            updated["procurement"] = {
                "basis": basis_val,
                "source": source_note,
            }
        proc = updated["procurement"]
        if "basis" in edits and edits["basis"] is not None:
            proc["basis"] = _check_basis(edits["basis"], "procurement.basis")
        if "source" in edits and edits["source"] is not None:
            proc["source"] = _require_edit_source(edits["source"])
        if "basis" in proc_patch:
            proc["basis"] = _check_basis(proc_patch.pop("basis"), "procurement.basis")
        if "source" in proc_patch:
            proc["source"] = _require_edit_source(proc_patch.pop("source"))

        proc_item_basis = dict(proc.get("item_basis") or {})
        proc_item_source = dict(proc.get("item_source") or {})

        for key, new_val in proc_patch.items():
            old_val = proc.get(key)
            if key == "other_fixed_cost" and key not in proc and new_val == 0.0:
                continue
            if old_val != new_val or (key not in proc and new_val is None):
                proc[key] = new_val
                k_basis = _check_basis(item_basis_patch.get(key, basis_val), f"item_basis.{key}")
                k_source = item_source_patch.get(key, source_note)
                proc_item_basis[key] = k_basis
                proc_item_source[key] = k_source
                record(
                    f"procurement.{key}",
                    PROCUREMENT_FIELD_META.get(key, (key, ""))[0],
                    old_val,
                    new_val,
                    k_basis,
                    k_source,
                )

        for key, b_val in item_basis_patch.items():
            if key not in ranking.PROCUREMENT_KEYS:
                raise AssessError(f"item_basis 引用未知键：{key!r}")
            proc_item_basis[key] = _check_basis(b_val, f"item_basis.{key}")
        for key, s_val in item_source_patch.items():
            if key not in ranking.PROCUREMENT_KEYS:
                raise AssessError(f"item_source 引用未知键：{key!r}")
            proc_item_source[key] = _require_edit_source(s_val)

        if proc_item_basis:
            proc["item_basis"] = proc_item_basis
        if proc_item_source:
            proc["item_source"] = proc_item_source

    clean_assumptions = _validate_scenario_assumptions(assumptions)
    validate_procurement_candidate(updated, currency)
    validate_procurement_candidate(_apply_procurement_assumptions_for_calc(updated, clean_assumptions), currency)
    return updated, clean_assumptions, changes


def apply_creator_edits(
    base_candidate: dict,
    edits: dict,
    *,
    edit_source: str,
    default_basis: str = "tentative",
    currency: str,
) -> tuple[dict, list[dict]]:
    """在基准博主候选副本上应用白名单假设调整。绝不修改授权记录、博主身份、确认记录或受众原始信号。"""

    source_note = _require_edit_source(edit_source)
    basis_val = _check_basis(default_basis, "default_basis")
    if not isinstance(edits, dict):
        raise AssessError("edits 必须为对象")

    forbidden = {"candidate_id", "creator", "authorization", "commitment", "audience_signals", "demand", "ocid"}
    bad = sorted(forbidden & edits.keys())
    if bad:
        raise AssessError(
            f"禁止在试算情景中修改身份、授权、博主确认或原始受众信号字段：{', '.join(bad)}"
        )

    allowed_top = {
        "product",
        "payment",
        "restock",
        "supply_fit_category",
        "supply_fit_note",
        "verify_estimated_hours",
        "item_basis",
        "item_source",
    } | set(creator_mod.PRODUCT_KEYS)
    unknown = sorted(edits.keys() - allowed_top)
    if unknown:
        raise AssessError(f"博主假设包含未知或不可编辑字段：{', '.join(unknown)}")

    updated = deepcopy(base_candidate)
    changes = []

    def record(field_key: str, label: str, before, after, basis: str, src: str) -> None:
        if before != after:
            changes.append(
                {
                    "field": field_key,
                    "label": label,
                    "before": before,
                    "after": after,
                    "basis": basis,
                    "source": src,
                }
            )

    if "supply_fit_category" in edits:
        old = updated["supply_fit"].get("category")
        new = edits["supply_fit_category"]
        if old != new:
            updated["supply_fit"]["category"] = new
            updated["supply_fit"]["basis"] = basis_val
            updated["supply_fit"]["source"] = source_note
            record("supply_fit.category", "国内供给适配类别", old, new, basis_val, source_note)

    if "supply_fit_note" in edits:
        old = updated["supply_fit"].get("note")
        new = edits["supply_fit_note"]
        if old != new:
            updated["supply_fit"]["note"] = new
            record("supply_fit.note", "供给适配备注", old, new, basis_val, source_note)

    if "verify_estimated_hours" in edits:
        old = updated["verify_cost"].get("estimated_hours")
        new = edits["verify_estimated_hours"]
        if old != new:
            updated["verify_cost"]["estimated_hours"] = new
            updated["verify_cost"]["basis"] = basis_val
            updated["verify_cost"]["source"] = source_note
            record("verify_cost.estimated_hours", "预估核实工时", old, new, basis_val, source_note)

    prod_patch = {}
    if isinstance(edits.get("product"), dict):
        unknown_p = sorted(
            edits["product"].keys()
            - set(creator_mod.PRODUCT_KEYS)
            - {"basis", "source", "item_basis", "item_source", "note"}
        )
        if unknown_p:
            raise AssessError(f"product 假设包含未知字段（不得使用粉丝零售价等非模型字段）：{', '.join(unknown_p)}")
        prod_patch.update(edits["product"])
    for key in creator_mod.PRODUCT_KEYS:
        if key in edits:
            prod_patch[key] = edits[key]

    item_basis_patch = dict(edits.get("item_basis") or {})
    item_source_patch = dict(edits.get("item_source") or {})
    if isinstance(prod_patch.get("item_basis"), dict):
        item_basis_patch.update(prod_patch.pop("item_basis"))
    if isinstance(prod_patch.get("item_source"), dict):
        item_source_patch.update(prod_patch.pop("item_source"))

    if prod_patch or item_basis_patch or item_source_patch:
        prod = updated["product"]
        if "basis" in prod_patch:
            prod["basis"] = _check_basis(prod_patch.pop("basis"), "product.basis")
        if "source" in prod_patch:
            prod["source"] = _require_edit_source(prod_patch.pop("source"))
        if "note" in prod_patch:
            old_note = prod.get("note")
            prod["note"] = prod_patch.pop("note")
            record("product.note", "首批说明", old_note, prod["note"], basis_val, source_note)

        prod_ib = dict(prod.get("item_basis") or {})
        prod_is = dict(prod.get("item_source") or {})
        for key, new_val in prod_patch.items():
            old_val = prod.get(key)
            if old_val != new_val:
                prod[key] = new_val
                k_basis = _check_basis(item_basis_patch.get(key, basis_val), f"item_basis.{key}")
                k_source = item_source_patch.get(key, source_note)
                prod_ib[key] = k_basis
                prod_is[key] = k_source
                record(
                    f"product.{key}",
                    CREATOR_FIELD_META.get(key, (key, ""))[0],
                    old_val,
                    new_val,
                    k_basis,
                    k_source,
                )
        for key, b_val in item_basis_patch.items():
            if key not in creator_mod.PRODUCT_KEYS:
                raise AssessError(f"item_basis 引用未知键：{key!r}")
            prod_ib[key] = _check_basis(b_val, f"item_basis.{key}")
        for key, s_val in item_source_patch.items():
            if key not in creator_mod.PRODUCT_KEYS:
                raise AssessError(f"item_source 引用未知键：{key!r}")
            prod_is[key] = _require_edit_source(s_val)
        if prod_ib:
            prod["item_basis"] = prod_ib
        if prod_is:
            prod["item_source"] = prod_is

    if isinstance(edits.get("payment"), dict):
        pay_patch = edits["payment"]
        unknown_pay = sorted(pay_patch.keys() - {"collection_days", "terms", "basis", "source"})
        if unknown_pay:
            raise AssessError(f"payment 假设包含未知字段：{', '.join(unknown_pay)}")
        pay = updated["payment"]
        for key in ("collection_days", "terms"):
            if key in pay_patch and pay.get(key) != pay_patch[key]:
                old_val = pay.get(key)
                pay[key] = pay_patch[key]
                pay["basis"] = _check_basis(pay_patch.get("basis", basis_val), "payment.basis")
                pay["source"] = _require_edit_source(pay_patch.get("source", source_note))
                label = "交付后回款天数" if key == "collection_days" else "回款条件说明"
                record(f"payment.{key}", label, old_val, pay[key], pay["basis"], pay["source"])

    if "restock" in edits:
        r_patch = edits["restock"]
        if r_patch is None:
            if updated.get("restock") is not None:
                record("restock.enabled", "补货情景开关", updated["restock"].get("enabled"), False, basis_val, source_note)
            updated.pop("restock", None)
        else:
            if not isinstance(r_patch, dict):
                raise AssessError("restock 应为对象或 null")
            allowed_r = set(creator_mod.RESTOCK_KEYS) | {"enabled", "basis", "source", "item_basis", "item_source"}
            unknown_r = sorted(r_patch.keys() - allowed_r)
            if unknown_r:
                raise AssessError(
                    f"restock 包含不允许或一次性费用字段（设计/打样不得进入补货）：{', '.join(unknown_r)}"
                )
            existing = updated.get("restock")
            if existing is None:
                existing = {
                    "enabled": False,
                    "quantity": None,
                    "creator_price_per_unit": None,
                    "unit_production_cost": None,
                    "fulfillment_per_unit": None,
                    "tax_rate": None,
                    "ops_labor_hours": None,
                    "labor_hourly_rate": None,
                    "basis": basis_val,
                    "source": source_note,
                }
                updated["restock"] = existing
            if "basis" in r_patch:
                existing["basis"] = _check_basis(r_patch["basis"], "restock.basis")
            if "source" in r_patch:
                existing["source"] = _require_edit_source(r_patch["source"])
            r_ib = dict(existing.get("item_basis") or {})
            r_is = dict(existing.get("item_source") or {})
            if isinstance(r_patch.get("item_basis"), dict):
                for k, v in r_patch["item_basis"].items():
                    if k not in creator_mod.RESTOCK_KEYS:
                        raise AssessError(f"restock.item_basis 引用未知键：{k!r}")
                    r_ib[k] = _check_basis(v, f"restock.item_basis.{k}")
            if isinstance(r_patch.get("item_source"), dict):
                for k, v in r_patch["item_source"].items():
                    if k not in creator_mod.RESTOCK_KEYS:
                        raise AssessError(f"restock.item_source 引用未知键：{k!r}")
                    r_is[k] = _require_edit_source(v)
            if "enabled" in r_patch and existing.get("enabled") != r_patch["enabled"]:
                old_en = existing.get("enabled")
                existing["enabled"] = r_patch["enabled"]
                record("restock.enabled", "补货情景开关", old_en, existing["enabled"], existing["basis"], existing["source"])
            for key in creator_mod.RESTOCK_KEYS:
                if key in r_patch and existing.get(key) != r_patch[key]:
                    old_val = existing.get(key)
                    existing[key] = r_patch[key]
                    k_basis = r_ib.get(key, basis_val)
                    k_source = r_is.get(key, source_note)
                    r_ib[key] = k_basis
                    r_is[key] = k_source
                    record(
                        f"restock.{key}",
                        RESTOCK_FIELD_META.get(key, (key, ""))[0],
                        old_val,
                        r_patch[key],
                        k_basis,
                        k_source,
                    )
            if r_ib:
                existing["item_basis"] = r_ib
            if r_is:
                existing["item_source"] = r_is

    validate_creator_candidate(updated, currency)
    return updated, changes


# ---------------------------------------------------------------- 表单解析


def _parse_optional_float(raw: str | None, field_name: str) -> float | None:
    if raw is None:
        return None
    text = raw.strip()
    if text == "":
        return None
    try:
        val = float(text)
    except ValueError:
        raise AssessError(f"{field_name} 应为数字或留空，实际为 {raw!r}") from None
    if not math.isfinite(val):
        raise AssessError(f"{field_name} 必须是有限数")
    return val


def _parse_optional_int(raw: str | None, field_name: str) -> int | None:
    if raw is None:
        return None
    text = raw.strip()
    if text == "":
        return None
    try:
        val = int(text)
    except ValueError:
        raise AssessError(f"{field_name} 应为整数，实际为 {raw!r}") from None
    return val


def parse_procurement_form(form: dict[str, str], base_candidate: dict) -> dict:
    """将采购情景 HTML 表单字段解析为结构化参数。"""

    scenario_name = (form.get("scenario_name") or "").strip() or "试算情景"
    edit_source = (form.get("edit_source") or "").strip()
    if not edit_source:
        raise AssessError("请填写本次试算的修改依据/出处（edit_source）")
    default_basis = _check_basis((form.get("default_basis") or "tentative").strip(), "default_basis")
    model_id = (form.get("model_id") or "").strip() or None
    model_change_reason = (form.get("model_change_reason") or "").strip() or None
    assumption_dc = (form.get("assumption_data_class") or "").strip() or None
    if assumption_dc is not None and assumption_dc not in ASSUMPTION_DATA_CLASSES:
        raise AssessError(f"估算假设性质须为 {' / '.join(ASSUMPTION_DATA_CLASSES)} 之一")

    edits: dict = {}
    if "buyer_quantity" in form:
        edits["buyer_quantity"] = _parse_optional_float(form.get("buyer_quantity"), "情景买家数量假设")
    if "supply_fit_category" in form and form["supply_fit_category"].strip():
        edits["supply_fit_category"] = form["supply_fit_category"].strip()
    if "verify_estimated_hours" in form:
        edits["verify_estimated_hours"] = _parse_optional_float(form.get("verify_estimated_hours"), "预估核实工时")

    base_proc = base_candidate.get("procurement") or {}
    pq_mode = (form.get("purchase_quantity_mode") or "").strip()
    other_unknown = form.get("proc.other_fixed_cost_unknown") in ("1", "true", "on", "yes")

    proc_edits = {}
    item_basis = {}
    item_source = {}
    for key in ranking.PROCUREMENT_KEYS:
        form_key = f"proc.{key}"
        if key == "purchase_quantity" and pq_mode in ("auto", "manual"):
            if pq_mode == "auto":
                proc_edits["purchase_quantity"] = None
            else:
                manual_val = _parse_optional_float(form.get(form_key), PROCUREMENT_FIELD_META[key][0])
                if manual_val is None:
                    raise AssessError("选择「手动指定采购量」时必须填写具体采购数量；若需自动按 MOQ 计算请选择自动模式")
                proc_edits["purchase_quantity"] = manual_val
        elif key == "other_fixed_cost":
            if other_unknown:
                proc_edits["other_fixed_cost"] = None
            elif form_key in form:
                raw_other = (form.get(form_key) or "").strip()
                if raw_other == "":
                    if "other_fixed_cost" in base_proc and base_proc["other_fixed_cost"] is None:
                        proc_edits["other_fixed_cost"] = None
                else:
                    proc_edits["other_fixed_cost"] = _parse_optional_float(raw_other, PROCUREMENT_FIELD_META[key][0])
        elif form_key in form:
            label = PROCUREMENT_FIELD_META.get(key, (key, ""))[0]
            proc_edits[key] = _parse_optional_float(form.get(form_key), label)

        b_key = f"basis.{key}"
        if b_key in form and form[b_key].strip():
            item_basis[key] = _check_basis(form[b_key].strip(), b_key)
        s_key = f"source.{key}"
        if s_key in form and form[s_key].strip():
            item_source[key] = form[s_key].strip()

    if proc_edits:
        edits["procurement"] = proc_edits
    if item_basis:
        edits["item_basis"] = item_basis
    if item_source:
        edits["item_source"] = item_source

    return {
        "scenario_name": scenario_name,
        "edit_source": edit_source,
        "default_basis": default_basis,
        "model_id": model_id,
        "model_change_reason": model_change_reason,
        "assumption_data_class": assumption_dc,
        "edits": edits,
    }


def parse_creator_form(form: dict[str, str], base_candidate: dict) -> dict:
    """将博主情景 HTML 表单字段解析为结构化参数（含 production_quantity_mode 自动/手动）。"""

    scenario_name = (form.get("scenario_name") or "").strip() or "试算情景"
    edit_source = (form.get("edit_source") or "").strip()
    if not edit_source:
        raise AssessError("请填写本次试算的修改依据/出处（edit_source）")
    default_basis = _check_basis((form.get("default_basis") or "tentative").strip(), "default_basis")
    model_id = (form.get("model_id") or "").strip() or None
    model_change_reason = (form.get("model_change_reason") or "").strip() or None
    assumption_dc = (form.get("assumption_data_class") or "").strip() or None
    if assumption_dc is not None and assumption_dc not in ASSUMPTION_DATA_CLASSES:
        raise AssessError(f"估算假设性质须为 {' / '.join(ASSUMPTION_DATA_CLASSES)} 之一")

    edits: dict = {}
    if "supply_fit_category" in form and form["supply_fit_category"].strip():
        edits["supply_fit_category"] = form["supply_fit_category"].strip()
    if "verify_estimated_hours" in form:
        edits["verify_estimated_hours"] = _parse_optional_float(form.get("verify_estimated_hours"), "预估核实工时")

    prod_q_mode = (form.get("production_quantity_mode") or "").strip()
    prod_edits = {}
    item_basis = {}
    item_source = {}
    for key in creator_mod.PRODUCT_KEYS:
        form_key = f"product.{key}"
        if key == "production_quantity" and prod_q_mode in ("auto", "manual"):
            if prod_q_mode == "auto":
                prod_edits["production_quantity"] = None
            else:
                manual_val = _parse_optional_float(form.get(form_key), CREATOR_FIELD_META[key][0])
                if manual_val is None:
                    raise AssessError("选择「手动指定首批生产量」时必须填写具体数量")
                prod_edits["production_quantity"] = manual_val
        elif form_key in form:
            label = CREATOR_FIELD_META.get(key, (key, ""))[0]
            prod_edits[key] = _parse_optional_float(form.get(form_key), label)
        b_key = f"basis.product.{key}"
        if b_key in form and form[b_key].strip():
            item_basis[key] = _check_basis(form[b_key].strip(), b_key)
        s_key = f"source.product.{key}"
        if s_key in form and form[s_key].strip():
            item_source[key] = form[s_key].strip()
    if prod_edits:
        edits["product"] = prod_edits
    if item_basis:
        edits["item_basis"] = item_basis
    if item_source:
        edits["item_source"] = item_source

    pay_edits = {}
    if "payment.collection_days" in form:
        days = _parse_optional_int(form.get("payment.collection_days"), "交付后回款天数")
        if days is not None:
            pay_edits["collection_days"] = days
    if "payment.terms" in form and form["payment.terms"].strip():
        pay_edits["terms"] = form["payment.terms"].strip()
    if pay_edits:
        edits["payment"] = pay_edits

    if "restock.enabled" in form or any(f"restock.{k}" in form for k in creator_mod.RESTOCK_KEYS):
        enabled = form.get("restock.enabled") in ("1", "true", "on", "yes")
        restock_edits: dict = {"enabled": enabled}
        for key in creator_mod.RESTOCK_KEYS:
            f_key = f"restock.{key}"
            if f_key in form:
                label = RESTOCK_FIELD_META.get(key, (key, ""))[0]
                restock_edits[key] = _parse_optional_float(form.get(f_key), label)
        edits["restock"] = restock_edits

    return {
        "scenario_name": scenario_name,
        "edit_source": edit_source,
        "default_basis": default_basis,
        "model_id": model_id,
        "model_change_reason": model_change_reason,
        "assumption_data_class": assumption_dc,
        "edits": edits,
    }


# ---------------------------------------------------------------- 不可变持久化与对比


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)


class AssessmentStore:
    """收益评估不可变持久化仓库（append-only，线程安全，兼容 W4/W5 按 opportunity_key + data_class 读取）。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            ensure_schema(conn)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _compute_snapshot_sha(self, payload: dict) -> str:
        canonical = {
            "assessment_id": payload["assessment_id"],
            "opportunity_key": payload["opportunity_key"],
            "scout_id": payload["scout_id"],
            "scout_version": payload["scout_version"],
            "run_id": payload["run_id"],
            "item_key": payload["item_key"],
            "source_data_class": payload["source_data_class"],
            "data_class": payload["data_class"],
            "scenario_kind": payload["scenario_kind"],
            "scenario_seq": payload["scenario_seq"],
            "scenario_name": payload["scenario_name"],
            "parent_assessment_id": payload["parent_assessment_id"],
            "model_id": payload["model_id"],
            "model_version": payload["model_version"],
            "default_model_id": payload["default_model_id"],
            "model_change_reason": payload["model_change_reason"],
            "currency": payload["currency"],
            "period": payload["period"],
            "evaluated_at": payload["evaluated_at"],
            "created_at": payload["created_at"],
            "conclusion": payload["conclusion"],
            "inputs_sha256": payload["inputs_sha256"],
            "candidate": payload["candidate"],
            "scenario_assumptions": payload["scenario_assumptions"],
            "result": payload["result"],
            "changes": payload["changes"],
            "context": payload["context"],
        }
        return _sha256_obj(canonical)

    def _row_to_record(self, row: sqlite3.Row) -> dict:
        record = {
            "assessment_id": row["assessment_id"],
            "opportunity_key": row["opportunity_key"],
            "scout_id": row["scout_id"],
            "scout_version": row["scout_version"],
            "run_id": row["run_id"],
            "item_key": row["item_key"],
            "source_data_class": row["source_data_class"],
            "source_data_class_label": SOURCE_DATA_CLASS_LABELS.get(row["source_data_class"], row["source_data_class"]),
            "data_class": row["data_class"],
            "data_class_label": ASSUMPTION_DATA_CLASS_LABELS.get(row["data_class"], row["data_class"]),
            "scenario_kind": row["scenario_kind"],
            "scenario_kind_label": SCENARIO_KIND_LABELS.get(row["scenario_kind"], row["scenario_kind"]),
            "scenario_seq": row["scenario_seq"],
            "scenario_name": row["scenario_name"],
            "parent_assessment_id": row["parent_assessment_id"],
            "model_id": row["model_id"],
            "model_version": row["model_version"],
            "default_model_id": row["default_model_id"],
            "model_change_reason": row["model_change_reason"],
            "currency": row["currency"],
            "period": row["period"],
            "evaluated_at": row["evaluated_at"],
            "created_at": row["created_at"],
            "conclusion": row["conclusion"],
            "conclusion_label": CONCLUSION_LABELS.get(row["conclusion"], row["conclusion"]),
            "inputs_sha256": row["inputs_sha256"],
            "snapshot_sha256": row["snapshot_sha256"],
            "candidate": json.loads(row["candidate_json"]),
            "scenario_assumptions": json.loads(row["assumptions_json"]),
            "result": json.loads(row["result_json"]),
            "changes": json.loads(row["changes_json"]),
            "context": json.loads(row["context_json"]),
        }
        expected_sha = self._compute_snapshot_sha(record)
        record["integrity_ok"] = expected_sha == row["snapshot_sha256"]
        return record

    def save_assessment(
        self,
        *,
        candidate: dict,
        context: AssessmentContext,
        scenario_kind: str = "baseline",
        scenario_name: str = "基准估算",
        parent_assessment_id: str | None = None,
        model_id: str | None = None,
        model_change_reason: str | None = None,
        evidence_rows=None,
        scenario_assumptions: dict | None = None,
        changes: list[dict] | None = None,
        created_at: str | None = None,
    ) -> dict:
        if scenario_kind not in SCENARIO_KINDS:
            raise AssessError(f"scenario_kind 须为 {' / '.join(SCENARIO_KINDS)} 之一")
        clean_assumptions = _validate_scenario_assumptions(scenario_assumptions)
        raw_ev_snapshot = _serialize_evidence_rows(evidence_rows)
        result = evaluate_opportunity(
            candidate,
            context=context,
            model_id=model_id,
            model_change_reason=model_change_reason,
            evidence_rows=raw_ev_snapshot,
            scenario_assumptions=clean_assumptions,
        )
        frozen_context = context.to_dict()
        if raw_ev_snapshot:
            frozen_context["evidence_rows_snapshot"] = raw_ev_snapshot
        if not frozen_context.get("source_evidence_refs") and result["gate"].get("evidence_refs"):
            frozen_context["source_evidence_refs"] = result["gate"]["evidence_refs"]

        assessment_id = f"asm_{uuid.uuid4().hex[:12]}"
        saved_at = created_at or _utc_now()
        inputs_sha = context.inputs_sha256 or _sha256_obj({"candidate": candidate, "assumptions": clean_assumptions})
        src_dc = context.resolved_source_data_class()

        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(scenario_seq), 0) AS max_seq FROM web_assessments WHERE opportunity_key = ?",
                (context.opportunity_key,),
            ).fetchone()
            seq = int(row["max_seq"]) + 1

            payload = {
                "assessment_id": assessment_id,
                "opportunity_key": context.opportunity_key,
                "scout_id": context.scout_id,
                "scout_version": context.scout_version,
                "run_id": context.run_id,
                "item_key": context.item_key,
                "source_data_class": src_dc,
                "data_class": context.data_class,
                "scenario_kind": scenario_kind,
                "scenario_seq": seq,
                "scenario_name": scenario_name.strip() or ("基准估算" if scenario_kind == "baseline" else f"试算 #{seq}"),
                "parent_assessment_id": parent_assessment_id,
                "model_id": result["model_id"],
                "model_version": result["model_version"],
                "default_model_id": context.default_model_id,
                "model_change_reason": result["model_change_reason"],
                "currency": result["currency"],
                "period": result["period"],
                "evaluated_at": result["evaluated_at"],
                "created_at": saved_at,
                "conclusion": result["conclusion"],
                "inputs_sha256": inputs_sha,
                "candidate": deepcopy(candidate),
                "scenario_assumptions": clean_assumptions,
                "result": result,
                "changes": list(changes or []),
                "context": frozen_context,
            }
            snapshot_sha = self._compute_snapshot_sha(payload)
            conn.execute(
                """
                INSERT INTO web_assessments (
                    assessment_id, opportunity_key, scout_id, scout_version, run_id, item_key,
                    source_data_class, data_class, scenario_kind, scenario_seq, scenario_name,
                    parent_assessment_id, model_id, model_version, default_model_id, model_change_reason,
                    currency, period, evaluated_at, created_at, conclusion,
                    inputs_sha256, snapshot_sha256,
                    candidate_json, assumptions_json, result_json, changes_json, context_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    payload["assessment_id"],
                    payload["opportunity_key"],
                    payload["scout_id"],
                    payload["scout_version"],
                    payload["run_id"],
                    payload["item_key"],
                    payload["source_data_class"],
                    payload["data_class"],
                    payload["scenario_kind"],
                    payload["scenario_seq"],
                    payload["scenario_name"],
                    payload["parent_assessment_id"],
                    payload["model_id"],
                    payload["model_version"],
                    payload["default_model_id"],
                    payload["model_change_reason"],
                    payload["currency"],
                    payload["period"],
                    payload["evaluated_at"],
                    payload["created_at"],
                    payload["conclusion"],
                    payload["inputs_sha256"],
                    snapshot_sha,
                    _canonical_json(payload["candidate"]),
                    _canonical_json(payload["scenario_assumptions"]),
                    _canonical_json(payload["result"]),
                    _canonical_json(payload["changes"]),
                    _canonical_json(payload["context"]),
                ),
            )
            saved_row = conn.execute(
                "SELECT * FROM web_assessments WHERE assessment_id = ?",
                (assessment_id,),
            ).fetchone()
            return self._row_to_record(saved_row)

    def save_baseline_from_resolved(
        self,
        resolved: ResolvedRunItem,
        *,
        scenario_name: str = "基准估算",
        model_id: str | None = None,
        model_change_reason: str | None = None,
        created_at: str | None = None,
    ) -> dict:
        if not resolved.model_supported or resolved.context is None or resolved.candidate is None:
            raise AssessError(resolved.unsupported_reason or "当前条目不适用采购供货或博主定制收益模型")
        return self.save_assessment(
            candidate=resolved.candidate,
            context=resolved.context,
            scenario_kind="baseline",
            scenario_name=scenario_name,
            model_id=model_id,
            model_change_reason=model_change_reason,
            evidence_rows=resolved.evidence_rows,
            created_at=created_at,
        )

    def clone_and_assess(
        self,
        parent_assessment_id: str,
        edits: dict,
        *,
        scenario_name: str,
        edit_source: str,
        default_basis: str = "tentative",
        assumption_data_class: str | None = None,
        model_id: str | None = None,
        model_change_reason: str | None = None,
        evidence_rows=None,
        evaluated_at: str | None = None,
        created_at: str | None = None,
        expected_run_id: str | None = None,
        expected_item_key: str | None = None,
        expected_opportunity_key: str | None = None,
    ) -> dict:
        parent = self.get_assessment(parent_assessment_id)
        if parent is None:
            raise AssessNotFound(f"找不到基准/父估算：{parent_assessment_id}")
        if not parent["integrity_ok"]:
            raise AssessError(f"父估算 {parent_assessment_id} 快照校验不一致，拒绝基于其衍生")

        if expected_run_id is not None and parent["run_id"] != expected_run_id:
            raise AssessForbidden(
                f"父估算 {parent_assessment_id} 属于运行 {parent['run_id']!r}，"
                f"不属于当前运行 {expected_run_id!r}，拒绝跨运行派生"
            )
        if expected_item_key is not None and parent["item_key"] != expected_item_key:
            raise AssessForbidden(
                f"父估算 {parent_assessment_id} 属于条目 {parent['item_key']!r}，"
                f"不属于当前条目 {expected_item_key!r}，拒绝跨条目派生"
            )
        if expected_opportunity_key is not None and parent["opportunity_key"] != expected_opportunity_key:
            raise AssessForbidden(
                f"父估算 {parent_assessment_id} 属于商机 {parent['opportunity_key']!r}，"
                f"不属于当前商机 {expected_opportunity_key!r}"
            )

        ctx_dict = deepcopy(parent["context"])
        if evaluated_at is not None:
            ctx_dict["evaluated_at"] = evaluated_at
        if assumption_data_class is not None:
            if assumption_data_class not in ASSUMPTION_DATA_CLASSES:
                raise AssessError(f"估算假设性质非法：{assumption_data_class!r}")
            ctx_dict["data_class"] = assumption_data_class
        ctx_dict["source_data_class"] = parent["source_data_class"]
        ctx = AssessmentContext.from_dict(ctx_dict)

        target_model = model_id or parent["model_id"]
        if target_model == PROCUREMENT_MODEL_ID:
            updated_cand, updated_assumptions, changes = apply_procurement_edits(
                parent["candidate"],
                edits,
                edit_source=edit_source,
                default_basis=default_basis,
                currency=ctx.currency,
                base_assumptions=parent["scenario_assumptions"],
            )
            rows = evidence_rows if evidence_rows is not None else ctx_dict.get("evidence_rows_snapshot")
        else:
            updated_cand, changes = apply_creator_edits(
                parent["candidate"],
                edits,
                edit_source=edit_source,
                default_basis=default_basis,
                currency=ctx.currency,
            )
            updated_assumptions = {}
            rows = None

        reason = model_change_reason
        if reason is None and target_model == parent["model_id"] and target_model != ctx.default_model_id:
            reason = parent["model_change_reason"]

        return self.save_assessment(
            candidate=updated_cand,
            context=ctx,
            scenario_kind="what_if",
            scenario_name=scenario_name,
            parent_assessment_id=parent_assessment_id,
            model_id=target_model,
            model_change_reason=reason,
            evidence_rows=rows,
            scenario_assumptions=updated_assumptions,
            changes=changes,
            created_at=created_at,
        )

    def get_assessment(self, assessment_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM web_assessments WHERE assessment_id = ?",
                (assessment_id,),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None

    def list_assessments(
        self,
        *,
        opportunity_key: str | None = None,
        run_id: str | None = None,
        item_key: str | None = None,
        scout_id: str | None = None,
        scout_version: str | None = None,
        source_data_class: str | None = None,
        data_class: str | None = None,
    ) -> list[dict]:
        clauses = []
        params = []
        if opportunity_key is not None:
            clauses.append("opportunity_key = ?")
            params.append(opportunity_key)
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        if item_key is not None:
            clauses.append("item_key = ?")
            params.append(item_key)
        if scout_id is not None:
            clauses.append("scout_id = ?")
            params.append(scout_id)
        if scout_version is not None:
            clauses.append("scout_version = ?")
            params.append(scout_version)
        if source_data_class is not None:
            clauses.append("source_data_class = ?")
            params.append(source_data_class)
        if data_class is not None:
            clauses.append("data_class = ?")
            params.append(data_class)
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM web_assessments{where_sql} ORDER BY opportunity_key ASC, scenario_seq ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_record(r) for r in rows]

    def snapshot_ref(self, assessment_id: str) -> dict:
        """生成供 W5 实施与交付复盘引用的不可变估算快照包（保留 canonical opportunity_key + run_id/item_key）。"""

        rec = self.get_assessment(assessment_id)
        if rec is None:
            raise AssessNotFound(f"找不到评估记录：{assessment_id}")
        if not rec["integrity_ok"]:
            raise AssessError(f"评估记录 {assessment_id} 指纹校验失败，不能作为实施基准引用")
        res = rec["result"]
        model = res.get("model") or {}
        mid = model.get("scenario_mid") if model.get("status") == "modelled" else None
        ctx = rec["context"]
        return {
            "ref_format": "pigsy-scout-assessment-ref/1",
            "assessment_id": rec["assessment_id"],
            "snapshot_sha256": rec["snapshot_sha256"],
            "inputs_sha256": rec["inputs_sha256"],
            "opportunity_key": rec["opportunity_key"],
            "lead_key": ctx.get("lead_key"),
            "scope_key": ctx.get("scope_key"),
            "round_id": ctx.get("round_id"),
            "lot_id": ctx.get("lot_id"),
            "scout_id": rec["scout_id"],
            "scout_version": rec["scout_version"],
            "run_id": rec["run_id"],
            "item_key": rec["item_key"],
            "source_data_class": rec["source_data_class"],
            "data_class": rec["data_class"],
            "scenario_kind": rec["scenario_kind"],
            "scenario_seq": rec["scenario_seq"],
            "scenario_name": rec["scenario_name"],
            "model_id": rec["model_id"],
            "model_version": rec["model_version"],
            "default_model_id": rec["default_model_id"],
            "model_change_reason": rec["model_change_reason"],
            "currency": rec["currency"],
            "period": rec["period"],
            "evaluated_at": rec["evaluated_at"],
            "created_at": rec["created_at"],
            "conclusion": rec["conclusion"],
            "conclusion_label": rec["conclusion_label"],
            "summary_metrics": (
                {
                    "net_low": model["scenario_low"]["net"],
                    "net_mid": mid["net"],
                    "net_high": model["scenario_high"]["net"],
                    "peak_cash": mid["peak_cash"],
                    "roi": mid["roi"],
                    "labor_hours": model.get("labor_hours"),
                    "labor_cost": model.get("labor_cost"),
                    "confidence": model.get("confidence"),
                }
                if mid
                else None
            ),
            "cost_breakdown": res.get("cost_breakdown"),
            "source_evidence_refs": ctx.get("source_evidence_refs") or [],
        }

    def compare_assessments(self, base_id: str, target_id: str) -> dict:
        base = self.get_assessment(base_id)
        target = self.get_assessment(target_id)
        if base is None:
            raise AssessNotFound(f"找不到基准估算：{base_id}")
        if target is None:
            raise AssessNotFound(f"找不到对比估算：{target_id}")
        return build_comparison(base, target)


def _metric_snapshot(record: dict) -> dict:
    res = record["result"]
    model = res.get("model") or {}
    if model.get("status") != "modelled":
        return {
            "modelled": False,
            "conclusion": record["conclusion"],
            "conclusion_label": record["conclusion_label"],
            "missing_count": len(res.get("missing_items") or []),
            "net_low": None,
            "net_mid": None,
            "net_high": None,
            "peak_cash": None,
            "roi": None,
            "labor_hours": None,
            "leftover": None,
            "sellable_or_delivered": None,
            "order_quantity": None,
            "restock_net": None,
            "with_restock_net": None,
            "with_restock_peak": None,
        }
    qty = model["quantity"]
    restock = model.get("restock") or {}
    with_r = model.get("with_restock") or {}
    return {
        "modelled": True,
        "conclusion": record["conclusion"],
        "conclusion_label": record["conclusion_label"],
        "missing_count": len(res.get("missing_items") or []),
        "net_low": model["scenario_low"]["net"],
        "net_mid": model["scenario_mid"]["net"],
        "net_high": model["scenario_high"]["net"],
        "peak_cash": model["scenario_mid"]["peak_cash"],
        "roi": model["scenario_mid"]["roi"],
        "labor_hours": model.get("labor_hours"),
        "leftover": qty.get("leftover_not_counted"),
        "sellable_or_delivered": qty.get("sellable") if "sellable" in qty else qty.get("delivered"),
        "order_quantity": qty.get("purchase_quantity") if "purchase_quantity" in qty else qty.get("production_quantity"),
        "restock_net": restock.get("net") if restock.get("status") == "modelled" else None,
        "with_restock_net": (with_r.get("scenario_mid") or {}).get("net") if with_r else None,
        "with_restock_peak": (with_r.get("scenario_mid") or {}).get("peak_cash") if with_r else None,
    }


def _delta(a, b):
    if a is None or b is None:
        return None
    return b - a


def build_comparison(base: dict, target: dict) -> dict:
    """强制校验同对象、同币种、同周期、同来源性质，构建两次不可变估算对比。"""

    if base["opportunity_key"] != target["opportunity_key"]:
        raise AssessError(
            f"不可跨商机对象比较：{base['opportunity_key']} 与 {target['opportunity_key']} 不是同一商机"
        )
    if base["currency"] != target["currency"]:
        raise AssessError(
            f"不可跨币种比较：{base['currency']} 与 {target['currency']} 口径不同"
        )
    if base["period"] != target["period"]:
        raise AssessError(
            f"不可跨收益周期比较：{base['period']} 与 {target['period']} 口径不同"
        )
    if base["source_data_class"] != target["source_data_class"]:
        raise AssessError(
            f"不可跨来源性质比较：{base['source_data_class']} 与 {target['source_data_class']} 来源性质不同"
        )

    bm = _metric_snapshot(base)
    tm = _metric_snapshot(target)
    same_model = base["model_id"] == target["model_id"]
    same_assumption_class = base["data_class"] == target["data_class"]

    metrics_rows = [
        ("net_mid", "基准净收益（中位）", bm["net_mid"], tm["net_mid"], True),
        ("net_low", "净收益下限（保守）", bm["net_low"], tm["net_low"], True),
        ("net_high", "净收益上限（乐观）", bm["net_high"], tm["net_high"], True),
        ("peak_cash", "峰值资金占用", bm["peak_cash"], tm["peak_cash"], True),
        ("roi", "ROI（净收益 ÷ 峰值现金）", bm["roi"], tm["roi"], False),
        ("labor_hours", "人工小时", bm["labor_hours"], tm["labor_hours"], False),
        ("order_quantity", "采购/生产总量", bm["order_quantity"], tm["order_quantity"], False),
        ("sellable_or_delivered", "可售/交付数量", bm["sellable_or_delivered"], tm["sellable_or_delivered"], False),
        ("leftover", "未售余量（不计收入）", bm["leftover"], tm["leftover"], False),
    ]
    if bm["restock_net"] is not None or tm["restock_net"] is not None:
        metrics_rows.extend(
            [
                ("restock_net", "独立补货净收益", bm["restock_net"], tm["restock_net"], True),
                ("with_restock_net", "含补货合并净收益（参考）", bm["with_restock_net"], tm["with_restock_net"], True),
                ("with_restock_peak", "含补货合并峰值现金（保守）", bm["with_restock_peak"], tm["with_restock_peak"], True),
            ]
        )

    rows = []
    for key, label, b_val, t_val, is_money in metrics_rows:
        rows.append(
            {
                "key": key,
                "label": label,
                "base": b_val,
                "target": t_val,
                "delta": _delta(b_val, t_val),
                "is_money": is_money,
            }
        )

    base_inputs = {item["key"]: item for item in base["result"].get("input_rows") or []}
    target_inputs = {item["key"]: item for item in target["result"].get("input_rows") or []}
    all_keys = list(base_inputs.keys()) + [k for k in target_inputs.keys() if k not in base_inputs]
    param_diffs = []
    for key in all_keys:
        bi = base_inputs.get(key)
        ti = target_inputs.get(key)
        b_val = bi["value"] if bi else None
        t_val = ti["value"] if ti else None
        b_basis = bi["basis"] if bi else None
        t_basis = ti["basis"] if ti else None
        if b_val != t_val or b_basis != t_basis:
            param_diffs.append(
                {
                    "key": key,
                    "label": (ti or bi)["label"],
                    "base_value": b_val,
                    "target_value": t_val,
                    "base_basis": b_basis,
                    "target_basis": t_basis,
                    "target_source": (ti or {}).get("source"),
                }
            )

    return {
        "same_currency": True,
        "same_period": True,
        "same_source_data_class": True,
        "same_assumption_data_class": same_assumption_class,
        "same_model": same_model,
        "currency": base["currency"],
        "period": base["period"],
        "source_data_class": base["source_data_class"],
        "base": {
            "assessment_id": base["assessment_id"],
            "scenario_seq": base["scenario_seq"],
            "scenario_name": base["scenario_name"],
            "scenario_kind": base["scenario_kind"],
            "scenario_kind_label": base["scenario_kind_label"],
            "model_id": base["model_id"],
            "scout_version": base["scout_version"],
            "source_data_class": base["source_data_class"],
            "data_class": base["data_class"],
            "created_at": base["created_at"],
            "evaluated_at": base["evaluated_at"],
            "conclusion_label": base["conclusion_label"],
            "snapshot_sha256": base["snapshot_sha256"],
        },
        "target": {
            "assessment_id": target["assessment_id"],
            "scenario_seq": target["scenario_seq"],
            "scenario_name": target["scenario_name"],
            "scenario_kind": target["scenario_kind"],
            "scenario_kind_label": target["scenario_kind_label"],
            "model_id": target["model_id"],
            "scout_version": target["scout_version"],
            "source_data_class": target["source_data_class"],
            "data_class": target["data_class"],
            "created_at": target["created_at"],
            "evaluated_at": target["evaluated_at"],
            "conclusion_label": target["conclusion_label"],
            "snapshot_sha256": target["snapshot_sha256"],
        },
        "metrics": rows,
        "param_diffs": param_diffs,
    }
