import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ConsultationPage from './ConsultationPage'
import { visitService, vitalsService, consultationService, type ConsultationCreate } from '@/services/visitService'
import { patientService } from '@/services/patientService'
import { patientClinicalService } from '@/services/patientClinicalService'
import { masterDataService } from '@/services/masterDataService'
import { patientPictureService } from '@/services/patientPictureService'
import { usePatientScreen } from '@/features/patient-screen/patientScreenStore'
import type { Visit } from '@/types/common'

const navigateMock = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => navigateMock }
})
vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/visitService', () => ({
  visitService: { list: vi.fn(), updateStatus: vi.fn() },
  vitalsService: { get: vi.fn() },
  consultationService: { create: vi.fn(), update: vi.fn(), get: vi.fn(), versions: vi.fn() },
}))
vi.mock('@/services/patientService', () => ({
  patientService: { getHistory: vi.fn() },
}))
vi.mock('@/services/patientClinicalService', () => ({
  patientClinicalService: { getPatientScreen: vi.fn(), banner: vi.fn(), addAllergy: vi.fn(), bookFollowUp: vi.fn() },
}))
vi.mock('@/hooks/useTenantBranding', () => ({ useTenantBranding: () => ({ hospitalName: 'Test', logoUrl: null }) }))
vi.mock('@/components/shared/ReferralPanel', () => ({ default: () => null }))
vi.mock('@/features/certificates/CertificatesPanel', () => ({ default: () => null }))
vi.mock('@/services/patientPictureService', () => ({
  patientPictureService: { list: vi.fn().mockResolvedValue([]), image: vi.fn(), suggest: vi.fn() },
}))
vi.mock('@/services/masterDataService', () => ({
  masterDataService: { searchIcd10: vi.fn() },
}))

const mockedVisitService = vi.mocked(visitService)
const mockedVitalsService = vi.mocked(vitalsService)
const mockedConsultationService = vi.mocked(consultationService)
const mockedPatientService = vi.mocked(patientService)

const visit = {
  id: 'visit-1',
  patient_id: 'patient-1',
  doctor_id: 'doctor-1',
  status: 'WAITING_FOR_DOCTOR',
  created_at: '2026-09-07T08:00:00Z',
  patient_name: 'Asha Patient',
  token_no: 12,
}

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ConsultationPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function callInAndFillChiefComplaint(complaint = 'Fever and cough') {
  await screen.findByText('Asha Patient')
  fireEvent.click(screen.getByRole('button', { name: /call in/i }))
  await screen.findByPlaceholderText(/what brings the patient in today/i)
  fireEvent.change(screen.getByPlaceholderText(/what brings the patient in today/i), { target: { value: complaint } })
}

beforeEach(() => {
  vi.clearAllMocks()
  navigateMock.mockClear()
  mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
    Promise.resolve(status === 'vitals_done' ? [visit as unknown as Visit] : []),
  )
  mockedVisitService.updateStatus.mockResolvedValue({ ...visit, status: 'IN_CONSULTATION' } as never)
  mockedVitalsService.get.mockResolvedValue(null as never)
  mockedConsultationService.get.mockResolvedValue(null as never)
  mockedPatientService.getHistory.mockResolvedValue([])
  vi.mocked(patientClinicalService.banner).mockResolvedValue({ patient_id: 'p', allergies: [], alerts: [] })
  vi.mocked(masterDataService.searchIcd10).mockResolvedValue([])
  vi.mocked(patientClinicalService.getPatientScreen).mockResolvedValue({ enabled: false })
  mockedConsultationService.versions.mockResolvedValue([])
})
afterEach(cleanup)

