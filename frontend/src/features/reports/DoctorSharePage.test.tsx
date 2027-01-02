import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useHasRole } from '@/lib/roles'
import { doctorShareService, type ShareStatement } from '@/services/doctorShareService'
import DoctorSharePage from './DoctorSharePage'

vi.mock('@/lib/roles', async original => ({ ...(await original<object>()), useHasRole: vi.fn() }))
vi.mock('@/services/doctorShareService', () => ({ doctorShareService: { terms: vi.fn(), saveTerms: vi.fn(), procedures: vi.fn(), saveProcedure: vi.fn(), statement: vi.fn(), mine: vi.fn(), close: vi.fn() } }))
const share = vi.mocked(doctorShareService)
const as = (role: string) => vi.mocked(useHasRole).mockImplementation((...roles: readonly string[]) => roles.includes(role))
const row = { doctor_id: 'd1', doctor_name: 'Dr. Test', patients: 1, fees: '500.00', consultation: '350.00', fixed: '0.00', procedure: '0.00', package: '0.00', share: '350.00' }
const line = { day: '2026-12-10', uhid: 'U-1', description: 'Consultation', kind: 'consultation' as const, fee: '500.00', share: '350.00' }
const statement = (more: Partial<ShareStatement> = {}): ShareStatement => ({ month: '2026-12-01', closed_at: null, can_close: true, total: '350.00', doctors: [row], lines: [], ...more })
const show = () => render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><DoctorSharePage /></QueryClientProvider></MemoryRouter>)

describe('Doctor share (HMS-R053)', () => {
  afterEach(() => { cleanup(); vi.useRealTimers() })
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers({ now: new Date(2027, 0, 5, 12), toFake: ['Date'] })
    share.statement.mockImplementation((_, doctor) => Promise.resolve(statement(doctor ? { lines: [line] } : {})))
  })

  it('opens on the month that is over, shows a doctor\'s charges, and closes with the total that was seen', async () => {
    as('billing_officer')
    share.close.mockResolvedValue(statement({ closed_at: '2027-01-05T06:00:00Z', can_close: false }))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Dr. Test' }))
    expect(await screen.findByText('U-1')).toBeTruthy()
    expect(share.statement).toHaveBeenLastCalledWith('2026-12-01', 'd1')
    fireEvent.click(screen.getByRole('button', { name: 'Back to all doctors' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Close the month' }))
    expect(screen.getByText(/cannot be opened again/)).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button', { name: 'Close the month' }).at(-1)!)
    await waitFor(() => expect(share.close).toHaveBeenCalledWith('2026-12-01', '350.00'))
  })

  it('lets the admin set the fixed amount and what the hospital keeps', async () => {
    as('hospital_admin')
    share.terms.mockResolvedValue([{ doctor_id: 'd1', doctor_name: 'Dr. Test', current: null, later: [] }])
    share.saveTerms.mockResolvedValue({} as never)
    show()
    fireEvent.click(screen.getByRole('button', { name: 'Doctors' }))
    expect(await screen.findByText('Not set, no share')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Change the share of Dr. Test' }))
    const save = screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Fixed amount a month (₹, 0 for none)'), { target: { value: '50000' } })
    fireEvent.change(screen.getByLabelText('After that the hospital keeps'), { target: { value: '250' } })
    fireEvent.change(screen.getByLabelText('Counted as'), { target: { value: 'percent' } })
    expect(save.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Counted as'), { target: { value: 'amount' } })
    fireEvent.click(save)
    await waitFor(() => expect(share.saveTerms).toHaveBeenCalledWith('d1', { effective_from: '2027-01-01', is_consultant: true, monthly_amount: '50000', guaranteed: true, hospital_kind: 'amount', hospital_part: '250' }))
  })

  it('gives a resident nothing, and a procedure a part of its own', async () => {
    as('hospital_admin')
    share.terms.mockResolvedValue([{ doctor_id: 'd1', doctor_name: 'Dr. Test', later: [], current: { effective_from: '2026-12-01', is_consultant: true, monthly_amount: '50000.00', guaranteed: true, hospital_kind: 'amount', hospital_part: '250.00' } }])
    share.procedures.mockResolvedValue([{ service_id: 's1', name: 'ECG', code: 'E', current: null, later: [] }])
    share.saveTerms.mockResolvedValue({} as never)
    share.saveProcedure.mockResolvedValue({} as never)
    show()
    fireEvent.click(screen.getByRole('button', { name: 'Doctors' }))
    expect(await screen.findByText('₹50,000.00 a month, then the hospital keeps ₹250.00 of each consultation')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Change the share of Dr. Test' }))
    fireEvent.change(screen.getByLabelText('This doctor is a'), { target: { value: 'no' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(share.saveTerms).toHaveBeenCalledWith('d1', expect.objectContaining({ is_consultant: false, monthly_amount: '0', hospital_part: '0' })))
    fireEvent.click(screen.getByRole('button', { name: 'Procedures' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Change the share of ECG' }))
    fireEvent.change(screen.getByLabelText('The consultant who does it gets'), { target: { value: '40' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(share.saveProcedure).toHaveBeenCalledWith('s1', { effective_from: '2027-01-01', doctor_kind: 'percent', doctor_part: '40' }))
  })

  it('shows a doctor only their own statement', async () => {
    as('doctor')
    share.mine.mockResolvedValue(statement({ can_close: false, lines: [line] }))
    show()
    expect(await screen.findByText('U-1')).toBeTruthy()
    expect(share.mine).toHaveBeenCalledWith('2027-01-01')
    expect(screen.queryByRole('button', { name: 'Doctors' })).toBeNull()
    expect(share.statement).not.toHaveBeenCalled()
  })
})
