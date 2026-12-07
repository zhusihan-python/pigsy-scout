import { useCallback, useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ApiError,
  TRANSPORT,
  apiFor,
  createBody,
  editBody,
  newIdempotencyKey,
  runsRefetchInterval,
  type DataMode,
  type OpportunityQuery,
  type AdminRunDetail,
  type AdminScoutDetail,
  type Envelope,
  type RunsData,
  type ScheduleDraft,
  type ScheduleRunsData,
  type ScheduleView,
  type ScoutDraft,
} from '@/api'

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

export function useOpportunities(mode: DataMode, query: OpportunityQuery) {
  return useQuery({
    queryKey: ['opportunities', mode, query],
    queryFn: ({ signal }) => apiFor(mode).getOpportunities(query, signal),
    placeholderData: (previous, previousQuery) => sameMode(mode, previous, previousQuery),
    retry: 1,
    refetchOnWindowFocus: false,
  })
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

export function useMetrics(mode: DataMode) {
  return useQuery({
    queryKey: ['metrics', mode],
    queryFn: ({ signal }) => apiFor(mode).getMetrics!(signal),
    enabled: apiFor(mode).getMetrics !== undefined,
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

export function useAdminMutation<TData, TVars>(mutationFn: (vars: TVars) => Promise<TData>, invalidate: readonly unknown[]) {
  const client = useQueryClient()
  // 双击保护：同一变更挂起期间的再次 mutate 直接忽略。浏览器里同任务的双击可能在 React
  // 把按钮置为禁用之前触发两次 mutate，仅靠 disabled 不够；结束（成功或失败）才复位。
  const inFlight = useRef(false)
  const mutation = useMutation({
    mutationFn,
    onSuccess: () => {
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
    [['scouts-manage'], ['scout-manage', mode, id], ['scout-schedule-runs', mode, id]],
  )
}

export function useSchedulePauseResume(mode: DataMode, id: string) {
  return useAdminMutation<{ data: ScheduleView }, { action: 'pause' | 'resume'; operator: string }>(
    ({ action, operator }) => (action === 'pause' ? apiFor(mode).manage!.pauseSchedule(id, operator) : apiFor(mode).manage!.resumeSchedule(id, operator)),
    [['scouts-manage'], ['scout-manage', mode, id], ['scout-schedule-runs', mode, id]],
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
