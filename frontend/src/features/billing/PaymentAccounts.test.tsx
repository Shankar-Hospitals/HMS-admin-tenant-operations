/** HMS-R044: a bill per payment account, paying online from the bill page, and what became of an online refund. */
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { billingService } from '@/services/clinicalService'
import { cashShiftService } from '@/services/cashShiftService'
import { integrationService } from '@/services/integrationService'
import { tariffService } from '@/services/tariffService'
import { visitService } from '@/services/visitService'
import { useAuthStore } from '@/features/auth/authStore'
import IntegrationsAdminPage from '@/features/admin/IntegrationsAdminPage'
import TariffPage from '@/features/admin/TariffPage'
import type { Invoice } from '@/types/common'
import BillHistory from './BillHistory'
import BillingPage from './BillingPage'
import CashShiftPage from './CashShiftPage'

vi.mock('@/features/procedures/ProcedurePanels', () => ({ ProceduresToBill: () => null }))
vi.mock('@/features/opinions/OpinionDesk', () => ({ default: () => null }))

const bill = (over: Partial<Invoice> = {}) => ({
  id: 'main', visit_id: 'v', line_items: [], subtotal: 500, discount: 0, tax: 0, total: 500, paid_amount: 0, balance: 500, status: 'pending', source: 'visit', refunded_amount: '0.00', ...over,
}) as Invoice
const lab = bill({ id: 'lab', source: 'visit_lab', total: 300, balance: 300 })
const show = (page: React.ReactNode, path = '/') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter initialEntries={[path]}>{page}</MemoryRouter></QueryClientProvider>)
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const as = (role: string, online = true) => useAuthStore.setState({ user: { id: 'me', role } as never, hasFeature: () => online })

const before = useAuthStore.getState()
afterEach(() => { cleanup(); vi.restoreAllMocks(); useAuthStore.setState(before, true) })
beforeEach(() => {
  as('billing_officer')
  vi.spyOn(visitService, 'get').mockResolvedValue({ id: 'v', patient_name: 'Leela Kumar' } as never)
  vi.spyOn(billingService, 'listByVisit').mockResolvedValue([bill(), lab])
  vi.spyOn(billingService, 'getOpenBill').mockResolvedValue(bill())
  vi.spyOn(billingService, 'listApprovals').mockResolvedValue([])
  vi.spyOn(billingService, 'payments').mockResolvedValue([])
  vi.spyOn(billingService, 'creditNotes').mockResolvedValue([])
})

