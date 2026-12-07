import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, TRANSPORT, apiFor, type DataMode, type OpportunityQuery } from '@/api'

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

export function useScouts(mode: DataMode) {
  return useQuery({
    queryKey: ['scouts', mode],
    queryFn: ({ signal }) => apiFor(mode).getScouts!(signal),
    enabled: apiFor(mode).getScouts !== undefined,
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
