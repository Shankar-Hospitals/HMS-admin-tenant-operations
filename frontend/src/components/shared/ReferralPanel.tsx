import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { doctorService } from '@/services/clinicalService'
import { referralService, type Referral } from '@/services/referralService'
import StatusBadge from './StatusBadge'

function detail(err: unknown) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : 'Could not save the referral.'
}

function target(r: Referral) {
  return r.kind === 'internal'
    ? `Dr. ${r.to_doctor_name ?? ''}${r.slot_time ? ` · ${new Date(r.slot_time).toLocaleString('en-IN')}` : ''}`
    : [r.external_doctor_name && `Dr. ${r.external_doctor_name}`, r.external_specialty, r.external_facility].filter(Boolean).join(', ')
}

/** A-18: the referral that brought this patient, referrals made from this visit, and a form to refer. */
export default function ReferralPanel({ visitId, doctorId }: { visitId: string; doctorId?: string | null }) {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['referrals', visitId], queryFn: () => referralService.forVisit(visitId) })
  const { data: doctors = [] } = useQuery({ queryKey: ['doctors', 'all'], queryFn: () => doctorService.list(), staleTime: 60_000 })
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState<'internal' | 'external'>('internal')
  const [toDoctor, setToDoctor] = useState('')
  const [onDate, setOnDate] = useState('')
  const [extName, setExtName] = useState('')
  const [extFacility, setExtFacility] = useState('')
  const [extSpecialty, setExtSpecialty] = useState('')
  const [reason, setReason] = useState('')
  const [summary, setSummary] = useState('')
  const [urgent, setUrgent] = useState(false)
  const refresh = () => qc.invalidateQueries({ queryKey: ['referrals', visitId] })
  const create = useMutation({
    mutationFn: () => referralService.create({
      visit_id: visitId, kind, reason: reason.trim(), clinical_summary: summary.trim() || undefined,
      urgency: urgent ? 'urgent' : 'routine',
      ...(kind === 'internal'
        ? { to_doctor_id: toDoctor, on_date: onDate || undefined }
        : { external_doctor_name: extName.trim() || undefined, external_facility: extFacility.trim() || undefined,
            external_specialty: extSpecialty.trim() || undefined }),
    }),
    onSuccess: () => { setOpen(false); setReason(''); setSummary(''); refresh() },
  })
  const letter = useMutation({
    meta: { failed: 'The letter could not be downloaded.' },
    mutationFn: (r: Referral) => referralService.letter(r.id).then(blob => ({ blob, r })),
    onSuccess: ({ blob, r }) => {
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a'); link.href = url; link.download = `${r.referral_number}.pdf`; link.click()
      URL.revokeObjectURL(url)
    },
  })
  const cancel = useMutation({ meta: { failed: 'The referral was not cancelled.' }, mutationFn: (id: string) => referralService.cancel(id, 'Cancelled by doctor'), onSuccess: refresh })
  const canSave = reason.trim().length >= 3 && (kind === 'internal' ? !!toDoctor : !!(extName.trim() || extFacility.trim() || extSpecialty.trim()))
  const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'

  return (
    <div className="space-y-2">
      {data?.received && (
        <div role="note" className="rounded-lg border border-blue-200 bg-blue-50 px-4 py-2 text-sm text-blue-900">
          <span className="font-semibold">Referred by Dr. {data.received.from_doctor_name}</span>
          {data.received.urgency === 'urgent' && <span className="ml-2 text-xs font-bold uppercase text-red-700">urgent</span>}
          : {data.received.reason}
          {data.received.clinical_summary && <span className="block text-xs text-blue-800">{data.received.clinical_summary}</span>}
        </div>
      )}
      {(data?.made.length ?? 0) > 0 && (
        <ul className="space-y-1 text-sm">
          {data!.made.map(r => (
            <li key={r.id} className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{r.referral_number}</span>
              <span>{target(r)}</span>
              <StatusBadge kind="referral" status={r.status} />
              <button type="button" className="text-xs underline" onClick={() => letter.mutate(r)}>Letter</button>
              {(r.status === 'REFERRED' || r.status === 'BOOKED') && (
                <button type="button" className="text-xs text-red-700 underline" onClick={() => cancel.mutate(r.id)}>Cancel</button>
              )}
            </li>
          ))}
        </ul>
      )}
      {!open ? (
        <button type="button" onClick={() => setOpen(true)} className="rounded-lg border border-primary px-3 py-1.5 text-sm font-medium text-primary">Refer patient</button>
      ) : (
        <div className="space-y-2 rounded-lg border border-gray-200 p-3">
          <div className="flex gap-4 text-sm">
            <label><input type="radio" checked={kind === 'internal'} onChange={() => setKind('internal')} /> To a doctor here</label>
            <label><input type="radio" checked={kind === 'external'} onChange={() => setKind('external')} /> Outside</label>
          </div>
          {kind === 'internal' ? (
            <div className="flex flex-wrap gap-2">
              <select aria-label="Refer to doctor" value={toDoctor} onChange={e => setToDoctor(e.target.value)} className={inputCls}>
                <option value="">Select doctor</option>
                {doctors.filter(d => d.is_active && d.id !== doctorId).map(d => (
                  <option key={d.id} value={d.id}>Dr. {d.full_name} — {d.specialization}</option>
                ))}
              </select>
              <input aria-label="Appointment date" type="date" value={onDate} onChange={e => setOnDate(e.target.value)} className={inputCls} />
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              <input aria-label="Doctor name" placeholder="Doctor" value={extName} onChange={e => setExtName(e.target.value)} className={inputCls} />
              <input aria-label="Specialty" placeholder="Specialty" value={extSpecialty} onChange={e => setExtSpecialty(e.target.value)} className={inputCls} />
              <input aria-label="Hospital or clinic" placeholder="Hospital / clinic" value={extFacility} onChange={e => setExtFacility(e.target.value)} className={inputCls} />
            </div>
          )}
          <textarea aria-label="Reason for referral" placeholder="Reason for referral" value={reason} onChange={e => setReason(e.target.value)} rows={2} className={`w-full ${inputCls}`} />
          <textarea aria-label="Clinical summary" placeholder="Clinical summary (optional)" value={summary} onChange={e => setSummary(e.target.value)} rows={2} className={`w-full ${inputCls}`} />
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={urgent} onChange={e => setUrgent(e.target.checked)} /> Urgent</label>
          <div className="flex items-center gap-2">
            <button type="button" disabled={!canSave || create.isPending} onClick={() => create.mutate()} className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Save referral</button>
            <button type="button" onClick={() => setOpen(false)} className="text-xs underline">Cancel</button>
            {create.isError && <span role="alert" className="text-xs text-red-700">{detail(create.error)}</span>}
          </div>
        </div>
      )}
    </div>
  )
}
