import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQueries, useQuery, useQueryClient, type UseQueryOptions, type UseQueryResult } from '@tanstack/react-query'
import {
  ApiError,
  TRANSPORT,
  apiFor,
  createBody,
  editBody,
  newIdempotencyKey,
  pagesOf,
  runsRefetchInterval,
  type DataMode,
  type LoadedPages,
  type ListItem,
  type ManageActionBody,
  type ManageActionDraft,
  type ManageActionResult,
  type OpportunityPageData,
  type OpportunityQuery,
  type Status,
  type AdminRunDetail,
  type AdminScoutDetail,
  type Capability,
  type Envelope,
  type RunsData,
  type ScheduleDraft,
  type ScheduleRunsData,
  type ScheduleView,
  type ScoutDraft,
} from '@/api'
import {
  type DemandNoteSaveResult,
  type NoteDraft,
  type OpportunityNoteSaveResult,
} from '@/api/demand-leads'
import {
  SUPPLIER_READONLY_NOTE,
  SUPPLIER_UNWIRED_NOTE,
  contactBody,
  quoteLinkBody,
  supplierBody,
  supplierEditBody,
  type AdminSupplierDetail,
  type AdminSupplierWriteResult,
  type ContactDraft,
  type QuoteLink,
  type SupplierCenterApi,
  type SupplierDraft,
  type SupplierEnvelope,
  type SupplierQuery,
  type SupplierWrite,
} from '@/api/suppliers'
import {
  PROJECT_NO_SAMPLE_NOTE,
  PROJECT_READONLY_NOTE,
  PROJECT_UNWIRED_NOTE,
  type ProjectActionIntent,
  type ProjectCenterApi,
  type ProjectEnvelope,
  type ProjectQuery,
  type ProjectWriteResult,
} from '@/api/projects'
import {
  ANALYTICS_DEMO_WORKBENCH_NOTE,
  ANALYTICS_MOCK_REAL_WORKBENCH_NOTE,
  ANALYTICS_READONLY_WORKBENCH_NOTE,
  ANALYTICS_UNWIRED_WORKBENCH_NOTE,
  type AnalyticsCenterApi,
  type FrozenFilters,
  type WorkbenchAnalyticsQuery,
} from '@/api/analytics'
import {
  SETTINGS_DEMO_NOTE,
  SETTINGS_READONLY_NOTE,
  SETTINGS_UNCONFIGURED_NOTE,
  SETTINGS_UNWIRED_NOTE,
  buildSourceCreateBody,
  buildSourceEditBody,
  type AdminSourceDetail,
  type AdminSourceWriteResult,
  type ConnectorCatalogItem,
  type SettingsApi,
  type SettingsEnvelope,
  type SettingsSourceQuery,
  type SourceDraft,
} from '@/api/settings'

// 查询键一律以数据模式开头：演示与真实的同一页面不共用缓存

/** 翻页与筛选期间保留上一批数据，但不跨数据模式：切到真实时不能先显示演示行 */
function sameMode<T>(mode: DataMode, previous: T | undefined, previousQuery: { queryKey: readonly unknown[] } | undefined): T | undefined {
  return previousQuery?.queryKey[1] === mode ? previous : undefined
}

