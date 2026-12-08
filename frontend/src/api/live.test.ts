import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, type Opportunity } from './contract'
import { liveApi } from './live'
import { unconfiguredApi } from './unconfigured'
import { wireMetrics, wireRealDetail, wireRealOverview, wireRealPage, wireScouts } from '@/test/real-fixtures'
import { wireWorkbenchAnalytics } from '@/test/analytics-fixtures'
import {
  SETTINGS_ADMIN_META,
  filterSynthSources,
  settingsCapability,
  synthSourceDetails,
  synthWriteResult,
  wireSettingsSummary,
} from '@/test/settings-fixtures'

const demo = liveApi(false)
const real = liveApi(true)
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
    await demo.getOpportunities({ q: ' 锯 ', path_type: 'procurement', status: 'pending', today_only: true, page: 2, page_size: 50, sort: 'title', order: 'asc' })
    const url = new URL((fetchMock.mock.calls[0]?.[0] as string) ?? '', 'http://localhost')
    expect(url.pathname).toBe('/api/v1/opportunities')
    expect(Object.fromEntries(url.searchParams)).toEqual({ mode: 'demo', q: '锯', path_type: 'procurement', status: 'pending', today_only: 'true', page: '2', page_size: '50', sort: 'title', order: 'asc' })
  })
  it('health 与 overview', async () => {
    const overview = { data: { active_scouts: 3, total_scouts: 4, active_count: 22, new_today: 3, pending_count: 5, sources: [{ name: '来源 A', status: 'ok' }], tasks: [{ id: 'L-1', title: '折叠锯', due_date: '2026-12-14', status: 'open' }], funnel: { entered: 22, passed: 14, pending: 5, rejected: 4, verified: 3 } }, meta: { mode: 'demo', as_of: '2026-12-07T02:00:00Z' } }
    stub(json({ status: 'ok', version: 'v1', legacy_url: 'http://127.0.0.1:8800' }), json(overview))
    expect(await demo.getHealth!()).toMatchObject({ status: 'ok', version: 'v1' })
    expect((await demo.getOverview()).data.funnel.entered).toBe(22)
    expect(String(fetchMock.mock.calls[1]?.[0])).toContain('/api/v1/overview?mode=demo')
  })
})

describe('live · 失败一律抛错，不返回样例', () => {
  it('契约错误体：保留 code、message、request_id 与 HTTP 状态', async () => {
    stub(json({ error: { code: 'invalid_mode', message: '只支持 mode=demo', request_id: 'req-42' } }, 422))
    const error = await demo.getOverview().catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ code: 'invalid_mode', message: '只支持 mode=demo', requestId: 'req-42', status: 422 })
  })
  it('非 JSON 的 404 只给出 HTTP 状态', async () => {
    stub(new Response('Not Found', { status: 404 }))
    await expect(demo.getHealth!()).rejects.toMatchObject({ code: 'http_404', status: 404 })
  })
  it('网络失败', async () => {
    stub(new TypeError('Failed to fetch'))
    await expect(demo.getOverview()).rejects.toMatchObject({ code: 'network' })
  })
  it('响应不符合契约（未知枚举、缺字段）', async () => {
    stub(json(page([{ ...item, status: 'archived' as never }])))
    await expect(demo.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc' })).rejects.toMatchObject({ code: 'contract_mismatch' })
    stub(json({ data: { items: [] } }))
    await expect(demo.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc' })).rejects.toMatchObject({ code: 'contract_mismatch' })
  })
})

