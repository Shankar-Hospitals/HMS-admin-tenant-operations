import apiClient from './apiClient'

/** HMS-R023: what became of the messages to patients, for the hospital admin. */
export interface MessageDay { day: string; sent: number; failed: number; waiting: number; no_consent: number }
export interface MessageSummary { days: MessageDay[]; stuck: number }
export interface FailedMessage {
  id: string
  created_at: string
  message: string
  channels: string[]
  patient_name: string | null
  uhid: string | null
  reason: string | null
}

export const patientMessageService = {
  /** Today first. */
  summary: (days = 7) => apiClient.get<MessageSummary>('/notifications/summary', { params: { days } }).then(r => r.data),
  failed: (params: { date_from: string; date_to: string; page: number; page_size: number }) =>
    apiClient.get<FailedMessage[]>('/notifications/failed', { params }).then(r => r.data),
}
