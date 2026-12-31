/**
 * HMS-R043: choose what to charge from the price list. The server sets the price from the patient's rate plan, so the
 * form sends the service and the quantity only. A charge may be typed only with the right to do so.
 */
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import { useHasRole } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'
import { billingService } from '@/services/clinicalService'
import { tariffService, type CatalogueItem } from '@/services/tariffService'
import type { Invoice, Visit } from '@/types/common'
import { rupees } from './money'

interface Charge { key: number; service?: CatalogueItem; description: string; amount: string; qty: string }

const field = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const rateOf = (c: Charge) => Number(c.service?.price ?? c.amount)
const valid = (c: Charge) => Number.isInteger(Number(c.qty)) && Number(c.qty) >= 1
  && (c.service?.price != null || Number(c.amount) > 0) && (!!c.service || !!c.description.trim())

export default function ChargesForm({ visit, openBill, onAdded }: { visit: Visit; openBill: Invoice | null; onAdded: (bill: Invoice) => void }) {
  const [charges, setCharges] = useState<Charge[]>([])
  const [discount, setDiscount] = useState('0')
  const [typed, setTyped] = useState('')
  const [q, setQ] = useState('')
  const next = useRef(1)
  const filled = useRef<string | null>(null)
  useEffect(() => { const t = setTimeout(() => setQ(typed.trim()), 250); return () => clearTimeout(t) }, [typed])

  const list = useQuery({ queryKey: ['tariff', 'catalogue', visit.id, q], queryFn: () => tariffService.catalogue(visit.id, q), placeholderData: old => old })
  const catalogue = list.data
  const mayType = !!catalogue?.may_type_charges

  // The doctor's fee is ready to bill, unless the bill has it already.
  const billed = !!openBill?.line_items?.some(li => li.source === 'consultation')
  const fee = catalogue?.items.find(s => s.doctor_id && s.doctor_id === visit.doctor_id && Number(s.price) > 0)
  const plan = catalogue ? catalogue.rate_plan_id ?? 'general' : null
  useEffect(() => {
    if (!plan || q || filled.current === plan) return
    filled.current = plan
    setCharges(billed || !fee ? [] : [{ key: next.current++, service: fee, description: '', amount: '', qty: '1' }])
  }, [plan, q, fee, billed])

  const add = (service?: CatalogueItem) => {
    const same = service && charges.find(c => c.service?.id === service.id)
    if (same) change(same.key, { qty: String(Number(same.qty || 0) + 1) })
    else setCharges(all => [...all, { key: next.current++, service, description: '', amount: '', qty: '1' }])
  }
  const change = (key: number, part: Partial<Charge>) => setCharges(all => all.map(c => c.key === key ? { ...c, ...part } : c))

  const subtotal = charges.reduce((sum, c) => sum + (valid(c) ? rateOf(c) * Number(c.qty) : 0), 0)
  const less = Number(discount) || 0
  const discountWrong = less < 0 || less > subtotal
  const save = useMutation({
    mutationFn: () => billingService.createInvoice({
      visit_id: visit.id,
      line_items: charges.map(c => c.service
        ? { service_id: c.service.id, qty: Number(c.qty), ...(c.service.price == null && { amount: Number(c.amount) }) }
        : { description: c.description.trim(), amount: Number(c.amount), qty: Number(c.qty) }),
      discount: less,
    }),
    onSuccess: onAdded,
  })

  return (
    <>
      <RatePlanChoice visit={visit} current={catalogue?.rate_plan_id ?? null} />
      <section className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
        <FormField label="Find a service">
          <input type="search" value={typed} onChange={e => setTyped(e.target.value)} placeholder="Name or code" autoComplete="off" className={field} />
        </FormField>
        <ListState list={list} isEmpty={!catalogue?.items.length} what="The price list"
          empty={<p className="text-sm text-gray-600">{q ? 'No service matches.' : 'The price list is empty. The hospital admin adds services under Services and Prices.'}</p>}>
          <ul aria-label="Services" className="max-h-56 divide-y divide-gray-100 overflow-y-auto rounded-lg border border-gray-200">
            {catalogue?.items.map(s => (
              <li key={s.id} className="flex items-center gap-3 px-3 py-2 text-sm">
                <span className="min-w-0 flex-1">{s.name} <span className="text-xs text-gray-600">{s.code}</span></span>
                <span>{s.price == null ? 'No price today' : rupees(s.price)}</span>
                <button type="button" aria-label={`Add ${s.name}`} disabled={s.price == null && !mayType} onClick={() => add(s)}
                  className="rounded-lg border border-gray-300 px-3 py-1 text-xs font-medium text-primary disabled:opacity-50">Add</button>
              </li>
            ))}
          </ul>
        </ListState>
        {mayType && <button type="button" onClick={() => add()} className="text-sm font-medium text-primary hover:underline">Type a charge that is not on the list</button>}
      </section>

      <section className="overflow-hidden rounded-xl border border-gray-200 bg-white">
        <h2 className="border-b border-gray-200 bg-gray-50 px-5 py-3 text-sm font-semibold text-gray-700">Charges to add</h2>
        {!charges.length && <p className="px-5 py-4 text-sm text-gray-600">Nothing chosen yet.</p>}
        <ul className="divide-y divide-gray-100">
          {charges.map((c, i) => (
            <li key={c.key} className="flex flex-wrap items-center gap-3 px-5 py-3 text-sm">
              {c.service
                ? <span className="min-w-0 flex-1">{c.service.name} <span className="text-xs text-gray-600">{c.service.code}{Number(c.service.gst_rate) > 0 && ` · GST ${Number(c.service.gst_rate)}%`}</span></span>
                : <input aria-label={`Charge, line ${i + 1}`} value={c.description} maxLength={200} onChange={e => change(c.key, { description: e.target.value })} placeholder="What it is for" className={`${field} min-w-40 !w-auto flex-1`} />}
              <input aria-label={`Quantity, line ${i + 1}`} type="number" min="1" step="1" value={c.qty} onChange={e => change(c.key, { qty: e.target.value })} className={`${field} !w-20`} />
              {c.service?.price != null
                ? <span className="w-28 text-right">{rupees(c.service.price)}</span>
                : <input aria-label={`Amount, line ${i + 1}`} type="number" min="0" step="0.01" value={c.amount} onChange={e => change(c.key, { amount: e.target.value })} placeholder="0.00" className={`${field} !w-28 text-right`} />}
              <button type="button" aria-label={`Remove line ${i + 1}`} onClick={() => setCharges(all => all.filter(x => x.key !== c.key))} className="px-1 text-lg leading-none text-gray-600 hover:text-red-700">×</button>
            </li>
          ))}
        </ul>
        <div className="space-y-2 border-t border-gray-200 bg-gray-50 px-5 py-4 text-sm">
          <div className="flex justify-between"><span>Subtotal</span><span>{rupees(subtotal)}</span></div>
          <div className="flex items-center justify-between">
            <label htmlFor="billing-discount">Discount (₹)</label>
            <input id="billing-discount" type="number" min="0" step="0.01" value={discount} onChange={e => setDiscount(e.target.value)} aria-invalid={discountWrong} className={`${field} !w-28 text-right`} />
          </div>
          {discountWrong && <p role="alert" className="text-red-700">The discount is more than the charges.</p>}
          <div className="flex justify-between border-t border-gray-200 pt-2 text-base font-semibold"><span>Total before GST</span><span>{rupees(Math.max(subtotal - less, 0))}</span></div>
          <p className="text-xs text-gray-600">GST is worked out for each line when the charges are added.</p>
        </div>
      </section>
      {save.isError && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{serverMessage(save.error, 'The charges were not added.')}</p>}
      <button type="button" onClick={() => save.mutate()} disabled={save.isPending || !charges.length || !charges.every(valid) || discountWrong}
        className="w-full rounded-lg bg-primary py-3 text-sm font-medium text-white hover:bg-primary/90 disabled:opacity-50">
        {save.isPending ? 'Adding…' : 'Add charges and go to payment'}
      </button>
    </>
  )
}