export function useOverview(mode: DataMode) {
  return useQuery({
    queryKey: ['overview', mode],
    queryFn: ({ signal }) => apiFor(mode).getOverview(signal),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useHealth() {
  return useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => apiFor('demo').getHealth!(signal),
    enabled: apiFor('demo').getHealth !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

// 商机列表页的读取结果：演示样例、M3 只读列表或管理商机列表
export type { OpportunityPageData }
export type OpportunityResult = { data: OpportunityPageData; meta: { mode: string; as_of: string } }
type Reader = (query: OpportunityQuery, signal?: AbortSignal) => Promise<OpportunityResult>

/**
 * 数据来源：manage 为管理商机（工作台数据，id 为 wbop-…，只有开放管理的实例可读），否则为 M3 只读列表。
 * 两者是不同的数据与 id，查询键的范围段把它们分开，同一数据模式下不共用缓存。
 */
function pageReader(mode: DataMode, manage: boolean): { scope: 'manage' | 'm3'; read: Reader } {
  if (!manage) return { scope: 'm3', read: (query, signal) => apiFor(mode).getOpportunities(query, signal) }
  const center = apiFor(mode).opportunityCenter!
  return { scope: 'manage', read: (query, signal) => center.list(query, signal) }
}

/** 商机列表；看板视图下 enabled=false，不与各分组查询重复发请求 */
export function useOpportunities(mode: DataMode, query: OpportunityQuery, enabled = true, manage = false) {
  const { scope, read } = pageReader(mode, manage)
  return useQuery({
    queryKey: ['opportunities', mode, scope, query],
    queryFn: ({ signal }) => read(query, signal),
    enabled,
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

// ===== M5 商机看板（各分组走与列表相同的接口与参数；查询键与列表同构，同筛选同页共用缓存）=====

export type OpportunityBoardPage = { status: Status; page: number }

/** 每个分组的第 1..N 页各占一个查询位；顺序为分组顺序，再按页码 */
export function boardPages(groups: readonly Status[], loaded: LoadedPages): OpportunityBoardPage[] {
  return groups.flatMap((status) =>
    Array.from({ length: pagesOf(loaded, status) }, (_, i) => ({ status, page: i + 1 })),
  )
}

/**
 * 看板数据：结果顺序与 boardPages 一致。useQueries 的 placeholderData 拿不到上一批查询
 * （query-core 5.108.6 类型定义：previousData 与 previousQuery 恒为 undefined），所以筛选变化时
 * 各列直接回到加载态，不保留旧数据；已加载的页在“加载更多”期间查询键不变，数据自然保留。
 */
export function useOpportunityBoard(
  mode: DataMode,
  query: OpportunityQuery,
  groups: readonly Status[],
  loaded: LoadedPages,
  enabled = true,
  manage = false,
) {
  const pages = useMemo(() => boardPages(groups, loaded), [groups, loaded])
  const { scope, read } = pageReader(mode, manage)
  const queries: UseQueryOptions<OpportunityResult, Error>[] = pages.map(({ status, page }) => ({
    queryKey: ['opportunities', mode, scope, { ...query, status, page }],
    queryFn: ({ signal }) => read({ ...query, status, page }, signal),
    enabled,
    retry: 1,
    refetchOnWindowFocus: false,
  }))
  return useQueries({ queries })
}

type ColumnResult = UseQueryResult<OpportunityResult, Error>

/** 一列：某个状态分组已加载的各页 */
export interface BoardColumn {
  status: Status
  /** 第 1..N 页，顺序即页码 */
  slots: ColumnResult[]
  items: ListItem[]
  /** 首屏尚未返回或失败时为 null */
  total: number | null
  pageCount: number
  /** 首屏失败：整列显示错误 */
  firstError: unknown | null
  /** 后续页失败：保留已加载的卡片，在列尾给出重试 */
  moreError: unknown | null
  fetchingMore: boolean
}

/** results 与 pages 顺序一致（见 boardPages）；分组顺序即列顺序 */
export function boardColumns(groups: readonly Status[], pages: OpportunityBoardPage[], results: ColumnResult[], pageSize: number): BoardColumn[] {
  const columns: BoardColumn[] = []
  let offset = 0
  for (const status of groups) {
    let end = offset
    while (end < pages.length && pages[end]!.status === status) end++
    const slots = results.slice(offset, end)
    const first = slots[0]
    const last = slots[slots.length - 1]
    const total = first?.data?.data.total ?? null
    const failed = slots.find((slot) => slot.isError)
    columns.push({
      status,
      slots,
      items: slots.flatMap<ListItem>((slot) => slot.data?.data.items ?? []),
      total,
      pageCount: total === null ? 1 : Math.max(1, Math.ceil(total / pageSize)),
      firstError: first?.isError ? first.error : null,
      moreError: !first?.isError && failed ? failed.error : null,
      fetchingMore: last?.isFetching ?? false,
    })
    offset = end
  }
  return columns
}

/** 商机详情：演示为样例扩展，真实按 ID 读取；切换模式时旧详情随查询键作废 */
export function useOpportunityDetail(mode: DataMode, id: string | undefined) {
  return useQuery({
    queryKey: ['opportunity-detail', mode, id],
    queryFn: () => apiFor(mode).getOpportunityDetail!(id!),
    enabled: !!id && apiFor(mode).getOpportunityDetail !== undefined,
  })
}

export function useScouts(mode: DataMode, enabled?: boolean) {
  return useQuery({
    queryKey: ['scouts', mode],
    queryFn: ({ signal }) => apiFor(mode).getScouts!(signal),
    enabled: (enabled ?? apiFor(mode).getScouts !== undefined) && apiFor(mode).getScouts !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useMetrics(mode: DataMode, query?: FrozenFilters) {
  const active =
    query && (query.batch_id || query.source || query.config_version)
      ? { batch_id: query.batch_id, source: query.source, config_version: query.config_version }
      : undefined
  return useQuery({
    queryKey: active ? ['metrics', mode, active] : ['metrics', mode],
    queryFn: ({ signal }) => apiFor(mode).getMetrics!(signal, active),
    enabled: apiFor(mode).getMetrics !== undefined,
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 工作台概览：只在能力明确「工作台已配置、未配置冻结报告」时读取；查询键与冻结概览（overview）分开，互不覆盖 */
export function useWorkbenchOverview(mode: DataMode, enabled: boolean) {
  return useQuery({
    queryKey: ['workbench-overview', mode],
    queryFn: ({ signal }) => apiFor(mode).workbenchOverview!.getOverview(signal),
    enabled: enabled && apiFor(mode).workbenchOverview !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 旧工作台地址：live 取自 /api/v1/health，mock 为约定值；health 失败时不回退 */
export function useLegacyUrl(): { url: string | null; error: boolean } {
  const health = useHealth()
  if (TRANSPORT === 'mock') return { url: 'http://127.0.0.1:8800', error: false }
  return { url: health.data?.legacy_url ?? null, error: health.isError }
}

/** 侧栏的 API 状态文字：连接失败时不显示当前状态，只给上次检测结果 */
export function apiStatusText(health: { status: string; version: string } | undefined, failed: boolean): string {
  if (!failed) return health ? `${health.status} · ${health.version}` : '检查中…'
  return health ? `连接失败 · 上次检测 ${health.status} · ${health.version}` : '连接失败'
}

/** 任一请求因网络失败后标记失联，并让健康检查重新探测；健康检查成功即恢复 */
export function useNetworkFailure(): boolean {
  const client = useQueryClient()
  const [failed, setFailed] = useState(false)
  useEffect(
    () =>
      client.getQueryCache().subscribe((action) => {
        if (action.query.queryKey[0] === 'health') return
        const { status, error } = action.query.state
        if (status === 'error' && error instanceof ApiError && error.code === 'network') {
          setFailed(true)
          void client.refetchQueries({ queryKey: ['health'] })
        } else if (status === 'success') {
          // 有请求成功说明服务已恢复，健康检查随之更新
          setFailed(false)
          void client.refetchQueries({ queryKey: ['health'] })
        }
      }),
    [client],
  )
  return failed
}

// ===== M4 探测管理（/api/v1/admin/*；查询键同样以数据模式开头）=====

/** 能力发现：管理分支与全部写操作的前置；管理列表仅在明确授权（write_enabled）后读取 */
export function useAdminCapability(mode: DataMode) {
  return useQuery({
    queryKey: ['admin-capability', mode],
    queryFn: () => apiFor(mode).manage!.capability(),
    enabled: apiFor(mode).manage !== undefined,
    staleTime: 30_000,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 管理列表：只在明确授权模式下读取；未配置实例不发请求、只显示解释 */
export function useAdminList(mode: DataMode, authorized: boolean) {
  return useQuery({
    queryKey: ['scouts-manage', mode],
    queryFn: () => apiFor(mode).manage!.list(),
    enabled: authorized && apiFor(mode).manage !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useAdminDetail(mode: DataMode, id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['scout-manage', mode, id],
    queryFn: () => apiFor(mode).manage!.detail(id!),
    enabled: !!id && enabled && apiFor(mode).manage !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
    // 到期兜底：useDueWake 到点刷新时若服务端 tick 尚未执行（迟到 tick），next_run_at 仍是过去
    // 时刻；按 data.next_run_at 的 duePolling 每 30 秒跟进 detail，直到服务端推进到未来即停表
    refetchInterval: (query) => duePolling((query.state.data as Envelope<AdminScoutDetail> | undefined)?.data.next_run_at),
  })
}

/** 到期轮询（兜底）：下次计划时刻已过但尚未看到结果时，按 30 秒（A 的 tick 周期）跟进；
 * 唤醒定时器（useDueWake）负责「未来 → 到点」的转换，两者配合覆盖静置页面。 */
export function duePolling(nextRunAt: string | null | undefined): number | false {
  if (!nextRunAt) return false
  const at = Date.parse(nextRunAt)
  return Number.isFinite(at) && at <= Date.now() ? 30_000 : false
}

/**
 * 到期唤醒：next_run_at 在未来时挂一个到点 setTimeout，到点调用 onDue（刷新详情与历史）。
 * 推进后按新时刻重设；暂停（清空）或卸载时清理定时器。回调经 ref 传递，不因重渲染重置计时。
 * 若到点时服务端 tick 尚未执行（next_run_at 未推进），effect 不重挂、不会风暴；
 * 由 duePolling 的 30 秒兜底接管，直到服务端推进到新的未来时刻。
 */
export function useDueWake(nextRunAt: string | null | undefined, onDue: () => void) {
  const cb = useRef(onDue)
  // 提交后同步更新回调：到点触发时拿到最新闭包，且不因重渲染重置计时
  useEffect(() => {
    cb.current = onDue
  })
  useEffect(() => {
    if (!nextRunAt) return
    const at = Date.parse(nextRunAt)
    if (!Number.isFinite(at)) return
    const timer = window.setTimeout(() => cb.current(), Math.max(0, at - Date.now()))
    return () => window.clearTimeout(timer)
  }, [nextRunAt])
}

/** 采集运行历史：有排队中或运行中的执行时每 3 秒轮询；到期未出结果时 30 秒跟进 */
export function useScoutRuns(mode: DataMode, id: string | undefined, enabled = true, dueAt?: string | null) {
  return useQuery({
    queryKey: ['scout-runs', mode, id],
    queryFn: () => apiFor(mode).manage!.runs(id!, 50),
    enabled: !!id && enabled && apiFor(mode).manage !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
    refetchInterval: (query) =>
      runsRefetchInterval((query.state.data as Envelope<RunsData> | undefined)?.data.items) || duePolling(dueAt),
  })
}

/** 定时增量历史（回放工作台按承诺 blocked）；与采集运行同节奏轮询由各自数据判定 */
export function useScheduleRuns(mode: DataMode, id: string | undefined, enabled = true, dueAt?: string | null) {
  return useQuery({
    queryKey: ['scout-schedule-runs', mode, id],
    queryFn: () => apiFor(mode).manage!.scheduleRuns(id!),
    enabled: !!id && enabled && apiFor(mode).manage !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
    refetchInterval: (query) =>
      runsRefetchInterval((query.state.data as Envelope<ScheduleRunsData> | undefined)?.data.items) || duePolling(dueAt),
  })
}

/** 单次运行详情：展开历史行时才读取（采集运行带条目，增量带步骤） */
export function useRunDetail(mode: DataMode, runId: string | undefined) {
  return useQuery({
    queryKey: ['admin-run', mode, runId],
    queryFn: () => apiFor(mode).manage!.runDetail(runId!),
    enabled: !!runId && apiFor(mode).manage !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 采集运行的条目列表：展开采集运行行时才读取 */
export function useRunItems(mode: DataMode, runId: string | undefined) {
  return useQuery({
    queryKey: ['admin-run-items', mode, runId],
    queryFn: () => apiFor(mode).manage!.runItems(runId!),
    enabled: !!runId && apiFor(mode).manage !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useAdminMutation<TData, TVars>(
  mutationFn: (vars: TVars) => Promise<TData>,
  invalidate: readonly unknown[],
  onSuccess?: (data: TData) => void,
) {
  const client = useQueryClient()
  // 双击保护：同一变更挂起期间的再次 mutate 直接忽略。浏览器里同任务的双击可能在 React
  // 把按钮置为禁用之前触发两次 mutate，仅靠 disabled 不够；结束（成功或失败）才复位。
  const inFlight = useRef(false)
  const mutation = useMutation({
    mutationFn,
    onSuccess: (data) => {
      onSuccess?.(data)
      // 写成功后让列表、详情、运行历史与能力回到服务状态；不在界面本地改数据
      for (const key of invalidate) void client.invalidateQueries({ queryKey: key as unknown[] })
    },
    onSettled: () => {
      inFlight.current = false
    },
  })
  const { mutate: originalMutate } = mutation
  const guardedMutate = (...args: Parameters<typeof originalMutate>) => {
    if (inFlight.current) return
    inFlight.current = true
    originalMutate(...args)
  }
  return { ...mutation, mutate: guardedMutate as typeof mutation.mutate }
}

export function useCreateScout(mode: DataMode) {
  return useAdminMutation<{ data: AdminScoutDetail }, ScoutDraft>(
    (draft) => apiFor(mode).manage!.create(createBody(draft)),
    [['scouts-manage'], ['admin-capability', mode]],
  )
}

export function useUpdateScout(mode: DataMode, id: string) {
  return useAdminMutation<{ data: AdminScoutDetail }, { draft: ScoutDraft; baseVersionId: string }>(
    ({ draft, baseVersionId }) => apiFor(mode).manage!.edit(id, editBody(draft, baseVersionId)),
    [['scouts-manage'], ['scout-manage', mode, id]],
  )
}

/** Scout 启停（draft / enabled），与定时启用分开 */
export function useSetScoutStatus(mode: DataMode, id: string) {
  return useAdminMutation<{ data: AdminScoutDetail }, 'draft' | 'enabled'>(
    (status) => apiFor(mode).manage!.setStatus(id, status),
    [['scouts-manage'], ['scout-manage', mode, id], ['scout-runs', mode, id]],
  )
}

export function useSaveSchedule(mode: DataMode, id: string) {
  return useAdminMutation<{ data: ScheduleView }, ScheduleDraft>(
    (draft) => apiFor(mode).manage!.saveSchedule(id, draft),
    [['scouts-manage'], ['scout-manage', mode, id], ['scout-schedule-runs', mode, id], ['settings-summary', mode]],
  )
}

export function useSchedulePauseResume(mode: DataMode, id: string) {
  return useAdminMutation<{ data: ScheduleView }, { action: 'pause' | 'resume'; operator: string }>(
    ({ action, operator }) => (action === 'pause' ? apiFor(mode).manage!.pauseSchedule(id, operator) : apiFor(mode).manage!.resumeSchedule(id, operator)),
    [['scouts-manage'], ['scout-manage', mode, id], ['scout-schedule-runs', mode, id], ['settings-summary', mode]],
  )
}

/**
 * 立即运行（异步受理）：按意图携带 Idempotency-Key。
 * mutate(false) = 新意图（新 key）；mutate(true) = 同一意图的网络重送（复用上次的 key）。
 * 挂起期间按钮禁用，重复点击只发一次。
 */
export function useRunScoutNow(mode: DataMode, id: string) {
  const keyRef = useRef<string | null>(null)
  return useAdminMutation<{ data: AdminRunDetail }, boolean>(
    (reuseKey) => {
      if (!reuseKey || !keyRef.current) keyRef.current = newIdempotencyKey()
      return apiFor(mode).manage!.runNow(id, keyRef.current)
    },
    [['scouts-manage'], ['scout-manage', mode, id], ['scout-runs', mode, id]],
  )
}

/** 失败运行的重试：同样按意图携带 Idempotency-Key；换一行重试必然是新意图 */
export function useRetryRun(mode: DataMode, scoutId?: string) {
  const intent = useRef<{ runId: string; key: string } | null>(null)
  return useAdminMutation<{ data: AdminRunDetail }, { runId: string; reuseKey: boolean }>(
    ({ runId, reuseKey }) => {
      if (!reuseKey || intent.current?.runId !== runId) intent.current = { runId, key: newIdempotencyKey() }
      return apiFor(mode).manage!.retryRun(runId, intent.current.key)
    },
    // 重试可能落在采集或增量上：详情与两类历史一并失效，成功后历史立即回到服务状态，
    // 不用等轮询或手动刷新（2026-12-07 浏览器补验发现的缺口）
    scoutId
      ? [['scouts-manage'], ['admin-run', mode], ['scout-runs', mode], ['scout-manage', mode, scoutId], ['scout-schedule-runs', mode, scoutId]]
      : [['scouts-manage'], ['admin-run', mode], ['scout-runs', mode]],
  )
}

// ===== M5 管理商机详情与动作（/api/v1/admin/opportunities/*）=====

/** 管理商机详情：溯源字段、可执行动作与版本都来自这里；刷新直达时只凭 id 读取 */
export function useManageOpportunityDetail(mode: DataMode, id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['opportunity-manage', mode, id],
    queryFn: () => apiFor(mode).opportunityCenter!.detail(id!),
    enabled: !!id && enabled && apiFor(mode).opportunityCenter !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** Demo 文本：时间线里展开某条 Demo 时才读取 */
export function useDemoContent(mode: DataMode, opportunityId: string | undefined, eventId: string | null) {
  return useQuery({
    queryKey: ['opportunity-demo', mode, opportunityId, eventId],
    queryFn: () => apiFor(mode).opportunityCenter!.demo(opportunityId!, eventId!),
    enabled: !!opportunityId && !!eventId && apiFor(mode).opportunityCenter !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
  })
}

/**
 * 提交管理动作。成功后把响应里刷新过的详情写回缓存，并让列表、看板与计数回到服务状态。
 * 幂等键在请求体里，按意图分配：同一份载荷的重送复用上次的键（网络失败后是否已到达服务端未知，
 * 重放返回原记录）；载荷变了（包括冲突后换用新版本）就是新的意图，换新键。
 */
export function useOpportunityAction(mode: DataMode, id: string) {
  const client = useQueryClient()
  const intent = useRef<{ digest: string; key: string } | null>(null)
  return useAdminMutation<Envelope<ManageActionResult>, ManageActionDraft>(
    (draft) => {
      const digest = JSON.stringify(draft)
      if (intent.current?.digest !== digest) intent.current = { digest, key: newIdempotencyKey() }
      return apiFor(mode).opportunityCenter!.submitAction(id, { ...draft, idempotency_key: intent.current.key } as ManageActionBody)
    },
    [['opportunities', mode]],
    // 缓存里的形状与详情读取一致（data 是商机详情）：提交响应的 data 是 { action, opportunity }，要取其中的 opportunity
    (result) => client.setQueryData(['opportunity-manage', mode, id], { data: result.data.opportunity, meta: result.meta }),
  )
}

/** 详情页共用的启停 / 立即运行动作；受理结果与最近一次错误由调用方展示 */
export function useScoutActions(mode: DataMode, id: string) {
  const toggle = useSetScoutStatus(mode, id)
  const run = useRunScoutNow(mode, id)
  const [acceptedRunId, setAcceptedRunId] = useState<string | null>(null)
  const runNow = useCallback(
    (reuseKey = false) => run.mutate(reuseKey, { onSuccess: (result) => setAcceptedRunId(result.data.run_id) }),
    [run],
  )
  return {
    toggle,
    run,
    /** 立即运行已受理的 run_id；真实结果以运行历史为准 */
    acceptedRunId,
    clearAccepted: () => setAcceptedRunId(null),
    runNow,
  }
}

// ===== M6 资源中心（契约 v1 的客户端形状与载荷见 api/suppliers.ts，live 绑定在 live.ts）=====

/** 供应商列表；筛选与翻页期间保留上一批数据，但不跨数据模式 */
export function useSuppliers(mode: DataMode, query: SupplierQuery, enabled = true) {
  return useQuery({
    queryKey: ['suppliers', mode, query],
    queryFn: ({ signal }) => apiFor(mode).suppliers!.list(query, signal),
    enabled: enabled && apiFor(mode).suppliers !== undefined,
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 供应商详情：抽屉与编辑页按 id 读取，不依赖当前页；404 由页面按「缺失」展示 */
export function useSupplierDetail(mode: DataMode, id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['supplier-detail', mode, id],
    queryFn: () => apiFor(mode).suppliers!.detail(id!),
    enabled: !!id && enabled && apiFor(mode).suppliers !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export interface SupplierAccess {
  client: SupplierCenterApi | undefined
  /** 实例明确开放管理（capability.write_enabled）：可新建、编辑、登记与关联 */
  writable: boolean
  /** 示例数据构建的演示样例：只读 */
  samples: boolean
  /** 能否读取列表与详情 */
  readable: boolean
  /** 管理能力读取中 / 读取失败（只在管理实例出现） */
  settling: boolean
  failed: boolean
  error: unknown
  retry: () => void
  origin: 'replay' | 'workbench' | null
  /** 服务端给出的未开放管理原因（原因码与说明）；没有则为 null */
  reason: string | null
  /** 不可读取时的说明：按情形给出，任何情形下都不显示档案 */
  note: string
}

/**
 * 资源中心的读取范围。示例数据构建的演示模式带只读样例；真实模式须明确开放管理才读取管理库里的档案，
 * 管理禁用与冻结快照都只给说明、不发请求。能力读取失败时整页报错，不悄悄回退。
 */
export function useSupplierAccess(mode: DataMode): SupplierAccess {
  const capability = useAdminCapability(mode)
  const client = apiFor(mode).suppliers
  const admin = apiFor(mode).manage !== undefined
  const writable = client !== undefined && admin && capability.data?.write_enabled === true
  const samples = client !== undefined && !admin
  const settling = admin && capability.isPending
  const failed = admin && capability.isError
  const cap = capability.data
  const reason = admin && cap && !cap.write_enabled ? [cap.reason_code, cap.reason].filter(Boolean).join('：') || null : null
  let note: string
  if (client === undefined) {
    // 示例数据构建的真实模式一律未配置；live 传输下真实模式未绑定、演示模式没有样例
    note =
      TRANSPORT === 'mock'
        ? '当前为示例数据构建，未配置真实数据来源；本页不以示例数据代替。'
        : mode === 'demo'
          ? '演示数据未提供供应商样例：本页不读取、不显示供应商档案。'
          : SUPPLIER_UNWIRED_NOTE
  } else note = SUPPLIER_READONLY_NOTE
  return {
    client,
    writable,
    samples,
    readable: (samples || writable) && !settling && !failed,
    settling,
    failed,
    error: capability.error,
    retry: () => void capability.refetch(),
    origin: writable ? (cap?.replay_only ? 'replay' : 'workbench') : null,
    reason,
    note,
  }
}

/**
 * 按意图分配幂等键：同一份载荷的重送复用上次的键（网络失败后是否已到达服务端未知，重放返回原记录）；
 * 载荷变了（包括冲突后换用新版本）就是新的意图，换新键。
 */
function useIntentKey() {
  const intent = useRef<{ digest: string; key: string } | null>(null)
  return (payload: unknown): string => {
    const digest = JSON.stringify(payload)
    if (intent.current?.digest !== digest) intent.current = { digest, key: newIdempotencyKey() }
    return intent.current.key
  }
}

/** 页面提交的写入意图：草稿、读到的版本与操作人；幂等键由钩子按意图内容分配，页面不碰 */
type SupplierIntent = Omit<SupplierWrite, 'idempotency_key'>

/** 供应商的写操作：成功后把写入结果里的详情写回缓存（与详情读取同一形状），列表回到服务状态；挂起期间的重复点击只发一次 */
function useSupplierWrite<TVars extends SupplierIntent>(
  mode: DataMode,
  write: (vars: TVars & SupplierWrite) => Promise<SupplierEnvelope<AdminSupplierWriteResult>>,
) {
  const client = useQueryClient()
  const keyFor = useIntentKey()
  return useAdminMutation<SupplierEnvelope<AdminSupplierWriteResult>, TVars>(
    (vars) => write({ ...vars, idempotency_key: keyFor(vars) }),
    [['suppliers', mode]],
    (result) =>
      void client.setQueryData<SupplierEnvelope<AdminSupplierDetail>>(['supplier-detail', mode, result.data.supplier.supplier_id], {
        data: result.data.supplier,
        meta: result.meta,
      }),
  )
}

export function useCreateSupplier(mode: DataMode) {
  return useSupplierWrite<SupplierIntent & { draft: SupplierDraft }>(mode, ({ draft, operator, idempotency_key }) =>
    apiFor(mode).suppliers!.create(supplierBody(draft, { idempotency_key, operator })),
  )
}

/** 编辑档案：vars.version 是表单读到的档案版本，过期返回 409 version_conflict；换了版本就是新的意图，换新幂等键 */
export function useEditSupplier(mode: DataMode, id: string) {
  return useSupplierWrite<SupplierIntent & { draft: SupplierDraft; version: number }>(mode, ({ draft, version, operator, idempotency_key }) =>
    apiFor(mode).suppliers!.edit(id, supplierEditBody(draft, { idempotency_key, operator, expected_version: version })),
  )
}

export function useAppendContact(mode: DataMode, id: string) {
  return useSupplierWrite<SupplierIntent & { draft: ContactDraft; version: number }>(mode, ({ draft, version, operator, idempotency_key }) =>
    apiFor(mode).suppliers!.appendContact(id, contactBody(draft, { idempotency_key, operator, expected_version: version })),
  )
}

/** 关联已有报价：指向 M5 报价事件，带档案当前版本；能否关联由服务端校验 */
export function useLinkQuote(mode: DataMode, id: string) {
  return useSupplierWrite<SupplierIntent & { link: QuoteLink; version: number }>(mode, ({ link, version, operator, idempotency_key }) =>
    apiFor(mode).suppliers!.linkQuote(id, quoteLinkBody(link, { idempotency_key, operator, expected_version: version })),
  )
}

// ===== M7 项目管理（契约投影、载荷与校验见 api/projects.ts；live 绑定在 live.ts）=====

/** 项目列表；筛选与翻页期间保留上一批数据，但不跨数据模式 */
export function useProjects(mode: DataMode, query: ProjectQuery, enabled = true) {
  return useQuery({
    queryKey: ['projects', mode, query],
    queryFn: ({ signal }) => apiFor(mode).projects!.list(query, signal),
    enabled: enabled && apiFor(mode).projects !== undefined,
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 项目详情：门槛、可用动作与版本都来自这里；404 由页面按「缺失」展示 */
export function useProjectDetail(mode: DataMode, id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['project-detail', mode, id],
    queryFn: () => apiFor(mode).projects!.detail(id!),
    enabled: !!id && enabled && apiFor(mode).projects !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export interface ProjectAccess {
  client: ProjectCenterApi | undefined
  /** 实例明确开放管理（capability.write_enabled）：可提交动作 */
  writable: boolean
  /** 能否读取列表与详情 */
  readable: boolean
  /** 管理能力读取中 / 读取失败（只在带项目客户端的管理实例出现） */
  settling: boolean
  failed: boolean
  error: unknown
  retry: () => void
  origin: 'replay' | 'workbench' | null
  /** 服务端给出的未开放管理原因（原因码与说明）；没有则为 null */
  reason: string | null
  /** 不可读取时的说明：按情形给出，任何情形下都不显示项目 */
  note: string | null
}

/**
 * 项目管理的读取范围。真实模式须带项目客户端、且实例明确开放管理（capability.write_enabled）才读取：
 * 未开放管理的实例服务端对项目读写一律 503，所以与 M6 一致——只给说明与服务端原因、不发请求，没有动作区；
 * 能力读取失败时整页报错，不悄悄回退。未接入（没有项目客户端）与演示数据同样只给说明。
 */
export function useProjectAccess(mode: DataMode): ProjectAccess {
  const capability = useAdminCapability(mode)
  const client = apiFor(mode).projects
  const admin = apiFor(mode).manage !== undefined
  const writable = client !== undefined && admin && capability.data?.write_enabled === true
  const settling = client !== undefined && admin && capability.isPending
  const failed = client !== undefined && admin && capability.isError
  const cap = capability.data
  const reason = admin && cap && !cap.write_enabled ? [cap.reason_code, cap.reason].filter(Boolean).join('：') || null : null
  let note: string | null
  if (client === undefined) {
    if (TRANSPORT === 'mock') note = '当前为示例数据构建，未提供项目数据来源；本页不以示例数据代替。'
    else note = mode === 'demo' ? PROJECT_NO_SAMPLE_NOTE : PROJECT_UNWIRED_NOTE
  } else note = PROJECT_READONLY_NOTE
  return {
    client,
    writable,
    readable: writable && !settling && !failed,
    settling,
    failed,
    error: capability.error,
    retry: () => void capability.refetch(),
    origin: writable ? (cap?.replay_only ? 'replay' : 'workbench') : null,
    reason,
    note,
  }
}

/**
 * 提交项目动作。成功后把响应里的项目写回详情缓存，列表回到服务状态。
 * 幂等键按意图分配：同一份载荷的重送复用上次的键；载荷变了（包括冲突后换用新版本）就是新的意图，换新键。
 * alsoInvalidate：动作同时影响到的其他读取（启动实施后商机详情的 handover 块），一并回到服务状态。
 */
export function useProjectAction(mode: DataMode, id: string, alsoInvalidate: readonly unknown[][] = []) {
  const client = useQueryClient()
  const keyFor = useIntentKey()
  return useAdminMutation<ProjectEnvelope<ProjectWriteResult>, ProjectActionIntent>(
    (intent) => apiFor(mode).projects!.act(id, { ...intent, idempotency_key: keyFor(intent) }),
    [['projects', mode], ...alsoInvalidate],
    (result) => client.setQueryData(['project-detail', mode, id], { data: result.data.project, meta: result.meta }),
  )
}

// ===== M8 工作台数据分析（独立于 M3 冻结报告 useMetrics，不跨库拼接）=====

export type AnalyticsAccessKind = 'ready' | 'settling' | 'failed' | 'demo' | 'unconfigured' | 'unwired' | 'readonly'

export interface AnalyticsAccess {
  kind: AnalyticsAccessKind
  client: AnalyticsCenterApi | undefined
  readable: boolean
  settling: boolean
  failed: boolean
  error: unknown
  retry: () => void
  origin: 'replay' | 'workbench' | null
  reason: string | null
  note: string | null
}

/**
 * 工作台分析的独立访问边界：演示模式不读取、示例构建的真实模式报未配置、管理未开放实例保持只读说明（不发请求）。
 * 能力读取失败时只影响工作台分析区块，不阻塞也不回退冻结报告。
 */
export function useAnalyticsAccess(mode: DataMode): AnalyticsAccess {
  const capability = useAdminCapability(mode)
  const client = apiFor(mode).analytics
  const admin = apiFor(mode).manage !== undefined
  const settling = client !== undefined && admin && capability.isPending
  const failed = client !== undefined && admin && capability.isError
  const enabled = client !== undefined && admin && capability.data?.write_enabled === true
  const cap = capability.data
  const reason = admin && cap && !cap.write_enabled ? [cap.reason_code, cap.reason].filter(Boolean).join('：') || null : null

  let kind: AnalyticsAccessKind
  let note: string | null = null
  if (mode === 'demo') {
    kind = 'demo'
    note = ANALYTICS_DEMO_WORKBENCH_NOTE
  } else if (client === undefined) {
    kind = TRANSPORT === 'mock' ? 'unconfigured' : 'unwired'
    note = TRANSPORT === 'mock' ? ANALYTICS_MOCK_REAL_WORKBENCH_NOTE : ANALYTICS_UNWIRED_WORKBENCH_NOTE
  } else if (settling) {
    kind = 'settling'
  } else if (failed) {
    kind = 'failed'
  } else if (!enabled) {
    kind = 'readonly'
    note = ANALYTICS_READONLY_WORKBENCH_NOTE
  } else {
    kind = 'ready'
  }

  return {
    kind,
    client,
    readable: enabled && !settling && !failed,
    settling,
    failed,
    error: capability.error,
    retry: () => void capability.refetch(),
    origin: enabled ? (cap?.replay_only ? 'replay' : 'workbench') : null,
    reason,
    note,
  }
}

/** 工作台只读分析查询（Scout 效能 + 项目收益）；查询键独立于 metrics，失败与重试互不影响 */
export function useWorkbenchAnalytics(mode: DataMode, query: WorkbenchAnalyticsQuery, enabled: boolean) {
  return useQuery({
    queryKey: ['workbench-analytics', mode, query],
    queryFn: ({ signal }) => apiFor(mode).analytics!.getWorkbench(query, signal),
    enabled: enabled && apiFor(mode).analytics !== undefined,
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

// ===== M9 系统设置（数据源、平台授权、探测调度、系统健康；与演示模式、未配置、只读与可写严格区分）=====

export type SettingsAccessKind = 'writable' | 'readonly' | 'settling' | 'failed' | 'demo' | 'unconfigured' | 'unwired'

export interface SettingsAccess {
  kind: SettingsAccessKind
  client: SettingsApi | undefined
  /** 能否读取设置摘要、来源列表与来源详情（只读与可写均可尝试读取；演示/未配置/未接入不发请求） */
  readable: boolean
  /** 能否新建/编辑来源及操作调度（必须显式开放管理 write_enabled=true） */
  writable: boolean
  settling: boolean
  failed: boolean
  error: unknown
  retry: () => void
  origin: 'replay' | 'workbench' | null
  capability: Capability | undefined
  reason: string | null
  note: string | null
}

/**
 * 系统设置的访问边界：
 * - 演示模式（mode=demo）：不发任何管理请求，仅给清晰边界说明；
 * - 未配置（mock 构建的 real 模式）：不以演示替代；
 * - 未接入（live 构建但 M9-A 尚未绑定 settings 客户端）：显示等待契约接线；
 * - 只读（capability.write_enabled=false）：可读只读设置摘要与来源，全部写入入口禁用；
 * - 可写（capability.write_enabled=true）：开放来源新建/编辑与 M4 调度操作。
 */
export function useSettingsAccess(mode: DataMode): SettingsAccess {
  const capability = useAdminCapability(mode)
  const client = apiFor(mode).settings
  const admin = apiFor(mode).manage !== undefined
  const settling = mode === 'real' && client !== undefined && admin && capability.isPending
  const failed = mode === 'real' && client !== undefined && admin && capability.isError
  const cap = capability.data
  const writable = mode === 'real' && client !== undefined && admin && cap?.write_enabled === true
  const reason = admin && cap && !cap.write_enabled ? [cap.reason_code, cap.reason].filter(Boolean).join('：') || null : null

  let kind: SettingsAccessKind
  let note: string | null = null
  if (mode === 'demo') {
    kind = 'demo'
    note = SETTINGS_DEMO_NOTE
  } else if (client === undefined) {
    kind = TRANSPORT === 'mock' ? 'unconfigured' : 'unwired'
    note = TRANSPORT === 'mock' ? SETTINGS_UNCONFIGURED_NOTE : SETTINGS_UNWIRED_NOTE
  } else if (settling) {
    kind = 'settling'
  } else if (failed) {
    kind = 'failed'
  } else if (!writable) {
    kind = 'readonly'
    note = SETTINGS_READONLY_NOTE
  } else {
    kind = 'writable'
  }

  const readableWorkbench = (kind === 'writable' || (kind === 'readonly' && cap?.reason_code !== 'admin_not_configured')) && !settling && !failed

  return {
    kind,
    client,
    readable: readableWorkbench,
    writable,
    settling,
    failed,
    error: capability.error,
    retry: () => void capability.refetch(),
    origin: cap && cap.replay_only !== null ? (cap.replay_only ? 'replay' : 'workbench') : null,
    capability: cap,
    reason,
    note,
  }
}

export function useSettingsSummary(mode: DataMode, enabled: boolean) {
  return useQuery({
    queryKey: ['settings-summary', mode],
    queryFn: ({ signal }) => apiFor(mode).settings!.summary(signal),
    enabled: enabled && apiFor(mode).settings !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useSettingsSources(mode: DataMode, query: SettingsSourceQuery, enabled: boolean) {
  return useQuery({
    queryKey: ['settings-sources', mode, query],
    queryFn: ({ signal }) => apiFor(mode).settings!.listSources(query, signal),
    enabled: enabled && apiFor(mode).settings !== undefined,
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useSettingsSourceDetail(mode: DataMode, sourceId: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['settings-source-detail', mode, sourceId],
    queryFn: ({ signal }) => apiFor(mode).settings!.sourceDetail(sourceId!, signal),
    enabled: !!sourceId && enabled && apiFor(mode).settings !== undefined,
    retry: (count, error) => !(error instanceof ApiError && error.status === 404) && count < 1,
    refetchOnWindowFocus: false,
  })
}

/** 创建数据源：按意图分配请求体 idempotency_key，网络失败后同内容重送复用同一键，防重复创建 */
export function useCreateSettingsSource(mode: DataMode) {
  const client = useQueryClient()
  const keyFor = useIntentKey()
  return useAdminMutation<
    SettingsEnvelope<AdminSourceWriteResult>,
    { draft: SourceDraft; connectors?: readonly ConnectorCatalogItem[] }
  >(
    ({ draft, connectors }) => {
      const key = keyFor({ kind: 'create-source', draft })
      return apiFor(mode).settings!.createSource(buildSourceCreateBody(draft, key, connectors))
    },
    [['settings-summary', mode], ['settings-sources', mode]],
    (result) => {
      client.setQueryData<SettingsEnvelope<AdminSourceDetail>>(['settings-source-detail', mode, result.data.source.source_id], {
        data: result.data.source,
        meta: result.meta,
      })
    },
  )
}

/** 编辑数据源：携带 expected_version 并发保护与按意图分配的请求体 idempotency_key；换版本或改内容后换新键 */
export function useEditSettingsSource(mode: DataMode, sourceId: string) {
  const client = useQueryClient()
  const keyFor = useIntentKey()
  return useAdminMutation<SettingsEnvelope<AdminSourceWriteResult>, { draft: SourceDraft; initial: AdminSourceDetail }>(
    ({ draft, initial }) => {
      const key = keyFor({ kind: 'edit-source', sourceId, expected_version: initial.version, draft })
      return apiFor(mode).settings!.editSource(sourceId, buildSourceEditBody(draft, initial, key))
    },
    [['settings-summary', mode], ['settings-sources', mode]],
    (result) => {
      client.setQueryData<SettingsEnvelope<AdminSourceDetail>>(['settings-source-detail', mode, sourceId], {
        data: result.data.source,
        meta: result.meta,
      })
    },
  )
}

// ===== I4 采购线与内部核查记录（/api/v1/admin/demand-leads/* 与两条线共用的 notes）=====

/** 采购线列表：需求线索（demand_* 表）的只读投影；仅在开放管理的真实模式读取 */
export function useDemandLeads(mode: DataMode, enabled: boolean) {
  return useQuery({
    queryKey: ['demand-leads', mode],
    queryFn: () => apiFor(mode).demandLeads!.list(),
    enabled: enabled && apiFor(mode).demandLeads !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 采购线详情：来源、当前判断、依据、当前核查问题与核查记录。enabled 由调用方按模式与管理能力给出 */
export function useDemandLeadDetail(mode: DataMode, id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['demand-lead', mode, id],
    queryFn: () => apiFor(mode).demandLeads!.detail(id!),
    enabled: !!id && enabled && apiFor(mode).demandLeads !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/**
 * 保存内部核查记录（两条线共用一个存储）。成功后把响应里刷新过的详情写回缓存，并让采购线列表回到服务状态。
 * 幂等键按意图分配，与 useOpportunityAction 同一规则：同一份载荷的重送复用上次的键，载荷变了换新键。
 */
export function useSaveVerificationNote(mode: DataMode, kind: 'demand' | 'opportunity', id: string) {
  const client = useQueryClient()
  const intent = useRef<{ digest: string; key: string } | null>(null)
  const detailKey = kind === 'demand' ? ['demand-lead', mode, id] : ['opportunity-manage', mode, id]
  return useAdminMutation<Envelope<DemandNoteSaveResult | OpportunityNoteSaveResult>, NoteDraft>(
    (draft) => {
      const digest = JSON.stringify(draft)
      if (intent.current?.digest !== digest) intent.current = { digest, key: newIdempotencyKey() }
      const body = { ...draft, idempotency_key: intent.current.key }
      return kind === 'demand'
        ? apiFor(mode).demandLeads!.saveNote(id, body)
        : apiFor(mode).opportunityNotes!.saveNote(id, body)
    },
    [detailKey, ['demand-leads', mode]],
    (result) => {
      const refreshed = 'lead' in result.data ? result.data.lead : result.data.opportunity
      client.setQueryData(detailKey, { data: refreshed, meta: result.meta })
    },
  )
}
