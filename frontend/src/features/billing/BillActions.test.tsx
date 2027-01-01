import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { billingService } from '@/services/clinicalService'
import { visitService } from '@/services/visitService'
import { useAuthStore } from '@/features/auth/authStore'
import type { Invoice } from '@/types/common'
import BillActions from './BillActions'
import BillingApprovalsPage from './BillingApprovalsPage'
import DiscountLimitsPage from './DiscountLimitsPage'
import VisitStatementView from './VisitStatementView'

vi.mock('@/services/visitService', () => ({ visitService: { get: vi.fn() } }))
vi.mock('@/services/clinicalService', () => ({
  billingService: { listApprovals: vi.fn(), decideApproval: vi.fn(), payments: vi.fn(), creditNotes: vi.fn(), lines: vi.fn(), returnMoney: vi.fn(),
    cancel: vi.fn(), requestDiscount: vi.fn(), discountLimits: vi.fn(), setDiscountLimit: vi.fn(), statement: vi.fn() },
}))
vi.mock('@/services/tariffService', () => ({ tariffService: { rules: vi.fn(async () => ({ typed_charges: 'billing', online_refunds: 'manual', lab_payment: 'first' })) } }))
const billing = vi.mocked(billingService)
const changed = vi.fn()

const bill = (over: Partial<Invoice> = {}) => ({
  id: 'inv-1', visit_id: 'visit-1', line_items: [], subtotal: 500, discount: 0, tax: 0, total: 500, paid_amount: 0, balance: 500, status: 'pending', source: 'visit', refunded_amount: '0.00', ...over,
}) as Invoice
const paid = (over: Partial<Invoice> = {}) => bill({ status: 'paid', paid_amount: 500, balance: 0, ...over })
const line = (id: string, total: string) => ({ id, line_no: 1, description: `Service ${id}`, qty: '1', rate: total, discount: '0', gst_rate: '0', total })

const as = (role: string, ...extraRoles: string[]) => useAuthStore.setState({ user: { id: 'me', role, extraRoles } as never })
const wrap = (page: React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{page}</MemoryRouter></QueryClientProvider>)
const show = (invoice: Invoice) => wrap(<BillActions invoice={invoice} onChanged={changed} />)
const buttons = () => screen.queryAllByRole('button').map(b => b.textContent)
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  as('billing_officer')
  billing.listApprovals.mockResolvedValue([])
  billing.discountLimits.mockResolvedValue([{ role: 'billing_officer', max_percent: '10.00', max_amount: '500.00' }])
  billing.lines.mockResolvedValue([line('a', '300.00'), line('b', '200.00')])
  billing.creditNotes.mockResolvedValue([])
  billing.payments.mockResolvedValue([{ id: 'p', amount: 500, payment_method: 'cash', status: 'captured', paid_at: '2026-12-29T06:00:00Z' }])
})

