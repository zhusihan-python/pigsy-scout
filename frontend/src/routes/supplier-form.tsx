// M6 资源中心 · 供应商档案表单：新建（/resources/new）与编辑（/resources/:id/edit）。
// 两种情况共用一份表单；提交失败按业务拒绝、写入被拒与网络失败分开提示，冲突时重新读取并保留表单内容。
import { useId, useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import {
  ApiError,
  isConflict,
  isDuplicate,
  isNetworkError,
  isWriteRejected,
  patchSearch,
  validateOperator,
  validateSupplierDraft,
  type AdminSupplierDetail,
  type AdminSupplierWriteResult,
  type DataMode,
  type SupplierDraft,
  type SupplierEnvelope,
} from '@/api'
import { ErrorCard, EmptyCard } from '@/components/data-state'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useCreateSupplier, useEditSupplier, useSupplierAccess, useSupplierDetail } from '@/hooks'
import { useDataMode, withMode } from '@/data-mode'

export const control = 'h-8 w-full rounded-md border border-input bg-transparent px-2.5 text-sm'

/** 操作人：契约上每次写入必填（进写入审计记录）；新建、编辑、联系登记与报价关联共用 */
export function OperatorField({ id, value, onChange, disabled, invalid }: {
  id: string
  value: string
  onChange: (value: string) => void
  disabled?: boolean
  invalid?: boolean
}) {
  return (
    <div className="grid gap-0.5">
      <label htmlFor={id} className="text-xs font-medium text-ink-2">
        操作人<span aria-hidden className="text-brick"> *</span>
      </label>
      <Input id={id} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} aria-invalid={invalid || undefined} />
      {invalid && <p role="alert" className="text-xs text-brick">请填写操作人</p>}
    </div>
  )
}

/**
 * 提交失败的三类提示分开：业务拒绝（按提示修改后再提交）、写入被拒（实例只读，不会显示为已保存）、
 * 网络失败（结果未知，可直接重送）。版本冲突与重复防护由调用方按场景给出提示，这里不重复。
 */
export function SubmitError({ error, title = '提交未成功' }: { error: unknown; title?: string }) {
  if (isConflict(error) || isDuplicate(error)) return null
  if (isNetworkError(error)) {
    return (
      <div>
        <ErrorCard error={error} title={title} />
        <p className="mt-1 text-xs text-ink-2">网络失败：这次提交是否已保存未知。可直接再次提交，内容不变时服务端按幂等键返回原记录，不会重复登记。</p>
      </div>
    )
  }
  if (isWriteRejected(error)) {
    return (
      <div>
        <ErrorCard error={error} title="写入被拒绝" />
        <p className="mt-1 text-xs text-ink-2">当前实例未开放管理写入；本页不改写数据，也不会显示为已保存。</p>
      </div>
    )
  }
  return (
    <div>
      <ErrorCard error={error} title={title} />
      <p className="mt-1 text-xs text-ink-2">服务端没有接受这次提交：按提示修改后再提交。</p>
    </div>
  )
}

const EMPTY: SupplierDraft = { name: '', category: '', region: '', contact_person: '', contact_method: '', notes: '' }
const draftFrom = (item: AdminSupplierDetail): SupplierDraft => ({
  name: item.name,
  category: item.category ?? '',
  region: item.region ?? '',
  contact_person: item.contact_person ?? '',
  contact_method: item.contact_method ?? '',
  notes: item.notes ?? '',
})
const isNotFound = (error: unknown): boolean => error instanceof ApiError && error.status === 404

const heading = 'text-[22px] font-semibold tracking-tight'

/** 不可写时的说明：管理能力读取中、读取失败与只读实例分开；任何情形下不出表单 */
function ReadOnly({ children }: { children?: ReactNode }) {
  return (
    <>
      <h1 className={heading}>供应商档案</h1>
      <div className="mt-3 max-w-xl">{children}</div>
    </>
  )
}

