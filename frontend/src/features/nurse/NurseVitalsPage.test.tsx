import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { visitService, vitalsService } from '@/services/visitService'
import NurseVitalsPage from './NurseVitalsPage'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/components/shared/ClinicalAlertBanner', () => ({ default: () => null }))
vi.mock('@/features/procedures/ProcedurePanels', () => ({ ProcedureNurseQueue: () => null }))
vi.mock('@/services/nurseDeptService', () => ({ nurseDeptService: { myDepartments: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/services/pharmacyService', () => ({ pharmacyService: { list: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/services/clinicalService', () => ({ prescriptionService: { get: vi.fn() } }))
vi.mock('@/services/visitService', () => ({
  visitService: { list: vi.fn(), dispatch: vi.fn() },
  vitalsService: { get: vi.fn(), record: vi.fn() },
  consultationService: { get: vi.fn() },
}))

const visit = {
  id: 'visit-1', patient_id: 'patient-1', patient_name: 'Test Patient', status: 'WAITING_FOR_NURSE',
  created_at: '2026-12-27T04:00:00Z', token_no: 1,
}
const fill = (name: string, value: string) =>
  fireEvent.change(document.querySelector(`[name="${name}"]`)!, { target: { value } })

beforeEach(async () => {
  vi.clearAllMocks()
  vi.mocked(visitService.list).mockImplementation(async params =>
    (params?.status === 'WAITING_FOR_NURSE' ? [visit] : []) as never)
  vi.mocked(vitalsService.get).mockRejectedValue(new Error('none'))
  vi.mocked(vitalsService.record).mockResolvedValue({} as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><NurseVitalsPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  fireEvent.click(await screen.findByText('Test Patient'))
})
afterEach(cleanup)

describe('Nurse vitals form', () => {
  it('shows the allowed range beside each value that stops the save', async () => {
    fill('bp_systolic', '1200')
    fill('temperature', '37')
    fill('pulse', '72.5')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))

    expect(await screen.findByText('Enter a whole number from 40 to 300')).toBeInTheDocument()
    expect(screen.getByText('Enter a number from 86 to 113.9')).toBeInTheDocument()
    expect(screen.getByText('Enter a whole number from 20 to 300')).toBeInTheDocument()
    expect(vitalsService.record).not.toHaveBeenCalled()

    fill('bp_systolic', '120')
    fill('temperature', '98.6')
    fill('pulse', '72')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    await waitFor(() => expect(vitalsService.record).toHaveBeenCalledTimes(1))
    expect(vi.mocked(vitalsService.record).mock.calls[0][0]).toMatchObject({
      bp_systolic: 120, temperature: 37, pulse: 72, status: 'draft',
    })
  })

  it('does not keep saying the draft was saved when a later save is refused', async () => {
    fill('bp_systolic', '120')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(await screen.findByText('Draft saved successfully.')).toBeInTheDocument()

    fill('bp_systolic', '1200')
    fireEvent.click(screen.getByRole('button', { name: 'Save Draft' }))
    expect(await screen.findByText('Enter a whole number from 40 to 300')).toBeInTheDocument()
    expect(screen.queryByText('Draft saved successfully.')).not.toBeInTheDocument()
  })
})
