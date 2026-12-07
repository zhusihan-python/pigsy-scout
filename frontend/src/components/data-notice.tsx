import type { ReactNode } from 'react'
import { CircleX } from 'lucide-react'

export type NoticeKind = 'unconfigured' | 'unavailable' | 'empty' | 'unknown' | 'immature' | 'no_data'

const NOTICE_LABEL: Record<NoticeKind, string> = {
  unconfigured: '未配置',
  unavailable: '不提供',
  empty: '暂无记录',
  unknown: '未知',
  immature: '未成熟',
  no_data: '暂无数据',
}

/**
 * 未配置、空、未知、未成熟、暂无数据分开标明，不用示例或 0 代替。
 * 读取失败走 ErrorCard，不在这里展示。
 */
export function DataNotice({ kind, title, children, action }: { kind: NoticeKind; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div role="status" data-notice={kind} className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border px-4 py-6 text-center">
      <CircleX className="size-5 text-ink-3" aria-hidden />
      <p className="text-sm font-medium">
        <span className="mr-2 rounded-full bg-muted px-2 py-0.5 text-xs font-normal text-ink-2">{NOTICE_LABEL[kind]}</span>
        {title}
      </p>
      {children && <p className="max-w-md text-xs text-ink-2">{children}</p>}
      {action}
    </div>
  )
}
