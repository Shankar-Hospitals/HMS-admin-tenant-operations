import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import { stockService, type StockAdjustment, type StockBatch } from '@/services/stockService'
import StockPage from './StockPage'

vi.mock('@/services/stockService', () => ({ stockService: { locations: vi.fn(), batches: vi.fn(), movements: vi.fn(), adjustments: vi.fn(), ask: vi.fn(), decide: vi.fn(), withdraw: vi.fn() } }))
const stock = vi.mocked(stockService)
const batch: StockBatch = { id: 'b1', medicine_name: 'Zyrofen 5 mg', batch_number: 'Z-1', expiry_date: '2099-01-31', status: 'ACTIVE', available_quantity: '100.000', reserved_quantity: '10.000', is_being_counted: false, ledger_difference: '0.000' }
const waiting: StockAdjustment = { id: 'a1', medicine_name: 'Zyrofen 5 mg', batch_number: 'Z-1', quantity: '-3.000', balance_when_asked: '100.000', reason: 'Broken', status: 'PENDING', requested_by: 'someone', requested_by_name: 'Asha', requested_at: '2027-01-01T05:00:00Z', decided_by_name: null, decided_at: null, decision_note: null }

function open(role: string) {
  useAuthStore.setState({ user: { id: 'me', role, full_name: 'Me' } as never })
  render(<MemoryRouter initialEntries={['/pharmacy/stock']}><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <Routes><Route path="/pharmacy/stock" element={<StockPage />} /></Routes></QueryClientProvider></MemoryRouter>)
}

describe('Stock and movements (HMS-R056)', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    stock.locations.mockResolvedValue([{ id: 'p1', location_name: 'Main', active: true }])
    stock.batches.mockResolvedValue([batch, { ...batch, id: 'b2', batch_number: 'OLD', expiry_date: '2020-01-01', ledger_difference: '-2.000' }])
    stock.adjustments.mockResolvedValue([waiting])
    stock.movements.mockResolvedValue([{ id: 'm1', created_at: '2027-01-01T05:00:00Z', medicine_name: 'Zyrofen 5 mg', batch_number: 'Z-1', transaction_type: 'STOCK_ADJUSTMENT', quantity: '-3.000', previous_balance: '100', new_balance: '97', reason: 'Broken', performed_by_name: 'Asha', approved_by_name: 'Mohan' }])
  })

  it('asks for a correction with a direction, a quantity and a reason', async () => {
    stock.ask.mockResolvedValue(waiting)
    open('pharmacist')
    fireEvent.click(await screen.findByRole('button', { name: 'Correct batch Z-1' }))
    expect(screen.queryByRole('button', { name: 'Correct batch OLD' })).toBeNull()
    expect(screen.getByText('Movements add up to 102')).toBeTruthy()
    const dialog = within(screen.getByRole('dialog'))
    const send = dialog.getByRole('button', { name: 'Ask for approval' }) as HTMLButtonElement
    fireEvent.change(dialog.getByLabelText('What is wrong?'), { target: { value: 'out' } })
    fireEvent.change(dialog.getByLabelText('How many less?'), { target: { value: '91' } })
    fireEvent.change(dialog.getByLabelText('Reason'), { target: { value: 'Broken strips' } })
    expect(dialog.getByText('At most 90 can be taken out.')).toBeTruthy()
    expect(send.disabled).toBe(true)
    fireEvent.change(dialog.getByLabelText('How many less?'), { target: { value: '3' } })
    expect(dialog.getByText('New stock: 97')).toBeTruthy()
    fireEvent.click(send)
    expect(await screen.findByText(/Sent for approval/)).toBeTruthy()
    expect(stock.ask.mock.calls[0][0]).toMatchObject({ inventory_batch_id: 'b1', quantity: '-3', reason: 'Broken strips' })
  })

  it('lets a manager approve what another person asked, and refuse only with a reason', async () => {
    stock.decide.mockResolvedValue({ ...waiting, status: 'REJECTED' })
    open('store_manager')
    fireEvent.click(await screen.findByRole('tab', { name: 'Corrections' }))
    expect(await screen.findByRole('button', { name: 'Approve the correction of batch Z-1' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Refuse the correction of batch Z-1' }))
    const refuse = screen.getByRole('button', { name: 'Refuse' }) as HTMLButtonElement
    expect(refuse.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Why is it refused?'), { target: { value: 'Count again' } })
    fireEvent.click(refuse)
    await waitFor(() => expect(stock.decide).toHaveBeenCalledWith('a1', false, 'Count again'))
  })

  it('offers only to withdraw your own request', async () => {
    stock.adjustments.mockResolvedValue([{ ...waiting, requested_by: 'me' }])
    open('store_manager')
    fireEvent.click(await screen.findByRole('tab', { name: 'Corrections' }))
    expect(await screen.findByRole('button', { name: /Withdraw/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull()
  })

  it('shows the movements of one batch with who asked and who approved', async () => {
    open('pharmacist')
    fireEvent.click(await screen.findByRole('button', { name: 'Movements of batch Z-1' }))
    expect(await screen.findByText('Approved by Mohan')).toBeTruthy()
    expect(stock.movements.mock.calls[0][1]).toMatchObject({ inventory_batch_id: 'b1' })
    fireEvent.click(screen.getByRole('button', { name: 'Show all medicines' }))
    await waitFor(() => expect(stock.movements.mock.lastCall?.[1].inventory_batch_id).toBeUndefined())
  })

  it('is for looking only for an operations manager', async () => {
    open('operations_manager')
    expect(await screen.findByRole('button', { name: 'Movements of batch Z-1' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Correct/ })).toBeNull()
    expect(screen.queryByRole('tab', { name: 'Corrections' })).toBeNull()
  })
})
