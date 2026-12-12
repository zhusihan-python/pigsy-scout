// M8 工作台数据分析合成夹具（严格对齐 api/openapi.json -> schema.d.ts 的 AdminAnalyticsData 契约）：
// 覆盖两路径 Scout 效能（成功/失败/重试/定时增量/多版本/跨 Scout 去重归属）、
// 混币种（USD/CNY）与首批/多周期补货项目收益偏差（正/负/持平、同项目补货多周期、同秒事件序号 #2、缺失实际、不可比）。
// 全部为内存合成数据，不含真实或运营库记录。
import type {
  AdminAnalyticsData,
  AnalyticsEnvelope,
  AnalyticsMetric,
  Capability,
  CollectionRunCounts,
  ProjectVarianceGroup,
  ProjectVarianceItem,
  ScheduleRunCounts,
  ValidationProgressCounts,
  WorkbenchAnalyticsQuery,
} from '@/api'

export const WORKBENCH_META = { mode: 'admin', as_of: '2026-12-08T08:00:00Z' } as const

export function analyticsCapability(patch: Partial<Capability> = {}): Capability {
  return {
    write_enabled: true,
    reason_code: null,
    reason: null,
    csrf_token: 'tok-m8-synth',
    replay_only: true,
    frozen_report: true,
    scheduler: {
      automatic: false,
      interval_seconds: null,
      state: 'disabled',
      last_tick_at: null,
      last_error: null,
    },
    scouts: 2,
    ...patch,
  }
}

const rate = (numerator: number, denominator: number): AnalyticsMetric => ({
  numerator,
  denominator,
  rate: denominator === 0 ? null : Math.round((numerator / denominator) * 1e6) / 1e6,
  state: denominator === 0 ? 'no_data' : 'ok',
})

const emptySchedule = (patch: Partial<ScheduleRunCounts> = {}): ScheduleRunCounts => ({
  total: 0,
  succeeded: 0,
  failed: 0,
  partial: 0,
  blocked: 0,
  in_progress: 0,
  retried: 0,
  recent_run_ids: [],
  ...patch,
})

const runCounts = (patch: Partial<CollectionRunCounts> = {}): CollectionRunCounts => {
  const succeeded = patch.succeeded ?? 0
  const failed = patch.failed ?? 0
  const blocked = patch.blocked ?? 0
  return {
    total: patch.total ?? succeeded + failed + blocked + (patch.in_progress ?? 0),
    succeeded,
    failed,
    blocked,
    in_progress: patch.in_progress ?? 0,
    retried: patch.retried ?? 0,
    success_rate: patch.success_rate ?? rate(succeeded, succeeded + failed + blocked),
    latest_run_id: patch.latest_run_id ?? null,
    latest_run_status: patch.latest_run_status ?? null,
    latest_run_at: patch.latest_run_at ?? null,
    recent_run_ids: patch.recent_run_ids ?? [],
  }
}

const validationCounts = (patch: Partial<ValidationProgressCounts> = {}): ValidationProgressCounts => {
  const no_task = patch.no_task ?? 0
  const unconfirmed = patch.unconfirmed ?? 0
  const confirmed_awaiting_quote = patch.confirmed_awaiting_quote ?? 0
  const confirmed_no_valid_quote = patch.confirmed_no_valid_quote ?? 0
  const quoted_only = patch.quoted_only ?? 0
  const advanced = patch.advanced ?? 0
  const rejected = patch.rejected ?? 0
  const expired = patch.expired ?? 0
  const withdrawn = patch.withdrawn ?? 0
  const in_progress = unconfirmed + confirmed_awaiting_quote + confirmed_no_valid_quote + quoted_only
  const closed = advanced + rejected + expired + withdrawn
  return {
    total_opportunities: patch.total_opportunities ?? no_task + in_progress + closed,
    no_task,
    in_progress,
    unconfirmed,
    confirmed_awaiting_quote,
    confirmed_no_valid_quote,
    quoted_only,
    closed,
    advanced,
    rejected,
    expired,
    withdrawn,
    buyer_confirmed_live: patch.buyer_confirmed_live ?? 0,
  }
}

