import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PatientPicturesPage from './PatientPicturesPage'
import PatientScreenPage from './PatientScreenPage'
import PicturePanel from './PicturePanel'
import { clearScreen, usePatientScreen } from './patientScreenStore'
import { useAuthStore } from '@/features/auth/authStore'
import { patientPictureService, type PatientPicture } from '@/services/patientPictureService'

vi.mock('./usePatientScreenSetting', () => ({ usePatientScreenSetting: () => ({ hospitalOn: true, active: true }) }))
vi.mock('@/services/patientPictureService', () => ({
  patientPictureService: { list: vi.fn(), image: vi.fn(), upload: vi.fn(), approve: vi.fn(), retire: vi.fn() },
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
  act(() => { clearScreen(); usePatientScreen.setState({ open: true, showing: null, patient: null }) })
  service.list.mockImplementation(async ({ codes }) => (codes ? [knee] : [knee, ear]))
  service.image.mockResolvedValue('data:image/png;base64,AAAA')
})
afterEach(cleanup)

describe('A-59 pictures on the patient screen', () => {
  it('suggests by diagnosis code, shows the picked picture and copies the drawing', async () => {
    wrap(<><PicturePanel codes={['M17.1']} /><PatientScreenPage /></>)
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
    wrap(<PicturePanel codes={[]} />)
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
