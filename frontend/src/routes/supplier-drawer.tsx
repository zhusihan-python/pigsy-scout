// M6 资源中心 · 供应商详情抽屉：档案、联系历史与追加、已关联报价的对照与关联。
// selected 参数控制开合（深链、刷新与浏览器返回都能还原）；真实模式按 ID 读取，不依赖当前页。
import { useEffect, useId, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  ApiError,
  CONTACT_INTENT_NOTE,
  CONTACT_METHODS,
  CONTACT_METHOD_LABEL,
  QUOTE_FIELDS,
  SUPPLIER_MANAGE_NOTE,
  SUPPLIER_SAMPLE_NOTE,
  adminBadgeName,
  isConflict,
  isManageId,
  patchSearch,
  quoteText,
  quoteEvents,
  validateContactDraft,
  validateOperator,
  type AdminSupplierDetail,
  type ContactDraft,
  type DataMode,
  type OpportunityQuery,
} from '@/api'
import { formatBeijing } from '@/lib/utils'
import { ErrorCard, EmptyCard } from '@/components/data-state'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Table, TableBody, TableCell, TableHead, TableRow } from '@/components/ui/table'
import {
  useAppendContact,
  useLinkQuote,
  useManageOpportunityDetail,
  useOpportunities,
  useSupplierDetail,
  type SupplierAccess,
} from '@/hooks'
import { withMode } from '@/data-mode'
import { SubmitError, OperatorField, control } from './supplier-form'

const heading = 'mb-2 text-[13px] font-semibold text-ink-2'
const noteBox = 'rounded-md border border-border px-3 py-2 text-xs text-ink-2'
const PICKER_PAGE_SIZE = 20

/** 条数按服务端总数显示；详情只内嵌最近若干条，少于总数时注明 */
const countNote = (total: number, shown: number): string => (total > shown ? ` · 只展示最近 ${shown} 条` : '')

function Unknown() {
  return <span className="text-ink-3 italic">未知</span>
}

/** 到 M5 商机详情的地址：selected 深链在刷新后仍能打开；报价在那里登记，这里只做关联与对照 */
const opportunityTo = (mode: DataMode, id: string) => ({ pathname: '/opportunities', search: withMode(mode, `selected=${encodeURIComponent(id)}`) })

/** 关联的商机：管理工作台里的商机可打开 M5 详情；演示样例的商机不是工作台数据，只显示标题 */
function OpportunityRef({ mode, id, title }: { mode: DataMode; id: string | null; title: string | null }) {
  if (!id) return <span className="text-ink-3 italic">未关联商机</span>
  const name = title ?? id
  return isManageId(id) ? (
    <Link to={opportunityTo(mode, id)} className="rounded underline underline-offset-2 hover:text-pine focus-visible:outline-pine">在商机中心查看：{name}</Link>
  ) : (
    <span>{name}</span>
  )
}

