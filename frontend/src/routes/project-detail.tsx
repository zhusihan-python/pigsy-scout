// M7 项目详情：来源商机、配置版本、门槛、当前要求、可用动作、收益对比与历史。
// 这里只展示服务端给出的记录、门槛与可执行动作，不在界面判定业务规则；提交经 useProjectAction。
import { useState, type ReactNode } from 'react'
import { Link, useParams, useSearchParams } from 'react-router'
import { CircleCheck, CircleX } from 'lucide-react'
import {
  ACCEPTANCE_LABEL,
  ACTION_STAGE,
  ACTUALS_NOTE,
  ApiError,
  DATA_ORIGIN_LABEL,
  EVENT_LABEL,
  LIST_PARAM,
  OPP_PARAM,
  PATH_LABEL,
  PROJECT_MANAGE_NOTE,
  PROJECT_READONLY_NOTE,
  STAGE_LABEL,
  SCOPE_LABEL,
  contextParam,
  deltaText,
  eventNote,
  metricOf,
  money,
  opportunityPath,
  projectsPath,
  stageLabel,
  type ProjectActionName,
  type ProjectDetail,
  type ProjectRequirements,
  type RequirementStage,
} from '@/api'
import { formatBeijing } from '@/lib/utils'
import { useProjectAccess, useProjectDetail } from '@/hooks'
import { useDataMode } from '@/data-mode'
import { useReportMeta } from '@/meta-context'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { ProjectActionForm, ProjectActualsForm, type ReloadState } from '@/components/project-action-form'
import { Button } from '@/components/ui/button'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { StageBadge } from './projects'

const heading = 'mb-2 text-[13px] font-semibold text-ink-2'
const dl = 'grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-[13px]'
const link = 'rounded text-pine underline-offset-2 hover:underline focus-visible:outline-pine'

