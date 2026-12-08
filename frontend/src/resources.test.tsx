import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import App from './App'
import { SUPPLIER_SAMPLE_NOTE, contactBody, patchSearch, quoteText, readSupplierQuery, validateContactDraft, type AdminSupplierQuote } from './api'

// M6 资源中心：示例样例（mock 传输的演示数据，只读）、只读实例与来源健康入口，及接缝里的纯函数。
// 管理态（新建、编辑、联系追加、报价关联）的合成桩用例在 resources-manage.test.tsx。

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
const supplierLinks = () => screen.findAllByRole('link', { name: /^查看供应商 / })
// 新建入口与「编辑档案」都是带 role="button" 的链接（Button nativeButton={false} 渲染 Link），按 link 找永远找不到，
// 否定断言会恒真。这里按 button 查；可写实例里同一查询能找到入口，见 resources-manage.test.tsx 的正对照。
const createEntry = () => screen.queryByRole('button', { name: /新建供应商/ })

describe('资源中心 · 示例样例（演示数据，只读）', () => {
  it('列出样例并标明只读，没有新建与管理入口', async () => {
    open('/app/resources')
    expect(await supplierLinks()).toHaveLength(4) // 表格 4 行；窄屏卡片的链接以档案名为名，不重复计
    expect(screen.getByText(SUPPLIER_SAMPLE_NOTE)).toBeInTheDocument()
    expect(createEntry()).not.toBeInTheDocument()
    expect(document.querySelector('[data-manage="true"]')).toBeNull()
  })

  it('关键词写入地址：筛选在地址里，刷新可还原', async () => {
    const user = userEvent.setup()
    open('/app/resources')
    await supplierLinks()
    await user.type(screen.getByRole('searchbox', { name: '搜索供应商' }), '包装')
    expect(await screen.findAllByRole('link', { name: '查看供应商 义乌市恒达包装示例厂' })).toHaveLength(1)
    // 筛选切换期间保留上一批数据：等列表换成新结果再断言旧档案已不在
    await waitFor(() => expect(screen.queryByRole('link', { name: '查看供应商 深圳市联创电子示例厂' })).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: /清除筛选/ })).toBeInTheDocument()
  })

  it('详情抽屉按地址打开：档案、联系历史与报价对照，未知值写未知，没有登记入口', async () => {
    open('/app/resources?selected=demo-sp-1')
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('深圳市联创电子示例厂', { selector: 'h2' })).toBeInTheDocument()
    expect(within(dialog).getByText('已回复可报价，等待规格确认')).toBeInTheDocument()
    // 第二条报价缺起订量、交付条件与有效期：保留未知，不补默认值
    expect(within(dialog).getAllByText('未知').length).toBeGreaterThanOrEqual(3)
    expect(within(dialog).getAllByText('示例采购询价一').length).toBe(3) // 1 条联系记录 + 2 条报价
    expect(within(dialog).queryByRole('button', { name: '追加联系记录' })).not.toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: '关联已有报价' })).not.toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: '编辑档案' })).not.toBeInTheDocument()
  })

  it('缺失（404）：给出可返回列表的提示，不显示档案', async () => {
    open('/app/resources?selected=demo-sp-none')
    const dialog = await screen.findByRole('dialog')
    // 读取带一次重试：错误态要等重试结束才出现
    expect(await within(dialog).findByText('找不到该供应商', {}, { timeout: 4000 })).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: '返回列表' })).toBeInTheDocument()
  })

  it('空档案：没有联系与报价时逐项说明', async () => {
    open('/app/resources?selected=demo-sp-4')
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('宁波海拓五金示例有限公司', { selector: 'h2' })).toBeInTheDocument()
    expect(within(dialog).getByText('还没有联系记录。')).toBeInTheDocument()
    expect(within(dialog).getByText('还没有关联的报价。')).toBeInTheDocument()
  })
})

