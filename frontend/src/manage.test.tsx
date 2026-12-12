import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { act, renderHook } from '@testing-library/react'
import { useDueWake } from './hooks'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { adminBadgeName } from './api/manage'
import { toScouts } from './api/real-view'
import { ApiError, runsRefetchInterval, type AdminApi, type AdminRunDetail, type Envelope } from './api'
import { wireScouts } from '@/test/real-fixtures'
import { duePolling, useAdminDetail, useAdminMutation } from './hooks'
import { unconfiguredApi } from './api/unconfigured'
import type { components } from './api/schema.d.ts'

// M4 探测管理交互测试：全部为合成夹具（本文件内构造，形状对齐 api/openapi.json 的 admin 投影），
// 不含真实、演示或回放数据。管理桩由测试注入 unconfiguredApi.manage；生产 mock 构建没有 manage 客户端。
type S<T extends keyof components['schemas']> = components['schemas'][T]
const meta = { mode: 'admin' as const, as_of: '2026-12-07T06:00:00Z' }
const env = <T,>(data: T): Envelope<T> => ({ data, meta })

const capabilityOk: S<'Capability'> = {
  write_enabled: true, reason_code: null, reason: null, csrf_token: 'tk-1', replay_only: true, frozen_report: true,
  scheduler: { automatic: true, interval_seconds: 30, state: 'running', last_tick_at: '2026-12-07T05:59:30Z', last_error: null },
  scouts: 3,
}
const capabilityNo: S<'Capability'> = { ...capabilityOk, write_enabled: false, reason_code: 'admin_not_configured', reason: '管理未配置（只读实例）', csrf_token: null, scouts: null }

const screening = { title_keywords: '锯,钻', exclude_keywords: '锂电', min_amount: 500, creator_auth_gate: false }
const versionV2: S<'VersionView'> = { version_id: 'v2', version_num: 2, version_tag: 'ops-初版', change_note: '初始创建', created_at: '2026-12-01T03:00:00Z', run_count: 1, config: { source: { source_id: 'creator-operator-file' }, screening: { ...screening }, coarse: { coarse_pass_min: 0.5 } } }
const versionV3: S<'VersionView'> = { version_id: 'v3', version_num: 3, version_tag: '', change_note: '调整关键词与金额下限', created_at: '2026-12-06T03:00:00Z', run_count: 2, config: { source: { source_id: 'find-tender-replay' }, screening: { ...screening }, coarse: { coarse_pass_min: 0.6 } } }

const scheduleView: S<'ScheduleView'> = {
  scout_id: 'sc-a', version_id: 'v3', enabled: true, timezone: 'Asia/Shanghai', frequency: 'daily', interval_minutes: null,
  daily_at: '09:30', budget_requests: 20, page_size: 100, next_run_at: '2026-12-08T01:30:00Z', state: 'idle', updated_at: '2026-12-07T02:00:00Z', updated_by: 'ops',
}

const runR9: S<'CollectionRunSummary'> = { run_id: 'r9', scout_id: 'sc-a', version_id: 'v3', version_tag: '', kind: 'collection', trigger_kind: 'manual', origin_trigger: null, retry_of_run_id: 'r7', status: 'failed', created_at: '2026-12-07T01:00:00Z', started_at: '2026-12-07T01:00:01Z', finished_at: '2026-12-07T01:04:00Z', item_count: 0, error: '来源超限，1 步失败（已脱敏）' }
const runR7: S<'CollectionRunSummary'> = { ...runR9, run_id: 'r7', trigger_kind: 'scheduled', retry_of_run_id: null, status: 'succeeded', error: null, item_count: 8, started_at: '2026-12-06T01:00:01Z', finished_at: '2026-12-06T01:03:00Z', created_at: '2026-12-06T01:00:00Z' }
const runR10: S<'CollectionRunSummary'> = { ...runR9, run_id: 'r10', retry_of_run_id: null, status: 'queued', error: null, started_at: null, finished_at: null }
const itemsA: S<'AdminScoutItem'> = {
  scout_id: 'sc-a', name: '合成采购探测', path_type: 'procurement', scout_status: 'enabled', version: { version_id: 'v3', version_num: 3, version_tag: '' },
  config_enabled: true, schedule_enabled: true, schedule_state: 'idle', running: false, next_run_at: '2026-12-08T01:00:00Z',
  last_run: runR9, last_run_status: 'failed', discovered_count: 4,
}
const itemsB: S<'AdminScoutItem'> = { ...itemsA, scout_id: 'sc-b', name: '合成博主探测', path_type: 'creator', scout_status: 'draft', version: { version_id: 'v1', version_num: 1, version_tag: '' }, config_enabled: false, schedule_enabled: false, schedule_state: null, running: false, next_run_at: null, last_run: null, last_run_status: 'unknown', discovered_count: 0 }
const itemsC: S<'AdminScoutItem'> = { ...itemsA, scout_id: 'sc-c', name: '合成运行中探测', scout_status: 'enabled', running: true, schedule_state: 'running', last_run: runR10, last_run_status: 'queued' }
const detailOf = (id: string): S<'AdminScoutDetail'> => ({
  ...(id === 'sc-b' ? itemsB : id === 'sc-c' ? itemsC : itemsA),
  versions: [versionV3, versionV2],
  active_version_id: 'v3',
  schedule: id === 'sc-b' ? null : scheduleView,
})

