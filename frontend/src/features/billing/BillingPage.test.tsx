import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { billingService, type BillingWorkItem } from '@/services/clinicalService'
import { visitService } from '@/services/visitService'
import BillingPage from './BillingPage'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/features/procedures/ProcedurePanels', () => ({ ProceduresToBill: () => null }))
vi.mock('@/features/opinions/OpinionDesk', () => ({ default: () => null }))
vi.mock('@/services/visitService', () => ({ visitService: { get: vi.fn() } }))
vi.mock('@/services/clinicalService', () => ({
  billingService: { worklist: vi.fn(), dues: vi.fn(), listByVisit: vi.fn(), getOpenBill: vi.fn(), pay: vi.fn(), createInvoice: vi.fn(), syncPayment: vi.fn(),
    listApprovals: vi.fn(), payments: vi.fn(), creditNotes: vi.fn(), lines: vi.fn(), returnMoney: vi.fn(), cancel: vi.fn(),
    requestDiscount: vi.fn(), discountLimits: vi.fn(), statement: vi.fn() },
}))
const billing = vi.mocked(billingService)

const row = (over: Partial<BillingWorkItem> = {}): BillingWorkItem => ({
  id: 'inv-1', visit_id: 'visit-1', patient_name: 'Leela Kumar', uhid: 'SSSH-00012', token_no: 7, status: 'partially_paid',
  total: '500.00', paid_amount: '100.00', balance: '400.00', created_at: '2026-12-28T06:00:00Z', ...over,
})
const invoice = (id: string, visit: string, balance: number) => ({
  id, visit_id: visit, line_items: [], subtotal: balance, discount: 0, tax: 0, total: balance, paid_amount: 0, balance, status: 'pending', source: 'visit',
})

function open(path = '/billing') {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}><BillingPage /></MemoryRouter>
    </QueryClientProvider>,
  )
}
const search = (value: string) => fireEvent.change(screen.getByLabelText('Find a patient or bill'), { target: { value } })

