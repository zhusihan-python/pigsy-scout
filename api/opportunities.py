"""UI 2.0 商机中心（M5-A）：/api/v1/admin/opportunities 的契约模型与实现。

数据范围与去重沿用 W4（webfollow.FollowStore.overview_metrics）：管理工作台里成功、来源授权仍有效、
非仅画像命中的运行条目，按 canonical_opportunity 的 lead_key 跨 Scout 去重；路径 B 已转入验证的
单条需求各计一次。一次采集运行就是一个批次（batch_id = 运行 id）。列表、分组计数、详情与动作
都从同一份枚举取数，筛选条件相同时 total 与各组计数口径一致。

动作只开放既有业务已支持的阶段操作与反馈记录（W4 验证闭环）：
- open_task：门禁、粗排、付款方身份与任务分支全部取自 FollowStore.prepare_validation_from_run；
- 其余 8 个动作即 8 类验证事件，校验与去重全部由 validation.parse_event / record_event 完成
  （买家确认须是付款方、推进须引用有效报价、供应商报价与粉丝兴趣永不计为买家确认）。
提交带 expected_version 与 idempotency_key；版本核对、业务写入与动作登记在同一个
BEGIN IMMEDIATE 事务内完成，没有中间态：要么全部提交，要么一行都不留。
反馈动作的目标任务按归属核对两次（读取快照时与事务内各一次：绑定在本商机上、数据类一致），不属于本商机
的视同不存在。Demo 文件在事务内、归属与版本核对之后才落盘；提交失败时清理没有被任何事件引用的文件。

响应不输出本机绝对路径、公告原文、Demo 文件路径与配置文件引用。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from pigsy_scout import config as cfg_mod
from pigsy_scout import creator as creator_mod
from pigsy_scout import metrics, opportunity_identity, validation, webassess, webfollow
from pigsy_scout.workbench import WorkbenchError

from . import admin, demo, real
from .admin import AdminError
from .business_materials import BusinessMaterialView
from .record_links import NOTICE_REASON, RelatedRecord, verified_notice
from .verification_notes import VerificationNote

OpportunityStatus = Literal["pending", "passed", "rejected", "verified"]
OpportunityPathType = Literal["procurement", "creator"]
OpportunityDataClass = Literal["operational", "simulated"]
FeedbackRole = Literal["buyer", "procurement_lead", "supplier", "audience", "operator"]

STATUS_LABELS = {"pending": "待核实", "passed": "筛选通过", "rejected": "已淘汰", "verified": "已确认"}
PATH_LABELS = {"procurement": "路径 A · 跨境小批量采购", "creator": "路径 B · 博主定制产品"}
STATUS_ORDER = ("pending", "passed", "rejected", "verified")
PATH_ORDER = ("procurement", "creator")
# 关闭任务且从未获买家确认时构成「已淘汰」的结果；advanced 必然先有买家确认（status 恒为 verified）
CLOSED_OUTCOMES = ("rejected", "expired", "withdrawn")
FEEDBACK_ACTIONS = ("buyer_confirmation", "quote", "advance", "reply", "reject", "expire", "withdraw", "demo")
ACTION_LABELS = {"open_task": "打开询价 / Demo 验证任务", **validation.TYPE_LABELS}
# 反馈动作请求体里直接对应事件字段的名字（event_id、data_class、type 由服务端给出；advance 的下一步
# 在请求体里叫 next_step，落库时写成事件字段 action）
EVENT_FIELDS = ("note", "organization", "spec", "supplier", "quantity", "quantity_low", "quantity_high",
                "unit_price", "currency", "delivery_terms", "moq", "valid_until", "recipient", "quote_event_id")


# ---------------------------------------------------------------- 契约模型（资源）


class ManageScreening(BaseModel):
    """筛选决定。outcome 为 null 表示没有筛选记录（规则停用，或来源不是运行条目）。"""

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["pass", "verify", "reject"] | None
    rule_id: str | None
    rule_version: str | None
    evaluated_at: str | None
    reason_code: str | None
    reason: str | None


class ManageValidation(BaseModel):
    """验证概览。outcome 取第一条进行中任务的结果，没有进行中任务时取最后一条任务的结果；
    state 是该任务由事件推导出的状态，没有任务时为 no_task。"""

    model_config = ConfigDict(extra="forbid")

    tasks: int
    open: int
    outcome: Literal["pending", "advanced", "rejected", "expired", "withdrawn"] | None
    state: str
    state_label: str


class ManageProgress(BaseModel):
    """当前参考口径（不是冻结批次）：观察期 336 小时，报价时限取该商机第一条验证任务保存的时限
    （无任务为 72 小时），截止为读取时刻。quote_status 为 not_confirmed / immature / bucketed。"""

    model_config = ConfigDict(extra="forbid")

    matured: bool
    contacted: bool
    confirmed: bool
    window_end: str
    quote_status: str
    quote_bucket: str | None


class ManageOpportunity(BaseModel):
    """管理工作台的一条商机（跨 Scout 去重后的一个潜在买家的一项需求）。

    id、title、path_type、status、created_at、summary 与 M3 只读列表同义。status 的得出规则：
    有买家确认事件即 verified；硬规则淘汰（含授权门禁阻断），或验证已关闭且从未获买家确认
    （买家拒绝 / 超时 / 运营淘汰）为 rejected；筛选通过为 passed；其余为 pending。
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    path_type: OpportunityPathType
    status: OpportunityStatus
    created_at: str
    summary: str
    data_class: OpportunityDataClass
    batch_id: str = Field(description="首次入池所在的采集运行 id")
    batch_label: str
    source: str = Field(description="来源连接器")
    config_version: str = Field(description="首次入池所用配置版本标签")
    scout_id: str = Field(description="首次入池所属 Scout")
    scout_name: str
    item_key: str | None = Field(description="首次入池所在运行条目；非运行条目来源时为 null")
    buyer: str | None
    screening: ManageScreening
    validation: ManageValidation
    progress: ManageProgress
    evidence_count: int
    discovery_count: int = Field(description="命中过该需求的运行条目数；大于 1 表示跨 Scout 去重")
    thumbnail: str | None = Field(
        description="安全可用的缩略图：同站路径（以 /api/ 开头）或 data:image 位图；没有为 null。"
                    "工作台目前没有商机的图片来源，本轮恒为 null，字段保留供界面绑定")
    material: BusinessMaterialView | None = Field(
        default=None,
        description="可信业务资料（I4 复验）：有出处的业务标题、平台与发布者、人读原文、已知事实与"
                    "当前核查问题，按业务键（data_class + lead_key）关联；未装载时为 null，界面按"
                    "记录原字段展示。关联不改变任何业务口径")


class ManageGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    total: int


class ManageBatch(BaseModel):
    """列表里的批次就是一次采集运行。"""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    label: str
    scout_id: str
    status: Literal["ok"]
    leads: int = Field(description="当前筛选范围内由该运行发现（不限首次）的商机数")


class ManageOpportunitiesData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ManageOpportunity]
    total: int
    page: int
    page_size: int
    groups: list[ManageGroup] | None = Field(
        description="分组计数，给了 group_by 才有。total 对全部命中项计算，不受 group 与分页影响；"
                    "status / path_type / data_class 每条商机只归一组，合计等于 total；"
                    "scout_id 按发现过该商机的 Scout 计，跨 Scout 去重的商机会计入每个 Scout，合计可大于 total")
    group_by: str | None
    group: str | None
    scout_id: str | None = Field(description="按 Scout 定位时回显该 scout_id；未按 Scout 筛选为 null")
    scout_name: str | None
    batches: list[ManageBatch] = Field(
        description="当前筛选范围内（不含 batch_id 自身）出现过的采集运行，按运行时间倒序")
    data_origin: Literal["operational", "simulated", "mixed"] = Field(
        description="命中项的数据性质：全部运营数据为 operational，全部演示 / 模拟数据为 simulated，"
                    "两者都有为 mixed；没有命中时按工作台全部商机计")
    excluded_other_path_type: int = Field(
        description="因所属 Scout 不是采购或博主路径而未纳入商机中心的发现数（如论坛探测）")


class ManageScoutRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    scout_name: str


class ManageDiscovery(BaseModel):
    """命中过该需求的一次运行条目。"""

    model_config = ConfigDict(extra="forbid")

    scout_id: str
    scout_name: str
    version_id: str | None
    version_tag: str
    batch_id: str
    item_key: str | None
    source_id: str
    connector: str
    source_data_class: str
    observed_at: str
    final_outcome: str | None


class ManageEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    release_id: str | None
    role: str | None = Field(description="batch_hit 为当次命中，prior_decision_basis 为决定依据的先前公告，"
                                         "authorization 为博主授权原件")
    release_date: str | None
    observed_at: str | None
    title: str | None
    buyer_name: str | None
    notice_url: str | None
    lot_ids: list[str]
    verified: bool | None = Field(description="原文或冻结件的 sha256 是否核对一致")
    verify_status: str | None
    raw_sha256: str | None
    ocid: str | None
    candidate_id: str | None
    evidence_ref: str | None
    authorization_sha256: str | None
    candidate_sha256: str | None


class ManageEvidenceBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "missing"]
    reason: str | None = Field(description="status 为 missing 时的原因码")
    items: list[ManageEvidence]


class ManageDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_id: int | None
    outcome: str
    rule_id: str | None
    rule_version: str | None
    config_version: str | None
    evaluated_at: str | None
    recorded_at: str | None
    reason_code: str | None
    reason: str | None
    source: str = Field(description="rule_decisions 为池库里的决定记录，run_item 为运行条目里的门禁结论")


class ManageDecisionBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "missing"]
    reason: str | None
    items: list[ManageDecision] = Field(description="最新在前")


class ManageAssessmentMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    modelled: bool = Field(description="false 表示缺项或门禁 / 粗排未过，没有建模，各数值为 null")
    net_low: float | None
    net_mid: float | None
    net_high: float | None
    peak_cash: float | None
    roi: float | None
    labor_hours: float | None
    confidence: str | None
    confidence_label: str | None


class ManageAssessmentInput(BaseModel):
    """一条收益假设。basis 区分实报 reported、历史 historical 与暂定 tentative。"""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    value: float | str | None
    missing: bool
    required: bool
    basis: str | None
    basis_label: str | None
    source: str | None


class ManageMissingItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    next_action: str | None


class ManageGate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None
    reason_code: str | None
    reason: str | None


class ManageAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assessment_id: str
    scenario_kind: str
    scenario_name: str
    model_id: str
    model_version: str
    currency: str
    period: str
    evaluated_at: str
    created_at: str
    conclusion: str
    conclusion_label: str
    coarse_pass: bool
    integrity_ok: bool
    gate: ManageGate
    metrics: ManageAssessmentMetrics
    missing_items: list[ManageMissingItem]
    inputs: list[ManageAssessmentInput]
    next_step: str | None


class ManageAssessmentBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "missing"]
    reason: str | None = Field(description="status 为 missing 时的原因码，如 no_assessment")
    baseline: ManageAssessment | None
    scenarios: list[ManageAssessment]


class ManageDemoRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    openable: bool
    problem: str | None


class ManageTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: int
    kind: str
    kind_label: str
    status: Literal["open", "closed"]
    outcome: str
    outcome_label: str
    state: str
    state_label: str
    opened_at: str
    closed_at: str | None
    due_at: str
    overdue: bool
    quote_deadline_hours: int
    quote_deadline_at: str | None
    owner: str
    question: str
    payers: list[str] = Field(description="可充当确认方、推进方或拒绝方的付款方 / 博主身份写法")
    scout_id: str | None
    version_tag: str | None
    source_data_class: str


class ManageTimelineEntry(BaseModel):
    """验证时间线上的一条：task_opened 为建任务，event 为验证事件，action 为经管理接口提交并登记的动作。"""

    model_config = ConfigDict(extra="forbid")

    at: str
    recorded_at: str
    kind: Literal["task_opened", "event", "action"]
    task_id: int | None
    event_id: str | None
    event_type: str | None
    event_type_label: str | None
    action: str | None
    action_id: str | None
    role: str | None
    role_label: str | None
    by: str | None
    organization: str | None
    evidence_ref: str | None
    reason: str | None
    note: str | None
    summary: str | None
    demo: ManageDemoRef | None


