import type { VisitStatus } from '@/lib/visitStatus'

export type { VisitStatus }

// Auth
export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
}

// Pagination
export interface PaginatedResponse<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

// Common
export type UUID = string

export type Gender = 'male' | 'female' | 'other'

export type QueueType = 'registration' | 'vitals' | 'consultation' | 'pharmacy' | 'billing'

export type QueuePriority = 'emergency' | 'urgent' | 'pregnant' | 'disabled' | 'senior_citizen' | 'normal'

export type QueueStatus = 'waiting' | 'called' | 'in_progress' | 'completed' | 'skipped' | 'checked_in' | 'cancelled'

export type AppointmentStatus =
  | 'scheduled'
  | 'confirmed'
  | 'checked_in'
  | 'completed'
  | 'cancelled'
  | 'no_show'

export type InvoiceStatus = 'draft' | 'pending' | 'partially_paid' | 'paid' | 'cancelled' | 'refunded'

export type PaymentMethod = 'cash' | 'upi' | 'card' | 'insurance' | 'razorpay' | 'follow_up'

// Entities
export interface Patient {
  id: UUID
  uhid: string
  first_name: string
  last_name: string
  dob?: string
  dob_estimated?: boolean   // HMS-R036: worked out from the age given at the desk
  age?: number
  gender: Gender
  phone: string
  email?: string
  address?: string
  blood_group?: string
  insurance_provider?: string
  insurance_id?: string
  /** A-21: Aadhaar is never returned in full; only the last four digits. */
  aadhaar_last4?: string | null
  aadhaar_masked?: string | null
  legacy_uhid?: string | null
  emergency_contact_name?: string
  emergency_contact_phone?: string
  emergency_contact_relation?: string
  preferred_language?: string | null   // A-51: e.g. "kn"; null = English
  is_active: boolean
}

export interface Doctor {
  id: UUID
  user_id: UUID
  username?: string
  phone?: string
  full_name: string
  specialization: string
  department_id?: UUID
  department_name?: string
  consultation_fee: number
  qualification?: string
  experience_years?: number
  registration_number?: string | null   // A-46
  registration_council?: string | null
  is_active: boolean
  free_follow_up_days?: number   // A-17
  free_follow_up_visits?: number
}

export interface StaffUser {
  id: UUID
  full_name: string
  email: string
  username: string
  phone?: string
  role: string
  extra_roles?: string[]
  is_active: boolean
  tenant_name: string
}

export interface Department {
  id: UUID
  name: string
  description?: string
  is_active: boolean
  /** HMS-R043: must the bill be paid before the doctor calls the patient in? */
  payment_rule?: PaymentRule
}
export type PaymentRule = 'off' | 'warn' | 'block'

/** A-49: an advisory abnormal-vitals flag computed by the server from the hospital's ranges. */
export interface VitalFlag {
  field: string
  label: string
  value: number
  unit: string
  direction: 'low' | 'high'
  limit: number
  text: string
}

export interface QueueToken {
  // HMS-R034: who the patient is (lib/patientLabel)
  uhid?: string | null
  patient_age?: string | null
  patient_gender?: string | null
  id: UUID
  patient_id: UUID
  appointment_id?: UUID
  department_id?: UUID
  doctor_id?: UUID
  visit_id?: UUID
  token_no: number
  queue_type: QueueType
  priority: QueuePriority
  priority_reason?: string
  priority_assigned_by?: UUID
  priority_assigned_at?: string
  status: QueueStatus
  notes?: string
  issued_at: string
  called_at?: string
  completed_at?: string
  cancelled_at?: string
  patient?: Patient
  patient_name?: string
  patient_phone?: string
  department_name?: string
  doctor_name?: string
  vital_flags?: VitalFlag[]
}

export interface QueueStageSummary {
  waiting_count: number
  breached_count: number
  longest_wait_seconds?: number
  sla_threshold_seconds: number
}

export interface QueueSummary {
  as_of: string
  waiting_for_nurse: QueueStageSummary
  waiting_for_doctor: QueueStageSummary
}

/** A-61: the patient is away for a test mid-consultation. */
export interface VisitTestWait {
  sent_at: string
  note?: string | null
  tests: { name: string; done: boolean }[]
  back: boolean   // every test ordered in HMS is finished
  back_at?: string | null
}

/** HMS-R045: why a patient went to the doctor without vitals. */
export const SKIP_REASONS = { URGENT: 'Care cannot wait', REFUSED: 'Patient refused', NOT_NEEDED: 'Not needed for this visit', OTHER: 'Other reason' } as const
export type SkipReason = keyof typeof SKIP_REASONS

