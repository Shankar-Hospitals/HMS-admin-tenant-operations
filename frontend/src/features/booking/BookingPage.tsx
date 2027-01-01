/**
 * HMS-R047 (A-25): the page the hospital's website links to. A patient chooses a doctor and a time, signs in with a code
 * sent to the phone, says who it is for, and confirms while the time is kept for them.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import PageHeader from '@/components/shared/PageHeader'
import { serverMessage } from '@/lib/serverMessage'
import type { BookingApi, BookingDoctor, BookingInfo, BookingPatient, MyAppointment } from '@/services/bookingService'
import AppointmentCard from './AppointmentCard'
import BookingShell, { CallHospital, Problem } from './BookingShell'
import { BUTTON, CARD, FIELD, QUIET, rupees } from './look'
import { usePayment } from './usePayment'
import ChoosePatient from './ChoosePatient'
import SignIn from './SignIn'
import TimePicker from './TimePicker'
import { dayIn, timeIn } from './when'

interface Props { api: BookingApi; info: BookingInfo; signedIn: boolean; onSignedIn: () => void }

const WHERE = { off: ', paid at the hospital', optional: ', paid now or at the hospital', required: ', paid while booking' }
const fee = (info: BookingInfo, d: BookingDoctor) => Number(d.consultation_fee) > 0 ? `Consultation ${rupees(d.consultation_fee)}${WHERE[info.pay_online]}` : ''

function DoctorList({ api, info, onPick }: { api: BookingApi; info: BookingInfo; onPick: (doctor: BookingDoctor) => void }) {
  const { data, isError, refetch } = useQuery({ queryKey: ['booking-doctors'], queryFn: api.doctors })
  const [department, setDepartment] = useState('')
  if (isError) return <Problem>The doctors could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void refetch() }}>Try again</button></Problem>
  if (!data) return <p role="status" className="text-sm text-gray-600">Loading the doctors…</p>
  const departments = [...new Map(data.filter(d => d.department_id).map(d => [d.department_id!, d.department_name ?? ''])).entries()]
  const shown = data.filter(d => !department || d.department_id === department)
  return (
    <section aria-label="Choose a doctor" className="space-y-3">
      {departments.length > 1 && (
        <select aria-label="Department" value={department} onChange={e => setDepartment(e.target.value)} className={FIELD}>
          <option value="">All departments</option>
          {departments.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      )}
      {shown.length === 0 && <p className="text-sm text-gray-700">No doctor can be booked online at the moment.</p>}
      {shown.map(d => (
        <article key={d.id} aria-label={d.full_name} className={`${CARD} flex flex-wrap items-center justify-between gap-3 !space-y-0`}>
          <div className="min-w-0">
            <h2 className="font-semibold text-gray-900">{d.full_name}</h2>
            <p className="text-sm text-gray-700">{[d.specialization, d.qualification, d.department_name !== d.specialization && d.department_name].filter(Boolean).join(', ')}</p>
            {fee(info, d) && <p className="text-sm text-gray-700">{fee(info, d)}</p>}
          </div>
          <button type="button" className={BUTTON} aria-label={`See free times of ${d.full_name}`} onClick={() => onPick(d)}>See free times</button>
        </article>
      ))}
    </section>
  )
}

/** Keeps the time while the patient reads the summary. */
function Review({ api, info, doctor, slot, patient, onBack, onDone }: Pick<Props, 'api' | 'info'> & {
  doctor: BookingDoctor; slot: string; patient: BookingPatient; onBack: () => void; onDone: () => void
}) {
  const [now, setNow] = useState(() => Date.now())
  const qc = useQueryClient()
  const freshTimes = () => qc.invalidateQueries({ queryKey: ['booking-slots'] })
  // A query, so that the time is held once however often the page draws itself.
  const key = ['booking-hold', patient.id, doctor.id, slot]
  const held = useQuery({
    queryKey: key, queryFn: () => api.hold(patient.id, doctor.id, slot).finally(freshTimes),
    retry: false, staleTime: Infinity, gcTime: 0, refetchOnWindowFocus: false, refetchOnReconnect: false })
  const book = useMutation({ mutationFn: (id: string) => api.confirm(id), onSuccess: onDone })
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])
  // Counted from the answer, because the clock of the phone may be wrong.
  const left = held.data ? Math.max(0, (held.data.hold_seconds_left ?? 0) - Math.max(0, Math.floor((now - held.dataUpdatedAt) / 1000))) : 0
  const payment = usePayment(api, info, order => qc.setQueryData<MyAppointment>(key, a => a && { ...a, hold_seconds_left: order.hold_seconds_left }), onDone)
  const due = held.data?.to_pay
  const busy = book.isPending || payment.busy
  const back = () => { if (held.data) void api.cancel(held.data.id).catch(() => undefined).finally(freshTimes); onBack() }
  return (
    <section aria-label="Check and confirm" className={CARD}>
      <h2 className="font-semibold text-gray-900">Check and confirm</h2>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm text-gray-900">
        <dt className="text-gray-600">Doctor</dt><dd>{doctor.full_name}</dd>
        <dt className="text-gray-600">When</dt><dd>{dayIn(info.timezone, slot)}, {timeIn(info.timezone, slot)}</dd>
        <dt className="text-gray-600">For</dt><dd>{patient.first_name}</dd>
        {held.data && (due ? <><dt className="text-gray-600">To pay</dt><dd>{rupees(due)}</dd></>
          : info.pay_online === 'off' && fee(info, doctor) && <><dt className="text-gray-600">Fee</dt><dd>{fee(info, doctor)}</dd></>)}
      </dl>
      {held.isError ? <Problem>{serverMessage(held.error, 'This time could not be kept.')}</Problem>
        : !held.data ? <p role="status" className="text-sm text-gray-600">Keeping this time for you…</p>
          : left > 0 ? <p className="text-sm text-gray-700">This time is kept for you for {Math.floor(left / 60)}:{String(left % 60).padStart(2, '0')} minutes.</p>
            : !busy && !payment.message && <Problem>The time was not confirmed and is free for others again. Please choose a time.</Problem>}
      {book.isError && <Problem>{serverMessage(book.error, 'The appointment was not booked.')}</Problem>}
      {payment.message && <Problem>{payment.message}</Problem>}
      <div className="flex flex-wrap gap-2">
        {due && <button type="button" className={BUTTON} disabled={left === 0 || busy} onClick={() => payment.pay(held.data!.id)}>{payment.busy ? 'Waiting for the payment…' : `Pay ${rupees(due)} and book`}</button>}
        {!(due && info.pay_online === 'required') && (
          <button type="button" className={due ? QUIET : BUTTON} disabled={!held.data || left === 0 || busy} onClick={() => book.mutate(held.data!.id)}>{book.isPending ? 'Booking…' : due ? 'Book and pay at the hospital' : 'Book this appointment'}</button>
        )}
        <button type="button" className={QUIET} disabled={busy} onClick={back}>Choose another time</button>
      </div>
    </section>
  )
}

