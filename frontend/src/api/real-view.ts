// 把 M3-A 发布的真实接口（api/openapi.json）映射为界面展示模型。只做字段搬运与标签，不重算业务口径。
import { DATA_ORIGIN_LABEL, type MetricKey, type MetricsView, type MetricView, type ScoutPageView, type ScoutView } from './contract'
import type { FrozenBlock, FrozenReportView } from './analytics'
import type { components } from './schema.d.ts'

type S<T extends keyof components['schemas']> = components['schemas'][T]
/** 批次、来源分组、配置版本分组与合计共用的指标块（批次与合计的报价块没有 state） */
type Counts = Pick<S<'SourceGroup'>, 'confirmation' | 'contacted_confirmation'> & {
  immature: number
  quote_immature: number
  quote: { numerator: number; denominator: number; rate: number | null; state?: 'ok' | 'no_data' }
}

export const RUN_LABEL: Record<string, string> = { succeeded: '运行成功', failed: '运行失败', running: '运行中', queued: '排队中', blocked: '已阻塞' }
export const BUCKET_LABEL: Record<string, string> = {
  success: '按时有效报价且买家按时推进',
  late_advance: '超期才推进',
  only_quote: '只有报价',
  no_quote: '没有报价',
}
const QUOTE_STATUS_LABEL: Record<string, string> = {
  success: '限时内有效报价且买家推进',
  late_advance: '超期推进',
  only_quote: '只有报价',
  no_quote: '没有报价',
  pending: '报价时限未满',
  not_confirmed: '未获买家确认，未进入报价',
}
const VALIDATION_LABEL: Record<string, string> = {
  pending: '待处理',
  advanced: '买家已推进',
  rejected: '买家已拒绝',
  expired: '已超时',
  withdrawn: '已撤回',
}
/** 词汇表之外的值原样显示 */
const label = (table: Record<string, string>, value: string | null): string | null => (value === null || value === '' ? null : (table[value] ?? value))
export const quoteStatusLabel = (value: string | null) => label(QUOTE_STATUS_LABEL, value)
export const validationLabel = (value: string | null) => label(VALIDATION_LABEL, value)

export function toScouts(data: S<'ScoutsData'>): ScoutPageView {
  return {
    total: data.total,
    enabled: data.enabled,
    items: data.items.map((s): ScoutView => {
      const run = s.last_run
      // 词汇表之外的状态原样显示，不归到成功或失败
      const status = s.last_run_status === 'unknown' ? null : s.last_run_status || run?.status || null
      return {
        id: s.scout_id,
        name: s.name,
        enabled: s.config_enabled,
        next_run_at: s.next_run_at,
        last_run: run
          ? {
              status: status ?? (run.failure ? 'failed' : null),
              at: run.finished_at ?? run.started_at,
              failure: run.failure
                ? `${run.failure.failed_steps} 步失败${run.failure.sources.length > 0 ? `：${run.failure.sources.join('、')}` : ''}`
                : null,
            }
          : null,
      }
    }),
  }
}

type Base = Pick<MetricView, 'batch' | 'group' | 'config_version' | 'cutoff'>

function blockRows(base: Base, block: Counts): MetricView[] {
  // 批次与合计的报价块契约里没有 state，按分母是否为 0 判定
  const row = (metric: MetricKey, rate: Counts['quote'], immature: number): MetricView => ({
    ...base,
    metric,
    numerator: rate.numerator,
    denominator: rate.denominator,
    rate: rate.rate,
    state: rate.state ?? (rate.denominator === 0 ? 'no_data' : 'ok'),
    immature,
  })
  return [row('confirm', block.confirmation, block.immature), row('contacted_confirm', block.contacted_confirmation, block.immature), row('quote', block.quote, block.quote_immature)]
}

