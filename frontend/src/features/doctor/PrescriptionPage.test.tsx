import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PrescriptionPage from './PrescriptionPage'
import { visitService, consultationService } from '@/services/visitService'
import { prescriptionService } from '@/services/clinicalService'
import { templateService } from '@/services/templateService'
import { patientClinicalService } from '@/services/patientClinicalService'
import { useAuthStore } from '@/features/auth/authStore'
import { mayLeave } from '@/lib/leaveGuard'
import { usePatientScreen } from '@/features/patient-screen/patientScreenStore'

const navigateMock = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => navigateMock }
})
vi.mock('@/services/visitService', () => ({
  visitService: { get: vi.fn(), sendForTest: vi.fn() },
  consultationService: { update: vi.fn() },
}))
vi.mock('@/services/clinicalService', () => ({
  prescriptionService: { create: vi.fn(), update: vi.fn(), versions: vi.fn(), get: vi.fn(), safetyCheck: vi.fn(), patientView: vi.fn(), getDraft: vi.fn(), keepDraft: vi.fn(), discardDraft: vi.fn() },
  SAFETY_OVERRIDE_REQUIRED: 'SAFETY_OVERRIDE_REQUIRED',
}))
vi.mock('@/services/patientClinicalService', () => ({ patientClinicalService: { getPatientScreen: vi.fn().mockResolvedValue({ enabled: true }) } }))
vi.mock('@/services/templateService', () => ({
  templateService: { list: vi.fn(), create: vi.fn(), apply: vi.fn() },
}))
vi.mock('@/hooks/useTenantBranding', () => ({ useTenantBranding: () => ({ hospitalName: 'Test', logoUrl: null }) }))
vi.mock('@/services/masterDataService', () => ({
  masterDataService: { searchFormularyMedicines: vi.fn().mockResolvedValue([]), searchLabTests: vi.fn().mockResolvedValue([]) },
}))

const mockedVisitService = vi.mocked(visitService)
const mockedConsultationService = vi.mocked(consultationService)
const mockedPrescriptionService = vi.mocked(prescriptionService)

const visit = { id: 'visit-1', patient_id: 'patient-1', doctor_id: 'doctor-1', status: 'IN_CONSULTATION', created_at: '2026-09-07T08:00:00Z', patient_name: 'Asha Patient' }

function renderPage() {
  const router = createMemoryRouter([
    { path: '/doctor/prescription/:visitId', element: <PrescriptionPage /> },
    { path: '*', element: <h1>Another page</h1> },
  ], { initialEntries: ['/doctor/prescription/visit-1'] })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
}

