import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import {
  SCOUT_PARAM,
  apiFor,
  hasFrozenFilters,
  hasWorkbenchFilters,
  patchAnalyticsParams,
  readAnalyticsFilters,
  type FrozenFilters,
  type MetricsView,
  type MetricView,
} from '@/api'
import { BUCKET_LABEL, originLabel } from '@/api/real-view'
import { AnalyticsConversionSection } from '@/components/analytics-conversion'
import { AnalyticsWorkbenchSections } from '@/components/analytics-workbench'
import { DataNotice } from '@/components/data-notice'
import { ErrorCard, QueryState } from '@/components/data-state'
import { MetricsTable } from '@/components/metrics-table'
import { Button } from '@/components/ui/button'
import { useDataMode } from '@/data-mode'
import { useAnalyticsAccess, useLegacyUrl, useMetrics, useWorkbenchAnalytics, type AnalyticsAccess } from '@/hooks'
import { formatBeijing } from '@/lib/utils'
import { useReportMeta } from '@/meta-context'
import { LegacyButton } from './scouts'

const DEFINITIONS = [
  ['买家需求确认率', '观察期内取得买家明确确认的线索数 ÷ 同批观察期已满的入池线索数。分母含未联系、未回复和已否认的线索。'],
  ['已联系线索中的确认率', '已确认的线索数 ÷ 同批已联系的线索数，用于诊断跟进覆盖率。'],
  ['限时有效报价率', '报价时限内同时满足有效报价和买家愿意推进的需求数 ÷ 同批报价时限已满的已确认需求数。超期推进单列。'],
  ['工作台实时状态', 'Scout 运行次数、去重商机数与验证进度来自当前工作台记录，用于排查运行与跟进；实时状态不得替代冻结报告的成熟率。'],
  ['项目净收益偏差', '实际净收益减去冻结预估净收益，按项目、口径与完整周期分别取最新实际记录（补货支持多周期分列），按数据性质、币种、收益周期、首批与补货分列，不混算；缺失实际或不可比项目单列，未知不填零。'],
] as const

const PANEL = 'rounded-lg border border-border bg-white px-4 py-3.5'

const JUMP_LINKS = [
  { href: '#section-conversion', label: '转化与来源' },
  { href: '#section-scouts', label: 'Scout 效能' },
  { href: '#section-projects', label: '项目收益' },
  { href: '#section-m3-metrics', label: 'M3 指标明细' },
  { href: '#an-def', label: '口径说明' },
] as const

function filterSectionRows(title: string, rows: MetricView[], filters: FrozenFilters | undefined): MetricView[] {
  if (!filters || !hasFrozenFilters(filters)) return rows
  // 服务端已按 batch_id / source / config_version 过滤 total 与批次集合；
  // 仅对「按来源」「按配置版本」明细表过滤批内其它来源/版本行，保留「按批次」与「跨批合计」。
  if (title === '按来源' && filters.source) return rows.filter((row) => row.group === `来源：${filters.source}`)
  if (title === '按配置版本' && filters.config_version) return rows.filter((row) => row.config_version === filters.config_version)
  return rows
}

function WorkbenchAccessState({ access }: { access: AnalyticsAccess }) {
  if (access.settling) {
    return (
      <div aria-busy="true" aria-live="polite" className="rounded-lg border border-border bg-white px-4 py-6 text-xs text-ink-2">
        正在确认工作台分析能力…
      </div>
    )
  }
  if (access.failed) {
    return <ErrorCard error={access.error} onRetry={access.retry} title="工作台能力读取失败" />
  }
  if (access.kind === 'demo') {
    return (
      <DataNotice kind="unavailable" title="演示数据不含工作台分析">
        {access.note}
      </DataNotice>
    )
  }
  if (access.kind === 'readonly') {
    return (
      <div role="note" data-readonly="true" data-notice="unconfigured" className={PANEL}>
        <p className="text-sm font-medium">工作台分析暂不可用（当前为只读 / 未开放管理实例）</p>
        <p className="mt-1 text-xs text-ink-2">
          {access.note}
          {access.reason ? ` 服务端原因：${access.reason}` : ''}
        </p>
      </div>
    )
  }
  return (
    <DataNotice kind="unconfigured" title={access.kind === 'unwired' ? '工作台分析尚未接入' : '工作台分析未配置'}>
      {access.note}
    </DataNotice>
  )
}

