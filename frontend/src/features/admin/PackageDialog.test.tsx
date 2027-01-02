import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { departmentService } from '@/services/clinicalService'
import { tariffService, type TariffService } from '@/services/tariffService'
import PackageDialog from './PackageDialog'

vi.mock('@/services/clinicalService', () => ({ departmentService: { list: vi.fn() } }))
vi.mock('@/services/tariffService', () => ({ tariffService: { package: vi.fn(), savePackage: vi.fn(), services: vi.fn() } }))
const tariff = vi.mocked(tariffService)
const entry = (id: string, name: string, category: string, more = {}): TariffService => ({ id, code: id, name, category, gst_rate: '0', is_active: true, ...more })
const close = vi.fn()

describe('Parts of a package (HMS-R053)', () => {
  afterEach(cleanup)
  beforeEach(async () => {
    vi.clearAllMocks()
    tariff.package.mockResolvedValue({ valid_days: 30, doctor_amount: '0.00', doctor_less: null, parts: [{ service_id: 'cbc', department_id: null, qty: 1, kind: 'lab', name: 'CBC' }] })
    tariff.savePackage.mockResolvedValue({} as never)
    tariff.services.mockResolvedValue([entry('cbc', 'CBC', 'lab', { lab_test_id: 't1' }), entry('ecg', 'ECG', 'procedure'), entry('pk2', 'Other package', 'package'), entry('con', 'Loose consultation', 'consultation')])
    vi.mocked(departmentService.list).mockResolvedValue([{ id: 'd1', name: 'Medicine', is_active: true, payment_rule: 'warn' }])
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><PackageDialog service={entry('pk', 'Basic check-up', 'package')} onClose={close} /></QueryClientProvider>)
    await screen.findByText('CBC')
  })

  it('adds a procedure and a department, and saves them with the days', async () => {
    fireEvent.change(screen.getByLabelText('Add a lab test, a procedure or a doctor'), { target: { value: 'ec' } })
    fireEvent.click(await screen.findByRole('button', { name: 'Add ECG' }))
    await screen.findByRole('option', { name: 'Medicine' })
    fireEvent.change(screen.getByLabelText('Or a consultation with any doctor of a department'), { target: { value: 'd1' } })
    fireEvent.change(screen.getByLabelText('How many: Consultation, Medicine'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Days the patient has for the consultations'), { target: { value: '60' } })
    fireEvent.change(screen.getByLabelText('Amount (₹)'), { target: { value: '250' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save the parts' }))
    await waitFor(() => expect(close).toHaveBeenCalled())
    expect(tariff.savePackage).toHaveBeenCalledWith('pk', { valid_days: 60, doctor_amount: '250', doctor_less: null, parts: [
      expect.objectContaining({ service_id: 'cbc', qty: 1 }), expect.objectContaining({ service_id: 'ecg', qty: 1 }), expect.objectContaining({ department_id: 'd1', qty: 2 })] })
  })

  it('can give the doctor the usual fee reduced by a percentage', async () => {
    fireEvent.change(screen.getByLabelText('A consultant gets for each consultation'), { target: { value: 'less' } })
    const less = screen.getByLabelText('Reduced by (%)')
    fireEvent.change(less, { target: { value: '120' } })
    expect(screen.getByText('Enter 0 to 100.')).toBeInTheDocument()
    fireEvent.change(less, { target: { value: '20' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save the parts' }))
    await waitFor(() => expect(tariff.savePackage).toHaveBeenCalledWith('pk', expect.objectContaining({ doctor_amount: '0', doctor_less: '20' })))
  })

  it('offers only what can be a part, and refuses wrong numbers', async () => {
    fireEvent.change(screen.getByLabelText('Add a lab test, a procedure or a doctor'), { target: { value: 'co' } })
    await screen.findByRole('button', { name: 'Add ECG' })
    for (const name of ['Add CBC', 'Add Other package', 'Add Loose consultation']) expect(screen.queryByRole('button', { name })).toBeNull()
    fireEvent.change(screen.getByLabelText('Days the patient has for the consultations'), { target: { value: '0' } })
    expect(screen.getByRole('button', { name: 'Save the parts' })).toBeDisabled()
  })

  it('says what a package without parts does', () => {
    fireEvent.click(screen.getByRole('button', { name: 'Remove CBC' }))
    expect(screen.getByText(/plain charge and orders nothing/)).toBeInTheDocument()
  })
})
