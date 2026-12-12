// 工作台概览（GET /api/v1/admin/overview）：已配置管理工作台、未配置冻结报告的实例，首页的工作概览取这里。
// 只有能力发现明确 write_enabled=true 且 frozen_report=false 时才由首页选用；冻结报告一经配置，
// 首页仍读 /api/v1/overview?mode=real，两种来源互不回退。信封 {"data", "meta":{mode:"admin", as_of}}，只读。
import { PATH_TYPES, shape, str, type Check } from './contract'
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
const nullable =
  (check: Check): Check =>
  (v, p) =>
    v === null ? null : check(v, p)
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
  demand_leads: shape({
    state: oneOf(['ok', 'none', 'unavailable']),
    reason_code: nullable(str),
    batches: list(shape({ batch_id: str, title: str, observation_end_utc: str, ...DEMAND_TOTALS })),
    ...DEMAND_TOTALS,
  }),
})
