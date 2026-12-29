import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import SetupChecklistPage, { SetupNotice } from './SetupChecklistPage'
import { setupChecklistService, type SetupItem } from '@/services/setupChecklistService'

vi.mock('@/services/setupChecklistService', () => ({ setupChecklistService: { get: vi.fn(), loadIcd10: vi.fn() } }))
const service = vi.mocked(setupChecklistService)
const show = (ui: React.ReactElement) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>)
const items: SetupItem[] = [
  { key: 'doctors', state: 'missing', detail: 'No doctor has been added.' },
  { key: 'icd10', state: 'missing', detail: 'The list is empty.' },
  { key: 'lab_tests', state: 'not_used', detail: 'Switched off for this hospital.' },
  { key: 'privacy_notice', state: 'ready', detail: 'Version 1 is published.' },
]

beforeEach(() => { vi.clearAllMocks(); service.get.mockResolvedValue({ ready: false, items }) })
afterEach(cleanup)

it('says what is missing and where to enter it (HMS-R029)', async () => {
  show(<SetupChecklistPage />)
  expect(await screen.findByText('2 of 4 items are not ready.')).toBeInTheDocument()
  expect(screen.getByText('No doctor has been added.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Open Doctors' })).toHaveAttribute('href', '/admin/doctors')
  expect(screen.getAllByText('Not ready')).toHaveLength(2)
  expect(screen.getByText('Not used')).toBeInTheDocument()
})

it('loads the diagnosis list and looks again', async () => {
  service.loadIcd10.mockResolvedValue({ added: 12014 })
  show(<SetupChecklistPage />)
  fireEvent.click(await screen.findByRole('button', { name: 'Load the standard list' }))
  expect(await screen.findByText('12,014 codes added.')).toBeInTheDocument()
  await waitFor(() => expect(service.get).toHaveBeenCalledTimes(2))
})

it('does not call the hospital ready when the check itself failed', async () => {
  service.get.mockRejectedValue(new Error('down'))
  show(<SetupChecklistPage />)
  expect(await screen.findByRole('alert')).toHaveTextContent('The checklist could not be loaded.')
  expect(screen.queryByText('Everything is ready.')).not.toBeInTheDocument()
})

it('reminds the admin on the dashboard only while something is missing', async () => {
  show(<SetupNotice />)
  expect(await screen.findByRole('link', { name: 'Open the checklist' })).toHaveAttribute('href', '/admin/setup')
  cleanup()
  service.get.mockResolvedValue({ ready: true, items: [items[3]] })
  const { container } = show(<SetupNotice />)
  await waitFor(() => expect(service.get).toHaveBeenCalledTimes(2))
  expect(container).toBeEmptyDOMElement()
})
