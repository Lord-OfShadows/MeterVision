import { apiClient, getAll } from './client'
import type { Notification } from '../types/api'

/** Window event fired after notifications are marked read, so the top-bar badge can refresh. */
export const NOTIFICATIONS_CHANGED = 'mv:notifications-changed'
const announceChange = () => window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED))

export function listNotifications(params: { unread_only?: boolean } = {}) {
  return getAll<Notification>('/notifications/', params)
}
export async function unreadCount() {
  const r = await apiClient.get<{ unread: number }>('/notifications/unread-count')
  return r.data.unread
}
export async function markRead(id: string, is_read = true) {
  const r = await apiClient.put<Notification>(`/notifications/${id}`, { is_read })
  announceChange()
  return r.data
}
export async function markAllRead() {
  await apiClient.put('/notifications/read-all')
  announceChange()
}
