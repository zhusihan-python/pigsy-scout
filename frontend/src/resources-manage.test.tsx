import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { liveApi } from './api/live'
import { unconfiguredApi } from './api/unconfigured'
import {
  ApiError,
  type AdminApi,
  type AdminSupplier,
  type AdminSupplierContact,
  type AdminSupplierDetail,
  type AdminSupplierQuote,
  type AdminSupplierWriteResult,
  type Capability,
  type OpportunityCenterApi,
  type SupplierCenterApi,
  type SupplierQuery,
} from './api'

// M6 资源中心管理态：新建、编辑（基线版本与显式核对）、重复防护、联系追加、报价关联、商机选择器翻页、
// 条数按服务端总数、三类失败提示、返回与重开，以及 live 绑定的请求构成与响应校验。
// 全部是本文件内的合成桩（内存里的供应商、商机与写入结果），不含真实、录制或回放数据；
// 客户端按可写对象注入未配置客户端，生产的 live 绑定只在最后一个用例里经 fetch 桩经过。

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}
/** 测试专用的「浏览器返回」：对内存路由做 history.go(-1) */
function Back() {
  const navigate = useNavigate()
  return <button type="button" onClick={() => void navigate(-1)}>测试：浏览器返回</button>
}
const at = () => decodeURIComponent(screen.getByTestId('location').textContent ?? '')

function open(url: string, { back = false } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        {back && <Back />}
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return client
}

type Body = Record<string, unknown>
/** 示例构建与未配置客户端的只读属性在测试里按可写对象注入；生产代码不经过这里 */
type MutableApi = { manage?: AdminApi; opportunityCenter?: OpportunityCenterApi; suppliers?: SupplierCenterApi }
const real = unconfiguredApi as unknown as MutableApi

const meta = { mode: 'admin' as const, as_of: '2026-12-08T02:00:00Z' }
const env = <T,>(data: T) => ({ data, meta })
const capability: Capability = {
  write_enabled: true, reason_code: null, reason: null, csrf_token: 'tk-1', replay_only: true, frozen_report: true,
  scheduler: { automatic: false, interval_seconds: 30, state: 'running', last_tick_at: null, last_error: null }, scouts: 0,
}

// ===== 合成数据：形状取自契约 v1，取值均为本文件编造 =====

const AT = '2026-12-01T02:00:00Z'
const detail = (id: string, patch: Partial<AdminSupplierDetail> = {}): AdminSupplierDetail => ({
  supplier_id: id, name: `合成供应商${id}`, category: null, region: null, contact_person: null, contact_method: null,
  notes: null, also_known_as: [], version: 1, created_at: AT, updated_at: AT, contact_count: 0, quote_count: 0,
  contacts: [], quotes: [], ...patch,
})
const contact = (n: number): AdminSupplierContact => ({
  contact_id: `sct-${n}`, at: AT, method: 'email', method_label: '邮件', contact_person: null, result: `合成联系 ${n}`,
  evidence_ref: null, opportunity_id: null, opportunity_title: null, path_type: null, note: null, recorded_at: AT, recorded_by: '运营甲',
})
const OPP = `wbop-${'0'.repeat(19)}9`
const quote = (n: number): AdminSupplierQuote => ({
  link_id: `slk-${n}`, opportunity_id: OPP, opportunity_title: '合成商机甲', path_type: 'procurement', task_id: 1, event_id: `seed-${n}`,
  recorded_supplier: '合成供应商', spec: '合成规格', quantity: 1, quantity_low: null, quantity_high: null, unit_price: null,
  currency: null, delivery_terms: null, moq: null, valid_until: null, evidence_ref: '', quoted_at: AT, note: null, linked_at: AT, linked_by: '运营甲',
})
const toItem = ({ name, supplier_id, category, region, contact_person, contact_method, version, created_at, updated_at, contact_count, quote_count }: AdminSupplierDetail): AdminSupplier => ({
  name, supplier_id, category, region, contact_person, contact_method, version, created_at, updated_at, contact_count, quote_count,
})
const writeResult = (supplier: AdminSupplierDetail, kind: AdminSupplierWriteResult['write']['kind'], operator: string): AdminSupplierWriteResult => ({
  write: { record_id: `rec-${supplier.version}-${kind}`, kind, supplier_id: supplier.supplier_id, target_id: null, operator, recorded_at: AT, replayed: false },
  supplier,
  similar: [],
})
const replace = (next: AdminSupplierDetail) => {
  store = store.map((s) => (s.supplier_id === next.supplier_id ? next : s))
}
const versionCheck = (target: AdminSupplierDetail, body: Body) => {
  if (body.expected_version !== target.version) throw new ApiError('version_conflict', '档案已被更新，请重新读取', 409)
}

