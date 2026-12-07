import { Fragment, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { createColumnHelper, rowPaginationFeature, rowSortingFeature, tableFeatures, useTable, } from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, LoaderCircle, Search, X } from 'lucide-react'
import {
  ORDERS,
  PATH_LABEL,
  PATH_TYPES,
  SORTS,
  STATUSES,
  statusLabel,
  isRealItem,
  isRealPage,
  type DataMode,
  type ListItem,
  type OpportunityQuery,
  type PathType,
  type Status,
  type SortField,
} from '@/api'
import { formatBeijing } from '@/lib/utils'
import { useOpportunities } from '@/hooks'
import { useDataMode, withMode } from '@/data-mode'
import { useReportMeta } from '@/meta-context'
import { PathBadge, StatusBadge } from '@/components/badges'
import { EmptyCard, QueryState } from '@/components/data-state'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { OpportunityDrawer } from './opportunity-drawer'

const PAGE_SIZES = [10, 20, 50] as const
const ALL = 'all'
const DENSITY_KEY = 'pigsy.tableDensity'
// 类名必须是完整的静态字符串，Tailwind 才会生成对应样式
const DENSITY_CLASS = {
  compact: '[&_td]:py-1 [&_th]:py-1',
  standard: '[&_td]:py-2.5 [&_th]:py-2',
} as const

function isOneOf<T extends string>(values: readonly T[], value: string | null): T | undefined {
  return values.find((v) => v === value)
}

/** 筛选、排序、分页与选中项全部放在 URL，深链、刷新与返回都能还原 */
function readQuery(params: URLSearchParams): OpportunityQuery {
  const size = Number(params.get('page_size'))
  return {
    q: params.get('q') || undefined,
    path_type: isOneOf(PATH_TYPES, params.get('path_type')),
    status: isOneOf(STATUSES, params.get('status')),
    today_only: params.get('today_only') === 'true',
    active_only: params.get('active_only') === 'true',
    batch_id: params.get('batch_id') || undefined,
    page: Math.max(1, Number.parseInt(params.get('page') ?? '', 10) || 1),
    page_size: (PAGE_SIZES as readonly number[]).includes(size) ? size : 20,
    sort: isOneOf(SORTS, params.get('sort')) ?? 'created_at',
    order: isOneOf(ORDERS, params.get('order')) ?? 'desc',
  }
}

type Params = Record<string, string | boolean | number | undefined>
function writeParams(prev: URLSearchParams, patch: Params): URLSearchParams {
  const next = new URLSearchParams(prev)
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined || value === false || value === '') next.delete(key)
    else next.set(key, String(value))
  }
  return next
}

const features = tableFeatures({ rowPaginationFeature, rowSortingFeature })
const helper = createColumnHelper<typeof features, ListItem>()
const EMPTY: ListItem[] = []

/** 真实行与演示行的路径、状态都是契约枚举，运行时校验已保证 */
const pathType = (item: ListItem): PathType => item.path_type as PathType
const statusType = (item: ListItem): Status => item.status as Status

const columnsFor = (mode: DataMode) => helper.columns([
  helper.accessor('title', {
    header: '商机',
    cell: ({ row, getValue }) => (
      <>
        <span className="font-semibold">{getValue()}</span>
        <span className="block text-xs text-ink-3">
          {row.original.id}
          {isRealItem(row.original) && ` · ${row.original.batch_label} · ${row.original.source}`}
        </span>
      </>
    ),
  }),
  helper.accessor('path_type', {
    header: '路径',
    enableSorting: false,
    cell: ({ row }) => <PathBadge type={pathType(row.original)} />,
  }),
  helper.accessor('status', {
    header: '状态',
    enableSorting: false,
    cell: ({ row }) => <StatusBadge status={statusType(row.original)} mode={mode} />,
  }),
  helper.accessor('created_at', {
    header: '入池时间',
    cell: ({ getValue }) => <span className="tabular-nums whitespace-nowrap">{formatBeijing(getValue())}</span>,
  }),
  helper.accessor('summary', { header: '摘要', enableSorting: false, cell: ({ getValue }) => <span className="block min-w-[16rem] text-ink-2 whitespace-normal">{getValue()}</span> }),
])

