/** A-52: patient merge (hospital admin). */
import apiClient from './apiClient'

export interface PatientMergePreview {
  source_patient_id: string
  source_uhid: string
  target_patient_id: string
  target_uhid: string
  counts: Record<string, number>
}

export interface PatientMerge {
  id: string
  source_patient_id: string
  target_patient_id: string
  source_uhid: string
  target_uhid: string
  reason: string
  status: 'MERGED' | 'UNDONE'
  merged_at: string
  undone_at?: string | null
  undo_reason?: string | null
  counts: Record<string, number>
}

export const patientMergeService = {
  preview: (sourceId: string, targetId: string) =>
    apiClient.get<PatientMergePreview>('/patient-merges/preview', { params: { source_id: sourceId, target_id: targetId } })
      .then(r => r.data),
  merge: (body: { source_patient_id: string; target_patient_id: string; reason: string }) =>
    apiClient.post<PatientMerge>('/patient-merges', body).then(r => r.data),
  list: () => apiClient.get<PatientMerge[]>('/patient-merges').then(r => r.data),
  undo: (id: string, reason: string) =>
    apiClient.post<PatientMerge>(`/patient-merges/${id}/undo`, { reason }).then(r => r.data),
}
