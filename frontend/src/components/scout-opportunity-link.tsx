import { Link } from 'react-router'
import { cn } from 'cn'
import { apiFor, SCOUT_PARAM, type DataMode } from '@/api'
import { withMode } from '@/data-mode'
import { buttonVariants } from '@/components/ui/button'

/** 探测管理 → 商机中心入口的地址：带探测范围与数据模式 */
function scoutScopeSearch(mode: DataMode, scoutId: string): string {
  return withMode(mode, new URLSearchParams({ [SCOUT_PARAM]: scoutId }).toString())
}

/**
 * 探测管理到对应商机的入口。只有当前接口支持按探测定位时才渲染：
 * 入口指向的列表必须真的按该探测过滤，不留一个点开后无法过滤的空入口。
 */
export function ScoutOpportunityLink({
  mode,
  scoutId,
  variant = 'link',
  className,
}: {
  mode: DataMode
  scoutId: string
  /** link 为行内文字链接，button 为详情页按钮样式；两者都是链接 */
  variant?: 'link' | 'button'
  className?: string
}) {
  if (!apiFor(mode).opportunityCenter) return null
  const to = { pathname: '/opportunities', search: scoutScopeSearch(mode, scoutId) }
  const label = '查看该探测的商机'
  if (variant === 'button') {
    // 直接用链接元素套按钮样式：Base UI Button 渲染成链接时会带 role=button，这里保留链接语义
    return (
      <Link to={to} aria-label={label} className={cn(buttonVariants({ variant: 'outline', size: 'sm' }), className)}>
        商机
      </Link>
    )
  }
  return (
    <Link to={to} aria-label={label} className={className ?? 'text-sm text-pine underline-offset-2 hover:underline'}>
      商机
    </Link>
  )
}
