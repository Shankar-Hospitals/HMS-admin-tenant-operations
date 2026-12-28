/** A-64: small pieces shared by the doctor, specialist and reception views of an opinion request. */
import { useState } from 'react'
import { inputCls } from './opinionHelpers'

export function UrgentBadge({ urgency }: { urgency: string }) {
  if (urgency !== 'urgent') return null
  return <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-semibold text-red-800">Urgent</span>
}

/** A link that opens a one-line reason before the action goes ahead. */
export function ReasonAction({ label, confirm, pending, onSubmit }: {
  label: string; confirm: string; pending: boolean; onSubmit: (reason: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  if (!open) return <button type="button" className="text-xs text-red-700 underline" onClick={() => setOpen(true)}>{label}</button>
  return (
    <span className="flex flex-wrap items-center gap-1">
      <input aria-label={`Reason: ${label}`} placeholder="Reason" value={reason} maxLength={500} onChange={e => setReason(e.target.value)} className={inputCls} />
      <button type="button" disabled={reason.trim().length < 3 || pending} onClick={() => onSubmit(reason.trim())}
        className="rounded bg-red-700 px-2 py-1 text-xs text-white disabled:opacity-50">{confirm}</button>
      <button type="button" className="text-xs underline" onClick={() => setOpen(false)}>Back</button>
    </span>
  )
}
