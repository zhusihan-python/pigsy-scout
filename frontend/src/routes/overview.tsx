import { Link, useNavigate } from 'react-router'
import { ChevronRight } from 'lucide-react'
import { useAdminCapability, useLegacyUrl, useMetrics, useOverview, useWorkbenchOverview } from '@/hooks'
import { useDataMode, withMode } from '@/data-mode'
import { DataNotice } from '@/components/data-notice'
import { formatBeijing } from '@/lib/utils'
import { MetricsViewSections } from './analytics'
import { LegacyButton } from './scouts'
import { useReportMeta } from '@/meta-context'
import { PathBadge, SourceStatusBadge } from '@/components/badges'
import { EmptyCard, ErrorCard, QueryState } from '@/components/data-state'
import {
  ANALYTICS_DATA_CLASS_LABEL,
  DATA_ORIGIN_LABEL,
  PATH_LABEL,
  RUN_STATUS_LABEL,
  SCOUT_STATUS_LABEL,
  adminBadgeName,
  apiFor,
  usesWorkbenchOverview,
  TRANSPORT,
  isRealOverview,
  quoteRateText,
  type DataMode,
  type OverviewData,
  type OverviewTask,
  type RealOverviewData,
  type DemandLeads,
  type WorkbenchOverviewData,
} from '@/api'
import { beijingDay } from '@/lib/utils'

const TASK_STATUS: Record<string, string> = { open: '待处理', in_progress: '进行中', done: '已完成' }
// 仅 mock 样例的说明；服务返回的来源只有名称与状态
const MOCK_SOURCE_NOTE: Record<string, string> = {
  'YouTube 评论取证（授权）': '小时配额不足，采集放缓',
  'TikTok 博主数据': '待企业账号授权，未启用',
}

const list = (mode: DataMode, query: Record<string, string>) => ({
  pathname: '/opportunities',
  search: withMode(mode, new URLSearchParams(query).toString()),
})

/** 数字卡片；给了 to 是下钻入口，不给 to 只展示（没有对应页面的来源，如需求线索） */
function Tile({ to, value, label, sub, list = true }: { to?: { pathname: string; search?: string }; value: React.ReactNode; label: string; sub: string; list?: boolean }) {
  const body = (
    <>
      <div className="text-[32px] leading-tight font-semibold tabular-nums tracking-tight">{value}</div>
      <div className="mt-0.5 text-[13px]">{label}</div>
      <div className="text-xs text-ink-3">{sub}</div>
    </>
  )
  if (!to) return <div className="rounded-lg border border-border bg-white px-4 py-3">{body}</div>
  return (
    <Link
      to={to}
      aria-label={`${label} ${typeof value === 'string' || typeof value === 'number' ? value : ''}，${sub}，${list ? '打开商机列表' : '打开对应模块'}`}
      className="group rounded-lg border border-border bg-white px-4 py-3 text-left transition-colors hover:border-pine focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
    >
      {body}
    </Link>
  )
}

function FunnelRow({
  to,
  label,
  note,
  count,
  max,
  branch,
  className,
}: {
  to: { pathname: string; search?: string }
  label: string
  note: string
  count: number
  max: number
  branch?: boolean
  className: string
}) {
  return (
    <div className="grid grid-cols-[minmax(0,7.5rem)_minmax(0,1fr)_2.5rem] items-center gap-x-3 gap-y-0.5 text-[13px] sm:grid-cols-[10.5rem_minmax(0,1fr)_3rem]">
      <Link to={to} className="min-w-0 rounded text-left hover:underline focus-visible:outline-pine">
        <span className={`mr-1.5 inline-block size-[7px] rounded-full align-middle ${className}`} aria-hidden />
        <span className="align-middle">{label}</span>
        {note && <span className="mt-0.5 hidden text-[11px] text-ink-3 sm:block">{branch ? '分支 · ' : ''}{note}</span>}
      </Link>
      <div className="h-6 overflow-hidden rounded" aria-hidden>
        <div className={`h-full min-w-[3px] rounded ${className}`} style={{ width: `${Math.max(2, (count / Math.max(1, max)) * 100)}%` }} />
      </div>
      <span className={`text-right tabular-nums ${branch ? 'text-ink-2' : ''}`}>{count}</span>
    </div>
  )
}

