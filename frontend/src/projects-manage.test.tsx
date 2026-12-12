import { useEffect } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { unconfiguredApi } from './api/unconfigured'
import {
  ApiError,
  type AdminApi,
  type AdminProjectsData,
  type Capability,
  type Envelope,
  type ManageOpportunitiesData,
  type ManageOpportunityDetail,
  type OpportunityCenterApi,
  type OpportunityQuery,
  type ProjectActionBody,
  type ProjectCenterApi,
  type ProjectDetail,
  type ProjectEnvelope,
  type ProjectQuery,
  type ProjectWriteResult,
} from './api'
import {
  CONFLICTED,
  DELIVERED,
  FORM_PRIMARY,
  HANDOVER,
  IMPLEMENTING,
  OPP,
  OPP2,
  OPP3,
  OPP4,
  PRJ,
  PRJ2,
  PRJ3,
  PRJ4,
  env,
  opportunity,
  summaryOf,
  writeResult,
} from './test/project-fixtures'

// M7 项目管理界面专项测试：列表状态、详情各区块、合法动作、重复点击、冲突刷新、实际收支登记、未开放管理与双向定位、启动实施。
// 全部是合成桩（内存里的项目、详情与提交结果，样本在 test/project-fixtures.ts，形状取自 A 的契约），不含真实、演示服务或回放数据；
// 生产的 live 请求形状在 projects.test.tsx 里另测。

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}

/**
 * 测试专用的「换一条商机」：抽屉不关，直接把地址换成另一条选中的商机。
 * 只改地址，不经过界面上的关闭，也没有抽屉外的点击（点到抽屉外本身就是关闭）
 */
function Jumps({ onReady }: { onReady: (go: (to: string) => void) => void }) {
  const navigate = useNavigate()
  useEffect(() => {
    onReady((to) => void navigate(to))
  }, [navigate, onReady])
  return null
}

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const jump: { go: null | ((to: string) => void) } = { go: null }
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        <Jumps onReady={(go) => { jump.go = go }} />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const at = () => decodeURIComponent(screen.getByTestId('location').textContent ?? '')
  /** 换到另一个地址：同一棵树、同一个抽屉实例 */
  const go = (to: string) => act(async () => {
    jump.go?.(to)
  })
  return { ...utils, at, search: () => new URLSearchParams(at().split('?')[1] ?? ''), go }
}

/** 示例构建与未配置客户端的只读属性在测试里按可写对象注入；生产代码不经过这里 */
type MutableApi = { manage?: AdminApi; projects?: ProjectCenterApi; opportunityCenter?: OpportunityCenterApi }
const real = unconfiguredApi as unknown as MutableApi

beforeEach(() => {
  localStorage.clear()
})
afterEach(() => {
  delete real.projects
  delete real.opportunityCenter
  delete real.manage
  vi.restoreAllMocks()
})

const capabilityOk: Capability = {
  write_enabled: true,
  reason_code: null,
  reason: null,
  csrf_token: 'tk-1',
  replay_only: true,
  frozen_report: true,
  scheduler: { automatic: true, interval_seconds: 30, state: 'running', last_tick_at: '2026-12-08T02:59:30Z', last_error: null },
  scouts: 1,
}
/** 未开放管理的实例：服务端对项目读写一律 503，页面不读取 */
const capabilityReadOnly: Capability = { ...capabilityOk, write_enabled: false, reason_code: 'admin_not_configured', reason: '未配置管理工作台', csrf_token: null }

/**
 * 合成的项目服务：项目放在内存里，用例直接改写来模拟服务端的新状态；提交结果由用例决定。
 * hold 让之后的读取停住，用来看加载态与挂起期间的重复点击。
 */
function fakeProjects(details: ProjectDetail[]) {
  const state = { details, failDetail: false }
  let holdList: Promise<void> | null = null
  let holdDetail: Promise<void> | null = null
  const list = vi.fn(async (query: ProjectQuery): Promise<ProjectEnvelope<AdminProjectsData>> => {
    if (holdList) await holdList
    let rows = state.details
    if (query.stage) rows = rows.filter((p) => p.stage === query.stage)
    const q = query.q?.trim().toLowerCase() ?? ''
    if (q) rows = rows.filter((p) => [p.title, p.owner, p.confirmed_scope, p.maintenance_owner].join(' ').toLowerCase().includes(q))
    return env({ items: rows.slice((query.page - 1) * query.page_size, query.page * query.page_size).map(summaryOf), total: rows.length, page: query.page, page_size: query.page_size })
  })
  const detailRead = vi.fn(async (id: string): Promise<ProjectEnvelope<ProjectDetail>> => {
    if (holdDetail) await holdDetail
    if (state.failDetail) throw new ApiError('network', '无法连接服务，请确认本机 API 已启动')
    const found = state.details.find((p) => p.id === id)
    if (!found) throw new ApiError('project_not_found', '项目不存在', 404, 'req-0')
    return env(found)
  })
  const write = vi.fn<(id: string, body: ProjectActionBody) => Promise<ProjectEnvelope<ProjectWriteResult>>>()
  const center: ProjectCenterApi = { list, detail: (id) => detailRead(id), act: (id, body) => write(id, body) }
  return {
    state,
    list,
    detail: detailRead,
    write,
    center,
    hold: {
      list: (promise: Promise<void> | null) => {
        holdList = promise
      },
      detail: (promise: Promise<void> | null) => {
        holdDetail = promise
      },
    },
  }
}

