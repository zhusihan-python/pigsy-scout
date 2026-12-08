import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import {
  ANALYTICS_CHECKS,
  ApiError,
  analyticsOpportunitiesPath,
  analyticsProjectPath,
  analyticsScoutPath,
  formatAmount,
  formatSignedVariance,
  frozenScopeLabel,
  isoToBeijingInput,
  patchAnalyticsParams,
  readAnalyticsFilters,
  recomputeRate,
  varianceDirection,
  type AdminAnalyticsData,
  type AdminApi,
  type AnalyticsCenterApi,
  type Capability,
  type FrozenFilters,
  type Meta,
  type WorkbenchAnalyticsQuery,
} from './api'
import { toMetrics } from './api/real-view'
import { unconfiguredApi } from './api/unconfigured'
import { analyticsCapability, filterWorkbenchFixture, wireWorkbenchAnalytics } from './test/analytics-fixtures'
import { wireMetrics } from './test/real-fixtures'

// M8 数据分析专项测试：纯函数与运行时契约校验、转化与来源（A2/A5/A6 四阶段与来源质量）、
// Scout 效能（A1/A2 版本细分、运行与去重商机分列、跨 Scout 归属）、项目收益偏差（A4 混币种、多周期补货、同秒序号、缺失与不可比）、
// 独立加载与重试、演示/只读/未配置隔离、URL 筛选与回链、键盘与窄屏。全部基于内存合成夹具。

const FROZEN_META: Meta = { mode: 'real', as_of: '2026-12-07T02:00:00Z' }

type MutableApi = { manage?: AdminApi; analytics?: AnalyticsCenterApi }
const real = unconfiguredApi as unknown as MutableApi

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  delete real.manage
  delete real.analytics
})

function stubWorkbench(opts: {
  capability?: Capability | Error
  data?: AdminAnalyticsData | Error
  onQuery?: (query: WorkbenchAnalyticsQuery) => void
} = {}) {
  const capFn = vi.fn(async () => {
    if (opts.capability instanceof Error) throw opts.capability
    return opts.capability ?? analyticsCapability()
  })
  const getWorkbench = vi.fn(async (query: WorkbenchAnalyticsQuery) => {
    opts.onQuery?.(query)
    if (opts.data instanceof Error) throw opts.data
    return filterWorkbenchFixture(opts.data ?? wireWorkbenchAnalytics(), query)
  })
  real.manage = { capability: capFn } as unknown as AdminApi
  real.analytics = { getWorkbench }
  return { capFn, getWorkbench }
}

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const at = () => decodeURIComponent(screen.getByTestId('location').textContent ?? '')
  return { ...utils, at }
}

