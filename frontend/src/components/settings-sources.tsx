// M9 系统设置 · 区块 1：数据源列表、筛选与详情抽屉（对齐 M9-A GET /api/v1/admin/sources 与 /{source_id} 契约）。
import { useMemo } from 'react'
import { Link } from 'react-router'
import type { UseQueryResult } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, ExternalLink, LoaderCircle, Pencil, Plus, ShieldAlert, ShieldCheck, ShieldQuestion, X } from 'lucide-react'
import {
  ACCESS_MODE_LABEL,
  ApiError,
  CONNECTOR_LABEL,
  CREDENTIAL_STATUS_LABEL,
  PURPOSE_LABEL,
  SCOUT_STATUS_LABEL,
  SETTINGS_SOURCE_PAGE_SIZES,
  USAGE_POLICIES,
  USAGE_POLICY_LABEL,
  VERIFICATION_STATUS_LABEL,
  hasSourceFilters,
  isSettingsUnavailableError,
  labelOf,
  scoutFromSettingsPath,
  sourceEditPath,
  sourceNewPath,
  statusText,
  toPathType,
  type AdminSourceDetail,
  type AdminSourceItem,
  type AdminSourcesData,
  type ConnectorCatalogItem,
  type DataMode,
  type PurposeCatalogItem,
  type SettingsEnvelope,
  type SettingsSourceListFilters,
} from '@/api'
import { PathBadge } from '@/components/badges'
import { DataNotice } from '@/components/data-notice'
import { EmptyCard, ErrorCard, QueryState } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { formatBeijing } from '@/lib/utils'

const selectCls = 'h-8 rounded-md border border-input bg-white px-2.5 text-sm'

function policyBadgeClass(policy: string): string {
  if (policy === 'allowed') return 'bg-pine-soft text-pine'
  if (policy === 'forbidden') return 'bg-brick-soft text-brick'
  return 'bg-amber-soft text-amber'
}

function verifyBadgeClass(status: string): string {
  if (status === 'verified_historical') return 'bg-pine-soft text-pine'
  if (status === 'local_verified') return 'bg-slate-soft text-slate'
  if (status === 'blocked' || status === 'last_run_failed') return 'bg-brick-soft text-brick'
  return 'bg-amber-soft text-amber'
}

function credBadgeClass(status: string): string {
  if (status === 'configured' || status === 'not_required') return 'bg-muted text-ink-2'
  return 'bg-amber-soft text-amber'
}

function PolicyIcon({ policy }: { policy: string }) {
  if (policy === 'allowed') return <ShieldCheck className="size-3.5 shrink-0" aria-hidden />
  if (policy === 'forbidden') return <ShieldAlert className="size-3.5 shrink-0" aria-hidden />
  return <ShieldQuestion className="size-3.5 shrink-0" aria-hidden />
}

