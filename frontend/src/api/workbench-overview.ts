// 工作台概览（GET /api/v1/admin/overview）：已配置管理工作台、未配置冻结报告的实例，首页的工作概览取这里。
// 只有能力发现明确 write_enabled=true 且 frozen_report=false 时才由首页选用；冻结报告一经配置，
// 首页仍读 /api/v1/overview?mode=real，两种来源互不回退。信封 {"data", "meta":{mode:"admin", as_of}}，只读。
import { PATH_TYPES, shape, str, isRecord, type Check } from './contract'
import type { Capability, Envelope } from './manage'
import type { components } from './schema.d.ts'

type W = components['schemas']

// ===== 服务原值类型（契约投影，不重命名服务字段）=====
export type WorkbenchScout = W['WorkbenchScout']
export type WorkbenchScouts = W['WorkbenchScouts']
export type PooledBySource = W['PooledBySource']
export type WorkbenchOpportunities = W['WorkbenchOpportunities']
export type WorkbenchRuns = W['WorkbenchRuns']
export type DemandLeadBatch = W['DemandLeadBatch']
export type DemandLeads = W['DemandLeads']
export type QuoteRate = W['QuoteRate']
export type WorkbenchOverviewData = W['WorkbenchOverviewData']

export interface WorkbenchOverviewApi {
  getOverview: (signal?: AbortSignal) => Promise<Envelope<WorkbenchOverviewData>>
}

/** 首页是否取工作台来源：能力明确「工作台已配置、未配置冻结报告」才成立；能力未知、管理未开放或配置了冻结报告一律不成立 */
export function usesWorkbenchOverview(capability: Capability | undefined): boolean {
  return capability?.write_enabled === true && capability.frozen_report === false
}

// ===== 运行时形状校验（响应到达时核对契约字段，不符则抛 contract_mismatch，不回退样例）=====

const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const bool: Check = (v, p) => (typeof v === 'boolean' ? null : `${p} 应为布尔值`)
const num: Check = (v, p) => (typeof v === 'number' && Number.isFinite(v) ? null : `${p} 应为有限数字`)
const nullable =
  (check: Check): Check =>
  (v, p) =>
    v === null ? null : check(v, p)
/** 同 shape，另校验后加的字段：上一版服务的响应里没有时不校验，由展示层标明未给出 */
const withAddedFields =
  (fields: Record<string, Check>, added: Record<string, Check>): Check =>
  (v, p) => {
    const problem = shape(fields)(v, p)
    if (problem || !isRecord(v)) return problem
    for (const [key, check] of Object.entries(added)) {
      if (key in v) {
        const issue = check(v[key], `${p}.${key}`)
        if (issue) return issue
      }
    }
    return null
  }
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    typeof v === 'string' && (values as readonly string[]).includes(v) ? null : `${p} 应为 ${values.join(' | ')}`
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

const PATH_TYPE = oneOf(PATH_TYPES)
const GROUP = shape({ key: str, label: str, total: int })
const DEMAND_TOTALS = { leads: int, evidence: int, matured: int, immatured: int, buyer_confirmed: int, validated: int }
const QUOTE_RATE = shape({ numerator: int, denominator: int, immature: int, late: int, rate: nullable(num) })
const CONFIRMATION_RATE = nullable(shape({ numerator: int, denominator: int, rate: nullable(num) }))
const DEMAND_RATES = {
  quote_rate: nullable(QUOTE_RATE),
  confirmation_rate: CONFIRMATION_RATE,
  contacted_confirmation_rate: CONFIRMATION_RATE,
}
const DEMAND_BATCH = withAddedFields(
  { batch_id: str, title: str, observation_end_utc: str, ...DEMAND_TOTALS },
  DEMAND_RATES,
)

/** 批次报价率的一行文字：百分比只取服务端 rate；分母为 0 只写分子/分母与「暂无数据」，绝不输出 % */
export function quoteRateText(rate: QuoteRate): string {
  const ratio = `限时有效报价率 ${rate.numerator}/${rate.denominator}`
  const head = rate.rate === null ? `${ratio} · 暂无数据` : `${ratio} = ${(rate.rate * 100).toFixed(1)}%`
  return `${head} · 报价期未满 ${rate.immature} · 超期推进 ${rate.late}`
}

export const WORKBENCH_OVERVIEW_CHECK = shape({
  source_kind: oneOf(['workbench']),
  data_origin: oneOf(['operational', 'simulated', 'mixed']),
  replay_only: bool,
  notice: str,
  scouts: shape({
    total: int,
    enabled: int,
    items: list(
      shape({
        scout_id: str,
        name: str,
        path_type: PATH_TYPE,
        scout_status: str,
        last_run_status: str,
        discovered_count: nullable(int),
      }),
    ),
  }),
  opportunities: shape({
    total: int,
    active: int,
    by_status: list(GROUP),
    by_path_type: list(GROUP),
    by_source: list(shape({ path_type: PATH_TYPE, source: str, scout_id: str, data_class: oneOf(['operational', 'simulated']), leads: int })),
    matured: int,
    immatured: int,
  }),
  runs: shape({ total: int, succeeded: int, failed: int, in_progress: int }),
  demand_leads: withAddedFields(
    {
      state: oneOf(['ok', 'none', 'unavailable']),
      reason_code: nullable(str),
      batches: list(DEMAND_BATCH),
      ...DEMAND_TOTALS,
    },
    DEMAND_RATES,
  ),
})
