import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import Dialog from '@/components/shared/Dialog'
import FormField from '@/components/shared/FormField'
import ConfirmDialog from '@/components/shared/ConfirmDialog'
import LabReportButton from '@/components/shared/LabReportButton'
import { PatientIdentityLine } from '@/components/shared/PatientHeader'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { labService } from '@/services/labService'
import type { LabOrder } from '@/types/common'

const LINK = 'text-blue-600 hover:underline disabled:opacity-50'
const isVerified = (order: LabOrder) => order.status === 'verified' || order.status === 'completed'

/** HMS-R050: print the label of the present sample. */
export function SampleLabelButton({ order }: { order: LabOrder }) {
  const print = useMutation({ mutationFn: () => labService.openLabel(order.id) })
  if (!order.samples?.some(sample => !sample.rejected_at)) return null
  return (
    <span className="inline-flex flex-wrap items-center gap-2 text-xs">
      <button type="button" disabled={print.isPending} onClick={() => print.mutate()} className={LINK}>{print.isPending ? 'Opening…' : 'Print label'}</button>
      {print.isError && <span role="alert" className="text-red-700">The label could not be opened. Try again.</span>}
    </span>
  )
}

/** HMS-R050: the report of verified results, sending it, and correcting the results. */
export default function LabReportActions({ order, onVerifyCorrection, verifying }: {
  order: LabOrder
  onVerifyCorrection: (order: LabOrder) => void
  verifying: boolean
}) {
  const qc = useQueryClient()
  const [correcting, setCorrecting] = useState(false)
  const [sending, setSending] = useState(false)
  const refresh = () => qc.invalidateQueries({ queryKey: ['lab-orders'] })
  const send = useMutation({ mutationFn: () => labService.sendReport(order.id), onSuccess: () => setSending(false) })
  const withdraw = useMutation({ mutationFn: () => labService.withdrawCorrection(order.id), onSuccess: refresh })
  if (!isVerified(order)) return null

  const hasValues = Object.keys(order.result?.results ?? {}).length > 0
  const waiting = order.corrections?.find(c => !c.verified_at)
  const last = order.corrections?.filter(c => c.verified_at).at(-1)
  return (
    <div className="mt-2 space-y-2 text-xs">
      {last && (
        <p className="text-gray-700">
          Corrected on {new Date(last.verified_at!).toLocaleString()}: {last.reason}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        {hasValues && <LabReportButton orderId={order.id} own />}
        {hasValues && !waiting && (send.isSuccess
          ? <span role="status" className="text-green-700">The report is on its way to the patient</span>
          : <button type="button" className={LINK} onClick={() => { send.reset(); setSending(true) }}>Send to patient</button>)}
        {!waiting && <button type="button" className={LINK} onClick={() => setCorrecting(true)}>Correct results</button>}
      </div>
      {waiting && (
        <div className="max-w-xl space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-gray-900">
          <p className="font-medium">A correction waits to be verified. Until then the earlier results count.</p>
          <ul>
            {Object.entries(waiting.results).map(([key, value]) => {
              const now = order.result?.results?.[key]
              return <li key={key}>{key}: {String(now) === String(value) ? `${value}, not changed` : `${now || 'nothing'} becomes ${value}`}</li>
            })}
          </ul>
          <p>Reason: {waiting.reason}</p>
          {order.result?.report_url && <p>The uploaded report file stays as it was.</p>}
          <div className="flex flex-wrap gap-3">
            <button type="button" disabled={verifying || withdraw.isPending} onClick={() => onVerifyCorrection(order)}
              className="rounded bg-green-700 px-3 py-1.5 font-medium text-white hover:bg-green-800 disabled:opacity-50">Verify correction</button>
            <button type="button" disabled={verifying || withdraw.isPending} onClick={() => withdraw.mutate()}
              className="rounded border border-gray-300 bg-white px-3 py-1.5 font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50">Withdraw</button>
          </div>
          {withdraw.isError && <p role="alert" className="text-red-700">{errorMessage(withdraw.error, 'The correction was not withdrawn. Try again.')}</p>}
        </div>
      )}
      {sending && (
        <ConfirmDialog title={`Send the report to ${order.patient_name || 'the patient'}?`} confirmLabel="Send report" pending={send.isPending}
          error={send.isError ? errorMessage(send.error, 'The report was not sent. Try again.') : undefined}
          onConfirm={() => send.mutate()} onClose={() => setSending(false)}>
          The patient gets a message with a link to this report, on the phone number in their record.
        </ConfirmDialog>
      )}
      {correcting && <CorrectionDialog order={order} onClose={() => setCorrecting(false)} onSaved={refresh} />}
    </div>
  )
}

function CorrectionDialog({ order, onClose, onSaved }: { order: LabOrder; onClose: () => void; onSaved: () => void }) {
  const before: Record<string, string> = {}
  order.tests.forEach(t => { const key = t.test_code || t.test; if (key) before[key] = '' })
  Object.entries(order.result?.results ?? {}).forEach(([key, value]) => { before[key] = String(value ?? '') })
  const [values, setValues] = useState(before)
  const [critical, setCritical] = useState<Record<string, boolean>>(() => Object.fromEntries(
    Object.entries(order.result?.flags ?? {}).filter(([, flag]) => flag.source === 'staff').map(([key]) => [key, true])))
  const [notes, setNotes] = useState(order.result?.notes ?? '')
  const [reason, setReason] = useState('')
  const filled = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, v.trim()]).filter(([, v]) => v))
  const marked = Object.fromEntries(Object.entries(critical).filter(([, on]) => on))
  const save = useMutation({
    mutationFn: () => labService.correctResults(order.id, {
      results: filled, notes: notes.trim() || undefined, reason: reason.trim(), ...(Object.keys(marked).length && { critical_flags: marked }),
    }),
    onSuccess: () => { onSaved(); onClose() },
  })
  const field = 'w-full rounded-lg border border-gray-300 px-3 py-2 text-sm'
  return (
    <Dialog label="Correct lab results" onClose={save.isPending ? undefined : onClose} className="bg-white rounded-2xl shadow-xl w-full max-w-lg max-h-[90vh] overflow-y-auto p-5 space-y-4 text-sm">
      <div>
        <h2 className="text-base font-semibold text-gray-900">Correct the results of {order.patient_name || 'this patient'}</h2>
        <PatientIdentityLine patient={order} />
      </div>
      <p className="text-gray-600">The earlier report is kept. The corrected one counts after it is verified.</p>
      {Object.keys(values).map(key => (
        <div key={key} className="flex items-end gap-3">
          <div className="flex-1">
            <FormField label={before[key] ? `${key}, now ${before[key]}` : key}>
              <input maxLength={200} value={values[key]} onChange={e => setValues(v => ({ ...v, [key]: e.target.value }))} className={field} />
            </FormField>
          </div>
          <label className="flex items-center gap-1.5 pb-2.5 text-xs text-gray-600">
            <input type="checkbox" aria-label={`Mark ${key} critical`} checked={!!critical[key]} onChange={e => setCritical(c => ({ ...c, [key]: e.target.checked }))} />
            Critical
          </label>
        </div>
      ))}
      <FormField label="Notes">
        <textarea rows={2} maxLength={4000} value={notes} onChange={e => setNotes(e.target.value)} className={field} />
      </FormField>
      <FormField label="Why is it corrected? This is printed on the report">
        <input maxLength={500} value={reason} onChange={e => setReason(e.target.value)} className={field} />
      </FormField>
      {save.isError && <p role="alert" className="text-red-700">{errorMessage(save.error, 'The correction was not saved. Try again.')}</p>}
      <div className="flex gap-3">
        <button type="button" onClick={onClose} className="flex-1 rounded-lg border border-gray-300 py-2.5 font-medium text-gray-700 hover:bg-gray-50">Go back</button>
        <button type="button" disabled={save.isPending || reason.trim().length < 3 || !Object.keys(filled).length} onClick={() => save.mutate()}
          className="flex-1 rounded-lg bg-green-700 py-2.5 font-medium text-white hover:bg-green-800 disabled:opacity-50">
          {save.isPending ? 'Saving…' : 'Save correction'}
        </button>
      </div>
    </Dialog>
  )
}
