/** Router state that opens the token or the booking form with a patient and doctor filled in. */
export interface NewVisit {
  patient_id: string
  doctor_id: string
  department_id: string
  priority: string
  reason: string
}
export type NewVisitState = { newVisit?: NewVisit }

/** May be seen before paying. */
export const isUrgentPriority = (priority?: string) => priority === 'emergency' || priority === 'urgent'
