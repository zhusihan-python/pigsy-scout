// I4 运营内部核查记录区：工作台商机（博主线）与需求线索（采购线）共用的列表与表单。
// 记录只描述核查本身：问题、结果、证据出处、后续事项。保存不触发买家回复、需求确认、阶段变更，
// 不计入独立信号数或成熟批次统计（服务端只增 admin_verification_notes 一行）。
import { useEffect, useRef, useState } from 'react'
import {
  NOTE_NOTICE,
  NOTE_RESULT_LABEL,
  NOTE_RESULT_OPTIONS,
  type DataMode,
  type NoteDraft,
  type NoteResult,
  type VerificationNote,
} from '@/api'
import { formatBeijing } from '@/lib/utils'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useSaveVerificationNote } from '@/hooks'

/**
 * 首屏速览条（复检）：核查主按钮 + 当前核查问题全文 + 原文主入口，保证在 1280×720 视口
 * 无需滚动即可见。放在抽屉标题区下（采购线）或业务块顶部（博主线）；
 * onOpen 触发同组件 VerificationNoteSection 的 openSignal（打开表单并滚动到核查区）。
 */
export function VerifyPrimaryBar({ question, original, onOpen }: {
  question: string
  /** 原文主入口（人读原文）；没有可展示地址时不渲染该行 */
  original?: { label: string; url: string } | null
  onOpen: () => void
}) {
  return (
    <div className="rounded-md border border-pine/40 bg-pine-soft/40 p-2.5" data-verify-primary="true">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={onOpen}>记录核查结果</Button>
        <span className="text-xs font-medium text-ink-2">当前核查问题</span>
      </div>
      <p className="mt-1 whitespace-normal text-[13px]" data-verify-question="true">{question}</p>
      {original && (
        <p className="mt-1 text-xs text-ink-2">
          原文：{' '}
          <a href={original.url} target="_blank" rel="noopener noreferrer nofollow" data-verify-original="true"
             className="break-all text-pine underline underline-offset-2">
            {original.label} ↗
          </a>
        </p>
      )}
    </div>
  )
}

const control = 'h-8 w-full rounded-md border border-input bg-transparent px-2.5 text-sm'

const RESULT_BADGE: Record<NoteResult, string> = {
  verified: 'border-pine bg-pine-soft text-pine',
  partial: 'border-amber bg-amber-soft text-amber',
  unresolved: 'border-border bg-muted text-ink-2',
}

function NoteRow({ note }: { note: VerificationNote }) {
  return (
    <li className="border-b border-[#e8ebe7] py-2 text-[13px] last:border-0">
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Badge variant="outline" className={`shrink-0 ${RESULT_BADGE[note.result] ?? ''}`}>
          {note.result_label || NOTE_RESULT_LABEL[note.result]}
        </Badge>
        <span className="min-w-0 flex-1 font-medium">{note.question}</span>
      </span>
      {note.note && <span className="mt-1 block whitespace-normal text-ink-2">{note.note}</span>}
      <span className="mt-1 block break-all text-xs text-ink-3">证据出处：{note.evidence_ref}</span>
      {note.follow_up && <span className="mt-0.5 block text-xs text-ink-2">后续事项：{note.follow_up}</span>}
      <span className="mt-0.5 block text-xs text-ink-3">
        {note.operator} · {formatBeijing(note.recorded_at)} 北京时间记录
      </span>
    </li>
  )
}

/**
 * 核查记录区：列表 + 「记录核查结果」表单。kind 决定保存到哪条线（同一存储）；
 * 提交成功后响应里刷新过的详情已写回查询缓存，这里直接反映新记录。
 * openSignal：外部主操作（如首屏「标题/问题旁」的核查按钮）递增触发——打开表单并把本区滚入视口。
 */
