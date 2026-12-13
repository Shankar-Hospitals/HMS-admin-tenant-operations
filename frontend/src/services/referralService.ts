/** A-18: referrals (internal cross-consults and external letters). */
import apiClient from './apiClient'

export interface Referral {
  id: string
  referral_number: string
  visit_id: string
  patient_id: string
  kind: 'internal' | 'external'
  to_doctor_id?: string | null
  external_doctor_name?: string | null
  external_facility?: string | null
  external_specialty?: string | null
  reason: string
  clinical_summary?: string | null
  urgency: 'routine' | 'urgent'
  status: 'REFERRED' | 'BOOKED' | 'SEEN' | 'CANCELLED'
  appointment_id?: string | null
  created_at: string
  patient_name?: string | null
  patient_uhid?: string | null
  from_doctor_name?: string | null
  to_doctor_name?: string | null
  slot_time?: string | null
}

export interface ReferralCreate {
  visit_id: string
  kind: 'internal' | 'external'
  reason: string
  clinical_summary?: string
  urgency: 'routine' | 'urgent'
  to_doctor_id?: string
  on_date?: string
  external_doctor_name?: string
  external_facility?: string
  external_specialty?: string
}

export const referralService = {
  forVisit: (visitId: string) =>
    apiClient.get<{ made: Referral[]; received: Referral | null }>(`/referrals/visit/${visitId}`).then(r => r.data),
  incoming: () => apiClient.get<Referral[]>('/referrals/incoming').then(r => r.data),
  create: (body: ReferralCreate) => apiClient.post<Referral>('/referrals', body).then(r => r.data),
  cancel: (id: string, reason: string) =>
    apiClient.post<Referral>(`/referrals/${id}/cancel`, { reason }).then(r => r.data),
  letter: (id: string) => apiClient.get<Blob>(`/referrals/${id}/letter`, { responseType: 'blob' }).then(r => r.data),
}
