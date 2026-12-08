// M9 系统设置主页（/app/settings）：
// 按「数据源」「平台授权」「探测调度」「系统健康」四个区块组织，对接 M9-A /api/v1/admin/settings 与 /sources 真实契约。
// 严格区分演示、未配置、未接入、只读和可写；摘要与来源列表独立加载与重试；
// 读取与保存不触发探测、调度 tick、外联或历史数据重算。
import { useCallback, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import {
  ApiError,
  SETTINGS_SECURITY_BOUNDARY_NOTE,
  isSettingsUnavailableError,
  patchSettingsParams,
  readSettingsUrl,
} from '@/api'
import { DataNotice } from '@/components/data-notice'
import { ErrorCard, QueryState } from '@/components/data-state'
import { SettingsAuthorizationsSection } from '@/components/settings-authorizations'
import { SettingsHealthSection } from '@/components/settings-health'
import { SettingsSchedulesSection } from '@/components/settings-schedules'
import { SettingsSourceDrawer, SettingsSourcesSection } from '@/components/settings-sources'
import { Badge } from '@/components/ui/badge'
import { useDataMode } from '@/data-mode'
import {
  useSettingsAccess,
  useSettingsSourceDetail,
  useSettingsSources,
  useSettingsSummary,
} from '@/hooks'
import { useReportMeta } from '@/meta-context'

const JUMP_LINKS = [
  { href: '#section-sources', label: '数据源' },
  { href: '#section-authorizations', label: '平台授权' },
  { href: '#section-schedules', label: '探测调度' },
  { href: '#section-health', label: '系统健康' },
] as const

const PANEL = 'rounded-lg border border-border bg-white px-4 py-3.5'

function accessBadge(kind: ReturnType<typeof useSettingsAccess>['kind'], origin: 'replay' | 'workbench' | null) {
  switch (kind) {
    case 'demo':
      return { text: '演示模式 · 隔离', cls: 'border-dashed border-amber bg-white text-amber' }
    case 'unconfigured':
      return { text: '未配置真实来源', cls: 'bg-amber-soft text-amber' }
    case 'unwired':
      return { text: '未接入设置客户端', cls: 'bg-slate-soft text-slate' }
    case 'readonly':
      return { text: '只读模式 · 禁止写入', cls: 'bg-amber-soft text-amber' }
    case 'writable':
      return origin === 'replay'
        ? { text: '可写 · 回放工作台（隔离测试）', cls: 'bg-amber-soft text-amber' }
        : { text: '可写 · 管理工作台', cls: 'bg-pine-soft text-pine' }
    case 'failed':
      return { text: '管理能力读取失败', cls: 'bg-brick-soft text-brick' }
    default:
      return { text: '正在确认管理能力…', cls: 'bg-muted text-ink-2' }
  }
}

export function SettingsPage() {
  const [params, setParams] = useSearchParams()
  const mode = useDataMode()
  const searchKey = params.toString()
  const urlState = useMemo(() => readSettingsUrl(new URLSearchParams(searchKey)), [searchKey])
  const savedSourceId = params.get('saved')
  const createdSourceId = params.get('created')

  const patchParams = useCallback(
    (patch: Record<string, string | undefined>) =>
      setParams((prev) => patchSettingsParams(prev, patch), { preventScrollReset: true }),
    [setParams],
  )

  const patchSourceFilters = useCallback(
    (patch: Record<string, string | undefined>) =>
      patchParams({ ...patch, source_page: undefined, page: undefined }),
    [patchParams],
  )

  const clearSourceFilters = useCallback(
    () =>
      patchParams({
        source_q: undefined,
        q: undefined,
        connector: undefined,
        access_mode: undefined,
        usage_policy: undefined,
        purpose: undefined,
        recorded_only: undefined,
        source_page: undefined,
        page: undefined,
      }),
    [patchParams],
  )

  const changeSourcePage = useCallback(
    (page: number) =>
      patchParams({
        source_page: page <= 1 ? undefined : String(page),
        page: undefined,
      }),
    [patchParams],
  )

  const changeSourcePageSize = useCallback(
    (pageSize: number) =>
      patchParams({
        source_page_size: String(pageSize),
        page_size: undefined,
        source_page: undefined,
        page: undefined,
      }),
    [patchParams],
  )

  const selectSource = useCallback((sourceId: string) => patchParams({ source: sourceId }), [patchParams])
  const closeSource = useCallback(() => patchParams({ source: undefined }), [patchParams])
  const toggleScheduleScout = useCallback(
    (scoutId: string) =>
      patchParams({ schedule_scout: urlState.scheduleScoutId === scoutId ? undefined : scoutId }),
    [patchParams, urlState.scheduleScoutId],
  )

  const access = useSettingsAccess(mode)
  const summaryQuery = useSettingsSummary(mode, access.readable)
  const sourcesQuery = useSettingsSources(mode, urlState.filters, access.readable)
  const detailQuery = useSettingsSourceDetail(mode, urlState.selectedSourceId, access.readable)

  const summaryData = summaryQuery.data?.data ?? null
  const reportedOrigin = summaryData ? (summaryData.replay_only ? 'replay' : 'workbench') : access.origin
  const reportedMeta = summaryQuery.data?.meta ?? sourcesQuery.data?.meta
  const reportedFailed = access.failed || (access.readable && summaryQuery.isError && sourcesQuery.isError)
  const reportedIdle = !access.readable && !access.settling && !access.failed
  useReportMeta(reportedMeta, reportedFailed, reportedOrigin, reportedIdle)

  const badge = accessBadge(access.kind, reportedOrigin)
  const summaryUnavailable = summaryQuery.isError && isSettingsUnavailableError(summaryQuery.error)
  const fromSearch = useMemo(() => {
    const clean = new URLSearchParams(searchKey)
    clean.delete('mode')
    clean.delete('saved')
    clean.delete('created')
    return clean.toString()
  }, [searchKey])

  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[22px] font-semibold tracking-tight">系统设置</h1>
            <Badge className={badge.cls}>{badge.text}</Badge>
          </div>
          <nav aria-label="系统设置分区导航" className="flex flex-wrap gap-1.5">
            {JUMP_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                className="rounded-md border border-border bg-white px-2.5 py-1 text-xs font-medium text-ink-2 hover:border-pine hover:text-pine focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
              >
                {item.label}
              </a>
            ))}
          </nav>
        </div>
        <p className="text-xs text-ink-2">
          {summaryData?.side_effect_notice ||
            '集中核查数据源配置、平台授权边界、Scout 探测调度与系统健康状态；读取或保存设置不会触发探测运行、调度 tick、外部联网或历史指标重算。'}
        </p>
      </header>

      {(createdSourceId || savedSourceId) && (
        <div role="status" className="rounded-lg border border-pine bg-pine-soft px-3.5 py-2.5 text-xs text-pine">
          {createdSourceId
            ? `数据源 ${createdSourceId} 已创建并写入配置；未触发探测运行或外部联网。`
            : `数据源 ${savedSourceId} 的配置已保存；新配置将在关联 Scout 下次运行时生效，未触发历史数据重算。`}
        </div>
      )}

      {access.kind === 'demo' && (
        <DataNotice kind="unavailable" title="演示模式不读取或修改系统设置">
          {access.note}
        </DataNotice>
      )}
      {(access.kind === 'unconfigured' || access.kind === 'unwired') && (
        <DataNotice kind="unconfigured" title={access.kind === 'unwired' ? '系统设置客户端尚未接入' : '真实数据来源未配置'}>
          {access.note}
        </DataNotice>
      )}
      {access.kind === 'settling' && (
        <div aria-busy="true" aria-live="polite" className={`${PANEL} text-xs text-ink-2`}>
          正在确认系统设置管理能力与权限边界…
        </div>
      )}
      {access.kind === 'failed' && (
        <ErrorCard error={access.error} onRetry={access.retry} title="系统设置管理能力读取失败" />
      )}
      {access.kind === 'readonly' && (
        <div role="note" data-readonly="true" className="rounded-lg border border-amber bg-amber-soft px-4 py-3 text-xs text-amber">
          <p className="font-semibold">当前处于只读模式，所有配置写入与调度变更已禁用</p>
          <p className="mt-1">
            {access.note}
            {access.reason ? ` 服务端原因：${access.reason}` : ''}
          </p>
        </div>
      )}
      {access.kind === 'writable' && reportedOrigin === 'replay' && (
        <div role="note" className="rounded-lg border border-dashed border-amber bg-amber-soft px-4 py-2.5 text-xs text-amber">
          当前连接的是回放工作台（隔离测试实例）：所有来源创建、编辑与调度调整仅作用于隔离回放库，不影响运营数据库。
        </div>
      )}

      {access.readable && summaryData && (
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4" aria-label="系统设置汇总计数">
          <div className={PANEL}>
            <div className="text-xs text-ink-3">已登记数据源</div>
            <div className="mt-1 text-lg font-semibold">{summaryData.sources_summary.total}</div>
            <div className="mt-0.5 text-[11px] text-ink-2">
              允许 {summaryData.sources_summary.authorized} · 禁止 {summaryData.sources_summary.forbidden} · 缺授权{' '}
              {summaryData.sources_summary.missing_auth}
            </div>
          </div>
          <div className={PANEL}>
            <div className="text-xs text-ink-3">Scout 总数</div>
            <div className="mt-1 text-lg font-semibold">{summaryData.schedules.counts.total_scouts}</div>
            <div className="mt-0.5 text-[11px] text-ink-2">
              定时计划已启用 {summaryData.schedules.counts.schedule_enabled} · 已暂停{' '}
              {summaryData.schedules.counts.schedule_paused}
            </div>
          </div>
          <div className={PANEL}>
            <div className="text-xs text-ink-3">当前实际运行中</div>
            <div className="mt-1 text-lg font-semibold">{summaryData.schedules.counts.currently_running}</div>
            <div className="mt-0.5 text-[11px] text-ink-2">与「计划启用」严格区分</div>
          </div>
          <div className={PANEL}>
            <div className="text-xs text-ink-3">近期调度异常</div>
            <div
              className={`mt-1 text-lg font-semibold ${
                summaryData.schedules.counts.with_recent_anomalies > 0 ? 'text-brick' : ''
              }`}
            >
              {summaryData.schedules.counts.with_recent_anomalies}
            </div>
            <div className="mt-0.5 text-[11px] text-ink-2">系统异常合计 {summaryData.health.anomalies.total_anomalies} 条</div>
          </div>
        </div>
      )}

      {/* 区块 1：数据源配置 */}
      {access.readable ? (
        <SettingsSourcesSection
          mode={mode}
          writable={access.writable}
          fromSearch={fromSearch}
          filters={urlState.filters}
          onPatchFilters={patchSourceFilters}
          onClearFilters={clearSourceFilters}
          onPageChange={changeSourcePage}
          onPageSizeChange={changeSourcePageSize}
          onSelectSource={selectSource}
          sourcesQuery={sourcesQuery}
          connectors={summaryData?.catalog.connectors ?? []}
          purposes={summaryData?.catalog.purposes ?? []}
        />
      ) : access.settling ? (
        <section id="section-sources" aria-labelledby="heading-sources" className="scroll-mt-16">
          <h2 id="heading-sources" className="text-base font-semibold tracking-tight">
            数据源配置
          </h2>
          <div aria-busy="true" className="mt-2 h-24 rounded-lg border border-border bg-white" />
        </section>
      ) : (
        <section id="section-sources" aria-labelledby="heading-sources" className="scroll-mt-16">
          <h2 id="heading-sources" className="text-base font-semibold tracking-tight">
            数据源配置
          </h2>
          <p className="mt-1 rounded-lg border border-border bg-white px-4 py-3 text-xs text-ink-2">
            {access.kind === 'demo'
              ? '演示模式下不读取工作台数据源配置；切换至真实/管理工作台后可筛选、核查并管理连接器与来源授权。'
              : access.note ?? '当前暂无法读取数据源配置。'}
          </p>
        </section>
      )}

      {/* 区块 2 & 3：平台授权 & 探测调度 */}
      {access.readable ? (
        summaryUnavailable ? (
          <div className="space-y-4">
            <section id="section-authorizations" aria-labelledby="heading-authorizations" className="scroll-mt-16">
              <h2 id="heading-authorizations" className="text-base font-semibold tracking-tight">
                平台授权与合规边界
              </h2>
              <div className="mt-2">
                <DataNotice kind="unconfigured" title="当前实例未开放设置摘要读取">
                  {summaryQuery.error instanceof ApiError ? summaryQuery.error.message : '未配置管理工作台。'}
                </DataNotice>
              </div>
            </section>
            <section id="section-schedules" aria-labelledby="heading-schedules" className="scroll-mt-16">
              <h2 id="heading-schedules" className="text-base font-semibold tracking-tight">
                探测调度汇总
              </h2>
              <div className="mt-2">
                <DataNotice kind="unconfigured" title="当前实例未开放调度汇总读取">
                  {summaryQuery.error instanceof ApiError ? summaryQuery.error.message : '未配置管理工作台。'}
                </DataNotice>
              </div>
            </section>
          </div>
        ) : (
          <QueryState
            query={summaryQuery}
            label="系统设置摘要（平台授权与探测调度）"
            skeleton={
              <div className="space-y-4">
                <div className="h-36 rounded-lg border border-border bg-white" />
                <div className="h-44 rounded-lg border border-border bg-white" />
              </div>
            }
          >
            {({ data }) => (
              <div className="space-y-6">
                <SettingsAuthorizationsSection platforms={data.platforms} onSelectSource={selectSource} />
                <SettingsSchedulesSection
                  mode={mode}
                  writable={access.writable}
                  fromSearch={fromSearch}
                  schedulesBlock={data.schedules}
                  expandedScoutId={urlState.scheduleScoutId}
                  onToggleExpand={toggleScheduleScout}
                  onRefreshSummary={() => void summaryQuery.refetch()}
                />
              </div>
            )}
          </QueryState>
        )
      ) : access.settling ? (
        <div className="space-y-4" aria-busy="true">
          <div className="h-28 rounded-lg border border-border bg-white" />
          <div className="h-28 rounded-lg border border-border bg-white" />
        </div>
      ) : (
        <>
          <section id="section-authorizations" aria-labelledby="heading-authorizations" className="scroll-mt-16">
            <h2 id="heading-authorizations" className="text-base font-semibold tracking-tight">
              平台授权与合规边界
            </h2>
            <p className="mt-1 rounded-lg border border-border bg-white px-4 py-3 text-xs text-ink-2">
              {SETTINGS_SECURITY_BOUNDARY_NOTE}
            </p>
          </section>
          <section id="section-schedules" aria-labelledby="heading-schedules" className="scroll-mt-16">
            <h2 id="heading-schedules" className="text-base font-semibold tracking-tight">
              探测调度汇总
            </h2>
            <p className="mt-1 rounded-lg border border-border bg-white px-4 py-3 text-xs text-ink-2">
              {access.kind === 'demo'
                ? '演示模式不包含 Scout 调度任务；请切换至真实/管理工作台查看并复用 M4 调度控制。'
                : access.note ?? '当前暂无法读取 Scout 调度汇总。'}
            </p>
          </section>
        </>
      )}

      {/* 区块 4：系统健康 */}
      <SettingsHealthSection
        mode={mode}
        access={access}
        summaryHealth={summaryData?.health ?? null}
        schedulerLoop={summaryData?.schedules.scheduler ?? null}
        asOf={reportedMeta?.as_of ?? null}
      />

      {access.readable && (
        <SettingsSourceDrawer
          sourceId={urlState.selectedSourceId}
          mode={mode}
          writable={access.writable}
          fromSearch={fromSearch}
          detailQuery={detailQuery}
          onClose={closeSource}
        />
      )}
    </div>
  )
}
