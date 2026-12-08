// M7 项目管理：按阶段与关键词筛选的项目列表。筛选、分页放在地址，深链、刷新与返回都能还原；
// 进入详情时把列表条件带上，返回时回到同一页。数据取自开放管理的工作台：未接入、未开放管理各给说明。
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { ChevronLeft, ChevronRight, LoaderCircle, Search, X } from 'lucide-react'
import { cn } from 'cn'
import {
  PATH_LABEL,
  PROJECT_MANAGE_NOTE,
  PROJECT_PAGE_SIZES,
  PROJECT_READONLY_NOTE,
  PROJECT_STAGES,
  STAGE_LABEL,
  contextOf,
  opportunityPath,
  patchSearch,
  projectPath,
  readProjectQuery,
  stageLabel,
  type AdminProject,
  type ProjectStage,
} from '@/api'
import { formatBeijing } from '@/lib/utils'
import { useProjectAccess, useProjects, type ProjectAccess } from '@/hooks'
import { useDataMode, withMode } from '@/data-mode'
import { useReportMeta } from '@/meta-context'
import { EmptyCard, ErrorCard, QueryState } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

type Patch = Record<string, string | undefined>

const STAGE_CLASS: Record<ProjectStage, string> = {
  implementation: 'bg-slate-soft text-slate',
  delivered: 'bg-pine-soft text-pine',
  maintenance: 'bg-amber-soft text-amber',
  closed: 'bg-muted text-ink-2',
}

/** 阶段标识：契约之外的原值用醒目样式，不归到已知阶段 */
export function StageBadge({ stage }: { stage: string }) {
  const known = stage in STAGE_CLASS
  return <Badge className={known ? STAGE_CLASS[stage as ProjectStage] : 'bg-brick-soft text-brick'}>{stageLabel(stage)}</Badge>
}

/** 路径短名：路径 A / 路径 B；未知原值照常显示，商机已不在商机中心时为 null */
const pathName = (pathType: string | null) => (pathType === null ? '' : ((PATH_LABEL as Record<string, string>)[pathType]?.split(' · ')[0] ?? pathType))

function PageSizeSelect({ value, onChange }: { value: number; onChange: (size: number) => void }) {
  return (
    <Select items={PROJECT_PAGE_SIZES.map((n) => ({ label: `每页 ${n} 条`, value: String(n) }))} value={String(value)} onValueChange={(v) => onChange(Number(v))}>
      <SelectTrigger size="sm" aria-label="每页条数"><SelectValue /></SelectTrigger>
      <SelectContent>{PROJECT_PAGE_SIZES.map((n) => <SelectItem key={n} value={String(n)}>每页 {n} 条</SelectItem>)}</SelectContent>
    </Select>
  )
}

/** 不可读取时的说明：能力读取中、读取失败、未接入与只读实例分开；任何情形下不出现项目行 */
function AccessNote({ access }: { access: ProjectAccess }) {
  if (access.settling) return <p className="mt-3 text-[13px] text-ink-2" aria-busy="true">正在确认管理能力…</p>
  if (access.failed) return <div className="mt-3"><ErrorCard error={access.error} onRetry={access.retry} title="管理能力读取失败：未读取项目列表，不显示项目" /></div>
  return (
    <div role="note" data-readonly="true" className="mt-3 max-w-xl rounded-lg border border-border bg-white p-4 text-sm">
      <p>{access.note ?? PROJECT_READONLY_NOTE}{access.reason && ` 服务端原因：${access.reason}`}</p>
      <p className="mt-2 text-[13px] text-ink-2">交付、返工、维护、回访与实际收益登记同样只在开放管理的工作台提供。</p>
    </div>
  )
}