let store: AdminSupplierDetail[]
let calls: { method: string; body: Body }[]
let oppList: { id: string; title: string; status: string }[]
let oppPages: number[]
let reject: ((method: string) => ApiError | null) | null
let detailError: ApiError | null

/** 合成的工作台：按契约校验版本并返回同样的错误码；写入后详情与列表随之变化 */
const center: SupplierCenterApi = {
  list: async (query: SupplierQuery) => {
    const q = query.q?.trim().toLowerCase() ?? ''
    const rows = store.filter((s) => !q || [s.name, s.category, s.notes].some((v) => v?.toLowerCase().includes(q)))
    return env({ items: rows.map(toItem), total: rows.length, page: query.page, page_size: query.page_size, q: query.q ?? null, sort: 'name', order: 'asc' })
  },
  detail: async (id) => {
    if (detailError) throw detailError
    const found = store.find((s) => s.supplier_id === id)
    if (!found) throw new ApiError('not_found', '供应商不存在', 404)
    return env(found)
  },
  create: async (body) => {
    calls.push({ method: 'create', body })
    const error = reject?.('create')
    if (error) throw error
    const created = detail(`sup-new-${store.length + 1}`, { name: body.name, category: body.category, region: body.region, contact_person: body.contact_person, contact_method: body.contact_method, notes: body.notes })
    store.push(created)
    return env(writeResult(created, 'create', body.operator))
  },
  edit: async (id, body) => {
    calls.push({ method: 'edit', body })
    const error = reject?.('edit')
    if (error) throw error
    const target = store.find((s) => s.supplier_id === id)!
    versionCheck(target, body)
    // 改名保留曾用名（与服务端口径一致）
    const next = detail(id, {
      name: body.name, category: body.category, region: body.region, contact_person: body.contact_person, contact_method: body.contact_method, notes: body.notes,
      version: target.version + 1, created_at: target.created_at, also_known_as: target.name === body.name ? target.also_known_as : [target.name, ...target.also_known_as],
      contacts: target.contacts, quotes: target.quotes, contact_count: target.contact_count, quote_count: target.quote_count,
    })
    replace(next)
    return env(writeResult(next, 'edit', body.operator))
  },
  appendContact: async (id, body) => {
    calls.push({ method: 'contact', body })
    const error = reject?.('contact')
    if (error) throw error
    const target = store.find((s) => s.supplier_id === id)!
    versionCheck(target, body)
    const record: AdminSupplierContact = { ...contact(target.contact_count + 1), at: String(body.at), method: body.method, result: body.result }
    const next = { ...target, version: target.version + 1, contact_count: target.contact_count + 1, contacts: [record, ...target.contacts] }
    replace(next)
    return env(writeResult(next, 'contact', body.operator))
  },
  linkQuote: async (id, body) => {
    calls.push({ method: 'quote', body })
    const error = reject?.('quote')
    if (error) throw error
    const target = store.find((s) => s.supplier_id === id)!
    versionCheck(target, body)
    const linked = { ...quote(target.quote_count + 1), event_id: body.event_id, task_id: body.task_id, opportunity_id: body.opportunity_id }
    const next = { ...target, version: target.version + 1, quote_count: target.quote_count + 1, quotes: [linked, ...target.quotes] }
    replace(next)
    return env(writeResult(next, 'quote_link', body.operator))
  },
}
const opportunityCenter = {
  list: async (query: SupplierQuery) => {
    oppPages.push(query.page)
    return env({ items: oppList.slice((query.page - 1) * query.page_size, query.page * query.page_size), total: oppList.length, page: query.page, page_size: query.page_size })
  },
  // 只实现被测路径用到的字段：商机 id 与时间线里的报价条目
  detail: async (id: string) =>
    env({
      id,
      timeline: [
        { kind: 'event', event_type: 'quote', event_id: 'seed-3', task_id: 1, summary: '已关联的报价' },
        { kind: 'event', event_type: 'quote', event_id: 'seed-0', task_id: 9, summary: '待关联的报价' },
        { kind: 'event', event_type: 'quote', event_id: 'seed-x', task_id: null, summary: '没有任务号的报价' },
        { kind: 'event', event_type: 'reply', event_id: 'seed-r', task_id: 9, summary: '买家回复' },
      ],
    }),
} as unknown as OpportunityCenterApi

