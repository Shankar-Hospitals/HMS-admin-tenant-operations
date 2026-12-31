/**
 * MIS reports (A-20): OPD census, revenue, collections and appointment no-shows for a date range.
 * The operations manager sees census and no-shows only; billing figures need billing_officer or admin
 * (the server enforces the same split).
 */
import { useHasRole } from '@/lib/roles'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  misReportService,
  type CensusGroup,
  type NoShowGroup,
  type RevenueGroup,
} from '@/services/misReportService'
import ListTable from '@/components/shared/ListTable'
import PageHeader from '@/components/shared/PageHeader'

type Tab = 'census' | 'revenue' | 'collections' | 'no-shows' | 'vitals-skipped'
const FINANCE_ROLES = ['billing_officer', 'hospital_admin']
const TABS: { id: Tab; label: string; finance: boolean; clinical?: boolean }[] = [
  { id: 'census', label: 'OPD census', finance: false },
  { id: 'revenue', label: 'Revenue', finance: true },
  { id: 'collections', label: 'Collections', finance: true },
  { id: 'no-shows', label: 'No-shows', finance: false },
  { id: 'vitals-skipped', label: 'Vitals skipped', finance: false, clinical: true },
]

const today = () => new Date().toLocaleDateString('en-CA')
const inr = (v: string) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(Number(v))
const pct = (v: string | null) => (v === null ? '—' : `${v}%`)

function detail(err: unknown) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : 'Could not load the report.'
}

function Table({ title, head, rows }: { title: string; head: string[]; rows: (string | number)[][] }) {
  return (
    <section className="rounded-lg border border-gray-200 bg-white">
      <h2 className="border-b px-4 py-2 text-sm font-semibold text-gray-800">{title}</h2>
      {rows.length === 0 ? <p className="px-4 py-6 text-sm text-gray-500">No records in this period.</p> : (
        <ListTable cards={false} className="w-full text-sm">
          <thead className="bg-gray-50 text-left text-gray-600">
            <tr>{head.map((h, i) => <th key={h} className={`px-4 py-2 font-medium ${i ? 'text-right' : ''}`}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {rows.map((r, n) => (
              <tr key={n} className="border-t">{r.map((c, i) => <td key={i} className={`px-4 py-2 ${i ? 'text-right tabular-nums' : ''}`}>{c}</td>)}</tr>
            ))}
          </tbody>
        </ListTable>
      )}
    </section>
  )
}

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-lg border border-gray-200 bg-white px-4 py-3">
      <p className="text-xs text-gray-500">{label}</p>
      <p className="mt-1 text-xl font-semibold text-gray-900 tabular-nums">{value}</p>
    </div>
  )
}

const censusRows = (g: CensusGroup[]) => g.map(r => [r.name, r.total, r.new, r.repeat])
const revenueRows = (g: RevenueGroup[]) => g.map(r => [r.name, inr(r.billed), inr(r.discount), inr(r.credited), inr(r.net)])
const noShowRows = (g: NoShowGroup[]) => g.map(r => [r.name, r.booked, r.attended, r.no_show, r.pending, pct(r.no_show_rate)])

