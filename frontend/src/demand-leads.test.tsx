// I4 商机中心双线首屏测试：采购线（需求线索）列表区、同布局详情抽屉与两条线共用的运营核查记录。
// 全部为合成夹具（test/demand-fixtures），不含真实个案或链接；请求都打在挂到 apiFor('real') 上的桩客户端。
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { apiFor, type AdminApi, type Capability, type DemandLeadsApi, type DemandLeadDetail, type DemandNoteSaveResult, type Envelope, type ManageOpportunitiesData, type OpportunityCenterApi, type OpportunityNotesApi, type OpportunityQuery } from './api'
import { adminMeta, demandDetail, demandDetailEnvelope, demandDetailMaterial, demandItem, demandItemMaterial, demandListEnvelope, demandMaterial, demandNoteSaveEnvelope, demandWithNote } from './test/demand-fixtures'

const text = () => document.body.textContent ?? ''

const capability = (patch: Partial<Capability> = {}): Capability => ({
  write_enabled: true,
  reason_code: null,
  reason: null,
  csrf_token: 'tk-demand',
  replay_only: false,
  scheduler: { automatic: false, interval_seconds: null, state: 'disabled', last_tick_at: null, last_error: null },
  scouts: 1,
  frozen_report: false,
  ...patch,
})

/** 管理商机列表（博主线）返回空：采购线区块不依赖它；详情只在选中 wbop- 时被读取 */
function emptyManageList(): Envelope<ManageOpportunitiesData> {
  const page: ManageOpportunitiesData = {
    items: [], total: 0, page: 1, page_size: 20, groups: null, group_by: null, group: null,
    scout_id: null, scout_name: null, batches: [], data_origin: 'operational', excluded_other_path_type: 0,
  }
  return { data: page, meta: adminMeta }
}

interface Hooks {
  demandList: ReturnType<typeof vi.fn>
  demandDetailFn: ReturnType<typeof vi.fn>
  saveDemandNote: ReturnType<typeof vi.fn>
  saveOpportunityNote: ReturnType<typeof vi.fn>
}

/** 打开商机中心真实页并挂上管理能力、管理商机（空）与采购线桩客户端 */
function openAt(search: string, detail: DemandLeadDetail = demandDetail): Hooks {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const real = apiFor('real')
  const hooks: Hooks = {
    demandList: vi.fn(async () => demandListEnvelope()),
    demandDetailFn: vi.fn(async () => demandDetailEnvelope(hooks.saveDemandNote.mock.results.length > 0 ? demandWithNote : detail)),
    saveDemandNote: vi.fn(async () => demandNoteSaveEnvelope(demandWithNote)),
    saveOpportunityNote: vi.fn(),
  }
  ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
  ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
    list: async (_query: OpportunityQuery) => emptyManageList(),
  } as unknown as OpportunityCenterApi
  ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
    list: hooks.demandList as unknown as DemandLeadsApi['list'],
    detail: hooks.demandDetailFn as unknown as DemandLeadsApi['detail'],
    saveNote: hooks.saveDemandNote as unknown as DemandLeadsApi['saveNote'],
  }
  ;(real as { opportunityNotes?: OpportunityNotesApi }).opportunityNotes = {
    saveNote: hooks.saveOpportunityNote as unknown as OpportunityNotesApi['saveNote'],
  }
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[`/app/opportunities?mode=real${search}`]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return hooks
}

afterEach(() => {
  const real = apiFor('real') as unknown as Record<string, unknown>
  for (const key of ['manage', 'opportunityCenter', 'demandLeads', 'opportunityNotes']) delete real[key]
  vi.restoreAllMocks()
})

