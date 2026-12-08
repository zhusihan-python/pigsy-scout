import { matchRoutes } from 'react-router'

export const APP_TITLE = 'Pigsy Scout'
export const NOT_FOUND_PAGE_TITLE = `未找到该页面 · ${APP_TITLE}`
export const ERROR_PAGE_TITLE = `页面出错 · ${APP_TITLE}`

interface TitleRoute {
  path: string
  title: string
}

// 与 App.tsx 路由定义保持一一对应；仅按路由模式返回静态标题，绝不拼接路径参数、查询串或业务字段
const TITLE_ROUTES: TitleRoute[] = [
  { path: '/', title: '工作概览' },
  { path: '/opportunities', title: '商机中心' },
  { path: '/scouts', title: '探测管理' },
  { path: '/scouts/new', title: '新建探测' },
  { path: '/scouts/:id', title: '探测详情' },
  { path: '/scouts/:id/edit', title: '编辑探测' },
  { path: '/projects', title: '项目管理' },
  { path: '/projects/:id', title: '项目详情' },
  { path: '/resources', title: '资源中心' },
  { path: '/resources/new', title: '新建供应商档案' },
  { path: '/resources/:id/edit', title: '编辑供应商档案' },
  { path: '/analytics', title: '数据分析' },
  { path: '/settings', title: '系统设置' },
  { path: '/settings/sources/new', title: '新建数据源配置' },
  { path: '/settings/sources/:id/edit', title: '编辑数据源配置' },
  { path: '*', title: '未找到该页面' },
]

/** 去掉非根路径末尾斜杠，避免 /scouts 与 /scouts/ 被误判为不同主页面 */
export function normalizePathname(pathname: string): string {
  if (!pathname || pathname === '/') return '/'
  return pathname.replace(/\/+$/, '') || '/'
}

/** 按当前路由 pathname 解析浏览器标题，支持已知入口、详情/表单页及未知页 */
export function resolvePageTitle(pathname: string): string {
  const matches = matchRoutes(TITLE_ROUTES, { pathname: pathname || '/' })
  const label = matches?.[matches.length - 1]?.route.title
  return label ? `${label} · ${APP_TITLE}` : NOT_FOUND_PAGE_TITLE
}

/** 目标路由是否带抽屉深链参数，避免路由切换时主内容聚焦抢走即将打开的抽屉焦点 */
export function hasRouteDrawer(pathname: string, search: string): boolean {
  if (!search) return false
  const path = normalizePathname(pathname)
  const params = new URLSearchParams(search)
  if (path === '/opportunities' || path === '/resources') return params.get('selected') !== null
  if (path === '/settings') return params.get('mode') === 'real' && Boolean(params.get('source')?.trim())
  return false
}
