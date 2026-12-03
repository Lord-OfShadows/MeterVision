import { apiClient, getAll } from './client'
import type { LCRCase, LCRStatus } from '../types/api'
import { normalizeLCRCase } from '../utils/apiNormalizers'

export interface LCRDecisionPayload { remarks?: string; corrected_reading?: number }

/** Admin sees all cases; an LCR user sees cases assigned to them plus unassigned ones. */
export async function listLCR(params: { status?: LCRStatus; mine_only?: boolean } = {}) { return (await getAll<LCRCase>('/lcr/', params)).map(normalizeLCRCase) }
export async function createLCR(payload: { reading_id: string; lcr_user_id?: string; anomaly_id?: string }) {
  const r = await apiClient.post<LCRCase>('/lcr/', payload); return r.data
}
export async function approveLCR(id: string, p: LCRDecisionPayload = {}) {
  const r = await apiClient.put<LCRCase>(`/lcr/${id}/approve`, { remarks: p.remarks || null, corrected_reading: p.corrected_reading ?? null }); return r.data
}
export async function rejectLCR(id: string, p: LCRDecisionPayload = {}) {
  const r = await apiClient.put<LCRCase>(`/lcr/${id}/reject`, { remarks: p.remarks || null }); return r.data
}
/** Keeps the case open and sends the reading back to 'review' (officer must revisit the meter). */
export async function revisitLCR(id: string, p: LCRDecisionPayload = {}) {
  const r = await apiClient.put<LCRCase>(`/lcr/${id}/revisit`, { remarks: p.remarks || null }); return r.data
}
