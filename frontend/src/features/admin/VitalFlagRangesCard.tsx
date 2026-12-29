/**
 * A-49: the hospital's abnormal-vitals ranges. A value below "low" or above "high" shows a red marker on the
 * nurse and doctor queues and the consultation; it never blocks saving. Empty turns that bound off.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { vitalsService, type VitalFlagRanges } from '@/services/visitService'
import ListTable from '@/components/shared/ListTable'

const LABELS: Record<string, string> = {
  spo2: 'SpO2 (%)', bp_systolic: 'Systolic BP (mmHg)', bp_diastolic: 'Diastolic BP (mmHg)', pulse: 'Pulse (bpm)',
  temperature: 'Temperature (°C)', respiratory_rate: 'Respiratory rate (/min)', blood_glucose: 'Blood glucose (mg/dL)',
}

type Draft = Record<string, { low: string; high: string }>

const toDraft = (r: VitalFlagRanges): Draft =>
  Object.fromEntries(Object.entries(r).map(([k, v]) => [k, { low: v.low?.toString() ?? '', high: v.high?.toString() ?? '' }]))

export default function VitalFlagRangesCard() {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['vital-flag-ranges'], queryFn: vitalsService.flagRanges })
  const [draft, setDraft] = useState<Draft>({})
  useEffect(() => { if (data) setDraft(toDraft(data)) }, [data])
  const save = useMutation({
    mutationFn: () => vitalsService.setFlagRanges(Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, {
      low: v.low.trim() === '' ? null : Number(v.low), high: v.high.trim() === '' ? null : Number(v.high),
    }]))),
    onSuccess: ranges => { qc.setQueryData(['vital-flag-ranges'], ranges); setDraft(toDraft(ranges)) },
  })
  const set = (field: string, key: 'low' | 'high', value: string) =>
    setDraft(d => ({ ...d, [field]: { ...d[field], [key]: value } }))
  const error = (save.error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail

  return (
    <section aria-label="Abnormal vitals ranges" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">Abnormal vitals ranges</h2>
      <p className="text-gray-600">Flag a value below Low or above High. Leave a box empty to turn that limit off.</p>
      <ListTable cards={false} className="text-sm">
        <thead><tr className="text-left text-gray-500"><th className="pr-4 font-medium">Vital</th><th className="pr-2 font-medium">Low</th><th className="font-medium">High</th></tr></thead>
        <tbody>
          {Object.keys(draft).map(field => (
            <tr key={field}>
              <td className="pr-4 py-1">{LABELS[field] ?? field}</td>
              <td className="pr-2"><input aria-label={`${LABELS[field] ?? field} low`} type="number" step="any" value={draft[field].low}
                onChange={e => set(field, 'low', e.target.value)} className="w-24 rounded border border-gray-300 px-2 py-1" /></td>
              <td><input aria-label={`${LABELS[field] ?? field} high`} type="number" step="any" value={draft[field].high}
                onChange={e => set(field, 'high', e.target.value)} className="w-24 rounded border border-gray-300 px-2 py-1" /></td>
            </tr>
          ))}
        </tbody>
      </ListTable>
      <div className="flex items-center gap-2">
        <button type="button" disabled={save.isPending || !data} onClick={() => save.mutate()}
          className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Save ranges</button>
        {save.isSuccess && <span role="status" className="text-xs text-emerald-700">Saved</span>}
        {save.isError && <span role="alert" className="text-xs text-red-700">{typeof error === 'string' ? error : 'Could not save the ranges.'}</span>}
      </div>
    </section>
  )
}
