// I4 采购线详情抽屉：需求线索（demand_* 表读模型）按商机中心同一布局展示——
// 来源（平台、发布者、带用途的人读原文链接）、当前判断、依据、当前核查问题（下一步）、
// 可折叠的追溯信息与可持久化的运营核查记录。与博主线（opportunity-manage-detail）共用核查记录区。
// I4 复验：抽屉读写按当前模式与管理能力门控——演示 / 缺省模式不发任何真实请求（显式说明态），
// 真实模式也要等能力读取确认 write_enabled 才发 GET/POST；有可信业务资料时按样稿口径展示
// 业务标题、发布者与人读原文，技术 ID、清单文件与记录原文折叠进追溯信息。
import { RelatedRecords } from '@/components/related-records'
import { useState } from 'react'
import { formatBeijing } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useDemandLeadDetail } from '@/hooks'
import { displayQuestion, displayTitle, materialSourceLine, type BusinessMaterialView, type DemandEvidenceRow, type DemandLeadDetail, type DemandLink, type DemandReceiptRow } from '@/api'
import type { DataMode } from '@/api'
import { VerificationNoteSection, VerifyPrimaryBar } from '@/components/verification-note'

const heading = 'mb-2 text-[13px] font-semibold text-ink-2'

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-ink-2">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

const Unknown = () => <span className="text-ink-3 italic">未知</span>

/** 原文主入口由首屏速览条承担；来源区只列其余相关链接，缺失时给出补证提示 */
function SourceLinks({ postUrl, primary, links }: { postUrl: string; primary?: DemandLink | null; links: DemandLink[] }) {
  const hasPrimary = Boolean(primary || postUrl)
  return (
    <>
      {!hasPrimary && <span className="text-ink-3 italic">原文待补</span>}
      {hasPrimary && links.length === 0 && (
        <span className="text-xs text-ink-3">主入口见上方速览条。</span>
      )}
      {links.length > 0 && (
        <span className="flex flex-col items-start gap-0.5">
          {links.map((link) => (
            <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer nofollow"
               className="text-pine underline underline-offset-2">
              {link.label} ↗
            </a>
          ))}
        </span>
      )}
      {!hasPrimary && (
        <span className="mt-1 block text-xs text-ink-3">补证入口：在运营核查记录里写明可用的原文地址，或经批次清单补录。</span>
      )}
    </>
  )
}

function EvidenceList({ rows }: { rows: DemandEvidenceRow[] }) {
  if (rows.length === 0) return <p className="text-[13px] text-ink-2">没有供应渠道证据记录。</p>
  return (
    <ul>
      {rows.map((row, i) => (
        <li key={i} className="border-b border-[#e8ebe7] py-2 text-[13px] last:border-0">
          <span className="flex flex-wrap items-center gap-x-2">
            <Badge variant="outline" className="shrink-0">{row.basis}</Badge>
            <span className="min-w-0 flex-1 font-medium">{row.part}</span>
          </span>
          <span className="mt-0.5 block text-xs text-ink-2">
            {row.channel} · 观察 {row.observed_at} · {row.observation}
          </span>
          <a href={row.url} target="_blank" rel="noopener noreferrer nofollow"
             className="mt-0.5 block break-all text-xs text-pine underline underline-offset-2">
            证据页 ↗
          </a>
        </li>
      ))}
    </ul>
  )
}

function ReceiptList({ rows }: { rows: DemandReceiptRow[] }) {
  if (rows.length === 0) {
    return <p className="text-[13px] text-ink-2">尚未外发联系；回执是我方发出的联系，不是买家回复，不计确认或推进。</p>
  }
  return (
    <ul className="grid gap-1.5 text-[13px]">
      {rows.map((r, i) => (
        <li key={i}>
          <Badge variant="secondary">{r.direction_label}</Badge>{' '}
          <span className="text-xs text-ink-2">
            {r.sender} → {r.recipient}（{r.recipient_role}）· 实际时间 {formatBeijing(r.sent_at)}
            {r.result && ` · ${r.result}`}
          </span>
          <span className="mt-0.5 block whitespace-normal text-ink-2">{r.body}</span>
        </li>
      ))}
    </ul>
  )
}

