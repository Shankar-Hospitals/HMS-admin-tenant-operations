/** HMS-R047: times are the hospital's wherever the reader is; the sign-in is renewed once, and never mixed with a staff login. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import axios, { AxiosError, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, expect, test } from 'vitest'
import BookingPage from './BookingPage'
import VisitFeedbackPage from './VisitFeedbackPage'
import { addDays, dayName, timeIn } from './when'

const INFO = { hospital_name: 'Test Hospital', logo_url: null, contact_phone: '+911234567890', timezone: 'Asia/Kolkata', open: true, days_ahead: 30, change_until_hours: 2, today: '2030-01-01', pay_online: 'off' }
const DOCTOR = { id: 'd1', full_name: 'Dr Test', specialization: 'General', qualification: null, department_id: 'x', department_name: 'OPD', consultation_fee: '500.00' }
const HELD = { id: 'a1', status: 'held', slot_time: '2030-01-02T18:45:00Z', hold_expires_at: '2001-01-01T00:00:00Z', hold_seconds_left: 300 }

type Answer = unknown | ((config: InternalAxiosRequestConfig) => unknown)
let answers: Record<string, Answer>
let calls: InternalAxiosRequestConfig[]
const refuse = (status: number, detail = 'No') => (config: InternalAxiosRequestConfig) => {
  throw new AxiosError(detail, 'ERR', config, null, { status, data: { detail }, statusText: '', headers: {}, config })
}
const original = axios.defaults.adapter
beforeEach(() => {
  sessionStorage.clear(); localStorage.clear(); calls = []
  answers = { 'get /booking': INFO, 'get /doctors': [DOCTOR], 'get /doctors/d1/slots': [{ day: '2030-01-03', slots: ['2030-01-02T18:45:00Z'] }], 'get /privacy-notice': refuse(404) }
  axios.defaults.adapter = async config => {
    calls.push(config)
    const key = `${config.method} ${config.url}`
    if (!(key in answers)) throw new Error(`no answer for ${key}`)
    const answer = answers[key]
    const data: unknown = typeof answer === 'function' ? answer(config) : answer
    return { data, status: 200, statusText: 'OK', headers: {}, config }
  }
})
afterEach(() => { cleanup(); axios.defaults.adapter = original; window.Razorpay = undefined })

const open = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={['/book/test']}><Routes><Route path="/book/:slug" element={<BookingPage />} /></Routes></MemoryRouter>
  </QueryClientProvider>)
const signIn = (access = 'one') => sessionStorage.setItem('hms-booking:test', JSON.stringify({ access_token: access, refresh_token: 'r1', patients: [] }))
const sent = (key: string) => calls.filter(c => `${c.method} ${c.url}` === key)

test('days and times are the hospital\'s', () => {
  expect(timeIn('Asia/Kolkata', '2030-01-02T18:45:00Z')).toBe('12:15 am')
  expect(addDays('2030-02-27', 3)).toBe('2030-03-02')
  expect(dayName('2030-01-03')).toMatch(/Thu, 3 Jan,? 2030/)
})

test('a closed hospital shows its phone number, and no doctors', async () => {
  answers['get /booking'] = { ...INFO, open: false }
  open()
  expect(await screen.findByText(/online booking is not open/i)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: INFO.contact_phone })).toHaveAttribute('href', `tel:${INFO.contact_phone}`)
  expect(sent('get /doctors')).toHaveLength(0)
})

test('someone who is signed in holds a time once and confirms that hold', async () => {
  signIn()
  Object.assign(answers, { 'get /me': { patients: [{ id: 'p1', first_name: 'Asha', uhid: 'T-1' }] }, 'post /me/appointments/holds': HELD,
    'post /me/appointments/a1/confirm': { ...HELD, status: 'scheduled' }, 'get /me/appointments': { upcoming: [], past: [] } })
  localStorage.setItem('hospital-auth', JSON.stringify({ state: { accessToken: 'staff' } }))
  open()
  fireEvent.click(await screen.findByRole('button', { name: /free times of Dr Test/ }))
  fireEvent.click(await screen.findByRole('button', { name: '12:15 am' }))
  fireEvent.click(await screen.findByRole('button', { name: /Asha/ }))
  expect(await screen.findByText(/kept for you for [45]:\d\d minutes/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Book this appointment' }))
  expect(await screen.findByText(/your appointment is booked/i)).toBeInTheDocument()
  expect(sent('post /me/appointments/holds').map(c => JSON.parse(c.data as string))).toEqual([{ patient_id: 'p1', doctor_id: 'd1', slot_time: '2030-01-02T18:45:00Z' }])
  expect(calls.every(c => c.baseURL === '/api/public/v1/test' && c.headers.Authorization !== 'Bearer staff')).toBe(true)
})

test('a time that someone else took is explained and another can be chosen', async () => {
  signIn()
  Object.assign(answers, { 'get /me': { patients: [{ id: 'p1', first_name: 'Asha', uhid: 'T-1' }] }, 'post /me/appointments/holds': refuse(409, 'This time is no longer free') })
  open()
  fireEvent.click(await screen.findByRole('button', { name: /free times of Dr Test/ }))
  fireEvent.click(await screen.findByRole('button', { name: '12:15 am' }))
  fireEvent.click(await screen.findByRole('button', { name: /Asha/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('This time is no longer free')
  expect(screen.getByRole('button', { name: 'Book this appointment' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: 'Choose another time' }))
  expect(await screen.findByRole('button', { name: '12:15 am' })).toBeInTheDocument()
  await waitFor(() => expect(sent('get /doctors/d1/slots').length).toBeGreaterThan(1))
})

test('a sign-in that ran out is renewed once; when it cannot be, the phone is asked for again', async () => {
  signIn('old')
  answers['get /me/appointments'] = (c: InternalAxiosRequestConfig) => c.headers.Authorization === 'Bearer new' ? { upcoming: [], past: [] } : refuse(401)(c)
  answers['post /auth/refresh'] = { access_token: 'new', refresh_token: 'r2', patients: [] }
  const first = open()
  fireEvent.click(await screen.findByRole('button', { name: 'My appointments' }))
  expect(await screen.findByText('You have no appointment to come.')).toBeInTheDocument()
  expect(sent('post /auth/refresh')).toHaveLength(1)
  first.unmount()

  signIn('old')
  answers['post /auth/refresh'] = refuse(401)
  open()
  fireEvent.click(await screen.findByRole('button', { name: 'My appointments' }))
  expect(await screen.findByLabelText('Mobile number')).toBeInTheDocument()
  expect(sessionStorage.getItem('hms-booking:test')).toBeNull()
})

/** Up to the summary, with a stand-in for Razorpay's window; gives what the window was opened with. */
async function toPay(pay_online: 'optional' | 'required') {
  signIn()
  const opened: { order_id: string; amount: number; key: string; handler: () => void; modal: { ondismiss: () => void } }[] = []
  window.Razorpay = class { constructor(private options: typeof opened[number]) {} open() { opened.push(this.options) } }
  Object.assign(answers, { 'get /booking': { ...INFO, pay_online }, 'get /me': { patients: [{ id: 'p1', first_name: 'Asha', uhid: 'T-1' }] },
    'post /me/appointments/holds': { ...HELD, to_pay: '500.00', paid_online: null }, 'get /me/appointments': { upcoming: [], past: [] },
    'post /me/appointments/a1/payment': { key_id: 'rzp_test', order_id: 'order_1', amount_paise: 50000, currency: 'INR', hold_seconds_left: 900 },
    'post /me/appointments/a1/payment/check': { ...HELD, paid_online: null } })
  open()
  fireEvent.click(await screen.findByRole('button', { name: /free times of Dr Test/ }))
  fireEvent.click(await screen.findByRole('button', { name: '12:15 am' }))
  fireEvent.click(await screen.findByRole('button', { name: /Asha/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Pay ₹500 and book' }))
  await waitFor(() => expect(opened).toHaveLength(1))
  return opened[0]
}

test('a fee paid in the window books the time once HMS has word of the money', async () => {
  const checkout = await toPay('required')
  expect(checkout).toMatchObject({ key: 'rzp_test', order_id: 'order_1', amount: 50000 })
  expect(screen.queryByRole('button', { name: /pay at the hospital/i })).toBeNull()
  expect(await screen.findByText(/kept for you for 1[45]:\d\d minutes/)).toBeInTheDocument()
  expect(screen.queryByText(/your appointment is booked/i)).toBeNull()
  answers['post /me/appointments/a1/payment/check'] = { ...HELD, status: 'scheduled', paid_online: '500.00' }
  checkout.handler()
  expect(await screen.findByText(/your appointment is booked/i)).toBeInTheDocument()
})

test('a closed window books nothing; paying again or at the hospital stays possible', async () => {
  const checkout = await toPay('optional')
  checkout.modal.ondismiss()
  expect(await screen.findByText(/the fee was not paid/i)).toBeInTheDocument()
  expect(sent('post /me/appointments/a1/payment/check')).toHaveLength(1)
  expect(screen.getByRole('button', { name: 'Pay ₹500 and book' })).toBeEnabled()
  answers['post /me/appointments/a1/confirm'] = { ...HELD, status: 'scheduled' }
  fireEvent.click(screen.getByRole('button', { name: 'Book and pay at the hospital' }))
  expect(await screen.findByText(/your appointment is booked/i)).toBeInTheDocument()
})

test('no answer after paying: the patient is told not to pay twice', async () => {
  const checkout = await toPay('optional')
  answers['post /me/appointments/a1/payment/check'] = refuse(503)
  checkout.modal.ondismiss()
  expect(await screen.findByText(/do not pay again/i)).toBeInTheDocument()
})

test('my appointments say what was paid and what comes back', async () => {
  signIn()
  const mine = { ...HELD, hold_seconds_left: null, doctor_name: 'Dr Test', patient_first_name: 'Asha', paid_online: '500.00' }
  answers['get /me/appointments'] = { upcoming: [{ ...mine, status: 'scheduled', can_change: true }], past: [
    { ...mine, id: 'a2', status: 'cancelled', to_return: '500.00', returned: false }, { ...mine, id: 'a3', status: 'cancelled', to_return: '500.00', returned: true }] }
  open()
  fireEvent.click(await screen.findByRole('button', { name: 'My appointments' }))
  expect(await screen.findByText('₹500 paid online.')).toBeInTheDocument()
  expect(screen.getByText(/₹500 will be returned to you/)).toBeInTheDocument()
  expect(screen.getByText(/₹500 was returned to you/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel appointment' }))
  expect(await screen.findByText(/the ₹500 you paid will be returned/i)).toBeInTheDocument()
})

test('a feedback link asks once how the visit was', async () => {
  answers['get /visit-feedback/tok'] = { doctor_name: 'Dr Test', day: '2030-01-03', answered: false }
  answers['post /visit-feedback/tok'] = ''
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/book/test/feedback/tok']}><Routes><Route path="/book/:slug/feedback/:token" element={<VisitFeedbackPage />} /></Routes></MemoryRouter>
    </QueryClientProvider>)
  expect(await screen.findByText(/your visit on thu, 3 jan.* with dr test/i)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  fireEvent.click(screen.getByLabelText('Poor'))
  fireEvent.change(screen.getByLabelText(/anything you want to tell us/i), { target: { value: ' Long wait ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(await screen.findByText(/your answer reached the hospital/i)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: INFO.contact_phone })).toBeInTheDocument()
  expect(JSON.parse(sent('post /visit-feedback/tok')[0].data as string)).toEqual({ rating: 2, comments: 'Long wait' })
})
