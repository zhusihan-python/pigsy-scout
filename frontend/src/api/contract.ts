// 与 api/openapi.json 对应的领域类型与运行时校验。
// schema.d.ts 由 openapi-typescript 生成；这里只把字符串字段收窄为契约里的枚举，
// 并在响应到达时校验，服务返回不符合契约的数据时抛错，不回退到样例。
import type { components } from './schema.d.ts'
import type { AdminApi } from './manage'
import type { OpportunityCenterApi } from './opportunity-center'
import type { DemandLeadsApi, OpportunityNotesApi } from './demand-leads'
import type { SupplierCenterApi } from './suppliers'
import type { ProjectCenterApi } from './projects'
import type { AnalyticsCenterApi, FrozenFilters, FrozenReportView } from './analytics'
import type { SettingsApi } from './settings'
import type { WorkbenchOverviewApi } from './workbench-overview'

export type Health = components['schemas']['Health']
export type Meta = components['schemas']['Meta']
export type Funnel = components['schemas']['Funnel']
export type OverviewTask = components['schemas']['Task']
export type Source = components['schemas']['Source']

/** 数据模式：演示（mode=demo）或真实（mode=real），由地址 ?mode=real 选择 */
export const DATA_MODES = ['demo', 'real'] as const
export type DataMode = (typeof DATA_MODES)[number]

export const PATH_TYPES = ['procurement', 'creator'] as const
export const STATUSES = ['pending', 'passed', 'rejected', 'verified'] as const
export const SORTS = ['created_at', 'title'] as const
export const ORDERS = ['asc', 'desc'] as const

export type PathType = (typeof PATH_TYPES)[number]
export type Status = (typeof STATUSES)[number]
export type SortField = (typeof SORTS)[number]
export type SortOrder = (typeof ORDERS)[number]

export type Opportunity = Omit<components['schemas']['Opportunity'], 'path_type' | 'status'> & {
  path_type: PathType
  status: Status
}

export interface OverviewData extends Omit<components['schemas']['OverviewData'], 'tasks'> {
  tasks: OverviewTask[]
}

export interface OpportunityQuery {
  q?: string
  path_type?: PathType
  status?: Status
  today_only?: boolean
  active_only?: boolean
  /** 仅真实模式：只看某个批次 */
  batch_id?: string
  /** 仅支持按探测定位的实例（M5 契约）写入；只读实例不识别该参数，页面据此不展示为已过滤 */
  scout_id?: string
  page: number
  page_size: number
  sort: SortField
  order: SortOrder
}

export interface OpportunityPage {
  items: Opportunity[]
  total: number
  page: number
  page_size: number
}

/** 真实模式的列表页：行带批次信息，并给出各批次的可用状态 */
export interface RealOpportunityPage {
  items: RealOpportunity[]
  total: number
  page: number
  page_size: number
  batches: BatchState[]
}

export type RealOverviewData = components['schemas']['RealOverviewData']

export type MetricKey = 'confirm' | 'contacted_confirm' | 'quote'
export const METRIC_LABEL: Record<MetricKey, string> = {
  confirm: '买家需求确认率',
  contacted_confirm: '已联系线索中的确认率',
  quote: '限时有效报价率',
}

/** 探测管理的展示行：配置启用与实际运行分开，没有记录的字段为 null（界面显示未知） */
export interface ScoutView {
  id: string
  name: string
  /** 配置启用；无法确定时为 null */
  enabled: boolean | null
  /** 最近一次实际运行；status 为服务原值，没有运行记录为 null */
  last_run: { status: string | null; at: string | null; failure: string | null } | null
  /** 下次计划运行时间；没有计划为 null */
  next_run_at: string | null
}

export interface ScoutPageView {
  items: ScoutView[]
  enabled: number
  total: number
}