export default function MisReportsPage() {
  const finance = useHasRole(...FINANCE_ROLES)
  const clinical = useHasRole('hospital_admin')   // HMS-R045
  const tabs = TABS.filter(t => (finance || !t.finance) && (clinical || !t.clinical))
  const [tab, setTab] = useState<Tab>('census')
  const [start, setStart] = useState(today())
  const [end, setEnd] = useState(today())
  const range = { start_date: start, end_date: end }

  const census = useQuery({ queryKey: ['mis', 'census', range], queryFn: () => misReportService.census(range), enabled: tab === 'census' })
  const revenue = useQuery({ queryKey: ['mis', 'revenue', range], queryFn: () => misReportService.revenue(range), enabled: tab === 'revenue' && finance })
  const collections = useQuery({ queryKey: ['mis', 'collections', range], queryFn: () => misReportService.collections(range), enabled: tab === 'collections' && finance })
  const noShows = useQuery({ queryKey: ['mis', 'no-shows', range], queryFn: () => misReportService.noShows(range), enabled: tab === 'no-shows' })
  const skipped = useQuery({ queryKey: ['mis', 'vitals-skipped', range], queryFn: () => misReportService.vitalsSkipped(range), enabled: tab === 'vitals-skipped' && clinical })
  const active = { census, revenue, collections, 'no-shows': noShows, 'vitals-skipped': skipped }[tab]

  return (
    <div className="max-w-5xl space-y-5 p-6">
      <PageHeader title="MIS reports" />
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm text-gray-700">From
          <input aria-label="From date" type="date" value={start} max={end} onChange={e => setStart(e.target.value)} className="mt-1 block rounded-md border px-3 py-2" />
        </label>
        <label className="text-sm text-gray-700">To
          <input aria-label="To date" type="date" value={end} min={start} onChange={e => setEnd(e.target.value)} className="mt-1 block rounded-md border px-3 py-2" />
        </label>
        <div role="tablist" className="flex flex-wrap gap-1 sm:ml-auto">
          {tabs.map(t => (
            <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
              className={`rounded-md px-3 py-2 text-sm font-medium ${tab === t.id ? 'bg-blue-600 text-white' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'}`}>
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {active.isLoading && <p role="status" className="text-sm text-gray-500">Loading…</p>}
      {active.isError && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{detail(active.error)}</div>}

      {tab === 'census' && census.data && <>
        <div className="grid grid-cols-3 gap-3">
          <Stat label="OPD visits" value={census.data.total} /><Stat label="New patients" value={census.data.new} /><Stat label="Repeat patients" value={census.data.repeat} />
        </div>
        <Table title="By department" head={['Department', 'Visits', 'New', 'Repeat']} rows={censusRows(census.data.by_department)} />
        <Table title="By doctor" head={['Doctor', 'Visits', 'New', 'Repeat']} rows={censusRows(census.data.by_doctor)} />
        <Table title="By booking channel" head={['Channel', 'Visits', 'New', 'Repeat']} rows={censusRows(census.data.by_channel)} />
      </>}

      {tab === 'revenue' && revenue.data && <>
        <div className="grid grid-cols-4 gap-3">
          <Stat label="Billed" value={inr(revenue.data.totals.billed)} /><Stat label="Discounts" value={inr(revenue.data.totals.discount)} />
          <Stat label="Credit notes and returns" value={inr(revenue.data.totals.credited)} /><Stat label="Net revenue" value={inr(revenue.data.totals.net)} />
        </div>
        <Table title="By department" head={['Department', 'Billed', 'Discount', 'Credited', 'Net']} rows={revenueRows(revenue.data.by_department)} />
        <Table title="By doctor" head={['Doctor', 'Billed', 'Discount', 'Credited', 'Net']} rows={revenueRows(revenue.data.by_doctor)} />
        <Table title="By service" head={['Service', 'Billed', 'Discount', 'Credited', 'Net']} rows={revenueRows(revenue.data.by_service)} />
      </>}

      {tab === 'collections' && collections.data && <>
        <div className="grid grid-cols-3 gap-3">
          <Stat label="Collected" value={inr(collections.data.collected.total)} /><Stat label="Refunded" value={inr(collections.data.refunded.total)} /><Stat label="Net collections" value={inr(collections.data.net)} />
        </div>
        <Table title="By payment mode" head={['Mode', 'Hospital', 'Pharmacy counter', 'Total', 'Payments']}
          rows={collections.data.by_mode.map(m => [m.mode.toUpperCase(), inr(m.hospital), inr(m.pharmacy_counter), inr(m.total), m.count])} />
      </>}

      {tab === 'no-shows' && noShows.data && <>
        <div className="grid grid-cols-4 gap-3">
          <Stat label="Booked" value={noShows.data.totals.booked} /><Stat label="Attended" value={noShows.data.totals.attended} />
          <Stat label="No-shows" value={noShows.data.totals.no_show} /><Stat label="No-show rate" value={pct(noShows.data.totals.no_show_rate)} />
        </div>
        <Table title="By doctor" head={['Doctor', 'Booked', 'Attended', 'No-show', 'Pending', 'Rate']} rows={noShowRows(noShows.data.by_doctor)} />
        <Table title="By booking channel" head={['Channel', 'Booked', 'Attended', 'No-show', 'Pending', 'Rate']} rows={noShowRows(noShows.data.by_channel)} />
      </>}

      {tab === 'vitals-skipped' && skipped.data && <>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="OPD visits" value={skipped.data.visits} /><Stat label="Sent without vitals" value={skipped.data.skipped} />
          <Stat label="Share of visits" value={pct(skipped.data.share)} /><Stat label="Vitals taken later" value={skipped.data.taken_later} />
        </div>
        <Table title="By department" head={['Department', 'Visits', 'Without vitals', 'Taken later', 'Share']}
          rows={skipped.data.by_department.map(r => [r.name, r.visits, r.skipped, r.taken_later, pct(r.share ?? null)])} />
        <Table title="By person who decided" head={['Person', 'Without vitals', 'Taken later']} rows={skipped.data.by_person.map(r => [r.name, r.skipped, r.taken_later])} />
        <Table title="By reason" head={['Reason', 'Without vitals', 'Taken later']} rows={skipped.data.by_reason.map(r => [r.name, r.skipped, r.taken_later])} />
      </>}
    </div>
  )
}