describe('商机中心 · 采购线首屏（I4）', () => {
  it('需求详情提供主商机与转载入口，点击转载按其原 ID 读取', async () => {
    const user = userEvent.setup()
    const copy = 'dmd-' + '2'.repeat(20)
    const ref = 'wbop-' + '1'.repeat(20)
    const hooks = openAt(`&selected=${demandDetail.id}`, { ...demandDetail, related_records: [
      { id: ref, title: '主商机', kind: 'opportunity', reason: '同一公告' },
      { id: copy, title: '站点乙', kind: 'repost', reason: '转载注明原帖' },
    ] })
    const main = await screen.findByRole('link', { name: '查看采购商机 · 主商机' })
    expect(main).toHaveAttribute('href', `/app/opportunities?mode=real&selected=${ref}`)
    await user.click(screen.getByRole('link', { name: '查看转载 · 站点乙' }))
    expect(hooks.demandDetailFn.mock.calls.some(([id]) => id === copy)).toBe(true)
  })

  it('列表区显示业务标题、来源与下一步；工作台商机列表不包含需求线索', async () => {
    openAt('')
    expect(await screen.findByText('合成标段 · 钻头与切割片供货')).toBeInTheDocument()
    expect(screen.getByText('tender.example.test')).toBeInTheDocument()
    expect(screen.getByText('打开定价表，核对逐项规格和预计数量。')).toBeInTheDocument()
    expect(screen.getByText('待人工跟进')).toBeInTheDocument()
    // 需求线索另列说明
    expect(text()).toContain('与工作台商机分列，互不计入统计')
    // 管理商机列表为空：商机区显示空态，而采购线有数据
    expect(text()).toContain('没有符合条件的商机')
  })

  it('打开 A 线抽屉：来源、当前判断、依据、下一步、原文链接、追溯折叠与核查区按同一布局展示', async () => {
    const hooks = openAt('&selected=dmd-fixture000000000001')
    expect(await screen.findByRole('heading', { name: '合成标段 · 钻头与切割片供货' })).toBeInTheDocument()
    expect(hooks.demandDetailFn).toHaveBeenCalledWith('dmd-fixture000000000001')
    // 来源区：平台、发布者缺失状态、带用途的原文与相关链接
    expect(text()).toContain('发布平台')
    expect(text()).toContain('tender.example.test')
    expect(text()).toContain('未知')
    expect(screen.getByRole('link', { name: '原文 ↗' })).toHaveAttribute('href', 'https://tender.example.test/Notice/1/OCDS/ReleasePackage')
    expect(screen.getByRole('link', { name: '原公告页（浏览器打开） ↗' })).toHaveAttribute('href', 'https://tender.example.test/Notice/1')
    // 当前判断与依据、下一步（与列表同一个核查问题）
    expect(text()).toContain('待人工跟进')
    expect(text()).toContain('买家确认 0')
    expect(text()).toContain('公告已发布；逐项数量与单价未列出')
    expect(screen.getAllByText('打开定价表，核对逐项规格和预计数量。').length).toBeGreaterThan(0)
    expect(text()).toContain('市场价参照（合成值）')
    // 追溯信息折叠：展开后显示批次、清单文件与 Scout 缺失说明
    await userEvent.click(screen.getByRole('button', { name: '查看追溯信息' }))
    expect(await screen.findByText('syn-batch-a')).toBeInTheDocument()
    expect(text()).toContain('syn-leads.json')
    expect(text()).toContain('缺失：需求线索经批次清单导入，不经 Scout 运行')
    // 付款方未知与回执缺失状态
    expect(text()).toContain('付款方')
    expect(text()).toContain('尚未外发联系')
  })

  it('记录核查结果：必填校验拦截空提交；填写后保存并回读，线索状态与统计说明不变', async () => {
    const hooks = openAt('&selected=dmd-fixture000000000001')
    await screen.findByRole('heading', { name: '合成标段 · 钻头与切割片供货' })
    await userEvent.click(screen.getByRole('button', { name: '记录核查结果' }))
    // 空表单直接提交：缺核查问题、证据出处、操作人，不发生请求
    await userEvent.click(screen.getByRole('button', { name: '保存核查记录' }))
    expect(screen.getByText('请填写证据出处')).toBeInTheDocument()
    expect(screen.getByText('请填写操作人')).toBeInTheDocument()
    expect(hooks.saveDemandNote).not.toHaveBeenCalled()
    // 填写后保存：请求体带核查四要素；响应里的刷新详情写回缓存，记录出现在列表
    await userEvent.clear(screen.getByLabelText(/^核查问题/))
    await userEvent.type(screen.getByLabelText(/^核查问题/), '定价表的逐项规格和预计数量是否已核对？')
    await userEvent.selectOptions(screen.getByLabelText(/^核查结果/), 'partial')
    await userEvent.type(screen.getByLabelText(/核查明细/), '已拿到文件名与版本；数量列待复核。')
    await userEvent.type(screen.getByLabelText(/^证据出处/), '合成标书定价表 第 12 行')
    await userEvent.type(screen.getByLabelText(/后续事项/), '2026-12-11 复核数量列')
    await userEvent.type(screen.getByLabelText(/^操作人/), '合成运营')
    await userEvent.click(screen.getByRole('button', { name: '保存核查记录' }))
    expect(hooks.saveDemandNote).toHaveBeenCalledTimes(1)
    const [entityId, body] = hooks.saveDemandNote.mock.calls[0] as unknown as [string, Record<string, unknown>]
    expect(entityId).toBe('dmd-fixture000000000001')
    expect(body).toMatchObject({
      question: '定价表的逐项规格和预计数量是否已核对？',
      result: 'partial',
      evidence_ref: '合成标书定价表 第 12 行',
      operator: '合成运营',
    })
    expect(body.idempotency_key).toBeTruthy()
    expect(await screen.findByText('部分核实')).toBeInTheDocument()
    expect(text()).toContain('共 1 条')
    // 表单已收起，主操作按钮回到可再次打开
    expect(screen.getByRole('button', { name: '记录核查结果' })).toBeInTheDocument()
  })

  it('重复提交同一内容走幂等重放：提示已保存过，不产生第二条记录', async () => {
    const replayEnvelope: Envelope<DemandNoteSaveResult> = {
      data: { note: demandWithNote.notes[0]!, replayed: true, lead: demandWithNote },
      meta: adminMeta,
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    const saveDemandNote = vi.fn(async () => replayEnvelope)
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: vi.fn(async () => demandListEnvelope()),
      detail: vi.fn(async () => demandDetailEnvelope(demandWithNote)),
      saveNote: saveDemandNote as unknown as DemandLeadsApi['saveNote'],
    }
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real&selected=dmd-fixture000000000001']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByRole('heading', { name: '合成标段 · 钻头与切割片供货' })
    expect(await screen.findByText('部分核实')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '记录核查结果' }))
    // 表单预填当前核查问题；提交同一问题同样内容 → 同一幂等键 → 服务端重放
    expect(screen.getByLabelText(/^核查问题/)).toHaveValue(demandItem.next_step)
    await userEvent.clear(screen.getByLabelText(/^核查问题/))
    await userEvent.type(screen.getByLabelText(/^核查问题/), '定价表的逐项规格和预计数量是否已核对？')
    await userEvent.type(screen.getByLabelText(/^证据出处/), '合成标书定价表 第 12 行')
    await userEvent.type(screen.getByLabelText(/^操作人/), '合成运营')
    await userEvent.click(screen.getByRole('button', { name: '保存核查记录' }))
    expect(saveDemandNote).toHaveBeenCalledTimes(1)
    expect(await screen.findByText(/已经保存过（幂等重放）/)).toBeInTheDocument()
    // 记录仍是一条
    expect(text()).toContain('共 1 条')
  })

  it('B 线商机共用同一核查记录区：保存走 opportunityNotes，记录形状一致', async () => {
    // 直接渲染共享区组件：kind=opportunity，桩 opportunityNotes
    const { VerificationNoteSection } = await import('./components/verification-note')
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    const saveOpportunityNote = vi.fn(async () => ({
      data: {
        note: { ...demandWithNote.notes[0]!, entity_type: 'workbench_opportunity' as const },
        replayed: false,
        opportunity: {},
      },
      meta: adminMeta,
    }))
    ;(real as { opportunityNotes?: OpportunityNotesApi }).opportunityNotes = {
      saveNote: saveOpportunityNote as unknown as OpportunityNotesApi['saveNote'],
    }
    render(
      <QueryClientProvider client={client}>
        <VerificationNoteSection mode="real" kind="opportunity" entityId="wbop-fixture" notes={[]} />
      </QueryClientProvider>,
    )
    expect(text()).toContain('内部核查记录')
    expect(text()).toContain('不触发买家回复、需求确认、阶段变更')
    await userEvent.click(screen.getByRole('button', { name: '记录核查结果' }))
    await userEvent.type(screen.getByLabelText(/^核查问题/), '博主公开内容能否解答制作与调节问题？')
    await userEvent.type(screen.getByLabelText(/^证据出处/), '合成频道教程页')
    await userEvent.type(screen.getByLabelText(/^操作人/), '合成运营')
    await userEvent.click(screen.getByRole('button', { name: '保存核查记录' }))
    expect(saveOpportunityNote).toHaveBeenCalledTimes(1)
    const [id, body] = saveOpportunityNote.mock.calls[0] as unknown as [string, Record<string, unknown>]
    expect(id).toBe('wbop-fixture')
    expect(body.question).toContain('博主公开内容')
  })

  it('采购线读取失败只报本区错误，不阻塞工作台商机列表', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: 1, retryDelay: 0 } } })
    const real = apiFor('real')
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: vi.fn(async () => { throw new Error('boom') }),
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('需求线索（采购线）读取失败')).toBeInTheDocument()
    expect(text()).toContain('没有符合条件的商机')
  })

  it('无需求线索批次时整区不显示', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: vi.fn(async () => demandListEnvelope([])),
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByText('没有符合条件的商机')
    expect(screen.queryByText('需求线索 · 采购线')).not.toBeInTheDocument()
  })
})

