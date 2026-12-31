import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryRouter, RouterProvider, type MemoryRouterProps } from 'react-router-dom'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ConsultationPage from './ConsultationPage'
import { visitService, vitalsService, consultationService, type ConsultationCreate } from '@/services/visitService'
import { patientService } from '@/services/patientService'
import { patientClinicalService } from '@/services/patientClinicalService'
import { masterDataService } from '@/services/masterDataService'
import { patientPictureService } from '@/services/patientPictureService'
import { usePatientScreen } from '@/features/patient-screen/patientScreenStore'
import { consultationLayoutService } from '@/services/consultationLayoutService'
import { mayLeave } from '@/lib/leaveGuard'
import { useAuthStore } from '@/features/auth/authStore'
import type { Visit } from '@/types/common'
import { useWebSocket } from '@/hooks/useWebSocket'

type InitialEntry = NonNullable<MemoryRouterProps['initialEntries']>[number]
const navigateMock = vi.fn()

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom')
  return { ...actual, useNavigate: () => navigateMock }
})
vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/visitService', () => ({
  visitService: { list: vi.fn(), updateStatus: vi.fn(), sendForTest: vi.fn(), callBackIn: vi.fn() },
  vitalsService: { get: vi.fn(), skipAllowed: vi.fn().mockResolvedValue(false), skip: vi.fn() },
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
vi.mock('@/services/opinionService', () => ({
  opinionService: { forVisit: vi.fn().mockResolvedValue([]), incoming: vi.fn().mockResolvedValue([]), mine: vi.fn().mockResolvedValue([]) },
}))
vi.mock('@/features/certificates/CertificatesPanel', () => ({ default: () => null }))
vi.mock('@/services/patientPictureService', () => ({
  patientPictureService: { list: vi.fn().mockResolvedValue([]), image: vi.fn(), suggest: vi.fn() },
}))
vi.mock('@/services/consultationLayoutService', () => ({ consultationLayoutService: { get: vi.fn(), set: vi.fn() } }))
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

function renderPage(initialEntries: InitialEntry[] = ['/']) {
  const router = createMemoryRouter([
    { path: '/doctor/lab-results', element: <h1>Lab results page</h1> },
    { path: '*', element: <ConsultationPage /> },
  ], { initialEntries })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return router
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
    Promise.resolve(status?.includes('WAITING_FOR_DOCTOR') ? [visit as unknown as Visit] : []),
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
      Promise.resolve(status?.includes('WAITING_FOR_DOCTOR') ? [{ ...visit, vital_flags: [flag] } as unknown as Visit] : []))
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
      Promise.resolve(status?.includes('IN_CONSULTATION') ? [savedVisit as unknown as Visit] : []))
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
  const completedVisit = { ...visit, id: 'visit-9', status: 'CLOSED', patient_name: 'Ravi Closed', created_at: new Date().toISOString() }
  const completed = {
    id: 'c9', visit_id: 'visit-9', status: 'completed', chief_complaint: 'Fever 4 days', examination: 'Temp 101F',
    diagnosis_icd10: [{ code: 'A01.0', description: 'Typhoid fever', master_id: 'icd-1', free_text: false }],
    advice: 'Oral fluids', created_at: '2026-12-14T08:00:00Z',
  }

  function withCompletedVisit() {
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve(status?.includes('CLOSED') ? [completedVisit as unknown as Visit] : []))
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

