// M4 探测管理：对齐 api/openapi.json（sha256 3ec8e4a5…85ad26 登记）的 /api/v1/admin/* 契约。
// 信封统一 {"data", "meta":{mode:"admin", as_of}}；写请求需先 GET capability 取 csrf_token，
// 之后带 X-CSRF-Token 与 Content-Type: application/json。手动运行与重试按意图带 Idempotency-Key。
// 运行中轮询、409 只刷新、词汇表外原值原样显示的约定沿用第一段。
import { ApiError, type PathType } from './contract'
import type { components } from './schema.d.ts'

type W = components['schemas']

// ===== 服务原值类型（契约投影，不重命名服务字段）=====
export type AdminMeta = W['AdminMeta']
export type Capability = W['Capability']
export type AdminScoutsData = W['AdminScoutsData']
export type AdminScoutItem = W['AdminScoutItem']
export type AdminScoutDetail = W['AdminScoutDetail']
export type VersionView = W['VersionView']
export type ScheduleView = W['ScheduleView']
export type CollectionRunSummary = W['CollectionRunSummary']
export type ScheduleRunSummary = W['ScheduleRunSummary']
export type CollectionRunDetail = W['CollectionRunDetail']
export type ScheduleRunDetail = W['ScheduleRunDetail']
export type ScheduleStep = W['ScheduleStep']
export type RunItemView = W['RunItemView']
export type SchedulerState = W['SchedulerState']
export type RunsData = W['RunsData']
export type ScheduleRunsData = W['ScheduleRunsData']
export type RunItemsData = W['RunItemsData']
export type AdminRunDetail = CollectionRunDetail | ScheduleRunDetail
/** 运行详情二选一：按 kind 区分（collection = 采集运行，increment = 定时增量） */
export const isIncrementRun = (run: AdminRunDetail): run is ScheduleRunDetail => run.kind === 'increment'

export interface Envelope<T> {
  data: T
  meta: AdminMeta
}

// ===== 表单草稿 =====
export interface ScoutDraft {
  name: string
  path_type: PathType
  source_id: string
  change_note: string
  title_keywords: string
  exclude_keywords: string
  min_amount: number | null
  /** 创作者授权门槛；仅路径 B 暴露 */
  creator_auth_gate: boolean
  /** 激活版本的 screening 段原文；编辑时以它为底覆盖四字段，其余段由服务端沿用药活版本 */
  baseConfig: { screening?: unknown } | null
}

export interface ScheduleDraft {
  timezone: string
  frequency: 'interval' | 'daily'
  interval_minutes: number | null
  /** HH:MM（调度时区） */
  daily_at: string | null
  budget_requests: number
  page_size: number
  /** 契约必填：谁在操作（审计字段，≤100 字符） */
  operator: string
}

/** 新建请求体：config 只放 screening 白名单四字段，其余段由服务端默认补齐并冻结 */
export function createBody(draft: ScoutDraft): { name: string; path_type: PathType; source_id: string; change_note?: string; config: Record<string, unknown> } {
  return {
    name: draft.name,
    path_type: draft.path_type,
    source_id: draft.source_id,
    ...(draft.change_note.trim() ? { change_note: draft.change_note } : {}),
    config: { screening: screeningOf(draft) },
  }
}

/** 编辑请求体：只传 screening 段（原文 + 四字段覆盖），其余段由服务端沿用药活版本。
 * 8807 实测（verification/m4/edit-roundtrip.txt）：整体回传原文会把响应层脱敏后的
 * `[路径]` 写回 fine.inputs_file，冻结指纹丢失；screening-only 编辑保留全部段与冻结。
 * base_version_id 由调用方带；source_id 缺省沿用当前来源。 */
export function editBody(draft: ScoutDraft, baseVersionId: string): { name: string; config: Record<string, unknown>; base_version_id: string; change_note?: string; source_id?: string } {
  const prevScreening =
    typeof draft.baseConfig?.screening === 'object' && draft.baseConfig.screening !== null
      ? (draft.baseConfig.screening as Record<string, unknown>)
      : {}
  return {
    name: draft.name,
    config: { screening: { ...prevScreening, ...screeningOf(draft) } },
    base_version_id: baseVersionId,
    ...(draft.source_id ? { source_id: draft.source_id } : {}),
    ...(draft.change_note.trim() ? { change_note: draft.change_note } : {}),
  }
}

function screeningOf(draft: ScoutDraft): Record<string, unknown> {
  return {
    title_keywords: draft.title_keywords,
    exclude_keywords: draft.exclude_keywords,
    min_amount: draft.path_type === 'procurement' ? draft.min_amount : null,
    creator_auth_gate: draft.path_type === 'creator' ? draft.creator_auth_gate : false,
  }
}

