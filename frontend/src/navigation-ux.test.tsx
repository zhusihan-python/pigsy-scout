import { useEffect } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, RouterProvider, createMemoryRouter, useLocation, useNavigate, type NavigateFunction } from 'react-router'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from './App'
import { RouteErrorPage } from './components/app-shell'
import { type AdminApi, type Capability, type SupplierCenterApi } from './api'
import { overview } from './api/mock'
import { unconfiguredApi } from './api/unconfigured'
import {
  APP_TITLE,
  ERROR_PAGE_TITLE,
  NOT_FOUND_PAGE_TITLE,
  hasRouteDrawer,
  normalizePathname,
  resolvePageTitle,
} from './route-meta'

interface ProbeState {
  nav: NavigateFunction | null
  location: { pathname: string; search: string; hash: string }
}

const probe: ProbeState = {
  nav: null,
  location: { pathname: '/', search: '', hash: '' },
}

function RouterProbe({ onSync }: { onSync: (nextNav: NavigateFunction, nextLoc: ProbeState['location']) => void }) {
  const navigate = useNavigate()
  const loc = useLocation()
  useEffect(() => {
    onSync(navigate, { pathname: loc.pathname, search: loc.search, hash: loc.hash })
  }, [onSync, navigate, loc.pathname, loc.search, loc.hash])
  return null
}

function syncProbe(nextNav: NavigateFunction, nextLoc: ProbeState['location']) {
  probe.nav = nextNav
  probe.location = nextLoc
}