const runsData: S<'RunsData'> = { total_recent: 3, items: [runR9, runR7, runR10] }
const incR5: S<'ScheduleRunSummary'> = { run_id: 'sch-5', scout_id: 'sc-a', version_id: 'v3', kind: 'increment', trigger_kind: 'scheduled', retry_of: null, planned_for: '2026-12-07T01:30:00Z', started_at: '2026-12-07T01:30:00Z', finished_at: '2026-12-07T01:30:01Z', status: 'blocked', requests: 0, note: '回放模式不执行定时增量', failure: { failed_steps: 0, sources: [] } }
const scheduleRunsData: S<'ScheduleRunsData'> = { items: [incR5] }

const collectionDetailR7: S<'CollectionRunDetail'> = {
  ...runR7, connector: 'find-tender-replay', data_class: 'operational', window_mode: 'replay', window_from: '2026-11-30T08:00:00', window_to: '2026-11-30T09:00:00',
  evaluated_at: '2026-12-06T01:00:00Z', evaluated_at_mode: 'auto', observed_at: '2026-12-06T01:00:00Z', input_ref: 'fixtures/fts.json', evidence_count: 6,
  auth_status: 'authorized', auth_reason: null,
}
const incrementDetailR5: S<'ScheduleRunDetail'> = { ...incR5, steps: [
  { step_id: 1, source: '合成来源甲', video_id: '', status: 'blocked', cursor_before: '', cursor_after: '', requests: 0, new_comments: 0, late_comments: 0, at: '2026-12-07T01:30:00Z', message: '回放模式不执行定时增量' },
] }
const runDetailFor = (runId: string): AdminRunDetail => (runId.startsWith('sch') ? incrementDetailR5 : collectionDetailR7)
const itemsData: S<'RunItemsData'> = {
  run_id: 'r7', total: 2,
  items: [
    { item_key: 'ocid-1-lot-1', title: '合成公告一（标题）', status: 'passed', final_outcome: 'new_lead', profile_only: false, evidence_count: 3 },
    { item_key: 'ocid-2-lot-1', title: '合成公告二（标题）', status: 'rejected', final_outcome: 'duplicate', profile_only: true, evidence_count: 1 },
  ],
}

/** 合成管理桩工厂：每个测试一份全新实现，避免跨用例的实现残留与 restoreAllMocks 清空 */
let stub: AdminApi
const makeStub = (): AdminApi => ({
  capability: vi.fn(async () => capabilityOk),
  list: vi.fn(async () => env({ total: 3, enabled: 2, schedule_enabled: 1, items: [itemsA, itemsB, itemsC] })),
  detail: vi.fn(async (id: string) => env(detailOf(id))),
  create: vi.fn(async () => env({ ...detailOf('sc-new'), scout_id: 'sc-new' })),
  edit: vi.fn(async () => env(detailOf('sc-a'))),
  setStatus: vi.fn(async () => env(detailOf('sc-a'))),
  saveSchedule: vi.fn(async () => env(scheduleView)),
  pauseSchedule: vi.fn(async () => env({ ...scheduleView, enabled: false, state: 'paused', next_run_at: '' })),
  resumeSchedule: vi.fn(async () => env({ ...scheduleView, enabled: true })),
  runs: vi.fn(async () => env(runsData)),
  scheduleRuns: vi.fn(async () => env(scheduleRunsData)),
  runDetail: vi.fn(async (runId: string) => env(runDetailFor(runId))),
  runItems: vi.fn(async () => env(itemsData)),
  runNow: vi.fn(async (_id: string, _key: string) => env({ ...collectionDetailR7, run_id: 'r11', status: 'queued' })),
  retryRun: vi.fn(async (runId: string, _key: string) => env({ ...runDetailFor(runId), run_id: runId, status: 'queued' })),
})
type WithManage = { manage?: AdminApi }

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { client, at: () => decodeURIComponent(screen.getByTestId('location').textContent ?? '') }
}

beforeEach(() => {
  stub = makeStub()
  ;(unconfiguredApi as WithManage).manage = stub
  localStorage.clear()
})
afterEach(() => {
  delete (unconfiguredApi as WithManage).manage
  vi.restoreAllMocks()
})

/** 页面上可能同时有多个 alert（页级错误卡与行内错误卡并行渲染）；按目标文本定位 */
const alertFor = async (text: string | RegExp): Promise<HTMLElement> => {
  const boxes = await screen.findAllByRole('alert', {}, { timeout: 4000 })
  return boxes.find((box) => within(box).queryByText(text) !== null) ?? boxes[0]!
}
/** 多表页面（版本 / 采集 / 增量 / 条目）：先等包含目标文本的表出现再取行 */
const tableRow = async (name: string): Promise<HTMLElement> => {
  const table = await waitFor(
    () => {
      const found = screen
        .getAllByRole('table')
        .find((t) => t.textContent.includes(name))
      if (!found) throw new Error(`no table containing ${name}`)
      return found
    },
    { timeout: 4000 },
  )
  return within(table).getByText(name).closest('tr')!
}

