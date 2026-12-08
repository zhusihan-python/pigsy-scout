import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import {
  PROJECT_CHECKS,
  actionBody,
  actualsBody,
  customFieldsOf,
  deltaText,
  emptyActualsDraft,
  eventNote,
  fieldValuesBody,
  handoverOf,
  money,
  opportunityPath,
  projectPath,
  projectsPath,
  readProjectQuery,
  stageLabel,
  validateActionDraft,
  validateActualsDraft,
  validateFieldValues,
  type ProjectActionBody,
} from './api'
import { liveApi } from './api/live'
import { DELIVERED, FORM_PRIMARY, HANDOVER, PRJ, PRJ3, PRJ4, env, requirements, summaryOf, writeResult } from './test/project-fixtures'

// M7 项目管理：A 契约（api/openapi.json）的投影、载荷与校验的纯函数，未接入时的说明，以及 live 客户端的请求形状与契约校验。
// 带合成桩的列表、详情、动作、冲突与双向定位用例在 projects-manage.test.tsx。样本均为 test/project-fixtures.ts 里的合成数据。

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('项目管理 · 未接入数据来源', () => {
  it('示例数据构建：只给说明，没有项目、表格与旧工作台入口', async () => {
    open('/app/projects')
    expect(await screen.findByRole('note')).toHaveTextContent('当前为示例数据构建，未提供项目数据来源')
    expect(document.querySelector('[data-readonly="true"]')).not.toBeNull()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('searchbox', { name: '搜索项目' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /前往旧工作台/ })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '项目管理' })).toBeInTheDocument()
  })

  it('真实模式未接入：同样只给说明，不以样例代替', async () => {
    open('/app/projects?mode=real')
    expect(await screen.findByRole('note')).toHaveTextContent('当前为示例数据构建，未提供项目数据来源')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('详情未接入：说明与返回项目列表的入口，保留数据模式', async () => {
    open('/app/projects/prj-abc?mode=real&list=stage%3Ddelivered')
    expect(await screen.findByRole('note')).toHaveTextContent('当前为示例数据构建，未提供项目数据来源')
    expect(screen.getByRole('link', { name: '返回项目列表' })).toHaveAttribute('href', '/app/projects?stage=delivered&mode=real')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('侧栏：项目管理与系统设置均不再标为未开放', async () => {
    open('/app/projects')
    await screen.findByRole('note')
    expect(screen.getByRole('link', { name: /^项目管理/ })).not.toHaveTextContent('未开放')
    expect(screen.getByRole('link', { name: /^系统设置/ })).not.toHaveTextContent('未开放')
  })
})

describe('接缝纯函数', () => {
  it('地址条件：无法识别或越界的值回到缺省', () => {
    expect(readProjectQuery(new URLSearchParams('page=0&page_size=7&stage=unknown'))).toEqual({ q: undefined, stage: undefined, page: 1, page_size: 20 })
    expect(readProjectQuery(new URLSearchParams('q=%E7%94%B2&stage=delivered&page=3&page_size=50'))).toEqual({ q: '甲', stage: 'delivered', page: 3, page_size: 50 })
    expect(stageLabel('delivered')).toBe('已交付')
    expect(stageLabel('paused')).toBe('未知阶段：paused')
  })

  it('往返地址：保留数据模式与两处列表上下文，上下文里的模式不带出', () => {
    expect(projectPath('prj-abc', 'demo')).toBe('/projects/prj-abc')
    // 上下文是编码后的整段查询串：其中的 & 与 = 再编码一层，不会与外层参数混在一起
    expect(projectPath('prj-abc', 'real', { list: 'stage=delivered&page=2' })).toBe('/projects/prj-abc?list=stage%3Ddelivered%26page%3D2&mode=real')
    expect(projectsPath('real', 'stage=delivered')).toBe('/projects?stage=delivered&mode=real')
    expect(projectsPath('demo', null)).toBe('/projects')
    expect(opportunityPath('real', 'q=a&selected=wbop-1', 'stage=delivered')).toBe('/opportunities?q=a&selected=wbop-1&list=stage%3Ddelivered&mode=real')
    expect(opportunityPath('demo', 'selected=wbop-1&list=old', 'stage=delivered')).toBe('/opportunities?selected=wbop-1&list=stage%3Ddelivered')
  })

  it('商机详情的 handover 块：归成已立项、可启动、不可启动三种；缺失、为 null 或形状不符时为 null', () => {
    expect(handoverOf({ id: 'wbop-1' })).toBeNull()
    expect(handoverOf({ handover: null })).toBeNull()
    expect(handoverOf({ handover: { project_id: 1, stage: null, eligible: true, reasons: [], assessment_id: 'a', requirements: null } })).toBeNull()
    expect(handoverOf({ handover: { ...HANDOVER.started, stage: 3 } })).toBeNull()
    expect(handoverOf({ handover: HANDOVER.started })).toEqual({ state: 'started', projectId: PRJ, stage: 'delivered' })
    expect(handoverOf({ handover: HANDOVER.eligible })).toEqual({ state: 'eligible', projectId: PRJ3, assessmentId: 'asm-9', requirements: HANDOVER.eligible.requirements })
    expect(handoverOf({ handover: HANDOVER.blocked })).toEqual({ state: 'blocked', projectId: PRJ4, reasons: HANDOVER.blocked.reasons })
    // 字段要求的形状不符：仍可启动，只是没有自定义字段可填，必填与否由服务端在提交时校验
    expect(handoverOf({ handover: { ...HANDOVER.eligible, requirements: { stage: 'implementation' } } })).toEqual({
      state: 'eligible',
      projectId: PRJ3,
      assessmentId: 'asm-9',
      requirements: null,
    })
    // 可启动却没有给出实施基准，或没有给出原因：都按不可启动处理
    expect(handoverOf({ handover: { ...HANDOVER.eligible, assessment_id: null } })).toEqual({ state: 'blocked', projectId: PRJ3, reasons: ['服务端未给出原因'] })
    expect(handoverOf({ handover: { ...HANDOVER.blocked, reasons: ['x', 1] } })).toEqual({ state: 'blocked', projectId: PRJ4, reasons: ['服务端未给出原因'] })
  })

  it('版本自定义字段：与结构化入参同名的不再填写；必填缺失逐条列出；留空的不发送', () => {
    const delivery = requirements('delivery', [
      ['物流单号', '必填'],
      ['交付物说明', '必填'],
      ['验收人', '选填'],
    ])
    expect(customFieldsOf(delivery).map((field) => field.name)).toEqual(['物流单号', '验收人'])
    expect(customFieldsOf(null)).toEqual([])
    expect(validateFieldValues(customFieldsOf(delivery), {})).toEqual(['请填写物流单号'])
    expect(fieldValuesBody(customFieldsOf(delivery), { 物流单号: ' SF123 ', 验收人: '  ' })).toEqual({ 物流单号: 'SF123' })
  })

  it('记录交付：必填、日期、下拉与自定义必填字段先在界面拦下；载荷只带契约字段', () => {
    const delivery = requirements('delivery', [
      ['物流单号', '必填'],
      ['验收人', '选填'],
    ])
    const maintenanceOf = () => requirements('maintenance')
    const values = (patch: Record<string, string>) => ({
      operator: '合成运营',
      deliverables: '分两批发出',
      actual_delivery_date: '2026-12-18',
      acceptance_result: 'accepted_with_notes',
      acceptance_evidence_ref: 'signoff-1',
      ...patch,
    })
    expect(validateActionDraft('record_delivery', values({ operator: '', actual_delivery_date: '2026/12/18', acceptance_result: 'nope' }), {}, delivery)).toEqual([
      '请填写操作人',
      '实际交付日须为日期（YYYY-MM-DD）',
      '请选择验收结果',
      '请填写物流单号',
    ])
    expect(validateActionDraft('record_delivery', values({ deliverables: '长'.repeat(2001) }), { 物流单号: 'SF123' }, delivery)).toEqual(['交付物说明不能超过 2000 个字符'])
    expect(validateActionDraft('record_delivery', values({}), { 物流单号: 'SF123' }, delivery)).toEqual([])
    expect(actionBody('record_delivery', values({ acceptance_note: ' 外箱有压痕 ' }), { 物流单号: ' SF123 ' }, delivery, { expected_version: 3, operator: '合成运营' })).toEqual({
      expected_version: 3,
      operator: '合成运营',
      action: 'record_delivery',
      deliverables: '分两批发出',
      actual_delivery_date: '2026-12-18',
      acceptance_result: 'accepted_with_notes',
      acceptance_evidence_ref: 'signoff-1',
      acceptance_note: '外箱有压痕',
      field_values: { 物流单号: 'SF123' },
    })
    // 契约给了缺省值（空串）的验收备注留空时按缺省发送；没有缺省值的选填项（如下次跟进时间）留空时不发
    expect(actionBody('record_delivery', values({}), {}, delivery, { expected_version: 3, operator: '合成运营' })).toMatchObject({ acceptance_note: '' })
    expect(
      'next_followup_at' in
        (actionBody(
          'enter_maintenance',
          { operator: '甲', maintenance_owner: '乙', next_followup_at: '' },
          {},
          maintenanceOf(),
          { expected_version: 5, operator: '甲' },
        ) as object),
    ).toBe(false)
  })

  it('进入维护、回访、返工与启动实施：时间按北京时间换成 ISO 时刻，不带自定义字段的动作没有 field_values', () => {
    const maintenance = requirements('maintenance', [
      ['维护责任人', '必填'],
      ['复购意向', '选填'],
    ])
    expect(validateActionDraft('enter_maintenance', { operator: '甲', maintenance_owner: '', next_followup_at: '2027/01/01 10:00' }, {}, maintenance)).toEqual([
      '请填写维护责任人',
      '下次跟进时间须为日期时间（年-月-日 时:分）',
    ])
    expect(
      actionBody('enter_maintenance', { operator: '甲', maintenance_owner: '乙', next_followup_at: '2027-01-05T10:00' }, { 复购意向: '有' }, maintenance, {
        expected_version: 5,
        operator: '甲',
      }),
    ).toEqual({
      expected_version: 5,
      operator: '甲',
      action: 'enter_maintenance',
      maintenance_owner: '乙',
      next_followup_at: '2027-01-05T02:00:00.000Z',
      service_note: '',
      field_values: { 复购意向: '有' },
    })
    expect(actionBody('start_rework', { operator: '甲', reason: '包装破损', corrective_plan: '' }, {}, null, { expected_version: 3, operator: '甲' })).toEqual({
      expected_version: 3,
      operator: '甲',
      action: 'start_rework',
      reason: '包装破损',
      corrective_plan: '',
    })
    expect(
      actionBody(
        'start_implementation',
        { operator: '甲', owner: '乙', confirmed_scope: '500 套', planned_delivery_date: '2026-12-20', note: '' },
        {},
        requirements('implementation', [['合同编号', '必填']]),
        { expected_version: 0, operator: '甲' },
        'asm-9',
      ),
    ).toEqual({
      expected_version: 0,
      operator: '甲',
      action: 'start_implementation',
      owner: '乙',
      confirmed_scope: '500 套',
      planned_delivery_date: '2026-12-20',
      field_values: {},
      assessment_id: 'asm-9',
      note: '',
    })
  })

  it('实际收支：留空即未知，拦下并列出缺项，不记零；0 表示确认无此项；键与币种周期取自 actuals_form', () => {
    const full = {
      ...emptyActualsDraft(FORM_PRIMARY, 'primary'),
      operator: '甲',
      revenue: '60000',
      quantities: { buyer_quantity: '480', purchase_quantity: '500' },
      items: { purchase_cost: '30000', freight_cost: '7600', labor_cost: '1100' },
      labor_hours: '22',
      evidence_ref: 'ledger-1',
    }
    expect(Object.keys(full.quantities)).toEqual(['buyer_quantity', 'purchase_quantity'])
    expect(validateActualsDraft({ ...full, revenue: '', items: { ...full.items, freight_cost: '' } }, FORM_PRIMARY)).toEqual([
      '未知的收支不能记为零，补齐凭据后再登记：实际收入、跨境运费',
    ])
    expect(validateActualsDraft({ ...full, items: { ...full.items, purchase_cost: '-1' } }, FORM_PRIMARY)).toEqual(['采购成本须为非负数'])
    expect(validateActualsDraft({ ...full, evidence_ref: '' }, FORM_PRIMARY)).toEqual(['请填写收支凭据出处'])
    // 时薪与峰值资金占用可以未知
    expect(validateActualsDraft({ ...full, items: { ...full.items, freight_cost: '0' } }, FORM_PRIMARY)).toEqual([])
    expect(actualsBody({ ...full, labor_hourly_rate: ' 50 ', peak_cash: '' }, FORM_PRIMARY, { expected_version: 3, operator: '甲' })).toEqual({
      expected_version: 3,
      operator: '甲',
      action: 'record_actuals',
      scope: 'primary',
      currency: 'USD',
      period: '2026-Q1',
      revenue: 60000,
      quantities: { buyer_quantity: 480, purchase_quantity: 500 },
      items: { purchase_cost: 30000, freight_cost: 7600, labor_cost: 1100 },
      labor_hours: 22,
      labor_hourly_rate: 50,
      evidence_ref: 'ledger-1',
      note: '',
    })
  })

  it('收益对比与历史：未知保留未知，差异带正负号；事件摘要取该类事件的主要记录', () => {
    expect(money(null, 'USD')).toBe('未知')
    expect(money(0.1 + 0.2, 'USD')).toBe('USD 0.3')
    expect(deltaText(-700, 'USD')).toBe('USD -700')
    expect(deltaText(100, 'USD')).toBe('+USD 100')
    expect(deltaText(null, 'USD')).toBe('未知')
    expect(eventNote(DELIVERED.history[1]!)).toBe('验收通过（有备注） · 分两批发出 · 外箱有压痕')
    expect(eventNote(DELIVERED.history[2]!)).toBe('净额 USD 21300')
    expect(eventNote({ event_id: 'x', event_type: 'closed', occurred_at: '', recorded_by: null, payload: {} })).toBeNull()
  })

  it('运行时形状校验：契约样本通过；缺契约字段、阶段或对比形状不对时指出位置', () => {
    expect(PROJECT_CHECKS.detail(DELIVERED, 'data')).toBeNull()
    expect(PROJECT_CHECKS.list({ items: [summaryOf(DELIVERED)], total: 1, page: 1, page_size: 20 }, 'data')).toBeNull()
    expect(PROJECT_CHECKS.write(writeResult(DELIVERED, 'record_delivery'), 'data')).toBeNull()
    const noVersion = Object.fromEntries(Object.entries(DELIVERED).filter(([key]) => key !== 'version'))
    expect(PROJECT_CHECKS.detail(noVersion, 'data')).toBe('data.version 缺失')
    expect(PROJECT_CHECKS.detail({ ...DELIVERED, comparison: { currency: 'USD' } }, 'data')).toBe('data.comparison.scope 缺失')
    expect(PROJECT_CHECKS.list({ items: [{ id: 'prj-x', stage: 'paused' }], total: 0, page: 1, page_size: 20 }, 'data')).toBe('data.items[0].stage 应为 implementation | delivered | maintenance | closed')
  })
})

// ===== live 客户端 =====

const real = liveApi(true)
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })
const fetchMock = vi.fn()
afterEach(() => vi.unstubAllGlobals())

