// 真实 HTTP 客户端：同源 /api/v1，任何失败都抛 ApiError，由界面显示错误与重试。
import { ApiError, CHECKS, decode, type Api, type RealOpportunityDetail } from './contract'
import { toMetrics, toScouts } from './real-view'
import type { components } from './schema.d.ts'

type Wire<T extends keyof components['schemas']> = components['schemas'][T]

const PREFIX = '/api/v1'
type Param = string | number | boolean | undefined

async function readError(res: Response): Promise<ApiError> {
  let code = `http_${res.status}`
  let message = `服务返回 HTTP ${res.status}`
  let requestId = ''
  try {
    const body: unknown = await res.json()
    if (typeof body === 'object' && body !== null && 'error' in body) {
      const error = (body as { error: Record<string, unknown> }).error
      if (typeof error?.code === 'string') code = error.code
      if (typeof error?.message === 'string') message = error.message
      if (typeof error?.request_id === 'string') requestId = error.request_id
    }
  } catch {
    // 错误体不是 JSON 时保留 HTTP 状态说明
  }
  return new ApiError(code, message, res.status, requestId)
}

async function get<T>(dataMode: 'demo' | 'real', path: string, params: Record<string, Param>, check: keyof typeof CHECKS, signal?: AbortSignal): Promise<T> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') query.set(key, String(value))
  }
  let res: Response
  try {
    res = await fetch(`${PREFIX}${path}?${query}`, { signal, headers: { accept: 'application/json' } })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError('network', '无法连接服务，请确认本机 API 已启动')
  }
  if (!res.ok) throw await readError(res)
  let json: unknown
  try {
    json = await res.json()
  } catch {
    throw new ApiError('contract_mismatch', '响应不是合法 JSON', res.status)
  }
  const result = decode<T>(json, CHECKS[check], path)
  // 服务回显的 mode 必须与请求一致，演示数据不能出现在真实模式下
  const echoed = (json as { meta?: { mode?: unknown } } | null)?.meta?.mode
  if (echoed !== undefined && echoed !== dataMode)
    throw new ApiError('contract_mismatch', `响应不符合契约：meta.mode=${String(echoed)}，与请求的 mode=${dataMode} 不一致`, res.status)
  return result
}

/** 每种数据模式一个客户端；请求始终显式带 mode。真实模式多出探测、指标与按 ID 查详情 */
export function liveApi(real: boolean): Api {
  const dataMode = real ? 'real' : 'demo'
  return {
    mode: 'live',
    dataMode,
    real,
    getHealth: (signal) => get(dataMode, '/health', {}, 'health', signal),
    getOverview: (signal) => get(dataMode, '/overview', { mode: dataMode }, real ? 'realOverview' : 'overview', signal),
    getOpportunities: (query, signal) =>
      get(dataMode, '/opportunities', { mode: dataMode, ...query, q: query.q?.trim() }, real ? 'realPage' : 'page', signal),
    ...(real
      ? {
          getOpportunityDetail: async (id: string) =>
            (await get<{ data: RealOpportunityDetail }>(dataMode, `/opportunities/${encodeURIComponent(id)}`, { mode: dataMode }, 'realDetail')).data,
          getScouts: async (signal) => {
            const res = await get<Wire<'Scouts'>>(dataMode, '/scouts', { mode: dataMode }, 'scouts', signal)
            return { data: toScouts(res.data), meta: res.meta }
          },
          getMetrics: async (signal) => {
            const res = await get<Wire<'Metrics'>>(dataMode, '/metrics', { mode: dataMode }, 'metrics', signal)
            return { data: toMetrics(res.data), meta: res.meta }
          },
        }
      : {}),
  }
}
