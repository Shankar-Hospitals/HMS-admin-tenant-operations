/** A-64: the specialist's page. Read the visit and sign an opinion, or ask to see the patient on a new visit. */
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useLeaveGuard } from '@/lib/leaveGuard'
import { opinionService, type OpinionCase, type OpinionText } from '@/services/opinionService'
import { errorText, useRefreshOpinions } from './opinionHelpers'
import { ReasonAction, UrgentBadge } from './shared'
import ListState from '@/components/shared/ListState'
import PageHeader from '@/components/shared/PageHeader'

const VITALS: [string, string, string][] = [
  ['pulse', 'Pulse', '/min'], ['spo2', 'SpO₂', '%'], ['temperature', 'Temp', '°C'], ['respiratory_rate', 'Resp. rate', '/min'],
  ['blood_glucose', 'Glucose', 'mg/dL'], ['pain_score', 'Pain', '/10'], ['weight', 'Weight', 'kg'], ['height', 'Height', 'cm'], ['bmi', 'BMI', 'kg/m²'],
]
const EMPTY: OpinionText = { findings: '', advice: '', suggested_medicines: '', visit_needed: null }

function Line({ label, value }: { label: string; value?: string | null }) {
  return value ? <p className="whitespace-pre-wrap"><span className="font-semibold">{label}:</span> {value}</p> : null
}

/** The visit as the main doctor saved it. Nothing here can be edited. */
function CaseDetails({ data }: { data: OpinionCase }) {
  const { clinical, opinion } = data
  const openFile = useMutation({ mutationFn: (fileId: string) => opinionService.openFile(opinion.id, fileId) })
  const openReport = useMutation({ mutationFn: (orderId: string) => opinionService.openLabReport(opinion.id, orderId) })
  const diagnoses = [...(clinical.diagnosis ?? []), ...(clinical.provisional_diagnosis ?? [])]
    .map(d => [d.code, d.description].filter(Boolean).join(' ')).join('; ')
  const vitals = clinical.vitals ?? {}
  const openError = openFile.error ?? openReport.error
  return (
    <section aria-label="Visit details" className="space-y-3 rounded-xl border border-gray-200 bg-white p-4 text-sm text-gray-900">
      <h3 className="font-semibold text-gray-700">Visit details (read only)</h3>
      <p className={clinical.allergies?.length ? 'font-semibold text-red-800' : ''}>
        Allergies: {clinical.allergies?.length ? clinical.allergies.map(a => a.allergen).join(', ') : clinical.known_no_allergies ? 'none known' : 'not recorded'}
      </p>
      <p className="flex flex-wrap gap-x-4 gap-y-1">
        {vitals.bp_systolic != null && vitals.bp_diastolic != null && <span>BP {vitals.bp_systolic}/{vitals.bp_diastolic} mmHg</span>}
        {VITALS.filter(([key]) => vitals[key] != null).map(([key, label, unit]) => <span key={key}>{label} {vitals[key]} {unit}</span>)}
        {Object.keys(vitals).length === 0 && <span className="text-gray-500">No vitals recorded</span>}
      </p>
      <Line label="Chief complaint" value={clinical.chief_complaint} />
      <Line label="History" value={clinical.history} />
      <Line label="Examination" value={clinical.examination} />
      <Line label="Diagnosis" value={diagnoses} />
      <Line label="Notes" value={data.notes} />
      <Line label="Advice given" value={clinical.advice} />
      {data.medicines.length > 0 && (
        <div>
          <p className="font-semibold">Medicines</p>
          <ul className="list-disc pl-5">
            {data.medicines.map((m, i) => <li key={i}>{[m.medicine, m.strength, m.dose, m.frequency, m.duration, m.instructions].filter(Boolean).join(' · ')}</li>)}
          </ul>
        </div>
      )}
      {data.lab_orders.map(order => (
        <div key={order.id} className="rounded-lg border border-gray-100 p-3">
          <p className="font-semibold">{order.tests.map(t => t.test_name ?? t.test).join(', ') || 'Lab tests'}</p>
          {order.results
            ? Object.entries(order.results).map(([name, value]) => (
              <p key={name} className={order.critical_flags?.[name] ? 'font-semibold text-red-800' : ''}>
                {name}: {typeof value === 'object' ? JSON.stringify(value) : String(value)}{order.critical_flags?.[name] ? ' (critical)' : ''}
              </p>))
            : <p className="text-gray-500">Result not verified yet</p>}
          {order.notes && <p>{order.notes}</p>}
          {order.has_report && <button type="button" className="text-xs text-primary underline" onClick={() => openReport.mutate(order.id)}>Open the report</button>}
        </div>
      ))}
      {opinion.files.length > 0 && (
        <div>
          <p className="font-semibold">Attached by the doctor</p>
          <p className="flex flex-wrap gap-3">
            {opinion.files.map(f => <button key={f.id} type="button" className="text-primary underline" onClick={() => openFile.mutate(f.id)}>{f.label}</button>)}
          </p>
        </div>
      )}
      {openError && <p role="alert" className="text-red-700">{errorText(openError, 'The file could not be opened.')}</p>}
    </section>
  )
}

