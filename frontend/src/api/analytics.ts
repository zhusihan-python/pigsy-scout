// M8 数据分析接缝：冻结报告（M3/M8 GET /api/v1/metrics）与工作台分析（M8 GET /api/v1/admin/analytics）
// 契约类型均直接投影自 api/openapi.json（经 npm run gen:api 生成 schema.d.ts），并附运行时形状校验 ANALYTICS_CHECKS。
// 冻结报告与工作台分析保持两条完全独立的数据流，绝不跨库拼接，也不平均百分比或用 0 替代未知。
import { isRecord, PATH_LABEL, PATH_TYPES, shape, str, type Check, type DataMode, type PathType, type Status } from './contract'
import { SCOUT_STATUS_LABEL } from './manage'
import { SCOUT_PARAM } from './opportunity-center'
import { projectPath, SCOPE_LABEL, stageLabel } from './projects'
import type { components } from './schema.d.ts'
import { withMode } from '@/data-mode'

type W<T extends keyof components['schemas']> = components['schemas'][T]

// ===== 冻结报告结构化投影（源自 GET /api/v1/metrics，不跨库拼接）=====

export type FrozenRate = W<'Metric'>
export type FrozenQuoteRate = Omit<W<'QuoteMetric'>, 'state'> & { state: 'ok' | 'no_data' }
export type MetricsFilters = W<'MetricsFilters'>
export type MetricsBatchOption = W<'MetricsBatchOption'>
export type MetricsFilterOptions = W<'MetricsFilterOptions'>
export type ConversionStage = W<'ConversionStage'>
export type FrozenConversion = W<'FrozenConversion'>
export type SourceQualityRow = W<'SourceQualityRow'>

export interface FrozenBlock {
  leads: number
  matured: number
  immature: number
  contacted: number
  contacted_confirmed: number
  confirmed: number
  quote_confirmed: number
  quote_immature: number
  confirmation: FrozenRate
  contacted_confirmation: FrozenRate
  quote: FrozenQuoteRate
}

export interface FrozenSourceRow extends FrozenBlock {
  source: string
}

export interface FrozenVersionRow extends FrozenBlock {
  config_version: string
}

export interface FrozenBatchView extends FrozenBlock {
  batch_id: string
  label: string
  cutoff: string
  observation_hours: number
  quote_hours: number
  pooled_from: string
  pooled_to: string
  data_class: string
  source_connector: string
  by_source: FrozenSourceRow[]
  by_config_version: FrozenVersionRow[]
}

export interface FrozenUnavailableBatch {
  batch_id: string
  label: string
  reason_code: string | null
  reason: string
}

export interface FrozenReportView {
  origin: 'operational'
  as_of: string
  cutoff: string
  applied_filters: MetricsFilters
  filter_options: MetricsFilterOptions
  attribution_rule: string
  conversion: FrozenConversion
  source_quality: SourceQualityRow[]
  batches: FrozenBatchView[]
  total: FrozenBlock & {
    batches: number
    cross_batch_merged: number
    attribution: string
  }
  by_source: FrozenSourceRow[]
  by_config_version: FrozenVersionRow[]
  unavailable: FrozenUnavailableBatch[]
}

// ===== 工作台分析契约投影（GET /api/v1/admin/analytics，直接投影自 schema.d.ts）=====

export const ANALYTICS_DATA_CLASSES = ['operational', 'simulated'] as const satisfies readonly NonNullable<
  W<'AnalyticsAppliedFilters'>['data_class']
>[]
export type AnalyticsDataClass = NonNullable<W<'AnalyticsAppliedFilters'>['data_class']>
export const ANALYTICS_DATA_CLASS_LABEL: Record<AnalyticsDataClass, string> = {
  operational: '运营数据',
  simulated: '模拟数据（回放）',
}

export const REVENUE_SCOPES = ['primary', 'restock'] as const satisfies readonly NonNullable<W<'AnalyticsAppliedFilters'>['scope']>[]
export type RevenueScope = NonNullable<W<'AnalyticsAppliedFilters'>['scope']>
export const REVENUE_SCOPE_LABEL: Record<RevenueScope, string> = {
  primary: '首批/整批',
  restock: '补货',
}

