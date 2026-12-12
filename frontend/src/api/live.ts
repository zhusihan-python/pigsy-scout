// 真实 HTTP 客户端：同源 /api/v1，任何失败都抛 ApiError，由界面显示错误与重试。
import { ApiError, CHECKS, decode, isRecord, shape, str, type Api, type Check, type RealOpportunityDetail } from './contract'
import { toMetrics, toScouts } from './real-view'
import {
  type AdminApi,
  type AdminRunDetail,
  type AdminScoutDetail,
  type AdminScoutsData,
  type Capability,
  type Envelope,
  type RunItemsData,
  type RunsData,
  type ScheduleDraft,
  type ScheduleRunsData,
  type ScheduleView,
} from './manage'
import type {
  ManageActionBody,
  ManageActionResult,
  ManageDemoContent,
  ManageOpportunitiesData,
  ManageOpportunityDetail,
  OpportunityCenterApi,
} from './opportunity-center'
import type {
  DemandLeadsApi,
  DemandLeadDetail,
  DemandLeadsData,
  DemandNoteSaveResult,
  OpportunityNotesApi,
  OpportunityNoteSaveResult,
} from './demand-leads'
import type { components } from './schema.d.ts'
import { ANALYTICS_CHECKS, type AdminAnalyticsData, type AnalyticsCenterApi } from './analytics'
import { WORKBENCH_OVERVIEW_CHECK, type WorkbenchOverviewApi, type WorkbenchOverviewData } from './workbench-overview'
import { PROJECT_CHECKS, type AdminProjectsData, type ProjectCenterApi, type ProjectDetail, type ProjectWriteResult } from './projects'
import {
  SETTINGS_CHECKS,
  type AdminSettingsData,
  type AdminSourceDetail,
  type AdminSourcesData,
  type AdminSourceWriteResult,
  type SettingsApi,
} from './settings'
import { SUPPLIER_CHECKS, type AdminSupplierDetail, type AdminSuppliersData, type AdminSupplierWriteResult, type SupplierCenterApi } from './suppliers'

type Wire<T extends keyof components['schemas']> = components['schemas'][T]

const PREFIX = '/api/v1'
type Param = string | number | boolean | undefined

async function readError(res: Response): Promise<ApiError> {
  let code = `http_${res.status}`
  let message = `服务返回 HTTP ${res.status}`
  let requestId = ''
  try {
    const body: unknown = await res.json()
    if (typeof body === 'object' && body !== null && 'error' in body) {
      const error = (body as { error: Record<string, unknown> }).error
      if (typeof error?.code === 'string') code = error.code
      if (typeof error?.message === 'string') message = error.message
      if (typeof error?.request_id === 'string') requestId = error.request_id
    }
  } catch {
    // 错误体不是 JSON 时保留 HTTP 状态说明
  }
  return new ApiError(code, message, res.status, requestId)
}

async function get<T>(dataMode: 'demo' | 'real', path: string, params: Record<string, Param>, check: keyof typeof CHECKS, signal?: AbortSignal): Promise<T> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value))
  }
  let res: Response
  try {
    res = await fetch(`${PREFIX}${path}?${query}`, { signal, headers: { accept: 'application/json' } })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError('network', '无法连接服务，请确认本机 API 已启动')
  }
  if (!res.ok) throw await readError(res)
  let json: unknown
  try {
    json = await res.json()
  } catch {
    throw new ApiError('contract_mismatch', '响应不是合法 JSON', res.status)
  }
  const result = decode<T>(json, CHECKS[check], path)
  // 服务回显的 mode 必须与请求一致，演示数据不能出现在真实模式下
  const echoed = (json as { meta?: { mode?: unknown } } | null)?.meta?.mode
  if (echoed !== undefined && echoed !== dataMode)
    throw new ApiError('contract_mismatch', `响应不符合契约：meta.mode=${String(echoed)}，与请求的 mode=${dataMode} 不一致`, res.status)
  return result
}