const TRACE_LABEL: Record<string, string> = {
  batch_id: '采集批次',
  lead_id: '线索 ID',
  record_source: '记录来源',
  first_discovered_at: '首次发现（批次记录）',
  observation_end_utc: '观察期止',
  quote_deadline_hours: '报价时限（小时，自需求确认起算）',
  manifest_file: '入池清单文件',
  manifest_sha256: '清单指纹 sha256',
  data_class: '数据属性',
  imported_at: '导入时间',
}

/** 追溯信息按实际可用字段展示；Scout / 运行对文件导入的需求线索不存在，明示缺失 */
function TraceBlock({ detail, material }: { detail: DemandLeadDetail; material: BusinessMaterialView | null }) {
  const trace = detail.trace as Record<string, unknown>
  const rows = Object.entries(TRACE_LABEL).filter(([key]) => trace[key] !== undefined && trace[key] !== null)
  return (
    <Collapsible>
      <CollapsibleTrigger className="rounded text-[13px] font-medium text-pine underline-offset-2 hover:underline focus-visible:outline-pine">
        查看追溯信息
      </CollapsibleTrigger>
      <CollapsibleContent>
        <dl className="mt-2 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-xs">
          {rows.map(([key, label]) => (
            <Field key={key} label={label}>
              <span className="break-all">{String(trace[key])}</span>
            </Field>
          ))}
          <Field label="Scout / 运行">缺失：需求线索经批次清单导入，不经 Scout 运行</Field>
          <Field label="去重键"><span className="break-all">{detail.post_key}</span></Field>
          {material && (
            <>
              <Field label="资料出处"><span className="break-all">{material.basis}</span></Field>
              <Field label="业务资料清单">
                <span className="break-all">{material.manifest_file} · sha256 {material.manifest_sha256} · {material.operator} 装载于 {material.recorded_at}</span>
              </Field>
              {detail.next_step !== displayQuestion(detail) && (
                <Field label="入池记录的下一步原文"><span className="break-words">{detail.next_step}</span></Field>
              )}
            </>
          )}
        </dl>
      </CollapsibleContent>
    </Collapsible>
  )
}

/**
 * 与博主线同一布局的采购线详情：来源、当前判断、依据、下一步、追溯与核查记录。
 * 有可信业务资料时按样稿口径：来源区给平台与发布者，依据区给已知事实，原文链接用人读地址；
 * 入池记录摘要与供应证据、技术 ID 折叠展示。核查区预填列表与详情读取的同一个问题。
 * openSignal：首屏主操作（标题/问题旁的核查按钮）触发打开表单并滚到核查区。
 */