describe('商机中心 · 模式隔离（I4 复验）', () => {
  it('缺省（演示）模式打开 dmd- 深链：不发任何真实采购读写请求，抽屉只给说明态', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    const demandDetailFn = vi.fn(async () => demandDetailEnvelope())
    const demandList = vi.fn(async () => demandListEnvelope())
    const saveDemandNote = vi.fn()
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: demandList as unknown as DemandLeadsApi['list'],
      detail: demandDetailFn as unknown as DemandLeadsApi['detail'],
      saveNote: saveDemandNote as unknown as DemandLeadsApi['saveNote'],
    }
    // 缺省模式：地址不带 mode=real
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?selected=dmd-fixture000000000001']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('演示模式不读取需求线索')).toBeInTheDocument()
    expect(demandDetailFn).not.toHaveBeenCalled()
    expect(demandList).not.toHaveBeenCalled()
    expect(saveDemandNote).not.toHaveBeenCalled()
  })

  it('真实模式但实例未开放管理：抽屉不发详情请求，显式说明能力边界', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    const demandDetailFn = vi.fn(async () => demandDetailEnvelope())
    ;(real as { manage?: AdminApi }).manage = {
      capability: async () => capability({ write_enabled: false, reason_code: 'admin_read_only' }),
    } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      detail: demandDetailFn as unknown as DemandLeadsApi['detail'],
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real&selected=dmd-fixture000000000001']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('本实例未开放管理')).toBeInTheDocument()
    expect(demandDetailFn).not.toHaveBeenCalled()
  })

  it('按探测筛选：采购线整区不展示、不发需求线索请求（批次清单导入的线索与该 Scout 无关）', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    const demandList = vi.fn(async () => demandListEnvelope())
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
      scoutQuery: (scoutId: string) => ({ scout_id: scoutId }),
      scoutScopeOf: () => null,
      scoutNameOf: () => null,
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: demandList as unknown as DemandLeadsApi['list'],
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real&scout=sc-1']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByText(/服务没有确认按探测 sc-1 过滤/)
    expect(screen.queryByText('需求线索 · 采购线')).not.toBeInTheDocument()
    expect(demandList).not.toHaveBeenCalled()
  })
})