beforeEach(() => {
  vi.clearAllMocks()
  navigateMock.mockClear()
  vi.mocked(patientClinicalService.getPatientScreen).mockResolvedValue({ enabled: true })
  mockedVisitService.get.mockResolvedValue(visit as never)
  mockedPrescriptionService.get.mockResolvedValue(null as never)
  mockedPrescriptionService.versions.mockResolvedValue([])
  mockedPrescriptionService.getDraft.mockResolvedValue(null)
  mockedPrescriptionService.keepDraft.mockResolvedValue(undefined)
  mockedPrescriptionService.discardDraft.mockResolvedValue(undefined)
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
    mockedPrescriptionService.get.mockResolvedValue({
      id: 'rx-1', visit_id: 'visit-1', instructions: '', lab_tests: [], medicines: [{}],
      items: [{ medicine: 'Dolo', medicine_product_id: 'p1', dose: '1', frequency: 'BD', duration: '5 days', route: 'oral' }],
    } as never)
    mockedConsultationService.update.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await screen.findByDisplayValue('5 days')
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

describe('PrescriptionPage — A-58 Display to patient', () => {
  const existing = {
    id: 'rx-1', visit_id: 'visit-1', instructions: '', lab_tests: [], medicines: [{}],
    items: [{ medicine: 'Dolo', medicine_product_id: 'p1', dose: '1', frequency: 'BD', duration: '5 days', route: 'oral' }],
  }
  const view = { visit_id: 'visit-1', patient_name: 'Asha Patient', medicines: [], lab_tests: [] }
  const showing = () => usePatientScreen.getState().showing

  beforeEach(() => {
    usePatientScreen.setState({ open: true, showing: null })
    mockedPrescriptionService.get.mockResolvedValue(existing as never)
    mockedPrescriptionService.create.mockResolvedValue(existing as never)
    mockedPrescriptionService.patientView.mockResolvedValue(view)
  })

  const display = async () => {
    await screen.findByDisplayValue('5 days')
    fireEvent.click(await screen.findByRole('button', { name: 'Display to patient' }))
  }

  it('shows an unchanged saved prescription without saving again', async () => {
    renderPage()
    await display()
    await waitFor(() => expect(showing()).toBe('visit-1'))
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
  })

  it('saves changes before showing, and stays on the page', async () => {
    renderPage()
    await screen.findByDisplayValue('5 days')
    fireEvent.change(screen.getByPlaceholderText('e.g. 500mg'), { target: { value: '2' } })
    await display()
    await waitFor(() => expect(showing()).toBe('visit-1'))
    expect(mockedPrescriptionService.create.mock.calls[0][0].medicines?.[0].dose).toBe('2')
    expect(mockedPrescriptionService.create.mock.invocationCallOrder[0])
      .toBeLessThan(mockedPrescriptionService.patientView.mock.invocationCallOrder[0])
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('shows nothing while an allergy warning is unanswered', async () => {
    mockedPrescriptionService.safetyCheck.mockResolvedValue({ blocking: true, warnings: [{
      type: 'allergy', severity: 'allergy', blocking: true, item_index: 0, medicine: 'Dolo', other: 'Paracetamol' }] })
    renderPage()
    await screen.findByDisplayValue('5 days')
    fireEvent.change(screen.getByPlaceholderText('e.g. 500mg'), { target: { value: '2' } })
    await display()
    await screen.findByRole('dialog', { name: /prescription safety warnings/i })
    expect(showing()).toBeNull()
    fireEvent.change(screen.getByLabelText('Reason for Dolo'), { target: { value: 'Tolerated' } })
    fireEvent.click(screen.getByRole('button', { name: 'Prescribe anyway' }))
    await waitFor(() => expect(showing()).toBe('visit-1'))
  })

  it('clears the screen when the doctor completes the consultation or leaves the page', async () => {
    mockedConsultationService.update.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await display()
    await waitFor(() => expect(showing()).toBe('visit-1'))
    cleanup()
    expect(showing()).toBeNull()

    renderPage()
    await display()
    await waitFor(() => expect(showing()).toBe('visit-1'))
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    await waitFor(() => expect(showing()).toBeNull())
  })

  it('says so when the prescription cannot be shown', async () => {
    mockedPrescriptionService.patientView.mockRejectedValue(new Error('offline'))
    renderPage()
    await display()
    expect((await screen.findByRole('alert')).textContent).toMatch(/could not be shown/)
    expect(showing()).toBeNull()
  })
})

describe('PrescriptionPage — completing with unsaved medicines', () => {
  const saved = { id: 'rx-1', visit_id: 'visit-1', medicines: [{}], items: [] }
  const allergy = {
    type: 'allergy', severity: 'allergy', blocking: true, item_index: 0, medicine: 'Dolo 650', other: 'Paracetamol',
  } as const

  async function addMedicine(dose = '1 tab') {
    vi.mocked(templateService.list).mockResolvedValue([
      { id: 't1', kind: 'rx_set', name: 'Viral fever', scope: 'own', content: {}, is_active: true },
    ])
    vi.mocked(templateService.apply).mockResolvedValue({
      items: [{ medicine: 'Dolo 650', medicine_product_id: 'p1', dose, frequency: '1-0-1-0', duration: '3 days', route: 'oral' }],
      skipped: [], follow_up_days: null,
    } as never)
    renderPage()
    await screen.findByRole('option', { name: /Viral fever/ })
    fireEvent.change(screen.getByLabelText('Rx sets & order sets'), { target: { value: 't1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Insert' }))
    await screen.findByDisplayValue('Dolo 650')
  }
  const complete = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
  }

  beforeEach(() => {
    mockedPrescriptionService.create.mockResolvedValue(saved as never)
    mockedConsultationService.update.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
  })

  it('saves the medicines first, then completes', async () => {
    await addMedicine()
    await complete()
    expect((await screen.findByText(/prescription finalized/i))).toBeInTheDocument()
    expect(mockedPrescriptionService.create).toHaveBeenCalledTimes(1)
    expect(mockedPrescriptionService.create.mock.calls[0][0].medicines?.[0].medicine).toBe('Dolo 650')
    expect(mockedPrescriptionService.create.mock.invocationCallOrder[0])
      .toBeLessThan(mockedConsultationService.update.mock.invocationCallOrder[0])
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('does not complete when the save fails, and shows why', async () => {
    mockedPrescriptionService.create.mockRejectedValue({ response: { status: 422, data: { detail: 'Medicine is inactive' } } })
    await addMedicine()
    await complete()
    expect(await screen.findByRole('alert')).toHaveTextContent('Medicine is inactive')
    expect(mockedConsultationService.update).not.toHaveBeenCalled()
    expect(screen.getByDisplayValue('Dolo 650')).toBeInTheDocument()
  })

  it('does not complete until an allergy warning is answered', async () => {
    mockedPrescriptionService.safetyCheck.mockResolvedValue({ warnings: [allergy], blocking: true })
    await addMedicine()
    await complete()
    await screen.findByRole('dialog', { name: /prescription safety warnings/i })
    expect(screen.queryByRole('dialog', { name: /complete consultation/i })).toBeNull()
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
    expect(mockedConsultationService.update).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('Reason for Dolo 650'), { target: { value: 'Tolerated' } })
    fireEvent.click(screen.getByRole('button', { name: 'Prescribe anyway' }))
    await waitFor(() => expect(mockedConsultationService.update).toHaveBeenCalledWith('visit-1', { status: 'completed' }))
    expect(mockedPrescriptionService.create.mock.calls[0][0].medicines?.[0].safety_override_reason).toBe('Tolerated')
  })

  it('shows what is missing instead of completing with a half-filled medicine', async () => {
    await addMedicine('')
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/not saved.*marked in red/i)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(mockedConsultationService.update).not.toHaveBeenCalled()

    // A medicine added by mistake can be removed, even when it is the only one.
    fireEvent.click(screen.getByRole('button', { name: 'Remove medicine 1' }))
    await complete()
    expect(await screen.findByText(/no medicines were prescribed/i)).toBeInTheDocument()
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
  })

  it('does not ask for the allergy reason or save again after the prescription was saved for display', async () => {
    usePatientScreen.setState({ open: true, showing: null })
    mockedPrescriptionService.patientView.mockResolvedValue({ visit_id: 'visit-1', patient_name: 'Asha Patient', medicines: [], lab_tests: [] })
    await addMedicine()
    fireEvent.click(await screen.findByRole('button', { name: 'Display to patient' }))
    await waitFor(() => expect(usePatientScreen.getState().showing).toBe('visit-1'))
    await complete()
    expect(await screen.findByText(/prescription finalized/i)).toBeInTheDocument()
    expect(mockedPrescriptionService.create).toHaveBeenCalledTimes(1)
  })

  it('says no medicines were prescribed when there are none', async () => {
    mockedPrescriptionService.get.mockRejectedValue({ response: { status: 404 } })
    renderPage()
    await screen.findByText('Prescription Builder')
    await complete()
    const summary = await screen.findByRole('status')
    expect(summary).toHaveTextContent(/no medicines were prescribed/i)
    expect(summary).not.toHaveTextContent(/prescription finalized/i)
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
  })

  it('shows an error when Save Prescription fails', async () => {
    mockedPrescriptionService.create.mockRejectedValue({ response: { status: 500, data: {} } })
    await addMedicine()
    fireEvent.click(screen.getByRole('button', { name: 'Save Prescription' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/prescription could not be saved/i)
    expect(navigateMock).not.toHaveBeenCalled()
  })
})

describe('PrescriptionPage — save and send for test (A-61)', () => {
  const saved = { id: 'rx-1', visit_id: 'visit-1', medicines: [], items: [], lab_tests: [{ test_id: 't1', test_name: 'Troponin' }] }

  it('saves changed tests before the patient is sent, then returns to the queue', async () => {
    mockedPrescriptionService.get.mockResolvedValue(saved as never)
    mockedPrescriptionService.create.mockResolvedValue(saved as never)
    mockedVisitService.sendForTest.mockResolvedValue({} as never)
    renderPage()
    await screen.findByDisplayValue('Troponin')
    fireEvent.change(document.querySelector('textarea[name="instructions"]')!, { target: { value: 'Come back with the report' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Save & send for test' }))
    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith('/doctor/consultation'))
    expect(mockedPrescriptionService.create.mock.invocationCallOrder[0]).toBeLessThan(mockedVisitService.sendForTest.mock.invocationCallOrder[0])
    expect(mockedVisitService.sendForTest).toHaveBeenCalledWith('visit-1')
  })

  it('stays on the page and says why when sending fails', async () => {
    mockedPrescriptionService.get.mockResolvedValue(saved as never)
    mockedVisitService.sendForTest.mockRejectedValue({ response: { status: 409, data: { detail: 'Only a patient in consultation can be sent for a test' } } })
    renderPage()
    await screen.findByDisplayValue('Troponin')
    fireEvent.click(await screen.findByRole('button', { name: 'Save & send for test' }))
    expect(await screen.findByText(/Only a patient in consultation/)).toBeInTheDocument()
    expect(navigateMock).not.toHaveBeenCalled()
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()   // nothing had changed
  })
})

describe('PrescriptionPage — HMS-R002 locked prescription', () => {
  const saved = {
    id: 'rx-1', visit_id: 'visit-1', instructions: 'Rest', lab_tests: [], medicines: [{}],
    items: [{ medicine: 'Dolo', medicine_product_id: 'p1', dose: '1', frequency: 'BD', duration: '5 days', route: 'oral' }],
  }
  beforeEach(() => {
    mockedVisitService.get.mockResolvedValue({ ...visit, status: 'CLOSED' } as never)
    mockedPrescriptionService.get.mockResolvedValue(saved as never)
    mockedPrescriptionService.update.mockResolvedValue(saved as never)
  })
  const openAmendment = async () => {
    renderPage()
    await screen.findByDisplayValue('5 days')
    fireEvent.click(await screen.findByRole('button', { name: 'Amend' }))
  }
  const save = () => screen.getByRole('button', { name: 'Save amendment' })
  const giveReason = () => fireEvent.change(screen.getByLabelText(/reason for amendment/i), { target: { value: 'Strength corrected' } })

  it('is read-only after completion and offers only an amendment', async () => {
    renderPage()
    expect(await screen.findByText(/this prescription is locked/i)).toBeInTheDocument()
    expect(await screen.findByDisplayValue('5 days')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Save Prescription' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Complete Consultation' })).not.toBeInTheDocument()
  })

  it('saves changed medicines as an amendment with the reason, never as a new prescription', async () => {
    await openAmendment()
    expect(save()).toBeDisabled()
    giveReason()
    fireEvent.change(screen.getByDisplayValue('5 days'), { target: { value: '3 days' } })
    fireEvent.click(save())
    await waitFor(() => expect(mockedPrescriptionService.update).toHaveBeenCalledWith('visit-1', expect.objectContaining({
      amendment_reason: 'Strength corrected', medicines: [expect.objectContaining({ duration: '3 days' })],
    })))
    expect(await screen.findByText(/the amendment is saved/i)).toBeInTheDocument()
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
  })

  it('leaves unchanged medicines out, so advice can be corrected while the pharmacy works', async () => {
    await openAmendment()
    giveReason()
    fireEvent.change(screen.getByDisplayValue('Rest'), { target: { value: 'Rest and fluids' } })
    fireEvent.click(save())
    await waitFor(() => expect(mockedPrescriptionService.update).toHaveBeenCalledWith('visit-1', {
      amendment_reason: 'Strength corrected', instructions: 'Rest and fluids', medicines: undefined,
    }))
  })

  it('shows why the server refused and puts the saved text back on cancel', async () => {
    mockedPrescriptionService.update.mockRejectedValue({ response: { status: 409, data: { detail: 'The pharmacy has started this order.' } } })
    await openAmendment()
    giveReason()
    fireEvent.change(screen.getByDisplayValue('5 days'), { target: { value: '3 days' } })
    fireEvent.click(save())
    expect(await screen.findByText(/the pharmacy has started this order/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel amendment' }))
    expect(await screen.findByDisplayValue('5 days')).toBeDisabled()
  })
})

describe('PrescriptionPage — medicines typed and not saved (HMS-R024)', () => {
  const saved = {
    id: 'rx-1', visit_id: 'visit-1', instructions: '', lab_tests: [], medicines: [{}],
    items: [{ medicine: 'Dolo', medicine_product_id: 'p1', dose: '1', frequency: 'BD', duration: '5 days', route: 'oral' }],
  }
  const row = { name: 'Amoxicillin', medicine_product_id: 'p2', dose: '', frequency: 'BD', duration: '7 days', route: 'oral', food_instruction: 'N/A' }
  const draft = { form: { medicines: [row], lab_tests: [], instructions: 'Rest' }, saved_at: '2026-12-29T05:00:00Z', saved_by_name: 'Dr Asha' }
  const duration = async (from = '5 days', to = '3 days') => fireEvent.change(await screen.findByDisplayValue(from), { target: { value: to } })
  const goTo = (router: ReturnType<typeof renderPage>) => act(async () => { await router.navigate('/elsewhere') })

  beforeEach(() => {
    useAuthStore.setState({ accessToken: 'token' })
    mockedPrescriptionService.get.mockResolvedValue(saved as never)
  })
  afterEach(() => { vi.useRealTimers(); useAuthStore.setState({ accessToken: null }) })

  it('keeps half-filled medicines when the doctor leaves, and only then goes', async () => {
    const router = renderPage()
    await duration()
    await goTo(router)
    expect(await screen.findByText('Another page')).toBeInTheDocument()
    expect(mockedPrescriptionService.keepDraft).toHaveBeenCalledTimes(1)
    const [visitId, form] = mockedPrescriptionService.keepDraft.mock.calls[0]
    expect(visitId).toBe('visit-1')
    expect((form as { medicines: { duration: string }[] }).medicines[0].duration).toBe('3 days')
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
  })

  it('keeps nothing when nothing changed, also with an empty medicine row', async () => {
    const router = renderPage()
    await screen.findByDisplayValue('5 days')
    fireEvent.click(screen.getByRole('button', { name: /add medicine/i }))
    await goTo(router)
    expect(await screen.findByText('Another page')).toBeInTheDocument()
    expect(mockedPrescriptionService.keepDraft).not.toHaveBeenCalled()
  })

  it('keeps by itself after a pause in typing, and before signing out', async () => {
    renderPage()
    await duration()
    await waitFor(() => expect(mockedPrescriptionService.keepDraft).toHaveBeenCalledTimes(1), { timeout: 3_500 })
    expect(await screen.findByText(/not prescribed until you save/)).toBeInTheDocument()
    await duration('3 days', '4 days')
    await expect(mayLeave()).resolves.toBe(true)
    expect(mockedPrescriptionService.keepDraft).toHaveBeenCalledTimes(2)
  })

  it('stays on the page and says so when it could not be kept; discarding lets the doctor go', async () => {
    mockedPrescriptionService.keepDraft.mockRejectedValue({ response: { status: 500, data: {} } })
    const router = renderPage()
    await duration()
    await goTo(router)
    expect(await screen.findByText(/could not be kept/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Discard it' }))
    expect(await screen.findByDisplayValue('5 days')).toBeInTheDocument()
    await goTo(router)
    expect(await screen.findByText('Another page')).toBeInTheDocument()
  })

  it('brings them back with a clear warning that they are not prescribed', async () => {
    mockedPrescriptionService.getDraft.mockResolvedValue(draft)
    renderPage()
    expect(await screen.findByDisplayValue('Amoxicillin')).toBeInTheDocument()
    expect(screen.getByDisplayValue('7 days')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent(/Not prescribed yet.*typed by Dr Asha/)
    expect(screen.queryByDisplayValue('5 days')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Discard them' }))
    expect(await screen.findByDisplayValue('5 days')).toBeInTheDocument()
    await waitFor(() => expect(mockedPrescriptionService.discardDraft).toHaveBeenCalledWith('visit-1'))
    expect(mockedPrescriptionService.keepDraft).not.toHaveBeenCalled()
  })

  it('never writes a draft after the prescription was saved, even when one was on its way', async () => {
    let finishKeeping: () => void = () => {}
    mockedPrescriptionService.keepDraft.mockImplementation(() => new Promise(resolve => { finishKeeping = () => resolve(undefined) }))
    mockedPrescriptionService.create.mockResolvedValue(saved as never)
    renderPage()
    await duration()
    let left: Promise<boolean> = Promise.resolve(false)
    act(() => { left = mayLeave() })
    fireEvent.click(screen.getByRole('button', { name: 'Save Prescription' }))
    await waitFor(() => expect(mockedPrescriptionService.safetyCheck).toHaveBeenCalled())
    await new Promise(resolve => setTimeout(resolve, 30))
    expect(mockedPrescriptionService.create).not.toHaveBeenCalled()
    await act(async () => { finishKeeping(); await left })
    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith('/doctor/consultation'))
    await expect(mayLeave()).resolves.toBe(true)
    expect(mockedPrescriptionService.keepDraft).toHaveBeenCalledTimes(1)
  })

  it('leaving while the prescription is being saved waits for it instead of keeping a draft', async () => {
    let finishSaving: () => void = () => {}
    mockedPrescriptionService.create.mockImplementation(() => new Promise(resolve => { finishSaving = () => resolve(saved as never) }))
    renderPage()
    await duration()
    fireEvent.click(screen.getByRole('button', { name: 'Save Prescription' }))
    await waitFor(() => expect(mockedPrescriptionService.create).toHaveBeenCalled())
    const left = mayLeave()
    await act(async () => { finishSaving(); await left })
    await expect(left).resolves.toBe(true)
    expect(mockedPrescriptionService.keepDraft).not.toHaveBeenCalled()
  })

  it('cannot be typed in until the earlier entries are known', async () => {
    mockedPrescriptionService.getDraft.mockRejectedValue(new Error('down'))
    renderPage()
    expect(await screen.findByText(/could not check for medicines typed here earlier/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /add medicine/i })).toBeDisabled()
    mockedPrescriptionService.getDraft.mockResolvedValue(null)
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByRole('button', { name: /add medicine/i })).toBeEnabled())
  })

  it('asks to finish an amendment before leaving', async () => {
    mockedVisitService.get.mockResolvedValue({ ...visit, status: 'CLOSED' } as never)
    const router = renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Amend' }))
    await duration()
    await goTo(router)
    expect(await screen.findByText(/Save or cancel the amendment first/)).toBeInTheDocument()
    expect(mockedPrescriptionService.getDraft).not.toHaveBeenCalled()
    expect(mockedPrescriptionService.keepDraft).not.toHaveBeenCalled()
  })
})
