/** A-33 (HMS-R053): the books of a day as a file for Tally. */
import apiClient from './apiClient'

export interface TallyNames { ledgers: Record<string, string>; voucher_types: Record<string, string> }
export interface TallyOverview { last_day: string | null; last_made_at: string | null; yesterday: string; changed: string[] }

export const tallyService = {
  overview: () => apiClient.get<TallyOverview>('/tally').then(r => r.data),
  names: () => apiClient.get<TallyNames>('/tally/names').then(r => r.data),
  saveNames: (names: TallyNames) => apiClient.put<TallyNames>('/tally/names', names).then(r => r.data),
  file: (first: string, last: string) => apiClient.post<Blob>('/tally/file', { first, last }, { responseType: 'blob' }).then(r => r.data),
}
