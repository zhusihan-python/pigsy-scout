// 真实 HTTP 客户端：同源 /api/v1，任何失败都抛 ApiError，由界面显示错误与重试。
import { ApiError, CHECKS, decode, type Api } from './contract'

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

async function get<T>(path: string, params: Record<string, Param>, check: keyof typeof CHECKS, signal?: AbortSignal): Promise<T> {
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
  return decode<T>(json, CHECKS[check], path)
}

export const liveApi: Api = {
  mode: 'live',
  getHealth: (signal) => get('/health', {}, 'health', signal),
  getOverview: (signal) => get('/overview', { mode: 'demo' }, 'overview', signal),
  getOpportunities: (query, signal) =>
    get('/opportunities', { mode: 'demo', ...query, q: query.q?.trim() }, 'page', signal),
}
