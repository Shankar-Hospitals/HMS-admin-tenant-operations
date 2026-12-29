import apiClient from './apiClient'
import type { CriticalValue, LabCriticalLimit } from '@/types/common'

export interface CriticalAlert {
  id: string
  lab_order_id: string
  visit_id: string
  patient_name: string
  uhid: string
  doctor_name?: string | null
  values: CriticalValue[]
  created_at: string
  escalated: boolean
  is_mine: boolean
  can_acknowledge: boolean
  informed_name?: string | null
  informed_at?: string | null
}

export interface CriticalAlertSettings {
  enabled: boolean
  escalation_minutes: number
}

/** HMS-R018. Times are HH:MM, hospital time. */
export interface LabVerificationSettings {
  second_person: boolean
  alone_from: string | null
  alone_to: string | null
}

/** HMS-R017: critical lab results. */
export const labCriticalService = {
  alerts: () => apiClient.get<CriticalAlert[]>('/lab/critical-alerts').then(r => r.data),
  acknowledge: (id: string, note?: string) => apiClient.post(`/lab/critical-alerts/${id}/acknowledge`, { note }).then(r => r.data),
  inform: (id: string, name: string) => apiClient.post(`/lab/critical-alerts/${id}/inform`, { name }).then(r => r.data),
  settings: () => apiClient.get<CriticalAlertSettings>('/lab/critical-settings').then(r => r.data),
  saveSettings: (data: CriticalAlertSettings) => apiClient.put<CriticalAlertSettings>('/lab/critical-settings', data).then(r => r.data),
  verification: () => apiClient.get<LabVerificationSettings>('/lab/verification-settings').then(r => r.data),
  saveVerification: (data: LabVerificationSettings) => apiClient.put<LabVerificationSettings>('/lab/verification-settings', data).then(r => r.data),
  saveLimits: (testId: string, limits: LabCriticalLimit[]) =>
    apiClient.put<{ limits: LabCriticalLimit[] }>(`/lab/tests/${testId}/critical-limits`, { limits }).then(r => r.data.limits),
}
