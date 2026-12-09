import { getAll } from './client'
import type { User, UserRole } from '../types/api'
/** Admin only. */
export function listUsers(params: { role?: UserRole; include_inactive?: boolean } = {}) {
  return getAll<User>('/users/', params)
}