export function SettingsSourcesSection({
  mode,
  writable,
  fromSearch,
  filters,
  onPatchFilters,
  onClearFilters,
  onPageChange,
  onPageSizeChange,
  onSelectSource,
  sourcesQuery,
  connectors,
  purposes,
}: {
  mode: DataMode
  writable: boolean
  fromSearch: string
  filters: SettingsSourceListFilters
  onPatchFilters: (patch: Record<string, string | undefined>) => void
  onClearFilters: () => void
  onPageChange: (page: number) => void
  onPageSizeChange: (pageSize: number) => void
  onSelectSource: (sourceId: string) => void
  sourcesQuery: UseQueryResult<SettingsEnvelope<AdminSourcesData>, Error>
  connectors: readonly ConnectorCatalogItem[]
  purposes: readonly PurposeCatalogItem[]
}) {
  const connectorOptions = useMemo(() => {
    const map = new Map<string, string>()
    for (const c of connectors) map.set(c.connector, c.label)
    for (const id of sourcesQuery.data?.data.filter_options.connectors ?? []) {
      if (!map.has(id)) map.set(id, labelOf(CONNECTOR_LABEL, id))
    }
    if (filters.connector && !map.has(filters.connector)) {
      map.set(filters.connector, labelOf(CONNECTOR_LABEL, filters.connector))
    }
    return Array.from(map.entries())
  }, [connectors, sourcesQuery.data, filters.connector])

  const accessModeOptions = useMemo(() => {
    const set = new Set<string>()
    for (const c of connectors) {
      for (const m of c.access_modes) set.add(m)
    }
    for (const m of sourcesQuery.data?.data.filter_options.access_modes ?? []) set.add(m)
    if (filters.access_mode) set.add(filters.access_mode)
    return Array.from(set)
  }, [connectors, sourcesQuery.data, filters.access_mode])

  const purposeOptions = useMemo(() => {
    const map = new Map<string, string>()
    for (const p of purposes) map.set(p.purpose, p.label)
    for (const p of sourcesQuery.data?.data.filter_options.purposes ?? []) {
      if (!map.has(p)) map.set(p, labelOf(PURPOSE_LABEL, p))
    }
    if (filters.purpose && !map.has(filters.purpose)) {
      map.set(filters.purpose, labelOf(PURPOSE_LABEL, filters.purpose))
    }
    return Array.from(map.entries())
  }, [purposes, sourcesQuery.data, filters.purpose])

  const filtered = hasSourceFilters(filters)
  const unavailable = sourcesQuery.isError && isSettingsUnavailableError(sourcesQuery.error)

  return (
    <section id="section-sources" aria-labelledby="heading-sources" className="scroll-mt-16">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="heading-sources" className="text-base font-semibold tracking-tight">
            数据源配置
          </h2>
          <p className="mt-0.5 text-xs text-ink-2">
            管理连接器、接入方式、数据范围、允许用途、限频与受影响 Scout；禁止或缺授权来源在采集请求前拦截。
          </p>
        </div>
        {writable ? (
          <Link to={sourceNewPath(mode, fromSearch)} className={buttonVariants({ size: 'sm' })}>
            <Plus className="size-3.5" aria-hidden /> 新建数据源
          </Link>
        ) : (
          <Button size="sm" disabled title="当前实例为只读，未开放写入">
            <Plus className="size-3.5" aria-hidden /> 新建数据源
          </Button>
        )}
      </div>

      <div
        role="search"
        aria-label="筛选数据源"
        className="mt-3 flex flex-wrap items-end gap-2.5 rounded-lg border border-border bg-white p-3"
      >
        <div className="min-w-[180px] flex-1">
          <label htmlFor="settings-source-q" className="block text-xs font-medium text-ink-2">
            搜索数据源
          </label>
          <Input
            id="settings-source-q"
            className="mt-1 h-8 text-sm"
            placeholder="名称、ID、范围或授权主体…"
            value={filters.q ?? ''}
            onChange={(e) => onPatchFilters({ source_q: e.target.value || undefined, q: undefined })}
          />
        </div>
        <div>
          <label htmlFor="settings-source-connector" className="block text-xs font-medium text-ink-2">
            连接器
          </label>
          <select
            id="settings-source-connector"
            className={`mt-1 ${selectCls}`}
            value={filters.connector ?? ''}
            onChange={(e) => onPatchFilters({ connector: e.target.value || undefined })}
          >
            <option value="">全部连接器</option>
            {connectorOptions.map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="settings-source-access-mode" className="block text-xs font-medium text-ink-2">
            接入方式
          </label>
          <select
            id="settings-source-access-mode"
            className={`mt-1 ${selectCls}`}
            value={filters.access_mode ?? ''}
            onChange={(e) => onPatchFilters({ access_mode: e.target.value || undefined })}
          >
            <option value="">全部接入方式</option>
            {accessModeOptions.map((m) => (
              <option key={m} value={m}>
                {labelOf(ACCESS_MODE_LABEL, m)}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="settings-source-policy" className="block text-xs font-medium text-ink-2">
            授权策略
          </label>
          <select
            id="settings-source-policy"
            className={`mt-1 ${selectCls}`}
            value={filters.usage_policy ?? ''}
            onChange={(e) => onPatchFilters({ usage_policy: e.target.value || undefined })}
          >
            <option value="">全部策略</option>
            {USAGE_POLICIES.map((p) => (
              <option key={p} value={p}>
                {labelOf(USAGE_POLICY_LABEL, p)}
              </option>
            ))}
          </select>
        </div>
        {purposeOptions.length > 0 && (
          <div>
            <label htmlFor="settings-source-purpose" className="block text-xs font-medium text-ink-2">
              允许用途
            </label>
            <select
              id="settings-source-purpose"
              className={`mt-1 ${selectCls}`}
              value={filters.purpose ?? ''}
              onChange={(e) => onPatchFilters({ purpose: e.target.value || undefined })}
            >
              <option value="">全部用途</option>
              {purposeOptions.map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </div>
        )}
        {filtered && (
          <Button variant="outline" size="sm" onClick={onClearFilters}>
            <X className="size-3.5" aria-hidden /> 清除筛选
          </Button>
        )}
      </div>

      <div className="mt-3">
        {unavailable ? (
          <DataNotice kind="unconfigured" title="当前实例未开放数据源配置读取">
            {sourcesQuery.error instanceof ApiError ? sourcesQuery.error.message : '服务端未挂载工作台数据源库。'}
          </DataNotice>
        ) : (
          <QueryState
            query={sourcesQuery}
            label="数据源列表"
            skeleton={<div className="h-44 rounded-lg border border-border bg-white" />}
          >
            {({ data }) => {
              const pageSize = data.page_size > 0 ? data.page_size : filters.page_size
              const currentPage = data.page >= 1 ? data.page : filters.page
              const pageCount = Math.max(1, Math.ceil(data.total / pageSize))

              if (data.total === 0) {
                return (
                  <EmptyCard
                    title={filtered ? '没有符合筛选条件的数据源' : '暂无已登记的数据源'}
                    action={
                      <div className="flex flex-wrap gap-2">
                        {filtered && (
                          <Button variant="outline" size="sm" onClick={onClearFilters}>
                            清除筛选条件
                          </Button>
                        )}
                        {!filtered && currentPage > 1 && (
                          <Button variant="outline" size="sm" onClick={() => onPageChange(1)}>
                            回到第 1 页
                          </Button>
                        )}
                        {!filtered && writable && (
                          <Link to={sourceNewPath(mode, fromSearch)} className={buttonVariants({ size: 'sm' })}>
                            新建数据源
                          </Link>
                        )}
                      </div>
                    }
                  >
                    {filtered
                      ? '可放宽连接器、接入方式、授权策略或用途条件重新查看。'
                      : '登记已有连接器的安全引用与授权记录后，可在探测流程中选择使用。'}
                  </EmptyCard>
                )
              }

              const outOfRange = data.items.length === 0
              const rangeStart = outOfRange ? 0 : (currentPage - 1) * pageSize + 1
              const rangeEnd = outOfRange ? 0 : rangeStart + data.items.length - 1

              return (
                <>
                  {outOfRange ? (
                    <EmptyCard
                      title={`第 ${currentPage} 页没有数据源（共 ${pageCount} 页）`}
                      action={
                        <div className="flex flex-wrap gap-2">
                          {pageCount > 1 && (
                            <Button variant="outline" size="sm" onClick={() => onPageChange(pageCount)}>
                              回到末页（第 {pageCount} 页）
                            </Button>
                          )}
                          <Button variant="outline" size="sm" onClick={() => onPageChange(1)}>
                            回到第 1 页
                          </Button>
                          {filtered && (
                            <Button variant="outline" size="sm" onClick={onClearFilters}>
                              清除筛选条件
                            </Button>
                          )}
                        </div>
                      }
                    >
                      当前页码超出可用范围（共 {data.total} 个数据源，每页 {pageSize} 条），可能因筛选变化、数据变更或失效页码链接导致。
                    </EmptyCard>
                  ) : (
                    <>
                      <p className="mb-2 text-xs text-ink-3">
                        共 {data.total} 个数据源 · 当前显示第 {rangeStart}–{rangeEnd} 条
                      </p>
                      <div
                        className={`hidden overflow-x-auto rounded-lg border border-border bg-white md:block ${
                          sourcesQuery.isFetching ? 'opacity-70 transition-opacity' : 'transition-opacity'
                        }`}
                      >
                        <table className="w-full text-left text-sm">
                          <thead className="border-b border-border bg-page text-xs text-ink-2">
                            <tr>
                              <th className="px-3 py-2 font-medium">名称与连接器</th>
                              <th className="px-3 py-2 font-medium">接入与限频</th>
                              <th className="px-3 py-2 font-medium">授权记录 / 凭据 / 平台验证</th>
                              <th className="px-3 py-2 font-medium">受影响 Scout</th>
                              <th className="px-3 py-2 font-medium">操作</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border">
                            {data.items.map((item) => (
                              <SourceDesktopRow
                                key={item.source_id}
                                item={item}
                                mode={mode}
                                writable={writable}
                                fromSearch={fromSearch}
                                onSelect={() => onSelectSource(item.source_id)}
                              />
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div
                        className={`grid gap-2.5 md:hidden ${
                          sourcesQuery.isFetching ? 'opacity-70 transition-opacity' : 'transition-opacity'
                        }`}
                        data-narrow="sources-cards"
                      >
                        {data.items.map((item) => (
                          <SourceNarrowCard
                            key={item.source_id}
                            item={item}
                            mode={mode}
                            writable={writable}
                            fromSearch={fromSearch}
                            onSelect={() => onSelectSource(item.source_id)}
                          />
                        ))}
                      </div>
                    </>
                  )}
                  <nav aria-label="数据源分页" className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={currentPage <= 1}
                      onClick={() => onPageChange(Math.min(currentPage - 1, pageCount))}
                      aria-label="上一页"
                    >
                      <ChevronLeft className="size-3.5" aria-hidden /> 上一页
                    </Button>
                    <span className="tabular-nums text-ink">
                      第 {currentPage} / {pageCount} 页
                    </span>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={currentPage >= pageCount}
                      onClick={() => onPageChange(currentPage + 1)}
                      aria-label="下一页"
                    >
                      下一页 <ChevronRight className="size-3.5" aria-hidden />
                    </Button>
                    <select
                      aria-label="每页条数"
                      className={selectCls}
                      value={String(filters.page_size)}
                      onChange={(e) => onPageSizeChange(Number(e.target.value))}
                    >
                      {SETTINGS_SOURCE_PAGE_SIZES.map((size) => (
                        <option key={size} value={size}>
                          每页 {size} 条
                        </option>
                      ))}
                    </select>
                    <span className="ml-auto inline-flex items-center gap-1 text-ink-3" role="status">
                      {sourcesQuery.isFetching && <LoaderCircle className="size-3.5 animate-spin" aria-hidden />}
                      共 {data.total} 个数据源
                    </span>
                  </nav>
                </>
              )
            }}
          </QueryState>
        )}
      </div>
    </section>
  )
}

function SourceDesktopRow({
  item,
  mode,
  writable,
  fromSearch,
  onSelect,
}: {
  item: AdminSourceItem
  mode: DataMode
  writable: boolean
  fromSearch: string
  onSelect: () => void
}) {
  const { authorization: auth, credential: cred, verification: ver, rate_limit: rl } = item
  return (
    <tr className="align-top">
      <td className="px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-1.5 font-medium text-ink">
          <button
            type="button"
            onClick={onSelect}
            className="text-left underline-offset-2 hover:text-pine hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
          >
            {item.name}
          </button>
          <Badge variant="outline">{item.is_recorded ? '本地录制/文件' : '在线接口'}</Badge>
        </div>
        <div className="mt-0.5 text-xs text-ink-3">
          <span className="font-mono">{item.source_id}</span> · {item.connector_label} · v{item.version}
        </div>
        {item.data_scope && <p className="mt-1 max-w-xs text-xs text-ink-2">{item.data_scope}</p>}
      </td>
      <td className="px-3 py-2.5 text-xs">
        <div className="font-medium text-ink">{item.access_mode_label}</div>
        <div className="mt-0.5 text-ink-2">
          限频 {rl.limit_per_hour} 次/小时（近 1h 已用 {rl.used_last_hour} · 剩余 {rl.remaining_last_hour}）
        </div>
        <div className="mt-0.5 break-all font-mono text-[11px] text-ink-3">
          {item.endpoint_or_path}
          {item.endpoint_masked && <span className="ml-1 font-sans text-amber">（脱敏）</span>}
        </div>
      </td>
      <td className="px-3 py-2.5 text-xs">
        <div className="flex flex-wrap gap-1">
          <Badge className={policyBadgeClass(auth.usage_policy)}>
            <PolicyIcon policy={auth.usage_policy} />
            {auth.usage_policy_label}
          </Badge>
          <Badge className={credBadgeClass(cred.status)}>
            凭据：{labelOf(CREDENTIAL_STATUS_LABEL, cred.status)}
          </Badge>
          <Badge className={verifyBadgeClass(ver.status)}>
            验证：{ver.status_label || labelOf(VERIFICATION_STATUS_LABEL, ver.status)}
          </Badge>
          {auth.replay_only_blocked && <Badge className="bg-amber-soft text-amber">回放模式禁外联</Badge>}
        </div>
        <div className="mt-1 text-ink-2">
          用途：{auth.allowed_purpose_labels.length > 0 ? auth.allowed_purpose_labels.join('、') : '未登记'}
        </div>
        {auth.pre_collection_intercept && (
          <p className="mt-1 text-brick">采集前拦截：{auth.reason}</p>
        )}
      </td>
      <td className="px-3 py-2.5 text-xs">
        <div>{item.affected_scout_count} 个 Scout</div>
        <div className="mt-0.5 text-ink-3">
          启用 {item.enabled_scout_count} · 定时 {item.scheduled_scout_count}
        </div>
      </td>
      <td className="px-3 py-2.5">
        <div className="flex flex-wrap gap-1.5">
          <Button variant="outline" size="xs" onClick={onSelect}>
            详情
          </Button>
          {writable ? (
            <Link
              to={sourceEditPath(item.source_id, mode, fromSearch)}
              className={buttonVariants({ variant: 'outline', size: 'xs' })}
            >
              <Pencil className="size-3" aria-hidden /> 编辑
            </Link>
          ) : (
            <Button variant="outline" size="xs" disabled title="当前实例为只读，未开放写入">
              <Pencil className="size-3" aria-hidden /> 编辑
            </Button>
          )}
        </div>
      </td>
    </tr>
  )
}

function SourceNarrowCard({
  item,
  mode,
  writable,
  fromSearch,
  onSelect,
}: {
  item: AdminSourceItem
  mode: DataMode
  writable: boolean
  fromSearch: string
  onSelect: () => void
}) {
  const { authorization: auth, credential: cred, verification: ver, rate_limit: rl } = item
  return (
    <article className="rounded-lg border border-border bg-white p-3.5 text-xs">
      <div className="flex items-start justify-between gap-2">
        <div>
          <button
            type="button"
            onClick={onSelect}
            className="text-left text-sm font-semibold text-ink underline-offset-2 hover:text-pine hover:underline"
          >
            {item.name}
          </button>
          <div className="mt-0.5 text-ink-3">
            <span className="font-mono">{item.source_id}</span> · {item.connector_label}
          </div>
        </div>
        <Badge className={policyBadgeClass(auth.usage_policy)}>{auth.usage_policy_label}</Badge>
      </div>
      <div className="mt-2 flex flex-wrap gap-1">
        <Badge variant="outline">{item.access_mode_label}</Badge>
        <Badge className={credBadgeClass(cred.status)}>凭据：{labelOf(CREDENTIAL_STATUS_LABEL, cred.status)}</Badge>
        <Badge className={verifyBadgeClass(ver.status)}>验证：{ver.status_label || labelOf(VERIFICATION_STATUS_LABEL, ver.status)}</Badge>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-ink-2">
        <div>
          <dt className="text-ink-3">限频</dt>
          <dd>
            {rl.limit_per_hour} 次/小时（余 {rl.remaining_last_hour}）
          </dd>
        </div>
        <div>
          <dt className="text-ink-3">受影响 Scout</dt>
          <dd>
            {item.affected_scout_count} 个（启用 {item.enabled_scout_count}）
          </dd>
        </div>
      </dl>
      {auth.pre_collection_intercept && <p className="mt-1.5 text-brick">拦截原因：{auth.reason}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="outline" size="xs" onClick={onSelect}>
          查看详情
        </Button>
        {writable ? (
          <Link
            to={sourceEditPath(item.source_id, mode, fromSearch)}
            className={buttonVariants({ variant: 'outline', size: 'xs' })}
          >
            编辑配置
          </Link>
        ) : (
          <Button variant="outline" size="xs" disabled title="当前实例为只读，未开放写入">
            编辑配置
          </Button>
        )}
      </div>
    </article>
  )
}

/** 单个数据源详情抽屉：深链 ?source=<id> 直达，独立加载与重试 */
export function SettingsSourceDrawer({
  sourceId,
  mode,
  writable,
  fromSearch,
  detailQuery,
  onClose,
}: {
  sourceId: string | undefined
  mode: DataMode
  writable: boolean
  fromSearch: string
  detailQuery: UseQueryResult<SettingsEnvelope<AdminSourceDetail>, Error>
  onClose: () => void
}) {
  const open = Boolean(sourceId)
  const notFound = detailQuery.isError && detailQuery.error instanceof ApiError && detailQuery.error.status === 404

  return (
    <Sheet open={open} onOpenChange={(next) => !next && onClose()}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>数据源详情</SheetTitle>
        </SheetHeader>
        <div className="mt-4 space-y-4 px-1 pb-6 text-sm">
          {detailQuery.isError ? (
            notFound ? (
              <EmptyCard title="未找到该数据源">该数据源不存在或未在当前工作台登记。</EmptyCard>
            ) : (
              <ErrorCard error={detailQuery.error} onRetry={() => void detailQuery.refetch()} title="数据源详情加载失败" />
            )
          ) : !detailQuery.data ? (
            <div aria-busy="true" aria-live="polite" className="space-y-2">
              <span className="sr-only">正在加载数据源详情</span>
              <div className="h-20 rounded-lg border border-border bg-page" />
              <div className="h-32 rounded-lg border border-border bg-page" />
            </div>
          ) : (
            <SourceDetailBody detail={detailQuery.data.data} mode={mode} writable={writable} fromSearch={fromSearch} />
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

function SourceDetailBody({
  detail,
  mode,
  writable,
  fromSearch,
}: {
  detail: AdminSourceDetail
  mode: DataMode
  writable: boolean
  fromSearch: string
}) {
  const { authorization: auth, credential: cred, verification: ver, rate_limit: rl } = detail
  const configEntries = Object.entries(detail.config ?? {}).filter(([, val]) => val !== null && val !== undefined)
  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold">{detail.name}</h3>
          <p className="mt-0.5 text-xs text-ink-3">
            <span className="font-mono">{detail.source_id}</span> · 版本 v{detail.version}
            {detail.updated_by ? ` · 最近编辑 ${detail.updated_by}` : ''}
          </p>
        </div>
        {writable ? (
          <Link to={sourceEditPath(detail.source_id, mode, fromSearch)} className={buttonVariants({ size: 'sm' })}>
            <Pencil className="size-3.5" aria-hidden /> 编辑配置
          </Link>
        ) : (
          <Button size="sm" disabled title="当前实例为只读，未开放写入">
            <Pencil className="size-3.5" aria-hidden /> 只读不可编辑
          </Button>
        )}
      </div>

      {detail.description && <p className="text-xs text-ink-2">{detail.description}</p>}

      <div className="rounded-lg border border-border bg-page p-3 text-xs">
        <div className="font-semibold text-ink">基础配置与安全引用</div>
        <dl className="mt-2 grid gap-1.5">
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">连接器</dt>
            <dd className="text-right font-medium">{detail.connector_label}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">接入方式</dt>
            <dd className="text-right">{detail.access_mode_label}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">数据范围</dt>
            <dd className="text-right">{detail.data_scope || '未填写'}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">每小时限频</dt>
            <dd className="text-right">
              {rl.limit_per_hour} 次/小时（已用 {rl.used_last_hour} / 剩余 {rl.remaining_last_hour}）
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">端点 / 安全引用</dt>
            <dd className="break-all text-right font-mono">
              {detail.endpoint_or_path}
              {detail.endpoint_masked && <span className="ml-1 font-sans text-amber">（脱敏占位，原值服务端保管）</span>}
              {detail.endpoint_fixed && <span className="ml-1 font-sans text-ink-3">（官方锁定）</span>}
            </dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">更新时间</dt>
            <dd className="text-right">{formatBeijing(detail.updated_at)} 北京时间</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-ink-3">最近运行</dt>
            <dd className="text-right">
              {detail.last_run_at ? `${formatBeijing(detail.last_run_at)} 北京时间` : '暂无运行记录'}
            </dd>
          </div>
          {detail.last_result_summary && (
            <div className="flex justify-between gap-3">
              <dt className="text-ink-3">最近结果</dt>
              <dd className="text-right">{detail.last_result_summary}</dd>
            </div>
          )}
        </dl>
        {configEntries.length > 0 && (
          <div className="mt-2.5 border-t border-border pt-2">
            <div className="text-ink-3">安全非密配置引用（白名单投影）</div>
            <ul className="mt-1 space-y-0.5 font-mono text-[11px]">
              {configEntries.map(([key, val]) => (
                <li key={key}>
                  {key}: {typeof val === 'object' ? JSON.stringify(val) : String(val)}
                  {detail.masked_fields.includes(`config.${key}`) && (
                    <span className="ml-1 font-sans text-amber">（脱敏）</span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* 三态分离：授权记录 vs 凭据配置 vs 平台实际验证 */}
      <div className="space-y-2 rounded-lg border border-border bg-white p-3 text-xs">
        <div className="font-semibold text-ink">授权与验证三态核查</div>
        <div className="grid gap-2">
          <div className="rounded border border-border bg-page p-2">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-ink">1. 授权记录</span>
              <Badge className={policyBadgeClass(auth.usage_policy)}>{auth.usage_policy_label}</Badge>
            </div>
            <p className="mt-1 text-ink-2">授权主体：{auth.auth_subject || '未填写'}</p>
            <p className="mt-0.5 text-ink-2">授权记录引用：{auth.auth_record_ref || '暂无引用'}</p>
            {auth.auth_note && <p className="mt-0.5 text-ink-2">授权说明：{auth.auth_note}</p>}
            <p className="mt-0.5 text-ink-2">
              允许用途：{auth.allowed_purpose_labels.length > 0 ? auth.allowed_purpose_labels.join('、') : '无'}
            </p>
            <p className="mt-0.5 text-ink-2">
              采集前门禁：{auth.pre_collection_intercept ? '请求前拦截' : '允许进入采集检查'}（{auth.reason}）
            </p>
            {auth.replay_only_blocked && auth.replay_only_reason && (
              <p className="mt-0.5 text-amber">回放隔离限制：{auth.replay_only_reason}</p>
            )}
          </div>
          <div className="rounded border border-border bg-page p-2">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-ink">2. 凭据配置（仅服务端保管）</span>
              <Badge className={credBadgeClass(cred.status)}>{labelOf(CREDENTIAL_STATUS_LABEL, cred.status)}</Badge>
            </div>
            <p className="mt-1 text-ink-2">{cred.reason}</p>
            {cred.next_step && <p className="mt-0.5 text-amber">下一步：{cred.next_step}</p>}
            <p className="mt-0.5 text-ink-3">本页面不接收也不展示明文 API 密钥。</p>
          </div>
          <div className="rounded border border-border bg-page p-2">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-ink">3. 平台实际验证</span>
              <Badge className={verifyBadgeClass(ver.status)}>
                {ver.status_label || labelOf(VERIFICATION_STATUS_LABEL, ver.status)}
              </Badge>
            </div>
            <p className="mt-1 text-ink-2">{ver.note}</p>
            <p className="mt-0.5 text-ink-2">
              验证证据：{ver.evidence_at ? `${formatBeijing(ver.evidence_at)} 北京时间（${ver.evidence_run_id ?? '—'}）` : '无平台验证证据（不视为已通）'}
            </p>
            {ver.last_error && <p className="mt-0.5 text-brick">最近错误：{ver.last_error}</p>}
          </div>
        </div>
        {(auth.pre_collection_intercept || auth.next_step) && (
          <div className="rounded border border-amber bg-amber-soft p-2.5 text-amber">
            {auth.pre_collection_intercept && <p className="font-medium">原因：{auth.reason}</p>}
            {auth.next_step && <p className="mt-1">下一步：{auth.next_step}</p>}
          </div>
        )}
      </div>

      {detail.purpose_checks.length > 0 && (
        <div className="rounded-lg border border-border bg-white p-3 text-xs">
          <div className="font-semibold text-ink">逐用途门禁核查</div>
          <ul className="mt-1.5 space-y-1">
            {detail.purpose_checks.map((pc) => (
              <li key={pc.purpose} className="flex flex-wrap items-center justify-between gap-2 rounded border border-border px-2 py-1">
                <span>{pc.label}</span>
                <Badge className={pc.allowed ? 'bg-pine-soft text-pine' : 'bg-brick-soft text-brick'}>
                  {pc.allowed ? '允许' : '拦截'}
                </Badge>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="rounded-lg border border-border bg-white p-3 text-xs">
        <div className="font-semibold text-ink">受影响 Scout（{detail.affected_scouts.length}）</div>
        {detail.impact.note && <p className="mt-1 text-ink-2">{detail.impact.note}</p>}
        {detail.affected_scouts.length === 0 ? (
          <p className="mt-1 text-ink-3">目前没有 Scout 使用该数据源。</p>
        ) : (
          <ul className="mt-2 space-y-1.5">
            {detail.affected_scouts.map((s) => (
              <li key={s.scout_id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-border px-2.5 py-1.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <PathBadge type={toPathType(s.path_type)} />
                  <span className="font-medium text-ink">{s.name}</span>
                  <span className="text-ink-3">{statusText(SCOUT_STATUS_LABEL, s.scout_status) ?? s.scout_status}</span>
                  {s.schedule_enabled !== null && (
                    <Badge variant="outline">{s.schedule_enabled ? '定时启用' : '定时停用'}</Badge>
                  )}
                </div>
                <Link
                  to={scoutFromSettingsPath(s.scout_id, mode, fromSearch)}
                  className="inline-flex items-center gap-1 text-pine underline-offset-2 hover:underline"
                >
                  打开 Scout <ExternalLink className="size-3" aria-hidden />
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  )
}
