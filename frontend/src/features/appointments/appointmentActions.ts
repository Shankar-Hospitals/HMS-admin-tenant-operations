import type { Appointment } from '@/types/common'

/** A-10a: which appointment actions the list offers. The backend enforces the same rules. */
export function canMarkNoShow(appt: Pick<Appointment, 'status' | 'slot_time'>, now: Date = new Date()): boolean {
  return (appt.status === 'scheduled' || appt.status === 'confirmed') && new Date(appt.slot_time) <= now
}

const sameLocalDay = (a: Date, b: Date) =>
  a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()

/** Undo a wrong no-show: hospital admins only, on the slot's own day. */
export function canUndoNoShow(appt: Pick<Appointment, 'status' | 'slot_time'>, isAdmin: boolean,
                              now: Date = new Date()): boolean {
  return appt.status === 'no_show' && isAdmin && sameLocalDay(new Date(appt.slot_time), now)
}
