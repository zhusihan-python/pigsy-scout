import { Component, useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, NavLink, Outlet, isRouteErrorResponse, useLocation, useRouteError } from 'react-router'
import {
  Boxes,
  Briefcase,
  ChartColumn,
  ChevronDown,
  ExternalLink,
  FolderKanban,
  LayoutDashboard,
  Menu,
  Radar,
  Settings,
} from 'lucide-react'
import boar from '@/assets/boar.png'
import { TRANSPORT, type DataMode } from '@/api'
import { formatBeijing } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import { apiStatusText, useHealth, useLegacyUrl, useNetworkFailure } from '@/hooks'
import { MetaProvider, useMeta } from '@/meta-context'
import { useDataMode, useSwitchDataMode, withMode } from '@/data-mode'
import { adminBadgeName, adminModeLabel } from '@/api'
import { ERROR_PAGE_TITLE, hasRouteDrawer, normalizePathname, resolvePageTitle } from '@/route-meta'

interface NavItem {
  to: string
  label: string
  icon: typeof Menu
  /** 尚未迁移到正式页面的模块 */
  wip?: boolean
}
interface NavGroup {
  label: string
  items: NavItem[]
}

// 七项入口分三组：核心流转、资产交付、洞察配置；链接带上当前数据模式
export const NAV: NavGroup[] = [
  {
    label: '核心流转',
    items: [
      { to: '/', label: '工作概览', icon: LayoutDashboard },
      { to: '/opportunities', label: '商机中心', icon: Briefcase },
      { to: '/scouts', label: '探测管理', icon: Radar },
    ],
  },
  {
    label: '资产交付',
    items: [
      { to: '/projects', label: '项目管理', icon: FolderKanban },
      { to: '/resources', label: '资源中心', icon: Boxes },
    ],
  },
  {
    label: '洞察配置',
    items: [
      { to: '/analytics', label: '数据分析', icon: ChartColumn },
      { to: '/settings', label: '系统设置', icon: Settings },
    ],
  },
]

export const WIP_PAGES: Record<string, { title: string; note: string }> = {}

function isPlainPrimaryClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.metaKey && !event.altKey && !event.ctrlKey && !event.shiftKey
}

function isFormInputControl(element: HTMLElement): boolean {
  if (element.isContentEditable) return true
  const tag = element.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
}

function isMobileNavSheet(element: Element): boolean {
  return element instanceof HTMLElement && element.dataset.navSheet === 'true'
}

function hasOpenContentDialog(): boolean {
  for (const dialog of document.querySelectorAll<HTMLElement>('[role="dialog"], [role="alertdialog"]')) {
    if (isMobileNavSheet(dialog)) continue
    if (!dialog.hasAttribute('hidden') && !dialog.hasAttribute('data-closed')) return true
  }
  return false
}

/** 抽屉打开或表单输入已持有焦点时，主内容聚焦逻辑不抢焦点 */
function shouldPreserveFocus(main: HTMLElement): boolean {
  if (hasOpenContentDialog()) return true
  const active = document.activeElement
  if (!(active instanceof HTMLElement)) return false
  const activeDialog = active.closest('[role="dialog"], [role="alertdialog"]')
  if (activeDialog && !isMobileNavSheet(activeDialog)) return true
  if (main.contains(active) && isFormInputControl(active)) return true
  return false
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const mode = useDataMode()
  return (
    <nav aria-label="主导航" className="flex flex-col gap-3">
      {NAV.map((group) => (
        <Collapsible key={group.label} defaultOpen>
          <CollapsibleTrigger className="group flex w-full items-center gap-1 rounded px-2 py-1 text-[11px] tracking-wider text-[#8fa097] hover:text-white focus-visible:outline-white">
            {group.label}
            <ChevronDown className="size-3 transition-transform group-aria-expanded:rotate-180" aria-hidden />
          </CollapsibleTrigger>
          <CollapsibleContent>
            <ul className="mt-0.5 flex flex-col gap-0.5">
              {group.items.map((item) => (
                <li key={item.to}>
                  <NavLink
                    to={{ pathname: item.to, search: withMode(mode) || undefined }}
                    end={item.to === '/'}
                    onClick={(event) => {
                      if (isPlainPrimaryClick(event)) onNavigate?.()
                    }}
                    className={({ isActive }) =>
                      `flex items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm text-[#c9d4cd] hover:bg-[#2d3d36] hover:text-white focus-visible:outline-white ${
                        isActive ? 'bg-[#33473f] text-white' : ''
                      }`
                    }
                  >
                    <item.icon className="size-4" aria-hidden />
                    {item.label}
                    {item.wip && <span className="ml-auto text-[11px] text-[#8fa097]">未开放</span>}
                  </NavLink>
                </li>
              ))}
            </ul>
          </CollapsibleContent>
        </Collapsible>
      ))}
    </nav>
  )
}

