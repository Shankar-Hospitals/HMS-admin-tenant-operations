import type { DeliveryStatus, SendVia } from '@/lib/signInMessage'
import apiClient from './apiClient'
import type { PatientPrescriptionView } from '@/features/patient-screen/channel'
import type { Prescription, Invoice, Doctor, Department, PaymentRule, Appointment, AppointmentSlot, CheckInResult } from '@/types/common'

export interface MedicineItemCreate {
  medicine?: string
  medicine_master_id?: string
  medicine_product_id?: string
  is_free_text?: boolean
  free_text_reason?: string
  strength?: string
  dosage_form?: string
  dose: string
  frequency: string
  food_instruction?: string
  duration: string
  route: string
  quantity?: string
  quantity_override_reason?: string
  safety_override_reason?: string   // A-26
  timing_relative_to_food?: string
  notes?: string
}

export interface PrescriptionCreate {
  visit_id: string
  medicines?: MedicineItemCreate[]
  instructions?: string
  lab_tests?: { test_id: string; notes?: string }[]
}

/** HMS-R002: the prescription as it stood at completion or after one amendment. */
export interface PrescriptionVersion {
  version: number
  medicines: { medicine?: string; strength?: string | null; dose?: string | null; frequency?: string | null;
    duration?: string | null; quantity?: string | null }[]
  instructions?: string | null
  reason?: string | null
  created_by_name?: string | null
  created_at: string
}

export interface InvoiceCreate {
  visit_id: string
  /** Added to the visit's open bill. GST comes from the tariff service or ``gst_rate`` (default 0). */
  line_items?: { description?: string; amount?: number; service_id?: string; qty?: number; gst_rate?: number }[]
  discount?: number
}

/** A-26: an allergy or interaction warning for one prescription item. */
export interface SafetyWarning {
  type: 'allergy' | 'interaction'
  severity: 'allergy' | 'minor' | 'moderate' | 'major' | 'contraindicated'
  blocking: boolean
  item_index: number
  other_index?: number
  medicine: string
  other: string
  source?: 'this_prescription' | 'recent_prescription'
  note?: string
}

export const SAFETY_OVERRIDE_REQUIRED = 'SAFETY_OVERRIDE_REQUIRED'

export interface PrescriptionDraft { form: Record<string, unknown>; saved_at: string; saved_by_name: string | null }

export const prescriptionService = {
  safetyCheck: (data: { visit_id: string; items: MedicineItemCreate[] }) =>
    apiClient.post<{ warnings: SafetyWarning[]; blocking: boolean }>('/prescriptions/safety-check', data).then(r => r.data),

  create: (data: PrescriptionCreate) =>
    apiClient.post<Prescription>('/prescriptions', data).then(r => r.data),

  /** After the consultation is completed this is an amendment and needs ``amendment_reason`` (HMS-R002). */
  update: (visitId: string, data: Omit<PrescriptionCreate, 'visit_id'> & { amendment_reason?: string }) =>
    apiClient.patch<Prescription>(`/prescriptions/${visitId}`, data).then(r => r.data),

  versions: (visitId: string) =>
    apiClient.get<PrescriptionVersion[]>(`/prescriptions/${visitId}/versions`).then(r => r.data),

  get: (visitId: string) =>
    apiClient.get<Prescription>(`/prescriptions/${visitId}`).then(r => r.data),

  /** HMS-R024: the page as typed and not saved, or null. The pharmacy never sees it. */
  getDraft: (visitId: string) =>
    apiClient.get<PrescriptionDraft | null>(`/prescriptions/${visitId}/draft`).then(r => r.data),
  keepDraft: (visitId: string, form: object) =>
    apiClient.put(`/prescriptions/${visitId}/draft`, form).then(() => undefined),
  discardDraft: (visitId: string) =>
    apiClient.delete(`/prescriptions/${visitId}/draft`).then(() => undefined),

  /** A-58: the saved prescription with only the fields a patient may see. */
  patientView: (visitId: string) =>
    apiClient.get<PatientPrescriptionView>(`/prescriptions/${visitId}/patient-view`).then(r => r.data),
}

export interface BillingApprovalRequest {
  id: string
  invoice_id: string
  kind: 'DISCOUNT' | 'CANCELLATION'
  status: 'PENDING' | 'APPROVED' | 'REJECTED'
  amount?: string | null
  percent?: string | null
  reason: string
  requested_by?: string
  requested_role: string
  requested_at: string
  decision_note?: string | null
  /** The bill it is about, in the list only (HMS-R042). */
  visit_id?: string | null
  patient_name?: string | null
  uhid?: string | null
  patient_age?: string | null
  patient_gender?: string | null
  bill_total?: string | null
}

