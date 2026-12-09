import { apiClient, getPage, MAX_PAGE_SIZE } from './client'
import type { Assignment } from '../types/api'

/** Officers only see (and can submit readings for) consumers assigned to them. Admin only. */
export function listAssignments(
  params: { officer_id?: string; consumer_id?: string; active_only?: boolean; page?: number; page_size?: number } = {},
) {
  return getPage<Assignment>('/assignments/', { active_only: true, page_size: MAX_PAGE_SIZE, ...params })
}
export async function assignConsumers(officer_id: string, consumer_ids: string[]) {
  const r = await apiClient.post<Assignment[]>('/assignments/', { officer_id, consumer_ids })
  return r.data
}
export async function removeAssignment(id: string) {
  const r = await apiClient.delete<Assignment>(`/assignments/${id}`)
  return r.data
}
