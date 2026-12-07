import { useState } from 'react'
import { Link } from 'react-router'
import { LoaderCircle } from 'lucide-react'
import { DROP_TARGETS, MAX_LOADED_PAGES, isRealItem, statusLabel, type DataMode, type ListItem, type PathType, type Status } from '@/api'
import { OpportunityThumbnail } from '@/components/opportunity-thumbnail'
import { PathBadge } from '@/components/badges'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { Button } from '@/components/ui/button'
import { formatBeijing } from '@/lib/utils'
import type { BoardColumn } from '@/hooks'

// 与状态徽标同色：待核实琥珀、验证中青蓝、已确认松绿、已淘汰砖红
const DOT: Record<Status, string> = { pending: 'bg-amber', passed: 'bg-slate', verified: 'bg-pine', rejected: 'bg-brick' }

function BoardCard({ item, selected, to, manage, onActions }: { item: ListItem; selected: boolean; to: string; manage: boolean; onActions?: (id: string) => void }) {
  return (
    <li
      // 管理模式下卡片可拖：只带商机 id，放到哪一列由列自己判断
      draggable={manage}
      onDragStart={(e) => {
        e.dataTransfer.setData('text/plain', item.id)
        e.dataTransfer.effectAllowed = 'move'
      }}
    >
      <Link
        to={{ search: to }}
        aria-label={`查看商机 ${item.title}`}
        data-state={selected ? 'selected' : undefined}
        className="block rounded-md border border-[#e8ebe7] bg-white p-2.5 hover:border-pine focus-visible:outline-pine data-[state=selected]:border-pine data-[state=selected]:bg-pine-soft"
      >
        <span className="flex items-start gap-2.5">
          <OpportunityThumbnail item={item} className="mt-0.5" />
          <span className="min-w-0 flex-1">
            <span className="block font-semibold leading-snug break-words">{item.title}</span>
            <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-3">
              <PathBadge type={item.path_type as PathType} />
              <span className="whitespace-nowrap tabular-nums">{formatBeijing(item.created_at)} 入池</span>
            </span>
            <span className="mt-1 line-clamp-2 block text-xs text-ink-2">{item.summary}</span>
            <span className="mt-1 block truncate text-xs text-ink-3">
              {item.id}
              {isRealItem(item) && ` · ${item.batch_label} · ${item.source}`}
            </span>
          </span>
        </span>
      </Link>
      {manage && (
        // 键盘与触屏入口：与拖放打开同一个确认面板
        <div className="mt-1.5 flex justify-end">
          <Button variant="outline" size="xs" aria-label={`操作商机 ${item.title}`} onClick={() => onActions?.(item.id)}>
            操作
          </Button>
        </div>
      )}
    </li>
  )
}