function open(url: string | string[], initialIndex?: number) {
  const entries = Array.isArray(url) ? url : [url]
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={entries} initialIndex={initialIndex}>
        <RouterProbe onSync={syncProbe} />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const flushMicrotasks = () => act(async () => { await Promise.resolve(); await Promise.resolve() })
const real = unconfiguredApi as { manage?: AdminApi; suppliers?: SupplierCenterApi }

beforeEach(() => {
  document.title = APP_TITLE
  window.location.hash = ''
  probe.nav = null
  probe.location = { pathname: '/', search: '', hash: '' }
})

afterEach(() => {
  delete real.manage
  delete real.suppliers
})

describe('路由浏览器标题（静态可区分、支持前进后退、不拼接业务输入）', () => {
  const cases: Array<[string, string]> = [
    ['/app', `工作概览 · ${APP_TITLE}`],
    ['/app/opportunities?q=钛合金&selected=op-secret-1&mode=real', `商机中心 · ${APP_TITLE}`],
    ['/app/scouts', `探测管理 · ${APP_TITLE}`],
    ['/app/scouts/new?mode=real', `新建探测 · ${APP_TITLE}`],
    ['/app/scouts/scout-secret-42?mode=real', `探测详情 · ${APP_TITLE}`],
    ['/app/scouts/scout-secret-42/edit?mode=real', `编辑探测 · ${APP_TITLE}`],
    ['/app/projects', `项目管理 · ${APP_TITLE}`],
    ['/app/projects/prj-secret-99?mode=real', `项目详情 · ${APP_TITLE}`],
    ['/app/resources', `资源中心 · ${APP_TITLE}`],
    ['/app/resources/new?mode=real', `新建供应商档案 · ${APP_TITLE}`],
    ['/app/resources/sup-secret-7/edit?mode=real', `编辑供应商档案 · ${APP_TITLE}`],
    ['/app/analytics', `数据分析 · ${APP_TITLE}`],
    ['/app/settings', `系统设置 · ${APP_TITLE}`],
    ['/app/settings/sources/new?mode=real', `新建数据源配置 · ${APP_TITLE}`],
    ['/app/settings/sources/src-secret-8/edit?mode=real', `编辑数据源配置 · ${APP_TITLE}`],
    ['/app/unknown-secret-page?q=injected', NOT_FOUND_PAGE_TITLE],
  ]

  it('七个入口、全部详情/新建/编辑页与未知页均有可区分标题且不拼接业务输入', () => {
    const seen = new Set<string>()
    for (const [url, expected] of cases) {
      const { unmount } = open(url)
      expect(document.title).toBe(expected)
      expect(document.title).not.toMatch(/secret|钛合金|injected|op-|scout-|prj-|sup-|src-/)
      seen.add(document.title)
      unmount()
    }
    expect(seen.size).toBe(cases.length)
  })

  it('路径规范化、抽屉深链判定与特殊字符路径参数安全解析', () => {
    expect(normalizePathname('/scouts/')).toBe('/scouts')
    expect(normalizePathname('/')).toBe('/')
    // 单段 URL 编码参数命中详情路由但不拼入标题；含未编码斜杠的多段路径回落未知页
    expect(resolvePageTitle('/scouts/%3Cscript%3Ealert(1)%3C%2Fscript%3E')).toBe(`探测详情 · ${APP_TITLE}`)
    expect(resolvePageTitle('/scouts/%3Cscript%3Ealert(1)%3C/script%3E')).toBe(NOT_FOUND_PAGE_TITLE)
    expect(resolvePageTitle('/scouts/s1/extra')).toBe(NOT_FOUND_PAGE_TITLE)
    expect(resolvePageTitle('/resources/sup-1')).toBe(NOT_FOUND_PAGE_TITLE)
    expect(resolvePageTitle('/settings/sources/src-1')).toBe(NOT_FOUND_PAGE_TITLE)
    expect(ERROR_PAGE_TITLE).toBe(`页面出错 · ${APP_TITLE}`)

    expect(hasRouteDrawer('/opportunities', '?selected=op-1')).toBe(true)
    expect(hasRouteDrawer('/opportunities', '?q=foo')).toBe(false)
    expect(hasRouteDrawer('/resources', '?mode=real&selected=sup-1')).toBe(true)
    expect(hasRouteDrawer('/settings', '?mode=real&source=src-1')).toBe(true)
    expect(hasRouteDrawer('/settings', '?source=src-1')).toBe(false)
    expect(hasRouteDrawer('/scouts', '?selected=x')).toBe(false)
  })

  it('支持前进、后退及未知页的标题同步', async () => {
    const user = userEvent.setup()
    open('/app')
    await screen.findByRole('heading', { name: '工作概览', level: 1 })
    expect(document.title).toBe(`工作概览 · ${APP_TITLE}`)

    await user.click(screen.getByRole('link', { name: '商机中心' }))
    await screen.findByRole('heading', { name: '商机中心', level: 1 })
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.('/scouts/scout-secret-1') })
    expect(document.title).toBe(`探测详情 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.('/not-a-route') })
    expect(screen.getByText('未找到该页面')).toBeInTheDocument()
    expect(document.title).toBe(NOT_FOUND_PAGE_TITLE)

    await act(async () => { probe.nav?.(-1) })
    expect(document.title).toBe(`探测详情 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.(-1) })
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.(-1) })
    expect(document.title).toBe(`工作概览 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.(1) })
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.(2) })
    expect(document.title).toBe(NOT_FOUND_PAGE_TITLE)
  })

  it('路由错误兜底页设置静态错误标题，不拼接异常文本', async () => {
    const router = createMemoryRouter(
      [
        {
          path: '/boom',
          loader: () => {
            throw new Error('sensitive-backend-detail')
          },
          element: <div />,
          HydrateFallback: () => null,
          errorElement: <RouteErrorPage />,
        },
      ],
      { initialEntries: ['/boom'] },
    )
    render(<RouterProvider router={router} />)
    expect(await screen.findByRole('heading', { name: '页面出错', level: 1 })).toBeInTheDocument()
    expect(document.title).toBe(ERROR_PAGE_TITLE)
    expect(document.title).not.toContain('sensitive-backend-detail')
  })
})

describe('跳过导航与键盘跨模块导航', () => {
  it('首次 Tab 到达跳过导航，激活后焦点进入主内容且不污染地址，下一次 Tab 直接落在主内容内', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?status=pending')
    await screen.findByRole('heading', { name: '商机中心', level: 1 })
    const main = screen.getByRole('main')
    expect(document.activeElement).toBe(document.body)

    await user.tab()
    const skip = screen.getByRole('link', { name: '跳到主要内容' })
    expect(document.activeElement).toBe(skip)

    await user.keyboard('{Enter}')
    expect(document.activeElement).toBe(main)
    expect(window.location.hash).toBe('#main')
    expect(probe.location.pathname).toBe('/opportunities')
    expect(probe.location.search).toBe('?status=pending')

    await user.tab()
    expect(main.contains(document.activeElement)).toBe(true)
    expect(document.activeElement).not.toBe(main)
  })

  it('键盘切换主模块后焦点移入主内容并可直接 Tab 继续，支持后退与保留 mode=real', async () => {
    const user = userEvent.setup()
    open('/app')
    await screen.findByRole('heading', { name: '工作概览', level: 1 })

    const oppLink = screen.getByRole('link', { name: '商机中心' })
    oppLink.focus()
    expect(document.activeElement).toBe(oppLink)

    // 带修饰键点击（新标签打开语义）不劫持当前页焦点（阻止 jsdom 默认整页跳转告警）
    const stopNativeNav = (e: Event) => e.preventDefault()
    oppLink.addEventListener('click', stopNativeNav)
    fireEvent.click(oppLink, { ctrlKey: true })
    oppLink.removeEventListener('click', stopNativeNav)
    await flushMicrotasks()
    expect(document.activeElement).toBe(oppLink)
    expect(probe.location.pathname).toBe('/')

    await user.keyboard('{Enter}')
    await screen.findByRole('heading', { name: '商机中心', level: 1 })
    await flushMicrotasks()

    const main = screen.getByRole('main')
    expect(probe.location.pathname).toBe('/opportunities')
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)
    expect(document.activeElement).toBe(main)

    await user.tab()
    expect(main.contains(document.activeElement)).toBe(true)
    expect(document.activeElement).not.toBe(main)

    // 再切到探测管理，随后历史后退回商机中心，焦点同样落入主内容
    const scoutsLink = screen.getByRole('link', { name: '探测管理' })
    scoutsLink.focus()
    await user.keyboard('{Enter}')
    await screen.findByRole('heading', { name: '探测管理', level: 1 })
    await flushMicrotasks()
    expect(document.activeElement).toBe(screen.getByRole('main'))
    expect(document.title).toBe(`探测管理 · ${APP_TITLE}`)

    await act(async () => { probe.nav?.(-1) })
    await flushMicrotasks()
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)
    expect(document.activeElement).toBe(screen.getByRole('main'))

    // 切到真实模式后经键盘跨模块导航，仍保留 ?mode=real 且焦点移入主内容
    await user.click(screen.getByRole('button', { name: '真实数据' }))
    expect(probe.location.search).toBe('?mode=real')
    const analyticsLink = screen.getByRole('link', { name: '数据分析' })
    analyticsLink.focus()
    await user.keyboard('{Enter}')
    await flushMicrotasks()
    expect(probe.location.pathname).toBe('/analytics')
    expect(probe.location.search).toBe('?mode=real')
    expect(document.title).toBe(`数据分析 · ${APP_TITLE}`)
    expect(document.activeElement).toBe(screen.getByRole('main'))
  })
})

describe('焦点保护：筛选、抽屉、表单输入与移动菜单', () => {
  it('筛选输入与切换数据模式不被主内容抢焦点', async () => {
    const user = userEvent.setup()
    open('/app/opportunities')
    const search = await screen.findByRole('searchbox', { name: '搜索商机' })

    await user.click(search)
    await user.type(search, '钛合金')
    await waitFor(() => expect(probe.location.search).toContain('q='))
    await flushMicrotasks()

    expect(document.activeElement).toBe(search)
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)

    const realBtn = screen.getByRole('button', { name: '真实数据' })
    await user.click(realBtn)
    await flushMicrotasks()
    expect(probe.location.search).toContain('mode=real')
    expect(document.activeElement).not.toBe(screen.getByRole('main'))
  })

  it('跨路由打开详情抽屉时主内容不抢焦点，同页开合抽屉保留既有焦点回退', async () => {
    const user = userEvent.setup()
    open('/app')
    const task = overview().tasks.find((t) => t.status !== 'done')!

    // 从概览任务跨路由直达商机详情抽屉：主内容不抢焦点，焦点落入抽屉
    await user.click((await screen.findAllByRole('button', { name: new RegExp(task.title) }))[0]!)
    const dialog = await screen.findByRole('dialog')
    expect(document.title).toBe(`商机中心 · ${APP_TITLE}`)
    expect(document.activeElement).not.toBe(screen.getByRole('main'))
    await waitFor(() => {
      expect(dialog.contains(document.activeElement) || document.activeElement === dialog).toBe(true)
    })

    // 关闭抽屉后再同页按行打开并用 Esc 关闭，焦点回到原行链接
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    const table = await screen.findByRole('table')
    const rowLink = within(table).getAllByRole('link', { name: /^查看商机 / })[0]!
    rowLink.focus()
    await user.keyboard('{Enter}')
    await screen.findByRole('dialog')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(document.activeElement).toBe(rowLink)
  })

  it('新建表单页面输入期间不抢焦点，标题不拼接表单内容', async () => {
    const capability: Capability = {
      write_enabled: true,
      reason_code: null,
      reason: null,
      csrf_token: 'tk-nav-ux',
      replay_only: true,
      frozen_report: true,
      scheduler: { automatic: false, interval_seconds: 30, state: 'running', last_tick_at: null, last_error: null },
      scouts: 0,
    }
    real.manage = { capability: async () => capability } as unknown as AdminApi
    real.suppliers = {
      list: async () => ({ meta: { mode: 'admin', as_of: '2026-12-07T00:00:00Z' }, data: { items: [], total: 0, page: 1, page_size: 20 } }),
    } as unknown as SupplierCenterApi

    const user = userEvent.setup()
    open('/app/resources/new?mode=real')
    const nameInput = await screen.findByLabelText(/供应商名称/)
    expect(document.title).toBe(`新建供应商档案 · ${APP_TITLE}`)

    await user.click(nameInput)
    await user.type(nameInput, '合成测试精密厂')
    await flushMicrotasks()
    expect(document.activeElement).toBe(nameInput)
    expect(document.title).toBe(`新建供应商档案 · ${APP_TITLE}`)

    const notesInput = screen.getByLabelText(/备注/)
    await user.click(notesInput)
    await user.type(notesInput, '支持小批量打样')
    await flushMicrotasks()
    expect(document.activeElement).toBe(notesInput)
  })

  it('离开已打开的详情抽屉跳往无抽屉页面时，焦点落入目标页主内容不被卸载抽屉夺回', async () => {
    const user = userEvent.setup()
    open('/app/opportunities?q=钛合金')
    const link = await screen.findByRole('link', { name: '查看商机 钛合金营钉 1,200 支' })
    await user.click(link)
    await screen.findByRole('dialog')

    await act(async () => { probe.nav?.('/scouts') })
    await screen.findByRole('heading', { name: '探测管理', level: 1 })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await flushMicrotasks()
    expect(document.title).toBe(`探测管理 · ${APP_TITLE}`)
    expect(document.activeElement).toBe(screen.getByRole('main'))
  })

  it('移动菜单导航切换页面后关闭菜单，不向打开按钮夺回焦点，后续 Tab 从主内容继续', async () => {
    const user = userEvent.setup()
    open('/app')
    await screen.findByRole('heading', { name: '工作概览', level: 1 })

    const openBtn = screen.getByRole('button', { name: '打开导航' })
    await user.click(openBtn)
    const menuDialog = await screen.findByRole('dialog', { name: '主导航' })

    const oppLink = within(menuDialog).getByRole('link', { name: '商机中心' })
    await user.click(oppLink)
    await screen.findByRole('heading', { name: '商机中心', level: 1 })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '主导航' })).not.toBeInTheDocument())
    await flushMicrotasks()

    const main = screen.getByRole('main')
    expect(document.activeElement).toBe(main)
    expect(document.activeElement).not.toBe(openBtn)

    await user.tab()
    expect(main.contains(document.activeElement)).toBe(true)
    expect(document.activeElement).not.toBe(main)
  })

  it('移动菜单点击当前页导航项或遇历史后退关闭时均不夺回焦点；仅 Esc 关闭时正常回到打开按钮', async () => {
    const user = userEvent.setup()
    open('/app')
    await screen.findByRole('heading', { name: '工作概览', level: 1 })
    const openBtn = screen.getByRole('button', { name: '打开导航' })

    // 1. 仅按 Esc 取消移动菜单（含无前置焦点的点击打开）：焦点回到打开导航按钮，不落回 body
    fireEvent.click(openBtn)
    await screen.findByRole('dialog', { name: '主导航' })
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '主导航' })).not.toBeInTheDocument())
    await flushMicrotasks()
    expect(document.activeElement).toBe(openBtn)

    // 2. 点击同路径导航项（当前已在工作概览）：菜单关闭且焦点进入主内容，不被打开按钮夺回
    await user.click(openBtn)
    const sameMenu = await screen.findByRole('dialog', { name: '主导航' })
    await user.click(within(sameMenu).getByRole('link', { name: '工作概览' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '主导航' })).not.toBeInTheDocument())
    await flushMicrotasks()
    expect(document.activeElement).toBe(screen.getByRole('main'))

    // 3. 先去商机中心，再打开移动菜单期间触发浏览器后退：菜单关闭且焦点落在目标页主内容，不被打开按钮夺回
    await act(async () => { probe.nav?.('/opportunities') })
    await screen.findByRole('heading', { name: '商机中心', level: 1 })
    await user.click(openBtn)
    await screen.findByRole('dialog', { name: '主导航' })
    await act(async () => { probe.nav?.(-1) })
    await screen.findByRole('heading', { name: '工作概览', level: 1 })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '主导航' })).not.toBeInTheDocument())
    await flushMicrotasks()
    expect(document.activeElement).toBe(screen.getByRole('main'))
    expect(document.activeElement).not.toBe(openBtn)
  })
})
