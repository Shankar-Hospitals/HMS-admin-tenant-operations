/** Where patients go after the consultation (PF-1, HMS-R008): found by name, phone, UHID or token, never by an internal id. */
import { useHasRole } from '@/lib/roles'
import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { routingService, type RouteAction, type RouteTab, type RouteWorkItem } from '@/services/routingService'
import { useWorklist } from '@/hooks/useWorklist'
import LoadMore from '@/components/shared/LoadMore'
import { ViewOnlyBanner } from '@/components/shared/ViewOnlyBanner'
import ListState from '@/components/shared/ListState'
import StatusBadge from '@/components/shared/StatusBadge'
import PageHeader from '@/components/shared/PageHeader'

const TABS: { id: RouteTab; label: string; empty: string }[] = [
  { id: 'waiting', label: 'Waiting', empty: 'No patient is on the way.' },
  { id: 'arrived', label: 'Arrived', empty: 'No patient has arrived and is still being served.' },
  { id: 'not_arrived', label: 'Not arrived', empty: 'Every patient came in time.' },
]

const DESTINATIONS: Record<string, string> = { PHARMACY: 'Pharmacy', LAB: 'Laboratory', BILLING: 'Billing', EXIT: 'Exit' }

// These steps finish with the department's own work; the server refuses to complete them by hand.
const COMPLETES_WHEN: Record<string, string> = {
  PHARMACY: 'Completes when the medicine is dispensed', LAB: 'Completes when the results are verified', BILLING: 'Completes when the bill is paid',
}

// The roles that may open a prescription document (GET /prescriptions/{visit}/documents).
const PRESCRIPTION_ROLES = ['doctor', 'nurse', 'pharmacist', 'receptionist', 'hospital_admin']

function deadline(value?: string) {
  if (!value) return ''
  const minutes = Math.ceil((new Date(value).getTime() - Date.now()) / 60_000)
  return minutes <= 0 ? 'time is up' : `${minutes} min left`
}

function actionLabel(action: RouteAction, step: RouteWorkItem) {
  if (action === 'present') return step.status === 'NOT_PRESENTED' ? 'Patient is here now' : 'Confirm arrival'
  return action === 'start' ? 'Start service' : 'Complete service'
}

function errorText(error: unknown, fallback: string) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : fallback
}

export default function PatientRoutingPage() {
  const opensPrescription = useHasRole(...PRESCRIPTION_ROLES)
  const qc = useQueryClient()
  const [tab, setTab] = useState<RouteTab>('waiting')
  const [text, setText] = useState('')
  const [search, setSearch] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setSearch(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text])

  const list = useWorklist(['routing-steps', search || tab],
    paging => routingService.worklist({ ...(search ? { q: search } : { tab }), ...paging }), { refetchInterval: 30_000 })

  const action = useMutation({
    mutationFn: ({ step, action }: { step: RouteWorkItem; action: RouteAction }) => routingService[action](step.id),
    onSettled: () => qc.invalidateQueries({ queryKey: ['routing-steps'] }),
  })
  const print = useMutation({
    mutationFn: async (step: RouteWorkItem) => {
      const documents = await routingService.listPrescriptionDocuments(step.visit_id)
      const document = documents.find(item => item.is_current) ?? documents.at(-1)
      if (!document) throw new Error('none')
      const url = URL.createObjectURL(await routingService.downloadPrescription(step.visit_id, document.version))
      window.open(url, '_blank', 'noopener,noreferrer')
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
    },
  })
  const act = (step: RouteWorkItem, name: RouteAction) => { print.reset(); action.mutate({ step, action: name }) }
  const problem = action.error ? errorText(action.error, 'This could not be saved. Please try again.')
    : print.error ? errorText(print.error, 'There is no printable prescription for this patient.') : ''

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <PageHeader title="Patient Routing" note="Where patients go after the consultation, and who has not come yet." />
      <ViewOnlyBanner />

      <div>
        <label htmlFor="routing-search" className="mb-1 block text-sm font-medium text-gray-700">Find a patient</label>
        <input id="routing-search" type="search" value={text} onChange={e => setText(e.target.value)} autoComplete="off"
          placeholder="Name, phone, UHID or token number" className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
      </div>

      {search ? (
        <p className="text-sm text-gray-600">Matching patients from the last 30 days. Clear the search to go back to today&apos;s lists.</p>
      ) : (
        <div role="tablist" aria-label="Patients" className="flex gap-2 border-b border-gray-200">
          {TABS.map(t => (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
              className={`-mb-px border-b-2 px-4 py-2 text-sm font-medium ${tab === t.id ? 'border-primary text-primary' : 'border-transparent text-gray-600 hover:text-gray-900'}`}>
              {t.label}
            </button>
          ))}
        </div>
      )}

      {problem && <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{problem}</p>}

      <ListState list={list} isEmpty={list.items.length === 0} empty={
        <p className="rounded-xl border border-gray-200 bg-white p-8 text-center text-sm text-gray-500">
          {search ? `No patient matches “${search}”.` : TABS.find(t => t.id === tab)?.empty}
        </p>
      }>
        <ul className="space-y-3">
          {list.items.map(step => (
            <li key={step.id} className="flex flex-col gap-3 rounded-xl border border-gray-200 bg-white p-4 md:flex-row md:items-center">
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-gray-900">{step.patient_name}</span>
                  <StatusBadge kind="route" status={step.status} />
                </p>
                <p className="mt-1 text-xs text-gray-600">
                  {[step.uhid, step.token_no != null && `Token ${step.token_no}`, step.doctor_name && `Dr. ${step.doctor_name.replace(/^dr\.?\s+/i, '')}`].filter(Boolean).join(' · ')}
                </p>
              </div>
              <p className="text-sm text-gray-700">
                {DESTINATIONS[step.destination] ?? step.destination}
                {step.status === 'AWAITING_PATIENT' && <span className="text-xs text-gray-500"> · {deadline(step.presentation_deadline_at)}</span>}
                {step.pay_first && <span className="block text-xs font-medium text-amber-800">Tests not paid yet: billing desk first</span>}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {step.status === 'IN_SERVICE' && COMPLETES_WHEN[step.destination] && <span className="text-xs text-gray-600">{COMPLETES_WHEN[step.destination]}</span>}
                {step.destination === 'PHARMACY' && opensPrescription && (
                  <button type="button" onClick={() => { action.reset(); print.mutate(step) }} disabled={print.isPending}
                    className="rounded-lg border border-gray-300 px-3 py-1.5 text-xs font-medium text-gray-700 disabled:opacity-50">Print prescription</button>
                )}
                {step.actions.map(name => (
                  <button key={name} type="button" onClick={() => act(step, name)} disabled={action.isPending}
                    className="rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50">{actionLabel(name, step)}</button>
                ))}
              </div>
            </li>
          ))}
        </ul>
      </ListState>
      <LoadMore list={list} label="Show more patients" />
    </div>
  )
}
