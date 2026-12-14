import apiClient from './apiClient'

/** A-48: privacy notice and patient consent (DPDP). */
export type ConsentPurpose = 'treatment' | 'messaging' | 'research'
export const CONSENT_PURPOSES: { key: ConsentPurpose; label: string }[] = [
  { key: 'treatment', label: 'Use my health information for my treatment' },
  { key: 'messaging', label: 'Send me reminders and other non-essential messages (WhatsApp/SMS)' },
  { key: 'research', label: 'Use my de-identified information for research' },
]

export interface PrivacyNotice {
  id: string
  version: number
  text_en: string
  local_language?: string | null
  text_local?: string | null
  published_at: string
}

export interface ConsentAnswers {
  notice_version: number
  purposes: Record<ConsentPurpose, boolean>
}

export interface PurposeStatus {
  granted: boolean
  active: boolean
  notice_version: number
  channel: string
  given_at: string
  withdrawn_at?: string | null
  withdraw_reason?: string | null
}

export interface ConsentStatus {
  current_notice_version?: number | null
  needs_consent: boolean
  purposes: Record<ConsentPurpose, PurposeStatus | null>
}

export const consentService = {
  /** The current notice, or null when the hospital has not published one. */
  currentNotice: () =>
    apiClient.get<PrivacyNotice>('/privacy-notices/current').then(r => r.data).catch(err => {
      if ((err as { response?: { status?: number } })?.response?.status === 404) return null
      throw err
    }),
  listNotices: () => apiClient.get<PrivacyNotice[]>('/privacy-notices').then(r => r.data),
  publish: (data: { text_en: string; local_language?: string; text_local?: string }) =>
    apiClient.post<PrivacyNotice>('/privacy-notices', data).then(r => r.data),
  status: (patientId: string) =>
    apiClient.get<ConsentStatus>(`/patients/${patientId}/consents`).then(r => r.data),
  capture: (patientId: string, data: ConsentAnswers) =>
    apiClient.post<ConsentStatus>(`/patients/${patientId}/consents`, data).then(r => r.data),
  withdraw: (patientId: string, purpose: ConsentPurpose, reason?: string) =>
    apiClient.post<ConsentStatus>(`/patients/${patientId}/consents/${purpose}/withdraw`, { reason }).then(r => r.data),
}
