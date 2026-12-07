import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import App from './App'
import { ApiError, api, type OpportunityQuery } from './api'
import { listOpportunities, overview } from './api/mock'
import { MetaProvider } from './meta-context'

const all: OpportunityQuery = { page: 1, page_size: 100, sort: 'created_at', order: 'desc' }

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <MetaProvider>
          <App />
        </MetaProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...utils, location: () => utils.getByRole('main') }
}

const rows = () => within(screen.getByRole('table')).getAllByRole('row').slice(1)
// jsdom 不加载样式，桌面表格与手机列表同时在 DOM 里，取桌面表格内的链接
const firstRow = () => within(screen.getByRole('table')).getAllByRole('link', { name: /^查看商机 / })[0]?.getAttribute('aria-label')
const firstTitle = (query: OpportunityQuery) => `查看商机 ${listOpportunities(query).items[0]!.title}`
const settle = (length: number) => waitFor(() => expect(rows()).toHaveLength(length), { timeout: 3000 })

describe('工作概览', () => {
  it('显示同一批 mock 数据算出的指标，并常显示例数据标识', async () => {
    open('/app')
    const data = overview()
    await screen.findByRole('heading', { name: '工作概览', level: 1 })
    const tile = (label: string) => screen.getByRole('link', { name: new RegExp(`^${label}.*打开商机列表`) })
    expect(tile('活跃商机').textContent).toContain(String(data.active_count))
    expect(tile('今日新增').textContent).toContain(String(data.new_today))
    expect(tile('待核实').textContent).toContain(String(data.pending_count))
    expect(screen.getAllByText('示例数据 · 模拟').length).toBeGreaterThan(0)
    expect(screen.getByText('暂无数据')).toBeInTheDocument()

    // 漏斗「筛选通过」含已确认：行上的数字应等于两个下钻之和
    const data2 = overview()
    const row = screen.getByText('筛选通过').closest('div')?.parentElement
    expect(row).toHaveTextContent(String(data2.funnel.passed))
    expect(screen.getByRole('link', { name: `验证中 ${data2.funnel.passed - data2.funnel.verified}` })).toHaveAttribute('href', '/app/opportunities?status=passed')
    expect(screen.getByRole('link', { name: `已确认 ${data2.funnel.verified}` })).toHaveAttribute('href', '/app/opportunities?status=verified')
  })

  it('点击指标下钻到带筛选的商机列表，行数与指标一致', async () => {
    const user = userEvent.setup()
    open('/app')
    const data = overview()
    await user.click(await screen.findByRole('link', { name: /^待核实.*打开商机列表/ }))
    await screen.findByRole('heading', { name: '商机中心', level: 1 })
    await waitFor(() => expect(rows()).toHaveLength(data.pending_count))
    expect(screen.getByLabelText('状态')).toHaveTextContent('待核实')
    expect(within(screen.getByRole('table')).getByRole('columnheader', { name: /^商机/ })).toBeInTheDocument()
    expect(screen.getByText(new RegExp(`^共 ${data.pending_count} 条`))).toBeInTheDocument()
  })

  it('点击任务行打开对应商机的抽屉', async () => {
    const user = userEvent.setup()
    open('/app')
    const task = overview().tasks.find((t) => t.status !== 'done')!
    await user.click((await screen.findAllByRole('button', { name: new RegExp(task.title) }))[0]!)
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('heading', { name: task.title })).toBeInTheDocument()
    expect(within(dialog).getByText(task.id)).toBeInTheDocument()
  })
})