describe('ConsultationPage — PF-1 completion workflow', () => {
  it('Save Draft does not complete the consultation', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: /save & write prescription/i }))
    await waitFor(() => expect(mockedConsultationService.create).toHaveBeenCalled())
    const payload = mockedConsultationService.create.mock.calls[0][0] as unknown as ConsultationCreate
    expect(payload.status).toBeUndefined()
    expect(navigateMock).toHaveBeenCalledWith('/doctor/prescription/visit-1')
  })

  it('Complete Consultation sends status: "completed"', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /yes, complete consultation/i }))
    await waitFor(() => expect(mockedConsultationService.create).toHaveBeenCalled())
    const payload = mockedConsultationService.create.mock.calls[0][0] as unknown as ConsultationCreate
    expect(payload.status).toBe('completed')
  })

  it('completion confirmation can be cancelled without submitting', async () => {
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: /cancel/i }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(mockedConsultationService.create).not.toHaveBeenCalled()
  })

  it('prevents double submission of Complete Consultation', async () => {
    let resolveCreate: (value: Awaited<ReturnType<typeof consultationService.create>>) => void = () => {}
    mockedConsultationService.create.mockImplementation(() => new Promise(resolve => { resolveCreate = resolve }))
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    const confirmButton = await screen.findByRole('button', { name: /yes, complete consultation/i })
    fireEvent.click(confirmButton)
    await waitFor(() => expect(confirmButton).toBeDisabled())
    fireEvent.click(confirmButton)
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(1)
    resolveCreate({ id: 'c1', visit_id: 'visit-1', status: 'completed', created_at: '2026-09-07T08:00:00Z' })
  })

  it('remains on the page and shows backend message on validation failure', async () => {
    mockedConsultationService.create.mockRejectedValue({
      response: { status: 422, data: { detail: 'Consultation must be finalized before completion' } },
    })
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Consultation must be finalized before completion')
    expect(navigateMock).not.toHaveBeenCalled()
  })

  it('completes a consultation with no prescription via ConsultationPage', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await callInAndFillChiefComplaint('No medicines needed today')
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    expect(await screen.findByRole('heading', { name: /consultation completed/i })).toBeInTheDocument()
    expect(screen.getByText(/opd visit closed/i)).toBeInTheDocument()
  })

  it('success copy does not falsely claim electronic delivery', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    const summary = await screen.findByRole('status')
    expect(summary.textContent).not.toMatch(/e-prescription sent|prescription delivered/i)
    expect(summary.textContent).toMatch(/document generation pending/i)
  })

  it('navigates back to the Doctor queue after successful completion', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    await screen.findByRole('heading', { name: /consultation completed/i })
    fireEvent.click(screen.getByRole('button', { name: /back to doctor queue/i }))
    await waitFor(() => expect(screen.queryByRole('heading', { name: /consultation completed/i })).not.toBeInTheDocument())
  })
})

describe('ConsultationPage — A-49 abnormal vitals', () => {
  it('marks the patient in the doctor queue and in the consultation header', async () => {
    const flag = { field: 'spo2', label: 'SpO2', value: 88, unit: '%', direction: 'low' as const, limit: 92, text: 'SpO2 88 %, below 92' }
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve(status === 'vitals_done' ? [{ ...visit, vital_flags: [flag] } as unknown as Visit] : []))
    mockedVitalsService.get.mockResolvedValue({ id: 'vt1', visit_id: 'visit-1', recorded_at: '2026-12-14T08:00:00Z', flags: [flag] } as never)
    renderPage()
    expect(await screen.findByRole('img', { name: 'Abnormal vitals: SpO2 88 %, below 92' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    expect(await screen.findByRole('alert', { name: 'Abnormal vitals' })).toHaveTextContent('SpO2 88 % (below 92)')
  })
})

describe('ConsultationPage — resuming a saved consultation', () => {
  it('keeps the form locked until the saved consultation has loaded', async () => {
    const savedVisit = { ...visit, id: 'visit-5', status: 'IN_CONSULTATION', patient_name: 'Meena Saved' }
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve(status === 'in_consultation' ? [savedVisit as unknown as Visit] : []))
    let resolveGet: (value: unknown) => void = () => {}
    mockedConsultationService.get.mockImplementation(() => new Promise(resolve => { resolveGet = resolve }) as never)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /meena saved/i }))

    // Clicking Complete or Add diagnosis on a half-loaded form would fail validation or lose the
    // rows when the saved values arrive, so the form stays disabled while it loads.
    const complaint = await screen.findByPlaceholderText(/what brings the patient in today/i)
    expect(complaint).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Complete Consultation' })).toBeDisabled()

    resolveGet({ id: 'c5', visit_id: 'visit-5', status: 'draft', chief_complaint: 'Headache', created_at: '2026-12-14T08:00:00Z' })
    await waitFor(() => expect(complaint).not.toBeDisabled())
    expect(complaint).toHaveValue('Headache')
    expect(screen.getByRole('button', { name: 'Complete Consultation' })).not.toBeDisabled()
  })
})

