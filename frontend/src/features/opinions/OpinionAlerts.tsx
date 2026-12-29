/** A-64: at the top of the doctor's page. Opinions asked of me, and answers on my patients. */
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import { useWebSocket } from '@/hooks/useWebSocket'
import { opinionService } from '@/services/opinionService'
import { useAuthStore } from '@/features/auth/authStore'
import { askedName, statusText, useRefreshOpinions } from './opinionHelpers'

export default function OpinionAlerts({ onOpenVisit }: { onOpenVisit: (visitId: string) => void }) {
  const isDoctor = useAuthStore(s => s.user?.role) === 'doctor'
  const refresh = useRefreshOpinions()
  const { data: incoming = [] } = useQuery({ queryKey: ['opinions', 'incoming'], queryFn: opinionService.incoming, refetchInterval: 60_000, enabled: isDoctor })
  const { data: mine = [] } = useQuery({ queryKey: ['opinions', 'mine'], queryFn: opinionService.mine, refetchInterval: 60_000, enabled: isDoctor })
  const refreshSoon = useRefreshSoon(refresh)
  // Most visit updates have nothing to do with an opinion.
  useWebSocket('visit:update', data => { if ((data as { opinion_id?: string }).opinion_id) refreshSoon() })
  const toAnswer = incoming.filter(o => o.status !== 'ANSWERED')
  const urgent = toAnswer.filter(o => o.urgency === 'urgent').length
  const back = mine.filter(o => o.status === 'ANSWERED' || o.status === 'DECLINED')
  if (toAnswer.length === 0 && back.length === 0) return null
  return (
    <div className="space-y-2">
      {toAnswer.length > 0 && (
        <Link to="/doctor/opinions" role="status"
          className={`block rounded-lg border px-4 py-2 text-sm font-medium ${urgent ? 'border-red-300 bg-red-50 text-red-800' : 'border-blue-200 bg-blue-50 text-blue-900'}`}>
          {toAnswer.length === 1 ? '1 opinion is' : `${toAnswer.length} opinions are`} asked of you{urgent ? `, ${urgent} urgent` : ''}. Open the list
        </Link>
      )}
      {back.map(o => (
        <button key={o.id} type="button" onClick={() => onOpenVisit(o.visit_id)}
          className={`block w-full rounded-lg border px-4 py-2 text-left text-sm ${o.visit_needed === 'urgent' ? 'border-red-300 bg-red-50 text-red-800 hover:bg-red-100' : 'border-emerald-200 bg-emerald-50 text-emerald-900 hover:bg-emerald-100'}`}>
          <span className="font-semibold">{o.patient_name}</span> {o.uhid} · {askedName(o)}: {statusText(o)}
        </button>
      ))}
    </div>
  )
}
