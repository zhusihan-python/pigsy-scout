import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import App from './App'
import { withMode } from './data-mode'
import { apiStatusText } from './hooks'
import { ApiError, type Meta, type OpportunityQuery } from './api'
import type { Query } from '@tanstack/react-query'
import { unconfiguredApi } from './api/unconfigured'
import { toMetrics, toScouts } from './api/real-view'
import { wireMetrics, wireRealDetail, wireRealOverview, wireRealPage, wireScouts } from './test/real-fixtures'

// 以下全部为合成夹具（test/real-fixtures.ts），只验证映射与展示，不含真实或演示数据
const meta: Meta = { mode: 'real', as_of: '2026-12-07T02:00:00Z' }

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}

interface Real {
  /** 返回契约原始形状，由 live 客户端同一套映射转成展示模型 */
  scouts?: ReturnType<typeof wireScouts>
  metrics?: ReturnType<typeof wireMetrics>
  page?: ReturnType<typeof wireRealPage>
  detail?: ReturnType<typeof wireRealDetail> | 'missing'
  overview?: ReturnType<typeof wireRealOverview>
}

/** 示例构建没有真实接口：这里临时挂上返回合成数据的接口，代表已发布的真实接口 */
function open(url: string, real: Real = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const list = vi.fn(async (_query: OpportunityQuery) => ({ data: real.page ?? wireRealPage(), meta }))
  vi.spyOn(unconfiguredApi, 'getOverview').mockResolvedValue({ data: real.overview ?? wireRealOverview(), meta })
  if (real.scouts) vi.spyOn(unconfiguredApi, 'getScouts').mockResolvedValue({ data: toScouts(real.scouts), meta })
  if (real.metrics) vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(real.metrics), meta })
  if (real.page) vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(list)
  if (real.detail === 'missing') vi.spyOn(unconfiguredApi, 'getOpportunityDetail').mockRejectedValue(new ApiError('not_found', '没有这条商机', 404, 'req-1'))
  else if (real.detail) vi.spyOn(unconfiguredApi, 'getOpportunityDetail').mockResolvedValue(real.detail)
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { client, list, at: () => decodeURIComponent(screen.getByTestId('location').textContent ?? '') }
}
const pressed = (name: string) => screen.getByRole('button', { name, pressed: true })
const alert = () => screen.findByRole('alert', {}, { timeout: 4000 })

