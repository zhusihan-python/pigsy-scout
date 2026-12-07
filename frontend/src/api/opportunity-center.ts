// M5 商机中心接缝：管理商机（/api/v1/admin/opportunities）的类型、客户端形状与页面依赖的纯函数。
// 本文件不发请求（绑定在 live.ts）、不做业务计算；页面与用例只依赖这里的常量与函数。
import { STATUSES, type OpportunityPage, type OpportunityQuery, type RealOpportunityPage, type Status } from './contract'
import type { components } from './schema.d.ts'
import type { Envelope } from './manage'

type W<T extends keyof components['schemas']> = components['schemas'][T]

export type ManageOpportunitiesData = W<'ManageOpportunitiesData'>
/** 商机列表页可能读到的三种响应；管理列表带 scout_id 回显与 groups */
export type OpportunityPageData = OpportunityPage | RealOpportunityPage | ManageOpportunitiesData
export const isManagePage = (page: OpportunityPageData | undefined): page is ManageOpportunitiesData =>
  page !== undefined && 'scout_id' in page && 'groups' in page
export type ManageOpportunity = W<'ManageOpportunity'>
export type ManageOpportunityDetail = W<'ManageOpportunityDetail'>
export type ManageAction = W<'ManageAction'>
export type ManageActionName = ManageAction['action']
export type ManageActionRecord = W<'ManageActionRecord'>
export type ManageActionResult = W<'ManageActionResult'>
export type ManageDemoContent = W<'ManageDemoContent'>
export type ManageTask = W<'ManageTask'>
export type ManageTimelineEntry = W<'ManageTimelineEntry'>
export type Role = W<'ReplyAction'>['role']

/** 9 个具名请求体的联合，按 action 区分；服务端对多余字段一律 422，所以每个成员只带契约字段 */
export type ManageActionBody =
  | W<'OpenTaskAction'>
  | W<'BuyerConfirmationAction'>
  | W<'QuoteAction'>
  | W<'AdvanceAction'>
  | W<'ReplyAction'>
  | W<'RejectAction'>
  | W<'ExpireAction'>
  | W<'WithdrawAction'>
  | W<'DemoAction'>
/** 表单交出的载荷：不含幂等键，由提交钩子按意图补上 */
export type ManageActionDraft<T = ManageActionBody> = T extends { idempotency_key: string } ? Omit<T, 'idempotency_key'> : never

/** 视图：列表或看板；写在地址 view 参数，缺省与无法识别的值均为列表 */
export const OPPORTUNITY_VIEWS = ['list', 'board'] as const
export type OpportunityView = (typeof OPPORTUNITY_VIEWS)[number]
export const VIEW_LABEL: Record<OpportunityView, string> = { list: '列表', board: '看板' }

export function readView(params: URLSearchParams): OpportunityView {
  return params.get('view') === 'board' ? 'board' : 'list'
}

/** 看板按状态分组；顺序即列顺序：待核实 → 验证中 → 已确认，已淘汰是分支 */
export const BOARD_GROUPS: readonly Status[] = ['pending', 'passed', 'verified', 'rejected']

/** 看板展示的分组：状态筛选只留对应一组；仅活跃时不列已淘汰，与列表的数据范围一致 */
export function boardGroups(status: Status | undefined, activeOnly: boolean | undefined): Status[] {
  return BOARD_GROUPS.filter((group) => (status === undefined || group === status) && !(activeOnly && group === 'rejected'))
}

/** 各组已加载的页数写在地址 loaded 参数：<状态>-<页数> 以 . 连接，只记 2 页及以上的组，其余按 1 页 */
export const LOADED_PARAM = 'loaded'
/** 上限只防地址被手工写成超大值后一次发出过多请求；超过上限的页数按上限截断，不丢弃（丢弃会让该组退回第 1 页） */
export const MAX_LOADED_PAGES = 50
export type LoadedPages = Partial<Record<Status, number>>
const LOADED_ITEM = /^([a-z]+)-(\d+)$/