/** 真实模式下注入能力发现与项目客户端。其余管理接口不属于项目页面，未注入 */
function install(center: ProjectCenterApi, capability: () => Promise<Capability> = async () => capabilityOk) {
  real.projects = center
  real.manage = { capability } as unknown as AdminApi
}

function fakeOpportunities(details: Record<string, ManageOpportunityDetail>): OpportunityCenterApi {
  return {
    list: async (query: OpportunityQuery): Promise<Envelope<ManageOpportunitiesData>> => ({
      meta: { mode: 'admin', as_of: '2026-12-08T03:00:00Z' },
      data: {
        batches: [],
        data_origin: 'simulated',
        excluded_other_path_type: 0,
        group: null,
        group_by: null,
        groups: null,
        items: [],
        page: query.page ?? 1,
        page_size: query.page_size ?? 20,
        scout_id: null,
        scout_name: null,
        total: 0,
      },
    }),
    detail: async (id) => {
      const found = details[id]
      if (!found) throw new ApiError('not_found', '商机不存在', 404, 'req-0')
      return { data: found, meta: { mode: 'admin', as_of: '2026-12-08T03:00:00Z' } }
    },
    submitAction: vi.fn(),
    demo: vi.fn(),
    scoutQuery: (scoutId) => ({ scout_id: scoutId }),
    scoutScopeOf: (page) => page.scout_id,
    scoutNameOf: (page) => page.scout_name,
  }
}

const region = (name: string) => screen.getByRole('region', { name })
const panelOf = (action: string) => document.querySelector<HTMLElement>(`[data-action-panel="${action}"]`)!
const type = (root: HTMLElement, label: RegExp, value: string) => fireEvent.change(within(root).getByLabelText(label), { target: { value } })
const save = (action: string) => within(panelOf(action)).getByRole('button', { name: '保存' })
const projectLinks = (title: string) => screen.findAllByRole('link', { name: `查看项目 ${title}` })
function fill(root: HTMLElement, entries: [RegExp, string][]) {
  for (const [label, value] of entries) type(root, label, value)
}
function holdUp() {
  let release: () => void = () => {}
  const promise = new Promise<void>((resolve) => {
    release = resolve
  })
  return { promise, release: () => release() }
}
/** 服务端在启动实施之后给出的商机详情：handover 已是已立项（实施中），版本前进。提交之后商机详情重新读取，读到的就是这一份 */
function startedDetail(id: string, title: string): ManageOpportunityDetail {
  return { ...opportunity(id, { ...HANDOVER.eligible, stage: 'implementation', eligible: false }, title), version: 1 }
}
/** 展开启动实施表单，填齐必填项并保存 */
async function submitStartForm(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole('button', { name: '启动实施' }))
  fill(panelOf('start_implementation'), [
    [/^操作人/, '合成运营'],
    [/^实施负责人/, '甲'],
    [/^实施范围/, '500 套'],
    [/^计划交付日/, '2026-12-20'],
    [/^合同编号/, 'HT-1'],
  ])
  await user.click(save('start_implementation'))
}