/**
 * 数据分析（M8 扩展）：保留 M3 核心指标表与口径说明，提供「转化与来源」「Scout 效能」「项目收益」三块。
 * 冻结报告（/api/v1/metrics）与工作台分析（/api/v1/admin/analytics）完全独立加载和重试，不跨库拼接。
 */
export function AnalyticsPage() {
  const [params, setParams] = useSearchParams()
  const mode = useDataMode()
  const api = apiFor(mode)
  const searchKey = params.toString()
  const filters = useMemo(() => readAnalyticsFilters(new URLSearchParams(searchKey)), [searchKey])

  const patchFilters = useCallback(
    (patch: Record<string, string | undefined>) =>
      setParams((prev) => patchAnalyticsParams(prev, patch), { preventScrollReset: true }),
    [setParams],
  )

  const clearFrozenFilters = useCallback(
    () => patchFilters({ batch_id: undefined, source: undefined, config_version: undefined }),
    [patchFilters],
  )
  const clearWorkbenchFilters = useCallback(
    () =>
      patchFilters({
        [SCOUT_PARAM]: undefined,
        version_id: undefined,
        path_type: undefined,
        data_class: undefined,
        currency: undefined,
        scope: undefined,
        window_from: undefined,
        window_to: undefined,
      }),
    [patchFilters],
  )

  // 数据源 1：冻结报告（M3/M8 GET /api/v1/metrics，服务端按冻结筛选去重重算）
  const metricsQuery = useMetrics(mode, filters.frozen)
  // 数据源 2：工作台分析（M8 GET /api/v1/admin/analytics），完全独立加载与重试
  const access = useAnalyticsAccess(mode)
  const workbenchQuery = useWorkbenchAnalytics(mode, filters.workbench, access.readable)

  // 页头来源标识：任一已加载即上报；回放工作台挂载时优先标明隔离回放，避免误示为真实运营
  const hasMetrics = metricsQuery.data !== undefined
  const hasWorkbench = access.readable && workbenchQuery.data !== undefined
  const wbOrigin = hasWorkbench ? (workbenchQuery.data!.data.replay_only ? 'replay' : 'workbench') : access.origin
  const reportedMeta =
    hasWorkbench && (wbOrigin === 'replay' || !hasMetrics)
      ? workbenchQuery.data!.meta
      : hasMetrics
        ? metricsQuery.data!.meta
        : undefined
  const reportedOrigin =
    hasWorkbench && (wbOrigin === 'replay' || !hasMetrics)
      ? wbOrigin
      : hasMetrics
        ? originLabel(metricsQuery.data!.data.origin)
        : access.origin
  const metricsActive = api.getMetrics !== undefined
  const workbenchActive = access.readable
  const bothFailed =
    (metricsActive ? metricsQuery.isError : true) &&
    (workbenchActive ? workbenchQuery.isError : access.failed || !access.settling)
  const allIdle = !metricsActive && !workbenchActive && !access.settling && !access.failed
  useReportMeta(reportedMeta, reportedMeta === undefined && !allIdle && bothFailed, reportedOrigin, allIdle)

  const { url } = useLegacyUrl()

  return (
    <div className="grid min-w-0 grid-cols-1 gap-4">
      <div>
        <h1 className="text-[22px] font-semibold tracking-tight">数据分析</h1>
        <p className="mt-1 text-xs text-ink-2">
          冻结报告按入池批次冻结配置版本与截止时间、按需求去重，不平均各批比率；工作台统计反映当前运行与项目收支对照，两类数据独立加载、不跨库拼接。
        </p>
        <nav aria-label="分析区块" className="mt-2.5 flex flex-wrap gap-1.5">
          {JUMP_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              className="inline-flex h-7 items-center rounded-md border border-border bg-white px-2.5 text-xs font-medium text-ink-2 hover:border-pine hover:text-pine focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
            >
              {item.label}
            </a>
          ))}
        </nav>
      </div>

      {/* ===== 独立数据源 A：冻结报告（转化与来源 + 保留的 M3 指标表） ===== */}
      <div aria-label="冻结报告区域" data-analytics-source="frozen" className="grid min-w-0 grid-cols-1 gap-3">
        {api.getMetrics ? (
          <>
            <QueryState
              query={metricsQuery}
              label="冻结报告（核心指标）"
              skeleton={<div className="h-64 rounded-lg border border-border bg-white" aria-hidden />}
            >
              {({ data }) => (
                <div className="grid min-w-0 grid-cols-1 gap-3">
                  {data.report && (
                    <AnalyticsConversionSection
                      mode={mode}
                      report={data.report}
                      filters={filters.frozen}
                      onPatchFilters={patchFilters}
                    />
                  )}
                  <div id="section-m3-metrics" className="grid min-w-0 grid-cols-1 gap-3">
                    <MetricsViewSections view={data} compact={false} filters={filters.frozen} />
                  </div>
                </div>
              )}
            </QueryState>
            {metricsQuery.isError && hasFrozenFilters(filters.frozen) && (
              <div>
                <Button type="button" variant="outline" size="sm" onClick={clearFrozenFilters}>
                  清除冻结筛选
                </Button>
              </div>
            )}
          </>
        ) : (
          <DataNotice kind="no_data" title="演示数据不含成熟批次" action={url && <LegacyButton url={url} />}>
            买家需求确认率与限时有效报价率只按真实批次复算，此处不展示估算值或示例数字。
          </DataNotice>
        )}
      </div>

      {/* ===== 独立数据源 B：工作台分析（Scout 效能 + 项目收益） ===== */}
      <div aria-label="工作台分析区域" data-analytics-source="workbench" className="grid min-w-0 grid-cols-1 gap-3">
        {access.readable ? (
          <>
            <QueryState
              query={workbenchQuery}
              label="工作台分析"
              skeleton={
                <div className="grid gap-3" aria-hidden>
                  <div className="h-44 rounded-lg border border-border bg-white" />
                  <div className="h-44 rounded-lg border border-border bg-white" />
                </div>
              }
            >
              {({ data }) => (
                <AnalyticsWorkbenchSections
                  mode={mode}
                  data={data}
                  filters={filters.workbench}
                  onPatchFilters={patchFilters}
                />
              )}
            </QueryState>
            {workbenchQuery.isError && hasWorkbenchFilters(filters.workbench) && (
              <div>
                <Button type="button" variant="outline" size="sm" onClick={clearWorkbenchFilters}>
                  清除工作台筛选
                </Button>
              </div>
            )}
          </>
        ) : (
          <WorkbenchAccessState access={access} />
        )}
      </div>

      {/* ===== 保留的口径说明 ===== */}
      <section className={PANEL} aria-labelledby="an-def">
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
    </div>
  )
}

