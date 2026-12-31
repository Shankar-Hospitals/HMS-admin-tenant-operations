/** HMS-R042: discount, cancel and return of money on one bill, each with a reason. The server applies the limits. */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { billingService, type BillPayment, type CreditNote } from '@/services/clinicalService'
import { tariffService } from '@/services/tariffService'
import type { Invoice } from '@/types/common'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import { useAuthStore } from '@/features/auth/authStore'
import { hasRole, rolesOf, useHasRole } from '@/lib/roles'
import { methodLabel, noAnswer, paise, REFUND_ROLES, refusal, rupees } from './money'

const field = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm font-normal'
const OPEN = ['draft', 'pending', 'partially_paid']

interface ActionProps { invoice: Invoice; onClose: () => void; onDone: (message: string) => void }

export default function BillActions({ invoice, onChanged }: { invoice: Invoice; onChanged: () => void | Promise<void> }) {
  const [open, setOpen] = useState<'discount' | 'cancel' | 'return' | null>(null)
  const [message, setMessage] = useState('')
  const billing = useHasRole(...REFUND_ROLES)
  const { data: waiting = [] } = useQuery({
    queryKey: ['billing', 'requests', invoice.id],
    queryFn: () => billingService.listApprovals('PENDING', invoice.id),
  })

  const isOpen = OPEN.includes(invoice.status)
  const paid = paise(invoice.paid_amount)
  const canDiscount = isOpen && !invoice.source?.startsWith('pharmacy') && !waiting.some(r => r.kind === 'DISCOUNT')
  const canCancel = billing && isOpen && paid === 0 && !waiting.some(r => r.kind === 'CANCELLATION')
  const canReturn = billing && (invoice.status === 'paid' || invoice.status === 'partially_paid') && paid > paise(invoice.refunded_amount)
  const toReturn = Number(invoice.refund_due ?? 0)

  const props: ActionProps = {
    invoice,
    // Also after a refusal: the bill may have changed meanwhile.
    onClose: () => { setOpen(null); void onChanged() },
    onDone: text => { setMessage(text); setOpen(null); void onChanged() },
  }
  const button = 'rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50'
  return (
    <section aria-label="Changes to this bill" className="space-y-3">
      {message && <p role="status" className="rounded-lg border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-800">{message}</p>}
      {toReturn > 0 && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          {rupees(toReturn)} is to be returned: the patient was moved to a doctor with a lower fee.{!billing && ' The billing desk returns it.'}
        </p>
      )}
      {waiting.map(r => (
        <p key={r.id} className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          {r.kind === 'DISCOUNT' ? `A discount of ${rupees(r.amount ?? 0)}` : 'Cancelling this bill'} is waiting for approval. Reason: {r.reason}
          {billing && <> <Link to="/billing/approvals" className="font-medium underline">Billing approvals</Link></>}
        </p>
      ))}
      {(canDiscount || canCancel || canReturn) && (
        <div className="flex flex-wrap gap-3">
          {canDiscount && <button type="button" className={button} onClick={() => { setMessage(''); setOpen('discount') }}>Give a discount</button>}
          {canReturn && <button type="button" className={button} onClick={() => { setMessage(''); setOpen('return') }}>Return money</button>}
          {canCancel && <button type="button" className={`${button} !text-red-700`} onClick={() => { setMessage(''); setOpen('cancel') }}>Cancel bill</button>}
        </div>
      )}
      {open === 'discount' && <DiscountDialog {...props} />}
      {open === 'cancel' && <CancelDialog {...props} />}
      {open === 'return' && <ReturnDialog {...props} />}
    </section>
  )
}