// ===== M4 管理客户端（/api/v1/admin/*）：信封 meta.mode 恒为 admin；写请求先取 CSRF，再带幂等头 =====
type AdminEnvelopeData =
  | AdminScoutsData
  | AdminScoutDetail
  | Capability
  | ScheduleView
  | RunsData
  | ScheduleRunsData
  | RunItemsData
  | AdminRunDetail
  | ManageOpportunitiesData
  | ManageOpportunityDetail
  | ManageActionResult
  | ManageDemoContent
  | AdminSuppliersData
  | AdminSupplierDetail
  | AdminSupplierWriteResult
  | AdminProjectsData
  | ProjectDetail
  | ProjectWriteResult
  | AdminAnalyticsData
  | WorkbenchOverviewData
  | AdminSettingsData
  | AdminSourcesData
  | AdminSourceDetail
  | AdminSourceWriteResult
  | DemandLeadsData
  | DemandLeadDetail
  | DemandNoteSaveResult
  | OpportunityNoteSaveResult

/** 写守卫要求的 CSRF token：能力发现时取得；M4 与 M5 的写请求共用，未返回 token 时写方法本地即拒绝 */
let adminCsrf: string | null = null
const ADMIN_NOT_CONFIGURED = '服务未开放管理写入（能力发现未返回 CSRF token）；不提供模拟成功。'

const adminEnvelope = shape({ data: (v, p) => (isRecord(v) ? null : `${p} 应为对象`), meta: shape({ mode: str, as_of: str }) })

async function adminRequest<T extends AdminEnvelopeData>(
  method: 'GET' | 'POST' | 'PUT',
  path: string,
  opts: { body?: unknown; csrf?: string | null; idempotencyKey?: string; signal?: AbortSignal; dataCheck?: Check } = {},
): Promise<Envelope<T>> {
  const headers: Record<string, string> = { accept: 'application/json' }
  if (opts.body !== undefined) headers['content-type'] = 'application/json'
  if (opts.csrf) headers['x-csrf-token'] = opts.csrf
  if (opts.idempotencyKey) headers['idempotency-key'] = opts.idempotencyKey
  let res: Response
  try {
    res = await fetch(`${PREFIX}${path}`, {
      method,
      headers,
      signal: opts.signal,
      ...(opts.body !== undefined ? { body: JSON.stringify(opts.body) } : {}),
    })
  } catch (error) {
    if (opts.signal?.aborted) throw error
    throw new ApiError('network', '无法连接服务，请确认本机 API 已启动')
  }
  if (!res.ok) throw await readError(res)
  let json: unknown
  try {
    json = await res.json()
  } catch {
    throw new ApiError('contract_mismatch', '响应不是合法 JSON', res.status)
  }
  const result = decode<Envelope<T>>(json, adminEnvelope, path)
  if ((json as { meta?: { mode?: unknown } } | null)?.meta?.mode !== 'admin')
    throw new ApiError('contract_mismatch', '响应不符合契约：admin 响应 meta.mode 不是 admin', res.status)
  // 传了形状校验的接口再逐字段核对 data；没传的沿用 M4、M5 的做法，只确认是对象
  if (opts.dataCheck) decode<T>(result.data, opts.dataCheck, `${path} data`)
  return result
}

/** 管理客户端：capability 永远 200，写前置取 csrf_token；未返回 token 时写方法本地即拒绝 */
/** 能力发现：写请求的前置；写方法只依赖这里取得的 token，不各自缓存 */
const fetchCapability = async (): Promise<Capability> => {
  const env = await adminRequest<Capability>('GET', '/admin/capability')
  adminCsrf = env.data.csrf_token
  return env.data
}

