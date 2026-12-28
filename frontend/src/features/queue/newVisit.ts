/** Router state that opens the token or the booking form with a patient and doctor filled in. */
export interface NewVisit {
  patient_id: string
  doctor_id: string
  department_id: string
  priority: string
  reason: string
}
export type NewVisitState = { newVisit?: NewVisit }

/** Seen before everyone else in the nurse's and doctor's lists. */
export const isUrgentPriority = (priority?: string) => priority === 'emergency' || priority === 'urgent'
const RANK: Record<string, number> = { emergency: 0, urgent: 1 }
export const urgentRank = (priority?: string) => RANK[priority ?? ''] ?? 2
