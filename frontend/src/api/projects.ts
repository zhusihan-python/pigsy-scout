// M7 项目管理接缝：项目列表、详情（门槛、当前要求、可用动作、历史、收益对比）与动作提交的类型、载荷、校验与对比的纯函数。
// 类型是 A 发布的契约（api/openapi.json，经 npm run gen:api 生成 schema.d.ts）的投影。标【契约外】的是契约里宽松的 dict / list[dict]：
// 键取自 api/projects.py 与 pigsy_scout/webfollow_w5.py 的组装处，没有在 OpenAPI 登记，A 改动时须同步这里。
// 本文件不发请求（live 绑定在 live.ts），也不判定业务规则：动作能否执行以服务端返回的 available_actions 与提交结果为准。
import { isRecord, shape, str, type Check, type DataMode } from './contract'
import type { components } from './schema.d.ts'
import { validateOperator } from './suppliers'
import { withMode } from '@/data-mode'
import { beijingToIso } from '@/lib/utils'

type W<T extends keyof components['schemas']> = components['schemas'][T]

// ===== 契约类型 =====

/** 项目阶段，顺序即流转顺序；已完结是历史关闭记录 */
export const PROJECT_STAGES = ['implementation', 'delivered', 'maintenance', 'closed'] as const satisfies readonly W<'AdminProject'>['stage'][]
export type ProjectStage = W<'AdminProject'>['stage']
export const STAGE_LABEL: Record<ProjectStage, string> = {
  implementation: '实施中',
  delivered: '已交付',
  maintenance: '维护中',
  closed: '已完结',
}
/** 契约之外的阶段原值照常显示，不归到某个已知阶段 */
export const stageLabel = (stage: string): string => (STAGE_LABEL as Record<string, string>)[stage] ?? `未知阶段：${stage}`

export const PROJECT_ACTIONS = [
  'start_implementation',
  'record_delivery',
  'start_rework',
  'enter_maintenance',
  'maintenance_checkin',
  'record_actuals',
] as const satisfies readonly W<'ProjectAction'>['action'][]
export type ProjectActionName = W<'ProjectAction'>['action']
/** 服务端没有给出 label 时的动作名 */
export const ACTION_LABEL: Record<ProjectActionName, string> = {
  start_implementation: '启动实施',
  record_delivery: '记录交付',
  start_rework: '启动返工',
  enter_maintenance: '进入维护',
  maintenance_checkin: '记录回访',
  record_actuals: '登记实际收支',
}

export type AcceptanceResult = NonNullable<W<'AdminProject'>['acceptance_result']>
export const ACCEPTANCE_LABEL: Record<AcceptanceResult, string> = {
  accepted: '验收通过',
  accepted_with_notes: '验收通过（有备注）',
  rejected: '验收未通过',
}
export type ActualsScope = NonNullable<W<'RecordActualsAction'>['scope']>
export const SCOPE_LABEL: Record<ActualsScope, string> = { primary: '整批', restock: '补货' }

export type AdminProject = W<'AdminProject'>
export type AdminProjectsData = W<'AdminProjectsData'>
export type ProjectActionView = W<'ProjectAction'>
export type ProjectActionRecord = W<'ProjectActionRecord'>
export type AdminProjectWriteResult = W<'AdminProjectWriteResult'>
export type ProjectConfig = W<'ProjectConfig'>
export type ProjectRequirements = W<'ProjectRequirements'>
export type RequirementStage = ProjectRequirements['stage']
export type ManageHandover = W<'ManageHandover'>

// ===== 详情里【契约外】的四处 =====

/** 交接事件（history 的项，旧的在前）：payload 的键随 event_type 而异 */
export interface ProjectEvent {
  event_id: string
  event_type: string
  occurred_at: string
  recorded_by: string | null
  payload: Record<string, unknown>
}
export const EVENT_LABEL: Record<string, string> = {
  implementation_started: '启动实施',
  delivery_recorded: '记录交付',
  rework_started: '启动返工',
  maintenance_entered: '进入维护',
  maintenance_checkin: '记录回访',
  actuals_recorded: '登记实际收支',
  closed: '已完结',
}