describe('M8 接缝纯函数 · 契约校验、筛选、复算与偏差方向', () => {
  it('URL 筛选读写：按适用维度分拆（含 version_id 与时间窗口），拒绝无效枚举并清除空值', () => {
    const parsed = readAnalyticsFilters(
      new URLSearchParams(
        'batch_id=synth-1&source=来源甲&config_version=cv-1&scout=scout-a&version_id=ver-a-v2&path_type=creator&data_class=simulated&currency=USD&scope=restock&window_from=2026-12-01T00:00:00Z&window_to=2026-12-08T08:00:00Z',
      ),
    )
    expect(parsed).toEqual({
      frozen: { batch_id: 'synth-1', source: '来源甲', config_version: 'cv-1' },
      workbench: {
        scout_id: 'scout-a',
        version_id: 'ver-a-v2',
        path_type: 'creator',
        data_class: 'simulated',
        currency: 'USD',
        scope: 'restock',
        window_from: '2026-12-01T00:00:00Z',
        window_to: '2026-12-08T08:00:00Z',
      },
    })

    const sanitized = readAnalyticsFilters(new URLSearchParams('path_type=bad&data_class=bad&scope=bad'))
    expect(sanitized.workbench).toEqual({
      scout_id: undefined,
      version_id: undefined,
      path_type: undefined,
      data_class: undefined,
      currency: undefined,
      scope: undefined,
      window_from: undefined,
      window_to: undefined,
    })

    const next = patchAnalyticsParams(new URLSearchParams('mode=real&batch_id=synth-1&currency=USD'), {
      batch_id: undefined,
      scope: 'primary',
    })
    expect(next.toString()).toBe('mode=real&currency=USD&scope=primary')
    expect(isoToBeijingInput('2026-12-01T00:00:00Z')).toBe('2026-12-01T08:00')
    expect(isoToBeijingInput('invalid')).toBe('')
  })

  it('比率复算：A6 合成样例、6 位四舍五入（1/3、5/90 与半途点）、真实错值、正分母 null 与零分母校验', () => {
    expect(recomputeRate({ numerator: 5, denominator: 100, rate: 0.05, state: 'ok' })).toMatchObject({
      noData: false,
      percent: '5.0%',
      summary: '5/100 = 5.0%',
      mismatch: false,
    })
    expect(recomputeRate({ numerator: 5, denominator: 10, rate: 0.5, state: 'ok' }).summary).toBe('5/10 = 50.0%')
    expect(recomputeRate({ numerator: 2, denominator: 5, rate: 0.4, state: 'ok' }).summary).toBe('2/5 = 40.0%')

    // metrics._rate 保留 6 位小数：1/3、5/90 与精确半途点（误差 0.5e-6 + 浮点表示误差）均不应误报
    expect(recomputeRate({ numerator: 1, denominator: 3, rate: 0.333333, state: 'ok' })).toMatchObject({
      noData: false,
      percent: '33.3%',
      summary: '1/3 = 33.3%',
      mismatch: false,
    })
    expect(recomputeRate({ numerator: 2, denominator: 3, rate: 0.666667, state: 'ok' }).mismatch).toBe(false)
    expect(recomputeRate({ numerator: 5, denominator: 90, rate: 0.055556, state: 'ok' }).mismatch).toBe(false)
    expect(recomputeRate({ numerator: 1, denominator: 2_000_000, rate: 0, state: 'ok' }).mismatch).toBe(false)
    expect(recomputeRate({ numerator: 1_999_999, denominator: 2_000_000, rate: 1, state: 'ok' }).mismatch).toBe(false)

    // 真实错值（含末位仅偏 1e-6 的 1/3 -> 0.333334 与 5/100 -> 0.050001）必须报不一致
    expect(recomputeRate({ numerator: 1, denominator: 3, rate: 0.333334, state: 'ok' }).mismatch).toBe(true)
    expect(recomputeRate({ numerator: 1, denominator: 3, rate: 0.333332, state: 'ok' }).mismatch).toBe(true)
    expect(recomputeRate({ numerator: 5, denominator: 100, rate: 0.050001, state: 'ok' }).mismatch).toBe(true)
    expect(recomputeRate({ numerator: 5, denominator: 100, rate: 0.8, state: 'ok' }).mismatch).toBe(true)

    // 分母为正且服务率为 null（或 state 错标 no_data）不能漏报
    expect(recomputeRate({ numerator: 1, denominator: 3, rate: null, state: 'ok' }).mismatch).toBe(true)
    expect(recomputeRate({ numerator: 1, denominator: 3, rate: 0.333333, state: 'no_data' }).mismatch).toBe(true)
    expect(recomputeRate({ numerator: 1, denominator: 3, rate: Number.NaN, state: 'ok' }).mismatch).toBe(true)

    // 零分母：合法时无百分号且不误报；带非 null 服务率或 state='ok' 必须报不一致
    const zero = recomputeRate({ numerator: 0, denominator: 0, rate: null, state: 'no_data' })
    expect(zero.noData).toBe(true)
    expect(zero.summary).toBe('0/0 · 暂无数据')
    expect(zero.summary).not.toContain('%')
    expect(zero.mismatch).toBe(false)
    expect(recomputeRate({ numerator: 0, denominator: 0, rate: 0, state: 'no_data' }).mismatch).toBe(true)
    expect(recomputeRate({ numerator: 0, denominator: 0, rate: null, state: 'ok' }).mismatch).toBe(true)
  })

  it('冻结报告作用域文案与工作台契约运行时校验（兼容多周期补货并拒绝异常形状）', () => {
    const view = toMetrics(
      wireMetrics({ applied_filters: { batch_id: 'synth-1', source: '合成来源甲', config_version: 'cv-1' } }),
    )
    expect(frozenScopeLabel(view.report!)).toBe('合成批次甲（synth-1） · 来源：合成来源甲 · 版本 cv-1')

    const valid = wireWorkbenchAnalytics()
    expect(ANALYTICS_CHECKS.workbench(valid, 'analytics')).toBeNull()
    expect(ANALYTICS_CHECKS.workbench({ ...valid, source_kind: 'frozen' }, 'analytics')).toContain('source_kind')
    expect(ANALYTICS_CHECKS.workbench({ ...valid, projects: { ...valid.projects, comparable: 'bad' } }, 'analytics')).toContain(
      'comparable',
    )
  })

  it('项目净收益偏差方向与未知不填零', () => {
    expect(varianceDirection(320)).toMatchObject({ kind: 'above', label: '高于预估' })
    expect(varianceDirection(-1200)).toMatchObject({ kind: 'below', label: '低于预估' })
    expect(varianceDirection(0)).toMatchObject({ kind: 'even', label: '与预估持平' })
    expect(varianceDirection(null)).toMatchObject({ kind: 'unknown', label: '无可比样本' })

    expect(formatSignedVariance(320, 'USD')).toBe('+USD 320')
    expect(formatSignedVariance(-1200, 'CNY')).toBe('-CNY 1,200')
    expect(formatSignedVariance(0, 'USD')).toBe('USD 0')
    expect(formatSignedVariance(null, 'USD')).toBe('未知（不填零）')
    expect(formatAmount(null, 'CNY')).toBe('未知（不填零）')
  })

  it('回链构造保留真实模式并编码标识', () => {
    expect(analyticsOpportunitiesPath('real', { batch_id: 'synth-1', status: 'verified' })).toBe(
      '/opportunities?batch_id=synth-1&status=verified&mode=real',
    )
    expect(analyticsOpportunitiesPath('real', { scout_id: 'scout-a' })).toBe('/opportunities?scout=scout-a&mode=real')
    expect(analyticsScoutPath('real', 'scout/a')).toBe('/scouts/scout%2Fa?mode=real')
    expect(analyticsProjectPath('real', 'prj-1')).toBe('/projects/prj-1?mode=real')
  })
})