describe('Changes to a bill (HMS-R042)', () => {
  it('offers each role only what it may do, by the state of the bill', () => {
    const seen = (invoice: Invoice) => { show(invoice); const names = buttons(); cleanup(); return names }
    expect(seen(bill())).toEqual(['Give a discount', 'Cancel bill'])
    expect(seen(bill({ status: 'partially_paid', paid_amount: 100, balance: 400 }))).toEqual(['Give a discount', 'Return money'])
    expect(seen(paid())).toEqual(['Return money'])
    expect(seen(paid({ status: 'refunded', refunded_amount: '500.00' }))).toEqual([])
    expect(seen(bill({ status: 'cancelled' }))).toEqual([])
    expect(seen(bill({ source: 'pharmacy_dispense' }))).toEqual(['Cancel bill'])
    as('receptionist')
    expect(seen(bill())).toEqual(['Give a discount'])
    expect(seen(paid())).toEqual([])
    as('receptionist', 'billing_officer')
    expect(seen(paid())).toEqual(['Return money'])
  })

  it('returns part of a paid bill, never more than is left on a line', async () => {
    billing.creditNotes.mockResolvedValue([{ id: 'n', credit_note_number: 'CN-000001', reason: 'x', total: '50.10', lines: [{ invoice_line_id: 'a', description: '', total: '50.10' }] }])
    billing.returnMoney.mockResolvedValue({ id: 'n2', credit_note_number: 'CN-000002', reason: 'x', total: '120.20', refund_amount: '120.20', refund_method: 'cash', lines: [] })
    show(paid({ refunded_amount: '50.10' }))
    press('Return money')
    expect(await screen.findByLabelText('Everything: ₹449.90')).toBeChecked()
    fireEvent.click(screen.getByLabelText('A part of it'))
    type('Service a (up to ₹249.90)', '249.91')
    type('Why is the money returned?', 'Dressing not done')
    expect(screen.getByRole('button', { name: /^Return ₹/ })).toBeDisabled()
    type('Service a (up to ₹249.90)', '20.10')
    type('Service b (up to ₹200.00)', '100.10')
    type('Give it back by', 'cash')
    press('Return ₹120.20')
    expect(await screen.findByText(/Return ₹120.20 to the patient \(Cash\). Credit note CN-000002/)).toBeInTheDocument()
    expect(billing.returnMoney).toHaveBeenCalledWith('inv-1', { reason: 'Dressing not done', refund_method: 'cash', expected_refunded: '50.10',
      lines: [{ invoice_line_id: 'a', amount: '20.10' }, { invoice_line_id: 'b', amount: '100.10' }] })
    expect(changed).toHaveBeenCalled()
  })

  it('closes a part-paid bill by returning what was paid, and says what online money needs', async () => {
    billing.payments.mockResolvedValue([{ id: 'p', amount: 100, payment_method: 'upi', gateway: 'razorpay', status: 'captured', paid_at: '2026-12-29T06:00:00Z' }])
    billing.returnMoney.mockResolvedValue({ id: 'n', credit_note_number: 'CN-000003', reason: 'x', total: '500.00', refund_amount: '100.00', refund_method: 'razorpay', lines: [] })
    show(bill({ status: 'partially_paid', paid_amount: 100, balance: 400 }))
    press('Return money')
    expect(await screen.findByText(/nothing more is owed/)).toBeInTheDocument()
    expect(screen.queryByLabelText('A part of it')).toBeNull()
    expect(screen.getByText(/has to be sent back in Razorpay/)).toBeInTheDocument()
    type('Why is the money returned?', 'Patient left')
    press('Return ₹100.00')
    await waitFor(() => expect(billing.returnMoney).toHaveBeenCalledWith('inv-1', { reason: 'Patient left', expected_refunded: '0.00' }))
  })

  it('does not send a refund again after no answer', async () => {
    billing.returnMoney.mockRejectedValue({ request: {} })
    show(paid())
    press('Return money')
    await screen.findByLabelText(/^Everything/)
    type('Why is the money returned?', 'Patient left')
    press('Return ₹500.00')
    expect(await screen.findByRole('alert')).toHaveTextContent('may or may not be saved')
    expect(screen.getByRole('button', { name: 'Return ₹500.00' })).toBeDisabled()
    press('Go back')
    expect(changed).toHaveBeenCalled()      // the bill is read again
  })

  it('gives a discount within the limit and says when it waits', async () => {
    billing.requestDiscount.mockResolvedValue({ status: 'PENDING', amount: '100.00' } as never)
    show(bill())
    press('Give a discount')
    expect(await screen.findByText(/Up to 10% and ₹500.00/)).toBeInTheDocument()
    type('Discount in', 'percent')
    type('Discount (%)', '20')
    type('Why is the discount given?', 'Staff family')
    fireEvent.click(screen.getByRole('button', { name: 'Give discount' }))
    expect(await screen.findByText('The discount is above your limit and waits for approval.')).toBeInTheDocument()
    expect(billing.requestDiscount).toHaveBeenCalledWith('inv-1', { percent: 20, reason: 'Staff family' })
  })

  it('a billing officer asks to cancel, a hospital admin cancels', async () => {
    billing.cancel.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    show(bill())
    press('Cancel bill')
    type('Why is the bill cancelled?', 'Made twice')
    press('Ask to cancel')
    expect(await screen.findByText('A hospital admin has to approve cancelling this bill.')).toBeInTheDocument()
    cleanup()
    as('hospital_admin')
    show(bill())
    press('Cancel bill')
    type('Why is the bill cancelled?', 'Made twice')
    fireEvent.click(screen.getAllByRole('button', { name: 'Cancel bill' }).at(-1)!)
    expect(await screen.findByText('The bill was cancelled.')).toBeInTheDocument()
  })

  it('shows a waiting request instead of a second button', async () => {
    billing.listApprovals.mockResolvedValue([{ id: 'r', invoice_id: 'inv-1', kind: 'CANCELLATION', status: 'PENDING', reason: 'Made twice', requested_role: 'billing_officer', requested_at: '' }])
    show(bill())
    expect(await screen.findByText(/Cancelling this bill is waiting for approval. Reason: Made twice/)).toBeInTheDocument()
    expect(buttons()).toEqual(['Give a discount'])
  })
})

