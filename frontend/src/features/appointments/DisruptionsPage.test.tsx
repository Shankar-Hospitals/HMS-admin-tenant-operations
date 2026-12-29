import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DisruptionsPage from './DisruptionsPage'
import { affectedState, canAct, disruptionService, localIso, type AffectedAppointment } from '@/services/disruptionService'
import { doctorService } from '@/services/clinicalService'

vi.mock('@/services/disruptionService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/disruptionService')>()
  return { ...actual, disruptionService: { list: vi.fn(), preview: vi.fn(), create: vi.fn(), appointments: vi.fn(), undo: vi.fn(), bulk: vi.fn(), alternatives: vi.fn(), move: vi.fn() } }
})
vi.mock('@/services/clinicalService', () => ({ doctorService: { list: vi.fn() } }))

const svc = vi.mocked(disruptionService)
const appt = (over: Partial<AffectedAppointment> = {}): AffectedAppointment => ({
  appointment_id: 'a1', patient_id: 'p1', patient_name: 'Asha K', uhid: 'U1', slot_time: '2026-12-10T04:00:00Z',
  expected_time: null, status: 'scheduled', checked_in: false, notified: true, reply: null, ...over,
})
const disruption = {
  id: 'd1', doctor_id: 'doc1', doctor_name: 'Dr One', facility_id: 'f1', disruption_type: 'leave' as const,
  start_at: '2026-12-10T03:30:00Z', end_at: '2026-12-10T07:30:00Z', delay_minutes: null, reason_internal: null,
  cancelled_at: null, created_at: '2026-12-02T00:00:00Z', affected_count: 2,
}
const renderPage = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><DisruptionsPage /></QueryClientProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(doctorService.list).mockResolvedValue([{ id: 'doc1', full_name: 'Dr One' }] as never)
  svc.list.mockResolvedValue([disruption])
  svc.appointments.mockResolvedValue([appt(), appt({ appointment_id: 'a2', patient_name: 'Ravi M', checked_in: true, status: 'checked_in' }), appt({ appointment_id: 'a3', patient_name: 'Meena', reply: 'other_doctor' })])
  svc.preview.mockResolvedValue({ checked_in: [appt({ appointment_id: 'a2', checked_in: true })], not_arrived: [appt()] })
  svc.create.mockResolvedValue({ ...disruption, disruption_type: 'delay', delay_minutes: 30, affected_count: 2 })
  svc.bulk.mockResolvedValue({ done: ['a1'], failed: [] })
  svc.undo.mockResolvedValue({ ...disruption, cancelled_at: '2026-12-02T01:00:00Z' })
  svc.alternatives.mockResolvedValue([{ doctor_id: 'doc2', doctor_name: 'Dr Two', slot_time: '2026-12-10T04:30:00Z' }])
  svc.move.mockResolvedValue({} as never)
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('DisruptionsPage (A-12)', () => {
  it('previews before applying a delay', async () => {
    renderPage()
    await waitFor(() => expect(screen.getByRole('option', { name: 'Dr One' })).toBeInTheDocument())
    const apply = screen.getByRole('button', { name: 'Apply and notify patients' })
    expect(apply).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Doctor'), { target: { value: 'doc1' } })
    fireEvent.change(screen.getByLabelText('Delay minutes'), { target: { value: '30' } })
    fireEvent.click(screen.getByRole('button', { name: 'Preview impact' }))
    expect(await screen.findByText(/will be messaged/)).toBeInTheDocument()
    expect(screen.getByText(/checked-in patient\(s\) will not be messaged/)).toBeInTheDocument()
    fireEvent.click(apply)
    await waitFor(() => expect(svc.create).toHaveBeenCalled())
    expect(svc.create.mock.calls[0][0]).toMatchObject({ doctor_id: 'doc1', disruption_type: 'delay', delay_minutes: 30 })
    expect(await screen.findByRole('status')).toHaveTextContent('2 appointment(s) affected')
  })

  it('shows affected patients and runs bulk and move actions', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'View patients' }))
    expect(await screen.findByText('Wants another doctor')).toBeInTheDocument()
    expect(screen.getByText('Checked in — tell at the desk')).toBeInTheDocument()
    expect(screen.queryByLabelText('Select Ravi M')).not.toBeInTheDocument()     // checked in: no bulk action
    fireEvent.click(screen.getByLabelText('Select Asha K'))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel selected' }))
    await waitFor(() => expect(svc.bulk).toHaveBeenCalledWith('d1', 'cancel', ['a1']))
    fireEvent.click(screen.getAllByRole('button', { name: 'Other doctor…' })[1])
    fireEvent.click(await screen.findByRole('button', { name: 'Move here' }))
    await waitFor(() => expect(svc.move).toHaveBeenCalledWith('a3', 'doc2', '2026-12-10T04:30:00Z'))
  })

  it('undoes a disruption after confirmation', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(svc.undo).not.toHaveBeenCalled()
    fireEvent.click(await screen.findByRole('button', { name: 'Undo disruption' }))
    await waitFor(() => expect(svc.undo).toHaveBeenCalledWith('d1'))
    expect(await screen.findByRole('status')).toHaveTextContent('Disruption undone')
  })
})

describe('disruption helpers', () => {
  it('labels states and decides who staff can act on', () => {
    expect(affectedState(appt()).label).toBe('Told — no reply yet')
    expect(affectedState(appt({ reply: 'reschedule_no_slot' })).needsStaff).toBe(true)
    expect(affectedState(appt({ reply: 'reschedule' })).needsStaff).toBe(false)
    expect(canAct(appt())).toBe(true)
    expect(canAct(appt({ reply: 'moved' }))).toBe(false)
    expect(canAct(appt({ status: 'checked_in', checked_in: true }))).toBe(false)
    expect(localIso('2026-12-10', '09:30')).toBe(new Date('2026-12-10T09:30').toISOString())
  })
})