describe('ConsultationPage — switching between patients', () => {
  const asha = { ...visit, id: 'visit-asha', patient_id: 'patient-asha', status: 'IN_CONSULTATION', patient_name: 'Asha Saved' }
  const ravi = { ...visit, id: 'visit-ravi', patient_id: 'patient-ravi', patient_name: 'Ravi Waiting' }
  const ashaNotes = {
    id: 'c-asha', visit_id: 'visit-asha', status: 'draft', chief_complaint: 'Chest pain since morning',
    history: 'Smoker', examination: 'BP high', notes: 'Review ECG', advice: 'Rest', follow_up_date: '2026-12-30',
    diagnosis_icd10: [{ code: 'I20', description: 'Angina', master_id: 'icd-1', free_text: false }],
    created_at: '2026-12-14T08:00:00Z',
  }
  const complaint = () => screen.getByPlaceholderText(/what brings the patient in today/i)

  function expectBlankForm() {
    expect(complaint()).toHaveValue('')
    expect(screen.getByPlaceholderText(/onset, duration/i)).toHaveValue('')
    expect(screen.getByPlaceholderText(/physical examination/i)).toHaveValue('')
    expect(screen.getByPlaceholderText(/diet, rest, warning signs/i)).toHaveValue('')
    expect(screen.getByPlaceholderText(/additional notes/i)).toHaveValue('')
    expect(screen.queryByPlaceholderText(/search icd-10/i)).toBeNull()
  }

  beforeEach(() => {
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve((status?.includes('WAITING_FOR_DOCTOR') ? [ravi, asha] : []) as unknown as Visit[]))
    mockedVisitService.updateStatus.mockResolvedValue({ ...ravi, status: 'IN_CONSULTATION' } as never)
    mockedConsultationService.get.mockResolvedValue(ashaNotes as never)
  })

  it('calling in the next patient opens a blank form after a saved consultation was open', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /asha saved/i }))
    await waitFor(() => expect(complaint()).toHaveValue('Chest pain since morning'))

    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    await screen.findByRole('heading', { name: 'Consultation — Ravi Waiting' })
    expectBlankForm()
  })

  it('a slow load of the previous patient never fills the next patient\'s form', async () => {
    let resolveAsha: (value: unknown) => void = () => {}
    mockedConsultationService.get.mockImplementation(() => new Promise(resolve => { resolveAsha = resolve }) as never)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /asha saved/i }))
    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    await screen.findByRole('heading', { name: 'Consultation — Ravi Waiting' })
    resolveAsha(ashaNotes)
    await waitFor(() => expect(complaint()).not.toBeDisabled())
    await new Promise(resolve => setTimeout(resolve, 0))
    expectBlankForm()
  })

  it('returning from the prescription page resumes that patient once, not again when the lists refresh', async () => {
    let visitsNow = [ravi, asha]
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve((status?.includes('WAITING_FOR_DOCTOR') ? visitsNow : []) as unknown as Visit[]))
    mockedVisitService.updateStatus.mockImplementation(async () => {
      visitsNow = [asha, { ...ravi, status: 'IN_CONSULTATION' }]
      return { ...ravi, status: 'IN_CONSULTATION' } as never
    })
    renderPage([{ pathname: '/', state: { resumeVisitId: 'visit-asha' } }])
    await waitFor(() => expect(complaint()).toHaveValue('Chest pain since morning'))

    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    await screen.findByRole('button', { name: /ravi waiting.*in consultation/i })
    expect(screen.getByRole('heading', { name: 'Consultation — Ravi Waiting' })).toBeInTheDocument()

    // Clicking the patient who is already open must not reload over what the doctor has typed.
    fireEvent.change(complaint(), { target: { value: 'Knee pain' } })
    fireEvent.click(screen.getByRole('button', { name: /ravi waiting.*in consultation/i }))
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(complaint()).toHaveValue('Knee pain')
  })
})

describe('ConsultationPage — requests (HMS-R005)', () => {
  it('asks once for the waiting and called-in patients and once for the finished ones', async () => {
    renderPage()
    await screen.findByRole('button', { name: /call in/i })
    const asked = mockedVisitService.list.mock.calls.map(([params]) => params?.status)
    expect(asked.sort()).toEqual(['CONSULTATION_COMPLETED,CLOSED', 'WAITING_FOR_DOCTOR,IN_CONSULTATION', 'WAITING_FOR_NURSE,IN_PRE_VITAL'])
  })
})