describe('数据模式 · 地址与隔离', () => {
  it('缺省为演示数据，不带 mode 参数', async () => {
    open('/app/opportunities')
    await screen.findByRole('table')
    expect(screen.getByTestId('location')).toHaveTextContent('/opportunities')
    expect(screen.getByText('示例数据 · 模拟')).toBeInTheDocument()
    expect(pressed('演示数据')).toBeInTheDocument()
  })

  it('切到真实数据：地址写入 mode=real，示例构建报未配置，不显示样例', async () => {
    const user = userEvent.setup()
    const { at } = open('/app/opportunities')
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: '真实数据' }))
    const box = await alert()
    expect(within(box).getByText(/当前为示例数据构建，未配置真实数据来源/)).toBeInTheDocument()
    expect(within(box).getByText(/code=real_unconfigured/)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^查看商机/ })).not.toBeInTheDocument()
    expect(at()).toBe('/opportunities?mode=real')
    expect(screen.getByText('真实数据 · 未配置')).toBeInTheDocument()
    expect(screen.queryByText('示例数据 · 模拟')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '演示数据' }))
    await screen.findByRole('table')
    expect(at()).toBe('/opportunities')
  })

  it('真实数据还在读取时不显示演示行作为占位', async () => {
    // 让真实请求一直挂起，观察切换瞬间的画面
    vi.spyOn(unconfiguredApi, 'getOpportunities').mockReturnValue(new Promise(() => {}))
    const user = userEvent.setup()
    open('/app/opportunities')
    await screen.findAllByRole('link', { name: /^查看商机/ })
    await user.click(screen.getByRole('button', { name: '真实数据' }))
    await waitFor(() => expect(screen.getByText('真实数据 · 未配置')).toBeInTheDocument())
    expect(screen.queryByRole('link', { name: /^查看商机/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByRole('main').querySelector('[aria-busy="true"]')).not.toBeNull()
  })

  it('深链 mode=real 即使条件命中样例也只报未配置', async () => {
    open('/app/opportunities?mode=real&q=钛合金')
    await alert()
    expect(screen.queryByRole('link', { name: '查看商机 钛合金营钉 1,200 支' })).not.toBeInTheDocument()
  })

  it('切换模式关闭已打开的详情并清掉旧缓存，切回不弹回', async () => {
    const user = userEvent.setup()
    const { client, at } = open('/app/opportunities?q=钛合金')
    await user.click(await screen.findByRole('link', { name: '查看商机 钛合金营钉 1,200 支' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Trailhead Outfitters')).toBeInTheDocument()
    const withId = { queryKey: ['opportunity-detail'], predicate: (q: Query) => q.queryKey[2] != null }
    expect(client.getQueryCache().findAll(withId)).toHaveLength(1)

    // 抽屉是模态的，页头对辅助技术不可见；绕过可访问性查询直接触发切换
    fireEvent.click(screen.getByText('真实数据'))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(at()).toBe('/opportunities?q=钛合金&mode=real')
    // 只剩真实模式下未选中任何商机的空观察项；演示详情与其 id 都已不在缓存
    expect(client.getQueryCache().findAll(withId)).toHaveLength(0)
    expect(client.getQueryCache().findAll({ queryKey: ['opportunity-detail', 'demo'] })).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: '演示数据' }))
    expect(at()).toBe('/opportunities?q=钛合金')
    await screen.findByRole('link', { name: '查看商机 钛合金营钉 1,200 支' })
    // 旧详情缓存已清，重新打开才出现
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(client.getQueryCache().findAll(withId)).toHaveLength(0)
    await user.click(screen.getByRole('link', { name: '查看商机 钛合金营钉 1,200 支' }))
    expect(await within(await screen.findByRole('dialog')).findByText('Trailhead Outfitters')).toBeInTheDocument()
  })

  it('页内链接带上当前模式；演示不写入地址', () => {
    expect(withMode('real', 'status=passed')).toBe('status=passed&mode=real')
    expect(withMode('demo', 'status=passed')).toBe('status=passed')
    expect(withMode('demo')).toBe('')
    expect(withMode('real')).toBe('mode=real')
  })

  it('导航与概览下钻在真实模式下保持 mode=real', async () => {
    open('/app/?mode=real', { metrics: wireMetrics() })
    await screen.findByRole('link', { name: /^活跃商机.*打开商机列表/ })
    expect(screen.getByRole('link', { name: /^活跃商机.*打开商机列表/ })).toHaveAttribute('href', '/app/opportunities?active_only=true&mode=real')
    expect(screen.getByRole('link', { name: /^待核实.*打开商机列表/ })).toHaveAttribute('href', '/app/opportunities?status=pending&mode=real')
    expect(screen.getByRole('link', { name: /^配置启用的探测.*打开对应模块/ })).toHaveAttribute('href', '/app/scouts?mode=real')
    expect(screen.getAllByRole('link', { name: '商机中心' })[0]).toHaveAttribute('href', '/app/opportunities?mode=real')
    // 示例构建不带截至时间，页头标为未配置
    expect(screen.getAllByText('真实数据 · 未配置').length).toBeGreaterThan(0)
    // 真实概览的来源类别与批次状态原样显示
    expect(screen.getByText(/真实数据 · 运营数据 · 入池线索 2 条/)).toBeInTheDocument()
    const batches = screen.getByRole('heading', { name: '批次' }).closest('section')!
    expect(within(batches).getByText('合成批次甲')).toBeInTheDocument()
    expect(within(batches).getByText(/2 条线索 · 冻结截止 2026-12-15 12:35 北京时间/)).toBeInTheDocument()
    expect(within(batches).getByText(/不可用：快照文件缺失/)).toBeInTheDocument()
  })

  it('演示模式的导航与下钻不带 mode', async () => {
    open('/app/')
    await screen.findByRole('link', { name: /^待核实.*打开商机列表/ })
    expect(screen.getByRole('link', { name: /^待核实.*打开商机列表/ })).toHaveAttribute('href', '/app/opportunities?status=pending')
    expect(screen.getAllByRole('link', { name: '商机中心' })[0]).toHaveAttribute('href', '/app/opportunities')
  })

  it('真实切到演示时清掉批次筛选，真实批次不进入演示的地址与请求', async () => {
    const user = userEvent.setup()
    const { at, list } = open('/app/opportunities?mode=real&batch_id=ops-9', { page: wireRealPage() })
    await screen.findByRole('table')
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ batch_id: 'ops-9' }), expect.anything())
    expect(at()).toBe('/opportunities?mode=real&batch_id=ops-9')
    // 抽屉未打开时页头可点；换成真实点击切换按钮
    await user.click(screen.getByRole('button', { name: '演示数据' }))
    await waitFor(() => expect(at()).toBe('/opportunities'))
    expect(at()).not.toContain('batch_id')
    // 切回真实后批次筛选不会自己回来
    await user.click(screen.getByRole('button', { name: '真实数据' }))
    await waitFor(() => expect(at()).toBe('/opportunities?mode=real'))
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.not.objectContaining({ batch_id: 'ops-9' }), expect.anything()))
  })

  it('侧栏 API 状态：连接失败后不显示当前状态，只给上次检测结果', () => {
    expect(apiStatusText({ status: 'ok', version: 'v1' }, false)).toBe('ok · v1')
    expect(apiStatusText(undefined, false)).toBe('检查中…')
    expect(apiStatusText({ status: 'ok', version: 'v1' }, true)).toBe('连接失败 · 上次检测 ok · v1')
    expect(apiStatusText({ status: 'ok', version: 'v1' }, true)).not.toMatch(/^ok/)
    expect(apiStatusText(undefined, true)).toBe('连接失败')
  })

  it('真实概览的新增数标为冻结截止日，不写成今天；筛选通过不写成验证中或已确认', async () => {
    const overview = wireRealOverview()
    overview.new_today = 2
    overview.funnel = { entered: 3, passed: 2, pending: 0, rejected: 1, verified: 0 }
    open('/app/?mode=real', { overview })
    const added = await screen.findByRole('link', { name: /^冻结截止日新增 2，/ })
    // 基准日取 meta.as_of 的北京自然日（夹具为 12-07 10:00），与打开页面的日期无关
    expect(added).toHaveAttribute('href', '/app/opportunities?today_only=true&mode=real')
    expect(added).toHaveTextContent('2026-12-07 入池 · 按冻结截止，不是今天')
    expect(screen.queryByRole('link', { name: /^今日新增/ })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /^截至冻结截止的待办/ })).toBeInTheDocument()
    expect(screen.queryByText(/^今日优先处理/)).not.toBeInTheDocument()
    const passed = screen.getByRole('link', { name: '未获买家确认 2' })
    expect(passed).toHaveAttribute('href', '/app/opportunities?status=passed&mode=real')
    expect(screen.getByRole('link', { name: '已确认 0' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^验证中/ })).not.toBeInTheDocument()
  })
})

