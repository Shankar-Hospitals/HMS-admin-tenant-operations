/**
 * Lab Orders Page — Lab Technician
 *
 * Flow: ordered → sample_pending → sample_collected → processing → result_ready → verified → completed
 * Features: per-test critical flags, normal ranges, PDF/image upload, sample rejection,
 *           doctor notification via WebSocket on results ready.
 */
import { useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { labService } from '@/services/labService'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useRefreshSoon } from '@/hooks/useRefreshSoon'
import LoadMore from '@/components/shared/LoadMore'
import { useWorklist } from '@/hooks/useWorklist'
import type { CriticalValue, LabOrder } from '@/types/common'
import { errorMessage } from '@/features/pharmacy/errorMessage'
import { criticalText, flagLabel } from './criticalText'
import ListState from '@/components/shared/ListState'
import LabReportButton from '@/components/shared/LabReportButton'
import RejectSampleDialog from './RejectSampleDialog'
import LabReportActions, { SampleLabelButton } from './LabReportActions'
import PatientHeader, { PatientIdentityLine } from '@/components/shared/PatientHeader'
import StatusBadge from '@/components/shared/StatusBadge'
import Dialog from '@/components/shared/Dialog'
import PageHeader from '@/components/shared/PageHeader'

const STATUS_FLOW: Record<string, { next: string; label: string; color: string } | null> = {
  ordered:          { next: 'sample_pending',   label: 'Await Sample',     color: 'blue' },
  sample_pending:   { next: 'sample_collected', label: 'Collect Sample',   color: 'blue' },
  sample_collected: { next: 'processing',        label: 'Start Processing', color: 'purple' },
  processing:       { next: 'result_ready',      label: 'Enter Results',    color: 'green' },
  result_ready:     { next: 'verified',          label: 'Verify Results',   color: 'green' },
  verified:         { next: 'completed',         label: 'Complete Order',   color: 'green' },
  completed:        null,
  rejected:         { next: 'sample_pending',    label: 'Take new sample',  color: 'blue' },
}

