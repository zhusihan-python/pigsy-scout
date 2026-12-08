// M7 项目动作表单：带表单的五种动作共用一个面板（启动实施在商机详情发起，其余在项目详情），登记实际收支是数值表单。
// 校验先在界面逐条拦下，提交经 useProjectAction；这里不判定业务规则，能否执行以服务端为准。
import { useId, useState, type ReactNode } from 'react'
import { RefreshCw } from 'lucide-react'
import {
  ACTION_FIELDS,
  ACTION_LABEL,
  ACTUALS_NOTE,
  SCOPE_LABEL,
  actionBody,
  actualsBody,
  customFieldsOf,
  emptyActualsDraft,
  isConflict,
  isNetworkError,
  metricOf,
  validateActionDraft,
  validateActualsDraft,
  type ActionField,
  type ActualsDraft,
  type ActualsScope,
  ApiError,
  type DataMode,
  type FieldValues,
  type FormAction,
  type ProjectDetail,
  type ProjectRequirements,
} from '@/api'
import { useProjectAction } from '@/hooks'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

export interface ReloadState {
  /** 最近一次成功读取的时刻；冲突之后它变了才算重新读到最新记录 */
  dataUpdatedAt: number
  isError: boolean
  isFetching: boolean
  refetch: () => void
}

const CONTROL = 'w-full rounded-lg border border-input bg-transparent px-2.5 text-sm'

/**
 * 提交限制：409 version_conflict 之后，在详情重新读取成功之前不再允许提交（重读失败就一直是冲突状态），
 * 已填写的内容保留，换用新版本重提时是新的意图。reload 为 null 的动作（启动实施）不走这一步。
 */
function useSubmitGuard(error: unknown, reload: ReloadState | null) {
  const conflicted = error !== null && isConflict(error)
  /** 最近一次提交错误及其出现时详情的读取时刻；错误清掉（再次提交）或换了新错误时重新记 */
  const [seen, setSeen] = useState<{ error: unknown; updatedAt: number } | null>(null)
  // 渲染期对齐：只在错误对象变化时写一次状态，同一错误反复渲染不再触发
  if ((seen?.error ?? null) !== error) setSeen(error === null ? null : { error, updatedAt: reload?.dataUpdatedAt ?? 0 })
  return { conflicted, blocked: reload !== null && conflicted && seen !== null && seen.updatedAt === reload.dataUpdatedAt }
}

function SubmitAlert({ error, conflicted, reload }: { error: unknown; conflicted: boolean; reload: ReloadState | null }) {
  if (error === null) return null
  if (conflicted && reload) {
    return (
      <div role="alert" className="mt-3 rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px]">
        <p>项目已被更新，这次没有保存。请刷新并核对最新记录后重新提交；已填写的内容保留。</p>
        {reload.isError && <p className="mt-1 font-medium">刷新失败：在重新读到最新记录之前不能提交。</p>}
        <Button variant="outline" size="sm" className="mt-2" onClick={() => void reload.refetch()} disabled={reload.isFetching}>
          <RefreshCw /> 刷新
        </Button>
      </div>
    )
  }
  const api = error instanceof ApiError ? error : null
  return (
    <div role="alert" className="mt-3 rounded-md border border-brick bg-brick-soft px-3 py-2 text-[13px]">
      <p>
        {isNetworkError(error)
          ? '网络失败：是否已保存未知。再次提交会按同一次意图重送，服务端只生效一次。'
          : `没有保存：${error instanceof Error ? error.message : String(error)}`}
      </p>
      {api?.code && (
        <p className="mt-1 font-mono text-xs text-muted-foreground">
          code={api.code}
          {api.status ? ` · HTTP ${api.status}` : ''}
          {api.requestId ? ` · request_id=${api.requestId}` : ''}
        </p>
      )}
    </div>
  )
}

function Problems({ problems }: { problems: string[] }) {
  if (problems.length === 0) return null
  return (
    <ul role="alert" className="list-disc pl-5 text-[13px] text-brick">
      {problems.map((problem) => (
        <li key={problem}>{problem}</li>
      ))}
    </ul>
  )
}

