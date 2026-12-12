// M5 管理商机的详情与动作区：溯源、规则决定、收益假设、验证任务、时间线，以及拖动、键盘入口与详情共用的确认面板。
// 这里只展示服务端给出的记录与可执行动作，不在界面判定业务规则；提交经 useOpportunityAction。
import { RelatedRecords } from '@/components/related-records'
import { useState, type ReactNode, type Ref } from 'react'
import { Link } from 'react-router'
import {
  ACTION_GROUPS,
  ACTION_PARTY,
  ACTION_ROLES,
  ACTION_STATUS,
  DATA_ORIGIN_LABEL,
  NEXT_STEP_LABEL,
  ROLE_LABEL,
  SCREENING_LABEL,
  isConflict,
  statusLabel,
  type DataMode,
  type ManageAction,
  type ManageActionDraft,
  type ManageActionName,
  type ManageOpportunityDetail,
  type ManageTimelineEntry,
  type Status,
} from '@/api'
import { quoteStatusLabel } from '@/api/real-view'
import { displayQuestion, materialSourceLine, type BusinessMaterialView, type VerificationNote } from '@/api'
import { OpportunityProjectRow } from '@/components/opportunity-project-link'
import { VerificationNoteSection, VerifyPrimaryBar } from '@/components/verification-note'
import { useDemoContent, useOpportunityAction } from '@/hooks'
import { withMode } from '@/data-mode'
import { ErrorCard } from '@/components/data-state'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { beijingToIso, formatBeijing } from '@/lib/utils'

const heading = 'mb-2 text-[13px] font-semibold text-ink-2'
const dl = 'grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-[13px]'

function Section({ id, title, note, children }: { id: string; title: string; note?: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id}>
      <h3 id={id} className={heading}>
        {title}
        {note && <span className="font-normal"> {note}</span>}
      </h3>
      {children}
    </section>
  )
}
function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-ink-2">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}
function Unknown() {
  return <span className="italic text-ink-3">未知</span>
}
const text = (value: string | null | undefined) => (value == null || value === '' ? <Unknown /> : value)
const time = (iso: string | null | undefined) => (iso ? formatBeijing(iso) : <Unknown />)
const num = (value: number | null) => (value === null ? <Unknown /> : <span className="tabular-nums">{value}</span>)
const yesNo = (value: boolean | null) => (value === null ? <Unknown /> : value ? '是' : '否')
const KIND_LABEL: Record<ManageTimelineEntry['kind'], string> = { task_opened: '建任务', event: '验证事件', action: '管理操作' }
type AssessmentItem = NonNullable<ManageOpportunityDetail['assessment']['baseline']>

/** Demo 文本：时间线里展开时才读取；内容按纯文本显示，不当 HTML */
function DemoView({ mode, opportunityId, eventId, demo }: { mode: DataMode; opportunityId: string; eventId: string; demo: NonNullable<ManageTimelineEntry['demo']> }) {
  const [open, setOpen] = useState(false)
  const content = useDemoContent(mode, opportunityId, open ? eventId : null)
  if (!demo.openable) {
    return (
      <span className="block text-xs text-ink-3">
        Demo「{demo.title}」不可查看：{demo.problem ?? '未说明原因'}
      </span>
    )
  }
  return (
    <span className="block">
      <Button variant="outline" size="xs" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        {open ? '收起' : '查看'} Demo：{demo.title}
      </Button>
      {open && (
        content.isError ? (
          <ErrorCard error={content.error} onRetry={() => void content.refetch()} title="Demo 读取失败" />
        ) : content.data ? (
          content.data.data.openable ? (
            <pre className="mt-1.5 max-h-64 overflow-auto rounded-md bg-muted p-2.5 font-mono text-xs whitespace-pre-wrap" data-demo-content>
              {content.data.data.content}
            </pre>
          ) : (
            <p className="mt-1 text-xs text-ink-3">无法查看：{content.data.data.problem ?? '未说明原因'}</p>
          )
        ) : (
          <p className="mt-1 text-xs text-ink-2" aria-busy="true">正在读取 Demo…</p>
        )
      )}
    </span>
  )
}