function Section({ id, title, note, children }: { id: string; title: string; note?: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="mt-5">
      <h2 id={id} className={heading}>{title}</h2>
      {note && <p className="mb-2 text-xs text-ink-2">{note}</p>}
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

const Unknown = () => <span className="italic text-ink-3">未知</span>
/** 空串与 null 都是「没有记录」，显示未知；确认无此项由服务端记 0，照常显示 */
const text = (value: string | null | undefined) => (value == null || value === '' ? <Unknown /> : value)
const pathName = (pathType: string | null) =>
  pathType === null ? '未知' : ((PATH_LABEL as Record<string, string>)[pathType]?.split(' · ')[0] ?? pathType)
const stageName = (stage: string) => (STAGE_LABEL as Record<string, string>)[stage] ?? stage

/** 三个阶段的要求在详情 requirements 里的键 */
const STAGES = ['implementation', 'delivery', 'maintenance'] as const satisfies readonly RequirementStage[]
const STAGE_NOTE: Record<RequirementStage, string> = { implementation: '启动实施', delivery: '记录交付', maintenance: '进入维护' }
/** 现在要看哪个阶段的要求：实施中看记录交付要交什么，已交付看进入维护要交什么；维护中与已完结没有进一步的要求 */
const NEXT: Partial<Record<ProjectDetail['stage'], RequirementStage>> = { implementation: 'delivery', delivered: 'maintenance' }

/** 净收益区间：任一端未知时整体未知 */
function rangeText(summary: { [key: string]: unknown } | null, low: string, high: string, currency: string | null): string {
  const from = metricOf(summary, low)
  const to = metricOf(summary, high)
  return from === null || to === null ? '未知' : `${money(from, currency ?? '')} ~ ${money(to, currency ?? '')}`
}

export function ProjectDetailPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const mode = useDataMode()
  const access = useProjectAccess(mode)
  const detail = useProjectDetail(mode, id, access.readable)
  useReportMeta(detail.data?.meta, detail.isError, access.origin, !access.readable && !access.failed)

  /** 返回用的上下文：来自商机详情时回到该商机；项目列表条件在两处往返都带着 */
  const list = contextParam(params, LIST_PARAM)
  const opp = contextParam(params, OPP_PARAM)
  const [notice, setNotice] = useState<string | null>(null)
  const project = detail.data?.data
  /** 打开的动作及打开时的项目记录 */
  const [picked, setPicked] = useState<{ action: ProjectActionName; data: ProjectDetail | undefined } | null>(null)
  // 提交后项目可能已换阶段：项目记录更新后动作不再可用时收起面板，动作清单以服务端为准
  if (picked !== null && project !== undefined && picked.data !== project && !project.available_actions.some((view) => view.action === picked.action && view.allowed)) {
    setPicked(null)
  }
  const open = picked?.action ?? null
  const opened = project?.available_actions.find((view) => view.action === open && view.allowed)
  const close = (message: string) => {
    setPicked(null)
    setNotice(message || null)
  }

  const back = opp ? { label: '返回商机', to: opportunityPath(mode, opp, list) } : { label: '返回项目列表', to: projectsPath(mode, list) }

  if (!access.readable) {
    return (
      <>
        <h1 className="text-[22px] font-semibold tracking-tight">项目详情</h1>
        <div className="mt-3">
          {access.settling ? (
            <p className="text-[13px] text-ink-2" aria-busy="true">正在确认管理能力…</p>
          ) : access.failed ? (
            <ErrorCard error={access.error} onRetry={access.retry} title="管理能力读取失败：未读取项目详情" />
          ) : (
            <div role="note" data-readonly="true" className="max-w-xl rounded-lg border border-border bg-white p-4 text-sm">
              <p>{access.note ?? PROJECT_READONLY_NOTE}{access.reason && ` 服务端原因：${access.reason}`}</p>
            </div>
          )}
        </div>
        <p className="mt-3 text-[13px]"><Link to={projectsPath(mode, list)} className={link}>返回项目列表</Link></p>
      </>
    )
  }

  if (project === undefined && detail.isError) {
    const missing = detail.error instanceof ApiError && detail.error.status === 404
    return (
      <>
        <h1 className="text-[22px] font-semibold tracking-tight">项目详情</h1>
        <div className="mt-3">
          {missing ? (
            <EmptyCard title="找不到该项目" action={<Button variant="outline" size="sm" nativeButton={false} render={<Link to={back.to} />}>{back.label}</Button>}>
              该项目不存在、不属于当前工作台，或商机尚未启动实施，没有可显示的记录。
            </EmptyCard>
          ) : (
            <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="项目详情加载失败" />
          )}
        </div>
      </>
    )
  }

  if (project === undefined) {
    return (
      <>
        <h1 className="text-[22px] font-semibold tracking-tight">项目详情</h1>
        <div aria-busy="true" aria-live="polite" className="mt-3 max-w-2xl rounded-lg border border-border bg-white p-4">
          <span className="sr-only">正在加载项目详情</span>
          <div className="h-5 w-1/2 rounded bg-muted/60" aria-hidden />
          <div className="mt-3 h-4 w-1/3 rounded bg-muted/60" aria-hidden />
          <div className="mt-1 h-4 w-2/3 rounded bg-muted/60" aria-hidden />
        </div>
      </>
    )
  }

  const { available_actions: actions, baseline, config, requirements, history, actuals, comparison } = project
  const currency = baseline.currency
  const summary = baseline.summary_metrics
  const next = NEXT[project.stage]
  const nextRequirements = next ? requirements[next] : undefined
  const reload: ReloadState = { dataUpdatedAt: detail.dataUpdatedAt, isError: detail.isError, isFetching: detail.isFetching, refetch: () => void detail.refetch() }
  /** 动作对应的阶段要求：自定义交接字段从这里来；不带 field_values 的动作为 null */
  const requirementFor = (action: ProjectActionName): ProjectRequirements | null => {
    const stage = ACTION_STAGE[action as keyof typeof ACTION_STAGE]
    return stage ? (requirements[stage] ?? null) : null
  }
  const gateIcon = (met: boolean) =>
    met ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-pine" aria-hidden /> : <CircleX className="mt-0.5 size-4 shrink-0 text-brick" aria-hidden />

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h1 className="text-[22px] font-semibold tracking-tight">{project.title || '（商机已不在商机中心）'}</h1>
        <StageBadge stage={project.stage} />
      </div>
      <p className="mt-1 flex flex-wrap gap-x-3 text-[13px]">
        <Link to={back.to} className={link}>{back.label}</Link>
        {opp && <Link to={projectsPath(mode, list)} className={link}>项目列表</Link>}
      </p>

      {/* 刷新失败：保留上一次读到的记录与已打开的表单，不换成整页错误 */}
      {detail.isError && (
        <div className="mt-3">
          <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="项目详情刷新失败：以下显示的是上一次读到的记录" />
        </div>
      )}

      <p className="mt-3 text-xs text-ink-2">时间均为北京时间。</p>
      <dl className={dl}>
        <Field label="编号">{project.id}</Field>
        <Field label="版本">第 {project.version} 版</Field>
        <Field label="阶段">{stageLabel(project.stage)}</Field>
        <Field label="来源商机">
          {project.opportunity ? (
            <Link
              to={opportunityPath(mode, opp ?? new URLSearchParams({ selected: project.opportunity.opportunity_id }).toString(), list)}
              aria-label={`查看商机 ${project.opportunity.title}`}
              className={link}
            >
              {project.opportunity.title || '（商机已不在商机中心）'}
            </Link>
          ) : (
            text(project.opportunity_id)
          )}
        </Field>
        <Field label="路径">{pathName(project.path_type)}</Field>
        <Field label="数据性质">{DATA_ORIGIN_LABEL[project.data_class] ?? project.data_class}</Field>
        <Field label="配置版本"><span className="font-mono text-xs">{project.version_id}</span></Field>
        <Field label="实施负责人">{project.owner}</Field>
        <Field label="实施范围">{project.confirmed_scope}</Field>
        <Field label="计划交付日">{project.planned_delivery_date}</Field>
        <Field label="实际交付日">{text(project.actual_delivery_date)}</Field>
        <Field label="验收结果">
          {project.acceptance_result ? `${ACCEPTANCE_LABEL[project.acceptance_result]}${project.acceptance_note ? ` · ${project.acceptance_note}` : ''}` : <Unknown />}
        </Field>
        <Field label="返工轮次">{project.rework_round} 次</Field>
        <Field label="维护责任人">{text(project.maintenance_owner)}</Field>
        <Field label="下次跟进">{project.next_followup_at ? formatBeijing(project.next_followup_at) : <Unknown />}</Field>
        <Field label="服务备注">{text(project.service_note)}</Field>
        <Field label="启动 / 交付">{[project.started_by, project.delivered_by].filter(Boolean).join(' / ') || <Unknown />}</Field>
        <Field label="更新时间">{formatBeijing(project.updated_at)}</Field>
      </dl>

      <Section id="pd-gates" title="门槛" note="进入条件来自立项时冻结的配置版本；下一步能否推进以服务端判定的可用动作为准">
        <ul className="grid gap-1.5 text-[13px]">
          <li data-gate="baseline" data-met={baseline.integrity_ok ? 'true' : 'false'} className="flex gap-2">
            {gateIcon(baseline.integrity_ok)}
            <span>
              <span className="font-medium">实施基准（立项时冻结的估算）</span>
              <span className="text-ink-2">{baseline.integrity_ok ? ' 指纹一致' : ' 指纹已不一致：服务端拒绝登记实际收支'}</span>
            </span>
          </li>
          {STAGES.map((stage) => {
            const condition = config[`${stage}_entry_condition`]
            return (
              <li key={stage} data-gate={`condition-${stage}`} data-next={next === stage ? 'true' : undefined} className="flex gap-2">
                <span className="mt-0.5 size-4 shrink-0" aria-hidden />
                <span>
                  <span className="font-medium">{STAGE_NOTE[stage]}的进入条件</span>
                  <span className="text-ink-2">{condition ? ` ${condition}` : ' 未配置'}</span>
                  {next === stage && <span className="ml-1.5 rounded bg-pine-soft px-1.5 text-xs text-pine">下一步</span>}
                </span>
              </li>
            )
          })}
        </ul>
      </Section>

      <Section
        id="pd-requirements"
        title="当前要求"
        note={nextRequirements ? `${STAGE_NOTE[next!]}时要交的字段，来自立项时冻结的配置版本` : '当前阶段没有进一步的要求'}
      >
        {nextRequirements && (
          <>
            <p className="text-[13px]">{nextRequirements.entry_condition || '没有登记进入条件。'}</p>
            {nextRequirements.fields.length === 0 ? (
              <p className="mt-1 text-[13px] text-ink-2">没有要求的字段。</p>
            ) : (
              <ul className="mt-1 grid gap-1 text-[13px]">
                {nextRequirements.fields.map((field) => (
                  <li key={field.name}>
                    {field.name}
                    <span className="ml-1.5 text-ink-2">{field.requirement}</span>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-1 text-[13px] text-ink-2">下一阶段：{nextRequirements.next_stage ? stageName(nextRequirements.next_stage) : '没有登记'}</p>
          </>
        )}
      </Section>

      <Section id="pd-actions" title="可用动作">
        {!access.writable ? (
          <p role="note" data-readonly="true" className="text-[13px]">
            {PROJECT_READONLY_NOTE}{access.reason && ` 服务端原因：${access.reason}`}
          </p>
        ) : (
          <>
            <p className="mb-2 text-xs text-ink-2">{PROJECT_MANAGE_NOTE}</p>
            {notice && <p role="status" className="mb-2 text-[13px] text-pine">{notice}</p>}
            <ul className="grid gap-1.5 text-[13px]">
              {actions.map((view) => (
                <li key={view.action} data-available={view.allowed ? 'true' : 'false'} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  {view.allowed ? (
                    <Button
                      variant="outline"
                      size="sm"
                      aria-expanded={open === view.action}
                      onClick={() => {
                        setNotice(null)
                        setPicked(open === view.action ? null : { action: view.action, data: project })
                      }}
                    >
                      {view.label}
                    </Button>
                  ) : (
                    <>
                      <span className="inline-flex h-7 items-center rounded-lg border border-border px-2.5 text-ink-3" aria-disabled="true">{view.label}</span>
                      <span className="text-ink-2">不可用：{view.reason ?? '原因未给出'}</span>
                    </>
                  )}
                </li>
              ))}
            </ul>
            {opened?.allowed &&
              (opened.action === 'record_actuals' ? (
                <ProjectActualsForm key="record_actuals" mode={mode} projectId={project.id} project={project} reload={reload} onDone={close} />
              ) : (
                <ProjectActionForm
                  key={opened.action}
                  mode={mode}
                  projectId={project.id}
                  action={opened.action}
                  version={project.version}
                  requirements={requirementFor(opened.action)}
                  reload={reload}
                  onDone={close}
                />
              ))}
          </>
        )}
      </Section>

      <Section id="pd-comparison" title="收益对比" note="实际收支对照立项时冻结的估算；未知保留未知，不记为零，不同币种不相加">
        <dl className={dl}>
          <Field label="实施基准">
            {baseline.assessment_id ? <span className="font-mono text-xs">{baseline.assessment_id}</span> : <Unknown />}
            {baseline.model_id && <span className="ml-1.5 text-ink-2">{baseline.model_id}</span>}
          </Field>
          <Field label="币种 · 收益周期">{baseline.currency ?? '未知'} · {baseline.period ?? '未知'}</Field>
          <Field label="估算净收益">{rangeText(summary, 'net_low', 'net_high', currency)}</Field>
          <Field label="估算峰值资金占用">{money(metricOf(summary, 'peak_cash'), currency ?? '')}</Field>
          <Field label="估算投入产出比">{text(metricOf(summary, 'roi')?.toString() ?? null)}</Field>
          <Field label="估算人工">
            {metricOf(summary, 'labor_hours') === null ? <Unknown /> : `${metricOf(summary, 'labor_hours')} 小时`}
            {metricOf(summary, 'labor_cost') !== null && <span className="text-ink-2">（成本 {money(metricOf(summary, 'labor_cost'), currency ?? '')}）</span>}
          </Field>
        </dl>
        {comparison === null ? (
          <p className="mt-3 text-[13px] text-ink-2">还没有可对照的实际收支：交付并登记实际收支后，这里逐项对照。</p>
        ) : (
          <>
            <p className="mt-3 text-[13px]">
              对照范围：{SCOPE_LABEL[comparison.scope]} · {comparison.currency} · {comparison.period}
              <span className="text-ink-2"> · 对应最新一条登记（{comparison.actual_id}）</span>
              {comparison.newer_scenarios_count > 0 && (
                <span className="text-ink-2"> · 立项后有 {comparison.newer_scenarios_count} 个更新的估算情景，未纳入对照</span>
              )}
            </p>
            <div className="mt-2 max-w-2xl overflow-x-auto rounded-lg border border-border bg-white">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>项目</TableHead>
                    <TableHead className="text-right">估算</TableHead>
                    <TableHead className="text-right">实际</TableHead>
                    <TableHead className="text-right">差异（实际 − 估算）</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {comparison.line_items.map((line) => (
                    <TableRow key={line.key} data-kind={line.kind}>
                      <TableCell>
                        {line.label}
                        <span className="ml-1.5 text-xs text-ink-2">{line.kind === 'revenue' ? '收入' : '成本'}</span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{money(line.estimated, comparison.currency)}</TableCell>
                      <TableCell className="text-right tabular-nums">{money(line.actual, comparison.currency)}</TableCell>
                      <TableCell className={`text-right tabular-nums ${line.delta < 0 ? 'text-brick' : ''}`}>{deltaText(line.delta, comparison.currency)}</TableCell>
                    </TableRow>
                  ))}
                  <TableRow data-net="true" className="border-t border-border font-medium">
                    <TableCell>净额（收入 − 成本）</TableCell>
                    <TableCell className="text-right tabular-nums">{money(comparison.summary.estimated_net, comparison.currency)}</TableCell>
                    <TableCell className="text-right tabular-nums">{money(comparison.summary.actual_net, comparison.currency)}</TableCell>
                    <TableCell className={`text-right tabular-nums ${comparison.summary.net_delta < 0 ? 'text-brick' : ''}`}>
                      {deltaText(comparison.summary.net_delta, comparison.currency)}
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
            {comparison.explanation && (
              <p className="mt-1.5 text-[13px]" data-explained={comparison.explanation.fully_explained ? 'true' : 'false'}>
                <span className="font-medium">差异归因：</span>
                量效 {deltaText(comparison.explanation.volume_effect, comparison.currency)} · 率效 {deltaText(comparison.explanation.rate_effect, comparison.currency)} · 固定与税费差额{' '}
                {deltaText(comparison.explanation.fixed_and_tax_delta, comparison.currency)} · 剩余未解释 {deltaText(comparison.explanation.residual, comparison.currency)}
                {!comparison.explanation.fully_explained && '（未能完全解释）'}
                <span className="block text-xs text-ink-2">{comparison.explanation.basis}</span>
              </p>
            )}
            {!comparison.baseline_integrity_ok && (
              <p role="note" className="mt-1.5 text-[13px] text-brick">
                冻结的估算指纹已不一致：估算一侧可能不再对应原始估算，服务端拒绝登记新的实际收支。
              </p>
            )}
          </>
        )}
        <h3 className="mt-4 mb-1.5 text-[13px] font-semibold">已登记的实际收支（{actuals.length} 条，新的在前）</h3>
        {actuals.length === 0 ? (
          <p className="text-[13px] text-ink-2">还没有登记。</p>
        ) : (
          <div className="max-w-2xl overflow-x-auto rounded-lg border border-border bg-white">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>登记时间</TableHead>
                  <TableHead>口径</TableHead>
                  <TableHead className="text-right">收入</TableHead>
                  <TableHead className="text-right">成本合计</TableHead>
                  <TableHead className="text-right">净额</TableHead>
                  <TableHead>峰值资金占用</TableHead>
                  <TableHead>凭据出处</TableHead>
                  <TableHead>登记人</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {actuals.map((actual) => (
                  <TableRow key={actual.actual_id} data-scope={actual.scope}>
                    <TableCell className="whitespace-nowrap tabular-nums">{formatBeijing(actual.recorded_at)}</TableCell>
                    <TableCell>{SCOPE_LABEL[actual.scope]}</TableCell>
                    <TableCell className="text-right tabular-nums">{money(actual.revenue, actual.currency)}</TableCell>
                    <TableCell className="text-right tabular-nums">{money(actual.total_cost, actual.currency)}</TableCell>
                    <TableCell className="text-right tabular-nums">{money(actual.net, actual.currency)}</TableCell>
                    <TableCell className="tabular-nums">{money(actual.peak_cash, actual.currency)}</TableCell>
                    <TableCell className="max-w-56 break-words">{actual.evidence_ref}{actual.note && <span className="block text-xs text-ink-2">{actual.note}</span>}</TableCell>
                    <TableCell>{actual.recorded_by}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        <p className="mt-1.5 text-xs text-ink-2">{ACTUALS_NOTE}</p>
      </Section>

      <Section id="pd-history" title="历史">
        {history.length === 0 ? (
          <p className="text-[13px] text-ink-2">还没有历史记录。</p>
        ) : (
          <ol className="grid gap-2 border-l border-border pl-3.5 text-[13px]">
            {history.map((event) => {
              const note = eventNote(event)
              return (
                <li key={event.event_id} data-event={event.event_type}>
                  <span className="tabular-nums text-ink-2">{formatBeijing(event.occurred_at)}</span> ·{' '}
                  <span className="font-medium">{EVENT_LABEL[event.event_type] ?? event.event_type}</span>
                  {event.recorded_by && <span className="text-ink-2"> · {event.recorded_by}</span>}
                  {note && <span className="block text-ink-2">{note}</span>}
                </li>
              )
            })}
          </ol>
        )}
      </Section>
    </>
  )
}