beforeEach(() => {
  store = [
    detail('sup-1', { name: '合成供应商甲', quotes: [quote(3)], quote_count: 1 }),
    detail('sup-2', { name: '合成供应商乙', category: '包装' }),
  ]
  calls = []
  oppList = []
  oppPages = []
  reject = null
  detailError = null
  // capability() 按客户端约定返回已拆信封的能力对象（与 live.ts 的 fetchCapability 一致）
  real.manage = { capability: async () => capability } as unknown as AdminApi
  real.suppliers = center
  real.opportunityCenter = opportunityCenter
})
afterEach(() => {
  delete real.manage
  delete real.suppliers
  delete real.opportunityCenter
  vi.unstubAllGlobals()
})

const user = userEvent.setup()
const RESOURCES = '/app/resources?mode=real'
const dialog = () => screen.getByRole('dialog')
const save = () => screen.getByRole('button', { name: '保存' })
const last = (method: string) => calls.filter((c) => c.method === method).at(-1)!.body

async function openEdit(id = 'sup-1') {
  open(`/app/resources/${id}/edit?mode=real`)
  return screen.findByRole('form', { name: '编辑供应商档案' })
}
const fill = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const field = (name: string) => document.getElementById(`sp-field-${name}`) as HTMLInputElement | HTMLTextAreaElement
const confirmReview = () => fireEvent.click(screen.getByRole('checkbox', { name: /已核对以上最新内容/ }))
/** 打开的是第 1 版 → 带第 1 版提交遇 409，重读到第 2 版并勾选核对 → 带第 2 版再提交；服务端已是第 3 版，这次重读失败 */
async function reviewedThenConflicted() {
  await openEdit()
  fill(/品类/, '我的品类')
  fill(/操作人/, '运营甲')
  replace(detail('sup-1', { name: '合成供应商甲', category: '他人品类', version: 2 }))
  await user.click(save())
  await screen.findByText(/当前为第 2 版/)
  confirmReview()
  await waitFor(() => expect(save()).not.toBeDisabled())
  // 第二次提交带已核对的第 2 版；409 之后的那次重读会失败（读取带一次重试）
  replace(detail('sup-1', { name: '合成供应商甲', category: '他人品类二', version: 3 }))
  detailError = new ApiError('http_500', '服务返回 HTTP 500', 500)
  await user.click(save())
  await waitFor(() => expect(calls).toHaveLength(2))
  expect(last('edit')).toMatchObject({ expected_version: 2 })
  await screen.findByText('档案重新读取失败：表单内容已保留', {}, { timeout: 4000 })
}

// ===== 新建 =====

describe('新建档案', () => {
  it('保存后回到列表并打开详情；请求体六个档案字段齐全、留空为 null，带幂等键与操作人', async () => {
    open(RESOURCES)
    await user.click(await screen.findByRole('button', { name: /新建供应商/ }))
    await screen.findByRole('form', { name: '新建供应商档案' })
    fill(/供应商名称/, ' 合成新供应商 ')
    fill(/联系方式/, 'new@example.invalid')
    fill(/操作人/, '运营甲')
    await user.click(save())
    expect(last('create')).toEqual({
      name: '合成新供应商', category: null, region: null, contact_person: null, contact_method: 'new@example.invalid', notes: null,
      idempotency_key: expect.stringMatching(/^[\w-]{8,}$/), operator: '运营甲',
    })
    await waitFor(() => expect(at()).toContain('selected=sup-new-3'))
    expect(at()).toMatch(/^\/resources\?/)
    expect(await within(dialog()).findByText('合成新供应商', { selector: 'h2' })).toBeInTheDocument()
  })

  it('名称或操作人为空就地拦下，不发请求', async () => {
    open(RESOURCES)
    await user.click(await screen.findByRole('button', { name: /新建供应商/ }))
    await screen.findByRole('form', { name: '新建供应商档案' })
    await user.click(save())
    expect(await screen.findByText('请填写操作人')).toBeInTheDocument()
    expect(field('name')).toHaveAttribute('aria-invalid', 'true')
    expect(calls).toEqual([])
  })

  it('重复防护：409 duplicate_supplier 提示且不自动合并，不跳转', async () => {
    reject = () => new ApiError('duplicate_supplier', '同名档案已存在', 409)
    open(RESOURCES)
    await user.click(await screen.findByRole('button', { name: /新建供应商/ }))
    await screen.findByRole('form', { name: '新建供应商档案' })
    fill(/供应商名称/, '合成供应商甲')
    fill(/操作人/, '运营甲')
    await user.click(save())
    expect(await screen.findByText(/服务端判定为重复供应商/)).toBeInTheDocument()
    expect(store).toHaveLength(2)
    expect(at()).not.toContain('selected=')
  })

  it('其他 409（同键不同内容）不算重复防护，按业务拒绝提示', async () => {
    reject = () => new ApiError('idempotency_payload_mismatch', '同一幂等键的内容不同', 409)
    open(RESOURCES)
    await user.click(await screen.findByRole('button', { name: /新建供应商/ }))
    await screen.findByRole('form', { name: '新建供应商档案' })
    fill(/供应商名称/, '合成新供应商')
    fill(/操作人/, '运营甲')
    await user.click(save())
    expect(await screen.findByText('服务端没有接受这次提交：按提示修改后再提交。')).toBeInTheDocument()
    expect(screen.queryByText(/服务端判定为重复供应商/)).not.toBeInTheDocument()
  })
})

