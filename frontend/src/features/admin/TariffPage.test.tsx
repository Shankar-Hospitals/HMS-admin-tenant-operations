import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { localDay } from '@/lib/localDay'
import { departmentService } from '@/services/clinicalService'
import { tariffService, type TariffService } from '@/services/tariffService'
import TariffPage from './TariffPage'

vi.mock('@/services/clinicalService', () => ({ departmentService: { list: vi.fn(), update: vi.fn() } }))
vi.mock('@/services/tariffService', () => ({ tariffService: {
  services: vi.fn(), addService: vi.fn(), updateService: vi.fn(), prices: vi.fn(), changePrice: vi.fn(), plans: vi.fn(), addPlan: vi.fn(),
  updatePlan: vi.fn(), rules: vi.fn(), saveRules: vi.fn(),
} }))
const tariff = vi.mocked(tariffService)
const departments = vi.mocked(departmentService)

const service: TariffService = { id: 's1', code: 'DRS', name: 'Dressing', category: 'procedure', gst_rate: '18.00', is_active: true, price: '120.00' }
const general = { id: 'p0', code: 'GENERAL', name: 'General', plan_type: 'general', is_default: true, is_active: true }
const shift = (days: number) => { const d = new Date(); d.setDate(d.getDate() + days); return localDay(d) }
const price = (id: string, amount: string, effective_from: string, effective_to: string | null) => ({ id, service_id: 's1', rate_plan_id: 'p0', price: amount, effective_from, effective_to })

const open = (tab?: string) => {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><TariffPage /></QueryClientProvider>)
  if (tab) fireEvent.click(screen.getByRole('tab', { name: tab }))
}
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

describe('Services and prices (HMS-R043)', () => {
  afterEach(cleanup)
  beforeEach(() => {
    vi.clearAllMocks()
    tariff.services.mockResolvedValue([service])
    tariff.plans.mockResolvedValue([general])
    tariff.prices.mockResolvedValue([price('a', '100.00', shift(-30), shift(-1)), price('b', '120.00', shift(0), shift(4)), price('c', '150.00', shift(5), null)])
    tariff.changePrice.mockResolvedValue({} as never)
    tariff.rules.mockResolvedValue({ typed_charges: 'billing', online_refunds: 'manual', lab_payment: 'first' })
    departments.list.mockResolvedValue([{ id: 'd1', name: 'Medicine', is_active: true, payment_rule: 'warn' }])
    departments.update.mockResolvedValue({} as never)
  })

  it('shows the price history and sets a price from a day', async () => {
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Prices of Dressing' }))
    const rows = await within(screen.getByRole('dialog')).findAllByRole('row')
    expect(rows.slice(1).map(r => r.textContent)).toEqual([expect.stringMatching(/150.00.*Starts later/), expect.stringMatching(/120.00.*In force/), expect.stringMatching(/100.00.*Ended/)])
    const set = screen.getByRole('button', { name: 'Set the price' })
    type('Price before GST (₹)', '135.50')
    expect(screen.getByLabelText('Applies from')).toHaveValue(shift(1))
    type('Applies from', shift(-1))
    expect(set).toBeDisabled()
    type('Applies from', shift(2))
    fireEvent.click(set)
    expect(await screen.findByText('The price is set.')).toBeInTheDocument()
    expect(tariff.changePrice).toHaveBeenCalledWith('s1', { rate_plan_id: 'p0', price: '135.50', effective_from: shift(2) })
  })

  it('goes from a new service straight to its first price, from today', async () => {
    tariff.addService.mockResolvedValue({ ...service, id: 's9', name: 'ECG', price: null })
    tariff.prices.mockResolvedValue([])
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Add a service' }))
    type('Name', 'ECG')
    type('Code (shown on bills)', 'ECG')
    fireEvent.click(screen.getByRole('button', { name: 'Save and set the price' }))
    expect(await screen.findByRole('dialog', { name: 'Prices of ECG' })).toBeInTheDocument()
    expect(tariff.addService).toHaveBeenCalledWith({ code: 'ECG', name: 'ECG', category: 'procedure', gst_rate: '0', sac_hsn: null })
    expect(screen.getByLabelText('Applies from')).toHaveValue(shift(0))
  })

  it('leaves the name of a doctor\'s consultation to the doctor', async () => {
    tariff.services.mockResolvedValue([{ ...service, doctor_id: 'doc' }])
    tariff.updateService.mockResolvedValue(service)
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'Edit Dressing' }))
    expect(screen.getByLabelText('Name')).toBeDisabled()
    type('GST (%)', '5')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(tariff.updateService).toHaveBeenCalledWith('s1', { gst_rate: '5', sac_hsn: null }))
  })

  it('sets the payment rule of a department and who may type charges', async () => {
    open('Billing rules')
    fireEvent.change(await screen.findByLabelText('Medicine'), { target: { value: 'block' } })
    await waitFor(() => expect(departments.update).toHaveBeenCalledWith('d1', { payment_rule: 'block' }))
    fireEvent.change(screen.getByLabelText('Who may type a charge, or another price'), { target: { value: 'counter' } })
    await waitFor(() => expect(tariff.saveRules).toHaveBeenCalledWith({ typed_charges: 'counter' }))
  })

  it('keeps the general plan in use', async () => {
    tariff.plans.mockResolvedValue([general, { ...general, id: 'p1', name: 'Acme', plan_type: 'corporate', is_default: false }])
    tariff.updatePlan.mockResolvedValue({} as never)
    open('Rate plans')
    fireEvent.click(await screen.findByRole('button', { name: 'Switch off Acme' }))
    await waitFor(() => expect(tariff.updatePlan).toHaveBeenCalledWith('p1', { is_active: false }))
    expect(screen.queryByRole('button', { name: 'Switch off General' })).toBeNull()
  })
})
