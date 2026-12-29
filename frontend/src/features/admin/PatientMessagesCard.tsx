import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import ListState from '@/components/shared/ListState'
import LoadMore from '@/components/shared/LoadMore'
import { useWorklist } from '@/hooks/useWorklist'
import { patientMessageService } from '@/services/patientMessageService'
import ListTable from '@/components/shared/ListTable'

const useSummary = () => useQuery({
  queryKey: ['patient-messages', 'summary'], queryFn: () => patientMessageService.summary(), refetchInterval: 60_000,
})

const dayName = (day: string, index: number) =>
  index === 0 ? 'Today' : new Date(`${day}T00:00:00`).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })

function StuckNote({ stuck }: { stuck: number }) {
  if (!stuck) return null
  return (
    <p role="alert" className="mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
      {stuck === 1 ? '1 message has' : `${stuck} messages have`} waited more than 15 minutes. The background worker of HMS may have stopped: tell your IT team.
    </p>
  )
}

/** Dashboard: today's count, with a way to the failed ones. */
export function PatientMessagesToday() {
  const summary = useSummary()
  const today = summary.data?.days[0]
  return (
    <section aria-label="Patient messages today" className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-gray-700">Patient messages today</h2>
        <Link to="/admin/message-templates" className="text-xs font-medium text-primary hover:underline">See messages</Link>
      </div>
      <ListState list={summary} isEmpty={!today} empty={null} what="The message count">
        {today && <p className="mt-2 text-sm text-gray-700">
          <strong className={today.failed ? 'text-red-700' : 'text-gray-900'}>{today.failed} failed</strong>, {today.sent} sent, {today.waiting} waiting
        </p>}
        <StuckNote stuck={summary.data?.stuck ?? 0} />
      </ListState>
    </section>
  )
}

/** Message page: the last seven days, and the failed messages of the chosen day with the reason. */
export default function PatientMessagesCard() {
  const summary = useSummary()
  const [chosen, setChosen] = useState<string | null>(null)
  const days = summary.data?.days ?? []
  const day = chosen ?? days[0]?.day
  return (
    <section aria-label="Messages to patients" className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
      <h2 className="font-semibold text-gray-900">Messages to patients</h2>
      <ListState list={summary} isEmpty={!days.length} empty={null} what="The message count">
        <StuckNote stuck={summary.data?.stuck ?? 0} />
        <ListTable actions className="w-full text-sm">
          <thead className="text-left text-xs text-gray-500">
            <tr>{['Day', 'Failed', 'Sent', 'Waiting', 'Not sent: patient did not agree', ''].map(h => <th key={h} className="py-1 pr-4 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {days.map((d, i) => (
              <tr key={d.day} className={d.day === day ? 'bg-blue-50' : ''}>
                <td className="py-1.5 pr-4">{dayName(d.day, i)}</td>
                <td className={`py-1.5 pr-4 ${d.failed ? 'font-semibold text-red-700' : ''}`}>{d.failed}</td>
                <td className="py-1.5 pr-4">{d.sent}</td>
                <td className="py-1.5 pr-4">{d.waiting}</td>
                <td className="py-1.5 pr-4">{d.no_consent}</td>
                <td className="py-1.5 text-right">
                  {d.failed > 0 && <button type="button" onClick={() => setChosen(d.day)} aria-pressed={d.day === day}
                    className="text-xs font-medium text-primary hover:underline">Show failed</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </ListTable>
        {day && <FailedMessages day={day} name={dayName(day, days.findIndex(d => d.day === day))} />}
      </ListState>
    </section>
  )
}

function FailedMessages({ day, name }: { day: string; name: string }) {
  const list = useWorklist(['patient-messages', 'failed', day], paging =>
    patientMessageService.failed({ date_from: day, date_to: day, ...paging }), { refetchInterval: 60_000 })
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-medium text-gray-700">Failed: {name}</h3>
      <ListState list={list} isEmpty={!list.items.length} what="The failed messages"
        empty={<p className="text-sm text-gray-500">No failed messages.</p>}>
        <ul className="max-h-96 divide-y divide-gray-100 overflow-y-auto rounded-lg border border-gray-200">
          {list.items.map(m => (
            <li key={m.id} className="px-3 py-2 text-sm">
              <p className="text-gray-900">
                <strong>{m.patient_name ?? 'Unknown patient'}</strong>{m.uhid ? ` · ${m.uhid}` : ''} · {m.message} · {new Date(m.created_at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}
              </p>
              <p className="text-xs text-red-700">{m.reason || 'The message service gave no reason.'}</p>
            </li>
          ))}
        </ul>
        <LoadMore list={list} label="Show more failed messages" />
      </ListState>
    </div>
  )
}