export interface Visit {
  // HMS-R034: who the patient is (lib/patientLabel)
  uhid?: string | null
  patient_age?: string | null
  patient_gender?: string | null
  id: UUID
  patient_id: UUID
  doctor_id: UUID
  appointment_id?: UUID
  department_id?: UUID
  status: VisitStatus
  created_at: string
  closed_at?: string
  consultation_started_at?: string | null   // when the doctor called the patient in
  patient?: Patient
  doctor?: Doctor
  patient_name?: string
  doctor_name?: string
  department_name?: string
  doctor_consultation_fee?: number
  priority?: QueuePriority
  token_no?: number
  has_lab_order?: boolean
  vital_flags?: VitalFlag[]
  test_wait?: VisitTestWait | null
  /** HMS-R043: the bill is not paid; with `block` the patient cannot be called in. */
  payment_notice?: 'warn' | 'block' | null
  /** HMS-R045: sent to the doctor without vitals; they may have been taken afterwards. */
  vitals_skip?: { at: string; by_name?: string | null; reason: SkipReason; note?: string | null; taken_later: boolean } | null
}

export interface Vitals {
  id: UUID
  visit_id: UUID
  bp_systolic?: number
  bp_diastolic?: number
  temperature?: number
  weight?: number
  height?: number
  bmi?: number
  spo2?: number
  pulse?: number
  respiratory_rate?: number
  pain_score?: number
  blood_glucose?: number
  chief_complaint?: string
  allergies?: string
  known_no_allergies?: boolean
  general_condition?: string
  level_of_consciousness?: string
  nurse_notes?: string
  not_taken?: Record<string, string> | null   // HMS-R037: why a measurement is missing
  status?: 'draft' | 'completed'
  recorded_at: string
  flags?: VitalFlag[]
}

export interface MedicineItem {
  name: string
  medicine_master_id?: string
  medicine_product_id?: string
  is_free_text?: boolean
  free_text_reason?: string
  generic_name_snapshot?: string
  brand_name_snapshot?: string
  strength_snapshot?: string
  dosage_form_snapshot?: string
  route_snapshot?: string
  strength?: string
  dosage_form?: string
  dose: string
  frequency: string
  duration: string
  route: string
  timing_relative_to_food?: string
  quantity?: string
  quantity_override_reason?: string
  instructions?: string
}

export interface Consultation {
  id: UUID
  visit_id: UUID
  status?: 'draft' | 'in_progress' | 'completed' | 'amended'
  chief_complaint?: string
  history?: string
  examination?: string
  diagnosis_icd10?: { code: string; description: string; master_id?: string; free_text?: boolean }[]
  provisional_diagnosis_icd10?: { code: string; description: string; master_id?: string; free_text?: boolean }[]
  advice?: string
  notes?: string
  follow_up_date?: string
  completed_at?: string
  amended_at?: string
  created_at: string
}

export interface Prescription {
  id: UUID
  visit_id: UUID
  medicines: MedicineItem[]
  items?: Array<MedicineItem & { id: UUID }>
  lab_tests?: { test_name: string; notes?: string }[]
  instructions?: string
  diagnosis?: string
  notes?: string
  created_at: string
}

export interface InvoiceLineItem {
  description: string
  amount: number
  source?: string
  /** HMS-R043: from the price list. */
  service_code?: string
  hsn_sac?: string | null
  qty?: number
  rate?: number
  discount?: number
  taxable_value?: number
  gst_rate?: number
  cgst?: number
  sgst?: number
  igst?: number
  total?: number
}

export interface PatientHistoryLabOrder {
  id?: UUID
  tests?: { test: string; notes?: string }[]
  status: string
  result?: {
    results?: Record<string, string>
    reported_at: string
    report_url?: string
    corrected_at?: string | null
  }
}

export interface PatientHistoryItem {
  visit_id: UUID
  visit_date: string
  status: string
  doctor_name?: string
  department_name?: string
  consultation?: {
    chief_complaint?: string
    examination?: string
    diagnosis_icd10?: { code: string; description: string }[]
    notes?: string
    follow_up_date?: string
  }
  medicines?: MedicineItem[]
  prescription_instructions?: string
  lab_orders: PatientHistoryLabOrder[]
}

export interface Invoice {
  id: UUID
  visit_id: UUID
  uhid?: string
  line_items: InvoiceLineItem[]
  subtotal: number
  discount: number
  tax: number
  total: number
  paid_amount: number
  balance: number
  payment_method?: PaymentMethod
  status: InvoiceStatus
  source?: string
  paid_at?: string
  razorpay_order_id?: string
  razorpay_payment_id?: string
  receipt_number?: string
  /** Text, as sent. */
  refunded_amount?: string
  /** HMS-R042: overpaid after a move to a cheaper doctor. */
  refund_due?: string
  /** HMS-R044: when charges are added, the bill that got the lab tests, if it is another one. */
  lab_bill_id?: string | null
  cancel_reason?: string | null
}

