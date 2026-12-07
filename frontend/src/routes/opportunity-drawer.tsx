import { useSearchParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { api, type Opportunity, type OpportunityDetail } from '@/api'
import { formatBeijing } from '@/lib/utils'
import { PathBadge, StatusBadge } from '@/components/badges'
import { EmptyCard } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'

export const DETAIL_SCOPE =
  api.getOpportunityDetail
    ? '以下证据、验证记录与时间线为模拟扩展，不属于 /api/v1 契约。'
    : '契约样例只提供标题、路径、状态、入池时间与摘要；证据与验证记录尚未开放。'

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-ink-2">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

function DetailSections({ detail }: { detail: OpportunityDetail }) {
  return (
    <>
      <section aria-labelledby="dr-validation">
        <h3 id="dr-validation" className="mb-2 text-[13px] font-semibold text-ink-2">验证</h3>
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
        <h3 id="dr-evidence" className="mb-2 text-[13px] font-semibold text-ink-2">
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
        <h3 id="dr-timeline" className="mb-2 text-[13px] font-semibold text-ink-2">时间线</h3>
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

/** 详情抽屉：selected 参数控制开合，深链与刷新后仍可打开 */
export function OpportunityDrawer({ item }: { item: Opportunity | undefined }) {
  const [params, setParams] = useSearchParams()
  const selected = params.get('selected')
  const detail = useQuery({
    queryKey: ['opportunity-detail', selected],
    queryFn: () => api.getOpportunityDetail!(selected!),
    enabled: !!selected && api.getOpportunityDetail !== undefined,
  })
  const close = () => setParams((prev) => { prev.delete('selected'); return prev }, { preventScrollReset: true })

  let body: React.ReactNode
  if (selected === null) body = null
  else if (item) {
    body = (
      <>
        <div className="flex flex-wrap gap-1.5">
          <PathBadge type={item.path_type} />
          <StatusBadge status={item.status} />
        </div>
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]">
          <Field label="编号">{item.id}</Field>
          <Field label="入池时间">{formatBeijing(item.created_at)} 北京时间</Field>
          <Field label="摘要">{item.summary}</Field>
          {detail.data && (
            <>
              <Field label="买家">{detail.data.buyer}</Field>
              <Field label="市场">{detail.data.market}</Field>
              <Field label="来源">{detail.data.source}</Field>
            </>
          )}
        </dl>
        {detail.data && <DetailSections detail={detail.data} />}
      </>
    )
  } else if (detail.data) {
    body = <DetailSections detail={detail.data} />
  } else {
    body = (
      <EmptyCard title="无法加载该商机">
        契约没有单条商机接口，只能打开当前列表里的商机。请从列表重新打开，或用标题搜索后再试。
      </EmptyCard>
    )
  }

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
              <SheetTitle className="text-lg leading-snug">{item?.title ?? detail.data?.buyer ?? '商机详情'}</SheetTitle>
              <SheetDescription>
                {item ? `${item.id} · ${api.getOpportunityDetail ? '示例数据 · 模拟' : '模拟数据 · API'}` : '示例数据 · 模拟'}
              </SheetDescription>
            </SheetHeader>
            <p className="rounded-md bg-amber-soft px-3 py-2 text-xs text-amber">{DETAIL_SCOPE}</p>
            {body}
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
