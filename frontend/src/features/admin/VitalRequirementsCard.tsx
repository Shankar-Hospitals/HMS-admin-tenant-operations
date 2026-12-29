/**
 * HMS-R037: which vitals each department asks for. A rule is for one department or for all, with or without an age
 * range; the closest one applies. Without rules every vital is required. Allergies are always asked.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { departmentService } from '@/services/clinicalService'
import { vitalsService } from '@/services/visitService'
import { ALL_REQUIRED, ALL_VITALS, VITAL_NAMES, type VitalLevel, type VitalRule } from '@/lib/vitalRequirements'

const LEVELS: [VitalLevel, string][] = [['required', 'Required'], ['optional', 'Optional'], ['hidden', 'Not asked']]
const NEW_RULE: VitalRule = { department_id: null, age_from: null, age_to: null, levels: ALL_REQUIRED }
const box = 'rounded border border-gray-300 px-2 py-1 text-sm'
const age = (value: string) => (value.trim() === '' ? null : Number(value))

export default function VitalRequirementsCard() {
  const qc = useQueryClient()
  const { data, isError } = useQuery({ queryKey: ['vital-rules'], queryFn: vitalsService.rules })
  const { data: departments = [] } = useQuery({ queryKey: ['departments'], queryFn: () => departmentService.list() })
  const [rules, setRules] = useState<VitalRule[]>([])
  useEffect(() => { if (data) setRules(data) }, [data])
  const save = useMutation({
    mutationFn: () => vitalsService.setRules(rules),
    onSuccess: saved => { qc.setQueryData(['vital-rules'], saved); setRules(saved) },
  })
  const change = (index: number, part: Partial<VitalRule>) => {
    save.reset()
    setRules(current => current.map((rule, i) => (i === index ? { ...rule, ...part } : rule)))
  }
  const unsaved = JSON.stringify(rules) !== JSON.stringify(data ?? [])
  const detail = (save.error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail

  return (
    <section aria-label="Vitals each department asks for" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">Vitals each department asks for</h2>
      <p className="text-gray-600">
        Without a rule, every vital is required. The head of each department should agree to its set. A required measurement
        that could not be taken needs a reason from the nurse. Allergies are always asked.
      </p>
      {isError && <p role="alert" className="text-red-700">The rules could not be loaded.</p>}
      {rules.map((rule, index) => {
        const n = index + 1
        return (
          <fieldset key={index} className="rounded-lg border border-gray-200 p-3 space-y-3">
            <legend className="px-1 font-medium text-gray-700">Rule {n}</legend>
            <div className="flex flex-wrap items-end gap-3">
              <label className="text-xs font-medium text-gray-600">Department
                <select aria-label={`Department, rule ${n}`} value={rule.department_id ?? ''} className={`${box} mt-1 block`}
                  onChange={e => change(index, { department_id: e.target.value || null })}>
                  <option value="">All departments</option>
                  {departments.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-gray-600">From age (years)
                <input aria-label={`From age, rule ${n}`} type="number" min={0} max={130} value={rule.age_from ?? ''} placeholder="any"
                  onChange={e => change(index, { age_from: age(e.target.value) })} className={`${box} mt-1 block w-24`} />
              </label>
              <label className="text-xs font-medium text-gray-600">Under age (years)
                <input aria-label={`Under age, rule ${n}`} type="number" min={1} max={131} value={rule.age_to ?? ''} placeholder="any"
                  onChange={e => change(index, { age_to: age(e.target.value) })} className={`${box} mt-1 block w-24`} />
              </label>
              <button type="button" aria-label={`Remove rule ${n}`} onClick={() => { save.reset(); setRules(current => current.filter((_, i) => i !== index)) }}
                className="ml-auto rounded border border-red-300 px-3 py-1 text-xs font-medium text-red-700 hover:bg-red-50">Remove</button>
            </div>
            <div className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2 xl:grid-cols-3">
              {VITAL_NAMES.map(vital => (
                <label key={vital} className="flex items-center justify-between gap-2">
                  <span>{ALL_VITALS[vital].label}</span>
                  <select aria-label={`${ALL_VITALS[vital].label}, rule ${n}`} value={rule.levels[vital] ?? 'required'} className={box}
                    onChange={e => change(index, { levels: { ...rule.levels, [vital]: e.target.value as VitalLevel } })}>
                    {LEVELS.map(([level, label]) => <option key={level} value={level}>{label}</option>)}
                  </select>
                </label>
              ))}
            </div>
          </fieldset>
        )
      })}
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={!data} onClick={() => { save.reset(); setRules(current => [...current, NEW_RULE]) }}
          className="rounded border border-primary px-3 py-1.5 text-sm text-primary disabled:opacity-50">Add a rule</button>
        <button type="button" disabled={save.isPending || !data || !unsaved} onClick={() => save.mutate()}
          className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Save rules</button>
        {unsaved && !save.isPending && <span className="text-xs text-amber-800">Not saved yet</span>}
        {save.isSuccess && <span role="status" className="text-xs text-emerald-700">Saved</span>}
        {save.isError && <span role="alert" className="text-xs text-red-700">{typeof detail === 'string' ? detail : 'Could not save the rules. Check the ages.'}</span>}
      </div>
    </section>
  )
}