function baseProjectItem(patch: Partial<ProjectVarianceItem> & Pick<ProjectVarianceItem, 'project_id' | 'title' | 'scope' | 'status'>): ProjectVarianceItem {
  return {
    opportunity_id: null,
    path_type: 'procurement',
    data_class: 'simulated',
    stage: 'delivered',
    stage_label: '已交付',
    scout_id: 'scout-a',
    scout_name: '采购回放探测 A',
    version_id: 'ver-a-v2',
    version_tag: 'scout-a-v2',
    owner: 'ops-a',
    assessment_id: 'asmt-1',
    model_id: 'procurement_small_batch',
    started_at: '2026-12-03T01:00:00Z',
    delivered_at: '2026-12-06T01:00:00Z',
    updated_at: '2026-12-08T06:00:00Z',
    scope_label: patch.scope === 'restock' ? '补货' : '首批/整批',
    reason_code: null,
    reason: null,
    currency: 'USD',
    period: '单批交付',
    baseline_integrity_ok: true,
    reconciliation_ok: patch.status === 'comparable' ? true : null,
    actual_id: null,
    actual_recorded_at: null,
    actual_event_seq: null,
    actuals_count: 0,
    estimated_net: null,
    actual_net: null,
    net_variance: null,
    direction: null,
    estimated_revenue: null,
    actual_revenue: null,
    revenue_variance: null,
    estimated_total_cost: null,
    actual_total_cost: null,
    total_cost_variance: null,
    estimated_labor_hours: null,
    actual_labor_hours: null,
    labor_hours_variance: null,
    estimated_peak_cash: null,
    actual_peak_cash: null,
    peak_cash_variance: null,
    estimated_roi: null,
    actual_roi: null,
    ...patch,
  }
}

