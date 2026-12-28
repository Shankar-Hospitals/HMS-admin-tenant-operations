import apiClient from './apiClient'
import type { LabOrder, LabResult } from '@/types/common'

export interface LabResultPayload {
  results?: Record<string, string>
  notes?: string
  /** Results the lab marks critical by hand. */
  critical_flags?: Record<string, boolean>
}

export const labService = {
  listOrders: (params?: { status?: string; visit_id?: string; date_from?: string; date_to?: string; page?: number; page_size?: number }) =>
    apiClient.get<LabOrder[]>('/lab', { params }).then(r => r.data),

  updateStatus: (orderId: string, new_status: string) =>
    apiClient.patch<LabOrder>(`/lab/${orderId}/status`, null, { params: { new_status } }).then(r => r.data),

  rejectOrder: (orderId: string) =>
    apiClient.post<LabOrder>(`/lab/${orderId}/reject`).then(r => r.data),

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

  getReportUrl: async (orderId: string): Promise<string> => {
    const response = await apiClient.get(`/lab/${orderId}/results/report`)
    return response.data.url
  },
}
