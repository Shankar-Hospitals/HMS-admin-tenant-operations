/** HMS-R043: the hospital's price list. Services with their prices over time, rate plans, and the rules billing follows. */
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import Dialog from '@/components/shared/Dialog'
import { useAuthStore } from '@/features/auth/authStore'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import CardDialog from './CardDialog'
import PackageDialog from './PackageDialog'
import ListTable from '@/components/shared/ListTable'
import LoadMore from '@/components/shared/LoadMore'
import PageHeader from '@/components/shared/PageHeader'
import { rupees } from '@/features/billing/money'
import { useWorklist } from '@/hooks/useWorklist'
import { localDay } from '@/lib/localDay'
import { serverMessage } from '@/lib/serverMessage'
import { departmentService } from '@/services/clinicalService'
import { tariffService, type RatePlan, type ServicePrice, type TariffService, type TypedCharges } from '@/services/tariffService'
import type { Department, PaymentRule } from '@/types/common'

const CATEGORIES: Record<string, string> = { consultation: 'Consultation', lab: 'Lab test', procedure: 'Procedure', package: 'Package', card: 'Health card', pharmacy: 'Pharmacy' }
const PLAN_TYPES: Record<string, string> = { corporate: 'Company', staff: 'Staff', senior: 'Senior citizens', insurance: 'Insurance', other: 'Other', general: 'General' }
const TABS = [['services', 'Services and prices'], ['plans', 'Rate plans'], ['rules', 'Billing rules']] as const
type Tab = typeof TABS[number][0]

const field = 'w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm'
const cell = 'px-4 py-3'
const primary = 'rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50'
const plain = 'rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700'
const link = 'text-sm font-medium text-primary hover:underline'
const day = (value: string) => new Date(`${value}T00:00:00`).toLocaleDateString('en-IN', { dateStyle: 'medium' })
const tomorrow = () => { const d = new Date(); d.setDate(d.getDate() + 1); return localDay(d) }

export default function TariffPage() {
  const [tab, setTab] = useState<Tab>('services')
  return (
    <div className="max-w-5xl space-y-5 p-6">
      <PageHeader title="Services and prices" note="Bills take their prices from here. A new price applies from the day you choose; bills already made do not change." />
      <div role="tablist" aria-label="Price list" className="flex gap-2 border-b border-gray-200">
        {TABS.map(([id, name]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            className={`border-b-2 px-3 py-2 text-sm font-medium ${tab === id ? 'border-primary text-primary' : 'border-transparent text-gray-600 hover:text-gray-900'}`}>{name}</button>
        ))}
      </div>
      {tab === 'services' ? <Services /> : tab === 'plans' ? <Plans /> : <Rules />}
    </div>
  )
}

const Refused = ({ error, fallback }: { error: unknown; fallback: string }) => error ? <p role="alert" className="text-sm text-red-700">{serverMessage(error, fallback)}</p> : null

function FormDialog({ title, onClose, onSubmit, saving, disabled, submit = 'Save', close = 'Cancel', children }: {
  title: string; onClose: () => void; onSubmit: () => void; saving: boolean; disabled: boolean; submit?: string; close?: string; children: ReactNode
}) {
  const send = (e: FormEvent) => { e.preventDefault(); if (!disabled && !saving) onSubmit() }
  return (
    <Dialog label={title} onClose={saving ? undefined : onClose} className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-xl bg-white p-6 shadow-xl">
      <form noValidate onSubmit={send} className="space-y-4">
        <h2 className="text-lg font-semibold text-gray-900">{title}</h2>
        {children}
        <div className="flex justify-end gap-3">
          <button type="button" onClick={onClose} disabled={saving} className={plain}>{close}</button>
          <button type="submit" disabled={disabled || saving} className={primary}>{saving ? 'Saving…' : submit}</button>
        </div>
      </form>
    </Dialog>
  )
}

// ── services ──────────────────────────────────────────────────────────────────

