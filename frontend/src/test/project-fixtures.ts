// M7 项目管理的合成样本：形状取自 A 发布的契约（api/openapi.json）与 api/projects.py、pigsy_scout/webfollow_w5.py 的组装处，
// 取值均为本文件编造。供 projects.test.tsx 与 projects-manage.test.tsx 使用；不含真实、演示服务或回放数据。
import type {
  ActualsScope,
  ActualsFormScope,
  AdminProject,
  ManageOpportunityDetail,
  ProjectActionName,
  ProjectDetail,
  ProjectEnvelope,
  ProjectRequirements,
  ProjectWriteResult,
} from '@/api'

export const OPP = `wbop-${'0'.repeat(19)}1`
export const OPP2 = `wbop-${'0'.repeat(19)}2`
export const OPP3 = `wbop-${'0'.repeat(19)}3`
export const OPP4 = `wbop-${'0'.repeat(19)}4`
export const PRJ = `prj-${'a'.repeat(20)}`
export const PRJ2 = `prj-${'b'.repeat(20)}`
export const PRJ3 = `prj-${'c'.repeat(20)}`
export const PRJ4 = `prj-${'d'.repeat(20)}`
export const META = { mode: 'admin', as_of: '2026-12-08T03:00:00Z' } as const

export function env<T>(data: T): ProjectEnvelope<T> {
  return { data, meta: { ...META } }
}

const ENTRY: Record<ProjectRequirements['stage'], readonly [string, string]> = {
  implementation: ['商机已验证且有精算估算', 'implementation'],
  delivery: ['实施范围全部完成并有验收', 'delivered'],
  maintenance: ['验收通过或有备注通过', 'maintenance'],
}

export function requirements(stage: ProjectRequirements['stage'], fields: [string, '必填' | '选填'][] = []): ProjectRequirements {
  return {
    stage,
    fields: fields.map(([name, requirement]) => ({ name, requirement })),
    required: fields.filter(([, requirement]) => requirement === '必填').map(([name]) => name),
    optional: fields.filter(([, requirement]) => requirement === '选填').map(([name]) => name),
    entry_condition: ENTRY[stage][0],
    next_stage: ENTRY[stage][1],
  }
}

const REVENUE_LABEL = '收入'
export const FORM_PRIMARY: ActualsFormScope = {
  currency: 'USD',
  period: '2026-Q1',
  items: [
    { key: 'purchase_cost', label: '采购成本' },
    { key: 'freight_cost', label: '跨境运费' },
    { key: 'labor_cost', label: '跟单人工成本' },
  ],
  quantities: [
    { key: 'buyer_quantity', label: '买家数量' },
    { key: 'purchase_quantity', label: '采购数量' },
  ],
}

const ACTUAL = {
  actual_id: 'act-1',
  scope: 'primary' as ActualsScope,
  currency: 'USD',
  period: '2026-Q1',
  revenue: 60000,
  quantities: { buyer_quantity: 480, purchase_quantity: 500 },
  items: { purchase_cost: 30000, freight_cost: 7600, labor_cost: 1100 },
  labor_hours: 22,
  labor_hourly_rate: 50,
  peak_cash: 38000,
  total_cost: 38700,
  net: 21300,
  roi: null,
  recorded_by: '合成运营',
  evidence_ref: 'ledger-1',
  note: '',
  recorded_at: '2026-12-19T08:00:00Z',
}

