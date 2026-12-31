/** HMS-R045: a doctor or a senior nurse sends a patient to the doctor without pre-vitals, with a reason on record. */
import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import ConfirmDialog from './ConfirmDialog'
import { serverMessage } from '@/lib/serverMessage'
import { vitalsService } from '@/services/visitService'
import { SKIP_REASONS, type SkipReason, type Visit } from '@/types/common'

const FIELD = 'mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 font-normal'

export function SkipVitalsDialog({ visit, onDone, onClose }: { visit: Visit; onDone?: () => void; onClose: () => void }) {
  const qc = useQueryClient()
  const [reason, setReason] = useState<SkipReason | ''>('')
  const [note, setNote] = useState('')
  const skip = useMutation({
    mutationFn: vitalsService.skip,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['visits'] })
      onDone?.()
      onClose()
    },
  })
  return (
    <ConfirmDialog title={`Send ${visit.patient_name ?? 'the patient'} to the doctor without vitals?`} confirmLabel="Send without vitals"
      disabled={!reason || (reason === 'OTHER' && note.trim().length < 3)} pending={skip.isPending} onClose={onClose}
      error={skip.isError ? serverMessage(skip.error, 'The patient was not sent on. Try again.') : undefined}
      onConfirm={() => { if (reason) skip.mutate({ visitId: visit.id, reason, note: note.trim() || undefined }) }}>
      <div className="space-y-3">
        <p>Your name and the reason are recorded, and the chart says that no vitals were taken. They can still be taken later.</p>
        <label className="block font-medium text-gray-700">Reason
          <select data-autofocus value={reason} onChange={e => setReason(e.target.value as SkipReason | '')} className={FIELD}>
            <option value="">Choose the reason</option>
            {Object.entries(SKIP_REASONS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="block font-medium text-gray-700">{reason === 'OTHER' ? 'What is the reason?' : 'Note (optional)'}
          <input value={note} maxLength={500} onChange={e => setNote(e.target.value)} className={FIELD} />
        </label>
      </div>
    </ConfirmDialog>
  )
}

/** On the chart. `taken`: the vitals on screen are complete, so they came afterwards. */
export function VitalsSkippedNotice({ skip, taken = false }: { skip?: Visit['vitals_skip']; taken?: boolean }) {
  if (!skip) return null
  const later = taken || skip.taken_later
  const who = `${skip.by_name ?? 'A colleague'} sent the patient on without vitals at ${new Date(skip.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
  return (
    <div role="status" className={`rounded-xl border px-4 py-3 text-sm ${later ? 'border-gray-200 bg-gray-50 text-gray-700' : 'border-amber-300 bg-amber-50 text-amber-900'}`}>
      <p className="font-semibold">{later ? 'Vitals were taken later' : 'Vitals not taken'}</p>
      <p>{who}: {SKIP_REASONS[skip.reason].toLowerCase()}{skip.note ? `. ${skip.note}` : ''}</p>
      {!later && <p>No nurse has asked about allergies in this visit. Check before you prescribe.</p>}
    </div>
  )
}

export function NoVitalsBadge({ skip }: { skip?: Visit['vitals_skip'] }) {
  if (!skip || skip.taken_later) return null
  return <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs font-semibold text-amber-900">No vitals</span>
}
