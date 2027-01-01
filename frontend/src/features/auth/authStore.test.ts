import { describe, expect, it, beforeEach } from 'vitest'
import { useAuthStore } from './authStore'

function token(payload: Record<string, unknown>): string {
  // base64url without Node's Buffer (the app's TypeScript config has no Node types)
  const encode = (value: Record<string, unknown>) =>
    btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  return `${encode({ alg: 'none', typ: 'JWT' })}.${encode(payload)}.signature`
}

describe('auth store security state', () => {
  beforeEach(() => {
    useAuthStore.getState().logout()
  })

  it('stores token claims and authoritative feature claims', () => {
    useAuthStore.getState().setToken(token({
      sub: 'user-a', exp: Math.floor(Date.now() / 1000) + 300,
      role: 'doctor', tenant_schema: 'hospital-a', features: ['billing'],
    }))

    const state = useAuthStore.getState()
    expect(state.user?.id).toBe('user-a')
    expect(state.user?.tenantSchema).toBe('hospital-a')
    expect(state.hasFeature('billing')).toBe(true)
    expect(state.hasFeature('pharmacy')).toBe(false)
  })

  it('rejects tokens without an expiry and clears expired sessions', () => {
    useAuthStore.getState().setToken(token({ sub: 'user-a', role: 'doctor' }))
    expect(useAuthStore.getState().isAuthenticated()).toBe(false)

    useAuthStore.getState().setToken(token({
      sub: 'user-b', exp: Math.floor(Date.now() / 1000) - 1, role: 'doctor',
    }))
    expect(useAuthStore.getState().isAuthenticated()).toBe(false)
  })

  const access = token({ sub: 'asha', role: 'nurse', exp: 4102444800 })

  it('keeps no refresh token where a script can read it (HMS-R055)', async () => {
    useAuthStore.getState().setToken(access)
    const stored = JSON.parse(localStorage.getItem('hospital-auth')!)
    expect(stored.state.accessToken).toBe(access)
    expect(JSON.stringify(stored)).not.toMatch(/refresh/i)
  })

  it('removes the one an earlier version stored and keeps the person signed in until the access token ends', async () => {
    localStorage.setItem('hospital-auth', JSON.stringify({ version: 0, state: { accessToken: access, refreshToken: 'secret', user: { id: 'asha', role: 'nurse' }, features: [] } }))
    await useAuthStore.persist.rehydrate()
    expect(useAuthStore.getState()).toMatchObject({ accessToken: access, user: { id: 'asha' } })
    expect(localStorage.getItem('hospital-auth')).not.toContain('secret')
  })
})
