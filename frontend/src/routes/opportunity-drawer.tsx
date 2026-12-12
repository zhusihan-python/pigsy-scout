import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  ACTION_STATUS,
  MANAGE_NOTE,
  READ_ONLY_NOTE,
  adminBadgeName,
  apiFor,
  isManageId,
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
import { displayTitle, materialSourceLine } from '@/api'
import { formatBeijing } from '@/lib/utils'
import { PathBadge, StatusBadge } from '@/components/badges'
import { EmptyCard, ErrorCard } from '@/components/data-state'
import { Badge } from '@/components/ui/badge'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useManageOpportunityDetail, useOpportunityDetail } from '@/hooks'
import { ActionPanel, ManageActions, ManageDetail, type ActionPick } from './opportunity-manage-detail'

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

export interface DrawerPanel {
  /** 抽屉里这条商机的确认面板来源：target 有值表示来自拖放，只列能移到该列的动作 */
  id: string
  target?: Status
}

/**
 * 详情抽屉：selected 参数控制开合，深链与刷新后仍可打开；真实模式按 ID 读取，不依赖当前页。
 * 管理模式下 wbop- 开头的商机走管理详情：展示溯源与动作区，动作经共用的确认面板提交。
 */
export function OpportunityDrawer({
  item,
  mode,
  manage = false,
  origin = null,
  panel = null,
  onPanelEnd,
  onPanelClose,
}: {
  item: ListItem | undefined
  mode: DataMode
  /** 实例开放管理：wbop- 商机按管理详情读取并提供动作区 */
  manage?: boolean
  /** 管理实例的来源（replay / workbench），决定来源标识的措辞 */
  origin?: string | null
  panel?: DrawerPanel | null
  /** 确认面板结束：ok 为已提交并刷新；拖放的卡片据此决定留在新列还是回到原位置 */
  onPanelEnd?: (result: { ok: boolean; label?: string }) => void
  /** 确认面板被关闭：调用方放下拖放目标，否则目标列唯一的候选动作会被再次自动选中 */
  onPanelClose?: () => void
}) {
  const [params, setParams] = useSearchParams()
  const selected = params.get('selected')
  const manageId = manage && selected !== null && isManageId(selected) ? selected : null
  // 演示模式下地址里是管理工作台的真实商机（如归并前的旧深链）：演示数据没有它，也没有可读的详情接口
  const realRefInDemo = mode === 'demo' && selected !== null && isManageId(selected)
  const manageDetail = useManageOpportunityDetail(mode, manageId ?? undefined)
  // 管理商机的详情只走管理接口，不再向只读详情发一次必然落空的请求
  const detail = useOpportunityDetail(mode, manageId || realRefInDemo ? undefined : selected ?? undefined)
  const close = () => setParams((prev) => { prev.delete('selected'); return prev }, { preventScrollReset: true })

  // 选中的动作与成功提示只按商机 id 归属，换一条商机不再沿用。
  // 关掉抽屉（selected 从有到无）就是结束这一轮操作：Esc、点遮罩与浏览器返回都只是去掉地址里的 selected，面板不会先经过「返回」；
  // 不复位的话，重新打开同一张卡片会再次自动打开上次的面板、再显示一次上次的已登记提示
  const [picked, setPicked] = useState<{ id: string; pick: ActionPick } | null>(null)
  const [notice, setNotice] = useState<{ id: string; label: string } | null>(null)
  const [openSelected, setOpenSelected] = useState(selected)
  if (openSelected !== selected) {
    setOpenSelected(selected)
    if (selected === null) {
      setPicked(null)
      setNotice(null)
    }
  }
  const actionsRef = useRef<HTMLElement>(null)
  const current = manageDetail.data?.data
  const target = panel?.id === selected ? panel.target : undefined
  const scoped = current ? current.actions.filter((entry) => target === undefined || ACTION_STATUS[entry.action] === target) : []
  // 拖放后只有一个候选动作时直接进入它的确认面板；不允许的话面板里给出原因
  const chosen = picked?.id === selected ? picked.pick : target !== undefined && scoped.length === 1 ? { action: scoped[0]!.action, task_id: scoped[0]!.task_id } : null
  const entry = current && chosen ? (current.actions.find((a) => a.action === chosen.action && a.task_id === chosen.task_id) ?? null) : null
  const shownNotice = notice?.id === selected ? notice.label : null
  useEffect(() => {
    // 拖放或键盘入口打开时，焦点落在动作区，读屏从可执行动作开始
    if (panel?.id === selected && current) actionsRef.current?.focus()
  }, [panel?.id, selected, current])

  const record = detail.data
  const real = record && isRealDetail(record) ? record : null
  const demo = record && !isRealDetail(record) ? record : null

  let body: React.ReactNode
  if (manageId) {
    body = manageDetail.isError ? (
      <ErrorCard error={manageDetail.error} onRetry={() => void manageDetail.refetch()} title="商机详情加载失败" />
      ) : current ? (
        <>
        {/* D1：地址里可能是归并前的旧引用。详情按它读取（服务端解析到规范商机，详情里的 id 是规范引用），
            动作与核查也按它提交：响应刷新的是正在读的同一份缓存，保存后抽屉原地更新、版本保持同步 */}
        <ManageDetail mode={mode} detail={current} requestId={manageId} />
        <div className="mt-2">
          <ManageActions
            detail={current}
            target={target}
            value={chosen}
            onPick={(next) => setPicked({ id: manageId, pick: next })}
            containerRef={actionsRef}
          />
        </div>
        {entry && (
          <div className="mt-2">
            <ActionPanel
              key={`${entry.action}-${entry.task_id}`}
              mode={mode}
              detail={current}
              requestId={manageId}
              entry={entry}
              target={target}
              onClose={() => {
                setPicked(null)
                onPanelClose?.()
              }}
              onReload={() => manageDetail.refetch()}
              onDone={(result) => {
                onPanelEnd?.(result)
                setNotice(result.ok ? { id: manageId, label: result.label ?? entry.label } : null)
              }}
            />
          </div>
        )}
        {shownNotice && (
          <p role="status" className="rounded-md border border-pine bg-pine-soft px-3 py-2 text-[13px] text-pine">
            已登记：{shownNotice}。列表、计数与详情已按服务端结果刷新。
          </p>
        )}
      </>
    ) : (
      <p className="text-[13px] text-ink-2" aria-busy="true">正在读取详情…</p>
    )
  } else if (realRefInDemo) {
    // 演示客户端没有按 ID 读详情的接口，等着它只会一直停在「读取中」
    body = (
      <EmptyCard title="真实商机在演示模式下不可用">
        演示数据只有内置样例，不读取管理工作台的商机。请切换到管理工作台后打开这条链接。
      </EmptyCard>
    )
  } else if (real) {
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

  // I4 复验：有可信业务资料的商机，标题与来源行按业务口径（业务标题、平台 · 发布者），
  // 技术 ID 不进标题区（在业务块的追溯信息里）
  const material = current?.material ?? null
  const businessSource = material ? materialSourceLine(material.source) : null
  const title = (manageId && material ? displayTitle({ material, title: current?.title }) : null)
    ?? current?.title ?? real?.title ?? item?.title ?? demo?.buyer ?? '商机详情'
  const badges = current ?? item ?? real
  const source = manageId ? `${adminBadgeName(origin) ?? '管理工作台'}${current ? ` · ${current.data_class === 'simulated' ? '模拟数据' : '运营数据'}` : ''}` : SOURCE[mode]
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
              <SheetDescription>
                {businessSource
                  ? `${businessSource.platform}${businessSource.publisher ? ` · ${businessSource.publisher}` : ''} · ${source}`
                  : badges ? `${badges.id} · ${source}` : source}
              </SheetDescription>
            </SheetHeader>
            {manageId ? (
              <>
                <p className="rounded-md bg-pine-soft px-3 py-2 text-xs text-pine">管理工作台里的商机：证据、规则决定、收益假设与验证记录按服务端记录展示，缺失的部分写明原因。</p>
                <p className="rounded-md border border-border px-3 py-2 text-xs text-ink-2" data-manage="true">{MANAGE_NOTE}</p>
              </>
            ) : (
              <>
                <p className={`rounded-md px-3 py-2 text-xs ${mode === 'real' ? 'bg-pine-soft text-pine' : 'bg-amber-soft text-amber'}`}>{detailScope(mode)}</p>
                <p className="rounded-md border border-border px-3 py-2 text-xs text-ink-2" data-readonly="true">{READ_ONLY_NOTE}</p>
              </>
            )}
            {badges && (
              <div className="flex flex-wrap gap-1.5">
                <PathBadge type={badges.path_type as PathType} />
                <StatusBadge status={badges.status as Status} mode={mode} />
              </div>
            )}
            {body}
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}