export type AnalyticsMetric = W<'AnalyticsMetric'>
export type AnalyticsAppliedFilters = W<'AnalyticsAppliedFilters'>
export type AnalyticsVersionOption = W<'AnalyticsVersionOption'>
export type AnalyticsScoutOption = W<'AnalyticsScoutOption'>
export type AnalyticsFilterOptions = W<'AnalyticsFilterOptions'>
export type AnalyticsTimeRange = W<'AnalyticsTimeRange'>
export type CollectionRunCounts = W<'CollectionRunCounts'>
export type ScheduleRunCounts = W<'ScheduleRunCounts'>
export type ValidationProgressCounts = W<'ValidationProgressCounts'>
export type ScoutVersionEfficacy = W<'ScoutVersionEfficacy'>
export type ScoutEfficacyItem = W<'ScoutEfficacyItem'>
export type ScoutEfficacySummary = W<'ScoutEfficacySummary'>
export type ScoutEfficacyBlock = W<'ScoutEfficacyBlock'>
export type ProjectVarianceItem = W<'ProjectVarianceItem'>
export type ProjectVarianceGroup = W<'ProjectVarianceGroup'>
export type ProjectProfitSummary = W<'ProjectProfitSummary'>
export type ProjectProfitBlock = W<'ProjectProfitBlock'>
export type AdminAnalyticsData = W<'AdminAnalyticsData'>

/** 工作台只读分析查询参数（与 GET /api/v1/admin/analytics 契约一致） */
export interface WorkbenchAnalyticsQuery {
  data_class?: AnalyticsDataClass
  scout_id?: string
  version_id?: string
  path_type?: PathType
  currency?: string
  scope?: RevenueScope
  window_from?: string
  window_to?: string
}

export interface AnalyticsEnvelope<T> {
  data: T
  meta: { mode: string; as_of: string }
}

export interface AnalyticsCenterApi {
  getWorkbench: (query: WorkbenchAnalyticsQuery, signal?: AbortSignal) => Promise<AnalyticsEnvelope<AdminAnalyticsData>>
}

// ===== 运行时形状校验（响应到达时核对关键契约字段，不符则抛 contract_mismatch，不回退样例）=====

const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const num: Check = (v, p) => (typeof v === 'number' && Number.isFinite(v) ? null : `${p} 应为有限数字`)
const bool: Check = (v, p) => (typeof v === 'boolean' ? null : `${p} 应为布尔值`)
const nullable =
  (check: Check): Check =>
  (v, p) =>
    v === null ? null : check(v, p)
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    typeof v === 'string' && values.includes(v) ? null : `${p} 应为 ${values.join(' | ')}`
const list =
  (item: Check): Check =>
  (v, p) => {
    if (!Array.isArray(v)) return `${p} 应为数组`
    for (const [i, entry] of v.entries()) {
      const problem = item(entry, `${p}[${i}]`)
      if (problem) return problem
    }
    return null
  }

const DATA_CLASS_CHECK = oneOf(ANALYTICS_DATA_CLASSES)
const PATH_TYPE_CHECK = oneOf(PATH_TYPES)
const SCOPE_CHECK = oneOf(REVENUE_SCOPES)
const DIRECTION_CHECK = oneOf(['above_estimate', 'below_estimate', 'on_estimate'])
const VARIANCE_STATUS_CHECK = oneOf(['comparable', 'missing_actual', 'incomparable'])
const ANALYTICS_METRIC_CHECK = shape({
  numerator: int,
  denominator: int,
  rate: nullable(num),
  state: oneOf(['ok', 'no_data']),
})

const COLLECTION_RUN_COUNTS_CHECK = shape({
  total: int,
  succeeded: int,
  failed: int,
  blocked: int,
  in_progress: int,
  retried: int,
  success_rate: ANALYTICS_METRIC_CHECK,
  latest_run_id: nullable(str),
  latest_run_status: nullable(str),
  latest_run_at: nullable(str),
  recent_run_ids: list(str),
})

const SCHEDULE_RUN_COUNTS_CHECK = shape({
  total: int,
  succeeded: int,
  failed: int,
  partial: int,
  blocked: int,
  in_progress: int,
  retried: int,
  recent_run_ids: list(str),
})

const VALIDATION_PROGRESS_CHECK = shape({
  total_opportunities: int,
  no_task: int,
  in_progress: int,
  unconfirmed: int,
  confirmed_awaiting_quote: int,
  confirmed_no_valid_quote: int,
  quoted_only: int,
  closed: int,
  advanced: int,
  rejected: int,
  expired: int,
  withdrawn: int,
  buyer_confirmed_live: int,
})

