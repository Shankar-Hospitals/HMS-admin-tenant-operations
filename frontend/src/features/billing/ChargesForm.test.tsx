import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import { billingService } from '@/services/clinicalService'
import { tariffService, type CatalogueItem } from '@/services/tariffService'
import type { Invoice, Visit } from '@/types/common'
import ChargesForm from './ChargesForm'

vi.mock('@/services/clinicalService', () => ({ billingService: { createInvoice: vi.fn() } }))
vi.mock('@/services/tariffService', () => ({ tariffService: { catalogue: vi.fn(), plans: vi.fn(), setVisitPlan: vi.fn() } }))
const tariff = vi.mocked(tariffService)
const billing = vi.mocked(billingService)

const visit = { id: 'v1', doctor_id: 'd1' } as Visit
const item = (over: Partial<CatalogueItem>): CatalogueItem => ({ id: 's1', code: 'DR-1', name: 'Consultation Dr One', category: 'consultation', gst_rate: '0.00', doctor_id: 'd1', price: '500.00', ...over })
const dressing = item({ id: 's2', code: 'DRS', name: 'Dressing', category: 'procedure', doctor_id: null, gst_rate: '18.00', price: '120.00' })
const unpriced = item({ id: 's3', code: 'NEB', name: 'Nebuliser', category: 'procedure', doctor_id: null, price: null })
const added = vi.fn()

const open = (openBill: Invoice | null = null) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ChargesForm visit={visit} openBill={openBill} onAdded={added} />
  </QueryClientProvider>,
)
const submit = () => screen.getByRole('button', { name: 'Add charges and go to payment' })
const sent = () => billing.createInvoice.mock.calls[0][0]

describe('ChargesForm (HMS-R043)', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    useAuthStore.setState({ user: { role: 'receptionist' } as never })
    tariff.catalogue.mockResolvedValue({ rate_plan_id: null, may_type_charges: false, items: [item({}), dressing, unpriced] })
    tariff.plans.mockResolvedValue([{ id: 'p0', code: 'GENERAL', name: 'General', plan_type: 'general', is_default: true, is_active: true }])
    billing.createInvoice.mockResolvedValue({ id: 'b1' } as never)
  })

  it('starts with the doctor\'s fee, adds a service with a quantity, and leaves the price to the server', async () => {
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Add Dressing' }))
    fireEvent.change(screen.getByLabelText('Quantity, line 2'), { target: { value: '2' } })
    expect(screen.getAllByText('₹740.00')).toHaveLength(2)
    fireEvent.click(submit())
    await waitFor(() => expect(added).toHaveBeenCalled())
    expect(sent()).toEqual({ visit_id: 'v1', discount: 0, line_items: [{ service_id: 's1', qty: 1 }, { service_id: 's2', qty: 2 }] })
  })

  it('does not offer the fee twice, nor typing a charge to someone who may not', async () => {
    open({ line_items: [{ description: 'Fee', amount: 500, source: 'consultation' }] } as Invoice)
    await screen.findByText('Nothing chosen yet.')
    expect(submit()).toBeDisabled()
    expect(await screen.findByRole('button', { name: 'Add Nebuliser' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: /Type a charge/ })).toBeNull()
  })

  it('lets someone with the right type a charge and the price of a service without one', async () => {
    tariff.catalogue.mockResolvedValue({ rate_plan_id: null, may_type_charges: true, items: [unpriced] })
    open()
    fireEvent.click(await screen.findByRole('button', { name: /Type a charge/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Nebuliser' }))
    expect(submit()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Charge, line 1'), { target: { value: 'Ambulance' } })
    fireEvent.change(screen.getByLabelText('Amount, line 1'), { target: { value: '300' } })
    fireEvent.change(screen.getByLabelText('Amount, line 2'), { target: { value: '80' } })
    fireEvent.change(screen.getByLabelText('Discount (₹)'), { target: { value: '400' } })
    expect(submit()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Discount (₹)'), { target: { value: '30' } })
    fireEvent.click(submit())
    await waitFor(() => expect(billing.createInvoice).toHaveBeenCalled())
    expect(sent()).toMatchObject({ discount: 30, line_items: [{ description: 'Ambulance', amount: 300, qty: 1 }, { service_id: 's3', amount: 80, qty: 1 }] })
  })

  it('takes the prices of the rate plan billing chooses', async () => {
    useAuthStore.setState({ user: { role: 'billing_officer' } as never })
    const general = { id: 'p0', code: 'GENERAL', name: 'General', plan_type: 'general', is_default: true, is_active: true }
    tariff.plans.mockResolvedValue([general, { ...general, id: 'p1', name: 'Acme', is_default: false }])
    tariff.setVisitPlan.mockImplementation(async () => {
      tariff.catalogue.mockResolvedValue({ rate_plan_id: 'p1', may_type_charges: true, items: [item({ price: '350.00' })] })
    })
    open()
    expect(await screen.findAllByText('₹500.00')).not.toHaveLength(0)
    fireEvent.change(await screen.findByLabelText('Rate plan of the patient'), { target: { value: 'p1' } })
    await waitFor(() => expect(screen.getAllByText('₹350.00')).toHaveLength(4))      // list, line, subtotal, total
    expect(tariff.setVisitPlan).toHaveBeenCalledWith('v1', 'p1')
  })

  it('says why the charges were refused', async () => {
    billing.createInvoice.mockRejectedValue({ request: {}, response: { status: 422, data: { detail: 'Dressing has no price today' } } })
    open()
    await screen.findByLabelText('Quantity, line 1')
    fireEvent.click(submit())
    expect(await screen.findByRole('alert')).toHaveTextContent('Dressing has no price today')
    expect(added).not.toHaveBeenCalled()
  })
})
