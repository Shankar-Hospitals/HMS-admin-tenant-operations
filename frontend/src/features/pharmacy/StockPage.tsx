/** HMS-R056: what is in stock, how it came to be so, and corrections that another person approves. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import LoadMore from '@/components/shared/LoadMore'
import PageHeader from '@/components/shared/PageHeader'
import StatusBadge from '@/components/shared/StatusBadge'
import { useAuthStore } from '@/features/auth/authStore'
import { useViewOnly } from '@/hooks/useViewOnly'
import { useWorklist } from '@/hooks/useWorklist'
import { localDay } from '@/lib/localDay'
import { newKey } from '@/lib/newKey'
import { useHasRole } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { stockService, type StockAdjustment, type StockBatch } from '@/services/stockService'

const FIELD = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const BUTTON = 'rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50'
const HEAD = 'bg-gray-50 text-left text-xs font-semibold text-gray-600'
const CELL = 'px-4 py-3 align-top'
const MOVES: Record<string, string> = {
  PURCHASE_RECEIPT: 'Received from supplier', DISPENSE: 'Given on prescription', RETAIL_DISPENSE: 'Sold at the counter', RETAIL_RETURN: 'Returned at the counter',
  PATIENT_RETURN_RESTOCK: 'Returned by a patient', SUPPLIER_RETURN: 'Returned to supplier', STOCK_ADJUSTMENT: 'Approved correction',
  ADJUSTMENT_IN: 'Stock count: more found', ADJUSTMENT_OUT: 'Stock count: less found', TRANSFER_DISPATCH: 'Sent to another location', TRANSFER_RECEIVE: 'Received from another location',
  QUARANTINE_OUT: 'Put in quarantine', QUARANTINE_RELEASE: 'Released from quarantine', QUARANTINE_DISPOSAL: 'Disposed from quarantine',
  RECALL_QUARANTINE: 'Recalled', RECALL_RELEASE: 'Released after recall', RECALL_DISPOSAL: 'Disposed after recall', RECALL_SUPPLIER_RETURN: 'Recalled, back to supplier',
}
const BATCH_STATUS: Record<string, string> = { QUARANTINED: 'In quarantine', RECALLED: 'Recalled', INACTIVE: 'Not in use' }
const number = (value: string | number) => String(Number(value))
const signed = (value: string) => `${Number(value) > 0 ? '+' : ''}${number(value)}`
const day = (value: string) => new Date(`${value}T00:00:00`).toLocaleDateString('en-IN')
const moment = (value: string) => new Date(value).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
const moveText = (type: string) => MOVES[type] ?? type.charAt(0) + type.slice(1).toLowerCase().replace(/_/g, ' ')
const isExpired = (batch: StockBatch) => !!batch.expiry_date && batch.expiry_date < localDay()

type Shown = { id: string; label: string }
const TABS = { stock: 'Stock', movements: 'Movements', adjustments: 'Corrections' }
type Tab = keyof typeof TABS

function AskDialog({ batch, onClose, onDone }: { batch: StockBatch; onClose: () => void; onDone: () => void }) {
  const [direction, setDirection] = useState<'' | 'out' | 'in'>('')
  const [quantity, setQuantity] = useState('')
  const [reference] = useState(newKey)
  const amount = Number(quantity)
  const balance = Number(batch.available_quantity)
  const free = balance - Number(batch.reserved_quantity)
  const tooMuch = direction === 'out' && amount > free
  const ready = !!direction && amount > 0 && !tooMuch
  const ask = useMutation({
    mutationFn: (reason: string) => stockService.ask({ inventory_batch_id: batch.id, quantity: direction === 'out' ? `-${quantity}` : quantity, reason, reference_id: reference }),
    onSuccess: onDone,
  })
  return (
    <ConfirmDialog title={`Correct the stock of ${batch.medicine_name ?? batch.batch_number}`} confirmLabel="Ask for approval" askReason="Reason"
      disabled={!ready} pending={ask.isPending} error={ask.isError ? serverMessage(ask.error, 'The correction was not sent.') : undefined}
      onConfirm={reason => ask.mutate(reason)} onClose={onClose}>
      <div className="space-y-3">
        <p>Batch {batch.batch_number}, {number(balance)} in stock{free < balance && `, ${number(balance - free)} of them held`}. The stock changes when another person approves.</p>
        <FormField label="What is wrong?">
          <select value={direction} onChange={e => setDirection(e.target.value as typeof direction)} className={FIELD}>
            <option value="">Choose</option>
            <option value="out">There is less than HMS says</option>
            <option value="in">There is more than HMS says</option>
          </select>
        </FormField>
        <FormField label={direction === 'in' ? 'How many more?' : 'How many less?'} error={tooMuch ? `At most ${number(free)} can be taken out.` : undefined}>
          <input type="number" min="0.001" step="0.001" value={quantity} onChange={e => setQuantity(e.target.value)} className={FIELD} />
        </FormField>
        {ready && <p className="font-medium text-gray-900">New stock: {number(direction === 'out' ? balance - amount : balance + amount)}</p>}
      </div>
    </ConfirmDialog>
  )
}

function Stock({ place, mayAsk, onMovements, onAsked }: { place: string; mayAsk: boolean; onMovements: (batch: Shown) => void; onAsked: () => void }) {
  const [text, setText] = useState('')
  const [query, setQuery] = useState('')
  const [asking, setAsking] = useState<StockBatch | null>(null)
  const list = useWorklist(['stock', place, 'batches', query], paging => stockService.batches(place, query, paging))
  return (
    <>
      <form role="search" onSubmit={e => { e.preventDefault(); setQuery(text.trim()) }} className="flex max-w-xl gap-2">
        <input type="search" aria-label="Medicine or batch number" placeholder="Medicine or batch number" value={text} className={FIELD}
          onChange={e => { setText(e.target.value); if (!e.target.value) setQuery('') }} />
        <button type="submit" className={BUTTON}>Search</button>
      </form>
      <ListState list={list} isEmpty={!list.items.length} what="The stock" empty={<p className="text-sm text-gray-600">{query ? 'No batch matches.' : 'No stock was received at this location yet.'}</p>}>
        <ListTable actions className="w-full bg-white text-sm">
          <thead className={HEAD}><tr><th className={CELL}>Medicine</th><th className={CELL}>Batch</th><th className={CELL}>Expiry</th><th className={`${CELL} text-right`}>In stock</th><th className={`${CELL} text-right`}>Held</th><th className={CELL}>Actions</th></tr></thead>
          <tbody className="divide-y divide-gray-100">
            {list.items.map(batch => {
              const note = batch.is_being_counted ? 'Being counted' : batch.status !== 'ACTIVE' ? BATCH_STATUS[batch.status] ?? 'Not in use' : ''
              return (
                <tr key={batch.id}>
                  <td className={`${CELL} font-medium text-gray-900`}>{batch.medicine_name ?? 'Not in the medicine list'}</td>
                  <td className={CELL}>{batch.batch_number}{note && <span className="block text-xs text-amber-800">{note}</span>}</td>
                  <td className={CELL}>{batch.expiry_date ? day(batch.expiry_date) : 'None'}{isExpired(batch) && <span className="block text-xs font-medium text-red-700">Expired</span>}</td>
                  <td className={`${CELL} text-right tabular-nums`}>{number(batch.available_quantity)}
                    {!!Number(batch.ledger_difference) && <span className="block text-xs font-medium text-red-700">Movements add up to {number(Number(batch.available_quantity) - Number(batch.ledger_difference))}</span>}</td>
                  <td className={`${CELL} text-right tabular-nums`}>{number(batch.reserved_quantity)}</td>
                  <td className={CELL}><div className="flex flex-wrap gap-2">
                    <button type="button" aria-label={`Movements of batch ${batch.batch_number}`} onClick={() => onMovements({ id: batch.id, label: `${batch.medicine_name ?? ''} batch ${batch.batch_number}`.trim() })} className={BUTTON}>Movements</button>
                    {mayAsk && !note && !isExpired(batch) && <button type="button" aria-label={`Correct batch ${batch.batch_number}`} onClick={() => setAsking(batch)} className={BUTTON}>Correct</button>}
                  </div></td>
                </tr>
              )
            })}
          </tbody>
        </ListTable>
        <LoadMore list={list} label="Show more batches" />
      </ListState>
      {asking && <AskDialog batch={asking} onClose={() => setAsking(null)} onDone={() => { setAsking(null); onAsked() }} />}
    </>
  )
}

function Movements({ place, batch, onAll }: { place: string; batch: Shown | null; onAll: () => void }) {
  const [type, setType] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const filter = { inventory_batch_id: batch?.id, transaction_type: type || undefined, day_from: from || undefined, day_to: to || undefined }
  const list = useWorklist(['stock', place, 'movements', filter], paging => stockService.movements(place, filter, paging))
  return (
    <>
      {batch && <p className="flex flex-wrap items-center gap-3 text-sm text-gray-900">{batch.label} <button type="button" onClick={onAll} className={BUTTON}>Show all medicines</button></p>}
      <div className="grid max-w-3xl gap-3 sm:grid-cols-3">
        <FormField label="Kind"><select value={type} onChange={e => setType(e.target.value)} className={FIELD}><option value="">All</option>{Object.entries(MOVES).map(([key, words]) => <option key={key} value={key}>{words}</option>)}</select></FormField>
        <FormField label="From"><input type="date" max={to || undefined} value={from} onChange={e => setFrom(e.target.value)} className={FIELD} /></FormField>
        <FormField label="To"><input type="date" min={from || undefined} value={to} onChange={e => setTo(e.target.value)} className={FIELD} /></FormField>
      </div>
      <ListState list={list} isEmpty={!list.items.length} what="The movements" empty={<p className="text-sm text-gray-600">No movements match.</p>}>
        <ListTable className="w-full bg-white text-sm">
          <thead className={HEAD}><tr><th className={CELL}>When</th><th className={CELL}>Medicine</th><th className={CELL}>What</th><th className={`${CELL} text-right`}>Change</th><th className={`${CELL} text-right`}>Stock after</th><th className={CELL}>Who</th></tr></thead>
          <tbody className="divide-y divide-gray-100">
            {list.items.map(move => (
              <tr key={move.id}>
                <td className={`${CELL} whitespace-nowrap`}>{moment(move.created_at)}</td>
                <td className={CELL}><span className="font-medium text-gray-900">{move.medicine_name ?? 'Not in the medicine list'}</span>{move.batch_number && <span className="block text-xs text-gray-600">Batch {move.batch_number}</span>}</td>
                <td className={CELL}>{moveText(move.transaction_type)}{move.transaction_type === 'STOCK_ADJUSTMENT' && move.reason && <span className="block text-xs text-gray-600">{move.reason}</span>}</td>
                <td className={`${CELL} text-right font-medium tabular-nums`}>{signed(move.quantity)}</td>
                <td className={`${CELL} text-right tabular-nums`}>{number(move.new_balance)}</td>
                <td className={CELL}>{move.performed_by_name ?? 'Not known'}{move.approved_by_name && <span className="block text-xs text-gray-600">Approved by {move.approved_by_name}</span>}</td>
              </tr>
            ))}
          </tbody>
        </ListTable>
        <LoadMore list={list} label="Show older movements" />
      </ListState>
    </>
  )
}

function Adjustments({ place, mayDecide, onChanged }: { place: string; mayDecide: boolean; onChanged: () => void }) {
  const me = useAuthStore(s => s.user?.id)
  const [step, setStep] = useState<{ row: StockAdjustment; kind: 'approve' | 'refuse' | 'withdraw' } | null>(null)
  const list = useWorklist(['stock', place, 'adjustments'], paging => stockService.adjustments(place, paging))
  const act = useMutation({
    mutationFn: ({ row, kind, note }: { row: StockAdjustment; kind: string; note: string }) => kind === 'withdraw' ? stockService.withdraw(row.id) : stockService.decide(row.id, kind === 'approve', note || undefined),
    onSuccess: () => { setStep(null); onChanged() },
  })
  const open = (row: StockAdjustment, kind: 'approve' | 'refuse' | 'withdraw') => { act.reset(); setStep({ row, kind }) }
  const words = { approve: ['Approve this correction?', 'Approve'], refuse: ['Refuse this correction?', 'Refuse'], withdraw: ['Withdraw your request?', 'Withdraw'] } as const
  return (
    <>
      <ListState list={list} isEmpty={!list.items.length} what="The corrections" empty={<p className="text-sm text-gray-600">No corrections yet. Open Stock to ask for one.</p>}>
        <ListTable actions className="w-full bg-white text-sm">
          <thead className={HEAD}><tr><th className={CELL}>Medicine</th><th className={`${CELL} text-right`}>Change</th><th className={CELL}>Reason</th><th className={CELL}>Asked by</th><th className={CELL}>Status</th><th className={CELL}>Actions</th></tr></thead>
          <tbody className="divide-y divide-gray-100">
            {list.items.map(row => (
              <tr key={row.id}>
                <td className={CELL}><span className="font-medium text-gray-900">{row.medicine_name ?? 'Not in the medicine list'}</span><span className="block text-xs text-gray-600">Batch {row.batch_number}</span></td>
                <td className={`${CELL} text-right tabular-nums`}><span className="font-medium">{signed(row.quantity)}</span><span className="block text-xs text-gray-600">{number(row.balance_when_asked)} in stock then</span></td>
                <td className={CELL}>{row.reason}</td>
                <td className={CELL}>{row.requested_by_name ?? 'Not known'}<span className="block text-xs text-gray-600">{moment(row.requested_at)}</span></td>
                <td className={CELL}><StatusBadge kind="adjustment" status={row.status} />
                  {row.decided_by_name && row.status !== 'WITHDRAWN' && <span className="mt-1 block text-xs text-gray-600">{row.decided_by_name}{row.decision_note && `: ${row.decision_note}`}</span>}</td>
                <td className={CELL}>{row.status === 'PENDING' && <div className="flex flex-wrap items-center gap-2">
                  {row.requested_by === me
                    ? <>{mayDecide && <span className="text-xs text-gray-600">Another person must approve it.</span>}<button type="button" aria-label={`Withdraw the correction of batch ${row.batch_number}`} onClick={() => open(row, 'withdraw')} className={BUTTON}>Withdraw</button></>
                    : mayDecide && <>
                      <button type="button" aria-label={`Approve the correction of batch ${row.batch_number}`} onClick={() => open(row, 'approve')} className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-white">Approve</button>
                      <button type="button" aria-label={`Refuse the correction of batch ${row.batch_number}`} onClick={() => open(row, 'refuse')} className={BUTTON}>Refuse</button></>}
                </div>}</td>
              </tr>
            ))}
          </tbody>
        </ListTable>
        <LoadMore list={list} label="Show older corrections" />
      </ListState>
      {step && (
        <ConfirmDialog title={words[step.kind][0]} confirmLabel={words[step.kind][1]} danger={step.kind === 'refuse'} askReason={step.kind === 'refuse' ? 'Why is it refused?' : undefined}
          pending={act.isPending} error={act.isError ? serverMessage(act.error, 'Nothing was changed.') : undefined}
          onConfirm={note => act.mutate({ ...step, note })} onClose={() => setStep(null)}>
          {step.row.medicine_name}, batch {step.row.batch_number}: {signed(step.row.quantity)}. {step.row.reason}
        </ConfirmDialog>
      )}
    </>
  )
}

export default function StockPage() {
  const qc = useQueryClient()
  const viewOnly = useViewOnly()
  const mayDecide = useHasRole('store_manager', 'hospital_admin')
  const [tab, setTab] = useState<Tab>('stock')
  const [chosen, setChosen] = useState('')
  const [batch, setBatch] = useState<Shown | null>(null)
  const [message, setMessage] = useState('')
  const places = useQuery({ queryKey: ['stock', 'locations'], queryFn: stockService.locations })
  const place = chosen || places.data?.[0]?.id || ''
  const go = (next: Tab) => { setTab(next); setMessage('') }
  const changed = () => { void qc.invalidateQueries({ queryKey: ['stock', place] }) }
  return (
    <div className="max-w-7xl space-y-5 p-6">
      <PageHeader title="Stock and Movements">
        {(places.data?.length ?? 0) > 1 && <select aria-label="Pharmacy location" value={place} onChange={e => { setChosen(e.target.value); setBatch(null); setMessage('') }} className={FIELD}>{places.data?.map(p => <option key={p.id} value={p.id}>{p.location_name}</option>)}</select>}
      </PageHeader>
      <ListState list={places} isEmpty={!place} what="The pharmacy locations" empty={<p className="text-sm text-gray-600">No pharmacy location is set up yet.</p>}>
        <div role="tablist" aria-label="Stock" className="flex gap-1 overflow-x-auto border-b border-gray-200">
          {(Object.keys(TABS) as Tab[]).filter(key => key !== 'adjustments' || !viewOnly).map(key => (
            <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => { setBatch(null); go(key) }}
              className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${tab === key ? 'border-primary font-semibold text-primary' : 'border-transparent text-gray-600 hover:text-gray-900'}`}>{TABS[key]}</button>
          ))}
        </div>
        {message && <p role="status" className="rounded-lg bg-green-50 px-3 py-2 text-sm text-green-900">{message}</p>}
        {tab === 'stock' && <Stock key={place} place={place} mayAsk={!viewOnly} onMovements={b => { setBatch(b); go('movements') }}
          onAsked={() => { changed(); go('adjustments'); setMessage('Sent for approval. The stock has not changed yet.') }} />}
        {tab === 'movements' && <Movements key={place} place={place} batch={batch} onAll={() => setBatch(null)} />}
        {tab === 'adjustments' && !viewOnly && <Adjustments key={place} place={place} mayDecide={mayDecide} onChanged={() => { setMessage(''); changed() }} />}
      </ListState>
    </div>
  )
}