function stub(...responses: Response[]) {
  fetchMock.mockReset()
  for (const r of responses) fetchMock.mockImplementationOnce(async () => r)
  vi.stubGlobal('fetch', fetchMock)
}
const request = (index: number) => {
  const [url, init] = fetchMock.mock.calls[index]! as [string, RequestInit]
  return { url: new URL(url, 'http://localhost'), init }
}
const capability = () =>
  env({
    write_enabled: true,
    reason_code: null,
    reason: null,
    csrf_token: 'tk-1',
    replay_only: true,
    scheduler: { automatic: true, interval_seconds: 30, state: 'running', last_tick_at: null, last_error: null },
    scouts: 1,
  })

describe('live · M7 项目客户端', () => {
  it('列表与详情：同源 /api/v1/admin/projects，关键词去空白，ID 写入路径；详情的契约外四处通过校验', async () => {
    stub(json(env({ items: [summaryOf(DELIVERED)], total: 1, page: 2, page_size: 50 })), json(env(DELIVERED)))
    await real.projects!.list({ q: ' 甲 ', stage: 'delivered', page: 2, page_size: 50 })
    const list = request(0)
    expect(list.url.pathname).toBe('/api/v1/admin/projects')
    expect(Object.fromEntries(list.url.searchParams)).toEqual({ q: '甲', stage: 'delivered', page: '2', page_size: '50' })
    const detail = await real.projects!.detail(PRJ)
    expect(request(1).url.pathname).toBe(`/api/v1/admin/projects/${PRJ}`)
    expect(detail.data.comparison?.summary.net_delta).toBe(-700)
    expect(detail.data.actuals[0]?.evidence_ref).toBe('ledger-1')
  })

  it('提交动作：先取 CSRF，幂等键在请求体里，写入结果逐字段校验', async () => {
    stub(json(capability()), json(env(writeResult(DELIVERED, 'start_rework'))))
    const body: Extract<ProjectActionBody, { action: 'start_rework' }> = {
      expected_version: 3,
      operator: '甲',
      idempotency_key: 'k-1',
      action: 'start_rework',
      reason: '包装破损',
      corrective_plan: '',
    }
    const result = await real.projects!.act(PRJ, body)
    expect(request(0).url.pathname).toBe('/api/v1/admin/capability')
    const call = request(1)
    expect(call.url.pathname).toBe(`/api/v1/admin/projects/${PRJ}/actions`)
    expect(call.init.method).toBe('POST')
    expect(call.init.headers).toMatchObject({ accept: 'application/json', 'content-type': 'application/json', 'x-csrf-token': 'tk-1' })
    expect(JSON.parse(String(call.init.body))).toEqual(body)
    expect(result.data.action).toMatchObject({ action: 'start_rework', replayed: false })
  })

  it('响应不符合契约按 contract_mismatch 抛出；未开放管理的 503 保留服务端原因码；演示模式没有项目客户端', async () => {
    stub(json(env({ ...DELIVERED, comparison: 'bad' })))
    await expect(real.projects!.detail(PRJ)).rejects.toMatchObject({ code: 'contract_mismatch', status: 200 })
    stub(json({ error: { code: 'admin_not_configured', message: '未配置管理工作台', request_id: 'r-1' } }, 503))
    await expect(real.projects!.list({ page: 1, page_size: 20 })).rejects.toMatchObject({ code: 'admin_not_configured', status: 503, requestId: 'r-1' })
    expect(liveApi(false).projects).toBeUndefined()
  })
})
