"""UI 2.0 系统设置与数据源配置后端（M9-A）。

在 /api/v1/admin 前缀下提供只读设置摘要与数据源配置管理，与既有 /api/v1/health、
/api/v1/admin/capability 及 M4 调度写接口协同工作：

- GET  /api/v1/admin/settings             只读设置摘要（目录、来源汇总、平台授权矩阵、调度状态与系统健康）
- GET  /api/v1/admin/sources              只读数据源列表（筛选、稳定排序、分页）
- GET  /api/v1/admin/sources/{source_id}  只读数据源详情（版本、三态评估、受影响 Scout、影响说明）
- POST /api/v1/admin/sources              新建数据源（幂等、安全引用、连接器白名单校验、原子写入）
- POST /api/v1/admin/sources/{source_id}  编辑数据源（expected_version 409、幂等、脱敏占位保护、原子写入）

安全与数据边界：
- 所有只读方法经 SQLite `?mode=ro` 打开工作台，物理保证零写入；读取与保存均不触发探测、
  调度 tick、外联或历史指标重算。
- 复用 WorkbenchStore 的 sources 表、check_source_authorization、source_is_recorded、
  resolve_project_file 与 _sanitize_youtube_source，禁止或缺授权的来源在采集请求前即被拦截。
- 严格区分授权记录（authorization）、凭据配置（credential）与平台实际验证（verification）：
  缺历史实测证据一律标为未知或待授权，绝不视为已通，也不推断外部平台或旧服务在线。
- 仅接收连接器白名单允许字段与安全引用，拒绝密钥、凭据字段、越界本机路径、含凭据 URL 与
  脱敏占位符；错误文案与返回内容统一脱敏，不回显请求自由文本、密钥或本机绝对路径。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from pigsy_scout import config as cfg_mod
from pigsy_scout import creator_discovery as discovery
from pigsy_scout import find_tender
from pigsy_scout import ocds
from pigsy_scout import scout_schedule as schedule_mod
from pigsy_scout import workbench as wb_mod
from pigsy_scout import youtube_discovery as yt_discovery

from . import admin
from .admin import AdminError

UsagePolicy = Literal["allowed", "forbidden", "missing_auth"]
AuthCheckStatus = Literal["allowed", "forbidden", "missing_auth", "purpose_mismatch"]
CredentialRequirement = Literal["none", "server_api_key_file"]
CredentialStatus = Literal["not_required", "configured", "not_configured"]
VerificationStatus = Literal[
    "verified_historical",
    "local_verified",
    "last_run_failed",
    "blocked",
    "pending_authorization",
    "unknown",
]
PlatformAuthStatus = Literal["authorized", "partial", "forbidden", "missing_auth", "pending_integration"]
SourceSort = Literal["name", "updated_at", "created_at", "source_id"]
SortOrder = Literal["asc", "desc"]
SourceWriteKind = Literal["create", "edit"]
AnomalySeverity = Literal["warning", "error"]
ScheduleFreshnessStatus = Literal["recorded_succeeded", "last_run_unsuccessful", "no_runs"]
FieldPermissionState = Literal["granted", "not_granted"]
FindTenderStage = Literal["planning", "tender", "award"]
DiscoveryPlatform = Literal["youtube", "tiktok", "instagram"]

ACCESS_MODE_LABELS = {
    "api": "官方公开接口（在线）",
    "replay_file": "录制回放样本（本地文件）",
    "operator_file": "运营授权输入文件（本地文件）",
    discovery.ACCESS_MODE: "平台发现合规导出文件（本地文件）",
    yt_discovery.ACCESS_MODE: "YouTube Data API v3（公开只读）",
}

VERIFICATION_LABELS = {
    "verified_historical": "有历史运行证据（非实时探活）",
    "local_verified": "仅本地样本运行验证（非外联）",
    "last_run_failed": "最近一次运行失败",
    "blocked": "采集前阻断（未取数）",
    "pending_authorization": "待授权（未验证）",
    "unknown": "未知（无验证证据，未视为已通）",
}

KEY_DOC = (
    "幂等标识（1–128 字符）：同一键只执行一次，重放返回原写入记录（replayed=true）；"
    "同键不同内容返回 409 idempotency_payload_mismatch。新意图必须换新键"
)
VERSION_DOC = (
    "提交方读到的数据源版本（详情中的 version，初始为 1）；"
    "与库内当前版本不一致时返回 409 version_conflict，请刷新详情后重试"
)
OPERATOR_DOC = "操作人（1–100 字符）"

# ---------------------------------------------------------------- 脱敏与安全校验规则

_MASK_TOKEN_RE = re.compile(
    r"(\[路径\]|\[REDACTED\]|\[已脱敏\]|\[MASKED\]|\[SECRET\]|<redacted>|<masked>|<secret>|\*{3,}|•{3,}|●{3,})",
    re.IGNORECASE,
)
_SECRET_VALUE_RE = re.compile(
    r"(AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|ghp_[0-9A-Za-z]{20,}|"
    r"\bBearer\s+[0-9A-Za-z._\-+/=]{6,}|\bBasic\s+[A-Za-z0-9+/=]{6,}|"
    r"-----BEGIN\s+[A-Z ]*PRIVATE\s+KEY-----)",
    re.IGNORECASE,
)
_URL_IN_TEXT_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>()\[\]{}，。；：、！？（）」』》】]+")
_SENSITIVE_QUERY_KEYS = frozenset({
    "key", "api_key", "api-key", "apikey",
    "token", "access_token", "access-token", "refresh_token", "refresh-token",
    "id_token", "id-token", "auth_token", "auth-token", "oauth_token", "oauth-token",
    "session_token", "session-token", "csrf_token", "csrf-token",
    "secret", "client_secret", "client-secret", "secret_key", "secret-key",
    "api_secret", "api-secret", "private_key", "private-key",
    "password", "passwd", "pwd", "auth", "authorization",
    "signature", "sig", "cookie", "x-api-key", "x_api_key",
    "x-goog-api-key", "x_goog_api_key", "bearer",
})
_SENSITIVE_KV_KEYS_PATTERN = (
    r"(?:access[_-]?token|refresh[_-]?token|id[_-]?token|auth[_-]?token|oauth[_-]?token|"
    r"session[_-]?token|csrf[_-]?token|api[_-]?key|apikey|x[_-]?api[_-]?key|x[_-]?goog[_-]?api[_-]?key|"
    r"youtube[_-]?api[_-]?key|secret[_-]?key|private[_-]?key|client[_-]?secret|api[_-]?secret|"
    r"password|passwd|pwd|authorization|cookie|set-cookie|token|secret)"
)
_SENSITIVE_KV_RE = re.compile(
    rf"""(?P<prefix>(?<![A-Za-z0-9_\-])(?:"|')?)(?P<key>{_SENSITIVE_KV_KEYS_PATTERN})(?P<quote1>"|')?"""
    rf"""(?P<sep>\s*(?:=|:)\s*)"""
    rf"""(?P<val>"[^"\r\n]+"|'[^'\r\n]+'|(?:Bearer|Basic)\s+[^\s"'<>()\[\]{{}}&#,;，。；：、！？（）」』》】]+|[^\s"'<>()\[\]{{}}&#,;，。；：、！？（）」』》】]+)""",
    re.IGNORECASE,
)
_FRAG_OR_QUERY_SHORT_KV_RE = re.compile(
    r"""(?P<sep>[?&#;])(?P<key>key|auth|sig|signature)=(?P<val>[^\s"'<>()\[\]{}&#,;，。；：、！？（）」』》】]+)""",
    re.IGNORECASE,
)
_EXTRA_CREDENTIAL_KEYS = admin.CREDENTIAL_KEYS | frozenset({
    "client_secret", "api_secret", "bearer", "x_goog_api_key", "key_file",
    "credentials", "auth_token", "oauth_token", "session_token",
    "youtube_api_key", "youtube_api_key_file",
})
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[/\\]")
_URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_KNOWN_ROOT_ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9._~:\-/#])(?:"
    r"(?:/private)?/(?:Users|Volumes|tmp|var|home|TemporaryItems|etc|opt|root|proc|sys|"
    r"Library|System|Applications|srv|mnt|media|usr|bin|sbin|run|dev|private|data|secrets?)"
    r"/[^\s\"'<>()\[\]{}，。；：、！？（）」』》】]*"
    r"|~/[^\s\"'<>()\[\]{}，。；：、！？（）」』》】]+"
    r"|[A-Za-z]:[/\\][^\s\"'<>()\[\]{}，。；：、！？（）」』》】]+"
    r"|\\\\[A-Za-z0-9._\-]+\\[^\s\"'<>()\[\]{}，。；：、！？（）」』》】]+"
    r")"
)
_GENERIC_POSIX_ABS_PATH_RE = re.compile(
    r"(?:^|(?<=[\s\"'<>()\[\]{}=:,;，。；：、！？（）」』》】]))"
    r"/(?!api/v\d+/)(?:[A-Za-z0-9._\-]+/)+[A-Za-z0-9._\-]+"
)

_FIND_TENDER_API_CONFIG_KEYS = ("stages", "page_size", "max_window_minutes", "default_preview_window_minutes")
_CREATOR_DISCOVERY_CONFIG_KEYS = ("platform", "field_permissions")
_YOUTUBE_CONFIG_KEYS = ("platform",)
_FORUM_IDENTITY_CONFIG_KEYS = ("mode", "site", "url", "replay_dir")
_FORUM_CONFIG_KEYS = (
    "mode", "site", "url", "keywords", "window_days", "min_interval_seconds",
    "max_pages", "pagesize", "cache_seconds", "quota_retry_seconds", "replay_dir",
)

# ---------------------------------------------------------------- 契约模型（配置与公共类型）


class FieldPermissionsView(BaseModel):
    """博主发现导出的十项字段权限记录；未登记一律按 not_granted。"""

    model_config = ConfigDict(extra="forbid")

    category: FieldPermissionState
    creator_location: FieldPermissionState
    audience_region: FieldPermissionState
    creator_nationality: FieldPermissionState
    creator_gender: FieldPermissionState
    followers: FieldPermissionState
    follower_growth: FieldPermissionState
    active_followers: FieldPermissionState
    alt_metrics: FieldPermissionState
    audience_gender: FieldPermissionState


class FieldPermissionsInput(BaseModel):
    """博主发现导出的字段权限输入；只允许已知十项字段，省略字段保留既有值（新建时默认 not_granted）。"""

    model_config = ConfigDict(extra="forbid")

    category: FieldPermissionState | None = None
    creator_location: FieldPermissionState | None = None
    audience_region: FieldPermissionState | None = None
    creator_nationality: FieldPermissionState | None = None
    creator_gender: FieldPermissionState | None = None
    followers: FieldPermissionState | None = None
    follower_growth: FieldPermissionState | None = None
    active_followers: FieldPermissionState | None = None
    alt_metrics: FieldPermissionState | None = None
    audience_gender: FieldPermissionState | None = None


class SourceConfigView(BaseModel):
    """数据源连接器安全配置视图；仅含白名单安全字段，绝不含凭据键或本机绝对路径。"""

    model_config = ConfigDict(extra="forbid")

    stages: FindTenderStage | None = None
    page_size: int | None = None
    max_window_minutes: int | None = None
    default_preview_window_minutes: int | None = None
    platform: str | None = None
    field_permissions: FieldPermissionsView | None = None
    mode: str | None = None
    site: str | None = None
    url: str | None = None
    keywords: list[str] | None = None
    window_days: int | None = None
    min_interval_seconds: int | None = None
    max_pages: int | None = None
    pagesize: int | None = None
    cache_seconds: int | None = None
    quota_retry_seconds: int | None = None
    replay_dir: str | None = None


class SourceConfigInput(BaseModel):
    """数据源连接器安全配置输入；未知字段与凭据类字段一律 422 拒绝。"""

    model_config = ConfigDict(extra="forbid")

    stages: FindTenderStage | None = Field(default=None, description="Find a Tender 在线接口公告阶段")
    page_size: int | None = Field(default=None, ge=1, le=100, description="Find a Tender 每页条数（1–100）")
    max_window_minutes: int | None = Field(default=None, ge=1, le=1000000, description="Find a Tender 最大拉取窗口（分钟）")
    default_preview_window_minutes: int | None = Field(
        default=None, ge=1, le=1440, description="Find a Tender 预览默认窗口（1–1440 分钟）"
    )
    platform: DiscoveryPlatform | None = Field(
        default=None, description="博主发现导出所属平台（youtube / tiktok / instagram）；YouTube 公开只读固定 youtube"
    )
    field_permissions: FieldPermissionsInput | None = Field(
        default=None, description="博主发现导出的字段授权记录（仅 creator_discovery 连接器允许）"
    )
    mode: str | None = Field(default=None, min_length=1, max_length=64, description="论坛连接器采集方式")
    site: str | None = Field(default=None, min_length=1, max_length=100, description="论坛连接器站点参数 site")
    url: str | None = Field(default=None, min_length=1, max_length=500, description="论坛连接器官方 HTTPS 网址（不含凭据）")
    keywords: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(
        default=None, max_length=50, description="论坛连接器默认关键词"
    )
    window_days: int | None = Field(default=None, ge=1, le=90)
    min_interval_seconds: int | None = Field(default=None, ge=1, le=3600)
    max_pages: int | None = Field(default=None, ge=1, le=10)
    pagesize: int | None = Field(default=None, ge=1, le=100)
    cache_seconds: int | None = Field(default=None, ge=60, le=86400)
    quota_retry_seconds: int | None = Field(default=None, ge=60, le=86400)
    replay_dir: str | None = Field(
        default=None, max_length=300, description="论坛录制目录安全相对引用（须在允许工作区内）"
    )


class PurposeCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str
    label: str
    configured: bool
    allowed: bool
    status: AuthCheckStatus
    reason: str


class SourceAuthorizationState(BaseModel):
    """授权记录维度（复用 check_source_authorization）：仅代表运营登记的授权策略与用途，不代表凭据已配或平台已通。"""

    model_config = ConfigDict(extra="forbid")

    usage_policy: UsagePolicy
    usage_policy_label: str
    status: AuthCheckStatus
    allowed: bool
    pre_collection_intercept: bool = Field(description="true 表示采集前将被拦截（禁止、缺授权或用途不符），绝不触网或读文件")
    checked_purpose: str
    checked_purpose_label: str
    auth_subject: str
    auth_record_ref: str | None = Field(description="可选授权记录编号或文档引用；未登记为 null")
    allowed_purposes: list[str]
    allowed_purpose_labels: list[str]
    auth_note: str
    reason: str
    next_step: str | None
    replay_only_blocked: bool = Field(description="当前服务以回放模式运行时，该在线来源是否会在联网前被阻断")
    replay_only_reason: str | None


class SourceCredentialState(BaseModel):
    """凭据配置维度：只反映服务端受信配置是否存在且格式有效，绝不返回密钥与本机路径，也不代表平台在线可用。"""

    model_config = ConfigDict(extra="forbid")

    requirement: CredentialRequirement
    status: CredentialStatus
    accepts_api_input: Literal[False]
    reason: str
    next_step: str | None


class SourceVerificationState(BaseModel):
    """平台实际验证维度：仅基于工作台已有运行证据，绝不主动联网探活；缺证据标为 unknown 或 pending_authorization。"""

    model_config = ConfigDict(extra="forbid")

    status: VerificationStatus
    status_label: str
    live_platform_verified: bool = Field(description="仅当存在真实/运营在线成功运行历史证据时为 true；本地回放与无证据均为 false")
    evidence_run_id: str | None
    evidence_at: str | None
    evidence_data_class: str | None
    last_error: str | None
    note: str


class SourceRateLimitState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit_per_hour: int
    used_last_hour: int
    remaining_last_hour: int
    allowed_now: bool
    reason: str


class AffectedScoutRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scout_id: str
    name: str
    path_type: str
    scout_status: str
    uses_in_latest: bool
    uses_in_active: bool
    uses_in_schedule: bool
    matched_versions: int
    configured_purpose: str | None
    schedule_enabled: bool | None
    schedule_state: str | None
    next_run_at: str | None


class SourceImpactSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    affected_scout_count: int
    enabled_scout_count: int
    scheduled_scout_count: int
    note: str


class AdminSourceItem(BaseModel):
    """数据源列表项（只读摘要）。"""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    name: str
    connector: str
    connector_label: str
    connector_registered: bool
    access_mode: str
    access_mode_label: str
    is_recorded: bool
    path_types: list[str]
    description: str
    data_scope: str
    endpoint_or_path: str = Field(description="已脱敏的官方端点或工作区相对引用；如原值含受限内容已替换为占位并标记 endpoint_masked=true")
    endpoint_masked: bool
    version: int = Field(ge=1, description="乐观并发版本号，每次经管理接口编辑加 1")
    rate_limit: SourceRateLimitState
    authorization: SourceAuthorizationState
    credential: SourceCredentialState
    verification: SourceVerificationState
    affected_scout_count: int
    enabled_scout_count: int
    scheduled_scout_count: int
    last_run_at: str | None
    last_result_summary: str | None
    created_at: str
    updated_at: str
    updated_by: str | None


class AdminSourceDetail(AdminSourceItem):
    """数据源详情（含连接器配置、逐用途核对、受影响 Scout 清单与编辑影响提示）。"""

    model_config = ConfigDict(extra="forbid")

    config: SourceConfigView
    masked_fields: list[str] = Field(description="读取时发生脱敏替换的字段名；编辑时应省略这些字段以免误传占位文本")
    purpose_checks: list[PurposeCheck]
    affected_scouts: list[AffectedScoutRef]
    impact: SourceImpactSummary
    editable_config_keys: list[str]
    endpoint_fixed: bool = Field(description="true 表示该连接器/接入方式锁定官方端点，不可改为自定义地址")
    endpoint_hint: str


class SourcesAppliedFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str | None
    connector: str | None
    access_mode: str | None
    usage_policy: UsagePolicy | None
    purpose: str | None
    recorded_only: bool | None


class SourcesFilterOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connectors: list[str]
    access_modes: list[str]
    usage_policies: list[UsagePolicy]
    purposes: list[str]


class AdminSourcesData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdminSourceItem]
    total: int
    page: int
    page_size: int
    sort: SourceSort
    order: SortOrder
    applied_filters: SourcesAppliedFilters
    filter_options: SourcesFilterOptions


# ---------------------------------------------------------------- 契约模型（来源写入）


class SourceCreateBody(BaseModel):
    """新建数据源请求：只接收既有已注册连接器的白名单字段与安全引用。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200, description="数据源名称")
    connector: str = Field(min_length=1, max_length=64, description="既有已注册连接器 ID")
    access_mode: str = Field(min_length=1, max_length=64, description="该连接器支持的接入方式")
    description: str = Field(default="", max_length=1000, description="数据源描述")
    data_scope: str = Field(default="", max_length=1000, description="允许采集的数据范围说明")
    auth_subject: str = Field(default="", max_length=500, description="授权对象或开放许可依据；为空时采集前按缺授权拦截")
    auth_record_ref: str | None = Field(default=None, max_length=200, description="可选授权记录编号/引用（安全标识，不含本机绝对路径或密钥）")
    allowed_purposes: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=20, description="允许的采集用途列表（须在系统已知用途目录内）"
    )
    usage_policy: UsagePolicy = Field(description="授权策略：allowed / forbidden / missing_auth")
    auth_note: str = Field(default="", max_length=2000, description="授权与合规说明")
    rate_limit_per_hour: int = Field(ge=1, le=10000, description="每小时请求频率上限（1–10000）")
    endpoint_or_path: str | None = Field(
        default=None, max_length=500,
        description="安全来源引用：本地文件类来源须为允许工作区内的相对路径（不含 ..、盘符、协议）；官方接口锁定固定官方地址（可省略）",
    )
    config: SourceConfigInput | None = Field(default=None, description="连接器白名单安全配置")
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)


class SourceEditBody(BaseModel):
    """编辑数据源请求：须带 expected_version 与 idempotency_key；省略字段保留原值，拒绝脱敏占位覆盖。"""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1, description=VERSION_DOC)
    idempotency_key: str = Field(min_length=1, max_length=128, description=KEY_DOC)
    operator: str = Field(min_length=1, max_length=100, description=OPERATOR_DOC)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    data_scope: str | None = Field(default=None, max_length=1000)
    auth_subject: str | None = Field(default=None, max_length=500)
    auth_record_ref: str | None = Field(default=None, max_length=200)
    clear_auth_record_ref: bool = Field(default=False, description="为 true 时清空 auth_record_ref")
    allowed_purposes: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None, max_length=20
    )
    usage_policy: UsagePolicy | None = Field(default=None)
    auth_note: str | None = Field(default=None, max_length=2000)
    rate_limit_per_hour: int | None = Field(default=None, ge=1, le=10000)
    endpoint_or_path: str | None = Field(
        default=None, max_length=500,
        description="省略或 null 保留原配置；提交新值时须通过安全引用与连接器绑定校验，拒绝脱敏占位符",
    )
    config: SourceConfigInput | None = Field(
        default=None,
        description="省略或 null 保留原配置；提交时按连接器白名单校验并合并更新非空键，拒绝脱敏占位符",
    )


class AdminSourceWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str
    kind: SourceWriteKind
    source_id: str
    operator: str
    recorded_at: str
    replayed: bool


class AdminSourceWriteResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    write: AdminSourceWrite
    source: AdminSourceDetail


# ---------------------------------------------------------------- 契约模型（只读设置摘要）


class ConnectorCatalogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector: str
    label: str
    access_modes: list[str]
    access_mode_labels: list[str]
    default_purpose: str
    path_types: list[str]
    credential_requirement: CredentialRequirement
    endpoint_fixed_modes: list[str]
    official_endpoint: str | None
    editable_config_keys: list[str]


class PurposeCatalogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str
    label: str


class UsagePolicyCatalogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy: UsagePolicy
    label: str


class FieldPermissionCatalogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str
    label: str
    self_disclosed_only: bool
    display_only: bool


class SettingsCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connectors: list[ConnectorCatalogItem]
    purposes: list[PurposeCatalogItem]
    usage_policies: list[UsagePolicyCatalogItem]
    field_permissions: list[FieldPermissionCatalogItem]


class SettingsSourcesSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    authorized: int
    missing_auth: int
    forbidden: int
    purpose_mismatch: int
    recorded_count: int
    live_count: int
    replay_only_blocked_count: int


class PlatformAuthOverview(BaseModel):
    """平台授权与验证矩阵条目：严格区分授权记录、凭据配置与平台实际验证。"""

    model_config = ConfigDict(extra="forbid")

    platform_id: str
    name: str
    integration_status: Literal["registered", "candidate"]
    connector: str | None
    data_content: str
    source_ids: list[str]
    source_count: int
    authorization_status: PlatformAuthStatus
    authorization_summary: str
    credential_requirement: CredentialRequirement
    credential_status: CredentialStatus
    credential_summary: str
    verification_status: VerificationStatus
    live_platform_verified: bool
    verification_summary: str
    next_step: str | None
    doc_url: str | None


class SettingsAnomaly(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    severity: AnomalySeverity
    target_kind: Literal["scheduler", "source", "scout"]
    target_id: str | None
    message: str


class SettingsSchedulerLoop(BaseModel):
    model_config = ConfigDict(extra="forbid")

    automatic: bool
    interval_seconds: int | None
    state: Literal["running", "disabled"]
    last_tick_at: str | None
    last_error: str | None
    note: str


class SettingsScheduleCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_scouts: int
    enabled_scouts: int
    configured_schedules: int
    schedule_enabled: int
    schedule_paused: int
    currently_running: int
    with_recent_anomalies: int


class SettingsScheduleConfig(BaseModel):
    """与 M4 ScheduleView 同形的计划配置，便于设置页直接复用 M4 编辑/暂停/恢复接口。"""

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


class SettingsScoutVersionRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: str
    version_num: int
    version_tag: str


class SettingsRecentScheduleRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: str
    trigger_kind: str
    planned_for: str
    started_at: str
    finished_at: str | None
    requests: int
    failed_steps: int
    failed_sources: list[str]
    note: str


class SettingsRecentCollectionRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: str
    trigger_kind: str
    data_class: str
    created_at: str
    started_at: str | None
    finished_at: str | None
    observed_at: str
    item_count: int
    error: str | None
    auth_status: str | None
    auth_reason: str | None


class SettingsM4ScheduleActions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    can_edit_schedule: bool
    can_pause: bool
    can_resume: bool
    schedule_endpoint: str
    pause_endpoint: str
    resume_endpoint: str


class SettingsScheduleItem(BaseModel):
    """单个 Scout 的调度汇总：计划启用、实际运行与数据新鲜度明确分列。"""

    model_config = ConfigDict(extra="forbid")

    scout_id: str
    name: str
    path_type: str
    scout_status: str
    source_id: str | None
    source_name: str | None
    source_authorization_status: str | None
    version: SettingsScoutVersionRef | None
    schedule_configured: bool
    schedule_enabled: bool | None = Field(description="计划启用状态；未配置定时计划时为 null")
    schedule_state: str | None
    actually_running: bool = Field(description="实际运行状态：存在运行中的调度或排队/运行中的采集任务时为 true")
    next_run_at: str | None
    schedule: SettingsScheduleConfig | None
    last_schedule_run: SettingsRecentScheduleRun | None
    last_collection_run: SettingsRecentCollectionRun | None
    freshness_status: ScheduleFreshnessStatus
    latest_succeeded_at: str | None
    latest_run_at: str | None
    backlog_videos: int
    anomalies: list[SettingsAnomaly]
    m4_actions: SettingsM4ScheduleActions


class SettingsSchedulesBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduler: SettingsSchedulerLoop
    counts: SettingsScheduleCounts
    items: list[SettingsScheduleItem]


class ServiceLivenessView(BaseModel):
    """服务存活维度：仅证明当前本地 API 进程已响应；不主动探测旧入口，无证据不推断在线。"""

    model_config = ConfigDict(extra="forbid")

    api_status: Literal["ok"]
    api_version: Literal["v1"]
    legacy_url: str
    legacy_status: Literal["unknown"]
    legacy_note: str
    checked_at: str


class WorkbenchBoundaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["admin"]
    write_enabled: bool
    writer_lock_held: bool
    replay_only: bool
    real_frozen_configured: bool
    real_frozen_batch_count: int
    data_scope_note: str


class DataFreshnessView(BaseModel):
    """数据新鲜度维度：仅取工作台已有运行与配置时间戳，与服务存活、计划启用互不混淆。"""

    model_config = ConfigDict(extra="forbid")

    status: Literal["has_data", "no_runs_yet"]
    latest_collection_run_at: str | None
    latest_succeeded_collection_at: str | None
    latest_schedule_run_at: str | None
    latest_succeeded_schedule_at: str | None
    latest_source_updated_at: str | None
    note: str


class ExternalPlatformHealthView(BaseModel):
    """外部平台连通性维度：设置接口永不发外联探测，缺历史实测证据一律不推断在线。"""

    model_config = ConfigDict(extra="forbid")

    live_probe_performed: Literal[False]
    summary_status: Literal["not_probed_online"]
    sources_total: int
    sources_authorized: int
    sources_missing_auth: int
    sources_forbidden: int
    sources_with_live_evidence: int
    sources_unknown_verification: int
    note: str


class HealthAnomaliesView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_anomalies: int
    failed_collection_runs: int
    blocked_collection_runs: int
    failed_or_partial_schedule_runs: int
    interrupted_schedule_runs: int
    items: list[SettingsAnomaly]


class SettingsHealthBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: ServiceLivenessView
    workbench: WorkbenchBoundaryView
    data_freshness: DataFreshnessView
    external_platforms: ExternalPlatformHealthView
    anomalies: HealthAnomaliesView


class AdminSettingsData(BaseModel):
    """GET /api/v1/admin/settings 完整只读设置摘要。"""

    model_config = ConfigDict(extra="forbid")

    source_kind: Literal["workbench"]
    replay_only: bool
    side_effect_notice: str
    catalog: SettingsCatalog
    sources_summary: SettingsSourcesSummary
    platforms: list[PlatformAuthOverview]
    schedules: SettingsSchedulesBlock
    health: SettingsHealthBlock


# ---------------------------------------------------------------- 脱敏与校验工具


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
        is not None
    )


def _redact_kv_pairs(raw: str) -> tuple[str, bool]:
    """对 URL 查询串或片段参数段中的敏感键值对脱敏，保留原始分隔符（& / ;）。"""

    if not raw:
        return raw, False
    changed = False
    tokens = re.split(r"([&;])", raw)
    out: list[str] = []
    for idx, token in enumerate(tokens):
        if idx % 2 == 1:
            out.append(token)
            continue
        if "=" in token:
            k, v = token.split("=", 1)
            if k.strip().lower() in _SENSITIVE_QUERY_KEYS and v != "":
                if v != "[已脱敏]":
                    changed = True
                out.append(f"{k}=[已脱敏]")
                continue
        out.append(token)
    return "".join(out), changed


def _redact_fragment(fragment: str) -> tuple[str, bool]:
    """对 URL fragment（含 #access_token=abc123 与 #/cb?access_token=abc123）进行脱敏。"""

    if not fragment:
        return fragment, False
    changed = False
    if "?" in fragment:
        head, tail = fragment.split("?", 1)
        clean_head, c1 = _redact_kv_pairs(head)
        clean_tail, c2 = _redact_kv_pairs(tail)
        res = f"{clean_head}?{clean_tail}"
        changed = c1 or c2
    else:
        res, changed = _redact_kv_pairs(fragment)
    res2 = _redact_sensitive_kv(res)
    if res2 != res:
        res = res2
        changed = True
    res3 = _SECRET_VALUE_RE.sub("[REDACTED]", res)
    if res3 != res:
        res = res3
        changed = True
    return res, changed


def _fragment_has_sensitive(fragment: str) -> bool:
    if not fragment:
        return False
    segments = fragment.split("?", 1) if "?" in fragment else [fragment]
    for seg in segments:
        for part in re.split(r"[&;]", seg):
            if "=" in part:
                k, v = part.split("=", 1)
                if k.strip().lower() in _SENSITIVE_QUERY_KEYS and v.strip() != "":
                    return True
    if _SECRET_VALUE_RE.search(fragment):
        return True
    if _SENSITIVE_KV_RE.search(fragment):
        return True
    return False


