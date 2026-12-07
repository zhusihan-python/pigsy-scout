import { Component, useEffect, useState, type ReactNode } from 'react'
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
import { api } from '@/api'
import { formatBeijing } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import { useHealth, useLegacyUrl } from '@/hooks'
import { useMeta } from '@/meta-context'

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

// 七项入口分三组：核心流转、资产交付、洞察配置
export const NAV: NavGroup[] = [
  {
    label: '核心流转',
    items: [
      { to: '/', label: '工作概览', icon: LayoutDashboard },
      { to: '/opportunities', label: '商机中心', icon: Briefcase },
      { to: '/scouts', label: '探测管理', icon: Radar, wip: true },
    ],
  },
  {
    label: '资产交付',
    items: [
      { to: '/projects', label: '项目管理', icon: FolderKanban, wip: true },
      { to: '/resources', label: '资源中心', icon: Boxes, wip: true },
    ],
  },
  {
    label: '洞察配置',
    items: [
      { to: '/analytics', label: '数据分析', icon: ChartColumn, wip: true },
      { to: '/settings', label: '系统设置', icon: Settings, wip: true },
    ],
  },
]

export const WIP_PAGES: Record<string, { title: string; note: string }> = {
  '/scouts': { title: '探测管理', note: 'Scout 配置、运行记录与命中预览仍在旧工作台维护，本页只读接入在后续里程碑完成。' },
  '/projects': { title: '项目管理', note: '询价、确认需求、制作 Demo 等任务的登记仍在旧工作台进行；今日优先处理见工作概览。' },
  '/resources': { title: '资源中心', note: '供应商信息与联系、报价记录仍在旧工作台维护；来源健康见工作概览。' },
  '/analytics': { title: '数据分析', note: '两个核心指标在取得成熟批次后于 M3 接入，届时提供口径与复算。' },
  '/settings': { title: '系统设置', note: '筛选规则、字段授权等配置仍在旧工作台维护，本页暂不提供修改。' },
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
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
                    to={item.to}
                    end={item.to === '/'}
                    onClick={onNavigate}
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

function SidebarContent({ onClose }: { onClose?: () => void }) {
  const health = useHealth()
  return (
    <>
      <div className="flex items-center gap-2 px-3.5 pt-3.5 pb-3 text-[15px] font-semibold text-white">
        <img src={boar} alt="" className="size-8 rounded-lg bg-[#f3f5f1] p-0.5 ring-1 ring-white/35" />
        Pigsy Scout
      </div>
      <div className="px-2 pb-2">
        <NavList onNavigate={onClose} />
      </div>
      <div className="mt-auto flex flex-col gap-1.5 border-t border-[#35453e] px-3.5 py-3 text-xs text-[#9fb0a7]">
        {api.mode === 'live' ? (
          <span>
            API {health.data ? `${health.data.status} · ${health.data.version}` : health.isError ? '健康检查失败' : '检查中…'}
          </span>
        ) : (
          <span>未连接服务 · 示例数据</span>
        )}
        <LegacyLink />
      </div>
    </>
  )
}

export function AppShell() {
  const [menuOpen, setMenuOpen] = useState(false)
  const location = useLocation()
  useEffect(() => setMenuOpen(false), [location])

  return (
    <div className="min-h-screen md:pl-52">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[60] focus:rounded-md focus:bg-white focus:px-3 focus:py-1.5 focus:text-sm focus:shadow"
      >
        跳到主要内容
      </a>
      <aside className={`${panelClass} fixed inset-y-0 left-0 z-20 hidden md:flex`}>
        <SidebarContent />
      </aside>

      <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
        <SheetContent side="left" className={`${panelClass} gap-0 p-0 md:hidden`} showCloseButton={false}>
          <SheetTitle className="sr-only">主导航</SheetTitle>
          <SidebarContent onClose={() => setMenuOpen(false)} />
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
        <Button variant="outline" size="icon-sm" className="md:hidden" aria-label="打开导航" onClick={() => setMenuOpen(true)}>
          <Menu aria-hidden />
        </Button>
        <ModeBadge />
      </header>
      <main id="main" className="mx-auto w-full max-w-[1320px] px-3 pt-5 pb-12 md:px-6">
        <Outlet />
      </main>
    </div>
  )
}

/** 数据来源标识：mock 常显「示例数据 · 模拟」；live 以「模拟数据 · API」开头并显示截至时间 */
export function ModeBadge() {
  const meta = useMeta()
  return (
    <span className="ml-auto rounded-full border border-dashed border-amber bg-white px-2 py-0.5 text-right text-xs text-amber sm:whitespace-nowrap">
      {/* 手机端允许换行，不截断：模拟标识与截至时间必须完整可见 */}
      {api.mode === 'mock' ? '示例数据 · 模拟' : meta ? `模拟数据 · API mode=${meta.mode} · 截至 ${formatBeijing(meta.as_of)} 北京时间` : '模拟数据 · API 读取中'}
    </span>
  )
}

export function NotFoundPage() {
  return (
    <div className="rounded-lg border border-border bg-white p-4">
      <h1 className="text-lg font-semibold">未找到该页面</h1>
      <p className="mt-1 text-sm text-ink-2">地址不存在或尚未开放。</p>
      <Button variant="outline" size="sm" className="mt-3" nativeButton={false} render={<Link to="/" />}>
        回到工作概览
      </Button>
    </div>
  )
}

export function RouteErrorPage() {
  const error = useRouteError()
  const message = isRouteErrorResponse(error) ? `HTTP ${error.status}` : error instanceof Error ? error.message : '未知错误'
  return (
    <div className="rounded-lg border border-border bg-white p-4">
      <h1 className="text-lg font-semibold">页面出错</h1>
      <p className="mt-1 text-sm text-ink-2">{message}</p>
      <Button variant="outline" size="sm" className="mt-3" nativeButton={false} render={<Link to="/" />}>
        回到工作概览
      </Button>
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
