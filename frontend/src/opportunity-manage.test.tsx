import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { unconfiguredApi } from './api/unconfigured'
import { wireRealPage } from './test/real-fixtures'
import { beijingToIso, formatBeijing } from './lib/utils'
import {
  MANAGE_NOTE,
  READ_ONLY_NOTE,
  ApiError,
  type AdminApi,
  type Capability,
  type Envelope,
  type ManageAction,
  type ManageActionBody,
  type ManageActionName,
  type ManageActionResult,
  type ManageDemoContent,
  type ManageOpportunity,
  type ManageOpportunityDetail,
  type ManageOpportunitiesData,
  type ManageTask,
  type ManageTimelineEntry,
  type OpportunityCenterApi,
  type OpportunityQuery,
  type Status,
} from './api'

// M5 管理界面专项测试：管理详情、动作区、共用确认面板、拖放预演、Demo，以及时间与报价的提交形状。
// 全部是本文件内的合成桩（内存里的商机、详情与提交结果），不含真实、演示服务或回放数据；
// 管理客户端按可写对象注入未配置客户端，生产的 live 绑定不经过这里。

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}
/** 测试专用的「浏览器返回」：对内存路由做 history.go(-1)。与真实返回键一样只是地址回退，不经过界面里的关闭回调 */
function Back() {
  const navigate = useNavigate()
  return <button type="button" onClick={() => void navigate(-1)}>测试：浏览器返回</button>
}
type User = ReturnType<typeof userEvent.setup>

function open(url: string, { back = false }: { back?: boolean } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        {back && <Back />}
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const at = () => decodeURIComponent(screen.getByTestId('location').textContent ?? '')
  return { ...utils, at, search: () => new URLSearchParams(at().split('?')[1] ?? '') }
}

/** 同一用例内切换页面：先卸载上一棵树 */
function cleanupRender(url: string) {
  cleanup()
  return open(url)
}

const A = `wbop-${'0'.repeat(19)}1`
const B = `wbop-${'0'.repeat(19)}2`
const TITLE_A = '合成商机甲'
const meta = { mode: 'admin' as const, as_of: '2026-12-07T06:00:00Z' }
const env = <T,>(data: T): Envelope<T> => ({ data, meta })
/** 看板的一列：抽屉打开时页面其余部分对读屏隐藏，按数据属性取不受影响 */
const column = (status: Status) => document.querySelector<HTMLElement>(`[data-status="${status}"]`)!
/** 抽屉里指定动作的确认面板 */
const panelOf = (action: string) => document.querySelector<HTMLElement>(`[data-action-panel="${action}"]`)
const anyPanel = () => document.querySelector('[data-action-panel]')
const movingCard = () => document.querySelector<HTMLElement>('[data-moving]')
const cardIn = (root: HTMLElement, title: string) => within(root).queryByRole('link', { name: `查看商机 ${title}`, hidden: true })
const totalOf = (root: HTMLElement) => root.querySelector('[data-column-total]')?.textContent ?? null
const field = (label: RegExp) => screen.getByLabelText(label)
const type = (label: RegExp, value: string) => fireEvent.change(field(label), { target: { value } })
const labelsOf = (root: HTMLElement) => Array.from(root.querySelectorAll('label')).map((label) => label.textContent?.replace(/\s*\*$/, '').trim())

/** 示例构建与未配置客户端的只读属性在测试里按可写对象注入；生产代码不经过这里 */
type MutableApi = { manage?: AdminApi; opportunityCenter?: OpportunityCenterApi }
const real = unconfiguredApi as unknown as MutableApi

beforeEach(() => {
  localStorage.clear()
})
afterEach(() => {
  delete real.opportunityCenter
  delete real.manage
  vi.restoreAllMocks()
})

// ===== 合成数据：形状取自契约 v2 的管理商机模型，取值均为本文件编造 =====

const capabilityOk: Capability = {
  write_enabled: true, reason_code: null, reason: null, csrf_token: 'tk-1', replay_only: true, frozen_report: true,
  scheduler: { automatic: true, interval_seconds: 30, state: 'running', last_tick_at: '2026-12-07T05:59:30Z', last_error: null },
  scouts: 1,
}
const SCREEN: Record<ManageOpportunity['status'], ManageOpportunity['screening']> = {
  pending: { evaluated_at: null, outcome: null, reason: null, reason_code: null, rule_id: null, rule_version: null },
  passed: { evaluated_at: '2026-11-16T02:00:00Z', outcome: 'pass', reason: null, reason_code: null, rule_id: 'rule-1', rule_version: '1' },
  verified: { evaluated_at: '2026-11-16T02:00:00Z', outcome: 'pass', reason: null, reason_code: null, rule_id: 'rule-1', rule_version: '1' },
  rejected: { evaluated_at: '2026-11-16T02:00:00Z', outcome: 'reject', reason: '禁止项', reason_code: 'blocked', rule_id: 'rule-1', rule_version: '1' },
}
const item = (id: string, status: ManageOpportunity['status'], title: string, patch: Partial<ManageOpportunity> = {}): ManageOpportunity => ({
  id, status, title, summary: `证据 1 条 · ${title}`,
  path_type: 'procurement', created_at: '2026-11-17T03:00:00Z', batch_id: 'run-1', batch_label: '合成运行',
  buyer: '合成买方', config_version: 'v1', source: 'synthetic-connector', data_class: 'simulated',
  discovery_count: 1, evidence_count: 1, item_key: null, scout_id: 'sc-a', scout_name: '合成采购探测',
  thumbnail: null,
  progress: { confirmed: false, contacted: false, matured: true, quote_bucket: null, quote_status: 'none', window_end: '2026-12-01T00:00:00Z' },
  screening: SCREEN[status],
  validation: { tasks: 0, open: 0, outcome: null, state: 'no_task', state_label: '无任务' },
  ...patch,
})
const itemA = () => item(A, 'passed', TITLE_A)
const itemB = () => item(B, 'pending', '合成商机乙', { buyer: null })

const AT = '2026-12-01T02:00:00Z'
const entry = (patch: Partial<ManageTimelineEntry>): ManageTimelineEntry => ({
  action: null, action_id: null, at: AT, by: null, demo: null, event_id: null, event_type: null, event_type_label: null,
  evidence_ref: null, kind: 'event', note: null, organization: null, reason: null, recorded_at: AT, role: null,
  role_label: null, summary: null, task_id: 7, ...patch,
})
const TASK: ManageTask = {
  task_id: 7, kind: 'inquiry', kind_label: '询价', status: 'open', outcome: 'pending', outcome_label: '进行中',
  state: 'open', state_label: '进行中', opened_at: AT, closed_at: null, due_at: '2026-12-15T02:00:00Z', overdue: false,
  quote_deadline_hours: 72, quote_deadline_at: null, owner: '合成运营', question: '买家是否确认规格与数量',
  payers: ['合成买方'], scout_id: 'sc-a', version_tag: '', source_data_class: 'simulated',
}
const LABEL: Record<ManageActionName, string> = {
  open_task: '开验证任务', buyer_confirmation: '买家确认', quote: '供应商报价', advance: '买家推进', reply: '回复',
  reject: '买家拒绝', expire: '登记超时', withdraw: '运营淘汰', demo: '留存 Demo',
}
const act = (action: ManageActionName, allowed: boolean, reason: string | null = null, task_id: number | null = 7, task_kind: string | null = null): ManageAction =>
  ({ action, allowed, label: LABEL[action], reason, reason_code: allowed ? null : 'not_allowed', task_id, task_kind })