/** 已登记的一条实际收支（actuals 的项，新的在前）。数值都是已知数：未知的登记被服务端拒绝，不记零 */
export interface ProjectActual {
  actual_id: string
  scope: ActualsScope
  currency: string
  period: string
  revenue: number
  quantities: Record<string, number>
  items: Record<string, number>
  labor_hours: number
  labor_hourly_rate: number | null
  peak_cash: number | null
  total_cost: number
  net: number
  roi: number | null
  recorded_by: string
  evidence_ref: string
  note: string
  recorded_at: string
}

/** 登记实际收支的表单口径：按 scope 给出币种、周期与各项的键和名称；基准没有建模的口径不出现 */
export interface ActualsFormScope {
  currency: string
  period: string
  items: { key: string; label: string }[]
  quantities: { key: string; label: string }[]
}
export type ActualsForm = Partial<Record<ActualsScope, ActualsFormScope>>

export interface ComparisonLine {
  key: string
  label: string
  kind: 'revenue' | 'cost'
  estimated: number
  actual: number
  delta: number
}
export interface ComparisonSummary {
  estimated_revenue: number
  actual_revenue: number
  revenue_delta: number
  estimated_total_cost: number
  actual_total_cost: number
  total_cost_delta: number
  estimated_net: number
  actual_net: number
  net_delta: number
  estimated_peak_cash: number | null
  actual_peak_cash: number | null
  estimated_roi: number | null
  actual_roi: number | null
}
/** 净收益差额的归因：量效、率效与固定税费差额三部分，解释不了的记为剩余 */
export interface ComparisonExplanation {
  volume_effect: number
  rate_effect: number
  fixed_and_tax_delta: number
  residual: number
  fully_explained: boolean
  basis: string
}
/** 实际收支对照冻结估算的逐项差异（comparison）：对应最新一条实际收支；尚无实际收支时为 null */
export interface ProjectComparison {
  scope: ActualsScope
  currency: string
  period: string
  actual_id: string
  baseline_integrity_ok: boolean
  newer_scenarios_count: number
  line_items: ComparisonLine[]
  summary: ComparisonSummary
  reconciliation_ok: boolean
  explanation?: ComparisonExplanation
}

/** 项目详情：契约字段原样；历史、实际收支、登记口径与对比换成上面核实过的形状 */
export type ProjectDetail = Omit<W<'AdminProjectDetail'>, 'history' | 'actuals' | 'actuals_form' | 'comparison'> & {
  history: ProjectEvent[]
  actuals: ProjectActual[]
  actuals_form: ActualsForm | null
  comparison: ProjectComparison | null
}
/** 动作提交的结果：动作记录与写入后的项目（同详情形状） */
export type ProjectWriteResult = Omit<AdminProjectWriteResult, 'project'> & { project: ProjectDetail }

/** 冻结估算汇总指标里的一个数：baseline.summary_metrics 的键没有在契约登记，不是数字就按未知 */
export const metricOf = (summary: { [key: string]: unknown } | null | undefined, key: string): number | null =>
  typeof summary?.[key] === 'number' ? (summary[key] as number) : null

const eventText = (event: ProjectEvent, key: string): string => (typeof event.payload[key] === 'string' ? (event.payload[key] as string).trim() : '')

/** 事件摘要：取 payload 里该类事件的主要记录；取不到时为 null */
export function eventNote(event: ProjectEvent): string | null {
  const joined = (parts: unknown[]) => parts.filter((part) => typeof part === 'string' && part).join(' · ')
  switch (event.event_type) {
    case 'implementation_started': {
      const owner = eventText(event, 'owner')
      return joined([owner && `负责人 ${owner}`, eventText(event, 'note')]) || null
    }
    case 'delivery_recorded': {
      const result = event.payload.acceptance_result
      return joined([ACCEPTANCE_LABEL[result as AcceptanceResult], eventText(event, 'deliverables'), eventText(event, 'acceptance_note')]) || null
    }
    case 'rework_started':
      return joined([eventText(event, 'reason'), eventText(event, 'corrective_plan')]) || null
    case 'maintenance_entered': {
      const owner = eventText(event, 'maintenance_owner')
      return joined([owner && `维护责任人 ${owner}`, eventText(event, 'service_note')]) || null
    }
    case 'maintenance_checkin':
      return eventText(event, 'note') || null
    case 'actuals_recorded': {
      const { currency, net, scope } = event.payload
      return joined([SCOPE_LABEL[scope as ActualsScope], typeof net === 'number' && `净额 ${typeof currency === 'string' ? currency : ''} ${net}`]) || null
    }
    default:
      return null
  }
}