/** 已交付、验收有备注通过、登记过一条实际收支的采购项目（版本 3） */
export const DELIVERED: ProjectDetail = {
  id: PRJ,
  stage: 'delivered',
  stage_label: '已交付',
  title: '合成项目甲',
  path_type: 'procurement',
  data_class: 'simulated',
  opportunity_id: OPP,
  scout_id: 'sc-a',
  version_id: 'ver-1',
  owner: '合成负责人',
  planned_delivery_date: '2026-12-20',
  actual_delivery_date: '2026-12-18',
  acceptance_result: 'accepted_with_notes',
  rework_round: 0,
  next_followup_at: null,
  version: 3,
  started_at: '2026-12-06T01:00:00Z',
  updated_at: '2026-12-08T02:00:00Z',
  confirmed_scope: '首批 500 套',
  deliverables: '分两批发出',
  acceptance_note: '外箱有压痕',
  acceptance_evidence_ref: 'signoff-1',
  maintenance_owner: null,
  service_note: null,
  started_by: '合成运营',
  delivered_at: '2026-12-18T08:00:00Z',
  delivered_by: '合成运营',
  opportunity: { opportunity_id: OPP, title: '合成商机甲', path_type: 'procurement', data_class: 'simulated' },
  config: {
    scout_id: 'sc-a',
    version_id: 'ver-1',
    implementation_entry_condition: '商机已验证且有精算估算',
    delivery_entry_condition: '实施范围全部完成并有验收',
    maintenance_entry_condition: '验收通过或有备注通过',
    followup_config: {},
  },
  requirements: {
    implementation: requirements('implementation', [['合同编号', '必填'], ['客户联系人', '选填']]),
    delivery: requirements('delivery', [['物流单号', '必填'], ['验收人', '选填']]),
    maintenance: requirements('maintenance', [['复购意向', '选填']]),
  },
  baseline: {
    assessment_id: 'asm-1',
    model_id: 'procurement_v1',
    currency: 'USD',
    period: '2026-Q1',
    created_at: '2026-12-05T00:00:00Z',
    integrity_ok: true,
    summary_metrics: { net_low: 8000, net_mid: 12000, net_high: 15000, peak_cash: 40000, roi: 0.3, labor_hours: 20, labor_cost: 1000, confidence: 'mid' },
  },
  available_actions: [
    { action: 'start_implementation', label: '启动实施', allowed: false, reason: '已启动实施' },
    { action: 'record_delivery', label: '记录交付', allowed: false, reason: '当前阶段为已交付，只有实施中的项目才能记录交付' },
    { action: 'start_rework', label: '启动返工', allowed: true, reason: null },
    { action: 'enter_maintenance', label: '进入维护', allowed: true, reason: null },
    { action: 'maintenance_checkin', label: '记录回访', allowed: false, reason: '当前阶段为已交付，只有维护中的项目才能记录回访' },
    { action: 'record_actuals', label: '登记实际收支', allowed: true, reason: null },
  ],
  history: [
    {
      event_id: 'hevt-1',
      event_type: 'implementation_started',
      occurred_at: '2026-12-06T01:00:00Z',
      recorded_by: '合成运营',
      payload: { owner: '合成负责人', confirmed_scope: '首批 500 套', note: '' },
    },
    {
      event_id: 'hevt-2',
      event_type: 'delivery_recorded',
      occurred_at: '2026-12-18T08:00:00Z',
      recorded_by: '合成运营',
      payload: { deliverables: '分两批发出', acceptance_result: 'accepted_with_notes', acceptance_note: '外箱有压痕' },
    },
    { event_id: 'hevt-3', event_type: 'actuals_recorded', occurred_at: '2026-12-19T08:00:00Z', recorded_by: '合成运营', payload: { actual_id: 'act-1', currency: 'USD', net: 21300 } },
  ],
  actuals: [ACTUAL],
  actuals_form: { primary: FORM_PRIMARY },
  comparison: {
    scope: 'primary',
    currency: 'USD',
    period: '2026-Q1',
    actual_id: 'act-1',
    baseline_integrity_ok: true,
    newer_scenarios_count: 1,
    line_items: [
      { key: 'revenue', label: REVENUE_LABEL, kind: 'revenue', estimated: 62000, actual: 60000, delta: -2000 },
      { key: 'purchase_cost', label: '采购成本', kind: 'cost', estimated: 31000, actual: 30000, delta: -1000 },
      { key: 'freight_cost', label: '跨境运费', kind: 'cost', estimated: 8000, actual: 7600, delta: -400 },
      { key: 'labor_cost', label: '跟单人工成本', kind: 'cost', estimated: 1000, actual: 1100, delta: 100 },
    ],
    summary: {
      estimated_revenue: 62000,
      actual_revenue: 60000,
      revenue_delta: -2000,
      estimated_total_cost: 40000,
      actual_total_cost: 38700,
      total_cost_delta: -1300,
      estimated_net: 22000,
      actual_net: 21300,
      net_delta: -700,
      estimated_peak_cash: 40000,
      actual_peak_cash: 38000,
      estimated_roi: 0.3,
      actual_roi: null,
    },
    reconciliation_ok: true,
    explanation: { volume_effect: -1500, rate_effect: 800, fixed_and_tax_delta: 0, residual: 0, fully_explained: true, basis: '量效 = Δ数量 × 估算单价；率效 = 实际数量 × Δ单价' },
  },
}

/** 别人更新过的版本：动作与字段不变，只是版本号与历史多了一条 */
export const CONFLICTED: ProjectDetail = {
  ...DELIVERED,
  version: 4,
  history: [
    ...DELIVERED.history,
    { event_id: 'hevt-4', event_type: 'maintenance_checkin', occurred_at: '2026-12-08T02:30:00Z', recorded_by: '合成运营乙', payload: { note: '电话回访', next_followup_at: null } },
  ],
}

