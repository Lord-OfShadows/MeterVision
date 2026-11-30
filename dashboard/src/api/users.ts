import { apiClient, getAll } from './client'
import type { User, UserRole } from '../types/api'
/** Admin only. */
export function listUsers(params: { role?: UserRole; include_inactive?: boolean } = {}) { return getAll<User>('/users/', params) }
/** Admin and LCR. */
export async function listOfficers() { const r = await apiClient.get<User[]>('/users/officers'); return r.data }
export async function createUser(payload: { name: string; email: string; password: string; role: UserRole; phone_number?: string }) { const r = await apiClient.post<User>('/users/', payload); return r.data }
export async function updateUser(id: string, payload: { name?: string; role?: UserRole; phone_number?: string }) { const r = await apiClient.put<User>(`/users/${id}`, payload); return r.data }
/** Deactivates the user (history is kept) and revokes their sessions. */
export async function deleteUser(id: string) { await apiClient.delete(`/users/${id}`) }
