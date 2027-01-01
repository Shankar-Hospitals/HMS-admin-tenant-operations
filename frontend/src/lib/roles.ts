/**
 * HMS-R069: one login may hold several roles, a main one and further ones. The server decides what they allow; these only
 * choose what to show. A page never compares `user.role` itself.
 */
import { createContext, useContext } from 'react'
import { useAuthStore } from '@/features/auth/authStore'

export const ROLE_LABELS: Record<string, string> = {
  receptionist: 'Receptionist',
  nurse: 'Nurse',
  doctor: 'Doctor',
  billing_officer: 'Billing Officer',
  lab_technician: 'Lab Technician',
  pharmacist: 'Pharmacist',
  hospital_admin: 'Hospital Admin',
  store_manager: 'Store Manager',
  operations_manager: 'Operations Manager',
  auditor: 'Auditor',
}

interface Roles { role?: string | null; extraRoles?: readonly string[] }

/** Every role of the user, the main one first. */
export function rolesOf(user: Roles | null | undefined): string[] {
  return user?.role ? [user.role, ...(user.extraRoles ?? [])] : []
}

export function hasRole(user: Roles | null | undefined, ...roles: readonly string[]): boolean {
  return rolesOf(user).some(role => roles.includes(role))
}

export function useHasRole(...roles: readonly string[]): boolean {
  return useAuthStore(state => hasRole(state.user, ...roles))
}

export const roleNames = (roles: readonly string[]) => roles.map(role => ROLE_LABELS[role] ?? role.replace(/_/g, ' ')).join(', ')

/** Which of the user's roles opened this page; set by RoleGuard. */
export const PageRoles = createContext<readonly string[] | null>(null)

/** The user's roles that count on this page: a limit on one of them does not apply when another may open the page too. */
export function usePageRoles(): readonly string[] {
  const user = useAuthStore(state => state.user)
  return useContext(PageRoles) ?? rolesOf(user)
}
