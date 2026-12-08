// M9 系统设置 · 区块 4：系统健康与运行边界（对齐 M9-A SettingsHealthBlock 与 /api/v1/health）。
// 严格区分「服务存活」「数据新鲜度」「外部平台探测（无证据不推断在线）」「工作台读写边界与异常」。
import { ExternalLink, RefreshCw } from 'lucide-react'
import {
  DATA_FRESHNESS_LABEL,
  SCHEDULER_STATE_LABEL,
  SERVICE_STATUS_LABEL,
  TRANSPORT,
  labelOf,
  type DataMode,
  type SettingsHealthBlock,
  type SettingsSchedulerLoop,
} from '@/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { useHealth, useLegacyUrl, type SettingsAccess } from '@/hooks'
import { formatBeijing } from '@/lib/utils'

function modeLabel(mode: DataMode, access: SettingsAccess): string {
  if (mode === 'demo') return '演示模式（隔离）'
  if (access.kind === 'unconfigured') return '未配置（示例构建）'
  if (access.kind === 'unwired') return '未接入设置客户端'
  if (access.kind === 'readonly') return '只读模式（管理未开放）'
  if (access.kind === 'writable') return access.origin === 'replay' ? '可写 · 回放工作台（隔离测试）' : '可写 · 管理工作台'
  if (access.kind === 'failed') return '能力探测失败'
  return '能力探测中'
}

