import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import WaitingTimesCard from './WaitingTimesCard'
import { routingService } from '@/services/routingService'

vi.mock('@/services/routingService', () => ({ routingService: { waitingTimes: vi.fn(), saveWaitingTimes: vi.fn() } }))
const service = vi.mocked(routingService)
const open = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><WaitingTimesCard /></QueryClientProvider>)
const type = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })

beforeEach(() => {
  vi.clearAllMocks()
  service.waitingTimes.mockResolvedValue({ minutes: 30, pharmacy: 45, lab: null, billing: null })
  service.saveWaitingTimes.mockImplementation(async data => data)
})
afterEach(cleanup)

it('gives the lab its own time and clears the one of the pharmacy (HMS-R051)', async () => {
  open()
  expect(await screen.findByLabelText('Pharmacy')).toHaveValue(45)
  expect(screen.getByLabelText('Lab')).toHaveAttribute('placeholder', '30')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  type('Lab', '90')
  type('Pharmacy', '')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved.')).toBeInTheDocument()
  expect(service.saveWaitingTimes.mock.calls[0][0]).toEqual({ minutes: 30, pharmacy: null, lab: 90, billing: null })
})

it.each([['Lab', '0'], ['Billing', '1441'], ['Pharmacy', '7.5'], ['All departments', '']])('does not save %s as "%s"', async (name, value) => {
  open()
  await screen.findByLabelText('Lab')
  type(name, value)
  expect(screen.getByRole('alert')).toHaveTextContent('whole minutes from 1 to 1440')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
})

it('says when they cannot be loaded or saved', async () => {
  service.saveWaitingTimes.mockRejectedValue(new Error('no'))
  open()
  await screen.findByLabelText('Lab')
  type('Lab', '90')
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByRole('alert')).toBeInTheDocument()
  expect(screen.getByLabelText('Lab')).toHaveValue(90)
  cleanup()
  service.waitingTimes.mockRejectedValue(new Error('no'))
  open()
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('could not be loaded'))
})
