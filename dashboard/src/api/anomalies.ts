import { apiClient, getAll } from './client'
import type { Anomaly, AnomalyStatus } from '../types/api'
import { normalizeAnomaly } from '../utils/apiNormalizers'
export async function listAnomalies(params: { status?: AnomalyStatus; severity?: string; reading_id?: string } = {}) { return (await getAll<Anomaly>('/anomalies/', params)).map(normalizeAnomaly) }
export async function getAnomaly(id: string) { const r = await apiClient.get<Anomaly>(`/anomalies/${id}`); return r.data }
export async function updateAnomaly(id: string, payload: { reason?: string; severity?: string; status?: AnomalyStatus }) { const r = await apiClient.put<Anomaly>(`/anomalies/${id}`, payload); return r.data }