/** 任务 #7 进行中、尚无买家确认时的可执行动作 */
const OPEN_TASK: ManageAction[] = [
  act('open_task', false, '已有进行中的任务 #7', null),
  act('buyer_confirmation', true),
  act('quote', true),
  act('advance', false, '尚无买家确认，不能记录买家推进'),
  act('reply', true),
  act('reject', true),
  act('expire', false, '尚未到期：期限 2026-12-15T02:00:00Z'),
  act('withdraw', true),
  act('demo', true),
]
/** 没有验证任务：只能开任务 */
const NO_TASK: ManageAction[] = [
  act('open_task', true, null, null, 'inquiry'),
  act('buyer_confirmation', false, '没有进行中的验证任务', null),
  act('quote', false, '没有进行中的验证任务', null),
  act('reply', true, null, null),
]

const detail = (base: ManageOpportunity, patch: Partial<ManageOpportunityDetail> = {}): ManageOpportunityDetail => ({
  ...base,
  version: 0,
  actions: [],
  assessment: { status: 'missing', reason: 'no_assessment', baseline: null, scenarios: [] },
  decisions: { status: 'missing', reason: 'no_decision_record', items: [] },
  discoveries: [],
  evidence: { status: 'missing', reason: 'no_run_item', items: [] },
  metrics_reason: null,
  missing: [],
  scouts: [{ scout_id: 'sc-a', scout_name: '合成采购探测' }],
  tasks: [],
  timeline: [],
  ...patch,
})
const detailA = (patch: Partial<ManageOpportunityDetail> = {}) =>
  detail(itemA(), {
    version: 3, actions: OPEN_TASK, tasks: [TASK], timeline: [entry({ kind: 'task_opened' })],
    validation: { tasks: 1, open: 1, outcome: 'pending', state: 'open', state_label: '进行中' },
    ...patch,
  })
const record = (body: ManageActionBody) => ({
  action_id: 'act-1', action: body.action, event_id: null, operator: body.operator, reason: null,
  recorded_at: meta.as_of, replayed: false, task_id: 'task_id' in body ? body.task_id : null,
})

/** 真实模式下注入能力发现。本页只读能力发现，其余管理接口不属于本页，未注入 */
function install(capability: () => Promise<Capability>) {
  real.manage = { capability } as unknown as AdminApi
}

/**
 * 合成的管理商机服务：条目与详情放在内存里，用例直接改写来模拟服务端的新状态；
 * 提交与 Demo 的结果由用例决定。hold 让之后的列表读取停住，用来看提交后刷新完成之前的界面。
 */
function fakeCenter(items: ManageOpportunity[], details: Record<string, ManageOpportunityDetail>) {
  const state = { items, details }
  let held: Promise<void> | null = null
  const list = vi.fn(async (query: OpportunityQuery): Promise<Envelope<ManageOpportunitiesData>> => {
    if (held) await held
    const hits = state.items.filter((item) => !query.status || item.status === query.status)
    const page = query.page ?? 1
    const page_size = query.page_size ?? 20
    return env({
      batches: [], data_origin: 'simulated', excluded_other_path_type: 0, group: null, group_by: null, groups: null,
      items: hits.slice((page - 1) * page_size, page * page_size), page, page_size,
      scout_id: query.scout_id ?? null, scout_name: null, total: hits.length,
    })
  })
  const detailRead = vi.fn(async (id: string): Promise<Envelope<ManageOpportunityDetail>> => {
    const found = state.details[id]
    if (!found) throw new ApiError('not_found', '商机不存在', 404, 'req-0')
    return env(found)
  })
  const submitAction = vi.fn<(id: string, body: ManageActionBody) => Promise<Envelope<ManageActionResult>>>()
  const demo = vi.fn<(id: string, eventId: string) => Promise<Envelope<ManageDemoContent>>>()
  const center: OpportunityCenterApi = {
    list,
    detail: detailRead,
    submitAction: (id, body) => submitAction(id, body),
    demo: (id, eventId) => demo(id, eventId),
    scoutQuery: (scoutId) => ({ scout_id: scoutId }),
    scoutScopeOf: (page) => page.scout_id,
    scoutNameOf: (page) => page.scout_name,
  }
  return { state, list, detail: detailRead, submitAction, demo, center, hold: (promise: Promise<void> | null) => { held = promise } }
}

/** jsdom 没有 DataTransfer：拖与放共用一个同形对象 */
function drop(from: HTMLElement, to: HTMLElement, title: string) {
  const store = new Map<string, string>()
  const dataTransfer = {
    setData: (type: string, value: string) => void store.set(type, value),
    getData: (type: string) => store.get(type) ?? '',
    effectAllowed: 'uninitialized',
    dropEffect: 'none',
  }
  const fire = (element: Element, type: 'dragStart' | 'dragOver' | 'drop') => {
    const event = (createEvent[type] as (el: Element, init?: EventInit) => Event)(element, { bubbles: true, cancelable: true })
    Object.defineProperty(event, 'dataTransfer', { value: dataTransfer })
    fireEvent(element, event)
  }
  fire(cardIn(from, title)!.closest('li')!, 'dragStart')
  fire(to, 'dragOver')
  fire(to, 'drop')
}

/** 在抽屉的动作区点一个动作，等它的确认面板出现 */
async function pick(user: User, name: string, action: string) {
  const region = await screen.findByRole('region', { name: /可执行动作/ })
  await user.click(within(region).getByRole('button', { name }))
  await waitFor(() => expect(panelOf(action)).not.toBeNull())
  return panelOf(action)!
}
const fillQuote = () => {
  type(/^供应商\s*\*$/, '甲供应商')
  type(/^报价规格/, '规格甲')
  type(/^证据引用/, '邮件 #1')
  type(/^操作人/, '测试运营')
}
const fillConfirmation = () => {
  type(/^确认方/, '合成买方')
  type(/^确认的规格/, '规格甲')
  type(/^数量/, '100')
  type(/^证据引用/, '邮件 #2')
  type(/^操作人/, '测试运营')
}

