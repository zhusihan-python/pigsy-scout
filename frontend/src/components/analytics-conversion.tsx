import { Link } from 'react-router'
import { ArrowUpRight, X } from 'lucide-react'
import {
  analyticsOpportunitiesPath,
  frozenScopeLabel,
  hasFrozenFilters,
  recomputeRate,
  type ConversionStage,
  type DataMode,
  type FrozenConversion,
  type FrozenFilters,
  type FrozenRate,
  type FrozenReportView,
} from '@/api'
import { BUCKET_LABEL, originLabel } from '@/api/real-view'
import { DataNotice } from '@/components/data-notice'
import { Button } from '@/components/ui/button'
import { formatBeijing } from '@/lib/utils'

const PANEL = 'rounded-lg border border-border bg-white px-4 py-3.5'
const SELECT_CLS =
  'h-8 w-full rounded-md border border-border bg-white px-2.5 text-[13px] text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine sm:w-auto sm:min-w-[11rem]'
const LINK_CLS =
  'inline-flex items-center gap-0.5 rounded text-pine underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine'

interface ConversionSectionProps {
  mode: DataMode
  report: FrozenReportView
  filters: FrozenFilters
  onPatchFilters: (patch: Record<string, string | undefined>) => void
}

function QuoteBucketsRow({ conversion }: { conversion: FrozenConversion }) {
  const entries: [string, string, number][] = [
    ['success', BUCKET_LABEL.success ?? '按时有效报价且买家按时推进', conversion.timely_advance],
    ['late_advance', BUCKET_LABEL.late_advance ?? '超期才推进', conversion.late_advance],
    ['only_quote', BUCKET_LABEL.only_quote ?? '只有报价', conversion.only_quote],
    ['no_quote', BUCKET_LABEL.no_quote ?? '没有报价', conversion.no_quote],
  ]
  return (
    <dl className="mt-2.5 grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
      {entries.map(([key, label, count]) => (
        <div key={key} className="rounded-md bg-page px-2.5 py-1.5">
          <dt className="text-ink-2">{label}</dt>
          <dd className="mt-0.5 text-sm font-semibold tabular-nums">{count}</dd>
        </div>
      ))}
      <div className="rounded-md bg-page px-2.5 py-1.5">
        <dt className="text-ink-2">报价时限未满</dt>
        <dd className="mt-0.5 text-sm font-semibold tabular-nums">{conversion.quote_immature}</dd>
      </div>
    </dl>
  )
}

function stageRate(stage: ConversionStage): FrozenRate | null {
  if (stage.denominator === null) return null
  return {
    numerator: stage.count,
    denominator: stage.denominator,
    rate: stage.rate,
    state: stage.state,
  }
}

