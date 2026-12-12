import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { createColumnHelper, rowPaginationFeature, rowSortingFeature, tableFeatures, useTable, } from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, LoaderCircle, Search, X } from 'lucide-react'
import {
  LOADED_PARAM,
  OPPORTUNITY_VIEWS,
  SCOUT_PARAM,
  VIEW_LABEL,
  boardGroups,
  continueInList,
  formatLoaded,
  parseLoaded,
  readView,
  ORDERS,
  PATH_LABEL,
  PATH_TYPES,
  SORTS,
  STATUSES,
  statusLabel,
  apiFor,
  isManagePage,
  isRealItem,
  isRealPage,
  type DataMode,
  type ListItem,
  type OpportunityQuery,
  type SortOrder,
  type PathType,
  type Status,
  type SortField,
} from '@/api'
import { formatBeijing } from '@/lib/utils'
import { boardColumns, boardPages, useAdminCapability, useDemandLeads, useOpportunities, useOpportunityBoard, type OpportunityResult } from '@/hooks'
import { isDemandId, displayQuestion, displayTitle, materialOf, materialSourceLine, type DemandLeadItem } from '@/api'
import { useDataMode, withMode } from '@/data-mode'
import { useReportMeta } from '@/meta-context'
import { PathBadge, StatusBadge } from '@/components/badges'
import { Badge } from '@/components/ui/badge'
import { OpportunityThumbnail } from '@/components/opportunity-thumbnail'
import { EmptyCard, ErrorCard, QueryState } from '@/components/data-state'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { OpportunityDrawer, type DrawerPanel } from './opportunity-drawer'
import { OpportunityBoard } from './opportunity-board'
import { DemandLeadDrawer } from './demand-lead-drawer'

const PAGE_SIZES = [10, 20, 50] as const
const ALL = 'all'
const DENSITY_KEY = 'pigsy.tableDensity'
type Density = 'standard' | 'compact'
// 类名必须是完整的静态字符串，Tailwind 才会生成对应样式
const DENSITY_CLASS: Record<Density, string> = {
  compact: '[&_td]:py-1 [&_th]:py-1',
  standard: '[&_td]:py-2.5 [&_th]:py-2',
}
/** 默认紧凑；只有用户明确选过“标准”才用标准 */
const readDensity = (): Density => (localStorage.getItem(DENSITY_KEY) === 'standard' ? 'standard' : 'compact')

function isOneOf<T extends string>(values: readonly T[], value: string | null): T | undefined {
  return values.find((v) => v === value)
}

/** 筛选、排序、分页与选中项全部放在 URL，深链、刷新与返回都能还原；列表与看板共用同一份 */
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
    cell: ({ row, getValue }) => {
      // I4 复验：有可信业务资料的行按样稿口径展示业务标题、平台 · 发布者与当前核查问题；
      // 技术 ID、批次与连接器名不进首屏（在抽屉的追溯信息里）
      const material = materialOf(row.original)
      const source = material ? materialSourceLine(material.source) : null
      const question = material ? displayQuestion({ material }) : null
      const shownTitle = material ? displayTitle({ material, title: getValue() }) || getValue() : getValue()
      return (
        <span className="flex min-w-0 items-start gap-2.5">
          <OpportunityThumbnail item={row.original} size="sm" className="mt-0.5" />
          <span className="min-w-0">
            <span className="block font-semibold">{shownTitle}</span>
            {material && source ? (
              <span className="block text-xs text-ink-3">{source.platform}{source.publisher && ` · ${source.publisher}`}</span>
            ) : (
              <span className="block text-xs text-ink-3">
                {row.original.id}
                {isRealItem(row.original) && ` · ${row.original.batch_label} · ${row.original.source}`}
              </span>
            )}
            {material && question && <span className="block text-xs text-ink-2">下一步：{question}</span>}
          </span>
        </span>
      )
    },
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

