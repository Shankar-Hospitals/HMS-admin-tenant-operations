/** HMS-R049: what patients said about their visit. The hospital admin also turns the question on or off here. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import PageHeader from '@/components/shared/PageHeader'
import { localDay } from '@/lib/localDay'
import { ratingLabel, RATINGS } from '@/lib/ratings'
import { useHasRole } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { doctorService } from '@/services/clinicalService'
import { feedbackService } from '@/services/feedbackService'

const DAY = 24 * 60 * 60 * 1000
const FIELD = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const MOST = 1000

function Asking() {
  const qc = useQueryClient()
  const key = ['feedback-settings']
  const { data } = useQuery({ queryKey: key, queryFn: feedbackService.settings })
  const save = useMutation({ mutationFn: feedbackService.save, onSuccess: next => { qc.setQueryData(key, next) } })
  if (!data) return null
  return (
    <section aria-label="Asking patients" className="space-y-2 rounded-xl border border-gray-200 bg-white p-4 text-sm">
      <label className="flex items-center gap-2 font-medium text-gray-900">
        <input type="checkbox" checked={data.enabled} disabled={save.isPending} onChange={e => save.mutate(e.target.checked)} />
        Ask patients by message how the visit was
      </label>
      <p className="text-gray-700">Sent two hours or more after the consultation, between 9 am and 8 pm, and to one patient at most once in 30 days. It needs a message template for "Asks how the visit was" on the Message Templates page.</p>
      {data.enabled && !data.link_ready && <p role="alert" className="text-amber-900">The messages cannot be sent yet: the public address of HMS or of this hospital is not set. Ask HMS support.</p>}
      {save.isError && <p role="alert" className="text-red-700">{serverMessage(save.error, 'This was not saved.')}</p>}
    </section>
  )
}

export default function FeedbackResultsPage() {
  const admin = useHasRole('hospital_admin')
  const [range, setRange] = useState(() => ({ date_from: localDay(new Date(Date.now() - 29 * DAY)), date_to: localDay() }))
  const [doctor, setDoctor] = useState('')
  const { data: doctors } = useQuery({ queryKey: ['doctors'], queryFn: () => doctorService.list() })
  const list = useQuery({ queryKey: ['feedback', range, doctor], queryFn: () => feedbackService.results({ ...range, ...(doctor ? { doctor_id: doctor } : {}) }),
    enabled: !!range.date_from && !!range.date_to })
  const rows = list.data ?? []
  const rated = rows.filter(r => r.rating !== null)
  const average = rated.length ? rated.reduce((sum, r) => sum + r.rating!, 0) / rated.length : null
  return (
    <div className="max-w-6xl space-y-5 p-6">
      <PageHeader title="Patient feedback" />
      {admin && <Asking />}
      <div className="grid gap-3 sm:grid-cols-3">
        <FormField label="From"><input type="date" max={range.date_to} value={range.date_from} onChange={e => setRange(r => ({ ...r, date_from: e.target.value }))} className={FIELD} /></FormField>
        <FormField label="To"><input type="date" min={range.date_from} value={range.date_to} onChange={e => setRange(r => ({ ...r, date_to: e.target.value }))} className={FIELD} /></FormField>
        <FormField label="Doctor">
          <select value={doctor} onChange={e => setDoctor(e.target.value)} className={FIELD}>
            <option value="">All doctors</option>
            {doctors?.map(d => <option key={d.id} value={d.id}>{d.full_name}</option>)}
          </select>
        </FormField>
      </div>
      <ListState list={list} isEmpty={rows.length === 0} empty={<p className="rounded-xl border border-gray-200 bg-white p-8 text-center text-sm text-gray-600">No answers in these days.</p>}>
        <div className="space-y-4">
          <p className="text-sm text-gray-900">
            <strong>{rows.length}</strong> {rows.length === 1 ? 'answer' : 'answers'}{average !== null && <>, average <strong>{average.toFixed(1)}</strong> of 5</>}:{' '}
            {RATINGS.map(r => `${r.label} ${rated.filter(x => x.rating === r.value).length}`).join(', ')}.
            {rows.length === MOST && ` Only the newest ${MOST} are counted; choose fewer days.`}
          </p>
          <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white">
            <ListTable className="w-full text-sm">
              <thead className="bg-gray-50 text-left text-xs text-gray-600">
                <tr>{['Visit', 'Doctor', ...(admin ? ['UHID'] : []), 'Rating', 'Comment'].map(h => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {rows.map(r => (
                  <tr key={r.id}>
                    <td className="whitespace-nowrap px-4 py-3">{new Date(`${r.visit_day}T00:00:00`).toLocaleDateString('en-IN')}</td>
                    <td className="px-4 py-3">{r.doctor_name ?? 'Not set'}</td>
                    {admin && <td className="px-4 py-3">{r.uhid}</td>}
                    <td className={`px-4 py-3 ${r.rating !== null && r.rating <= 2 ? 'font-medium text-red-700' : ''}`}>{ratingLabel(r.rating)}</td>
                    <td className="whitespace-pre-line px-4 py-3 [overflow-wrap:anywhere]">{r.comments ?? 'No comment'}</td>
                  </tr>
                ))}
              </tbody>
            </ListTable>
          </div>
        </div>
      </ListState>
    </div>
  )
}