function StageFunnel({ report, mode }: { report: FrozenReportView; mode: DataMode }) {
  const { conversion, total, applied_filters } = report
  const batchId = applied_filters.batch_id
  const contacted = recomputeRate(total.contacted_confirmation)

  return (
    <div className="mt-3">
      <h3 className="text-sm font-semibold">转化阶段（仅展示证据支持的阶段）</h3>
      <p className="mt-0.5 text-xs text-ink-2">{conversion.evidence_basis}</p>
      <ol className="mt-2.5 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4" aria-label="转化阶段">
        {conversion.stages.map((stage, idx) => {
          const rawRate = stageRate(stage)
          const computed = rawRate ? recomputeRate(rawRate) : null
          const link =
            stage.key === 'pooled'
              ? {
                  to: analyticsOpportunitiesPath(mode, { batch_id: batchId }),
                  label: batchId ? '核对本批线索' : '核对入池线索',
                }
              : stage.key === 'buyer_confirmed'
                ? {
                    to: analyticsOpportunitiesPath(mode, { batch_id: batchId, status: 'verified' }),
                    label: batchId ? '核对本批已确认' : '核对已确认商机',
                  }
                : null

          let ratioPrefix = ''
          if (stage.key === 'buyer_confirmed') ratioPrefix = '买家需求确认率 '
          else if (stage.key === 'valid_quote') ratioPrefix = '限时有效报价覆盖 '
          else if (stage.key === 'timely_advance') ratioPrefix = '限时有效报价率 '

          const detailParts: string[] = []
          if (stage.key === 'pooled') {
            detailParts.push(`观察期已满（成熟分母）${stage.matured}`, `观察期未满（未成熟）${stage.immature}`)
          } else if (stage.key === 'buyer_confirmed') {
            detailParts.push(`已联系 ${conversion.contacted} 条`, `已联系确认率 ${contacted.summary}`, `未成熟 ${stage.immature}`)
          } else {
            detailParts.push(`报价已满（成熟分母）${stage.matured}`, `报价未满 ${stage.immature}`)
            if (stage.late_advance !== null) detailParts.push(`超期才推进 ${stage.late_advance}`)
            if (stage.only_quote !== null) detailParts.push(`只有报价 ${stage.only_quote}`)
            if (stage.no_quote !== null && stage.key === 'timely_advance') detailParts.push(`没有报价 ${stage.no_quote}`)
          }

          return (
            <li key={stage.key} className="flex flex-col justify-between rounded-lg border border-border bg-page/50 p-3">
              <div>
                <div className="flex items-center justify-between gap-2 text-xs text-ink-2">
                  <span>阶段 {idx + 1}</span>
                  {link && (
                    <Link to={link.to} className={LINK_CLS}>
                      {link.label}
                      <ArrowUpRight className="size-3" aria-hidden />
                    </Link>
                  )}
                </div>
                <p className="mt-1 text-sm font-semibold">{stage.label}</p>
                <p className="mt-1 text-xl font-semibold tabular-nums">{stage.count} 条</p>
                {computed && (
                  <p className="mt-1 text-xs font-medium tabular-nums text-ink">
                    {ratioPrefix}
                    {computed.summary}
                    {(computed.mismatch || (stage.key === 'buyer_confirmed' && contacted.mismatch)) && (
                      <span className="ml-1.5 rounded bg-brick-soft px-1 py-0.5 text-brick">服务比率与复算偏差</span>
                    )}
                  </p>
                )}
                {computed && computed.ratio !== null && (
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-border" aria-hidden>
                    <div className="h-full rounded-full bg-pine" style={{ width: `${Math.min(100, Math.max(0, computed.ratio * 100))}%` }} />
                  </div>
                )}
              </div>
              <div className="mt-2 space-y-1 text-xs leading-relaxed text-ink-2 tabular-nums">
                <p>{detailParts.join(' · ')}</p>
                <p className="text-[11px] text-ink-3">{stage.note}</p>
              </div>
            </li>
          )
        })}
      </ol>
      <QuoteBucketsRow conversion={conversion} />
      {conversion.opportunity_ids.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-xs text-ink-2">
          <span>可核对商机标识：</span>
          {conversion.opportunity_ids.slice(0, 5).map((oppId) => (
            <Link
              key={oppId}
              to={analyticsOpportunitiesPath(mode, { batch_id: batchId, selected: oppId })}
              className="rounded bg-page px-1.5 py-0.5 font-mono text-[11px] text-pine underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
              aria-label={`核对冻结商机 ${oppId}`}
            >
              {oppId}
            </Link>
          ))}
          {(conversion.opportunity_ids_total > 5 || conversion.opportunity_ids_truncated) && (
            <span className="text-[11px] text-ink-3 tabular-nums">共 {conversion.opportunity_ids_total} 条去重线索</span>
          )}
        </div>
      )}
    </div>
  )
}

