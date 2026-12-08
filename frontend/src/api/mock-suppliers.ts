// 资源中心的演示样例（mock 传输的演示模式）：浏览器内样例，只读。
// 写方法一律拒绝，不提供模拟成功；真实模式不走这里（见 unconfigured.ts）。
// 形状取自契约 v1（api/suppliers.ts）；联系方式均为 .invalid 示例值，不对应真实个人或企业。
import { ApiError } from './contract'
import type {
  AdminSupplier,
  AdminSupplierContact,
  AdminSupplierDetail,
  AdminSupplierQuote,
  AdminSuppliersData,
  ContactMethod,
  SupplierCenterApi,
  SupplierQuery,
} from './suppliers'

const meta = { mode: 'demo', as_of: '2026-12-07T02:00:00Z' }
const METHOD_LABEL: Record<ContactMethod, string> = { email: '邮件', phone: '电话', chat: '聊天工具', meeting: '会面', other: '其他' }

type QuotePatch = Pick<AdminSupplierQuote, 'link_id' | 'event_id' | 'task_id' | 'recorded_supplier' | 'spec' | 'quoted_at' | 'linked_at' | 'linked_by'> & Partial<AdminSupplierQuote>
/** 报价样例：事件上没有的值保留 null；证据引用在契约上不可空，没有时留空串（界面按未知展示） */
const quote = (patch: QuotePatch): AdminSupplierQuote => ({
  path_type: 'procurement',
  opportunity_id: 'demo-op-0',
  opportunity_title: '示例商机',
  quantity: null,
  quantity_low: null,
  quantity_high: null,
  moq: null,
  currency: null,
  unit_price: null,
  delivery_terms: null,
  valid_until: null,
  evidence_ref: '',
  note: null,
  ...patch,
})
type ContactPatch = Pick<AdminSupplierContact, 'contact_id' | 'at' | 'method' | 'result'> & Partial<AdminSupplierContact>
const contact = (patch: ContactPatch): AdminSupplierContact => ({
  method_label: METHOD_LABEL[patch.method],
  contact_person: null,
  evidence_ref: null,
  opportunity_id: null,
  opportunity_title: null,
  path_type: null,
  note: null,
  recorded_at: patch.at,
  recorded_by: '示例运营',
  ...patch,
})
const base = {
  category: null,
  region: null,
  contact_person: null,
  contact_method: null,
  created_at: '2026-11-18T01:00:00Z',
  updated_at: '2026-11-28T03:20:00Z',
  also_known_as: [] as string[],
} as const

