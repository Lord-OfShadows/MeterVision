import { getPage } from './client'
import type { AuditLog } from '../types/api'

export interface AuditFilters {
  user_id?: string
  action?: string
  entity_type?: string
  entity_id?: string
  from_date?: string
  to_date?: string
  page?: number
  page_size?: number
}

/** Admin only. Written by the backend for logins, submissions, approvals, rejections, LCR decisions, etc. */
export function listAuditLogs(filters: AuditFilters = {}) {
  return getPage<AuditLog>('/audit-logs/', { ...filters })
}