/** 块 1：转化与来源（基于冻结报告 GET /api/v1/metrics，支持批次/来源/配置版本服务端去重筛选并回链商机中心） */
export function AnalyticsConversionSection({ mode, report, filters, onPatchFilters }: ConversionSectionProps) {
  const { filter_options: options, conversion, source_quality } = report
  const active = hasFrozenFilters(filters)

  return (
    <section id="section-conversion" aria-labelledby="heading-conversion" className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id="heading-conversion" className="text-base font-semibold">转化与来源</h2>
          <p className="mt-0.5 text-xs text-ink-2">
            数据来源：冻结报告（{originLabel(report.origin)}） · 冻结截止 {report.cutoff ? `${formatBeijing(report.cutoff)} 北京时间` : '暂无匹配批次'} · 生成 {formatBeijing(report.as_of)} 北京时间
          </p>
        </div>
        <span className="rounded-full border border-pine bg-pine-soft px-2 py-0.5 text-xs font-medium text-pine">
          冻结口径 · 独立响应
        </span>
      </div>

      {/* 适用维度筛选（写入 URL 并传给 GET /api/v1/metrics，服务端按去重线索重算）：批次 / 来源 / 配置版本 */}
      <div role="region" aria-label="冻结报告筛选" className="mt-3 flex flex-wrap items-end gap-2.5 rounded-md border border-border bg-page/60 p-2.5">
        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-batch" className="text-xs font-medium text-ink-2">冻结批次</label>
          <select
            id="filter-batch"
            aria-label="按冻结批次筛选"
            value={filters.batch_id ?? ''}
            onChange={(e) => onPatchFilters({ batch_id: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部批次（跨批合计）</option>
            {filters.batch_id && !options.batches.some((b) => b.batch_id === filters.batch_id) && (
              <option value={filters.batch_id}>{filters.batch_id}（当前筛选）</option>
            )}
            {options.batches.map((b) => (
              <option key={b.batch_id} value={b.batch_id}>{b.label}（{b.batch_id}）</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-source" className="text-xs font-medium text-ink-2">来源</label>
          <select
            id="filter-source"
            aria-label="按来源筛选"
            value={filters.source ?? ''}
            onChange={(e) => onPatchFilters({ source: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部来源</option>
            {filters.source && !options.sources.includes(filters.source) && (
              <option value={filters.source}>{filters.source}（当前筛选）</option>
            )}
            {options.sources.map((src) => (
              <option key={src} value={src}>{src}</option>
            ))}
          </select>
        </div>

        <div className="flex w-full flex-col gap-1 sm:w-auto">
          <label htmlFor="filter-version" className="text-xs font-medium text-ink-2">配置版本</label>
          <select
            id="filter-version"
            aria-label="按配置版本筛选"
            value={filters.config_version ?? ''}
            onChange={(e) => onPatchFilters({ config_version: e.target.value || undefined })}
            className={SELECT_CLS}
          >
            <option value="">全部配置版本</option>
            {filters.config_version && !options.config_versions.includes(filters.config_version) && (
              <option value={filters.config_version}>{filters.config_version}（当前筛选）</option>
            )}
            {options.config_versions.map((ver) => (
              <option key={ver} value={ver}>{ver}</option>
            ))}
          </select>
        </div>

        {active && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => onPatchFilters({ batch_id: undefined, source: undefined, config_version: undefined })}
          >
            <X className="size-3.5" aria-hidden /> 清除冻结筛选
          </Button>
        )}
      </div>

      <div className="mt-3 space-y-1 rounded-md bg-page px-3 py-2 text-xs text-ink-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span>
            当前范围：<strong className="font-medium text-ink">{frozenScopeLabel(report)}</strong>
          </span>
          <span className="tabular-nums">
            跨批合并 {conversion.cross_batch_merged} 条 · 跨来源共同印证 {conversion.multi_source_leads} 条
          </span>
        </div>
        <p className="text-[11px] text-ink-3">归属规则：{report.attribution_rule}</p>
      </div>

      {conversion.leads === 0 ? (
        <div className="mt-3">
          <DataNotice
            kind="empty"
            title={active ? '当前筛选无冻结记录' : '暂无冻结线索记录'}
            action={
              active ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => onPatchFilters({ batch_id: undefined, source: undefined, config_version: undefined })}
                >
                  清除冻结筛选
                </Button>
              ) : undefined
            }
          >
            {active ? '当前批次、来源与配置版本组合下没有去重冻结线索；请调整或清除筛选。' : '已加载的冻结批次中没有可统计的线索记录。'}
          </DataNotice>
        </div>
      ) : (
        <>
          <StageFunnel report={report} mode={mode} />

          {/* 来源质量对照：使用语义卡片列表（不增加额外 table，保持 M3 4 表结构） */}
          <div className="mt-4 border-t border-border pt-3.5">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="text-sm font-semibold">来源质量对照</h3>
              <span className="text-xs text-ink-2">按来源归属规则去重汇总重算，不平均各批比率；分母为 0 显示暂无数据</span>
            </div>
            {source_quality.length === 0 ? (
              <p className="mt-2 text-xs text-ink-2">当前范围没有可展示的来源质量分组。</p>
            ) : (
              <ul className="mt-2.5 grid gap-2.5 lg:grid-cols-2" aria-label="来源质量对照">
                {source_quality.map((row) => {
                  const confirm = recomputeRate(row.confirmation)
                  const contacted = recomputeRate(row.contacted_confirmation)
                  const validQuote = recomputeRate(row.valid_quote_rate)
                  const quote = recomputeRate(row.quote)
                  const targetBatch = row.batch_ids.length === 1 ? row.batch_ids[0] : filters.batch_id
                  return (
                    <li key={row.source} className="rounded-lg border border-border bg-white p-3">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <p className="text-sm font-semibold">{row.source}</p>
                          <p className="text-xs text-ink-2 tabular-nums">
                            入池 {row.leads} 条（成熟 {row.matured} / 未成熟 {row.immature}
                            {row.multi_source_leads > 0 ? ` / 跨来源印证 ${row.multi_source_leads}` : ''}）
                          </p>
                          <p className="mt-0.5 text-[11px] text-ink-3">
                            批次：{row.batch_ids.join('、') || '—'} · 版本：{row.config_versions.join('、') || '—'}
                          </p>
                        </div>
                        <Link to={analyticsOpportunitiesPath(mode, { batch_id: targetBatch })} className={`${LINK_CLS} px-1.5 py-0.5 text-xs font-medium`}>
                          核对商机
                          <ArrowUpRight className="size-3" aria-hidden />
                        </Link>
                      </div>
                      <dl className="mt-2.5 grid grid-cols-1 gap-1.5 text-xs sm:grid-cols-2">
                        <div className="rounded bg-page px-2 py-1.5">
                          <dt className="text-ink-2">买家需求确认率</dt>
                          <dd className="mt-0.5 font-medium tabular-nums">{confirm.summary}</dd>
                        </div>
                        <div className="rounded bg-page px-2 py-1.5">
                          <dt className="text-ink-2">已联系确认率</dt>
                          <dd className="mt-0.5 font-medium tabular-nums">{contacted.summary}</dd>
                        </div>
                        <div className="rounded bg-page px-2 py-1.5">
                          <dt className="text-ink-2">限时有效报价覆盖</dt>
                          <dd className="mt-0.5 font-medium tabular-nums">{validQuote.summary}</dd>
                        </div>
                        <div className="rounded bg-page px-2 py-1.5">
                          <dt className="text-ink-2">限时有效报价率</dt>
                          <dd className="mt-0.5 font-medium tabular-nums">{quote.summary}</dd>
                        </div>
                      </dl>
                      <p className="mt-2 text-xs text-ink-2 tabular-nums">
                        报价分项：按时推进 {row.timely_advance} · 超期才推进 {row.late_advance} · 只有报价 {row.only_quote} · 没有报价 {row.no_quote} · 报价未满 {row.quote_immature}
                      </p>
                      {row.opportunity_ids.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
                          {row.opportunity_ids.slice(0, 3).map((oppId) => (
                            <Link
                              key={oppId}
                              to={analyticsOpportunitiesPath(mode, { batch_id: targetBatch, selected: oppId })}
                              className="rounded bg-page px-1.5 py-0.5 font-mono text-pine underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
                              aria-label={`核对来源 ${row.source} 商机 ${oppId}`}
                            >
                              {oppId}
                            </Link>
                          ))}
                          {(row.opportunity_ids_total > 3 || row.opportunity_ids_truncated) && (
                            <span className="tabular-nums">共 {row.opportunity_ids_total} 条</span>
                          )}
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  )
}
