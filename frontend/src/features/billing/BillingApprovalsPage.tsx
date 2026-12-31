/**
 * Billing approvals (A-15): discounts above a user's limit and bill cancellations wait here for an approver.
 * The server decides who may approve (not the requester; a discount within the approver's own limit; a
 * cancellation by a hospital admin) and returns the reason when it refuses.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { billingService, type BillingApprovalRequest } from '@/services/clinicalService'
import ListState from '@/components/shared/ListState'
import PageHeader from '@/components/shared/PageHeader'
import { useAuthStore } from '@/features/auth/authStore'
import { identityText } from '@/lib/patientLabel'
import { roleNames, useHasRole } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { rupees } from './money'

export default function BillingApprovalsPage() {
  const qc = useQueryClient()
  const me = useAuthStore(state => state.user?.id)
  const admin = useHasRole('hospital_admin')
  const [notes, setNotes] = useState<Record<string, string>>({})
  const list = useQuery({
    queryKey: ['billing', 'approvals'],
    queryFn: () => billingService.listApprovals('PENDING'),
  })
  const { data: requests = [] } = list
  const decision = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      billingService.decideApproval(id, approve, notes[id] || undefined),
    onSettled: () => qc.invalidateQueries({ queryKey: ['billing'] }),
  })
  /** Who has to decide instead, or nothing when this user may. */
  const notMine = (r: BillingApprovalRequest) =>
    me && r.requested_by === me ? 'You asked for this, so someone else decides.'
      : r.kind === 'CANCELLATION' && !admin ? 'A hospital admin decides on cancelling a bill.' : null

  const describe = (r: BillingApprovalRequest) =>
    r.kind === 'DISCOUNT' ? `Discount ${rupees(r.amount ?? 0)} (${r.percent ?? '–'}% of the bill in total)` : 'Cancel bill'

  return (
    <div className="p-6 max-w-4xl space-y-4">
      <PageHeader title="Billing approvals" />
      {decision.isError && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {serverMessage(decision.error, 'Could not save the decision.')}
        </div>
      )}
      <ListState list={list} isEmpty={requests.length === 0} empty={<p className="text-sm text-gray-500">No requests are waiting.</p>}>
        <ul className="divide-y rounded-xl border border-gray-200 bg-white">
          {requests.map(r => (
            <li key={r.id} className="space-y-2 p-4">
              <div className="flex items-center justify-between">
                <span className="font-medium text-gray-900">{describe(r)}</span>
                <span className="text-xs text-gray-500">
                  {roleNames([r.requested_role])} · {new Date(r.requested_at).toLocaleString()}
                </span>
              </div>
              {r.patient_name && (
                <p className="text-sm text-gray-700">
                  {r.patient_name} <span className="text-gray-600">{identityText(r)}</span> · bill of {rupees(r.bill_total ?? 0)}{' '}
                  <Link to={`/billing?visitId=${r.visit_id}&invoiceId=${r.invoice_id}`} className="font-medium text-primary hover:underline">Open the bill</Link>
                </p>
              )}
              <p className="text-sm text-gray-600">Reason: {r.reason}</p>
              {notMine(r) ? <p className="text-sm text-gray-600">{notMine(r)}</p> : <div className="flex gap-2">
                <input
                  aria-label="Decision note"
                  placeholder="Note (optional)"
                  value={notes[r.id] ?? ''}
                  onChange={e => setNotes(n => ({ ...n, [r.id]: e.target.value }))}
                  className="flex-1 rounded-lg border border-gray-300 px-3 py-1.5 text-sm"
                />
                <button onClick={() => decision.mutate({ id: r.id, approve: true })} disabled={decision.isPending}
                  className="rounded-lg bg-green-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">Approve</button>
                <button onClick={() => decision.mutate({ id: r.id, approve: false })} disabled={decision.isPending}
                  className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 disabled:opacity-50">Reject</button>
              </div>}
            </li>
          ))}
        </ul>
      </ListState>
    </div>
  )
}
