import { Link, useNavigate, useParams } from 'react-router'
import { apiFor, draftFromDetail, isConflict } from '@/api'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { ScoutForm } from '@/components/scout-form'
import { CapabilityNotice, ManageUnavailable, WorkbenchNotice } from '@/components/scout-manage-list'
import { useAdminCapability, useAdminDetail, useUpdateScout } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { useDataMode, withMode } from '@/data-mode'

/** 编辑探测：先确认 capability（不可写禁止提交），以激活版本为基线提交；
 * 服务发现基线过期返回 409，界面给刷新而不是覆盖。 */
export function ScoutEditPage() {
  const { id } = useParams()
  const mode = useDataMode()
  const manage = apiFor(mode).manage
  const capability = useAdminCapability(mode)
  const writable = capability.data?.write_enabled === true
  const detail = useAdminDetail(mode, id, writable)
  const update = useUpdateScout(mode, id ?? '')
  const navigate = useNavigate()
  const origin = capability.data ? (capability.data.replay_only ? 'replay' : 'workbench') : null
  useReportMeta(detail.data?.meta, detail.isError, origin)
  if (!manage) return <ManageUnavailable mode={mode} />

  if (capability.isError) return <ErrorCard error={capability.error} onRetry={() => void capability.refetch()} title="管理能力读取失败" />
  if (detail.isError) return <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="探测详情加载失败" />
  // 只读实例：编辑必须可写。写能力已确认关闭时直接说明原因，不留无解释的骨架屏
  // （详情读取以 writable 为门控，此处等不到数据，2026-12-07 浏览器补验发现）
  if (capability.data && !writable) {
    return (
      <>
        <h1 className="text-[22px] font-semibold tracking-tight">编辑探测</h1>
        <WorkbenchNotice capability={capability.data} />
        <CapabilityNotice capability={capability.data} />
        <EmptyCard title="本服务未开放探测管理">编辑需要可写管理工作台；只读实例不提供编辑与保存入口。</EmptyCard>
      </>
    )
  }
  if (!capability.data || !detail.data) return <div aria-busy="true" aria-live="polite" className="h-64 rounded-lg border border-border bg-white" />

  const { data: detailData } = detail.data
  const draft = draftFromDetail(detailData)
  const baseVersionId = detailData.active_version_id
  return (
    <>
      <Link to={{ pathname: `/scouts/${detailData.scout_id}`, search: withMode(mode) }} className="text-[13px] text-pine underline-offset-2 hover:underline">
        ← 返回详情
      </Link>
      <h1 className="mt-2 text-[22px] font-semibold tracking-tight">编辑 · {detailData.name}</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">
        以激活版本 v{detailData.version?.version_num ?? '—'} 为基线；保存生成新版本，不覆盖旧版本。
      </p>
      <WorkbenchNotice capability={capability.data} />
      <CapabilityNotice capability={capability.data} />
      {baseVersionId === null ? (
        <EmptyCard title="没有可编辑的激活版本">该探测还没有激活版本；草稿配置的建立方式见服务端说明。</EmptyCard>
      ) : (
        <ScoutForm
          // 数据一刷新就重挂载：冲突后「刷新」拿回服务端最新值，本地残留的修改不保留
          key={detail.dataUpdatedAt}
          initial={draft}
          submitting={update.isPending}
          submitError={update.error}
          conflict={update.error !== null && isConflict(update.error)}
          onConflictRefresh={() => {
            update.reset()
            void detail.refetch()
          }}
          submitLabel="保存为新版本"
          writable={writable}
          onSubmit={(next) =>
            update.mutate(
              { draft: next, baseVersionId },
              {
                onSuccess: (result) => navigate({ pathname: `/scouts/${detailData.scout_id}`, search: withMode(mode, `saved=${result.data.version?.version_num ?? ''}`) }),
              },
            )
          }
        />
      )}
    </>
  )
}
