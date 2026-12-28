/** A-64: specialist opinions. The visit's doctor asks and keeps the patient; the specialist signs an opinion. */
import apiClient from './apiClient'

export type OpinionStatus = 'REQUESTED' | 'SEE_PATIENT' | 'ANSWERED' | 'DECLINED' | 'CANCELLED'

export interface OpinionItem {
  id: string
  visit_id: string
  patient_id: string
  status: OpinionStatus
  urgency: 'routine' | 'urgent'
  question: string
  to_doctor_id?: string | null
  created_at: string
  called_in_at?: string | null
  token_no?: number | null
  visit_declined_reason?: string | null
  signed_at?: string | null
  read_at?: string | null
  close_reason?: string | null
  fee: string | number
  billing_status: 'NONE' | 'UNBILLED' | 'BILLED'
  patient_name?: string | null
  uhid?: string | null
  from_doctor_name?: string | null
  to_doctor_name?: string | null
  to_department_name?: string | null
}

export interface OpinionFile {
  id: string
  label: string
  content_type: string
  size_bytes: number
}

export interface OpinionText {
  findings: string
  advice: string
  suggested_medicines: string
  advise_visit: boolean
}

export interface Opinion extends OpinionItem {
  findings?: string | null
  advice?: string | null
  suggested_medicines?: string | null
  advise_visit: boolean
  signed_name?: string | null
  signed_registration?: string | null
  files: OpinionFile[]
}

export interface OpinionCase {
  opinion: Opinion
  patient: { name?: string | null; uhid?: string | null; gender?: string | null; age?: number | null }
  clinical: {
    chief_complaint?: string | null
    history?: string | null
    examination?: string | null
    diagnosis?: { code?: string | null; description?: string | null }[]
    provisional_diagnosis?: { code?: string | null; description?: string | null }[]
    allergies?: { allergen: string; reaction?: string | null }[]
    known_no_allergies?: boolean | null
    vitals?: Record<string, number>
    advice?: string | null
  }
  notes?: string | null
  medicines: { medicine: string; strength?: string | null; dose?: string | null; frequency?: string | null; duration?: string | null; route?: string | null; instructions?: string | null }[]
  prescription_instructions?: string | null
  lab_orders: {
    id: string
    status: string
    tests: { test_name?: string; test?: string }[]
    results?: Record<string, unknown> | null
    notes?: string | null
    critical_flags?: Record<string, unknown> | null
    has_report: boolean
  }[]
}

export interface OpinionDeskItem {
  id: string
  visit_id: string
  kind: 'to_bill' | 'advised_visit' | 'refund_due'
  patient_name?: string | null
  uhid?: string | null
  doctor_name?: string | null
  department_name?: string | null
  urgency: 'routine' | 'urgent'
  status: OpinionStatus
  fee: string | number
  token_no?: number | null
}

export interface OpinionFees {
  review_fee: string | number
  visit_fee: string | number | null
}

const act = (id: string, action: string, body?: unknown) =>
  apiClient.post<Opinion>(`/opinions/${id}/${action}`, body).then(r => r.data)

export const opinionService = {
  // the visit's doctor
  request: (body: { visit_id: string; to_doctor_id?: string; to_department_id?: string; question: string; urgency: 'routine' | 'urgent' }) =>
    apiClient.post<Opinion>('/opinions', body).then(r => r.data),
  attach: (id: string, label: string, file: File) => {
    const form = new FormData()
    form.append('label', label)
    form.append('file', file)
    return apiClient.post<OpinionFile>(`/opinions/${id}/files`, form, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then(r => r.data)
  },
  forVisit: (visitId: string) => apiClient.get<Opinion[]>(`/opinions/visit/${visitId}`).then(r => r.data),
  mine: () => apiClient.get<OpinionItem[]>('/opinions/mine').then(r => r.data),
  cancel: (id: string, reason: string) => act(id, 'cancel', { reason }),
  markRead: (id: string) => act(id, 'read'),

  // the specialist
  incoming: () => apiClient.get<OpinionItem[]>('/opinions/incoming').then(r => r.data),
  case: (id: string) => apiClient.get<OpinionCase>(`/opinions/${id}/case`).then(r => r.data),
  seePatient: (id: string) => act(id, 'see-patient'),
  reportsOnly: (id: string) => act(id, 'reports-only'),
  callIn: (id: string) => act(id, 'call-in'),
  saveDraft: (id: string, text: OpinionText) => apiClient.put<Opinion>(`/opinions/${id}/draft`, text).then(r => r.data),
  sign: (id: string, text: OpinionText) => act(id, 'sign', text),
  decline: (id: string, reason: string) => act(id, 'decline', { reason }),

  /** Opens in a new tab. The file needs the staff login, so it is fetched first. */
  openFile: async (id: string, fileId: string) => {
    const tab = window.open('', '_blank')
    try {
      const { data } = await apiClient.get<Blob>(`/opinions/${id}/files/${fileId}`, { responseType: 'blob' })
      const url = URL.createObjectURL(data)
      if (tab) tab.location.href = url
      setTimeout(() => URL.revokeObjectURL(url), 60_000)
    } catch (error) {
      tab?.close()
      throw error
    }
  },
  labReportUrl: (id: string, orderId: string) =>
    apiClient.get<{ url: string }>(`/opinions/${id}/lab-reports/${orderId}`).then(r => r.data.url),

  // reception
  reception: () => apiClient.get<OpinionDeskItem[]>('/opinions/reception').then(r => r.data),
  bill: (id: string) => apiClient.post<OpinionDeskItem>(`/opinions/${id}/bill`).then(r => r.data),
  patientDeclines: (id: string, reason: string) =>
    apiClient.post<OpinionDeskItem>(`/opinions/${id}/patient-declines`, { reason }).then(r => r.data),

  // hospital admin
  fees: () => apiClient.get<OpinionFees>('/opinions/settings').then(r => r.data),
  setFees: (fees: OpinionFees) => apiClient.put<OpinionFees>('/opinions/settings', fees).then(r => r.data),
}