// ===== 商机详情里的项目定位块（ManageHandover）=====

export type HandoverView =
  /** 已启动实施：项目详情可用 */
  | { state: 'started'; projectId: string; stage: string }
  /** 尚未启动，现在可以：assessmentId 是实施基准，requirements 是实施阶段的字段要求 */
  | { state: 'eligible'; projectId: string; assessmentId: string; requirements: ProjectRequirements | null }
  /** 尚未启动，且现在不能：原因由服务端给出 */
  | { state: 'blocked'; projectId: string; reasons: string[] }

const REQUIREMENT_STAGES: readonly string[] = ['implementation', 'delivery', 'maintenance']
const isStringArray = (v: unknown): v is string[] => Array.isArray(v) && v.every((entry) => typeof entry === 'string')

/** 交接字段要求的运行时判别（契约里是宽松 dict）；形状不符时为 null，必填与否交由服务端在提交时校验 */
export function requirementsOf(value: unknown): ProjectRequirements | null {
  if (!isRecord(value) || typeof value.stage !== 'string' || !(REQUIREMENT_STAGES as string[]).includes(value.stage)) return null
  if (!isStringArray(value.required) || !isStringArray(value.optional) || !Array.isArray(value.fields)) return null
  if (typeof value.entry_condition !== 'string' || typeof value.next_stage !== 'string') return null
  if (!value.fields.every((f) => isRecord(f) && typeof f.name === 'string' && (f.requirement === '必填' || f.requirement === '选填'))) return null
  return value as unknown as ProjectRequirements
}

/**
 * 读出商机详情的 handover 块并归成三种状态。
 * 块缺失（没有项目管理的服务）、为 null（服务端未装配项目管理）或形状不符时为 null，页面不显示项目这一行。
 */
export function handoverOf(detail: object): HandoverView | null {
  const raw = 'handover' in detail ? (detail as Record<string, unknown>).handover : undefined
  if (!isRecord(raw) || typeof raw.project_id !== 'string' || typeof raw.eligible !== 'boolean') return null
  const projectId = raw.project_id
  if (raw.stage !== null && raw.stage !== undefined) return typeof raw.stage === 'string' ? { state: 'started', projectId, stage: raw.stage } : null
  if (raw.eligible && typeof raw.assessment_id === 'string') {
    return { state: 'eligible', projectId, assessmentId: raw.assessment_id, requirements: requirementsOf(raw.requirements) }
  }
  const reasons = isStringArray(raw.reasons) ? raw.reasons : []
  return { state: 'blocked', projectId, reasons: reasons.length > 0 ? reasons : ['服务端未给出原因'] }
}

// ===== 列表条件 =====

export const PROJECT_PAGE_SIZES = [10, 20, 50] as const

export interface ProjectQuery {
  q?: string
  stage?: ProjectStage
  page: number
  page_size: number
}

/** 列表条件全部放在地址：关键词、阶段、页码与每页条数；无法识别或越界的值回到缺省 */
export function readProjectQuery(params: URLSearchParams): ProjectQuery {
  const size = Number(params.get('page_size'))
  const stage = params.get('stage')
  return {
    q: params.get('q') || undefined,
    stage: PROJECT_STAGES.find((s) => s === stage),
    page: Math.max(1, Number.parseInt(params.get('page') ?? '', 10) || 1),
    page_size: (PROJECT_PAGE_SIZES as readonly number[]).includes(size) ? size : 20,
  }
}

// ===== 客户端接口（live 绑定见 live.ts，测试注入合成实现）=====

export interface ProjectEnvelope<T> {
  data: T
  meta: { mode: string; as_of: string }
}

/** 六种动作的请求体，按 action 区分；服务端对多余字段一律 422，所以每个成员只带契约字段 */
export type ProjectActionBody =
  | W<'StartImplementationAction'>
  | W<'RecordDeliveryAction'>
  | W<'StartReworkAction'>
  | W<'EnterMaintenanceAction'>
  | W<'MaintenanceCheckinAction'>
  | W<'RecordActualsAction'>
