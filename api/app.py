"""UI 2.0 只读 API 的应用定义（M2）。

只有 GET：三个契约接口、`/openapi.json`，以及同源提供 frontend/dist 的静态文件。
静态缺失、路径穿越与未知 API 路径一律返回 JSON 错误，不回退到 index.html。
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import demo

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
DEFAULT_LEGACY_URL = "http://127.0.0.1:8800"
API_PREFIX = "/api/v1"

_request_id: ContextVar[str] = ContextVar("request_id", default="")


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


class OverviewData(BaseModel):
    active_scouts: int
    total_scouts: int
    active_count: int
    new_today: int
    pending_count: int
    sources: list[Source]
    tasks: list[Task]
    funnel: Funnel


class Meta(BaseModel):
    mode: Literal["demo"]
    as_of: str


class Overview(BaseModel):
    data: OverviewData
    meta: Meta


class Opportunity(BaseModel):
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


class ApiError(Exception):
    """带契约错误码的 HTTP 错误。"""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def error_body(status_code: int, code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message, "request_id": _request_id.get()}}


ERROR_RESPONSES = {404: {"model": ErrorBody, "description": "路径或资源不存在"}, 422: {"model": ErrorBody, "description": "参数缺失或取值不合法"}}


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


def create_app(*, legacy_url: str = DEFAULT_LEGACY_URL, dist_dir: Path = FRONTEND_DIST) -> FastAPI:
    app = FastAPI(
        title="Pigsy Scout UI 2.0 API",
        version="v1",
        description="内部商机探测与验证工作台的只读 API。M2 阶段只提供合成样例：业务接口必须显式传 mode=demo。",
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

    @app.get(f"{API_PREFIX}/overview", response_model=Overview, responses=ERROR_RESPONSES)
    async def overview(mode: Literal["demo"] = Query(description="数据模式；M2 只开放 demo（合成样例）")) -> dict:
        return {"data": demo.overview(), "meta": {"mode": mode, "as_of": _as_of()}}

    @app.get(f"{API_PREFIX}/opportunities", response_model=Opportunities, responses=ERROR_RESPONSES)
    async def opportunities(
        mode: Literal["demo"] = Query(description="数据模式；M2 只开放 demo（合成样例）"),
        q: str | None = Query(default=None, max_length=200, description="标题或摘要包含的文本，不区分大小写"),
        path_type: Literal["procurement", "creator"] | None = Query(default=None, description="商机类型"),
        status: Literal["pending", "passed", "rejected", "verified"] | None = Query(default=None, description="商机状态"),
        today_only: bool = Query(default=False, description="只看北京时间今日入池"),
        active_only: bool = Query(default=False, description="排除 rejected"),
        page: int = Query(default=1, ge=1, description="页码，从 1 开始；越界返回空列表"),
        page_size: int = Query(default=20, ge=1, le=100, description="每页条数"),
        sort: Literal["created_at", "title"] = Query(default="created_at", description="主排序字段；主键相同时按 id 升序"),
        order: Literal["asc", "desc"] = Query(default="desc", description="排序方向"),
    ) -> dict:
        data = demo.list_opportunities(
            q=q, path_type=path_type, status=status, today_only=today_only, active_only=active_only,
            page=page, page_size=page_size, sort=sort, order=order,
        )
        return {"data": data, "meta": {"mode": mode, "as_of": _as_of()}}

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
