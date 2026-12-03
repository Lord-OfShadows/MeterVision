import { apiClient, getPage } from './client'
import type { Reading, ReadingDetails, ReadingStatus } from '../types/api'
import { normalizeImage, normalizeReading } from '../utils/apiNormalizers'

export interface ReadingFilters {
  status?: ReadingStatus
  officer_id?: string
  consumer_id?: string
  subdivision?: string
  from_date?: string
  to_date?: string
  page?: number
  page_size?: number
}

/** Paged: returns { rows, total, page, pageSize } (total from X-Total-Count). */
export async function listReadings(filters: ReadingFilters = {}) {
  const page = await getPage<Reading>('/readings/', { ...filters })
  return { ...page, rows: page.rows.map(normalizeReading) }
}
export async function getReading(id: string) { const r = await apiClient.get<Reading>(`/readings/${id}`); return normalizeReading(r.data) }
export async function getReadingDetails(id: string) {
  const r = await apiClient.get<ReadingDetails>(`/readings/${id}/details`)
  const data = r.data
  return {
    ...data,
    reading: normalizeReading(data.reading),
    image: data.image ? normalizeImage(data.image) : null,
  }
}

/**
 * Approve (admin / LCR). corrected_reading is optional: when given, the backend
 * stores it as the reading value and keeps the officer's value in
 * original_reading_value. A value lower than the previous approved reading is
 * refused with 409 and a message explaining why.
 */
export async function approveReading(id: string, remarks?: string, corrected_reading?: number) {
  const r = await apiClient.post<Reading>(`/readings/${id}/approve`, { remarks: remarks || null, corrected_reading: corrected_reading ?? null })
  return r.data
}
export async function rejectReading(id: string, remarks?: string) {
  const r = await apiClient.post<Reading>(`/readings/${id}/reject`, { remarks: remarks || null })
  return r.data
}
export async function updateReading(id: string, payload: Partial<Pick<Reading, 'reading_value' | 'status'>> & { latitude?: number; longitude?: number }) {
  const r = await apiClient.put<Reading>(`/readings/${id}`, payload); return r.data
}
export async function calculateUnits(id: string) { const r = await apiClient.get(`/readings/${id}/units`); return r.data }
export async function detectAnomaly(id: string) { const r = await apiClient.get(`/readings/${id}/anomaly`); return r.data }
