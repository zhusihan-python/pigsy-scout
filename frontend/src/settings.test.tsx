import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import {
  ApiError,
  EMPTY_SOURCE_DRAFT,
  SETTINGS_CHECKS,
  buildSourceCreateBody,
  buildSourceEditBody,
  computeSourceImpact,
  decode,
  detectUnsafeInput,
  diffSourceDetails,
  isMaskedPlaceholder,
  patchSettingsParams,
  readSettingsUrl,
  scoutFromSettingsPath,
  settingsPath,
  sourceDraftFromDetail,
  sourceEditPath,
  sourceNewPath,
  validateSourceDraft,
  type AdminApi,
  type AdminSettingsData,
  type AdminSourceDetail,
  type Capability,
  type SettingsApi,
  type SettingsSourceQuery,
} from './api'
import { unconfiguredApi } from './api/unconfigured'
import {
  SETTINGS_ADMIN_META,
  SYNTH_CONNECTORS,
  filterSynthSources,
  settingsCapability,
  synthCreatorDiscoverySource,
  synthManySources,
  synthScheduleView,
  synthScoutDetail,
  synthSourceDetails,
  synthWriteResult,
  wireSettingsSummary,
} from './test/settings-fixtures'

// M9 系统设置专项测试（对齐 M9-A OpenAPI 契约）：
// 纯函数、运行时契约校验、安全与全字段脱敏保护、四区块展示与独立重试、数据源筛选/详情/创建/编辑/影响范围/错误保留/409刷新、
// 调度复用 M4 与深链返回 Scout、演示/未配置/只读(含 admin_not_configured)/可写隔离、加载/空态/404/键盘/窄屏卡片。

type MutableApi = { manage?: AdminApi; settings?: SettingsApi }
const real = unconfiguredApi as unknown as MutableApi

function Location() {
  const { pathname, search } = useLocation()
  return <span data-testid="location">{pathname}{search}</span>
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  delete real.manage
  delete real.settings
})

function stubSettings(opts: {
  capability?: Capability | Error | Promise<Capability>
  summary?: Partial<AdminSettingsData> | Error | Promise<ReturnType<typeof wireSettingsSummary>>
  sources?: AdminSourceDetail[] | Error | Promise<ReturnType<typeof filterSynthSources>>
  detailMap?: Record<string, AdminSourceDetail | Error>
  onList?: (query: SettingsSourceQuery) => void
  onCreate?: SettingsApi['createSource']
  onEdit?: SettingsApi['editSource']
  onPauseSchedule?: AdminApi['pauseSchedule']
  onResumeSchedule?: AdminApi['resumeSchedule']
  onSaveSchedule?: AdminApi['saveSchedule']
} = {}) {
  const sourcesStore = Array.isArray(opts.sources) ? [...opts.sources] : synthSourceDetails()
  const capabilityFn = vi.fn(async () => {
    if (opts.capability instanceof Promise) return opts.capability
    if (opts.capability instanceof Error) throw opts.capability
    return opts.capability ?? settingsCapability()
  })
  const summaryFn = vi.fn(async () => {
    if (opts.summary instanceof Promise) return opts.summary
    if (opts.summary instanceof Error) throw opts.summary
    return wireSettingsSummary(opts.summary)
  })
  const listSourcesFn = vi.fn(async (query: SettingsSourceQuery) => {
    opts.onList?.(query)
    if (opts.sources instanceof Promise) return opts.sources
    if (opts.sources instanceof Error) throw opts.sources
    return filterSynthSources(sourcesStore, query)
  })
  const sourceDetailFn = vi.fn(async (sourceId: string) => {
    const custom = opts.detailMap?.[sourceId]
    if (custom instanceof Error) throw custom
    if (custom) return { data: custom, meta: SETTINGS_ADMIN_META }
    const found = sourcesStore.find((s) => s.source_id === sourceId)
    if (!found) throw new ApiError('not_found', '数据源不存在', 404, 'req-404')
    return { data: found, meta: SETTINGS_ADMIN_META }
  })
  const createSourceFn = vi.fn<SettingsApi['createSource']>(async (body) => {
    if (opts.onCreate) return opts.onCreate(body)
    const base = synthSourceDetails()[0]!
    const created: AdminSourceDetail = {
      ...base,
      source_id: 'src-new-01',
      name: body.name,
      connector: body.connector,
      access_mode: body.access_mode,
      description: body.description ?? '',
      data_scope: body.data_scope ?? '',
      endpoint_or_path: body.endpoint_or_path ?? '',
      endpoint_masked: false,
      masked_fields: [],
      version: 1,
      affected_scout_count: 0,
      enabled_scout_count: 0,
      scheduled_scout_count: 0,
      affected_scouts: [],
    }
    sourcesStore.push(created)
    return { data: synthWriteResult(created, 'create', body.operator), meta: SETTINGS_ADMIN_META }
  })
  const editSourceFn = vi.fn<SettingsApi['editSource']>(async (sourceId, body) => {
    if (opts.onEdit) return opts.onEdit(sourceId, body)
    const idx = sourcesStore.findIndex((s) => s.source_id === sourceId)
    const prev = sourcesStore[idx] ?? sourcesStore[0]!
    const updated: AdminSourceDetail = {
      ...prev,
      name: body.name ?? prev.name,
      endpoint_or_path: body.endpoint_or_path ?? prev.endpoint_or_path,
      version: prev.version + 1,
    }
    if (idx >= 0) sourcesStore[idx] = updated
    return { data: synthWriteResult(updated, 'edit', body.operator), meta: SETTINGS_ADMIN_META }
  })
  const pauseScheduleFn = vi.fn<AdminApi['pauseSchedule']>(async (id, operator) => {
    if (opts.onPauseSchedule) return opts.onPauseSchedule(id, operator)
    return { data: synthScheduleView({ scout_id: id, enabled: false, state: 'paused', next_run_at: null }), meta: SETTINGS_ADMIN_META }
  })
  const resumeScheduleFn = vi.fn<AdminApi['resumeSchedule']>(async (id, operator) => {
    if (opts.onResumeSchedule) return opts.onResumeSchedule(id, operator)
    return { data: synthScheduleView({ scout_id: id, enabled: true, state: 'idle' }), meta: SETTINGS_ADMIN_META }
  })
  const saveScheduleFn = vi.fn<AdminApi['saveSchedule']>(async (id, draft) => {
    if (opts.onSaveSchedule) return opts.onSaveSchedule(id, draft)
    return {
      data: synthScheduleView({
        scout_id: id,
        frequency: draft.frequency,
        interval_minutes: draft.interval_minutes,
        daily_at: draft.daily_at,
        budget_requests: draft.budget_requests,
        page_size: draft.page_size,
      }),
      meta: SETTINGS_ADMIN_META,
    }
  })

  real.manage = {
    capability: capabilityFn,
    detail: vi.fn(async (id: string) => ({ data: synthScoutDetail(id), meta: SETTINGS_ADMIN_META })),
    runs: vi.fn(async () => ({ data: { items: [] }, meta: SETTINGS_ADMIN_META })),
    scheduleRuns: vi.fn(async () => ({ data: { items: [] }, meta: SETTINGS_ADMIN_META })),
    pauseSchedule: pauseScheduleFn,
    resumeSchedule: resumeScheduleFn,
    saveSchedule: saveScheduleFn,
  } as unknown as AdminApi

  real.settings = {
    summary: summaryFn,
    listSources: listSourcesFn,
    sourceDetail: sourceDetailFn,
    createSource: createSourceFn,
    editSource: editSourceFn,
  }

  return {
    capabilityFn,
    summaryFn,
    listSourcesFn,
    sourceDetailFn,
    createSourceFn,
    editSourceFn,
    pauseScheduleFn,
    resumeScheduleFn,
    saveScheduleFn,
    sourcesStore,
  }
}

