// 按 api/openapi.json 构造的合成夹具，只用于验证映射与展示；不代表任何真实或演示数据。
import type { components } from '@/api/schema.d.ts'

// 契约把 LastRun.failure 定为不可为 null，但说明写「没有失败时为 null」；夹具按说明构造并在结尾统一断言类型

type S<T extends keyof components['schemas']> = components['schemas'][T]

export const wireScouts = (): S<'ScoutsData'> => ({
  state: 'ok',
  reason_code: null,
  total: 3,
  enabled: 1,
  items: [
    {
      scout_id: 'scout-a',
      name: '合成探测 A',
      path_type: 'procurement',
      scout_status: 'active',
      version: null,
      config_enabled: true,
      next_run_at: '2026-12-08T01:00:00Z',
      frequency: null,
      schedule_state: 'scheduled',
      last_run_status: 'succeeded',
      // 契约说明：没有失败时为 null
      last_run: { run_id: 'r1', status: 'succeeded', trigger_kind: 'schedule', started_at: '2026-12-06T01:00:00Z', finished_at: '2026-12-06T01:05:00Z', requests: 12, failure: null } as unknown as S<'LastRun'>,
    },
    {
      scout_id: 'scout-b',
      name: '合成探测 B',
      path_type: 'creator',
      scout_status: 'active',
      version: null,
      config_enabled: false,
      next_run_at: null,
      frequency: null,
      schedule_state: null,
      last_run_status: 'failed',
      last_run: { run_id: 'r2', status: 'failed', trigger_kind: 'manual', started_at: '2026-12-06T02:00:00Z', finished_at: '2026-12-06T02:01:00Z', requests: 3, failure: { failed_steps: 2, sources: ['合成来源甲', '合成来源乙'] } },
    },
    {
      scout_id: 'scout-c',
      name: '合成探测 C',
      path_type: 'procurement',
      scout_status: 'draft',
      version: null,
      config_enabled: null,
      next_run_at: null,
      frequency: null,
      schedule_state: null,
      last_run_status: 'unknown',
      last_run: null,
    },
  ],
})

const metric = (numerator: number, denominator: number): S<'Metric'> => ({
  numerator,
  denominator,
  rate: denominator === 0 ? null : numerator / denominator,
  state: denominator === 0 ? 'no_data' : 'ok',
})
type Block = Omit<S<'SourceGroup'>, 'source'>
const block = (patch: Partial<Block> = {}): Block => ({
  leads: 100,
  matured: 100,
  contacted: 10,
  contacted_confirmed: 5,
  confirmed: 5,
  quote_confirmed: 2,
  quote_immature: 1,
  immature: 2,
  confirmation: metric(5, 100),
  contacted_confirmation: metric(5, 10),
  quote: { ...metric(2, 5), immature: 1, buckets: { success: 2, late_advance: 1, only_quote: 1, no_quote: 1 } },
  ...patch,
})
const emptyBlock = block({
  leads: 3,
  matured: 0,
  contacted: 0,
  contacted_confirmed: 0,
  confirmed: 0,
  quote_confirmed: 0,
  quote_immature: 3,
  immature: 3,
  confirmation: metric(0, 0),
  contacted_confirmation: metric(0, 0),
  quote: { ...metric(0, 0), immature: 3, buckets: {} },
})

export const wireMetrics = (patch: Partial<S<'MetricsData'>> = {}): S<'MetricsData'> => {
  const batch = {
    batch_id: 'synth-1',
    label: '合成批次甲',
    cutoff: '2026-12-15T04:35:01Z',
    data_class: 'operational',
    data_origin: 'operational' as const,
    source_connector: 'synthetic-connector',
    observation_hours: 336,
    quote_hours: 72,
    pooled_from: '2026-12-01T00:00:00Z',
    pooled_to: '2026-12-01T23:59:59Z',
    ...block(),
    by_source: [{ source: '合成来源甲', ...block() }, { source: '合成来源乙', ...emptyBlock }],
    by_config_version: [{ config_version: 'cv-1', ...block() }, { config_version: 'cv-0', ...emptyBlock }],
  } as unknown as S<'BatchMetrics'>
  return {
    data_origin: 'operational',
    as_of: '2026-12-07T02:00:00Z',
    batches: [batch],
    total: { ...block(), batches: 1, cross_batch_merged: 0, attribution: '按 OCID 去重，归属首次入池最早的批次' } as S<'TotalMetrics'>,
    by_source: [{ source: '合成来源甲', ...block() }],
    by_config_version: [{ config_version: 'cv-1', ...block() }],
    unavailable: [{ batch_id: 'synth-2', label: '合成批次乙', status: 'unavailable', reason_code: 'snapshot_missing', reason: '快照文件缺失', cutoff: null, leads: null }],
    ...patch,
  } as S<'MetricsData'>
}