/** 页面交出的意图：不含幂等键，由提交钩子按意图内容分配 */
export type ProjectActionIntent = ProjectActionBody extends infer Body
  ? Body extends { idempotency_key: string }
    ? Omit<Body, 'idempotency_key'>
    : never
  : never

export interface ProjectCenterApi {
  /** 列表：阶段与关键词筛选、稳定分页 */
  list: (query: ProjectQuery, signal?: AbortSignal) => Promise<ProjectEnvelope<AdminProjectsData>>
  detail: (id: string) => Promise<ProjectEnvelope<ProjectDetail>>
  /** 提交动作：带当前版本与幂等键；409 version_conflict 表示项目已被更新 */
  act: (id: string, body: ProjectActionBody) => Promise<ProjectEnvelope<ProjectWriteResult>>
}

// ===== 表单草稿、校验与载荷 =====

/** 每个动作提交都带的版本与操作人；幂等键由提交钩子按意图分配，页面不碰 */
export interface ProjectWrite {
  expected_version: number
  operator: string
}

export interface ActionField {
  name: string
  label: string
  /** text 单行；long 多行；date 日期；time 北京时间的日期时间；select 下拉 */
  kind: 'text' | 'long' | 'date' | 'time' | 'select'
  /** 契约的 maxLength */
  max: number
  required: boolean
  /** 契约给了缺省值（空串）：留空时也按缺省发送，生成类型里它是必填 */
  defaulted?: boolean
  options?: { value: string; label: string }[]
}

/** 带表单的五个动作。启动实施在商机详情发起；登记实际收支是数值表单，另见 ActualsDraft */
export type FormAction = 'start_implementation' | 'record_delivery' | 'start_rework' | 'enter_maintenance' | 'maintenance_checkin'
export const ACTION_FIELDS: Record<FormAction, ActionField[]> = {
  start_implementation: [
    { name: 'owner', label: '实施负责人', kind: 'text', max: 100, required: true },
    { name: 'confirmed_scope', label: '实施范围', kind: 'long', max: 2000, required: true },
    { name: 'planned_delivery_date', label: '计划交付日', kind: 'date', max: 40, required: true },
    { name: 'note', label: '备注', kind: 'long', max: 2000, required: false, defaulted: true },
  ],
  record_delivery: [
    { name: 'deliverables', label: '交付物说明', kind: 'long', max: 2000, required: true },
    { name: 'actual_delivery_date', label: '实际交付日', kind: 'date', max: 40, required: true },
    {
      name: 'acceptance_result',
      label: '验收结果',
      kind: 'select',
      max: 20,
      required: true,
      options: (Object.keys(ACCEPTANCE_LABEL) as AcceptanceResult[]).map((value) => ({ value, label: ACCEPTANCE_LABEL[value] })),
    },
    { name: 'acceptance_evidence_ref', label: '验收凭据出处', kind: 'text', max: 500, required: true },
    { name: 'acceptance_note', label: '验收备注', kind: 'long', max: 2000, required: false, defaulted: true },
  ],
  start_rework: [
    { name: 'reason', label: '拒收原因', kind: 'long', max: 2000, required: true },
    { name: 'corrective_plan', label: '整改计划', kind: 'long', max: 2000, required: false, defaulted: true },
  ],
  enter_maintenance: [
    { name: 'maintenance_owner', label: '维护责任人', kind: 'text', max: 100, required: true },
    { name: 'next_followup_at', label: '下次跟进时间', kind: 'time', max: 40, required: false },
    { name: 'service_note', label: '服务备注', kind: 'long', max: 2000, required: false, defaulted: true },
  ],
  maintenance_checkin: [
    { name: 'note', label: '回访记录', kind: 'long', max: 2000, required: true },
    { name: 'next_followup_at', label: '下次跟进时间', kind: 'time', max: 40, required: false },
  ],
}
/** 带版本自定义交接字段的动作取自哪个阶段的要求 */
export const ACTION_STAGE: Partial<Record<FormAction, RequirementStage>> = {
  start_implementation: 'implementation',
  record_delivery: 'delivery',
  enter_maintenance: 'maintenance',
}
/** 与结构化入参同名的字段由服务端自动映射（HandoverStore.BUILTIN_ARG_TO_FIELD）：表单不重复填写，也不放进 field_values */
export const BUILTIN_FIELD: Record<RequirementStage, readonly string[]> = {
  implementation: ['负责人', '实施范围', '计划交付日'],
  delivery: ['交付物说明', '实际交付日', '验收结果'],
  maintenance: ['维护责任人', '下次跟进时间', '复购/服务备注'],
}

