import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { listOpportunities, mockApi, overview } from './api/mock'
import { unconfiguredApi } from './api/unconfigured'
import { wireRealPage } from './test/real-fixtures'
import {
  ApiError,
  BOARD_GROUPS,
  MAX_LOADED_PAGES,
  READ_ONLY_NOTE,
  continueInList,
  formatLoaded,
  parseLoaded,
  safeThumbnailSrc,
  type AdminApi,
  type AdminScoutDetail,
  type AdminScoutItem,
  type Capability,
  type Envelope,
  type Meta,
  type OpportunityCenterApi,
  type OpportunityQuery,
  type Status,
} from './api'

// M5 商机中心交互测试：全部为浏览器内样例（api/mock.ts）与本文件内的合成桩，
// 不含真实、演示服务或回放数据。按探测定位的接缝由测试注入，生产的示例构建没有该客户端。

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const at = () => decodeURIComponent(screen.getByTestId('location').textContent ?? '')
  return { ...utils, at, search: () => new URLSearchParams(at().split('?')[1] ?? '') }
}

const BASE = { page_size: 10, sort: 'created_at', order: 'desc' } as const
const expectedPage = (status: Status, page = 1, patch: Partial<OpportunityQuery> = {}) => listOpportunities({ ...BASE, status, page, ...patch })
const DEMO_LABEL: Record<Status, string> = { pending: '待核实', passed: '验证中', verified: '已确认', rejected: '已淘汰' }
const column = (status: Status, label: string = DEMO_LABEL[status]) => screen.getByRole('region', { name: label })
// 空列没有卡片：用 query 形式，长度由各用例自己断言
const cards = (root: HTMLElement) => within(root).queryAllByRole('link', { name: /^查看商机 / })
const cardNames = (root: HTMLElement) => cards(root).map((link) => link.getAttribute('aria-label'))
const names = (items: { title: string }[]) => items.map((item) => `查看商机 ${item.title}`)
/** 列头的总数；首屏未返回时为省略号 */
const totalOf = (region: HTMLElement) => region.querySelector('[data-column-total]')?.textContent ?? null
/** 某个状态在默认排序下的全部条目（每页条数取契约上限，避开分页） */
const allOf = (status: Status, patch: Partial<OpportunityQuery> = {}) => listOpportunities({ page: 1, page_size: 100, sort: 'created_at', order: 'desc', status, ...patch })
const pressed = (name: string) => screen.getByRole('button', { name, pressed: true })

/** 对样例接口打桩但保留原实现，便于按状态注入失败或改写条目 */
function spyOnList() {
  const original = mockApi.getOpportunities.bind(mockApi)
  return { original, spy: vi.spyOn(mockApi, 'getOpportunities') }
}

/** 示例构建与未配置客户端的只读属性在测试里按可写对象注入；生产代码不经过这里 */
type MutableApi = { manage?: AdminApi; opportunityCenter?: OpportunityCenterApi }
const mock = mockApi as unknown as MutableApi
const real = unconfiguredApi as unknown as MutableApi

beforeEach(() => {
  localStorage.clear()
})
afterEach(() => {
  delete mock.opportunityCenter
  delete real.opportunityCenter
  delete real.manage
  vi.restoreAllMocks()
})

describe('视图切换与地址共享', () => {
  it('切到看板与切回列表都保留筛选、排序、每页条数与页码；看板不重复发不带状态的列表查询', async () => {
    const user = userEvent.setup()
    const { spy } = spyOnList()
    const page2 = listOpportunities({ path_type: 'procurement', sort: 'title', order: 'asc', page: 2, page_size: 10 })
    const { search } = open('/app/opportunities?path_type=procurement&sort=title&order=asc&page=2&page_size=10')
    const table = await screen.findByRole('table')
    await waitFor(() => expect(cardNames(table)).toEqual(names(page2.items)))
    expect(screen.getByText('第 2 / 2 页')).toBeInTheDocument()
    expect(pressed('列表')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '看板' }))
    await screen.findByRole('region', { name: '待核实' })
    expect(search().get('view')).toBe('board')
    expect(search().get('path_type')).toBe('procurement')
    expect(search().get('sort')).toBe('title')
    expect(search().get('order')).toBe('asc')
    expect(search().get('page')).toBe('2')
    expect(search().get('page_size')).toBe('10')
    expect(pressed('看板')).toBeInTheDocument()
    // 只有进入页面时的那一次列表查询不带状态；看板的每次查询都落在某个分组上
    expect(spy.mock.calls.map(([query]) => query.status)).toEqual([undefined, 'pending', 'passed', 'verified', 'rejected'])

    await user.click(screen.getByRole('button', { name: '列表' }))
    await screen.findByRole('table')
    expect(search().has('view')).toBe(false)
    expect(search().get('path_type')).toBe('procurement')
    expect(search().get('sort')).toBe('title')
    expect(search().get('order')).toBe('asc')
    expect(screen.getByText('第 2 / 2 页')).toBeInTheDocument()
  })

  it('真实模式下切换视图保持 mode=real，passed 写作筛选通过，卡片带批次与来源', async () => {
    const user = userEvent.setup()
    const meta: Meta = { mode: 'real', as_of: '2026-12-07T02:00:00Z' }
    vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(async (query) => {
      const page = wireRealPage()
      const items = page.items.filter((item) => !query.status || item.status === query.status)
      return { data: { ...page, items, total: items.length, page: query.page, page_size: query.page_size }, meta }
    })
    const { at } = open('/app/opportunities?mode=real')
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: '看板' }))
    const passed = await screen.findByRole('region', { name: '筛选通过' })
    expect(within(passed).getByText('暂无')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '验证中' })).not.toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: '待核实' })).getByText(/synth-1-aaaaaaaaaaaa · 合成批次甲 · synthetic-connector/)).toBeInTheDocument()
    expect(at()).toContain('mode=real')
    expect(at()).toContain('view=board')
  })
})

