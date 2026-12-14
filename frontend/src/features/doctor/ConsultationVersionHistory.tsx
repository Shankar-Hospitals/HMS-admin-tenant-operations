/**
 * A-47: the stored versions of a completed consultation: version 1 at completion, then one per amendment with
 * its author and reason. Each version shows the text exactly as it was saved.
 */
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { consultationService, type ConsultationVersion, type DiagnosisPayload } from '@/services/visitService'

const FIELDS: [keyof ConsultationVersion['snapshot'], string][] = [
  ['chief_complaint', 'Chief complaint'],
  ['history', 'History'],
  ['examination', 'Examination'],
  ['provisional_diagnosis_icd10', 'Provisional diagnosis'],
  ['diagnosis_icd10', 'Final diagnosis'],
  ['advice', 'Advice'],
  ['notes', 'Notes'],
  ['follow_up_date', 'Follow-up date'],
]

function show(value: unknown): string {
  if (Array.isArray(value)) {
    return (value as DiagnosisPayload[]).map(d => [d.code, d.description].filter(Boolean).join(' ')).join('; ')
  }
  return value == null ? '' : String(value)
}

export default function ConsultationVersionHistory({ visitId }: { visitId: string }) {
  const [open, setOpen] = useState<number | null>(null)
  const { data: versions = [], isLoading, isError } = useQuery({
    queryKey: ['consultation-versions', visitId],
    queryFn: () => consultationService.versions(visitId),
  })
  if (isLoading) return null
  if (isError) return <p className="text-xs text-red-600">Could not load the version history.</p>
  if (!versions.length) return null

  return (
    <section aria-label="Version history" className="bg-white rounded-xl border border-gray-200 p-4 text-sm">
      <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">Version history</h3>
      <ol className="space-y-2">
        {versions.map(v => (
          <li key={v.version} className="border border-gray-100 rounded-lg">
            <button type="button" onClick={() => setOpen(open === v.version ? null : v.version)}
              className="w-full text-left px-3 py-2 hover:bg-gray-50">
              <span className="font-medium">Version {v.version}</span>
              {' · '}{v.version === 1 ? 'Completed' : 'Amended'}
              {' by '}{v.created_by_name ?? (v.created_by ? 'staff member' : 'unknown')}
              {' · '}{new Date(v.created_at).toLocaleString()}
              {v.reason && <span className="block text-xs text-gray-600">Reason: {v.reason}</span>}
            </button>
            {open === v.version && (
              <dl className="px-3 pb-3 grid grid-cols-[10rem_1fr] gap-x-3 gap-y-1 text-xs">
                {FIELDS.filter(([key]) => show(v.snapshot[key])).map(([key, label]) => (
                  <div key={key} className="contents">
                    <dt className="text-gray-500">{label}</dt>
                    <dd className="whitespace-pre-wrap text-gray-900">{show(v.snapshot[key])}</dd>
                  </div>
                ))}
              </dl>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}
