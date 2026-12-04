import { fetchJson, postJson } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult, CrossModuleResult, WaitingDetail } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const result: PageResult = await fetchJson(`/api/${key}?${query}`)
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  return await postJson(`/api/${key}`, { values })
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  return await postJson(`/api/${key}/${id}/actions`, { action })
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await fetch(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  return await fetchJson('/api/overview')
}

/** 跨模块关联查询：查询 target 模块中引用 source 模块中 sourceId 的记录 */
export async function crossModuleQuery(
  sourceModule: string,
  sourceId: number,
  targetModule: string,
  linkField?: string,
): Promise<CrossModuleResult> {
  const params = new URLSearchParams()
  if (linkField) params.set('link_field', linkField)
  const query = params.toString()
  return await fetchJson(`/api/cross/${sourceModule}/${sourceId}/${targetModule}${query ? '?' + query : ''}`)
}

/** 查看模块的跨模块引用关系 */
export async function moduleReferences(module: string): Promise<{
  module: string
  entity: string
  references_out: Record<string, string>
  referenced_by: { module: string; via_field: string }[]
}> {
  return await fetchJson(`/api/refs/${module}`)
}

/** 全程链路追踪：从任意模块的记录出发，获取完整上下游链路 */
export async function traceEntryChain(
  module: string,
  entryId: number,
): Promise<{
  entry: { module: string; id: number; data: Record<string, unknown> }
  upstream: { module: string; field: string; value: string; data: Record<string, unknown> }[]
  downstream: { module: string; field: string; value: string; data: Record<string, unknown> }[]
  upstream_count: number
  downstream_count: number
}> {
  return await fetchJson(`/api/trace/${module}/${entryId}`)
}

/** 全链路完整性校验：检查所有三条业务链路的跨模块引用是否都有效 */
export async function checkChains(): Promise<{
  chains: Record<string, { entries: number; errors: string[]; status: string }>
  _summary: { total_chains: number; total_errors: number; all_valid: boolean }
}> {
  const result = await fetchJson<Record<string, unknown>>('/api/chains/check')
  const { _summary, ...chains } = result
  return {
    chains: chains as Record<string, { entries: number; errors: string[]; status: string }>,
    _summary: _summary as { total_chains: number; total_errors: number; all_valid: boolean },
  }
}

/** 登记车队库边实际交接的箱（未离库时封存箱会被拦截） */
export async function registerHandover(
  requestId: number,
  handedBoxes: string[],
  handoverTime: string,
): Promise<ActionResult> {
  return await postJson(`/api/loading_request/${requestId}/handover`, {
    handed_boxes: handedBoxes,
    handover_time: handoverTime,
  })
}

/** 车辆尚未离库时，查询本车在等哪份复测、封存原因与解封凭证状态 */
export async function fetchWaitingDetail(requestId: number): Promise<WaitingDetail> {
  return await fetchJson(`/api/loading_request/${requestId}/waiting`)
}