describe('看板分组、总数与加载更多和列表一致', () => {
  it.each([
    ['无筛选', ''],
    ['叠加筛选', '&path_type=procurement&q=RFQ'],
  ])('四组总数与首屏卡片顺序等于同筛选下列表对应状态的查询（%s）', async (_name, extra) => {
    const { spy } = spyOnList()
    const patch = { path_type: extra ? ('procurement' as const) : undefined, q: extra ? 'RFQ' : undefined }
    open(`/app/opportunities?view=board&page_size=10${extra}`)
    await screen.findByRole('region', { name: '已淘汰' })
    // 分组先出骨架再出数据：等每一组的总数与首屏卡片都到位再比对
    await waitFor(() => {
      for (const status of BOARD_GROUPS) {
        const expected = expectedPage(status, 1, patch)
        const region = column(status)
        expect(totalOf(region)).toBe(String(expected.total))
        expect(cardNames(region)).toEqual(names(expected.items))
      }
    })
    // 每组各自一次查询，带上同一份筛选与每页条数
    for (const status of BOARD_GROUPS) {
      expect(spy).toHaveBeenCalledWith(expect.objectContaining({ status, page: 1, page_size: 10, ...patch }), expect.anything())
    }
  })

  it('真实模式看板的批次选项在重新请求期间保持挂载，改筛选后仍可选', async () => {
    const user = userEvent.setup()
    const meta: Meta = { mode: 'real', as_of: '2026-12-07T02:00:00Z' }
    vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(async (query) => {
      const page = wireRealPage()
      const items = page.items.filter((item) => (!query.status || item.status === query.status) && (!query.active_only || item.status !== 'rejected'))
      return { data: { ...page, items, total: items.length, page: query.page, page_size: query.page_size }, meta }
    })
    const { search } = open('/app/opportunities?mode=real&view=board&batch_id=synth-1')
    const picker = await screen.findByLabelText('批次', {}, { timeout: 3000 })
    expect(picker).toHaveTextContent('合成批次甲')
    await user.click(screen.getByRole('checkbox', { name: '仅活跃' }))
    await waitFor(() => expect(search().get('active_only')).toBe('true'))
    expect(search().get('batch_id')).toBe('synth-1')
    // 同一个选择器节点仍在文档里，选中的批次也没丢：没有因为看板重新请求而被卸载再挂载
    expect(document.contains(picker)).toBe(true)
    expect(screen.getByLabelText('批次')).toBe(picker)
    expect(picker).toHaveTextContent('合成批次甲')
    expect(screen.getAllByRole('region').map((region) => region.getAttribute('data-status'))).toEqual(['pending', 'passed', 'verified'])
  })

  it('状态筛选只留对应一组；仅活跃不列已淘汰', async () => {
    cleanupRender('/app/opportunities?view=board&status=passed')
    await screen.findByRole('region', { name: '验证中' })
    expect(screen.getAllByRole('region')).toHaveLength(1)

    cleanupRender('/app/opportunities?view=board&active_only=true')
    await screen.findByRole('region', { name: '已确认' })
    expect(screen.getAllByRole('region').map((region) => region.getAttribute('data-status'))).toEqual(['pending', 'passed', 'verified'])
    expect(screen.queryByRole('region', { name: '已淘汰' })).not.toBeInTheDocument()
  })

  it('加载更多追加该组下一页并写回地址，加载完按钮消失，其他组不受影响', async () => {
    const user = userEvent.setup()
    const { spy } = spyOnList()
    const { search } = open('/app/opportunities?view=board&page_size=10')
    const passed = await screen.findByRole('region', { name: '验证中' })
    await waitFor(() => expect(cards(passed)).toHaveLength(10))
    const all = allOf('passed')
    expect(all.total).toBeGreaterThan(10)
    expect(within(passed).getByText('已显示 10 / 共 13 条')).toBeInTheDocument()
    expect(within(column('pending')).queryByRole('button', { name: '待核实加载更多' })).not.toBeInTheDocument()

    await user.click(within(passed).getByRole('button', { name: '验证中加载更多' }))
    await waitFor(() => expect(cardNames(passed)).toEqual(names(all.items)))
    expect(search().get('loaded')).toBe('passed-2')
    expect(within(passed).getByText('已显示 13 / 共 13 条')).toBeInTheDocument()
    expect(within(passed).queryByRole('button', { name: '验证中加载更多' })).not.toBeInTheDocument()
    expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'passed', page: 2, page_size: 10 }), expect.anything())
    expect(cards(column('pending'))).toHaveLength(expectedPage('pending').total)
    // 列表切回后仍是第 1 页：看板的加载不改动列表页码
    await user.click(screen.getByRole('button', { name: '列表' }))
    await waitFor(() => expect(screen.getByText('第 1 / 3 页')).toBeInTheDocument())
    expect(search().get('loaded')).toBe('passed-2')
  })

  it('刷新直达：地址还原已加载的页、排序与打开的详情', async () => {
    const user = userEvent.setup()
    const all = allOf('passed', { sort: 'title', order: 'asc' })
    const { at } = open(`/app/opportunities?view=board&page_size=10&loaded=passed-2&status=passed&sort=title&order=asc&selected=${all.items[0]!.id}`)
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('heading', { name: all.items[0]!.title })).toBeInTheDocument()
    expect(at()).toContain(`selected=${all.items[0]!.id}`)

    // 抽屉打开时页面其余部分对读屏隐藏；关闭后再核对看板（抽屉里的「验证 / 证据 / 时间线」也是带标题的 section）
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(cardNames(column('passed'))).toEqual(names(all.items)))
    expect(all.items.length).toBeGreaterThan(10)
    expect(within(document.querySelector('[data-view="board"]')!).getAllByRole('region')).toHaveLength(1)
    expect(at()).toContain('loaded=passed-2')
  })

  it('改筛选、排序或每页条数后收回每组多加载的页', async () => {
    const user = userEvent.setup()
    const { search } = open('/app/opportunities?page_size=10&loaded=passed-2&page=2')
    const table = await screen.findByRole('table')
    const second = listOpportunities({ page: 2, page_size: 10, sort: 'created_at', order: 'desc' })
    await waitFor(() => expect(cardNames(table)).toEqual(names(second.items)))
    expect(search().get('loaded')).toBe('passed-2')

    await user.click(within(table).getByRole('button', { name: /^入池时间/ }))
    await waitFor(() => expect(search().has('loaded')).toBe(false))
    expect(search().get('order')).toBe('asc')
    expect(search().has('page')).toBe(false)
  })

  it('打开详情不收回看板已加载的页', async () => {
    const user = userEvent.setup()
    const { search } = open('/app/opportunities?view=board&page_size=10&loaded=passed-2')
    const passed = await screen.findByRole('region', { name: '验证中' })
    await waitFor(() => expect(cards(passed)).toHaveLength(13))
    await user.click(cards(passed)[0]!)
    await screen.findByRole('dialog')
    expect(search().get('loaded')).toBe('passed-2')
    expect(search().get('selected')).not.toBeNull()
  })
})

