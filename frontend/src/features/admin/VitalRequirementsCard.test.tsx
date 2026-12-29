import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { vitalsService } from '@/services/visitService'
import VitalRequirementsCard from './VitalRequirementsCard'

vi.mock('@/services/visitService', () => ({ vitalsService: { rules: vi.fn(), setRules: vi.fn() } }))
vi.mock('@/services/clinicalService', () => ({ departmentService: { list: vi.fn().mockResolvedValue([{ id: 'd1', name: 'Eye' }]) } }))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(vitalsService.rules).mockResolvedValue([])
  vi.mocked(vitalsService.setRules).mockImplementation(async rules => rules)
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><VitalRequirementsCard /></QueryClientProvider>)
})
afterEach(cleanup)

it('saves a rule for a department and an age (HMS-R037)', async () => {
  const add = screen.getByRole('button', { name: 'Add a rule' })
  await waitFor(() => expect(add).toBeEnabled())
  fireEvent.click(add)
  await screen.findByRole('option', { name: 'Eye' })
  fireEvent.change(screen.getByLabelText('Department, rule 1'), { target: { value: 'd1' } })
  fireEvent.change(screen.getByLabelText('Under age, rule 1'), { target: { value: '12' } })
  fireEvent.change(screen.getByLabelText('Weight, rule 1'), { target: { value: 'hidden' } })
  expect(screen.getByText('Not saved yet')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Save rules' }))
  expect(await screen.findByText('Saved')).toBeInTheDocument()
  const [[rule]] = vi.mocked(vitalsService.setRules).mock.calls[0]
  expect(rule).toMatchObject({ department_id: 'd1', age_from: null, age_to: 12, levels: { weight: 'hidden', pulse: 'required' } })
})

it('keeps what was typed and says why the server refused it', async () => {
  vi.mocked(vitalsService.setRules).mockRejectedValue({ response: { data: { detail: 'Rule 2 is for the same department and ages as an earlier rule' } } })
  const add = screen.getByRole('button', { name: 'Add a rule' })
  await waitFor(() => expect(add).toBeEnabled())
  fireEvent.click(add)
  fireEvent.click(add)
  fireEvent.click(screen.getByRole('button', { name: 'Save rules' }))
  expect(await screen.findByText(/same department and ages/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Remove rule 2' }))
  expect(screen.queryByLabelText('Weight, rule 2')).not.toBeInTheDocument()
  expect(screen.getByLabelText('Weight, rule 1')).toBeInTheDocument()
})