describe('ConsultationPage — A-47 advice, diagnosis and amendments', () => {
  const completedVisit = { ...visit, id: 'visit-9', status: 'closed', patient_name: 'Ravi Closed', created_at: new Date().toISOString() }
  const completed = {
    id: 'c9', visit_id: 'visit-9', status: 'completed', chief_complaint: 'Fever 4 days', examination: 'Temp 101F',
    diagnosis_icd10: [{ code: 'A01.0', description: 'Typhoid fever', master_id: 'icd-1', free_text: false }],
    advice: 'Oral fluids', created_at: '2026-12-14T08:00:00Z',
  }

  function withCompletedVisit() {
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve(status === 'closed' ? [completedVisit as unknown as Visit] : []))
    mockedConsultationService.get.mockResolvedValue(completed as never)
  }

  async function openCompleted() {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /completed today/i }))
    fireEvent.click(await screen.findByRole('button', { name: /ravi closed/i }))
    await screen.findByText(/changes are saved as an amendment/i)
  }

  it('sends advice with the consultation', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
    renderPage()
    await callInAndFillChiefComplaint()
    fireEvent.change(screen.getByPlaceholderText(/diet, rest, warning signs/i), { target: { value: 'Rest for 3 days' } })
    fireEvent.click(screen.getByRole('button', { name: /save & write prescription/i }))
    await waitFor(() => expect(mockedConsultationService.create).toHaveBeenCalled())
    const payload = mockedConsultationService.create.mock.calls[0][0] as unknown as ConsultationCreate
    expect(payload.advice).toBe('Rest for 3 days')
    expect(payload.provisional_diagnosis_icd10).toBeUndefined()
  })

  it('opens a completed consultation read-only and amends it only with a reason', async () => {
    withCompletedVisit()
    mockedConsultationService.update.mockResolvedValue({ ...completed, status: 'amended', advice: 'Oral fluids, watch for bleeding' } as never)
    await openCompleted()
    const advice = screen.getByPlaceholderText(/diet, rest, warning signs/i)
    expect(advice).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Complete Consultation' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Amend' }))
    expect(advice).not.toBeDisabled()
    fireEvent.change(advice, { target: { value: 'Oral fluids, watch for bleeding' } })
    const save = screen.getByRole('button', { name: 'Save amendment' })
    expect(save).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/reason for amendment/i), { target: { value: 'Dengue NS1 positive' } })
    fireEvent.click(save)

    await waitFor(() => expect(mockedConsultationService.update).toHaveBeenCalled())
    const [visitId, payload] = mockedConsultationService.update.mock.calls[0] as unknown as [string, ConsultationCreate]
    expect(visitId).toBe('visit-9')
    expect(payload).toMatchObject({ status: 'amended', amendment_reason: 'Dengue NS1 positive', advice: 'Oral fluids, watch for bleeding' })
    expect(payload.diagnosis_icd10).toEqual([{ code: 'A01.0', description: 'Typhoid fever', master_id: 'icd-1', free_text: false }])
    expect(await screen.findByText('Amended')).toBeInTheDocument()
    expect(screen.getByPlaceholderText(/diet, rest, warning signs/i)).toBeDisabled()
  })

  it('shows the version history with authors, reasons and the earlier text', async () => {
    withCompletedVisit()
    mockedConsultationService.versions.mockResolvedValue([
      { version: 1, snapshot: { chief_complaint: 'Fever 4 days', diagnosis_icd10: [{ code: 'A01.0', description: 'Typhoid fever' }] },
        created_by_name: 'Dr Original', created_at: '2026-12-14T08:00:00Z' },
      { version: 2, snapshot: { chief_complaint: 'Fever 4 days', diagnosis_icd10: [{ code: 'A90', description: 'Dengue fever' }] },
        reason: 'Dengue NS1 positive', created_by_name: 'Dr Original', created_at: '2026-12-14T09:00:00Z' },
    ])
    await openCompleted()
    const history = await screen.findByRole('region', { name: /version history/i })
    expect(within(history).getByText(/version 1/i).closest('button')).toHaveTextContent(/completed by dr original/i)
    expect(within(history).getByText(/reason: dengue ns1 positive/i)).toBeInTheDocument()
    fireEvent.click(within(history).getByText(/version 1/i))
    expect(within(history).getByText('A01.0 Typhoid fever')).toBeInTheDocument()
  })
})

