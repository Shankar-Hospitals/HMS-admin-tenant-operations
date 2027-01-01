import apiClient from './apiClient'

/** HMS-R049: what patients said about their visit, and whether they are asked. */
export interface FeedbackResult {
  id: string; visit_id: string; rating: number | null; comments: string | null; channel: string; submitted_at: string
  doctor_name: string | null; visit_day: string; uhid: string | null
}
export interface FeedbackSettings { enabled: boolean; link_ready: boolean }

export const feedbackService = {
  results: (params: { date_from: string; date_to: string; doctor_id?: string }) => apiClient.get<FeedbackResult[]>('/feedback', { params }).then(r => r.data),
  settings: () => apiClient.get<FeedbackSettings>('/feedback/settings').then(r => r.data),
  save: (enabled: boolean) => apiClient.put<FeedbackSettings>('/feedback/settings', { enabled }).then(r => r.data),
}
