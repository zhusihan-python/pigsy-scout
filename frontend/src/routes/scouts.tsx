import { ExternalLink } from 'lucide-react'
import { apiFor, ApiError } from '@/api'
import { ScoutTable } from '@/components/scout-table'
import { DataNotice } from '@/components/data-notice'
import { QueryState } from '@/components/data-state'
import { CapabilityNotice, ScoutManageList } from '@/components/scout-manage-list'
import { useAdminCapability, useAdminList, useLegacyUrl, useScouts } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { useDataMode } from '@/data-mode'

/** 把当前分支最近一次读取的 meta 报给页头；manage 分支由 ScoutsManageSection 上报 */
function MetaReporter({ query }: { query: { data?: { meta?: Parameters<typeof useReportMeta>[0] }; isError: boolean } }) {
  useReportMeta(query.data?.meta, query.isError)
  return null
}

/** M3 只读探测状态表：演示模式与「未授权 / 旧 API 无管理端点 / 管理请求失败」回退共用 */
function ScoutsLegacyTable({ query }: { query: ReturnType<typeof useScouts> }) {
  return (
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
  )
}

/** 管理接口不可用（旧版服务没有管理端点、或管理请求失败）时的权限说明：只读回退，禁止写 */
function CapabilityUnavailableNotice({ error }: { error: Error }) {
  const detail = error instanceof ApiError ? `${error.code} · ${error.message}` : error.message
  return (
    <div role="alert" className="mb-3 rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
      <p className="font-medium">管理接口不可用：本页只保留 M3 的只读视图，全部管理操作已禁用，不会假装成功。</p>
      <p className="mt-0.5 text-xs">{detail}</p>
    </div>
  )
}

/**
 * M4 管理分支：管理数据只在明确授权模式下读取（先 capability，write_enabled 才调列表）。
 * 未授权、旧版服务没有管理端点（capability 404）或管理请求失败时，保留 M3 只读表与权限说明；
 * 管理请求失败一律禁止写，不用演示数据顶替（2026-12-07 Codex 终审阻断项）。
 */
function ScoutsManageSection() {
  const mode = useDataMode()
  const capability = useAdminCapability(mode)
  const authorized = capability.data?.write_enabled === true
  const query = useAdminList(mode, authorized)
  // 授权时不发 M3 只读请求（管理列承载同语义）；未授权/失败时它是本页的只读回退
  const legacy = useScouts(mode, !authorized)
  const origin = capability.data ? (capability.data.replay_only ? 'replay' : 'workbench') : null
  const shown = authorized ? query : legacy
  useReportMeta(shown.data?.meta, shown.isError, origin)
  if (capability.isError) {
    return (
      <>
        <CapabilityUnavailableNotice error={capability.error} />
        <p className="mt-1 mb-3.5 text-xs text-ink-2">只读。配置启用不等于实际运行，没有运行记录时显示未知。</p>
        <ScoutsLegacyTable query={legacy} />
      </>
    )
  }
  if (!capability.data) return <div aria-busy="true" aria-live="polite" className="h-40 rounded-lg border border-border bg-white" />
  if (!authorized) {
    return (
      <>
        <CapabilityNotice capability={capability.data} />
        <p className="mt-1 mb-3.5 text-xs text-ink-2">只读。配置启用不等于实际运行，没有运行记录时显示未知。</p>
        <ScoutsLegacyTable query={legacy} />
      </>
    )
  }
  return (
    <QueryState query={query} label="探测管理" skeleton={<div className="h-64 rounded-lg border border-border bg-white" aria-hidden />}>
      {({ data }) => <ScoutManageList mode={mode} data={data} capability={capability.data!} />}
    </QueryState>
  )
}

/** 探测管理：演示保持 M3 只读表；真实模式且有管理客户端时提供启停、立即运行、编辑与历史 */
export function ScoutsPage() {
  const mode = useDataMode()
  const api = apiFor(mode)
  const manage = api.manage !== undefined
  const query = useScouts(mode, !manage)
  const { url } = useLegacyUrl()
  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">探测管理</h1>
      {manage ? (
        <>
          <p className="mt-1 mb-3.5 text-xs text-ink-2">读写管理工作台。配置启用不等于实际运行，没有运行记录时显示未知。</p>
          <ScoutsManageSection />
        </>
      ) : (
        <>
          <MetaReporter query={query} />
          <p className="mt-1 mb-3.5 text-xs text-ink-2">只读。配置启用不等于实际运行，没有运行记录时显示未知。</p>
          {api.getScouts ? (
            <ScoutsLegacyTable query={query} />
          ) : (
            <DataNotice kind="unavailable" title="演示数据不提供 Scout 运行状态" action={url && <LegacyButton url={url} />}>
              本页不以示例运行记录代替。
            </DataNotice>
          )}
        </>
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
