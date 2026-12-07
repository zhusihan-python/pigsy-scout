import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import type { Meta } from '@/api'

// 页面把最近一次响应的 meta 报给页头，用于常显数据来源标识
const SetterContext = createContext<(meta: Meta) => void>(() => {})
const MetaContext = createContext<Meta | null>(null)

export function MetaProvider({ children }: { children: ReactNode }) {
  const [meta, setMeta] = useState<Meta | null>(null)
  return (
    <MetaContext.Provider value={meta}>
      <SetterContext.Provider value={setMeta}>{children}</SetterContext.Provider>
    </MetaContext.Provider>
  )
}

export function useReportMeta(meta: Meta | undefined) {
  const set = useContext(SetterContext)
  useEffect(() => {
    if (meta) set(meta)
  }, [meta, set])
}

export function useMeta(): Meta | null {
  return useContext(MetaContext)
}
