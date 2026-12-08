// M6 资源中心：供应商搜索列表与详情抽屉入口。筛选、分页与选中项全部放在 URL，深链、刷新与返回都能还原。
// 档案取自开放管理的工作台：演示样例只读，管理禁用与冻结实例只给说明、不读取也不显示档案。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { ChevronLeft, ChevronRight, LoaderCircle, Plus, Search, X } from 'lucide-react'
import { SUPPLIER_MANAGE_NOTE, SUPPLIER_PAGE_SIZES, SUPPLIER_SAMPLE_NOTE, patchSearch, readSupplierQuery, type AdminSupplier } from '@/api'
import { formatBeijing } from '@/lib/utils'
import { useSuppliers, useSupplierAccess, type SupplierAccess } from '@/hooks'
import { useDataMode, withMode } from '@/data-mode'
import { useReportMeta } from '@/meta-context'
import { EmptyCard, ErrorCard, QueryState } from '@/components/data-state'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { SupplierDrawer } from './supplier-drawer'

type Patch = Record<string, string | undefined>

function Unknown() {
  return <span className="text-ink-3 italic">未知</span>
}

function PageSizeSelect({ value, onChange }: { value: number; onChange: (size: number) => void }) {
  return (
    <Select items={SUPPLIER_PAGE_SIZES.map((n) => ({ label: `每页 ${n} 条`, value: String(n) }))} value={String(value)} onValueChange={(v) => onChange(Number(v))}>
      <SelectTrigger size="sm" aria-label="每页条数"><SelectValue /></SelectTrigger>
      <SelectContent>{SUPPLIER_PAGE_SIZES.map((n) => <SelectItem key={n} value={String(n)}>每页 {n} 条</SelectItem>)}</SelectContent>
    </Select>
  )
}

/** 不可读取时的说明：能力读取中、读取失败与只读实例分开；任何情形下不出现档案，也不出现新建入口 */
function AccessNote({ access }: { access: SupplierAccess }) {
  if (access.settling) return <p className="mt-3 text-[13px] text-ink-2" aria-busy="true">正在确认管理能力…</p>
  if (access.failed) return <div className="mt-3"><ErrorCard error={access.error} onRetry={access.retry} title="管理能力读取失败：未读取供应商列表，不显示档案" /></div>
  return (
    <div role="note" data-readonly="true" className="mt-3 max-w-xl rounded-lg border border-border bg-white p-4 text-sm">
      <p>{access.note}{access.reason && ` 服务端原因：${access.reason}`}</p>
      <p className="mt-2 text-[13px] text-ink-2">新建、编辑、联系登记与报价关联同样只在开放管理的工作台提供。</p>
    </div>
  )
}

