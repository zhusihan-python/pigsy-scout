import { useCallback } from 'react'
import { useSearchParams } from 'react-router'
import { SCOUT_PARAM } from '@/api/opportunity-center'
import { ANALYTICS_REAL_ONLY_PARAMS } from '@/api/analytics'
import { SETTINGS_REAL_ONLY_PARAMS } from '@/api/settings'
import type { DataMode } from '@/api/contract'

/** 地址带 mode=real 为真实数据，其余（缺省或无法识别的值）均为演示数据 */
export function readDataMode(params: URLSearchParams): DataMode {
  return params.get('mode') === 'real' ? 'real' : 'demo'
}

/** 给页内链接带上当前模式；演示是缺省值，不写入地址 */
export function withMode(mode: DataMode, search = ''): string {
  if (mode !== 'real') return search
  const next = new URLSearchParams(search)
  next.set('mode', 'real')
  return next.toString()
}

export function useDataMode(): DataMode {
  const [params] = useSearchParams()
  return readDataMode(params)
}

/** 切换模式：模式写回地址，并清掉已打开的详情 */
export function useSwitchDataMode() {
  const [, setParams] = useSearchParams()
  return useCallback(
    (mode: DataMode) =>
      setParams(
        (prev) => {
          if (mode === 'real') prev.set('mode', 'real')
          else prev.delete('mode')
          prev.delete('selected')
          // 批次、探测范围与分析维度是真实模式的筛选：切到演示时清掉，不让它们进入演示的地址与请求
          if (mode !== 'real') {
            prev.delete('batch_id')
            prev.delete(SCOUT_PARAM)
            for (const key of ANALYTICS_REAL_ONLY_PARAMS) prev.delete(key)
            for (const key of SETTINGS_REAL_ONLY_PARAMS) prev.delete(key)
          }
          return prev
        },
        { preventScrollReset: true },
      ),
    [setParams],
  )
}