describe('商机中心 · 可信业务资料首屏（I4 复验）', () => {
  it('列表行按样稿口径：业务标题、平台 · 发布者与当前核查问题；技术 ID 与批次不进首屏', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: vi.fn(async () => demandListEnvelope([demandItemMaterial])),
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('合成标段 4 · 钻头与切割片供货')).toBeInTheDocument()
    expect(screen.getByText('Example Tender · 示例住房管理局')).toBeInTheDocument()
    expect(screen.getByText('采购方要求供应哪些规格、各多少？')).toBeInTheDocument()
    // 技术引用折叠：行内不再出现稳定引用与批次 / 线索 id
    expect(screen.queryByText(/dmd-fixture000000000001/)).not.toBeInTheDocument()
    expect(screen.queryByText(/syn-batch-a/)).not.toBeInTheDocument()
    // 原始记录标题与导入说明不作为首屏标题 / 问题
    expect(screen.queryByText('合成标段 · 钻头与切割片供货')).not.toBeInTheDocument()
    expect(screen.queryByText('打开定价表，核对逐项规格和预计数量。')).not.toBeInTheDocument()
  })

  it('A 线抽屉有业务资料：人读原文为首选链接、依据给已知事实、记录摘要折叠、问题与表单一致', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: vi.fn(async () => demandListEnvelope([demandItemMaterial])),
      detail: vi.fn(async () => demandDetailEnvelope(demandDetailMaterial)),
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real&selected=dmd-fixture000000000001']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('heading', { name: '合成标段 4 · 钻头与切割片供货' })).toBeInTheDocument()
    // 来源区：平台 · 发布者，人读公告为首选原文链接（不是机器可读的 OCDS 地址）
    expect(screen.getByText('Example Tender · 示例住房管理局')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '查看采购方公告 ↗' })).toHaveAttribute('href', 'https://tender.example.test/Notice/1')
    // 依据：已知事实；入池记录摘要与供应证据折叠，展开才可见
    expect(screen.getByText('标段估计金额为 £43,000（未税）；公开公告未列出逐项数量和单价。')).toBeInTheDocument()
    expect(screen.queryByText('公告已发布；逐项数量与单价未列出')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '入池记录摘要与供应证据' }))
    expect(await screen.findByText('公告已发布；逐项数量与单价未列出，待取得标书后核对。')).toBeInTheDocument()
    // 下一步与核查表单是同一个问题（当前核查问题；列表行的同一问题在抽屉后面也可见）
    expect(screen.getAllByText('采购方要求供应哪些规格、各多少？').length).toBeGreaterThanOrEqual(1)
    // 复检三要素：首屏速览条含核查主按钮 + 问题全文 + 原文主入口（同名链接不再在来源区重复）
    const primary = document.querySelector('[data-verify-primary]')
    expect(primary?.textContent).toContain('记录核查结果')
    expect(primary?.textContent).toContain('采购方要求供应哪些规格、各多少？')
    expect(primary?.querySelector('[data-verify-original]')?.getAttribute('href')).toBe('https://tender.example.test/Notice/1')
    expect(screen.getAllByRole('button', { name: '记录核查结果' }).length).toBe(1)
    expect(screen.getAllByRole('link', { name: '查看采购方公告 ↗' }).length).toBe(1)
    await userEvent.click(await screen.findByRole('button', { name: '记录核查结果' }))
    expect(screen.getByLabelText(/^核查问题/)).toHaveValue('采购方要求供应哪些规格、各多少？')
    // 技术 ID 与批次、资料出处折叠进追溯信息
    expect(screen.queryByText('syn-batch-a')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '查看追溯信息' }))
    expect(await screen.findByText('syn-batch-a')).toBeInTheDocument()
    expect(screen.getByText('合成核查记录（测试）：标段事实核对 2026-12-09')).toBeInTheDocument()
  })

  it('实体切换重置核查草稿：换一条线索后表单回到初始值，不沿用上一条已输入内容', async () => {
    const other: DemandLeadDetail = {
      ...demandDetailMaterial,
      id: 'dmd-fixture000000000002',
      title: '合成标段 9 · 其他供货',
      next_step: '另一条线索的核查问题。',
      material: { ...demandMaterial, subject: 'syn-batch-a/syn-lead-2', title: '合成标段 9 · 其他供货',
        question: { text: '另一条线索的核查问题。', links: [] } },
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const real = apiFor('real')
    ;(real as { manage?: AdminApi }).manage = { capability: async () => capability() } as unknown as AdminApi
    ;(real as { opportunityCenter?: OpportunityCenterApi }).opportunityCenter = {
      list: async () => emptyManageList(),
    } as unknown as OpportunityCenterApi
    ;(real as { demandLeads?: DemandLeadsApi }).demandLeads = {
      list: vi.fn(async () => demandListEnvelope([demandItemMaterial, {
        ...demandItemMaterial, id: 'dmd-fixture000000000002', title: '合成标段 9 · 其他供货',
        next_step: '另一条线索的核查问题。',
        material: { ...demandMaterial, subject: 'syn-batch-a/syn-lead-2', title: '合成标段 9 · 其他供货',
          question: { text: '另一条线索的核查问题。', links: [] } },
      }])),
      detail: vi.fn(async (id: string) => demandDetailEnvelope(id === 'dmd-fixture000000000002' ? other : demandDetailMaterial)),
    } as unknown as DemandLeadsApi
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter basename="/app" initialEntries={['/app/opportunities?mode=real&selected=dmd-fixture000000000001']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    await screen.findByRole('heading', { name: '合成标段 4 · 钻头与切割片供货' })
    await userEvent.click(screen.getByRole('button', { name: '记录核查结果' }))
    await userEvent.type(screen.getByLabelText(/^操作人/), '上一条的操作人')
    // 换实体：点第二条线索的行链接
    await userEvent.click(screen.getByRole('link', { name: '查看需求线索 合成标段 9 · 其他供货' }))
    expect(await screen.findByRole('heading', { name: '合成标段 9 · 其他供货' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '记录核查结果' }))
    expect(screen.getByLabelText(/^核查问题/)).toHaveValue('另一条线索的核查问题。')
    expect(screen.getByLabelText(/^操作人/)).toHaveValue('')
  })
})
