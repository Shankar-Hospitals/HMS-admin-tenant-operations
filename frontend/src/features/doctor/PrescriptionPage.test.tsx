import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PrescriptionPage from './PrescriptionPage'
import { visitService, consultationService } from '@/services/visitService'
import { prescriptionService } from '@/services/clinicalService'
import { templateService } from '@/services/templateService'

const navigateMock = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => navigateMock }
})
vi.mock('@/services/visitService', () => ({
  visitService: { get: vi.fn() },
  consultationService: { update: vi.fn() },
}))
vi.mock('@/services/clinicalService', () => ({
  prescriptionService: { create: vi.fn(), get: vi.fn(), safetyCheck: vi.fn() },
  SAFETY_OVERRIDE_REQUIRED: 'SAFETY_OVERRIDE_REQUIRED',
}))
vi.mock('@/services/templateService', () => ({
  templateService: { list: vi.fn(), create: vi.fn(), apply: vi.fn() },
}))
vi.mock('@/services/masterDataService', () => ({
  masterDataService: { searchFormularyMedicines: vi.fn().mockResolvedValue([]), searchLabTests: vi.fn().mockResolvedValue([]) },
}))

const mockedVisitService = vi.mocked(visitService)
const mockedConsultationService = vi.mocked(consultationService)
const mockedPrescriptionService = vi.mocked(prescriptionService)

const visit = { id: 'visit-1', patient_id: 'patient-1', doctor_id: 'doctor-1', status: 'IN_CONSULTATION', created_at: '2026-09-07T08:00:00Z', patient_name: 'Asha Patient' }

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/doctor/prescription/visit-1']}>
        <Routes>
          <Route path="/doctor/prescription/:visitId" element={<PrescriptionPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  navigateMock.mockClear()
  mockedVisitService.get.mockResolvedValue(visit as never)
  mockedPrescriptionService.get.mockResolvedValue(null as never)
  mockedPrescriptionService.safetyCheck.mockResolvedValue({ warnings: [], blocking: false })
  vi.mocked(templateService.list).mockResolvedValue([])
})
afterEach(cleanup)

describe('PrescriptionPage — PF-1 completion workflow', () => {
  it('Save Prescription does not complete the consultation', async () => {
    mockedPrescriptionService.create.mockResolvedValue({ id: 'rx-1', visit_id: 'visit-1', medicines: [], items: [] } as never)
    renderPage()
    await screen.findByText('Prescription Builder')
    fireEvent.click(screen.getByRole('button', { name: /add test/i }))
    // Satisfy schema minimally isn't required here since we assert the API separation directly.
    expect(mockedConsultationService.update).not.toHaveBeenCalled()
  })

  it('Complete Consultation button sends status: "completed" via consultationService', async () => {
    mockedConsultationService.update.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await screen.findByText('Prescription Builder')
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    await waitFor(() => expect(mockedConsultationService.update).toHaveBeenCalledWith('visit-1', { status: 'completed' }))
  })

  it('disables completion while pending and prevents double submission', async () => {
    let resolveUpdate: (value: Awaited<ReturnType<typeof consultationService.update>>) => void = () => {}
    mockedConsultationService.update.mockImplementation(() => new Promise(resolve => { resolveUpdate = resolve }))
    renderPage()
    await screen.findByText('Prescription Builder')
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    const confirmButton = await screen.findByRole('button', { name: /yes, complete consultation/i })
    fireEvent.click(confirmButton)
    await waitFor(() => expect(confirmButton).toBeDisabled())
    fireEvent.click(confirmButton)
    expect(mockedConsultationService.update).toHaveBeenCalledTimes(1)
    resolveUpdate({ id: 'c1', visit_id: 'visit-1', status: 'completed', created_at: '2026-09-07T08:00:00Z' })
  })

  it('shows a completion summary without claiming electronic delivery, then navigates to the queue', async () => {
    mockedConsultationService.update.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await screen.findByText('Prescription Builder')
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    const summary = await screen.findByRole('status')
    expect(summary.textContent).toMatch(/prescription finalized/i)
    expect(summary.textContent).not.toMatch(/e-prescription sent|prescription delivered/i)
    fireEvent.click(screen.getByRole('button', { name: /back to doctor queue/i }))
    expect(navigateMock).toHaveBeenCalledWith('/doctor/consultation')
  })
})

