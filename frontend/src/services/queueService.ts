import apiClient from './apiClient'
import type { QueueSummary, QueueToken } from '@/types/common'

export interface QueueTokenCreate {
  patient_id: string
  appointment_id?: string
  department_id?: string
  doctor_id?: string
  queue_type?: string
  priority?: string
  priority_reason?: string
  waive_fee?: boolean
  idempotency_key?: string          // HMS-R012: one per filled-in form; the same key returns the same token
  second_visit_reason?: string      // HMS-R012: the patient already has an open visit with this doctor today
  walkin_override_reason?: string   // A-09: register a walk-in although the session is full
}

export interface QueueTokenUpdate {
  department_id?: string
  doctor_id?: string
  priority?: string
  priority_reason?: string
  walkin_override_reason?: string
}

/** HMS-R011: what a cancel or a change of doctor leaves for billing to do. Money is text, as sent. */
export type DeskAnswer = QueueToken & { refund_due?: string; open_charges?: string }

export const queueService = {
  list: (params?: { queue_type?: string; department_id?: string; status?: string }) =>
    apiClient.get<QueueToken[]>('/queue', { params }).then(r => r.data),

  summary: () => apiClient.get<QueueSummary>('/queue/summary').then(r => r.data),

  issue: (data: QueueTokenCreate) =>
    apiClient.post<QueueToken>('/queue', data).then(r => r.data),

  edit: (tokenId: string, data: QueueTokenUpdate) =>
    apiClient.patch<DeskAnswer>(`/queue/${tokenId}`, data).then(r => r.data),

  cancel: (tokenId: string, notes: string) =>
    apiClient.post<DeskAnswer>(`/queue/${tokenId}/cancel`, { notes }).then(r => r.data),

  updateStatus: (tokenId: string, status: string) =>
    apiClient.patch<QueueToken>(`/queue/${tokenId}/status`, { status }).then(r => r.data),

  checkIn: (tokenId: string) =>
    apiClient.post<QueueToken>(`/queue/${tokenId}/checkin`).then(r => r.data),
}
