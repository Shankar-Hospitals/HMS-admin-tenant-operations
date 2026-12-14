/** A-27: medical certificates, procedure consent forms and the hospital's templates for them. */
import apiClient from './apiClient'

export type CertificateKind = 'sick_leave' | 'fitness' | 'general'
export type TemplateKind = CertificateKind | 'consent'

export interface CertificateTemplate {
  id: string
  kind: TemplateKind
  name: string
  body: string
  is_active: boolean
  created_at: string
}

export interface MedicalCertificate {
  id: string
  certificate_number: string
  visit_id: string
  patient_id: string
  kind: CertificateKind
  from_date?: string | null
  to_date?: string | null
  days?: number | null
  diagnosis?: string | null
  addressed_to?: string | null
  body: string
  remarks?: string | null
  status: 'ISSUED' | 'CANCELLED'
  issued_on: string
  cancelled_at?: string | null
  cancel_reason?: string | null
  created_at: string
  doctor_name?: string | null
}

export interface ConsentForm {
  id: string
  consent_number: string
  visit_id: string
  patient_id: string
  procedure_name: string
  body: string
  status: 'PENDING_SIGNATURE' | 'SIGNED' | 'CANCELLED'
  signer_name?: string | null
  signer_relation?: string | null
  witness_name?: string | null
  signed_via?: 'signature' | 'scan' | null
  signed_at?: string | null
  cancelled_at?: string | null
  cancel_reason?: string | null
  created_at: string
  doctor_name?: string | null
}

export interface CertificateList {
  certificates: MedicalCertificate[]
  consent_forms: ConsentForm[]
}

export interface CertificateCreate {
  visit_id: string
  kind: CertificateKind
  template_id?: string
  from_date?: string
  to_date?: string
  diagnosis?: string
  addressed_to?: string
  remarks?: string
}

export interface SignerDetails {
  signer_name: string
  signer_relation: string
  witness_name?: string
}

const blob = (url: string) => apiClient.get<Blob>(url, { responseType: 'blob' }).then(r => r.data)

export const certificateService = {
  templates: (kind?: TemplateKind, includeInactive = false) =>
    apiClient.get<CertificateTemplate[]>('/certificate-templates', { params: { kind, include_inactive: includeInactive || undefined } }).then(r => r.data),
  placeholders: () =>
    apiClient.get<Record<TemplateKind, { placeholders: string[]; default_body: string }>>('/certificate-templates/placeholders').then(r => r.data),
  createTemplate: (body: { kind: TemplateKind; name: string; body: string }) =>
    apiClient.post<CertificateTemplate>('/certificate-templates', body).then(r => r.data),
  updateTemplate: (id: string, body: Partial<Pick<CertificateTemplate, 'name' | 'body' | 'is_active'>>) =>
    apiClient.patch<CertificateTemplate>(`/certificate-templates/${id}`, body).then(r => r.data),

  forVisit: (visitId: string) => apiClient.get<CertificateList>(`/certificates/visit/${visitId}`).then(r => r.data),
  forPatient: (patientId: string) => apiClient.get<CertificateList>(`/certificates/patient/${patientId}`).then(r => r.data),
  issue: (body: CertificateCreate) => apiClient.post<MedicalCertificate>('/certificates', body).then(r => r.data),
  cancel: (id: string, reason: string) =>
    apiClient.post<MedicalCertificate>(`/certificates/${id}/cancel`, { reason }).then(r => r.data),
  pdf: (id: string) => blob(`/certificates/${id}/pdf`),

  createConsent: (body: { visit_id: string; procedure_name: string; template_id?: string }) =>
    apiClient.post<ConsentForm>('/consent-forms', body).then(r => r.data),
  sign: (id: string, body: SignerDetails & { signature_png: string }) =>
    apiClient.post<ConsentForm>(`/consent-forms/${id}/signature`, body).then(r => r.data),
  uploadScan: (id: string, file: File, signer: SignerDetails) => {
    const form = new FormData()
    form.append('file', file)
    form.append('signer_name', signer.signer_name)
    form.append('signer_relation', signer.signer_relation)
    if (signer.witness_name) form.append('witness_name', signer.witness_name)
    // Let the browser set the multipart boundary: override apiClient's default JSON content type.
    return apiClient.post<ConsentForm>(`/consent-forms/${id}/scan`, form, { headers: { 'Content-Type': undefined } }).then(r => r.data)
  },
  cancelConsent: (id: string, reason: string) =>
    apiClient.post<ConsentForm>(`/consent-forms/${id}/cancel`, { reason }).then(r => r.data),
  consentPdf: (id: string) => blob(`/consent-forms/${id}/pdf`),
  signedFile: (id: string) => blob(`/consent-forms/${id}/signed-file`),
}

export const CERTIFICATE_LABELS: Record<TemplateKind, string> = {
  sick_leave: 'Sick leave',
  fitness: 'Fitness',
  general: 'To whom it may concern',
  consent: 'Procedure consent',
}

/** Save a PDF or file the browser fetched with the user's token. */
export function download(data: Blob, filename: string) {
  const url = URL.createObjectURL(data)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}
