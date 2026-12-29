/**
 * HMS-R017: when a lab result is critical. The lab head decides the limits; HMS has none built in. A result below
 * "Below" or above "Above" cannot be verified without a confirmation, and the patient's doctor is alerted.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { labCriticalService } from '@/services/labCriticalService'
import { masterDataService, type LabTestMaster } from '@/services/masterDataService'
import type { LabCriticalLimit } from '@/types/common'
import ListTable from '@/components/shared/ListTable'

type Row = { sex: '' | 'male' | 'female'; age_from: string; age_to: string; low: string; high: string }
const EMPTY: Row = { sex: '', age_from: '', age_to: '', low: '', high: '' }
const INPUT = 'w-20 rounded border border-gray-300 px-2 py-1'

const toRow = (l: LabCriticalLimit): Row => ({
  sex: l.sex ?? '', age_from: l.age_from?.toString() ?? '', age_to: l.age_to?.toString() ?? '',
  low: l.low?.toString() ?? '', high: l.high?.toString() ?? '',
})
const number = (text: string) => text.trim() === '' ? null : Number(text)
const toLimit = (r: Row): LabCriticalLimit => ({
  sex: r.sex || null, age_from: number(r.age_from), age_to: number(r.age_to), low: number(r.low), high: number(r.high),
})

export default function CriticalLabLimitsCard() {
  const qc = useQueryClient()
  const [search, setSearch] = useState('')
  const [test, setTest] = useState<LabTestMaster | null>(null)
  const { data: tests = [] } = useQuery({
    queryKey: ['lab-tests', search], queryFn: () => masterDataService.searchLabTests(search.trim()), enabled: search.trim().length >= 2,
  })
  const { data: settings } = useQuery({ queryKey: ['lab-critical-settings'], queryFn: labCriticalService.settings, retry: false })
  const [minutes, setMinutes] = useState('')
  useEffect(() => { if (settings) setMinutes(String(settings.escalation_minutes)) }, [settings])
  const saveSettings = useMutation({
    mutationFn: labCriticalService.saveSettings,
    onSuccess: saved => qc.setQueryData(['lab-critical-settings'], saved),
  })

  return (
    <section aria-label="Critical lab limits" className="rounded-xl border border-gray-200 bg-white p-5 space-y-3 text-sm">
      <h2 className="font-semibold text-gray-900">Critical lab limits</h2>
      <p className="text-gray-600">
        A result beyond a critical limit must be confirmed by the lab and alerts the patient&apos;s doctor. A test without
        limits is never critical by itself, so the lab head should approve a list.
      </p>
      {settings && (
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={settings.enabled} disabled={saveSettings.isPending}
              onChange={e => saveSettings.mutate({ ...settings, enabled: e.target.checked })} />
            Ask for confirmation and alert the doctor
          </label>
          <label className="flex items-center gap-2">
            Show to the department after
            <input aria-label="Minutes before the department sees the alert" type="number" min={5} max={1440} value={minutes}
              onChange={e => setMinutes(e.target.value)} className={INPUT} /> minutes
          </label>
          {minutes !== String(settings.escalation_minutes) && (
            <button type="button" disabled={saveSettings.isPending || !minutes}
              onClick={() => saveSettings.mutate({ ...settings, escalation_minutes: Number(minutes) })}
              className="rounded border border-gray-300 px-3 py-1 disabled:opacity-50">Save minutes</button>
          )}
          {saveSettings.isError && <span role="alert" className="text-xs text-red-700">{errorMessage(saveSettings.error, 'Could not save. Use 5 to 1440 minutes.')}</span>}
        </div>
      )}
      <input aria-label="Find a lab test" placeholder="Find a lab test by name or code" value={search}
        onChange={e => { setSearch(e.target.value); setTest(null) }} className="w-full max-w-md rounded border border-gray-300 px-3 py-1.5" />
      {!test && search.trim().length >= 2 && (
        <ul className="max-w-md divide-y divide-gray-100 rounded border border-gray-200">
          {tests.length === 0 && <li className="px-3 py-2 text-gray-500">No test found</li>}
          {tests.map(t => (
            <li key={t.id}>
              <button type="button" onClick={() => setTest(t)} className="flex w-full justify-between px-3 py-2 text-left hover:bg-gray-50">
                <span>{t.name} ({t.code})</span>
                <span className="text-gray-500">{t.critical_limits?.length ? 'Limits set' : 'No limits'}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {test && <LimitsEditor key={test.id} test={test} />}
    </section>
  )
}

function LimitsEditor({ test }: { test: LabTestMaster }) {
  const qc = useQueryClient()
  const [rows, setRows] = useState<Row[]>(() => test.critical_limits?.length ? test.critical_limits.map(toRow) : [EMPTY])
  const save = useMutation({
    mutationFn: () => labCriticalService.saveLimits(test.id, rows.filter(r => r.low.trim() || r.high.trim()).map(toLimit)),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['lab-tests'] }),
  })
  const set = (index: number, change: Partial<Row>) => {
    save.reset()
    setRows(all => all.map((row, i) => i === index ? { ...row, ...change } : row))
  }
  return (
    <div className="space-y-2">
      <p className="font-medium text-gray-900">{test.name}{test.unit ? `, in ${test.unit}` : ''}{test.reference_range ? ` (normal ${test.reference_range})` : ''}</p>
      <ListTable cards={false}>
        <thead><tr className="text-left text-gray-500">{['Below', 'Above', 'Sex', 'From age', 'To age', ''].map(h => <th key={h} className="pr-3 font-medium">{h}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              <td className="py-1 pr-3"><input aria-label={`Below, line ${i + 1}`} type="number" step="any" value={row.low} onChange={e => set(i, { low: e.target.value })} className={INPUT} /></td>
              <td className="pr-3"><input aria-label={`Above, line ${i + 1}`} type="number" step="any" value={row.high} onChange={e => set(i, { high: e.target.value })} className={INPUT} /></td>
              <td className="pr-3">
                <select aria-label={`Sex, line ${i + 1}`} value={row.sex} onChange={e => set(i, { sex: e.target.value as Row['sex'] })} className="rounded border border-gray-300 px-2 py-1">
                  <option value="">All</option><option value="male">Male</option><option value="female">Female</option>
                </select>
              </td>
              <td className="pr-3"><input aria-label={`From age, line ${i + 1}`} type="number" min={0} step="any" value={row.age_from} onChange={e => set(i, { age_from: e.target.value })} className={INPUT} /></td>
              <td className="pr-3"><input aria-label={`To age, line ${i + 1}`} type="number" min={0} step="any" value={row.age_to} onChange={e => set(i, { age_to: e.target.value })} className={INPUT} /></td>
              <td><button type="button" onClick={() => { save.reset(); setRows(all => all.filter((_, j) => j !== i)) }} className="text-red-700">Remove</button></td>
            </tr>
          ))}
        </tbody>
      </ListTable>
      <p className="text-xs text-gray-500">Ages in years; leave empty for all ages. &quot;To age&quot; is not included.</p>
      <div className="flex items-center gap-3">
        <button type="button" onClick={() => setRows(all => [...all, EMPTY])} className="rounded border border-gray-300 px-3 py-1.5">Add line</button>
        <button type="button" disabled={save.isPending} onClick={() => save.mutate()} className="rounded bg-primary px-3 py-1.5 text-white disabled:opacity-50">Save limits</button>
        {save.isSuccess && <span role="status" className="text-xs text-emerald-700">Saved</span>}
        {save.isError && <span role="alert" className="text-xs text-red-700">Could not save. Each line needs Below under Above, and From age under To age.</span>}
      </div>
    </div>
  )
}