function DiscountDialog({ invoice, onClose, onDone }: ActionProps) {
  const user = useAuthStore(state => state.user)
  const [kind, setKind] = useState<'amount' | 'percent'>('amount')
  const [value, setValue] = useState('')
  const { data: limits } = useQuery({ queryKey: ['billing', 'discount-limits'], queryFn: billingService.discountLimits })
  const mine = limits?.filter(l => rolesOf(user).includes(l.role) && Number(l.max_percent) > 0 && Number(l.max_amount) > 0) ?? []
  const save = useMutation({
    mutationFn: (reason: string) => billingService.requestDiscount(invoice.id, { [kind]: Number(value), reason }),
    onSuccess: request => onDone(request.status === 'APPROVED'
      ? `A discount of ${rupees(request.amount ?? 0)} was given.` : 'The discount is above your limit and waits for approval.'),
  })
  const max = kind === 'percent' ? 100 : Number(invoice.balance)
  const wrong = !(Number(value) > 0 && Number(value) <= max)
  return (
    <ConfirmDialog title="Give a discount" confirmLabel="Give discount" askReason="Why is the discount given?" disabled={wrong || noAnswerTo(save.error)} pending={save.isPending}
      error={save.error ? refusal(save.error, 'The discount was not saved.') : undefined} onConfirm={reason => save.mutate(reason)} onClose={onClose}>
      <div className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <FormField label="Discount in">
            <select value={kind} onChange={e => { setKind(e.target.value as typeof kind); setValue('') }} className={field}>
              <option value="amount">Rupees</option><option value="percent">Percent of the bill</option>
            </select>
          </FormField>
          <FormField label={kind === 'amount' ? 'Discount (₹)' : 'Discount (%)'} error={value !== '' && wrong ? `Enter more than 0, up to ${max}.` : undefined}>
            <input type="number" min="0" step="0.01" inputMode="decimal" data-autofocus value={value} onChange={e => setValue(e.target.value)} className={field} />
          </FormField>
        </div>
        {limits && !hasRole(user, 'hospital_admin') && (
          <p>{mine.length ? `Up to ${mine.map(l => `${Number(l.max_percent)}% and ${rupees(l.max_amount)}`).join(', or ')} on one bill applies at once. More than that waits for approval.`
            : 'Your role has no discount limit, so this waits for approval.'}</p>
        )}
      </div>
    </ConfirmDialog>
  )
}

function CancelDialog({ invoice, onClose, onDone }: ActionProps) {
  const admin = useHasRole('hospital_admin')
  const atOnce = admin || invoice.source === 'pharmacy_dispense'
  const save = useMutation({
    mutationFn: (reason: string) => billingService.cancel(invoice.id, reason),
    onSuccess: done => onDone(done ? 'The bill was cancelled.' : 'A hospital admin has to approve cancelling this bill.'),
  })
  return (
    <ConfirmDialog title="Cancel this bill?" danger confirmLabel={atOnce ? 'Cancel bill' : 'Ask to cancel'} askReason="Why is the bill cancelled?" disabled={noAnswerTo(save.error)} pending={save.isPending}
      error={save.error ? refusal(save.error, 'The bill was not cancelled.') : undefined} onConfirm={reason => save.mutate(reason)} onClose={onClose}>
      {atOnce ? 'A cancelled bill stays on record and cannot be changed or paid.' : 'A hospital admin approves the cancellation. Until then the bill stays open.'}
    </ConfirmDialog>
  )
}