/** 填写值：动作字段按字段名，自定义交接字段按配置的字段名，两处分开存以免同名相混 */
export type FieldValues = Record<string, string>

/** 某阶段要填的版本自定义字段：去掉与结构化入参同名的；没有要求时为空 */
export function customFieldsOf(requirements: ProjectRequirements | null): ProjectRequirements['fields'] {
  if (!requirements) return []
  return requirements.fields.filter((field) => !BUILTIN_FIELD[requirements.stage].includes(field.name))
}

/** 自定义字段校验：必填缺失逐条列出 */
export function validateFieldValues(fields: ProjectRequirements['fields'], values: FieldValues): string[] {
  return fields.filter((field) => field.requirement === '必填' && !(values[field.name] ?? '').trim()).map((field) => `请填写${field.name}`)
}

/** 自定义字段载荷：去掉首尾空白，留空的不发送 */
export function fieldValuesBody(fields: ProjectRequirements['fields'], values: FieldValues): Record<string, string> {
  return Object.fromEntries(fields.flatMap((field) => ((values[field.name] ?? '').trim() ? [[field.name, values[field.name]!.trim()]] : [])))
}

type Problems = string[]

const DATE = /^\d{4}-\d{2}-\d{2}$/
const WALL_CLOCK = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/
const MAX_OPERATOR = 100

/** 动作表单校验：操作人、必填、长度、日期与时间格式、下拉取值、自定义必填字段；逐条列出问题 */
export function validateActionDraft(action: FormAction, values: FieldValues, extra: FieldValues, requirements: ProjectRequirements | null): Problems {
  const problems: Problems = [...validateOperator((values.operator ?? '').trim())]
  if ((values.operator ?? '').trim().length > MAX_OPERATOR) problems.push(`操作人不能超过 ${MAX_OPERATOR} 个字符`)
  for (const field of ACTION_FIELDS[action]) {
    const value = (values[field.name] ?? '').trim()
    if (!value) {
      if (field.required) problems.push(field.kind === 'select' ? `请选择${field.label}` : `请填写${field.label}`)
      continue
    }
    if (value.length > field.max) problems.push(`${field.label}不能超过 ${field.max} 个字符`)
    else if (field.kind === 'date' && !DATE.test(value)) problems.push(`${field.label}须为日期（YYYY-MM-DD）`)
    else if (field.kind === 'time' && !WALL_CLOCK.test(value)) problems.push(`${field.label}须为日期时间（年-月-日 时:分）`)
    else if (field.kind === 'select' && !field.options?.some((option) => option.value === value)) problems.push(`请选择${field.label}`)
  }
  problems.push(...validateFieldValues(customFieldsOf(requirements), extra))
  return problems
}

/**
 * 动作载荷：只带契约字段。留空的选填项：契约给了缺省值的按缺省（空串）发送，其余不发；时间按北京时间换成 ISO 时刻；
 * 启动实施的实施基准 assessmentId 取自商机详情 handover.assessment_id。
 */
export function actionBody(
  action: FormAction,
  values: FieldValues,
  extra: FieldValues,
  requirements: ProjectRequirements | null,
  write: ProjectWrite,
  assessmentId = '',
): ProjectActionIntent {
  const body: Record<string, unknown> = { ...write, action }
  for (const field of ACTION_FIELDS[action]) {
    const value = (values[field.name] ?? '').trim()
    if (value || field.defaulted) body[field.name] = field.kind === 'time' ? beijingToIso(value) : value
  }
  if (ACTION_STAGE[action] !== undefined) body.field_values = fieldValuesBody(customFieldsOf(requirements), extra)
  if (action === 'start_implementation') body.assessment_id = assessmentId
  return body as ProjectActionIntent
}

export interface ActualsDraft {
  operator: string
  scope: ActualsScope
  revenue: string
  quantities: FieldValues
  items: FieldValues
  labor_hours: string
  labor_hourly_rate: string
  peak_cash: string
  evidence_ref: string
  note: string
}

