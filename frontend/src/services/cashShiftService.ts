import apiClient from './apiClient'

export interface CashierShift {
  id: string
  user_id: string
  user_role: string
  status: 'OPEN' | 'CLOSED'
  opened_at: string
  opening_float: string
  closed_at?: string | null
  counted?: Record<string, string> | null
  system_totals?: Record<string, string> | null
  variance?: Record<string, string> | null
  total_variance?: string | null
  remarks?: string | null
  collections: Record<string, string>
  collected_total: string
  refunds?: Record<string, string>   // A-50: refunds handed back during the shift
  refunded_total?: string
}

export interface DayEndReport {
  date: string
  open_shifts: number
  shifts: CashierShift[]
  collections_by_mode: Record<string, string>
  collections_by_user: Record<string, Record<string, string>>
  collections_total: string
  refunds_total?: string
  net_total?: string
  total_variance: string
  not_in_shift_by_mode: Record<string, string>
  not_in_shift_total: string
  /** HMS-R044: money by payment account. */
  accounts?: { account: string; collected: string; collected_online: string; refunded: string; refunded_online: string; net: string }[]
  dues_total?: string
  dues_count?: number
}

// Amounts go to the server as strings so they are parsed as exact decimals.
export const cashShiftService = {
  current: () => apiClient.get<CashierShift | null>('/cash-shifts/current').then(r => r.data),
  open: (opening_float: string) =>
    apiClient.post<CashierShift>('/cash-shifts/open', { opening_float }).then(r => r.data),
  close: (id: string, counted: Record<string, string>, remarks?: string) =>
    apiClient.post<CashierShift>(`/cash-shifts/${id}/close`, { counted, remarks }).then(r => r.data),
  dayEnd: (day?: string) =>
    apiClient.get<DayEndReport>('/cash-shifts/reports/day-end', { params: day ? { day } : {} }).then(r => r.data),
}
