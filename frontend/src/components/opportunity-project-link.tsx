import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router'
import {
  LIST_PARAM,
  ApiError,
  apiFor,
  contextOf,
  handoverOf,
  projectPath,
  stageLabel,
  type DataMode,
  type HandoverView,
  type ManageOpportunityDetail,
} from '@/api'
import { ProjectActionForm } from '@/components/project-action-form'
import { Button } from '@/components/ui/button'

/** 启动实施这一次提交的结局：已记录，或被别的请求抢先（409 project_already_started） */
type StartOutcome = 'started' | 'taken'

/**
 * 商机详情里的「项目」一行（M7）：商机与项目双向定位。往返保留数据模式、商机列表条件与项目列表条件：
 * 商机页的查询串（含已打开的商机）带到项目详情，项目详情的「返回商机」据此回到同一处。
 */
export function OpportunityProjectRow({ mode, detail }: { mode: DataMode; detail: ManageOpportunityDetail }) {
  // 提交后的提示放在这一行，不放在启动入口里：提交之后商机详情会重新读取，这一行随之从「可以启动」变成「已立项」，
  // 启动入口被卸载，放在它里面的提示会跟着消失。提示只属于发生的那条商机，换一条商机不沿用。
  const [outcome, setOutcome] = useState<{ id: string; kind: StartOutcome } | null>(null)
  const view = handoverOf(detail)
  // 服务端没有给出项目定位块（未装配项目管理），或本构建未接入项目数据时不显示这一行
  if (!view || !apiFor(mode).projects) return null
  const mine = outcome !== null && outcome.id === detail.id ? outcome.kind : null
  return (
    <>
      <dt className="text-ink-2">项目</dt>
      <dd className="min-w-0 break-words">
        {mine !== null ? (
          <p role="status">
            {mine === 'started' ? '已记录：启动实施。' : '项目已由别的请求启动实施。'}
            {/* 商机详情重读到已立项之后，入口按服务端给的阶段；重读完成之前按实施中 */}
            <ProjectLink mode={mode} projectId={view.projectId} stage={view.state === 'started' ? view.stage : 'implementation'} title={detail.title} />
          </p>
        ) : view.state === 'started' ? (
          <ProjectLink mode={mode} projectId={view.projectId} stage={view.stage} title={detail.title} />
        ) : view.state === 'eligible' ? (
          <StartImplementation
            mode={mode}
            detail={detail}
            view={view}
            onOutcome={(kind) => setOutcome(kind === null ? null : { id: detail.id, kind })}
          />
        ) : (
          <span className="block" data-handover="blocked">
            <span className="font-medium">尚不能启动实施</span>
            <ul className="mt-0.5 list-disc pl-4 text-ink-2">
              {view.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </span>
        )}
      </dd>
    </>
  )
}

/** 已立项：到项目详情的入口。title 是来源商机标题，与项目列表里的项目名同值 */
function ProjectLink({ mode, projectId, stage, title }: { mode: DataMode; projectId: string; stage: string; title: string }) {
  const [params] = useSearchParams()
  const to = projectPath(projectId, mode, { opp: contextOf(params, [LIST_PARAM]), list: params.get(LIST_PARAM) })
  return (
    <Link to={to} className="rounded text-pine underline-offset-2 hover:underline focus-visible:outline-pine">
      查看项目：{title || '（商机已不在商机中心）'}（{stageLabel(stage)}）
    </Link>
  )
}

/**
 * 现在可以启动实施：入口与表单。提交带版本 0（尚未启动）；别的请求先启动了则 409，商机详情重读后这一行回到服务状态。
 * 提交的结局交给调用方显示（留在这一行里，见 OpportunityProjectRow）。
 */
function StartImplementation({
  mode,
  detail,
  view,
  onOutcome,
}: {
  mode: DataMode
  detail: ManageOpportunityDetail
  view: Extract<HandoverView, { state: 'eligible' }>
  onOutcome: (kind: StartOutcome | null) => void
}) {
  const client = useQueryClient()
  const [open, setOpen] = useState(false)
  const own = ['opportunity-manage', mode, detail.id]
  return (
    <span className="block" data-handover="eligible">
      <span>尚未启动实施，现在可以启动。</span>
      <Button
        variant="outline"
        size="sm"
        className="ml-1.5"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open)
        }}
      >
        {open ? '收起' : '启动实施'}
      </Button>
      {open && (
        <ProjectActionForm
          mode={mode}
          projectId={view.projectId}
          action="start_implementation"
          version={0}
          requirements={view.requirements}
          assessmentId={view.assessmentId}
          reload={null}
          alsoInvalidate={[own]}
          lead={
            <p className="text-xs text-ink-2">
              实施基准（已完成的精算估算）：<span className="font-mono">{view.assessmentId}</span>
            </p>
          }
          onError={(error) => {
            // 已被别的请求启动：换成写明原因的提示与入口，商机详情重读后这一行自行变成已立项
            if (error instanceof ApiError && error.code === 'project_already_started') {
              void client.invalidateQueries({ queryKey: own })
              onOutcome('taken')
            }
          }}
          onDone={(message) => onOutcome(message ? 'started' : null)}
        />
      )}
    </span>
  )
}
