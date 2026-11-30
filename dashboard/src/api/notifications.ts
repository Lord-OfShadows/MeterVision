import { apiClient, getAll } from './client'
import type { Notification } from '../types/api'
export function listNotifications(params: { unread_only?: boolean } = {}) { return getAll<Notification>('/notifications/', params) }
export async function unreadCount() { const r = await apiClient.get<{ unread: number } | { count: number }>('/notifications/unread-count'); return r.data }
export async function markRead(id: string, is_read = true) { const r = await apiClient.put<Notification>(`/notifications/${id}`, { is_read }); return r.data }
export async function markAllRead() { await apiClient.put('/notifications/read-all') }