/** 实际收支表单的空草稿：键取自详情 actuals_form[scope] */
export function emptyActualsDraft(form: ActualsFormScope, scope: ActualsScope): ActualsDraft {
  const blanks = (entries: { key: string }[]) => Object.fromEntries(entries.map((entry) => [entry.key, '']))
  return {
    operator: '',
    scope,
    revenue: '',
    quantities: blanks(form.quantities),
    items: blanks(form.items),
    labor_hours: '',
    labor_hourly_rate: '',
    peak_cash: '',
    evidence_ref: '',
    note: '',
  }
}

const knownNumber = (value: string): number | null => {
  const trimmed = value.trim()
  return trimmed && Number.isFinite(Number(trimmed)) ? Number(trimmed) : null
}

/**
 * 实际收支登记校验。收入、数量、各项成本与人工小时须有凭据数值：留空即未知，这里拦下并列出缺项，不提交也不记零
 * （服务端对未知同样拒绝，422 actuals_unknown）；填 0 只表示确认无此项。人工时薪与峰值资金占用可以未知。
 */
export function validateActualsDraft(draft: ActualsDraft, form: ActualsFormScope): Problems {
  const operator = draft.operator.trim()
  const problems: Problems = [...validateOperator(operator)]
  if (operator.length > MAX_OPERATOR) problems.push(`操作人不能超过 ${MAX_OPERATOR} 个字符`)
  const missing: string[] = []
  const check = (label: string, value: string, required: boolean) => {
    if (!value.trim()) {
      if (required) missing.push(label)
    } else if (knownNumber(value) === null || knownNumber(value)! < 0) problems.push(`${label}须为非负数`)
  }
  check('实际收入', draft.revenue, true)
  for (const { key, label } of form.quantities) check(label, draft.quantities[key] ?? '', true)
  for (const { key, label } of form.items) check(label, draft.items[key] ?? '', true)
  check('实际人工小时', draft.labor_hours, true)
  check('实际人工时薪', draft.labor_hourly_rate, false)
  check('实际峰值资金占用', draft.peak_cash, false)
  if (missing.length > 0) problems.push(`未知的收支不能记为零，补齐凭据后再登记：${missing.join('、')}`)
  const ref = draft.evidence_ref.trim()
  if (!ref) problems.push('请填写收支凭据出处')
  else if (ref.length > 500) problems.push('收支凭据出处不能超过 500 个字符')
  if (draft.note.trim().length > 2000) problems.push('备注不能超过 2000 个字符')
  return problems
}

/** 实际收支载荷：键与币种、周期取自 actuals_form[scope]；必填的数值都是已知数，时薪与峰值资金占用留空时不发（服务端按未知处理） */
export function actualsBody(draft: ActualsDraft, form: ActualsFormScope, write: ProjectWrite): Extract<ProjectActionIntent, { action: 'record_actuals' }> {
  const optional = (value: string) => (value.trim() ? knownNumber(value) : undefined)
  return {
    ...write,
    action: 'record_actuals',
    scope: draft.scope,
    currency: form.currency,
    period: form.period,
    revenue: knownNumber(draft.revenue),
    quantities: Object.fromEntries(form.quantities.map(({ key }) => [key, knownNumber(draft.quantities[key] ?? '')])),
    items: Object.fromEntries(form.items.map(({ key }) => [key, knownNumber(draft.items[key] ?? '')])),
    labor_hours: knownNumber(draft.labor_hours),
    ...(draft.labor_hourly_rate.trim() ? { labor_hourly_rate: optional(draft.labor_hourly_rate) } : {}),
    ...(draft.peak_cash.trim() ? { peak_cash: optional(draft.peak_cash) } : {}),
    evidence_ref: draft.evidence_ref.trim(),
    note: draft.note.trim(),
  }
}

// ===== 收益对比 =====

const round = (amount: number) => Math.round(amount * 1e6) / 1e6

/** 金额文字：未知保留「未知」；数值去掉浮点误差 */
export function money(amount: number | null | undefined, currency: string): string {
  return amount === null || amount === undefined ? '未知' : `${currency} ${round(amount)}`
}

/** 差异文字（实际 − 估算）：带正负号；未知保留「未知」 */
export function deltaText(delta: number | null | undefined, currency: string): string {
  return delta === null || delta === undefined ? '未知' : `${delta > 0 ? '+' : ''}${money(delta, currency)}`
}

