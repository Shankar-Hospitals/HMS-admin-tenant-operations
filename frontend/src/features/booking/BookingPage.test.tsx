/** HMS-R047: times are the hospital's wherever the reader is; the sign-in is renewed once, and never mixed with a staff login. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import axios, { AxiosError, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, expect, test } from 'vitest'
import BookingPage from './BookingPage'
import { addDays, dayName, timeIn } from './when'

const INFO = { hospital_name: 'Test Hospital', logo_url: null, contact_phone: '+911234567890', timezone: 'Asia/Kolkata', open: true, days_ahead: 30, change_until_hours: 2, today: '2030-01-01' }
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
afterEach(() => { cleanup(); axios.defaults.adapter = original })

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
