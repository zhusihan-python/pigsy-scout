import { useState } from 'react'
import type { ListItem } from '@/api'
import { safeThumbnailSrc, thumbnailOf } from '@/api/opportunity-center'

/**
 * 商机缩略图：只有安全可用的同站路径或内嵌位图才渲染（见 safeThumbnailSrc）；加载失败后收起，不留破图。
 * 列表行用 sm（32px）：不超过两行文字的高度，紧凑行仍是 45px；看板卡片用默认的 md（40px）。
 */
export function OpportunityThumbnail({ item, size = 'md', className }: { item: ListItem; size?: 'sm' | 'md'; className?: string }) {
  const src = safeThumbnailSrc(thumbnailOf(item))
  const [failed, setFailed] = useState<string | null>(null)
  if (!src || failed === src) return null
  const px = size === 'sm' ? 32 : 40
  return (
    <img
      src={src}
      alt=""
      width={px}
      height={px}
      loading="lazy"
      decoding="async"
      referrerPolicy="no-referrer"
      onError={() => setFailed(src)}
      // 尺寸必须由类名固定：Tailwind preflight 的 height:auto 会覆盖 width/height 属性，大图会把行撑开
      className={`${size === 'sm' ? 'size-8' : 'size-10'} shrink-0 rounded-md border border-border object-cover ${className ?? ''}`}
    />
  )
}
