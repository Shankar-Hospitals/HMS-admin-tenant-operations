/**
 * A-58: messages between the doctor's HMS tab and the patient window on the consulting room's second display.
 * Both windows run in the same browser, so nothing here goes through the server.
 */
export const PATIENT_SCREEN_PATH = '/patient-screen'
export const PATIENT_SCREEN_CHANNEL = 'hms-patient-screen'

export interface PatientMedicineView {
  medicine: string
  strength?: string | null
  dose?: string | null
  frequency?: string | null
  timing?: string | null
  route?: string | null
  duration?: string | null
  instructions?: string | null
  translation?: Partial<Record<'medicine' | 'frequency' | 'timing' | 'route' | 'duration', string | null>> | null
}

export interface PatientPrescriptionView {
  visit_id: string
  patient_name: string
  doctor_name?: string | null
  medicines: PatientMedicineView[]
  lab_tests: { test_name: string; notes?: string | null }[]
  instructions?: string | null
  language?: string | null
}

/** The patient the doctor called in; the window shows the name, the time and a running timer. */
export interface PatientInRoom { visit_id: string; name: string; entered_at: string }

/** A-59: an approved picture on the patient window; ``image`` is a data URL. */
export interface ShownPicture { title: string; credit?: string | null; image: string }
/** Points as fractions of the picture's width and height. */
export type Stroke = [number, number][]

export interface ScreenBranding { hospitalName: string | null; logoUrl: string | null }

export type ScreenMessage =
  // doctor → patient window
  | { type: 'ping' }                                                         // are you open?
  | { type: 'branding'; branding: ScreenBranding }
  | { type: 'prescription'; prescription: PatientPrescriptionView | null }   // null = none
  | { type: 'picture'; picture: ShownPicture | null; strokes: Stroke[] }     // replaces the prescription, and back
  | { type: 'strokes'; strokes: Stroke[] }                                   // the doctor's drawing on the picture
  | { type: 'patient'; patient: PatientInRoom | null }                       // null = only the hospital logo
  // patient window → doctor
  | { type: 'ready'; showing: string | null; patient: PatientInRoom | null } // what is on screen
  | { type: 'closed' }
