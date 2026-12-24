import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PatientPicturesPage from './PatientPicturesPage'
import PatientScreenPage from './PatientScreenPage'
import PicturePanel from './PicturePanel'
import { clearScreen, usePatientScreen } from './patientScreenStore'
import { useAuthStore } from '@/features/auth/authStore'
import { patientPictureService, type PatientPicture } from '@/services/patientPictureService'

const setting = vi.hoisted(() => ({ suggestFromNotes: false }))
vi.mock('./usePatientScreenSetting', () => ({ usePatientScreenSetting: () => ({ hospitalOn: true, active: true, suggestFromNotes: setting.suggestFromNotes }) }))
vi.mock('@/services/patientPictureService', () => ({
  patientPictureService: { list: vi.fn(), image: vi.fn(), upload: vi.fn(), approve: vi.fn(), retire: vi.fn(), suggest: vi.fn(), suggestion: vi.fn() },
}))
const service = vi.mocked(patientPictureService)

const picture = (id: string, title: string, extra: Partial<PatientPicture> = {}): PatientPicture => ({
  id, title, icd10_codes: ['M17'], source: 'Hospital', licence: 'Own work', status: 'APPROVED',
  created_at: '2026-12-24T00:00:00Z', ...extra,
})
const knee = picture('p1', 'Knee arthritis', { credit: 'Servier Medical Art, CC BY 4.0' })
const ear = picture('p2', 'Middle ear')
const wrap = (ui: React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  setting.suggestFromNotes = false
  act(() => { clearScreen(); usePatientScreen.setState({ open: true, showing: null, patient: null }) })
  service.list.mockImplementation(async ({ codes }) => (codes ? [knee] : [knee, ear]))
  service.image.mockResolvedValue('data:image/png;base64,AAAA')
})
afterEach(cleanup)

describe('A-59 pictures on the patient screen', () => {
  it('suggests by diagnosis code, shows the picked picture and copies the drawing', async () => {
    wrap(<><PicturePanel codes={['M17.1']} getNotes={() => ''} /><PatientScreenPage /></>)
    const show = await screen.findByRole('button', { name: 'Show Knee arthritis' })
    expect(service.list).toHaveBeenCalledWith({ codes: ['M17.1'] })
    expect(screen.queryByRole('button', { name: 'Show Middle ear' })).toBeNull()
    expect(screen.queryByRole('img', { name: 'Knee arthritis' })).toBeNull()   // nothing until the doctor picks

    fireEvent.click(show)
    expect(await screen.findByRole('heading', { name: 'Knee arthritis' })).toBeTruthy()
    expect(screen.getAllByText('Servier Medical Art, CC BY 4.0')).toHaveLength(2)

    const [doctorBoard, patientBoard] = screen.getAllByTestId('drawing')
    doctorBoard.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 }) as DOMRect
    fireEvent.pointerDown(doctorBoard, { clientX: 20, clientY: 50 })
    fireEvent.pointerMove(doctorBoard, { clientX: 100, clientY: 50 })
    fireEvent.pointerUp(doctorBoard)
    fireEvent.pointerMove(doctorBoard, { clientX: 200, clientY: 100 })   // not pressed: draws nothing
    await waitFor(() => expect(patientBoard.querySelector('polyline')?.getAttribute('points')).toBe('0.1,0.5 0.5,0.5 0.5,0.5'))

    fireEvent.click(screen.getByRole('button', { name: 'Clear drawing' }))
    await waitFor(() => expect(patientBoard.querySelector('polyline')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Hide picture' }))
    await waitFor(() => expect(screen.queryByRole('img', { name: 'Knee arthritis' })).toBeNull())
  })

  it('finds any approved picture by name', async () => {
    wrap(<PicturePanel codes={[]} getNotes={() => ''} />)
    fireEvent.change(await screen.findByLabelText('Search pictures'), { target: { value: 'ear' } })
    expect(await screen.findByRole('button', { name: 'Show Middle ear' })).toBeTruthy()
    expect(service.list).not.toHaveBeenCalledWith(expect.objectContaining({ codes: expect.anything() }))
  })

  it('shows a picture or the prescription, never both', async () => {
    render(<PatientScreenPage />)
    const { showPicture, showPrescription } = usePatientScreen.getState()
    act(() => showPicture({ title: 'Knee arthritis', image: 'data:,' }))
    await screen.findByRole('heading', { name: 'Knee arthritis' })
    act(() => showPrescription({ visit_id: 'v1', patient_name: 'Asha', medicines: [], lab_tests: [] }))
    await screen.findByRole('heading', { name: 'Prescription for Asha' })
    expect(screen.queryByRole('heading', { name: 'Knee arthritis' })).toBeNull()
    act(() => showPicture({ title: 'Knee arthritis', image: 'data:,' }))
    await screen.findByRole('heading', { name: 'Knee arthritis' })
    expect(usePatientScreen.getState().showing).toBeNull()
    act(clearScreen)
    await screen.findByRole('heading', { name: 'Welcome' })
  })
})

