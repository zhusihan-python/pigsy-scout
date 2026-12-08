import { useCallback, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router'
import { ChevronDown, Play, RefreshCw, Settings2 } from 'lucide-react'
import { apiFor, isConflict, isIncrementRun, isNetworkError, isRunInProgress, isRunActive, isWriteRejected, scheduleDraftFromView, type DataMode } from '@/api'
import { FREQUENCY_LABEL, SCHEDULE_STATE_LABEL, SCOUT_STATUS_LABEL, RUN_STATUS_LABEL, STEP_STATUS_LABEL, TRIGGER_LABEL, statusText } from '@/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { PathBadge } from '@/components/badges'
import { ScoutOpportunityLink } from '@/components/scout-opportunity-link'
import { EmptyCard, ErrorCard, QueryState } from '@/components/data-state'
import { CapabilityNotice, ManageUnavailable, WorkbenchNotice } from '@/components/scout-manage-list'
import { ScheduleForm } from '@/components/scout-form'
import { useAdminCapability, useAdminDetail, useDueWake, useRetryRun, useRunDetail, useRunItems, useSaveSchedule, useSchedulePauseResume, useScheduleRuns, useScoutActions, useScoutRuns } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { useDataMode, withMode } from '@/data-mode'
import { formatBeijing } from '@/lib/utils'

function Unknown() {
  return <span className="text-ink-3 italic">未知</span>
}

const th = 'border-b border-border py-2 pr-3 text-left font-medium text-ink-2'
const td = 'border-b border-[#e8ebe7] py-2.5 pr-3 align-top last:border-0'

/** 操作人：契约上定时保存与暂停恢复必填；本机记住上次填写（刷新与深链后仍在） */
function useOperator(): [string, (v: string) => void] {
  const [value, setValue] = useState(() => {
    try {
      return localStorage.getItem('pigsy-admin-operator') ?? ''
    } catch {
      return ''
    }
  })
  const set = useCallback((v: string) => {
    setValue(v)
    try {
      localStorage.setItem('pigsy-admin-operator', v)
    } catch {
      // localStorage 不可用时仅保存在内存
    }
  }, [])
  return [value, set]
}

/** 采集运行行展开：条目列表 + 运行详情（窗口、授权、脱敏错误） */
function CollectionRunExpand({ mode, runId }: { mode: DataMode; runId: string }) {
  const detail = useRunDetail(mode, runId)
  const items = useRunItems(mode, runId)
  return (
    <td colSpan={8} className="border-0 p-0 pb-3">
      <div className="rounded-lg border border-border bg-page px-3 py-2.5">
        <QueryState query={detail} label="运行详情" skeleton={<div className="h-12 rounded-md border border-border bg-white" aria-hidden />}>
          {(env) => {
            const run = env.data
            return isIncrementRun(run) ? null : (
              <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-xs">
                <dt className="text-ink-2">来源连接器</dt><dd>{run.connector}</dd>
                <dt className="text-ink-2">数据类别</dt><dd>{run.data_class}</dd>
                <dt className="text-ink-2">评估时点</dt><dd>{run.evaluated_at}{run.evaluated_at_mode ? `（${run.evaluated_at_mode}）` : ''}</dd>
                <dt className="text-ink-2">输入</dt><dd>{run.input_ref ?? '来源默认输入'}</dd>
                <dt className="text-ink-2">授权检查</dt><dd>{run.auth_status ?? '未知'}{run.auth_reason ? `：${run.auth_reason}` : ''}</dd>
                <dt className="text-ink-2">证据 / 条目</dt><dd>{run.evidence_count} / {run.item_count}</dd>
                {run.error && <><dt className="text-ink-2">失败原因</dt><dd className="text-brick">{run.error}</dd></>}
                {run.retry_of_run_id && <><dt className="text-ink-2">重试自</dt><dd className="font-mono">{run.retry_of_run_id}</dd></>}
              </dl>
            )
          }}
        </QueryState>
        <div className="mt-2">
          <p className="mb-1.5 text-xs font-medium text-ink-2">条目列表（item_key · 标题 · 结果）</p>
          <QueryState query={items} label="条目列表" skeleton={<div className="h-12 rounded-md border border-border bg-white" aria-hidden />}>
            {(rows) => {
            const list = rows.data.items
            return list.length === 0 ? (
                <p className="py-1.5 text-center text-[13px] text-ink-2">这次运行没有条目。</p>
              ) : (
                <div className="overflow-x-auto rounded-md border border-border bg-white">
                  <table className="w-full text-xs">
                    <thead>
                      <tr>
                        <th scope="col" className={th}>条目</th>
                        <th scope="col" className={th}>标题</th>
                        <th scope="col" className={th}>状态</th>
                        <th scope="col" className={th}>结果</th>
                        <th scope="col" className={th}>证据</th>
                      </tr>
                    </thead>
                    <tbody>
                      {list.map((item) => (
                        <tr key={item.item_key}>
                          <td className={`${td} font-mono`}>{item.item_key}</td>
                          <td className={td}>{item.title ?? '—'}</td>
                          <td className={td}>{item.status ?? '—'}</td>
                          <td className={td}>{item.final_outcome ?? '—'}</td>
                          <td className={td}>{item.evidence_count ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )
            }}
          </QueryState>
        </div>
      </div>
    </td>
  )
}

/** 定时增量行展开：步骤日志（含游标与失败摘要） */
function IncrementRunExpand({ mode, runId }: { mode: DataMode; runId: string }) {
  const detail = useRunDetail(mode, runId)
  return (
    <td colSpan={8} className="border-0 p-0 pb-3">
      <div className="rounded-lg border border-border bg-page px-3 py-2.5">
        <QueryState query={detail} label="步骤日志" skeleton={<div className="h-12 rounded-md border border-border bg-white" aria-hidden />}>
          {(env) => {
            const run = env.data
            return !isIncrementRun(run) ? null : (
              <>
                <p className="text-xs text-ink-2">{run.note}</p>
                {run.failure.failed_steps > 0 && (
                  <p className="mt-1 text-xs text-brick">
                    {run.failure.failed_steps} 步失败{run.failure.sources.length > 0 ? `：${run.failure.sources.join('、')}` : ''}
                  </p>
                )}
                {run.steps.length === 0 ? (
                  <p className="py-1.5 text-center text-[13px] text-ink-2">这次增量没有步骤记录。</p>
                ) : (
                  <div className="mt-2 overflow-x-auto rounded-md border border-border bg-white">
                    <table className="w-full text-xs">
                      <thead>
                        <tr>
                          <th scope="col" className={th}>来源</th>
                          <th scope="col" className={th}>对象</th>
                          <th scope="col" className={th}>状态</th>
                          <th scope="col" className={th}>请求</th>
                          <th scope="col" className={th}>新证据</th>
                          <th scope="col" className={th}>游标变化</th>
                          <th scope="col" className={th}>消息</th>
                          <th scope="col" className={th}>时间</th>
                        </tr>
                      </thead>
                      <tbody>
                        {run.steps.map((step) => (
                          <tr key={step.step_id}>
                            <td className={td}>{step.source}</td>
                            <td className={`${td} font-mono`}>{step.video_id || '—'}</td>
                            <td className={td}>{statusText(STEP_STATUS_LABEL, step.status) ?? step.status}</td>
                            <td className={td}>{step.requests}</td>
                            <td className={td}>{step.new_comments}</td>
                            <td className={`${td} font-mono`}>{step.cursor_before || '∅'} → {step.cursor_after || '∅'}</td>
                            <td className={`${td} max-w-[16rem] break-words`}>{step.message || '—'}</td>
                            <td className={`${td} whitespace-nowrap`}>{formatBeijing(step.at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )
          }}
        </QueryState>
      </div>
    </td>
  )
}

function RetryButton({ mode, runId, scoutId, disabled }: { mode: DataMode; runId: string; scoutId?: string; disabled: boolean }) {
  const retry = useRetryRun(mode, scoutId)
  const [accepted, setAccepted] = useState<string | null>(null)
  return (
    <div className="flex flex-col items-start gap-1">
      <Button
        variant="outline"
        size="xs"
        disabled={disabled || retry.isPending}
        title={disabled ? '服务未开放写入' : undefined}
        onClick={() =>
          retry.mutate(
            // 网络类失败的重送复用同一意图的 Idempotency-Key；服务已明确处理的失败重试是新意图
            { runId, reuseKey: isNetworkError(retry.error) },
            { onSuccess: (result) => setAccepted(result.data.run_id) },
          )
        }
      >
        {retry.isPending ? '提交中…' : '重试'}
      </Button>
      {accepted && (
        <p className="text-xs text-pine" role="status">已受理重试 {accepted} · 结果以运行历史为准</p>
      )}
      {retry.error && <div className="max-w-sm"><ErrorCard error={retry.error} onRetry={() => retry.mutate({ runId, reuseKey: isNetworkError(retry.error) })} title={isWriteRejected(retry.error) ? '写入被拒绝' : '重试失败'} /></div>}
    </div>
  )
}

/** 探测详情：版本、定时配置（含暂停恢复）、启停、立即运行与双段运行历史 */
export function ScoutDetailPage() {
  const { id } = useParams()
  const mode = useDataMode()
  const manage = apiFor(mode).manage
  const capability = useAdminCapability(mode)
  const authorized = capability.data?.write_enabled === true
  const detail = useAdminDetail(mode, id)
  const dueAt = detail.data?.data.next_run_at ?? null
  const runs = useScoutRuns(mode, id, authorized, dueAt)
  const scheduleRuns = useScheduleRuns(mode, id, authorized, dueAt)
  const [params, setParams] = useSearchParams()
  const selectedRun = params.get('run') ?? undefined
  const saved = params.get('saved')
  const created = params.get('created')
  const actions = useScoutActions(mode, id ?? '')
  const scheduleEdit = useSaveSchedule(mode, id ?? '')
  const pauseResume = useSchedulePauseResume(mode, id ?? '')
  const [operator, setOperator] = useOperator()
  const [scheduleOpen, setScheduleOpen] = useState(false)
  const [firstScheduleOpen, setFirstScheduleOpen] = useState(false)
  const origin = capability.data ? (capability.data.replay_only ? 'replay' : 'workbench') : null
  useReportMeta(detail.data?.meta, detail.isError, origin)
  // 到期唤醒：到点同时刷新详情（拿推进后的 next_run_at）与双段历史（拿真实的增量结果）；
  // useDueWake 按新时刻重设，暂停/卸载自动清理；tick 未跑时由 duePolling 的 30 秒兜底接管
  const client = useQueryClient()
  const onDue = useCallback(() => {
    for (const key of [['scout-manage', mode, id], ['scout-runs', mode, id], ['scout-schedule-runs', mode, id]])
      void client.invalidateQueries({ queryKey: key as unknown[] })
  }, [client, mode, id])
  useDueWake(detail.data?.data.next_run_at, onDue)
  if (!manage) return <ManageUnavailable mode={mode} />

  if (detail.isError) return <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="探测详情加载失败" />
  if (!detail.data) return <div aria-busy="true" aria-live="polite" className="h-64 rounded-lg border border-border bg-white" />

  const { data: detailData } = detail.data
  const { versions, schedule } = detailData
  const writable = capability.data?.write_enabled === true
  const enabled = detailData.scout_status === 'enabled'
  const toggleError = actions.toggle.error
  const scheduleConflict = scheduleEdit.error && isConflict(scheduleEdit.error)
  const writableTitle = writable ? undefined : '服务未开放写入'

  const toggleSteps = (runId: string) => {
    setParams(
      (prev) => {
        if (prev.get('run') === runId) prev.delete('run')
        else prev.set('run', runId)
        return prev
      },
      { preventScrollReset: true },
    )
  }
  const runActionButton = (runId: string, status: string, kind: string) => (
    <>
      <Button variant="outline" size="xs" aria-expanded={selectedRun === runId} onClick={() => toggleSteps(runId)}>
        <ChevronDown className={selectedRun === runId ? 'rotate-180' : ''} aria-hidden /> {selectedRun === runId ? '收起' : kind === 'collection' ? '条目' : '步骤'}
      </Button>
      {/* partial（部分成功）也提供重试：服务端语义是只重做失败步骤，正是部分失败需要的入口 */}
      {(status === 'failed' || status === 'interrupted' || status === 'blocked' || status === 'partial') && (
        <RetryButton mode={mode} runId={runId} scoutId={id} disabled={!writable} />
      )}
    </>
  )

  const fromSettings = params.get('from') === 'settings'
  const settingsReturn = params.get('return')
  const returnToSettingsSearch = (() => {
    const clean = new URLSearchParams(settingsReturn ?? '')
    clean.delete('mode')
    return withMode(mode, clean.toString()) || undefined
  })()

  return (
    <>
      <div className="flex flex-wrap items-center gap-4">
        {fromSettings && (
          <Link to={{ pathname: '/settings', search: returnToSettingsSearch }} className="text-[13px] text-pine underline-offset-2 hover:underline">
            ← 返回系统设置
          </Link>
        )}
        <Link to={{ pathname: '/scouts', search: withMode(mode) }} className="text-[13px] text-pine underline-offset-2 hover:underline">
          ← 返回探测管理
        </Link>
      </div>
      <h1 className="mt-2 flex flex-wrap items-center gap-2 text-[22px] font-semibold tracking-tight">
        {detailData.name}
        <PathBadge type={detailData.path_type} />
        <Badge variant="secondary">{statusText(SCOUT_STATUS_LABEL, detailData.scout_status) ?? detailData.scout_status}</Badge>
        {detailData.schedule_enabled !== null && (
          <Badge variant={detailData.schedule_enabled ? 'secondary' : 'outline'}>{detailData.schedule_enabled ? '定时已启用' : '定时已停用'}</Badge>
        )}
        {detailData.running && <Badge className="bg-pine-soft text-pine">运行中</Badge>}
      </h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-3">
        {detailData.scout_id}
        {detailData.version ? ` · 激活版本 v${detailData.version.version_num}${detailData.version.version_tag ? ` · ${detailData.version.version_tag}` : ''}` : ' · 没有激活版本（草稿）'}
        {detailData.next_run_at ? ` · 下次计划 ${formatBeijing(detailData.next_run_at)} 北京时间` : ''}
        {` · 累计发现 ${detailData.discovered_count} 条`}
      </p>

      {(saved || created) && (
        <div role="status" className="mb-3 rounded-lg border border-pine bg-pine-soft px-3.5 py-2.5 text-[13px] text-pine">
          {created ? '探测已创建。' : `已保存为新版本 v${saved}；旧版本保留在下方版本列表。`}
        </div>
      )}

      <WorkbenchNotice capability={capability.data!} />
      <CapabilityNotice capability={capability.data!} />

      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={!writable || actions.toggle.isPending || actions.run.isPending}
          title={writableTitle}
          onClick={() => actions.toggle.mutate(enabled ? 'draft' : 'enabled')}
        >
          {actions.toggle.isPending ? '处理中…' : enabled ? '停用 Scout' : '启用 Scout'}
        </Button>
        <Button variant="outline" size="sm" disabled={!writable || actions.toggle.isPending || actions.run.isPending} title={writableTitle} onClick={() => actions.runNow(false)}>
          {actions.run.isPending ? '提交中…' : (
            <>
              <Play aria-hidden /> 立即运行
            </>
          )}
        </Button>
        <Button variant="ghost" size="sm" nativeButton={false} disabled={!writable} title={writableTitle} render={<Link to={{ pathname: `/scouts/${detailData.scout_id}/edit`, search: withMode(mode) }} />}>
          <Settings2 aria-hidden /> 编辑配置
        </Button>
        <ScoutOpportunityLink mode={mode} scoutId={detailData.scout_id} variant="button" />
        <span className="ml-auto flex items-center gap-1.5 text-xs text-ink-2">
          <label htmlFor="detail-operator">操作人</label>
          <Input id="detail-operator" className="h-7 w-36" value={operator} onChange={(e) => setOperator(e.target.value)} aria-label="操作人" maxLength={100} placeholder="写入审计记录" />
        </span>
      </div>
      {actions.acceptedRunId && (
        <p className="mb-3 text-[13px] text-pine" role="status">
          已受理运行 {actions.acceptedRunId} · 这是异步任务，结果以下方运行历史为准，界面不显示为成功。
        </p>
      )}
      {(toggleError || actions.run.error) && (
        <div className="mb-3 max-w-lg">
          <ErrorCard
            error={toggleError ?? actions.run.error}
            onRetry={() => (toggleError ? actions.toggle.mutate(enabled ? 'draft' : 'enabled') : actions.runNow(isNetworkError(actions.run.error)))}
            title={toggleError ? '启停操作失败' : isRunInProgress(actions.run.error) ? '已有运行进行中' : '立即运行失败'}
          />
        </div>
      )}

      <section className="mt-4">
        <h2 className="mb-2 text-[15px] font-semibold">版本</h2>
        {versions.length === 0 ? (
          <EmptyCard title="没有版本记录" />
        ) : (
          <div className="overflow-x-auto rounded-lg border border-border bg-white px-4">
            <table className="w-full text-[13px]">
              <thead>
                <tr>
                  <th scope="col" className={th}>版本</th>
                  <th scope="col" className={th}>变更说明</th>
                  <th scope="col" className={th}>运行次数</th>
                  <th scope="col" className={th}>创建时间</th>
                  <th scope="col" className={th}>状态</th>
                </tr>
              </thead>
              <tbody>
                {versions.map((version) => (
                  <tr key={version.version_id}>
                    <td className={td}>
                      v{version.version_num}
                      {version.version_tag && <span className="ml-1 text-xs text-ink-3">{version.version_tag}</span>}
                    </td>
                    <td className={td}>{version.change_note}</td>
                    <td className={td}>{version.run_count}</td>
                    <td className={`${td} whitespace-nowrap`}>{formatBeijing(version.created_at)} 北京时间</td>
                    <td className={td}>{version.version_id === detailData.active_version_id ? <Badge className="bg-pine-soft text-pine">激活</Badge> : <span className="text-ink-3">历史</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="mt-4">
        <h2 className="mb-2 text-[15px] font-semibold">定时配置</h2>
        {schedule === null ? (
          <EmptyCard title="没有定时配置">Scout 启用后可在下方保存定时计划；仅保存计划不等于已运行。</EmptyCard>
        ) : (
          <div className="max-w-2xl rounded-lg border border-border bg-white px-4 py-3 text-[13px]">
            <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5">
              <dt className="text-ink-2">定时启用</dt>
              <dd>{schedule.enabled ? '是' : '否'}</dd>
              <dt className="text-ink-2">调度状态</dt>
              <dd>{statusText(SCHEDULE_STATE_LABEL, schedule.state) ?? schedule.state}</dd>
              <dt className="text-ink-2">时区 / 运行方式</dt>
              <dd>
                {schedule.timezone} · {FREQUENCY_LABEL[schedule.frequency]}
                {schedule.frequency === 'interval' ? ` · 每 ${schedule.interval_minutes ?? '未知'} 分钟` : ` · ${schedule.daily_at ?? '时间未知'}`}
              </dd>
              <dt className="text-ink-2">预算 / 分页</dt>
              <dd>单次请求 {schedule.budget_requests} · 分页 {schedule.page_size}</dd>
              <dt className="text-ink-2">下次计划</dt>
              <dd>{schedule.next_run_at ? `${formatBeijing(schedule.next_run_at)} 北京时间` : <Unknown />}</dd>
              <dt className="text-ink-2">最近更新</dt>
              <dd>{formatBeijing(schedule.updated_at)} 北京时间 · {schedule.updated_by || '操作人未知'}</dd>
            </dl>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={!writable || pauseResume.isPending}
                title={writableTitle}
                onClick={() => pauseResume.mutate({ action: schedule.enabled ? 'pause' : 'resume', operator })}
              >
                {pauseResume.isPending ? '处理中…' : schedule.enabled ? '暂停定时' : '恢复定时'}
              </Button>
              <p className="text-xs text-ink-3">暂停 / 恢复与 Scout 启停分开；操作人取上方输入框。</p>
            </div>
            {pauseResume.error && (
              <div className="mt-2 max-w-lg"><ErrorCard error={pauseResume.error} title="定时暂停 / 恢复失败" /></div>
            )}
            <div className="mt-3">
              <Button variant="ghost" size="sm" className="text-pine" aria-expanded={scheduleOpen} onClick={() => setScheduleOpen((prev) => !prev)}>
                <ChevronDown className={scheduleOpen ? 'rotate-180' : ''} aria-hidden /> 修改定时配置
              </Button>
                {scheduleConflict && (
                  <div role="alert" className="mb-3 rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
                    <p className="font-medium">配置已被其他人更新（版本冲突），本次修改没有保存。</p>
                    <Button
                      variant="outline"
                      size="sm"
                      className="mt-2"
                      onClick={() => {
                        scheduleEdit.reset()
                        void detail.refetch()
                      }}
                    >
                      <RefreshCw /> 刷新查看最新配置
                    </Button>
                  </div>
                )}
                {scheduleEdit.error && !scheduleConflict ? <ErrorCard error={scheduleEdit.error} title="定时配置保存失败" /> : null}
                {scheduleOpen && (
                  <ScheduleForm
                    key={`${detail.dataUpdatedAt}-${schedule.enabled}-${schedule.next_run_at ?? ''}`}
                    initial={scheduleDraftFromView(schedule, operator)}
                    submitting={scheduleEdit.isPending}
                    submitError={null}
                    writable={writable}
                    onSubmit={(next) =>
                      scheduleEdit.mutate(
                        { ...next, operator: next.operator || operator },
                        { onSuccess: (result) => setOperator(result.data.updated_by || next.operator) },
                      )
                    }
                  />
                )}
              </div>
          </div>
        )}
        {schedule === null && writable && (
          <div className="mt-2 max-w-2xl">
            <Button variant="ghost" size="sm" className="text-pine" aria-expanded={firstScheduleOpen} onClick={() => setFirstScheduleOpen((prev) => !prev)}>
              <ChevronDown className={firstScheduleOpen ? 'rotate-180' : ''} aria-hidden /> 首次配置定时
            </Button>
            <div className="mt-3">
              {scheduleConflict && (
                <div role="alert" className="mb-3 rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
                  <p className="font-medium">配置已被其他人更新（版本冲突），本次修改没有保存。</p>
                  <Button variant="outline" size="sm" className="mt-2" onClick={() => { scheduleEdit.reset(); void detail.refetch() }}>
                    <RefreshCw /> 刷新查看最新配置
                  </Button>
                </div>
              )}
              {firstScheduleOpen && (
                <ScheduleForm
                  key={`first-${detail.dataUpdatedAt}`}
                  initial={{ timezone: 'Asia/Shanghai', frequency: 'daily', interval_minutes: null, daily_at: '09:30', budget_requests: 20, page_size: 100, operator }}
                  submitting={scheduleEdit.isPending}
                  submitError={null}
                  writable={writable}
                  onSubmit={(next) => scheduleEdit.mutate({ ...next, operator: next.operator || operator })}
                />
              )}
            </div>
          </div>
        )}
      </section>

      <section className="mt-4">
        <h2 className="mb-2 text-[15px] font-semibold">运行历史 · 采集运行</h2>
        <QueryState query={runs} label="采集运行历史" skeleton={<div className="h-32 rounded-lg border border-border bg-white" aria-hidden />}>
          {(env) => {
            const runs = env.data.items
            return runs.length === 0 ? (
              <EmptyCard title="还没有采集运行记录">手动或定时执行后在这里出现；异步结果以这里的记录为准。</EmptyCard>
            ) : (
              <>
                {runs.some((run) => isRunActive(run.status)) && (
                  <p className="mb-2 text-xs text-ink-2" role="status">有排队中或运行中的执行，正在自动刷新（每 3 秒）。</p>
                )}
                <div className="overflow-x-auto rounded-lg border border-border bg-white px-4">
                  <table className="w-full text-[13px]">
                    <thead>
                      <tr>
                        <th scope="col" className={th}>运行</th>
                        <th scope="col" className={th}>触发</th>
                        <th scope="col" className={th}>状态</th>
                        <th scope="col" className={th}>条目</th>
                        <th scope="col" className={th}>失败摘要</th>
                        <th scope="col" className={th}>开始时间</th>
                        <th scope="col" className={th}>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {runs.map((run) => (
                        <>
                          <tr key={run.run_id} className={run.status === 'failed' ? 'text-brick' : ''}>
                            <td className={`${td} font-mono text-xs`}>
                              {run.run_id}
                              {run.retry_of_run_id && <span className="block text-xs">重试自 {run.retry_of_run_id}</span>}
                            </td>
                            <td className={td}>{statusText(TRIGGER_LABEL, run.trigger_kind) ?? run.trigger_kind}</td>
                            <td className={td}>{statusText(RUN_STATUS_LABEL, run.status) ?? run.status}</td>
                            <td className={td}>{run.item_count}</td>
                            <td className={`${td} max-w-[14rem] break-words`}>{run.error ?? '—'}</td>
                            <td className={`${td} whitespace-nowrap`}>{run.started_at ? formatBeijing(run.started_at) : <Unknown />}</td>
                            <td className={td}>{runActionButton(run.run_id, run.status, 'collection')}</td>
                          </tr>
                          {selectedRun === run.run_id && <CollectionRunExpand key={`${run.run_id}-expand`} mode={mode} runId={run.run_id} />}
                        </>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )
          }}
        </QueryState>
      </section>

      <section className="mt-4">
        <h2 className="mb-2 text-[15px] font-semibold">运行历史 · 定时增量</h2>
        <QueryState query={scheduleRuns} label="定时增量历史" skeleton={<div className="h-24 rounded-lg border border-border bg-white" aria-hidden />}>
          {(env) => {
            const increments = env.data.items
            return increments.length === 0 ? (
              <EmptyCard title="还没有定时增量记录">
                到期的定时计划会在这里出现；仅保存计划不产生记录。回放工作台的增量按承诺整体阻断（status=blocked），这是真实结果。
              </EmptyCard>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-border bg-white px-4">
                <table className="w-full text-[13px]">
                  <thead>
                    <tr>
                      <th scope="col" className={th}>增量</th>
                      <th scope="col" className={th}>计划时点</th>
                      <th scope="col" className={th}>状态</th>
                      <th scope="col" className={th}>请求</th>
                      <th scope="col" className={th}>说明 / 失败</th>
                      <th scope="col" className={th}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {increments.map((run) => (
                      <>
                        <tr key={run.run_id} className={run.status === 'failed' ? 'text-brick' : ''}>
                          <td className={`${td} font-mono text-xs`}>
                            {run.run_id}
                            {run.retry_of && <span className="block text-xs">重试自 {run.retry_of}</span>}
                          </td>
                          <td className={`${td} whitespace-nowrap`}>{formatBeijing(run.planned_for)} 北京时间</td>
                          <td className={td}>{statusText(RUN_STATUS_LABEL, run.status) ?? run.status}</td>
                          <td className={td}>{run.requests}</td>
                          <td className={`${td} max-w-[16rem] break-words`}>
                            {run.note || '—'}
                            {run.failure.failed_steps > 0 && <span className="block text-brick">{run.failure.failed_steps} 步失败{run.failure.sources.length > 0 ? `：${run.failure.sources.join('、')}` : ''}</span>}
                          </td>
                          <td className={td}>{runActionButton(run.run_id, run.status, 'increment')}</td>
                        </tr>
                        {selectedRun === run.run_id && <IncrementRunExpand key={`${run.run_id}-expand`} mode={mode} runId={run.run_id} />}
                      </>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          }}
        </QueryState>
        <p className="mt-2 text-xs text-ink-3">
          失败与阻断的重试按意图携带 Idempotency-Key：网络类失败的重送复用同一 key，服务已处理的失败重试是新 key；采集运行沿用原版本与输入，增量只重做失败步骤。
        </p>
      </section>
    </>
  )
}