const asText = (o: OpinionCase['opinion']): OpinionText => ({
  findings: o.findings ?? '', advice: o.advice ?? '', suggested_medicines: o.suggested_medicines ?? '', visit_needed: o.visit_needed ?? null,
})

/** `guard.current` saves the typed opinion before another request opens; it answers false when that failed. */
function OpinionEditor({ data, guard, onDone }: {
  data: OpinionCase; guard: React.MutableRefObject<() => Promise<boolean>>; onDone: (message: string) => void
}) {
  const { opinion } = data
  const refresh = useRefreshOpinions()
  const [text, setText] = useState<OpinionText>(() => ({ ...EMPTY, ...asText(opinion) }))
  const saved = useRef(JSON.stringify(text))
  const [confirming, setConfirming] = useState(false)
  const set = <K extends keyof OpinionText>(key: K, value: OpinionText[K]) => setText(t => ({ ...t, [key]: value }))

  const draft = useMutation({
    mutationFn: (now: OpinionText) => opinionService.saveDraft(opinion.id, now),
    onSuccess: (_, now) => { saved.current = JSON.stringify(now) },
  })
  const finish = (message: string) => { saved.current = JSON.stringify(text); refresh(); onDone(message) }
  const sign = useMutation({
    mutationFn: () => opinionService.sign(opinion.id, text),
    onSuccess: () => finish(`Your opinion was sent to Dr. ${opinion.from_doctor_name}.`),
    onError: () => setConfirming(false),
  })
  const decline = useMutation({ mutationFn: (reason: string) => opinionService.decline(opinion.id, reason), onSuccess: () => finish('The request was declined. The doctor can ask someone else.') })
  const hasUnsaved = () => JSON.stringify(text) !== saved.current
  const save = async () => {
    if (!hasUnsaved()) return true
    if (sign.isPending || decline.isPending) return false
    try { await draft.mutateAsync(text); return true } catch { return false }
  }
  useLeaveGuard({ hasUnsaved, save })
  useEffect(() => { guard.current = save; return () => { guard.current = async () => true } })

  const error = sign.error ?? decline.error ?? draft.error
  const busy = sign.isPending || decline.isPending
  const area = 'w-full rounded-lg border border-gray-300 px-3 py-2 text-sm'
  return (
    <section aria-label="Your opinion" className="space-y-3 rounded-xl border border-gray-200 bg-white p-4 text-sm">
      <h3 className="font-semibold text-gray-700">Your opinion</h3>
      <label className="block font-medium text-gray-700">Findings{text.visit_needed ? '' : ' *'}
        <textarea rows={4} maxLength={4000} value={text.findings} onChange={e => set('findings', e.target.value)} className={area} />
      </label>
      <label className="block font-medium text-gray-700">Advice
        <textarea rows={2} maxLength={4000} value={text.advice} onChange={e => set('advice', e.target.value)} className={area} />
      </label>
      <label className="block font-medium text-gray-700">Suggested medicines
        <textarea rows={2} maxLength={4000} value={text.suggested_medicines} onChange={e => set('suggested_medicines', e.target.value)} className={area} />
        <span className="text-xs font-normal text-gray-500">Dr. {opinion.from_doctor_name} decides and writes the prescription.</span>
      </label>
      <fieldset className="space-y-2 rounded-lg bg-gray-50 p-3">
        <label className="flex items-center gap-2 font-medium text-gray-700">
          <input type="checkbox" checked={!!text.visit_needed} onChange={e => set('visit_needed', e.target.checked ? 'routine' : null)} />
          I need to see this patient
        </label>
        {text.visit_needed && (
          <>
            <select aria-label="How soon" value={text.visit_needed} onChange={e => set('visit_needed', e.target.value as 'routine' | 'urgent')} className="rounded border border-gray-300 bg-white px-2 py-1">
              <option value="routine">Walk-in or appointment</option>
              <option value="urgent">Urgent, today</option>
            </select>
            <p className="text-xs text-gray-500">Dr. {opinion.from_doctor_name} closes this case first. Reception then arranges the visit with you.</p>
          </>
        )}
      </fieldset>
      {error && <p role="alert" className="text-red-700">{errorText(error, 'That did not work. Your text is still here; try again.')}</p>}
      {confirming ? (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-300 bg-amber-50 p-3">
          <span>A signed opinion cannot be changed. Send it?</span>
          <button type="button" disabled={busy} onClick={() => sign.mutate()} className="rounded-lg bg-primary px-3 py-1.5 font-medium text-white disabled:opacity-50">Sign and send</button>
          <button type="button" onClick={() => setConfirming(false)} className="text-xs underline">Back</button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" disabled={busy || (!text.visit_needed && text.findings.trim().length < 3)} onClick={() => setConfirming(true)} className="rounded-lg bg-primary px-4 py-2 font-medium text-white disabled:opacity-50">Sign opinion</button>
          <button type="button" disabled={busy || draft.isPending} onClick={() => draft.mutate(text)} className="rounded-lg border border-gray-300 px-4 py-2 disabled:opacity-50">Save draft</button>
          {draft.isSuccess && !hasUnsaved() && <span role="status" className="text-xs text-emerald-700">Draft saved</span>}
          <span className="ml-auto"><ReasonAction label="I cannot answer this" confirm="Decline" pending={busy} onSubmit={r => decline.mutate(r)} /></span>
        </div>
      )}
    </section>
  )
}

