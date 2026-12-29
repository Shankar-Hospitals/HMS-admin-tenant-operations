import { Suspense } from 'react'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import { usePharmacyCapabilities } from '@/hooks/usePharmacyCapabilities'
import HomePage from './HomePage'

vi.mock('@/features/admin/AdminDashboard', () => ({ default: () => <p>admin dashboard</p> }))
vi.mock('@/hooks/usePharmacyCapabilities', () => ({ usePharmacyCapabilities: vi.fn() }))

const ALL = ['opd_queue', 'appointments', 'vitals', 'pharmacy', 'lab', 'billing']
const Where = () => { const { pathname, search } = useLocation(); return <p data-testid="at">{pathname + search}</p> }
function open(role: string, features = ALL) {
  useAuthStore.setState({ user: { role } as never, features })
  render(<Suspense fallback={null}><MemoryRouter initialEntries={['/dashboard']}><Routes><Route path="/dashboard" element={<HomePage />} /><Route path="*" element={<Where />} /></Routes></MemoryRouter></Suspense>)
}

beforeEach(() => vi.mocked(usePharmacyCapabilities).mockReturnValue({ isLoading: false, hasPermission: () => true } as never))
afterEach(cleanup)

it.each([
  ['receptionist', '/queue'], ['nurse', '/nurse/vitals'], ['doctor', '/doctor/consultation'], ['pharmacist', '/pharmacy'],
  ['lab_technician', '/lab'], ['billing_officer', '/billing'], ['store_manager', '/pharmacy/dashboard?view=alerts'],
  ['auditor', '/pharmacy/inventory-counts'], ['super_admin', '/super/hospitals'],
])('%s starts on %s (HMS-R038)', (role, path) => {
  open(role)
  expect(screen.getByTestId('at')).toHaveTextContent(path)
})

it.each([
  ['receptionist', '/patients'], ['nurse', '/patients'], ['pharmacist', '/indent'], ['lab_technician', '/indent'],
  ['billing_officer', '/reports/mis'], ['store_manager', '/indent'],
])('%s does not start on a module the plan leaves out', (role, path) => {
  open(role, [])
  expect(screen.getByTestId('at')).toHaveTextContent(path)
})

it('store manager without the stock permission goes to indents, not round in circles', () => {
  vi.mocked(usePharmacyCapabilities).mockReturnValue({ isLoading: false, hasPermission: () => false } as never)
  open('store_manager')
  expect(screen.getByTestId('at')).toHaveTextContent('/indent')
})

it.each(['hospital_admin', 'operations_manager'])('%s keeps the dashboard', async role => {
  open(role)
  expect(await screen.findByText('admin dashboard')).toBeInTheDocument()
})

it('says so when a role has no screens', () => {
  open('field_staff')
  expect(screen.getByText(/No screens are set up for your role/)).toBeInTheDocument()
})
