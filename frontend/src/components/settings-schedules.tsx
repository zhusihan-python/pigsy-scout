// M9 系统设置 · 区块 3：探测调度汇总与 M4 操作复用（对齐 M9-A SettingsSchedulesBlock 契约）。
import { useState } from 'react'
import { Link } from 'react-router'
import { ExternalLink, Pause, Play, RefreshCw, SlidersHorizontal } from 'lucide-react'
import {
  FREQUENCY_LABEL,
  RUN_STATUS_LABEL,
  SCHEDULE_FRESHNESS_LABEL,
  SCHEDULE_STATE_LABEL,
  SCHEDULER_STATE_LABEL,
  SCOUT_STATUS_LABEL,
  asScheduleView,
  isConflict,
  isWriteRejected,
  labelOf,
  scheduleDraftFromView,
  scoutFromSettingsPath,
  statusText,
  toPathType,
  type DataMode,
  type ScheduleDraft,
  type SettingsScheduleItem,
  type SettingsSchedulesBlock,
} from '@/api'
import { PathBadge } from '@/components/badges'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { ScheduleForm } from '@/components/scout-form'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useSaveSchedule, useSchedulePauseResume } from '@/hooks'
import { formatBeijing } from '@/lib/utils'

function defaultScheduleDraft(operator: string): ScheduleDraft {
  return {
    timezone: 'Asia/Shanghai',
    frequency: 'interval',
    interval_minutes: 60,
    daily_at: null,
    budget_requests: 10,
    page_size: 50,
    operator,
  }
}

function scheduleRuleText(item: SettingsScheduleItem): string {
  const s = item.schedule
  if (!s) return '未配置定时计划'
  const freq = statusText(FREQUENCY_LABEL, s.frequency) ?? s.frequency
  const cadence = s.frequency === 'daily' ? `每天 ${s.daily_at ?? '—'}` : `每 ${s.interval_minutes ?? '—'} 分钟`
  return `${freq} · ${cadence}（${s.timezone}）· 预算 ${s.budget_requests} / 分页 ${s.page_size}`
}

function recentRunSummary(item: SettingsScheduleItem): string {
  if (item.last_schedule_run) {
    const r = item.last_schedule_run
    const st = statusText(RUN_STATUS_LABEL, r.status) ?? r.status
    const when = r.finished_at ? formatBeijing(r.finished_at) : formatBeijing(r.started_at)
    return `定时增量：${st} · ${when}${r.note ? `（${r.note}）` : ''}`
  }
  if (item.last_collection_run) {
    const r = item.last_collection_run
    const st = statusText(RUN_STATUS_LABEL, r.status) ?? r.status
    const when = r.finished_at ? formatBeijing(r.finished_at) : formatBeijing(r.created_at)
    return `采集运行：${st} · ${when} · ${r.item_count} 条`
  }
  return '暂无运行记录'
}

export function SettingsSchedulesSection({
  mode,
  writable,
  fromSearch,
  schedulesBlock,
  expandedScoutId,
  onToggleExpand,
  onRefreshSummary,
}: {
  mode: DataMode
  writable: boolean
  fromSearch: string
  schedulesBlock: SettingsSchedulesBlock
  expandedScoutId: string | undefined
  onToggleExpand: (scoutId: string) => void
  onRefreshSummary: () => void
}) {
  const [operator, setOperator] = useState('')
  const hasOperator = operator.trim().length > 0
  const { scheduler, items } = schedulesBlock

  return (
    <section id="section-schedules" aria-labelledby="heading-schedules" className="scroll-mt-16">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="heading-schedules" className="text-base font-semibold tracking-tight">
            探测调度汇总
          </h2>
          <p className="mt-0.5 text-xs text-ink-2">
            计划启用、实际运行与数据新鲜度分开展示；复用 M4 调度保存、暂停与恢复接口，不触发即时探测或调度 tick。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Badge variant={scheduler.state === 'running' ? 'secondary' : 'outline'}>
            调度器：{labelOf(SCHEDULER_STATE_LABEL, scheduler.state)}
          </Badge>
          {scheduler.interval_seconds !== null && (
            <span className="text-ink-3">轮询周期 {scheduler.interval_seconds} 秒</span>
          )}
          {scheduler.last_tick_at && (
            <span className="text-ink-3">上次 tick {formatBeijing(scheduler.last_tick_at)} 北京时间</span>
          )}
        </div>
      </div>

      {scheduler.note && <p className="mt-1 text-xs text-ink-3">{scheduler.note}</p>}

      {scheduler.last_error && (
        <div role="alert" className="mt-2.5 rounded-lg border border-brick bg-brick-soft px-3.5 py-2 text-xs text-brick">
          调度器最近异常：{scheduler.last_error}
        </div>
      )}

      {writable && items.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-2.5 rounded-lg border border-border bg-white px-3.5 py-2.5 text-xs">
          <label htmlFor="settings-schedule-operator" className="font-medium text-ink-2">
            调度操作人（暂停 / 恢复写入审计，必填）
          </label>
          <Input
            id="settings-schedule-operator"
            className="h-7 max-w-[12rem] text-xs"
            placeholder="例如：ops-alice"
            value={operator}
            maxLength={100}
            onChange={(e) => setOperator(e.target.value)}
          />
          {!hasOperator && <span className="text-ink-3">填写操作人后可直接暂停或恢复定时计划。</span>}
        </div>
      )}

      {items.length === 0 ? (
        <div className="mt-3">
          <EmptyCard title="暂无 Scout 调度记录">
            尚未创建探测流程或当前工作台没有 Scout。前往探测管理新建后再配置定时计划。
          </EmptyCard>
        </div>
      ) : (
        <div className="mt-3 space-y-2.5">
          {items.map((item) => (
            <ScheduleRowCard
              key={item.scout_id}
              item={item}
              mode={mode}
              writable={writable}
              fromSearch={fromSearch}
              operator={operator}
              expanded={expandedScoutId === item.scout_id}
              onToggleExpand={() => onToggleExpand(item.scout_id)}
              onRefreshSummary={onRefreshSummary}
            />
          ))}
        </div>
      )}
    </section>
  )
}