describe('M4 探测管理 · 模式隔离与授权门控', () => {
  it('演示模式 /scouts 保持 M3 只读提示，不出现管理操作', async () => {
    open('/app/scouts')
    expect(await screen.findByText('演示数据不提供 Scout 运行状态')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '新建探测' })).not.toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(stub.capability).not.toHaveBeenCalled()
  })

  it('演示模式深链详情只显示解释，不调用管理接口', async () => {
    open('/app/scouts/sc-a')
    expect(await screen.findByText('演示数据不提供探测管理')).toBeInTheDocument()
    expect(stub.capability).not.toHaveBeenCalled()
  })

  it('未授权（admin_not_configured）：不发管理列表，保留 M3 只读表与权限说明，不用演示顶替', async () => {
    const getScouts = vi.fn(async () => ({ data: toScouts(wireScouts()), meta: { mode: 'real' as const, as_of: '2026-12-07T06:00:00Z' } }))
    const original = unconfiguredApi.getScouts
    unconfiguredApi.getScouts = getScouts
    try {
      vi.mocked(stub.capability).mockResolvedValue(capabilityNo)
      open('/app/scouts?mode=real')
      const box = await screen.findByRole('alert')
      expect(within(box).getByText(/服务未开放探测管理写入/)).toBeInTheDocument()
      expect(within(box).getByText(/管理未配置（只读实例）/)).toBeInTheDocument()
      // M3 只读表回退：真实数据可用时照常渲染（合计口径是 M3 的「配置启用 / 共 N 个」）
      await screen.findByText(/配置启用 1 \/ 共 3 个/)
      expect(within(screen.getByRole('table')).getByText('合成探测 A')).toBeInTheDocument()
      expect(stub.list).not.toHaveBeenCalled() // 管理列表不发
      expect(screen.queryByText(/共 3 个探测 · Scout 启用 2/)).not.toBeInTheDocument() // 管理视图不出现
      expect(getScouts).toHaveBeenCalled()
      expect(stub.capability).toHaveBeenCalledTimes(1)
    } finally {
      unconfiguredApi.getScouts = original
    }
  })

  it('旧 API 无管理端点（capability 404）：给出说明与 M3 只读表，管理列表与写入口不出现', async () => {
    const getScouts = vi.fn(async () => ({ data: toScouts(wireScouts()), meta: { mode: 'real' as const, as_of: '2026-12-07T06:00:00Z' } }))
    const original = unconfiguredApi.getScouts
    unconfiguredApi.getScouts = getScouts
    try {
      vi.mocked(stub.capability).mockRejectedValue(new ApiError('http_404', '接口不存在', 404, 'req-404'))
      open('/app/scouts?mode=real')
      // capability retry:1 有退避，错误要 ~1s 后才落定
      const box = await alertFor(/管理接口不可用/)
      expect(within(box).getByText(/管理接口不可用/)).toBeInTheDocument()
      expect(within(box).getByText(/http_404/)).toBeInTheDocument()
      await screen.findByText(/配置启用 1 \/ 共 3 个/)
      expect(within(screen.getByRole('table')).getByText('合成探测 A')).toBeInTheDocument()
      expect(stub.list).not.toHaveBeenCalled()
      expect(screen.queryByRole('button', { name: '新建探测' })).not.toBeInTheDocument()
      expect(screen.queryByText(/共 3 个探测 · Scout 启用 2/)).not.toBeInTheDocument()
    } finally {
      unconfiguredApi.getScouts = original
    }
  })

  it('未授权且真实数据不可用（无 real 配置的只读实例）：如实显示 M3 错误，不用演示顶替', async () => {
    vi.mocked(stub.capability).mockResolvedValue(capabilityNo)
    open('/app/scouts?mode=real')
    await screen.findByText(/服务未开放探测管理写入/)
    // M3 回退真实请求了 /scouts 并如实显示服务的拒绝；演示数据不出现
    expect(await screen.findByText(/未配置真实数据来源/)).toBeInTheDocument()
    expect(stub.list).not.toHaveBeenCalled()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('回放工作台显著标注：页头分流名与页内注明隔离测试，不出现「真实数据」误导字样', async () => {
    // 页头文案分流是纯函数（测试环境固定为 mock 构建，badge 走不到 live 分支——M3 已知限制）
    expect(adminBadgeName('replay')).toBe('回放工作台 · 隔离测试')
    expect(adminBadgeName('workbench')).toBe('管理工作台')
    expect(adminBadgeName('operational')).toBeNull()
    // 页内显著标注不依赖传输方式
    open('/app/scouts?mode=real')
    await screen.findByRole('table')
    const note = screen.getByRole('note').textContent ?? ''
    expect(note).toContain('回放工作台 · 隔离测试')
    expect(note).toContain('不是真实运营数据')
    expect(screen.getByText(/共 3 个探测/)).toBeInTheDocument()
  })

  it('非回放管理工作台：标注为独立管理工作台', async () => {
    vi.mocked(stub.capability).mockResolvedValue({ ...capabilityOk, replay_only: false })
    open('/app/scouts?mode=real')
    await screen.findByRole('table')
    expect(screen.getByRole('note').textContent).toContain('独立管理工作台')
  })

  it('授权后列表渲染：三行、状态分列、计数与新建入口', async () => {
    open('/app/scouts?mode=real')
    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(stub.capability).toHaveBeenCalledTimes(1)
    expect(stub.list).toHaveBeenCalledTimes(1)
    expect(screen.getByText(/共 3 个探测 · Scout 启用 2 · 定时启用 1/)).toBeInTheDocument()
    const rowA = await tableRow('合成采购探测')
    expect(within(rowA).getByText('启用')).toBeInTheDocument()
    expect(within(rowA).getByText('定时已启用')).toBeInTheDocument()
    expect(within(rowA).getByText('运行失败')).toBeInTheDocument()
    const rowB = await tableRow('合成博主探测')
    expect(within(rowB).getByText('草稿')).toBeInTheDocument()
    expect(within(rowB).getByText('定时已停用')).toBeInTheDocument()
    const rowC = await tableRow('合成运行中探测')
    expect(within(rowC).getAllByText('运行中').length).toBeGreaterThan(0)
    expect(screen.getByText('新建探测').closest('a')).toHaveAttribute('href', '/app/scouts/new?mode=real')
  })
})

