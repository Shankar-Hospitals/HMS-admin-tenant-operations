/** HMS-R047: money patients paid while booking that no bill took. Nothing is shown when there is none. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import ListState from '@/components/shared/ListState'
import { useHasRole } from '@/lib/roles'
import { billingService, type OnlinePaymentToReturn } from '@/services/clinicalService'
import { REFUND_ROLES, refusal, rupees } from './money'

const KEY = ['billing-home', 'online-payments']
const when = (value: string) => new Date(value).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })

function Row({ row }: { row: OnlinePaymentToReturn }) {
  const qc = useQueryClient()
  const [asking, setAsking] = useState<'online' | 'by_hand' | null>(null)
  const done = useMutation({
    mutationFn: (note: string) => asking === 'online' ? billingService.returnOnlinePayment(row.id) : billingService.onlinePaymentReturnedByHand(row.id, note),
    onSuccess: () => { setAsking(null); void qc.invalidateQueries({ queryKey: KEY }) },
  })
  const ask = (how: 'online' | 'by_hand') => { done.reset(); setAsking(how) }
  const shared = { pending: done.isPending, error: done.error ? refusal(done.error, 'This was not saved.') : undefined,
    onConfirm: (note: string) => done.mutate(note), onClose: () => setAsking(null) }
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
      <div className="min-w-0">
        <p><strong className="mr-1">{row.patient_name}</strong>{row.uhid && <span className="mr-2 text-xs text-gray-600">{row.uhid}</span>}{rupees(row.to_return)}</p>
        <p className="text-xs text-gray-600">{row.doctor_name}, {when(row.slot_time)}. {row.no_show ? 'The patient did not come: return it or keep it, as the hospital decides.' : `To return: ${row.reason}.`}</p>
        {row.failure && <p className="text-xs font-medium text-red-700">Not returned. {row.failure}</p>}
      </div>
      <span className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => ask('online')} className="rounded bg-primary px-3 py-1 text-xs text-white">{row.failure ? 'Send again' : 'Return online'}</button>
        <button type="button" onClick={() => ask('by_hand')} className="rounded border border-gray-300 px-3 py-1 text-xs text-gray-700">Returned another way</button>
      </span>
      {asking === 'online' && (
        <ConfirmDialog title={`Return ${rupees(row.to_return)} to ${row.patient_name}?`} confirmLabel="Return money" {...shared}>
          It goes back through Razorpay to the card or account it came from.
        </ConfirmDialog>
      )}
      {asking === 'by_hand' && (
        <ConfirmDialog title={`${rupees(row.to_return)} was returned another way`} confirmLabel="Save" askReason="How was it returned?" {...shared}>
          Look in Razorpay first. HMS will not send this money again.
        </ConfirmDialog>
      )}
    </li>
  )
}

export default function OnlinePaymentsToReturn() {
  const allowed = useHasRole(...REFUND_ROLES)
  const list = useQuery({ queryKey: KEY, queryFn: billingService.onlinePaymentsToReturn, enabled: allowed, refetchInterval: 60_000 })
  const rows = list.data ?? []
  if (!allowed || (rows.length === 0 && !list.isError)) return null
  return (
    <section aria-label="Online payments to return" className="rounded-xl border border-gray-200 bg-white">
      <div className="border-b border-gray-100 bg-gray-50 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-700">Online payments to return ({rows.length})</h2>
        <p className="text-xs text-gray-600">Paid while booking, and on no bill.</p>
      </div>
      <ListState list={list} isEmpty={rows.length === 0} empty={null}>
        <ul className="divide-y divide-gray-100 text-sm">{rows.map(row => <Row key={row.id} row={row} />)}</ul>
      </ListState>
    </section>
  )
}