function ScheduleRowCard({
  item,
  mode,
  writable,
  fromSearch,
  operator,
  expanded,
  onToggleExpand,
  onRefreshSummary,
}: {
  item: SettingsScheduleItem
  mode: DataMode
  writable: boolean
  fromSearch: string
  operator: string
  expanded: boolean
  onToggleExpand: () => void
  onRefreshSummary: () => void
}) {
  const saveSchedule = useSaveSchedule(mode, item.scout_id)
  const pauseResume = useSchedulePauseResume(mode, item.scout_id)
  const [feedback, setFeedback] = useState<string | null>(null)
  const hasOperator = operator.trim().length > 0
  const conflict = saveSchedule.error && isConflict(saveSchedule.error)
  const scheduleView = asScheduleView(item.schedule)
  const canPause = writable && item.m4_actions.can_pause && hasOperator && !pauseResume.isPending
  const canResume = writable && item.m4_actions.can_resume && hasOperator && !pauseResume.isPending
  const canEdit = writable && item.m4_actions.can_edit_schedule

  const pauseTitle = !writable
    ? '当前实例为只读，未开放写入'
    : !item.m4_actions.can_pause
      ? '当前状态不可暂停'
      : !hasOperator
        ? '请先填写上方调度操作人'
        : undefined
  const resumeTitle = !writable
    ? '当前实例为只读，未开放写入'
    : !item.m4_actions.can_resume
      ? '当前状态不可恢复'
      : !hasOperator
        ? '请先填写上方调度操作人'
        : undefined

  return (
    <article className="rounded-lg border border-border bg-white p-3.5 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-1.5">
            <PathBadge type={toPathType(item.path_type)} />
            <Link
              to={scoutFromSettingsPath(item.scout_id, mode, fromSearch)}
              className="text-sm font-semibold text-ink underline-offset-2 hover:text-pine hover:underline"
            >
              {item.name}
            </Link>
            <Badge variant="secondary">Scout：{statusText(SCOUT_STATUS_LABEL, item.scout_status) ?? item.scout_status}</Badge>
            <Badge variant={item.schedule_enabled ? 'secondary' : 'outline'}>
              计划：{!item.schedule_configured ? '未配置' : item.schedule_enabled ? '已启用' : '已停用'}
            </Badge>
            <Badge className={item.actually_running ? 'bg-pine-soft text-pine' : 'bg-muted text-ink-2'}>
              实际运行：{item.actually_running ? '运行中' : '空闲'}
            </Badge>
            {item.schedule_state && (
              <Badge variant="outline">
                调度状态：{statusText(SCHEDULE_STATE_LABEL, item.schedule_state) ?? item.schedule_state}
              </Badge>
            )}
          </div>
          <p className="mt-1 text-ink-3">
            <span className="font-mono">{item.scout_id}</span>
            {item.version ? ` · v${item.version.version_num}（${item.version.version_tag}）` : ''}
            {item.source_name ? ` · 来源：${item.source_name}` : item.source_id ? ` · 来源：${item.source_id}` : ''}
            {item.backlog_videos > 0 ? ` · 待处理视频积压 ${item.backlog_videos}` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {item.schedule_configured &&
            (item.schedule_enabled ? (
              <Button
                variant="outline"
                size="xs"
                disabled={!canPause}
                title={pauseTitle}
                onClick={() => {
                  setFeedback(null)
                  pauseResume.mutate(
                    { action: 'pause', operator: operator.trim() },
                    { onSuccess: () => setFeedback('已暂停该 Scout 的定时计划。') },
                  )
                }}
              >
                <Pause className="size-3" aria-hidden /> {pauseResume.isPending ? '提交中…' : '暂停计划'}
              </Button>
            ) : (
              <Button
                variant="outline"
                size="xs"
                disabled={!canResume}
                title={resumeTitle}
                onClick={() => {
                  setFeedback(null)
                  pauseResume.mutate(
                    { action: 'resume', operator: operator.trim() },
                    { onSuccess: () => setFeedback('已恢复该 Scout 的定时计划。') },
                  )
                }}
              >
                <Play className="size-3" aria-hidden /> {pauseResume.isPending ? '提交中…' : '恢复计划'}
              </Button>
            ))}
          <Button variant="outline" size="xs" aria-expanded={expanded} onClick={onToggleExpand}>
            <SlidersHorizontal className="size-3" aria-hidden />{' '}
            {expanded ? '收起调度配置' : item.schedule_configured ? '编辑调度' : '配置调度'}
          </Button>
          <Link
            to={scoutFromSettingsPath(item.scout_id, mode, fromSearch)}
            className={buttonVariants({ variant: 'outline', size: 'xs' })}
          >
            打开 Scout <ExternalLink className="size-3" aria-hidden />
          </Link>
        </div>
      </div>

      <dl className="mt-2.5 grid gap-2 border-t border-border pt-2.5 sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <dt className="text-ink-3">定时规则</dt>
          <dd className="mt-0.5 text-ink-2">{scheduleRuleText(item)}</dd>
        </div>
        <div>
          <dt className="text-ink-3">下次计划运行</dt>
          <dd className="mt-0.5 text-ink-2">
            {item.next_run_at ? `${formatBeijing(item.next_run_at)} 北京时间` : '暂无计划时刻'}
          </dd>
        </div>
        <div>
          <dt className="text-ink-3">近期运行结果</dt>
          <dd className="mt-0.5 text-ink-2">{recentRunSummary(item)}</dd>
        </div>
        <div>
          <dt className="text-ink-3">数据新鲜度</dt>
          <dd className="mt-0.5 text-ink-2">
            {labelOf(SCHEDULE_FRESHNESS_LABEL, item.freshness_status)}
            {item.latest_succeeded_at ? ` · ${formatBeijing(item.latest_succeeded_at)}` : ''}
          </dd>
        </div>
      </dl>

      {item.anomalies.length > 0 && (
        <ul className="mt-2 space-y-1">
          {item.anomalies.map((an, idx) => (
            <li
              key={`${an.code}-${idx}`}
              className={`rounded border px-2.5 py-1 ${
                an.severity === 'error'
                  ? 'border-brick bg-brick-soft text-brick'
                  : 'border-amber bg-amber-soft text-amber'
              }`}
            >
              异常提示（{an.code}）：{an.message}
            </li>
          ))}
        </ul>
      )}

      {feedback && (
        <p role="status" className="mt-2 rounded border border-pine bg-pine-soft px-2.5 py-1.5 text-pine">
          {feedback}
        </p>
      )}

      {pauseResume.error && (
        <div className="mt-2">
          <ErrorCard
            error={pauseResume.error}
            title={isWriteRejected(pauseResume.error) ? '写入被拒绝' : '定时状态更新失败'}
          />
        </div>
      )}

      {expanded && (
        <div className="mt-3 border-t border-border pt-3">
          {writable && !item.m4_actions.can_edit_schedule && (
            <p className="mb-2.5 rounded border border-border bg-page px-2.5 py-1.5 text-ink-2">
              该 Scout 尚未启用（草稿状态），按 M4 契约须先在 Scout 详情页启用后才能编辑定时计划。
            </p>
          )}
          {!item.schedule_configured && canEdit && (
            <p className="mb-2.5 text-ink-3">
              提示：首次保存定时配置默认处于停用状态，保存后如需定时运行请点击「恢复计划」。
            </p>
          )}
          {conflict && (
            <div role="alert" className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber bg-amber-soft px-3 py-2 text-amber">
              <span>定时配置已被其他操作更新（409 冲突），当前表单内容已保留。刷新后请核对最新计划再提交。</span>
              <Button variant="outline" size="xs" onClick={onRefreshSummary}>
                <RefreshCw className="size-3" aria-hidden /> 刷新最新配置
              </Button>
            </div>
          )}
          <ScheduleForm
            key={`${item.scout_id}-${scheduleView?.updated_at ?? 'new'}`}
            initial={scheduleView ? scheduleDraftFromView(scheduleView, operator) : defaultScheduleDraft(operator)}
            submitting={saveSchedule.isPending}
            submitError={conflict ? null : saveSchedule.error}
            writable={canEdit}
            onSubmit={(draft) => {
              setFeedback(null)
              saveSchedule.mutate(draft, {
                onSuccess: () => {
                  setFeedback('定时配置已保存；仅影响后续计划，未触发即时采集。')
                },
              })
            }}
          />
        </div>
      )}
    </article>
  )
}