describe('M4 探测管理 · 新建（深链先确认 capability）', () => {
  const fillValid = async (user: ReturnType<typeof userEvent.setup>, name: string, source: string) => {
    await user.type(screen.getByLabelText('探测名称'), name)
    await user.selectOptions(await screen.findByLabelText(/数据来源/), source)
  }

  it('不可写深链：路径卡片禁用，不能进入表单提交', async () => {
    vi.mocked(stub.capability).mockResolvedValue(capabilityNo)
    const user = userEvent.setup()
    open('/app/scouts/new?mode=real')
    const box = await alertFor(/服务未开放探测管理写入/)
    expect(within(box).getByText(/服务未开放探测管理写入/)).toBeInTheDocument()
    const card = screen.getByRole('button', { name: /路径 B · 博主定制产品/ })
    expect(card).toBeDisabled()
    await user.click(card)
    expect(stub.create).not.toHaveBeenCalled()
    expect(screen.queryByLabelText('探测名称')).not.toBeInTheDocument()
  })

  it('路径 B：字段与校验拦截、提交负载带 config.screening、跳转详情', async () => {
    const user = userEvent.setup()
    const { at } = open('/app/scouts/new?mode=real')
    expect(stub.capability).toHaveBeenCalledTimes(1)
    await user.click(await screen.findByRole('button', { name: /路径 B · 博主定制产品/ }))
    expect(await screen.findByLabelText(/创作者授权门槛/)).toBeChecked()
    expect(screen.queryByLabelText('最低金额')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '创建探测' }))
    expect((await alertFor('请填写探测名称')).textContent).toContain('请填写探测名称')
    expect(stub.create).not.toHaveBeenCalled()

    await fillValid(user, '合成博主探测二', 'creator-operator-file')
    await user.type(screen.getByLabelText('变更说明'), '首建')
    await user.click(screen.getByRole('button', { name: '创建探测' }))
    await waitFor(() => expect(stub.create).toHaveBeenCalledTimes(1))
    const body = vi.mocked(stub.create).mock.calls[0]![0]
    expect(body).toMatchObject({ name: '合成博主探测二', path_type: 'creator', source_id: 'creator-operator-file', change_note: '首建' })
    expect(body.config).toEqual({ screening: { title_keywords: '', exclude_keywords: '', min_amount: null, creator_auth_gate: true } })
    await waitFor(() => expect(at()).toBe('/scouts/sc-new?created=1&mode=real'))
    expect(await screen.findByText('探测已创建。')).toBeInTheDocument()
  })

  it('路径 A：最低金额字段与负载；创建配置不带定时段（定时在详情页配）', async () => {
    const user = userEvent.setup()
    open('/app/scouts/new?mode=real')
    await user.click(await screen.findByRole('button', { name: /路径 A · 跨境小批量采购/ }))
    expect(screen.getByLabelText('最低金额')).toBeInTheDocument()
    expect(screen.queryByLabelText(/创作者授权门槛/)).not.toBeInTheDocument()
    await fillValid(user, '合成采购探测二', 'find-tender-replay')
    await user.type(screen.getByLabelText('最低金额'), '500')
    await user.click(screen.getByRole('button', { name: '创建探测' }))
    await waitFor(() => expect(stub.create).toHaveBeenCalledTimes(1))
    const body = vi.mocked(stub.create).mock.calls[0]![0]
    expect(body.config).toEqual({ screening: { title_keywords: '', exclude_keywords: '', min_amount: 500, creator_auth_gate: false } })
    expect(Object.keys(body.config)).not.toContain('schedule')
  })

  it('提交挂起期间重复点击只触发一次', async () => {
    vi.mocked(stub.create).mockImplementation(() => new Promise(() => {}))
    const user = userEvent.setup()
    open('/app/scouts/new?mode=real')
    await user.click(await screen.findByRole('button', { name: /路径 A · 跨境小批量采购/ }))
    await fillValid(user, '合成采购探测三', 'find-tender-replay')
    const submit = screen.getByRole('button', { name: '创建探测' })
    await user.click(submit)
    expect(submit).toBeDisabled()
    await user.click(submit)
    expect(stub.create).toHaveBeenCalledTimes(1)
  })
})

