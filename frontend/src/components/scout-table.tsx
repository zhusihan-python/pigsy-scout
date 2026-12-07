import { Badge } from '@/components/ui/badge'
import { EmptyCard } from '@/components/data-state'
import type { ScoutView } from '@/api'
import { RUN_LABEL } from '@/api/real-view'
import { formatBeijing } from '@/lib/utils'

/** 没有记录的字段显示未知，不显示空白或推算值 */
function Unknown() {
  return <span className="text-ink-3 italic">未知</span>
}

function Config({ scout }: { scout: ScoutView }) {
  if (scout.enabled === null) return <Unknown />
  return <Badge variant="secondary">{scout.enabled ? '已启用' : '已停用'}</Badge>
}

function Run({ scout }: { scout: ScoutView }) {
  const run = scout.last_run
  if (!run) return <Unknown />
  const name = run.status ? (RUN_LABEL[run.status] ?? run.status) : null
  return (
    <span className={run.status === 'failed' ? 'font-medium text-brick' : ''}>
      {name ?? <Unknown />}
      <span className="block text-xs font-normal text-ink-3">{run.at ? `${formatBeijing(run.at)} 北京时间` : '时间未知'}</span>
    </span>
  )
}

function Failure({ scout }: { scout: ScoutView }) {
  if (!scout.last_run) return <Unknown />
  return scout.last_run.failure ? <span className="text-brick">{scout.last_run.failure}</span> : <span className="text-ink-3">—</span>
}

const cell = 'py-2.5 pr-3 align-top'

/** 探测状态只读表：配置启用与实际最近运行分列；桌面为表格，手机为逐条列表 */
export function ScoutTable({ scouts }: { scouts: ScoutView[] }) {
  if (scouts.length === 0) return <EmptyCard title="没有探测配置" />
  return (
    <>
      <table className="hidden w-full text-[13px] md:table">
        <thead>
          <tr className="text-left text-ink-2">
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">探测</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">配置</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">最近运行</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">失败摘要</th>
            <th scope="col" className="border-b border-border py-2 font-medium">下次计划</th>
          </tr>
        </thead>
        <tbody>
          {scouts.map((scout) => (
            <tr key={scout.id} className="border-b border-[#e8ebe7] last:border-0">
              <td className={cell}>
                <span className="font-semibold">{scout.name}</span>
                <span className="block text-xs text-ink-3">{scout.id}</span>
              </td>
              <td className={cell}><Config scout={scout} /></td>
              <td className={cell}><Run scout={scout} /></td>
              <td className={`${cell} min-w-[12rem]`}><Failure scout={scout} /></td>
              <td className={`${cell} whitespace-nowrap`}>{scout.next_run_at ? `${formatBeijing(scout.next_run_at)} 北京时间` : <Unknown />}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="grid gap-2 md:hidden">
        {scouts.map((scout) => (
          <li key={scout.id} className="rounded-lg border border-border bg-white px-3.5 py-2.5">
            <p className="font-semibold">{scout.name}</p>
            <p className="text-xs text-ink-3">{scout.id}</p>
            <dl className="mt-1.5 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
              <dt className="text-ink-2">配置</dt><dd><Config scout={scout} /></dd>
              <dt className="text-ink-2">最近运行</dt><dd><Run scout={scout} /></dd>
              <dt className="text-ink-2">失败摘要</dt><dd><Failure scout={scout} /></dd>
              <dt className="text-ink-2">下次计划</dt><dd>{scout.next_run_at ? `${formatBeijing(scout.next_run_at)} 北京时间` : <Unknown />}</dd>
            </dl>
          </li>
        ))}
      </ul>
    </>
  )
}
