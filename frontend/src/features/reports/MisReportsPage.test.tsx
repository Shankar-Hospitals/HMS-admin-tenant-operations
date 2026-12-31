import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MisReportsPage from './MisReportsPage'
import { misReportService } from '@/services/misReportService'

vi.mock('@/services/misReportService', () => ({
  misReportService: { census: vi.fn(), revenue: vi.fn(), collections: vi.fn(), noShows: vi.fn(), vitalsSkipped: vi.fn() },
}))
let role = 'hospital_admin'
vi.mock('@/features/auth/authStore', () => ({
  useAuthStore: (sel: (s: { user: { role: string } }) => unknown) => sel({ user: { role } }),
}))

const service = vi.mocked(misReportService)
const meta = { start_date: '2026-11-10', end_date: '2026-11-10', timezone: 'Asia/Kolkata' }
const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MisReportsPage />
  </QueryClientProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  role = 'hospital_admin'
  service.census.mockResolvedValue({ ...meta, total: 4, new: 3, repeat: 1,
    by_department: [{ key: 'd1', name: 'Cardiology', total: 2, new: 1, repeat: 1 }], by_doctor: [], by_channel: [] })
  service.revenue.mockResolvedValue({ ...meta,
    totals: { discount: '50.00', tax: '22.00', billed: '2262.00', credited: '140.00', net: '2122.00' },
    by_department: [{ key: 'lab', name: 'Laboratory', discount: '0.00', tax: '0.00', billed: '300.00', credited: '100.00', net: '200.00' }],
    by_doctor: [], by_service: [] })
})
afterEach(cleanup)

describe('MisReportsPage (A-20)', () => {
  it('shows the census and switches to revenue for an admin', async () => {
    renderPage()
    expect(await screen.findByText('Cardiology')).toBeInTheDocument()
    expect(service.census).toHaveBeenCalledWith(expect.objectContaining({ start_date: expect.any(String) }))
    fireEvent.click(screen.getByRole('tab', { name: 'Revenue' }))
    expect(await screen.findByText('Laboratory')).toBeInTheDocument()
    expect(screen.getByText('Net revenue')).toBeInTheDocument()
  })

  it('hides billing figures from the operations manager', async () => {
    role = 'operations_manager'
    renderPage()
    expect(await screen.findByText('Cardiology')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Revenue' })).not.toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Collections' })).not.toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'No-shows' })).toBeInTheDocument()
    await waitFor(() => expect(service.revenue).not.toHaveBeenCalled())
  })

  it('counts who was sent on without vitals, for the hospital admin only (HMS-R045)', async () => {
    const row = { key: 'x', visits: 50, skipped: 3, taken_later: 1 }
    service.vitalsSkipped.mockResolvedValue({ ...meta, visits: 50, skipped: 3, taken_later: 1, share: '6.0',
      by_department: [{ ...row, name: 'Cardiology', share: '6.0' }], by_person: [{ ...row, name: 'Nurse One' }], by_reason: [{ ...row, name: 'Care cannot wait' }] })
    renderPage()
    fireEvent.click(screen.getByRole('tab', { name: 'Vitals skipped' }))
    expect(await screen.findByText('Nurse One')).toBeInTheDocument()
    expect(screen.getAllByText('6.0%')).toHaveLength(2)
    cleanup()
    for (role of ['billing_officer', 'operations_manager']) {
      renderPage()
      expect(screen.queryByRole('tab', { name: 'Vitals skipped' })).not.toBeInTheDocument()
      cleanup()
    }
  })
})