/** 实施中的博主项目（版本 1）：还没有交付、实际收支与对比 */
export const IMPLEMENTING: ProjectDetail = {
  ...DELIVERED,
  id: PRJ2,
  stage: 'implementation',
  stage_label: '实施中',
  title: '合成项目乙',
  path_type: 'creator',
  opportunity_id: OPP2,
  version_id: 'ver-2',
  actual_delivery_date: null,
  acceptance_result: null,
  version: 1,
  updated_at: '2026-12-08T01:00:00Z',
  deliverables: null,
  acceptance_note: null,
  acceptance_evidence_ref: null,
  delivered_at: null,
  delivered_by: null,
  opportunity: { opportunity_id: OPP2, title: '合成商机乙', path_type: 'creator', data_class: 'simulated' },
  requirements: {
    ...DELIVERED.requirements,
    delivery: requirements('delivery', [['物流单号', '必填']]),
  },
  available_actions: [
    { action: 'start_implementation', label: '启动实施', allowed: false, reason: '已启动实施' },
    { action: 'record_delivery', label: '记录交付', allowed: true, reason: null },
    { action: 'start_rework', label: '启动返工', allowed: false, reason: '当前阶段为实施中，只有已交付的项目才能启动返工' },
    { action: 'enter_maintenance', label: '进入维护', allowed: false, reason: '当前阶段为实施中，只有已交付的项目才能进入维护' },
    { action: 'maintenance_checkin', label: '记录回访', allowed: false, reason: '当前阶段为实施中，只有维护中的项目才能记录回访' },
    { action: 'record_actuals', label: '登记实际收支', allowed: false, reason: '须交付后方可登记实际收支' },
  ],
  history: DELIVERED.history.slice(0, 1),
  actuals: [],
  actuals_form: null,
  comparison: null,
}

const SUMMARY_KEYS = [
  'id', 'stage', 'stage_label', 'title', 'path_type', 'data_class', 'opportunity_id', 'scout_id', 'version_id', 'owner', 'planned_delivery_date',
  'actual_delivery_date', 'acceptance_result', 'rework_round', 'next_followup_at', 'version', 'started_at', 'updated_at',
] as const

/** 列表项：详情里的摘要字段 */
export function summaryOf(project: ProjectDetail): AdminProject {
  return Object.fromEntries(SUMMARY_KEYS.map((key) => [key, project[key]])) as AdminProject
}

export function writeResult(project: ProjectDetail, action: ProjectActionName, operator = '合成运营', replayed = false): ProjectWriteResult {
  return { action: { action_id: 'pact-1', action, operator, recorded_at: '2026-12-08T03:10:00Z', replayed }, project }
}

/** 合成商机详情（契约 v2 + M7 的 handover 块） */
export function opportunity(id: string, handover: Record<string, unknown> | null = null, title = '合成商机甲'): ManageOpportunityDetail {
  return {
    id,
    status: 'verified',
    title,
    summary: '证据 1 条',
    path_type: 'procurement',
    created_at: '2026-11-17T03:00:00Z',
    batch_id: 'run-1',
    batch_label: '合成运行',
    buyer: '合成买方',
    config_version: 'v1',
    source: 'synthetic-connector',
    data_class: 'simulated',
    discovery_count: 1,
    evidence_count: 1,
    item_key: null,
    scout_id: 'sc-a',
    scout_name: '合成采购探测',
    thumbnail: null,
    handover,
    progress: { confirmed: true, contacted: true, matured: true, quote_bucket: null, quote_status: 'none', window_end: '2026-12-01T00:00:00Z' },
    screening: { evaluated_at: '2026-11-16T02:00:00Z', outcome: 'pass', reason: null, reason_code: null, rule_id: 'rule-1', rule_version: '1' },
    validation: { tasks: 0, open: 0, outcome: null, state: 'no_task', state_label: '无任务' },
    version: 0,
    actions: [],
    assessment: { status: 'missing', reason: 'no_assessment', baseline: null, scenarios: [] },
    decisions: { status: 'missing', reason: 'no_decision_record', items: [] },
    discoveries: [],
    evidence: { status: 'missing', reason: 'no_run_item', items: [] },
    metrics_reason: null,
    missing: [],
    scouts: [{ scout_id: 'sc-a', scout_name: '合成采购探测' }],
    tasks: [],
    timeline: [],
  } as unknown as ManageOpportunityDetail
}

/** 商机详情里的 handover 块：三种状态 */
export const HANDOVER = {
  started: { project_id: PRJ, stage: 'delivered', eligible: false, reasons: ['已启动实施'], assessment_id: null, requirements: null },
  eligible: { project_id: PRJ3, stage: null, eligible: true, reasons: [], assessment_id: 'asm-9', requirements: requirements('implementation', [['合同编号', '必填'], ['客户联系人', '选填']]) },
  blocked: {
    project_id: PRJ4,
    stage: null,
    eligible: false,
    reasons: ['尚未通过验证：需要有效报价与买家推进证据', '没有已完成的精算估算可作为实施基准'],
    assessment_id: null,
    requirements: requirements('implementation'),
  },
} satisfies Record<string, unknown>

