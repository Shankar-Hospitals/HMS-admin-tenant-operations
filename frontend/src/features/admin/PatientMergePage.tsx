/** A-52: merge a duplicate patient record into the one kept, and undo a merge. Hospital admin only. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { patientService } from '@/services/patientService'
import { patientMergeService, type PatientMerge } from '@/services/patientMergeService'
import type { Patient } from '@/types/common'
import { fullName } from '@/lib/patientLabel'

const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'

function detail(err: unknown, fallback: string) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : fallback
}

const label = (table: string) =>
  table === 'patient_allergies_deactivated' ? 'duplicate allergies switched off' : table.replaceAll('_', ' ')

function PatientPicker({ title, hint, value, onPick }: {
  title: string; hint: string; value: Patient | null; onPick: (p: Patient | null) => void
}) {
  const [uhid, setUhid] = useState('')
  const [error, setError] = useState('')
  const find = async () => {
    setError('')
    const rows = await patientService.list(uhid.trim(), { includeInactive: true })
    const match = rows.find(p => p.uhid.toLowerCase() === uhid.trim().toLowerCase())
    if (!match) setError('No patient with this UHID')
    onPick(match ?? null)
  }
  return (
    <div className="space-y-1 rounded-lg border border-gray-200 p-3">
      <h3 className="text-sm font-semibold text-gray-700">{title}</h3>
      <p className="text-xs text-gray-500">{hint}</p>
      <div className="flex gap-2">
        <input aria-label={`${title} UHID`} placeholder="UHID" value={uhid} onChange={e => setUhid(e.target.value)} className={inputCls} />
        <button type="button" disabled={!uhid.trim()} onClick={find} className="rounded border px-2 py-1 text-sm disabled:opacity-50">Find</button>
      </div>
      {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
      {value && (
        <p className="text-sm">
          <strong>{fullName(value)}</strong> · {value.uhid}{value.phone ? ` · ${value.phone}` : ''}
          {!value.is_active && <span className="ml-2 text-xs text-red-700">inactive</span>}
        </p>
      )}
    </div>
  )
}

function UndoButton({ merge, onDone }: { merge: PatientMerge; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const undo = useMutation({ mutationFn: () => patientMergeService.undo(merge.id, reason.trim()), onSuccess: onDone })
  if (!open) return <button type="button" className="text-xs text-red-700 underline" onClick={() => setOpen(true)}>Undo</button>
  return (
    <span className="flex items-center gap-1">
      <input aria-label="Reason for undoing" placeholder="Reason" value={reason} onChange={e => setReason(e.target.value)} className={inputCls} />
      <button type="button" disabled={reason.trim().length < 3 || undo.isPending} onClick={() => undo.mutate()}
        className="rounded bg-red-700 px-2 py-1 text-xs text-white disabled:opacity-50">Confirm undo</button>
      {undo.isError && <span role="alert" className="text-xs text-red-700">{detail(undo.error, 'Could not undo')}</span>}
    </span>
  )
}

export default function PatientMergePage() {
  const qc = useQueryClient()
  const [source, setSource] = useState<Patient | null>(null)
  const [target, setTarget] = useState<Patient | null>(null)
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const ready = !!source && !!target && source.id !== target.id
  const { data: preview } = useQuery({
    queryKey: ['patient-merge-preview', source?.id, target?.id],
    queryFn: () => patientMergeService.preview(source!.id, target!.id),
    enabled: ready,
  })
  const { data: merges = [] } = useQuery({ queryKey: ['patient-merges'], queryFn: patientMergeService.list })
  const refresh = () => qc.invalidateQueries({ queryKey: ['patient-merges'] })
  const merge = useMutation({
    mutationFn: () => patientMergeService.merge({ source_patient_id: source!.id, target_patient_id: target!.id, reason: reason.trim() }),
    onSuccess: () => { setSource(null); setTarget(null); setReason(''); setConfirmed(false); refresh() },
  })
  return (
    <div className="max-w-4xl space-y-6 p-6">
      <div>
        <h1 className="text-2xl font-semibold text-gray-900">Merge duplicate patients</h1>
        <p className="text-sm text-gray-500">
          Everything on the duplicate (visits, bills, prescriptions, allergies, documents) moves to the record kept.
          The duplicate&apos;s UHID keeps finding the kept record. An admin can undo a merge.
        </p>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <PatientPicker title="Duplicate" hint="This record becomes inactive." value={source} onPick={p => { setSource(p); setConfirmed(false) }} />
        <PatientPicker title="Keep" hint="This record stays; its details are not changed." value={target} onPick={p => { setTarget(p); setConfirmed(false) }} />
      </div>
      {source && target && source.id === target.id && <p role="alert" className="text-sm text-red-700">Choose two different patients.</p>}
      {ready && preview && (
        <section aria-label="Merge preview" className="space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">
          <p>Moves from <strong>{preview.source_uhid}</strong> to <strong>{preview.target_uhid}</strong>:</p>
          {Object.keys(preview.counts).length === 0 ? <p>No records to move.</p> : (
            <ul className="list-disc pl-5">
              {Object.entries(preview.counts).map(([t, n]) => <li key={t}>{n} {label(t)}</li>)}
            </ul>
          )}
          <input aria-label="Reason for merging" placeholder="Reason (e.g. same person registered twice)" value={reason}
            onChange={e => setReason(e.target.value)} className={`${inputCls} w-full`} />
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
            I checked these are the same person.
          </label>
          <button type="button" disabled={!confirmed || reason.trim().length < 3 || merge.isPending} onClick={() => merge.mutate()}
            className="rounded bg-red-700 px-3 py-1.5 text-white disabled:opacity-50">Merge</button>
          {merge.isError && <p role="alert" className="text-red-700">{detail(merge.error, 'Could not merge')}</p>}
        </section>
      )}
      <section aria-label="Past merges" className="rounded-xl border border-gray-200 bg-white">
        <h2 className="border-b border-gray-100 bg-gray-50 px-4 py-3 text-sm font-semibold text-gray-700">Past merges</h2>
        {merges.length === 0 ? <p className="px-4 py-3 text-sm text-gray-400">No merges yet.</p> : (
          <ul className="divide-y divide-gray-100 text-sm">
            {merges.map(m => (
              <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
                <span>
                  {m.source_uhid} → {m.target_uhid} · {new Date(m.merged_at).toLocaleString('en-IN')} · {m.reason}
                  {m.status === 'UNDONE' && <span className="ml-2 rounded-full bg-gray-100 px-2 py-0.5 text-xs">Undone: {m.undo_reason}</span>}
                </span>
                {m.status === 'MERGED' && <UndoButton merge={m} onDone={refresh} />}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}