describe('项目列表', () => {
  it('列出项目：表格与窄屏卡片同源，行链接带列表条件与数据模式，标明管理说明；商机已不在商机中心的项目仍可定位', async () => {
    const gone: ProjectDetail = { ...DELIVERED, id: PRJ2, title: '', path_type: null, opportunity_id: null, opportunity: null }
    const projects = fakeProjects([DELIVERED, gone])
    install(projects.center)
    open('/app/projects?mode=real&stage=delivered')
    const [tableLink] = await projectLinks('合成项目甲')
    expect(tableLink).toHaveAttribute('href', `/app/projects/${PRJ}?list=stage%3Ddelivered&mode=real`)
    // 窄屏卡片的链接文字是项目名，去向与表格行相同
    expect(screen.getByRole('link', { name: '合成项目甲' })).toHaveAttribute('href', `/app/projects/${PRJ}?list=stage%3Ddelivered&mode=real`)
    expect(screen.getByRole('link', { name: '查看商机 合成项目甲' })).toHaveAttribute('href', `/app/opportunities?selected=${OPP}&list=stage%3Ddelivered&mode=real`)
    expect(screen.getAllByText('已不在商机中心').length).toBeGreaterThan(0)
    expect(document.querySelector('[data-manage="true"]')).toHaveTextContent('动作能否执行由服务端')
    expect(projects.list).toHaveBeenCalledTimes(1)
    expect(projects.list.mock.calls[0]![0]).toMatchObject({ stage: 'delivered', page: 1, page_size: 20 })
  })

  it('翻页保留条件并写进地址；改阶段回到第 1 页；清除筛选还原全部', async () => {
    const many = Array.from({ length: 11 }, (_, i): ProjectDetail => ({ ...DELIVERED, id: `prj-${String(i).padStart(20, '0')}`, title: `合成项目${i}` }))
    install(fakeProjects(many).center)
    const user = userEvent.setup()
    const view = open('/app/projects?mode=real&page_size=10')
    await projectLinks('合成项目0')
    expect(screen.queryByRole('link', { name: '查看项目 合成项目10' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '下一页' }))
    await projectLinks('合成项目10')
    expect(view.search().get('page')).toBe('2')
    expect(view.search().get('page_size')).toBe('10')
    expect(screen.getByRole('status')).toHaveTextContent('共 11 条')
    await user.click(screen.getByRole('link', { name: '已交付' }))
    await waitFor(() => expect(view.search().get('stage')).toBe('delivered'))
    expect(view.search().get('page')).toBeNull()
    expect(view.search().get('mode')).toBe('real')
    await user.click(screen.getByRole('button', { name: '清除筛选' }))
    await waitFor(() => expect(view.search().get('stage')).toBeNull())
    expect(screen.getByRole('link', { name: '全部' })).toHaveAttribute('aria-current', 'true')
  })

  it('空态：没有匹配结果时说明并给出清除筛选；未筛选时说明从哪里立项', async () => {
    install(fakeProjects([]).center)
    const user = userEvent.setup()
    const view = open('/app/projects?mode=real&stage=closed')
    expect(await screen.findByText('没有匹配的项目')).toBeInTheDocument()
    await user.click(screen.getAllByRole('button', { name: '清除筛选' })[0]!)
    expect(await screen.findByText('还没有项目')).toBeInTheDocument()
    expect(view.search().get('stage')).toBeNull()
    expect(screen.getByText(/在商机详情里对已验证、有精算估算的商机启动实施后/)).toBeInTheDocument()
  })

  it('加载：首屏显示加载态，读到后换成列表', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    const hold = holdUp()
    projects.hold.list(hold.promise)
    open('/app/projects?mode=real')
    expect(await screen.findByText('正在加载项目列表')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    await act(async () => hold.release())
    expect((await projectLinks('合成项目甲')).length).toBeGreaterThan(0)
  })

  it('错误重试：读取失败给出原因并可重试，重试成功后显示列表', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    // 读取带一次自动重试：持续失败后进入错误态
    const ok = projects.list.getMockImplementation()!
    projects.list.mockRejectedValue(new ApiError('http_500', '服务内部错误', 500))
    const user = userEvent.setup()
    open('/app/projects?mode=real')
    expect(await screen.findByText(/项目列表加载失败/, {}, { timeout: 3000 })).toBeInTheDocument()
    projects.list.mockImplementation(ok)
    await user.click(screen.getByRole('button', { name: /重试/ }))
    expect((await projectLinks('合成项目甲')).length).toBeGreaterThan(0)
  })

  it('键盘：阶段筛选是可聚焦的链接，回车即筛选', async () => {
    install(fakeProjects([DELIVERED]).center)
    const view = open('/app/projects?mode=real')
    const link = (await screen.findAllByRole('link', { name: '维护中' }))[0]!
    link.focus()
    await userEvent.setup().keyboard('{Enter}')
    await waitFor(() => expect(view.search().get('stage')).toBe('maintenance'))
  })
})

