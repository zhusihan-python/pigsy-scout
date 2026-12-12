// I4 复验 · 可信业务资料的前端接缝：类型（schema.d.ts 生成）与页面共用的纯函数。
// 资料由部署方按有出处的清单装载（api/business_materials.py），按业务键关联到线索 / 商机；
// 没有关联的记录保持 material=null，界面按记录原字段展示。本文件不发请求、不做业务计算。
import type { components } from './schema.d.ts'

type W<T extends keyof components['schemas']> = components['schemas'][T]

export type BusinessMaterialView = W<'BusinessMaterialView'>
export type MaterialLink = W<'MaterialLink'>
export type MaterialFact = W<'MaterialFact'>
export type MaterialSource = W<'MaterialSource'>
export type MaterialQuestion = W<'MaterialQuestion'>

/** 带缺失状态的来源行：平台与发布者未知时给出占位文案（样稿口径「来源与结论均需支持缺失状态」） */
export function materialSourceLine(source: MaterialSource | null | undefined): { platform: string; publisher: string | null } {
  const platform = source?.platform?.trim()
  const publisher = source?.publisher?.trim()
  return { platform: platform || '平台未知', publisher: publisher || null }
}

/** 展示标题优先取业务标题（有出处），没有再回退到记录标题 */
export function displayTitle(item: { material?: BusinessMaterialView | null; title?: string | null }): string {
  return item.material?.title?.trim() || item.title || ''
}

/** 当前核查问题：列表、详情与核查表单读取同一个——资料里有就用资料，没有回退记录的 next_step */
export function displayQuestion(item: { material?: BusinessMaterialView | null; next_step?: string | null }): string {
  return item.material?.question?.text?.trim() || item.next_step?.trim() || ''
}

/** 列表行的资料取值：M3 列表项类型没有 material 字段，管理行有；运行时按字段存在与否判断 */
export function materialOf(item: unknown): BusinessMaterialView | null {
  const material = (item as { material?: BusinessMaterialView | null } | null)?.material
  return material ?? null
}