function Assessment({ item }: { item: AssessmentItem }) {
  const m = item.metrics
  return (
    <li className="border-b border-[#e8ebe7] py-2 text-[13px] last:border-0">
      <p className="font-medium">
        {item.scenario_name} <span className="font-normal text-ink-2">· {item.conclusion_label}</span>
      </p>
      <p className="text-xs text-ink-2">
        {item.period} · 模型 {item.model_id} {item.model_version}
        {item.gate.status && ` · 门禁 ${item.gate.status}`}
        {item.gate.reason && `：${item.gate.reason}`}
      </p>
      <dl className={`mt-1 ${dl}`}>
        <Field label="净收益区间">
          {m.modelled && m.net_low !== null && m.net_high !== null ? (
            <span className="tabular-nums">
              {m.net_low} – {m.net_high} {item.currency}（中位 {num(m.net_mid)}）
            </span>
          ) : (
            <Unknown />
          )}
        </Field>
        <Field label="峰值资金占用">{m.modelled ? num(m.peak_cash) : <Unknown />}</Field>
        <Field label="ROI">{m.modelled ? num(m.roi) : <Unknown />}</Field>
        <Field label="人工小时">{m.modelled ? num(m.labor_hours) : <Unknown />}</Field>
        <Field label="可信度">{m.modelled ? text(m.confidence_label) : <Unknown />}</Field>
      </dl>
      {item.missing_items.length > 0 && (
        <p className="mt-1 text-xs text-amber">
          缺失、保留为未知：{item.missing_items.map((miss) => `${miss.label}${miss.next_action ? `（${miss.next_action}）` : ''}`).join('；')}
        </p>
      )}
      {item.inputs.length > 0 && (
        <ul className="mt-1 grid gap-0.5 text-xs text-ink-2">
          {item.inputs.map((input) => (
            <li key={input.key}>
              {input.label}：{input.missing || input.value === null ? <Unknown /> : String(input.value)}
              {' · '}
              {input.basis_label ?? '依据未知'}
              {input.source && ` · ${input.source}`}
            </li>
          ))}
        </ul>
      )}
    </li>
  )
}

/**
 * I4 复验 · 博主线业务首屏：有可信业务资料时按样稿口径展示——来源（平台 · 发布者 + 人读原文）、
 * 当前判断、依据（已知事实）、下一步（当前核查问题 + 核查入口）与首屏核查按钮。
 * 技术 ID、批次与资料清单文件折叠进追溯信息；列表行、详情与核查表单读取同一个问题。
 */