/** 核心指标明细行：比率为界面用分子 ÷ 分母 的复算值，rate 为服务给出的比率，两者不一致时界面标出 */
export interface MetricView {
  /** 所属批次；跨批合计时为「跨批合计」 */
  batch: string
  /** 统计范围：批次全部、某个来源或某个配置版本 */
  group: string
  config_version: string | null
  /** 冻结截止时间 */
  cutoff: string
  metric: MetricKey
  numerator: number
  denominator: number
  rate: number | null
  /** 分母为 0 时服务标 no_data */
  state: 'ok' | 'no_data'
  /** 观察期或报价时限未满、未进入分母的需求数 */
  immature: number
}

export interface MetricsView {
  /** 契约规定真实模式恒为运营数据 */
  origin: 'operational'
  as_of: string
  cutoff: string
  sections: { title: string; rows: MetricView[] }[]
  /** 口径说明：入池窗口、观察期、报价时限等 */
  notes: string[]
  /** 限时有效报价的分布，键为服务原值 */
  quotes: { batch: string; group: string; buckets: Record<string, number> }[]
  /** 读取失败的批次及原因 */
  unavailable: { batch: string; reason: string }[]
  /** M8 结构化冻结报告投影（源自同一份 /api/v1/metrics 响应，用于转化与来源块与维度筛选） */
  report?: FrozenReportView
}

/** 真实商机：在演示字段之外带批次、来源、配置版本与筛选、验证进度 */
export type RealOpportunity = components['schemas']['RealOpportunity']
export type RealOpportunityDetail = components['schemas']['RealOpportunityDetail']
export type BatchState = components['schemas']['BatchState']

// 契约没有单个商机详情接口；证据、验证记录等仅 mock 模式提供。
export interface OpportunityDetail {
  buyer: string
  market: string
  source: string
  validation_state: string
  evidence: { kind: string; title: string; observed_at: string; independent: boolean; ref: string }[]
  tasks: { type: string; owner: string; due: string; status: string; note: string }[]
  timeline: { at: string; text: string }[]
}

export interface Api {
  /** 传输方式：浏览器内样例或同源 HTTP */
  readonly mode: 'mock' | 'live'
  readonly dataMode: DataMode
  /** 仅真实模式提供 */
  readonly real: boolean
  getOverview: (signal?: AbortSignal) => Promise<{ data: OverviewData | RealOverviewData; meta: Meta }>
  getOpportunities: (query: OpportunityQuery, signal?: AbortSignal) => Promise<{ data: OpportunityPage | RealOpportunityPage; meta: Meta }>
  getHealth?: (signal?: AbortSignal) => Promise<Health>
  getOpportunityDetail?: (id: string) => Promise<OpportunityDetail | RealOpportunityDetail | null>
  getScouts?: (signal?: AbortSignal) => Promise<{ data: ScoutPageView; meta: Meta }>
  getMetrics?: (signal?: AbortSignal, query?: FrozenFilters) => Promise<{ data: MetricsView; meta: Meta }>
  /** 仅真实模式提供；A 的 M4 契约发布前为临时形状（api/manage.ts） */
  readonly manage?: AdminApi
  /** 仅真实模式提供（api/opportunity-center.ts）；能否使用由运行时的 capability.write_enabled 决定，未开放时页面保持只读 */
  readonly opportunityCenter?: OpportunityCenterApi
  /** 仅真实模式提供（api/demand-leads.ts，I4 采购线）：需求线索只读投影与内部核查记录；可用性同上 */
  readonly demandLeads?: DemandLeadsApi
  /** 仅真实模式提供：商机侧（博主线）内部核查记录的写入口，与采购线共用存储；可用性同上 */
  readonly opportunityNotes?: OpportunityNotesApi
  /** 演示样例（mock 传输）与真实模式提供（api/suppliers.ts，契约 v1；真实模式的 live 绑定在 live.ts） */
  readonly suppliers?: SupplierCenterApi
  /** 仅真实模式提供（api/projects.ts，M7 契约；live 绑定在 live.ts）；未开放管理的实例服务端一律 503，页面保持不读取 */
  readonly projects?: ProjectCenterApi
  /** 仅真实模式提供（api/analytics.ts，M8 工作台只读分析契约；live 绑定在 live.ts） */
  readonly analytics?: AnalyticsCenterApi
  /** 仅真实模式提供（api/settings.ts，M9 系统设置与数据源配置契约；A 发布 OpenAPI 后在 live.ts 接线） */
  readonly settings?: SettingsApi
  /** 仅真实模式提供（api/workbench-overview.ts）；首页只在能力明确「工作台已配置、未配置冻结报告」时读取 */
  readonly workbenchOverview?: WorkbenchOverviewApi
}

