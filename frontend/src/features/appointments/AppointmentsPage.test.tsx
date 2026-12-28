import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { appointmentService, doctorService } from '@/services/clinicalService'
import AppointmentsPage from './AppointmentsPage'

const slotTime = '2030-01-15T05:00:00.000Z'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/hooks/useViewOnly', () => ({ useViewOnly: () => false }))
vi.mock('@/services/clinicalService', () => ({
  appointmentService: { list: vi.fn(), slots: vi.fn(), book: vi.fn() },
  doctorService: { list: vi.fn().mockResolvedValue([
    { id: 'doctor-1', full_name: 'Dr One', specialization: 'General Medicine', consultation_fee: 300 },
  ]) },
  departmentService: { list: vi.fn().mockResolvedValue([]) },
  billingService: {},
}))
vi.mock('@/services/patientService', () => ({
  patientService: { list: vi.fn().mockResolvedValue([
    { id: 'patient-1', first_name: 'Test', last_name: 'Patient', uhid: 'UH-1', phone: '9000000000' },
  ]), get: vi.fn().mockResolvedValue({ id: 'patient-1', first_name: 'Test', last_name: 'Patient', uhid: 'UH-1' }) },
}))

let dialog: ReturnType<typeof within>
const submit = () => fireEvent.click(dialog.getByRole('button', { name: 'Book Appointment' }))

beforeEach(async () => {
  vi.clearAllMocks()
  vi.mocked(appointmentService.list).mockResolvedValue([])
  vi.mocked(appointmentService.slots).mockResolvedValue([{ slot_time: slotTime, is_available: true }] as never)
  vi.mocked(appointmentService.book).mockResolvedValue({} as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><AppointmentsPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findAllByText(/Dr One/)
  fireEvent.click(screen.getByRole('button', { name: /Book Appointment/ }))
  dialog = within(screen.getByRole('heading', { name: 'Book Appointment' }).parentElement!.parentElement!)
})
afterEach(cleanup)

describe('Book Appointment form', () => {
  it('says what is missing, clears each message once it is answered, and books', async () => {
    submit()
    expect(await dialog.findByText('Select a patient')).toBeInTheDocument()
    expect(dialog.getByText('Select a doctor')).toBeInTheDocument()
    expect(dialog.getByText('Select one of the available slots')).toBeInTheDocument()
    expect(appointmentService.book).not.toHaveBeenCalled()

    fireEvent.change(dialog.getByPlaceholderText(/Search by name/), { target: { value: 'Test' } })
    fireEvent.click(await dialog.findByText('Test Patient'))
    await waitFor(() => expect(dialog.queryByText('Select a patient')).not.toBeInTheDocument())

    fireEvent.change(document.querySelector('select[name="doctor_id"]')!, { target: { value: 'doctor-1' } })
    await waitFor(() => expect(dialog.queryByText('Select a doctor')).not.toBeInTheDocument())

    fireEvent.click(await dialog.findByRole('button', { name: /available/ }))
    expect(dialog.queryByText('Select one of the available slots')).not.toBeInTheDocument()

    submit()
    await waitFor(() => expect(appointmentService.book).toHaveBeenCalledTimes(1))
    expect(vi.mocked(appointmentService.book).mock.calls[0][0]).toMatchObject({
      patient_id: 'patient-1', doctor_id: 'doctor-1', slot_time: slotTime,
    })
  })
})

it('opens filled in for a patient sent to a specialist, also when the doctors load last', async () => {
  cleanup()
  let load: (doctors: unknown) => void = () => undefined
  vi.mocked(doctorService.list).mockReturnValueOnce(new Promise(resolve => { load = resolve }) as never)
  const newVisit = { patient_id: 'patient-1', doctor_id: 'doctor-1', department_id: '', priority: 'normal', reason: '' }
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[{ pathname: '/', state: { newVisit } }]}><AppointmentsPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  expect(await screen.findByDisplayValue('Test Patient (UH-1)')).toBeInTheDocument()
  load([{ id: 'doctor-1', full_name: 'Dr One', specialization: 'General Medicine', consultation_fee: 300 }])
  await waitFor(() => expect(document.querySelector<HTMLSelectElement>('select[name="doctor_id"]')!.value).toBe('doctor-1'))
})
