import type { Anomaly, Image, LCRCase, Reading, SyncQueueItem } from '../types/api'

type Row = Record<string, unknown>
const asRow = (value: unknown): Row => (value && typeof value === 'object' ? (value as Row) : {})

export function normalizeReading(value: unknown): Reading {
  const row = asRow(value)
  return { ...row, status: (row.status ?? row.reading_status ?? 'pending') as Reading['status'] } as Reading
}
export function normalizeImage(value: unknown): Image {
  const row = asRow(value)
  return {
    ...row,
    quality: (row.quality ?? row.image_quality ?? null) as Image['quality'],
    classification: (row.classification ?? row.ai_classification ?? null) as Image['classification'],
  } as Image
}
export function normalizeSyncItem(value: unknown): SyncQueueItem {
  const row = asRow(value)
  return { ...row, status: (row.status ?? row.sync_status ?? 'pending') as SyncQueueItem['status'] } as SyncQueueItem
}
export function normalizeLCRCase(value: unknown): LCRCase {
  const row = asRow(value)
  const timestamp = (row.updated_at ?? row.reviewed_at ?? row.created_at ?? new Date().toISOString()) as string
  return { ...row, updated_at: timestamp } as LCRCase
}
export function normalizeAnomaly(value: unknown): Anomaly {
  const row = asRow(value)
  return {
    ...row,
    reason: (row.reason ?? null) as string | null,
    status: (row.status ?? 'pending') as Anomaly['status'],
  } as Anomaly
}
