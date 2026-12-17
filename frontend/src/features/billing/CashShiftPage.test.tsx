import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CashShiftPage from './CashShiftPage'
import { cashShiftService } from '@/services/cashShiftService'

vi.mock('@/services/cashShiftService', () => ({
  cashShiftService: { current: vi.fn(), open: vi.fn(), close: vi.fn(), dayEnd: vi.fn() },
}))
vi.mock('@/features/auth/authStore', () => ({
  useAuthStore: (sel: (s: { user: { role: string } }) => unknown) => sel({ user: { role: 'receptionist' } }),
}))

const service = vi.mocked(cashShiftService)
const shift = {
  id: 'shift-1', user_id: 'u1', user_role: 'receptionist', status: 'OPEN' as const, opened_at: '2026-12-11T03:30:00Z',
  opening_float: '500.00', collections: { cash: '1200.00' }, collected_total: '1200.00',
}
const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <CashShiftPage />
  </QueryClientProvider>)

beforeEach(() => vi.clearAllMocks())
afterEach(cleanup)

describe('CashShiftPage (A-16)', () => {
  it('opens a shift with the opening float as an exact amount', async () => {
    service.current.mockResolvedValue(null)
    service.open.mockResolvedValue(shift)
    renderPage()
    fireEvent.change(await screen.findByLabelText('Opening float'), { target: { value: '500.50' } })
    fireEvent.click(screen.getByRole('button', { name: 'Open shift' }))
    await waitFor(() => expect(service.open).toHaveBeenCalledWith('500.50'))
    expect(service.dayEnd).not.toHaveBeenCalled()
  })

  it('closes the shift with counted amounts and shows a refusal', async () => {
    service.current.mockResolvedValue(shift)
    service.close.mockRejectedValue({ response: { data: { detail: 'Counted totals differ from the system: remarks are required' } } })
    renderPage()
    expect(await screen.findByText(/₹1200.00 \+ float/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Counted cash'), { target: { value: '1650' } })
    fireEvent.click(screen.getByRole('button', { name: 'Close shift' }))
    await waitFor(() => expect(service.close).toHaveBeenCalledWith('shift-1', { cash: '1650' }, undefined))
    expect(await screen.findByRole('alert')).toHaveTextContent('remarks are required')
  })

  it('shows refunds handed back during the shift against their mode (A-50)', async () => {
    service.current.mockResolvedValue({ ...shift, refunds: { cash: '300.00' }, refunded_total: '300.00' })
    renderPage()
    const row = (await screen.findByText(/₹1200.00 \+ float/)).closest('tr')!
    expect(row).toHaveTextContent('− ₹300.00')
    expect(screen.getByLabelText('Counted upi').closest('tr')).toHaveTextContent('—')
  })
})
