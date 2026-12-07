import { EmptyCard } from '@/components/data-state'
import { METRIC_LABEL, type MetricView } from '@/api'
import { formatBeijing } from '@/lib/utils'

/** 比率一律由界面用分子 ÷ 分母 重算；分母为 0 没有比率，显示暂无数据 */
function ratio(numerator: number, denominator: number): string | null {
  if (denominator === 0) return null
  return `${((numerator / denominator) * 100).toFixed(1)}%`
}

const cell = 'py-2.5 pr-3 align-top'

/** 核心指标明细：每行标明批次、统计范围、配置版本与冻结截止时间 */
export function MetricsTable({ metrics }: { metrics: MetricView[] }) {
  if (metrics.length === 0) return <EmptyCard title="暂无指标记录" />
  return (
    <div className="overflow-x-auto rounded-lg border border-border bg-white">
      <table className="w-full min-w-[44rem] text-[13px]">
        <thead>
          <tr className="text-left whitespace-nowrap text-ink-2">
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">批次</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">统计范围</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">配置版本</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">冻结截止</th>
            <th scope="col" className="border-b border-border py-2 pr-3 font-medium">指标</th>
            <th scope="col" className="border-b border-border py-2 pr-3 text-right font-medium">分子</th>
            <th scope="col" className="border-b border-border py-2 pr-3 text-right font-medium">分母</th>
            <th scope="col" className="border-b border-border py-2 pr-3 text-right font-medium">比率</th>
            <th scope="col" className="border-b border-border py-2 text-right font-medium">未成熟</th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => {
            const value = ratio(m.numerator, m.denominator)
            return (
              <tr key={`${m.batch}|${m.group}|${m.config_version}|${m.cutoff}|${m.metric}`} className="border-b border-[#e8ebe7] last:border-0">
                <td className={cell}>{m.batch}</td>
                <td className={cell}>{m.group}</td>
                <td className={`${cell} font-mono text-xs whitespace-nowrap`}>{m.config_version ?? '—'}</td>
                <td className={`${cell} whitespace-nowrap`}>{formatBeijing(m.cutoff)} 北京时间</td>
                <td className={cell}>{METRIC_LABEL[m.metric]}</td>
                <td className={`${cell} text-right tabular-nums`}>{m.numerator}</td>
                <td className={`${cell} text-right tabular-nums`}>{m.denominator}</td>
                <td className={`${cell} text-right tabular-nums`}>
                  {value === null ? <span className="text-ink-3">暂无数据</span> : `${m.numerator}/${m.denominator} = ${value}`}
                  {/* 复算结果与服务给出的比率不一致时标出，不替服务圆场 */}
                  {(value === null) !== (m.state === 'no_data') || (value !== null && m.rate !== null && Math.abs(m.rate - m.numerator / m.denominator) > 1e-9) ? (
                    <span className="ml-1 rounded bg-brick-soft px-1 text-brick">与服务比率不一致</span>
                  ) : null}
                </td>
                <td className="py-2.5 text-right tabular-nums">{m.immature}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