// ===== 往返地址：保留模式与列表上下文 =====

/** 地址里放上下文的参数名：值是来源页面查询串的编码 */
export const LIST_PARAM = 'list'
export const OPP_PARAM = 'opp'

/** 来源页面的查询串：去掉模式与指定参数后返回；模式由链接按当前状态另加，不从上下文里带出 */
export function contextOf(params: URLSearchParams, drop: readonly string[] = []): string {
  const next = new URLSearchParams(params)
  for (const key of ['mode', ...drop]) next.delete(key)
  return next.toString()
}

/** 读出地址里的上下文：空串按没有处理，模式一律不带出 */
export function contextParam(params: URLSearchParams, name: string): string | null {
  const next = new URLSearchParams(params.get(name) ?? '')
  next.delete('mode')
  return next.toString() || null
}

const withSearch = (pathname: string, search: string) => (search ? `${pathname}?${search}` : pathname)

/** 项目详情：带返回用的上下文（项目列表条件、来源商机页面的查询串） */
export function projectPath(id: string, mode: DataMode, context: { list?: string | null; opp?: string | null } = {}): string {
  const search = new URLSearchParams()
  if (context.list) search.set(LIST_PARAM, context.list)
  if (context.opp) search.set(OPP_PARAM, context.opp)
  return withSearch(`/projects/${encodeURIComponent(id)}`, withMode(mode, search.toString()))
}

/** 项目列表：回到离开时的那一页 */
export function projectsPath(mode: DataMode, list: string | null): string {
  return withSearch('/projects', withMode(mode, list ?? ''))
}

/** 商机中心（打开指定商机）：带上项目列表条件，商机的「项目」入口回到项目时用 */
export function opportunityPath(mode: DataMode, opp: string, list?: string | null): string {
  const next = new URLSearchParams(opp)
  next.delete('mode')
  next.delete(LIST_PARAM)
  if (list) next.set(LIST_PARAM, list)
  return withSearch('/opportunities', withMode(mode, next.toString()))
}

// ===== 说明文案 =====

export const PROJECT_MANAGE_NOTE =
  '管理工作台：动作能否执行由服务端按冻结版本的证据判定，这里只列出服务端给出的可用动作与原因。提交带当前版本，项目被更新过会提示重新确认。'
export const PROJECT_READONLY_NOTE = '当前服务未开放管理：项目与交接记录只在开放管理的工作台读取和登记，这里不发请求、不显示项目。'
export const PROJECT_UNWIRED_NOTE = '当前构建未接入项目数据来源：本页不读取、不显示项目，也不以样例代替。'
export const PROJECT_NO_SAMPLE_NOTE = '演示数据没有项目样例：本页不读取、不显示项目，也不以样例代替。'
export const ACTUALS_NOTE =
  '实际收支只作登记与对照：未知的收入、成本、数量与工时须补齐凭据后才能登记，不记为零；币种与收益周期须与实施基准一致，不混算；不改变买家需求确认率与限时有效报价率。'

// ===== 运行时形状校验（live 绑定用）=====
// 契约必填字段逐项核对；【契约外】的四处只核对页面用到的键（键取自服务端组装处），额外键原样保留。

const nullable = (check: Check): Check => (v, p) => (v === null ? null : check(v, p))
const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const num: Check = (v, p) => (typeof v === 'number' && Number.isFinite(v) ? null : `${p} 应为有限数字`)
const bool: Check = (v, p) => (typeof v === 'boolean' ? null : `${p} 应为布尔值`)
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    (typeof v === 'string' && (values as readonly string[]).includes(v) ? null : `${p} 应为 ${values.join(' | ')}`)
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
const record: Check = (v, p) => (isRecord(v) ? null : `${p} 应为对象`)
const strings: Check = (v, p) => (isStringArray(v) ? null : `${p} 应为字符串数组`)

