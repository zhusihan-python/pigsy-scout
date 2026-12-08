// M9 系统设置与数据源配置契约投影（对齐 api/openapi.json 经 npm run gen:api 生成的 schema.d.ts）：
// - GET  /api/v1/admin/settings          只读系统设置摘要（目录、来源汇总、平台授权矩阵、Scout 调度汇总、系统健康）
// - GET  /api/v1/admin/sources           只读数据源列表（筛选、排序、分页）
// - GET  /api/v1/admin/sources/{id}      只读数据源详情（版本、脱敏配置与 masked_fields、逐用途检查、受影响 Scout、影响说明）
// - POST /api/v1/admin/sources           新建数据源（CSRF + body.idempotency_key + 白名单安全引用）
// - POST /api/v1/admin/sources/{id}      编辑数据源（CSRF + expected_version 409 + body.idempotency_key + 脱敏字段省略保护）
// 约定：区分授权记录、凭据配置与平台实际验证；缺证据显示未知或待授权，不得视为已通；
// 脱敏占位不可覆盖原配置；绝不接收明文密钥、含凭据 URL 或任意本机路径；读取与保存不触发探测、调度 tick、外联或历史重算。
import { ApiError, isRecord, shape, str, type Check, type DataMode, type PathType } from './contract'
import type { AdminMeta, ScheduleView } from './manage'
import type { components } from './schema.d.ts'
import { withMode } from '@/data-mode'

type W<T extends keyof components['schemas']> = components['schemas'][T]

// ===== 契约投影类型（直接源自 schema.d.ts）=====

export type AdminSettingsData = W<'AdminSettingsData'>
export type SettingsCatalog = W<'SettingsCatalog'>
export type ConnectorCatalogItem = W<'ConnectorCatalogItem'>
export type PurposeCatalogItem = W<'PurposeCatalogItem'>
export type UsagePolicyCatalogItem = W<'UsagePolicyCatalogItem'>
export type FieldPermissionCatalogItem = W<'FieldPermissionCatalogItem'>
export type SettingsSourcesSummary = W<'SettingsSourcesSummary'>
export type PlatformAuthOverview = W<'PlatformAuthOverview'>
export type SettingsSchedulesBlock = W<'SettingsSchedulesBlock'>
export type SettingsSchedulerLoop = W<'SettingsSchedulerLoop'>
export type SettingsScheduleCounts = W<'SettingsScheduleCounts'>
export type SettingsScheduleItem = W<'SettingsScheduleItem'>
export type SettingsScheduleConfig = W<'SettingsScheduleConfig'>
export type SettingsRecentCollectionRun = W<'SettingsRecentCollectionRun'>
export type SettingsRecentScheduleRun = W<'SettingsRecentScheduleRun'>
export type SettingsM4ScheduleActions = W<'SettingsM4ScheduleActions'>
export type SettingsAnomaly = W<'SettingsAnomaly'>
export type SettingsHealthBlock = W<'SettingsHealthBlock'>
export type ServiceLivenessView = W<'ServiceLivenessView'>
export type WorkbenchBoundaryView = W<'WorkbenchBoundaryView'>
export type DataFreshnessView = W<'DataFreshnessView'>
export type ExternalPlatformHealthView = W<'ExternalPlatformHealthView'>
export type HealthAnomaliesView = W<'HealthAnomaliesView'>

export type AdminSourcesData = W<'AdminSourcesData'>
export type AdminSourceItem = W<'AdminSourceItem'>
export type AdminSourceDetail = W<'AdminSourceDetail'>
export type AdminSourceWriteResult = W<'AdminSourceWriteResult'>
export type AdminSourceWrite = W<'AdminSourceWrite'>
export type SourceAuthorizationState = W<'SourceAuthorizationState'>
export type SourceCredentialState = W<'SourceCredentialState'>
export type SourceVerificationState = W<'SourceVerificationState'>
export type SourceRateLimitState = W<'SourceRateLimitState'>
export type SourceConfigView = W<'SourceConfigView'>
export type SourceConfigInput = W<'SourceConfigInput'>
export type PurposeCheck = W<'PurposeCheck'>
export type AffectedScoutRef = W<'AffectedScoutRef'>
export type SourceImpactSummary = W<'SourceImpactSummary'>
export type SourceCreateBody = W<'SourceCreateBody'>
export type SourceEditBody = W<'SourceEditBody'>
export type UsagePolicy = SourceCreateBody['usage_policy']
export type SourceSort = AdminSourcesData['sort']
export type SourceOrder = AdminSourcesData['order']

export interface SettingsEnvelope<T> {
  data: T
  meta: AdminMeta
}

export interface SettingsSourceQuery {
  q?: string
  connector?: string
  access_mode?: string
  usage_policy?: UsagePolicy
  purpose?: string
  recorded_only?: boolean
  page?: number
  page_size?: number
  sort?: SourceSort
  order?: SourceOrder
}

export interface SettingsApi {
  summary: (signal?: AbortSignal) => Promise<SettingsEnvelope<AdminSettingsData>>
  listSources: (query: SettingsSourceQuery, signal?: AbortSignal) => Promise<SettingsEnvelope<AdminSourcesData>>
  sourceDetail: (sourceId: string, signal?: AbortSignal) => Promise<SettingsEnvelope<AdminSourceDetail>>
  createSource: (body: SourceCreateBody) => Promise<SettingsEnvelope<AdminSourceWriteResult>>
  editSource: (sourceId: string, body: SourceEditBody) => Promise<SettingsEnvelope<AdminSourceWriteResult>>
}

// ===== 运行时形状校验（SETTINGS_CHECKS）：响应不符合契约时抛 contract_mismatch =====