function OperatorField({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  return (
    <div className="grid max-w-sm gap-1">
      <Label htmlFor={id}>操作人<span aria-hidden className="text-brick"> *</span></Label>
      <Input id={id} value={value} onChange={(e) => onChange(e.target.value)} aria-required="true" />
    </div>
  )
}

function FieldInput({ id, field, value, onChange }: { id: string; field: ActionField; value: string; onChange: (value: string) => void }) {
  if (field.kind === 'select') {
    return (
      <select id={id} className={`${CONTROL} h-8`} value={value} aria-required={field.required} onChange={(e) => onChange(e.target.value)}>
        <option value="">请选择</option>
        {field.options?.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    )
  }
  if (field.kind === 'long') return <textarea id={id} rows={3} className={`${CONTROL} py-2`} value={value} aria-required={field.required} onChange={(e) => onChange(e.target.value)} />
  return (
    <Input
      id={id}
      type={field.kind === 'date' ? 'date' : field.kind === 'time' ? 'datetime-local' : 'text'}
      value={value}
      aria-required={field.required}
      onChange={(e) => onChange(e.target.value)}
    />
  )
}

function Buttons({ pending, blocked, onCancel }: { pending: boolean; blocked: boolean; onCancel: () => void }) {
  return (
    <div className="flex flex-wrap gap-2">
      <Button type="submit" size="sm" disabled={pending || blocked}>
        保存
      </Button>
      <Button type="button" variant="outline" size="sm" disabled={pending} onClick={onCancel}>
        取消
      </Button>
    </div>
  )
}

/** 带表单的五种动作共用的面板。version 是表单读到的项目版本（尚未启动为 0），过期返回 409 version_conflict */
export function ProjectActionForm({
  mode,
  projectId,
  action,
  version,
  requirements,
  assessmentId,
  reload,
  alsoInvalidate,
  lead,
  onError,
  onDone,
}: {
  mode: DataMode
  projectId: string
  action: FormAction
  version: number
  /** 对应阶段的字段要求：自定义交接字段从这里来；没有要求时为 null */
  requirements: ProjectRequirements | null
  /** 启动实施的实施基准（商机详情 handover.assessment_id） */
  assessmentId?: string
  reload: ReloadState | null
  /** 动作同时影响到的其他读取，成功后一并回到服务状态 */
  alsoInvalidate?: readonly unknown[][]
  /** 动作字段之前显示的只读信息 */
  lead?: ReactNode
  /** 服务端拒绝时通知调用方（如已启动实施 409 project_already_started） */
  onError?: (error: unknown) => void
  onDone: (message: string) => void
}) {
  const mutation = useProjectAction(mode, projectId, alsoInvalidate)
  const formId = useId()
  const [values, setValues] = useState<FieldValues>({})
  const [extra, setExtra] = useState<FieldValues>({})
  const [problems, setProblems] = useState<string[]>([])
  const error = mutation.error ?? null
  const { conflicted, blocked } = useSubmitGuard(error, reload)
  const custom = customFieldsOf(requirements)

  const submit = () => {
    const operator = (values.operator ?? '').trim()
    const found = validateActionDraft(action, values, extra, requirements)
    setProblems(found)
    if (found.length > 0) return
    // 挂起期间的重复点击由 useAdminMutation 拦下，只发一次
    mutation.mutate(actionBody(action, values, extra, requirements, { expected_version: version, operator }, assessmentId), {
      onSuccess: (result) => onDone(`已记录：${ACTION_LABEL[result.data.action.action]}`),
      onError,
    })
  }

  return (
    <div data-action-panel={action} className="mt-3 rounded-lg border border-border bg-white p-4">
      <h3 className="text-sm font-semibold">{ACTION_LABEL[action]}</h3>
      <SubmitAlert error={error} conflicted={conflicted} reload={reload} />
      <form
        className="mt-3 grid gap-3"
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        {lead}
        <OperatorField id={`${formId}-operator`} value={values.operator ?? ''} onChange={(value) => setValues((prev) => ({ ...prev, operator: value }))} />
        {ACTION_FIELDS[action].map((field) => (
          <div key={field.name} className="grid max-w-xl gap-1">
            <Label htmlFor={`${formId}-${field.name}`}>
              {field.label}
              {field.required && <span aria-hidden className="text-brick"> *</span>}
            </Label>
            <FieldInput id={`${formId}-${field.name}`} field={field} value={values[field.name] ?? ''} onChange={(value) => setValues((prev) => ({ ...prev, [field.name]: value }))} />
          </div>
        ))}
        {custom.length > 0 && (
          <fieldset className="grid gap-3">
            <legend className="text-[13px] font-medium">版本要求的交接字段</legend>
            {custom.map((field) => (
              <div key={field.name} className="grid max-w-xl gap-1">
                <Label htmlFor={`${formId}-extra-${field.name}`}>
                  {field.name}
                  {field.requirement === '必填' && <span aria-hidden className="text-brick"> *</span>}
                </Label>
                <Input
                  id={`${formId}-extra-${field.name}`}
                  value={extra[field.name] ?? ''}
                  aria-required={field.requirement === '必填'}
                  onChange={(e) => setExtra((prev) => ({ ...prev, [field.name]: e.target.value }))}
                />
              </div>
            ))}
          </fieldset>
        )}
        <Problems problems={problems} />
        <Buttons pending={mutation.isPending} blocked={blocked} onCancel={() => onDone('')} />
      </form>
    </div>
  )
}

function AmountField({ id, label, required, hint, value, onChange }: { id: string; label: string; required: boolean; hint?: string; value: string; onChange: (value: string) => void }) {
  return (
    <div className="grid max-w-md gap-1">
      <Label htmlFor={id}>
        {label}
        {required && <span aria-hidden className="text-brick"> *</span>}
      </Label>
      <div className="flex flex-wrap items-center gap-2">
        <Input id={id} type="number" min={0} step="any" className="w-40" value={value} aria-required={required} onChange={(e) => onChange(e.target.value)} />
        {hint && <span className="text-xs text-ink-2">{hint}</span>}
      </div>
    </div>
  )
}

/**
 * 登记实际收支。键、币种与收益周期取自详情的 actuals_form（须与实施基准一致）；
 * 收入、数量、成本项与人工小时必须已知：留空即未知，界面拦下并列出缺项，不提交也不记零。
 */
export function ProjectActualsForm({
  mode,
  projectId,
  project,
  reload,
  onDone,
}: {
  mode: DataMode
  projectId: string
  project: ProjectDetail
  reload: ReloadState | null
  onDone: (message: string) => void
}) {
  const form = project.actuals_form
  const scopes = (Object.keys(SCOPE_LABEL) as ActualsScope[]).filter((scope) => form?.[scope] !== undefined)
  const mutation = useProjectAction(mode, projectId)
  const formId = useId()
  const [scope, setScope] = useState<ActualsScope>(scopes[0] ?? 'primary')
  /** 各口径的草稿分开存，切换口径不丢已填内容 */
  const [drafts, setDrafts] = useState<Partial<Record<ActualsScope, ActualsDraft>>>({})
  const [problems, setProblems] = useState<string[]>([])
  const error = mutation.error ?? null
  const { conflicted, blocked } = useSubmitGuard(error, reload)
  const current = form?.[scope]
  const draft = (current && drafts[scope]) ?? emptyActualsDraft(current ?? { currency: '', period: '', items: [], quantities: [] }, scope)
  const patch = (change: Partial<ActualsDraft>) =>
    setDrafts((prev) => ({ ...prev, [scope]: { ...(current ? prev[scope] ?? emptyActualsDraft(current, scope) : draft), ...change } }))
  const summary = project.baseline.summary_metrics
  const hintOf = (key: string, unit: string) => {
    const estimate = metricOf(summary, key)
    return estimate === null ? undefined : `估算 ${estimate} ${unit}`
  }

  const submit = () => {
    if (!current) return
    const found = validateActualsDraft(draft, current)
    setProblems(found)
    if (found.length > 0) return
    mutation.mutate(actualsBody(draft, current, { expected_version: project.version, operator: draft.operator.trim() }), {
      onSuccess: (result) => onDone(`已记录：${ACTION_LABEL[result.data.action.action]}`),
    })
  }

  return (
    <div data-action-panel="record_actuals" className="mt-3 rounded-lg border border-border bg-white p-4">
      <h3 className="text-sm font-semibold">{ACTION_LABEL.record_actuals}</h3>
      <SubmitAlert error={error} conflicted={conflicted} reload={reload} />
      {!current ? (
        <p className="mt-3 text-[13px] text-ink-2">没有可登记的口径：实施基准没有建模结果。</p>
      ) : (
        <form
          className="mt-3 grid gap-3"
          noValidate
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <p className="max-w-2xl text-xs text-ink-2">{ACTUALS_NOTE}</p>
          <OperatorField id={`${formId}-operator`} value={draft.operator} onChange={(value) => patch({ operator: value })} />
          {scopes.length > 1 ? (
            <div className="grid max-w-sm gap-1">
              <Label htmlFor={`${formId}-scope`}>口径</Label>
              <select id={`${formId}-scope`} className={`${CONTROL} h-8`} value={scope} onChange={(e) => setScope(e.target.value as ActualsScope)}>
                {scopes.map((option) => (
                  <option key={option} value={option}>
                    {SCOPE_LABEL[option]}
                  </option>
                ))}
              </select>
            </div>
          ) : (
            <p className="text-[13px]">口径：{SCOPE_LABEL[scope]}</p>
          )}
          <p className="text-[13px]">
            币种与收益周期：<span className="font-medium">{current.currency} · {current.period}</span>
            <span className="ml-1.5 text-ink-2">须与实施基准一致</span>
          </p>
          <AmountField id={`${formId}-revenue`} label="实际收入" required value={draft.revenue} onChange={(value) => patch({ revenue: value })} />
          {current.quantities.map(({ key, label }) => (
            <AmountField key={key} id={`${formId}-quantity-${key}`} label={label} required value={draft.quantities[key] ?? ''} onChange={(value) => patch({ quantities: { ...draft.quantities, [key]: value } })} />
          ))}
          {current.items.map(({ key, label }) => (
            <AmountField key={key} id={`${formId}-item-${key}`} label={label} required value={draft.items[key] ?? ''} onChange={(value) => patch({ items: { ...draft.items, [key]: value } })} />
          ))}
          <AmountField id={`${formId}-labor-hours`} label="实际人工小时" required hint={hintOf('labor_hours', '小时')} value={draft.labor_hours} onChange={(value) => patch({ labor_hours: value })} />
          <AmountField id={`${formId}-labor-rate`} label="实际人工时薪" required={false} value={draft.labor_hourly_rate} onChange={(value) => patch({ labor_hourly_rate: value })} />
          <AmountField id={`${formId}-peak-cash`} label="实际峰值资金占用" required={false} hint={hintOf('peak_cash', current.currency)} value={draft.peak_cash} onChange={(value) => patch({ peak_cash: value })} />
          <div className="grid max-w-xl gap-1">
            <Label htmlFor={`${formId}-evidence`}>
              收支凭据出处<span aria-hidden className="text-brick"> *</span>
            </Label>
            <Input id={`${formId}-evidence`} value={draft.evidence_ref} aria-required="true" onChange={(e) => patch({ evidence_ref: e.target.value })} />
          </div>
          <div className="grid max-w-xl gap-1">
            <Label htmlFor={`${formId}-note`}>备注</Label>
            <Input id={`${formId}-note`} value={draft.note} onChange={(e) => patch({ note: e.target.value })} />
          </div>
          <Problems problems={problems} />
          <Buttons pending={mutation.isPending} blocked={blocked} onCancel={() => onDone('')} />
        </form>
      )}
    </div>
  )
}
