/** HMS-R045: whether pre-vitals can be skipped, and which nurses may do it. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { serverMessage } from '@/lib/serverMessage'
import { userService } from '@/services/clinicalService'
import { vitalsService } from '@/services/visitService'

const KEY = ['vitals-skip-rule']

export default function VitalsSkipCard() {
  const qc = useQueryClient()
  const { data: rule } = useQuery({ queryKey: KEY, queryFn: vitalsService.skipRule, retry: false })
  const { data: nurses } = useQuery({ queryKey: ['staff-users', 'nurse'], queryFn: () => userService.list({ role: 'nurse' }) })
  const save = useMutation({ mutationFn: vitalsService.saveSkipRule, onSuccess: saved => qc.setQueryData(KEY, saved) })
  if (!rule || !nurses) return null
  // A nurse who has left is dropped from the list at the next change; the server accepts nurses only.
  const change = (part: Partial<typeof rule>) => {
    const next = { ...rule, ...part }
    save.mutate({ ...next, nurse_ids: next.nurse_ids.filter(id => nurses.some(n => n.id === id)) })
  }
  return (
    <section aria-label="Skipping vitals" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">When care cannot wait for vitals</h2>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={rule.enabled} disabled={save.isPending} onChange={e => change({ enabled: e.target.checked })} />
        The patient&apos;s doctor may see a patient without vitals, with a reason
      </label>
      {rule.enabled && (
        <fieldset className="pl-6 space-y-2" disabled={save.isPending}>
          <legend className="mb-1 text-gray-700">These senior nurses may also send a patient on without vitals:</legend>
          {nurses.length === 0 && <p className="text-gray-600">There is no nurse yet.</p>}
          {nurses.map(n => (
            <label key={n.id} className="flex items-center gap-2">
              <input type="checkbox" checked={rule.nurse_ids.includes(n.id)}
                onChange={e => change({ nurse_ids: e.target.checked ? [...rule.nurse_ids, n.id] : rule.nurse_ids.filter(id => id !== n.id) })} />
              {n.full_name}
            </label>
          ))}
        </fieldset>
      )}
      <p className="text-xs text-gray-600">Each case is recorded and shown on the chart. MIS reports count them by department, person and reason.</p>
      {save.isError && <p role="alert" className="text-xs text-red-700">{serverMessage(save.error, 'Could not save. Try again.')}</p>}
    </section>
  )
}
