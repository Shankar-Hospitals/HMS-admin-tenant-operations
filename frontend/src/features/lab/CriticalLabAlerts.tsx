/**
 * HMS-R017: critical lab results that no doctor has acknowledged, on top of every page.
 * A doctor sees their own patients', and a colleague's once nobody has answered; so does the hospital admin.
 * The lab sees all of them and records who was told by phone.
 */
import { useHasRole } from '@/lib/roles'
import { useCallback, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle } from 'lucide-react'
import { useAuthStore } from '@/features/auth/authStore'
import { useWebSocket } from '@/hooks/useWebSocket'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { labCriticalService, type CriticalAlert } from '@/services/labCriticalService'
import { criticalText } from './criticalText'

const ROLES = ['doctor', 'lab_technician', 'hospital_admin']

export default function CriticalLabAlerts() {
  const allowed = useHasRole(...ROLES)
  const hasLab = useAuthStore(s => s.hasFeature('lab'))
  return allowed && hasLab ? <AlertList /> : null
}

function AlertList() {
  const qc = useQueryClient()
  const { data: alerts = [] } = useQuery({
    queryKey: ['lab-critical-alerts'],
    queryFn: labCriticalService.alerts,
    refetchInterval: 60_000,   // also brings escalated alerts, which no event announces
  })
  const refresh = useCallback(() => { void qc.invalidateQueries({ queryKey: ['lab-critical-alerts'] }) }, [qc])
  useWebSocket('lab:update', refresh)
  if (alerts.length === 0) return null
  return (
    <section aria-label="Critical lab results" className="max-h-[40vh] shrink-0 space-y-2 overflow-y-auto border-b-2 border-red-300 bg-red-50 px-4 py-3 sm:px-6">
      {alerts.map(alert => <AlertRow key={alert.id} alert={alert} onDone={refresh} />)}
    </section>
  )
}

function AlertRow({ alert, onDone }: { alert: CriticalAlert; onDone: () => void }) {
  const [text, setText] = useState('')
  const noteNeeded = alert.can_acknowledge && !alert.is_mine
  const { mutate, isPending, error } = useMutation({
    mutationFn: () => alert.can_acknowledge
      ? labCriticalService.acknowledge(alert.id, text.trim() || undefined)
      : labCriticalService.inform(alert.id, text.trim()),
    onSuccess: () => setText(''),
    onSettled: onDone,
  })
  const label = alert.can_acknowledge ? (noteNeeded ? 'What was done (required)' : 'What will be done (optional)') : 'Who was told by phone'
  const tooShort = alert.can_acknowledge ? noteNeeded && text.trim().length < 3 : text.trim().length < 2
  return (
    <div role="alert" className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-red-900">
      <AlertTriangle className="h-5 w-5 shrink-0 text-red-600" aria-hidden="true" />
      <div className="min-w-0 flex-1 basis-64">
        <p className="font-semibold">{alert.patient_name} ({alert.uhid}): {alert.values.map(criticalText).join('; ')}</p>
        <p className="text-xs">
          Verified {new Date(alert.created_at).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}
          {!alert.is_mine && ` · ${alert.doctor_name ? `Doctor: ${alert.doctor_name}` : 'No doctor assigned'}`}
          {alert.escalated && ' · Not acknowledged yet'}
          {alert.informed_name && ` · Lab told ${alert.informed_name}`}
        </p>
        {error && <p className="text-xs font-medium">{errorMessage(error, 'Could not be saved. Try again.')}</p>}
      </div>
      <input aria-label={label} placeholder={label} value={text} maxLength={alert.can_acknowledge ? 500 : 200}
        onChange={e => setText(e.target.value)} className="w-56 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-sm text-gray-900" />
      <button type="button" disabled={isPending || tooShort} onClick={() => mutate()}
        className="rounded-lg bg-red-700 px-3 py-1.5 font-medium text-white hover:bg-red-800 disabled:opacity-50">
        {alert.can_acknowledge ? 'Acknowledge' : 'Save'}
      </button>
    </div>
  )
}
