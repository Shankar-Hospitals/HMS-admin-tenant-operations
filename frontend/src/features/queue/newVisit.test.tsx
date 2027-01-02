import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import QueuePage from './QueuePage'
import { queueService } from '@/services/queueService'
import { patientService } from '@/services/patientService'
import { departmentService, doctorService } from '@/services/clinicalService'
import { useAuthStore } from '@/features/auth/authStore'

const fee = vi.hoisted(() => ({ cover: undefined as object | undefined }))
vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/hooks/useViewOnly', () => ({ useViewOnly: () => false }))
vi.mock('@/services/queueService', () => ({ queueService: { list: vi.fn(), summary: vi.fn(), issue: vi.fn() } }))
vi.mock('@/services/patientService', () => ({ patientService: { list: vi.fn(), get: vi.fn(), getHistory: vi.fn() } }))
vi.mock('@/services/patientClinicalService', () => ({ useFollowUpEligibility: () => ({ data: fee.cover }) }))
vi.mock('@/services/clinicalService', () => ({ departmentService: { list: vi.fn() }, doctorService: { list: vi.fn() }, billingService: {} }))
vi.mock('@/features/privacy/PatientConsentPanel', () => ({ default: () => null }))
vi.mock('@/features/procedures/ProcedurePanels', () => ({ ProceduresToBill: () => null }))
vi.mock('@/features/opinions/OpinionDesk', () => ({ default: () => null }))

beforeEach(() => {
  vi.resetAllMocks()
  fee.cover = undefined
  useAuthStore.setState({ user: { role: 'receptionist' } } as never)
  vi.mocked(queueService.list).mockResolvedValue([])
  vi.mocked(queueService.summary).mockResolvedValue(null as never)
  vi.mocked(queueService.issue).mockResolvedValue({ id: 't1', visit_id: 'v9' } as never)
  vi.mocked(patientService.list).mockResolvedValue([])
  vi.mocked(patientService.getHistory).mockResolvedValue([])
  vi.mocked(patientService.get).mockResolvedValue({ id: 'p1', first_name: 'Test', last_name: 'Patient', uhid: 'UH-1' } as never)
  vi.mocked(departmentService.list).mockResolvedValue([{ id: 'dep1', name: 'Cardiology' }] as never)
  vi.mocked(doctorService.list).mockResolvedValue([{ id: 'd2', full_name: 'Heart', specialization: 'Cardiology', consultation_fee: 600 }] as never)
})
afterEach(cleanup)

const arrive = async (priority: string) => {
  const state = { newVisit: { patient_id: 'p1', doctor_id: 'd2', department_id: 'dep1', priority, reason: 'Asked for' } }
  const router = createMemoryRouter([{ path: '/queue', element: <QueuePage /> }, { path: '/billing', element: <p>Billing page</p> }], { initialEntries: [{ pathname: '/queue', state }] })
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RouterProvider router={router} /></QueryClientProvider>)
  await screen.findByText('Test Patient')
  await screen.findByRole('option', { name: 'Heart' })
  fireEvent.click(screen.getByRole('button', { name: /Review/ }))
}

it('an urgent patient gets the token first and can pay later', async () => {
  await arrive('urgent')
  fireEvent.click(await screen.findByRole('button', { name: 'Pay later' }))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm & Issue Token' }))
  await waitFor(() => expect(queueService.issue).toHaveBeenCalledWith(expect.objectContaining({
    patient_id: 'p1', doctor_id: 'd2', department_id: 'dep1', priority: 'urgent', priority_reason: 'Asked for' })))
  await waitFor(() => expect(screen.queryByText('Confirm Token Issuance')).toBeNull())
  expect(screen.queryByText('Billing page')).toBeNull()
})

it('an urgent patient can also pay first', async () => {
  await arrive('urgent')
  fireEvent.click(await screen.findByRole('button', { name: 'Issue Token & Collect Cash' }))
  expect(await screen.findByText('Billing page')).toBeTruthy()
})

it('paying later is not offered to an ordinary walk-in', async () => {
  await arrive('normal')
  await screen.findByText('Payment Method')
  expect(screen.queryByRole('button', { name: 'Pay later' })).toBeNull()
})

it('a health card lowers the fee that the desk collects (HMS-R053)', async () => {
  fee.cover = { eligible: false, covered_by: 'Gold, 20% off', to_pay: '480.00' }
  await arrive('normal')
  expect(await screen.findByText('₹600 before Gold, 20% off')).toBeInTheDocument()
  expect(screen.getAllByText('₹480').length).toBeGreaterThan(1)
})

it('a consultation of a package is not charged at the desk (HMS-R053)', async () => {
  fee.cover = { eligible: false, covered_by: 'part of Basic check-up', to_pay: '0.00' }
  await arrive('normal')
  expect(await screen.findByText('part of Basic check-up')).toBeInTheDocument()
  expect(screen.queryByText('Payment Method')).toBeNull()
})
