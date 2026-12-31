/** HMS-R042: every payment taken on a bill and every credit note given on it. */
import { useQuery } from '@tanstack/react-query'
import { billingService } from '@/services/clinicalService'
import type { Invoice } from '@/types/common'
import ListState from '@/components/shared/ListState'
import { methodLabel, rupees } from './money'

const when = (at?: string | null) => (at ? new Date(at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '')

export default function BillHistory({ invoice }: { invoice: Invoice }) {
  const list = useQuery({
    queryKey: ['billing', 'history', invoice.id],
    queryFn: async () => {
      const [payments, notes] = await Promise.all([billingService.payments(invoice.id), billingService.creditNotes(invoice.id)])
      return { payments, notes }
    },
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
              <span>{methodLabel(p.payment_method)}{p.gateway && ', online'}<span className="block text-xs text-gray-600">{[when(p.paid_at), p.transaction_reference].filter(Boolean).join(' · ')}</span></span>
              <span className="font-medium">{rupees(p.amount)}</span>
            </li>
          ))}
          {notes.map(n => (
            <li key={n.id} className="flex justify-between gap-3 py-2">
              <span>Returned, {methodLabel(n.refund_method)}<span className="block text-xs text-gray-600">{[when(n.created_at), n.credit_note_number, n.reason].filter(Boolean).join(' · ')}</span></span>
              <span className="font-medium text-red-700">-{rupees(n.refund_amount ?? n.total)}</span>
            </li>
          ))}
        </ul>
      </ListState>
    </section>
  )
}