describe('看板各列状态', () => {
  it('某一组失败只在该列显示错误与重试，其他列照常', async () => {
    const user = userEvent.setup()
    const { original, spy } = spyOnList()
    let failing = true
    spy.mockImplementation(async (query, signal) => {
      if (query.status === 'rejected' && failing) throw new ApiError('http_500', '服务返回 HTTP 500', 500, 'req-9')
      return original(query, signal)
    })
    open('/app/opportunities?view=board&page_size=10')
    const rejected = await screen.findByRole('region', { name: '已淘汰' })
    const alert = await within(rejected).findByRole('alert', {}, { timeout: 4000 }) // 查询自带 1 次重试
    expect(within(alert).getByText('服务返回 HTTP 500')).toBeInTheDocument()
    expect(within(alert).getByText(/request_id=req-9/)).toBeInTheDocument()
    expect(within(rejected).queryAllByRole('link', { name: /^查看商机/ })).toHaveLength(0)
    // 首屏失败时总数位是省略号，不是 0
    expect(totalOf(rejected)).toBe('…')
    await waitFor(() => expect(cards(column('pending'))).toHaveLength(expectedPage('pending').total))

    failing = false
    await user.click(within(alert).getByRole('button', { name: '重试' }))
    await waitFor(() => expect(cardNames(rejected)).toEqual(names(expectedPage('rejected').items)))
  })

  it('筛选无结果时显示空状态与清除筛选，清除后各列恢复', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?view=board&q=不存在的商机')
    const empty = await screen.findByText('没有符合条件的商机')
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
    await user.click(within(empty.closest('div')!).getByRole('button', { name: '清除筛选' }))
    await screen.findByRole('region', { name: '已淘汰' })
    expect(screen.getAllByRole('region')).toHaveLength(4)
  })

  it('没有任何商机时提示尚未入池，不显示空列', async () => {
    const { spy } = spyOnList()
    spy.mockImplementation(async (query) => ({ data: { items: [], total: 0, page: query.page, page_size: query.page_size }, meta: { mode: 'demo', as_of: '2026-12-07T00:00:00Z' } }))
    open('/app/opportunities?view=board')
    expect(await screen.findByText('这一批还没有商机入池。')).toBeInTheDocument()
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
  })
})