export function parseLoaded(raw: string | null): LoadedPages {
  const loaded: LoadedPages = {}
  for (const part of (raw ?? '').split('.')) {
    const match = LOADED_ITEM.exec(part)
    const status = STATUSES.find((s) => s === match?.[1])
    const pages = Number(match?.[2])
    // 位数不设限：超过上限的值（包括超长数字串得到的 Infinity）都落到上限，每个分组发出的请求数因此有界
    if (status && pages >= 2) loaded[status] = Math.min(pages, MAX_LOADED_PAGES)
  }
  return loaded
}

export function formatLoaded(loaded: LoadedPages): string | undefined {
  const text = BOARD_GROUPS.filter((status) => (loaded[status] ?? 1) > 1)
    .map((status) => `${status}-${Math.min(loaded[status]!, MAX_LOADED_PAGES)}`)
    .join('.')
  return text || undefined
}

export const pagesOf = (loaded: LoadedPages, status: Status): number => loaded[status] ?? 1

/**
 * 看板某组到达上限后，剩余项到列表里接着看：切到列表、按该组状态筛选、从上限的下一页开始。
 * 其余条件（搜索、业务类型、批次、仅活跃、排序、每页条数、探测范围）原样带走，列表这一页接着看板已加载的最后一页。
 */
export function continueInList(params: URLSearchParams, status: Status): URLSearchParams {
  const next = new URLSearchParams(params)
  next.delete('view')
  next.set('status', status)
  next.set('page', String(MAX_LOADED_PAGES + 1))
  return next
}

/** 缩略图字段名（契约 v2：服务端只给同站路径或内嵌位图，没有为 null） */
export const THUMBNAIL_FIELD = 'thumbnail'
/** 同站路径：以 /api/ 开头，逐段由 URL 保留字符组成；不接受反斜杠、空白、查询串与片段 */
const SAME_ORIGIN_PATH = /^\/api\/(?:[A-Za-z0-9\-._~!$&*+,;=:@%]+\/)*[A-Za-z0-9\-._~!$&*+,;=:@%]+$/
/** 内嵌位图：只认 base64 的 png / jpeg / webp / avif / gif；SVG 可含脚本，不接受 */
const INLINE_BITMAP = /^data:image\/(?:png|jpeg|webp|avif|gif);base64,[A-Za-z0-9+/]+={0,2}$/
export const MAX_THUMBNAIL_LENGTH = 100_000

/** 读出缩略图字段：契约之外的多余字段在响应校验时原样保留，字段不存在时为 undefined */
export function thumbnailOf(item: object): unknown {
  return THUMBNAIL_FIELD in item ? (item as Record<string, unknown>)[THUMBNAIL_FIELD] : undefined
}

/**
 * 安全可用的缩略图地址，其余一律返回 null（界面不显示）。
 * 只允许同站路径与内嵌位图，不向任何远程地址发请求；http(s)://、协议相对 //、javascript:、SVG 与超长值都拒绝。
 */
export function safeThumbnailSrc(value: unknown): string | null {
  if (typeof value !== 'string' || value.length === 0 || value.length > MAX_THUMBNAIL_LENGTH) return null
  if (SAME_ORIGIN_PATH.test(value)) {
    return value.split('/').some((segment) => segment === '.' || segment === '..') ? null : value
  }
  if (INLINE_BITMAP.test(value)) return value
  return null
}

/** 按探测定位商机的地址参数名；属于前端自有状态，不随契约变 */
export const SCOUT_PARAM = 'scout'

// ===== 管理商机（契约 v2）=====

/** 管理商机的 id 前缀：服务端登记为 wbop- 加 20 位十六进制；概览下钻的 M3 id 不带该前缀，仍走只读详情 */
export const MANAGE_ID_PREFIX = 'wbop-'
export const isManageId = (id: string): boolean => id.startsWith(MANAGE_ID_PREFIX)

/** 动作提交后商机的去向：null 表示不改状态（开任务与各类反馈不改列）。筛选通过与淘汰只由规则决定，没有动作能移到待核实或验证中 */
export const ACTION_STATUS: Record<ManageActionName, Status | null> = {
  open_task: null,
  buyer_confirmation: 'verified',
  quote: null,
  advance: null,
  reply: null,
  reject: 'rejected',
  expire: 'rejected',
  withdraw: 'rejected',
  demo: null,
}