const SCOUT_VERSION_EFFICACY_CHECK = shape({
  scout_id: str,
  version_id: str,
  version_num: nullable(int),
  version_tag: str,
  created_at: nullable(str),
  runs: COLLECTION_RUN_COUNTS_CHECK,
  schedule_runs: SCHEDULE_RUN_COUNTS_CHECK,
  attributed_opportunities: int,
  touched_opportunities: int,
  shared_with_other_scouts: int,
  validation: VALIDATION_PROGRESS_CHECK,
  opportunity_ids: list(str),
  opportunity_ids_total: int,
  opportunity_ids_truncated: bool,
  shared_opportunity_ids: list(str),
})

const SCOUT_EFFICACY_ITEM_CHECK = shape({
  scout_id: str,
  name: str,
  path_type: PATH_TYPE_CHECK,
  scout_status: str,
  data_classes: list(DATA_CLASS_CHECK),
  active_version_id: nullable(str),
  latest_version_id: nullable(str),
  runs: COLLECTION_RUN_COUNTS_CHECK,
  schedule_runs: SCHEDULE_RUN_COUNTS_CHECK,
  attributed_opportunities: int,
  touched_opportunities: int,
  shared_with_other_scouts: int,
  validation: VALIDATION_PROGRESS_CHECK,
  opportunity_ids: list(str),
  opportunity_ids_total: int,
  opportunity_ids_truncated: bool,
  shared_opportunity_ids: list(str),
  versions: list(SCOUT_VERSION_EFFICACY_CHECK),
})

const PROJECT_VARIANCE_ITEM_CHECK = shape({
  project_id: str,
  opportunity_id: nullable(str),
  title: str,
  path_type: nullable(PATH_TYPE_CHECK),
  data_class: DATA_CLASS_CHECK,
  stage: str,
  stage_label: str,
  scout_id: str,
  scout_name: str,
  version_id: str,
  version_tag: nullable(str),
  owner: str,
  assessment_id: nullable(str),
  model_id: nullable(str),
  started_at: str,
  delivered_at: nullable(str),
  updated_at: str,
  scope: SCOPE_CHECK,
  scope_label: str,
  status: VARIANCE_STATUS_CHECK,
  reason_code: nullable(str),
  reason: nullable(str),
  currency: nullable(str),
  period: nullable(str),
  baseline_integrity_ok: bool,
  reconciliation_ok: nullable(bool),
  actual_id: nullable(str),
  actual_recorded_at: nullable(str),
  actual_event_seq: nullable(int),
  actuals_count: int,
  estimated_net: nullable(num),
  actual_net: nullable(num),
  net_variance: nullable(num),
  direction: nullable(DIRECTION_CHECK),
  estimated_revenue: nullable(num),
  actual_revenue: nullable(num),
  revenue_variance: nullable(num),
  estimated_total_cost: nullable(num),
  actual_total_cost: nullable(num),
  total_cost_variance: nullable(num),
  estimated_labor_hours: nullable(num),
  actual_labor_hours: nullable(num),
  labor_hours_variance: nullable(num),
  estimated_peak_cash: nullable(num),
  actual_peak_cash: nullable(num),
  peak_cash_variance: nullable(num),
  estimated_roi: nullable(num),
  actual_roi: nullable(num),
})

const PROJECT_VARIANCE_GROUP_CHECK = shape({
  data_class: DATA_CLASS_CHECK,
  currency: str,
  period: str,
  scope: SCOPE_CHECK,
  scope_label: str,
  state: oneOf(['ok', 'no_data']),
  comparable_samples: int,
  missing_actual_count: int,
  incomparable_count: int,
  estimated_net_total: nullable(num),
  actual_net_total: nullable(num),
  net_variance_total: nullable(num),
  average_net_variance: nullable(num),
  direction: nullable(DIRECTION_CHECK),
  estimated_revenue_total: nullable(num),
  actual_revenue_total: nullable(num),
  revenue_variance_total: nullable(num),
  estimated_total_cost_total: nullable(num),
  actual_total_cost_total: nullable(num),
  total_cost_variance_total: nullable(num),
  above_estimate_count: int,
  below_estimate_count: int,
  on_estimate_count: int,
  project_ids: list(str),
})

