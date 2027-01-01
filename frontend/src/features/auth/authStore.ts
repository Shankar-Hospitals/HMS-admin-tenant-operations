import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface AuthUser {
  id: string
  email: string
  fullName: string
  role: string
  /** HMS-R069: further roles next to the main one. Read them through src/lib/roles.ts. */
  extraRoles?: string[]
  tenantSchema: string
  hospitalName: string
  mustChangePassword: boolean
  logoUrl?: string
  primaryColor?: string
  secondaryColor?: string
}

interface AuthState {
  /** Short-lived. The token that renews it is in a cookie that no script can read (HMS-R055). */
  accessToken: string | null
  user: AuthUser | null
  sessionExpired: boolean
  /**
   * Feature keys enabled for this tenant, as embedded in the JWT.
  * null  = old token without authoritative entitlements — deny feature access.
   * []    = new token, tenant has no features enabled.
   * [...] = new token, specific enabled features.
   */
  features: string[] | null
  setToken: (access: string) => void
  setUser: (user: AuthUser) => void
  logout: () => void
  markSessionExpired: () => void
  isAuthenticated: () => boolean
  /**
   * Returns true if the tenant has the given feature enabled.
  * Returns false when features is null until a fresh authoritative token is loaded.
   */
  hasFeature: (key: string) => boolean
}

function parseJwt(token: string): Record<string, unknown> {
  try {
    const base64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')
    return JSON.parse(atob(base64))
  } catch {
    return {}
  }
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      accessToken: null,
      user: null,
      sessionExpired: false,
      features: null,

      setToken: (access: string) => {
        const payload = parseJwt(access)
        // features may be absent in old tokens — keep null so hasFeature denies access
        const features = Array.isArray(payload.features)
          ? (payload.features as string[])
          : null
        set({
          accessToken: access,
          sessionExpired: false,
          features,
          user: {
            id: payload.sub as string,
            email: '',
            fullName: (payload.full_name as string) ?? '',
            role: (payload.role as string) ?? '',
            extraRoles: Array.isArray(payload.extra_roles) ? (payload.extra_roles as string[]) : [],
            tenantSchema: (payload.tenant_schema as string) ?? '',
            hospitalName: (payload.hospital_name as string) ?? '',
            mustChangePassword: Boolean(payload.must_change_password),
            logoUrl: (payload.logo_url as string) || undefined,
            primaryColor: (payload.primary_color as string) || undefined,
            secondaryColor: (payload.secondary_color as string) || undefined,
          },
        })
      },

      setUser: (user: AuthUser) => set({ user }),

      logout: () => set({ accessToken: null, user: null, sessionExpired: false, features: null }),

      markSessionExpired: () => set({ accessToken: null, user: null, sessionExpired: true, features: null }),

      isAuthenticated: () => {
        const token = get().accessToken
        if (!token) return false
        const payload = parseJwt(token)
        const exp = payload.exp as number | undefined
        if (!exp) return false
        return Date.now() / 1000 < exp
      },

      hasFeature: (key: string) => {
        const features = get().features
        // Missing feature claims are not authoritative; require a fresh login token.
        if (features === null) return false
        return features.includes(key)
      },
    }),
    {
      name: 'hospital-auth',
      version: 1,
      // Before HMS-R055 the refresh token was stored here too: drop it. The person signs in again when the access token ends.
      migrate: (stored) => { const { refreshToken: _dropped, ...rest } = (stored ?? {}) as Record<string, unknown>; return rest as unknown as AuthState },
      partialize: (state) => ({
        accessToken: state.accessToken,
        user: state.user,
        features: state.features,
        // sessionExpired is intentionally not persisted — always starts false on page load
      }),
    },
  ),
)