const FILTER_KEYS = ['q', 'path_type', 'status', 'today_only', 'active_only', 'batch_id', SCOUT_PARAM] as const
// 这些参数不改变数据范围，看板已加载的页保持；其余任何变化都收回到每组第 1 页
const KEEPS_LOADED: readonly string[] = ['view', 'selected', 'page', LOADED_PARAM, 'mode']

type Update = (patch: Params, resetPage?: boolean) => void

const SORT_OPTIONS: { value: string; label: string; sort: SortField; order: SortOrder }[] = [
  { value: 'created_at-desc', label: '入池时间 · 由新到旧', sort: 'created_at', order: 'desc' },
  { value: 'created_at-asc', label: '入池时间 · 由旧到新', sort: 'created_at', order: 'asc' },
  { value: 'title-asc', label: '标题 · 正序', sort: 'title', order: 'asc' },
  { value: 'title-desc', label: '标题 · 倒序', sort: 'title', order: 'desc' },
]

/** 看板没有表头可点，排序由同一组选项给出；写入的仍是列表共用的 sort / order 参数 */
function SortSelect({ sort, order, onChange }: { sort: SortField; order: SortOrder; onChange: (sort: SortField, order: SortOrder) => void }) {
  return (
    <Select
      items={SORT_OPTIONS.map((option) => ({ label: option.label, value: option.value }))}
      value={`${sort}-${order}`}
      onValueChange={(v) => {
        const next = SORT_OPTIONS.find((option) => option.value === v)
        if (next) onChange(next.sort, next.order)
      }}
    >
      <SelectTrigger size="sm" className="w-44" aria-label="排序"><SelectValue /></SelectTrigger>
      <SelectContent>{SORT_OPTIONS.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
    </Select>
  )
}

function PageSizeSelect({ value, onChange, label }: { value: number; onChange: (size: number) => void; label: string }) {
  return (
    <Select items={PAGE_SIZES.map((n) => ({ label: `每页 ${n} 条`, value: String(n) }))} value={String(value)} onValueChange={(v) => onChange(Number(v))}>
      <SelectTrigger size="sm" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{PAGE_SIZES.map((n) => <SelectItem key={n} value={String(n)}>每页 {n} 条</SelectItem>)}</SelectContent>
    </Select>
  )
}

function OpportunityList({
  mode,
  query,
  params,
  result,
  selectedId,
  update,
  density,
  filtered,
  onClear,
}: {
  mode: DataMode
  query: OpportunityQuery
  params: URLSearchParams
  result: ReturnType<typeof useOpportunities>
  selectedId: string | null
  update: Update
  density: Density
  filtered: boolean
  onClear: () => void
}) {
  const page = result.data?.data
  const items: ListItem[] = page?.items ?? EMPTY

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

  return (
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
          <EmptyCard title="没有符合条件的商机" action={filtered ? <Button variant="outline" size="sm" onClick={onClear}>清除筛选</Button> : undefined}>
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
                  {table.getRowModel().rows.map((row) => {
                    const rowMaterial = materialOf(row.original)
                    const rowTitle = rowMaterial
                      ? displayTitle({ material: rowMaterial, title: row.original.title }) || row.original.title
                      : row.original.title
                    return (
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
                              aria-label={`查看商机 ${rowTitle}`}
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
                    )
                  })}
                </TableBody>
              </Table>
            </div>

            <ul className="grid gap-2 md:hidden" aria-busy={result.isFetching}>
              {items.map((item) => {
                const material = materialOf(item)
                const source = material ? materialSourceLine(material.source) : null
                const question = material ? displayQuestion({ material }) : null
                return (
                  <li key={item.id} className="rounded-lg border border-border bg-white px-3.5 py-2.5">
                    <span className="flex items-start gap-2.5">
                      <OpportunityThumbnail item={item} size="sm" className="mt-0.5" />
                      <span className="min-w-0">
                        <Link
                          to={{ search: withMode(mode, writeParams(params, { selected: item.id }).toString()) }}
                          className="rounded font-semibold underline-offset-2 hover:underline focus-visible:outline-pine"
                        >
                          {material ? displayTitle({ material, title: item.title }) || item.title : item.title}
                        </Link>
                        <span className="mt-1.5 flex flex-wrap gap-1.5"><PathBadge type={pathType(item)} /><StatusBadge status={statusType(item)} mode={mode} /></span>
                        {material && source && (
                          <span className="mt-1 block text-xs text-ink-3">{source.platform}{source.publisher && ` · ${source.publisher}`}</span>
                        )}
                        <span className="mt-1.5 block text-[13px] text-ink-2">{item.summary}</span>
                        {material && question && <span className="mt-1 block text-xs text-ink-2">下一步：{question}</span>}
                        {!material && (
                          <span className="mt-1 block text-xs text-ink-3">{item.id}{isRealItem(item) && ` · ${item.batch_label} · ${item.source}`} · {formatBeijing(item.created_at)} 入池</span>
                        )}
                      </span>
                    </span>
                  </li>
                )
              })}
            </ul>

            <nav aria-label="分页" className="mt-3 flex flex-wrap items-center gap-2 text-[13px]">
              <Button variant="outline" size="sm" disabled={query.page <= 1} onClick={() => update({ page: query.page - 1 }, false)} aria-label="上一页"><ChevronLeft /></Button>
              <span className="tabular-nums">第 {query.page} / {pageCount} 页</span>
              <Button variant="outline" size="sm" disabled={query.page >= pageCount} onClick={() => update({ page: query.page + 1 }, false)} aria-label="下一页"><ChevronRight /></Button>
              <PageSizeSelect value={query.page_size} onChange={(size) => update({ page_size: size })} label="每页条数" />
              <span className="ml-auto text-xs text-ink-2" role="status">
                {result.isFetching && <LoaderCircle className="mr-1 inline size-3.5 animate-spin" aria-hidden />}
                共 {total} 条 · 截至 {formatBeijing(meta.as_of)} 北京时间
              </span>
            </nav>
          </>
        )
      )}
    </QueryState>
  )
}

