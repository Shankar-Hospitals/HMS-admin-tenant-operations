import { Suspense } from 'react'
import { createBrowserRouter, RouterProvider, Routes, Route, Navigate, useNavigate } from 'react-router-dom'
import ProtectedRoute from '@/components/shared/ProtectedRoute'
import Dialog from '@/components/shared/Dialog'
import NotFoundPage from '@/components/shared/NotFoundPage'
import RoleGuard from '@/components/shared/RoleGuard'
import FeatureGuard from '@/components/shared/FeatureGuard'
import LoginPage from '@/features/auth/LoginPage'
import HomePage from '@/features/dashboard/HomePage'

import { useAuthStore } from '@/features/auth/authStore'
import TenantBranding from '@/components/shared/TenantBranding'
import { lazyPage } from '@/lib/lazyPage'
import { PageLoading } from '@/components/shared/PageLoading'
import PermissionGuard from '@/components/shared/PermissionGuard'
import { P34_PERMISSIONS } from '@/services/pharmacyDashboardService'

// Fetched when first opened (HMS-R041). The menu and the frame are not needed to sign in.
const AppLayout = lazyPage(() => import('@/components/shared/Layout'))
const PatientsPage = lazyPage(() => import('@/features/patients/PatientsPage'))
const QueuePage = lazyPage(() => import('@/features/queue/QueuePage'))
const TokenDisplayPage = lazyPage(() => import('@/features/queue/TokenDisplayPage'))
const NurseVitalsPage = lazyPage(() => import('@/features/nurse/NurseVitalsPage'))
const RosterPage = lazyPage(() => import('@/features/nurse/RosterPage'))
const ConsultationPage = lazyPage(() => import('@/features/doctor/ConsultationPage'))
const PrescriptionPage = lazyPage(() => import('@/features/doctor/PrescriptionPage'))
const LabResultsPage = lazyPage(() => import('@/features/doctor/LabResultsPage'))
const OpinionRequestsPage = lazyPage(() => import('@/features/opinions/OpinionRequestsPage'))
const BillingPage = lazyPage(() => import('@/features/billing/BillingPage'))
const BillingApprovalsPage = lazyPage(() => import('@/features/billing/BillingApprovalsPage'))
const TariffPage = lazyPage(() => import('@/features/admin/TariffPage'))
const DiscountLimitsPage = lazyPage(() => import('@/features/billing/DiscountLimitsPage'))
const CashShiftPage = lazyPage(() => import('@/features/billing/CashShiftPage'))
const BookingPage = lazyPage(() => import('@/features/booking/BookingPage'))
const LinkedAppointmentPage = lazyPage(() => import('@/features/booking/LinkedAppointmentPage'))
const VisitFeedbackPage = lazyPage(() => import('@/features/booking/VisitFeedbackPage'))
const FeedbackResultsPage = lazyPage(() => import('@/features/reports/FeedbackResultsPage'))
const AuditLogPage = lazyPage(() => import('@/features/admin/AuditLogPage'))
const DoctorSharePage = lazyPage(() => import('@/features/reports/DoctorSharePage'))
const TallyPage = lazyPage(() => import('@/features/reports/TallyPage'))
const MisReportsPage = lazyPage(() => import('@/features/reports/MisReportsPage'))
const ClinicalReportsPage = lazyPage(() => import('@/features/reports/ClinicalReportsPage'))
const PosScreen = lazyPage(() => import('@/features/billing/PosScreen'))
const DoctorsAdminPage = lazyPage(() => import('@/features/admin/DoctorsAdminPage'))
const DoctorSchedulesPage = lazyPage(() => import('@/features/admin/DoctorSchedulesPage'))
const UsersAdminPage = lazyPage(() => import('@/features/admin/UsersAdminPage'))
const BrandingPage = lazyPage(() => import('@/features/admin/BrandingPage'))
const SetupChecklistPage = lazyPage(() => import('@/features/admin/SetupChecklistPage'))
const NurseRosterAdminPage = lazyPage(() => import('@/features/admin/NurseRosterAdminPage'))
const IntegrationsAdminPage = lazyPage(() => import('@/features/admin/IntegrationsAdminPage'))
const NotificationTemplatesPage = lazyPage(() => import('@/features/admin/NotificationTemplatesPage'))
const PatientMergePage = lazyPage(() => import('@/features/admin/PatientMergePage'))
const DisruptionsPage = lazyPage(() => import('@/features/appointments/DisruptionsPage'))
const AppointmentsPage = lazyPage(() => import('@/features/appointments/AppointmentsPage'))
const FollowUpRecallPage = lazyPage(() => import('@/features/appointments/FollowUpRecallPage'))
const RegisterVisitPage = lazyPage(() => import('@/features/reception/RegisterVisitPage'))
const ChangePasswordPage = lazyPage(() => import('@/features/auth/ChangePasswordPage'))
const PharmacyPage = lazyPage(() => import('@/features/pharmacy/PharmacyPage'))
const RetailSalePage = lazyPage(() => import('@/features/pharmacy/RetailSalePage'))
const PurchaseOrderPage = lazyPage(() => import('@/features/pharmacy/PurchaseOrderPage'))
const GoodsReceiptPage = lazyPage(() => import('@/features/pharmacy/GoodsReceiptPage'))
const PatientReturnsPage = lazyPage(() => import('@/features/pharmacy/PatientReturnsPage'))
const SupplierReturnsPage = lazyPage(() => import('@/features/pharmacy/SupplierReturnsPage'))
const QuarantinePage = lazyPage(() => import('@/features/pharmacy/QuarantinePage'))
const StockPage = lazyPage(() => import('@/features/pharmacy/StockPage'))
const P32OperationsPage = lazyPage(() => import('@/features/pharmacy/P32OperationsPage'))
const InventoryCountPage = lazyPage(() => import('@/features/pharmacy/InventoryCountPage'))
const PharmacyDashboardPage = lazyPage(() => import('@/features/pharmacy/PharmacyDashboardPage'))
const LabPage = lazyPage(() => import('@/features/lab/LabPage'))
const TenantsPage = lazyPage(() => import('@/features/super_admin/TenantsPage'))
const RequisitionsPage = lazyPage(() => import('@/features/requisitions/RequisitionsPage'))
const PharmacyAdminPage = lazyPage(() => import('@/features/admin/PharmacyAdminPage'))
const PatientPicturesPage = lazyPage(() => import('@/features/patient-screen/PatientPicturesPage'))
const PatientRoutingPage = lazyPage(() => import('@/features/routing/PatientRoutingPage'))

