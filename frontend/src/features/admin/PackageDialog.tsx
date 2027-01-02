/** A-31 (HMS-R053): what a check-up package consists of. Packages already sold keep the parts they were sold with. */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Dialog from '@/components/shared/Dialog'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import { serverMessage } from '@/lib/serverMessage'
import { departmentService } from '@/services/clinicalService'
import { tariffService, type PackageDefinition, type PackagePart, type TariffService } from '@/services/tariffService'

const field = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const KIND: Record<string, string> = { lab: 'Lab test', procedure: 'Procedure', consultation: 'Consultation' }
const keyOf = (p: PackagePart) => p.service_id ?? p.department_id ?? p.name
/** A consultation without a doctor is not a part: the department is chosen instead. */
const fits = (s: TariffService) => s.category === 'procedure' || (s.category === 'lab' && !!s.lab_test_id) || (s.category === 'consultation' && !!s.doctor_id)

export default function PackageDialog({ service, onClose }: { service: TariffService; onClose: () => void }) {
  const saved = useQuery({ queryKey: ['tariff', 'package', service.id], queryFn: () => tariffService.package(service.id), staleTime: 0, gcTime: 0 })
  return (
    <Dialog label={`Parts of ${service.name}`} onClose={onClose} className="max-h-[90vh] w-full max-w-lg space-y-4 overflow-y-auto rounded-xl bg-white p-6 shadow-xl">
      <h2 className="text-lg font-semibold text-gray-900">Parts of {service.name}</h2>
      {saved.data ? <Parts service={service} start={saved.data} onClose={onClose} />
        : <ListState list={saved} isEmpty what="The parts" empty={null} />}
    </Dialog>
  )
}

function Parts({ service, start, onClose }: { service: TariffService; start: PackageDefinition; onClose: () => void }) {
  const qc = useQueryClient()
  const [parts, setParts] = useState(start.parts)
  const [days, setDays] = useState(String(start.valid_days))
  const [less, setLess] = useState(start.doctor_less != null)        // the doctor's part: an amount, or the usual fee less a percentage
  const [doctorPart, setDoctorPart] = useState(String(Number(start.doctor_less ?? start.doctor_amount)))
  const [typed, setTyped] = useState('')
  const [q, setQ] = useState('')
  useEffect(() => { const t = setTimeout(() => setQ(typed.trim()), 250); return () => clearTimeout(t) }, [typed])
  const found = useQuery({ queryKey: ['tariff', 'parts', q], queryFn: () => tariffService.services({ q, page: 1, page_size: 50 }), enabled: q.length > 1 })
  const departments = useQuery({ queryKey: ['departments', false], queryFn: () => departmentService.list() })
  const has = (id: string) => parts.some(p => keyOf(p) === id)
  const add = (part: PackagePart) => { setParts(all => [...all, part]); setTyped(''); setQ('') }
  const daysWrong = !(Number.isInteger(Number(days)) && Number(days) >= 1 && Number(days) <= 730)
  const amountWrong = !/^\d{1,7}(\.\d{1,2})?$/.test(doctorPart) || (less && Number(doctorPart) > 100)
  const qtyWrong = (p: PackagePart) => !(Number.isInteger(p.qty) && p.qty >= 1 && p.qty <= 20)
  const save = useMutation({
    mutationFn: () => tariffService.savePackage(service.id, { valid_days: Number(days), doctor_amount: less ? '0' : doctorPart, doctor_less: less ? doctorPart : null, parts }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['tariff'] }); onClose() },
  })
  const choices = (found.data ?? []).filter(s => fits(s) && !has(s.id)).slice(0, 8)
  return (
    <>
      <p className="text-sm text-gray-700">The patient pays one price for all of it. A change counts for new sales only.</p>
      {parts.length === 0 ? <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900">No parts yet. Until there are, HMS sells this as a plain charge and orders nothing.</p> : (
        <ul className="divide-y divide-gray-100 rounded-lg border border-gray-200">
          {parts.map(p => (
            <li key={keyOf(p)} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
              <span className="min-w-0 flex-1 text-gray-900">{p.name}<span className="block text-xs text-gray-600">{KIND[p.kind] ?? p.kind}</span></span>
              {p.kind !== 'lab' && (
                <input type="number" min="1" max="20" aria-label={`How many: ${p.name}`} aria-invalid={qtyWrong(p)} value={p.qty || ''}
                  onChange={e => setParts(all => all.map(x => x === p ? { ...x, qty: Number(e.target.value) } : x))} className="w-16 rounded-lg border border-gray-300 px-2 py-1 text-sm" />
              )}
              <button type="button" aria-label={`Remove ${p.name}`} onClick={() => setParts(all => all.filter(x => x !== p))} className="text-sm font-medium text-red-700 hover:underline">Remove</button>
            </li>
          ))}
        </ul>
      )}
      <FormField label="Add a lab test, a procedure or a doctor"><input type="search" value={typed} onChange={e => setTyped(e.target.value)} placeholder="Name or code" className={field} /></FormField>
      {q.length > 1 && (
        <ListState list={found} isEmpty={!choices.length} what="The price list" empty={<p className="text-sm text-gray-600">Nothing on the price list matches.</p>}>
          <ul className="divide-y divide-gray-100 rounded-lg border border-gray-200">
            {choices.map(s => (
              <li key={s.id}><button type="button" aria-label={`Add ${s.name}`} onClick={() => add({ service_id: s.id, qty: 1, kind: s.category, name: s.name })}
                className="w-full px-3 py-2 text-left text-sm hover:bg-gray-50">{s.name} <span className="text-xs text-gray-600">{KIND[s.category]}</span></button></li>
            ))}
          </ul>
        </ListState>
      )}
      <FormField label="Or a consultation with any doctor of a department">
        <select value="" onChange={e => { const d = departments.data?.find(x => x.id === e.target.value); if (d) add({ department_id: d.id, qty: 1, kind: 'consultation', name: `Consultation, ${d.name}` }) }} className={field}>
          <option value="">Choose a department</option>
          {departments.data?.filter(d => !has(d.id)).map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </FormField>
      <FormField label="Days the patient has for the consultations" error={daysWrong ? 'Enter 1 to 730 days.' : undefined}>
        <input type="number" min="1" max="730" value={days} onChange={e => setDays(e.target.value)} className={field} />
      </FormField>
      <FormField label="A consultant gets for each consultation">
        <select value={less ? 'less' : 'amount'} onChange={e => { setLess(e.target.value === 'less'); setDoctorPart('0') }} className={field}>
          <option value="amount">A fixed amount</option>
          <option value="less">The usual fee, reduced by a percentage</option>
        </select>
      </FormField>
      <FormField label={less ? 'Reduced by (%)' : 'Amount (₹)'} error={amountWrong ? (less ? 'Enter 0 to 100.' : 'Enter an amount, or 0.') : undefined}>
        <input inputMode="decimal" value={doctorPart} onChange={e => setDoctorPart(e.target.value.trim())} className={field} />
      </FormField>
      {save.error && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'The parts were not saved.')}</p>}
      <div className="flex justify-end gap-3">
        <button type="button" onClick={onClose} className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700">Cancel</button>
        <button type="button" disabled={save.isPending || daysWrong || amountWrong || parts.some(qtyWrong)} onClick={() => save.mutate()} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{save.isPending ? 'Saving…' : 'Save the parts'}</button>
      </div>
    </>
  )
}
