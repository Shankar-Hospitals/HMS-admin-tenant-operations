/** HMS-R070, billing desk: lab tests that are not on a bill yet. The lab starts once they are paid. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { ReasonAction } from '@/features/procedures/ProcedurePanels'
import { useAuthStore } from '@/features/auth/authStore'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import { useWebSocket } from '@/hooks/useWebSocket'
import { serverMessage } from '@/lib/serverMessage'
import { labService, type LabOrderToBill } from '@/services/labService'
import ListState from '@/components/shared/ListState'

function Row({ order, onChanged }: { order: LabOrderToBill; onChanged: () => void }) {
  const navigate = useNavigate()
  const bill = useMutation({
    mutationFn: () => labService.bill(order.id),
    onSuccess: made => { onChanged(); navigate(`/billing?visitId=${made.visit_id}&invoiceId=${made.invoice_id}`) },
  })
  const decline = useMutation({ mutationFn: (reason: string) => labService.decline(order.id, reason), onSuccess: onChanged })
  const error = bill.error ?? decline.error
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
      <div className="min-w-0">
        <p>
          <strong className="mr-1">{order.patient_name}</strong>
          {order.uhid && <span className="mr-2 text-xs text-gray-600">{order.uhid}</span>}
          {order.tests.join(', ')} · {order.amount == null ? 'no price' : `₹${Number(order.amount).toFixed(2)} + GST`}
        </p>
        {order.declined && <p className="text-xs text-gray-600">Declined today: {order.decline_reason}</p>}
        {!order.declined && !order.holds_lab && <p className="text-xs text-gray-600">The lab is not waiting for this payment.</p>}
      </div>
      <span className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={bill.isPending || order.amount == null} onClick={() => bill.mutate()}
          className={`rounded px-3 py-1 text-xs disabled:opacity-50 ${order.declined ? 'border border-primary text-primary' : 'bg-primary text-white'}`}>
          {order.declined ? 'Bill after all' : 'Bill and take payment'}
        </button>
        {!order.declined && <ReasonAction label="Patient declines" confirm="Confirm decline" pending={decline.isPending} onSubmit={r => decline.mutate(r)} />}
        {error && <span role="alert" className="text-xs text-red-700">{serverMessage(error, 'This was not saved. Try again.')}</span>}
      </span>
    </li>
  )
}

/** With ``visitId``, that visit's only, and nothing at all when there is none. */
export default function LabTestsToBill({ visitId }: { visitId?: string }) {
  const hasLab = useAuthStore(state => state.hasFeature('lab'))
  const qc = useQueryClient()
  const list = useQuery({
    queryKey: ['lab-to-bill', visitId ?? 'all'], queryFn: () => labService.toBill(visitId), enabled: hasLab, refetchInterval: 30_000,
  })
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['lab-to-bill'] })
    qc.invalidateQueries({ queryKey: ['billing'] })
    qc.invalidateQueries({ queryKey: ['billing-home'] })
  }
  useWebSocket('visit:update', useRefreshSoon(() => { qc.invalidateQueries({ queryKey: ['lab-to-bill'] }) }))
  const rows = list.data ?? []
  if (!hasLab || (visitId && rows.length === 0 && !list.isError)) return null
  return (
    <section aria-label="Lab tests to bill" className="rounded-xl border border-gray-200 bg-white">
      <div className="border-b border-gray-100 bg-gray-50 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-700">Lab tests to bill ({rows.filter(r => !r.declined).length})</h2>
        <p className="text-xs text-gray-600">They go on a lab bill of their own. The lab takes the sample after it is paid.</p>
      </div>
      <ListState list={list} isEmpty={rows.length === 0} empty={<p className="px-4 py-3 text-sm text-gray-600">Nothing waiting.</p>}>
        <ul className="divide-y divide-gray-100 text-sm">{rows.map(order => <Row key={order.id} order={order} onChanged={refresh} />)}</ul>
      </ListState>
    </section>
  )
}
