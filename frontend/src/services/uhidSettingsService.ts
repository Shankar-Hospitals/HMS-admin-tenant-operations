import apiClient from './apiClient'

/** A-21: the hospital's UHID series, e.g. SSSH-00001. */
export interface UhidSettings { prefix: string; separator: string; digits: number; next_number: number; next_uhid: string }
export interface UhidSettingsUpdate { prefix: string; separator: string; digits: number; next_number?: number }

export const uhidSettingsService = {
  get: () => apiClient.get<UhidSettings>('/settings/uhid').then(r => r.data),
  put: (body: UhidSettingsUpdate) => apiClient.put<UhidSettings>('/settings/uhid', body).then(r => r.data),
}