export function adminApi(): AdminApi {
  const requireCsrf = (): string => {
    if (!adminCsrf) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return adminCsrf
  }
  return {
    capability: fetchCapability,
    list: () => adminRequest<AdminScoutsData>('GET', '/admin/scouts'),
    detail: (id) => adminRequest<AdminScoutDetail>('GET', `/admin/scouts/${encodeURIComponent(id)}`),
    create: (body) => adminRequest<AdminScoutDetail>('POST', '/admin/scouts', { body, csrf: requireCsrf() }),
    edit: (id, body) => adminRequest<AdminScoutDetail>('POST', `/admin/scouts/${encodeURIComponent(id)}`, { body, csrf: requireCsrf() }),
    setStatus: (id, status) =>
      adminRequest<AdminScoutDetail>('POST', `/admin/scouts/${encodeURIComponent(id)}/status`, { body: { status }, csrf: requireCsrf() }),
    saveSchedule: (id, draft) =>
      adminRequest<ScheduleView>('PUT', `/admin/scouts/${encodeURIComponent(id)}/schedule`, { body: wireScheduleBody(draft), csrf: requireCsrf() }),
    pauseSchedule: (id, operator) =>
      adminRequest<ScheduleView>('POST', `/admin/scouts/${encodeURIComponent(id)}/schedule/pause`, { body: { operator }, csrf: requireCsrf() }),
    resumeSchedule: (id, operator) =>
      adminRequest<ScheduleView>('POST', `/admin/scouts/${encodeURIComponent(id)}/schedule/resume`, { body: { operator }, csrf: requireCsrf() }),
    runs: (id, limit) => adminRequest<RunsData>('GET', `/admin/scouts/${encodeURIComponent(id)}/runs${limit ? `?limit=${limit}` : ''}`),
    scheduleRuns: (id) => adminRequest<ScheduleRunsData>('GET', `/admin/scouts/${encodeURIComponent(id)}/schedule/runs`),
    runDetail: (runId) => adminRequest<AdminRunDetail>('GET', `/admin/runs/${encodeURIComponent(runId)}`),
    runItems: (runId) => adminRequest<RunItemsData>('GET', `/admin/runs/${encodeURIComponent(runId)}/items`),
    runNow: (id, idempotencyKey) =>
      adminRequest<AdminRunDetail>('POST', `/admin/scouts/${encodeURIComponent(id)}/runs`, { body: {}, csrf: requireCsrf(), idempotencyKey }),
    retryRun: (runId, idempotencyKey) =>
      // 空对象体不可省：写守卫要求 application/json，无 body 连 content-type 都不会带（2026-12-07 浏览器补验 415）
      adminRequest<AdminRunDetail>('POST', `/admin/runs/${encodeURIComponent(runId)}/retry`, { body: {}, csrf: requireCsrf(), idempotencyKey }),
  }
}

// ===== M5 管理商机客户端：同一信封与写守卫；幂等键在请求体里（与 M4 的请求头不同）=====
const search = (params: Record<string, Param>): string => {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value))
  }
  return query.toString()
}

export function opportunityCenterApi(): OpportunityCenterApi {
  const base = (id: string) => `/admin/opportunities/${encodeURIComponent(id)}`
  // 页面没有先打开探测管理时 token 尚未取得：提交前补一次能力发现，仍没有就按未开放写入拒绝
  const withCsrf = async (): Promise<string> => {
    const token = adminCsrf ? adminCsrf : (await fetchCapability()).csrf_token
    if (!token) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return token
  }
  return {
    list: (query, signal) => {
      const params = search({ ...query, q: query.q?.trim() })
      return adminRequest<ManageOpportunitiesData>('GET', `/admin/opportunities${params ? `?${params}` : ''}`, { signal })
    },
    detail: (id) => adminRequest<ManageOpportunityDetail>('GET', base(id)),
    submitAction: async (id, body: ManageActionBody) =>
      adminRequest<ManageActionResult>('POST', `${base(id)}/actions`, { body, csrf: await withCsrf() }),
    demo: (id, eventId) => adminRequest<ManageDemoContent>('GET', `${base(id)}/demos/${encodeURIComponent(eventId)}`),
    scoutQuery: (scoutId) => ({ scout_id: scoutId }),
    scoutScopeOf: (page) => page.scout_id,
    scoutNameOf: (page) => page.scout_name,
  }
}

// ===== I4 内部核查记录客户端：商机侧（博主线）的核查记录写入口，与采购线共用存储；写守卫与 M5 相同 =====
export function opportunityNotesApi(): OpportunityNotesApi {
  const withCsrf = async (): Promise<string> => {
    const token = adminCsrf ? adminCsrf : (await fetchCapability()).csrf_token
    if (!token) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return token
  }
  return {
    saveNote: async (id, body) =>
      adminRequest<OpportunityNoteSaveResult>('POST', `/admin/opportunities/${encodeURIComponent(id)}/notes`, { body, csrf: await withCsrf() }),
  }
}

// ===== I4 采购线客户端：需求线索（demand_* 表）的只读投影 + 内部核查记录，写守卫与 M5 相同 =====
export function demandLeadsApi(): DemandLeadsApi {
  const base = (id: string) => `/admin/demand-leads/${encodeURIComponent(id)}`
  const withCsrf = async (): Promise<string> => {
    const token = adminCsrf ? adminCsrf : (await fetchCapability()).csrf_token
    if (!token) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return token
  }
  return {
    list: (signal) => adminRequest<DemandLeadsData>('GET', '/admin/demand-leads', { signal }),
    detail: (id) => adminRequest<DemandLeadDetail>('GET', base(id)),
    saveNote: async (id, body) => adminRequest<DemandNoteSaveResult>('POST', `${base(id)}/notes`, { body, csrf: await withCsrf() }),
  }
}

