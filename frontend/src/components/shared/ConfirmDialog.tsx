import { useState, type ReactNode } from 'react'
import Dialog from './Dialog'

/** HMS-R039: asks before a step that is hard to undo. With `askReason` the step needs a written reason. */
export default function ConfirmDialog({ title, children, confirmLabel, cancelLabel = 'Go back', danger = false, askReason, disabled = false, pending = false, error, onConfirm, onClose }: {
  title: string
  children?: ReactNode
  confirmLabel: string
  cancelLabel?: string
  danger?: boolean
  /** The question above the reason field. */
  askReason?: string
  /** While the fields given as children are not complete. */
  disabled?: boolean
  pending?: boolean
  error?: string
  onConfirm: (reason: string) => void
  onClose: () => void
}) {
  const [reason, setReason] = useState('')
  return (
    <Dialog label={title} onClose={pending ? undefined : onClose} className="w-full max-w-md space-y-4 rounded-2xl bg-white p-5 text-sm shadow-xl">
      <h2 className="text-base font-semibold text-gray-900">{title}</h2>
      {children && <div className="text-gray-600">{children}</div>}
      {askReason && (
        <label className="block font-medium text-gray-700">{askReason}
          <input data-autofocus maxLength={500} value={reason} onChange={e => setReason(e.target.value)}
            className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 font-normal" />
        </label>
      )}
      {error && <p role="alert" className="text-red-700">{error}</p>}
      <div className="flex gap-3">
        <button type="button" data-autofocus={askReason ? undefined : true} disabled={pending} onClick={onClose}
          className="flex-1 rounded-lg border border-gray-300 py-2.5 font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60">{cancelLabel}</button>
        <button type="button" disabled={pending || disabled || (!!askReason && reason.trim().length < 3)} onClick={() => onConfirm(reason.trim())}
          className={`flex-1 rounded-lg py-2.5 font-medium text-white disabled:opacity-50 ${danger ? 'bg-red-700 hover:bg-red-800' : 'bg-primary hover:bg-primary/90'}`}>
          {pending ? 'Saving…' : confirmLabel}
        </button>
      </div>
    </Dialog>
  )
}