describe('项目详情', () => {
  it('展示概况、门槛、当前要求、不可用动作的原因、收益对比与归因、已登记收支与历史；链接保留模式与列表条件', async () => {
    install(fakeProjects([DELIVERED]).center)
    open(`/app/projects/${PRJ}?mode=real&list=stage%3Ddelivered`)
    expect(await screen.findByRole('heading', { name: '合成项目甲' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '返回项目列表' })).toHaveAttribute('href', '/app/projects?stage=delivered&mode=real')
    expect(screen.getByText('合成负责人')).toBeInTheDocument()
    expect(screen.getByText('ver-1')).toBeInTheDocument()
    // 门槛：基准指纹一致；三个阶段的进入条件里，已交付项目的下一步是维护
    expect(document.querySelector('[data-gate="baseline"]')).toHaveAttribute('data-met', 'true')
    expect(document.querySelector('[data-gate="condition-maintenance"]')).toHaveAttribute('data-next', 'true')
    expect(document.querySelector('[data-gate="condition-implementation"]')).not.toHaveAttribute('data-next')
    // 当前要求：已交付的项目看进入维护要交的字段
    expect(region('当前要求')).toHaveTextContent('验收通过或有备注通过')
    expect(region('当前要求')).toHaveTextContent('复购意向选填')
    expect(screen.getByText('不可用：当前阶段为已交付，只有维护中的项目才能记录回访')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '查看商机 合成商机甲' })).toHaveAttribute('href', `/app/opportunities?selected=${OPP}&list=stage%3Ddelivered&mode=real`)
    // 收益对比：净额一行与归因
    expect(screen.getByText('USD 8000 ~ USD 15000')).toBeInTheDocument()
    expect(document.querySelector('[data-net="true"]')).toHaveTextContent('USD 22000')
    expect(document.querySelector('[data-net="true"]')).toHaveTextContent('USD 21300')
    expect(document.querySelector('[data-net="true"]')).toHaveTextContent('USD -700')
    expect(document.querySelector('[data-explained="true"]')).toHaveTextContent('剩余未解释 USD 0')
    expect(screen.getByText('ledger-1')).toBeInTheDocument()
    expect(screen.getByText(/立项后有 1 个更新的估算情景/)).toBeInTheDocument()
    // 历史：旧的在前，带该类事件的主要记录
    const events = document.querySelectorAll('[data-event]')
    expect(Array.from(events).map((e) => e.getAttribute('data-event'))).toEqual(['implementation_started', 'delivery_recorded', 'actuals_recorded'])
    expect(events[1]).toHaveTextContent('验收通过（有备注） · 分两批发出 · 外箱有压痕')
    expect(events[2]).toHaveTextContent('净额 USD 21300')
  })

  it('实施中的项目：当前要求是记录交付要交的字段，收益对比说明还没有可对照的收支，登记收支不可用', async () => {
    install(fakeProjects([IMPLEMENTING]).center)
    open(`/app/projects/${PRJ2}?mode=real`)
    expect(await screen.findByRole('heading', { name: '合成项目乙' })).toBeInTheDocument()
    expect(document.querySelector('[data-gate="condition-delivery"]')).toHaveAttribute('data-next', 'true')
    expect(region('当前要求')).toHaveTextContent('实施范围全部完成并有验收')
    expect(region('当前要求')).toHaveTextContent('物流单号必填')
    expect(region('当前要求')).not.toHaveTextContent('验收人')
    expect(screen.getByText('不可用：须交付后方可登记实际收支')).toBeInTheDocument()
    expect(screen.getByText(/还没有可对照的实际收支/)).toBeInTheDocument()
    expect(screen.getByText('还没有登记。')).toBeInTheDocument()
  })

  it('缺失（404）：给出可返回列表的入口，不显示记录', async () => {
    install(fakeProjects([]).center)
    open(`/app/projects/${PRJ4}?mode=real&list=stage%3Ddelivered`)
    expect(await screen.findByText('找不到该项目', {}, { timeout: 3000 })).toBeInTheDocument()
    expect(screen.getByText(/或商机尚未启动实施/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '返回项目列表' })).toHaveAttribute('href', '/app/projects?stage=delivered&mode=real')
    expect(screen.queryByText('可用动作', { selector: 'h2' })).toBeNull()
  })

  it('错误重试：详情读取失败后可重试，重试成功显示记录', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    const ok = projects.detail.getMockImplementation()!
    projects.detail.mockRejectedValue(new ApiError('http_500', '服务内部错误', 500))
    const user = userEvent.setup()
    open(`/app/projects/${PRJ}?mode=real`)
    expect(await screen.findByText('项目详情加载失败', {}, { timeout: 3000 })).toBeInTheDocument()
    projects.detail.mockImplementation(ok)
    await user.click(screen.getByRole('button', { name: /重试/ }))
    expect(await screen.findByRole('heading', { name: '合成项目甲' })).toBeInTheDocument()
  })

  it('未开放管理的实例：列表与详情都不读取，给说明与服务端原因，没有动作入口', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center, async () => capabilityReadOnly)
    open(`/app/projects/${PRJ}?mode=real`)
    const note = await screen.findByRole('note')
    expect(note).toHaveTextContent('当前服务未开放管理')
    expect(note).toHaveTextContent('服务端原因：admin_not_configured：未配置管理工作台')
    expect(screen.queryByRole('button', { name: '启动返工' })).not.toBeInTheDocument()
    cleanup()
    open('/app/projects?mode=real')
    expect(await screen.findByRole('note')).toHaveTextContent('当前服务未开放管理')
    expect(projects.list).not.toHaveBeenCalled()
    expect(projects.detail).not.toHaveBeenCalled()
  })
})

