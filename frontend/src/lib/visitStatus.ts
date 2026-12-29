/**
 * HMS-R031: the one place that reads a visit's status (its words are in statuses.ts). The server sends the names below. A visit saved before those
 * names existed can still carry an old one (closed, dispatched_lab, ...), which means the same as on the server
 * (VisitStatus.normalize).
 */
export type VisitStatus =
  | 'REGISTERED' | 'WAITING_FOR_NURSE' | 'IN_PRE_VITAL' | 'WAITING_FOR_DOCTOR'
  | 'IN_CONSULTATION' | 'CONSULTATION_COMPLETED' | 'CLOSED' | 'CANCELLED'

const OLD_NAMES: Record<string, VisitStatus> = {
  VITALS_RECORDED: 'WAITING_FOR_DOCTOR', VITALS_DONE: 'WAITING_FOR_DOCTOR',
  PRESCRIPTION_DONE: 'CONSULTATION_COMPLETED', PRE_BILLING: 'CONSULTATION_COMPLETED', BILLING_PENDING: 'CONSULTATION_COMPLETED',
  DISPATCHED_PHARMACY: 'CONSULTATION_COMPLETED', DISPATCHED_LAB: 'CONSULTATION_COMPLETED', DISPATCHED_BOTH: 'CONSULTATION_COMPLETED',
}

const NAMES = ['REGISTERED', 'WAITING_FOR_NURSE', 'IN_PRE_VITAL', 'WAITING_FOR_DOCTOR', 'IN_CONSULTATION', 'CONSULTATION_COMPLETED', 'CLOSED', 'CANCELLED']

function current(status: string): VisitStatus | undefined {
  const name = status.trim().toUpperCase()
  return NAMES.includes(name) ? name as VisitStatus : OLD_NAMES[name]
}

/** The current name of an old one, for <StatusBadge kind="visit">. */
export const visitStatus = (status: string): string => current(status) ?? status

/** The patient was seen: the consultation is finished. */
export function wasSeen(status: string): boolean {
  const known = current(status)
  return known === 'CONSULTATION_COMPLETED' || known === 'CLOSED'
}

/** Neither finished nor cancelled. */
export function isOpenVisit(status: string): boolean {
  return !wasSeen(status) && current(status) !== 'CANCELLED'
}
