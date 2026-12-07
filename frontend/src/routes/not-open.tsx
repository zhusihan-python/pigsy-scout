import { Link, useLocation } from 'react-router'
import { ExternalLink } from 'lucide-react'
import { WIP_PAGES } from '@/components/app-shell'
import { Button } from '@/components/ui/button'
import { useLegacyUrl } from '@/hooks'
import { useDataMode, withMode } from '@/data-mode'

/** 尚未迁移的模块：说明现状并给出旧工作台入口，不放占位按钮 */
export function NotOpenPage() {
  const { pathname } = useLocation()
  // 路由器已去掉 /app 前缀，这里的 pathname 形如 /scouts
  const page = WIP_PAGES[pathname]
  const { url, error } = useLegacyUrl()
  const mode = useDataMode()
  return (
    <>
      <h1 className="text-[22px] font-semibold tracking-tight">
        {page?.title ?? '未开放'} <span className="ml-1 align-middle text-xs font-normal text-ink-2">未开放</span>
      </h1>
      <div className="mt-3 max-w-xl rounded-lg border border-border bg-white p-4">
        <p className="text-sm">{page?.note ?? '该模块尚未迁移到正式页面。'}</p>
        <p className="mt-2 text-[13px] text-ink-2">正式页面为只读，不在这里修改配置或登记记录。</p>
        <div className="mt-4 flex flex-wrap gap-2">
          {url ? (
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-pine bg-pine px-2.5 text-sm font-medium text-white hover:bg-pine-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
            >
              前往旧工作台 <ExternalLink className="size-4" aria-hidden />
              <span className="sr-only">（在新标签页打开）</span>
            </a>
          ) : (
            <span className="self-center text-[13px] text-ink-2">{error ? '旧工作台地址暂时无法获取' : '正在获取旧工作台地址…'}</span>
          )}
          <Button variant="outline" nativeButton={false} render={<Link to={{ pathname: '/', search: withMode(mode) || undefined }} />}>回到工作概览</Button>
          <Button variant="outline" nativeButton={false} render={<Link to={{ pathname: '/opportunities', search: withMode(mode) || undefined }} />}>查看商机中心</Button>
        </div>
      </div>
    </>
  )
}
