// M6 资源中心接缝：供应商档案、联系记录与已关联报价的客户端形状、校验与载荷。
// 本文件不发请求（live 绑定在 live.ts）、不做业务计算；页面与用例只依赖这里导出的名字。
// 类型是契约 v1（M6-A 发布的 api/openapi.json → schema.d.ts）在 components['schemas'] 上的投影，页面不直接依赖服务字段名以外的内容。
// 服务端规则以契约为准：规范化后同名的建档与改名返回 409；名称相似的照常保存，只出现在写入结果的 similar 里，不合并。
import { ApiError, shape, str, type Check } from './contract'
import type { components } from './schema.d.ts'
import type { ManageOpportunityDetail } from './opportunity-center'
import { beijingToIso, formatBeijing } from '@/lib/utils'

type Schema<T extends keyof components['schemas']> = components['schemas'][T]

// ===== 服务原值类型 =====

/** 供应商档案：列表项与详情共用；除名称外档案字段都可空，未知值保留 null */
export type AdminSupplier = Schema<'AdminSupplier'>
/** 详情 = 列表项 + 备注、别名与曾用名、最近 50 条联系记录与报价 */
export type AdminSupplierDetail = Schema<'AdminSupplierDetail'>
/** 联系记录：仅作人工登记，不代表系统发出过消息或询价 */
export type AdminSupplierContact = Schema<'AdminSupplierContact'>
/** 已关联的 M5 报价事件：这里只读对照，不改写报价本身；事件上没有的值保留 null */
export type AdminSupplierQuote = Schema<'AdminSupplierQuote'>
export type AdminSuppliersData = Schema<'AdminSuppliersData'>
/** 名称相似的其他供应商：只是提示，不会自动合并或阻止 */
export type AdminSupplierRef = Schema<'AdminSupplierRef'>
/** 写入结果：写入记录、写入后的详情（含新 version）与 similar */
export type AdminSupplierWriteResult = Schema<'AdminSupplierWriteResult'>

/** 列表筛选：关键词与稳定分页（排序由服务端固定，界面不提供排序） */
export interface SupplierQuery {
  q?: string
  page: number
  page_size: number
}

/** 契约允许每页 1–100、缺省 20 */
export const SUPPLIER_PAGE_SIZES = [10, 20, 50] as const

/** 列表条件全部放在地址：关键词、页码与每页条数；无法识别或越界的值回到缺省 */
export function readSupplierQuery(params: URLSearchParams): SupplierQuery {
  const size = Number(params.get('page_size'))
  return {
    q: params.get('q') || undefined,
    page: Math.max(1, Number.parseInt(params.get('page') ?? '', 10) || 1),
    page_size: (SUPPLIER_PAGE_SIZES as readonly number[]).includes(size) ? size : 20,
  }
}

// ===== 表单草稿与载荷 =====

/** 档案表单草稿：字段名与契约一致；留空的可选项提交时传 null */
export interface SupplierDraft {
  name: string
  category: string
  region: string
  contact_person: string
  contact_method: string
  notes: string
}

export type ContactMethod = Schema<'AdminSupplierContact'>['method']

/** 标签表以契约枚举为键：契约增减取值时类型检查会报错，不会悄悄漏掉或写错 */
export const CONTACT_METHOD_LABEL: Record<ContactMethod, string> = {
  email: '邮件',
  phone: '电话',
  chat: '聊天工具',
  meeting: '会面',
  other: '其他',
}
export const CONTACT_METHODS = Object.keys(CONTACT_METHOD_LABEL) as ContactMethod[]

export interface ContactDraft {
  /** 北京时间墙钟值（datetime-local 给出的 YYYY-MM-DDTHH:mm） */
  at: string
  method: string
  result: string
  evidence_ref: string
  note: string
  opportunity_id: string
}

/** 关联已有报价：商机、任务与事件三者取自 M5 商机详情；能否关联由服务端校验 */
export interface QuoteLink {
  event_id: string
  task_id: number
  opportunity_id: string
}

/** 每次写入都带：幂等键放请求体（与 M5 相同），操作人写入审计记录、必填 */
export interface SupplierWrite {
  idempotency_key: string
  operator: string
}

const optional = (value: string): string | undefined => (value.trim() ? value.trim() : undefined)
const blank = (value: string): string | null => (value.trim() ? value.trim() : null)

/** 新建请求体：六个档案字段全部必填，留空的可选项传 null */
export function supplierBody(draft: SupplierDraft, write: SupplierWrite): Schema<'SupplierCreateBody'> {
  return {
    name: draft.name.trim(),
    category: blank(draft.category),
    region: blank(draft.region),
    contact_person: blank(draft.contact_person),
    contact_method: blank(draft.contact_method),
    notes: blank(draft.notes),
    ...write,
  }
}

/** 编辑请求体：整体替换六个档案字段，另带读到的版本；版本过期返回 409 version_conflict */
export function supplierEditBody(draft: SupplierDraft, write: SupplierWrite & { expected_version: number }): Schema<'SupplierEditBody'> {
  return { ...supplierBody(draft, write), expected_version: write.expected_version }
}

