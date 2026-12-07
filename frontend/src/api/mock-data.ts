// 示例数据：全部为模拟，改编自 prototype/ui2 的样例，不代表任何真实数据源或真实买家。
// 入池时间用「北京时间 · 几天前 · 时:分」描述，由 mock.ts 换算成 UTC ISO，
// 这样换一天打开时「今日新增」仍然成立。
import type { OpportunityDetail, PathType, Status } from './contract'

export interface MockRow {
  id: string
  title: string
  path_type: PathType
  status: Status
  /** 北京时间：[几天前, 时, 分] */
  at: [number, number, number]
  summary: string
  buyer: string
  market: string
  source: string
  /** 仅供应商报价，未获买家确认 */
  quoted?: boolean
  evidence?: OpportunityDetail['evidence']
  timeline?: OpportunityDetail['timeline']
}

const A = 'procurement' as const
const B = 'creator' as const

const ROWS: MockRow[] = [
  { id: 'L-2601', title: '折叠锯 500 把', path_type: A, status: 'verified', at: [5, 16, 10], buyer: 'Hartmann Garten GmbH', market: '德国', source: '采购询价订阅（授权）', quoted: true, summary: 'RFQ：折叠锯 500 把，汉堡港交货。买家已确认规格并要求寄样。' },
  { id: 'L-2602', title: '钛合金营钉 1,200 支', path_type: A, status: 'passed', at: [3, 10, 20], buyer: 'Trailhead Outfitters', market: '美国', source: '采购询价订阅（授权）', summary: 'RFQ：钛合金营钉 1,200 支，含包装要求。已发起询价，等待到手价与交期。' },
  { id: 'L-2603', title: '伸缩牵引绳 300 条', path_type: A, status: 'pending', at: [0, 0, 20], buyer: 'Maple Pet Supply', market: '加拿大', source: '论坛公开帖', summary: '论坛求购 300 条伸缩牵引绳。目的地与转售用途不明，待补证。' },
  { id: 'L-2604', title: '斜孔定位夹具定制', path_type: B, status: 'verified', at: [9, 12, 3], buyer: '木工博主 · Mika 手作工坊', market: '美国', source: 'YouTube 评论取证（授权）', quoted: true, summary: '粉丝多次表达购买意愿，博主已确认规格并给出采购价意向，进入询价。' },
  { id: 'L-2605', title: '磨边器套装', path_type: B, status: 'pending', at: [0, 1, 10], buyer: '皮具博主 · Lua Leather', market: '英国', source: 'YouTube 评论取证（授权）', summary: '评论求成品链接。受众地区不明，待补证后重算。' },
  { id: 'L-2606', title: '锂电电池包 200 组', path_type: A, status: 'rejected', at: [2, 23, 2], buyer: 'Aussie Hardware Chain', market: '澳大利亚', source: '采购询价订阅（授权）', summary: 'RFQ：锂电电池包 200 组。含锂电池品类为禁止项，已阻断后续商业动作。' },
  { id: 'L-2607', title: '硅胶铲 2,000 把', path_type: A, status: 'passed', at: [12, 14, 0], buyer: 'UK Kitchenware Co.', market: '英国', source: '采购询价订阅（授权）', quoted: true, summary: 'RFQ：硅胶铲 2,000 把。供应商已实报，尚未取得买家确认。' },
  { id: 'L-2608', title: '桌面焊接工作台', path_type: B, status: 'passed', at: [5, 20, 5], buyer: '电子博主 · Kai Lab', market: '加拿大', source: 'YouTube 评论取证（授权）', summary: '评论区多人询问成品，博主考虑做一批。待生成展示方案。' },
  { id: 'L-2609', title: '户外地钉收纳袋 800 个', path_type: A, status: 'pending', at: [6, 8, 40], buyer: 'Nordic Tool AB', market: '瑞典', source: '采购询价订阅（授权）', summary: '询价命中关键词，数量与交期缺失，待核实。' },
  { id: 'L-2610', title: '露营灯挂钩 600 只', path_type: A, status: 'pending', at: [8, 18, 5], buyer: 'Bau Markt', market: '德国', source: '论坛公开帖', summary: '求购帖命中数量，来源授权记录缺失，待核实。' },
  { id: 'L-2611', title: '花园剪 350 把', path_type: A, status: 'passed', at: [4, 9, 15], buyer: 'Hartmann Garten GmbH', market: '德国', source: '采购询价订阅（授权）', quoted: true, summary: 'RFQ：花园剪 350 把。供应商实报已记录，等待买家回复。' },
  { id: 'L-2612', title: '宠物梳 1,500 把', path_type: A, status: 'passed', at: [2, 11, 30], buyer: 'Maple Pet Supply', market: '加拿大', source: '采购询价订阅（授权）', summary: 'RFQ：宠物梳 1,500 把。已发起询价，核对手柄材质。' },
  { id: 'L-2613', title: '开瓶器钥匙扣 3,000 个', path_type: A, status: 'passed', at: [7, 15, 45], buyer: 'Trailhead Outfitters', market: '美国', source: '采购询价订阅（授权）', summary: 'RFQ：开瓶器钥匙扣 3,000 个，需定制 Logo。已发起询价。' },
  { id: 'L-2614', title: '露营桌腿支架 240 套', path_type: A, status: 'pending', at: [11, 10, 10], buyer: 'Camp North', market: '加拿大', source: '论坛公开帖', summary: '求购帖命中，转售用途不明，待补证。' },
  { id: 'L-2615', title: '木工划线器 180 把', path_type: B, status: 'passed', at: [10, 21, 0], buyer: '木工博主 · Oak & Ash', market: '英国', source: 'YouTube 评论取证（授权）', quoted: true, summary: '粉丝表达兴趣，供应商已报价，未获博主确认。' },
  { id: 'L-2616', title: '皮革切割垫 400 张', path_type: B, status: 'passed', at: [6, 19, 30], buyer: '皮具博主 · Tanned Studio', market: '澳大利亚', source: 'YouTube 评论取证（授权）', summary: '评论区求成品，Demo 已生成，等待反馈。' },
  { id: 'L-2617', title: '桌面线材收纳架', path_type: B, status: 'pending', at: [0, 2, 5], buyer: '电子博主 · Kai Lab', market: '加拿大', source: 'YouTube 评论取证（授权）', summary: '评论含「愿意先买一个」。受众规模不明，待核实。' },
  { id: 'L-2618', title: '电动搅拌机 120 台', path_type: A, status: 'rejected', at: [13, 9, 0], buyer: 'Mixwell Retail', market: '英国', source: '采购询价订阅（授权）', summary: 'RFQ 含电机类带电成品，品类为禁止项，已阻断。' },
  { id: 'L-2619', title: '缝纫针线套装 900 套', path_type: A, status: 'passed', at: [9, 13, 20], buyer: 'Stitch House', market: '美国', source: '采购询价订阅（授权）', summary: 'RFQ：针线套装 900 套。已发起询价。' },
  { id: 'L-2620', title: '定制徽章 5,000 枚', path_type: B, status: 'rejected', at: [14, 16, 40], buyer: '手工博主 · Pin Club', market: '美国', source: 'YouTube 评论取证（授权）', summary: '徽章图案涉及第三方角色版权，用途为禁止项。' },
  { id: 'L-2621', title: '烤面包刀 700 把', path_type: A, status: 'passed', at: [3, 17, 25], buyer: 'UK Kitchenware Co.', market: '英国', source: '采购询价订阅（授权）', quoted: true, summary: 'RFQ：烤面包刀 700 把。实报已记录，等待买家确认。' },
  { id: 'L-2622', title: '手账打孔器 1,100 个', path_type: A, status: 'passed', at: [1, 14, 50], buyer: 'Paper Lane', market: '德国', source: '采购询价订阅（授权）', summary: 'RFQ：手账打孔器 1,100 个。已发起询价。' },
  { id: 'L-2623', title: '无人机螺旋桨 400 对', path_type: A, status: 'rejected', at: [15, 11, 10], buyer: 'Sky Hobby Ltd.', market: '英国', source: '论坛公开帖', summary: '求购帖命中，航品类目为禁止项，已阻断。' },
  { id: 'L-2624', title: '皮革削边器 260 把', path_type: B, status: 'passed', at: [4, 22, 15], buyer: '皮具博主 · Lua Leather', market: '英国', source: 'YouTube 评论取证（授权）', summary: '粉丝求购削边器成品，已生成效果图任务。' },
  { id: 'L-2625', title: '折叠水桶 600 个', path_type: A, status: 'passed', at: [2, 8, 0], buyer: 'Trailhead Outfitters', market: '美国', source: '采购询价订阅（授权）', summary: 'RFQ：折叠水桶 600 个。已发起询价。' },
  { id: 'L-2626', title: '焊锡丝架 220 个', path_type: B, status: 'verified', at: [16, 20, 30], buyer: '电子博主 · Solder Side', market: '美国', source: 'YouTube 评论取证（授权）', quoted: true, summary: '粉丝表达兴趣，博主确认规格与采购意愿，已进入询价。' },
]