const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const bool: Check = (v, p) => (typeof v === 'boolean' ? null : `${p} 应为布尔值`)
const nullable =
  (check: Check): Check =>
  (v, p) =>
    v === null ? null : check(v, p)
const listOf =
  (item: Check): Check =>
  (v, p) => {
    if (!Array.isArray(v)) return `${p} 应为数组`
    for (const [i, entry] of v.entries()) {
      const problem = item(entry, `${p}[${i}]`)
      if (problem) return problem
    }
    return null
  }
const obj: Check = (v, p) => (isRecord(v) ? null : `${p} 应为对象`)
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    typeof v === 'string' && values.includes(v) ? null : `${p} 应为 ${values.join(' | ')}`

const USAGE_POLICY_CHECK = oneOf(['allowed', 'forbidden', 'missing_auth'])

const SOURCE_AUTH_CHECK = shape({
  usage_policy: USAGE_POLICY_CHECK,
  usage_policy_label: str,
  status: oneOf(['allowed', 'forbidden', 'missing_auth', 'purpose_mismatch']),
  allowed: bool,
  pre_collection_intercept: bool,
  auth_subject: str,
  auth_record_ref: nullable(str),
  allowed_purposes: listOf(str),
  auth_note: str,
  reason: str,
  next_step: nullable(str),
  replay_only_blocked: bool,
  replay_only_reason: nullable(str),
})

const SOURCE_CRED_CHECK = shape({
  requirement: oneOf(['none', 'server_api_key_file']),
  status: oneOf(['not_required', 'configured', 'not_configured']),
  accepts_api_input: bool,
  reason: str,
  next_step: nullable(str),
})

const SOURCE_VERIFY_CHECK = shape({
  status: oneOf(['verified_historical', 'local_verified', 'last_run_failed', 'blocked', 'pending_authorization', 'unknown']),
  status_label: str,
  live_platform_verified: bool,
  evidence_run_id: nullable(str),
  evidence_at: nullable(str),
  evidence_data_class: nullable(str),
  last_error: nullable(str),
  note: str,
})

const SOURCE_RATE_CHECK = shape({
  limit_per_hour: int,
  used_last_hour: int,
  remaining_last_hour: int,
  allowed_now: bool,
  reason: str,
})

const SOURCE_ITEM_FIELDS: Record<string, Check> = {
  source_id: str,
  name: str,
  connector: str,
  connector_label: str,
  connector_registered: bool,
  access_mode: str,
  access_mode_label: str,
  is_recorded: bool,
  path_types: listOf(str),
  description: str,
  data_scope: str,
  endpoint_or_path: str,
  endpoint_masked: bool,
  version: int,
  rate_limit: SOURCE_RATE_CHECK,
  authorization: SOURCE_AUTH_CHECK,
  credential: SOURCE_CRED_CHECK,
  verification: SOURCE_VERIFY_CHECK,
  affected_scout_count: int,
  enabled_scout_count: int,
  scheduled_scout_count: int,
  last_run_at: nullable(str),
  last_result_summary: nullable(str),
  created_at: str,
  updated_at: str,
  updated_by: nullable(str),
}

const SOURCE_ITEM_CHECK = shape(SOURCE_ITEM_FIELDS)

const SOURCE_DETAIL_CHECK = shape({
  ...SOURCE_ITEM_FIELDS,
  config: obj,
  masked_fields: listOf(str),
  purpose_checks: listOf(
    shape({
      purpose: str,
      label: str,
      configured: bool,
      allowed: bool,
      status: str,
      reason: str,
    }),
  ),
  affected_scouts: listOf(
    shape({
      scout_id: str,
      name: str,
      path_type: str,
      scout_status: str,
      uses_in_latest: bool,
      uses_in_active: bool,
      uses_in_schedule: bool,
      matched_versions: int,
      schedule_enabled: nullable(bool),
    }),
  ),
  impact: shape({
    affected_scout_count: int,
    enabled_scout_count: int,
    scheduled_scout_count: int,
    note: str,
  }),
  editable_config_keys: listOf(str),
  endpoint_fixed: bool,
  endpoint_hint: str,
})

