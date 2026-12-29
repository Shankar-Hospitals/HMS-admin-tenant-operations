import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { labService } from '@/services/labService'
import type { LabOrder } from '@/types/common'
import { PatientIdentityLine } from '@/components/shared/PatientHeader'

const REASONS = ['Haemolysed', 'Clotted', 'Not enough sample', 'Wrong container', 'Label missing or wrong', 'Leaked or broken']

/** HMS-R018: a sample is rejected only with a reason; the order then waits for a new sample. */
export default function RejectSampleDialog({ order, onClose }: { order: LabOrder; onClose: () => void }) {
  const qc = useQueryClient()
  const [choice, setChoice] = useState('')
  const [other, setOther] = useState('')
  const reason = (choice === 'other' ? other : choice).trim()
  const reject = useMutation({
    mutationFn: () => labService.rejectOrder(order.id, reason),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['lab-orders'] }); onClose() },
  })
  return (
    <div className="fixed inset-0 !mt-0 bg-black/40 z-50 flex items-center justify-center p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="reject-sample" className="bg-white rounded-2xl shadow-xl w-full max-w-md p-5 space-y-4 text-sm">
        <h2 id="reject-sample" className="text-base font-semibold text-gray-900">Reject the sample of {order.patient_name || 'this patient'}</h2>
        <PatientIdentityLine patient={order} />
        <fieldset className="space-y-2">
          <legend className="mb-2 text-gray-600">Why can it not be used?</legend>
          {[...REASONS, 'other'].map(value => (
            <label key={value} className="flex items-center gap-2 text-gray-900">
              <input type="radio" name="reason" checked={choice === value} onChange={() => setChoice(value)} />
              {value === 'other' ? 'Another reason' : value}
            </label>
          ))}
        </fieldset>
        {choice === 'other' && (
          <input aria-label="Reason" autoFocus maxLength={500} value={other} onChange={e => setOther(e.target.value)}
            className="w-full rounded-lg border border-gray-300 px-3 py-2" />
        )}
        <p className="text-gray-600">The order then waits for a new sample from the patient.</p>
        {reject.isError && <p role="alert" className="text-red-700">{errorMessage(reject.error, 'The sample was not rejected. Try again.')}</p>}
        <div className="flex gap-3">
          <button type="button" onClick={onClose} className="flex-1 rounded-lg border border-gray-300 py-2.5 font-medium text-gray-700 hover:bg-gray-50">Go back</button>
          <button type="button" disabled={reason.length < 3 || reject.isPending} onClick={() => reject.mutate()}
            className="flex-1 rounded-lg bg-red-700 py-2.5 font-medium text-white hover:bg-red-800 disabled:opacity-50">
            {reject.isPending ? 'Saving…' : 'Reject sample'}
          </button>
        </div>
      </div>
    </div>
  )
}
