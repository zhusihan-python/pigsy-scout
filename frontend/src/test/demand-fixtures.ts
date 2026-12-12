// I4 商机中心采购线测试夹具：全部为合成数据，不含真实个案、链接或记录。
// 形状与 /api/v1/admin/demand-leads 契约一致（api/openapi.json 同版导出）。
import type { BusinessMaterialView, DemandLeadDetail, DemandLeadItem, DemandLeadsData, DemandNoteSaveResult, Envelope, VerificationNote } from '@/api'

export const asOf = '2026-12-09T08:00:00Z'
export const adminMeta = { mode: 'admin', as_of: asOf } as const

export const demandItem: DemandLeadItem = {
  id: 'dmd-fixture000000000001',
  entity_type: 'demand_lead',
  batch_id: 'syn-batch-a',
  lead_id: 'syn-lead-1',
  title: '合成标段 · 钻头与切割片供货',
  status: 'manual',
  status_label: '待人工跟进',
  path_type: 'procurement',
  data_class: 'operational',
  first_discovered_at: '2026-12-09',
  imported_at: '2026-12-09T04:00:00Z',
  source_site: 'tender.example.test',
  publisher: null,
  next_step: '打开定价表，核对逐项规格和预计数量。',
  post_url: 'https://tender.example.test/Notice/1/OCDS/ReleasePackage',
  evidence_count: 2,
  buyer_confirmed: false,
  validated: false,
  matured: false,
  observation_end_utc: '2026-12-23T16:00:00Z',
  notes_count: 0,
}

export const demandDetail: DemandLeadDetail = {
  ...demandItem,
  judgment:
    '状态「待人工跟进」；尚未外发联系；买家确认 0：付款人未知，账号对话与渠道供货都不构成确认；观察期未满（至 2026-12-23T16:00:00Z），不给确认率。',
  summary: '公告已发布；逐项数量与单价未列出，待取得标书后核对。',
  posted_at: '2026-11-18T14:28:24Z',
  post_key: 'tender.example.test/notice/1/ocds/releasepackage',
  parts: [{ part: '钻头', manufacturer: '未指定', role: '采购标的' }],
  links: [
    { label: '原公告页（浏览器打开）', url: 'https://tender.example.test/Notice/1' },
    { label: '投标入口（需注册登录）', url: 'https://portal.example.test' },
  ],
  evidence: [
    { part: '钻头', channel: '零售参照（合成）', basis: '当日实页', observed_at: '2026-12-09',
      observation: '市场价参照（合成值）', url: 'https://retail.example.test/search' },
  ],
  receipts: [],
  contact: null,
  payer_known: false,
  trace: {
    batch_id: 'syn-batch-a',
    lead_id: 'syn-lead-1',
    record_source: '合成清单（测试）',
    first_discovered_at: '2026-12-09',
    observation_end_utc: '2026-12-23T16:00:00Z',
    quote_deadline_hours: 72,
    manifest_file: 'syn-leads.json',
    manifest_sha256: 'a'.repeat(64),
    data_class: 'operational',
    imported_at: '2026-12-09T04:00:00Z',
    scout: null,
    run: null,
  },
  notes: [],
}

export const savedNote: VerificationNote = {
  note_id: 'note-fixture00000001',
  entity_type: 'demand_lead',
  entity_id: demandItem.id,
  question: '定价表的逐项规格和预计数量是否已核对？',
  result: 'partial',
  result_label: '部分核实',
  note: '已拿到文件名与版本；数量列待复核。',
  evidence_ref: '合成标书定价表 第 12 行',
  follow_up: '2026-12-11 复核数量列',
  operator: '合成运营',
  recorded_at: '2026-12-09T08:10:00Z',
}

export const demandListEnvelope = (items: DemandLeadItem[] = [demandItem]): Envelope<DemandLeadsData> => ({
  data: { items, total: items.length },
  meta: adminMeta,
})

export const demandDetailEnvelope = (detail: DemandLeadDetail = demandDetail): Envelope<DemandLeadDetail> => ({
  data: detail,
  meta: adminMeta,
})

export const demandNoteSaveEnvelope = (detail: DemandLeadDetail): Envelope<DemandNoteSaveResult> => ({
  data: { note: savedNote, replayed: false, lead: detail },
  meta: adminMeta,
})

export const demandWithNote: DemandLeadDetail = {
  ...demandDetail,
  notes_count: 1,
  notes: [savedNote],
}

// ===== I4 复验：可信业务资料（合成）。资料按业务键（批次/线索）关联，业务字段全部可缺省 =====

export const demandMaterial: BusinessMaterialView = {
  scope: 'demand_lead',
  subject: 'syn-batch-a/syn-lead-1',
  title: '合成标段 4 · 钻头与切割片供货',
  source: { platform: 'Example Tender', publisher: '示例住房管理局' },
  primary_link: { label: '查看采购方公告', url: 'https://tender.example.test/Notice/1' },
  judgment: '采购公告已发布，是否能按标段要求供货仍待核实。',
  facts: [
    { text: '标段估计金额为 £43,000（未税）；公开公告未列出逐项数量和单价。', url: null },
    { text: '答疑与投标截止以采购门户最新通知为准。', url: null },
  ],
  question: {
    text: '采购方要求供应哪些规格、各多少？',
    links: [{ label: '打开采购门户', url: 'https://portal.example.test' }],
  },
  basis: '合成核查记录（测试）：标段事实核对 2026-12-09',
  recorded_at: '2026-12-09',
  operator: '合成运营',
  manifest_file: 'syn-materials.json',
  manifest_sha256: 'b'.repeat(64),
}

export const demandItemMaterial: DemandLeadItem = { ...demandItem, material: demandMaterial }

export const demandDetailMaterial: DemandLeadDetail = { ...demandDetail, material: demandMaterial }
