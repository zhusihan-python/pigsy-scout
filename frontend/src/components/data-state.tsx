import type { QueryObserverResult } from '@tanstack/react-query'
import { CircleX, RefreshCw, Triangle } from 'lucide-react'
import { ApiError } from '@/api'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

/** 读取失败的统一展示：原因、错误码、request_id 与重试 */
export function ErrorCard({ error, onRetry, title = '加载失败' }: { error: unknown; onRetry?: () => void; title?: string }) {
  const api = error instanceof ApiError ? error : null
  return (
    <Alert variant="destructive" role="alert">
      <Triangle />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>
        <div>{api ? api.message : error instanceof Error ? error.message : '发生未知错误'}</div>
        {api && (
          <div className="mt-1 font-mono text-xs text-muted-foreground">
            code={api.code}
            {api.status ? ` · HTTP ${api.status}` : ''}
            {api.requestId ? ` · request_id=${api.requestId}` : ''}
          </div>
        )}
        {api && api.code === 'contract_mismatch' && <div className="mt-1">服务响应与 api/openapi.json 不一致，已停止展示，未用样例替代。</div>}
        {onRetry && (
          <Button variant="outline" size="sm" className="mt-3" onClick={onRetry}>
            <RefreshCw /> 重试
          </Button>
        )}
      </AlertDescription>
    </Alert>
  )
}

export function EmptyCard({ title, children, action }: { title: string; children?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-border px-4 py-8 text-center">
      <CircleX className="size-5 text-ink-3" aria-hidden />
      <p className="text-sm font-medium">{title}</p>
      {children && <p className="max-w-md text-xs text-ink-2">{children}</p>}
      {action}
    </div>
  )
}

/** 加载 / 错误 / 就绪三态；翻页与筛选期间保留上一批数据并标出正在更新 */
export function QueryState<T>({
  query,
  label,
  skeleton,
  children,
}: {
  query: QueryObserverResult<T, Error>
  label: string
  skeleton: React.ReactNode
  children: (data: T) => React.ReactNode
}) {
  if (query.isError) return <ErrorCard error={query.error} onRetry={() => void query.refetch()} title={`${label}加载失败`} />
  if (query.data === undefined) return <div aria-busy="true" aria-live="polite"><span className="sr-only">正在加载{label}</span>{skeleton}</div>
  return (
    <div aria-busy={query.isFetching} className={query.isFetching ? 'opacity-70 transition-opacity' : 'transition-opacity'}>
      {children(query.data)}
    </div>
  )
}
