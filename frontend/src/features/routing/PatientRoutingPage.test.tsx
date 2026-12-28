import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { routingService, type RouteWorkItem } from '@/services/routingService'
import { useAuthStore } from '@/features/auth/authStore'
import PatientRoutingPage from './PatientRoutingPage'

vi.mock('@/services/routingService', () => ({
  routingService: { worklist: vi.fn(), present: vi.fn(), start: vi.fn(), complete: vi.fn(), listPrescriptionDocuments: vi.fn(), downloadPrescription: vi.fn() },
}))
const service = vi.mocked(routingService)

const VISIT = '0b0c8f52-1f0e-4c0e-9a55-1d2f3a4b5c6d'
const step = (over: Partial<RouteWorkItem> = {}): RouteWorkItem => ({
  id: 's1', route_id: 'r', visit_id: VISIT, destination: 'PHARMACY', status: 'NOT_PRESENTED', late_presentation: false,
  patient_name: 'Asha Late', uhid: 'SSSH-00012', token_no: 7, doctor_name: 'Dr Rao', actions: ['present'], ...over,
})

function open(role = 'pharmacist') {
  useAuthStore.setState({ user: { role } } as never)
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><PatientRoutingPage /></QueryClientProvider>)
}

describe('PatientRoutingPage', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    service.worklist.mockResolvedValue([])
  })

  it('finds a late patient by phone and reopens the step, without showing an internal id (HMS-R008)', async () => {
    service.worklist.mockImplementation(async ({ q }) => (q === '9000000071' ? [step()] : []))
    service.present.mockResolvedValue(step({ status: 'PRESENTED_LATE' }))
    const { container } = open()
    fireEvent.change(screen.getByLabelText('Find a patient'), { target: { value: '9000000071' } })
    expect(await screen.findByText('Asha Late')).toBeInTheDocument()
    expect(screen.getByText('SSSH-00012 · Token 7 · Dr. Rao')).toBeInTheDocument()
    expect(container.textContent).not.toContain(VISIT)
    expect(container.textContent).not.toContain('PF-1')
    fireEvent.click(screen.getByRole('button', { name: 'Patient is here now' }))
    await waitFor(() => expect(service.present).toHaveBeenCalledWith('s1'))
  })

  it('opens each tab from the server', async () => {
    open()
    await waitFor(() => expect(service.worklist).toHaveBeenLastCalledWith(expect.objectContaining({ tab: 'waiting' })))
    fireEvent.click(screen.getByRole('tab', { name: 'Not arrived' }))
    await waitFor(() => expect(service.worklist).toHaveBeenLastCalledWith(expect.objectContaining({ tab: 'not_arrived' })))
    expect(await screen.findByText('Every patient came in time.')).toBeInTheDocument()
  })

  it('offers only the buttons the server allows', async () => {
    service.worklist.mockResolvedValue([step({ status: 'PRESENTED', actions: [] })])
    open('receptionist')
    await screen.findByText('Asha Late')
    expect(screen.queryByRole('button', { name: 'Start service' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Print prescription' })).toBeInTheDocument()
  })

  it('does not offer the prescription to roles that may not open it', async () => {
    service.worklist.mockResolvedValue([step({ actions: [] })])
    open('operations_manager')
    await screen.findByText('Asha Late')
    expect(screen.queryByRole('button', { name: 'Print prescription' })).toBeNull()
  })

  it('says when a department step completes instead of offering a button the server refuses (HMS-R007)', async () => {
    service.worklist.mockResolvedValue((['PHARMACY', 'LAB', 'BILLING'] as const).map(destination =>
      step({ id: destination, destination, status: 'IN_SERVICE', actions: [] })))
    open()
    expect(await screen.findByText('Completes when the medicine is dispensed')).toBeInTheDocument()
    expect(screen.getByText('Completes when the results are verified')).toBeInTheDocument()
    expect(screen.getByText('Completes when the bill is paid')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Complete service' })).toBeNull()
  })

  it('shows why an arrival was refused, and an error instead of an empty list', async () => {
    service.worklist.mockResolvedValueOnce([step()]).mockRejectedValue(new Error('down'))
    service.present.mockRejectedValue({ response: { data: { detail: 'Prescription is no longer eligible for routing' } } })
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Patient is here now' }))
    expect(await screen.findByText('Prescription is no longer eligible for routing')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: 'Arrived' }))
    expect(await screen.findByText(/could not be loaded/)).toBeInTheDocument()
    expect(screen.queryByText(/still being served/)).toBeNull()
  })
})
