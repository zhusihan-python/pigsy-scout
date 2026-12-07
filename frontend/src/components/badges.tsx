import { Badge } from '@/components/ui/badge'
import { PATH_LABEL, SOURCE_STATUS_LABEL, statusLabel, type DataMode, type Opportunity, type PathType, type Status } from '@/api'

const PATH_CLASS: Record<PathType, string> = {
  procurement: 'bg-slate-soft text-slate',
  creator: 'bg-amber-soft text-amber',
}
const STATUS_CLASS: Record<Status, string> = {
  pending: 'bg-amber-soft text-amber',
  passed: 'bg-slate-soft text-slate',
  rejected: 'bg-brick-soft text-brick',
  verified: 'bg-pine-soft text-pine',
}

export function PathBadge({ type }: { type: PathType }) {
  return (
    <Badge className={PATH_CLASS[type]} title={PATH_LABEL[type]}>
      路径 {type === 'procurement' ? 'A' : 'B'}
    </Badge>
  )
}

export function StatusBadge({ status, mode = 'demo' }: { status: Status; mode?: DataMode }) {
  return <Badge className={STATUS_CLASS[status]}>{statusLabel(status, mode)}</Badge>
}

export function SourceStatusBadge({ status }: { status: string }) {
  const known = status in SOURCE_STATUS_LABEL
  return (
    <Badge className={known ? 'bg-muted text-ink-2' : 'bg-brick-soft text-brick'}>
      {SOURCE_STATUS_LABEL[status] ?? `未知状态：${status}`}
    </Badge>
  )
}

export function SummaryBadges({ item }: { item: Opportunity }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      <PathBadge type={item.path_type} />
      <StatusBadge status={item.status} />
    </span>
  )
}
