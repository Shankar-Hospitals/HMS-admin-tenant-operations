/** HMS-R047: one appointment as the patient sees it, with what they may still do: move it or cancel it. */
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { serverMessage } from '@/lib/serverMessage'
import type { BookingApi, BookingInfo, MyAppointment } from '@/services/bookingService'
import { CallHospital, Problem } from './BookingShell'
import { CARD, QUIET, rupees } from './look'
import TimePicker from './TimePicker'
import { dayIn, timeIn } from './when'

const WORDS: Record<string, string> = {
  held: 'Kept for you, not booked yet', scheduled: 'Booked', confirmed: 'Booked', checked_in: 'You have arrived',
  completed: 'Done', cancelled: 'Cancelled', no_show: 'Missed',
}

export default function AppointmentCard({ api, info, appointment: a, move, cancel, onChanged }: {
  api: BookingApi; info: BookingInfo; appointment: MyAppointment
  move: (slot: string) => Promise<MyAppointment>; cancel: () => Promise<MyAppointment>; onChanged: (next: MyAppointment) => void
}) {
  const [moving, setMoving] = useState(false)
  const [asking, setAsking] = useState(false)
  const moved = useMutation({ mutationFn: move, onSuccess: next => { setMoving(false); onChanged(next) } })
  const cancelled = useMutation({ mutationFn: cancel, onSuccess: next => { setAsking(false); onChanged(next) } })
  const open = a.status === 'scheduled' || a.status === 'confirmed'
  const when = `${dayIn(info.timezone, a.slot_time)}, ${timeIn(info.timezone, a.slot_time)}`
  return (
    <article aria-label={`${a.doctor_name}, ${when}`} className={CARD}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-semibold text-gray-900">{when}</p>
          <p className="text-sm text-gray-700">{a.doctor_name}{a.department_name && `, ${a.department_name}`}</p>
          <p className="text-sm text-gray-700">For {a.patient_first_name}{a.place && `, at ${a.place}`}</p>
        </div>
        <span className="rounded-full bg-gray-100 px-2.5 py-1 text-xs font-medium text-gray-700">{WORDS[a.status] ?? a.status}</span>
      </div>
      {open && a.expected_time && <p className="text-sm text-amber-900">The doctor is running late. Expected at {timeIn(info.timezone, a.expected_time)}.</p>}
      {a.paid_online && (
        <p className="text-sm text-gray-700">{rupees(a.paid_online)} paid online.{a.to_return && (a.returned ? ` ${rupees(a.to_return)} was returned to you; your bank may need some days to show it.` : ` ${rupees(a.to_return)} will be returned to you.`)}</p>
      )}
      {a.doctor_unavailable && <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">The doctor is not available at this time. Please choose another time, or cancel.</p>}
      {moved.isSuccess && !moving && <p role="status" className="text-sm text-green-700">Moved. This is your new time.</p>}
      {a.can_change ? (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={QUIET} aria-expanded={moving} onClick={() => { moved.reset(); setMoving(m => !m) }}>{moving ? 'Keep this time' : 'Choose another time'}</button>
          <button type="button" className={QUIET} onClick={() => setAsking(true)}>Cancel appointment</button>
        </div>
      ) : open && <p className="text-sm text-gray-700">This can no longer be changed here. <CallHospital info={info} /></p>}
      {moved.isError && <Problem>{serverMessage(moved.error, 'The appointment was not moved.')}</Problem>}
      {moving && a.can_change && <TimePicker api={api} info={info} doctorId={a.doctor_id} disabled={moved.isPending} onPick={slot => moved.mutate(slot)} />}
      {asking && (
        <ConfirmDialog danger title="Cancel this appointment?" confirmLabel="Cancel appointment" cancelLabel="Keep it" pending={cancelled.isPending}
          error={cancelled.isError ? serverMessage(cancelled.error, 'The appointment was not cancelled.') : undefined}
          onConfirm={() => cancelled.mutate()} onClose={() => setAsking(false)}>{a.doctor_name}, {when}{a.paid_online && `. The ${rupees(a.paid_online)} you paid will be returned.`}</ConfirmDialog>
      )}
    </article>
  )
}
