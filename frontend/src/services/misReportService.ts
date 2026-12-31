import apiClient from './apiClient'

/** A-20 MIS reports. Money arrives as decimal strings; dates are tenant-local YYYY-MM-DD. */
export interface MisRange { start_date?: string; end_date?: string; facility_id?: string }
interface MisMeta { start_date: string; end_date: string; timezone: string; facility_id?: string | null }

export interface CensusGroup { key: string | null; name: string; total: number; new: number; repeat: number }
export interface CensusReport extends MisMeta {
  total: number; new: number; repeat: number
  by_department: CensusGroup[]; by_doctor: CensusGroup[]; by_channel: CensusGroup[]
}

export interface RevenueFigures { discount: string; tax: string; billed: string; credited: string; net: string }
export interface RevenueGroup extends RevenueFigures { key: string; name: string }
export interface RevenueReport extends MisMeta {
  totals: RevenueFigures; by_department: RevenueGroup[]; by_doctor: RevenueGroup[]; by_service: RevenueGroup[]
}

export interface CollectionMode { mode: string; hospital: string; pharmacy_counter: string; total: string; count: number }
interface SourceTotals { hospital: string; pharmacy_counter: string; total: string }
export interface CollectionsReport extends MisMeta {
  by_mode: CollectionMode[]; collected: SourceTotals; refunded: SourceTotals; net: string
}

export interface NoShowFigures { booked: number; attended: number; no_show: number; pending: number; no_show_rate: string | null }
export interface NoShowGroup extends NoShowFigures { key: string; name: string }
export interface NoShowReport extends MisMeta { totals: NoShowFigures; by_doctor: NoShowGroup[]; by_channel: NoShowGroup[] }

export interface SkippedGroup { key: string | null; name: string; visits: number; skipped: number; taken_later: number; share?: string | null }
export interface VitalsSkippedReport extends MisMeta {
  visits: number; skipped: number; taken_later: number; share: string | null
  by_department: SkippedGroup[]; by_person: SkippedGroup[]; by_reason: SkippedGroup[]
}

const get = <T,>(path: string, params: MisRange) => apiClient.get<T>(`/reports/mis/${path}`, { params }).then(r => r.data)

export const misReportService = {
  census: (params: MisRange) => get<CensusReport>('opd-census', params),
  revenue: (params: MisRange) => get<RevenueReport>('revenue', params),
  collections: (params: MisRange) => get<CollectionsReport>('collections', params),
  vitalsSkipped: (params: MisRange) => get<VitalsSkippedReport>('vitals-skipped', params),
  noShows: (params: MisRange) => get<NoShowReport>('no-shows', params),
}