describe('资源中心 · 只读实例', () => {
  it('真实模式未接入数据来源：只给说明，不出现档案、表格与新建入口', async () => {
    open('/app/resources?mode=real')
    expect(await screen.findByRole('note')).toHaveTextContent('当前为示例数据构建，未配置真实数据来源')
    expect(document.querySelector('[data-readonly="true"]')).not.toBeNull()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(createEntry()).not.toBeInTheDocument()
    expect(screen.queryByText('深圳市联创电子示例厂')).not.toBeInTheDocument()
  })

  it('新建地址在只读下不出表单', async () => {
    open('/app/resources/new?mode=real')
    expect(await screen.findByRole('note')).toHaveTextContent('未配置真实数据来源')
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
  })
})

describe('侧栏与来源健康入口', () => {
  it('资源中心不再是未开放，来源健康指向工作概览已有的区块', async () => {
    open('/app/resources')
    await supplierLinks()
    expect(screen.getByRole('link', { name: '资源中心' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^项目管理/ })).not.toHaveTextContent('未开放')
    expect(screen.getByRole('link', { name: '来源健康见工作概览' }).getAttribute('href')).toBe('/app#ov-sources')
  })
})

describe('接缝纯函数', () => {
  it('地址条件：无法识别或越界的值回到缺省', () => {
    expect(readSupplierQuery(new URLSearchParams('page=0&page_size=7'))).toEqual({ q: undefined, page: 1, page_size: 20 })
    expect(readSupplierQuery(new URLSearchParams('q=%E5%8C%85%E8%A3%85&page=3&page_size=50'))).toEqual({ q: '包装', page: 3, page_size: 50 })
    expect(patchSearch(new URLSearchParams('q=a&page=2&selected=s1'), { page: undefined, selected: undefined, mode: 'real' }).toString()).toBe('q=a&mode=real')
  })

  it('联系记录：未来时间被拦下，缺项逐条列出；载荷按北京时间换算', () => {
    const now = Date.parse('2026-12-07T12:00:00+08:00')
    const draft = { at: '2026-12-07T11:00', method: 'email', result: '已回复', evidence_ref: '', note: '', opportunity_id: '' }
    expect(validateContactDraft(draft, now)).toEqual([])
    expect(validateContactDraft({ ...draft, at: '2026-12-07T18:00' }, now)).toEqual(['联系时间不能晚于现在'])
    expect(validateContactDraft({ ...draft, at: '', method: '', result: ' ' }, now)).toEqual(['请填写联系时间', '请选择联系方式', '请填写联系结果'])
    expect(
      contactBody({ ...draft, result: ' 已回复 ', opportunity_id: '' }, { expected_version: 3, idempotency_key: 'k-1', operator: '运营甲' }),
    ).toEqual({ expected_version: 3, idempotency_key: 'k-1', operator: '运营甲', at: '2026-12-07T03:00:00.000Z', method: 'email', result: '已回复', opportunity_id: null })
  })

  it('报价对照：未知返回 null，时间按北京时间显示，数量是区间时列出低值与高值', () => {
    const base: AdminSupplierQuote = {
      link_id: 'slk-1', opportunity_id: 'o1', opportunity_title: '商机一', path_type: 'procurement', task_id: 1, event_id: 'e1',
      recorded_supplier: '供应商甲', spec: '规格甲', quantity: null, quantity_low: null, quantity_high: null, moq: null, currency: null,
      unit_price: null, delivery_terms: null, valid_until: null, evidence_ref: '', quoted_at: '2026-12-01T02:00:00Z', note: null,
      linked_at: '2026-12-01T03:00:00Z', linked_by: '运营甲',
    }
    expect(quoteText(base, 'moq')).toBeNull()
    expect(quoteText(base, 'quantity')).toBeNull()
    expect(quoteText({ ...base, quantity_low: 100, quantity_high: 300 }, 'quantity')).toBe('100 – 300（区间）')
    expect(quoteText({ ...base, unit_price: 86.5 }, 'unit_price')).toBe('86.5')
    expect(quoteText({ ...base, valid_until: '2026-12-31T16:00:00Z' }, 'valid_until')).toBe('2027-01-01 00:00 北京时间')
  })
})