/** 从激活版本 config 读表单初值；config 不是对象时给安全默认 */
export function draftFromDetail(detail: AdminScoutDetail): ScoutDraft {
  const version = detail.versions.find((v) => v.version_id === detail.active_version_id) ?? null
  const cfg = version?.config && typeof version.config === 'object' ? (version.config as Record<string, unknown>) : {}
  const section = (name: string): Record<string, unknown> => {
    const part = cfg[name]
    return typeof part === 'object' && part !== null && !Array.isArray(part) ? (part as Record<string, unknown>) : {}
  }
  const screening = section('screening')
  const source = section('source')
  const minAmount = typeof screening.min_amount === 'number' && Number.isFinite(screening.min_amount) ? screening.min_amount : null
  return {
    name: detail.name,
    path_type: detail.path_type,
    // 来源取服务端回写后的登记值（config.source.source_id）；编辑时原样传回，服务端按同一来源重新校验
    source_id: typeof source.source_id === 'string' ? source.source_id : '',
    change_note: '',
    title_keywords: typeof screening.title_keywords === 'string' ? screening.title_keywords : '',
    exclude_keywords: typeof screening.exclude_keywords === 'string' ? screening.exclude_keywords : '',
    min_amount: minAmount,
    creator_auth_gate: screening.creator_auth_gate === true,
    baseConfig: { screening: section('screening') },
  }
}

/** 定时表单初值；ScheduleSaveBody 必填 page_size 与 operator */
export function scheduleDraftFromView(view: ScheduleView, operator: string): ScheduleDraft {
  return {
    timezone: view.timezone,
    frequency: view.frequency,
    interval_minutes: view.interval_minutes,
    daily_at: view.daily_at,
    budget_requests: view.budget_requests,
    page_size: view.page_size,
    operator,
  }
}

// ===== 校验（边界取自契约：name≤200、note≤500、interval 1–1440、budget/page_size 1–100、operator 1–100）=====
export function validateDraft(draft: ScoutDraft): string[] {
  const problems: string[] = []
  if (!draft.name.trim()) problems.push('请填写探测名称')
  if (!draft.source_id.trim()) problems.push('请选择数据来源')
  if (draft.change_note.length > 500) problems.push('变更说明不能超过 500 字')
  if (draft.path_type === 'procurement' && draft.min_amount !== null && (!(draft.min_amount >= 0) || !Number.isFinite(draft.min_amount)))
    problems.push('最低金额应为不小于 0 的数字')
  return problems
}

export function validateSchedule(s: ScheduleDraft): string[] {
  const problems: string[] = []
  if (!s.operator.trim()) problems.push('请填写操作人')
  // 契约 schema 允许 1–1440；服务端业务下限 15 分钟（8807 实测 422「间隔不能小于 15 分钟」），前端预校验对齐
  if (s.frequency === 'interval' && (s.interval_minutes === null || s.interval_minutes < 15 || s.interval_minutes > 1440))
    problems.push('按间隔运行需填写 15–1440 的间隔分钟')
  if (s.frequency === 'daily' && !/^\d{2}:\d{2}$/.test(s.daily_at ?? '')) problems.push('每天定时需按 HH:MM 填写执行时间')
  if (!(s.budget_requests >= 1 && s.budget_requests <= 100)) problems.push('单次请求上限须在 1–100')
  if (!(s.page_size >= 1 && s.page_size <= 100)) problems.push('分页大小须在 1–100')
  return problems
}

// ===== 客户端接口（live 实现见 api/live.ts；测试注入合成实现）=====
export interface AdminApi {
  /** 能力发现：写前置（csrf_token）与未配置原因；永远 200 */
  capability: () => Promise<Capability>
  list: () => Promise<Envelope<AdminScoutsData>>
  detail: (id: string) => Promise<Envelope<AdminScoutDetail>>
  create: (body: ReturnType<typeof createBody>) => Promise<Envelope<AdminScoutDetail>>
  /** 409 version_conflict 表示 base_version_id 过期 */
  edit: (id: string, body: ReturnType<typeof editBody>) => Promise<Envelope<AdminScoutDetail>>
  setStatus: (id: string, status: 'draft' | 'enabled') => Promise<Envelope<AdminScoutDetail>>
  saveSchedule: (id: string, body: ScheduleDraft) => Promise<Envelope<ScheduleView>>
  pauseSchedule: (id: string, operator: string) => Promise<Envelope<ScheduleView>>
  resumeSchedule: (id: string, operator: string) => Promise<Envelope<ScheduleView>>
  /** 采集运行历史（手动与定时触发都含） */
  runs: (id: string, limit?: number) => Promise<Envelope<RunsData>>
  /** 定时增量历史（回放工作台按承诺 blocked） */
  scheduleRuns: (id: string) => Promise<Envelope<ScheduleRunsData>>
  runDetail: (runId: string) => Promise<Envelope<AdminRunDetail>>
  runItems: (runId: string) => Promise<Envelope<RunItemsData>>
  /** 手动运行：异步受理（queued 或 blocked），按意图携带 Idempotency-Key */
  runNow: (id: string, idempotencyKey: string) => Promise<Envelope<AdminRunDetail>>
  /** 重试：采集运行沿用原输入，增量重做失败步骤；无可重做步骤 422 */
  retryRun: (runId: string, idempotencyKey: string) => Promise<Envelope<AdminRunDetail>>
}


