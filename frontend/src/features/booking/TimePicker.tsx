/** HMS-R047: the free times of one doctor, a week at a time. */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { BookingApi, BookingInfo } from '@/services/bookingService'
import { Problem } from './BookingShell'
import { QUIET } from './look'
import { addDays, dayName, timeIn } from './when'

export default function TimePicker({ api, info, doctorId, onPick, disabled = false }: {
  api: BookingApi; info: BookingInfo; doctorId: string; onPick: (slot: string) => void; disabled?: boolean
}) {
  const [from, setFrom] = useState(info.today)
  const { data, isError, error, refetch } = useQuery({ queryKey: ['booking-slots', doctorId, from], queryFn: () => api.slots(doctorId, from), staleTime: 15_000 })
  const last = addDays(info.today, info.days_ahead)
  const days = (data ?? []).filter(d => d.slots.length > 0)
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <button type="button" className={QUIET} disabled={from <= info.today} onClick={() => setFrom(addDays(from, -7))}>Earlier</button>
        <p aria-live="polite" className="text-center text-sm text-gray-700">{dayName(from)} to {dayName(addDays(from, 6) > last ? last : addDays(from, 6))}</p>
        <button type="button" className={QUIET} disabled={addDays(from, 7) > last} onClick={() => setFrom(addDays(from, 7))}>Later</button>
      </div>
      {isError ? ((error as { response?: { status?: number } }).response?.status === 404
        ? <Problem>This doctor cannot be booked online. Please call the hospital.</Problem>
        : <Problem>The times could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void refetch() }}>Try again</button></Problem>)
        : !data ? <p role="status" className="text-sm text-gray-600">Loading the free times…</p>
          : days.length === 0 ? <p className="text-sm text-gray-700">No free time in these days.</p>
            : days.map(d => (
              <section key={d.day} aria-label={dayName(d.day)}>
                <h3 className="mb-1.5 text-sm font-medium text-gray-900">{dayName(d.day)}</h3>
                <div className="flex flex-wrap gap-2">
                  {d.slots.map(slot => (
                    <button key={slot} type="button" disabled={disabled} onClick={() => onPick(slot)}
                      className="min-w-[5.5rem] rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-gray-800 hover:border-primary hover:text-primary disabled:opacity-50">
                      {timeIn(info.timezone, slot)}
                    </button>
                  ))}
                </div>
              </section>
            ))}
    </div>
  )
}
