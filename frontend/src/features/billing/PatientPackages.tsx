/** HMS-R053, billing desk: the health cards and check-up packages of a patient. Nothing is shown when there are none. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import StatusBadge from '@/components/shared/StatusBadge'
import { localDay } from '@/lib/localDay'
import { useHasRole } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { tariffService, type SoldCard, type SoldPackage } from '@/services/tariffService'

const day = (value: string) => new Date(value.length > 10 ? value : `${value}T00:00:00`).toLocaleDateString('en-IN', { dateStyle: 'medium' })
const field = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'

export default function PatientPackages({ patientId }: { patientId: string }) {
  return <><Cards patientId={patientId} /><Packages patientId={patientId} /></>
}

const percent = (value: string) => `${Number(value)}%`

function Cards({ patientId }: { patientId: string }) {
  const list = useQuery({ queryKey: ['billing', 'cards', patientId], queryFn: () => tariffService.cardsOf(patientId) })
  const cards = list.data ?? []
  if (!cards.length && !list.isError) return null
  return (
    <section aria-label="Health cards" className="rounded-xl border border-gray-200 bg-white">
      <h2 className="border-b border-gray-100 bg-gray-50 px-4 py-3 text-sm font-semibold text-gray-700">Health cards</h2>
      <ListState list={list} isEmpty={!cards.length} what="The patient's health cards" empty={null}>
        <ul className="divide-y divide-gray-100">{cards.map(c => <Card key={c.id} card={c} />)}</ul>
      </ListState>
    </section>
  )
}

function Card({ card }: { card: SoldCard }) {
  const gives = [
    Number(card.consultation_percent) > 0 && `${percent(card.consultation_percent)} off consultations`,
    Number(card.lab_percent) > 0 && `${percent(card.lab_percent)} off lab tests`,
    card.free_consultations > 0 && `${card.free_left} of ${card.free_consultations} free consultations left`,
  ].filter(Boolean).join(', ')
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm">
      <p className="font-medium text-gray-900">{card.name}<span className="block text-xs font-normal text-gray-600">{day(card.valid_from)} to {day(card.valid_until)}. {gives}.</span></p>
      <StatusBadge kind="card" status={card.state} />
    </li>
  )
}

function Packages({ patientId }: { patientId: string }) {
  const list = useQuery({ queryKey: ['billing', 'packages', patientId], queryFn: () => tariffService.soldTo(patientId) })
  const sold = list.data ?? []
  if (!sold.length && !list.isError) return null
  return (
    <section aria-label="Check-up packages" className="rounded-xl border border-gray-200 bg-white">
      <h2 className="border-b border-gray-100 bg-gray-50 px-4 py-3 text-sm font-semibold text-gray-700">Check-up packages</h2>
      <ListState list={list} isEmpty={!sold.length} what="The patient's packages" empty={null}>
        <ul className="divide-y divide-gray-100">{sold.map(p => <Package key={p.id} sold={p} />)}</ul>
      </ListState>
    </section>
  )
}

function Package({ sold }: { sold: SoldPackage }) {
  const qc = useQueryClient()
  const mayExtend = useHasRole('billing_officer', 'hospital_admin')
  const [open, setOpen] = useState(false)
  const [until, setUntil] = useState('')
  const [reason, setReason] = useState('')
  const parts = sold.parts.filter(p => p.state !== 'cancelled')
  const done = parts.filter(p => p.state === 'done').length
  const waiting = parts.some(p => p.kind === 'consultation' && p.state === 'open')
  const extend = useMutation({
    mutationFn: () => tariffService.extendPackage(sold.id, until, reason.trim()),
    onSuccess: () => { setOpen(false); qc.invalidateQueries({ queryKey: ['billing', 'packages'] }) },
  })
  return (
    <li className="space-y-2 px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium text-gray-900">{sold.name}<span className="block text-xs font-normal text-gray-600">Sold {day(sold.sold_at)}. {done} of {parts.length} parts done.</span></p>
        <StatusBadge kind="package" status={sold.state} />
      </div>
      {sold.state === 'unpaid' && <p className="text-xs text-amber-900">Nothing of it starts before the bill is paid in full.</p>}
      {sold.state !== 'ended' && (
        <ul className="space-y-1">
          {sold.parts.map((p, i) => <li key={i} className="flex items-center justify-between gap-3"><span className="min-w-0 text-gray-700">{p.name}</span><StatusBadge kind="packagePart" status={p.state} /></li>)}
        </ul>
      )}
      {sold.state !== 'ended' && waiting && (
        <p className={`text-xs ${sold.expired ? 'text-red-700' : 'text-gray-600'}`}>
          {sold.expired ? `The time for the consultations ended on ${day(sold.valid_until)}.` : `Consultations can start until ${day(sold.valid_until)}. Give the patient a token with the doctor, without a fee.`}
          {mayExtend && !open && <> <button type="button" onClick={() => { setUntil(sold.expired ? localDay() : sold.valid_until); setOpen(true) }} className="font-medium text-primary underline">Change the date</button></>}
        </p>
      )}
      {open && (
        <form noValidate onSubmit={e => { e.preventDefault(); extend.mutate() }} className="space-y-3 rounded-lg bg-gray-50 p-3">
          <FormField label="Last day to start a consultation"><input type="date" min={localDay()} value={until} onChange={e => setUntil(e.target.value)} className={field} /></FormField>
          <FormField label="Reason"><input value={reason} maxLength={500} onChange={e => setReason(e.target.value)} className={field} /></FormField>
          {extend.error && <p role="alert" className="text-sm text-red-700">{serverMessage(extend.error, 'The date was not changed.')}</p>}
          <div className="flex gap-3">
            <button type="submit" disabled={extend.isPending || !until || until < localDay() || reason.trim().length < 3} className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">Save the date</button>
            <button type="button" onClick={() => setOpen(false)} className="rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700">Cancel</button>
          </div>
        </form>
      )}
    </li>
  )
}