describe('ConsultationPage — A-58 patient screen', () => {
  const startedAt = '2026-09-07T08:30:00Z'
  beforeEach(() => {
    usePatientScreen.setState({ open: true, showing: null, patient: null, roomOff: false })
    mockedVisitService.updateStatus.mockResolvedValue(
      { ...visit, status: 'IN_CONSULTATION', consultation_started_at: startedAt } as never)
  })
  const onScreen = () => usePatientScreen.getState().patient

  it('Call In shows the name and start time; completing the consultation removes them', async () => {
    vi.mocked(patientClinicalService.getPatientScreen).mockResolvedValue({ enabled: true })
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed' } as never)
    renderPage()
    await screen.findByRole('region', { name: 'Patient screen' })
    await callInAndFillChiefComplaint()
    expect(onScreen()).toEqual({ visit_id: 'visit-1', name: 'Asha Patient', entered_at: startedAt })

    fireEvent.click(screen.getByRole('button', { name: 'Hide name' }))
    expect(onScreen()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show name and timer' }))
    expect(onScreen()?.name).toBe('Asha Patient')

    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    fireEvent.click(await screen.findByRole('button', { name: /yes, complete consultation/i }))
    await waitFor(() => expect(onScreen()).toBeNull())
  })

  it('shows nothing when the hospital has not turned it on', async () => {
    renderPage()
    await callInAndFillChiefComplaint()
    expect(screen.queryByRole('region', { name: 'Patient screen' })).toBeNull()
    expect(onScreen()).toBeNull()
  })

  it('a room can turn it off and on again on its own computer', async () => {
    vi.mocked(patientClinicalService.getPatientScreen).mockResolvedValue({ enabled: true })
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off for this room' }))
    expect(localStorage.getItem('hms-patient-screen-off')).toBe('true')
    await callInAndFillChiefComplaint()
    expect(onScreen()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Turn on for this room' }))
    expect(screen.getByRole('button', { name: 'Turn off for this room' })).toBeTruthy()
  })

  it('sends the local model the notes from the form, without the patient', async () => {
    vi.mocked(patientClinicalService.getPatientScreen).mockResolvedValue({ enabled: true, suggest_from_notes: true })
    vi.mocked(patientPictureService.suggest).mockResolvedValue({ id: 's1', status: 'done', pictures: [] })
    renderPage()
    await callInAndFillChiefComplaint('Ear ache')
    fireEvent.click(await screen.findByRole('button', { name: 'Suggest from the notes' }))
    await waitFor(() => expect(patientPictureService.suggest).toHaveBeenCalledWith('Chief complaint: Ear ache'))
  })
})
