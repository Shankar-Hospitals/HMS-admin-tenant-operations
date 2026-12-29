import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { pharmacyService, type PharmacyDispenseItem } from '@/services/pharmacyService'
import type { PharmacyQueueItem } from '@/types/common'
import PharmacyDispenseModal from './PharmacyDispenseModal'

vi.mock('@/services/pharmacyService', () => ({ pharmacyService: {
  locations: vi.fn(), currentDispense: vi.fn(), bill: vi.fn(), verifyPayment: vi.fn(), startDispense: vi.fn(), validateDispense: vi.fn(), prepare: vi.fn(), substitute: vi.fn(),
  fulfillInternally: vi.fn(), listDispenseItems: vi.fn(), cancelDispense: vi.fn(),
} }))

const service = vi.mocked(pharmacyService)
const MAIN = { id: 'loc-main', facility_id: 'fac-1', location_code: 'MAIN', location_name: 'Main Pharmacy' }
const DISPENSE = { id: 'd-1', prescription_id: 'rx-1', facility_id: 'fac-1', pharmacy_location_id: 'loc-main', prescription_version: 1,
  visit_id: 'v-1', patient_id: 'p-1', status: 'DRAFT', billing_status: 'PENDING' }
const NIGHT = { id: 'loc-night', facility_id: 'fac-1', location_code: 'NIGHT', location_name: 'Night Counter' }

const line = (over: Partial<PharmacyDispenseItem> = {}): PharmacyDispenseItem => ({
  id: 'di-1', prescription_item_id: 'pi-1', prescribed_medicine_product_id: 'mp-1', prescribed_name_snapshot: 'Dolo', prescribed_quantity: '10.000',
  internal_requested_quantity: '0', internal_confirmed_quantity: '0', outside_purchase_quantity: '0', no_substitution_applied: false, status: 'PENDING',
  in_stock: '20.000', batches: [{ batch_number: 'B1', expiry_date: '2027-05-31', mrp: '12.50', quantity: '20.000' }], substitutes: [], ...over })