export default function LabPage() {
  const qc = useQueryClient()
  const [enterResultsFor, setEnterResultsFor] = useState<LabOrder | null>(null)
  const [testResults, setTestResults] = useState<Record<string, string>>({})
  const [markedCritical, setMarkedCritical] = useState<Record<string, boolean>>({})
  // HMS-R017: the order whose critical values the lab must confirm before they are verified.
  const [toConfirm, setToConfirm] = useState<{ order: LabOrder; critical: CriticalValue[]; correction: boolean } | null>(null)
  const [labNotes, setLabNotes] = useState('')
  const [reportFile, setReportFile] = useState<File | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  // HMS-R050: a scanned label or a typed number finds the order also when it is old or finished.
  const [typed, setTyped] = useState('')
  const [search, setSearch] = useState('')
  const scan = useRef<HTMLInputElement>(null)
  const worklist = useWorklist(search ? ['lab-orders', 'search', search] : ['lab-orders'],
    paging => labService.listOrders(search ? { ...paging, search } : paging), { refetchInterval: 30_000 })
  const { items: orders, refetch } = worklist

  const refreshSoon = useRefreshSoon(refetch)
  useWebSocket('lab:update', refreshSoon)
  useWebSocket('visit:update', refreshSoon)

  const openResultsModal = (order: LabOrder) => {
    const initial: Record<string, string> = {}
    order.tests.forEach(t => {
      const key = t.test_code || t.test
      if (key) initial[key] = ''
    })
    setTestResults(initial)
    setMarkedCritical({})
    setLabNotes('')
    setReportFile(null)
    setEnterResultsFor(order)
  }

  const { mutate: verify, isPending: verifying, error: verifyError, reset: resetVerify } = useMutation({
    mutationFn: ({ order, confirmed, correction }: { order: LabOrder; confirmed: boolean; correction: boolean }) =>
      correction ? labService.verifyCorrection(order.id, confirmed) : labService.verifyResults(order.id, confirmed),
    onSuccess: () => {
      setToConfirm(null)
      qc.invalidateQueries({ queryKey: ['lab-orders'] })
      qc.invalidateQueries({ queryKey: ['lab-critical-alerts'] })
    },
    onError: (error, { order, correction }) => {
      const critical = criticalToConfirm(error)
      if (critical) setToConfirm({ order, critical, correction })
    },
  })

  const { mutate: advance } = useMutation({
    meta: { failed: 'The lab order was not moved on.' },
    mutationFn: ({ id, status }: { id: string; status: string }) => {
      if (status === 'result_ready') {
        const order = orders.find(o => o.id === id)
        if (order) openResultsModal(order)
        return Promise.resolve({} as any)
      }
      return labService.updateStatus(id, status)
    },
    onSuccess: (_, vars) => {
      if (vars.status !== 'result_ready') qc.invalidateQueries({ queryKey: ['lab-orders'] })
    },
  })

  const advanceOrder = ({ id, status }: { id: string; status: string }) => {
    const order = orders.find(o => o.id === id)
    if (status !== 'verified' || !order) return advance({ id, status })
    resetVerify()
    verify({ order, confirmed: false, correction: false })
  }
  const verifyCorrection = (order: LabOrder) => {
    resetVerify()
    verify({ order, confirmed: false, correction: true })
  }

  const [rejecting, setRejecting] = useState<LabOrder | null>(null)
  const [reportError, setReportError] = useState('')

  const { mutate: submitResults, isPending: submitting } = useMutation({
    meta: { failed: 'The results were not saved completely.' },
    mutationFn: async () => {
      const results: Record<string, string> = {}
      Object.entries(testResults).forEach(([test, val]) => {
        if (val.trim()) results[test] = val
      })
      const labResult = await labService.enterResults(enterResultsFor!.id, {
        results: Object.keys(results).length ? results : undefined,
        notes: labNotes.trim() || undefined,
        ...(Object.values(markedCritical).some(Boolean) && { critical_flags: markedCritical }),
      })
      // The results are saved by now, so a refused file must not look as if they were not.
      const refused = reportFile ? await labService.uploadReport(enterResultsFor!.id, reportFile).then(() => '', uploadError) : ''
      return { labResult, refused }
    },
    onSuccess: ({ refused }) => {
      setReportError(refused && `The results are saved, but the report file is not: ${refused} Add it from the order under "resulted orders".`)
      qc.invalidateQueries({ queryKey: ['lab-orders'] })
      setEnterResultsFor(null)
    },
  })

  const active = orders.filter(o => !['result_ready', 'verified', 'completed', 'cancelled'].includes(o.status))
  const resulted = orders.filter(o => ['result_ready', 'verified', 'completed'].includes(o.status))
  const rejected = orders.filter(o => o.status === 'rejected')
  const unpaid = active.filter(o => o.payment === 'waiting')
  const card = { onAdvance: advanceOrder, onReject: setRejecting, onVerifyCorrection: verifyCorrection, verifying }

  return (
    <div className="p-6 space-y-6">
      <PageHeader title="Laboratory Orders" note={<>{active.length - rejected.length - unpaid.length} active · {unpaid.length} waiting for payment · {resulted.length} resulted · {rejected.length} to take again</>} />

      <form role="search" className="flex flex-wrap items-center gap-2" onSubmit={e => {
        e.preventDefault()
        setSearch(typed.trim())
        scan.current?.select()          // the next scan replaces this one
      }}>
        <input ref={scan} aria-label="Scan a label, or type a sample number or UHID" placeholder="Scan a label, or type a sample number or UHID" maxLength={40}
          value={typed} onChange={e => setTyped(e.target.value)} className="w-full max-w-md rounded-lg border border-gray-300 px-3 py-2 text-sm" />
        <button type="submit" disabled={!typed.trim()} className="rounded-lg border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50">Find</button>
        {search && <button type="button" onClick={() => { setTyped(''); setSearch('') }} className="px-2 py-2 text-sm text-blue-600 hover:underline">Show all orders</button>}
      </form>

      {verifyError && !toConfirm && (
        <p role="alert" className="text-sm text-red-700">{errorMessage(verifyError, 'The results could not be verified. Try again.')}</p>
      )}

      {reportError && <p role="alert" className="text-sm text-red-700">{reportError}</p>}

      {search && (
        <ListState list={worklist} isEmpty={orders.length === 0} empty={
          <div className="bg-white rounded-xl border border-gray-200 p-10 text-center text-gray-500">No order found for {search}. Type the whole sample number or UHID.</div>
        }>
          <div className="space-y-3">{orders.map(order => <LabOrderCard key={order.id} {...card} order={order} />)}</div>
        </ListState>
      )}

      {!search && <ListState list={worklist} isEmpty={active.length === 0} empty={
        <div className="bg-white rounded-xl border border-gray-200 p-10 text-center text-gray-400">
          No pending lab orders
        </div>
      }>
        <div className="space-y-3">
          {[...active.filter(o => o.payment !== 'waiting'), ...unpaid].map(order => (
            <LabOrderCard key={order.id} {...card} order={order} />
          ))}
        </div>
      </ListState>}

      <LoadMore list={worklist} label="Load older orders" />

      {!search && resulted.length > 0 && (
        <details className="group">
          <summary className="cursor-pointer text-sm text-gray-500 hover:text-gray-700 list-none flex items-center gap-1">
            <svg className="w-4 h-4 transition-transform group-open:rotate-90" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
            </svg>
            {resulted.length} resulted orders
          </summary>
          <div className="mt-2 space-y-2">
            {resulted.map(order => (
              <LabOrderCard key={order.id} {...card} order={order} />
            ))}
          </div>
        </details>
      )}

      {rejecting && <RejectSampleDialog order={rejecting} onClose={() => setRejecting(null)} />}

      {toConfirm && (
        <Dialog alert label="Confirm critical values" onClose={() => setToConfirm(null)} className="bg-white rounded-2xl shadow-xl w-full max-w-lg p-5 space-y-4">
            <h2 className="font-semibold text-red-800">Critical result for {toConfirm.order.patient_name || 'this patient'}</h2>
            <PatientIdentityLine patient={toConfirm.order} />
            <ul className="space-y-1 text-sm font-medium text-gray-900">
              {toConfirm.critical.map(value => <li key={value.key}>{criticalText(value)}</li>)}
            </ul>
            <p className="text-sm text-gray-600">Check the sample and the typed value. After you confirm, the doctor is alerted at once.</p>
            {verifyError && !criticalToConfirm(verifyError) && (
              <p role="alert" className="text-sm text-red-700">{errorMessage(verifyError, 'The results could not be verified. Try again.')}</p>
            )}
            <div className="flex gap-3">
              <button type="button" onClick={() => setToConfirm(null)} className="flex-1 border border-gray-300 text-gray-700 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">Go back</button>
              <button type="button" disabled={verifying} onClick={() => verify({ order: toConfirm.order, confirmed: true, correction: toConfirm.correction })}
                className="flex-1 bg-red-700 text-white py-2.5 rounded-lg text-sm font-medium hover:bg-red-800 disabled:opacity-50">
                {verifying ? 'Saving…' : 'Values are correct, verify'}
              </button>
            </div>
        </Dialog>
      )}

      {/* Enter Results Modal */}
      {enterResultsFor && (
        <Dialog label="Enter lab results" onClose={() => setEnterResultsFor(null)} closeOnBackdrop className="bg-white rounded-2xl shadow-xl w-full max-w-2xl max-h-[90vh] flex flex-col">
            {/* Header */}
            <div className="p-5 border-b border-gray-100 flex items-center justify-between shrink-0">
              <div>
                <PatientHeader patient={enterResultsFor} as="h2" title="Enter Lab Results" />
                <p className="text-xs text-gray-500 mt-0.5">
                  {enterResultsFor.doctor_name ? `Dr. ${enterResultsFor.doctor_name}` : ''}
                </p>
              </div>
              <button aria-label="Close" onClick={() => setEnterResultsFor(null)} className="text-gray-400 hover:text-gray-600 text-xl leading-none">×</button>
            </div>

            {/* Body */}
            <div className="p-5 space-y-5 overflow-y-auto flex-1">
              {/* Lab Notes */}
              <div>
                <label htmlFor="lab-lab-notes-optional" className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1.5 block">
                  Lab Notes <span className="normal-case font-normal text-gray-400">(optional)</span>
                </label>
                <textarea id="lab-lab-notes-optional"
                  value={labNotes}
                  onChange={e => setLabNotes(e.target.value)}
                  rows={3}
                  placeholder="Observations, sample quality, remarks…"
                  className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30 resize-none"
                />
              </div>

              {/* Per-test results */}
              <div>
                <label htmlFor="lab-results-optional" className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1.5 block">
                  Results <span className="normal-case font-normal text-gray-400">(optional)</span>
                </label>
                <div className="space-y-2">
                  {Object.keys(testResults).map(test => (
                    <div key={test} className="flex items-center gap-3">
                      <span className="text-sm text-gray-700 w-1/3 truncate">{test}</span>
                      <input id="lab-results-optional"
                        value={testResults[test]}
                        onChange={e => setTestResults(p => ({ ...p, [test]: e.target.value }))}
                        placeholder="Enter value…"
                        className="flex-1 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/30"
                      />
                      <label className="flex items-center gap-1.5 text-xs text-gray-600">
                        <input type="checkbox" aria-label={`Mark ${test} critical`} checked={!!markedCritical[test]}
                          onChange={e => setMarkedCritical(p => ({ ...p, [test]: e.target.checked }))} />
                        Critical
                      </label>
                    </div>
                  ))}
                </div>
              </div>

              {/* File upload */}
              <div className="border-2 border-dashed border-gray-200 rounded-xl p-4">
                <p className="text-xs font-semibold text-gray-500 mb-2 uppercase tracking-wide">Upload Report (PDF or picture, up to 10 MB), optional</p>
                {reportFile ? (
                  <div className="flex items-center justify-between bg-blue-50 rounded-lg px-3 py-2">
                    <span className="text-sm text-blue-700 font-medium truncate">{reportFile.name}</span>
                    <button onClick={() => setReportFile(null)} className="text-red-400 hover:text-red-600 ml-2 shrink-0">Remove</button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => fileRef.current?.click()}
                    className="w-full text-sm text-gray-500 hover:text-primary flex items-center justify-center gap-2 py-2"
                  >
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                    </svg>
                    Click to select file
                  </button>
                )}
                <input aria-label="Report file"
                  ref={fileRef}
                  type="file"
                  accept=".pdf,.jpg,.jpeg,.png"
                  className="hidden"
                  onChange={e => setReportFile(e.target.files?.[0] ?? null)}
                />
              </div>
            </div>

            {/* Footer */}
            <div className="p-5 border-t border-gray-100 flex gap-3 shrink-0">
              <button onClick={() => setEnterResultsFor(null)}
                className="flex-1 border border-gray-300 text-gray-700 py-2.5 rounded-lg text-sm font-medium hover:bg-gray-50">
                Cancel
              </button>
              <button
                disabled={submitting || (Object.values(testResults).every(v => !v.trim()) && !labNotes.trim() && !reportFile)}
                onClick={() => submitResults()}
                className="flex-1 bg-green-600 text-white py-2.5 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-50"
              >
                {submitting ? 'Saving…' : 'Save Results'}
              </button>
            </div>
        </Dialog>
      )}
    </div>
  )
}

