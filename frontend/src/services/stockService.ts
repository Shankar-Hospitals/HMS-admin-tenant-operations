/** HMS-R056: pharmacy stock by batch, its movements, and corrections that a second person approves. */
import apiClient from './apiClient'

export interface StockLocation { id: string; location_name: string; active: boolean }
export interface StockBatch {
  id: string; medicine_name: string | null; batch_number: string; expiry_date: string | null; status: string
  available_quantity: string; reserved_quantity: string; is_being_counted: boolean; ledger_difference: string | null
}
export interface StockMovement {
  id: string; created_at: string; medicine_name: string | null; batch_number: string | null; transaction_type: string; quantity: string
  previous_balance: string; new_balance: string; reason: string | null; performed_by_name: string | null; approved_by_name: string | null
}
export interface StockAdjustment {
  id: string; medicine_name: string | null; batch_number: string | null; quantity: string; balance_when_asked: string; reason: string
  status: 'PENDING' | 'APPROVED' | 'REJECTED' | 'WITHDRAWN'; requested_by: string; requested_by_name: string | null; requested_at: string
  decided_by_name: string | null; decided_at: string | null; decision_note: string | null
}
interface Paging { page: number; page_size: number }

const get = <T>(path: string, params?: object) => apiClient.get<T>(`/pharmacy/inventory/${path}`, { params }).then(r => r.data)
const post = (path: string, body: object = {}) => apiClient.post<StockAdjustment>(`/pharmacy/inventory/adjustments${path}`, body).then(r => r.data)

export const stockService = {
  locations: () => get<StockLocation[]>('locations'),
  batches: (place: string, q: string, { page, page_size }: Paging) =>
    get<StockBatch[]>('batches', { pharmacy_location_id: place, dispensable_only: false, q: q || undefined, page, limit: page_size }),
  movements: (place: string, filter: { inventory_batch_id?: string; transaction_type?: string; day_from?: string; day_to?: string }, { page, page_size }: Paging) =>
    get<StockMovement[]>('ledger', { pharmacy_location_id: place, ...filter, page, limit: page_size }),
  adjustments: (place: string, paging: Paging) => get<StockAdjustment[]>('adjustments', { pharmacy_location_id: place, ...paging }),
  ask: (body: { inventory_batch_id: string; quantity: string; reason: string; reference_id: string }) => post('', body),
  decide: (id: string, approve: boolean, note?: string) => post(`/${id}/decision`, { approve, note }),
  withdraw: (id: string) => post(`/${id}/withdraw`),
}
