import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { WORKBENCH_OVERVIEW_CHECK, ApiError, apiFor, decode, type AdminApi, type Capability, type DemandLeadBatch, type DemandLeads, type Meta, type QuoteRate, type WorkbenchOverviewApi, type WorkbenchOverviewData } from './api'
import { unconfiguredApi } from './api/unconfigured'
import { wireRealOverview } from './test/real-fixtures'

// 以下全部为合成夹具：只验证首页按能力选择数据来源与展示，不含真实或演示数据
const asOf = '2026-12-09T06:49:02Z'
const frozenMeta: Meta = { mode: 'real', as_of: asOf }
const adminMeta = { mode: 'admin', as_of: asOf } as const

const capability = (patch: Partial<Capability> = {}): Capability => ({
  write_enabled: true,
  reason_code: null,
  reason: null,
  csrf_token: 'tk-wbo',
  replay_only: false,
  scheduler: { automatic: false, interval_seconds: null, state: 'disabled', last_tick_at: null, last_error: null },
  scouts: 2,
  frozen_report: false,
  ...patch,
})

// 合成的批次报价率，与 V1 指标样例同形：6 条线索均已确认，其中 5 条报价期已满（2 条限时成功、1 条超期才推进、
// 1 条只有报价、1 条没有报价），另 1 条报价期未满
const QUOTE_2_5: QuoteRate = { numerator: 2, denominator: 5, immature: 1, late: 1, rate: 0.4 }
const QUOTE_0_0: QuoteRate = { numerator: 0, denominator: 0, immature: 1, late: 0, rate: null }

/** 需求线索夹具，合计由批次读数相加；quote_rate 省略表示响应里根本没有该字段（上一版服务） */
function demandLeads(quote_rate?: QuoteRate | null, patch: Partial<DemandLeadBatch> = {}): DemandLeads {
  const totals = { leads: 1, evidence: 2, matured: 0, immatured: 1, buyer_confirmed: 0, validated: 0 }
  const batch: DemandLeadBatch = {
    batch_id: 'syn-batch', title: '合成需求批次', observation_end_utc: '2026-12-23T16:00:00Z', ...totals, ...patch,
  }
  const sums = {
    leads: batch.leads, evidence: batch.evidence, matured: batch.matured, immatured: batch.immatured,
    buyer_confirmed: batch.buyer_confirmed, validated: batch.validated,
  }
  return quote_rate === undefined
    ? { state: 'ok', reason_code: null, batches: [batch], ...sums }
    : { state: 'ok', reason_code: null, batches: [{ ...batch, quote_rate }], ...sums, quote_rate }
}

/** 与 QUOTE_2_5 自洽的批次读数：报价期已满的 5 条之外另有 1 条未满；推进 3 条 = 限时 2 + 超期 1 */
const SAMPLE_BATCH: Partial<DemandLeadBatch> = { leads: 6, evidence: 12, matured: 6, immatured: 0, buyer_confirmed: 6, validated: 3 }

const workbench = (patch: Partial<WorkbenchOverviewData> = {}): WorkbenchOverviewData => ({
  source_kind: 'workbench',
  data_origin: 'operational',
  replay_only: false,
  notice: '本实例已配置管理工作台、未配置冻结报告：商机统计只覆盖工作台条目，不含需求线索；需求线索来源另列，互不计入。核心指标显示暂无数据。',
  scouts: {
    total: 2,
    enabled: 2,
    items: [
      { scout_id: 'scout-a', name: '合成探测 A', path_type: 'procurement', scout_status: 'enabled', last_run_status: 'succeeded', discovered_count: 0 },
      { scout_id: 'scout-b', name: '合成探测 B', path_type: 'creator', scout_status: 'enabled', last_run_status: 'succeeded', discovered_count: 1 },
    ],
  },
  opportunities: {
    total: 1,
    active: 1,
    by_status: [
      { key: 'pending', label: '待核实', total: 1 },
      { key: 'passed', label: '筛选通过', total: 0 },
      { key: 'rejected', label: '已淘汰', total: 0 },
      { key: 'verified', label: '已确认', total: 0 },
    ],
    by_path_type: [
      { key: 'procurement', label: '路径 A · 跨境小批量采购', total: 0 },
      { key: 'creator', label: '路径 B · 博主定制产品', total: 1 },
    ],
    by_source: [{ path_type: 'creator', source: 'operator', scout_id: 'scout-b', data_class: 'operational', leads: 1 }],
    matured: 0,
    immatured: 1,
  },
  runs: { total: 2, succeeded: 2, failed: 0, in_progress: 0 },
  demand_leads: demandLeads(QUOTE_0_0),
  ...patch,
})