const ADMIN_ANALYTICS_DATA_CHECK: Check = (v, p) => {
  if (!isRecord(v)) return `${p} 应为对象`
  return shape({
    source_kind: oneOf(['workbench']),
    replay_only: bool,
    realtime_notice: str,
    applied_filters: shape({
      data_class: nullable(DATA_CLASS_CHECK),
      scout_id: nullable(str),
      version_id: nullable(str),
      path_type: nullable(PATH_TYPE_CHECK),
      currency: nullable(str),
      scope: nullable(SCOPE_CHECK),
      window_from: nullable(str),
      window_to: nullable(str),
    }),
    filter_options: shape({
      data_classes: list(DATA_CLASS_CHECK),
      path_types: list(PATH_TYPE_CHECK),
      scouts: list(
        shape({
          scout_id: str,
          name: str,
          path_type: PATH_TYPE_CHECK,
          versions: list(shape({ version_id: str, version_num: int, version_tag: str })),
        }),
      ),
      currencies: list(str),
      scopes: list(SCOPE_CHECK),
    }),
    time_range: shape({
      mode: oneOf(['all', 'window']),
      window_from: nullable(str),
      window_to: nullable(str),
      as_of: str,
      observed_run_from: nullable(str),
      observed_run_to: nullable(str),
      observed_opportunity_from: nullable(str),
      observed_opportunity_to: nullable(str),
      rule: str,
    }),
    scouts: shape({
      summary: shape({
        total_scouts: int,
        scouts_with_runs: int,
        runs: COLLECTION_RUN_COUNTS_CHECK,
        schedule_runs: SCHEDULE_RUN_COUNTS_CHECK,
        deduplicated_opportunities: int,
        cross_scout_shared_opportunities: int,
        validation: VALIDATION_PROGRESS_CHECK,
        attribution_rule: str,
        realtime_notice: str,
      }),
      items: list(SCOUT_EFFICACY_ITEM_CHECK),
    }),
    projects: shape({
      summary: shape({
        total_projects: int,
        total_entries: int,
        comparable_samples: int,
        missing_actual_count: int,
        incomparable_count: int,
        group_count: int,
        currencies: list(str),
        mixed_currencies: bool,
        variance_rule: str,
      }),
      groups: list(PROJECT_VARIANCE_GROUP_CHECK),
      comparable: list(PROJECT_VARIANCE_ITEM_CHECK),
      missing_actual: list(PROJECT_VARIANCE_ITEM_CHECK),
      incomparable: list(PROJECT_VARIANCE_ITEM_CHECK),
    }),
  })(v, p)
}

export const ANALYTICS_CHECKS = {
  workbench: ADMIN_ANALYTICS_DATA_CHECK,
} as const

// ===== URL 筛选读写（按适用维度分组，刷新与深链可还原）=====

export interface FrozenFilters {
  batch_id?: string
  source?: string
  config_version?: string
}

export interface AnalyticsFilters {
  frozen: FrozenFilters
  workbench: WorkbenchAnalyticsQuery
}

/** 仅用于真实/分析模式的 URL 参数（切回演示模式时由 data-mode 清除，防止污染演示 URL） */
export const ANALYTICS_REAL_ONLY_PARAMS = [
  'source',
  'config_version',
  'version_id',
  'data_class',
  'currency',
  'scope',
  'window_from',
  'window_to',
] as const

const matchOne = <T extends string>(allowed: readonly T[], value: string | null): T | undefined =>
  value ? allowed.find((item) => item === value) : undefined

export function readAnalyticsFilters(params: URLSearchParams): AnalyticsFilters {
  return {
    frozen: {
      batch_id: params.get('batch_id') || undefined,
      source: params.get('source') || undefined,
      config_version: params.get('config_version') || undefined,
    },
    workbench: {
      data_class: matchOne(ANALYTICS_DATA_CLASSES, params.get('data_class')),
      scout_id: params.get(SCOUT_PARAM) || undefined,
      version_id: params.get('version_id') || undefined,
      path_type: matchOne(PATH_TYPES, params.get('path_type')),
      currency: params.get('currency') || undefined,
      scope: matchOne(REVENUE_SCOPES, params.get('scope')),
      window_from: params.get('window_from') || undefined,
      window_to: params.get('window_to') || undefined,
    },
  }
}