describe('键盘', () => {
  it('仅用键盘完成视图切换、加载更多、打开与关闭详情，关闭后焦点回到卡片', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?view=board&page_size=10&status=passed')
    const passed = await screen.findByRole('region', { name: '验证中' })
    await waitFor(() => expect(cards(passed)).toHaveLength(10))

    const more = within(passed).getByRole('button', { name: '验证中加载更多' })
    more.focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(cards(passed)).toHaveLength(13))

    const card = cards(passed)[0]!
    card.focus()
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(READ_ONLY_NOTE)).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.activeElement).toBe(card)

    screen.getByRole('button', { name: '列表' }).focus()
    await user.keyboard(' ')
    const table = await screen.findByRole('table')
    expect(within(table).getAllByRole('link', { name: /^查看商机 / })).toHaveLength(10)
  })
})

describe('列表密度与缩略图', () => {
  it('没有本地记忆或无法识别的值时默认紧凑；切换后记住选择', async () => {
    const user = userEvent.setup()
    open('/app/opportunities')
    const table = await screen.findByRole('table')
    expect(table).toHaveAttribute('data-density', 'compact')
    expect(screen.getByRole('button', { name: '紧凑表格' })).toHaveAttribute('aria-pressed', 'true')

    await user.click(screen.getByRole('button', { name: '紧凑表格' }))
    expect(table).toHaveAttribute('data-density', 'standard')
    expect(screen.getByRole('button', { name: '标准表格' })).toHaveAttribute('aria-pressed', 'false')
    expect(localStorage.getItem('pigsy.tableDensity')).toBe('standard')
  })

  it('已记住标准时保持标准', async () => {
    localStorage.setItem('pigsy.tableDensity', 'standard')
    open('/app/opportunities')
    expect(await screen.findByRole('table')).toHaveAttribute('data-density', 'standard')
  })

  it('安全口径：只接受同站 /api/ 路径与内嵌位图，其余一律不显示', () => {
    const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=='
    expect(safeThumbnailSrc('/api/v1/opportunities/synth-1/thumbnail')).toBe('/api/v1/opportunities/synth-1/thumbnail')
    expect(safeThumbnailSrc('/api/thumbs/a-b_c.1~2!$&*+,;=:@%25x.png')).toBe('/api/thumbs/a-b_c.1~2!$&*+,;=:@%25x.png')
    for (const mime of ['png', 'jpeg', 'webp', 'avif', 'gif']) expect(safeThumbnailSrc(`data:image/${mime};base64,AAAA`)).not.toBeNull()
    expect(safeThumbnailSrc(png)).toBe(png)

    const rejected = [
      'https://img.example.com/a.jpg', // 远程地址：会产生对外请求
      'http://127.0.0.1:8802/a.png',
      '//img.example.com/a.jpg', // 协议相对
      '/api\\evil.example/a.png', // 反斜杠会被浏览器当作斜杠，变成跨站
      '/api/../secrets/a.png', // 路径跳跃
      '/api//a.png',
      '/api/a.png?size=1',
      '/api/a.png#x',
      '/api/a b.png',
      '/api/',
      '/assets/a.png', // 不在 /api/ 之下
      'api/a.png',
      'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=', // SVG 可含脚本
      'data:image/png,',
      'javascript:alert(1)',
      '',
      `/api/${'a'.repeat(100_000)}/x.png`,
      42,
      null,
      undefined,
      { src: '/api/a.png' },
    ]
    for (const value of rejected) expect(safeThumbnailSrc(value)).toBeNull()
  })

  it('列表与看板只渲染安全缩略图，远程地址不渲染', async () => {
    const { original, spy } = spyOnList()
    const thumbs = ['/api/v1/opportunities/a/thumbnail', 'data:image/png;base64,iVBORw0KGgo=', 'https://img.example.com/a.jpg', '//img.example.com/a.jpg', 'data:image/svg+xml;base64,PHN2Zz4=', '/api\\evil.example/a.png']
    spy.mockImplementation(async (query, signal) => {
      const result = await original(query, signal)
      // 缩略图是契约之外的多余字段；断言回原页类型，运行时校验本就保留多余字段
      const data = { ...result.data, items: result.data.items.map((item, i) => ({ ...item, thumbnail: thumbs[i] })) } as typeof result.data
      return { ...result, data }
    })
    const { container } = open('/app/opportunities?view=list&page_size=10')
    const table = await screen.findByRole('table')
    await waitFor(() => expect(cards(table)).toHaveLength(10))
    // jsdom 不加载样式，手机卡片列表同时在 DOM 里；这里只数桌面表格内的图片
    const imgs = () => Array.from(table.querySelectorAll('img')).map((img) => img.getAttribute('src'))
    expect(imgs()).toEqual(['/api/v1/opportunities/a/thumbnail', 'data:image/png;base64,iVBORw0KGgo='])
    expect(Array.from(container.querySelectorAll('main img[src^="http"], main img[src^="//"], main img[src^="data:image/svg"]'))).toHaveLength(0)
    // 尺寸由类名固定：preflight 的 height:auto 会覆盖 width/height 属性，大图会把行撑开；列表用 32px
    expect(table.querySelectorAll('img.size-8')).toHaveLength(2)

    cleanupRender('/app/opportunities?view=board&page_size=10&status=passed')
    const passed = await screen.findByRole('region', { name: '验证中' })
    await waitFor(() => expect(cards(passed)).toHaveLength(10))
    const boardImgs = Array.from(passed.querySelectorAll('img'))
    expect(boardImgs.map((img) => img.getAttribute('src'))).toEqual(['/api/v1/opportunities/a/thumbnail', 'data:image/png;base64,iVBORw0KGgo='])
    expect(boardImgs.every((img) => img.classList.contains('size-10'))).toBe(true)
  })

  it('缩略图加载失败后收起，不留破图', async () => {
    const { original, spy } = spyOnList()
    spy.mockImplementation(async (query, signal) => {
      const result = await original(query, signal)
      const data = { ...result.data, items: result.data.items.map((item, i) => (i === 0 ? { ...item, thumbnail: '/api/v1/opportunities/a/thumbnail' } : item)) } as typeof result.data
      return { ...result, data }
    })
    open('/app/opportunities?page_size=10')
    const table = await screen.findByRole('table')
    await waitFor(() => expect(cards(table)).toHaveLength(10))
    const img = table.querySelector('img')
    expect(img).not.toBeNull()
    fireEvent.error(img!)
    await waitFor(() => expect(table.querySelector('img')).toBeNull())
    expect(cards(table)).toHaveLength(10)
  })
})

