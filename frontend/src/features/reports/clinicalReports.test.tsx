import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ClinicalReportsPage from './ClinicalReportsPage'
import { clinicalReportService } from '@/services/clinicalReportService'

vi.mock('@/services/clinicalReportService', () => ({
  clinicalReportService: { topDiagnoses: vi.fn(), chronicRegister: vi.fn(), opdQuality: vi.fn() },
}))
const svc = vi.mocked(clinicalReportService)

function wrap() {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ClinicalReportsPage /></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  svc.topDiagnoses.mockResolvedValue({ start_date: '2026-12-01', end_date: '2026-12-24', completed_consultations: 7,
    rows: [{ code: 'E11.9', description: 'Type 2 diabetes', consultations: 3, patients: 2, rank: 1 }] })
  svc.chronicRegister.mockResolvedValue({ condition: 'hypertension', icd10_blocks: ['I10'], patients: 1,
    rows: [{ patient_id: 'p', uhid: 'UH-9', patient_name: 'Test Patient', first_diagnosed_at: '2026-01-05T05:00:00Z',
      last_diagnosed_at: '2026-11-10T05:00:00Z', last_visit_at: '2026-11-10T05:00:00Z', diagnosed_visits: 2, codes: ['I10'] }] })
  svc.opdQuality.mockResolvedValue({ start_date: '2026-12-01', end_date: '2026-12-24', visits: 6,
    waiting_time: { count: 6, mean_minutes: 26.7, median_minutes: 25, p90_minutes: 40 },
    consultation_time: { count: 6, mean_minutes: 13, median_minutes: 12.5, p90_minutes: 20 },
    return_within_72h: { returns: 1, visits: 6, rate_percent: 16.7 } })
})
afterEach(cleanup)

describe('ClinicalReportsPage', () => {
  it('shows top diagnoses and regroups by department', async () => {
    wrap()
    await screen.findByText('Type 2 diabetes')
    expect(screen.getByText('7 completed consultations')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Group by'), { target: { value: 'department' } })
    await waitFor(() => expect(svc.topDiagnoses).toHaveBeenLastCalledWith({ start_date: undefined, end_date: undefined }, 'department'))
  })

  it('shows a chronic register for the chosen condition', async () => {
    wrap()
    fireEvent.click(screen.getByRole('tab', { name: 'Chronic registers' }))
    fireEvent.change(await screen.findByLabelText('Condition'), { target: { value: 'hypertension' } })
    await screen.findByText(/UH-9/)
    expect(svc.chronicRegister).toHaveBeenLastCalledWith('hypertension')
  })

  it('shows the NABH indicators', async () => {
    wrap()
    fireEvent.click(screen.getByRole('tab', { name: 'OPD quality (NABH)' }))
    await screen.findByText('16.7%')
    expect(screen.getByText('25 min')).toBeTruthy()
    expect(screen.getByText('1 of 6 visits')).toBeTruthy()
  })
})
