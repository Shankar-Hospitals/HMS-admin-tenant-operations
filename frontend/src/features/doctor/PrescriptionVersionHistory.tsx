/** HMS-R002: the stored versions of a completed prescription, exactly as they were saved. */
import { useQuery } from '@tanstack/react-query'
import { prescriptionService, type PrescriptionVersion } from '@/services/clinicalService'

type Line = PrescriptionVersion['medicines'][number]

const line = (m: Line) => [m.medicine, m.strength, m.dose, m.frequency, m.duration, m.quantity && `quantity ${m.quantity}`]
  .filter(Boolean).join(' · ')

export default function PrescriptionVersionHistory({ visitId }: { visitId: string }) {
  const { data: versions = [], isError } = useQuery({
    queryKey: ['prescription-versions', visitId],
    queryFn: () => prescriptionService.versions(visitId),
    retry: false,
  })
  if (isError || versions.length < 2) return null   // with one version the page already shows it
  return (
    <section aria-label="Prescription versions" className="bg-white rounded-xl border border-gray-200 p-4 text-sm">
      <h2 className="text-sm font-semibold text-gray-700 mb-2">Earlier and current versions</h2>
      <ol className="space-y-2">
        {versions.map(v => (
          <li key={v.version} className="border border-gray-100 rounded-lg px-3 py-2">
            <details>
              <summary className="cursor-pointer">
                <span className="font-medium">Version {v.version}</span>
                {' · '}{v.created_by_name ?? 'author not recorded'} · {new Date(v.created_at).toLocaleString()}
                {v.reason && <span className="block text-xs text-gray-600">Reason: {v.reason}</span>}
              </summary>
              <ul className="mt-2 text-xs text-gray-800 list-disc pl-5">
                {v.medicines.length ? v.medicines.map((m, i) => <li key={i}>{line(m)}</li>) : <li>No medicines</li>}
              </ul>
              {v.instructions && <p className="mt-1 text-xs text-gray-700 whitespace-pre-wrap">{v.instructions}</p>}
            </details>
          </li>
        ))}
      </ol>
    </section>
  )
}