// ===== M6 供应商客户端：同一信封与写守卫；幂等键在请求体里；读取与写入的 data 都按契约逐字段校验 =====
export function supplierApi(): SupplierCenterApi {
  const base = (id: string) => `/admin/suppliers/${encodeURIComponent(id)}`
  // 页面没有先打开探测管理时 token 尚未取得：提交前补一次能力发现，仍没有就按未开放写入拒绝
  const withCsrf = async (): Promise<string> => {
    const token = adminCsrf ? adminCsrf : (await fetchCapability()).csrf_token
    if (!token) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return token
  }
  const write = async (path: string, body: unknown) =>
    adminRequest<AdminSupplierWriteResult>('POST', path, { body, csrf: await withCsrf(), dataCheck: SUPPLIER_CHECKS.write })
  return {
    list: (query, signal) => {
      const params = search({ q: query.q?.trim(), page: query.page, page_size: query.page_size })
      return adminRequest<AdminSuppliersData>('GET', `/admin/suppliers${params ? `?${params}` : ''}`, { signal, dataCheck: SUPPLIER_CHECKS.list })
    },
    detail: (id) => adminRequest<AdminSupplierDetail>('GET', base(id), { dataCheck: SUPPLIER_CHECKS.detail }),
    create: (body) => write('/admin/suppliers', body),
    edit: (id, body) => write(base(id), body),
    appendContact: (id, body) => write(`${base(id)}/contacts`, body),
    linkQuote: (id, body) => write(`${base(id)}/quotes`, body),
  }
}

// ===== M7 项目客户端：同一信封与写守卫；幂等键在请求体里；读取与写入的 data 都按契约逐字段校验 =====
export function projectApi(): ProjectCenterApi {
  const base = (id: string) => `/admin/projects/${encodeURIComponent(id)}`
  // 页面没有先打开探测管理时 token 尚未取得：提交前补一次能力发现，仍没有就按未开放写入拒绝
  const withCsrf = async (): Promise<string> => {
    const token = adminCsrf ? adminCsrf : (await fetchCapability()).csrf_token
    if (!token) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return token
  }
  return {
    list: (query, signal) => {
      const params = search({ q: query.q?.trim(), stage: query.stage, page: query.page, page_size: query.page_size })
      return adminRequest<AdminProjectsData>('GET', `/admin/projects${params ? `?${params}` : ''}`, { signal, dataCheck: PROJECT_CHECKS.list })
    },
    detail: (id) => adminRequest<ProjectDetail>('GET', base(id), { dataCheck: PROJECT_CHECKS.detail }),
    act: async (id, body) =>
      adminRequest<ProjectWriteResult>('POST', `${base(id)}/actions`, { body, csrf: await withCsrf(), dataCheck: PROJECT_CHECKS.write }),
  }
}

// ===== M8 工作台只读数据分析客户端（GET /api/v1/admin/analytics；同一信封、无写操作、按契约逐字段校验）=====
export function analyticsApi(): AnalyticsCenterApi {
  return {
    getWorkbench: (query, signal) => {
      const params = search({
        data_class: query.data_class,
        scout_id: query.scout_id,
        version_id: query.version_id,
        path_type: query.path_type,
        currency: query.currency?.trim(),
        scope: query.scope,
        window_from: query.window_from?.trim(),
        window_to: query.window_to?.trim(),
      })
      return adminRequest<AdminAnalyticsData>('GET', `/admin/analytics${params ? `?${params}` : ''}`, {
        signal,
        dataCheck: ANALYTICS_CHECKS.workbench,
      })
    },
  }
}

// ===== 工作台概览客户端（GET /api/v1/admin/overview；同一信封、只读、按契约逐字段校验）=====
export function workbenchOverviewApi(): WorkbenchOverviewApi {
  return {
    getOverview: (signal) =>
      adminRequest<WorkbenchOverviewData>('GET', '/admin/overview', { signal, dataCheck: WORKBENCH_OVERVIEW_CHECK }),
  }
}