describe('详情与概览', () => {
  it('详情抽屉标明只读', async () => {
    open('/app/opportunities?q=钛合金营钉&selected=L-2602')
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(READ_ONLY_NOTE)).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /推进|记录反馈|拖动/ })).not.toBeInTheDocument()
  })

  it('概览下钻带筛选到达后切到看板，筛选保持且只剩对应分组', async () => {
    const user = userEvent.setup()
    const data = overview()
    open('/app')
    await user.click(await screen.findByRole('link', { name: /^待核实.*打开商机列表/ }))
    await screen.findByRole('table')
    await user.click(screen.getByRole('button', { name: '看板' }))
    const pending = await screen.findByRole('region', { name: '待核实' })
    expect(screen.getAllByRole('region')).toHaveLength(1)
    expect(totalOf(pending)).toBe(String(data.pending_count))
  })
})

// ===== 探测管理到商机的入口与按探测定位 =====
const adminMeta = { mode: 'admin' as const, as_of: '2026-12-07T06:00:00Z' }
const env = <T,>(data: T): Envelope<T> => ({ data, meta: adminMeta })
const capabilityOk: Capability = {
  write_enabled: true, reason_code: null, reason: null, csrf_token: 'tk-1', replay_only: true, frozen_report: true,
  scheduler: { automatic: true, interval_seconds: 30, state: 'running', last_tick_at: '2026-12-07T05:59:30Z', last_error: null },
  scouts: 2,
}
const scoutA: AdminScoutItem = {
  scout_id: 'sc-a', name: '合成采购探测', path_type: 'procurement', scout_status: 'enabled', version: { version_id: 'v1', version_num: 1, version_tag: '' },
  config_enabled: true, schedule_enabled: false, schedule_state: null, running: false, next_run_at: null,
  last_run: null, last_run_status: 'unknown', discovered_count: 2,
}
const scoutB: AdminScoutItem = { ...scoutA, scout_id: 'sc-b', name: '合成博主探测', path_type: 'creator', scout_status: 'draft', config_enabled: false, discovered_count: 0 }
const detailOf = (id: string): AdminScoutDetail => ({
  ...(id === 'sc-b' ? scoutB : scoutA),
  versions: [{ version_id: 'v1', version_num: 1, version_tag: '', change_note: '初始创建', created_at: '2026-12-01T03:00:00Z', run_count: 0, config: {} }],
  active_version_id: 'v1',
  schedule: null,
})
const unused = async (): Promise<never> => {
  throw new Error('本用例不应调用该管理接口')
}
/** 合成管理桩：只提供列表与详情读取，其余写接口与运行历史按空实现或直接报错 */
const manageStub = (): AdminApi => ({
  capability: vi.fn(async () => capabilityOk),
  list: vi.fn(async () => env({ total: 2, enabled: 1, schedule_enabled: 0, items: [scoutA, scoutB] })),
  detail: vi.fn(async (id: string) => env(detailOf(id))),
  create: unused,
  edit: unused,
  setStatus: unused,
  saveSchedule: unused,
  pauseSchedule: unused,
  resumeSchedule: unused,
  runs: vi.fn(async () => env({ total_recent: 0, items: [] })),
  scheduleRuns: vi.fn(async () => env({ items: [] })),
  runDetail: unused,
  runItems: unused,
  runNow: unused,
  retryRun: unused,
})
/** 合成的“支持按探测定位”接缝：服务端参数名与回显字段都是本用例与桩之间的约定 */
const center: OpportunityCenterApi = {
  list: unused,
  detail: unused,
  submitAction: unused,
  demo: unused,
  scoutQuery: (scoutId) => ({ scout_id: scoutId }),
  scoutScopeOf: (page) => page.scout_id,
  scoutNameOf: (page) => page.scout_name,
}
const realMeta: Meta = { mode: 'real', as_of: '2026-12-07T02:00:00Z' }
/** 合成的按探测过滤服务（管理列表）：sc-b 只返回夹具第二条，其余返回全部；echo=false 时不回显探测范围 */
function scoutList(echo: boolean) {
  const list = vi.fn(async (query: OpportunityQuery) => {
    const page = wireRealPage()
    const items = page.items.filter((item) => (!query.status || item.status === query.status) && (query.scout_id !== 'sc-b' || item.id.endsWith('bbbbbbbbbbbb')))
    return {
      data: { ...page, items, total: items.length, page: query.page, page_size: query.page_size, scout_id: echo ? (query.scout_id ?? null) : null, scout_name: null, groups: null },
      meta: { mode: 'admin', as_of: realMeta.as_of },
    }
  })
  const scoped: OpportunityCenterApi = { ...center, list: list as unknown as OpportunityCenterApi['list'] }
  return { list, scoped }
}

