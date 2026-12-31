import type { ReactNode } from 'react'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { VitalsSkippedNotice } from './SkipVitals'
import WithNurseList from '@/features/doctor/WithNurseList'
import VitalsSkipCard from '@/features/admin/VitalsSkipCard'
import { userService } from '@/services/clinicalService'
import { visitService, vitalsService } from '@/services/visitService'
import type { Visit } from '@/types/common'

vi.mock('@/services/visitService', () => ({
  visitService: { list: vi.fn() },
  vitalsService: { skip: vi.fn(), skipAllowed: vi.fn(), skipRule: vi.fn(), saveSkipRule: vi.fn() },
}))
vi.mock('@/services/clinicalService', () => ({ userService: { list: vi.fn() } }))
const vitals = vi.mocked(vitalsService)
const visit = { id: 'v1', patient_id: 'p1', patient_name: 'Test Patient', status: 'WAITING_FOR_NURSE', token_no: 4, created_at: '2026-12-31T04:00:00Z' } as Visit
const skip = { at: '2026-12-31T04:30:00Z', by_name: 'Nurse One', reason: 'URGENT' as const, note: 'Chest pain', taken_later: false }

const show = (page: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{page}</QueryClientProvider>)

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(visitService.list).mockResolvedValue([visit])
  vitals.skipAllowed.mockResolvedValue(true)
  vitals.skip.mockResolvedValue(undefined)
})
afterEach(cleanup)

it('lets the doctor see a patient without vitals, but only with a reason', async () => {
  show(<WithNurseList alreadyHere={[]} />)
  fireEvent.click(await screen.findByRole('button', { name: /With the nurse/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'See without vitals' }))
  const dialog = screen.getByRole('dialog', { name: 'Send Test Patient to the doctor without vitals?' })
  const send = within(dialog).getByRole('button', { name: 'Send without vitals' })
  expect(send).toBeDisabled()
  fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'OTHER' } })
  expect(send).toBeDisabled()
  fireEvent.change(within(dialog).getByLabelText('What is the reason?'), { target: { value: 'Only a dressing' } })
  vitals.skip.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'Already with the doctor.' } } })
  fireEvent.click(send)
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('Already with the doctor.')
  fireEvent.click(send)
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(vitals.skip.mock.calls.at(-1)![0]).toEqual({ visitId: 'v1', reason: 'OTHER', note: 'Only a dressing' })
})

it('only lists the patients when the hospital has turned it off, and never one who is already here', async () => {
  vitals.skipAllowed.mockResolvedValue(false)
  const { unmount } = show(<WithNurseList alreadyHere={[]} />)
  fireEvent.click(await screen.findByRole('button', { name: /With the nurse/ }))
  expect(screen.getByText('Test Patient')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'See without vitals' })).toBeNull()
  unmount()
  show(<WithNurseList alreadyHere={[visit]} />)
  await waitFor(() => expect(visitService.list).toHaveBeenCalledTimes(2))
  expect(screen.queryByRole('button', { name: /With the nurse/ })).toBeNull()
})

it('says on the chart that vitals were not taken, by whom and why, until they are', () => {
  const { rerender } = render(<VitalsSkippedNotice skip={skip} />)
  expect(screen.getByRole('status')).toHaveTextContent(/Vitals not taken.*Nurse One sent the patient on.*care cannot wait. Chest pain.*allergies/)
  rerender(<VitalsSkippedNotice skip={skip} taken />)
  expect(screen.getByRole('status')).toHaveTextContent(/Vitals were taken later.*Nurse One/)
  expect(screen.getByRole('status')).not.toHaveTextContent('allergies')
  rerender(<VitalsSkippedNotice skip={null} />)
  expect(screen.queryByRole('status')).toBeNull()
})

it('lets the admin name the senior nurses, and drops one who has left', async () => {
  vitals.skipRule.mockResolvedValue({ enabled: true, nurse_ids: ['gone'] })
  vitals.saveSkipRule.mockImplementation(async rule => rule)
  vi.mocked(userService.list).mockResolvedValue([{ id: 'n1', full_name: 'Nurse One' }] as never)
  show(<VitalsSkipCard />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Nurse One' }))
  await waitFor(() => expect(vitals.saveSkipRule.mock.calls[0][0]).toEqual({ enabled: true, nurse_ids: ['n1'] }))
  const on = screen.getByRole('checkbox', { name: /doctor may see a patient without vitals/ })
  await waitFor(() => expect(on).toBeEnabled())
  fireEvent.click(on)
  await waitFor(() => expect(vitals.saveSkipRule.mock.calls[1][0]).toEqual({ enabled: false, nurse_ids: ['n1'] }))
  await waitFor(() => expect(screen.queryByRole('checkbox', { name: 'Nurse One' })).toBeNull())
})