describe('M8 数据分析 · 三块完整展示、多周期补货与回链核对', () => {
  it('同时展示四阶段转化与来源（保留 M3 表）、Scout 版本效能、项目多周期补货收益且无 React 重复 key 警告', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    stubWorkbench()

    open('/app/analytics?mode=real')

    // 块 1：转化与来源（四阶段 + 来源质量 + 商机回链）
    const conversion = (await screen.findByRole('heading', { name: '转化与来源' })).closest('section')!
    const stages = within(conversion).getByRole('list', { name: '转化阶段' })
    expect(within(stages).getAllByRole('listitem')).toHaveLength(4)
    expect(within(stages).getByText(/买家需求确认率 5\/100 = 5.0%/)).toBeInTheDocument()
    expect(within(stages).getByText(/已联系确认率 5\/10 = 50.0%/)).toBeInTheDocument()
    expect(within(stages).getByText(/限时有效报价覆盖 4\/5 = 80.0%/)).toBeInTheDocument()
    expect(within(stages).getByText(/限时有效报价率 2\/5 = 40.0%/)).toBeInTheDocument()
    expect(within(stages).getByText(/观察期已满（成熟分母）100 · 观察期未满（未成熟）2/)).toBeInTheDocument()
    expect(within(stages).getAllByText(/超期才推进 1 · 只有报价 1/).length).toBeGreaterThan(0)
    expect(within(conversion).getByRole('link', { name: /核对已确认商机/ })).toHaveAttribute(
      'href',
      '/app/opportunities?status=verified&mode=real',
    )
    expect(within(conversion).getByRole('link', { name: '核对冻结商机 synth-1-aaaaaaaaaaaa' })).toHaveAttribute(
      'href',
      '/app/opportunities?selected=synth-1-aaaaaaaaaaaa&mode=real',
    )

    // 保留 M3 核心指标表与口径说明
    expect(await screen.findByRole('heading', { name: '按配置版本' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '口径' })).toBeInTheDocument()

    // 工作台横幅与页头回放标识（不把隔离回放写成真实运营）
    const wbBanner = await screen.findByText(/工作台来源：回放工作台 · 隔离测试/)
    expect(wbBanner.closest('[data-workbench-origin]')).toHaveAttribute('data-workbench-origin', 'replay')
    expect(screen.getByText(/不替代冻结批次的买家需求确认率与限时有效报价率/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '管理工作台', pressed: true })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '真实数据' })).not.toBeInTheDocument()

    // 块 2：Scout 效能（区分运行次数与去重商机数 + 多版本子行 + 跨 Scout 共有 + 回链）
    const scouts = (await screen.findByRole('heading', { name: 'Scout 效能' })).closest('section')!
    expect(within(scouts).getByText('5 次')).toBeInTheDocument()
    expect(within(scouts).getByText('4 条')).toBeInTheDocument()
    expect(within(scouts).getByText(/↳ scout-a-v2/)).toBeInTheDocument()
    expect(within(scouts).getByText(/↳ scout-a-v1/)).toBeInTheDocument()
    expect(within(scouts).getAllByText(/跨 Scout 共有 1 条/).length).toBeGreaterThan(0)
    expect(within(scouts).getAllByRole('link', { name: /采购回放探测 A/ })[0]).toHaveAttribute('href', '/app/scouts/scout-a?mode=real')
    expect(within(scouts).getAllByRole('link', { name: /该 Scout 商机/ })[0]).toHaveAttribute(
      'href',
      '/app/opportunities?scout=scout-a&mode=real',
    )
    expect(within(scouts).getAllByRole('link', { name: '核对商机 wbop-a-101' })[0]).toHaveAttribute(
      'href',
      '/app/opportunities?selected=wbop-a-101&mode=real',
    )

    // 块 3：项目收益（混币种分列、同项目补货多周期分列、正负持平方向、同秒序号、缺失与不可比单列不填零）
    const projects = (await screen.findByRole('heading', { name: '项目收益' })).closest('section')!
    expect(within(projects).getByText(/多币种分列：CNY \/ USD/)).toBeInTheDocument()
    expect(within(projects).getByText('USD · 单批交付 · 首批/整批')).toBeInTheDocument()
    expect(within(projects).getByText('USD · 首批定制 · 补货第1批 · 补货')).toBeInTheDocument()
    expect(within(projects).getByText('USD · 首批定制 · 补货第2批 · 补货')).toBeInTheDocument()
    expect(within(projects).getByText('CNY · 首批周期 · 首批/整批')).toBeInTheDocument()
    expect(within(projects).getAllByText('高于预估').length).toBeGreaterThan(0)
    expect(within(projects).getAllByText('与预估持平').length).toBeGreaterThan(0)
    expect(within(projects).getAllByText('低于预估').length).toBeGreaterThan(0)
    expect(within(projects).getAllByText('+USD 320').length).toBeGreaterThan(0)
    expect(within(projects).getAllByText('+USD 150').length).toBeGreaterThan(0)
    expect(within(projects).getAllByText('-CNY 1,200').length).toBeGreaterThan(0)
    expect(within(projects).getAllByText(/序号 #2/).length).toBeGreaterThan(0)
    expect(within(projects).getAllByText(/序号 #3/).length).toBeGreaterThan(0)

    // 同一项目（prj-00000000000000000002）两个补货周期同时渲染在可比明细中
    const projectCards = within(projects).getByRole('list', { name: '可比项目明细卡片' })
    expect(within(projectCards).getAllByRole('listitem')).toHaveLength(4)
    expect(within(projectCards).getByText(/首批定制 · 补货第1批/)).toBeInTheDocument()
    expect(within(projectCards).getByText(/首批定制 · 补货第2批/)).toBeInTheDocument()

    // 缺失实际与不可比项目单列且未知不填零
    const missingList = within(projects).getByRole('list', { name: '缺失实际记录项目' })
    expect(within(missingList).getByText('尚未登记收支的实施项目')).toBeInTheDocument()
    expect(within(missingList).getByText(/实际净收益：未知（不填零）/)).toBeInTheDocument()
    expect(within(missingList).getByText(/not_delivered_yet/)).toBeInTheDocument()
    expect(within(missingList).getByRole('link', { name: /前往项目核对/ })).toHaveAttribute(
      'href',
      '/app/projects/prj-00000000000000000004?mode=real',
    )

    const incomparableList = within(projects).getByRole('list', { name: '不可比项目' })
    expect(within(incomparableList).getByText('基准指纹异常的归档项目')).toBeInTheDocument()
    expect(within(incomparableList).getByText(/baseline_integrity_failed/)).toBeInTheDocument()
    expect(within(incomparableList).getByText(/冻结预估：未知（不填零）/)).toBeInTheDocument()

    // 零 React key 重复警告
    const keyWarnings = errorSpy.mock.calls.filter((args) => args.some((a) => typeof a === 'string' && a.includes('same key')))
    expect(keyWarnings).toHaveLength(0)
  })
})

