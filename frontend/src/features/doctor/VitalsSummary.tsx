import { ALL_VITALS, type VitalName } from '@/lib/vitalRequirements'
import type { Vitals } from '@/types/common'

/** What the nurse recorded before the consultation. `compact` is for a narrow column. */
export default function VitalsSummary({ vitals, compact = false }: { vitals: Vitals; compact?: boolean }) {
  const notTaken = Object.entries(vitals.not_taken ?? {})
  return (
    <div className="bg-gradient-to-r from-blue-50 to-indigo-50 border border-blue-100 rounded-xl p-4">
      <h3 className="text-xs font-semibold text-blue-600 uppercase tracking-wide mb-3">Vitals</h3>
      <div className={compact ? 'grid grid-cols-3 gap-x-2 gap-y-3' : 'grid grid-cols-2 sm:grid-cols-4 gap-4'}>
        <VitalChip label="BP" value={vitals.bp_systolic && vitals.bp_diastolic ? `${vitals.bp_systolic}/${vitals.bp_diastolic}` : '—'} unit="mmHg" />
        <VitalChip label="Temp" value={vitals.temperature != null ? (Math.round((vitals.temperature * 9/5 + 32) * 10) / 10).toString() : '—'} unit="°F" />
        <VitalChip label="SpO₂" value={vitals.spo2?.toString() ?? '—'} unit="%" />
        <VitalChip label="Pulse" value={vitals.pulse?.toString() ?? '—'} unit="bpm" />
        <VitalChip label="Weight" value={vitals.weight?.toString() ?? '—'} unit="kg" />
        <VitalChip label="Height" value={vitals.height?.toString() ?? '—'} unit="cm" />
        <VitalChip label="BMI" value={vitals.bmi?.toString() ?? '—'} unit="kg/m²" />
        <VitalChip label="Respiratory Rate" value={vitals.respiratory_rate?.toString() ?? '—'} unit="/min" />
        <VitalChip label="Pain" value={vitals.pain_score?.toString() ?? '—'} unit="/10" />
      </div>
      <div className={`mt-3 grid grid-cols-1 gap-2 text-xs text-gray-700 ${compact ? '' : 'md:grid-cols-2'}`}>
        <p><span className="font-medium">Chief complaint:</span> {vitals.chief_complaint ?? '—'}</p>
        <p><span className="font-medium">Allergies:</span> {vitals.known_no_allergies ? 'Known no allergies' : vitals.allergies ?? '—'}</p>
        {notTaken.length > 0 && (
          <p className={compact ? '' : 'md:col-span-2'}>
            <span className="font-medium">Not taken:</span> {notTaken.map(([vital, reason]) => `${ALL_VITALS[vital as VitalName]?.label ?? vital} (${reason})`).join(', ')}
          </p>
        )}
        <p className={compact ? '' : 'md:col-span-2'}><span className="font-medium">Nurse notes:</span> {vitals.nurse_notes ?? '—'}</p>
      </div>
    </div>
  )
}

function VitalChip({ label, value, unit }: { label: string; value: string; unit: string }) {
  return (
    <div className="text-center">
      <p className="text-xs text-gray-500 mb-0.5">{label}</p>
      <p className="font-semibold text-gray-900">{value} <span className="text-xs text-gray-400 font-normal">{unit}</span></p>
    </div>
  )
}