export function SupplierEditPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const mode = useDataMode()
  const access = useSupplierAccess(mode)
  // from：来源列表的筛选与页码，返回时原样带回；编辑返回到该供应商的详情
  const from = params.get('from') ?? ''
  const backSearch = (selected?: string) => withMode(mode, patchSearch(new URLSearchParams(from), { selected }).toString()) || undefined
  const back = (selected?: string) => (
    <Button variant="outline" size="sm" nativeButton={false} render={<Link to={{ pathname: '/resources', search: backSearch(selected) }} />}>
      返回列表
    </Button>
  )
  const detail = useSupplierDetail(mode, id, access.writable)

  if (!access.writable) {
    return (
      <ReadOnly>
        {access.settling ? (
          <p className="text-[13px] text-ink-2" aria-busy="true">正在确认管理能力…</p>
        ) : access.failed ? (
          <ErrorCard error={access.error} onRetry={access.retry} title="管理能力读取失败：未打开表单" />
        ) : (
          <>
            <p role="note" data-readonly="true" className="rounded-lg border border-border bg-white p-4 text-sm">
              {access.note}
              {access.reason && ` 服务端原因：${access.reason}`}
            </p>
            <div className="mt-3">{back()}</div>
          </>
        )}
      </ReadOnly>
    )
  }

  if (id) {
    // 重新读取失败时保留已读到的档案与表单，另给失败原因与重试
    if (detail.isError && !detail.data) {
      return (
        <ReadOnly>
          {isNotFound(detail.error) ? (
            <EmptyCard title="找不到该供应商" action={back()}>该档案不存在或已被删除。请从列表重新打开，或按名称搜索。</EmptyCard>
          ) : (
            <ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="供应商档案加载失败" />
          )}
        </ReadOnly>
      )
    }
    if (!detail.data) {
      return (
        <ReadOnly>
          <p className="text-[13px] text-ink-2" aria-busy="true">正在读取档案…</p>
        </ReadOnly>
      )
    }
    const current = detail.data.data
    return (
      <>
        <h1 className={heading}>编辑供应商档案</h1>
        {detail.isError && <div className="mt-3 max-w-xl"><ErrorCard error={detail.error} onRetry={() => void detail.refetch()} title="档案重新读取失败：表单内容已保留" /></div>}
        <SupplierForm
          key={id}
          mode={mode}
          initial={current}
          reloadFailed={detail.isError}
          onReload={() => detail.refetch()}
          back={back(current.supplier_id)}
          backSearch={backSearch(current.supplier_id)}
        />
      </>
    )
  }

  return (
    <>
      <h1 className={heading}>新建供应商档案</h1>
      <SupplierForm key="new" mode={mode} onReload={async () => {}} back={back()} backSearch={backSearch()} />
    </>
  )
}

const FIELDS: { name: keyof SupplierDraft; label: string; required?: boolean; kind?: 'textarea'; hint?: string }[] = [
  { name: 'name', label: '供应商名称', required: true, hint: '同名档案由服务端按重复防护拦截，不会自动合并' },
  { name: 'category', label: '品类' },
  { name: 'region', label: '地区' },
  { name: 'contact_person', label: '联系人' },
  { name: 'contact_method', label: '联系方式' },
  { name: 'notes', label: '备注', kind: 'textarea' },
]

/**
 * 档案表单。保存成功回到来源列表并打开该供应商的详情。
 * 编辑的提交版本以草稿基线（打开时读到的档案）为准。档案被他人更新后（409 重读或后台刷新）列出最新值，
 * 操作人显式核对后才允许带新版本提交；重读失败拿不到最新档案时禁止提交，不用旧表单覆盖别人的改动。
 */
