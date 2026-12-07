import { Link } from 'react-router'
import { Play, Settings2 } from 'lucide-react'
import type { AdminScoutItem, AdminScoutsData, Capability, DataMode } from '@/api'
import { PATH_LABEL, RUN_STATUS_LABEL, SCOUT_STATUS_LABEL, SCHEDULE_STATE_LABEL, TRIGGER_LABEL, isWriteRejected, statusText } from '@/api'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { PathBadge } from '@/components/badges'
import { ScoutOpportunityLink } from '@/components/scout-opportunity-link'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { formatBeijing } from '@/lib/utils'
import { useScoutActions } from '@/hooks'
import { withMode } from '@/data-mode'

function Unknown() {
  return <span className="text-ink-3 italic">未知</span>
}

/** Scout 本体状态（draft / enabled）；与定时启用、运行中分开 */
function ScoutStatus({ scout }: { scout: AdminScoutItem }) {
  const name = statusText(SCOUT_STATUS_LABEL, scout.scout_status)
  return name ? <Badge variant="secondary">{name}</Badge> : <Unknown />
}

/** 定时启用与调度状态分列显示 */
function Schedule({ scout }: { scout: AdminScoutItem }) {
  if (scout.schedule_enabled === null) return <Unknown />
  return (
    <span className="flex flex-col gap-0.5">
      <Badge variant={scout.schedule_enabled ? 'secondary' : 'outline'}>{scout.schedule_enabled ? '定时已启用' : '定时已停用'}</Badge>
      {scout.schedule_enabled && <span className="text-xs text-ink-3">{statusText(SCHEDULE_STATE_LABEL, scout.schedule_state) ?? '状态未知'}</span>}
    </span>
  )
}

function LastRun({ scout }: { scout: AdminScoutItem }) {
  const run = scout.last_run
  if (!run) {
    // A 的口径：无记录时 last_run_status 为 unknown；两者都缺才显示未知
    return scout.last_run_status === 'unknown' || scout.last_run_status === '' ? <Unknown /> : <span>{scout.last_run_status}</span>
  }
  const name = statusText(RUN_STATUS_LABEL, run.status) ?? run.status
  const failed = run.status === 'failed'
  return (
    <span className={failed ? 'font-medium text-brick' : ''}>
      {name}
      <span className="block text-xs font-normal text-ink-3">
        {run.trigger_kind ? `${statusText(TRIGGER_LABEL, run.trigger_kind) ?? run.trigger_kind} · ` : ''}
        {formatBeijing(run.finished_at ?? run.started_at ?? run.created_at)} 北京时间
      </span>
    </span>
  )
}

function Failure({ scout }: { scout: AdminScoutItem }) {
  const error = scout.last_run?.error
  if (!scout.last_run) return <Unknown />
  return error ? <span className="text-brick">{error}</span> : <span className="text-ink-3">—</span>
}

/** 单行的启停与立即运行：错误显示在行内，写被拒时解释而不是假成功 */
function RowActions({ mode, scout, writable }: { mode: DataMode; scout: AdminScoutItem; writable: boolean }) {
  const { toggle, run, runNow, acceptedRunId } = useScoutActions(mode, scout.scout_id)
  const busy = toggle.isPending || run.isPending
  const enabled = scout.scout_status === 'enabled'
  const actionError = toggle.error ?? run.error
  const title = writable ? undefined : '服务未开放写入'
  return (
    <div className="flex flex-col items-start gap-1.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <Button variant="outline" size="xs" disabled={busy || !writable} title={title} onClick={() => toggle.mutate(enabled ? 'draft' : 'enabled')}>
          {toggle.isPending ? '处理中…' : enabled ? '停用' : '启用'}
        </Button>
        <Button variant="outline" size="xs" disabled={busy || !writable} title={title} onClick={() => runNow(false)}>
          {run.isPending ? '提交中…' : (
            <>
              <Play aria-hidden /> 立即运行
            </>
          )}
        </Button>
        <Button variant="ghost" size="xs" disabled={!writable} nativeButton={false} title={title} render={<Link to={{ pathname: `/scouts/${scout.scout_id}/edit`, search: withMode(mode) }} />}>
          <Settings2 aria-hidden /> 编辑
        </Button>
        <Link to={{ pathname: `/scouts/${scout.scout_id}`, search: withMode(mode) }} className="text-sm text-pine underline-offset-2 hover:underline">
          详情
        </Link>
        <ScoutOpportunityLink mode={mode} scoutId={scout.scout_id} />
      </div>
      {acceptedRunId && (
        <p className="text-xs text-pine" role="status">
          已受理运行 {acceptedRunId} · 结果以运行历史为准，未显示为成功
        </p>
      )}
      {actionError && (
        <div className="max-w-sm">
          <ErrorCard error={actionError} title={isWriteRejected(actionError) ? '写入被拒绝' : '操作失败'} />
        </div>
      )}
    </div>
  )
}

