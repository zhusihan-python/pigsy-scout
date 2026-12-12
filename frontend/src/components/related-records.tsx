import { Link, useSearchParams } from 'react-router'
import type { DemandLeadDetail } from '@/api'

const labels = { opportunity: '采购商机', demand: '需求线索', original: '原帖', repost: '转载' }

export function RelatedRecords({ records }: { records: DemandLeadDetail['related_records'] }) {
  const [params] = useSearchParams()
  if (!records?.length || params.get('mode') !== 'real') return null
  return (
    <nav aria-label="关联记录" className="my-2 rounded-md border border-[#e8ebe7] px-3 py-2 text-[13px]">
      <h3 className="font-semibold">关联记录</h3>
      <ul className="grid gap-1">
        {records.map((record) => {
          const target = new URLSearchParams(params)
          target.set('selected', record.id)
          return (
            <li key={record.id}>
              <Link className="break-words text-pine underline underline-offset-2" to={{ search: target.toString() }}>
                查看{labels[record.kind]} · {record.title}
              </Link>
              <p className="break-words text-xs text-ink-2">{record.reason}</p>
            </li>
          )
        })}
      </ul>
      {records.some((record) => record.kind === 'repost') && (
        <p className="text-xs text-ink-2">此处汇总原帖和转载的回执、供应证据及核查。各转载保留独立记录。</p>
      )}
    </nav>
  )
}