function ReturnDialog({ invoice, onClose, onDone }: ActionProps) {
  const partPaid = invoice.status === 'partially_paid'
  const left = paise(invoice.paid_amount) - paise(invoice.refunded_amount)
  const [part, setPart] = useState(false)
  const [amounts, setAmounts] = useState<Record<string, string>>({})
  const [method, setMethod] = useState('')
  const facts = useQuery({
    queryKey: ['billing', 'return', invoice.id],
    queryFn: async () => {
      const [lines, notes, payments] = await Promise.all([billingService.lines(invoice.id), billingService.creditNotes(invoice.id), billingService.payments(invoice.id)])
      return { lines, notes, payments }
    },
    gcTime: 0,
  })
  const rules = useQuery({ queryKey: ['tariff', 'rules'], queryFn: tariffService.rules })
  const save = useMutation({
    mutationFn: (reason: string) => billingService.returnMoney(invoice.id, {
      reason,
      ...(part && { lines: Object.entries(amounts).filter(([, v]) => Number(v) > 0).map(([invoice_line_id, amount]) => ({ invoice_line_id, amount })) }),
      ...(method && { refund_method: method }),
      expected_refunded: invoice.refunded_amount ?? '0',
    }),
    onSuccess: note => onDone(note.refunds?.length && note.refunds.every(r => r.status === 'pending')
      ? `HMS is sending ${rupees(note.refund_amount ?? note.total)} back online. Payments and refunds below shows when it is done. Credit note ${note.credit_note_number}.`
      : `Return ${rupees(note.refund_amount ?? note.total)} to the patient (${methodLabel(note.refund_method)}). Credit note ${note.credit_note_number}.`),
  })
  const lines = (facts.data?.lines ?? []).map(line => ({ ...line, open: paise(line.total) - credited(facts.data!.notes, line.id) })).filter(line => line.open > 0)
  const wrongLine = (line: typeof lines[number]) => Number(amounts[line.id] || 0) < 0 || paise(amounts[line.id] || 0) > line.open
  const sum = part ? lines.reduce((total, line) => total + paise(amounts[line.id] || 0), 0) : left
  const wrong = !facts.data || sum <= 0 || sum > left || (part && lines.some(wrongLine))
  const online = method === '' && paidOnline(facts.data?.payments)
  return (
    <ConfirmDialog title="Return money" confirmLabel={`Return ${rupees(sum / 100)}`} askReason="Why is the money returned?" disabled={wrong || noAnswerTo(save.error)} pending={save.isPending}
      error={save.error ? refusal(save.error, 'The refund was not saved.') : undefined} onConfirm={reason => save.mutate(reason)} onClose={onClose}>
      <ListState list={facts} isEmpty={!facts.data} empty={null} what="This bill">
        <div className="space-y-3">
          {partPaid ? <p>This bill is part-paid. The {rupees(left / 100)} that was paid is returned and the bill is closed: nothing more is owed on it.</p> : (
            <fieldset className="space-y-2">
              <legend className="mb-1 font-medium text-gray-700">How much?</legend>
              <label className="flex items-center gap-2"><input type="radio" name="how-much" checked={!part} onChange={() => setPart(false)} /> Everything: {rupees(left / 100)}</label>
              <label className="flex items-center gap-2"><input type="radio" name="how-much" checked={part} onChange={() => setPart(true)} /> A part of it</label>
            </fieldset>
          )}
          {part && (
            <ul className="max-h-60 space-y-2 overflow-y-auto">
              {lines.map(line => (
                <li key={line.id}>
                  <FormField label={`${line.description} (up to ${rupees(line.open / 100)})`} labelClassName="mb-1 block text-gray-700" error={wrongLine(line) ? `At most ${rupees(line.open / 100)}.` : undefined}>
                    <input type="number" min="0" step="0.01" inputMode="decimal" placeholder="0.00" value={amounts[line.id] ?? ''} onChange={e => setAmounts(a => ({ ...a, [line.id]: e.target.value }))} className={field} />
                  </FormField>
                </li>
              ))}
            </ul>
          )}
          {part && sum > left && <p className="text-red-700">Only {rupees(left / 100)} can still be returned on this bill.</p>}
          <FormField label="Give it back by">
            <select value={method} onChange={e => setMethod(e.target.value)} className={field}>
              <option value="">The way it was paid</option><option value="cash">Cash</option><option value="upi">UPI</option><option value="card">Card</option>
            </select>
          </FormField>
          <p>{online ? rules.data?.online_refunds === 'automatic' ? 'This was paid online. HMS sends the money back through the account that took it.' : 'This was paid online. HMS records the refund and the credit note; the money itself has to be sent back in Razorpay.' : 'Money given back at the counter is taken from your open cash shift.'}</p>
        </div>
      </ListState>
    </ConfirmDialog>
  )
}

/** After a request without an answer the same window must not send it again. */
const noAnswerTo = (error: unknown) => !!error && noAnswer(error)

const credited = (notes: CreditNote[], lineId: string) =>
  notes.flatMap(note => note.lines).filter(line => line.invoice_line_id === lineId).reduce((total, line) => total + paise(line.total), 0)

const paidOnline = (payments?: BillPayment[]) => !!payments?.length && !!payments[payments.length - 1].gateway
