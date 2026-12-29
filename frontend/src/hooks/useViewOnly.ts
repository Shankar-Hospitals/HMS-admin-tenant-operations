import { usePageRoles } from '@/lib/roles'

/**
 * Roles that may open a screen to monitor it but not change anything there. The backend refuses their writes
 * anyway; this only hides the buttons so the screen reads as a monitor.
 */
export const VIEW_ONLY_ROLES = ['operations_manager'] as const

/** True when every role that lets this user open the page may only look at it. */
export function useViewOnly(): boolean {
  const roles = usePageRoles()
  return roles.length > 0 && roles.every(role => (VIEW_ONLY_ROLES as readonly string[]).includes(role))
}
