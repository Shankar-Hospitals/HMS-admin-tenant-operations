import apiClient from './apiClient'
import { openFile } from '@/lib/openFile'
import type { LabOrder, LabResult } from '@/types/common'

export interface LabResultPayload {
  results?: Record<string, string>
  notes?: string
  /** Results the lab marks critical by hand. */
  critical_flags?: Record<string, boolean>
}

/** HMS-R070: an order at the billing desk. ``amount`` is before GST, null when a test has no price. */
export interface LabOrderToBill {
  id: string
  visit_id: string
  patient_name: string
  uhid?: string | null
  doctor_name?: string | null
  tests: string[]
  amount?: string | number | null
  ordered_at: string
  holds_lab: boolean
  declined: boolean
  decline_reason?: string | null
}

export const labService = {
  toBill: (visitId?: string) =>
    apiClient.get<LabOrderToBill[]>('/lab/to-bill', { params: visitId ? { visit_id: visitId } : undefined }).then(r => r.data),
  bill: (orderId: string) =>
    apiClient.post<{ id: string; visit_id: string; invoice_id: string }>(`/lab/${orderId}/bill`).then(r => r.data),
  decline: (orderId: string, reason: string) =>
    apiClient.post<LabOrderToBill>(`/lab/${orderId}/decline`, { reason }).then(r => r.data),

  listOrders: (params?: { search?: string; status?: string; visit_id?: string; date_from?: string; date_to?: string; page?: number; page_size?: number }) =>
    apiClient.get<LabOrder[]>('/lab', { params }).then(r => r.data),

  updateStatus: (orderId: string, new_status: string) =>
    apiClient.patch<LabOrder>(`/lab/${orderId}/status`, null, { params: { new_status } }).then(r => r.data),

  rejectOrder: (orderId: string, reason: string) =>
    apiClient.post<LabOrder>(`/lab/${orderId}/reject`, { reason }).then(r => r.data),

  enterResults: (orderId: string, payload: LabResultPayload) =>
    apiClient.post<LabResult>(`/lab/${orderId}/results`, payload).then(r => r.data),

  /** 409 with code CRITICAL_CONFIRMATION_REQUIRED when a value is critical and not yet confirmed. */
  verifyResults: (orderId: string, critical_confirmed = false) =>
    apiClient.post<LabOrder>(`/lab/${orderId}/verify`, { critical_confirmed }).then(r => r.data),

  uploadReport: (orderId: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return apiClient.post<LabResult>(`/lab/${orderId}/results/upload`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then(r => r.data)
  },

  getResults: (orderId: string) =>
    apiClient.get<LabResult>(`/lab/${orderId}/results`).then(r => r.data),

  openReport: (orderId: string) => openFile(`/lab/${orderId}/results/report`),

  /** HMS-R050: the hospital's own report of the verified values, and the label for the tube. */
  openOwnReport: (orderId: string) => openFile(`/lab/${orderId}/report.pdf`),
  openLabel: (orderId: string) => openFile(`/lab/${orderId}/label.pdf`),
  sendReport: (orderId: string) => apiClient.post<{ status: string; version: number }>(`/lab/${orderId}/report/send`).then(r => r.data),

  /** All values as they should be. They count after verifyCorrection, which answers 409 like verifyResults. */
  correctResults: (orderId: string, payload: LabResultPayload & { reason: string }) =>
    apiClient.post<LabOrder>(`/lab/${orderId}/correction`, payload).then(r => r.data),
  verifyCorrection: (orderId: string, critical_confirmed = false) =>
    apiClient.post<LabOrder>(`/lab/${orderId}/correction/verify`, { critical_confirmed }).then(r => r.data),
  withdrawCorrection: (orderId: string) => apiClient.post<LabOrder>(`/lab/${orderId}/correction/withdraw`).then(r => r.data),
}