const PROJECT_FIELDS: Record<string, Check> = {
  id: str,
  stage: oneOf(PROJECT_STAGES),
  stage_label: str,
  title: str,
  path_type: nullable(str),
  data_class: oneOf(['operational', 'simulated']),
  opportunity_id: nullable(str),
  scout_id: str,
  version_id: str,
  owner: str,
  planned_delivery_date: str,
  actual_delivery_date: nullable(str),
  acceptance_result: nullable(oneOf(Object.keys(ACCEPTANCE_LABEL))),
  rework_round: int,
  next_followup_at: nullable(str),
  version: int,
  started_at: str,
  updated_at: str,
}
const REQUIREMENTS: Check = shape({
  stage: oneOf(REQUIREMENT_STAGES),
  fields: list(shape({ name: str, requirement: oneOf(['必填', '选填']) })),
  required: strings,
  optional: strings,
  entry_condition: str,
  next_stage: str,
})
const BY_STAGE: Check = (v, p) => {
  if (!isRecord(v)) return `${p} 应为对象`
  for (const stage of REQUIREMENT_STAGES) {
    const problem = REQUIREMENTS(v[stage], `${p}.${stage}`)
    if (problem) return problem
  }
  return null
}
const KEYED: Check = shape({ key: str, label: str })
const ACTUAL: Check = shape({
  actual_id: str,
  scope: oneOf(Object.keys(SCOPE_LABEL)),
  currency: str,
  period: str,
  revenue: num,
  quantities: record,
  items: record,
  labor_hours: num,
  labor_hourly_rate: nullable(num),
  peak_cash: nullable(num),
  total_cost: num,
  net: num,
  roi: nullable(num),
  recorded_by: str,
  evidence_ref: str,
  note: str,
  recorded_at: str,
})
const COMPARISON: Check = shape({
  scope: oneOf(Object.keys(SCOPE_LABEL)),
  currency: str,
  period: str,
  actual_id: str,
  baseline_integrity_ok: bool,
  newer_scenarios_count: int,
  line_items: list(shape({ key: str, label: str, kind: oneOf(['revenue', 'cost']), estimated: num, actual: num, delta: num })),
  summary: shape({
    estimated_revenue: num,
    actual_revenue: num,
    revenue_delta: num,
    estimated_total_cost: num,
    actual_total_cost: num,
    total_cost_delta: num,
    estimated_net: num,
    actual_net: num,
    net_delta: num,
    estimated_peak_cash: nullable(num),
    actual_peak_cash: nullable(num),
    estimated_roi: nullable(num),
    actual_roi: nullable(num),
  }),
  reconciliation_ok: bool,
})
const DETAIL: Check = shape({
  ...PROJECT_FIELDS,
  confirmed_scope: str,
  deliverables: nullable(str),
  acceptance_note: nullable(str),
  acceptance_evidence_ref: nullable(str),
  maintenance_owner: nullable(str),
  service_note: nullable(str),
  started_by: nullable(str),
  delivered_at: nullable(str),
  delivered_by: nullable(str),
  opportunity: nullable(shape({ opportunity_id: str, title: str, path_type: str, data_class: str })),
  config: shape({
    scout_id: str,
    version_id: str,
    implementation_entry_condition: str,
    delivery_entry_condition: str,
    maintenance_entry_condition: str,
    followup_config: record,
  }),
  requirements: BY_STAGE,
  baseline: shape({
    assessment_id: nullable(str),
    model_id: nullable(str),
    currency: nullable(str),
    period: nullable(str),
    created_at: nullable(str),
    integrity_ok: bool,
    summary_metrics: nullable(record),
  }),
  available_actions: list(shape({ action: oneOf(PROJECT_ACTIONS), label: str, allowed: bool, reason: nullable(str) })),
  history: list(shape({ event_id: str, event_type: str, occurred_at: str, payload: record })),
  actuals: list(ACTUAL),
  actuals_form: nullable((v, p) => {
    if (!isRecord(v)) return `${p} 应为对象`
    for (const scope of Object.keys(SCOPE_LABEL)) {
      const form = v[scope]
      if (form === undefined) continue
      const problem = shape({ currency: str, period: str, items: list(KEYED), quantities: list(KEYED) })(form, `${p}.${scope}`)
      if (problem) return problem
    }
    return null
  }),
  comparison: nullable(COMPARISON),
})

export const PROJECT_CHECKS = {
  list: shape({ items: list(shape(PROJECT_FIELDS)), total: int, page: int, page_size: int }),
  detail: DETAIL,
  write: shape({
    action: shape({ action_id: str, action: oneOf(PROJECT_ACTIONS), operator: str, recorded_at: str, replayed: bool }),
    project: DETAIL,
  }),
} as const
