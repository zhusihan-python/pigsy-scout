import { useState } from 'react'
import { useNavigate } from 'react-router'
import { apiFor, type PathType, type ScoutDraft } from '@/api'
import { PATH_CHOICES, PATH_LABEL } from '@/api'
import { ScoutForm } from '@/components/scout-form'
import { CapabilityNotice, ManageUnavailable, WorkbenchNotice } from '@/components/scout-manage-list'
import { ErrorCard } from '@/components/data-state'
import { useAdminCapability, useCreateScout } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { useDataMode, withMode } from '@/data-mode'

/** 新建探测的默认草稿：两种路径的公共结构一致，表单只暴露各自字段 */
const defaultDraft = (pathType: PathType): ScoutDraft => ({
  name: '',
  path_type: pathType,
  source_id: '',
  change_note: '',
  title_keywords: '',
  exclude_keywords: '',
  min_amount: pathType === 'procurement' ? null : null,
  creator_auth_gate: pathType === 'creator',
  baseConfig: {},
})

/** 新建探测：先选路径，再用该路径自己的条件与来源填写表单。
 * 深链必须先确认 capability：不可写时整表禁用，不允许提交。 */
export function ScoutNewPage() {
  const mode = useDataMode()
  const manage = apiFor(mode).manage
  const capability = useAdminCapability(mode)
  const create = useCreateScout(mode)
  const navigate = useNavigate()
  const writable = capability.data?.write_enabled === true
  const origin = capability.data ? (capability.data.replay_only ? 'replay' : 'workbench') : null
  useReportMeta(undefined, capability.isError, origin)
  // hooks 顺序：useState 必须在所有条件 return 之前
  const [path, setPath] = useState<PathType | null>(null)
  if (!manage) return <ManageUnavailable mode={mode} />

  if (capability.isError) return <ErrorCard error={capability.error} onRetry={() => void capability.refetch()} title="管理能力读取失败" />
  if (!capability.data) return <div aria-busy="true" aria-live="polite" className="h-40 rounded-lg border border-border bg-white" />

  return path === null ? (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">新建探测</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">先选择业务路径；两条路径的条件与来源不同，选定后不可在本表单内混用。</p>
      <WorkbenchNotice capability={capability.data} />
      <CapabilityNotice capability={capability.data} />
      <div className="grid max-w-2xl gap-3 md:grid-cols-2">
        {PATH_CHOICES.map(({ type, note }) => (
          <button
            key={type}
            type="button"
            aria-pressed={false}
            disabled={!writable}
            title={writable ? undefined : '服务未开放写入'}
            onClick={() => setPath(type)}
            className="rounded-lg border border-border bg-white p-4 text-left enabled:hover:border-pine focus-visible:outline-2 focus-visible:outline-pine disabled:opacity-60"
          >
            <p className="font-semibold">{PATH_LABEL[type]}</p>
            <p className="mt-1 text-[13px] text-ink-2">{note}</p>
          </button>
        ))}
      </div>
    </>
  ) : (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">新建探测 · {PATH_LABEL[path]}</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">保存即创建 v1；定时配置在创建后到详情页设置（Scout 启用后才生效）。</p>
      <WorkbenchNotice capability={capability.data} />
      <CapabilityNotice capability={capability.data} />
      <ScoutForm
        key={path}
        initial={defaultDraft(path)}
        submitting={create.isPending}
        submitError={create.error}
        conflict={false}
        writable={writable}
        submitLabel="创建探测"
        onSubmit={(draft) =>
          create.mutate(draft, {
            onSuccess: (result) => navigate({ pathname: `/scouts/${result.data.scout_id}`, search: withMode(mode, 'created=1') }),
          })
        }
      />
    </>
  )
}
