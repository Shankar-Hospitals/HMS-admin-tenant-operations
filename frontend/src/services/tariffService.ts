import apiClient from './apiClient'

/** HMS-R043: the price list. Money comes and goes as text. */
export interface TariffService {
  id: string
  code: string
  name: string
  category: string
  sac_hsn?: string | null
  gst_rate: string
  is_active: boolean
  doctor_id?: string | null
  lab_test_id?: string | null
  /** Today's general price, in the list only. */
  price?: string | null
}
export interface RatePlan { id: string; code: string; name: string; plan_type: string; is_default: boolean; is_active: boolean }
export interface ServicePrice {
  id: string
  service_id: string
  rate_plan_id: string
  facility_id?: string | null
  price: string
  effective_from: string
  effective_to?: string | null
}
export interface CatalogueItem { id: string; code: string; name: string; category: string; gst_rate: string; doctor_id?: string | null; price?: string | null }
export interface Catalogue { rate_plan_id?: string | null; may_type_charges: boolean; items: CatalogueItem[] }
export type TypedCharges = 'billing' | 'counter'
export type ServiceInput = Partial<{ code: string; name: string; category: string; sac_hsn: string | null; gst_rate: string; is_active: boolean }>

export interface BillingRules { typed_charges: TypedCharges; online_refunds: 'manual' | 'automatic'; lab_payment: 'first' | 'later' }

export const tariffService = {
  services: ({ page_size, ...params }: { q?: string; category?: string; include_inactive?: boolean; page: number; page_size: number }) =>
    apiClient.get<TariffService[]>('/tariff/services', { params: { ...params, limit: page_size } }).then(r => r.data),
  addService: (data: ServiceInput) => apiClient.post<TariffService>('/tariff/services', data).then(r => r.data),
  updateService: (id: string, data: ServiceInput) => apiClient.patch<TariffService>(`/tariff/services/${id}`, data).then(r => r.data),
  prices: (id: string) => apiClient.get<ServicePrice[]>(`/tariff/services/${id}/prices`).then(r => r.data),
  changePrice: (id: string, data: { rate_plan_id: string; price: string; effective_from: string }) =>
    apiClient.post<ServicePrice>(`/tariff/services/${id}/price-changes`, data).then(r => r.data),
  plans: (include_inactive = false) => apiClient.get<RatePlan[]>('/tariff/rate-plans', { params: { include_inactive } }).then(r => r.data),
  addPlan: (data: { code: string; name: string; plan_type: string }) => apiClient.post<RatePlan>('/tariff/rate-plans', data).then(r => r.data),
  updatePlan: (id: string, data: { name?: string; is_active?: boolean }) => apiClient.patch<RatePlan>(`/tariff/rate-plans/${id}`, data).then(r => r.data),
  catalogue: (visit_id: string, q: string) => apiClient.get<Catalogue>('/tariff/catalogue', { params: { visit_id, q } }).then(r => r.data),
  setVisitPlan: (visitId: string, rate_plan_id: string) => apiClient.put(`/tariff/visits/${visitId}/rate-plan`, { rate_plan_id }).then(() => undefined),
  rules: () => apiClient.get<BillingRules>('/tariff/billing-rules').then(r => r.data),
  /** Only the rules given are changed. */
  saveRules: (rules: Partial<BillingRules>) => apiClient.put('/tariff/billing-rules', rules).then(() => undefined),
}
