import { useState } from 'react'
import type { PharmacyDispenseItem } from '@/services/pharmacyService'
import type { PharmacyQueueItem } from '@/types/common'
import { lineProblem, owed, type LineChoice } from './supplyPlan'
import ListTable from '@/components/shared/ListTable'

const quantity = (value: string | number | null | undefined) => String(Number(value || 0))
const expiry = (value?: string | null) => value ? `${value.slice(5, 7)}/${value.slice(0, 4)}` : 'no expiry date'
const cell = 'px-3 py-3 align-top'
const input = 'w-20 rounded-md border border-slate-300 px-2 py-1.5 text-right font-mono text-sm outline-none focus:border-teal-600 focus:ring-2 focus:ring-teal-100'

interface Props {
  lines: PharmacyDispenseItem[]
  medicines: PharmacyQueueItem['medicines']
  /** Set while the pharmacist can still choose; without it the table shows what was decided. */
  choices?: Record<string, LineChoice>
  onChoose: (id: string, choice: LineChoice) => void
  onSubstitute: (line: PharmacyDispenseItem, productId: string, reason: string) => void
  substituting: boolean
}

/** Each medicine of the order: prescribed, stock by batch, price, what to give and what is bought outside. */
export default function DispenseLines({ lines, medicines, choices, onChoose, onSubstitute, substituting }: Props) {
  return (
    <div className="overflow-hidden rounded-lg border border-slate-200">
      <ListTable className="w-full lg:min-w-[44rem] text-sm">
        <thead className="border-b border-slate-200 bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
          <tr>
            <th className={cell}>Medicine</th><th className={`${cell} text-right`}>Prescribed</th>
            <th className={cell}>{choices ? 'In stock (first expiry first)' : 'Batch'}</th><th className={`${cell} text-right`}>MRP</th>
            <th className={`${cell} text-right`}>{choices ? 'Give' : 'Given'}</th><th className={`${cell} text-right`}>Buys outside</th>
          </tr>
        </thead>
        <tbody>
          {lines.map(line => {
            const name = line.prescribed_name_snapshot
            const choice = choices?.[line.id]
            const problem = choice && lineProblem(line, choice)
            const rest = owed(line, choice)
            const sig = medicines?.find(medicine => (medicine.medicine ?? medicine.name) === name)
            const batches = line.batches ?? []
            const inStock = Number(line.in_stock || 0)
            return (
              <tr key={line.id} className="border-b border-slate-100 last:border-0">
                <td className={cell}>
                  <p className="font-medium text-slate-900">{name}</p>
                  {sig && <p className="mt-0.5 text-xs text-slate-500">{[sig.dose, sig.route, sig.frequency, sig.duration].filter(Boolean).join(' · ')}</p>}
                  {line.substitute_name && <p className="mt-0.5 text-xs font-medium text-teal-800">Giving {line.substitute_name} instead</p>}
                  {line.manufacturer && <p className="mt-0.5 text-xs text-slate-500">{line.manufacturer}</p>}
                  {line.is_controlled_drug && <p className="mt-0.5 text-xs font-medium text-amber-800">Controlled medicine: full quantity or none</p>}
                  {choice && <Substitute line={line} busy={substituting} onSubstitute={onSubstitute} />}
                  {problem ? <p role="alert" className="mt-1 text-xs font-medium text-rose-700">{problem}</p>
                    : rest > 0 && <p className="mt-1 text-xs font-medium text-amber-800">{rest} still owed{choice && <>
                      {' '}<button type="button" className="underline hover:text-amber-950" aria-label={`Patient buys the rest of ${name} outside`}
                        onClick={() => onChoose(line.id, { ...choice, outside: String(Number(choice.outside || 0) + rest) })}>Patient buys it outside</button></>}</p>}
                </td>
                <td className={`${cell} text-right font-mono`}>{quantity(line.prescribed_quantity)}</td>
                <td className={cell}>
                  {batches.length > 0 ? batches.map(batch => <p key={batch.batch_number} className="whitespace-nowrap text-slate-700">
                    <span className="font-mono">{quantity(batch.quantity)}</span> · {batch.batch_number} · {expiry(batch.expiry_date)}</p>)
                    : choice ? <p className="text-rose-700">{line.prescribed_medicine_product_id ? 'Out of stock' : 'Not in the medicine list'}</p> : <span className="text-slate-400">None</span>}
                </td>
                <td className={`${cell} text-right font-mono`}>{batches.map(batch => <p key={batch.batch_number}>{batch.mrp ? `₹${Number(batch.mrp).toFixed(2)}` : 'no price'}</p>)}</td>
                <td className={`${cell} text-right`}>
                  {choice ? <input type="number" min={0} step="any" className={input} aria-label={`Quantity of ${name} to give`} value={choice.give} disabled={inStock <= 0}
                    onChange={event => onChoose(line.id, { ...choice, give: event.target.value })} />
                    : <span className="font-mono text-teal-700">{quantity(line.internal_confirmed_quantity)}</span>}
                </td>
                <td className={`${cell} text-right`}>
                  {choice ? <input type="number" min={0} step="any" className={input} aria-label={`Quantity of ${name} bought outside`} value={choice.outside}
                    onChange={event => onChoose(line.id, { ...choice, outside: event.target.value })} />
                    : <span className="font-mono text-amber-800">{quantity(line.outside_purchase_quantity)}</span>}
                </td>
              </tr>
            )
          })}
        </tbody>
      </ListTable>
    </div>
  )
}

function Substitute({ line, busy, onSubstitute }: { line: PharmacyDispenseItem; busy: boolean; onSubstitute: Props['onSubstitute'] }) {
  const [productId, setProductId] = useState('')
  const [reason, setReason] = useState('')
  const options = (line.substitutes ?? []).filter(option => Number(option.in_stock) > 0)
  if (line.substitute_name) {
    return <button type="button" disabled={busy} className="mt-1 text-xs font-medium text-teal-700 underline disabled:opacity-50"
      onClick={() => onSubstitute(line, line.prescribed_medicine_product_id ?? '', 'Back to the prescribed medicine')}>Give the prescribed medicine</button>
  }
  if (line.no_substitution_applied) return <p className="mt-0.5 text-xs text-slate-500">The doctor does not allow a substitute</p>
  if (options.length === 0) return null
  return (
    <details className="mt-1 text-xs">
      <summary className="cursor-pointer font-medium text-teal-700">Give an equal medicine instead</summary>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <select value={productId} onChange={event => setProductId(event.target.value)} aria-label={`Medicine to give instead of ${line.prescribed_name_snapshot}`} className="rounded-md border border-slate-300 px-2 py-1.5">
          <option value="">Choose a medicine</option>
          {options.map(option => <option key={option.medicine_product_id} value={option.medicine_product_id}>{option.name} ({quantity(option.in_stock)} in stock)</option>)}
        </select>
        <input value={reason} onChange={event => setReason(event.target.value)} aria-label={`Reason for replacing ${line.prescribed_name_snapshot}`} placeholder="Reason" maxLength={200} className="rounded-md border border-slate-300 px-2 py-1.5" />
        <button type="button" disabled={busy || !productId || !reason.trim()} onClick={() => onSubstitute(line, productId, reason.trim())} className="rounded-md border border-teal-600 px-2 py-1.5 font-semibold text-teal-700 hover:bg-teal-50 disabled:opacity-50">Replace</button>
      </div>
    </details>
  )
}
