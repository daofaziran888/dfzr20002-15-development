/** 跨模块会展引擎 API：执行历史、配额视图、进度推进等。 */
import { request, fetchJson } from './client'
import type { ExhibitionHistory, QuotaSummary, DAGStatus, HandoverResult } from '@/data/exhibition-types'
import type { FurnitureMoveIssueResult, MovePassageBoard, MoveTrace } from '@/data/exhibition-types'

const EXHIBITION_BASE = '/api/exhibition'

export async function fetchBoothHistory(boothNo: string): Promise<ExhibitionHistory> {
  const response = await request(`${EXHIBITION_BASE}/${boothNo}/history`)
  if (!response.ok) throw new Error('执行历史查询失败')
  return await response.json()
}

export async function advanceConstructionNode(nodeId: number): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/advance/${nodeId}`, { method: 'POST' })
  return await response.json()
}

export async function fetchQuotaSummary(): Promise<QuotaSummary> {
  const response = await request(`${EXHIBITION_BASE}/quota`)
  if (!response.ok) throw new Error('配额数据读取失败')
  return await response.json()
}

export async function signoffChecklist(checklistId: number): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/checklist/${checklistId}/signoff`, { method: 'POST' })
  return await response.json()
}

export async function confirmHandover(handoverId: number): Promise<HandoverResult> {
  const response = await request(`${EXHIBITION_BASE}/handover/${handoverId}/confirm`, { method: 'POST' })
  return await response.json()
}

export async function issueChangeOrder(changeId: number): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/change/${changeId}/issue`, { method: 'POST' })
  return await response.json()
}

export async function fetchSafetyStatus(boothNo: string): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/safety/${boothNo}`)
  return await response.json()
}

export async function fetchDAGStatus(): Promise<DAGStatus> {
  const response = await request(`${EXHIBITION_BASE}/dag/validate`)
  return await response.json()
}

export async function fetchScheduleConflicts(): Promise<{ conflicts: Record<string, unknown>[]; count: number }> {
  const response = await request(`${EXHIBITION_BASE}/conflicts`)
  return await response.json()
}

// ---------- 家具跨展位搬移 ----------

export async function issueFurnitureMove(values: Record<string, string>): Promise<FurnitureMoveIssueResult> {
  const response = await request(`${EXHIBITION_BASE}/moves/issue`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}))
    throw new Error((detail as { detail?: string }).detail ?? '出具搬移单失败')
  }
  return await response.json()
}

export async function fetchFurnitureMoves(moveStatus?: string): Promise<MovePassageBoard> {
  const query = moveStatus ? `?move_status=${encodeURIComponent(moveStatus)}` : ''
  return fetchJson<MovePassageBoard>(`${EXHIBITION_BASE}/moves${query}`)
}

export async function fetchMoveTrace(moveRef: string): Promise<MoveTrace> {
  return fetchJson<MoveTrace>(`${EXHIBITION_BASE}/moves/${moveRef}/trace`)
}

export async function handoffFurnitureMove(moveRef: string, custodian: string): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/moves/${moveRef}/handoff`, {
    method: 'POST',
    body: JSON.stringify({ custodian }),
  })
  return await response.json()
}

export async function completeFurnitureMove(moveRef: string, receiver?: string): Promise<{ ok: boolean; reason: string }> {
  const response = await request(`${EXHIBITION_BASE}/moves/${moveRef}/complete`, {
    method: 'POST',
    body: JSON.stringify({ receiver }),
  })
  return await response.json()
}

export async function fetchPassageOrder(passage: string): Promise<Record<string, unknown>> {
  return fetchJson(`${EXHIBITION_BASE}/passages/${encodeURIComponent(passage)}/order`)
}