describe('M8 数据分析 · 两类数据独立加载与重试、不串库', () => {
  it('冻结报告失败时工作台分析照常展示，冻结报告可独立重试恢复', async () => {
    const user = userEvent.setup()
    const metricsSpy = vi
      .spyOn(unconfiguredApi, 'getMetrics')
      .mockRejectedValue(new ApiError('real_not_configured', '未提供真实数据配置', 503, 'req-frozen-1'))
    stubWorkbench()

    open('/app/analytics?mode=real')

    const frozenRegion = screen.getByLabelText('冻结报告区域')
    const alert = await within(frozenRegion).findByRole('alert', {}, { timeout: 4000 })
    expect(within(alert).getByText(/未提供真实数据配置/)).toBeInTheDocument()
    expect(within(alert).getByText(/code=real_not_configured/)).toBeInTheDocument()

    const workbenchRegion = screen.getByLabelText('工作台分析区域')
    expect(await within(workbenchRegion).findByRole('heading', { name: 'Scout 效能' })).toBeInTheDocument()
    expect(within(workbenchRegion).getByRole('heading', { name: '项目收益' })).toBeInTheDocument()

    metricsSpy.mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    const callsBeforeRetry = metricsSpy.mock.calls.length
    await user.click(within(alert).getByRole('button', { name: /重试/ }))
    expect(await within(frozenRegion).findByRole('heading', { name: '转化与来源' })).toBeInTheDocument()
    expect(metricsSpy.mock.calls.length).toBeGreaterThan(callsBeforeRetry)
  })

  it('工作台分析失败时冻结报告照常展示，支持重试并在带筛选报错时可一键清除筛选恢复', async () => {
    const user = userEvent.setup()
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    const { getWorkbench } = stubWorkbench()
    getWorkbench.mockRejectedValue(new ApiError('scout_unknown', '指定的 Scout 不存在', 422, 'req-wb-422'))

    const { at } = open('/app/analytics?mode=real&scout=missing-scout')

    const frozenRegion = screen.getByLabelText('冻结报告区域')
    expect(await within(frozenRegion).findByRole('heading', { name: '转化与来源' })).toBeInTheDocument()

    const workbenchRegion = screen.getByLabelText('工作台分析区域')
    const alert = await within(workbenchRegion).findByRole('alert', {}, { timeout: 4000 })
    expect(within(alert).getByText(/指定的 Scout 不存在/)).toBeInTheDocument()
    expect(within(alert).getByText(/code=scout_unknown/)).toBeInTheDocument()

    getWorkbench.mockImplementation(async (query) => filterWorkbenchFixture(wireWorkbenchAnalytics(), query))
    await user.click(within(workbenchRegion).getByRole('button', { name: '清除工作台筛选' }))
    expect(await within(workbenchRegion).findByRole('heading', { name: 'Scout 效能' })).toBeInTheDocument()
    expect(at()).not.toContain('scout=')
  })

  it('只读/未开放管理实例：不发工作台请求、展示服务端原因，冻结报告仍独立可用', async () => {
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    const { getWorkbench } = stubWorkbench({
      capability: analyticsCapability({
        write_enabled: false,
        csrf_token: null,
        replay_only: null,
        reason_code: 'admin_not_configured',
        reason: '未配置管理工作台（需 --admin-config）',
      }),
    })

    open('/app/analytics?mode=real')

    expect(await screen.findByRole('heading', { name: '转化与来源' })).toBeInTheDocument()
    const workbenchRegion = screen.getByLabelText('工作台分析区域')
    const note = await within(workbenchRegion).findByRole('note')
    expect(note).toHaveAttribute('data-readonly', 'true')
    expect(within(note).getByText(/admin_not_configured：未配置管理工作台/)).toBeInTheDocument()
    expect(getWorkbench).not.toHaveBeenCalled()
  })

  it('能力发现失败不影响冻结报告，且可独立重试', async () => {
    const user = userEvent.setup()
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    const { capFn } = stubWorkbench()
    capFn.mockRejectedValue(new ApiError('network', '能力服务暂不可达'))

    open('/app/analytics?mode=real')

    expect(await screen.findByRole('heading', { name: '转化与来源' })).toBeInTheDocument()
    const wbRegion = screen.getByLabelText('工作台分析区域')
    const alert = await within(wbRegion).findByRole('alert', {}, { timeout: 4000 })
    expect(within(alert).getByText(/工作台能力读取失败/)).toBeInTheDocument()

    capFn.mockResolvedValue(analyticsCapability())
    await user.click(within(alert).getByRole('button', { name: /重试/ }))
    expect(await within(wbRegion).findByRole('heading', { name: 'Scout 效能' })).toBeInTheDocument()
  })

  it('演示模式严格隔离：不展示示例数字，不发冻结或工作台请求', async () => {
    const metricsSpy = vi.spyOn(unconfiguredApi, 'getMetrics')
    const { getWorkbench } = stubWorkbench()

    open('/app/analytics')

    expect(await screen.findByText(/演示数据不含成熟批次/)).toBeInTheDocument()
    expect(screen.getByText('演示数据不含工作台分析')).toBeInTheDocument()
    expect(screen.queryByText(/5\/100/)).not.toBeInTheDocument()
    expect(screen.queryByText(/工业夹具首批采购项目/)).not.toBeInTheDocument()
    expect(metricsSpy).not.toHaveBeenCalled()
    expect(getWorkbench).not.toHaveBeenCalled()
  })
})

