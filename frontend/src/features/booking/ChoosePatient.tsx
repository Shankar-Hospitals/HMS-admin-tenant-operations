/** HMS-R047: who the visit is for: someone this phone is registered for, or a new patient. Asks for consent where it is missing. */
import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import PrivacyNoticeConsent from '@/features/privacy/PrivacyNoticeConsent'
import { EMPTY_CONSENT } from '@/features/privacy/consentDraft'
import { serverMessage } from '@/lib/serverMessage'
import type { BookingApi, BookingPatient } from '@/services/bookingService'
import { Problem } from './BookingShell'
import { BUTTON, CARD, FIELD, QUIET } from './look'

const EMPTY = { first_name: '', last_name: '', gender: '', age: '', dob: '' }

export default function ChoosePatient({ api, onChosen }: { api: BookingApi; onChosen: (patient: BookingPatient) => void }) {
  const patients = useQuery({ queryKey: ['booking-patients'], queryFn: api.patients, gcTime: 0 })
  const notice = useQuery({ queryKey: ['booking-notice'], queryFn: api.notice })
  const [adding, setAdding] = useState(false)
  const [asking, setAsking] = useState<BookingPatient | null>(null)
  const [form, setForm] = useState(EMPTY)
  const [draft, setDraft] = useState(EMPTY_CONSENT)
  const answers = notice.data ? { notice_version: notice.data.version, purposes: draft.purposes } : undefined

  const choose = useMutation({
    mutationFn: async (patient: BookingPatient) => ({ patient, ask: !!notice.data && await api.needsConsent(patient.id) }),
    onSuccess: ({ patient, ask }) => { if (ask) { setDraft(EMPTY_CONSENT); setAsking(patient) } else onChosen(patient) },
  })
  const agree = useMutation({
    mutationFn: async (patient: BookingPatient) => { await api.consent(patient.id, answers!); return patient },
    onSuccess: onChosen,
  })
  const add = useMutation({
    mutationFn: () => api.addPatient({
      first_name: form.first_name, last_name: form.last_name, gender: form.gender,
      ...(form.dob ? { dob: form.dob } : { age: Number(form.age) }), consent: answers }),
    onSuccess: onChosen,
  })
  const field = (name: keyof typeof form) => ({
    value: form[name], className: FIELD,
    onChange: (e: { target: { value: string } }) => setForm(f => ({ ...f, [name]: e.target.value })),
  })

  if (patients.isError || notice.isError) {
    return <Problem>Your details could not be loaded. <button type="button" className="font-medium underline" onClick={() => { void patients.refetch(); void notice.refetch() }}>Try again</button></Problem>
  }
  if (!patients.data || notice.data === undefined) return <p role="status" className="text-sm text-gray-600">Loading…</p>

  if (asking && notice.data) {
    return (
      <section aria-label="Privacy notice" className={CARD}>
        <h2 className="font-semibold text-gray-900">Before booking for {asking.first_name}</h2>
        <PrivacyNoticeConsent self notice={notice.data} value={draft} onChange={setDraft} />
        {agree.isError && <Problem>{serverMessage(agree.error, 'Your answer could not be saved.')}</Problem>}
        <button type="button" className={BUTTON} disabled={!draft.shown || agree.isPending} onClick={() => agree.mutate(asking)}>Continue</button>
      </section>
    )
  }
  const showForm = adding || patients.data.length === 0
  return (
    <section aria-label="Who is the visit for?" className={CARD}>
      <h2 className="font-semibold text-gray-900">Who is the visit for?</h2>
      {patients.data.map(p => (
        <button key={p.id} type="button" disabled={choose.isPending} onClick={() => choose.mutate(p)} className={`${QUIET} block w-full text-left`}>
          {p.first_name} <span className="text-gray-600">({p.uhid})</span>
        </button>
      ))}
      {choose.isError && <Problem>{serverMessage(choose.error, 'This did not work. Please try again.')}</Problem>}
      {!showForm ? <button type="button" className="text-sm font-medium text-primary underline" onClick={() => setAdding(true)}>Someone else</button> : (
        <form className="space-y-3" onSubmit={e => { e.preventDefault(); add.mutate() }}>
          <p className="text-sm text-gray-700">{patients.data.length ? 'A new patient:' : 'This phone is not registered yet. Who is the patient?'}</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField label="First name"><input required maxLength={100} autoComplete="given-name" {...field('first_name')} /></FormField>
            <FormField label="Last name (optional)"><input maxLength={100} autoComplete="family-name" {...field('last_name')} /></FormField>
            <FormField label="Gender">
              <select required {...field('gender')}>
                <option value="">Select</option><option value="female">Female</option><option value="male">Male</option><option value="other">Other</option>
              </select>
            </FormField>
            <FormField label="Age in years"><input type="number" min={0} max={120} required={!form.dob} disabled={!!form.dob} {...field('age')} /></FormField>
            <FormField label="Or the birth date"><input type="date" {...field('dob')} /></FormField>
          </div>
          {notice.data && <PrivacyNoticeConsent self notice={notice.data} value={draft} onChange={setDraft} />}
          {add.isError && <Problem>{serverMessage(add.error, 'The patient could not be added. Check the name and the age.')}</Problem>}
          <button type="submit" className={BUTTON} disabled={add.isPending || (!!notice.data && !draft.shown)}>{add.isPending ? 'Saving…' : 'Continue'}</button>
        </form>
      )}
    </section>
  )
}