/** The values that still need a confirmation, when that is why verifying was refused. */
function criticalToConfirm(error: unknown): CriticalValue[] | null {
  const detail = (error as { response?: { data?: { detail?: { code?: string; critical?: CriticalValue[] } } } } | null)?.response?.data?.detail
  return detail?.code === 'CRITICAL_CONFIRMATION_REQUIRED' ? detail.critical ?? [] : null
}

function ResultFlags({ order }: { order: LabOrder }) {
  const flags = Object.entries(order.result?.flags ?? {})
  const alert = order.critical_alert
  if (flags.length === 0) return null
  return (
    <div className="mt-2 space-y-1 text-xs">
      <div className="flex flex-wrap gap-1.5">
        {flags.map(([key, flag]) => (
          <span key={key} className={`rounded px-2 py-0.5 font-medium ${flag.level === 'critical' ? 'bg-red-100 text-red-800' : 'bg-amber-50 text-amber-800'}`}>
            {key} {String(order.result?.results?.[key] ?? '')}: {flagLabel(flag)}
          </span>
        ))}
      </div>
      {alert && (
        <p className={alert.acknowledged_at ? 'text-gray-600' : 'font-medium text-red-700'}>
          {alert.acknowledged_at
            ? `Acknowledged by ${alert.acknowledged_by_name}, ${new Date(alert.acknowledged_at).toLocaleString()}`
            : 'No doctor has acknowledged this yet'}
        </p>
      )}
    </div>
  )
}