function LegacyLink() {
  const { url, error } = useLegacyUrl()
  const health = useHealth()
  if (url) {
    return (
      <a
        href={url}
        target="_blank"
        rel="noopener noreferrer"
        className="inline-flex items-center gap-1 text-xs text-[#9fb0a7] underline-offset-2 hover:text-white hover:underline focus-visible:outline-white"
      >
        旧工作台 <ExternalLink className="size-3" aria-hidden />
        <span className="sr-only">（在新标签页打开）</span>
      </a>
    )
  }
  return (
    <span className="text-xs text-[#9fb0a7]">
      旧工作台：
      {error ? (
        <>
          无法获取地址
          <Button variant="ghost" size="xs" className="text-white" onClick={() => void health.refetch()}>
            重试
          </Button>
        </>
      ) : (
        '正在获取地址…'
      )}
    </span>
  )
}

const panelClass = 'flex w-52 shrink-0 flex-col bg-[#22302a] text-[#c9d4cd]'

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const health = useHealth()
  const failed = useNetworkFailure()
  const mode = useDataMode()
  return (
    <>
      <div className="flex items-center gap-2 px-3.5 pt-3.5 pb-3 text-[15px] font-semibold text-white">
        <img src={boar} alt="" className="size-8 rounded-lg bg-[#f3f5f1] p-0.5 ring-1 ring-white/35" />
        Pigsy Scout
      </div>
      <div className="px-2 pb-2">
        <NavList onNavigate={onNavigate} />
      </div>
      <div className="mt-auto flex flex-col gap-1.5 border-t border-[#35453e] px-3.5 py-3 text-xs text-[#9fb0a7]">
        {TRANSPORT === 'live' ? (
          <span>
            API {apiStatusText(health.data, failed || health.isError)}
          </span>
        ) : (
          <span>未连接服务 · {mode === 'real' ? '真实数据未配置' : '示例数据'}</span>
        )}
        <LegacyLink />
      </div>
    </>
  )
}

