/** A-64: reception. Patients to send to the specialist on a new visit, and report review fees to bill. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useAuthStore } from '@/features/auth/authStore'
import type { NewVisitState } from '@/features/queue/newVisit'
import { opinionService, type OpinionDeskItem } from '@/services/opinionService'
import { errorText, useRefreshOpinions } from './opinionHelpers'
import { ReasonAction, UrgentBadge } from './shared'
import ListState from '@/components/shared/ListState'

const rupees = (value: string | number) => `₹${Number(value).toFixed(2)}`

function ToBill({ item }: { item: OpinionDeskItem }) {
  const refresh = useRefreshOpinions()
  const qc = useQueryClient()
  const bill = useMutation({
    mutationFn: () => opinionService.bill(item.id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['billing'] }),
    onSettled: refresh,
  })
  return (
    <span className="flex flex-wrap items-center gap-2">
      <button type="button" disabled={bill.isPending || bill.isSuccess} onClick={() => bill.mutate()} className="rounded bg-primary px-3 py-1 text-xs text-white disabled:opacity-50">Add to bill</button>
      {bill.error && <span role="alert" className="text-xs text-red-700">{errorText(bill.error, 'Could not update')}</span>}
    </span>
  )
}

/** Opens the usual token or appointment form with the patient and the specialist filled in. */
function ToSee({ item }: { item: OpinionDeskItem }) {
  const navigate = useNavigate()
  const refresh = useRefreshOpinions()
  const role = useAuthStore(s => s.user?.role) ?? ''
  const decline = useMutation({ mutationFn: (reason: string) => opinionService.patientDeclines(item.id, reason), onSettled: refresh })
  const urgent = item.visit_needed === 'urgent'
  const state: NewVisitState = {
    newVisit: {
      patient_id: item.patient_id, doctor_id: item.doctor_id ?? '', department_id: item.department_id ?? '',
      priority: urgent ? 'urgent' : 'normal', reason: urgent ? `Dr. ${item.doctor_name} asked to see the patient urgently` : '',
    },
  }
  return (
    <span className="flex flex-wrap items-center gap-2">
      {item.ready && ['receptionist', 'hospital_admin'].includes(role) && (
        <>
          <button type="button" onClick={() => navigate('/queue', { state })} className="rounded bg-primary px-3 py-1 text-xs text-white">{urgent ? 'Give urgent token' : 'Give walk-in token'}</button>
          <button type="button" onClick={() => navigate('/appointments', { state })} className="rounded border border-primary px-3 py-1 text-xs text-primary">Book appointment</button>
        </>
      )}
      {item.ready && <ReasonAction label="Patient declines" confirm="Confirm decline" pending={decline.isPending} onSubmit={r => decline.mutate(r)} />}
      {decline.error && <span role="alert" className="text-xs text-red-700">{errorText(decline.error, 'Could not update')}</span>}
    </span>
  )
}

export default function OpinionDesk({ visitId }: { visitId?: string }) {
  const refresh = useRefreshOpinions()
  const list = useQuery({ queryKey: ['opinions', 'reception'], queryFn: opinionService.reception, refetchInterval: 60_000 })
  const refreshSoon = useRefreshSoon(refresh)
  useWebSocket('visit:update', refreshSoon)
  useWebSocket('appointment:update', refreshSoon)
  const { data = [] } = list
  const rows = visitId ? data.filter(i => i.visit_id === visitId) : data
  if (rows.length === 0) return list.isError ? <ListState list={list} isEmpty empty={null} what="Specialist opinions" /> : null
  return (
    <section aria-label="Specialist opinions" className="rounded-xl border border-gray-200 bg-white">
      <div className="border-b border-gray-100 bg-gray-50 px-4 py-3">
        <h2 className="text-sm font-semibold text-gray-700">Specialist opinions ({rows.length})</h2>
        <p className="text-xs text-gray-500">A patient the specialist needs to see gets a new visit, with the specialist's normal fee.</p>
      </div>
      <ul className="divide-y divide-gray-100 text-sm">
        {rows.map(item => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
            <span className="flex flex-wrap items-center gap-2">
              <strong>{item.patient_name}</strong><span className="text-xs text-gray-500">{item.uhid}</span>
              <span>
                {item.kind === 'to_bill' ? `Reports reviewed by Dr. ${item.doctor_name} · ${rupees(item.fee)}`
                  : `To see Dr. ${item.doctor_name}${item.department_name ? ` (${item.department_name})` : ''}`}
              </span>
              <UrgentBadge urgency={item.visit_needed ?? ''} />
              {!item.ready && item.kind === 'see_specialist' && <span className="text-gray-600">Waiting for Dr. {item.main_doctor_name} to close the case</span>}
            </span>
            {item.kind === 'to_bill' ? <ToBill item={item} /> : <ToSee item={item} />}
          </li>
        ))}
      </ul>
    </section>
  )
}
