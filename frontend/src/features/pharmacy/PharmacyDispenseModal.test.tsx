import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { pharmacyService } from '@/services/pharmacyService'
import type { PharmacyQueueItem } from '@/types/common'
import PharmacyDispenseModal from './PharmacyDispenseModal'

vi.mock('@/services/pharmacyService', () => ({ pharmacyService: {
  locations: vi.fn(), startDispense: vi.fn(), validateDispense: vi.fn(), proposeAllocation: vi.fn(), reserve: vi.fn(),
  fulfillInternally: vi.fn(), listDispenseItems: vi.fn(), cancelDispense: vi.fn(),
} }))

const service = vi.mocked(pharmacyService)
const MAIN = { id: 'loc-main', facility_id: 'fac-1', location_code: 'MAIN', location_name: 'Main Pharmacy' }
const NIGHT = { id: 'loc-night', facility_id: 'fac-1', location_code: 'NIGHT', location_name: 'Night Counter' }

const renderModal = (medicines: PharmacyQueueItem['medicines']) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PharmacyDispenseModal
      item={{ id: 'pq-1', prescription_id: 'rx-1', status: 'pending', updated_at: new Date().toISOString(), medicines }}
      onClose={vi.fn()} onDone={vi.fn()} />
  </QueryClientProvider>,
)

beforeEach(() => {
  vi.resetAllMocks()
  service.locations.mockResolvedValue([MAIN])
})
afterEach(cleanup)

describe('PharmacyDispenseModal', () => {
  it('lists prescribed medicines by the name stored under "medicine"', () => {
    renderModal([{ medicine: 'Glucodem 500', dose: '1 tab', frequency: 'BD', duration: '30 days', route: 'oral' }])
    expect(screen.getByText('Glucodem 500')).toBeInTheDocument()
  })

  it('still lists legacy entries that use "name"', () => {
    renderModal([{ name: 'Legacy Syrup', dose: '5 ml', frequency: 'TDS', duration: '3 days', route: 'oral' }])
    expect(screen.getByText('Legacy Syrup')).toBeInTheDocument()
  })

  it('uses the only location without asking and never shows an ID field', async () => {
    service.startDispense.mockResolvedValue({ id: 'pq-1', prescription_id: 'rx-1', status: 'dispensing', updated_at: '', dispense_id: 'd-1' })
    service.listDispenseItems.mockResolvedValue([])
    renderModal([])
    const start = screen.getByRole('button', { name: 'Start review' })
    await waitFor(() => expect(start).toBeEnabled())
    expect(screen.getByLabelText('Dispense from')).toHaveDisplayValue('Main Pharmacy (MAIN)')
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    fireEvent.click(start)
    await waitFor(() => expect(service.startDispense).toHaveBeenCalledWith('pq-1', { facility_id: 'fac-1', pharmacy_location_id: 'loc-main' }))
  })

  it('makes the pharmacist choose between several locations, then fixes the choice', async () => {
    service.locations.mockResolvedValue([MAIN, NIGHT])
    service.startDispense.mockResolvedValue({ id: 'pq-1', prescription_id: 'rx-1', status: 'dispensing', updated_at: '', dispense_id: 'd-1' })
    service.listDispenseItems.mockResolvedValue([])
    renderModal([])
    await screen.findByRole('option', { name: 'Night Counter (NIGHT)' })
    expect(screen.getByRole('button', { name: 'Start review' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Dispense from'), { target: { value: 'loc-night' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start review' }))
    await waitFor(() => expect(service.startDispense).toHaveBeenCalledWith('pq-1', { facility_id: 'fac-1', pharmacy_location_id: 'loc-night' }))
    await waitFor(() => expect(screen.getByLabelText('Dispense from')).toBeDisabled())
  })

  it('says what to do when no location is set up', async () => {
    service.locations.mockResolvedValue([])
    renderModal([])
    expect(await screen.findByRole('alert')).toHaveTextContent('No active pharmacy location is set up')
    expect(screen.getByRole('button', { name: 'Start review' })).toBeDisabled()
  })

  it('asks for a reason before cancelling an order that is ready for billing', async () => {
    const dispense = { id: 'd-1', prescription_id: 'rx-1', facility_id: 'fac-1', pharmacy_location_id: 'loc-main', prescription_version: 1,
      visit_id: 'v-1', patient_id: 'p-1', status: 'VALIDATED', billing_status: 'PENDING' }
    service.startDispense.mockResolvedValue({ id: 'pq-1', prescription_id: 'rx-1', status: 'dispensing', updated_at: '', dispense_id: 'd-1' })
    service.validateDispense.mockResolvedValue(dispense)
    service.fulfillInternally.mockResolvedValue({ ...dispense, status: 'READY_FOR_BILLING' })
    service.listDispenseItems.mockResolvedValue([])
    service.cancelDispense.mockResolvedValue({ ...dispense, status: 'CANCELLED' })
    renderModal([])
    const start = screen.getByRole('button', { name: 'Start review' })
    await waitFor(() => expect(start).toBeEnabled())
    fireEvent.click(start)
    fireEvent.click(await screen.findByRole('button', { name: /validate and reserve/i }))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel order' }))
    expect(service.cancelDispense).not.toHaveBeenCalled()
    const dialog = within(screen.getByRole('dialog', { name: /cancel the pharmacy order/i }))
    fireEvent.change(dialog.getByLabelText('Reason'), { target: { value: 'Doctor changed the prescription' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Yes, cancel order' }))
    await waitFor(() => expect(service.cancelDispense).toHaveBeenCalledWith('d-1', 'fac-1', 'Doctor changed the prescription'))
    expect(await screen.findByText(/held stock is released/i)).toBeInTheDocument()
  })
})