export const isRealOverview = (data: OverviewData | RealOverviewData): data is RealOverviewData => 'data_origin' in data
export const isRealPage = (data: OpportunityPage | RealOpportunityPage): data is RealOpportunityPage => 'batches' in data
export const isRealDetail = (detail: OpportunityDetail | RealOpportunityDetail): detail is RealOpportunityDetail => 'cutoff' in detail
export const isRealItem = (item: Opportunity | RealOpportunity): item is RealOpportunity => 'batch_id' in item

/** 真实模式列表与详情共用的行类型 */
export type ListItem = Opportunity | RealOpportunity

export class ApiError extends Error {
  readonly code: string
  readonly status: number
  readonly requestId: string
  constructor(code: string, message: string, status = 0, requestId = '') {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.requestId = requestId
  }
}

export type Check = (value: unknown, path: string) => null | string

export const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)

export const str: Check = (v, p) => (typeof v === 'string' ? null : `${p} 应为字符串`)
const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    typeof v === 'string' && (values as readonly string[]).includes(v) ? null : `${p} 应为 ${values.join(' | ')}`

/** 按 shape 校验对象；只声明契约里的必填字段，额外字段原样保留。 */
export function shape(shape: Record<string, Check>): Check {
  return (v, p) => {
    if (!isRecord(v)) return `${p} 应为对象`
    for (const [key, check] of Object.entries(shape)) {
      if (!(key in v)) return `${p}.${key} 缺失`
      const problem = check(v[key], `${p}.${key}`)
      if (problem) return problem
    }
    return null
  }
}
const list =
  (item: Check): Check =>
  (v, p) => {
    if (!Array.isArray(v)) return `${p} 应为数组`
    for (const [i, entry] of v.entries()) {
      const problem = item(entry, `${p}[${i}]`)
      if (problem) return problem
    }
    return null
  }

const OPPORTUNITY = shape({ id: str, title: str, path_type: oneOf(PATH_TYPES), status: oneOf(STATUSES), created_at: str, summary: str })
const PAGE = shape({
  data: shape({ items: list(OPPORTUNITY), total: int, page: int, page_size: int }),
  meta: shape({ mode: str, as_of: str }),
})
const OVERVIEW = shape({
  data: shape({
    active_scouts: int,
    total_scouts: int,
    active_count: int,
    new_today: int,
    pending_count: int,
    sources: list(shape({ name: str, status: str })),
    tasks: list(shape({ id: str, title: str, due_date: str, status: str })),
    funnel: shape({ entered: int, passed: int, pending: int, rejected: int, verified: int }),
  }),
  meta: shape({ mode: str, as_of: str }),
})
const HEALTH = shape({ status: str, version: str, legacy_url: str })

/** 校验并收窄类型；不符合契约时抛 ApiError('contract_mismatch')。 */
export function decode<T>(json: unknown, check: Check, label: string): T {
  const problem = check(json, label)
  if (problem) throw new ApiError('contract_mismatch', `响应不符合契约：${problem}`, 200)
  return json as T
}