/** 批次、来源、配置版本与合计各自成段；读取失败的批次单列原因 */
export function toMetrics(data: S<'MetricsData'>): MetricsView {
  const notes: string[] = []
  const quotes: MetricsView['quotes'] = []
  const batchRows: MetricView[] = []
  const sourceRows: MetricView[] = []
  const versionRows: MetricView[] = []
  for (const batch of data.batches) {
    const base: Base = { batch: batch.label, group: '批次全部线索', config_version: null, cutoff: batch.cutoff }
    batchRows.push(...blockRows(base, batch))
    notes.push(
      `${batch.label}（${batch.batch_id}）：入池窗口 ${batch.pooled_from} 至 ${batch.pooled_to}，观察期 ${batch.observation_hours} 小时，报价时限 ${batch.quote_hours} 小时，数据类别 ${batch.data_class}。`,
    )
    quotes.push({ batch: batch.label, group: base.group, buckets: batch.quote.buckets })
    for (const g of batch.by_source) {
      sourceRows.push(...blockRows({ ...base, group: `来源：${g.source}` }, g))
      quotes.push({ batch: batch.label, group: `来源：${g.source}`, buckets: g.quote.buckets })
    }
    for (const g of batch.by_config_version) versionRows.push(...blockRows({ ...base, group: '该配置版本', config_version: g.config_version }, g))
  }
  const total = data.total
  const totalBase: Base = { batch: '跨批合计', group: `共 ${total.batches} 批 · ${total.attribution} · 跨批合并 ${total.cross_batch_merged} 条`, config_version: null, cutoff: data.as_of }
  const totalRows = blockRows(totalBase, total)
  quotes.push({ batch: totalBase.batch, group: totalBase.group, buckets: total.quote.buckets })
  for (const g of data.by_source) {
    sourceRows.push(...blockRows({ ...totalBase, group: `来源：${g.source}` }, g))
    quotes.push({ batch: totalBase.batch, group: `来源：${g.source}`, buckets: g.quote.buckets })
  }
  for (const g of data.by_config_version) versionRows.push(...blockRows({ ...totalBase, group: '该配置版本', config_version: g.config_version }, g))
  const cutoff = data.batches.reduce((latest, b) => (b.cutoff > latest ? b.cutoff : latest), '')
  const frozenBlock = (raw: Counts & { leads: number; matured: number; contacted: number; contacted_confirmed: number; confirmed: number; quote_confirmed: number; quote: Counts['quote'] & { buckets: Record<string, number>; immature?: number } }): FrozenBlock => ({
    leads: raw.leads,
    matured: raw.matured,
    immature: raw.immature,
    contacted: raw.contacted,
    contacted_confirmed: raw.contacted_confirmed,
    confirmed: raw.confirmed,
    quote_confirmed: raw.quote_confirmed,
    quote_immature: raw.quote_immature,
    confirmation: { ...raw.confirmation, state: raw.confirmation.state ?? (raw.confirmation.denominator === 0 ? 'no_data' : 'ok') },
    contacted_confirmation: { ...raw.contacted_confirmation, state: raw.contacted_confirmation.state ?? (raw.contacted_confirmation.denominator === 0 ? 'no_data' : 'ok') },
    quote: {
      numerator: raw.quote.numerator,
      denominator: raw.quote.denominator,
      rate: raw.quote.rate,
      state: raw.quote.state ?? (raw.quote.denominator === 0 ? 'no_data' : 'ok'),
      immature: raw.quote.immature ?? raw.quote_immature,
      buckets: { ...raw.quote.buckets },
    },
  })
  const bySourceMap = new Map(data.by_source.map((g) => [g.source, g]))
  const zeroQuote = total.quote.denominator === 0
  const syncedValidQuoteRate = zeroQuote
    ? { numerator: 0, denominator: 0, rate: null, state: 'no_data' as const }
    : data.conversion.valid_quote_rate
  const syncedConversion: FrozenReportView['conversion'] = {
    ...data.conversion,
    valid_quote_rate: syncedValidQuoteRate,
    stages: data.conversion.stages.map((stage) => {
      if (stage.key === 'buyer_confirmed') {
        return {
          ...stage,
          count: total.confirmation.numerator,
          denominator: total.confirmation.denominator,
          rate: total.confirmation.rate,
          state: total.confirmation.state ?? (total.confirmation.denominator === 0 ? 'no_data' : 'ok'),
        }
      }
      if (stage.key === 'valid_quote') {
        return {
          ...stage,
          count: syncedValidQuoteRate.numerator,
          denominator: syncedValidQuoteRate.denominator,
          rate: syncedValidQuoteRate.rate,
          state: syncedValidQuoteRate.state,
        }
      }
      if (stage.key === 'timely_advance') {
        return {
          ...stage,
          count: total.quote.numerator,
          denominator: total.quote.denominator,
          rate: total.quote.rate,
          state: total.quote.denominator === 0 ? 'no_data' : 'ok',
        }
      }
      return stage
    }),
  }
  const syncedSourceQuality: FrozenReportView['source_quality'] = data.source_quality.map((row) => {
    const matched = bySourceMap.get(row.source)
    if (!matched) return row
    return {
      ...row,
      confirmation: matched.confirmation,
      contacted_confirmation: matched.contacted_confirmation,
      quote: matched.quote,
      valid_quote_rate:
        matched.quote.denominator === 0 ? { numerator: 0, denominator: 0, rate: null, state: 'no_data' as const } : row.valid_quote_rate,
    }
  })

  const report: FrozenReportView = {
    origin: data.data_origin,
    as_of: data.as_of,
    cutoff,
    applied_filters: data.applied_filters,
    filter_options: data.filter_options,
    attribution_rule: data.attribution_rule,
    conversion: syncedConversion,
    source_quality: syncedSourceQuality,
    batches: data.batches.map((b) => ({
      ...frozenBlock(b),
      batch_id: b.batch_id,
      label: b.label,
      cutoff: b.cutoff,
      observation_hours: b.observation_hours,
      quote_hours: b.quote_hours,
      pooled_from: b.pooled_from,
      pooled_to: b.pooled_to,
      data_class: b.data_class,
      source_connector: b.source_connector,
      by_source: b.by_source.map((g) => ({ source: g.source, ...frozenBlock(g) })),
      by_config_version: b.by_config_version.map((g) => ({ config_version: g.config_version, ...frozenBlock(g) })),
    })),
    total: {
      ...frozenBlock(total),
      batches: total.batches,
      cross_batch_merged: total.cross_batch_merged,
      attribution: total.attribution,
    },
    by_source: data.by_source.map((g) => ({ source: g.source, ...frozenBlock(g) })),
    by_config_version: data.by_config_version.map((g) => ({ config_version: g.config_version, ...frozenBlock(g) })),
    unavailable: data.unavailable.map((u) => ({
      batch_id: u.batch_id,
      label: u.label,
      reason_code: u.reason_code ?? null,
      reason: u.reason ?? u.reason_code ?? '原因未知',
    })),
  }
  return {
    origin: data.data_origin,
    as_of: data.as_of,
    // 契约没有汇总截止字段：取各批冻结截止的最晚值，没有批次时用生成时间
    cutoff,
    sections: [
      { title: '按批次', rows: batchRows },
      { title: '按来源', rows: sourceRows },
      { title: '按配置版本', rows: versionRows },
      { title: '跨批合计', rows: totalRows },
    ],
    notes,
    quotes,
    unavailable: data.unavailable.map((u) => ({ batch: u.label, reason: u.reason ?? u.reason_code ?? '原因未知' })),
    report,
  }
}

export const originLabel = (origin: MetricsView['origin']) => DATA_ORIGIN_LABEL[origin] ?? origin