describe('Billing approvals (HMS-R042)', () => {
  const request = { id: 'r', invoice_id: 'inv-1', visit_id: 'visit-1', kind: 'DISCOUNT' as const, status: 'PENDING' as const, amount: '50.00', percent: '10.00', reason: 'Staff family',
    requested_by: 'other', requested_role: 'billing_officer', requested_at: '2026-12-29T06:00:00Z', patient_name: 'Leela Kumar', uhid: 'SSSH-00012', bill_total: '500.00' }

  it('names the patient and the bill, and offers a decision only to someone who may take it', async () => {
    billing.listApprovals.mockResolvedValue([request, { ...request, id: 'own', requested_by: 'me' }, { ...request, id: 'c', kind: 'CANCELLATION' }])
    wrap(<BillingApprovalsPage />)
    expect((await screen.findAllByRole('link', { name: 'Open the bill' }))[0]).toHaveAttribute('href', '/billing?visitId=visit-1&invoiceId=inv-1')
    expect(screen.getAllByText('SSSH-00012')).toHaveLength(3)
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(1)
    expect(screen.getByText('You asked for this, so someone else decides.')).toBeInTheDocument()
    expect(screen.getByText('A hospital admin decides on cancelling a bill.')).toBeInTheDocument()
  })
})

describe('Discount limits (HMS-R042)', () => {
  it('shows each role’s limit once it is loaded and saves a new one', async () => {
    billing.setDiscountLimit.mockResolvedValue({ role: 'billing_officer', max_percent: '15', max_amount: '500' })
    wrap(<DiscountLimitsPage />)
    const form = await screen.findByRole('form', { name: 'Billing Officer' })
    const [percent] = form.querySelectorAll('input')
    expect(percent).toHaveValue(10)
    fireEvent.change(percent, { target: { value: '101' } })
    expect(form.querySelector('button')).toBeDisabled()
    fireEvent.change(percent, { target: { value: '15' } })
    fireEvent.click(form.querySelector('button')!)
    expect(await screen.findByText('Saved.')).toBeInTheDocument()
    expect(billing.setDiscountLimit).toHaveBeenCalledWith('billing_officer', { max_percent: '15', max_amount: '500' })
  })
})

describe('Statement of the visit (HMS-R042)', () => {
  it('lists every bill with its lines and what is still to pay', async () => {
    vi.mocked(visitService.get).mockResolvedValue({ id: 'visit-1', patient_name: 'Leela Kumar' } as never)
    billing.statement.mockResolvedValue({ visit_id: 'visit-1', subtotal: '700.00', discount: '0.00', tax: '0.00', total: '700.00', paid_amount: '500.00', refunded_amount: '50.00', balance: '200.00', gst_summary: [],
      invoices: [{ id: 'i1', source: 'visit', status: 'paid', total: '500.00', paid_amount: '500.00', refunded_amount: '50.00', balance: '0.00', lines: [line('a', '500.00')] },
        { id: 'i2', source: 'pharmacy_dispense', status: 'pending', total: '200.00', paid_amount: '0.00', refunded_amount: '0.00', balance: '200.00', lines: [line('b', '200.00')] }] })
    wrap(<VisitStatementView visitId="visit-1" />)
    expect(await screen.findByText('Pharmacy bill')).toBeInTheDocument()
    expect(screen.getByText('Returned').nextSibling).toHaveTextContent('₹50.00')
    expect(screen.getByText('Still to pay').nextSibling).toHaveTextContent('₹200.00')
  })
})
