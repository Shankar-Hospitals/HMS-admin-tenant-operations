import type { VitalFlag } from '@/types/common'

/**
 * A-49: red marker for abnormal vitals. `compact` shows one small badge (queues); otherwise each flag is listed
 * (consultation header). Flags are advisory and come from the hospital's ranges on the server.
 */
export default function VitalFlags({ flags, compact = false }: { flags?: VitalFlag[] | null; compact?: boolean }) {
  if (!flags?.length) return null
  const summary = flags.map(f => f.text).join('; ')
  if (compact) {
    return (
      <span role="img" aria-label={`Abnormal vitals: ${summary}`} title={summary}
        className="inline-flex items-center gap-1 rounded-full bg-red-600 px-2 py-0.5 text-[11px] font-bold text-white">
        ! {flags.length === 1 ? flags[0].label : `${flags.length} vitals`}
      </span>
    )
  }
  return (
    <div role="alert" aria-label="Abnormal vitals" className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
      <span className="font-semibold">Abnormal vitals:</span>{' '}
      {flags.map((f, i) => (
        <span key={f.field}>
          {i > 0 && '; '}
          <span className="font-medium">{f.label} {f.value} {f.unit}</span> ({f.direction === 'low' ? 'below' : 'above'} {f.limit})
        </span>
      ))}
    </div>
  )
}