export function SettingsHealthSection({
  mode,
  access,
  summaryHealth,
  schedulerLoop,
  asOf,
}: {
  mode: DataMode
  access: SettingsAccess
  summaryHealth: SettingsHealthBlock | null
  schedulerLoop: SettingsSchedulerLoop | null
  asOf: string | null
}) {
  const health = useHealth()
  const legacy = useLegacyUrl()
  const legacyUrl = summaryHealth?.service.legacy_url ?? legacy.url

  // 服务存活以真实 /api/v1/health 探测为准；mock 构建或探测失败/未返回均不推断在线
  let liveStatusText: string
  let liveStatusClass = 'bg-muted text-ink-2'
  if (TRANSPORT === 'mock') {
    liveStatusText = '未知（示例数据构建，未连接本机 API）'
    liveStatusClass = 'bg-amber-soft text-amber'
  } else if (health.isError) {
    liveStatusText = '探测失败（不可推断在线）'
    liveStatusClass = 'bg-brick-soft text-brick'
  } else if (health.data) {
    liveStatusText = `${labelOf(SERVICE_STATUS_LABEL, health.data.status)} · ${health.data.version}`
    liveStatusClass = health.data.status === 'ok' ? 'bg-pine-soft text-pine' : 'bg-amber-soft text-amber'
  } else {
    liveStatusText = '检测中（无存活证据）'
  }

  const schedulerState = schedulerLoop?.state ?? access.capability?.scheduler?.state ?? 'unknown'
  const schedulerAutomatic = schedulerLoop?.automatic ?? access.capability?.scheduler?.automatic ?? null
  const schedulerTickAt = schedulerLoop?.last_tick_at ?? access.capability?.scheduler?.last_tick_at ?? null
  const schedulerError = schedulerLoop?.last_error ?? access.capability?.scheduler?.last_error ?? null

  return (
    <section id="section-health" aria-labelledby="heading-health" className="scroll-mt-16">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="heading-health" className="text-base font-semibold tracking-tight">
            系统健康与运行边界
          </h2>
          <p className="mt-0.5 text-xs text-ink-2">
            服务存活、数据新鲜度、外部平台证据与调度器状态分开核验；无证据时不推断在线，查看或保存设置均不触发外联或历史重算。
          </p>
        </div>
        {TRANSPORT === 'live' && (
          <Button variant="outline" size="xs" onClick={() => void health.refetch()}>
            <RefreshCw className="size-3" aria-hidden /> 重新检测 /health
          </Button>
        )}
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <article className="rounded-lg border border-border bg-white p-3.5 text-xs">
          <div className="text-ink-3">1. 服务存活（/api/v1/health）</div>
          <div className="mt-1.5">
            <Badge className={liveStatusClass}>{liveStatusText}</Badge>
          </div>
          <p className="mt-2 text-ink-2">
            摘要回报：{summaryHealth ? `${labelOf(SERVICE_STATUS_LABEL, summaryHealth.service.api_status)} · ${summaryHealth.service.api_version}` : '未读取'}
          </p>
          {summaryHealth && (
            <>
              <p className="mt-0.5 text-ink-3">旧工作台存活：{summaryHealth.service.legacy_status}（{summaryHealth.service.legacy_note}）</p>
              <p className="mt-0.5 text-ink-3">检查时点：{formatBeijing(summaryHealth.service.checked_at)} 北京时间</p>
            </>
          )}
        </article>

        <article className="rounded-lg border border-border bg-white p-3.5 text-xs">
          <div className="text-ink-3">2. 数据新鲜度</div>
          <div className="mt-1.5">
            <Badge variant="outline">
              {summaryHealth ? labelOf(DATA_FRESHNESS_LABEL, summaryHealth.data_freshness.status) : '未知（无摘要证据）'}
            </Badge>
          </div>
          <p className="mt-2 text-ink-2">
            最近成功采集：
            {summaryHealth?.data_freshness.latest_succeeded_collection_at
              ? `${formatBeijing(summaryHealth.data_freshness.latest_succeeded_collection_at)} 北京时间`
              : '暂无记录'}
          </p>
          <p className="mt-0.5 text-ink-2">
            最近来源变更：
            {summaryHealth?.data_freshness.latest_source_updated_at
              ? `${formatBeijing(summaryHealth.data_freshness.latest_source_updated_at)} 北京时间`
              : '暂无记录'}
          </p>
          {summaryHealth?.data_freshness.note && <p className="mt-1 text-ink-3">{summaryHealth.data_freshness.note}</p>}
        </article>

        <article className="rounded-lg border border-border bg-white p-3.5 text-xs">
          <div className="text-ink-3">3. 外部平台与调度器</div>
          <div className="mt-1.5 flex flex-wrap gap-1">
            <Badge variant={schedulerState === 'running' ? 'secondary' : 'outline'}>
              {labelOf(SCHEDULER_STATE_LABEL, schedulerState)}
            </Badge>
            {summaryHealth && (
              <Badge variant="outline">
                {summaryHealth.external_platforms.live_probe_performed ? '已执行在线探测' : '未发外联探测'}
              </Badge>
            )}
          </div>
          <p className="mt-2 text-ink-2">
            自动触发：{schedulerAutomatic === null ? '未知' : schedulerAutomatic ? '已启用' : '未启用'}
            {schedulerTickAt ? ` · 上次 tick ${formatBeijing(schedulerTickAt)}` : ''}
          </p>
          {summaryHealth && (
            <p className="mt-0.5 text-ink-2">
              平台验证证据：有真实证据 {summaryHealth.external_platforms.sources_with_live_evidence} / 未知{' '}
              {summaryHealth.external_platforms.sources_unknown_verification}
            </p>
          )}
          {summaryHealth?.external_platforms.note && (
            <p className="mt-1 text-ink-3">{summaryHealth.external_platforms.note}</p>
          )}
          {schedulerError && <p className="mt-1 text-brick">调度异常：{schedulerError}</p>}
        </article>

        <article className="rounded-lg border border-border bg-white p-3.5 text-xs">
          <div className="text-ink-3">4. 工作台边界与旧工作台</div>
          <div className="mt-1.5">
            <Badge variant={access.writable ? 'secondary' : 'outline'}>{modeLabel(mode, access)}</Badge>
          </div>
          <p className="mt-2 text-ink-2">
            摘要时点：{asOf ? `${formatBeijing(asOf)} 北京时间` : '未读取'}
          </p>
          {summaryHealth && (
            <p className="mt-0.5 text-ink-2">
              写锁：{summaryHealth.workbench.writer_lock_held ? '已持有' : '未持有'} · 冻结批次{' '}
              {summaryHealth.workbench.real_frozen_configured ? `${summaryHealth.workbench.real_frozen_batch_count} 批` : '未挂载'}
            </p>
          )}
          <div className="mt-2">
            {legacyUrl ? (
              <a
                href={legacyUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-pine underline-offset-2 hover:underline"
              >
                前往旧工作台 <ExternalLink className="size-3" aria-hidden />
                <span className="sr-only">（在新标签页打开）</span>
              </a>
            ) : (
              <span className="text-ink-3">{legacy.error ? '旧工作台地址暂时无法获取' : '正在获取旧工作台地址…'}</span>
            )}
          </div>
        </article>
      </div>

      {summaryHealth && summaryHealth.anomalies.items.length > 0 && (
        <div className="mt-3 rounded-lg border border-border bg-white p-3.5 text-xs">
          <div className="font-semibold text-ink">
            近期系统与运行异常（{summaryHealth.anomalies.total_anomalies}）
          </div>
          <ul className="mt-2 space-y-1">
            {summaryHealth.anomalies.items.map((item, idx) => (
              <li
                key={`${item.code}-${idx}`}
                className={item.severity === 'error' ? 'text-brick' : 'text-amber'}
              >
                [{item.target_kind}{item.target_id ? `:${item.target_id}` : ''}] {item.message}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