/** 示例构建没有真实接口：这里临时挂上管理能力与工作台概览，代表已配置工作台、未配置冻结报告的实例 */
function open(cap: Capability, data: WorkbenchOverviewData | Error) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const real = apiFor('real')
  const frozen = vi.spyOn(unconfiguredApi, 'getOverview').mockResolvedValue({ data: wireRealOverview(), meta: frozenMeta })
  const overview = vi.fn(async () => {
    if (data instanceof Error) throw data
    return { data, meta: adminMeta }
  })
  ;(real as { manage?: AdminApi }).manage = { capability: async () => cap } as unknown as AdminApi
  ;(real as { workbenchOverview?: WorkbenchOverviewApi }).workbenchOverview = { getOverview: overview }
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={['/app/?mode=real']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { frozen, overview }
}

const text = () => document.body.textContent ?? ''

afterEach(() => {
  const real = apiFor('real') as { manage?: unknown; workbenchOverview?: unknown }
  delete real.manage
  delete real.workbenchOverview
  delete (apiFor('demo') as { workbenchOverview?: unknown }).workbenchOverview
  vi.restoreAllMocks()
})

describe('工作概览 · 按能力选择数据来源', () => {
  it('已配置工作台、未配置冻结报告：读工作台概览，标明来源与覆盖范围，需求线索另列，指标暂无数据', async () => {
    const { frozen, overview } = open(capability(), workbench())
    expect(await screen.findByText(/只覆盖工作台条目/)).toBeInTheDocument()
    expect(overview).toHaveBeenCalledTimes(1)
    expect(frozen).not.toHaveBeenCalled()

    expect(document.title).toBe('工作概览 · Pigsy Scout')
    expect(screen.getByRole('heading', { level: 1, name: '工作概览' })).toBeInTheDocument()
    expect(text()).toContain('数据来源：管理工作台（实时读取，截至 2026-12-09 14:49 北京时间） · 运营数据 · 本实例未配置冻结报告。')
    expect(text()).toContain('路径 B · 博主定制产品 · 来源 operator')
    expect(text()).toContain('合成探测 B · 运营数据 · 入池 1 条')
    expect(text()).toContain('状态：待核实 1 · 筛选通过 0 · 已淘汰 0 · 已确认 0；合计 1 条。')
    expect(text()).toContain('批次 syn-batch')
    expect(text()).toContain('线索 1 · 证据 2 · 观察期已满 0 / 未满 1 · 买家确认 0 · 通过验证 0')
    expect(text()).toContain('观察期：工作台条目已满 0 条、未满 1 条；需求线索已满 0 条、未满 1 条。')
    expect(text()).not.toMatch(/\d+(\.\d+)?%/)

    // 两个探测与下钻入口都带上 /app 基名与 mode=real
    expect(screen.getByRole('link', { name: '合成探测 A' })).toHaveAttribute('href', '/app/scouts/scout-a?mode=real')
    expect(screen.getByRole('link', { name: '合成探测 B' })).toHaveAttribute('href', '/app/scouts/scout-b?mode=real')
    expect(screen.getByRole('link', { name: '路径 B · 博主定制产品 · 来源 operator' })).toHaveAttribute(
      'href',
      '/app/opportunities?path_type=creator&scout_id=scout-b&mode=real',
    )
    expect(screen.getByRole('link', { name: /查看工作台分析/ })).toHaveAttribute('href', '/app/analytics?mode=real')
  })

  it('配置了冻结报告：保留原行为，不读工作台概览', async () => {
    const { frozen, overview } = open(capability({ frozen_report: true }), workbench())
    expect(await screen.findByText(/冻结截止日新增/)).toBeInTheDocument()
    expect(frozen).toHaveBeenCalledTimes(1)
    expect(overview).not.toHaveBeenCalled()
    expect(text()).not.toContain('只覆盖工作台条目')
  })

  it('管理未开放：沿用冻结概览，不读工作台概览', async () => {
    const { frozen, overview } = open(capability({ write_enabled: false }), workbench())
    expect(await screen.findByText(/冻结截止日新增/)).toBeInTheDocument()
    expect(frozen).toHaveBeenCalledTimes(1)
    expect(overview).not.toHaveBeenCalled()
  })

  it('需求线索读不了：只报原因码，不写成 0 条', async () => {
    open(capability(), workbench({ demand_leads: {
      state: 'unavailable', reason_code: 'demand_leads_unavailable', batches: [],
      leads: 0, evidence: 0, matured: 0, immatured: 0, buyer_confirmed: 0, validated: 0,
    } }))
    expect(await screen.findByText(/需求线索当前不可读：demand_leads_unavailable/)).toBeInTheDocument()
    expect(text()).not.toContain('批次 syn-batch')
    expect(text()).not.toContain('需求线索已满')
  })

  it('工作台概览读取失败：错误原样显示，不退回冻结概览或样例', async () => {
    const { frozen } = open(capability(), new ApiError('admin_write_lock_busy', '管理工作台被其他进程占用', 503, 'req-1'))
    expect(await screen.findByRole('alert', {}, { timeout: 4000 })).toHaveTextContent('admin_write_lock_busy')
    expect(text()).not.toContain('只覆盖工作台条目')
    expect(frozen).not.toHaveBeenCalled()
  })
})