/** 看板里可以作为拖放目标的列：只有存在动作能把商机移过去的列 */
export const DROP_TARGETS: readonly Status[] = (Object.values(ACTION_STATUS) as (Status | null)[]).filter(
  (status): status is Status => status !== null,
)

/** 反馈方：买家、供应商、拒绝与超时在界面分开标识，不混成一种“反馈” */
export const ACTION_PARTY: Record<ManageActionName, string> = {
  open_task: '运营',
  buyer_confirmation: '买家反馈',
  quote: '供应商报价',
  advance: '买家反馈',
  reply: '回复',
  reject: '买家拒绝',
  expire: '超时',
  withdraw: '运营淘汰',
  demo: '运营',
}

/** 动作区的分组与顺序 */
export const ACTION_GROUPS: { title: string; actions: ManageActionName[] }[] = [
  { title: '推进', actions: ['open_task', 'buyer_confirmation', 'quote', 'advance', 'demo'] },
  { title: '补记', actions: ['reply'] },
  { title: '关闭任务', actions: ['reject', 'expire', 'withdraw'] },
]

export const ROLE_LABEL: Record<Role, string> = {
  buyer: '买家',
  procurement_lead: '采购负责人',
  supplier: '供应商',
  audience: '受众',
  operator: '运营',
}
/** 每个反馈动作可登记的角色，与服务端角色规则一致（不符时服务端 422）；只有一个取值的动作在表单里不出现角色选择 */
export const ACTION_ROLES: Record<Exclude<ManageActionName, 'open_task'>, readonly Role[]> = {
  buyer_confirmation: ['buyer', 'procurement_lead'],
  quote: ['supplier', 'operator'],
  advance: ['buyer', 'procurement_lead'],
  reply: ['buyer', 'procurement_lead', 'supplier', 'audience', 'operator'],
  reject: ['buyer', 'procurement_lead'],
  expire: ['operator'],
  withdraw: ['operator'],
  demo: ['operator'],
}
/** 买家推进的下一步（契约枚举） */
export const NEXT_STEP_LABEL: Record<'sample' | 'trial_order' | 'contract', string> = {
  sample: '索样',
  trial_order: '试单',
  contract: '合同讨论',
}

/**
 * 管理商机客户端。只有开放管理的实例可用（capability.write_enabled）：未配置管理时服务端对这些读写一律 503，
 * 页面据此保持只读，不把只读列表当作可管理的商机。
 */
export interface OpportunityCenterApi {
  /** 列表：筛选、排序、分页与 M3 只读列表同参数；分组计数与批次随同一响应返回 */
  list: (query: OpportunityQuery, signal?: AbortSignal) => Promise<Envelope<ManageOpportunitiesData>>
  detail: (id: string) => Promise<Envelope<ManageOpportunityDetail>>
  /** 提交动作：带当前版本与幂等键；409 version_conflict 表示详情已被更新 */
  submitAction: (id: string, body: ManageActionBody) => Promise<Envelope<ManageActionResult>>
  /** 查看 Demo 文本（纯文本）；openable=false 时 content 为 null */
  demo: (id: string, eventId: string) => Promise<Envelope<ManageDemoContent>>
  /** 把探测 id 写成服务端的列表参数 */
  scoutQuery: (scoutId: string) => Partial<OpportunityQuery>
  /** 响应回显的探测范围：未按探测筛选或没有回显时为 null */
  scoutScopeOf: (page: ManageOpportunitiesData) => string | null
  scoutNameOf: (page: ManageOpportunitiesData) => string | null
}

/** 详情只读标识：未开放管理或演示数据时显示，没有动作区 */
export const READ_ONLY_NOTE = '只读视图：这里只展示记录，不提供推进、反馈等管理操作。'
/** 管理模式标识：动作是否允许由服务端判定，提交带当前版本 */
export const MANAGE_NOTE = '管理模式：以下动作能否执行由服务端按业务规则判定；提交带当前版本，商机被更新过会提示重新确认。'