describe('合法动作', () => {
  it('记录交付：必填、下拉与自定义必填字段先在界面拦下；通过后带当前版本与幂等键提交，记录换成服务端返回的项目', async () => {
    const projects = fakeProjects([IMPLEMENTING])
    install(projects.center)
    const refused = '当前阶段为已交付，只有实施中的项目才能记录交付'
    const delivered: ProjectDetail = {
      ...IMPLEMENTING,
      stage: 'delivered',
      stage_label: '已交付',
      version: 2,
      deliverables: '分两批发出',
      actual_delivery_date: '2026-12-18',
      acceptance_result: 'accepted_with_notes',
      available_actions: IMPLEMENTING.available_actions.map((view) => (view.action === 'record_delivery' ? { ...view, allowed: false, reason: refused } : view)),
    }
    projects.write.mockResolvedValueOnce(env(writeResult(delivered, 'record_delivery')))
    const user = userEvent.setup()
    open(`/app/projects/${PRJ2}?mode=real`)
    await user.click(await screen.findByRole('button', { name: '记录交付' }))
    const panel = panelOf('record_delivery')
    await user.click(save('record_delivery'))
    const alert = within(panel).getByRole('alert')
    for (const problem of ['请填写操作人', '请填写交付物说明', '请填写实际交付日', '请选择验收结果', '请填写验收凭据出处', '请填写物流单号']) {
      expect(alert).toHaveTextContent(problem)
    }
    expect(projects.write).not.toHaveBeenCalled()
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^交付物说明/, '分两批发出'],
      [/^实际交付日/, '2026-12-18'],
      [/^验收凭据出处/, 'signoff-1'],
      [/^物流单号/, 'SF123'],
    ])
    await user.selectOptions(within(panel).getByLabelText(/^验收结果/), 'accepted_with_notes')
    await user.click(save('record_delivery'))
    await waitFor(() => expect(projects.write).toHaveBeenCalledTimes(1))
    expect(projects.write.mock.calls[0]).toEqual([
      PRJ2,
      {
        expected_version: 1,
        operator: '合成运营',
        action: 'record_delivery',
        deliverables: '分两批发出',
        actual_delivery_date: '2026-12-18',
        acceptance_result: 'accepted_with_notes',
        acceptance_evidence_ref: 'signoff-1',
        acceptance_note: '',
        field_values: { 物流单号: 'SF123' },
        idempotency_key: expect.any(String),
      },
    ])
    await screen.findByText('已记录：记录交付')
    await waitFor(() => expect(screen.getByText(`不可用：${refused}`)).toBeInTheDocument())
    expect(document.querySelector('[data-action-panel]')).toBeNull()
  })

  it('重复点击：挂起期间连点保存只提交一次', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    let release: () => void = () => {}
    projects.write.mockImplementationOnce(() => new Promise((resolve) => {
      release = () => resolve(env(writeResult(DELIVERED, 'start_rework')))
    }))
    const user = userEvent.setup()
    open(`/app/projects/${PRJ}?mode=real`)
    await user.click(await screen.findByRole('button', { name: '启动返工' }))
    const panel = panelOf('start_rework')
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^拒收原因/, '包装破损'],
    ])
    await user.dblClick(save('start_rework'))
    expect(projects.write).toHaveBeenCalledTimes(1)
    await act(async () => release())
    await screen.findByText('已记录：启动返工')
  })

  it('冲突：409 后不保存；重读失败时不能提交，重读成功后保留表单并换用新版本与新幂等键重提', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    projects.write.mockRejectedValueOnce(new ApiError('version_conflict', '项目已是版本 4（提交基于 3）：请重新读取详情后再操作', 409, 'req-9'))
    const user = userEvent.setup()
    open(`/app/projects/${PRJ}?mode=real`)
    await user.click(await screen.findByRole('button', { name: '启动返工' }))
    const panel = panelOf('start_rework')
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^拒收原因/, '包装破损'],
    ])
    await user.click(save('start_rework'))
    const alert = await within(panel).findByRole('alert')
    expect(alert).toHaveTextContent('项目已被更新，这次没有保存')
    expect(save('start_rework')).toBeDisabled()
    const first = projects.write.mock.calls[0]![1]
    // 别人已经更新到版本 4；第一次刷新失败：保留表单，仍不能提交
    projects.state.details = [CONFLICTED]
    projects.state.failDetail = true
    await user.click(within(alert).getByRole('button', { name: /刷新/ }))
    await waitFor(() => expect(panel).toHaveTextContent('刷新失败：在重新读到最新记录之前不能提交'))
    expect(save('start_rework')).toBeDisabled()
    expect(within(panel).getByLabelText(/^拒收原因/)).toHaveValue('包装破损')
    // 第二次刷新成功：表单保留，换用新版本与新幂等键重提
    projects.state.failDetail = false
    projects.write.mockResolvedValueOnce(env(writeResult(CONFLICTED, 'start_rework')))
    await user.click(within(panel).getByRole('button', { name: /刷新/ }))
    await waitFor(() => expect(save('start_rework')).not.toBeDisabled())
    expect(within(panel).getByLabelText(/^拒收原因/)).toHaveValue('包装破损')
    await user.click(save('start_rework'))
    const second = projects.write.mock.calls[1]![1]
    expect(second).toMatchObject({ expected_version: 4, operator: '合成运营', reason: '包装破损' })
    expect(second.idempotency_key).not.toBe(first.idempotency_key)
    await screen.findByText('已记录：启动返工')
  })

  it('网络失败：提示后重送同一意图，复用同一个幂等键', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    projects.write.mockRejectedValueOnce(new ApiError('network', '无法连接服务，请确认本机 API 已启动'))
    const user = userEvent.setup()
    open(`/app/projects/${PRJ}?mode=real`)
    await user.click(await screen.findByRole('button', { name: '启动返工' }))
    const panel = panelOf('start_rework')
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^拒收原因/, '包装破损'],
    ])
    await user.click(save('start_rework'))
    expect(await within(panel).findByRole('alert')).toHaveTextContent('网络失败：是否已保存未知')
    expect(save('start_rework')).not.toBeDisabled()
    projects.write.mockResolvedValueOnce(env(writeResult(DELIVERED, 'start_rework')))
    await user.click(save('start_rework'))
    expect(projects.write.mock.calls[1]![1].idempotency_key).toBe(projects.write.mock.calls[0]![1].idempotency_key)
    await screen.findByText('已记录：启动返工')
  })

  it('服务端拒绝（422 project_action_refused）：显示原因与错误码，不当作成功', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    projects.write.mockRejectedValueOnce(new ApiError('project_action_refused', '交付日期不能早于启动时刻', 422, 'req-5'))
    const user = userEvent.setup()
    open(`/app/projects/${PRJ}?mode=real`)
    await user.click(await screen.findByRole('button', { name: '启动返工' }))
    const panel = panelOf('start_rework')
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^拒收原因/, '包装破损'],
    ])
    await user.click(save('start_rework'))
    const alert = await within(panel).findByRole('alert')
    expect(alert).toHaveTextContent('没有保存：交付日期不能早于启动时刻')
    expect(alert).toHaveTextContent('code=project_action_refused · HTTP 422')
    expect(screen.queryByText(/已记录：/)).toBeNull()
  })

  it('实际收支：留空即未知，界面拦下并列出缺项、不提交；0 可登记；键与币种周期取自登记口径，时薪与峰值留空不发', async () => {
    const projects = fakeProjects([DELIVERED])
    install(projects.center)
    const user = userEvent.setup()
    open(`/app/projects/${PRJ}?mode=real`)
    await user.click(await screen.findByRole('button', { name: '登记实际收支' }))
    const panel = panelOf('record_actuals')
    expect(panel).toHaveTextContent('币种与收益周期：USD · 2026-Q1')
    expect(within(panel).getByLabelText(/^实际人工小时/)).toBeInTheDocument()
    // 采购模型只有整批口径：没有口径选择，也没有补货的数量键
    expect(within(panel).queryByLabelText(/^口径/)).toBeNull()
    expect(within(panel).queryByLabelText(/补货数量/)).toBeNull()
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^收支凭据出处/, 'ledger-2'],
    ])
    await user.click(save('record_actuals'))
    expect(within(panel).getByRole('alert')).toHaveTextContent(
      '未知的收支不能记为零，补齐凭据后再登记：实际收入、买家数量、采购数量、采购成本、跨境运费、跟单人工成本、实际人工小时',
    )
    expect(projects.write).not.toHaveBeenCalled()
    expect(FORM_PRIMARY.items.map((item) => item.label)).toContain('跨境运费')
    fill(panel, [
      [/^实际收入/, '0'],
      [/^买家数量/, '480'],
      [/^采购数量/, '500'],
      [/^采购成本/, '30000'],
      [/^跨境运费/, '0'],
      [/^跟单人工成本/, '1100'],
      [/^实际人工小时/, '22'],
    ])
    await user.click(save('record_actuals'))
    await waitFor(() => expect(projects.write).toHaveBeenCalledTimes(1))
    expect(projects.write.mock.calls[0]![1]).toEqual({
      expected_version: 3,
      operator: '合成运营',
      action: 'record_actuals',
      scope: 'primary',
      currency: 'USD',
      period: '2026-Q1',
      revenue: 0,
      quantities: { buyer_quantity: 480, purchase_quantity: 500 },
      items: { purchase_cost: 30000, freight_cost: 0, labor_cost: 1100 },
      labor_hours: 22,
      evidence_ref: 'ledger-2',
      note: '',
      idempotency_key: expect.any(String),
    })
  })
})

