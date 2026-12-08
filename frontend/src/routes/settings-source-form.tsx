// M9 系统设置 · 数据源新建（/settings/sources/new）与编辑（/settings/sources/:id/edit），对齐 M9-A 契约。
// 关键约束：
// - 保存前明确展示影响范围（关联 Scout、策略收紧阻断预警、脱敏字段保留与无副作用声明）；
// - 编辑基线在打开时冻结，不随后台刷新悄悄漂移；
// - 后台刷新发现新版本或提交遇 409 version_conflict 时，保留当前输入供对照，禁止将旧草稿套用新版覆盖，
//   须显式确认后丢弃当前草稿并重载最新配置为新基线；
// - 编辑模式锁定来源身份（连接器、接入方式、来源平台、文件/端点地址），更换身份须新建数据源；
// - 不提供明文密钥输入、登录或第三方 OAuth 流程；脱敏占位与固定官方端点绝不覆盖服务端原配置；
// - 深链携带 ?from=... 与 ?mode=real，返回系统设置时原样还原筛选与分页条件。
import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { AlertTriangle, Lock, RefreshCw } from 'lucide-react'
import {
  ACCESS_MODE_LABEL,
  ApiError,
  CONNECTOR_LABEL,
  EMPTY_SOURCE_DRAFT,
  PURPOSE_OPTIONS,
  SCOUT_STATUS_LABEL,
  SETTINGS_SECURITY_BOUNDARY_NOTE,
  USAGE_POLICIES,
  USAGE_POLICY_LABEL,
  computeSourceImpact,
  diffSourceDetails,
  isFixedEndpointMode,
  isNetworkError,
  isSettingsConflict,
  isSettingsIdempotencyMismatch,
  isWriteRejected,
  labelOf,
  patchSettingsParams,
  scoutFromSettingsPath,
  settingsPath,
  sourceDraftFromDetail,
  sourceNewPath,
  statusText,
  supportsPlatformConfig,
  validateSourceDraft,
  type AdminSourceDetail,
  type ConnectorCatalogItem,
  type DataMode,
  type SourceDraft,
  type UsagePolicy,
} from '@/api'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useDataMode } from '@/data-mode'
import {
  useCreateSettingsSource,
  useEditSettingsSource,
  useSettingsAccess,
  useSettingsSourceDetail,
  useSettingsSummary,
} from '@/hooks'
import { useReportMeta } from '@/meta-context'

const headingCls = 'text-[22px] font-semibold tracking-tight'
const labelCls = 'block text-xs font-medium text-ink-2'
const selectCls = 'h-8 w-full rounded-md border border-input bg-white px-2.5 text-sm'
const textareaCls = 'w-full rounded-md border border-input bg-white px-2.5 py-1.5 text-sm'

const FALLBACK_CONNECTORS: readonly ConnectorCatalogItem[] = [
  {
    connector: 'find_tender',
    label: labelOf(CONNECTOR_LABEL, 'find_tender'),
    access_modes: ['replay_file', 'api'],
    access_mode_labels: ['录制回放文件', '公开接口（API）'],
    default_purpose: 'procurement_scouting',
    path_types: ['procurement'],
    credential_requirement: 'none',
    endpoint_fixed_modes: ['api'],
    official_endpoint: 'https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages',
    editable_config_keys: [],
  },
  {
    connector: 'operator',
    label: labelOf(CONNECTOR_LABEL, 'operator'),
    access_modes: ['operator_file'],
    access_mode_labels: ['运营授权文件'],
    default_purpose: 'creator_scouting',
    path_types: ['creator'],
    credential_requirement: 'none',
    endpoint_fixed_modes: [],
    official_endpoint: null,
    editable_config_keys: [],
  },
  {
    connector: 'creator_discovery',
    label: labelOf(CONNECTOR_LABEL, 'creator_discovery'),
    access_modes: ['creator_export_file'],
    access_mode_labels: ['合规导出文件'],
    default_purpose: 'creator_scouting',
    path_types: ['creator'],
    credential_requirement: 'none',
    endpoint_fixed_modes: [],
    official_endpoint: null,
    editable_config_keys: ['platform'],
  },
  {
    connector: 'youtube_public_api',
    label: labelOf(CONNECTOR_LABEL, 'youtube_public_api'),
    access_modes: ['youtube_public_api'],
    access_mode_labels: ['YouTube 公开只读接口'],
    default_purpose: 'creator_scouting',
    path_types: ['creator'],
    credential_requirement: 'server_api_key_file',
    endpoint_fixed_modes: ['youtube_public_api'],
    official_endpoint: 'https://www.googleapis.com/youtube/v3',
    editable_config_keys: ['platform'],
  },
]

