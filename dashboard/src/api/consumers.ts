import { apiClient, getAll, MAX_PAGE_SIZE } from './client'
import type { Consumer } from '../types/api'
export function listConsumers(params: { include_archived?: boolean } = {}) {
  return getAll<Consumer>('/consumers/', params)
}
export async function searchConsumers(
  payload: Partial<
    Pick<Consumer, 'consumer_number' | 'account_number' | 'consumer_name' | 'subdivision' | 'meter_number'>
  >,
) {
  const r = await apiClient.post<Consumer[]>('/consumers/search', payload, { params: { page_size: MAX_PAGE_SIZE } })
  return r.data
}
