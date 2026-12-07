import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import type { ScheduleDraft, ScoutDraft } from '@/api'
import { FREQUENCY_LABEL, PATH_LABEL, SOURCE_OPTIONS, isConflict, validateDraft, validateSchedule } from '@/api'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { ErrorCard } from '@/components/data-state'

const labelCls = 'block text-[13px] font-medium text-ink-2'
const selectCls = 'h-8 w-full max-w-xs rounded-md border border-border bg-white px-2 text-sm focus-visible:outline-2 focus-visible:outline-pine'

function Check({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string }) {
  return (
    <label className="flex items-start gap-2 text-[13px]">
      {/* 原生控件：授权门槛等取值必须可被测试与辅助技术直接读取 */}
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 size-4 accent-pine" />
      <span>
        {label}
        {hint && <span className="block text-xs font-normal text-ink-3">{hint}</span>}
      </span>
    </label>
  )
}

/** 新建 / 编辑共用的探测草稿表单：路径 A 与 B 各自暴露自己的条件与来源字段。
 * 定时配置不在本表单（契约上独立端点，且须 Scout 启用后才能保存），在详情页配置。 */
export function ScoutForm({
  initial,
  sourcesError,
  submitting,
  submitError,
  conflict,
  onConflictRefresh,
  onSubmit,
  submitLabel,
  writable = true,
}: {
  initial: ScoutDraft
  /** 契约没有来源列表端点：候选取自内置录制来源登记，服务端白名单校验兜底 */
  sourcesError?: unknown
  submitting: boolean
  submitError: unknown
  conflict: boolean
  onConflictRefresh?: () => void
  onSubmit: (draft: ScoutDraft) => void
  submitLabel: string
  /** 服务未开放写入时整表禁用；页面上方的写能力说明解释原因 */
  writable?: boolean
}) {
  const [draft, setDraft] = useState<ScoutDraft>(initial)
  const set = (patch: Partial<ScoutDraft>) => setDraft((prev) => ({ ...prev, ...patch }))
  const problems = validateDraft(draft)
  const a = draft.path_type === 'procurement'
  const options = SOURCE_OPTIONS[draft.path_type]
  const known = options.some((option) => option.source_id === draft.source_id)
  return (
    <form
      className="grid max-w-2xl gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        if (problems.length === 0 && !submitting && writable) onSubmit(draft)
      }}
    >
      <fieldset className="grid gap-4" disabled={!writable}>
        {conflict && (
          <div role="alert" className="rounded-lg border border-amber bg-amber-soft px-3.5 py-2.5 text-[13px] text-amber">
            <p className="font-medium">配置已被其他人更新（版本冲突），本次修改没有保存。</p>
            <p className="mt-0.5 text-xs">请刷新查看最新版本后再修改；界面不会静默覆盖别人的改动。</p>
            {onConflictRefresh && (
              <Button variant="outline" size="sm" className="mt-2" onClick={onConflictRefresh}>
                <RefreshCw /> 刷新查看最新版本
              </Button>
            )}
          </div>
        )}
        {submitError && !isConflict(submitError) ? <ErrorCard error={submitError} title="保存失败" /> : null}

        <div>
          <label className={labelCls} htmlFor="scout-name">探测名称</label>
          <Input id="scout-name" className="mt-1 max-w-md" value={draft.name} onChange={(e) => set({ name: e.target.value })} aria-label="探测名称" maxLength={200} />
        </div>

        <div>
          <label className={labelCls} htmlFor="scout-source">数据来源（{a ? PATH_LABEL.procurement : PATH_LABEL.creator}可用来源）</label>
          <select
            id="scout-source"
            className={`mt-1 ${selectCls}`}
            value={known ? draft.source_id : ''}
            onChange={(e) => set({ source_id: e.target.value })}
            aria-label="数据来源"
          >
            <option value="" disabled>
              {draft.source_id ? `当前：${draft.source_id}（在下方选择可更换）` : '请选择来源'}
            </option>
            {options.map((source) => (
              <option key={source.source_id} value={source.source_id}>{source.name}</option>
            ))}
          </select>
          <p className="mt-1 text-xs text-ink-3">
            {a
              ? '路径 A 使用采购公告类来源；候选为内置录制来源，其他来源 id 由服务端白名单校验。'
              : '路径 B 使用经运营核对并带授权出处的博主候选输入文件，不抓取未授权账号。'}
          </p>
        </div>

        <div>
          <label className={labelCls} htmlFor="scout-title-keywords">标题关键词（逗号分隔，留空不过滤）</label>
          <Input id="scout-title-keywords" className="mt-1" value={draft.title_keywords} onChange={(e) => set({ title_keywords: e.target.value })} aria-label="标题关键词" />
        </div>
        <div>
          <label className={labelCls} htmlFor="scout-exclude-keywords">排除关键词（逗号分隔，命中即淘汰）</label>
          <Input id="scout-exclude-keywords" className="mt-1" value={draft.exclude_keywords} onChange={(e) => set({ exclude_keywords: e.target.value })} aria-label="排除关键词" />
        </div>

        {a ? (
          <div>
            <label className={labelCls} htmlFor="scout-min-amount">最低金额（留空不限）</label>
            <Input
              id="scout-min-amount"
              type="number"
              min={0}
              className="mt-1 max-w-[10rem]"
              value={draft.min_amount ?? ''}
              onChange={(e) => set({ min_amount: e.target.value === '' ? null : Number(e.target.value) })}
              aria-label="最低金额"
            />
            <p className="mt-1 text-xs text-ink-3">仅路径 A：低于该金额的采购询价在筛选阶段淘汰。</p>
          </div>
        ) : (
          <Check
            checked={draft.creator_auth_gate}
            onChange={(creator_auth_gate) => set({ creator_auth_gate })}
            label="启用创作者授权门槛"
            hint="仅路径 B：开启后未带授权出处的博主候选不进入后续阶段。"
          />
        )}

        <div>
          <label className={labelCls} htmlFor="scout-change-note">变更说明（新建与编辑都会写入版本记录）</label>
          <Input id="scout-change-note" className="mt-1" value={draft.change_note} onChange={(e) => set({ change_note: e.target.value })} aria-label="变更说明" maxLength={500} />
        </div>

        {problems.length > 0 && (
          <ul role="alert" className="list-disc rounded-lg border border-amber bg-amber-soft px-6 py-2.5 text-[13px] text-amber">
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        )}
        <div>
          <Button type="submit" disabled={problems.length > 0 || submitting || !writable} title={writable ? undefined : '服务未开放写入'}>
            {submitting ? '保存中…' : submitLabel}
          </Button>
          <p className="mt-1 text-xs text-ink-3">保存会生成新版本；旧版本保留，可在详情页查看。{!writable && '（当前服务未开放写入，无法提交）'}</p>
        </div>
      </fieldset>
      {sourcesError ? <ErrorCard error={sourcesError} title="来源候选加载失败" /> : null}
    </form>
  )
}