type ReloadResult = { ok: true; detail: AdminSourceDetail } | { ok: false; error: unknown }

function ShellFrame({ title, backTo, children }: { title: string; backTo: string; children: ReactNode }) {
  return (
    <div className="max-w-2xl space-y-4">
      <div>
        <Link to={backTo} className="text-[13px] text-pine underline-offset-2 hover:underline">
          ← 返回系统设置
        </Link>
        <h1 className={`mt-2 ${headingCls}`}>{title}</h1>
      </div>
      {children}
    </div>
  )
}

export function SettingsSourceFormPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const mode = useDataMode()
  const access = useSettingsAccess(mode)
  const from = params.get('from') ?? ''
  const backTo = settingsPath(mode, from)
  const isEdit = Boolean(id)

  const summaryQuery = useSettingsSummary(mode, access.writable)
  const detailQuery = useSettingsSourceDetail(mode, id, access.writable && isEdit)

  const origin = summaryQuery.data ? (summaryQuery.data.data.replay_only ? 'replay' : 'workbench') : access.origin
  useReportMeta(
    detailQuery.data?.meta ?? summaryQuery.data?.meta,
    access.failed || (isEdit && detailQuery.isError && !detailQuery.data),
    origin,
    !access.writable && !access.settling && !access.failed,
  )

  const title = isEdit ? '编辑数据源配置' : '新建数据源配置'

  if (!access.writable) {
    return (
      <ShellFrame title={title} backTo={backTo}>
        {access.settling ? (
          <p aria-busy="true" className="text-xs text-ink-2">
            正在确认系统设置写入权限…
          </p>
        ) : access.failed ? (
          <ErrorCard error={access.error} onRetry={access.retry} title="管理能力读取失败：未打开配置表单" />
        ) : (
          <div role="note" data-readonly="true" className="rounded-lg border border-border bg-white p-4 text-sm">
            <p className="font-medium">当前实例不可编辑数据源配置</p>
            <p className="mt-1 text-xs text-ink-2">
              {access.note}
              {access.reason ? ` 服务端原因：${access.reason}` : ''}
            </p>
            <div className="mt-3">
              <Link to={backTo} className={buttonVariants({ variant: 'outline', size: 'sm' })}>
                返回系统设置
              </Link>
            </div>
          </div>
        )}
      </ShellFrame>
    )
  }

  const connectors = summaryQuery.data?.data.catalog.connectors.length
    ? summaryQuery.data.data.catalog.connectors
    : FALLBACK_CONNECTORS

  if (isEdit) {
    if (detailQuery.isError && !detailQuery.data) {
      const notFound = detailQuery.error instanceof ApiError && detailQuery.error.status === 404
      return (
        <ShellFrame title={title} backTo={backTo}>
          {notFound ? (
            <EmptyCard
              title="找不到该数据源"
              action={
                <Link to={backTo} className={buttonVariants({ variant: 'outline', size: 'sm' })}>
                  返回系统设置
                </Link>
              }
            >
              该数据源不存在或已从当前工作台移除，请返回系统设置列表重新选择。
            </EmptyCard>
          ) : (
            <ErrorCard error={detailQuery.error} onRetry={() => void detailQuery.refetch()} title="数据源详情加载失败" />
          )}
        </ShellFrame>
      )
    }
    if (!detailQuery.data) {
      return (
        <ShellFrame title={title} backTo={backTo}>
          <div aria-busy="true" aria-live="polite" className="h-48 rounded-lg border border-border bg-white p-4 text-xs text-ink-2">
            正在读取数据源配置与受影响 Scout…
          </div>
        </ShellFrame>
      )
    }

    const reloadLatest = async (): Promise<ReloadResult> => {
      const res = await detailQuery.refetch()
      if (res.isError || !res.data) {
        return { ok: false, error: res.error ?? new ApiError('network', '无法读取数据源最新配置', 0) }
      }
      return { ok: true, detail: res.data.data }
    }

    return (
      <ShellFrame title={title} backTo={backTo}>
        {detailQuery.isError && (
          <ErrorCard error={detailQuery.error} onRetry={() => void detailQuery.refetch()} title="最新配置刷新失败：当前表单输入已保留" />
        )}
        <SourceFormInner
          key={id}
          mode={mode}
          formMode="edit"
          latest={detailQuery.data.data}
          reloadFailed={detailQuery.isError}
          connectors={connectors}
          fromSearch={from}
          backTo={backTo}
          onReload={reloadLatest}
        />
      </ShellFrame>
    )
  }

  return (
    <ShellFrame title={title} backTo={backTo}>
      {summaryQuery.isError && (
        <ErrorCard error={summaryQuery.error} onRetry={() => void summaryQuery.refetch()} title="连接器清单读取失败（已使用内置候选列表）" />
      )}
      <SourceFormInner
        key="new"
        mode={mode}
        formMode="create"
        latest={null}
        reloadFailed={false}
        connectors={connectors}
        fromSearch={from}
        backTo={backTo}
        onReload={async () => ({ ok: false, error: new Error('新建模式无需重载') })}
      />
    </ShellFrame>
  )
}

