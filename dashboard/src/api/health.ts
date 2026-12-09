import { apiClient } from './client'

export interface BackendHealth {
  status: 'ok' | 'degraded' | string
  version?: string
  environment?: string
  models?: { easyocr?: string; digit_model?: string; meter_reader?: string }
}
export async function getBackendHealth() {
  const response = await apiClient.get<BackendHealth>('/health', { timeout: 5000 })
  return response.data
}
