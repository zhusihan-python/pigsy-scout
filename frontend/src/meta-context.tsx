import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import type { Meta } from '@/api'

/** 管理信封的 mode 是 admin；页头只显示 mode 与 as_of，放宽为字符串 */
export type ReportMeta = Pick<Meta, 'as_of'> & { mode: string }

export interface MetaState {
  meta: ReportMeta | null
  /** 页面最近一次读取失败，页头不再显示「读取中」 */
  failed: boolean
  /** 数据来源类别（运营数据或模拟数据），由页面随 meta 报上来 */
  origin: string | null
  /** 页面当前不读取数据（如所需能力缺失），页头不写成「读取中」 */
  idle: boolean
}

// 页面把最近一次响应的 meta 报给页头，用于常显数据来源标识
const SetterContext = createContext<(state: MetaState) => void>(() => {})
const MetaContext = createContext<MetaState>({ meta: null, failed: false, origin: null, idle: false })

export function MetaProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<MetaState>({ meta: null, failed: false, origin: null, idle: false })
  return (
    <MetaContext.Provider value={state}>
      <SetterContext.Provider value={setState}>{children}</SetterContext.Provider>
    </MetaContext.Provider>
  )
}

export function useReportMeta(meta: ReportMeta | undefined, failed = false, origin: string | null = null, idle = false) {
  const set = useContext(SetterContext)
  useEffect(() => {
    set({ meta: meta ?? null, failed, origin, idle })
  }, [meta, failed, origin, idle, set])
}

export function useMeta(): MetaState {
  return useContext(MetaContext)
}