function BoardColumnView({
  column,
  mode,
  selectedId,
  open,
  onLoadMore,
  manage = false,
  moving,
  onDrop,
  onActions,
  continueTo,
}: {
  column: BoardColumn
  mode: DataMode
  selectedId: string | null
  /** 打开详情的地址（带 selected 与数据模式） */
  open: (id: string) => string
  onLoadMore: (status: Status, pages: number) => void
  /** 管理模式：卡片可拖、带操作入口；只有存在动作能移入的列接受放下 */
  manage?: boolean
  /** 拖放的本地预演：源列不显示该卡片，目标列顶部显示占位 */
  moving?: { id: string; to: Status; title: string; done: boolean } | null
  onDrop?: (id: string, to: Status) => void
  onActions?: (id: string) => void
  /** 该组到达上限后「在列表继续」的地址：带上这一组的筛选与其余条件 */
  continueTo: (status: Status) => string
}) {
  const label = statusLabel(column.status, mode)
  const headingId = `board-col-${column.status}`
  const fetching = column.slots.some((slot) => slot.isFetching)
  const droppable = manage && DROP_TARGETS.includes(column.status)
  const [over, setOver] = useState(false)
  return (
    <section
      aria-labelledby={headingId}
      aria-busy={fetching}
      data-status={column.status}
      data-drop-target={droppable || undefined}
      onDragOver={(e) => {
        if (!droppable) return
        e.preventDefault()
        e.dataTransfer.dropEffect = 'move'
        setOver(true)
      }}
      onDragLeave={(e) => {
        if (over && !e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false)
      }}
      onDrop={(e) => {
        if (!droppable) return
        e.preventDefault()
        setOver(false)
        const id = e.dataTransfer.getData('text/plain')
        if (id) onDrop?.(id, column.status)
      }}
      className={`min-w-0 rounded-lg border border-border bg-[#f6f8f5] p-2.5 ${over ? 'outline-2 outline-offset-2 outline-pine' : ''}`}
    >
      <div className="mb-2 flex items-center justify-between gap-2 px-1">
        <h2 id={headingId} className="flex items-center gap-1.5 text-[13px] font-semibold">
          <span className={`size-2 rounded-full ${DOT[column.status]}`} aria-hidden />
          {label}
        </h2>
        {/* 首屏未返回时显示省略号，不用 0 冒充；读屏由列尾的“共 N 条”给出总数 */}
        <span data-column-total={column.total ?? "…"} className="rounded-full bg-white px-2 py-0.5 text-xs tabular-nums text-ink-2">
          {column.total ?? '…'}
        </span>
      </div>

      {column.firstError ? (
        <ErrorCard error={column.firstError} onRetry={() => void column.slots[0]?.refetch()} title={`${label}加载失败`} />
      ) : column.total === null ? (
        <div className="grid gap-2">
          <span className="sr-only">正在加载{label}</span>
          {Array.from({ length: 3 }, (_, i) => <div key={i} className="h-[5.25rem] rounded-md bg-muted/60" aria-hidden />)}
        </div>
      ) : column.items.length === 0 && moving?.to !== column.status ? (
        // 有卡片正待确认移入时走下面的列表分支：空列也要显示占位，否则卡片在确认期间凭空消失
        <p className="rounded-md border border-dashed border-border px-3 py-4 text-center text-xs text-ink-3">暂无</p>
      ) : (
        // 显式给一条可收缩的轨道：隐式 auto 轨道按内容最小宽度定尺寸，不换行的编号行会把卡片撑出列外、盖住右邻列
        <ul className={`grid grid-cols-1 gap-2 ${fetching ? 'opacity-70 transition-opacity' : 'transition-opacity'}`}>
          {moving?.to === column.status && (
            <li
              data-moving={moving.id}
              aria-label={`待确认移入：${moving.title}`}
              className="rounded-md border border-dashed border-pine bg-pine-soft px-2.5 py-2 text-xs text-pine"
            >
              {moving.title}
              <span className="block">{moving.done ? '已提交，正在刷新…' : '待确认移入 · 确认提交后才生效'}</span>
            </li>
          )}
          {column.items.map((item) =>
            moving?.id === item.id ? null : (
              <BoardCard key={item.id} item={item} selected={item.id === selectedId} to={open(item.id)} manage={manage} onActions={onActions} />
            ),
          )}
        </ul>
      )}

      {column.moreError ? <ErrorCard error={column.moreError} onRetry={() => void column.slots.find((slot) => slot.isError)?.refetch()} title={`${label}的后续页加载失败`} /> : null}

      {column.total !== null && !column.firstError && (
        <div className="mt-2 flex items-center justify-between gap-2 px-1 text-xs text-ink-2">
          <span className="tabular-nums" role="status">
            已显示 {column.items.length} / 共 {column.total} 条
          </span>
          {column.slots.length < column.pageCount &&
            // 到达上限后不再提供加载更多：再点只会把超出上限的页数写进地址，该组也不会多加载；剩余项到列表里接着看
            (column.slots.length >= MAX_LOADED_PAGES ? (
              <span className="text-ink-3">
                {`已加载前 ${MAX_LOADED_PAGES} 页，用筛选或搜索缩小范围，或`}
                <Link to={{ search: continueTo(column.status) }} className="mx-1 text-pine underline-offset-2 hover:underline focus-visible:outline-pine">
                  在列表继续
                </Link>
                {`（第 ${MAX_LOADED_PAGES + 1} 页起）。`}
              </span>
            ) : (
              <Button variant="outline" size="xs" disabled={column.fetchingMore} aria-label={`${label}加载更多`} onClick={() => onLoadMore(column.status, column.slots.length + 1)}>
                {column.fetchingMore ? (
                  <>
                    <LoaderCircle className="animate-spin" aria-hidden /> 正在加载…
                  </>
                ) : (
                  '加载更多'
                )}
              </Button>
            ))}
        </div>
      )}
    </section>
  )
}

/**
 * 看板：按状态分组，各组的筛选、排序与每页条数沿用列表；每组独立加载更多，总数取自该组首屏响应。
 * 一列失败不影响其他列；全部分组都已返回且总数为 0 才显示空状态。
 * 管理模式下卡片可拖到「已确认」「已淘汰」，或用卡片上的「操作」；两者打开同一个确认面板，
 * 提交期间用本地占位预演移入，不改查询缓存。
 */
export function OpportunityBoard({
  mode,
  columns,
  selectedId,
  open,
  onLoadMore,
  filtered,
  onClear,
  manage = false,
  moving = null,
  onDrop,
  onActions,
  continueTo,
}: {
  mode: DataMode
  columns: BoardColumn[]
  selectedId: string | null
  open: (id: string) => string
  onLoadMore: (status: Status, pages: number) => void
  filtered: boolean
  onClear: () => void
  manage?: boolean
  /** 拖放的本地预演：{ 商机 id, 目标列, 是否已提交 }；null 表示没有进行中的拖放 */
  moving?: { id: string; to: Status; done: boolean } | null
  onDrop?: (id: string, to: Status) => void
  onActions?: (id: string) => void
  /** 某组到达上限后的「在列表继续」地址（见 continueInList） */
  continueTo: (status: Status) => string
}) {
  const empty = columns.length > 0 && columns.every((column) => column.total === 0)
  const moved = moving ? columns.flatMap((column) => column.items).find((item) => item.id === moving.id) : undefined
  const preview = moving && moved ? { ...moving, title: moved.title } : null
  return (
    <div data-view="board">
      <p className="mb-2.5 text-xs text-ink-2">
        按状态分组。各组的筛选、排序、每页条数与总数和列表一致；每组可单独加载更多。
        {manage && ' 拖动卡片到「已确认」或「已淘汰」，或点卡片上的「操作」，都会先打开同一步确认，提交后才改动商机。'}
      </p>
      {empty ? (
        <EmptyCard title="没有符合条件的商机" action={filtered ? <Button variant="outline" size="sm" onClick={onClear}>清除筛选</Button> : undefined}>
          {filtered ? '当前筛选没有匹配结果。' : '这一批还没有商机入池。'}
        </EmptyCard>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(16rem,1fr))] items-start gap-3">
          {columns.map((column) => (
            <BoardColumnView
              key={column.status}
              column={column}
              mode={mode}
              selectedId={selectedId}
              open={open}
              onLoadMore={onLoadMore}
              manage={manage}
              moving={preview}
              onDrop={onDrop}
              onActions={onActions}
              continueTo={continueTo}
            />
          ))}
        </div>
      )}
    </div>
  )
}