const SETTINGS_SUMMARY_CHECK = shape({
  source_kind: oneOf(['workbench']),
  replay_only: bool,
  side_effect_notice: str,
  catalog: shape({
    connectors: listOf(
      shape({
        connector: str,
        label: str,
        access_modes: listOf(str),
        access_mode_labels: listOf(str),
        default_purpose: str,
        path_types: listOf(str),
        credential_requirement: oneOf(['none', 'server_api_key_file']),
        endpoint_fixed_modes: listOf(str),
        official_endpoint: nullable(str),
        editable_config_keys: listOf(str),
      }),
    ),
    purposes: listOf(shape({ purpose: str, label: str })),
    usage_policies: listOf(shape({ policy: USAGE_POLICY_CHECK, label: str })),
    field_permissions: listOf(shape({ field: str, label: str, self_disclosed_only: bool, display_only: bool })),
  }),
  sources_summary: shape({
    total: int,
    authorized: int,
    missing_auth: int,
    forbidden: int,
    purpose_mismatch: int,
    recorded_count: int,
    live_count: int,
    replay_only_blocked_count: int,
  }),
  platforms: listOf(
    shape({
      platform_id: str,
      name: str,
      integration_status: oneOf(['registered', 'candidate']),
      data_content: str,
      source_ids: listOf(str),
      source_count: int,
      authorization_status: str,
      authorization_summary: str,
      credential_requirement: str,
      credential_status: str,
      credential_summary: str,
      verification_status: str,
      live_platform_verified: bool,
      verification_summary: str,
      next_step: nullable(str),
      doc_url: nullable(str),
    }),
  ),
  schedules: shape({
    scheduler: shape({
      automatic: bool,
      interval_seconds: nullable(int),
      state: oneOf(['running', 'disabled']),
      last_tick_at: nullable(str),
      last_error: nullable(str),
      note: str,
    }),
    counts: shape({
      total_scouts: int,
      enabled_scouts: int,
      configured_schedules: int,
      schedule_enabled: int,
      schedule_paused: int,
      currently_running: int,
      with_recent_anomalies: int,
    }),
    items: listOf(
      shape({
        scout_id: str,
        name: str,
        path_type: str,
        scout_status: str,
        schedule_configured: bool,
        schedule_enabled: nullable(bool),
        actually_running: bool,
        next_run_at: nullable(str),
        freshness_status: str,
        anomalies: listOf(shape({ code: str, severity: str, target_kind: str, message: str })),
        m4_actions: shape({
          can_edit_schedule: bool,
          can_pause: bool,
          can_resume: bool,
          schedule_endpoint: str,
          pause_endpoint: str,
          resume_endpoint: str,
        }),
      }),
    ),
  }),
  health: shape({
    service: shape({ api_status: str, api_version: str, legacy_url: str, legacy_status: str, legacy_note: str, checked_at: str }),
    workbench: shape({
      mode: oneOf(['admin']),
      write_enabled: bool,
      writer_lock_held: bool,
      replay_only: bool,
      real_frozen_configured: bool,
      real_frozen_batch_count: int,
      data_scope_note: str,
    }),
    data_freshness: shape({
      status: oneOf(['has_data', 'no_runs_yet']),
      latest_collection_run_at: nullable(str),
      latest_succeeded_collection_at: nullable(str),
      latest_schedule_run_at: nullable(str),
      latest_succeeded_schedule_at: nullable(str),
      latest_source_updated_at: nullable(str),
      note: str,
    }),
    external_platforms: shape({
      live_probe_performed: bool,
      summary_status: oneOf(['not_probed_online']),
      sources_total: int,
      sources_authorized: int,
      sources_missing_auth: int,
      sources_forbidden: int,
      sources_with_live_evidence: int,
      sources_unknown_verification: int,
      note: str,
    }),
    anomalies: shape({
      total_anomalies: int,
      failed_collection_runs: int,
      blocked_collection_runs: int,
      failed_or_partial_schedule_runs: int,
      interrupted_schedule_runs: int,
      items: listOf(shape({ code: str, severity: str, target_kind: str, message: str })),
    }),
  }),
})

const SOURCES_LIST_CHECK = shape({
  items: listOf(SOURCE_ITEM_CHECK),
  total: int,
  page: int,
  page_size: int,
  sort: str,
  order: oneOf(['asc', 'desc']),
  applied_filters: obj,
  filter_options: shape({
    connectors: listOf(str),
    access_modes: listOf(str),
    usage_policies: listOf(USAGE_POLICY_CHECK),
    purposes: listOf(str),
  }),
})

const SOURCE_WRITE_CHECK = shape({
  write: shape({
    record_id: str,
    kind: oneOf(['create', 'edit']),
    source_id: str,
    operator: str,
    recorded_at: str,
    replayed: bool,
  }),
  source: SOURCE_DETAIL_CHECK,
})

export const SETTINGS_CHECKS = {
  summary: SETTINGS_SUMMARY_CHECK,
  sources: SOURCES_LIST_CHECK,
  detail: SOURCE_DETAIL_CHECK,
  write: SOURCE_WRITE_CHECK,
} as const

// ===== 词汇表与格式化（未知值原样显示）=====

export const USAGE_POLICIES: readonly UsagePolicy[] = ['allowed', 'forbidden', 'missing_auth'] as const

export const PURPOSE_OPTIONS: readonly { id: string; label: string }[] = [
  { id: 'procurement_scouting', label: '公开采购商机探测' },
  { id: 'creator_scouting', label: '博主定制需求评估' },
  { id: 'forum_scouting', label: '社区公开帖子需求探测' },
  { id: 'commercial_outreach', label: '未经授权的商业外联（受限示例）' },
] as const

export const USAGE_POLICY_LABEL: Record<string, string> = {
  allowed: '已授权 · 允许采集',
  forbidden: '禁止用途 · 阻断采集',
  missing_auth: '缺少授权 · 待补充',
}

export const ACCESS_MODE_LABEL: Record<string, string> = {
  api: '公开接口（API）',
  replay_file: '录制回放文件',
  operator_file: '运营授权文件',
  creator_export_file: '合规导出文件',
  youtube_public_api: 'YouTube 公开只读接口',
}

export const PURPOSE_LABEL: Record<string, string> = {
  procurement_scouting: '公开采购商机探测',
  creator_scouting: '博主定制需求评估',
  forum_scouting: '社区公开帖子需求探测',
  commercial_outreach: '未经授权的商业外联（受限示例）',
}

export const CONNECTOR_LABEL: Record<string, string> = {
  find_tender: 'Find a Tender（英国公共采购）',
  operator: '博主授权运营输入（路径 B）',
  creator_discovery: '博主发现合规导出（路径 B）',
  youtube_public_api: 'YouTube Data API v3（公开只读）',
  'stackexchange-forum': 'Stack Exchange 公开论坛',
}

export const PLATFORM_AUTH_STATUS_LABEL: Record<string, string> = {
  authorized: '已登记授权',
  partial: '部分已授权',
  forbidden: '禁止采集',
  missing_auth: '缺少授权',
  pending_integration: '候选平台（待接入）',
}

export const CREDENTIAL_STATUS_LABEL: Record<string, string> = {
  not_required: '无需凭据',
  configured: '服务端已配置凭据',
  not_configured: '服务端未配置凭据',
}

