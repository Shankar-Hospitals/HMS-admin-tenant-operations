/** HMS-R018: whether whoever typed lab results may also verify them. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { labCriticalService, type LabVerificationSettings } from '@/services/labCriticalService'

const KEY = ['lab-verification-settings']
const NIGHT = { alone_from: '20:00', alone_to: '08:00' }

export default function LabVerificationCard() {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: KEY, queryFn: labCriticalService.verification, retry: false })
  const save = useMutation({
    mutationFn: labCriticalService.saveVerification,
    onSuccess: saved => qc.setQueryData(KEY, saved),
  })
  if (!data) return null
  const alone = data.alone_from != null
  const change = (part: Partial<LabVerificationSettings>) => save.mutate({ ...data, ...part })
  return (
    <section aria-label="Lab verification" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">Lab verification</h2>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={data.second_person} disabled={save.isPending} onChange={e => change({ second_person: e.target.checked })} />
        A second person must verify lab results
      </label>
      {data.second_person && (
        <div className="flex flex-wrap items-center gap-3 pl-6">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={alone} disabled={save.isPending}
              onChange={e => change(e.target.checked ? NIGHT : { alone_from: null, alone_to: null })} />
            One person may do both at night
          </label>
          {alone && (['alone_from', 'alone_to'] as const).map(name => (
            <label key={name} className="flex items-center gap-2">
              {name === 'alone_from' ? 'from' : 'to'}
              <input type="time" key={data[name]} defaultValue={data[name] ?? ''} disabled={save.isPending}
                onBlur={e => { if (e.target.value && e.target.value !== data[name]) change({ [name]: e.target.value }) }}
                className="rounded border border-gray-300 px-2 py-1" />
            </label>
          ))}
        </div>
      )}
      {save.isError && <p role="alert" className="text-xs text-red-700">{errorMessage(save.error, 'Could not save. The two times must differ.')}</p>}
    </section>
  )
}