/** 选择商机：按关键词查管理工作台的商机（M5 列表同一接口），选中后回传 id 与标题 */
function OpportunityPicker({ mode, disabled = false, onPick }: { mode: DataMode; disabled?: boolean; onPick: (pick: { id: string; title: string }) => void }) {
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  // 翻页状态：关键词变化回到第 1 页。只取第一页会让第 20 条之后的同标题商机无法选中
  const [page, setPage] = useState(1)
  useEffect(() => {
    const timer = setTimeout(() => {
      setTerm(q.trim())
      setPage(1)
    }, 300)
    return () => clearTimeout(timer)
  }, [q])
  const query = useMemo<OpportunityQuery>(
    () => ({ q: term || undefined, page, page_size: PICKER_PAGE_SIZE, sort: 'created_at', order: 'desc' }),
    [term, page],
  )
  const result = useOpportunities(mode, query, !disabled, true)
  const data = result.data?.data
  const items = data?.items ?? []
  // 页码与总数取自响应；翻页读取期间保留上一批并标注读取中
  const shownPage = data?.page ?? page
  const total = data?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / PICKER_PAGE_SIZE))
  return (
    <div className="grid gap-1.5">
      <Input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="按标题或摘要搜索商机" aria-label="搜索商机" disabled={disabled} />
      {result.isError ? (
        <ErrorCard error={result.error} onRetry={() => void result.refetch()} title="商机列表加载失败" />
      ) : !result.data ? (
        <p className="text-xs text-ink-2" aria-busy="true">正在读取商机…</p>
      ) : items.length === 0 ? (
        <p className="text-xs text-ink-2">没有匹配的商机。</p>
      ) : (
        <ul className="grid max-h-48 gap-1 overflow-y-auto" aria-label="匹配的商机" aria-busy={result.isFetching}>
          {items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onPick({ id: item.id, title: item.title })}
                className="w-full rounded-md border border-border px-2.5 py-1.5 text-left text-[13px] hover:bg-[#f6f8f5] focus-visible:outline-pine disabled:opacity-60"
              >
                <span className="block font-medium">{item.title}</span>
                <span className="block text-xs text-ink-3">{item.id}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {items.length > 0 && (
        <nav aria-label="商机分页" className="flex flex-wrap items-center gap-2 text-xs text-ink-2">
          <Button type="button" variant="outline" size="xs" disabled={disabled || result.isFetching || shownPage <= 1} onClick={() => setPage(shownPage - 1)} aria-label="商机上一页">上一页</Button>
          <span className="tabular-nums">第 {shownPage} / {pageCount} 页 · 共 {total} 条</span>
          <Button type="button" variant="outline" size="xs" disabled={disabled || result.isFetching || shownPage >= pageCount} onClick={() => setPage(shownPage + 1)} aria-label="商机下一页">下一页</Button>
        </nav>
      )}
    </div>
  )
}

/** 已选商机一行：标题与清除 */
function Picked({ title, onClear, disabled }: { title: string; onClear: () => void; disabled?: boolean }) {
  return (
    <p className="flex flex-wrap items-center gap-2 text-[13px]">
      <span className="min-w-0 break-words">已选商机：{title}</span>
      <Button type="button" variant="ghost" size="xs" disabled={disabled} onClick={onClear}>清除</Button>
    </p>
  )
}

/** 联系记录追加：时间、方式、结果与证据引用，可选关联已有商机。仅作人工登记，不发送消息 */
function ContactForm({ mode, supplier, onReload, onClose, onDone }: {
  mode: DataMode
  supplier: AdminSupplierDetail
  onReload: () => Promise<unknown>
  onClose: () => void
  onDone: (label: string) => void
}) {
  const submit = useAppendContact(mode, supplier.supplier_id)
  const operatorId = useId()
  const [operator, setOperator] = useState('')
  const [values, setValues] = useState({ at: '', method: CONTACT_METHODS[0] ?? '', result: '', evidence_ref: '', note: '' })
  const [picked, setPicked] = useState<{ id: string; title: string } | null>(null)
  const [choosing, setChoosing] = useState(false)
  const [invalid, setInvalid] = useState<string[] | null>(null)
  const [conflict, setConflict] = useState(false)
  const [reloading, setReloading] = useState(false)
  const set = (name: keyof typeof values, value: string) => setValues((prev) => ({ ...prev, [name]: value }))
  const draft: ContactDraft = { ...values, opportunity_id: picked?.id ?? '' }

  const confirm = () => {
    const problems = [...validateContactDraft(draft), ...validateOperator(operator)]
    setInvalid(problems)
    if (problems.length > 0) return
    submit.mutate(
      { draft, version: supplier.version, operator },
      {
        onSuccess: () => {
          onDone('联系记录')
          onClose()
        },
        onError: (error) => {
          if (isConflict(error)) {
            setConflict(true)
            setReloading(true)
            void onReload().finally(() => setReloading(false))
          }
        },
      },
    )
  }

  const field = (label: string, children: React.ReactNode) => (
    <div className="grid gap-0.5">
      <span className="text-xs font-medium text-ink-2">{label}</span>
      {children}
    </div>
  )
  return (
    <form
      className="grid gap-2 rounded-md border border-pine bg-pine-soft/40 p-3"
      noValidate
      aria-label="追加联系记录"
      data-panel="contact"
      onSubmit={(e) => {
        e.preventDefault()
        confirm()
      }}
    >
      <h4 className="text-sm font-semibold">追加联系记录</h4>
      <p className="text-xs text-ink-2">{CONTACT_INTENT_NOTE}带当前版本（第 {supplier.version} 版）提交。</p>
      {field('联系时间 *（北京时间，不能晚于现在）', (
        <Input type="datetime-local" value={values.at} disabled={submit.isPending} onChange={(e) => set('at', e.target.value)} aria-invalid={invalid?.some((p) => p.includes('时间')) || undefined} />
      ))}
      {field('联系方式 *', (
        <select value={values.method} disabled={submit.isPending} onChange={(e) => set('method', e.target.value)} className={control} aria-label="联系方式">
          {CONTACT_METHODS.map((method) => <option key={method} value={method}>{CONTACT_METHOD_LABEL[method] ?? method}</option>)}
        </select>
      ))}
      {field('联系结果 *', (
        <textarea rows={3} value={values.result} disabled={submit.isPending} onChange={(e) => set('result', e.target.value)} className={`${control} h-auto py-1.5`} aria-invalid={invalid?.includes('请填写联系结果') || undefined} />
      ))}
      {field('证据引用（邮件、聊天记录等的可核对引用）', (
        <Input type="text" value={values.evidence_ref} disabled={submit.isPending} onChange={(e) => set('evidence_ref', e.target.value)} />
      ))}
      {field('备注', <Input type="text" value={values.note} disabled={submit.isPending} onChange={(e) => set('note', e.target.value)} />)}
      <OperatorField id={operatorId} value={operator} onChange={setOperator} disabled={submit.isPending} invalid={invalid?.includes('请填写操作人')} />
      <div className="grid gap-1.5">
        <span className="text-xs font-medium text-ink-2">关联已有商机（可选）</span>
        {picked ? (
          <Picked title={picked.title} disabled={submit.isPending} onClear={() => setPicked(null)} />
        ) : choosing ? (
          <>
            <OpportunityPicker
              mode={mode}
              disabled={submit.isPending}
              onPick={(pick) => {
                setPicked(pick)
                setChoosing(false)
              }}
            />
            <Button type="button" variant="ghost" size="xs" disabled={submit.isPending} onClick={() => setChoosing(false)}>取消选择</Button>
          </>
        ) : (
          <Button type="button" variant="outline" size="xs" disabled={submit.isPending} onClick={() => setChoosing(true)}>选择商机</Button>
        )}
      </div>
      {invalid !== null && invalid.length > 0 && (
        <ul className="grid gap-0.5 text-xs text-brick" role="alert">
          {invalid.map((problem) => <li key={problem}>{problem}</li>)}
        </ul>
      )}
      {conflict && (
        <p role="alert" className="rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">
          档案已被更新，正在重新读取。请核对最新记录后重新提交。
          {reloading ? ' 正在读取…' : ` 当前为第 ${supplier.version} 版，表单内容已保留。`}
        </p>
      )}
      {submit.error !== null && <SubmitError error={submit.error} />}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={submit.isPending}>{submit.isPending ? '正在保存…' : '保存联系记录'}</Button>
        <Button type="button" variant="outline" disabled={submit.isPending} onClick={onClose}>返回</Button>
      </div>
    </form>
  )
}

/** 关联已有报价：先选商机，再选该商机已有的 M5 报价事件；已关联的不再列出，能否关联由服务端校验 */
function QuoteLinker({ mode, supplier, onReload, onClose, onDone }: {
  mode: DataMode
  supplier: AdminSupplierDetail
  onReload: () => Promise<unknown>
  onClose: () => void
  onDone: (label: string) => void
}) {
  const submit = useLinkQuote(mode, supplier.supplier_id)
  const operatorId = useId()
  const [operator, setOperator] = useState('')
  const [operatorMissing, setOperatorMissing] = useState(false)
  const [picked, setPicked] = useState<{ id: string; title: string } | null>(null)
  const [eventId, setEventId] = useState('')
  const [missing, setMissing] = useState(false)
  const [conflict, setConflict] = useState(false)
  const [reloading, setReloading] = useState(false)
  const detail = useManageOpportunityDetail(mode, picked?.id, picked !== null)
  const current = detail.data?.data
  // 已关联的报价事件不再列出；本商机一条都没有时给出到 M5 登记的入口
  const events = current ? quoteEvents(current).filter((event) => !supplier.quotes.some((quote) => quote.event_id === event.event_id)) : []

  const confirm = () => {
    if (!picked) return
    if (!eventId) {
      setMissing(true)
      return
    }
    const event = events.find((candidate) => candidate.event_id === eventId)
    if (!event) return
    setOperatorMissing(!operator.trim())
    if (!operator.trim()) return
    submit.mutate(
      { link: event, version: supplier.version, operator },
      {
        onSuccess: () => {
          onDone('报价关联')
          onClose()
        },
        onError: (error) => {
          if (isConflict(error)) {
            setConflict(true)
            setReloading(true)
            void onReload().finally(() => setReloading(false))
          }
        },
      },
    )
  }

  return (
    <section className="grid gap-2 rounded-md border border-pine bg-pine-soft/40 p-3" aria-labelledby="sp-link-title" data-panel="quote">
      <h4 id="sp-link-title" className="text-sm font-semibold">关联已有报价</h4>
      <p className="text-xs text-ink-2">报价只来自当前工作台已有的 M5 报价事件；这里不改写报价，带当前版本（第 {supplier.version} 版）提交。</p>
      {picked === null ? (
        <OpportunityPicker mode={mode} disabled={submit.isPending} onPick={setPicked} />
      ) : (
        <>
          <Picked title={picked.title} disabled={submit.isPending} onClear={() => { setPicked(null); setEventId('') }} />
          {detail.isError ? (
            <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="商机详情加载失败" />
          ) : !current ? (
            <p className="text-xs text-ink-2" aria-busy="true">正在读取商机的报价…</p>
          ) : events.length === 0 ? (
            <div className="grid gap-1.5 text-xs text-ink-2">
              <p>该商机没有可关联的报价事件（还没有报价，或已有的都已关联）。</p>
              <Link to={opportunityTo(mode, picked.id)} className="rounded underline underline-offset-2 hover:text-pine focus-visible:outline-pine">
                去商机中心登记新报价：在商机详情里登记「供应商报价」后，回到这里关联。
              </Link>
            </div>
          ) : (
            <fieldset className="grid gap-1" disabled={submit.isPending}>
              <legend className="mb-1 text-xs font-medium text-ink-2">选择报价事件 *</legend>
              {events.map((event) => (
                <label key={event.event_id} className="flex items-start gap-2 text-[13px]">
                  <input
                    type="radio"
                    name="sp-quote-event"
                    value={event.event_id}
                    checked={eventId === event.event_id}
                    onChange={() => {
                      setEventId(event.event_id)
                      setMissing(false)
                    }}
                    className="mt-1 accent-pine"
                  />
                  <span className="min-w-0 break-words">
                    {event.summary ?? `报价 ${event.event_id}`}
                    <span className="block text-xs text-ink-3">{event.event_id}{event.task_id !== null && ` · 任务 #${event.task_id}`}</span>
                  </span>
                </label>
              ))}
            </fieldset>
          )}
          <OperatorField id={operatorId} value={operator} onChange={setOperator} disabled={submit.isPending} invalid={operatorMissing} />
          {missing && <p role="alert" className="text-xs text-brick">请选择要关联的报价</p>}
          {conflict && (
            <p role="alert" className="rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">
              档案已被更新，正在重新读取。请核对最新记录后重新提交。
              {reloading ? ' 正在读取…' : ` 当前为第 ${supplier.version} 版，所选报价已保留。`}
            </p>
          )}
          {submit.error !== null && <SubmitError error={submit.error} />}
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" disabled={submit.isPending || events.length === 0} onClick={confirm}>
              {submit.isPending ? '正在保存…' : '确认关联'}
            </Button>
            <Button type="button" variant="outline" disabled={submit.isPending} onClick={onClose}>返回</Button>
          </div>
        </>
      )}
    </section>
  )
}

export function SupplierDrawer({ mode, selectedId, access }: { mode: DataMode; selectedId: string | null; access: SupplierAccess }) {
  const [params, setParams] = useSearchParams()
  const detail = useSupplierDetail(mode, selectedId ?? undefined, access.readable)
  const close = () => setParams((prev) => { prev.delete('selected'); return prev }, { preventScrollReset: true })
  // 来源列表的筛选与页码：编辑档案往返时原样带回
  const from = patchSearch(params, { selected: undefined }).toString()
  const editTo = selectedId === null ? null : {
    pathname: `/resources/${encodeURIComponent(selectedId)}/edit`,
    search: withMode(mode, from ? `from=${encodeURIComponent(from)}` : '') || undefined,
  }

  // 面板与提示只按供应商 id 归属。关掉抽屉（selected 从有到无）就是结束这一轮操作：
  // Esc、点遮罩与浏览器返回都只是去掉 selected，不经过面板自己的回调，不复位的话重新打开同一档案会残留上次的表单与提示
  const [panel, setPanel] = useState<'contact' | 'quote' | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [openId, setOpenId] = useState(selectedId)
  if (openId !== selectedId) {
    setOpenId(selectedId)
    if (selectedId === null) {
      setPanel(null)
      setNotice(null)
    }
  }

  const current = detail.data?.data
  const source = access.writable
    ? `${adminBadgeName(access.origin) ?? '管理工作台'}${current ? ` · 第 ${current.version} 版` : ''}`
    : '示例数据 · 模拟'

  let body: React.ReactNode
  if (!access.readable) {
    body = <p role="note" className={noteBox}>{access.note}</p>
  } else if (detail.isError) {
    body =
      detail.error instanceof ApiError && detail.error.status === 404 ? (
        <EmptyCard title="找不到该供应商" action={<Button variant="outline" size="sm" onClick={close}>返回列表</Button>}>
          该档案不存在或已被删除。请从列表重新打开，或按名称搜索。
        </EmptyCard>
      ) : (
        <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="供应商详情加载失败" />
      )
  } else if (current) {
    body = (
      <>
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px]">
          {([['品类', current.category], ['地区', current.region], ['联系人', current.contact_person], ['联系方式', current.contact_method]] as const).map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-ink-2">{label}</dt>
              <dd className="min-w-0 break-words">{value ?? <Unknown />}</dd>
            </div>
          ))}
          <dt className="text-ink-2">备注</dt>
          <dd className="min-w-0 whitespace-pre-wrap break-words">{current.notes ?? <Unknown />}</dd>
          <dt className="text-ink-2">别名与曾用名</dt>
          <dd className="min-w-0 break-words">{current.also_known_as.length > 0 ? current.also_known_as.join('、') : '无'}</dd>
          <dt className="text-ink-2">最近更新</dt>
          <dd className="tabular-nums">{formatBeijing(current.updated_at)} 北京时间</dd>
        </dl>
        {access.writable && editTo !== null && (
          <div>
            <Button variant="outline" size="sm" nativeButton={false} render={<Link to={editTo} />}>编辑档案</Button>
          </div>
        )}

        <section aria-labelledby="sp-contacts">
          <h3 id="sp-contacts" className={heading}>联系历史 <span className="font-normal">共 {current.contact_count} 条{countNote(current.contact_count, current.contacts.length)}</span></h3>
          <p className={noteBox}>{CONTACT_INTENT_NOTE}</p>
          {current.contacts.length === 0 ? (
            <p className="mt-2 text-[13px] text-ink-2">还没有联系记录。</p>
          ) : (
            <ol className="mt-2 list-none border-l border-border pl-3.5">
              {current.contacts.map((record) => (
                <li key={record.contact_id} className="relative pb-3 text-[13px] last:pb-0">
                  <span className="absolute top-1.5 -left-[17px] size-[7px] rounded-full bg-pine" aria-hidden />
                  <span className="block text-xs text-ink-3">{formatBeijing(record.at)} 北京时间 · {CONTACT_METHOD_LABEL[record.method]}</span>
                  <span className="block break-words">{record.result}</span>
                  {record.contact_person !== null && <span className="block text-xs text-ink-2">联系人：{record.contact_person}</span>}
                  <span className="block text-xs text-ink-2">证据：{record.evidence_ref ?? <Unknown />}</span>
                  <span className="block text-xs text-ink-2">商机：<OpportunityRef mode={mode} id={record.opportunity_id} title={record.opportunity_title} /></span>
                  {record.note !== null && <span className="block text-xs text-ink-2">备注：{record.note}</span>}
                </li>
              ))}
            </ol>
          )}
          {access.writable && panel !== 'contact' && (
            <div className="mt-2">
              <Button variant="outline" size="sm" onClick={() => { setNotice(null); setPanel('contact') }}>追加联系记录</Button>
            </div>
          )}
        </section>

        <section aria-labelledby="sp-quotes">
          <h3 id="sp-quotes" className={heading}>报价对照 <span className="font-normal">已关联 {current.quote_count} 条{countNote(current.quote_count, current.quotes.length)} · 未知值保留未知</span></h3>
          {current.quotes.length === 0 ? (
            <p className="text-[13px] text-ink-2">还没有关联的报价。</p>
          ) : (
            <ul className="grid gap-3">
              {current.quotes.map((quote, index) => (
                <li key={quote.link_id} className="rounded-md border border-border p-3">
                  <p className="mb-1.5 text-[13px] font-medium">报价 {index + 1}</p>
                  <Table className="text-[13px]">
                    <TableBody>
                      {QUOTE_FIELDS.map(({ key, label }) => (
                        <TableRow key={key}>
                          <TableHead className="w-32 py-1.5 font-normal text-ink-2">{label}</TableHead>
                          <TableCell className="py-1.5 break-words">{quoteText(quote, key) ?? <Unknown />}</TableCell>
                        </TableRow>
                      ))}
                      <TableRow>
                        <TableHead className="w-32 py-1.5 font-normal text-ink-2">关联商机</TableHead>
                        <TableCell className="py-1.5"><OpportunityRef mode={mode} id={quote.opportunity_id} title={quote.opportunity_title} /></TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </li>
              ))}
            </ul>
          )}
          {access.writable && panel !== 'quote' && (
            <p className="mt-2 flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" onClick={() => { setNotice(null); setPanel('quote') }}>关联已有报价</Button>
              <Link to={{ pathname: '/opportunities', search: withMode(mode) || undefined }} className="rounded text-xs underline underline-offset-2 hover:text-pine focus-visible:outline-pine">
                登记新报价：到商机中心的商机详情登记「供应商报价」
              </Link>
            </p>
          )}
        </section>

        {panel !== null && (
          <div className="mt-2">
            {panel === 'contact' ? (
              <ContactForm
                key="contact"
                mode={mode}
                supplier={current}
                onReload={() => detail.refetch()}
                onClose={() => setPanel(null)}
                onDone={(label) => setNotice(label)}
              />
            ) : (
              <QuoteLinker
                key="quote"
                mode={mode}
                supplier={current}
                onReload={() => detail.refetch()}
                onClose={() => setPanel(null)}
                onDone={(label) => setNotice(label)}
              />
            )}
          </div>
        )}
        {notice !== null && panel === null && (
          <p role="status" className="rounded-md border border-pine bg-pine-soft px-3 py-2 text-[13px] text-pine">
            已登记：{notice}。详情与列表已按服务端结果刷新。
          </p>
        )}
      </>
    )
  } else {
    body = <p className="text-[13px] text-ink-2" aria-busy="true">正在读取档案…</p>
  }

  return (
    <Sheet open={selectedId !== null} onOpenChange={(open) => { if (!open) close() }}>
      <SheetContent
        className="gap-4 overflow-y-auto p-5"
        // 行内样式覆盖组件自带的 w-3/4：手机全宽，宽屏最宽 28rem
        style={{ width: '100%', maxWidth: 'min(28rem, 100vw)' }}
        showCloseButton={false}
      >
        {selectedId !== null && (
          <>
            <SheetHeader className="pr-10">
              <SheetTitle className="text-lg leading-snug">{current?.name ?? '供应商详情'}</SheetTitle>
              <SheetDescription>{current ? `${current.supplier_id} · ${source}` : selectedId}</SheetDescription>
            </SheetHeader>
            {access.writable ? (
              <p className={noteBox} data-manage="true">{SUPPLIER_MANAGE_NOTE}</p>
            ) : access.samples ? (
              <p className="rounded-md bg-amber-soft px-3 py-2 text-xs text-amber" data-sample="true">{SUPPLIER_SAMPLE_NOTE}</p>
            ) : null}
            {body}
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
