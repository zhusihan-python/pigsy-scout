import { Fragment } from 'react'
import { Link } from 'react-router'
import { ArrowUpRight, X } from 'lucide-react'
import {
  ANALYTICS_DATA_CLASSES,
  ANALYTICS_DATA_CLASS_LABEL,
  ANALYTICS_REALTIME_BOUNDARY_NOTE,
  PATH_TYPES,
  REVENUE_SCOPES,
  REVENUE_SCOPE_LABEL,
  SCOUT_PARAM,
  analyticsOpportunitiesPath,
  analyticsProjectPath,
  analyticsScoutPath,
  dataClassLabel,
  formatAmount,
  formatSignedVariance,
  hasWorkbenchFilters,
  isoToBeijingInput,
  pathShortLabel,
  projectStageText,
  recomputeRate,
  revenueScopeLabel,
  scoutStatusText,
  varianceDirection,
  type AdminAnalyticsData,
  type CollectionRunCounts,
  type DataMode,
  type ProjectVarianceItem,
  type ScheduleRunCounts,
  type ScoutEfficacyItem,
  type ValidationProgressCounts,
  type WorkbenchAnalyticsQuery,
} from '@/api'
import { RUN_LABEL } from '@/api/real-view'
import { DataNotice } from '@/components/data-notice'
import { EmptyCard } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { beijingToIso, formatBeijing } from '@/lib/utils'

const PANEL = 'rounded-lg border border-border bg-white px-4 py-3.5'
const SELECT_CLS =
  'h-8 w-full rounded-md border border-border bg-white px-2.5 text-[13px] text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine sm:w-auto sm:min-w-[9.5rem]'
const INPUT_CLS =
  'h-8 w-full rounded-md border border-border bg-white px-2 text-[12px] text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine sm:w-auto'
const LINK_CLS =
  'inline-flex items-center gap-0.5 rounded text-pine underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine'

interface WorkbenchAnalyticsProps {
  mode: DataMode
  data: AdminAnalyticsData
  filters: WorkbenchAnalyticsQuery
  onPatchFilters: (patch: Record<string, string | undefined>) => void
}

function timeRangeLabel(tr: AdminAnalyticsData['time_range']): string {
  if (tr.mode === 'window') {
    const fromText = tr.window_from ? formatBeijing(tr.window_from) : '最早记录'
    const toText = tr.window_to ? formatBeijing(tr.window_to) : formatBeijing(tr.as_of)
    return `自定义窗口：${fromText} 至 ${toText}（北京时间）`
  }
  return `全量历史（截至 ${formatBeijing(tr.as_of)} 北京时间）`
}

function ValidationProgressText({ v }: { v: ValidationProgressCounts }) {
  const inProgressDetail: string[] = []
  if (v.unconfirmed > 0) inProgressDetail.push(`待确认 ${v.unconfirmed}`)
  if (v.confirmed_awaiting_quote > 0) inProgressDetail.push(`待报价 ${v.confirmed_awaiting_quote}`)
  if (v.confirmed_no_valid_quote > 0) inProgressDetail.push(`无有效报价 ${v.confirmed_no_valid_quote}`)
  if (v.quoted_only > 0) inProgressDetail.push(`仅报价 ${v.quoted_only}`)
  return (
    <span className="tabular-nums">
      未建任务 {v.no_task} · 验证中 {v.in_progress}
      {inProgressDetail.length > 0 ? `（${inProgressDetail.join(' / ')}）` : ''} · 已推进 {v.advanced} · 已淘汰 {v.rejected} · 超时 {v.expired}
      {v.withdrawn > 0 ? ` · 撤回 ${v.withdrawn}` : ''} · 实时已确认 {v.buyer_confirmed_live}
    </span>
  )
}

function RunCountsCell({ runs, scheduleRuns }: { runs: CollectionRunCounts; scheduleRuns: ScheduleRunCounts }) {
  const rate = recomputeRate(runs.success_rate)
  return (
    <div className="tabular-nums">
      <div className="font-semibold">{runs.total} 次</div>
      <div className="text-xs text-ink-2">
        成功 <span className="text-pine">{runs.succeeded}</span> / 失败 <span className="text-brick">{runs.failed}</span>
        {runs.blocked > 0 ? ` / 阻塞 ${runs.blocked}` : ''}
        {runs.in_progress > 0 ? ` / 进行中 ${runs.in_progress}` : ''}
        {runs.retried > 0 ? ` / 重试 ${runs.retried}` : ''}
      </div>
      <div className="text-[11px] text-ink-3">成功率 {rate.summary}</div>
      {scheduleRuns.total > 0 && (
        <div className="mt-0.5 text-[11px] text-ink-3">
          定时增量 {scheduleRuns.total} 次（成功 {scheduleRuns.succeeded} / 失败 {scheduleRuns.failed}
          {scheduleRuns.partial > 0 ? ` / 部分 ${scheduleRuns.partial}` : ''}
          {scheduleRuns.blocked > 0 ? ` / 阻塞 ${scheduleRuns.blocked}` : ''}）
        </div>
      )}
    </div>
  )
}

