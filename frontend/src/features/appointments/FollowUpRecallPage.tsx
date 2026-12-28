/** A-53: patients whose follow-up date passed without a visit. Reception calls them and records the outcome. */
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { followUpRecallService, type RecallItem, type RecallStatus } from '@/services/followUpRecallService'
import ListState from '@/components/shared/ListState'

const inputCls = 'rounded border border-gray-300 px-2 py-1 text-sm'
const LABELS: Record<RecallStatus, string> = { NO_ANSWER: 'No answer', CALLED: 'Called', BOOKED: 'Booked', DECLINED: 'Declined' }

function detail(err: unknown, fallback: string) {
  const d = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof d === 'string' ? d : fallback
}

function RecallRow({ row, onDone }: { row: RecallItem; onDone: () => void }) {
  const [note, setNote] = useState('')
  const save = useMutation({
    mutationFn: (status: RecallStatus) => followUpRecallService.record(row.consultation_id, { status, note: note.trim() || undefined }),
    onSuccess: () => { setNote(''); onDone() },
  })
  return (
    <li className="space-y-1 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>
          <strong>{row.patient_name}</strong> · {row.uhid}
          {row.phone && <> · <a className="text-primary underline" href={`tel:${row.phone}`}>{row.phone}</a></>}
        </span>
        <span className="text-xs text-gray-500">
          Due {new Date(`${row.follow_up_date}T00:00:00`).toLocaleDateString('en-IN', { day: '2-digit', month: 'short' })}
          {' '}({row.days_overdue} {row.days_overdue === 1 ? 'day' : 'days'} ago) · {row.doctor_name ?? 'Doctor'}
          {row.department_name ? ` · ${row.department_name}` : ''}
        </span>
      </div>
      {row.recall_status && (
        <p className="text-xs text-gray-600">
          Last: {LABELS[row.recall_status]}{row.attempts > 1 ? ` (${row.attempts} calls)` : ''}{row.recall_note ? ` · ${row.recall_note}` : ''}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label={`Note for ${row.uhid}`} placeholder="Note (optional)" value={note} onChange={e => setNote(e.target.value)} className={inputCls} />
        {(Object.keys(LABELS) as RecallStatus[]).map(s => (
          <button key={s} type="button" disabled={save.isPending} onClick={() => save.mutate(s)}
            className="rounded border px-2 py-1 text-xs disabled:opacity-50">{LABELS[s]}</button>
        ))}
        {save.isError && <span role="alert" className="text-xs text-red-700">{detail(save.error, 'Could not save')}</span>}
      </div>
    </li>
  )
}

export default function FollowUpRecallPage() {
  const qc = useQueryClient()
  const [dateFrom, setDateFrom] = useState('')
  const [includeClosed, setIncludeClosed] = useState(false)
  const [doctor, setDoctor] = useState('')
  const params = { ...(dateFrom ? { date_from: dateFrom } : {}), ...(includeClosed ? { include_closed: true } : {}) }
  const list = useQuery({ queryKey: ['follow-up-recalls', params], queryFn: () => followUpRecallService.list(params) })
  const { data = [] } = list
  const doctors = useMemo(() => Array.from(new Set(data.map(r => r.doctor_name).filter(Boolean))) as string[], [data])
  const rows = doctor ? data.filter(r => r.doctor_name === doctor) : data
  return (
    <div className="max-w-4xl space-y-4 p-6">
      <div>
        <h1 className="text-2xl font-semibold text-gray-900">Follow-up recall</h1>
        <p className="text-sm text-gray-500">Patients whose follow-up date has passed and who have not come back or booked.
          Booked and declined drop off the list.</p>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <label className="flex items-center gap-1">Due since
          <input aria-label="Due since" type="date" value={dateFrom} onChange={e => setDateFrom(e.target.value)} className={inputCls} />
        </label>
        <select aria-label="Doctor" value={doctor} onChange={e => setDoctor(e.target.value)} className={inputCls}>
          <option value="">All doctors</option>
          {doctors.map(d => <option key={d} value={d}>{d}</option>)}
        </select>
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={includeClosed} onChange={e => setIncludeClosed(e.target.checked)} /> Show booked and declined
        </label>
      </div>
      <section aria-label="Due follow-ups" className="rounded-xl border border-gray-200 bg-white">
        <h2 className="border-b border-gray-100 bg-gray-50 px-4 py-3 text-sm font-semibold text-gray-700">Due ({rows.length})</h2>
        <ListState list={list} isEmpty={rows.length === 0} empty={<p className="px-4 py-3 text-sm text-gray-400">No follow-ups due.</p>}>
            <ul className="divide-y divide-gray-100">
              {rows.map(r => <RecallRow key={r.consultation_id} row={r} onDone={() => qc.invalidateQueries({ queryKey: ['follow-up-recalls'] })} />)}
            </ul>
        </ListState>
      </section>
    </div>
  )
}