/** 指标分段。概览卡片（compact）只看按批次与合计；数据分析页列出全部范围、口径与报价分布 */
export function MetricsViewSections({
  view,
  compact,
  filters,
}: {
  view: MetricsView
  compact: boolean
  filters?: FrozenFilters
}) {
  const sections = compact ? view.sections.filter((s) => s.title !== '按来源' && s.title !== '按配置版本') : view.sections
  const all = view.sections.flatMap((s) => s.rows)
  const matured = all.some((r) => r.metric === 'confirm' && r.denominator > 0)
  const filtering = Boolean(filters && hasFrozenFilters(filters))

  return (
    // 子项最小宽度为 0：宽表格在自己的容器里滚动，不撑破所在栏
    <div className="grid min-w-0 grid-cols-1 gap-3">
      <p className="text-xs text-ink-2" data-origin={view.origin}>
        来源：{originLabel(view.origin)} · 汇总截止 {view.cutoff ? `${formatBeijing(view.cutoff)} 北京时间` : '暂无匹配批次'} · 生成 {formatBeijing(view.as_of)} 北京时间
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
      {filtering && !compact && (
        <p className="text-xs text-ink-2">
          下方 M3 核心指标明细由服务端按当前冻结筛选返回；「按批次」保留所选批次的整批冻结口径，「跨批合计」与上方转化块为当前筛选口径下的去重复算。
        </p>
      )}
      {sections.map((section) => {
        const rows = compact ? section.rows : filterSectionRows(section.title, section.rows, filters)
        return rows.length === 0 ? null : (
          <section key={section.title} className={PANEL} aria-label={section.title}>
            {!compact && <h2 className="mb-2 text-base font-semibold">{section.title}</h2>}
            <MetricsTable metrics={rows} />
          </section>
        )
      })}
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