describe('bills of more than one account', () => {
  it('names the bill and leads to the other one that is still to pay', async () => {
    show(<BillingPage />, '/billing?visitId=v&invoiceId=main')
    const others = await screen.findByRole('region', { name: 'Other bills of this visit' })
    fireEvent.click(within(others).getByRole('link', { name: 'Lab bill: ₹300.00' }))
    expect(await screen.findByRole('button', { name: 'Confirm Payment — ₹300.00' })).toBeInTheDocument()
    expect(screen.getByText('Lab bill')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Hospital bill: ₹500.00' })).toBeInTheDocument()
  })

  it('sends a bill to the payment screen, then looks for the payment', async () => {
    const resend = vi.spyOn(billingService, 'resendPos').mockResolvedValue({ ...lab, razorpay_order_id: 'order_1' })
    const sync = vi.spyOn(billingService, 'syncPayment').mockResolvedValue({ ...lab, status: 'paid', balance: 0, paid_amount: 300, razorpay_order_id: 'order_1' })
    show(<BillingPage />, '/billing?visitId=v&invoiceId=lab')
    fireEvent.click(await screen.findByRole('button', { name: 'Take ₹300.00 on the payment screen' }))
    expect(await screen.findByText(/The patient can pay on the payment screen now/)).toBeInTheDocument()
    expect(resend).toHaveBeenCalledWith('lab')
    press('Check for the payment')
    await screen.findByText('Payment Received')
    expect(sync).toHaveBeenCalledTimes(1)
  })

  it('offers no online payment without that feature', async () => {
    as('billing_officer', false)
    show(<BillingPage />, '/billing?visitId=v&invoiceId=lab')
    await screen.findByRole('button', { name: 'Confirm Payment — ₹300.00' })
    expect(screen.queryByRole('button', { name: /payment screen/ })).toBeNull()
  })
})

describe('an online refund', () => {
  const note = (status: string) => ({ id: 'n', credit_note_number: 'CN-1', reason: 'x', total: '500.00', refund_amount: '500.00', refund_method: 'razorpay', lines: [],
    refunds: [{ id: 'r', amount: '500.00', status, failure: status === 'failed' ? 'Razorpay: not enough balance' : null }] })

  it('that failed says why and can be sent again or closed', async () => {
    vi.spyOn(billingService, 'creditNotes').mockResolvedValue([note('failed')])
    const retry = vi.spyOn(billingService, 'retryRefund').mockResolvedValue({} as never)
    const byHand = vi.spyOn(billingService, 'refundReturnedByHand').mockResolvedValue({} as never)
    show(<BillHistory invoice={bill()} />)
    expect(await screen.findByText(/was not returned. Razorpay: not enough balance/)).toBeInTheDocument()
    press('Send again')
    await waitFor(() => expect(retry).toHaveBeenCalledWith('r'))
    press('Returned another way')
    fireEvent.change(screen.getByLabelText(/How was it returned/), { target: { value: 'Bank transfer' } })
    press('Save')
    await waitFor(() => expect(byHand).toHaveBeenCalledWith('r', 'Bank transfer'))
  })

  it('shows reception that it is under way, without buttons', async () => {
    as('receptionist')
    vi.spyOn(billingService, 'creditNotes').mockResolvedValue([note('pending')])
    show(<BillHistory invoice={bill()} />)
    expect(await screen.findByText('₹500.00 is on its way back through Razorpay.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })
})

describe('reports and set-up', () => {
  const report = (...accounts: string[]) => ({ date: '2026-12-31', open_shifts: 0, shifts: [], collections_by_mode: {}, collections_by_user: {}, collections_total: '0', total_variance: '0', not_in_shift_by_mode: {}, not_in_shift_total: '0',
    accounts: accounts.map(account => ({ account, collected: '900.00', collected_online: '600.00', refunded: '100.00', refunded_online: '0.00', net: '800.00' })) })

  it.each([[['hospital', 'lab'], true], [['hospital'], false]])('splits the day-end report by account: %s', async (accounts, split) => {
    vi.spyOn(cashShiftService, 'current').mockResolvedValue(null)
    vi.spyOn(cashShiftService, 'dayEnd').mockResolvedValue(report(...accounts))
    show(<CashShiftPage />)
    await screen.findByText(/Day-end report/)
    expect(!!screen.queryByText('By payment account')).toBe(split)
    if (split) expect(screen.getByRole('row', { name: /Lab.*900.*600.*100.*800/ })).toBeInTheDocument()
  })

  it('lets the hospital admin choose who sends online refunds', async () => {
    as('hospital_admin')
    vi.spyOn(tariffService, 'rules').mockResolvedValue({ typed_charges: 'billing', online_refunds: 'manual', lab_payment: 'first' })
    const save = vi.spyOn(tariffService, 'saveRules').mockResolvedValue(undefined)
    show(<TariffPage />)
    fireEvent.click(await screen.findByRole('tab', { name: 'Billing rules' }))
    fireEvent.change(await screen.findByLabelText('Who sends the money back'), { target: { value: 'automatic' } })
    await waitFor(() => expect(save.mock.calls[0][0]).toEqual({ online_refunds: 'automatic' }))
  })

  it('tests a live payment account before it can be enabled', async () => {
    const connection = { id: 'c', provider: 'razorpay_lab', capability: 'payment', environment: 'LIVE', status: 'DISABLED', connection_name: 'Lab account', public_configuration: {}, endpoint_id: 'razorpay_lab-1' }
    vi.spyOn(integrationService, 'providers').mockResolvedValue([])
    vi.spyOn(integrationService, 'communicationRoutes').mockResolvedValue({ SMS: null, WHATSAPP: null })
    const list = vi.spyOn(integrationService, 'connections').mockResolvedValue([connection])
    const test = vi.spyOn(integrationService, 'test').mockResolvedValueOnce({ success: false, error: 'Razorpay did not accept these keys' })
    const enable = vi.spyOn(integrationService, 'enable').mockResolvedValue({} as never)
    show(<IntegrationsAdminPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Test' }))
    expect(await screen.findByText('Razorpay did not accept these keys')).toBeInTheDocument()
    test.mockResolvedValueOnce({ success: true, error: null })
    list.mockResolvedValue([{ ...connection, status: 'TEST' }])
    press('Test')
    await screen.findByText(/You can enable this account now/)
    press('Enable')
    await waitFor(() => expect(enable).toHaveBeenCalledWith('razorpay_lab', 'LIVE'))
    press('View details')
    expect(screen.getByText(/integrations\/webhooks\/razorpay\/razorpay_lab-1/)).toBeInTheDocument()
  })
})
