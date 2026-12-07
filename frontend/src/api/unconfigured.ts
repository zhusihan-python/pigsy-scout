// 示例数据构建（VITE_DATA_MODE=mock）没有真实来源：真实模式一律报未配置，不拿样例顶替。
// 这里不提供 manage 客户端：M4 管理分支只由真实模式下的服务开放；
// 管理交互测试在该页面上自行注入合成桩（见 manage.test.tsx）。
import { ApiError, type Api } from './contract'

function unconfigured(): Promise<never> {
  return Promise.reject(new ApiError('real_unconfigured', '当前为示例数据构建，未配置真实数据来源；本页不以示例数据代替。'))
}

export const unconfiguredApi: Api = {
  mode: 'mock',
  dataMode: 'real',
  real: true,
  getOverview: unconfigured,
  getOpportunities: unconfigured,
  getScouts: unconfigured,
  getMetrics: unconfigured,
  getOpportunityDetail: unconfigured,
}
