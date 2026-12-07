"""UI 2.0 只读 API 的应用定义（M2 / M3-A）。

只有 GET：契约接口、`/openapi.json`，以及同源提供 frontend/dist 的静态文件。
业务接口必须显式传 mode：demo 只读合成样例；real 只读启动时指定的冻结快照、批次库与运营库，
不接收请求指定的路径，不可用时给出原因，不退回样例。
静态缺失、路径穿越与未知 API 路径一律返回 JSON 错误，不回退到 index.html。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Path as PathParam, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import demo, real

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


class MetricsData(BaseModel):
    data_origin: Literal["operational"]
    as_of: str
    batches: list[BatchMetrics]
    total: TotalMetrics
    by_source: list[SourceGroup]
    by_config_version: list[VersionGroup]
    unavailable: list[BatchState]


class Metrics(BaseModel):
    data: MetricsData
    meta: Meta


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
               real_config: Path | None = None) -> FastAPI:
    sources = real.load_sources(real_config)
    app = FastAPI(
        title="Pigsy Scout UI 2.0 API",
        version="v1",
        description="内部商机探测与验证工作台的只读 API。业务接口必须显式传 mode："
                    "demo 为合成样例；real 只读启动时指定的冻结快照与数据库，不可用时返回 503 并说明原因。",
        openapi_url="/openapi.json",
        docs_url=None,
        redoc_url=None,
    )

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

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        parts = []
        for item in exc.errors():
            location = ".".join(str(piece) for piece in item["loc"] if piece != "query")
            parts.append(f"{location}: {item['msg']}")
        return JSONResponse(status_code=422, content=error_body(422, "invalid_parameter", "；".join(parts)))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, f"http_{exc.status_code}")
        return JSONResponse(status_code=exc.status_code, content=error_body(exc.status_code, code, str(exc.detail)))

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