/** Whether the patient has come, and which sample this is (HMS-R018). */
function SampleLine({ order }: { order: LabOrder }) {
  const time = (at: string) => new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  const samples = order.samples ?? []
  const current = samples.find(sample => !sample.rejected_at)
  const rejected = samples.filter(sample => sample.rejected_at)
  const arrival = order.patient_arrival
  return (
    <div className="mt-1 space-y-0.5 text-xs text-gray-600">
      {!current && arrival !== undefined && (
        <p className={arrival?.presented_at ? 'font-medium text-green-700' : ''}>
          {!arrival ? 'The patient has not been sent to the lab yet'
            : arrival.presented_at ? `The patient came at ${time(arrival.presented_at)}` : 'The patient has not come to the lab yet'}
        </p>
      )}
      {current && <p>Sample <span className="font-semibold text-gray-900">{current.label}</span>{current.collected_at && `, taken at ${time(current.collected_at)}`}</p>}
      {rejected.map(sample => <p key={sample.id} className="text-red-700">Sample {sample.label} rejected: {sample.rejection_reason}</p>)}
    </div>
  )
}

/** View the report file; add or replace it until the results are verified (HMS-R016). */
function ReportLine({ order }: { order: LabOrder }) {
  const qc = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const upload = useMutation({
    mutationFn: (file: File) => labService.uploadReport(order.id, file),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['lab-orders'] }),
  })
  const has = !!order.result?.report_url
  const canChange = order.status === 'result_ready'
  if (!has && !canChange) return null
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-3 text-xs">
      {has && <LabReportButton orderId={order.id} />}
      {canChange && (
        <>
          <button type="button" disabled={upload.isPending} onClick={() => input.current?.click()} className="text-blue-600 hover:underline disabled:opacity-50">
            {upload.isPending ? 'Saving…' : has ? 'Replace report' : 'Add report file'}
          </button>
          <input ref={input} type="file" accept=".pdf,.jpg,.jpeg,.png" aria-label="Report file" className="hidden"
            onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) upload.mutate(file) }} />
        </>
      )}
      {upload.isError && <span role="alert" className="text-red-700">{uploadError(upload.error)}</span>}
    </div>
  )
}

