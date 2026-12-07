import { useSearchParams } from 'react-router'
import {
  apiFor,
  SCREENING_LABEL,
  isRealDetail,
  isRealItem,
  type DataMode,
  type ListItem,
  type OpportunityDetail,
  type PathType,
  type RealOpportunityDetail,
  type Status,
} from '@/api'
import { quoteStatusLabel, validationLabel } from '@/api/real-view'
import { formatBeijing } from '@/lib/utils'
import { PathBadge, StatusBadge } from '@/components/badges'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useOpportunityDetail } from '@/hooks'

/** 详情可用范围按数据模式说明；真实模式没有模拟扩展 */
export function detailScope(mode: DataMode): string {
  if (apiFor(mode).getOpportunityDetail) return mode === 'real' ? '以下为真实数据记录。' : '以下证据、验证记录与时间线为模拟扩展，不属于 /api/v1 契约。'
  return mode === 'real'
    ? '真实数据只提供标题、路径、状态、入池时间与摘要；证据与验证记录尚未开放。'
    : '演示数据只提供标题、路径、状态、入池时间与摘要；证据与验证记录尚未开放。'
}

const SOURCE: Record<DataMode, string> = { demo: '演示数据 · 模拟', real: '真实数据' }

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-ink-2">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}
const YesNo = ({ value }: { value: boolean | null | undefined }) => (value == null ? <Unknown /> : value ? '是' : '否')
function Unknown() {
  return <span className="text-ink-3 italic">未知</span>
}
const time = (iso: string | null) => (iso ? `${formatBeijing(iso)} 北京时间` : '未知')
const heading = 'mb-2 text-[13px] font-semibold text-ink-2'

