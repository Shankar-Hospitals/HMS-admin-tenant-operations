/** A-17: patient allergies, banner data, free follow-ups and clinical document settings. */
import { useQuery } from '@tanstack/react-query'
import apiClient from './apiClient'
import type { Appointment } from '@/types/common'

export type AllergyType = 'drug' | 'food' | 'other'
export type AllergySeverity = 'mild' | 'moderate' | 'severe' | 'unknown'

export interface PatientAllergy {
  id: string
  patient_id: string
  allergen: string
  allergy_type: AllergyType
  reaction?: string | null
  severity: AllergySeverity
  source: string
  is_active: boolean
  created_at: string
}

export interface PatientBanner {
  patient_id: string
  visit_id?: string | null
  allergies: PatientAllergy[]
  known_no_allergies?: boolean | null
  alerts: { id: string; alert_type: string; severity: string; description: string }[]
  follow_up_of_visit_id?: string | null
}

export interface FollowUpEligibility {
  eligible: boolean
  reason: string
  window_days: number
  free_visits: number
  used: number
  index_visit_id?: string | null
  index_visit_date?: string | null
  days_since?: number | null
  /** HMS-R053: the package or health card that pays for it, or for part of it, and what is left before GST. */
  covered_by?: string | null
  to_pay?: string | null
}

export interface PatientScreenSetting {
  enabled: boolean
  /** A-60: this server has a local model that suggests pictures from the notes. */
  suggest_from_notes?: boolean
}

export const patientClinicalService = {
  banner: (patientId: string) =>
    apiClient.get<PatientBanner>(`/patient-allergies/banner/patient/${patientId}`).then(r => r.data),
  addAllergy: (body: { patient_id: string; allergen: string; allergy_type: AllergyType; reaction?: string;
    severity: AllergySeverity }) => apiClient.post<PatientAllergy>('/patient-allergies', body).then(r => r.data),
  inactivateAllergy: (id: string, reason: string) =>
    apiClient.post<PatientAllergy>(`/patient-allergies/${id}/inactivate`, { reason }).then(r => r.data),
  followUpEligibility: (patientId: string, doctorId: string) =>
    apiClient.get<FollowUpEligibility>('/follow-ups/eligibility', { params: { patient_id: patientId, doctor_id: doctorId } })
      .then(r => r.data),
  bookFollowUp: (visitId: string) =>
    apiClient.post<Appointment>('/follow-ups/book', { visit_id: visitId }).then(r => r.data),
  /** A-58: whether the hospital uses a patient-facing display in consulting rooms. */
  getPatientScreen: () => apiClient.get<PatientScreenSetting>('/settings/patient-screen').then(r => r.data),
  putPatientScreen: (enabled: boolean) =>
    apiClient.put<PatientScreenSetting>('/settings/patient-screen', { enabled }).then(r => r.data),

  getDocumentSettings: () =>
    apiClient.get<{ show_diagnosis_on_patient_copy: boolean }>('/settings/clinical-documents').then(r => r.data),
  putDocumentSettings: (show: boolean) =>
    apiClient.put<{ show_diagnosis_on_patient_copy: boolean }>('/settings/clinical-documents',
      { show_diagnosis_on_patient_copy: show }).then(r => r.data),
}

/** Server-side free follow-up preview for a check-in (the server applies the same rule at check-in). */
export function useFollowUpEligibility(patientId?: string, doctorId?: string) {
  return useQuery({
    queryKey: ['follow-up-eligibility', patientId, doctorId],
    queryFn: () => patientClinicalService.followUpEligibility(patientId!, doctorId!),
    enabled: !!patientId && !!doctorId,
    staleTime: 30_000,
  })
}
