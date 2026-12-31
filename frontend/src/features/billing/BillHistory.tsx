/** HMS-R042: every payment taken on a bill and every credit note given on it. HMS-R044: how an online refund went. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { billingService, type RefundPart } from '@/services/clinicalService'
import type { Invoice } from '@/types/common'
import ListState from '@/components/shared/ListState'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import { useHasRole } from '@/lib/roles'
import { ACCOUNT_LABELS, methodLabel, REFUND_ROLES, refusal, rupees } from './money'

const when = (at?: string | null) => (at ? new Date(at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '')

export default function BillHistory({ invoice }: { invoice: Invoice }) {
  const list = useQuery({
    queryKey: ['billing', 'history', invoice.id],
    queryFn: async () => {
      const [payments, notes] = await Promise.all([billingService.payments(invoice.id), billingService.creditNotes(invoice.id)])
      return { payments, notes }
    },
    refetchInterval: ({ state }) => (state.data?.notes.some(n => n.refunds?.some(r => r.status === 'pending')) ? 5_000 : false),
  })
  const { payments = [], notes = [] } = list.data ?? {}
  if (list.data && !payments.length && !notes.length) return null
  return (
    <section className="space-y-2 rounded-xl border border-gray-200 bg-white p-5 text-sm">
      <h2 className="font-semibold text-gray-900">Payments and refunds</h2>
      <ListState list={list} isEmpty={!list.data} empty={null}>
        <ul className="divide-y divide-gray-100">
          {payments.map(p => (
            <li key={p.id} className="flex justify-between gap-3 py-2">
              <span>{methodLabel(p.payment_method)}{p.gateway && `, online${p.account && p.account !== 'hospital' ? ` to the ${ACCOUNT_LABELS[p.account].toLowerCase()} account` : ''}`}<span className="block text-xs text-gray-600">{[when(p.paid_at), p.transaction_reference].filter(Boolean).join(' · ')}</span></span>
              <span className="font-medium">{rupees(p.amount)}</span>
            </li>
          ))}
          {notes.map(n => (
            <li key={n.id} className="py-2">
              <div className="flex justify-between gap-3">
              <span>Returned, {methodLabel(n.refund_method)}<span className="block text-xs text-gray-600">{[when(n.created_at), n.credit_note_number, n.reason].filter(Boolean).join(' · ')}</span></span>
              <span className="font-medium text-red-700">-{rupees(n.refund_amount ?? n.total)}</span>
              </div>
              {n.refunds?.map(r => <RefundState key={r.id} refund={r} />)}
            </li>
          ))}
        </ul>
      </ListState>
    </section>
  )
}

function RefundState({ refund }: { refund: RefundPart }) {
  const qc = useQueryClient()
  const billing = useHasRole(...REFUND_ROLES)
  const [byHand, setByHand] = useState(false)
  const refresh = () => qc.invalidateQueries({ queryKey: ['billing'] })
  const retry = useMutation({ mutationFn: () => billingService.retryRefund(refund.id), onSettled: refresh })
  const done = useMutation({ mutationFn: (note: string) => billingService.refundReturnedByHand(refund.id, note), onSuccess: () => { setByHand(false); refresh() } })
  if (refund.status === 'pending') return <p className="mt-1 text-xs text-amber-900">{rupees(refund.amount)} is on its way back through Razorpay.</p>
  if (refund.status !== 'failed') return null
  const button = 'rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 disabled:opacity-50'
  return (
    <div className="mt-2 space-y-2 rounded-lg border border-red-200 bg-red-50 p-3">
      <p className="text-red-800">{rupees(refund.amount)} was not returned. {refund.failure}</p>
      {billing && (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={button} disabled={retry.isPending} onClick={() => retry.mutate()}>Send again</button>
          <button type="button" className={button} onClick={() => setByHand(true)}>Returned another way</button>
        </div>
      )}
      {retry.error && <p role="alert" className="text-red-800">{refusal(retry.error, 'The refund was not sent again.')}</p>}
      {byHand && (
        <ConfirmDialog title={`${rupees(refund.amount)} was returned another way`} confirmLabel="Save" askReason="How was it returned?" pending={done.isPending}
          error={done.error ? refusal(done.error, 'This was not saved.') : undefined} onConfirm={note => done.mutate(note)} onClose={() => setByHand(false)}>
          Look in Razorpay first. HMS will not send this money again.
        </ConfirmDialog>
      )}
    </div>
  )
}