export const VERIFICATION_STATUS_LABEL: Record<string, string> = {
  verified_historical: '已有历史真实运行证据',
  local_verified: '仅本地录制/回放验证',
  last_run_failed: '最近运行失败',
  blocked: '采集前阻断',
  pending_authorization: '待授权（未验证）',
  unknown: '未知（缺验证证据）',
}

export const SCHEDULE_FRESHNESS_LABEL: Record<string, string> = {
  recorded_succeeded: '已有成功运行记录',
  last_run_unsuccessful: '最近运行未成功',
  no_runs: '尚无运行记录',
}

export const DATA_FRESHNESS_LABEL: Record<string, string> = {
  has_data: '已有运行/配置时间戳',
  no_runs_yet: '暂无采集运行记录',
}

export const SCHEDULER_STATE_LABEL: Record<string, string> = {
  running: '自动调度运行中',
  disabled: '自动调度未开启',
  unknown: '未知',
}

export const SERVICE_STATUS_LABEL: Record<string, string> = {
  ok: '服务存活',
  degraded: '服务降级',
  unavailable: '服务不可用',
  unknown: '未知（无存活证据）',
}

export function labelOf(table: Record<string, string>, value: string | null | undefined, fallback = '未知'): string {
  if (!value) return fallback
  return table[value] ?? value
}

export function toPathType(raw: string): PathType {
  return raw === 'creator' ? 'creator' : 'procurement'
}

/** 将 SettingsScheduleConfig 转为 M4 ScheduleView（字段完全同构） */
export function asScheduleView(cfg: SettingsScheduleConfig | null): ScheduleView | null {
  return cfg
}

// ===== 脱敏占位识别与安全输入校验（与 api/settings.py 保持一致）=====

const MASKED_PATTERNS: readonly RegExp[] = [
  /\[(?:路径|REDACTED|已脱敏|MASKED|SECRET|脱敏|服务端保管)\]/i,
  /<(?:redacted|masked|secret)>/i,
  /\*{3,}|•{3,}|●{3,}/,
]

export function isMaskedPlaceholder(value: string): boolean {
  const trimmed = value.trim()
  if (!trimmed) return false
  return MASKED_PATTERNS.some((pattern) => pattern.test(trimmed))
}