describe('探测管理', () => {
  it('演示模式说明不提供 Scout 运行状态，并保留旧工作台入口', async () => {
    open('/app/scouts')
    expect(await screen.findByRole('heading', { name: '探测管理', level: 1 })).toBeInTheDocument()
    const notice = await screen.findByText(/演示数据不提供 Scout 运行状态/)
    expect(notice.closest('[data-notice]')).toHaveAttribute('data-notice', 'unavailable')
    expect(screen.getByRole('link', { name: /前往旧工作台/ })).toHaveAttribute('href', 'http://127.0.0.1:8800')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('真实模式未配置时显示原因，不出空表或示例行', async () => {
    open('/app/scouts?mode=real')
    const box = await alert()
    expect(within(box).getByText(/code=real_unconfigured/)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByText('合成探测 A')).not.toBeInTheDocument()
  })

  it('状态表分开显示配置启用、实际最近运行、失败摘要与下次计划，无记录为未知', async () => {
    open('/app/scouts?mode=real', { scouts: wireScouts() })
    expect(await screen.findByText('配置启用 1 / 共 3 个')).toBeInTheDocument()
    const rows = within(await screen.findByRole('table')).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(3)
    expect(within(rows[0]!).getByText('运行成功')).toBeInTheDocument()
    expect(within(rows[0]!).getByText('已启用')).toBeInTheDocument()
    expect(within(rows[0]!).getByText('2026-12-06 09:05 北京时间')).toBeInTheDocument()
    expect(within(rows[0]!).getByText('—')).toBeInTheDocument()
    expect(within(rows[0]!).getByText('2026-12-08 09:00 北京时间')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('运行失败')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('2 步失败：合成来源甲、合成来源乙')).toBeInTheDocument()
    expect(within(rows[1]!).getByText('已停用')).toBeInTheDocument()
    expect(within(rows[1]!).getAllByText('未知')).toHaveLength(1)
    // 配置、最近运行、失败摘要、下次计划四项都没有记录
    expect(within(rows[2]!).getAllByText('未知')).toHaveLength(4)
  })

  it('有记录但为空时显示空状态', async () => {
    open('/app/scouts?mode=real', { scouts: { ...wireScouts(), total: 0, enabled: 0, items: [] } })
    expect(await screen.findByText('没有探测配置')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })
})

describe('核心指标', () => {
  it('演示模式不出示例数字，标明暂无成熟批次', async () => {
    open('/app/analytics')
    const notice = await screen.findByText(/演示数据不含成熟批次/)
    expect(notice.closest('[data-notice]')).toHaveAttribute('data-notice', 'no_data')
    expect(screen.queryByText(/5\/100/)).not.toBeInTheDocument()
  })

  it('真实明细按批次、来源、配置版本与合计分段，比率由分子分母复算', async () => {
    open('/app/analytics?mode=real', { metrics: wireMetrics() })
    await screen.findByRole('heading', { name: '按配置版本' })
    expect(screen.getByText(/来源：运营数据 · 汇总截止 2026-12-15 12:35 北京时间/)).toBeInTheDocument()
    expect(screen.getByText('批次「合成批次乙」不可用：快照文件缺失')).toBeInTheDocument()
    expect(screen.getAllByRole('table')).toHaveLength(4)
    const source = screen.getByRole('heading', { name: '按来源' }).closest('section')!
    expect(within(source).getAllByText('5/100 = 5.0%').length).toBeGreaterThan(0)
    expect(within(source).getAllByText('5/10 = 50.0%').length).toBeGreaterThan(0)
    expect(within(source).getAllByText('2/5 = 40.0%').length).toBeGreaterThan(0)
    // 批次的分组与合计的分组各一行
    expect(within(source).getAllByText('来源：合成来源甲')).toHaveLength(6)
    // 零分母：仍显示分子、分母与未成熟数，不显示比率
    const zero = within(source).getAllByText('来源：合成来源乙')[0]!.closest('tr')!
    expect(within(zero).getByText('暂无数据')).toBeInTheDocument()
    expect(within(zero).getByText('3')).toBeInTheDocument()
    const version = screen.getByRole('heading', { name: '按配置版本' }).closest('section')!
    expect(within(version).getAllByText('cv-1').length).toBeGreaterThan(0)
    const total = screen.getByRole('heading', { name: '跨批合计' }).closest('section')!
    expect(within(total).getAllByText('跨批合计').length).toBeGreaterThan(0)
    expect(within(total).getAllByText(/跨批合并 0 条/).length).toBeGreaterThan(0)
    expect(screen.getByText(/观察期 336 小时，报价时限 72 小时/)).toBeInTheDocument()
    expect(screen.getAllByText('按时有效报价且买家按时推进 2').length).toBeGreaterThan(0)
    expect(screen.getAllByText('超期才推进 1').length).toBeGreaterThan(0)
  })

  it('分母全为 0 时标明未成熟，不出现任何比率', async () => {
    const zero = wireMetrics()
    const blocks = [zero.batches[0]!, ...zero.batches[0]!.by_source, ...zero.batches[0]!.by_config_version, zero.total, ...zero.by_source, ...zero.by_config_version]
    for (const b of blocks) {
      Object.assign(b, { confirmation: { numerator: 0, denominator: 0, rate: null, state: 'no_data' }, contacted_confirmation: { numerator: 0, denominator: 0, rate: null, state: 'no_data' } })
      Object.assign(b, { quote: { numerator: 0, denominator: 0, rate: null, state: 'no_data', immature: 3, buckets: {} } })
    }
    open('/app/analytics?mode=real', { metrics: zero })
    const notice = await screen.findByText(/尚无观察期已满的线索/)
    expect(notice.closest('[data-notice]')).toHaveAttribute('data-notice', 'immature')
    expect(screen.queryByText(/%/)).not.toBeInTheDocument()
    expect(screen.getByText(/来源：运营数据/)).toBeInTheDocument()
  })

  it('服务比率与界面复算不一致时标出', async () => {
    const off = wireMetrics()
    Object.assign(off.total, { confirmation: { numerator: 5, denominator: 100, rate: 0.9, state: 'ok' } })
    open('/app/analytics?mode=real', { metrics: off })
    expect(await screen.findByText('与服务比率不一致')).toBeInTheDocument()
  })

  it('概览在真实模式下只列批次与合计，带来源类别并链接到明细', async () => {
    open('/app/?mode=real', { metrics: wireMetrics() })
    const card = (await screen.findByRole('heading', { name: '核心指标' })).closest('section')!
    expect((await within(card).findAllByText('5/100 = 5.0%')).length).toBeGreaterThan(0)
    expect(within(card).getByText(/来源：运营数据/)).toBeInTheDocument()
    expect(within(card).queryByText('来源：合成来源甲')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /查看口径与复算/ })).toHaveAttribute('href', '/app/analytics?mode=real')
  })

  it('真实指标读取失败时显示错误与重试，不填零或示例', async () => {
    vi.spyOn(unconfiguredApi, 'getMetrics').mockRejectedValue(new ApiError('real_unavailable', '快照读取失败', 503, 'req-3'))
    open('/app/?mode=real')
    const card = (await screen.findByRole('heading', { name: '核心指标' })).closest('section')!
    await waitFor(() => expect(within(card).getByText('快照读取失败')).toBeInTheDocument(), { timeout: 4000 })
    expect(within(card).queryByText('5/100 = 5.0%')).not.toBeInTheDocument()
  })
})

describe('真实商机列表与详情', () => {
  it('列表带批次与来源，按批次筛选写入地址并传给接口', async () => {
    const { list, at } = open('/app/opportunities?mode=real&batch_id=synth-1', { page: wireRealPage() })
    const rows = within(await screen.findByRole('table')).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(within(rows[0]!).getByText(/synth-1-.* · 合成批次甲 · synthetic-connector/)).toBeInTheDocument()
    expect(screen.getByLabelText('批次')).toHaveTextContent('合成批次甲')
    await waitFor(() => expect(list).toHaveBeenCalledWith(expect.objectContaining({ batch_id: 'synth-1' }), expect.anything()))
    expect(at()).toBe('/opportunities?mode=real&batch_id=synth-1')
    expect(screen.getByText(/真实数据 · 未配置/)).toBeInTheDocument()
  })

  it('真实列表把 passed 写成筛选通过，今日筛选项写明冻结截止日', async () => {
    const page = wireRealPage()
    page.items[0]!.status = 'passed'
    open('/app/opportunities?mode=real', { page })
    const rows = (await screen.findByRole('table')).querySelectorAll('tbody tr')
    // 夹具第二条是 verified，仍写已确认；只有 passed 改了文案
    expect(rows[0]!.textContent).toContain('筛选通过')
    expect(rows[0]!.textContent).not.toContain('已确认')
    expect(screen.queryByText('验证中')).not.toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: '仅冻结截止日新增' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: '仅今日新增' })).not.toBeInTheDocument()
  })

  it('跨页深链：当前页没有这条商机时按 ID 读取真实详情', async () => {
    const empty = { ...wireRealPage(), items: [], total: 0 }
    open('/app/opportunities?mode=real&selected=synth-1-bbbbbbbbbbbb', { page: empty, detail: wireRealDetail() })
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('heading', { name: '合成线索二' })).toBeInTheDocument()
    expect(within(dialog).getByText('合成买方')).toBeInTheDocument()
    expect(within(dialog).getByText('2026-12-15 12:35 北京时间', { selector: 'dd' })).toBeInTheDocument()
    expect(within(dialog).getByText(/已满 · 至 2026-12-15 12:35 北京时间/)).toBeInTheDocument()
    expect(within(dialog).getAllByText('是')).toHaveLength(2)
    expect(within(dialog).getByText(/限时内有效报价且买家推进/)).toBeInTheDocument()
    expect(within(dialog).getByText('筛选通过', { selector: 'dd' })).toBeInTheDocument()
    expect(within(dialog).getByText(/筛选通过 · rule-1 · 原因码 matched/)).toBeInTheDocument()
    expect(within(dialog).getByText(/任务 1 项 · 未关闭 0 项 · 结果：买家已推进/)).toBeInTheDocument()
    expect(within(dialog).getAllByText(/^公告 ocid-1/)).toHaveLength(2)
    expect(within(dialog).getByText(/标段 标段 1/)).toBeInTheDocument()
    expect(within(dialog).getByText(/合成口径说明/)).toBeInTheDocument()
    expect(within(dialog).getByText('已确认')).toBeInTheDocument()
  })

  it('详情里的空记录显示未知', async () => {
    const blank = wireRealDetail()
    Object.assign(blank, { buyer: null, screening: null, validation: null })
    blank.progress = { matured: false, contacted: false, confirmed: false, window_end: '2026-12-15T04:35:01Z', quote_status: 'pending', quote_bucket: null }
    open('/app/opportunities?mode=real&selected=x', { page: { ...wireRealPage(), items: [], total: 0 }, detail: blank })
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(/没有筛选记录/)).toBeInTheDocument()
    expect(within(dialog).getAllByText('否', { selector: 'dd' })).toHaveLength(2)
    expect(within(dialog).getAllByText(/报价时限未满/).length).toBeGreaterThan(0)
  })

  it('详情读取失败时给出原因与重试，列表字段保留', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?mode=real&selected=synth-1-aaaaaaaaaaaa', { page: wireRealPage(), detail: 'missing' })
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('没有这条商机')).toBeInTheDocument()
    expect(within(dialog).getByText('合成线索一')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: '重试' }))
    expect(await within(dialog).findByText(/request_id=req-1/)).toBeInTheDocument()
  })
})
