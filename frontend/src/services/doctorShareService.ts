/** A-32 (HMS-R053): share of consultants. Money and percentages come and go as text; a month is its first day. */
import apiClient from './apiClient'

export type PartKind = 'amount' | 'percent'
export interface ShareTerms { effective_from: string; is_consultant: boolean; monthly_amount: string; guaranteed: boolean; hospital_kind: PartKind; hospital_part: string }
export interface DoctorTerms { doctor_id: string; doctor_name: string; specialization?: string | null; current: ShareTerms | null; later: ShareTerms[] }
export interface ProcedurePart { effective_from: string; doctor_kind: PartKind; doctor_part: string }
export interface ProcedureShares { service_id: string; name: string; code: string; current: ProcedurePart | null; later: ProcedurePart[] }
export interface ShareRow { doctor_id: string; doctor_name: string; patients: number; fees: string; consultation: string; fixed: string; procedure: string; package: string; share: string }
export interface ShareLine { day: string; uhid: string | null; description: string; kind: 'consultation' | 'procedure' | 'package' | 'fixed'; fee: string; share: string }
export interface ShareStatement { month: string; closed_at: string | null; can_close: boolean; total: string; doctors: ShareRow[]; lines: ShareLine[] }

export const doctorShareService = {
  terms: () => apiClient.get<DoctorTerms[]>('/doctor-share/terms').then(r => r.data),
  saveTerms: (doctorId: string, terms: ShareTerms) => apiClient.put<ShareTerms>(`/doctor-share/terms/${doctorId}`, terms).then(r => r.data),
  procedures: () => apiClient.get<ProcedureShares[]>('/doctor-share/procedures').then(r => r.data),
  saveProcedure: (serviceId: string, part: ProcedurePart) => apiClient.put<ProcedurePart>(`/doctor-share/procedures/${serviceId}`, part).then(r => r.data),
  /** With a doctor also every charge. */
  statement: (month: string, doctor_id?: string) => apiClient.get<ShareStatement>('/doctor-share/statement', { params: { month, doctor_id } }).then(r => r.data),
  mine: (month: string) => apiClient.get<ShareStatement>('/doctor-share/mine', { params: { month } }).then(r => r.data),
  close: (month: string, expected_total: string) => apiClient.post<ShareStatement>('/doctor-share/close', { month, expected_total }).then(r => r.data),
}
