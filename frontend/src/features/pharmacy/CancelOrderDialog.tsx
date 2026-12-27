import { useEffect, useRef, useState } from 'react'

const REASONS = [
  'Patient will buy outside',
  'Patient does not want the medicines',
  'Doctor changed the prescription',
  'Duplicate order',
]
const OTHER = 'Other'

interface Props {
  patientName?: string
  isSubmitting: boolean
  errorMessage?: string
  onKeep: () => void
  onConfirm: (reason: string) => void
}

/** Asks for a reason before a pharmacy order is cancelled. Used by the queue and the dispensing workspace. */
export default function CancelOrderDialog({ patientName, isSubmitting, errorMessage, onKeep, onConfirm }: Props) {
  const [choice, setChoice] = useState('')
  const [otherReason, setOtherReason] = useState('')
  const keepRef = useRef<HTMLButtonElement>(null)
  const reason = choice === OTHER ? otherReason.trim() : choice

  useEffect(() => { keepRef.current?.focus() }, [])

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !isSubmitting) onKeep()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isSubmitting, onKeep])

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="cancel-order-title" aria-describedby="cancel-order-description"
        className="w-full max-w-md space-y-4 rounded-2xl bg-white p-6 shadow-2xl">
        <h2 id="cancel-order-title" className="text-lg font-semibold text-gray-900">
          Cancel the pharmacy order for {patientName || 'this patient'}?
        </h2>
        <ul id="cancel-order-description" className="list-disc space-y-1 pl-5 text-sm text-gray-600">
          <li>The order leaves the queue and cannot be reopened.</li>
          <li>Any stock held for it is released.</li>
          <li>An unpaid pharmacy bill is cancelled. If the patient has already paid, the bill is refunded.</li>
        </ul>
        <label className="block text-sm font-medium text-gray-700">Reason
          <select value={choice} onChange={event => setChoice(event.target.value)} disabled={isSubmitting}
            className="mt-1 w-full rounded-lg border border-gray-300 bg-white px-3 py-2 text-sm">
            <option value="">Select a reason</option>
            {[...REASONS, OTHER].map(value => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        {choice === OTHER && (
          <label className="block text-sm font-medium text-gray-700">Describe the reason
            <input value={otherReason} onChange={event => setOtherReason(event.target.value)} disabled={isSubmitting} maxLength={200}
              className="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm" />
          </label>
        )}
        {errorMessage && (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{errorMessage}</p>
        )}
        <div className="flex justify-end gap-3 pt-2">
          <button ref={keepRef} type="button" onClick={onKeep} disabled={isSubmitting}
            className="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-60">
            Keep order
          </button>
          <button type="button" onClick={() => onConfirm(reason)} disabled={!reason || isSubmitting} aria-busy={isSubmitting}
            className="rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-60">
            {isSubmitting ? 'Cancelling…' : 'Yes, cancel order'}
          </button>
        </div>
      </div>
    </div>
  )
}
