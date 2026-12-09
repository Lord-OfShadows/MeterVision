import axios, { AxiosError } from 'axios'
import type { ErrorResponseBody } from '../types/common'

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
export const ACCESS_TOKEN_KEY = 'mv_access_token'
export const REFRESH_TOKEN_KEY = 'mv_refresh_token'

export const apiClient = axios.create({ baseURL: API_BASE_URL, timeout: 20000 })

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem(ACCESS_TOKEN_KEY)
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

let onUnauthorized: (() => void) | null = null
export function registerUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler
}

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ErrorResponseBody | { detail?: unknown }>) => {
    if (error.response?.status === 401) onUnauthorized?.()
    return Promise.reject(error)
  },
)

/**
 * List endpoints return a bare JSON array and put paging metadata in the
 * X-Total-Count / X-Page / X-Page-Size headers (backend app/core/pagination.py).
 * Without page params the backend returns only the first 20 rows.
 */
export interface Page<T> {
  rows: T[]
  total: number
  page: number
  pageSize: number
}

export const DEFAULT_PAGE_SIZE = 20
export const MAX_PAGE_SIZE = 100

export async function getPage<T>(url: string, params: Record<string, unknown> = {}): Promise<Page<T>> {
  const clean = Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== ''))
  const r = await apiClient.get<T[]>(url, { params: clean })
  const total = Number(r.headers['x-total-count'])
  return {
    rows: r.data,
    total: Number.isFinite(total) ? total : r.data.length,
    page: Number(r.headers['x-page']) || Number(clean.page) || 1,
    pageSize: Number(r.headers['x-page-size']) || Number(clean.page_size) || DEFAULT_PAGE_SIZE,
  }
}

/** For short lists shown on one screen: asks for the largest page the backend allows. */
export async function getAll<T>(url: string, params: Record<string, unknown> = {}): Promise<T[]> {
  return (await getPage<T>(url, { page_size: MAX_PAGE_SIZE, ...params })).rows
}

export function extractErrorMessage(error: unknown, fallback = 'Request failed.') {
  if (axios.isAxiosError(error)) {
    const detail = (error.response?.data as { detail?: unknown } | undefined)?.detail
    if (typeof detail === 'string') return detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      const msg = (detail as { message?: unknown }).message
      if (typeof msg === 'string') return msg
    }
    if (Array.isArray(detail) && detail.length && typeof detail[0]?.msg === 'string') return String(detail[0].msg)
    if (error.response?.status === 403) return 'You do not have permission to do this.'
    if (!error.response) {
      if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT')
        return `Backend request timed out. Check that the API is running at ${API_BASE_URL}.`
      if (error.message === 'Network Error')
        return `Cannot reach the backend at ${API_BASE_URL}. Check the backend, API URL, and CORS settings.`
    }
    if (error.message) return error.message
  }
  if (error instanceof Error && error.message) return error.message
  return fallback
}