describe('管理界面的数据来源', () => {
  it('采购商机详情可以打开关联的原需求台账，保留当前筛选和模式', async () => {
    const ref = 'dmd-' + '1'.repeat(20)
    const related = detailA({ data_class: 'operational',
      related_records: [{ id: ref, title: '公告线索', kind: 'demand', reason: '同一公告' }] })
    real.opportunityCenter = fakeCenter([itemA()], { [A]: related }).center
    install(async () => ({ ...capabilityOk, replay_only: false }))
    open(`/app/opportunities?mode=real&status=passed&selected=${A}`)
    const link = await screen.findByRole('link', { name: '查看需求线索 · 公告线索' })
    expect(link).toHaveAttribute('href', `/app/opportunities?mode=real&status=passed&selected=${ref}`)
  })

  it('实例未开放管理：保持只读列表，不发管理商机请求；抽屉标明只读且没有动作，看板卡片不可拖也没有操作', async () => {
    const user = userEvent.setup()
    install(async () => ({ ...capabilityOk, write_enabled: false, reason_code: 'admin_read_only', reason: '未配置管理', csrf_token: null }))
    const readOnly = vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(async (query) => {
      const page = wireRealPage()
      const items = page.items.filter((item) => !query.status || item.status === query.status)
      return { data: { ...page, items, total: items.length, page: query.page, page_size: query.page_size }, meta: { mode: 'real' as const, as_of: '2026-12-07T02:00:00Z' } }
    })
    const { center, list, detail: detailRead, submitAction, demo } = fakeCenter([], {})
    real.opportunityCenter = center
    open('/app/opportunities?mode=real')
    const table = await screen.findByRole('table')
    await user.click(within(table).getAllByRole('link', { name: /^查看商机 / })[0]!)
    await screen.findByText(READ_ONLY_NOTE)
    expect(document.querySelector('[data-readonly]')).not.toBeNull()
    expect(document.querySelector('[data-manage="true"]')).toBeNull()
    expect(screen.queryByRole('region', { name: /可执行动作/ })).not.toBeInTheDocument()
    expect(anyPanel()).toBeNull()

    cleanupRender('/app/opportunities?mode=real&view=board')
    const card = (await screen.findAllByRole('link', { name: /^查看商机 / }))[0]!
    expect(card.closest('li')).toHaveAttribute('draggable', 'false')
    expect(screen.queryByRole('button', { name: /^操作商机 / })).not.toBeInTheDocument()
    expect(readOnly).toHaveBeenCalled()
    expect(list).not.toHaveBeenCalled()
    expect(detailRead).not.toHaveBeenCalled()
    expect(submitAction).not.toHaveBeenCalled()
    expect(demo).not.toHaveBeenCalled()
  })

  it('能力读取失败：整页报错，不读商机列表也不回退到只读数据；重试成功后才读管理商机', async () => {
    const user = userEvent.setup()
    const capability = vi.fn<() => Promise<Capability>>().mockRejectedValue(new ApiError('network', '合成网络失败', 0, ''))
    install(capability)
    const readOnly = vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(async () => {
      throw new Error('不应回退到只读列表')
    })
    const { center, list } = fakeCenter([itemA()], { [A]: detailA() })
    real.opportunityCenter = center
    open('/app/opportunities?mode=real')
    await screen.findByText(/管理能力读取失败：未读取商机列表，不回退到只读数据/, {}, { timeout: 4000 })
    expect(screen.getByText('合成网络失败')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(readOnly).not.toHaveBeenCalled()
    expect(list).not.toHaveBeenCalled()

    capability.mockImplementation(async () => capabilityOk)
    await user.click(screen.getByRole('button', { name: '重试' }))
    expect(within(await screen.findByRole('table')).getByText(TITLE_A)).toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(1)
    expect(readOnly).not.toHaveBeenCalled()
  })

  it('开放管理后真实模式的列表改读管理商机，不再读只读列表', async () => {
    const readOnly = vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(async () => {
      throw new Error('开放管理后不应再读只读列表')
    })
    const { center, list } = fakeCenter([itemA()], { [A]: detailA() })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real')
    const table = await screen.findByRole('table')
    expect(within(table).getByText(TITLE_A)).toBeInTheDocument()
    expect(within(table).getByText(new RegExp(A))).toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(1)
    expect(readOnly).not.toHaveBeenCalled()
  })
})

describe('管理详情与动作区', () => {
  it('管理详情按服务端记录展示字段，缺失的部分写明原因；管理商机只走管理详情', async () => {
    const readOnly = vi.spyOn(unconfiguredApi, 'getOpportunities').mockImplementation(async () => {
      throw new Error('管理商机不应读只读列表')
    })
    const { center, detail: detailRead } = fakeCenter(
      [itemA(), itemB()],
      { [A]: detailA(), [B]: detail(itemB(), { missing: [{ field: 'tasks', reason: 'no_task' }] }) },
    )
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await screen.findAllByText('第 3 版')
    expect(screen.getByText(/时间均为北京时间/)).toBeInTheDocument()
    expect(screen.getByText(`${A} · 回放工作台 · 隔离测试 · 模拟数据`)).toBeInTheDocument()
    expect(document.querySelector('[data-manage="true"]')?.textContent).toBe(MANAGE_NOTE)
    expect(document.querySelector('[data-readonly]')).toBeNull()
    expect(screen.getByText('#7 · 询价')).toBeInTheDocument()
    expect(screen.getByText('买家是否确认规格与数量')).toBeInTheDocument()
    expect(screen.getByText('暂无收益评估：no_assessment。')).toBeInTheDocument()
    expect(screen.getByText('没有规则决定记录：no_decision_record。')).toBeInTheDocument()
    expect(screen.getByText('没有可用的证据记录：no_run_item。')).toBeInTheDocument()
    expect(screen.getByText('建立验证任务')).toBeInTheDocument()
    expect(detailRead).toHaveBeenCalledWith(A)

    cleanupRender(`/app/opportunities?mode=real&selected=${B}`)
    await screen.findByText('没有验证任务。')
    expect(screen.getByText('tasks：no_task')).toBeInTheDocument()
    expect(screen.getByText('这条商机没有可执行的动作。')).toBeInTheDocument()
    expect(detailRead).toHaveBeenCalledWith(B)
    expect(readOnly).not.toHaveBeenCalled()
  })

  it('动作区列出服务端给出的动作：不允许的禁用并写明原因，点了也不打开面板；允许的打开表单', async () => {
    const user = userEvent.setup()
    const { center } = fakeCenter([itemA()], { [A]: detailA() })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    const region = await screen.findByRole('region', { name: /可执行动作/ })
    expect(region).toHaveTextContent('第 3 版')
    const button = (name: string) => within(region).getByRole('button', { name })
    expect(button('买家推进')).toBeDisabled()
    expect(within(region).getByText(/尚无买家确认，不能记录买家推进/)).toBeInTheDocument()
    expect(button('登记超时')).toBeDisabled()
    expect(within(region).getByText(/尚未到期：期限 2026-12-15T02:00:00Z/)).toBeInTheDocument()
    expect(button('开验证任务')).toBeDisabled()
    expect(button('供应商报价')).toBeEnabled()
    // 分组与顺序固定：推进 → 补记 → 关闭任务
    expect(within(region).getAllByRole('button').filter((entry) => (entry as HTMLButtonElement).disabled).map((entry) => entry.textContent))
      .toEqual(['开验证任务', '买家推进', '登记超时'])
    await user.click(button('买家推进'))
    expect(anyPanel()).toBeNull()
    await pick(user, '供应商报价', 'quote')
    expect(panelOf('quote')).toHaveTextContent('作用于任务 #7。带当前版本（第 3 版）提交。')
  })
})

describe('提交动作', () => {
  it('提交成功后：响应里的详情写回抽屉（版本前进），列表与计数重新读取，面板关闭并提示已登记', async () => {
    const user = userEvent.setup()
    const { state, list, submitAction, center } = fakeCenter([itemA(), itemB()], { [A]: detailA() })
    submitAction.mockImplementation(async (id, body) => {
      const before = state.details[id]!
      const next = { ...before, version: before.version + 1 }
      state.details[id] = next
      return env({ action: record(body), opportunity: next })
    })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '供应商报价', 'quote')
    fillQuote()
    const before = list.mock.calls.length
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：供应商报价。列表、计数与详情已按服务端结果刷新。/)
    expect(submitAction).toHaveBeenCalledTimes(1)
    // 只带契约字段：单一取值的角色直接带上，留空的可选字段不发送，幂等键在请求体里
    expect(submitAction.mock.calls[0]).toEqual([A, {
      action: 'quote', operator: '测试运营', expected_version: 3, task_id: 7, role: 'supplier',
      supplier: '甲供应商', spec: '规格甲', evidence_ref: '邮件 #1', idempotency_key: expect.stringMatching(/^[\w-]{1,128}$/),
    }])
    expect(state.details[A]?.version).toBe(4)
    await screen.findAllByText('第 4 版')
    expect(screen.getByRole('region', { name: /可执行动作/ })).toHaveTextContent('第 4 版')
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(before))
    expect(anyPanel()).toBeNull()
  })

  it('归并前的旧引用（D1）：详情与动作都按地址里的引用；详情返回的是规范商机时，响应仍写回正在看的那份', async () => {
    const user = userEvent.setup()
    // 归并前的引用：列表里已没有它，服务端把它解析到规范商机，详情里的 id 是规范引用
    const OLD = `wbop-${'0'.repeat(19)}9`
    const { state, detail: detailRead, submitAction, center } = fakeCenter([itemA()], { [OLD]: detailA() })
    submitAction.mockImplementation(async (id, body) => {
      const next = { ...state.details[id]!, version: state.details[id]!.version + 1 }
      state.details[id] = next
      return env({ action: record(body), opportunity: next })
    })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    const { at } = open(`/app/opportunities?mode=real&selected=${OLD}`)
    await screen.findAllByText('第 3 版') // 详情与动作区各一处
    expect(detailRead).toHaveBeenCalledWith(OLD)
    await pick(user, '供应商报价', 'quote')
    fillQuote()
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：供应商报价。列表、计数与详情已按服务端结果刷新。/)
    expect(submitAction.mock.calls[0]![0]).toBe(OLD)
    await screen.findAllByText('第 4 版') // 保存后抽屉原地更新到响应里的版本，不必刷新页面
    expect(screen.getByRole('region', { name: /可执行动作/ })).toHaveTextContent('第 4 版')
    expect(at()).toContain(`selected=${OLD}`) // 地址不改写
  })

  it('归并前的旧引用（D1）：经它保存核查后抽屉原地更新、请求仍指向旧引用，买家确认不变', async () => {
    const user = userEvent.setup()
    // 核查按地址里的引用提交，响应才写回正在看的那份详情；ManageDetail 不传 requestId 时会按详情里的规范引用提交
    const OLD = `wbop-${'0'.repeat(19)}9`
    const { state, detail: detailRead, center } = fakeCenter([itemA()], { [OLD]: detailA() })
    const question = '合成规格与数量是否已核实？'
    const saveNote = vi.fn(async (id: string, body: { question: string; result?: string }) => {
      const current = state.details[id] ?? Object.values(state.details)[0]!
      const note = {
        note_id: 'vn-1', entity_id: id, entity_type: 'workbench_opportunity' as const, question: body.question, result: 'partial' as const,
        result_label: '部分核实', note: '规格已核对，数量待确认', evidence_ref: '邮件 #7', follow_up: null, operator: '测试运营', recorded_at: meta.as_of,
      }
      const next = { ...current, notes: [...(current.notes ?? []), note] } // 内部核查：不改版本，也不产生买家确认
      state.details[id] = next
      return env({ note, opportunity: next, replayed: false })
    })
    const notesApi = real as unknown as { opportunityNotes?: unknown }
    notesApi.opportunityNotes = { saveNote }
    try {
      real.opportunityCenter = center
      install(async () => capabilityOk)
      const { at } = open(`/app/opportunities?mode=real&selected=${OLD}`)
      await screen.findAllByText('第 3 版')
      expect(detailRead).toHaveBeenCalledWith(OLD)
      const section = () => document.querySelector<HTMLElement>('[aria-labelledby="vn-notes"]')!
      const fieldValue = (label: string) => [...document.querySelectorAll('dt')].find((dt) => dt.textContent === label)?.nextElementSibling?.textContent
      const confirmedBefore = fieldValue('买家确认')
      expect(confirmedBefore).not.toBe('是')
      expect(section().querySelector('h3')?.textContent).toBe('运营核查记录 共 0 条')

      await user.click(screen.getByRole('button', { name: '记录核查结果' }))
      type(/^核查问题/, question)
      type(/^证据出处/, '邮件 #7')
      type(/^操作人/, '测试运营')
      await user.click(screen.getByRole('button', { name: '保存核查记录' }))

      await waitFor(() => expect(saveNote).toHaveBeenCalledTimes(1))
      expect(saveNote.mock.calls[0]![0]).toBe(OLD) // 请求仍指向地址里的旧引用
      expect(saveNote.mock.calls[0]![1].result).toBe('partial')
      // 保存后抽屉原地更新，不必刷新页面
      expect(await within(section()).findByText(question)).toBeInTheDocument()
      expect(section().querySelector('h3')?.textContent).toBe('运营核查记录 共 1 条')
      expect(at()).toContain(`selected=${OLD}`) // 地址不改写
      // 内部核查不升级为买家确认：买家确认的显示与商机版本都没变
      expect(fieldValue('买家确认')).toBe(confirmedBefore)
      expect(state.details[OLD]?.version).toBe(3)
      expect(screen.getAllByText('第 3 版').length).toBeGreaterThan(0)
    } finally {
      delete notesApi.opportunityNotes
    }
  })

  it('必填项留空时不提交，逐项提示', async () => {
    const user = userEvent.setup()
    const { submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '供应商报价', 'quote')
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    expect(screen.getAllByRole('alert').map((alert) => alert.textContent)).toEqual(['请填写这一项', '请填写这一项', '请填写这一项', '请填写这一项'])
    expect(screen.getByRole('button', { name: '确认提交' })).toBeEnabled()
    expect(submitAction).not.toHaveBeenCalled()
  })

  it('网络失败：面板留在原地、已填内容不丢；再次提交复用同一个幂等键', async () => {
    const user = userEvent.setup()
    const { state, submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    submitAction.mockImplementation(async (id, body) => {
      const before = state.details[id]!
      const next = { ...before, version: before.version + 1 }
      state.details[id] = next
      return env({ action: record(body), opportunity: next })
    })
    submitAction.mockRejectedValueOnce(new ApiError('network', '合成网络失败', 0, ''))
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '供应商报价', 'quote')
    fillQuote()
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await within(panelOf('quote')!).findByText('提交未成功')
    expect(within(panelOf('quote')!).getByText('合成网络失败')).toBeInTheDocument()
    expect((field(/^供应商\s*\*$/) as HTMLInputElement).value).toBe('甲供应商')
    expect(screen.queryByText(/已登记：/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：供应商报价。/)
    expect(submitAction).toHaveBeenCalledTimes(2)
    expect(submitAction.mock.calls[1]).toEqual(submitAction.mock.calls[0])
  })

  it('版本冲突（409）：重新读取详情并提示核对，表单内容保留；按新版本重新提交时换新的幂等键', async () => {
    const user = userEvent.setup()
    const { state, detail: detailRead, submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    submitAction.mockImplementation(async (id, body) => env({ action: record(body), opportunity: state.details[id]! }))
    submitAction.mockRejectedValueOnce(new ApiError('version_conflict', '商机已是新版本，请重新读取详情', 409, 'req-1'))
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '供应商报价', 'quote')
    fillQuote()
    // 另一处已把商机改到第 4 版
    state.details[A] = { ...detailA(), version: 4 }
    const reads = detailRead.mock.calls.length
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/商机已被更新，正在重新读取。请核对最新记录后重新提交。/)
    await screen.findByText(/当前为第 4 版，表单内容已保留。/)
    expect(detailRead.mock.calls.length).toBe(reads + 1)
    expect((field(/^供应商\s*\*$/) as HTMLInputElement).value).toBe('甲供应商')
    expect(within(panelOf('quote')!).queryByText('提交未成功')).not.toBeInTheDocument()
    expect(screen.queryByText(/已登记：/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：供应商报价。/)
    const first = submitAction.mock.calls[0]![1]
    const second = submitAction.mock.calls[1]![1]
    expect(first.expected_version).toBe(3)
    expect(second.expected_version).toBe(4)
    expect(second.idempotency_key).not.toBe(first.idempotency_key)
    expect(second).toMatchObject({ supplier: '甲供应商' })
  })

  it('服务端按业务规则拒绝（422）：原因留在面板里，不算已登记', async () => {
    const user = userEvent.setup()
    const { submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    submitAction.mockRejectedValue(new ApiError('action_not_allowed', '确认方 合成买方 与候选的付款方身份不符', 422, 'req-2'))
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '买家确认', 'buyer_confirmation')
    fillConfirmation()
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    const panel = panelOf('buyer_confirmation')!
    await within(panel).findByText('提交未成功')
    expect(within(panel).getByText('确认方 合成买方 与候选的付款方身份不符')).toBeInTheDocument()
    expect(within(panel).getByText('code=action_not_allowed · HTTP 422 · request_id=req-2')).toBeInTheDocument()
    expect(screen.queryByText(/已登记：/)).not.toBeInTheDocument()
  })
})