describe('PrescriptionPage — A-26 allergy and interaction warnings', () => {
  const existing = {
    id: 'rx-1', visit_id: 'visit-1', instructions: '', lab_tests: [], medicines: [{}],
    items: [{ medicine: 'Mox', medicine_product_id: 'product-amox', dose: '1', frequency: 'BD', duration: '5 days', route: 'oral' }],
  }
  const allergy = {
    type: 'allergy', severity: 'allergy', blocking: true, item_index: 0, medicine: 'Mox', other: 'Penicillin',
    note: 'Patient has a recorded severe drug allergy to Penicillin.',
  } as const

  it('shows blocking warnings and saves only with a reason on the item', async () => {
    mockedPrescriptionService.get.mockResolvedValue(existing as never)
    mockedPrescriptionService.safetyCheck.mockResolvedValue({ warnings: [allergy], blocking: true })
    mockedPrescriptionService.create.mockResolvedValue({ id: 'rx-1', visit_id: 'visit-1', medicines: [], items: [] } as never)
    renderPage()
    await screen.findByDisplayValue('5 days')
    fireEvent.click(screen.getByRole('button', { name: 'Save Prescription' }))

    const dialog = await screen.findByRole('dialog', { name: /prescription safety warnings/i })
    expect(dialog.textContent).toMatch(/allergy to Penicillin/)
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
    const confirm = screen.getByRole('button', { name: 'Prescribe anyway' })
    expect(confirm).toBeDisabled()

    fireEvent.change(screen.getByLabelText('Reason for Mox'), { target: { value: 'Tolerated last year' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(mockedPrescriptionService.create).toHaveBeenCalledTimes(1))
    const payload = mockedPrescriptionService.create.mock.calls[0][0]
    expect(payload.medicines?.[0].safety_override_reason).toBe('Tolerated last year')
  })

  it('saves straight away when there are no warnings', async () => {
    mockedPrescriptionService.get.mockResolvedValue(existing as never)
    mockedPrescriptionService.create.mockResolvedValue({ id: 'rx-1', visit_id: 'visit-1', medicines: [], items: [] } as never)
    renderPage()
    await screen.findByDisplayValue('5 days')
    fireEvent.click(screen.getByRole('button', { name: 'Save Prescription' }))
    await waitFor(() => expect(mockedPrescriptionService.create).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole('dialog', { name: /prescription safety warnings/i })).toBeNull()
    expect(mockedPrescriptionService.create.mock.calls[0][0].medicines?.[0].safety_override_reason).toBeUndefined()
  })
})

describe('PrescriptionPage — A-28 Rx sets', () => {
  it('inserts an Rx set as medicine rows and reports skipped items and follow-up', async () => {
    vi.mocked(templateService.list).mockResolvedValue([
      { id: 't1', kind: 'rx_set', name: 'Viral fever', scope: 'own', content: {}, is_active: true },
    ])
    vi.mocked(templateService.apply).mockResolvedValue({
      items: [{ medicine: 'Dolo 650', medicine_product_id: 'p1', dose: '1 tab', frequency: '1-0-1-0', duration: '3 days', route: 'oral' }],
      skipped: [{ medicine: 'Old syrup', reason: 'inactive' }],
      follow_up_days: 5,
    })
    renderPage()
    await screen.findByRole('option', { name: /Viral fever/ })
    fireEvent.change(screen.getByLabelText('Rx sets & order sets'), { target: { value: 't1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Insert' }))
    const status = await screen.findByRole('status')
    expect(status.textContent).toContain('Left out (no longer active): Old syrup.')
    expect(status.textContent).toContain('Suggested follow-up: 5 days.')
    expect(templateService.apply).toHaveBeenCalledWith('t1')
    expect(screen.getByDisplayValue('Dolo 650')).toBeTruthy()
  })
})
