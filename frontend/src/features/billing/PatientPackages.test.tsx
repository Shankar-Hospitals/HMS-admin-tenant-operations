import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/features/auth/authStore'
import { localDay } from '@/lib/localDay'
import { tariffService, type SoldPackage } from '@/services/tariffService'
import PatientPackages from './PatientPackages'

vi.mock('@/services/tariffService', () => ({ tariffService: { soldTo: vi.fn(), cardsOf: vi.fn(), extendPackage: vi.fn() } }))
const tariff = vi.mocked(tariffService)
const sold = (over: Partial<SoldPackage> = {}): SoldPackage => ({
  id: 'p1', name: 'Basic check-up', sold_at: '2027-01-01T05:00:00Z', visit_id: 'v1', valid_until: '2099-01-31', state: 'paid', expired: false,
  parts: [{ kind: 'lab', name: 'CBC', state: 'done' }, { kind: 'consultation', name: 'Consultation, Medicine', state: 'open' }], ...over,
})
const show = (role: string) => {
  useAuthStore.setState({ user: { id: 'u', role } as never })
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><PatientPackages patientId="pt" /></QueryClientProvider>)
}

describe('Packages at the billing desk (HMS-R053)', () => {
  afterEach(cleanup)
  beforeEach(() => { vi.clearAllMocks(); tariff.cardsOf.mockResolvedValue([]) })

  it('shows what a health card still gives', async () => {
    tariff.soldTo.mockResolvedValue([])
    tariff.cardsOf.mockResolvedValue([{ id: 'c', name: 'Gold', valid_from: '2027-01-01', valid_until: '2027-12-31', state: 'active', consultation_percent: '20.00', lab_percent: '0.00', free_consultations: 3, free_left: 1 }])
    show('receptionist')
    expect(await screen.findByText(/to 31 Dec 2027. 20% off consultations, 1 of 3 free consultations left./)).toBeInTheDocument()
    expect(screen.getByText('In use')).toBeInTheDocument()
  })

  it('shows what is done and what to do next', async () => {
    tariff.soldTo.mockResolvedValue([sold()])
    show('receptionist')
    expect(await screen.findByText(/1 of 2 parts done/)).toBeInTheDocument()
    expect(screen.getByText(/Consultations can start until 31 Jan 2099/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Change the date' })).toBeNull()
  })

  it('lets billing give more time, with a reason', async () => {
    tariff.soldTo.mockResolvedValue([sold({ expired: true, valid_until: '2026-12-01' })])
    tariff.extendPackage.mockResolvedValue({} as never)
    show('billing_officer')
    fireEvent.click(await screen.findByRole('button', { name: 'Change the date' }))
    const save = screen.getByRole('button', { name: 'Save the date' })
    expect(save).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'Was travelling' } })
    fireEvent.click(save)
    await waitFor(() => expect(tariff.extendPackage).toHaveBeenCalledWith('p1', localDay(), 'Was travelling'))
  })

  it('says that an unpaid package has not started, and shows nothing without packages', async () => {
    tariff.soldTo.mockResolvedValue([sold({ state: 'unpaid' })])
    show('receptionist')
    expect(await screen.findByText(/before the bill is paid in full/)).toBeInTheDocument()
    cleanup()
    tariff.soldTo.mockResolvedValue([])
    const { container } = show('receptionist')
    await waitFor(() => expect(tariff.soldTo).toHaveBeenCalledTimes(2))
    expect(container).toBeEmptyDOMElement()
  })
})
