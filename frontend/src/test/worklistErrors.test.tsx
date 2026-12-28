/** HMS-R010: with HMS unreachable, every worklist says so with a retry, and never shows its "nothing here" text. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClientProvider, useMutation } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { createMemoryRouter, MemoryRouter, RouterProvider } from 'react-router-dom'
import { AxiosError, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import apiClient from '@/services/apiClient'
import { useConnection } from '@/lib/connectionStore'
import { clearWriteError, createQueryClient } from '@/lib/queryClient'
import { useAuthStore } from '@/features/auth/authStore'
import { ConnectionBanner, WriteErrorNotice } from '@/components/shared/FailureNotices'
import ListState from '@/components/shared/ListState'
import AppointmentsPage from '@/features/appointments/AppointmentsPage'
import DisruptionsPage from '@/features/appointments/DisruptionsPage'
import FollowUpRecallPage from '@/features/appointments/FollowUpRecallPage'
import BillingApprovalsPage from '@/features/billing/BillingApprovalsPage'
import BillingHome from '@/features/billing/BillingHome'
import ConsultationPage from '@/features/doctor/ConsultationPage'
import LabResultsPage from '@/features/doctor/LabResultsPage'
import LabPage from '@/features/lab/LabPage'
import NurseVitalsPage from '@/features/nurse/NurseVitalsPage'
import OpinionRequestsPage from '@/features/opinions/OpinionRequestsPage'
import PatientsPage from '@/features/patients/PatientsPage'
import PharmacyPage from '@/features/pharmacy/PharmacyPage'
import { ProcedureNurseQueue } from '@/features/procedures/ProcedurePanels'
import QueuePage from '@/features/queue/QueuePage'
import RequisitionsPage from '@/features/requisitions/RequisitionsPage'
import PatientRoutingPage from '@/features/routing/PatientRoutingPage'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))

const adapter = apiClient.defaults.adapter
const unreachable = async (config: InternalAxiosRequestConfig) => { throw new AxiosError('Network Error', 'ERR_NETWORK', config, {}) }
const answer = (status: number, data: unknown) => async (config: InternalAxiosRequestConfig) => {
  const response = { status, data, statusText: '', headers: {}, config }
  if (status >= 400) throw new AxiosError('failed', 'ERR_BAD_RESPONSE', config, {}, response)
  return response
}

function client() {
  const made = createQueryClient()
  const defaults = made.getDefaultOptions()
  made.setDefaultOptions({ ...defaults, queries: { ...defaults.queries, retry: false } })
  return made
}
const show = (page: ReactElement) => render(
  <QueryClientProvider client={client()}>
    <RouterProvider router={createMemoryRouter([{ path: '*', element: <><ConnectionBanner />{page}</> }])} />
  </QueryClientProvider>,
)

beforeEach(() => {
  useConnection.setState({ lost: false })
  clearWriteError()
  useAuthStore.setState({ user: { id: 'u1', full_name: 'Test User', role: 'hospital_admin' } as never })
})
afterEach(() => { cleanup(); apiClient.defaults.adapter = adapter })

describe('worklists with HMS unreachable', () => {
  it.each<[string, ReactElement, RegExp]>([
    ['appointments', <AppointmentsPage />, /no appointments/i],
    ['disruptions', <DisruptionsPage />, /no active disruptions/i],
    ['follow-ups', <FollowUpRecallPage />, /no follow-ups due/i],
    ['billing approvals', <BillingApprovalsPage />, /no requests are waiting/i],
    ['billing', <BillingHome />, /no unpaid bills/i],
    ['doctor', <ConsultationPage />, /no patients waiting|no completed/i],
    ['lab results', <LabResultsPage />, /no verified/i],
    ['lab', <LabPage />, /no pending lab orders/i],
    ['nurse', <NurseVitalsPage />, /all caught up/i],
    ['opinions', <OpinionRequestsPage />, /nothing is waiting/i],
    ['patients', <PatientsPage />, /no patients/i],
    ['pharmacy', <PharmacyPage />, /no pending pharmacy orders/i],
    ['procedures', <ProcedureNurseQueue />, /no procedures waiting/i],
    ['queue', <QueuePage />, /no active tokens/i],
    ['requisitions', <RequisitionsPage />, /no (indents|requisitions)/i],
    ['routing', <PatientRoutingPage />, /no patient is on the way/i],
  ])('%s: error and retry, no empty text', async (_name, page, empty) => {
    apiClient.defaults.adapter = unreachable
    show(page)
    expect((await screen.findAllByText(/this list could not be loaded/i)).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('button', { name: 'Try again' }).length).toBeGreaterThan(0)
    expect(screen.getByText(/HMS cannot be reached/)).toBeInTheDocument()
    expect(screen.queryByText(empty)).toBeNull()
  })

  it('loads the list on "Try again" and takes the banner away', async () => {
    apiClient.defaults.adapter = unreachable
    show(<BillingApprovalsPage />)
    const retry = await screen.findByRole('button', { name: 'Try again' })
    apiClient.defaults.adapter = answer(200, [])
    fireEvent.click(retry)
    expect(await screen.findByText('No requests are waiting.')).toBeInTheDocument()
    expect(screen.queryByText(/HMS cannot be reached/)).toBeNull()
  })
})

describe('ListState', () => {
  it('keeps the rows and says they may be out of date when only the refresh failed', () => {
    render(<ListState list={{ isLoading: false, isError: true, refetch: vi.fn() }} isEmpty={false} empty="Nothing"><p>Row</p></ListState>)
    expect(screen.getByText('Row')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('may be out of date')
  })
})

it('does not offer a retry for a list the role may not see', () => {
  render(<ListState list={{ isLoading: false, isError: true, error: { response: { status: 403 } }, refetch: vi.fn() }} isEmpty empty="Nothing" />)
  expect(screen.getByRole('alert')).toHaveTextContent('Your role may not see this list.')
  expect(screen.queryByRole('button')).toBeNull()
})

describe('the banner', () => {
  it.each([
    ['a gateway page', 502, '<html>', true],
    ['an empty answer of the web server', 500, '', true],
    ['a refusal by HMS', 409, { detail: 'No' }, false],
    ['a service HMS itself reports as down', 503, { detail: 'Vendor down' }, false],
  ])('%s', async (_name, status, data, lost) => {
    apiClient.defaults.adapter = answer(status, data)
    await expect(apiClient.get('/x')).rejects.toBeTruthy()
    expect(useConnection.getState().lost).toBe(lost)
  })
})

describe('a save that failed', () => {
  function Save({ failed }: { failed?: string }) {
    const save = useMutation({ mutationFn: () => apiClient.post('/x'), meta: failed ? { failed } : undefined })
    return <button onClick={() => save.mutate()}>Save</button>
  }
  const open = (failed?: string) => render(
    <QueryClientProvider client={client()}><MemoryRouter><WriteErrorNotice /><Save failed={failed} /></MemoryRouter></QueryClientProvider>,
  )

  it('says what was not done and why, until it is closed or the next save starts', async () => {
    apiClient.defaults.adapter = answer(409, { detail: 'The bill is paid.' })
    open('The token was not cancelled.')
    fireEvent.click(screen.getByText('Save'))
    expect(await screen.findByRole('alert')).toHaveTextContent('The token was not cancelled. The bill is paid.')
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('alert')).toBeNull()

    fireEvent.click(screen.getByText('Save'))
    await screen.findByRole('alert')
    apiClient.defaults.adapter = answer(200, {})
    fireEvent.click(screen.getByText('Save'))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })

  it('fails at once, instead of waiting for the network, when the computer is offline', async () => {
    window.dispatchEvent(new Event('offline'))
    try {
      apiClient.defaults.adapter = unreachable
      open('The token was not cancelled.')
      fireEvent.click(screen.getByText('Save'))
      expect(await screen.findByRole('alert')).toHaveTextContent('The token was not cancelled. HMS cannot be reached.')
    } finally { window.dispatchEvent(new Event('online')) }
  })

  it('stays out of the way of a page that shows its own error', async () => {
    apiClient.defaults.adapter = answer(409, { detail: 'No' })
    open()
    fireEvent.click(screen.getByText('Save'))
    await new Promise(done => setTimeout(done, 20))
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
