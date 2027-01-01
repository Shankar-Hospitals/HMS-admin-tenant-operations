import apiClient from './apiClient'

/** HMS-R047: the hospital admin's rules for online booking. */
export interface BookingRules { enabled: boolean; days_ahead: number; min_notice_minutes: number; change_until_hours: number; hidden_doctor_ids: string[]; pay_online: 'off' | 'optional' | 'required' }
export interface BookingSettings extends BookingRules { page_path: string | null; sms_ready: boolean; notice_ready: boolean; payments_ready: boolean }

export const onlineBookingSettingsService = {
  get: () => apiClient.get<BookingSettings>('/settings/online-booking').then(r => r.data),
  save: (rules: BookingRules) => apiClient.put<BookingSettings>('/settings/online-booking', rules).then(r => r.data),
}