export interface Appointment {
  // HMS-R034: who the patient is (lib/patientLabel)
  uhid?: string | null
  patient_age?: string | null
  patient_gender?: string | null
  id: UUID
  patient_id: UUID
  doctor_id: UUID
  slot_time: string
  status: AppointmentStatus
  type: 'walkin' | 'phone' | 'online'
  notes?: string
  booked_by_user_id?: UUID
  created_at: string
  patient_name?: string
  patient_uhid?: string
  doctor_name?: string
  paid_online?: string | null      // HMS-R047: goes on the bill at check-in
}

export interface NurseDepartment {
  id: UUID
  user_id: UUID
  department_id: UUID
  assigned_at: string
  assigned_by: UUID
  nurse_name?: string
  department_name?: string
}

export interface LabOrder {
  // HMS-R034: who the patient is (lib/patientLabel)
  uhid?: string | null
  patient_age?: string | null
  patient_gender?: string | null
  id: UUID
  visit_id: UUID
  tests: {
    test?: string
    test_id?: string
    test_code?: string
    test_name?: string
    category?: string
    sample_type?: string
    unit?: string
    reference_range?: string
    price?: number
    notes?: string
  }[]
  status: 'ordered' | 'sample_pending' | 'sample_collected' | 'processing' | 'result_ready' | 'verified' | 'completed' | 'rejected' | 'cancelled'
  ordered_at: string
  patient_name?: string
  doctor_name?: string
  result?: LabResult
  critical_alert?: {
    created_at: string
    informed_name?: string | null
    informed_at?: string | null
    acknowledged_by_name?: string | null
    acknowledged_at?: string | null
    acknowledgement_note?: string | null
  } | null
  /** HMS-R018: first to last. */
  samples?: LabSample[]
  /** HMS-R050: verified corrections and the waiting one (no verified_at), first to last. */
  corrections?: { id: UUID; results: Record<string, string>; notes?: string | null; reason: string; entered_at: string; verified_at?: string | null }[]
  /** HMS-R070: waiting means the lab may not start yet; null, not billed. */
  payment?: 'waiting' | 'billed' | 'paid' | null
  /** HMS-R018: null while the patient has not been sent to the lab yet. */
  patient_arrival?: { status: string; presented_at?: string | null } | null
}

export interface LabSample {
  id: UUID
  label: string
  attempt: number
  replaces_sample_id?: UUID | null
  collected_at?: string | null
  rejected_at?: string | null
  rejection_reason?: string | null
}

/** HMS-R017 */
export interface LabResultFlag {
  level: 'critical' | 'abnormal' | 'unchecked'
  direction: 'low' | 'high' | null
  limit: number | null
  source: 'limits' | 'range' | 'staff'
}

export interface CriticalValue {
  key: string
  test_name: string
  value?: string | number | null
  unit?: string | null
  direction: 'low' | 'high' | null
  limit: number | null
}

/** A result below `low` or above `high` is critical for this sex and age (years, `age_to` not included). */
export interface LabCriticalLimit {
  sex: 'male' | 'female' | null
  age_from: number | null
  age_to: number | null
  low: number | null
  high: number | null
}

export interface LabResult {
  id: UUID
  lab_order_id: UUID
  results: Record<string, string>
  notes?: string
  critical_flags?: Record<string, boolean>
  flags?: Record<string, LabResultFlag> | null
  report_url?: string
  reported_by_user_id?: UUID
  reported_at: string
  verified_by_user_id?: UUID
  verified_at?: string
  revision?: number
  corrected_at?: string | null
}

export interface PharmacyQueueItem {
  // HMS-R034: who the patient is (lib/patientLabel)
  uhid?: string | null
  patient_age?: string | null
  patient_gender?: string | null
  id: UUID
  prescription_id: UUID
  patient_id?: UUID
  visit_id?: UUID
  status: 'pending' | 'called' | 'dispensing' | 'dispensed' | 'partially_dispensed' | 'out_of_stock' | 'cancelled'
  notes?: string
  updated_at: string
  patient_name?: string
  /** The prescription's stored medicine list: the drug is under `medicine`; older entries use `name`. */
  medicines?: { medicine?: string; name?: string; dose: string; frequency: string; duration: string; route: string }[]
  dispense_id?: UUID
  /** When stock held for this order goes back on the shelf. */
  hold_expires_at?: string | null
}

export interface ClinicalAlert {
  id: UUID
  patient_id: UUID
  alert_type: 'allergy' | 'clinical' | string
  severity: 'critical' | 'high' | 'medium' | 'low' | string
  description: string
  is_active: boolean
  created_at: string
  resolved_at?: string
}

export interface AppointmentSlot {
  slot_time: string
  is_available: boolean
}

export interface CheckInResult {
  appointment_id: UUID
  visit_id: UUID
  token_id: UUID
  token_no: number
  queue_type: string
  needs_payment: boolean
  invoice_id?: UUID
}