/** 同一用例内切换页面：先卸载上一棵树 */
function cleanupRender(url: string) {
  cleanup()
  return open(url)
}

describe('探测管理到商机的入口', () => {
  it('接口不支持按探测定位时不显示入口', async () => {
    real.manage = manageStub()
    open('/app/scouts?mode=real')
    await screen.findAllByText('合成采购探测')
    expect(screen.queryByRole('link', { name: '查看该探测的商机' })).not.toBeInTheDocument()
  })

  it('接口支持时管理列表与详情页都给出带探测范围的入口', async () => {
    real.manage = manageStub()
    real.opportunityCenter = center
    cleanupRender('/app/scouts?mode=real')
    await screen.findAllByText('合成采购探测')
    // 桌面表格与手机卡片各一份，顺序为先表格后卡片
    // 数据模式由 withMode 追加在末尾，与页内其他链接一致
    expect(screen.getAllByRole('link', { name: '查看该探测的商机' }).map((link) => link.getAttribute('href'))).toEqual([
      '/app/opportunities?scout=sc-a&mode=real',
      '/app/opportunities?scout=sc-b&mode=real',
      '/app/opportunities?scout=sc-a&mode=real',
      '/app/opportunities?scout=sc-b&mode=real',
    ])

    cleanupRender('/app/scouts/sc-a?mode=real')
    await screen.findByRole('heading', { name: /合成采购探测/ })
    expect(screen.getByRole('link', { name: '查看该探测的商机' })).toHaveAttribute('href', '/app/opportunities?scout=sc-a&mode=real')
  })
})