describe('商机与项目双向定位', () => {
  it('商机 → 项目 → 商机：保留数据模式与商机列表条件', async () => {
    install(fakeProjects([DELIVERED]).center)
    real.opportunityCenter = fakeOpportunities({ [OPP]: opportunity(OPP, HANDOVER.started) })
    const user = userEvent.setup()
    const view = open(`/app/opportunities?mode=real&q=${encodeURIComponent('甲')}&selected=${OPP}`)
    const link = await screen.findByRole('link', { name: '查看项目：合成商机甲（已交付）' })
    expect(link).toHaveAttribute('href', `/app/projects/${PRJ}?opp=${encodeURIComponent(`q=${encodeURIComponent('甲')}&selected=${OPP}`)}&mode=real`)
    await user.click(link)
    expect(await screen.findByRole('heading', { name: '合成项目甲' })).toBeInTheDocument()
    expect(view.at()).toContain(`/projects/${PRJ}?`)
    const back = screen.getByRole('link', { name: '返回商机' })
    expect(back).toHaveAttribute('href', `/app/opportunities?q=${encodeURIComponent('甲')}&selected=${OPP}&mode=real`)
    await user.click(back)
    await waitFor(() => expect(view.at()).toContain('/opportunities?'))
    expect(view.search().get('selected')).toBe(OPP)
    expect(view.search().get('q')).toBe('甲')
  })

  it('项目 → 商机 → 项目：两处列表条件都带着往返', async () => {
    install(fakeProjects([DELIVERED]).center)
    real.opportunityCenter = fakeOpportunities({ [OPP]: opportunity(OPP, HANDOVER.started) })
    const user = userEvent.setup()
    const view = open(`/app/projects/${PRJ}?mode=real&list=stage%3Ddelivered`)
    await user.click(await screen.findByRole('link', { name: '查看商机 合成商机甲' }))
    await waitFor(() => expect(view.at()).toContain('/opportunities?'))
    expect(view.search().get('list')).toBe('stage=delivered')
    expect(view.search().get('selected')).toBe(OPP)
    // 商机详情里的项目入口：带商机页查询串与项目列表条件
    const link = await screen.findByRole('link', { name: '查看项目：合成商机甲（已交付）' })
    expect(link).toHaveAttribute('href', `/app/projects/${PRJ}?list=stage%3Ddelivered&opp=selected%3D${OPP}&mode=real`)
    await user.click(link)
    expect(await screen.findByRole('heading', { name: '合成项目甲' })).toBeInTheDocument()
    // 返回的是离开时的商机页面：带着已打开的商机与项目列表条件
    expect(screen.getByRole('link', { name: '返回商机' })).toHaveAttribute('href', `/app/opportunities?selected=${OPP}&list=stage%3Ddelivered&mode=real`)
    expect(screen.getByRole('link', { name: '项目列表' })).toHaveAttribute('href', '/app/projects?stage=delivered&mode=real')
  })

  it('未立项的商机：可以启动时给入口，不能启动时逐条列出原因；没有项目定位块的商机没有项目这一行', async () => {
    install(fakeProjects([DELIVERED]).center)
    real.opportunityCenter = fakeOpportunities({
      [OPP3]: opportunity(OPP3, HANDOVER.eligible, '可启动商机'),
      [OPP4]: opportunity(OPP4, HANDOVER.blocked, '不可启动商机'),
      [OPP2]: opportunity(OPP2, null, '无定位块商机'),
    })
    open(`/app/opportunities?mode=real&selected=${OPP3}`)
    expect(await screen.findByRole('button', { name: '启动实施' })).toBeInTheDocument()
    expect(screen.getByText('尚未启动实施，现在可以启动。')).toBeInTheDocument()
    cleanup()
    open(`/app/opportunities?mode=real&selected=${OPP4}`)
    const blocked = await screen.findByText('尚不能启动实施')
    expect(blocked.parentElement).toHaveTextContent('尚未通过验证：需要有效报价与买家推进证据')
    expect(blocked.parentElement).toHaveTextContent('没有已完成的精算估算可作为实施基准')
    expect(screen.queryByRole('button', { name: '启动实施' })).not.toBeInTheDocument()
    cleanup()
    open(`/app/opportunities?mode=real&selected=${OPP2}`)
    await screen.findByText('无定位块商机', { selector: 'h2' })
    expect(screen.queryByText('项目', { selector: 'dt' })).toBeNull()
  })

  it('启动实施：表单带版本 0、商机详情给的基准与版本自定义字段；成功后给项目入口', async () => {
    const projects = fakeProjects([])
    install(projects.center)
    const started: ProjectDetail = {
      ...IMPLEMENTING,
      id: PRJ3,
      opportunity_id: OPP3,
      opportunity: { opportunity_id: OPP3, title: '可启动商机', path_type: 'procurement', data_class: 'simulated' },
    }
    projects.write.mockResolvedValueOnce(env(writeResult(started, 'start_implementation')))
    real.opportunityCenter = fakeOpportunities({ [OPP3]: opportunity(OPP3, HANDOVER.eligible, '可启动商机') })
    const user = userEvent.setup()
    open(`/app/opportunities?mode=real&selected=${OPP3}`)
    await user.click(await screen.findByRole('button', { name: '启动实施' }))
    const panel = panelOf('start_implementation')
    expect(panel).toHaveTextContent('实施基准（已完成的精算估算）：asm-9')
    // 只多出版本自定义的「合同编号」「客户联系人」
    expect(within(panel).getByLabelText(/^合同编号/)).toHaveAttribute('aria-required', 'true')
    expect(within(panel).getByLabelText(/^客户联系人/)).toHaveAttribute('aria-required', 'false')
    await user.click(save('start_implementation'))
    expect(within(panel).getByRole('alert')).toHaveTextContent('请填写操作人')
    expect(within(panel).getByRole('alert')).toHaveTextContent('请填写合同编号')
    expect(projects.write).not.toHaveBeenCalled()
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^实施负责人/, '甲'],
      [/^实施范围/, '500 套'],
      [/^计划交付日/, '2026-12-20'],
      [/^合同编号/, 'HT-1'],
    ])
    await user.click(save('start_implementation'))
    await waitFor(() => expect(projects.write).toHaveBeenCalledTimes(1))
    expect(projects.write.mock.calls[0]).toEqual([
      PRJ3,
      {
        expected_version: 0,
        operator: '合成运营',
        action: 'start_implementation',
        owner: '甲',
        confirmed_scope: '500 套',
        planned_delivery_date: '2026-12-20',
        field_values: { 合同编号: 'HT-1' },
        assessment_id: 'asm-9',
        note: '',
        idempotency_key: expect.any(String),
      },
    ])
    expect(await screen.findByText('已记录：启动实施。')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '查看项目：可启动商机（实施中）' })).toBeInTheDocument()
  })

  it('启动实施被别的请求抢先（409 project_already_started）：不当作成功，收起表单并给项目入口', async () => {
    const projects = fakeProjects([])
    install(projects.center)
    projects.write.mockRejectedValueOnce(new ApiError('project_already_started', '项目已启动实施：读取项目详情后继续', 409, 'req-2'))
    real.opportunityCenter = fakeOpportunities({ [OPP3]: opportunity(OPP3, HANDOVER.eligible, '可启动商机') })
    const user = userEvent.setup()
    open(`/app/opportunities?mode=real&selected=${OPP3}`)
    await user.click(await screen.findByRole('button', { name: '启动实施' }))
    const panel = panelOf('start_implementation')
    fill(panel, [
      [/^操作人/, '合成运营'],
      [/^实施负责人/, '甲'],
      [/^实施范围/, '500 套'],
      [/^计划交付日/, '2026-12-20'],
      [/^合同编号/, 'HT-1'],
    ])
    await user.click(save('start_implementation'))
    expect(await screen.findByText('项目已由别的请求启动实施。')).toBeInTheDocument()
    expect(screen.queryByText('已记录：启动实施。')).toBeNull()
    expect(screen.getByRole('link', { name: '查看项目：可启动商机（实施中）' })).toBeInTheDocument()
  })

  // 下面三条针对 B14：提交之后商机详情会重新读取，这一行从「可以启动」变成「已立项」，
  // 启动入口随之卸载。上面的两条用例里商机详情读到的始终是「可以启动」，所以提示消失的那一刻没有被触发。
  it('被抢先后的提示在商机详情重新读取之后仍在：这一行已是已立项，提示与项目入口都在，没有启动入口', async () => {
    const projects = fakeProjects([])
    install(projects.center)
    const details: Record<string, ManageOpportunityDetail> = { [OPP3]: opportunity(OPP3, HANDOVER.eligible, '可启动商机') }
    real.opportunityCenter = fakeOpportunities(details)
    // 409 之前项目已被别的请求启动：随后商机详情的重新读取读到的是已立项
    projects.write.mockImplementationOnce(async () => {
      details[OPP3] = startedDetail(OPP3, '可启动商机')
      throw new ApiError('project_already_started', '项目已启动实施：读取项目详情后继续', 409, 'req-2')
    })
    const user = userEvent.setup()
    open(`/app/opportunities?mode=real&selected=${OPP3}`)
    await submitStartForm(user)
    // 重新读取的结果已经渲染（版本从第 0 版变成第 1 版）：提示此前随启动入口一起被卸载，在这一刻消失
    await screen.findAllByText('第 1 版')
    const said = screen.getByText('项目已由别的请求启动实施。')
    expect(said).toHaveAttribute('role', 'status')
    expect(within(said).getByRole('link', { name: '查看项目：可启动商机（实施中）' })).toHaveAttribute('href', expect.stringContaining(`/app/projects/${PRJ3}`))
    expect(screen.queryByText('已记录：启动实施。')).toBeNull()
    expect(screen.queryByRole('button', { name: '启动实施' })).not.toBeInTheDocument()
  })

  it('启动成功后的提示在商机详情重新读取之后仍在', async () => {
    const projects = fakeProjects([])
    install(projects.center)
    const started: ProjectDetail = {
      ...IMPLEMENTING,
      id: PRJ3,
      opportunity_id: OPP3,
      opportunity: { opportunity_id: OPP3, title: '可启动商机', path_type: 'procurement', data_class: 'simulated' },
    }
    const details: Record<string, ManageOpportunityDetail> = { [OPP3]: opportunity(OPP3, HANDOVER.eligible, '可启动商机') }
    real.opportunityCenter = fakeOpportunities(details)
    projects.write.mockImplementationOnce(async () => {
      details[OPP3] = startedDetail(OPP3, '可启动商机')
      return env(writeResult(started, 'start_implementation'))
    })
    const user = userEvent.setup()
    open(`/app/opportunities?mode=real&selected=${OPP3}`)
    await submitStartForm(user)
    await screen.findAllByText('第 1 版')
    const said = screen.getByText('已记录：启动实施。')
    expect(said).toHaveAttribute('role', 'status')
    expect(within(said).getByRole('link', { name: '查看项目：可启动商机（实施中）' })).toHaveAttribute('href', expect.stringContaining(`/app/projects/${PRJ3}`))
    expect(screen.queryByText('项目已由别的请求启动实施。')).toBeNull()
    expect(screen.queryByRole('button', { name: '启动实施' })).not.toBeInTheDocument()
  })

  it('提示只属于发生的那条商机：抽屉不关换到另一条时不显示，换回来仍在；关掉抽屉再打开同一条不再显示', async () => {
    const projects = fakeProjects([])
    install(projects.center)
    const details: Record<string, ManageOpportunityDetail> = {
      [OPP]: opportunity(OPP, HANDOVER.started),
      [OPP3]: opportunity(OPP3, HANDOVER.eligible, '可启动商机'),
    }
    real.opportunityCenter = fakeOpportunities(details)
    projects.write.mockImplementationOnce(async () => {
      details[OPP3] = startedDetail(OPP3, '可启动商机')
      throw new ApiError('project_already_started', '项目已启动实施：读取项目详情后继续', 409, 'req-2')
    })
    // 内存路由的 basename 是 /app：初始地址带它（与本文件其余用例一致），之后 navigate 的目标不带
    const page = '/opportunities?mode=real'
    const atB = `${page}&selected=${OPP}`
    const atA = `${page}&selected=${OPP3}`
    const linkOfB = '查看项目：合成商机甲（已交付）'
    const user = userEvent.setup()
    // 先打开乙并留在缓存里：之后换到乙时不经过加载态，这一行是同一个组件实例，甲的提示最容易串过来
    const view = open(`/app${atB}`)
    await screen.findByRole('link', { name: linkOfB })
    await view.go(atA)
    await submitStartForm(user)
    await screen.findAllByText('第 1 版')
    expect(screen.getByText('项目已由别的请求启动实施。')).toBeInTheDocument()

    await view.go(atB)
    expect(await screen.findByRole('link', { name: linkOfB })).toBeInTheDocument()
    expect(within(screen.getByRole('dialog')).queryByRole('status')).toBeNull()
    expect(screen.queryByText('项目已由别的请求启动实施。')).toBeNull()
    expect(screen.queryByText('已记录：启动实施。')).toBeNull()

    await view.go(atA)
    expect(await screen.findByText('项目已由别的请求启动实施。')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: linkOfB })).toBeNull()

    await view.go(page)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await view.go(atA)
    await screen.findByRole('link', { name: '查看项目：可启动商机（实施中）' })
    expect(screen.getAllByText('第 1 版').length).toBeGreaterThan(0)
    expect(screen.queryByText('项目已由别的请求启动实施。')).toBeNull()
  })
})
