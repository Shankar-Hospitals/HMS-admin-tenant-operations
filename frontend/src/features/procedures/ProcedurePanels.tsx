/** A-29: minor procedure panels — doctor ordering, reception billing, nurse queue. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { procedureService, type ProcedureOrder } from '@/services/procedureService'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import { useWebSocket } from '@/hooks/useWebSocket'
import ListState from '@/components/shared/ListState'

const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'
const rupees = (v: string | number | null | undefined) => `₹${Number(v ?? 0).toFixed(2)}`

function detail(err: unknown, fallback: string) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : fallback
}

export function ProcedureBadges({ order }: { order: ProcedureOrder }) {
  const billing = order.billing_status === 'BILLED' ? (order.paid ? 'Paid' : 'Billed, not paid')
    : order.billing_status === 'DECLINED' ? 'Declined by patient' : 'Not billed'
  const billingCls = order.billing_status === 'BILLED' && order.paid ? 'bg-emerald-100 text-emerald-800'
    : order.billing_status === 'DECLINED' ? 'bg-gray-100 text-gray-700' : 'bg-amber-100 text-amber-800'
  const statusCls = order.status === 'DONE' ? 'bg-emerald-100 text-emerald-800'
    : order.status === 'CANCELLED' ? 'bg-red-100 text-red-800' : 'bg-blue-100 text-blue-800'
  return (
    <span className="flex flex-wrap gap-1">
      <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${statusCls}`}>
        {order.status.charAt(0) + order.status.slice(1).toLowerCase()}
      </span>
      {order.status !== 'CANCELLED' || order.billing_status === 'DECLINED'
        ? <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${billingCls}`}>{billing}</span> : null}
      {order.urgent && <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-semibold text-red-800">Urgent</span>}
    </span>
  )
}

export function ReasonAction({ label, confirm, onSubmit, pending }: {
  label: string; confirm: string; onSubmit: (reason: string) => void; pending: boolean
}) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  if (!open) return <button type="button" className="text-xs text-red-700 underline" onClick={() => setOpen(true)}>{label}</button>
  return (
    <span className="flex items-center gap-1">
      <input aria-label={`Reason: ${label}`} placeholder="Reason" value={reason} onChange={e => setReason(e.target.value)} className={inputCls} />
      <button type="button" disabled={reason.trim().length < 3 || pending} onClick={() => onSubmit(reason.trim())}
        className="rounded bg-red-700 px-2 py-1 text-xs text-white disabled:opacity-50">{confirm}</button>
      <button type="button" className="text-xs underline" onClick={() => setOpen(false)}>Back</button>
    </span>
  )
}

function useRefresh() {
  const qc = useQueryClient()
  return () => {
    qc.invalidateQueries({ queryKey: ['procedures'] })
    qc.invalidateQueries({ queryKey: ['billing'] })
  }
}

/** Doctor, in the consultation: order a procedure from the tariff and see where each order stands. */
export function ProcedureOrderPanel({ visitId }: { visitId: string }) {
  const refresh = useRefresh()
  const [serviceId, setServiceId] = useState('')
  const [qty, setQty] = useState('1')
  const [notes, setNotes] = useState('')
  const { data: options = [] } = useQuery({ queryKey: ['procedures', 'options', visitId], queryFn: () => procedureService.options(visitId) })
  const { data: orders = [] } = useQuery({ queryKey: ['procedures', 'visit', visitId], queryFn: () => procedureService.forVisit(visitId) })
  const order = useMutation({
    mutationFn: () => procedureService.order({ visit_id: visitId, service_id: serviceId, qty: Number(qty), notes: notes.trim() || undefined }),
    onSuccess: () => { setServiceId(''); setQty('1'); setNotes(''); refresh() },
  })
  const cancel = useMutation({ mutationFn: ({ id, reason }: { id: string; reason: string }) => procedureService.cancel(id, reason), onSuccess: refresh })
  const qtyOk = Number(qty) > 0 && Number(qty) <= 100
  return (
    <section aria-label="Procedures" className="space-y-3 rounded-xl border border-gray-200 bg-white p-4">
      <div>
        <h2 className="text-sm font-semibold text-gray-700">Procedures</h2>
        <p className="text-xs text-gray-500">Ordering adds no charge. The patient pays at reception if they go ahead.</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Procedure" value={serviceId} onChange={e => setServiceId(e.target.value)} className={inputCls}>
          <option value="">Choose a procedure</option>
          {options.map(o => (
            <option key={o.service_id} value={o.service_id} disabled={o.price == null}>
              {o.name}{o.price == null ? ' (no price set)' : ` · ${rupees(o.price)}`}
            </option>
          ))}
        </select>
        <input aria-label="Quantity" type="number" min={1} max={100} value={qty} onChange={e => setQty(e.target.value)} className={`${inputCls} w-20`} />
        <input aria-label="Procedure notes" placeholder="Site, notes" value={notes} onChange={e => setNotes(e.target.value)} className={inputCls} />
        <button type="button" disabled={!serviceId || !qtyOk || order.isPending} onClick={() => order.mutate()}
          className="rounded bg-primary px-3 py-1 text-sm text-white disabled:opacity-50">Order</button>
      </div>
      {order.isError && <p role="alert" className="text-sm text-red-700">{detail(order.error, 'Could not order the procedure')}</p>}
      {cancel.isError && <p role="alert" className="text-sm text-red-700">{detail(cancel.error, 'Could not cancel')}</p>}
      {orders.length > 0 && (
        <ul className="divide-y divide-gray-100 text-sm">
          {orders.map(o => (
            <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>{o.service_name} × {Number(o.qty)} · {rupees(o.unit_price)}</span>
              <span className="flex items-center gap-2">
                <ProcedureBadges order={o} />
                {o.status === 'ORDERED' && o.billing_status === 'UNBILLED' && (
                  <ReasonAction label="Cancel" confirm="Confirm cancel" pending={cancel.isPending}
                    onSubmit={reason => cancel.mutate({ id: o.id, reason })} />
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function BillActions({ order, onChanged }: { order: ProcedureOrder; onChanged: () => void }) {
  const bill = useMutation({ mutationFn: () => procedureService.bill(order.id), onSuccess: onChanged })
  const decline = useMutation({ mutationFn: (reason: string) => procedureService.decline(order.id, reason), onSuccess: onChanged })
  const error = bill.error ?? decline.error
  return (
    <span className="flex flex-wrap items-center gap-2">
      <button type="button" disabled={bill.isPending} onClick={() => bill.mutate()}
        className="rounded bg-primary px-3 py-1 text-xs text-white disabled:opacity-50">Add to bill</button>
      {order.status === 'ORDERED' && (
        <ReasonAction label="Patient declines" confirm="Confirm decline" pending={decline.isPending} onSubmit={r => decline.mutate(r)} />
      )}
      {error && <span role="alert" className="text-xs text-red-700">{detail(error, 'Could not update')}</span>}
    </span>
  )
}

/** Reception / billing: procedures waiting for the patient's yes or no. With ``visitId``, that visit's only. */
export function ProceduresToBill({ visitId }: { visitId?: string }) {
  const refresh = useRefresh()
  const list = useQuery({
    queryKey: ['procedures', visitId ? ['visit', visitId] : 'billing'],
    queryFn: () => (visitId ? procedureService.forVisit(visitId) : procedureService.pending('billing')),
  })
  useWebSocket('visit:update', useRefreshSoon(refresh))
  const { data = [] } = list
  const rows = data.filter(o => o.billing_status === 'UNBILLED' && o.status !== 'CANCELLED')
  if (visitId && rows.length === 0 && !list.isError) return null
  return (
    <section aria-label="Procedures to bill" className="rounded-xl border border-gray-200 bg-white">
      <div className="border-b border-gray-100 bg-gray-50 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-700">Procedures to bill ({rows.length})</h2>
        <p className="text-xs text-gray-500">Add to the bill only if the patient wants it. A patient who declines pays nothing.</p>
      </div>
      <ListState list={list} isEmpty={rows.length === 0} empty={<p className="px-4 py-3 text-sm text-gray-400">Nothing waiting.</p>}>
        <ul className="divide-y divide-gray-100 text-sm">
          {rows.map(o => (
            <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
              <span>
                {o.patient_name && <strong className="mr-1">{o.patient_name}</strong>}
                {o.uhid && <span className="mr-2 text-xs text-gray-500">{o.uhid}</span>}
                {o.service_name} × {Number(o.qty)} · {rupees(o.unit_price)} + GST
                {o.urgent && <span className="ml-2 rounded-full bg-red-100 px-2 py-0.5 text-xs font-semibold text-red-800">Done urgently</span>}
              </span>
              <BillActions order={o} onChanged={refresh} />
            </li>
          ))}
        </ul>
      </ListState>
    </section>
  )
}

function DoneActions({ order, onChanged }: { order: ProcedureOrder; onChanged: () => void }) {
  const [urgentOpen, setUrgentOpen] = useState(false)
  const [reason, setReason] = useState('')
  const done = useMutation({
    mutationFn: (urgent: boolean) => procedureService.done(order.id, urgent ? { urgent: true, urgent_reason: reason.trim() } : {}),
    onSuccess: onChanged,
  })
  return (
    <span className="flex flex-wrap items-center gap-2">
      {order.paid ? (
        <button type="button" disabled={done.isPending} onClick={() => done.mutate(false)}
          className="rounded bg-emerald-600 px-3 py-1 text-xs text-white disabled:opacity-50">Mark done</button>
      ) : urgentOpen ? (
        <span className="flex items-center gap-1">
          <input aria-label="Why it is urgent" placeholder="Why it is urgent" value={reason} onChange={e => setReason(e.target.value)} className={inputCls} />
          <button type="button" disabled={reason.trim().length < 3 || done.isPending} onClick={() => done.mutate(true)}
            className="rounded bg-red-700 px-2 py-1 text-xs text-white disabled:opacity-50">Done, bill later</button>
          <button type="button" className="text-xs underline" onClick={() => setUrgentOpen(false)}>Back</button>
        </span>
      ) : (
        <>
          <span className="text-xs text-amber-700">Awaiting payment</span>
          <button type="button" className="text-xs text-red-700 underline" onClick={() => setUrgentOpen(true)}>Urgent: do now</button>
        </>
      )}
      {done.isError && <span role="alert" className="text-xs text-red-700">{detail(done.error, 'Could not mark done')}</span>}
    </span>
  )
}

/** Nurse station: ordered procedures. Done once paid; urgent ones can be done first and billed later. */
export function ProcedureNurseQueue() {
  const refresh = useRefresh()
  const list = useQuery({ queryKey: ['procedures', 'nurse'], queryFn: () => procedureService.pending('nurse') })
  const { data = [] } = list
  useWebSocket('visit:update', useRefreshSoon(refresh))
  return (
    <section aria-label="Procedures" className="overflow-hidden rounded-xl border border-gray-200 bg-white">
      <div className="border-b border-gray-100 bg-gray-50 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-700">Procedures ({data.length})</h2>
      </div>
      <ListState list={list} isEmpty={data.length === 0} empty={<p className="px-4 py-3 text-sm text-gray-400">No procedures waiting.</p>}>
        <ul className="divide-y divide-gray-100 text-sm">
          {data.map(o => (
            <li key={o.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
              <span>
                {o.patient_name && <strong className="mr-1">{o.patient_name}</strong>}
                {o.uhid && <span className="mr-2 text-xs text-gray-500">{o.uhid}</span>}
                {o.service_name} × {Number(o.qty)}{o.notes ? ` · ${o.notes}` : ''}
              </span>
              <DoneActions order={o} onChanged={refresh} />
            </li>
          ))}
        </ul>
      </ListState>
    </section>
  )
}