const ADMIN = ['hospital_admin']
const DOCTOR = ['doctor', ...ADMIN]
const NURSE = ['nurse', ...ADMIN]
const LAB = ['lab_technician', ...ADMIN]
const PHARMACY = ['pharmacist', ...ADMIN]
const BILLING = ['billing_officer', ...ADMIN]
// Taking payments at the counter (A-29b): reception too. Refunds, cancellations and approvals stay BILLING.
const BILLING_COUNTER = ['receptionist', ...BILLING]
const RECEPTION = ['receptionist', ...ADMIN]
const CLINICAL = ['receptionist', 'nurse', 'doctor', ...ADMIN]
const ALL_STAFF = ['hospital_admin', 'receptionist', 'nurse', 'doctor', 'lab_technician', 'pharmacist', 'billing_officer', 'store_manager']
// Operations manager: monitors operations (view only on most screens) and runs schedules, disruptions,
// nurse roster and indent approval. No clinical screens, no billing.
const OPS = ['operations_manager']
// The API refuses indents to billing officers (HMS-R040).
const INDENT = [...ALL_STAFF.filter(role => role !== 'billing_officer'), ...OPS]

function SessionExpiredModal() {
  const { sessionExpired, logout } = useAuthStore()
  const navigate = useNavigate()
  if (!sessionExpired) return null
  const handleReLogin = () => {
    logout()
    navigate('/login', { replace: true })
  }
  return (
    <Dialog alert label="Session expired" overlayClass="z-[9999] bg-black/50" className="bg-white rounded-2xl shadow-2xl max-w-sm w-full p-8 text-center space-y-5">
        <div className="flex justify-center">
          <div className="w-16 h-16 bg-amber-100 rounded-full flex items-center justify-center">
            <svg className="w-8 h-8 text-amber-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" />
            </svg>
          </div>
        </div>
        <div>
          <h2 className="text-lg font-semibold text-gray-900">Session Expired</h2>
          <p className="text-sm text-gray-500 mt-1.5">
            You have been signed out because your session ended. Please log in again to continue.
          </p>
        </div>
        <button
          onClick={handleReLogin}
          className="w-full bg-primary text-white py-2.5 rounded-lg font-medium text-sm hover:bg-primary/90 transition-colors"
        >
          Log In Again
        </button>
    </Dialog>
  )
}