function BusinessMaterialBlock({ mode, material, entityId, requestId = entityId, notes }: {
  mode: DataMode
  material: BusinessMaterialView
  entityId: string
  /** 核查记录提交到哪个商机引用（D1：经归并前的旧引用打开时是地址里的那个）；展示仍用 entityId */
  requestId?: string
  notes: VerificationNote[]
}) {
  const source = materialSourceLine(material.source)
  const question = displayQuestion({ material })
  // 复检：1280×720 视口的核查入口速览条（主按钮 + 问题全文 + 原文主入口）放块顶；
  // 核查区自身不再重复同名触发按钮（hideTrigger），首屏只有一个核查入口
  const [openSignal, setOpenSignal] = useState(0)
  return (
    <section aria-labelledby="bm-block" className="rounded-md border border-pine/40 bg-pine-soft/30 p-3" data-business-block="true">
      <h2 id="bm-block" className="sr-only">业务首屏</h2>
      <VerifyPrimaryBar
        question={question}
        original={material.primary_link}
        onOpen={() => setOpenSignal((s) => s + 1)}
      />
      <dl className="mt-2 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]">
        <Field label="来源">{source.platform}{source.publisher && ` · ${source.publisher}`}</Field>
        {/* 原文主入口在上方速览条；这里不再重复 */}
      </dl>
      <Section id="bm-judgment" title="当前判断">
        <p className="text-[13px]">{material.judgment?.trim() || <Unknown />}</p>
      </Section>
      <Section id="bm-basis" title="依据">
        {material.facts.length === 0 ? (
          <p className="text-[13px] text-ink-2">暂无已登记的已知事实。</p>
        ) : (
          <ul className="list-none pl-0 text-[13px]">
            {material.facts.map((fact, i) => (
              <li key={i} className="mt-0.5 whitespace-normal">
                {fact.text}
                {fact.url && (
                  <a href={fact.url} target="_blank" rel="noopener noreferrer nofollow"
                     className="ml-1 text-pine underline underline-offset-2">查看 ↗</a>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>
      {question && (
        <Section id="bm-next" title="下一步">
          <p className="whitespace-normal text-[13px]">{question}</p>
          {material.question?.links && material.question.links.length > 0 && (
            <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[13px]">
              {material.question.links.map((link) => (
                <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer nofollow"
                   className="text-pine underline underline-offset-2 break-all">
                  {link.label} ↗
                </a>
              ))}
            </p>
          )}
        </Section>
      )}
      {/* 首屏核查入口：与列表读取同一个问题；保存不触发买家确认、阶段变更或统计。
          触发按钮由块顶速览条承担（hideTrigger），保存成功后表单收起、速览条仍在 */}
      <div className="mt-2">
        <VerificationNoteSection
          key={`vn-opportunity-${requestId}`}
          mode={mode}
          kind="opportunity"
          entityId={requestId}
          notes={notes}
          question={question || undefined}
          openSignal={openSignal}
          hideTrigger
        />
      </div>
      <Collapsible>
        <CollapsibleTrigger className="mt-2 rounded text-[13px] font-medium text-pine underline-offset-2 hover:underline focus-visible:outline-pine">
          查看追溯信息
        </CollapsibleTrigger>
        <CollapsibleContent>
          <dl className="mt-2 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-xs">
            <Field label="商机 ID"><span className="break-all">{entityId}</span></Field>
            <Field label="资料出处"><span className="break-all">{material.basis}</span></Field>
            <Field label="业务资料清单">
              <span className="break-all">{material.manifest_file} · sha256 {material.manifest_sha256} · {material.operator} 装载于 {material.recorded_at}</span>
            </Field>
          </dl>
        </CollapsibleContent>
      </Collapsible>
    </section>
  )
}

/** 管理详情：按记录原样展示，缺失的部分写明原因，不补默认值。
 *  requestId 是这次读写所用的商机引用（D1：归并前的旧引用仍能打开，服务端解析到规范商机，详情里的 id 是规范引用）；
 *  展示用 detail.id，核查记录按 requestId 提交，保存后的刷新才落回正在看的那份详情。 */
export function ManageDetail({ mode, detail, requestId = detail.id }: {
  mode: DataMode
  detail: ManageOpportunityDetail
  requestId?: string
}) {
  const { screening, validation, progress, assessment, evidence, decisions } = detail
  const isAssessment = (item: AssessmentItem | null): item is AssessmentItem => item !== null
  const assessments = assessment.status === 'ok' ? [assessment.baseline, ...assessment.scenarios].filter(isAssessment) : []
  return (
    <>
      {mode === 'real' && detail.data_class === 'operational' && <RelatedRecords records={detail.related_records} />}
      {/* I4 复验：有可信业务资料时业务首屏在最前（样稿口径）；技术 ID 与记录区块在其后 */}
      {detail.material && (
        <div className="mb-3">
          <BusinessMaterialBlock mode={mode} material={detail.material} entityId={detail.id} requestId={requestId} notes={detail.notes ?? []} />
        </div>
      )}
      <p className="text-xs text-ink-2">时间均为北京时间。数据类别：{DATA_ORIGIN_LABEL[detail.data_class] ?? detail.data_class}。</p>
      <dl className={dl}>
        <Field label="编号">{detail.id}</Field>
        <Field label="版本">第 {detail.version} 版</Field>
        <Field label="批次">
          {detail.batch_label}（{detail.batch_id}）
          <Link to={{ pathname: `/scouts/${detail.scout_id}`, search: withMode(mode, new URLSearchParams({ run: detail.batch_id }).toString()) }} className="ml-1.5 text-pine underline-offset-2 hover:underline">
            查看采集运行
          </Link>
        </Field>
        <Field label="来源">{text(detail.source)}</Field>
        <Field label="配置版本">{text(detail.config_version)}</Field>
        <Field label="买家">{text(detail.buyer)}</Field>
        <Field label="入池时间">{time(detail.created_at)}</Field>
        <Field label="所属探测">{detail.scouts.map((s) => s.scout_name).join('、') || <Unknown />}</Field>
        <Field label="发现次数">{num(detail.discovery_count)} 次运行条目</Field>
        <Field label="独立证据">{detail.evidence_count} 条</Field>
        <Field label="验证">{validation.state_label} · 任务 {validation.tasks} 项 · 未关闭 {validation.open} 项</Field>
        {/* 项目定位（M7）：已立项时是到项目详情的入口；未立项时说明现在能否启动实施及原因，可以时在此发起 */}
        <OpportunityProjectRow mode={mode} detail={detail} />
        <Field label="摘要">{detail.summary}</Field>
      </dl>

      <Section id="mg-progress" title="进度" note="当前参考，不是冻结批次">
        <dl className={dl}>
          <Field label="观察期">{progress.matured ? '已满' : '未满'} · 至 {time(progress.window_end)}</Field>
          <Field label="已联系">{yesNo(progress.contacted)}</Field>
          <Field label="买家确认">{yesNo(progress.confirmed)}</Field>
          <Field label="报价">{quoteStatusLabel(progress.quote_status) ?? text(progress.quote_status)}{progress.quote_bucket && ` · ${progress.quote_bucket}`}</Field>
        </dl>
      </Section>

      <Section id="mg-screening" title="筛选与规则决定" note="筛选通过不等于买家确认">
        <dl className={dl}>
          <Field label="结果">{SCREENING_LABEL[screening.outcome ?? ''] ?? text(screening.outcome)}</Field>
          <Field label="原因">{text(screening.reason_code)}
            {screening.reason && ` · ${screening.reason}`}</Field>
          <Field label="规则">{text(screening.rule_id)}{screening.rule_version && ` · 版本 ${screening.rule_version}`}</Field>
          <Field label="评估时间">{time(screening.evaluated_at)}</Field>
        </dl>
        {decisions.status === 'missing' || decisions.items.length === 0 ? (
          <p className="mt-2 text-[13px] text-ink-2">没有规则决定记录{decisions.reason && `：${decisions.reason}`}。</p>
        ) : (
          <ol className="mt-2 list-none border-l border-border pl-3.5">
            {decisions.items.map((d, i) => (
              <li key={i} className="relative pb-3 text-[13px] last:pb-0">
                <span className="absolute top-1.5 -left-[17px] size-[7px] rounded-full bg-pine" aria-hidden />
                {SCREENING_LABEL[d.outcome] ?? d.outcome} · 来源 {d.source}
                {d.rule_id && ` · ${d.rule_id}`}
                {d.rule_version && ` · 版本 ${d.rule_version}`}
                {d.config_version && ` · 配置 ${d.config_version}`}
                {d.reason_code && ` · 原因码 ${d.reason_code}`}
                {d.reason && ` · ${d.reason}`}
                <span className="block text-xs text-ink-3">{time(d.recorded_at ?? d.evaluated_at)}</span>
              </li>
            ))}
          </ol>
        )}
      </Section>

      <Section id="mg-assessment" title="收益假设" note="区分实报、历史数据与暂定假设">
        {assessments.length === 0 ? (
          <p className="text-[13px] text-ink-2">暂无收益评估{assessment.reason && `：${assessment.reason}`}。</p>
        ) : (
          <ul>{assessments.map((item) => <Assessment key={item.assessment_id} item={item} />)}</ul>
        )}
      </Section>

      <Section id="mg-tasks" title="验证任务" note="状态由事件推导">
        {detail.tasks.length === 0 ? (
          <p className="text-[13px] text-ink-2">没有验证任务。</p>
        ) : (
          <ul className="grid gap-2">
            {detail.tasks.map((t) => (
              <li key={t.task_id} className="rounded-md border border-border p-2.5 text-[13px]">
                <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                  <span className="font-medium">
                    #{t.task_id} · {t.kind_label}
                  </span>
                  <Badge variant="secondary">{t.state_label}</Badge>
                  <span className="text-xs text-ink-2">{t.status === 'open' ? '未关闭' : '已关闭'} · {t.outcome_label}</span>
                </p>
                <p className="mt-1">{t.question}</p>
                <p className="mt-1 text-xs text-ink-2">
                  负责人 {text(t.owner)} · 期限 {time(t.due_at)}
                  {t.overdue && <span className="text-brick"> · 已逾期</span>}
                  {t.quote_deadline_at && ` · 报价时限 ${t.quote_deadline_hours} 小时（至 ${formatBeijing(t.quote_deadline_at)}）`}
                  {' · '}
                  {DATA_ORIGIN_LABEL[t.source_data_class] ?? t.source_data_class}
                </p>
                {t.payers.length > 0 && <p className="mt-1 text-xs text-ink-2">可充当确认方：{t.payers.join('；')}</p>}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section id="mg-evidence" title="证据" note={`独立 ${detail.evidence_count} 条`}>
        {evidence.status === 'missing' || evidence.items.length === 0 ? (
          <p className="text-[13px] text-ink-2">没有可用的证据记录{evidence.reason && `：${evidence.reason}`}。</p>
        ) : (
          <ul>
            {evidence.items.map((e, i) => (
              <li key={i} className="border-b border-[#e8ebe7] py-2 text-[13px] last:border-0">
                <span className="flex flex-wrap items-center gap-1.5">
                  <Badge variant="outline">{e.source}</Badge>
                  {e.title ?? <Unknown />}
                </span>
                <span className="block text-xs text-ink-3">
                  {e.release_id && `公告 ${e.release_id} · 公告日期 ${e.release_date ?? '未知'} · `}
                  {e.candidate_id && `候选 ${e.candidate_id}${e.buyer_name ? ` · ${e.buyer_name}` : ''} · `}
                  观察时间 {time(e.observed_at)}
                  {e.role && ` · ${e.role}`}
                  {e.lot_ids.length > 0 && ` · 标段 ${e.lot_ids.join('、')}`}
                </span>
                <span className="block text-xs text-ink-3">
                  核对：{e.verified === null ? <Unknown /> : e.verified ? '已核对' : '未核对'}
                  {e.verify_status && ` · ${e.verify_status}`}
                  {e.notice_url && (
                    <>
                      {' · '}
                      {/^https?:\/\//.test(e.notice_url) ? (
                        // 证据原件的公告地址：只由运营人员点击打开，页面不自动请求
                        <a href={e.notice_url} target="_blank" rel="noopener noreferrer" className="text-pine underline-offset-2 hover:underline">
                          公告原件
                        </a>
                      ) : (
                        e.notice_url
                      )}
                    </>
                  )}
                </span>
                {(e.raw_sha256 || e.candidate_sha256 || e.authorization_sha256) && (
                  <span className="block font-mono text-xs break-all text-ink-3">
                    {[e.raw_sha256 && `原件 ${e.raw_sha256}`, e.candidate_sha256 && `候选 ${e.candidate_sha256}`, e.authorization_sha256 && `授权 ${e.authorization_sha256}`]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section id="mg-timeline" title="时间线">
        {detail.timeline.length === 0 ? (
          <p className="text-[13px] text-ink-2">还没有记录。</p>
        ) : (
          <ol className="list-none border-l border-border pl-3.5">
            {detail.timeline.map((t, i) => (
              <li key={i} className="relative pb-3 text-[13px] last:pb-0">
                <span className="absolute top-1.5 -left-[17px] size-[7px] rounded-full bg-pine" aria-hidden />
                <span className="block text-xs text-ink-3">
                  {time(t.at)} · {KIND_LABEL[t.kind]}
                  {t.event_type_label && ` · ${t.event_type_label}`}
                  {t.role_label && ` · ${t.role_label}`}
                  {t.task_id !== null && ` · 任务 #${t.task_id}`}
                </span>
                {t.summary ?? (t.kind === 'task_opened' ? '建立验证任务' : t.action ?? '')}
                {t.organization && <span className="block text-xs text-ink-2">{t.organization}</span>}
                {t.note && <span className="block text-xs text-ink-2">备注：{t.note}</span>}
                {t.evidence_ref && <span className="block text-xs text-ink-2">引用：{t.evidence_ref}</span>}
                {t.reason && t.kind === 'action' && <span className="block text-xs text-ink-2">理由：{t.reason}</span>}
                {t.demo && t.event_id && <DemoView mode={mode} opportunityId={detail.id} eventId={t.event_id} demo={t.demo} />}
              </li>
            ))}
          </ol>
        )}
      </Section>

      {detail.missing.length > 0 && (
        <Section id="mg-missing" title="缺失项">
          <ul className="grid gap-0.5 text-[13px]">
            {detail.missing.map((m) => (
              <li key={m.field}>
                {m.field}：{m.reason}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {detail.metrics_reason && <p className="rounded-md bg-muted px-3 py-2 text-xs text-ink-2">指标口径：{detail.metrics_reason}</p>}
      {/* I4 内部核查记录：与采购线（需求线索）同一存储；不触发买家确认、阶段变更或统计。
          有业务资料时核查区已在业务首屏（避免同一实体出现两张表单） */}
      {!detail.material && (
        <div className="mt-3 border-t border-border pt-3">
          <VerificationNoteSection
            mode={mode}
            kind="opportunity"
            entityId={requestId}
            notes={detail.notes ?? []}
          />
        </div>
      )}
    </>
  )
}

/** 选中的动作：名称加它作用到的任务 */
export interface ActionPick {
  action: ManageActionName
  task_id: number | null
}

/**
 * 动作区：列出服务端给出的可执行动作，不允许的禁用并写明原因。
 * 给了拖放目标时只列能把商机移到该列的动作；分组顺序固定，组内保持服务端顺序（按任务）。
 */
export function ManageActions({
  detail,
  target,
  value,
  onPick,
  containerRef,
}: {
  detail: ManageOpportunityDetail
  target?: Status
  value: ActionPick | null
  onPick: (next: ActionPick) => void
  containerRef?: Ref<HTMLElement>
}) {
  const entries = detail.actions.filter((entry) => target === undefined || ACTION_STATUS[entry.action] === target)
  return (
    <section aria-labelledby="mg-actions" ref={containerRef} tabIndex={-1} className="rounded-md border border-border p-3 focus-visible:outline-pine" data-actions-target={target}>
      <h3 id="mg-actions" className={heading}>
        {target === undefined ? '可执行动作' : `移到「${statusLabel(target, 'real')}」`}
        <span className="font-normal"> 第 {detail.version} 版</span>
      </h3>
      {entries.length === 0 && (
        <p className="text-[13px] text-ink-2">
          {target === undefined ? '这条商机没有可执行的动作。' : `没有动作能把商机移到「${statusLabel(target, 'real')}」。`}
        </p>
      )}
      {ACTION_GROUPS.map((group) => {
        const items = entries.filter((entry) => group.actions.includes(entry.action))
        return (
          items.length > 0 && (
            <div key={group.title} className="mb-2 last:mb-0">
              <p className="mb-1 text-xs font-medium text-ink-3">{group.title}</p>
              <ul className="grid gap-1.5">
                {items.map((entry) => {
                  const active = value?.action === entry.action && value.task_id === entry.task_id
                  return (
                    <li key={`${entry.action}-${entry.task_id}`} className="text-[13px]">
                      <button
                        type="button"
                        disabled={!entry.allowed}
                        aria-pressed={active}
                        onClick={() => onPick({ action: entry.action, task_id: entry.task_id })}
                        className={`rounded-md border px-2.5 py-1 text-left font-medium focus-visible:outline-pine disabled:cursor-not-allowed disabled:text-ink-3 ${
                          active ? 'border-pine bg-pine text-white' : 'border-border bg-white hover:border-pine hover:text-pine disabled:hover:border-border'
                        }`}
                      >
                        {entry.label}
                      </button>
                      <span className="ml-2 text-xs text-ink-2">
                        {ACTION_PARTY[entry.action]}
                        {entry.task_id !== null && ` · 任务 #${entry.task_id}`}
                        {!entry.allowed && ` · ${entry.reason}`}
                      </span>
                    </li>
                  )
                })}
              </ul>
            </div>
          )
        )
      })}
    </section>
  )
}

// ===== 确认面板：拖动、键盘入口与详情动作区共用 =====

type Values = Record<string, string>
interface FieldDef {
  name: string
  label: string
  required?: boolean
  kind?: 'text' | 'number' | 'time' | 'textarea' | 'select'
  options?: { value: string; label: string; disabled?: boolean }[]
  /** 下拉框未选时的占位项：有它才不预选第一项 */
  placeholder?: string
  hint?: string
}

const OPERATOR: FieldDef = { name: 'operator', label: '操作人', required: true }
const EVIDENCE: FieldDef = { name: 'evidence_ref', label: '证据引用', required: true, hint: '回复、邮件或聊天记录的可核对引用' }
const ORGANIZATION: FieldDef = { name: 'organization', label: '确认方', required: true, hint: '须是该任务列出的付款方或博主身份之一' }
const REASON: FieldDef = { name: 'reason', label: '理由' }
const TRAIL: FieldDef[] = [
  { name: 'at', label: '发生时间', kind: 'time', hint: '北京时间；留空按提交时刻' },
  { name: 'by', label: '记录为', hint: '留空同操作人' },
  { name: 'note', label: '备注' },
]
/** 角色：只有一个可登记取值的动作不出现选择，提交时直接带上 */
const role = (action: Exclude<ManageActionName, 'open_task'>, label: string): FieldDef => {
  const roles = ACTION_ROLES[action]
  return roles.length === 1
    ? { name: 'role', label, options: roles.map((value) => ({ value, label: ROLE_LABEL[value] })) }
    : { name: 'role', label, kind: 'select', options: roles.map((value) => ({ value, label: ROLE_LABEL[value] })) }
}
const price: FieldDef[] = [
  { name: 'unit_price', label: '单价', kind: 'number' },
  { name: 'currency', label: '币种', hint: '如 CNY' },
  { name: 'moq', label: '起订量', kind: 'number' },
  { name: 'quantity', label: '数量', kind: 'number' },
  { name: 'quantity_low', label: '数量下限', kind: 'number' },
  { name: 'quantity_high', label: '数量上限', kind: 'number' },
  // 服务端要求带时区的 ISO 8601 时刻，且须晚于报价时刻：与其他时间字段同一选择器
  { name: 'valid_until', label: '有效期至', kind: 'time', hint: '北京时间，须晚于报价时刻' },
  { name: 'delivery_terms', label: '交付条件' },
]

/** 每个动作的表单：只含契约字段；可选字段留空时不发送 */
const FIELDS: Record<ManageActionName, FieldDef[]> = {
  open_task: [
    OPERATOR,
    { name: 'question', label: '要消除的疑问', required: true, kind: 'textarea' },
    { name: 'due_at', label: '期限', required: true, kind: 'time', hint: '北京时间' },
    { name: 'owner', label: '负责人', hint: '留空沿用默认' },
    { ...REASON, hint: '留空取疑问' },
  ],
  buyer_confirmation: [role('buyer_confirmation', '确认角色'), ORGANIZATION, { name: 'spec', label: '确认的规格', required: true }, { name: 'quantity', label: '数量', required: true, kind: 'number' }, EVIDENCE, OPERATOR, ...TRAIL, REASON],
  quote: [role('quote', '报价角色'), { name: 'supplier', label: '供应商', required: true }, { name: 'spec', label: '报价规格', required: true }, EVIDENCE, ...price, OPERATOR, ...TRAIL, REASON],
  advance: [
    role('advance', '推进角色'),
    { ...ORGANIZATION, label: '推进方', hint: '须与买家确认的确认方一致' },
    { name: 'next_step', label: '下一步', required: true, kind: 'select', options: (Object.keys(NEXT_STEP_LABEL) as (keyof typeof NEXT_STEP_LABEL)[]).map((value) => ({ value, label: NEXT_STEP_LABEL[value] })) },
    { name: 'quote_event_id', label: '引用的报价', required: true, kind: 'select', placeholder: '请选择要引用的报价', hint: '能否据此推进由服务端在提交时校验，不能推进时会说明原因' },
    EVIDENCE,
    OPERATOR,
    ...TRAIL,
    REASON,
  ],
  reply: [
    role('reply', '回复角色'),
    EVIDENCE,
    { name: 'organization', label: '组织', hint: '给出时须是该任务列出的付款方或博主身份之一' },
    { name: 'recipient', label: '发给', hint: '运营角色填写时表示运营外联' },
    OPERATOR,
    ...TRAIL,
    REASON,
  ],
  reject: [role('reject', '拒绝角色'), { ...ORGANIZATION, label: '拒绝方' }, { ...REASON, required: true }, EVIDENCE, OPERATOR, ...TRAIL],
  expire: [role('expire', '登记角色'), EVIDENCE, REASON, OPERATOR, ...TRAIL],
  withdraw: [role('withdraw', '登记角色'), { ...REASON, required: true }, EVIDENCE, OPERATOR, ...TRAIL],
  demo: [role('demo', '登记角色'), { name: 'title', label: 'Demo 标题', required: true }, { name: 'content', label: 'Demo 文本', required: true, kind: 'textarea', hint: '纯文本，不解析 HTML' }, EVIDENCE, OPERATOR, ...TRAIL, REASON],
}

/**
 * 本任务内的报价事件，供推进时引用，顺序同时间线。是否有效不在界面判断：选项只给服务端写好的原摘要，
 * 不禁用也不改写；能否据此推进由服务端在提交时校验。
 */
function quoteOptions(detail: ManageOpportunityDetail, taskId: number): { value: string; label: string; disabled?: boolean }[] {
  return detail.timeline
    .filter((t) => t.kind === 'event' && t.event_type === 'quote' && t.task_id === taskId && t.event_id)
    .map((t) => ({ value: t.event_id!, label: t.summary ?? `报价 ${t.event_id}` }))
}

/** 初值：单一取值的角色直接带上；下拉框默认取第一个可用选项，常见情形不必再选。引用哪条报价除外，由填写人选择 */
const defaults = (action: ManageActionName): Values => {
  const values: Values = {}
  for (const field of FIELDS[action]) {
    if (field.name === 'quote_event_id') continue
    const first = field.options?.find((option) => !option.disabled)
    if (first) values[field.name] = first.value
  }
  return values
}

/** 表单值写成契约载荷：数字字段转数值，时间按北京时间换算成 ISO，留空的可选字段不发送 */
function toBody(action: ManageActionName, fields: FieldDef[], values: Values, base: { expected_version: number; task_id?: number; task_kind?: string }): ManageActionDraft {
  const body: Record<string, unknown> = { action, operator: values.operator?.trim(), expected_version: base.expected_version }
  if (base.task_id !== undefined) body.task_id = base.task_id
  if (base.task_kind) body.task_kind = base.task_kind
  for (const field of fields) {
    if (field.name === 'operator') continue
    const raw = values[field.name]?.trim() ?? ''
    if (raw === '') continue
    body[field.name] = field.kind === 'number' ? Number(raw) : field.kind === 'time' ? beijingToIso(raw) : raw
  }
  // 各动作的字段表只含该动作的契约字段，运行时形状由上面的循环保证
  return body as ManageActionDraft
}

const control = 'h-8 w-full rounded-md border border-input bg-transparent px-2.5 text-sm'

/**
 * 确认面板：一次只处理一个动作。不允许的动作只给出原因；允许的先填表再确认提交。
 * 失败时留在面板里给出原因，可直接重试（同一份内容的重送复用幂等键，不会重复登记）；
 * 版本冲突时重新读取详情并提示核对，表单内容保留。onDone 在成功、失败与返回时通知调用方。
 */
export function ActionPanel({
  mode,
  detail,
  requestId = detail.id,
  entry,
  target,
  onClose,
  onDone,
  onReload,
}: {
  mode: DataMode
  detail: ManageOpportunityDetail
  /** 动作提交到哪个商机引用（D1：经归并前的旧引用打开时是地址里的那个）；缺省就是详情的 id */
  requestId?: string
  entry: ManageAction
  /** 拖放目标：有值时说明提交后商机移到哪一列 */
  target?: Status
  onClose: () => void
  /** ok 为成功（列表、计数与详情已刷新）；其余为未成功，拖放的卡片回到原位置 */
  onDone: (result: { ok: boolean; label?: string }) => void
  /** 版本冲突后重新读取详情 */
  onReload: () => Promise<unknown>
}) {
  const action = entry.action
  const submit = useOpportunityAction(mode, requestId)
  const [values, setValues] = useState<Values>(() => defaults(action))
  const [invalid, setInvalid] = useState<string[] | null>(null)
  const [conflict, setConflict] = useState<string | null>(null)
  const [reloading, setReloading] = useState(false)
  const fields = FIELDS[action]
  const task = detail.tasks.find((t) => t.task_id === entry.task_id)
  const options = (field: FieldDef) =>
    field.name === 'quote_event_id' && entry.task_id !== null ? quoteOptions(detail, entry.task_id) : field.options ?? []
  const set = (name: string, value: string) => setValues((prev) => ({ ...prev, [name]: value }))
  const back = () => {
    onDone({ ok: false })
    onClose()
  }
  const confirm = () => {
    const missing = fields.filter((f) => f.required && !values[f.name]?.trim())
    const badNumber = fields.filter((f) => f.kind === 'number' && values[f.name]?.trim() && !Number.isFinite(Number(values[f.name])))
    setInvalid([...missing, ...badNumber].map((f) => f.label))
    if (missing.length > 0 || badNumber.length > 0) return
    submit.mutate(
      toBody(action, fields, values, { expected_version: detail.version, task_id: entry.task_id ?? undefined, task_kind: entry.task_kind ?? undefined }),
      {
        onSuccess: () => {
          onDone({ ok: true, label: entry.label })
          onClose()
        },
        onError: (error) => {
          onDone({ ok: false })
          if (isConflict(error)) {
            setConflict(`商机已被更新，正在重新读取。请核对最新记录后重新提交。`)
            setReloading(true)
            void onReload().finally(() => setReloading(false))
          }
        },
      },
    )
  }

  return (
    <section aria-labelledby="mg-panel" className="rounded-md border border-pine bg-pine-soft/40 p-3" data-action-panel={action}>
      <h3 id="mg-panel" className="text-sm font-semibold">
        {entry.label}
        <span className="ml-2 rounded-full bg-white px-2 py-0.5 text-xs font-normal text-ink-2">{ACTION_PARTY[action]}</span>
      </h3>
      <p className="mt-1 text-xs text-ink-2">
        {target !== undefined && `提交后商机从「${statusLabel(detail.status, 'real')}」移到「${statusLabel(target, 'real')}」。`}
        {entry.task_id !== null && `作用于任务 #${entry.task_id}。`}带当前版本（第 {detail.version} 版）提交。
      </p>
      {!entry.allowed ? (
        <>
          <p role="alert" className="mt-2 text-[13px]">
            这个动作现在不能执行：{entry.reason}
          </p>
          <Button variant="outline" size="sm" className="mt-3" onClick={back}>返回</Button>
        </>
      ) : (
        <form
          className="mt-2 grid gap-2"
          noValidate
          onSubmit={(e) => {
            e.preventDefault()
            confirm()
          }}
        >
          {fields.map((field) => {
            if (field.kind !== 'select' && field.options?.length === 1) return null
            const list = options(field)
            const id = `mg-field-${field.name}`
            return (
              <div key={field.name} className="grid gap-0.5">
                <label htmlFor={id} className="text-xs font-medium text-ink-2">
                  {field.label}
                  {field.required && <span aria-hidden className="text-brick"> *</span>}
                </label>
                {field.kind === 'select' ? (
                  <select id={id} name={field.name} required={field.required} disabled={submit.isPending} value={values[field.name] ?? ''} onChange={(e) => set(field.name, e.target.value)} className={control}>
                      {/* 未选时给出占位项：受控值与显示一致，不会看着像选中了第一条而实际为空 */}
                    {list.length === 0 ? (
                      <option value="">（本任务还没有可引用的报价）</option>
                    ) : (values[field.name] ?? '') === '' && field.placeholder ? (
                      <option value="">{field.placeholder}</option>
                    ) : null}
                    {list.map((option) => (
                      <option key={option.value} value={option.value} disabled={option.disabled}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                ) : field.kind === 'textarea' ? (
                  <textarea id={id} name={field.name} rows={4} required={field.required} disabled={submit.isPending} value={values[field.name] ?? ''} onChange={(e) => set(field.name, e.target.value)} className={`${control} h-auto py-1.5`} />
                ) : (
                  <Input id={id} name={field.name} type={field.kind === 'number' ? 'number' : field.kind === 'time' ? 'datetime-local' : 'text'} required={field.required} disabled={submit.isPending} value={values[field.name] ?? ''} onChange={(e) => set(field.name, e.target.value)} aria-invalid={invalid?.includes(field.label) || undefined} />
                )}
                {invalid?.includes(field.label) && (
                  <p role="alert" className="text-xs text-brick">
                    {field.kind === 'number' ? '请填写数字' : '请填写这一项'}
                  </p>
                )}
                {field.hint && <p className="text-xs text-ink-3">{field.hint}</p>}
                {field.name === 'organization' && task && task.payers.length > 0 && (
                  <p className="text-xs text-ink-2">
                    可直接填入：
                    {task.payers.map((payer) => (
                      <Button key={payer} type="button" variant="outline" size="xs" className="ml-1" disabled={submit.isPending} onClick={() => set('organization', payer)}>
                        {payer}
                      </Button>
                    ))}
                  </p>
                )}
              </div>
            )
          })}
          {conflict && (
            <p role="alert" className="rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">
              {conflict}
              {reloading ? ' 正在读取…' : ` 当前为第 ${detail.version} 版，表单内容已保留。`}
            </p>
          )}
          {submit.isError && !isConflict(submit.error) && (
            <div>
              <ErrorCard error={submit.error} title="提交未成功" />
              <p className="mt-1 text-xs text-ink-2">可以直接再次提交：内容不变时服务端按幂等键返回原记录，不会重复登记。</p>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={submit.isPending}>
              {submit.isPending ? '正在提交…' : target !== undefined ? `确认移到「${statusLabel(target, 'real')}」` : '确认提交'}
            </Button>
            <Button type="button" variant="outline" disabled={submit.isPending} onClick={back}>返回</Button>
          </div>
        </form>
      )}
    </section>
  )
}
