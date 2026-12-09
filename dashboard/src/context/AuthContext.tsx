import { createContext, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import * as authApi from '../api/auth'
import { ACCESS_TOKEN_KEY, REFRESH_TOKEN_KEY, registerUnauthorizedHandler } from '../api/client'
import type { LoginRequest, UserProfile, UserRole } from '../types/api'
import { DASHBOARD_ROLES } from '../auth/roles'
interface SessionUser {
  id: string
  name: string
  email: string
  role: UserRole
}
interface Ctx {
  user: SessionUser | null
  profile: UserProfile | null
  isAuthenticated: boolean
  isLoading: boolean
  login: (p: LoginRequest) => Promise<void>
  logout: () => Promise<void>
  refreshProfile: () => Promise<void>
}
export const AuthContext = createContext<Ctx | undefined>(undefined)
const KEY = 'mv_session_user'
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<SessionUser | null>(() => {
    try {
      const x = localStorage.getItem(KEY)
      const u = x ? (JSON.parse(x) as SessionUser) : null
      return u && DASHBOARD_ROLES.includes(u.role) ? u : null
    } catch {
      return null
    }
  })
  const [profile, setProfile] = useState<UserProfile | null>(null)
  const [isLoading, setLoading] = useState(true)
  const clear = useCallback(() => {
    localStorage.removeItem(ACCESS_TOKEN_KEY)
    localStorage.removeItem(REFRESH_TOKEN_KEY)
    localStorage.removeItem(KEY)
    setUser(null)
    setProfile(null)
  }, [])
  useEffect(() => registerUnauthorizedHandler(clear), [clear])
  const refreshProfile = useCallback(async () => {
    try {
      setProfile(await authApi.getProfile())
    } catch {}
  }, [])
  // Restore the profile once, for the session that was stored when the app loaded.
  // Later logins load the profile themselves, so this must not re-run when `user` changes.
  const restoredUser = useRef(user)
  useEffect(() => {
    if (localStorage.getItem(ACCESS_TOKEN_KEY) && restoredUser.current)
      refreshProfile().finally(() => setLoading(false))
    else setLoading(false)
  }, [refreshProfile])
  const login = useCallback(
    async (p: LoginRequest) => {
      const d = await authApi.login(p)
      if (!DASHBOARD_ROLES.includes(d.role)) {
        /* field officers use the mobile app */ throw new Error(
          'Field officers sign in through the MeterVision mobile app. The dashboard is for admins and LCR reviewers.',
        )
      }
      localStorage.setItem(ACCESS_TOKEN_KEY, d.access_token)
      localStorage.setItem(REFRESH_TOKEN_KEY, d.refresh_token)
      const u = { id: d.user_id, name: d.name, email: d.email, role: d.role }
      localStorage.setItem(KEY, JSON.stringify(u))
      setUser(u)
      await refreshProfile()
    },
    [refreshProfile],
  )
  const logout = useCallback(async () => {
    try {
      await authApi.logout()
    } catch {
    } finally {
      clear()
    }
  }, [clear])
  const value = useMemo(
    () => ({ user, profile, isAuthenticated: !!user, isLoading, login, logout, refreshProfile }),
    [user, profile, isLoading, login, logout, refreshProfile],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