/**
 * 筛选通过含已确认（与 API 口径一致）。契约只有一个 status 参数，表达不了「passed 或 verified」，
 * 所以行的数字是两者之和，下钻拆成「验证中」与「已确认」两个链接，合计等于行上的数字。
 */
function PassedRow({ passed, verified, max, mode }: { passed: number; verified: number; max: number; mode: DataMode }) {
  const link = "rounded text-pine underline-offset-2 hover:underline focus-visible:outline-pine"
  return (
    <div className="grid grid-cols-[minmax(0,7.5rem)_minmax(0,1fr)_2.5rem] items-center gap-x-3 text-[13px] sm:grid-cols-[10.5rem_minmax(0,1fr)_3rem]">
      <span className="min-w-0">
        <span className="mr-1.5 inline-block size-[7px] rounded-full bg-pine-3" aria-hidden />
        筛选通过
      </span>
      <div className="h-6 overflow-hidden rounded" aria-hidden>
        <div className="h-full min-w-[3px] rounded bg-pine-3" style={{ width: `${Math.max(2, (passed / Math.max(1, max)) * 100)}%` }} />
      </div>
      <span className="text-right tabular-nums">{passed}</span>
      <span className="col-span-2 col-start-2 flex flex-wrap gap-x-3 text-xs text-ink-2">
        <span>{mode === 'real' ? '筛选通过不等于买家确认，下钻：' : '含已确认，下钻：'}</span>
                <Link to={list(mode, { status: 'passed' })} className={link}>{mode === 'real' ? '未获买家确认' : '验证中'} {passed - verified}</Link>
                <Link to={list(mode, { status: 'verified' })} className={link}>已确认 {verified}</Link>
      </span>
    </div>
  )
}

function TaskLink({ task, children }: { task: OverviewTask; children: React.ReactNode }) {
  const navigate = useNavigate()
  const mode = useDataMode()
  return (
    <button
      type="button"
      onClick={() => navigate(list(mode, { q: task.title, selected: task.id }))}
      className="w-full rounded text-left hover:underline focus-visible:outline-pine"
    >
      {children}
    </button>
  )
}

