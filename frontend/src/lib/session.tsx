import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { apiFetch, setCsrfToken } from './api'
import { encryptSecret } from './secure'
import type { MeOut, QuotaSummary } from '../types'

interface SessionState {
  me: MeOut | null
  loading: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => Promise<void>
  refreshQuota: () => Promise<void>
}

const SessionContext = createContext<SessionState | null>(null)

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<MeOut | null>(null)
  const [loading, setLoading] = useState(true)

  const apply = useCallback((payload: MeOut) => {
    setCsrfToken(payload.csrf_token)
    setMe(payload)
  }, [])

  const refreshQuota = useCallback(async () => {
    try {
      const payload = await apiFetch<MeOut>('/auth/me')
      apply(payload)
    } catch {
      // 会话失效时保持当前状态，由路由守卫处理跳转
    }
  }, [apply])

  useEffect(() => {
    let cancelled = false
    const bootstrap = async () => {
      try {
        const payload = await apiFetch<MeOut>('/auth/me')
        if (!cancelled) apply(payload)
      } catch {
        if (!cancelled) setMe(null)
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    void bootstrap()
    return () => {
      cancelled = true
    }
  }, [apply])

  const login = useCallback(
    async (username: string, password: string) => {
      const path = '/api/v1/auth/login'
      const passwordEncrypted = await encryptSecret(password, 'login', 'POST', path)
      const payload = await apiFetch<MeOut>('/auth/login', {
        method: 'POST',
        body: { username, password_encrypted: passwordEncrypted },
      })
      apply(payload)
    },
    [apply],
  )

  const logout = useCallback(async () => {
    try {
      await apiFetch('/auth/logout', { method: 'POST' })
    } finally {
      setMe(null)
      setCsrfToken('')
    }
  }, [])

  const value = useMemo<SessionState>(
    () => ({ me, loading, login, logout, refreshQuota }),
    [me, loading, login, logout, refreshQuota],
  )

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

export function useSession(): SessionState {
  const context = useContext(SessionContext)
  if (!context) {
    throw new Error('useSession 必须在 SessionProvider 内使用')
  }
  return context
}

export function useQuota(): QuotaSummary | null {
  const { me } = useSession()
  return me?.quota ?? null
}