// ===== 编辑：基线版本与显式核对 =====

describe('编辑档案', () => {
  it('正常保存：整体替换六个字段并带打开时读到的版本', async () => {
    await openEdit()
    fill(/品类/, '电子')
    fill(/操作人/, '运营甲')
    await user.click(save())
    expect(last('edit')).toEqual({
      name: '合成供应商甲', category: '电子', region: null, contact_person: null, contact_method: null, notes: null,
      idempotency_key: expect.any(String), operator: '运营甲', expected_version: 1,
    })
    await waitFor(() => expect(at()).toContain('selected=sup-1'))
  })

  it('409 后重读到他人的改动：列出最新值，显式核对前不能提交，核对后带新版本提交', async () => {
    await openEdit()
    fill(/品类/, '我的品类')
    fill(/操作人/, '运营甲')
    // 他人在此期间保存了第 2 版，客户端尚不知道
    replace(detail('sup-1', { name: '合成供应商甲', category: '他人品类', version: 2 }))
    await user.click(save())
    const alert = await screen.findByText(/当前为第 2 版/)
    const box = alert.parentElement!
    expect(box).toHaveTextContent('品类：他人品类')
    expect(box).not.toHaveTextContent('地区')
    expect(field('category')).toHaveValue('我的品类') // 表单内容保留
    expect(save()).toBeDisabled()
    await user.click(save())
    expect(calls).toHaveLength(1)
    confirmReview()
    await user.click(save())
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(last('edit')).toMatchObject({ category: '我的品类', expected_version: 2, operator: '运营甲' })
    // 新版本是新的意图：换幂等键
    expect(last('edit').idempotency_key).not.toBe(calls[0]!.body.idempotency_key)
  })

  it('后台刷新带来新版本（没有 409）：同样先核对，不用旧表单直接覆盖', async () => {
    const client = open('/app/resources/sup-1/edit?mode=real')
    await screen.findByRole('form', { name: '编辑供应商档案' })
    fill(/品类/, '我的品类')
    fill(/操作人/, '运营甲')
    // 他人保存后，这份表单因后台刷新拿到了第 2 版
    replace(detail('sup-1', { name: '合成供应商甲', region: '他人地区', version: 2 }))
    await client.invalidateQueries({ queryKey: ['supplier-detail'] })
    const alert = await screen.findByText(/当前为第 2 版/)
    expect(alert.parentElement).toHaveTextContent('地区：他人地区')
    expect(field('region')).toHaveValue('') // 表单内容是打开时的值，没有被最新档案改写
    expect(save()).toBeDisabled()
    await user.click(save())
    expect(calls).toEqual([])
    confirmReview()
    await user.click(save())
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(last('edit')).toMatchObject({ category: '我的品类', region: null, expected_version: 2 })
  })

  it('重读失败：拿不到最新档案就禁止提交', async () => {
    await openEdit()
    fill(/品类/, '我的品类')
    fill(/操作人/, '运营甲')
    replace(detail('sup-1', { name: '合成供应商甲', category: '他人品类', version: 2 }))
    // 409 之后的那次重读会失败（读取带一次重试）
    detailError = new ApiError('http_500', '服务返回 HTTP 500', 500)
    await user.click(save())
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(await screen.findByText(/已禁止提交/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(save()).toBeDisabled()
    await user.click(save())
    expect(calls).toHaveLength(1)
    expect(store[0]).toMatchObject({ category: '他人品类', version: 2 })
  })

  it('已核对第 2 版后再遇冲突、重读失败：同样禁止提交', async () => {
    await reviewedThenConflicted()
    expect(save()).toBeDisabled()
    await user.click(save())
    expect(calls).toHaveLength(2)
    // 对第 2 版的核对不作数：服务端已判定它不是最新，清单与勾选都不再当作最新内容展示
    expect(screen.queryByText(/当前为第 \d+ 版/)).toBeNull()
    expect(screen.queryByRole('checkbox', { name: /已核对以上最新内容/ })).toBeNull()
    expect(screen.getByText(/已禁止提交/)).toBeInTheDocument()
    expect(field('category')).toHaveValue('我的品类') // 表单内容保留
    expect(store[0]).toMatchObject({ category: '他人品类二', version: 3 })
  })

  it('重试读取：再次失败仍禁止提交；读到第 3 版后须重新核对，带第 3 版提交', async () => {
    await reviewedThenConflicted()
    await user.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByText(/正在重新读取/)).toBeInTheDocument()
    expect(save()).toBeDisabled()
    expect(await screen.findByText(/已禁止提交/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(save()).toBeDisabled()
    await user.click(save())
    expect(calls).toHaveLength(2)
    // 读取恢复，拿到第 3 版：先前核对的是第 2 版，要重新核对
    detailError = null
    await user.click(screen.getByRole('button', { name: '重试读取' }))
    expect(await screen.findByText(/当前为第 3 版/)).toBeInTheDocument()
    expect(screen.queryByText(/已禁止提交/)).toBeNull()
    expect(screen.getByRole('checkbox', { name: /已核对以上最新内容/ })).not.toBeChecked()
    expect(save()).toBeDisabled()
    confirmReview()
    await waitFor(() => expect(save()).not.toBeDisabled())
    await user.click(save())
    await waitFor(() => expect(calls).toHaveLength(3))
    expect(last('edit')).toMatchObject({ category: '我的品类', expected_version: 3, operator: '运营甲' })
    expect(store[0]).toMatchObject({ category: '我的品类', version: 4 })
  })

  it('改名占用别家名称：409 name_taken 按重复防护提示，没有保存', async () => {
    reject = () => new ApiError('name_taken', '这个名称已是另一家供应商的别名', 409)
    await openEdit()
    fill(/供应商名称/, '合成供应商乙')
    fill(/操作人/, '运营甲')
    await user.click(save())
    expect(await screen.findByText(/服务端判定为重复供应商/)).toBeInTheDocument()
    expect(store[0]!.name).toBe('合成供应商甲')
  })
})

// ===== 联系记录 =====

describe('联系记录', () => {
  async function openContact() {
    open(`${RESOURCES}&selected=sup-1`)
    await within(dialog()).findByText('合成供应商甲', { selector: 'h2' })
    await user.click(within(dialog()).getByRole('button', { name: '追加联系记录' }))
    return within(dialog()).getByRole('form', { name: '追加联系记录' })
  }
  const contactForm = () => dialog().querySelector('form[aria-label="追加联系记录"]')!

  it('未来时间就地拦下', async () => {
    await openContact()
    fireEvent.change(contactForm().querySelector('input[type="datetime-local"]')!, { target: { value: '2099-01-01T10:00' } })
    fireEvent.change(contactForm().querySelector('textarea')!, { target: { value: '合成结果' } })
    fireEvent.change(within(dialog()).getByLabelText(/操作人/), { target: { value: '运营甲' } })
    await user.click(within(dialog()).getByRole('button', { name: '保存联系记录' }))
    expect(await within(dialog()).findByText('联系时间不能晚于现在')).toBeInTheDocument()
    expect(calls).toEqual([])
  })

  it('保存：载荷带版本、幂等键与操作人；之后按服务端结果显示新条数与版本', async () => {
    await openContact()
    fireEvent.change(contactForm().querySelector('input[type="datetime-local"]')!, { target: { value: '2026-12-01T10:00' } })
    fireEvent.change(contactForm().querySelector('textarea')!, { target: { value: ' 合成联系结果 ' } })
    fireEvent.change(contactForm().querySelector('input[type="text"]')!, { target: { value: '邮件 #1' } })
    fireEvent.change(within(dialog()).getByLabelText(/操作人/), { target: { value: '运营甲' } })
    await user.click(within(dialog()).getByRole('button', { name: '保存联系记录' }))
    expect(await screen.findByText(/已登记：联系记录/)).toBeInTheDocument()
    expect(last('contact')).toEqual({
      expected_version: 1, idempotency_key: expect.any(String), operator: '运营甲', method: 'email', result: '合成联系结果',
      at: '2026-12-01T02:00:00.000Z', evidence_ref: '邮件 #1', opportunity_id: null,
    })
    expect(dialog()).toHaveTextContent('共 1 条')
    expect(dialog()).toHaveTextContent('第 2 版')
  })

  it('409 版本冲突：提示并重读，表单内容保留', async () => {
    const form = await openContact()
    fireEvent.change(form.querySelector('input[type="datetime-local"]')!, { target: { value: '2026-12-01T10:00' } })
    fireEvent.change(form.querySelector('textarea')!, { target: { value: '保留我的结果' } })
    fireEvent.change(within(dialog()).getByLabelText(/操作人/), { target: { value: '运营甲' } })
    replace(detail('sup-1', { name: '合成供应商甲', version: 5 }))
    await user.click(within(dialog()).getByRole('button', { name: '保存联系记录' }))
    expect(await within(dialog()).findByText(/档案已被更新/)).toBeInTheDocument()
    expect(form.querySelector('textarea')).toHaveValue('保留我的结果')
    expect(within(dialog()).getByText(/档案已被更新/)).toHaveTextContent('当前为第 5 版')
  })
})

// ===== 报价关联与商机选择器 =====

describe('报价关联', () => {
  async function openLinker(count = 1) {
    oppList = Array.from({ length: count }, (_, i) => ({ id: `${OPP}-${i}`, title: '同标题商机', status: 'passed' }))
    open(`${RESOURCES}&selected=sup-1`)
    await within(dialog()).findByText('合成供应商甲', { selector: 'h2' })
    await user.click(within(dialog()).getByRole('button', { name: '关联已有报价' }))
  }

  it('已关联的与没有任务号的报价不列出；提交带商机、任务、事件、版本、幂等键与操作人', async () => {
    await openLinker()
    await user.click(await within(dialog()).findByRole('button', { name: /同标题商机/ }))
    const radios = await within(dialog()).findAllByRole('radio')
    expect(radios).toHaveLength(1)
    expect(radios[0]).toHaveAttribute('value', 'seed-0')
    await user.click(radios[0]!)
    fireEvent.change(within(dialog()).getByLabelText(/操作人/), { target: { value: '运营甲' } })
    await user.click(within(dialog()).getByRole('button', { name: '确认关联' }))
    expect(await screen.findByText(/已登记：报价关联/)).toBeInTheDocument()
    expect(last('quote')).toEqual({
      event_id: 'seed-0', task_id: 9, opportunity_id: `${OPP}-0`, expected_version: 1, idempotency_key: expect.any(String), operator: '运营甲',
    })
    expect(dialog()).toHaveTextContent('已关联 2 条')
  })

  it('业务拒绝（422 supplier_mismatch）：显示原因，留在面板里', async () => {
    reject = () => new ApiError('supplier_mismatch', '报价上的供应方与档案名称不一致', 422)
    await openLinker()
    await user.click(await within(dialog()).findByRole('button', { name: /同标题商机/ }))
    await user.click((await within(dialog()).findAllByRole('radio'))[0]!)
    fireEvent.change(within(dialog()).getByLabelText(/操作人/), { target: { value: '运营甲' } })
    await user.click(within(dialog()).getByRole('button', { name: '确认关联' }))
    expect(await within(dialog()).findByText('报价上的供应方与档案名称不一致')).toBeInTheDocument()
    expect(within(dialog()).getByRole('button', { name: '确认关联' })).toBeInTheDocument()
    expect(store[0]!.quote_count).toBe(1)
  })

  it('商机选择器可翻页：第 20 条之后的同标题商机也能选中', async () => {
    await openLinker(45)
    await within(dialog()).findAllByRole('button', { name: /同标题商机/ })
    expect(within(dialog()).getAllByRole('button', { name: /同标题商机/ })).toHaveLength(20)
    expect(within(dialog()).getByRole('navigation', { name: '商机分页' })).toHaveTextContent('第 1 / 3 页 · 共 45 条')
    expect(within(dialog()).getByRole('button', { name: '商机上一页' })).toBeDisabled()
    await user.click(within(dialog()).getByRole('button', { name: '商机下一页' }))
    expect(await within(dialog()).findByText(`${OPP}-20`)).toBeInTheDocument()
    expect(oppPages).toEqual([1, 2])
    await user.click(within(dialog()).getByRole('button', { name: '商机下一页' }))
    expect(await within(dialog()).findByText(`${OPP}-44`)).toBeInTheDocument()
    expect(within(dialog()).getAllByRole('button', { name: /同标题商机/ })).toHaveLength(5)
    expect(within(dialog()).getByRole('button', { name: '商机下一页' })).toBeDisabled()
    expect(oppPages).toEqual([1, 2, 3])
    await user.click(within(dialog()).getAllByRole('button', { name: /同标题商机/ }).at(-1)!)
    expect(await within(dialog()).findByText('已选商机：同标题商机')).toBeInTheDocument()
    // 第 3 页选中的商机：提交时带的是它的 id
    await user.click((await within(dialog()).findAllByRole('radio'))[0]!)
    fireEvent.change(within(dialog()).getByLabelText(/操作人/), { target: { value: '运营甲' } })
    await user.click(within(dialog()).getByRole('button', { name: '确认关联' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(last('quote')).toMatchObject({ opportunity_id: `${OPP}-44`, event_id: 'seed-0', task_id: 9 })
  })
})

// ===== 条数、返回与重开 =====

describe('详情抽屉', () => {
  it('条数按服务端总数显示；内嵌条数少于总数时注明只展示最近多少条', async () => {
    store[0] = detail('sup-1', {
      name: '合成供应商甲', version: 9, contact_count: 87, quote_count: 61,
      contacts: Array.from({ length: 50 }, (_, i) => contact(i + 1)), quotes: Array.from({ length: 50 }, (_, i) => quote(i + 1)),
    })
    open(`${RESOURCES}&selected=sup-1`)
    await within(dialog()).findByText('合成供应商甲', { selector: 'h2' })
    expect(within(dialog()).getByRole('heading', { name: /联系历史/ })).toHaveTextContent('共 87 条 · 只展示最近 50 条')
    expect(within(dialog()).getByRole('heading', { name: /报价对照/ })).toHaveTextContent('已关联 61 条 · 只展示最近 50 条')
    expect(dialog()).toHaveTextContent('别名与曾用名')
  })

  it('总数不超过内嵌条数时不出现截断说明', async () => {
    open(`${RESOURCES}&selected=sup-2`)
    await within(dialog()).findByText('合成供应商乙', { selector: 'h2' })
    expect(within(dialog()).getByRole('heading', { name: /联系历史/ })).toHaveTextContent('共 0 条')
    expect(dialog()).not.toHaveTextContent('只展示最近')
  })

  it('关闭抽屉再打开同一档案：不残留上一轮的表单与提示', async () => {
    open(`${RESOURCES}&selected=sup-1`)
    await within(dialog()).findByText('合成供应商甲', { selector: 'h2' })
    await user.click(within(dialog()).getByRole('button', { name: '追加联系记录' }))
    fireEvent.change(dialog().querySelector('textarea')!, { target: { value: '没保存的草稿' } })
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await user.click(screen.getByRole('link', { name: '查看供应商 合成供应商甲' }))
    await within(dialog()).findByText('合成供应商甲', { selector: 'h2' })
    expect(within(dialog()).queryByRole('form', { name: '追加联系记录' })).not.toBeInTheDocument()
    expect(within(dialog()).queryByRole('button', { name: '追加联系记录' })).toBeInTheDocument()
  })

  it('浏览器返回关闭抽屉，关键词筛选保留', async () => {
    open(`${RESOURCES}&q=合成`, { back: true })
    await user.click(await screen.findByRole('link', { name: '查看供应商 合成供应商甲' }))
    await within(dialog()).findByText('合成供应商甲', { selector: 'h2' })
    await user.click(screen.getByRole('button', { name: '测试：浏览器返回', hidden: true }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(at()).toBe('/resources?mode=real&q=合成')
    expect(screen.getByRole('searchbox', { name: '搜索供应商' })).toHaveValue('合成')
  })
})

// ===== 只读断言的可写正对照 =====

// resources.test.tsx 用同样的查询断言只读下没有新建与编辑入口。这两个入口是带 role="button" 的链接，
// 按 link 找永远查不到（否定断言恒真）；这里证明按 button 找在可写实例里确实查得到，那边的否定断言才有意义。
describe('只读断言的可写正对照', () => {
  it('可写实例：新建供应商与编辑档案入口按 button 角色能找到', async () => {
    open(RESOURCES)
    expect(await screen.findByRole('button', { name: /新建供应商/ })).toBeInTheDocument()
    // 抽屉是模态的，打开后抽屉外的内容对角色查询不可见：先断言列表，再点开抽屉
    await user.click(await screen.findByRole('link', { name: '查看供应商 合成供应商甲' }))
    expect(await within(dialog()).findByRole('button', { name: '编辑档案' })).toBeInTheDocument()
  })
})

// ===== 三类失败提示 =====

describe('提交失败的三类提示', () => {
  async function openNew() {
    open(RESOURCES)
    await user.click(await screen.findByRole('button', { name: /新建供应商/ }))
    await screen.findByRole('form', { name: '新建供应商档案' })
    fill(/供应商名称/, '合成新供应商')
    fill(/操作人/, '运营甲')
  }

  it('写入被拒（实例只读）：不显示为已保存', async () => {
    reject = () => new ApiError('admin_not_configured', '服务未开放管理写入', 503)
    await openNew()
    await user.click(save())
    expect(await screen.findByText('写入被拒绝')).toBeInTheDocument()
    expect(screen.getByText(/当前实例未开放管理写入/)).toBeInTheDocument()
    expect(at()).not.toContain('selected=')
  })

  it('网络失败后重送：提示结果未知，重送复用同一个幂等键', async () => {
    reject = () => new ApiError('network', '无法连接服务，请确认本机 API 已启动', 0)
    await openNew()
    await user.click(save())
    expect(await screen.findByText(/这次提交是否已保存未知/)).toBeInTheDocument()
    const first = last('create')
    reject = null
    await user.click(save())
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(last('create')).toEqual(first)
    expect(store).toHaveLength(3)
  })

  it('业务拒绝（422）：显示服务端原因，可修改后再提交', async () => {
    reject = () => new ApiError('invalid_parameter', '备注过长', 422)
    await openNew()
    await user.click(save())
    expect(await screen.findByText('备注过长')).toBeInTheDocument()
    expect(screen.getByText('服务端没有接受这次提交：按提示修改后再提交。')).toBeInTheDocument()
  })
})

// ===== live 绑定：请求构成与响应校验 =====

describe('live 绑定（fetch 桩）', () => {
  const fetchMock = vi.fn()
  const reply = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body })
  const lastCall = () => fetchMock.mock.calls.at(-1)! as unknown as [string, RequestInit]

  it('读取与写入的地址、CSRF 头与请求体；响应缺字段或枚举不符时抛 contract_mismatch', async () => {
    fetchMock.mockImplementation(async (input: string | URL) => {
      const path = String(input)
      if (path.includes('/admin/capability')) return reply(200, env(capability))
      if (path.includes('/admin/suppliers?')) return reply(200, env({ items: [toItem(store[0]!)], total: 1, page: 2, page_size: 10, q: '合成', sort: 'name', order: 'asc' }))
      if (path.endsWith('/sup-1')) return reply(200, env(store[0]!))
      if (path.endsWith('/sup-2')) return reply(200, env({ ...store[1]!, contact_method: undefined }))
      if (path.endsWith('/contacts')) return reply(200, env(writeResult(store[1]!, 'contact', '运营甲')))
      return reply(200, env(writeResult(store[0]!, 'create', '运营甲')))
    })
    vi.stubGlobal('fetch', fetchMock)
    const suppliers = liveApi(true).suppliers!

    await suppliers.list({ q: ' 合成 ', page: 2, page_size: 10 })
    expect(String(fetchMock.mock.calls[0]![0])).toBe('/api/v1/admin/suppliers?q=%E5%90%88%E6%88%90&page=2&page_size=10')

    expect((await suppliers.detail('sup-1')).data.supplier_id).toBe('sup-1')
    await expect(suppliers.detail('sup-2')).rejects.toMatchObject({ code: 'contract_mismatch' })

    await suppliers.create({ name: '合成新供应商', category: null, region: null, contact_person: null, contact_method: null, notes: null, idempotency_key: 'k-1', operator: '运营甲' })
    expect(String(lastCall()[0])).toBe('/api/v1/admin/suppliers')
    expect(lastCall()[1].method).toBe('POST')
    expect(lastCall()[1].headers).toMatchObject({ 'x-csrf-token': 'tk-1', 'content-type': 'application/json' })
    expect(lastCall()[1].headers).not.toHaveProperty('idempotency-key')
    expect(JSON.parse(String(lastCall()[1].body))).toMatchObject({ idempotency_key: 'k-1', operator: '运营甲' })

    // 没先打开探测管理也能提交：提交前补一次能力发现
    await suppliers.appendContact('sup-2', { expected_version: 1, idempotency_key: 'k-2', operator: '运营甲', method: 'email', result: '合成' })
    expect(String(lastCall()[0])).toBe('/api/v1/admin/suppliers/sup-2/contacts')
    expect(lastCall()[1].headers).toMatchObject({ 'x-csrf-token': 'tk-1' })
  })
})