describe('Billing home (HMS-R009)', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    billing.worklist.mockResolvedValue([])
    billing.listApprovals.mockResolvedValue([])
    billing.payments.mockResolvedValue([])
    billing.creditNotes.mockResolvedValue([])
    billing.dues.mockResolvedValue({ today_total: '1400.00', today_count: 2, older_total: '150.00', older_count: 1 })
    billing.getOpenBill.mockResolvedValue(null)
    vi.mocked(visitService.get).mockResolvedValue({ id: 'visit-1', patient_name: 'Leela Kumar' } as never)
    billing.listByVisit.mockImplementation(async visit => [invoice(visit === 'visit-1' ? 'inv-1' : 'inv-2', visit, visit === 'visit-1' ? 400 : 90)] as never)
  })

  it('shows what is still to collect and the bills behind each tab', async () => {
    open()
    expect(await screen.findByText('₹1,400.00')).toBeInTheDocument()
    expect(billing.worklist).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'unpaid', older: false }))
    fireEvent.click(screen.getByLabelText('From earlier days'))
    await waitFor(() => expect(billing.worklist).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'unpaid', older: true })))
    fireEvent.click(screen.getByRole('tab', { name: 'Paid today' }))
    await waitFor(() => expect(billing.worklist).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'paid', older: false })))
  })

  it('goes from a search straight to collecting the balance, and starts clean for the next patient', async () => {
    billing.worklist.mockImplementation(async ({ q }) => (q === '9000000091' ? [row()] : q === 'second' ? [row({ id: 'inv-2', visit_id: 'visit-2', patient_name: 'Second Patient', balance: '90.00' })] : []))
    billing.pay.mockResolvedValue({ ...invoice('inv-1', 'visit-1', 0), total: 400, status: 'paid', payment_method: 'cash' } as never)
    open()
    search('9000000091')
    fireEvent.click(await screen.findByRole('link', { name: 'Collect' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm Payment — ₹400.00' }))
    await screen.findByText('Payment Received')
    expect(billing.pay).toHaveBeenCalledWith('inv-1', { payment_method: 'cash', expected_paid: 0 })

    fireEvent.click(screen.getByRole('button', { name: 'New Billing' }))
    search('second')
    fireEvent.click(await screen.findByRole('link', { name: 'Collect' }))
    expect(await screen.findByRole('button', { name: 'Confirm Payment — ₹90.00' })).toBeInTheDocument()
    expect(screen.queryByText('Payment Received')).toBeNull()
  })

  it('offers to make a bill for a patient who has none, and nothing for a cancelled bill', async () => {
    billing.worklist.mockResolvedValue([row({ id: 'visit-1', status: 'no_bill' }), row({ id: 'x', status: 'cancelled' })])
    open()
    expect(await screen.findByRole('link', { name: 'Make bill' })).toHaveAttribute('href', '/billing?visitId=visit-1')
    expect(screen.queryByRole('link', { name: 'Collect' })).toBeNull()
  })

  it('shows an error with a retry, not an empty list, when the bills cannot be loaded', async () => {
    billing.worklist.mockRejectedValue(new Error('down'))
    open()
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(screen.queryByText('No unpaid bills.')).toBeNull()
  })

  it('does not offer insurance until claims exist', async () => {
    open('/billing?visitId=visit-1&invoiceId=inv-1')
    await screen.findByRole('button', { name: /^Confirm Payment/ })
    expect(screen.queryByRole('button', { name: /insurance/i })).toBeNull()
  })

  it('shows why a payment was refused, with the way to a cash shift (HMS-R010)', async () => {
    billing.pay.mockRejectedValue({ request: {}, response: { status: 409, data: { detail: 'Open a cash shift before collecting payments' } } })
    open('/billing?visitId=visit-1&invoiceId=inv-1')
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm Payment — ₹400.00' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Open a cash shift before collecting payments')
    expect(screen.getByRole('link', { name: 'Open cash shift' })).toHaveAttribute('href', '/cash-shift')
    expect(screen.queryByText('Payment Received')).toBeNull()
  })

  it('takes a split payment one part at a time (HMS-R042)', async () => {
    const after = (paid: number, status: string) => ({ ...invoice('inv-1', 'visit-1', 400 - paid), total: 400, paid_amount: paid, status }) as never
    billing.pay.mockResolvedValueOnce(after(150, 'partially_paid')).mockResolvedValueOnce(after(400, 'paid'))
    open('/billing?visitId=visit-1&invoiceId=inv-1')
    const amount = await screen.findByLabelText('Amount received now (₹)')
    fireEvent.change(amount, { target: { value: '401' } })
    expect(screen.getByRole('button', { name: /^Confirm Payment/ })).toBeDisabled()
    fireEvent.change(amount, { target: { value: '150' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Payment — ₹150.00' }))
    expect(await screen.findByText(/₹150.00 received by Cash/)).toBeInTheDocument()
    expect(billing.pay).toHaveBeenLastCalledWith('inv-1', { payment_method: 'cash', amount: 150, expected_paid: 0 })
    fireEvent.click(screen.getByRole('button', { name: /UPI/ }))
    fireEvent.change(screen.getByLabelText('Reference number (optional)'), { target: { value: ' T-77 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Payment — ₹250.00' }))
    await screen.findByText('Payment Received')
    expect(billing.pay).toHaveBeenLastCalledWith('inv-1', { payment_method: 'upi', transaction_reference: 'T-77', expected_paid: 150 })
  })

  it('lists money to return, and opens a refunded bill without asking for payment (HMS-R042)', async () => {
    billing.worklist.mockResolvedValue([row({ status: 'paid', balance: '0.00', refund_due: '200.00' })])
    billing.listByVisit.mockResolvedValue([{ ...invoice('inv-1', 'visit-1', 0), total: 400, paid_amount: 120, status: 'refunded', refunded_amount: '120.00' }] as never)
    open()
    fireEvent.click(await screen.findByRole('tab', { name: 'To return' }))
    await waitFor(() => expect(billing.worklist).toHaveBeenLastCalledWith(expect.objectContaining({ state: 'to_refund', older: false })))
    expect(await screen.findByText('Return ₹200.00')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('link', { name: 'Open' }))
    expect(await screen.findByText(/₹120.00 was returned to the patient/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Confirm Payment/ })).toBeNull()
  })

  it('does not claim a payment failed when HMS never answered', async () => {
    billing.pay.mockRejectedValue({ request: {} })
    open('/billing?visitId=visit-1&invoiceId=inv-1')
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm Payment — ₹400.00' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('may or may not be recorded')
  })
})