function Services() {
  const [typed, setTyped] = useState('')
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [inactive, setInactive] = useState(false)
  const [editing, setEditing] = useState<TariffService | 'new' | null>(null)
  const [pricing, setPricing] = useState<TariffService | null>(null)
  const [packing, setPacking] = useState<TariffService | null>(null)
  useEffect(() => { const t = setTimeout(() => setQ(typed.trim()), 250); return () => clearTimeout(t) }, [typed])
  const list = useWorklist(['tariff', 'services', q, category, inactive], paging =>
    tariffService.services({ q, ...(category && { category }), include_inactive: inactive, ...paging }))
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-48 flex-1"><FormField label="Find a service"><input type="search" value={typed} onChange={e => setTyped(e.target.value)} placeholder="Name or code" className={field} /></FormField></div>
        <FormField label="Kind">
          <select value={category} onChange={e => setCategory(e.target.value)} className={field}>
            <option value="">All</option>
            {Object.entries(CATEGORIES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </FormField>
        <label className="flex items-center gap-2 py-2 text-sm text-gray-700"><input type="checkbox" checked={inactive} onChange={e => setInactive(e.target.checked)} /> Show switched off</label>
        <button type="button" onClick={() => setEditing('new')} className={primary}>Add a service</button>
      </div>
      <ListState list={list} isEmpty={!list.items.length} empty={<p className="py-6 text-center text-sm text-gray-600">{q || category ? 'No service matches.' : 'No services yet.'}</p>}>
        <div className="overflow-hidden rounded-xl border border-gray-200 bg-white">
          <ListTable actions className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs text-gray-600"><tr>{['Service', 'Code', 'Kind', 'GST', 'Price today', 'Actions'].map(h => <th key={h} className={`${cell} font-medium`}>{h}</th>)}</tr></thead>
            <tbody className="divide-y divide-gray-100">
              {list.items.map(s => (
                <tr key={s.id}>
                  <td className={`${cell} font-medium text-gray-900`}>{s.name}{!s.is_active && <span className="ml-2 text-xs font-normal text-gray-600">Switched off</span>}</td>
                  <td className={cell}>{s.code}</td><td className={cell}>{CATEGORIES[s.category] ?? s.category}</td><td className={cell}>{Number(s.gst_rate)}%</td>
                  <td className={cell}>{s.price == null ? 'No price' : rupees(s.price)}</td>
                  <td className={`${cell} space-x-3 whitespace-nowrap`}>
                    <button type="button" aria-label={`Prices of ${s.name}`} onClick={() => setPricing(s)} className={link}>Prices</button>
                    {s.category === 'package' && <button type="button" aria-label={`Parts of ${s.name}`} onClick={() => setPacking(s)} className={link}>Parts</button>}
                    {s.category === 'card' && <button type="button" aria-label={`What ${s.name} gives`} onClick={() => setPacking(s)} className={link}>What it gives</button>}
                    <button type="button" aria-label={`Edit ${s.name}`} onClick={() => setEditing(s)} className={link}>Edit</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </ListTable>
        </div>
        <LoadMore list={list} label="Show more services" />
      </ListState>
      {editing && <ServiceDialog service={editing === 'new' ? null : editing} onClose={() => setEditing(null)} onAdded={s => { setEditing(null); setPricing(s) }} />}
      {pricing && <PricesDialog service={pricing} onClose={() => setPricing(null)} />}
      {packing?.category === 'card' && <CardDialog service={packing} onClose={() => setPacking(null)} />}
      {packing?.category === 'package' && <PackageDialog service={packing} onClose={() => setPacking(null)} />}
    </div>
  )
}

function ServiceDialog({ service, onClose, onAdded }: { service: TariffService | null; onClose: () => void; onAdded: (s: TariffService) => void }) {
  const qc = useQueryClient()
  const [form, setForm] = useState({ code: service?.code ?? '', name: service?.name ?? '', category: service?.category ?? 'procedure', gst_rate: String(Number(service?.gst_rate ?? 0)), sac_hsn: service?.sac_hsn ?? '', is_active: service?.is_active ?? true })
  const set = (part: Partial<typeof form>) => setForm(f => ({ ...f, ...part }))
  const linked = service?.doctor_id ? 'doctor' : service?.lab_test_id ? 'lab test' : null
  const gstWrong = form.gst_rate === '' || !(Number(form.gst_rate) >= 0 && Number(form.gst_rate) <= 100)
  const save = useMutation({
    mutationFn: () => {
      const tax = { gst_rate: form.gst_rate, sac_hsn: form.sac_hsn.trim() || null }
      if (!service) return tariffService.addService({ code: form.code.trim(), name: form.name.trim(), category: form.category, ...tax })
      return tariffService.updateService(service.id, linked ? tax : { name: form.name.trim(), is_active: form.is_active, ...tax })
    },
    onSuccess: saved => { qc.invalidateQueries({ queryKey: ['tariff'] }); if (service) onClose(); else onAdded(saved) },
  })
  return (
    <FormDialog title={service ? `Edit ${service.name}` : 'Add a service'} onClose={onClose} onSubmit={() => save.mutate()} saving={save.isPending}
      submit={service ? 'Save' : 'Save and set the price'} disabled={!form.code.trim() || !form.name.trim() || gstWrong}>
      {linked && <p className="text-sm text-gray-700">The name and whether it is in use follow the {linked}.</p>}
      <FormField label="Name"><input value={form.name} maxLength={200} disabled={!!linked} onChange={e => set({ name: e.target.value })} className={field} /></FormField>
      {!service && (
        <div className="grid gap-3 sm:grid-cols-2">
          <FormField label="Code (shown on bills)"><input value={form.code} maxLength={60} onChange={e => set({ code: e.target.value })} className={field} /></FormField>
          <FormField label="Kind">
            <select value={form.category} onChange={e => set({ category: e.target.value })} className={field}>{Object.entries(CATEGORIES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
          </FormField>
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <FormField label="GST (%)" error={gstWrong ? 'Enter 0 to 100.' : undefined}><input type="number" min="0" max="100" step="0.01" value={form.gst_rate} onChange={e => set({ gst_rate: e.target.value })} className={field} /></FormField>
        <FormField label="SAC or HSN code (optional)"><input value={form.sac_hsn} maxLength={10} onChange={e => set({ sac_hsn: e.target.value })} className={field} /></FormField>
      </div>
      {service && !linked && <label className="flex items-center gap-2 text-sm text-gray-700"><input type="checkbox" checked={form.is_active} onChange={e => set({ is_active: e.target.checked })} /> In use</label>}
      <Refused error={save.error} fallback="The service was not saved." />
    </FormDialog>
  )
}

const when = (p: ServicePrice, today: string) => p.effective_from > today ? 'Starts later' : p.effective_to && p.effective_to < today ? 'Ended' : 'In force'

function PricesDialog({ service, onClose }: { service: TariffService; onClose: () => void }) {
  const qc = useQueryClient()
  const prices = useQuery({ queryKey: ['tariff', 'prices', service.id], queryFn: () => tariffService.prices(service.id) })
  const plans = useQuery({ queryKey: ['tariff', 'plans', 'all'], queryFn: () => tariffService.plans(true) })
  const active = plans.data?.filter(p => p.is_active) ?? []
  const [plan, setPlan] = useState('')
  const [price, setPrice] = useState('')
  const [picked, setPicked] = useState<string | null>(null)
  const chosen = plan || active.find(p => p.is_default)?.id || ''
  const today = localDay()
  const from = picked ?? (prices.data?.length ? tomorrow() : today)
  const priceWrong = price !== '' && !(Number(price) >= 0)
  const dayWrong = !from || from < today
  const save = useMutation({
    mutationFn: () => tariffService.changePrice(service.id, { rate_plan_id: chosen, price, effective_from: from }),
    onSuccess: () => { setPrice(''); qc.invalidateQueries({ queryKey: ['tariff'] }) },
  })
  return (
    <FormDialog title={`Prices of ${service.name}`} onClose={onClose} onSubmit={() => save.mutate()} saving={save.isPending} submit="Set the price" close="Close" disabled={!chosen || price === '' || priceWrong || dayWrong}>
      <ListState list={prices} isEmpty={!prices.data?.length} what="The price history" empty={<p className="text-sm text-gray-600">No price yet. Until it has one, only billing can charge it.</p>}>
        <ListTable className="w-full text-sm">
          <thead className="text-left text-xs text-gray-600"><tr>{['Rate plan', 'Price', 'From', 'Until', 'State'].map(h => <th key={h} className="py-1 pr-3 font-medium">{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-gray-100">
            {[...(prices.data ?? [])].sort((a, b) => b.effective_from.localeCompare(a.effective_from)).map(p => (
              <tr key={p.id}>
                <td className="py-2 pr-3">{plans.data?.find(x => x.id === p.rate_plan_id)?.name ?? '…'}{p.facility_id && ' (one branch only)'}</td>
                <td className="py-2 pr-3">{rupees(p.price)}</td><td className="py-2 pr-3">{day(p.effective_from)}</td>
                <td className="py-2 pr-3">{p.effective_to ? day(p.effective_to) : 'No end'}</td><td className="py-2">{when(p, today)}</td>
              </tr>
            ))}
          </tbody>
        </ListTable>
      </ListState>
      <h3 className="border-t border-gray-200 pt-4 font-semibold text-gray-900">New price</h3>
      {active.length > 1 && (
        <FormField label="Rate plan"><select value={chosen} onChange={e => setPlan(e.target.value)} className={field}>{active.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></FormField>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <FormField label="Price before GST (₹)" error={priceWrong ? 'Enter 0 or more.' : undefined}><input type="number" min="0" step="0.01" value={price} onChange={e => { setPrice(e.target.value); save.reset() }} className={field} /></FormField>
        <FormField label="Applies from" error={dayWrong ? 'Choose today or a later day.' : undefined}><input type="date" min={today} value={from} onChange={e => setPicked(e.target.value)} className={field} /></FormField>
      </div>
      <p className="text-xs text-gray-600">The price before it ends the day before. A price planned for later stays.</p>
      {save.isSuccess && <p role="status" className="text-sm text-green-800">The price is set.</p>}
      <Refused error={save.error ?? plans.error} fallback="The price was not set." />
    </FormDialog>
  )
}

// ── rate plans ────────────────────────────────────────────────────────────────

function Plans() {
  const qc = useQueryClient()
  const [editing, setEditing] = useState<RatePlan | 'new' | null>(null)
  const list = useQuery({ queryKey: ['tariff', 'plans', 'all'], queryFn: () => tariffService.plans(true) })
  const toggle = useMutation({ mutationFn: (p: RatePlan) => tariffService.updatePlan(p.id, { is_active: !p.is_active }), onSuccess: () => qc.invalidateQueries({ queryKey: ['tariff'] }) })
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-gray-700">A patient on a rate plan pays its price. Where the plan has none, the general price applies. Billing chooses the plan on the patient&apos;s bill.</p>
        <button type="button" onClick={() => setEditing('new')} className={primary}>Add a rate plan</button>
      </div>
      <Refused error={toggle.error} fallback="The rate plan was not changed." />
      <ListState list={list} isEmpty={!list.data?.length} empty={<p className="text-sm text-gray-600">No rate plans yet.</p>}>
        <div className="overflow-hidden rounded-xl border border-gray-200 bg-white">
          <ListTable actions className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs text-gray-600"><tr>{['Rate plan', 'Code', 'For', 'State', 'Actions'].map(h => <th key={h} className={`${cell} font-medium`}>{h}</th>)}</tr></thead>
            <tbody className="divide-y divide-gray-100">
              {list.data?.map(p => (
                <tr key={p.id}>
                  <td className={`${cell} font-medium text-gray-900`}>{p.name}</td><td className={cell}>{p.code}</td><td className={cell}>{PLAN_TYPES[p.plan_type] ?? p.plan_type}</td>
                  <td className={cell}>{p.is_default ? 'Used for everyone else' : p.is_active ? 'In use' : 'Switched off'}</td>
                  <td className={`${cell} space-x-3 whitespace-nowrap`}>
                    <button type="button" aria-label={`Rename ${p.name}`} onClick={() => setEditing(p)} className={link}>Rename</button>
                    {!p.is_default && <button type="button" aria-label={`${p.is_active ? 'Switch off' : 'Switch on'} ${p.name}`} disabled={toggle.isPending} onClick={() => toggle.mutate(p)} className={link}>{p.is_active ? 'Switch off' : 'Switch on'}</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </ListTable>
        </div>
      </ListState>
      {editing && <PlanDialog plan={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    </div>
  )
}

function PlanDialog({ plan, onClose }: { plan: RatePlan | null; onClose: () => void }) {
  const qc = useQueryClient()
  const [name, setName] = useState(plan?.name ?? '')
  const [code, setCode] = useState('')
  const [type, setType] = useState('corporate')
  const save = useMutation({
    mutationFn: () => plan ? tariffService.updatePlan(plan.id, { name: name.trim() }) : tariffService.addPlan({ name: name.trim(), code: code.trim(), plan_type: type }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['tariff'] }); onClose() },
  })
  return (
    <FormDialog title={plan ? `Rename ${plan.name}` : 'Add a rate plan'} onClose={onClose} onSubmit={() => save.mutate()} saving={save.isPending} disabled={!name.trim() || (!plan && !code.trim())}>
      <FormField label="Name"><input value={name} maxLength={200} onChange={e => setName(e.target.value)} className={field} /></FormField>
      {!plan && <FormField label="Short code"><input value={code} maxLength={32} onChange={e => setCode(e.target.value)} className={field} /></FormField>}
      {!plan && (
        <FormField label="For"><select value={type} onChange={e => setType(e.target.value)} className={field}>{Object.entries(PLAN_TYPES).filter(([id]) => id !== 'general').map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></FormField>
      )}
      <Refused error={save.error} fallback="The rate plan was not saved." />
    </FormDialog>
  )
}

// ── billing rules ─────────────────────────────────────────────────────────────

const PAYMENT_RULES: Record<PaymentRule, string> = {
  warn: 'Warn the doctor',
  block: 'Must pay before the doctor calls them in',
  off: 'Say nothing',
}

function Rules() {
  const qc = useQueryClient()
  const rules = useQuery({ queryKey: ['tariff', 'rules'], queryFn: tariffService.rules })
  const departments = useQuery({ queryKey: ['departments', false], queryFn: () => departmentService.list() })
  const saveTyped = useMutation({ mutationFn: (rule: Parameters<typeof tariffService.saveRules>[0]) => tariffService.saveRules(rule), onSuccess: () => qc.invalidateQueries({ queryKey: ['tariff'] }) })
  const saveOnline = useMutation({ mutationFn: tariffService.saveRules, onSuccess: () => qc.invalidateQueries({ queryKey: ['tariff'] }) })
  const onlinePayments = useAuthStore(state => state.hasFeature('razorpay'))
  const saveLab = useMutation({ mutationFn: tariffService.saveRules, onSuccess: () => qc.invalidateQueries({ queryKey: ['tariff'] }) })
  const lab = useAuthStore(state => state.hasFeature('lab'))
  const savePayment = useMutation({
    mutationFn: ({ id, rule }: { id: string; rule: PaymentRule }) => departmentService.update(id, { payment_rule: rule }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['departments'] }),
  })
  return (
    <div className="max-w-2xl space-y-5">
      <section className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
        <h2 className="font-semibold text-gray-900">Charges that are not on the price list</h2>
        <ListState list={rules} isEmpty={!rules.data} what="This setting" empty={null}>
          <FormField label="Who may type a charge, or another price">
            <select value={rules.data?.typed_charges} disabled={saveTyped.isPending} onChange={e => saveTyped.mutate({ typed_charges: e.target.value as TypedCharges })} className={field}>
              <option value="billing">Billing and hospital admins only</option>
              <option value="counter">Reception too</option>
            </select>
          </FormField>
        </ListState>
        <Refused error={saveTyped.error} fallback="The setting was not saved." />
      </section>
      {onlinePayments && (
        <section className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
          <h2 className="font-semibold text-gray-900">Refunds of money that was paid online</h2>
          <ListState list={rules} isEmpty={!rules.data} what="This setting" empty={null}>
            <FormField label="Who sends the money back">
              <select value={rules.data?.online_refunds} disabled={saveOnline.isPending} onChange={e => saveOnline.mutate({ online_refunds: e.target.value as 'manual' | 'automatic' })} className={field}>
                <option value="manual">Billing, by hand in Razorpay</option>
                <option value="automatic">HMS, as soon as the credit note is saved</option>
              </select>
            </FormField>
          </ListState>
          <p className="text-sm text-gray-700">HMS uses the account that took the payment. A refund that Razorpay refuses waits on the Billing page under To return.</p>
          <Refused error={saveOnline.error} fallback="The setting was not saved." />
        </section>
      )}
      {lab && (
        <section className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
          <h2 className="font-semibold text-gray-900">Payment for lab tests</h2>
          <ListState list={rules} isEmpty={!rules.data} what="This setting" empty={null}>
            <FormField label="When the lab may start">
              <select value={rules.data?.lab_payment} disabled={saveLab.isPending} onChange={e => saveLab.mutate({ lab_payment: e.target.value as 'first' | 'later' })} className={field}>
                <option value="first">After the tests are paid at the billing desk</option>
                <option value="later">At once, the tests are billed when the results are verified</option>
              </select>
            </FormField>
          </ListState>
          <p className="text-sm text-gray-700">Lab tests are on a bill of their own. Emergency patients are never held back.</p>
          <Refused error={saveLab.error} fallback="The setting was not saved." />
        </section>
      )}
      <section className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
        <h2 className="font-semibold text-gray-900">When the bill is not paid before the doctor</h2>
        <p className="text-sm text-gray-700">This looks at the hospital bill of the visit, not at pharmacy bills. Emergency patients are never held back.</p>
        <ListState list={departments} isEmpty={!departments.data?.length} what="The departments" empty={<p className="text-sm text-gray-600">No departments yet.</p>}>
          <div className="grid gap-3 sm:grid-cols-2">
            {departments.data?.map((d: Department) => (
              <FormField key={d.id} label={d.name}>
                <select value={d.payment_rule ?? 'warn'} disabled={savePayment.isPending} onChange={e => savePayment.mutate({ id: d.id, rule: e.target.value as PaymentRule })} className={field}>
                  {Object.entries(PAYMENT_RULES).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                </select>
              </FormField>
            ))}
          </div>
        </ListState>
        <Refused error={savePayment.error} fallback="The rule was not saved." />
      </section>
    </div>
  )
}