describe('live · 真实模式', () => {
  const query = { page: 1, page_size: 20, sort: 'created_at', order: 'desc' } as const
  it('请求显式带 mode=real', async () => {
    stub(json({ data: wireRealPage(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }), json({ data: wireRealOverview(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    await real.getOpportunities({ ...query })
    expect((await real.getOverview()).data.active_count).toBe(2)
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(/\/api\/v1\/opportunities\?mode=real&/)
    expect(String(fetchMock.mock.calls[1]?.[0])).toBe('/api/v1/overview?mode=real')
  })
  it('服务回显演示数据时按契约不符处理，不当作真实数据', async () => {
    const echoed = wireRealPage()
    stub(json({ data: echoed, meta: { mode: 'demo', as_of: '2026-12-07T02:00:00Z' } }))
    await expect(real.getOpportunities({ ...query })).rejects.toMatchObject({ code: 'contract_mismatch', message: expect.stringContaining('meta.mode=demo') })
  })
  it('演示数据出现在真实接口的位置时按契约不符处理', async () => {
    stub(json({ ...page([item]), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    await expect(real.getOpportunities({ ...query })).rejects.toMatchObject({ code: 'contract_mismatch', message: expect.stringContaining('batch_id') })
  })
  it('真实接口标成模拟数据时按契约不符处理（契约规定恒为运营数据）', async () => {
    stub(json({ data: { ...wireRealPage(), data_origin: 'simulated' }, meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    await expect(real.getOpportunities({ ...query })).rejects.toMatchObject({ code: 'contract_mismatch', message: expect.stringContaining('data_origin') })
  })
  it('真实模式不可用时保留服务给出的原因', async () => {
    stub(json({ error: { code: 'real_unavailable', message: '未配置真实数据来源', request_id: 'req-9' } }, 503))
    await expect(real.getOverview()).rejects.toMatchObject({ code: 'real_unavailable', message: '未配置真实数据来源', status: 503, requestId: 'req-9' })
  })
  it('两种模式是不同客户端，各自带 mode', () => {
    expect(demo.dataMode).toBe('demo')
    expect(real.dataMode).toBe('real')
  })
})

describe('示例数据构建 · 真实模式', () => {
  it('一律报未配置，不返回样例', async () => {
    await expect(unconfiguredApi.getOverview()).rejects.toMatchObject({ code: 'real_unconfigured' })
    await expect(unconfiguredApi.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc' })).rejects.toMatchObject({ code: 'real_unconfigured' })
    await expect(unconfiguredApi.getScouts!()).rejects.toMatchObject({ code: 'real_unconfigured' })
    await expect(unconfiguredApi.getMetrics!()).rejects.toMatchObject({ code: 'real_unconfigured' })
    await expect(unconfiguredApi.getOpportunityDetail!('x')).rejects.toMatchObject({ code: 'real_unconfigured' })
  })
})

describe('live · 真实模式的探测、指标与详情', () => {
  const jsonOf = (body: unknown) => json(body)
  it('探测：请求带 mode=real，映射为展示行，失败摘要来自运行记录', async () => {
    stub(jsonOf({ data: wireScouts(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    const { data } = await real.getScouts!()
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/v1/scouts?mode=real')
    expect(data.total).toBe(3)
    expect(data.enabled).toBe(1)
    expect(data.items[0]).toMatchObject({ id: 'scout-a', enabled: true, last_run: { status: 'succeeded', at: '2026-12-06T01:05:00Z', failure: null }, next_run_at: '2026-12-08T01:00:00Z' })
    expect(data.items[1]?.last_run).toEqual({ status: 'failed', at: '2026-12-06T02:01:00Z', failure: '2 步失败：合成来源甲、合成来源乙' })
    // 没有运行记录：保持未知，不推算
    expect(data.items[2]).toMatchObject({ enabled: null, last_run: null, next_run_at: null })
  })
  it('指标：按批次、来源、配置版本与合计分段，复算比率与服务比率一并保留', async () => {
    stub(jsonOf({ data: wireMetrics(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    const { data } = await real.getMetrics!()
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/v1/metrics?mode=real')
    expect(data.sections.map((s) => s.title)).toEqual(['按批次', '按来源', '按配置版本', '跨批合计'])
    const bySource = data.sections[1]!.rows
    expect(bySource[0]).toMatchObject({ batch: '合成批次甲', group: '来源：合成来源甲', metric: 'confirm', numerator: 5, denominator: 100, rate: 0.05, state: 'ok', immature: 2 })
    expect(bySource[3]).toMatchObject({ group: '来源：合成来源乙', metric: 'confirm', numerator: 0, denominator: 0, state: 'no_data', immature: 3 })
    expect(data.sections[2]!.rows[0]).toMatchObject({ group: '该配置版本', config_version: 'cv-1' })
    expect(data.sections[3]!.rows[0]).toMatchObject({ batch: '跨批合计', group: expect.stringContaining('跨批合并 0 条') })
    expect(data.unavailable).toEqual([{ batch: '合成批次乙', reason: '快照文件缺失' }])
    expect(data.origin).toBe('operational')
    expect(data.notes[0]).toContain('观察期 336 小时')
  })
  it('详情：ID 写入路径并编码，mode=real', async () => {
    // 服务把详情放在 data 里，外层是 meta
    stub(jsonOf({ data: wireRealDetail('a/b'), meta: { mode: 'real', as_of: '2026-12-01T05:44:45Z' } }))
    const detail = await real.getOpportunityDetail!('a/b')
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/v1/opportunities/a%2Fb?mode=real')
    expect(detail).toMatchObject({ id: 'a/b', cutoff: '2026-12-15T04:35:01Z' })
  })
  it('列表与概览：请求带 mode=real 并通过契约校验', async () => {
    stub(jsonOf({ data: wireRealPage(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }), jsonOf({ data: wireRealOverview(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    const page = await real.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc', batch_id: 'synth-1' })
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/v1/opportunities?mode=real&')
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('batch_id=synth-1')
    expect(page.data).toMatchObject({ total: 2, batches: [{ batch_id: 'synth-1' }, { batch_id: 'synth-2' }] })
    expect((await real.getOverview()).data).toMatchObject({ leads: 2, scouts_state: 'ok' })
  })
  it('真实列表出现契约外的状态时按契约不符处理', async () => {
    const page = wireRealPage()
    stub(jsonOf({ data: { ...page, items: [{ ...page.items[0]!, status: 'archived' }] }, meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    await expect(real.getOpportunities({ page: 1, page_size: 20, sort: 'created_at', order: 'desc' })).rejects.toMatchObject({ code: 'contract_mismatch' })
  })
  it('演示模式没有探测、指标与详情接口', () => {
    expect(demo.getScouts).toBeUndefined()
    expect(demo.getMetrics).toBeUndefined()
    expect(demo.getOpportunityDetail).toBeUndefined()
  })
})

describe('live · M4 admin 客户端写请求形状', () => {
  it('重试必须带 JSON 空体、content-type、CSRF 与幂等头（写守卫拒绝无 body 请求：2026-12-07 浏览器补验 415）', async () => {
    stub(
      json({ data: { csrf_token: 'tok-1' }, meta: { mode: 'admin', as_of: '2026-12-07T06:00:00Z' } }),
      json({ data: { run_id: 'sch-9', status: 'queued' }, meta: { mode: 'admin', as_of: '2026-12-07T06:00:00Z' } }),
    )
    await real.manage!.capability()
    await real.manage!.retryRun('sch-9', 'idem-1')
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(String(url)).toContain('/api/v1/admin/runs/sch-9/retry')
    const headers = init.headers as Record<string, string>
    expect(headers['content-type']).toBe('application/json')
    expect(headers['x-csrf-token']).toBe('tok-1')
    expect(headers['idempotency-key']).toBe('idem-1')
    expect(init.body).toBe('{}')
  })
  it('立即运行同样带 JSON 空体与全部写头', async () => {
    stub(
      json({ data: { csrf_token: 'tok-2' }, meta: { mode: 'admin', as_of: '2026-12-07T06:00:00Z' } }),
      json({ data: { run_id: 'r-1', status: 'queued' }, meta: { mode: 'admin', as_of: '2026-12-07T06:00:00Z' } }),
    )
    await real.manage!.capability()
    await real.manage!.runNow('sc-1', 'idem-2')
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(String(url)).toContain('/api/v1/admin/scouts/sc-1/runs')
    const headers = init.headers as Record<string, string>
    expect(headers['content-type']).toBe('application/json')
    expect(init.body).toBe('{}')
  })
})

describe('live · M8 冻结分析筛选与工作台数据分析客户端', () => {
  it('getMetrics 透传冻结筛选参数（batch_id / source / config_version）并校验转化与来源质量契约', async () => {
    stub(json({ data: wireMetrics(), meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    const { data } = await real.getMetrics!(undefined, {
      batch_id: 'synth-1',
      source: '合成来源甲',
      config_version: 'cv-1',
    })
    const url = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://localhost')
    expect(url.pathname).toBe('/api/v1/metrics')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      mode: 'real',
      batch_id: 'synth-1',
      source: '合成来源甲',
      config_version: 'cv-1',
    })
    expect(data.report?.conversion.stages).toHaveLength(4)
    expect(data.report?.source_quality[0]?.valid_quote).toBe(4)
  })

  it('getMetrics 缺少 M8 必填字段时按 contract_mismatch 拒绝', async () => {
    const broken = { ...wireMetrics() } as Record<string, unknown>
    delete broken.conversion
    stub(json({ data: broken, meta: { mode: 'real', as_of: '2026-12-07T02:00:00Z' } }))
    await expect(real.getMetrics!()).rejects.toMatchObject({ code: 'contract_mismatch' })
  })

  it('analytics.getWorkbench 透传全部查询参数并通过多周期补货契约校验，演示客户端不暴露 analytics', async () => {
    expect(demo.analytics).toBeUndefined()
    stub(json({ data: wireWorkbenchAnalytics(), meta: { mode: 'admin', as_of: '2026-12-08T08:00:00Z' } }))
    const res = await real.analytics!.getWorkbench({
      data_class: 'simulated',
      scout_id: 'scout-b',
      version_id: 'ver-b-v1',
      path_type: 'creator',
      currency: ' USD ',
      scope: 'restock',
      window_from: '2026-12-01T00:00:00Z',
      window_to: '2026-12-08T08:00:00Z',
    })
    const [rawUrl, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(init.method).toBe('GET')
    const url = new URL(rawUrl, 'http://localhost')
    expect(url.pathname).toBe('/api/v1/admin/analytics')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      data_class: 'simulated',
      scout_id: 'scout-b',
      version_id: 'ver-b-v1',
      path_type: 'creator',
      currency: 'USD',
      scope: 'restock',
      window_from: '2026-12-01T00:00:00Z',
      window_to: '2026-12-08T08:00:00Z',
    })
    expect(res.meta.mode).toBe('admin')
    expect(res.data.projects.comparable.filter((p) => p.project_id === 'prj-00000000000000000002')).toHaveLength(2)
  })

  it('analytics.getWorkbench 契约异常与 422/503 错误保留完整错误信封，不回退样例', async () => {
    // meta.mode 不是 admin
    stub(json({ data: wireWorkbenchAnalytics(), meta: { mode: 'demo', as_of: '2026-12-08T08:00:00Z' } }))
    await expect(real.analytics!.getWorkbench({})).rejects.toMatchObject({ code: 'contract_mismatch' })

    // data 缺关键字段
    const bad = { ...wireWorkbenchAnalytics(), source_kind: 'wrong' }
    stub(json({ data: bad, meta: { mode: 'admin', as_of: '2026-12-08T08:00:00Z' } }))
    await expect(real.analytics!.getWorkbench({})).rejects.toMatchObject({ code: 'contract_mismatch' })

    // 422 scout_unknown
    stub(json({ error: { code: 'scout_unknown', message: '指定的 Scout 不存在', request_id: 'req-422' } }, 422))
    await expect(real.analytics!.getWorkbench({ scout_id: 'ghost' })).rejects.toMatchObject({
      code: 'scout_unknown',
      status: 422,
      requestId: 'req-422',
    })

    // 503 admin_not_configured
    stub(json({ error: { code: 'admin_not_configured', message: '未配置管理工作台', request_id: 'req-503' } }, 503))
    await expect(real.analytics!.getWorkbench({})).rejects.toMatchObject({
      code: 'admin_not_configured',
      status: 503,
      requestId: 'req-503',
    })
  })

  it('M9 settings 客户端：演示模式不暴露；真实模式支持摘要、筛选列表、详情与带 CSRF 的新建/编辑，并校验契约', async () => {
    expect(demo.settings).toBeUndefined()
    expect(real.settings).toBeDefined()

    // 1. GET /api/v1/admin/settings
    stub(json(wireSettingsSummary()))
    const summary = await real.settings!.summary()
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/v1/admin/settings')
    expect(summary.data.platforms).toHaveLength(3)

    // 2. GET /api/v1/admin/sources 带筛选与分页参数
    stub(json(filterSynthSources(synthSourceDetails(), { connector: 'find_tender', usage_policy: 'allowed', recorded_only: true, page: 2, page_size: 20 })))
    const listRes = await real.settings!.listSources({
      q: ' 采购 ',
      connector: 'find_tender',
      usage_policy: 'allowed',
      recorded_only: true,
      page: 2,
      page_size: 20,
    })
    const listUrl = new URL(String(fetchMock.mock.calls[0]?.[0]), 'http://localhost')
    expect(listUrl.pathname).toBe('/api/v1/admin/sources')
    expect(Object.fromEntries(listUrl.searchParams)).toEqual({
      q: '采购',
      connector: 'find_tender',
      usage_policy: 'allowed',
      recorded_only: 'true',
      page: '2',
      page_size: '20',
    })
    expect(listRes.data.page).toBe(2)
    expect(listRes.data.page_size).toBe(20)
    expect(listRes.data.items).toHaveLength(0)

    // 3. GET /api/v1/admin/sources/{id}
    const detailFixture = synthSourceDetails()[0]!
    stub(json({ data: detailFixture, meta: SETTINGS_ADMIN_META }))
    const detail = await real.settings!.sourceDetail('src-fts-replay')
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe('/api/v1/admin/sources/src-fts-replay')
    expect(detail.data.masked_fields).toContain('endpoint_or_path')

    // 4. POST /api/v1/admin/sources 经 capability 取得 CSRF 后携带 X-CSRF-Token 提交
    stub(
      json({ data: settingsCapability(), meta: SETTINGS_ADMIN_META }),
      json({ data: synthWriteResult(detailFixture, 'create', 'ops-a'), meta: SETTINGS_ADMIN_META }),
    )
    await real.manage!.capability()
    const created = await real.settings!.createSource({
      name: '新建来源',
      connector: 'find_tender',
      access_mode: 'replay_file',
      description: '',
      data_scope: '',
      auth_subject: '',
      auth_note: '',
      usage_policy: 'missing_auth',
      rate_limit_per_hour: 30,
      endpoint_or_path: 'fixtures/fts-2026-11-30.json',
      idempotency_key: 'idem-live-1',
      operator: 'ops-a',
    })
    expect(created.data.write.kind).toBe('create')
    const writeCall = fetchMock.mock.calls[1] as [string, RequestInit]
    expect(writeCall[0]).toBe('/api/v1/admin/sources')
    expect(writeCall[1].method).toBe('POST')
    expect((writeCall[1].headers as Record<string, string>)['x-csrf-token']).toBe('csrf-m9-test')

    // 5. POST /api/v1/admin/sources/{id} 遇 409 version_conflict 保留错误信封
    stub(json({ error: { code: 'version_conflict', message: '版本冲突', request_id: 'req-409' } }, 409))
    await expect(
      real.settings!.editSource('src-fts-replay', {
        expected_version: 2,
        clear_auth_record_ref: false,
        idempotency_key: 'idem-live-2',
        operator: 'ops-a',
      }),
    ).rejects.toMatchObject({ code: 'version_conflict', status: 409, requestId: 'req-409' })

    // 6. 响应不符合契约时抛 contract_mismatch
    stub(json({ data: { broken: true }, meta: SETTINGS_ADMIN_META }))
    await expect(real.settings!.summary()).rejects.toMatchObject({ code: 'contract_mismatch' })
  })
})