export function VerificationNoteSection({
  mode,
  kind,
  entityId,
  notes,
  question,
  openSignal = 0,
  hideTrigger = false,
}: {
  mode: DataMode
  kind: 'demand' | 'opportunity'
  entityId: string
  notes: VerificationNote[]
  /** 预填的当前核查问题（列表与详情读取的同一个问题） */
  question?: string
  openSignal?: number
  /** 首屏已有主操作入口（如标题/问题旁的核查按钮）时，表单收起状态下不再重复出现本区自己的同名触发按钮 */
  hideTrigger?: boolean
}) {
  const [open, setOpen] = useState(false)
  const sectionRef = useRef<HTMLElement>(null)
  const [values, setValues] = useState<NoteDraft>({
    question: question ?? '',
    result: 'partial',
    note: '',
    evidence_ref: '',
    follow_up: '',
    operator: '',
  })
  const [invalid, setInvalid] = useState<string[]>([])
  const save = useSaveVerificationNote(mode, kind, entityId)
  useEffect(() => {
    if (openSignal > 0) {
      setOpen(true)
      // jsdom 没有 scrollIntoView：浏览器里滚到核查区，测试环境跳过
      sectionRef.current?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
    }
  }, [openSignal])
  const set = (name: keyof NoteDraft, value: string) => setValues((prev) => ({ ...prev, [name]: value }))
  const submit = () => {
    const missing = (['question', 'evidence_ref', 'operator'] as const)
      .filter((name) => !values[name]?.trim())
      .map((name) => ({ question: '核查问题', evidence_ref: '证据出处', operator: '操作人' })[name])
    setInvalid(missing)
    if (missing.length > 0 || save.isPending) return
    save.mutate(
      {
        question: values.question!.trim(),
        result: values.result!,
        note: values.note?.trim() || undefined,
        evidence_ref: values.evidence_ref!.trim(),
        follow_up: values.follow_up?.trim() || undefined,
        operator: values.operator!.trim(),
      },
      // 幂等重放（同键同内容的重复提交）保留表单并提示「已保存过」；新记录已写入缓存，收起表单
      { onSuccess: (result) => { if (!result.data.replayed) setOpen(false) } },
    )
  }
  return (
    <section aria-labelledby="vn-notes" ref={sectionRef}>
      <h3 id="vn-notes" className="mb-2 text-[13px] font-semibold text-ink-2">
        运营核查记录 <span className="font-normal">共 {notes.length} 条</span>
      </h3>
      <p className="mb-2 rounded-md border border-border px-3 py-2 text-xs text-ink-2" data-verification="true">
        {NOTE_NOTICE}
      </p>
      {notes.length === 0 ? (
        <p className="text-[13px] text-ink-2">还没有核查记录。</p>
      ) : (
        <ul>
          {notes.map((note) => <NoteRow key={note.note_id} note={note} />)}
        </ul>
      )}
      {open ? (
        <form
          className="mt-2 grid gap-2"
          noValidate
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <div className="grid gap-0.5">
            <label htmlFor="vn-question" className="text-xs font-medium text-ink-2">
              核查问题<span aria-hidden className="text-brick"> *</span>
            </label>
            <textarea
              id="vn-question"
              rows={2}
              disabled={save.isPending}
              value={values.question ?? ''}
              onChange={(e) => set('question', e.target.value)}
              className={`${control} h-auto py-1.5`}
              aria-invalid={invalid.includes('核查问题') || undefined}
            />
            {invalid.includes('核查问题') && <p role="alert" className="text-xs text-brick">请填写核查问题</p>}
          </div>
          <div className="grid gap-0.5">
            <label htmlFor="vn-result" className="text-xs font-medium text-ink-2">核查结果</label>
            <select
              id="vn-result"
              disabled={save.isPending}
              value={values.result ?? 'partial'}
              onChange={(e) => set('result', e.target.value)}
              className={control}
            >
              {NOTE_RESULT_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{option.label}</option>
              ))}
            </select>
          </div>
          <div className="grid gap-0.5">
            <label htmlFor="vn-note" className="text-xs font-medium text-ink-2">
              核查明细<span className="font-normal text-ink-3">（已解答与仍缺的内容、文件名、版本、行号等）</span>
            </label>
            <textarea
              id="vn-note"
              rows={3}
              disabled={save.isPending}
              value={values.note ?? ''}
              onChange={(e) => set('note', e.target.value)}
              className={`${control} h-auto py-1.5`}
            />
          </div>
          <div className="grid gap-0.5">
            <label htmlFor="vn-evidence" className="text-xs font-medium text-ink-2">
              证据出处<span aria-hidden className="text-brick"> *</span>
            </label>
            <Input
              id="vn-evidence"
              disabled={save.isPending}
              value={values.evidence_ref ?? ''}
              onChange={(e) => set('evidence_ref', e.target.value)}
              placeholder="链接、文件名与行号、授权记录引用等"
              aria-invalid={invalid.includes('证据出处') || undefined}
            />
            {invalid.includes('证据出处') && <p role="alert" className="text-xs text-brick">请填写证据出处</p>}
          </div>
          <div className="grid gap-0.5">
            <label htmlFor="vn-follow" className="text-xs font-medium text-ink-2">
              后续事项<span className="font-normal text-ink-3">（缺件复核日期、剩余问题等，可留空）</span>
            </label>
            <Input
              id="vn-follow"
              disabled={save.isPending}
              value={values.follow_up ?? ''}
              onChange={(e) => set('follow_up', e.target.value)}
            />
          </div>
          <div className="grid gap-0.5">
            <label htmlFor="vn-operator" className="text-xs font-medium text-ink-2">
              操作人<span aria-hidden className="text-brick"> *</span>
            </label>
            <Input
              id="vn-operator"
              disabled={save.isPending}
              value={values.operator ?? ''}
              onChange={(e) => set('operator', e.target.value)}
              aria-invalid={invalid.includes('操作人') || undefined}
            />
            {invalid.includes('操作人') && <p role="alert" className="text-xs text-brick">请填写操作人</p>}
          </div>
          {save.isError && (
            <ErrorText error={save.error} onRetry={() => save.reset()} />
          )}
          <div className="flex items-center gap-2">
            <Button type="submit" size="sm" disabled={save.isPending}>
              {save.isPending ? '正在保存…' : '保存核查记录'}
            </Button>
            <Button type="button" variant="ghost" size="sm" disabled={save.isPending} onClick={() => setOpen(false)}>
              取消
            </Button>
            {save.isSuccess && save.data?.data.replayed && (
              <span className="text-xs text-ink-2">这一条已经保存过（幂等重放），没有重复记录。</span>
            )}
          </div>
        </form>
      ) : hideTrigger ? null : (
        <Button variant="outline" size="sm" className="mt-2" onClick={() => setOpen(true)}>
          记录核查结果
        </Button>
      )}
    </section>
  )
}

function ErrorText({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const message = error instanceof Error ? error.message : String(error)
  return (
    <p role="alert" className="text-xs text-brick">
      保存失败：{message}
      <button type="button" className="ml-1 underline underline-offset-2" onClick={onRetry}>清除</button>
    </p>
  )
}