export function wireWorkbenchAnalytics(patch: Partial<AdminAnalyticsData> = {}): AdminAnalyticsData {
  const comparable: ProjectVarianceItem[] = [
    baseProjectItem({
      project_id: 'prj-00000000000000000001',
      opportunity_id: 'wbop-a-101',
      title: '工业夹具首批采购项目',
      stage: 'delivered',
      stage_label: '已交付',
      path_type: 'procurement',
      data_class: 'simulated',
      scout_id: 'scout-a',
      scout_name: '采购回放探测 A',
      version_id: 'ver-a-v2',
      version_tag: 'scout-a-v2',
      currency: 'USD',
      period: '单批交付',
      scope: 'primary',
      status: 'comparable',
      actual_id: 'act-102',
      actual_recorded_at: '2026-12-08T05:15:00Z',
      actual_event_seq: 2,
      actuals_count: 2,
      estimated_net: 1000,
      actual_net: 1320,
      net_variance: 320,
      direction: 'above_estimate',
      estimated_revenue: 3000,
      actual_revenue: 3320,
      revenue_variance: 320,
      estimated_total_cost: 2000,
      actual_total_cost: 2000,
      total_cost_variance: 0,
    }),
    // 同项目补货多周期（第 1 批 + 第 2 批）：验证 React key 含周期、分列展示不冲突
    baseProjectItem({
      project_id: 'prj-00000000000000000002',
      opportunity_id: 'wbop-b-201',
      title: '桌面收纳博主补货项目',
      stage: 'maintenance',
      stage_label: '维护中',
      path_type: 'creator',
      data_class: 'simulated',
      scout_id: 'scout-b',
      scout_name: '博主定制探测 B',
      version_id: 'ver-b-v1',
      version_tag: 'scout-b-v1',
      model_id: 'creator_product',
      currency: 'USD',
      period: '首批定制 · 补货第1批',
      scope: 'restock',
      status: 'comparable',
      actual_id: 'act-201',
      actual_recorded_at: '2026-12-08T05:20:00Z',
      actual_event_seq: 1,
      actuals_count: 1,
      estimated_net: 600,
      actual_net: 600,
      net_variance: 0,
      direction: 'on_estimate',
      estimated_revenue: 1600,
      actual_revenue: 1600,
      revenue_variance: 0,
      estimated_total_cost: 1000,
      actual_total_cost: 1000,
      total_cost_variance: 0,
    }),
    baseProjectItem({
      project_id: 'prj-00000000000000000002',
      opportunity_id: 'wbop-b-201',
      title: '桌面收纳博主补货项目',
      stage: 'maintenance',
      stage_label: '维护中',
      path_type: 'creator',
      data_class: 'simulated',
      scout_id: 'scout-b',
      scout_name: '博主定制探测 B',
      version_id: 'ver-b-v1',
      version_tag: 'scout-b-v1',
      model_id: 'creator_product',
      currency: 'USD',
      period: '首批定制 · 补货第2批',
      scope: 'restock',
      status: 'comparable',
      actual_id: 'act-202',
      actual_recorded_at: '2026-12-08T05:45:00Z',
      actual_event_seq: 3,
      actuals_count: 2,
      estimated_net: 600,
      actual_net: 750,
      net_variance: 150,
      direction: 'above_estimate',
      estimated_revenue: 1600,
      actual_revenue: 1750,
      revenue_variance: 150,
      estimated_total_cost: 1000,
      actual_total_cost: 1000,
      total_cost_variance: 0,
    }),
    baseProjectItem({
      project_id: 'prj-00000000000000000003',
      opportunity_id: 'wbop-a-102',
      title: '铝合金支架国内交付项目',
      stage: 'delivered',
      stage_label: '已交付',
      path_type: 'procurement',
      data_class: 'simulated',
      scout_id: 'scout-a',
      scout_name: '采购回放探测 A',
      version_id: 'ver-a-v2',
      version_tag: 'scout-a-v2',
      currency: 'CNY',
      period: '首批周期',
      scope: 'primary',
      status: 'comparable',
      actual_id: 'act-301',
      actual_recorded_at: '2026-12-08T06:00:00Z',
      actual_event_seq: 1,
      actuals_count: 1,
      estimated_net: 18000,
      actual_net: 16800,
      net_variance: -1200,
      direction: 'below_estimate',
      estimated_revenue: 40000,
      actual_revenue: 38800,
      revenue_variance: -1200,
      estimated_total_cost: 22000,
      actual_total_cost: 22000,
      total_cost_variance: 0,
    }),
  ]

  const missing_actual: ProjectVarianceItem[] = [
    baseProjectItem({
      project_id: 'prj-00000000000000000004',
      opportunity_id: 'wbop-b-202',
      title: '尚未登记收支的实施项目',
      stage: 'implementation',
      stage_label: '实施中',
      path_type: 'creator',
      data_class: 'simulated',
      scout_id: 'scout-b',
      scout_name: '博主定制探测 B',
      version_id: 'ver-b-v1',
      version_tag: 'scout-b-v1',
      currency: 'USD',
      period: '单批交付',
      scope: 'primary',
      status: 'missing_actual',
      estimated_net: 950,
      reason_code: 'not_delivered_yet',
      reason: '项目尚在实施中，尚未交付，暂无实际收支记录',
    }),
  ]

  const incomparable: ProjectVarianceItem[] = [
    baseProjectItem({
      project_id: 'prj-00000000000000000005',
      opportunity_id: null,
      title: '基准指纹异常的归档项目',
      stage: 'closed',
      stage_label: '已完结',
      path_type: 'procurement',
      data_class: 'simulated',
      scout_id: 'scout-a',
      scout_name: '采购回放探测 A',
      version_id: 'ver-a-v1',
      version_tag: 'scout-a-v1',
      currency: 'CNY',
      period: '首批周期',
      scope: 'primary',
      status: 'incomparable',
      baseline_integrity_ok: false,
      estimated_net: null,
      reason_code: 'baseline_integrity_failed',
      reason: '冻结基准估算指纹异常或原估算记录已变动，不可比',
    }),
  ]

  const groups: ProjectVarianceGroup[] = [
    {
      data_class: 'simulated',
      currency: 'CNY',
      period: '首批周期',
      scope: 'primary',
      scope_label: '首批/整批',
      state: 'ok',
      comparable_samples: 1,
      missing_actual_count: 0,
      incomparable_count: 1,
      estimated_net_total: 18000,
      actual_net_total: 16800,
      net_variance_total: -1200,
      average_net_variance: -1200,
      direction: 'below_estimate',
      estimated_revenue_total: 40000,
      actual_revenue_total: 38800,
      revenue_variance_total: -1200,
      estimated_total_cost_total: 22000,
      actual_total_cost_total: 22000,
      total_cost_variance_total: 0,
      above_estimate_count: 0,
      below_estimate_count: 1,
      on_estimate_count: 0,
      project_ids: ['prj-00000000000000000003'],
    },
    {
      data_class: 'simulated',
      currency: 'USD',
      period: '单批交付',
      scope: 'primary',
      scope_label: '首批/整批',
      state: 'ok',
      comparable_samples: 1,
      missing_actual_count: 1,
      incomparable_count: 0,
      estimated_net_total: 1000,
      actual_net_total: 1320,
      net_variance_total: 320,
      average_net_variance: 320,
      direction: 'above_estimate',
      estimated_revenue_total: 3000,
      actual_revenue_total: 3320,
      revenue_variance_total: 320,
      estimated_total_cost_total: 2000,
      actual_total_cost_total: 2000,
      total_cost_variance_total: 0,
      above_estimate_count: 1,
      below_estimate_count: 0,
      on_estimate_count: 0,
      project_ids: ['prj-00000000000000000001'],
    },
    {
      data_class: 'simulated',
      currency: 'USD',
      period: '首批定制 · 补货第1批',
      scope: 'restock',
      scope_label: '补货',
      state: 'ok',
      comparable_samples: 1,
      missing_actual_count: 0,
      incomparable_count: 0,
      estimated_net_total: 600,
      actual_net_total: 600,
      net_variance_total: 0,
      average_net_variance: 0,
      direction: 'on_estimate',
      estimated_revenue_total: 1600,
      actual_revenue_total: 1600,
      revenue_variance_total: 0,
      estimated_total_cost_total: 1000,
      actual_total_cost_total: 1000,
      total_cost_variance_total: 0,
      above_estimate_count: 0,
      below_estimate_count: 0,
      on_estimate_count: 1,
      project_ids: ['prj-00000000000000000002'],
    },
    {
      data_class: 'simulated',
      currency: 'USD',
      period: '首批定制 · 补货第2批',
      scope: 'restock',
      scope_label: '补货',
      state: 'ok',
      comparable_samples: 1,
      missing_actual_count: 0,
      incomparable_count: 0,
      estimated_net_total: 600,
      actual_net_total: 750,
      net_variance_total: 150,
      average_net_variance: 150,
      direction: 'above_estimate',
      estimated_revenue_total: 1600,
      actual_revenue_total: 1750,
      revenue_variance_total: 150,
      estimated_total_cost_total: 1000,
      actual_total_cost_total: 1000,
      total_cost_variance_total: 0,
      above_estimate_count: 1,
      below_estimate_count: 0,
      on_estimate_count: 0,
      project_ids: ['prj-00000000000000000002'],
    },
  ]

  return {
    source_kind: 'workbench',
    replay_only: true,
    realtime_notice:
      '工作台数据分析读取当前工作台实时状态，不替代冻结批次的买家需求确认率与限时有效报价率；两类数据各自独立，不跨库拼接。',
    applied_filters: {
      data_class: null,
      scout_id: null,
      version_id: null,
      path_type: null,
      currency: null,
      scope: null,
      window_from: null,
      window_to: null,
    },
    filter_options: {
      data_classes: ['simulated'],
      path_types: ['procurement', 'creator'],
      scouts: [
        {
          scout_id: 'scout-a',
          name: '采购回放探测 A',
          path_type: 'procurement',
          versions: [
            { version_id: 'ver-a-v2', version_num: 2, version_tag: 'scout-a-v2' },
            { version_id: 'ver-a-v1', version_num: 1, version_tag: 'scout-a-v1' },
          ],
        },
        {
          scout_id: 'scout-b',
          name: '博主定制探测 B',
          path_type: 'creator',
          versions: [{ version_id: 'ver-b-v1', version_num: 1, version_tag: 'scout-b-v1' }],
        },
      ],
      currencies: ['CNY', 'USD'],
      scopes: ['primary', 'restock'],
    },
    time_range: {
      mode: 'all',
      window_from: null,
      window_to: null,
      as_of: '2026-12-08T08:00:00Z',
      observed_run_from: '2026-12-01T00:00:00Z',
      observed_run_to: '2026-12-08T07:00:00Z',
      observed_opportunity_from: '2026-12-01T01:00:00Z',
      observed_opportunity_to: '2026-12-08T06:30:00Z',
      rule: '按运行发生时刻筛选运行记录，按首次入池时刻筛选商机，按启动实施时刻筛选项目；未指定时间范围时统计工作台全部历史记录截至当前读取时刻。',
    },
    scouts: {
      summary: {
        total_scouts: 2,
        scouts_with_runs: 2,
        runs: runCounts({
          total: 5,
          succeeded: 3,
          failed: 2,
          retried: 1,
          latest_run_id: 'run-b-002',
          latest_run_status: 'failed',
          latest_run_at: '2026-12-08T07:00:00Z',
          recent_run_ids: ['run-b-002', 'run-a-003', 'run-a-002', 'run-a-001', 'run-b-001'],
        }),
        schedule_runs: emptySchedule({ total: 1, blocked: 1, recent_run_ids: ['sch-b-001'] }),
        deduplicated_opportunities: 4,
        cross_scout_shared_opportunities: 1,
        validation: validationCounts({ unconfirmed: 1, confirmed_awaiting_quote: 2, advanced: 1, buyer_confirmed_live: 3 }),
        attribution_rule:
          '同一商机按数据性质与需求规范键去重，只计一次；跨 Scout 重复发现归属首次入池的 Scout 与版本，另列触达与共有数。',
        realtime_notice:
          '工作台数据分析读取当前工作台实时状态，不替代冻结批次的买家需求确认率与限时有效报价率；两类数据各自独立，不跨库拼接。',
      },
      items: [
        {
          scout_id: 'scout-a',
          name: '采购回放探测 A',
          path_type: 'procurement',
          scout_status: 'enabled',
          data_classes: ['simulated'],
          active_version_id: 'ver-a-v2',
          latest_version_id: 'ver-a-v2',
          runs: runCounts({
            total: 3,
            succeeded: 2,
            failed: 1,
            retried: 1,
            latest_run_id: 'run-a-003',
            latest_run_status: 'succeeded',
            latest_run_at: '2026-12-08T06:30:00Z',
            recent_run_ids: ['run-a-003', 'run-a-002', 'run-a-001'],
          }),
          schedule_runs: emptySchedule(),
          attributed_opportunities: 2,
          touched_opportunities: 2,
          shared_with_other_scouts: 1,
          validation: validationCounts({ confirmed_awaiting_quote: 1, advanced: 1, buyer_confirmed_live: 2 }),
          opportunity_ids: ['wbop-a-101', 'wbop-a-102'],
          opportunity_ids_total: 2,
          opportunity_ids_truncated: false,
          shared_opportunity_ids: ['wbop-a-101'],
          versions: [
            {
              scout_id: 'scout-a',
              version_id: 'ver-a-v2',
              version_num: 2,
              version_tag: 'scout-a-v2',
              created_at: '2026-12-05T00:00:00Z',
              runs: runCounts({
                total: 1,
                succeeded: 1,
                latest_run_id: 'run-a-003',
                latest_run_status: 'succeeded',
                latest_run_at: '2026-12-08T06:30:00Z',
                recent_run_ids: ['run-a-003'],
              }),
              schedule_runs: emptySchedule(),
              attributed_opportunities: 1,
              touched_opportunities: 2,
              shared_with_other_scouts: 1,
              validation: validationCounts({ advanced: 1, buyer_confirmed_live: 1 }),
              opportunity_ids: ['wbop-a-102'],
              opportunity_ids_total: 1,
              opportunity_ids_truncated: false,
              shared_opportunity_ids: ['wbop-a-101'],
            },
            {
              scout_id: 'scout-a',
              version_id: 'ver-a-v1',
              version_num: 1,
              version_tag: 'scout-a-v1',
              created_at: '2026-12-01T00:00:00Z',
              runs: runCounts({
                total: 2,
                succeeded: 1,
                failed: 1,
                retried: 1,
                latest_run_id: 'run-a-002',
                latest_run_status: 'succeeded',
                latest_run_at: '2026-12-02T03:00:00Z',
                recent_run_ids: ['run-a-002', 'run-a-001'],
              }),
              schedule_runs: emptySchedule(),
              attributed_opportunities: 1,
              touched_opportunities: 1,
              shared_with_other_scouts: 1,
              validation: validationCounts({ confirmed_awaiting_quote: 1, buyer_confirmed_live: 1 }),
              opportunity_ids: ['wbop-a-101'],
              opportunity_ids_total: 1,
              opportunity_ids_truncated: false,
              shared_opportunity_ids: ['wbop-a-101'],
            },
          ],
        },
        {
          scout_id: 'scout-b',
          name: '博主定制探测 B',
          path_type: 'creator',
          scout_status: 'enabled',
          data_classes: ['simulated'],
          active_version_id: 'ver-b-v1',
          latest_version_id: 'ver-b-v1',
          runs: runCounts({
            total: 2,
            succeeded: 1,
            failed: 1,
            latest_run_id: 'run-b-002',
            latest_run_status: 'failed',
            latest_run_at: '2026-12-08T07:00:00Z',
            recent_run_ids: ['run-b-002', 'run-b-001'],
          }),
          schedule_runs: emptySchedule({ total: 1, blocked: 1, recent_run_ids: ['sch-b-001'] }),
          attributed_opportunities: 2,
          touched_opportunities: 3,
          shared_with_other_scouts: 1,
          validation: validationCounts({ unconfirmed: 1, confirmed_awaiting_quote: 1, buyer_confirmed_live: 1 }),
          opportunity_ids: ['wbop-b-201', 'wbop-b-202'],
          opportunity_ids_total: 2,
          opportunity_ids_truncated: false,
          shared_opportunity_ids: ['wbop-a-101'],
          versions: [
            {
              scout_id: 'scout-b',
              version_id: 'ver-b-v1',
              version_num: 1,
              version_tag: 'scout-b-v1',
              created_at: '2026-12-01T00:00:00Z',
              runs: runCounts({
                total: 2,
                succeeded: 1,
                failed: 1,
                latest_run_id: 'run-b-002',
                latest_run_status: 'failed',
                latest_run_at: '2026-12-08T07:00:00Z',
                recent_run_ids: ['run-b-002', 'run-b-001'],
              }),
              schedule_runs: emptySchedule({ total: 1, blocked: 1, recent_run_ids: ['sch-b-001'] }),
              attributed_opportunities: 2,
              touched_opportunities: 3,
              shared_with_other_scouts: 1,
              validation: validationCounts({ unconfirmed: 1, confirmed_awaiting_quote: 1, buyer_confirmed_live: 1 }),
              opportunity_ids: ['wbop-b-201', 'wbop-b-202'],
              opportunity_ids_total: 2,
              opportunity_ids_truncated: false,
              shared_opportunity_ids: ['wbop-a-101'],
            },
          ],
        },
      ],
    },
    projects: {
      summary: {
        total_projects: 5,
        total_entries: 6,
        comparable_samples: comparable.length,
        missing_actual_count: missing_actual.length,
        incomparable_count: incomparable.length,
        group_count: groups.length,
        currencies: ['CNY', 'USD'],
        mixed_currencies: true,
        variance_rule:
          '净收益偏差 = 实际净收益 − 冻结预估净收益；按项目、口径与完整周期分别取最新实际记录（同秒按 actuals_recorded 事件序号 event_seq）；按数据性质、币种、周期、口径分列汇总，缺失实际与不可比单列，未知不填零。',
      },
      groups,
      comparable,
      missing_actual,
      incomparable,
    },
    ...patch,
  }
}

