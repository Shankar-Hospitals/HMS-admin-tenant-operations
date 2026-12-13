import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ReferralPanel from './ReferralPanel'
import { referralService } from '@/services/referralService'
import { doctorService } from '@/services/clinicalService'

vi.mock('@/services/referralService', () => ({
  referralService: { forVisit: vi.fn(), create: vi.fn(), cancel: vi.fn(), letter: vi.fn() },
}))
vi.mock('@/services/clinicalService', () => ({ doctorService: { list: vi.fn() } }))

const service = vi.mocked(referralService)
const renderPanel = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ReferralPanel visitId="v1" doctorId="d1" />
  </QueryClientProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(doctorService.list).mockResolvedValue([
    { id: 'd1', full_name: 'Self', specialization: 'GM', is_active: true },
    { id: 'd2', full_name: 'Heart', specialization: 'Cardiology', is_active: true },
  ] as never)
})
afterEach(cleanup)

describe('ReferralPanel (A-18)', () => {
  it('shows who referred the patient and why', async () => {
    service.forVisit.mockResolvedValue({ made: [], received: {
      id: 'r1', referral_number: 'REF-000001', visit_id: 'v0', patient_id: 'p', kind: 'internal', reason: 'ECG changes',
      urgency: 'urgent', status: 'BOOKED', created_at: '2026-12-11T05:00:00Z', from_doctor_name: 'Rao' } })
    renderPanel()
    expect(await screen.findByRole('note')).toHaveTextContent(/Referred by Dr\. Rao.*urgent.*ECG changes/)
  })

  it('refers to another doctor here, never to the visit doctor', async () => {
    service.forVisit.mockResolvedValue({ made: [], received: null })
    service.create.mockResolvedValue({} as never)
    renderPanel()
    fireEvent.click(await screen.findByRole('button', { name: 'Refer patient' }))
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(2))   // placeholder + Dr. Heart
    fireEvent.change(screen.getByLabelText('Refer to doctor'), { target: { value: 'd2' } })
    fireEvent.change(screen.getByLabelText('Appointment date'), { target: { value: '2026-12-20' } })
    fireEvent.change(screen.getByLabelText('Reason for referral'), { target: { value: 'Chest pain' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save referral' }))
    await waitFor(() => expect(service.create).toHaveBeenCalledWith({
      visit_id: 'v1', kind: 'internal', reason: 'Chest pain', clinical_summary: undefined, urgency: 'routine',
      to_doctor_id: 'd2', on_date: '2026-12-20' }))
  })
})
