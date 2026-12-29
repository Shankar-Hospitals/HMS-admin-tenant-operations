import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { patientMessageService } from '@/services/patientMessageService'
import PatientMessagesCard, { PatientMessagesToday } from './PatientMessagesCard'

vi.mock('@/services/patientMessageService', () => ({ patientMessageService: { summary: vi.fn(), failed: vi.fn() } }))

const none = { sent: 0, failed: 0, waiting: 0, no_consent: 0 }
const days = [{ ...none, day: '2026-12-29', failed: 31 }, { ...none, day: '2026-12-28', sent: 4, failed: 1, no_consent: 2 }]
const show = (ui: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>)

beforeEach(() => {
  vi.mocked(patientMessageService.summary).mockResolvedValue({ days, stuck: 0 })
  vi.mocked(patientMessageService.failed).mockResolvedValue([{
    id: 'n1', created_at: '2026-12-29T05:00:00Z', message: 'New patient registered', channels: ['sms'], patient_name: 'Test Person', uhid: 'T-1',
    reason: 'SMS: channel is not configured for this hospital' }])
})
afterEach(() => { cleanup(); vi.clearAllMocks() })

it('counts today on the dashboard', async () => {
  show(<PatientMessagesToday />)
  expect(await screen.findByText('31 failed')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('warns when messages wait because the worker stopped, and when the count cannot be read', async () => {
  vi.mocked(patientMessageService.summary).mockResolvedValue({ days, stuck: 5 })
  show(<PatientMessagesToday />)
  expect(await screen.findByRole('alert')).toHaveTextContent('5 messages have waited more than 15 minutes')
  cleanup()
  vi.mocked(patientMessageService.summary).mockRejectedValue(new Error('down'))
  show(<PatientMessagesToday />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The message count could not be loaded')
})

it("lists today's failed messages with the reason, and those of another day on request", async () => {
  show(<PatientMessagesCard />)
  expect(await screen.findByText('SMS: channel is not configured for this hospital')).toBeInTheDocument()
  expect(patientMessageService.failed).toHaveBeenLastCalledWith(expect.objectContaining({ date_from: '2026-12-29', date_to: '2026-12-29', page: 1 }))
  const row = screen.getAllByRole('row')[2]
  fireEvent.click(within(row).getByRole('button', { name: 'Show failed' }))
  await screen.findByRole('heading', { name: /Failed: .*28/ })
  expect(patientMessageService.failed).toHaveBeenLastCalledWith(expect.objectContaining({ date_from: '2026-12-28', date_to: '2026-12-28' }))
})
