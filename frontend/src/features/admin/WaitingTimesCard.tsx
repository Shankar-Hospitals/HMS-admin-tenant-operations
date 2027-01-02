/** HMS-R051: how long pharmacy, lab and billing wait for a patient before showing "did not come". */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { routingService, type WaitingTimes } from '@/services/routingService'

const KEY = ['waiting-times']
const FIELDS = [['minutes', 'All departments'], ['pharmacy', 'Pharmacy'], ['lab', 'Lab'], ['billing', 'Billing']] as const
type Typed = Record<keyof WaitingTimes, string>

const typed = (data: WaitingTimes) => Object.fromEntries(FIELDS.map(([name]) => [name, data[name]?.toString() ?? ''])) as Typed
const allowed = (value: string) => /^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= 1440

export default function WaitingTimesCard() {
  const qc = useQueryClient()
  const { data, isError } = useQuery({ queryKey: KEY, queryFn: routingService.waitingTimes, retry: false })
  const [form, setForm] = useState<Typed | null>(null)
  useEffect(() => { if (data) setForm(typed(data)) }, [data])
  const save = useMutation({
    mutationFn: routingService.saveWaitingTimes,
    onSuccess: saved => qc.setQueryData(KEY, saved),
  })
  if (!form && !isError) return null
  const wrong = form != null && FIELDS.some(([name]) => (name === 'minutes' || form[name] !== '') && !allowed(form[name]))
  const changed = form != null && data != null && FIELDS.some(([name]) => form[name] !== typed(data)[name])
  const submit = () => form && save.mutate(Object.fromEntries(FIELDS.map(([name]) => [name, form[name] === '' ? null : Number(form[name])])) as unknown as WaitingTimes)
  return (
    <section aria-label="Waiting time for patients" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">Waiting time for patients</h2>
      <p className="text-gray-600">
        Minutes after the consultation until Patient Routing shows that the patient did not come. Nothing is cancelled: a patient who comes later is still served.
      </p>
      {!form && <p role="alert" className="text-red-700">The waiting times could not be loaded.</p>}
      {form && (
        <form noValidate onSubmit={e => { e.preventDefault(); submit() }} className="space-y-3">
          <div className="flex flex-wrap items-end gap-3">
            {FIELDS.map(([name, label]) => (
              <label key={name} className="text-gray-700">{label}
                <input type="number" inputMode="numeric" min={1} max={1440} value={form[name]}
                  placeholder={name === 'minutes' ? undefined : form.minutes}
                  onChange={e => { save.reset(); setForm({ ...form, [name]: e.target.value }) }}
                  className="mt-1 block w-28 rounded-md border border-gray-300 px-3 py-2" />
              </label>
            ))}
            <button type="submit" disabled={wrong || !changed || save.isPending}
              className="rounded-md bg-blue-600 px-4 py-2 font-medium text-white disabled:opacity-50">{save.isPending ? 'Saving…' : 'Save'}</button>
          </div>
          {wrong && <p role="alert" className="text-xs text-red-700">Enter whole minutes from 1 to 1440. Only the three departments may be left empty.</p>}
          <p className="text-xs text-gray-500">
            An empty department uses the time for all departments. For the lab, add the time it takes to pay for the tests first.
            A change counts for patients sent from now on, in this branch.
          </p>
          {save.isSuccess && !changed && <p role="status" className="text-xs text-green-700">Saved.</p>}
          {save.isError && <p role="alert" className="text-xs text-red-700">{errorMessage(save.error, 'Could not save the waiting times.')}</p>}
        </form>
      )}
    </section>
  )
}
