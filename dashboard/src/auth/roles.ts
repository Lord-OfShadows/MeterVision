import type { UserRole } from '../types/api'

/**
 * Which dashboard pages each role may open. Mirrors the backend authorization
 * matrix (backend/docs/SECURITY.md) for navigation only; the server is
 * authoritative and still returns 403 if a call is not allowed.
 *
 * Field officers use the mobile app; they cannot sign in to the dashboard.
 */
export const DASHBOARD_ROLES: UserRole[] = ['admin', 'lcr']

const ADMIN_ONLY = ['/officers', '/audit']

export function canOpen(path: string, role: UserRole | undefined | null) {
  if (!role || !DASHBOARD_ROLES.includes(role)) return false
  if (ADMIN_ONLY.some((p) => path === p || path.startsWith(p + '/'))) return role === 'admin'
  return true
}

export const isAdmin = (role: UserRole | undefined | null) => role === 'admin'
/** Approve / reject readings and decide LCR cases. */
export const canReview = (role: UserRole | undefined | null) => role === 'admin' || role === 'lcr'
