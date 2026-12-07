// 默认走同源 /api/v1（mode=demo）；只有显式设置 VITE_DATA_MODE=mock 才用内置样例。
// live 模式下服务失败只显示错误，不回退到样例。
import type { Api } from './contract'
import { liveApi } from './live'
import { mockApi } from './mock'

const mode: Api['mode'] = import.meta.env.VITE_DATA_MODE === 'mock' ? 'mock' : 'live'

export const api: Api = mode === 'live' ? liveApi : mockApi
export * from './contract'
