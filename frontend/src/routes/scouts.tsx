import { ExternalLink } from 'lucide-react'
import { apiFor } from '@/api'
import { ScoutTable } from '@/components/scout-table'
import { DataNotice } from '@/components/data-notice'
import { QueryState } from '@/components/data-state'
import { useLegacyUrl, useScouts } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { useDataMode } from '@/data-mode'

/** 探测管理：只读状态表。配置启用、实际最近运行、失败摘要与下次计划分列，无记录显示未知 */
export function ScoutsPage() {
  const mode = useDataMode()
  const api = apiFor(mode)
  const query = useScouts(mode)
  useReportMeta(query.data?.meta, query.isError)
  const { url } = useLegacyUrl()
  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">探测管理</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">只读。配置启用不等于实际运行，没有运行记录时显示未知。</p>
      {api.getScouts ? (
        <QueryState query={query} label="探测状态" skeleton={<div className="h-64 rounded-lg border border-border bg-white" aria-hidden />}>
          {({ data }) => (
            <>
              <p className="mb-2 text-[13px] text-ink-2" role="status">
                配置启用 {data.enabled} / 共 {data.total} 个
              </p>
              <div className="rounded-lg border border-border bg-white px-4 py-2">
                <ScoutTable scouts={data.items} />
              </div>
            </>
          )}
        </QueryState>
      ) : (
        <DataNotice kind="unavailable" title="演示数据不提供 Scout 运行状态" action={url && <LegacyButton url={url} />}>
          本页不以示例运行记录代替。
        </DataNotice>
      )}
    </>
  )
}

export function LegacyButton({ url, children = '前往旧工作台' }: { url: string; children?: React.ReactNode }) {
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-pine bg-pine px-2.5 text-sm font-medium text-white hover:bg-pine-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
    >
      {children} <ExternalLink className="size-4" aria-hidden />
      <span className="sr-only">（在新标签页打开）</span>
    </a>
  )
}
