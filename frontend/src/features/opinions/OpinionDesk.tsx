/** A-64: reception. Specialist fees to bill, refunds due, and patients advised to book a visit with the specialist. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useWebSocket } from '@/hooks/useWebSocket'
import { opinionService, type OpinionDeskItem } from '@/services/opinionService'
import { errorText, useRefreshOpinions } from './opinionHelpers'
import { ReasonAction, UrgentBadge } from './shared'

const rupees = (value: string | number) => `₹${Number(value).toFixed(2)}`

function ToBill({ item, onBilled }: { item: OpinionDeskItem; onBilled: (message: string) => void }) {
  const refresh = useRefreshOpinions()
  const qc = useQueryClient()
  const bill = useMutation({
    mutationFn: () => opinionService.bill(item.id),
    onSuccess: done => {
      qc.invalidateQueries({ queryKey: ['billing'] })
      onBilled(`${rupees(item.fee)} was added to ${item.patient_name}'s bill.${done.status === 'SEE_PATIENT' ? ` Token ${done.token_no} for Dr. ${item.doctor_name}.` : ''}`)
    },
    onSettled: refresh,
  })
  const decline = useMutation({ mutationFn: (reason: string) => opinionService.patientDeclines(item.id, reason), onSettled: refresh })
  const error = bill.error ?? decline.error
  return (
    <span className="flex flex-wrap items-center gap-2">
      <button type="button" disabled={bill.isPending} onClick={() => bill.mutate()} className="rounded bg-primary px-3 py-1 text-xs text-white disabled:opacity-50">
        {item.status === 'SEE_PATIENT' && !item.token_no ? 'Add to bill and give token' : 'Add to bill'}
      </button>
      {item.status === 'SEE_PATIENT' && <ReasonAction label="Patient declines" confirm="Confirm decline" pending={decline.isPending} onSubmit={r => decline.mutate(r)} />}
      {error && <span role="alert" className="text-xs text-red-700">{errorText(error, 'Could not update')}</span>}
    </span>
  )
}

export default function OpinionDesk({ visitId }: { visitId?: string }) {
  const refresh = useRefreshOpinions()
  const [message, setMessage] = useState<string | null>(null)
  const { data = [] } = useQuery({ queryKey: ['opinions', 'reception'], queryFn: opinionService.reception, refetchInterval: 60_000 })
  useWebSocket('visit:update', refresh)
  const rows = visitId ? data.filter(i => i.visit_id === visitId) : data
  if (rows.length === 0 && !message) return null
  return (
    <section aria-label="Specialist opinions" className="rounded-xl border border-gray-200 bg-white">
      <div className="border-b border-gray-100 bg-gray-50 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-700">Specialist opinions ({rows.length})</h2>
        <p className="text-xs text-gray-500">Add the fee only if the patient agrees to be seen.</p>
      </div>
      {message && <p role="status" className="px-4 py-2 text-sm text-emerald-800">{message}</p>}
      <ul className="divide-y divide-gray-100 text-sm">
        {rows.map(item => (
          <li key={`${item.id}-${item.kind}`} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
            <span className="flex flex-wrap items-center gap-2">
              <strong>{item.patient_name}</strong><span className="text-xs text-gray-500">{item.uhid}</span>
              <span>
                {item.kind === 'to_bill' && `${item.status === 'SEE_PATIENT' ? 'To be seen by' : 'Reports reviewed by'} Dr. ${item.doctor_name} · ${rupees(item.fee)}`}
                {item.kind === 'refund_due' && `Opinion from Dr. ${item.doctor_name} was cancelled after billing. Refund ${rupees(item.fee)} with a credit note.`}
                {item.kind === 'advised_visit' && `Advised to see Dr. ${item.doctor_name}${item.department_name ? ` (${item.department_name})` : ''}. If the patient wants this, issue a walk-in token or book an appointment.`}
              </span>
              {item.kind === 'to_bill' && item.token_no && <span className="font-semibold">Token {item.token_no}</span>}
              {item.kind === 'to_bill' && <UrgentBadge urgency={item.urgency} />}
            </span>
            {item.kind === 'to_bill' && <ToBill item={item} onBilled={setMessage} />}
          </li>
        ))}
      </ul>
    </section>
  )
}