describe('ConsultationPage — a patient sent on without vitals (HMS-R045)', () => {
  it('says so in the list and on the chart, and shows the vitals when the nurse takes them later', async () => {
    const vitals_skip = { at: '2026-12-31T04:30:00Z', by_name: 'Nurse One', reason: 'URGENT', note: null, taken_later: false }
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve(status?.includes('WAITING_FOR_DOCTOR') ? [{ ...visit, vitals_skip } as unknown as Visit] : []))
    renderPage()
    expect(await screen.findByText('No vitals')).toBeInTheDocument()
    await callInAndFillChiefComplaint('Chest pain')
    expect(screen.getByText('Vitals not taken')).toBeInTheDocument()

    mockedVitalsService.get.mockResolvedValue({ id: 'x', visit_id: 'visit-1', status: 'completed', pulse: 104 } as never)
    const live = vi.mocked(useWebSocket).mock.calls.filter(([channel]) => channel === 'visit:update')
    const tell = (id: string) => act(async () => { live.forEach(([, handler]) => handler({ event: 'vitals_recorded', visit_id: id })) })
    await tell('visit-2')
    expect(screen.getByText('Vitals not taken')).toBeInTheDocument()
    await tell('visit-1')
    expect(await screen.findByText('Vitals were taken later')).toBeInTheDocument()
    expect(screen.getByText('104')).toBeInTheDocument()
    expect(screen.getByPlaceholderText(/what brings the patient in today/i)).toHaveValue('Chest pain')
  })
})

