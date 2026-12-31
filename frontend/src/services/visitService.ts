import type { Measurement, VitalLevels, VitalRule } from '@/lib/vitalRequirements'
import apiClient from './apiClient'
import type { SkipReason, Visit, VisitStatus, VisitTestWait, Vitals, Consultation } from '@/types/common'

export interface VisitCreate {
  patient_id: string
  doctor_id: string
  appointment_id?: string
  department_id?: string
}

export interface VitalsCreate {
  visit_id: string
  temperature?: number
  pulse?: number
  respiratory_rate?: number
  bp_systolic?: number
  bp_diastolic?: number
  spo2?: number
  pain_score?: number
  height?: number
  weight?: number
  blood_glucose?: number
  chief_complaint?: string
  allergies?: string
  known_no_allergies?: boolean
  general_condition?: string
  level_of_consciousness?: string
  nurse_notes?: string
  /** HMS-R037: why a measurement was not taken. */
  not_taken?: Partial<Record<Measurement, string>>
  status?: 'draft' | 'completed'
}

export interface ConsultationCreate {
  visit_id: string
  status?: 'draft' | 'in_progress' | 'completed' | 'amended'
  chief_complaint?: string
  history?: string
  examination?: string
  diagnosis_icd10?: DiagnosisPayload[]   // final diagnosis (A-47)
  provisional_diagnosis_icd10?: DiagnosisPayload[]   // A-47
  advice?: string   // A-47: printed on the prescription
  notes?: string
  follow_up_date?: string
  free_text_diagnosis_reason?: string
  amendment_reason?: string   // A-47: required with status 'amended'
}

export interface DiagnosisPayload {
  code?: string
  description: string
  master_id?: string
  free_text?: boolean
}

/** A-47: one stored version of a consultation (1 at completion, then one per amendment). */
export interface ConsultationVersion {
  version: number
  snapshot: {
    status?: string
    chief_complaint?: string | null
    history?: string | null
    examination?: string | null
    provisional_diagnosis_icd10?: DiagnosisPayload[] | null
    diagnosis_icd10?: DiagnosisPayload[] | null
    advice?: string | null
    notes?: string | null
    follow_up_date?: string | null
  }
  reason?: string | null
  created_by?: string | null
  created_by_name?: string | null
  created_by_role?: string | null
  created_at: string
}

/** A review by a colleague is not a hand-over (decision 28 Dec). */
export type HandOverReason = 'ON_LEAVE' | 'UNAVAILABLE'

export interface VisitToCover {
  id: string
  status: VisitStatus
  patient_name: string
  uhid?: string | null
  doctor_name?: string | null
  token_no?: number | null
}

export const visitService = {
  /** Today's visits plus older open ones, today's first; one page, the largest the server gives (HMS-R004). */
  list: (params?: { patient_id?: string; status?: string; department_id?: string; open_only?: boolean; vitals_owed?: boolean; date_from?: string; date_to?: string; page?: number; page_size?: number }) =>
    apiClient.get<Visit[]>('/visits', { params: { page_size: 200, ...params } }).then(r => r.data),

  get: (id: string) =>
    apiClient.get<Visit>(`/visits/${id}`).then(r => r.data),

  create: (data: VisitCreate) =>
    apiClient.post<Visit>('/visits', data).then(r => r.data),

  updateStatus: (id: string, status: VisitStatus) =>
    apiClient.patch<Visit>(`/visits/${id}/status`, { status }).then(r => r.data),

  // A-61: the patient leaves for a test and comes back; the visit stays in consultation throughout
  sendForTest: (id: string, note?: string) =>
    apiClient.post<VisitTestWait>(`/visits/${id}/send-for-test`, { note: note || undefined }).then(r => r.data),
  callBackIn: (id: string) =>
    apiClient.post(`/visits/${id}/call-back-in`).then(() => undefined),

  // HMS-R003: colleagues' patients in the doctor's department, and the recorded hand-over
  cover: () =>
    apiClient.get<VisitToCover[]>('/visits/cover').then(r => r.data),
  handOver: (id: string, data: { reason: HandOverReason; note?: string }) =>
    apiClient.post<Visit>(`/visits/${id}/hand-over`, data).then(r => r.data),

}

export const vitalsService = {
  record: (data: VitalsCreate) =>
    apiClient.post<Vitals>('/vitals', data).then(r => r.data),

  get: (visitId: string) =>
    apiClient.get<Vitals>(`/vitals/${visitId}`).then(r => r.data),

  // HMS-R037: what this visit's form asks for, and the hospital's rules behind it
  requirementsFor: (visitId: string) =>
    apiClient.get<{ levels: VitalLevels }>(`/vitals/requirements/${visitId}`).then(r => r.data.levels),
  rules: () =>
    apiClient.get<{ rules: VitalRule[] }>('/vitals/requirements').then(r => r.data.rules),
  setRules: (rules: VitalRule[]) =>
    apiClient.put<{ rules: VitalRule[] }>('/vitals/requirements', { rules }).then(r => r.data.rules),

  // HMS-R045: to the doctor without vitals, and who may decide that
  skip: ({ visitId, ...body }: { visitId: string; reason: SkipReason; note?: string }) =>
    apiClient.post(`/vitals/${visitId}/skip`, body).then(() => undefined),
  skipAllowed: () =>
    apiClient.get<{ allowed: boolean }>('/vitals/skip-allowed').then(r => r.data.allowed),
  skipRule: () =>
    apiClient.get<VitalsSkipRule>('/vitals/skip-rule').then(r => r.data),
  saveSkipRule: (rule: VitalsSkipRule) =>
    apiClient.put<VitalsSkipRule>('/vitals/skip-rule', rule).then(r => r.data),

  // A-49: abnormal-vitals ranges (flag below `low`, above `high`; null turns a bound off)
  flagRanges: () =>
    apiClient.get<{ ranges: VitalFlagRanges }>('/vitals/flag-ranges').then(r => r.data.ranges),
  setFlagRanges: (ranges: VitalFlagRanges) =>
    apiClient.put<{ ranges: VitalFlagRanges }>('/vitals/flag-ranges', { ranges }).then(r => r.data.ranges),
}

export interface VitalsSkipRule { enabled: boolean; nurse_ids: string[] }

export type VitalFlagRanges = Record<string, { low: number | null; high: number | null }>

export const consultationService = {
  create: (data: ConsultationCreate) =>
    apiClient.post<Consultation>('/consultations', data).then(r => r.data),

  update: (visitId: string, data: Partial<ConsultationCreate>) =>
    apiClient.patch<Consultation>(`/consultations/${visitId}`, data).then(r => r.data),

  get: (visitId: string) =>
    apiClient.get<Consultation>(`/consultations/${visitId}`).then(r => r.data),

  versions: (visitId: string) =>
    apiClient.get<ConsultationVersion[]>(`/consultations/${visitId}/versions`).then(r => r.data),
}