const CREDENTIAL_URL_RE = /^[a-z][a-z0-9+.-]*:\/\/[^/\s@]+:[^/\s@]*@/i
const SECRET_QUERY_RE = /(?:[?&#]|^|\s)(?:api[_-]?key|access[_-]?token|client[_-]?secret|secret[_-]?key|password|passwd|token)\s*=\s*\S+/i
const SECRET_TOKEN_RE = /\b(?:AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{16,}|ghp_[0-9A-Za-z]{20,}|Bearer\s+[A-Za-z0-9._-]{16,})\b/
const ARBITRARY_LOCAL_PATH_RE = /^(?:\/|~\/|[A-Za-z]:\\|file:\/\/)/i
const PATH_TRAVERSAL_RE = /(?:^|[\\/])\.\.(?:[\\/]|$)/

export function detectUnsafeInput(value: string): string | null {
  const text = value.trim()
  if (!text) return null
  if (CREDENTIAL_URL_RE.test(text)) return '禁止填写包含用户名或密码凭据的 URL'
  if (SECRET_QUERY_RE.test(text) || SECRET_TOKEN_RE.test(text)) {
    return '禁止输入明文密钥、Token 或密码；凭据须由本机服务端单独保管'
  }
  if (ARBITRARY_LOCAL_PATH_RE.test(text) || PATH_TRAVERSAL_RE.test(text)) {
    return '禁止填写任意本机绝对路径或上级目录跳转（..）；请仅填写允许目录内的相对引用或官方 HTTPS 端点'
  }
  return null
}

// ===== 表单草稿、校验、载荷构造与影响范围计算 =====

export interface SourceDraft {
  name: string
  connector: string
  access_mode: string
  description: string
  data_scope: string
  auth_subject: string
  auth_record_ref: string
  auth_note: string
  allowed_purposes: string[]
  usage_policy: UsagePolicy
  rate_limit_per_hour: number | null
  endpoint_or_path: string
  /** 仅当连接器 editable_config_keys 包含 platform 时生效（youtube / tiktok / instagram） */
  config_platform: '' | 'youtube' | 'tiktok' | 'instagram'
  operator: string
}

export const EMPTY_SOURCE_DRAFT: SourceDraft = {
  name: '',
  connector: '',
  access_mode: '',
  description: '',
  data_scope: '',
  auth_subject: '',
  auth_record_ref: '',
  auth_note: '',
  allowed_purposes: [],
  usage_policy: 'missing_auth',
  rate_limit_per_hour: 30,
  endpoint_or_path: '',
  config_platform: '',
  operator: '',
}

export function isFixedEndpointMode(
  connector: string,
  accessMode: string,
  catalog?: readonly ConnectorCatalogItem[],
  initial?: AdminSourceDetail | null,
): boolean {
  if (initial) return initial.endpoint_fixed
  const spec = catalog?.find((c) => c.connector === connector)
  if (spec) return spec.endpoint_fixed_modes.includes(accessMode)
  return connector === 'youtube_public_api' || (connector === 'find_tender' && accessMode === 'api')
}

export function supportsPlatformConfig(
  connector: string,
  catalog?: readonly ConnectorCatalogItem[],
  initial?: AdminSourceDetail | null,
): boolean {
  if (initial) return initial.editable_config_keys.includes('platform')
  const spec = catalog?.find((c) => c.connector === connector)
  if (spec) return spec.editable_config_keys.includes('platform')
  return connector === 'creator_discovery' || connector === 'youtube_public_api'
}

export function sourceDraftFromDetail(detail: AdminSourceDetail, operator = ''): SourceDraft {
  const rawPlatform = detail.config?.platform
  const config_platform: SourceDraft['config_platform'] =
    rawPlatform === 'youtube' || rawPlatform === 'tiktok' || rawPlatform === 'instagram' ? rawPlatform : ''
  return {
    name: detail.name,
    connector: detail.connector,
    access_mode: detail.access_mode,
    description: detail.description,
    data_scope: detail.data_scope,
    auth_subject: detail.authorization.auth_subject,
    auth_record_ref: detail.authorization.auth_record_ref ?? '',
    auth_note: detail.authorization.auth_note,
    allowed_purposes: [...detail.authorization.allowed_purposes],
    usage_policy: detail.authorization.usage_policy,
    rate_limit_per_hour: detail.rate_limit.limit_per_hour,
    endpoint_or_path: detail.endpoint_or_path,
    config_platform,
    operator,
  }
}

export interface SourceValidationOptions {
  mode: 'create' | 'edit'
  initial?: AdminSourceDetail | null
  connectors?: readonly ConnectorCatalogItem[]
}

function isFieldUnchangedMasked(
  fieldName: string,
  currentValue: string,
  initialValue: string,
  initial: AdminSourceDetail | null | undefined,
): boolean {
  if (!initial) return false
  const isMasked =
    initial.masked_fields.includes(fieldName) || (fieldName === 'endpoint_or_path' && initial.endpoint_masked)
  return isMasked && currentValue.trim() === initialValue.trim()
}

export function validateSourceDraft(draft: SourceDraft, opts: SourceValidationOptions): string[] {
  const problems: string[] = []
  if (!draft.operator.trim()) problems.push('请填写操作人（写入审计记录，必填）')
  if (draft.operator.trim().length > 100) problems.push('操作人长度不能超过 100 字')
  if (!draft.name.trim()) problems.push('请填写数据源名称')
  if (draft.name.trim().length > 200) problems.push('数据源名称不能超过 200 字')
  if (!draft.connector.trim()) problems.push('请选择连接器')
  if (!draft.access_mode.trim()) problems.push('请选择接入方式')

  const spec = opts.connectors?.find((c) => c.connector === draft.connector)
  if (spec && draft.access_mode && !spec.access_modes.includes(draft.access_mode)) {
    problems.push(`连接器 ${spec.label} 不支持接入方式 ${labelOf(ACCESS_MODE_LABEL, draft.access_mode)}`)
  }

  if (
    draft.rate_limit_per_hour === null ||
    !Number.isInteger(draft.rate_limit_per_hour) ||
    draft.rate_limit_per_hour < 1 ||
    draft.rate_limit_per_hour > 10000
  ) {
    problems.push('每小时频率上限须为 1–10000 的整数')
  }

  if (draft.usage_policy === 'allowed') {
    if (!draft.auth_subject.trim()) problems.push('授权策略为「已授权」时必须填写授权对象')
    if (draft.allowed_purposes.length === 0) problems.push('授权策略为「已授权」时至少选择一个允许用途')
  }

  if (opts.mode === 'edit' && opts.initial) {
    if (draft.endpoint_or_path.trim() !== opts.initial.endpoint_or_path.trim()) {
      problems.push('编辑模式锁定文件/端点地址，不可修改；如需更换来源身份请新建数据源')
    }
    const prevPlatform = typeof opts.initial.config?.platform === 'string' ? opts.initial.config.platform : ''
    if (draft.config_platform !== prevPlatform) {
      problems.push('编辑模式锁定来源平台，不可修改；如需更换来源身份请新建数据源')
    }
  } else {
    const fixedEndpoint = isFixedEndpointMode(draft.connector, draft.access_mode, opts.connectors, opts.initial)
    if (!fixedEndpoint) {
      if (!draft.endpoint_or_path.trim()) {
        problems.push('请填写安全接口地址或允许目录内的相对路径引用')
      } else if (isMaskedPlaceholder(draft.endpoint_or_path)) {
        problems.push('脱敏占位不可作为新配置保存，请填写合法的安全引用或保留原脱敏值不变')
      } else {
        const unsafe = detectUnsafeInput(draft.endpoint_or_path)
        if (unsafe) problems.push(`安全端点/引用无效：${unsafe}`)
      }
    }
  }

  const textChecks: readonly [string, string, string, string][] = [
    ['name', '数据源名称', draft.name, opts.initial?.name ?? ''],
    ['description', '用途说明', draft.description, opts.initial?.description ?? ''],
    ['data_scope', '数据范围', draft.data_scope, opts.initial?.data_scope ?? ''],
    ['auth_subject', '授权对象', draft.auth_subject, opts.initial?.authorization.auth_subject ?? ''],
    ['auth_record_ref', '授权记录引用', draft.auth_record_ref, opts.initial?.authorization.auth_record_ref ?? ''],
    ['auth_note', '授权说明', draft.auth_note, opts.initial?.authorization.auth_note ?? ''],
  ]

  for (const [key, label, value, prev] of textChecks) {
    const trimmed = value.trim()
    if (!trimmed) continue
    if (opts.mode === 'edit' && isFieldUnchangedMasked(key, value, prev, opts.initial)) continue
    if (isMaskedPlaceholder(trimmed)) {
      problems.push(`${label}包含脱敏占位文本，不可作为新配置提交`)
      continue
    }
    if (CREDENTIAL_URL_RE.test(trimmed) || SECRET_QUERY_RE.test(trimmed) || SECRET_TOKEN_RE.test(trimmed)) {
      problems.push(`${label}包含疑似明文密钥或含凭据链接，已拒绝提交`)
      continue
    }
    if (key === 'auth_record_ref' && (ARBITRARY_LOCAL_PATH_RE.test(trimmed) || PATH_TRAVERSAL_RE.test(trimmed))) {
      problems.push('授权记录引用不接受本机绝对路径或上级目录跳转（..）')
    }
  }

  return problems
}

export function buildSourceCreateBody(
  draft: SourceDraft,
  idempotencyKey: string,
  connectors?: readonly ConnectorCatalogItem[],
): SourceCreateBody {
  const fixed = isFixedEndpointMode(draft.connector, draft.access_mode, connectors, null)
  const spec = connectors?.find((c) => c.connector === draft.connector)
  const usePlatform = supportsPlatformConfig(draft.connector, connectors, null)
  const config: SourceConfigInput | null =
    usePlatform && draft.config_platform ? { platform: draft.config_platform } : null

  return {
    name: draft.name.trim(),
    connector: draft.connector.trim(),
    access_mode: draft.access_mode.trim(),
    description: draft.description.trim(),
    data_scope: draft.data_scope.trim(),
    auth_subject: draft.auth_subject.trim(),
    auth_record_ref: draft.auth_record_ref.trim() || null,
    auth_note: draft.auth_note.trim(),
    allowed_purposes: [...draft.allowed_purposes],
    usage_policy: draft.usage_policy,
    rate_limit_per_hour: draft.rate_limit_per_hour ?? 30,
    endpoint_or_path: fixed ? (spec?.official_endpoint ?? null) : draft.endpoint_or_path.trim() || null,
    ...(config ? { config } : {}),
    idempotency_key: idempotencyKey,
    operator: draft.operator.trim(),
  }
}

/**
 * 构造编辑请求体：
 * - 任何属于 detail.masked_fields 且用户未改动的字段全部省略，确保脱敏占位绝不覆盖服务端原配置；
 * - 编辑模式锁定来源身份（连接器、接入方式、来源平台、文件/端点地址），始终省略 endpoint_or_path 与 config；
 * - 明确清空原本非空且未脱敏的 auth_record_ref 时发送 clear_auth_record_ref: true。
 */
export function buildSourceEditBody(
  draft: SourceDraft,
  initial: AdminSourceDetail,
  idempotencyKey: string,
): SourceEditBody {
  const body: SourceEditBody = {
    expected_version: initial.version,
    idempotency_key: idempotencyKey,
    operator: draft.operator.trim(),
    clear_auth_record_ref: false,
    allowed_purposes: [...draft.allowed_purposes],
    usage_policy: draft.usage_policy,
    rate_limit_per_hour: draft.rate_limit_per_hour ?? initial.rate_limit.limit_per_hour,
  }

  if (!isFieldUnchangedMasked('name', draft.name, initial.name, initial)) {
    body.name = draft.name.trim()
  }
  if (!isFieldUnchangedMasked('description', draft.description, initial.description, initial)) {
    body.description = draft.description.trim()
  }
  if (!isFieldUnchangedMasked('data_scope', draft.data_scope, initial.data_scope, initial)) {
    body.data_scope = draft.data_scope.trim()
  }
  if (!isFieldUnchangedMasked('auth_subject', draft.auth_subject, initial.authorization.auth_subject, initial)) {
    body.auth_subject = draft.auth_subject.trim()
  }
  if (!isFieldUnchangedMasked('auth_note', draft.auth_note, initial.authorization.auth_note, initial)) {
    body.auth_note = draft.auth_note.trim()
  }

  const prevRef = initial.authorization.auth_record_ref ?? ''
  const nextRef = draft.auth_record_ref.trim()
  if (!isFieldUnchangedMasked('auth_record_ref', draft.auth_record_ref, prevRef, initial)) {
    if (!nextRef && prevRef) {
      body.clear_auth_record_ref = true
    } else if (nextRef) {
      body.auth_record_ref = nextRef
    }
  }

  return body
}

export interface SourceDetailDiffItem {
  label: string
  before: string
  after: string
}

const fmtDiffValue = (raw: string | null | undefined): string => {
  const trimmed = (raw ?? '').trim()
  return trimmed || '（空）'
}

const fmtPurposeList = (purposes: readonly string[]): string => {
  if (purposes.length === 0) return '（无）'
  return [...purposes]
    .sort()
    .map((p) => labelOf(PURPOSE_LABEL, p))
    .join('、')
}

/** 对比编辑基线与服务端最新版本之间的字段变更，用于后台刷新或 409 冲突时展示差异 */
export function diffSourceDetails(baseline: AdminSourceDetail, latest: AdminSourceDetail): SourceDetailDiffItem[] {
  const pairs: readonly [string, string, string][] = [
    ['数据源名称', fmtDiffValue(baseline.name), fmtDiffValue(latest.name)],
    ['数据范围', fmtDiffValue(baseline.data_scope), fmtDiffValue(latest.data_scope)],
    ['用途与来源说明', fmtDiffValue(baseline.description), fmtDiffValue(latest.description)],
    [
      '每小时频率上限',
      `${baseline.rate_limit.limit_per_hour} 次/小时`,
      `${latest.rate_limit.limit_per_hour} 次/小时`,
    ],
    [
      '授权策略',
      labelOf(USAGE_POLICY_LABEL, baseline.authorization.usage_policy),
      labelOf(USAGE_POLICY_LABEL, latest.authorization.usage_policy),
    ],
    ['授权主体', fmtDiffValue(baseline.authorization.auth_subject), fmtDiffValue(latest.authorization.auth_subject)],
    [
      '授权记录引用',
      fmtDiffValue(baseline.authorization.auth_record_ref),
      fmtDiffValue(latest.authorization.auth_record_ref),
    ],
    ['授权说明', fmtDiffValue(baseline.authorization.auth_note), fmtDiffValue(latest.authorization.auth_note)],
    [
      '允许用途',
      fmtPurposeList(baseline.authorization.allowed_purposes),
      fmtPurposeList(latest.authorization.allowed_purposes),
    ],
    [
      '来源平台',
      fmtDiffValue(typeof baseline.config?.platform === 'string' ? baseline.config.platform : ''),
      fmtDiffValue(typeof latest.config?.platform === 'string' ? latest.config.platform : ''),
    ],
    ['文件/端点地址', fmtDiffValue(baseline.endpoint_or_path), fmtDiffValue(latest.endpoint_or_path)],
  ]
  return pairs
    .filter(([, before, after]) => before !== after)
    .map(([label, before, after]) => ({ label, before, after }))
}

export interface SourceImpactView {
  affectedScouts: AffectedScoutRef[]
  enabledScoutCount: number
  scheduledScoutCount: number
  severity: 'info' | 'warning'
  highlights: string[]
  noSideEffectNote: string
}

/** 保存前影响范围说明：结合服务端 impact 与当前草稿变更，明确列出受影响 Scout 与无副作用声明 */
export function computeSourceImpact(draft: SourceDraft, initial: AdminSourceDetail | null): SourceImpactView {
  const affectedScouts = initial?.affected_scouts ?? []
  const enabledScoutCount = initial?.enabled_scout_count ?? 0
  const scheduledScoutCount = initial?.scheduled_scout_count ?? 0
  const highlights: string[] = []
  let severity: 'info' | 'warning' = 'info'

  if (!initial) {
    highlights.push('新建数据源仅登记连接器与授权策略，尚未绑定任何 Scout。')
    if (draft.usage_policy !== 'allowed') {
      highlights.push(`当前策略为「${labelOf(USAGE_POLICY_LABEL, draft.usage_policy)}」，后续若被 Scout 选用将在采集请求前自动拦截。`)
      severity = 'warning'
    } else {
      highlights.push('标记为「已授权」仅代表已登记授权记录，不等同于凭据已配置或平台实际验证通过。')
    }
  } else {
    if (initial.impact.note) {
      highlights.push(initial.impact.note)
    } else if (affectedScouts.length > 0) {
      highlights.push(
        `当前关联 ${affectedScouts.length} 个 Scout（已启用 ${enabledScoutCount} 个、已开启定时 ${scheduledScoutCount} 个），新配置将在下次运行时生效。`,
      )
    } else {
      highlights.push('当前没有 Scout 绑定该数据源，修改仅影响后续新绑定的探测流程。')
    }

    const prevPolicy = initial.authorization.usage_policy
    if (prevPolicy !== draft.usage_policy) {
      if (draft.usage_policy === 'forbidden' || draft.usage_policy === 'missing_auth') {
        severity = 'warning'
        highlights.push(
          `授权策略将从「${labelOf(USAGE_POLICY_LABEL, prevPolicy)}」收紧为「${labelOf(USAGE_POLICY_LABEL, draft.usage_policy)}」：关联 Scout 的后续运行会在发请求前被拦截。`,
        )
      } else {
        highlights.push(
          `授权策略将调整为「${labelOf(USAGE_POLICY_LABEL, draft.usage_policy)}」：仍须同时满足用途匹配、服务端凭据（若需要）及平台实际验证证据。`,
        )
      }
    }

    const removedPurposes = initial.authorization.allowed_purposes.filter((p) => !draft.allowed_purposes.includes(p))
    if (removedPurposes.length > 0) {
      severity = 'warning'
      highlights.push(
        `将移除允许用途：${removedPurposes.map((p) => labelOf(PURPOSE_LABEL, p)).join('、')}；依赖该用途的 Scout 下次运行将被阻断。`,
      )
    }

    if (draft.rate_limit_per_hour !== null && draft.rate_limit_per_hour !== initial.rate_limit.limit_per_hour) {
      highlights.push(`每小时频率上限将由 ${initial.rate_limit.limit_per_hour} 次/小时 调整为 ${draft.rate_limit_per_hour} 次/小时。`)
    }

    if (initial.endpoint_masked || initial.masked_fields.includes('endpoint_or_path')) {
      highlights.push('文件/端点地址与来源平台在编辑模式已锁定（当前显示脱敏占位未改：提交时省略该字段，服务端将保留原配置）。')
    } else {
      highlights.push('连接器、接入方式、来源平台与文件/端点地址在编辑模式已锁定，提交时保持原配置不变；更换身份请新建数据源。')
    }
  }

  return {
    affectedScouts,
    enabledScoutCount,
    scheduledScoutCount,
    severity,
    highlights,
    noSideEffectNote: '保存仅更新数据源配置，不会触发采集探测、调度 tick、外部联网或历史指标重算。',
  }
}

// ===== URL 参数与深链往返 =====

export const SETTINGS_SECTIONS = ['sources', 'authorizations', 'schedules', 'health'] as const
export type SettingsSection = (typeof SETTINGS_SECTIONS)[number]

export const SETTINGS_SOURCE_PAGE_SIZES = [10, 20, 50] as const
export const DEFAULT_SETTINGS_SOURCE_PAGE_SIZE = 20

/** 仅真实/管理模式有效的设置筛选与分页参数；切回演示模式时由 data-mode.ts 一并清除，不触碰演示页共用参数 */
export const SETTINGS_REAL_ONLY_PARAMS = [
  'source_q',
  'connector',
  'access_mode',
  'usage_policy',
  'purpose',
  'recorded_only',
  'source_page',
  'source_page_size',
  'source',
  'section',
  'schedule_scout',
  'saved',
  'created',
] as const

export interface SettingsSourceListFilters extends SettingsSourceQuery {
  page: number
  page_size: number
}

export interface SettingsUrlState {
  filters: SettingsSourceListFilters
  selectedSourceId: string | undefined
  section: SettingsSection | undefined
  scheduleScoutId: string | undefined
}

function parsePositiveInt(raw: string | null | undefined, fallback: number): number {
  const trimmed = raw?.trim() ?? ''
  if (!/^\d+$/.test(trimmed)) return fallback
  const n = Number(trimmed)
  return Number.isSafeInteger(n) && n >= 1 ? n : fallback
}

export function readSettingsUrl(params: URLSearchParams): SettingsUrlState {
  const q = (params.get('source_q') ?? params.get('q'))?.trim() || undefined
  const connector = params.get('connector')?.trim() || undefined
  const access_mode = params.get('access_mode')?.trim() || undefined
  const rawPolicy = params.get('usage_policy')?.trim() || undefined
  const usage_policy =
    rawPolicy && (USAGE_POLICIES as readonly string[]).includes(rawPolicy) ? (rawPolicy as UsagePolicy) : undefined
  const purpose = params.get('purpose')?.trim() || undefined
  const rawRecorded = params.get('recorded_only')?.trim()
  const recorded_only = rawRecorded === 'true' ? true : rawRecorded === 'false' ? false : undefined
  const page = parsePositiveInt(params.get('source_page') ?? params.get('page'), 1)
  const rawPageSize = parsePositiveInt(
    params.get('source_page_size') ?? params.get('page_size'),
    DEFAULT_SETTINGS_SOURCE_PAGE_SIZE,
  )
  const page_size = (SETTINGS_SOURCE_PAGE_SIZES as readonly number[]).includes(rawPageSize)
    ? rawPageSize
    : DEFAULT_SETTINGS_SOURCE_PAGE_SIZE
  const selectedSourceId = params.get('source')?.trim() || undefined
  const rawSection = params.get('section')?.trim() || undefined
  const section =
    rawSection && (SETTINGS_SECTIONS as readonly string[]).includes(rawSection) ? (rawSection as SettingsSection) : undefined
  const scheduleScoutId = params.get('schedule_scout')?.trim() || undefined
  return {
    filters: { q, connector, access_mode, usage_policy, purpose, recorded_only, page, page_size },
    selectedSourceId,
    section,
    scheduleScoutId,
  }
}

export function patchSettingsParams(prev: URLSearchParams, patch: Record<string, string | undefined>): URLSearchParams {
  const next = new URLSearchParams(prev)
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === '') next.delete(key)
    else next.set(key, value)
  }
  return next
}

