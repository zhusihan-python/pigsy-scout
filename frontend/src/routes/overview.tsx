import { Link, useNavigate } from 'react-router'
import { ChevronRight } from 'lucide-react'
import { useOverview } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { SourceStatusBadge } from '@/components/badges'
import { EmptyCard, QueryState } from '@/components/data-state'
import { api, type OverviewData, type OverviewTask } from '@/api'
import { beijingDay } from '@/lib/utils'

const TASK_STATUS: Record<string, string> = { open: '待处理', in_progress: '进行中', done: '已完成' }
// 仅 mock 样例的说明；服务返回的来源只有名称与状态
const MOCK_SOURCE_NOTE: Record<string, string> = {
  'YouTube 评论取证（授权）': '小时配额不足，采集放缓',
  'TikTok 博主数据': '待企业账号授权，未启用',
}

const list = (query: Record<string, string>) => ({
  pathname: '/opportunities',
  search: new URLSearchParams(query).toString(),
})

function Tile({ to, value, label, sub, list = true }: { to: { pathname: string; search?: string }; value: React.ReactNode; label: string; sub: string; list?: boolean }) {
  return (
    <Link
      to={to}
      aria-label={`${label} ${typeof value === 'string' || typeof value === 'number' ? value : ''}，${sub}，${list ? '打开商机列表' : '打开对应模块（未开放）'}`}
      className="group rounded-lg border border-border bg-white px-4 py-3 text-left transition-colors hover:border-pine focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
    >
      <div className="text-[32px] leading-tight font-semibold tabular-nums tracking-tight">{value}</div>
      <div className="mt-0.5 text-[13px]">{label}</div>
      <div className="text-xs text-ink-3">{sub}</div>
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
function PassedRow({ passed, verified, max }: { passed: number; verified: number; max: number }) {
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
        <span>含已确认，下钻：</span>
        <Link to={list({ status: 'passed' })} className={link}>验证中 {passed - verified}</Link>
        <Link to={list({ status: 'verified' })} className={link}>已确认 {verified}</Link>
      </span>
    </div>
  )
}

function TaskLink({ task, children }: { task: OverviewTask; children: React.ReactNode }) {
  const navigate = useNavigate()
  return (
    <button
      type="button"
      onClick={() => navigate(list({ q: task.title, selected: task.id }))}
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
    const overdue = task.due_date < today
    const dueToday = task.due_date === today
    return (
      <li key={task.id} className="grid gap-x-3 gap-y-1 border-b border-[#e8ebe7] py-2.5 last:border-0">
        <TaskLink task={task}>
          <span className="font-semibold">{task.title}</span>
          <span className="block text-xs text-ink-3">{task.id}</span>
        </TaskLink>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
          <span className="rounded-full bg-muted px-2 py-0.5 text-ink-2">{TASK_STATUS[task.status] ?? task.status}</span>
          <span className={overdue ? 'font-semibold text-brick' : dueToday ? 'font-semibold text-amber' : 'text-ink-2'}>
            截止 {task.due_date}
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
            const overdue = task.due_date < today
            return (
              <tr key={task.id} className="border-b border-[#e8ebe7] last:border-0 hover:bg-[#f6f8f5]">
                <td className="py-2 pr-3">
                  <TaskLink task={task}>
                    <span className="font-semibold">{task.title}</span>
                    <span className="block text-xs text-ink-3">{task.id}</span>
                  </TaskLink>
                </td>
                <td className="py-2 pr-3 text-ink-2">确认需求</td>
                <td className="py-2 pr-3">{TASK_STATUS[task.status] ?? task.status}</td>
                <td className={`py-2 pr-3 tabular-nums ${overdue ? 'font-semibold text-brick' : task.due_date === today ? 'font-semibold text-amber' : 'text-ink-2'}`}>
                  {task.due_date}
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

function OverviewView({ data }: { data: OverviewData }) {
  const today = beijingDay(new Date().toISOString())
  const okSources = data.sources.filter((s) => s.status === 'ok').length
  const max = Math.max(1, data.funnel.entered, data.funnel.rejected)
  const tasks = [...data.tasks].sort((a, b) => Number(a.status === 'done') - Number(b.status === 'done') || a.due_date.localeCompare(b.due_date) || a.id.localeCompare(b.id)).slice(0, 6)

  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">工作概览</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">数字来自同一批商机数据，点击可下钻到商机中心。淘汰的商机不计入活跃商机；漏斗的入池线索含已淘汰。</p>

      <div className="mb-3 grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
        <Tile to={list({ active_only: 'true' })} value={data.active_count} label="活跃商机" sub="未淘汰" />
        <Tile to={list({ today_only: 'true' })} value={data.new_today} label="今日新增" sub={`${today} 入池`} />
        <Tile to={list({ status: 'pending' })} value={data.pending_count} label="待核实" sub="补证后重算" />
        <Tile to={{ pathname: '/scouts' }} value={<>{data.active_scouts}<span className="text-lg font-normal text-ink-3"> / {data.total_scouts}</span></>} label="活跃 Scout / 总数" sub="探测管理 · 未开放" list={false} />
        <Tile to={{ pathname: '/resources' }} value={<>{okSources}<span className="text-lg font-normal text-ink-3"> / {data.sources.length}</span></>} label="来源可用" sub="资源中心 · 未开放" list={false} />
      </div>

      <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="grid min-w-0 gap-3">
          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-tasks">
            <h2 id="ov-tasks" className="mb-2 text-base font-semibold">
              今日优先处理 <span className="text-xs font-normal text-ink-2">{today} · 未完成优先，按时限</span>
            </h2>
            <TaskTable tasks={tasks} today={today} />
          </section>

          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-funnel">
            <h2 id="ov-funnel" className="mb-2.5 text-base font-semibold">
              漏斗 <span className="text-xs font-normal text-ink-2">全部入池线索 · 筛选通过含已确认</span>
            </h2>
            <div className="grid gap-2">
              <FunnelRow to={list({})} label="入池线索" note={`含已淘汰 ${data.funnel.rejected}`} count={data.funnel.entered} max={max} className="bg-pine-1" />
              <PassedRow passed={data.funnel.passed} verified={data.funnel.verified} max={max} />
              <FunnelRow to={list({ status: 'pending' })} label="待核实" note="补证后重算" count={data.funnel.pending} max={max} branch className="bg-amber" />
              <FunnelRow to={list({ status: 'rejected' })} label="淘汰" note="禁止项" count={data.funnel.rejected} max={max} branch className="bg-brick" />
            </div>
            <p className="mt-3 border-l-2 border-border pl-3 text-[13px] text-ink-2">
              入池线索含已淘汰；待核实与淘汰是筛选后的分支，不计入后续阶段。转载与重复运行不增加独立证据数。
            </p>
          </section>
        </div>

        <div className="grid min-w-0 gap-3">
          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-sources">
            <h2 id="ov-sources" className="mb-2 text-base font-semibold">来源健康</h2>
            {data.sources.length === 0 && <p className="text-sm text-ink-2">暂无来源。</p>}
            <ul>
              {data.sources.map((s) => (
                <li key={s.name} className="border-b border-[#e8ebe7] py-2 last:border-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="min-w-0 truncate">{s.name}</span>
                    <SourceStatusBadge status={s.status} />
                  </div>
                  {api.mode === 'mock' && MOCK_SOURCE_NOTE[s.name] && (
                    <p className="mt-0.5 text-xs text-ink-2">{MOCK_SOURCE_NOTE[s.name]}</p>
                  )}
                </li>
              ))}
            </ul>
          </section>

          <section className="rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="ov-metrics">
            <h2 id="ov-metrics" className="text-base font-semibold">核心指标</h2>
            <p className="mt-2 text-sm text-ink-2">暂无数据</p>
            <p className="mt-1 text-xs text-ink-2">
              买家需求确认率与限时有效报价率按入池批次计算，M3 接入成熟批次后显示分子与分母。此处不展示估算值。
            </p>
            <Link to="/analytics" className="mt-2 inline-flex items-center gap-0.5 text-xs text-pine hover:underline">
              查看口径与复算 <ChevronRight className="size-3.5" aria-hidden />
            </Link>
          </section>
        </div>
      </div>
    </>
  )
}

export function OverviewPage() {
  const query = useOverview()
  useReportMeta(query.data?.meta)
  return (
    <QueryState
      query={query}
      label="工作概览"
      skeleton={
        <div className="grid gap-3" aria-hidden>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            {Array.from({ length: 5 }, (_, i) => <div key={i} className="h-[92px] rounded-lg border border-border bg-white" />)}
          </div>
          <div className="h-64 rounded-lg border border-border bg-white" />
          <div className="h-40 rounded-lg border border-border bg-white" />
        </div>
      }
    >
      {(data) => <OverviewView data={data.data} />}
    </QueryState>
  )
}