const columns = columnsFor('demo')

const REAL_COLUMNS = columnsFor('real')

const FILTER_KEYS = ['q', 'path_type', 'status', 'today_only', 'active_only', 'batch_id'] as const

export function OpportunitiesPage() {
  const [params, setParams] = useSearchParams()
  const mode = useDataMode()
  const key = params.toString()
  const query = useMemo(() => readQuery(new URLSearchParams(key)), [key])
  const update = (patch: Params, resetPage = true) =>
    setParams((prev) => writeParams(prev, resetPage ? { page: undefined, ...patch } : patch), { preventScrollReset: true })
  const clear = () => setParams((prev) => writeParams(prev, { q: undefined, path_type: undefined, status: undefined, today_only: undefined, active_only: undefined, batch_id: undefined, page: undefined }), { preventScrollReset: true })

  // 搜索输入先留在本地，停顿后再写入 URL，避免每敲一个字就发请求
  const [draft, setDraft] = useState(query.q ?? '')
  useEffect(() => setDraft(query.q ?? ''), [query.q])
  useEffect(() => {
    const next = draft.trim() || undefined
    const timer = setTimeout(() => {
      if (next !== query.q) setParams((prev) => writeParams(prev, { q: next, page: undefined }), { preventScrollReset: true })
    }, 300)
    return () => clearTimeout(timer)
  }, [draft, query.q, setParams])

  const [density, setDensity] = useState<'standard' | 'compact'>(() => (localStorage.getItem(DENSITY_KEY) === 'compact' ? 'compact' : 'standard'))
  const toggleDensity = () => setDensity((d) => { localStorage.setItem(DENSITY_KEY, d === 'compact' ? 'standard' : 'compact'); return d === 'compact' ? 'standard' : 'compact' })

  const result = useOpportunities(mode, query)
  useReportMeta(result.data?.meta, result.isError)
  const selectedId = params.get('selected')
  const page = result.data?.data
  const items: ListItem[] = page?.items ?? EMPTY
  const selectedItem = items.find((i) => i.id === selectedId)
  // 真实模式按批次筛选；只有一个批次时不显示选择器
  const batches = mode === 'real' && page && isRealPage(page) ? page.batches : []

  const table = useTable({
    features,
    columns: mode === 'real' ? REAL_COLUMNS : columns,
    data: items,
    rowCount: result.data?.data.total,
    manualPagination: true,
    manualSorting: true,
    enableSortingRemoval: false,
    state: {
      pagination: { pageIndex: query.page - 1, pageSize: query.page_size },
      sorting: [{ id: query.sort, desc: query.order === 'desc' }],
    },
    onPaginationChange: (next) => {
      const value = typeof next === 'function' ? next({ pageIndex: query.page - 1, pageSize: query.page_size }) : next
      update({ page_size: value.pageSize }, false)
    },
    onSortingChange: (next) => {
      const value = typeof next === 'function' ? next([{ id: query.sort, desc: query.order === 'desc' }]) : next
      const first = value[0]
      if (!first || !isOneOf(SORTS, first.id)) return
      update({ sort: first.id, order: first.desc ? 'desc' : 'asc' })
    },
  })

  const total = result.data?.data.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / query.page_size))
  const filtered = FILTER_KEYS.some((k) => params.has(k))

  // 以下是渲染函数而非组件，避免在渲染期间创建组件导致状态重置
  const renderSortHead = (id: SortField, label: string) => {
    const header = table.getHeaderGroups()[0]?.headers.find((h) => h.column.id === id)
    if (!header) return null
    const desc = query.sort === id && query.order === 'desc'
    return (
      <TableHead aria-sort={query.sort === id ? (desc ? 'descending' : 'ascending') : 'none'}>
        <button
          type="button"
          onClick={header.column.getToggleSortingHandler()}
          className="inline-flex items-center gap-1 rounded hover:text-foreground focus-visible:outline-pine"
        >
          {label}
          {query.sort === id ? (desc ? <ArrowDown className="size-3.5" aria-hidden /> : <ArrowUp className="size-3.5" aria-hidden />) : <ArrowUpDown className="size-3.5 text-ink-3" aria-hidden />}
          <span className="sr-only">：点击切换排序方向</span>
        </button>
      </TableHead>
    )
  }

  const renderToggle = (k: 'today_only' | 'active_only', label: string) => (
    <label className="inline-flex items-center gap-1.5 text-[13px] text-ink-2">
      <Checkbox checked={params.get(k) === 'true'} onCheckedChange={(v) => update({ [k]: v === true })} />
      {label}
    </label>
  )
  const renderPicker = <T extends PathType | Status>(k: 'path_type' | 'status', label: string, all: string, values: readonly T[], names: Record<T, string>) => (
    <Select
      items={[{ label: all, value: ALL }, ...values.map((v) => ({ label: names[v], value: v }))]}
      value={params.get(k) ?? ALL}
      onValueChange={(v) => update({ [k]: v == null || v === ALL ? undefined : String(v) })}
    >
      <SelectTrigger className="w-36" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>
        <SelectItem value={ALL}>{all}</SelectItem>
        {values.map((v) => <SelectItem key={v} value={v}>{names[v]}</SelectItem>)}
      </SelectContent>
    </Select>
  )

  const renderBatch = () => (
    batches.length > 1 && (
      <Select
        items={[{ label: '全部批次', value: ALL }, ...batches.map((b) => ({ label: b.label, value: b.batch_id }))]}
        value={params.get('batch_id') ?? ALL}
        onValueChange={(v) => update({ batch_id: v == null || v === ALL ? undefined : String(v) })}
      >
        <SelectTrigger className="w-44" aria-label="批次"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>全部批次</SelectItem>
          {batches.map((b) => <SelectItem key={b.batch_id} value={b.batch_id}>{b.label}</SelectItem>)}
        </SelectContent>
      </Select>
    )
  )

  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">商机中心</h1>
      <div className="mt-3 mb-3 flex flex-wrap items-center gap-2">
        <div className="relative min-w-0 flex-1 basis-full sm:basis-56">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <Input type="search" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="搜索标题或摘要" aria-label="搜索商机" className="pl-8" />
        </div>
        {renderPicker('path_type', '业务类型', '全部业务类型', PATH_TYPES, PATH_LABEL)}
        {renderPicker('status', '状态', '全部状态', STATUSES, Object.fromEntries(STATUSES.map((s) => [s, statusLabel(s, mode)])) as Record<Status, string>)}
        {renderBatch()}
        {/* 真实数据的「今日」是各批冻结截止所在的北京自然日，不是打开页面的日子 */}
        {renderToggle('today_only', mode === 'real' ? '仅冻结截止日新增' : '仅今日新增')}
        {renderToggle('active_only', '仅活跃')}
        {filtered && (
          <Button variant="ghost" size="sm" onClick={clear}>
            <X /> 清除筛选
          </Button>
        )}
        <Button variant="outline" size="sm" className="ml-auto" aria-pressed={density === 'compact'} onClick={toggleDensity}>
          {density === 'compact' ? '紧凑表格' : '标准表格'}
        </Button>
      </div>

      <QueryState
        query={result}
        label="商机列表"
        skeleton={
          <div className="overflow-hidden rounded-lg border border-border bg-white" aria-hidden>
            {Array.from({ length: 6 }, (_, i) => <div key={i} className="border-b border-[#e8ebe7] last:border-0"><div className="h-10 bg-muted/60" /></div>)}
          </div>
        }
      >
        {({ data, meta }) => (
          data.total === 0 ? (
            <EmptyCard title="没有符合条件的商机" action={filtered ? <Button variant="outline" size="sm" onClick={clear}>清除筛选</Button> : undefined}>
              {filtered ? '当前筛选没有匹配结果。' : '这一批还没有商机入池。'}
            </EmptyCard>
          ) : (
            <>
              {/* 标题较长时表格在容器内横向滚动，摘要列不被裁掉 */}
              <div className={`hidden overflow-x-auto rounded-lg border border-border bg-white md:block ${result.isFetching ? 'opacity-70 transition-opacity' : 'transition-opacity'}`}>
                <Table data-density={density} className={DENSITY_CLASS[density]}>
                  <TableHeader>
                    <TableRow>
                      {renderSortHead('title', '商机')}
                      {table.getHeaderGroups()[0]?.headers.filter((h) => h.column.id !== 'title').map((header) =>
                        header.column.id === 'created_at' ? (
                          <Fragment key={header.id}>{renderSortHead('created_at', '入池时间')}</Fragment>
                        ) : (
                          <TableHead key={header.id} colSpan={header.colSpan}>
                            {header.isPlaceholder ? null : (header.column.columnDef.header as string)}
                          </TableHead>
                        ),
                      )}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {table.getRowModel().rows.length === 0 && (
                      <TableRow>
                        <TableCell colSpan={5} className="text-center text-ink-2">此页没有数据，请回到前面的页。</TableCell>
                      </TableRow>
                    )}
                    {table.getRowModel().rows.map((row) => (
                      <TableRow
                        key={row.id}
                        data-state={row.original.id === selectedId ? 'selected' : undefined}
                        className="cursor-pointer border-b border-[#e8ebe7] last:border-0 hover:bg-[#f6f8f5] data-[state=selected]:bg-pine-soft"
                        onClick={(e) => {
                          if ((e.target as HTMLElement).closest('a,button')) return
                          update({ selected: row.original.id }, false)
                        }}
                      >
                        {row.getAllCells().map((cell) => (
                          <TableCell key={cell.id}>
                            {cell.column.id === 'title' ? (
                              <Link
                                to={{ search: withMode(mode, writeParams(params, { selected: row.original.id }).toString()) }}
                                aria-label={`查看商机 ${row.original.title}`}
                                className="rounded underline-offset-2 hover:underline focus-visible:outline-pine"
                              >
                                <table.FlexRender cell={cell} />
                              </Link>
                            ) : (
                              <table.FlexRender cell={cell} />
                            )}
                          </TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>

              <ul className="grid gap-2 md:hidden" aria-busy={result.isFetching}>
                {items.map((item) => (
                  <li key={item.id} className="rounded-lg border border-border bg-white px-3.5 py-2.5">
                    <Link
                      to={{ search: withMode(mode, writeParams(params, { selected: item.id }).toString()) }}
                      className="rounded font-semibold underline-offset-2 hover:underline focus-visible:outline-pine"
                    >
                      {item.title}
                    </Link>
                    <div className="mt-1.5 flex flex-wrap gap-1.5"><PathBadge type={pathType(item)} /><StatusBadge status={statusType(item)} mode={mode} /></div>
                    <p className="mt-1.5 text-[13px] text-ink-2">{item.summary}</p>
                    <p className="mt-1 text-xs text-ink-3">{item.id}{isRealItem(item) && ` · ${item.batch_label} · ${item.source}`} · {formatBeijing(item.created_at)} 入池</p>
                  </li>
                ))}
              </ul>

              <nav aria-label="分页" className="mt-3 flex flex-wrap items-center gap-2 text-[13px]">
                <Button variant="outline" size="sm" disabled={query.page <= 1} onClick={() => update({ page: query.page - 1 }, false)} aria-label="上一页"><ChevronLeft /></Button>
                <span className="tabular-nums">第 {query.page} / {pageCount} 页</span>
                <Button variant="outline" size="sm" disabled={query.page >= pageCount} onClick={() => update({ page: query.page + 1 }, false)} aria-label="下一页"><ChevronRight /></Button>
                <Select items={PAGE_SIZES.map((n) => ({ label: `每页 ${n} 条`, value: String(n) }))} value={String(query.page_size)} onValueChange={(v) => update({ page_size: Number(v) })}>
                  <SelectTrigger size="sm" aria-label="每页条数"><SelectValue /></SelectTrigger>
                  <SelectContent>{PAGE_SIZES.map((n) => <SelectItem key={n} value={String(n)}>每页 {n} 条</SelectItem>)}</SelectContent>
                </Select>
                <span className="ml-auto text-xs text-ink-2" role="status">
                  {result.isFetching && <LoaderCircle className="mr-1 inline size-3.5 animate-spin" aria-hidden />}
                  共 {total} 条 · 截至 {formatBeijing(meta.as_of)} 北京时间
                </span>
              </nav>
            </>
          )
        )}
      </QueryState>

      <OpportunityDrawer item={selectedItem} mode={mode} />
    </>
  )
}