function DetailSections({ detail }: { detail: OpportunityDetail }) {
  return (
    <>
      <section aria-labelledby="dr-validation">
        <h3 id="dr-validation" className={heading}>验证</h3>
        <p className="text-sm">{detail.validation_state}</p>
        {detail.tasks.length > 0 && (
          <ul className="mt-2 grid gap-1.5 text-[13px]">
            {detail.tasks.map((t, i) => (
              <li key={i} className="flex flex-wrap items-center gap-x-2">
                <span>{t.type}</span>
                <Badge variant="secondary">{t.status}</Badge>
                <span className="text-xs text-ink-2">{t.owner} · {t.due}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-labelledby="dr-evidence">
        <h3 id="dr-evidence" className={heading}>
          证据 <span className="font-normal">独立 {detail.evidence.filter((e) => e.independent).length} / 共 {detail.evidence.length} 条</span>
        </h3>
        <ul>
          {detail.evidence.map((e, i) => (
            <li key={i} className="flex items-start gap-2.5 border-b border-[#e8ebe7] py-2 text-[13px] last:border-0">
              <Badge variant="outline" className="mt-0.5 shrink-0">{e.kind}</Badge>
              <span className="min-w-0 flex-1">
                {e.title}
                <span className="block text-xs text-ink-3">引用 {e.ref} · 观察时间 {e.observed_at}</span>
              </span>
              <span className={`shrink-0 text-xs ${e.independent ? '' : 'text-ink-3'}`}>{e.independent ? '独立证据' : '补充 / 转载'}</span>
            </li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="dr-timeline">
        <h3 id="dr-timeline" className={heading}>时间线</h3>
        <ol className="list-none border-l border-border pl-3.5">
          {detail.timeline.map((t, i) => (
            <li key={i} className="relative pb-3 text-[13px] last:pb-0">
              <span className="absolute top-1.5 -left-[17px] size-[7px] rounded-full bg-pine" aria-hidden />
              <span className="block text-xs text-ink-3">{t.at}</span>
              {t.text}
            </li>
          ))}
        </ol>
      </section>
    </>
  )
}

/** 真实详情：筛选、验证、进度、证据与决定按记录原样展示；没有记录的部分写未知 */
function RealDetail({ detail }: { detail: RealOpportunityDetail }) {
  const { screening, validation, progress, quote } = detail
  return (
    <>
      <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]">
        <Field label="编号">{detail.id}</Field>
        <Field label="批次">{detail.batch_label}（{detail.batch_id}）</Field>
        <Field label="来源">{detail.source}</Field>
        <Field label="配置版本">{detail.config_version}</Field>
        <Field label="买家">{detail.buyer ?? <Unknown />}</Field>
        <Field label="入池时间">{time(detail.created_at)}</Field>
        <Field label="冻结截止">{time(detail.cutoff)}</Field>
        <Field label="独立证据">{detail.evidence_count} 条</Field>
        <Field label="摘要">{detail.summary}</Field>
      </dl>

      <section aria-labelledby="dr-progress">
        <h3 id="dr-progress" className={heading}>进度 <span className="font-normal">按冻结截止时的记录</span></h3>
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-[13px]">
          <Field label="观察期">{progress.matured ? '已满' : progress.matured === false ? '未满' : <Unknown />}{progress.window_end && ` · 至 ${time(progress.window_end)}`}</Field>
          <Field label="已联系"><YesNo value={progress.contacted} /></Field>
          <Field label="买家确认"><YesNo value={progress.confirmed} /></Field>
          <Field label="报价">{quoteStatusLabel(progress.quote_status) ?? <Unknown />}{quote.quote_deadline_at && ` · 时限 ${time(quote.quote_deadline_at)}`}</Field>
        </dl>
      </section>

      <section aria-labelledby="dr-screening">
        <h3 id="dr-screening" className={heading}>筛选 <span className="font-normal">筛选通过不等于买家确认</span></h3>
        {screening === null ? (
          <p className="text-[13px]">没有筛选记录，状态按其余规则归为待核实。</p>
        ) : (
          <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-[13px]">
            <Field label="结果">{SCREENING_LABEL[screening.outcome ?? ''] ?? screening.outcome ?? <Unknown />}</Field>
            <Field label="规则">{screening.rule_id ?? <Unknown />}{screening.rule_version && ` · 版本 ${screening.rule_version}`}</Field>
            <Field label="评估时间">{time(screening.evaluated_at)}</Field>
          </dl>
        )}
        {detail.decisions.length > 0 && (
          <ol className="mt-2 list-none border-l border-border pl-3.5">
            {detail.decisions.map((d, i) => (
              <li key={i} className="relative pb-3 text-[13px] last:pb-0">
                <span className="absolute top-1.5 -left-[17px] size-[7px] rounded-full bg-pine" aria-hidden />
                <span className="block text-xs text-ink-3">{time(d.recorded_at)} · 规则版本 {d.rule_version} · 配置版本 {d.config_version}</span>
                {SCREENING_LABEL[d.outcome] ?? d.outcome} · {d.rule_id} · 原因码 {d.reason_code}
              </li>
            ))}
          </ol>
        )}
      </section>

      <section aria-labelledby="dr-validation">
        <h3 id="dr-validation" className={heading}>验证</h3>
        {validation === null ? (
          <p className="text-[13px]"><Unknown /></p>
        ) : (
          <p className="text-[13px]">
            任务 {validation.tasks} 项 · 未关闭 {validation.open} 项 · 结果：{validationLabel(validation.outcome) ?? '暂无结果'}
          </p>
        )}
        {detail.tasks.length > 0 && (
          <ul className="mt-2 grid gap-1.5 text-[13px]">
            {detail.tasks.map((t) => (
              <li key={t.task_id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <span>{t.kind}</span>
                <Badge variant="secondary">{t.status === 'open' ? '未关闭' : '已关闭'}</Badge>
                <span className="text-xs text-ink-2">{t.outcome} · 开启 {time(t.opened_at)} · 截止 {time(t.due_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="dr-evidence">
        <h3 id="dr-evidence" className={heading}>证据 <span className="font-normal">独立 {detail.evidence_count} 条</span></h3>
        {detail.evidence.length === 0 && <p className="text-[13px] text-ink-2">没有证据记录。</p>}
        <ul>
          {detail.evidence.map((e, i) => (
            <li key={i} className="border-b border-[#e8ebe7] py-2 text-[13px] last:border-0">
              公告 {e.release_id}
              <span className="block text-xs text-ink-3">
                公告日期 {e.release_date} · 观察时间 {time(e.observed_at)} · 配置版本 {e.config_version} · 标段 {e.lot_ids.length > 0 ? e.lot_ids.join('、') : '未记录'}
              </span>
            </li>
          ))}
        </ul>
      </section>
      <p className="rounded-md bg-muted px-3 py-2 text-xs text-ink-2">指标口径：{detail.metrics_reason}</p>
    </>
  )
}

/** 详情抽屉：selected 参数控制开合，深链与刷新后仍可打开；真实模式按 ID 读取，不依赖当前页 */
export function OpportunityDrawer({ item, mode }: { item: ListItem | undefined; mode: DataMode }) {
  const [params, setParams] = useSearchParams()
  const selected = params.get('selected')
  const detail = useOpportunityDetail(mode, selected ?? undefined)
  const close = () => setParams((prev) => { prev.delete('selected'); return prev }, { preventScrollReset: true })

  const record = detail.data
  const real = record && isRealDetail(record) ? record : null
  const demo = record && !isRealDetail(record) ? record : null

  let body: React.ReactNode
  if (real) {
    body = <RealDetail detail={real} />
  } else if (item) {
    body = (
      <>
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]">
          <Field label="编号">{item.id}</Field>
          <Field label="入池时间">{time(item.created_at)}</Field>
          <Field label="摘要">{item.summary}</Field>
          {isRealItem(item) && (
            <>
              <Field label="批次">{item.batch_label}（{item.batch_id}）</Field>
              <Field label="来源">{item.source}</Field>
              <Field label="配置版本">{item.config_version}</Field>
              <Field label="买家">{item.buyer ?? <Unknown />}</Field>
              <Field label="独立证据">{item.evidence_count} 条</Field>
            </>
          )}
          {demo && (
            <>
              <Field label="买家">{demo.buyer}</Field>
              <Field label="市场">{demo.market}</Field>
              <Field label="来源">{demo.source}</Field>
            </>
          )}
        </dl>
        {demo && <DetailSections detail={demo} />}
        {/* 真实详情读取失败时保留列表字段，并给出失败原因与重试 */}
        {detail.isError && <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="商机详情加载失败" />}
        {!demo && !detail.isError && apiFor(mode).getOpportunityDetail && !record && (
          <p className="text-[13px] text-ink-2" aria-busy="true">正在读取详情…</p>
        )}
      </>
    )
  } else if (demo) {
    body = <DetailSections detail={demo} />
  } else if (detail.isError) {
    body = <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="商机详情加载失败" />
  } else if (detail.isPending) {
    body = <p className="text-[13px] text-ink-2" aria-busy="true">正在读取详情…</p>
  } else {
    body = (
      <EmptyCard title="无法加载该商机">
        当前列表里没有这条商机，也没有可用的详情记录。请从列表重新打开，或用标题搜索后再试。
      </EmptyCard>
    )
  }

  const title = real?.title ?? item?.title ?? demo?.buyer ?? '商机详情'
  return (
    <Sheet open={selected !== null} onOpenChange={(open) => { if (!open) close() }}>
      <SheetContent
        className="gap-4 overflow-y-auto p-5"
        // 行内样式覆盖组件自带的 w-3/4：手机全宽，宽屏最宽 28rem
        style={{ width: '100%', maxWidth: 'min(28rem, 100vw)' }}
        showCloseButton={false}
      >
        {selected !== null && (
          <>
            <SheetHeader className="pr-10">
              <SheetTitle className="text-lg leading-snug">{title}</SheetTitle>
              <SheetDescription>{(item ?? real)?.id ? `${(item ?? real)!.id} · ${SOURCE[mode]}` : SOURCE[mode]}</SheetDescription>
            </SheetHeader>
            <p className={`rounded-md px-3 py-2 text-xs ${mode === 'real' ? 'bg-pine-soft text-pine' : 'bg-amber-soft text-amber'}`}>{detailScope(mode)}</p>
            {item && (
              <div className="flex flex-wrap gap-1.5">
                <PathBadge type={item.path_type as PathType} />
                <StatusBadge status={item.status as Status} mode={mode} />
              </div>
            )}
            {real && !item && (
              <div className="flex flex-wrap gap-1.5">
                <PathBadge type={real.path_type as PathType} />
                <StatusBadge status={real.status as Status} mode={mode} />
              </div>
            )}
            {body}
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