function SupplierForm({
  mode,
  initial,
  reloadFailed = false,
  onReload,
  back,
  backSearch,
}: {
  mode: DataMode
  /** 有值为编辑（随每次读取更新，是当前已知的最新档案），没有为新建 */
  initial?: AdminSupplierDetail
  reloadFailed?: boolean
  /** 版本冲突后重新读取档案 */
  onReload: () => Promise<unknown>
  back: ReactNode
  backSearch: string | undefined
}) {
  const create = useCreateSupplier(mode)
  const edit = useEditSupplier(mode, initial?.supplier_id ?? '')
  const navigate = useNavigate()
  const operatorId = useId()
  const [operator, setOperator] = useState('')
  const [values, setValues] = useState<SupplierDraft>(initial ? draftFrom(initial) : EMPTY)
  const [invalid, setInvalid] = useState<string[] | null>(null)
  const [conflict, setConflict] = useState(false)
  const [reloading, setReloading] = useState(false)
  const [duplicate, setDuplicate] = useState(false)
  // 草稿基线：表单内容与提交所带的版本都以打开时读到的档案为准。之后的刷新只更新「最新档案」的展示，
  // 不悄悄把提交版本换成最新的——否则会用旧表单覆盖别人刚保存的内容。
  const [baseline] = useState(initial)
  // 显式核对只对核对时看到的那一版有效；最新版本再变就得重新核对
  const [review, setReview] = useState<{ for: number; ok: boolean }>({ for: 0, ok: false })
  const latestVersion = initial?.version ?? baseline?.version ?? 0
  const stale = initial !== undefined && baseline !== undefined && latestVersion !== baseline.version
  const reviewed = stale && review.for === latestVersion && review.ok
  // 冲突后重读失败：拿不到最新档案就无法核对，禁止提交；重读进行中同样不许提交。
  // 服务端已判定表单读到的版本不是最新——哪怕它相对打开时有变化、也核对过，同样不能带它提交
  const unverifiable = conflict && reloadFailed
  const editBlocked = initial !== undefined && (reloading || unverifiable || (stale && !reviewed))
  /** 最新档案里与打开时不同的字段：核对清单只列这些 */
  const changed =
    initial && baseline
      ? FIELDS.filter((field) => (initial[field.name] ?? '').trim() !== (baseline[field.name] ?? '').trim()).map((field) => ({
          label: field.label,
          value: initial[field.name],
        }))
      : []
  const pending = create.isPending || edit.isPending
  const error = create.error ?? edit.error
  /** 版本冲突后重新读取档案：409 后自动触发，失败后由操作人点「重试读取」 */
  const retryRead = () => {
    setReloading(true)
    void onReload().finally(() => setReloading(false))
  }

  const submit = () => {
    if (editBlocked) return
    const problems = [...validateSupplierDraft(values), ...validateOperator(operator)]
    setInvalid(problems)
    setDuplicate(false)
    if (problems.length > 0) return
    // 提交带基线版本；只有操作人显式核对过最新档案后，才换成核对时看到的那一版
    const version = reviewed ? latestVersion : (baseline?.version ?? latestVersion)
    const done = (result: SupplierEnvelope<AdminSupplierWriteResult>) => void navigate({ pathname: '/resources', search: patchSearch(new URLSearchParams(backSearch), { selected: result.data.supplier.supplier_id }).toString() || undefined })
    const fail = (e: unknown) => {
      if (isConflict(e)) {
        setConflict(true)
        retryRead()
      }
      if (isDuplicate(e)) setDuplicate(true)
    }
    if (initial) edit.mutate({ draft: values, version, operator }, { onSuccess: done, onError: fail })
    else create.mutate({ draft: values, operator }, { onSuccess: done, onError: fail })
  }

  return (
    <form
      className="mt-3 max-w-xl grid gap-2 rounded-lg border border-border bg-white p-4"
      noValidate
      aria-label={initial ? '编辑供应商档案' : '新建供应商档案'}
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      {FIELDS.map((field) => {
        const id = `sp-field-${field.name}`
        return (
          <div key={field.name} className="grid gap-0.5">
            <label htmlFor={id} className="text-xs font-medium text-ink-2">
              {field.label}
              {field.required && <span aria-hidden className="text-brick"> *</span>}
            </label>
            {field.kind === 'textarea' ? (
              <textarea id={id} name={field.name} rows={4} disabled={pending} value={values[field.name]} onChange={(e) => setValues((prev) => ({ ...prev, [field.name]: e.target.value }))} className={`${control} h-auto py-1.5`} />
            ) : (
              <Input id={id} name={field.name} type="text" disabled={pending} value={values[field.name]} onChange={(e) => setValues((prev) => ({ ...prev, [field.name]: e.target.value }))} aria-invalid={invalid?.some((problem) => problem.includes(field.label)) || undefined} />
            )}
            {invalid?.some((problem) => problem.includes(field.label)) && (
              <p role="alert" className="text-xs text-brick">请填写这一项</p>
            )}
            {field.hint && <p className="text-xs text-ink-3">{field.hint}</p>}
          </div>
        )
      })}
      <OperatorField id={operatorId} value={operator} onChange={setOperator} disabled={pending} invalid={invalid?.includes('请填写操作人')} />
      {/* 重读失败时不出核对清单：读到的版本已被服务端判定不是最新，照着它核对没有意义 */}
      {stale && !unverifiable && (
        <div role="alert" className="grid gap-1 rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">
          <p className="font-semibold">档案已被他人更新：你打开时是第 {baseline?.version} 版，当前为第 {latestVersion} 版。</p>
          <p>编辑会整体替换档案字段，提交将覆盖这些最新内容。请核对与打开时不同的项：</p>
          {changed.length === 0 ? (
            <p>档案字段没有变化。</p>
          ) : (
            <ul className="grid gap-0.5">
              {changed.map(({ label, value }) => (
                <li key={label}>{label}：{value === null || value.trim() === '' ? '未知' : value}</li>
              ))}
            </ul>
          )}
          <label className="mt-1 flex items-start gap-2">
            <input
              type="checkbox"
              className="mt-0.5 accent-pine"
              checked={reviewed}
              disabled={pending}
              onChange={(e) => setReview({ for: latestVersion, ok: e.target.checked })}
            />
            <span>已核对以上最新内容，确认按本表单覆盖（带第 {latestVersion} 版提交）</span>
          </label>
        </div>
      )}
      {conflict && (!stale || unverifiable) && (
        <div role="alert" className="grid gap-2 rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">
          {reloading ? (
            <p>服务端提示档案已被更新，正在重新读取。表单内容已保留。</p>
          ) : unverifiable ? (
            <>
              <p>服务端提示档案已被更新，但重新读取失败：拿不到最新档案就无法核对，已禁止提交。请重试读取。</p>
              <div>
                <Button type="button" variant="outline" size="sm" disabled={pending} onClick={retryRead}>重试读取</Button>
              </div>
            </>
          ) : (
            <p>服务端提示档案已被更新，重新读取到的版本与你打开时相同。表单内容已保留，可重新提交，由服务端再判定。</p>
          )}
        </div>
      )}
      {!conflict && reloadFailed && (
        <p role="alert" className="rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">档案重新读取失败。</p>
      )}
      {duplicate && (
        <p role="alert" className="rounded-md border border-amber bg-amber-soft px-3 py-2 text-[13px] text-amber">
          服务端判定为重复供应商：没有保存，也不会按名称自动合并。可返回列表按名称核对已有档案。
        </p>
      )}
      {error !== null && <SubmitError error={error} />}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={pending || editBlocked}>{pending ? '正在保存…' : '保存'}</Button>
        {back}
      </div>
    </form>
  )
}