/** 详情页的定时配置表单：契约上独立端点（PUT schedule），operator 与 page_size 必填 */
export function ScheduleForm({
  initial,
  submitting,
  submitError,
  onSubmit,
  writable = true,
}: {
  initial: ScheduleDraft
  submitting: boolean
  submitError: unknown
  onSubmit: (schedule: ScheduleDraft) => void
  /** 服务未开放写入时禁用保存；页面上方的写能力说明解释原因 */
  writable?: boolean
}) {
  const [schedule, setSchedule] = useState<ScheduleDraft>(initial)
  const set = (patch: Partial<ScheduleDraft>) => setSchedule((prev) => ({ ...prev, ...patch }))
  const problems = validateSchedule(schedule)
  return (
    <form
      className="grid gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        if (problems.length === 0 && !submitting && writable) onSubmit(schedule)
      }}
    >
      <fieldset className="grid gap-3 rounded-lg border border-border p-3.5" disabled={!writable}>
        <legend className="px-1 text-[13px] font-semibold">定时配置</legend>
        <div>
          <label className={labelCls} htmlFor="schedule-operator">操作人（写入审计记录，必填）</label>
          <Input id="schedule-operator" className="mt-1 max-w-[12rem]" value={schedule.operator} onChange={(e) => set({ operator: e.target.value })} aria-label="操作人" maxLength={100} />
        </div>
        <div>
          <label className={labelCls} htmlFor="schedule-timezone">时区</label>
          <Input id="schedule-timezone" className="mt-1 max-w-xs" value={schedule.timezone} onChange={(e) => set({ timezone: e.target.value })} aria-label="调度时区" maxLength={64} />
        </div>
        <div>
          <label className={labelCls} htmlFor="schedule-frequency">运行方式</label>
          <select id="schedule-frequency" className={`mt-1 ${selectCls}`} value={schedule.frequency} onChange={(e) => set({ frequency: e.target.value as ScheduleDraft['frequency'] })}>
            {Object.entries(FREQUENCY_LABEL).map(([value, name]) => (
              <option key={value} value={value}>{name}</option>
            ))}
          </select>
        </div>
        {schedule.frequency === 'interval' ? (
          <div>
            <label className={labelCls} htmlFor="schedule-interval">间隔（分钟，1–1440）</label>
            <Input
              id="schedule-interval"
              type="number"
              min={1}
              max={1440}
              className="mt-1 max-w-[10rem]"
              value={schedule.interval_minutes ?? ''}
              onChange={(e) => set({ interval_minutes: e.target.value === '' ? null : Number(e.target.value) })}
            />
          </div>
        ) : (
          <div>
            <label className={labelCls} htmlFor="schedule-daily-at">每天执行时间（HH:MM，调度时区）</label>
            <Input id="schedule-daily-at" className="mt-1 max-w-[8rem]" value={schedule.daily_at ?? ''} onChange={(e) => set({ daily_at: e.target.value })} placeholder="09:00" />
          </div>
        )}
        <div>
          <label className={labelCls} htmlFor="schedule-budget">单次运行请求上限（1–100）</label>
          <Input
            id="schedule-budget"
            type="number"
            min={1}
            max={100}
            className="mt-1 max-w-[10rem]"
            value={schedule.budget_requests || ''}
            onChange={(e) => set({ budget_requests: Number(e.target.value) })}
          />
          <p className="mt-1 text-xs text-ink-3">超出预算的采集不在本次运行继续，避免来源限额被打满。</p>
        </div>
        <div>
          <label className={labelCls} htmlFor="schedule-page-size">来源分页大小（1–100）</label>
          <Input
            id="schedule-page-size"
            type="number"
            min={1}
            max={100}
            className="mt-1 max-w-[10rem]"
            value={schedule.page_size || ''}
            onChange={(e) => set({ page_size: Number(e.target.value) })}
          />
        </div>
      </fieldset>
      {problems.length > 0 && (
        <ul role="alert" className="list-disc rounded-lg border border-amber bg-amber-soft px-6 py-2.5 text-[13px] text-amber">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
      {submitError ? <ErrorCard error={submitError} title="定时配置保存失败" /> : null}
      <div>
        <Button type="submit" disabled={problems.length > 0 || submitting || !writable} title={writable ? undefined : '服务未开放写入'}>
          {submitting ? '保存中…' : '保存定时配置'}
        </Button>
        {!writable && <p className="mt-1 text-xs text-ink-3">（当前服务未开放写入，无法提交）</p>}
      </div>
    </form>
  )
}
