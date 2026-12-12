// I4 商机中心采购线接缝：需求线索（/api/v1/admin/demand-leads）与内部核查记录（两条线共用）的类型、
// 客户端形状与页面依赖的纯函数。本文件不发请求（绑定在 live.ts）、不做业务计算。
import type { components } from './schema.d.ts'
import type { Envelope } from './manage'

type W<T extends keyof components['schemas']> = components['schemas'][T]

export type DemandLeadsData = W<'DemandLeadsData'>
export type DemandLeadItem = W<'DemandLeadItem'>
export type DemandLeadDetail = W<'DemandLeadDetail'>
export type DemandEvidenceRow = W<'DemandEvidenceRow'>
export type DemandLink = W<'DemandLink'>
export type DemandReceiptRow = W<'DemandReceiptRow'>
export type VerificationNote = W<'VerificationNote'>
export type NoteResult = NonNullable<VerificationNote['result']>
export type NoteDraft = Omit<W<'NoteBody'>, 'idempotency_key'>
export type DemandNoteSaveResult = W<'DemandNoteSaveResult'>
export type OpportunityNoteSaveResult = W<'OpportunityNoteSaved'>

/** 采购线稳定引用的前缀：服务端由 batch_id + lead_id 派生（与 wbop- 同构） */
export const DEMAND_ID_PREFIX = 'dmd-'
export const isDemandId = (id: string): boolean => id.startsWith(DEMAND_ID_PREFIX)

/** 核查结果的三个取值：与服务端 RESULT_LABELS 同义；界面配色按结果区分 */
export const NOTE_RESULT_LABEL: Record<NoteResult, string> = {
  verified: '已核实',
  partial: '部分核实',
  unresolved: '无法查证',
}
export const NOTE_RESULT_OPTIONS = (Object.keys(NOTE_RESULT_LABEL) as NoteResult[]).map((value) => ({
  value,
  label: NOTE_RESULT_LABEL[value],
}))

/** 运营核查表须知：记录不触发买家回复、需求确认、阶段变更、独立信号数或成熟批次统计 */
export const NOTE_NOTICE =
  '内部核查记录：只记录核查问题、结果、证据出处与后续事项。不触发买家回复、需求确认、' +
  '阶段变更，也不计入独立信号数或成熟批次统计。'

/**
 * 采购线客户端：仅开放管理的实例可用（capability.write_enabled）。
 * list / detail 是 demand_* 表（旧需求工作台读模型）的只读投影；saveNote 只增核查记录。
 */
export interface DemandLeadsApi {
  list: (signal?: AbortSignal) => Promise<Envelope<DemandLeadsData>>
  detail: (id: string) => Promise<Envelope<DemandLeadDetail>>
  /** 保存内部核查记录：幂等键在请求体里；同键重放返回原记录（replayed=true） */
  saveNote: (id: string, body: W<'NoteBody'>) => Promise<Envelope<DemandNoteSaveResult>>
}

/** 商机的内部核查记录客户端：与采购线同一存储、同一请求体 */
export interface OpportunityNotesApi {
  saveNote: (id: string, body: W<'NoteBody'>) => Promise<Envelope<OpportunityNoteSaveResult>>
}
