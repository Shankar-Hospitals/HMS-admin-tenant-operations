import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import CriticalLabAlerts from './CriticalLabAlerts'
import { labCriticalService, type CriticalAlert } from '@/services/labCriticalService'

const auth = vi.hoisted(() => ({ role: 'doctor', lab: true }))
vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/features/auth/authStore', () => ({
  useAuthStore: (pick: (s: unknown) => unknown) => pick({ user: { role: auth.role }, hasFeature: () => auth.lab }),
}))
vi.mock('@/services/labCriticalService', () => ({
  labCriticalService: { alerts: vi.fn(), acknowledge: vi.fn(), inform: vi.fn() },
}))
const service = vi.mocked(labCriticalService)
const alert: CriticalAlert = {
  id: 'a1', lab_order_id: 'o1', visit_id: 'v1', patient_name: 'Test Patient', uhid: 'U-1', doctor_name: 'Original',
  values: [{ key: 'HB', test_name: 'Haemoglobin', value: '3.1', unit: 'g/dL', direction: 'low', limit: 7 }],
  created_at: '2026-12-28T08:00:00Z', escalated: false, is_mine: true, can_acknowledge: true,
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.assign(auth, { role: 'doctor', lab: true })
  service.alerts.mockResolvedValue([alert])
  service.acknowledge.mockResolvedValue({})
  service.inform.mockResolvedValue({})
})
afterEach(cleanup)

const show = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CriticalLabAlerts /></QueryClientProvider>,
)

it('lets the patient\'s doctor acknowledge at once, and then goes away', async () => {
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('Test Patient (U-1): Haemoglobin 3.1 g/dL, below 7')
  service.alerts.mockResolvedValue([])
  fireEvent.click(screen.getByRole('button', { name: 'Acknowledge' }))
  await waitFor(() => expect(service.acknowledge).toHaveBeenCalledWith('a1', undefined))
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument())
})

it('asks a colleague what was done', async () => {
  service.alerts.mockResolvedValue([{ ...alert, is_mine: false, escalated: true }])
  show()
  const button = await screen.findByRole('button', { name: 'Acknowledge' })
  expect(button).toBeDisabled()
  fireEvent.change(screen.getByLabelText(/what was done/i), { target: { value: 'Patient called back' } })
  fireEvent.click(button)
  await waitFor(() => expect(service.acknowledge).toHaveBeenCalledWith('a1', 'Patient called back'))
})

it('lets the lab record who was told by phone', async () => {
  auth.role = 'lab_technician'
  service.alerts.mockResolvedValue([{ ...alert, is_mine: false, can_acknowledge: false }])
  show()
  fireEvent.change(await screen.findByLabelText(/told by phone/i), { target: { value: 'Dr Original' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(service.inform).toHaveBeenCalledWith('a1', 'Dr Original'))
})

it.each([['receptionist', true], ['doctor', false]])('asks nothing of the server for %s with lab %s', (role, lab) => {
  Object.assign(auth, { role, lab })
  show()
  expect(service.alerts).not.toHaveBeenCalled()
})
