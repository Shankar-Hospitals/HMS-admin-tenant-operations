/** A-54: clinical reports — top diagnoses, chronic-disease registers, NABH OPD quality. Doctors see their own. */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { clinicalReportService, type TimeStats } from '@/services/clinicalReportService'
import ListTable from '@/components/shared/ListTable'

const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'
const fmt = (v: number | null | undefined, unit = ' min') => (v == null ? '—' : `${v}${unit}`)
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '—')

function Stat({ label, stats }: { label: string; stats: TimeStats }) {
  return (
    <div className="rounded-lg border border-gray-200 p-3">
      <p className="text-xs text-gray-500">{label}</p>
      <p className="text-xl font-semibold">{fmt(stats.median_minutes)}</p>
      <p className="text-xs text-gray-500">median · mean {fmt(stats.mean_minutes)} · 90th {fmt(stats.p90_minutes)} · {stats.count} visits</p>
    </div>
  )
}

type Tab = 'diagnoses' | 'registers' | 'quality'

export default function ClinicalReportsPage() {
  const [tab, setTab] = useState<Tab>('diagnoses')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [groupBy, setGroupBy] = useState<'' | 'department' | 'doctor'>('')
  const [condition, setCondition] = useState<'diabetes' | 'hypertension'>('diabetes')
  const range = { start_date: startDate || undefined, end_date: endDate || undefined }
  const top = useQuery({ queryKey: ['clinical', 'top', range, groupBy], queryFn: () => clinicalReportService.topDiagnoses(range, groupBy || undefined), enabled: tab === 'diagnoses' })
  const register = useQuery({ queryKey: ['clinical', 'register', condition], queryFn: () => clinicalReportService.chronicRegister(condition), enabled: tab === 'registers' })
  const quality = useQuery({ queryKey: ['clinical', 'quality', range], queryFn: () => clinicalReportService.opdQuality(range), enabled: tab === 'quality' })
  const tabs: [Tab, string][] = [['diagnoses', 'Top diagnoses'], ['registers', 'Chronic registers'], ['quality', 'OPD quality (NABH)']]
  return (
    <div className="max-w-5xl space-y-4 p-6">
      <div>
        <h1 className="text-2xl font-semibold text-gray-900">Clinical reports</h1>
        <p className="text-sm text-gray-500">From final ICD-10 diagnoses on completed consultations. Doctors see only their own patients.</p>
      </div>
      <div role="tablist" className="flex gap-2">
        {tabs.map(([id, label]) => (
          <button key={id} role="tab" aria-selected={tab === id} type="button" onClick={() => setTab(id)}
            className={`rounded px-3 py-1.5 text-sm ${tab === id ? 'bg-primary text-white' : 'border'}`}>{label}</button>
        ))}
      </div>
      {tab !== 'registers' && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <label className="flex items-center gap-1">From <input aria-label="From" type="date" value={startDate} onChange={e => setStartDate(e.target.value)} className={inputCls} /></label>
          <label className="flex items-center gap-1">To <input aria-label="To" type="date" value={endDate} onChange={e => setEndDate(e.target.value)} className={inputCls} /></label>
          {tab === 'diagnoses' && (
            <select aria-label="Group by" value={groupBy} onChange={e => setGroupBy(e.target.value as typeof groupBy)} className={inputCls}>
              <option value="">All together</option>
              <option value="department">By department</option>
              <option value="doctor">By doctor</option>
            </select>
          )}
          <span className="text-xs text-gray-500">Default: this month to date</span>
        </div>
      )}

      {tab === 'diagnoses' && top.data && (
        <section aria-label="Top diagnoses" className="rounded-xl border border-gray-200 bg-white">
          <p className="border-b border-gray-100 px-4 py-2 text-xs text-gray-500">{top.data.completed_consultations} completed consultations</p>
          {top.data.rows.length === 0 ? <p className="px-4 py-3 text-sm text-gray-400">No diagnoses in this period.</p> : (
            <ListTable cards={false} className="w-full text-sm">
              <thead><tr className="text-left text-xs text-gray-500">
                {groupBy && <th className="px-4 py-2">{groupBy === 'doctor' ? 'Doctor' : 'Department'}</th>}
                <th className="px-4 py-2">#</th><th className="px-4 py-2">ICD-10</th><th className="px-4 py-2">Diagnosis</th>
                <th className="px-4 py-2 text-right">Consultations</th><th className="px-4 py-2 text-right">Patients</th>
              </tr></thead>
              <tbody>
                {top.data.rows.map(r => (
                  <tr key={`${r.group_id ?? ''}-${r.code}`} className="border-t border-gray-100">
                    {groupBy && <td className="px-4 py-1.5">{r.group_name ?? 'Not set'}</td>}
                    <td className="px-4 py-1.5">{r.rank}</td><td className="px-4 py-1.5 font-mono">{r.code}</td>
                    <td className="px-4 py-1.5">{r.description}</td>
                    <td className="px-4 py-1.5 text-right">{r.consultations}</td><td className="px-4 py-1.5 text-right">{r.patients}</td>
                  </tr>
                ))}
              </tbody>
            </ListTable>
          )}
        </section>
      )}

      {tab === 'registers' && (
        <>
          <select aria-label="Condition" value={condition} onChange={e => setCondition(e.target.value as typeof condition)} className={inputCls}>
            <option value="diabetes">Diabetes (E10–E14)</option>
            <option value="hypertension">Hypertension (I10–I15)</option>
          </select>
          {register.data && (
            <section aria-label="Chronic register" className="rounded-xl border border-gray-200 bg-white">
              <p className="border-b border-gray-100 px-4 py-2 text-xs text-gray-500">{register.data.patients} patients</p>
              <ul className="divide-y divide-gray-100 text-sm">
                {register.data.rows.map(r => (
                  <li key={r.patient_id} className="flex flex-wrap justify-between gap-2 px-4 py-2">
                    <span><strong>{r.patient_name}</strong> · {r.uhid} · {r.codes.join(', ')}</span>
                    <span className="text-xs text-gray-500">First {day(r.first_diagnosed_at)} · last seen {day(r.last_visit_at)} · {r.diagnosed_visits} visits</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}

      {tab === 'quality' && quality.data && (
        <section aria-label="OPD quality" className="grid gap-3 md:grid-cols-3">
          <Stat label="Waiting time (arrival to doctor)" stats={quality.data.waiting_time} />
          <Stat label="Consultation time" stats={quality.data.consultation_time} />
          <div className="rounded-lg border border-gray-200 p-3">
            <p className="text-xs text-gray-500">Return within 72 hours</p>
            <p className="text-xl font-semibold">{fmt(quality.data.return_within_72h.rate_percent, '%')}</p>
            <p className="text-xs text-gray-500">{quality.data.return_within_72h.returns} of {quality.data.return_within_72h.visits} visits</p>
          </div>
        </section>
      )}
    </div>
  )
}
