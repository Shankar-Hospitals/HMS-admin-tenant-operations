import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LabVerificationCard from './LabVerificationCard'
import { labCriticalService } from '@/services/labCriticalService'

vi.mock('@/services/labCriticalService', () => ({ labCriticalService: { verification: vi.fn(), saveVerification: vi.fn() } }))
const service = vi.mocked(labCriticalService)

beforeEach(() => {
  vi.clearAllMocks()
  service.verification.mockResolvedValue({ second_person: false, alone_from: null, alone_to: null })
  service.saveVerification.mockImplementation(async data => data)
})
afterEach(cleanup)

it('turns on the second person and lets one person work at night (HMS-R018)', async () => {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><LabVerificationCard /></QueryClientProvider>)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'A second person must verify lab results' }))
  await waitFor(() => expect(service.saveVerification.mock.calls[0][0]).toEqual({ second_person: true, alone_from: null, alone_to: null }))
  const night = await screen.findByRole('checkbox', { name: 'One person may do both at night' })
  await waitFor(() => expect(night).toBeEnabled())
  fireEvent.click(night)
  const from = await screen.findByLabelText('from')
  await waitFor(() => expect(from).toBeEnabled())
  fireEvent.change(from, { target: { value: '21:00' } })
  fireEvent.blur(from)
  await waitFor(() => expect(service.saveVerification.mock.calls.at(-1)![0]).toEqual({ second_person: true, alone_from: '21:00', alone_to: '08:00' }))
})
