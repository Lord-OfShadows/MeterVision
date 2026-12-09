import { apiClient, getAll } from './client'
import type { SyncQueueItem } from '../types/api'
import { normalizeSyncItem } from '../utils/apiNormalizers'
/** Admin and LCR can view. */
export async function getPendingSync() {
  return (await getAll<SyncQueueItem>('/sync/pending')).map(normalizeSyncItem)
}
/** Admin only. */
export async function retryFailedSync() {
  const r = await apiClient.post<SyncQueueItem[]>('/sync/retry-failed')
  return r.data
}
export async function markSynced(id: string) {
  const r = await apiClient.post<SyncQueueItem>(`/sync/mark-synced/${id}`)
  return r.data
}
export async function markFailed(id: string) {
  const r = await apiClient.post<SyncQueueItem>(`/sync/mark-failed/${id}`)
  return r.data
}
