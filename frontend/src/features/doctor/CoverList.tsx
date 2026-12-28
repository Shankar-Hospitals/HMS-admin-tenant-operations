/** HMS-R003: when a doctor is on leave or unavailable for long, a colleague takes the patient over, and it is recorded.
 *  Asking a colleague for a review is a referral, not a hand-over. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { visitService, type HandOverReason } from '@/services/visitService'

const FIELD = 'w-full border border-gray-300 rounded-lg px-2 py-1.5 text-sm'

function message(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : 'The patient could not be taken over. Try again.'
}

/** Doctor's left column: patients of colleagues in the same department. */
export default function CoverList({ onTaken }: { onTaken: () => void }) {
  const [open, setOpen] = useState(false)
  const [chosen, setChosen] = useState<string | null>(null)
  const [reason, setReason] = useState<HandOverReason | ''>('')
  const [note, setNote] = useState('')
  const qc = useQueryClient()
  const { data: visits = [], isLoading, isError, refetch } = useQuery({
    queryKey: ['visits', 'cover'],
    queryFn: visitService.cover,
    enabled: open,
  })
  const take = useMutation({
    mutationFn: (id: string) => visitService.handOver(id, { reason: reason as HandOverReason, note: note.trim() || undefined }),
    onSuccess: () => {
      setChosen(null)
      setReason('')
      setNote('')
      qc.invalidateQueries({ queryKey: ['visits', 'cover'] })
      onTaken()
    },
  })
  return (
    <section aria-label="Doctor on leave" className="bg-white rounded-xl border border-gray-200 overflow-hidden">
      <button type="button" aria-expanded={open} onClick={() => setOpen(o => !o)}
        className="w-full px-4 py-3 text-left text-sm font-semibold text-gray-700 hover:bg-gray-50">
        Doctor on leave: take over patients
      </button>
      {open && (
        <div className="border-t border-gray-100 divide-y divide-gray-100 text-sm">
          {isLoading && <p className="p-4 text-xs text-gray-600">Loading…</p>}
          {isError && (
            <p role="alert" className="p-4 text-xs text-red-700">
              The list could not be loaded. <button type="button" className="underline" onClick={() => refetch()}>Try again</button>
            </p>
          )}
          {!isLoading && !isError && visits.length === 0 && (
            <p className="p-4 text-xs text-gray-600">No colleague in your department has a waiting patient.</p>
          )}
          {visits.map(v => (
            <div key={v.id} className="px-4 py-3 space-y-1">
              <p className="font-medium text-gray-900">{v.token_no ? `#${v.token_no} ` : ''}{v.patient_name}</p>
              <p className="text-xs text-gray-600">
                {[v.uhid, v.doctor_name && `Dr. ${v.doctor_name}`, v.status === 'IN_CONSULTATION' ? 'in consultation' : 'waiting']
                  .filter(Boolean).join(' · ')}
              </p>
              {chosen === v.id ? (
                <>
                  <select aria-label="Why the doctor cannot see the patient" value={reason}
                    onChange={e => setReason(e.target.value as HandOverReason | '')} className={FIELD}>
                    <option value="">Why can the doctor not see the patient?</option>
                    <option value="ON_LEAVE">Doctor is on leave</option>
                    <option value="UNAVAILABLE">Doctor is unavailable for a long time</option>
                  </select>
                  <input aria-label="Note" value={note} maxLength={500} onChange={e => setNote(e.target.value)}
                    placeholder="Note (optional)" className={FIELD} />
                  {take.isError && <p role="alert" className="text-xs text-red-700">{message(take.error)}</p>}
                  <button type="button" disabled={!reason || take.isPending} onClick={() => take.mutate(v.id)}
                    className="w-full bg-primary text-white px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-60">
                    {take.isPending ? 'Taking over…' : 'Confirm take over'}
                  </button>
                </>
              ) : (
                <button type="button" onClick={() => { take.reset(); setReason(''); setNote(''); setChosen(v.id) }}
                  className="w-full border border-gray-300 text-gray-700 px-3 py-1.5 rounded-lg text-xs font-medium hover:bg-gray-50">
                  Take over
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