export function ProjectsPage() {
  const [params, setParams] = useSearchParams()
  const mode = useDataMode()
  const key = params.toString()
  const query = useMemo(() => readProjectQuery(new URLSearchParams(key)), [key])
  const access = useProjectAccess(mode)
  const result = useProjects(mode, query, access.readable)
  useReportMeta(result.data?.meta, result.isError, access.origin, !access.readable && !access.failed)

  /** 改关键词、阶段或每页条数回到第 1 页；翻页保留其余条件 */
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

  /** 进详情与去商机中心时带上的列表条件：返回时回到同一页 */
  const list = contextOf(params)
  const searchWith = (patch: Patch) => withMode(mode, patchSearch(params, patch).toString()) || undefined
  const filterClass = (active: boolean) =>
    cn(
      'inline-flex h-7 items-center rounded-lg border px-2.5 text-[13px] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine',
      active ? 'border-pine bg-pine text-white' : 'border-border bg-white text-ink hover:bg-[#f6f8f5]',
    )

  const page = result.data?.data
  const total = page?.total ?? 0
  const pageCount = Math.max(1, Math.ceil(total / query.page_size))
  const filtered = params.has('q') || query.stage !== undefined
  const items: AdminProject[] = page?.items ?? []
  const clearFilters = () => update({ q: undefined, stage: undefined })

  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">项目管理</h1>
      <p className="mt-1 max-w-3xl text-[13px] text-ink-2">
        已立项需求的交付、返工、维护与回访记录，以及实际收益与原估算的对照。登记实际收益不改变买家需求确认率与限时有效报价率。
      </p>
      {access.writable && (
        <p role="note" data-manage="true" className="mt-3 max-w-3xl rounded-md border border-border bg-white px-3 py-2 text-xs text-ink-2">{PROJECT_MANAGE_NOTE}</p>
      )}
      {access.readable && !access.writable && (
        <p role="note" data-readonly="true" className="mt-3 max-w-3xl rounded-md border border-border bg-white px-3 py-2 text-xs text-ink-2">
          {PROJECT_READONLY_NOTE}{access.reason && ` 服务端原因：${access.reason}`}
        </p>
      )}

      {access.readable ? (
        <>
          <nav aria-label="按阶段筛选" className="mt-3 mb-3 flex flex-wrap items-center gap-1.5">
            <Link to={{ search: searchWith({ stage: undefined, page: undefined }) }} aria-current={query.stage === undefined ? 'true' : undefined} className={filterClass(query.stage === undefined)}>
              全部
            </Link>
            {PROJECT_STAGES.map((stage) => (
              <Link key={stage} to={{ search: searchWith({ stage, page: undefined }) }} aria-current={query.stage === stage ? 'true' : undefined} className={filterClass(query.stage === stage)}>
                {STAGE_LABEL[stage]}
              </Link>
            ))}
          </nav>

          <div className="mb-3 flex flex-wrap items-center gap-2">
            <div className="relative min-w-0 flex-1 basis-full sm:basis-64">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
              <Input type="search" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="搜索来源商机标题、实施负责人、实施范围或维护责任人" aria-label="搜索项目" className="pl-8" />
            </div>
            {filtered && (
              <Button variant="ghost" size="sm" onClick={clearFilters}>
                <X /> 清除筛选
              </Button>
            )}
          </div>

          <QueryState
            query={result}
            label="项目列表"
            skeleton={
              <div className="overflow-hidden rounded-lg border border-border bg-white" aria-hidden>
                {Array.from({ length: 5 }, (_, i) => <div key={i} className="border-b border-[#e8ebe7] last:border-0"><div className="h-10 bg-muted/60" /></div>)}
              </div>
            }
          >
            {(data) =>
              total === 0 ? (
                <EmptyCard
                  title={filtered ? '没有匹配的项目' : '还没有项目'}
                  action={filtered ? <Button variant="outline" size="sm" onClick={clearFilters}>清除筛选</Button> : undefined}
                >
                  {filtered ? '当前关键词或阶段没有匹配结果。' : '在商机详情里对已验证、有精算估算的商机启动实施后，项目会出现在这里。'}
                </EmptyCard>
              ) : (
                <>
                  {/* 来源商机名称较长时表格在容器内横向滚动 */}
                  <div className={`hidden overflow-x-auto rounded-lg border border-border bg-white md:block ${result.isFetching ? 'opacity-70 transition-opacity' : 'transition-opacity'}`}>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>项目</TableHead>
                          <TableHead>阶段</TableHead>
                          <TableHead>负责人</TableHead>
                          <TableHead>计划交付</TableHead>
                          <TableHead>来源商机</TableHead>
                          <TableHead>配置版本</TableHead>
                          <TableHead>更新时间</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {items.map((item) => (
                          <TableRow key={item.id} className="border-b border-[#e8ebe7] last:border-0 hover:bg-[#f6f8f5]">
                            <TableCell className="font-semibold">
                              <Link to={projectPath(item.id, mode, { list })} aria-label={`查看项目 ${item.title || item.id}`} className="rounded underline-offset-2 hover:underline focus-visible:outline-pine">
                                {item.title || '（商机已不在商机中心）'}
                              </Link>
                              <span className="block text-xs font-normal text-ink-3">
                                {item.id}
                                {item.path_type ? ` · ${pathName(item.path_type)}` : ''}
                              </span>
                            </TableCell>
                            <TableCell><StageBadge stage={item.stage} /></TableCell>
                            <TableCell>{item.owner}</TableCell>
                            <TableCell className="whitespace-nowrap">{item.planned_delivery_date}</TableCell>
                            <TableCell>
                              {item.opportunity_id ? (
                                <Link to={opportunityPath(mode, new URLSearchParams({ selected: item.opportunity_id }).toString(), list)} aria-label={`查看商机 ${item.title}`} className="rounded text-pine underline-offset-2 hover:underline focus-visible:outline-pine">
                                  {item.title}
                                </Link>
                              ) : (
                                <span className="text-ink-2">已不在商机中心</span>
                              )}
                            </TableCell>
                            <TableCell className="font-mono text-xs">{item.version_id}</TableCell>
                            <TableCell className="whitespace-nowrap tabular-nums">{formatBeijing(item.updated_at)}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>

                  {/* 窄屏用卡片：字段竖排，名称仍是可聚焦的链接 */}
                  <ul className="grid gap-2 md:hidden" aria-label="项目" aria-busy={result.isFetching}>
                    {items.map((item) => (
                      <li key={item.id} className="rounded-lg border border-border bg-white px-3.5 py-2.5">
                        <Link to={projectPath(item.id, mode, { list })} className="rounded font-semibold underline-offset-2 hover:underline focus-visible:outline-pine">
                          {item.title || '（商机已不在商机中心）'}
                        </Link>
                        <span className="mt-1 block text-xs text-ink-3">{item.id} · {formatBeijing(item.updated_at)} 更新</span>
                        <span className="mt-1.5 block text-[13px]"><StageBadge stage={item.stage} /></span>
                        <span className="block text-[13px] text-ink-2">
                          负责人 {item.owner} · 计划交付 {item.planned_delivery_date}
                          {item.path_type ? ` · ${pathName(item.path_type)}` : ''}
                        </span>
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
    </>
  )
}