function Book({ api, info, signedIn, onSignedIn, onBooked }: Props & { onBooked: () => void }) {
  const [doctor, setDoctor] = useState<BookingDoctor | null>(null)
  const [slot, setSlot] = useState<string | null>(null)
  const [patient, setPatient] = useState<BookingPatient | null>(null)
  if (!info.open) return <p className={`${CARD} text-sm text-gray-800`}>Online booking is not open. <CallHospital info={info} /></p>
  if (!doctor) return <DoctorList api={api} info={info} onPick={setDoctor} />
  const chosen = slot && `${dayIn(info.timezone, slot)}, ${timeIn(info.timezone, slot)}`
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <p className="text-gray-900"><span className="font-semibold">{doctor.full_name}</span>{chosen && <>, {chosen}</>}</p>
        {!patient && <button type="button" className="font-medium text-primary underline" onClick={() => { if (slot) setSlot(null); else setDoctor(null) }}>{slot ? 'Another time' : 'Another doctor'}</button>}
      </div>
      {!slot ? <TimePicker api={api} info={info} doctorId={doctor.id} onPick={setSlot} />
        : !signedIn ? <SignIn api={api} onDone={onSignedIn} />
          : !patient ? <ChoosePatient api={api} onChosen={setPatient} />
            : <Review api={api} info={info} doctor={doctor} slot={slot} patient={patient} onDone={onBooked} onBack={() => { setPatient(null); setSlot(null) }} />}
    </div>
  )
}

