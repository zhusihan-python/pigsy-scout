import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, type OpportunityQuery } from '@/api'

export function useOverview() {
  return useQuery({
    queryKey: ['overview'],
    queryFn: ({ signal }) => api.getOverview(signal),
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useHealth() {
  return useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => api.getHealth!(signal),
    enabled: api.getHealth !== undefined,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

export function useOpportunities(query: OpportunityQuery) {
  return useQuery({
    queryKey: ['opportunities', query],
    queryFn: ({ signal }) => api.getOpportunities(query, signal),
    placeholderData: keepPreviousData,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}

/** 仅 mock 模式提供的扩展详情 */
export function useOpportunityDetail(id: string | undefined) {
  return useQuery({
    queryKey: ['opportunity-detail', id],
    queryFn: () => api.getOpportunityDetail!(id!),
    enabled: !!id && api.getOpportunityDetail !== undefined,
  })
}

/** 旧工作台地址：live 取自 /api/v1/health，mock 为约定值；health 失败时不回退 */
export function useLegacyUrl(): { url: string | null; error: boolean } {
  const health = useHealth()
  if (api.mode === 'mock') return { url: 'http://127.0.0.1:8800', error: false }
  return { url: health.data?.legacy_url ?? null, error: health.isError }
}