const cell = 'py-2.5 pr-3 align-top'

function ManageTable({ mode, items, writable }: { mode: DataMode; items: AdminScoutItem[]; writable: boolean }) {
  return (
    <>
      <table className="hidden w-full text-[13px] md:table">
        <thead>
          <tr className="text-left text-ink-2">
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">探测</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">Scout 状态</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">定时</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">运行中</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">最近运行</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">失败摘要</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">下次计划</th>
            <th scope="col" className="border-b border-border py-2 font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          {items.map((scout) => (
            <tr key={scout.scout_id} className="border-b border-[#e8ebe7] last:border-0">
              <td className={cell}>
                <span className="flex items-center gap-1.5 font-semibold">
                  {scout.name}
                  <PathBadge type={scout.path_type} />
                </span>
                <span className="block text-xs text-ink-3">{scout.scout_id}</span>
                {scout.version && (
                  <span className="block text-xs text-ink-3">
                    激活版本 v{scout.version.version_num}
                    {scout.version.version_tag ? ` · ${scout.version.version_tag}` : ''}
                  </span>
                )}
                {scout.discovered_count > 0 && <span className="block text-xs text-ink-3">累计发现 {scout.discovered_count} 条</span>}
              </td>
              <td className={cell}><ScoutStatus scout={scout} /></td>
              <td className={cell}><Schedule scout={scout} /></td>
              <td className={cell}>{scout.running ? <Badge className="bg-pine-soft text-pine">运行中</Badge> : <span className="text-ink-3">—</span>}</td>
              <td className={`${cell} min-w-[10rem]`}><LastRun scout={scout} /></td>
              <td className={`${cell} min-w-[10rem]`}><Failure scout={scout} /></td>
              <td className={`${cell} whitespace-nowrap`}>{scout.next_run_at ? `${formatBeijing(scout.next_run_at)} 北京时间` : <Unknown />}</td>
              <td className={cell}><RowActions mode={mode} scout={scout} writable={writable} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="grid gap-2 md:hidden">
        {items.map((scout) => (
          <li key={scout.scout_id} className="rounded-lg border border-border bg-white px-3.5 py-2.5">
            <p className="flex items-center gap-1.5 font-semibold">
              {scout.name}
              <PathBadge type={scout.path_type} />
            </p>
            <p className="text-xs text-ink-3">{scout.scout_id}</p>
            <dl className="mt-1.5 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
              <dt className="text-ink-2">Scout 状态</dt><dd><ScoutStatus scout={scout} /></dd>
              <dt className="text-ink-2">定时</dt><dd><Schedule scout={scout} /></dd>
              <dt className="text-ink-2">运行中</dt><dd>{scout.running ? '是' : '否'}</dd>
              <dt className="text-ink-2">最近运行</dt><dd><LastRun scout={scout} /></dd>
              <dt className="text-ink-2">失败摘要</dt><dd><Failure scout={scout} /></dd>
              <dt className="text-ink-2">下次计划</dt><dd>{scout.next_run_at ? `${formatBeijing(scout.next_run_at)} 北京时间` : <Unknown />}</dd>
            </dl>
            <div className="mt-2 border-t border-border pt-2"><RowActions mode={mode} scout={scout} writable={writable} /></div>
          </li>
        ))}
      </ul>
    </>
  )
}