export function ResourcesPage() {
  const [params, setParams] = useSearchParams()
  const mode = useDataMode()
  const key = params.toString()
  const query = useMemo(() => readSupplierQuery(new URLSearchParams(key)), [key])
  const access = useSupplierAccess(mode)
  const result = useSuppliers(mode, query, access.readable)
  useReportMeta(result.data?.meta, result.isError, access.origin, !access.readable && !access.failed)

  /** 改关键词或每页条数回到第 1 页；选中项与翻页保留其余条件 */
  const update = useCallback(
    (patch: Patch, keepPage = false) =>
      setParams((prev) => patchSearch(prev, keepPage ? patch : { page: undefined, ...patch }), { preventScrollReset: true }),
    [setParams],
  )

  // 搜索输入先留在本地，停顿后再写入 URL，避免每敲一个字就发请求
  const [draft, setDraft] = useState(query.q ?? '')
  // 地址里的关键词被外部改动（返回、清除筛选）时同步输入框；自己输入触发的那次写入与输入内容一致，不动输入框
  const [seenQ, setSeenQ] = useState(query.q)
  if (seenQ !== query.q) {
    setSeenQ(query.q)
    if ((draft.trim() || undefined) !== query.q) setDraft(query.q ?? '')
  }
  useEffect(() => {
    const next = draft.trim() || undefined
    const timer = setTimeout(() => {
      if (next !== query.q) update({ q: next })
    }, 300)
    return () => clearTimeout(timer)
  }, [draft, query.q, update])

  // 沿用工作概览里已有的来源健康入口：路由切换后把该区块滚到可见位置
  const toSources = () => {
    const scroll = (left: number) => {
      const section = document.getElementById('ov-sources')
      if (section) section.scrollIntoView?.({ block: 'start' })
      else if (left > 0) requestAnimationFrame(() => scroll(left - 1))
    }
    requestAnimationFrame(() => scroll(20))
  }

  const selectedId = params.get('selected')
  const searchWith = (patch: Patch) => withMode(mode, patchSearch(params, patch).toString()) || undefined
  // 新建往返带上来源列表的筛选与页码；回到列表时回到第 1 页，才能看到新建的档案
  const from = patchSearch(params, { selected: undefined, page: undefined }).toString()
  const createTo = { pathname: '/resources/new', search: withMode(mode, from ? `from=${encodeURIComponent(from)}` : '') || undefined }

  const page = result.data?.data
  const total = page?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / query.page_size))
  const filtered = params.has('q')
  const items: AdminSupplier[] = page?.items ?? []
  const emptyAction = access.writable ? (
    <Button variant="outline" size="sm" nativeButton={false} render={<Link to={createTo} />}>新建供应商</Button>
  ) : undefined

  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">资源中心</h1>
      <p className="mt-1 max-w-3xl text-[13px] text-ink-2">
        供应商档案、联系记录与已关联的报价。联系记录仅作人工登记，不代表已发送消息或询价；报价在商机中心登记，这里只做关联与对照。
        <Link
          to={{ pathname: '/', hash: '#ov-sources', search: withMode(mode) || undefined }}
          onClick={toSources}
          className="ml-1 rounded text-pine underline underline-offset-2 hover:text-pine-1 focus-visible:outline-pine"
        >
          来源健康见工作概览
        </Link>
      </p>
      {access.writable && (
        <p role="note" data-manage="true" className="mt-3 max-w-3xl rounded-md border border-border bg-white px-3 py-2 text-xs text-ink-2">{SUPPLIER_MANAGE_NOTE}</p>
      )}
      {access.samples && (
        <p role="note" data-sample="true" className="mt-3 max-w-3xl rounded-md bg-amber-soft px-3 py-2 text-xs text-amber">{SUPPLIER_SAMPLE_NOTE}</p>
      )}

      {access.readable ? (
        <>
          <div className="mt-3 mb-3 flex flex-wrap items-center gap-2">
            <div className="relative min-w-0 flex-1 basis-full sm:basis-64">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
              <Input type="search" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="搜索名称、品类、地区或联系人" aria-label="搜索供应商" className="pl-8" />
            </div>
            {filtered && (
              <Button variant="ghost" size="sm" onClick={() => update({ q: undefined })}>
                <X /> 清除筛选
              </Button>
            )}
            {access.writable && (
              <Button variant="outline" size="sm" className="ml-auto" nativeButton={false} render={<Link to={createTo} />}>
                <Plus /> 新建供应商
              </Button>
            )}
          </div>

          <QueryState
            query={result}
            label="供应商列表"
            skeleton={
              <div className="overflow-hidden rounded-lg border border-border bg-white" aria-hidden>
                {Array.from({ length: 5 }, (_, i) => <div key={i} className="border-b border-[#e8ebe7] last:border-0"><div className="h-10 bg-muted/60" /></div>)}
              </div>
            }
          >
            {(data) =>
              total === 0 ? (
                <EmptyCard title={filtered ? '没有匹配的供应商' : '还没有供应商档案'} action={filtered ? <Button variant="outline" size="sm" onClick={() => update({ q: undefined })}>清除筛选</Button> : emptyAction}>
                  {filtered ? '当前关键词没有匹配结果。' : access.writable ? '可以新建第一个供应商档案。' : '只有开放管理的工作台可以新建档案。'}
                </EmptyCard>
              ) : (
                <>
                  {/* 联系方式较长时表格在容器内横向滚动 */}
                  <div className={`hidden overflow-x-auto rounded-lg border border-border bg-white md:block ${result.isFetching ? 'opacity-70 transition-opacity' : 'transition-opacity'}`}>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>供应商</TableHead>
                          <TableHead>品类</TableHead>
                          <TableHead>地区</TableHead>
                          <TableHead>联系人</TableHead>
                          <TableHead>联系方式</TableHead>
                          <TableHead className="text-right">联系记录</TableHead>
                          <TableHead className="text-right">已关联报价</TableHead>
                          <TableHead>更新时间</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {items.map((item) => (
                          <TableRow
                            key={item.supplier_id}
                            data-state={item.supplier_id === selectedId ? 'selected' : undefined}
                            className="cursor-pointer border-b border-[#e8ebe7] last:border-0 hover:bg-[#f6f8f5] data-[state=selected]:bg-pine-soft"
                            onClick={(e) => {
                              if ((e.target as HTMLElement).closest('a,button')) return
                              update({ selected: item.supplier_id }, true)
                            }}
                          >
                            <TableCell className="font-semibold">
                              <Link to={{ search: searchWith({ selected: item.supplier_id }) }} aria-label={`查看供应商 ${item.name}`} className="rounded underline-offset-2 hover:underline focus-visible:outline-pine">
                                {item.name}
                              </Link>
                              <span className="block text-xs font-normal text-ink-3">{item.supplier_id}</span>
                            </TableCell>
                            <TableCell>{item.category ?? <Unknown />}</TableCell>
                            <TableCell>{item.region ?? <Unknown />}</TableCell>
                            <TableCell>{item.contact_person ?? <Unknown />}</TableCell>
                            <TableCell className="break-all">{item.contact_method ?? <Unknown />}</TableCell>
                            <TableCell className="text-right tabular-nums">{item.contact_count}</TableCell>
                            <TableCell className="text-right tabular-nums">{item.quote_count}</TableCell>
                            <TableCell className="whitespace-nowrap tabular-nums">{formatBeijing(item.updated_at)}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>

                  {/* 窄屏用卡片：字段竖排，名称仍是可聚焦的链接 */}
                  <ul className="grid gap-2 md:hidden" aria-label="供应商" aria-busy={result.isFetching}>
                    {items.map((item) => (
                      <li key={item.supplier_id} className="rounded-lg border border-border bg-white px-3.5 py-2.5">
                        <Link to={{ search: searchWith({ selected: item.supplier_id }) }} className="rounded font-semibold underline-offset-2 hover:underline focus-visible:outline-pine">
                          {item.name}
                        </Link>
                        <span className="mt-1 block text-xs text-ink-3">{item.supplier_id} · {formatBeijing(item.updated_at)} 更新</span>
                        <span className="mt-1.5 block text-[13px]">
                          品类 {item.category ?? '未知'} · 地区 {item.region ?? '未知'} · 联系人 {item.contact_person ?? '未知'}
                        </span>
                        <span className="block text-[13px] text-ink-2">联系记录 {item.contact_count} 条 · 已关联报价 {item.quote_count} 条</span>
                      </li>
                    ))}
                  </ul>

                  <nav aria-label="分页" className="mt-3 flex flex-wrap items-center gap-2 text-[13px]">
                    <Button variant="outline" size="sm" disabled={query.page <= 1} onClick={() => update({ page: String(query.page - 1) }, true)} aria-label="上一页"><ChevronLeft /></Button>
                    <span className="tabular-nums">第 {query.page} / {pageCount} 页</span>
                    <Button variant="outline" size="sm" disabled={query.page >= pageCount} onClick={() => update({ page: String(query.page + 1) }, true)} aria-label="下一页"><ChevronRight /></Button>
                    <PageSizeSelect value={query.page_size} onChange={(size) => update({ page_size: String(size) })} />
                    <span className="ml-auto text-xs text-ink-2" role="status">
                      {result.isFetching && <LoaderCircle className="mr-1 inline size-3.5 animate-spin" aria-hidden />}
                      共 {total} 条 · 截至 {formatBeijing(data.meta.as_of)} 北京时间
                    </span>
                  </nav>
                </>
              )
            }
          </QueryState>
        </>
      ) : (
        <AccessNote access={access} />
      )}

      <SupplierDrawer mode={mode} selectedId={selectedId} access={access} />
    </>
  )
}