function AppRoutes() {
  return (
    <>
      <TenantBranding />
      <SessionExpiredModal />
      <Suspense fallback={<PageLoading />}>
      <Routes>
        {/* Public routes */}
        <Route path="/login" element={<LoginPage />} />
        <Route path="/display/:tenantSchema/:displayToken" element={<TokenDisplayPage />} />
        <Route path="/pos/:tenantSchema" element={<PosScreen />} />
        <Route path="/book/:slug" element={<BookingPage />} />
        <Route path="/book/:slug/appointment/:token" element={<LinkedAppointmentPage />} />
        <Route path="/book/:slug/feedback/:token" element={<VisitFeedbackPage />} />

        {/* Protected routes — all inside the app shell */}
        <Route element={<ProtectedRoute />}>
          <Route element={<AppLayout />}>
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<HomePage />} />
            <Route path="/patients" element={<RoleGuard allowed={[...CLINICAL, ...OPS]}><PatientsPage /></RoleGuard>} />
            <Route path="/register-visit" element={<RoleGuard allowed={RECEPTION}><RegisterVisitPage /></RoleGuard>} />
            <Route path="/appointments" element={<FeatureGuard feature="appointments"><RoleGuard allowed={[...RECEPTION, 'nurse', 'doctor', ...OPS]}><AppointmentsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/appointments/follow-up-recall" element={<FeatureGuard feature="appointments"><RoleGuard allowed={RECEPTION}><FollowUpRecallPage /></RoleGuard></FeatureGuard>} />
            <Route path="/appointments/disruptions" element={<FeatureGuard feature="appointments"><RoleGuard allowed={[...RECEPTION, ...OPS]}><DisruptionsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/queue" element={<FeatureGuard feature="opd_queue"><RoleGuard allowed={[...RECEPTION, 'nurse', ...OPS]}><QueuePage /></RoleGuard></FeatureGuard>} />
            <Route path="/routing" element={<RoleGuard allowed={[...ALL_STAFF, ...OPS]}><PatientRoutingPage /></RoleGuard>} />
            <Route path="/nurse/vitals" element={<FeatureGuard feature="vitals"><RoleGuard allowed={NURSE}><NurseVitalsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/nurse/roster" element={<FeatureGuard feature="nurse_roster"><RoleGuard allowed={NURSE}><RosterPage /></RoleGuard></FeatureGuard>} />
            <Route path="/doctor/consultation" element={<RoleGuard allowed={DOCTOR}><ConsultationPage /></RoleGuard>} />
            <Route path="/doctor/consultation/:visitId" element={<RoleGuard allowed={DOCTOR}><ConsultationPage /></RoleGuard>} />
            <Route path="/doctor/prescription/:visitId" element={<RoleGuard allowed={DOCTOR}><PrescriptionPage /></RoleGuard>} />
            <Route path="/doctor/lab-results" element={<RoleGuard allowed={DOCTOR}><LabResultsPage /></RoleGuard>} />
            <Route path="/doctor/opinions" element={<RoleGuard allowed={['doctor']}><OpinionRequestsPage /></RoleGuard>} />
            <Route path="/doctor/pictures" element={<RoleGuard allowed={DOCTOR}><PatientPicturesPage /></RoleGuard>} />
            <Route path="/lab" element={<FeatureGuard feature="lab"><RoleGuard allowed={LAB}><LabPage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={PHARMACY}><PharmacyPage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/otc" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={PHARMACY}><RetailSalePage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/dashboard" element={<FeatureGuard feature="pharmacy"><PermissionGuard permission={P34_PERMISSIONS.dashboard}><PharmacyDashboardPage /></PermissionGuard></FeatureGuard>} />
            <Route path="/pharmacy/patient-returns" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={PHARMACY}><PatientReturnsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/supplier-returns" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={PHARMACY}><SupplierReturnsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/stock" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={['pharmacist', 'store_manager', 'hospital_admin', ...OPS]}><StockPage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/quarantine" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={['pharmacist', 'store_manager', 'hospital_admin', ...OPS]}><QuarantinePage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/operations" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={['pharmacist', 'store_manager', 'hospital_admin', ...OPS]}><P32OperationsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/pharmacy/inventory-counts" element={<FeatureGuard feature="pharmacy"><RoleGuard allowed={['pharmacist', 'store_manager', 'hospital_admin', 'auditor', ...OPS]}><InventoryCountPage /></RoleGuard></FeatureGuard>} />
            <Route path="/admin/pharmacy/purchase-orders" element={<RoleGuard allowed={['hospital_admin', 'store_manager', ...OPS]}><PurchaseOrderPage /></RoleGuard>} />
            <Route path="/admin/pharmacy/goods-receipts" element={<RoleGuard allowed={['hospital_admin', 'store_manager', ...OPS]}><GoodsReceiptPage /></RoleGuard>} />
            <Route path="/billing" element={<FeatureGuard feature="billing"><RoleGuard allowed={BILLING_COUNTER}><BillingPage /></RoleGuard></FeatureGuard>} />
            <Route path="/reports/clinical" element={<RoleGuard allowed={['doctor', ...ADMIN]}><ClinicalReportsPage /></RoleGuard>} />
            <Route path="/admin/audit-log" element={<RoleGuard allowed={['auditor', ...ADMIN]}><AuditLogPage /></RoleGuard>} />
            <Route path="/reports/feedback" element={<RoleGuard allowed={['operations_manager', ...ADMIN]}><FeedbackResultsPage /></RoleGuard>} />
            <Route path="/reports/doctor-share" element={<RoleGuard allowed={['billing_officer', 'doctor', ...ADMIN]}><DoctorSharePage /></RoleGuard>} />
            <Route path="/reports/tally" element={<RoleGuard allowed={['billing_officer', ...ADMIN]}><TallyPage /></RoleGuard>} />
            <Route path="/reports/mis" element={<RoleGuard allowed={['billing_officer', 'operations_manager', ...ADMIN]}><MisReportsPage /></RoleGuard>} />
            <Route path="/cash-shift" element={<RoleGuard allowed={['receptionist', 'billing_officer', 'nurse', 'pharmacist', 'operations_manager', ...ADMIN]}><CashShiftPage /></RoleGuard>} />
            <Route path="/billing/approvals" element={<FeatureGuard feature="billing"><RoleGuard allowed={BILLING}><BillingApprovalsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/admin/tariff" element={<RoleGuard allowed={ADMIN}><TariffPage /></RoleGuard>} />
            <Route path="/billing/discount-limits" element={<FeatureGuard feature="billing"><RoleGuard allowed={ADMIN}><DiscountLimitsPage /></RoleGuard></FeatureGuard>} />
            <Route path="/indent" element={<RoleGuard allowed={INDENT}><RequisitionsPage /></RoleGuard>} />
            <Route path="/admin/doctors" element={<RoleGuard allowed={ADMIN}><DoctorsAdminPage /></RoleGuard>} />
            <Route path="/admin/doctors/schedules" element={<RoleGuard allowed={[...ADMIN, ...OPS]}><DoctorSchedulesPage /></RoleGuard>} />
            <Route path="/admin/users" element={<RoleGuard allowed={['hospital_admin']}><UsersAdminPage /></RoleGuard>} />
            <Route path="/admin/patient-merge" element={<RoleGuard allowed={['hospital_admin']}><PatientMergePage /></RoleGuard>} />
            <Route path="/admin/nurse-roster" element={<FeatureGuard feature="nurse_roster"><RoleGuard allowed={[...ADMIN, ...OPS]}><NurseRosterAdminPage /></RoleGuard></FeatureGuard>} />
            <Route path="/admin/setup" element={<RoleGuard allowed={ADMIN}><SetupChecklistPage /></RoleGuard>} />
            <Route path="/admin/branding" element={<RoleGuard allowed={ADMIN}><BrandingPage /></RoleGuard>} />
            <Route path="/admin/integrations" element={<RoleGuard allowed={ADMIN}><IntegrationsAdminPage /></RoleGuard>} />
            <Route path="/admin/message-templates" element={<RoleGuard allowed={ADMIN}><NotificationTemplatesPage /></RoleGuard>} />
            <Route path="/admin/pharmacy" element={<RoleGuard allowed={ADMIN}><PharmacyAdminPage /></RoleGuard>} />
            <Route path="/super/hospitals" element={<RoleGuard allowed={['super_admin']}><TenantsPage /></RoleGuard>} />
            <Route path="/change-password" element={<ChangePasswordPage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Route>
        </Route>
      </Routes>
      </Suspense>
    </>
  )
}

// A data router, so that a page can hold a navigation until unsaved work is saved (A-63, useLeaveGuard).
const router = createBrowserRouter([{ path: '*', element: <AppRoutes /> }])

export default function App() {
  return <RouterProvider router={router} />
}
