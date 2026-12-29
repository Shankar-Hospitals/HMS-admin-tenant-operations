/**
 * HMS-R031: the one place that reads a visit's status. The server sends the names below. A visit saved before those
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

const SHOWN: Record<VisitStatus, { label: string; badge: string }> = {
  REGISTERED: { label: 'Registered', badge: 'bg-gray-100 text-gray-600' },
  WAITING_FOR_NURSE: { label: 'Waiting for nurse', badge: 'bg-gray-100 text-gray-600' },
  IN_PRE_VITAL: { label: 'With nurse', badge: 'bg-gray-100 text-gray-600' },
  WAITING_FOR_DOCTOR: { label: 'Waiting for doctor', badge: 'bg-blue-100 text-blue-700' },
  IN_CONSULTATION: { label: 'With doctor', badge: 'bg-blue-100 text-blue-700' },
  CONSULTATION_COMPLETED: { label: 'Completed', badge: 'bg-green-100 text-green-700' },
  CLOSED: { label: 'Completed', badge: 'bg-green-100 text-green-700' },
  CANCELLED: { label: 'Cancelled', badge: 'bg-red-100 text-red-700' },
}

function current(status: string): VisitStatus | undefined {
  const name = status.trim().toUpperCase()
  return name in SHOWN ? name as VisitStatus : OLD_NAMES[name]
}

export function visitStatus(status: string): { label: string; badge: string } {
  const known = current(status)
  return known ? SHOWN[known] : { label: status, badge: 'bg-gray-100 text-gray-600' }
}

/** The patient was seen: the consultation is finished. */
export function wasSeen(status: string): boolean {
  const known = current(status)
  return known === 'CONSULTATION_COMPLETED' || known === 'CLOSED'
}

/** Neither finished nor cancelled. */
export function isOpenVisit(status: string): boolean {
  return !wasSeen(status) && current(status) !== 'CANCELLED'
}
