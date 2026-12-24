/** A-29: minor procedures. The doctor orders; reception bills only if the patient wants it; the nurse does it once
 * it is paid, or first when staff mark it urgent. */
import apiClient from './apiClient'

export type ProcedureStatus = 'ORDERED' | 'DONE' | 'CANCELLED'
export type ProcedureBillingStatus = 'UNBILLED' | 'BILLED' | 'DECLINED'

export interface ProcedureOption {
  service_id: string
  code: string
  name: string
  price?: string | number | null
  gst_rate: string | number
}

export interface ProcedureOrder {
  id: string
  visit_id: string
  patient_id: string
  service_id: string
  service_name: string
  qty: string | number
  unit_price: string | number
  status: ProcedureStatus
  billing_status: ProcedureBillingStatus
  notes?: string | null
  ordered_at: string
  performed_at?: string | null
  performed_notes?: string | null
  urgent: boolean
  urgent_reason?: string | null
  paid?: boolean | null
  cancel_reason?: string | null
  billed_at?: string | null
  uhid?: string | null
  patient_name?: string | null
}

export const procedureService = {
  options: (visitId: string) =>
    apiClient.get<ProcedureOption[]>('/procedure-orders/options', { params: { visit_id: visitId } }).then(r => r.data),
  forVisit: (visitId: string) =>
    apiClient.get<ProcedureOrder[]>(`/procedure-orders/visit/${visitId}`).then(r => r.data),
  pending: (queue: 'nurse' | 'billing') =>
    apiClient.get<ProcedureOrder[]>('/procedure-orders/pending', { params: { queue } }).then(r => r.data),
  order: (body: { visit_id: string; service_id: string; qty: number; notes?: string }) =>
    apiClient.post<ProcedureOrder>('/procedure-orders', body).then(r => r.data),
  bill: (id: string) => apiClient.post<ProcedureOrder>(`/procedure-orders/${id}/bill`).then(r => r.data),
  decline: (id: string, reason: string) =>
    apiClient.post<ProcedureOrder>(`/procedure-orders/${id}/decline`, { reason }).then(r => r.data),
  done: (id: string, body: { notes?: string; urgent?: boolean; urgent_reason?: string }) =>
    apiClient.post<ProcedureOrder>(`/procedure-orders/${id}/done`, body).then(r => r.data),
  cancel: (id: string, reason: string) =>
    apiClient.post<ProcedureOrder>(`/procedure-orders/${id}/cancel`, { reason }).then(r => r.data),
}