export function AppShell() {
  const [menuOpen, setMenuOpen] = useState(false)
  const [navFocusSeq, setNavFocusSeq] = useState(0)
  const location = useLocation()
  const normalizedPath = normalizePathname(location.pathname)

  const mainRef = useRef<HTMLElement>(null)
  const menuTriggerRef = useRef<HTMLButtonElement>(null)
  const prevPathRef = useRef(normalizedPath)
  const prevNavFocusSeqRef = useRef(0)
  const locationKeyRef = useRef(location.key)
  const menuOpenedKeyRef = useRef(location.key)
  const suppressMenuReturnRef = useRef(false)
  const mode = useDataMode()
  const client = useQueryClient()
  useEffect(() => setMenuOpen(false), [location])

  // 路由键写入 ref 早于 Base UI 关闭菜单时的回焦微任务，finalFocus 据此识别「因前进后退而关闭」
  useLayoutEffect(() => {
    locationKeyRef.current = location.key
  }, [location.key])

  // 按实际路由设置静态浏览器标题，支持前进后退与未知页，不拼接业务输入
  useEffect(() => {
    document.title = resolvePageTitle(location.pathname)
  }, [location.pathname])

  // 主页面切换或主动点击主导航项后，将焦点移入主内容区，后续 Tab 直接从主内容继续；
  // 首次加载与同页查询参数变更（筛选、分页、模式、抽屉开合）不触发，抽屉或表单输入已获焦时不抢焦点
  useEffect(() => {
    const pathChanged = prevPathRef.current !== normalizedPath
    const navTriggered = prevNavFocusSeqRef.current !== navFocusSeq
    prevPathRef.current = normalizedPath
    prevNavFocusSeqRef.current = navFocusSeq
    if (!pathChanged && !navTriggered) return
    // 目标页带抽屉深链时交给抽屉获焦
    if (hasRouteDrawer(normalizedPath, location.search)) return

    let cancelled = false
    const main = mainRef.current
    if (main && !shouldPreserveFocus(main)) {
      main.focus({ preventScroll: true })
      // 防止刚卸载的抽屉在清理微任务中把焦点拉回旧页壳层元素
      queueMicrotask(() => {
        if (cancelled) return
        const currentMain = mainRef.current
        if (!currentMain || shouldPreserveFocus(currentMain)) return
        if (!currentMain.contains(document.activeElement)) {
          currentMain.focus({ preventScroll: true })
        }
      })
    }
    return () => {
      cancelled = true
    }
  }, [normalizedPath, location.search, navFocusSeq])

  // 切换数据模式后丢掉另一模式的详情缓存，切回来不会直接弹出旧模式的详情
  useEffect(() => {
    client.removeQueries({ queryKey: ['opportunity-detail'], predicate: (query) => query.queryKey[1] !== mode })
  }, [client, mode])

  const openMenu = () => {
    suppressMenuReturnRef.current = false
    menuOpenedKeyRef.current = location.key
    setMenuOpen(true)
  }

  const handleMenuOpenChange = (open: boolean) => {
    if (open) {
      suppressMenuReturnRef.current = false
      menuOpenedKeyRef.current = location.key
    }
    setMenuOpen(open)
  }

  const handleSidebarNavigate = () => {
    setNavFocusSeq((seq) => seq + 1)
  }

  const handleMobileNavigate = () => {
    suppressMenuReturnRef.current = true
    setMenuOpen(false)
    setNavFocusSeq((seq) => seq + 1)
  }

  // 保留原生 #main 锚点导航，同时显式聚焦主内容，保证回车与重复点击均可直接从主内容继续 Tab
  const handleSkipToMain = () => {
    mainRef.current?.focus()
  }

  // 来源上下文包住整个外壳：页头的来源标识与页面同属一个提供者，切换模式时一起重建
  return (
    <MetaProvider key={mode}>
    <div className="min-h-screen md:pl-52">
      <a
        href="#main"
        onClick={handleSkipToMain}
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[60] focus:rounded-md focus:bg-white focus:px-3 focus:py-1.5 focus:text-sm focus:shadow"
      >
        跳到主要内容
      </a>
      <aside className={`${panelClass} fixed inset-y-0 left-0 z-20 hidden md:flex`}>
        <SidebarContent onNavigate={handleSidebarNavigate} />
      </aside>

      <Sheet open={menuOpen} onOpenChange={handleMenuOpenChange}>
        <SheetContent
          side="left"
          data-nav-sheet="true"
          className={`${panelClass} gap-0 p-0 md:hidden`}
          showCloseButton={false}
          finalFocus={() => {
            // 因导航或历史前进后退关闭菜单，或焦点已落到菜单外元素时，不夺回焦点到打开菜单按钮
            if (suppressMenuReturnRef.current || locationKeyRef.current !== menuOpenedKeyRef.current) {
              return false
            }
            const active = document.activeElement
            if (active && active !== document.body && !active.closest('[data-nav-sheet="true"]')) {
              return false
            }
            return menuTriggerRef.current ?? true
          }}
        >
          <SheetTitle className="sr-only">主导航</SheetTitle>
          <SidebarContent onNavigate={handleMobileNavigate} />
          <button
            type="button"
            onClick={() => setMenuOpen(false)}
            className="absolute top-3 right-3 rounded-md p-1.5 text-white hover:bg-[#2d3d36] focus-visible:outline-white"
            aria-label="关闭导航"
          >
            <Menu className="size-4" aria-hidden />
          </button>
        </SheetContent>
      </Sheet>

      <header className="sticky top-0 z-10 flex items-center gap-2.5 border-b border-border bg-page px-3 py-2.5 md:px-6">
        <Button ref={menuTriggerRef} variant="outline" size="icon-sm" className="md:hidden" aria-label="打开导航" onClick={openMenu}>
          <Menu aria-hidden />
        </Button>
        <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1">
          <ModeSwitch />
          <ModeBadge />
        </div>
      </header>
      <main
        id="main"
        ref={mainRef}
        tabIndex={-1}
        className="mx-auto w-full max-w-[1320px] px-3 pt-5 pb-12 outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-pine md:px-6"
      >
        <Outlet />
      </main>
    </div>
    </MetaProvider>
  )
}