export function hasSourceFilters(filters: SettingsSourceQuery): boolean {
  return Boolean(
    filters.q ||
      filters.connector ||
      filters.access_mode ||
      filters.usage_policy ||
      filters.purpose ||
      filters.recorded_only !== undefined,
  )
}

function stripMode(search?: string | null): string {
  if (!search) return ''
  const p = new URLSearchParams(search)
  p.delete('mode')
  return p.toString()
}

export function settingsPath(mode: DataMode, fromSearch?: string | null): string {
  const clean = new URLSearchParams(fromSearch ?? '')
  clean.delete('mode')
  const search = withMode(mode, clean.toString())
  return search ? `/settings?${search}` : '/settings'
}

export function sourceNewPath(mode: DataMode, fromSearch?: string | null): string {
  const p = new URLSearchParams()
  const cleanFrom = stripMode(fromSearch)
  if (cleanFrom) p.set('from', cleanFrom)
  const search = withMode(mode, p.toString())
  return search ? `/settings/sources/new?${search}` : '/settings/sources/new'
}

export function sourceEditPath(sourceId: string, mode: DataMode, fromSearch?: string | null): string {
  const p = new URLSearchParams()
  const cleanFrom = stripMode(fromSearch)
  if (cleanFrom) p.set('from', cleanFrom)
  const search = withMode(mode, p.toString())
  const base = `/settings/sources/${encodeURIComponent(sourceId)}/edit`
  return search ? `${base}?${search}` : base
}

