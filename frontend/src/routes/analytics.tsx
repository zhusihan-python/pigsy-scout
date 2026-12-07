import { apiFor, type MetricsView } from '@/api'
import { formatBeijing } from '@/lib/utils'
import { BUCKET_LABEL, originLabel } from '@/api/real-view'
import { MetricsTable } from '@/components/metrics-table'
import { DataNotice } from '@/components/data-notice'
import { QueryState } from '@/components/data-state'
import { useLegacyUrl, useMetrics } from '@/hooks'
import { useReportMeta } from '@/meta-context'
import { useDataMode } from '@/data-mode'
import { LegacyButton } from './scouts'

const DEFINITIONS = [
  ['买家需求确认率', '观察期内取得买家明确确认的线索数 ÷ 同批观察期已满的入池线索数。分母含未联系、未回复和已否认的线索。'],
  ['已联系线索中的确认率', '已确认的线索数 ÷ 同批已联系的线索数，用于诊断跟进覆盖率。'],
  ['限时有效报价率', '报价时限内同时满足有效报价和买家愿意推进的需求数 ÷ 同批报价时限已满的已确认需求数。超期推进单列。'],
] as const

/** 核心指标：按入池批次、来源、配置版本与合计分段，比率为界面复算；未成熟与零分母分开展示 */
export function AnalyticsPage() {
  const mode = useDataMode()
  const api = apiFor(mode)
  const query = useMetrics(mode)
  useReportMeta(query.data?.meta, query.isError, query.data ? originLabel(query.data.data.origin) : null)
  const { url } = useLegacyUrl()
  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">数据分析</h1>
      <p className="mt-1 mb-3.5 text-xs text-ink-2">
        按入池批次冻结配置版本与截止时间，按需求去重，不平均各批次比率。筛选通过不等于买家确认。
      </p>
      {api.getMetrics ? (
        <QueryState query={query} label="核心指标" skeleton={<div className="h-64 rounded-lg border border-border bg-white" aria-hidden />}>
          {({ data }) => <MetricsViewSections view={data} compact={false} />}
        </QueryState>
      ) : (
        <DataNotice kind="no_data" title="演示数据不含成熟批次" action={url && <LegacyButton url={url} />}>
          买家需求确认率与限时有效报价率只按真实批次复算，此处不展示估算值或示例数字。
        </DataNotice>
      )}
      <section className="mt-3 rounded-lg border border-border bg-white px-4 py-3.5" aria-labelledby="an-def">
        <h2 id="an-def" className="mb-2 text-base font-semibold">口径</h2>
        <dl className="grid gap-2 text-[13px]">
          {DEFINITIONS.map(([name, text]) => (
            <div key={name} className="grid gap-0.5 sm:grid-cols-[10.5rem_minmax(0,1fr)] sm:gap-3">
              <dt className="font-medium">{name}</dt>
              <dd className="text-ink-2">{text}</dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  )
}

const PANEL = 'rounded-lg border border-border bg-white px-4 py-3.5'

/** 指标分段。概览卡片（compact）只看按批次与合计；数据分析页列出全部范围、口径与报价分布 */
export function MetricsViewSections({ view, compact }: { view: MetricsView; compact: boolean }) {
  const sections = compact ? view.sections.filter((s) => s.title !== '按来源' && s.title !== '按配置版本') : view.sections
  const all = view.sections.flatMap((s) => s.rows)
  const matured = all.some((r) => r.metric === 'confirm' && r.denominator > 0)
  return (
    // 子项最小宽度为 0：宽表格在自己的容器里滚动，不撑破所在栏
    <div className="grid min-w-0 grid-cols-1 gap-3">
      <p className="text-xs text-ink-2" data-origin={view.origin}>
        来源：{originLabel(view.origin)} · 汇总截止 {formatBeijing(view.cutoff)} 北京时间 · 生成 {formatBeijing(view.as_of)} 北京时间
      </p>
      {view.unavailable.length > 0 && (
        <ul className="grid gap-1" aria-label="不可用批次">
          {view.unavailable.map((u) => (
            <li key={u.batch} className="rounded-md bg-brick-soft px-2 py-1.5 text-xs text-brick">
              批次「{u.batch}」不可用：{u.reason}
            </li>
          ))}
        </ul>
      )}
      {!matured && (
        <DataNotice kind={all.length === 0 ? 'empty' : 'immature'} title={all.length === 0 ? '暂无成熟批次' : '尚无观察期已满的线索'}>
          {all.length === 0 ? '没有可复算的指标记录。' : '分母为 0，不计算比率；未成熟需求见各段「未成熟」列。'}
        </DataNotice>
      )}
      {sections.map((section) =>
        section.rows.length === 0 ? null : (
          <section key={section.title} className={PANEL} aria-label={section.title}>
            {!compact && <h2 className="mb-2 text-base font-semibold">{section.title}</h2>}
            <MetricsTable metrics={section.rows} />
          </section>
        ),
      )}
      {!compact && view.notes.length > 0 && (
        <section className={PANEL} aria-label="口径参数">
          <h2 className="mb-2 text-base font-semibold">口径参数</h2>
          <ul className="grid gap-1 text-xs text-ink-2">
            {view.notes.map((note) => <li key={note}>{note}</li>)}
          </ul>
        </section>
      )}
      {!compact && (
        <section className={PANEL} aria-label="报价分布">
          <h2 className="mb-2 text-base font-semibold">报价分布 <span className="text-xs font-normal text-ink-2">报价时限已满的已确认需求，按需求计</span></h2>
          <ul className="grid gap-1.5 text-[13px]">
            {view.quotes.map((q) => (
              <li key={`${q.batch}|${q.group}`} className="flex flex-wrap gap-x-3 gap-y-0.5">
                <span className="font-medium">{q.batch} · {q.group}</span>
                {Object.entries(q.buckets).map(([bucket, count]) => (
                  <span key={bucket} className="tabular-nums text-ink-2">{BUCKET_LABEL[bucket] ?? bucket} {count}</span>
                ))}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