const EMPTY = { id: 'di-2', prescription_item_id: 'pi-2', prescribed_name_snapshot: 'Zinc', in_stock: '0', batches: [] }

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
  service.listDispenseItems.mockResolvedValue([])
  service.validateDispense.mockResolvedValue({ ...DISPENSE, status: 'VALIDATED' })
  // Nothing started until startDispense is called.
  service.currentDispense.mockImplementation(async () => ({
    dispense: service.startDispense.mock.calls.length ? { ...DISPENSE, pharmacy_location_id: service.startDispense.mock.calls[0][1].pharmacy_location_id } : null,
    invoice: null,
  }))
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
    service.prepare.mockImplementation(async () => {
      service.currentDispense.mockResolvedValue({ dispense: { ...dispense, status: 'READY_FOR_BILLING' }, invoice: null })
      return { ...dispense, status: 'READY_FOR_BILLING' }
    })
    service.listDispenseItems.mockResolvedValue([line()])
    service.cancelDispense.mockResolvedValue({ ...dispense, status: 'CANCELLED' })
    renderModal([])
    const start = screen.getByRole('button', { name: 'Start review' })
    await waitFor(() => expect(start).toBeEnabled())
    fireEvent.click(start)
    await screen.findByLabelText('Quantity of Dolo to give')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Hold stock and continue' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Hold stock and continue' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel order' }))
    expect(service.cancelDispense).not.toHaveBeenCalled()
    const dialog = within(screen.getByRole('dialog', { name: /cancel the pharmacy order/i }))
    fireEvent.change(dialog.getByLabelText('Reason'), { target: { value: 'Doctor changed the prescription' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Yes, cancel order' }))
    await waitFor(() => expect(service.cancelDispense).toHaveBeenCalledWith('d-1', 'fac-1', 'Doctor changed the prescription'))
    expect(await screen.findByText(/held stock is released/i)).toBeInTheDocument()
  })

  describe('reopening an order that was already started', () => {
    const reopen = (status: string, invoice: { id: string; status: string; total: string } | null = null) => {
      service.currentDispense.mockResolvedValue({ dispense: { ...DISPENSE, status }, invoice })
      renderModal([])
    }

    it('goes straight to billing when stock was already reserved', async () => {
      service.listDispenseItems.mockResolvedValue([{ id: 'di-1', prescription_item_id: 'pi-1', prescribed_name_snapshot: 'Dolo', prescribed_quantity: '10',
        internal_requested_quantity: '10', internal_confirmed_quantity: '10', outside_purchase_quantity: '0', no_substitution_applied: false, status: 'FULFILLED' }])
      service.bill.mockResolvedValue({ id: 'inv-1', status: 'paid', total: 120 })
      reopen('READY_FOR_BILLING')
      const create = await screen.findByRole('button', { name: 'Create invoice' })
      await waitFor(() => expect(create).toBeEnabled())
      expect(screen.queryByRole('button', { name: 'Start review' })).not.toBeInTheDocument()
      fireEvent.click(create)
      expect(await screen.findByText(/stock and ledger updated/i)).toBeInTheDocument()
      expect(service.startDispense).not.toHaveBeenCalled()
      expect(service.prepare).not.toHaveBeenCalled()
    })

    it('finishes a reservation that was cut short without reserving again', async () => {
      service.fulfillInternally.mockImplementation(async () => {
        service.currentDispense.mockResolvedValue({ dispense: { ...DISPENSE, status: 'READY_FOR_BILLING' }, invoice: null })
        return { ...DISPENSE, status: 'READY_FOR_BILLING' }
      })
      reopen('RESERVED')
      expect(await screen.findByRole('button', { name: 'Cancel order' })).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Continue to billing' }))
      expect(await screen.findByRole('button', { name: 'Create invoice' })).toBeInTheDocument()
      expect(service.validateDispense).not.toHaveBeenCalled()
      expect(service.prepare).not.toHaveBeenCalled()
    })

    it('returns to the open bill instead of making a second one', async () => {
      service.verifyPayment.mockResolvedValue({ success: true, status: 'dispensed' })
      reopen('READY_FOR_BILLING', { id: 'inv-1', status: 'pending', total: '120.00' })
      expect(await screen.findByText(/invoice awaiting payment: ₹120\.00/i)).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Create invoice' })).not.toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Check payment' }))
      expect(await screen.findByText(/stock and ledger updated/i)).toBeInTheDocument()
    })

    it('keeps the location the order was started at', async () => {
      service.locations.mockResolvedValue([MAIN, NIGHT])
      reopen('VALIDATED')
      await screen.findByRole('option', { name: 'Night Counter (NIGHT)' })
      await waitFor(() => expect(screen.getByLabelText('Dispense from')).toHaveValue('loc-main'))
      expect(screen.getByLabelText('Dispense from')).toBeDisabled()
    })

    it('does not offer a fresh start when the saved state cannot be loaded', async () => {
      service.currentDispense.mockRejectedValue(new Error('Network Error'))
      renderModal([])
      expect(await screen.findByRole('alert')).toHaveTextContent('Network Error')
      expect(screen.getByRole('button', { name: 'Start review' })).toBeDisabled()
    })
  })

  it('shows what the server has when the stock was taken meanwhile', async () => {
    service.currentDispense.mockResolvedValue({ dispense: { ...DISPENSE, status: 'VALIDATED' }, invoice: null })
    service.listDispenseItems.mockResolvedValueOnce([line()]).mockResolvedValue([line({ in_stock: '4', batches: [] })])
    service.prepare.mockRejectedValue({ response: { data: { detail: 'Dolo: only 4 in stock now' } } })
    renderModal([])
    await screen.findByLabelText('Quantity of Dolo to give')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Hold stock and continue' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Hold stock and continue' }))
    expect(await screen.findByText('Dolo: only 4 in stock now')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByLabelText('Quantity of Dolo to give')).toHaveValue(4))
  })

  describe('choosing what to give (HMS-R013)', () => {
    const choose = async (...lines: PharmacyDispenseItem[]) => {
      service.currentDispense.mockResolvedValue({ dispense: { ...DISPENSE, status: 'VALIDATED' }, invoice: null })
      service.listDispenseItems.mockResolvedValue(lines)
      service.prepare.mockResolvedValue({ ...DISPENSE, status: 'PARTIALLY_FULFILLED' })
      renderModal([{ medicine: 'Dolo', dose: '1 tab', frequency: 'BD', duration: '5 days', route: 'oral' }])
      return screen.findByRole('button', { name: 'Hold stock and continue' })
    }

    it('gives the medicine in stock when the other one is out of stock', async () => {
      const go = await choose(line(), line(EMPTY))
      const row = within((await screen.findByLabelText('Quantity of Dolo to give')).closest('tr')!)
      expect(row.getByText(/B1 · 05\/2027/)).toBeInTheDocument()
      expect(row.getByText('₹12.50')).toBeInTheDocument()
      expect(row.getByText('1 tab · oral · BD · 5 days')).toBeInTheDocument()
      expect(screen.getByText('Out of stock')).toBeInTheDocument()
      expect(screen.getByLabelText('Quantity of Zinc to give')).toBeDisabled()
      expect(screen.getByText(/10 still owed/)).toBeInTheDocument()
      await waitFor(() => expect(go).toBeEnabled())
      fireEvent.click(go)
      await waitFor(() => expect(service.prepare).toHaveBeenCalledWith('d-1', 'fac-1', [
        { dispense_item_id: 'di-1', give: '10', outside: '0' }, { dispense_item_id: 'di-2', give: '0', outside: '0' }]))
    })

    it('records the rest as bought outside with one click', async () => {
      const go = await choose(line({ in_stock: '4' }))
      expect(await screen.findByLabelText('Quantity of Dolo to give')).toHaveValue(4)
      fireEvent.click(screen.getByRole('button', { name: 'Patient buys the rest of Dolo outside' }))
      expect(screen.getByLabelText('Quantity of Dolo bought outside')).toHaveValue(6)
      expect(screen.queryByText(/still owed/)).not.toBeInTheDocument()
      fireEvent.click(go)
      await waitFor(() => expect(service.prepare).toHaveBeenCalledWith('d-1', 'fac-1', [{ dispense_item_id: 'di-1', give: '4', outside: '6' }]))
    })

    it.each([
      ['more than prescribed', {}, '11', 'More than the 10 prescribed'],
      ['more than the stock', { in_stock: '4' }, '5', 'Only 4 in stock'],
      ['part of a controlled medicine', { is_controlled_drug: true }, '5', 'Controlled medicine: give the full quantity or none'],
    ])('refuses %s', async (_case, over, give, message) => {
      const go = await choose(line(over))
      fireEvent.change(await screen.findByLabelText('Quantity of Dolo to give'), { target: { value: give } })
      expect(screen.getByRole('alert')).toHaveTextContent(message)
      expect(go).toBeDisabled()
    })

    it('replaces a medicine with an equal one, with a reason', async () => {
      await choose(line({ in_stock: '0', batches: [], substitutes: [{ medicine_product_id: 'mp-2', name: 'Calpol 500 mg', in_stock: '50' }] }))
      service.substitute.mockResolvedValue({ ...DISPENSE, status: 'VALIDATED' })
      fireEvent.change(await screen.findByLabelText('Medicine to give instead of Dolo'), { target: { value: 'mp-2' } })
      const replace = screen.getByRole('button', { name: 'Replace', hidden: true })
      expect(replace).toBeDisabled()
      fireEvent.change(screen.getByLabelText('Reason for replacing Dolo'), { target: { value: 'Out of stock' } })
      service.listDispenseItems.mockResolvedValue([line({ substitute_name: 'Calpol 500 mg', in_stock: '50' })])
      fireEvent.click(replace)
      await waitFor(() => expect(service.substitute).toHaveBeenCalledWith('d-1', 'fac-1', {
        dispense_item_id: 'di-1', dispensed_medicine_product_id: 'mp-2', substitution_reason: 'Out of stock' }))
      expect(await screen.findByText('Giving Calpol 500 mg instead')).toBeInTheDocument()
      expect(screen.getByLabelText('Quantity of Dolo to give')).toHaveValue(10)
    })

    it('says what is still owed and until when the stock is held', async () => {
      service.currentDispense.mockResolvedValue({ dispense: { ...DISPENSE, status: 'PARTIALLY_FULFILLED' }, invoice: null, hold_expires_at: '2026-12-29T05:30:00Z' })
      service.listDispenseItems.mockResolvedValue([line({ internal_confirmed_quantity: '10', in_stock: null }), line({ ...EMPTY, in_stock: null })])
      renderModal([])
      expect(await screen.findByText(/ready for billing.*still owed: zinc 10\..*stock is held until/i)).toBeInTheDocument()
      expect(screen.queryByRole('spinbutton')).not.toBeInTheDocument()
    })
  })
})