const EVIDENCE: Record<string, OpportunityDetail['evidence']> = {
  'L-2601': [
    { kind: '原始询价', title: 'RFQ：折叠锯 500 把，汉堡港交货', observed_at: '入池当日', independent: true, ref: 'rfq-88213' },
    { kind: '买家回复', title: '采购负责人邮件确认规格与数量', observed_at: '入池后 3 天', independent: true, ref: 'mail-1042' },
    { kind: '供应商报价', title: '金锋工具正式报价单', observed_at: '入池后 3 天', independent: false, ref: 'quote-331' },
  ],
  'L-2603': [{ kind: '论坛帖', title: '求购 300 条伸缩牵引绳，询问批量价', observed_at: '入池当日', independent: true, ref: 'post-55210' }],
  'L-2604': [
    { kind: '评论', title: '「求出定位夹具的成品，愿意买」', observed_at: '入池当日', independent: true, ref: 'c-1' },
    { kind: '评论', title: '「如果能批量做，我工作室先要 20 套」', observed_at: '入池后 3 天', independent: true, ref: 'c-3' },
    { kind: '博主回复', title: '博主确认规格并给出采购价意向', observed_at: '入池后 7 天', independent: true, ref: 'c-4' },
  ],
  'L-2605': [
    { kind: '评论', title: '「求这套磨边器的成品链接」', observed_at: '入池当日', independent: true, ref: 'c-9' },
    { kind: '评论', title: '「英国哪里能买到？」', observed_at: '入池当日', independent: true, ref: 'c-10' },
  ],
  'L-2606': [{ kind: '原始询价', title: 'RFQ：锂电电池包 200 组', observed_at: '入池当日', independent: true, ref: 'rfq-88512' }],
}

