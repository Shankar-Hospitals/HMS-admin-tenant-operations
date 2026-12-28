/** HMS-R009: what is still to collect today, and a search for any patient or bill. */
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { billingService, type BillingWorkItem, type BillState } from '@/services/clinicalService'
import { useWorklist } from '@/hooks/useWorklist'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import { useWebSocket } from '@/hooks/useWebSocket'
import LoadMore from '@/components/shared/LoadMore'
import { ProceduresToBill } from '@/features/procedures/ProcedurePanels'
import OpinionDesk from '@/features/opinions/OpinionDesk'

const TABS: { id: BillState; label: string; empty: string }[] = [
  { id: 'unpaid', label: 'Unpaid', empty: 'No unpaid bills.' },
  { id: 'part_paid', label: 'Part-paid', empty: 'No part-paid bills.' },
  { id: 'paid', label: 'Paid today', empty: 'No bill has been paid today.' },
]

const STATUS: Record<string, { label: string; className: string }> = {
  no_bill: { label: 'No bill yet', className: 'bg-gray-100 text-gray-700' },
  draft: { label: 'Unpaid', className: 'bg-amber-50 text-amber-800' },
  pending: { label: 'Unpaid', className: 'bg-amber-50 text-amber-800' },
  partially_paid: { label: 'Part-paid', className: 'bg-blue-50 text-blue-800' },
  paid: { label: 'Paid', className: 'bg-green-50 text-green-800' },
  refunded: { label: 'Refunded', className: 'bg-gray-100 text-gray-700' },
  cancelled: { label: 'Cancelled', className: 'bg-gray-100 text-gray-700' },
}

const rupees = (value: string) => Number(value).toLocaleString('en-IN', { style: 'currency', currency: 'INR' })

function RowAction({ row }: { row: BillingWorkItem }) {
  const button = 'rounded-lg px-3 py-1.5 text-xs font-medium'
  if (row.status === 'no_bill') {
    return <Link to={`/billing?visitId=${row.visit_id}`} className={`${button} border border-primary text-primary`}>Make bill</Link>
  }
  if (row.status === 'cancelled' || row.status === 'refunded') return null
  const due = Number(row.balance) > 0
  return (
    <Link to={`/billing?visitId=${row.visit_id}&invoiceId=${row.id}`} className={`${button} ${due ? 'bg-primary text-white' : 'border border-gray-300 text-gray-700'}`}>
      {due ? 'Collect' : 'Open'}
    </Link>
  )
}

export default function BillingHome() {
  const qc = useQueryClient()
  const [tab, setTab] = useState<BillState>('unpaid')
  const [older, setOlder] = useState(false)
  const [text, setText] = useState('')
  const [search, setSearch] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setSearch(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text])
  const showOlder = older && tab !== 'paid'

  const list = useWorklist(['billing-home', 'list', tab, showOlder, search],
    paging => billingService.worklist({ state: tab, older: showOlder, ...(search ? { q: search } : {}), ...paging }), { refetchInterval: 30_000 })
  const { data: dues } = useQuery({ queryKey: ['billing-home', 'dues'], queryFn: billingService.dues, refetchInterval: 30_000 })
  useWebSocket('visit:update', useRefreshSoon(() => { qc.invalidateQueries({ queryKey: ['billing-home'] }) }))

  return (
    <div className="max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-2xl font-semibold text-gray-900">Billing</h1>
        {dues && (
          <p className="text-sm text-gray-700">
            To collect today: <strong>{rupees(dues.today_total)}</strong> on {dues.today_count} {dues.today_count === 1 ? 'bill' : 'bills'}
            {dues.older_count > 0 && <> · from earlier days: <strong>{rupees(dues.older_total)}</strong> on {dues.older_count}</>}
          </p>
        )}
      </div>

      <div>
        <label htmlFor="billing-search" className="mb-1 block text-sm font-medium text-gray-700">Find a patient or bill</label>
        <input id="billing-search" type="search" autoFocus autoComplete="off" value={text} onChange={e => setText(e.target.value)}
          placeholder="Name, phone, UHID, token or receipt number" className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
      </div>

      {!search && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-gray-200">
          <div role="tablist" aria-label="Bills" className="flex gap-2">
            {TABS.map(t => (
              <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
                className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium ${tab === t.id ? 'border-primary text-primary' : 'border-transparent text-gray-600 hover:text-gray-900'}`}>
                {t.label}
              </button>
            ))}
          </div>
          {tab !== 'paid' && (
            <label className="flex items-center gap-2 text-sm text-gray-700">
              <input type="checkbox" checked={older} onChange={e => setOlder(e.target.checked)} /> From earlier days
            </label>
          )}
        </div>
      )}

      {list.isError ? (
        <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-6 text-center text-sm text-red-700">
          The bills could not be loaded. <button type="button" onClick={() => { void list.refetch() }} className="font-medium underline">Try again</button>
        </div>
      ) : list.isLoading ? (
        <p className="p-6 text-center text-sm text-gray-500">Loading…</p>
      ) : list.items.length === 0 ? (
        <p className="rounded-xl border border-gray-200 bg-white p-8 text-center text-sm text-gray-500">
          {search ? `No patient or bill matches “${search}”.` : TABS.find(t => t.id === tab)?.empty}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs text-gray-600">
              <tr>{['Patient', 'Token', 'Bill', 'Total', 'Paid', 'Balance'].map(h => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}<th className="px-4 py-2"><span className="sr-only">Action</span></th></tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {list.items.map(row => (
                <tr key={row.id}>
                  <td className="px-4 py-3"><p className="font-medium text-gray-900">{row.patient_name}</p><p className="text-xs text-gray-600">{row.uhid}{row.doctor_name && ` · Dr. ${row.doctor_name.replace(/^dr\.?\s+/i, '')}`}</p></td>
                  <td className="px-4 py-3">{row.token_no ?? '—'}</td>
                  <td className="px-4 py-3">
                    <span className={`rounded-full px-2 py-0.5 text-xs ${STATUS[row.status]?.className ?? 'bg-gray-100 text-gray-700'}`}>{STATUS[row.status]?.label ?? row.status}</span>
                    <p className="mt-1 text-xs text-gray-600">{[row.source === 'pharmacy_dispense' && 'Pharmacy', row.receipt_number, new Date(row.created_at).toLocaleDateString('en-IN')].filter(Boolean).join(' · ')}</p>
                  </td>
                  {row.status === 'no_bill' ? <td colSpan={3} /> : (
                    <><td className="px-4 py-3">{rupees(row.total)}</td><td className="px-4 py-3">{rupees(row.paid_amount)}</td><td className="px-4 py-3 font-medium">{rupees(row.balance)}</td></>
                  )}
                  <td className="px-4 py-3 text-right"><RowAction row={row} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <LoadMore list={list} label="Show more bills" />

      <div className="space-y-6"><ProceduresToBill /><OpinionDesk /></div>
    </div>
  )
}