export default function OpinionRequestsPage() {
  const refresh = useRefreshOpinions()
  const [selected, setSelected] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const guard = useRef<() => Promise<boolean>>(async () => true)
  const list = useQuery({ queryKey: ['opinions', 'incoming'], queryFn: opinionService.incoming, refetchInterval: 60_000 })
  const { data: items = [], isLoading, isError } = list
  const { data, error } = useQuery({ queryKey: ['opinions', 'case', selected], queryFn: () => opinionService.case(selected!), enabled: !!selected, retry: false })
  useWebSocket('visit:update', refresh)
  const open = async (id: string) => {
    if (id === selected || !(await guard.current())) return
    setMessage(null)
    setSelected(id)
  }
  const groups = [
    { title: 'To answer', rows: items.filter(o => o.status !== 'ANSWERED') },
    { title: 'Answered in the last 7 days', rows: items.filter(o => o.status === 'ANSWERED') },
  ]
  return (
    <div className="flex flex-col gap-6 p-6 lg:flex-row">
      <div className="w-full shrink-0 space-y-4 lg:w-80">
        <PageHeader title="Opinion requests" />
        {isError && <ListState list={list} isEmpty={items.length === 0} empty={null} />}
        {groups.map(({ title, rows }, i) => (i === 0 || rows.length > 0) && (
          <section key={title} aria-label={title} className="overflow-hidden rounded-xl border border-gray-200 bg-white">
            <h2 className="border-b border-gray-100 bg-gray-50 px-4 py-2 text-sm font-semibold text-gray-700">{title} ({rows.length})</h2>
            {rows.length === 0 && !isError && <p className="px-4 py-3 text-sm text-gray-500">{isLoading ? 'Loading…' : 'Nothing is waiting for you.'}</p>}
            <ul className="divide-y divide-gray-100">
              {rows.map(o => (
                <li key={o.id}>
                  <button type="button" onClick={() => open(o.id)} aria-current={selected === o.id}
                    className={`block w-full px-4 py-3 text-left text-sm hover:bg-gray-50 ${selected === o.id ? 'bg-blue-50' : ''}`}>
                    <span className="flex flex-wrap items-center gap-2"><span className="font-medium text-gray-900">{o.patient_name}</span><UrgentBadge urgency={o.urgency} /></span>
                    <span className="block text-xs font-medium text-gray-600">{o.uhid}</span>
                    <span className="block text-xs text-gray-600">From Dr. {o.from_doctor_name}{o.to_doctor_id ? '' : ' · to your department'}</span>
                    <span className="block text-xs text-gray-600">{o.status !== 'ANSWERED' ? 'To answer' : o.visit_needed ? 'You asked to see the patient' : 'Answered'}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      <div className="min-w-0 flex-1 space-y-4">
        {message && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{message}</p>}
        {!selected && !message && <p className="rounded-xl border border-gray-200 bg-white p-12 text-center text-gray-500">Choose a request to read the visit and answer.</p>}
        {selected && error && <p role="alert" className="text-sm text-red-700">{errorText(error, 'This request could not be opened.')}</p>}
        {selected && data && !error && (
          <>
            <section aria-label="Question" className="space-y-1 rounded-xl border border-blue-200 bg-blue-50 p-4 text-sm text-blue-950">
              <p className="text-base font-semibold">
                {data.patient.name}
                <span className="ml-2 text-sm font-normal">{[data.patient.age != null && `${data.patient.age} years`, data.patient.gender, data.patient.uhid].filter(Boolean).join(' · ')}</span>
              </p>
              <p className="flex items-center gap-2">Dr. {data.opinion.from_doctor_name} asks: <UrgentBadge urgency={data.opinion.urgency} /></p>
              <p className="whitespace-pre-wrap font-medium">{data.opinion.question}</p>
            </section>
            <div className="grid items-start gap-4 xl:grid-cols-2">
              <CaseDetails data={data} />
              {data.opinion.status === 'ANSWERED' ? (
                <section aria-label="Your opinion" className="space-y-1 rounded-xl border border-gray-200 bg-white p-4 text-sm">
                  <h3 className="font-semibold text-gray-700">Your signed opinion</h3>
                  {data.opinion.visit_needed && <p className="font-semibold">You asked to see the patient{data.opinion.visit_needed === 'urgent' ? ' urgently' : ''}.</p>}
                  {data.opinion.visit_declined_reason && <p>The patient did not want this: {data.opinion.visit_declined_reason}</p>}
                  <Line label="Findings" value={data.opinion.findings} />
                  <Line label="Advice" value={data.opinion.advice} />
                  <Line label="Suggested medicines" value={data.opinion.suggested_medicines} />
                </section>
              ) : (
                <OpinionEditor key={data.opinion.id} data={data} guard={guard} onDone={m => { setMessage(m); setSelected(null) }} />
              )}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
