import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { ApiError, apiFor, type AdminApi, type Capability, type Meta, type WorkbenchOverviewApi, type WorkbenchOverviewData } from './api'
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
  demand_leads: {
    state: 'ok',
    reason_code: null,
    batches: [{
      batch_id: 'syn-batch', title: '合成需求批次', leads: 1, evidence: 2, matured: 0, immatured: 1,
      buyer_confirmed: 0, validated: 0, observation_end_utc: '2026-12-23T16:00:00Z',
    }],
    leads: 1,
    evidence: 2,
    matured: 0,
    immatured: 1,
    buyer_confirmed: 0,
    validated: 0,
  },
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