describe('按探测定位商机', () => {
  it('接口不支持时地址带 scout 给出说明，不读取列表，页头不显示为读取中', async () => {
    const { spy } = spyOnList()
    open('/app/opportunities?scout=sc-a')
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(/当前服务不支持按探测筛选商机/)).toBeInTheDocument()
    expect(screen.getByText('探测：sc-a')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
    expect(spy).not.toHaveBeenCalled()
  })

  it('接口支持时请求带探测参数，服务端回显同一范围后才展示，并显示范围提示', async () => {
    const user = userEvent.setup()
    const { list, scoped } = scoutList(true)
    const m3 = vi.spyOn(unconfiguredApi, 'getOpportunities')
    real.manage = manageStub()
    real.opportunityCenter = scoped
    const { search } = open('/app/opportunities?mode=real&scout=sc-b')
    const table = await screen.findByRole('table')
    expect(cardNames(table)).toEqual(['查看商机 合成线索二'])
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ scout_id: 'sc-b' }), expect.anything())
    // 按探测定位只走管理列表，不再向会忽略该参数的只读列表发请求
    expect(m3).not.toHaveBeenCalled()
    expect(screen.getByText('探测：sc-b')).toBeInTheDocument()
    expect(screen.getByText('共 1 条 · 截至', { exact: false })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '清除探测筛选' }))
    await waitFor(() => expect(cardNames(table)).toEqual(['查看商机 合成线索一', '查看商机 合成线索二']))
    expect(search().has('scout')).toBe(false)
    expect(list.mock.lastCall?.[0]).not.toHaveProperty('scout_id')
  })

  it('看板同样带探测参数，每个分组都要回显范围', async () => {
    const { list, scoped } = scoutList(true)
    const m3 = vi.spyOn(unconfiguredApi, 'getOpportunities')
    real.manage = manageStub()
    real.opportunityCenter = scoped
    open('/app/opportunities?mode=real&view=board&scout=sc-b')
    const verified = await screen.findByRole('region', { name: '已确认' })
    await waitFor(() => expect(cardNames(verified)).toEqual(['查看商机 合成线索二']))
    expect(await within(screen.getByRole('region', { name: '待核实' })).findByText('暂无')).toBeInTheDocument()
    expect(list.mock.calls.every(([query]) => query.scout_id === 'sc-b')).toBe(true)
    expect(m3).not.toHaveBeenCalled()
  })

  it('服务没有回显探测范围时不展示结果，避免把全部商机显示成该探测的', async () => {
    const { list, scoped } = scoutList(false)
    const m3 = vi.spyOn(unconfiguredApi, 'getOpportunities')
    real.manage = manageStub()
    real.opportunityCenter = scoped
    open('/app/opportunities?mode=real&scout=sc-a')
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText(/服务没有确认按探测 sc-a 过滤/)).toBeInTheDocument()
    // 没有回显范围时同样不退回只读列表：它无法按探测过滤
    expect(m3).not.toHaveBeenCalled()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^查看商机/ })).not.toBeInTheDocument()
    expect(list).toHaveBeenCalled()
  })

  it('切到演示数据时清掉探测范围', async () => {
    const user = userEvent.setup()
    const { at } = open('/app/opportunities?mode=real&scout=sc-a')
    await screen.findByRole('alert')
    await user.click(screen.getByRole('button', { name: '演示数据' }))
    await screen.findByRole('table')
    expect(at()).toBe('/opportunities')
  })
})