describe('M8 数据分析 · URL 筛选持久化、键盘与窄屏', () => {
  it('冻结组合筛选传给 /metrics、工作台含版本/币种/口径筛选写入 URL、切回演示清理真实专用参数', async () => {
    const user = userEvent.setup()
    const metricsSpy = vi.spyOn(unconfiguredApi, 'getMetrics').mockImplementation(async (_signal, query?: FrozenFilters) => ({
      data: toMetrics(
        wireMetrics({
          applied_filters: {
            batch_id: query?.batch_id ?? null,
            source: query?.source ?? null,
            config_version: query?.config_version ?? null,
          },
        }),
      ),
      meta: FROZEN_META,
    }))
    const { getWorkbench } = stubWorkbench()

    const { at } = open('/app/analytics?mode=real&batch_id=synth-1&currency=CNY')

    // 深链初值立即还原并传给两个独立接口
    const batchSelect = await screen.findByLabelText('按冻结批次筛选')
    expect(batchSelect).toHaveValue('synth-1')
    const currencySelect = await screen.findByLabelText('按项目币种筛选')
    expect(currencySelect).toHaveValue('CNY')
    await waitFor(() =>
      expect(metricsSpy).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ batch_id: 'synth-1' })),
    )
    await waitFor(() =>
      expect(getWorkbench).toHaveBeenCalledWith(expect.objectContaining({ currency: 'CNY' }), expect.anything()),
    )

    // 仅保留 CNY 组，不出现 USD 组
    const projects = screen.getByRole('heading', { name: '项目收益' }).closest('section')!
    expect(within(projects).getByText('CNY · 首批周期 · 首批/整批')).toBeInTheDocument()
    expect(within(projects).queryByText('USD · 单批交付 · 首批/整批')).not.toBeInTheDocument()

    // 同时选来源与配置版本：交给后端按去重线索重算
    await user.selectOptions(screen.getByLabelText('按来源筛选'), '合成来源甲')
    await user.selectOptions(screen.getByLabelText('按配置版本筛选'), 'cv-1')
    expect(at()).toContain('source=合成来源甲')
    expect(at()).toContain('config_version=cv-1')
    await waitFor(() =>
      expect(metricsSpy).toHaveBeenLastCalledWith(
        expect.anything(),
        { batch_id: 'synth-1', source: '合成来源甲', config_version: 'cv-1' },
      ),
    )

    // 清除冻结筛选
    await user.click(screen.getByRole('button', { name: /清除冻结筛选/ }))
    expect(at()).not.toContain('batch_id=')
    expect(at()).not.toContain('source=')
    expect(at()).not.toContain('config_version=')

    // 切换 Scout、版本与收益口径，换 Scout 时自动清除不属于新 Scout 的 version_id
    await user.selectOptions(screen.getByLabelText('按 Scout 筛选'), 'scout-a')
    await user.selectOptions(screen.getByLabelText('按 Scout 版本筛选'), 'ver-a-v2')
    await user.selectOptions(screen.getByLabelText('按收益口径筛选'), 'restock')
    expect(at()).toContain('scout=scout-a')
    expect(at()).toContain('version_id=ver-a-v2')
    expect(at()).toContain('scope=restock')
    await waitFor(() =>
      expect(getWorkbench).toHaveBeenLastCalledWith(
        expect.objectContaining({ scout_id: 'scout-a', version_id: 'ver-a-v2', scope: 'restock', currency: 'CNY' }),
        expect.anything(),
      ),
    )

    await user.selectOptions(screen.getByLabelText('按 Scout 筛选'), 'scout-b')
    expect(at()).toContain('scout=scout-b')
    expect(at()).not.toContain('version_id=')

    // 切回演示模式：清理全部真实专用分析参数，不污染演示地址
    await user.click(screen.getByRole('button', { name: '演示数据' }))
    await waitFor(() => expect(at()).toBe('/analytics'))
  })

  it('项目收益无可比样本时明确标示无可比样本与未知（不填零），且独立管理工作台展示正确来源', async () => {
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    const base = wireWorkbenchAnalytics()
    const noComparable: AdminAnalyticsData = {
      ...base,
      replay_only: false,
      filter_options: { ...base.filter_options, data_classes: ['operational'] },
      projects: {
        ...base.projects,
        summary: { ...base.projects.summary, comparable_samples: 0, group_count: 1, currencies: ['USD'], mixed_currencies: false },
        comparable: [],
        groups: [
          {
            data_class: 'operational',
            currency: 'USD',
            period: '单批交付',
            scope: 'primary',
            scope_label: '首批/整批',
            state: 'no_data',
            comparable_samples: 0,
            missing_actual_count: 1,
            incomparable_count: 0,
            estimated_net_total: null,
            actual_net_total: null,
            net_variance_total: null,
            average_net_variance: null,
            direction: null,
            estimated_revenue_total: null,
            actual_revenue_total: null,
            revenue_variance_total: null,
            estimated_total_cost_total: null,
            actual_total_cost_total: null,
            total_cost_variance_total: null,
            above_estimate_count: 0,
            below_estimate_count: 0,
            on_estimate_count: 0,
            project_ids: [],
          },
        ],
      },
    }
    stubWorkbench({
      capability: analyticsCapability({ replay_only: false }),
      data: noComparable,
    })

    open('/app/analytics?mode=real')

    const wbBanner = await screen.findByText(/工作台来源：独立管理工作台（运营数据）/)
    expect(wbBanner.closest('[data-workbench-origin]')).toHaveAttribute('data-workbench-origin', 'workbench')
    const projects = screen.getByRole('heading', { name: '项目收益' }).closest('section')!
    expect(within(projects).getByText('无可比样本')).toBeInTheDocument()
    expect(within(projects).getByText('当前范围无可比项目样本')).toBeInTheDocument()
    expect(within(projects).getAllByText('未知（不填零）').length).toBeGreaterThanOrEqual(3)
  })

  it('键盘与窄屏：区块导航可聚焦，桌面表与窄屏卡片数据同源', async () => {
    const user = userEvent.setup()
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wireMetrics()), meta: FROZEN_META })
    stubWorkbench()

    open('/app/analytics?mode=real')

    const nav = await screen.findByRole('navigation', { name: '分析区块' })
    const links = within(nav).getAllByRole('link')
    expect(links.map((el) => el.getAttribute('href'))).toEqual([
      '#section-conversion',
      '#section-scouts',
      '#section-projects',
      '#section-m3-metrics',
      '#an-def',
    ])
    links[0]!.focus()
    expect(links[0]).toHaveFocus()
    await user.tab()
    expect(links[1]).toHaveFocus()

    const scoutCards = await screen.findByRole('list', { name: 'Scout 效能卡片列表' })
    expect(scoutCards.children).toHaveLength(2)
    expect(within(scoutCards).getByRole('list', { name: '采购回放探测 A 版本明细' }).children).toHaveLength(2)
    expect(within(scoutCards).getByRole('link', { name: /采购回放探测 A/ })).toHaveAttribute('href', '/app/scouts/scout-a?mode=real')

    const projectCards = screen.getByRole('list', { name: '可比项目明细卡片' })
    expect(within(projectCards).getAllByRole('listitem')).toHaveLength(4)
    expect(within(projectCards).getByRole('link', { name: /工业夹具首批采购项目/ })).toHaveAttribute(
      'href',
      '/app/projects/prj-00000000000000000001?mode=real',
    )
  })

  it('分析页与 M3 指标表统一按 6 位四舍五入校验：1/3 与 5/90 不误报，真实错值、正分母 null 与异常零分母必报', async () => {
    // 1) 合法 6 位四舍五入（1/3 -> 0.333333、5/90 -> 0.055556）与合法零分母：分析页与 M3 均不误报
    const rounded = wireMetrics()
    rounded.total.confirmation = { numerator: 1, denominator: 3, rate: 0.333333, state: 'ok' }
    rounded.by_source[0]!.confirmation = { numerator: 5, denominator: 90, rate: 0.055556, state: 'ok' }
    rounded.batches[0]!.by_source[0]!.confirmation = { numerator: 5, denominator: 90, rate: 0.055556, state: 'ok' }
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(rounded), meta: FROZEN_META })
    stubWorkbench()

    open('/app/analytics?mode=real')
    expect(await screen.findByText(/买家需求确认率 1\/3 = 33\.3%/)).toBeInTheDocument()
    expect(screen.getAllByText('5/90 = 5.6%').length).toBeGreaterThan(0)
    expect(screen.queryByText('与服务比率不一致')).not.toBeInTheDocument()
    expect(screen.queryByText('服务比率与复算偏差')).not.toBeInTheDocument()
    cleanup()

    // 2) 真实错值（1/3 报 0.333334，偏差 6.67e-7 > 0.5e-6 + 1e-12）：分析页与 M3 均报不一致
    const wrongRate = wireMetrics()
    wrongRate.total.confirmation = { numerator: 1, denominator: 3, rate: 0.333334, state: 'ok' }
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(wrongRate), meta: FROZEN_META })
    stubWorkbench()

    open('/app/analytics?mode=real')
    expect(await screen.findByText('与服务比率不一致')).toBeInTheDocument()
    expect(screen.getByText('服务比率与复算偏差')).toBeInTheDocument()
    cleanup()

    // 3) 分母为正且服务率为 null（state='ok'）：分析页与 M3 均不能漏报
    const nullRate = wireMetrics()
    nullRate.total.confirmation = { numerator: 1, denominator: 3, rate: null, state: 'ok' }
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(nullRate), meta: FROZEN_META })
    stubWorkbench()

    open('/app/analytics?mode=real')
    expect(await screen.findByText('与服务比率不一致')).toBeInTheDocument()
    expect(screen.getByText('服务比率与复算偏差')).toBeInTheDocument()
    cleanup()

    // 4) 零分母却给出非 null 服务率（0）：分析页与 M3 均必须报不一致
    const badZero = wireMetrics()
    badZero.total.confirmation = { numerator: 0, denominator: 0, rate: 0, state: 'no_data' }
    vi.spyOn(unconfiguredApi, 'getMetrics').mockResolvedValue({ data: toMetrics(badZero), meta: FROZEN_META })
    stubWorkbench()

    open('/app/analytics?mode=real')
    expect(await screen.findByText('与服务比率不一致')).toBeInTheDocument()
    expect(screen.getByText('服务比率与复算偏差')).toBeInTheDocument()
  })
})