// ===== 词汇表 =====
/** 页头标识分流：回放工作台标注隔离测试，不得使用「真实数据」字样；其余来源返回 null 走 M3 文案 */
export function adminBadgeName(origin: string | null | undefined): string | null {
  if (origin === 'replay') return '回放工作台 · 隔离测试'
  if (origin === 'workbench') return '管理工作台'
  return null
}

/** 数据模式按钮的短文案：管理实例（回放或独立管理库）显示「管理工作台」，不写「真实数据」 */
export function adminModeLabel(origin: string | null | undefined): string | null {
  return origin === 'replay' || origin === 'workbench' ? '管理工作台' : null
}

export const SCOUT_STATUS_LABEL: Record<string, string> = { draft: '草稿', enabled: '启用' }
export const SCHEDULE_STATE_LABEL: Record<string, string> = { idle: '空闲', running: '运行中', paused: '已暂停' }
export const TRIGGER_LABEL: Record<string, string> = { manual: '手动触发', scheduled: '定时触发', recovery: '中断恢复' }
export const STEP_STATUS_LABEL: Record<string, string> = { ok: '成功', failed: '失败', skipped: '跳过', empty: '无新内容', blocked: '已阻断' }
export const FREQUENCY_LABEL: Record<string, string> = { interval: '按间隔', daily: '每天定时' }
export const RUN_STATUS_LABEL: Record<string, string> = {
  queued: '排队中', running: '运行中', succeeded: '运行成功', failed: '运行失败', blocked: '已阻断', interrupted: '已中断', partial: '部分成功',
}
export const RUN_KIND_LABEL: Record<string, string> = { collection: '采集运行', increment: '定时增量' }

/** 词汇表之外的值原样显示；null/空串返回 null（界面显示未知/—） */
export const statusText = (table: Record<string, string>, value: string | null | undefined): string | null =>
  value === null || value === undefined || value === '' ? null : (table[value] ?? value)

/** 排队中或运行中的执行需要轮询运行历史；其余停表 */
export const isRunActive = (status: string | null | undefined): boolean => status === 'queued' || status === 'running'

export function runsRefetchInterval(runs: { status: string }[] | undefined): number | false {
  if (!runs?.some((run) => isRunActive(run.status))) return false
  return 3000
}

/** 意图幂等 key：每次独立意图一个新值；网络重送由调用方复用（见 hooks 的 reuseKey） */
export function newIdempotencyKey(): string {
  const c = globalThis.crypto as Crypto | undefined
  if (c && typeof c.randomUUID === 'function') return c.randomUUID()
  return `ui-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

/** 网络类失败：意图是否到达服务端未知，重送必须复用同一个 Idempotency-Key */
export const isNetworkError = (error: unknown): boolean => error instanceof ApiError && (error.code === 'network' || error.status === 0)

/** 409 判断：编辑基线过期（version_conflict）与重复提交（run_in_progress）分开给文案 */
export const isConflict = (error: unknown): boolean => error instanceof ApiError && error.code === 'version_conflict' && error.status === 409
export const isRunInProgress = (error: unknown): boolean => error instanceof ApiError && error.code === 'run_in_progress' && error.status === 409

/** 写被拒：界面禁用按钮并解释原因，绝不显示成功 */
export const isWriteRejected = (error: unknown): boolean =>
  error instanceof ApiError && ['management_disabled', 'admin_not_configured', 'csrf_required', 'csrf_invalid'].includes(error.code)

/** 路径说明（新建页选择卡片）；与来源候选一样是产品事实，不放组件文件 */
export const PATH_CHOICES: { type: PathType; note: string }[] = [
  { type: 'procurement', note: '跨境小批量采购：授权获取的海外采购询价，带数量、目的地和交期。' },
  { type: 'creator', note: '博主定制产品：受众求购或 DIY 信号，关联潜在博主，需授权出处。' },
]

/** 内置录制来源候选（服务端白名单校验兜底；契约没有来源列表端点，候选取自工作台内置登记） */
export const SOURCE_OPTIONS: Record<PathType, { source_id: string; name: string }[]> = {
  procurement: [
    { source_id: 'find-tender-replay', name: '采购公告回放（内置录制）' },
    { source_id: 'find-tender-api', name: 'Find a Tender 公开接口（需授权配置）' },
  ],
  creator: [
    { source_id: 'creator-operator-file', name: '博主候选运营输入文件（内置录制）' },
  ],
}
