import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { format } from 'date-fns'
import { doctorService } from '@/services/clinicalService'
import {
  affectedState, canAct, disruptionService, localIso,
  type AffectedAppointment, type Alternative, type Disruption, type DisruptionType,
} from '@/services/disruptionService'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import PageHeader from '@/components/shared/PageHeader'

/** A-12: front desk — doctor delays, blocked periods and leave, and the affected patients. */

const TYPES: [DisruptionType, string][] = [['delay', 'Running late'], ['block', 'Blocked period'], ['leave', 'On leave']]
const time = (iso: string | null) => (iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—')
const apiError = (error: unknown, fallback: string) => {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg).replace(/^Value error, /, '')
  return fallback
}

export default function DisruptionsPage() {
  const qc = useQueryClient()
  const today = format(new Date(), 'yyyy-MM-dd')
  const [form, setForm] = useState({ doctor_id: '', type: 'delay' as DisruptionType, date: today, start: '09:00', end: '13:00', delay: 30, reason: '' })
  const [preview, setPreview] = useState<{ checked_in: AffectedAppointment[]; not_arrived: AffectedAppointment[] } | null>(null)
  const [selected, setSelected] = useState<Disruption | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [moving, setMoving] = useState<{ appointmentId: string; options: Alternative[] } | null>(null)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const doctors = useQuery({ queryKey: ['doctors'], queryFn: () => doctorService.list() })
  const active = useQuery({ queryKey: ['disruptions'], queryFn: () => disruptionService.list({ active_only: true }) })
  const affected = useQuery({
    queryKey: ['disruption-appointments', selected?.id], enabled: !!selected,
    queryFn: () => disruptionService.appointments(selected!.id),
  })

  const input = () => ({
    doctor_id: form.doctor_id, disruption_type: form.type,
    start_at: localIso(form.date, form.start), end_at: localIso(form.date, form.end),
    delay_minutes: form.type === 'delay' ? form.delay : null, reason_internal: form.reason.trim() || null,
  })
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['disruptions'] })
    qc.invalidateQueries({ queryKey: ['disruption-appointments'] })
  }
  const fail = (fallback: string) => (e: unknown) => { setMessage(''); setError(apiError(e, fallback)) }
  const ok = (text: string) => { setError(''); setMessage(text); refresh() }

  const previewMut = useMutation({ mutationFn: () => disruptionService.preview(input()), onSuccess: p => { setError(''); setPreview(p) }, onError: fail('Could not preview') })
  const create = useMutation({
    mutationFn: () => disruptionService.create(input()),
    onSuccess: d => { setPreview(null); setSelected(d); ok(`Disruption applied — ${d.affected_count} appointment(s) affected`) },
    onError: fail('Could not apply the disruption'),
  })
  const [undoing, setUndoing] = useState<Disruption | null>(null)
  const undo = useMutation({
    mutationFn: (d: Disruption) => disruptionService.undo(d.id),
    onSettled: () => setUndoing(null),
    onSuccess: () => { setSelected(null); ok('Disruption undone — waiting patients are told the doctor is available') },
    onError: fail('Could not undo'),
  })
  const bulk = useMutation({
    mutationFn: ({ action }: { action: 'reschedule' | 'cancel' }) => disruptionService.bulk(selected!.id, action, picked),
    onSuccess: r => { setPicked([]); ok(`${r.done.length} done${r.failed.length ? `, ${r.failed.length} not possible: ${r.failed.map(f => f.reason).join('; ')}` : ''}`) },
    onError: fail('Bulk action failed'),
  })
  const findDoctors = useMutation({
    mutationFn: (appointmentId: string) => disruptionService.alternatives(appointmentId).then(options => ({ appointmentId, options })),
    onSuccess: setMoving, onError: fail('Could not load other doctors'),
  })
  const move = useMutation({
    mutationFn: (o: Alternative) => disruptionService.move(moving!.appointmentId, o.doctor_id, o.slot_time),
    onSuccess: () => { setMoving(null); ok('Appointment moved and the patient informed') },
    onError: fail('Could not move the appointment'),
  })

  const canPreview = !!form.doctor_id && form.start < form.end && (form.type !== 'delay' || form.delay > 0)
  const toggle = (id: string) => setPicked(p => (p.includes(id) ? p.filter(x => x !== id) : [...p, id]))

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-6">
      <PageHeader title="Doctor Disruptions" note="Tell patients when a doctor is late or unavailable. Checked-in patients are not messaged — tell them at the desk." />
      {message && <p role="status" className="text-sm text-green-700 bg-green-50 rounded-lg px-3 py-2">{message}</p>}
      {error && <p role="alert" className="text-sm text-red-700 bg-red-50 rounded-lg px-3 py-2">{error}</p>}

      <section aria-label="New disruption" className="bg-white border border-gray-200 rounded-xl p-5 space-y-3">
        <h2 className="font-semibold text-gray-900">New disruption</h2>
        <div className="grid grid-cols-2 md:grid-cols-7 gap-2">
          <label className="text-xs text-gray-600 md:col-span-2">Doctor
            <select aria-label="Doctor" value={form.doctor_id} onChange={e => { setForm({ ...form, doctor_id: e.target.value }); setPreview(null) }} className="block w-full border rounded px-2 py-1.5 text-sm">
              <option value="">Select doctor</option>{doctors.data?.map(d => <option key={d.id} value={d.id}>{d.full_name}</option>)}
            </select>
          </label>
          <label className="text-xs text-gray-600">Type
            <select aria-label="Type" value={form.type} onChange={e => { setForm({ ...form, type: e.target.value as DisruptionType }); setPreview(null) }} className="block w-full border rounded px-2 py-1.5 text-sm">
              {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="text-xs text-gray-600">Date<input aria-label="Date" type="date" value={form.date} onChange={e => { setForm({ ...form, date: e.target.value }); setPreview(null) }} className="block w-full border rounded px-2 py-1.5 text-sm" /></label>
          <label className="text-xs text-gray-600">From<input aria-label="From" type="time" value={form.start} onChange={e => { setForm({ ...form, start: e.target.value }); setPreview(null) }} className="block w-full border rounded px-2 py-1.5 text-sm" /></label>
          <label className="text-xs text-gray-600">Until<input aria-label="Until" type="time" value={form.end} onChange={e => { setForm({ ...form, end: e.target.value }); setPreview(null) }} className="block w-full border rounded px-2 py-1.5 text-sm" /></label>
          {form.type === 'delay' && <label className="text-xs text-gray-600">Delay (min)<input aria-label="Delay minutes" type="number" min={1} max={600} value={form.delay} onChange={e => { setForm({ ...form, delay: Number(e.target.value) }); setPreview(null) }} className="block w-full border rounded px-2 py-1.5 text-sm" /></label>}
        </div>
        <input aria-label="Internal reason" value={form.reason} maxLength={500} onChange={e => setForm({ ...form, reason: e.target.value })} placeholder="Internal reason (never sent to patients)" className="w-full border rounded px-3 py-2 text-sm" />
        <div className="flex gap-2">
          <button type="button" disabled={!canPreview || previewMut.isPending} onClick={() => previewMut.mutate()} className="border border-gray-300 rounded-lg px-3 py-2 text-sm disabled:opacity-50">Preview impact</button>
          <button type="button" disabled={!preview || create.isPending} onClick={() => create.mutate()} className="bg-amber-600 text-white rounded-lg px-3 py-2 text-sm font-medium disabled:opacity-50">Apply and notify patients</button>
        </div>
        {preview && (
          <div className="text-sm bg-gray-50 rounded-lg p-3 space-y-1">
            <p><strong>{preview.not_arrived.length}</strong> patient(s) not arrived will be messaged{form.type !== 'delay' && ' with reschedule / other doctor / cancel buttons'}.</p>
            <p><strong>{preview.checked_in.length}</strong> checked-in patient(s) will not be messaged.</p>
            <ul className="text-xs text-gray-600">{[...preview.not_arrived, ...preview.checked_in].map(a => <li key={a.appointment_id}>{time(a.slot_time)} · {a.patient_name} · {a.checked_in ? 'checked in' : 'not arrived'}</li>)}</ul>
          </div>
        )}
      </section>

      <section aria-label="Active disruptions" className="bg-white border border-gray-200 rounded-xl p-5">
        <h2 className="font-semibold text-gray-900 mb-3">Active disruptions</h2>
        <ListState list={active} isEmpty={!active.data?.length} empty={<p className="text-sm text-gray-500">No active disruptions.</p>}>
          <ul className="space-y-2">{active.data?.map(d => (
            <li key={d.id} className={`flex items-center justify-between border rounded-lg px-3 py-2 text-sm ${selected?.id === d.id ? 'border-primary' : ''}`}>
              <span>{d.doctor_name} · {TYPES.find(t => t[0] === d.disruption_type)?.[1]}{d.delay_minutes ? ` (+${d.delay_minutes} min)` : ''} · {format(new Date(d.start_at), 'dd MMM')} {time(d.start_at)}–{time(d.end_at)} · {d.affected_count} affected</span>
              <span className="flex gap-3">
                <button type="button" onClick={() => { setSelected(d); setPicked([]); setMoving(null) }} className="text-primary text-xs">View patients</button>
                <button type="button" disabled={undo.isPending} onClick={() => setUndoing(d)} className="text-red-600 text-xs">Undo</button>
              </span>
            </li>
          ))}</ul>
        </ListState>
      </section>

      {selected && (
        <section aria-label="Affected patients" className="bg-white border border-gray-200 rounded-xl p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="font-semibold text-gray-900">Affected patients — {selected.doctor_name}</h2>
            {selected.disruption_type !== 'delay' && (
              <span className="flex gap-2">
                <button type="button" disabled={!picked.length || bulk.isPending} onClick={() => bulk.mutate({ action: 'reschedule' })} className="border border-gray-300 rounded px-3 py-1.5 text-xs disabled:opacity-50">Reschedule selected</button>
                <button type="button" disabled={!picked.length || bulk.isPending} onClick={() => bulk.mutate({ action: 'cancel' })} className="border border-red-300 text-red-700 rounded px-3 py-1.5 text-xs disabled:opacity-50">Cancel selected</button>
              </span>
            )}
          </div>
          {affected.isLoading ? <p className="text-sm text-gray-400">Loading…</p> : (
            <ListTable actions className="w-full text-sm">
              <thead className="text-xs text-gray-500 text-left"><tr><th /><th className="py-1">Time</th><th>Expected</th><th>Patient</th><th>State</th><th /></tr></thead>
              <tbody className="divide-y divide-gray-100">{affected.data?.map(a => {
                const state = affectedState(a)
                const actionable = selected.disruption_type !== 'delay' && canAct(a)
                return (
                  <tr key={a.appointment_id}>
                    <td className="py-1.5">{actionable && <input type="checkbox" aria-label={`Select ${a.patient_name}`} checked={picked.includes(a.appointment_id)} onChange={() => toggle(a.appointment_id)} />}</td>
                    <td>{time(a.slot_time)}</td>
                    <td>{time(a.expected_time)}</td>
                    <td>{a.patient_name} <span className="text-xs text-gray-400">{a.uhid}</span></td>
                    <td className={state.needsStaff ? 'text-amber-700' : 'text-gray-600'}>{state.label}</td>
                    <td className="text-right">{actionable && <button type="button" onClick={() => findDoctors.mutate(a.appointment_id)} className="text-primary text-xs">Other doctor…</button>}</td>
                  </tr>
                )
              })}</tbody>
            </ListTable>
          )}
          {moving && (
            <div className="border border-blue-200 bg-blue-50 rounded-lg p-3 text-sm">
              {moving.options.length === 0 ? <p>No doctor in the same department has a free slot in the next 7 days.</p> : (
                <ul className="space-y-1">{moving.options.map(o => (
                  <li key={o.doctor_id} className="flex items-center justify-between">
                    <span>{o.doctor_name} · {format(new Date(o.slot_time), 'dd MMM')} {time(o.slot_time)}</span>
                    <button type="button" disabled={move.isPending} onClick={() => move.mutate(o)} className="text-primary text-xs">Move here</button>
                  </li>
                ))}</ul>
              )}
              <button type="button" onClick={() => setMoving(null)} className="mt-2 text-xs text-gray-600">Close</button>
            </div>
          )}
        </section>
      )}

      {undoing && (
        <ConfirmDialog title="Undo this disruption?" confirmLabel="Undo disruption" danger pending={undo.isPending}
          onConfirm={() => undo.mutate(undoing)} onClose={() => setUndoing(null)}>
          {undoing.doctor_name}: patients still waiting will be told the doctor is available.
        </ConfirmDialog>
      )}
    </div>
  )
}