/** 今日优先处理：桌面为表格，手机为逐条列表（不横向滚动） */
function TaskTable({ tasks, today }: { tasks: OverviewTask[]; today: string }) {
  if (tasks.length === 0) return <EmptyCard title="暂无待处理任务" />
  const row = (task: OverviewTask) => {
    const due = beijingDay(task.due_date)
    const overdue = due < today
    const dueToday = due === today
    return (
      <li key={task.id} className="grid gap-x-3 gap-y-1 border-b border-[#e8ebe7] py-2.5 last:border-0">
        <TaskLink task={task}>
          <span className="font-semibold">{task.title}</span>
          <span className="block text-xs text-ink-3">{task.id}</span>
        </TaskLink>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
          <span className="rounded-full bg-muted px-2 py-0.5 text-ink-2">{TASK_STATUS[task.status] ?? task.status}</span>
          <span className={overdue ? 'font-semibold text-brick' : dueToday ? 'font-semibold text-amber' : 'text-ink-2'}>
            截止 {due}
            {overdue && ' · 已超时'}
          </span>
        </div>
      </li>
    )
  }
  return (
    <>
      <table className="hidden w-full text-[13px] md:table">
        <thead>
          <tr className="text-left text-ink-2">
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">商机</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">任务</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">状态</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">时限</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((task) => {
            const overdue = beijingDay(task.due_date) < today
            return (
              <tr key={task.id} className="border-b border-[#e8ebe7] last:border-0 hover:bg-[#f6f8f5]">
                <td className="py-2 pr-3">
                  <TaskLink task={task}>
                    <span className="font-semibold">{task.title}</span>
                    <span className="block text-xs text-ink-3">{task.id}</span>
                  </TaskLink>
                </td>
                <td className="py-2 pr-3 whitespace-nowrap text-ink-2">确认需求</td>
                <td className="py-2 pr-3 whitespace-nowrap">{TASK_STATUS[task.status] ?? task.status}</td>
                <td className={`py-2 pr-3 tabular-nums ${overdue ? 'font-semibold text-brick' : beijingDay(task.due_date) === today ? 'font-semibold text-amber' : 'text-ink-2'}`}>
                  {beijingDay(task.due_date)}
                  {overdue && ' · 已超时'}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <ul className="md:hidden">{tasks.map(row)}</ul>
    </>
  )
}

function OverviewView({ data, mode, asOf }: { data: OverviewData | RealOverviewData; mode: DataMode; asOf: string }) {
  const real = isRealOverview(data) ? data : null
  // 真实数据是冻结的：时间基准取冻结截止所在的北京自然日，不是打开页面的今天
  const today = mode === 'real' ? beijingDay(asOf) : beijingDay(new Date().toISOString())
  const newLabel = mode === 'real' ? '冻结截止日新增' : '今日新增'
  const newSub = mode === 'real' ? `${today} 入池 · 按冻结截止，不是今天` : `${today} 入池`
  const okSources = data.sources.filter((s) => s.status === 'ok').length
  const max = Math.max(1, data.funnel.entered, data.funnel.rejected)
  const tasks = [...data.tasks].sort((a, b) => Number(a.status === 'done') - Number(b.status === 'done') || a.due_date.localeCompare(b.due_date) || a.id.localeCompare(b.id)).slice(0, 6)

  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">工作概览</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">数字来自同一批商机数据，点击可下钻到商机中心。淘汰的商机不计入活跃商机；漏斗的入池线索含已淘汰。</p>
      {real && (
        <p className="mb-3 text-xs text-ink-2" data-origin={real.data_origin}>
          真实数据 · {DATA_ORIGIN_LABEL[real.data_origin] ?? real.data_origin} · 入池线索 {real.leads} 条。筛选通过不等于买家确认，状态以买家确认事件为准。
        </p>
      )}

      <div className="mb-3 grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
        <Tile to={list(mode, { active_only: 'true' })} value={data.active_count} label="活跃商机" sub="未淘汰" />
        <Tile to={list(mode, { today_only: 'true' })} value={data.new_today} label={newLabel} sub={newSub} />
        <Tile to={list(mode, { status: 'pending' })} value={data.pending_count} label="待核实" sub="补证后重算" />
        <Tile to={{ pathname: '/scouts', search: withMode(mode) || undefined }} value={<>{data.active_scouts ?? '未知'}<span className="text-lg font-normal text-ink-3"> / {data.total_scouts ?? '未知'}</span></>} label="配置启用的探测 / 总数" sub={real && real.scouts_state !== 'ok' ? '探测状态不可用' : '打开探测管理'} list={false} />
        <Tile to={{ pathname: '/resources', search: withMode(mode) || undefined }} value={<>{okSources}<span className="text-lg font-normal text-ink-3"> / {data.sources.length}</span></>} label="来源可用" sub="资源中心 · 未开放" list={false} />
      </div>

      <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="grid min-w-0 grid-cols-1 gap-3">
          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-tasks">
            <h2 id="ov-tasks" className="mb-2 text-base font-semibold">
              {mode === 'real' ? '截至冻结截止的待办' : '今日优先处理'} <span className="text-xs font-normal text-ink-2">{today} · 未完成优先，按时限</span>
            </h2>
            <TaskTable tasks={tasks} today={today} />
          </section>

          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-funnel">
            <h2 id="ov-funnel" className="mb-2.5 text-base font-semibold">
              漏斗 <span className="text-xs font-normal text-ink-2">全部入池线索 · 筛选通过含已确认</span>
            </h2>
            <div className="grid gap-2">
              <FunnelRow to={list(mode, {})} label="入池线索" note={`含已淘汰 ${data.funnel.rejected}`} count={data.funnel.entered} max={max} className="bg-pine-1" />
              <PassedRow passed={data.funnel.passed} verified={data.funnel.verified} max={max} mode={mode} />
              <FunnelRow to={list(mode, { status: 'pending' })} label="待核实" note="补证后重算" count={data.funnel.pending} max={max} branch className="bg-amber" />
              <FunnelRow to={list(mode, { status: 'rejected' })} label="淘汰" note="禁止项" count={data.funnel.rejected} max={max} branch className="bg-brick" />
            </div>
            <p className="mt-3 border-l-2 border-border pl-3 text-[13px] text-ink-2">
              入池线索含已淘汰；待核实与淘汰是筛选后的分支，不计入后续阶段。转载与重复运行不增加独立证据数。
            </p>
          </section>
        </div>

        <div className="grid min-w-0 grid-cols-1 gap-3">
          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-sources">
            <h2 id="ov-sources" className="mb-2 text-base font-semibold">来源健康</h2>
            {real && real.scouts_state !== 'ok' && <p className="mb-1 text-xs text-brick">探测汇总不可用：{real.scouts_reason_code ?? '原因未知'}</p>}
            {data.sources.length === 0 && <p className="text-sm text-ink-2">暂无来源。</p>}
            <ul>
              {data.sources.map((s) => (
                <li key={s.name} className="border-b border-[#e8ebe7] py-2 last:border-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="min-w-0 truncate">{s.name}</span>
                    <SourceStatusBadge status={s.status} />
                  </div>
                  {TRANSPORT === 'mock' && MOCK_SOURCE_NOTE[s.name] && (
                    <p className="mt-0.5 text-xs text-ink-2">{MOCK_SOURCE_NOTE[s.name]}</p>
                  )}
                </li>
              ))}
            </ul>
          </section>

          <MetricsCard mode={mode} />
          {real && (
            <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-batches">
              <h2 id="ov-batches" className="mb-2 text-base font-semibold">批次</h2>
              {real.batches.length === 0 && <p className="text-sm text-ink-2">没有配置批次。</p>}
              <ul>
                {real.batches.map((b) => (
                  <li key={b.batch_id} className="border-b border-[#e8ebe7] py-2 last:border-0 text-[13px]">
                    <span className="font-medium">{b.label}</span>
                    <span className="block text-xs text-ink-3">
                      {b.status === 'ok'
                        ? `${b.leads ?? '未知'} 条线索 · 冻结截止 ${b.cutoff ? `${formatBeijing(b.cutoff)} 北京时间` : '未知'}`
                        : `不可用：${b.reason ?? b.reason_code ?? '原因未知'}`}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      </div>
    </>
  )
}

/**
 * 核心指标卡片：演示模式没有成熟批次，明确写暂无数据；真实模式按接口结果显示明细或未配置、失败、未成熟。
 * 任何情况下都不用示例数字代替。
 */
function MetricsCard({ mode }: { mode: DataMode }) {
  const metrics = useMetrics(mode)
  const { url } = useLegacyUrl()
  const link = (
    <Link to={{ pathname: '/analytics', search: withMode(mode) || undefined }} className="mt-2 inline-flex items-center gap-0.5 text-xs text-pine hover:underline">
      查看口径与复算 <ChevronRight className="size-3.5" aria-hidden />
    </Link>
  )
  let body: React.ReactNode
  if (mode === 'demo')
    body = (
      <>
        <p className="mt-2 text-sm text-ink-2">暂无数据</p>
        <p className="mt-1 text-xs text-ink-2">演示数据不含成熟批次，买家需求确认率与限时有效报价率不在此展示。</p>
      </>
    )
  else if (metrics.isError) body = <ErrorCard error={metrics.error} onRetry={() => void metrics.refetch()} title="核心指标加载失败" />
  else if (metrics.data === undefined) {
    // 接口未接入时查询不会发出，此时没有加载态
    body = apiFor(mode).getMetrics ? (
      <span className="mt-2 block text-sm text-ink-2" aria-busy="true">正在读取…</span>
    ) : (
      <DataNotice kind="unavailable" title="当前模式暂不提供指标数据" action={url && <LegacyButton url={url} />} />
    )
  }
  else body = <div className="mt-2"><MetricsViewSections view={metrics.data.data} compact /></div>
  return (
    <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-metrics">
      <h2 id="ov-metrics" className="text-base font-semibold">核心指标</h2>
      {body}
      {link}
    </section>
  )
}

function OverviewSkeleton() {
  return (
    <div className="grid gap-3" aria-hidden>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {Array.from({ length: 5 }, (_, i) => <div key={i} className="h-[92px] rounded-lg border border-border bg-white" />)}
      </div>
      <div className="h-64 rounded-lg border border-border bg-white" />
      <div className="h-40 rounded-lg border border-border bg-white" />
    </div>
  )
}

/** 冻结报告来源的概览（演示样例或 /api/v1/overview?mode=real）：原行为，错误原样显示 */
function FrozenOverviewPage({ mode }: { mode: DataMode }) {
  const query = useOverview(mode)
  useReportMeta(query.data?.meta, query.isError, query.data && isRealOverview(query.data.data) ? (DATA_ORIGIN_LABEL[query.data.data.data_origin] ?? null) : null)
  return (
    <QueryState query={query} label="工作概览" skeleton={<OverviewSkeleton />}>
      {(data) => <OverviewView data={data.data} mode={mode} asOf={data.meta.as_of} />}
    </QueryState>
  )
}

function ConfirmationRates({ rates }: { rates: Pick<DemandLeads, 'confirmation_rate' | 'contacted_confirmation_rate'> }) {
  function value(rate: DemandLeads['confirmation_rate']) {
    if (!rate) return '未提供'
    const ratio = `${rate.numerator}/${rate.denominator}`
    return rate.denominator === 0 || rate.rate === null ? `${ratio} · 暂无数据` : `${ratio} = ${(rate.rate * 100).toFixed(1)}%`
  }
  return (
    <span className="flex flex-wrap gap-x-4 gap-y-1 tabular-nums">
      <span>买家需求确认率 {value(rates.confirmation_rate)}</span>
      <span>已联系线索确认率 {value(rates.contacted_confirmation_rate)}</span>
    </span>
  )
}

const DEMAND_STATE_NOTE: Record<Exclude<DemandLeads['state'], 'ok'>, string> = {
  none: '工作台库没有需求线索批次',
  unavailable: '需求线索当前不可读',
}
// 需求批次没给报价率（上一版服务或缺字段）时原样标明，不补成 0/0
const QUOTE_RATE_MISSING = '限时有效报价率 未提供 · 需求批次未给出，不补算'

/**
 * 工作台来源的工作概览：能力明确「工作台已配置、未配置冻结报告」时选用。
 * 数字全部来自 GET /api/v1/admin/overview（服务端复用 scouts / opportunities / analytics 的同一统计），
 * 这里只展示与下钻，不折算比率；需求线索另列，不计入商机统计。
 * 需求批次的限时有效报价率取服务端 quote_rate，独立于冻结报告；未给出时标明未提供。
 */
function WorkbenchOverviewView({ data, asOf }: { data: WorkbenchOverviewData; asOf: string }) {
  const opp = data.opportunities
  const demand = data.demand_leads
  const count = (groups: readonly { key: string; total: number }[], key: string) => groups.find((group) => group.key === key)?.total ?? 0
  const scoutName = (id: string) => data.scouts.items.find((scout) => scout.scout_id === id)?.name ?? id
  const runLabel = (status: string) => (status === 'unknown' ? '无运行记录' : (RUN_STATUS_LABEL[status] ?? status))
  const analytics = { pathname: '/analytics', search: withMode('real') || undefined }
  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">工作概览</h1>
      <p className="mt-1 mb-3 text-xs text-ink-2" data-source="workbench" data-origin={data.data_origin}>
        数据来源：{adminBadgeName(data.replay_only ? 'replay' : 'workbench')}（实时读取，截至 {formatBeijing(asOf)} 北京时间）
        {' · '}{DATA_ORIGIN_LABEL[data.data_origin] ?? data.data_origin} · 本实例未配置冻结报告。
      </p>
      <p className="mb-3 border-l-2 border-border pl-3 text-[13px] text-ink-2">{data.notice}</p>

      <div className="mb-3 grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
        <Tile to={list('real', { active_only: 'true' })} value={opp.active} label="活跃商机" sub="工作台条目 · 未淘汰" />
        <Tile to={list('real', { status: 'pending' })} value={count(opp.by_status, 'pending')} label="待核实" sub="工作台条目 · 补证后重算" />
        <Tile to={{ pathname: '/scouts', search: withMode('real') || undefined }} value={<>{data.scouts.enabled}<span className="text-lg font-normal text-ink-3"> / {data.scouts.total}</span></>} label="配置启用的探测 / 总数" sub="打开探测管理" list={false} />
        <Tile to={analytics} value={<>{data.runs.succeeded}<span className="text-lg font-normal text-ink-3"> / {data.runs.total}</span></>} label="运行成功的采集 / 总数" sub="打开数据分析" list={false} />
        <Tile value={demand.state === 'ok' ? demand.leads : '—'} label="需求线索" sub={demand.state === 'ok' ? '另列 · 不计入商机统计' : DEMAND_STATE_NOTE[demand.state]} list={false} />
      </div>

      <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="grid min-w-0 grid-cols-1 gap-3">
          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="wov-pooled">
            <h2 id="wov-pooled" className="mb-2 text-base font-semibold">
              入池线索 <span className="text-xs font-normal text-ink-2">按原始来源 · 跨 Scout 去重后每条只计一次</span>
            </h2>
            {opp.by_source.length === 0 && <EmptyCard title="工作台暂无入池条目" />}
            <ul>
              {opp.by_source.map((row) => (
                <li key={[row.path_type, row.source, row.scout_id, row.data_class].join(':')} className="border-b border-[#e8ebe7] py-2 last:border-0 text-[13px]">
                  <Link to={list('real', { path_type: row.path_type, scout_id: row.scout_id })} className="font-medium hover:underline focus-visible:outline-pine">
                    {PATH_LABEL[row.path_type]} · 来源 {row.source}
                  </Link>
                  <span className="block text-xs text-ink-3">
                    {scoutName(row.scout_id)} · {ANALYTICS_DATA_CLASS_LABEL[row.data_class]} · 入池 {row.leads} 条
                  </span>
                </li>
              ))}
            </ul>
            <p className="mt-3 border-l-2 border-border pl-3 text-[13px] text-ink-2">
              状态：{opp.by_status.map((group) => `${group.label} ${group.total}`).join(' · ')}；合计 {opp.total} 条。
            </p>
          </section>

          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="wov-scouts">
            <h2 id="wov-scouts" className="mb-2 text-base font-semibold">
              探测 <span className="text-xs font-normal text-ink-2">共 {data.scouts.total} 个 · 启用 {data.scouts.enabled} 个</span>
            </h2>
            {data.scouts.items.length === 0 && <p className="text-sm text-ink-2">暂无探测。</p>}
            <ul>
              {data.scouts.items.map((scout) => (
                <li key={scout.scout_id} className="border-b border-[#e8ebe7] py-2 last:border-0 text-[13px]">
                  <Link to={{ pathname: `/scouts/${scout.scout_id}`, search: withMode('real') || undefined }} className="font-medium hover:underline focus-visible:outline-pine">
                    {scout.name}
                  </Link>
                  <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-2">
                    <PathBadge type={scout.path_type} />
                    <span>{SCOUT_STATUS_LABEL[scout.scout_status] ?? scout.scout_status}</span>
                    <span>最近运行 {runLabel(scout.last_run_status)}</span>
                    <span>累计发现 {scout.discovered_count ?? '未知'} 条</span>
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>

        <div className="grid min-w-0 grid-cols-1 gap-3">
          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="wov-demand">
            <h2 id="wov-demand" className="mb-2 text-base font-semibold">
              需求线索来源 <span className="text-xs font-normal text-ink-2">另列 · 不计入商机统计</span>
            </h2>
            {demand.state !== 'ok' ? (
              <p className="text-sm text-ink-2">
                {DEMAND_STATE_NOTE[demand.state]}
                {demand.state === 'unavailable' && demand.reason_code ? `：${demand.reason_code}` : ''}
              </p>
            ) : (
              <ul>
                {demand.batches.map((batch) => (
                  <li key={batch.batch_id} className="border-b border-[#e8ebe7] py-2 last:border-0 text-[13px]">
                    <span className="font-medium">批次 {batch.batch_id}</span>
                    {batch.title && <span className="block text-xs text-ink-2">{batch.title}</span>}
                    <span className="block text-xs text-ink-3">
                      线索 {batch.leads} · 证据 {batch.evidence} · 观察期已满 {batch.matured} / 未满 {batch.immatured} · 买家确认 {batch.buyer_confirmed} · 通过验证 {batch.validated}
                      {' · '}期满 {formatBeijing(batch.observation_end_utc)} 北京时间
                    </span>
                    <span className="block text-xs text-ink-3">
                      <ConfirmationRates rates={batch} />
                      {batch.quote_rate ? quoteRateText(batch.quote_rate) : QUOTE_RATE_MISSING}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="wov-metrics">
            <h2 id="wov-metrics" className="text-base font-semibold">核心指标</h2>
            {demand.state === 'ok' ? (
              <div className="mt-2 text-sm">
                <h3 className="mb-1 text-xs text-ink-2">需求线索合计 · 按各批次分子和分母汇总</h3>
                <ConfirmationRates rates={demand} />
                {demand.quote_rate && <p>{quoteRateText(demand.quote_rate)}</p>}
                <p className="mt-1 text-xs text-ink-2">确认率只统计观察期已满的线索。超期确认计入实时买家确认数，不计入确认率。已联系含买家主动回复。</p>
              </div>
            ) : <p className="mt-2 text-sm">{DEMAND_STATE_NOTE[demand.state]}</p>}
            <p className="mt-1 text-xs text-ink-2">本实例未配置冻结报告。需求线索的限时有效报价率按需求批次列在「需求线索来源」内。</p>
            <p className="mt-1 text-xs text-ink-2">
              观察期：工作台条目已满 {opp.matured} 条、未满 {opp.immatured} 条
              {demand.state === 'ok' ? `；需求线索已满 ${demand.matured} 条、未满 ${demand.immatured} 条` : ''}。
            </p>
            <Link to={analytics} className="mt-2 inline-flex items-center gap-0.5 text-xs text-pine hover:underline">
              查看工作台分析 <ChevronRight className="size-3.5" aria-hidden />
            </Link>
          </section>
        </div>
      </div>
    </>
  )
}

function WorkbenchOverviewPage() {
  const query = useWorkbenchOverview('real', true)
  const data = query.data?.data
  useReportMeta(query.data?.meta, query.isError, data ? (data.replay_only ? 'replay' : 'workbench') : null)
  return (
    <QueryState query={query} label="工作台概览" skeleton={<OverviewSkeleton />}>
      {(result) => <WorkbenchOverviewView data={result.data} asOf={result.meta.as_of} />}
    </QueryState>
  )
}

/**
 * 数据来源按能力选择：真实模式下，能力明确「工作台已配置、未配置冻结报告」时读工作台概览；
 * 其余（演示、配置了冻结报告、管理未开放或能力读取失败）沿用冻结概览的原行为，错误原样显示。
 */
export function OverviewPage() {
  const mode = useDataMode()
  const capability = useAdminCapability(mode)
  if (mode === 'real' && apiFor(mode).manage !== undefined) {
    if (capability.isPending)
      return (
        <div aria-busy="true" aria-live="polite">
          <span className="sr-only">正在确认数据来源</span>
          <OverviewSkeleton />
        </div>
      )
    if (usesWorkbenchOverview(capability.data)) return <WorkbenchOverviewPage />
  }
  return <FrozenOverviewPage mode={mode} />
}