export function scoutFromSettingsPath(scoutId: string, mode: DataMode, fromSearch?: string | null): string {
  const p = new URLSearchParams()
  p.set('from', 'settings')
  const cleanFrom = stripMode(fromSearch)
  if (cleanFrom) p.set('return', cleanFrom)
  const search = withMode(mode, p.toString())
  const base = `/scouts/${encodeURIComponent(scoutId)}`
  return search ? `${base}?${search}` : base
}

/** 409 并发版本冲突判定 */
export function isSettingsConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.code === 'version_conflict'
}

/** 409 同幂等键不同内容冲突判定 */
export function isSettingsIdempotencyMismatch(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && error.code === 'idempotency_payload_mismatch'
}

/** 未开放管理/未配置工作台服务端原因识别 */
export function isSettingsUnavailableError(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 503 || ['management_disabled', 'admin_not_configured', 'settings_unavailable'].includes(error.code))
  )
}

// ===== 模式与边界提示文案 =====

export const SETTINGS_DEMO_NOTE =
  '当前处于演示模式：本页不读取管理工作台的数据源配置、授权记录与定时计划，也不提供修改入口；请切换至「真实数据 / 管理工作台」查看实际设置。'

export const SETTINGS_UNCONFIGURED_NOTE =
  '当前为示例数据构建（未连接真实后端服务）：系统设置不提供演示样例替代，也不会假装服务在线或配置已保存。'

export const SETTINGS_UNWIRED_NOTE =
  '当前实例未提供系统设置客户端：请检查是否使用支持 M9 设置接口的后端服务。'

export const SETTINGS_READONLY_NOTE =
  '当前实例处于只读模式（未显式开放管理写入）：可查看只读设置摘要与授权边界，数据源新建、编辑及定时调度变更已禁用，不提供模拟成功。'

export const SETTINGS_SECURITY_BOUNDARY_NOTE =
  '本页不新增登录认证、第三方 OAuth 授权流程或明文密钥输入；所有 API 密钥与受信凭据均由本机服务端单独保管，页面仅展示或提交脱敏引用与授权记录。'