describe('拖放与键盘入口', () => {
  it('拖放：确认期间目标列顶部显示占位、源列不显示卡片；返回或失败即回到原位，失败后重试成功直接落位', async () => {
    const user = userEvent.setup()
    const { state, submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    const landInVerified = async (id: string, body: ManageActionBody) => {
      const before = state.details[id]!
      const next = { ...before, version: before.version + 1, status: 'verified' as const }
      state.details[id] = next
      state.items = state.items.map((item) => (item.id === id ? { ...item, status: 'verified' as const } : item))
      return env({ action: record(body), opportunity: next })
    }
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real&view=board')
    const card = await waitFor(() => {
      const link = cardIn(column('passed'), TITLE_A)
      expect(link).toBeInTheDocument()
      return link!
    })
    expect(card.closest('li')).toHaveAttribute('draggable', 'true')
    const confirm = () => within(panelOf('buyer_confirmation')!).getByRole('button', { name: '确认移到「已确认」' })
    const dropOnVerified = async () => {
      drop(column('passed'), column('verified'), TITLE_A)
      await waitFor(() => expect(movingCard()).not.toBeNull())
      await waitFor(() => expect(panelOf('buyer_confirmation')).not.toBeNull())
    }

    // 目标列是空的：占位照样显示在列顶
    await dropOnVerified()
    expect(movingCard()).toHaveAttribute('aria-label', `待确认移入：${TITLE_A}`)
    expect(movingCard()).toHaveTextContent('待确认移入 · 确认提交后才生效')
    expect(column('verified')).toContainElement(movingCard()!)
    expect(cardIn(column('passed'), TITLE_A)).not.toBeInTheDocument()
    expect(panelOf('buyer_confirmation')).toHaveTextContent('提交后商机从「筛选通过」移到「已确认」。')

    // 返回：占位撤掉，卡片回到原列，面板关掉
    await user.click(within(panelOf('buyer_confirmation')!).getByRole('button', { name: '返回' }))
    await waitFor(() => expect(movingCard()).toBeNull())
    expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument()
    expect(anyPanel()).toBeNull()

    // 失败：同样回到原位；面板留在抽屉里，可直接重试
    await dropOnVerified()
    fillConfirmation()
    submitAction.mockRejectedValueOnce(new ApiError('network', '合成网络失败', 0, ''))
    await user.click(confirm())
    await within(panelOf('buyer_confirmation')!).findByText('提交未成功')
    await waitFor(() => expect(movingCard()).toBeNull())
    expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument()
    expect(cardIn(column('verified'), TITLE_A)).not.toBeInTheDocument()

    // 同一面板重试成功：没有新的拖放就没有占位，卡片按服务端刷新直接出现在新列，两列计数随之更新
    submitAction.mockImplementation(landInVerified)
    await user.click(confirm())
    await waitFor(() => expect(cardIn(column('verified'), TITLE_A)).toBeInTheDocument())
    expect(movingCard()).toBeNull()
    await waitFor(() => expect(cardIn(column('passed'), TITLE_A)).not.toBeInTheDocument())
    await waitFor(() => expect(totalOf(column('verified'))).toBe('1'))
    await waitFor(() => expect(totalOf(column('passed'))).toBe('0'))
    await screen.findByText(/已登记：买家确认。/)
    expect(submitAction).toHaveBeenCalledTimes(2)
    expect(submitAction.mock.calls[1]).toEqual(submitAction.mock.calls[0])
    expect(submitAction.mock.calls[0]![1]).toMatchObject({ action: 'buyer_confirmation', expected_version: 3, task_id: 7, organization: '合成买方', spec: '规格甲', quantity: 100 })
    await screen.findAllByText('第 4 版')
  })

  it('拖放成功：刷新完成之前占位显示「已提交」、源列不显示卡片；各列按服务端刷新完才撤掉占位', async () => {
    const user = userEvent.setup()
    const { state, submitAction, hold, center } = fakeCenter([itemA()], { [A]: detailA() })
    submitAction.mockImplementation(async (id, body) => {
      const before = state.details[id]!
      const next = { ...before, version: before.version + 1, status: 'verified' as const }
      state.details[id] = next
      state.items = state.items.map((item) => (item.id === id ? { ...item, status: 'verified' as const } : item))
      return env({ action: record(body), opportunity: next })
    })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real&view=board')
    await waitFor(() => expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument())
    drop(column('passed'), column('verified'), TITLE_A)
    await waitFor(() => expect(panelOf('buyer_confirmation')).not.toBeNull())
    await waitFor(() => expect(movingCard()).not.toBeNull())
    fillConfirmation()
    let resume: () => void = () => undefined
    hold(new Promise<void>((release) => {
      resume = release
    }))
    await user.click(within(panelOf('buyer_confirmation')!).getByRole('button', { name: '确认移到「已确认」' }))
    // 列表读取被挡住：提交已成功但各列还没刷新，占位改为「已提交」，卡片仍不在源列
    await waitFor(() => expect(movingCard()).toHaveTextContent('已提交，正在刷新…'))
    expect(cardIn(column('passed'), TITLE_A)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '确认移到「已确认」' })).not.toBeInTheDocument()
    resume()
    await waitFor(() => expect(cardIn(column('verified'), TITLE_A)).toBeInTheDocument())
    await waitFor(() => expect(movingCard()).toBeNull())
    expect(cardIn(column('passed'), TITLE_A)).not.toBeInTheDocument()
    expect(totalOf(column('verified'))).toBe('1')
    expect(totalOf(column('passed'))).toBe('0')
    await screen.findByText(/已登记：买家确认。/)
    await screen.findAllByText('第 4 版')
  })

  it('键盘入口与拖放打开同一个确认面板，表单字段一致；拖到没有可用动作的列时面板里说明原因', async () => {
    const user = userEvent.setup()
    // 任务已有买家确认：买家确认不再可执行，是「已确认」列唯一的候选动作
    const confirmed: ManageOpportunityDetail = detailA({
      actions: OPEN_TASK.map((entry) => (entry.action === 'buyer_confirmation' ? act('buyer_confirmation', false, '任务 #7 已有买家确认') : entry)),
    })
    const { submitAction, center } = fakeCenter([itemA()], { [A]: confirmed })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real&view=board')
    const operate = await waitFor(() => {
      const button = within(column('passed')).getByRole('button', { name: `操作商机 ${TITLE_A}` })
      expect(button).toBeInTheDocument()
      return button
    })
    operate.focus()
    await user.keyboard('{Enter}')
    // 打开后焦点落在动作区；下一个可聚焦的是第一个允许的动作（开验证任务被禁用，跳过）
    const region = await screen.findByRole('region', { name: /可执行动作/ })
    await waitFor(() => expect(region).toHaveFocus())
    expect(within(region).getByRole('button', { name: '买家确认' })).toBeDisabled()
    await user.keyboard('{Tab}{Enter}')
    await waitFor(() => expect(panelOf('quote')).not.toBeNull())
    const byKeyboard = labelsOf(panelOf('quote')!)
    expect(byKeyboard).toEqual(['报价角色', '供应商', '报价规格', '证据引用', '单价', '币种', '起订量', '数量', '数量下限', '数量上限', '有效期至', '交付条件', '操作人', '发生时间', '记录为', '备注', '理由'])
    expect(panelOf('quote')).toHaveTextContent('作用于任务 #7。带当前版本（第 3 版）提交。')
    await user.click(within(panelOf('quote')!).getByRole('button', { name: '返回' }))
    await waitFor(() => expect(anyPanel()).toBeNull())
    expect(screen.getByRole('region', { name: /可执行动作/ })).toHaveTextContent('第 3 版')

    // 拖到「已确认」：唯一的候选动作不可执行时，同一个面板里说明原因，没有提交入口
    drop(column('passed'), column('verified'), TITLE_A)
    await waitFor(() => expect(panelOf('buyer_confirmation')).not.toBeNull())
    expect(panelOf('buyer_confirmation')).toHaveTextContent('这个动作现在不能执行：任务 #7 已有买家确认')
    expect(within(panelOf('buyer_confirmation')!).queryByRole('button', { name: /确认/ })).not.toBeInTheDocument()
    await user.click(within(panelOf('buyer_confirmation')!).getByRole('button', { name: '返回' }))
    await waitFor(() => expect(anyPanel()).toBeNull())
    await waitFor(() => expect(movingCard()).toBeNull())
    expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument()
    expect(submitAction).not.toHaveBeenCalled()
  })
})