describe('已加载页数的地址编码', () => {
  it('超过上限的页数按上限截断而不是丢弃；不足 2 页、未知分组与非法值不记录', () => {
    // 回归：第 50 页后再点一次加载更多会写入 51，旧解析把它丢弃，整列退回第 1 页
    expect(parseLoaded('pending-51')).toEqual({ pending: MAX_LOADED_PAGES })
    expect(parseLoaded(`passed-99.verified-${'9'.repeat(400)}`)).toEqual({ passed: MAX_LOADED_PAGES, verified: MAX_LOADED_PAGES })
    expect(parseLoaded('rejected-2')).toEqual({ rejected: 2 })
    expect(parseLoaded('rejected-1.unknown-5.pending-x.pending-.5--pending-3')).toEqual({})
    expect(parseLoaded(null)).toEqual({})
    expect(formatLoaded({ pending: 2, passed: 51, verified: 1 })).toBe('pending-2.passed-50')
  })

  it('地址写入超出上限的页数时，该组只发出上限页数的请求；到达上限后不再提供加载更多', async () => {
    const original = mockApi.getOpportunities.bind(mockApi)
    const spy = vi.spyOn(mockApi, 'getOpportunities').mockImplementation(async (query, signal) => {
      const page = await original(query, signal)
      // 待核实的总页数远超上限，其余分组保持样例
      return query.status === 'pending' ? { ...page, data: { ...page.data, total: 100_000 } } : page
    })
    const callsFor = (status: Status) => spy.mock.calls.filter(([query]) => query.status === status).length
    open('/app/opportunities?view=board&page_size=10&loaded=pending-999')
    const pending = await screen.findByRole('region', { name: '待核实' })
    await waitFor(() => expect(totalOf(pending)).toBe('100000'))
    // 每个分组的并发请求数以为上限，地址里的 999 不会被照单全收
    expect(callsFor('pending')).toBe(MAX_LOADED_PAGES)
    expect(spy.mock.calls.every(([query]) => query.status !== undefined)).toBe(true)
    expect(within(pending).queryByRole('button', { name: '待核实加载更多' })).not.toBeInTheDocument()
    // 到达上限后改为给出到列表接着看的入口，不再只有筛选提示
    expect(within(pending).getByText(new RegExp(`^已加载前 ${MAX_LOADED_PAGES} 页，用筛选或搜索缩小范围，或`))).toBeInTheDocument()
    expect(within(pending).getByRole('link', { name: '在列表继续' })).toBeInTheDocument()
    // 其他分组未到上限，加载更多照常
    expect(within(screen.getByRole('region', { name: '验证中' })).getByRole('button', { name: '验证中加载更多' })).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: '验证中' })).queryByRole('link', { name: '在列表继续' })).not.toBeInTheDocument()
  })

  it('「在列表继续」保留该组状态与其余条件，从上限的下一页接着看', () => {
    const prev = new URLSearchParams('view=board&q=RFQ&path_type=procurement&active_only=true&batch_id=b1&sort=title&order=asc&page_size=10&loaded=passed-50.pending-2&scout=sc-1&mode=real')
    const next = continueInList(prev, 'passed')
    expect(next.get('view')).toBeNull()
    expect(next.get('status')).toBe('passed')
    expect(next.get('page')).toBe(String(MAX_LOADED_PAGES + 1))
    // 搜索、业务类型、仅活跃、批次、排序、每页条数、已加载页、探测范围与数据模式逐项保留
    expect(Object.fromEntries(next)).toMatchObject({
      q: 'RFQ', path_type: 'procurement', active_only: 'true', batch_id: 'b1', sort: 'title', order: 'asc',
      page_size: '10', loaded: 'passed-50.pending-2', scout: 'sc-1', mode: 'real',
    })
    // 不改传入的地址；已有的状态筛选被该组覆盖
    expect(prev.get('page')).toBeNull()
    expect(continueInList(new URLSearchParams('status=verified&page=3'), 'passed').get('status')).toBe('passed')
  })

  it('点「在列表继续」切到列表：地址带该组状态、原条件与第 51 页，列表按与看板该组相同的条件读取', async () => {
    const user = userEvent.setup()
    const original = mockApi.getOpportunities.bind(mockApi)
    const spy = vi.spyOn(mockApi, 'getOpportunities').mockImplementation(async (query, signal) => {
      const page = await original(query, signal)
      return query.status === 'pending' ? { ...page, data: { ...page.data, total: 100_000 } } : page
    })
    const { search } = open('/app/opportunities?view=board&page_size=10&loaded=pending-50&q=RFQ&path_type=procurement&sort=title&order=asc')
    const pending = await screen.findByRole('region', { name: '待核实' })
    await waitFor(() => expect(totalOf(pending)).toBe('100000'))

    await user.click(within(pending).getByRole('link', { name: '在列表继续' }))
    await screen.findByText(`第 ${MAX_LOADED_PAGES + 1} / 10000 页`)
    expect(search().has('view')).toBe(false)
    expect(Object.fromEntries(search())).toEqual({
      page_size: '10', loaded: 'pending-50', q: 'RFQ', path_type: 'procurement', sort: 'title', order: 'asc', status: 'pending', page: String(MAX_LOADED_PAGES + 1),
    })
    // 列表这一页与看板该组的查询同条件：同一数据范围、排序与每页条数，页码接着已加载的最后一页
    const continued = spy.mock.calls.map(([query]) => query).filter((query) => query.status === 'pending' && query.page === MAX_LOADED_PAGES + 1)
    expect(continued).toHaveLength(1)
    expect(continued[0]).toMatchObject({ status: 'pending', page: MAX_LOADED_PAGES + 1, page_size: 10, q: 'RFQ', path_type: 'procurement', sort: 'title', order: 'asc' })
    expect(screen.getByRole('combobox', { name: '状态' })).toHaveTextContent('待核实')
  })
})

describe('演示模式打开管理工作台商机的深链', () => {
  // 归并前的旧深链是管理工作台的真实商机；演示数据里没有它，演示客户端也没有可读的详情
  const REAL_REF = 'wbop-ed00393d6494cd17d0ea'
  afterEach(() => vi.unstubAllGlobals())

  it('地址里是真实商机时明确提示不可用：不查详情、不发管理端请求、也不停在读取中', async () => {
    const fetchSpy = vi.fn()
    vi.stubGlobal('fetch', fetchSpy)
    const detailRead = vi.spyOn(mockApi, 'getOpportunityDetail')
    const adminDetail = vi.fn()
    mock.opportunityCenter = { detail: adminDetail } as unknown as OpportunityCenterApi
    const { at } = open(`/app/opportunities?mode=demo&selected=${REAL_REF}`)
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('真实商机在演示模式下不可用')).toBeInTheDocument()
    expect(within(dialog).queryByText('正在读取详情…')).not.toBeInTheDocument()
    expect(within(dialog).queryByText('无法加载该商机')).not.toBeInTheDocument()
    expect(detailRead).not.toHaveBeenCalled()
    expect(adminDetail).not.toHaveBeenCalled()
    expect(fetchSpy.mock.calls.filter(([url]) => String(url).includes('/api/v1/admin/'))).toEqual([])
    expect(at()).toContain(`selected=${REAL_REF}`) // 地址不改写
  })

  it('演示数据自己的商机照常打开', async () => {
    const first = listOpportunities({ ...BASE, page: 1 }).items[0]!
    open(`/app/opportunities?mode=demo&selected=${first.id}`)
    const dialog = await screen.findByRole('dialog')
    expect((await within(dialog).findAllByText(first.id)).length).toBeGreaterThan(0)
    expect(within(dialog).queryByText('真实商机在演示模式下不可用')).not.toBeInTheDocument()
  })
})