/**
 * I4 采购线首屏：需求线索（demand_* 表读模型）按样稿列展示——商机标题、来源、下一步（当前核查问题）。
 * 与工作台商机分表存放、互不计入；行打开与博主线同一布局的抽屉。无数据时整区不显示，失败只报本区错误。
 */
function DemandLeadsSection({
  mode,
  params,
  selectedId,
  update,
}: {
  mode: DataMode
  params: URLSearchParams
  selectedId: string | null
  update: Update
}) {
  const result = useDemandLeads(mode, true)
  if (result.isError) {
    return (
      <div className="mb-3">
        <ErrorCard error={result.error} onRetry={() => void result.refetch()} title="需求线索（采购线）读取失败" />
      </div>
    )
  }
  const items = result.data?.data.items ?? []
  if (!result.isSuccess || items.length === 0) return null
  const rows = (list: DemandLeadItem[]) =>
    list.map((item) => (
      <TableRow
        key={item.id}
        data-state={item.id === selectedId ? 'selected' : undefined}
        data-demand-lead={item.id}
        className="cursor-pointer border-b border-[#e8ebe7] last:border-0 hover:bg-[#f6f8f5] data-[state=selected]:bg-pine-soft"
        onClick={(e) => {
          if ((e.target as HTMLElement).closest('a,button')) return
          update({ selected: item.id }, false)
        }}
      >
        <TableCell>
          <Link
            to={{ search: withMode(mode, writeParams(params, { selected: item.id }).toString()) }}
            aria-label={`查看需求线索 ${displayTitle(item) || item.title}`}
            className="rounded underline-offset-2 hover:underline focus-visible:outline-pine"
          >
            <span className="block font-semibold">{displayTitle(item) || item.title}</span>
            {item.material ? (
              // 有业务资料：来源行给平台 · 发布者；技术 ID（批次 / 线索 id）折叠进抽屉的追溯信息
              (() => {
                const source = materialSourceLine(item.material?.source ?? null)
                return (
                  <span className="block text-xs text-ink-3">
                    {source.platform}{source.publisher && ` · ${source.publisher}`}
                  </span>
                )
              })()
            ) : (
              <span className="block text-xs text-ink-3">{item.id} · {item.batch_id} / {item.lead_id}</span>
            )}
          </Link>
        </TableCell>
        <TableCell>
          {item.material ? (() => {
            const source = materialSourceLine(item.material?.source ?? null)
            return (
              <>
                {source.platform}
                <span className="block text-xs text-ink-3">{source.publisher ?? <span className="italic">发布者未知</span>}</span>
              </>
            )
          })() : (
            <>
              {item.source_site || <span className="text-ink-3 italic">未知</span>}
              {item.publisher && <span className="block text-xs text-ink-3">{item.publisher}</span>}
            </>
          )}
        </TableCell>
        <TableCell><span className="block min-w-[14rem] text-ink-2 whitespace-normal">{displayQuestion(item)}</span></TableCell>
        <TableCell>
          <Badge variant="outline">{item.status_label}</Badge>
          <span className="mt-1 block text-xs text-ink-3">
            买家确认 {item.buyer_confirmed ? '已确认' : '未确认'} · 证据 {item.evidence_count} 条
            {item.notes_count > 0 && ` · 核查 ${item.notes_count} 条`}
          </span>
        </TableCell>
      </TableRow>
    ))
  return (
    <section aria-labelledby="demand-leads-title" className="mb-4" data-demand-section="true">
      <h2 id="demand-leads-title" className="mb-1.5 text-[15px] font-semibold tracking-tight">
        需求线索 · 采购线
        <span className="ml-2 text-xs font-normal text-ink-2">
          批次清单导入的真实运营记录；与工作台商机分列，互不计入统计
        </span>
      </h2>
      <div className="overflow-x-auto rounded-lg border border-border bg-white">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>商机标题</TableHead>
              <TableHead>来源</TableHead>
              <TableHead>下一步</TableHead>
              <TableHead>状态</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>{rows(items)}</TableBody>
        </Table>
      </div>
    </section>
  )
}

