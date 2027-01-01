/** HMS-R053: what a health card gives. Cards already sold keep the terms they were sold with. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Dialog from '@/components/shared/Dialog'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import { serverMessage } from '@/lib/serverMessage'
import { tariffService, type CardTerms, type TariffService } from '@/services/tariffService'

const field = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const FIELDS = [
  ['months', 'Valid for (months)', 1, 120], ['consultation_percent', 'Off consultations (%)', 0, 100],
  ['lab_percent', 'Off lab tests (%)', 0, 100], ['free_consultations', 'Free consultations', 0, 365],
] as const
const whole = (name: string) => name === 'months' || name === 'free_consultations'

export default function CardDialog({ service, onClose }: { service: TariffService; onClose: () => void }) {
  const saved = useQuery({ queryKey: ['tariff', 'card', service.id], queryFn: () => tariffService.card(service.id), staleTime: 0, gcTime: 0 })
  return (
    <Dialog label={`What ${service.name} gives`} onClose={onClose} className="max-h-[90vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-xl bg-white p-6 shadow-xl">
      <h2 className="text-lg font-semibold text-gray-900">What {service.name} gives</h2>
      {saved.isSuccess ? <Terms service={service} start={saved.data} onClose={onClose} /> : <ListState list={saved} isEmpty what="The card" empty={null} />}
    </Dialog>
  )
}

function Terms({ service, start, onClose }: { service: TariffService; start: CardTerms | null; onClose: () => void }) {
  const qc = useQueryClient()
  const [form, setForm] = useState<Record<string, string>>({
    months: String(start?.months ?? 12), consultation_percent: String(Number(start?.consultation_percent ?? 0)),
    lab_percent: String(Number(start?.lab_percent ?? 0)), free_consultations: String(start?.free_consultations ?? 0),
  })
  const wrong = (name: string, min: number, max: number) => {
    const n = Number(form[name])
    return form[name] === '' || !(n >= min && n <= max) || (whole(name) && !Number.isInteger(n))
  }
  const nothing = ['consultation_percent', 'lab_percent', 'free_consultations'].every(name => Number(form[name]) === 0)
  const save = useMutation({
    mutationFn: () => tariffService.saveCard(service.id, {
      months: Number(form.months), consultation_percent: form.consultation_percent, lab_percent: form.lab_percent, free_consultations: Number(form.free_consultations) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['tariff'] }); onClose() },
  })
  return (
    <form noValidate onSubmit={e => { e.preventDefault(); save.mutate() }} className="space-y-4">
      <p className="text-sm text-gray-700">For one patient. HMS lowers the bills by itself while the card is valid, never medicines. A change counts for new sales only.</p>
      <div className="grid gap-3 sm:grid-cols-2">
        {FIELDS.map(([name, label, min, max]) => (
          <FormField key={name} label={label} error={wrong(name, min, max) ? `Enter ${min} to ${max}.` : undefined}>
            <input type="number" min={min} max={max} step={whole(name) ? 1 : 0.01} value={form[name]} onChange={e => setForm(f => ({ ...f, [name]: e.target.value }))} className={field} />
          </FormField>
        ))}
      </div>
      {nothing && <p className="text-sm text-amber-900">This card gives nothing yet.</p>}
      {save.error && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'The card was not saved.')}</p>}
      <div className="flex justify-end gap-3">
        <button type="button" onClick={onClose} className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700">Cancel</button>
        <button type="submit" disabled={save.isPending || nothing || FIELDS.some(([name, , min, max]) => wrong(name, min, max))} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{save.isPending ? 'Saving…' : 'Save'}</button>
      </div>
    </form>
  )
}