// ===== M9 系统设置与数据源配置客户端（/api/v1/admin/settings、/sources；写操作须 CSRF + 请求体 idempotency_key）=====
export function settingsApi(): SettingsApi {
  const base = (id: string) => `/admin/sources/${encodeURIComponent(id)}`
  const withCsrf = async (): Promise<string> => {
    const token = adminCsrf ? adminCsrf : (await fetchCapability()).csrf_token
    if (!token) throw new ApiError('admin_not_configured', ADMIN_NOT_CONFIGURED)
    return token
  }
  return {
    summary: (signal) =>
      adminRequest<AdminSettingsData>('GET', '/admin/settings', { signal, dataCheck: SETTINGS_CHECKS.summary }),
    listSources: (query, signal) => {
      const params = search({
        q: query.q?.trim(),
        connector: query.connector,
        access_mode: query.access_mode,
        usage_policy: query.usage_policy,
        purpose: query.purpose,
        recorded_only: query.recorded_only,
        page: query.page,
        page_size: query.page_size,
        sort: query.sort,
        order: query.order,
      })
      return adminRequest<AdminSourcesData>('GET', `/admin/sources${params ? `?${params}` : ''}`, {
        signal,
        dataCheck: SETTINGS_CHECKS.sources,
      })
    },
    sourceDetail: (id, signal) =>
      adminRequest<AdminSourceDetail>('GET', base(id), { signal, dataCheck: SETTINGS_CHECKS.detail }),
    createSource: async (body) =>
      adminRequest<AdminSourceWriteResult>('POST', '/admin/sources', {
        body,
        csrf: await withCsrf(),
        dataCheck: SETTINGS_CHECKS.write,
      }),
    editSource: async (id, body) =>
      adminRequest<AdminSourceWriteResult>('POST', base(id), {
        body,
        csrf: await withCsrf(),
        dataCheck: SETTINGS_CHECKS.write,
      }),
  }
}

function wireScheduleBody(draft: ScheduleDraft) {
  return {
    timezone: draft.timezone,
    frequency: draft.frequency,
    interval_minutes: draft.frequency === 'interval' ? draft.interval_minutes : null,
    daily_at: draft.frequency === 'daily' ? draft.daily_at : null,
    budget_requests: draft.budget_requests,
    page_size: draft.page_size,
    operator: draft.operator,
  }
}

/** 每种数据模式一个客户端；请求始终显式带 mode。真实模式多出探测、指标、按 ID 查详情与管理客户端 */
export function liveApi(real: boolean): Api {
  const dataMode = real ? 'real' : 'demo'
  return {
    mode: 'live',
    dataMode,
    real,
    getHealth: (signal) => get(dataMode, '/health', {}, 'health', signal),
    getOverview: (signal) => get(dataMode, '/overview', { mode: dataMode }, real ? 'realOverview' : 'overview', signal),
    getOpportunities: (query, signal) =>
      get(dataMode, '/opportunities', { mode: dataMode, ...query, q: query.q?.trim() }, real ? 'realPage' : 'page', signal),
    ...(real
      ? {
          getOpportunityDetail: async (id: string) =>
            (await get<{ data: RealOpportunityDetail }>(dataMode, `/opportunities/${encodeURIComponent(id)}`, { mode: dataMode }, 'realDetail')).data,
          getScouts: async (signal) => {
            const res = await get<Wire<'Scouts'>>(dataMode, '/scouts', { mode: dataMode }, 'scouts', signal)
            return { data: toScouts(res.data), meta: res.meta }
          },
          getMetrics: async (signal, query) => {
            const res = await get<Wire<'Metrics'>>(
              dataMode,
              '/metrics',
              { mode: dataMode, batch_id: query?.batch_id, source: query?.source, config_version: query?.config_version },
              'metrics',
              signal,
            )
            return { data: toMetrics(res.data), meta: res.meta }
          },
        }
      : {}),
    ...(real
      ? {
          manage: adminApi(),
          opportunityCenter: opportunityCenterApi(),
          opportunityNotes: opportunityNotesApi(),
          demandLeads: demandLeadsApi(),
          suppliers: supplierApi(),
          projects: projectApi(),
          analytics: analyticsApi(),
          settings: settingsApi(),
          workbenchOverview: workbenchOverviewApi(),
        }
      : {}),
  }
}