export function OpportunitiesPage() {
  const [params, setParams] = useSearchParams()
  const mode = useDataMode()
  const client = useQueryClient()
  const key = params.toString()
  const query = useMemo(() => readQuery(new URLSearchParams(key)), [key])
  const view = readView(params)
  const isBoard = view === 'board'
  const loadedKey = params.get(LOADED_PARAM)
  const loaded = useMemo(() => parseLoaded(loadedKey), [loadedKey])

  /** 改筛选、排序或每页条数时回到第 1 页并收起看板多加载的页；视图、选中项、页码与已加载页自身的变化保留它们 */
  const update = useCallback<Update>(
    (patch, resetPage = true) =>
      setParams(
        (prev) => {
          const next = writeParams(prev, resetPage ? { page: undefined, ...patch } : patch)
          if (Object.keys(patch).some((k) => !KEEPS_LOADED.includes(k))) next.delete(LOADED_PARAM)
          return next
        },
        { preventScrollReset: true },
      ),
    [setParams],
  )
  const clear = () =>
    update({ q: undefined, path_type: undefined, status: undefined, today_only: undefined, active_only: undefined, batch_id: undefined, [SCOUT_PARAM]: undefined })

  // 搜索输入先留在本地，停顿后再写入 URL，避免每敲一个字就发请求
  const [draft, setDraft] = useState(query.q ?? '')
  useEffect(() => setDraft(query.q ?? ''), [query.q])
  useEffect(() => {
    const next = draft.trim() || undefined
    const timer = setTimeout(() => {
      if (next !== query.q) update({ q: next })
    }, 300)
    return () => clearTimeout(timer)
  }, [draft, query.q, update])

  const [density, setDensity] = useState<Density>(readDensity)
  const toggleDensity = () =>
    setDensity((d) => {
      const next = d === 'compact' ? 'standard' : 'compact'
      localStorage.setItem(DENSITY_KEY, next)
      return next
    })

  // 数据来源：真实模式下先读能力发现，明确 write_enabled 才读管理商机（工作台数据），否则沿用 M3 只读列表。
  // 能力读取期间不发列表请求，避免先读一次只读列表再切到管理数据；读取失败时整页给出错误，不悄悄回退到只读列表。
  const center = apiFor(mode).opportunityCenter
  const capability = useAdminCapability(mode)
  const centerUsable = center !== undefined && apiFor(mode).manage !== undefined
  const manage = centerUsable && capability.data?.write_enabled === true
  const settling = centerUsable && capability.isPending
  const capabilityFailed = centerUsable && capability.isError
  const origin = manage ? (capability.data?.replay_only ? 'replay' : 'workbench') : null

  // 按探测定位只走管理商机：只读列表会忽略该参数，结果不能当作该探测的商机。管理接口必须回显同一范围才展示
  const scoutId = params.get(SCOUT_PARAM) || undefined
  const scoutQuery = useMemo(() => (scoutId && manage && center ? center.scoutQuery(scoutId) : undefined), [center, manage, scoutId])
  const scopedQuery = useMemo(() => (scoutQuery ? { ...query, ...scoutQuery } : query), [query, scoutQuery])
  const scoutUnsupported = scoutId !== undefined && !manage && !settling && !capabilityFailed
  const readable = !settling && !capabilityFailed && !scoutUnsupported

  const { status: statusFilter, active_only: activeOnly } = query
  const groups = useMemo(() => boardGroups(statusFilter, activeOnly), [statusFilter, activeOnly])
  const pages = useMemo(() => boardPages(groups, loaded), [groups, loaded])
  const result = useOpportunities(mode, scopedQuery, readable && !isBoard, manage)
  const boardResults = useOpportunityBoard(mode, scopedQuery, groups, loaded, readable && isBoard, manage)
  const boardCols = boardColumns(groups, pages, boardResults, query.page_size)
  // 真实模式的批次选项取自该模式下任意一份已缓存的列表响应（列表或任一分组）：重新请求期间
  // 看板没有占位数据，若只看当前响应，批次选择器会在每次改筛选时被卸载再挂载。只有一个批次时不显示选择器
  const cachedPage = client
    .getQueriesData<OpportunityResult>({ queryKey: ['opportunities', mode] })
    .map(([, cached]) => cached?.data)
    .find((page) => page !== undefined && (isRealPage(page) || isManagePage(page)))
  const batches = mode === 'real' && cachedPage ? cachedPage.batches : []
  const managePages = [result.data?.data, ...boardResults.map((slot) => slot.data?.data)].filter(isManagePage)
  const scoutPage = managePages.find((page) => page.scout_id === scoutId)
  // 响应必须回显同一探测范围；不是管理响应或没有回显都视为未确认
  const echoed = (page: OpportunityResult['data'] | undefined): boolean => isManagePage(page) && center!.scoutScopeOf(page) === scoutId
  const scopeMismatch =
    scoutId !== undefined && manage && (
      (!isBoard && result.data !== undefined && !echoed(result.data.data)) ||
      (isBoard && boardResults.some((slot) => slot.data !== undefined && !echoed(slot.data.data)))
    )
  const scoutBlocked = scoutUnsupported || scopeMismatch

  const boardMeta = boardResults.find((slot) => slot.data !== undefined)?.data?.meta
  useReportMeta(
    isBoard ? boardMeta : result.data?.meta,
    isBoard ? boardMeta === undefined && boardResults.some((slot) => slot.isError) : result.isError,
    origin,
    // 能力读取中、读取失败或接口不支持按探测定位时整页不读取，页头不写成“读取中”
    settling || capabilityFailed || scoutUnsupported,
  )

  const selectedId = params.get('selected')
  const selectedItem = (isBoard ? boardCols.flatMap((column) => column.items) : result.data?.data.items ?? EMPTY).find((i) => i.id === selectedId)

  // 拖放的本地预演，不改查询缓存：确认面板结束前，卡片在源列不显示、在目标列顶部显示占位。
  // 未成功（失败、返回或关闭抽屉）即撤掉占位，卡片回到源列原位置；成功后等各列按服务端刷新完再撤，卡片落在新列。
  type Moving = { id: string; to: Status; phase: 'confirm' } | { id: string; to: Status; phase: 'done'; at: number }
  const [moving, setMoving] = useState<Moving | null>(null)
  const [panel, setPanel] = useState<DrawerPanel | null>(null)
  // 关掉抽屉（地址里的 selected 从有到无）就是取消这一轮拖放与操作入口：Esc、点遮罩与浏览器返回都只是去掉 selected，
  // 不经过下面的任何回调；只靠下面的 selectedId 挡住显示，重新打开同一张卡片会恢复已经取消的拖放。
  // 只在 selected 真正变化时复位：拖放是先记下预演、地址随后才更新，按 id 比对会把刚开始的拖放清掉。
  // 已提交的那一种不在这里撤：它要留到各列按服务端刷新完，卡片才落到新列
  const [openId, setOpenId] = useState(selectedId)
  if (openId !== selectedId) {
    setOpenId(selectedId)
    if (selectedId === null) {
      if (moving?.phase === 'confirm') setMoving(null)
      if (panel !== null) setPanel(null)
    }
  }
  const confirming = moving?.phase === 'confirm' && selectedId === moving.id ? moving : null
  const refreshed =
    moving?.phase === 'done' && boardCols.length > 0 && boardCols.every((column) => (column.slots[0]?.dataUpdatedAt ?? 0) >= moving.at)
  const shownMoving = confirming ?? (moving?.phase === 'done' && !refreshed ? moving : null)
  useEffect(() => {
    if (moving?.phase !== 'done') return
    // 兜底：刷新迟迟不返回（如断网）时撤掉占位，卡片按已加载的数据显示
    const timer = setTimeout(() => setMoving(null), 8000)
    return () => clearTimeout(timer)
  }, [moving])
  const drop = (id: string, to: Status) => {
    setMoving({ id, to, phase: 'confirm' })
    setPanel({ id, target: to })
    update({ selected: id }, false)
  }
  const openActions = (id: string) => {
    setPanel({ id })
    update({ selected: id }, false)
  }
  const filtered = FILTER_KEYS.some((k) => params.has(k))
  const open = (id: string) => withMode(mode, writeParams(params, { selected: id }).toString())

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

  const viewSwitch = (
    <div role="group" aria-label="视图" className="flex items-center gap-1.5">
      {OPPORTUNITY_VIEWS.map((v) => (
        <button
          key={v}
          type="button"
          aria-pressed={view === v}
          onClick={() => update({ view: v === 'list' ? undefined : v }, false)}
          className={`h-7 rounded-full border px-3 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine ${
            view === v ? 'border-pine bg-pine text-white' : 'border-border bg-white text-ink-2 hover:border-pine hover:text-pine'
          }`}
        >
          {VIEW_LABEL[v]}
        </button>
      ))}
    </div>
  )

  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">商机中心</h1>

      {scoutId && (
        <p className="mt-2 flex flex-wrap items-center gap-2 text-[13px]" data-scout-scope={scoutBlocked ? 'blocked' : 'active'}>
          <span className="rounded-full border border-pine bg-pine-soft px-2.5 py-0.5 font-medium text-pine">探测：{scoutPage?.scout_name ?? scoutId}</span>
          <Button variant="ghost" size="xs" onClick={() => update({ [SCOUT_PARAM]: undefined })}>清除探测筛选</Button>
        </p>
      )}
      {scoutUnsupported && (
        <div role="alert" className="mt-2 rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
          <p className="font-medium">当前服务不支持按探测筛选商机：本页未读取列表，不把全部商机当作该探测的结果。</p>
          <p className="mt-0.5 text-xs">按探测定位需要当前实例开放管理（capability.write_enabled）；可清除探测筛选查看全部商机。</p>
        </div>
      )}
      {scopeMismatch && (
        <div role="alert" className="mt-2 rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
          <p className="font-medium">服务没有确认按探测 {scoutId} 过滤：结果未按该范围展示。</p>
          <p className="mt-0.5 text-xs">可清除探测筛选查看全部商机，或稍后重试。</p>
        </div>
      )}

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
        {viewSwitch}
        {!isBoard && (
          <Button variant="outline" size="sm" aria-pressed={density === 'compact'} onClick={toggleDensity}>
            {density === 'compact' ? '紧凑表格' : '标准表格'}
          </Button>
        )}
      </div>

      {capabilityFailed ? (
        <ErrorCard error={capability.error} onRetry={() => void capability.refetch()} title="管理能力读取失败：未读取商机列表，不回退到只读数据" />
      ) : scoutBlocked ? null : (
        <>
          {/* I4 采购线首屏：需求线索（demand_* 表）与工作台商机同页分列；打开同一布局的抽屉。
              按探测筛选时不展示：需求线索经批次清单导入、不属于任何 Scout，混进探测范围会是无关批次 */}
          {manage && !scoutId && <DemandLeadsSection mode={mode} params={params} selectedId={selectedId} update={update} />}
          {isBoard ? (
        <>
          <div className="mb-2.5 flex flex-wrap items-center gap-2 text-xs text-ink-2">
            <span>排序</span>
            <SortSelect sort={query.sort} order={query.order} onChange={(sort, order) => update({ sort, order })} />
            <span className="ml-auto">每组每次加载</span>
            <PageSizeSelect value={query.page_size} onChange={(size) => update({ page_size: size })} label="每组每次加载条数" />
          </div>
          <OpportunityBoard
            mode={mode}
            columns={boardCols}
            selectedId={selectedId}
            open={open}
            onLoadMore={(status, count) => update({ [LOADED_PARAM]: formatLoaded({ ...loaded, [status]: count }) }, false)}
            filtered={filtered}
            onClear={clear}
            manage={manage}
            moving={shownMoving ? { id: shownMoving.id, to: shownMoving.to, done: shownMoving.phase === 'done' } : null}
            onDrop={drop}
            onActions={openActions}
            continueTo={(status) => withMode(mode, continueInList(params, status).toString())}
          />
        </>
        ) : (
          <OpportunityList
            mode={mode}
            query={query}
            params={params}
            result={result}
            selectedId={selectedId}
            update={update}
            density={density}
            filtered={filtered}
            onClear={clear}
          />
        )}
        </>
      )}

      {isDemandId(selectedId ?? '') ? (
        // 采购线抽屉：需求线索的稳定引用（dmd- 前缀），与博主线同一布局。
        // I4 复验：读写按当前模式与管理能力门控——演示 / 缺省模式不发任何真实请求（显式说明态）
        <DemandLeadDrawer
          id={selectedId}
          mode={mode}
          manage={manage}
          settling={centerUsable && capability.isPending}
          onClose={() => update({ selected: undefined }, false)}
        />
      ) : (
        <OpportunityDrawer
          item={selectedItem}
          mode={mode}
          manage={manage}
          origin={origin}
          panel={panel && panel.id === selectedId ? panel : null}
            onPanelEnd={(result) =>
              setMoving((prev) =>
                prev?.phase !== 'confirm' || prev.id !== selectedId ? prev : result.ok ? { id: prev.id, to: prev.to, phase: 'done', at: Date.now() } : null,
              )
            }
            // 面板关掉后放下拖放目标：否则目标列唯一的候选动作会被再次自动选中，面板关不掉
            onPanelClose={() => setPanel((prev) => (prev?.target === undefined ? prev : { id: prev.id }))}
        />
      )}
    </>
  )
}
