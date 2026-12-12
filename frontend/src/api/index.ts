// 默认走同源 /api/v1；只有显式设置 VITE_DATA_MODE=mock 才用浏览器内样例。
// 数据模式由地址 ?mode=real 选择：演示为 mode=demo，真实为 mode=real，两者互不回退。
// live 传输下服务失败只显示错误，不回退到样例；mock 传输的真实模式一律报未配置。
import type { Api, DataMode } from './contract'
import { liveApi } from './live'
import { mockApi } from './mock'
import { unconfiguredApi } from './unconfigured'

/** 传输方式：mock 为浏览器内样例，live 为同源 HTTP */
export const TRANSPORT: Api['mode'] = import.meta.env.VITE_DATA_MODE === 'mock' ? 'mock' : 'live'

const LIVE: Record<DataMode, Api> = { demo: liveApi(false), real: liveApi(true) }
const MOCK: Record<DataMode, Api> = { demo: mockApi, real: unconfiguredApi }

export const apiFor = (dataMode: DataMode): Api => (TRANSPORT === 'live' ? LIVE : MOCK)[dataMode]

/** 演示模式的客户端；页面按数据模式用 apiFor 取客户端 */
export const api: Api = apiFor('demo')

export * from './contract'
export * from './manage'
export * from './opportunity-center'
export * from './demand-leads'
export * from './business-material'
export * from './suppliers'
export * from './projects'
export * from './analytics'
export * from './settings'
export * from './workbench-overview'