const uploadError = (error: unknown) => errorMessage(error, 'The report file was not saved. Try again.')

function LabOrderCard({
  order,
  onAdvance,
  onReject,
  onVerifyCorrection,
  verifying,
}: {
  order: LabOrder
  onAdvance: (args: { id: string; status: string }) => void
  onReject: (order: LabOrder) => void
  onVerifyCorrection: (order: LabOrder) => void
  verifying: boolean
}) {
  const next = STATUS_FLOW[order.status]
  const btnColor: Record<string, string> = {
    blue:   'bg-blue-600 hover:bg-blue-700',
    purple: 'bg-purple-600 hover:bg-purple-700',
    green:  'bg-green-600 hover:bg-green-700',
  }
  const canReject = order.status === 'sample_collected' || order.status === 'processing'

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-5">
      <div className="flex items-start justify-between gap-4">
        <div className="flex-1">
          <div className="flex items-center gap-2 mb-1">
            <p className="font-semibold text-gray-900">{order.patient_name || 'Patient'}</p>
            <StatusBadge kind="lab" status={order.status} />
          </div>
          <PatientIdentityLine patient={order} />
          <p className="text-xs text-gray-400">
            {order.doctor_name ? `Dr. ${order.doctor_name}` : ''} · {new Date(order.ordered_at).toLocaleTimeString()}
          </p>
          <SampleLine order={order} />
          <SampleLabelButton order={order} />
          <ReportLine order={order} />
          <div className="mt-3">
            <p className="text-xs font-medium text-gray-500 mb-1.5">Tests ordered:</p>
            <div className="flex flex-wrap gap-1.5">
              {order.tests.map((t, i) => (
                <span key={i} className="bg-gray-100 text-gray-700 text-xs px-2 py-0.5 rounded-full">
                  {t.test_code ? `${t.test_code} — ${t.test_name}` : t.test}{t.notes ? ` (${t.notes})` : ''}
                </span>
              ))}
            </div>
          </div>
          <ResultFlags order={order} />
          <LabReportActions order={order} onVerifyCorrection={onVerifyCorrection} verifying={verifying} />
        </div>

        <div className="flex flex-col gap-2 shrink-0">
          {order.payment === 'waiting' && <p className="max-w-40 text-right text-xs font-medium text-amber-800">Waiting for payment at the billing desk</p>}
          {next && order.payment !== 'waiting' && (
            <button
              onClick={() => onAdvance({ id: order.id, status: next.next })}
              className={`px-4 py-2 text-white rounded-lg text-sm font-medium ${btnColor[next.color] || 'bg-gray-600'}`}
            >
              {next.label}
            </button>
          )}
          {canReject && (
            <button
              onClick={() => onReject(order)}
              className="px-4 py-2 border border-red-200 text-red-600 rounded-lg text-sm font-medium hover:bg-red-50"
            >
              Reject Sample
            </button>
          )}
        </div>
      </div>
    </div>
  )
}