/** 数据模式切换：演示为缺省，真实写入地址 ?mode=real，刷新与深链都能还原 */
export function ModeSwitch() {
  const mode = useDataMode()
  const switchMode = useSwitchDataMode()
  const meta = useMeta()
  // 管理实例（回放工作台 / 独立管理库）不再把数据模式按钮写作「真实数据」，避免误导
  const realLabel = adminModeLabel(meta.origin) ?? '真实数据'
  const option = (value: DataMode, label: string) => (
    <button
      type="button"
      aria-pressed={mode === value}
      onClick={() => switchMode(value)}
      className={`h-7 rounded-full border px-3 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine ${
        mode === value ? 'border-pine bg-pine text-white' : 'border-border bg-white text-ink-2 hover:border-pine hover:text-pine'
      }`}
    >
      {label}
    </button>
  )
  return (
    <div role="group" aria-label="数据模式" className="flex items-center gap-1.5">
      {option('demo', '演示数据')}
      {option('real', realLabel)}
    </div>
  )
}

/**
 * 数据来源标识：演示沿用琥珀虚线，真实用绿实线，两者文字与样式都不同。
 * live 以服务回显的 mode 为准；mock 传输的真实模式标为未配置。
 */
export function ModeBadge() {
  const meta = useMeta()
  const mode = useDataMode()
  const real = mode === 'real'
  // 管理实例按 capability.replay_only 分流：回放工作台用琥珀虚线（隔离测试，不是真实运营），
  // 独立管理工作台用绿实线；两者都不再使用「真实数据」字样，避免把回放库标成真实运营。
  const adminName = real ? adminBadgeName(meta.origin) : null
  const adminReplay = adminName === '回放工作台 · 隔离测试'
  const cls = adminReplay
    ? 'border-dashed border-amber bg-amber-soft text-amber font-medium'
    : real && !adminReplay
      ? 'border-pine bg-pine-soft text-pine'
      : 'border-dashed border-amber bg-white text-amber'
  let text: string
  // 读取状态：失败、本页不读取（如所需能力缺失）与读取中分开，不把没发出的请求写成读取中
  const state = meta.failed ? '读取失败' : meta.idle ? '本页未读取' : '读取中'
  if (TRANSPORT === 'mock') text = real ? '真实数据 · 未配置' : '示例数据 · 模拟'
  else if (adminName) {
    text = meta.meta
      ? `${adminName} · API mode=${meta.meta.mode} · 截至 ${formatBeijing(meta.meta.as_of)} 北京时间`
      : `${adminName} · API ${state}`
  } else {
    const name = real ? '真实数据' : '演示数据 · 模拟'
    text = meta.meta
      ? `${name}${meta.origin ? ` · ${meta.origin}` : ''} · API mode=${meta.meta.mode} · 截至 ${formatBeijing(meta.meta.as_of)} 北京时间`
      : `${name} · API ${state}`
  }
  return (
    <span data-mode={mode} className={`rounded-full border px-2 py-0.5 text-right text-xs sm:whitespace-nowrap ${cls}`}>
      {/* 手机端允许换行，不截断：来源标识与截至时间必须完整可见 */}
      {text}
    </span>
  )
}

export function NotFoundPage() {
  return (
    <div className="rounded-lg border border-border bg-white p-4">
      <h1 className="text-lg font-semibold">未找到该页面</h1>
      <p className="mt-1 text-sm text-ink-2">地址不存在或尚未开放。</p>
      <BackHome />
    </div>
  )
}

function BackHome() {
  const mode = useDataMode()
  return (
    <Button variant="outline" size="sm" className="mt-3" nativeButton={false} render={<Link to={{ pathname: '/', search: withMode(mode) || undefined }} />}>
      回到工作概览
    </Button>
  )
}

export function RouteErrorPage() {
  const error = useRouteError()
  const message = isRouteErrorResponse(error) ? `HTTP ${error.status}` : error instanceof Error ? error.message : '未知错误'
  useEffect(() => {
    document.title = ERROR_PAGE_TITLE
  }, [])
  return (
    <div className="rounded-lg border border-border bg-white p-4">
      <h1 className="text-lg font-semibold">页面出错</h1>
      <p className="mt-1 text-sm text-ink-2">{message}</p>
      <BackHome />
    </div>
  )
}

/** 渲染期异常的兜底，避免整页空白 */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }
  static getDerivedStateFromError(error: Error) {
    return { error }
  }
  render(): ReactNode {
    if (this.state.error) {
      console.error(this.state.error)
      return <RouteErrorPage />
    }
    return this.props.children
  }
}