class ManageAction(BaseModel):
    """详情给出的可执行动作。allowed 为 false 时 reason 说明原因，提交会被 422 拒绝。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["open_task", *FEEDBACK_ACTIONS]
    label: str
    task_id: int | None = Field(description="反馈动作的目标验证任务；open_task 为 null")
    task_kind: str | None = Field(description="open_task 将采用的分支：inquiry 询价或 demo")
    allowed: bool
    reason_code: str | None
    reason: str | None


class ManageMissing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    reason: str


class ManageHandover(BaseModel):
    """M7 项目定位块：这条商机对应的项目、现在能否启动实施及原因（只读提示，提交时重新核对）。"""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(description="项目 id：项目详情与动作端点用它；尚未启动时同样可据此提交启动实施")
    stage: Literal["implementation", "delivered", "maintenance", "closed"] | None = Field(
        description="项目当前阶段；尚未启动实施为 null")
    eligible: bool = Field(description="现在能否启动实施")
    reasons: list[str] = Field(description="不能启动的原因；eligible 为 true 时为空")
    assessment_id: str | None = Field(description="建议作为实施基准的估算 id；没有已完成的精算估算时为 null")
    requirements: dict | None = Field(
        description="实施阶段的交接字段要求（按商机首次入池的 Scout 版本）；已启动或没有版本时为 null")


class ManageOpportunityDetail(ManageOpportunity):
    related_records: list[RelatedRecord] = Field(default_factory=list)
    model_config = ConfigDict(extra="forbid")

    handover: ManageHandover | None = Field(
        default=None, description="项目定位块；本服务未装配项目管理时为 null")
    notes: list[VerificationNote] = Field(
        default_factory=list,
        description="运营内部核查记录（I4）：只增不改的独立备注，保存不改变 version、阶段、确认与任何统计")
    version: int = Field(description="当前版本：累计的验证任务数、验证事件数与动作登记数之和；动作提交须带")
    metrics_reason: str | None = Field(description="两项核心指标的逐条归因（当前参考口径）")
    scouts: list[ManageScoutRef]
    discoveries: list[ManageDiscovery]
    evidence: ManageEvidenceBlock
    decisions: ManageDecisionBlock
    assessment: ManageAssessmentBlock
    tasks: list[ManageTask]
    timeline: list[ManageTimelineEntry]
    actions: list[ManageAction]
    missing: list[ManageMissing]


# ---------------------------------------------------------------- 契约模型（动作请求与结果）


class ActionBase(BaseModel):
    """动作提交的公共字段。请求体多余字段一律 422。"""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=0, description="提交方读到的商机版本（详情的 version，从未操作过为 0）；"
                                                     "与当前版本不一致返回 409 version_conflict，请重新读取详情")
    idempotency_key: str = Field(min_length=1, max_length=128,
                                 description="幂等标识：同一键只执行一次，重放返回原动作记录（replayed=true）；"
                                             "同键不同内容返回 409。一次新的意图必须换键")
    operator: str = Field(min_length=1, max_length=100, description="操作人")
    reason: str | None = Field(default=None, max_length=500,
                               description="理由，登记到动作记录。未给时 open_task 取 question，反馈动作取 evidence_ref")


class OpenTaskAction(ActionBase):
    action: Literal["open_task"]
    owner: str | None = Field(default=None, max_length=100,
                              description="任务负责人；缺省用该 Scout 配置的 validation.default_owner")
    question: str = Field(min_length=1, max_length=1000, description="这次验证要消除的关键疑问")
    due_at: str = Field(min_length=1, max_length=40, description="任务期限，带时区的 ISO 8601 时刻，须晚于打开时刻")
    task_kind: Literal["demo", "inquiry"] | None = Field(
        default=None, description="缺省由业务规则决定。采购只能是 inquiry；博主需求在 demo 阶段不能选 inquiry")


class FeedbackBase(ActionBase):
    task_id: int = Field(ge=1, description="目标验证任务（详情 actions 里给出的 task_id）")
    at: str | None = Field(default=None, max_length=40, description="业务发生时刻，带时区的 ISO 8601；缺省为提交时刻")
    role: FeedbackRole = Field(description="信息来自哪一方。买家确认、推进、拒绝须为买家方；供应商报价须为 supplier "
                                           "或 operator；超时、淘汰、Demo 须为 operator")
    by: str | None = Field(default=None, max_length=100, description="信息来源署名；缺省同 operator")
    evidence_ref: str = Field(min_length=1, max_length=500, description="证据出处：邮件、聊天记录、报价单编号等可追溯的引用")
    note: str | None = Field(default=None, max_length=1000)


class BuyerConfirmationAction(FeedbackBase):
    """买家确认。organization 须是该任务的付款方 / 博主身份写法之一；粉丝兴趣请用 reply。"""

    action: Literal["buyer_confirmation"]
    organization: str = Field(min_length=1, max_length=200)
    spec: str = Field(min_length=1, max_length=2000, description="买家确认的规格")
    quantity: float = Field(gt=0, description="买家确认的数量")


class QuoteAction(FeedbackBase):
    """供应商报价。只是报价，不计为买家确认，也不代表买家推进。"""

    action: Literal["quote"]
    supplier: str = Field(min_length=1, max_length=200)
    spec: str = Field(min_length=1, max_length=2000)
    quantity: float | None = Field(default=None, gt=0, description="固定数量；与数量范围二选一")
    quantity_low: float | None = Field(default=None, gt=0)
    quantity_high: float | None = Field(default=None, gt=0)
    unit_price: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=16)
    delivery_terms: str | None = Field(default=None, max_length=500)
    moq: float | None = Field(default=None, gt=0)
    valid_until: str | None = Field(default=None, max_length=40, description="报价有效期，须晚于报价时刻")


class AdvanceAction(FeedbackBase):
    """买家推进。须引用本任务内一条有效报价（规格、数量、价格、币种、交付条款覆盖买家确认）。"""

    action: Literal["advance"]
    organization: str = Field(min_length=1, max_length=200)
    quote_event_id: str = Field(min_length=1, max_length=64)
    next_step: Literal["sample", "trial_order", "contract"] = Field(
        description="sample 索样 / trial_order 试单 / contract 进入合同讨论")


class ReplyAction(FeedbackBase):
    """回复，不计确认也不计推进。role 为 operator 且带 recipient 时是运营发给买家的外联（计为已联系）。"""

    action: Literal["reply"]
    recipient: str | None = Field(default=None, max_length=200,
                                  description="运营外联的收件方，须是该任务的付款方 / 博主身份写法之一")
    organization: str | None = Field(default=None, max_length=200,
                                     description="买家方回复的组织，须是该任务的付款方 / 博主身份写法之一")


class RejectAction(FeedbackBase):
    """买家拒绝。关闭任务。"""

    action: Literal["reject"]
    organization: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=500)


class ExpireAction(FeedbackBase):
    """超时。须在任务期限之后记录；关闭任务。"""

    action: Literal["expire"]
    reason: str | None = Field(default=None, max_length=500)


class WithdrawAction(FeedbackBase):
    """运营淘汰。关闭任务。"""

    action: Literal["withdraw"]
    reason: str = Field(min_length=1, max_length=500)


class DemoAction(FeedbackBase):
    """留存 Demo 文本。服务端保存到受控目录后登记 demo 事件，内容经 demos/{event_id} 查看。"""

    action: Literal["demo"]
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=200000)


OpportunityActionBody = Annotated[
    OpenTaskAction | BuyerConfirmationAction | QuoteAction | AdvanceAction | ReplyAction | RejectAction
    | ExpireAction | WithdrawAction | DemoAction,
    Field(discriminator="action"),
]


class ManageActionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_id: str
    action: str
    task_id: int | None
    event_id: str | None
    operator: str
    reason: str | None
    recorded_at: str
    replayed: bool = Field(description="true 表示这次请求是幂等重放，没有再次执行")


class ManageDemoContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: int
    event_id: str
    title: str
    recorded_at: str
    openable: bool = Field(description="Demo 文件仍可打开且 sha256 与记录一致")
    problem: str | None
    content: str | None = Field(description="Demo 文本；按纯文本展示，不要当作 HTML")


# ---------------------------------------------------------------- 实现


@dataclass
class _Snapshot:
    """一次读取的全部事实：W4 枚举出的商机、运行条目、验证任务与事件、动作登记。"""

    as_of: str
    rows: list[dict]
    excluded_other_path_type: int = 0
    discovered_leads: set = field(default_factory=set)  # W4 枚举出的全部 (data_class, lead_key)，未按路径筛选
    runs: dict = field(default_factory=dict)
    tasks: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)
    derived: dict = field(default_factory=dict)
    demos: dict = field(default_factory=dict)
    log: dict = field(default_factory=dict)
    merge_groups: list = field(default_factory=list)
    # 归并前的商机引用 → 认领它的规范商机引用（D1）；被两个现行商机同时认领的旧引用不在其中
    aliases: dict = field(default_factory=dict)
    # 确认被标段覆盖且没有操作痕迹、不计入统计的整份公告条目（G2 LOT · D3）；只在旧链接定位时使用
    not_counted: list = field(default_factory=list)


class _Replay(Exception):
    """事务内发现同键记录已存在（并发或先到的请求已提交）：交回重放路径，不执行。"""

    def __init__(self, row: dict) -> None:
        super().__init__("replay")
        self.row = row


def _primary(row: dict) -> dict:
    return next(d for d in row["discoveries"]
                if d["run_id"] == row["primary_run_id"] and d["item_key"] == row["primary_item_key"])


def _safe_url(value) -> str | None:
    try:
        parts = urlsplit(str(value or ""))
    except ValueError:
        return None
    return str(value) if parts.scheme in ("http", "https") and parts.netloc else None


def _scalar(value):
    """收益假设的取值：数值与字符串原样，其余（区间、对象）序列化为文本。"""

    if value is None:
        return None
    if isinstance(value, bool):
        return str(value)
    return value if isinstance(value, (int, float, str)) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _why(*pairs) -> tuple[str | None, str | None]:
    """按顺序取第一条成立的原因。"""

    for hit, code_reason in pairs:
        if hit:
            return code_reason
    return None, None


class OpportunityCenter:
    """一个管理工作台的商机中心：读模型、详情投影与动作写入。"""

    ID_PREFIX = opportunity_identity.WORKBENCH_OPPORTUNITY_PREFIX  # 稳定引用的推导见 pigsy_scout.opportunity_identity
    WINDOW_DAYS = 3650
    OBSERVATION_HOURS = 336
    DEFAULT_QUOTE_HOURS = 72
    DEMO_FILENAME = "demo.txt"
    ACTIONS_SQL = (
        "CREATE TABLE IF NOT EXISTS admin_opportunity_actions ("
        "scope TEXT NOT NULL, idem_key TEXT NOT NULL, digest TEXT NOT NULL,"
        "opportunity_id TEXT NOT NULL, action_id TEXT NOT NULL, action TEXT NOT NULL,"
        "task_id INTEGER, event_id TEXT, operator TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',"
        "recorded_at TEXT NOT NULL, result_json TEXT NOT NULL,"
        "PRIMARY KEY (scope, idem_key))"
    )

    def __init__(self, wb, *, project_dir: Path | None = None):
        self.wb = wb
        root = Path(project_dir) if project_dir is not None else wb.project_dir
        self.fs = webfollow.FollowStore(wb.db_path, project_dir=root, workbench=wb,
                                        assessment_store=webassess.AssessmentStore(wb.db_path))
        self.assessments = self.fs.assessment_store
        # 枚举判「整份公告条目有没有操作痕迹」时问本中心（G2 LOT · D3）：动作、核查记录、资料、项目关联只有这里看得到
        self.fs.operator_traces_view = self.operator_traces
        self.handover_view = None  # M7 项目管理注入：商机行 → 项目定位块（见 ManageHandover）
        # I4 内部核查记录注入：entity_id → 记录列表（最新在前）；由组合根提供，不改变 version 口径
        self.notes_view = None
        self.demand_view = None
        # I4 复验：可信业务资料注入：(scope, subject) → 资料或 None；组合根提供，缺失时按原字段展示
        self.materials_view = None
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(self.ACTIONS_SQL)
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.wb.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    @classmethod
    def opportunity_id(cls, data_class: str, lead_key: str) -> str:
        return opportunity_identity.workbench_opportunity_id(data_class, lead_key, prefix=cls.ID_PREFIX)

    @staticmethod
    def _scope(opportunity_id: str) -> str:
        return f"{admin.ADMIN_PREFIX}/opportunities/{opportunity_id}/actions"

    # ------------------------------------------------------------ 读取：枚举与事实

    def _snapshot(self, as_of: str) -> _Snapshot:
        snap = _Snapshot(as_of=as_of, rows=[], merge_groups=self.fs.list_merge_groups())
        for data_class in webfollow.DATA_CLASSES:
            overview = self.fs.overview_metrics(data_class=data_class, as_of=as_of, window_days=self.WINDOW_DAYS)
            snap.rows.extend({**row, "data_class": data_class} for row in overview["drilldown"]["discovered"])
            snap.not_counted.extend({**row, "data_class": data_class} for row in overview["whole_notice_not_counted"])
        snap.discovered_leads = {(row["data_class"], row["lead_key"]) for row in snap.rows}
        path_types = {scout["scout_id"]: scout["path_type"] for scout in self.wb.list_scouts()}
        kept = [row for row in snap.rows if path_types.get(_primary(row)["scout_id"]) in PATH_ORDER]
        snap.excluded_other_path_type = len(snap.rows) - len(kept)
        snap.rows = kept
        snap.aliases = self._aliases(snap)

        wanted = {tid for row in snap.rows for tid in self._task_ids(row)}
        with contextlib.closing(self._connect()) as conn:
            tasks_by_id = {task["task_id"]: task for task in validation.list_tasks(conn, status="all")}
            snap.tasks = {tid: self.fs._enrich_task(tasks_by_id[tid]) for tid in wanted if tid in tasks_by_id}
            for tid in snap.tasks:
                snap.events[tid] = [dict(event, _task_id=tid) for event in validation.task_events(conn, tid)]
            snap.log = self._log_map(conn, snap.aliases)
        for tid in snap.tasks:
            if any(event["type"] == "demo" for event in snap.events[tid]):
                snap.demos[tid] = self.fs.get_task_detail(tid)["demos"]
        return snap

    def _aliases(self, snap: _Snapshot) -> dict[str, str]:
        """身份改写之前的商机引用 → 现行商机引用（D1 归并、G2 KEY · D8 平台名写法）。只解析，不改写任何既有记录。

        旧引用只从这条商机自己的发现还原：每项发现在不加归并组、不统一平台名写法时的线索键。不看整个归并组——
        组里别的成员未必在同一轮次、标段上有过商机，按整组枚举会凭空造出从未存在的旧引用。
        仍是某个现行商机引用的旧键不算旧引用：精确命中优先，不重定向。

        D2 对照枚举给出的运营候选原键，同时保留 D8 统一前的实际引用。
        平台名写法只认精确的旧键（D8）：只看运营输入条目自己的发现，旧键须与现行线索键只差平台名一段的大小写，
        博主与候选两段逐字相同。不按大小写去解析任意博主键，路径 B 转入的需求不在其内。
        """

        current_of = {self.opportunity_id(row["data_class"], row["lead_key"]): row for row in snap.rows}
        earlier = {}
        for current, row in current_of.items():
            merged = opportunity_identity.has_merged_position(row["lead_key"], snap.merge_groups)
            if not merged and not (
                opportunity_identity.is_creator_lead_key(row["lead_key"])
                and any(d["connector"] == cfg_mod.OPERATOR_CONNECTOR for d in row["discoveries"])
            ):
                continue
            keys = set(row.get("creator_aliases", ()))
            for discovery in row["discoveries"]:
                if not merged and discovery["connector"] != cfg_mod.OPERATOR_CONNECTOR:
                    continue
                run = self._run(snap, discovery["run_id"])
                key = webfollow.pre_merge_lead_key(run, self._item_of(run, discovery))
                if key is not None and (merged or opportunity_identity.is_platform_spelling_of(key, row["lead_key"])
                                        or opportunity_identity.unified_platform_lead_key(key) in keys):
                    keys.add(key)
            olds = {self.opportunity_id(row["data_class"], key)
                    for key in keys if key is not None and key != row["lead_key"]}
            olds -= current_of.keys()
            if olds:
                earlier[current] = sorted(olds)
        return opportunity_identity.alias_index(earlier)

    def _family(self, snap: _Snapshot, current: str) -> list[str]:
        """规范商机引用在前，认领到它的归并前引用在后（字典序）。"""

        return [current, *sorted(old for old, owner in snap.aliases.items() if owner == current)]

    @staticmethod
    def _task_ids(row: dict) -> list[int]:
        """W4 枚举时已按首页指标的同一条规则把验证任务绑到线索上，这里直接沿用。"""

        return list(row.get("task_ids") or [])

    def _log_map(self, conn, aliases: dict[str, str]) -> dict:
        """动作登记按所属商机归组：挂在归并前引用上的登记归到认领它的规范商机。"""

        out: dict = {}
        for entry in conn.execute("SELECT * FROM admin_opportunity_actions ORDER BY rowid"):
            owner = aliases.get(entry["opportunity_id"], entry["opportunity_id"])
            out.setdefault(owner, []).append(dict(entry))
        return out

    def _bound_task_ids(self, conn, row: dict, merge_groups: list, known_leads: set) -> list[int]:
        """事务内重新绑定该商机的验证任务，规则与 W4 首页指标相同：任务关联的 lead_key 在前、
        任务范围键对应的线索键在后，在全部发现线索（含未纳入商机中心的其他路径）里取第一条命中的；
        命中本商机才算绑定。"""

        if not _has_table(conn, "validation_tasks"):
            return []
        bound = []
        for task in validation.list_tasks(conn, status="all"):
            if task["data_class"] != row["data_class"]:
                continue
            link = conn.execute("SELECT lead_key FROM webfollow_task_links WHERE task_id = ?",
                                (task["task_id"],)).fetchone()
            keys = webfollow._lead_keys_for_task(task, merge_groups)
            link_lead = link["lead_key"] if link is not None else None
            if link_lead and link_lead not in keys:
                keys.insert(0, link_lead)
            keys = [row["lead_key"] if k in row.get("creator_aliases", ()) else k for k in keys]
            if next((key for key in keys if key in known_leads), None) == row["lead_key"]:
                bound.append(task["task_id"])
        return bound

    def _derived(self, snap: _Snapshot, task_id: int) -> dict:
        if task_id not in snap.derived:
            snap.derived[task_id] = validation.derive(snap.tasks[task_id], snap.events.get(task_id, []),
                                                      reference_at=snap.as_of)
        return snap.derived[task_id]

    def _run(self, snap: _Snapshot, run_id: str) -> dict | None:
        if run_id not in snap.runs:
            try:
                snap.runs[run_id] = self.wb.get_run(run_id)
            except WorkbenchError:
                snap.runs[run_id] = None
        return snap.runs[run_id]

    @staticmethod
    def _item_of(run: dict | None, discovery: dict) -> dict | None:
        if run is None:
            return None
        return next((it for it in run.get("items") or [] if it["item_key"] == discovery["item_key"]), None)

    @staticmethod
    def _counts_notices(discovery: dict) -> bool:
        """这次发现是否按公告记录计证据。运营输入线数的是输入里的信号，转入验证的路径 B 需求数的是
        命中视频，都不是池里的公告记录，不在此列。"""

        return (discovery["connector"] != cfg_mod.OPERATOR_CONNECTOR
                and discovery.get("final_outcome") != "forwarded_demand")

    @classmethod
    def _frozen_keys(cls, run: dict | None, discovery: dict) -> list[tuple]:
        """这次发现冻结的公告记录身份 (ocid, release_id)。只读运行记录，不读池库；筛选条件与
        workbench.get_run_evidence 取当批证据的相同，两者读出的须是同一批。"""

        run_item = cls._item_of(run, discovery)
        if run_item is None:
            return []
        releases = set(run_item.get("release_ids") or [])
        return list(dict.fromkeys(
            (ev.get("ocid"), ev.get("release_id")) for ev in run.get("evidence_keys") or []
            if ev.get("ocid") == run_item["ocid"] and (not releases or ev.get("release_id") in releases)))

    def _evidence_count(self, snap: _Snapshot, row: dict, primary: dict, item: dict | None) -> int:
        """商机的证据数，与详情 evidence.items 的条数相同。

        采购线的证据单位是一条公告记录（OCID 下的一个 release）：取这条商机全部发现记录冻结的证据，按
        (ocid, release_id) 去重。同一公告被多个来源登记、同一输入重跑，冻结的是同一条记录，不重复计；
        更正公告是新 release，才是新证据。其余线路沿用首次入池那次运行的条目计数。
        """

        if row.get("creator_aliases"):
            return len(self._evidence(snap, row)["items"])
        if not self._counts_notices(primary):
            return int((item or {}).get("evidence_count") or 0)
        keys: set[tuple] = set()
        for discovery in row["discoveries"]:
            keys.update(self._frozen_keys(self._run(snap, discovery["run_id"]), discovery))
        return len(keys)

    def _earlier_refs(self, row: dict) -> list[str]:
        """这条商机自己的发现在不加归并组时用过的商机引用（与现行引用相同的除外）。读不到运行条目的发现跳过。"""

        keys = set()
        for discovery in row["discoveries"]:
            try:
                run = self.wb.get_run(discovery["run_id"])
            except WorkbenchError:
                continue
            key = webfollow.pre_merge_lead_key(run, self._item_of(run, discovery))
            if key is not None and key != row["lead_key"]:
                keys.add(key)
        return sorted(self.opportunity_id(row["data_class"], key) for key in keys)

    def operator_traces(self, row: dict) -> bool | None:
        """这条商机在验证表之外有没有运营留下的操作痕迹（注入给枚举的视图，G2 LOT · D3）。

        任务与事件由枚举自己看；这里看动作登记、内部核查记录、可信资料、项目交接与收益评估，按读取时刻判，
        归并前引用下的记录也算。返回 True 有，False 确认没有，None 无法确认：无法确认时枚举不把它从统计里排除。
        判据在 pigsy_scout.opportunity_traces，与旧首页、W4.2 概览共用（G2 WIRE）：组合根注入的视图照旧算数；
        没注入的（复算、测试直接构造本中心）读同一张库的业务表，还没建的可选业务表算没有这一类痕迹，
        任一处读不到返回 None；只注入了一部分的看不全，也返回 None。
        """

        from pigsy_scout import opportunity_traces

        refs = [self.opportunity_id(row["data_class"], row["lead_key"]), *self._earlier_refs(row)]
        injected = (self.notes_view, self.materials_view, self.handover_view)
        missing = sum(view is None for view in injected)
        if 0 < missing < len(injected):
            return None
        views = None if missing else opportunity_traces.TraceViews(*injected)
        return opportunity_traces.operator_traces(self.wb.db_path, row, refs=refs, views=views)

    def _not_counted_row(self, snap: _Snapshot, opportunity_id: str) -> dict | None:
        """不计入统计的整份公告条目里，这个引用所指的那一条；不是它、或无法唯一确定时返回 None。

        精确引用在前。归并前的引用只认这条整包自己的发现在不加归并组时的线索键；
        两条同时认领同一个旧引用时不解析。
        """

        for row in snap.not_counted:
            if self.opportunity_id(row["data_class"], row["lead_key"]) == opportunity_id:
                return row
        owners = [row for row in snap.not_counted if opportunity_id in self._earlier_refs(row)]
        return owners[0] if len(owners) == 1 else None

    def _row(self, snap: _Snapshot, opportunity_id: str) -> dict:
        for row in snap.rows:
            if self.opportunity_id(row["data_class"], row["lead_key"]) == opportunity_id:
                return row
        # 归并前的引用（D1）：现行商机精确命中之后才按别名找，落到唯一认领它的规范商机
        current = snap.aliases.get(opportunity_id)
        if current is not None:
            return next(row for row in snap.rows
                        if self.opportunity_id(row["data_class"], row["lead_key"]) == current)
        # 不计入统计的整份公告条目（G2 LOT · D3）：旧链接、写核查与动作仍定位到它本身
        not_counted = self._not_counted_row(snap, opportunity_id)
        if not_counted is not None:
            return not_counted
        raise AdminError(404, "not_found", "商机不存在")

    @staticmethod
    def _path_type(discovery: dict) -> str:
        if discovery["connector"] == cfg_mod.OPERATOR_CONNECTOR or discovery.get("final_outcome") == "forwarded_demand":
            return "creator"
        return "procurement"

    @staticmethod
    def _screening_outcome(final_outcome: str | None) -> str | None:
        """运行条目的最终筛选结论 → 契约的三态。blocked 是授权门禁阻断，按淘汰计；
        forwarded_demand 是路径 B 已转入验证的单条需求，按通过计。"""

        return {"pass": "pass", "verify": "verify", "reject": "reject", "blocked": "reject",
                "forwarded_demand": "pass"}.get(final_outcome or "")

    def _tasks_of(self, snap: _Snapshot, row: dict) -> list[dict]:
        return [snap.tasks[tid] for tid in self._task_ids(row) if tid in snap.tasks]

    def _progress(self, snap: _Snapshot, row: dict, discovery: dict, tasks: list[dict], evidence_count: int):
        """两项核心指标的逐条复算，直接用 metrics._evaluate_lead，不另写口径。

        事件先按领域层的可见性规则（webfollow._derive_task_at，与状态、批次复盘同一条）过滤：发生时刻与
        记录时刻都不晚于读取时点（含边界）才纳入，晚录的事件到之后的时点才出现。任务状态、时间线与版本是
        实时读数，不在这里过滤。
        """

        quote_hours = tasks[0]["quote_deadline_hours"] if tasks else self.DEFAULT_QUOTE_HOURS
        lead = {
            "lead_key": row["lead_key"], "ocid": None, "round_id": "*", "lot_id": "*", "lot_verified": True,
            "ocids": [], "aliases": [], "candidate_ids": [], "tasks": tasks, "source": discovery["connector"],
            "config_version": discovery["version_tag"], "first_pooled_at": row["first_pooled_at"],
            "business_at": None, "evidence_count": evidence_count, "evidence_sha256": None,
        }
        events_by_task = {task["task_id"]: webfollow._derive_task_at(
            task, snap.events.get(task["task_id"], []), snap.as_of)[1] for task in tasks}
        detail = metrics._evaluate_lead(lead, events_by_task, metrics._parse(snap.as_of),
                                        self.OBSERVATION_HOURS, int(quote_hours))
        progress = {
            "matured": detail["matured"], "contacted": detail["contacted"], "confirmed": detail["confirmed"],
            "window_end": detail["window_end"], "quote_status": detail["quote"]["status"],
            "quote_bucket": detail["quote"].get("bucket"),
        }
        return progress, detail["reason"]

    def _screening(self, snap: _Snapshot, discovery: dict, item: dict | None) -> dict:
        outcome = self._screening_outcome(discovery.get("final_outcome"))
        if item is None:
            return {"outcome": outcome, "rule_id": None, "rule_version": None, "evaluated_at": None,
                    "reason_code": None, "reason": None}
        decision = (self._decisions(snap, discovery, item) or [{}])[0]
        run = self._run(snap, discovery["run_id"]) or {}
        return {
            "outcome": outcome,
            "rule_id": decision.get("rule_id"),
            "rule_version": decision.get("rule_version"),
            "evaluated_at": decision.get("evaluated_at") or run.get("evaluated_at"),
            "reason_code": item.get("reason_code"),
            "reason": admin.sanitize(item.get("reason")) or None,
        }

    def _validation(self, snap: _Snapshot, tasks: list[dict]) -> dict:
        if not tasks:
            return {"tasks": 0, "open": 0, "outcome": None, "state": "no_task", "state_label": "未建验证任务"}
        opened = [task for task in tasks if task["status"] == "open"]
        focus = opened[0] if opened else tasks[-1]
        state = self._derived(snap, focus["task_id"])["state"]
        return {"tasks": len(tasks), "open": len(opened), "outcome": focus["outcome"], "state": state,
                "state_label": validation.STATE_LABELS.get(state, state)}

    @staticmethod
    def _status(screening: dict, confirmed: bool, validation_view: dict) -> str:
        if confirmed:
            return "verified"
        if screening["outcome"] == "reject":
            return "rejected"
        if validation_view["tasks"] and not validation_view["open"] \
                and validation_view["outcome"] in CLOSED_OUTCOMES:
            return "rejected"
        if screening["outcome"] == "pass":
            return "passed"
        return "pending"

    @staticmethod
    def _summary(evidence_count: int, screening: dict, validation_view: dict, progress: dict) -> str:
        screen = real.SCREEN_LABELS[screening["outcome"]] if screening["outcome"] else "无筛选记录"
        if not validation_view["tasks"]:
            task = "无验证任务"
        elif validation_view["open"]:
            task = f"验证 {validation_view['open']} 项进行中"
        else:
            task = validation.OUTCOME_LABELS.get(validation_view["outcome"], validation_view["outcome"])
        period = "观察期已满" if progress["matured"] else "观察期未满"
        return f"证据 {evidence_count} 条 · 筛选 {screen} · {task} · {period}"

    def _batch_label(self, snap: _Snapshot, discovery: dict) -> str:
        run = self._run(snap, discovery["run_id"])
        when = f" · {run['created_at']}" if run else ""
        return f"{discovery['scout_name']} · {discovery['version_tag']}{when}"

    def _item(self, snap: _Snapshot, row: dict) -> dict:
        """列表项。_row 与 _metrics_reason 是给详情用的内部键，返回前会摘掉。"""

        discovery = _primary(row)
        item = self._item_of(self._run(snap, discovery["run_id"]), discovery)
        tasks = self._tasks_of(snap, row)
        screening = self._screening(snap, discovery, item)
        validation_view = self._validation(snap, tasks)
        evidence_count = self._evidence_count(snap, row, discovery, item)
        progress, metrics_reason = self._progress(snap, row, discovery, tasks, evidence_count)
        return {
            "id": self.opportunity_id(row["data_class"], row["lead_key"]),
            "material": self._material_for(row),
            "title": row["title"],
            "path_type": self._path_type(discovery),
            "status": self._status(screening, bool(row["effective"]), validation_view),
            "created_at": row["first_pooled_at"],
            "summary": self._summary(evidence_count, screening, validation_view, progress),
            "data_class": row["data_class"],
            "batch_id": discovery["run_id"],
            "batch_label": self._batch_label(snap, discovery),
            "source": discovery["connector"],
            "config_version": discovery["version_tag"],
            "scout_id": discovery["scout_id"],
            "scout_name": discovery["scout_name"],
            "item_key": discovery["item_key"],
            "buyer": None if row["buyer"] in (None, "", "—") else row["buyer"],
            "screening": screening,
            "validation": validation_view,
            "progress": progress,
            "evidence_count": evidence_count,
            "discovery_count": row["discovery_count"],
            "thumbnail": None,
            "_row": row,
            "_metrics_reason": metrics_reason,
        }

    def _material_for(self, row: dict) -> dict | None:
        """可信业务资料按业务键关联（I4 复验）；组合根未注入或未装载时为 None。"""

        if self.materials_view is None:
            return None
        return self.materials_view("workbench_opportunity", f'{row["data_class"]}/{row["lead_key"]}')

    # ------------------------------------------------------------ 读取：列表

    def list(self, *, as_of: str, q=None, path_type=None, status=None, today_only=False, active_only=False,
             batch_id=None, scout_id=None, data_class=None, source=None, config_version=None,
             group_by=None, group=None) -> dict:
        """全部命中项（未分页）、分组计数与批次列表；排序与分页由路由沿用 M3 的同一函数完成。"""

        if group is not None and group_by is None:
            raise AdminError(422, "invalid_parameter", "group 须与 group_by 同用")
        if batch_id is not None:
            try:
                self.wb.get_run(batch_id)
            except WorkbenchError:
                raise AdminError(422, "batch_unknown", "指定的批次（采集运行）不存在") from None
        scout_name = None
        if scout_id is not None:
            try:
                scout_name = self.wb.get_scout(scout_id)["name"]
            except WorkbenchError:
                raise AdminError(422, "scout_unknown", "指定的 Scout 不存在") from None
        snap = self._snapshot(as_of)
        now = datetime.fromisoformat(as_of.replace("Z", "+00:00"))

        def in_scope(item: dict) -> bool:
            row = item["_row"]
            if data_class is not None and item["data_class"] != data_class:
                return False
            if scout_id is not None and scout_id not in row["scout_ids"]:
                return False
            if source is not None and item["source"] != source:
                return False
            if config_version is not None and item["config_version"] != config_version:
                return False
            if q and q.strip():
                needle = q.strip().casefold()
                haystack = " ".join(str(item.get(key) or "") for key in ("title", "summary", "buyer")).casefold()
                if needle not in haystack:
                    return False
            if path_type is not None and item["path_type"] != path_type:
                return False
            if status is not None and item["status"] != status:
                return False
            if today_only and not demo.is_today(item["created_at"], now):
                return False
            return not (active_only and item["status"] == "rejected")

        pairs = [(row, self._item(snap, row)) for row in snap.rows]
        scope = [pair for pair in pairs if in_scope(pair[1])]
        hits = [pair for pair in scope if batch_id is None
                or any(d["run_id"] == batch_id for d in pair[0]["discoveries"])]

        batches: dict[str, dict] = {}
        for row, _ in scope:
            for discovery in row["discoveries"]:
                run = self._run(snap, discovery["run_id"]) or {}
                entry = batches.setdefault(discovery["run_id"], {
                    "batch_id": discovery["run_id"], "label": self._batch_label(snap, discovery),
                    "scout_id": discovery["scout_id"], "status": "ok", "leads": 0, "_at": run.get("created_at") or ""})
                entry["leads"] += 1
        batch_list = [{k: v for k, v in entry.items() if k != "_at"}
                      for entry in sorted(batches.values(), key=lambda e: e["_at"], reverse=True)]

        groups = None
        if group_by is not None:
            counts: dict[str, int] = {}
            scout_names: dict[str, str] = {}
            for pair in hits:
                for key, label in _group_keys(pair, group_by).items():
                    counts[key] = counts.get(key, 0) + 1
                    scout_names.setdefault(key, label)
            # status 与 path_type 固定列出全部取值（含 0 条）；data_class 按键、scout_id 按 Scout 名称排序
            sort_key = (lambda key: scout_names[key]) if group_by == "scout_id" else (lambda key: key)
            order = {"status": STATUS_ORDER, "path_type": PATH_ORDER}.get(group_by) or sorted(counts, key=sort_key)
            groups = [{"key": key, "label": scout_names[key] if group_by == "scout_id" else _group_label(group_by, key),
                       "total": counts.get(key, 0)} for key in order]
            if group is not None:
                hits = [pair for pair in hits if group in _group_keys(pair, group_by)]

        items = [item for _, item in hits]
        for item in items:
            item.pop("_row", None)
            item.pop("_metrics_reason", None)
        classes = {item["data_class"] for item in items} or {pair[1]["data_class"] for pair in pairs}
        return admin.sanitize_config_output({
            "items": items, "groups": groups, "group_by": group_by, "group": group, "batches": batch_list,
            "scout_id": scout_id, "scout_name": scout_name,
            "data_origin": "mixed" if len(classes) > 1 else next(iter(classes), "simulated"),
            "excluded_other_path_type": snap.excluded_other_path_type,
        })

    # ------------------------------------------------------------ 读取：详情

    def notice_matches(self, urls: set[str], snap=None) -> dict[str, dict]:
        """双向一对一。候选有冲突时全部保留，不能靠丢弃证据不足的一方制造唯一匹配。"""
        if not urls:
            return {}
        try:
            return self._verified_matches(urls, snap or self._snapshot(admin.read_time()))
        except (WorkbenchError, webfollow.FollowError, sqlite3.Error, OSError, ValueError, KeyError):
            # 关联是可选视图。证据链中断时不认领任何清单，原表仍然可读。
            return {}

    def _verified_matches(self, urls: set[str], snap: _Snapshot) -> dict[str, dict]:
        by_url = {}
        by_id = {}
        invalid = set()
        for row in snap.rows:
            if row["data_class"] != "operational" or self._path_type(_primary(row)) != "procurement":
                continue
            ref = self.opportunity_id(row["data_class"], row["lead_key"])
            for discovery in row["discoveries"]:
                run = self._run(snap, discovery["run_id"])
                item = self._item_of(run, discovery)
                if not item:
                    return {}
                if (url := item.get("notice_url")) not in urls:
                    continue
                by_url.setdefault(url, {})[ref] = row["title"]
                by_id.setdefault(ref, set()).add(url)
                if (run.get("data_class") not in ("real", "operational") or
                        not verified_notice(item, self.wb.get_run_evidence(
                            discovery["run_id"], item_key=discovery["item_key"]))):
                    invalid.add(url)
        result = {}
        for url, candidates in by_url.items():
            if url in invalid or len(candidates) != 1:
                continue
            ref, title = next(iter(candidates.items()))
            if len(by_id[ref]) == 1:
                result[url] = {"kind": "opportunity", "id": ref, "title": title, "reason": NOTICE_REASON}
        return result

    def detail(self, opportunity_id: str, *, as_of: str | None = None) -> dict:
        snap = self._snapshot(as_of or admin.read_time())
        row = self._row(snap, opportunity_id)
        item = self._item(snap, row)
        current = item["id"]  # 经归并前的引用进来时，这是它现在的规范商机引用
        discovery = _primary(row)
        run_item = self._item_of(self._run(snap, discovery["run_id"]), discovery)
        tasks = self._tasks_of(snap, row)
        evidence = self._evidence(snap, row)
        decisions = self._decision_block(snap, discovery, run_item)
        assessment = self._assessment_block(row)
        task_views = [self._task_view(snap, task) for task in tasks]
        item.pop("_row")
        metrics_reason = item.pop("_metrics_reason")
        missing = [{"field": name, "reason": block["reason"]}
                   for name, block in (("evidence", evidence), ("decisions", decisions), ("assessment", assessment))
                   if block["status"] == "missing"]
        if not tasks:
            missing.append({"field": "tasks", "reason": "no_task"})
        return admin.sanitize_config_output({
            **item,
            "related_records": (self.demand_view(current, snap) if self.demand_view
                                and item["data_class"] == "operational" and item["path_type"] == "procurement" else []),
            # M7：项目定位块由项目管理提供（组合根注入），商机中心不依赖它的实现
            "handover": self.handover_view(row) if self.handover_view else None,
            # I4：运营内部核查记录（只增不改，不计入 version）；组合根未注入时为空列表
            "notes": self._notes(snap, current),
            "version": self._version(snap, current, tasks),
            "metrics_reason": metrics_reason,
            "scouts": [{"scout_id": sid, "scout_name": row["scout_names"].get(sid, sid)}
                       for sid in sorted(row["scout_ids"])],
            "discoveries": [self._discovery_view(d) for d in row["discoveries"]],
            "evidence": evidence,
            "decisions": decisions,
            "assessment": assessment,
            "tasks": task_views,
            "timeline": self._timeline(snap, current, task_views),
            "actions": self._actions(snap, discovery, run_item, tasks),
            "missing": missing,
        })

    def _notes(self, snap: _Snapshot, current: str) -> list[dict]:
        """规范商机及其归并前引用上的核查记录，最新在前。记录本身不改写：entity_id 仍是记下时的商机引用。"""

        if self.notes_view is None:
            return []
        notes = [note for ref in self._family(snap, current) for note in self.notes_view(ref)]
        notes.sort(key=lambda note: note["recorded_at"], reverse=True)
        return notes

    def _version(self, snap: _Snapshot, opportunity_id: str, tasks: list[dict]) -> int:
        return (len(tasks) + sum(len(snap.events.get(task["task_id"], [])) for task in tasks)
                + len(snap.log.get(opportunity_id, [])))

    @staticmethod
    def _discovery_view(discovery: dict) -> dict:
        return {
            "scout_id": discovery["scout_id"], "scout_name": discovery["scout_name"],
            "version_id": discovery.get("version_id") or None, "version_tag": discovery.get("version_tag") or "",
            "batch_id": discovery["run_id"], "item_key": discovery.get("item_key"),
            "source_id": discovery.get("source_id") or "", "connector": discovery.get("connector") or "",
            "source_data_class": discovery.get("source_data_class") or "",
            "observed_at": discovery.get("observed_at"), "final_outcome": discovery.get("final_outcome"),
        }

    def _evidence(self, snap: _Snapshot, row: dict) -> dict:
        """商机的证据块，条数与列表的 evidence_count 相同。

        采购线取这条商机全部发现记录冻结的公告记录，按 (ocid, release_id) 去重，先发现的在前：每条带
        采到它的来源、release 与原文哈希，出自哪几次运行见 discoveries。同一条记录被多个来源采到时
        列出先发现的那一份。其余线路只取首次入池那次发现的证据。
        """

        primary = _primary(row)
        discoveries = row["discoveries"] if self._counts_notices(primary) else [primary]
        if row.get("creator_aliases"):
            discoveries = [d for d in row["discoveries"] if d["connector"] == cfg_mod.OPERATOR_CONNECTOR]
        items: list[dict] = []
        seen: set[tuple] = set()
        readable = False
        for discovery in discoveries:
            if self._item_of(self._run(snap, discovery["run_id"]), discovery) is None:
                continue
            readable = True
            creator_rows = discovery["connector"] == cfg_mod.OPERATOR_CONNECTOR
            try:
                frozen = self.wb.get_run_evidence(discovery["run_id"], item_key=discovery["item_key"])
            except (WorkbenchError, sqlite3.Error, OSError):
                return {"status": "missing", "reason": "evidence_unavailable", "items": []}
            for ev in frozen:
                key = (ev.get("ocid"), ev.get("release_id"))
                if creator_rows and row.get("creator_aliases") and ev.get("candidate_sha256"):
                    key = (ev["candidate_sha256"], ev.get("authorization_sha256"))
                    if key in seen:
                        continue
                if not creator_rows and key in seen:
                    continue  # 同一条公告记录已由更早的发现列出
                seen.add(key)
                shared = {
                    "source": ev.get("source") or discovery["connector"], "release_id": ev.get("release_id"),
                    "buyer_name": ev.get("buyer_name") or None, "notice_url": _safe_url(ev.get("notice_url")),
                    "verified": bool(ev.get("verified")), "verify_status": ev.get("verify_status"),
                }
                if creator_rows:
                    items.append({
                        **shared, "role": "authorization", "release_date": None, "observed_at": None, "title": None,
                        "lot_ids": [], "raw_sha256": None, "ocid": None, "candidate_id": ev.get("candidate_id"),
                        "evidence_ref": admin.sanitize(ev.get("evidence_ref")) or None,
                        "authorization_sha256": ev.get("authorization_sha256"),
                        "candidate_sha256": ev.get("candidate_sha256"),
                    })
                else:
                    items.append({
                        **shared, "role": ev.get("role"), "release_date": ev.get("release_date"),
                        "observed_at": ev.get("observed_at"), "title": admin.sanitize(ev.get("title")) or None,
                        "lot_ids": webfollow._lot_ids_from_raw(ev.get("raw_json")), "raw_sha256": ev.get("raw_sha256"),
                        "ocid": ev.get("ocid"), "candidate_id": None, "evidence_ref": None,
                        "authorization_sha256": None, "candidate_sha256": None,
                    })
        if not items:
            return {"status": "missing", "reason": "no_run_item" if not readable else "evidence_unavailable",
                    "items": []}
        return {"status": "ok", "reason": None, "items": items}

    DECISION_FIELDS = ("decision_id", "outcome", "rule_id", "rule_version", "config_version", "evaluated_at",
                       "recorded_at", "reason_code")

    def _decisions(self, snap: _Snapshot, discovery: dict, item: dict) -> list[dict] | None:
        """该需求的决定，最新在前。采购取池库 rule_decisions（标段未经证据核对的线索按 OCID 取，
        与 M3 详情同规则）；博主没有决定表，取运行条目里的授权门禁结论。"""

        run = self._run(snap, discovery["run_id"]) or {}
        if discovery["connector"] == cfg_mod.OPERATOR_CONNECTOR or not run.get("pool_db_path"):
            return [{
                "decision_id": None, "outcome": item.get("final_outcome"), "rule_id": creator_mod.RULE_ID,
                "rule_version": creator_mod.RULE_VERSION, "config_version": run.get("version_tag"),
                "evaluated_at": run.get("evaluated_at"), "recorded_at": None,
                "reason_code": item.get("reason_code"), "reason": admin.sanitize(item.get("reason")) or None,
                "source": "run_item",
            }]
        pool = Path(run["pool_db_path"])
        if not pool.is_file():
            return None
        try:
            with contextlib.closing(sqlite3.connect(f"{pool.as_uri()}?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                if not _has_table(conn, "rule_decisions"):
                    return None
                unverified_lot = (item.get("lot_id") or "*") == "*"
                rows = [dict(r) for r in conn.execute(
                    "SELECT decision_id, round_id, lot_id, outcome, rule_id, rule_version, config_version, "
                    "evaluated_at, recorded_at, reason_code, reason FROM rule_decisions "
                    "WHERE source = ? AND ocid = ? ORDER BY decision_id DESC", (run["connector"], item.get("ocid")))]
        except sqlite3.Error:
            return None
        own = [r for r in rows if unverified_lot
               or (r["round_id"], r["lot_id"]) == (item.get("round_id"), item.get("lot_id"))]
        return [{**{k: r[k] for k in self.DECISION_FIELDS}, "reason": admin.sanitize(r["reason"]),
                 "source": "rule_decisions"} for r in own]

    def _decision_block(self, snap: _Snapshot, discovery: dict, run_item: dict | None) -> dict:
        if run_item is None:
            return {"status": "missing", "reason": "no_run_item", "items": []}
        decisions = self._decisions(snap, discovery, run_item)
        if not decisions:
            return {"status": "missing", "reason": "no_decision_record", "items": []}
        return {"status": "ok", "reason": None, "items": decisions}

    def _assessment_block(self, row: dict) -> dict:
        records = self.assessments.list_assessments(opportunity_key=row["opportunity_key"],
                                                    data_class=row["data_class"])
        if not records:
            return {"status": "missing", "reason": "no_assessment", "baseline": None, "scenarios": []}
        views = [self._assessment_view(record) for record in records]
        baselines = [view for view in views if view["scenario_kind"] == "baseline"]
        return {"status": "ok", "reason": None, "baseline": baselines[0] if baselines else None,
                "scenarios": [view for view in views if view["scenario_kind"] != "baseline"]}

    @staticmethod
    def _assessment_view(record: dict) -> dict:
        result = record["result"]
        numbers = webassess._metric_snapshot(record)
        gate = result.get("gate") or {}
        return {
            "assessment_id": record["assessment_id"], "scenario_kind": record["scenario_kind"],
            "scenario_name": record["scenario_name"], "model_id": record["model_id"],
            "model_version": record["model_version"], "currency": record["currency"], "period": record["period"],
            "evaluated_at": record["evaluated_at"], "created_at": record["created_at"],
            "conclusion": record["conclusion"], "conclusion_label": record["conclusion_label"],
            "coarse_pass": bool(result.get("coarse_pass")), "integrity_ok": bool(record["integrity_ok"]),
            "gate": {"status": gate.get("status"), "reason_code": gate.get("reason_code"),
                     "reason": admin.sanitize(gate.get("reason")) or None},
            "metrics": {
                "modelled": bool(numbers["modelled"]), "net_low": numbers["net_low"], "net_mid": numbers["net_mid"],
                "net_high": numbers["net_high"], "peak_cash": numbers["peak_cash"], "roi": numbers["roi"],
                "labor_hours": numbers["labor_hours"], "confidence": result.get("confidence"),
                "confidence_label": result.get("confidence_label"),
            },
            "missing_items": [{"key": m.get("key"), "label": m.get("label"),
                               "next_action": admin.sanitize(m.get("next_action")) or None}
                              for m in result.get("missing_items") or []],
            "inputs": [{"key": r.get("key"), "label": r.get("label"), "value": _scalar(r.get("value")),
                        "missing": bool(r.get("missing")), "required": bool(r.get("required")),
                        "basis": r.get("basis"), "basis_label": r.get("basis_label"),
                        "source": admin.sanitize(r.get("source")) or None}
                       for r in result.get("input_rows") or []],
            "next_step": admin.sanitize(result.get("next_step")) or None,
        }

    def _task_view(self, snap: _Snapshot, task: dict) -> dict:
        derived = self._derived(snap, task["task_id"])
        link = task.get("link") or {}
        return {
            "task_id": task["task_id"], "kind": task["kind"],
            "kind_label": validation.KIND_LABELS.get(task["kind"], task["kind"]),
            "status": task["status"], "outcome": task["outcome"],
            "outcome_label": validation.OUTCOME_LABELS.get(task["outcome"], task["outcome"]),
            "state": derived["state"], "state_label": derived["state_label"],
            "opened_at": task["opened_at"], "closed_at": task["closed_at"], "due_at": task["due_at"],
            "overdue": derived["overdue"], "quote_deadline_hours": task["quote_deadline_hours"],
            "quote_deadline_at": derived["quote_deadline_at"], "owner": task["owner"],
            "question": admin.sanitize(task["question"]), "payers": task.get("payer_keys_list") or [],
            "scout_id": link.get("scout_id"), "version_tag": link.get("version_tag"),
            "source_data_class": task.get("source_data_class") or task["data_class"],
        }

    @staticmethod
    def _event_summary(event: dict, derived: dict) -> str:
        kind = event["type"]
        if kind == "buyer_confirmation":
            return f"{event['organization']} 确认 {event['spec']} × {event['quantity']:g}"
        if kind == "quote":
            parts = [f"{event['supplier']} · {event['spec']}"]
            if "quantity" in event:
                parts.append(f"数量 {event['quantity']:g}")
            elif "quantity_low" in event:
                parts.append(f"数量 {event['quantity_low']:g}–{event['quantity_high']:g}")
            if "unit_price" in event:
                parts.append(f"单价 {event['unit_price']:g} {event.get('currency') or ''}".rstrip())
            for key, label in (("delivery_terms", "交付"), ("moq", "起订量"), ("valid_until", "有效期至")):
                if key in event:
                    parts.append(f"{label} {event[key]}")
            quote = next((q for q in derived["quotes"] if q["event_id"] == event["event_id"]), None)
            if quote is not None:
                parts.append("有效报价" if quote["valid"] else "无效报价：" + "；".join(quote["gaps"]))
            return " · ".join(parts)
        if kind == "advance":
            step = validation.ACTION_LABELS.get(event["action"], event["action"])
            return f"{event['organization']} {step}，引用报价 {event['quote_event_id']}"
        if kind == "reply":
            parts = [f"{validation.ROLE_LABELS.get(event['role'], event['role'])}回复"]
            if event.get("recipient"):
                parts.append(f"发给 {event['recipient']}")
            if event.get("organization"):
                parts.append(f"（{event['organization']}）")
            return "".join(parts)
        if kind == "reject":
            return f"{event['organization']} 拒绝：{event['reason']}"
        if kind == "expire":
            return "超时" + (f"：{event['reason']}" if event.get("reason") else "")
        if kind == "withdraw":
            return f"运营淘汰：{event['reason']}"
        return f"Demo：{event['title']}"

    BLANK_ENTRY = {"event_type": None, "event_type_label": None, "action_id": None, "role": None, "role_label": None,
                   "organization": None, "evidence_ref": None, "note": None, "summary": None, "demo": None}

    def _timeline(self, snap: _Snapshot, opportunity_id: str, task_views: list[dict]) -> list[dict]:
        log = snap.log.get(opportunity_id, [])
        event_actions = {entry["event_id"]: entry["action_id"] for entry in log if entry["event_id"]}
        open_actions = {entry["task_id"]: entry["action_id"] for entry in log if entry["action"] == "open_task"}
        entries = []
        for view in task_views:
            entries.append({
                "at": view["opened_at"], "recorded_at": view["opened_at"], "kind": "task_opened",
                "task_id": view["task_id"], "event_id": None, "action": "open_task",
                "action_id": open_actions.get(view["task_id"]), "by": view["owner"], "reason": view["question"],
                "summary": f"#{view['task_id']} {view['kind_label']}任务：{view['question']}", **self.BLANK_ENTRY})
            derived = self._derived(snap, view["task_id"])
            demos = {d["event_id"]: d for d in snap.demos.get(view["task_id"], [])}
            for event in snap.events.get(view["task_id"], []):
                demo_ref = None
                if event["type"] == "demo":
                    found = demos.get(event["event_id"]) or {}
                    demo_ref = {"title": found.get("title", ""), "openable": bool(found.get("openable")),
                                "problem": admin.sanitize(found.get("problem")) or None}
                entries.append({
                    "at": event["at"], "recorded_at": event["_recorded_at"], "kind": "event",
                    "task_id": view["task_id"], "event_id": event["event_id"], "event_type": event["type"],
                    "event_type_label": validation.TYPE_LABELS.get(event["type"], event["type"]),
                    "action": event["type"], "action_id": event_actions.get(event["event_id"]),
                    "role": event["role"], "role_label": validation.ROLE_LABELS.get(event["role"], event["role"]),
                    "by": event["by"], "organization": event.get("organization"),
                    "evidence_ref": event["evidence_ref"], "reason": event.get("reason"), "note": event.get("note"),
                    "summary": self._event_summary(event, derived), "demo": demo_ref})
        for entry in log:
            entries.append({
                "at": entry["recorded_at"], "recorded_at": entry["recorded_at"], "kind": "action",
                "task_id": entry["task_id"], "event_id": entry["event_id"], "action": entry["action"],
                "action_id": entry["action_id"], "by": entry["operator"], "reason": entry["reason"] or None,
                **self.BLANK_ENTRY})
        rank = {"task_opened": 0, "event": 1, "action": 2}  # 同一时刻：先业务事实（建任务、事件），后登记记录
        entries.sort(key=lambda e: (e["at"], e["recorded_at"], rank[e["kind"]], e["task_id"] or 0))
        return entries

    def _actions(self, snap: _Snapshot, discovery: dict, run_item: dict | None, tasks: list[dict]) -> list[dict]:
        """详情的可执行动作：每个动作都列出，不允许的给出原因码与说明（提交同样会被拒绝）。"""

        actions = [self._open_task_action(discovery, run_item)]
        for task in tasks:
            task_id = task["task_id"]
            derived = self._derived(snap, task_id)
            is_open = task["status"] == "open"
            confirmed = derived["confirmation"] is not None
            due_reached = metrics._parse(snap.as_of) >= metrics._parse(task["due_at"])
            closed = ("task_closed", f"任务 #{task_id} 已关闭（{validation.OUTCOME_LABELS.get(task['outcome'], task['outcome'])}），"
                                     "只能补记回复")

            def add(name: str, allowed: bool, *pairs) -> None:
                code, reason = _why(*pairs)
                actions.append({"action": name, "label": ACTION_LABELS[name], "task_id": task_id, "task_kind": None,
                                "allowed": allowed, "reason_code": code, "reason": reason})

            add("buyer_confirmation", is_open and not confirmed, (not is_open, closed),
                (confirmed, ("already_confirmed", "已有买家确认事件，不能重复确认")))
            add("quote", is_open, (not is_open, closed))
            add("advance", is_open and confirmed, (not is_open, closed),
                (not confirmed, ("confirmation_missing", "尚无买家确认：不能记录买家推进")))
            add("reply", True)
            add("reject", is_open, (not is_open, closed))
            add("expire", is_open and due_reached, (not is_open, closed),
                (due_reached is False, ("not_due", f"尚未到期：期限 {task['due_at']}")))
            add("withdraw", is_open, (not is_open, closed))
            add("demo", is_open, (not is_open, closed))
        return actions

    def _open_task_action(self, discovery: dict, run_item: dict | None) -> dict:
        base = {"action": "open_task", "label": ACTION_LABELS["open_task"], "task_id": None, "task_kind": None}
        if run_item is None:
            return {**base, "allowed": False, "reason_code": "no_run_item",
                    "reason": "该商机不是由可查看的运行条目产生，请到原工作台打开验证任务"}
        try:
            prepared = self.fs.prepare_validation_from_run(discovery["run_id"], discovery["item_key"])
        except (webfollow.FollowError, WorkbenchError) as exc:
            return {**base, "allowed": False, "reason_code": "not_openable", "reason": admin.sanitize(exc)}
        canon = prepared["canon"]
        with contextlib.closing(self._connect()) as conn:
            # 与提交同一判定：同一商机另一写法（平台名只差大小写）的任务同样算已有任务
            try:
                lookup = validation.dedup_scope_key(conn, canon["data_class"], canon["scope_key"], prepared["kind"])
            except validation.ValidationError as exc:
                return {**base, "allowed": False, "reason_code": "not_openable", "reason": admin.sanitize(exc)}
            rows = conn.execute(
                "SELECT task_id, status FROM validation_tasks WHERE data_class = ? AND scope_key = ? AND kind = ? "
                "ORDER BY task_id", (canon["data_class"], lookup, prepared["kind"])).fetchall() \
                if _has_table(conn, "validation_tasks") else []
        if rows and rows[0]["status"] == "open":
            return {**base, "allowed": False, "task_kind": prepared["kind"], "reason_code": "task_in_progress",
                    "reason": f"已有进行中的验证任务 #{rows[0]['task_id']}"}
        if rows:
            return {**base, "allowed": False, "task_kind": prepared["kind"], "reason_code": "task_already_closed",
                    "reason": f"该商机已有办结的验证任务 #{rows[0]['task_id']}"}
        return {**base, "allowed": True, "task_kind": prepared["kind"], "reason_code": None, "reason": None}

    # ------------------------------------------------------------ 写入：动作

    def submit(self, opportunity_id: str, body: dict, *, digest: str) -> dict:
        """校验并执行一个动作。归属与版本核对、业务写入与动作登记在同一事务内；同键重放返回原记录。

        经归并前的引用提交时（D1），请求落在它现在的规范商机上：新登记记在规范商机下，同键重放仍能查到
        归并前记在旧引用下的原记录。
        """

        key = body["idempotency_key"]
        prior = self._lookup(self._scope(opportunity_id), key)
        if prior is not None:
            return self._replay(prior, digest)
        snap = self._snapshot(admin.read_time())
        row = self._row(snap, opportunity_id)  # 不存在的商机 404，且不做任何准备
        canonical, earlier = self.references(snap, opportunity_id, row)
        refs = [*earlier, canonical] if opportunity_id in earlier else [canonical, *earlier]
        scopes = [self._scope(ref) for ref in refs]
        # 归并带来的其他引用下同键的既有登记：同一请求换引用重送时查到原记录，不再执行一遍
        prior = self._prefer([hit for ref in refs if ref != opportunity_id
                              and (hit := self._lookup(self._scope(ref), key)) is not None], digest)
        if prior is not None:
            return self._replay(prior, digest)
        scope = self._scope(canonical)
        plan = self._plan(snap, row, body, key, scope)
        recorded_at = webfollow.utc_now()
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                found = self._prefer([dict(hit) for s in scopes
                                      if (hit := conn.execute(
                                          "SELECT * FROM admin_opportunity_actions WHERE scope = ? AND idem_key = ?",
                                          (s, key)).fetchone()) is not None], digest)
                if found is not None:
                    raise _Replay(found)
                bound = self._bound_now(conn, row, snap)
                if plan["kind"] == "feedback":
                    self._check_binding(plan["task"], row["data_class"], bound)  # 快照之后绑定可能已变
                current = self._version_in(conn, row, snap, task_ids=bound)
                if current != body["expected_version"]:
                    raise AdminError(409, "version_conflict",
                                     f"商机已是版本 {current}（提交基于 {body['expected_version']}）："
                                     "请重新读取详情后再操作")
                result = self._perform(conn, plan, recorded_at)
                record = {"action_id": "act-" + uuid.uuid4().hex[:12], "action": body["action"],
                          "task_id": result["task_id"], "event_id": result.get("event_id"),
                          "operator": body["operator"], "reason": plan["reason"] or None, "recorded_at": recorded_at}
                conn.execute(
                    "INSERT INTO admin_opportunity_actions (scope, idem_key, digest, opportunity_id, action_id, "
                    "action, task_id, event_id, operator, reason, recorded_at, result_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (scope, key, digest, canonical, record["action_id"], record["action"], record["task_id"],
                     record["event_id"], record["operator"], record["reason"], recorded_at,
                     json.dumps(record, ensure_ascii=False, sort_keys=True)))
                conn.commit()
            except _Replay as replay:
                conn.rollback()
                return self._replay(replay.row, digest)
            except Exception:
                conn.rollback()
                self._discard_demo(plan)
                raise
        return admin.sanitize_config_output(
            {"action": {**record, "replayed": False}, "opportunity": self.detail(opportunity_id)})

    def _lookup(self, scope: str, key: str) -> dict | None:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM admin_opportunity_actions WHERE scope = ? AND idem_key = ?",
                               (scope, key)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _prefer(hits: list[dict], digest: str) -> dict | None:
        """同键的几条既有登记里取哪一条：先取与本次请求内容一致的那条（换引用后的重送），否则取最先
        查到的那条——重放路径按 digest 判定，内容不同就是 409。"""

        return next((hit for hit in hits if hit["digest"] == digest), hits[0] if hits else None)

    def references(self, snap: _Snapshot, opportunity_id: str, row: dict) -> tuple[str, list[str]]:
        """规范商机引用，以及这次请求要一并查重的归并前引用。

        请求经归并前的引用进来时只带它自己：两条旧商机各自用过的同名幂等键互不相干，各查各的。
        经规范引用进来时带全部归并前引用：归并前发出、归并后换到规范链接重送的请求仍能查到原记录。
        """

        canonical = self.opportunity_id(row["data_class"], row["lead_key"])
        if opportunity_id != canonical:
            return canonical, [opportunity_id]
        return canonical, self._family(snap, canonical)[1:]

    def _replay(self, prior: dict, digest: str) -> dict:
        if prior["digest"] != digest:
            raise AdminError(409, "idempotency_payload_mismatch",
                             f"Idempotency-Key {prior['idem_key']} 已绑定另一种请求内容：换新键提交")
        return admin.sanitize_config_output(
            {"action": {**json.loads(prior["result_json"]), "replayed": True},
             "opportunity": self.detail(prior["opportunity_id"])})

    def _bound_now(self, conn, row: dict, snap: _Snapshot) -> list[int]:
        """事务内按当前绑定重新求该商机的验证任务：快照之后任务链接或归并分组可能已变。"""

        known = {other["lead_key"] for other in snap.rows if other["data_class"] == row["data_class"]}
        return self._bound_task_ids(conn, row, snap.merge_groups, known)

    @staticmethod
    def _check_binding(task: dict | None, data_class: str, bound: list[int]) -> None:
        """反馈动作的目标任务必须绑定在本商机上且数据类一致；否则视同不存在，不做任何准备与写入。"""

        if task is None or task["data_class"] != data_class or task["task_id"] not in bound:
            raise AdminError(404, "not_found", "验证任务不存在，或不属于该商机")

    def _version_in(self, conn, row: dict, snap: _Snapshot, task_ids: list[int] | None = None) -> int:
        """事务内的当前版本，与详情同一算法（绑定的验证任务 + 事件 + 动作登记）。"""

        if task_ids is None:
            task_ids = self._bound_now(conn, row, snap)
        events = sum(len(validation.task_events(conn, task_id)) for task_id in task_ids)
        # 归并前记在旧引用下的登记也算在内（读取不改写它们），与详情的版本同一口径
        canonical = self.opportunity_id(row["data_class"], row["lead_key"])
        logged = sum(conn.execute("SELECT COUNT(*) FROM admin_opportunity_actions WHERE opportunity_id = ?",
                                  (ref,)).fetchone()[0] for ref in self._family(snap, canonical))
        return len(task_ids) + events + logged

    def _plan(self, snap: _Snapshot, row: dict, body: dict, key: str, scope: str) -> dict:
        """事务外的准备与业务预演：定位目标、按既有规则预演；不写库，也不写文件。"""

        if body["action"] == "open_task":
            discovery = _primary(row)
            try:
                prepared = self.fs.prepare_validation_from_run(discovery["run_id"], discovery["item_key"])
                args = self.fs._validation_open_args(
                    prepared, kind=body.get("task_kind"), quote_deadline_hours=None, opened_at=admin.read_time(),
                    due_at=body["due_at"], owner=body.get("owner"), question=body["question"])
            except (webfollow.FollowError, WorkbenchError) as exc:
                raise AdminError(422, "action_not_allowed", admin.sanitize(exc)) from None
            return {"kind": "open_task", "args": args, "reason": body.get("reason") or body["question"]}
        task = snap.tasks.get(body["task_id"])
        self._check_binding(task, row["data_class"], self._task_ids(row))  # 全库的任务在这里按归属收窄
        raw = {"event_id": self._event_id(scope, key), "data_class": task["data_class"], "type": body["action"],
               "at": body.get("at") or admin.read_time(), "by": body.get("by") or body["operator"],
               "role": body["role"], "evidence_ref": body["evidence_ref"]}
        for name in EVENT_FIELDS:
            if body.get(name) is not None:
                raw[name] = body[name]
        if body["action"] == "advance":
            raw["action"] = body["next_step"]
        if body.get("reason") is not None:
            raw["reason"] = body["reason"]
        plan = {"kind": "feedback", "task": task, "raw": raw, "reason": body.get("reason") or body["evidence_ref"]}
        if body["action"] == "demo":
            raw["title"] = body["title"]
            plan["demo"] = body["content"].encode("utf-8")
        return plan

    def _save_demo(self, plan: dict) -> str:
        """Demo 文本在写事务内、归属与版本核对之后才落盘；路径记入 plan，供提交失败时收尾。"""

        try:
            path = self.fs.save_demo_artifact(self.DEMO_FILENAME, plan["demo"], task_id=plan["task"]["task_id"])
        except webfollow.FollowError as exc:
            raise AdminError(422, "invalid_parameter", admin.sanitize(exc)) from None
        plan["demo_file"] = path
        return path

    @staticmethod
    def _demo_referenced(conn, path: str) -> bool:
        """是否已有验证事件引用这个文件路径（任何任务、任何数据类）。读不懂的 payload 按可能引用处理。"""

        if not _has_table(conn, "validation_events"):
            return False
        embedded = json.dumps(path, ensure_ascii=False)  # 事件 payload 里这个路径的写法（validation.payload_of）
        rows = conn.execute("SELECT payload FROM validation_events WHERE instr(payload, ?) > 0",
                            (embedded,)).fetchall()
        for row in rows:
            try:
                event = json.loads(row["payload"])
            except ValueError:
                return True
            if not isinstance(event, dict) or event.get("file") == path:
                return True
        return False

    def _discard_demo(self, plan: dict) -> None:
        """提交失败后的收尾：删掉本次事务里落盘、且没有任何事件引用的 Demo 文件。

        同一任务同一内容共用一个文件：既存事件引用着它时保留。查引用与删文件都在写锁内完成——并发的同类
        提交要么已经提交（它的事件引用着这个文件，于是不删），要么排在后面（进事务时文件已不在，会重新
        落盘），不会留下指向已删文件的事件。收尾自身出错时不删文件，也不改变原本的拒绝结果；最坏只是
        多一个未被引用的文件。
        """

        path = plan.get("demo_file")
        if path is None:
            return
        try:
            with contextlib.closing(self._connect()) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if not self._demo_referenced(conn, path):
                        Path(path).unlink(missing_ok=True)
                finally:
                    conn.rollback()
        except (sqlite3.Error, OSError):
            pass

    def _perform(self, conn, plan: dict, recorded_at: str) -> dict:
        """事务内的业务写入：全部复用既有业务层，加入当前事务，不自行提交。"""

        if plan["kind"] == "open_task":
            try:
                task, created = self.fs.open_validation_task_in_tx(conn, **plan["args"])
            except (webfollow.FollowError, validation.ValidationError) as exc:
                raise AdminError(422, "action_not_allowed", admin.sanitize(exc)) from None
            if not created:
                # 版本核对在同一事务内排在前面，能走到这里版本必已相等：这不是并发冲突，而是业务层按去重键
                # 原样返回了同分支的进行中任务（没有异常，也没有文案）。详情对同一状态标的就是不允许。
                raise AdminError(422, "action_not_allowed", f"已有进行中的验证任务 #{task['task_id']}")
            return {"task_id": task["task_id"]}
        if "demo" in plan:
            plan["raw"]["file"] = self._save_demo(plan)
        try:
            result = self.fs.record_validation_event_in_tx(conn, plan["task"]["task_id"], plan["raw"],
                                                           recorded_at=recorded_at)
        except (webfollow.FollowError, validation.ValidationError) as exc:
            raise AdminError(422, "action_not_allowed", admin.sanitize(exc)) from None
        return {"task_id": plan["task"]["task_id"], "event_id": result["event_id"]}

    @staticmethod
    def _event_id(scope: str, key: str) -> str:
        """事件 id 由幂等键确定：同一键重试得到同一 event_id，validation 的同 id 去重因此也成立。"""

        return "evt_" + hashlib.sha256(f"{scope}:{key}".encode("utf-8")).hexdigest()[:12]

    def demo_content(self, opportunity_id: str, event_id: str) -> dict:
        snap = self._snapshot(admin.read_time())
        row = self._row(snap, opportunity_id)
        for task_id in self._task_ids(row):
            if any(event["event_id"] == event_id and event["type"] == "demo"
                   for event in snap.events.get(task_id, [])):
                found = self.fs.get_demo_content(task_id, event_id)
                return {"task_id": task_id, "event_id": event_id, "title": admin.sanitize(found["title"]),
                        "recorded_at": found["recorded_at"], "openable": bool(found["openable"]),
                        "problem": admin.sanitize(found.get("problem")) or None, "content": found.get("content")}
        raise AdminError(404, "not_found", "Demo 事件不存在，或不属于该商机")

    # ------------------------------------------------------------ 供其他管理组件引用（M6 资源中心）

    def locate(self, opportunity_id: str, *, as_of: str | None = None) -> tuple[_Snapshot, dict]:
        """当前快照与该商机的行；商机不存在时 404，不做任何准备。

        归并前的引用（D1）同样定位到认领它的规范商机，行与 brief 都是规范商机这一条。

        不计入统计的整份公告条目（G2 LOT · D3）也定位得到，行与 brief 都是它自己：旧链接打开详情、
        写核查记录、提交动作都经这里，留下痕迹后它下一次读取就回到统计里。
        """

        snap = self._snapshot(as_of or admin.read_time())
        return snap, self._row(snap, opportunity_id)

    def brief(self, snap: _Snapshot, row: dict) -> dict:
        """商机的引用信息（id、标题、路径、数据类），供其他管理组件在关联时留存。"""

        item = self._item(snap, row)
        return {"opportunity_id": item["id"], "title": item["title"], "path_type": item["path_type"],
                "data_class": item["data_class"]}

    def quote_event_in(self, conn, row: dict, snap: _Snapshot, *, task_id: int, event_id: str) -> dict:
        """事务内按当前绑定解析该商机的一条报价事件（M6 资源中心关联已有报价用；只读，不写任何表）。

        校验顺序与反馈动作的归属复核相同：任务须绑定在本商机且数据类一致，事件须属于该任务（否则视同不存在，
        404）；事件类型须为报价（422 event_not_quote）；事件、任务与商机的数据类须一致（422 data_class_mismatch）。
        """

        bound = self._bound_now(conn, row, snap)
        task = validation.find_task(conn, task_id)
        self._check_binding(task, row["data_class"], bound)
        event_row = conn.execute("SELECT * FROM validation_events WHERE event_id = ?", (event_id,)).fetchone()
        if event_row is None or event_row["task_id"] != task_id:
            raise AdminError(404, "not_found", "报价事件不存在，或不属于该商机")
        if event_row["type"] != "quote":
            raise AdminError(422, "event_not_quote", "所选事件不是报价事件：只能关联 M5 登记的供应商报价")
        if event_row["data_class"] != task["data_class"] or task["data_class"] != row["data_class"]:
            raise AdminError(422, "data_class_mismatch", "报价事件、验证任务与商机的数据类别不一致：模拟与运营数据不得混用")
        return dict(event_row)


def _group_keys(pair: tuple[dict, dict], group_by: str) -> dict[str, str]:
    """一条命中项在各分组维度下属哪些组（键 → 标签）。"""

    row, item = pair
    if group_by == "scout_id":
        return {sid: row["scout_names"].get(sid, sid) for sid in row["scout_ids"]}
    if group_by == "data_class":
        return {item["data_class"]: webfollow.DATA_CLASS_LABELS[item["data_class"]]}
    if group_by == "path_type":
        return {item["path_type"]: PATH_LABELS[item["path_type"]]}
    return {item["status"]: STATUS_LABELS[item["status"]]}


def _group_label(group_by: str, key: str) -> str:
    if group_by == "scout_id":
        return key  # 没有命中项的 Scout 不会出现在分组里，这里的键就是 Scout id
    if group_by == "data_class":
        return webfollow.DATA_CLASS_LABELS[key]
    if group_by == "path_type":
        return PATH_LABELS[key]
    return STATUS_LABELS[key]
