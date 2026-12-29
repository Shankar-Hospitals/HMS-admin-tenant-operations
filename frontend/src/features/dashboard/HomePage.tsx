/** HMS-R038: "/dashboard" takes each role to its own work. */
import { Navigate } from 'react-router-dom'
import { useAuthStore } from '@/features/auth/authStore'
import { usePharmacyCapabilities } from '@/hooks/usePharmacyCapabilities'
import { homePath } from '@/lib/home'
import { lazyPage } from '@/lib/lazyPage'
import { P34_PERMISSIONS } from '@/services/pharmacyDashboardService'
import PageHeader from '@/components/shared/PageHeader'

const AdminDashboard = lazyPage(() => import('@/features/admin/AdminDashboard'))

export default function HomePage() {
  const role = useAuthStore(s => s.user?.role ?? '')
  const hasFeature = useAuthStore(s => s.hasFeature)
  const to = homePath(role, hasFeature)
  const needsPermission = !!to?.startsWith('/pharmacy/dashboard')
  const stock = usePharmacyCapabilities(needsPermission)
  if (role === 'hospital_admin' || role === 'operations_manager') return <AdminDashboard />
  if (needsPermission) {
    if (stock.isLoading) return <p role="status" className="p-6 text-sm text-gray-500">Loading…</p>
    // The page sends anyone without this permission back here, so check it first.
    if (!stock.hasPermission(P34_PERMISSIONS.dashboard)) return <Navigate to="/indent" replace />
  }
  if (to) return <Navigate to={to} replace />
  return (
    <div className="space-y-2 p-6">
      <PageHeader title="Welcome" />
      <p className="text-sm text-gray-600">No screens are set up for your role. Ask your hospital admin.</p>
    </div>
  )
}