export function patchAnalyticsParams(prev: URLSearchParams, patch: Record<string, string | undefined>): URLSearchParams {
  const next = new URLSearchParams(prev)
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === '') next.delete(key)
    else next.set(key, value)
  }
  return next
}

export function hasFrozenFilters(filters: FrozenFilters): boolean {
  return Boolean(filters.batch_id || filters.source || filters.config_version)
}

export function hasWorkbenchFilters(filters: WorkbenchAnalyticsQuery): boolean {
  return Boolean(
    filters.scout_id ||
      filters.version_id ||
      filters.path_type ||
      filters.data_class ||
      filters.currency ||
      filters.scope ||
      filters.window_from ||
      filters.window_to,
  )
}

/** ISO 时间 → 北京时间 datetime-local 输入值（YYYY-MM-DDTHH:mm）；无法解析时返回空串 */
export function isoToBeijingInput(iso: string | null | undefined): string {
  if (!iso) return ''
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return ''
  const d = new Date(ms + 8 * 60 * 60 * 1000)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}T${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`
}

/** 冻结报告当前作用域标题（基于服务端 applied_filters 与 filter_options） */
export function frozenScopeLabel(report: FrozenReportView): string {
  const { batch_id, source, config_version } = report.applied_filters
  const parts: string[] = []
  if (batch_id) {
    const matched = report.filter_options.batches.find((b) => b.batch_id === batch_id)
    parts.push(matched ? `${matched.label}（${batch_id}）` : `批次 ${batch_id}`)
  } else {
    parts.push(`跨批合计（共 ${report.total.batches} 批）`)
  }
  if (source) parts.push(`来源：${source}`)
  if (config_version) parts.push(`版本 ${config_version}`)
  return parts.join(' · ')
}

// ===== 比率复算与项目净收益差额方向（纯函数，无任何静默填零）=====

export interface RecomputedRatio {
  noData: boolean
  ratio: number | null
  /** 仅当分母 > 0 时带百分号；分母为 0 时绝不输出 % */
  percent: string | null
  /** 完整文字：分母 > 0 为「分子/分母 = XX.X%」，分母为 0 为「分子/0 · 暂无数据」 */
  summary: string
  mismatch: boolean
}

/** 后端 metrics._rate 保留 6 位小数（最大四舍五入误差 0.5e-6），附 1e-12 吸收双精度浮点表示误差 */
export const RATE_ROUNDING_TOLERANCE = 0.5e-6 + 1e-12

export function recomputeRate(rate: Pick<FrozenRate, 'numerator' | 'denominator' | 'rate' | 'state'>): RecomputedRatio {
  if (rate.denominator <= 0) {
    return {
      noData: true,
      ratio: null,
      percent: null,
      summary: `${rate.numerator}/${rate.denominator} · 暂无数据`,
      mismatch: rate.denominator < 0 || rate.state !== 'no_data' || rate.rate !== null,
    }
  }
  const value = rate.numerator / rate.denominator
  const percent = `${(value * 100).toFixed(1)}%`
  const mismatch =
    rate.state !== 'ok' ||
    rate.rate === null ||
    !Number.isFinite(rate.rate) ||
    Math.abs(rate.rate - value) > RATE_ROUNDING_TOLERANCE
  return {
    noData: false,
    ratio: value,
    percent,
    summary: `${rate.numerator}/${rate.denominator} = ${percent}`,
    mismatch,
  }
}

export interface VarianceDirectionView {
  kind: 'above' | 'below' | 'even' | 'unknown'
  label: string
  badgeClass: string
}

/** 净收益偏差方向（口径：实际 − 预估；未知不填零） */
export function varianceDirection(variance: number | null | undefined): VarianceDirectionView {
  if (variance === null || variance === undefined || !Number.isFinite(variance)) {
    return { kind: 'unknown', label: '无可比样本', badgeClass: 'bg-muted text-ink-2' }
  }
  const normalized = Math.abs(variance) < 1e-9 ? 0 : variance
  if (normalized > 0) return { kind: 'above', label: '高于预估', badgeClass: 'bg-pine-soft text-pine' }
  if (normalized < 0) return { kind: 'below', label: '低于预估', badgeClass: 'bg-brick-soft text-brick' }
  return { kind: 'even', label: '与预估持平', badgeClass: 'bg-slate-soft text-slate' }
}

function roundAmount(value: number): string {
  const fixed = Math.round(value * 100) / 100
  return Object.is(fixed, -0) ? '0' : fixed.toLocaleString('en-US', { maximumFractionDigits: 2 })
}

export function formatAmount(amount: number | null | undefined, currency: string | null | undefined): string {
  if (amount === null || amount === undefined || !Number.isFinite(amount)) return '未知（不填零）'
  return currency ? `${currency} ${roundAmount(amount)}` : roundAmount(amount)
}

export function formatSignedVariance(variance: number | null | undefined, currency: string | null | undefined): string {
  if (variance === null || variance === undefined || !Number.isFinite(variance)) return '未知（不填零）'
  const normalized = Math.abs(variance) < 1e-9 ? 0 : variance
  const sign = normalized > 0 ? '+' : normalized < 0 ? '-' : ''
  const absText = roundAmount(Math.abs(normalized))
  return currency ? `${sign}${currency} ${absText}` : `${sign}${absText}`
}

export function revenueScopeLabel(scope: string | null | undefined): string {
  if (!scope) return '未知口径'
  if (scope in REVENUE_SCOPE_LABEL) return REVENUE_SCOPE_LABEL[scope as RevenueScope]
  if (scope in SCOPE_LABEL) return SCOPE_LABEL[scope as keyof typeof SCOPE_LABEL]
  return scope
}

export function dataClassLabel(dataClass: string | null | undefined): string {
  if (!dataClass) return '未知'
  if (dataClass in ANALYTICS_DATA_CLASS_LABEL) return ANALYTICS_DATA_CLASS_LABEL[dataClass as AnalyticsDataClass]
  return dataClass
}

export function pathShortLabel(pathType: string | null | undefined): string {
  if (!pathType) return '未知路径'
  const full = (PATH_LABEL as Record<string, string>)[pathType]
  return full ? full.split(' · ')[0]! : pathType
}

export function projectStageText(stage: string, label?: string | null): string {
  return label || stageLabel(stage)
}

export function scoutStatusText(status: string): string {
  return (SCOUT_STATUS_LABEL as Record<string, string>)[status] ?? status
}

// ===== 回到对应商机、Scout 或项目核对的链接构造 =====

const withSearch = (pathname: string, search: string) => (search ? `${pathname}?${search}` : pathname)

export function analyticsOpportunitiesPath(
  mode: DataMode,
  opts: { batch_id?: string | null; scout_id?: string | null; status?: Status; selected?: string | null } = {},
): string {
  const params = new URLSearchParams()
  if (opts.batch_id) params.set('batch_id', opts.batch_id)
  if (opts.scout_id) params.set(SCOUT_PARAM, opts.scout_id)
  if (opts.status) params.set('status', opts.status)
  if (opts.selected) params.set('selected', opts.selected)
  return withSearch('/opportunities', withMode(mode, params.toString()))
}

export function analyticsScoutPath(mode: DataMode, scoutId: string): string {
  return withSearch(`/scouts/${encodeURIComponent(scoutId)}`, withMode(mode))
}

export function analyticsProjectPath(mode: DataMode, projectId: string): string {
  return projectPath(projectId, mode)
}

// ===== 边界与不可用说明文案 =====

export const ANALYTICS_DEMO_WORKBENCH_NOTE =
  '演示数据不含工作台分析记录：Scout 效能与项目收益偏差仅在已配置管理工作台的真实模式下读取，不以示例数据代替。'
export const ANALYTICS_MOCK_REAL_WORKBENCH_NOTE =
  '当前为示例数据构建，未配置工作台分析数据来源；不以示例数据代替。'
export const ANALYTICS_UNWIRED_WORKBENCH_NOTE =
  '当前构建尚未接入工作台分析接口；本区不发请求、不以示例数据代替。'
export const ANALYTICS_READONLY_WORKBENCH_NOTE =
  '当前服务未开放管理工作台：Scout 效能与项目收益分析仅在已配置工作台的实例读取；上方冻结报告仍可独立查看。'
export const ANALYTICS_REALTIME_BOUNDARY_NOTE =
  '工作台分析读取当前工作台实时状态，不替代冻结批次的买家需求确认率与限时有效报价率；两类数据各自独立，不跨库拼接。'
