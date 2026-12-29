import { statusText, statusTone, TONE_CLASS, type StatusKind } from '@/lib/statuses'

/** HMS-R039: one look and one set of words for every status. */
export default function StatusBadge({ kind, status }: { kind: StatusKind; status: string }) {
  return (
    <span className={`inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ${TONE_CLASS[statusTone(kind, status)]}`}>
      {statusText(kind, status)}
    </span>
  )
}
