/** HMS-R069: one login, several roles. */
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'
import RoleGuard from '@/components/shared/RoleGuard'
import { NAV_TREE, filterNavTree, type NavEntry } from '@/components/shared/navConfig'
import { useAuthStore } from '@/features/auth/authStore'
import { useViewOnly } from '@/hooks/useViewOnly'
import { homePath } from './home'
import { hasRole, rolesOf } from './roles'

afterEach(() => { cleanup(); useAuthStore.setState({ user: null }) })

const as = (role: string, ...extraRoles: string[]) => useAuthStore.setState({
  user: { id: 'u', email: '', fullName: 'T', role, extraRoles, tenantSchema: 't', hospitalName: 'H', mustChangePassword: false },
})
const Mode = () => <p>{useViewOnly() ? 'view only' : 'can change'}</p>
const open = (allowed: string[]) => {
  cleanup()
  render(<MemoryRouter initialEntries={['/x']}><Routes>
    <Route path="/x" element={<RoleGuard allowed={allowed}><Mode /></RoleGuard>} /><Route path="/" element={<p>home</p>} />
  </Routes></MemoryRouter>)
}
const links = (entries: NavEntry[]): string[] => entries.flatMap(e => e.kind === 'link' ? [e.id]
  : e.children.flatMap(c => c.kind === 'link' ? [c.id] : c.items.map(i => i.id)))
const menu = (role: string, ...extraRoles: string[]) => links(filterNavTree(NAV_TREE,
  { role, extraRoles, hasFeature: () => true, hasPermission: () => false }))

describe('several roles', () => {
  it('takes the further roles from the token, and none from an older one', () => {
    const token = (claims: object) => `x.${btoa(JSON.stringify({ sub: 'u', role: 'receptionist', ...claims }))}.x`
    useAuthStore.getState().setTokens(token({ extra_roles: ['billing_officer'] }), 'r')
    expect(rolesOf(useAuthStore.getState().user)).toEqual(['receptionist', 'billing_officer'])
    useAuthStore.getState().setTokens(token({}), 'r')
    expect(rolesOf(useAuthStore.getState().user)).toEqual(['receptionist'])
    expect(hasRole({ role: 'nurse' }, 'receptionist')).toBe(false)     // a session saved before this version
  })

  it('opens a page when one of the roles may open it', () => {
    as('receptionist', 'billing_officer')
    open(['billing_officer']); expect(screen.getByText('can change')).toBeInTheDocument()
    open(['nurse']); expect(screen.getByText('home')).toBeInTheDocument()
  })

  it('is view only when just the monitoring role opened the page', () => {
    as('operations_manager', 'billing_officer')
    open(['receptionist', 'operations_manager']); expect(screen.getByText('view only')).toBeInTheDocument()
    open(['billing_officer', 'operations_manager']); expect(screen.getByText('can change')).toBeInTheDocument()
  })

  it('shows the pages of all roles in the menu, and nothing more', () => {
    const both = menu('receptionist', 'billing_officer')
    expect(new Set(both)).toEqual(new Set([...menu('receptionist'), ...menu('billing_officer')]))
    expect(both.length).toBeGreaterThan(menu('receptionist').length)
  })

  it('starts on the main role’s page', () => {
    expect(homePath(['nurse', 'receptionist'], () => true)).toBe('/nurse/vitals')
    expect(homePath(['made_up', 'receptionist'], () => true)).toBe('/queue')
  })

  it('no page compares the main role itself', () => {
    const files = import.meta.glob<string>(['../**/*.{ts,tsx}', '!../**/*.test.*', '!./roles.ts'], { query: '?raw', import: 'default', eager: true })
    expect(Object.keys(files).length).toBeGreaterThan(100)
    const wrong = Object.entries(files).flatMap(([file, text]) => text.split('\n')
      .filter(line => /user\?*\.role\b(?! [!=]== 'super_admin'| \?\? '', extraRoles)/.test(line) && !line.includes('roleNames([user.role'))
      .map(line => `${file}: ${line.trim()}`))
    expect(wrong).toEqual([])
  })
})
