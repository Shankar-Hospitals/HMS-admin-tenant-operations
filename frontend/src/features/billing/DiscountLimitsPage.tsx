/** HMS-R042: how much discount each counter role may give on its own. More than that goes to Billing approvals. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { billingService, type DiscountLimit } from '@/services/clinicalService'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import PageHeader from '@/components/shared/PageHeader'
import { ROLE_LABELS } from '@/lib/roles'
import { serverMessage } from '@/lib/serverMessage'

const ROLES = ['receptionist', 'billing_officer']

export default function DiscountLimitsPage() {
  const list = useQuery({ queryKey: ['billing', 'discount-limits'], queryFn: billingService.discountLimits })
  return (
    <div className="max-w-2xl space-y-4 p-6">
      <PageHeader title="Discount limits" note="A discount within both limits applies at once. Anything above waits in Billing approvals. Hospital admins have no limit." />
      <ListState list={list} isEmpty={!list.data} empty={null}>
        <div className="space-y-4">
          {ROLES.map(role => <LimitForm key={role} role={role} limit={list.data?.find(l => l.role === role)} />)}
        </div>
      </ListState>
    </div>
  )
}

function LimitForm({ role, limit }: { role: string; limit?: DiscountLimit }) {
  const qc = useQueryClient()
  const [percent, setPercent] = useState(String(Number(limit?.max_percent ?? 0)))
  const [amount, setAmount] = useState(String(Number(limit?.max_amount ?? 0)))
  const save = useMutation({
    mutationFn: () => billingService.setDiscountLimit(role, { max_percent: percent, max_amount: amount }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['billing', 'discount-limits'] }),
  })
  const percentWrong = percent === '' || !(Number(percent) >= 0 && Number(percent) <= 100)
  const amountWrong = amount === '' || !(Number(amount) >= 0)
  const name = ROLE_LABELS[role]
  const field = 'w-full rounded-lg border border-gray-300 px-3 py-2 text-sm'
  return (
    <form aria-label={name} noValidate onSubmit={e => { e.preventDefault(); if (!percentWrong && !amountWrong) save.mutate() }} className="space-y-3 rounded-xl border border-gray-200 bg-white p-5">
      <h2 className="font-semibold text-gray-900">{name}</h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <FormField label="Largest part of the bill (%)" error={percentWrong ? 'Enter 0 to 100.' : undefined}>
          <input type="number" min="0" max="100" step="0.01" value={percent} onChange={e => { setPercent(e.target.value); save.reset() }} className={field} />
        </FormField>
        <FormField label="Largest amount on one bill (₹)" error={amountWrong ? 'Enter 0 or more.' : undefined}>
          <input type="number" min="0" step="0.01" value={amount} onChange={e => { setAmount(e.target.value); save.reset() }} className={field} />
        </FormField>
      </div>
      {!percentWrong && !amountWrong && (Number(percent) === 0 || Number(amount) === 0) && <p className="text-sm text-gray-600">With 0, every discount by this role waits for approval.</p>}
      {save.isError && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'The limit was not saved.')}</p>}
      {save.isSuccess && <p role="status" className="text-sm text-green-800">Saved.</p>}
      <button type="submit" disabled={save.isPending || percentWrong || amountWrong} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{save.isPending ? 'Saving…' : 'Save'}</button>
    </form>
  )
}