export const wireRealPage = (): S<'RealOpportunitiesData'> => ({
  items: [
    {
      id: 'synth-1-aaaaaaaaaaaa',
      title: '合成线索一',
      path_type: 'procurement',
      status: 'pending',
      created_at: '2026-12-01T00:00:00Z',
      summary: '合成摘要一',
      batch_id: 'synth-1',
      batch_label: '合成批次甲',
      source: 'synthetic-connector',
      config_version: 'cv-1',
      buyer: null,
      screening: { outcome: null, rule_id: null, rule_version: null, evaluated_at: null },
      validation: { tasks: 0, open: 0, outcome: null },
      progress: { matured: false, contacted: false, confirmed: false, window_end: '2026-12-15T04:35:01Z', quote_status: 'pending', quote_bucket: null },
      evidence_count: 1,
    },
    {
      id: 'synth-1-bbbbbbbbbbbb',
      title: '合成线索二',
      path_type: 'procurement',
      status: 'verified',
      created_at: '2026-12-01T00:00:00Z',
      summary: '合成摘要二',
      batch_id: 'synth-1',
      batch_label: '合成批次甲',
      source: 'synthetic-connector',
      config_version: 'cv-1',
      buyer: '合成买方',
      screening: { outcome: 'pass', rule_id: 'rule-1', rule_version: 'rv-1', evaluated_at: '2026-12-01T01:00:00Z' },
      validation: { tasks: 1, open: 0, outcome: 'advanced' },
      progress: { matured: true, contacted: true, confirmed: true, window_end: '2026-12-15T04:35:01Z', quote_status: 'success', quote_bucket: 'success' },
      evidence_count: 2,
    },
  ],
  total: 2,
  page: 1,
  page_size: 20,
  data_origin: 'operational',
  batches: [
    { batch_id: 'synth-1', label: '合成批次甲', status: 'ok', reason_code: null, reason: null, cutoff: '2026-12-15T04:35:01Z', leads: 2 },
    { batch_id: 'synth-2', label: '合成批次乙', status: 'unavailable', reason_code: 'snapshot_missing', reason: '快照文件缺失', cutoff: null, leads: null },
  ],
})

export const wireRealOverview = (): S<'RealOverviewData'> => ({
  active_scouts: 1,
  total_scouts: 3,
  active_count: 2,
  new_today: 0,
  pending_count: 1,
  leads: 2,
  data_origin: 'operational',
  scouts_state: 'ok',
  scouts_reason_code: null,
  batches: wireRealPage().batches,
  sources: [{ name: '合成来源', status: 'ok' }],
  tasks: [],
  funnel: { entered: 2, passed: 1, pending: 1, rejected: 0, verified: 1 },
})

export const wireRealDetail = (id = 'synth-1-bbbbbbbbbbbb'): S<'RealOpportunityDetail'> => ({
  id,
  title: '合成线索二',
  path_type: 'procurement',
  status: 'verified',
  created_at: '2026-12-01T00:00:00Z',
  summary: '合成摘要二',
  batch_id: 'synth-1',
  batch_label: '合成批次甲',
  source: 'synthetic-connector',
  config_version: 'cv-1',
  buyer: '合成买方',
  screening: { outcome: 'pass', rule_id: 'rule-1', rule_version: 'rv-1', evaluated_at: '2026-12-01T01:00:00Z' },
  validation: { tasks: 1, open: 0, outcome: 'advanced' },
  progress: { matured: true, contacted: true, confirmed: true, window_end: '2026-12-15T04:35:01Z', quote_status: 'success', quote_bucket: 'success' },
  evidence_count: 2,
  cutoff: '2026-12-15T04:35:01Z',
  evidence: [
    { release_id: 'ocid-1', release_date: '2026-11-30', observed_at: '2026-12-01T00:00:00Z', config_version: 'cv-1', lot_ids: ['标段 1'] },
    { release_id: 'ocid-1', release_date: '2026-11-30', observed_at: '2026-12-01T00:00:00Z', config_version: 'cv-1', lot_ids: [] },
  ],
  tasks: [
    { task_id: 7, kind: '确认需求', status: 'closed', outcome: 'advanced', opened_at: '2026-12-01T01:00:00Z', closed_at: '2026-12-02T01:00:00Z', due_at: '2026-12-08T01:00:00Z', quote_deadline_hours: 72 },
  ],
  decisions: [
    { outcome: 'pass', rule_id: 'rule-1', rule_version: 'rv-1', config_version: 'cv-1', evaluated_at: '2026-12-01T01:00:00Z', recorded_at: '2026-12-01T01:00:00Z', reason_code: 'matched' },
  ],
  quote: { status: 'success', bucket: 'success', quote_deadline_at: '2026-12-05T01:00:00Z' },
  metrics_reason: '合成口径说明',
})