describe('Demo、时间与报价', () => {
  it('Demo 文本按纯文本显示，不当 HTML；点开才读取；不可查看的说明原因且不读取', async () => {
    const user = userEvent.setup()
    const DEMO_TEXT = '<img src=x onerror="alert(1)">\n第一行 <b>加粗</b> & <script>alert(2)</script>'
    const { demo, center } = fakeCenter([itemA()], {
      [A]: detailA({
        timeline: [
          entry({ kind: 'task_opened' }),
          entry({ event_id: 'evt-demo', event_type: 'demo', event_type_label: '留存 Demo', role: 'operator', role_label: '运营', summary: '留存 Demo「合成方案」', at: '2026-12-03T02:00:00Z', demo: { openable: true, problem: null, title: '合成方案' } }),
          entry({ event_id: 'evt-demo-2', event_type: 'demo', event_type_label: '留存 Demo', role: 'operator', role_label: '运营', summary: '留存 Demo「旧方案」', at: '2026-12-04T02:00:00Z', demo: { openable: false, problem: '原件已改动', title: '旧方案' } }),
        ],
      }),
    })
    demo.mockImplementation(async (_id, eventId) => env<ManageDemoContent>({ content: DEMO_TEXT, event_id: eventId, openable: true, problem: null, recorded_at: AT, task_id: 7, title: '合成方案' }))
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await screen.findAllByText('第 3 版')
    expect(screen.getByText(/Demo「旧方案」不可查看：原件已改动/)).toBeInTheDocument()
    expect(demo).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '查看 Demo：合成方案' }))
    const content = await waitFor(() => {
      const node = document.querySelector<HTMLElement>('[data-demo-content]')
      expect(node).not.toBeNull()
      return node!
    })
    expect(content.textContent).toBe(DEMO_TEXT)
    expect(content.querySelectorAll('img, b, script').length).toBe(0)
    expect(demo).toHaveBeenCalledTimes(1)
    expect(demo).toHaveBeenCalledWith(A, 'evt-demo')
  })

  it('北京时间墙钟值换算成 UTC 的 ISO 时刻：不随浏览器时区变化，与 formatBeijing 互为逆运算', () => {
    expect(beijingToIso('2026-12-07T12:00')).toBe('2026-12-07T04:00:00.000Z')
    // 时间选择器给出带秒的规范形式时同样成立
    expect(beijingToIso('2026-12-07T12:00:30')).toBe('2026-12-07T04:00:30.000Z')
    expect(beijingToIso('2027-01-01T00:00:00')).toBe('2026-12-31T16:00:00.000Z')
    expect(formatBeijing(beijingToIso('2026-12-07T23:59'))).toBe('2026-12-07 23:59')
  })

  it('发生时间与有效期至是时间选择器，按北京时间换算后发送；期限同样', async () => {
    const user = userEvent.setup()
    const { state, submitAction, center } = fakeCenter(
      [itemA(), itemB()],
      { [A]: detailA(), [B]: detail(itemB(), { actions: NO_TASK, missing: [{ field: 'tasks', reason: 'no_task' }] }) },
    )
    submitAction.mockImplementation(async (id, body) => env({ action: record(body), opportunity: state.details[id]! }))
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '供应商报价', 'quote')
    fillQuote()
    expect(field(/^有效期至/)).toHaveAttribute('type', 'datetime-local')
    expect(field(/^发生时间/)).toHaveAttribute('type', 'datetime-local')
    expect(screen.getByText('北京时间，须晚于报价时刻')).toBeInTheDocument()
    type(/^发生时间/, '2026-12-07T12:00:00')
    type(/^有效期至/, '2026-12-14T18:30:00')
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：供应商报价。/)
    expect(submitAction.mock.calls[0]![1]).toMatchObject({ at: '2026-12-07T04:00:00.000Z', valid_until: '2026-12-14T10:30:00.000Z' })

    cleanupRender(`/app/opportunities?mode=real&selected=${B}`)
    await pick(user, '开验证任务', 'open_task')
    expect(field(/^期限/)).toHaveAttribute('type', 'datetime-local')
    type(/^操作人/, '测试运营')
    type(/^要消除的疑问/, '核实买家的规格与数量')
    type(/^期限/, '2026-12-20T09:00:00')
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：开验证任务。/)
    expect(submitAction.mock.calls[1]).toEqual([B, {
      action: 'open_task', operator: '测试运营', expected_version: 0, task_kind: 'inquiry',
      question: '核实买家的规格与数量', due_at: '2026-12-20T01:00:00.000Z', idempotency_key: expect.any(String),
    }])
  })

  it('推进时引用的报价：只列同一任务的报价、标签是服务端原摘要、不预选也不按文案禁用；留空不提交，被拒后可换一条再用新的幂等键提交', async () => {
    const user = userEvent.setup()
    const Q1 = '甲供应商 · 规格甲 · 数量 100 · 单价 9 CNY · 交付 DDP · 有效报价'
    // 规格里带着「无效报价」四个字：按文案判断会把它误标成无效
    const Q2 = '乙供应商 · 规格甲（对照上次的无效报价） · 数量 100 · 单价 8 CNY · 交付 DDP · 有效报价'
    const Q3 = '丙供应商 · 规格乙 · 数量 50 · 单价 7 CNY · 交付 DDP · 无效报价：缺币种'
    const { submitAction, center } = fakeCenter([itemA()], {
      [A]: detailA({
        actions: OPEN_TASK.map((entry) => (entry.action === 'advance' ? act('advance', true) : entry)),
        timeline: [
          entry({ kind: 'task_opened' }),
          entry({ event_id: 'evt-q1', event_type: 'quote', event_type_label: '供应商报价', at: '2026-12-03T02:00:00Z', summary: Q1 }),
          entry({ event_id: 'evt-q2', event_type: 'quote', event_type_label: '供应商报价', at: '2026-12-04T02:00:00Z', summary: Q2 }),
          // 另一个任务的报价不在本任务的选项里
          entry({ event_id: 'evt-q3', event_type: 'quote', event_type_label: '供应商报价', at: '2026-12-05T02:00:00Z', summary: Q3, task_id: 8 }),
        ],
      }),
    })
    submitAction.mockImplementation(async (_id, body) => env({ action: record(body), opportunity: { ...detailA(), version: 4 } }))
    submitAction.mockRejectedValueOnce(new ApiError('action_not_allowed', '报价 evt-q2 不是有效报价（缺交付条款）：不能据此推进', 422, 'req-9'))
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open(`/app/opportunities?mode=real&selected=${A}`)
    await pick(user, '买家推进', 'advance')
    const select = field(/^引用的报价/) as HTMLSelectElement
    const options = () => Array.from(select.options).map((option) => [option.value, option.textContent, option.disabled])
    expect(options()).toEqual([
      ['', '请选择要引用的报价', false],
      ['evt-q1', Q1, false],
      ['evt-q2', Q2, false],
    ])
    expect(select.value).toBe('')
    expect(screen.getByText('能否据此推进由服务端在提交时校验，不能推进时会说明原因')).toBeInTheDocument()

    type(/^推进方/, '合成买方')
    type(/^证据引用/, '邮件 #3')
    type(/^操作人/, '测试运营')
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    expect(within(panelOf('advance')!).getByRole('alert')).toHaveTextContent('请填写这一项')
    expect(submitAction).not.toHaveBeenCalled()

    await user.selectOptions(select, 'evt-q2')
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    const panel = panelOf('advance')!
    await within(panel).findByText('提交未成功')
    expect(within(panel).getByText('报价 evt-q2 不是有效报价（缺交付条款）：不能据此推进')).toBeInTheDocument()
    // 被拒后仍不禁用、不改写标签；已选之后占位项不再列出（该项必填）
    expect(options()).toEqual([['evt-q1', Q1, false], ['evt-q2', Q2, false]])

    await user.selectOptions(select, 'evt-q1')
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：买家推进。/)
    const first = submitAction.mock.calls[0]![1]
    const second = submitAction.mock.calls[1]![1]
    expect(first).toMatchObject({ action: 'advance', quote_event_id: 'evt-q2', next_step: 'sample', role: 'buyer', organization: '合成买方', expected_version: 3 })
    expect(second).toMatchObject({ action: 'advance', quote_event_id: 'evt-q1', expected_version: 3 })
    expect(second.idempotency_key).not.toBe(first.idempotency_key)
  })
})