/** HMS-R044: who the money belongs to. Nothing means the hospital. */
export type PaymentAccount = 'hospital' | 'pharmacy' | 'lab'
/** HMS-R044: a credit note returns money to each online payment it goes back to. `pending`: HMS is sending it. */
export interface RefundPart { id: string; amount: string; payment_method?: string | null; account?: PaymentAccount | null; status: string; failure?: string | null }

// HMS-R042: the money screens. Money is text, as sent.
export interface BillPayment { id: string; amount: number; payment_method: string; status: string; transaction_reference?: string | null; gateway?: string | null; account?: PaymentAccount | null; paid_at: string }
export interface BillLine { id: string; line_no: number; description: string; qty: string; rate: string; discount: string; gst_rate: string; total: string; details?: { service_code?: string } | null }
export interface CreditNote {
  id: string
  credit_note_number: string
  reason: string
  total: string
  refund_amount?: string | null
  refund_method?: string | null
  refunds?: RefundPart[]
  created_at?: string | null
  lines: { invoice_line_id: string; description: string; total: string }[]
}
export interface DiscountLimit { role: string; max_percent: string; max_amount: string }
export interface VisitStatement {
  visit_id: string
  invoices: { id: string; source?: string | null; status: string; receipt_number?: string | null; total: string; paid_amount: string; refunded_amount: string; balance: string; lines: BillLine[] }[]
  subtotal: string
  discount: string
  tax: string
  total: string
  paid_amount: string
  refunded_amount: string
  balance: string
  gst_summary: { gst_rate: string; taxable_value: string; cgst: string; sgst: string; igst: string }[]
}
export interface PaymentInput { payment_method: string; amount?: number; transaction_reference?: string; expected_paid?: number }
export interface ReturnMoneyInput { reason: string; lines?: { invoice_line_id: string; amount: string }[]; refund_method?: string; expected_refunded: string }

export type BillState = 'unpaid' | 'part_paid' | 'paid' | 'to_refund'

/** A row of the billing home (HMS-R009). `no_bill`: a visit of today that nobody has billed yet. Money is text, as sent. */
export interface BillingWorkItem {
  patient_age?: string | null
  patient_gender?: string | null
  id: string
  visit_id: string
  patient_name: string
  uhid: string
  token_no?: number
  doctor_name?: string
  status: string
  source?: string
  total: string
  paid_amount: string
  balance: string
  refund_due?: string
  visit_cancelled?: boolean
  /** HMS-R044: Razorpay refused to return money of this bill. */
  refund_failed?: boolean
  receipt_number?: string
  created_at: string
}

export interface BillingDues { today_total: string; today_count: number; older_total: string; older_count: number }

export type QueueBill = Pick<Invoice, 'visit_id' | 'id' | 'status'> & { total: string; razorpay_order_id?: string | null }

export interface OnlinePaymentToReturn {
  id: string; patient_id: string; patient_name: string; uhid: string | null; doctor_name: string; slot_time: string; paid_at: string
  paid: string; to_return: string; no_show: boolean; reason: string | null; failure: string | null
}

