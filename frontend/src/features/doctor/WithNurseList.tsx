/** HMS-R045: the doctor's patients who are still with the nurse; one who cannot wait is sent on without vitals. */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { SkipVitalsDialog } from '@/components/shared/SkipVitals'
import { useMaySkipVitals } from '@/hooks/useMaySkipVitals'
import PriorityBadge from '@/components/shared/PriorityBadge'
import { PatientIdentityLine } from '@/components/shared/PatientHeader'
import { visitService } from '@/services/visitService'
import type { Visit } from '@/types/common'

export default function WithNurseList({ alreadyHere }: { alreadyHere: Visit[] }) {
  const [open, setOpen] = useState(false)
  const [skipping, setSkipping] = useState<Visit | null>(null)
  const maySkip = useMaySkipVitals()
  const { data = [] } = useQuery({
    queryKey: ['visits', 'with-nurse'],
    queryFn: () => visitService.list({ status: 'WAITING_FOR_NURSE,IN_PRE_VITAL' }),
    refetchInterval: 30_000,
  })
  // The doctor's own list is live and this one is not: a patient who has just arrived there is not shown twice.
  const waiting = data.filter(v => !alreadyHere.some(other => other.id === v.id))
  if (waiting.length === 0) return null
  return (
    <section aria-label="With the nurse" className="bg-white rounded-xl border border-gray-200 overflow-hidden text-sm">
      <button type="button" aria-expanded={open} onClick={() => setOpen(o => !o)}
        className="w-full px-4 py-3 flex items-center justify-between text-left font-semibold text-gray-700 hover:bg-gray-50">
        With the nurse
        <span className="text-xs bg-gray-100 text-gray-700 px-2 py-0.5 rounded-full font-medium">{waiting.length}</span>
      </button>
      {open && (
        <div className="border-t border-gray-100 divide-y divide-gray-100">
          {waiting.map(v => (
            <div key={v.id} className="px-4 py-3">
              <div className="flex items-center gap-2 flex-wrap">
                {v.token_no && <span className="text-xs font-bold text-gray-500 bg-gray-100 px-1.5 py-0.5 rounded">#{v.token_no}</span>}
                <span className="font-medium text-gray-900">{v.patient_name}</span>
                <PriorityBadge priority={v.priority} />
              </div>
              <PatientIdentityLine patient={v} />
              <p className="text-xs text-gray-600 mt-0.5">{v.status === 'IN_PRE_VITAL' ? 'Vitals being taken' : 'Waiting for the nurse'}</p>
              {maySkip && (
                <button type="button" onClick={() => setSkipping(v)}
                  className="mt-2 w-full border border-gray-300 text-gray-700 px-3 py-1.5 rounded-lg text-xs font-medium hover:bg-gray-50">
                  See without vitals
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {skipping && <SkipVitalsDialog visit={skipping} onClose={() => setSkipping(null)} />}
    </section>
  )
}
