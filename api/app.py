"""UI 2.0 只读 API 的应用定义（M2 / M3-A / M4-A / M5-A）。

契约接口、`/openapi.json`，以及同源提供 frontend/dist 的静态文件。
业务接口必须显式传 mode：demo 只读合成样例；real 只读启动时指定的冻结快照、批次库与运营库，
不接收请求指定的路径，不可用时给出原因，不退回样例。
M4 起可叠加显式 --admin-config 提供独立可写工作台的管理与调度 API（/api/v1/admin/*）：
写入校验 Host、同源、CSRF 与 JSON，未配置管理时一律 503 拒写并报能力。
M5 起同一管理前缀下提供商机中心（/api/v1/admin/opportunities）：列表、分组计数、详情与动作，
数据取自 M4 同一工作台；M3 的 /api/v1/opportunities 及详情保持只读、不变。
静态缺失、路径穿越与未知 API 路径一律返回 JSON 错误，不回退到 index.html。
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import datetime
from contextvars import ContextVar
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, Path as PathParam, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import (
    admin,
    analytics as an,
    demo,
    demand_center as dmd,
    opportunities as opp,
    projects as prj,
    real,
    settings as stg,
    suppliers as sup,
    verification_notes as vn,
    workbench_overview as wbo,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
DEFAULT_LEGACY_URL = "http://127.0.0.1:8800"
API_PREFIX = "/api/v1"

_request_id: ContextVar[str] = ContextVar("request_id", default="")

Mode = Literal["demo", "real"]
MODE_DOC = "数据模式：demo 为合成样例；real 为启动时指定的冻结快照与数据库（只读，不可用时返回 503）"


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorBody(BaseModel):
    error: ErrorDetail


class Health(BaseModel):
    status: Literal["ok"]
    version: Literal["v1"]
    legacy_url: str


class Source(BaseModel):
    name: str
    status: str


class Task(BaseModel):
    id: str
    title: str
    due_date: str
    status: str


class Funnel(BaseModel):
    entered: int
    passed: int
    pending: int
    rejected: int
    verified: int


# 演示与真实是两套响应；禁止多余字段，保证联合类型按 payload 唯一匹配，不会把真实字段静默丢掉
class OverviewData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active_scouts: int
    total_scouts: int
    active_count: int
    new_today: int
    pending_count: int
    sources: list[Source]
    tasks: list[Task]
    funnel: Funnel


class Meta(BaseModel):
    mode: Literal["demo", "real"]
    as_of: str


class Overview(BaseModel):
    data: OverviewData
    meta: Meta


class Opportunity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    path_type: str
    status: str
    created_at: str
    summary: str


class OpportunitiesData(BaseModel):
    items: list[Opportunity]
    total: int
    page: int
    page_size: int


class Opportunities(BaseModel):
    data: OpportunitiesData
    meta: Meta


class BatchState(BaseModel):
    """真实模式下每个批次的可读状态；不可用时 leads 与 cutoff 为空并给出原因码。"""

    batch_id: str
    label: str
    status: Literal["ok", "unavailable"]
    reason_code: str | None
    reason: str | None
    cutoff: str | None
    leads: int | None


class Screening(BaseModel):
    outcome: Literal["pass", "verify", "reject"] | None
    rule_id: str | None
    rule_version: str | None
    evaluated_at: str | None


class Validation(BaseModel):
    tasks: int
    open: int
    outcome: Literal["pending", "advanced", "rejected", "expired", "withdrawn"] | None


class Progress(BaseModel):
    matured: bool
    contacted: bool
    confirmed: bool
    window_end: str
    quote_status: str
    quote_bucket: str | None


class RealOpportunity(Opportunity):
    """真实线索。status 由筛选决定与买家确认事件得出，筛选通过不等于买家确认。"""

    batch_id: str
    batch_label: str
    source: str
    config_version: str
    buyer: str | None
    screening: Screening
    validation: Validation
    progress: Progress
    evidence_count: int


class EvidenceRef(BaseModel):
    release_id: str
    release_date: str
    observed_at: str
    config_version: str
    lot_ids: list[str]


class TaskRecord(BaseModel):
    task_id: int
    kind: str
    status: Literal["open", "closed"]
    outcome: str
    opened_at: str
    closed_at: str | None
    due_at: str
    quote_deadline_hours: int


class DecisionRecord(BaseModel):
    outcome: Literal["pass", "verify", "reject"]
    rule_id: str
    rule_version: str
    config_version: str
    evaluated_at: str
    recorded_at: str
    reason_code: str


class QuoteState(BaseModel):
    status: str
    bucket: str | None
    quote_deadline_at: str | None


class RealOpportunityDetail(RealOpportunity):
    cutoff: str
    evidence: list[EvidenceRef]
    tasks: list[TaskRecord]
    decisions: list[DecisionRecord]
    quote: QuoteState
    metrics_reason: str


class RealOpportunitiesData(OpportunitiesData):
    model_config = ConfigDict(extra="forbid")
    items: list[RealOpportunity]
    batches: list[BatchState]
    data_origin: Literal["operational"]


class RealOpportunities(BaseModel):
    data: RealOpportunitiesData
    meta: Meta


class RealOverviewData(OverviewData):
    model_config = ConfigDict(extra="forbid")
    active_scouts: int | None
    total_scouts: int | None
    scouts_state: Literal["ok", "unavailable"]
    scouts_reason_code: str | None
    batches: list[BatchState]
    leads: int
    data_origin: Literal["operational"]


class RealOverview(BaseModel):
    data: RealOverviewData
    meta: Meta


class Detail(BaseModel):
    data: Opportunity
    meta: Meta


class RealDetail(BaseModel):
    data: RealOpportunityDetail
    meta: Meta


class Frequency(BaseModel):
    timezone: str
    frequency: str
    interval_minutes: int | None
    daily_at: str | None


class RunFailure(BaseModel):
    failed_steps: int
    sources: list[str]


class LastRun(BaseModel):
    run_id: str
    status: str
    trigger_kind: str
    started_at: str
    finished_at: str | None
    requests: int
    failure: RunFailure


class ScoutVersion(BaseModel):
    version_id: str
    version_num: int
    version_tag: str | None


class Scout(BaseModel):
    """配置启用、最近一次运行与下次计划分列；没有记录时为 null 或 unknown。"""

    scout_id: str
    name: str
    path_type: str
    scout_status: str
    version: ScoutVersion | None
    config_enabled: bool | None
    next_run_at: str | None
    frequency: Frequency | None
    schedule_state: str | None
    last_run: LastRun | None
    last_run_status: str


class ScoutsData(BaseModel):
    state: Literal["ok"]
    reason_code: None
    total: int
    enabled: int
    items: list[Scout]


class Scouts(BaseModel):
    data: ScoutsData
    meta: Meta


class Metric(BaseModel):
    """比率在分母为 0 时为 null，state 为 no_data（暂无数据）。"""

    numerator: int
    denominator: int
    rate: float | None
    state: Literal["ok", "no_data"]


class QuoteMetric(Metric):
    buckets: dict[str, int]
    immature: int


class MetricBlock(BaseModel):
    leads: int
    matured: int
    immature: int
    contacted: int
    contacted_confirmed: int
    confirmed: int
    quote_confirmed: int
    quote_immature: int
    confirmation: Metric
    contacted_confirmation: Metric
    quote: QuoteMetric


class SourceGroup(MetricBlock):
    source: str


class VersionGroup(MetricBlock):
    config_version: str


class BatchMetrics(MetricBlock):
    batch_id: str
    label: str
    cutoff: str
    data_class: str
    data_origin: Literal["operational"]
    source_connector: str
    observation_hours: int
    quote_hours: int
    pooled_from: str
    pooled_to: str
    by_source: list[SourceGroup]
    by_config_version: list[VersionGroup]


class TotalMetrics(MetricBlock):
    batches: int
    cross_batch_merged: int
    attribution: str


class MetricsFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str | None
    source: str | None
    config_version: str | None


class MetricsBatchOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    label: str
    cutoff: str


class MetricsFilterOptions(BaseModel):
    """筛选前已加载运营批次的全部可选值。"""

    model_config = ConfigDict(extra="forbid")

    batches: list[MetricsBatchOption]
    sources: list[str]
    config_versions: list[str]


class ConversionStage(BaseModel):
    """冻结报告证据支持的单个转化阶段；成熟分母、未成熟、超期与仅报价分列。"""

    model_config = ConfigDict(extra="forbid")

    key: Literal["pooled", "buyer_confirmed", "valid_quote", "timely_advance"]
    label: str
    count: int
    denominator: int | None
    rate: float | None
    state: Literal["ok", "no_data"]
    matured: int
    immature: int
    late_advance: int | None
    only_quote: int | None
    no_quote: int | None
    note: str


class FrozenConversion(BaseModel):
    """冻结报告的四阶段转化情况：只展示证据支持的阶段，基于去重线索重算，不平均百分比。"""

    model_config = ConfigDict(extra="forbid")

    evidence_basis: str
    leads: int
    matured: int
    immature: int
    contacted: int
    contacted_confirmed: int
    confirmed: int
    quote_confirmed: int
    quote_matured: int
    quote_immature: int
    valid_quote: int = Field(description="报价时限已满的已确认需求中，时限内拿到有效报价的需求数（含按时推进、超期推进与仅报价）")
    timely_advance: int = Field(description="时限内同时满足有效报价与买家推进的需求数（同 quote.numerator）")
    late_advance: int
    only_quote: int
    no_quote: int
    multi_source_leads: int = Field(description="同批跨来源或跨批去重后由两个及以上来源共同印证的去重线索数")
    cross_batch_merged: int
    valid_quote_rate: Metric
    stages: list[ConversionStage]
    opportunity_ids: list[str] = Field(description="可回跳 /api/v1/opportunities/{id}?mode=real 的规范商机 id（最多 50 条）")
    opportunity_ids_total: int
    opportunity_ids_truncated: bool


class SourceQualityRow(SourceGroup):
    """按来源归属重算的来源质量明细，附可回跳的批次与规范商机标识。"""

    quote_matured: int
    valid_quote: int
    timely_advance: int
    late_advance: int
    only_quote: int
    no_quote: int
    multi_source_leads: int
    valid_quote_rate: Metric
    batch_ids: list[str]
    config_versions: list[str]
    opportunity_ids: list[str] = Field(description="归属该来源的规范商机 id（最多 20 条）")
    opportunity_ids_total: int
    opportunity_ids_truncated: bool


class MetricsData(BaseModel):
    data_origin: Literal["operational"]
    as_of: str
    batches: list[BatchMetrics]
    total: TotalMetrics
    by_source: list[SourceGroup]
    by_config_version: list[VersionGroup]
    unavailable: list[BatchState]
    applied_filters: MetricsFilters
    filter_options: MetricsFilterOptions
    attribution_rule: str
    conversion: FrozenConversion
    source_quality: list[SourceQualityRow]


class Metrics(BaseModel):
    data: MetricsData
    meta: Meta


# ---------------------------------------------------------------- M4-A 管理与调度（/api/v1/admin/*）

AdminPathType = Literal["procurement", "creator"]
AdminRunStatus = str


class AdminMeta(BaseModel):
    mode: Literal["admin"]
    as_of: str


class SchedulerState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    automatic: bool
    interval_seconds: int | None
    state: Literal["running", "disabled"]
    last_tick_at: str | None
    last_error: str | None


class Capability(BaseModel):
    """能力发现：未配置管理时 write_enabled=false，写端点全部 503。"""

    model_config = ConfigDict(extra="forbid")

    write_enabled: bool
    reason_code: str | None
    reason: str | None
    csrf_token: str | None
    replay_only: bool | None
    scheduler: SchedulerState
    scouts: int | None
    frozen_report: bool = Field(
        description="启动时是否配置了冻结报告来源（--real-config）。write_enabled=true 且 frozen_report=false 时，"
                    "首页的工作概览取管理工作台的实时统计（GET /api/v1/admin/overview）；配置了冻结报告则仍读冻结报告")


class CapabilityData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: Capability
    meta: AdminMeta


class ScoutVersionRef(BaseModel):
    version_id: str
    version_num: int
    version_tag: str


class CollectionRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    scout_id: str
    version_id: str
    version_tag: str
    kind: Literal["collection"]
    trigger_kind: str
    origin_trigger: str | None
    retry_of_run_id: str | None
    status: AdminRunStatus
    created_at: str
    started_at: str | None
    finished_at: str | None
    item_count: int
    error: str | None


class AdminScoutItem(BaseModel):
    """配置启用、调度启用与运行中三个状态分列；没有记录时为 null 或 unknown。"""

    model_config = ConfigDict(extra="forbid")

    scout_id: str
    name: str
    path_type: AdminPathType
    scout_status: str
    version: ScoutVersionRef | None
    config_enabled: bool | None
    schedule_enabled: bool | None
    schedule_state: str | None
    running: bool
    next_run_at: str | None
    last_run: CollectionRunSummary | None
    last_run_status: str
    discovered_count: int


class AdminScoutsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    enabled: int
    schedule_enabled: int
    items: list[AdminScoutItem]


class AdminScouts(BaseModel):
    data: AdminScoutsData
    meta: AdminMeta


class VersionView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: str
    version_num: int
    version_tag: str
    change_note: str
    created_at: str
    run_count: int
    config: dict


class ScheduleView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    version_id: str
    enabled: bool
    timezone: str
    frequency: Literal["interval", "daily"]
    interval_minutes: int | None
    daily_at: str | None
    budget_requests: int
    page_size: int
    next_run_at: str | None
    state: str
    updated_at: str
    updated_by: str


class AdminScoutDetail(AdminScoutItem):
    versions: list[VersionView]
    active_version_id: str | None
    schedule: ScheduleView | None


class AdminScoutDetailEnvelope(BaseModel):
    data: AdminScoutDetail
    meta: AdminMeta


class VersionsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[VersionView]


class VersionsEnvelope(BaseModel):
    data: VersionsData
    meta: AdminMeta


class RunsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_recent: int
    items: list[CollectionRunSummary]


class RunsEnvelope(BaseModel):
    data: RunsData
    meta: AdminMeta


class ScheduleRunFailure(BaseModel):
    """定时增量运行的失败摘要；与 M3 只读视图的 RunFailure 是不同组件，避免契约重名。"""

    model_config = ConfigDict(extra="forbid")

    failed_steps: int
    sources: list[str]


class ScheduleStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: int
    source: str
    video_id: str
    status: str
    cursor_before: str
    cursor_after: str
    requests: int
    new_comments: int
    late_comments: int
    at: str
    message: str


class ScheduleRunSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    scout_id: str
    version_id: str
    kind: Literal["increment"]
    trigger_kind: str
    retry_of: str | None
    planned_for: str
    started_at: str
    finished_at: str | None
    status: str
    requests: int
    note: str
    failure: ScheduleRunFailure


class ScheduleRunDetail(ScheduleRunSummary):
    steps: list[ScheduleStep]


class CollectionRunDetail(CollectionRunSummary):
    connector: str
    data_class: str
    window_mode: str
    window_from: str | None
    window_to: str | None
    evaluated_at: str
    evaluated_at_mode: str
    observed_at: str
    input_ref: str | None
    evidence_count: int
    auth_status: str | None
    auth_reason: str | None


AdminRunDetail = CollectionRunDetail | ScheduleRunDetail


class RunDetailEnvelope(BaseModel):
    data: AdminRunDetail
    meta: AdminMeta


class RunItemView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_key: str
    title: str | None
    status: str | None
    final_outcome: str | None
    profile_only: bool | None
    evidence_count: int | None


class RunItemsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    total: int
    items: list[RunItemView]


class RunItemsEnvelope(BaseModel):
    data: RunItemsData
    meta: AdminMeta


class ScheduleData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule: ScheduleView | None


class ScheduleEnvelope(BaseModel):
    data: ScheduleData
    meta: AdminMeta


class ScheduleRunsData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ScheduleRunSummary]


class ScheduleRunsEnvelope(BaseModel):
    data: ScheduleRunsData
    meta: AdminMeta


class TickResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checked_at: str
    executed: int
    runs: list[ScheduleRunSummary]


class TickEnvelope(BaseModel):
    data: TickResult
    meta: AdminMeta


class ScoutCreateBody(BaseModel):
    """请求只接受白名单字段；config 里的文件字段沿用来源校验回写，不接受路径控制。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    path_type: AdminPathType
    source_id: str = Field(min_length=1, max_length=100)
    config: dict = Field(default_factory=dict)
    change_note: str | None = Field(default=None, max_length=500)


class ScoutEditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    config: dict
    source_id: str | None = Field(default=None, max_length=100,
                                  description="缺省沿用当前最新版本的来源；给出时改为该来源并重新校验")
    base_version_id: str = Field(min_length=1, max_length=64,
                                 description="必填：编辑所基于的版本；缺省拒绝（不静默覆盖），"
                                             "不等于当前最新版本时返回 409")
    change_note: str | None = Field(default=None, max_length=500)


class ScoutStatusBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "enabled"]


class RunCreateBody(BaseModel):
    """手动运行：不接受 input_override 与 trigger_kind，输入一律用来源默认值。"""

    model_config = ConfigDict(extra="forbid")

    version_id: str | None = Field(default=None, max_length=64)
    window_from: str | None = Field(default=None, max_length=32)
    window_to: str | None = Field(default=None, max_length=32)
    evaluated_at: str | None = Field(default=None, max_length=32)


class ScheduleSaveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str = Field(min_length=1, max_length=64)
    frequency: Literal["interval", "daily"]
    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    daily_at: str | None = Field(default=None, max_length=5)
    budget_requests: int = Field(ge=1, le=100)
    page_size: int = Field(ge=1, le=100)
    operator: str = Field(min_length=1, max_length=100)


class SchedulePauseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operator: str = Field(min_length=1, max_length=100)