const nullable = (check: Check): Check => (v, p) => (v === null ? null : check(v, p))
const bool: Check = (v, p) => (typeof v === 'boolean' ? null : `${p} 应为布尔值`)
const SCOUT = shape({
  scout_id: str,
  name: str,
  scout_status: str,
  last_run_status: str,
  config_enabled: nullable(bool),
  next_run_at: nullable(str),
  last_run: nullable(
    shape({
      run_id: str,
      status: nullable(str),
      started_at: str,
      finished_at: nullable(str),
      failure: nullable(shape({ failed_steps: int, sources: list(str) })),
    }),
  ),
})
const SCOUTS = shape({
  data: shape({ state: str, total: int, enabled: int, items: list(SCOUT) }),
  meta: shape({ mode: str, as_of: str }),
})
const num: Check = (v, p) => (typeof v === 'number' && Number.isFinite(v) ? null : `${p} 应为有限数字`)
const RATE_FIELDS: Record<string, Check> = { numerator: int, denominator: int, rate: nullable(num), state: oneOf(['ok', 'no_data']) }
/** 批次、来源分组、配置版本分组与合计共用的计数字段 */
const COUNT_FIELDS: Record<string, Check> = {
  matured: int,
  contacted: int,
  contacted_confirmed: int,
  confirmed: int,
  quote_confirmed: int,
  quote_immature: int,
  immature: int,
  confirmation: shape(RATE_FIELDS),
  contacted_confirmation: shape(RATE_FIELDS),
  quote: shape({ ...RATE_FIELDS, state: oneOf(['ok', 'no_data']), immature: int, buckets: shape({}) }),
}
const SOURCE_GROUP = shape({ source: str, ...COUNT_FIELDS })
const VERSION_GROUP = shape({ config_version: str, ...COUNT_FIELDS })
const CONVERSION_STAGE = shape({
  key: oneOf(['pooled', 'buyer_confirmed', 'valid_quote', 'timely_advance']),
  label: str,
  count: int,
  denominator: nullable(int),
  rate: nullable(num),
  state: oneOf(['ok', 'no_data']),
  matured: int,
  immature: int,
  late_advance: nullable(int),
  only_quote: nullable(int),
  no_quote: nullable(int),
  note: str,
})
const SOURCE_QUALITY_ROW = shape({
  source: str,
  leads: int,
  ...COUNT_FIELDS,
  quote_matured: int,
  valid_quote: int,
  timely_advance: int,
  late_advance: int,
  only_quote: int,
  no_quote: int,
  multi_source_leads: int,
  valid_quote_rate: shape(RATE_FIELDS),
  batch_ids: list(str),
  config_versions: list(str),
  opportunity_ids: list(str),
  opportunity_ids_total: int,
  opportunity_ids_truncated: bool,
})
const METRICS = shape({
  data: shape({
    as_of: str,
    data_origin: oneOf(['operational']),
    batches: list(
      shape({
        batch_id: str,
        label: str,
        cutoff: str,
        observation_hours: int,
        quote_hours: int,
        pooled_from: str,
        pooled_to: str,
        data_class: str,
        source_connector: str,
        ...COUNT_FIELDS,
        quote: shape({ numerator: int, denominator: int, rate: nullable(num), immature: int, buckets: shape({}) }),
        by_source: list(SOURCE_GROUP),
        by_config_version: list(VERSION_GROUP),
      }),
    ),
    total: shape({
      batches: int,
      cross_batch_merged: int,
      attribution: str,
      ...COUNT_FIELDS,
      quote: shape({ numerator: int, denominator: int, rate: nullable(num), immature: int, buckets: shape({}) }),
    }),
    by_source: list(SOURCE_GROUP),
    by_config_version: list(VERSION_GROUP),
    unavailable: list(shape({ batch_id: str, label: str, status: str })),
    applied_filters: shape({ batch_id: nullable(str), source: nullable(str), config_version: nullable(str) }),
    filter_options: shape({
      batches: list(shape({ batch_id: str, label: str, cutoff: str })),
      sources: list(str),
      config_versions: list(str),
    }),
    attribution_rule: str,
    conversion: shape({
      evidence_basis: str,
      leads: int,
      matured: int,
      immature: int,
      contacted: int,
      contacted_confirmed: int,
      confirmed: int,
      quote_confirmed: int,
      quote_matured: int,
      quote_immature: int,
      valid_quote: int,
      timely_advance: int,
      late_advance: int,
      only_quote: int,
      no_quote: int,
      multi_source_leads: int,
      cross_batch_merged: int,
      valid_quote_rate: shape(RATE_FIELDS),
      stages: list(CONVERSION_STAGE),
      opportunity_ids: list(str),
      opportunity_ids_total: int,
      opportunity_ids_truncated: bool,
    }),
    source_quality: list(SOURCE_QUALITY_ROW),
  }),
  meta: shape({ mode: str, as_of: str }),
})
const REAL_ITEM = shape({
  id: str,
  title: str,
  path_type: str,
  status: oneOf(STATUSES),
  created_at: str,
  summary: str,
  batch_id: str,
  batch_label: str,
  source: str,
  config_version: str,
  evidence_count: int,
})
const REAL_PAGE = shape({
  data: shape({ items: list(REAL_ITEM), total: int, page: int, page_size: int, data_origin: oneOf(['operational']), batches: list(shape({ batch_id: str, label: str, status: str })) }),
  meta: shape({ mode: str, as_of: str }),
})
// 与其他接口一致：详情在 data 里，外层是 meta
const REAL_DETAIL = shape({
  data: shape({
  id: str,
  title: str,
  status: oneOf(STATUSES),
  created_at: str,
  summary: str,
  batch_id: str,
  batch_label: str,
  source: str,
  config_version: str,
  evidence_count: int,
  cutoff: str,
  metrics_reason: nullable(str),
  evidence: list(shape({ release_id: str })),
  tasks: list(shape({ task_id: int, kind: str, status: str, outcome: str, opened_at: str })),
  decisions: list(shape({ outcome: str, rule_id: str, rule_version: str, config_version: str, evaluated_at: str })),
  }),
  meta: shape({ mode: str, as_of: str }),
})
const REAL_OVERVIEW = shape({
  data: shape({
    active_count: int,
    new_today: int,
    pending_count: int,
    leads: int,
    data_origin: oneOf(['operational']),
    scouts_state: str,
    sources: list(shape({ name: str, status: str })),
    tasks: list(shape({ id: str, title: str, due_date: str, status: str })),
    funnel: shape({ entered: int, passed: int, pending: int, rejected: int, verified: int }),
    batches: list(shape({ batch_id: str, status: str })),
  }),
  meta: shape({ mode: str, as_of: str }),
})

