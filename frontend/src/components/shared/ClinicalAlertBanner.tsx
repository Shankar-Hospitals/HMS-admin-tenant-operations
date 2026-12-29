import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { patientClinicalService, type AllergySeverity, type AllergyType } from '@/services/patientClinicalService'

/**
 * Patient safety banner (A-17): structured allergies, "no known allergies" from the latest vitals, and active
 * clinical alerts. Shown on the nurse, doctor and pharmacy screens; nurses and doctors can add an allergy.
 */
export default function ClinicalAlertBanner({ patientId, canEdit = false }: { patientId?: string; canEdit?: boolean }) {
  const qc = useQueryClient()
  const { data, isError } = useQuery({
    queryKey: ['patient-banner', patientId],
    queryFn: () => patientClinicalService.banner(patientId!),
    enabled: !!patientId,
    staleTime: 15_000,
  })
  const [adding, setAdding] = useState(false)
  const [allergen, setAllergen] = useState('')
  const [allergyType, setAllergyType] = useState<AllergyType>('drug')
  const [severity, setSeverity] = useState<AllergySeverity>('unknown')
  const [reaction, setReaction] = useState('')
  const add = useMutation({
    mutationFn: () => patientClinicalService.addAllergy({
      patient_id: patientId!, allergen: allergen.trim(), allergy_type: allergyType, severity,
      reaction: reaction.trim() || undefined,
    }),
    onSuccess: () => {
      setAdding(false); setAllergen(''); setReaction('')
      qc.invalidateQueries({ queryKey: ['patient-banner', patientId] })
    },
  })

  // Silence would read as "no allergies".
  if (patientId && isError && !data) {
    return <p role="alert" className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900">Allergies could not be loaded. Ask the patient, and reload the page.</p>
  }
  if (!patientId || !data) return null
  const { allergies, alerts, known_no_allergies: nka } = data
  const hasWarnings = allergies.length > 0 || alerts.length > 0

  return (
    <div className={`rounded-lg border px-4 py-3 ${hasWarnings ? 'border-red-300 bg-red-50 text-red-900' : 'border-gray-200 bg-gray-50 text-gray-700'}`}
      role={hasWarnings ? 'alert' : undefined}>
      {allergies.length > 0 ? (
        <div className="text-sm">
          <span className="font-bold">Allergies: </span>
          {allergies.map((a, i) => (
            <span key={a.id}>
              {i > 0 && '; '}
              <span className="font-semibold">{a.allergen}</span>
              {a.reaction ? ` (${a.reaction})` : ''}
              {a.severity !== 'unknown' && <span className="ml-1 uppercase text-xs font-bold">{a.severity}</span>}
            </span>
          ))}
        </div>
      ) : nka ? (
        <p className="text-sm">No known allergies</p>
      ) : (
        <p className="text-sm">No allergies recorded</p>
      )}
      {alerts.length > 0 && (
        <ul className="mt-1 space-y-1 text-sm">
          {alerts.map(alert => (
            <li key={alert.id}>
              <span className="font-semibold uppercase text-xs">{alert.severity}</span>{' '}
              {alert.alert_type === 'allergy' ? 'Allergy: ' : ''}{alert.description}
            </li>
          ))}
        </ul>
      )}
      {canEdit && !adding && (
        <button type="button" onClick={() => setAdding(true)} className="mt-2 text-xs font-medium underline">Add allergy</button>
      )}
      {canEdit && adding && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-gray-900">
          <input aria-label="Allergen" placeholder="Allergen" value={allergen} onChange={e => setAllergen(e.target.value)}
            className="rounded border border-gray-300 px-2 py-1" />
          <select aria-label="Allergy type" value={allergyType} onChange={e => setAllergyType(e.target.value as AllergyType)}
            className="rounded border border-gray-300 px-2 py-1">
            <option value="drug">Drug</option><option value="food">Food</option><option value="other">Other</option>
          </select>
          <select aria-label="Severity" value={severity} onChange={e => setSeverity(e.target.value as AllergySeverity)}
            className="rounded border border-gray-300 px-2 py-1">
            <option value="unknown">Severity unknown</option><option value="mild">Mild</option>
            <option value="moderate">Moderate</option><option value="severe">Severe</option>
          </select>
          <input aria-label="Reaction" placeholder="Reaction" value={reaction} onChange={e => setReaction(e.target.value)}
            className="rounded border border-gray-300 px-2 py-1" />
          <button type="button" disabled={!allergen.trim() || add.isPending} onClick={() => add.mutate()}
            className="rounded bg-red-600 px-3 py-1 text-white disabled:opacity-50">Save</button>
          <button type="button" onClick={() => setAdding(false)} className="text-xs underline">Cancel</button>
          {add.isError && <span className="text-xs text-red-700">Could not save the allergy</span>}
        </div>
      )}
    </div>
  )
}
