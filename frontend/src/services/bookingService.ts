/**
 * HMS-R047: the public booking API. Patients sign in here with a code sent to their phone; it never uses, or is given, the
 * sign-in of a member of staff. The sign-in lasts until the browser tab is closed.
 */
import axios, { type AxiosRequestConfig } from 'axios'
import { noteFailure, noteReached } from '@/lib/connectionStore'
import type { ConsentAnswers, PrivacyNotice } from './consentService'

export interface BookingInfo {
  hospital_name: string; logo_url: string | null; contact_phone: string | null; timezone: string
  open: boolean; days_ahead: number; change_until_hours: number; today: string
  pay_online: 'off' | 'optional' | 'required'
}
export interface BookingDoctor {
  id: string; full_name: string; specialization: string; qualification: string | null
  department_id: string | null; department_name: string | null; consultation_fee: string
}
export interface DaySlots { day: string; slots: string[] }
export interface BookingPatient { id: string; first_name: string; uhid: string }
export interface MyAppointment {
  id: string; status: string; slot_time: string; expected_time: string | null; hold_expires_at: string | null; hold_seconds_left: number | null
  patient_id: string; patient_first_name: string; doctor_id: string; doctor_name: string
  department_name: string | null; place: string | null
  doctor_unavailable: boolean; can_change: boolean; change_until: string | null
  to_pay: string | null; paid_online: string | null; to_return: string | null; returned: boolean
}
export interface PaymentOrder { key_id: string; order_id: string; amount_paise: number; currency: string; hold_seconds_left: number }
export interface FeedbackQuestion { doctor_name: string | null; day: string; answered: boolean }
export interface NewPatient { first_name: string; last_name: string; gender: string; dob?: string; age?: number; consent?: ConsentAnswers }
interface Tokens { access_token: string; refresh_token: string; patients: BookingPatient[] }

export const statusOf = (error: unknown) => axios.isAxiosError(error) ? error.response?.status : undefined

export function bookingApi(slug: string) {
  const http = axios.create({ baseURL: `/api/public/v1/${encodeURIComponent(slug)}` })
  http.interceptors.response.use(r => { noteReached(); return r }, error => { noteFailure(error); return Promise.reject(error) })
  const key = `hms-booking:${slug}`
  const tokens = (): Tokens | null => JSON.parse(sessionStorage.getItem(key) ?? 'null')
  const keep = (next: Tokens) => { sessionStorage.setItem(key, JSON.stringify(next)); return next }

  // A refresh token works once, so requests that find the sign-in run out share one renewal.
  let renewing: Promise<Tokens> | null = null
  const renew = () => renewing ??= http.post<Tokens>('/auth/refresh', { refresh_token: tokens()?.refresh_token })
    .then(r => keep(r.data))
    .catch(error => { if (statusOf(error) === 401) { sessionStorage.removeItem(key); expired.forEach(tell => tell()) } throw error })
    .finally(() => { renewing = null })

  async function mine<T>(config: AxiosRequestConfig): Promise<T> {
    const send = () => http.request<T>({ ...config, headers: { Authorization: `Bearer ${tokens()?.access_token}` } }).then(r => r.data)
    try { return await send() } catch (error) {
      if (statusOf(error) !== 401 || !tokens()) throw error
      await renew()
      return send()
    }
  }
  const expired = new Set<() => void>()
  const post = <T>(url: string, data?: unknown) => mine<T>({ method: 'post', url, data })
  const link = (token: string) => `/appointment-links/${encodeURIComponent(token)}`

  return {
    info: () => http.get<BookingInfo>('/booking').then(r => r.data),
    doctors: () => http.get<BookingDoctor[]>('/doctors').then(r => r.data),
    slots: (doctorId: string, from: string) => http.get<DaySlots[]>(`/doctors/${doctorId}/slots`, { params: { from, days: 7 } }).then(r => r.data),
    notice: () => http.get<PrivacyNotice>('/privacy-notice').then(r => r.data).catch(error => { if (statusOf(error) === 404) return null; throw error }),

    /** Tells when the sign-in has run out and cannot be renewed; returns how to stop listening. */
    onExpired: (tell: () => void) => { expired.add(tell); return () => { expired.delete(tell) } },
    signedIn: () => tokens() !== null,
    sendCode: (phone: string) => http.post<{ challenge_id: string; expires_in: number }>('/auth/otp/send', { phone }).then(r => r.data),
    verify: (challenge_id: string, otp: string) => http.post<Tokens>('/auth/otp/verify', { challenge_id, otp }).then(r => keep(r.data)),
    signOut: async () => {
      const last = tokens()
      sessionStorage.removeItem(key)
      if (last) await http.post('/auth/logout', { refresh_token: last.refresh_token }).catch(() => undefined)
    },

    patients: () => mine<{ patients: BookingPatient[] }>({ url: '/me' }).then(r => r.patients),
    /** The new patient is on the sign-in only after it is renewed. */
    addPatient: async (patient: NewPatient) => { const added = await post<BookingPatient>('/me/patients', patient); await renew(); return added },
    needsConsent: (patient_id: string) => mine<{ needs_consent: boolean }>({ url: '/me/consents', params: { patient_id } }).then(r => r.needs_consent),
    consent: (patient_id: string, answers: ConsentAnswers) => post('/me/consents', { patient_id, ...answers }),
    appointments: () => mine<{ upcoming: MyAppointment[]; past: MyAppointment[] }>({ url: '/me/appointments' }),
    hold: (patient_id: string, doctor_id: string, slot_time: string) => post<MyAppointment>('/me/appointments/holds', { patient_id, doctor_id, slot_time }),
    confirm: (id: string) => post<MyAppointment>(`/me/appointments/${id}/confirm`),
    pay: (id: string) => post<PaymentOrder>(`/me/appointments/${id}/payment`),
    checkPayment: (id: string) => post<MyAppointment>(`/me/appointments/${id}/payment/check`),
    move: (id: string, slot_time: string) => post<MyAppointment>(`/me/appointments/${id}/move`, { slot_time }),
    cancel: (id: string, reason?: string) => post<MyAppointment>(`/me/appointments/${id}/cancel`, { reason }),

    /** HMS-R049: the question behind the link in a feedback message. */
    feedback: (token: string) => http.get<FeedbackQuestion>(`/visit-feedback/${encodeURIComponent(token)}`).then(r => r.data),
    giveFeedback: (token: string, answer: { rating: number; comments?: string }) =>
      http.post<void>(`/visit-feedback/${encodeURIComponent(token)}`, answer).then(() => undefined),

    linked: (token: string) => http.get<MyAppointment>(link(token)).then(r => r.data),
    moveLinked: (token: string, slot_time: string) => http.post<MyAppointment>(`${link(token)}/move`, { slot_time }).then(r => r.data),
    cancelLinked: (token: string, reason?: string) => http.post<MyAppointment>(`${link(token)}/cancel`, { reason }).then(r => r.data),
  }
}
export type BookingApi = ReturnType<typeof bookingApi>