# ---------------------------------------------------------------- M5-A 商机中心（/api/v1/admin/opportunities）
# 资源与动作的模型在 api/opportunities.py；这里只定义信封与路由，列表的排序分页沿用 M3 的 _paginate。

OpportunityStatusQuery = Literal["pending", "passed", "rejected", "verified"]


class ManageOpportunities(BaseModel):
    data: opp.ManageOpportunitiesData
    meta: AdminMeta


class ManageOpportunityDetailEnvelope(BaseModel):
    data: opp.ManageOpportunityDetail
    meta: AdminMeta


class ManageActionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: opp.ManageActionRecord
    opportunity: opp.ManageOpportunityDetail


class ManageActionResultEnvelope(BaseModel):
    data: ManageActionResult
    meta: AdminMeta


class ManageDemoEnvelope(BaseModel):
    data: opp.ManageDemoContent
    meta: AdminMeta


# ---------------------------------------------------------------- I4 商机中心双线：采购线（需求线索）与内部核查
# 资源模型在 api/demand_center.py 与 api/verification_notes.py；核查记录是两条线共用的最小独立存储。


class OpportunityNoteSaved(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: vn.VerificationNote
    replayed: bool
    opportunity: opp.ManageOpportunityDetail = Field(description="保存后的商机详情：notes 已含新记录，version 不变")


class ManageDemandLeads(BaseModel):
    data: dmd.DemandLeadsData
    meta: AdminMeta


class ManageDemandLeadDetailEnvelope(BaseModel):
    data: dmd.DemandLeadDetail
    meta: AdminMeta


class ManageDemandNoteSaveEnvelope(BaseModel):
    data: dmd.DemandNoteSaveResult
    meta: AdminMeta


class ManageOpportunityNoteSaveEnvelope(BaseModel):
    data: OpportunityNoteSaved
    meta: AdminMeta


# ---------------------------------------------------------------- M6-A 资源中心（/api/v1/admin/suppliers）
# 资源与写入的模型在 api/suppliers.py；这里只定义信封与路由。


class AdminSuppliers(BaseModel):
    data: sup.AdminSuppliersData
    meta: AdminMeta


class AdminSupplierDetailEnvelope(BaseModel):
    data: sup.AdminSupplierDetail
    meta: AdminMeta


class AdminSupplierWriteResultEnvelope(BaseModel):
    data: sup.AdminSupplierWriteResult
    meta: AdminMeta


# ---------------------------------------------------------------- M7-A 项目管理（/api/v1/admin/projects）
# 项目与动作的模型在 api/projects.py；这里只定义信封与路由。


class AdminProjects(BaseModel):
    data: prj.AdminProjectsData
    meta: AdminMeta


class AdminProjectDetailEnvelope(BaseModel):
    data: prj.AdminProjectDetail
    meta: AdminMeta


class AdminProjectWriteResultEnvelope(BaseModel):
    data: prj.AdminProjectWriteResult
    meta: AdminMeta


# ---------------------------------------------------------------- M8-A 工作台数据分析（/api/v1/admin/analytics）
# 分析模型在 api/analytics.py；这里只定义信封与只读路由（仅 GET）。


class AdminAnalyticsEnvelope(BaseModel):
    data: an.AdminAnalyticsData
    meta: AdminMeta


# ---------------------------------------------------------------- 工作台概览（/api/v1/admin/overview）
# 模型与实现在 api/workbench_overview.py；这里只定义信封与只读路由（仅 GET）。


class WorkbenchOverviewEnvelope(BaseModel):
    data: wbo.WorkbenchOverviewData
    meta: AdminMeta


# ---------------------------------------------------------------- M9-A 系统设置与数据源配置（/api/v1/admin/settings、/sources）
# 模型与实现在 api/settings.py；这里只定义信封与路由。


class AdminSettingsEnvelope(BaseModel):
    data: stg.AdminSettingsData
    meta: AdminMeta


class AdminSourcesEnvelope(BaseModel):
    data: stg.AdminSourcesData
    meta: AdminMeta


class AdminSourceDetailEnvelope(BaseModel):
    data: stg.AdminSourceDetail
    meta: AdminMeta


class AdminSourceWriteResultEnvelope(BaseModel):
    data: stg.AdminSourceWriteResult
    meta: AdminMeta


class ApiError(Exception):
    """带契约错误码的 HTTP 错误。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_body(status_code: int, code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "request_id": _request_id.get()}}


ERROR_RESPONSES = {404: {"model": ErrorBody, "description": "路径或资源不存在"},
                  422: {"model": ErrorBody, "description": "参数缺失或取值不合法"}}
REAL_RESPONSES = {**ERROR_RESPONSES, 503: {"model": ErrorBody, "description": "真实数据未配置或不可用；不退回样例"}}


def _as_of() -> str:
    return demo.AS_OF.strftime("%Y-%m-%dT%H:%M:%SZ")


def payload_digest(payload) -> str:
    """幂等键绑定的请求摘要：规范化 JSON 的 sha256，同键不同载荷即可判 409。"""

    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def resolve_static(dist: Path, path: str) -> Path | None:
    """把请求路径映射为 dist 内的真实文件；越界、空字节或不是文件时返回 None。"""
    if "\x00" in path or ".." in path.split("/"):
        return None
    root = dist.resolve()
    if not root.is_dir():
        return None
    candidate = (root / path.lstrip("/")).resolve()
    if not candidate.is_relative_to(root):
        return None
    return candidate if candidate.is_file() else None


def _matches(row: dict, *, q, path_type, status, today_only, active_only, as_of: str) -> bool:
    """真实列表的筛选条件，与 demo 一致，另加买方名称可被搜索。"""

    if q and q.strip():
        needle = q.strip().casefold()
        haystack = " ".join(str(row.get(key) or "") for key in ("title", "summary", "buyer")).casefold()
        if needle not in haystack:
            return False
    if path_type and row["path_type"] != path_type:
        return False
    if status and row["status"] != status:
        return False
    if today_only and not demo.is_today(row["created_at"], real.parse(as_of)):
        return False
    return not (active_only and row["status"] == "rejected")


def _paginate(rows: list[dict], *, page: int, page_size: int, sort: str, order: str) -> dict:
    """与 demo 相同的排序和分页：先按 id 升序，再稳定排序；越界页返回空 items，total 不变。"""

    def primary(row: dict):
        if sort == "title":
            return row["title"]
        return datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))

    rows = sorted(rows, key=lambda row: row["id"])
    rows.sort(key=primary, reverse=order == "desc")
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": len(rows), "page": page, "page_size": page_size}


def create_app(*, legacy_url: str = DEFAULT_LEGACY_URL, dist_dir: Path = FRONTEND_DIST,
               real_config: Path | None = None, admin_config: Path | None = None) -> FastAPI:
    sources = real.load_sources(real_config)
    admin_state: admin.Admin | None = None
    if admin_config is not None:
        cfg = admin.load_admin_config(admin_config)
        admin.check_no_overlap(cfg, admin.frozen_paths(sources))
        admin_state = admin.Admin(cfg)
    app = FastAPI(
        title="Pigsy Scout UI 2.0 API",
        version="v1",
        description="内部商机探测与验证工作台的 API。业务接口必须显式传 mode："
                    "demo 为合成样例；real 只读启动时指定的冻结快照与数据库，不可用时返回 503 并说明原因。"
                    "另提供 /api/v1/admin/* 管理与调度接口：仅在启动时显式给 --admin-config 指定独立可写"
                    "工作台后可写，写入校验 Host、同源、CSRF 与 JSON；未配置时一律 503 拒写。"
                    "同一管理前缀下的 /api/v1/admin/opportunities 是商机中心：列表、分组计数、详情与"
                    "动作（开验证任务、记录验证反馈），数据取自同一管理工作台。",
        openapi_url="/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    app.state.admin = admin_state  # 未配置时为 None；测试与诊断用

    # 先注册管理防护（在 request_id 中间件内侧，错误响应仍带 request_id）；再注册的 assign_request_id 在外层。
    # 管理接口读取也查 Host；写入另查严格同源（scheme + 主机 + 端口）、CSRF 与 JSON。
    @app.middleware("http")
    async def admin_guard(request: Request, call_next):
        if request.url.path.startswith(admin.ADMIN_PREFIX + "/"):
            host = request.headers.get("host", "")
            host_err = admin.host_error(host)
            if host_err:
                return JSONResponse(status_code=403, content=error_body(
                    403, host_err, "Host 不是本机回环地址（或格式非法）：管理接口只接受 127.0.0.1 / localhost / [::1]"))
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                if admin_state is None:
                    return JSONResponse(status_code=503, content=error_body(
                        503, "admin_not_configured", admin.REASONS["admin_not_configured"]))
                origin = request.headers.get("origin")
                if origin is None:
                    referer = request.headers.get("referer")
                    if referer:
                        try:
                            parts = urlsplit(referer)
                            origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme else ""
                        except ValueError:
                            origin = referer  # 畸形值交由 origin_error 判定
                origin_err = admin.origin_error(origin or "", host, request_scheme=request.url.scheme,
                                                required=True)
                if origin_err:
                    text = ("写入必须携带有效 Origin 或 Referer 且与其同源"
                            if origin_err == "origin_required"
                            else "Origin / Referer 与服务不同源或 scheme 不符（或格式非法）：管理写入只接受"
                                 "与实际请求 scheme 一致的同源请求")
                    return JSONResponse(status_code=403, content=error_body(403, origin_err, text))
                token = request.headers.get("x-csrf-token", "")
                if not token:
                    return JSONResponse(status_code=403, content=error_body(
                        403, "csrf_required", "缺少 X-CSRF-Token 头：先从 GET /api/v1/admin/capability 获取"))
                if not secrets.compare_digest(token, admin_state.csrf_token):
                    return JSONResponse(status_code=403, content=error_body(
                        403, "csrf_invalid", "X-CSRF-Token 不正确：重新读取 /api/v1/admin/capability"))
                media = request.headers.get("content-type", "").split(";")[0].strip().lower()
                if media != "application/json":
                    return JSONResponse(status_code=415, content=error_body(
                        415, "json_required", "写入请求必须是 application/json 对象"))
        return await call_next(request)

    @app.middleware("http")
    async def assign_request_id(request: Request, call_next):
        request_id = uuid.uuid4().hex
        token = _request_id.set(request_id)
        try:
            response = await call_next(request)
        finally:
            _request_id.reset(token)
        response.headers["X-Request-Id"] = request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.status_code, exc.code, exc.message))

    @app.exception_handler(real.RealError)
    async def real_error_handler(request: Request, exc: real.RealError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.status_code, exc.code, str(exc)))

    def _error_roots() -> tuple[Path, ...]:
        if admin_state is None:
            return ()
        return (admin_state.wb.project_dir, *admin_state.wb.extra_roots)

    @app.exception_handler(admin.AdminError)
    async def admin_error_handler(request: Request, exc: admin.AdminError) -> JSONResponse:
        msg = stg.sanitize_text(exc.message, roots=_error_roots())
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.status_code, exc.code, msg))

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        parts = []
        for item in exc.errors():
            pieces = [piece for piece in item["loc"] if piece != "query"]
            if item["type"] == "extra_forbidden" and pieces:
                pieces[-1] = "未定义字段"  # 契约之外的字段名来自请求方：只说明多出字段，不回显字段名
            location = ".".join(str(piece) for piece in pieces)
            parts.append(f"{location}: {item['msg']}")
        msg = stg.sanitize_text("；".join(parts), roots=_error_roots())
        return JSONResponse(status_code=422, content=error_body(422, "invalid_parameter", msg))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, f"http_{exc.status_code}")
        msg = stg.sanitize_text(str(exc.detail), roots=_error_roots())
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.status_code, code, msg))

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=500, content=error_body(500, "internal_error", "服务器内部错误"))

    @app.get(f"{API_PREFIX}/health", response_model=Health, responses=ERROR_RESPONSES)
    async def health() -> dict:
        return {"status": "ok", "version": "v1", "legacy_url": legacy_url}

    @app.get(f"{API_PREFIX}/overview", response_model=Overview | RealOverview, responses=REAL_RESPONSES)
    async def overview(mode: Mode = Query(description=MODE_DOC)) -> dict:
        if mode == "real":
            data = real.load(sources)
            return {"data": real.overview(data, sources), "meta": {"mode": "real", "as_of": data.as_of}}
        return {"data": demo.overview(), "meta": {"mode": mode, "as_of": _as_of()}}

    @app.get(f"{API_PREFIX}/opportunities", response_model=Opportunities | RealOpportunities, responses=REAL_RESPONSES)
    async def opportunities(
        mode: Mode = Query(description=MODE_DOC),
        q: str | None = Query(default=None, max_length=200, description="标题或摘要包含的文本，不区分大小写"),
        path_type: Literal["procurement", "creator"] | None = Query(default=None, description="商机类型"),
        status: Literal["pending", "passed", "rejected", "verified"] | None = Query(default=None, description="商机状态"),
        today_only: bool = Query(default=False, description="只看北京时间今日入池"),
        active_only: bool = Query(default=False, description="排除 rejected"),
        page: int = Query(default=1, ge=1, description="页码，从 1 开始；越界返回空列表"),
        page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
        sort: Literal["created_at", "title"] = Query(default="created_at", description="主排序字段；主键相同时按 id 升序"),
        order: Literal["asc", "desc"] = Query(default="desc", description="排序方向"),
        batch_id: str | None = Query(default=None, max_length=32, description="只看某个真实批次；demo 下无效"),
    ) -> dict:
        if mode == "real":
            data = real.load(sources, batch_id=batch_id)
            rows = [row for row in real.items(data)
                    if _matches(row, q=q, path_type=path_type, status=status, today_only=today_only,
                                active_only=active_only, as_of=data.as_of)]
            return {"data": {**_paginate(rows, page=page, page_size=page_size, sort=sort, order=order),
                             "batches": data.states, "data_origin": data.data_origin},
                    "meta": {"mode": "real", "as_of": data.as_of}}
        data = demo.list_opportunities(
            q=q, path_type=path_type, status=status, today_only=today_only, active_only=active_only,
            page=page, page_size=page_size, sort=sort, order=order,
        )
        return {"data": data, "meta": {"mode": mode, "as_of": _as_of()}}

    @app.get(f"{API_PREFIX}/opportunities/{{opportunity_id}}", response_model=Detail | RealDetail,
             responses=REAL_RESPONSES)
    async def opportunity(
        opportunity_id: str = PathParam(min_length=1, max_length=64, description="商机 id"),
        mode: Mode = Query(description=MODE_DOC),
    ) -> dict:
        as_of = _as_of()
        if mode == "real":
            data = real.load(sources)
            as_of, found = data.as_of, real.detail(data, opportunity_id)
        else:
            as_of = _as_of()
            found = next(({k: v for k, v in item.items() if not k.startswith("_")} for item in demo.OPPORTUNITIES
                          if item["id"] == opportunity_id), None)
        data = found
        if data is None:
            raise ApiError(404, "not_found", "商机不存在")
        return {"data": data, "meta": {"mode": mode, "as_of": as_of}}

    @app.get(f"{API_PREFIX}/scouts", response_model=Scouts, responses=REAL_RESPONSES)
    async def scouts(mode: Literal["real"] = Query(description="数据模式；探测配置与运行记录只开放 real"),
                      ) -> dict:
        # 运营库是现状数据：meta.as_of 是读取时刻，不是批次的冻结截止
        return {"data": real.scouts(sources), "meta": {"mode": "real", "as_of": real.read_time()}}

    @app.get(f"{API_PREFIX}/metrics", response_model=Metrics, responses=REAL_RESPONSES)
    async def metrics(
        mode: Literal["real"] = Query(description="数据模式；核心指标只开放 real，按冻结截止时间复算"),
        batch_id: str | None = Query(default=None, max_length=32, description="只看某个批次"),
        source: str | None = Query(default=None, max_length=64, description="来源连接器"),
        config_version: str | None = Query(default=None, max_length=64, description="批次配置版本"),
    ) -> dict:
        data = real.metrics_report(real.load(sources, batch_id=batch_id, source=source, config_version=config_version),
                                   batch_id=batch_id, source=source, config_version=config_version)
        return {"data": data, "meta": {"mode": "real", "as_of": data["as_of"]}}

    # ---------------------------------------------------------------- M4-A 管理与调度（读取）

    ADMIN_RESPONSES = {
        **ERROR_RESPONSES,
        403: {"model": ErrorBody, "description": "Host 非本机回环或格式非法；写入另查同源与 CSRF"},
        415: {"model": ErrorBody, "description": "写入请求不是 application/json"},
        503: {"model": ErrorBody, "description": "管理未配置或写锁被占用：只读服务不提供管理能力"},
    }
    RUNS_RESPONSES = {**ADMIN_RESPONSES, 409: {"model": ErrorBody,
                                               "description": "已有进行中的运行 / 版本冲突 / 幂等键已被占用"}}
    IDEMPOTENCY_DOC = ("可选幂等键（1–128 字符）：执行前原子占位并绑定请求摘要。同键重放返回原运行的当前"
                       "状态，绝不再次执行；同键不同载荷 409；中断后重启按占位解析唯一结局。"
                       "重新提交意图必须换新键。不带键按旧客户端处理（仅 409 在途保护）")

    def admin_meta() -> dict:
        return {"mode": "admin", "as_of": admin.read_time()}

    def _require_admin() -> admin.Admin:
        if admin_state is None:
            raise admin.not_configured()
        return admin_state

    @app.get(f"{admin.ADMIN_PREFIX}/capability", response_model=CapabilityData, responses=ERROR_RESPONSES)
    async def admin_capability() -> dict:
        # 能力端点永远可读：未配置管理时也告诉前端「写已禁用」及其原因
        if admin_state is None:
            data = {"write_enabled": False, "reason_code": "admin_not_configured",
                    "reason": admin.REASONS["admin_not_configured"], "csrf_token": None, "replay_only": None,
                    "scheduler": {"automatic": False, "interval_seconds": None, "state": "disabled",
                                  "last_tick_at": None, "last_error": None},
                    "scouts": None}
        else:
            data = admin_state.capability()
        data["frozen_report"] = sources is not None
        return {"data": data, "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/scouts", response_model=AdminScouts, responses=ADMIN_RESPONSES)
    async def admin_scouts() -> dict:
        return {"data": _require_admin().scouts(), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}", response_model=AdminScoutDetailEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_scout_detail(
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().scout_detail(scout_id), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/versions", response_model=VersionsEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_scout_versions(
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().versions(scout_id), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/runs", response_model=RunsEnvelope, responses=ADMIN_RESPONSES)
    async def admin_scout_runs(
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
        limit: int = Query(default=admin.RUNS_PAGE_DEFAULT, ge=1, le=admin.MAX_PAGE, description="返回最近多少条"),
    ) -> dict:
        return {"data": _require_admin().runs(scout_id, limit=limit), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/schedule", response_model=ScheduleEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_scout_schedule(
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().schedule_view(scout_id), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/schedule/runs", response_model=ScheduleRunsEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_scout_schedule_runs(
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().schedule_runs(scout_id), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/runs/{{run_id}}", response_model=RunDetailEnvelope, responses=ADMIN_RESPONSES)
    async def admin_run_detail(
        run_id: str = PathParam(min_length=1, max_length=64,
                                description="运行 id：run-* 为采集运行，sch-* 为定时增量（含步骤）"),
    ) -> dict:
        return {"data": _require_admin().run_detail(run_id), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/runs/{{run_id}}/items", response_model=RunItemsEnvelope, responses=ADMIN_RESPONSES)
    async def admin_run_items(
        run_id: str = PathParam(min_length=1, max_length=64, description="采集运行 id（run-*）"),
    ) -> dict:
        return {"data": _require_admin().run_items(run_id), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/runs/{{run_id}}/steps", response_model=RunDetailEnvelope, responses=ADMIN_RESPONSES)
    async def admin_run_steps(
        run_id: str = PathParam(min_length=1, max_length=64, description="定时增量运行 id（sch-*）"),
    ) -> dict:
        return {"data": _require_admin().run_detail(run_id), "meta": admin_meta()}

    # ---------------------------------------------------------------- M4-A 管理与调度（写入；经写保护中间件）

    @app.post(f"{admin.ADMIN_PREFIX}/scouts", response_model=AdminScoutDetailEnvelope, responses=ADMIN_RESPONSES)
    async def admin_create_scout(body: ScoutCreateBody) -> dict:
        return {"data": _require_admin().create_scout(body.model_dump()), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}", response_model=AdminScoutDetailEnvelope,
              responses=RUNS_RESPONSES)
    async def admin_edit_scout(
        body: ScoutEditBody,
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().edit_scout(scout_id, body.model_dump()), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/status", response_model=AdminScoutDetailEnvelope,
              responses=ADMIN_RESPONSES)
    async def admin_scout_status(
        body: ScoutStatusBody,
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().set_status(scout_id, body.status), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/runs", response_model=RunDetailEnvelope,
              responses=RUNS_RESPONSES)
    async def admin_start_run(
        body: RunCreateBody,
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=128,
                                             description=IDEMPOTENCY_DOC),
    ) -> dict:
        return {"data": _require_admin().start_manual_run(
            scout_id, body.model_dump(),
            idem_scope=f"/api/v1/admin/scouts/{scout_id}/runs", idem_key=idempotency_key,
            idem_digest=payload_digest(body.model_dump())), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/runs/{{run_id}}/retry", response_model=RunDetailEnvelope,
              responses=RUNS_RESPONSES)
    async def admin_retry_run(
        run_id: str = PathParam(min_length=1, max_length=64, description="运行 id（采集或定时增量）"),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=128,
                                             description=IDEMPOTENCY_DOC),
    ) -> dict:
        return {"data": _require_admin().retry_run(run_id, idem_scope="/api/v1/admin/runs/retry",
                                                   idem_key=idempotency_key,
                                                   idem_digest=payload_digest({"run_id": run_id})),
                "meta": admin_meta()}

    @app.put(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/schedule", response_model=ScheduleEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_save_schedule(
        body: ScheduleSaveBody,
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().save_schedule(scout_id, body.model_dump()), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/schedule/pause", response_model=ScheduleEnvelope,
              responses=ADMIN_RESPONSES)
    async def admin_pause_schedule(
        body: SchedulePauseBody,
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().pause_resume(scout_id, enabled=False, operator=body.operator),
                "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/scouts/{{scout_id}}/schedule/resume", response_model=ScheduleEnvelope,
              responses=ADMIN_RESPONSES)
    async def admin_resume_schedule(
        body: SchedulePauseBody,
        scout_id: str = PathParam(min_length=1, max_length=64, description="Scout id"),
    ) -> dict:
        return {"data": _require_admin().pause_resume(scout_id, enabled=True, operator=body.operator),
                "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/scheduler/tick", response_model=TickEnvelope, responses=ADMIN_RESPONSES)
    async def admin_scheduler_tick() -> dict:
        """手动检查到点计划并真正执行（与进程内循环同一入口）；只认领一次，重复到点只跑一次。"""

        return {"data": _require_admin().tick_now(), "meta": admin_meta()}

    # ---------------------------------------------------------------- M5-A 商机中心（读取）

    OPPORTUNITY_RESPONSES = {
        **ADMIN_RESPONSES,
        409: {"model": ErrorBody, "description": "版本冲突（version_conflict）/ 幂等键已绑定另一种请求内容"
                                                 "（idempotency_payload_mismatch）"},
    }
    GROUP_DOC = ("按哪个维度分组计数：status 状态 / path_type 路径 / scout_id 发现过该商机的 Scout / "
                 "data_class 数据性质。不给则 groups 为 null")

    @app.get(f"{admin.ADMIN_PREFIX}/opportunities", response_model=ManageOpportunities,
             responses=ADMIN_RESPONSES)
    async def admin_opportunities(
        q: str | None = Query(default=None, max_length=200, description="标题、摘要或买方包含的文本，不区分大小写"),
        path_type: Literal["procurement", "creator"] | None = Query(default=None, description="商机类型"),
        status: OpportunityStatusQuery | None = Query(default=None, description="商机状态"),
        today_only: bool = Query(default=False, description="只看北京时间今日入池（以读取时刻为准）"),
        active_only: bool = Query(default=False, description="排除 rejected"),
        batch_id: str | None = Query(default=None, max_length=32,
                                     description="只看某个批次（采集运行 id）；运行不存在返回 422 batch_unknown"),
        scout_id: str | None = Query(default=None, max_length=64,
                                     description="只看某个 Scout 发现的商机；响应回显同一 scout_id 与 scout_name，"
                                                 "Scout 不存在返回 422 scout_unknown"),
        data_class: Literal["operational", "simulated"] | None = Query(
            default=None, description="数据性质：operational 运营数据；simulated 演示与模拟数据（回放）"),
        source: str | None = Query(default=None, max_length=64, description="来源连接器"),
        config_version: str | None = Query(default=None, max_length=64, description="首次入池所用配置版本标签"),
        group_by: Literal["status", "path_type", "scout_id", "data_class"] | None = Query(default=None,
                                                                                          description=GROUP_DOC),
        group: str | None = Query(default=None, max_length=64,
                                  description="只看某一组（组内翻页）；须与 group_by 同用"),
        page: int = Query(default=1, ge=1, description="页码，从 1 开始；越界返回空列表"),
        page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
        sort: Literal["created_at", "title"] = Query(default="created_at", description="主排序字段；主键相同时按 id 升序"),
        order: Literal["asc", "desc"] = Query(default="desc", description="排序方向"),
    ) -> dict:
        listing = _require_admin().opportunities.list(
            as_of=admin.read_time(), q=q, path_type=path_type, status=status, today_only=today_only,
            active_only=active_only, batch_id=batch_id, scout_id=scout_id, data_class=data_class, source=source,
            config_version=config_version, group_by=group_by, group=group)
        rows = listing.pop("items")
        return {"data": {**_paginate(rows, page=page, page_size=page_size, sort=sort, order=order), **listing},
                "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/opportunities/{{opportunity_id}}", response_model=ManageOpportunityDetailEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_opportunity_detail(
        opportunity_id: str = PathParam(min_length=1, max_length=64, description="商机 id（列表项的 id）"),
    ) -> dict:
        return {"data": _require_admin().opportunities.detail(opportunity_id, as_of=admin.read_time()),
                "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/opportunities/{{opportunity_id}}/demos/{{event_id}}",
             response_model=ManageDemoEnvelope, responses=ADMIN_RESPONSES)
    async def admin_opportunity_demo(
        opportunity_id: str = PathParam(min_length=1, max_length=64, description="商机 id"),
        event_id: str = PathParam(min_length=1, max_length=64, description="demo 类型事件或时间线条目的 event_id"),
    ) -> dict:
        return {"data": _require_admin().opportunities.demo_content(opportunity_id, event_id),
                "meta": admin_meta()}

    # ---------------------------------------------------------------- M5-A 商机中心（写入；经写保护中间件）

    @app.post(f"{admin.ADMIN_PREFIX}/opportunities/{{opportunity_id}}/actions", response_model=ManageActionResultEnvelope,
              responses=OPPORTUNITY_RESPONSES)
    async def admin_opportunity_action(
        body: opp.OpportunityActionBody,
        opportunity_id: str = PathParam(min_length=1, max_length=64, description="商机 id"),
    ) -> dict:
        """提交一个动作。action 为 open_task 是开验证任务，其余 8 个取值是记录对应的验证事件。
        成功返回动作记录与刷新后的商机详情（含新 version）。"""

        payload = body.model_dump()
        return {"data": _require_admin().opportunities.submit(opportunity_id, payload,
                                                              digest=payload_digest(payload)),
                "meta": admin_meta()}

    # ---------------------------------------------------------------- I4 采购线（需求线索）与内部核查记录
    # 采购行是 demand_* 表（旧需求工作台读模型）的只读投影：与工作台商机分表存放，互不计入对方统计。
    # 核查记录两条线共用一张最小表：只增不改、幂等去重，不建任务、不写验证事件、不改阶段与 version。

    DEMAND_RESPONSES = {
        **ADMIN_RESPONSES,
        403: {"model": ErrorBody, "description": "显式回放工作台（replay_only）：不列出任何运营需求线索，也拒绝核查写入"},
    }
    NOTE_RESPONSES = {
        **DEMAND_RESPONSES,
        409: {"model": ErrorBody, "description": "幂等键已绑定另一种请求内容（idempotency_payload_mismatch）"},
    }

    def _demand_center():
        """需求线索只属于真实运营库：显式回放工作台不列出、不写入（与旧需求工作台同一语义）。"""

        state = _require_admin()
        if state.wb.replay_only:
            raise admin.AdminError(403, "replay_only", "本服务以显式回放启动，是回放隔离库，不列出任何运营需求线索")
        return state.demand

    @app.get(f"{admin.ADMIN_PREFIX}/demand-leads", response_model=ManageDemandLeads,
             responses=DEMAND_RESPONSES)
    async def admin_demand_leads() -> dict:
        """商机中心采购线的列表：业务标题、来源与当前核查问题（下一步）。"""
        return {"data": _demand_center().list(), "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/demand-leads/{{lead_entity_id}}", response_model=ManageDemandLeadDetailEnvelope,
             responses=DEMAND_RESPONSES)
    async def admin_demand_lead_detail(
        lead_entity_id: str = PathParam(min_length=1, max_length=64, description="需求线索的稳定引用（列表项的 id，dmd- 前缀）"),
    ) -> dict:
        return {"data": _demand_center().detail(lead_entity_id), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/demand-leads/{{lead_entity_id}}/notes",
              response_model=ManageDemandNoteSaveEnvelope, responses=NOTE_RESPONSES)
    async def admin_demand_lead_note(
        body: vn.NoteBody,
        lead_entity_id: str = PathParam(min_length=1, max_length=64, description="需求线索的稳定引用"),
    ) -> dict:
        """保存一条内部核查记录并返回刷新后的线索详情。写入只增核查记录一行，不改变状态、回执与任何统计。"""
        payload = body.model_dump()
        return {"data": _demand_center().save_note(lead_entity_id, payload, digest=payload_digest(payload),
                                                   recorded_at=admin.read_time()),
                "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/opportunities/{{opportunity_id}}/notes",
              response_model=ManageOpportunityNoteSaveEnvelope, responses=NOTE_RESPONSES)
    async def admin_opportunity_note(
        body: vn.NoteBody,
        opportunity_id: str = PathParam(min_length=1, max_length=64, description="商机 id（列表项的 id）"),
    ) -> dict:
        """保存一条内部核查记录并返回刷新后的商机详情。不建任务、不记验证事件、不计入 version。"""
        payload = body.model_dump()
        state = _require_admin()
        snap, row = state.opportunities.locate(opportunity_id)  # 不存在的商机 404，且不做任何准备
        # 归并前的引用（D1）：记录记在它现在的规范商机下，同键连同旧引用下的记录一起查
        canonical, earlier = state.opportunities.references(snap, opportunity_id, row)
        result = state.verification_notes.append("workbench_opportunity", canonical, payload,
                                                 digest=payload_digest(payload), recorded_at=admin.read_time(),
                                                 earlier=tuple(earlier))
        return {"data": {**result, "opportunity": state.opportunities.detail(opportunity_id)},
                "meta": admin_meta()}

    # ---------------------------------------------------------------- M6-A 资源中心（经写保护中间件）

    SUPPLIER_RESPONSES = {
        **ADMIN_RESPONSES,
        409: {"model": ErrorBody, "description": "版本冲突（version_conflict）/ 同名或名称已被占用（duplicate_supplier、"
                                                 "name_taken）/ 报价已关联（quote_already_linked）/ 幂等键已绑定另一种"
                                                 "请求内容（idempotency_payload_mismatch）"},
    }

    @app.get(f"{admin.ADMIN_PREFIX}/suppliers", response_model=AdminSuppliers, responses=ADMIN_RESPONSES)
    async def admin_suppliers(
        q: str | None = Query(default=None, max_length=200,
                              description="关键词：名称、别名、品类、地区、联系人或备注包含的文本，不区分大小写；"
                                          "不含联系方式"),
        page: int = Query(default=1, ge=1, description="页码，从 1 开始；越界返回空列表"),
        page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
        sort: sup.SupplierSort = Query(default="name", description="主排序字段（name 按规范化名称）；相同时按 supplier_id 升序"),
        order: Literal["asc", "desc"] = Query(default="asc", description="排序方向；降序时并列项仍按 supplier_id 升序"),
    ) -> dict:
        return {"data": _require_admin().suppliers.list(q=q, page=page, page_size=page_size, sort=sort, order=order),
                "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/suppliers/{{supplier_id}}", response_model=AdminSupplierDetailEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_supplier_detail(
        supplier_id: str = PathParam(min_length=1, max_length=64, description="供应商 id"),
    ) -> dict:
        return {"data": _require_admin().suppliers.detail(supplier_id), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/suppliers", response_model=AdminSupplierWriteResultEnvelope,
              responses=SUPPLIER_RESPONSES)
    async def admin_supplier_create(body: sup.SupplierCreateBody) -> dict:
        """新建供应商档案。名称规范化后与已有供应商的现名或别名相同返回 409 duplicate_supplier；
        similar 给出名称相似的其他供应商，只是提示，不会合并。"""
        payload = body.model_dump()
        return {"data": _require_admin().suppliers.create(payload, digest=payload_digest(payload)),
                "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/suppliers/{{supplier_id}}", response_model=AdminSupplierWriteResultEnvelope,
              responses=SUPPLIER_RESPONSES)
    async def admin_supplier_edit(body: sup.SupplierEditBody, supplier_id: str = PathParam(min_length=1, max_length=64, description="供应商 id")) -> dict:
        """编辑档案：六个字段整体替换，须带 expected_version。改名时旧名自动保留为别名；可追加别名。"""
        payload = body.model_dump()
        return {"data": _require_admin().suppliers.edit(supplier_id, payload, digest=payload_digest(payload)),
                "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/suppliers/{{supplier_id}}/contacts",
              response_model=AdminSupplierWriteResultEnvelope, responses=SUPPLIER_RESPONSES)
    async def admin_supplier_contact(body: sup.SupplierContactBody, supplier_id: str = PathParam(min_length=1, max_length=64, description="供应商 id")) -> dict:
        """追加一条联系记录（仅人工登记：不写验证事件，不改变两项业务指标）。联系时间晚于提交时刻返回
        422 future_contact_time；关联的商机不属于本工作台返回 404。"""
        payload = body.model_dump()
        return {"data": _require_admin().suppliers.add_contact(supplier_id, payload, digest=payload_digest(payload)),
                "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/suppliers/{{supplier_id}}/quotes",
              response_model=AdminSupplierWriteResultEnvelope, responses=SUPPLIER_RESPONSES)
    async def admin_supplier_quote_link(body: sup.SupplierQuoteLinkBody, supplier_id: str = PathParam(min_length=1, max_length=64, description="供应商 id")) -> dict:
        """把当前工作台已有的一条 M5 报价事件关联到该供应商。依次核对商机、任务、事件、数据类别与供应方写法
        （不属于该商机 404；不是报价 422 event_not_quote；供应方写法与现名及别名都不一致 422 supplier_mismatch）；
        一条报价只能关联一家供应商，重复关联 409 quote_already_linked。不新建、不修改验证事件。"""
        payload = body.model_dump()
        return {"data": _require_admin().suppliers.link_quote(supplier_id, payload, digest=payload_digest(payload)),
                "meta": admin_meta()}

    # ---------------------------------------------------------------- M7-A 项目管理（经写保护中间件）

    PROJECT_RESPONSES = {
        **ADMIN_RESPONSES,
        409: {"model": ErrorBody, "description": "版本冲突（version_conflict）/ 项目已启动实施（project_already_started）/ "
                                                 "幂等键已绑定另一种请求内容（idempotency_payload_mismatch）"},
    }

    @app.get(f"{admin.ADMIN_PREFIX}/projects", response_model=AdminProjects, responses=ADMIN_RESPONSES)
    async def admin_projects(
        q: str | None = Query(default=None, max_length=200,
                              description="关键词：来源商机标题、实施负责人、实施范围或维护责任人包含的文本，不区分大小写"),
        stage: prj.ProjectStage | None = Query(default=None, description="项目阶段"),
        data_class: Literal["operational", "simulated"] | None = Query(
            default=None, description="数据性质：operational 运营数据；simulated 演示与模拟数据（回放）"),
        page: int = Query(default=1, ge=1, description="页码，从 1 开始；越界返回空列表"),
        page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
        sort: prj.ProjectSort = Query(default="updated_at", description="主排序字段；相同时按 id 升序"),
        order: Literal["asc", "desc"] = Query(default="desc", description="排序方向；降序时并列项仍按 id 升序"),
    ) -> dict:
        return {"data": _require_admin().projects.list(
            stage=stage, q=q, data_class=data_class, page=page, page_size=page_size, sort=sort, order=order),
            "meta": admin_meta()}

    @app.get(f"{admin.ADMIN_PREFIX}/projects/{{project_id}}", response_model=AdminProjectDetailEnvelope,
             responses=ADMIN_RESPONSES)
    async def admin_project_detail(
        project_id: str = PathParam(min_length=1, max_length=64,
                                    description="项目 id（列表项的 id，或商机详情的 handover.project_id）"),
    ) -> dict:
        """项目详情：来源商机、冻结的配置版本与阶段要求、可用动作、历史与估算对比。
        id 对应的商机尚未启动实施返回 404 project_not_started，id 不认识返回 404 project_not_found。"""
        return {"data": _require_admin().projects.detail(project_id), "meta": admin_meta()}

    @app.post(f"{admin.ADMIN_PREFIX}/projects/{{project_id}}/actions", response_model=AdminProjectWriteResultEnvelope,
              responses=PROJECT_RESPONSES)
    async def admin_project_action(body: prj.ProjectActionBody,
                                   project_id: str = PathParam(min_length=1, max_length=64, description="项目 id")) -> dict:
        """提交一个动作：启动实施、记录交付、启动返工、进入维护、记录回访或登记实际收支。
        资格与证据由 HandoverStore 按提交时刻核对，被拒返回 422 并说明原因；成功返回动作记录与刷新后的项目详情。"""
        payload = body.model_dump()
        return {"data": _require_admin().projects.submit(project_id, payload, digest=payload_digest(payload)),
                "meta": admin_meta()}

    # ---------------------------------------------------------------- 工作台概览（只读，仅 GET）

    @app.get(f"{admin.ADMIN_PREFIX}/overview", response_model=WorkbenchOverviewEnvelope, responses=ADMIN_RESPONSES)
    async def admin_overview() -> dict:
        """已配置管理工作台、未配置冻结报告时首页的工作概览：探测、商机与运行计数复用 scouts / opportunities /
        analytics 背后的同一方法，需求线索另列。与 /api/v1/overview?mode=real 的冻结报告互不回退。"""
        return {"data": wbo.build(_require_admin()), "meta": admin_meta()}

    # ---------------------------------------------------------------- M8-A 工作台数据分析（只读，仅 GET）

    @app.get(f"{admin.ADMIN_PREFIX}/analytics", response_model=AdminAnalyticsEnvelope, responses=ADMIN_RESPONSES)
    async def admin_analytics(
        data_class: an.AnalyticsDataClass | None = Query(
            default=None,
            description="数据性质筛选：operational 运营数据；simulated 模拟/回放数据；不传则项目按性质分列不混算",
        ),
        scout_id: str | None = Query(
            default=None, max_length=64,
            description="只看某个 Scout；不存在返回 422 scout_unknown",
        ),
        version_id: str | None = Query(
            default=None, max_length=64,
            description="只看某个 Scout 版本；不存在返回 422 version_unknown",
        ),
        path_type: an.AnalyticsPathType | None = Query(
            default=None,
            description="路径筛选：procurement 跨境采购；creator 博主定制",
        ),
        currency: str | None = Query(
            default=None, max_length=16,
            description="项目收益按币种筛选（仅作用于 projects 块，大小写不敏感）",
        ),
        scope: an.AnalyticsScope | None = Query(
            default=None,
            description="项目收益按口径筛选（仅作用于 projects 块）：primary 首批/整批；restock 补货情景",
        ),
        window_from: str | None = Query(
            default=None, max_length=40,
            description="时间范围下界（带时区的 ISO-8601，含边界）；格式非法或晚于 window_to 返回 422",
        ),
        window_to: str | None = Query(
            default=None, max_length=40,
            description="时间范围上界（带时区的 ISO-8601，含边界）；格式非法或早于 window_from 返回 422",
        ),
    ) -> dict:
        """只读读取已配置管理工作台的 Scout 效能与项目净收益偏差。
        与 /api/v1/metrics 冻结报告完全独立、不跨库拼接；绝不启动探测、绝不写库、绝不泄露路径或凭据。"""
        return {"data": _require_admin().analytics.query(
            data_class=data_class, scout_id=scout_id, version_id=version_id, path_type=path_type,
            currency=currency, scope=scope, window_from=window_from, window_to=window_to),
            "meta": admin_meta()}

    # ---------------------------------------------------------------- M9-A 系统设置与数据源配置

    SOURCE_RESPONSES = {
        **ADMIN_RESPONSES,
        409: {
            "model": ErrorBody,
            "description": "版本冲突（version_conflict）/ 幂等键已绑定不同的请求内容（idempotency_payload_mismatch）",
        },
    }

    @app.get(f"{admin.ADMIN_PREFIX}/settings", response_model=AdminSettingsEnvelope, responses=ADMIN_RESPONSES)
    async def admin_settings() -> dict:
        """只读系统设置摘要：连接器与用途目录、数据源汇总、平台授权/凭据/验证矩阵、Scout 调度状态与系统健康。
        仅 GET；绝不写库，绝不触发探测、调度 tick、外联或历史数据重算。"""
        return {
            "data": _require_admin().settings.overview(
                legacy_url=legacy_url,
                real_configured=sources is not None,
                real_batch_count=len(sources.batches) if sources is not None else 0,
            ),
            "meta": admin_meta(),
        }

    @app.get(f"{admin.ADMIN_PREFIX}/sources", response_model=AdminSourcesEnvelope, responses=ADMIN_RESPONSES)
    async def admin_sources(
        q: str | None = Query(
            default=None,
            max_length=200,
            description="关键词：来源 ID、名称、连接器、描述、范围、授权主体或授权记录引用包含的文本，不区分大小写",
        ),
        connector: str | None = Query(default=None, max_length=64, description="按连接器筛选"),
        access_mode: str | None = Query(default=None, max_length=64, description="按接入方式筛选"),
        usage_policy: stg.UsagePolicy | None = Query(default=None, description="按授权策略筛选"),
        purpose: str | None = Query(default=None, max_length=64, description="按允许用途筛选"),
        recorded_only: bool | None = Query(default=None, description="true 仅看本地录制/样本来源；false 仅看在线来源"),
        page: int = Query(default=1, ge=1, description="页码，从 1 开始；越界返回空列表"),
        page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
        sort: stg.SourceSort = Query(default="name", description="主排序字段；相同时按 source_id 升序"),
        order: stg.SortOrder = Query(default="asc", description="排序方向"),
    ) -> dict:
        """只读数据源列表：展示连接器、接入方式、范围、用途、限频、授权/凭据/验证三态与受影响 Scout 数。"""
        return {
            "data": _require_admin().settings.list_sources(
                q=q,
                connector=connector,
                access_mode=access_mode,
                usage_policy=usage_policy,
                purpose=purpose,
                recorded_only=recorded_only,
                page=page,
                page_size=page_size,
                sort=sort,
                order=order,
            ),
            "meta": admin_meta(),
        }

    @app.get(
        f"{admin.ADMIN_PREFIX}/sources/{{source_id}}",
        response_model=AdminSourceDetailEnvelope,
        responses=ADMIN_RESPONSES,
    )
    async def admin_source_detail(
        source_id: str = PathParam(min_length=1, max_length=64, description="数据源 id"),
    ) -> dict:
        """只读数据源详情：含版本、脱敏配置与 masked_fields、逐用途授权检查、凭据与验证状态、受影响 Scout 与保存影响说明。"""
        return {"data": _require_admin().settings.source_detail(source_id), "meta": admin_meta()}

    @app.post(
        f"{admin.ADMIN_PREFIX}/sources",
        response_model=AdminSourceWriteResultEnvelope,
        responses=SOURCE_RESPONSES,
    )
    async def admin_source_create(body: stg.SourceCreateBody) -> dict:
        """新建数据源：仅支持既有已注册连接器与白名单安全字段/引用；强制 idempotency_key 防重复创建，失败无部分写入。"""
        payload = body.model_dump()
        return {
            "data": _require_admin().settings.create_source(payload, digest=payload_digest(payload)),
            "meta": admin_meta(),
        }

    @app.post(
        f"{admin.ADMIN_PREFIX}/sources/{{source_id}}",
        response_model=AdminSourceWriteResultEnvelope,
        responses=SOURCE_RESPONSES,
    )
    async def admin_source_edit(
        body: stg.SourceEditBody,
        source_id: str = PathParam(min_length=1, max_length=64, description="数据源 id"),
    ) -> dict:
        """编辑数据源：须带 expected_version（过期返回 409）与 idempotency_key；省略字段保留原值，拒绝脱敏占位覆盖原配置。"""
        payload = body.model_dump()
        return {
            "data": _require_admin().settings.edit_source(source_id, payload, digest=payload_digest(payload)),
            "meta": admin_meta(),
        }

    @app.on_event("shutdown")
    async def shutdown_admin() -> None:
        if admin_state is not None:
            admin_state.shutdown()

    # 兜底路由放在最后：未知 API 路径与静态文件都在这里判定，绝不回退 HTML。
    # 前端以 /app/ 为 base：/app/<文件> 直接对应 dist/<文件>；不是文件、且不在 /app/assets/ 下、也不带扩展名的
    # /app/<路径> 才按深链返回 index.html。
    @app.get("/{full_path:path}", include_in_schema=False)
    async def static_or_not_found(request: Request, full_path: str):
        path = "/" + full_path
        if "\x00" in path or ".." in path.split("/"):
            raise ApiError(404, "not_found", "资源不存在")
        if path.startswith(API_PREFIX + "/"):
            raise ApiError(404, "not_found", "接口不存在")
        if path != "/app" and not path.startswith("/app/"):
            # 前端 base 为 /app/，dist 内的文件只在 /app/ 下提供。
            raise ApiError(404, "not_found", "资源不存在")
        target = resolve_static(dist_dir, path[len("/app"):])
        if target is not None:
            return FileResponse(target)
        if path.startswith("/app/assets/") or "." in path.rsplit("/", 1)[-1]:
            # 资源目录下不存在的路径，以及带扩展名却不存在的路径，都是缺失资源，不能当成深链返回 HTML。
            raise ApiError(404, "not_found", "资源不存在")
        index = resolve_static(dist_dir, "index.html")
        if index is None:
            raise ApiError(404, "static_missing", "前端尚未构建：frontend/dist/index.html 不存在")
        return FileResponse(index)

    return app
