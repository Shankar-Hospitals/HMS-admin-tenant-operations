/** HMS-R056: who may sell at the retail counter, and how old a prescription from outside may be. */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import FormField from '@/components/shared/FormField'
import ListState from '@/components/shared/ListState'
import ListTable from '@/components/shared/ListTable'
import { serverMessage } from '@/lib/serverMessage'
import { pharmacyRetailService, type RetailLimits } from '@/services/pharmacyRetailService'

const BOX = 'space-y-4 rounded-xl border border-gray-200 bg-white p-5'
const FIELDS: { key: keyof RetailLimits; label: string; max: number }[] = [
  { key: 'non_controlled_validity_days', label: 'Ordinary medicines: prescription not older than (days)', max: 30 },
  { key: 'non_controlled_max_supply_days', label: 'Ordinary medicines: supply for at most (days)', max: 30 },
  { key: 'controlled_validity_days', label: 'Controlled medicines: prescription not older than (days)', max: 7 },
  { key: 'controlled_max_supply_days', label: 'Controlled medicines: supply for at most (days)', max: 7 },
]

function Limits({ start }: { start: RetailLimits }) {
  const qc = useQueryClient()
  const [values, setValues] = useState(() => Object.fromEntries(FIELDS.map(f => [f.key, String(start[f.key])])) as Record<keyof RetailLimits, string>)
  const wrong = (key: keyof RetailLimits, max: number) => { const n = Number(values[key]); return !Number.isInteger(n) || n < 1 || n > max }
  const save = useMutation({
    mutationFn: () => pharmacyRetailService.saveLimits(Object.fromEntries(FIELDS.map(f => [f.key, Number(values[f.key])])) as unknown as RetailLimits),
    onSuccess: saved => qc.setQueryData(['retail-limits'], saved),
  })
  return (
    <section aria-label="Prescriptions from outside" className={BOX}>
      <h2 className="font-semibold text-gray-900">Prescriptions from outside</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {FIELDS.map(({ key, label, max }) => (
          <FormField key={key} label={label} error={wrong(key, max) ? `Enter 1 to ${max}.` : undefined}>
            <input type="number" min={1} max={max} value={values[key]} onChange={e => { save.reset(); setValues(all => ({ ...all, [key]: e.target.value })) }} className="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
          </FormField>
        ))}
      </div>
      <div className="flex items-center gap-3">
        <button type="button" disabled={save.isPending || FIELDS.some(f => wrong(f.key, f.max))} onClick={() => save.mutate()} className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{save.isPending ? 'Saving…' : 'Save the limits'}</button>
        {save.isSuccess && <p role="status" className="text-sm text-green-800">Saved.</p>}
      </div>
      {save.isError && <p role="alert" className="text-sm text-red-700">{serverMessage(save.error, 'The limits were not saved.')}</p>}
    </section>
  )
}

function Sellers() {
  const qc = useQueryClient()
  const places = useQuery({ queryKey: ['retail-locations'], queryFn: pharmacyRetailService.locations })
  const people = useQuery({ queryKey: ['retail-sellers'], queryFn: pharmacyRetailService.sellers })
  const change = useMutation({
    mutationFn: ({ user, place, allow }: { user: string; place: string; allow: boolean }) => pharmacyRetailService.allow(user, place, allow),
    onSettled: () => qc.invalidateQueries({ queryKey: ['retail-sellers'] }),
  })
  return (
    <section aria-label="Who may sell" className={BOX}>
      <h2 className="font-semibold text-gray-900">Who may sell at the retail counter</h2>
      {change.isError && <p role="alert" className="text-sm text-red-700">{serverMessage(change.error, 'This was not changed.')}</p>}
      <ListState list={people} isEmpty={!people.data?.length} what="The pharmacists" empty={<p className="text-sm text-gray-600">There is no active pharmacist. Add one under Users.</p>}>
        <ListState list={places} isEmpty={!places.data?.length} what="The pharmacy locations" empty={<p className="text-sm text-gray-600">No pharmacy location is set up yet.</p>}>
          <ListTable className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs font-semibold text-gray-600"><tr><th className="px-4 py-3">Pharmacist</th>{places.data?.map(place => <th key={place.id} className="px-4 py-3">{place.location_name}</th>)}</tr></thead>
            <tbody className="divide-y divide-gray-100">
              {people.data?.map(person => (
                <tr key={person.user_id}>
                  <td className="px-4 py-3 font-medium text-gray-900">{person.full_name}</td>
                  {places.data?.map(place => (
                    <td key={place.id} className="px-4 py-3">
                      <input type="checkbox" aria-label={`${person.full_name} may sell at ${place.location_name}`} disabled={change.isPending} checked={person.pharmacy_location_ids.includes(place.id)}
                        onChange={e => change.mutate({ user: person.user_id, place: place.id, allow: e.target.checked })} className="h-5 w-5 accent-primary" />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </ListTable>
        </ListState>
      </ListState>
    </section>
  )
}

export default function RetailCounterSettings() {
  const limits = useQuery({ queryKey: ['retail-limits'], queryFn: pharmacyRetailService.limits })
  return (
    <div className="space-y-5">
      <Sellers />
      <ListState list={limits} isEmpty={!limits.data} what="The limits" empty={null}>{limits.data && <Limits start={limits.data} />}</ListState>
    </div>
  )
}
