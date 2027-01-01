/** HMS-R045: whether pre-vitals can be skipped, by the patient's doctor or a nurse of the department. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { serverMessage } from '@/lib/serverMessage'
import { vitalsService } from '@/services/visitService'

const KEY = ['vitals-skip-rule']

export default function VitalsSkipCard() {
  const qc = useQueryClient()
  const { data: rule } = useQuery({ queryKey: KEY, queryFn: vitalsService.skipRule, retry: false })
  const save = useMutation({ mutationFn: vitalsService.saveSkipRule, onSuccess: saved => qc.setQueryData(KEY, saved) })
  if (!rule) return null
  return (
    <section aria-label="Skipping vitals" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">When care cannot wait for vitals</h2>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={rule.enabled} disabled={save.isPending} onChange={e => save.mutate({ enabled: e.target.checked })} />
        The patient&apos;s doctor or a nurse may send a patient on without vitals, with a reason
      </label>
      <p className="text-xs text-gray-600">Each case is recorded and shown on the chart. MIS reports count them by department, person and reason.</p>
      {save.isError && <p role="alert" className="text-xs text-red-700">{serverMessage(save.error, 'Could not save. Try again.')}</p>}
    </section>
  )
}