describe('M4 探测管理 · 编辑与冲突', () => {
  it('按激活版本回填 config.screening，提交带 base_version_id 且保留其他段', async () => {
    const user = userEvent.setup()
    const { at } = open('/app/scouts/sc-a/edit?mode=real')
    const name = await screen.findByLabelText('探测名称')
    expect(name).toHaveValue('合成采购探测')
    expect(await screen.findByLabelText(/数据来源/)).toHaveValue('find-tender-replay')
    expect(screen.getByLabelText('最低金额')).toHaveValue(500)
    expect(screen.getByLabelText('标题关键词')).toHaveValue('锯,钻')
    await user.clear(name)
    await user.type(name, '合成采购探测（改）')
    await user.clear(screen.getByLabelText('标题关键词'))
    await user.type(screen.getByLabelText('标题关键词'), '锯')
    await user.click(screen.getByRole('button', { name: '保存为新版本' }))
    await waitFor(() => expect(stub.edit).toHaveBeenCalledTimes(1))
    const [id, body] = vi.mocked(stub.edit).mock.calls[0]!
    expect(id).toBe('sc-a')
    expect(body).toMatchObject({ name: '合成采购探测（改）', base_version_id: 'v3', source_id: 'find-tender-replay' })
    // baseConfig 原文保留，screening 只改了白名单字段
    // screening-only 编辑：只传 screening 段（原文四键覆盖一个），其余段由服务端沿用药活版本（8807 实测）
    expect(body.config).toEqual({ screening: { title_keywords: '锯', exclude_keywords: '锂电', min_amount: 500, creator_auth_gate: false } })
    await waitFor(() => expect(at()).toBe('/scouts/sc-a?saved=3&mode=real'))
    expect(await screen.findByText(/已保存为新版本 v3/)).toBeInTheDocument()
  })

  it('409 冲突：提示未保存并刷新，不静默覆盖', async () => {
    vi.mocked(stub.edit).mockRejectedValue(new ApiError('version_conflict', '配置已被其他人更新', 409, 'req-9'))
    const user = userEvent.setup()
    open('/app/scouts/sc-a/edit?mode=real')
    await screen.findByLabelText('探测名称')
    const detailCalls = vi.mocked(stub.detail).mock.calls.length
    await user.click(screen.getByRole('button', { name: '保存为新版本' }))
    const box = await alertFor(/配置已被其他人更新（版本冲突）/)
    expect(within(box).getByText(/配置已被其他人更新（版本冲突）/)).toBeInTheDocument()
    await user.click(within(box).getByRole('button', { name: /刷新查看最新版本/ }))
    await waitFor(() => expect(vi.mocked(stub.detail).mock.calls.length).toBeGreaterThan(detailCalls))
    await waitFor(() => expect(screen.queryByText(/配置已被其他人更新/)).not.toBeInTheDocument())
  })

  it('只读实例的编辑深链显示原因并禁用编辑，不留在无解释的骨架屏（2026-12-07 浏览器补验）', async () => {
    stub.capability = vi.fn(async () => capabilityNo)
    open('/app/scouts/sc-a/edit?mode=real')
    expect(await screen.findByRole('heading', { name: '编辑探测' })).toBeInTheDocument()
    expect(await screen.findByText('本服务未开放探测管理')).toBeInTheDocument()
    expect(screen.getByText(/编辑需要可写管理工作台/)).toBeInTheDocument()
    // 详情读取以 writable 为门控：只读时不发详情请求，也不渲染表单
    expect(stub.detail).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '保存为新版本' })).not.toBeInTheDocument()
  })
})

describe('M4 探测管理 · 列表操作', () => {
  it('启停：点「启用」调用一次 setStatus("enabled")，成功后列表重新读取', async () => {
    const user = userEvent.setup()
    open('/app/scouts?mode=real')
    const rowB = await tableRow('合成博主探测')
    const listCalls = vi.mocked(stub.list).mock.calls.length
    await user.click(within(rowB).getByRole('button', { name: '启用' }))
    await waitFor(() => expect(stub.setStatus).toHaveBeenCalledWith('sc-b', 'enabled'))
    await waitFor(() => expect(vi.mocked(stub.list).mock.calls.length).toBeGreaterThan(listCalls))
  })

  it('启停失败：行内显示原因与错误码，不假成功', async () => {
    vi.mocked(stub.setStatus).mockRejectedValue(new ApiError('csrf_invalid', 'CSRF token 不对', 403, 'req-2'))
    const user = userEvent.setup()
    open('/app/scouts?mode=real')
    const rowB = await tableRow('合成博主探测')
    await user.click(within(rowB).getByRole('button', { name: '启用' }))
    const box = await alertFor('写入被拒绝')
    expect(within(box).getByText('写入被拒绝')).toBeInTheDocument()
    expect(within(box).getByText(/code=csrf_invalid/)).toBeInTheDocument()
  })

  it('立即运行：按意图携带 key；挂起期间重复点击只发一次', async () => {
    vi.mocked(stub.runNow).mockImplementation(() => new Promise(() => {}))
    const user = userEvent.setup()
    open('/app/scouts?mode=real')
    const rowA = await tableRow('合成采购探测')
    const button = within(rowA).getByRole('button', { name: /立即运行/ })
    await user.click(button)
    await waitFor(() => expect(stub.runNow).toHaveBeenCalledTimes(1))
    expect(button).toBeDisabled()
    await user.click(button)
    expect(stub.runNow).toHaveBeenCalledTimes(1)
    const [id, key] = vi.mocked(stub.runNow).mock.calls[0]!
    expect(id).toBe('sc-a')
    expect(typeof key).toBe('string')
    expect(key.length).toBeGreaterThanOrEqual(8)
  })
})