describe('关闭抽屉后不残留', () => {
  // 关闭抽屉的三种方式：Esc 与点遮罩经组件的关闭回调，浏览器返回只是地址回退、不经过任何回调。
  // 三种都只是去掉地址里的 selected，所以拖放预演、面板与提示不能只靠 selected 挡住显示
  const CLOSE: { name: string; close: (user: User) => Promise<void> }[] = [
    { name: 'Esc', close: async (user) => { await user.keyboard('{Escape}') } },
    { name: '点遮罩', close: async (user) => { await user.click(document.querySelector<HTMLElement>('[data-slot="sheet-overlay"]')!) } },
    { name: '浏览器返回', close: async (user) => { await user.click(screen.getByRole('button', { name: '测试：浏览器返回', hidden: true })) } },
  ]
  const closed = async () => {
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  }
  /** 「筛选通过」列里这张卡片的「操作」入口；看板读取完成后才渲染 */
  const operateOf = () => within(column('passed')).findByRole('button', { name: `操作商机 ${TITLE_A}` })
  /** 重新打开后的一轮新的查看：详情已渲染，没有占位、不限定目标列、没有面板 */
  const freshOpen = async () => {
    await screen.findAllByText('第 3 版')
    expect(movingCard()).toBeNull()
    expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument()
    expect(cardIn(column('verified'), TITLE_A)).not.toBeInTheDocument()
    expect(document.querySelector('[data-actions-target]')).toBeNull()
    expect(screen.getByRole('region', { name: /可执行动作/ })).toBeInTheDocument()
    expect(anyPanel()).toBeNull()
  }

  it.each(CLOSE)('拖放确认期间关闭抽屉（$name）：占位撤掉、卡片回原位；重新打开同一张卡片不恢复已取消的拖放', async ({ close }) => {
    const user = userEvent.setup()
    const { submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real&view=board', { back: true })
    await waitFor(() => expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument())
    drop(column('passed'), column('verified'), TITLE_A)
    await waitFor(() => expect(panelOf('buyer_confirmation')).not.toBeNull())
    expect(movingCard()).not.toBeNull()

    await close(user)
    await closed()
    await waitFor(() => expect(movingCard()).toBeNull())
    expect(cardIn(column('passed'), TITLE_A)).toBeInTheDocument()

    await user.click(cardIn(column('passed'), TITLE_A)!)
    await freshOpen()
    expect(submitAction).not.toHaveBeenCalled()
  })

  it.each(CLOSE)('面板还开着时关闭抽屉（$name）：重新打开同一张卡片不自动打开面板', async ({ close }) => {
    const user = userEvent.setup()
    const { submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real&view=board', { back: true })
    const operate = await operateOf()
    operate.focus()
    await user.keyboard('{Enter}')
    await pick(user, '供应商报价', 'quote')
    type(/^供应商\s*\*$/, '甲供应商')

    await close(user)
    await closed()
    expect(anyPanel()).toBeNull()

    operate.focus()
    await user.keyboard('{Enter}')
    await freshOpen()
    expect(submitAction).not.toHaveBeenCalled()
  })

  it('提交成功后的已登记提示只留在那一次打开里：关闭抽屉后重新打开同一张卡片不再显示', async () => {
    const user = userEvent.setup()
    const { state, submitAction, center } = fakeCenter([itemA()], { [A]: detailA() })
    submitAction.mockImplementation(async (id, body) => {
      const next = { ...state.details[id]!, version: state.details[id]!.version + 1 }
      state.details[id] = next
      return env({ action: record(body), opportunity: next })
    })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real')
    const link = async () => within(await screen.findByRole('table')).getByRole('link', { name: `查看商机 ${TITLE_A}` })
    await user.click(await link())
    await pick(user, '供应商报价', 'quote')
    fillQuote()
    await user.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText(/已登记：供应商报价。/)

    await user.keyboard('{Escape}')
    await closed()
    await user.click(await link())
    await screen.findAllByText('第 4 版')
    expect(screen.queryByText(/已登记：/)).not.toBeInTheDocument()
    expect(anyPanel()).toBeNull()
  })
})

describe('博主线业务首屏（I4 复验 · 可信业务资料）', () => {
  const MAT = {
    scope: 'workbench_opportunity' as const,
    subject: 'simulated/["creator","syn","@syncreator","syn-1"]',
    title: '合成夹具 · 观众追问制作方法',
    source: { platform: 'SynTube', publisher: '@syncreator' },
    primary_link: { label: '查看视频及代表性追问', url: 'https://video.example.test/watch?v=syn1' },
    judgment: '已观察到学习需求，购买套件的意愿未知。',
    facts: [{ text: '同一条视频下有 5 位观众追问夹具的制作或调节。', url: null },
            { text: '视频简介只介绍原理，未提供图纸或尺寸。', url: null }],
    question: {
      text: '同款夹具的制作和调节问题是否已经得到解答？',
      links: [{ label: '打开博主频道', url: 'https://video.example.test/@syncreator' }],
    },
    basis: '合成核查记录（测试）',
    recorded_at: '2026-12-09',
    operator: '合成运营',
    manifest_file: 'syn-materials.json',
    manifest_sha256: 'c'.repeat(64),
  }

  it('列表行与抽屉按业务口径：业务标题、平台 · 发布者、已知事实与当前核查问题；技术 ID 折叠，核查按钮在首屏', async () => {
    const user = userEvent.setup()
    const withMaterial = { ...item(A, 'pending', '@syncreator · 信号 5 条 · 阶段 verify', { path_type: 'creator' as const, buyer: '@syncreator' }), material: MAT }
    const { center } = fakeCenter([withMaterial], {
      [A]: detail(withMaterial, { notes: [] }),
    })
    real.opportunityCenter = center
    install(async () => capabilityOk)
    open('/app/opportunities?mode=real')
    // 列表行：业务标题、来源行与下一步问题；记录标题与连接器名不出现
    const table = await screen.findByRole('table')
    expect(within(table).getByText('合成夹具 · 观众追问制作方法')).toBeInTheDocument()
    expect(within(table).getByText('SynTube · @syncreator')).toBeInTheDocument()
    expect(within(table).getByText('下一步：同款夹具的制作和调节问题是否已经得到解答？')).toBeInTheDocument()
    expect(within(table).queryByText('@syncreator · 信号 5 条 · 阶段 verify')).not.toBeInTheDocument()
    expect(within(table).queryByText(new RegExp(A))).not.toBeInTheDocument()

    await user.click(within(table).getByRole('link', { name: '查看商机 合成夹具 · 观众追问制作方法' }))
    // 抽屉：标题与来源行按业务口径；业务首屏块含判断、依据、下一步与核查按钮
    expect(await screen.findByRole('heading', { name: '合成夹具 · 观众追问制作方法' })).toBeInTheDocument()
    const block = document.querySelector<HTMLElement>('[data-business-block]')!
    expect(block).not.toBeNull()
    // 复检三要素：块顶速览条含核查主按钮 + 问题全文 + 原文主入口
    const bar = block.querySelector('[data-verify-primary]')
    expect(bar?.textContent).toContain('记录核查结果')
    expect(bar?.textContent).toContain('同款夹具的制作和调节问题是否已经得到解答？')
    expect(bar?.querySelector('[data-verify-original]')?.getAttribute('href')).toBe('https://video.example.test/watch?v=syn1')
    expect(screen.getAllByRole('button', { name: '记录核查结果' }).length).toBe(1)
    expect(screen.getAllByRole('link', { name: '查看视频及代表性追问 ↗' }).length).toBe(1)
    expect(within(block).getByText('已观察到学习需求，购买套件的意愿未知。')).toBeInTheDocument()
    expect(within(block).getByText('同一条视频下有 5 位观众追问夹具的制作或调节。')).toBeInTheDocument()
    expect(within(block).getByRole('link', { name: '查看视频及代表性追问 ↗' })).toHaveAttribute('href', 'https://video.example.test/watch?v=syn1')
    expect(within(block).getByRole('link', { name: '打开博主频道 ↗' })).toHaveAttribute('href', 'https://video.example.test/@syncreator')
    // 表单预填同一个问题；只有一张核查表单（不再重复出现在详情尾部）
    await user.click(within(block).getByRole('button', { name: '记录核查结果' }))
    expect(screen.getByLabelText(/^核查问题/)).toHaveValue('同款夹具的制作和调节问题是否已经得到解答？')
    expect(document.querySelectorAll('[aria-labelledby="vn-notes"]').length).toBe(1)
    // 技术 ID 折叠：业务首屏块里没有商机 ID，展开该块的追溯信息才可见
    expect(within(block).queryByText(new RegExp(A.slice(1)))).not.toBeInTheDocument()
    await user.click(within(block).getByRole('button', { name: '查看追溯信息' }))
    expect(await within(block).findByText(A)).toBeInTheDocument()
    expect(within(block).getByText('合成核查记录（测试）')).toBeInTheDocument()
  })
})
