/** 会展引擎专用类型 */

export interface EventRecord {
  id: number
  timestamp: number
  module: string
  entry_id: number
  action: string
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  extra: Record<string, unknown>
}

export interface SafetyStatus {
  ok: boolean
  reason: string
  total_inspections: number
  failed_inspections: Record<string, unknown>[]
}

export interface ElectricalQuota {
  booth_no: string
  design_load: number
  total_circuit_power: number
  over_draw: number
  circuits: Record<string, unknown>[]
}

export interface ExhibitionHistory {
  booth_no: string
  booth: Record<string, unknown> | null
  design: Record<string, unknown> | null
  events: EventRecord[]
  event_count: number
  current_safety: SafetyStatus
  current_electrical: { ok: boolean; reason: string; quota: ElectricalQuota }
  schedule_conflicts: Record<string, unknown>[]
}

export interface QuotaItem {
  venue: string
  venue_id: number
  ok: boolean
  reason: string
  quota: Record<string, unknown>
}

export interface PowerQuotaItem {
  ok: boolean
  reason: string
  quota: ElectricalQuota
}

export interface ScheduleConflict {
  transport_id: number
  exhibit: string
  arrival: string
  schedule_id: number
  event: string
  setup_start: string
  conflict: string
}

export interface QuotaSummary {
  area_quotas: QuotaItem[]
  power_quotas: PowerQuotaItem[]
  schedule_conflicts: ScheduleConflict[]
  schedule_conflict_count: number
  dag_cycle: string[] | null
  dag_ok: boolean
  overall_ok: boolean
}

export interface DAGStatus {
  cycle: string[] | null
  has_cycle: boolean
  topological_order: string[]
  node_count: number
}

export interface HandoverResult {
  ok: boolean
  reason: string
  handover?: Record<string, unknown>
  validation?: Record<string, unknown>
}

export interface MoveRecord {
  id: number
  status: string
  '搬移单号': string
  '家具单件': string
  '源展位': string
  '目标展位': string
  '当前保管人': string
  '接收人': string
  '通行预约': string
  '源占位': string
  '目标占位': string
  '请求编号': string
  [key: string]: unknown
}

export interface PassageQueueItem {
  reservation_no: string
  move_no: string
  move_status: string
  passage: string
  window_start: string
  window_end: string
  cart_count: number
  custodian: string
  receiver: string
  target_booth: string
}

export interface MovePassageBoard {
  move_status: string
  total: number
  moves: MoveRecord[]
  passages: {
    passage: string
    can_use_first: PassageQueueItem | null
    conflict_count: number
    reservations: PassageQueueItem[]
  }[]
}

export interface MoveTrace {
  ok: boolean
  move: MoveRecord
  item: Record<string, unknown> | null
  reservation: Record<string, unknown> | null
  source_occupancy: Record<string, unknown> | null
  target_occupancy: Record<string, unknown> | null
  receiver: string
  custodian: string
  source_released: boolean
  source_is_free: boolean
  occupancy_count: number
}

export interface FurnitureMoveIssueResult {
  ok: boolean
  reason: string
  move: MoveRecord
  created: boolean
  idempotent: boolean
  target_occupancy_created?: boolean
  occupancies?: Record<string, unknown>[]
}