def _redact_sensitive_kv(text: str) -> str:
    """对自由文本中的敏感键值对（如 access_token=abc123、api_key: xxx）脱敏，保持幂等。"""

    def repl_kv(match: re.Match) -> str:
        val = match.group("val")
        unquoted = val.strip("\"'")
        if _MASK_TOKEN_RE.fullmatch(unquoted):
            return match.group(0)
        quote = val[0] if (len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"')) else ""
        masked = f"{quote}[已脱敏]{quote}" if quote else "[已脱敏]"
        return f"{match.group('prefix')}{match.group('key')}{match.group('quote1') or ''}{match.group('sep')}{masked}"

    def repl_short(match: re.Match) -> str:
        val = match.group("val")
        if _MASK_TOKEN_RE.fullmatch(val):
            return match.group(0)
        return f"{match.group('sep')}{match.group('key')}=[已脱敏]"

    out = _SENSITIVE_KV_RE.sub(repl_kv, text)
    out = _FRAG_OR_QUERY_SHORT_KV_RE.sub(repl_short, out)
    return out


def _redact_url(raw: str) -> str:
    """对文本中出现的 URL 剥离 userinfo、敏感查询参数与敏感片段（#access_token=...）。"""

    try:
        parts = urlsplit(raw)
    except ValueError:
        return "[已脱敏]"
    if parts.scheme.lower() == "file":
        return "[路径]"
    changed = False
    netloc = parts.netloc
    if parts.username is not None or parts.password is not None:
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port is not None else ""
        netloc = f"[已脱敏]@{host}{port}"
        changed = True
    query = parts.query
    if query:
        clean_query, q_changed = _redact_kv_pairs(query)
        if q_changed:
            query = clean_query
            changed = True
    fragment = parts.fragment
    if fragment:
        clean_fragment, f_changed = _redact_fragment(fragment)
        if f_changed:
            fragment = clean_fragment
            changed = True
    if not changed:
        return raw
    base = f"{parts.scheme}://{netloc}{parts.path}"
    if query:
        base += f"?{query}"
    if fragment:
        base += f"#{fragment}"
    return base


def _iter_root_strings(roots: tuple[Path, ...]) -> list[str]:
    seen: list[str] = []
    for root in (*roots, Path(tempfile.gettempdir()), Path("/private" + tempfile.gettempdir())):
        try:
            r = str(root.resolve())
        except OSError:
            r = str(root)
        if not r or r == "/":
            continue
        if r not in seen:
            seen.append(r)
        if r.startswith("/private"):
            short = r[len("/private"):]
            if short and short != "/" and short not in seen:
                seen.append(short)
    # 优先替换更长的根路径，避免短前缀先截断
    seen.sort(key=len, reverse=True)
    return seen


def _contains_absolute_path(value: str, *, roots: tuple[Path, ...] = ()) -> bool:
    if not value:
        return False
    for r in _iter_root_strings(roots):
        if r in value:
            return True
    if _KNOWN_ROOT_ABS_PATH_RE.search(value):
        return True
    if _GENERIC_POSIX_ABS_PATH_RE.search(value):
        return True
    return False


def sanitize_text(text: str | None, *, roots: tuple[Path, ...] = ()) -> str:
    """统一脱敏：去除工作区/临时目录/本机绝对路径、URL 凭据与敏感查询/片段、敏感键值及常见密钥形态。"""

    out = str(text or "")
    if not out:
        return ""
    for r in _iter_root_strings(roots):
        out = out.replace(r, "[路径]")
    out = _URL_IN_TEXT_RE.sub(lambda m: _redact_url(m.group(0)), out)
    out = _SECRET_VALUE_RE.sub("[REDACTED]", out)
    out = _redact_sensitive_kv(out)
    out = _KNOWN_ROOT_ABS_PATH_RE.sub("[路径]", out)
    out = _GENERIC_POSIX_ABS_PATH_RE.sub("[路径]", out)
    out = admin.sanitize(out)
    return out


def _contains_masked_placeholder(value: str) -> bool:
    return bool(_MASK_TOKEN_RE.search(value))


def _contains_secret_or_cred_url(value: str) -> str | None:
    """检查字符串中是否携带含凭据/敏感片段 URL、file://、敏感键值或明文密钥形态；命中返回错误码。"""

    if not value:
        return None
    for match in _URL_IN_TEXT_RE.finditer(value):
        token = match.group(0)
        try:
            parts = urlsplit(token)
        except ValueError:
            return "credential_in_url_not_allowed"
        if parts.scheme.lower() == "file":
            return "config_path_not_allowed"
        if parts.username is not None or parts.password is not None:
            return "credential_in_url_not_allowed"
        if parts.query:
            for k, v in parse_qsl(parts.query, keep_blank_values=True):
                if k.strip().lower() in _SENSITIVE_QUERY_KEYS and v.strip() != "":
                    return "credential_in_url_not_allowed"
        if parts.fragment and _fragment_has_sensitive(parts.fragment):
            return "credential_in_url_not_allowed"
    if _SECRET_VALUE_RE.search(value):
        return "secret_not_allowed"
    if _SENSITIVE_KV_RE.search(value) or _FRAG_OR_QUERY_SHORT_KV_RE.search(value):
        return "secret_not_allowed"
    return None


def _reject_unsafe_text(value: str, *, field_label: str, roots: tuple[Path, ...] = ()) -> None:
    """检查文本字段：禁止空字节、脱敏占位符、含凭据/敏感片段 URL、file://、敏感键值、明文密钥与绝对路径。错误文案绝不回显原值。"""

    if "\x00" in value:
        raise AdminError(422, "invalid_parameter", f"{field_label}包含非法空字节")
    if _contains_masked_placeholder(value):
        raise AdminError(
            422,
            "masked_placeholder_not_allowed",
            f"{field_label}包含脱敏占位文本，禁止覆盖原配置；如需保留原值请省略该字段，如需修改请填写合法安全值",
        )
    err = _contains_secret_or_cred_url(value)
    if err == "credential_in_url_not_allowed":
        raise AdminError(422, err, f"{field_label}禁止包含带账号密码、敏感查询参数或敏感片段的 URL")
    if err == "config_path_not_allowed":
        raise AdminError(422, err, f"{field_label}禁止包含本地 file:// 路径引用")
    if err == "secret_not_allowed":
        raise AdminError(422, err, f"{field_label}禁止包含明文密钥、令牌或敏感键值对；密钥仅经服务端受信配置提供")
    if _contains_absolute_path(value, roots=roots):
        raise AdminError(422, "config_path_not_allowed", f"{field_label}禁止包含本机绝对路径")


def _validate_safe_relative_ref(raw: str, *, project_dir: Path, extra_roots: tuple[Path, ...],
                                field_label: str, expect_dir: bool = False) -> str:
    """校验允许工作区内的安全相对路径引用：拒绝绝对路径、..、盘符、~、协议头、脱敏占位与越界符号链接。"""

    given = raw.strip()
    if not given:
        raise AdminError(422, "invalid_parameter", f"{field_label}不能为空")
    _reject_unsafe_text(given, field_label=field_label, roots=(project_dir, *extra_roots))
    if (
        given.startswith(("/", "\\", "~"))
        or "\\" in given
        or _WINDOWS_DRIVE_RE.match(given)
        or _URL_SCHEME_RE.match(given)
    ):
        raise AdminError(
            422,
            "config_path_not_allowed",
            f"{field_label}只接受允许工作区内的相对路径引用，禁止任意本机绝对路径或协议地址",
        )
    parts = Path(given).parts
    if not parts or any(p in ("..", "") for p in parts):
        raise AdminError(
            422,
            "config_path_not_allowed",
            f"{field_label}不允许包含上级目录跳转（..）或非法路径段",
        )
    try:
        resolved = wb_mod.resolve_project_file(project_dir, given, extra_roots)
    except wb_mod.WorkbenchError:
        raise AdminError(
            422,
            "path_outside_allowed_dir",
            f"{field_label}解析后超出允许工作区目录范围，已拒绝保存",
        ) from None
    if expect_dir:
        if resolved.exists() and not resolved.is_dir():
            raise AdminError(422, "invalid_parameter", f"{field_label}必须指向目录引用")
    else:
        if resolved.exists() and resolved.is_dir():
            raise AdminError(422, "invalid_parameter", f"{field_label}必须指向文件引用，不能指向目录")
    return given


def _validate_https_url_no_creds(raw: str, *, field_label: str, roots: tuple[Path, ...] = ()) -> str:
    given = raw.strip()
    if not given:
        raise AdminError(422, "invalid_parameter", f"{field_label}不能为空")
    _reject_unsafe_text(given, field_label=field_label, roots=roots)
    try:
        parts = urlsplit(given)
        _ = parts.port
    except ValueError:
        raise AdminError(422, "invalid_parameter", f"{field_label}不是合法的 HTTPS 地址") from None
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise AdminError(422, "invalid_parameter", f"{field_label}必须是官方 HTTPS 地址")
    if parts.username is not None or parts.password is not None:
        raise AdminError(422, "credential_in_url_not_allowed", f"{field_label}禁止包含凭据")
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        if k.strip().lower() in _SENSITIVE_QUERY_KEYS and v.strip() != "":
            raise AdminError(422, "credential_in_url_not_allowed", f"{field_label}查询参数禁止包含密钥或令牌")
    if parts.fragment and _fragment_has_sensitive(parts.fragment):
        raise AdminError(422, "credential_in_url_not_allowed", f"{field_label}URL 片段禁止包含密钥或令牌")
    return given


def _connector_path_types(connector_id: str) -> list[str]:
    if connector_id == find_tender.CONNECTOR:
        return ["procurement"]
    if connector_id in cfg_mod.CREATOR_CONNECTORS:
        return ["creator"]
    if connector_id == "stackexchange-forum":
        return ["forum"]
    return []


def _connector_credential_requirement(connector_id: str) -> CredentialRequirement:
    if connector_id == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        return "server_api_key_file"
    return "none"


def _connector_editable_keys(connector_id: str, access_mode: str) -> list[str]:
    if connector_id == find_tender.CONNECTOR and access_mode == "api":
        return list(_FIND_TENDER_API_CONFIG_KEYS)
    if connector_id == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
        return list(_CREATOR_DISCOVERY_CONFIG_KEYS)
    if connector_id == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        return list(_YOUTUBE_CONFIG_KEYS)
    if connector_id == "stackexchange-forum":
        return list(_FORUM_CONFIG_KEYS)
    return []


def _endpoint_is_fixed(connector_id: str, access_mode: str) -> bool:
    return (
        connector_id == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR
        or (connector_id == find_tender.CONNECTOR and access_mode == "api")
    )


def _official_endpoint(connector_id: str, access_mode: str | None = None) -> str | None:
    if connector_id == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        return yt_discovery.OFFICIAL_BASE_URL
    if connector_id == find_tender.CONNECTOR and (access_mode is None or access_mode == "api"):
        return find_tender.API_URL
    return None


def _endpoint_hint(connector_id: str, access_mode: str) -> str:
    if connector_id == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        return f"锁定官方只读端点 {yt_discovery.OFFICIAL_BASE_URL}，不可改为自定义地址或凭据路径"
    if connector_id == find_tender.CONNECTOR and access_mode == "api":
        return f"锁定英国公共采购官方接口 {find_tender.API_URL}，不可改为自定义地址"
    if access_mode in wb_mod.FILE_ACCESS_MODES:
        return "须填写允许工作区内的安全相对路径（如 fixtures/...），禁止绝对路径、.. 与协议头"
    return "须填写官方 HTTPS 地址，禁止账号密码、敏感查询参数与本机路径"


def _source_config_view(connector_id: str, raw_config: dict, *, roots: tuple[Path, ...]) -> tuple[dict, list[str]]:
    """把库内 config_json 投影为严格白名单视图，剔除一切凭据键并记录发生脱敏的字段。"""

    cfg = raw_config if isinstance(raw_config, dict) else {}
    masked: list[str] = []
    out: dict = {
        "stages": None,
        "page_size": None,
        "max_window_minutes": None,
        "default_preview_window_minutes": None,
        "platform": None,
        "field_permissions": None,
        "mode": None,
        "site": None,
        "url": None,
        "keywords": None,
        "window_days": None,
        "min_interval_seconds": None,
        "max_pages": None,
        "pagesize": None,
        "cache_seconds": None,
        "quota_retry_seconds": None,
        "replay_dir": None,
    }
    for key in cfg:
        if str(key).strip().lower() in _EXTRA_CREDENTIAL_KEYS:
            masked.append(f"config.{key}")

    if connector_id == find_tender.CONNECTOR:
        stages = cfg.get("stages")
        if stages in find_tender.STAGES:
            out["stages"] = stages
        for int_key in ("page_size", "max_window_minutes", "default_preview_window_minutes"):
            if isinstance(cfg.get(int_key), int) and not isinstance(cfg.get(int_key), bool):
                out[int_key] = cfg[int_key]
    elif connector_id == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
        raw_plat = str(cfg.get("platform") or "").strip().lower()
        clean_plat = sanitize_text(raw_plat, roots=roots) if raw_plat else ""
        if raw_plat and clean_plat != raw_plat:
            masked.append("config.platform")
        out["platform"] = clean_plat or None
        raw_perms = cfg.get("field_permissions") if isinstance(cfg.get("field_permissions"), dict) else {}
        out["field_permissions"] = {
            f: ("granted" if raw_perms.get(f) == discovery.GRANTED else "not_granted")
            for f in discovery.PERMISSION_FIELDS
        }
    elif connector_id == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
        out["platform"] = "youtube"
    elif connector_id == "stackexchange-forum":
        for str_key in ("mode", "site", "url", "replay_dir"):
            if cfg.get(str_key) is not None:
                raw_val = str(cfg[str_key])
                clean = sanitize_text(raw_val, roots=roots)
                if clean != raw_val:
                    masked.append(f"config.{str_key}")
                out[str_key] = clean
        if isinstance(cfg.get("keywords"), list):
            clean_kws = []
            for kw in cfg["keywords"]:
                raw_kw = str(kw)
                c = sanitize_text(raw_kw, roots=roots)
                if c != raw_kw and "config.keywords" not in masked:
                    masked.append("config.keywords")
                clean_kws.append(c)
            out["keywords"] = clean_kws
        for int_key in ("window_days", "min_interval_seconds", "max_pages", "pagesize", "cache_seconds", "quota_retry_seconds"):
            if isinstance(cfg.get(int_key), int) and not isinstance(cfg.get(int_key), bool):
                out[int_key] = cfg[int_key]
    return out, masked


class _Replay(Exception):
    def __init__(self, row: dict) -> None:
        super().__init__("replay")
        self.row = row


_SOURCE_CONFIG_DIGEST_COLUMNS = (
    "name",
    "connector",
    "access_mode",
    "description",
    "data_scope",
    "auth_subject",
    "allowed_purposes",
    "usage_policy",
    "auth_note",
    "rate_limit_per_hour",
    "endpoint_or_path",
    "config_json",
    "status",
)


def _source_config_digest(row: sqlite3.Row | dict) -> str:
    """对 sources 配置列计算确定性摘要，显式排除 last_run_at / last_result_summary 等运行结果列。"""

    values: dict[str, object] = {}
    for col in _SOURCE_CONFIG_DIGEST_COLUMNS:
        raw = row[col]
        if col in ("allowed_purposes", "config_json"):
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    pass
            values[col] = raw
        else:
            values[col] = raw
    canonical = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _effective_version(source_row: sqlite3.Row | dict, meta_row: sqlite3.Row | dict | None) -> int:
    """结合伴随表 version 与离线配置摘要兜底，返回当前生效版本（只读安全、零写入）。"""

    if meta_row is None:
        return 1
    version = int(meta_row["version"] or 1)
    stored_digest = str(meta_row["source_digest"] or "") if "source_digest" in meta_row.keys() else ""
    if stored_digest and stored_digest != _source_config_digest(source_row):
        return version + 1
    return version


# ---------------------------------------------------------------- SettingsCenter


class SettingsCenter:
    """系统设置与数据源配置中心（共享 M4 管理工作台，写操作原子且幂等，读操作严格 ?mode=ro）。"""

    SCHEMA = (
        "CREATE TABLE IF NOT EXISTS admin_source_meta ("
        "source_id TEXT PRIMARY KEY, version INTEGER NOT NULL DEFAULT 1, "
        "auth_record_ref TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL, "
        "updated_by TEXT NOT NULL DEFAULT '', source_digest TEXT NOT NULL DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS admin_source_writes ("
        "scope TEXT NOT NULL, idem_key TEXT NOT NULL, digest TEXT NOT NULL, "
        "source_id TEXT NOT NULL, kind TEXT NOT NULL, record_id TEXT NOT NULL, "
        "operator TEXT NOT NULL, recorded_at TEXT NOT NULL, "
        "PRIMARY KEY (scope, idem_key))",
    )
    # 仅跟踪 sources 配置与授权列变更（含旧 WorkbenchStore.update_source 同秒变更），
    # 显式排除 last_run_at / last_result_summary，绝不影响运行结果写入或误触发 409。
    VERSION_TRIGGER_NAME = "trg_admin_source_meta_bump"
    VERSION_TRIGGER_SQL = (
        f"DROP TRIGGER IF EXISTS {VERSION_TRIGGER_NAME}",
        f"""
        CREATE TRIGGER {VERSION_TRIGGER_NAME}
        AFTER UPDATE OF name, connector, access_mode, description, data_scope,
            auth_subject, allowed_purposes, usage_policy, auth_note,
            rate_limit_per_hour, endpoint_or_path, config_json, status, updated_at
        ON sources
        WHEN (
            NEW.name IS NOT OLD.name
            OR NEW.connector IS NOT OLD.connector
            OR NEW.access_mode IS NOT OLD.access_mode
            OR NEW.description IS NOT OLD.description
            OR NEW.data_scope IS NOT OLD.data_scope
            OR NEW.auth_subject IS NOT OLD.auth_subject
            OR NEW.allowed_purposes IS NOT OLD.allowed_purposes
            OR NEW.usage_policy IS NOT OLD.usage_policy
            OR NEW.auth_note IS NOT OLD.auth_note
            OR NEW.rate_limit_per_hour IS NOT OLD.rate_limit_per_hour
            OR NEW.endpoint_or_path IS NOT OLD.endpoint_or_path
            OR NEW.config_json IS NOT OLD.config_json
            OR NEW.status IS NOT OLD.status
            OR NEW.updated_at IS NOT OLD.updated_at
        )
        BEGIN
            INSERT OR IGNORE INTO admin_source_meta (
                source_id, version, auth_record_ref, updated_at, updated_by, source_digest
            ) VALUES (NEW.source_id, 1, '', NEW.updated_at, '', '');
            UPDATE admin_source_meta
            SET version = version + 1,
                updated_at = NEW.updated_at,
                updated_by = '',
                source_digest = ''
            WHERE source_id = NEW.source_id;
        END
        """,
    )

    def __init__(self, admin_owner: admin.Admin) -> None:
        self._admin = admin_owner
        self.wb = admin_owner.wb
        self.schedule = admin_owner.schedule
        with contextlib.closing(self._connect_rw()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for stmt in self.SCHEMA:
                conn.execute(stmt)
            # 兼顾旧库迁移：M9-A1 旧表补 source_digest 列
            meta_cols = {r[1] for r in conn.execute("PRAGMA table_info(admin_source_meta)").fetchall()}
            if "source_digest" not in meta_cols:
                conn.execute("ALTER TABLE admin_source_meta ADD COLUMN source_digest TEXT NOT NULL DEFAULT ''")
            # 离线/旧库漂移兜底：如重启间隙在无触发器环境下修改过 sources 配置，立即推进版本
            if _has_table(conn, "sources"):
                src_by_id = {
                    r["source_id"]: r
                    for r in conn.execute("SELECT * FROM sources").fetchall()
                }
                for m in conn.execute("SELECT source_id, version, source_digest FROM admin_source_meta").fetchall():
                    stored = str(m["source_digest"] or "")
                    src_row = src_by_id.get(m["source_id"])
                    if stored and src_row is not None and stored != _source_config_digest(src_row):
                        conn.execute(
                            "UPDATE admin_source_meta "
                            "SET version = version + 1, updated_at = ?, updated_by = '', source_digest = '' "
                            "WHERE source_id = ?",
                            (src_row["updated_at"], m["source_id"]),
                        )
                for stmt in self.VERSION_TRIGGER_SQL:
                    conn.execute(stmt)
            conn.commit()

    def _connect_ro(self) -> sqlite3.Connection:
        uri = f"{self.wb.db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _connect_rw(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.wb.db_path.resolve()), timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    @property
    def _roots(self) -> tuple[Path, ...]:
        return (self.wb.project_dir, *self.wb.extra_roots)

    @staticmethod
    def _scope(source_id: str = "") -> str:
        return f"{admin.ADMIN_PREFIX}/sources{('/' + source_id) if source_id else ''}"

    @staticmethod
    def _new_record_id() -> str:
        return "swr-" + uuid.uuid4().hex[:12]

    # ------------------------------------------------------------ 只读辅助（均在 ?mode=ro 连接内运行）

    def _decode_source_row(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            d["allowed_purposes"] = json.loads(d["allowed_purposes"]) if d.get("allowed_purposes") else []
        except ValueError:
            d["allowed_purposes"] = []
        try:
            d["config"] = json.loads(d["config_json"]) if d.get("config_json") else {}
        except ValueError:
            d["config"] = {}
        return d

    def _load_sources_and_meta(self, conn: sqlite3.Connection) -> tuple[list[dict], dict[str, dict]]:
        rows = conn.execute("SELECT * FROM sources ORDER BY created_at ASC, source_id ASC").fetchall()
        sources = [self._decode_source_row(r) for r in rows]
        meta: dict[str, dict] = {}
        if _has_table(conn, "admin_source_meta"):
            for m in conn.execute("SELECT * FROM admin_source_meta").fetchall():
                meta[m["source_id"]] = dict(m)
        return sources, meta

    def _rate_limit_snapshot(self, conn: sqlite3.Connection, source: dict) -> dict:
        limit = int(source.get("rate_limit_per_hour") or 0)
        cutoff = ocds.format_utc(datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1))
        used = 0
        if _has_table(conn, "source_requests"):
            used = int(
                conn.execute(
                    "SELECT COUNT(*) FROM source_requests WHERE source_id = ? AND requested_at >= ?",
                    (source["source_id"], cutoff),
                ).fetchone()[0]
            )
        remaining = max(0, limit - used)
        allowed_now = used < limit
        return {
            "limit_per_hour": limit,
            "used_last_hour": used,
            "remaining_last_hour": remaining,
            "allowed_now": allowed_now,
            "reason": f"近 1 小时已调用 {used}/{limit} 次" + ("" if allowed_now else "（已达每小时限频上限）"),
        }

    def _load_scouts_and_schedules(self, conn: sqlite3.Connection) -> tuple[list[dict], dict[str, list[dict]], dict[str, dict]]:
        scouts = [dict(r) for r in conn.execute("SELECT * FROM scouts ORDER BY scout_id ASC").fetchall()]
        versions_by_scout: dict[str, list[dict]] = {}
        for row in conn.execute("SELECT * FROM scout_versions ORDER BY version_num DESC").fetchall():
            item = dict(row)
            try:
                item["config"] = json.loads(item["config_json"]) if item.get("config_json") else {}
            except ValueError:
                item["config"] = {}
            versions_by_scout.setdefault(item["scout_id"], []).append(item)
        schedules_by_scout: dict[str, dict] = {}
        if _has_table(conn, "scout_schedules"):
            for row in conn.execute("SELECT * FROM scout_schedules").fetchall():
                schedules_by_scout[row["scout_id"]] = dict(row)
        return scouts, versions_by_scout, schedules_by_scout

    def _affected_scouts_map(
        self,
        scouts: list[dict],
        versions_by_scout: dict[str, list[dict]],
        schedules_by_scout: dict[str, dict],
    ) -> dict[str, list[dict]]:
        by_source: dict[str, list[dict]] = {}
        for sc in scouts:
            sid = sc["scout_id"]
            versions = versions_by_scout.get(sid, [])
            sched = schedules_by_scout.get(sid)
            latest_vid = sc.get("latest_version_id")
            active_vid = sc.get("active_version_id")
            sched_vid = sched["version_id"] if sched else None
            per_source: dict[str, dict] = {}
            for ver in versions:
                src_cfg = (ver.get("config") or {}).get("source") or {}
                src_id = str(src_cfg.get("source_id") or "").strip()
                if not src_id:
                    continue
                entry = per_source.setdefault(
                    src_id,
                    {
                        "scout_id": sid,
                        "name": sanitize_text(sc["name"], roots=self._roots),
                        "path_type": sc["path_type"],
                        "scout_status": sc["status"],
                        "uses_in_latest": False,
                        "uses_in_active": False,
                        "uses_in_schedule": False,
                        "matched_versions": 0,
                        "configured_purpose": None,
                        "schedule_enabled": None if sched is None else bool(sched["enabled"]),
                        "schedule_state": sched["state"] if sched is not None else None,
                        "next_run_at": (sched["next_run_at"] or None) if sched is not None else None,
                    },
                )
                entry["matched_versions"] += 1
                purpose = str(src_cfg.get("purpose") or "").strip() or None
                if ver["version_id"] == latest_vid:
                    entry["uses_in_latest"] = True
                    entry["configured_purpose"] = purpose
                if ver["version_id"] == active_vid:
                    entry["uses_in_active"] = True
                    if entry["configured_purpose"] is None:
                        entry["configured_purpose"] = purpose
                if sched_vid and ver["version_id"] == sched_vid:
                    entry["uses_in_schedule"] = True
                if entry["configured_purpose"] is None and purpose is not None:
                    entry["configured_purpose"] = purpose
            for src_id, ref in per_source.items():
                by_source.setdefault(src_id, []).append(ref)
        for refs in by_source.values():
            refs.sort(key=lambda r: r["scout_id"])
        return by_source

    def _source_runs_map(self, conn: sqlite3.Connection) -> dict[str, list[dict]]:
        by_source: dict[str, list[dict]] = {}
        if not _has_table(conn, "runs"):
            return by_source
        rows = conn.execute(
            "SELECT run_id, source_id, status, data_class, ingest_channel, created_at, started_at, "
            "finished_at, observed_at, error_message, auth_check_json "
            "FROM runs ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        for row in rows:
            item = dict(row)
            by_source.setdefault(item["source_id"], []).append(item)
        return by_source

    def _authorization_state(self, source: dict, meta_row: dict | None) -> tuple[dict, list[dict], list[str]]:
        spec = wb_mod.CONNECTORS.get(source["connector"])
        default_purpose = spec["default_purpose"] if spec else (
            (source.get("allowed_purposes") or ["procurement_scouting"])[0]
        )
        auth = wb_mod.check_source_authorization(source, default_purpose)
        replay_block = self.wb.replay_block(source)

        masked: list[str] = []
        raw_subject = str(source.get("auth_subject") or "")
        clean_subject = sanitize_text(raw_subject, roots=self._roots)
        if clean_subject != raw_subject:
            masked.append("auth_subject")
        raw_note = str(source.get("auth_note") or "")
        clean_note = sanitize_text(raw_note, roots=self._roots)
        if clean_note != raw_note:
            masked.append("auth_note")
        raw_ref = str((meta_row or {}).get("auth_record_ref") or "")
        clean_ref = sanitize_text(raw_ref, roots=self._roots) if raw_ref else ""
        if raw_ref and clean_ref != raw_ref:
            masked.append("auth_record_ref")

        next_step: str | None = None
        if auth["status"] == "forbidden":
            next_step = "该数据源当前策略为禁止采集，采集前会直接阻断；确认合规后再调整用途策略并补充授权依据。"
        elif auth["status"] == "missing_auth":
            next_step = "请补充授权对象/许可依据与授权记录引用，核实合规后再将策略设为允许采集。"
        elif auth["status"] == "purpose_mismatch":
            purpose_label = wb_mod.PURPOSES.get(default_purpose, default_purpose)
            next_step = f"请在允许用途中勾选「{purpose_label}」（{default_purpose}）后再使用该来源。"
        elif replay_block is not None:
            next_step = "当前管理工作台处于回放隔离模式（replay_only=true），在线来源会在联网前阻断；离线验证请选用录制回放来源。"

        purpose_checks: list[dict] = []
        allowed_set = set(source.get("allowed_purposes") or [])
        for pk, pl in wb_mod.PURPOSES.items():
            check = wb_mod.check_source_authorization(source, pk)
            purpose_checks.append({
                "purpose": pk,
                "label": pl,
                "configured": pk in allowed_set,
                "allowed": bool(check["allowed"]),
                "status": check["status"],
                "reason": sanitize_text(check["reason"], roots=self._roots),
            })

        state = {
            "usage_policy": source["usage_policy"],
            "usage_policy_label": wb_mod.USAGE_POLICY_LABELS.get(source["usage_policy"], source["usage_policy"]),
            "status": auth["status"],
            "allowed": bool(auth["allowed"]),
            "pre_collection_intercept": not bool(auth["allowed"]),
            "checked_purpose": default_purpose,
            "checked_purpose_label": wb_mod.PURPOSES.get(default_purpose, default_purpose),
            "auth_subject": clean_subject,
            "auth_record_ref": clean_ref or None,
            "allowed_purposes": list(source.get("allowed_purposes") or []),
            "allowed_purpose_labels": [wb_mod.PURPOSES.get(p, p) for p in (source.get("allowed_purposes") or [])],
            "auth_note": clean_note,
            "reason": sanitize_text(auth["reason"], roots=self._roots),
            "next_step": next_step,
            "replay_only_blocked": replay_block is not None,
            "replay_only_reason": sanitize_text(replay_block["reason"], roots=self._roots) if replay_block else None,
        }
        return state, purpose_checks, masked

    def _credential_state(self, connector_id: str) -> dict:
        req = _connector_credential_requirement(connector_id)
        if req == "none":
            return {
                "requirement": "none",
                "status": "not_required",
                "accepts_api_input": False,
                "reason": "该连接器为公开接口或本地授权文件，无需服务端密钥。",
                "next_step": None,
            }
        kstat = yt_discovery.key_status(getattr(self.wb, "youtube_api_key_file", None))
        if kstat.get("configured"):
            return {
                "requirement": "server_api_key_file",
                "status": "configured",
                "accepts_api_input": False,
                "reason": "服务端已配置受信只读密钥文件（仅完成本地格式校验，未向平台发在线验证请求）。",
                "next_step": None,
            }
        return {
            "requirement": "server_api_key_file",
            "status": "not_configured",
            "accepts_api_input": False,
            "reason": sanitize_text(kstat.get("reason") or "服务端未配置 YouTube API 密钥", roots=self._roots),
            "next_step": (
                f"请在服务端通过启动参数 --youtube-api-key-file 或环境变量 {yt_discovery.KEY_FILE_ENV} "
                "配置只读密钥文件；管理接口不接收明文密钥或本机密钥路径。"
            ),
        }

    def _verification_state(
        self,
        source: dict,
        auth_state: dict,
        source_runs: list[dict],
    ) -> dict:
        """基于工作台已有运行证据计算验证状态，绝不联网探活、绝不把已授权或已配凭据视为已通。"""

        if auth_state["status"] == "forbidden":
            return {
                "status": "blocked",
                "status_label": VERIFICATION_LABELS["blocked"],
                "live_platform_verified": False,
                "evidence_run_id": None,
                "evidence_at": None,
                "evidence_data_class": None,
                "last_error": None,
                "note": "用途策略为禁止采集，采集前直接阻断，未进行任何平台验证。",
            }
        if auth_state["status"] in ("missing_auth", "purpose_mismatch"):
            return {
                "status": "pending_authorization",
                "status_label": VERIFICATION_LABELS["pending_authorization"],
                "live_platform_verified": False,
                "evidence_run_id": None,
                "evidence_at": None,
                "evidence_data_class": None,
                "last_error": None,
                "note": "缺少有效授权或允许用途，采集前直接阻断，当前为待授权状态，未视为已通。",
            }

        is_recorded = wb_mod.source_is_recorded(source)
        if not source_runs:
            note = (
                "尚无本地样本运行记录：未知，未视为已通；读取设置不会触发探测。"
                if is_recorded
                else "尚无平台实际运行证据：未知，未视为已通；读取设置不会向外部平台发起探活请求。"
            )
            return {
                "status": "unknown",
                "status_label": VERIFICATION_LABELS["unknown"],
                "live_platform_verified": False,
                "evidence_run_id": None,
                "evidence_at": None,
                "evidence_data_class": None,
                "last_error": None,
                "note": note,
            }

        latest = source_runs[0]
        if not is_recorded:
            # 仅真实/运营在线成功运行才计为历史平台验证证据
            live_ok = next(
                (r for r in source_runs if r["status"] == "succeeded" and r["data_class"] in ("real", "operational")),
                None,
            )
            if latest["status"] == "succeeded" and latest["data_class"] in ("real", "operational"):
                return {
                    "status": "verified_historical",
                    "status_label": VERIFICATION_LABELS["verified_historical"],
                    "live_platform_verified": True,
                    "evidence_run_id": latest["run_id"],
                    "evidence_at": latest.get("finished_at") or latest.get("observed_at"),
                    "evidence_data_class": latest["data_class"],
                    "last_error": None,
                    "note": "存在历史在线运行成功记录（仅代表该时刻曾成功，读取设置未实时探活）。",
                }
            if latest["status"] == "failed":
                return {
                    "status": "last_run_failed",
                    "status_label": VERIFICATION_LABELS["last_run_failed"],
                    "live_platform_verified": False,
                    "evidence_run_id": latest["run_id"],
                    "evidence_at": latest.get("finished_at") or latest.get("created_at"),
                    "evidence_data_class": latest["data_class"],
                    "last_error": sanitize_text(latest.get("error_message"), roots=self._roots) or None,
                    "note": "最近一次运行失败，不视为平台已通。",
                }
            if latest["status"] == "blocked":
                auth_reason = None
                try:
                    auth_reason = (json.loads(latest.get("auth_check_json") or "{}")).get("reason")
                except ValueError:
                    auth_reason = None
                return {
                    "status": "blocked",
                    "status_label": VERIFICATION_LABELS["blocked"],
                    "live_platform_verified": False,
                    "evidence_run_id": latest["run_id"],
                    "evidence_at": latest.get("finished_at") or latest.get("created_at"),
                    "evidence_data_class": latest["data_class"],
                    "last_error": sanitize_text(auth_reason, roots=self._roots) if auth_reason else None,
                    "note": "最近一次运行在取数前被阻断（如回放模式或撤权），无有效平台验证证据。",
                }
            if live_ok is not None:
                return {
                    "status": "verified_historical",
                    "status_label": VERIFICATION_LABELS["verified_historical"],
                    "live_platform_verified": True,
                    "evidence_run_id": live_ok["run_id"],
                    "evidence_at": live_ok.get("finished_at") or live_ok.get("observed_at"),
                    "evidence_data_class": live_ok["data_class"],
                    "last_error": None,
                    "note": "存在较早的历史在线成功记录；最新运行尚在排队或进行中，读取设置未实时探活。",
                }
            return {
                "status": "unknown",
                "status_label": VERIFICATION_LABELS["unknown"],
                "live_platform_verified": False,
                "evidence_run_id": None,
                "evidence_at": None,
                "evidence_data_class": None,
                "last_error": None,
                "note": "尚无已完成的在线成功运行证据：未知，未视为已通。",
            }

        # 本地/录制来源
        if latest["status"] == "succeeded":
            return {
                "status": "local_verified",
                "status_label": VERIFICATION_LABELS["local_verified"],
                "live_platform_verified": False,
                "evidence_run_id": latest["run_id"],
                "evidence_at": latest.get("finished_at") or latest.get("observed_at"),
                "evidence_data_class": latest["data_class"],
                "last_error": None,
                "note": "已完成本地录制/授权文件运行，不代表外部平台在线连通。",
            }
        if latest["status"] == "failed":
            return {
                "status": "last_run_failed",
                "status_label": VERIFICATION_LABELS["last_run_failed"],
                "live_platform_verified": False,
                "evidence_run_id": latest["run_id"],
                "evidence_at": latest.get("finished_at") or latest.get("created_at"),
                "evidence_data_class": latest["data_class"],
                "last_error": sanitize_text(latest.get("error_message"), roots=self._roots) or None,
                "note": "最近一次本地运行失败，请排查来源文件或配置。",
            }
        if latest["status"] == "blocked":
            return {
                "status": "blocked",
                "status_label": VERIFICATION_LABELS["blocked"],
                "live_platform_verified": False,
                "evidence_run_id": latest["run_id"],
                "evidence_at": latest.get("finished_at") or latest.get("created_at"),
                "evidence_data_class": latest["data_class"],
                "last_error": sanitize_text(latest.get("error_message"), roots=self._roots) or None,
                "note": "最近一次运行在读文件前被阻断，未完成验证。",
            }
        return {
            "status": "unknown",
            "status_label": VERIFICATION_LABELS["unknown"],
            "live_platform_verified": False,
            "evidence_run_id": None,
            "evidence_at": None,
            "evidence_data_class": None,
            "last_error": None,
            "note": "本地运行尚在排队或进行中，无已完成验证证据。",
        }

    def _build_source_view(
        self,
        conn: sqlite3.Connection,
        source: dict,
        meta_row: dict | None,
        affected: list[dict],
        source_runs: list[dict],
        *,
        include_detail: bool,
    ) -> dict:
        spec = wb_mod.CONNECTORS.get(source["connector"])
        auth_state, purpose_checks, auth_masked = self._authorization_state(source, meta_row)
        cred_state = self._credential_state(source["connector"])
        ver_state = self._verification_state(source, auth_state, source_runs)
        rate = self._rate_limit_snapshot(conn, source)

        masked_fields = list(auth_masked)
        raw_ep = str(source.get("endpoint_or_path") or "")
        clean_ep = sanitize_text(raw_ep, roots=self._roots)
        ep_masked = clean_ep != raw_ep
        if ep_masked:
            masked_fields.append("endpoint_or_path")

        raw_name = str(source.get("name") or "")
        clean_name = sanitize_text(raw_name, roots=self._roots)
        if clean_name != raw_name:
            masked_fields.append("name")

        raw_desc = str(source.get("description") or "")
        clean_desc = sanitize_text(raw_desc, roots=self._roots)
        if clean_desc != raw_desc:
            masked_fields.append("description")

        raw_scope = str(source.get("data_scope") or "")
        clean_scope = sanitize_text(raw_scope, roots=self._roots)
        if clean_scope != raw_scope:
            masked_fields.append("data_scope")

        enabled_count = sum(1 for a in affected if a["scout_status"] == "enabled")
        scheduled_count = sum(1 for a in affected if a["schedule_enabled"] is True)
        version = _effective_version(source, meta_row)
        updated_by = ((meta_row or {}).get("updated_by") or None)

        item = {
            "source_id": source["source_id"],
            "name": clean_name,
            "connector": source["connector"],
            "connector_label": (
                spec["label"]
                if spec
                else f"未注册连接器（{sanitize_text(source['connector'], roots=self._roots)}）"
            ),
            "connector_registered": spec is not None,
            "access_mode": source["access_mode"],
            "access_mode_label": ACCESS_MODE_LABELS.get(source["access_mode"], source["access_mode"]),
            "is_recorded": wb_mod.source_is_recorded(source),
            "path_types": _connector_path_types(source["connector"]),
            "description": clean_desc,
            "data_scope": clean_scope,
            "endpoint_or_path": clean_ep,
            "endpoint_masked": ep_masked,
            "version": version,
            "rate_limit": rate,
            "authorization": auth_state,
            "credential": cred_state,
            "verification": ver_state,
            "affected_scout_count": len(affected),
            "enabled_scout_count": enabled_count,
            "scheduled_scout_count": scheduled_count,
            "last_run_at": source.get("last_run_at") or None,
            "last_result_summary": (
                sanitize_text(source.get("last_result_summary"), roots=self._roots) or None
                if source.get("last_result_summary")
                else None
            ),
            "created_at": source["created_at"],
            "updated_at": source["updated_at"],
            "updated_by": sanitize_text(updated_by, roots=self._roots) if updated_by else None,
        }
        if not include_detail:
            return item

        cfg_view, cfg_masked = _source_config_view(source["connector"], source.get("config") or {}, roots=self._roots)
        masked_fields.extend(cfg_masked)
        impact_note = (
            f"当前有 {len(affected)} 个 Scout（其中 {enabled_count} 个已启用、{scheduled_count} 个已开启定时计划）"
            "引用此来源。保存仅影响后续新采集与预览的授权/限频校验，不会触发探测、调度 tick、外联或历史数据重算。"
            if affected
            else "当前暂无 Scout 引用此来源。保存仅更新来源配置，不会触发探测、调度 tick、外联或历史数据重算。"
        )
        return {
            **item,
            "config": cfg_view,
            "masked_fields": sorted(set(masked_fields)),
            "purpose_checks": purpose_checks,
            "affected_scouts": affected,
            "impact": {
                "affected_scout_count": len(affected),
                "enabled_scout_count": enabled_count,
                "scheduled_scout_count": scheduled_count,
                "note": impact_note,
            },
            "editable_config_keys": _connector_editable_keys(source["connector"], source["access_mode"]),
            "endpoint_fixed": _endpoint_is_fixed(source["connector"], source["access_mode"]),
            "endpoint_hint": _endpoint_hint(source["connector"], source["access_mode"]),
        }

    # ------------------------------------------------------------ 公开只读方法

    def list_sources(
        self,
        *,
        q: str | None = None,
        connector: str | None = None,
        access_mode: str | None = None,
        usage_policy: UsagePolicy | None = None,
        purpose: str | None = None,
        recorded_only: bool | None = None,
        page: int = 1,
        page_size: int = 20,
        sort: SourceSort = "name",
        order: SortOrder = "asc",
    ) -> dict:
        with contextlib.closing(self._connect_ro()) as conn:
            sources, meta = self._load_sources_and_meta(conn)
            scouts, versions_by_scout, schedules_by_scout = self._load_scouts_and_schedules(conn)
            affected_map = self._affected_scouts_map(scouts, versions_by_scout, schedules_by_scout)
            runs_map = self._source_runs_map(conn)

            all_views = [
                self._build_source_view(
                    conn,
                    src,
                    meta.get(src["source_id"]),
                    affected_map.get(src["source_id"], []),
                    runs_map.get(src["source_id"], []),
                    include_detail=False,
                )
                for src in sources
            ]

        filter_options = {
            "connectors": sorted({v["connector"] for v in all_views}),
            "access_modes": sorted({v["access_mode"] for v in all_views}),
            "usage_policies": list(wb_mod.USAGE_POLICIES),
            "purposes": list(wb_mod.PURPOSES),
        }

        needle = q.strip().casefold() if q and q.strip() else None
        hits: list[dict] = []
        for view in all_views:
            if connector and view["connector"] != connector:
                continue
            if access_mode and view["access_mode"] != access_mode:
                continue
            if usage_policy and view["authorization"]["usage_policy"] != usage_policy:
                continue
            if purpose and purpose not in view["authorization"]["allowed_purposes"]:
                continue
            if recorded_only is not None and view["is_recorded"] != recorded_only:
                continue
            if needle is not None:
                haystack = " ".join(
                    [
                        view["source_id"],
                        view["name"],
                        view["connector"],
                        view["connector_label"],
                        view["description"],
                        view["data_scope"],
                        view["authorization"]["auth_subject"],
                        view["authorization"]["auth_record_ref"] or "",
                    ]
                ).casefold()
                if needle not in haystack:
                    continue
            hits.append(view)

        hits.sort(key=lambda item: item["source_id"])
        if sort == "name":
            hits.sort(key=lambda item: item["name"].casefold(), reverse=order == "desc")
        elif sort == "updated_at":
            hits.sort(key=lambda item: item["updated_at"], reverse=order == "desc")
        elif sort == "created_at":
            hits.sort(key=lambda item: item["created_at"], reverse=order == "desc")
        elif sort == "source_id" and order == "desc":
            hits.reverse()

        start = (page - 1) * page_size
        return {
            "items": hits[start : start + page_size],
            "total": len(hits),
            "page": page,
            "page_size": page_size,
            "sort": sort,
            "order": order,
            "applied_filters": {
                "q": q,
                "connector": connector,
                "access_mode": access_mode,
                "usage_policy": usage_policy,
                "purpose": purpose,
                "recorded_only": recorded_only,
            },
            "filter_options": filter_options,
        }

    def source_detail(self, source_id: str) -> dict:
        with contextlib.closing(self._connect_ro()) as conn:
            row = conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
            if row is None:
                raise AdminError(404, "not_found", "数据源不存在")
            source = self._decode_source_row(row)
            meta_row = None
            if _has_table(conn, "admin_source_meta"):
                mr = conn.execute("SELECT * FROM admin_source_meta WHERE source_id = ?", (source_id,)).fetchone()
                meta_row = dict(mr) if mr else None
            scouts, versions_by_scout, schedules_by_scout = self._load_scouts_and_schedules(conn)
            affected = self._affected_scouts_map(scouts, versions_by_scout, schedules_by_scout).get(source_id, [])
            runs = self._source_runs_map(conn).get(source_id, [])
            return self._build_source_view(conn, source, meta_row, affected, runs, include_detail=True)

    def _build_catalog(self) -> dict:
        connectors = []
        for spec in sorted(wb_mod.list_connectors(), key=lambda item: item["id"]):
            cid = spec["id"]
            modes = list(spec["access_modes"])
            editable_keys: list[str] = []
            for m in modes:
                for k in _connector_editable_keys(cid, m):
                    if k not in editable_keys:
                        editable_keys.append(k)
            connectors.append({
                "connector": cid,
                "label": spec["label"],
                "access_modes": modes,
                "access_mode_labels": [ACCESS_MODE_LABELS.get(m, m) for m in modes],
                "default_purpose": spec["default_purpose"],
                "path_types": _connector_path_types(cid),
                "credential_requirement": _connector_credential_requirement(cid),
                "endpoint_fixed_modes": [m for m in modes if _endpoint_is_fixed(cid, m)],
                "official_endpoint": _official_endpoint(cid),
                "editable_config_keys": editable_keys,
            })
        return {
            "connectors": connectors,
            "purposes": [{"purpose": k, "label": v} for k, v in wb_mod.PURPOSES.items()],
            "usage_policies": [
                {"policy": pol, "label": wb_mod.USAGE_POLICY_LABELS[pol]} for pol in wb_mod.USAGE_POLICIES
            ],
            "field_permissions": [
                {
                    "field": f,
                    "label": discovery.FIELD_LABELS[f],
                    "self_disclosed_only": f in discovery.SELF_DISCLOSED_ONLY,
                    "display_only": f in discovery.DISPLAY_FIELDS,
                }
                for f in discovery.PERMISSION_FIELDS
            ],
        }

    def _build_platforms(self, source_views: list[dict]) -> list[dict]:
        grouped: dict[str, list[dict]] = {}
        for view in source_views:
            grouped.setdefault(view["connector"], []).append(view)

        platforms: list[dict] = []
        seen_connectors: set[str] = set()
        for spec in sorted(wb_mod.list_connectors(), key=lambda item: item["id"]):
            cid = spec["id"]
            seen_connectors.add(cid)
            members = grouped.get(cid, [])
            platforms.append(self._summarize_registered_platform(cid, spec["label"], members))
        for cid, members in sorted(grouped.items()):
            if cid not in seen_connectors:
                platforms.append(self._summarize_registered_platform(cid, f"未注册连接器（{cid}）", members))

        for cand in wb_mod.CANDIDATE_PLATFORMS:
            platforms.append({
                "platform_id": cand["id"],
                "name": cand["name"],
                "integration_status": "candidate",
                "connector": None,
                "data_content": cand["data_content"],
                "source_ids": [],
                "source_count": 0,
                "authorization_status": "pending_integration",
                "authorization_summary": f"候选平台（{cand['status']}）：授权主体为{cand['auth_subject']}，范围「{cand['scope']}」。",
                "credential_requirement": "none",
                "credential_status": "not_configured",
                "credential_summary": "尚未接入连接器与凭据管理，当前不可采集。",
                "verification_status": "unknown",
                "live_platform_verified": False,
                "verification_summary": "未接入，无任何平台验证证据，绝不视为已通。",
                "next_step": cand["note"],
                "doc_url": cand["doc_url"],
            })
        return platforms

    def _summarize_registered_platform(self, connector_id: str, label: str, members: list[dict]) -> dict:
        cred = self._credential_state(connector_id)
        source_ids = [m["source_id"] for m in members]
        data_content = "；".join(dict.fromkeys(m["data_scope"] for m in members if m["data_scope"])) or label

        if not members:
            return {
                "platform_id": connector_id,
                "name": label,
                "integration_status": "registered",
                "connector": connector_id,
                "data_content": data_content,
                "source_ids": [],
                "source_count": 0,
                "authorization_status": "missing_auth",
                "authorization_summary": "尚无已登记的数据源。",
                "credential_requirement": cred["requirement"],
                "credential_status": cred["status"],
                "credential_summary": cred["reason"],
                "verification_status": "unknown",
                "live_platform_verified": False,
                "verification_summary": "无数据源与运行证据：未知，未视为已通。",
                "next_step": cred["next_step"] or "可先在数据源配置中登记来源及授权依据。",
                "doc_url": None,
            }

        auth_ok = sum(1 for m in members if m["authorization"]["allowed"])
        auth_forbidden = sum(1 for m in members if m["authorization"]["status"] == "forbidden")
        auth_missing = len(members) - auth_ok - auth_forbidden
        if auth_ok == len(members):
            auth_status: PlatformAuthStatus = "authorized"
            auth_summary = f"全部 {len(members)} 个来源授权记录通过采集前校验。"
        elif auth_ok > 0:
            auth_status = "partial"
            auth_summary = f"{auth_ok}/{len(members)} 个来源允许采集，{auth_missing} 个缺授权/用途不符，{auth_forbidden} 个禁止采集。"
        elif auth_forbidden == len(members):
            auth_status = "forbidden"
            auth_summary = f"全部 {len(members)} 个来源策略为禁止采集，均在采集前阻断。"
        else:
            auth_status = "missing_auth"
            auth_summary = f"0/{len(members)} 个来源通过授权校验（{auth_missing} 个待授权/用途不符，{auth_forbidden} 个禁止采集）。"

        live_verified = any(m["verification"]["live_platform_verified"] for m in members)
        ver_statuses = [m["verification"]["status"] for m in members]
        if live_verified:
            ver_status: VerificationStatus = "verified_historical"
            ver_summary = "存在历史在线运行成功记录（非本次实时探活）。"
        elif any(s == "last_run_failed" for s in ver_statuses):
            ver_status = "last_run_failed"
            ver_summary = "近期运行存在失败，未视为平台已通。"
        elif all(s == "local_verified" for s in ver_statuses):
            ver_status = "local_verified"
            ver_summary = "仅本地样本运行通过，未验证外部平台在线连通。"
        elif all(s == "blocked" for s in ver_statuses):
            ver_status = "blocked"
            ver_summary = "来源全部处于采集前阻断状态，未执行平台验证。"
        elif all(s == "pending_authorization" for s in ver_statuses):
            ver_status = "pending_authorization"
            ver_summary = "全部来源待授权，未执行平台验证。"
        else:
            ver_status = "unknown"
            ver_summary = "缺少平台实测运行证据：未知，未视为已通。"

        next_steps = [s for s in [cred["next_step"], *(m["authorization"]["next_step"] for m in members)] if s]
        return {
            "platform_id": connector_id,
            "name": label,
            "integration_status": "registered",
            "connector": connector_id,
            "data_content": data_content,
            "source_ids": source_ids,
            "source_count": len(members),
            "authorization_status": auth_status,
            "authorization_summary": auth_summary,
            "credential_requirement": cred["requirement"],
            "credential_status": cred["status"],
            "credential_summary": cred["reason"],
            "verification_status": ver_status,
            "live_platform_verified": live_verified,
            "verification_summary": ver_summary,
            "next_step": next_steps[0] if next_steps else None,
            "doc_url": None,
        }

    def overview(
        self,
        *,
        legacy_url: str,
        real_configured: bool,
        real_batch_count: int,
    ) -> dict:
        """只读设置摘要：单次 ?mode=ro 连接汇总，绝不写库、绝不触网、绝不触发 tick 或历史重算。"""

        checked_at = admin.read_time()
        cap = self._admin.capability()
        scheduler_cap = cap["scheduler"]

        with contextlib.closing(self._connect_ro()) as conn:
            sources, meta = self._load_sources_and_meta(conn)
            scouts, versions_by_scout, schedules_by_scout = self._load_scouts_and_schedules(conn)
            affected_map = self._affected_scouts_map(scouts, versions_by_scout, schedules_by_scout)
            runs_by_source = self._source_runs_map(conn)

            source_views = [
                self._build_source_view(
                    conn,
                    src,
                    meta.get(src["source_id"]),
                    affected_map.get(src["source_id"], []),
                    runs_by_source.get(src["source_id"], []),
                    include_detail=False,
                )
                for src in sources
            ]
            source_by_id = {v["source_id"]: v for v in source_views}

            # 每个 Scout 最近一次采集运行与在途采集运行
            latest_collection_by_scout: dict[str, dict] = {}
            running_collection_scouts: set[str] = set()
            failed_collection_runs = 0
            blocked_collection_runs = 0
            latest_collection_run_at: str | None = None
            latest_succeeded_collection_at: str | None = None
            if _has_table(conn, "runs"):
                for r in conn.execute(
                    "SELECT run_id, scout_id, status, trigger_kind, data_class, created_at, started_at, "
                    "finished_at, observed_at, items_json, error_message, auth_check_json "
                    "FROM runs ORDER BY created_at DESC, rowid DESC"
                ).fetchall():
                    row = dict(r)
                    if row["scout_id"] not in latest_collection_by_scout:
                        latest_collection_by_scout[row["scout_id"]] = row
                    if row["status"] in ("queued", "running"):
                        running_collection_scouts.add(row["scout_id"])
                    if row["status"] == "failed":
                        failed_collection_runs += 1
                    elif row["status"] == "blocked":
                        blocked_collection_runs += 1
                    ts = row.get("finished_at") or row.get("created_at")
                    if ts and (latest_collection_run_at is None or ts > latest_collection_run_at):
                        latest_collection_run_at = ts
                    if row["status"] == "succeeded":
                        sts = row.get("finished_at") or row.get("observed_at")
                        if sts and (latest_succeeded_collection_at is None or sts > latest_succeeded_collection_at):
                            latest_succeeded_collection_at = sts

            # 每个 Scout 最近一次定时增量运行、失败步骤、积压与全局计数
            latest_sched_by_scout: dict[str, dict] = {}
            failed_steps_by_run: dict[str, tuple[int, list[str]]] = {}
            backlog_by_scout: dict[str, int] = {}
            failed_or_partial_schedule_runs = 0
            interrupted_schedule_runs = 0
            latest_schedule_run_at: str | None = None
            latest_succeeded_schedule_at: str | None = None

            if _has_table(conn, "scout_schedule_runs"):
                for r in conn.execute(
                    "SELECT run_id, scout_id, version_id, trigger_kind, planned_for, started_at, "
                    "finished_at, status, requests, summary_json "
                    "FROM scout_schedule_runs ORDER BY started_at DESC, rowid DESC"
                ).fetchall():
                    row = dict(r)
                    if row["scout_id"] not in latest_sched_by_scout:
                        latest_sched_by_scout[row["scout_id"]] = row
                    if row["status"] in ("failed", "partial", "blocked", "interrupted"):
                        failed_or_partial_schedule_runs += 1
                    if row["status"] == "interrupted":
                        interrupted_schedule_runs += 1
                    ts = (row.get("finished_at") or "") or row.get("started_at")
                    if ts and (latest_schedule_run_at is None or ts > latest_schedule_run_at):
                        latest_schedule_run_at = ts
                    if row["status"] == "succeeded":
                        sts = (row.get("finished_at") or "") or row.get("started_at")
                        if sts and (latest_succeeded_schedule_at is None or sts > latest_succeeded_schedule_at):
                            latest_succeeded_schedule_at = sts

            if latest_sched_by_scout and _has_table(conn, "scout_schedule_steps"):
                for run_row in latest_sched_by_scout.values():
                    rid = run_row["run_id"]
                    bad_steps = conn.execute(
                        "SELECT source, status FROM scout_schedule_steps WHERE run_id = ? AND status != ?",
                        (rid, schedule_mod.STEP_OK),
                    ).fetchall()
                    failed_steps_by_run[rid] = (
                        len(bad_steps),
                        sorted({str(s["source"]) for s in bad_steps if s["source"]}),
                    )

            if _has_table(conn, "scout_schedule_backlog"):
                for row in conn.execute(
                    "SELECT scout_id, COUNT(*) AS n FROM scout_schedule_backlog GROUP BY scout_id"
                ).fetchall():
                    backlog_by_scout[row["scout_id"]] = int(row["n"])

            # 每个 Scout 最新成功时间戳（跨采集与定时运行）
            latest_ok_by_scout: dict[str, str] = {}
            if _has_table(conn, "runs"):
                for row in conn.execute(
                    "SELECT scout_id, MAX(COALESCE(finished_at, observed_at)) AS ts "
                    "FROM runs WHERE status = 'succeeded' GROUP BY scout_id"
                ).fetchall():
                    if row["ts"]:
                        latest_ok_by_scout[row["scout_id"]] = row["ts"]
            if _has_table(conn, "scout_schedule_runs"):
                for row in conn.execute(
                    "SELECT scout_id, MAX(CASE WHEN finished_at != '' THEN finished_at ELSE started_at END) AS ts "
                    "FROM scout_schedule_runs WHERE status = 'succeeded' GROUP BY scout_id"
                ).fetchall():
                    if row["ts"]:
                        prev = latest_ok_by_scout.get(row["scout_id"])
                        if prev is None or row["ts"] > prev:
                            latest_ok_by_scout[row["scout_id"]] = row["ts"]

        # 汇总调度项与异常
        global_anomalies: list[dict] = []
        if scheduler_cap["last_error"]:
            global_anomalies.append({
                "code": "scheduler_loop_error",
                "severity": "error",
                "target_kind": "scheduler",
                "target_id": None,
                "message": sanitize_text(scheduler_cap["last_error"], roots=self._roots),
            })

        schedule_items: list[dict] = []
        for sc in scouts:
            sid = sc["scout_id"]
            versions = versions_by_scout.get(sid, [])
            latest_ver = next((v for v in versions if v["version_id"] == sc.get("latest_version_id")), None)
            if latest_ver is None and versions:
                latest_ver = versions[0]
            src_id = str(((latest_ver or {}).get("config") or {}).get("source", {}).get("source_id") or "").strip() or None
            src_view = source_by_id.get(src_id) if src_id else None
            src_auth_status = (
                src_view["authorization"]["status"]
                if src_view is not None
                else ("source_missing" if src_id else None)
            )
            sched_row = schedules_by_scout.get(sid)
            sched_view = admin._schedule_view(sched_row)
            if sched_view is not None and sched_view.get("updated_by"):
                sched_view["updated_by"] = sanitize_text(sched_view["updated_by"], roots=self._roots)
            sched_enabled = None if sched_view is None else bool(sched_view["enabled"])
            sched_state = sched_view["state"] if sched_view is not None else None
            actually_running = (sched_state == "running") or (sid in running_collection_scouts)

            last_sched_raw = latest_sched_by_scout.get(sid)
            last_sched = None
            if last_sched_raw is not None:
                try:
                    summary = json.loads(last_sched_raw.get("summary_json") or "{}")
                except ValueError:
                    summary = {}
                f_count, f_sources = failed_steps_by_run.get(last_sched_raw["run_id"], (0, []))
                last_sched = {
                    "run_id": last_sched_raw["run_id"],
                    "status": last_sched_raw["status"],
                    "trigger_kind": last_sched_raw["trigger_kind"],
                    "planned_for": last_sched_raw["planned_for"],
                    "started_at": last_sched_raw["started_at"],
                    "finished_at": last_sched_raw["finished_at"] or None,
                    "requests": int(last_sched_raw["requests"]),
                    "failed_steps": f_count,
                    "failed_sources": f_sources,
                    "note": sanitize_text(summary.get("note") or "", roots=self._roots),
                }

            last_col_raw = latest_collection_by_scout.get(sid)
            last_col = None
            if last_col_raw is not None:
                try:
                    items_list = json.loads(last_col_raw.get("items_json") or "[]")
                except ValueError:
                    items_list = []
                try:
                    auth_obj = json.loads(last_col_raw.get("auth_check_json") or "{}")
                except ValueError:
                    auth_obj = {}
                last_col = {
                    "run_id": last_col_raw["run_id"],
                    "status": last_col_raw["status"],
                    "trigger_kind": last_col_raw["trigger_kind"],
                    "data_class": last_col_raw["data_class"],
                    "created_at": last_col_raw["created_at"],
                    "started_at": last_col_raw.get("started_at") or None,
                    "finished_at": last_col_raw.get("finished_at") or None,
                    "observed_at": last_col_raw["observed_at"],
                    "item_count": len(items_list) if isinstance(items_list, list) else 0,
                    "error": sanitize_text(last_col_raw.get("error_message"), roots=self._roots) or None,
                    "auth_status": str(auth_obj.get("status") or "") or None,
                    "auth_reason": (
                        sanitize_text(auth_obj.get("reason"), roots=self._roots) if auth_obj.get("reason") else None
                    ),
                }

            # 数据新鲜度（完全基于已有运行记录）
            run_timestamps = [
                ts
                for ts in (
                    last_col["finished_at"] or last_col["created_at"] if last_col else None,
                    last_sched["finished_at"] or last_sched["started_at"] if last_sched else None,
                )
                if ts
            ]
            latest_run_at = max(run_timestamps) if run_timestamps else None
            latest_ok_at = latest_ok_by_scout.get(sid)
            if latest_run_at is None:
                freshness_status: ScheduleFreshnessStatus = "no_runs"
            elif (last_col and last_col["status"] in ("failed", "blocked")) or (
                last_sched and last_sched["status"] in ("failed", "partial", "blocked", "interrupted")
            ):
                freshness_status = "last_run_unsuccessful"
            elif latest_ok_at is not None:
                freshness_status = "recorded_succeeded"
            else:
                freshness_status = "last_run_unsuccessful"

            backlog_count = backlog_by_scout.get(sid, 0)
            scout_anomalies: list[dict] = []
            if sched_enabled is True and sc["status"] != "enabled":
                scout_anomalies.append({
                    "code": "schedule_enabled_but_scout_disabled",
                    "severity": "warning",
                    "target_kind": "scout",
                    "target_id": sid,
                    "message": f"Scout「{sanitize_text(sc['name'], roots=self._roots)}」定时计划已启用，但 Scout 本身处于停用/草稿状态，到点不会执行。",
                })
            if sched_enabled is True and not scheduler_cap["automatic"]:
                scout_anomalies.append({
                    "code": "schedule_enabled_but_loop_disabled",
                    "severity": "warning",
                    "target_kind": "scout",
                    "target_id": sid,
                    "message": "该 Scout 定时计划已启用，但当前服务未开启自动调度循环（需手动触发 tick 或配置正的 tick 间隔）。",
                })
            if sched_enabled is True and (
                src_auth_status in ("forbidden", "missing_auth", "purpose_mismatch", "source_missing")
                or (src_view is not None and src_view["authorization"]["replay_only_blocked"])
            ):
                scout_anomalies.append({
                    "code": "schedule_enabled_but_source_blocked",
                    "severity": "error",
                    "target_kind": "scout",
                    "target_id": sid,
                    "message": "该 Scout 关联的数据源当前受授权策略或回放隔离限制，计划到点执行时将被拦截。",
                })
            if last_sched and last_sched["status"] in ("failed", "partial", "blocked", "interrupted"):
                scout_anomalies.append({
                    "code": "last_schedule_run_anomaly",
                    "severity": "error" if last_sched["status"] in ("failed", "interrupted") else "warning",
                    "target_kind": "scout",
                    "target_id": sid,
                    "message": f"最近一次定时运行（{last_sched['run_id']}）状态为 {last_sched['status']}"
                    + (f"：{last_sched['note']}" if last_sched["note"] else "。"),
                })
            if last_col and last_col["status"] in ("failed", "blocked"):
                reason_tail = last_col["error"] or last_col["auth_reason"] or ""
                scout_anomalies.append({
                    "code": "last_collection_run_anomaly",
                    "severity": "error" if last_col["status"] == "failed" else "warning",
                    "target_kind": "scout",
                    "target_id": sid,
                    "message": f"最近一次采集运行（{last_col['run_id']}）状态为 {last_col['status']}"
                    + (f"：{reason_tail}" if reason_tail else "。"),
                })
            if backlog_count > 0:
                scout_anomalies.append({
                    "code": "schedule_backlog_pending",
                    "severity": "warning",
                    "target_kind": "scout",
                    "target_id": sid,
                    "message": f"存在 {backlog_count} 个视频的增量评论积压待续读。",
                })
            global_anomalies.extend(scout_anomalies)

            schedule_items.append({
                "scout_id": sid,
                "name": sanitize_text(sc["name"], roots=self._roots),
                "path_type": sc["path_type"],
                "scout_status": sc["status"],
                "source_id": src_id,
                "source_name": src_view["name"] if src_view is not None else None,
                "source_authorization_status": src_auth_status,
                "version": None
                if latest_ver is None
                else {
                    "version_id": latest_ver["version_id"],
                    "version_num": latest_ver["version_num"],
                    "version_tag": latest_ver["version_tag"],
                },
                "schedule_configured": sched_view is not None,
                "schedule_enabled": sched_enabled,
                "schedule_state": sched_state,
                "actually_running": actually_running,
                "next_run_at": sched_view["next_run_at"] if sched_view is not None else None,
                "schedule": sched_view,
                "last_schedule_run": last_sched,
                "last_collection_run": last_col,
                "freshness_status": freshness_status,
                "latest_succeeded_at": latest_ok_at,
                "latest_run_at": latest_run_at,
                "backlog_videos": backlog_count,
                "anomalies": scout_anomalies,
                "m4_actions": {
                    "can_edit_schedule": sc["status"] == "enabled",
                    "can_pause": sched_enabled is True,
                    "can_resume": sched_enabled is False,
                    "schedule_endpoint": f"{admin.ADMIN_PREFIX}/scouts/{sid}/schedule",
                    "pause_endpoint": f"{admin.ADMIN_PREFIX}/scouts/{sid}/schedule/pause",
                    "resume_endpoint": f"{admin.ADMIN_PREFIX}/scouts/{sid}/schedule/resume",
                },
            })

        # 来源汇总计数
        auth_ok_count = sum(1 for v in source_views if v["authorization"]["status"] == "allowed")
        missing_auth_count = sum(1 for v in source_views if v["authorization"]["status"] == "missing_auth")
        forbidden_count = sum(1 for v in source_views if v["authorization"]["status"] == "forbidden")
        mismatch_count = sum(1 for v in source_views if v["authorization"]["status"] == "purpose_mismatch")
        recorded_count = sum(1 for v in source_views if v["is_recorded"])
        live_count = len(source_views) - recorded_count
        replay_blocked_count = sum(1 for v in source_views if v["authorization"]["replay_only_blocked"])
        live_evidence_count = sum(1 for v in source_views if v["verification"]["live_platform_verified"])
        unknown_ver_count = sum(
            1 for v in source_views if v["verification"]["status"] in ("unknown", "pending_authorization")
        )
        latest_source_updated_at = max((v["updated_at"] for v in source_views), default=None)

        for v in source_views:
            if v["affected_scout_count"] > 0 and v["authorization"]["pre_collection_intercept"]:
                global_anomalies.append({
                    "code": "affected_source_unauthorized",
                    "severity": "warning",
                    "target_kind": "source",
                    "target_id": v["source_id"],
                    "message": f"数据源「{v['name']}」已被 {v['affected_scout_count']} 个 Scout 引用，当前授权状态为 {v['authorization']['status']}，采集前将拦截。",
                })

        has_any_run = (latest_collection_run_at is not None) or (latest_schedule_run_at is not None)
        scheduler_note = (
            f"进程内自动调度循环运行中（每 {scheduler_cap['interval_seconds']} 秒检查一次到点计划）；读取设置不会触发额外 tick。"
            if scheduler_cap["automatic"]
            else "进程内自动调度循环未开启（tick_interval_seconds=0）：计划启用不会自动到点执行，需手动调用调度 tick 或启用自动循环。"
        )
        scope_note = (
            "隔离回放可写管理工作台（replay_only=true）：在线来源会在联网前阻断，仅操作本管理库，不动运营库或冻结快照。"
            if self.wb.replay_only
            else "独立可写管理工作台（replay_only=false）：仅操作本管理库，不动运营库或冻结快照。"
        )

        return {
            "source_kind": "workbench",
            "replay_only": bool(self.wb.replay_only),
            "side_effect_notice": "读取或保存系统设置均不触发采集探测、调度 tick、外部网络请求或历史指标重算。",
            "catalog": self._build_catalog(),
            "sources_summary": {
                "total": len(source_views),
                "authorized": auth_ok_count,
                "missing_auth": missing_auth_count,
                "forbidden": forbidden_count,
                "purpose_mismatch": mismatch_count,
                "recorded_count": recorded_count,
                "live_count": live_count,
                "replay_only_blocked_count": replay_blocked_count,
            },
            "platforms": self._build_platforms(source_views),
            "schedules": {
                "scheduler": {
                    "automatic": bool(scheduler_cap["automatic"]),
                    "interval_seconds": scheduler_cap["interval_seconds"],
                    "state": scheduler_cap["state"],
                    "last_tick_at": scheduler_cap["last_tick_at"],
                    "last_error": sanitize_text(scheduler_cap["last_error"], roots=self._roots)
                    if scheduler_cap["last_error"]
                    else None,
                    "note": scheduler_note,
                },
                "counts": {
                    "total_scouts": len(schedule_items),
                    "enabled_scouts": sum(1 for i in schedule_items if i["scout_status"] == "enabled"),
                    "configured_schedules": sum(1 for i in schedule_items if i["schedule_configured"]),
                    "schedule_enabled": sum(1 for i in schedule_items if i["schedule_enabled"] is True),
                    "schedule_paused": sum(
                        1 for i in schedule_items if i["schedule_configured"] and i["schedule_enabled"] is False
                    ),
                    "currently_running": sum(1 for i in schedule_items if i["actually_running"]),
                    "with_recent_anomalies": sum(1 for i in schedule_items if i["anomalies"]),
                },
                "items": schedule_items,
            },
            "health": {
                "service": {
                    "api_status": "ok",
                    "api_version": "v1",
                    "legacy_url": legacy_url,
                    "legacy_status": "unknown",
                    "legacy_note": "设置页不主动探测旧工作台端口；无实测证据不推断旧服务在线。",
                    "checked_at": checked_at,
                },
                "workbench": {
                    "mode": "admin",
                    "write_enabled": True,
                    "writer_lock_held": bool(self.wb.is_writer_owner),
                    "replay_only": bool(self.wb.replay_only),
                    "real_frozen_configured": bool(real_configured),
                    "real_frozen_batch_count": int(real_batch_count),
                    "data_scope_note": scope_note,
                },
                "data_freshness": {
                    "status": "has_data" if has_any_run else "no_runs_yet",
                    "latest_collection_run_at": latest_collection_run_at,
                    "latest_succeeded_collection_at": latest_succeeded_collection_at,
                    "latest_schedule_run_at": latest_schedule_run_at,
                    "latest_succeeded_schedule_at": latest_succeeded_schedule_at,
                    "latest_source_updated_at": latest_source_updated_at,
                    "note": "数据新鲜度仅取工作台已有运行与配置时间戳，与服务存活、计划启用状态相互独立。",
                },
                "external_platforms": {
                    "live_probe_performed": False,
                    "summary_status": "not_probed_online",
                    "sources_total": len(source_views),
                    "sources_authorized": auth_ok_count,
                    "sources_missing_auth": missing_auth_count + mismatch_count,
                    "sources_forbidden": forbidden_count,
                    "sources_with_live_evidence": live_evidence_count,
                    "sources_unknown_verification": unknown_ver_count,
                    "note": "设置页绝不向外部平台发请求；服务存活、授权通过或凭据已配均不代表外部平台在线可用，缺运行证据一律标为未知或待授权。",
                },
                "anomalies": {
                    "total_anomalies": len(global_anomalies),
                    "failed_collection_runs": failed_collection_runs,
                    "blocked_collection_runs": blocked_collection_runs,
                    "failed_or_partial_schedule_runs": failed_or_partial_schedule_runs,
                    "interrupted_schedule_runs": interrupted_schedule_runs,
                    "items": global_anomalies[:50],
                },
            },
        }

    # ------------------------------------------------------------ 写入校验与原子提交

    def _validate_purposes(self, raw_purposes: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in raw_purposes:
            key = str(item).strip()
            _reject_unsafe_text(key, field_label="允许用途", roots=self._roots)
            if key not in wb_mod.PURPOSES:
                raise AdminError(422, "invalid_parameter", "允许用途包含系统不支持的用途标识")
            if key not in seen:
                seen.add(key)
                cleaned.append(key)
        return cleaned

    def _validate_endpoint_for_connector(
        self,
        connector: str,
        access_mode: str,
        raw_endpoint: str | None,
    ) -> str:
        given = (raw_endpoint or "").strip()
        if connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            if given:
                _reject_unsafe_text(given, field_label="接口地址", roots=self._roots)
                if given != yt_discovery.OFFICIAL_BASE_URL:
                    raise AdminError(
                        422,
                        "endpoint_not_allowed",
                        f"YouTube 公开只读连接器锁定官方端点 {yt_discovery.OFFICIAL_BASE_URL}，禁止指定其他地址或凭据路径",
                    )
            return yt_discovery.OFFICIAL_BASE_URL

        if connector == find_tender.CONNECTOR and access_mode == "api":
            if given:
                _reject_unsafe_text(given, field_label="接口地址", roots=self._roots)
                if given != find_tender.API_URL or not find_tender.is_official(given):
                    raise AdminError(
                        422,
                        "endpoint_not_allowed",
                        f"Find a Tender 在线接口锁定官方端点 {find_tender.API_URL}，禁止指定其他地址或含凭据 URL",
                    )
            return find_tender.API_URL

        if access_mode in wb_mod.FILE_ACCESS_MODES:
            return _validate_safe_relative_ref(
                given,
                project_dir=self.wb.project_dir,
                extra_roots=self.wb.extra_roots,
                field_label="来源文件引用",
                expect_dir=False,
            )

        return _validate_https_url_no_creds(given, field_label="接口地址", roots=self._roots)

    def _validate_config_for_connector(
        self,
        connector: str,
        access_mode: str,
        raw_config: dict | None,
        *,
        existing_config: dict | None = None,
    ) -> dict:
        """按连接器白名单校验配置。

        - 编辑模式（existing_config 非 None）：以既有 config 深拷贝为底增量合并，空或部分 config
          绝不丢弃旧隐藏键或既有字段权限；且禁止通过编辑变更平台或来源身份配置键（须新建来源）。
        """

        is_edit = existing_config is not None
        provided = {k: v for k, v in (raw_config or {}).items() if v is not None}
        allowed_keys = set(_connector_editable_keys(connector, access_mode))
        disallowed = sorted(k for k in provided if k not in allowed_keys)
        if disallowed:
            raise AdminError(
                422,
                "config_field_not_allowed",
                f"当前连接器（{connector} / {access_mode}）不支持所提交的配置项：{', '.join(disallowed)}",
            )

        base = json.loads(json.dumps(existing_config)) if isinstance(existing_config, dict) else {}
        if is_edit and not provided:
            return base

        if connector == cfg_mod.YOUTUBE_PUBLIC_CONNECTOR:
            if is_edit:
                old_plat = str(base.get("platform") or "youtube").strip().lower()
                if "platform" in provided:
                    new_plat = str(provided["platform"]).strip().lower()
                    if new_plat != old_plat:
                        raise AdminError(
                            422,
                            "source_identity_immutable",
                            "禁止在编辑时更换数据源所属平台以沿用既有授权；平台变化请新建数据源并重新登记授权",
                        )
                out = dict(base)
                out.setdefault("platform", "youtube")
                return out
            plat = provided.get("platform", "youtube")
            if str(plat).strip().lower() != "youtube":
                raise AdminError(422, "invalid_parameter", "YouTube 公开只读连接器仅支持 platform=youtube")
            _, normalized = wb_mod._sanitize_youtube_source(yt_discovery.OFFICIAL_BASE_URL, {"platform": "youtube"})
            return normalized

        if connector == find_tender.CONNECTOR and access_mode == "api":
            out = dict(base) if is_edit else {}
            for key in _FIND_TENDER_API_CONFIG_KEYS:
                if key in provided:
                    out[key] = provided[key]
            if not is_edit:
                out.setdefault("stages", "tender")
                out.setdefault("page_size", 10)
                out.setdefault("max_window_minutes", 480)
                out.setdefault("default_preview_window_minutes", 60)
            return out

        if connector == cfg_mod.CREATOR_DISCOVERY_CONNECTOR:
            if is_edit:
                old_plat = str(base.get("platform") or "").strip().lower()
                if "platform" in provided:
                    new_plat = str(provided["platform"]).strip().lower()
                    if new_plat not in discovery.PLATFORMS:
                        raise AdminError(
                            422,
                            "invalid_parameter",
                            "博主发现导出连接器必须指定受支持的平台（youtube / tiktok / instagram）",
                        )
                    if new_plat != old_plat:
                        raise AdminError(
                            422,
                            "source_identity_immutable",
                            "禁止在编辑时更换数据源所属平台以沿用既有授权与字段权限；平台变化请新建数据源并重新登记授权与字段权限",
                        )
                out = dict(base)
                if "field_permissions" in provided:
                    existing_perms = (
                        dict(base["field_permissions"]) if isinstance(base.get("field_permissions"), dict) else {}
                    )
                    merged_perms = dict(existing_perms)
                    for f in discovery.PERMISSION_FIELDS:
                        if f not in merged_perms:
                            merged_perms[f] = "not_granted"
                        elif merged_perms[f] != discovery.GRANTED:
                            merged_perms[f] = "not_granted"
                    for k, v in provided["field_permissions"].items():
                        if v is not None:
                            merged_perms[k] = v
                    out["field_permissions"] = merged_perms
                return out

            platform = provided.get("platform")
            if not platform or str(platform).strip().lower() not in discovery.PLATFORMS:
                raise AdminError(
                    422,
                    "invalid_parameter",
                    "博主发现导出连接器必须指定受支持的平台（youtube / tiktok / instagram）",
                )
            merged_perms = {f: "not_granted" for f in discovery.PERMISSION_FIELDS}
            if "field_permissions" in provided:
                for k, v in provided["field_permissions"].items():
                    if v is not None:
                        merged_perms[k] = v
            return {
                "platform": str(platform).strip().lower(),
                "field_permissions": merged_perms,
            }

        if connector == "stackexchange-forum":
            out = dict(base) if is_edit else {}
            for key, val in provided.items():
                if key == "url":
                    clean_val = _validate_https_url_no_creds(str(val), field_label="论坛网址", roots=self._roots)
                    if is_edit and clean_val != str(base.get("url") or "").strip():
                        raise AdminError(
                            422,
                            "source_identity_immutable",
                            "禁止在编辑时更换来源站点、接口地址、模式或回放目录以沿用既有授权；来源身份变化请新建数据源并重新登记授权",
                        )
                    out["url"] = clean_val
                elif key == "replay_dir":
                    raw_dir = str(val).strip()
                    if raw_dir == "":
                        clean_dir = ""
                    else:
                        clean_dir = _validate_safe_relative_ref(
                            raw_dir,
                            project_dir=self.wb.project_dir,
                            extra_roots=self.wb.extra_roots,
                            field_label="论坛回放目录",
                            expect_dir=True,
                        )
                    if is_edit and clean_dir != str(base.get("replay_dir") or "").strip():
                        raise AdminError(
                            422,
                            "source_identity_immutable",
                            "禁止在编辑时更换来源站点、接口地址、模式或回放目录以沿用既有授权；来源身份变化请新建数据源并重新登记授权",
                        )
                    if clean_dir == "":
                        out.pop("replay_dir", None)
                    else:
                        out["replay_dir"] = clean_dir
                elif key in ("mode", "site"):
                    text = str(val).strip()
                    _reject_unsafe_text(text, field_label=f"配置项 {key}", roots=self._roots)
                    if is_edit and text != str(base.get(key) or "").strip():
                        raise AdminError(
                            422,
                            "source_identity_immutable",
                            "禁止在编辑时更换来源站点、接口地址、模式或回放目录以沿用既有授权；来源身份变化请新建数据源并重新登记授权",
                        )
                    out[key] = text
                elif key == "keywords":
                    clean_kws = []
                    for kw in val:
                        text = str(kw).strip()
                        _reject_unsafe_text(text, field_label="默认关键词", roots=self._roots)
                        if text:
                            clean_kws.append(text)
                    out["keywords"] = clean_kws
                else:
                    out[key] = val
            return out

        # find_tender replay_file / operator operator_file：编辑时保留既有隐藏键，新建为空对象
        return dict(base) if is_edit else {}

    def _check_text_fields(self, fields: dict[str, str | None]) -> None:
        labels = {
            "name": "数据源名称",
            "description": "描述",
            "data_scope": "允许的数据范围",
            "auth_subject": "授权对象与许可依据",
            "auth_record_ref": "授权记录引用",
            "auth_note": "授权与合规说明",
            "operator": "操作人",
        }
        for key, value in fields.items():
            if value is not None:
                _reject_unsafe_text(value, field_label=labels.get(key, key), roots=self._roots)

    def _lookup_replay_in(self, conn: sqlite3.Connection, scope: str, idem_key: str, digest: str) -> dict | None:
        row = conn.execute(
            "SELECT * FROM admin_source_writes WHERE scope = ? AND idem_key = ?",
            (scope, idem_key),
        ).fetchone()
        if row is None:
            return None
        found = dict(row)
        if found["digest"] != digest:
            raise AdminError(
                409,
                "idempotency_payload_mismatch",
                "幂等键已绑定不同的请求内容：请换用新的 idempotency_key 提交新变更",
            )
        return found

    def create_source(self, payload: dict, *, digest: str) -> dict:
        idem_key = str(payload["idempotency_key"]).strip()
        operator = str(payload["operator"]).strip()
        if not idem_key or not operator:
            raise AdminError(422, "invalid_parameter", "idempotency_key 与 operator 不能为空")

        name = str(payload["name"]).strip()
        if not name:
            raise AdminError(422, "invalid_parameter", "数据源名称不能为空")

        connector = str(payload["connector"]).strip()
        access_mode = str(payload["access_mode"]).strip()
        description = str(payload.get("description") or "").strip()
        data_scope = str(payload.get("data_scope") or "").strip()
        auth_subject = str(payload.get("auth_subject") or "").strip()
        auth_record_ref = str(payload["auth_record_ref"]).strip() if payload.get("auth_record_ref") is not None else ""
        auth_note = str(payload.get("auth_note") or "").strip()
        usage_policy = str(payload["usage_policy"])
        rate_limit = int(payload["rate_limit_per_hour"])

        self._check_text_fields({
            "name": name,
            "description": description,
            "data_scope": data_scope,
            "auth_subject": auth_subject,
            "auth_record_ref": auth_record_ref or None,
            "auth_note": auth_note,
            "operator": operator,
        })
        if auth_record_ref and (
            auth_record_ref.startswith(("/", "\\", "~"))
            or _WINDOWS_DRIVE_RE.match(auth_record_ref)
            or ".." in Path(auth_record_ref).parts
        ):
            raise AdminError(422, "config_path_not_allowed", "授权记录引用不接受本机绝对路径或目录跳转")

        spec = wb_mod.CONNECTORS.get(connector)
        if spec is None:
            raise AdminError(422, "unsupported_connector", "仅支持系统既有已注册的连接器，不支持未注册连接器")
        if access_mode not in spec["access_modes"]:
            raise AdminError(422, "unsupported_access_mode", "所选接入方式不受该连接器支持")
        if usage_policy not in wb_mod.USAGE_POLICIES:
            raise AdminError(422, "invalid_parameter", "无效的授权策略")
        if not (1 <= rate_limit <= 10000):
            raise AdminError(422, "invalid_parameter", "每小时频率上限须在 1–10000 之间")

        allowed_purposes = self._validate_purposes(list(payload.get("allowed_purposes") or []))
        endpoint_or_path = self._validate_endpoint_for_connector(
            connector, access_mode, payload.get("endpoint_or_path")
        )
        normalized_config = self._validate_config_for_connector(
            connector, access_mode, payload.get("config"), existing_config=None
        )

        scope = self._scope()
        now = wb_mod.utc_now()
        source_id = wb_mod.new_id("src")
        record_id = self._new_record_id()

        try:
            with contextlib.closing(self._connect_rw()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    prior = self._lookup_replay_in(conn, scope, idem_key, digest)
                    if prior is not None:
                        raise _Replay(prior)

                    purposes_json = json.dumps(allowed_purposes, ensure_ascii=False)
                    config_json = json.dumps(normalized_config, ensure_ascii=False)
                    source_digest = _source_config_digest({
                        "name": name,
                        "connector": connector,
                        "access_mode": access_mode,
                        "description": description,
                        "data_scope": data_scope,
                        "auth_subject": auth_subject,
                        "allowed_purposes": purposes_json,
                        "usage_policy": usage_policy,
                        "auth_note": auth_note,
                        "rate_limit_per_hour": rate_limit,
                        "endpoint_or_path": endpoint_or_path,
                        "config_json": config_json,
                        "status": "ready",
                    })
                    conn.execute(
                        """
                        INSERT INTO sources (
                            source_id, name, connector, access_mode, description, data_scope,
                            auth_subject, allowed_purposes, usage_policy, auth_note,
                            rate_limit_per_hour, endpoint_or_path, config_json, status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?)
                        """,
                        (
                            source_id,
                            name,
                            connector,
                            access_mode,
                            description,
                            data_scope,
                            auth_subject,
                            purposes_json,
                            usage_policy,
                            auth_note,
                            rate_limit,
                            endpoint_or_path,
                            config_json,
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO admin_source_meta (
                            source_id, version, auth_record_ref, updated_at, updated_by, source_digest
                        ) VALUES (?, 1, ?, ?, ?, ?)
                        """,
                        (source_id, auth_record_ref, now, operator, source_digest),
                    )
                    conn.execute(
                        """
                        INSERT INTO admin_source_writes (
                            scope, idem_key, digest, source_id, kind, record_id, operator, recorded_at
                        ) VALUES (?, ?, ?, ?, 'create', ?, ?, ?)
                        """,
                        (scope, idem_key, digest, source_id, record_id, operator, now),
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        except _Replay as replay:
            prior = replay.row
            return {
                "write": {
                    "record_id": prior["record_id"],
                    "kind": prior["kind"],
                    "source_id": prior["source_id"],
                    "operator": sanitize_text(prior["operator"], roots=self._roots),
                    "recorded_at": prior["recorded_at"],
                    "replayed": True,
                },
                "source": self.source_detail(prior["source_id"]),
            }

        return {
            "write": {
                "record_id": record_id,
                "kind": "create",
                "source_id": source_id,
                "operator": sanitize_text(operator, roots=self._roots),
                "recorded_at": now,
                "replayed": False,
            },
            "source": self.source_detail(source_id),
        }

    def edit_source(self, source_id: str, payload: dict, *, digest: str) -> dict:
        idem_key = str(payload["idempotency_key"]).strip()
        operator = str(payload["operator"]).strip()
        expected_version = int(payload["expected_version"])
        if not idem_key or not operator:
            raise AdminError(422, "invalid_parameter", "idempotency_key 与 operator 不能为空")

        # 先检查文本类输入（不依赖库内容，快速拒掉脱敏占位符、密钥、凭据 URL）
        self._check_text_fields({
            "name": payload.get("name"),
            "description": payload.get("description"),
            "data_scope": payload.get("data_scope"),
            "auth_subject": payload.get("auth_subject"),
            "auth_record_ref": payload.get("auth_record_ref"),
            "auth_note": payload.get("auth_note"),
            "operator": operator,
        })
        if payload.get("name") is not None and not str(payload["name"]).strip():
            raise AdminError(422, "invalid_parameter", "数据源名称不能为空")
        if payload.get("clear_auth_record_ref") and payload.get("auth_record_ref"):
            raise AdminError(422, "invalid_parameter", "clear_auth_record_ref 为 true 时不能同时传入 auth_record_ref")
        if payload.get("auth_record_ref") is not None:
            ref_val = str(payload["auth_record_ref"]).strip()
            if ref_val and (
                ref_val.startswith(("/", "\\", "~"))
                or _WINDOWS_DRIVE_RE.match(ref_val)
                or ".." in Path(ref_val).parts
            ):
                raise AdminError(422, "config_path_not_allowed", "授权记录引用不接受本机绝对路径或目录跳转")

        scope = self._scope(source_id)
        now = wb_mod.utc_now()
        record_id = self._new_record_id()

        try:
            with contextlib.closing(self._connect_rw()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    prior = self._lookup_replay_in(conn, scope, idem_key, digest)
                    if prior is not None:
                        raise _Replay(prior)

                    row = conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
                    if row is None:
                        raise AdminError(404, "not_found", "数据源不存在")
                    current = self._decode_source_row(row)

                    meta_row = conn.execute(
                        "SELECT * FROM admin_source_meta WHERE source_id = ?", (source_id,)
                    ).fetchone()
                    current_version = _effective_version(row, meta_row)
                    current_ref = str(meta_row["auth_record_ref"]) if meta_row is not None else ""

                    if current_version != expected_version:
                        raise AdminError(
                            409,
                            "version_conflict",
                            f"数据源已更新至版本 {current_version}（提交基于旧版本 {expected_version}），请刷新详情后重试",
                        )

                    new_name = current["name"] if payload.get("name") is None else str(payload["name"]).strip()
                    new_desc = (
                        current["description"]
                        if payload.get("description") is None
                        else str(payload["description"]).strip()
                    )
                    new_scope = (
                        current["data_scope"]
                        if payload.get("data_scope") is None
                        else str(payload["data_scope"]).strip()
                    )
                    new_subject = (
                        current["auth_subject"]
                        if payload.get("auth_subject") is None
                        else str(payload["auth_subject"]).strip()
                    )
                    new_note = (
                        current["auth_note"]
                        if payload.get("auth_note") is None
                        else str(payload["auth_note"]).strip()
                    )
                    if payload.get("clear_auth_record_ref"):
                        new_ref = ""
                    elif payload.get("auth_record_ref") is not None:
                        new_ref = str(payload["auth_record_ref"]).strip()
                    else:
                        new_ref = current_ref

                    new_policy = (
                        current["usage_policy"]
                        if payload.get("usage_policy") is None
                        else str(payload["usage_policy"])
                    )
                    if new_policy not in wb_mod.USAGE_POLICIES:
                        raise AdminError(422, "invalid_parameter", "无效的授权策略")

                    new_rate = (
                        int(current["rate_limit_per_hour"])
                        if payload.get("rate_limit_per_hour") is None
                        else int(payload["rate_limit_per_hour"])
                    )
                    if not (1 <= new_rate <= 10000):
                        raise AdminError(422, "invalid_parameter", "每小时频率上限须在 1–10000 之间")

                    new_purposes = (
                        list(current["allowed_purposes"])
                        if payload.get("allowed_purposes") is None
                        else self._validate_purposes(list(payload["allowed_purposes"]))
                    )

                    # 仅当显式传入 endpoint_or_path 时校验安全并禁止更换文件/地址（保护来源身份与脱敏原值）
                    if payload.get("endpoint_or_path") is not None:
                        candidate_endpoint = self._validate_endpoint_for_connector(
                            current["connector"],
                            current["access_mode"],
                            payload["endpoint_or_path"],
                        )
                        current_endpoint = str(current.get("endpoint_or_path") or "").strip()
                        if candidate_endpoint != current_endpoint:
                            raise AdminError(
                                422,
                                "source_identity_immutable",
                                "禁止在编辑时更换数据源文件或接口地址以沿用既有授权与字段权限；来源身份变化请新建数据源并重新登记授权",
                            )
                        new_endpoint = current["endpoint_or_path"]
                    else:
                        new_endpoint = current["endpoint_or_path"]

                    # 仅当显式传入 config 时校验并增量合并更新（空或部分 config 保留旧隐藏键与字段权限）
                    if payload.get("config") is not None:
                        new_config = self._validate_config_for_connector(
                            current["connector"],
                            current["access_mode"],
                            payload["config"],
                            existing_config=current["config"],
                        )
                    else:
                        new_config = current["config"]

                    next_version = current_version + 1
                    purposes_json = json.dumps(new_purposes, ensure_ascii=False)
                    config_json = json.dumps(new_config, ensure_ascii=False)
                    new_digest = _source_config_digest({
                        "name": new_name,
                        "connector": current["connector"],
                        "access_mode": current["access_mode"],
                        "description": new_desc,
                        "data_scope": new_scope,
                        "auth_subject": new_subject,
                        "allowed_purposes": purposes_json,
                        "usage_policy": new_policy,
                        "auth_note": new_note,
                        "rate_limit_per_hour": new_rate,
                        "endpoint_or_path": new_endpoint,
                        "config_json": config_json,
                        "status": current["status"],
                    })
                    conn.execute(
                        """
                        UPDATE sources
                        SET name = ?, description = ?, data_scope = ?, auth_subject = ?,
                            allowed_purposes = ?, usage_policy = ?, auth_note = ?,
                            rate_limit_per_hour = ?, endpoint_or_path = ?, config_json = ?, updated_at = ?
                        WHERE source_id = ?
                        """,
                        (
                            new_name,
                            new_desc,
                            new_scope,
                            new_subject,
                            purposes_json,
                            new_policy,
                            new_note,
                            new_rate,
                            new_endpoint,
                            config_json,
                            now,
                            source_id,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO admin_source_meta (
                            source_id, version, auth_record_ref, updated_at, updated_by, source_digest
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_id) DO UPDATE SET
                            version = excluded.version,
                            auth_record_ref = excluded.auth_record_ref,
                            updated_at = excluded.updated_at,
                            updated_by = excluded.updated_by,
                            source_digest = excluded.source_digest
                        """,
                        (source_id, next_version, new_ref, now, operator, new_digest),
                    )
                    conn.execute(
                        """
                        INSERT INTO admin_source_writes (
                            scope, idem_key, digest, source_id, kind, record_id, operator, recorded_at
                        ) VALUES (?, ?, ?, ?, 'edit', ?, ?, ?)
                        """,
                        (scope, idem_key, digest, source_id, record_id, operator, now),
                    )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        except _Replay as replay:
            prior = replay.row
            return {
                "write": {
                    "record_id": prior["record_id"],
                    "kind": prior["kind"],
                    "source_id": prior["source_id"],
                    "operator": sanitize_text(prior["operator"], roots=self._roots),
                    "recorded_at": prior["recorded_at"],
                    "replayed": True,
                },
                "source": self.source_detail(prior["source_id"]),
            }

        return {
            "write": {
                "record_id": record_id,
                "kind": "edit",
                "source_id": source_id,
                "operator": sanitize_text(operator, roots=self._roots),
                "recorded_at": now,
                "replayed": False,
            },
            "source": self.source_detail(source_id),
        }
