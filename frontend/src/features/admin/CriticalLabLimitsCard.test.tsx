import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import CriticalLabLimitsCard from './CriticalLabLimitsCard'
import { labCriticalService } from '@/services/labCriticalService'
import { masterDataService } from '@/services/masterDataService'

vi.mock('@/services/labCriticalService', () => ({ labCriticalService: { settings: vi.fn(), saveSettings: vi.fn(), saveLimits: vi.fn() } }))
vi.mock('@/services/masterDataService', () => ({ masterDataService: { searchLabTests: vi.fn() } }))
const service = vi.mocked(labCriticalService)

beforeEach(() => {
  vi.clearAllMocks()
  service.settings.mockResolvedValue({ enabled: true, escalation_minutes: 30 })
  service.saveLimits.mockResolvedValue([])
  vi.mocked(masterDataService.searchLabTests).mockResolvedValue([
    { id: 't1', code: 'HB', name: 'Haemoglobin', price: 100, unit: 'g/dL', is_active: true, critical_limits: null },
  ])
})
afterEach(cleanup)

const show = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CriticalLabLimitsCard /></QueryClientProvider>,
)

it('saves limits for a test, by sex, and leaves empty lines out', async () => {
  show()
  fireEvent.change(screen.getByLabelText('Find a lab test'), { target: { value: 'haem' } })
  fireEvent.click(await screen.findByRole('button', { name: /Haemoglobin \(HB\)/ }))
  fireEvent.change(screen.getByLabelText('Below, line 1'), { target: { value: '7' } })
  fireEvent.change(screen.getByLabelText('Sex, line 1'), { target: { value: 'female' } })
  fireEvent.click(screen.getByRole('button', { name: 'Add line' }))
  fireEvent.click(screen.getByRole('button', { name: 'Save limits' }))
  await waitFor(() => expect(service.saveLimits).toHaveBeenCalledWith('t1', [
    { sex: 'female', age_from: null, age_to: null, low: 7, high: null },
  ]))
  expect(await screen.findByText('Saved')).toBeInTheDocument()
})

it('turns the alerts off without changing the waiting time', async () => {
  service.saveSettings.mockResolvedValue({ enabled: false, escalation_minutes: 30 })
  show()
  fireEvent.click(await screen.findByRole('checkbox', { name: /alert the doctor/i }))
  await waitFor(() => expect(service.saveSettings.mock.calls[0][0]).toEqual({ enabled: false, escalation_minutes: 30 }))
})