function Mine({ api, info, signedIn, onSignedIn, booked }: Props & { booked: boolean }) {
  const qc = useQueryClient()
  const { data, isError, refetch } = useQuery({ queryKey: ['booking-mine'], queryFn: api.appointments, enabled: signedIn, gcTime: 0 })
  if (!signedIn) return <SignIn api={api} onDone={onSignedIn} />
  if (isError) return <Problem>Your appointments could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void refetch() }}>Try again</button></Problem>
  if (!data) return <p role="status" className="text-sm text-gray-600">Loading…</p>
  const changed = () => { void qc.invalidateQueries({ queryKey: ['booking-mine'] }); void qc.invalidateQueries({ queryKey: ['booking-slots'] }) }
  const card = (a: typeof data.upcoming[number]) => (
    <AppointmentCard key={a.id} api={api} info={info} appointment={a} onChanged={changed} move={slot => api.move(a.id, slot)} cancel={() => api.cancel(a.id)} />
  )
  return (
    <div className="space-y-4">
      {booked && <p role="status" className="rounded-lg border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-800">Your appointment is booked. Please be there a few minutes early and go to the reception.</p>}
      {data.upcoming.length ? data.upcoming.map(card) : <p className="text-sm text-gray-700">You have no appointment to come.</p>}
      {data.past.length > 0 && <details><summary className="cursor-pointer text-sm font-medium text-gray-700">Earlier appointments</summary><div className="mt-3 space-y-3">{data.past.map(card)}</div></details>}
    </div>
  )
}

function Pages({ api, info }: Pick<Props, 'api' | 'info'>) {
  const qc = useQueryClient()
  const [signedIn, setSignedIn] = useState(api.signedIn())
  const [tab, setTab] = useState<'book' | 'mine'>('book')
  const [booked, setBooked] = useState(false)
  const [visit, setVisit] = useState(0)
  useEffect(() => api.onExpired(() => setSignedIn(false)), [api])
  const shared = { api, info, signedIn, onSignedIn: () => setSignedIn(true) }
  const open = (next: 'book' | 'mine') => { setBooked(false); setSignedIn(api.signedIn()); setTab(next) }
  return (
    <>
      <PageHeader title={tab === 'book' ? 'Book an appointment' : 'My appointments'} />
      <div className="flex flex-wrap items-center gap-2">
        {([['book', 'Book'], ['mine', 'My appointments']] as const).map(([id, label]) => (
          <button key={id} type="button" aria-pressed={tab === id} onClick={() => open(id)}
            className={`rounded-lg px-3 py-2 text-sm font-medium ${tab === id ? 'bg-primary text-white' : 'bg-gray-200 text-gray-800 hover:bg-gray-300'}`}>{label}</button>
        ))}
        {signedIn && <button type="button" className="ml-auto text-sm font-medium text-gray-700 underline"
          onClick={() => { void api.signOut(); qc.removeQueries({ predicate: q => String(q.queryKey[0]).startsWith('booking-') }); open('book'); setSignedIn(false); setVisit(v => v + 1) }}>Sign out</button>}
      </div>
      {tab === 'book' ? <Book key={visit} {...shared} onBooked={() => { void qc.invalidateQueries({ queryKey: ['booking-mine'] }); setTab('mine'); setBooked(true) }} />
        : <Mine {...shared} booked={booked} />}
    </>
  )
}

export default function BookingPage() {
  return <BookingShell>{(api, info) => <Pages api={api} info={info} />}</BookingShell>
}
