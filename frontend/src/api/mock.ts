// mock 模式：在浏览器内按契约口径计算，不发出任何请求。
// 口径与 api/demo.py 保持一致：active 排除 rejected，entered 为全部入池（含 rejected），passed 含 verified，
// today 按北京时间，任务不含 rejected，排序后以 id 升序为稳定次排序。
import { ApiError, type Api, type Meta, type Opportunity, type OpportunityQuery, type OverviewData } from './contract'
import { beijingDay } from '@/lib/utils'
import { MOCK_ROWS, MOCK_SCOUTS, MOCK_SOURCES, mockDetail, type MockRow } from './mock-data'
import { mockSuppliersApi } from './mock-suppliers'

const BEIJING_OFFSET_MS = 8 * 60 * 60 * 1000

function beijingDate(ms: number): Date {
  return new Date(ms + BEIJING_OFFSET_MS)
}

/** 北京时间「几天前的时:分」→ UTC 时刻 */
function createdAt(row: MockRow, now: number): string {
  const today = beijingDate(now)
  const utc = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - row.at[0], row.at[1], row.at[2])
  return new Date(utc - BEIJING_OFFSET_MS).toISOString()
}

/** 与服务端一致：按码点比较，不做本地化排序 */
function compareText(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0
}

export function listOpportunities(query: OpportunityQuery, now = Date.now()): { items: Opportunity[]; total: number } {
  const q = query.q?.trim().toLowerCase() ?? ''
  const today = beijingDay(new Date(now).toISOString())
  let rows = MOCK_ROWS.map((row) => ({ row, created_at: createdAt(row, now) }))
  if (q) rows = rows.filter(({ row }) => `${row.title}\n${row.summary}`.toLowerCase().includes(q))
  if (query.path_type) rows = rows.filter(({ row }) => row.path_type === query.path_type)
  if (query.status) rows = rows.filter(({ row }) => row.status === query.status)
  if (query.today_only) rows = rows.filter(({ created_at }) => beijingDay(created_at) === today)
  if (query.active_only) rows = rows.filter(({ row }) => row.status !== 'rejected')

  const sign = query.order === 'asc' ? 1 : -1
  rows.sort((a, b) => {
    const by = query.sort === 'title' ? compareText(a.row.title, b.row.title) : a.created_at.localeCompare(b.created_at)
    return by * sign || a.row.id.localeCompare(b.row.id)
  })

  const total = rows.length
  const start = (query.page - 1) * query.page_size
  const items = rows.slice(start, start + query.page_size).map(
    ({ row, created_at }): Opportunity => ({
      id: row.id,
      title: row.title,
      path_type: row.path_type,
      status: row.status,
      created_at,
      summary: row.summary,
    }),
  )
  return { items, total }
}

export function overview(now = Date.now()): OverviewData {
  const rows = MOCK_ROWS.map((row) => ({ row, created_at: createdAt(row, now) }))
  const active = rows.filter(({ row }) => row.status !== 'rejected')
  const count = (status: Opportunity['status']) => active.filter(({ row }) => row.status === status).length
  const tasks = active
    .map(({ row, created_at }) => {
      const due = new Date(Date.parse(created_at) + 7 * 86400_000)
      const status = { pending: 'open', passed: 'in_progress', verified: 'done', rejected: 'closed' }[row.status]
      return { id: row.id, title: row.title, due_date: beijingDay(due.toISOString()), status }
    })
    .sort((a, b) => a.due_date.localeCompare(b.due_date) || a.id.localeCompare(b.id))
  return {
    active_scouts: MOCK_SCOUTS.filter((s) => s.active).length,
    total_scouts: MOCK_SCOUTS.length,
    active_count: active.length,
    new_today: rows.filter(({ created_at }) => beijingDay(created_at) === beijingDay(new Date(now).toISOString())).length,
    pending_count: count('pending'),
    sources: MOCK_SOURCES,
    tasks,
    funnel: {
      entered: rows.length,
      passed: count('passed') + count('verified'),
      pending: count('pending'),
      rejected: rows.length - active.length,
      verified: count('verified'),
    },
  }
}

function meta(now: number): Meta {
  return { mode: 'demo', as_of: new Date(now).toISOString() }
}

function check(query: OpportunityQuery, now: number) {
  if (!Number.isInteger(query.page) || query.page < 1) throw new ApiError('invalid_page', 'page 从 1 开始', 422)
  if (!Number.isInteger(query.page_size) || query.page_size < 1 || query.page_size > 100)
    throw new ApiError('invalid_page_size', 'page_size 须在 1–100', 422)
  return listOpportunities(query, now)
}

const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 120))

export const mockApi: Api = {
  mode: 'mock',
  dataMode: 'demo',
  real: false,
  async getOverview() {
    await tick()
    const now = Date.now()
    return { data: overview(now), meta: meta(now) }
  },
  async getOpportunities(query) {
    await tick()
    const now = Date.now()
    const { items, total } = check(query, now)
    return { data: { items, total, page: query.page, page_size: query.page_size }, meta: meta(now) }
  },
  async getOpportunityDetail(id) {
    await tick()
    const row = MOCK_ROWS.find((r) => r.id === id)
    return row ? mockDetail(row) : null
  },
  // 资源中心的示例样例（只读）；挂在本体上，调用方与用例拿到的仍是同一个 mockApi
  suppliers: mockSuppliersApi,
}

export const MOCK_LABEL = '示例数据 · 模拟'
export const MOCK_LEGACY_URL = 'http://127.0.0.1:8800'