export const CHECKS = {
  page: PAGE,
  overview: OVERVIEW,
  health: HEALTH,
  realPage: REAL_PAGE,
  realOverview: REAL_OVERVIEW,
  realDetail: REAL_DETAIL,
  scouts: SCOUTS,
  metrics: METRICS,
} as const

export const PATH_LABEL: Record<PathType, string> = {
  procurement: '路径 A · 跨境小批量采购',
  creator: '路径 B · 博主定制产品',
}
export const STATUS_LABEL: Record<Status, string> = {
  pending: '待核实',
  passed: '验证中',
  rejected: '已淘汰',
  verified: '已确认',
}
/** 真实数据的 passed 只表示筛选规则通过，不代表已进入买家验证，更不等于买家确认 */
export const statusLabel = (status: Status, mode: DataMode): string =>
  mode === 'real' && status === 'passed' ? '筛选通过' : STATUS_LABEL[status]
export const DATA_ORIGIN_LABEL: Record<string, string> = { operational: '运营数据', simulated: '模拟数据' }
export const SCREENING_LABEL: Record<string, string> = { pass: '筛选通过', verify: '待核实', reject: '淘汰' }

export const SOURCE_STATUS_LABEL: Record<string, string> = {
  ok: '正常',
  degraded: '受限',
  unauthorized: '未开放',
}
