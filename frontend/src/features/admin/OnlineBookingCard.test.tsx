/** HMS-R047: the admin's card warns when patients could not sign in, and saves only the rules. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import OnlineBookingCard from './OnlineBookingCard'

const get = vi.hoisted(() => vi.fn())
const save = vi.hoisted(() => vi.fn())
vi.mock('@/services/onlineBookingSettingsService', () => ({ onlineBookingSettingsService: { get, save } }))
vi.mock('@/services/clinicalService', () => ({ doctorService: { list: () => Promise.resolve([{ id: 'd1', full_name: 'Dr One' }, { id: 'd2', full_name: 'Dr Two' }]) } }))

const RULES = { enabled: false, days_ahead: 30, min_notice_minutes: 60, change_until_hours: 2, hidden_doctor_ids: ['d2'], pay_online: 'off' }
afterEach(cleanup)
beforeEach(() => {
  get.mockReset().mockResolvedValue({ ...RULES, page_path: '/book/test', sms_ready: false, notice_ready: false, payments_ready: false })
  save.mockReset().mockImplementation(rules => Promise.resolve({ ...rules, page_path: '/book/test', sms_ready: false, notice_ready: false, payments_ready: false }))
})

test('turning it on warns, saves the rules and then shows the address', async () => {
  render(<QueryClientProvider client={new QueryClient()}><OnlineBookingCard /></QueryClientProvider>)
  const on = await screen.findByLabelText(/patients may book/i)
  expect(screen.queryByText(/no live sms account/i)).toBeNull()
  expect(screen.queryByRole('link')).toBeNull()
  fireEvent.click(on)
  expect(screen.getByText(/no live sms account/i)).toBeInTheDocument()
  expect(screen.getByText(/no privacy notice is published/i)).toBeInTheDocument()
  fireEvent.click(await screen.findByLabelText('Dr Two'))
  fireEvent.click(screen.getByLabelText('Dr One'))
  fireEvent.change(screen.getByLabelText(/days ahead/i), { target: { value: '14' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(save).toHaveBeenCalledWith({ ...RULES, enabled: true, days_ahead: 14, hidden_doctor_ids: ['d1'] }))
  expect(await screen.findByRole('link')).toHaveAttribute('href', `${window.location.origin}/book/test`)
})

test('paying online needs a Razorpay account, and the choice is saved', async () => {
  render(<QueryClientProvider client={new QueryClient()}><OnlineBookingCard /></QueryClientProvider>)
  const choice = (await screen.findAllByLabelText(/paying the consultation fee/i)).pop()!
  expect(screen.queryByText(/no live razorpay account/i)).toBeNull()
  fireEvent.change(choice, { target: { value: 'required' } })
  expect(screen.getByText(/no live razorpay account/i)).toBeInTheDocument()
  fireEvent.click(screen.getAllByRole('button', { name: 'Save' }).pop()!)
  await waitFor(() => expect(save).toHaveBeenCalledWith({ ...RULES, pay_online: 'required' }))
})