const SAMPLES: AdminSupplierDetail[] = [
  {
    ...base,
    supplier_id: 'demo-sp-1',
    name: '深圳市联创电子示例厂',
    category: '电子模组',
    region: '广东深圳',
    contact_person: '陈工（示例）',
    contact_method: 'chen@example.invalid',
    notes: '示例：小批量贴片可做，需提供 BOM。',
    version: 3,
    updated_at: '2026-12-01T06:40:00Z',
    contact_count: 2,
    quote_count: 2,
    also_known_as: ['联创电子（旧称）'],
    contacts: [
      contact({ contact_id: 'demo-ct-1', at: '2026-11-24T02:10:00Z', method: 'email', result: '已回复可报价，等待规格确认', evidence_ref: '邮件 #A-1024（示例）' }),
      contact({ contact_id: 'demo-ct-2', at: '2026-11-27T07:30:00Z', method: 'chat', result: '给出单价区间，未含运费', evidence_ref: '聊天记录 11-27（示例）', opportunity_id: 'demo-op-1', opportunity_title: '示例采购询价一' }),
    ],
    quotes: [
      quote({ link_id: 'demo-lk-1', event_id: 'demo-qt-1', task_id: 1, quoted_at: '2026-11-26T02:00:00Z', linked_at: '2026-11-26T03:00:00Z', linked_by: '示例运营', opportunity_id: 'demo-op-1', opportunity_title: '示例采购询价一', recorded_supplier: '深圳市联创电子示例厂', spec: '示例控制板 v1', quantity: 500, moq: 200, currency: 'CNY', unit_price: 86.5, delivery_terms: 'EXW 深圳', evidence_ref: '报价单 Q-77（示例）', valid_until: '2026-12-31T16:00:00Z' }),
      quote({ link_id: 'demo-lk-2', event_id: 'demo-qt-2', task_id: 1, quoted_at: '2026-11-28T02:00:00Z', linked_at: '2026-11-28T03:00:00Z', linked_by: '示例运营', opportunity_id: 'demo-op-1', opportunity_title: '示例采购询价一', recorded_supplier: '联创电子（旧称）', spec: '示例控制板 v2', quantity: 500, currency: 'CNY', unit_price: 92, evidence_ref: '报价单 Q-81（示例）' }),
    ],
  },
  {
    ...base,
    supplier_id: 'demo-sp-2',
    name: '义乌市恒达包装示例厂',
    category: '包装',
    region: '浙江金华',
    contact_person: '王经理（示例）',
    contact_method: '+86-000-0000-0000',
    notes: null,
    version: 1,
    updated_at: '2026-11-20T08:00:00Z',
    contact_count: 1,
    quote_count: 1,
    contacts: [contact({ contact_id: 'demo-ct-3', at: '2026-11-18T09:00:00Z', method: 'phone', result: '未接通，稍后再联系' })],
    quotes: [
      quote({ link_id: 'demo-lk-3', event_id: 'demo-qt-3', task_id: 2, quoted_at: '2026-11-19T02:00:00Z', linked_at: '2026-11-19T03:00:00Z', linked_by: '示例运营', opportunity_id: 'demo-op-2', opportunity_title: '示例采购询价二', recorded_supplier: '义乌市恒达包装示例厂', spec: '示例彩盒 200g', quantity: 1000, currency: 'USD', unit_price: 0.42, delivery_terms: 'FOB 宁波' }),
    ],
  },
  {
    ...base,
    supplier_id: 'demo-sp-3',
    name: '杭州云帆文创示例工作室',
    category: '定制文创',
    region: '浙江杭州',
    contact_person: '李设计师（示例）',
    contact_method: 'yunfan@example.invalid',
    notes: '示例：博主定制路径。',
    version: 2,
    updated_at: '2026-11-30T02:00:00Z',
    contact_count: 1,
    quote_count: 1,
    contacts: [contact({ contact_id: 'demo-ct-4', at: '2026-11-29T12:00:00Z', method: 'meeting', result: '看过效果图，需确认材质' })],
    quotes: [
      quote({ link_id: 'demo-lk-4', event_id: 'demo-qt-4', task_id: 3, quoted_at: '2026-11-29T04:00:00Z', linked_at: '2026-11-29T05:00:00Z', linked_by: '示例运营', opportunity_id: 'demo-op-3', opportunity_title: '示例博主求购一', path_type: 'creator', recorded_supplier: '杭州云帆文创示例工作室', spec: '示例帆布袋', quantity: 300, moq: 100, currency: 'CNY', unit_price: 12.8, valid_until: '2026-12-15T16:00:00Z' }),
    ],
  },
  {
    ...base,
    supplier_id: 'demo-sp-4',
    name: '宁波海拓五金示例有限公司',
    notes: null,
    version: 1,
    contact_count: 0,
    quote_count: 0,
    contacts: [],
    quotes: [],
  },
]

/** 与服务端一致：按码点比较，不做本地化排序；再以 id 升序为稳定次排序 */
const compareText = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0)

/** 关键词匹配名称、别名、品类、地区、联系人与备注，不区分大小写；与契约一致，不含联系方式 */
function matches(supplier: AdminSupplierDetail, q: string): boolean {
  return [supplier.name, ...supplier.also_known_as, supplier.category, supplier.region, supplier.contact_person, supplier.notes].some(
    (v) => v?.toLowerCase().includes(q),
  )
}

function list(query: SupplierQuery): AdminSuppliersData {
  const q = query.q?.trim().toLowerCase() ?? ''
  const rows = SAMPLES.filter((s) => !q || matches(s, q)).sort((a, b) => compareText(a.name, b.name) || compareText(a.supplier_id, b.supplier_id))
  const page = Math.max(1, query.page)
  const page_size = query.page_size
  // 列表项不含备注、别名与内嵌的联系、报价
  const items = rows.slice((page - 1) * page_size, page * page_size).map(
    ({ name, supplier_id, category, region, contact_person, contact_method, version, created_at, updated_at, contact_count, quote_count }): AdminSupplier => ({
      name, supplier_id, category, region, contact_person, contact_method, version, created_at, updated_at, contact_count, quote_count,
    }),
  )
  return { items, total: rows.length, page, page_size, q: query.q?.trim() ?? null, sort: 'name', order: 'asc' }
}

const rejectWrite = (): Promise<never> =>
  Promise.reject(new ApiError('management_disabled', '示例数据为只读，不提供新建、编辑与登记；也不以模拟成功代替。', 503))

export const mockSuppliersApi: SupplierCenterApi = {
  list: async (query) => ({ data: list(query), meta }),
  detail: async (id) => {
    const found = SAMPLES.find((s) => s.supplier_id === id)
    if (!found) throw new ApiError('not_found', '供应商不存在', 404)
    return { data: found, meta }
  },
  create: rejectWrite,
  edit: rejectWrite,
  appendContact: rejectWrite,
  linkQuote: rejectWrite,
}
