/**
 * A-26: allergy and interaction warnings before a prescription is saved.
 *
 * Blocking warnings (drug allergy, major or contraindicated interaction) need a reason on the item
 * before the doctor can prescribe anyway; minor and moderate interactions only inform.
 * The backend sends drug-allergy warnings only for now; the interaction handling stays ready for when an
 * interaction data source is chosen.
 */
import { useState } from 'react'
import type { SafetyWarning } from '@/services/clinicalService'
import { itemsNeedingReason, reasonsComplete } from './safetyWarnings'

const SEVERITY_STYLE: Record<string, string> = {
  allergy: 'bg-red-100 text-red-800',
  contraindicated: 'bg-red-100 text-red-800',
  major: 'bg-orange-100 text-orange-800',
  moderate: 'bg-amber-100 text-amber-800',
  minor: 'bg-gray-100 text-gray-700',
}

export default function SafetyWarningsDialog({
  warnings,
  initialReasons = {},
  isSaving,
  onCancel,
  onConfirm,
}: {
  warnings: SafetyWarning[]
  initialReasons?: Record<number, string>
  isSaving?: boolean
  onCancel: () => void
  onConfirm: (reasons: Record<number, string>) => void
}) {
  const [reasons, setReasons] = useState<Record<number, string>>(initialReasons)
  const needReason = itemsNeedingReason(warnings)
  const blocking = needReason.length > 0
  const ready = reasonsComplete(warnings, reasons)

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div role="dialog" aria-label="Prescription safety warnings" className="w-full max-w-xl rounded-xl bg-white p-6 shadow-xl space-y-4">
        <h2 className="text-lg font-semibold text-gray-900">
          {blocking ? 'Check before prescribing' : 'Prescription warnings'}
        </h2>
        <ul className="space-y-2">
          {warnings.map((w, i) => (
            <li key={i} className="rounded-lg border border-gray-200 p-3 text-sm">
              <span className={`mr-2 inline-block rounded px-2 py-0.5 text-xs font-medium uppercase ${SEVERITY_STYLE[w.severity] ?? SEVERITY_STYLE.minor}`}>
                {w.type === 'allergy' ? 'Allergy' : w.severity}
              </span>
              <span className="font-medium">{w.medicine}</span>
              {' — '}
              {w.type === 'allergy' ? `allergy to ${w.other}` : `with ${w.other}`}
              {w.source === 'recent_prescription' && <span className="text-gray-500"> (prescribed in the last 30 days)</span>}
              {w.note && <p className="mt-1 text-gray-600">{w.note}</p>}
            </li>
          ))}
        </ul>
        {needReason.map(index => {
          const name = warnings.find(w => w.item_index === index)?.medicine ?? `Medicine ${index + 1}`
          return (
            <label key={index} className="block text-sm">
              <span className="font-medium text-gray-700">Reason to prescribe {name} anyway</span>
              <textarea
                aria-label={`Reason for ${name}`}
                value={reasons[index] ?? ''}
                onChange={e => setReasons(r => ({ ...r, [index]: e.target.value }))}
                rows={2}
                className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2"
              />
            </label>
          )
        })}
        <div className="flex justify-end gap-3 pt-2">
          <button type="button" onClick={onCancel} className="px-4 py-2 text-sm text-gray-600 hover:text-gray-900">
            Back to prescription
          </button>
          <button
            type="button"
            disabled={!ready || isSaving}
            onClick={() => onConfirm(reasons)}
            className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
          >
            {isSaving ? 'Saving…' : blocking ? 'Prescribe anyway' : 'Save prescription'}
          </button>
        </div>
      </div>
    </div>
  )
}