/** 模拟服务端按查询维度过滤工作台数据（仅测试用，保持币种与周期口径不混算） */
export function filterWorkbenchFixture(
  base: AdminAnalyticsData,
  query: WorkbenchAnalyticsQuery,
): AnalyticsEnvelope<AdminAnalyticsData> {
  const scoutItems = base.scouts.items
    .filter((item) => {
      if (query.scout_id && item.scout_id !== query.scout_id) return false
      if (query.path_type && item.path_type !== query.path_type) return false
      if (query.data_class && !item.data_classes.includes(query.data_class)) return false
      if (query.version_id && !item.versions.some((v) => v.version_id === query.version_id)) return false
      return true
    })
    .map((item) =>
      query.version_id ? { ...item, versions: item.versions.filter((v) => v.version_id === query.version_id) } : item,
    )

  const matchProject = (p: ProjectVarianceItem) => {
    if (query.scout_id && p.scout_id !== query.scout_id) return false
    if (query.version_id && p.version_id !== query.version_id) return false
    if (query.path_type && p.path_type !== query.path_type) return false
    if (query.data_class && p.data_class !== query.data_class) return false
    if (query.currency && (p.currency ?? '').toUpperCase() !== query.currency.toUpperCase()) return false
    if (query.scope && p.scope !== query.scope) return false
    return true
  }

  const comparable = base.projects.comparable.filter(matchProject)
  const missing_actual = base.projects.missing_actual.filter(matchProject)
  const incomparable = base.projects.incomparable.filter(matchProject)
  const groups = base.projects.groups.filter((g) => {
    if (query.data_class && g.data_class !== query.data_class) return false
    if (query.currency && g.currency.toUpperCase() !== query.currency.toUpperCase()) return false
    if (query.scope && g.scope !== query.scope) return false
    if (query.scout_id || query.version_id || query.path_type) {
      const present = new Set(
        [...comparable, ...missing_actual, ...incomparable].map((p) => `${p.data_class}|${p.currency}|${p.period}|${p.scope}`),
      )
      return present.has(`${g.data_class}|${g.currency}|${g.period}|${g.scope}`)
    }
    return true
  })

  const totalRuns = scoutItems.reduce((s, i) => s + i.runs.total, 0)
  const succRuns = scoutItems.reduce((s, i) => s + i.runs.succeeded, 0)
  const failRuns = scoutItems.reduce((s, i) => s + i.runs.failed, 0)
  const blkRuns = scoutItems.reduce((s, i) => s + i.runs.blocked, 0)
  const currencies = Array.from(new Set([...comparable, ...missing_actual, ...incomparable].map((p) => p.currency).filter((c): c is string => Boolean(c)))).sort()

  return {
    meta: { ...WORKBENCH_META },
    data: {
      ...base,
      applied_filters: {
        data_class: query.data_class ?? null,
        scout_id: query.scout_id ?? null,
        version_id: query.version_id ?? null,
        path_type: query.path_type ?? null,
        currency: query.currency ? query.currency.toUpperCase() : null,
        scope: query.scope ?? null,
        window_from: query.window_from ?? null,
        window_to: query.window_to ?? null,
      },
      time_range: {
        ...base.time_range,
        mode: query.window_from || query.window_to ? 'window' : 'all',
        window_from: query.window_from ?? null,
        window_to: query.window_to ?? null,
      },
      scouts: {
        ...base.scouts,
        summary: {
          ...base.scouts.summary,
          total_scouts: scoutItems.length,
          scouts_with_runs: scoutItems.filter((i) => i.runs.total > 0 || i.schedule_runs.total > 0).length,
          runs: runCounts({
            total: totalRuns,
            succeeded: succRuns,
            failed: failRuns,
            blocked: blkRuns,
            retried: scoutItems.reduce((s, i) => s + i.runs.retried, 0),
          }),
          deduplicated_opportunities: scoutItems.reduce((s, i) => s + i.attributed_opportunities, 0),
        },
        items: scoutItems,
      },
      projects: {
        ...base.projects,
        summary: {
          ...base.projects.summary,
          total_projects: new Set([...comparable, ...missing_actual, ...incomparable].map((p) => p.project_id)).size,
          total_entries: comparable.length + missing_actual.length + incomparable.length,
          comparable_samples: comparable.length,
          missing_actual_count: missing_actual.length,
          incomparable_count: incomparable.length,
          group_count: groups.length,
          currencies,
          mixed_currencies: currencies.length > 1,
        },
        groups,
        comparable,
        missing_actual,
        incomparable,
      },
    },
  }
}