describe('M4 探测管理 · 详情、定时与运行历史', () => {
  it('详情：版本区分激活与历史、立即运行受理提示、停用按钮', async () => {
    const user = userEvent.setup()
    open('/app/scouts/sc-a?mode=real')
    expect(await screen.findByText('调整关键词与金额下限')).toBeInTheDocument()
    expect(screen.getByText('初始创建')).toBeInTheDocument()
    expect(screen.getByText('ops-初版')).toBeInTheDocument()
    expect(screen.getByText(/激活版本 v3/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '停用 Scout' })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '立即运行' }))
    await waitFor(() => expect(stub.runNow).toHaveBeenCalledWith('sc-a', expect.any(String)))
    expect(await screen.findByText(/已受理运行 r11/)).toBeInTheDocument()
    expect(screen.getByText(/运行历史为准/)).toBeInTheDocument()
  })

  it('立即运行网络失败：重试复用同一意图 key；服务拒绝后的重试是新意图', async () => {
    const user = userEvent.setup()
    vi.mocked(stub.runNow).mockRejectedValueOnce(new ApiError('network', '无法连接服务', 0))
    open('/app/scouts/sc-a?mode=real')
    await user.click(await screen.findByRole('button', { name: '立即运行' }))
    const box = await alertFor('立即运行失败')
    expect(within(box).getByText('立即运行失败')).toBeInTheDocument()
    await user.click(within(box).getByRole('button', { name: '重试' }))
    await waitFor(() => expect(stub.runNow).toHaveBeenCalledTimes(2))
    const keys = vi.mocked(stub.runNow).mock.calls.map((call) => call[1])
    expect(keys[0]).toBe(keys[1]) // 网络失败重送复用同一 key

    // 服务已明确处理（409 run_in_progress）→ 重新点击立即运行再重试，是新意图新 key
    vi.mocked(stub.runNow).mockRejectedValueOnce(new ApiError('run_in_progress', '已有进行中的运行', 409, 'req-3'))
    vi.mocked(stub.runNow).mockResolvedValueOnce(env({ ...collectionDetailR7, run_id: 'r12', status: 'queued' }))
    await user.click(await screen.findByRole('button', { name: '立即运行' }))
    const conflictBox = await alertFor('已有运行进行中')
    await user.click(within(conflictBox).getByRole('button', { name: '重试' }))
    await waitFor(() => expect(vi.mocked(stub.runNow).mock.calls.length).toBe(4))
    const calls = vi.mocked(stub.runNow).mock.calls
    expect(calls[2]![1]).not.toBe(calls[3]![1]) // 新意图
    await waitFor(() => expect(screen.getByText(/已受理运行 r12/)).toBeInTheDocument())
  })

  it('采集运行历史：失败与重试来源、排队中提示；展开读条目列表与运行详情', async () => {
    const user = userEvent.setup()
    const { at } = open('/app/scouts/sc-a?mode=real')
    expect(await screen.findByText('来源超限，1 步失败（已脱敏）')).toBeInTheDocument()
    expect(screen.getByText('重试自 r7')).toBeInTheDocument()
    expect(screen.getByText('排队中')).toBeInTheDocument()
    expect(screen.getByText(/正在自动刷新（每 3 秒）/)).toBeInTheDocument()
    const rowR7 = await tableRow('r7')
    await user.click(within(rowR7).getByRole('button', { name: /条目/ }))
    expect(await screen.findByText('ocid-1-lot-1')).toBeInTheDocument()
    expect(screen.getByText('合成公告一（标题）')).toBeInTheDocument()
    expect(screen.getByText('find-tender-replay')).toBeInTheDocument()
    expect(screen.getByText('authorized')).toBeInTheDocument()
    expect(at()).toBe('/scouts/sc-a?mode=real&run=r7')
  })

  it('深链 run 参数直接展开（刷新后状态持久）；增量行展示 blocked 与步骤', async () => {
    open('/app/scouts/sc-a?mode=real&run=sch-5')
    expect(await screen.findByText('回放模式不执行定时增量')).toBeInTheDocument()
    expect(stub.runDetail).toHaveBeenCalledWith('sch-5')
    await waitFor(() => expect(screen.getAllByText('回放模式不执行定时增量').length).toBeGreaterThanOrEqual(2))
    expect(screen.getAllByText('已阻断').length).toBeGreaterThanOrEqual(1)
  })

  it('失败采集运行可重试：按意图携带 key', async () => {
    const user = userEvent.setup()
    open('/app/scouts/sc-a?mode=real')
    const rowR9 = await tableRow('r9')
    const retryButton = await within(rowR9).findByRole('button', { name: '重试' })
    await waitFor(() => expect(retryButton).toBeEnabled())
    await user.click(retryButton)
    await waitFor(() => expect(stub.retryRun).toHaveBeenCalledWith('r9', expect.any(String)))
    await waitFor(() => expect(screen.getByText(/已受理重试 r9/)).toBeInTheDocument())
  })

  it('重试成功后失效详情与两类历史（增量重试的结果立即回到历史，不等轮询或手动刷新）', async () => {
    const user = userEvent.setup()
    const { client } = open('/app/scouts/sc-a?mode=real')
    const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
    const rowR9 = await tableRow('r9')
    await user.click(await within(rowR9).findByRole('button', { name: '重试' }))
    await waitFor(() => expect(screen.getByText(/已受理重试 r9/)).toBeInTheDocument())
    const keys = invalidateSpy.mock.calls.map((call) => call[0]?.queryKey)
    expect(keys).toContainEqual(['scout-manage', 'real', 'sc-a'])
    expect(keys).toContainEqual(['scout-schedule-runs', 'real', 'sc-a'])
    expect(keys).toContainEqual(['scout-runs', 'real'])
  })

  it('partial 增量显示「部分成功」并提供重试入口（服务端只重做失败步骤）', async () => {
    const user = userEvent.setup()
    stub.scheduleRuns = vi.fn(async () =>
      env({ items: [{ ...incR5, run_id: 'sch-p', status: 'partial', note: '', failure: { failed_steps: 1, sources: ['comments'] } }] }))
    open('/app/scouts/sc-a?mode=real')
    const row = await tableRow('sch-p')
    expect(within(row).getByText('部分成功')).toBeInTheDocument()
    expect(within(row).getByText('1 步失败：comments')).toBeInTheDocument()
    await user.click(await within(row).findByRole('button', { name: '重试' }))
    await waitFor(() => expect(stub.retryRun).toHaveBeenCalledWith('sch-p', expect.any(String)))
    await waitFor(() => expect(screen.getByText(/已受理重试 sch-p/)).toBeInTheDocument())
  })

  it('定时配置：展示当前值，修改保存带 operator/page_size；非法 HH:MM 拦截', async () => {
    const user = userEvent.setup()
    open('/app/scouts/sc-a?mode=real')
    await user.click(await screen.findByText('修改定时配置'))
    const time = screen.getByLabelText('每天执行时间（HH:MM，调度时区）')
    expect(time).toHaveValue('09:30')
    expect(screen.getByLabelText('调度时区')).toHaveValue('Asia/Shanghai')
    expect(screen.getByLabelText('来源分页大小（1–100）')).toHaveValue(100)
    // 操作人为空 → 校验拦截
    await user.click(screen.getByRole('button', { name: '保存定时配置' }))
    expect((await alertFor('请填写操作人')).textContent).toContain('请填写操作人')
    // 非法时间
    await user.type(screen.getByLabelText('操作人（写入审计记录，必填）'), 'ops-ui')
    await user.clear(time)
    await user.type(time, 'abc')
    expect(screen.getByRole('button', { name: '保存定时配置' })).toBeDisabled()
    // 合法提交
    await user.clear(time)
    await user.type(time, '09:40')
    await user.click(screen.getByRole('button', { name: '保存定时配置' }))
    await waitFor(() => expect(stub.saveSchedule).toHaveBeenCalledTimes(1))
    expect(vi.mocked(stub.saveSchedule).mock.calls[0]).toEqual(['sc-a', { timezone: 'Asia/Shanghai', frequency: 'daily', interval_minutes: null, daily_at: '09:40', budget_requests: 20, page_size: 100, operator: 'ops-ui' }])
  })

  it('定时暂停：调 pause，操作人取详情页输入框', async () => {
    const user = userEvent.setup()
    open('/app/scouts/sc-a?mode=real')
    const operatorInput = (await screen.findByText('操作人').then(() => document.querySelector('input#detail-operator'))) as HTMLInputElement
    expect(operatorInput).not.toBeNull()
    await user.type(operatorInput, 'ops-ui')
    await user.click(screen.getByRole('button', { name: '暂停定时' }))
    await waitFor(() => expect(stub.pauseSchedule).toHaveBeenCalledWith('sc-a', 'ops-ui'))
  })

  it('详情操作人：定时表单读取同一输入（本机记忆）', async () => {
    const user = userEvent.setup()
    open('/app/scouts/sc-a?mode=real')
    const operatorInput2 = (await screen.findByText('操作人').then(() => document.querySelector('input#detail-operator'))) as HTMLInputElement
    await user.type(operatorInput2, '审核员甲')
    await user.click(await screen.findByText('修改定时配置'))
    expect(screen.getByLabelText('操作人（写入审计记录，必填）')).toHaveValue('审核员甲')
  })
})