function SourceFormInner({
  mode,
  formMode,
  latest,
  reloadFailed,
  connectors,
  fromSearch,
  backTo,
  onReload,
}: {
  mode: DataMode
  formMode: 'create' | 'edit'
  /** 服务端当前最新详情（可能随后台刷新更新）；编辑基线在组件内冻结为 baseline，不随此属性漂移 */
  latest: AdminSourceDetail | null
  reloadFailed: boolean
  connectors: readonly ConnectorCatalogItem[]
  fromSearch: string
  backTo: string
  onReload: () => Promise<ReloadResult>
}) {
  const navigate = useNavigate()
  // 编辑基线在打开时冻结；后台刷新仅更新 latest 用于告警与差异对照，不悄悄漂移 expected_version
  const [baseline, setBaseline] = useState<AdminSourceDetail | null>(() => latest)
  const createMutation = useCreateSettingsSource(mode)
  const editMutation = useEditSettingsSource(mode, baseline?.source_id ?? latest?.source_id ?? '')
  const mutation = formMode === 'edit' ? editMutation : createMutation

  const [draft, setDraft] = useState<SourceDraft>(() => {
    if (latest) return sourceDraftFromDetail(latest, '')
    const first = connectors[0]
    return {
      ...EMPTY_SOURCE_DRAFT,
      connector: first?.connector ?? '',
      access_mode: first?.access_modes[0] ?? '',
      allowed_purposes: first?.default_purpose ? [first.default_purpose] : [],
      config_platform: first?.connector === 'youtube_public_api' ? 'youtube' : '',
    }
  })
  const [submittedOnce, setSubmittedOnce] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [confirmedForVersion, setConfirmedForVersion] = useState<number | null>(null)
  const [reloading, setReloading] = useState(false)
  const [reloadNotice, setReloadNotice] = useState<string | null>(null)
  const [reloadError, setReloadError] = useState<unknown>(null)

  const set = (patch: Partial<SourceDraft>) => setDraft((prev) => ({ ...prev, ...patch }))
  const activeConnector = connectors.find((c) => c.connector === draft.connector) ?? null
  const accessModes = activeConnector?.access_modes ?? (draft.access_mode ? [draft.access_mode] : [])
  const fixedEndpoint = isFixedEndpointMode(draft.connector, draft.access_mode, connectors, baseline)
  const baselinePlatform = typeof baseline?.config?.platform === 'string' ? baseline.config.platform : ''
  const showPlatformConfig = supportsPlatformConfig(draft.connector, connectors, baseline) || Boolean(baselinePlatform)

  const problems = validateSourceDraft(draft, { mode: formMode, initial: baseline, connectors })
  const impact = computeSourceImpact(draft, baseline)

  const saved = formMode === 'edit' && mutation.isSuccess
  const latestVersion = latest?.version ?? baseline?.version ?? 0
  const stale =
    formMode === 'edit' &&
    !saved &&
    baseline !== null &&
    latest !== null &&
    latest.version !== baseline.version
  const hasConflictOrDrift = formMode === 'edit' && !saved && (conflict || stale)
  const saveBlocked = formMode === 'edit' && (hasConflictOrDrift || reloading)
  const discardConfirmed = confirmedForVersion !== null && confirmedForVersion === latestVersion
  const serverDiffs =
    formMode === 'edit' && baseline && latest && latest.version !== baseline.version
      ? diffSourceDetails(baseline, latest)
      : []

  const idempotencyMismatch = mutation.error !== null && isSettingsIdempotencyMismatch(mutation.error)
  const endpointMasked = Boolean(baseline && (baseline.endpoint_masked || baseline.masked_fields.includes('endpoint_or_path')))

  const togglePurpose = (purposeId: string) => {
    setDraft((prev) => ({
      ...prev,
      allowed_purposes: prev.allowed_purposes.includes(purposeId)
        ? prev.allowed_purposes.filter((p) => p !== purposeId)
        : [...prev.allowed_purposes, purposeId],
    }))
  }

  const handleConnectorChange = (nextConnectorId: string) => {
    const spec = connectors.find((c) => c.connector === nextConnectorId)
    set({
      connector: nextConnectorId,
      access_mode: spec?.access_modes[0] ?? '',
      allowed_purposes:
        draft.allowed_purposes.length > 0
          ? draft.allowed_purposes
          : spec?.default_purpose
            ? [spec.default_purpose]
            : [],
      config_platform: nextConnectorId === 'youtube_public_api' ? 'youtube' : '',
    })
  }

  const fetchLatestPreview = async () => {
    setReloading(true)
    setReloadError(null)
    try {
      const res = await onReload()
      if (!res.ok) setReloadError(res.error)
    } finally {
      setReloading(false)
    }
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (saveBlocked || mutation.isPending) return
    setSubmittedOnce(true)
    setReloadNotice(null)
    if (problems.length > 0) return

    const navigateBack = (sourceId: string) => {
      const next = patchSettingsParams(new URLSearchParams(fromSearch), {
        source: sourceId,
        ...(formMode === 'create' ? { created: sourceId, saved: undefined } : { saved: sourceId, created: undefined }),
      })
      void navigate(settingsPath(mode, next.toString()))
    }

    if (formMode === 'create') {
      createMutation.mutate(
        { draft, connectors },
        { onSuccess: (res) => navigateBack(res.data.source.source_id) },
      )
    } else if (baseline) {
      editMutation.mutate(
        { draft, initial: baseline },
        {
          onSuccess: (res) => navigateBack(res.data.source.source_id),
          onError: (err) => {
            if (isSettingsConflict(err)) {
              setConflict(true)
              setConfirmedForVersion(null)
              setReloadNotice(null)
              setReloadError(null)
              void fetchLatestPreview()
            }
          },
        },
      )
    }
  }

  const handleConfirmDiscardAndReload = async () => {
    if (!discardConfirmed || reloading || mutation.isPending) return
    setReloading(true)
    setReloadError(null)
    try {
      const res = await onReload()
      if (!res.ok) {
        setReloadError(res.error)
        return
      }
      const fresh = res.detail
      setBaseline(fresh)
      setDraft(sourceDraftFromDetail(fresh, draft.operator))
      setConflict(false)
      setConfirmedForVersion(null)
      setSubmittedOnce(false)
      mutation.reset()
      setReloadNotice(`已放弃旧草稿并载入服务端最新配置（版本 v${fresh.version}），请基于最新基线重新修改后保存。`)
    } finally {
      setReloading(false)
    }
  }

  return (
    <form className="space-y-4" onSubmit={handleSubmit} noValidate>
      <div className="flex items-start gap-2 rounded-lg border border-border bg-page px-3.5 py-2.5 text-xs text-ink-2">
        <Lock className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
        <p>{SETTINGS_SECURITY_BOUNDARY_NOTE}</p>
      </div>

      {formMode === 'edit' && baseline && (
        <p className="text-xs text-ink-3">
          来源 ID：<span className="font-mono">{baseline.source_id}</span> · 当前编辑基线：版本 v{baseline.version}
          {latest && latest.version !== baseline.version ? `（服务端最新：版本 v${latest.version}）` : ''}
        </p>
      )}

      {hasConflictOrDrift && baseline && (
        <div role="alert" className="space-y-2.5 rounded-lg border border-amber bg-amber-soft p-3.5 text-xs text-amber">
          <p className="font-semibold">
            {conflict
              ? `配置版本冲突（HTTP 409）：该数据源已被更新（编辑基线版本 v${baseline.version}${
                  latest && latest.version !== baseline.version ? `，服务端最新为版本 v${latest.version}` : ''
                }）`
              : `数据源已在后台更新：编辑基线仍锁定为版本 v${baseline.version}，服务端最新为版本 v${latestVersion}`}
          </p>
          <p>
            为防止旧草稿套用新版本覆盖他人修改，已禁止继续提交当前草稿；您已填写的内容仍保留在下方供对照，须显式确认后放弃当前草稿并重载最新配置。
          </p>

          {serverDiffs.length > 0 && (
            <div className="rounded border border-amber/40 bg-white/70 p-2.5 text-ink">
              <div className="font-medium">服务端最新变更（相对编辑基线 v{baseline.version} → v{latestVersion}）：</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-ink-2">
                {serverDiffs.map((d) => (
                  <li key={d.label}>
                    <span className="font-medium text-ink">{d.label}</span>：{d.before} → {d.after}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {(reloadFailed || reloadError !== null) && (
            <div className="rounded border border-brick/40 bg-brick-soft p-2 text-brick">
              最新配置读取失败：当前草稿已完整保留，未执行丢弃重载。请重试读取后再确认重载。
            </div>
          )}

          <label className="flex cursor-pointer items-start gap-2 text-ink">
            <input
              id="source-confirm-discard-reload"
              type="checkbox"
              className="mt-0.5 accent-pine"
              checked={discardConfirmed}
              disabled={reloading || mutation.isPending}
              onChange={(e) => setConfirmedForVersion(e.target.checked ? latestVersion : null)}
            />
            <span>我已核对当前草稿与服务端差异，确认放弃未保存草稿并载入服务端最新配置</span>
          </label>

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={!discardConfirmed || reloading || mutation.isPending}
              onClick={() => void handleConfirmDiscardAndReload()}
            >
              <RefreshCw className="size-3" aria-hidden /> {reloading ? '重载中…' : '确认丢弃草稿并重载最新配置'}
            </Button>
            {(reloadFailed || reloadError !== null || (conflict && !stale)) && (
              <Button
                type="button"
                variant="outline"
                size="xs"
                disabled={reloading || mutation.isPending}
                onClick={() => void fetchLatestPreview()}
              >
                {reloading ? '读取中…' : '重试读取最新配置'}
              </Button>
            )}
          </div>
        </div>
      )}

      {reloadNotice && (
        <div role="status" className="rounded-lg border border-pine bg-pine-soft p-3 text-xs text-pine">
          {reloadNotice}
        </div>
      )}

      <fieldset className="space-y-3 rounded-lg border border-border bg-white p-4">
        <legend className="px-1 text-xs font-semibold text-ink">基本与连接配置</legend>

        <div>
          <label htmlFor="source-operator" className={labelCls}>
            操作人（写入审计记录，必填）<span aria-hidden className="text-brick"> *</span>
          </label>
          <Input
            id="source-operator"
            className="mt-1 max-w-xs"
            maxLength={100}
            value={draft.operator}
            onChange={(e) => set({ operator: e.target.value })}
            placeholder="例如：ops-alice"
          />
        </div>

        <div>
          <label htmlFor="source-name" className={labelCls}>
            数据源名称<span aria-hidden className="text-brick"> *</span>
          </label>
          <Input
            id="source-name"
            className="mt-1"
            maxLength={200}
            value={draft.name}
            onChange={(e) => set({ name: e.target.value })}
            placeholder="例如：英国采购回放样本（路径 A）"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            {formMode === 'edit' ? (
              <>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className={labelCls}>连接器</span>
                  <Badge variant="outline">编辑锁定</Badge>
                </div>
                <div
                  data-locked-field="connector"
                  className="mt-1 flex h-8 items-center rounded-md border border-border bg-page px-2.5 text-sm text-ink-2"
                >
                  {baseline?.connector_label ?? labelOf(CONNECTOR_LABEL, draft.connector)}
                </div>
              </>
            ) : (
              <>
                <label htmlFor="source-connector" className={labelCls}>
                  连接器<span aria-hidden className="text-brick"> *</span>
                </label>
                <select
                  id="source-connector"
                  className={`mt-1 ${selectCls}`}
                  value={draft.connector}
                  onChange={(e) => handleConnectorChange(e.target.value)}
                >
                  <option value="">请选择连接器</option>
                  {connectors.map((c) => (
                    <option key={c.connector} value={c.connector}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>

          <div>
            {formMode === 'edit' ? (
              <>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className={labelCls}>接入方式</span>
                  <Badge variant="outline">编辑锁定</Badge>
                </div>
                <div
                  data-locked-field="access_mode"
                  className="mt-1 flex h-8 items-center rounded-md border border-border bg-page px-2.5 text-sm text-ink-2"
                >
                  {baseline?.access_mode_label ?? labelOf(ACCESS_MODE_LABEL, draft.access_mode)}
                </div>
              </>
            ) : (
              <>
                <label htmlFor="source-access-mode" className={labelCls}>
                  接入方式<span aria-hidden className="text-brick"> *</span>
                </label>
                <select
                  id="source-access-mode"
                  className={`mt-1 ${selectCls}`}
                  value={draft.access_mode}
                  onChange={(e) => set({ access_mode: e.target.value })}
                >
                  <option value="">请选择接入方式</option>
                  {accessModes.map((m) => (
                    <option key={m} value={m}>
                      {labelOf(ACCESS_MODE_LABEL, m)}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>
        </div>

        <div>
          <label htmlFor="source-scope" className={labelCls}>
            数据范围
          </label>
          <Input
            id="source-scope"
            className="mt-1"
            value={draft.data_scope}
            onChange={(e) => set({ data_scope: e.target.value })}
            placeholder="例如：英国公共采购授标与招标公开公告"
          />
        </div>

        <div>
          <label htmlFor="source-description" className={labelCls}>
            用途与来源说明
          </label>
          <textarea
            id="source-description"
            rows={2}
            className={`mt-1 ${textareaCls}`}
            value={draft.description}
            onChange={(e) => set({ description: e.target.value })}
            placeholder="记录来源背景与使用约束（请勿填写密钥或个人隐私）"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="source-rate-limit" className={labelCls}>
              每小时频率上限（1–10000）<span aria-hidden className="text-brick"> *</span>
            </label>
            <Input
              id="source-rate-limit"
              type="number"
              min={1}
              max={10000}
              className="mt-1 max-w-[12rem]"
              value={draft.rate_limit_per_hour ?? ''}
              onChange={(e) =>
                set({ rate_limit_per_hour: e.target.value === '' ? null : Number(e.target.value) })
              }
            />
          </div>
          {showPlatformConfig && (
            <div>
              {formMode === 'edit' ? (
                <>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className={labelCls}>来源平台</span>
                    <Badge variant="outline">编辑锁定</Badge>
                  </div>
                  <div
                    data-locked-field="platform"
                    className="mt-1 flex h-8 items-center rounded-md border border-border bg-page px-2.5 text-sm text-ink-2"
                  >
                    {baselinePlatform || '未指定'}
                  </div>
                </>
              ) : (
                <>
                  <label htmlFor="source-platform-ref" className={labelCls}>
                    来源平台（非密白名单）
                  </label>
                  <select
                    id="source-platform-ref"
                    className={`mt-1 ${selectCls}`}
                    value={draft.config_platform}
                    onChange={(e) => set({ config_platform: e.target.value as SourceDraft['config_platform'] })}
                  >
                    <option value="">未指定</option>
                    <option value="youtube">youtube</option>
                    <option value="tiktok">tiktok</option>
                    <option value="instagram">instagram</option>
                  </select>
                </>
              )}
            </div>
          )}
        </div>

        <div>
          {formMode === 'edit' ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <span className={labelCls}>文件地址 / 安全端点</span>
                {fixedEndpoint ? (
                  <Badge variant="outline">官方锁定端点（不可自定义）</Badge>
                ) : (
                  <Badge variant="outline">编辑锁定（不可修改）</Badge>
                )}
                {endpointMasked && (
                  <Badge className="bg-amber-soft text-amber">脱敏占位（保持不变将保留原配置）</Badge>
                )}
              </div>
              <div
                data-locked-field="endpoint_or_path"
                className="mt-1 break-all rounded-md border border-border bg-page px-2.5 py-1.5 font-mono text-xs text-ink-2"
              >
                {baseline?.endpoint_or_path || '（未配置）'}
              </div>
              <p className="mt-1 text-xs text-ink-3">
                编辑模式锁定连接器、接入方式、来源平台与文件/端点地址，提交时保持原配置不变；如需更换来源身份，请{' '}
                <Link to={sourceNewPath(mode, fromSearch)} className="text-pine underline-offset-2 hover:underline">
                  新建数据源
                </Link>
                。
              </p>
            </>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <label htmlFor="source-endpoint" className={labelCls}>
                  安全端点或允许目录内相对路径引用<span aria-hidden className="text-brick"> *</span>
                </label>
                {fixedEndpoint && <Badge variant="outline">官方锁定端点（不可自定义）</Badge>}
              </div>
              {fixedEndpoint ? (
                <div className="mt-1 rounded-md border border-border bg-page px-2.5 py-1.5 font-mono text-xs text-ink-2">
                  {activeConnector?.official_endpoint ?? '官方固定端点（由服务端锁定）'}
                </div>
              ) : (
                <Input
                  id="source-endpoint"
                  className="mt-1 font-mono text-xs"
                  value={draft.endpoint_or_path}
                  onChange={(e) => set({ endpoint_or_path: e.target.value })}
                  placeholder="fixtures/fts-2026-11-30.json 或官方只读 HTTPS 地址"
                />
              )}
              <p className="mt-1 text-xs text-ink-3">
                仅接收安全端点或允许目录内的相对路径引用；禁止任意本机绝对路径、目录跳转（..）、含凭据 URL 或明文密钥。
              </p>
            </>
          )}
        </div>
      </fieldset>

      <fieldset className="space-y-3 rounded-lg border border-border bg-white p-4">
        <legend className="px-1 text-xs font-semibold text-ink">授权策略与记录引用</legend>

        <div>
          <label htmlFor="source-policy" className={labelCls}>
            授权策略<span aria-hidden className="text-brick"> *</span>
          </label>
          <select
            id="source-policy"
            className={`mt-1 ${selectCls}`}
            value={draft.usage_policy}
            onChange={(e) => set({ usage_policy: e.target.value as UsagePolicy })}
          >
            {USAGE_POLICIES.map((p) => (
              <option key={p} value={p}>
                {labelOf(USAGE_POLICY_LABEL, p)}
              </option>
            ))}
          </select>
          <p className="mt-1 text-xs text-ink-3">
            「禁止用途」或「缺少授权」将在采集请求前自动拦截；标为「已授权」仍需同时具备凭据（若需要）与平台实际验证证据。
          </p>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="source-auth-subject" className={labelCls}>
              授权主体
            </label>
            <Input
              id="source-auth-subject"
              className="mt-1"
              value={draft.auth_subject}
              onChange={(e) => set({ auth_subject: e.target.value })}
              placeholder="例如：Open Government Licence v3.0"
            />
          </div>
          <div>
            <label htmlFor="source-auth-record-ref" className={labelCls}>
              授权记录引用编号（选填）
            </label>
            <Input
              id="source-auth-record-ref"
              className="mt-1"
              value={draft.auth_record_ref}
              onChange={(e) => set({ auth_record_ref: e.target.value })}
              placeholder="例如：AUTH-FTS-2026-01（禁止本机路径或密钥）"
            />
          </div>
        </div>

        <div>
          <label htmlFor="source-auth-note" className={labelCls}>
            授权说明与限制备注
          </label>
          <textarea
            id="source-auth-note"
            rows={2}
            className={`mt-1 ${textareaCls}`}
            value={draft.auth_note}
            onChange={(e) => set({ auth_note: e.target.value })}
            placeholder="记录条款限制、留存期限或核实要求（禁止填入密钥）"
          />
        </div>

        <div>
          <span className={labelCls}>允许用途</span>
          <div className="mt-1.5 grid gap-1.5 sm:grid-cols-2">
            {PURPOSE_OPTIONS.map((opt) => (
              <label
                key={opt.id}
                className="flex cursor-pointer items-center gap-2 rounded border border-border px-2.5 py-1.5 text-xs"
              >
                <input
                  type="checkbox"
                  checked={draft.allowed_purposes.includes(opt.id)}
                  onChange={() => togglePurpose(opt.id)}
                />
                <span>{opt.label}</span>
              </label>
            ))}
          </div>
        </div>
      </fieldset>

      <section
        aria-label="保存前影响范围"
        className={`rounded-lg border p-4 text-xs ${
          impact.severity === 'warning' ? 'border-amber bg-amber-soft text-amber' : 'border-border bg-page text-ink-2'
        }`}
      >
        <div className="flex items-center gap-1.5 font-semibold text-ink">
          {impact.severity === 'warning' && <AlertTriangle className="size-4 text-amber" aria-hidden />}
          <span>保存前影响范围说明</span>
        </div>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {impact.highlights.map((line) => (
            <li key={line}>{line}</li>
          ))}
          <li className="font-medium text-ink">{impact.noSideEffectNote}</li>
        </ul>
        {impact.affectedScouts.length > 0 && (
          <div className="mt-2.5 border-t border-border/60 pt-2">
            <div className="font-medium text-ink">受影响 Scout（{impact.affectedScouts.length}）：</div>
            <ul className="mt-1 flex flex-wrap gap-2">
              {impact.affectedScouts.map((s) => (
                <li key={s.scout_id}>
                  <Link
                    to={scoutFromSettingsPath(s.scout_id, mode, fromSearch)}
                    className="text-pine underline-offset-2 hover:underline"
                  >
                    {s.name}（{statusText(SCOUT_STATUS_LABEL, s.scout_status) ?? s.scout_status}）
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {submittedOnce && problems.length > 0 && (
        <ul role="alert" className="list-disc rounded-lg border border-brick bg-brick-soft px-6 py-2.5 text-xs text-brick">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}

      {mutation.error && !conflict && !isSettingsConflict(mutation.error) && (
        <div>
          <ErrorCard
            error={mutation.error}
            title={isWriteRejected(mutation.error) ? '写入被拒绝' : formMode === 'edit' ? '数据源配置保存失败' : '数据源创建失败'}
          />
          <p className="mt-1 text-xs text-ink-2">
            {isNetworkError(mutation.error)
              ? '网络失败：本次提交是否已落盘未知。当前输入已完整保留，保持内容不变直接重试将复用同一幂等键，不会重复创建。'
              : idempotencyMismatch
                ? '幂等键冲突：请调整表单字段或刷新页面后再提交。'
                : isWriteRejected(mutation.error)
                  ? '当前实例未开放管理写入，已拒绝本次修改；当前输入已保留，不会显示为已保存。'
                  : '服务端未接受本次提交：当前输入已完整保留，请按上方提示修正后再保存。'}
          </p>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2.5">
        <Button type="submit" disabled={mutation.isPending || saveBlocked}>
          {mutation.isPending ? '保存中…' : formMode === 'edit' ? '确认影响并保存修改' : '确认并创建数据源'}
        </Button>
        <Link to={backTo} className={buttonVariants({ variant: 'outline' })}>
          取消并返回
        </Link>
      </div>
    </form>
  )
}