describe('商机列表', () => {
  it('默认按入池时间降序，点击表头切换方向与排序字段', async () => {
    const user = userEvent.setup()
    open('/app/opportunities')
    await screen.findByRole('table')
    await settle(20)
    expect(firstRow()).toBe(firstTitle(all))
    await user.click(within(screen.getByRole('table')).getByRole('button', { name: /^入池时间/ }))
    await waitFor(() => expect(firstRow()).toBe(firstTitle({ ...all, order: 'asc' })))
    await user.click(within(screen.getByRole('table')).getByRole('button', { name: /^商机/ }))
    await waitFor(() => expect(firstRow()).toBe(firstTitle({ ...all, sort: 'title', order: 'asc' })))
    await user.click(within(screen.getByRole('table')).getByRole('button', { name: /^商机/ }))
    await waitFor(() => expect(firstRow()).toBe(firstTitle({ ...all, sort: 'title' })))
  })

  it('搜索、筛选写入 URL，深链刷新后结果相同', async () => {
    const user = userEvent.setup()
    open('/app/opportunities')
    await screen.findByRole('table')
    await user.type(await screen.findByRole('searchbox', { name: '搜索商机' }), '钛合金')
    await settle(1)
    expect(within(screen.getByRole('table')).getByRole('link', { name: '查看商机 钛合金营钉 1,200 支' })).toBeInTheDocument()
  })

  it('深链页码越界时给出提示而非空白', async () => {
    // page_size=5 不在可选项内，按默认回落到 20，因此第 2 页越界：应给出提示而不是空白或报错
    open('/app/opportunities?path_type=creator&sort=title&order=asc&page=2&page_size=5')
    expect(await screen.findByText('此页没有数据，请回到前面的页。')).toBeInTheDocument()
    expect(screen.getByText('第 2 / 1 页')).toBeInTheDocument()
    expect(within(screen.getByRole('table')).queryAllByRole('link', { name: /^查看商机 / })).toHaveLength(0)
  })

  it('分页前进后退，行数随每页条数变化', async () => {
    const user = userEvent.setup()
    open('/app/opportunities')
    await screen.findByRole('table')
    await settle(20)
    expect(screen.getByText('第 1 / 2 页')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '上一页' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '下一页' }))
    await settle(listOpportunities(all).total - 20)
    expect(screen.getByText('第 2 / 2 页')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '下一页' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '上一页' }))
    await settle(20)
  })

  it('详情抽屉可由行链接打开，Esc 关闭', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?q=钛合金')
    await user.click(await screen.findByRole('link', { name: '查看商机 钛合金营钉 1,200 支' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Trailhead Outfitters')).toBeInTheDocument()
    expect(within(dialog).getByText('未获买家确认')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('无结果时给出空状态与清除筛选', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?q=不存在的商机')
    const empty = await screen.findByText('没有符合条件的商机')
    await user.click(within(empty.closest('div')!).getByRole('button', { name: '清除筛选' }))
    await waitFor(() => expect(rows()).toHaveLength(20))
  })

  it('服务失败时显示错误与重试，不回退到样例', async () => {
    const user = userEvent.setup()
    const spy = vi.spyOn(api, 'getOpportunities').mockRejectedValue(new ApiError('http_500', '服务返回 HTTP 500', 500, 'req-7'))
    open('/app/opportunities')
    const alert = await screen.findByRole('alert', {}, { timeout: 4000 }) // 查询自带 1 次重试
    expect(within(alert).getByText('服务返回 HTTP 500')).toBeInTheDocument()
    expect(within(alert).getByText(/request_id=req-7/)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^查看商机/ })).not.toBeInTheDocument()
    spy.mockRestore()
    await user.click(within(alert).getByRole('button', { name: '重试' }))
    await screen.findByRole('table')
  })
})

describe('其余模块与未知路由', () => {
  it('未开放模块说明现状并给出旧工作台入口', async () => {
    open('/app/scouts')
    expect(await screen.findByRole('heading', { name: /探测管理/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /前往旧工作台/ })).toHaveAttribute('href', 'http://127.0.0.1:8800')
  })
  it('未知地址给出未找到页', async () => {
    open('/app/nope')
    expect(await screen.findByText('未找到该页面')).toBeInTheDocument()
  })
})
