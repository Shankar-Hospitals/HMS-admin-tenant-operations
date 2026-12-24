/** A-53: follow-up recall list. */
import apiClient from './apiClient'

export type RecallStatus = 'NO_ANSWER' | 'CALLED' | 'BOOKED' | 'DECLINED'

export interface RecallItem {
  consultation_id: string
  visit_id: string
  patient_id: string
  uhid: string
  patient_name: string
  phone?: string | null
  doctor_id?: string | null
  doctor_name?: string | null
  department_id?: string | null
  department_name?: string | null
  follow_up_date: string
  days_overdue: number
  recall_status?: RecallStatus | null
  recall_note?: string | null
  attempts: number
  last_contacted_at?: string | null
}

export const followUpRecallService = {
  list: (params: { date_from?: string; date_to?: string; include_closed?: boolean }) =>
    apiClient.get<RecallItem[]>('/follow-up-recalls', { params }).then(r => r.data),
  record: (consultationId: string, body: { status: RecallStatus; note?: string }) =>
    apiClient.post(`/follow-up-recalls/${consultationId}`, body).then(r => r.data),
}