function open(url: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 0 } } })
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={[url]}>
        <Location />
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  const at = () => decodeURIComponent(screen.getByTestId('location').textContent ?? '')
  return { ...utils, at, client }
}

describe('M9 接缝纯函数 · 契约校验、URL 读写、安全校验、脱敏占位保护与影响范围', () => {
  it('SETTINGS_CHECKS 通过全部合法契约夹具，并拒绝缺字段或非法枚举', () => {
    expect(() => decode(wireSettingsSummary().data, SETTINGS_CHECKS.summary, 'summary')).not.toThrow()
    expect(() => decode(filterSynthSources(synthSourceDetails(), {}).data, SETTINGS_CHECKS.sources, 'sources')).not.toThrow()
    expect(() => decode(synthSourceDetails()[0], SETTINGS_CHECKS.detail, 'detail')).not.toThrow()
    expect(() => decode(synthWriteResult(synthSourceDetails()[0]!, 'edit'), SETTINGS_CHECKS.write, 'write')).not.toThrow()

    const bad = { ...wireSettingsSummary().data } as Record<string, unknown>
    delete bad.platforms
    expect(() => decode(bad, SETTINGS_CHECKS.summary, 'summary')).toThrow(/contract_mismatch|响应不符合契约/)
  })

  it('URL 参数解析、分页兜底、修补与深链路径构造：拒绝非法策略与越界分页参数并保留筛选上下文', () => {
    const parsed = readSettingsUrl(
      new URLSearchParams(
        'source_q=youtube&connector=youtube_public_api&usage_policy=invalid&purpose=creator_scouting&recorded_only=true&source=src-1&section=schedules',
      ),
    )
    expect(parsed.filters).toEqual({
      q: 'youtube',
      connector: 'youtube_public_api',
      access_mode: undefined,
      usage_policy: undefined,
      purpose: 'creator_scouting',
      recorded_only: true,
      page: 1,
      page_size: 20,
    })
    expect(parsed.selectedSourceId).toBe('src-1')
    expect(parsed.section).toBe('schedules')

    // 合法分页参数与旧键兼容读取
    expect(readSettingsUrl(new URLSearchParams('source_page=3&source_page_size=50')).filters).toMatchObject({
      page: 3,
      page_size: 50,
    })
    expect(readSettingsUrl(new URLSearchParams('page=2&page_size=10')).filters).toMatchObject({
      page: 2,
      page_size: 10,
    })
    // 非正整数、含非数字字符与不支持的 page_size 自动回退默认值
    expect(readSettingsUrl(new URLSearchParams('source_page=0&source_page_size=7')).filters).toMatchObject({
      page: 1,
      page_size: 20,
    })
    expect(readSettingsUrl(new URLSearchParams('source_page=-3&source_page_size=999')).filters).toMatchObject({
      page: 1,
      page_size: 20,
    })
    expect(readSettingsUrl(new URLSearchParams('source_page=2abc')).filters).toMatchObject({
      page: 1,
      page_size: 20,
    })

    const patched = patchSettingsParams(new URLSearchParams('connector=find_tender&mode=real'), {
      usage_policy: 'allowed',
      connector: undefined,
    })
    expect(patched.toString()).toBe('mode=real&usage_policy=allowed')

    expect(settingsPath('real', 'connector=find_tender&source_page=2&mode=demo')).toBe(
      '/settings?connector=find_tender&source_page=2&mode=real',
    )
    expect(sourceNewPath('real', 'usage_policy=allowed&source_page=2&mode=real')).toBe(
      '/settings/sources/new?from=usage_policy%3Dallowed%26source_page%3D2&mode=real',
    )
    expect(sourceEditPath('src-fts-replay', 'real', 'connector=find_tender&source_page=2')).toBe(
      '/settings/sources/src-fts-replay/edit?from=connector%3Dfind_tender%26source_page%3D2&mode=real',
    )
    expect(scoutFromSettingsPath('scout-proc-1', 'real', 'usage_policy=allowed&source_page=2')).toBe(
      '/scouts/scout-proc-1?from=settings&return=usage_policy%3Dallowed%26source_page%3D2&mode=real',
    )
  })

  it('安全校验拦截明文密钥、含凭据 URL、任意本机路径、目录逃逸与新建脱敏占位', () => {
    expect(isMaskedPlaceholder('[路径]')).toBe(true)
    expect(isMaskedPlaceholder('[REDACTED]')).toBe(true)
    expect(isMaskedPlaceholder('***')).toBe(true)
    expect(isMaskedPlaceholder('fixtures/a.json')).toBe(false)

    expect(detectUnsafeInput('https://user:pass@example.com/api')).toContain('凭据')
    expect(detectUnsafeInput('https://example.com/v1?api_key=abc123456')).toContain('明文密钥')
    expect(detectUnsafeInput('AIzaSyD1234567890abcdefghijk')).toContain('明文密钥')
    expect(detectUnsafeInput('/Users/allen/secret.json')).toContain('绝对路径')
    expect(detectUnsafeInput('../outside/file.json')).toContain('绝对路径')
    expect(detectUnsafeInput('fixtures/fts-2026-11-30.json')).toBeNull()

    const badCreate = validateSourceDraft(
      {
        ...EMPTY_SOURCE_DRAFT,
        operator: 'ops-a',
        name: '测试源',
        connector: 'find_tender',
        access_mode: 'operator_file',
        usage_policy: 'allowed',
        rate_limit_per_hour: 0,
        endpoint_or_path: '[路径]',
        auth_record_ref: '/etc/hosts',
      },
      { mode: 'create', connectors: SYNTH_CONNECTORS },
    )
    expect(badCreate.some((m) => m.includes('不支持接入方式'))).toBe(true)
    expect(badCreate.some((m) => m.includes('1–10000'))).toBe(true)
    expect(badCreate.some((m) => m.includes('必须填写授权对象'))).toBe(true)
    expect(badCreate.some((m) => m.includes('至少选择一个允许用途'))).toBe(true)
    expect(badCreate.some((m) => m.includes('脱敏占位不可作为新配置保存'))).toBe(true)
    expect(badCreate.some((m) => m.includes('授权记录引用不接受本机绝对路径'))).toBe(true)
  })

  it('编辑锁定来源平台与文件地址、保护脱敏占位、clear_auth_record_ref、基线差异与影响范围计算', () => {
    const maskedSource = synthSourceDetails()[0]!
    const draft = sourceDraftFromDetail(maskedSource, 'ops-alice')
    expect(validateSourceDraft(draft, { mode: 'edit', initial: maskedSource, connectors: SYNTH_CONNECTORS })).toEqual([])

    // 未改动脱敏占位时省略 endpoint_or_path，绝不覆盖服务端原配置
    const unchangedBody = buildSourceEditBody(draft, maskedSource, 'idem-1')
    expect(unchangedBody.endpoint_or_path).toBeUndefined()
    expect(unchangedBody.config).toBeUndefined()
    expect(unchangedBody.expected_version).toBe(3)
    expect(unchangedBody.idempotency_key).toBe('idem-1')

    // 显式清空原有 auth_record_ref 时发送 clear_auth_record_ref=true
    const clearedRefBody = buildSourceEditBody({ ...draft, auth_record_ref: '' }, maskedSource, 'idem-2')
    expect(clearedRefBody.clear_auth_record_ref).toBe(true)
    expect(clearedRefBody.auth_record_ref).toBeUndefined()

    // 编辑模式锁定文件地址与来源平台：即使草稿被篡改，validateSourceDraft 拒绝且 buildSourceEditBody 绝不发送 endpoint_or_path / config
    const creatorSource = synthCreatorDiscoverySource()
    const creatorDraft = sourceDraftFromDetail(creatorSource, 'ops-alice')
    const tamperedProblems = validateSourceDraft(
      { ...creatorDraft, endpoint_or_path: 'fixtures/other.json', config_platform: 'instagram' },
      { mode: 'edit', initial: creatorSource, connectors: SYNTH_CONNECTORS },
    )
    expect(tamperedProblems.some((m) => m.includes('锁定文件/端点地址') && m.includes('新建数据源'))).toBe(true)
    expect(tamperedProblems.some((m) => m.includes('锁定来源平台') && m.includes('新建数据源'))).toBe(true)

    const tamperedBody = buildSourceEditBody(
      { ...creatorDraft, endpoint_or_path: 'fixtures/other.json', config_platform: 'instagram' },
      creatorSource,
      'idem-3',
    )
    expect(tamperedBody.endpoint_or_path).toBeUndefined()
    expect(tamperedBody.config).toBeUndefined()

    // 基线差异计算准确识别变更项
    const diffs = diffSourceDetails(maskedSource, {
      ...maskedSource,
      version: 4,
      name: '新名称',
      rate_limit: { ...maskedSource.rate_limit, limit_per_hour: 90 },
      authorization: { ...maskedSource.authorization, usage_policy: 'forbidden' },
    })
    expect(diffs.map((d) => d.label)).toEqual(['数据源名称', '每小时频率上限', '授权策略'])

    // 收紧策略为 forbidden 时影响范围明确标出受影响 Scout、阻断预警与无副作用声明
    const impact = computeSourceImpact({ ...draft, usage_policy: 'forbidden' }, maskedSource)
    expect(impact.severity).toBe('warning')
    expect(impact.affectedScouts).toHaveLength(1)
    expect(impact.highlights.some((h) => h.includes('禁止用途') && h.includes('拦截'))).toBe(true)
    expect(impact.highlights.some((h) => h.includes('脱敏占位'))).toBe(true)
    expect(impact.noSideEffectNote).toContain('不会触发采集探测')

    // 固定端点连接器（YouTube）编辑时同样省略 endpoint_or_path 与 config
    const ytDetail = synthSourceDetails()[1]!
    const ytEdit = buildSourceEditBody(sourceDraftFromDetail(ytDetail, 'ops-alice'), ytDetail, 'idem-yt')
    expect(ytEdit.endpoint_or_path).toBeUndefined()
    expect(ytEdit.config).toBeUndefined()

    // 新建模式仍允许指定来源平台与安全相对文件地址
    const createPayload = buildSourceCreateBody(
      {
        ...EMPTY_SOURCE_DRAFT,
        name: '新来源',
        connector: 'creator_discovery',
        access_mode: 'creator_export_file',
        usage_policy: 'missing_auth',
        rate_limit_per_hour: 45,
        endpoint_or_path: 'fixtures/creator/tiktok.json',
        config_platform: 'tiktok',
        operator: 'ops-alice',
      },
      'idem-create',
      SYNTH_CONNECTORS,
    )
    expect(createPayload.rate_limit_per_hour).toBe(45)
    expect(createPayload.endpoint_or_path).toBe('fixtures/creator/tiktok.json')
    expect(createPayload.config).toEqual({ platform: 'tiktok' })
    expect(createPayload.idempotency_key).toBe('idem-create')
  })
})

