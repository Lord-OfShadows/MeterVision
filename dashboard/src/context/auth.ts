import { createContext } from 'react'
import type { LoginRequest, UserProfile, UserRole } from '../types/api'

export interface SessionUser {
  id: string
  name: string
  email: string
  role: UserRole
}
export interface Ctx {
  user: SessionUser | null
  profile: UserProfile | null
  isAuthenticated: boolean
  isLoading: boolean
  login: (p: LoginRequest) => Promise<void>
  logout: () => Promise<void>
  refreshProfile: () => Promise<void>
}
export const AuthContext = createContext<Ctx | undefined>(undefined)