describe('A-60 suggestions from the notes', () => {
  const ask = () => fireEvent.click(screen.getByRole('button', { name: 'Suggest from the notes' }))

  it('waits for the answer and shows nothing to the patient until the doctor picks', async () => {
    setting.suggestFromNotes = true
    service.suggest.mockResolvedValue({ id: 's1', status: 'pending', pictures: [] })
    service.suggestion.mockResolvedValue({ id: 's1', status: 'done', pictures: [ear] })
    wrap(<PicturePanel codes={[]} getNotes={() => 'Chief complaint: ear ache'} />)
    ask()
    expect(await screen.findByRole('button', { name: 'Show Middle ear' }, { timeout: 4000 })).toBeTruthy()
    expect(service.suggest).toHaveBeenCalledWith('Chief complaint: ear ache')
    expect(service.suggestion).toHaveBeenCalledWith('s1')
    expect(screen.getByText(/Check that the picture fits/)).toBeTruthy()
    expect(usePatientScreen.getState().picture).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show Middle ear' }))
    await waitFor(() => expect(usePatientScreen.getState().picture?.title).toBe('Middle ear'))
  })

  it('says so when nothing fits, when it fails and when there are no notes', async () => {
    setting.suggestFromNotes = true
    let notes = ''
    wrap(<PicturePanel codes={[]} getNotes={() => notes} />)
    ask()
    expect(await screen.findByText('Write some notes first.')).toBeTruthy()
    expect(service.suggest).not.toHaveBeenCalled()
    notes = 'Chief complaint: rash'
    service.suggest.mockResolvedValueOnce({ id: 's1', status: 'done', pictures: [] })
    ask()
    expect(await screen.findByText(/No approved picture fits the notes/)).toBeTruthy()
    service.suggest.mockResolvedValueOnce({ id: 's2', status: 'failed', pictures: [] })
    ask()
    expect(await screen.findByText(/No suggestion this time/)).toBeTruthy()
  })

  it('is offered only with a local model and when no code matches', async () => {
    const first = wrap(<PicturePanel codes={[]} getNotes={() => 'x'} />)
    expect(await screen.findByLabelText('Search pictures')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Suggest from the notes' })).toBeNull()
    first.unmount()
    setting.suggestFromNotes = true
    wrap(<PicturePanel codes={['M17.1']} getNotes={() => 'x'} />)
    await screen.findByRole('button', { name: 'Show Knee arthritis' })
    expect(screen.queryByRole('button', { name: 'Suggest from the notes' })).toBeNull()
  })
})

describe('A-59 picture library', () => {
  const signIn = (role: string) => useAuthStore.setState({ user: { role } as never })

  it('lets a doctor approve and hides retired pictures', async () => {
    signIn('doctor')
    service.list.mockResolvedValue([picture('p3', 'Gallstones', { status: 'PENDING' }), picture('p4', 'Old', { status: 'RETIRED' })])
    service.approve.mockResolvedValue(picture('p3', 'Gallstones'))
    wrap(<PatientPicturesPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(service.approve.mock.calls[0][0]).toBe('p3'))
    expect(screen.queryByText('Old')).toBeNull()
  })

  it('an admin can upload but not approve, and sees why an upload was refused', async () => {
    signIn('hospital_admin')
    service.list.mockResolvedValue([picture('p3', 'Gallstones', { status: 'PENDING' })])
    service.upload.mockRejectedValue({ response: { data: { detail: 'Not an ICD-10 code: KNEE' } } })
    wrap(<PatientPicturesPage />)
    await screen.findByText('Gallstones')
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull()
    fireEvent.change(screen.getByPlaceholderText('Knee arthritis'), { target: { value: 'Knee' } })
    fireEvent.submit(screen.getByRole('button', { name: 'Upload picture' }).closest('form')!)
    expect((await screen.findByRole('alert')).textContent).toBe('Not an ICD-10 code: KNEE')
    expect(service.upload.mock.calls[0][0].title).toBe('Knee')
  })
})