/** 联系记录请求体：时间按北京时间解释成带时区的 ISO；未选商机为 null，留空的可选项不发送 */
export function contactBody(draft: ContactDraft, write: SupplierWrite & { expected_version: number }): Schema<'SupplierContactBody'> {
  return {
    expected_version: write.expected_version,
    idempotency_key: write.idempotency_key,
    operator: write.operator,
    method: draft.method as ContactMethod,
    result: draft.result.trim(),
    at: beijingToIso(draft.at),
    evidence_ref: optional(draft.evidence_ref),
    note: optional(draft.note),
    opportunity_id: optional(draft.opportunity_id) ?? null,
  }
}

export function quoteLinkBody(link: QuoteLink, write: SupplierWrite & { expected_version: number }): Schema<'SupplierQuoteLinkBody'> {
  return { event_id: link.event_id, task_id: link.task_id, opportunity_id: link.opportunity_id, ...write }
}

export function validateSupplierDraft(draft: SupplierDraft): string[] {
  return draft.name.trim() ? [] : ['请填写供应商名称']
}

export function validateOperator(operator: string): string[] {
  return operator.trim() ? [] : ['请填写操作人']
}

const WALL_CLOCK = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/

/** 联系记录校验：时间、方式与结果必填，联系时间不能晚于现在（与服务端一致，界面先拦） */
export function validateContactDraft(draft: ContactDraft, now = Date.now()): string[] {
  const problems: string[] = []
  if (!WALL_CLOCK.test(draft.at)) problems.push('请填写联系时间')
  else if (Date.parse(beijingToIso(draft.at)) > now) problems.push('联系时间不能晚于现在')
  if (!draft.method) problems.push('请选择联系方式')
  if (!draft.result.trim()) problems.push('请填写联系结果')
  return problems
}

/** 商机详情里已有的报价事件（与 M5 推进时引用的报价同一来源），顺序同时间线；summary 只用于展示 */
export function quoteEvents(detail: ManageOpportunityDetail): (QuoteLink & { summary: string | null })[] {
  // 契约要求关联时带任务号：没有任务号的报价条目无法关联，不列出
  return detail.timeline
    .filter((t) => t.kind === 'event' && t.event_type === 'quote' && t.event_id && t.task_id !== null)
    .map((t) => ({ event_id: t.event_id!, task_id: t.task_id!, opportunity_id: detail.id, summary: t.summary }))
}

// ===== 展示 =====

/** 报价对照的字段与顺序；每条报价按同一顺序列出，未知值写「未知」 */
export const QUOTE_FIELDS: { key: keyof AdminSupplierQuote; label: string }[] = [
  { key: 'recorded_supplier', label: '报价登记的供应方' },
  { key: 'spec', label: '规格' },
  { key: 'quantity', label: '数量' },
  { key: 'moq', label: '起订量' },
  { key: 'unit_price', label: '单价' },
  { key: 'currency', label: '币种' },
  { key: 'delivery_terms', label: '交付条件' },
  { key: 'valid_until', label: '有效期至' },
  { key: 'evidence_ref', label: '证据' },
]

/** 报价字段的原值文字：数值与时间转成可读文字，未知值返回 null（界面写「未知」）；数量是区间时列出低值与高值 */
export function quoteText(quote: AdminSupplierQuote, key: keyof AdminSupplierQuote): string | null {
  const value = quote[key]
  if (key === 'quantity' && value === null && (quote.quantity_low !== null || quote.quantity_high !== null)) {
    return `${quote.quantity_low ?? '未知'} – ${quote.quantity_high ?? '未知'}（区间）`
  }
  if (value === null || value === undefined || value === '') return null
  return key === 'valid_until' ? `${formatBeijing(String(value))} 北京时间` : String(value)
}

/** 改写地址里的若干参数：空值删除，其余写入；返回新对象，不改原地址 */
export function patchSearch(prev: URLSearchParams, patch: Record<string, string | undefined>): URLSearchParams {
  const next = new URLSearchParams(prev)
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === '') next.delete(key)
    else next.set(key, value)
  }
  return next
}

// ===== 错误分类 =====

/** 409 里的重复防护：建档同名 duplicate_supplier，改名或别名占用别家名称 name_taken。其余 409（版本冲突、同键不同内容）不是重复 */
export const isDuplicate = (error: unknown): boolean =>
  error instanceof ApiError && error.status === 409 && ['duplicate_supplier', 'name_taken'].includes(error.code)

// ===== 客户端接口（演示样例见 mock-suppliers.ts，live 绑定见 live.ts，测试注入合成实现）=====

/** 响应信封：管理实例为 mode=admin，演示样例为 mode=demo */
export interface SupplierEnvelope<T> {
  data: T
  meta: { mode: string; as_of: string }
}