describe('M9 系统设置主页 · 四区块展示、模式隔离、加载态与独立失败重试', () => {
  it('可写模式完整呈现四区块（数据源、平台授权、探测调度、系统健康）、窄屏卡片、键盘锚点与零明文密钥输入', async () => {
    stubSettings()
    const { container } = open('/app/settings?mode=real')

    expect(await screen.findByRole('heading', { level: 1, name: /系统设置/ })).toBeInTheDocument()
    expect((await screen.findAllByText('Find a Tender 录制回放（路径 A）')).length).toBeGreaterThanOrEqual(2)
    expect(screen.getByRole('heading', { level: 2, name: '数据源配置' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: '平台授权与合规边界' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: '探测调度汇总' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: '系统健康与运行边界' })).toBeInTheDocument()

    expect(screen.getAllByText('TikTok One（候选平台）').length).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByText(/待授权（未验证）/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/未知（缺验证证据）/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/缺少企业认证与合作伙伴审批/).length).toBeGreaterThan(0)
    expect(container.querySelectorAll('input[type="password"]')).toHaveLength(0)

    const narrowSources = container.querySelector('[data-narrow="sources-cards"]') as HTMLElement
    const narrowAuth = container.querySelector('[data-narrow="authorizations-cards"]') as HTMLElement
    expect(within(narrowSources).getByText('Find a Tender 录制回放（路径 A）')).toBeInTheDocument()
    expect(within(narrowAuth).getByText('TikTok One（候选平台）')).toBeInTheDocument()

    const jumpNav = screen.getByRole('navigation', { name: '系统设置分区导航' })
    const links = within(jumpNav).getAllByRole('link')
    expect(links.map((l) => l.getAttribute('href'))).toEqual([
      '#section-sources',
      '#section-authorizations',
      '#section-schedules',
      '#section-health',
    ])
    links[0]!.focus()
    expect(links[0]).toHaveFocus()

    const healthSection = screen.getByRole('region', { name: '系统健康与运行边界' })
    expect(within(healthSection).getByText(/示例数据构建，未连接本机 API/)).toBeInTheDocument()
    expect(within(healthSection).getByText(/未发外联探测/)).toBeInTheDocument()
    expect(within(healthSection).getByText(/自动调度运行中/)).toBeInTheDocument()
  })

  it('加载态显示 aria-busy，请求完成后切换为真实数据', async () => {
    let resolveCap!: (value: Capability) => void
    const capPromise = new Promise<Capability>((resolve) => {
      resolveCap = resolve
    })
    stubSettings({ capability: capPromise })
    open('/app/settings?mode=real')

    expect(await screen.findByText('正在确认系统设置管理能力与权限边界…')).toHaveAttribute('aria-busy', 'true')
    resolveCap(settingsCapability())
    expect((await screen.findAllByText('Find a Tender 录制回放（路径 A）')).length).toBeGreaterThanOrEqual(1)
  })

  it('数据源筛选写入 URL 并支持清除；打开详情抽屉、404 深链与键盘 Escape 关闭', async () => {
    const user = userEvent.setup()
    const queries: SettingsSourceQuery[] = []
    stubSettings({ onList: (q) => queries.push(q) })
    const { at } = open('/app/settings?mode=real')

    await screen.findAllByText('Find a Tender 录制回放（路径 A）')
    await user.selectOptions(screen.getByLabelText('授权策略'), 'forbidden')
    await waitFor(() => expect(at()).toContain('usage_policy=forbidden'))
    expect((await screen.findAllByText('禁止外联示例源')).length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('Find a Tender 录制回放（路径 A）')).not.toBeInTheDocument()

    const detailBtn = screen.getAllByRole('button', { name: '详情' })[0]!
    await user.click(detailBtn)
    await waitFor(() => expect(at()).toContain('source=src-forbidden-outreach'))
    expect(await screen.findByText('授权与验证三态核查')).toBeInTheDocument()
    expect(screen.getByText(/POLICY-DENY-09/)).toBeInTheDocument()

    await user.keyboard('{Escape}')
    await waitFor(() => expect(at()).not.toContain('source=src-forbidden-outreach'))

    await user.click(screen.getByRole('button', { name: /清除筛选/ }))
    await waitFor(() => expect(at()).not.toContain('usage_policy='))
    expect((await screen.findAllByText('Find a Tender 录制回放（路径 A）')).length).toBeGreaterThanOrEqual(2)
    expect(queries.length).toBeGreaterThanOrEqual(2)

    cleanup()
    stubSettings()
    open('/app/settings?mode=real&source=src-missing-999')
    expect(await screen.findByText('未找到该数据源')).toBeInTheDocument()
  })

  it('演示模式严格隔离：不发管理请求，切回演示时清理真实专用设置与分页参数', async () => {
    const user = userEvent.setup()
    const spies = stubSettings()
    const { at } = open('/app/settings?mode=real&connector=find_tender&usage_policy=allowed&source_page=2&source_page_size=10')
    await screen.findByRole('navigation', { name: '数据源分页' })

    const callsBefore = spies.summaryFn.mock.calls.length + spies.listSourcesFn.mock.calls.length
    await user.click(screen.getByRole('button', { name: '演示数据' }))
    await waitFor(() => expect(at()).toBe('/settings'))
    expect(screen.getByText('演示模式不读取或修改系统设置')).toBeInTheDocument()
    expect(spies.summaryFn.mock.calls.length + spies.listSourcesFn.mock.calls.length).toBe(callsBefore)
  })

  it('未配置模式（mock 构建真实模式无 settings 客户端）：报未配置、不以样例替代且不打开写表单', async () => {
    open('/app/settings?mode=real')
    expect(await screen.findByText('真实数据来源未配置')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()

    cleanup()
    open('/app/settings/sources/new?mode=real')
    expect(await screen.findByRole('note')).toHaveTextContent('当前实例不可编辑数据源配置')
    expect(screen.queryByRole('button', { name: /确认并创建数据源/ })).not.toBeInTheDocument()
  })

  it('只读模式区分：已挂工作台但禁写时可读摘要且禁用写按钮；admin_not_configured 时不发设置请求', async () => {
    // 场景 A：工作台只读（management_disabled）—— 可读设置摘要与来源，写操作全部禁用
    stubSettings({
      capability: settingsCapability({
        write_enabled: false,
        csrf_token: null,
        reason_code: 'management_disabled',
        reason: '未设置 PIGSY_ENABLE_MANAGEMENT=1',
      }),
    })
    open('/app/settings?mode=real')

    const note = await screen.findByRole('note')
    expect(note).toHaveAttribute('data-readonly', 'true')
    expect(note).toHaveTextContent('management_disabled')
    expect((await screen.findAllByText('Find a Tender 录制回放（路径 A）')).length).toBeGreaterThanOrEqual(2)
    expect(screen.getByRole('button', { name: /新建数据源/ })).toBeDisabled()
    for (const btn of screen.getAllByRole('button', { name: /暂停计划|恢复计划/ })) {
      expect(btn).toBeDisabled()
    }

    // 场景 B：仅冻结只读实例（admin_not_configured）—— 不向 /admin/settings 或 /admin/sources 发 503 请求
    cleanup()
    const spiesB = stubSettings({
      capability: settingsCapability({
        write_enabled: false,
        csrf_token: null,
        replay_only: null,
        reason_code: 'admin_not_configured',
        reason: '未挂载管理工作台配置',
      }),
    })
    open('/app/settings?mode=real')
    expect(await screen.findByRole('note')).toHaveTextContent('admin_not_configured')
    expect(spiesB.summaryFn).not.toHaveBeenCalled()
    expect(spiesB.listSourcesFn).not.toHaveBeenCalled()

    // 深链直达编辑页不显示表单，且返回保留原筛选
    cleanup()
    stubSettings({
      capability: settingsCapability({
        write_enabled: false,
        csrf_token: null,
        reason_code: 'management_disabled',
        reason: '只读实例',
      }),
    })
    open('/app/settings/sources/src-fts-replay/edit?mode=real&from=connector%3Dfind_tender')
    expect(await screen.findByRole('note')).toHaveTextContent('management_disabled')
    expect(screen.getByRole('link', { name: '返回系统设置' })).toHaveAttribute('href', '/app/settings?connector=find_tender&mode=real')
  })

  it('数据源与摘要独立加载失败和重试：单块失败不影响另一块，点击重试恢复', async () => {
    const user = userEvent.setup()
    let failSources = true
    const spies = stubSettings()
    spies.listSourcesFn.mockImplementation(async (q) => {
      if (failSources) throw new ApiError('http_502', '来源查询临时异常', 502, 'req-src-502')
      return filterSynthSources(spies.sourcesStore, q)
    })

    open('/app/settings?mode=real')
    expect((await screen.findAllByText('TikTok One（候选平台）')).length).toBeGreaterThanOrEqual(2)
    const errTitle = await screen.findByText('数据源列表加载失败')
    const alert = errTitle.closest('[role="alert"]') as HTMLElement
    expect(within(alert).getByText(/req-src-502/)).toBeInTheDocument()

    failSources = false
    await user.click(within(alert).getByRole('button', { name: '重试' }))
    expect((await screen.findAllByText('Find a Tender 录制回放（路径 A）')).length).toBeGreaterThanOrEqual(2)
  })

  it('空态呈现：无来源且无调度时清晰提示空态', async () => {
    stubSettings({
      sources: [],
      summary: {
        platforms: [],
        schedules: {
          ...wireSettingsSummary().data.schedules,
          counts: {
            total_scouts: 0,
            enabled_scouts: 0,
            configured_schedules: 0,
            schedule_enabled: 0,
            schedule_paused: 0,
            currently_running: 0,
            with_recent_anomalies: 0,
          },
          items: [],
        },
      },
    })
    open('/app/settings?mode=real')
    expect(await screen.findByText('暂无已登记的数据源')).toBeInTheDocument()
    expect(screen.getByText('暂无平台授权记录')).toBeInTheDocument()
    expect(screen.getByText('暂无 Scout 调度记录')).toBeInTheDocument()
  })

  it('来源超过 20 条分页可达：翻页、每页条数、筛选/清除重置第 1 页、编辑取消与抽屉往返保页', async () => {
    const user = userEvent.setup()
    const many = synthManySources(25)
    const queries: SettingsSourceQuery[] = []
    stubSettings({ sources: many, onList: (q) => queries.push(q) })
    const { at } = open('/app/settings?mode=real')

    expect((await screen.findAllByText('分页数据源 01')).length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('分页数据源 21')).not.toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: '数据源分页' })
    expect(within(nav).getByText('第 1 / 2 页')).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: '上一页' })).toBeDisabled()
    expect(within(nav).getByRole('button', { name: '下一页' })).toBeEnabled()

    // 翻至第 2 页，第 21–25 条可达
    await user.click(within(nav).getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(at()).toContain('source_page=2'))
    expect((await screen.findAllByText('分页数据源 21')).length).toBeGreaterThanOrEqual(2)
    expect((await screen.findAllByText('分页数据源 25')).length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText('分页数据源 01')).not.toBeInTheDocument()
    expect(within(nav).getByText('第 2 / 2 页')).toBeInTheDocument()
    expect(within(nav).getByRole('button', { name: '下一页' })).toBeDisabled()
    expect(within(nav).getByRole('button', { name: '上一页' })).toBeEnabled()

    // 在第 2 页打开抽屉并关闭，保持第 2 页
    await user.click(screen.getAllByRole('button', { name: '详情' })[0]!)
    await waitFor(() => expect(at()).toContain('source=src-page-21'))
    expect(at()).toContain('source_page=2')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(at()).not.toContain('source=src-page-21'))
    expect(at()).toContain('source_page=2')

    // 在第 2 页进入编辑并取消返回，保持第 2 页
    await user.click(screen.getAllByRole('link', { name: /编辑/ })[0]!)
    await waitFor(() => expect(at()).toContain('/settings/sources/src-page-21/edit'))
    await screen.findByText(/当前编辑基线：版本 v1/)
    await user.click(screen.getByRole('link', { name: '取消并返回' }))
    await waitFor(() => expect(at()).toBe('/settings?source_page=2&mode=real'))
    expect((await screen.findAllByText('分页数据源 21')).length).toBeGreaterThanOrEqual(2)

    // 在第 2 页变更筛选条件时重置回第 1 页
    await user.selectOptions(screen.getByLabelText('连接器'), 'operator')
    await waitFor(() => expect(at()).toContain('connector=operator'))
    expect(at()).not.toContain('source_page=')
    expect(within(screen.getByRole('navigation', { name: '数据源分页' })).getByText('第 1 / 1 页')).toBeInTheDocument()
    expect(queries.at(-1)).toMatchObject({ connector: 'operator', page: 1, page_size: 20 })

    // 清除筛选后切换每页 10 条并翻页，再切换回每页 20 条重置第 1 页
    await user.click(screen.getByRole('button', { name: /清除筛选/ }))
    await waitFor(() => expect(at()).not.toContain('connector='))
    await user.selectOptions(screen.getByLabelText('每页条数'), '10')
    await waitFor(() => expect(at()).toContain('source_page_size=10'))
    expect(within(screen.getByRole('navigation', { name: '数据源分页' })).getByText('第 1 / 3 页')).toBeInTheDocument()
    await user.click(within(screen.getByRole('navigation', { name: '数据源分页' })).getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(at()).toContain('source_page=2'))
    expect((await screen.findAllByText('分页数据源 11')).length).toBeGreaterThanOrEqual(2)
    await user.selectOptions(screen.getByLabelText('每页条数'), '20')
    await waitFor(() => expect(at()).toContain('source_page_size=20'))
    expect(at()).not.toContain('source_page=')
  })

  it('失效页与越界页处理：非法参数兜底第 1 页；越界页与编辑后末页清空均显式提示并一键恢复', async () => {
    const user = userEvent.setup()
    const many = synthManySources(25)

    // 1. 非法分页参数深链自动回落至第 1 页 / 每页 20 条
    stubSettings({ sources: many })
    open('/app/settings?mode=real&source_page=0&source_page_size=7')
    expect((await screen.findAllByText('分页数据源 01')).length).toBeGreaterThanOrEqual(2)
    expect(within(screen.getByRole('navigation', { name: '数据源分页' })).getByText('第 1 / 2 页')).toBeInTheDocument()

    // 2. 越界页码深链（25 条共 2 页，访问第 5 页）：不误报「暂无已登记的数据源」，给出显式恢复按钮
    cleanup()
    stubSettings({ sources: many })
    const { at } = open('/app/settings?mode=real&source_page=5')
    expect(await screen.findByText('第 5 页没有数据源（共 2 页）')).toBeInTheDocument()
    expect(screen.queryByText('暂无已登记的数据源')).not.toBeInTheDocument()
    expect(within(screen.getByRole('navigation', { name: '数据源分页' })).getByText('第 5 / 2 页')).toBeInTheDocument()
    expect(within(screen.getByRole('navigation', { name: '数据源分页' })).getByRole('button', { name: '下一页' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: '回到末页（第 2 页）' }))
    await waitFor(() => expect(at()).toContain('source_page=2'))
    expect((await screen.findAllByText('分页数据源 21')).length).toBeGreaterThanOrEqual(2)

    // 3. 在筛选后的第 2 页将唯一一条改为不匹配策略并保存返回，末页失效时显式提示并可一键回到第 1 页
    cleanup()
    const allowed21: AdminSourceDetail[] = synthManySources(21).map((s) => ({
      ...s,
      authorization: {
        ...s.authorization,
        usage_policy: 'allowed',
        usage_policy_label: '已授权 · 允许采集',
      },
    }))
    const spies3 = stubSettings({
      sources: allowed21,
      onEdit: async (sourceId, body) => {
        const idx = spies3.sourcesStore.findIndex((s) => s.source_id === sourceId)
        const prev = spies3.sourcesStore[idx]!
        const nextPolicy = body.usage_policy ?? prev.authorization.usage_policy
        const updated: AdminSourceDetail = {
          ...prev,
          name: body.name ?? prev.name,
          version: prev.version + 1,
          authorization: {
            ...prev.authorization,
            usage_policy: nextPolicy,
            usage_policy_label: nextPolicy === 'forbidden' ? '禁止用途 · 阻断采集' : prev.authorization.usage_policy_label,
          },
        }
        spies3.sourcesStore[idx] = updated
        return { data: synthWriteResult(updated, 'edit', body.operator), meta: SETTINGS_ADMIN_META }
      },
    })
    const view3 = open('/app/settings?mode=real&usage_policy=allowed&source_page=2')
    expect((await screen.findAllByText('分页数据源 21')).length).toBeGreaterThanOrEqual(2)
    await user.click(screen.getAllByRole('link', { name: /编辑/ })[0]!)
    await waitFor(() => expect(view3.at()).toContain('/settings/sources/src-page-21/edit'))
    await user.type(await screen.findByLabelText(/操作人/), 'ops-page')
    await user.selectOptions(screen.getByLabelText(/授权策略/), 'forbidden')
    await user.click(screen.getByRole('button', { name: '确认影响并保存修改' }))

    await waitFor(() => expect(view3.at()).toContain('/settings?'))
    expect(view3.at()).toContain('source_page=2')
    expect(view3.at()).toContain('saved=src-page-21')
    // 关闭自动打开的详情抽屉后核对失效页提示与一键回第 1 页
    await user.keyboard('{Escape}')
    expect(await screen.findByText('第 2 页没有数据源（共 1 页）')).toBeInTheDocument()
    expect(screen.queryByText('没有符合筛选条件的数据源')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '回到第 1 页' }))
    await waitFor(() => expect(view3.at()).not.toContain('source_page='))
    expect((await screen.findAllByText('分页数据源 01')).length).toBeGreaterThanOrEqual(2)
  })
})

