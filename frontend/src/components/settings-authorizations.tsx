// M9 系统设置 · 区块 2：平台授权矩阵（对齐 M9-A PlatformAuthOverview 契约）。
// 严格区分「授权记录」「凭据配置」「平台实际验证」三项状态，缺证据显示未知或待授权，不得视为已通；
// 对未授权或候选平台给出原因与下一步，不新增登录、第三方 OAuth 授权流程或明文密钥输入。
import { ExternalLink, Lock } from 'lucide-react'
import {
  CREDENTIAL_STATUS_LABEL,
  PLATFORM_AUTH_STATUS_LABEL,
  SETTINGS_SECURITY_BOUNDARY_NOTE,
  VERIFICATION_STATUS_LABEL,
  labelOf,
  type PlatformAuthOverview,
} from '@/api'
import { EmptyCard } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'

function authBadge(status: string): string {
  if (status === 'authorized') return 'bg-pine-soft text-pine'
  if (status === 'forbidden') return 'bg-brick-soft text-brick'
  return 'bg-amber-soft text-amber'
}

function credBadge(status: string): string {
  if (status === 'configured' || status === 'not_required') return 'bg-muted text-ink-2'
  return 'bg-amber-soft text-amber'
}

function verifyBadge(status: string): string {
  if (status === 'verified_historical') return 'bg-pine-soft text-pine'
  if (status === 'local_verified') return 'bg-slate-soft text-slate'
  if (status === 'blocked' || status === 'last_run_failed') return 'bg-brick-soft text-brick'
  return 'bg-amber-soft text-amber'
}

export function SettingsAuthorizationsSection({
  platforms,
  onSelectSource,
}: {
  platforms: readonly PlatformAuthOverview[]
  onSelectSource: (sourceId: string) => void
}) {
  return (
    <section id="section-authorizations" aria-labelledby="heading-authorizations" className="scroll-mt-16">
      <div>
        <h2 id="heading-authorizations" className="text-base font-semibold tracking-tight">
          平台授权与合规边界
        </h2>
        <p className="mt-0.5 text-xs text-ink-2">
          授权记录、服务端凭据配置与平台实际验证三项分开核对；缺少验证证据一律显示未知或待授权，不视为已通。
        </p>
      </div>

      <div className="mt-2.5 flex items-start gap-2 rounded-lg border border-border bg-page px-3.5 py-2.5 text-xs text-ink-2">
        <Lock className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
        <p>{SETTINGS_SECURITY_BOUNDARY_NOTE}</p>
      </div>

      {platforms.length === 0 ? (
        <div className="mt-3">
          <EmptyCard title="暂无平台授权记录">服务端未返回平台授权概览。</EmptyCard>
        </div>
      ) : (
        <>
          <div className="mt-3 hidden overflow-x-auto rounded-lg border border-border bg-white md:block">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-border bg-page text-xs text-ink-2">
                <tr>
                  <th className="px-3 py-2 font-medium">平台与数据内容</th>
                  <th className="px-3 py-2 font-medium">1. 授权记录</th>
                  <th className="px-3 py-2 font-medium">2. 凭据配置</th>
                  <th className="px-3 py-2 font-medium">3. 平台实际验证</th>
                  <th className="px-3 py-2 font-medium">下一步与来源</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border text-xs">
                {platforms.map((item) => (
                  <tr key={item.platform_id} className="align-top">
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-sm font-medium text-ink">{item.name}</span>
                        <Badge variant="outline">{item.integration_status === 'candidate' ? '候选平台' : '已接入'}</Badge>
                      </div>
                      <div className="mt-0.5 text-ink-2">{item.data_content}</div>
                      <div className="mt-0.5 text-ink-3">关联来源 {item.source_count} 个</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge className={authBadge(item.authorization_status)}>
                        {labelOf(PLATFORM_AUTH_STATUS_LABEL, item.authorization_status)}
                      </Badge>
                      <p className="mt-1 text-ink-2">{item.authorization_summary}</p>
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge className={credBadge(item.credential_status)}>
                        {labelOf(CREDENTIAL_STATUS_LABEL, item.credential_status)}
                      </Badge>
                      <p className="mt-1 text-ink-2">{item.credential_summary}</p>
                    </td>
                    <td className="px-3 py-2.5">
                      <Badge className={verifyBadge(item.verification_status)}>
                        {labelOf(VERIFICATION_STATUS_LABEL, item.verification_status)}
                      </Badge>
                      <p className="mt-1 text-ink-2">{item.verification_summary}</p>
                    </td>
                    <td className="px-3 py-2.5">
                      {item.next_step ? (
                        <p className="text-ink-2">下一步：{item.next_step}</p>
                      ) : (
                        <p className="text-ink-3">无额外待办</p>
                      )}
                      <div className="mt-1.5 flex flex-wrap items-center gap-2">
                        {item.source_ids.map((sid) => (
                          <Button key={sid} variant="outline" size="xs" onClick={() => onSelectSource(sid)}>
                            查看来源 {sid}
                          </Button>
                        ))}
                        {item.doc_url && (
                          <a
                            href={item.doc_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-pine underline-offset-2 hover:underline"
                          >
                            官方文档 <ExternalLink className="size-3" aria-hidden />
                            <span className="sr-only">（在新标签页打开）</span>
                          </a>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-3 grid gap-2.5 md:hidden" data-narrow="authorizations-cards">
            {platforms.map((item) => (
              <article key={item.platform_id} className="rounded-lg border border-border bg-white p-3.5 text-xs">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-sm font-semibold text-ink">{item.name}</span>
                  <Badge variant="outline">{item.integration_status === 'candidate' ? '候选平台' : '已接入'}</Badge>
                </div>
                <p className="mt-0.5 text-ink-2">{item.data_content}</p>
                <div className="mt-2 flex flex-wrap gap-1">
                  <Badge className={authBadge(item.authorization_status)}>
                    记录：{labelOf(PLATFORM_AUTH_STATUS_LABEL, item.authorization_status)}
                  </Badge>
                  <Badge className={credBadge(item.credential_status)}>
                    凭据：{labelOf(CREDENTIAL_STATUS_LABEL, item.credential_status)}
                  </Badge>
                  <Badge className={verifyBadge(item.verification_status)}>
                    验证：{labelOf(VERIFICATION_STATUS_LABEL, item.verification_status)}
                  </Badge>
                </div>
                <p className="mt-1.5 text-ink-2">{item.authorization_summary}</p>
                <p className="mt-0.5 text-ink-2">{item.verification_summary}</p>
                {item.next_step && <p className="mt-1 text-amber">下一步：{item.next_step}</p>}
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {item.source_ids.map((sid) => (
                    <Button key={sid} variant="outline" size="xs" onClick={() => onSelectSource(sid)}>
                      查看来源 {sid}
                    </Button>
                  ))}
                  {item.doc_url && (
                    <a
                      href={item.doc_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 text-pine underline-offset-2 hover:underline"
                    >
                      官方文档 <ExternalLink className="size-3" aria-hidden />
                    </a>
                  )}
                </div>
              </article>
            ))}
          </div>
        </>
      )}
    </section>
  )
}