/** Which prices the patient pays. Shown only where the hospital has more than the general plan. */
function RatePlanChoice({ visit, current }: { visit: Visit; current: string | null }) {
  const qc = useQueryClient()
  const mayChange = useHasRole('billing_officer', 'hospital_admin')
  const { data: plans } = useQuery({ queryKey: ['tariff', 'plans', 'active'], queryFn: () => tariffService.plans() })
  const save = useMutation({
    mutationFn: (id: string) => tariffService.setVisitPlan(visit.id, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['tariff', 'catalogue', visit.id] }),
  })
  if (!plans || plans.length < 2) return null
  const value = current ?? plans.find(p => p.is_default)?.id ?? ''
  if (!mayChange) return <p className="text-sm text-gray-700">Rate plan: <strong>{plans.find(p => p.id === value)?.name ?? 'General'}</strong></p>
  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5">
      <FormField label="Rate plan of the patient">
        <select value={value} disabled={save.isPending} onChange={e => save.mutate(e.target.value)} className={field}>
          {plans.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </FormField>
      <p className="mt-1 text-xs text-gray-600">Changing it clears the charges below. Charges already on the bill keep their price.</p>
      {save.isError && <p role="alert" className="mt-1 text-sm text-red-700">{serverMessage(save.error, 'The rate plan was not changed.')}</p>}
    </div>
  )
}