function OpportunityTraceChips({
  mode,
  ids,
  total,
  truncated,
  sharedIds,
}: {
  mode: DataMode
  ids: string[]
  total: number
  truncated: boolean
  sharedIds: string[]
}) {
  if (ids.length === 0 && sharedIds.length === 0) return null
  return (
    <div className="mt-1 space-y-1">
      {ids.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          {ids.slice(0, 3).map((oppId) => (
            <Link
              key={oppId}
              to={analyticsOpportunitiesPath(mode, { selected: oppId })}
              className="rounded bg-page px-1.5 py-0.5 font-mono text-[11px] text-pine underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
              aria-label={`核对商机 ${oppId}`}
            >
              {oppId}
            </Link>
          ))}
          {(total > 3 || truncated) && <span className="text-[11px] text-ink-3 tabular-nums">共 {total} 条</span>}
        </div>
      )}
      {sharedIds.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 text-[11px] text-ink-3">
          <span>跨 Scout 共有：</span>
          {sharedIds.slice(0, 2).map((oppId) => (
            <Link
              key={oppId}
              to={analyticsOpportunitiesPath(mode, { selected: oppId })}
              className="rounded bg-amber-soft px-1.5 py-0.5 font-mono text-amber underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
              aria-label={`核对跨 Scout 共有商机 ${oppId}`}
            >
              {oppId}
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

function ScoutPerformanceBlock({
  mode,
  data,
  timeRange,
  filtered,
  onClearFilters,
}: {
  mode: DataMode
  data: AdminAnalyticsData['scouts']
  timeRange: AdminAnalyticsData['time_range']
  filtered: boolean
  onClearFilters: () => void
}) {
  const { summary, items } = data
  const runRate = recomputeRate(summary.runs.success_rate)

  return (
    <section id="section-scouts" aria-labelledby="heading-scouts" className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id="heading-scouts" className="text-base font-semibold">Scout 效能</h2>
          <p className="mt-0.5 text-xs text-ink-2">
            严格区分运行次数（次）与去重商机数（条）；时间范围：{timeRangeLabel(timeRange)}。实时验证进度不得替代冻结成熟率。
          </p>
        </div>
        <span className="text-xs text-ink-2 tabular-nums">
          有运行 Scout {summary.scouts_with_runs}/{summary.total_scouts}
        </span>
      </div>

      {/* 汇总摘要：采集运行、定时增量与去重商机严格分列 */}
      <dl className="mt-3 grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3 lg:grid-cols-6">
        <div className="rounded-md bg-page px-3 py-2">
          <dt className="text-ink-2">统计 Scout 数</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums">{summary.total_scouts} 个</dd>
        </div>
        <div className="rounded-md bg-page px-3 py-2">
          <dt className="text-ink-2">采集运行次数</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums">{summary.runs.total} 次</dd>
          <dd className="text-[11px] text-ink-3 tabular-nums">
            成功率 {runRate.summary}
          </dd>
        </div>
        <div className="rounded-md bg-page px-3 py-2">
          <dt className="text-ink-2">运行成功 / 失败</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums">
            <span className="text-pine">{summary.runs.succeeded}</span> / <span className="text-brick">{summary.runs.failed}</span> 次
          </dd>
          <dd className="text-[11px] text-ink-3 tabular-nums">
            阻塞 {summary.runs.blocked} · 重试 {summary.runs.retried}
          </dd>
        </div>
        <div className="rounded-md bg-page px-3 py-2">
          <dt className="text-ink-2">定时增量运行</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums">{summary.schedule_runs.total} 次</dd>
          <dd className="text-[11px] text-ink-3 tabular-nums">
            成功 {summary.schedule_runs.succeeded} / 失败 {summary.schedule_runs.failed}
          </dd>
        </div>
        <div className="rounded-md bg-page px-3 py-2">
          <dt className="text-ink-2">去重商机数</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums">{summary.deduplicated_opportunities} 条</dd>
          <dd className="text-[11px] text-ink-3 tabular-nums">按首次入池归属</dd>
        </div>
        <div className="rounded-md bg-page px-3 py-2">
          <dt className="text-ink-2">跨 Scout 共有</dt>
          <dd className="mt-0.5 text-lg font-semibold tabular-nums">{summary.cross_scout_shared_opportunities} 条</dd>
          <dd className="text-[11px] text-ink-3 tabular-nums">不重复计入总商机</dd>
        </div>
      </dl>

      <div className="mt-2.5 space-y-1 rounded-md bg-page px-3 py-2 text-xs text-ink-2">
        <p>
          <strong className="font-medium text-ink">实时验证进度（非冻结成熟率）</strong>：共 {summary.validation.total_opportunities} 条 ·{' '}
          <ValidationProgressText v={summary.validation} />
        </p>
        <p className="text-[11px] text-ink-3">跨 Scout 归属规则：{summary.attribution_rule}</p>
      </div>

      {items.length === 0 ? (
        <div className="mt-3">
          <EmptyCard
            title={filtered ? '当前筛选没有匹配的 Scout 效能记录' : '暂无 Scout 运行效能记录'}
            action={filtered ? <Button type="button" variant="outline" size="sm" onClick={onClearFilters}>清除工作台筛选</Button> : undefined}
          >
            {filtered ? '请调整 Scout、版本、路径、数据性质或时间范围筛选后重试。' : '工作台尚无已登记的 Scout 效能数据。'}
          </EmptyCard>
        </div>
      ) : (
        <>
          {/* 桌面表格：按 Scout 汇总行 + 各版本分列子行 */}
          <div className="mt-3 hidden overflow-x-auto rounded-lg border border-border md:block">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Scout 与版本</TableHead>
                  <TableHead className="text-right">运行次数（次）</TableHead>
                  <TableHead className="text-right">去重商机（条）</TableHead>
                  <TableHead>实时验证进度（非成熟率）</TableHead>
                  <TableHead>最近运行与追溯标识</TableHead>
                  <TableHead>核对入口</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.map((item: ScoutEfficacyItem) => (
                  <Fragment key={item.scout_id}>
                    <TableRow className="border-b border-[#e8ebe7] bg-white">
                      <TableCell className="align-top">
                        <Link to={analyticsScoutPath(mode, item.scout_id)} className={`${LINK_CLS} font-semibold`}>
                          {item.name}
                          <ArrowUpRight className="size-3" aria-hidden />
                        </Link>
                        <div className="mt-0.5 text-xs text-ink-2">
                          <span className="font-mono">{item.scout_id}</span> · {pathShortLabel(item.path_type)} · {scoutStatusText(item.scout_status)}
                        </div>
                        {item.data_classes.length > 0 && (
                          <div className="mt-0.5 text-[11px] text-ink-3">
                            {item.data_classes.map((dc) => dataClassLabel(dc)).join(' / ')}
                          </div>
                        )}
                      </TableCell>
                      <TableCell className="align-top text-right whitespace-nowrap">
                        <RunCountsCell runs={item.runs} scheduleRuns={item.schedule_runs} />
                      </TableCell>
                      <TableCell className="align-top text-right whitespace-nowrap tabular-nums">
                        <div className="font-semibold">归属 {item.attributed_opportunities} 条</div>
                        <div className="text-xs text-ink-2">触达 {item.touched_opportunities} 条</div>
                        {item.shared_with_other_scouts > 0 && (
                          <div className="text-[11px] text-amber">跨 Scout 共有 {item.shared_with_other_scouts} 条</div>
                        )}
                      </TableCell>
                      <TableCell className="align-top text-xs text-ink-2">
                        <ValidationProgressText v={item.validation} />
                      </TableCell>
                      <TableCell className="align-top text-xs text-ink-2">
                        <div>
                          {item.runs.latest_run_id ? (
                            <>
                              <span className="font-mono text-ink">{item.runs.latest_run_id}</span>
                              {item.runs.latest_run_status ? ` · ${RUN_LABEL[item.runs.latest_run_status] ?? item.runs.latest_run_status}` : ''}
                            </>
                          ) : (
                            '尚无采集运行'
                          )}
                        </div>
                        {item.runs.latest_run_at && (
                          <div className="mt-0.5 tabular-nums">{formatBeijing(item.runs.latest_run_at)} 北京时间</div>
                        )}
                        <OpportunityTraceChips
                          mode={mode}
                          ids={item.opportunity_ids}
                          total={item.opportunity_ids_total}
                          truncated={item.opportunity_ids_truncated}
                          sharedIds={item.shared_opportunity_ids}
                        />
                      </TableCell>
                      <TableCell className="align-top whitespace-nowrap text-xs">
                        <div className="flex flex-col gap-1">
                          <Link to={analyticsScoutPath(mode, item.scout_id)} className={LINK_CLS}>
                            Scout 详情 <ArrowUpRight className="size-3" aria-hidden />
                          </Link>
                          <Link to={analyticsOpportunitiesPath(mode, { scout_id: item.scout_id })} className={LINK_CLS}>
                            该 Scout 商机 <ArrowUpRight className="size-3" aria-hidden />
                          </Link>
                        </div>
                      </TableCell>
                    </TableRow>
                    {item.versions.map((ver) => (
                      <TableRow
                        key={`${item.scout_id}|${ver.version_id}`}
                        className="border-b border-[#e8ebe7] bg-page/40 text-xs last:border-0"
                      >
                        <TableCell className="align-top pl-6">
                          <div className="flex flex-wrap items-center gap-1.5 font-mono text-ink">
                            <span>↳ {ver.version_tag}</span>
                            {ver.version_id === item.active_version_id && (
                              <Badge className="bg-pine-soft text-[10px] text-pine">启用版本</Badge>
                            )}
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-ink-3">
                            {ver.version_id}
                            {ver.version_num !== null ? ` · v${ver.version_num}` : ''}
                          </div>
                        </TableCell>
                        <TableCell className="align-top text-right whitespace-nowrap">
                          <RunCountsCell runs={ver.runs} scheduleRuns={ver.schedule_runs} />
                        </TableCell>
                        <TableCell className="align-top text-right whitespace-nowrap tabular-nums">
                          <div className="font-medium">归属 {ver.attributed_opportunities} 条</div>
                          <div className="text-[11px] text-ink-2">
                            触达 {ver.touched_opportunities}
                            {ver.shared_with_other_scouts > 0 ? ` · 共有 ${ver.shared_with_other_scouts}` : ''}
                          </div>
                        </TableCell>
                        <TableCell className="align-top text-ink-2">
                          <ValidationProgressText v={ver.validation} />
                        </TableCell>
                        <TableCell className="align-top text-ink-2">
                          {ver.runs.latest_run_id ? (
                            <div>
                              <span className="font-mono text-ink">{ver.runs.latest_run_id}</span>
                              {ver.runs.latest_run_status ? ` · ${RUN_LABEL[ver.runs.latest_run_status] ?? ver.runs.latest_run_status}` : ''}
                            </div>
                          ) : (
                            <span className="text-ink-3">该版本尚无运行</span>
                          )}
                          <OpportunityTraceChips
                            mode={mode}
                            ids={ver.opportunity_ids}
                            total={ver.opportunity_ids_total}
                            truncated={ver.opportunity_ids_truncated}
                            sharedIds={ver.shared_opportunity_ids}
                          />
                        </TableCell>
                        <TableCell className="align-top whitespace-nowrap text-[11px] text-ink-3">
                          {ver.created_at ? formatBeijing(ver.created_at) : '—'}
                        </TableCell>
                      </TableRow>
                    ))}
                  </Fragment>
                ))}
              </TableBody>
            </Table>
          </div>

          {/* 窄屏卡片（与桌面表格同源，含版本拆分与回链） */}
          <ul className="mt-3 grid gap-2.5 md:hidden" aria-label="Scout 效能卡片列表">
            {items.map((item) => (
              <li key={item.scout_id} className="rounded-lg border border-border bg-page/40 p-3 text-xs">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <Link to={analyticsScoutPath(mode, item.scout_id)} className={`${LINK_CLS} text-sm font-semibold`}>
                      {item.name}
                      <ArrowUpRight className="size-3.5" aria-hidden />
                    </Link>
                    <p className="mt-0.5 text-ink-2">
                      <span className="font-mono">{item.scout_id}</span> · {scoutStatusText(item.scout_status)}
                      {item.data_classes.length > 0 ? ` · ${item.data_classes.map((dc) => dataClassLabel(dc)).join('/')}` : ''}
                    </p>
                  </div>
                  <Badge variant="outline">{pathShortLabel(item.path_type)}</Badge>
                </div>
                <dl className="mt-2 grid grid-cols-2 gap-2 tabular-nums">
                  <div className="rounded bg-white px-2 py-1.5">
                    <dt className="text-ink-2">采集运行</dt>
                    <dd className="mt-0.5 font-semibold">
                      {item.runs.total} 次（成功 {item.runs.succeeded} / 失败 {item.runs.failed}）
                    </dd>
                  </div>
                  <div className="rounded bg-white px-2 py-1.5">
                    <dt className="text-ink-2">去重商机</dt>
                    <dd className="mt-0.5 font-semibold">
                      归属 {item.attributed_opportunities} 条（触达 {item.touched_opportunities}）
                    </dd>
                  </div>
                </dl>
                <p className="mt-2 text-ink-2">
                  实时验证进度：<ValidationProgressText v={item.validation} />
                </p>
                {item.runs.latest_run_id && (
                  <p className="mt-1 text-ink-2">
                    最近运行：<span className="font-mono">{item.runs.latest_run_id}</span>
                    {item.runs.latest_run_at ? ` · ${formatBeijing(item.runs.latest_run_at)} 北京时间` : ''}
                  </p>
                )}
                {item.versions.length > 0 && (
                  <ul className="mt-2 space-y-1 border-t border-border pt-2" aria-label={`${item.name} 版本明细`}>
                    {item.versions.map((ver) => (
                      <li key={ver.version_id} className="rounded bg-white px-2 py-1 text-[11px] text-ink-2 tabular-nums">
                        <span className="font-mono font-medium text-ink">{ver.version_tag}</span>（{ver.version_id}）：运行 {ver.runs.total} 次（成功 {ver.runs.succeeded}/失败 {ver.runs.failed}）· 归属 {ver.attributed_opportunities} 条
                      </li>
                    ))}
                  </ul>
                )}
                <OpportunityTraceChips
                  mode={mode}
                  ids={item.opportunity_ids}
                  total={item.opportunity_ids_total}
                  truncated={item.opportunity_ids_truncated}
                  sharedIds={item.shared_opportunity_ids}
                />
                <div className="mt-2 flex flex-wrap gap-3 pt-1">
                  <Link to={analyticsScoutPath(mode, item.scout_id)} className={LINK_CLS}>
                    Scout 详情 <ArrowUpRight className="size-3" aria-hidden />
                  </Link>
                  <Link to={analyticsOpportunitiesPath(mode, { scout_id: item.scout_id })} className={LINK_CLS}>
                    查看该 Scout 商机 <ArrowUpRight className="size-3" aria-hidden />
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

function ComparableRowDetails({ mode, item }: { mode: DataMode; item: ProjectVarianceItem }) {
  const dir = varianceDirection(item.net_variance)
  return (
    <>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-semibold tabular-nums">{formatSignedVariance(item.net_variance, item.currency)}</span>
        <Badge className={dir.badgeClass}>{dir.label}</Badge>
      </div>
      <div className="mt-0.5 text-xs text-ink-2 tabular-nums">
        最新记录 <span className="font-mono">{item.actual_id ?? '—'}</span>
        {item.actual_event_seq !== null ? `（序号 #${item.actual_event_seq}）` : ''}
        {item.actual_recorded_at ? ` · ${formatBeijing(item.actual_recorded_at)} 北京时间` : ''}
        {item.actuals_count > 1 ? ` · 共 ${item.actuals_count} 次登记` : ''}
      </div>
      <div className="mt-1 flex flex-wrap gap-3 text-xs">
        <Link to={analyticsProjectPath(mode, item.project_id)} className={LINK_CLS}>
          核对项目 <ArrowUpRight className="size-3" aria-hidden />
        </Link>
        {item.opportunity_id && (
          <Link to={analyticsOpportunitiesPath(mode, { selected: item.opportunity_id })} className={LINK_CLS}>
            来源商机 <ArrowUpRight className="size-3" aria-hidden />
          </Link>
        )}
        <Link to={analyticsScoutPath(mode, item.scout_id)} className={LINK_CLS}>
          来源 Scout <ArrowUpRight className="size-3" aria-hidden />
        </Link>
      </div>
    </>
  )
}

function ExcludedList({
  mode,
  title,
  emptyText,
  items,
}: {
  mode: DataMode
  title: string
  emptyText: string
  items: ProjectVarianceItem[]
}) {
  return (
    <div className="rounded-lg border border-border bg-page/40 p-3">
      <div className="flex items-baseline justify-between gap-2">
        <h4 className="text-xs font-semibold text-ink">{title}（{items.length}）</h4>
        <span className="text-[11px] text-ink-2">单列不计入可比合计，未知不填零</span>
      </div>
      {items.length === 0 ? (
        <p className="mt-1.5 text-xs text-ink-2">{emptyText}</p>
      ) : (
        <ul className="mt-2 grid gap-2" aria-label={title}>
          {items.map((item) => (
            <li
              key={`${item.project_id}|${item.status}|${item.scope}|${item.period ?? ''}|${item.actual_id ?? ''}`}
              className="rounded-md border border-border bg-white p-2.5 text-xs"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <Link to={analyticsProjectPath(mode, item.project_id)} className={`${LINK_CLS} font-semibold`}>
                    {item.title || item.project_id}
                    <ArrowUpRight className="size-3" aria-hidden />
                  </Link>
                  <p className="mt-0.5 text-ink-2">
                    <span className="font-mono">{item.project_id}</span> · {projectStageText(item.stage, item.stage_label)} · {dataClassLabel(item.data_class)}
                    {item.currency ? ` · ${item.currency}` : ''}
                    {item.period ? ` · ${item.period}` : ''}
                    {` · ${item.scope_label || revenueScopeLabel(item.scope)}`}
                  </p>
                </div>
                <Badge className="bg-amber-soft text-amber">
                  {item.status === 'missing_actual' ? '缺失实际记录' : '不可比'}
                </Badge>
              </div>
              <p className="mt-1.5 text-ink-2 tabular-nums">
                冻结预估：{formatAmount(item.estimated_net, item.currency)} · 实际净收益：{formatAmount(item.actual_net, item.currency)}
              </p>
              <p className="mt-1 text-brick">
                原因：{item.reason || '原因未说明'}
                {item.reason_code ? `（${item.reason_code}）` : ''}
              </p>
              <div className="mt-1.5 flex flex-wrap gap-3">
                <Link to={analyticsProjectPath(mode, item.project_id)} className={LINK_CLS}>
                  前往项目核对 <ArrowUpRight className="size-3" aria-hidden />
                </Link>
                {item.opportunity_id && (
                  <Link to={analyticsOpportunitiesPath(mode, { selected: item.opportunity_id })} className={LINK_CLS}>
                    来源商机 <ArrowUpRight className="size-3" aria-hidden />
                  </Link>
                )}
                <Link to={analyticsScoutPath(mode, item.scout_id)} className={LINK_CLS}>
                  来源 Scout <ArrowUpRight className="size-3" aria-hidden />
                </Link>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function ProjectRevenueBlock({
  mode,
  data,
  filtered,
  onClearFilters,
}: {
  mode: DataMode
  data: AdminAnalyticsData['projects']
  filtered: boolean
  onClearFilters: () => void
}) {
  const { summary } = data
  const totalRecords = summary.total_entries

  return (
    <section id="section-projects" aria-labelledby="heading-projects" className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id="heading-projects" className="text-base font-semibold">项目收益</h2>
          <p className="mt-0.5 text-xs text-ink-2">{summary.variance_rule}</p>
        </div>
        <div className="flex flex-wrap gap-1.5 text-xs tabular-nums">
          <Badge variant="outline">项目 {summary.total_projects} · 口径条目 {summary.total_entries}</Badge>
          <Badge className="bg-pine-soft text-pine">可比样本 {summary.comparable_samples}</Badge>
          <Badge className="bg-amber-soft text-amber">缺失实际 {summary.missing_actual_count}</Badge>
          <Badge className="bg-brick-soft text-brick">不可比 {summary.incomparable_count}</Badge>
          {summary.mixed_currencies && (
            <Badge className="bg-slate-soft text-slate">多币种分列：{summary.currencies.join(' / ')}</Badge>
          )}
        </div>
      </div>

      {totalRecords === 0 ? (
        <div className="mt-3">
          <EmptyCard
            title={filtered ? '当前筛选没有匹配的项目收益记录' : '暂无项目收益对照记录'}
            action={filtered ? <Button type="button" variant="outline" size="sm" onClick={onClearFilters}>清除工作台筛选</Button> : undefined}
          >
            {filtered ? '请调整币种、首批/补货或其他工作台筛选。' : '项目立项并登记实际收支后，将按数据性质、币种、周期与首批/补货分列展示净收益偏差。'}
          </EmptyCard>
        </div>
      ) : (
        <>
          {/* 严格按（数据性质 × 币种 × 周期 × 首批/补货）分列的分组汇总 */}
          {data.groups.length > 0 && (
            <div className="mt-3">
              <h3 className="text-sm font-semibold">分口径汇总（数据性质 × 币种 × 收益周期 × 首批/补货）</h3>
              <ul className="mt-2 grid gap-2.5 lg:grid-cols-2" aria-label="项目收益分口径汇总">
                {data.groups.map((group) => {
                  const dir = varianceDirection(group.net_variance_total)
                  return (
                    <li
                      key={`${group.data_class}|${group.currency}|${group.period}|${group.scope}`}
                      className="rounded-lg border border-border bg-page/50 p-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <p className="text-sm font-semibold">
                            {group.currency} · {group.period} · {group.scope_label || revenueScopeLabel(group.scope)}
                          </p>
                          <Badge variant="outline" className="text-[11px]">{dataClassLabel(group.data_class)}</Badge>
                        </div>
                        <Badge className={dir.badgeClass}>{dir.label}</Badge>
                      </div>
                      <p className="mt-1 text-xs text-ink-2 tabular-nums">
                        可比样本数 {group.comparable_samples} · 缺失实际 {group.missing_actual_count} · 不可比 {group.incomparable_count}
                        {group.comparable_samples > 0
                          ? `（高于预估 ${group.above_estimate_count} / 持平 ${group.on_estimate_count} / 低于预估 ${group.below_estimate_count}）`
                          : ''}
                      </p>
                      <dl className="mt-2 grid grid-cols-1 gap-1.5 text-xs sm:grid-cols-3">
                        <div className="rounded bg-white px-2.5 py-1.5">
                          <dt className="text-ink-2">冻结预估合计</dt>
                          <dd className="mt-0.5 font-medium tabular-nums">{formatAmount(group.estimated_net_total, group.currency)}</dd>
                        </div>
                        <div className="rounded bg-white px-2.5 py-1.5">
                          <dt className="text-ink-2">最新实际合计</dt>
                          <dd className="mt-0.5 font-medium tabular-nums">{formatAmount(group.actual_net_total, group.currency)}</dd>
                        </div>
                        <div className="rounded bg-white px-2.5 py-1.5">
                          <dt className="text-ink-2">净收益偏差（实际 − 预估）</dt>
                          <dd className="mt-0.5 font-semibold tabular-nums">{formatSignedVariance(group.net_variance_total, group.currency)}</dd>
                          {group.average_net_variance !== null && group.comparable_samples > 1 && (
                            <dd className="text-[11px] text-ink-3 tabular-nums">
                              均偏差 {formatSignedVariance(group.average_net_variance, group.currency)}
                            </dd>
                          )}
                        </div>
                      </dl>
                      {group.project_ids.length > 0 && (
                        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
                          <span>关联项目：</span>
                          {group.project_ids.slice(0, 3).map((pid) => (
                            <Link
                              key={pid}
                              to={analyticsProjectPath(mode, pid)}
                              className="rounded bg-white px-1.5 py-0.5 font-mono text-pine underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
                            >
                              {pid}
                            </Link>
                          ))}
                          {group.project_ids.length > 3 && <span>等 {group.project_ids.length} 个</span>}
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            </div>
          )}

          {/* 可比项目明细 */}
          <div className="mt-4">
            <h3 className="text-sm font-semibold">可比项目明细（{data.comparable.length}）</h3>
            {data.comparable.length === 0 ? (
              <div className="mt-2">
                <DataNotice kind="no_data" title="当前范围无可比项目样本">
                  尚未取得同时满足冻结估算与同口径同周期最新实际记录的项目；缺失与不可比项目列于下方，不以 0 代替。
                </DataNotice>
              </div>
            ) : (
              <>
                <div className="mt-2 hidden overflow-x-auto rounded-lg border border-border md:block">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>项目与口径</TableHead>
                        <TableHead className="text-right">冻结预估净收益</TableHead>
                        <TableHead className="text-right">最新实际净收益</TableHead>
                        <TableHead>净收益偏差（实际 − 预估）与核对</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {data.comparable.map((item) => (
                        <TableRow
                          key={`${item.project_id}|${item.scope}|${item.period ?? ''}|${item.actual_id ?? ''}`}
                          className="border-b border-[#e8ebe7] last:border-0"
                        >
                          <TableCell className="align-top">
                            <Link to={analyticsProjectPath(mode, item.project_id)} className={`${LINK_CLS} font-semibold`}>
                              {item.title || item.project_id}
                              <ArrowUpRight className="size-3" aria-hidden />
                            </Link>
                            <div className="mt-0.5 text-xs text-ink-2">
                              <span className="font-mono">{item.project_id}</span> · {projectStageText(item.stage, item.stage_label)} · {item.currency} · {item.period} · {item.scope_label || revenueScopeLabel(item.scope)}
                            </div>
                            <div className="mt-0.5 text-xs text-ink-3">
                              {pathShortLabel(item.path_type)} · {dataClassLabel(item.data_class)} · {item.scout_name}
                              {item.version_tag ? `（${item.version_tag}）` : `（${item.version_id}）`}
                            </div>
                          </TableCell>
                          <TableCell className="align-top text-right whitespace-nowrap tabular-nums">
                            {formatAmount(item.estimated_net, item.currency)}
                          </TableCell>
                          <TableCell className="align-top text-right whitespace-nowrap tabular-nums">
                            {formatAmount(item.actual_net, item.currency)}
                          </TableCell>
                          <TableCell className="align-top">
                            <ComparableRowDetails mode={mode} item={item} />
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>

                {/* 窄屏卡片（与桌面表格同源） */}
                <ul className="mt-2 grid gap-2.5 md:hidden" aria-label="可比项目明细卡片">
                  {data.comparable.map((item) => (
                    <li
                      key={`${item.project_id}|${item.scope}|${item.period ?? ''}|${item.actual_id ?? ''}`}
                      className="rounded-lg border border-border bg-page/40 p-3 text-xs"
                    >
                      <Link to={analyticsProjectPath(mode, item.project_id)} className={`${LINK_CLS} text-sm font-semibold`}>
                        {item.title || item.project_id}
                        <ArrowUpRight className="size-3.5" aria-hidden />
                      </Link>
                      <p className="mt-0.5 text-ink-2">
                        <span className="font-mono">{item.project_id}</span> · {projectStageText(item.stage, item.stage_label)} · {item.currency} · {item.period} · {item.scope_label || revenueScopeLabel(item.scope)}
                      </p>
                      <dl className="mt-2 grid grid-cols-2 gap-2 tabular-nums">
                        <div className="rounded bg-white px-2 py-1.5">
                          <dt className="text-ink-2">冻结预估净收益</dt>
                          <dd className="mt-0.5 font-medium">{formatAmount(item.estimated_net, item.currency)}</dd>
                        </div>
                        <div className="rounded bg-white px-2 py-1.5">
                          <dt className="text-ink-2">最新实际净收益</dt>
                          <dd className="mt-0.5 font-medium">{formatAmount(item.actual_net, item.currency)}</dd>
                        </div>
                      </dl>
                      <div className="mt-2">
                        <ComparableRowDetails mode={mode} item={item} />
                      </div>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>

          {/* 缺失实际记录与不可比项目单列 */}
          <div className="mt-4 grid gap-3 lg:grid-cols-2">
            <ExcludedList
              mode={mode}
              title="缺失实际记录项目"
              emptyText="当前范围内没有缺失实际记录的项目。"
              items={data.missing_actual}
            />
            <ExcludedList
              mode={mode}
              title="不可比项目"
              emptyText="当前范围内没有不可比项目。"
              items={data.incomparable}
            />
          </div>
        </>
      )}
    </section>
  )
}

/** 独立数据源 B：工作台分析（筛选栏 + Scout 效能 + 项目收益） */
export function AnalyticsWorkbenchSections({ mode, data, filters, onPatchFilters }: WorkbenchAnalyticsProps) {
  const filtered = hasWorkbenchFilters(filters)
  const clearFilters = () =>
    onPatchFilters({
      [SCOUT_PARAM]: undefined,
      version_id: undefined,
      path_type: undefined,
      data_class: undefined,
      currency: undefined,
      scope: undefined,
      window_from: undefined,
      window_to: undefined,
    })

  const originText = data.replay_only ? '回放工作台 · 隔离测试' : '独立管理工作台'
  const dcSummary = data.applied_filters.data_class
    ? dataClassLabel(data.applied_filters.data_class)
    : data.filter_options.data_classes.length > 0
      ? data.filter_options.data_classes.map((dc) => dataClassLabel(dc)).join(' / ')
      : '暂无记录'

  const versionOptions = filters.scout_id
    ? (data.filter_options.scouts.find((s) => s.scout_id === filters.scout_id)?.versions ?? []).map((v) => ({
        version_id: v.version_id,
        label: `${v.version_tag}（v${v.version_num}）`,
      }))
    : data.filter_options.scouts.flatMap((s) =>
        s.versions.map((v) => ({
          version_id: v.version_id,
          label: `${s.name} · ${v.version_tag}（v${v.version_num}）`,
        })),
      )

  const handleScoutChange = (nextScout: string) => {
    const patch: Record<string, string | undefined> = { [SCOUT_PARAM]: nextScout || undefined }
    if (filters.version_id && nextScout) {
      const owns = data.filter_options.scouts
        .find((s) => s.scout_id === nextScout)
        ?.versions.some((v) => v.version_id === filters.version_id)
      if (!owns) patch.version_id = undefined
    }
    onPatchFilters(patch)
  }

  return (
    <div className="grid min-w-0 grid-cols-1 gap-3">
      {/* 工作台数据源与口径边界横幅 */}
      <div
        role="note"
        data-workbench-origin={data.replay_only ? 'replay' : 'workbench'}
        className={`rounded-lg border px-3.5 py-2.5 text-xs ${
          data.replay_only
            ? 'border-dashed border-amber bg-amber-soft text-amber'
            : 'border-border bg-white text-ink-2'
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-medium text-ink">
            工作台来源：{originText}（{dcSummary}） · 截至 {formatBeijing(data.time_range.as_of)} 北京时间 · {timeRangeLabel(data.time_range)}
          </span>
          <span className="rounded-full border border-current px-2 py-0.5 text-[11px]">
            实时工作台 · 独立响应
          </span>
        </div>
        <p className="mt-1">{data.realtime_notice || ANALYTICS_REALTIME_BOUNDARY_NOTE}</p>
        <p className="mt-0.5 text-[11px] opacity-90">{data.time_range.rule}</p>
      </div>

      {/* 工作台适用维度筛选（写入 URL 并传给 GET /api/v1/admin/analytics） */}
      <div role="region" aria-label="工作台分析筛选" className="flex flex-wrap items-end gap-2.5 rounded-lg border border-border bg-white p-3">
        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-scout" className="text-xs font-medium text-ink-2">Scout</label>
          <select
            id="filter-scout"
            aria-label="按 Scout 筛选"
            value={filters.scout_id ?? ''}
            onChange={(e) => handleScoutChange(e.target.value)}
            className={SELECT_CLS}
          >
            <option value="">全部 Scout</option>
            {filters.scout_id && !data.filter_options.scouts.some((s) => s.scout_id === filters.scout_id) && (
              <option value={filters.scout_id}>{filters.scout_id}（当前筛选）</option>
            )}
            {data.filter_options.scouts.map((s) => (
              <option key={s.scout_id} value={s.scout_id}>{s.name}（{s.scout_id}）</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-scout-version" className="text-xs font-medium text-ink-2">Scout 版本</label>
          <select
            id="filter-scout-version"
            aria-label="按 Scout 版本筛选"
            value={filters.version_id ?? ''}
            onChange={(e) => onPatchFilters({ version_id: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部版本</option>
            {filters.version_id && !versionOptions.some((v) => v.version_id === filters.version_id) && (
              <option value={filters.version_id}>{filters.version_id}（当前筛选）</option>
            )}
            {versionOptions.map((v) => (
              <option key={v.version_id} value={v.version_id}>{v.label}</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-path" className="text-xs font-medium text-ink-2">业务路径</label>
          <select
            id="filter-path"
            aria-label="按业务路径筛选"
            value={filters.path_type ?? ''}
            onChange={(e) => onPatchFilters({ path_type: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部路径</option>
            {PATH_TYPES.map((p) => (
              <option key={p} value={p}>{pathShortLabel(p)}</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-data-class" className="text-xs font-medium text-ink-2">数据性质</label>
          <select
            id="filter-data-class"
            aria-label="按数据性质筛选"
            value={filters.data_class ?? ''}
            onChange={(e) => onPatchFilters({ data_class: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部性质（项目分列）</option>
            {ANALYTICS_DATA_CLASSES.map((dc) => (
              <option key={dc} value={dc}>{ANALYTICS_DATA_CLASS_LABEL[dc]}</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-currency" className="text-xs font-medium text-ink-2">项目币种</label>
          <select
            id="filter-currency"
            aria-label="按项目币种筛选"
            value={filters.currency ?? ''}
            onChange={(e) => onPatchFilters({ currency: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部币种（分列）</option>
            {filters.currency && !data.filter_options.currencies.includes(filters.currency) && (
              <option value={filters.currency}>{filters.currency}（当前筛选）</option>
            )}
            {data.filter_options.currencies.map((cur) => (
              <option key={cur} value={cur}>{cur}</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-scope" className="text-xs font-medium text-ink-2">收益口径</label>
          <select
            id="filter-scope"
            aria-label="按收益口径筛选"
            value={filters.scope ?? ''}
            onChange={(e) => onPatchFilters({ scope: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">首批与补货（分列）</option>
            {REVENUE_SCOPES.map((sc) => (
              <option key={sc} value={sc}>{REVENUE_SCOPE_LABEL[sc]}</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-window-from" className="text-xs font-medium text-ink-2">起始时间（北京时间）</label>
          <input
            id="filter-window-from"
            type="datetime-local"
            aria-label="按起始时间筛选"
            value={isoToBeijingInput(filters.window_from)}
            onChange={(e) => onPatchFilters({ window_from: e.target.value ? beijingToIso(e.target.value) : undefined })}
            className={INPUT_CLS}
          />
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-window-to" className="text-xs font-medium text-ink-2">截止时间（北京时间）</label>
          <input
            id="filter-window-to"
            type="datetime-local"
            aria-label="按截止时间筛选"
            value={isoToBeijingInput(filters.window_to)}
            onChange={(e) => onPatchFilters({ window_to: e.target.value ? beijingToIso(e.target.value) : undefined })}
            className={INPUT_CLS}
          />
        </div>

        {filtered && (
          <Button type="button" variant="ghost" size="sm" onClick={clearFilters}>
            <X className="size-3.5" aria-hidden /> 清除工作台筛选
          </Button>
        )}
      </div>

      <ScoutPerformanceBlock
        mode={mode}
        data={data.scouts}
        timeRange={data.time_range}
        filtered={filtered}
        onClearFilters={clearFilters}
      />
      <ProjectRevenueBlock mode={mode} data={data.projects} filtered={filtered} onClearFilters={clearFilters} />
    </div>
  )
}
