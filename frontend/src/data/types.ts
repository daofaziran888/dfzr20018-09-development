/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  /** 登记弹窗需要填写的字段；封存流转模块存在系统自动生成或只读字段时单独声明。 */
  createFields?: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type CrossModuleResult = {
  source: { module: string; id: number; entry: EntryRow | null }
  target_module: string
  link_field: string
  items: EntryRow[]
  count: number
}

/** 装车请求待离库时的等待项：本车在等哪份复测、封存原因与解封凭证。 */
export type WaitingRetest = {
  复测编号: string
  状态: string
  是否错架样本: string
  错架箱号: string
  复测箱号: string
}

export type WaitingVoucher = { 凭证编号: string; 状态: string }

export type WaitingSeal = {
  封存编号: string
  封存状态: string
  封存原因: string
  受影响箱: string[]
  等待复测: WaitingRetest[]
  解封凭证: WaitingVoucher[]
}

export type WaitingDetail = {
  装车请求: string
  车队车辆: string
  是否离库: boolean
  请求箱号: string[]
  实交箱号: string[]
  未实交且受影响箱: string[]
  等待项: WaitingSeal[]
}
