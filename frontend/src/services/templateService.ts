import apiClient from './apiClient'

/** A-28: doctor templates, favourites and order sets. */
export type TemplateKind = 'consultation' | 'diagnosis' | 'rx_set' | 'order_set'

export interface ClinicalTemplate {
  id: string
  kind: TemplateKind
  name: string
  scope: 'own' | 'department' | 'hospital'
  content: Record<string, unknown>
  is_active: boolean
}

export interface TemplateApplyResult {
  items: Record<string, unknown>[]
  skipped: { medicine?: string; test_name?: string | null; reason: string }[]
  follow_up_days?: number | null
}

export const templateService = {
  list: (kind?: TemplateKind) =>
    apiClient.get<ClinicalTemplate[]>('/clinical-templates', { params: kind ? { kind } : {} }).then(r => r.data),
  create: (data: { kind: TemplateKind; name: string; content: Record<string, unknown> }) =>
    apiClient.post<ClinicalTemplate>('/clinical-templates', data).then(r => r.data),
  apply: (id: string) =>
    apiClient.get<TemplateApplyResult>(`/clinical-templates/${id}/apply`).then(r => r.data),
}
