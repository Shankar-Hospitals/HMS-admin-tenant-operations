import apiClient from './apiClient'

/** HMS-R029: what the hospital still has to enter before it can start. */
export interface SetupItem { key: string; state: 'ready' | 'missing' | 'not_used'; detail: string }
export interface SetupChecklist { ready: boolean; items: SetupItem[] }

export const setupChecklistService = {
  get: () => apiClient.get<SetupChecklist>('/setup-checklist').then(r => r.data),
  loadIcd10: () => apiClient.post<{ added: number }>('/setup-checklist/icd10').then(r => r.data),
}