describe('M9 数据源创建与编辑 · 身份锁定、基线防漂移、禁旧草稿覆盖与 409 显式确认重载', () => {
  it('新建来源：不安全输入本地拦截并保留输入；网络失败重试复用体字段 idempotency_key；成功后深链返回原筛选条件', async () => {
    const user = userEvent.setup()
    const seenKeys: string[] = []
    let failFirst = true
    stubSettings({
      onCreate: async (body) => {
        seenKeys.push(body.idempotency_key)
        if (failFirst) {
          failFirst = false
          throw new ApiError('network', '无法连接服务，请确认本机 API 已启动', 0)
        }
        const created: AdminSourceDetail = {
          ...synthSourceDetails()[0]!,
          source_id: 'src-created-99',
          name: body.name,
          endpoint_or_path: body.endpoint_or_path ?? '',
          endpoint_masked: false,
          masked_fields: [],
          version: 1,
        }
        return { data: synthWriteResult(created, 'create', body.operator), meta: SETTINGS_ADMIN_META }
      },
    })

    const { at } = open('/app/settings/sources/new?mode=real&from=connector%3Dfind_tender')
    const operatorInput = await screen.findByLabelText(/操作人/)

    await user.type(operatorInput, 'ops-alice')
    await user.type(screen.getByLabelText(/数据源名称/), '新建英国采购回放')
    await user.type(screen.getByLabelText(/安全端点或允许目录内相对路径引用/), '/Users/allen/private.json')

    await user.click(screen.getByRole('button', { name: '确认并创建数据源' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('绝对路径')
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('新建英国采购回放')

    const endpointInput = screen.getByLabelText(/安全端点或允许目录内相对路径引用/)
    await user.clear(endpointInput)
    await user.type(endpointInput, 'fixtures/fts-2026-11-30.json')

    const impactBox = screen.getByRole('region', { name: '保存前影响范围' })
    expect(within(impactBox).getByText(/不会触发采集探测/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '确认并创建数据源' }))
    expect(await screen.findByText('数据源创建失败')).toBeInTheDocument()
    expect(screen.getByText(/复用同一幂等键/)).toBeInTheDocument()
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('新建英国采购回放')

    await user.click(screen.getByRole('button', { name: '确认并创建数据源' }))
    await waitFor(() => expect(at()).toContain('/settings?'))
    expect(at()).toContain('connector=find_tender')
    expect(at()).toContain('created=src-created-99')
    expect(at()).toContain('mode=real')
    expect(seenKeys).toHaveLength(2)
    expect(seenKeys[0]).toBe(seenKeys[1])
  })

  it('编辑锁定来源平台与文件地址（更换身份须新建）；新建模式仍可选择来源平台与文件地址', async () => {
    const user = userEvent.setup()
    const creatorSource = synthCreatorDiscoverySource()
    stubSettings({ sources: [creatorSource] })

    const { container } = open('/app/settings/sources/src-creator-export/edit?mode=real&from=connector%3Dcreator_discovery%26source_page%3D2')
    expect(await screen.findByText(/当前编辑基线：版本 v2/)).toBeInTheDocument()

    // 连接器、接入方式、来源平台、文件地址全部锁定为只读展示，无对应可编辑控件
    expect(container.querySelector('[data-locked-field="connector"]')).toHaveTextContent('博主发现合规导出（路径 B）')
    expect(container.querySelector('[data-locked-field="access_mode"]')).toHaveTextContent('合规导出文件')
    expect(container.querySelector('[data-locked-field="platform"]')).toHaveTextContent('tiktok')
    expect(container.querySelector('[data-locked-field="endpoint_or_path"]')).toHaveTextContent(
      'fixtures/creator/tiktok-export.json',
    )
    expect(container.querySelector('#source-platform-ref')).toBeNull()
    expect(container.querySelector('#source-endpoint')).toBeNull()

    // 明确提示更换来源身份需新建，且新建链接保留来源页筛选与页码
    const newLink = screen.getByRole('link', { name: '新建数据源' })
    expect(newLink).toHaveAttribute(
      'href',
      '/app/settings/sources/new?from=connector%3Dcreator_discovery%26source_page%3D2&mode=real',
    )

    // 跳转至新建模式后，来源平台与文件地址可正常配置
    await user.click(newLink)
    await user.selectOptions(await screen.findByLabelText(/连接器/), 'creator_discovery')
    expect(screen.getByLabelText(/来源平台/)).toBeEnabled()
    expect(screen.getByLabelText(/安全端点或允许目录内相对路径引用/)).toBeEnabled()
  })

  it('编辑基线不随后台刷新漂移：禁止旧草稿套用新版覆盖，须显式确认丢弃重载后方可基于新版保存', async () => {
    const user = userEvent.setup()
    let currentDetail: AdminSourceDetail = synthSourceDetails()[0]!
    const editCalls: Array<{ expected_version: number; name?: string | null; rate_limit_per_hour?: number | null }> = []

    const spies = stubSettings({
      onEdit: async (_id, body) => {
        editCalls.push({
          expected_version: body.expected_version,
          name: body.name,
          rate_limit_per_hour: body.rate_limit_per_hour,
        })
        currentDetail = {
          ...currentDetail,
          name: body.name ?? currentDetail.name,
          rate_limit: {
            ...currentDetail.rate_limit,
            limit_per_hour: body.rate_limit_per_hour ?? currentDetail.rate_limit.limit_per_hour,
          },
          version: body.expected_version + 1,
        }
        return { data: synthWriteResult(currentDetail, 'edit', body.operator), meta: SETTINGS_ADMIN_META }
      },
    })
    spies.sourceDetailFn.mockImplementation(async () => ({ data: currentDetail, meta: SETTINGS_ADMIN_META }))

    const { client, at } = open('/app/settings/sources/src-fts-replay/edit?mode=real&from=source_page%3D2')
    expect(await screen.findByText(/当前编辑基线：版本 v3/)).toBeInTheDocument()

    await user.type(screen.getByLabelText(/操作人/), 'ops-drift')
    const nameInput = screen.getByLabelText(/数据源名称/)
    await user.clear(nameInput)
    await user.type(nameInput, '基于v3的本地草稿')

    // 模拟其他操作更新至 v4 并触发后台刷新
    currentDetail = {
      ...currentDetail,
      version: 4,
      name: '服务端v4名称',
      rate_limit: { ...currentDetail.rate_limit, limit_per_hour: 90 },
      authorization: { ...currentDetail.authorization, auth_note: '服务端v4新备注' },
    }
    await client.refetchQueries({ queryKey: ['settings-source-detail'] })

    // 基线保持在 v3 不漂移；旧草稿保留供对照；保存与未勾选重载均被禁止
    expect(await screen.findByText(/数据源已在后台更新：编辑基线仍锁定为版本 v3，服务端最新为版本 v4/)).toBeInTheDocument()
    expect(screen.getByText(/60 次\/小时 → 90 次\/小时/)).toBeInTheDocument()
    expect(screen.getByText(/服务端v4新备注/)).toBeInTheDocument()
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('基于v3的本地草稿')
    expect(screen.getByRole('button', { name: '确认影响并保存修改' })).toBeDisabled()
    expect(screen.getByRole('button', { name: /确认丢弃草稿并重载最新配置/ })).toBeDisabled()
    expect(editCalls).toHaveLength(0)

    // 勾选对 v4 的确认后，若后台再次刷新推进到 v5，勾选状态自动重置并要求重新确认
    const confirmBox = screen.getByRole('checkbox', { name: /确认放弃未保存草稿并载入服务端最新配置/ })
    await user.click(confirmBox)
    expect(confirmBox).toBeChecked()
    currentDetail = {
      ...currentDetail,
      version: 5,
      name: '服务端v5名称',
      rate_limit: { ...currentDetail.rate_limit, limit_per_hour: 120 },
    }
    await client.refetchQueries({ queryKey: ['settings-source-detail'] })
    expect(await screen.findByText(/服务端最新为版本 v5/)).toBeInTheDocument()
    expect(confirmBox).not.toBeChecked()
    expect(screen.getByRole('button', { name: /确认丢弃草稿并重载最新配置/ })).toBeDisabled()

    // 重新勾选显式确认后丢弃旧草稿并重载 v5
    await user.click(confirmBox)
    const reloadBtn = screen.getByRole('button', { name: /确认丢弃草稿并重载最新配置/ })
    expect(reloadBtn).toBeEnabled()
    await user.click(reloadBtn)

    expect(await screen.findByText(/已放弃旧草稿并载入服务端最新配置（版本 v5）/)).toBeInTheDocument()
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('服务端v5名称')
    expect(screen.getByLabelText(/每小时频率上限/)).toHaveValue(120)
    expect(screen.getByRole('button', { name: '确认影响并保存修改' })).toBeEnabled()

    // 基于 v5 重新编辑并保存，携带 expected_version=5 且保留服务端 v5 限频 120
    await user.clear(screen.getByLabelText(/数据源名称/))
    await user.type(screen.getByLabelText(/数据源名称/), '基于v5的新修改')
    await user.click(screen.getByRole('button', { name: '确认影响并保存修改' }))
    await waitFor(() => expect(at()).toContain('/settings?'))
    expect(at()).toContain('source_page=2')
    expect(at()).toContain('saved=src-fts-replay')
    expect(editCalls).toEqual([{ expected_version: 5, name: '基于v5的新修改', rate_limit_per_hour: 120 }])
  })

  it('409 版本冲突：禁止旧草稿套用新版覆盖，重载失败保留草稿，显式确认丢弃重载后换新幂等键基于新版保存', async () => {
    const user = userEvent.setup()
    let currentDetail: AdminSourceDetail = synthSourceDetails()[0]!
    const editCalls: Array<{
      expected_version: number
      endpoint_or_path?: string | null
      config?: unknown
      usage_policy?: string | null
      rate_limit_per_hour?: number | null
      idempotency_key: string
    }> = []
    let returnConflict = true
    let failDetailReads = false

    const spies = stubSettings({
      onEdit: async (_id, body) => {
        editCalls.push({
          expected_version: body.expected_version,
          endpoint_or_path: body.endpoint_or_path,
          config: body.config,
          usage_policy: body.usage_policy,
          rate_limit_per_hour: body.rate_limit_per_hour,
          idempotency_key: body.idempotency_key,
        })
        if (returnConflict) {
          returnConflict = false
          currentDetail = {
            ...currentDetail,
            version: 4,
            name: '他人更新后的采购源',
            rate_limit: { ...currentDetail.rate_limit, limit_per_hour: 90 },
          }
          throw new ApiError('version_conflict', '数据源版本已过期，请刷新', 409, 'req-409')
        }
        currentDetail = {
          ...currentDetail,
          name: body.name ?? currentDetail.name,
          authorization: {
            ...currentDetail.authorization,
            usage_policy: body.usage_policy ?? currentDetail.authorization.usage_policy,
          },
          version: body.expected_version + 1,
        }
        return { data: synthWriteResult(currentDetail, 'edit', body.operator), meta: SETTINGS_ADMIN_META }
      },
    })
    spies.sourceDetailFn.mockImplementation(async () => {
      if (failDetailReads) {
        throw new ApiError('http_502', '拉取最新详情失败', 502, 'req-reload-502')
      }
      return { data: currentDetail, meta: SETTINGS_ADMIN_META }
    })

    const { at } = open('/app/settings/sources/src-fts-replay/edit?mode=real&from=usage_policy%3Dallowed%26source_page%3D2')
    expect(await screen.findByText(/脱敏占位（保持不变将保留原配置）/)).toBeInTheDocument()

    const impactBox = screen.getByRole('region', { name: '保存前影响范围' })
    expect(within(impactBox).getByText(/路径 A · 采购小批量探针/)).toBeInTheDocument()

    await user.type(screen.getByLabelText(/操作人/), 'ops-bob')
    const nameInput = screen.getByLabelText(/数据源名称/)
    await user.clear(nameInput)
    await user.type(nameInput, '采购回放（旧草稿）')
    await user.selectOptions(screen.getByLabelText(/授权策略/), 'forbidden')
    expect(within(impactBox).getByText(/禁止用途/)).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '确认影响并保存修改' }))
    expect(await screen.findByText(/配置版本冲突（HTTP 409）/)).toBeInTheDocument()
    // 409 后自动拉取最新预览展示差异，但草稿保留且保存按钮被禁用（禁止旧草稿套用 v4）
    expect(await screen.findByText(/他人更新后的采购源/)).toBeInTheDocument()
    expect(screen.getByText(/60 次\/小时 → 90 次\/小时/)).toBeInTheDocument()
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('采购回放（旧草稿）')
    expect(screen.getByRole('button', { name: '确认影响并保存修改' })).toBeDisabled()
    expect(screen.getByRole('button', { name: /确认丢弃草稿并重载最新配置/ })).toBeDisabled()
    expect(editCalls[0]?.expected_version).toBe(3)
    expect(editCalls[0]?.endpoint_or_path).toBeUndefined()
    expect(editCalls[0]?.config).toBeUndefined()
    expect(editCalls[0]?.usage_policy).toBe('forbidden')

    // 若确认丢弃重载时读取服务端失败，绝不清空草稿，且继续禁止保存
    failDetailReads = true
    await user.click(screen.getByRole('checkbox', { name: /确认放弃未保存草稿并载入服务端最新配置/ }))
    await user.click(screen.getByRole('button', { name: /确认丢弃草稿并重载最新配置/ }))
    expect(await screen.findByText(/最新配置读取失败：当前草稿已完整保留/)).toBeInTheDocument()
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('采购回放（旧草稿）')
    expect(screen.getByRole('button', { name: '确认影响并保存修改' })).toBeDisabled()

    // 恢复读取后再次点击确认丢弃重载成功：旧草稿被丢弃，表单载入服务端 v4 基线
    failDetailReads = false
    await user.click(screen.getByRole('button', { name: /确认丢弃草稿并重载最新配置/ }))
    expect(await screen.findByText(/已放弃旧草稿并载入服务端最新配置（版本 v4）/)).toBeInTheDocument()
    expect(screen.getByLabelText(/数据源名称/)).toHaveValue('他人更新后的采购源')
    expect(screen.getByLabelText(/每小时频率上限/)).toHaveValue(90)
    expect(screen.getByLabelText(/授权策略/)).toHaveValue('allowed')

    // 基于最新 v4 重新修改并保存，不会覆盖他人的限频 90，且使用新幂等键
    await user.selectOptions(screen.getByLabelText(/授权策略/), 'forbidden')
    await user.click(screen.getByRole('button', { name: '确认影响并保存修改' }))
    await waitFor(() => expect(at()).toContain('/settings?'))
    expect(at()).toContain('usage_policy=allowed')
    expect(at()).toContain('source_page=2')
    expect(at()).toContain('saved=src-fts-replay')
    expect(editCalls[1]?.expected_version).toBe(4)
    expect(editCalls[1]?.endpoint_or_path).toBeUndefined()
    expect(editCalls[1]?.config).toBeUndefined()
    expect(editCalls[1]?.rate_limit_per_hour).toBe(90)
    expect(editCalls[1]?.idempotency_key).not.toBe(editCalls[0]?.idempotency_key)
  })
})

