import { Navigate } from 'react-router-dom'
import { useAuthStore } from '@/features/auth/authStore'
import { PageRoles, rolesOf } from '@/lib/roles'

interface Props {
  allowed: string[]
  children: React.ReactNode
}

/**
 * Wraps a route element and redirects to "/" if none of the current user's roles
 * is in the allowed list. Use inside <Route element={<RoleGuard ...>}>.
 */
export default function RoleGuard({ allowed, children }: Props) {
  const user = useAuthStore((s) => s.user)
  const held = rolesOf(user).filter(role => allowed.includes(role))
  if (held.length === 0) {
    return <Navigate to="/" replace />
  }
  return <PageRoles.Provider value={held}>{children}</PageRoles.Provider>
}