export interface SupplierCenterApi {
  list: (query: SupplierQuery, signal?: AbortSignal) => Promise<SupplierEnvelope<AdminSuppliersData>>
  detail: (id: string) => Promise<SupplierEnvelope<AdminSupplierDetail>>
  /** 四种写入都返回写入结果：同一幂等键只执行一次，内容不变的重送返回原记录 */
  create: (body: Schema<'SupplierCreateBody'>) => Promise<SupplierEnvelope<AdminSupplierWriteResult>>
  edit: (id: string, body: Schema<'SupplierEditBody'>) => Promise<SupplierEnvelope<AdminSupplierWriteResult>>
  appendContact: (id: string, body: Schema<'SupplierContactBody'>) => Promise<SupplierEnvelope<AdminSupplierWriteResult>>
  linkQuote: (id: string, body: Schema<'SupplierQuoteLinkBody'>) => Promise<SupplierEnvelope<AdminSupplierWriteResult>>
}

// ===== 运行时形状校验（live 绑定用）：只声明契约里的必填字段，额外字段原样保留 =====

const nullable = (check: Check): Check => (v, p) => (v === null ? null : check(v, p))
const int: Check = (v, p) => (typeof v === 'number' && Number.isInteger(v) ? null : `${p} 应为整数`)
const num: Check = (v, p) => (typeof v === 'number' && Number.isFinite(v) ? null : `${p} 应为有限数字`)
const bool: Check = (v, p) => (typeof v === 'boolean' ? null : `${p} 应为布尔值`)
const oneOf =
  (values: readonly string[]): Check =>
  (v, p) =>
    (typeof v === 'string' && (values as readonly string[]).includes(v) ? null : `${p} 应为 ${values.join(' | ')}`)
const list =
  (item: Check): Check =>
  (v, p) => {
    if (!Array.isArray(v)) return `${p} 应为数组`
    for (const [i, entry] of v.entries()) {
      const problem = item(entry, `${p}[${i}]`)
      if (problem) return problem
    }
    return null
  }

const SUPPLIER_FIELDS: Record<string, Check> = {
  supplier_id: str,
  name: str,
  category: nullable(str),
  region: nullable(str),
  contact_person: nullable(str),
  contact_method: nullable(str),
  version: int,
  created_at: str,
  updated_at: str,
  contact_count: int,
  quote_count: int,
}
const CONTACT: Check = shape({
  contact_id: str,
  at: str,
  method: oneOf(CONTACT_METHODS),
  method_label: str,
  contact_person: nullable(str),
  result: str,
  evidence_ref: nullable(str),
  opportunity_id: nullable(str),
  opportunity_title: nullable(str),
  path_type: nullable(str),
  note: nullable(str),
  recorded_at: str,
  recorded_by: str,
})
const QUOTE: Check = shape({
  link_id: str,
  opportunity_id: str,
  opportunity_title: str,
  path_type: str,
  task_id: int,
  event_id: str,
  recorded_supplier: str,
  spec: str,
  quantity: nullable(num),
  quantity_low: nullable(num),
  quantity_high: nullable(num),
  unit_price: nullable(num),
  currency: nullable(str),
  delivery_terms: nullable(str),
  moq: nullable(num),
  valid_until: nullable(str),
  evidence_ref: str,
  quoted_at: str,
  note: nullable(str),
  linked_at: str,
  linked_by: str,
})
const DETAIL: Check = shape({ ...SUPPLIER_FIELDS, notes: nullable(str), also_known_as: list(str), contacts: list(CONTACT), quotes: list(QUOTE) })

export const SUPPLIER_CHECKS = {
  list: shape({
    items: list(shape(SUPPLIER_FIELDS)),
    total: int,
    page: int,
    page_size: int,
    q: nullable(str),
    sort: oneOf(['name', 'updated_at', 'created_at']),
    order: oneOf(['asc', 'desc']),
  }),
  detail: DETAIL,
  write: shape({
    write: shape({
      record_id: str,
      kind: oneOf(['create', 'edit', 'contact', 'quote_link']),
      supplier_id: str,
      target_id: nullable(str),
      operator: str,
      recorded_at: str,
      replayed: bool,
    }),
    supplier: DETAIL,
    similar: list(shape({ supplier_id: str, name: str })),
  }),
} as const

// ===== 说明文案 =====

export const SUPPLIER_MANAGE_NOTE =
  '管理工作台：新建、编辑、联系登记与报价关联能否保存由服务端校验，每次写入记录操作人；提交带当前版本，档案被更新过会提示重新确认。联系记录仅作人工登记，不会发送消息或发起询价。'
export const SUPPLIER_SAMPLE_NOTE = '示例数据 · 模拟：以下供应商、联系记录与报价是浏览器内样例，只读；不提供新建、编辑与登记。'
/** 管理禁用与冻结快照都表现为 write_enabled=false，前端无法区分，原因取自服务端 */
export const SUPPLIER_READONLY_NOTE =
  '只读实例：当前服务未开放管理（冻结快照或未配置管理工作台）。本页不读取、不显示供应商档案，也不提供新建、编辑与登记。'
export const SUPPLIER_UNWIRED_NOTE = '当前构建未接入供应商数据来源：本页不读取、不显示供应商档案，也不以样例代替。'
export const CONTACT_INTENT_NOTE = '联系记录仅作人工登记：保存不会发送消息或发起询价，也不改变两项业务指标。'