export const billingService = {
  listApprovals: (status = 'PENDING', invoice_id?: string) =>
    apiClient.get<BillingApprovalRequest[]>('/billing/approval-requests', { params: { status, invoice_id } }).then(r => r.data),

  decideApproval: (id: string, approve: boolean, note?: string) =>
    apiClient.post<BillingApprovalRequest>(`/billing/approval-requests/${id}/${approve ? 'approve' : 'reject'}`, { note })
      .then(r => r.data),

  requestDiscount: (invoiceId: string, data: { amount?: number; percent?: number; reason: string }) =>
    apiClient.post<BillingApprovalRequest>(`/billing/${invoiceId}/discount-requests`, data).then(r => r.data),

  createInvoice: (data: InvoiceCreate) =>
    apiClient.post<Invoice>('/billing', data).then(r => r.data),

  worklist: (params: { state: BillState; older?: boolean; q?: string; page: number; page_size: number }) =>
    apiClient.get<BillingWorkItem[]>('/billing/worklist', { params }).then(r => r.data),

  dues: () => apiClient.get<BillingDues>('/billing/dues').then(r => r.data),

  listByVisit: (visitId: string) =>
    apiClient.get<Invoice[]>('/billing', { params: { visit_id: visitId } }).then(r => r.data),

  getByVisit: (visitId: string) =>
    apiClient.get<Invoice>(`/billing/visit/${visitId}`).then(r => r.data),

  /** The bill of every visit in today's queue, in one call. */
  listQueueBills: () =>
    apiClient.get<QueueBill[]>('/billing/queue-bills').then(r => r.data),

  /** The visit's open consolidated bill, or null when it has none yet. */
  getOpenBill: (visitId: string) =>
    apiClient.get<Invoice>(`/billing/visit/${visitId}`)
      .then(r => (r.data.source === 'visit' && !['cancelled', 'refunded'].includes(r.data.status) ? r.data : null))
      .catch(err => { if (err?.response?.status === 404) return null; throw err }),

  /** The whole balance, or `amount` of it. */
  pay: (invoiceId: string, data: PaymentInput) =>
    apiClient.post<Invoice>(`/billing/${invoiceId}/pay`, data).then(r => r.data),

  payments: (invoiceId: string) =>
    apiClient.get<BillPayment[]>(`/billing/${invoiceId}/payments`).then(r => r.data),

  lines: (invoiceId: string) =>
    apiClient.get<BillLine[]>(`/billing/${invoiceId}/lines`).then(r => r.data),

  creditNotes: (invoiceId: string) =>
    apiClient.get<CreditNote[]>(`/billing/${invoiceId}/credit-notes`).then(r => r.data),

  /** Gives money back with a credit note: the lines given, or everything that was paid. */
  returnMoney: (invoiceId: string, data: ReturnMoneyInput) =>
    apiClient.post<CreditNote>(`/billing/${invoiceId}/credit-notes`, data).then(r => r.data),

  /** True when the bill is cancelled, false when a hospital admin still has to approve it. */
  cancel: (invoiceId: string, reason: string) =>
    apiClient.post(`/billing/${invoiceId}/cancel`, { reason }).then(r => r.status !== 202),

  statement: (visitId: string) =>
    apiClient.get<VisitStatement>(`/billing/visit/${visitId}/statement`).then(r => r.data),

  discountLimits: () =>
    apiClient.get<DiscountLimit[]>('/billing/discount-limits').then(r => r.data),

  setDiscountLimit: (role: string, data: { max_percent: string; max_amount: string }) =>
    apiClient.put<DiscountLimit>(`/billing/discount-limits/${role}`, data).then(r => r.data),

  getReceipt: (invoiceId: string) =>
    apiClient.get<Invoice>(`/billing/${invoiceId}/receipt`).then(r => r.data),

  syncPayment: (invoiceId: string) =>
    apiClient.post<Invoice>(`/billing/${invoiceId}/sync-payment`).then(r => r.data),

  /** Sends the bill to the payment screen; a bill without an online order gets one (HMS-R044). */
  resendPos: (invoiceId: string) =>
    apiClient.post<Invoice>(`/billing/${invoiceId}/resend-pos`).then(r => r.data),

  retryRefund: (refundId: string) =>
    apiClient.post<RefundPart>(`/billing/refunds/${refundId}/retry`).then(r => r.data),

  refundReturnedByHand: (refundId: string, note: string) =>
    apiClient.post<RefundPart>(`/billing/refunds/${refundId}/returned-by-hand`, { note }).then(r => r.data),

  /** HMS-R047: paid while booking, and on no bill. */
  onlinePaymentsToReturn: () => apiClient.get<OnlinePaymentToReturn[]>('/billing/online-payments').then(r => r.data),
  returnOnlinePayment: (id: string) => apiClient.post<void>(`/billing/online-payments/${id}/return`).then(() => undefined),
  onlinePaymentReturnedByHand: (id: string, note: string) =>
    apiClient.post<void>(`/billing/online-payments/${id}/returned-by-hand`, { note }).then(() => undefined),

  admitPatient: (invoiceId: string) =>
    apiClient.post<Invoice>(`/billing/${invoiceId}/admit-patient`).then(r => r.data),

  publicConfig: () =>
    apiClient.get<{ razorpay_key_id: string }>('/billing/public-config').then(r => r.data),
}

