import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type Opportunity } from './contract'
import { liveApi } from './live'

const item: Opportunity = { id: 'L-1', title: '折叠锯', path_type: 'procurement', status: 'pending', created_at: '2026-12-07T00:00:00Z', summary: '示例' }
const page = (items: Opportunity[]) => ({ data: { items, total: items.length, page: 1, page_size: 20 }, meta: { mode: 'demo', as_of: '2026-12-07T02:00:00Z' } })
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const fetchMock = vi.fn()
afterEach(() => vi.unstubAllGlobals())

function stub(...responses: Array<Response | Error>) {
  fetchMock.mockReset()
  for (const r of responses) fetchMock.mockImplementationOnce(async () => {
    if (r instanceof Error) throw r
    return r
  })
  vi.stubGlobal('fetch', fetchMock)
}

describe('live · 请求', () => {
  it('同源 /api/v1，显式 mode=demo，查询参数原样编码', async () => {
    stub(json(page([item])))
    await liveApi.getOpportunities({ q: ' 锯 ', path_type: 'procurement', status: 'pending', today_only: true, page: 2, page_size: 50, sort: 'title', order: 'asc' })
    const url = new URL((fetchMock.mock.calls[0]?.[0] as string) ?? '', 'http://localhost')
    expect(url.pathname).toBe('/api/v1/opportunities')
    expect(Object.fromEntries(url.searchParams)).toEqual({ mode: 'demo', q: '锯', path_type: 'procurement', status: 'pending', today_only: 'true', page: '2', page_size: '50', sort: 'title', order: 'asc' })
  })
  it('health 与 overview', async () => {
    const overview = { data: { active_scouts: 3, total_scouts: 4, active_count: 22, new_today: 3, pending_count: 5, sources: [{ name: '来源 A', status: 'ok' }], tasks: [{ id: 'L-1', title: '折叠锯', due_date: '2026-12-14', status: 'open' }], funnel: { entered: 22, passed: 14, pending: 5, rejected: 4, verified: 3 } }, meta: { mode: 'demo', as_of: '2026-12-07T02:00:00Z' } }
    stub(json({ status: 'ok', version: 'v1', legacy_url: 'http://127.0.0.1:8800' }), json(overview))
    expect(await liveApi.getHealth!()).toMatchObject({ status: 'ok', version: 'v1' })
    expect((await liveApi.getOverview()).data.funnel.entered).toBe(22)
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain('/api/v1/overview?mode=demo')
  })
})

describe('live · 失败一律抛错，不返回样例', () => {
  it('契约错误体：保留 code、message、request_id 与 HTTP 状态', async () => {
    stub(json({ error: { code: 'invalid_mode', message: '只支持 mode=demo', request_id: 'req-42' } }, 422))
    const error = await liveApi.getOverview().catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code: 'invalid_mode', message: '只支持 mode=demo', requestId: 'req-42', status: 422 })
  })
  it('非 JSON 的 404 只给出 HTTP 状态', async () => {
    stub(new Response('Not Found', { status: 404 }))
    await expect(liveApi.getHealth!()).rejects.toMatchObject({ code: 'http_404', status: 404 })
  })
  it('网络失败', async () => {
    stub(new TypeError('Failed to fetch'))
    await expect(liveApi.getOverview()).rejects.toMatchObject({ code: 'network' })
  })
  it('响应不符合契约（未知枚举、缺字段）', async () => {
    stub(json(page([{ ...item, status: 'archived' as never }])))
    await expect(liveApi.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc' })).rejects.toMatchObject({ code: 'contract_mismatch' })
    stub(json({ data: { items: [] } }))
    await expect(liveApi.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc' })).rejects.toMatchObject({ code: 'contract_mismatch' })
  })
})
