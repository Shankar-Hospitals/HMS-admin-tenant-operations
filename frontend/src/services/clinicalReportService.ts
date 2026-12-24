/** A-54: clinical reports. */
import apiClient from './apiClient'

export interface ClinicalRange { start_date?: string; end_date?: string; doctor_id?: string; department_id?: string }

export interface DiagnosisRow {
  group_id?: string | null
  group_name?: string | null
  code: string
  description?: string | null
  consultations: number
  patients: number
  rank: number
}

export interface TopDiagnoses {
  start_date: string
  end_date: string
  group_by?: 'department' | 'doctor' | null
  completed_consultations: number
  rows: DiagnosisRow[]
}

export interface RegisterRow {
  patient_id: string
  uhid: string
  patient_name: string
  phone?: string | null
  first_diagnosed_at: string
  last_diagnosed_at: string
  last_visit_at?: string | null
  diagnosed_visits: number
  codes: string[]
}

export interface ChronicRegister { condition: 'diabetes' | 'hypertension'; icd10_blocks: string[]; patients: number; rows: RegisterRow[] }

export interface TimeStats { count: number; mean_minutes: number | null; median_minutes: number | null; p90_minutes: number | null }

export interface OpdQuality {
  start_date: string
  end_date: string
  visits: number
  waiting_time: TimeStats
  consultation_time: TimeStats
  return_within_72h: { returns: number; visits: number; rate_percent: number | null }
}

const clean = (p: object) => Object.fromEntries(Object.entries(p).filter(([, v]) => v !== undefined && v !== ''))

export const clinicalReportService = {
  topDiagnoses: (range: ClinicalRange, groupBy?: 'department' | 'doctor') =>
    apiClient.get<TopDiagnoses>('/reports/clinical/top-diagnoses', { params: clean({ ...range, group_by: groupBy }) }).then(r => r.data),
  chronicRegister: (condition: 'diabetes' | 'hypertension') =>
    apiClient.get<ChronicRegister>('/reports/clinical/chronic-register', { params: { condition } }).then(r => r.data),
  opdQuality: (range: ClinicalRange) =>
    apiClient.get<OpdQuality>('/reports/clinical/opd-quality', { params: clean(range) }).then(r => r.data),
}
