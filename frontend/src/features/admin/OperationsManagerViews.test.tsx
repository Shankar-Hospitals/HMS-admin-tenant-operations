import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import AdminDashboard from './AdminDashboard'
import PatientsPage from '@/features/patients/PatientsPage'
import apiClient from '@/services/apiClient'
import { patientService } from '@/services/patientService'

vi.mock('@/services/apiClient', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn() } }))
vi.mock('@/services/tenantService', () => ({ tenantService: { getDisplayToken: vi.fn(), rotateDisplayToken: vi.fn() } }))
vi.mock('@/services/patientService', () => ({ patientService: { list: vi.fn(), deactivate: vi.fn(), reactivate: vi.fn() } }))

function asRole(role: string) {
  useAuthStore.setState({
    accessToken: 't', refreshToken: 'r', sessionExpired: false, features: [],
    user: { id: 'u1', email: '', fullName: 'Test', role, tenantSchema: 'demo', hospitalName: 'Demo', mustChangePassword: false },
  })
}

const baseStats = {
  total_patients: 10, new_patients_today: 1, total_staff: 3, staff_by_role: [{ role: 'operations_manager', count: 1 }],
  visits_today: 4, visits_completed_today: 2, visits_in_progress_today: 2,
  appointments_today: 7, appointments_completed_today: 3, appointments_cancelled_today: 1, departments: [],
  pharmacy_dispensed: 1, pharmacy_pending: 0, pharmacy_total: 1, lab_resulted: 1, lab_rejected: 0, lab_pending: 0, lab_total: 1,
}

function renderWithClient(node: React.ReactNode) {
  return render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider></MemoryRouter>)
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  useAuthStore.setState({ accessToken: null, refreshToken: null, user: null, features: null, sessionExpired: false })
})

describe('Operations Manager views', () => {
  it('dashboard shows operations figures without revenue, billing or the display-board admin card', async () => {
    asRole('operations_manager')
    vi.mocked(apiClient.get).mockImplementation((url: string) => Promise.resolve({
      data: url === '/admin/stats'
        ? { ...baseStats, revenue_today: null, revenue_total: null, invoices_paid_today: null, invoices_draft: null }
        : { period: 'month', since: '2026-11-01', total_indents: 0, total_expenditure: 0, fulfilled_count: 0, fulfilled_amount: 0, pending_count: 0, approved_count: 0, by_date: [] },
    }) as never)
    renderWithClient(<AdminDashboard />)
    expect(await screen.findByText('Appointments Today')).toBeInTheDocument()
    expect(screen.queryByText(/Revenue|Collected/)).not.toBeInTheDocument()
    expect(screen.queryByText('Pending Invoices (draft)')).not.toBeInTheDocument()
    expect(screen.queryByText('Waiting-Room Display Board')).not.toBeInTheDocument()
    expect(screen.getByText(/Operations Manager \(1\)/)).toBeInTheDocument()
  })

  it('hospital admin still sees revenue', async () => {
    asRole('hospital_admin')
    vi.mocked(apiClient.get).mockImplementation((url: string) => Promise.resolve({
      data: url === '/admin/stats'
        ? { ...baseStats, revenue_today: 1200, revenue_total: 50000, invoices_paid_today: 2, invoices_draft: 1 }
        : url === '/admin/display-token' ? { display_url_path: '/display/x/y' }
        : { period: 'month', since: '2026-11-01', total_indents: 0, total_expenditure: 0, fulfilled_count: 0, fulfilled_amount: 0, pending_count: 0, approved_count: 0, by_date: [] },
    }) as never)
    renderWithClient(<AdminDashboard />)
    expect((await screen.findAllByText('Collected Today')).length).toBeGreaterThan(0)
  })

  it('patients screen is view only: no register or deactivate buttons', async () => {
    asRole('operations_manager')
    vi.mocked(patientService.list).mockResolvedValue([])
    renderWithClient(<PatientsPage />)
    expect(await screen.findByText(/View only/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /New Patient/ })).not.toBeInTheDocument()
  })

  it('patients screen keeps its buttons for a receptionist', async () => {
    asRole('receptionist')
    vi.mocked(patientService.list).mockResolvedValue([])
    renderWithClient(<PatientsPage />)
    expect(await screen.findByRole('button', { name: /New Patient/ })).toBeInTheDocument()
    expect(screen.queryByText(/View only/)).not.toBeInTheDocument()
  })
})
