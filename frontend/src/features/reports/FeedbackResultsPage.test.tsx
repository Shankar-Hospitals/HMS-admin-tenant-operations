/** HMS-R049: the results are summed up, and only the admin turns the question on. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import FeedbackResultsPage from './FeedbackResultsPage'

const api = vi.hoisted(() => ({ results: vi.fn(), settings: vi.fn(), save: vi.fn() }))
const role = vi.hoisted(() => ({ value: 'hospital_admin' }))
vi.mock('@/services/feedbackService', () => ({ feedbackService: api }))
vi.mock('@/services/clinicalService', () => ({ doctorService: { list: () => Promise.resolve([{ id: 'd1', full_name: 'Dr One' }]) } }))
vi.mock('@/lib/roles', () => ({ useHasRole: (...roles: string[]) => roles.includes(role.value) }))

const ROW = { id: '1', visit_id: 'v1', rating: 5, comments: null, channel: 'link', submitted_at: '2030-01-03T05:00:00Z', doctor_name: 'Dr One', visit_day: '2030-01-03', uhid: 'T-1' }
afterEach(cleanup)
beforeEach(() => {
  role.value = 'hospital_admin'
  api.results.mockReset().mockResolvedValue([ROW, { ...ROW, id: '2', rating: 2, comments: 'Long wait', uhid: 'T-2' }])
  api.settings.mockReset().mockResolvedValue({ enabled: false, link_ready: false })
  api.save.mockReset().mockResolvedValue({ enabled: true, link_ready: false })
})
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><FeedbackResultsPage /></QueryClientProvider>)

test('the admin sees the sum, filters by doctor and turns the question on', async () => {
  show()
  expect((await screen.findByText(/average/)).textContent).toMatch(/2 answers, average 3\.5 of 5: Very good 1, Good 0, Fair 0, Poor 1, Very poor 0\./)
  expect(screen.getByText('Long wait')).toBeInTheDocument()
  expect(screen.getByText('T-2')).toBeInTheDocument()
  await screen.findByRole('option', { name: 'Dr One' })
  fireEvent.change(screen.getByLabelText('Doctor'), { target: { value: 'd1' } })
  await waitFor(() => expect(api.results).toHaveBeenLastCalledWith(expect.objectContaining({ doctor_id: 'd1' })))
  fireEvent.click(await screen.findByLabelText(/ask patients by message/i))
  await waitFor(() => expect(api.save.mock.calls[0][0]).toBe(true))
  expect(await screen.findByText(/cannot be sent yet/i)).toBeInTheDocument()
})

test('the operations manager sees the results without the switch or the UHID', async () => {
  role.value = 'operations_manager'
  show()
  expect(await screen.findByText('Long wait')).toBeInTheDocument()
  expect(screen.queryByText('T-2')).toBeNull()
  expect(screen.queryByLabelText(/ask patients/i)).toBeNull()
  expect(api.settings).not.toHaveBeenCalled()
})