describe('ConsultationPage — Call In', () => {
  it('sends the status the server accepts', async () => {
    renderPage()
    await callInAndFillChiefComplaint()
    expect(mockedVisitService.updateStatus).toHaveBeenCalledWith('visit-1', 'IN_CONSULTATION')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('tells the doctor when the call-in was rejected, and still opens the form', async () => {
    mockedVisitService.updateStatus.mockRejectedValue({ response: { status: 400, data: { detail: 'Invalid visit transition' } } })
    renderPage()
    await callInAndFillChiefComplaint()
    expect(await screen.findByRole('alert')).toHaveTextContent(/asha patient.*was not registered.*invalid visit transition/i)
  })

  it('shows who has not paid, and opens nothing when the department asks for payment first (HMS-R043)', async () => {
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
      Promise.resolve((status?.includes('WAITING_FOR_DOCTOR') ? [{ ...visit, payment_notice: 'block' }] : []) as Visit[]))
    mockedVisitService.updateStatus.mockRejectedValue({ response: { status: 402, data: { detail: 'The bill of this visit is not paid yet.' } } })
    renderPage()
    expect(await screen.findByText('Not paid: send to billing')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Asha Patient was not called in. The bill of this visit is not paid yet.')
    expect(screen.queryByRole('button', { name: 'Complete Consultation' })).toBeNull()
  })
})

describe('ConsultationPage — missing chief complaint', () => {
  it('says the field is required instead of doing nothing', async () => {
    renderPage()
    await callInAndFillChiefComplaint('')
    fireEvent.click(screen.getByRole('button', { name: 'Complete Consultation' }))
    expect(await screen.findByText('Required')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('ConsultationPage — waiting for test (A-61)', () => {
  const away = (id: string, name: string, back: boolean) => ({
    ...visit, id, patient_name: name, status: 'IN_CONSULTATION',
    test_wait: { sent_at: new Date(Date.now() - 12 * 60_000).toISOString(), note: null, tests: [{ name: 'ECG', done: back }], back },
  })
  const listAway = (...visits: unknown[]) => mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) =>
    Promise.resolve((status?.includes('IN_CONSULTATION') ? visits : []) as Visit[]))

  it('saves unfinished notes, sends the patient and frees the form for the next one', async () => {
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
    mockedVisitService.sendForTest.mockResolvedValue({} as never)
    renderPage()
    await screen.findByText('Asha Patient')
    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    // No chief complaint yet: only the history is written.
    fireEvent.change(await screen.findByPlaceholderText(/onset, duration/i), { target: { value: 'Chest pain for 2 hours' } })
    fireEvent.change(screen.getByLabelText('Test name or remark'), { target: { value: 'ECG' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send for test' }))
    expect(await screen.findByText(/Asha Patient is waiting for a test/)).toBeInTheDocument()
    expect(mockedConsultationService.create.mock.calls[0][0]).toMatchObject({ visit_id: 'visit-1', history: 'Chest pain for 2 hours' })
    expect(mockedConsultationService.create.mock.calls[0][0].status).toBeUndefined()
    expect(mockedVisitService.sendForTest).toHaveBeenCalledWith('visit-1', 'ECG')
    expect(mockedConsultationService.create.mock.invocationCallOrder[0]).toBeLessThan(mockedVisitService.sendForTest.mock.invocationCallOrder[0])
  })

  it('does not send when the notes cannot be saved, and a retry after a failed send does not create them twice', async () => {
    mockedConsultationService.create.mockRejectedValueOnce({ response: { status: 500, data: { detail: 'Not saved' } } })
    renderPage()
    await callInAndFillChiefComplaint()
    const send = screen.getByRole('button', { name: 'Send for test' })
    fireEvent.click(send)
    expect(await screen.findByText(/Not saved/)).toBeInTheDocument()
    expect(mockedVisitService.sendForTest).not.toHaveBeenCalled()
    expect(screen.getByPlaceholderText(/what brings the patient in today/i)).toHaveValue('Fever and cough')

    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
    mockedVisitService.sendForTest.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Not possible' } } })
    fireEvent.click(send)
    expect(await screen.findByText(/Not possible/)).toBeInTheDocument()
    mockedVisitService.sendForTest.mockResolvedValue({} as never)
    fireEvent.click(send)
    expect(await screen.findByText(/is waiting for a test/)).toBeInTheDocument()
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(2)
    expect(mockedConsultationService.update).toHaveBeenCalledTimes(1)
  })

  it('lists patients who are back first, apart from patients in the room, and calls one back in with the saved notes', async () => {
    listAway(away('v-away', 'Still Away', false), away('v-back', 'Now Back', true),
      { ...visit, id: 'v-room', patient_name: 'In Room', status: 'IN_CONSULTATION' })
    mockedVisitService.callBackIn.mockResolvedValue(undefined)
    mockedConsultationService.get.mockResolvedValue({ id: 'c1', visit_id: 'v-back', status: 'draft', chief_complaint: 'Chest pain' } as never)
    renderPage()
    const list = await screen.findByRole('region', { name: 'Waiting for test' })
    const rows = within(list).getAllByRole('listitem')
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent(/Now Back.*Back.*ECG: finished/)
    expect(rows[1]).toHaveTextContent(/Still Away.*ECG: pending.*Sent 12 min ago/)
    expect(list).not.toHaveTextContent('In Room')

    fireEvent.click(within(rows[0]).getByRole('button', { name: 'Call back in' }))
    await waitFor(() => expect(screen.getByPlaceholderText(/what brings the patient in today/i)).toHaveValue('Chest pain'))
    expect(mockedVisitService.callBackIn).toHaveBeenCalledWith('v-back')
  })
})

describe('ConsultationPage — typed notes are kept when switching patients (A-62)', () => {
  const second = { ...visit, id: 'visit-2', patient_name: 'Ravi Patient', token_no: 13 }
  const inRoom = { ...visit, id: 'visit-3', patient_name: 'Meena Patient', status: 'IN_CONSULTATION', token_no: 14 }
  const complaint = () => screen.getByPlaceholderText(/what brings the patient in today/i)
  const callInRow = (name: string) => fireEvent.click(within(screen.getByText(name).closest('div.px-4') as HTMLElement).getByRole('button', { name: /call in/i }))
  const openFirst = async () => {
    await screen.findByText('Ravi Patient')
    callInRow('Asha Patient')
    await screen.findByRole('heading', { name: /Consultation — Asha Patient/ })
    await waitFor(() => expect(screen.getByRole('group', { name: 'Patient lists' })).toBeEnabled())
  }

  beforeEach(() => {
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) => Promise.resolve(
      (status?.includes('WAITING_FOR_DOCTOR') ? [visit, second, inRoom] : []) as unknown as Visit[]))
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
  })

  it('saves unfinished notes as a draft before the next patient is called in', async () => {
    renderPage()
    await openFirst()
    fireEvent.change(screen.getByPlaceholderText(/onset, duration/i), { target: { value: 'Chest pain' } })
    callInRow('Ravi Patient')
    await screen.findByRole('heading', { name: /Consultation — Ravi Patient/ })
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(1)
    const payload = mockedConsultationService.create.mock.calls[0][0]
    expect(payload).toMatchObject({ visit_id: 'visit-1', history: 'Chest pain' })
    expect(payload.status).toBeUndefined()
    expect(mockedConsultationService.create.mock.invocationCallOrder[0]).toBeLessThan(mockedVisitService.updateStatus.mock.invocationCallOrder[1])
    expect(screen.getByPlaceholderText(/onset, duration/i)).toHaveValue('')
    expect(screen.getByText("Asha Patient's notes were saved.")).toBeInTheDocument()
  })

  it('updates a saved consultation when another patient is opened, and only if something changed', async () => {
    mockedConsultationService.get.mockImplementation((id: string) => Promise.resolve({ id: `c-${id}`, visit_id: id, status: 'draft', chief_complaint: `Saved ${id}` } as never))
    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) => Promise.resolve(
      (status?.includes('IN_CONSULTATION') ? [inRoom, { ...inRoom, id: 'visit-4', patient_name: 'Kiran Patient' }] : []) as unknown as Visit[]))
    renderPage()
    fireEvent.click(await screen.findByText('Meena Patient'))
    await waitFor(() => expect(complaint()).toHaveValue('Saved visit-3'))
    fireEvent.click(screen.getByText('Kiran Patient'))
    await waitFor(() => expect(complaint()).toHaveValue('Saved visit-4'))
    expect(mockedConsultationService.update).not.toHaveBeenCalled()

    fireEvent.change(complaint(), { target: { value: 'Changed' } })
    fireEvent.click(screen.getByText('Meena Patient'))
    await waitFor(() => expect(complaint()).toHaveValue('Saved visit-3'))
    expect(mockedConsultationService.update).toHaveBeenCalledTimes(1)
    expect(mockedConsultationService.update).toHaveBeenCalledWith('visit-4', expect.objectContaining({ chief_complaint: 'Changed' }))
    expect(mockedConsultationService.create).not.toHaveBeenCalled()
  })

  it('stays with the patient and says why when the notes cannot be saved', async () => {
    mockedConsultationService.create.mockRejectedValue({ response: { status: 422, data: { detail: 'Select an active ICD-10 diagnosis' } } })
    renderPage()
    await openFirst()
    fireEvent.change(complaint(), { target: { value: 'Fever' } })
    callInRow('Ravi Patient')
    expect(await screen.findByText(/Asha Patient's notes could not be saved, so they are still open.*Select an active ICD-10 diagnosis/)).toBeInTheDocument()
    expect(complaint()).toHaveValue('Fever')
    expect(mockedVisitService.updateStatus).toHaveBeenCalledTimes(1)   // Ravi was not called
  })

  it('keeps an unfinished amendment open: it needs a reason, so it is never saved by itself', async () => {
    mockedConsultationService.get.mockResolvedValue({ id: 'c3', visit_id: 'visit-3', status: 'completed', chief_complaint: 'Fever' } as never)
    renderPage()
    fireEvent.click(await screen.findByText('Meena Patient'))
    fireEvent.click(await screen.findByRole('button', { name: 'Amend' }))
    fireEvent.change(complaint(), { target: { value: 'Dengue fever' } })
    callInRow('Ravi Patient')
    expect(await screen.findByText(/Save or cancel the amendment first/)).toBeInTheDocument()
    expect(complaint()).toHaveValue('Dengue fever')
    expect(mockedConsultationService.update).not.toHaveBeenCalled()
    expect(mockedVisitService.updateStatus).not.toHaveBeenCalled()
  })

  it('repeating a failed Call In for the open patient keeps what was typed', async () => {
    mockedVisitService.updateStatus.mockRejectedValueOnce({ response: { status: 500, data: {} } })
    renderPage()
    await openFirst()
    fireEvent.change(complaint(), { target: { value: 'Fever' } })
    callInRow('Asha Patient')
    await waitFor(() => expect(mockedVisitService.updateStatus).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText(/was not registered/)).not.toBeInTheDocument())
    expect(complaint()).toHaveValue('Fever')
    expect(mockedConsultationService.create).not.toHaveBeenCalled()
  })
})

describe('ConsultationPage — typed notes are kept when leaving the page (A-63)', () => {
  const complaint = () => screen.getByPlaceholderText(/what brings the patient in today/i)
  const leave = (router: ReturnType<typeof renderPage>) => act(async () => { await router.navigate('/doctor/lab-results') })
  const closeTab = () => {
    const event = new Event('beforeunload', { cancelable: true })
    act(() => { window.dispatchEvent(event) })
    return event
  }

  beforeEach(() => {
    useAuthStore.setState({ accessToken: 'token' })
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
  })
  afterEach(() => useAuthStore.setState({ accessToken: null }))

  it('saves the notes as a draft, then opens the page that was clicked', async () => {
    const router = renderPage()
    await callInAndFillChiefComplaint('Chest pain')
    await leave(router)
    expect(await screen.findByText('Lab results page')).toBeInTheDocument()
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(1)
    const payload = mockedConsultationService.create.mock.calls[0][0]
    expect(payload).toMatchObject({ visit_id: 'visit-1', chief_complaint: 'Chest pain' })
    expect(payload.status).toBeUndefined()
  })

  it('stays on the page and says why when the notes cannot be saved', async () => {
    mockedConsultationService.create.mockRejectedValue({ response: { status: 503, data: { detail: 'Server busy' } } })
    const router = renderPage()
    await callInAndFillChiefComplaint('Chest pain')
    await leave(router)
    expect(await screen.findByText(/could not be saved, so they are still open: Server busy/)).toBeInTheDocument()
    expect(complaint()).toHaveValue('Chest pain')
    expect(router.state.location.pathname).toBe('/')
  })

  it('creates the notes once when a second link is clicked while they are being saved', async () => {
    let finish: (value: never) => void = () => {}
    mockedConsultationService.create.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const router = renderPage()
    await callInAndFillChiefComplaint('Chest pain')
    await leave(router)
    await leave(router)
    await act(async () => finish({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never))
    expect(await screen.findByText('Lab results page')).toBeInTheDocument()
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(1)
  })

  it('saves nothing and asks nothing when nothing was typed', async () => {
    const router = renderPage()
    await screen.findByText('Asha Patient')
    fireEvent.click(screen.getByRole('button', { name: /call in/i }))
    await screen.findByPlaceholderText(/what brings the patient in today/i)
    expect(closeTab().defaultPrevented).toBe(false)
    await leave(router)
    expect(await screen.findByText('Lab results page')).toBeInTheDocument()
    expect(mockedConsultationService.create).not.toHaveBeenCalled()
  })

  it('warns before the tab closes, and saves the notes meanwhile', async () => {
    renderPage()
    await callInAndFillChiefComplaint('Chest pain')
    expect(closeTab().defaultPrevented).toBe(true)
    expect(await screen.findByText("Asha Patient's notes were saved.")).toBeInTheDocument()
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(1)
    expect(closeTab().defaultPrevented).toBe(false)
  })

  it('saves before signing out, and never traps a user whose session has ended', async () => {
    const router = renderPage()
    await callInAndFillChiefComplaint('Chest pain')
    let ok = false
    await act(async () => { ok = await mayLeave() })
    expect(ok).toBe(true)
    expect(mockedConsultationService.create).toHaveBeenCalledTimes(1)

    fireEvent.change(complaint(), { target: { value: 'More' } })
    act(() => useAuthStore.setState({ accessToken: null }))
    await leave(router)
    expect(await screen.findByText('Lab results page')).toBeInTheDocument()
    expect(mockedConsultationService.update).not.toHaveBeenCalled()
  })
})

describe('ConsultationPage — doctor\'s notes first (HMS-R035)', () => {
  const complaint = () => screen.getByPlaceholderText<HTMLTextAreaElement>(/what brings the patient in today/i)
  const recorded = { id: 'v1', visit_id: 'visit-1', pulse: 88, chief_complaint: 'Fever since Monday' }
  const callIn = async () => {
    fireEvent.click(await screen.findByRole('button', { name: /call in/i }))
    await screen.findByPlaceholderText(/what brings the patient in today/i)
  }
  const notesFirst = () => vi.mocked(consultationLayoutService.get).mockResolvedValue('notes_first')

  beforeEach(() => {
    useAuthStore.setState({ accessToken: 'token', user: { id: 'u1', role: 'doctor' } as never })
    vi.mocked(consultationLayoutService.get).mockResolvedValue('classic')
    mockedVitalsService.get.mockResolvedValue(recorded as never)
  })
  afterEach(() => useAuthStore.setState({ accessToken: null, user: null }))

  it('starts the complaint with the nurse\'s words, and opening and leaving still saves nothing', async () => {
    const router = renderPage()
    await callIn()
    await waitFor(() => expect(complaint()).toHaveValue('Fever since Monday'))
    expect(screen.getByText(/written by the nurse/i)).toBeInTheDocument()
    fireEvent.change(complaint(), { target: { value: 'Fever and cough' } })
    expect(screen.queryByText(/written by the nurse/i)).not.toBeInTheDocument()
    fireEvent.change(complaint(), { target: { value: 'Fever since Monday' } })
    await act(async () => { await router.navigate('/doctor/lab-results') })
    expect(await screen.findByText('Lab results page')).toBeInTheDocument()
    expect(mockedConsultationService.create).not.toHaveBeenCalled()
  })

  it('never writes over what the doctor typed or saved', async () => {
    let arrive: (v: never) => void = () => {}
    mockedVitalsService.get.mockImplementation(() => new Promise(resolve => { arrive = resolve }))
    renderPage()
    await callInAndFillChiefComplaint('Chest pain')
    await act(async () => arrive(recorded as never))
    expect(complaint()).toHaveValue('Chest pain')
    cleanup()

    mockedVisitService.list.mockResolvedValue([{ ...visit, status: 'IN_CONSULTATION' } as unknown as Visit])
    mockedVitalsService.get.mockResolvedValue(recorded as never)
    mockedConsultationService.get.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft', history: 'Two days' } as never)
    renderPage()
    fireEvent.click(await screen.findByText(/click to continue/))
    await waitFor(() => expect(screen.getByDisplayValue('Two days')).toBeInTheDocument())
    expect(complaint()).toHaveValue('')
  })

  it('shows vitals and earlier visits beside the notes, folds the rest away, and saves the same notes', async () => {
    notesFirst()
    mockedConsultationService.create.mockRejectedValueOnce({ response: { status: 503, data: { detail: 'Server busy' } } })
    renderPage()
    await callIn()
    expect(await screen.findByRole('region', { name: 'Earlier visits' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Vitals' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Patient History' })).not.toBeInTheDocument()
    expect(screen.queryByText('Patients for Consultation')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /patient lists/i }))
    expect(screen.getByText('Patients for Consultation')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /save & write prescription/i }))
    expect(await screen.findByText(/Server busy/)).toBeInTheDocument()
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
    fireEvent.click(screen.getByRole('button', { name: /save & write prescription/i }))
    await waitFor(() => expect(navigateMock).toHaveBeenCalledWith('/doctor/prescription/visit-1'))
    expect(mockedConsultationService.create).toHaveBeenLastCalledWith(expect.objectContaining({ chief_complaint: 'Fever since Monday' }))
  })

  it('keeps sending for a test and amending with a reason', async () => {
    notesFirst()
    mockedConsultationService.create.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'draft' } as never)
    renderPage()
    await callIn()
    fireEvent.click(await screen.findByRole('button', { name: 'Send for test' }))
    await waitFor(() => expect(mockedVisitService.sendForTest).toHaveBeenCalled())
    cleanup()

    mockedVisitService.list.mockImplementation(({ status }: { status?: string } = {}) => Promise.resolve(
      status?.includes('CLOSED') ? [{ ...visit, status: 'CLOSED', created_at: new Date().toISOString() } as unknown as Visit] : []))
    mockedConsultationService.get.mockResolvedValue({ id: 'c1', visit_id: 'visit-1', status: 'completed', chief_complaint: 'Fever' } as never)
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: /completed today/i }))
    fireEvent.click(await screen.findByRole('button', { name: /asha patient/i }))
    fireEvent.click(await screen.findByRole('button', { name: 'Amend' }))
    expect(screen.getByRole('button', { name: 'Save amendment' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/reason for amendment/i), { target: { value: 'Report received' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save amendment' }))
    await waitFor(() => expect(mockedConsultationService.update).toHaveBeenCalledWith('visit-1',
      expect.objectContaining({ status: 'amended', amendment_reason: 'Report received', chief_complaint: 'Fever' })))
  })

  it('is each doctor\'s own choice, and says when it could not be changed', async () => {
    vi.mocked(consultationLayoutService.set).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce('notes_first')
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Try the new layout' }))
    expect(await screen.findByText(/layout could not be changed/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Try the new layout' }))
    expect(await screen.findByRole('button', { name: 'Go back to the earlier layout' })).toBeInTheDocument()
    expect(vi.mocked(consultationLayoutService.set)).toHaveBeenLastCalledWith('notes_first')
  })
})
