import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { pharmacyService } from '@/services/pharmacyService'
import type { PharmacyQueueItem } from '@/types/common'
import PharmacyPage from './PharmacyPage'

vi.mock('@/services/pharmacyService', () => ({ pharmacyService: { list: vi.fn(), updateStatus: vi.fn() } }))
vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/components/shared/ClinicalAlertBanner', () => ({ default: () => null }))
vi.mock('./PharmacyDispenseModal', () => ({ default: () => null }))

const service = vi.mocked(pharmacyService)
const NOW = new Date(2026, 11, 3, 15, 0, 0) // 3 Dec 2026, 15:00 local time

function item(overrides: Partial<PharmacyQueueItem>): PharmacyQueueItem {
  return { id: crypto.randomUUID(), prescription_id: crypto.randomUUID(), status: 'pending', updated_at: NOW.toISOString(),
    patient_name: 'Test Patient', ...overrides }
}

const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><PharmacyPage /></QueryClientProvider>,
)

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  vi.clearAllMocks()
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('PharmacyPage', () => {
  it('shows the medicine name stored under "medicine" by the prescription API', async () => {
    service.list.mockResolvedValue([item({
      medicines: [{ medicine: 'Glucodem 500', dose: '1 tab', frequency: 'BD', duration: '30 days', route: 'oral' }],
    })])
    renderPage()
    expect(await screen.findByText('Glucodem 500')).toBeInTheDocument()
  })

  it('still shows legacy medicine entries that use "name"', async () => {
    service.list.mockResolvedValue([item({
      medicines: [{ name: 'Legacy Syrup', dose: '5 ml', frequency: 'TDS', duration: '3 days', route: 'oral' }],
    })])
    renderPage()
    expect(await screen.findByText('Legacy Syrup')).toBeInTheDocument()
  })

  it('keeps a part-dispensed order in the list with a way to give the rest', async () => {
    service.list.mockResolvedValue([item({ status: 'partially_dispensed' })])
    renderPage()
    expect(await screen.findByText('Part dispensed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Give the rest' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()
  })

  it('shows until when stock is held for an order, and nothing once that time has passed', async () => {
    service.list.mockResolvedValue([
      item({ status: 'dispensing', hold_expires_at: new Date(2026, 11, 3, 15, 20).toISOString() }),
      item({ status: 'dispensing', hold_expires_at: new Date(2026, 11, 3, 14, 50).toISOString() }),
    ])
    renderPage()
    expect(await screen.findAllByText(/stock held until/i)).toHaveLength(1)
  })

  it('counts only orders dispensed today, not the whole history', async () => {
    const yesterday = new Date(2026, 11, 2, 11, 0, 0).toISOString()
    const lastWeek = new Date(2026, 10, 26, 11, 0, 0).toISOString()
    service.list.mockResolvedValue([
      item({ status: 'pending' }),
      item({ status: 'dispensed', updated_at: new Date(2026, 11, 3, 9, 30, 0).toISOString() }),
      item({ status: 'dispensed', updated_at: yesterday }),
      item({ status: 'dispensed', updated_at: lastWeek }),
    ])
    renderPage()
    expect(await screen.findByText('1 active · 1 dispensed today')).toBeInTheDocument()
    expect(screen.getByText('1 dispensed orders today')).toBeInTheDocument()
  })

  describe('cancelling an order', () => {
    const openDialog = async () => {
      service.list.mockResolvedValue([item({ id: 'pq-1' })])
      renderPage()
      fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
      return within(screen.getByRole('dialog', { name: /cancel the pharmacy order for test patient/i }))
    }

    it('does nothing until a reason is chosen and confirmed', async () => {
      const dialog = await openDialog()
      expect(service.updateStatus).not.toHaveBeenCalled()
      expect(dialog.getByRole('button', { name: 'Yes, cancel order' })).toBeDisabled()

      service.updateStatus.mockResolvedValue(item({ status: 'cancelled' }))
      fireEvent.change(dialog.getByLabelText('Reason'), { target: { value: 'Duplicate order' } })
      fireEvent.click(dialog.getByRole('button', { name: 'Yes, cancel order' }))
      await waitFor(() => expect(service.updateStatus).toHaveBeenCalledExactlyOnceWith('pq-1', 'cancelled', 'Duplicate order'))
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    })

    it('keeps the order when the pharmacist backs out', async () => {
      const dialog = await openDialog()
      fireEvent.click(dialog.getByRole('button', { name: 'Keep order' }))
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      expect(service.updateStatus).not.toHaveBeenCalled()
    })

    it('needs the reason written out when "Other" is chosen', async () => {
      const dialog = await openDialog()
      fireEvent.change(dialog.getByLabelText('Reason'), { target: { value: 'Other' } })
      fireEvent.change(dialog.getByLabelText('Describe the reason'), { target: { value: '   ' } })
      expect(dialog.getByRole('button', { name: 'Yes, cancel order' })).toBeDisabled()
      fireEvent.change(dialog.getByLabelText('Describe the reason'), { target: { value: ' Wrong patient ' } })
      service.updateStatus.mockResolvedValue(item({ status: 'cancelled' }))
      fireEvent.click(dialog.getByRole('button', { name: 'Yes, cancel order' }))
      await waitFor(() => expect(service.updateStatus).toHaveBeenCalledWith('pq-1', 'cancelled', 'Wrong patient'))
    })

    it('stays open and shows why the server refused', async () => {
      const dialog = await openDialog()
      service.updateStatus.mockRejectedValue({ response: { data: { detail: 'Open a cash shift before refunding at the counter' } } })
      fireEvent.change(dialog.getByLabelText('Reason'), { target: { value: 'Duplicate order' } })
      fireEvent.click(dialog.getByRole('button', { name: 'Yes, cancel order' }))
      expect(await dialog.findByRole('alert')).toHaveTextContent('Open a cash shift before refunding at the counter')
    })
  })
})
