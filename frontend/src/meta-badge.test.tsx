import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { ModeBadge } from './components/app-shell'
import { MetaProvider, useReportMeta } from './meta-context'

// 页头的「读取中 / 读取失败 / 本页未读取」只在同源 HTTP 传输下出现；示例构建的徽标不走这段分支。
// 这里把传输方式固定为 live，但不发出任何请求（页面没有上报 meta 时徽标只显示状态）。
vi.mock('@/api', async (load) => ({ ...(await load<typeof import('@/api')>()), TRANSPORT: 'live' }))

function Probe({ failed = false, idle = false }: { failed?: boolean; idle?: boolean }) {
  useReportMeta(undefined, failed, null, idle)
  return null
}

const open = (props: { failed?: boolean; idle?: boolean }) =>
  render(
    <MemoryRouter>
      <MetaProvider>
        <Probe {...props} />
        <ModeBadge />
      </MetaProvider>
    </MemoryRouter>,
  )

describe('页头数据来源徽标的读取状态', () => {
  it('没有读取结果时写读取中', async () => {
    open({})
    expect(await screen.findByText('演示数据 · 模拟 · API 读取中')).toBeInTheDocument()
  })

  it('读取失败后不再写读取中', async () => {
    open({ failed: true })
    expect(await screen.findByText('演示数据 · 模拟 · API 读取失败')).toBeInTheDocument()
  })

  it('页面不读取数据时写本页未读取，不冒充读取中', async () => {
    open({ idle: true })
    expect(await screen.findByText('演示数据 · 模拟 · API 本页未读取')).toBeInTheDocument()
  })
})