describe('工作概览 · 需求批次确认率', () => {
  it('合计和批次各用服务端结果，不拿实时确认数当分子', async () => {
    const demand = demandLeads(undefined, {
      matured: 0, buyer_confirmed: 1,
      confirmation_rate: { numerator: 0, denominator: 0, rate: null },
      contacted_confirmation_rate: { numerator: 0, denominator: 0, rate: null },
    })
    demand.confirmation_rate = { numerator: 5, denominator: 100, rate: 0.05 }
    demand.contacted_confirmation_rate = { numerator: 5, denominator: 10, rate: 0.5 }
    open(capability(), workbench({ demand_leads: demand }))
    expect(await screen.findByText('买家需求确认率 5/100 = 5.0%')).toBeInTheDocument()
    expect(text()).toContain('已联系线索确认率 5/10 = 50.0%')
    expect(text()).toContain('买家需求确认率 0/0 · 暂无数据')
    expect(text()).toContain('已联系线索确认率 0/0 · 暂无数据')
    expect(text()).toContain('买家确认 1')
  })
})

// 以下报价率全部为合成夹具：只验证工作概览按服务端读数展示需求批次的限时有效报价率
describe('工作概览 · 需求批次限时有效报价率', () => {
  it('2/5：分子/分母、百分比、报价期未满与超期推进都按服务端读数展示，独立于冻结报告', async () => {
    open(capability(), workbench({ demand_leads: demandLeads(QUOTE_2_5, SAMPLE_BATCH) }))
    expect(await screen.findByText(/只覆盖工作台条目/)).toBeInTheDocument()
    expect(text()).toContain('线索 6 · 证据 12 · 观察期已满 6 / 未满 0 · 买家确认 6 · 通过验证 3')
    expect(text()).toContain('限时有效报价率 2/5 = 40.0% · 报价期未满 1 · 超期推进 1')
    // 原文案「不用……需求线索折算」与按需求批次列出的报价率矛盾，已改为指向需求线索来源
    expect(text()).toContain('需求线索的限时有效报价率按需求批次列在「需求线索来源」内')
    expect(text()).not.toContain('不用工作台条目或需求线索折算')
  })

  it('0/0：显示暂无数据并照列报价期未满与超期推进，不输出百分比', async () => {
    open(capability(), workbench({ demand_leads: demandLeads(QUOTE_0_0) }))
    expect(await screen.findByText(/只覆盖工作台条目/)).toBeInTheDocument()
    expect(text()).toContain('限时有效报价率 0/0 · 暂无数据 · 报价期未满 1 · 超期推进 0')
    expect(text()).not.toMatch(/\d+(\.\d+)?%/)
  })

  it.each([
    ['响应缺字段', undefined],
    ['字段为 null', null],
  ] as const)('服务未给出（%s）：标明未提供，不补成 0/0 或百分比，其余照常显示', async (_label, quote_rate) => {
    open(capability(), workbench({ demand_leads: demandLeads(quote_rate) }))
    expect(await screen.findByText(/只覆盖工作台条目/)).toBeInTheDocument()
    expect(text()).toContain('限时有效报价率 未提供 · 需求批次未给出，不补算')
    expect(text()).toContain('买家需求确认率 未提供')
    expect(text()).not.toContain('0/0')
    expect(text()).not.toMatch(/\d+(\.\d+)?%/)
    expect(text()).toContain('线索 1 · 证据 2 · 观察期已满 0 / 未满 1 · 买家确认 0 · 通过验证 0')
  })

  it('需求线索不可读：只报原因码，不给任何批次的报价率，也不写成未提供', async () => {
    open(capability(), workbench({ demand_leads: {
      ...demandLeads(QUOTE_2_5, SAMPLE_BATCH), state: 'unavailable', reason_code: 'demand_leads_unavailable', batches: [], quote_rate: null,
    } }))
    expect(await screen.findByText(/需求线索当前不可读：demand_leads_unavailable/)).toBeInTheDocument()
    expect(text()).not.toContain('2/5')
    expect(text()).not.toContain('报价期未满')
    expect(text()).not.toContain('限时有效报价率 未提供')
  })

  it('报价率不符合契约：运行时校验按 contract_mismatch 拒绝；缺字段与 null 放行', () => {
    // 页面夹具绕过了真实客户端，这里直接校验响应形状
    const check = (data: WorkbenchOverviewData) => () => decode(data, WORKBENCH_OVERVIEW_CHECK, 'overview')
    const broken = workbench({ demand_leads: { ...demandLeads(QUOTE_2_5, SAMPLE_BATCH), quote_rate: { ...QUOTE_2_5, numerator: '2' } } as unknown as DemandLeads })
    for (const key of ['confirmation_rate', 'contacted_confirmation_rate']) {
      const invalidRate = { [key]: { numerator: '5', denominator: 100, rate: 0.05 } }
      expect(check(workbench({ demand_leads: { ...demandLeads(), ...invalidRate } }))).toThrow(/响应不符合契约/)
      expect(check(workbench({ demand_leads: demandLeads(undefined, invalidRate) }))).toThrow(/响应不符合契约/)
    }
    expect(check(broken)).toThrow(/contract_mismatch|响应不符合契约/)
    expect(check(workbench({ demand_leads: demandLeads(QUOTE_2_5, SAMPLE_BATCH) }))).not.toThrow()
    expect(check(workbench({ demand_leads: demandLeads() }))).not.toThrow()
    expect(check(workbench({ demand_leads: demandLeads(null) }))).not.toThrow()
    // 只放行后加字段：原有必填字段缺失照旧拒绝
    const missingRequired: Partial<DemandLeads> = demandLeads(QUOTE_2_5, SAMPLE_BATCH)
    delete missingRequired.buyer_confirmed
    expect(check(workbench({ demand_leads: missingRequired as DemandLeads }))).toThrow(/响应不符合契约/)
  })

  it('演示模式：沿用演示概览，不读工作台概览，不出现需求批次报价率', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const overview = vi.fn()
    // 演示模式即使挂着已配置工作台的概览接口，也不取用
    ;(apiFor('demo') as { workbenchOverview?: WorkbenchOverviewApi }).workbenchOverview = { getOverview: overview }
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/今日新增/)).toBeInTheDocument()
    expect(screen.getAllByText('示例数据 · 模拟').length).toBeGreaterThan(0)
    expect(overview).not.toHaveBeenCalled()
    expect(text()).not.toContain('需求线索来源')
    expect(text()).not.toMatch(/限时有效报价率 \d+\/\d+/)
    expect(text()).not.toMatch(/\d+(\.\d+)?%/)
    expect(text()).toContain('演示数据不含成熟批次，买家需求确认率与限时有效报价率不在此展示。')
  })
})
