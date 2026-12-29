/** HMS-R029: one line per thing a hospital needs before it can start, with where to enter it. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { CheckCircle2, MinusCircle, XCircle } from 'lucide-react'
import ListState from '@/components/shared/ListState'
import { setupChecklistService, type SetupItem } from '@/services/setupChecklistService'

const useSetup = () => useQuery({ queryKey: ['setup-checklist'], queryFn: setupChecklistService.get, staleTime: 0 })

/** `where` is shown when there is no page of its own. */
const ITEMS: Record<string, { label: string; to?: string; where?: string }> = {
  doctors: { label: 'Doctors', to: '/admin/doctors' },
  schedules: { label: 'Clinic hours', to: '/admin/doctors/schedules' },
  tariffs: { label: 'Fees and prices', to: '/admin/doctors', where: 'Consultation fees are on the doctor. Other prices have no page yet; ask your HMS support.' },
  icd10: { label: 'Diagnosis list (ICD-10)' },
  formulary: { label: 'Medicines doctors may prescribe', to: '/admin/pharmacy', where: 'Products and Formulary tabs' },
  stock: { label: 'Pharmacy stock', to: '/admin/pharmacy/goods-receipts' },
  lab_tests: { label: 'Lab tests', where: 'There is no page for this yet; ask your HMS support.' },
  privacy_notice: { label: 'Privacy notice', to: '/admin/branding', where: 'Under "Privacy notice"' },
  messages: { label: 'Patient messages', to: '/admin/message-templates', where: 'The SMS or WhatsApp account itself is under Integrations.' },
  payments: { label: 'Online payments', to: '/admin/integrations' },
}

const STATES = {
  ready: { text: 'Ready', Icon: CheckCircle2, colour: 'text-green-700' },
  missing: { text: 'Not ready', Icon: XCircle, colour: 'text-red-700' },
  not_used: { text: 'Not used', Icon: MinusCircle, colour: 'text-gray-500' },
}

function LoadDiagnoses() {
  const qc = useQueryClient()
  const load = useMutation({
    mutationFn: setupChecklistService.loadIcd10,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['setup-checklist'] }),
    meta: { failed: 'The diagnosis list could not be loaded. Try again.' },
  })
  if (load.data) return <p role="status" className="text-sm text-gray-600">{load.data.added.toLocaleString('en-IN')} codes added.</p>
  return (
    <button type="button" onClick={() => load.mutate()} disabled={load.isPending} className="text-sm font-medium text-primary hover:underline disabled:opacity-50">
      {load.isPending ? 'Loading…' : 'Load the standard list'}
    </button>
  )
}

function Row({ item }: { item: SetupItem }) {
  const { label, to, where } = ITEMS[item.key] ?? { label: item.key }
  const { text, Icon, colour } = STATES[item.state]
  const missing = item.state === 'missing'
  return (
    <li className="flex flex-wrap items-start gap-3 px-4 py-3">
      <Icon aria-hidden className={`mt-0.5 h-5 w-5 shrink-0 ${colour}`} />
      <div className="min-w-0 flex-1">
        <p className="font-medium text-gray-900">{label} <span className={`ml-1 text-sm font-normal ${colour}`}>{text}</span></p>
        <p className="text-sm text-gray-600">{item.detail}</p>
        {missing && where && <p className="text-xs text-gray-500">{where}</p>}
      </div>
      {item.key === 'icd10' && <LoadDiagnoses />}
      {to && item.state !== 'not_used' && (
        <Link to={to} className="text-sm font-medium text-primary hover:underline" aria-label={`Open ${label}`}>Open</Link>
      )}
    </li>
  )
}

export default function SetupChecklistPage() {
  const list = useSetup()
  const items = list.data?.items ?? []
  const missing = items.filter(i => i.state === 'missing').length
  return (
    <div className="mx-auto max-w-3xl space-y-4 p-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Setup checklist</h1>
        <p className="text-sm text-gray-600">What this hospital needs before it sees its first patient.</p>
      </div>
      <ListState list={list} isEmpty={items.length === 0} empty={null} what="The checklist">
        <p role="status" className={`rounded-lg px-4 py-3 text-sm font-medium ${missing ? 'bg-red-50 text-red-800' : 'bg-green-50 text-green-800'}`}>
          {missing ? `${missing} of ${items.length} items are not ready.` : 'Everything is ready.'}
        </p>
        <ul className="divide-y divide-gray-100 rounded-xl border border-gray-200 bg-white">
          {items.map(item => <Row key={item.key} item={item} />)}
        </ul>
      </ListState>
    </div>
  )
}

/** On the admin's dashboard, only while something is missing. */
export function SetupNotice() {
  const missing = useSetup().data?.items.filter(i => i.state === 'missing').length ?? 0
  if (!missing) return null
  return (
    <p className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      Hospital setup: {missing} {missing === 1 ? 'item is' : 'items are'} not ready. <Link to="/admin/setup" className="font-medium underline">Open the checklist</Link>
    </p>
  )
}