export const MOCK_SCOUTS = [
  { name: '海外五金询价 · 欧美', active: true },
  { name: '木工 DIY 求购信号', active: true },
  { name: '皮具工具求购', active: true },
  { name: '澳洲户外装备询价', active: false },
]

export const MOCK_SOURCES = [
  { name: '采购询价订阅（授权）', status: 'ok' },
  { name: 'YouTube 评论取证（授权）', status: 'degraded' },
  { name: '论坛公开帖', status: 'ok' },
  { name: 'TikTok 博主数据', status: 'unauthorized' },
]

const VALIDATION_STATE: Record<Status, string> = {
  verified: '买家已确认 · 已进入报价跟进',
  passed: '未获买家确认',
  pending: '关键字段不明，待补证后重算',
  rejected: '禁止项阻断后续商业动作',
}

export const MOCK_ROWS: readonly MockRow[] = ROWS

export function mockDetail(row: MockRow): OpportunityDetail {
  const screening =
    row.status === 'pending'
      ? `筛选结果：待核实（${row.summary.split('。')[1] ?? '关键字段不明'}）`
      : row.status === 'rejected'
        ? '筛选结果：淘汰（禁止项）'
        : '筛选通过（规则版本 rv-2026.11）'
  return {
    buyer: row.buyer,
    market: row.market,
    source: row.source,
    validation_state: row.quoted ? '仅供应商报价，未获买家确认' : VALIDATION_STATE[row.status],
    evidence: row.evidence ?? EVIDENCE[row.id] ?? [{ kind: row.path_type === A ? '原始询价' : '评论', title: row.summary, observed_at: '入池当日', independent: true, ref: `${row.id.toLowerCase()}-e1` }],
    tasks: [
      { type: '确认需求', owner: '周琳', due: '入池后 7 天', status: row.status === 'verified' ? '已完成' : row.status === 'rejected' ? '已关闭' : '待处理', note: '买家是否愿意推进' },
      ...(row.quoted ? [{ type: '询价', owner: '周琳', due: '入池后 7 天', status: '已报价', note: '到手价与交期已实报' }] : []),
    ],
    timeline: row.timeline ?? [
      { at: '入池当日', text: `入池：来自${row.source}，独立证据 1 条` },
      { at: '入池当日', text: screening },
    ],
  }
}
