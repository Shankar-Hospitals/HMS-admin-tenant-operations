import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import QueuePage from './QueuePage'
import { queueService } from '@/services/queueService'
import { patientService } from '@/services/patientService'
import { billingService, departmentService, doctorService } from '@/services/clinicalService'
import { useAuthStore } from '@/features/auth/authStore'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/hooks/useViewOnly', () => ({ useViewOnly: () => false }))
vi.mock('@/services/queueService', () => ({ queueService: { list: vi.fn(), summary: vi.fn(), issue: vi.fn(), edit: vi.fn(), cancel: vi.fn() } }))
vi.mock('@/services/patientService', () => ({ patientService: { list: vi.fn(), get: vi.fn(), getHistory: vi.fn() } }))
vi.mock('@/services/patientClinicalService', () => ({ useFollowUpEligibility: () => ({ data: undefined }) }))
vi.mock('@/services/clinicalService', () => ({ departmentService: { list: vi.fn() }, doctorService: { list: vi.fn() }, billingService: { listQueueBills: vi.fn() } }))
vi.mock('@/features/privacy/PatientConsentPanel', () => ({ default: () => null }))
vi.mock('@/features/procedures/ProcedurePanels', () => ({ ProceduresToBill: () => null }))
vi.mock('@/features/opinions/OpinionDesk', () => ({ default: () => null }))

const token = { id: 't1', token_no: 4, visit_id: 'v1', patient_id: 'p1', patient_name: 'Test Patient', department_id: 'dep1', doctor_id: 'd1', priority: 'normal',
  status: 'checked_in', queue_type: 'consultation', issued_at: '2026-12-29T05:00:00Z' }
const refusal = (code: string, message: string) => ({ response: { status: 409, data: { detail: { code, message } } } })

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { role: 'receptionist' } } as never)
  vi.mocked(queueService.list).mockResolvedValue([token] as never)
  vi.mocked(billingService.listQueueBills).mockResolvedValue([])
  vi.mocked(queueService.summary).mockResolvedValue(null as never)
  vi.mocked(queueService.issue).mockResolvedValue({ id: 't1', visit_id: 'v9' } as never)
  vi.mocked(patientService.list).mockResolvedValue([])
  vi.mocked(patientService.getHistory).mockResolvedValue([])
  vi.mocked(patientService.get).mockResolvedValue({ id: 'p1', first_name: 'Test', last_name: 'Patient', uhid: 'UH-1' } as never)
  vi.mocked(departmentService.list).mockResolvedValue([{ id: 'dep1', name: 'Cardiology' }] as never)
  vi.mocked(doctorService.list).mockResolvedValue([{ id: 'd1', full_name: 'First' }, { id: 'd2', full_name: 'Heart', specialization: 'Cardiology', consultation_fee: 600 }] as never)
})
afterEach(cleanup)

const open = (state?: unknown) => {
  const router = createMemoryRouter([{ path: '*', element: <QueuePage /> }], { initialEntries: [{ pathname: '/queue', state }] })
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RouterProvider router={router} /></QueryClientProvider>)
}

it('retries with the same key and asks why the patient needs a second visit (HMS-R012)', async () => {
  vi.mocked(queueService.issue).mockRejectedValueOnce(new Error('Network Error'))
    .mockRejectedValueOnce(refusal('open_visit_exists', 'This patient already has token 4 today.'))
    .mockRejectedValueOnce(refusal('walkin_session_full', 'The session is full.'))
  open({ newVisit: { patient_id: 'p1', doctor_id: 'd2', department_id: 'dep1', priority: 'normal', reason: '' } })
  await screen.findByRole('option', { name: 'Heart' })
  await waitFor(() => expect(screen.getByRole('button', { name: /Review/ })).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: /Review/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Issue Token & Collect Cash' }))
  await screen.findByText(/Could not issue the token/)
  fireEvent.click(screen.getByRole('button', { name: 'Issue Token & Collect Cash' }))

  expect(await screen.findByText('This patient already has token 4 today.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Issue a second token' })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Reason for a second visit today'), { target: { value: 'New complaint' } })
  fireEvent.click(screen.getByRole('button', { name: 'Issue a second token' }))

  fireEvent.change(await screen.findByLabelText(/Override reason/), { target: { value: 'Doctor agreed' } })
  fireEvent.click(screen.getByRole('button', { name: 'Register anyway (override)' }))
  await waitFor(() => expect(queueService.issue).toHaveBeenCalledTimes(4))
  const sent = vi.mocked(queueService.issue).mock.calls.map(([data]) => data)
  expect(new Set(sent.map(data => data.idempotency_key)).size).toBe(1)
  expect(sent[0].idempotency_key).toMatch(/^[0-9a-f]{32}$/)
  expect(sent[3]).toMatchObject({ second_visit_reason: 'New complaint', walkin_override_reason: 'Doctor agreed' })
})

it('says what is to be returned after a cancel (HMS-R011)', async () => {
  vi.mocked(queueService.cancel).mockResolvedValue({ ...token, status: 'cancelled', refund_due: '500.00', open_charges: '0' } as never)
  open()
  fireEvent.click(await screen.findByTitle('Cancel visit'))
  fireEvent.click(screen.getByRole('button', { name: 'Yes, cancel' }))
  fireEvent.change(screen.getByPlaceholderText(/reason for cancellation/i), { target: { value: 'Left' } })
  fireEvent.click(screen.getAllByRole('button', { name: /cancel/i }).at(-1)!)
  expect(await screen.findByRole('status')).toHaveTextContent('₹500.00 is to be returned to Test Patient. Send the patient to billing.')
})

it('moves a token to another doctor, with a reason when the doctor is full (HMS-R011)', async () => {
  vi.mocked(queueService.edit).mockRejectedValueOnce(refusal('walkin_session_full', 'The session is full.'))
    .mockResolvedValueOnce({ ...token, token_no: 9, doctor_id: 'd2', refund_due: '0' } as never)
  open()
  fireEvent.click(await screen.findByTitle('Edit token'))
  const doctor = (await screen.findByRole('option', { name: 'Heart' })).closest('select')!
  fireEvent.change(doctor, { target: { value: 'd2' } })
  expect(screen.getByText(/consultation fee move to this doctor/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }))
  fireEvent.change(await screen.findByLabelText(/Override reason/), { target: { value: 'Doctor agreed' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Test Patient has a new token number: 9.')
  expect(queueService.edit).toHaveBeenLastCalledWith('t1', expect.objectContaining({ doctor_id: 'd2', walkin_override_reason: 'Doctor agreed' }))
})
