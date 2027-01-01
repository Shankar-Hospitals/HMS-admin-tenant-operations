import apiClient from './apiClient'

/** HMS-R046. Every search is itself written to the audit log by the server. */
export interface AuditFilters { date_from: string; date_to: string; user_id?: string; uhid?: string; action?: string; resource_type?: string }

export interface AuditEntry {
  id: string
  at: string
  user_id: string | null
  /** null: done by HMS itself. */
  user_name: string | null
  role: string | null
  action: string
  resource_type: string
  resource_id: string | null
  patient_uhid: string | null
  visit_id: string | null
  reason: string | null
  changes: { field: string; before?: unknown; after?: unknown }[]
  /** The reader may know that it happened and which fields, not what was written. */
  contents_hidden: boolean
  source_ip: string | null
  request_id: string | null
}

export interface AuditOptions { people: { id: string; name: string; role: string }[]; actions: string[]; resource_types: string[] }

export const auditLogService = {
  options: () => apiClient.get<AuditOptions>('/audit-logs/options').then(r => r.data),
  search: (params: AuditFilters & { page: number; page_size: number }) => apiClient.get<AuditEntry[]>('/audit-logs', { params }).then(r => r.data),
}