describe('M9 探测调度复用 M4 与深链返回 Scout', () => {
  it('复用 M4 暂停/编辑调度接口，点击 Scout 链接跳转详情并支持深链返回系统设置', async () => {
    const user = userEvent.setup()
    const spies = stubSettings()
    const { at } = open('/app/settings?mode=real&usage_policy=allowed&source_page=2')

    await screen.findByRole('heading', { level: 2, name: '探测调度汇总' })

    const pauseBtn = screen.getByRole('button', { name: /暂停计划/ })
    expect(pauseBtn).toBeDisabled()
    await user.type(screen.getByLabelText(/调度操作人/), 'ops-carol')
    expect(pauseBtn).toBeEnabled()
    await user.click(pauseBtn)
    await waitFor(() => expect(spies.pauseScheduleFn).toHaveBeenCalledWith('scout-proc-1', 'ops-carol'))
    expect(await screen.findByText(/已暂停该 Scout 的定时计划/)).toBeInTheDocument()

    const editScheduleBtns = screen.getAllByRole('button', { name: /编辑调度/ })
    await user.click(editScheduleBtns[0]!)
    const budgetInput = await screen.findByLabelText(/单次运行请求上限/)
    await user.clear(budgetInput)
    await user.type(budgetInput, '25')
    await user.click(screen.getByRole('button', { name: '保存定时配置' }))
    await waitFor(() => expect(spies.saveScheduleFn).toHaveBeenCalledTimes(1))
    expect(spies.saveScheduleFn.mock.calls[0]?.[0]).toBe('scout-proc-1')
    expect(spies.saveScheduleFn.mock.calls[0]?.[1].budget_requests).toBe(25)

    const openScoutLinks = screen.getAllByRole('link', { name: /打开 Scout/ })
    await user.click(openScoutLinks[0]!)
    await waitFor(() => expect(at()).toContain('/scouts/scout-proc-1?from=settings'))
    const backToSettings = await screen.findByRole('link', { name: '← 返回系统设置' })
    expect(backToSettings).toHaveAttribute('href', '/app/settings?usage_policy=allowed&source_page=2&schedule_scout=scout-proc-1&mode=real')
    await user.click(backToSettings)
    await waitFor(() => expect(at()).toBe('/settings?usage_policy=allowed&source_page=2&schedule_scout=scout-proc-1&mode=real'))
  })
})
