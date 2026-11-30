import { apiClient, getAll, MAX_PAGE_SIZE } from './client'
import type { Consumer, MeterType } from '../types/api'
export function listConsumers(params: { include_archived?: boolean } = {}) { return getAll<Consumer>('/consumers/', params) }
export async function searchConsumers(payload: Partial<Pick<Consumer, 'consumer_number' | 'account_number' | 'consumer_name' | 'subdivision' | 'meter_number'>>) {
  const r = await apiClient.post<Consumer[]>('/consumers/search', payload, { params: { page_size: MAX_PAGE_SIZE } }); return r.data
}
export async function getConsumer(id: string) { const r = await apiClient.get<Consumer>(`/consumers/${id}`); return r.data }
export async function createConsumer(payload: { consumer_number: string; account_number: string; consumer_name: string; address: string; meter_number: string; meter_type: MeterType; phone_number?: string; subdivision?: string; feeder?: string; cycle?: string; previous_reading?: number }) {
  const r = await apiClient.post<Consumer>('/consumers/', payload); return r.data
}
/** Only these fields can be changed; meter number / type / account are fixed after creation. */
export async function updateConsumer(id: string, payload: Partial<Pick<Consumer, 'consumer_name' | 'address' | 'phone_number' | 'subdivision' | 'feeder' | 'cycle'>>) {
  const r = await apiClient.put<Consumer>(`/consumers/${id}`, payload); return r.data
}
/** Archives the consumer (soft delete); reading history is kept. */
export async function deleteConsumer(id: string) { await apiClient.delete(`/consumers/${id}`) }
