import { useState } from 'react'
import ListTable from '@/components/shared/ListTable'
import LabReportButton from '@/components/shared/LabReportButton'
import { isOpenVisit, visitStatus } from '@/lib/visitStatus'
import type { PatientHistoryItem } from '@/types/common'
import StatusBadge from '@/components/shared/StatusBadge'

/** Earlier visits of the patient, newest first; one opens at a time. */
export default function PatientHistoryPanel({ history, loading }: { history: PatientHistoryItem[]; loading: boolean }) {
  const [openVisit, setOpenVisit] = useState<string | null>(null)

  if (loading) {
    return (
      <div className="bg-white rounded-xl border border-gray-200 p-10 text-center text-gray-400 text-sm">
        Loading history…
      </div>
    )
  }

  // Filter out the current visit (today, active statuses)
  const pastVisits = history.filter(h => !isOpenVisit(h.status))

  if (pastVisits.length === 0) {
    return (
      <div className="bg-white rounded-xl border border-gray-200 p-10 text-center text-gray-400 text-sm">
        No past visit records found for this patient.
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {pastVisits.map(v => {
        const isOpen = openVisit === v.visit_id
        const date = new Date(v.visit_date).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
        const diagnoses = v.consultation?.diagnosis_icd10 ?? []
        return (
          <div key={v.visit_id} className="bg-white rounded-xl border border-gray-200 overflow-hidden">
            {/* Visit header row */}
            <button
              onClick={() => setOpenVisit(isOpen ? null : v.visit_id)}
              className="w-full px-5 py-3.5 flex items-center justify-between hover:bg-gray-50 transition-colors"
            >
              <div className="flex items-center gap-4 text-left">
                <div>
                  <p className="text-sm font-semibold text-gray-800">{date}</p>
                  <p className="text-xs text-gray-400 mt-0.5">
                    {v.doctor_name ? `Dr. ${v.doctor_name}` : '—'}
                    {v.department_name ? ` · ${v.department_name}` : ''}
                  </p>
                </div>
                {v.consultation?.chief_complaint && (
                  <p className="text-sm text-gray-600 hidden sm:block truncate max-w-xs">
                    {v.consultation.chief_complaint}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <StatusBadge kind="visit" status={visitStatus(v.status)} />
                <svg className={`w-4 h-4 text-gray-400 transition-transform ${isOpen ? 'rotate-180' : ''}`}
                  fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                </svg>
              </div>
            </button>

            {isOpen && (
              <div className="border-t border-gray-100 px-5 py-4 space-y-4 text-sm">
                {/* Chief Complaint + Examination */}
                {(v.consultation?.chief_complaint || v.consultation?.examination) && (
                  <div className="grid grid-cols-2 gap-4">
                    {v.consultation.chief_complaint && (
                      <div>
                        <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1">Chief Complaint</p>
                        <p className="text-gray-800">{v.consultation.chief_complaint}</p>
                      </div>
                    )}
                    {v.consultation.examination && (
                      <div>
                        <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1">Examination</p>
                        <p className="text-gray-800">{v.consultation.examination}</p>
                      </div>
                    )}
                  </div>
                )}

                {/* Diagnoses */}
                {diagnoses.length > 0 && (
                  <div>
                    <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">Diagnoses</p>
                    <div className="flex flex-wrap gap-2">
                      {diagnoses.map((d, i) => (
                        <span key={i} className="bg-blue-50 text-blue-700 px-2.5 py-1 rounded-lg text-xs font-medium">
                          {d.code} — {d.description}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* Medicines */}
                {v.medicines && v.medicines.length > 0 && (
                  <div>
                    <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">Prescription</p>
                    <ListTable cards={false} className="w-full text-xs border border-gray-100 rounded-lg overflow-hidden">
                      <thead className="bg-gray-50">
                        <tr>
                          {['Medicine', 'Dose', 'Frequency', 'Duration', 'Route'].map(h => (
                            <th key={h} className="px-3 py-2 text-left text-gray-500 font-medium">{h}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-gray-100">
                        {v.medicines.map((m, i) => (
                          <tr key={i} className="hover:bg-gray-50">
                            <td className="px-3 py-2 font-medium text-gray-800">{m.name}</td>
                            <td className="px-3 py-2 text-gray-600">{m.dose}</td>
                            <td className="px-3 py-2 text-gray-600">{m.frequency}</td>
                            <td className="px-3 py-2 text-gray-600">{m.duration}</td>
                            <td className="px-3 py-2 text-gray-600">{m.route}</td>
                          </tr>
                        ))}
                      </tbody>
                    </ListTable>
                    {v.prescription_instructions && (
                      <p className="mt-1.5 text-xs text-gray-500 italic">Note: {v.prescription_instructions}</p>
                    )}
                  </div>
                )}

                {/* Lab Orders */}
                {v.lab_orders.length > 0 && (
                  <div>
                    <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">Lab</p>
                    <div className="space-y-2">
                      {v.lab_orders.map((lo, i) => (
                        <div key={i} className="border border-gray-100 rounded-lg p-3">
                          <div className="flex items-center justify-between mb-1.5">
                            <p className="text-xs font-medium text-gray-700">
                              {lo.tests?.map((t: { test?: string; test_name?: string }) => t.test_name || t.test).join(', ') || 'Lab tests'}
                            </p>
                            {['result_ready', 'verified', 'completed'].includes(lo.status)
                              ? <span className="text-xs px-2 py-0.5 rounded-full font-medium bg-green-100 text-green-700">Results available</span>
                              : <span className="text-xs px-2 py-0.5 rounded-full font-medium bg-gray-100 text-gray-500">Pending</span>
                            }
                          </div>
                          {lo.result?.results && (
                            <div className="grid grid-cols-2 gap-x-4 gap-y-0.5 mt-2">
                              {Object.entries(lo.result.results).map(([k, val]) => (
                                <p key={k} className="text-xs text-gray-600">
                                  <span className="font-medium text-gray-700">{k}:</span> {String(val)}
                                </p>
                              ))}
                            </div>
                          )}
                          {lo.result?.corrected_at && (
                            <p className="mt-1 text-xs font-medium text-amber-800">Corrected on {new Date(lo.result.corrected_at).toLocaleDateString()}</p>
                          )}
                          {lo.id && ['verified', 'completed'].includes(lo.status) && Object.keys(lo.result?.results ?? {}).length > 0 && (
                            <span className="mr-3"><LabReportButton orderId={lo.id} own /></span>
                          )}
                          {lo.result?.report_url && lo.id && (
                            <LabReportButton orderId={lo.id} />
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Notes */}
                {v.consultation?.notes && (
                  <div>
                    <p className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1">Clinical Notes</p>
                    <p className="text-gray-700 bg-yellow-50 rounded-lg px-3 py-2">{v.consultation.notes}</p>
                  </div>
                )}

                {/* Follow-up */}
                {v.consultation?.follow_up_date && (
                  <p className="text-xs text-gray-500">
                    Follow-up: <span className="font-medium text-gray-700">{new Date(v.consultation.follow_up_date).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })}</span>
                  </p>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
