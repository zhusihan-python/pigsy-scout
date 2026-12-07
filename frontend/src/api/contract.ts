// 与 api/openapi.json 对应的领域类型与运行时校验。
// schema.d.ts 由 openapi-typescript 生成；这里只把字符串字段收窄为契约里的枚举，
// 并在响应到达时校验，服务返回不符合契约的数据时抛错，不回退到样例。
import type { components } from './schema.d.ts'

export type Health = components['schemas']['Health']
export type Meta = components['schemas']['Meta']
export type Funnel = components['schemas']['Funnel']
export type OverviewTask = components['schemas']['Task']
export type Source = components['schemas']['Source']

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
  readonly mode: 'mock' | 'live'
  getOverview: (signal?: AbortSignal) => Promise<{ data: OverviewData; meta: Meta }>
  getOpportunities: (query: OpportunityQuery, signal?: AbortSignal) => Promise<{ data: OpportunityPage; meta: Meta }>
  getHealth?: (signal?: AbortSignal) => Promise<Health>
  getOpportunityDetail?: (id: string) => Promise<OpportunityDetail | null>
}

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

type Check = (value: unknown, path: string) => null | string

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v)

const str: Check = (v, p) => (typeof v === 'string' ? null : `${p} 应为字符串`)
const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    typeof v === 'string' && (values as readonly string[]).includes(v) ? null : `${p} 应为 ${values.join(' | ')}`

/** 按 shape 校验对象；只声明契约里的必填字段，额外字段原样保留。 */
function shape(shape: Record<string, Check>): Check {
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

export const CHECKS = { page: PAGE, overview: OVERVIEW, health: HEALTH } as const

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
export const SOURCE_STATUS_LABEL: Record<string, string> = {
  ok: '正常',
  degraded: '受限',
  unauthorized: '未开放',
}