/** 工作台性质显著标注：回放库必须注明「隔离测试」，不得呈现为真实运营数据 */
export function WorkbenchNotice({ capability }: { capability: Capability }) {
  return capability.replay_only ? (
    <p role="note" className="mb-3 rounded-lg border border-amber bg-amber-soft px-3.5 py-2 text-[13px] font-medium text-amber">
      回放工作台 · 隔离测试：本页读写的是隔离回放副本，不是真实运营数据；执行全部来自内置录制回放（零外联）。
    </p>
  ) : (
    <p role="note" className="mb-3 rounded-lg border border-pine bg-pine-soft px-3.5 py-2 text-[13px] font-medium text-pine">
      独立管理工作台：本页读写显式配置的管理库，与数据分析的冻结快照分开。
    </p>
  )
}

/** 写能力说明：禁用时逐条解释原因；按钮已禁用与提示同时出现，不存在假成功 */
export function CapabilityNotice({ capability }: { capability: Capability }) {
  if (capability.write_enabled) return null
  const reason = capability.reason ?? (capability.reason_code ? `原因码 ${capability.reason_code}` : '服务未给出原因')
  return (
    <div role="alert" className="mb-3 rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
      <p className="font-medium">服务未开放探测管理写入，管理操作已禁用，不会假装成功。</p>
      <p className="mt-0.5 text-xs">{reason}</p>
    </div>
  )
}

/** 管理列表：真实模式的探测读写视图；M3 只读表的列语义全部保留 */
export function ScoutManageList({ mode, data, capability }: { mode: DataMode; data: AdminScoutsData; capability: Capability }) {
  return (
    <>
      <WorkbenchNotice capability={capability} />
      <CapabilityNotice capability={capability} />
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="text-[13px] text-ink-2" role="status">
          共 {data.total} 个探测 · Scout 启用 {data.enabled} · 定时启用 {data.schedule_enabled}
        </p>
        {capability.write_enabled ? (
          <Button size="sm" nativeButton={false} render={<Link to={{ pathname: '/scouts/new', search: withMode(mode) }} />}>新建探测</Button>
        ) : (
          <Button size="sm" disabled title="服务未开放写入">新建探测</Button>
        )}
      </div>
      <div className="rounded-lg border border-border bg-white px-4 py-2">
        {data.items.length === 0 ? <p className="py-8 text-center text-sm text-ink-2">还没有探测配置，点「新建探测」开始。</p> : <ManageTable mode={mode} items={data.items} writable={capability.write_enabled} />}
      </div>
      <p className="mt-2 text-xs text-ink-3">{PATH_LABEL.procurement}与{PATH_LABEL.creator}使用各自的条件与来源，在新建和编辑表单中分别选择。</p>
    </>
  )
}

/** 演示与冻结数据不提供写入；没有管理客户端时整页显示解释，不渲染操作 */
export function ManageUnavailable({ mode }: { mode: DataMode }) {
  const title = mode === 'demo' ? '演示数据不提供探测管理' : '当前服务未开放探测管理'
  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">探测管理</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">管理操作只在真实模式下由服务开放；演示与冻结数据不可写入。</p>
      <EmptyCard title={title}>示例与冻结数据只读。新建、编辑、启停与立即运行需要真实模式下的管理工作台。</EmptyCard>
      <Button variant="outline" size="sm" className="mt-3" nativeButton={false} render={<Link to={{ pathname: '/scouts', search: withMode(mode) }} />}>
        返回探测管理
      </Button>
    </>
  )
}