describe('M4 探测管理 · 到期唤醒（假时钟）', () => {
  it('未来计划到点唤醒一次；推进后按新时刻重设；暂停清理；卸载清理', async () => {
    vi.useFakeTimers()
    try {
      const onDue = vi.fn()
      const base = Date.now()
      vi.setSystemTime(base)
      const { rerender, unmount } = renderHook<void, { at: string | null }>(
        (props) => useDueWake(props.at, onDue),
        { initialProps: { at: new Date(base + 5000).toISOString() } },
      )
      // 未来：尚未到点不触发
      vi.advanceTimersByTime(4999)
      expect(onDue).not.toHaveBeenCalled()
      // 到点：恰好在计划时刻唤醒一次
      vi.advanceTimersByTime(1)
      expect(onDue).toHaveBeenCalledTimes(1)

      // 推进：服务端给出更晚的新时刻 → 旧定时器不重复触发，新到点再唤醒
      rerender({ at: new Date(base + 20000).toISOString() })
      vi.advanceTimersByTime(14000)
      expect(onDue).toHaveBeenCalledTimes(1)
      vi.advanceTimersByTime(1000)
      expect(onDue).toHaveBeenCalledTimes(2)

      // tick 未跑、next_run_at 不变：effect 不重挂，到点后不会风暴
      vi.advanceTimersByTime(20000)
      expect(onDue).toHaveBeenCalledTimes(2)

      // 暂停（清空）：定时器清理，不再唤醒
      rerender({ at: null })
      vi.advanceTimersByTime(60000)
      expect(onDue).toHaveBeenCalledTimes(2)

      // 卸载清理
      rerender({ at: new Date(base + 60000).toISOString() })
      unmount()
      vi.advanceTimersByTime(120000)
      expect(onDue).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('管理实例模式下模式按钮显示「管理工作台」，不再写真实数据', async () => {
    open('/app/scouts?mode=real')
    await screen.findByRole('table')
    // 页面 useReportMeta 上报 origin=replay 后，ModeSwitch 的真实按钮改为管理工作台
    await waitFor(() => expect(screen.getByRole('button', { name: '管理工作台' })).toBeInTheDocument())
    expect(screen.queryByRole('button', { name: '真实数据' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '演示数据' })).toBeInTheDocument()
  })
})

describe('M4 探测管理 · 详情到期兜底（假时钟）', () => {
  it('tick 迟到时 detail 按 30 秒跟进；服务端推进后刷新停止', async () => {
    vi.useFakeTimers()
    try {
      // 服务端迟到的 tick：next_run_at 一直是过去时刻，直到第 3 步才推进
      let serverNext = '2020-01-01T00:00:00Z'
      vi.mocked(stub.detail).mockImplementation(async () => env({ ...detailOf('sc-a'), next_run_at: serverNext }))
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      const { unmount } = renderHook(() => useAdminDetail('real', 'sc-a'), {
        wrapper: ({ children }: { children: React.ReactNode }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      })
      const calls = () => vi.mocked(stub.detail).mock.calls.length
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(calls()).toBe(1)
      // 迟到 tick：30 秒兜底刷新一次，next_run_at 仍过期则继续在表
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30000)
      })
      expect(calls()).toBe(2)
      // 服务端推进到未来：下一轮 30 秒不再触发，刷新停止
      serverNext = '2999-01-01T00:00:00Z'
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30000)
      })
      expect(calls()).toBe(3)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(120000)
      })
      expect(calls()).toBe(3)
      unmount()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('M4 探测管理 · 轮询判定', () => {
  it('duePolling：下次计划已过时 30 秒跟进，未到或无计划不轮询', () => {
    expect(duePolling(null)).toBe(false)
    expect(duePolling(undefined)).toBe(false)
    expect(duePolling('2999-01-01T00:00:00Z')).toBe(false)
    expect(duePolling('2020-01-01T00:00:00Z')).toBe(30000)
    expect(duePolling('not-a-time')).toBe(false)
  })

  it('runsRefetchInterval：仅在排队中或运行中时轮询', () => {
    const run = (status: string) => ({ status })
    expect(runsRefetchInterval(undefined)).toBe(false)
    expect(runsRefetchInterval([run('succeeded')])).toBe(false)
    expect(runsRefetchInterval([run('queued')])).toBe(3000)
    expect(runsRefetchInterval([run('running')])).toBe(3000)
    expect(runsRefetchInterval([run('blocked')])).toBe(false)
  })
})
describe('M4 探测管理 · 双击保护（useAdminMutation 挂起单飞）', () => {
  it('同一变更挂起期间的重复 mutate 只执行一次；结束后允许下一次', async () => {
    let release!: (v: string) => void
    const gate = new Promise<string>((resolve) => { release = resolve })
    const fn = vi.fn(async (_vars: undefined) => gate)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const { result } = renderHook(() => useAdminMutation(fn, []), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    })
    // 同一任务里连发两次 mutate：第二次应被 guard 忽略（浏览器同任务双击在置禁用之前到达）
    act(() => {
      result.current.mutate(undefined)
      result.current.mutate(undefined)
    })
    await act(async () => {
      release('done')
      await Promise.resolve()
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(fn).toHaveBeenCalledTimes(1)
    // 结束后 guard 复位：下一次触发正常执行（服务已明确处理的重试是新意图）
    act(() => {
      result.current.mutate(undefined)
    })
    await waitFor(() => expect(fn).toHaveBeenCalledTimes(2))
  })

  it('失败同样复位 guard：错误后的重试触发是新的一次执行', async () => {
    const fn = vi.fn(async (_vars: undefined) => {
      throw new ApiError('http_500', '失败', 500, 'req-1')
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const { result } = renderHook(() => useAdminMutation(fn, []), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    })
    act(() => {
      result.current.mutate(undefined)
    })
    await waitFor(() => expect(result.current.isError).toBe(true))
    act(() => {
      result.current.mutate(undefined)
    })
    await waitFor(() => expect(fn).toHaveBeenCalledTimes(2))
  })
})