export function DemandLeadDetailBody({ detail, openSignal = 0 }: { detail: DemandLeadDetail; openSignal?: number }) {
  const material = detail.material ?? null
  const question = displayQuestion(detail)
  const source = materialSourceLine(material?.source ?? null)
  const facts = material?.facts ?? []
  // 人读原文作为首选链接；记录相关链接里同一地址的条目不再重复列出
  const relatedLinks = material?.primary_link
    ? detail.links.filter((link) => link.url !== material.primary_link!.url)
    : detail.links
  return (
    <>
      <p className="rounded-md bg-pine-soft px-3 py-2 text-xs text-pine">
        需求线索（采购线）：来自批次清单导入的真实运营记录。商机统计只覆盖工作台条目，本行不计入；状态与回执按原记录展示。
      </p>
      <RelatedRecords records={detail.related_records} />
      <section aria-labelledby="dl-source">
        <h3 id="dl-source" className={heading}>来源</h3>
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]">
          <Field label="发布平台">{material ? source.platform : (detail.source_site || <Unknown />)}</Field>
          <Field label="发布者">{material ? (source.publisher ?? <Unknown />) : (detail.publisher ?? <Unknown />)}</Field>
          <Field label="状态">{detail.status_label}</Field>
          <Field label="发现 / 入池">{detail.first_discovered_at}（记录日）· 导入 {formatBeijing(detail.imported_at)} 北京时间</Field>
          <Field label="原文">
            <SourceLinks postUrl={detail.post_url} primary={material?.primary_link ?? null} links={relatedLinks} />
          </Field>
        </dl>
      </section>
      <section aria-labelledby="dl-judgment">
        <h3 id="dl-judgment" className={heading}>当前判断</h3>
        <p className="text-[13px]">{material?.judgment?.trim() || detail.judgment}</p>
        <dl className="mt-1.5 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-[13px]">
          <Field label="买家确认">{detail.buyer_confirmed ? '已确认（买家来向记录）' : '未确认'}</Field>
          <Field label="通过验证">{detail.validated ? '已通过（买家推进记录）' : '未通过'}</Field>
          <Field label="观察期">{detail.matured ? '已满' : '未满'} · 至 {formatBeijing(detail.observation_end_utc)} 北京时间</Field>
          <Field label="付款方">未知；未建询价任务，未做粗排 / 精排</Field>
        </dl>
      </section>
      <section aria-labelledby="dl-basis">
        <h3 id="dl-basis" className={heading}>依据</h3>
        {material && facts.length > 0 ? (
          <ul className="list-none pl-0 text-[13px]">
            {facts.map((fact, i) => (
              <li key={i} className="mt-0.5 whitespace-normal">
                {fact.text}
                {fact.url && (
                  <a href={fact.url} target="_blank" rel="noopener noreferrer nofollow"
                     className="ml-1 text-pine underline underline-offset-2">查看 ↗</a>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className="whitespace-normal text-[13px]">{detail.summary}</p>
        )}
        {!material && detail.parts.length > 0 && (
          <ul className="mt-1.5 list-none pl-0 text-[13px]">
            {detail.parts.map((part, i) => (
              <li key={i} className="mt-0.5">
                <span className="font-medium">{String(part.part ?? '')}</span>
                <span className="text-xs text-ink-2"> · {String(part.manufacturer ?? '')} · {String(part.role ?? '')}</span>
              </li>
            ))}
          </ul>
        )}
        {material ? (
          // 入池记录摘要与供应渠道证据是业务依据的一部分，但不在首屏样稿口径里：折叠可展开
          <Collapsible>
            <CollapsibleTrigger className="mt-2 rounded text-[13px] font-medium text-pine underline-offset-2 hover:underline focus-visible:outline-pine">
              入池记录摘要与供应证据
            </CollapsibleTrigger>
            <CollapsibleContent>
              <p className="mt-2 whitespace-normal text-[13px] text-ink-2">{detail.summary}</p>
              <EvidenceList rows={detail.evidence} />
            </CollapsibleContent>
          </Collapsible>
        ) : (
          <div className="mt-2">
            <EvidenceList rows={detail.evidence} />
          </div>
        )}
      </section>
      <section aria-labelledby="dl-next">
        <h3 id="dl-next" className={heading}>下一步</h3>
        <p className="whitespace-normal text-[13px]">{question}</p>
        {material?.question?.links && material.question.links.length > 0 && (
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[13px]">
            {material.question.links.map((link) => (
              <a key={link.url} href={link.url} target="_blank" rel="noopener noreferrer nofollow"
                 className="text-pine underline underline-offset-2">
                {link.label} ↗
              </a>
            ))}
          </p>
        )}
      </section>
      {/* 样稿顺序：下一步之后就是核查入口；不触发买家回复、需求确认、阶段变更或统计 */}
      <div className="mt-2">
        <VerificationNoteSection
          key={`vn-demand-${detail.id}`}
          mode="real"
          kind="demand"
          entityId={detail.id}
          notes={detail.notes}
          question={question}
          openSignal={openSignal}
          hideTrigger
        />
      </div>
      <section aria-labelledby="dl-receipts">
        <h3 id="dl-receipts" className={heading}>联系回执</h3>
        <ReceiptList rows={detail.receipts} />
      </section>
      <TraceBlock detail={detail} material={material} />
    </>
  )
}

/**
 * 采购线抽屉：selected 为 dmd- 前缀的稳定引用时打开；深链与刷新后仍可打开。
 * I4 复验：读写严格按当前模式与管理能力——演示 / 缺省模式与能力未确认时不发任何请求。
 */
export function DemandLeadDrawer({
  id,
  mode,
  manage,
  settling,
  onClose,
}: {
  id: string | null
  mode: DataMode
  /** 本实例开放管理（capability.write_enabled）；采购线的 GET/POST 都是管理接口 */
  manage: boolean
  /** 管理能力读取中：此时不发请求，等能力确认后再读取 */
  settling: boolean
  onClose: () => void
}) {
  const readable = mode === 'real' && manage && !settling
  const detail = useDemandLeadDetail(mode, id ?? undefined, readable)
  const current = detail.data?.data
  // 复检：1280×720 视口里核查表单可能被来源/依据各节推到折叠之下——
  // 在标题区下、当前核查问题旁放主操作，点击打开表单并滚动到核查区
  const [openSignal, setOpenSignal] = useState(0)
  const title = current ? displayTitle(current) || '需求线索详情' : '需求线索详情'
  const description = current?.material
    ? `${materialSourceLine(current.material.source).platform} · ${materialSourceLine(current.material.source).publisher ?? '发布者未知'} · 需求线索 · 采购线`
    : `${id ?? ''}${current?.source_site ? ` · ${current.source_site}` : ''} · 需求线索 · 采购线`
  return (
    <Sheet open={id !== null} onOpenChange={(open) => { if (!open) onClose() }}>
      <SheetContent
        className="gap-4 overflow-y-auto p-5"
        style={{ width: '100%', maxWidth: 'min(28rem, 100vw)' }}
        showCloseButton={false}
      >
        {id !== null && (
          <>
            <SheetHeader className="pr-10">
              <SheetTitle className="text-lg leading-snug">{title}</SheetTitle>
              <SheetDescription>{description}</SheetDescription>
            </SheetHeader>
            {mode !== 'real' ? (
              // 演示 / 缺省模式：dmd- 引用属于真实运营数据，不读取也不展示；本态不发任何请求
              <EmptyCard title="演示模式不读取需求线索">
                这一条是需求线索（采购线）的稳定引用，属于真实运营数据。演示与缺省模式不读取、不展示真实数据，
                本页也没有发出任何真实数据请求。请切换到真实数据模式后从列表打开。
              </EmptyCard>
            ) : settling ? (
              <p className="text-[13px] text-ink-2" aria-busy="true">正在读取管理能力…</p>
            ) : !manage ? (
              <EmptyCard title="本实例未开放管理">
                采购线的详情与核查写入都是管理接口（capability.write_enabled 为否时不可用），本页没有发出请求。
              </EmptyCard>
            ) : detail.isError ? (
              <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="需求线索详情加载失败" />
            ) : current ? (
              <>
                {/* 首屏速览条：核查主按钮 + 当前核查问题全文 + 原文主入口，1280×720 无需滚动可见 */}
                <VerifyPrimaryBar
                  question={displayQuestion(current)}
                  original={current.material?.primary_link
                    ?? (current.post_url ? { label: '原文', url: current.post_url } : null)}
                  onOpen={() => setOpenSignal((s) => s + 1)}
                />
                <DemandLeadDetailBody detail={current} openSignal={openSignal} />
              </>
            ) : (
              <p className="text-[13px] text-ink-2" aria-busy="true">正在读取详情…</p>
            )}
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

/** 列表区没有数据时的空态文案；加载失败整块报错，不回退 */
export function DemandLeadsEmpty() {
  return <EmptyCard title="没有需求线索批次">当前工作台库还没有导入需求线索（采购线）批次。</EmptyCard>
}