export const doctorService = {
  list: (params?: { include_inactive?: boolean; department_id?: string }) =>
    apiClient.get<Doctor[]>('/doctors', { params }).then(r => r.data),

  get: (id: string) =>
    apiClient.get<Doctor>(`/doctors/${id}`).then(r => r.data),

  create: (data: {
    user_id: string
    full_name: string
    specialization: string
    department_id?: string
    consultation_fee?: number
    qualification?: string
    experience_years?: number
    registration_number?: string   // A-46
    registration_council?: string
  }) => apiClient.post<Doctor>('/doctors', data).then(r => r.data),

  /** Creates login account (role=doctor) + doctor profile in one step. */
  onboard: (data: {
    email: string
    phone: string
    username?: string
    full_name: string
    specialization: string
    department_id?: string
    consultation_fee?: number
    qualification?: string
    experience_years?: number
    registration_number?: string   // A-46
    registration_council?: string
    send_via?: string
    schedule_later?: boolean
    schedules?: Array<{
      doctor_id?: string
      department_id?: string
      weekday: number
      start_time: string
      end_time: string
      slot_duration_minutes: number
      capacity: number
      effective_from?: string | null
      effective_to?: string | null
      room?: string | null
      appointment_type?: string
      is_active?: boolean
      notes?: string | null
    }>
  }) => apiClient.post<Doctor & { temp_password: string; delivery_status: DeliveryStatus }>('/doctors/onboard', data).then(r => r.data),

  update: (id: string, data: Partial<{
    full_name: string
    specialization: string
    department_id: string | null
    consultation_fee: number
    qualification: string
    experience_years: number
    registration_number: string | null   // A-46; '' or null clears
    registration_council: string | null
    is_active: boolean
    free_follow_up_days: number
    free_follow_up_visits: number
  }>) => apiClient.patch<Doctor>(`/doctors/${id}`, data).then(r => r.data),

  resetPassword: (doctorId: string, reason: string, sendVia: 'sms' | 'whatsapp' | 'none') =>
    apiClient.post<{
      message: string
      doctor_id: string
      user_id: string
      username: string
      phone: string | null
      temporary_password: string
      must_change_password: boolean
      delivery_status: DeliveryStatus
    }>(`/doctors/${doctorId}/reset-password`, { reason, send_via: sendVia }).then(r => r.data),
}

export const userService = {
  /** List non-doctor staff users, optionally filtered by role. */
  list: (params?: { role?: string; include_inactive?: boolean }) =>
    apiClient.get<import('@/types/common').StaffUser[]>('/users', { params }).then(r => r.data),

  create: (data: {
    email?: string
    phone: string
    username?: string
    full_name: string
    role: string
    extra_roles?: string[]
    gender: string
    send_via: string
  }) => apiClient.post<import('@/types/common').StaffUser & { temp_password: string; delivery_status: DeliveryStatus }>('/users', data).then(r => r.data),

  update: (id: string, data: { full_name?: string; is_active?: boolean; extra_roles?: string[] }) =>
    apiClient.patch<import('@/types/common').StaffUser>(`/users/${id}`, data).then(r => r.data),

  /** The new password comes back once, for the admin to hand over when the message was not sent (HMS-R023). */
  resetPassword: (id: string, send_via: SendVia) =>
    apiClient.post<{ phone: string | null; username: string; temporary_password: string; delivery_status: DeliveryStatus }>(
      `/users/${id}/reset-password`, { send_via }).then(r => r.data),
}

export const departmentService = {
  list: (include_inactive = false) =>
    apiClient.get<Department[]>('/departments', { params: { include_inactive } }).then(r => r.data),

  get: (id: string) =>
    apiClient.get<Department>(`/departments/${id}`).then(r => r.data),

  create: (data: { name: string; description?: string }) =>
    apiClient.post<Department>('/departments', data).then(r => r.data),

  update: (id: string, data: Partial<{ name: string; description: string; is_active: boolean; payment_rule: PaymentRule }>) =>
    apiClient.patch<Department>(`/departments/${id}`, data).then(r => r.data),
}

export const appointmentService = {
  list: (params?: {
    date?: string
    doctor_id?: string
    patient_id?: string
    status?: string
  }) => apiClient.get<Appointment[]>('/appointments', { params }).then(r => r.data),

  get: (id: string) =>
    apiClient.get<Appointment>(`/appointments/${id}`).then(r => r.data),

  book: (data: {
    patient_id: string
    doctor_id: string
    slot_time: string
    type?: 'walkin' | 'phone' | 'online'
    notes?: string
  }) => apiClient.post<Appointment>('/appointments', data).then(r => r.data),

  slots: (doctor_id: string, date: string) =>
    apiClient.get<AppointmentSlot[]>('/appointments/slots', { params: { doctor_id, date } }).then(r => r.data),

  reschedule: (id: string, slot_time: string, notes?: string) =>
    apiClient.patch<Appointment>(`/appointments/${id}/reschedule`, { slot_time, notes }).then(r => r.data),

  cancel: (id: string) =>
    apiClient.patch<Appointment>(`/appointments/${id}/cancel`, {}).then(r => r.data),

  noShow: (id: string) =>
    apiClient.post<Appointment>(`/appointments/${id}/no-show`, {}).then(r => r.data),

  revertNoShow: (id: string, reason: string) =>
    apiClient.post<Appointment>(`/appointments/${id}/revert-no-show`, { reason }).then(r => r.data),

  checkin: (id: string, waive_fee = false) =>
    apiClient.post<CheckInResult>(`/appointments/${id}/checkin`, { waive_fee }).then(r => r.data),
}
