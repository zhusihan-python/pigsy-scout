import { describe, expect, it } from 'vitest'
import { ApiError, STATUSES, type OpportunityQuery } from './contract'
import { listOpportunities, mockApi, overview } from './mock'
import { MOCK_ROWS } from './mock-data'

// 2026-12-07T16:30:00Z = 北京时间 12-08 00:30
const NOW = Date.parse('2026-12-07T16:30:00Z')
const all: OpportunityQuery = { page: 1, page_size: 100, sort: 'created_at', order: 'desc' }
const ids = (query: Partial<OpportunityQuery>) => listOpportunities({ ...all, ...query }, NOW).items.map((i) => i.id)
const count = (query: Partial<OpportunityQuery>) => listOpportunities({ ...all, ...query }, NOW).total

describe('mock · 筛选', () => {
  it('q 只匹配标题与摘要，大小写不敏感，不匹配编号', () => {
    expect(ids({ q: '钛合金' })).toEqual(['L-2602'])
    expect(count({ q: 'l-2602' })).toBe(0)
    expect(count({ q: '  ' })).toBe(MOCK_ROWS.length)
  })
  it('业务类型与状态筛选可叠加', () => {
    expect(count({ path_type: 'creator' })).toBe(MOCK_ROWS.filter((r) => r.path_type === 'creator').length)
    for (const status of STATUSES) {
      expect(count({ status })).toBe(MOCK_ROWS.filter((r) => r.status === status).length)
    }
    expect(ids({ path_type: 'creator', status: 'verified' }).every((id) => id === 'L-2604' || id === 'L-2626')).toBe(true)
  })
  it('active_only 排除已淘汰；today_only 按北京自然日', () => {
    expect(count({ active_only: true })).toBe(MOCK_ROWS.length - MOCK_ROWS.filter((r) => r.status === 'rejected').length)
    expect(count({ today_only: true })).toBe(3)
    // 北京 00:20 入池算当天；前一天 23:50 入池不算
    expect(ids({ today_only: true })).toContain('L-2603')
    expect(ids({ today_only: true })).not.toContain('L-2607')
  })
})

describe('mock · 排序与分页', () => {
  it('created_at 升序为最早在前，降序为最新在前', () => {
    const asc = listOpportunities({ ...all, order: 'asc' }, NOW).items
    const desc = listOpportunities(all, NOW).items
    expect(desc.map((i) => i.id)).toEqual([...asc].reverse().map((i) => i.id))
    // 最久远的是 16 天前的 L-2626，最新的是北京时间当天 02:05 的 L-2617
    expect(asc[0]?.id).toBe('L-2626')
    expect(asc.at(-1)?.id).toBe('L-2617')
  })
  it('title 排序按码点比较，与输入顺序无关', () => {
    const byTitle = listOpportunities({ ...all, sort: 'title', order: 'asc' }, NOW).items.map((i) => i.title)
    expect(byTitle).toEqual([...byTitle].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)))
    expect(listOpportunities({ ...all, sort: 'title' }, NOW).items.map((i) => i.title)).toEqual([...byTitle].reverse())
  })
  it('分页不重不漏，越界页为空且 total 不变', () => {
    const pages = [1, 2, 3].map((page) => listOpportunities({ ...all, page, page_size: 10 }, NOW))
    expect(pages[0]?.total).toBe(MOCK_ROWS.length)
    expect(pages.flatMap((p) => p.items).map((i) => i.id)).toEqual(listOpportunities(all, NOW).items.map((i) => i.id))
    expect(pages[2]?.items).toHaveLength(MOCK_ROWS.length - 20)
    expect(listOpportunities({ ...all, page: 9, page_size: 10 }, NOW).items).toEqual([])
  })
  it('page 与 page_size 越界返回 422', async () => {
    await expect(mockApi.getOpportunities({ ...all, page: 0 })).rejects.toMatchObject({ code: 'invalid_page', status: 422 })
    await expect(mockApi.getOpportunities({ ...all, page_size: 101 })).rejects.toBeInstanceOf(ApiError)
  })
})

describe('mock · 概览与列表一致', () => {
  it('指标与漏斗都能由同一批商机的列表查询复算', () => {
    const data = overview(NOW)
    expect(data.active_count).toBe(count({ active_only: true }))
    expect(data.pending_count).toBe(count({ status: 'pending' }))
    expect(data.new_today).toBe(count({ today_only: true }))
    expect(data.funnel).toEqual({
      // entered 是全部入池线索（含已淘汰），与 api/demo.py 一致；active_count 才排除淘汰
      entered: count({}),
      passed: count({ status: 'passed' }) + count({ status: 'verified' }),
      pending: count({ status: 'pending' }),
      rejected: count({ status: 'rejected' }),
      verified: count({ status: 'verified' }),
    })
    expect(data.active_scouts).toBeLessThanOrEqual(data.total_scouts)
  })
  it('任务不含已淘汰商机，id 对应商机，按时限升序', () => {
    const { tasks } = overview(NOW)
    const rejected = new Set(ids({ status: 'rejected' }))
    expect(tasks.length).toBe(count({ active_only: true }))
    expect(tasks.some((t) => rejected.has(t.id))).toBe(false)
    const dues = tasks.map((t) => t.due_date)
    expect(dues).toEqual([...dues].sort())
    expect(tasks[0]?.due_date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })
  it('响应带 meta.mode=demo 与 UTC ISO 的 as_of', async () => {
    const res = await mockApi.getOpportunities(all)
    expect(res.meta.mode).toBe('demo')
    expect(new Date(res.meta.as_of).toISOString()).toBe(res.meta.as_of)
  })
})
